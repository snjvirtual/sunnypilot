"""
snjvirtual/sp: the 32 radar tracks of Hyundai/Kia CAN FD front radars, RADAR_TRACK_210 to RADAR_TRACK_21F on A-CAN:
16 messages of two target slots, a full cycle at 20 Hz ending with 0x21F. Decoded on a Kia Sportage 5th gen (NQ5,
compact dialect) and checked against its camera and the car's own cruise-control lead (snjvirtual radar research).

These cars broadcast the tracks all the time; nothing is sent to the radar. When they stop arriving (another car of the
platform, a different harness) `alive` turns False and the radar interface keeps the camera's single cruise-control lead.

The DBC (dbc/hyundai_canfd_radar_tracks.dbc) has REL_LAT_SPEED with the compact dialect's sign: it equals
d(LAT_DIST)/dt. LAT_DIST is positive to the right; openpilot's yRel is positive to the left.

Structure from sunnypilot's hkg-canfd-radar-tracks (Dec 16): the per-platform layout table, the lateral sign read from the radar's
firmware name, the detection by fingerprint (interface.py) and decoding only the signals used. Kept from the C3XL port: counters
ignored (the Sportage's 0x210/0x211 skip one now and then), stale and placeholder slots dropped, a new track id when the radar
puts another object in a slot, the extra fields radar anticipation reads, and the single-lead fallback when the tracks stop."""

from typing import NamedTuple

from opendbc.can import CANParser
from opendbc.can.dbc import SignalType
from opendbc.car import structs
from opendbc.car.hyundai.hyundaicanfd import CanBus
from opendbc.car.hyundai.values import CAR

Ecu = structs.CarParams.Ecu

DBC_NAME = "hyundai_canfd_radar_tracks"
FIRST_ADDR, MSG_COUNT = 0x210, 16
LAST_ADDR = FIRST_ADDR + MSG_COUNT - 1
MEASURED, COASTED = 2, 3              # STATE_ALT


class RadarTrackLayout(NamedTuple):
  dbc: str
  addrs: range
  size: int
  slots: tuple[str, ...]
  state: str
  valid_states: tuple[int, ...]


# 2 = measured, 3 = coasted (upstream's LAYOUT_210; the 0x3A5 layout of other platforms needs a DBC this build doesn't carry)
LAYOUT_210 = RadarTrackLayout(DBC_NAME, range(FIRST_ADDR, FIRST_ADDR + MSG_COUNT), 32, ("1_", "2_"), "STATE_ALT", (MEASURED, COASTED))

# camera SCC platforms whose tracks were checked against the camera's own lead (upstream's list, 0x210 layout)
RADAR_TRACK_LAYOUTS: dict[str, RadarTrackLayout] = {
  CAR.HYUNDAI_TUCSON_4TH_GEN: LAYOUT_210,
  CAR.HYUNDAI_SANTA_CRUZ_1ST_GEN: LAYOUT_210,
  CAR.KIA_SPORTAGE_5TH_GEN: LAYOUT_210,
  CAR.KIA_EV6: LAYOUT_210,
  CAR.GENESIS_GV60_EV_1ST_GEN: LAYOUT_210,
}
SIGNALS = ("STATE_ALT", "LONG_DIST", "LAT_DIST", "REL_SPEED", "REL_LAT_SPEED", "REL_ACCEL", "OBJECT_ID",
           "TRACK_QUALITY", "AGE", "COAST_AGE", "MOTION_STATE")


def radar_lat_sign(car_fw) -> float | None:
  """openpilot's yRel = sign * LAT_DIST. "NX4__ ..."/"NQ5__ ..." radars are positive right (-1), "CV1_ RDR ..." positive left (+1)."""
  for fw in car_fw:
    if fw.ecu != Ecu.fwdRadar or not fw.fwVersion.startswith(b"\xf1\x00"):
      continue
    tokens = fw.fwVersion[2:].split()
    if len(tokens) > 1 and tokens[1] == b"RDR":
      return 1.0
    if tokens and tokens[0].endswith(b"__"):
      return -1.0
  return None


def tracks_on_bus(fingerprint, bus: int, layout: RadarTrackLayout = LAYOUT_210) -> bool:
  return all(fingerprint.get(bus, {}).get(addr) == layout.size for addr in layout.addrs)


def _decode_only(cp: CANParser, signals: tuple[str, ...]) -> CANParser:
  # the wide CAN FD frames carry signals never read: ~0.7 ms per radar update on the device without this (upstream)
  for state in cp.message_states.values():
    state.signals = [s for s in state.signals if s.name in signals or s.type != SignalType.DEFAULT]
  return cp
LONG_DIST_SENTINEL = 204.7            # empty compact slots may hold the 204.75 m endpoint
ALIVE_UPDATES = 25                    # interface updates (100 Hz) without a full cycle before the tracks count as gone
TRACK_ID_START = 1_000_000            # never the ids of the single-lead fallback: radard must not mix the two


class CanFdRadarTracks:
  def __init__(self, CP, lat_sign: float | None = None):
    self.bus = CanBus(CP).ACAN
    self.lat_sign = lat_sign if lat_sign is not None else (radar_lat_sign(CP.carFw) or -1.0)
    self.parser = CANParser(DBC_NAME, [(f"RADAR_TRACK_{a:x}", 20) for a in range(FIRST_ADDR, LAST_ADDR + 1)], self.bus)
    _decode_only(self.parser, tuple(f"{slot}_{sig}" for slot in (1, 2) for sig in SIGNALS))
    # Some drives' 0x210/0x211 repeat a counter and then skip one in about 20 % of frames (seen on the Sportage after
    # a change between drives 0x17c and 0x17d; earlier drives count cleanly). The checksum still guards every frame.
    for state in self.parser.message_states.values():
      state.ignore_counter = True
    self.updated: set[int] = set()
    self.slots: dict[tuple[int, int], tuple[int, int]] = {}  # (addr, slot) -> (OBJECT_ID, trackId)
    self.next_id = TRACK_ID_START
    self.since_cycle = ALIVE_UPDATES  # not alive until the first full cycle

  @property
  def alive(self) -> bool:
    return self.since_cycle < ALIVE_UPDATES

  def update(self, can_packets) -> structs.RadarDataT | None:
    """Feed every CAN packet list the radar interface gets; a RadarData once per radar cycle, None in between."""
    self.updated.update(self.parser.update(can_packets))
    self.since_cycle += 1
    if LAST_ADDR not in self.updated:
      return None
    self.since_cycle = 0
    ret = structs.RadarData()
    if not self.parser.can_valid:
      ret.errors.canError = True
    points = []
    for addr in range(FIRST_ADDR, LAST_ADDR + 1):
      msg = self.parser.vl[f"RADAR_TRACK_{addr:x}"]
      for slot in (1, 2):
        key = (addr, slot)
        d = msg[f"{slot}_LONG_DIST"]
        state = msg[f"{slot}_STATE_ALT"]
        # a message missing from this cycle must not leave stale points behind
        if addr not in self.updated or state not in (MEASURED, COASTED) or not 0 < d < LONG_DIST_SENTINEL:
          self.slots.pop(key, None)
          continue
        obj = int(msg[f"{slot}_OBJECT_ID"])
        if key not in self.slots or self.slots[key][0] != obj:
          self.slots[key] = (obj, self.next_id)
          self.next_id += 1
        pt = structs.RadarData.RadarPoint()
        pt.trackId = self.slots[key][1]
        pt.dRel = d
        pt.yRel = self.lat_sign * msg[f"{slot}_LAT_DIST"]
        pt.vRel = msg[f"{slot}_REL_SPEED"]
        # the legacy fields carry what radar anticipation needs: coasting and lateral motion
        pt.deprecated.measured = state == MEASURED
        pt.deprecated.yvRel = self.lat_sign * msg[f"{slot}_REL_LAT_SPEED"]
        pt.deprecated.aRel = msg[f"{slot}_REL_ACCEL"]
        # logged for tuning; nothing filters on them yet
        pt.trackQuality = int(msg[f"{slot}_TRACK_QUALITY"])
        pt.age = int(msg[f"{slot}_AGE"])
        pt.coastAge = int(msg[f"{slot}_COAST_AGE"])
        pt.motionState = int(msg[f"{slot}_MOTION_STATE"])
        points.append(pt)
    self.updated.clear()
    ret.points = points
    return ret

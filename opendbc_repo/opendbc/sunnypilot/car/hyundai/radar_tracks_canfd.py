"""
snjvirtual/sp: the 32 radar tracks of Hyundai/Kia CAN FD front radars, RADAR_TRACK_210 to RADAR_TRACK_21F on A-CAN:
16 messages of two target slots, a full cycle at 20 Hz ending with 0x21F. Decoded on a Kia Sportage 5th gen (NQ5,
compact dialect) and checked against its camera and the car's own cruise-control lead (snjvirtual radar research).

These cars broadcast the tracks all the time; nothing is sent to the radar. When they stop arriving (another car of the
platform, a different harness) `alive` turns False and the radar interface keeps the camera's single cruise-control lead.

The DBC (dbc/hyundai_canfd_radar_tracks.dbc) has REL_LAT_SPEED with the compact dialect's sign: it equals
d(LAT_DIST)/dt. LAT_DIST is positive to the right; openpilot's yRel is positive to the left.
"""
from opendbc.can import CANParser
from opendbc.car import structs
from opendbc.car.hyundai.hyundaicanfd import CanBus

DBC_NAME = "hyundai_canfd_radar_tracks"
FIRST_ADDR, MSG_COUNT = 0x210, 16
LAST_ADDR = FIRST_ADDR + MSG_COUNT - 1
MEASURED, COASTED = 2, 3              # STATE_ALT
LONG_DIST_SENTINEL = 204.7            # empty compact slots may hold the 204.75 m endpoint
ALIVE_UPDATES = 25                    # interface updates (100 Hz) without a full cycle before the tracks count as gone
TRACK_ID_START = 1_000_000            # never the ids of the single-lead fallback: radard must not mix the two


class CanFdRadarTracks:
  def __init__(self, CP):
    self.bus = CanBus(CP).ACAN
    self.parser = CANParser(DBC_NAME, [(f"RADAR_TRACK_{a:x}", 20) for a in range(FIRST_ADDR, LAST_ADDR + 1)], self.bus)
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
        pt.yRel = -msg[f"{slot}_LAT_DIST"]
        pt.vRel = msg[f"{slot}_REL_SPEED"]
        # the legacy fields carry what radar anticipation needs: coasting and lateral motion
        pt.deprecated.measured = state == MEASURED
        pt.deprecated.yvRel = -msg[f"{slot}_REL_LAT_SPEED"]
        pt.deprecated.aRel = msg[f"{slot}_REL_ACCEL"]
        points.append(pt)
    self.updated.clear()
    ret.points = points
    return ret

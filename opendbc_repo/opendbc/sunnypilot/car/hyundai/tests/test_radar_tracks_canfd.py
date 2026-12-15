"""snjvirtual/sp: the CAN FD radar-track reader (radar_tracks_canfd.py) and its use by the Hyundai radar interface."""
from opendbc.can import CANPacker
from opendbc.car.hyundai.interface import CarInterface as HyundaiInterface
from opendbc.car.hyundai.values import CAR, HyundaiFlags
from opendbc.sunnypilot.car.hyundai import radar_tracks_canfd as rt
from opendbc.sunnypilot.car.hyundai.values import HyundaiFlagsSP

CAR_NAME = CAR.KIA_SPORTAGE_5TH_GEN


def setup(flag=True):
  CarInterface = HyundaiInterface
  CP = CarInterface.get_non_essential_params(CAR_NAME)
  CP.flags |= HyundaiFlags.CANFD_CAMERA_SCC.value
  CP_SP = CarInterface.get_non_essential_params_sp(CP, CAR_NAME)
  if flag:
    CP_SP.flags |= HyundaiFlagsSP.RADAR_TRACKS_CANFD.value
  return CarInterface.RadarInterface(CP, CP_SP), CP


def cycle_frames(packer, bus, counter, targets):
  """One radar cycle (0x210-0x21F). targets: {(addr, slot): dict of signal values without the slot prefix}."""
  frames = []
  for addr in range(rt.FIRST_ADDR, rt.LAST_ADDR + 1):
    values = {"COUNTER": counter % 256}
    for slot in (1, 2):
      t = targets.get((addr, slot))
      if t is None:
        values.update({f"{slot}_STATE_ALT": 0, f"{slot}_LONG_DIST": 204.75})
      else:
        values.update({f"{slot}_{k}": v for k, v in t.items()})
    frames.append(packer.make_can_msg(f"RADAR_TRACK_{addr:x}", bus, values))
  return frames


def car_target(d, lat, v, state=rt.MEASURED, obj=5, lat_v=0.0, accel=0.0):
  return dict(STATE_ALT=state, LONG_DIST=d, LAT_DIST=lat, REL_SPEED=v, OBJECT_ID=obj, REL_LAT_SPEED=lat_v, REL_ACCEL=accel)


def test_reads_tracks_with_openpilot_conventions():
  RI, CP = setup()
  assert RI.canfd_tracks is not None
  bus = RI.canfd_tracks.bus
  packer = CANPacker(rt.DBC_NAME)
  targets = {(0x210, 1): car_target(30.0, 1.5, -2.0, lat_v=0.4, accel=-1.0),
             (0x213, 2): car_target(55.0, -3.0, 1.0, state=rt.COASTED, obj=9)}
  out = None
  for i in range(3):
    out = RI.update([(int(i * 5e7), cycle_frames(packer, bus, i, targets))])
  assert out is not None and RI.canfd_tracks.alive
  pts = sorted(out.points, key=lambda p: p.dRel)
  assert len(pts) == 2
  assert abs(pts[0].dRel - 30.0) < 0.05 and abs(pts[0].yRel + 1.5) < 0.05 and abs(pts[0].vRel + 2.0) < 0.01
  assert pts[0].deprecated.measured and abs(pts[0].deprecated.yvRel + 0.4) < 0.011 and abs(pts[0].deprecated.aRel + 1.0) < 0.05
  assert not pts[1].deprecated.measured and abs(pts[1].yRel - 3.0) < 0.05
  assert all(p.trackId >= rt.TRACK_ID_START for p in pts)


def test_track_id_follows_object_id():
  RI, CP = setup()
  packer = CANPacker(rt.DBC_NAME)
  bus = RI.canfd_tracks.bus
  ids = []
  for i, obj in enumerate((5, 5, 6)):
    out = RI.update([(int(i * 5e7), cycle_frames(packer, bus, i, {(0x210, 1): car_target(30.0, 0.0, 0.0, obj=obj)}))])
    ids.append(out.points[0].trackId)
  assert ids[0] == ids[1] != ids[2]


def test_empty_and_sentinel_slots_dropped():
  RI, CP = setup()
  packer = CANPacker(rt.DBC_NAME)
  bus = RI.canfd_tracks.bus
  targets = {(0x210, 1): car_target(204.75, 0.0, 0.0), (0x211, 1): dict(car_target(20.0, 0.0, 0.0), STATE_ALT=1)}
  out = RI.update([(0, cycle_frames(packer, bus, 0, targets))])
  assert out is not None and len(out.points) == 0


def test_falls_back_to_the_single_lead_without_tracks():
  RI, CP = setup()
  assert not RI.canfd_tracks.alive
  for i in range(rt.ALIVE_UPDATES + 5):
    RI.update([(int(i * 1e7), [])])
  assert not RI.canfd_tracks.alive  # never alive: the stock single-lead path answers


def test_no_reader_without_the_setting():
  RI, CP = setup(flag=False)
  assert RI.canfd_tracks is None


def test_checksum_applies_to_the_track_dbc():
  from opendbc.can.dbc import get_checksum_state
  assert get_checksum_state(rt.DBC_NAME) is not None


def test_the_radar_interface_keeps_the_stock_output_while_no_tracks_arrive():
  """snjvirtual/sp: with the setting on, and no 0x210-0x21F frames on the bus (another car, another harness), the interface keeps
  publishing what it published before (the single-lead path), and nothing raises."""
  from opendbc.car import structs
  from opendbc.car.hyundai.interface import CarInterface
  from opendbc.car.hyundai.radar_interface import RadarInterface
  from opendbc.car.hyundai.values import CAR
  from opendbc.sunnypilot.car.hyundai.values import HyundaiFlagsSP
  CP = CarInterface.get_params(CAR.KIA_SPORTAGE_5TH_GEN, {0: {}, 1: {}, 2: {}}, [], True, False, False)
  CP_SP = structs.CarParamsSP()
  CP_SP.flags |= HyundaiFlagsSP.RADAR_TRACKS_CANFD.value
  ri = RadarInterface(CP, CP_SP)
  assert ri.canfd_tracks is not None and not ri.canfd_tracks.alive
  for _ in range(10):
    ri.update([])  # no frames: no crash, the stock path answers
  CP_SP_off = structs.CarParamsSP()
  assert RadarInterface(CP, CP_SP_off).canfd_tracks is None

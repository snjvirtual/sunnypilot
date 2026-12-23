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
    CP_SP.flags |= HyundaiFlagsSP.RADAR_TRACKS.value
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


def test_quality_fields_are_passed_on():
  RI, CP = setup()
  packer = CANPacker(rt.DBC_NAME)
  target = dict(car_target(30.0, 0.0, -20.0), TRACK_QUALITY=101, AGE=200, COAST_AGE=3, MOTION_STATE=4)
  out = RI.update([(0, cycle_frames(packer, RI.canfd_tracks.bus, 0, {(0x215, 2): target}))])
  p, = out.points
  assert (p.trackQuality, p.age, p.coastAge, p.motionState) == (101, 200, 3, 4)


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
  CP_SP.flags |= HyundaiFlagsSP.RADAR_TRACKS.value
  ri = RadarInterface(CP, CP_SP)
  assert ri.canfd_tracks is not None and not ri.canfd_tracks.alive
  for _ in range(10):
    ri.update([])  # no frames: no crash, the stock path answers
  CP_SP_off = structs.CarParamsSP()
  assert RadarInterface(CP, CP_SP_off).canfd_tracks is None


# ---------------------------------------------------------------------------------------------------- upstream's structure (Dec 16)

def fw(ecu, version):
  from opendbc.car import structs
  f = structs.CarParams.CarFw()
  f.ecu, f.fwVersion = ecu, version
  return f


def test_lateral_sign_from_the_radar_firmware():
  from opendbc.car import structs
  Ecu = structs.CarParams.Ecu
  sportage = fw(Ecu.fwdRadar, b'\xf1\x00NQ5__               1.01 1.03 99110-P1000         ')
  assert rt.radar_lat_sign([sportage]) == -1.0  # positive right: yRel = -LAT_DIST, as decoded on the Sportage
  assert rt.radar_lat_sign([fw(Ecu.fwdRadar, b'\xf1\x00CV1_ RDR -----      1.00 1.01 99110-CV000         ')]) == 1.0
  assert rt.radar_lat_sign([fw(Ecu.fwdCamera, b'\xf1\x00NQ5__ x')]) is None


def test_detection_needs_every_track_message_at_its_size():
  fp = {1: {a: 32 for a in range(0x210, 0x220)}}
  assert rt.tracks_on_bus(fp, 1)
  assert not rt.tracks_on_bus({1: {a: 32 for a in range(0x210, 0x21F)}}, 1)  # one missing
  assert not rt.tracks_on_bus({1: {a: 24 for a in range(0x210, 0x220)}}, 1)  # another layout's size


def test_only_the_used_signals_are_decoded_and_counters_are_ignored():
  ri, CP = setup()
  parser = ri.canfd_tracks.parser
  names = {s.name for st in parser.message_states.values() for s in st.signals}
  assert "1_LONG_DIST" in names and "2_OBJECT_ID" in names and "1_REL_ACCEL" in names
  assert "2_TRACK_QUALITY" in names and "1_RCS" not in names and "1_RANGE_MODE" not in names
  assert all(st.ignore_counter for st in parser.message_states.values())


def test_the_setting_gates_the_detected_tracks():
  from opendbc.car import structs
  from opendbc.sunnypilot.car import interfaces as spi
  CP = HyundaiInterface.get_non_essential_params(CAR_NAME)
  for wanted, expect in ((True, True), (False, False)):
    CP_SP = structs.CarParamsSP()
    CP_SP.flags = int(HyundaiFlagsSP.RADAR_TRACKS)  # detected
    spi._initialize_hyundai_canfd_radar_tracks(CP, CP_SP, {"AnticipationRadarTracks": wanted})
    assert bool(CP_SP.flags & HyundaiFlagsSP.RADAR_TRACKS) == expect


def test_radar_and_aeb_flags_do_not_share_a_bit():
  assert HyundaiFlagsSP.RADAR_TRACKS & HyundaiFlagsSP.AEB_PASSTHROUGH == 0
  bits = [int(f) for f in HyundaiFlagsSP]
  assert len(bits) == len(set(bits))


def test_the_interface_detects_the_sportages_tracks():
  from opendbc.car import gen_empty_fingerprint, structs
  from opendbc.car.hyundai.hyundaicanfd import CanBus
  Ecu = structs.CarParams.Ecu
  car_fw = [fw(Ecu.fwdRadar, b'\xf1\x00NQ5__               1.01 1.03 99110-P1000         ')]
  fp = gen_empty_fingerprint()
  CP = HyundaiInterface.get_params(CAR_NAME, fp, car_fw, True, False, False)
  acan = CanBus(None, fp).ACAN
  assert not HyundaiInterface.get_params_sp(CP, CAR_NAME, fp, car_fw, True, False, False).flags & HyundaiFlagsSP.RADAR_TRACKS
  fp[acan].update({a: 32 for a in range(0x210, 0x220)})
  CP = HyundaiInterface.get_params(CAR_NAME, fp, car_fw, True, False, False)
  assert HyundaiInterface.get_params_sp(CP, CAR_NAME, fp, car_fw, True, False, False).flags & HyundaiFlagsSP.RADAR_TRACKS

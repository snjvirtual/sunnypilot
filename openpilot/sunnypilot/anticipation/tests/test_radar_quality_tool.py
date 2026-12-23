"""tools/c3xl_radar_quality.py on a made-up log: raw CAN frames in, the report out."""
import importlib.util
from pathlib import Path

from opendbc.can import CANPacker
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.values import CAR
from opendbc.sunnypilot.car.hyundai import radar_tracks_canfd as rt
from opendbc.sunnypilot.car.hyundai.tests.test_radar_tracks_canfd import car_target, cycle_frames
from openpilot.cereal import log

spec = importlib.util.spec_from_file_location("radar_quality", Path(__file__).parents[4] / "tools/c3xl_radar_quality.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

V_EGO = 15.0


def events(seconds=5.0):
  CP = CarInterface.get_non_essential_params(CAR.KIA_SPORTAGE_5TH_GEN)
  bus = rt.CanFdRadarTracks(CP).bus
  packer = CANPacker(rt.DBC_NAME)

  def new(which, t):
    e = log.Event.new_message(logMonoTime=int(t * 1e9))
    return e, e.init(which)

  e = log.Event.new_message(logMonoTime=1)
  e.carParams = CP
  yield e.as_reader()
  for k in range(int(seconds * 20)):
    t = 1 + k * 0.05
    e, cs = new("carState", t)
    cs.vEgo = V_EGO
    yield e.as_reader()
    for which in ("carControl", "radarState"):
      yield new(which, t)[0].as_reader()
    targets = {(0x210, 1): dict(car_target(40.0, 3.5, -30.0, obj=1), TRACK_QUALITY=100, MOTION_STATE=4),        # oncoming
               (0x211, 1): dict(car_target(30.0, 1.0, 0.0, obj=2, lat_v=4.0), TRACK_QUALITY=20, MOTION_STATE=2)}  # says it moves, doesn't
    frames = cycle_frames(packer, bus, k, targets)
    e = log.Event.new_message(logMonoTime=int((t + 0.01) * 1e9))
    e.can = [{"address": a, "dat": d, "src": b} for a, d, b in frames]
    yield e.as_reader()
    yield new("modelV2", t + 0.02)[0].as_reader()


def test_report_separates_the_groups():
  an = tool.Analysis()
  an.segment(events())
  rep = an.report()
  assert rep["radar_cycles"] == 100 and rep["points"] == 200 and not rep["filter_failed"]
  assert rep["trackQuality"]["consistent"]["p50"] == 100 and rep["trackQuality"]["inconsistent"]["p50"] == 20
  assert rep["motion_state_vs_ground_speed"] == {"moving / moving": 100, "oncoming / oncoming": 100}
  assert 0.4 < rep["share_rejected_at_mps"]["1.0"] < 0.6
  assert abs(rep["hours_moving"] * 3600 - 5) < 2  # rounded to 3 decimals of an hour


def test_mismatch_breakdown():
  an = tool.Analysis()
  an.segment(events())
  rep = an.report()
  assert rep["mismatch_by_motion_state"]["oncoming"]["rejected"] == 0 and rep["mismatch_by_motion_state"]["moving"]["rejected"] == 1
  assert rep["mismatch_by_sideways_speed"]["2.0+ m/s"]["rejected"] == 1
  assert set(rep["mismatch_by_distance"]) == {"20-50 m"}


def test_caution_events_carry_their_place(monkeypatch):
  def step(policy, t, v_ego, tracks, *a, **k):  # caution from 2 s to 3 s after the start, by the oncoming track
    policy.cut_in_id, policy.reason = int(tracks[0][0]) if len(tracks) else -1, "test"
    return 3.0 <= t < 4.0
  monkeypatch.setattr("openpilot.sunnypilot.anticipation.providers.radar.RadarPolicy.step", step)
  an = tool.Analysis()
  an.segment(events(), "r--1")
  e, = an.report()["caution_events"]
  assert e["log"] == "r--1" and e["seen"] == "both" and e["filtered_starts_later_s"] == 0
  assert abs(e["start"] - 2.0) < 0.1 and abs(e["end"] - 2.95) < 0.1 and e["distance"] == 40.0 and e["left"] == -3.5


def test_events_of_the_two_runs_are_matched():
  ev = lambda a, b: {"start": a, "end": b}  # noqa: E731
  out = tool.compare_events([ev(1, 3), ev(10, 12)], [ev(2, 3), ev(20, 22)])
  assert [e["seen"] for e in out] == ["both", "only without the filter", "only with the filter"]
  assert out[0]["filtered_starts_later_s"] == 1


def test_a_log_without_car_params_uses_the_previous_one():
  an = tool.Analysis()
  an.segment(events())
  an.segment(e for e in events() if e.which() != "carParams")
  assert an.report()["radar_cycles"] == 200


def test_one_log_per_segment_in_drive_order(tmp_path):
  for seg, names in (("r--10", ["rlog.zst"]), ("r--2", ["rlog", "rlog.zst"]), ("r--3", ["qlog.zst"])):
    (tmp_path / seg).mkdir()
    for n in names:
      (tmp_path / seg / n).touch()
  assert [str(p.relative_to(tmp_path)) for p in tool.logs_in([tmp_path])] == ["r--2/rlog.zst", "r--10/rlog.zst"]

"""snjvirtual/sunnypilot: driveuploadd's gates (parked / Onroad Uploads) and one-time setup, with stand-in params."""
import pytest

from openpilot.system.manager import process_config as pc


class P:
  def __init__(self, **v):
    self.v = v
    self.writes = []

  def get_bool(self, k):
    return self.v[k]

  def put_bool(self, k, x):
    self.v[k] = x
    self.writes.append((k, x))


@pytest.fixture
def daemon():
  import openpilot.sunnypilot.driveupload.driveuploadd as d
  return d


def test_manager_gate_parked_always_driving_only_with_the_toggle():
  assert pc.drive_upload_ok(False, P(OnroadUploads=False), None)
  assert pc.drive_upload_ok(False, P(OnroadUploads=True), None)
  assert not pc.drive_upload_ok(True, P(OnroadUploads=False), None)
  assert pc.drive_upload_ok(True, P(OnroadUploads=True), None)


def test_daemon_gate_matches(daemon):
  assert daemon.uploads_allowed(P(IsOffroad=True, OnroadUploads=False))
  assert not daemon.uploads_allowed(P(IsOffroad=False, OnroadUploads=False))
  assert daemon.uploads_allowed(P(IsOffroad=False, OnroadUploads=True))


def test_onroad_uploads_is_switched_off_once_then_left_to_the_user(daemon, tmp_path, monkeypatch):
  monkeypatch.setattr(daemon, "EXTRA", tmp_path)
  p = P(OnroadUploads=True)  # the params table's default
  assert daemon.init_onroad_uploads(p) is True and p.v["OnroadUploads"] is False
  p.v["OnroadUploads"] = True  # the user switches it on in Settings
  assert daemon.init_onroad_uploads(p) is False and p.v["OnroadUploads"] is True


def test_host_validation(daemon):
  for ok in ("100.101.102.103:8765", "pc.tail1234.ts.net:8765", "pc:80"):
    assert daemon.valid_host(ok)
  for bad in ("", "100.1.1.1", "100.1.1.1:", "a b:80", "x:99999", "http://x:80", "x:0", "evil.com/path:80"):
    assert not daemon.valid_host(bad)


def test_process_is_registered_for_c3xl_only():
  import inspect
  src = inspect.getsource(pc)
  assert '"driveuploadd"' in src and "drive_upload_ok, enabled=C3XL" in src


class CPStub:
  def __init__(self, notCar=False):
    self.notCar = notCar


def test_logging_starts_with_comma_on_the_c3xl_even_parked(monkeypatch):
  monkeypatch.setattr(pc, "C3XL", True)
  assert pc.logging(False, P(DisableLogging=False), CPStub())  # parked, car off: still logging
  assert pc.logging(True, P(DisableLogging=False), CPStub())
  assert not pc.logging(False, P(DisableLogging=True), CPStub(notCar=True))  # the existing DisableLogging switch still wins
  assert pc.started_or_c3xl(False, P(), CPStub()) and pc.started_or_c3xl(True, P(), CPStub())


def test_logging_elsewhere_is_unchanged(monkeypatch):
  monkeypatch.setattr(pc, "C3XL", False)
  assert not pc.logging(False, P(DisableLogging=False), CPStub())
  assert pc.logging(True, P(DisableLogging=False), CPStub())
  assert not pc.started_or_c3xl(False, P(), CPStub())


def test_cameras_and_encoders_stay_onroad_only():
  """Parked logging is data only: camerad/encoderd (heat, power) still run only when the car is on."""
  import inspect
  src = inspect.getsource(pc)
  assert '["./encoderd"], only_onroad' in src
  assert '["./camerad"], or_(driverview, livestream)' in src

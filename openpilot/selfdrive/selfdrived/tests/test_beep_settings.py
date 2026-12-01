"""snjvirtual/sp: per-alert beeper settings (stdlib only)."""
from openpilot.selfdrive.selfdrived import beep_settings as bs


def test_defaults_when_missing_or_corrupt(tmp_path):
  path = tmp_path / "BeepAlerts.json"
  assert bs.load(path) == bs.defaults()
  path.write_text("{not json")
  assert bs.load(path) == bs.defaults()


def test_set_alert_roundtrip_and_unknown_keys_ignored(tmp_path):
  path = tmp_path / "BeepAlerts.json"
  bs.set_alert("prompt", False, path)
  bs.set_alert("bogus", True, path)
  loaded = bs.load(path)
  assert loaded["prompt"] is False and loaded["engage"] is True and "bogus" not in loaded


def test_test_request_is_consumed_once(tmp_path):
  path = tmp_path / "BeepTest"
  bs.request_test("engage", path)
  assert bs.take_test_request(path) == "engage"
  assert bs.take_test_request(path) is None
  bs.request_test("nope", path)
  assert bs.take_test_request(path) is None


def test_every_alert_has_a_pattern():
  for name, (title, desc, default, pattern) in bs.ALERTS.items():
    assert title and desc and isinstance(default, bool) and pattern and all(on > 0 for on, _ in pattern)

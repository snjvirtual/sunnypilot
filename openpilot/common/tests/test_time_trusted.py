"""snjvirtual/sunnypilot: only an NTP-synced or GPS-set clock is trusted (it is told to the u-blox)."""
from openpilot.common import time_helpers as th


def test_trusted_needs_ntp_or_gps_flag(monkeypatch, tmp_path):
  monkeypatch.setattr(th, "NTP_SYNCED_FLAG", tmp_path / "synchronized")
  monkeypatch.setattr(th, "GPS_TIME_FLAG", tmp_path / "gps_time_set")
  monkeypatch.setattr(th, "system_time_valid", lambda: True)  # a seeded clock looks valid
  assert not th.system_time_trusted()
  (tmp_path / "synchronized").touch()
  assert th.system_time_trusted()
  (tmp_path / "synchronized").unlink()
  (tmp_path / "gps_time_set").touch()
  assert th.system_time_trusted()
  monkeypatch.setattr(th, "system_time_valid", lambda: False)
  assert not th.system_time_trusted()

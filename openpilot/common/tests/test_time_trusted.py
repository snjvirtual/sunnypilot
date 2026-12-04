"""snjvirtual/sunnypilot: only an NTP-synced or GPS-set clock is trusted (it is told to the u-blox)."""
from openpilot.common import time_helpers as th


def test_trusted_needs_ntp_or_gps_flag(monkeypatch, tmp_path):
  monkeypatch.setattr(th, "NTP_SYNCED_FLAG", tmp_path / "synchronized")
  monkeypatch.setattr(th, "GPS_TIME_FLAG", tmp_path / "gps_time_set")
  monkeypatch.setattr(th, "HTTP_TIME_FLAG", tmp_path / "http_time_set")
  monkeypatch.setattr(th, "system_time_valid", lambda: True)  # a seeded clock looks valid
  assert not th.system_time_trusted()
  (tmp_path / "synchronized").touch()
  assert th.system_time_trusted()
  (tmp_path / "synchronized").unlink()
  (tmp_path / "gps_time_set").touch()
  assert th.system_time_trusted()
  (tmp_path / "gps_time_set").unlink()
  (tmp_path / "http_time_set").touch()  # timed set it from web servers
  assert th.system_time_trusted()
  monkeypatch.setattr(th, "system_time_valid", lambda: False)
  assert not th.system_time_trusted()


def test_time_is_sent_to_a_device_once_the_clock_becomes_trusted():
  """pigeond starts at boot, before NTP/web/GPS set the clock: it sends the time when that happens, once."""
  sent = []
  trusted = {"v": False}
  send = lambda: sent.append(1) or True  # noqa: E731
  assert th.send_when_trusted(send, False, lambda: trusted["v"]) is False and not sent
  trusted["v"] = True
  assert th.send_when_trusted(send, False, lambda: trusted["v"]) is True and len(sent) == 1
  assert th.send_when_trusted(send, True, lambda: True) is True and len(sent) == 1


def test_failed_send_is_retried():
  def boom():
    raise TimeoutError("no ack")
  assert th.send_when_trusted(boom, False, lambda: True) is False
  assert th.send_when_trusted(lambda: True, False, lambda: True) is True

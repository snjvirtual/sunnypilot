"""snjvirtual C3XL: pigeond looks at the clock (and retries sending the time) at most every 2 s, not on every receive pass."""
import pytest


def test_the_clock_is_checked_at_most_every_two_seconds(monkeypatch):
  pigeond = pytest.importorskip("openpilot.system.ubloxd.pigeond")
  checks, sends = [], []
  monkeypatch.setattr(pigeond, "_time_checked_at", -1e9)
  monkeypatch.setattr(pigeond, "system_time_trusted", lambda: checks.append(1) or True)
  monkeypatch.setattr(pigeond, "send_time", lambda p: sends.append(1) or (_ for _ in ()).throw(TimeoutError()))
  t = 100.0
  for _ in range(5000):  # 5 s of a 1 kHz receive loop, every send failing
    pigeond.maybe_send_time(None, False, now=t)
    t += 0.001
  assert len(checks) == len(sends) == 3
  assert pigeond.maybe_send_time(None, True, now=t) is True

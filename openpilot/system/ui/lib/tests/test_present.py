"""snjvirtual C3XL: msgq's wake-up signal (SIGUSR2) must not cut the wait for the display rotator short (kernel: "fail dqbuf")."""
import signal
import threading

import pytest

from openpilot.system.ui.lib import application
from openpilot.system.ui.lib.application import GuiApplication


@pytest.fixture
def woken():
  seen: list[int] = []
  previous = signal.signal(signal.SIGUSR2, lambda s, _: seen.append(s))
  yield seen
  signal.signal(signal.SIGUSR2, previous)


def _blocked() -> bool:
  return signal.SIGUSR2 in signal.pthread_sigmask(signal.SIG_BLOCK, [])


def test_message_signal_waits_until_the_frame_is_out(monkeypatch, woken):
  during = []

  def end_drawing():
    signal.pthread_kill(threading.get_ident(), signal.SIGUSR2)  # as msgq does for each new message
    during.append((_blocked(), list(woken)))

  monkeypatch.setattr(application.rl, "end_drawing", end_drawing)
  GuiApplication._present()
  assert during == [(True, [])]
  assert woken == [signal.SIGUSR2]  # delivered after the frame, not lost
  assert not _blocked()


def test_signal_mask_is_restored_when_drawing_fails(monkeypatch, woken):
  def end_drawing():
    raise RuntimeError

  monkeypatch.setattr(application.rl, "end_drawing", end_drawing)
  with pytest.raises(RuntimeError):
    GuiApplication._present()
  assert not _blocked()


def test_a_mask_that_already_holds_the_signal_is_kept(monkeypatch, woken):
  monkeypatch.setattr(application.rl, "end_drawing", lambda: None)
  before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})
  try:
    GuiApplication._present()
    assert _blocked()
  finally:
    signal.pthread_sigmask(signal.SIG_SETMASK, before)

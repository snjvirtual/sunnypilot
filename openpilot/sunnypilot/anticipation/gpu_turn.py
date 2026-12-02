"""
snjvirtual/sp: one camera network at a time on the device's GPU.

speedvisiond (speed signs) and trafficlightd (traffic lights) both run their networks in the gap right after the driving
model's output, when the GPU is free until the next frame. Without coordination both would start in the same gap and
overrun it. A file lock serializes them. The protocol, the same in both daemons:
  1. prepare the input on the CPU,
  2. wait for the next modelV2 (the driving model has just freed the GPU),
  3. acquire the turn, run every network of this frame, release it.
speedvisiond waits up to 30 ms for the turn and then runs anyway (it ran alone before this existed); trafficlightd waits
at most 15 ms and otherwise skips its frame, which is always better than delaying the driving model's next run.
"""
import contextlib
import os
import time

LOCK_PATH = os.environ.get("GPU_TURN_LOCK", "/dev/shm/sp_gpu_turn.lock" if os.path.isdir("/dev/shm") else "")

try:
  import fcntl
except ImportError:  # Windows: no lock, nothing else shares a GPU there
  fcntl = None


class GpuTurn:
  def __init__(self, path: str = LOCK_PATH):
    self.path = path
    self.fd: int | None = None
    self.held = False

  def acquire(self, timeout: float) -> bool:
    """True with the turn (or where there is no lock), False when another network kept it for `timeout` seconds."""
    if self.held:
      return True
    if fcntl is None or not self.path:
      self.held = True
      return True
    if self.fd is None:
      self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
    deadline = time.monotonic() + timeout
    while True:
      try:
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.held = True
        return True
      except BlockingIOError:
        if time.monotonic() >= deadline:
          return False
        time.sleep(0.001)

  def release(self) -> None:
    if self.held and fcntl is not None and self.fd is not None:
      fcntl.flock(self.fd, fcntl.LOCK_UN)
    self.held = False

  def close(self) -> None:
    self.release()
    if self.fd is not None:
      os.close(self.fd)
      self.fd = None


@contextlib.contextmanager
def gpu_turn(timeout: float = 0.015, path: str = LOCK_PATH):
  """Yields True with the turn, False when another network kept it for `timeout` seconds (skip this frame then)."""
  turn = GpuTurn(path)
  try:
    yield turn.acquire(timeout)
  finally:
    turn.close()

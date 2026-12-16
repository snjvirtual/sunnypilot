# ruff: noqa: TID251  (wall-clock: file ages and the status file's time)
"""snjvirtual/sunnypilot: uploads drives and logs to the PC receiver, in chunks, verified, resumable.

Rules (the user's requirements):
- a file counts as uploaded only after the PC verified its whole-file sha256; only then is it marked (xattr), and nothing
  is ever deleted here: the device's own deleter frees space as before (oldest first)
- oldest drive first, all files of a segment together; files still being written (.lock) are left alone
- the PC can be off, paused or unreachable: nothing is lost, we just wait and try again
- no openpilot imports here: the whole thing is testable on a PC
"""
import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from openpilot.sunnypilot.driveupload.client import CHUNK, Client, UploadError

UPLOADED_ATTR = "user.c3xl_uploaded"  # value: the file's size when it was verified
MIN_AGE_S = 3.0  # a file touched this recently may still be written
MAX_FILE_FAILURES = 3


def listdir_by_creation(root: str | Path) -> list[str]:
  """Segment folders oldest first (same order as the device's deleter: route, then segment number)."""
  try:
    names = [f for f in os.listdir(root) if os.path.isdir(os.path.join(root, f))]
  except OSError:
    return []
  return sorted(names, key=lambda d: [s.rjust(10, "0") for s in d.rsplit("--", 1)])


def is_uploaded(path: Path) -> bool:
  try:
    return os.getxattr(path, UPLOADED_ATTR) == str(path.stat().st_size).encode()
  except OSError:
    return False


def mark_uploaded(path: Path) -> None:
  os.setxattr(path, UPLOADED_ATTR, str(path.stat().st_size).encode())


def sha256_of(path: Path) -> str:
  h = hashlib.sha256()
  with open(path, "rb") as f:
    for block in iter(lambda: f.read(1 << 20), b""):
      h.update(block)
  return h.hexdigest()


def state_of(e: UploadError) -> str:
  if e.kind == "paused" and e.detail == "limit":
    return "pc_limit"
  return {"unreachable": "waiting_pc", "paused": "paused", "auth": "auth_error", "full": "pc_full"}.get(e.kind, "waiting_pc")


class DriveUploader:
  def __init__(self, client: Client, root: str | Path, status_path: str | Path | None = None,
               allowed: Callable[[], bool] = lambda: True, rate: Callable[[], float | None] = lambda: None,
               sleep: Callable[[float], None] = time.sleep, mark: Callable[[Path], None] = mark_uploaded,
               uploaded: Callable[[Path], bool] = is_uploaded, chunk: int = CHUNK, log: Callable[[str], None] = lambda m: None,
               pc: str = "", pcs: int = 1):
    self.client, self.root = client, Path(root)
    self.status_path = Path(status_path) if status_path else None
    self.allowed, self.rate, self.sleep = allowed, rate, sleep
    self.mark, self.uploaded, self.chunk, self.log = mark, uploaded, chunk, log
    self.pc, self.pcs = pc, pcs  # the receiver's name for the UI ("" = unnamed) and how many receivers are set up
    self.failures: dict[str, int] = {}
    self.stats = {"files_uploaded": 0, "bytes_uploaded": 0}
    self.last_status: tuple[str, dict] | None = None

  # ---- status ----------------------------------------------------------------------------------------------------
  def write_status(self, state: str, **extra) -> None:
    self.last_status = (state, extra)
    if self.status_path is None:
      return
    where = {"pc": self.pc, "pcs": self.pcs} if (self.pc or self.pcs > 1) else {}
    try:
      self.status_path.parent.mkdir(parents=True, exist_ok=True)
      tmp = self.status_path.with_suffix(".tmp")
      tmp.write_text(json.dumps({"state": state, "time": time.time(), **self.stats, **where, **extra}))
      os.replace(tmp, self.status_path)
    except OSError:
      pass

  def rewrite_status(self) -> None:
    """Write this uploader's last status again (another receiver's write came after it)."""
    if self.last_status is not None:
      state, extra = self.last_status
      self.write_status(state, **extra)

  # ---- what to send ----------------------------------------------------------------------------------------------
  def pending(self, segments: list[str]) -> list[tuple[str, Path]]:
    out = []
    now = time.time()
    for seg in segments:
      d = self.root / seg
      try:
        names = sorted(os.listdir(d))
      except OSError:
        continue
      # a segment still being recorded is left alone as a whole, as upstream's uploader does: loggerd marks it with
      # rlog.lock (for rlog.zst and qlog.zst) and each video writer with <name>.lock
      if any(name.endswith(".lock") for name in names):
        continue
      for name in names:
        p = d / name
        if name.endswith((".tmp", ".part")) or not p.is_file():
          continue
        try:
          if now - p.stat().st_mtime < MIN_AGE_S or self.failures.get(f"{seg}/{name}", 0) >= MAX_FILE_FAILURES:
            continue
        except OSError:
          continue
        if not self.uploaded(p):
          out.append((seg, p))
    return out

  # ---- one file --------------------------------------------------------------------------------------------------
  def upload_file(self, seg: str, path: Path) -> bool:
    """True when the PC verified the whole file (and it is now marked). UploadError: the caller waits and retries."""
    rel = f"{seg}/{path.name}"
    size = path.stat().st_size
    digest = sha256_of(path)
    if path.stat().st_size != size:
      return False  # still growing after all
    info = self.client.status(rel, size, self.chunk, digest)
    have = set(info.get("have", [])) if info.get("state") != "done" else None
    if have is not None:
      count = max(1, -(-size // self.chunk))
      with open(path, "rb") as f:
        for index in range(count):
          if index in have:
            continue
          if not self.allowed():
            raise UploadError("unreachable", "uploads not allowed right now")
          f.seek(index * self.chunk)
          data = f.read(self.chunk)
          t0 = time.monotonic()
          self._send_chunk(rel, size, index, data)
          self.stats["bytes_uploaded"] += len(data)
          if (limit := self.rate()):
            self.sleep(max(0.0, len(data) / limit - (time.monotonic() - t0)))
      if path.stat().st_size != size:
        return False
      if not self.client.finish(rel, size, digest, self.chunk):
        self.failures[rel] = self.failures.get(rel, 0) + 1
        self.log(f"the PC rejected the checksum of {rel}")
        return False
    self.mark(path)
    self.failures.pop(rel, None)
    self.stats["files_uploaded"] += 1
    return True

  def _send_chunk(self, rel: str, size: int, index: int, data: bytes) -> None:
    digest = hashlib.sha256(data).hexdigest()
    for attempt in range(3):
      try:
        self.client.put_chunk(rel, size, index, data, digest, self.chunk)
        return
      except UploadError as e:
        if e.kind != "rejected" or attempt == 2:
          raise
        self.sleep(1.0)

  # ---- one pass --------------------------------------------------------------------------------------------------
  def step(self) -> str:
    """One pass over everything pending. Returns: idle, uploaded, waiting_pc, paused, pc_full, auth_error, stopped."""
    try:
      info = self.client.ping()
    except UploadError as e:
      state = state_of(e)
      self.write_status(state, error=str(e))
      return state
    if info.get("paused"):  # the tray switch or the folder size limit: don't even read the files
      state = "pc_limit" if info.get("reason") == "limit" else "paused"
      self.write_status(state, used_bytes=info.get("used"), limit_bytes=info.get("limit"))
      return state
    segments = listdir_by_creation(self.root)
    try:
      if segments:
        self.client.inventory(segments)
      todo = self.pending(segments)
      if not todo:
        self.write_status("idle", pending_files=0)
        return "idle"
      left = sum(p.stat().st_size for _, p in todo if p.exists())
      self.write_status("uploading", pending_files=len(todo), pending_bytes=left)
      for n, (seg, path) in enumerate(todo):
        if not self.allowed():
          self.write_status("stopped", pending_files=len(todo) - n)
          return "stopped"
        try:
          self.upload_file(seg, path)
        except OSError as e:  # deleted by the deleter meanwhile, or unreadable: next
          self.log(f"skipping {seg}/{path.name}: {e}")
          continue
        left = max(0, left - path.stat().st_size) if path.exists() else left
        self.write_status("uploading", pending_files=len(todo) - n - 1, pending_bytes=left)
    except UploadError as e:
      state = state_of(e)
      self.write_status(state, error=str(e))
      return state
    self.write_status("uploaded", pending_files=len(self.pending(listdir_by_creation(self.root))))
    return "uploaded"

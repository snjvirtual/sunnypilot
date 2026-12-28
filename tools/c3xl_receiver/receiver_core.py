# ruff: noqa: TID251  (wall-clock times: file ages, activity)
"""snjvirtual/sunnypilot: the PC side of the drive/log upload (storage rules, no network, no UI).

A file arrives in chunks into <name>.part (+ <name>.part.json: which chunks were received AND checked). Only a finish
whose whole-file sha256 matches renames it to its real name, so a file with its real name is always complete and
verified. A partial file is never mistaken for a finished one, and an interrupted transfer resumes from the last
verified chunk. Standard library only: runs on any Python 3.9+.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_CHUNK = 16 * 1024 * 1024
ABANDON_GRACE_S = 600
LIMIT_ROOM = 1 << 20  # "at the limit" for the status shown to the device: less than this much room left
RESCAN_S = 300.0  # the folder size is tracked as files arrive and re-measured from disk this often
PART = ".part"
MANIFEST = ".part.json"


class ProtocolError(Exception):
  def __init__(self, status: int, message: str):
    super().__init__(message)
    self.status, self.message = status, message


def split_rel(rel: str) -> tuple[str, str]:
  """"<segment>/<name>" -> (segment, name); anything else (paths, .., absolute, backslashes, odd characters) is refused."""
  parts = rel.split("/") if isinstance(rel, str) else []
  if len(parts) != 2 or not all(NAME_RE.match(p) for p in parts) or ".." in rel:
    raise ProtocolError(400, "bad file name")
  if parts[1].endswith((PART, MANIFEST)):
    raise ProtocolError(400, "bad file name")
  return parts[0], parts[1]


def sha256_file(path: Path) -> str:
  h = hashlib.sha256()
  with open(path, "rb") as f:
    for block in iter(lambda: f.read(1 << 20), b""):
      h.update(block)
  return h.hexdigest()


class Store:
  def __init__(self, root: Path, min_free: int = 2 * 1024**3, abandon_grace_s: float = ABANDON_GRACE_S,
               limit_bytes=lambda: 0):
    self.root = Path(root)
    self.limit_bytes = limit_bytes  # callable: max size of the whole drives folder in bytes, 0 = no limit
    self._used = None
    self._scanned = 0.0
    self._size_lock = threading.Lock()
    self.min_free = min_free
    self.abandon_grace_s = abandon_grace_s
    self.root.mkdir(parents=True, exist_ok=True)
    self._locks: dict[str, threading.Lock] = {}
    self._sha_cache: dict[tuple, str] = {}
    self._guard = threading.Lock()
    self.received_bytes = 0
    self.last_activity = 0.0

  def set_root(self, new_root: Path) -> None:
    self.root = Path(new_root)
    self.root.mkdir(parents=True, exist_ok=True)
    self.forget_size()

  # ---- folder size limit ------------------------------------------------------------------------------------------
  def _scan(self) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(self.root):
      for name in files:
        try:
          total += os.stat(os.path.join(dirpath, name)).st_size
        except OSError:
          pass
    return total

  def used_bytes(self) -> int:
    """Everything in the drives folder (complete files, partial files at their full size, whatever else is there)."""
    with self._size_lock:
      if self._used is None or time.monotonic() - self._scanned > RESCAN_S:
        self._used = self._scan()
        self._scanned = time.monotonic()
      return self._used

  def forget_size(self) -> None:
    with self._size_lock:
      self._used = None

  def _grow(self, n: int) -> None:
    with self._size_lock:
      if self._used is not None:
        self._used += n

  def limit(self) -> int:
    try:
      return max(0, int(self.limit_bytes() or 0))
    except (TypeError, ValueError):
      return 0

  def limit_hit(self) -> bool:
    """True when (almost) no room is left: receiving pauses by itself, and resumes when the limit is raised or space is freed."""
    lim = self.limit()
    return lim > 0 and self.used_bytes() + min(LIMIT_ROOM, lim // 50) > lim

  def _lock(self, rel: str) -> threading.Lock:
    with self._guard:
      return self._locks.setdefault(rel, threading.Lock())

  def paths(self, rel: str) -> tuple[Path, Path, Path]:
    seg, name = split_rel(rel)
    d = self.root / seg
    return d / name, d / (name + PART), d / (name + MANIFEST)

  def free_bytes(self) -> int:
    return shutil.disk_usage(self.root).free

  # ---- manifest -------------------------------------------------------------------------------------------------
  @staticmethod
  def _read_manifest(path: Path, size: int, chunk: int) -> dict:
    try:
      m = json.loads(path.read_text())
      if m.get("size") == size and m.get("chunk") == chunk and isinstance(m.get("done"), dict):
        return m
    except (OSError, ValueError):
      pass
    return {"size": size, "chunk": chunk, "done": {}}

  @staticmethod
  def _write_manifest(path: Path, m: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(m))
    os.replace(tmp, path)

  # ---- protocol operations ---------------------------------------------------------------------------------------
  def _final_sha(self, final: Path) -> str:
    st = final.stat()
    key = (str(final), st.st_size, st.st_mtime_ns)
    if key not in self._sha_cache:
      self._sha_cache[key] = sha256_file(final)
    return self._sha_cache[key]

  def status(self, rel: str, size: int, chunk: int, sha_hex: str = "") -> dict:
    """done = the real file is here and (when the device says its sha256) has exactly that content. A file with the same
    name and size but other content, e.g. left by an earlier run, is NOT done: it is sent again and replaced, after the
    new copy has been verified."""
    final, part, manifest = self.paths(rel)
    with self._lock(rel):
      if final.is_file() and final.stat().st_size == size and (not sha_hex or self._final_sha(final) == sha_hex.lower()):
        return {"state": "done"}
      m = self._read_manifest(manifest, size, chunk)
      have = sorted(int(i) for i in m["done"]) if part.is_file() else []
      return {"state": "partial" if have else "new", "have": have}

  def put_chunk(self, rel: str, size: int, chunk: int, index: int, data: bytes, sha_hex: str) -> None:
    if not (0 < chunk <= MAX_CHUNK) or size < 0:
      raise ProtocolError(400, "bad sizes")
    count = max(1, -(-size // chunk))
    if not (0 <= index < count):
      raise ProtocolError(400, "bad chunk index")
    expected = min(chunk, size - index * chunk)
    if len(data) != expected:
      raise ProtocolError(422, "chunk length mismatch")
    if hashlib.sha256(data).hexdigest() != sha_hex.lower():
      raise ProtocolError(422, "chunk checksum mismatch")
    final, part, manifest = self.paths(rel)
    with self._lock(rel):
      m = self._read_manifest(manifest, size, chunk)
      new_file = not part.is_file() or not m["done"]
      lim = self.limit()
      if lim:
        used = self.used_bytes()
        if used >= lim or (new_file and not part.is_file() and used + size > lim):
          raise ProtocolError(503, "limit")  # the drives folder would pass its size limit: pause, never go over
      if new_file and self.free_bytes() - size < self.min_free:
        raise ProtocolError(507, "not enough free space on the PC")
      part.parent.mkdir(parents=True, exist_ok=True)
      if not part.is_file() or not m["done"]:
        m = {"size": size, "chunk": chunk, "done": {}}  # a manifest and a data file that don't match: start over
        existed = part.is_file()
        with open(part, "wb") as f:
          f.truncate(size)
        if existed:
          self.forget_size()
        else:
          self._grow(size)
      with open(part, "r+b") as f:
        f.seek(index * chunk)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
      m["done"][str(index)] = sha_hex.lower()
      self._write_manifest(manifest, m)
      self.received_bytes += len(data)
      self.last_activity = time.time()

  def finish(self, rel: str, size: int, chunk: int, sha_hex: str) -> bool:
    """True when the assembled file's sha256 matches: it then gets its real name. Otherwise the partial is dropped."""
    final, part, manifest = self.paths(rel)
    with self._lock(rel):
      if final.is_file() and final.stat().st_size == size and sha256_file(final) == sha_hex.lower():
        return True
      m = self._read_manifest(manifest, size, chunk)
      count = max(1, -(-size // chunk))  # an empty file is one empty chunk
      if not part.is_file() or len(m["done"]) != count or part.stat().st_size != size:
        raise ProtocolError(409, "chunks are missing")
      if sha256_file(part) != sha_hex.lower():
        part.unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        self.forget_size()
        return False
      replaced = final.exists()
      os.replace(part, final)
      if replaced:
        self.forget_size()
      manifest.unlink(missing_ok=True)
      self.last_activity = time.time()
      return True

  def inventory(self, segments: list[str], now: float | None = None) -> list[str]:
    """The device lists the segments it still has. Partial files of segments it no longer has (its deleter removed them)
    are deleted here, once older than the grace period (10 min); complete, verified files are kept. An empty list is ignored."""
    if not segments:
      return []
    keep = set(segments)
    now = time.time() if now is None else now
    removed = []
    for d in sorted(self.root.iterdir()):
      if not d.is_dir() or d.name in keep or not NAME_RE.match(d.name):
        continue
      for f in sorted(d.iterdir()):
        if f.name.endswith((PART, MANIFEST, MANIFEST + ".tmp")) and now - f.stat().st_mtime > self.abandon_grace_s:
          try:
            f.unlink()
            removed.append(f"{d.name}/{f.name}")
          except OSError:
            pass
      try:
        d.rmdir()  # only when nothing is left
      except OSError:
        pass
    if removed:
      self.forget_size()
    return removed

  def stats(self) -> dict:
    complete = partial = 0
    for f in self.root.glob("*/*"):
      if f.name.endswith(MANIFEST + ".tmp"):
        continue
      if f.name.endswith(PART):
        partial += 1
      elif not f.name.endswith(MANIFEST):
        complete += 1
    return {"complete_files": complete, "partial_files": partial, "received_bytes": self.received_bytes,
            "used_bytes": self.used_bytes(), "limit_bytes": self.limit()}


def move_drives(old: Path, new: Path) -> tuple[int, list[str]]:
  """Move everything in the old drives folder into the new one. Entries that already exist in the new folder are left
  where they are and reported. Call only while receiving is paused: partial files keep their manifests, so they resume."""
  moved, skipped = 0, []
  new.mkdir(parents=True, exist_ok=True)
  for child in sorted(Path(old).iterdir()):
    dest = Path(new) / child.name
    if dest.exists():
      skipped.append(child.name)
      continue
    shutil.move(str(child), str(dest))
    moved += 1
  return moved, skipped

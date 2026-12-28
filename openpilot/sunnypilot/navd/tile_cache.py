"""
snjvirtual/sp: the map tile cache of the full-screen navigation map.

Tiles are Mapbox raster tiles ("@2x", 1024 px) from the user's own Mapbox token, or OpenStreetMap tiles (tile_sources.py), kept as
files under TILE_ROOT (/data/map_tiles: outside the install, so a software update or a branch change keeps them, and apart from the
token files; one folder per source/style). `maptiled` fills the cache, the UI only reads it. The map is drawn from the cache first:
a tile that is stored is never asked for again until it is older than its source's TTL, and a failed refresh keeps the old copy.

Rules this module keeps:
- a tile is stored only when the answer is a complete image (status 200, an image type, a PNG/JPEG/WebP header): a half-written or
  error page never reaches the UI. Files are written next to their name and renamed into place.
- the number of requests is limited (per minute) and failures back off, so a bad connection or a bad token doesn't hammer Mapbox
- the cache has a size limit; the tiles unused for longest go first (a tile the screen needs again is "touched": it stays). Only
  files this module wrote (*.img under TILE_ROOT) are ever deleted. Nothing is fetched while the disk is nearly full
- the token is never logged
"""
import os
import re
import shutil
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from pathlib import Path

from openpilot.sunnypilot.navd.mapbox import MAPBOX_HOST

TILE_ROOT = Path(os.environ.get("MAP_TILE_DIR", "/data/map_tiles"))
MAX_CACHE_BYTES = 2 * 1024 * 1024 * 1024  # snjvirtual C3XL: 2 GB (was 1): tiles are now kept far longer (tile_sources.MAPBOX_TTL_S)
FREE_FLOOR_BYTES = 3 * 1024 ** 3  # no new tiles while less than this is free on /data: logs and video come first
TOUCH_EVERY_S = 3600.0
MIN_TILE_BYTES, MAX_TILE_BYTES = 200, 4 * 1024 * 1024
REQUESTS_PER_MINUTE = 90
BACKOFF_FIRST_S, BACKOFF_MAX_S = 5.0, 120.0
DENIED_PAUSE_S = 600.0
RATE_LIMIT_PAUSE_S = 60.0
SUFFIX = ".img"
Tile = tuple[int, int, int]


def style_dir(style: str) -> str:
  """A folder name for a style ("mapbox/navigation-night-v1" -> "mapbox__navigation-night-v1")."""
  return re.sub(r"[^A-Za-z0-9_.-]", "_", style.replace("/", "__"))[:120] or "style"


def tile_path(root: Path, style: str, tile: Tile) -> Path:
  z, x, y = tile
  return root / style_dir(style) / str(z) / str(x) / f"{y}{SUFFIX}"


def tile_url(style: str, tile: Tile, token: str, host: str = MAPBOX_HOST) -> str:
  z, x, y = tile
  return f"{host}/styles/v1/{style}/tiles/512/{z}/{x}/{y}@2x?access_token={urllib.parse.quote(token, safe='')}"


def looks_like_image(data: bytes) -> bool:
  return MIN_TILE_BYTES <= len(data) <= MAX_TILE_BYTES and (
    data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


class TileStore:
  def __init__(self, root: Path = TILE_ROOT, style: str = "mapbox/navigation-night-v1"):
    self.root = Path(root)
    self.style = style

  def path(self, tile: Tile) -> Path:
    return tile_path(self.root, self.style, tile)

  def has(self, tile: Tile) -> bool:
    return self.path(tile).exists()

  def age_s(self, tile: Tile, now: float | None = None) -> float:
    """Seconds since the tile was fetched (its file's modification time); infinite when it isn't stored."""
    try:
      mtime = self.path(tile).stat().st_mtime
    except OSError:
      return float("inf")
    return (time.time() if now is None else now) - mtime  # noqa: TID251  (file times are wall-clock times)

  def touch(self, tile: Tile, now: float | None = None) -> None:
    """Note that the tile is in use now: the cache keeps it longest. Only the access time moves, not the fetch time."""
    path = self.path(tile)
    try:
      stat = path.stat()
      os.utime(path, (time.time() if now is None else now, stat.st_mtime))  # noqa: TID251  (file times are wall-clock times)
    except OSError:
      pass

  def free_bytes(self) -> int:
    """Free space on the disk the cache lives on (the nearest folder that exists, when the cache is not made yet)."""
    folder = self.root
    while not folder.exists() and folder != folder.parent:
      folder = folder.parent
    try:
      return shutil.disk_usage(folder).free
    except OSError:
      return 0

  def write(self, tile: Tile, data: bytes) -> None:
    path = self.path(tile)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)

  def discard(self, tile: Tile) -> None:
    """A tile the UI couldn't decode: removed, so it is fetched again."""
    self.path(tile).unlink(missing_ok=True)

  def size_bytes(self) -> int:
    return sum(size for _, size, _ in self._files())

  def _files(self) -> list[tuple[float, int, Path]]:
    out = []
    if not self.root.is_dir():
      return out
    for path in self.root.rglob(f"*{SUFFIX}"):
      try:
        stat = path.stat()
      except OSError:
        continue
      out.append((max(stat.st_atime, stat.st_mtime), stat.st_size, path))  # when it was last used (touch) or fetched
    return out

  def prune(self, max_bytes: int = MAX_CACHE_BYTES) -> int:
    """Delete the tiles unused for longest until the cache is at 90% of its limit; returns how many went. Only *.img files under the root."""
    files = sorted(self._files())
    total = sum(size for _, size, _ in files)
    if total <= max_bytes:
      return 0
    removed, target = 0, max_bytes * 0.9
    for _, size, path in files:
      if total <= target:
        break
      try:
        path.unlink()
      except OSError:
        continue
      total -= size
      removed += 1
    return removed


class TileFetcher:
  """Fetches missing tiles politely. `get(url, timeout=)` returns an object with status_code, content and headers (requests.get)."""

  def __init__(self, store: TileStore, token_fn: Callable[[], str | None] | None, get=None, clock=time.monotonic,
               per_minute: int = REQUESTS_PER_MINUTE, host: str = MAPBOX_HOST, ttl_s: float | None = None, meter=None,
               service: str = "static_tiles"):
    self.store = store
    self.meter = meter  # mapbox_usage.UsageMeter: counts each request and stops them at the month's limit (None: no counting)
    self.service = service
    self.token_fn = token_fn
    self.ttl_s = ttl_s  # a stored tile older than this is fetched again (the old one stays until the new one is there)
    self._session = None
    self._get = get
    self.clock = clock
    self.per_minute = per_minute
    self.host = host
    self.sent: deque[float] = deque()
    self.failures = 0
    self.blocked_until = 0.0
    self.missing: set[Tile] = set()  # tiles Mapbox says don't exist
    self.last_error = ""

  def _http_get(self, url: str, headers: dict[str, str] | None = None):
    if self._get is not None:
      return self._get(url, timeout=8, **({"headers": headers} if headers else {}))
    import requests
    if self._session is None:
      self._session = requests.Session()  # one connection, reused: faster, and kinder to the server
    return self._session.get(url, timeout=8, headers=headers)

  def fresh(self, tile: Tile) -> bool:
    """Stored, and not older than the TTL."""
    return self.store.has(tile) and (self.ttl_s is None or self.store.age_s(tile) < self.ttl_s)

  def can_request(self) -> bool:
    now = self.clock()
    while self.sent and now - self.sent[0] > 60.0:
      self.sent.popleft()
    return now >= self.blocked_until and len(self.sent) < self.per_minute

  def _fail(self, pause: float | None = None) -> None:
    self.failures += 1
    self.blocked_until = self.clock() + (pause if pause is not None else min(BACKOFF_FIRST_S * 2 ** (self.failures - 1), BACKOFF_MAX_S))

  def fetch(self, tile: Tile) -> bool:
    """One tile into the store; True when it is there now. Errors are remembered in last_error (never with the token)."""
    if self.fresh(tile):
      return True
    token = self.token_fn() if self.token_fn is not None else None
    if not token or tile in self.missing or not self.can_request():
      return False
    if self.meter is not None and not self.meter.reserve(self.service):
      return False  # the month's limit: no request until the next month
    self.sent.append(self.clock())
    try:
      response = self._http_get(tile_url(self.store.style, tile, token, self.host))
    except Exception as e:  # network trouble of any kind
      self.last_error = type(e).__name__
      self._fail()
      return False
    status = response.status_code
    if status == 200 and "image" in str(response.headers.get("Content-Type", "image")).lower() and looks_like_image(response.content):
      self.store.write(tile, response.content)
      self.failures = 0
      self.last_error = ""
      return True
    self.last_error = f"HTTP {status}"
    if status in (401, 403):
      self._fail(DENIED_PAUSE_S)  # the token can't read style tiles: don't keep asking
    elif status == 429:
      self._fail(RATE_LIMIT_PAUSE_S)
    elif status == 404:
      self.missing.add(tile)
    else:
      self._fail()
    return False

  def fetch_missing(self, tiles: list[Tile], limit: int = 4) -> int:
    """Fetch up to `limit` of the tiles that aren't stored yet, in the order given; returns how many arrived."""
    got = 0
    asked = 0
    for tile in tiles:
      if asked >= limit or not self.can_request():
        break
      if self.fresh(tile) or tile in self.missing:
        continue
      asked += 1
      got += self.fetch(tile)
      if self.clock() < self.blocked_until:
        break
    return got

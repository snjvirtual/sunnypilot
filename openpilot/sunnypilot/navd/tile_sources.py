"""
snjvirtual/sp: where the full-screen navigation map's tiles come from (Settings > Display > Map Source).

- Mapbox (default): the user's own Mapbox token, navigation day/night styles, 1024 px tiles; the tiles ahead on the route are fetched
  early, so the map is ready before the car gets there (tile_cache.TileFetcher).
- OpenStreetMap: no token, the standard map from tile.openstreetmap.org. Its tile policy asks for light use, so this source asks only
  for the tiles on screen (never the route ahead, never in bulk), at a low request rate, over one connection, with an
  application name as User-Agent (no personal details), and it keeps what it gets for a week before asking again. One map tile of
  this app (1024 px of Mapbox) is four 256 px OSM tiles one zoom in, stitched into one 512 px picture, kept whole in the cache.
  The picture is the same by day and night: the night look is made when it is drawn (night_filter), the cache holds one copy.

At Mapbox's monthly tile limit the map falls back to OpenStreetMap until the next month (effective_source).

Both write to the same cache (/data/map_tiles, one folder per source/style) and the UI reads it the same way.
"""
import io

import numpy as np

from openpilot.sunnypilot.navd import mapbox_usage
from openpilot.sunnypilot.navd.tile_cache import DENIED_PAUSE_S, RATE_LIMIT_PAUSE_S, Tile, TileFetcher, TileStore

MAPBOX, OSM = "mapbox", "osm"
OSM_STYLE = "osm"  # the folder of its tiles in the cache


def effective_source(chosen: str, meter=None) -> str:
  """The source the map shows and maptiled fetches: the one chosen in Settings, except that once Mapbox's monthly tile limit is reached
  (mapbox_usage.py) the map is OpenStreetMap's until the next month, and then Mapbox's again. `meter`: the caller's own counter, asked
  as well as the saved counts."""
  if chosen == MAPBOX and (mapbox_usage.file_blocked("static_tiles") or (meter is not None and meter.blocked("static_tiles"))):
    return OSM
  return chosen


OSM_HOST = "https://tile.openstreetmap.org"
OSM_USER_AGENT = "c3xl-navmap/1.0 (openpilot fork; low-volume personal use)"  # says what the app is, not who uses it
OSM_REQUESTS_PER_MINUTE = 60
OSM_TTL_S = 7 * 24 * 3600.0  # the cache-control time OSM tiles are served with
# snjvirtual C3XL: Mapbox tiles are kept 180 days before a refresh (was 30). Mapbox allows caching tiles on the end user's own
# device for performance and that user's offline use; it forbids passing them on to others, proxying, scraping or bulk downloads.
# This cache stays on the one device, and maptiled only fetches what the screen shows plus a short strip along the route ahead.
# Roads change slowly; a long refresh saves most of the tile requests on roads driven again.
MAPBOX_TTL_S = 180 * 24 * 3600.0
OSM_MAX_ZOOM = 19
PART_PX = 256
MAX_PARTS_KEPT = 64  # quarters of tiles waiting for their other quarters (a failed request in between)
MIN_PART_BYTES = 60  # a plain-sea OSM tile is a tiny PNG
ATTRIBUTION = {MAPBOX: "© Mapbox © OpenStreetMap", OSM: "© OpenStreetMap contributors"}


def attribution(source: str) -> str:
  return ATTRIBUTION.get(source, ATTRIBUTION[MAPBOX])


def is_png(data: bytes) -> bool:
  return len(data) >= MIN_PART_BYTES and data[:8] == b"\x89PNG\r\n\x1a\n"


def osm_part_url(part: Tile, host: str = OSM_HOST) -> str:
  z, x, y = part
  return f"{host}/{z}/{x}/{y}.png"


def osm_parts(tile: Tile) -> list[Tile]:
  """The four OSM tiles (256 px, one zoom in) that make up one tile of the app, in reading order: top-left, top-right, bottom-left,
  bottom-right."""
  z, x, y = tile
  return [(z + 1, 2 * x + dx, 2 * y + dy) for dy in (0, 1) for dx in (0, 1)]


def stitch(parts: list[bytes]) -> bytes | None:
  """Four 256 px pictures (reading order) as one 512 px PNG, or None if any isn't a good 256 px picture."""
  if len(parts) != 4:
    return None
  try:
    from PIL import Image
    canvas = Image.new("RGB", (2 * PART_PX, 2 * PART_PX))
    for i, data in enumerate(parts):
      with Image.open(io.BytesIO(data)) as picture:
        if picture.size != (PART_PX, PART_PX):
          return None
        canvas.paste(picture.convert("RGB"), ((i % 2) * PART_PX, (i // 2) * PART_PX))
    out = io.BytesIO()
    canvas.save(out, "PNG", optimize=True)
    return out.getvalue()
  except Exception:
    return None


_NIGHT_MATRIX = np.array([[-0.574, 1.430, 0.144], [0.426, 0.430, 0.144], [0.426, 1.430, -0.856]], dtype=np.float32)


def night_filter(rgb: np.ndarray) -> np.ndarray:
  """A light map as a dark one: inverted, with the hue turned half way round so water stays blue and parks green (the "dark mode for
  OpenStreetMap" recipe: invert + hue-rotate 180), a little dimmer. Pixels in, pixels out (uint8, same shape)."""
  inverted = 255.0 - rgb.astype(np.float32)
  turned = inverted @ _NIGHT_MATRIX.T
  return np.ascontiguousarray(np.clip(turned * 0.92, 0, 255).astype(np.uint8))


class OsmTileFetcher(TileFetcher):
  """Fetches the app's tiles from OpenStreetMap: four requests and a stitch per tile. Only a complete picture is stored."""

  def __init__(self, store: TileStore, get=None, clock=None, per_minute: int = OSM_REQUESTS_PER_MINUTE, ttl_s: float = OSM_TTL_S,
               host: str = OSM_HOST):
    kwargs = {"clock": clock} if clock is not None else {}
    super().__init__(store, None, get=get, per_minute=per_minute, host=host, ttl_s=ttl_s, **kwargs)
    self._parts: dict[Tile, bytes] = {}

  def _fetch_part(self, part: Tile) -> bytes | None:
    """One 256 px tile; None when it didn't come (the reason is in last_error, the pause in blocked_until)."""
    if part[0] > OSM_MAX_ZOOM or not self.can_request():
      return None
    self.sent.append(self.clock())
    try:
      response = self._http_get(osm_part_url(part, self.host), {"User-Agent": OSM_USER_AGENT})
    except Exception as e:  # network trouble of any kind
      self.last_error = type(e).__name__
      self._fail()
      return None
    status = response.status_code
    if status == 200 and is_png(response.content):
      self.failures = 0
      return response.content
    self.last_error = f"HTTP {status}"
    if status in (403, 401):
      self._fail(DENIED_PAUSE_S)  # blocked: asking again would only make it worse
    elif status in (429, 503):
      self._fail(RATE_LIMIT_PAUSE_S)
    else:
      self._fail()
    return None

  def fetch(self, tile: Tile) -> bool:
    if self.fresh(tile):
      return True
    if tile in self.missing or tile[0] + 1 > OSM_MAX_ZOOM:
      return False
    pictures = []
    for part in osm_parts(tile):
      data = self._parts.get(part)
      if data is None:
        data = self._fetch_part(part)
        if data is None:
          return False
        if len(self._parts) >= MAX_PARTS_KEPT:
          self._parts.pop(next(iter(self._parts)))
        self._parts[part] = data
      pictures.append(data)
    stitched = stitch(pictures)
    for part in osm_parts(tile):
      self._parts.pop(part, None)
    if stitched is None:
      self.last_error = "bad picture"
      self.missing.add(tile)
      return False
    self.store.write(tile, stitched)  # a failed refresh never gets here: the old picture stays
    self.last_error = ""
    return True

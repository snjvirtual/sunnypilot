"""
snjvirtual/sp: day and night for the full-screen navigation map.

The map is drawn in a light "day" look in daylight and a dark "night" look after dark (like Google Maps / Android Auto). Which one is a
matter of where the sun is: computed from the position and the clock, no sensor and no network. The UI and `maptiled` both call
`pick_theme` with the same inputs, so the tiles `maptiled` fetches are the ones the UI shows.

/data/params_extra/NavMapTheme can hold "day" or "night" to force one ("auto", or no file, is the sun). A style in
/data/params_extra/MapboxStyle (your own Mapbox Studio style) is used for both looks. OpenStreetMap tiles are one light picture; the
night look is a filter on it (tile_sources.night_filter).
"""
import math
from pathlib import Path

from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR
from openpilot.sunnypilot.navd.mapbox_map import STYLE_FILE, style_override
from openpilot.sunnypilot.navd.tile_sources import MAPBOX, OSM, OSM_STYLE

DAY_STYLE = "mapbox/navigation-day-v1"
NIGHT_STYLE = "mapbox/navigation-night-v1"
THEME_FILE = EXTRA_PARAMS_DIR / "NavMapTheme"
DAY, NIGHT = "day", "night"
NIGHT_BELOW_ELEVATION_DEG = -3.0  # the sun this far under the horizon: dusk is over (civil twilight ends at -6)


def solar_elevation_deg(lat: float, lon: float, unix_s: float) -> float:
  """The sun's height above the horizon in degrees (negative: below it), good to about 0.1 degree (the usual almanac series)."""
  n = unix_s / 86400.0 + 2440587.5 - 2451545.0  # days since J2000
  mean_longitude = (280.460 + 0.9856474 * n) % 360.0
  anomaly = math.radians((357.528 + 0.9856003 * n) % 360.0)
  ecliptic = math.radians(mean_longitude + 1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly))
  obliquity = math.radians(23.439 - 4e-7 * n)
  declination = math.asin(math.sin(obliquity) * math.sin(ecliptic))
  right_ascension = math.atan2(math.cos(obliquity) * math.sin(ecliptic), math.cos(ecliptic))
  sidereal = math.radians((280.46061837 + 360.98564736629 * n) % 360.0)
  hour_angle = sidereal + math.radians(lon) - right_ascension
  phi = math.radians(lat)
  return math.degrees(math.asin(math.sin(phi) * math.sin(declination) + math.cos(phi) * math.cos(declination) * math.cos(hour_angle)))


def theme_setting(path: Path = THEME_FILE) -> str:
  """"day", "night" or "auto" from the file; anything else (or no file) is "auto"."""
  try:
    value = Path(path).read_text(encoding="utf-8").strip().lower()
  except OSError:
    return "auto"
  return value if value in (DAY, NIGHT) else "auto"


def pick_theme(setting: str, lat: float | None, lon: float | None, unix_s: float, clock_trusted: bool) -> str:
  """"day" or "night". A forced setting wins. Auto needs a position and a clock that is right; without them: night (the
  look this map had before)."""
  if setting in (DAY, NIGHT):
    return setting
  if lat is None or lon is None or not clock_trusted:
    return NIGHT
  return NIGHT if solar_elevation_deg(lat, lon, unix_s) < NIGHT_BELOW_ELEVATION_DEG else DAY


def tile_style(theme: str, style_file: str = STYLE_FILE, source: str = MAPBOX) -> str:
  """The cache folder whose tiles show this look. Mapbox: the user's own style if there is one, else the navigation day or night
  style. OpenStreetMap: its one picture (the night look is made when it is drawn)."""
  if source == OSM:
    return OSM_STYLE
  return style_override(style_file) or (DAY_STYLE if theme == DAY else NIGHT_STYLE)

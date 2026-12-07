#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: local "set destination" page for NavAlpha (navd), for a C3XL with no comma/sunnylink cloud path.

Open http://<device IP>:8099 from a phone on the same network (home Wi-Fi or the phone's hotspot), enter the PIN,
paste coordinates or a Google / Apple Maps link (short links too), and press Go. Several lines = waypoints in order,
the last line is the destination. It writes the NavDestination param exactly like Nav2Pilot's setNavRoute
(openpilot/sunnypilot/navd/athena.py), so navd routes it the same way, with the Mapbox token if one is saved.

JSON API (for an iOS Shortcut / Android share action). Each call takes the PIN, or the login cookie the page gets
the first time the PIN is right (one year, so the phone stays signed in):
  POST /api/destination  {"pin": "123456", "text": "<link or 'lat, lon', one per line>"}
  POST /api/clear | /api/status | /api/logout
  POST /api/token        {"token": "pk.xxx"}: checked with Mapbox, then saved; "" tests the saved one
  POST /api/token_remove
  POST /api/google_key   {"key": "AIza..."}: your own Google Maps key, checked with one lookup, then saved; "" tests the saved one
  POST /api/google_key_remove
  POST /api/tailscale    {"enabled": true|false, "authkey": "tskey-auth-..."}: remote access (tailscale_manager)
  POST /api/assistnow    {"token": "<u-blox AssistNow token>" or ""}: the AssistNowToken param pigeond uses
  POST /api/pin          {"pin": "<current>", "new_pin": "4-8 digits"}   the user's own fixed PIN; signs other phones out
  POST /api/places | /api/place_save {"name", "text"} | /api/place_delete {"slug"} | /api/place_go {"slug"}
  POST /api/shortcut_reset   new key: the old shortcut links stop working
  GET  /go/<place>?k=<key>   sets a saved place as the destination: the link an iOS Shortcut or a Home Screen icon opens

The PIN is fixed: generated once (or chosen on the page) and kept in /data/params_extra/NavLocalPin (shown on the
navigation panel and in Developer settings); nothing rotates it. Plain HTTP on the device's networks: anyone without
the PIN, a login or a place key gets 403; 5 wrong PINs or keys lock that client out for 60 s.
"""
import hashlib
import hmac
import html
import json
import math
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from openpilot.sunnypilot.navd import mapbox_usage
from openpilot.sunnypilot.navd.google_geocode import check_google_key, get_google_key, google_geocode, key_hint, put_google_key, \
  remove_google_key, valid_google_key
from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR, get_mapbox_token, put_mapbox_token, remove_mapbox_token, \
  valid_mapbox_token
from openpilot.sunnypilot import tailscale_manager as tailscale
from openpilot.sunnypilot.navd.status import read_status
from openpilot.sunnypilot.navd.waypoints import DESTINATION_PARAM, MAX_WAYPOINTS, parse_waypoints, valid_coordinate

PORT = int(os.environ.get("NAV_LOCAL_PORT", "8099"))
PIN_FILE = EXTRA_PARAMS_DIR / "NavLocalPin"
STORE_FILE = EXTRA_PARAMS_DIR / "NavLocal.json"  # logins (hashed), saved places, the shortcut key
SESSION_COOKIE = "navsession"
SESSION_MAX_AGE = 365 * 24 * 3600
MAX_SESSIONS = 20
MAX_PLACES = 20
MAX_BODY = 16 * 1024
MAX_FAILURES = 5
LOCKOUT_S = 60.0
SHORT_LINK_HOSTS = ("maps.app.goo.gl", "goo.gl", "g.co", "maps.apple", "apple.co", "share.google")

# ---------------------------------------------------------------- parsing (no openpilot imports: unit-testable)

_COORD = r"(-?\d{1,3}(?:\.\d+)?)"
_PAIR = re.compile(_COORD + r"\s*[,;\s]\s*" + _COORD)
_AT = re.compile(r"@" + _COORD + "," + _COORD)
_BANG = re.compile(r"!3d" + _COORD + r"!4d" + _COORD)
_URL = re.compile(r"https?://\S+")
_QUERY_KEYS = ("destination", "daddr", "q", "query", "ll", "sll", "coordinate", "center", "location")


def _valid(lat: float, lon: float) -> bool:
  return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0)


def _pair(text: str) -> tuple[float, float] | None:
  m = _PAIR.fullmatch(text.strip())
  if m:
    lat, lon = float(m.group(1)), float(m.group(2))
    if _valid(lat, lon):
      return lat, lon
  return None


def coords_from_url(url: str) -> tuple[float, float] | None:
  """Coordinates in a Google / Apple Maps URL, without network access; None when the URL doesn't carry them."""
  url = urllib.parse.unquote(url)
  parsed = urllib.parse.urlparse(url)
  query = urllib.parse.parse_qs(parsed.query)
  # 1. an explicit destination / point in the query (the destination wins over the map's centre)
  for key in _QUERY_KEYS:
    for value in query.get(key, []):
      found = _pair(value)
      if found:
        return found
  # 2. a place's own coordinates (!3d..!4d..) beat the viewport (@lat,lon)
  for pattern in (_BANG, _AT):
    m = pattern.search(url)
    if m and _valid(float(m.group(1)), float(m.group(2))):
      return float(m.group(1)), float(m.group(2))
  # 3. "/place/25.03,121.56" or "/dir/.../25.03,121.56"
  for part in reversed(parsed.path.split("/")):
    found = _pair(part)
    if found:
      return found
  return None


def coords_from_page(text: str) -> tuple[float, float] | None:
  """Coordinates in a resolved map page's HTML (a short link that redirects to a page without them in the URL)."""
  for pattern in (_BANG, re.compile(r"center=" + _COORD + "%2C" + _COORD), _AT):
    m = pattern.search(text)
    if m and _valid(float(m.group(1)), float(m.group(2))):
      return float(m.group(1)), float(m.group(2))
  return None


def exact_coordinates(urls: list[str], page_text: str = "") -> tuple[float, float] | None:
  """A place's own coordinates (!3d..!4d.., or an explicit point in a query) from any URL of the chain or the landing page."""
  urls = [u for u in urls if u]
  for u in urls:
    unquoted = urllib.parse.unquote(u)
    for key in _QUERY_KEYS:
      for value in urllib.parse.parse_qs(urllib.parse.urlparse(unquoted).query).get(key, []):
        if _pair(value):
          return _pair(value)
    m = _BANG.search(unquoted)
    if m and _valid(float(m.group(1)), float(m.group(2))):
      return float(m.group(1)), float(m.group(2))
  m = _BANG.search(page_text)
  if m and _valid(float(m.group(1)), float(m.group(2))):
    return float(m.group(1)), float(m.group(2))
  return None


def best_coordinates(urls: list[str], page_text: str = "") -> tuple[float, float] | None:
  """The most reliable coordinates among every URL a short link went through and the page it landed on. A place's own coordinates
  beat the map's viewport centre (@lat,lon, center=) from ANY step, so an early redirect that only carries the viewport can't win
  over a later one that has the place."""
  found = exact_coordinates(urls, page_text)
  if found:
    return found
  for u in [u for u in urls if u]:  # the viewport centre or a coordinate in the path
    found = coords_from_url(u)
    if found:
      return found
  return coords_from_page(page_text)


def address_text(urls: list[str]) -> str | None:
  """The destination as TEXT in a Maps directions link (daddr=...), e.g. '2 之 8, No. 95, Zhongzheng Rd, Bade District, Taoyuan City'
  (the longest one when several steps of the redirect chain carry it)."""
  found = []
  for u in urls:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
    for key in ("daddr", "destination"):
      for value in query.get(key, []):
        if value.strip() and _pair(value) is None:
          found.append(value.strip()[:200])
  return max(found, key=len) if found else None


def place_name(urls: list[str]) -> str | None:
  """The place as TEXT in a Maps place link (/maps/place/Taoyuan+Yuehua+Hotel/...) or a search link (?q=name), when it is not a
  coordinate pair: the text a lookup can turn into a point when the page has no exact coordinates."""
  found = []
  for u in urls:
    parsed = urllib.parse.urlparse(u)
    segments = parsed.path.split("/")
    if "place" in segments:
      i = segments.index("place")
      if i + 1 < len(segments):
        value = urllib.parse.unquote_plus(segments[i + 1]).strip()
        if len(value) >= 3 and _pair(value) is None and not value.startswith("@"):
          found.append(value[:200])
    query = urllib.parse.parse_qs(parsed.query)
    for key in ("q", "query"):
      for value in query.get(key, []):
        if len(value.strip()) >= 3 and _pair(value) is None and not _URL.search(value):
          found.append(value.strip()[:200])
  return max(found, key=len) if found else None


_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
_ATTRIBUTE = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"')
_TITLE_TAG = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_GOOGLE_SUFFIX = re.compile(r"\s+[-–]\s+Google\s+\S+\s*$", re.I)  # "Name - Google Maps" (and the translated "Google 地圖")


def page_place(text: str) -> tuple[str | None, str | None]:
  """(name, address) a Google Maps place page says about itself, for a link that has the place only as a feature id (no name in the URL,
  no coordinates). Google titles such a page "Name · Address" (<meta itemprop="name">), and "Name - Google Maps" (og:title, <title>);
  any of them may be missing, so each is tried and the first usable name / address wins. The address is what Mapbox geocodes well."""
  raw = []
  titles = []
  for tag in _META_TAG.findall(text[:300_000]):
    attrs = {k.lower(): v for k, v in _ATTRIBUTE.findall(tag)}
    if attrs.get("content") and attrs.get("itemprop", "").lower() == "name":
      raw.append(attrs["content"])
    elif attrs.get("content") and attrs.get("property", "").lower() == "og:title":
      titles.append(attrs["content"])
  raw += titles
  m = _TITLE_TAG.search(text[:300_000])
  if m:
    raw.append(m.group(1))
  name = address = None
  for value in raw:
    value = _GOOGLE_SUFFIX.sub("", html.unescape(value)).strip()
    head, _, tail = value.partition(" · ")
    head, tail = head.strip(), tail.strip()
    if len(head) < 3 or head.lower() in ("google maps", "google"):
      continue
    name = name or head[:200]
    if tail and address is None:
      address = tail[:200]
  return name, address


def lookup_texts(urls: list[str], page_text: str = "", hint: str = "") -> list[tuple[str, str]]:
  """The texts a lookup can try to turn into a point, best first, as (kind, text). `hint` is what the user shared next to the link: Google's
  share sheet gives "Name\\nAddress\\nhttps://maps.app.goo.gl/..." (the first line is the name, the others the address). A street address is
  the text Mapbox geocodes reliably, a business name alone (a restaurant, a hotel) often doesn't match in its POI data, so the address goes
  first, then "name, address" (a POI match, when Mapbox has it), then the name alone."""
  lines = [line.strip() for line in hint.replace("\r", "").split("\n") if line.strip() and not _URL.search(line)]
  page_name, page_address = page_place(page_text)
  name = (lines[0] if lines else None) or place_name(urls) or page_name
  address = (", ".join(lines[1:]) if len(lines) > 1 else None) or page_address
  candidates = [("directions text", address_text(urls))]
  if address:
    candidates += [("address", address), ("name and address", f"{name}, {address}" if name else None)]
  candidates.append(("name", name))
  found: list[tuple[str, str]] = []
  for kind, text in candidates:
    text = " ".join((text or "").split()[:20])[:256]  # Mapbox takes at most 20 words / 256 characters
    if len(text) >= 3 and _pair(text) is None and all(text != t for _, t in found):
      found.append((kind, text))
  return found


def consent_targets(urls: list[str]) -> list[str]:
  """Google sends a visitor from some countries to consent.google.com/m?continue=<the maps page>: that page has nothing, but its
  `continue` is the link we wanted, with the place's name (and coordinates, when it has them)."""
  found = []
  for u in urls:
    parsed = urllib.parse.urlparse(u)
    if (parsed.hostname or "").startswith("consent."):
      found += urllib.parse.parse_qs(parsed.query).get("continue", [])
  return found


def is_maps_page(url: str) -> bool:
  """A Google Maps page (www.google.<tld>/maps/..., maps.google.<tld>), not a short link: the page itself may be all there is to read."""
  parsed = urllib.parse.urlparse(url)
  host = (parsed.hostname or "").lower()
  return re.fullmatch(r"(?:[\w-]+\.)*google\.[a-z.]{2,6}", host) is not None and (host.startswith("maps.") or parsed.path.startswith("/maps"))


_PAGE_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
_REFRESH_URL = re.compile(r"url\s*=\s*['\"]?([^'\";]+)", re.I)
_JS_NAVIGATION = re.compile(r"location(?:\.href|\.replace\s*\(|\.assign\s*\()?\s*=?\s*\(?\s*[\"'](https?:[^\"']+)[\"']", re.I)


def page_redirects(text: str) -> list[str]:
  """Where a short link's own page says it goes, when it answers 200 with a page instead of a redirect: <meta http-equiv="refresh">,
  <link rel="canonical">, og:url, or a location.replace("...") in a script. Only Google Maps / short-link addresses are kept (the page
  also holds links to other places that must not be mistaken for the one shared)."""
  head = text[:300_000]
  found = []
  for tag in _META_TAG.findall(head):
    attrs = {k.lower(): v for k, v in _ATTRIBUTE.findall(tag)}
    if attrs.get("http-equiv", "").lower() == "refresh":
      m = _REFRESH_URL.search(attrs.get("content", ""))
      if m:
        found.append(m.group(1))
    elif attrs.get("property", "").lower() == "og:url" and attrs.get("content"):
      found.append(attrs["content"])
  for tag in _PAGE_LINK_TAG.findall(head):
    attrs = {k.lower(): v for k, v in _ATTRIBUTE.findall(tag)}
    if attrs.get("rel", "").lower() == "canonical" and attrs.get("href"):
      found.append(attrs["href"])
  for url in _JS_NAVIGATION.findall(head):  # a script's string: "\/" and "\u0026" are how it writes "/" and "&"
    found.append(url.replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=").replace("\\x26", "&").replace("\\x3d", "="))
  kept = []
  for url in (html.unescape(u).strip() for u in found):
    host = urllib.parse.urlparse(url).hostname or ""
    if url not in kept and (is_maps_page(url) or any(host == h or host.endswith("." + h) for h in SHORT_LINK_HOSTS)):
      kept.append(url)
  return kept


def fetch_link(url: str, timeout: float = 8.0, get=None):
  """(every address the link went through, the page it landed on), or None when it can't be reached. Needs internet."""
  import requests
  # the consent cookie keeps Google from answering a visitor in some countries with a consent page that has no place on it
  headers = {"User-Agent": "Mozilla/5.0", "Cookie": "CONSENT=YES+cb"}
  try:
    response = (get or requests.get)(url, timeout=timeout, allow_redirects=True, headers=headers)
  except requests.RequestException:
    return None
  hops = [r.headers.get("Location", "") for r in response.history] + [response.url]
  page = response.text[:500_000]
  hops += consent_targets(hops) + page_redirects(page)
  return hops, page


def explain_link(url: str, get=None) -> list[str]:
  """What each step of a link carries and what would be looked up, for finding out why a link doesn't resolve. No lookup is made (nothing
  is billed); the lines show the shape of the link, so a failing one can be compared with one that works."""
  fetched = fetch_link(url, get=get)
  if fetched is None:
    return ["not reachable (no internet on this network?)"]
  hops, page = fetched
  lines = []
  for i, hop in enumerate(h for h in hops if h):
    parsed = urllib.parse.urlparse(hop)
    lines.append(f"hop {i}: {parsed.hostname}{parsed.path[:90]}  query keys: {','.join(sorted(urllib.parse.parse_qs(parsed.query))) or '-'}"
                 f"  | !3d!4d: {'yes' if _BANG.search(urllib.parse.unquote(hop)) else 'no'}  @view: {'yes' if _AT.search(hop) else 'no'}")
  name, address = page_place(page)
  lines.append(f"page: {len(page)} chars; place name {'yes' if name else 'no'}, address {'yes' if address else 'no'}; "
               f"coordinates in the page: exact {'yes' if exact_coordinates([], page) else 'no'}, view {'yes' if coords_from_page(page) else 'no'}")
  lines.append(f"exact: {exact_coordinates(hops, page)}  view: {best_coordinates(hops, page)}")
  lines.append("would look up: " + (", ".join(f"{k}: {t}" for k, t in lookup_texts(hops, page)) or "nothing (no name or address anywhere)"))
  return lines


def note(message: str) -> None:
  """One log line about HOW a link was resolved (which lookup matched, or why none did): never the link, the place's text or a key."""
  try:
    from openpilot.common.swaglog import cloudlog
    cloudlog.warning(f"nav_local: {message}")
  except Exception:
    pass


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
  dy = (a[0] - b[0]) * 111_320
  dx = (a[1] - b[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
  return math.hypot(dx, dy)


GEOCODE_MAX_FROM_VIEW_M = 3000.0  # an address match further than this from the map's own view is a different place of the same name
GOOGLE_MAX_FROM_VIEW_M = 25_000.0  # Google resolves place names well, but the view is not always the place: the same city, not the same street


# Mapbox TEMPORARY Geocoding: the plain `mapbox.places` endpoint, which Mapbox bills as "Temporary Geocoding API" (100k free a month). Never
# `mapbox.places-permanent` or `permanent=true`: Permanent has no free tier, needs Mapbox sales, and a failed call there is billed too.
# Only a link the user submits on the page triggers a lookup (Mapbox requires temporary requests to follow user activity).
MAPBOX_GEOCODE_URL = "https://api.mapbox.com/geocoding/v5/mapbox.places"


def geocode_address(text: str, near: tuple[float, float] | None, token: str, get=None, timeout: float = 6.0, usage=None):
  """Mapbox (temporary) Geocoding for an address, biased toward `near` (lat, lon): 'Zhongzheng Rd' alone is also a district of Taipei."""
  if not token or not text:
    return None
  if not (usage or mapbox_usage.shared()).reserve("geocoding"):
    return None  # the month's limit: the link's own view is used until the next month (the page's status line says so)
  if get is None:
    import requests
    get = requests.get
  params = {"access_token": token, "limit": "1"}
  if near is not None:
    params["proximity"] = f"{near[1]:.5f},{near[0]:.5f}"
  try:
    response = get(f"{MAPBOX_GEOCODE_URL}/{urllib.parse.quote(text, safe='')}.json", params=params, timeout=timeout)
    center = response.json()["features"][0]["center"]
    point = (float(center[1]), float(center[0]))
  except Exception:  # any failure: the caller keeps what it had; the error text could hold the token, so none is logged
    return None
  return point if _valid(*point) else None


def resolve_short_link(url: str, timeout: float = 8.0, token: str = "", get=None, geocode=geocode_address, google_key: str | None = None,
                       google=google_geocode, hint: str = "", log=note) -> tuple[float, float] | None:
  """Follow a short link (maps.app.goo.gl/...) or read a Maps page, and get the coordinates from where it lands. Needs internet. A link with
  only a text (a directions address, or a place's name / address from the URL, the page or the share text `hint`) is looked up near the map's
  view: address first, then name and address, then the name (see lookup_texts), each with the user's Google key first (saved on the page;
  `google_key` "" turns it off), then with Mapbox (token). Without exact coordinates and without a lookup that fits, the view centre is the
  fallback. `log` gets one line saying how it went (never the link or the place's text)."""
  fetched = fetch_link(url, timeout, get)
  if fetched is None:
    log("link not reachable (no internet on this network?)")
    return None
  hops, page = fetched
  exact = exact_coordinates(hops, page)
  if exact:
    log("link carries the place's own coordinates")
    return exact
  view = best_coordinates(hops, page)
  texts = lookup_texts(hops, page, hint)
  key = get_google_key() if google_key is None else google_key
  tried = 0
  for kind, text in texts:
    if key:
      tried += 1
      point = google(text, key, view, get)
      if point and (view is None or distance_m(point, view) <= GOOGLE_MAX_FROM_VIEW_M):
        log(f"matched by a Google lookup of the {kind}")
        return point
    if token:
      tried += 1
      point = geocode(text, view, token, get)
      if point and (view is None or distance_m(point, view) <= GEOCODE_MAX_FROM_VIEW_M):
        log(f"matched by a Mapbox lookup of the {kind}")
        return point
  log(f"no exact coordinates; {len(texts)} text(s) to look up ({', '.join(k for k, _ in texts) or 'none'}), {tried} lookup(s) tried "
      f"(Google key {'yes' if key else 'no'}, Mapbox token {'yes' if token else 'no'}); " + ("using the map view centre" if view else "no position at all"))
  return view


def parse_location(text: str, resolver=resolve_short_link) -> tuple[float, float] | None:
  """'lat, lon', a Maps URL, or text containing one (an iOS/Android share is often 'Name\nAddress\nhttps://...'). A short link, or a Google
  Maps page with no coordinates in its address, goes to the resolver together with the text shared next to it (the name and address)."""
  text = text.strip()
  if not text:
    return None
  found = _pair(text)
  if found:
    return found
  urls = _URL.findall(text)
  for url in urls:
    found = coords_from_url(url)
    if found:
      return found
  hint = "\n".join(line.strip() for line in _URL.sub("", text).splitlines() if line.strip())
  for url in urls:
    host = urllib.parse.urlparse(url).hostname or ""
    if resolver is not None and (any(host == h or host.endswith("." + h) for h in SHORT_LINK_HOSTS) or is_maps_page(url)):
      found = resolver(url, hint=hint) if hint else resolver(url)
      if found:
        return found
  m = _PAIR.search(text)
  if m and _valid(float(m.group(1)), float(m.group(2))):
    return float(m.group(1)), float(m.group(2))
  return None


def parse_route(text: str, resolver=resolve_short_link) -> tuple[dict | None, str]:
  """The NavDestination param for the text (one location per line: waypoints in order, the destination last), or
  (None, reason). A share that is one name line plus one link counts as a single location."""
  entries = [line.strip() for line in text.replace("\r", "").split("\n") if line.strip()]
  if not entries:
    return None, "Enter a destination"
  # a share sheet's "Place name\nhttps://maps..." or Google's "Name\nAddress\nhttps://maps.app.goo.gl/...": one place, not one per line (the
  # name and address lines go on to the lookup when the link has no coordinates)
  if 2 <= len(entries) <= 4 and _URL.search(entries[-1]) and not any(_URL.search(e) or _pair(e) for e in entries[:-1]):
    entries = ["\n".join(entries)]
  points = []
  for entry in entries:
    found = parse_location(entry, resolver)
    if found is None:
      return None, f"Couldn't find coordinates in: {entry[:80]}"
    points.append(found)
  *stops, (lat, lon) = points
  if len(stops) > MAX_WAYPOINTS:
    return None, f"At most {MAX_WAYPOINTS} waypoints"
  waypoints = parse_waypoints([{"latitude": a, "longitude": b, "via": False} for a, b in stops])
  if not valid_coordinate(lat, lon) or waypoints is None:
    return None, "Invalid coordinates"
  destination: dict = {"latitude": lat, "longitude": lon}
  if waypoints:
    destination["waypoints"] = waypoints
  return destination, ""


# ---------------------------------------------------------------- PIN

def load_or_create_pin(path: Path = PIN_FILE) -> str:
  try:
    pin = path.read_text(encoding="utf-8").strip()
    if valid_pin(pin):
      return pin
  except OSError:
    pass
  pin = f"{secrets.randbelow(10**6):06d}"
  save_pin(pin, path)
  return pin


def valid_pin(pin) -> bool:
  return isinstance(pin, str) and re.fullmatch(r"\d{4,8}", pin) is not None


def save_pin(pin: str, path: Path = PIN_FILE) -> None:
  _write_private(path, pin)


def _write_private(path: Path, text: str) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(path.suffix + ".tmp")
  tmp.write_text(text, encoding="utf-8")
  os.chmod(tmp, 0o600)  # the UI runs as the same user and shows the PIN
  os.replace(tmp, path)


def device_hostname() -> str:
  """The device's name (comma-<serial>): avahi announces <name>.local, which stays the same when the phone's hotspot
  gives the device another address. '' when the name isn't a plain DNS label."""
  name = socket.gethostname().strip().lower()
  return name if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name) else ""


def slugify(name: str) -> str:
  return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:24]


class Store:
  """Logins, saved places and the shortcut key, in one private JSON file. Logins are kept as SHA-256 of the cookie,
  so the file never holds one."""
  def __init__(self, path: Path = STORE_FILE):
    self.path = path
    self.lock = threading.Lock()
    try:
      data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      data = {}
    self.sessions: dict[str, float] = data.get("sessions", {}) if isinstance(data.get("sessions"), dict) else {}
    self.places: dict[str, dict] = data.get("places", {}) if isinstance(data.get("places"), dict) else {}
    self.key: str = data.get("key") if isinstance(data.get("key"), str) and len(data.get("key")) >= 16 else ""
    if not self.key:
      self.key = secrets.token_urlsafe(18)
      self._save()

  def _save(self) -> None:
    _write_private(self.path, json.dumps({"sessions": self.sessions, "places": self.places, "key": self.key}))

  @staticmethod
  def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

  def new_session(self) -> str:
    token = secrets.token_urlsafe(32)
    with self.lock:
      self.sessions[self._hash(token)] = time.time()  # noqa: TID251  (login age survives restarts: wall clock)
      for old in sorted(self.sessions, key=self.sessions.get)[:-MAX_SESSIONS]:
        self.sessions.pop(old)
      self._save()
    return token

  def valid_session(self, token) -> bool:
    if not isinstance(token, str) or not token:
      return False
    created = self.sessions.get(self._hash(token))
    return created is not None and time.time() - created < SESSION_MAX_AGE  # noqa: TID251

  def end_session(self, token) -> None:
    with self.lock:
      if isinstance(token, str) and self.sessions.pop(self._hash(token), None) is not None:
        self._save()

  def end_all_sessions(self) -> None:
    with self.lock:
      self.sessions = {}
      self._save()

  def valid_key(self, candidate) -> bool:
    return isinstance(candidate, str) and hmac.compare_digest(candidate.encode(), self.key.encode())

  def reset_key(self) -> str:
    with self.lock:
      self.key = secrets.token_urlsafe(18)
      self._save()
    return self.key

  def save_place(self, name: str, destination: dict) -> str:
    slug = slugify(name)
    with self.lock:
      if slug not in self.places and len(self.places) >= MAX_PLACES:
        raise ValueError(f"At most {MAX_PLACES} places")
      self.places[slug] = {"name": name.strip()[:40], "destination": destination}
      self._save()
    return slug

  def delete_place(self, slug: str) -> bool:
    with self.lock:
      if self.places.pop(slug, None) is None:
        return False
      self._save()
    return True


class Guard:
  """PIN check with a lockout after MAX_FAILURES wrong PINs in a row, per client address (another device can't lock the
  owner out)."""
  def __init__(self, pin: str):
    self.pin = pin
    self.failures: dict[str, int] = {}
    self.locked_until: dict[str, float] = {}
    self.lock = threading.Lock()

  def check(self, candidate, client: str = "") -> tuple[bool, str]:
    with self.lock:
      now = time.monotonic()
      until = self.locked_until.get(client, 0.0)
      if now < until:
        return False, f"Too many wrong PINs, try again in {int(until - now) + 1} s"
      if isinstance(candidate, str) and hmac.compare_digest(candidate.strip().encode(), self.pin.encode()):
        self.failures.pop(client, None)
        return True, ""
      self.failures[client] = self.failures.get(client, 0) + 1
      if self.failures[client] >= MAX_FAILURES:
        self.failures[client] = 0
        self.locked_until[client] = now + LOCKOUT_S
      return False, "Wrong PIN"


# ---------------------------------------------------------------- HTTP

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>C3XL navigation</title><style>
:root{color-scheme:light dark}body{font-family:-apple-system,system-ui,sans-serif;max-width:34rem;margin:0 auto;padding:16px}
textarea,input,button{font-size:17px;width:100%;box-sizing:border-box;margin:6px 0;padding:10px;border-radius:10px;border:1px solid #8888}
button{background:#1677ff;color:#fff;border:0;font-weight:600}button.alt{background:#8884;color:inherit}
#msg{min-height:1.4em;font-weight:600}small{opacity:.7}fieldset{border:1px solid #8886;border-radius:12px;margin:14px 0}
.place{display:grid;grid-template-columns:1fr auto auto auto;gap:6px;align-items:center}.place button{width:auto;padding:8px 12px}
.place b{overflow:hidden;text-overflow:ellipsis}code{word-break:break-all;font-size:14px}[hidden]{display:none!important}
ol{padding-left:1.2em}
</style></head><body>
<h2>C3XL navigation</h2>
<div id="login"><input id="pin" inputmode="numeric" autocomplete="current-password" placeholder="PIN (shown on the device's navigation panel)">
<small>The PIN is asked once: this phone then stays signed in.</small></div>
<div id="signed" hidden><small>Signed in on this phone. <a href="#" onclick="send('logout');return false">Sign out</a></small></div>
<textarea id="text" rows="4" placeholder="Paste a Google/Apple Maps link or 'lat, lon'.&#10;Several lines = waypoints, last line = destination."></textarea>
<button onclick="send('destination')">Go</button><button class="alt" onclick="send('clear')">Clear destination</button>
<div id="msg"></div><div id="status"><small>__STATUS__</small></div>
<fieldset><legend>Saved places</legend><div id="places"><small>Sign in to see them.</small></div>
<input id="pname" placeholder="Name, e.g. Home or Work" maxlength="40">
<button class="alt" onclick="savePlace()">Save the place in the box above</button>
<div id="howto" hidden><p><b>Shortcut for <span id="hname"></span></b>: this link sets it as the destination. It was copied:</p>
<code id="hlink"></code><div id="halt" hidden><small>If the shortcut doesn't open the page, use this one, by the
device's current address, instead: </small><code id="hlink2"></code></div><ol>
<li><b>Home Screen icon</b>: open the link in Safari, tap Share, then <i>Add to Home Screen</i>.</li>
<li><b>Siri or the Shortcuts app</b>: Shortcuts, +, add the action <i>Open URLs</i>, paste the link, name it
(e.g. <i>Drive <span id="hname2"></span></i>). Siri then runs it by that name.</li></ol>
<small>It works while the phone and the device are on the same network (the phone's hotspot). If the device gets
another address there, make the shortcut again. Anyone with the link can set this place as the destination, nothing
else; "New shortcut links" disables all old ones.</small></div>
<button class="alt" onclick="if(confirm('Disable all shortcut links made so far?'))send('shortcut_reset')">New shortcut links</button></fieldset>
<fieldset><legend>Mapbox token</legend><small>Routes and the map come from Mapbox with your public token (pk.…). It is
kept on the device and never shown again in full: the status line above shows its last 4 characters. Save with an empty
field to test the saved token.</small>
<input id="token" autocomplete="off" placeholder="pk.… (empty: test the saved token)"><button class="alt" onclick="send('token')">Save / test token</button>
<button class="alt" onclick="if(confirm('Remove the saved Mapbox token?'))send('token_remove')">Remove token</button></fieldset>
<fieldset><legend>Google Maps key (optional)</legend><small>Your own Google Maps Platform API key (AIza…, with the Geocoding API
turned on). Used only to find the place of a shared link that has a name or address but no exact coordinates; Mapbox is the fallback.
The link's text and the map's area are sent to Google, one request per link, on your own Google quota. The key is kept on the device
and never shown again in full: the status line above shows its last 4 characters. Save with an empty field to test the saved key.</small>
<input id="gkey" autocomplete="off" placeholder="AIza… (empty: test the saved key)"><button class="alt" onclick="send('google_key')">Save / test key</button>
<button class="alt" onclick="if(confirm('Remove the saved Google key?'))send('google_key_remove')">Remove key</button></fieldset>
<fieldset><legend>GPS assistance (optional)</legend><small>A u-blox AssistNow token lets the GPS find its position in
seconds instead of minutes. Without one it still works, just slower on a cold start.</small>
<input id="assist" autocomplete="off" placeholder="u-blox AssistNow token (empty: remove)">
<button class="alt" onclick="send('assistnow')">Save AssistNow token</button></fieldset>
<fieldset><legend>Remote access (Tailscale)</legend><small>Lets your computer reach this device's SSH from anywhere,
the phone's hotspot included. Create an auth key in the Tailscale admin console (Settings, Keys; a reusable key is best)
and paste it here once. It is kept on the device, never shown again, and used only if the device ever has to sign in
to Tailscale again. Status: <span id="tsstate">see the status line</span>.</small>
<input id="tskey" autocomplete="off" placeholder="tskey-auth-… (only needed once)">
<button class="alt" onclick="send('tailscale',{enabled:true,authkey:$('tskey').value.trim()})">Turn on / join</button>
<button class="alt" onclick="send('tailscale',{enabled:false})">Turn off</button></fieldset>
<fieldset><legend>PIN</legend><small>Choose your own fixed PIN (4-8 digits). Other phones are signed out.</small>
<input id="curpin" inputmode="numeric" autocomplete="current-password" placeholder="Current PIN">
<input id="newpin" inputmode="numeric" autocomplete="new-password" placeholder="New PIN">
<button class="alt" onclick="send('pin')">Change PIN</button></fieldset>
<script>
const $=id=>document.getElementById(id);let key='',host='';
try{$('pin').value=localStorage.getItem('navpin')||''}catch(e){}
function esc(t){const d=document.createElement('div');d.textContent=t;return d.innerHTML}
function signedIn(on){$('login').hidden=on;$('signed').hidden=!on}
async function api(kind,extra){const body=Object.assign({},extra||{});if($('pin').value&&!body.pin)body.pin=$('pin').value;
  const r=await fetch('/api/'+kind,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  return [r.status,await r.json()]}
async function send(kind,extra){const m=$('msg');m.textContent='…';extra=extra||{};
  if(kind==='destination')extra.text=$('text').value;if(kind==='token')extra.token=$('token').value.trim();
  if(kind==='pin'){extra.new_pin=$('newpin').value.trim();extra.pin=$('curpin').value.trim()}
  if(kind==='assistnow')extra.token=$('assist').value.trim();if(kind==='google_key')extra.key=$('gkey').value.trim();
  try{const [code,j]=await api(kind,extra);m.textContent=j.success?(j.message||'Done'):(j.error||'Failed');
    if(j.success){try{localStorage.setItem('navpin',kind==='pin'?extra.new_pin:$('pin').value)}catch(e){}
      if(kind==='pin'){$('pin').value=extra.new_pin;$('newpin').value='';$('curpin').value=''}}
    if(kind==='logout'){signedIn(false);return}
    if(code===403){if(kind!=='pin')signedIn(false);return}
    if(j.tailscale){$('tsstate').textContent=j.tailscale;$('tskey').value=''}
    if(j.success&&kind==='google_key')$('gkey').value='';
    signedIn(true);if(j.hostname!==undefined)host=j.hostname;if(j.status)$('status').innerHTML='<small>'+j.status+'</small>';
    if(j.places)showPlaces(j.places,j.key,j.hostname);else loadPlaces()}
  catch(e){m.textContent='Device not reachable'}}
function link(slug,origin){return (origin||location.origin)+'/go/'+encodeURIComponent(slug)+'?k='+encodeURIComponent(key)}
function byName(){return host?'http://'+host+'.local'+(location.port?':'+location.port:''):''}
function showPlaces(places,k,h){key=k||key;if(h!==undefined)host=h;const box=$('places');
  if(!places.length){box.innerHTML='<small>No saved places yet: paste a link above, name it and save.</small>';return}
  box.innerHTML=places.map(p=>'<div class="place"><b>'+esc(p.name)+'</b><button data-go="'+esc(p.slug)+'">Go</button>'+
    '<button class="alt" data-sc="'+esc(p.slug)+'" data-name="'+esc(p.name)+'">Shortcut</button>'+
    '<button class="alt" data-del="'+esc(p.slug)+'">✕</button></div>').join('')}
$('places').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
  if(b.dataset.go)send('place_go',{slug:b.dataset.go});
  if(b.dataset.del&&confirm('Delete this place?'))send('place_delete',{slug:b.dataset.del});
  if(b.dataset.sc){const named=byName(),url=named&&location.hostname!==host+'.local'?link(b.dataset.sc,named):link(b.dataset.sc);
    $('hlink').textContent=url;$('halt').hidden=url===link(b.dataset.sc);$('hlink2').textContent=link(b.dataset.sc);$('hname').textContent=b.dataset.name;
    $('hname2').textContent=b.dataset.name;$('howto').hidden=false;
    try{navigator.clipboard.writeText(url).catch(()=>{})}catch(err){}$('howto').scrollIntoView({behavior:'smooth'})}});
function savePlace(){const name=$('pname').value.trim();if(!name){$('msg').textContent='Give the place a name';return}
  send('place_save',{name:name,text:$('text').value})}
async function loadPlaces(){try{const [code,j]=await api('places');if(code===200){signedIn(true);showPlaces(j.places,j.key,j.hostname);
  if(j.status)$('status').innerHTML='<small>'+j.status+'</small>'}else signedIn(false)}catch(e){}}
loadPlaces();
</script></body></html>"""

GO_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="__NAME__">
<title>__NAME__</title><style>:root{color-scheme:light dark}body{font-family:-apple-system,system-ui,sans-serif;
max-width:30rem;margin:0 auto;padding:24px;text-align:center}h1{font-size:28px}p{opacity:.8}a{color:#1677ff}</style></head>
<body><h1>__TITLE__</h1><p>__TEXT__</p><p><a href="/">Open the navigation page</a></p></body></html>"""


TOKEN_CHECK_URL = "https://api.mapbox.com/tokens/v2"


def check_mapbox_token(token: str, timeout: float = 8.0) -> tuple[bool | None, str]:
  """(True: Mapbox accepts it, False: Mapbox refuses it, None: Mapbox not reachable, message)."""
  import requests
  try:
    resp = requests.get(TOKEN_CHECK_URL, params={"access_token": token}, timeout=timeout)
  except requests.RequestException:
    return None, "Mapbox not reachable from the device (no internet on this network?)"
  try:
    code = resp.json().get("code", "")
  except ValueError:
    code = ""
  if resp.status_code == 200 and code == "TokenValid":
    return True, "Mapbox accepts the token"
  if resp.status_code in (401, 403) or code.startswith("Token"):
    return False, f"Mapbox refuses the token ({code or resp.status_code})"
  return None, f"Mapbox answered {resp.status_code}"


def rounded(destination) -> str:
  if not isinstance(destination, dict) or "latitude" not in destination:
    return "none"
  stops = len(destination.get("waypoints") or [])
  return f"{destination['latitude']:.4f},{destination['longitude']:.4f}" + (f" +{stops} stops" if stops else "")


def log_destination_change(source: str, client: str, old, new) -> str:
  """One log line (positions rounded, never a link or key): where the destination came from and what it replaced."""
  line = f"nav_local: destination {rounded(new)} set by {source} from {client or '?'} (was {rounded(old)})"
  try:
    from openpilot.common.swaglog import cloudlog
    cloudlog.warning(line)
  except Exception:
    pass
  return line


def describe(destination) -> str:
  if not isinstance(destination, dict):
    return "No destination set."
  stops = destination.get("waypoints") or []
  text = f"Destination: {destination.get('latitude', 0):.6f}, {destination.get('longitude', 0):.6f}"
  return text + (f" via {len(stops)} waypoint(s)." if stops else ".")


class Handler(BaseHTTPRequestHandler):
  guard: Guard
  pin_file: Path = PIN_FILE
  key_guard: Guard  # wrong place keys lock a client out like wrong PINs (its pin is never used)
  store: Store
  params = None
  server_version = "c3xl-nav/1"
  timeout = 10  # seconds per request (slow or stalled clients are dropped)

  def log_message(self, fmt, *args):
    try:  # logging must never break a request
      from openpilot.common.swaglog import cloudlog
      cloudlog.debug("nav_local %s " + fmt, self.address_string(), *args)
    except Exception:
      pass

  def _send(self, code: int, body: bytes, ctype: str, cookie: str | None = None):
    self.send_response(code)
    self.send_header("Content-Type", ctype)
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    if cookie is not None:
      self.send_header("Set-Cookie", cookie)
    self.end_headers()
    self.wfile.write(body)

  def _json(self, code: int, payload: dict, cookie: str | None = None):
    self._send(code, json.dumps(payload).encode(), "application/json", cookie)

  def _html(self, code: int, body: str):
    self._send(code, body.encode(), "text/html; charset=utf-8")

  def _session(self) -> str:
    try:
      cookie = SimpleCookie(self.headers.get("Cookie") or "")
    except CookieError:
      return ""
    morsel = cookie.get(SESSION_COOKIE)
    return morsel.value if morsel else ""

  @staticmethod
  def _cookie(token: str, max_age: int = SESSION_MAX_AGE) -> str:
    return f"{SESSION_COOKIE}={token}; Max-Age={max_age}; Path=/; HttpOnly; SameSite=Strict"

  def _status(self) -> str:
    saved = get_mapbox_token(self.params)
    token = f"Mapbox token saved (…{saved[-4:]})." if saved else "No Mapbox token: routes can't be computed."
    google = get_google_key()
    google_text = f" Google key saved ({key_hint(google)})." if google else ""
    _, nav = read_status()
    return html.escape(describe(self.params.get(DESTINATION_PARAM)) + " " + token + google_text + " Navigation: " + nav + ". " +
                       mapbox_usage.report() + " " + tailscale.describe() + ".")

  def _places(self) -> list[dict]:
    return [{"slug": slug, "name": p.get("name", slug), "summary": describe(p.get("destination"))}
            for slug, p in sorted(self.store.places.items(), key=lambda kv: kv[1].get("name", kv[0]).lower())]

  def _resolver(self):
    """The short-link resolver with the saved Mapbox token (for the address lookup of directions links)."""
    token = get_mapbox_token(self.params) or ""
    return lambda url, hint="": resolve_short_link(url, token=token, hint=hint)

  def _set_destination(self, destination: dict, source: str = "page") -> None:
    """Saves the destination and says in the log (rlog included) who set it and what it replaced: on a test drive the destination
    changed mid-drive and nothing recorded why."""
    try:
      old = self.params.get(DESTINATION_PARAM)
    except Exception:
      old = None
    self.params.put(DESTINATION_PARAM, destination, block=True)
    log_destination_change(source, self.client_address[0] if self.client_address else "", old, destination)

  def do_GET(self):
    url = urllib.parse.urlparse(self.path)
    if url.path == "/":
      self._html(200, PAGE.replace("__STATUS__", "Enter the PIN and press Go or Save to see the status."))
      return
    if url.path.startswith("/go/"):
      slug = urllib.parse.unquote(url.path[4:]).strip("/")
      key = urllib.parse.parse_qs(url.query).get("k", [""])[0]
      client = self.client_address[0]
      if not (self.store.valid_session(self._session()) or self._key_ok(key, client)):
        self._html(403, GO_PAGE.replace("__NAME__", "C3XL").replace("__TITLE__", "Not allowed")
                   .replace("__TEXT__", "This shortcut link is no longer valid: make it again on the navigation page."))
        return
      place = self.store.places.get(slug)
      if place is None or not isinstance(place.get("destination"), dict):
        self._html(404, GO_PAGE.replace("__NAME__", "C3XL").replace("__TITLE__", "Unknown place")
                   .replace("__TEXT__", "This place was deleted on the device."))
        return
      self._set_destination(place["destination"], f"shortcut link, saved place {place.get('name', slug)!r}")
      name = html.escape(place.get("name", slug))
      self._html(200, GO_PAGE.replace("__NAME__", name).replace("__TITLE__", f"Navigating to {name}")
                 .replace("__TEXT__", html.escape(describe(place["destination"]))))
      return
    self._json(404, {"success": 0, "error": "not found"})

  def _key_ok(self, key, client: str) -> bool:
    """A place key, with the PIN guard's lockout against guessing (the guard's own PIN is never matched)."""
    if self.store.valid_key(key):
      return self.key_guard.check(self.key_guard.pin, client)[0]
    self.key_guard.check(None, client)
    return False

  def do_POST(self):
    path = urllib.parse.urlparse(self.path).path
    try:
      length = int(self.headers.get("Content-Length") or 0)
    except ValueError:
      length = -1
    if length < 0 or length > MAX_BODY:
      self._json(400 if length < 0 else 413, {"success": 0, "error": "bad length" if length < 0 else "too large"})
      return
    raw = self.rfile.read(length) if length else b""
    try:
      data = json.loads(raw or b"{}") if "json" in (self.headers.get("Content-Type") or "") or raw[:1] == b"{" \
        else {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
      if not isinstance(data, dict):
        raise ValueError
    except (ValueError, UnicodeDecodeError):
      self._json(400, {"success": 0, "error": "bad request"})
      return

    session, cookie = self._session(), None
    if path == "/api/logout":
      self.store.end_session(session)
      self._json(200, {"success": 1, "message": "Signed out"}, self._cookie("", 0))
      return
    pin = data.get("pin")
    if pin not in (None, ""):
      ok, reason = self.guard.check(pin, self.client_address[0])
      if not ok:
        self._json(403, {"success": 0, "error": reason})
        return
      if not self.store.valid_session(session):  # remember this phone
        cookie = self._cookie(self.store.new_session())
    elif not self.store.valid_session(session):
      self._json(403, {"success": 0, "error": "Enter the PIN"})
      return

    def reply(message: str, **extra):
      self._json(200, {"success": 1, "message": message, "status": self._status(), "hostname": device_hostname(), **extra},
                 cookie)

    if path == "/api/destination":
      destination, error = parse_route(str(data.get("text", "")), self._resolver())
      if destination is None:
        self._json(400, {"success": 0, "error": error}, cookie)
        return
      self._set_destination(destination, "page text/link")
      reply("Destination sent to the car")
    elif path == "/api/clear":
      log_destination_change("page: clear", self.client_address[0] if self.client_address else "", self.params.get(DESTINATION_PARAM), None)
      self.params.remove(DESTINATION_PARAM)
      reply("Destination cleared")
    elif path == "/api/token":
      token = str(data.get("token", "")).strip()
      if token == "":  # an empty field never removes the saved token (that's /api/token_remove)
        saved = get_mapbox_token(self.params)
        if not saved:
          self._json(400, {"success": 0, "error": "Paste your Mapbox public token (pk.…) first"}, cookie)
          return
        ok, message = check_mapbox_token(saved)
        reply(f"Saved token …{saved[-4:]}: {message}")
        return
      if not valid_mapbox_token(token):
        self._json(400, {"success": 0, "error": "A Mapbox public token starts with pk."}, cookie)
        return
      ok, message = check_mapbox_token(token)
      if ok is False:
        self._json(400, {"success": 0, "error": f"Not saved: {message}"}, cookie)
        return
      try:
        put_mapbox_token(token, self.params)
      except OSError as e:
        self._json(500, {"success": 0, "error": f"Couldn't save the token on the device: {e}"}, cookie)
        return
      reply(f"Token …{token[-4:]} saved. {message}")
    elif path == "/api/google_key":
      key = str(data.get("key", "")).strip()
      if key == "":  # an empty field never removes the saved key (that's /api/google_key_remove)
        saved = get_google_key()
        if not saved:
          self._json(400, {"success": 0, "error": "Paste your Google Maps API key (AIza…) first"}, cookie)
          return
        ok, message = check_google_key(saved)
        reply(f"Saved Google key {key_hint(saved)}: {message}")
        return
      if not valid_google_key(key):
        self._json(400, {"success": 0, "error": "A Google Maps API key starts with AIza and is 39 characters"}, cookie)
        return
      ok, message = check_google_key(key)
      if ok is False:
        self._json(400, {"success": 0, "error": f"Not saved: {message}"}, cookie)
        return
      try:
        put_google_key(key)
      except OSError as e:
        self._json(500, {"success": 0, "error": f"Couldn't save the Google key on the device: {e}"}, cookie)
        return
      reply(f"Google key {key_hint(key)} saved. {message}")
    elif path == "/api/google_key_remove":
      remove_google_key()
      reply("Google key removed")
    elif path == "/api/assistnow":
      # u-blox AssistNow token: pigeond downloads the satellite data straight from u-blox with it (fix in seconds
      # instead of a cold start); without one it tries comma's AGPS proxy, which this device can't use
      token = str(data.get("token", "")).strip()
      if token and not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token):
        self._json(400, {"success": 0, "error": "That doesn't look like a u-blox AssistNow token"}, cookie)
        return
      try:
        if token:
          self.params.put("AssistNowToken", token)
        else:
          self.params.remove("AssistNowToken")
      except Exception as e:
        self._json(500, {"success": 0, "error": f"Couldn't save it on the device: {type(e).__name__}"}, cookie)
        return
      reply("AssistNow token saved: the GPS uses it on its next download" if token else "AssistNow token removed")
    elif path == "/api/tailscale":
      # on/off, and the auth key from the Tailscale admin page (kept on the device for later logins: tailscale_manager)
      key = str(data.get("authkey", "")).strip()
      if key and not tailscale.valid_authkey(key):
        self._json(400, {"success": 0, "error": "A Tailscale auth key starts with tskey-"}, cookie)
        return
      try:
        if key:
          tailscale.save_authkey(key)
        if "enabled" in data:
          tailscale.set_enabled(bool(data["enabled"]))
      except OSError as e:
        self._json(500, {"success": 0, "error": f"Couldn't save it on the device: {e}"}, cookie)
        return
      on = tailscale.enabled()
      reply(("Tailscale on" if on else "Tailscale off") + (": joining your network with the key" if key and on else ""),
            tailscale=tailscale.describe())
    elif path == "/api/token_remove":
      remove_mapbox_token(self.params)
      reply("Token removed")
    elif path == "/api/pin":
      new_pin = str(data.get("new_pin", "")).strip()
      if pin in (None, ""):
        self._json(400, {"success": 0, "error": "Enter the current PIN too"}, cookie)
        return
      if not valid_pin(new_pin):
        self._json(400, {"success": 0, "error": "The PIN is 4 to 8 digits"}, cookie)
        return
      try:
        save_pin(new_pin, self.pin_file)
      except OSError as e:
        self._json(500, {"success": 0, "error": f"Couldn't save the PIN on the device: {e}"}, cookie)
        return
      self.guard.pin = new_pin
      self.store.end_all_sessions()  # other phones sign in again with the new PIN; this one stays signed in
      cookie = self._cookie(self.store.new_session())
      reply("PIN changed")
    elif path == "/api/places":
      reply("OK", places=self._places(), key=self.store.key)
    elif path == "/api/place_save":
      name = str(data.get("name", "")).strip()
      if not slugify(name):
        self._json(400, {"success": 0, "error": "Give the place a name (letters or digits)"}, cookie)
        return
      destination, error = parse_route(str(data.get("text", "")), self._resolver())
      if destination is None:
        self._json(400, {"success": 0, "error": error}, cookie)
        return
      try:
        self.store.save_place(name, destination)
      except (ValueError, OSError) as e:
        self._json(400, {"success": 0, "error": str(e)}, cookie)
        return
      reply(f"Saved {name}", places=self._places(), key=self.store.key)
    elif path == "/api/place_delete":
      self.store.delete_place(str(data.get("slug", "")))
      reply("Deleted", places=self._places(), key=self.store.key)
    elif path == "/api/place_go":
      place = self.store.places.get(str(data.get("slug", "")))
      if place is None:
        self._json(404, {"success": 0, "error": "Unknown place"}, cookie)
        return
      self._set_destination(place["destination"], f"saved place {place.get('name')!r} (page button)")
      reply(f"Navigating to {place.get('name')}")
    elif path == "/api/shortcut_reset":
      self.store.reset_key()
      reply("New shortcut links: make the shortcuts again", places=self._places(), key=self.store.key)
    elif path == "/api/status":
      reply("OK")
    else:
      self._json(404, {"success": 0, "error": "not found"}, cookie)


def main():
  import sys
  if sys.argv[1:2] == ["explain"] and len(sys.argv) == 3:  # python3 -m openpilot.sunnypilot.navd.local_server explain <link>
    print("\n".join(explain_link(sys.argv[2])))
    return
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  Handler.params = Params()
  Handler.guard = Guard(load_or_create_pin())
  Handler.key_guard = Guard(secrets.token_hex(16))
  Handler.store = Store()
  server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
  cloudlog.warning(f"nav_local: destination page on port {PORT}")
  server.serve_forever()


if __name__ == "__main__":
  main()

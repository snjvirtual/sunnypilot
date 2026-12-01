#!/usr/bin/env python3
"""
snjvirtual/sp: local "set destination" page for NavAlpha (navd), for a C3XL with no comma/sunnylink cloud path.

Open http://<device IP>:8099 from a phone on the same network (home Wi-Fi or the phone's hotspot), enter the PIN,
paste coordinates or a Google / Apple Maps link (short links too), and press Go. Several lines = waypoints in order,
the last line is the destination. It writes the NavDestination param exactly like Nav2Pilot's setNavRoute
(openpilot/sunnypilot/navd/athena.py), so navd routes it the same way, with the Mapbox token if one is saved.

JSON API (for an iOS Shortcut / Android share action):
  POST /api/destination  {"pin": "123456", "text": "<link or 'lat, lon', one per line>"}
  POST /api/clear        {"pin": "123456"}
  POST /api/token        {"pin": "123456", "token": "pk.xxx" or ""}
  POST /api/status       {"pin": "123456"}

The PIN is generated on first start and kept in /data/params_extra/NavLocalPin (shown on the onroad navigation panel).
Plain HTTP on the device's networks: anyone without the PIN gets 403; 5 wrong PINs lock that client out for 60 s.
"""
import hmac
import html
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR, get_mapbox_token, put_mapbox_token, remove_mapbox_token, \
  valid_mapbox_token
from openpilot.sunnypilot.navd.waypoints import DESTINATION_PARAM, MAX_WAYPOINTS, parse_waypoints, valid_coordinate

PORT = int(os.environ.get("NAV_LOCAL_PORT", "8099"))
PIN_FILE = EXTRA_PARAMS_DIR / "NavLocalPin"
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


def resolve_short_link(url: str, timeout: float = 8.0) -> tuple[float, float] | None:
  """Follow a short link (maps.app.goo.gl/...) and read the coordinates from where it lands. Needs internet."""
  import requests
  try:
    response = requests.get(url, timeout=timeout, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
  except requests.RequestException:
    return None
  for hop in [r.headers.get("Location", "") for r in response.history] + [response.url]:
    found = coords_from_url(hop) if hop else None
    if found:
      return found
  return coords_from_page(response.text[:500_000])


def parse_location(text: str, resolver=resolve_short_link) -> tuple[float, float] | None:
  """'lat, lon', a Maps URL, or text containing one (an iOS/Android share is often 'Name\\nhttps://...')."""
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
  for url in urls:
    host = urllib.parse.urlparse(url).hostname or ""
    if resolver is not None and any(host == h or host.endswith("." + h) for h in SHORT_LINK_HOSTS):
      found = resolver(url)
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
  if len(entries) == 2 and _URL.search(entries[1]) and not _URL.search(entries[0]) and _pair(entries[0]) is None:
    entries = [entries[1]]  # "Place name\nhttps://maps..." from a share sheet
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
    if re.fullmatch(r"\d{6}", pin):
      return pin
  except OSError:
    pass
  pin = f"{secrets.randbelow(10**6):06d}"
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  tmp.write_text(pin, encoding="utf-8")
  os.chmod(tmp, 0o600)  # the UI runs as the same user and shows it
  os.replace(tmp, path)
  return pin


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
</style></head><body>
<h2>C3XL navigation</h2>
<input id="pin" inputmode="numeric" autocomplete="off" placeholder="PIN (shown on the device's navigation panel)">
<textarea id="text" rows="4" placeholder="Paste a Google/Apple Maps link or 'lat, lon'.&#10;Several lines = waypoints, last line = destination."></textarea>
<button onclick="send('destination')">Go</button><button class="alt" onclick="send('clear')">Clear destination</button>
<div id="msg"></div><div id="status"><small>__STATUS__</small></div>
<fieldset><legend>Mapbox token</legend><small>Route requests go to Mapbox with your public token (pk.…). Leave empty and save to remove it.</small>
<input id="token" autocomplete="off" placeholder="pk.…"><button class="alt" onclick="send('token')">Save token</button></fieldset>
<script>
const pin=document.getElementById('pin');try{pin.value=localStorage.getItem('navpin')||''}catch(e){}
async function send(kind){
  const body={pin:pin.value};if(kind==='destination')body.text=document.getElementById('text').value;
  if(kind==='token')body.token=document.getElementById('token').value.trim();
  const m=document.getElementById('msg');m.textContent='…';
  try{const r=await fetch('/api/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const j=await r.json();m.textContent=j.success?(j.message||'Done'):(j.error||'Failed');
    if(j.success){try{localStorage.setItem('navpin',pin.value)}catch(e){}}
    if(j.status)document.getElementById('status').innerHTML='<small>'+j.status+'</small>';}
  catch(e){m.textContent='Device not reachable'}}
</script></body></html>"""


def describe(destination) -> str:
  if not isinstance(destination, dict):
    return "No destination set."
  stops = destination.get("waypoints") or []
  text = f"Destination: {destination.get('latitude', 0):.6f}, {destination.get('longitude', 0):.6f}"
  return text + (f" via {len(stops)} waypoint(s)." if stops else ".")


class Handler(BaseHTTPRequestHandler):
  guard: Guard
  params = None
  server_version = "c3xl-nav/1"
  timeout = 10  # seconds per request (slow or stalled clients are dropped)

  def log_message(self, fmt, *args):
    try:  # logging must never break a request
      from openpilot.common.swaglog import cloudlog
      cloudlog.debug("nav_local %s " + fmt, self.address_string(), *args)
    except Exception:
      pass

  def _json(self, code: int, payload: dict):
    body = json.dumps(payload).encode()
    self.send_response(code)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    self.end_headers()
    self.wfile.write(body)

  def _status(self) -> str:
    saved = get_mapbox_token(self.params)
    token = f"Mapbox token saved (…{saved[-4:]})." if saved else "No Mapbox token: routes can't be computed."
    return html.escape(describe(self.params.get(DESTINATION_PARAM)) + " " + token)

  def do_GET(self):
    if urllib.parse.urlparse(self.path).path != "/":
      self._json(404, {"success": 0, "error": "not found"})
      return
    body = PAGE.replace("__STATUS__", "Enter the PIN and press Go or Save to see the status.").encode()
    self.send_response(200)
    self.send_header("Content-Type", "text/html; charset=utf-8")
    self.send_header("Content-Length", str(len(body)))
    self.send_header("Cache-Control", "no-store")
    self.end_headers()
    self.wfile.write(body)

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
    except (ValueError, UnicodeDecodeError):
      self._json(400, {"success": 0, "error": "bad request"})
      return
    ok, reason = self.guard.check(data.get("pin"), self.client_address[0])
    if not ok:
      self._json(403, {"success": 0, "error": reason})
      return
    if path == "/api/destination":
      destination, error = parse_route(str(data.get("text", "")))
      if destination is None:
        self._json(400, {"success": 0, "error": error})
        return
      self.params.put(DESTINATION_PARAM, destination, block=True)
      self._json(200, {"success": 1, "message": "Destination sent to the car", "status": self._status()})
    elif path == "/api/clear":
      self.params.remove(DESTINATION_PARAM)
      self._json(200, {"success": 1, "message": "Destination cleared", "status": self._status()})
    elif path == "/api/token":
      token = str(data.get("token", "")).strip()
      if token == "":
        remove_mapbox_token(self.params)
      elif valid_mapbox_token(token):
        try:
          put_mapbox_token(token, self.params)
        except OSError as e:
          self._json(500, {"success": 0, "error": f"Couldn't save the token on the device: {e}"})
          return
      else:
        self._json(400, {"success": 0, "error": "A Mapbox public token starts with pk."})
        return
      self._json(200, {"success": 1, "message": "Token saved" if token else "Token removed", "status": self._status()})
    elif path == "/api/status":
      self._json(200, {"success": 1, "message": "OK", "status": self._status()})
    else:
      self._json(404, {"success": 0, "error": "not found"})


def main():
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  Handler.params = Params()
  Handler.guard = Guard(load_or_create_pin())
  server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
  cloudlog.warning(f"nav_local: destination page on port {PORT}")
  server.serve_forever()


if __name__ == "__main__":
  main()

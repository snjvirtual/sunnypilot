"""snjvirtual/sp: parsing and PIN guard of the local destination page (no network: short links use a fake resolver)."""
import pytest

from openpilot.sunnypilot.navd import local_server as ls

TPE101 = (25.033964, 121.564468)


@pytest.mark.parametrize("text", [
  "25.033964, 121.564468",
  "25.033964 121.564468",
  "https://www.google.com/maps/place/Taipei+101/@25.0339640,121.5644680,17z",
  "https://www.google.com/maps/place/Taipei+101/@25.03,121.56,17z/data=!3m1!4b1!4m6!3m5!1s0x0:0x0!8m2!3d25.033964!4d121.564468",
  "https://www.google.com/maps/dir/?api=1&destination=25.033964%2C121.564468",
  "https://maps.google.com/?q=25.033964,121.564468",
  "https://maps.apple.com/?ll=25.033964,121.564468&q=Taipei%20101",
  "https://maps.apple.com/place?coordinate=25.033964,121.564468&name=Taipei%20101",
  "Taipei 101 https://maps.apple.com/?address=Xinyi&ll=25.033964,121.564468",
])
def test_parse_location_formats(text):
  lat, lon = ls.parse_location(text, resolver=None)
  assert (round(lat, 6), round(lon, 6)) == TPE101


def test_destination_beats_viewport():
  url = "https://www.google.com/maps/dir/?api=1&destination=25.0,121.5&center=24.0,120.0"
  assert ls.parse_location(url, resolver=None) == (25.0, 121.5)


def test_short_link_uses_resolver():
  calls = []
  def fake(url):
    calls.append(url)
    return TPE101
  assert ls.parse_location("Taipei 101\nhttps://maps.app.goo.gl/AbCdEf", resolver=fake) == TPE101
  assert calls == ["https://maps.app.goo.gl/AbCdEf"]


def test_unknown_link_and_garbage():
  assert ls.parse_location("https://example.com/somewhere", resolver=None) is None
  assert ls.parse_location("hello world", resolver=None) is None
  assert ls.parse_location("0, 0", resolver=None) is None
  assert ls.parse_location("95, 10", resolver=None) is None


def test_parse_route_waypoints_in_order():
  dest, err = ls.parse_route("24.1, 120.6\n24.5, 120.9\n25.033964, 121.564468", resolver=None)
  assert err == ""
  assert (dest["latitude"], dest["longitude"]) == TPE101
  assert [(w["latitude"], w["longitude"], w["via"]) for w in dest["waypoints"]] == [(24.1, 120.6, False), (24.5, 120.9, False)]


def test_parse_route_share_sheet_name_plus_link_is_one_place():
  dest, err = ls.parse_route("Taipei 101\nhttps://maps.google.com/?q=25.033964,121.564468", resolver=None)
  assert err == "" and "waypoints" not in dest and (dest["latitude"], dest["longitude"]) == TPE101


def test_parse_route_errors():
  assert ls.parse_route("", resolver=None)[0] is None
  dest, err = ls.parse_route("25, 121\nnot a place", resolver=None)
  assert dest is None and "not a place" in err
  too_many = "\n".join(["24.1, 120.6"] * (ls.MAX_WAYPOINTS + 1) + ["25.0, 121.5"])
  assert ls.parse_route(too_many, resolver=None)[0] is None


def test_guard_pin_and_lockout(monkeypatch):
  g = ls.Guard("123456")
  assert g.check("123456") == (True, "")
  for _ in range(ls.MAX_FAILURES - 1):
    assert g.check("000000")[0] is False
  assert g.check("123456")[0] is True  # a right PIN resets the count
  for _ in range(ls.MAX_FAILURES):
    g.check("000000")
  ok, reason = g.check("123456")
  assert not ok and "Too many" in reason
  assert g.check(None)[0] is False


def test_pin_file_created_and_reused(tmp_path):
  path = tmp_path / "NavLocalPin"
  pin = ls.load_or_create_pin(path)
  assert len(pin) == 6 and pin.isdigit() and ls.load_or_create_pin(path) == pin


def test_lockout_is_per_client():
  g = ls.Guard("123456")
  for _ in range(ls.MAX_FAILURES):
    g.check("000000", "10.0.0.9")
  assert g.check("123456", "10.0.0.9")[0] is False
  assert g.check("123456", "10.0.0.2") == (True, "")


def test_http_rejects_bad_length_before_pin_and_accepts_destination(monkeypatch, tmp_path):
  import sys
  import types
  fake_params_module = types.ModuleType("openpilot.common.params")  # the real one needs the device's libparams
  fake_params_module.UnknownKeyName = type("UnknownKeyName", (Exception,), {})
  fake_params_module.Params = object
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params_module)
  import http.client
  import json
  import threading
  from http.server import ThreadingHTTPServer

  class FakeParams:
    def __init__(self):
      self.store = {}
    def get(self, key):
      return self.store.get(key)
    def put(self, key, value, block=False):
      self.store[key] = value
    def remove(self, key):
      self.store.pop(key, None)

  ls.Handler.params = FakeParams()
  ls.Handler.guard = ls.Guard("123456")
  ls.Handler.key_guard = ls.Guard("unused-key-guard")
  ls.Handler.store = ls.Store(tmp_path / "NavLocal.json")
  ls.Handler.pin_file = tmp_path / "NavLocalPin"
  server = ThreadingHTTPServer(("127.0.0.1", 0), ls.Handler)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  port = server.server_address[1]
  try:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest("POST", "/api/status")
    c.putheader("Content-Length", "-1")
    c.endheaders()
    assert c.getresponse().status == 400
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", "/api/destination", json.dumps({"pin": "000000", "text": "25.0, 121.5"}), {"Content-Type": "application/json"})
    assert c.getresponse().status == 403
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", "/api/destination", json.dumps({"pin": "123456", "text": "25.0, 121.5"}), {"Content-Type": "application/json"})
    r = c.getresponse()
    assert r.status == 200 and json.loads(r.read())["success"] == 1
    assert ls.Handler.params.store["NavDestination"] == {"latitude": 25.0, "longitude": 121.5}
  finally:
    server.shutdown()


# ---------------------------------------------------------------- logins, fixed PIN, saved places, shortcut links

def _server(monkeypatch, tmp_path):
  import sys
  import threading
  import types
  from http.server import ThreadingHTTPServer
  fake = types.ModuleType("openpilot.common.params")
  fake.UnknownKeyName = type("UnknownKeyName", (Exception,), {})
  fake.Params = object
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake)

  class FakeParams:
    def __init__(self):
      self.store = {}
    def get(self, key):
      return self.store.get(key)
    def put(self, key, value, block=False):
      self.store[key] = value
    def remove(self, key):
      self.store.pop(key, None)

  ls.Handler.params = FakeParams()
  ls.Handler.guard = ls.Guard("123456")
  ls.Handler.key_guard = ls.Guard("unused-key-guard")
  ls.Handler.store = ls.Store(tmp_path / "NavLocal.json")
  ls.Handler.pin_file = tmp_path / "NavLocalPin"
  server = ThreadingHTTPServer(("127.0.0.1", 0), ls.Handler)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  return server, server.server_address[1]


def _post(port, path, body, cookie=""):
  import http.client
  import json
  c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
  headers = {"Content-Type": "application/json"}
  if cookie:
    headers["Cookie"] = cookie
  c.request("POST", path, json.dumps(body), headers)
  r = c.getresponse()
  set_cookie = r.getheader("Set-Cookie") or ""
  return r.status, json.loads(r.read()), set_cookie.split(";")[0]


def _get(port, path, cookie=""):
  import http.client
  c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
  c.request("GET", path, headers={"Cookie": cookie} if cookie else {})
  r = c.getresponse()
  return r.status, r.read().decode()


def test_pin_once_then_the_login_cookie_is_enough(monkeypatch, tmp_path):
  server, port = _server(monkeypatch, tmp_path)
  try:
    assert _post(port, "/api/status", {})[0] == 403
    status, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    assert status == 200 and cookie.startswith("navsession=")
    assert "navsession" not in (tmp_path / "NavLocal.json").read_text()  # only hashes are stored
    status, j, _ = _post(port, "/api/destination", {"text": "25.0, 121.5"}, cookie)
    assert status == 200 and ls.Handler.params.store["NavDestination"] == {"latitude": 25.0, "longitude": 121.5}
    ls.Handler.store = ls.Store(tmp_path / "NavLocal.json")  # survives a restart
    assert _post(port, "/api/status", {}, cookie)[0] == 200
    assert _post(port, "/api/logout", {}, cookie)[0] == 200
    assert _post(port, "/api/status", {}, cookie)[0] == 403
  finally:
    server.shutdown()


def test_change_pin_is_fixed_and_signs_other_phones_out(monkeypatch, tmp_path):
  server, port = _server(monkeypatch, tmp_path)
  try:
    _, _, other = _post(port, "/api/status", {"pin": "123456"})
    assert _post(port, "/api/pin", {"new_pin": "2468"}, other)[0] == 400  # needs the current PIN
    assert _post(port, "/api/pin", {"pin": "123456", "new_pin": "12"})[0] == 400
    status, _, mine = _post(port, "/api/pin", {"pin": "123456", "new_pin": "2468"})
    assert status == 200 and mine.startswith("navsession=")
    assert (tmp_path / "NavLocalPin").read_text() == "2468" and ls.load_or_create_pin(tmp_path / "NavLocalPin") == "2468"
    assert _post(port, "/api/status", {}, other)[0] == 403
    assert _post(port, "/api/status", {}, mine)[0] == 200
    assert _post(port, "/api/status", {"pin": "123456"})[0] == 403
    assert _post(port, "/api/status", {"pin": "2468"})[0] == 200
  finally:
    server.shutdown()


def test_saved_place_and_its_shortcut_link(monkeypatch, tmp_path):
  server, port = _server(monkeypatch, tmp_path)
  try:
    _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    status, j, _ = _post(port, "/api/place_save", {"name": "Work", "text": "25.033, 121.565"}, cookie)
    assert status == 200 and j["places"][0]["slug"] == "work" and j["key"]
    key = j["key"]
    assert _get(port, "/go/work?k=wrong")[0] == 403
    status, page = _get(port, f"/go/work?k={key}")  # a Shortcut / Home Screen icon: no cookie, only the key
    assert status == 200 and "Navigating to Work" in page
    assert ls.Handler.params.store["NavDestination"] == {"latitude": 25.033, "longitude": 121.565}
    assert _get(port, f"/go/home?k={key}")[0] == 404
    _, j, _ = _post(port, "/api/shortcut_reset", {}, cookie)
    assert j["key"] != key and _get(port, f"/go/work?k={key}")[0] == 403
    assert _get(port, f"/go/work?k={j['key']}")[0] == 200
    _post(port, "/api/place_delete", {"slug": "work"}, cookie)
    assert _get(port, f"/go/work?k={j['key']}")[0] == 404
  finally:
    server.shutdown()


def test_wrong_place_keys_lock_the_client_out(monkeypatch, tmp_path):
  server, port = _server(monkeypatch, tmp_path)
  try:
    _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    key = _post(port, "/api/place_save", {"name": "Home", "text": "25.0, 121.5"}, cookie)[1]["key"]
    for _ in range(ls.MAX_FAILURES):
      assert _get(port, "/go/home?k=guess")[0] == 403
    assert _get(port, f"/go/home?k={key}")[0] == 403  # locked out for LOCKOUT_S, even with the right key
    assert _get(port, "/go/home", cookie)[0] == 200    # the signed-in page still works
  finally:
    server.shutdown()


def test_token_is_checked_with_mapbox_and_an_empty_save_keeps_it(monkeypatch, tmp_path):
  # the mapbox module the server's functions were imported from (another test may have reloaded the package's copy)
  monkeypatch.setitem(ls.put_mapbox_token.__globals__, "EXTRA_PARAMS_DIR", tmp_path)
  server, port = _server(monkeypatch, tmp_path)
  verdict = {"ok": False}
  monkeypatch.setattr(ls, "check_mapbox_token",
                      lambda token, timeout=8.0: (verdict["ok"], "Mapbox accepts the token" if verdict["ok"] else "Mapbox refuses the token (TokenInvalid)"))
  try:
    _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    status, j, _ = _post(port, "/api/token", {"token": "pk.bad.token"}, cookie)
    assert status == 400 and "refuses" in j["error"] and not (tmp_path / "MapboxToken").exists()
    verdict["ok"] = True
    status, j, _ = _post(port, "/api/token", {"token": "pk.good.tokenABCD"}, cookie)
    assert status == 200 and (tmp_path / "MapboxToken").read_text() == "pk.good.tokenABCD" and "ABCD" in j["status"]
    status, j, _ = _post(port, "/api/token", {"token": ""}, cookie)  # empty: tests, never removes
    assert status == 200 and "accepts" in j["message"] and (tmp_path / "MapboxToken").exists()
    assert _post(port, "/api/token_remove", {}, cookie)[0] == 200 and not (tmp_path / "MapboxToken").exists()
  finally:
    server.shutdown()


def test_assistnow_token_is_saved_as_the_param_pigeond_reads(monkeypatch, tmp_path):
  server, port = _server(monkeypatch, tmp_path)
  try:
    _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    assert _post(port, "/api/assistnow", {"token": "bad token!"}, cookie)[0] == 400
    status, j, _ = _post(port, "/api/assistnow", {"token": "AbCdEfGhIjKlMnOpQrStUv"}, cookie)
    assert status == 200 and ls.Handler.params.store["AssistNowToken"] == "AbCdEfGhIjKlMnOpQrStUv"
    assert _post(port, "/api/assistnow", {"token": ""}, cookie)[0] == 200 and "AssistNowToken" not in ls.Handler.params.store
    assert _post(port, "/api/assistnow", {"token": "AbCdEfGhIjKlMnOpQrStUv"})[0] == 403  # needs a login
  finally:
    server.shutdown()


def test_tailscale_switch_and_key_from_the_page(monkeypatch, tmp_path):
  from openpilot.sunnypilot import tailscale_manager as tsm
  extra = tmp_path / "extra"
  for name, value in {"EXTRA": extra, "ENABLED_FILE": extra / "TailscaleEnabled", "AUTHKEY_FILE": extra / "TailscaleAuthKey",
                      "STATUS_FILE": extra / "TailscaleStatus.json"}.items():
    monkeypatch.setattr(tsm, name, value)
  server, port = _server(monkeypatch, tmp_path)
  try:
    _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
    assert _post(port, "/api/tailscale", {"enabled": True, "authkey": "not-a-key"}, cookie)[0] == 400
    status, j, _ = _post(port, "/api/tailscale", {"enabled": True, "authkey": "tskey-auth-ABCDEFGHIJKL"}, cookie)
    assert status == 200 and tsm.enabled() and tsm.AUTHKEY_FILE.read_text() == "tskey-auth-ABCDEFGHIJKL"
    assert oct(tsm.AUTHKEY_FILE.stat().st_mode & 0o777) == "0o600" and "tailscale" in j
    _post(port, "/api/tailscale", {"enabled": False}, cookie)
    assert not tsm.enabled()
    assert _post(port, "/api/tailscale", {"enabled": True})[0] == 403  # needs a login
  finally:
    server.shutdown()


def test_a_places_own_coordinates_beat_a_viewport_centre_from_an_earlier_redirect():
  from openpilot.sunnypilot.navd import local_server as ls
  first = "https://www.google.com/maps/@25.0294,121.5205,15z?entry=tts"  # only the map's viewport
  last = "https://www.google.com/maps/place/Some+Place/@25.0300,121.5210,17z/data=!3m1!4b1!4m6!3m5!8m2!3d25.2000!4d121.7000"
  assert ls.best_coordinates([first, last]) == (25.2, 121.7)  # the place, not the viewport of the first hop
  assert ls.best_coordinates([last, first]) == (25.2, 121.7)
  # nothing but viewports: the first one is used as before
  assert ls.best_coordinates([first]) == (25.0294, 121.5205)
  # the place's coordinates only in the landing page's HTML
  assert ls.best_coordinates([first], page_text='..."!3d24.1!4d120.6"...') == (24.1, 120.6)
  # an explicit destination in a query wins over everything
  assert ls.best_coordinates([first, "https://www.google.com/maps?daddr=23.5,121.0"]) == (23.5, 121.0)
  assert ls.best_coordinates([], "") is None


def test_every_destination_change_is_logged_with_its_source_and_what_it_replaced():
  from openpilot.sunnypilot.navd import local_server as ls
  line = ls.log_destination_change("saved place 'Taipei' (page button)", "192.168.1.20", {"latitude": 24.9301, "longitude": 121.2819},
                                   {"latitude": 25.0293, "longitude": 121.5206, "waypoints": [[1, 2, False]]})
  assert "25.0293,121.5206 +1 stops" in line and "saved place 'Taipei'" in line and "was 24.9301,121.2819" in line and "192.168.1.20" in line
  assert "none" in ls.log_destination_change("page: clear", "", {"latitude": 1.0, "longitude": 2.0}, None)
  assert ls.rounded(None) == "none" and ls.rounded({"x": 1}) == "none"


def test_all_ways_to_set_a_destination_log_through_one_function():
  import inspect

  from openpilot.sunnypilot.navd import local_server as ls
  src = inspect.getsource(ls)
  assert src.count("self.params.put(DESTINATION_PARAM") == 1  # only inside _set_destination
  assert src.count("self._set_destination(") == 3 and "log_destination_change(source" in src


class _Resp:
  def __init__(self, url, history=(), text="", features=None):
    self.url, self.history, self.text = url, list(history), text
    self.headers = {}
    self._features = features

  def json(self):
    return {"features": self._features}


class _Hop:
  def __init__(self, location):
    self.headers = {"Location": location}


GOOGLE_DIRECTIONS = "".join([
  "https://maps.google.com/maps?daddr=2+%E4%B9%8B+8,+No.+95,+Zhongzheng+Rd,+Bade+District,+Taoyuan+City,+334",
  "&saddr=24.8104505,120.9700469&dirflg=d&ftid=0x1:0x2"])


def _link_world(geocode_center, view="24.9331712,121.2776448"):
  """The real link's shape: two redirects to a directions page with a TEXT destination and only a viewport centre."""
  page = f'..."center={view.split(",")[0]}%2C{view.split(",")[1]}"...'
  chain = [_Hop(GOOGLE_DIRECTIONS.replace("/maps?", "/?")), _Hop(GOOGLE_DIRECTIONS)]
  calls = []

  def get(url, **kw):
    calls.append((url, kw.get("params")))
    if "geocoding" in url:
      return _Resp(url, features=[{"center": geocode_center}] if geocode_center else [])
    return _Resp(GOOGLE_DIRECTIONS, history=chain, text=page)
  return get, calls


def test_a_directions_link_with_a_text_address_is_looked_up_near_the_map_view():
  from openpilot.sunnypilot.navd import local_server as ls
  get, calls = _link_world([121.28297, 24.929419])  # Mapbox: lon, lat of the address
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get) == (24.929419, 121.28297)
  geo = [c for c in calls if "geocoding" in c[0]][0]
  assert "Zhongzheng" in __import__("urllib.parse").parse.unquote(geo[0]) and geo[1]["proximity"] == "121.27764,24.93317"  # biased to the view


def test_the_mapbox_lookup_is_temporary_geocoding_never_permanent():
  """Mapbox bills `mapbox.places` as Temporary Geocoding (free tier); `-permanent` or `permanent=true` would be Permanent (paid, sales-only)."""
  import urllib.parse
  from openpilot.sunnypilot.navd import local_server as ls
  sent = []

  def get(url, **kw):
    sent.append((url, kw.get("params") or {}))
    return _Resp(url, features=[{"center": [121.28, 24.93]}])
  assert ls.geocode_address("Zhongzheng Rd 95, Taoyuan", (24.93, 121.27), "pk.t", get=get) == (24.93, 121.28)
  (url, params), = sent
  assert ls.MAPBOX_GEOCODE_URL == "https://api.mapbox.com/geocoding/v5/mapbox.places"
  assert url.startswith("https://api.mapbox.com/geocoding/v5/mapbox.places/") and url.endswith(".json")
  assert "permanent" not in url.lower() and not any("permanent" in str(k).lower() or "permanent" in str(v).lower() for k, v in params.items())
  assert set(params) == {"access_token", "limit", "proximity"} and params["limit"] == "1"  # one result: one request, one billed lookup
  assert "Zhongzheng" in urllib.parse.unquote(url)


def test_no_geocoding_call_exists_outside_the_user_submitted_link():
  """A lookup must follow user activity: the only caller is the link resolver, and no other module in navd names a geocoding endpoint."""
  import re
  from pathlib import Path
  navd = Path(__file__).resolve().parents[1]
  hits = {p.name for p in navd.glob("*.py") if re.search(r"geocoding/v|mapbox\.places|search/geocode|searchbox", p.read_text(encoding="utf-8"))}
  assert hits == {"local_server.py"}


def test_without_a_token_or_when_the_lookup_fails_or_is_far_away_the_view_centre_is_kept():
  from openpilot.sunnypilot.navd import local_server as ls
  view = (24.9331712, 121.2776448)
  get, _ = _link_world([121.28297, 24.929419])
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get) == view  # no token
  get, _ = _link_world(None)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get) == view  # no match
  get, _ = _link_world([121.5206, 25.0293])  # same street name, but Taipei's Zhongzheng District 26 km away
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get) == view


def test_exact_place_coordinates_never_trigger_a_lookup():
  from openpilot.sunnypilot.navd import local_server as ls
  place = "https://www.google.com/maps/place/X/@24.9,121.2,17z/data=!3m1!4b1!8m2!3d24.93!4d121.28"

  def get(url, **kw):
    assert "geocoding" not in url
    return _Resp(place, history=[_Hop(place)], text="")
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get) == (24.93, 121.28)


def test_address_text_is_only_taken_when_it_is_not_a_coordinate_pair():
  from openpilot.sunnypilot.navd import local_server as ls
  assert ls.address_text([GOOGLE_DIRECTIONS]).startswith("2 之 8, No. 95, Zhongzheng Rd")
  assert ls.address_text(["https://maps.google.com/?daddr=25.03,121.52"]) is None
  assert ls.address_text([]) is None

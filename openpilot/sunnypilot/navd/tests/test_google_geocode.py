"""snjvirtual/sp: the user's own Google Maps key (settings page, 0600 file, last four characters shown), and the lookup of the place of a
shared link that has a name or an address but no exact coordinates (Google first, then Mapbox). Nothing here uses the network."""
import json
import os
import urllib.parse
from types import SimpleNamespace as NS

import pytest

from openpilot.sunnypilot.navd import google_geocode as G
from openpilot.sunnypilot.navd import local_server as ls
from openpilot.sunnypilot.navd.tests.test_local_server import _get, _post, _server

KEY = "AIza" + "A" * 31 + "wxyz"  # not a real key
VIEW = (24.933171, 121.277645)  # a map view centre, as in a real Google link
HOTEL = (24.8708, 121.2503)  # where Google finds the place: 7 km from that view


@pytest.fixture(autouse=True)
def key_dir(monkeypatch, tmp_path):
  monkeypatch.setattr(G.mapbox, "EXTRA_PARAMS_DIR", tmp_path)  # the module the key file's folder is read from
  G._sent.clear()
  yield tmp_path
  G._sent.clear()


class Answer:
  def __init__(self, payload=None, boom=None):
    self.payload, self.boom = payload, boom

  def json(self):
    if self.boom:
      raise self.boom
    return self.payload


def google_answer(lat=HOTEL[0], lon=HOTEL[1], status="OK"):
  results = [{"geometry": {"location": {"lat": lat, "lng": lon}}}] if status == "OK" else []
  return Answer({"status": status, "results": results})


# ---------------------------------------------------------------------------------- the key file

def test_key_format():
  assert G.valid_google_key(KEY)
  assert not G.valid_google_key("AIza" + "A" * 34) and not G.valid_google_key("AIza" + "A" * 36)
  assert not G.valid_google_key("pk.abc.def") and not G.valid_google_key(None) and not G.valid_google_key("")
  assert not G.valid_google_key("AIza" + "A" * 34 + "!")


def test_the_key_is_saved_read_and_removed_with_a_private_file(key_dir):
  assert G.get_google_key() is None
  old_umask = os.umask(0)  # even a permissive umask leaves the file private: it is created 0600
  try:
    G.put_google_key(KEY)
  finally:
    os.umask(old_umask)
  path = key_dir / "GoogleMapsKey"
  assert G.get_google_key() == KEY and oct(path.stat().st_mode & 0o777) == "0o600"
  assert [p.name for p in key_dir.iterdir()] == ["GoogleMapsKey"]  # no temp file left behind
  G.put_google_key("AIza" + "B" * 35)  # a new key replaces it
  assert G.get_google_key() == "AIza" + "B" * 35
  G.remove_google_key()
  G.remove_google_key()  # twice is fine
  assert G.get_google_key() is None and not path.exists()


def test_a_damaged_key_file_is_no_key(key_dir):
  (key_dir / "GoogleMapsKey").write_text("garbage")
  assert G.get_google_key() is None
  (key_dir / "GoogleMapsKey").write_text("")
  assert G.get_google_key() is None


def test_the_hint_shows_four_characters_only():
  assert G.key_hint(KEY) == "…wxyz" and KEY[:-4] not in G.key_hint(KEY)
  assert G.key_hint(None) == "none"


# ---------------------------------------------------------------------------------- one lookup

def test_the_first_location_is_taken_and_the_request_carries_the_key_and_a_soft_bias():
  calls = []

  def get(url, params=None, timeout=None):
    calls.append((url, params, timeout))
    return google_answer()
  assert G.google_geocode("Taoyuan Yuehua Hotel", KEY, VIEW, get) == HOTEL
  url, params, timeout = calls[0]
  assert url == G.GEOCODE_URL and params["key"] == KEY and params["address"] == "Taoyuan Yuehua Hotel" and timeout
  south, west, north, east = (float(v) for v in params["bounds"].replace("|", ",").split(","))
  assert south < VIEW[0] < north and west < VIEW[1] < east and 0.3 < north - south < 0.5  # about 20 km each way
  G.google_geocode("x", KEY, None, get)
  assert "bounds" not in calls[1][1]  # no view, no bias


@pytest.mark.parametrize("status", ["ZERO_RESULTS", "REQUEST_DENIED", "OVER_QUERY_LIMIT", "INVALID_REQUEST", "UNKNOWN_ERROR"])
def test_anything_but_ok_is_no_point_and_the_status_is_reported(status):
  assert G.lookup("x", KEY, get=lambda *a, **k: google_answer(status=status)) == (None, status)
  assert G.google_geocode("x", KEY, get=lambda *a, **k: google_answer(status=status)) is None


def _result(lat, lng):
  return {"status": "OK", "results": [{"geometry": {"location": {"lat": lat, "lng": lng}}}]}


@pytest.mark.parametrize("payload", [{}, {"status": "OK"}, {"status": "OK", "results": [{}]}, _result(99, 0), _result("x", 1), _result(1, 181), []])
def test_odd_answers_never_crash_and_never_give_a_point(payload):
  point, _ = G.lookup("x", KEY, get=lambda *a, **k: Answer(payload))
  assert point is None


def test_a_failed_request_gives_nothing_and_leaks_nothing():
  def get(url, params=None, timeout=None):
    raise ConnectionError(f"HTTPSConnectionPool: {url}?key={params['key']} unreachable")  # what requests really puts in its errors
  result = G.lookup("x", KEY, get=get)
  assert result == (None, "NETWORK") and KEY not in repr(result)
  ok, message = G.check_google_key(KEY, get=get)
  assert ok is None and KEY not in message and "unreachable" not in message
  assert G.lookup("x", KEY, get=lambda *a, **k: Answer(boom=ValueError("not json"))) == (None, "NETWORK")


def test_a_day_of_lookups_is_capped_and_the_cap_lifts_after_a_day():
  now = {"t": 1000.0}
  calls = []

  def get(url, params=None, timeout=None):
    calls.append(1)
    return google_answer()
  for _ in range(G.MAX_LOOKUPS_PER_DAY):
    assert G.lookup("x", KEY, get=get, clock=lambda: now["t"])[1] == "OK"
  assert G.lookup("x", KEY, get=get, clock=lambda: now["t"]) == (None, "LIMIT")
  assert len(calls) == G.MAX_LOOKUPS_PER_DAY  # the 101st never left the device
  now["t"] += G.DAY_S + 1
  assert G.lookup("x", KEY, get=get, clock=lambda: now["t"])[1] == "OK"


@pytest.mark.parametrize("status, verdict, words", [
  ("OK", True, "accepts"), ("ZERO_RESULTS", True, "accepts"),
  ("REQUEST_DENIED", False, "Geocoding API"), ("INVALID_REQUEST", False, "refuses"),
  ("OVER_QUERY_LIMIT", None, "quota"), ("NETWORK", None, "not reachable"), ("UNKNOWN_ERROR", None, "UNKNOWN_ERROR"),
])
def test_the_check_says_what_google_said(status, verdict, words):
  ok, message = G.check_google_key(KEY, get=lambda *a, **k: google_answer(status=status))
  assert ok is verdict and words in message and KEY not in message


# ---------------------------------------------------------------------------------- the place of a link

PLACE = "https://www.google.com/maps/place/Taoyuan+Yuehua+Hotel+%26+Golf+Club/@24.933171,121.277645,17z/data=!3m1!4b1"


class Page:
  def __init__(self, url, history=(), text=""):
    self.url, self.history, self.text = url, list(history), text
    self.headers = {}


class Hop:
  def __init__(self, location):
    self.headers = {"Location": location}


def link_world(google, mapbox_center=None, final=PLACE):
  """The short link's redirect to a place page with a view centre only; Google answers with `google`, Mapbox with `mapbox_center`."""
  calls = []

  def get(url, **kw):
    calls.append((url, kw.get("params")))
    if "googleapis.com" in url:
      return google if isinstance(google, Answer) else google_answer(*google)
    if "api.mapbox.com" in url:
      return NS(json=lambda: {"features": [{"center": mapbox_center}] if mapbox_center else []})
    return Page(final, history=[Hop(final)], text='"center=24.933171%2C121.277645"')
  return get, calls


def google_calls(calls):
  return [c for c in calls if "googleapis.com" in c[0]]


def test_the_name_in_a_place_link_is_looked_up_with_google_and_beats_the_view_centre():
  get, calls = link_world(HOTEL)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get, google_key=KEY) == HOTEL
  (_, params), = google_calls(calls)
  assert params["address"] == "Taoyuan Yuehua Hotel & Golf Club" and params["key"] == KEY
  assert abs(float(params["bounds"].split(",")[0]) - (VIEW[0] - G.BIAS_DEG)) < 1e-6  # biased to the link's own view


def test_google_works_without_a_mapbox_token():
  get, _ = link_world(HOTEL)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get, google_key=KEY) == HOTEL


def test_the_saved_key_is_used_when_none_is_passed(key_dir):
  G.put_google_key(KEY)
  get, calls = link_world(HOTEL)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get) == HOTEL and google_calls(calls)
  G.remove_google_key()
  get, calls = link_world(HOTEL)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get) == VIEW and not google_calls(calls)  # no key: the old way


def test_a_google_result_in_another_city_is_not_trusted():
  get, _ = link_world((25.0293, 121.5206 + 0.4))  # 40 km away
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get, google_key=KEY) == VIEW


def test_when_google_has_nothing_mapbox_is_the_fallback_with_its_own_closer_limit():
  get, calls = link_world(("x", "x", "ZERO_RESULTS"), mapbox_center=[121.2781, 24.9335])  # lon, lat: 60 m from the view
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get, google_key=KEY) == (24.9335, 121.2781)
  assert google_calls(calls) and any("api.mapbox.com" in c[0] for c in calls)
  get, _ = link_world(("x", "x", "REQUEST_DENIED"), mapbox_center=[121.5206, 25.0293])  # 26 km: Mapbox's 3 km limit applies
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get, google_key=KEY) == VIEW
  get, _ = link_world(("x", "x", "REQUEST_DENIED"))
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get, google_key=KEY) == VIEW  # nothing finds it: the view


def test_exact_coordinates_never_cost_a_lookup():
  exact = PLACE + "!8m2!3d24.93!4d121.28"
  get, calls = link_world(HOTEL, final=exact)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=get, google_key=KEY) == (24.93, 121.28)
  assert not google_calls(calls) and not any("api.mapbox.com" in c[0] for c in calls)


def test_a_directions_link_with_an_address_goes_to_google_too():
  directions = "".join(["https://maps.google.com/maps?daddr=2+%E4%B9%8B+8,+No.+95,+Zhongzheng+Rd,+Bade+District,+Taoyuan+City,+334",
                        "&saddr=24.8104505,120.9700469&dirflg=d&ftid=0x1:0x2"])
  get, calls = link_world((24.9294, 121.2830), final=directions)
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="", get=get, google_key=KEY) == (24.9294, 121.2830)
  assert "Zhongzheng" in google_calls(calls)[0][1]["address"]


def test_place_name_reads_the_text_of_place_and_search_links():
  assert ls.place_name([PLACE]) == "Taoyuan Yuehua Hotel & Golf Club"
  assert ls.place_name(["https://www.google.com/maps/place/%E6%A1%83%E5%9C%92%E6%9C%88%E8%8F%AF/@24.9,121.2,17z"]) == "桃園月華"
  assert ls.place_name(["https://maps.google.com/?q=Taipei+101&ftid=0x1"]) == "Taipei 101"
  assert ls.place_name(["https://www.google.com/maps/search/?api=1&query=Longtan+Lake"]) == "Longtan Lake"
  assert ls.place_name([PLACE, "https://maps.google.com/?q=Yuehua"]) == "Taoyuan Yuehua Hotel & Golf Club"  # the longest text
  for none in (["https://www.google.com/maps/place/24.93,121.28/@24.93,121.28,17z"], ["https://www.google.com/maps/place/@24.9,121.2,17z"],
               ["https://maps.google.com/?q=24.93,121.28"], ["https://maps.google.com/?q=https://example.com/x"], ["https://example.com/"], []):
    assert ls.place_name(none) is None


# ---------------------------------------------------------------------------------- the settings page

def signed_in(monkeypatch, key_dir):
  server, port = _server(monkeypatch, key_dir)
  _, _, cookie = _post(port, "/api/status", {"pin": "123456"})
  return server, port, cookie


def test_the_page_has_the_google_key_field():
  assert 'id="gkey"' in ls.PAGE and "send('google_key')" in ls.PAGE and "send('google_key_remove')" in ls.PAGE
  assert "AIza" in ls.PAGE and "Geocoding API" in ls.PAGE


def test_the_key_needs_the_pin_and_is_checked_before_it_is_saved(monkeypatch, key_dir):
  server, port, cookie = signed_in(monkeypatch, key_dir)
  verdict = {"value": (False, "Google refuses the key (REQUEST_DENIED): turn on the Geocoding API")}
  monkeypatch.setattr(ls, "check_google_key", lambda key, **k: verdict["value"])
  try:
    assert _post(port, "/api/google_key", {"key": KEY})[0] == 403  # no PIN, no login
    status, j, _ = _post(port, "/api/google_key", {"key": "not a key"}, cookie)
    assert status == 400 and "AIza" in j["error"] and not (key_dir / "GoogleMapsKey").exists()
    status, j, _ = _post(port, "/api/google_key", {"key": KEY}, cookie)  # Google refuses it: not saved
    assert status == 400 and "Not saved" in j["error"] and not (key_dir / "GoogleMapsKey").exists() and KEY not in json.dumps(j)
    verdict["value"] = (None, "Google not reachable from the device")  # can't tell (no internet): saved, like the Mapbox token
    assert _post(port, "/api/google_key", {"key": KEY}, cookie)[0] == 200 and G.get_google_key() == KEY
    G.remove_google_key()
    verdict["value"] = (True, "Google accepts the key")
    status, j, _ = _post(port, "/api/google_key", {"key": KEY}, cookie)
    assert status == 200 and "wxyz" in j["message"] and "accepts" in j["message"]
    assert (key_dir / "GoogleMapsKey").read_text() == KEY and oct((key_dir / "GoogleMapsKey").stat().st_mode & 0o777) == "0o600"
  finally:
    server.shutdown()


def test_no_answer_of_the_page_ever_holds_the_key_in_full(monkeypatch, key_dir):
  server, port, cookie = signed_in(monkeypatch, key_dir)
  monkeypatch.setattr(ls, "check_google_key", lambda key, **k: (True, "Google accepts the key"))
  try:
    answers = [_post(port, "/api/google_key", {"key": KEY}, cookie)[1]]
    answers.append(_post(port, "/api/google_key", {"key": ""}, cookie)[1])  # test the saved one
    answers.append(_post(port, "/api/status", {}, cookie)[1])
    answers.append(_post(port, "/api/places", {}, cookie)[1])
    assert all(KEY not in json.dumps(a, ensure_ascii=False) and KEY[:-4] not in json.dumps(a, ensure_ascii=False) for a in answers)
    assert "wxyz" in answers[2]["status"] and "Google key saved" in answers[2]["status"]  # the status line shows the last four
    assert KEY not in ls.PAGE and KEY not in _get(port, "/", cookie)[1]  # nor the page itself
  finally:
    server.shutdown()


def test_an_empty_field_tests_the_saved_key_and_never_removes_it(monkeypatch, key_dir):
  server, port, cookie = signed_in(monkeypatch, key_dir)
  monkeypatch.setattr(ls, "check_google_key", lambda key, **k: (True, "Google accepts the key"))
  try:
    assert _post(port, "/api/google_key", {"key": ""}, cookie)[0] == 400  # nothing saved to test
    G.put_google_key(KEY)
    status, j, _ = _post(port, "/api/google_key", {"key": ""}, cookie)
    assert status == 200 and "wxyz" in j["message"] and "accepts" in j["message"] and G.get_google_key() == KEY
    assert _post(port, "/api/google_key_remove", {}, cookie)[0] == 200 and G.get_google_key() is None
  finally:
    server.shutdown()


def test_a_save_that_does_not_stay_is_reported_and_the_key_is_not_in_the_message(monkeypatch, key_dir):
  server, port, cookie = signed_in(monkeypatch, key_dir)
  monkeypatch.setattr(ls, "check_google_key", lambda key, **k: (True, "ok"))

  def broken(key):
    raise OSError("No space left on device")
  monkeypatch.setattr(ls, "put_google_key", broken)
  try:
    status, j, _ = _post(port, "/api/google_key", {"key": KEY}, cookie)
    assert status == 500 and "No space left" in j["error"] and KEY not in json.dumps(j)
  finally:
    server.shutdown()


def test_the_destination_route_uses_the_lookup_end_to_end(monkeypatch, key_dir):
  """Pasting the short link on the page: resolved through the redirect, the name looked up with the saved key, the destination set."""
  server, port, cookie = signed_in(monkeypatch, key_dir)
  G.put_google_key(KEY)
  get, calls = link_world(HOTEL)
  monkeypatch.setattr(ls, "resolve_short_link", _bind(get))
  try:
    status, j, _ = _post(port, "/api/destination", {"text": "Yuehua\nhttps://maps.app.goo.gl/x"}, cookie)
    assert status == 200
    destination = ls.Handler.params.store[ls.DESTINATION_PARAM]
    assert (destination["latitude"], destination["longitude"]) == HOTEL and google_calls(calls)
    assert KEY not in json.dumps(j) and urllib.parse.quote(KEY) not in json.dumps(j)
  finally:
    server.shutdown()


def _bind(get):
  real = ls.resolve_short_link

  def resolver(url, **kw):
    return real(url, get=get, **kw)
  return resolver

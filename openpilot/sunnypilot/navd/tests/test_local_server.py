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

"""snjvirtual/sp: Mapbox static map URL building (no network)."""
from openpilot.sunnypilot.navd import mapbox_map as mm


def test_polyline_matches_google_example():
  assert mm.encode_polyline([(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"


def test_thin_keeps_ends_and_limit():
  pts = [(float(i), 0.0) for i in range(1000)]
  out = mm.thin(pts, 50)
  assert len(out) == 50 and out[0] == pts[0] and out[-1] == pts[-1]


def test_url_parked_fits_route_moving_centres_on_car():
  route = [(25.0, 121.5), (25.03, 121.56)]
  parked = mm.static_map_url("pk.a.b", route, (25.0, 121.5), 90, (25.03, 121.56), moving=False)
  assert "/auto/384x512?access_token=pk.a.b&padding=40" in parked and "path-6+1677ff" in parked and "pin-s+ff3b30" in parked
  moving = mm.static_map_url("pk.a.b", route, (25.0, 121.5), 90, (25.03, 121.56), moving=True)
  assert "/121.500000,25.000000,15,90,0/384x512" in moving


def test_nothing_to_show():
  assert mm.static_map_url("pk.a.b", [], None, 0, None, moving=False) is None

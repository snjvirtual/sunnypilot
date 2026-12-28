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


def test_the_map_picture_is_sent_again_between_fetches_so_the_panel_does_not_go_black():
  """A map is fetched every 6 s while driving but the panel calls a stream silent for 3 s dead: the publisher repeats the last
  picture every second, and only a missing/stopped process goes black."""
  import io
  import queue

  from PIL import Image

  from openpilot.sunnypilot.navd import map_stream

  pub = map_stream.MapStreamPublisher.__new__(map_stream.MapStreamPublisher)
  pub.frames = queue.Queue(maxsize=2)
  buf = io.BytesIO()
  Image.new("RGB", (40, 50), (10, 200, 30)).save(buf, "PNG")
  assert map_stream.KEEPALIVE_S < 3.0
  assert pub.next_rgb(None, timeout=0.01) == (None, False)  # nothing yet: nothing to send
  pub.submit(buf.getvalue())
  rgb, stop = pub.next_rgb(None, timeout=0.5)
  assert not stop and len(rgb) == map_stream.MAP_WIDTH * map_stream.MAP_HEIGHT * 3
  again, stop = pub.next_rgb(rgb, timeout=0.01)  # no new fetch: the same picture again
  assert again is rgb and not stop
  pub.submit(b"not an image")  # a bad download keeps the last good picture
  assert pub.next_rgb(rgb, timeout=0.5) == (rgb, False)
  pub.frames.put(None)
  assert pub.next_rgb(rgb, timeout=0.5) == (None, True)


def test_map_style_can_be_chosen_by_file_and_a_bad_value_falls_back(tmp_path):
  from openpilot.sunnypilot.navd import mapbox_map as mm
  f = tmp_path / "MapboxStyle"
  assert mm.map_style(str(f)) == mm.STYLE  # no file
  f.write_text("myuser/cl1abc2def0001xyz\n")
  assert mm.map_style(str(f)) == "myuser/cl1abc2def0001xyz"
  for bad in ("../../x/y", "a/b/c", "evil?x=1/s", "", "a b/c"):
    f.write_text(bad)
    assert mm.map_style(str(f)) == mm.STYLE

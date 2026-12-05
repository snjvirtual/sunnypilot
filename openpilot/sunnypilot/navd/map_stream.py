"""
The map image stream the navigation panel shows: RGB frames on VisionIPC ("phone_navi", VISION_STREAM_MAP, 384x512).

Mr-One's phone_navi agent published this stream from a phone app; this build doesn't carry phone_navi (the user's choice), so
the publisher lives here and mapbox_map feeds it Mapbox Static Images. Kept compatible with Mr-One's stream name and size.
"""
import io
import logging
import queue
import threading
import time

import numpy as np
from PIL import Image, ImageOps
from msgq.visionipc import VisionIpcServer

from openpilot.cereal.visionipc import VisionStreamType

LOGGER = logging.getLogger("map_stream")
MAP_STREAM_NAME = "phone_navi"
MAP_WIDTH = 384
MAP_HEIGHT = 512
MAP_JPEG_MAX_BYTES = 4 * 1024 * 1024
KEEPALIVE_S = 1.0  # the newest picture is sent again this often (see MapStreamPublisher.next_rgb)


def to_rgb(image_bytes: bytes) -> bytes:
  """An encoded image (JPEG/PNG) as MAP_WIDTH x MAP_HEIGHT RGB bytes, cropped to fill."""
  with Image.open(io.BytesIO(image_bytes)) as source:
    image = ImageOps.fit(source.convert("RGB"), (MAP_WIDTH, MAP_HEIGHT), method=Image.Resampling.BILINEAR)
  return np.asarray(image, dtype=np.uint8).reshape(-1).tobytes()


class MapStreamPublisher:
  """Decodes map images off the caller's thread and sends the newest on VisionIPC (older ones are dropped)."""

  def __init__(self):
    self.server = VisionIpcServer(MAP_STREAM_NAME)
    self.server.create_buffers_with_sizes(VisionStreamType.VISION_STREAM_MAP, 4, MAP_WIDTH, MAP_HEIGHT,
                                          MAP_WIDTH * MAP_HEIGHT * 3, MAP_WIDTH * 3, 0)
    self.server.start_listener()
    self.frames: queue.Queue[bytes | None] = queue.Queue(maxsize=2)
    self.frame_id = 0
    threading.Thread(target=self._run, name="map-stream", daemon=True).start()

  def submit(self, image_bytes: bytes) -> None:
    if not image_bytes or len(image_bytes) > MAP_JPEG_MAX_BYTES:
      return
    while True:
      try:
        self.frames.put_nowait(image_bytes)
        return
      except queue.Full:
        try:
          self.frames.get_nowait()
        except queue.Empty:
          pass

  def next_rgb(self, last: bytes | None, timeout: float = KEEPALIVE_S) -> tuple[bytes | None, bool]:
    """(rgb to send, stop). A new map image is decoded when one arrived; when none did within `timeout` the last picture is
    sent again. The panel treats a stream that is silent for 3 s as dead and shows black, but a map is fetched every 6 s while
    driving (every 60 s parked): re-sending keeps the picture on screen between fetches, and only a stopped process goes black."""
    try:
      image_bytes = self.frames.get(timeout=timeout)
    except queue.Empty:
      return last, False
    if image_bytes is None:
      return None, True
    try:
      return to_rgb(image_bytes), False
    except Exception:
      LOGGER.exception("map frame decode failed")
      return last, False

  def _run(self) -> None:
    rgb = None
    while True:
      rgb, stop = self.next_rgb(rgb)
      if stop:
        return
      if rgb is None:
        continue
      try:
        now = time.monotonic_ns()
        self.server.send(VisionStreamType.VISION_STREAM_MAP, rgb, self.frame_id, now, now)
        self.frame_id += 1
      except Exception:
        LOGGER.exception("map frame send failed")

"""snjvirtual/sunnypilot: the colour check that keeps blue, green and yellow signs from being read as speed limits."""
import numpy as np

from openpilot.sunnypilot.speed_limits import vision


def disc(face, ring, digits=None, size=60, dim=1.0):
  """A round sign: face colour inside, ring colour around it, optional digit colour in a central bar."""
  yy, xx = np.mgrid[:size, :size]
  r = np.hypot(yy - size / 2, xx - size / 2)
  img = np.full((size, size, 3), (40, 45, 40), dtype=np.float32)  # dark background
  img[r < size * 0.48] = ring
  img[r < size * 0.36] = face
  if digits is not None:
    img[(abs(yy - size / 2) < size * 0.12) & (abs(xx - size / 2) < size * 0.22)] = digits
  return np.clip(img * dim, 0, 255).astype(np.uint8).transpose(2, 0, 1)


def test_red_ring_speed_limit_is_not_rejected():
  assert vision.sign_colour(disc((235, 235, 230), (200, 30, 35), (20, 20, 20))) not in vision.NOT_SPEED_COLOURS
  assert vision.sign_colour(disc((150, 150, 145), (110, 40, 45), (30, 30, 30), dim=0.6)) not in vision.NOT_SPEED_COLOURS


def test_led_sign_amber_digits_red_ring_is_not_rejected():
  assert vision.sign_colour(disc((25, 20, 15), (230, 30, 30), (240, 150, 20))) not in vision.NOT_SPEED_COLOURS


def test_blue_minimum_speed_sign_is_blue():
  assert vision.sign_colour(disc((30, 70, 170), (220, 220, 225), (235, 235, 235))) == "blue"
  assert vision.sign_colour(disc((25, 60, 140), (150, 150, 150), (180, 180, 180), dim=0.6)) == "blue"


def test_green_and_yellow_signs():
  assert vision.sign_colour(disc((20, 120, 60), (20, 120, 60), (230, 230, 230))) == "green"
  assert vision.sign_colour(disc((230, 200, 30), (20, 20, 20), (20, 20, 20))) == "yellow"


def test_stacked_neighbour_at_the_edge_does_not_decide():
  img = disc((235, 235, 230), (200, 30, 35), (20, 20, 20))
  img[:, :10, :] = np.array((30, 70, 170), dtype=np.uint8)[:, None, None]  # a blue sign showing at the top
  assert vision.sign_colour(img) not in vision.NOT_SPEED_COLOURS


class _Input:
  scale = 1.0

  def __call__(self, y, uv):
    return None


def test_read_signs_turns_a_blue_speed_reading_into_other_sign(monkeypatch):
  classes = ["maximum_speed:60", vision.OTHER_SIGN_CLASS]
  monkeypatch.setattr(vision, "signnet_boxes", lambda out, scale: [{"box": [10, 10, 70, 70], "score": 0.9}])
  monkeypatch.setattr(vision, "classifier_crop", lambda y, uv, box, full=None: disc((30, 70, 170), (220, 220, 225)))
  signs = vision.read_signs(None, None, _Input(), lambda x: None, lambda x: np.array([9.0, 0.0]), classes)
  assert signs[0]["class"] == vision.OTHER_SIGN_CLASS and signs[0]["speed"] is None
  assert signs[0]["colour_rejected"] == "maximum_speed:60"
  monkeypatch.setattr(vision, "classifier_crop", lambda y, uv, box, full=None: disc((235, 235, 230), (200, 30, 35)))
  signs = vision.read_signs(None, None, _Input(), lambda x: None, lambda x: np.array([9.0, 0.0]), classes)
  assert signs[0]["class"] == "maximum_speed:60" and signs[0]["speed"] == 60

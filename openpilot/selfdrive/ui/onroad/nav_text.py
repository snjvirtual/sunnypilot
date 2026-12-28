"""snjvirtual/sunnypilot: text for the navigation panel that the UI's Latin font can't draw.

Mapbox names Taiwanese roads, exits and places in Traditional Chinese when it has no English name. The UI's main font (Inter) has no
CJK glyphs, so such text came out as "?????". Text with CJK characters is drawn here with Noto Sans CJK TC instead, from a small font
made for exactly the characters of that text (loaded once per distinct text, the newest few kept). English stays on the normal path.
"""
from collections import OrderedDict

CJK_START = 0x2E80  # everything from here up: CJK radicals, kana, hangul, ideographs, full-width forms
MAX_FONTS = 12
FONT_SIZE_PX = 48
MIN_DRAW_PX = 12


def has_cjk(text: str) -> bool:
  return any(ord(c) >= CJK_START for c in text)


def ascii_only(text: str) -> str:
  """What can still be shown when the CJK font can't be loaded: no question marks, a bullet where characters were dropped."""
  out, dropped = [], False
  for c in text:
    if ord(c) < 0x2E80:
      out.append(c)
      dropped = False
    elif not dropped:
      out.append("•")
      dropped = True
  return "".join(out).strip()


def fit_size(width_at_size: float, size: float, max_width: float) -> float:
  """The font size that makes a line `width_at_size` wide at `size` fit `max_width` (never below MIN_DRAW_PX)."""
  if width_at_size <= max_width or width_at_size <= 0:
    return size
  return max(MIN_DRAW_PX, size * max_width / width_at_size)


class CjkText:
  def __init__(self, rl=None, font_path=None):
    self._rl = rl
    self._font_path = font_path
    self._fonts: OrderedDict = OrderedDict()
    self._failed = False

  @property
  def rl(self):
    if self._rl is None:
      import raylib_nb as rl
      self._rl = rl
    return self._rl

  def _path(self) -> str:
    if self._font_path is None:
      from importlib.resources import as_file

      from openpilot.system.ui.lib.application import FONT_DIR, NOTO_FONTS
      with as_file(FONT_DIR) as fspath:
        self._font_path = (fspath / NOTO_FONTS["zh-CHT"]).as_posix()
    return self._font_path

  def font_for(self, text: str):
    """The Noto font with the glyphs of `text`, or None when it can't be loaded (then ascii_only is used)."""
    if self._failed:
      return None
    if text in self._fonts:
      self._fonts.move_to_end(text)
      return self._fonts[text]
    try:
      chars = set(map(chr, range(32, 127))) | set(text)
      codepoints = sorted(map(ord, chars))
      font = self.rl.load_font_ex(self._path(), FONT_SIZE_PX, codepoints, len(codepoints))
      self.rl.set_texture_filter(font.texture, self.rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
    except Exception:
      self._failed = True  # the font file or the loader isn't usable: don't retry at every frame
      return None
    self._fonts[text] = font
    while len(self._fonts) > MAX_FONTS:
      _, old = self._fonts.popitem(last=False)
      try:
        self.rl.unload_font(old)
      except Exception:
        pass
    return font

  def draw(self, text: str, x: float, y: float, max_width: float, size: float, color) -> bool:
    font = self.font_for(text)
    if font is None:
      return False
    width = self.rl.measure_text_ex(font, text, size, 0).x
    self.rl.draw_text_ex(font, text, self.rl.Vector2(x, y), fit_size(width, size, max_width), 0, color)
    return True

  def close(self) -> None:
    for font in self._fonts.values():
      try:
        self.rl.unload_font(font)
      except Exception:
        pass
    self._fonts.clear()

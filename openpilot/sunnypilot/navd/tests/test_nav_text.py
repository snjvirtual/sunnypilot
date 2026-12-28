"""Chinese place names in the navigation panel: detected, drawn with a CJK font made for that text, never as ?????."""
from types import SimpleNamespace as NS

from openpilot.selfdrive.ui.onroad import nav_text as nt


class FakeRl:
  TextureFilter = NS(TEXTURE_FILTER_BILINEAR=1)

  def __init__(self, fail=False):
    self.loads, self.unloads, self.draws, self.fail = [], [], [], fail

  def load_font_ex(self, path, size, codepoints, count):
    if self.fail:
      raise OSError("no font")
    self.loads.append((path, size, list(codepoints)))
    return NS(texture=object(), id=len(self.loads))

  def set_texture_filter(self, tex, mode):
    pass

  def unload_font(self, font):
    self.unloads.append(font.id)

  def measure_text_ex(self, font, text, size, spacing):
    return NS(x=len(text) * size * 0.9)

  def Vector2(self, x, y):
    return (x, y)

  def draw_text_ex(self, font, text, pos, size, spacing, color):
    self.draws.append((text, size))


def test_detection_covers_chinese_japanese_korean_and_leaves_english_alone():
  assert nt.has_cjk("Exit 35 大山交流道") and nt.has_cjk("ありがとう") and nt.has_cjk("서울")
  assert not nt.has_cjk("Exit 35 Dashan Interchange – Route 3 (Hwy)") and not nt.has_cjk("")


def test_without_the_font_no_question_marks_only_a_bullet_for_dropped_characters():
  assert nt.ascii_only("Exit 35 大山交流道") == "Exit 35 •"
  assert nt.ascii_only("國道3號") == "• 3 •".replace(" ", "") or nt.ascii_only("國道3號") == "•3•"
  assert "?" not in nt.ascii_only("台中市 Taichung")


def test_long_lines_shrink_to_fit_but_not_below_the_minimum():
  assert nt.fit_size(100, 22, 200) == 22
  assert nt.fit_size(400, 22, 200) == 11 or nt.fit_size(400, 22, 200) == nt.MIN_DRAW_PX
  assert nt.fit_size(300, 20, 200) == 20 * 200 / 300


def test_one_font_per_distinct_text_loaded_once_with_that_texts_glyphs():
  rl = FakeRl()
  t = nt.CjkText(rl=rl, font_path="/fonts/NotoSansCJKtc-Regular.otf")
  assert t.draw("大山交流道", 0, 0, 500, 20, "white") and t.draw("大山交流道", 0, 30, 500, 20, "white")
  assert len(rl.loads) == 1  # same text: not loaded again
  path, size, cps = rl.loads[0]
  assert path.endswith("NotoSansCJKtc-Regular.otf") and size == nt.FONT_SIZE_PX
  assert ord("大") in cps and ord("A") in cps  # the text's glyphs plus ASCII (numbers, Latin)
  assert len(rl.draws) == 2


def test_oldest_fonts_are_unloaded_when_too_many():
  rl = FakeRl()
  t = nt.CjkText(rl=rl, font_path="/f.otf")
  for i in range(nt.MAX_FONTS + 3):
    t.draw(f"路{chr(0x4e00 + i)}", 0, 0, 500, 20, "white")
  assert len(rl.unloads) == 3 and len(t._fonts) == nt.MAX_FONTS
  t.close()
  assert len(rl.unloads) == 3 + nt.MAX_FONTS


def test_a_font_that_cannot_load_is_not_retried_every_frame():
  rl = FakeRl(fail=True)
  t = nt.CjkText(rl=rl, font_path="/missing.otf")
  assert t.draw("大山", 0, 0, 100, 20, "white") is False and t.draw("大山", 0, 0, 100, 20, "white") is False
  assert rl.draws == [] and t._failed


def test_wide_text_is_scaled_to_the_panel():
  rl = FakeRl()
  t = nt.CjkText(rl=rl, font_path="/f.otf")
  t.draw("非常長的路名非常長的路名", 0, 0, 100, 20, "white")  # 12 chars * 20 * 0.9 = 216 wide at 20 px
  assert rl.draws[0][1] < 20

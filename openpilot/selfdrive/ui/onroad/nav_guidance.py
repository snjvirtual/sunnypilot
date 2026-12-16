"""
snjvirtual C3XL: the New UI's guidance panel on the driving screen (Settings > Display > New UI). Guidance only, no map picture (so
nothing is fetched for it): the maneuver arrow and its distance, the exit or street, the lanes, and the arrival time, the minutes and
the distance left. Without internet it guides on with the kept route (a badge says so); off that route without internet it hides;
without a GPS fix (outside a tunnel the route knows) it says the guidance is paused. The logic is in sunnypilot/navd/nav_screen.py.
"""
import time

import raylib_nb as rl

from openpilot.selfdrive.ui.onroad.nav_text import CjkText, ascii_only, has_cjk
from openpilot.selfdrive.ui.onroad.navigation import format_distance
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.navd.nav_screen import (GUIDE, HIDDEN, LANE_MODIFIERS, PAUSED, arrival_clock, arrow_shape, guidance_badge,
                                                  guidance_mode, minutes_left)
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, TextAlignmentVertical, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_label

PANEL_BG = rl.Color(7, 13, 18, 240)
LANE_ROW_BG = rl.Color(17, 26, 33, 255)
LANE_BG = rl.Color(28, 38, 45, 255)
LANE_ON_BG = rl.Color(32, 64, 46, 255)
LANE_OFF = rl.Color(110, 122, 130, 255)
ACCENT = rl.Color(155, 230, 185, 255)
MUTED = rl.Color(162, 175, 185, 255)
SOFT = rl.Color(201, 209, 214, 255)
RULE = rl.Color(31, 42, 49, 255)
BADGE_BG = rl.Color(58, 44, 18, 255)
BADGE_FG = rl.Color(255, 211, 138, 255)

PAD = 24.0
GAP = 18.0
DIST_SIZE = 80
PRIMARY_SIZE = 40
SECONDARY_SIZE = 32
BADGE_SIZE = 30
LANE_H = 92.0
ETA_VALUE = 44
ETA_LABEL = 30
MAX_LANES = 8
STATUS_READ_S = 1.0


class GuidancePanel(Widget):
  def __init__(self):
    super().__init__()
    self._cjk = CjkText()
    self._nav_state = ""
    self._nav_text = ""
    self._status_read_at = -1e9
    self._last_primary = ""  # "Next: ..." while paused

  # ------------------------------------------------------------------ state

  @property
  def routing(self) -> bool:
    return ui_state.sm.valid['navInstruction'] and ui_state.sm.alive['navInstruction']

  def _read_status(self) -> None:
    now = time.monotonic()
    if now - self._status_read_at < STATUS_READ_S:
      return
    self._status_read_at = now
    try:
      from openpilot.sunnypilot.navd.status import read_status
      self._nav_state, self._nav_text = read_status()
    except Exception:
      self._nav_state, self._nav_text = "", ""

  def mode(self) -> str:
    self._read_status()
    return guidance_mode(self.routing, self._nav_state)

  def visible_now(self) -> bool:
    return self.mode() != HIDDEN

  # ------------------------------------------------------------------ drawing helpers

  def _text(self, text: str, x: float, y: float, width: float, size: int, color, weight=FontWeight.MEDIUM) -> None:
    if not text:
      return
    if has_cjk(text):
      if self._cjk.draw(text, x, y, width, size, color):
        return
      text = ascii_only(text)
    gui_label(rl.Rectangle(x, y, width, size + 8), text, size, color, weight, alignment_vertical=TextAlignmentVertical.TOP)

  def _lines(self, text: str, size: int, width: float, weight=FontWeight.MEDIUM, max_lines: int = 3) -> list[str]:
    if not text:
      return []
    if has_cjk(text):
      return [text]
    return wrap_text(gui_app.font(weight), text, size, width)[:max_lines]

  @staticmethod
  def _glyph(cx: float, cy: float, k: float, modifier: str, color) -> None:
    points = [rl.Vector2(cx + k * px, cy + k * py) for px, py in arrow_shape(modifier)]
    for a, b in zip(points[:-1], points[1:], strict=True):
      rl.draw_line_ex(a, b, 4.8 * k, color)
    for point in points:
      rl.draw_circle_v(point, 2.4 * k, color)

  @staticmethod
  def _lanes(instruction) -> list[tuple[str, bool]]:
    try:
      lanes = []
      for lane in instruction.lanes:
        direction = str(lane.activeDirection) if lane.active and str(lane.activeDirection) != 'none' else \
          (str(lane.directions[0]) if len(lane.directions) else 'none')
        lanes.append((direction, bool(lane.active)))
      return lanes[:MAX_LANES]
    except (AttributeError, KeyError, IndexError):
      return []

  # ------------------------------------------------------------------ layout: each part draws itself at y and returns the next y

  def _draw_guide(self, x: float, y: float, w: float, draw: bool) -> float:
    instruction = ui_state.sm['navInstruction']
    primary, secondary = instruction.maneuverPrimaryText or '', instruction.maneuverSecondaryText or ''
    self._last_primary = primary or self._last_primary
    # the arrow and the distance
    if draw:
      self._glyph(x + 44, y + 44, 2.7, instruction.maneuverModifier, ACCENT)
      self._text(format_distance(max(0, instruction.maneuverDistance)), x + 108, y + 2, w - 108, DIST_SIZE, rl.WHITE, FontWeight.BOLD)
    y += 92 + GAP
    for line in self._lines(primary, PRIMARY_SIZE, w, FontWeight.BOLD, 2):
      if draw:
        self._text(line, x, y, w, PRIMARY_SIZE, rl.WHITE, FontWeight.BOLD)
      y += PRIMARY_SIZE + 10
    for line in self._lines(secondary, SECONDARY_SIZE, w, max_lines=2):
      if draw:
        self._text(line, x, y, w, SECONDARY_SIZE, MUTED)
      y += SECONDARY_SIZE + 8
    badge = guidance_badge(self._nav_state)
    if badge:
      y += 4
      if draw:
        bw = min(w, 24 + measure_text_cached(gui_app.font(FontWeight.BOLD), badge, BADGE_SIZE).x)
        rl.draw_rectangle_rounded(rl.Rectangle(x, y, bw, BADGE_SIZE + 16), 0.3, 8, BADGE_BG)
        self._text(badge, x + 12, y + 7, bw - 24, BADGE_SIZE, BADGE_FG, FontWeight.BOLD)
      y += BADGE_SIZE + 16 + GAP
    lanes = self._lanes(instruction)
    if len(lanes) >= 2 and any(active for _, active in lanes):
      y += 4
      if draw:
        rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, LANE_H + 16), 0.18, 8, LANE_ROW_BG)
        lane_w = (w - 16 - 6 * (len(lanes) - 1)) / len(lanes)
        for i, (direction, active) in enumerate(lanes):
          lx = x + 8 + i * (lane_w + 6)
          rl.draw_rectangle_rounded(rl.Rectangle(lx, y + 8, lane_w, LANE_H), 0.16, 8, LANE_ON_BG if active else LANE_BG)
          k = min(2.0, lane_w / 26)
          self._glyph(lx + lane_w / 2, y + 8 + LANE_H / 2, k, LANE_MODIFIERS.get(direction, "straight"), rl.WHITE if active else LANE_OFF)
      y += LANE_H + 16 + GAP
    # arrival time, minutes left, distance left
    if draw:
      rl.draw_line_ex(rl.Vector2(x, y), rl.Vector2(x + w, y), 2, RULE)
      seconds, remaining = max(0.0, instruction.timeRemaining), max(0.0, instruction.distanceRemaining)
      cells = ((arrival_clock(seconds), "arrival"), (minutes_left(seconds), "left"), (format_distance(remaining), "to go"))
      cw = w / 3
      bold = gui_app.font(FontWeight.BOLD)
      size = ETA_VALUE  # one size for the three, small enough for the widest
      while size > 30 and max(measure_text_cached(bold, value, size).x for value, _ in cells) > cw - 8:
        size -= 2
      for i, (value, label) in enumerate(cells):
        cx = x + i * cw
        gui_label(rl.Rectangle(cx, y + 14 + (ETA_VALUE - size), cw, size + 6), value, size, rl.WHITE, FontWeight.BOLD,
                  alignment=TextAlignment.CENTER, alignment_vertical=TextAlignmentVertical.TOP)
        gui_label(rl.Rectangle(cx, y + 18 + ETA_VALUE, cw, ETA_LABEL + 6), label, ETA_LABEL, MUTED, FontWeight.MEDIUM, alignment=TextAlignment.CENTER,
                  alignment_vertical=TextAlignmentVertical.TOP)
    return y + 22 + ETA_VALUE + ETA_LABEL

  def _draw_paused(self, x: float, y: float, w: float, draw: bool) -> float:
    if draw:
      self._text("Guidance paused", x, y, w, 54, rl.WHITE, FontWeight.BOLD)
    y += 54 + GAP
    for line in self._lines("No GPS fix. The route is kept and guidance resumes with the next fix.", 34, w):
      if draw:
        self._text(line, x, y, w, 34, MUTED)
      y += 34 + 8
    if self._last_primary:
      y += GAP
      if draw:
        self._text(f"Next: {self._last_primary}", x, y, w, 38, SOFT, FontWeight.BOLD)
      y += 38 + 8
    return y

  def _draw_status(self, x: float, y: float, w: float, draw: bool) -> float:
    status, _, detail = (self._nav_text or "Waiting for the route").partition(': ')
    if draw:
      self._text("Navigation", x, y, w, 36, ACCENT, FontWeight.BOLD)
    y += 36 + GAP
    for line in self._lines(status, 40, w, FontWeight.BOLD, 2):
      if draw:
        self._text(line, x, y, w, 40, rl.WHITE, FontWeight.BOLD)
      y += 40 + 8
    for line in self._lines(detail, 30, w, max_lines=3):
      if draw:
        self._text(line, x, y, w, 30, MUTED)
      y += 30 + 6
    if not ui_state.nav_destination_set:  # how to set one: the destination page on the phone
      y += GAP
      if draw:
        self._text(f"Set one at {self._page_address()}", x, y, w, 30, MUTED)
      y += 30 + 8
      pin = self._nav_pin()
      if pin:
        if draw:
          self._text(f"PIN {pin}", x, y, w, 36, ACCENT, FontWeight.BOLD)
        y += 36 + 8
    return y

  def _nav_pin(self) -> str:
    now = time.monotonic()
    if now - getattr(self, '_pin_read_at', -1e9) > 5.0:
      self._pin_read_at = now
      try:
        from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR
        with open(EXTRA_PARAMS_DIR / 'NavLocalPin', encoding='utf-8') as f:
          self._pin = f.read().strip()[:6]
      except OSError:
        self._pin = ''
    return self._pin

  def _page_address(self) -> str:
    if not hasattr(self, '_address'):
      import socket
      name = socket.gethostname().strip().lower()
      self._address = f'{name}.local:8099' if name else 'http://<device IP>:8099'
    return self._address

  def _content(self, x: float, y: float, w: float, draw: bool) -> float:
    mode = self.mode()
    if mode == GUIDE:
      return self._draw_guide(x, y, w, draw)
    if mode == PAUSED:
      return self._draw_paused(x, y, w, draw)
    return self._draw_status(x, y, w, draw)

  def panel_height(self, width: float) -> float:
    """The height the panel needs at this width (measured with the same layout code, nothing drawn)."""
    return self._content(0, PAD, width - 2 * PAD, False) + PAD

  def _render(self, rect: rl.Rectangle) -> None:
    if self.mode() == HIDDEN:
      return
    rl.draw_rectangle_rounded(rect, 0.06, 12, PANEL_BG)
    # no scissor here: the onroad view clips with one already, and raylib's scissor doesn't nest (sized by panel_height instead)
    self._content(rect.x + PAD, rect.y + PAD, rect.width - 2 * PAD, True)

  def close(self) -> None:
    self._cjk.close()

"""
snjvirtual C3XL: the New UI's right sidebar (Settings > Display > New UI), on the driving screen while the left sidebar is open.

  * no destination: "Where to?" and the saved places of the phone page (NavLocal.json) as big tiles, a scrollable list; a tap asks
    "Go to <place>?" first
  * a route: the top half is a big Turn Signal Assist tile (green on, grey off; the same switch as Settings > Steering), the bottom
    half cancels the route (after a confirm)
"""
import time
from pathlib import Path

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR
from openpilot.sunnypilot.navd.nav_screen import Place, cancel_route, choose_place, destination_name, load_places
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, TextAlignmentVertical, gui_app
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.label import gui_label

RIGHT_SIDEBAR_SHARE = 0.30  # of the screen width
BG = rl.Color(11, 18, 24, 255)
EDGE = rl.Color(31, 42, 49, 255)
TILE = rl.Color(21, 32, 42, 255)
TILE_PRESSED = rl.Color(32, 64, 46, 255)
MUTED = rl.Color(162, 175, 185, 255)
TSA_ON = rl.Color(47, 143, 91, 255)
TSA_OFF = rl.Color(58, 70, 80, 255)
CANCEL = rl.Color(90, 26, 26, 255)
CANCEL_PRESSED = rl.Color(120, 36, 36, 255)
CANCEL_SUB = rl.Color(240, 200, 200, 255)
ON_SUB = rl.Color(217, 243, 227, 255)

PAD = 24.0
TILE_H = 184.0
TILE_GAP = 20.0
PLACES_READ_S = 5.0
TSA_READ_S = 1.0


def right_sidebar_width(screen_width: float) -> float:
  return round(screen_width * RIGHT_SIDEBAR_SHARE)


class NavSidebar(Widget):
  def __init__(self, places_file: Path | None = None):
    super().__init__()
    self._places_file = places_file or EXTRA_PARAMS_DIR / "NavLocal.json"  # the phone page's saved places (local_server.py)
    self._places: list[Place] = []
    self._places_read_at = -1e9
    self._places_mtime = None
    self._scroll = GuiScrollPanel()
    self._tile_rects: list[rl.Rectangle] = []
    self._tsa_rect = rl.Rectangle()
    self._cancel_rect = rl.Rectangle()
    self._tsa_on = False
    self._tsa_read_at = -1e9
    self._press: rl.Vector2 | None = None

  # ------------------------------------------------------------------ state

  def _refresh(self) -> None:
    now = time.monotonic()
    if now - self._places_read_at > PLACES_READ_S:
      self._places_read_at = now
      try:
        mtime = self._places_file.stat().st_mtime
      except OSError:
        mtime = None
      if mtime != self._places_mtime:  # read again only when the phone page saved a change
        self._places_mtime = mtime
        self._places = load_places(self._places_file) if mtime is not None else []
    if now - self._tsa_read_at > TSA_READ_S:
      self._tsa_read_at = now
      self._tsa_on = c3xl_settings.turn_signal_assist_enabled()

  @staticmethod
  def _route_set() -> bool:
    return ui_state.nav_destination_set

  # ------------------------------------------------------------------ drawing

  def _render(self, rect: rl.Rectangle) -> None:
    self._refresh()
    rl.draw_rectangle_rec(rect, BG)
    rl.draw_line_ex(rl.Vector2(rect.x, rect.y), rl.Vector2(rect.x, rect.y + rect.height), 2, EDGE)
    if self._route_set():
      self._draw_route(rect)
    else:
      self._draw_places(rect)

  def _label(self, rect: rl.Rectangle, text: str, size: int, color, weight=FontWeight.MEDIUM, align=TextAlignment.LEFT) -> None:
    gui_label(rect, text, size, color, weight, alignment=align, alignment_vertical=TextAlignmentVertical.TOP)

  def _draw_places(self, rect: rl.Rectangle) -> None:
    x, w = rect.x + PAD, rect.width - 2 * PAD
    self._label(rl.Rectangle(x, rect.y + 32, w, 62), "Where to?", 54, rl.WHITE, FontWeight.BOLD)
    self._label(rl.Rectangle(x, rect.y + 102, w, 40), "Tap a saved place to start the route", 32, MUTED)
    footer_h = 120.0
    list_rect = rl.Rectangle(rect.x, rect.y + 160, rect.width, rect.height - 160 - footer_h)
    self._tile_rects = []
    if not self._places:
      self._label(rl.Rectangle(x, list_rect.y + 20, w, 120), "No saved places yet", 40, rl.WHITE, FontWeight.BOLD)
    else:
      content_h = len(self._places) * (TILE_H + TILE_GAP)
      offset = self._scroll.update(list_rect, rl.Rectangle(list_rect.x, list_rect.y, list_rect.width, content_h))
      rl.begin_scissor_mode(int(list_rect.x), int(list_rect.y), int(list_rect.width), int(list_rect.height))
      for i, place in enumerate(self._places):
        tile = rl.Rectangle(x, list_rect.y + offset + i * (TILE_H + TILE_GAP), w, TILE_H)
        self._tile_rects.append(tile)
        if tile.y + tile.height < list_rect.y or tile.y > list_rect.y + list_rect.height:
          continue
        pressed = self._press is not None and rl.check_collision_point_rec(self._press, tile) and self._scroll.is_touch_valid()
        rl.draw_rectangle_rounded(tile, 0.15, 10, TILE_PRESSED if pressed else TILE)
        self._label(rl.Rectangle(tile.x + 32, tile.y + 40, tile.width - 64, 56), place.name, 48, rl.WHITE, FontWeight.BOLD)
        self._label(rl.Rectangle(tile.x + 32, tile.y + 106, tile.width - 64, 40), self._place_detail(place), 32, MUTED)
      rl.end_scissor_mode()
    rl.draw_line_ex(rl.Vector2(rect.x, rect.y + rect.height - footer_h), rl.Vector2(rect.x + rect.width, rect.y + rect.height - footer_h), 2, EDGE)
    for i, line in enumerate(wrap_text(gui_app.font(FontWeight.MEDIUM), "Add or edit places on the destination page (phone, same network)",
                                       28, w)[:2]):
      self._label(rl.Rectangle(x, rect.y + rect.height - footer_h + 18 + i * 36, w, 34), line, 28, MUTED)

  @staticmethod
  def _place_detail(place: Place) -> str:
    stops = len(place.destination.get("waypoints") or [])
    return f"via {stops} stop{'s' if stops > 1 else ''}" if stops else "Tap to navigate"

  def _draw_route(self, rect: rl.Rectangle) -> None:
    x, w = rect.x + PAD, rect.width - 2 * PAD
    half = (rect.height - 3 * PAD) / 2
    self._tile_rects = []
    self._tsa_rect = rl.Rectangle(x, rect.y + PAD, w, half)
    self._cancel_rect = rl.Rectangle(x, rect.y + 2 * PAD + half, w, half)
    pressed = self._press is not None
    # Turn Signal Assist: green on, grey off
    t = self._tsa_rect
    tsa_down = pressed and rl.check_collision_point_rec(self._press, t)
    color = TSA_ON if self._tsa_on else TSA_OFF
    if tsa_down:
      color = rl.Color(min(255, color.r + 25), min(255, color.g + 25), min(255, color.b + 25), 255)
    rl.draw_rectangle_rounded(t, 0.12, 12, color)
    cy = t.y + t.height / 2
    self._label(rl.Rectangle(t.x, cy - 120, t.width, 56), "Turn Signal Assist", 46, rl.WHITE, FontWeight.BOLD, TextAlignment.CENTER)
    self._label(rl.Rectangle(t.x, cy - 46, t.width, 70), "ON" if self._tsa_on else "OFF", 62, rl.WHITE, FontWeight.BOLD, TextAlignment.CENTER)
    self._label(rl.Rectangle(t.x + 20, cy + 50, t.width - 40, 40), "Tap to turn off" if self._tsa_on else "Tap to turn on", 32,
                ON_SUB if self._tsa_on else MUTED, FontWeight.MEDIUM, TextAlignment.CENTER)
    # Cancel route
    c = self._cancel_rect
    cancel_down = pressed and rl.check_collision_point_rec(self._press, c)
    rl.draw_rectangle_rounded(c, 0.12, 12, CANCEL_PRESSED if cancel_down else CANCEL)
    cy = c.y + c.height / 2
    self._label(rl.Rectangle(c.x, cy - 56, c.width, 66), "Cancel route", 56, rl.WHITE, FontWeight.BOLD, TextAlignment.CENTER)
    name = destination_name(self._destination(), self._places)
    self._label(rl.Rectangle(c.x + 20, cy + 22, c.width - 40, 40), f"To {name}", 34, CANCEL_SUB, FontWeight.MEDIUM, TextAlignment.CENTER)

  @staticmethod
  def _destination():
    try:
      from openpilot.sunnypilot.navd.waypoints import DESTINATION_PARAM
      return ui_state.params.get(DESTINATION_PARAM)
    except Exception:
      return None

  # ------------------------------------------------------------------ touch

  def _handle_mouse_press(self, pos) -> None:
    self._press = rl.Vector2(pos.x, pos.y)

  def _handle_mouse_release(self, pos) -> None:
    press, self._press = self._press, None
    if press is None:
      return
    here = rl.Vector2(pos.x, pos.y)
    if self._route_set():
      if rl.check_collision_point_rec(press, self._tsa_rect) and rl.check_collision_point_rec(here, self._tsa_rect):
        self._toggle_tsa()
      elif rl.check_collision_point_rec(press, self._cancel_rect) and rl.check_collision_point_rec(here, self._cancel_rect):
        self._ask_cancel()
      return
    if not self._scroll.is_touch_valid():
      return  # the end of a scroll, not a tap
    for i, tile in enumerate(self._tile_rects):
      if rl.check_collision_point_rec(press, tile) and rl.check_collision_point_rec(here, tile) and i < len(self._places):
        self._ask_go(self._places[i])
        return

  def _toggle_tsa(self) -> None:
    self._tsa_on = not self._tsa_on
    c3xl_settings.set_turn_signal_assist_enabled(self._tsa_on)
    self._tsa_read_at = time.monotonic()

  def _ask_go(self, place: Place) -> None:
    def go(result):
      if result != DialogResult.CONFIRM:
        return
      try:
        choose_place(place, ui_state.params)
        ui_state.nav_destination_set = True  # at once: the params are read again only every few seconds
        ui_state.navigation_enabled = True
      except Exception:
        from openpilot.common.swaglog import cloudlog
        cloudlog.exception("nav sidebar: could not set the saved place")
    gui_app.push_widget(ConfirmDialog(f"Go to {place.name}?", "Start", callback=go))

  def _ask_cancel(self) -> None:
    def go(result):
      if result != DialogResult.CONFIRM:
        return
      try:
        cancel_route(ui_state.params)
        ui_state.nav_destination_set = False
      except Exception:
        from openpilot.common.swaglog import cloudlog
        cloudlog.exception("nav sidebar: could not cancel the route")
    name = destination_name(self._destination(), self._places)
    gui_app.push_widget(ConfirmDialog(f"Cancel the route to {name}?", "Cancel route", cancel_text="Keep", callback=go))

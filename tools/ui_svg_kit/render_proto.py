#!/usr/bin/env python3
# ruff: noqa: B023
"""
Builds the material for a playable Figma prototype of the C3XL UI by driving the real UI code with simulated taps.

For every screen it renders the static parts, and for every list item each of its local states (toggle on/off, selector
option, description open/closed) as separate SVGs. It then taps every control and records what the real code does:
open a dialog, switch settings panel, open a sub-page (Customize MADS ...), go back, close settings, or change the
item's own state. Everything lands in out_proto/manifest.json for the Figma assembly step.

  python3 tools/ui_svg_kit/render_proto.py [out_dir]
"""
import copy
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("BIG", "1")
os.environ.setdefault("C3XL", "1")
os.environ.setdefault("SUNNYPILOT_UI", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stubs

stubs.install()

import raylib_nb as rl
from svg import SvgWriter

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent / "out_proto")
TALL = 6000
FULL = None  # set in main

# ---------------------------------------------------------------- recorder helpers


def install_hooks():
  from openpilot.system.ui.widgets import Widget
  orig = Widget.render

  def render(self, rect=None):
    rl.REC.push(type(self).__name__)
    g = rl.REC.stack[-1]
    g["obj"] = self
    try:
      return orig(self, rect)
    finally:
      r = self._rect
      g["rect"] = (r.x, r.y, r.width, r.height)
      rl.REC.pop()
  Widget.render = render


def find_groups(g, pred, out=None):
  out = [] if out is None else out
  for ch in g["children"]:
    if "kind" in ch:
      continue
    if pred(ch):
      out.append(ch)
    find_groups(ch, pred, out)
  return out


def subtree_bottom(g):
  b = 0.0

  def walk(n):
    nonlocal b
    for ch in n["children"]:
      if "kind" not in ch:
        walk(ch)
      elif ch["kind"] in ("rect", "image") and ch["h"] < TALL - 100:
        b = max(b, ch["y"] + ch["h"])
      elif ch["kind"] == "text":
        b = max(b, ch["y"] + ch["size"])
  walk(g)
  return b


def write_svg(root, name, title, viewbox=None, strip_clip=True):
  """Saves a recorder tree; viewbox (x, y, w, h) crops to a widget so it starts at 0,0."""
  from openpilot.system.ui.lib.application import FONT_SCALE
  x, y, w, h = viewbox or (0, 0, rl.W, rl.H)
  tree = copy.copy(root)
  if strip_clip:  # scissor rects from a tall offscreen render would cut the item; Figma frames clip instead
    def unclip(n):
      for ch in n["children"]:
        if "kind" in ch:
          ch["clip"] = None
        else:
          unclip(ch)
    tree = copy.deepcopy({"name": root["name"], "children": list(root["children"])}, memo=_no_obj_memo(root))
    unclip(tree)
  svg = SvgWriter(rl, int(round(w)), int(round(h)), FONT_SCALE).write(tree, title)
  if viewbox:
    svg = svg.replace(f'viewBox="0 0 {int(round(w))} {int(round(h))}"',
                      f'viewBox="{x:.2f} {y:.2f} {w:.2f} {h:.2f}"', 1)
  path = OUT / "svg" / f"{name}.svg"
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(svg)
  return path.name


def _no_obj_memo(root):
  """deepcopy memo that keeps widget objects and textures shared (they are not copyable)."""
  memo = {}

  def walk(n):
    if "obj" in n:
      memo[id(n["obj"])] = n["obj"]
    for ch in n["children"]:
      if "kind" in ch:
        if "tex" in ch:
          memo[id(ch["tex"])] = ch["tex"]
        for k in ("fill", "stroke"):
          if k in ch:
            memo[id(ch[k])] = ch[k]
      else:
        walk(ch)
  walk(root)
  return memo


# ---------------------------------------------------------------- driving the app

APP = {}


def frames(draw, n=4, events=None):
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.lib.application import gui_app
  events = list(events or [])
  for i in range(n):
    rl.REC.reset()
    rl.FRAME_TIME += 1 / 60
    gui_app._mouse_events = [events[i]] if i < len(events) else []
    try:
      ui_state.update()
    except Exception:
      pass
    rl.clear_background(rl.BLACK)
    draw()
  gui_app._mouse_events = []
  return rl.REC.root


def draw_screen():
  from openpilot.system.ui.lib.application import gui_app
  widgets = gui_app._nav_stack[-gui_app._nav_stack_widgets_to_render:]
  if widgets and widgets[-1].covers_screen:
    widgets = widgets[-1:]
  for w in widgets:
    w.render(rl.Rectangle(0, 0, rl.W, rl.H))


def tap(x, y, n_after=6):
  from openpilot.system.ui.lib.application import MouseEvent, MousePos
  t = rl.FRAME_TIME
  press = MouseEvent(MousePos(x, y), 0, True, False, True, t)
  hold = MouseEvent(MousePos(x, y), 0, False, False, True, t + 0.05)
  release = MouseEvent(MousePos(x, y), 0, False, True, False, t + 0.1)
  return frames(draw_screen, 3 + n_after, [press, hold, release])


def fingerprint():
  from openpilot.system.ui.lib.application import gui_app
  m = APP["main"]
  s = m._settings_layout
  inst = s._panels[s._current_panel].instance if s._current_panel in s._panels else None
  return {
    "stack": len(gui_app._nav_stack),
    "top": type(gui_app._nav_stack[-1]).__name__ if gui_app._nav_stack else None,
    "mode": int(m._current_mode),
    "sidebar": bool(m._sidebar.is_visible),
    "panel": int(s._current_panel),
    "sub": str(getattr(inst, "_current_panel", None)),
  }


def close_dialogs():
  from openpilot.system.ui.lib.application import gui_app
  while len(gui_app._nav_stack) > 1:
    gui_app.pop_widget()


# ---------------------------------------------------------------- items and their local states

def item_state(item):
  a = getattr(item, "action_item", None)
  st = {"desc": bool(getattr(item, "description_visible", False))}
  if a is not None and hasattr(a, "toggle"):
    st["toggle"] = bool(a.toggle.get_state())
  if a is not None and hasattr(a, "selected_button") and hasattr(a, "buttons"):
    st["sel"] = int(a.selected_button)
  return st


def set_item_state(item, st):
  from openpilot.common.params import Params
  a = getattr(item, "action_item", None)
  if "desc" in st and getattr(item, "description", None):
    item._set_description_visible(st["desc"])  # also re-measures the row
  if "toggle" in st and a is not None and hasattr(a, "toggle"):
    t = a.toggle
    t.set_state(st["toggle"])
    t._progress = 1.0 if st["toggle"] else 0.0
    if getattr(t, "param_key", None):
      try:
        Params().put_bool(t.param_key, st["toggle"])
      except Exception:
        pass
  if "sel" in st and a is not None and hasattr(a, "selected_button"):
    a.selected_button = st["sel"]
    a._anim_x = None
    if getattr(a, "param_key", None):
      try:
        Params().put(a.param_key, st["sel"])
      except Exception:
        pass


def variant_space(item):
  """All local states worth drawing for an item (base first)."""
  base = item_state(item)
  a = getattr(item, "action_item", None)
  axes = []
  if getattr(item, "description", None):
    try:
      if item.description() if callable(item.description) else item.description:
        axes.append(("desc", [False, True]))
    except Exception:
      pass
  if "toggle" in base:
    axes.append(("toggle", [False, True]))
  if "sel" in base:
    axes.append(("sel", list(range(len(a.buttons)))))
  states = [{}]
  for k, vals in axes:
    states = [dict(s, **{k: v}) for s in states for v in vals]
  full = [dict(base, **s) for s in states]
  full.sort(key=lambda s: s != base)
  return full


def vkey(st):
  return ",".join(f"{k}={int(v) if isinstance(v, bool) else v}" for k, v in sorted(st.items()))


# ---------------------------------------------------------------- panel content

def content_rect():
  s = APP["main"]._settings_layout
  from openpilot.selfdrive.ui.layouts.settings import settings as OP
  x = OP.SIDEBAR_WIDTH
  return (x + OP.PANEL_MARGIN, 25, rl.W - x - OP.PANEL_MARGIN * 2, rl.H - 50), s


def render_panel_tall(inst, cx, cy, cw):
  return frames(lambda: inst.render(rl.Rectangle(cx, cy, cw, TALL)), 10)


def scroller_rows(root, inst):
  """Rendered rows (items and separators) of the panel's active scroller, in order, with rects."""
  scrollers = find_groups(root, lambda g: g["name"] == "Scroller")
  if not scrollers:
    return None, []
  sc = scrollers[0]
  rows = [ch for ch in sc["children"] if "kind" not in ch and "rect" in ch]
  return sc, rows


def clickables(group):
  """Leaf-most widgets in a row that react to taps (as the code defines it)."""
  from openpilot.system.ui.widgets import Widget
  out = []

  def walk(g):
    o = g.get("obj")
    reacts = o is not None and (o._click_callback is not None or
                                type(o)._handle_mouse_release is not Widget._handle_mouse_release)
    kids = [c for c in g["children"] if "kind" not in c]
    before = len(out)
    for c in kids:
      walk(c)
    if reacts and len(out) == before and g is not group:
      out.append(g)
  walk(group)
  return out


def tap_points(g):
  """Where to tap a widget: its centre, or each segment of a selector."""
  o = g["obj"]
  x, y, w, h = g["rect"]
  if hasattr(o, "selected_button") and hasattr(o, "buttons") and getattr(o, "button_width", 0):
    bw = o.button_width
    total = bw * len(o.buttons)
    x0 = x + w - total if w > total else x  # right-aligned like the code
    return [(f"opt{i}", x0 + bw * i + bw / 2, y + h / 2) for i in range(len(o.buttons))]
  return [("tap", x + w / 2, y + h / 2)]


def explore_panel(panel_key, title, inst, open_fn, results):
  """Renders a panel's rows and each row's local states, and finds where its buttons lead (by tapping them)."""
  (cx, cy, cw, _), s = content_rect()
  open_fn()
  root = render_panel_tall(inst, cx, cy, cw)
  sc, rows = scroller_rows(root, inst)
  if sc is None:  # not a list (e.g. trips): one static block
    bottom = subtree_bottom(root)
    name = write_svg(root, f"{panel_key}__static", title, (cx, cy, cw, max(100, bottom - cy + 40)))
    results["panels"][panel_key] = {"title": title, "rows": [{"kind": "static", "y": 0, "h": bottom - cy + 40,
                                                              "base": "", "variants": {"": {
                                                                "svg": name, "h": bottom - cy + 40, "hot": []}}}]}
    return []
  sub_targets = []
  rows_out = []
  settled = []
  content_h = max((q["rect"][1] + q["rect"][3]) for q in rows) - cy
  # anything the panel draws outside its list (a sub-page's Back button): one static header
  first_y = min(q["rect"][1] for q in rows)
  chrome = None
  if first_y - cy > 5:
    inst_g = find_groups(root, lambda q: q.get("obj") is inst)
    head = {"name": "header", "children": [c for c in (inst_g[0]["children"] if inst_g else []) if c is not sc]}
    chrome = {"svg": write_svg(head, f"{panel_key}__header", title + " header", (cx, cy, cw, first_y - cy)),
              "h": first_y - cy, "hot": []}
    for g in find_groups(head, lambda q: q["name"] == "NavButton" and q.get("obj") is not None):
      gx, gy, gw, gh = g["rect"]
      out = classify_tap(gx + gw / 2, gy + gh / 2, inst, {}, inst, open_fn, results, panel_key)
      if out is not None:
        chrome["hot"].append({"widget": "Back", "rect": (gx - cx, gy - cy, gw, gh), **out})
  sc_obj = sc.get("obj")
  for ri, row in enumerate(rows):
    # a panel can rebuild its items when a param changes (an earlier row's state): use the live item at this index
    _, live = scroller_rows(render_panel_tall(inst, cx, cy, cw), inst)
    if all(q.get("obj") is not row["obj"] for q in live) and ri < len(live) and live[ri]["name"] == row["name"]:
      row = live[ri]
    obj = row["obj"]
    x, y, w, h = row["rect"]
    is_item = hasattr(obj, "action_item") or hasattr(obj, "description_visible")
    base = item_state(obj) if is_item else {}
    entry = {"kind": row["name"], "y": y - cy, "h": h, "base": vkey(base), "variants": {}}

    # 1. where the row's buttons lead: tap each in the running app, row scrolled into view
    globals_ = []
    a = getattr(obj, "action_item", None)
    local_objs = {id(obj)}
    if a is not None and (hasattr(a, "toggle") or hasattr(a, "selected_button")):
      local_objs.add(id(a))
      if hasattr(a, "toggle"):
        local_objs.add(id(a.toggle))
    want = min(max(0.0, (y - cy) - 150), max(0.0, content_h + 40 - (rl.H - 50)))
    if sc_obj is not None:
      sc_obj.scroll_panel._offset_filter_y.x = -want
    r = frames(draw_screen, 3)
    rowg = find_groups(r, lambda q: q.get("obj") is obj)
    if os.environ.get("PROTO_DEBUG"):
      print("  row", panel_key, ri, row["name"], round(y), "want", round(want), "found", bool(rowg),
            "offset", round(sc_obj.scroll_panel._offset_filter_y.x) if sc_obj else None,
            [c["name"] for c in clickables(rowg[0])] if rowg else None, flush=True)
    if rowg:
      for g in clickables(rowg[0]):
        if id(g["obj"]) in local_objs or hasattr(g["obj"], "selected_button"):
          continue
        gx, gy, gw, gh = g["rect"]
        if not (0 <= gy + gh / 2 <= rl.H):
          continue
        out = classify_tap(gx + gw / 2, gy + gh / 2, obj, base, inst, open_fn, results, panel_key)
        if os.environ.get("PROTO_DEBUG"):
          print("  tap", panel_key, ri, g["name"], (round(gx), round(gy), round(gw), round(gh)), out, flush=True)
        if sc_obj is not None:
          sc_obj.scroll_panel._offset_filter_y.x = -want
          frames(draw_screen, 1)
        if out is None or out["do"] == "local":
          continue
        globals_.append((g["obj"], g["name"], out))
        if out["do"] == "sub":
          sub_targets.append(out["target"])
    if sc_obj is not None:
      sc_obj.scroll_panel._offset_filter_y.x = 0.0
    # a tap can leave an earlier row's param changed (and with it which rows are shown): put them back
    for o, st0 in settled:
      set_item_state(o, st0)

    # 2. every local state of the row, drawn by the code, with its hotspots
    space = variant_space(obj) if is_item else [{}]
    for st in space:
      if is_item:
        set_item_state(obj, st)
      rr = render_panel_tall(inst, cx, cy, cw)
      _, rws = scroller_rows(rr, inst)
      g = next((q for q in rws if q.get("obj") is obj), None)
      if g is None:
        if os.environ.get("PROTO_DEBUG"):
          print("  missing", panel_key, ri, vkey(st), [(q["name"], round(q["rect"][1])) for q in rws],
                [type(q.get("obj")).__name__ for q in rws], flush=True)
        continue
      gx, gy, gw, gh = g["rect"]
      name = write_svg({"name": g["name"], "children": [g]}, f"{panel_key}__r{ri:02d}__{vkey(st) or 'base'}",
                       f"{row['name']} {vkey(st)}", (gx, gy, gw, gh))

      def rel(rect):
        return (rect[0] - gx, rect[1] - gy, rect[2], rect[3])
      hot = []
      if "desc" in st and any(k == "desc" for k in st) and len({v.get("desc") for v in space}) > 1:
        hot.append({"widget": "item (description)", "rect": (0, 0, gw, gh), "do": "local",
                    "target": vkey(dict(st, desc=not st["desc"]))})
      if "toggle" in st and len({v.get("toggle") for v in space}) > 1:
        tg = find_groups(g, lambda q: q.get("obj") is a.toggle)
        if tg:
          hot.append({"widget": "toggle", "rect": rel(tg[0]["rect"]), "do": "local",
                      "target": vkey(dict(st, toggle=not st["toggle"]))})
      if "sel" in st:
        ag = find_groups(g, lambda q: q.get("obj") is a)
        if ag:
          ax, ay, aw, ah = ag[0]["rect"]
          from openpilot.system.ui.sunnypilot.lib.styles import style
          bh = style.BUTTON_HEIGHT
          by = ay + (ah - bh) / 2
          for i in range(len(a.buttons)):
            if i != st["sel"]:
              hot.append({"widget": f"option {i}", "rect": rel((ax + i * a.button_width, by, a.button_width, bh)),
                          "do": "local", "target": vkey(dict(st, sel=i))})
      for gobj, gname, out in globals_:
        bg_ = find_groups(g, lambda q: q.get("obj") is gobj)
        if bg_:
          hot.append({"widget": gname, "rect": rel(bg_[0]["rect"]), **out})
      entry["variants"][vkey(st)] = {"svg": name, "h": gh, "hot": hot}
    if is_item:
      set_item_state(obj, base)
      settled.append((obj, base))
    rows_out.append(entry)
  if not any(r["variants"] for r in rows_out):
    root = render_panel_tall(inst, cx, cy, cw)
    bottom = subtree_bottom(root)
    name = write_svg(root, f"{panel_key}__static", title, (cx, cy, cw, max(100, bottom - cy + 40)))
    rows_out = [{"kind": "static", "y": 0, "h": bottom - cy + 40, "base": "",
                 "variants": {"": {"svg": name, "h": bottom - cy + 40, "hot": []}}}]
  results["panels"][panel_key] = {"title": title, "rows": rows_out, "header": chrome}
  return sub_targets


def clickables_in_screen(root, obj):
  g = find_groups(root, lambda q: q.get("obj") is obj)
  if not g:
    return []
  res = clickables(g[0])
  # the item itself handles taps on its title (description open/close)
  if hasattr(obj, "description_visible") and getattr(obj, "description", None):
    x, y, w, h = g[0]["rect"]
    res.append({"name": "title", "obj": obj, "rect": (x, y, min(w * 0.45, 700), min(h, 120)), "children": []})
  return res


def _panel_states(inst, depth=2):
  """(layout, its _current_panel) for the panel and the layouts it holds: a tap can open a page nested inside a sub-page."""
  out, todo, seen = [], [(inst, 0)], set()
  while todo:
    o, d = todo.pop()
    if id(o) in seen:
      continue
    seen.add(id(o))
    if hasattr(o, "_current_panel"):
      out.append((o, o._current_panel))
    if d < depth:
      todo += [(v, d + 1) for v in vars(o).values() if hasattr(v, "_render") and hasattr(v, "__dict__")]
  return out


def classify_tap(px, py, obj, base, inst, open_fn, results, panel_key):
  from openpilot.common.params import Params  # noqa: F401
  snap = dict(stubs.STORE)
  panels = _panel_states(inst)
  before = fingerprint()
  st_before = item_state(obj) if (hasattr(obj, "action_item") or hasattr(obj, "description_visible")) else {}
  tap(px, py)
  after = fingerprint()
  st_after = item_state(obj) if st_before else {}
  out = None
  if after["stack"] > before["stack"]:
    did = dialog_id()
    if did not in results["dialogs"]:
      render_dialog(did, results)
    out = {"do": "dialog", "target": did}
  elif after["mode"] != before["mode"] or after["panel"] != before["panel"]:
    out = {"do": "screen", "target": screen_key(after)}
  elif after["sub"] != before["sub"]:
    out = {"do": "sub", "target": f"{panel_key.split('~')[0]}~{after['sub']}"}
  elif st_after != st_before:
    out = {"do": "local", "target": vkey(st_after), "from": vkey(st_before)}
  # restore
  close_dialogs()
  stubs.STORE.clear()
  stubs.STORE.update(snap)
  if st_before:
    set_item_state(obj, st_before)
  for o, cur in panels:
    o._current_panel = cur
  if fingerprint() != before:
    open_fn()
  return out


def screen_key(fp):
  if fp["mode"] == 1:
    return f"settings:{fp['panel']}"
  if fp["mode"] == 2:
    return "onroad+sidebar" if fp["sidebar"] else "onroad"
  return "home"


def dialog_id():
  from openpilot.system.ui.lib.application import gui_app
  w = gui_app._nav_stack[-1]
  r = frames(draw_screen, 8)
  texts = []

  def walk(n):
    for ch in n["children"]:
      if "kind" in ch:
        if ch["kind"] == "text":
          texts.append(ch["text"])
      else:
        walk(ch)
  walk(r)
  key = type(w).__name__ + ":" + "|".join(texts[-6:])[:80]
  APP["last_dialog_root"] = r
  return "dlg_" + str(abs(hash(key)) % 10**8)


def render_dialog(did, results):
  r = APP["last_dialog_root"]
  name = write_svg(r, did, "Dialog " + did, None, strip_clip=False)
  from openpilot.system.ui.lib.application import gui_app
  top = gui_app._nav_stack[-1]
  btns = []
  # every tappable leaf in the dialog closes it in the prototype (cancel / confirm / pick an option)
  dlg_groups = find_groups(r, lambda q: q.get("obj") is top)
  if dlg_groups:
    for g in clickables(dlg_groups[0]):
      btns.append({"rect": g["rect"], "widget": g["name"]})
  results["dialogs"][did] = {"svg": name, "buttons": btns, "type": type(top).__name__}


# ---------------------------------------------------------------- screens

def render_static_screens(results):
  m = APP["main"]
  from openpilot.selfdrive.ui.layouts.main import MainState
  close_dialogs()
  m._set_current_layout(MainState.HOME)
  m._sidebar.set_visible(True)
  r = frames(draw_screen, 6)
  results["screens"]["home"] = {"svg": write_svg(r, "screen_home", "Home", strip_clip=False), "taps": sidebar_taps(r)}


def sidebar_taps(root):
  from openpilot.selfdrive.ui.layouts import sidebar as SB
  out = []
  for nm, rect in (("settings", SB.SETTINGS_BTN), ("home", SB.HOME_BTN)):
    before = fingerprint()
    snap = dict(stubs.STORE)
    tap(rect.x + rect.width / 2, rect.y + rect.height / 2)
    after = fingerprint()
    if after != before:
      out.append({"widget": "Sidebar " + nm, "rect": (rect.x, rect.y, rect.width, rect.height), "do": "screen",
                  "target": screen_key(after)})
    close_dialogs()
    stubs.STORE.clear()
    stubs.STORE.update(snap)
    restore_fp(before)
  return out


def restore_fp(fp):
  m = APP["main"]
  from openpilot.selfdrive.ui.layouts.main import MainState
  if fp["mode"] == 1:
    m.open_settings(list(m._settings_layout._panels)[[int(p) for p in m._settings_layout._panels].index(fp["panel"])])
  else:
    m._set_current_layout(MainState(fp["mode"]))
    m._sidebar.set_visible(fp["sidebar"])


def render_settings_shell(ptype, results):
  """Nav column (with this panel selected) and the panel background, plus nav / close taps."""
  m = APP["main"]
  s = m._settings_layout
  m.open_settings(ptype)
  from openpilot.selfdrive.ui.layouts.settings import settings as OP
  # nav column at full length
  r = frames(lambda: s._draw_sidebar(rl.Rectangle(0, 0, OP.SIDEBAR_WIDTH, TALL)), 6)
  nav_h = max(rl.H, subtree_bottom(r) + 40)
  key = f"settings:{int(ptype)}"
  nav_svg = write_svg(r, f"nav_{int(ptype):02d}", "Settings nav", (0, 0, OP.SIDEBAR_WIDTH, nav_h))
  taps = []
  navs = find_groups(r, lambda g: g["name"] == "NavButton")
  for g in navs:
    pt = g["obj"].panel_type
    x, y, w, h = g["rect"]
    taps.append({"widget": "NavButton", "rect": (x, y, w, h), "do": "screen", "target": f"settings:{int(pt)}"})
  cb = s._close_btn_rect
  close = {"widget": "Close", "rect": (cb.x, cb.y, cb.width, cb.height), "do": "screen", "target": "home"}
  # panel background (fixed)
  r2 = frames(draw_screen, 6)
  bg = [ch for ch in find_groups(r2, lambda g: g.get("obj") is s)[0]["children"] if "kind" in ch]
  bg_svg = write_svg({"name": "panel_bg", "children": bg}, f"settings_bg_{int(ptype):02d}", "Settings background",
                     strip_clip=False)
  results["screens"][key] = {"nav_svg": nav_svg, "nav_h": nav_h, "bg_svg": bg_svg, "nav_taps": taps, "close": close,
                             "panel": f"p{int(ptype)}", "title": s._panels[ptype].name}


def render_onroad(results):
  import render as R
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.layouts.main import MainState
  m = APP["main"]
  sm = ui_state.sm
  saved = (sm.update, dict(sm.data))
  injected = ("deviceState", "pandaStates", "carState", "selfdriveState")

  def upd(*a, **k):
    for svc in injected:
      sm.updated[svc] = sm.alive[svc] = sm.valid[svc] = True
  sm.update = upd
  R.drive_state(sm)
  m._set_current_layout(MainState.ONROAD)
  m._prev_onroad = True
  for sidebar in (False, True):
    m._sidebar.set_visible(sidebar)
    r = frames(draw_screen, 10)
    key = "onroad+sidebar" if sidebar else "onroad"
    results["screens"][key] = {"svg": write_svg(r, f"screen_{key.replace('+', '_')}", key, strip_clip=False),
                               "taps": [{"widget": "road view", "rect": (300 if sidebar else 0, 0,
                                         rl.W - (300 if sidebar else 0), rl.H), "do": "screen",
                                         "target": "onroad" if sidebar else "onroad+sidebar"}]}
    if sidebar:
      results["screens"][key]["taps"].insert(0, {"widget": "Sidebar settings", "rect": (50, 35, 200, 117),
                                                  "do": "screen", "target": "settings:0"})
  sm.update = saved[0]
  sm.data.clear()
  sm.data.update(saved[1])
  m._set_current_layout(MainState.HOME)
  m._prev_onroad = False
  m._sidebar.set_visible(True)


def main():
  global FULL
  import render as R
  R.setup(hook=False)  # the device's params
  install_hooks()
  from openpilot.system.ui.lib.application import gui_app
  gui_app.init_window("UI")
  from openpilot.selfdrive.ui.layouts.main import MainLayout
  APP["main"] = MainLayout()
  FULL = rl.Rectangle(0, 0, rl.W, rl.H)
  results = {"size": [rl.W, rl.H], "screens": {}, "panels": {}, "dialogs": {}}

  render_static_screens(results)
  s = APP["main"]._settings_layout
  for ptype in list(s._panels):
    render_settings_shell(ptype, results)
    inst = s._panels[ptype].instance
    pkey = f"p{int(ptype)}"
    base_sub = str(getattr(inst, "_current_panel", None))

    def open_main(ptype=ptype, inst=inst):
      close_dialogs()
      APP["main"].open_settings(ptype)
      if hasattr(inst, "_set_current_panel") and hasattr(inst, "_current_panel"):
        cur = inst._current_panel
        first = type(cur)(0) if callable(type(cur)) else cur
        try:
          inst._set_current_panel(first)
        except Exception:
          pass
    subs = explore_panel(pkey + f"~{base_sub}", s._panels[ptype].name, inst, open_main, results)
    seen = {pkey + f"~{base_sub}"}
    while subs:
      sk = subs.pop(0)
      if sk in seen:
        continue
      seen.add(sk)
      sub_name = sk.split("~")[1]
      enum = type(inst._current_panel)
      member = next(m for m in enum if str(m) == sub_name)

      def open_sub(ptype=ptype, inst=inst, member=member):
        close_dialogs()
        APP["main"].open_settings(ptype)
        inst._set_current_panel(member)
      subs += explore_panel(sk, f"{s._panels[ptype].name} / {member.name.replace('_', ' ').title()}", inst,
                            open_sub, results)
    open_main()
    print(f"{s._panels[ptype].name}: {sum(1 for k in results['panels'] if k.startswith(pkey + '~'))} page(s)",
          flush=True)
  render_onroad(results)
  (OUT / "manifest.json").write_text(json.dumps(results, indent=1, default=str))
  n = len(list((OUT / "svg").glob("*.svg")))
  print(f"manifest: {len(results['panels'])} pages, {len(results['dialogs'])} dialogs, {n} svgs")


if __name__ == "__main__":
  main()

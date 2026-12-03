#!/usr/bin/env python3
# ruff: noqa: B023  (the lambdas are called within the same loop iteration)
"""
Renders the C3XL UI (big UI, 2160x1080, sunnypilot layouts, C3XL=1) to one SVG per screen by running the real UI code
against a recording raylib (fake/raylib_nb.py). Every widget becomes a named SVG group, so the files import into Figma
as editable layers.

  python3 tools/ui_svg_kit/render.py [out_dir]
"""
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

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent / "out")

# the device's state as seen in the user's photos: offroad, metric, set up, sunnylink declined
PARAMS = {
  "IsMetric": True, "OpenpilotEnabledToggle": True, "Mads": True, "SshEnabled": True, "AdbEnabled": True,
  "ShowAdvancedControls": True, "AlphaLongitudinalEnabled": True, "LongitudinalPersonality": 1,
  "UpdaterCurrentDescription": "2026.12.02-5102 / c3xl-sp-dev / e4c5e86 / Dec 03",
  "GitBranch": "c3xl-sp-dev", "GitCommit": "e4c5e8688ae2375c016165d97cafeaf4216cb9c8",
  "CompletedSunnylinkConsentVersion": "-1",
}


def setup(hook=True):
  from openpilot.common.params import Params
  from openpilot.common.version import terms_version, training_version, terms_version_sp
  p = Params()
  p.put("HasAcceptedTerms", terms_version)
  p.put("HasAcceptedTermsSP", terms_version_sp)
  p.put("CompletedTrainingVersion", training_version)
  for k, v in PARAMS.items():
    try:
      p.put_bool(k, v) if isinstance(v, bool) else p.put(k, v)
    except Exception as e:  # a key this branch doesn't have
      print(f"param {k}: {e}")

  if not hook:
    return
  from openpilot.system.ui.widgets import Widget
  orig = Widget.render

  def render(self, rect=None):
    name = type(self).__name__
    rl.REC.push(name)
    try:
      return orig(self, rect)
    finally:
      rl.REC.pop()

  Widget.render = render


def frame(draw, title, n=3):
  """Renders a few frames (animations settle), keeps the last."""
  from openpilot.selfdrive.ui.ui_state import ui_state
  for _ in range(n):
    rl.REC.reset()
    rl.FRAME_TIME += 1.0
    try:
      ui_state.update()
    except Exception as e:
      print("ui_state.update:", type(e).__name__, e)
    rl.clear_background(rl.BLACK)
    draw()
  return rl.REC.root


def content_bottom(root):
  """Lowest point drawn, ignoring full-height backgrounds."""
  bottom = 0.0

  def walk(g):
    nonlocal bottom
    for ch in g["children"]:
      if "kind" not in ch:
        walk(ch)
      elif ch["kind"] in ("rect", "image") and ch["h"] < 4000:
        bottom = max(bottom, ch["y"] + ch["h"])
      elif ch["kind"] == "text":
        bottom = max(bottom, ch["y"] + ch["size"])
  walk(root)
  return bottom


def save(root, name, title, height=None):
  from openpilot.system.ui.lib.application import FONT_SCALE
  OUT.mkdir(parents=True, exist_ok=True)
  svg = SvgWriter(rl, rl.W, height or rl.H, FONT_SCALE).write(root, title)
  (OUT / f"{name}.svg").write_text(svg)
  print(f"{name}.svg  {len(svg) // 1024} kB")


def main():
  setup()
  from openpilot.system.ui.lib.application import gui_app
  gui_app.init_window("UI")
  from openpilot.selfdrive.ui.layouts.main import MainLayout
  main_layout = MainLayout()
  full = rl.Rectangle(0, 0, rl.W, rl.H)

  root = frame(lambda: main_layout.render(full), "Home")
  save(root, "01_home", "Home")

  settings = main_layout._settings_layout
  for i, (ptype, info) in enumerate(settings._panels.items()):
    main_layout.open_settings(ptype)
    title = f"Settings - {info.name}"
    slug = f"{10 + i:02d}_settings_{info.name.lower().replace(' ', '_')}"
    save(frame(lambda: main_layout.render(full), title), slug, title)

    # the same panel at full length (everything the scrollers hide), for editing
    tall = rl.Rectangle(0, 0, rl.W, 8000)
    root = frame(lambda: settings.render(tall), title)
    h = int(min(4500, max(rl.H, content_bottom(root) + 60)))
    screen_h, rl.H = rl.H, h
    root = frame(lambda: settings.render(rl.Rectangle(0, 0, rl.W, h)), title)
    rl.H = screen_h
    save(root, slug + "_full", title + " (full length)", height=h)

  try:
    render_onroad(main_layout, full)
  except Exception:
    import traceback
    traceback.print_exc()




def drive_state(sm, v_ego=22.0, set_kph=100, engaged=True):
  """Fills the SubMaster with a plausible engaged-driving frame for the onroad HUD (no camera image: placeholder)."""
  from openpilot.cereal import messaging, log

  def put(service, fields):
    msg = messaging.new_message(service)
    sub = getattr(msg, service)
    for k, v in fields.items():
      cur = sub
      parts = k.split(".")
      for part in parts[:-1]:
        cur = getattr(cur, part)
      setattr(cur, parts[-1], v)
    sm.data[service] = sub
    sm.alive[service] = sm.valid[service] = True

  put("deviceState", {"started": True, "deviceType": "tizi"})
  ps = messaging.new_message("pandaStates", 1)
  ps.pandaStates[0].ignitionLine = True
  ps.pandaStates[0].pandaType = log.PandaState.PandaType.tres
  sm.data["pandaStates"] = ps.pandaStates
  put("carState", {"vEgo": v_ego, "vEgoCluster": v_ego, "vCruise": set_kph, "vCruiseCluster": set_kph,
                   "cruiseState.enabled": True, "cruiseState.available": True})
  put("selfdriveState", {"enabled": engaged, "active": engaged, "state": "enabled" if engaged else "disabled"})


def render_onroad(main_layout, full):
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.layouts.main import MainState
  sm = ui_state.sm
  injected = ("deviceState", "pandaStates", "carState", "selfdriveState")

  def update(*a, **k):  # keep the injected frame, marked fresh
    for svc in injected:
      sm.updated[svc] = sm.alive[svc] = sm.valid[svc] = True
  sm.update = update
  drive_state(sm)
  for name, engaged in (("30_onroad_engaged", True), ("31_onroad_disengaged", False)):
    drive_state(sm, engaged=engaged)
    main_layout._set_current_layout(MainState.ONROAD)
    main_layout._sidebar.set_visible(False)
    root = frame(lambda: main_layout.render(full), "Onroad", n=8)
    save(root, name, "Onroad - " + ("engaged" if engaged else "disengaged"))


if __name__ == "__main__":
  main()

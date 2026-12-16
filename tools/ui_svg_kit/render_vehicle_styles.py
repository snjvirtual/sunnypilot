# ruff: noqa
"""Renders the Road Camera View "Off" vehicle shapes (selfdrive/ui/onroad/object_renderer.py) in every style with fixed test traffic:
lead in our lane (22 m), a car moving in the left lane (40 m), a stopped one close on the right (15 m), an oncoming one (60 m right),
one far ahead (75 m). SVGs go to the output folder; make PNGs with any SVG renderer (e.g. Chromium/Playwright screenshot).

  python3 tools/ui_svg_kit/render_vehicle_styles.py [out_dir]     # STYLES=pebble,line to pick styles
"""
import os, sys, time
from pathlib import Path
from types import SimpleNamespace as NS
KIT = Path(__file__).resolve().parent
S = Path(sys.argv[1] if len(sys.argv) > 1 else KIT / "out_vehicles")
S.mkdir(parents=True, exist_ok=True)
EXTRA = S / "extra"; EXTRA.mkdir(exist_ok=True)
os.environ["PARAMS_EXTRA_DIR"] = str(EXTRA)
(EXTRA / "RoadCameraViewMode").write_text("3")
sys.path.insert(0, str(KIT))
sys.argv = ["x", str(S)]
import render as R
rl = R.rl
R.setup()
from openpilot.system.ui.lib.application import gui_app
gui_app.init_window("UI")
from openpilot.selfdrive.ui.layouts.main import MainLayout, MainState
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.cereal import messaging
ml = MainLayout()
onroad = ml._layouts[MainState.ONROAD]
onroad.driver_state_renderer.render = lambda *a, **k: None
sm = ui_state.sm
R.drive_state(sm)
msg = messaging.new_message("modelV2")
m = msg.modelV2
xs = [float(i * i * 0.5) for i in range(33)]
for name in ("position",):
  getattr(m, name).x = xs; getattr(m, name).y = [0.0] * 33; getattr(m, name).z = [0.0] * 33
for ln in range(4):
  pass
lls = m.init("laneLines", 4)
for i, l in enumerate(lls):
  l.x = xs; l.y = [(-5.4, -1.8, 1.8, 5.4)[i]] * 33; l.z = [0.0] * 33
m.laneLineProbs = [0.9] * 4
sm.data["modelV2"] = m
inj = ["deviceState", "pandaStates", "carState", "selfdriveState", "modelV2"]
def update(*a, **k):
  for s in inj: sm.updated[s] = sm.alive[s] = sm.valid[s] = True
sm.update = update
pts = [NS(trackId=1, dRel=22.0, yRel=0.0, vRel=-1.0), NS(trackId=2, dRel=40.0, yRel=3.6, vRel=2.0),
       NS(trackId=3, dRel=15.0, yRel=-3.5, vRel=-22.0), NS(trackId=4, dRel=60.0, yRel=-3.7, vRel=-45.0), NS(trackId=5, dRel=75.0, yRel=0.3, vRel=0.0)]
orr = onroad.object_renderer
orr._radar_points = lambda now: pts
radar = messaging.new_message("radarState")
radar.radarState.leadOne.present = True; radar.radarState.leadOne.dRel = 22.0; radar.radarState.leadOne.yRel = 0.0
sm.data["radarState"] = radar.radarState; inj.append("radarState")
onroad._camera_mode_read_at = -1e9
ml._set_current_layout(MainState.ONROAD)
ml._sidebar.set_visible(False)
STYLES = os.environ.get("STYLES", "flat,soft,glow,halo,pebble,capsule,line,silk,graphite,frost,wedge,img_porcelain,img_ink,img_studio,img_pearl").split(",")
for st in STYLES:
  orr.style = st
  orr.view = __import__("openpilot.sunnypilot.c3xl.object_view", fromlist=["ObjectView"]).ObjectView()
  root = R.frame(lambda: ml.render(rl.Rectangle(0, 0, rl.W, rl.H)), "Camera off", n=10)
  R.save(root, "style_" + st, st)

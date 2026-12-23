"""Jetlink's own checks of this fork's hook lines (docs/porting.md, "The fork's tests")."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "jetlink_repo"))   # `import jetlink`, as launch_chffrplus.sh links it on the device

from openpilot import jetlink_adapter
from jetlink.openpilot.testing import check_adapter, check_fallback, check_seam

MODELDS = ("openpilot/selfdrive/modeld/modeld.py", "openpilot/sunnypilot/modeld_v2/modeld.py")


def test_the_adapter():
  assert check_adapter(jetlink_adapter, heavy=('openpilot.common.params', 'openpilot.common.swaglog', 'openpilot.cereal')) == []


def test_the_modeld_seam():
  for path in MODELDS:
    assert check_seam(ROOT / path) == [], path


def test_the_fallback():
  hooks = ('should_run', 'status', 'reason', 'prepare', 'handed_over', 'state', 'shutdown_step', 'runtime', 'swap_events')
  with tempfile.TemporaryDirectory() as d:   # the fallback reads the link setting: a params store of the test's own
    old = os.environ.get('PARAMS_ROOT')
    os.environ['PARAMS_ROOT'] = d
    try:
      assert check_fallback(jetlink_adapter._NoJetlink('jetlink is missing'), hooks, link_on=jetlink_adapter.link_on) == []
    finally:
      os.environ.pop('PARAMS_ROOT') if old is None else os.environ.__setitem__('PARAMS_ROOT', old)


def test_link_is_off_by_default():
  with tempfile.TemporaryDirectory() as d:
    os.environ['PARAMS_ROOT'] = d
    try:
      assert not jetlink_adapter.link_on()
      (Path(d) / 'd').mkdir()
      (Path(d) / 'd' / 'JetlinkLink').write_text('1')
      assert jetlink_adapter.link_on()
    finally:
      os.environ.pop('PARAMS_ROOT')


def test_action_function_takes_modeld_v2_blendful_argument(monkeypatch):
  # modeld_v2 passes a sixth argument (blendful); stock's get_action_from_model takes five. The joined model raised
  # TypeError on its first frame and modeld restarted in a loop.
  from jetlink.openpilot.stock import Stock
  seen = []
  monkeypatch.setattr(Stock, 'action_function', lambda self: lambda *a: seen.append(a) or 'action')
  fn = jetlink_adapter.adapter().action_function()
  assert fn({}, 'prev', 0.1, 0.2, 3.0, lambda c: 0.5) == 'action'
  assert fn({}, 'prev', 0.1, 0.2, 3.0) == 'action'
  assert all(len(a) == 5 for a in seen)

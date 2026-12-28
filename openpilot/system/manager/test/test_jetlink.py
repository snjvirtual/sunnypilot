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


def test_handing_back_clears_both_state_buffers():
  # the small model's state swaps between two buffers after every frame; after an odd number of frames Jetlink's own reset cleared
  # the one that is about to be overwritten and left the old history in the one the next frame reads
  import numpy as np
  from tinygrad import Tensor

  class Small:
    def __init__(self):
      self.state_pairs = {'features': 'next_features'}
      self.input_queues = {'features': Tensor.full((1, 4), 3.0).contiguous().realize(), 'other': Tensor.full((2,), 7.0).contiguous().realize()}
      self.outputs = {'next_features': Tensor.full((1, 4), 5.0).contiguous().realize()}
      self.packed_input = np.full(8, 9, dtype=np.uint8)
      self.prev_desire = np.ones(8, dtype=np.float32)

    def swap(self):
      for name, next_name in self.state_pairs.items():
        self.input_queues[name], self.outputs[next_name] = self.outputs[next_name], self.input_queues[name]

  for frames in (0, 1, 2, 3):
    small = Small()
    reset = jetlink_adapter.adapter().small_reset(small)
    for _ in range(frames):
      small.swap()
    small.input_queues['features'].assign(Tensor.full((1, 4), 2.0)).realize()  # history built up after the reset was prepared
    small.outputs['next_features'].assign(Tensor.full((1, 4), 4.0)).realize()
    small.packed_input[:], small.prev_desire[:] = 9, 1
    reset()
    assert not small.input_queues['features'].numpy().any(), frames
    assert not small.outputs['next_features'].numpy().any(), frames
    assert not small.packed_input.any() and not small.prev_desire.any()
    assert small.input_queues['other'].numpy().all()  # not history

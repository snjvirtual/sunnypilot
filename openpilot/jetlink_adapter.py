"""
Jetlink (https://github.com/zoompilot/jetlink, MIT, vendored in jetlink_repo/): the large driving models on a computer
on the comma's USB port. Every hook line in this fork calls Jetlink through here; Jetlink never imports openpilot.
manager imports this module and runs it as the gadget owner, so its top level imports the standard library only.
With the link off (JetlinkLink = 0, the default) every hook answers as if Jetlink were not there.
"""
import functools
import os

API = 4              # the jetlink.openpilot API this adapter is written to
OWNER = 'jetlinkd'   # manager's name for the gadget owner


def _adapter_class():
  from jetlink.openpilot.stock import Stock

  class Adapter(Stock):
    """Stock openpilot's paths; this fork's carControl/selfdriveState are the stock ones."""

    def action_function(self):
      """Stock's get_action_from_model, called the way sunnypilot's modeld_v2 calls its own: with a trailing blendful
      callback. The large model on the computer runs stock's action maths, which has no place for it, so it is dropped
      (Blendful acts on the on-device models only). Without this modeld_v2 raised TypeError right after a join."""
      stock_action = super().action_function()

      def get_action_from_model(model_output, prev_action, lat_action_t, long_action_t, v_ego, blendful=None):
        return stock_action(model_output, prev_action, lat_action_t, long_action_t, v_ego)

      return get_action_from_model

    def small_reset(self, small):
      """The small model's zero history for a hand-back. Its recurrent state swaps between two buffers after every frame (stock
      modeld's ModelState and modeld_v2's native bundles), so both are zeroed: Jetlink's own reset keeps the buffer that was the
      input when it was captured, and left the old history in place on half of the hand-backs."""
      keeper = getattr(small, 'adapter', small)
      pairs = getattr(keeper, 'state_pairs', None)
      if not pairs or not all(hasattr(keeper, name) for name in ('input_queues', 'outputs', 'packed_input')):
        return super().small_reset(small)
      from jetlink.openpilot.warp import reset_queues
      state = [queue for name, next_name in pairs.items() for queue in (keeper.input_queues[name], keeper.outputs[next_name])]
      return reset_queues(state, (keeper.packed_input,), getattr(small, 'prev_desire', None))

  return Adapter


def adapter():
  return _adapter_class()()


def owner_config():
  return _adapter_class().owner_config()


def main():
  _adapter_class().main()


def link_on() -> bool:
  """The Jetlink setting, read as a file, so it works with no jetlink at all."""
  prefix = os.environ.get('OPENPILOT_PREFIX', '')
  root = os.environ.get('PARAMS_ROOT') or ('/data/params' if os.path.isfile('/AGNOS') else
                                           os.path.expanduser(f'~/.comma{prefix}/params'))
  try:
    with open(os.path.join(root, os.environ.get('OPENPILOT_PREFIX', 'd'), 'JetlinkLink')) as f:
      return f.read().strip() not in ('', '0')
  except OSError:
    return False


def _cloudlog():
  from openpilot.common.swaglog import cloudlog
  return cloudlog


class _NoJetlink:
  """The hooks with no usable jetlink checkout: the link off on every one."""
  def __init__(self, why): self._why = why
  def should_run(self, started, params, CP): return False
  def status(self): return None
  def reason(self): return self._why if link_on() else None
  def prepare(self, chestnut): return False
  def attach(self, model, small_model, cam_w, cam_h): return model
  def handed_over(self, model): return False
  def state(self, model): return 'none'
  def shutdown_step(self, should_shutdown, reason=''): return should_shutdown
  def runtime(self): return None
  def swap_events(self, tick_s): return None


@functools.cache
def hooks():
  """What every hook line calls, one per process. Never raises."""
  try:
    from jetlink.openpilot.hooks import Hooks
    return Hooks(API, adapter, link_on=link_on, log=_cloudlog)
  except Exception as e:
    try:
      from jetlink.openpilot.hooks import Off
    except Exception:
      return _NoJetlink(f"jetlink is missing: {e}")
    return Off(str(e), link_on=link_on)


def should_run(started, params, CP) -> bool:
  return hooks().should_run(started, params, CP)

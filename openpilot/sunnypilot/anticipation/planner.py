"""
snjvirtual/sp: the longitudinal planner's side of radar anticipation and traffic lights.

The sources are optional modules in sunnypilot/anticipation/providers: the radar branch adds radar.py, the traffic-light
branch adds traffic_light.py. A source that isn't there is simply skipped, so either branch works alone and both merge
without touching this file.

Each provider returns a limits.Limit (a speed cap and/or an acceleration cap) and its mode from the settings. Here:
  * shadow (0): nothing acts, the limit is only logged;
  * caps (1): only the acceleration cap acts;
  * braking (2): the speed cap acts too (bounded by limits.COMFORT_DECEL).
And nothing acts unless openpilot controls the speed (engaged, openpilot longitudinal) and the gas is not pressed.
"""
import importlib
import math

from openpilot.sunnypilot.anticipation import limits, settings

PROVIDERS = ("radar", "traffic_light")
PROVIDER_PACKAGE = "openpilot.sunnypilot.anticipation.providers"
EXTRA_SERVICES = ["radarTracks", "trafficLightSP"]  # plannerd subscribes to these, never waiting for them


def load_providers(CP, CP_SP, names=PROVIDERS) -> list:
  out = []
  for name in names:
    module_name = f"{PROVIDER_PACKAGE}.{name}"
    try:
      module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
      if e.name == module_name:
        continue  # this branch doesn't have that source
      raise
    out.append(module.Provider(CP, CP_SP))
  return out


def allowed(limit: limits.Limit, mode: int) -> limits.Limit:
  """The part of a provider's limit its mode lets act."""
  if mode <= settings.MODE_SHADOW or not limit.any:
    return limits.NONE
  v_cap = limit.v_cap if mode >= settings.MODE_BRAKING else limits.NO_CAP
  return limits.Limit(limit.source, v_cap, limit.a_max, limit.reason)


class _Lead:
  def __init__(self, fields: dict):
    self.__dict__.update(fields)


class LeadOverride:
  """radarState as the MPC reads it (leadOne, leadTwo), with leadTwo replaced."""
  def __init__(self, radar_state, lead_two: dict):
    self.leadOne = radar_state.leadOne
    self.leadTwo = _Lead(lead_two)


class AnticipationPlanner:
  def __init__(self, CP, CP_SP, providers: list | None = None):
    self.CP = CP
    self.providers = load_providers(CP, CP_SP) if providers is None else providers
    self.limit = limits.NONE      # what acts on the plan now
    self.proposed = limits.NONE   # what the modes allow, active or not (logged)
    self.active = False

  def update(self, sm, now: float | None = None) -> limits.Limit:
    values = settings.cached(now=now)
    CS = sm['carState']
    v_ego = CS.vEgo
    asks = []
    for provider in self.providers:
      limit, mode = provider.update(sm, v_ego, values)
      asks.append(allowed(limit, mode))
    self.proposed = limits.combine(asks)
    cc = sm['carControl']
    in_control = bool(cc.enabled) and bool(self.CP.openpilotLongitudinalControl)
    self.active = in_control and not CS.gasPressed and not cc.cruiseControl.override and self.proposed.any
    self.limit = self.proposed if self.active else limits.NONE
    return self.limit

  def v_target(self, v_cruise: float) -> float:
    return min(v_cruise, self.limit.v_cap) if math.isfinite(self.limit.v_cap) else v_cruise

  def cap_accel(self, a_target: float) -> float:
    return min(a_target, self.limit.a_max) if math.isfinite(self.limit.a_max) else a_target

  def radar_state_for_mpc(self, radar_state, v_ego: float):
    """radarState for the MPC: as it is, unless a provider's extra lead (the radar's cut-in safety exception) is nearer
    than leadTwo while active; that lead then stands in for leadTwo (the MPC plans around the nearer of the two)."""
    if not self.active:
      return radar_state
    extra = None
    for provider in self.providers:
      lead = provider.extra_lead(v_ego) if hasattr(provider, "extra_lead") else None
      if lead is not None and (extra is None or lead["dRel"] < extra["dRel"]):
        extra = lead
    two = radar_state.leadTwo
    if extra is None or (two.present and two.dRel <= extra["dRel"]):
      return radar_state
    return LeadOverride(radar_state, extra)

  def fill(self, anticipation) -> None:
    """anticipation: longitudinalPlanSP.anticipation (builder)."""
    p = self.proposed
    anticipation.active = self.active
    anticipation.vCap = float(p.v_cap) if math.isfinite(p.v_cap) else 0.0
    anticipation.aMaxCapped = math.isfinite(p.a_max)
    anticipation.aMaxCap = float(p.a_max) if math.isfinite(p.a_max) else 0.0
    anticipation.source = p.source
    for provider in self.providers:
      provider.fill(anticipation)

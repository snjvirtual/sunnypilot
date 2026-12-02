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
STOP_GAP_FADE_V = 10.0  # m/s: the extra standstill gap is full at 0 and gone by 36 km/h
KICK_NO_BRAKE = -0.1    # m/s^2: the start kick never overrides a plan that asks to brake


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
    self.in_control = False
    self.values = settings.defaults()
    self.gap_offset = 0.0         # the last lead_gap_offset() (logged)

  def update(self, sm, now: float | None = None) -> limits.Limit:
    values = settings.cached(now=now)
    self.values = values
    CS = sm['carState']
    v_ego = CS.vEgo
    asks = []
    for provider in self.providers:
      limit, mode = provider.update(sm, v_ego, values)
      asks.append(allowed(limit, mode))
    self.proposed = limits.combine(asks)
    cc = sm['carControl']
    in_control = bool(cc.enabled) and bool(self.CP.openpilotLongitudinalControl)
    self.in_control = in_control
    self.active = in_control and not CS.gasPressed and not cc.cruiseControl.override and self.proposed.any
    self.limit = self.proposed if self.active else limits.NONE
    return self.limit

  @property
  def go_active(self) -> bool:
    """A provider's faster pull-away acts now (the radar sees the stopped lead pulling away)."""
    return self.in_control and any(getattr(p, "go_acting", False) for p in self.providers)

  def lead_gap_offset(self, v_ego: float) -> float:
    """Metres for LongitudinalMpc.lead_gap_offset: during a pull-away the provider's relief (> 0: start before the full
    standing gap has opened), otherwise minus the extra standstill gap, faded out by STOP_GAP_FADE_V."""
    offset = 0.0
    if self.in_control:
      fade = min(max(1.0 - v_ego / STOP_GAP_FADE_V, 0.0), 1.0)
      offset = -float(self.values.get("stop_gap_extra", 0)) * fade
      if self.go_active:
        # blend from the full relief at a standstill to the normal offset at the window's end speed, so ending the
        # window never makes the gap planner brake for a gap it suddenly finds too short
        p = next(p for p in self.providers if getattr(p, "go_acting", False))
        w = min(max(v_ego / getattr(p, "go_end_v", 3.0), 0.0), 1.0)
        offset = (1.0 - w) * getattr(p, "go_relief", 0.0) + w * offset
    self.gap_offset = offset
    return offset

  def start_kick(self, a_target: float, should_stop: bool, v_ego: float) -> tuple[float, bool]:
    """(a_target, should_stop) after the pull-away start kick: while a provider's pull-away acts and the car is still
    below its kick speed, at least its kick acceleration and no stop, provided nothing in the plan asks to brake
    (a_target above KICK_NO_BRAKE) and the provider allows it (gap and lead speed checks)."""
    if not self.go_active or a_target < KICK_NO_BRAKE or math.isfinite(self.limit.a_max):
      return a_target, should_stop  # no pull-away, the plan brakes, or caution caps acceleration
    for p in self.providers:
      kick = p.start_kick(v_ego) if getattr(p, "go_acting", False) and hasattr(p, "start_kick") else None
      if kick is not None:
        return max(a_target, kick), False
    return a_target, should_stop

  def filter_candidates(self, candidates: list, e2e_source) -> list:
    """The planner's (accel, source, should_stop) candidates. During a pull-away the driving model's own candidate is
    left out: its slow ramp (and its shouldStop, released later than the radar sees the lead go) would otherwise win
    the minimum. The gap planner (MPC) still plans around the lead."""
    if not self.go_active:
      return candidates
    kept = [c for c in candidates if c[1] != e2e_source]
    return kept or candidates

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
    anticipation.radar.gapOffset = float(self.gap_offset)

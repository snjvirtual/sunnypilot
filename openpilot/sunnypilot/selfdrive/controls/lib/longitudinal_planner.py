"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

from openpilot.cereal import messaging, custom
from opendbc.car import structs
from openpilot.common.constants import CV
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_alerts_helper import E2EAlertsHelper
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.curve_learning import CurveLearner
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.smart_cruise_control import SmartCruiseControl
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import SpeedLimitAssist
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver
from openpilot.sunnypilot.selfdrive.controls.lib.stop_hold import StopHold
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.models.helpers import get_active_bundle
from openpilot.sunnypilot.anticipation.planner import AnticipationPlanner

LongitudinalPlanSource = custom.LongitudinalPlanSP.LongitudinalPlanSource
CURVE_SETTINGS_REFRESH_S = 5.0


class NoCurveSpeed:
  def reset(self):
    pass

  def update(self, model, roll) -> float:
    return 0.0


class LongitudinalPlannerSP:
  dt: float

  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP, mpc):
    self.events_sp = EventsSP()
    self.resolver = SpeedLimitResolver()
    self.scc = SmartCruiseControl()
    self.resolver = SpeedLimitResolver()
    self.sla = SpeedLimitAssist(CP, CP_SP)
    self.generation = int(model_bundle.generation) if (model_bundle := get_active_bundle()) else None
    self.source = LongitudinalPlanSource.cruise
    self.e2e_alerts_helper = E2EAlertsHelper()
    self.openpilot_longitudinal = CP.openpilotLongitudinalControl
    self.anticipation = AnticipationPlanner(CP, CP_SP)  # snjvirtual/sp: radar anticipation, traffic lights

    self.output_v_target = 0.
    self.output_a_target = 0.
    self.stop_hold = StopHold()
    self._slow_in, self._slow_in_read = c3xl_settings.curve_slow_in_s(), time.monotonic()
    self.curve_learner = CurveLearner()  # snjvirtual C3XL: the curve speed this car's steering holds (curve_learning.py)

  # LongitudinalPlanner assigns this once a frame: a release shorter than the debounce keeps the stop
  @property
  def output_should_stop(self) -> bool:
    return self.stop_hold.should_stop

  @output_should_stop.setter
  def output_should_stop(self, should_stop: bool) -> None:
    self.stop_hold.update(should_stop)

  def update_targets(self, sm: messaging.SubMaster, v_ego: float, a_ego: float, v_cruise: float) -> tuple[float, float]:
    CS = sm['carState']
    v_cruise_cluster_kph = min(CS.vCruiseCluster, V_CRUISE_MAX)
    v_cruise_cluster = v_cruise_cluster_kph * CV.KPH_TO_MS

    long_enabled = sm['carControl'].enabled
    long_override = sm['carControl'].cruiseControl.override

    # Smart Cruise Control
    self.scc.update(sm, long_enabled, long_override, v_ego, a_ego, v_cruise)

    # Speed Limit Resolver
    self.resolver.update(v_ego, sm)

    # Speed Limit Assist
    has_speed_limit = self.resolver.speed_limit_valid or self.resolver.speed_limit_last_valid
    # snjvirtual C3XL: a limit the navigation route gives (on the route) changes the speed without a confirmation press
    self.sla.route_confirmed = self.resolver.source == custom.LongitudinalPlanSP.SpeedLimit.Source.map and \
                               self.resolver.map_source == "route"
    self.sla.update(long_enabled, long_override, v_ego, a_ego, v_cruise_cluster, self.resolver.speed_limit,
                    self.resolver.speed_limit_final_last, has_speed_limit, self.resolver.distance, self.events_sp)

    # snjvirtual/sp: a stop-point speed cap from radar anticipation / traffic lights (none unless enabled and engaged)
    self.anticipation.update(sm)

    targets = {
      LongitudinalPlanSource.cruise: (v_cruise, a_ego),
      LongitudinalPlanSource.sccVision: (self.scc.vision.output_v_target, self.scc.vision.output_a_target),
      LongitudinalPlanSource.sccMap: (self.scc.map.output_v_target, self.scc.map.output_a_target),
      LongitudinalPlanSource.speedLimitAssist: (self.sla.output_v_target, self.sla.output_a_target),
      LongitudinalPlanSource.anticipation: (self.anticipation.v_target(v_cruise), a_ego),
    }

    self.source = min(targets, key=lambda k: targets[k][0])
    self.output_v_target, self.output_a_target = targets[self.source]
    return self.output_v_target, self.output_a_target

  def _update_curve_speed(self) -> None:
    # with Smart Cruise Control vision on, curve slowdown is its job, not upstream's e2e curve offset
    scc_curves = self.scc.vision.enabled and self.openpilot_longitudinal
    if scc_curves != isinstance(self.curve_speed, NoCurveSpeed):
      self.curve_speed = NoCurveSpeed() if scc_curves else CurveSpeed(self.dt)

  def _update_curve_learning(self, sm: messaging.SubMaster) -> None:
    """snjvirtual C3XL: judge each curve openpilot steers through (gyro vs request, torque limit, driver), and hand the learned
    sideways acceleration to the vision curve speed (navd reads it from its file for the route's curves)."""
    try:
      cs, cc, ctrl = sm['carState'], sm['carControl'], sm['controlsState']
      v = float(cs.vEgo)
      gyro = sm['deviceMotion'].angularVelocityDevice if 'deviceMotion' in sm.data else None
      measured = -float(gyro.z) * v if gyro is not None and gyro.valid and sm.alive['deviceMotion'] else None  # z points down
      lcs = ctrl.lateralControlState
      saturated = bool(getattr(getattr(lcs, lcs.which()), 'saturated', False))
      self.curve_learner.update(sm.logMonoTime['modelV2'] * 1e-9, bool(cc.latActive), v, float(ctrl.desiredCurvature) * v * v, measured,
                                saturated, bool(cs.steeringPressed))
    except Exception:
      pass
    self.scc.vision.a_lat_max = self.curve_learner.a_lat
    self.scc.vision.slow_in_s = self._curve_slow_in()

  def _curve_slow_in(self) -> float:
    """Settings > Steering > Curve Slow-In (s), read again every few seconds."""
    now = time.monotonic()
    if now - self._slow_in_read >= CURVE_SETTINGS_REFRESH_S:
      self._slow_in, self._slow_in_read = c3xl_settings.curve_slow_in_s(), now
    return self._slow_in

  def radar_state_anticipation(self, sm: messaging.SubMaster):
    """snjvirtual/sp: radarState for the MPC, with the radar's cut-in safety exception as leadTwo when it applies. Also
    sets the MPC's lead-gap offset (extra standstill gap, faster pull-away)."""
    v_ego = sm['carState'].vEgo
    self.mpc.lead_gap_offset = self.anticipation.lead_gap_offset(v_ego)
    return self.anticipation.radar_state_for_mpc(sm['radarState'], v_ego)

  def start_kick_anticipation(self, a_target: float, should_stop: bool, v_ego: float) -> tuple[float, bool]:
    """snjvirtual/sp: during a faster pull-away, until the car rolls, a firm start request instead of the planner's slow
    ramp (the car only leaves its standstill hold at about 0.4 m/s^2)."""
    return self.anticipation.start_kick(a_target, should_stop, v_ego)

  def candidates_anticipation(self, candidates: list, e2e_source) -> list:
    """snjvirtual/sp: during a faster pull-away the driving model's slower candidate is left out."""
    return self.anticipation.filter_candidates(candidates, e2e_source)

  def cap_accel_anticipation(self, a_target: float) -> float:
    """snjvirtual/sp: the acceleration cap of radar anticipation / traffic lights (caution: 0), else a_target."""
    return self.anticipation.cap_accel(a_target)

  def update(self, sm: messaging.SubMaster) -> None:
    self._update_curve_speed()
    self._update_curve_learning(sm)

    self.events_sp.clear()
    self.e2e_alerts_helper.update(sm, self.events_sp)

  def publish_longitudinal_plan_sp(self, sm: messaging.SubMaster, pm: messaging.PubMaster) -> None:
    plan_sp_send = messaging.new_message('longitudinalPlanSP')

    plan_sp_send.valid = sm.all_checks(service_list=['carState', 'controlsState'])

    longitudinalPlanSP = plan_sp_send.longitudinalPlanSP
    longitudinalPlanSP.longitudinalPlanSource = self.source
    longitudinalPlanSP.vTarget = float(self.output_v_target)
    longitudinalPlanSP.aTarget = float(self.output_a_target)
    longitudinalPlanSP.events = self.events_sp.to_msg()

    # Smart Cruise Control
    smartCruiseControl = longitudinalPlanSP.smartCruiseControl
    # Vision Control
    sccVision = smartCruiseControl.vision
    sccVision.state = self.scc.vision.state
    sccVision.vTarget = float(self.scc.vision.output_v_target)
    sccVision.aTarget = float(self.scc.vision.output_a_target)
    sccVision.currentLateralAccel = float(self.scc.vision.current_lat_acc)
    sccVision.maxPredictedLateralAccel = float(self.scc.vision.max_pred_lat_acc)
    sccVision.enabled = self.scc.vision.is_enabled
    sccVision.active = self.scc.vision.is_active
    # Map Control
    sccMap = smartCruiseControl.map
    sccMap.state = self.scc.map.state
    sccMap.vTarget = float(self.scc.map.output_v_target)
    sccMap.aTarget = float(self.scc.map.output_a_target)
    sccMap.enabled = self.scc.map.is_enabled
    sccMap.active = self.scc.map.is_active

    # Speed Limit
    speedLimit = longitudinalPlanSP.speedLimit
    resolver = speedLimit.resolver
    resolver.speedLimit = float(self.resolver.speed_limit)
    resolver.speedLimitLast = float(self.resolver.speed_limit_last)
    resolver.speedLimitFinal = float(self.resolver.speed_limit_final)
    resolver.speedLimitFinalLast = float(self.resolver.speed_limit_final_last)
    resolver.speedLimitValid = self.resolver.speed_limit_valid
    resolver.speedLimitLastValid = self.resolver.speed_limit_last_valid
    resolver.speedLimitOffset = float(self.resolver.speed_limit_offset)
    resolver.distToSpeedLimit = float(self.resolver.distance)
    resolver.source = self.resolver.source
    assist = speedLimit.assist
    assist.state = self.sla.state
    assist.enabled = self.sla.is_enabled
    assist.active = self.sla.is_active
    assist.vTarget = float(self.sla.output_v_target)
    assist.aTarget = float(self.sla.output_a_target)

    # E2E Alerts
    e2eAlerts = longitudinalPlanSP.e2eAlerts
    e2eAlerts.greenLightAlert = self.e2e_alerts_helper.green_light_alert
    e2eAlerts.leadDepartAlert = self.e2e_alerts_helper.lead_depart_alert

    # snjvirtual/sp: radar anticipation / traffic lights, also what they would have done in shadow mode
    self.anticipation.fill(longitudinalPlanSP.anticipation)

    pm.send('longitudinalPlanSP', plan_sp_send)

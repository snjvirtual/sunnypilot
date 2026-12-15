"""
snjvirtual/sp: sources of anticipation limits, loaded by sunnypilot/anticipation/planner.py when present.

A provider module defines `Provider(CP, CP_SP)` with
  update(sm, v_ego, settings) -> (limits.Limit, mode)   called at 20 Hz by plannerd with its SubMaster
  fill(anticipation)                                    fills its part of longitudinalPlanSP.anticipation
"""

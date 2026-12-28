#!/usr/bin/env python3
"""
snjvirtual/sunnypilot C3XL: driver monitoring off, as on Mr-One's C3XL branch: no driver camera, no wheel-touch nags.

Mr-One switches dmonitoringmodeld off, so dmonitoringd never publishes, and selfdrived reads the default
driverMonitoringState (no alert, no lockout); it then comments out selfdrived's commIssue / processNotRunning
checks, which would otherwise fire for the missing service. Here the same result is reached without touching
selfdrived's checks: on a C3XL neither dmonitoringmodeld nor dmonitoringd runs, and this process publishes, at their
20 Hz:
- driverMonitoringState: never an alert, never a lockout, never a forced deceleration
- driverStateV2: no face (zeros, every list filled), for the UI's driver icon
So every other communication and process check in selfdrived stays as upstream has it.
"""
DM_HZ = 20.0


def fill_monitoring_state(msg) -> None:
  dm = msg.driverMonitoringState
  dm.lockout = False
  dm.alwaysOn = False
  dm.alwaysOnLockout = False
  dm.noResponseForceDecel = False
  dm.alertLevel = "none"
  dm.activePolicy = "wheeltouch"  # the UI shows the driver icon faded (inactive)
  dm.isRHD = False
  dm.visionPolicyState.awarenessPercent = 100
  dm.wheeltouchPolicyState.awarenessPercent = 100


def fill_no_face(msg, frame_id: int) -> None:
  ds = msg.driverStateV2
  ds.frameId = frame_id
  for side in (ds.leftDriverData, ds.rightDriverData):
    side.faceOrientation = [0.0, 0.0, 0.0]
    side.facePosition = [0.0, 0.0]
    side.faceOrientationStd = [1.0, 1.0, 1.0]
    side.facePositionStd = [1.0, 1.0]
    side.faceProb = 0.0
  ds.wheelOnRightProb = 0.0


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.realtime import Ratekeeper

  pm = messaging.PubMaster(["driverMonitoringState", "driverStateV2"])
  rk = Ratekeeper(DM_HZ, print_delay_threshold=None)
  frame_id = 0
  while True:
    msg = messaging.new_message("driverStateV2", valid=True)
    fill_no_face(msg, frame_id)
    pm.send("driverStateV2", msg)
    msg = messaging.new_message("driverMonitoringState", valid=True)
    fill_monitoring_state(msg)
    pm.send("driverMonitoringState", msg)
    frame_id += 1
    rk.keep_time()


if __name__ == "__main__":
  main()

"""
snjvirtual/sp: the comma camera's speed limit (speedVisionSP, from cristianku/openpilot's speedvisiond) as the fallback
of the car's own speed limit, so the resolver's "car" source works with the camera when the car reports none.
No openpilot imports here, so it can be unit-tested anywhere.
"""

VISION_SERVICE = "speedVisionSP"


def car_or_vision_speed_limit(sm: object) -> float:
  """snjvirtual/sp: the car's speed limit (m/s) when it reports one, else the limit the speed-limits networks read on the
  comma road camera (speedVisionSP, cristianku/openpilot), so every policy that uses the car source works with the camera.

  The vision value is used only while speedvisiond is publishing (seen, alive, valid): a stopped daemon leaves 0, not a
  stale limit. speedVisionSP.speedLimit is 0 whenever the networks are not sure."""
  car = sm['carStateSP'].speedLimit
  if car > 0.:
    return car
  service = VISION_SERVICE
  if service in sm.data and sm.seen[service] and sm.alive[service] and sm.valid[service]:
    return max(0., float(sm[service].speedLimit))
  return 0.

import time


def latest_gps_source(sm) -> str | None:
  """The service with the freshest usable GPS fix, or None."""
  now = time.monotonic()
  # snjvirtual/sunnypilot: also the fused gpsLocationSP (onroad) when subscribed
  sources = [s for s in ('gpsLocationSP', 'gpsLocation', 'gpsLocationExternal')
             if s in sm.data and sm.valid[s] and sm[s].hasFix and 0 <= now - sm.recv_time[s] < 2]
  return max(sources, key=lambda s: sm.logMonoTime[s]) if sources else None

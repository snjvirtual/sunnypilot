import datetime
from pathlib import Path

MIN_DATE = datetime.datetime(year=2025, month=2, day=21)
MAX_DATE = datetime.datetime(year=2035, month=1, day=1)

def min_date():
  # on systemd systems, the default time is the systemd build time
  systemd_path = Path("/lib/systemd/systemd")
  if systemd_path.exists():
    d = datetime.datetime.fromtimestamp(systemd_path.stat().st_mtime)
    return max(MIN_DATE, d + datetime.timedelta(days=1))
  return MIN_DATE

def system_time_valid():
  return min_date() < datetime.datetime.now() < MAX_DATE


# snjvirtual/sunnypilot: this board has no battery-backed clock. At boot launch_env.sh sets a seed date (or the last
# time saved below), which looks "valid" but can be weeks off: told to the u-blox as accurate, it searched the sky for
# the wrong date and never got a fix. Only these three make the clock trustworthy enough for the receiver.
NTP_SYNCED_FLAG = Path("/run/systemd/timesync/synchronized")  # systemd-timesyncd, after an NTP sync
GPS_TIME_FLAG = Path("/dev/shm/gps_time_set")  # timed, after setting the clock from a GPS fix (this boot)
HTTP_TIME_FLAG = Path("/dev/shm/http_time_set")  # timed, after setting the clock from web servers (NTP didn't work)
LAST_TIME_FILE = Path("/data/params_extra/LastKnownTime")  # unix seconds; launch_env.sh restores it at boot


def system_time_trusted() -> bool:
  return system_time_valid() and (NTP_SYNCED_FLAG.exists() or GPS_TIME_FLAG.exists() or HTTP_TIME_FLAG.exists())


def send_when_trusted(send, already_sent: bool, trusted=None, log=None) -> bool:
  """Call send() (which hands the time to a device) once the clock is trusted, at most once successfully. Boot-time
  daemons start before NTP/web/GPS have set the clock. True when the device has the time; a failed send is retried."""
  if already_sent:
    return True
  if not (trusted or system_time_trusted)():
    return False
  try:
    return bool(send())
  except Exception:
    if log is not None:
      log.exception("failed to send time")
    return False

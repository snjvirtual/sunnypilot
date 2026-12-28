"""snjvirtual/sunnypilot: the time from the internet when NTP doesn't work (hotspots often block UDP 123).

The C3XL has no battery-backed clock, so after every boot the clock is a seed date or the last saved time. Normally
systemd-timesyncd fixes it by NTP; if that never happens, timed asks a few well-known web servers for the HTTP "Date"
header instead (accurate to about a second, plenty for the u-blox, which is told +-30 s).

Trust: first an HTTPS request with certificate checking. A seeded clock can be earlier than a new certificate's start
date, so that may fail; then plain HTTP from several hosts, of which two must agree within AGREE_S seconds, and the
result can only move the clock FORWARD (the seed is always earlier than the real time), so a hotspot's fake answer can't
replay old certificates by setting the clock back.
"""
import datetime
import email.utils
import time
from collections.abc import Callable

import requests

from openpilot.common.swaglog import cloudlog
from openpilot.common.time_helpers import HTTP_TIME_FLAG, MAX_DATE, min_date, system_time_trusted

HTTPS_URLS = ("https://www.google.com/generate_204", "https://cp.cloudflare.com/generate_204", "https://www.apple.com/")
HTTP_URLS = ("http://connectivitycheck.gstatic.com/generate_204", "http://cp.cloudflare.com/generate_204",
             "http://captive.apple.com/", "http://www.msftconnecttest.com/connecttest.txt")
AGREE_S = 5.0
TIMEOUT_S = 4.0


def utcnow() -> datetime.datetime:
  return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def date_header(url: str, verify: bool, get: Callable = requests.head) -> datetime.datetime | None:
  """The server's clock (naive UTC) from one request, corrected by half the round trip; None on any failure."""
  start = time.monotonic()
  try:
    r = get(url, timeout=TIMEOUT_S, allow_redirects=False, verify=verify)
    header = r.headers.get("Date")
    if not header:
      return None
    server = email.utils.parsedate_to_datetime(header)
  except (requests.RequestException, OSError, TypeError, ValueError):
    return None
  if server.tzinfo is not None:
    server = server.astimezone(datetime.UTC).replace(tzinfo=None)
  return server + datetime.timedelta(seconds=(time.monotonic() - start) / 2)


def in_range(t: datetime.datetime) -> bool:
  return min_date() < t < MAX_DATE


def fetch_time(get: Callable = requests.head, now: Callable = utcnow) -> tuple[datetime.datetime, str] | None:
  """(time, how) or None. how: "https" (certificate checked) or "http" (two hosts agreed, forward only)."""
  for url in HTTPS_URLS:
    t = date_header(url, True, get)
    if t is not None and in_range(t):
      return t, "https"
  seen: list[datetime.datetime] = []
  for url in HTTP_URLS:
    t = date_header(url, False, get)
    if t is None or not in_range(t):
      continue
    if any(abs((t - other).total_seconds()) <= AGREE_S for other in seen):
      if t > now() - datetime.timedelta(seconds=2):  # forward only
        return t, "http"
      return None
    seen.append(t)
  return None


FIRST_TRY_S = 30  # give systemd-timesyncd (NTP) a head start after boot
MAX_RETRY_S = 600


def http_time_loop(apply: Callable, fetch: Callable = fetch_time, sleep: Callable = time.sleep,
                   trusted: Callable = system_time_trusted, rounds: int | None = None) -> None:
  """Run by timed: no NTP (hotspot) and no GPS fix yet: take the time from web servers as soon as there is internet.
  A clock that is trusted (NTP, GPS or this) is left alone; retries back off to every 10 minutes.
  apply(new_time) sets the system clock (timed.set_time)."""
  delay = FIRST_TRY_S
  n = 0
  while rounds is None or n < rounds:
    n += 1
    sleep(delay)
    if trusted():
      delay = 60
      continue
    got = fetch()
    if got is None:
      delay = min(delay * 2, MAX_RETRY_S)
      continue
    new_time, how = got
    cloudlog.warning(f"timed: clock set from the internet ({how}): {new_time}")
    apply(new_time)
    try:
      HTTP_TIME_FLAG.touch()
    except OSError:
      pass
    delay = 60

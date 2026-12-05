#!/usr/bin/env python3
# ruff: noqa: TID251  (the month is the wall-clock month, in UTC like Mapbox's Statistics page)
"""
snjvirtual/sp: a monthly request counter for each Mapbox service this device uses, and a limit for each: at its limit the device stops asking
that service until the month changes. Mapbox itself never stops: it emails when a threshold is crossed and then bills, so this is the device's
own brake. The default limits are the upper alert thresholds set in the Mapbox console (Settings > Usage notifications).

- Several processes use Mapbox (navd, mapbox_map, maptiled, mapbox_speed, nav_local) and share one file, /data/params_extra/MapboxUsage.json
  (outside the install: it survives updates), updated under a file lock. A process keeps its own requests and adds them to the file every
  FLUSH_EVERY requests or FLUSH_S seconds (and when it exits), so the file isn't written for every request; near a limit it is every request.
- Every request that is sent is counted, failed or not (Mapbox may bill some failures; counting them stops the device early, never late).
  The request is counted before it is sent, so a crash can't lose it.
- The month follows the clock in UTC and only ever moves forward: a clock that is wrong and behind never resets the counts, and a clock
  that is not set yet (before MIN_VALID_UNIX) is ignored.
- At the Static Tiles limit the full-screen map switches to OpenStreetMap until the next month (tile_sources.effective_source: maptiled
  fetches it and the screen shows it, both reading these counts); the other services just stop.
- Limits can be changed in /data/params_extra/MapboxLimits.json, {"static_images": 50000, "geocoding": null}: a number is the limit (0 stops
  the service), null removes it. The counts already used this month can be set too: python -m openpilot.sunnypilot.navd.mapbox_usage
  This counts what THIS device sent. A token also used elsewhere (a phone, another app) adds to Mapbox's own count.
"""
import atexit
import fcntl
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR

# service key: (name in the Mapbox console, default limit per month = the upper threshold of its usage notification)
SERVICES: dict[str, tuple[str, int]] = {
  "static_images": ("Static Images API", 40_000),     # the route panel picture (mapbox_map)
  "static_tiles": ("Static Tiles API", 180_000),      # the full-screen map (maptiled), one tile = one request
  "directions": ("Directions API", 80_000),           # routes and re-routes (navd)
  "map_matching": ("Map Matching API", 80_000),       # the speed limit of the road (mapbox_speed)
  "geocoding": ("Temporary Geocoding API", 80_000),   # an address from a shared link (nav_local)
}
SHORT = {"static_images": "panel pictures", "static_tiles": "map tiles", "directions": "routes", "map_matching": "speed limits",
         "geocoding": "address lookups"}

USAGE_FILE_NAME = "MapboxUsage.json"
LIMITS_FILE_NAME = "MapboxLimits.json"
FLUSH_EVERY = 20       # requests
FLUSH_S = 30.0         # seconds
NEAR_MARGIN = 400      # requests: this close to a limit every request is decided under the file lock, on everyone's counts
LIMITS_RELOAD_S = 30.0
MIN_VALID_UNIX = 1_767_225_600  # 2026-01-01: a clock before this has not been set yet
BLOCKED_CACHE_S = 3.0
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def month_of(unix: float) -> str:
  t = time.gmtime(unix)
  return f"{t.tm_year:04d}-{t.tm_mon:02d}"


def month_name(month: str) -> str:
  return MONTHS[int(month[5:7]) - 1]


def next_month(month: str) -> str:
  year, mon = int(month[:4]), int(month[5:7])
  return f"{year + (mon == 12):04d}-{mon % 12 + 1:02d}"


def _clean_counts(raw) -> dict[str, int]:
  out: dict[str, int] = {}
  if isinstance(raw, dict):
    for key in SERVICES:
      value = raw.get(key)
      if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        out[key] = value
  return out


def read_usage(path: Path | None = None) -> tuple[str | None, dict[str, int]]:
  """(month 'YYYY-MM', counts) as last saved; (None, {}) when there is no usable file."""
  try:
    data = json.loads((path or EXTRA_PARAMS_DIR / USAGE_FILE_NAME).read_text(encoding="utf-8"))
    month = data.get("month")
    if isinstance(month, str) and len(month) == 7 and month[:4].isdigit() and month[4] == "-" and month[5:].isdigit() and \
       1 <= int(month[5:]) <= 12:
      return month, _clean_counts(data.get("counts"))
  except (OSError, ValueError, AttributeError):
    pass
  return None, {}


def read_limits(path: Path | None = None) -> dict[str, int | None]:
  """The limit of each service: the default, or the file's number (None = no limit). Bad entries are ignored."""
  limits: dict[str, int | None] = {key: default for key, (_, default) in SERVICES.items()}
  try:
    data = json.loads((path or EXTRA_PARAMS_DIR / LIMITS_FILE_NAME).read_text(encoding="utf-8"))
    if isinstance(data, dict):
      for key in SERVICES:
        if key in data:
          value = data[key]
          if value is None:
            limits[key] = None
          elif isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            limits[key] = value
  except (OSError, ValueError):
    pass
  return limits


def summary(month: str | None, counts: dict[str, int], limits: dict[str, int | None]) -> str:
  """One line for the destination page: what was used this month, and which services have stopped until the next one."""
  if month is None:
    return "Mapbox use this month: not counted yet."
  parts, stopped = [], []
  for key, (name, _) in SERVICES.items():
    used, limit = counts.get(key, 0), limits.get(key)
    parts.append(f"{SHORT[key]} {used:,}/{'no limit' if limit is None else f'{limit:,}'}")
    if limit is not None and used >= limit:
      stopped.append(name)
  text = f"Mapbox use in {month_name(month)}: " + ", ".join(parts) + "."
  if stopped:
    text += f" STOPPED until {month_name(next_month(month))} 1 (UTC): " + ", ".join(stopped) + "."
  return text


class UsageMeter:
  """The counter of one process. `reserve(service)` counts one request and says whether it may be sent."""

  def __init__(self, path: Path | None = None, limits_path: Path | None = None, clock: Callable[[], float] = time.time,
               mono: Callable[[], float] = time.monotonic, flush_every: int = FLUSH_EVERY, flush_s: float = FLUSH_S,
               log: Callable[[str], None] | None = None):
    self.path = path or EXTRA_PARAMS_DIR / USAGE_FILE_NAME
    self.limits_path = limits_path or EXTRA_PARAMS_DIR / LIMITS_FILE_NAME
    self.clock, self.mono = clock, mono
    self.flush_every, self.flush_s = flush_every, flush_s
    self.log = log
    self.month: str | None = None
    self.counts: dict[str, int] = {}    # as of the last sync with the file (every process's requests)
    self.pending: dict[str, int] = {}   # this process's requests the file doesn't have yet
    self._limits: dict[str, int | None] = {}
    self._limits_at = -1e9
    self._last_sync = -1e9
    self._announced: set[tuple[str | None, str]] = set()
    self._lock = threading.Lock()  # nav_local serves from several threads

  # ---- month and limits
  def _roll(self) -> None:
    """Follow the clock's month forward (never back, never from an unset clock); a new month starts every count at zero."""
    now = self.clock()
    if now < MIN_VALID_UNIX:
      if self.month is None:
        self.month = month_of(now)
      return
    current = month_of(now)
    if self.month is None or current > self.month:
      self.month, self.counts, self.pending = current, {}, {}
      self._announced.clear()

  def limit(self, service: str) -> int | None:
    if self.mono() - self._limits_at >= LIMITS_RELOAD_S:
      self._limits, self._limits_at = read_limits(self.limits_path), self.mono()
    return self._limits[service]

  def used(self, service: str) -> int:
    with self._lock:
      self._ensure_loaded()
      return self.counts.get(service, 0) + self.pending.get(service, 0)

  def _ensure_loaded(self) -> None:
    if self.month is None:
      self._sync()
    self._roll()

  # ---- the file
  def _sync(self, override: dict[str, int] | None = None, take: tuple[str, int, int | None] | None = None) -> bool | None:
    """Add this process's requests to the file and take over everyone's counts. Under the file lock; a file that can't be
    written leaves the requests pending (they still count here). `override` sets those services' counts outright (set_values).
    `take` = (service, n, limit) also decides, under the same lock and on everyone's counts, whether n more requests fit: True (and
    they are counted) or False; None when the file couldn't be used and the caller must decide on what it knows."""
    self._last_sync = self.mono()
    accepted = None
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      lock_file = open(self.path.with_suffix(".lock"), "a")
    except OSError:
      self._roll()
      return None
    try:
      fcntl.flock(lock_file, fcntl.LOCK_EX)
      file_month, file_counts = read_usage(self.path)
      self._roll()
      if file_month is not None and (self.month is None or file_month > self.month):
        # another process (or an earlier run) is in a later month, or this clock is behind: follow it; the requests waiting here were
        # made just now, so they count in that month
        self.month, self._announced = file_month, set()
        saved = dict(file_counts)
      elif file_month == self.month:
        saved = dict(file_counts)
      else:
        saved = {}  # the file is from an earlier month, or there is none: this month starts here
      if take is not None:
        service, n, limit = take
        if limit is not None and saved.get(service, 0) + self.pending.get(service, 0) + n > limit:
          accepted = False
        else:
          self.pending[service] = self.pending.get(service, 0) + n
          accepted = True
      merged = dict(saved)
      for key, count in self.pending.items():
        merged[key] = merged.get(key, 0) + count
      if override:
        merged.update(override)
      if self.month is not None and (self.pending or override):  # nothing to add: nothing to write
        tmp = self.path.with_suffix(".tmp")
        try:
          with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"month": self.month, "counts": merged, "updated": int(self.clock())}, f)
            f.flush()
            os.fsync(f.fileno())
          os.replace(tmp, self.path)
        except OSError:
          self.counts = saved  # not written: the requests stay pending, and still count here
          return accepted
      self.counts, self.pending = merged, {}
    except OSError:
      pass
    finally:
      lock_file.close()
    return accepted

  def flush(self) -> None:
    with self._lock:
      if self.pending:
        self._sync()

  # ---- the question every request asks
  def reserve(self, service: str, n: int = 1) -> bool:
    """Count n requests of `service` and return True, or return False (counting nothing) when that would pass its limit."""
    limit = self.limit(service)
    with self._lock:
      self._ensure_loaded()
      used = self.counts.get(service, 0) + self.pending.get(service, 0)
      if limit is not None and limit - used - n <= NEAR_MARGIN:
        decided = self._sync(take=(service, n, limit))  # close to the limit: decided on everyone's counts, under the file lock
        if decided is not None:
          if not decided:
            self._announce(service, self.counts.get(service, 0) + self.pending.get(service, 0), limit)
          return decided
      if limit is not None and used + n > limit:
        self._announce(service, used, limit)
        return False
      self.pending[service] = self.pending.get(service, 0) + n
      if sum(self.pending.values()) >= self.flush_every or self.mono() - self._last_sync >= self.flush_s:
        self._sync()
    return True

  def blocked(self, service: str) -> bool:
    """True when the service is at its limit this month (it would refuse the next request)."""
    limit = self.limit(service)
    return limit is not None and self.used(service) >= limit

  def reason(self, service: str) -> str:
    """For a status line: why the service isn't asked, and when it is again."""
    name, _ = SERVICES[service]
    limit, used = self.limit(service), self.used(service)
    month = self.month or month_of(self.clock())
    return f"{name}: {used:,} of {limit:,} requests used this month, resumes {month_name(next_month(month))} 1 (UTC)"

  def _announce(self, service: str, used: int, limit: int) -> None:
    """Once per service and month: say in the log that the service has stopped."""
    mark = (self.month, service)
    if mark in self._announced:
      return
    self._announced.add(mark)
    if self.log is not None:
      name, _ = SERVICES[service]
      self.log(f"mapbox_usage: {name} stopped for the month at {used:,} of {limit:,} requests")

  def describe(self) -> str:
    with self._lock:
      self._ensure_loaded()
      counts = {key: self.counts.get(key, 0) + self.pending.get(key, 0) for key in SERVICES}
    return summary(self.month, counts, {key: self.limit(key) for key in SERVICES})


_blocked_cache: dict[str, tuple[float, bool]] = {}


def file_blocked(service: str, clock: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic) -> bool:
  """Whether the saved counts say `service` is at its limit this month. For a process that only looks (the map screen picks its source
  with it): it reads the files at most every BLOCKED_CACHE_S seconds. Counts of an earlier month don't count."""
  key = f"{EXTRA_PARAMS_DIR}/{service}"
  now = mono()
  hit = _blocked_cache.get(key)
  if hit is not None and now - hit[0] < BLOCKED_CACHE_S:
    return hit[1]
  month, counts = read_usage()
  limit = read_limits().get(service)
  blocked = False
  if limit is not None and month is not None:
    today = clock()
    old = today >= MIN_VALID_UNIX and month < month_of(today)
    blocked = not old and counts.get(service, 0) >= limit
  _blocked_cache[key] = (now, blocked)
  return blocked


_shared: UsageMeter | None = None
_shared_lock = threading.Lock()


def shared() -> UsageMeter:
  """This process's meter (made on first use; its counts go into the file when the process exits)."""
  global _shared
  with _shared_lock:
    if _shared is None:
      def log(message: str) -> None:
        try:
          from openpilot.common.swaglog import cloudlog
          cloudlog.warning(message)
        except Exception:
          pass
      _shared = UsageMeter(log=log)
      atexit.register(_shared.flush)
  return _shared


def report() -> str:
  """The usage line of the destination page: this process's requests into the file first, then everyone's counts from it."""
  shared().flush()
  month, counts = read_usage()
  return summary(month, counts, read_limits())


def set_values(counts: dict[str, int] | None = None, limits: dict[str, int | None] | None = None,
               path: Path | None = None, limits_path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
  """Sets this month's counts (to what Mapbox's Statistics page shows, say) and/or the limits."""
  if counts:
    meter = UsageMeter(path=path, limits_path=limits_path, clock=clock)
    with meter._lock:
      meter._ensure_loaded()
      meter._sync(override=counts)
  if limits:
    target = limits_path or EXTRA_PARAMS_DIR / LIMITS_FILE_NAME
    merged = read_limits(target)
    merged.update(limits)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(merged), encoding="utf-8")


def _parse(args: list[str], allow_off: bool) -> dict[str, int | None]:
  out: dict[str, int | None] = {}
  for arg in args:
    key, _, value = arg.partition("=")
    if key not in SERVICES:
      raise SystemExit(f"unknown service {key!r}: one of {', '.join(SERVICES)}")
    if allow_off and value in ("off", "none"):
      out[key] = None
    elif value.isdigit():
      out[key] = int(value)
    else:
      raise SystemExit(f"{arg!r}: a number" + (" or 'off'" if allow_off else "") + " after '='")
  return out


def main(argv: list[str] | None = None) -> None:
  """No arguments: what was used this month.  count static_images=12000 ...: set the month's counts (the Mapbox Statistics numbers).
  limit static_images=50000 geocoding=off ...: change a limit (off: no limit)."""
  args = sys.argv[1:] if argv is None else argv
  if args[:1] == ["count"]:
    set_values(counts=_parse(args[1:], False))
  elif args[:1] == ["limit"]:
    set_values(limits=_parse(args[1:], True))
  elif args:
    raise SystemExit(main.__doc__)
  month, counts = read_usage()
  print(summary(month, counts, read_limits()))


if __name__ == "__main__":
  main()

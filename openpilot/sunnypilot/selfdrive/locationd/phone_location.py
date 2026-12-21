"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The phone's combined (GNSS + Wi-Fi + cell + sensors, Android "fused") location as a second position source for gps_fuser.

PhoneLocationServer  listens on 127.0.0.1:8782 for the phone app (tools/phone_link): one JSON object per line, reached through
                     `adb reverse tcp:8782 tcp:8782` over the USB cable. Rows: {"k":"fused","lat","lon","hacc","spd","brg","bacc","vacc","spdacc"}.
SourceSelector       decides per loop which source feeds the fuser ("comma" = the u-blox / qcom receiver, "phone"):
                       1. the comma has no fix and the phone has a fresh fused fix      -> phone
                       2. both have a fix and the phone's accuracy has been better than the comma's for the past minute -> phone
                       back to the comma as soon as the phone's fix goes stale, or once the comma has been the more accurate one for 30 s
                     (minimum 20 s on a source, so a noisy accuracy value cannot make it flap).
"""
import json
import math
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass

PHONE_PORT = 8782
PHONE_FIX_MAX_AGE = 3.0   # s, a phone fix older than this is not used
MAX_ACCURACY = 1500.0     # m, same cap as GpsFuser
WINDOW_PHONE_BETTER = 60.0  # s, how long the phone must have been more accurate to take over from a working comma receiver
WINDOW_COMMA_BETTER = 30.0  # s, how long the comma must have been more accurate to take the position back
BETTER_SHARE = 0.8        # share of the paired samples in the window in which the source must be more accurate
MIN_DWELL = 20.0          # s
SAMPLE_PERIOD = 0.5       # s between accuracy samples kept for the comparison


def monotonic_boot() -> float:
  """Seconds on the same clock as cereal's logMonoTime (CLOCK_BOOTTIME)."""
  return time.clock_gettime(time.CLOCK_BOOTTIME)


@dataclass
class PhoneFix:
  t: float            # receive time on the boot clock
  latitude: float
  longitude: float
  horizontalAccuracy: float
  speed: float = 0.0
  bearingDeg: float = 0.0
  bearingAccuracyDeg: float = 0.0   # 0 = unknown
  verticalAccuracy: float = 0.0
  speedAccuracy: float = 1.0
  hasFix: bool = True


def parse_row(line: str, now: float) -> PhoneFix | None:
  """One line from the phone -> PhoneFix, or None if it is not a usable fused fix."""
  try:
    o = json.loads(line)
    if o.get("k") != "fused":
      return None
    lat, lon, acc = float(o["lat"]), float(o["lon"]), float(o["hacc"])
  except (ValueError, KeyError, TypeError):
    return None
  if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(acc)):
    return None
  if abs(lat) > 90 or abs(lon) > 180 or not 0 < acc < MAX_ACCURACY:
    return None

  def num(key: str, default: float) -> float:
    try:
      v = float(o.get(key, default))
    except (ValueError, TypeError):
      return default
    return v if math.isfinite(v) else default

  return PhoneFix(now, lat, lon, acc, speed=max(num("spd", 0.0), 0.0), bearingDeg=num("brg", 0.0) % 360.0,
                  bearingAccuracyDeg=max(num("bacc", 0.0), 0.0), verticalAccuracy=max(num("vacc", 0.0), 0.0),
                  speedAccuracy=num("spdacc", 1.0) if num("spdacc", 1.0) > 0 else 1.0)


class PhoneLocationServer(threading.Thread):
  def __init__(self, port: int = PHONE_PORT, host: str = "127.0.0.1"):
    super().__init__(daemon=True, name="phone-location")
    self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.sock.bind((host, port))
    self.sock.listen(2)
    self.port = self.sock.getsockname()[1]
    self._lock = threading.Lock()
    self._fix: PhoneFix | None = None
    self._seq = 0
    self._last_rx = 0.0   # any row (heartbeat included): the phone app is connected

  def run(self) -> None:
    while True:
      try:
        conn, _ = self.sock.accept()
      except OSError:
        return
      threading.Thread(target=self._client, args=(conn,), daemon=True).start()

  def _client(self, conn: socket.socket) -> None:
    conn.settimeout(15.0)
    buf = b""
    try:
      with conn:
        while True:
          data = conn.recv(4096)
          if not data:
            return
          buf += data
          if len(buf) > 65536:
            return
          while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            now = monotonic_boot()
            with self._lock:
              self._last_rx = now
            fix = parse_row(line.decode("utf-8", "replace"), now)
            if fix is not None:
              with self._lock:
                self._fix, self._seq = fix, self._seq + 1
    except OSError:
      return

  def latest(self, now: float) -> tuple[PhoneFix | None, int]:
    """(fresh fix or None, sequence number of the newest fix received)."""
    with self._lock:
      fix, seq = self._fix, self._seq
    if fix is not None and now - fix.t > PHONE_FIX_MAX_AGE:
      fix = None
    return fix, seq

  def connected(self, now: float) -> bool:
    with self._lock:
      return now - self._last_rx < PHONE_FIX_MAX_AGE

  def close(self) -> None:
    self.sock.close()


class SourceSelector:
  def __init__(self):
    self.source = "comma"
    self.reason = "start"
    self._since = -1e9
    self._last_sample = -1e9
    self._hist: deque = deque()   # (t, comma accuracy or None, phone accuracy or None)

  def _share(self, now: float, window: float, better: str) -> tuple[float, float]:
    """(share of paired samples in which `better` is the more accurate source, time covered by the samples)."""
    rows = [(t, c, p) for t, c, p in self._hist if now - t <= window and c is not None and p is not None]
    if not rows:
      return 0.0, 0.0
    wins = sum(1 for _, c, p in rows if (p < c if better == "phone" else c < p))
    return wins / len(rows), now - rows[0][0]

  def update(self, now: float, comma_ok: bool, comma_acc: float, phone_ok: bool, phone_acc: float) -> str:
    """comma_ok / phone_ok: the source has a fresh, valid fix; *_acc: its horizontal accuracy in metres."""
    if now - self._last_sample >= SAMPLE_PERIOD:
      self._last_sample = now
      self._hist.append((now, comma_acc if comma_ok else None, phone_acc if phone_ok else None))
      while self._hist and now - self._hist[0][0] > WINDOW_PHONE_BETTER + 5:
        self._hist.popleft()

    want, reason = self.source, self.reason
    if not phone_ok:
      want, reason = "comma", "phone fix not available"
    elif not comma_ok:
      want, reason = "phone", "comma has no fix"
    else:
      share, covered = self._share(now, WINDOW_PHONE_BETTER, "phone")
      if self.source == "comma":
        if covered >= WINDOW_PHONE_BETTER - 2 and share >= BETTER_SHARE:
          want, reason = "phone", "phone more accurate for 1 min"
      else:
        cshare, ccov = self._share(now, WINDOW_COMMA_BETTER, "comma")
        if self.reason == "comma has no fix":
          want, reason = "comma", "comma has a fix again"      # the comma was only a fallback; re-run the accuracy rule next time
        elif ccov >= WINDOW_COMMA_BETTER - 2 and cshare >= BETTER_SHARE:
          want, reason = "comma", "comma more accurate"

    forced = (want == "comma" and not phone_ok) or (want == "phone" and not comma_ok)
    if want != self.source and (forced or now - self._since >= MIN_DWELL):
      self.source, self.reason, self._since = want, reason, now
    return self.source

#!/usr/bin/env python3
# ruff: noqa: TID251  (wall-clock times are what the diary records)
"""
snjvirtual/sunnypilot: the power diary. One line per second about what the panda sees (supply voltage and its lowest value
in that second, current, ignition) plus a small events file, written from the moment comma starts, parked or not.

Why: the C3XL has no battery clock and Mr-One's setup never shuts down by itself, so "did power to comma cut out?" needs a
record that survives an abrupt power loss. The ordinary logs are compressed and the last seconds of a segment can be lost.
Here every row is flushed at once and synced to disk every 5 seconds, and at each start the diary checks how the previous run
ended: clean (comma was stopped normally: reboot, update, shutdown) or not (power lost, hard reset, crash).

Files in /data/media/0/realdata/power/ (uploaded to the PC by the drive upload like everything else):
  power-<boot>-<nnn>.csv  one file per hour and per boot; columns: see COLUMNS
  events.csv              start / clean_end / power_lost_or_reset / clock_synced / ignition / voltage_low / panda_lost ...
No wall clock is trusted at boot (no RTC): every row has 'clock' (1 = synced) and 'mono_s' (seconds since boot) so a gap
can be worked out afterwards. Not part of loggerd: nothing here needs the logger to be rebuilt.
Trust volt_mv / volt_min_mv / cur_ma (the panda's own measurement). 'ina231_w' is the device's power-sensor reading and is
NOT reliable on the C3XL (it showed 136 W parked, and the same chip's voltage read 0.00 V): kept only for comparison.
"""
import csv
import datetime
import json
import os
import signal
import time
from collections.abc import Callable
from pathlib import Path

COLUMNS = ["utc", "clock", "mono_s", "started", "panda", "ign_line", "ign_can", "volt_mv", "volt_min_mv", "cur_ma",
           "panda_uptime_s", "fault", "harness", "max_temp_c", "ina231_w"]
EVENT_COLUMNS = ["utc", "clock", "mono_s", "boot", "event", "detail"]
LOW_MV = 11000          # a car battery with the engine off sits near 12.4 V: below this is a dip (engine start, weak battery)
PANDA_LOST_ROWS = 3     # rows without panda data before panda_lost is recorded
FSYNC_S = 5.0
ROTATE_S = 3600.0
CAP_BYTES = 200 * 1024 * 1024


def boot_id() -> str:
  try:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()[:8]
  except OSError:
    return "unknown0"


def iso(t: float) -> str:
  return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class PowerDiary:
  def __init__(self, root: Path, state_file: Path, boot: str, clock: Callable[[], float] = time.time,
               mono: Callable[[], float] = time.monotonic, trusted: Callable[[], bool] = lambda: False,
               rotate_s: float = ROTATE_S, cap_bytes: int = CAP_BYTES, fsync_s: float = FSYNC_S):
    self.root, self.state_file, self.boot = Path(root), Path(state_file), boot
    self.clock, self.mono, self.trusted = clock, mono, trusted
    self.rotate_s, self.cap_bytes, self.fsync_s = rotate_s, cap_bytes, fsync_s
    self._f = None
    self._writer = None
    self._index = -1
    self._file_started = 0.0
    self._last_sync = 0.0
    self._min_mv = None
    self._max_ma = None
    self._ign = None
    self._panda_ok = None
    self._missing = 0
    self._low_since = None
    self._low_min = None
    self._clock_ok = False

  # ---- events ----------------------------------------------------------------------------------------------------
  def event(self, name: str, detail: str = "") -> None:
    self.root.mkdir(parents=True, exist_ok=True)
    path = self.root / "events.csv"
    new = not path.exists()
    with open(path, "a", newline="") as f:
      w = csv.writer(f)
      if new:
        w.writerow(EVENT_COLUMNS)
      w.writerow([iso(self.clock()), int(self.trusted()), f"{self.mono():.1f}", self.boot, name, detail])
      f.flush()
      os.fsync(f.fileno())

  def _read_state(self) -> dict:
    try:
      return json.loads(self.state_file.read_text())
    except (OSError, ValueError):
      return {}

  def _write_state(self, clean: bool) -> None:
    try:
      self.state_file.parent.mkdir(parents=True, exist_ok=True)
      tmp = self.state_file.with_suffix(".tmp")
      tmp.write_text(json.dumps({"boot": self.boot, "utc": iso(self.clock()), "mono_s": round(self.mono(), 1),
                                 "clock": int(self.trusted()), "clean": clean}))
      os.replace(tmp, self.state_file)
    except OSError:
      pass

  # ---- lifecycle -------------------------------------------------------------------------------------------------
  def start(self) -> str:
    """How the previous run ended: first_run, clean_end, diary_restarted (same boot) or power_lost_or_reset."""
    prev = self._read_state()
    if not prev:
      how, detail = "first_run", ""
    elif prev.get("boot") == self.boot and not prev.get("clean"):
      how, detail = "diary_restarted", f"same boot; last row {prev.get('utc')} (not a power loss)"
    elif prev.get("clean"):
      how, detail = "clean_end", f"previous run stopped normally at {prev.get('utc')} (boot clock synced: {prev.get('clock')})"
    else:
      how = "power_lost_or_reset"
      detail = (f"previous run's last row {prev.get('utc')} mono {prev.get('mono_s')} s (clock synced: {prev.get('clock')}); "
                + "no normal stop: power cut, hard reset or crash")
    self.event("start", f"{how}: {detail}" if detail else how)
    if how == "power_lost_or_reset":
      self.event(how, detail)
    self._clock_ok = bool(self.trusted())
    self._write_state(clean=False)
    self._open_file()
    return how

  def stop(self) -> None:
    self.event("clean_stop", "comma stopped normally")
    self._write_state(clean=True)
    if self._f:
      self._f.flush()
      os.fsync(self._f.fileno())
      self._f.close()
      self._f = None

  # ---- files -----------------------------------------------------------------------------------------------------
  def _open_file(self) -> None:
    if self._f:
      self._f.close()
    self._index += 1
    self.root.mkdir(parents=True, exist_ok=True)
    self._f = open(self.root / f"power-{self.boot}-{self._index:03d}.csv", "a", newline="")
    self._writer = csv.writer(self._f)
    if self._f.tell() == 0:
      self._writer.writerow(COLUMNS)
    self._file_started = self.mono()
    self._enforce_cap()

  def _enforce_cap(self) -> None:
    """Delete the oldest hourly files while the folder is over its cap. Never the file being written (files created within
    the same instant have the same age, so it is excluded by name, not by order)."""
    current = Path(self._f.name).name if self._f else ""
    files = sorted((p for p in self.root.glob("power-*.csv") if p.name != current), key=lambda p: (p.stat().st_mtime, p.name))
    total = sum(p.stat().st_size for p in files) + (Path(self._f.name).stat().st_size if self._f else 0)
    for p in files:
      if total <= self.cap_bytes:
        break
      total -= p.stat().st_size
      p.unlink(missing_ok=True)

  # ---- samples ---------------------------------------------------------------------------------------------------
  def observe(self, volt_mv: int, cur_ma: int) -> None:
    """Every panda message (10 Hz): remember the lowest voltage and the highest current of this second."""
    self._min_mv = volt_mv if self._min_mv is None else min(self._min_mv, volt_mv)
    self._max_ma = cur_ma if self._max_ma is None else max(self._max_ma, cur_ma)

  def row(self, started: bool, panda: dict | None, max_temp_c: float | None = None, power_w: float | None = None) -> None:
    """Once a second. panda: voltage, current, ignition_line, ignition_can, uptime_s, fault, harness; None = no panda data."""
    now = self.mono()
    if now - self._file_started >= self.rotate_s:
      self._open_file()
    if not self._clock_ok and self.trusted():
      self._clock_ok = True
      self.event("clock_synced", "the wall clock is now right: earlier rows of this boot may carry a wrong date, use mono_s")
    p = panda or {}
    volt, low = p.get("voltage"), None
    if panda is not None and self._min_mv is not None:
      low = self._min_mv
    self._writer.writerow([iso(self.clock()), int(self.trusted()), f"{now:.1f}", int(bool(started)), int(panda is not None),
                           int(bool(p.get("ignition_line"))) if panda else "", int(bool(p.get("ignition_can"))) if panda else "",
                           volt if panda else "", low if low is not None else "", self._max_ma if panda and self._max_ma is not None else "",
                           p.get("uptime_s", ""), p.get("fault", ""), p.get("harness", ""),
                           "" if max_temp_c is None else f"{max_temp_c:.0f}", "" if power_w is None else f"{power_w:.1f}"])
    self._f.flush()
    self._track(panda, low)
    self._min_mv = self._max_ma = None
    if now - self._last_sync >= self.fsync_s:
      os.fsync(self._f.fileno())
      self._write_state(clean=False)
      self._last_sync = now

  def _track(self, panda: dict | None, low: int | None) -> None:
    if panda is None:
      self._missing += 1
      if self._missing == PANDA_LOST_ROWS and self._panda_ok is not False:
        self._panda_ok = False
        self.event("panda_lost", f"no panda data for {PANDA_LOST_ROWS} s")
      return
    self._missing = 0
    if self._panda_ok is False:
      self.event("panda_back", "")
    self._panda_ok = True
    ign = (bool(panda.get("ignition_line")), bool(panda.get("ignition_can")))
    if self._ign is not None and ign != self._ign:
      self.event("ignition", f"line={int(ign[0])} can={int(ign[1])}")
    self._ign = ign
    if low is not None and low < LOW_MV:
      if self._low_since is None:
        self._low_since, self._low_min = self.mono(), low
        self.event("voltage_low_start", f"{low} mV")
      self._low_min = min(self._low_min, low)
    elif self._low_since is not None:
      self.event("voltage_low_end", f"lowest {self._low_min} mV for about {self.mono() - self._low_since:.0f} s")
      self._low_since = self._low_min = None


def main() -> None:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.hardware.hw import Paths
  from openpilot.common.time_helpers import system_time_trusted

  state_file = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "PowerDiary.json"
  diary = PowerDiary(Path(Paths.log_root()) / "power", state_file, boot_id(), trusted=system_time_trusted)
  sm = messaging.SubMaster(["pandaStates", "deviceState"])

  def stop(signum, frame):
    diary.stop()
    raise SystemExit(0)
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, stop)
  diary.start()
  next_row = time.monotonic() + 1.0
  while True:
    sm.update(100)
    if sm.updated["pandaStates"] and len(sm["pandaStates"]):
      ps = sm["pandaStates"][0]
      diary.observe(int(ps.voltage), int(ps.current))
    if time.monotonic() >= next_row:
      next_row += 1.0
      panda = None
      if sm.alive["pandaStates"] and len(sm["pandaStates"]):
        ps = sm["pandaStates"][0]
        panda = {"voltage": int(ps.voltage), "current": int(ps.current), "ignition_line": ps.ignitionLine,
                 "ignition_can": ps.ignitionCan, "uptime_s": int(ps.uptime), "fault": str(ps.faultStatus),
                 "harness": str(ps.harnessStatus)}
      ds = sm["deviceState"] if sm.alive["deviceState"] else None
      diary.row(bool(ds.started) if ds else False, panda, float(ds.maxTempC) if ds else None, float(ds.powerDrawW) if ds else None)


if __name__ == "__main__":
  main()

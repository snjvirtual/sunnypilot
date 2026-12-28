"""The power diary: rows survive, the previous run's end is told apart (clean / power lost / same-boot restart), dips,
ignition changes and a lost panda become events, files rotate and stay under their cap."""
import csv

from openpilot.sunnypilot.c3xl.powerdiary import COLUMNS, LOW_MV, PowerDiary


class Clocks:
  def __init__(self):
    self.t, self.m, self.ok = 1_800_000_000.0, 100.0, False

  def tick(self, s=1.0):
    self.t += s
    self.m += s


def make(tmp_path, clocks, boot="aaaa1111", **kw):
  return PowerDiary(tmp_path / "power", tmp_path / "state.json", boot, clock=lambda: clocks.t, mono=lambda: clocks.m,
                    trusted=lambda: clocks.ok, **kw)


def panda(v=12400, ign=False, can=False, cur=350):
  return {"voltage": v, "current": cur, "ignition_line": ign, "ignition_can": can, "uptime_s": 5, "fault": "none", "harness": "normal"}


def rows(path):
  return list(csv.DictReader(open(path)))


def events(tmp_path):
  return [(r["event"], r["detail"]) for r in rows(tmp_path / "power" / "events.csv")]


def feed(d, c, seconds, v=12400, **kw):
  for _ in range(seconds):
    d.observe(v, 350)
    d.row(False, panda(v, **kw))
    c.tick()


def test_rows_have_the_columns_and_are_on_disk_at_once(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  d.start()
  feed(d, c, 3)
  r = rows(tmp_path / "power" / "power-aaaa1111-000.csv")  # no close, no stop: already readable
  assert list(r[0].keys()) == COLUMNS and len(r) == 3
  assert r[0]["volt_mv"] == "12400" and r[0]["panda"] == "1" and r[0]["clock"] == "0" and r[0]["utc"].endswith("Z")


def test_first_run_then_clean_stop_then_next_start(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  assert d.start() == "first_run"
  feed(d, c, 7)
  d.stop()
  d2 = make(tmp_path, c, boot="bbbb2222")
  assert d2.start() == "clean_end"
  assert "power_lost_or_reset" not in [e for e, _ in events(tmp_path)]


def test_a_missing_clean_stop_on_a_new_boot_is_a_power_loss_with_the_last_seen_time(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  d.start()
  feed(d, c, 12)  # no stop(): the power was cut
  last = d._read_state()
  c.tick(300)
  d2 = make(tmp_path, c, boot="bbbb2222")
  assert d2.start() == "power_lost_or_reset"
  ev = dict(events(tmp_path))
  assert "power_lost_or_reset" in ev and last["utc"] in ev["power_lost_or_reset"]


def test_a_restart_inside_the_same_boot_is_not_called_a_power_loss(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  d.start()
  feed(d, c, 6)
  d2 = make(tmp_path, c)  # killed and restarted by the manager, same boot id
  assert d2.start() == "diary_restarted"


def test_voltage_dip_ignition_and_panda_events(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  d.start()
  feed(d, c, 2)
  # one second with a short dip to 9.3 V (engine start) among normal samples: the row keeps the lowest value
  for v in (12400, 9300, 12100):
    d.observe(v, 800)
  d.row(False, panda(12100, ign=True))
  c.tick()
  feed(d, c, 2, ign=True)
  names = [e for e, _ in events(tmp_path)]
  assert "ignition" in names and "voltage_low_start" in names and "voltage_low_end" in names
  r = rows(tmp_path / "power" / "power-aaaa1111-000.csv")
  assert r[2]["volt_min_mv"] == "9300" and r[2]["cur_ma"] == "800" and 9300 < LOW_MV
  for _ in range(4):  # the panda goes silent
    d.row(False, None)
    c.tick()
  d.observe(12300, 300)
  d.row(False, panda(12300))
  names = [e for e, _ in events(tmp_path)]
  assert names.count("panda_lost") == 1 and names.count("panda_back") == 1


def test_clock_sync_is_recorded_once(tmp_path):
  c = Clocks()
  d = make(tmp_path, c)
  d.start()
  feed(d, c, 2)
  c.ok = True
  feed(d, c, 3)
  assert [e for e, _ in events(tmp_path)].count("clock_synced") == 1
  assert rows(tmp_path / "power" / "power-aaaa1111-000.csv")[-1]["clock"] == "1"


def test_files_rotate_and_the_cap_deletes_the_oldest_never_the_newest(tmp_path):
  c = Clocks()
  d = make(tmp_path, c, rotate_s=5, cap_bytes=1)  # a cap of 1 byte: only the newest file may remain
  d.start()
  feed(d, c, 17)
  files = sorted((tmp_path / "power").glob("power-*.csv"))
  assert len(files) == 1 and files[0].name == "power-aaaa1111-003.csv"
  assert (tmp_path / "power" / "events.csv").exists()  # events are never rotated away


def test_fsync_state_is_refreshed(tmp_path):
  c = Clocks()
  d = make(tmp_path, c, fsync_s=2.0)
  d.start()
  feed(d, c, 6)
  assert d._read_state()["clean"] is False and d._read_state()["boot"] == "aaaa1111"
  d.stop()
  assert d._read_state()["clean"] is True


def test_process_is_registered_for_c3xl_only():
  from pathlib import Path
  src = (Path(__file__).resolve().parents[3] / "system/manager/process_config.py").read_text()
  assert 'PythonProcess("powerlogd", "openpilot.sunnypilot.c3xl.powerdiary", always_run, enabled=C3XL)' in src


def test_stock_uploader_is_off_on_c3xl_and_the_unreliable_power_column_is_named_as_such():
  from pathlib import Path
  src = (Path(__file__).resolve().parents[3] / "system/manager/process_config.py").read_text()
  assert 'uploader_ready, enabled=not C3XL)' in src  # comma's own cloud uploader (needs a comma account)
  assert "ina231_w" in COLUMNS and "power_w" not in COLUMNS

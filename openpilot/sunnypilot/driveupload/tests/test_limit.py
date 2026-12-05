"""The drives folder size limit on the PC: receiving pauses by itself at the limit, never goes over it, keeps everything
on the device, and resumes when the limit is raised or space is freed. Real device uploader against the real receiver."""
import json
import os
import time

from openpilot.sunnypilot.driveupload import uploader as up
from openpilot.sunnypilot.driveupload.tests.test_upload_e2e import CountingClient, Env, make_file  # also puts the receiver on sys.path

import receiver


def du(path) -> int:
  return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def test_pauses_at_the_limit_never_exceeds_it_and_resumes_when_raised(tmp_path):
  limit = {"v": 5_000}
  e = Env(tmp_path, limit=lambda: limit["v"])
  try:
    a = make_file(e.dev / "00000001--a--0" / "qlog.zst", 2000, 1)
    b = make_file(e.dev / "00000001--a--0" / "rlog.zst", 2500, 2)
    c = make_file(e.dev / "00000002--b--0" / "qlog.zst", 2000, 3)  # does not fit any more
    u = e.uploader()
    assert u.step() == "pc_limit"
    assert du(e.pc) <= 5_000  # never over the limit, not even by a partial file
    assert (e.pc / "00000001--a--0" / "qlog.zst").read_bytes() == a
    assert (e.pc / "00000001--a--0" / "rlog.zst").read_bytes() == b
    assert not (e.pc / "00000002--b--0" / "qlog.zst").exists()
    assert not up.is_uploaded(e.dev / "00000002--b--0" / "qlog.zst") and (e.dev / "00000002--b--0" / "qlog.zst").exists()
    st = json.loads((e.dev.parent / "status.json").read_text())
    assert st["state"] == "pc_limit"
    limit["v"] = 20_000  # the user raises the limit: it resumes by itself
    assert u.step() == "uploaded"
    assert (e.pc / "00000002--b--0" / "qlog.zst").read_bytes() == c
  finally:
    e.close()


def test_ping_tells_the_device_why_it_is_paused(tmp_path):
  limit = {"v": 3_000}
  e = Env(tmp_path, limit=lambda: limit["v"])
  try:
    (e.pc / "other").mkdir()
    (e.pc / "other" / "stuff.bin").write_bytes(b"x" * 2_990)  # whatever else is in the folder counts too
    info = e.client().ping()
    assert info["paused"] is True and info["reason"] == "limit" and info["limit"] == 3_000 and info["used"] >= 2_990
    limit["v"] = 0  # no limit
    info = e.client().ping()
    assert info["paused"] is False and info["reason"] == ""
    e.state.set_paused(True)
    assert e.client().ping()["reason"] == "user"  # the tray switch is reported as such
  finally:
    e.close()


def test_a_big_file_that_does_not_fit_waits_and_leaves_nothing_partial_on_the_pc(tmp_path):
  limit = {"v": 3000}
  e = Env(tmp_path, limit=lambda: limit["v"])
  try:
    data = make_file(e.dev / "00000001--a--0" / "rlog.zst", 3500, 4)  # needs more room than the limit has
    assert e.uploader().step() == "pc_limit"
    assert not list(e.pc.rglob("*")) or all(f.is_dir() for f in e.pc.rglob("*"))  # not even a .part file was started
    assert not up.is_uploaded(e.dev / "00000001--a--0" / "rlog.zst")
    limit["v"] = 3600
    assert e.uploader().step() == "uploaded"
    assert (e.pc / "00000001--a--0" / "rlog.zst").read_bytes() == data and du(e.pc) <= 3600
  finally:
    e.close()


def test_lowering_the_limit_below_the_use_pauses_a_half_received_file_and_it_resumes_later(tmp_path):
  limit = {"v": 0}
  e = Env(tmp_path, limit=lambda: limit["v"])
  try:
    data = make_file(e.dev / "00000001--a--0" / "rlog.zst", 5500, 5)  # 6 chunks

    class Lowering(CountingClient):
      def put_chunk(self, *a, **kw):
        super().put_chunk(*a, **kw)
        if len(self.chunks) == 2:
          limit["v"] = 100  # the user sets a limit far below what is already there
    u = e.uploader(Lowering(e.client()))
    assert u.step() in ("pc_limit", "waiting_pc")
    assert not (e.pc / "00000001--a--0" / "rlog.zst").exists()  # never a half file under the real name
    limit["v"] = 0
    counting = CountingClient(e.client())
    assert e.uploader(counting).step() == "uploaded"
    assert counting.chunks == [2, 3, 4, 5]  # only what was missing
    assert (e.pc / "00000001--a--0" / "rlog.zst").read_bytes() == data
  finally:
    e.close()


def test_no_limit_means_unlimited(tmp_path):
  e = Env(tmp_path, limit=lambda: 0)
  try:
    make_file(e.dev / "00000001--a--0" / "rlog.zst", 12_000, 6)
    assert e.uploader().step() == "uploaded"
  finally:
    e.close()


def test_folder_size_tracking_matches_the_disk(tmp_path):
  e = Env(tmp_path, limit=lambda: 10**9)
  try:
    make_file(e.dev / "00000001--a--0" / "qlog.zst", 3000, 7)
    make_file(e.dev / "00000001--a--0" / "rlog.zst", 4100, 8)
    e.uploader().step()
    assert e.store.used_bytes() == du(e.pc)
    # a stale same-size file replaced, a vanished drive's partial cleaned: the count follows
    stale = e.pc / "00000009--x--0" / "qlog.zst"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"z" * 1234)
    e.store.forget_size()
    assert e.store.used_bytes() == du(e.pc)
    e.store._used = 0  # even a wrong count is corrected by the periodic re-measure
    e.store._scanned = time.monotonic() - 10_000
    assert e.store.used_bytes() == du(e.pc)
  finally:
    e.close()


def test_config_file_limit_and_root_are_reread_and_merged(tmp_path):
  cfg = receiver.Config(tmp_path / "config.json", tmp_path / "default")
  assert cfg.limit_gb == 0 and cfg.root == tmp_path / "default" and cfg.limit_bytes() == 0
  cfg.update(limit_gb=1.5)
  assert cfg.limit_bytes() == int(1.5 * 1024**3) and cfg.root == tmp_path / "default"
  cfg.update(root=str(tmp_path / "new"))  # changing the folder keeps the limit
  assert cfg.root == tmp_path / "new" and cfg.limit_gb == 1.5
  path = tmp_path / "config.json"
  path.write_text(json.dumps({"root": str(tmp_path / "new"), "limit_gb": 20}))  # an edit by hand
  os.utime(path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
  assert cfg.limit_gb == 20
  path.write_text("garbage")
  os.utime(path, ns=(time.time_ns() + 3 * 10**9, time.time_ns() + 3 * 10**9))
  assert cfg.limit_gb == 0 and cfg.root == tmp_path / "default"  # a damaged file never wedges the receiver
  path.write_text(json.dumps({"limit_gb": -5}))
  os.utime(path, ns=(time.time_ns() + 6 * 10**9, time.time_ns() + 6 * 10**9))
  assert cfg.limit_gb == 0

# ruff: noqa: TID251
"""snjvirtual/sunnypilot: the drive/log upload end to end: the real device uploader against the real PC receiver over
loopback, with the failures that matter: PC off / paused / out of space, a flipped bit, an interrupted file, a deleted
drive, a wrong key, files still being written."""
import hashlib
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools" / "c3xl_receiver"))
import receiver
from receiver_core import ProtocolError, Store, split_rel

from openpilot.sunnypilot.driveupload import uploader as up
from openpilot.sunnypilot.driveupload.client import Client, UploadError

CHUNK = 1000


def make_file(path: Path, size: int, seed: int = 1, age: float = 60.0) -> bytes:
  data = bytes((i * seed + i // 7) % 251 for i in range(size))
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_bytes(data)
  t = time.time() - age
  os.utime(path, (t, t))
  return data


class Env:
  def __init__(self, tmp_path, key="", min_free=0, limit=lambda: 0):
    self.dev = tmp_path / "device"
    self.pc = tmp_path / "pc"
    self.dev.mkdir()
    self.state = receiver.State(tmp_path / "state.json")
    self.server, self.store = receiver.serve(self.pc, "127.0.0.1", 0, self.state, key, log=lambda m: None, min_free=min_free,
                                         limit_bytes=limit)
    threading.Thread(target=self.server.serve_forever, daemon=True).start()
    self.port = self.server.server_address[1]
    self.key = key

  def client(self, key=None) -> Client:
    return Client(f"http://127.0.0.1:{self.port}", self.key if key is None else key, timeout=5)

  def uploader(self, client=None, **kw) -> up.DriveUploader:
    return up.DriveUploader(client or self.client(), self.dev, status_path=self.dev.parent / "status.json", chunk=CHUNK,
                            sleep=lambda s: None, **kw)

  def close(self):
    self.server.shutdown()
    self.server.server_close()


@pytest.fixture
def env(tmp_path):
  e = Env(tmp_path)
  yield e
  e.close()


class FlakyClient(Client):
  """Fails like a dropped Tailscale connection after `after` chunks."""
  def __init__(self, inner: Client, after: int):
    self.__dict__.update(inner.__dict__)
    self.after, self.sent = after, 0

  def put_chunk(self, *a, **kw):
    if self.sent >= self.after:
      raise UploadError("unreachable", "ConnectionError")
    self.sent += 1
    super().put_chunk(*a, **kw)


class CountingClient(Client):
  def __init__(self, inner: Client):
    self.__dict__.update(inner.__dict__)
    self.chunks: list[int] = []

  def put_chunk(self, rel, size, index, data, sha_hex, chunk=CHUNK):
    self.chunks.append(index)
    super().put_chunk(rel, size, index, data, sha_hex, chunk)


def test_whole_drive_arrives_identical_and_is_marked(env):
  a = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 3500)
  b = make_file(env.dev / "00000001--abc--0" / "fcamera.hevc", 2000, 3)
  c = make_file(env.dev / "00000001--abc--1" / "rlog.zst", 0)  # an empty file must work too
  u = env.uploader()
  assert u.step() == "uploaded"
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == a
  assert (env.pc / "00000001--abc--0" / "fcamera.hevc").read_bytes() == b
  assert (env.pc / "00000001--abc--1" / "rlog.zst").read_bytes() == c
  assert not list(env.pc.rglob("*.part*"))  # no partial leftovers
  assert all(up.is_uploaded(p) for p in env.dev.rglob("*") if p.is_file())
  assert u.stats["files_uploaded"] == 3
  assert u.step() == "idle"  # nothing is sent twice
  assert all(f.exists() for f in env.dev.rglob("*.zst"))  # the uploader deletes nothing


def test_oldest_drive_first_all_files_of_a_segment_together(env):
  for seg in ("00000002--b--0", "00000001--a--1", "00000001--a--0"):
    make_file(env.dev / seg / "qlog.zst", 100)
    make_file(env.dev / seg / "rlog.zst", 100)
  order = [f"{s}/{p.name}" for s, p in env.uploader().pending(up.listdir_by_creation(env.dev))]
  assert order == ["00000001--a--0/qlog.zst", "00000001--a--0/rlog.zst", "00000001--a--1/qlog.zst",
                   "00000001--a--1/rlog.zst", "00000002--b--0/qlog.zst", "00000002--b--0/rlog.zst"]


def test_connection_drops_midway_and_the_file_resumes(env):
  data = make_file(env.dev / "00000001--abc--0" / "fcamera.hevc", 5500)  # 6 chunks
  assert env.uploader(FlakyClient(env.client(), after=3)).step() == "waiting_pc"
  part = env.pc / "00000001--abc--0" / "fcamera.hevc.part"
  assert part.exists() and not (env.pc / "00000001--abc--0" / "fcamera.hevc").exists()  # never looks finished
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == [3, 4, 5]  # only what was missing
  assert (env.pc / "00000001--abc--0" / "fcamera.hevc").read_bytes() == data


def test_a_flipped_bit_in_transit_is_caught_and_resent(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)
  flips = {"n": 0}

  class Corrupting(Client):
    def __init__(self, inner):
      self.__dict__.update(inner.__dict__)

    def put_chunk(self, rel, size, index, d, sha_hex, chunk=CHUNK):
      if index == 1 and flips["n"] < 2:  # the first two tries of chunk 1 arrive damaged
        flips["n"] += 1
        d = bytes([d[0] ^ 1]) + d[1:]
      super().put_chunk(rel, size, index, d, sha_hex, chunk)

  assert env.uploader(Corrupting(env.client())).step() == "uploaded"
  assert flips["n"] == 2
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == data


def test_persistent_corruption_never_produces_a_finished_file(env):
  make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)

  class Always(Client):
    def __init__(self, inner):
      self.__dict__.update(inner.__dict__)

    def put_chunk(self, rel, size, index, d, sha_hex, chunk=CHUNK):
      super().put_chunk(rel, size, index, bytes([d[0] ^ 1]) + d[1:], sha_hex, chunk)

  assert env.uploader(Always(env.client())).step() in ("waiting_pc", "uploaded")
  assert not (env.pc / "00000001--abc--0" / "qlog.zst").exists()
  assert not up.is_uploaded(env.dev / "00000001--abc--0" / "qlog.zst")


def test_wrong_whole_file_checksum_drops_the_partial_and_retries_from_scratch(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)
  u = env.uploader()
  real_finish = u.client.finish
  u.client.finish = lambda rel, size, sha, chunk=CHUNK: real_finish(rel, size, "0" * 64, chunk)  # the PC sees a mismatch
  assert u.step() == "uploaded"  # the pass ends; the file is not marked
  assert not up.is_uploaded(env.dev / "00000001--abc--0" / "qlog.zst")
  assert not list(env.pc.rglob("*.part*")) and not (env.pc / "00000001--abc--0" / "qlog.zst").exists()
  u.client.finish = real_finish
  assert u.step() == "uploaded"
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == data


def test_a_damaged_partial_on_the_pc_is_never_accepted(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)
  u = env.uploader(FlakyClient(env.client(), after=2))
  assert u.step() == "waiting_pc"
  part = env.pc / "00000001--abc--0" / "qlog.zst.part"
  raw = bytearray(part.read_bytes())
  raw[10] ^= 0xFF  # disk damage in a chunk the PC had already verified
  part.write_bytes(bytes(raw))
  u2 = env.uploader()
  assert u2.step() == "uploaded"  # the whole-file checksum catches it: the file is not marked, nothing finished
  assert not up.is_uploaded(env.dev / "00000001--abc--0" / "qlog.zst")
  assert u2.step() == "uploaded"  # and the next pass sends it again from scratch
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == data


def test_pc_paused_nothing_moves_then_resumes(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)
  env.state.set_paused(True)
  u = env.uploader()
  assert u.step() == "paused"
  assert not list(env.pc.rglob("*"))
  assert (env.dev.parent / "status.json").read_text().count("paused")
  env.state.set_paused(False)
  assert u.step() == "uploaded"
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == data


def test_pause_survives_a_restart_of_the_receiver(tmp_path):
  s = receiver.State(tmp_path / "state.json")
  s.set_paused(True)
  assert receiver.State(tmp_path / "state.json").paused is True
  s.set_paused(False)
  assert receiver.State(tmp_path / "state.json").paused is False


def test_pause_file_edited_by_hand_takes_effect_while_running(tmp_path):
  import json
  path = tmp_path / "state.json"
  s = receiver.State(path)
  assert s.paused is False
  path.write_text(json.dumps({"paused": True}))  # an edit from outside, receiver keeps running
  assert s.paused is True
  path.write_text(json.dumps({"paused": False}))
  os.utime(path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))  # same-timestamp edits on coarse clocks
  assert s.paused is False
  path.write_text("garbage")  # a damaged file must never wedge the receiver in "paused"
  os.utime(path, ns=(time.time_ns() + 3 * 10**9, time.time_ns() + 3 * 10**9))
  assert s.paused is False
  s.set_paused(True)
  assert s.paused is True and receiver.State(path).paused is True


def test_pause_in_the_middle_of_a_file_keeps_the_verified_chunks(env):
  data = make_file(env.dev / "00000001--abc--0" / "fcamera.hevc", 5500)
  u = env.uploader()
  real = u.client.put_chunk
  n = {"c": 0}

  def pausing(*a, **kw):
    real(*a, **kw)
    n["c"] += 1
    if n["c"] == 2:
      env.state.set_paused(True)
  u.client.put_chunk = pausing
  assert u.step() == "paused"
  env.state.set_paused(False)
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == [2, 3, 4, 5]
  assert (env.pc / "00000001--abc--0" / "fcamera.hevc").read_bytes() == data


def test_pc_off_means_waiting_not_failing(tmp_path):
  dev = tmp_path / "dev"
  make_file(dev / "00000001--abc--0" / "qlog.zst", 100)
  u = up.DriveUploader(Client("http://127.0.0.1:9", timeout=1), dev, status_path=tmp_path / "s.json", chunk=CHUNK)
  assert u.step() == "waiting_pc"
  assert not up.is_uploaded(dev / "00000001--abc--0" / "qlog.zst")


def test_pc_out_of_space_is_reported_and_nothing_is_lost(tmp_path):
  e = Env(tmp_path, min_free=10**18)
  try:
    make_file(e.dev / "00000001--abc--0" / "qlog.zst", 100)
    assert e.uploader().step() == "pc_full"
    assert (e.dev / "00000001--abc--0" / "qlog.zst").exists()
  finally:
    e.close()


def test_pairing_key(tmp_path):
  e = Env(tmp_path, key="s3cret-pairing")
  try:
    make_file(e.dev / "00000001--abc--0" / "qlog.zst", 100)
    assert e.uploader(e.client(key="wrong")).step() == "auth_error"
    assert not list(e.pc.rglob("*.zst"))
    assert e.uploader(e.client()).step() == "uploaded"
    assert "s3cret" not in (e.dev.parent / "status.json").read_text()  # the key never lands in the status file
  finally:
    e.close()


def test_drive_the_deleter_removed_loses_its_partial_files_on_the_pc_but_complete_ones_stay(env):
  make_file(env.dev / "00000001--old--0" / "qlog.zst", 100)  # will complete
  make_file(env.dev / "00000001--old--0" / "rlog.zst", 5500)  # will be half-sent
  make_file(env.dev / "00000002--new--0" / "qlog.zst", 100)
  u = env.uploader(FlakyClient(env.client(), after=3))
  u.step()  # qlog (1 chunk) complete, rlog partial (files go in name order)
  pc_old = env.pc / "00000001--old--0"
  assert (pc_old / "qlog.zst").exists() and (pc_old / "rlog.zst.part").exists()
  # the device deleter removes the old drive entirely
  for f in (env.dev / "00000001--old--0").iterdir():
    f.unlink()
  (env.dev / "00000001--old--0").rmdir()
  for f in pc_old.iterdir():  # the partial is older than the grace period
    t = time.time() - 3600
    os.utime(f, (t, t))
  assert env.uploader().step() == "uploaded"
  assert (pc_old / "qlog.zst").exists()  # complete and verified: kept
  assert not list(pc_old.glob("*.part*"))  # half-received: removed
  assert (env.pc / "00000002--new--0" / "qlog.zst").exists()


def test_recent_partials_and_empty_inventories_are_not_touched(env):
  make_file(env.dev / "00000001--old--0" / "fcamera.hevc", 5500)
  env.uploader(FlakyClient(env.client(), after=2)).step()
  pc_old = env.pc / "00000001--old--0"
  assert env.store.inventory(["00000009--other--0"]) == []  # younger than the grace period: kept
  assert (pc_old / "fcamera.hevc.part").exists()
  t = time.time() - 3600
  for f in pc_old.iterdir():
    os.utime(f, (t, t))
  assert env.store.inventory([]) == []  # a failed listing on the device must never wipe anything
  assert (pc_old / "fcamera.hevc.part").exists()


def test_files_still_being_written_are_left_alone(env):
  done = env.dev / "00000001--abc--0"
  make_file(done / "qlog.zst", 100)
  make_file(done / "rlog.zst", 100)
  make_file(done / "fcamera.hevc", 100, age=0.0)  # touched just now
  live = env.dev / "00000001--abc--1"
  make_file(live / "qlog.zst", 100)
  make_file(live / "rlog.zst", 100)
  (live / "rlog.lock").write_text("")  # loggerd's lock (logger.cc): rlog.zst and qlog.zst are still being written
  video = env.dev / "00000001--abc--2"
  make_file(video / "qlog.zst", 100)
  make_file(video / "fcamera.hevc", 100)
  (video / "fcamera.hevc.lock").write_text("")  # a video writer's lock
  pending = [(seg, p.name) for seg, p in env.uploader().pending(["00000001--abc--0", "00000001--abc--1", "00000001--abc--2"])]
  assert pending == [("00000001--abc--0", "qlog.zst"), ("00000001--abc--0", "rlog.zst")]


def test_file_deleted_while_waiting_is_skipped(env):
  make_file(env.dev / "00000001--abc--0" / "qlog.zst", 100)
  make_file(env.dev / "00000001--abc--1" / "qlog.zst", 100)
  u = env.uploader()
  real = u.upload_file

  def deleting(seg, path):
    if seg.endswith("--0"):
      path.unlink()  # the deleter got it first
    return real(seg, path)
  u.upload_file = deleting
  assert u.step() == "uploaded"
  assert (env.pc / "00000001--abc--1" / "qlog.zst").exists()


def test_uploads_stop_when_no_longer_allowed(env):
  make_file(env.dev / "00000001--abc--0" / "qlog.zst", 100)
  allowed = {"v": True}
  u = env.uploader(allowed=lambda: allowed["v"])
  allowed["v"] = False  # the car started and Onroad Uploads is off
  assert u.step() == "stopped"
  assert not list(env.pc.rglob("*.zst"))


def test_rate_limit_throttles_each_chunk(env):
  make_file(env.dev / "00000001--abc--0" / "fcamera.hevc", 3000)
  slept = []
  u = env.uploader(rate=lambda: 500.0)  # bytes per second
  u.sleep = slept.append
  u.step()
  assert len(slept) == 3 and all(s > 1.5 for s in slept)  # 1000 bytes at 500 B/s ~ 2 s each


def test_path_safety_in_the_receiver(tmp_path):
  for bad in ("../x/y", "a/../b", "/etc/passwd", "a/b/c", "a", "a\\b", "seg/", "/seg", "seg/name.part", "seg/name.part.json",
              "seg/.hidden", "seg/na me"):
    with pytest.raises(ProtocolError):
      split_rel(bad)
  assert split_rel("00000001--abc--0/qlog.zst") == ("00000001--abc--0", "qlog.zst")
  s = Store(tmp_path)
  with pytest.raises(ProtocolError):
    s.put_chunk("../evil/x", 3, 1000, 0, b"abc", hashlib.sha256(b"abc").hexdigest())
  assert not (tmp_path.parent / "evil").exists()


def test_receiver_rejects_wrong_sizes_and_indexes(tmp_path):
  s = Store(tmp_path, min_free=0)
  d = b"x" * 10
  h = hashlib.sha256(d).hexdigest()
  for args in ((10, 1000, 5, d, h), (10, 1000, 0, d[:5], hashlib.sha256(d[:5]).hexdigest()), (10, 0, 0, d, h)):
    with pytest.raises(ProtocolError):
      s.put_chunk("a/b", *args[:3], args[3], args[4])
  with pytest.raises(ProtocolError) as e:
    s.put_chunk("a/b", 10, 1000, 0, d, "0" * 64)
  assert e.value.status == 422
  with pytest.raises(ProtocolError) as e:
    s.finish("a/b", 10, 1000, h)  # nothing received yet
  assert e.value.status == 409


def test_a_file_with_its_real_name_is_never_overwritten_by_garbage(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 100)
  env.uploader().step()
  final = env.pc / "00000001--abc--0" / "qlog.zst"
  assert final.read_bytes() == data
  # a second device-side upload attempt of the same file (e.g. marker lost) finds it done and does not resend
  os.removexattr(env.dev / "00000001--abc--0" / "qlog.zst", up.UPLOADED_ATTR)
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == [] and final.read_bytes() == data


def test_status_file_and_no_secrets(env):
  make_file(env.dev / "00000001--abc--0" / "qlog.zst", 100)
  u = env.uploader()
  u.step()
  import json
  st = json.loads((env.dev.parent / "status.json").read_text())
  assert st["state"] == "uploaded" and st["files_uploaded"] == 1 and st["pending_files"] == 0


def test_real_chunk_size_with_a_multi_megabyte_file(env):
  from openpilot.sunnypilot.driveupload.client import CHUNK as REAL
  data = make_file(env.dev / "00000001--abc--0" / "fcamera.hevc", 2 * REAL + 12345, 7)
  u = up.DriveUploader(env.client(), env.dev, chunk=REAL, sleep=lambda s: None)
  assert u.step() == "uploaded"
  assert hashlib.sha256((env.pc / "00000001--abc--0" / "fcamera.hevc").read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest()


def test_a_crash_between_writing_a_chunk_and_recording_it_is_harmless(env):
  """The data was written but the manifest never saw it: the chunk is simply sent again, nothing is trusted unverified."""
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500)
  env.uploader(FlakyClient(env.client(), after=2)).step()
  manifest = env.pc / "00000001--abc--0" / "qlog.zst.part.json"
  import json
  m = json.loads(manifest.read_text())
  m["done"].pop("1")  # as if the process died right after writing chunk 1
  manifest.write_text(json.dumps(m))
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == [1, 2]
  assert (env.pc / "00000001--abc--0" / "qlog.zst").read_bytes() == data


def test_a_stale_file_with_the_same_name_and_size_is_replaced_not_trusted(env):
  """The PC holds an older file under the same name and size (an earlier run, an old copy): not 'done', sent again."""
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500, seed=3)
  stale = env.pc / "00000001--abc--0" / "qlog.zst"
  stale.parent.mkdir(parents=True)
  stale.write_bytes(bytes(reversed(data)))  # same size, other content
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == [0, 1, 2]  # everything was sent
  assert stale.read_bytes() == data  # replaced, after verification


def test_an_identical_file_already_on_the_pc_is_not_sent_again(env):
  data = make_file(env.dev / "00000001--abc--0" / "qlog.zst", 2500, seed=3)
  (env.pc / "00000001--abc--0").mkdir(parents=True)
  (env.pc / "00000001--abc--0" / "qlog.zst").write_bytes(data)  # e.g. from an earlier, interrupted marking
  counting = CountingClient(env.client())
  assert env.uploader(counting).step() == "uploaded"
  assert counting.chunks == []
  assert up.is_uploaded(env.dev / "00000001--abc--0" / "qlog.zst")

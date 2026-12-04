#!/usr/bin/env python3
# ruff: noqa: TID251  (wall-clock: file ages)
"""snjvirtual/sunnypilot: self-test of the drive upload from the device to the PC receiver, with synthetic files only.

  cd /data/openpilot && PYTHONPATH=/data/openpilot <openpilot python> tools/c3xl_receiver/device_selftest.py HOST:PORT [--grace 20]

Never touches real drives: it builds its own folder (/data/c3xl_upload_test) and uploads folders named
99999999--selftest-<random>-* (they stay on the PC: delete them there)
and removes everything it made on the device. Start the PC receiver with --abandon-grace-s 20 for the cleanup check.
Reaches the PC through tailscaled's HTTP proxy (like the real daemon). Prints one JSON line per check; the sha256 of
every file is printed so the PC's copy can be compared. Exit code 0 = all checks passed.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from openpilot.sunnypilot.driveupload import uploader as up
from openpilot.sunnypilot.driveupload.client import CHUNK, Client, UploadError
from openpilot.sunnypilot.tailscale_manager import OUTBOUND_PROXY

ROOT = Path("/data/c3xl_upload_test")


def out(check: str, ok: bool, **kw):
  print(json.dumps({"check": check, "ok": bool(ok), **kw}), flush=True)
  return ok


class Dropping(Client):
  """A Tailscale connection that drops after `after` chunks."""
  def __init__(self, inner: Client, after: int):
    self.__dict__.update(inner.__dict__)
    self.after, self.sent = after, 0

  def put_chunk(self, *a, **kw):
    if self.sent >= self.after:
      raise UploadError("unreachable", "connection dropped (test)")
    self.sent += 1
    super().put_chunk(*a, **kw)


def make(path: Path, size: int) -> str:
  path.parent.mkdir(parents=True, exist_ok=True)
  h = hashlib.sha256()
  with open(path, "wb") as f:
    left = size
    while left:
      b = os.urandom(min(left, 1 << 20))
      f.write(b)
      h.update(b)
      left -= len(b)
  t = time.time() - 120
  os.utime(path, (t, t))
  return h.hexdigest()


RUN = os.urandom(3).hex()  # every run uses its own folder names: files left on the PC by an earlier run can't interfere
A0, A1, GONE = (f"99999999--selftest-{RUN}-{n}" for n in ("a--0", "a--1", "gone--0"))


def main() -> int:
  ap = argparse.ArgumentParser()
  ap.add_argument("host")
  ap.add_argument("--key", default="")
  ap.add_argument("--grace", type=float, default=20.0, help="the receiver's --abandon-grace-s")
  ap.add_argument("--no-proxy", action="store_true", help="connect directly (PC tests on one machine)")
  a = ap.parse_args()
  client = Client(f"http://{a.host}", a.key, proxy="" if a.no_proxy else f"http://{OUTBOUND_PROXY}", timeout=30)
  ok = True
  shutil.rmtree(ROOT, ignore_errors=True)
  try:
    try:
      info = client.ping()
    except UploadError as e:
      return 0 if out("ping", False, error=str(e)) else 1
    ok &= out("ping", not info.get("paused"), receiver=info)
    if info.get("paused"):
      out("note", True, text="the receiver is paused: resume it and run again")
      return 1

    # 1. a drive of two segments, the connection drops in the middle of the big file, then it resumes
    sums = {
      A0 + "/qlog.zst": make(ROOT / A0 / "qlog.zst", 300_000),
      A0 + "/rlog.zst": make(ROOT / A0 / "rlog.zst", int(2.5 * CHUNK)),
      A1 + "/qlog.zst": make(ROOT / A1 / "qlog.zst", 0),
    }
    u = up.DriveUploader(Dropping(client, 2), ROOT, status_path=ROOT.parent / "c3xl_upload_test.json", mark=lambda p: None,
                         uploaded=lambda p: False)
    first = u.step()
    ok &= out("interrupted_midway", first == "waiting_pc", state=first)
    marks = set()
    u2 = up.DriveUploader(client, ROOT, mark=lambda p: marks.add(p.name), uploaded=lambda p: False)
    second = u2.step()
    ok &= out("resumed_and_finished", second == "uploaded" and u2.stats["files_uploaded"] == 3, state=second,
              files=u2.stats["files_uploaded"])
    for rel, digest in sums.items():
      st = client.status(rel, (ROOT / rel).stat().st_size, CHUNK, digest)
      ok &= out("pc_has_file", st.get("state") == "done", file=rel, sha256=digest, size=(ROOT / rel).stat().st_size)

    # 2. a half-sent drive whose files the device then deletes: the PC must drop the partial (after its grace period)
    part_rel = GONE + "/fcamera.hevc"
    make(ROOT / GONE / "fcamera.hevc", int(3.5 * CHUNK))
    u3 = up.DriveUploader(Dropping(client, 1), ROOT, mark=lambda p: None, uploaded=lambda p: p.parent.name != GONE)
    s3 = u3.step()
    st = client.status(part_rel, int(3.5 * CHUNK), CHUNK)
    ok &= out("partial_on_pc", s3 == "waiting_pc" and st.get("state") == "partial", have=st.get("have"))
    shutil.rmtree(ROOT / GONE)
    time.sleep(a.grace + 2)
    removed = client.inventory(up.listdir_by_creation(ROOT))
    st = client.status(part_rel, int(3.5 * CHUNK), CHUNK)
    ok &= out("partial_removed_after_device_deleted_drive", st.get("state") == "new" and any("fcamera" in r for r in removed),
              removed=removed)
    kept = client.status(A0 + "/rlog.zst", int(2.5 * CHUNK), CHUNK)
    ok &= out("complete_files_kept", kept.get("state") == "done")
  finally:
    shutil.rmtree(ROOT, ignore_errors=True)
    try:
      (ROOT.parent / "c3xl_upload_test.json").unlink()
    except OSError:
      pass
    out("cleaned_up_on_device", not ROOT.exists())
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())

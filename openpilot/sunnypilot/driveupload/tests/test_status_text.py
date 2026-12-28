# ruff: noqa: TID251
import json
import time

from openpilot.sunnypilot.driveupload import status_text as st

NOW = 1_000_000.0


def s(state, **kw):
  return {"state": state, "time": NOW - 5, **kw}


def test_every_daemon_state_has_a_word_and_colour():
  from openpilot.sunnypilot.driveupload.uploader import DriveUploader  # noqa: F401
  for state in ("not_configured", "idle", "uploaded", "uploading", "waiting_pc", "paused", "pc_full", "pc_limit", "auth_error", "stopped"):
    word, color = st.sidebar(s(state), NOW)
    assert word and color in ("good", "progress", "warning", "danger", "disabled")
  assert st.sidebar(s("paused"), NOW) == ("PAUSED", "warning")
  assert st.sidebar(s("uploading"), NOW) == ("SENDING", "progress")


def test_missing_unknown_or_stale_status_means_off():
  assert st.sidebar({}, NOW) == ("OFF", "disabled")
  assert st.sidebar({"state": "weird", "time": NOW}, NOW) == ("OFF", "disabled")
  assert st.sidebar({"state": "idle", "time": NOW - 3600}, NOW) == ("OFF", "disabled")  # the daemon is not running


def test_description_has_counts_while_sending():
  text = st.describe(s("uploading", pending_files=12, pending_bytes=480_000_000), NOW)
  assert "12 files" in text and "480 MB" in text
  assert "37 files" in st.describe(s("idle", files_uploaded=37), NOW)
  assert "PC" in st.describe(s("waiting_pc"), NOW)


def test_read_status_file(tmp_path):
  p = tmp_path / "DriveUpload.json"
  assert st.read_status(p) == {}
  p.write_text("not json")
  assert st.read_status(p) == {}
  p.write_text(json.dumps({"state": "idle", "time": time.time()}))
  assert st.sidebar(st.read_status(p)) == ("SYNCED", "good")


def test_daemon_states_are_all_known():
  """Every state the uploader/daemon can write is mapped (the daemon also writes not_configured)."""
  import re
  from pathlib import Path
  src = (Path(st.__file__).parent / "uploader.py").read_text() + (Path(st.__file__).parent / "driveuploadd.py").read_text()
  written = set(re.findall(r'write_status\(\s*"(\w+)"', src)) | set(re.findall(r'"(waiting_pc|paused|pc_full|pc_limit|auth_error|stopped)"', src))
  assert written <= set(st.STATES), written - set(st.STATES)

# ruff: noqa: TID251
"""The sidebar's PC metric: every Colors.NAME used in the sidebar must exist in ITS Colors class (a missing one crashed the
whole UI in a loop once), and the real update method must run for every upload state."""
import json
import re
import time
from pathlib import Path

import pytest

SIDEBAR = Path(__file__).resolve().parents[3] / "selfdrive/ui/layouts/sidebar.py"


def test_every_colour_the_sidebar_uses_exists():
  src = SIDEBAR.read_text()
  cls = src.split("class Colors:")[1].split("\n\n\n")[0]
  defined = set(re.findall(r"^\s+([A-Z_]+)\s*=", cls, re.M))
  used = set(re.findall(r"\bColors\.([A-Z_]+)", src))
  assert used <= defined, f"Colors has no {sorted(used - defined)}"


def test_upload_metric_updates_for_every_state(tmp_path, monkeypatch):
  try:
    import openpilot.selfdrive.ui.layouts.sidebar as sb
  except Exception as e:  # no raylib on this machine
    pytest.skip(f"sidebar not importable here: {type(e).__name__}")
  from openpilot.sunnypilot.driveupload import status_text as st

  class Metric:
    def update(self, *a):
      self.args = a

  class Fake:
    pass

  for state in list(st.STATES) + ["something_new"]:
    p = tmp_path / "DriveUpload.json"
    p.write_text(json.dumps({"state": state, "time": time.time(), "pending_files": 3, "pending_bytes": 5_000_000}))
    monkeypatch.setattr(st, "STATUS_FILE", p)
    fake = Fake()
    fake._upload_read_at = -1e9
    fake._connect_status = Metric()
    sb.Sidebar._update_upload_status(fake)
    assert fake._connect_status.args[0] == "PC" and fake._connect_status.args[1]

"""Off the device the prebuilt (ARM) params/msgq libraries don't load: use tools/ui_svg_kit's stand-ins there."""
import ctypes
import sys
from pathlib import Path

import pytest

try:
  ctypes.CDLL(str(Path(__file__).resolve().parents[3] / "common/libparams_c.so"))
except OSError:
  sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools/ui_svg_kit"))
  import stubs
  stubs.install()

@pytest.fixture(autouse=True)
def _own_mapbox_usage(tmp_path, monkeypatch):
  """No test reads or writes the device's real Mapbox request counts (/data/params_extra): each gets its own meter and files."""
  from openpilot.sunnypilot.navd import mapbox_usage
  monkeypatch.setattr(mapbox_usage, "EXTRA_PARAMS_DIR", tmp_path)
  monkeypatch.setattr(mapbox_usage, "_blocked_cache", {})
  monkeypatch.setattr(mapbox_usage, "_shared", mapbox_usage.UsageMeter(path=tmp_path / "MapboxUsage.json", limits_path=tmp_path / "MapboxLimits.json"))


@pytest.fixture(autouse=True)
def _own_route_cache(tmp_path, monkeypatch):
  """navd's kept route (/dev/shm on the device) is per test: no test picks up another's route."""
  monkeypatch.setenv("NAV_ROUTE_CACHE", str(tmp_path / "nav_route.json"))

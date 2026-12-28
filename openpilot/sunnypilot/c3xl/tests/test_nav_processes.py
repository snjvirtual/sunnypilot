"""snjvirtual C3XL: the map picture (mapbox_map) runs only for the old panel, the map tiles (maptiled) only for the full-screen map."""
import pytest


@pytest.fixture
def pc(monkeypatch, tmp_path):
  monkeypatch.setenv("PARAMS_EXTRA_DIR", str(tmp_path))
  pytest.importorskip("openpilot.system.manager.process_config")
  from openpilot.sunnypilot.c3xl import settings
  monkeypatch.setattr(settings, "EXTRA", tmp_path)
  from openpilot.system.manager import process_config
  return process_config, settings


class Params:
  def __init__(self, nav):
    self.nav = nav

  def get_bool(self, key):
    return self.nav if key == "NavigationEnabled" else False


def test_map_processes_follow_their_switches(pc):
  process_config, settings = pc
  on, off = Params(True), Params(False)
  assert settings.new_nav_ui_enabled()  # on by default
  assert not process_config.nav_map_picture(True, on, None)
  assert not process_config.nav_full_screen_map(True, on, None)
  settings.set_new_nav_ui_enabled(False)
  assert process_config.nav_map_picture(True, on, None) and not process_config.nav_map_picture(True, off, None)
  settings.set_nav_fullscreen_enabled(True)
  assert process_config.nav_full_screen_map(True, on, None) and not process_config.nav_full_screen_map(True, off, None)


def test_late_processes_wait_after_boot(pc, monkeypatch):
  process_config, _ = pc
  run = process_config.after_boot(60, process_config.always_run)
  monkeypatch.setattr(process_config.time, "monotonic", lambda: process_config._MANAGER_START + 10)
  assert not run(False, Params(True), None)
  monkeypatch.setattr(process_config.time, "monotonic", lambda: process_config._MANAGER_START + 61)
  assert run(False, Params(True), None)
  offroad = process_config.after_boot(1, process_config.only_offroad)
  assert offroad(False, Params(True), None) and not offroad(True, Params(True), None)  # still stops onroad
  late = {p.name for p in process_config.procs if getattr(p.should_run, "__name__", "").find("_after_") > 0}
  assert {"nav_local", "native_rebuild", "driveuploadd", "speedcam_updater", "dashcam"} <= late
  assert not late & {"ui", "pandad", "controlsd", "selfdrived", "camerad", "modeld", "powerlogd", "c3xl_trial"}


def test_gps_and_navigation_start_late_on_the_c3xl_only(pc, monkeypatch):
  process_config, _ = pc
  run = process_config.always_run
  monkeypatch.setattr(process_config, "C3XL", True)
  late = process_config.c3xl_late(15, run)
  monkeypatch.setattr(process_config.time, "monotonic", lambda: process_config._MANAGER_START + 5)
  assert not late(True, Params(True), None)
  monkeypatch.setattr(process_config.time, "monotonic", lambda: process_config._MANAGER_START + 16)
  assert late(True, Params(True), None)
  monkeypatch.setattr(process_config, "C3XL", False)
  assert process_config.c3xl_late(15, run) is run  # other devices: stock timing


def test_which_services_start_late():
  from pathlib import Path
  src = (Path(__file__).resolve().parents[3] / "system/manager/process_config.py").read_text()
  for name, delay in (("pigeond", 15), ("ubloxd", 15), ("qcomgpsd", 15), ("gps_fuser", 15), ("navd_c3xl", 20), ("speedcamd", 20),
                      ("mapbox_speed", 25), ("mapd_manager", 30), ("sourcelogd", 35), ("tailscale", 15), ("tombstoned", 30),
                      ("statsd", 30), ("models_manager", 30), ("deleter", 45), ("modeld_warmup", 45), ("updated", 60)):
    line = next(line for line in src.splitlines() if f'"{name}"' in line)
    assert f"c3xl_late({delay}," in line, name
  for name in ("pandad", "controlsd", "selfdrived", "card", "camerad", "modeld", "ui", "radard", "plannerd", "locationd", "hardwared", "c3xl_trial"):
    line = next(line for line in src.splitlines() if f'"{name}"' in line and "Process(" in line)
    assert "c3xl_late" not in line and "after_boot" not in line, name

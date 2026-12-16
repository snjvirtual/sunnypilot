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

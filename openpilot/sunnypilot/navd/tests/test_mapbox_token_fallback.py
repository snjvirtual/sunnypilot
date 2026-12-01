"""snjvirtual/sp: the Mapbox token falls back to a file when the MapboxToken key isn't in the prebuilt libparams."""
import sys
import types

import pytest


class UnknownKeyName(Exception):
  pass


class FakeParams:
  def get(self, key):
    raise UnknownKeyName(key)
  def put(self, key, value, block=False):
    raise UnknownKeyName(key)
  def remove(self, key):
    raise UnknownKeyName(key)


@pytest.fixture
def mapbox(monkeypatch, tmp_path):
  fake = types.ModuleType("openpilot.common.params")
  fake.Params = FakeParams
  fake.UnknownKeyName = UnknownKeyName
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake)
  from openpilot.sunnypilot.navd import mapbox as m
  monkeypatch.setattr(m, "EXTRA_PARAMS_DIR", tmp_path)
  return m


def test_token_roundtrip_in_file(mapbox, tmp_path):
  assert mapbox.get_mapbox_token() is None
  mapbox.put_mapbox_token("pk.abc.def")
  assert mapbox.get_mapbox_token() == "pk.abc.def"
  assert (tmp_path / "MapboxToken").read_text() == "pk.abc.def"
  mapbox.remove_mapbox_token()
  assert mapbox.get_mapbox_token() is None

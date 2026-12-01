"""Use the actual checkout sources, with no patch application or shadow source tree."""

from pathlib import Path

import pytest
from openpilot.sunnypilot.speed_limits import vision as vision_module, country as country_module


@pytest.fixture(scope='session')
def candidate():
  return Path(vision_module.__file__).resolve().parents[3]


@pytest.fixture(scope='session')
def vision():
  return vision_module


@pytest.fixture(scope='session')
def country():
  return country_module


# snjvirtual/sp: tests of fork-only features that this branch deliberately doesn't port.
_NOT_PORTED = {
  "test_chain.py": ("cristianku's resolver/SLA rewrite (Smartspeed sources 5/6) isn't ported: here the camera's limit "
                    "fills the car source instead (speed_limit/vision_slot.py, tests/test_vision_slot.py); this "
                    "harness only fakes the fork resolver's inputs"),
  "test_daemon.py::test_full_stream_only_with_the_switch_and_the_stream": "full-resolution reading disabled on the C3XL",
  "test_daemon.py::test_full_planes_of_the_same_frame_only": "full-resolution reading disabled on the C3XL",
  "test_brain.py::test_the_published_brain_still_loads": ("upstream test expects the older brain picture (road_type); "
                                                          "the pinned models 92daba9 use the 'brain' picture"),
}
_CHAIN_PORTED_OK = {"test_schema_roundtrip_old_and_new_logs"}  # holds here: checks the speedVisionSP schema


def pytest_collection_modifyitems(config, items):
  import pytest
  for item in items:
    file_and_name = f"{item.path.name}::{item.originalname}"
    reason = _NOT_PORTED.get(file_and_name)
    if reason is None and item.path.name == "test_chain.py" and item.originalname not in _CHAIN_PORTED_OK:
      reason = _NOT_PORTED["test_chain.py"]
    if reason:
      item.add_marker(pytest.mark.skip(reason=f"snjvirtual/sp: {reason}"))

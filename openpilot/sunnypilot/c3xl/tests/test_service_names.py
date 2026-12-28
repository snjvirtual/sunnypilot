"""
snjvirtual C3XL: every service the code subscribes to or reads by name exists in cereal's SERVICE_LIST. SubMaster looks each one up
when it is built, so a name that isn't there (the C3XL branch once used upstream's newer `livePose`, called `deviceMotion` in this
cereal) crashes the process at start, and the manager restarts it over and over. Unit tests with SubMaster stand-ins can't see that.
"""
import re
from pathlib import Path

from openpilot.cereal.services import SERVICE_LIST

ROOT = Path(__file__).resolve().parents[3]  # openpilot/
SCANNED = ("selfdrive", "sunnypilot", "system")  # what runs on the device
LIST_CALL = re.compile(r"\b(?:SubMaster|PubMaster)\(\s*\[([^\]]*)\]", re.S)
NAMED = re.compile(r"\bsm\[['\"](\w+)['\"]\]|\bsm\.(?:alive|updated|recv_time|seen|logMonoTime|valid)\[['\"](\w+)['\"]\]")
OPTIONAL = re.compile(r"['\"](\w+)['\"] in (?:self\.)?sm\.data")  # read only when this branch's cereal has it
SERVICE_TUPLES = re.compile(r"^\w*(?:SERVICES|SERVICE)\s*=\s*[\(\[]?([^\n]*)", re.M)
STRING = re.compile(r"['\"](\w+)['\"]")


def sources():
  for top in SCANNED:
    for path in sorted((ROOT / top).rglob("*.py")):
      if "/tests/" in str(path) or "/test/" in str(path) or path.name.startswith("test_"):
        continue
      yield path


def names_in(text: str) -> set[str]:
  names = set()
  for block in LIST_CALL.findall(text):
    names |= set(STRING.findall(block))
  for a, b in NAMED.findall(text):
    names.add(a or b)
  for line in SERVICE_TUPLES.findall(text):
    names |= set(STRING.findall(line))
  return names - set(OPTIONAL.findall(text))


def test_every_named_service_exists():
  unknown = {}
  for path in sources():
    missing = sorted(n for n in names_in(path.read_text(errors="ignore")) if n not in SERVICE_LIST)
    if missing:
      unknown[str(path.relative_to(ROOT))] = missing
  assert unknown == {}


def test_the_scan_sees_the_c3xl_subscriptions():
  text = (ROOT / "selfdrive/modeld/modeld.py").read_text()
  assert {"navRouteSP", "deviceMotion"} <= names_in(text)
  assert "livePose" not in SERVICE_LIST  # the name this guards against

"""
snjvirtual/sp: which alert sounds the C3XL's hardware beeper (GPIO 42, beep.py) plays, edited from
Settings > Visuals > Alert Beeper. Stored as JSON in /data/params_extra/BeepAlerts.json because new param keys can't be
added to this prebuilt build's libparams. BeepEnabled stays the master switch. Stdlib only (used by the UI and beep.py).
"""
import json
import os
from pathlib import Path

EXTRA_PARAMS_DIR = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
SETTINGS_FILE = EXTRA_PARAMS_DIR / "BeepAlerts.json"
TEST_FILE = EXTRA_PARAMS_DIR / "BeepTest"  # the UI's "test" button writes an alert name here; beep.py plays it once

# AudibleAlert name -> (title, description, default, beep pattern as a list of (on_s, off_s))
ALERTS: dict[str, tuple[str, str, bool, list[tuple[float, float]]]] = {
  "engage": ("Engage", "sunnypilot engaged.", True, [(0.05, 0.0)]),
  "disengage": ("Disengage", "sunnypilot disengaged.", True, [(0.01, 0.01)] * 2),
  "refuse": ("Refuse", "Engagement refused (a condition isn't met).", True, [(0.01, 0.01)] * 3),
  "warningSoft": ("Warning", "Soft warnings, e.g. a fault asking you to take over soon.", True, [(0.01, 0.01)] * 3),
  "warningImmediate": ("Take Control Immediately", "Critical alerts: take control of the car now.", True,
                       [(0.03, 0.03)] * 5),
  "prompt": ("Prompt", "Prompts that need your attention (e.g. steer saturated, speed limit changed).", True,
             [(0.01, 0.01)] * 3),
  "promptRepeat": ("Repeating Prompt", "Prompts that repeat until acted on.", True, [(0.01, 0.01)] * 3),
  "promptDistracted": ("Attention Prompt", "Driver attention prompts (steering-wheel touch reminders).", True,
                       [(0.01, 0.01)] * 3),
  # ~2 s tune: three short beeps, a pause, one long beep
  "speedCamera": ("Speed Camera", "A speed camera on your road is ahead and you're over its limit by more than the margin.",
                  True, [(0.12, 0.12), (0.12, 0.12), (0.12, 0.35), (0.8, 0.0)]),
}


def defaults() -> dict[str, bool]:
  return {name: spec[2] for name, spec in ALERTS.items()}


def load(path: Path = SETTINGS_FILE) -> dict[str, bool]:
  settings = defaults()
  try:
    stored = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return settings
  if isinstance(stored, dict):
    settings.update({k: bool(v) for k, v in stored.items() if k in ALERTS})
  return settings


def save(settings: dict[str, bool], path: Path = SETTINGS_FILE) -> None:
  clean = {k: bool(settings.get(k, v)) for k, v in defaults().items()}
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  tmp.write_text(json.dumps(clean, indent=1), encoding="utf-8")
  os.replace(tmp, path)


def set_alert(name: str, enabled: bool, path: Path = SETTINGS_FILE) -> dict[str, bool]:
  settings = load(path)
  if name in ALERTS:
    settings[name] = bool(enabled)
    save(settings, path)
  return settings


def request_test(name: str, path: Path = TEST_FILE) -> None:
  if name in ALERTS:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(name, encoding="utf-8")


def take_test_request(path: Path = TEST_FILE) -> str | None:
  try:
    name = path.read_text(encoding="utf-8").strip()
    path.unlink(missing_ok=True)
  except OSError:
    return None
  return name if name in ALERTS else None

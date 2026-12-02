#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: read-only check of navigation, GPS and map speed limits on the device. Prints no token, PIN or
position (only whether they exist). Run on the device:  cd /data/openpilot && python3 tools/c3xl_nav_diag.py
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:  # openpilot's own python has zmq/capnp; an SSH shell's python3 may not: re-run with it
  import zmq  # noqa: F401
except ImportError:
  for candidate in ("/usr/local/venv/bin/python3", "/usr/local/venv/bin/python"):
    if os.path.exists(candidate) and os.path.realpath(candidate) != os.path.realpath(sys.executable):
      os.execv(candidate, [candidate, *sys.argv])
EXTRA = Path("/data/params_extra")


def sh(cmd: str) -> str:
  try:
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=20).stdout.strip()
  except Exception as e:
    return f"({type(e).__name__})"


def section(title: str) -> None:
  print(f"\n== {title}")


section("build")
print("HEAD", sh("git -C /data/openpilot rev-parse --short HEAD"), "| origin", sh("git -C /data/openpilot remote get-url origin"),
      "| branch", sh("git -C /data/openpilot rev-parse --abbrev-ref HEAD"))

section("processes")
for name in ("navd", "mapbox_map", "local_server", "mapbox_speed", "mapd_manager", "qcomgpsd", "ubloxd", "pigeond", "gps_fuser"):
  print(f"{name:14s}", "running" if sh(f"pgrep -f 'openpilot.*{name}' | head -1") else "-")
print(f"{'mapd (binary)':14s}", "running" if sh("pgrep -f '/mapd' | grep -v grep | head -1") else "-")

section("GPS hardware")
print("/dev/ttyHS0 (u-blox):", os.path.exists("/dev/ttyHS0"), "| use-quectel-gps:", os.path.exists("/persist/comma/use-quectel-gps"))

section("params")
try:
  from openpilot.common.params import Params
  p = Params()
  for key in ("IsOnroad", "NavigationEnabled", "UbloxAvailable", "LanguageSetting", "SpeedLimitMode", "SpeedLimitPolicy",
              "OsmLocal", "OsmLocationName", "OsmStateName", "OsmDownloadedDate", "OsmDbUpdatesCheck"):
    try:
      print(f"{key:20s}", p.get(key))
    except Exception as e:
      print(f"{key:20s}", f"({type(e).__name__})")
  print(f"{'NavDestination':20s}", "set" if p.get("NavDestination") else "none")
  mem = Params("/dev/shm/params")
  for key in ("MapSpeedLimit", "RoadName", "NextMapSpeedLimit"):
    try:
      print(f"shm {key:16s}", mem.get(key))
    except Exception as e:
      print(f"shm {key:16s}", f"({type(e).__name__})")
  print(f"shm {'LastGPSPosition':16s}", "present" if mem.get("LastGPSPosition") else "none")
except Exception as e:
  print("params unavailable:", type(e).__name__, e)

section("files")
token = ""
try:
  token = (EXTRA / "MapboxToken").read_text().strip()
  print("MapboxToken: present, length", len(token), "| starts with pk.:", token.startswith("pk."),
        "| modified", time.ctime((EXTRA / "MapboxToken").stat().st_mtime))
except OSError:
  print("MapboxToken: MISSING")
try:
  print("NavStatus.json:", json.loads((EXTRA / "NavStatus.json").read_text()))
except (OSError, ValueError):
  print("NavStatus.json: missing (navd from this build not running yet)")
try:
  from openpilot.sunnypilot.mapd import MAPD_PATH
  from openpilot.common.hardware.hw import Paths
  print("mapd binary:", MAPD_PATH, "exists" if os.path.exists(MAPD_PATH) else "MISSING")
  root = Paths.mapd_root()
  print("mapd root:", root, "| offline data:", sh(f"du -sh {root}/offline 2>/dev/null | cut -f1") or "none",
        "| files:", sh(f"find {root}/offline -type f 2>/dev/null | wc -l"))
except Exception as e:
  print("mapd paths:", type(e).__name__)

section("logger rebuild and Tailscale")
for name in ("NativeRebuild.json", "TailscaleStatus.json"):
  try:
    data = json.loads((EXTRA / name).read_text())
    data.pop("log_tail", None)
    print(f"{name}:", data)
  except (OSError, ValueError):
    print(f"{name}: none")
print("Tailscale enabled:", (EXTRA / "TailscaleEnabled").exists(), "| installed:", os.path.exists("/data/tailscale/bin/tailscaled"))

section("Mapbox (with the saved token; the token is not printed)")
if token:
  import requests
  try:
    r = requests.get("https://api.mapbox.com/tokens/v2", params={"access_token": token}, timeout=10)
    print("token check:", r.status_code, r.json().get("code"))
  except Exception as e:
    print("token check failed:", type(e).__name__)
  try:  # a fixed test route in Taipei (Taipei Main Station -> Taipei 101), not the car's position
    r = requests.get("https://api.mapbox.com/directions/v5/mapbox/driving-traffic/121.5170,25.0478;121.5654,25.0340",
                     params={"access_token": token, "overview": "false"}, timeout=10)
    body = r.json()
    print("test route:", r.status_code, body.get("code"), body.get("message", ""),
          f"{body['routes'][0]['distance'] / 1000:.1f} km" if body.get("routes") else "")
  except Exception as e:
    print("test route failed:", type(e).__name__)
else:
  print("skipped: no token")

section("messages for 5 s (counts / valid / fix; no positions)")
try:
  import openpilot.cereal.messaging as messaging
  services = ["gpsLocation", "gpsLocationExternal", "gpsLocationSP", "navInstruction", "navRoute", "liveMapDataSP",
              "mapboxSpeedLimitSP"]
  sm = messaging.SubMaster(services)
  counts = dict.fromkeys(services, 0)
  end = time.monotonic() + 5
  while time.monotonic() < end:
    sm.update(100)
    for s in services:
      counts[s] += int(sm.updated[s])
  for s in services:
    extra = ""
    if counts[s]:
      m = sm[s]
      if hasattr(m, "hasFix"):
        extra = f"hasFix={m.hasFix}"
      if s == "liveMapDataSP":
        extra = f"speedLimit={m.speedLimit:.1f} valid={m.speedLimitValid} road={'yes' if m.roadName else 'no'}"
      if s == "mapboxSpeedLimitSP":
        extra = f"speedLimit={m.speedLimit:.1f} valid={m.valid} status={m.status} requests={m.requests}"
      if s == "navInstruction":
        extra = f"primary={'yes' if m.maneuverPrimaryText else 'no'}"
      if s == "navRoute":
        extra = f"points={len(m.coordinates)}"
    print(f"{s:20s} n={counts[s]:3d} valid={sm.valid[s]} {extra}")
except Exception as e:
  print("messaging unavailable:", type(e).__name__, e)

section("recent navd / mapd log lines")
print(sh("grep -h -iE 'navd|Mapbox|route|mapd' /tmp/launch_log 2>/dev/null | tail -15") or "(none in /tmp/launch_log)")

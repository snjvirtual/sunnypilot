import os
import operator
import platform
import time

from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.common.hardware import PC, COMMA_HARDWARE
from openpilot import jetlink_adapter
from openpilot.system.manager.process import PythonProcess, RestartingPythonProcess, NativeProcess, DaemonProcess
from openpilot.common.hardware.hw import Paths

from openpilot.sunnypilot.mapd import MAPD_PATH

from openpilot.sunnypilot.models.helpers import get_active_model_runner

WEBCAM = os.getenv("USE_WEBCAM") is not None
C3XL = os.getenv("C3XL") == "1"  # snjvirtual: Comma 3XL (launch_env.sh): no cabin camera, mic, or sunnylink

def driverview(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started or params.get_bool("IsDriverViewEnabled")

def notcar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and CP.notCar

def iscar(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not CP.notCar

def logging(started: bool, params: Params, CP: car.CarParams) -> bool:
  run = (not CP.notCar) or not params.get_bool("DisableLogging")
  # snjvirtual C3XL: only while the car is on (started): nothing is logged parked, with the car off, or with no car connected
  return started and run

def started_or_c3xl(started: bool, params: Params, CP: car.CarParams) -> bool:
  """The system-side logs (process stats, journal) run only while the car is on, like the rest of the logs."""
  return started

def ublox_available() -> bool:
  return os.path.exists('/dev/ttyHS0') and not os.path.exists('/persist/comma/use-quectel-gps')

def ublox(started: bool, params: Params, CP: car.CarParams) -> bool:
  use_ublox = ublox_available()
  if use_ublox != params.get_bool("UbloxAvailable"):
    params.put_bool("UbloxAvailable", use_ublox, block=True)
  # C3XL: kept running offroad too, so the receiver has a fix when the drive starts
  return (started or C3XL) and use_ublox

def joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("JoystickDebugMode")

def not_joystick(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("JoystickDebugMode")

def long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("LongitudinalManeuverMode")

def lat_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("LateralManeuverMode")

def not_long_maneuver(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not params.get_bool("LongitudinalManeuverMode")

def qcomgps(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and not ublox_available()

def always_run(started: bool, params: Params, CP: car.CarParams) -> bool:
  return True

def only_onroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started

def navigation(started: bool, params: Params, CP: car.CarParams) -> bool:
  return started and params.get_bool("NavigationEnabled")

def navigation_offroad_too(started: bool, params: Params, CP: car.CarParams) -> bool:
  """C3XL: navigation runs whenever Navigation (Alpha) is on, so a destination can be set and routed while parked."""
  return params.get_bool("NavigationEnabled")

def nav_map_picture(started: bool, params: Params, CP: car.CarParams) -> bool:
  """C3XL: the map picture beside the instructions (mapbox_map) is only for the old panel: not with Settings > Display > New UI."""
  from openpilot.sunnypilot.c3xl import settings as c3xl_settings
  return navigation_offroad_too(started, params, CP) and not c3xl_settings.new_nav_ui_enabled()

def nav_full_screen_map(started: bool, params: Params, CP: car.CarParams) -> bool:
  """C3XL: map tiles (maptiled) only for Settings > Display > Full-Screen Navigation Map."""
  from openpilot.sunnypilot.c3xl import settings as c3xl_settings
  return navigation_offroad_too(started, params, CP) and c3xl_settings.nav_fullscreen_enabled()

# C3XL: the manager starts every process it may at once, and each Python one spends a second or two of CPU on its imports. The
# ones nothing needs right after boot start later, so the UI, the cameras, the panda and the driving stack come up first.
_MANAGER_START = time.monotonic()

def after_boot(seconds: float, cond):
  def run(started: bool, params: Params, CP: car.CarParams) -> bool:
    return time.monotonic() - _MANAGER_START >= seconds and cond(started, params, CP)
  run.__name__ = f"{cond.__name__}_after_{seconds:.0f}s"
  return run

def c3xl_late(seconds: float, cond):
  """C3XL: after_boot on the C3XL (GPS and navigation start after the driving stack, so their start-ups don't make it lag);
  other devices keep the stock timing."""
  return after_boot(seconds, cond) if C3XL else cond

def only_offroad(started: bool, params: Params, CP: car.CarParams) -> bool:
  return not started

def drive_upload_ok(started: bool, params: Params, CP: car.CarParams) -> bool:
  """C3XL: drives and logs go to the PC over Tailscale when parked, and also while driving with Onroad Uploads on."""
  return (not started) or params.get_bool("OnroadUploads")

def livestream(started: bool, params: Params, CP: car.CarParams) -> bool:
  return params.get_bool("IsLiveStreaming")

def use_copyparty(started, params, CP: car.CarParams) -> bool:
  return bool(params.get_bool("EnableCopyparty"))

def sunnylink_ready_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for sunnylink_ready to match the process manager signature."""
  from openpilot.sunnypilot.sunnylink.utils import sunnylink_ready
  return sunnylink_ready(params)

def sunnylink_need_register_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for sunnylink_need_register to match the process manager signature."""
  from openpilot.sunnypilot.sunnylink.utils import sunnylink_need_register
  return sunnylink_need_register(params)

def use_sunnylink_uploader_shim(started, params, CP: car.CarParams) -> bool:
  """Shim for use_sunnylink_uploader to match the process manager signature."""
  from openpilot.sunnypilot.sunnylink.utils import use_sunnylink_uploader
  return use_sunnylink_uploader(params)

def is_tinygrad_model(started, params, CP: car.CarParams) -> bool:
  """Check if the active model runner is tinygrad."""
  return bool(get_active_model_runner(params, not started) == custom.ModelManagerSP.Runner.tinygrad)

def is_stock_model(started, params, CP: car.CarParams) -> bool:
  """Check if the active model runner is stock."""
  return bool(get_active_model_runner(params, not started) == custom.ModelManagerSP.Runner.stock)

def mapd_ready(started: bool, params: Params, CP: car.CarParams) -> bool:
  return bool(os.path.exists(Paths.mapd_root()))

def uploader_ready(started: bool, params: Params, CP: car.CarParams) -> bool:
  if not params.get_bool("OnroadUploads"):
    return only_offroad(started, params, CP)

  return always_run(started, params, CP)

def or_(*fns):
  return lambda *args: operator.or_(*(fn(*args) for fn in fns))

def and_(*fns):
  return lambda *args: operator.and_(*(fn(*args) for fn in fns))

procs = [
  DaemonProcess("manage_athenad", "openpilot.system.athena.manage_athenad", "AthenadPid", always_run, enabled=not C3XL),  # no comma connect

  NativeProcess("loggerd", "openpilot/system/loggerd", ["./loggerd"], logging),
  NativeProcess("encoderd", "openpilot/system/loggerd", ["./encoderd"], only_onroad),
  NativeProcess("stream_encoderd", "openpilot/system/loggerd", ["./encoderd", "--stream"], or_(livestream, notcar)),
  PythonProcess("logmessaged", "openpilot.system.logmessaged", always_run),

  NativeProcess("camerad", "openpilot/system/camerad", ["./camerad"], or_(driverview, livestream), enabled=not WEBCAM),
  PythonProcess("webcamerad", "openpilot.system.camerad.webcam.camerad", driverview, enabled=WEBCAM),
  PythonProcess("proclogd", "openpilot.system.proclogd", started_or_c3xl, enabled=platform.system() != "Darwin"),
  PythonProcess("journald", "openpilot.system.journald", started_or_c3xl, platform.system() != "Darwin"),
  PythonProcess("micd", "openpilot.system.micd", iscar, enabled=not C3XL),
  PythonProcess("timed", "openpilot.system.timed", always_run, enabled=not PC),

  PythonProcess("modeld", "openpilot.selfdrive.modeld.modeld", and_(only_onroad, is_stock_model)),
  RestartingPythonProcess(jetlink_adapter.OWNER, "openpilot.jetlink_adapter", jetlink_adapter.should_run),  # Jetlink gadget owner
  # C3XL: upstream's navd/mapsd need comma's servers (route proxy, map tiles, destination from comma connect). Our
  # Mapbox-only navigation takes their place (below); both publish navInstruction/navRoute, so only one may run.
  PythonProcess("navd", "openpilot.selfdrive.navigation.navd", navigation, enabled=not C3XL),
  PythonProcess("mapsd", "openpilot.selfdrive.navigation.mapsd", navigation, enabled=not C3XL),
  # snjvirtual C3XL: Navigation (Alpha) with your Mapbox token (/data/params_extra/MapboxToken); routes before driving
  PythonProcess("navd_c3xl", "openpilot.sunnypilot.navd.navd", c3xl_late(20, navigation_offroad_too), enabled=C3XL),
  # the map image beside the instructions (Mapbox Static Images on the "phone_navi" stream the old panel shows; not with the New UI)
  PythonProcess("mapbox_map", "openpilot.sunnypilot.navd.mapbox_map", c3xl_late(30, nav_map_picture), enabled=C3XL),
  # snjvirtual C3XL: fills the tile cache of the full-screen navigation map (runs only with the switch in Settings > Display on)
  PythonProcess("maptiled", "openpilot.sunnypilot.navd.maptiled", c3xl_late(30, nav_full_screen_map), enabled=C3XL),
  # destination page on the local network / Tailscale: http://<device>:8099, PIN protected
  PythonProcess("nav_local", "openpilot.sunnypilot.navd.local_server", after_boot(30, navigation_offroad_too), enabled=C3XL),
  # snjvirtual C3XL: Mapbox's speed limit of the road (Map Matching), the fallback of OSM's in the map source
  PythonProcess("mapbox_speed", "openpilot.sunnypilot.navd.mapbox_speed", c3xl_late(25, only_onroad), enabled=C3XL),
  # snjvirtual C3XL: per-second internet / OSM / Mapbox / camera speed-limit record into each segment folder
  PythonProcess("sourcelogd", "openpilot.sunnypilot.navd.sourcelogd", c3xl_late(35, only_onroad), enabled=C3XL),
  # snjvirtual/sunnypilot: rebuilds loggerd on the device (offroad) when services.py has services it doesn't log
  PythonProcess("native_rebuild", "openpilot.sunnypilot.native_rebuild", after_boot(120, only_offroad), enabled=C3XL),
  # snjvirtual/sunnypilot: drives and logs to the PC over Tailscale (chunks, checksums, resumable); PC side: tools/c3xl_receiver
  PythonProcess("driveuploadd", "openpilot.sunnypilot.driveupload.driveuploadd", after_boot(60, drive_upload_ok), enabled=C3XL),
  # snjvirtual/sunnypilot: the power diary (panda voltage/ignition once a second, power-loss detection), parked or driving
  PythonProcess("powerlogd", "openpilot.sunnypilot.c3xl.powerdiary", always_run, enabled=C3XL),
  # snjvirtual C3XL: Taiwan speed-camera warnings (data.gov.tw 7320): list kept up to date whenever online, detection onroad
  PythonProcess("speedcam_updater", "openpilot.sunnypilot.speedcam.updater", after_boot(90, always_run), enabled=C3XL),
  PythonProcess("speedcamd", "openpilot.sunnypilot.speedcam.speedcamd", c3xl_late(20, only_onroad), enabled=C3XL),
  PythonProcess("dmonitoringmodeld", "openpilot.selfdrive.modeld.dmonitoringmodeld", driverview, enabled=(WEBCAM or not PC) and not C3XL),
  # C3XL: driver monitoring off (as Mr-One's branch): no driver camera model, no wheel-touch policy; the stub publishes
  # "no alert" in dmonitoringd's place so selfdrived's process/comm checks stay on
  PythonProcess("c3xl_dm_stub", "openpilot.sunnypilot.c3xl.dm_stub", driverview, enabled=C3XL),

  PythonProcess("sensord", "openpilot.system.sensord.sensord", only_onroad, enabled=not PC),
  PythonProcess("ui", "openpilot.selfdrive.ui.ui", always_run),
  PythonProcess("soundd", "openpilot.selfdrive.ui.soundd", driverview),
  PythonProcess("locationd", "openpilot.selfdrive.locationd.locationd", only_onroad),
  NativeProcess("_pandad", "openpilot/selfdrive/pandad", ["./pandad"], always_run, enabled=False),
  PythonProcess("calibrationd", "openpilot.selfdrive.locationd.calibrationd", only_onroad),
  PythonProcess("torqued", "openpilot.selfdrive.locationd.torqued", only_onroad),
  PythonProcess("controlsd", "openpilot.selfdrive.controls.controlsd", and_(not_joystick, iscar)),
  PythonProcess("joystickd", "openpilot.tools.joystick.joystickd", or_(joystick, notcar)),
  PythonProcess("selfdrived", "openpilot.selfdrive.selfdrived.selfdrived", only_onroad),
  PythonProcess("card", "openpilot.selfdrive.car.card", only_onroad),
  PythonProcess("deleter", "openpilot.system.loggerd.deleter", c3xl_late(45, always_run)),
  PythonProcess("dmonitoringd", "openpilot.selfdrive.monitoring.dmonitoringd", driverview, enabled=(WEBCAM or not PC) and not C3XL),
  PythonProcess("qcomgpsd", "openpilot.system.qcomgpsd.qcomgpsd", c3xl_late(15, qcomgps), enabled=COMMA_HARDWARE),
  PythonProcess("pandad", "openpilot.selfdrive.pandad.pandad", always_run),
  PythonProcess("paramsd", "openpilot.selfdrive.locationd.paramsd", only_onroad),
  PythonProcess("lagd", "openpilot.selfdrive.locationd.lagd", only_onroad),
  PythonProcess("ubloxd", "openpilot.system.ubloxd.ubloxd", c3xl_late(15, ublox), enabled=COMMA_HARDWARE),
  PythonProcess("pigeond", "openpilot.system.ubloxd.pigeond", c3xl_late(15, ublox), enabled=COMMA_HARDWARE),
  PythonProcess("plannerd", "openpilot.selfdrive.controls.plannerd", not_long_maneuver),
  PythonProcess("maneuversd", "openpilot.tools.longitudinal_maneuvers.maneuversd", long_maneuver),
  PythonProcess("lateral_maneuversd", "openpilot.tools.lateral_maneuvers.lateral_maneuversd", lat_maneuver),
  PythonProcess("radard", "openpilot.selfdrive.controls.radard", only_onroad),
  PythonProcess("hardwared", "openpilot.system.hardware.hardwared", always_run),
  PythonProcess("tombstoned", "openpilot.system.tombstoned", c3xl_late(30, always_run), enabled=not PC),
  PythonProcess("updated", "openpilot.system.updated.updated", c3xl_late(60, only_offroad), enabled=not PC),
  # snjvirtual/sunnypilot: comma's own uploader needs a comma account (it fails with JSONDecodeError on every try here); the PC upload is driveuploadd
  PythonProcess("uploader", "openpilot.system.loggerd.uploader", uploader_ready, enabled=not C3XL),
  PythonProcess("statsd", "openpilot.sunnypilot.system.statsd", c3xl_late(30, always_run)),

  # debug procs
  PythonProcess("webrtcd", "openpilot.system.webrtc.webrtcd", or_(livestream, notcar)),
  PythonProcess("joystick", "openpilot.tools.joystick.joystick_control", and_(joystick, iscar)),

  # sunnylink <3
  DaemonProcess("manage_sunnylinkd", "openpilot.sunnypilot.sunnylink.athena.manage_sunnylinkd", "SunnylinkdPid", always_run, enabled=not C3XL),
  PythonProcess("sunnylink_registration_manager", "openpilot.sunnypilot.sunnylink.registration_manager", sunnylink_need_register_shim,
                enabled=not C3XL),
  PythonProcess("statsd_sp", "openpilot.sunnypilot.sunnylink.statsd", and_(always_run, sunnylink_ready_shim), enabled=not C3XL),
]

# sunnypilot
procs += [
  # Models
  PythonProcess("models_manager", "openpilot.sunnypilot.models.manager", c3xl_late(30, only_offroad)),
  NativeProcess("modeld_tinygrad", "openpilot/sunnypilot/modeld_v2", ["./modeld"], and_(only_onroad, is_tinygrad_model)),
  PythonProcess("modeld_warmup", "openpilot.sunnypilot.modeld_v2.warmup", c3xl_late(45, only_offroad)),

  # Backup
  PythonProcess("backup_manager", "openpilot.sunnypilot.sunnylink.backups.manager", and_(only_offroad, sunnylink_ready_shim), enabled=not C3XL),

  # mapd
  NativeProcess("mapd", Paths.mapd_root(), ["bash", "-c", f"{MAPD_PATH} > /dev/null 2>&1"], c3xl_late(30, mapd_ready)),
  PythonProcess("mapd_manager", "openpilot.sunnypilot.mapd.mapd_manager", c3xl_late(30, always_run)),

  PythonProcess("gps_fuser", "openpilot.sunnypilot.selfdrive.locationd.gps_fuser", c3xl_late(15, only_onroad)),

  # snjvirtual: remote SSH over Tailscale (off unless /data/params_extra/TailscaleEnabled); keeps the device reachable
  PythonProcess("tailscale", "openpilot.sunnypilot.tailscale_manager", c3xl_late(15, always_run)),
  # snjvirtual C3XL: marks a trial install as working (launch_chffrplus.sh reverts one that doesn't come up)
  PythonProcess("c3xl_trial", "openpilot.sunnypilot.c3xl.trial", always_run, enabled=C3XL),
  # snjvirtual C3XL (Mr-One): buzzer on GPIO 42 in place of a speaker
  PythonProcess("c3xl_beep", "openpilot.sunnypilot.c3xl.beep", always_run, enabled=C3XL),
  # snjvirtual C3XL (Mr-One): drive videos and logs for the phone on the same network, http://<device IP>:5088/ (no password)
  PythonProcess("dashcam", "dashcam", after_boot(60, always_run), enabled=C3XL),
]

if os.path.exists("../../sunnypilot/sunnylink/uploader.py") and not C3XL:
  procs += [PythonProcess("sunnylink_uploader", "openpilot.sunnypilot.sunnylink.uploader", use_sunnylink_uploader_shim)]

if os.path.exists("../../third_party/copyparty/copyparty-sfx.py"):
  sunnypilot_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
  copyparty_args = [f"-v{Paths.crash_log_root()}:/swaglogs:r"]
  copyparty_args += [f"-v{Paths.log_root()}:/routes:r"]
  copyparty_args += [f"-v{Paths.model_root()}:/models:rw"]
  copyparty_args += [f"-v{sunnypilot_root}:/sunnypilot:rw"]
  copyparty_args += ["-p8080"]
  copyparty_args += ["-z"]
  copyparty_args += ["-q"]
  procs += [NativeProcess("copyparty-sfx", "openpilot/third_party/copyparty", ["./copyparty-sfx.py", *copyparty_args], and_(only_offroad, use_copyparty))]

managed_processes = {p.name: p for p in procs}

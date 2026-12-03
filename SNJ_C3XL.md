# snjvirtual/sunnypilot (formerly snjvirtual/sp): C3XL experimental branch `c3xl-dev-vision`

Based on Mr-One `c3xl-dev` (prebuilt) plus `c3xl-dev` (OSM and Cruise speed-limit menus restored). Python-only changes, so no rebuild is needed. For private experimentation.

## 1. Camera speed-limit detection (from `cristianku/openpilot` @ `7f3a70cea`)
- `openpilot/sunnypilot/speed_limits/`: `speedvisiond` reads the road camera at about 5 fps. SignNet finds signs, the classifier reads them, and a limit is confirmed after 2 frames within 1.5 s. It publishes `speedVisionSP` (schema slot `customReserved11 @137`, because `@136` is `gpsLocationSP` here).
- Models: git submodule `openpilot/sunnypilot/speed_limits/models` → `cristianku/speed-limits-models` @ `92daba9` (trained on Swiss signs). They're compiled for the GPU on the device by `speed_limits_warmup` while offroad (a minute or two each).
- **Wiring:** the resolver's *car* source = the car's own limit when it reports one, **else the camera's** (`speed_limit/vision_slot.py`). Every policy (Car only / Car priority / Map priority / Combined) and Speed Limit Assist work unchanged.
- **Assist needs an opt-in:** Settings → Cruise → Speed Limit → **Use Camera Limits for Assist** (default off). Without it the camera's limit is used for Information/Warning only and is ignored in Assist mode.
- Runs only while Speed Limit Mode isn't Off and the policy isn't "Map data only". No new param keys (this build's `libparams` is prebuilt). The full-resolution options don't apply to the OX03C10.

## 2. NavAlpha + Nav2Pilot (from `cristianku/openpilot` `sunny-nav-alpha` @ `830632906`)
- Upstream `navd` (turn-by-turn) plus Nav2Pilot waypoints and your own **Mapbox public token** (route requests go straight to `api.mapbox.com`). The token is stored in `/data/params_extra/MapboxToken`, because `MapboxToken` isn't a registered key in this build.
- athena registers `setNavRoute` / `setMapboxToken` (useful only if a cloud path to the device exists: Mr-One's athena, or sunnylink if restored).
- Mr-One's `phone_navi` is **disabled** (only one navigation source can publish). No map image (comma's tile API isn't reachable); the panel shows the maneuver text.
- Turn it on/off with Settings → Developer → **Navigation (Alpha)**.

## 3. Local destination page (`openpilot/sunnypilot/navd/local_server.py`)
- With Navigation (Alpha) on: open **`http://<device IP>:8099`** from a phone on the same network (home Wi-Fi or the phone's hotspot).
- The **PIN** is shown on the onroad navigation panel when no destination is set (also in `/data/params_extra/NavLocalPin`).
- Paste coordinates or a Google / Apple Maps link (short links are resolved over the device's internet). Several lines = waypoints in order, with the destination last. You can also save the Mapbox token there.
- **iOS Shortcut** (share sheet): *Receive URLs and Text* → *Get Contents of URL* `http://<device IP>:8099/api/destination`, Method POST, Request Body JSON: `pin` = your PIN, `text` = Shortcut Input.
- API: `POST /api/destination {pin, text}`, `/api/clear {pin}`, `/api/token {pin, token}`, `/api/status {pin}`. Five wrong PINs lock it out for 60 s.

## 4. Alert beeper per alert
Settings → Visuals → **Alert Beeper** opens a page: the master switch plus one toggle per alert sound (engage, disengage, refuse, warning, take control immediately, prompts) and test buttons. Stored in `/data/params_extra/BeepAlerts.json`.

## 5. Offline check on recorded drives (PC)
`tools/speed_limits_eval.py --drives <realdata folder> --out <dir>` runs SignNet + the classifier (onnxruntime, same preprocessing as the device) over each `fcamera.hevc` at 5 fps. It writes `readings.csv`, `limits.csv` (rule-based confirmation), `summary.txt` and sign crops sorted by predicted class (`crops/`) for review or labelling. Needs `pip install numpy onnxruntime pillow`, ffmpeg, and `git submodule update --init` for the models.

## Camera speed-limit plausibility filter
The Swiss-trained sign model misreads Taiwan signs (90 as 20/30/50/60, 110 as 100/120, freeway LED 90s). Before the camera limit reaches the resolver (`vision_slot.plausible_vision_limit`) it is dropped (no camera limit, never a lower one) when: in Taiwan, the value isn't one Taiwan signs (20-110 in tens); or, above 50 km/h, it is more than 40 km/h under the current speed. The car's own limit and map limits are never filtered. Until a Taiwan-trained model exists, keep "Use Camera Limits for Assist" off.

## Navigation and map speed limits (Mapbox only)
- **navd** routes only through Mapbox with the token saved on the destination page (`/data/params_extra/MapboxToken`); comma's /v1/nav proxy is never used. Position: the freshest fix of gpsLocationSP / gpsLocationExternal / gpsLocation, so it routes while parked. Its state (no destination, waiting for GPS, no token, Mapbox's error, route ready) goes to `/data/params_extra/NavStatus.json`, shown on the navigation panel and the destination page.
- **Token**: checked with Mapbox (`/tokens/v2`) before it is saved; an empty Save tests the saved token and never removes it (Remove token does).
- **Map speed limit = OSM, else Mapbox.** `mapbox_speed` (onroad) matches the last ~200 m of GPS track with Mapbox Map Matching (`annotations=maxspeed`) every 150 m / 6 s at most, 400 requests an hour, and publishes `mapboxSpeedLimitSP` (custom slot @139). The resolver's map source takes OSM's limit (mapd) when it has one, else Mapbox's (`map_slot.py`).
- **Fix**: the resolver measured the map data's age with the GPS fix's wall-clock timestamp against the monotonic clock; when the GPS service it watches sends nothing, every OSM limit was dropped. The age now comes from liveMapDataSP's arrival in that case.
- **Recording for evaluation**: `sourcelogd` (onroad) writes `speed_sources.csv` into each recorded segment folder, one row a second: position, speed, network type, a real internet check (TCP to Mapbox every 10 s), OSM and Mapbox limits, the camera reading, the resolver's limit and source, the speed camera ahead. Its own file because the prebuilt loggerd only logs the services it was built with. Summarise on the PC: `python tools/speed_sources_report.py --drives <realdata> --out <dir>` (shares by distance, OSM/Mapbox agreement, offline and no-limit stretches in gaps.csv).
- **Device check**: `python3 tools/c3xl_nav_diag.py` (read-only, prints no token, PIN or position).

## Radar anticipation and traffic lights (branches `c3xl-dev-radar`, `c3xl-dev-tlight`)
Both branches start from the same commit (`sunnypilot/anticipation`), so they merge into each other and into
`c3xl-dev-vision` without conflicts. Settings → Cruise → **Radar & Traffic Lights** shows the switches of the features a
branch has, all off by default, kept in `/data/params_extra/Anticipation.json`. A feature that is on starts in **Shadow**
mode: it logs what it would do in `longitudinalPlanSP.anticipation` and changes nothing. **Caps** may stop the car from
speeding up; **Caps + Braking** may also brake gently (at most 1.0 m/s²) for a stop it is sure of. Nothing acts unless
sunnypilot controls the speed, and the gas pedal always overrides.
- Radar anticipation: `docs/RADAR_ANTICIPATION.md` (branch `c3xl-dev-radar`).
- Traffic lights: `docs/TRAFFIC_LIGHTS.md` (branch `c3xl-dev-tlight`). With traffic lights on, a load governor slows or
  pauses the speed-sign networks when the driving model slows down, drops frames or the device runs hot.

## Native programs (prebuilt) and new message types
This is a prebuilt branch: the device runs the committed binaries, it doesn't compile at boot. The logger (`openpilot/system/loggerd/loggerd`) logs only the services that were in `openpilot/cereal/services.py` when it was compiled: Mr-One's build doesn't know `speedVisionSP`, `speedCameraSP` or `mapboxSpeedLimitSP`, so they are not in the rlogs.
**Whenever a service is added to services.py (any branch, any session):** add it with `should_log` True, then rebuild the logger on the device and commit the binary:
1. `bash tools/build_native_on_device.sh check` (read-only: are the compilers and headers there?)
2. `bash tools/build_native_on_device.sh build` (clones the branch to `/data/build/sunnypilot`, regenerates services.h from services.py, builds the logger, and lists any service still missing from it; the running `/data/openpilot` isn't touched). `BRANCH=` builds another branch.
3. Copy `/data/build/sunnypilot/openpilot/system/loggerd/loggerd` into the branch at the same path, commit, push; the device installs it with the next update.

### Custom Event slots (shared by every snjvirtual/sunnypilot branch on this C3XL)
| Slot | Service | Struct id | Branch | Logged by Mr-One's loggerd |
|---|---|---|---|---|
| @136 | gpsLocationSP | 0xcb9fd56c7057593a | Mr-One / sunnypilot base | yes |
| @137 | speedVisionSP | 0xc2243c65e0340384 | c3xl-dev-vision | needs the rebuild |
| @138 | speedCameraSP | 0x9ccdc8676701b412 | c3xl-dev-vision | needs the rebuild |
| @139 | mapboxSpeedLimitSP | 0xcd96dafb67a082d0 | c3xl-dev-vision | needs the rebuild |
| @140-@144 | free: reserved for c3xl-dev-vision | | | |
| @145 | trafficLightSP | 0xa4f1eb3323f5f582 | c3xl-dev-radar / c3xl-dev-tlight | needs the rebuild |
`longitudinalPlanSP.anticipation @8` and `LongitudinalPlanSource.anticipation @4` (c3xl-dev-radar) are in this branch's schema too, so one schema decodes every branch's logs in cabana. Take a new slot from this table and update it on every branch.

## Remote access (Tailscale) and the on-device logger rebuild
- **Tailscale** (`tailscale_manager`, off by default): switched on from the destination page with a one-time auth key from the Tailscale admin console (Settings, Keys). The device downloads the official arm64 release from pkgs.tailscale.com, checks its SHA-256, keeps it in `/data/tailscale`, and runs tailscaled in userspace-networking mode (the 4.9 kernel has no WireGuard). The key is kept on the device (`/data/params_extra/TailscaleAuthKey`, mode 0600) and used only when the device must sign in again; a refused key isn't retried until another is saved. Use a reusable key, and disable key expiry for the device in the admin console. With Tailscale on your PC too, `ssh comma@<device tailnet name or 100.x address>` works from anywhere, still with your SSH key. Status on the page and in `TailscaleStatus.json`.
- **native_rebuild** (offroad): when the installed loggerd doesn't name every service of services.py, it rebuilds loggerd on the device (backup, scons, verify, else restore). It builds with openpilot's own python environment (scons, capnpc and the vendored headers/libraries are the comma-deps-* python packages there, not /usr/include). Missing pieces: status `no_compiler` with the list; retried at the next start. Status in `NativeRebuild.json`; both in `tools/c3xl_nav_diag.py`.

## External USB storage
- Plug an **ext4** USB drive into the device's second USB port; `openpilot/system/loggerd/mount_external.sh` (started from `launch_chffrplus.sh` at boot, checks every 10 s) mounts it at `/mnt/external_realdata`. When internal storage drops below 5 GB or 10% free, `deleter.py` then **moves** the oldest segments to the drive instead of deleting them, and deletes the oldest ones on the drive when it fills. Recordings are still written to internal storage first.
- Format once (erases the drive): `sudo mkfs.ext4 -L OPDATA -m 0 /dev/sdX1` (find the drive with `lsblk`; a drive formatted on Windows isn't ext4). Every mount runs `e2fsck -p` first, because power is often cut without a clean shutdown.
- The root filesystem is read-only, so the mount point sits on a 1 MiB tmpfs over `/mnt`. Status: `sudo openpilot/system/loggerd/mount_external.sh --status`; log in `/data/usb_storage/mount.log`. A full minute of recording is about 165 MB, so roughly 10 GB per hour of driving.

## Tests (run off-device)
```bash
python -m pytest -q -o addopts='' openpilot/sunnypilot/speed_limits/tests \
  openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests/test_vision_slot.py \
  openpilot/sunnypilot/navd/tests/test_local_server.py openpilot/sunnypilot/navd/tests/test_mapbox_token_fallback.py
```
Fork-only tests (Smartspeed resolver, full resolution) are skipped with a reason in `speed_limits/tests/international/conftest.py`. The fork's `navd` tests need the device runtime (aarch64 `libparams`, `msgq`).

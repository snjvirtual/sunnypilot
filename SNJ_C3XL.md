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

## Tests (run off-device)
```bash
python -m pytest -q -o addopts='' openpilot/sunnypilot/speed_limits/tests \
  openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests/test_vision_slot.py \
  openpilot/sunnypilot/navd/tests/test_local_server.py openpilot/sunnypilot/navd/tests/test_mapbox_token_fallback.py
```
Fork-only tests (Smartspeed resolver, full resolution) are skipped with a reason in `speed_limits/tests/international/conftest.py`. The fork's `navd` tests need the device runtime (aarch64 `libparams`, `msgq`).

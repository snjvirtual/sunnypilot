# Plan: Taiwan speed-camera warnings (next phase)

Goal: download Taiwan's fixed speed-camera locations once a month, and when a camera that applies to **this road and
this direction** is ahead **and** the car is more than **9 km/h over its limit**, play a ~2 s beeper tune and show a
**blue camera icon** with the distance and limit.

## 1. Data source
- **National:** data.gov.tw dataset **7320** "測速執法設置點" (speed-enforcement set-up points), National Police Agency.
  It's updated daily, licensed under Open Government Data License 1.0. Fields: CityName, RegionName, Address, DeptNm,
  BranchNm, **Longitude, Latitude, direct** (shooting direction, free text such as 南向北 / 東向西 / 雙向), **limit**
  (km/h).
- **City datasets** (optional, better direction detail): Taipei 130111, the New Taipei per-district sets (e.g. 123740),
  Changhua 172905, Penghu 156415, Kinmen 178119/178120 (178120 is **average-speed zones**). The national set is the base;
  a city record replaces a national one within 30 m.
- To verify at implementation time: the exact resource URL (CSV/JSON) on the dataset page, and that the coordinates are
  WGS84.

## 2. Monthly download: `speedcam_updater` (offroad)
- Runs offroad with internet. If the stored copy is older than 30 days (or missing), it fetches the resource(s).
- **Validation before replacing the stored copy:**
  - at least 500 records, and no more than 30% fewer than last time,
  - every point inside Taiwan's bounding box (lon 118–123, lat 21.5–26.5),
  - limit between 10 and 130 km/h.
  On any failure it keeps the old file and retries the next day.
- **Normalise** to `/data/params_extra/speed_cameras_tw.json`:
  `{fetched, source, sha256, cameras: [{lat, lon, limit_kmh, headings: [deg..] | null (both / unknown), text, kind}]}`.
  It's outside `/data/openpilot`, so it survives updates. Size: a few thousand points, under 1 MB.
- **Direction parsing:**
  - 南向北 → 0°, 北向南 → 180°, 西向東 → 90°, 東向西 → 270°.
  - Two-way (雙向) → both directions.
  - Anything else (往XX, road names) → `null`: decided by geometry, with a stricter road match.
- A grid index (0.01° cells) makes lookups cheap onroad.

## 3. Onroad detection: `speedcamd` (about 4 Hz, only while Speed Camera Warnings is on)
Inputs:
- position, bearing and speed from `gpsLocationSP` (the GPS fuser) or `gpsLocation`,
- car speed from `carState.vEgoCluster` (the speedometer value),
- optionally the current road and its limit from mapd (`liveMapDataSP`).

For each camera within 800 m (from the grid), it is **applicable** when all of these hold:
1. **Ahead:** the bearing from the car to the camera is within ±25° of the car's heading, and the distance is shrinking.
2. **Right direction:** the camera's heading(s) are within ±45° of the car's heading. Unknown direction: allowed only
   with check 3 tightened to 15 m.
3. **Same road:** the camera's cross-track offset from the path ahead (projected along the GPS heading, or along the
   navd route when navigating) is under 30 m. This rejects parallel roads and frontage roads.
4. **Not passed:** once the distance starts increasing after the closest point, it's passed.

**Warning:**
- **Trigger:** applicable camera at distance ≤ max(200 m, 8 s × speed), **and** speed > limit + **9 km/h**.
- **Beeper:** the new alert `speedCamera`, a ~2 s tune: 3 short beeps, a pause, then 1 long beep. It can be toggled on
  the Alert Beeper page like the other alerts, and plays once per camera, again if still over the limit after 5 s.
- **Visual:** a blue camera icon with the limit and distance near the speed-limit sign on the driving screen. It's shown
  (without sound) for any applicable camera ahead, and highlighted while over the limit.
- **Message:** a new `speedCameraSP` in the free schema slot `customReserved12 @138`: `active`, `distance`, `limitKmh`,
  `overLimit`, `bearing`, `source`. The UI and the beeper read it.

## 4. Settings
- Settings → Cruise → **Speed Camera Warnings**:
  - on/off,
  - margin (default +9 km/h),
  - "show the icon without sound",
  - data date and record count, plus "update now".
- Stored as files in `/data/params_extra`, because this prebuilt build can't add param keys.

## 5. Tests
- **Unit:** direction parsing, distance, bearing and cross-track geometry, the applicability rules (ahead / behind,
  opposite direction, parallel road), and the trigger margin.
- **Offline replay:** run `speedcamd`'s logic over the GPS tracks in your backed-up drives
  (`%USERPROFILE%\c3xl_drives\realdata` rlogs). Check warnings fire before real cameras on your routes, and not for
  opposite-direction or parallel-road cameras.
- **On the road:** icon only first, then sound.

## 6. Notes
- This is information for the driver. It never changes speed or braking.
- Mobile (handheld) enforcement isn't covered by fixed-location data.
- Average-speed zones (區間測速) can be added later: warn at the zone start and track the average speed.

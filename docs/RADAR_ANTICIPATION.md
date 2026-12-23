# Radar anticipation (branches `c3xl-dev-radar`, `c3xl-dev-nav-radar`)

`c3xl-dev-nav-radar` is `c3xl-sp-nav-swipe` (the newer sunnypilot base with the navigation route) plus everything below, ported from
`c3xl-dev-radar`: the radar-track reader, the lead guards, radar anticipation, the standstill gap and the faster pull-away, with the
settings page under Settings > Cruise > Radar Anticipation. Not ported: the traffic-light parts of `c3xl-dev-radar` (the traffic-light
provider, the camera-network governor and GPU turn), which belong to the older vision base. The message fields keep their numbers
(`longitudinalPlanSP.anticipation`, slots 5 and 7 unused here), so logs of both branches read the same. All switches are off by default.

For Hyundai/Kia CAN FD cars whose front radar broadcasts its 32 tracks (RADAR_TRACK_210 to 21F on A-CAN), developed and
checked on a Kia Sportage 5th gen with openpilot longitudinal control. Every switch is off by default:
Settings → Cruise → **Radar & Traffic Lights**, stored in `/data/params_extra/Anticipation.json`.

| Switch | What it does |
|---|---|
| **Hyundai/Kia CAN FD Radar Tracks** | radard gets the 32 radar tracks instead of the camera's single cruise-control lead. Applied when the car starts. When the tracks stop arriving for 0.25 s the single lead comes back by itself. |
| **Radar Lead Guards** | In radard's camera-to-radar matching: (A) the camera lead's distance/speed uncertainty is capped at 5 m / 3 m/s (the model often reports thousands on this car, so matching was decided by the sideways position alone and picked standing objects); (B) above 4 m/s a moving camera lead is never matched to a radar track that has never moved. |
| **Radar Anticipation** + mode | Caution (no acceleration, at least 1.5 s) when the car ahead of the lead brakes, when a vehicle nearer than the lead moves into our lane, or when a standing vehicle is in our lane 25-100 m ahead **and** the camera/model agrees. With *Caps + Braking*, a stop-point speed cap behind a standing vehicle the model's lead or leadOne confirms, never asking more than 1.0 m/s². |
| **Standstill Gap** | 6 (stock), 7, 8 or 9 m to a stopped lead. The planner's 6 m is compiled into its solver (not rebuildable on this prebuilt build), so the lead is presented nearer by the extra metres (`LongitudinalMpc.lead_gap_offset`). Fades out by 36 km/h: following distance on the road is unchanged. Acts whenever sunnypilot controls the speed. |
| **Faster Pull-away** | While sunnypilot holds the car behind a stopped lead (within 10 m, the published lead agreeing with the radar track), it fires when that same track has stood for 1 s and then moves faster than 0.6 m/s for 0.2 s and 0.5 m further away. Then: a start request of 0.5 m/s² until rolling (0.5 m/s), the gap planner allowed to start at 3.5 m (blending back to the normal gap by 3 m/s), and the driving model's slower ramp left out of the planner's minimum. Never overrides a plan that brakes, caution, or a lead nearer than 3.5 m; ends at once if the lead stops. Logged (`goState`) even when off. |
| **Cut-in Safety Exception** | With *Caps + Braking*: a vehicle moving into our lane that is slower than us and within 0.8 s of time gap is planned around at once (as the MPC's second lead) instead of waiting for the camera. |

Modes: **Shadow** logs what it would do and changes nothing; **Caps** lets the acceleration cap act; **Caps + Braking**
lets the speed cap and the safety exception act too. Nothing acts unless sunnypilot controls the speed (engaged,
openpilot longitudinal) and the gas is not pressed. Logged in `longitudinalPlanSP.anticipation.radar` in every mode.

## Pieces
- `opendbc_repo/opendbc/sunnypilot/car/hyundai/radar_tracks_canfd.py`, `dbc/hyundai_canfd_radar_tracks.dbc`: the track
  reader. The DBC's checksum is checked (HKG CAN FD); the counter is not, because some drives repeat a counter of
  0x210/0x211 in about 20 % of frames. The legacy RadarPoint fields carry `measured` (not coasting), the lateral speed and
  the relative acceleration.
- `openpilot/sunnypilot/anticipation/providers/radar.py`: lane assignment from the model's lane lines, the three caution
  tests, standing-vehicle confirmation, the speed cap and the safety exception's lead.
- `openpilot/selfdrive/controls/radard.py`: the two lead guards; yRel from the radar track when it has one.
- `openpilot/sunnypilot/anticipation/planner.py`: the safety exception's lead as leadTwo for the MPC when it is nearer.

## Consistency check and quality fields (log only)
Noted here because nothing acts on them yet, in any mode:
- `anticipation/track_filter.py` compares each track's reported sideways speed with how its position really changes over
  0.5 s. More than 1.0 m/s apart counts as inconsistent. With Radar Anticipation on, the caution tests run a second time
  with the cut-in test skipping those tracks (they still count as standing or braking vehicles): `inconsistentTracks`, `filteredCaution` and `filteredCautionReason` in
  `longitudinalPlanSP.anticipation.radar`. If the check fails it switches itself off and the planner carries on.
- `radarTracks` points carry the radar's own `trackQuality`, `age`, `coastAge` and `motionState` (4 = oncoming).
- First measurement (134 logs, 1.82 h moving, 1.02 M points, 2026-12-23):
  - `trackQuality` doesn't tell inconsistent tracks from consistent ones (median 69 for both), so it is no use as this filter.
    It is only lower on coasted points (61), which the state already marks.
  - Inconsistent tracks are younger (median `age` 45 against 188), but the groups overlap too much for an age limit alone.
  - `motionState` 4 (oncoming): 87 % of those points really came towards us, 9 % stood still; 99 % of the points coming towards us
    had it. Use it together with the speed.
  - 1.0 m/s rejects 6.9 % of the judged points; there is no gap in the distribution that would mark a natural limit.
  - Dropping the inconsistent tracks altogether took caution starts from 49 to 42. On video the 7 lost ones were: a bus standing in
    our lane (4 s of caution), stopped traffic, a braking car in the next lane, one likely false (parked cars) and three unclear.
    So the check no longer drops tracks; it only makes the cut-in test skip them.
- The limits are still starting values. Measure them on recorded drives (raw CAN is enough, old drives work):
  `PYTHONPATH=.:opendbc_repo:msgq_repo python tools/c3xl_radar_quality.py <folder with rlogs> --json out.json`

## Checked on the owner's drives (PC, no car)
- The ported reader against the offline reader of the radar research: 12,682 radar cycles, 66,942 points on 11 drives,
  no difference.
- Shadow replay of the committed code on 149 segments (1.80 h moving, 1.23 h engaged, lane lines known 92 % of the
  time, median 7 tracks per cycle): caution started 13.9/h for vehicles moving into our lane, 7.2/h for the car ahead of
  the lead braking and 8.9/h for a confirmed standing vehicle; caution was on 1.5 % of driving and held back an
  accelerating car 0.11 % of the time.
- Radar alone on standing vehicles was wrong too often (only 16 of 49 detections were followed by braking or stopping,
  4 of the 30 never confirmed by the camera/model), hence the confirmation rule.
- The braking stage never produced a speed cap: the model confirmed standing vehicles only when stopping already needed
  more than 1.0 m/s², so it leaves those to the stock planner and the driver. The logs have **no engaged stops**, so
  this stage has no real data yet.
- Not checked on drives: guard B, and the safety exception acting (21 frames of candidates in the replay).
- Stops: only 3 of 51 stops in the logs were engaged and none was an engaged approach to a stopped lead, so the
  Standstill Gap is unmeasured. Manual stops ended a median 5.1 m behind the lead.
- Pull-away, on the one engaged stop-and-go: the lead left at ~482.8 s; the plan released at 483.9 s, the request
  ramped from 0.09 to 0.44 m/s² by 485.3 s and the car only then rolled (the planner's own ramp is as slow as the
  driving model's). The detector fires there at ~483.5 s. Across all 51 stops (manual included) it fired 10 times,
  always for a lead that really left, 0.4-1.4 s after it started and a median 0.5 s before the driver moved; no false
  starts (looser versions fired on a distant track, a scooter passing in front and a flickering track).

Replay tools (in the radar research folder, not in this repository): `check_tracks_port.py`,
`replay_anticipation.py`, `summarize_replay.py`.

## Suggested rollout
1. Radar Tracks on, Lead Guards off, Anticipation in Shadow: drive, then review `longitudinalPlanSP.anticipation.radar`.
2. Lead Guards on; compare leads with the previous drives.
3. Anticipation in Caps.
4. Caps + Braking only after engaged stops have been reviewed in shadow logs.

## Tests
```bash
python -m pytest -q -o addopts='' openpilot/sunnypilot/anticipation/tests \
  opendbc_repo/opendbc/sunnypilot/car/hyundai/tests/test_radar_tracks_canfd.py
```

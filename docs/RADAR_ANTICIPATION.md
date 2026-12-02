# Radar anticipation (branch `c3xl-dev-radar`)

For Hyundai/Kia CAN FD cars whose front radar broadcasts its 32 tracks (RADAR_TRACK_210 to 21F on A-CAN), developed and
checked on a Kia Sportage 5th gen with openpilot longitudinal control. Every switch is off by default:
Settings → Cruise → **Radar & Traffic Lights**, stored in `/data/params_extra/Anticipation.json`.

| Switch | What it does |
|---|---|
| **Hyundai/Kia CAN FD Radar Tracks** | radard gets the 32 radar tracks instead of the camera's single cruise-control lead. Applied when the car starts. When the tracks stop arriving for 0.25 s the single lead comes back by itself. |
| **Radar Lead Guards** | In radard's camera-to-radar matching: (A) the camera lead's distance/speed uncertainty is capped at 5 m / 3 m/s (the model often reports thousands on this car, so matching was decided by the sideways position alone and picked standing objects); (B) above 4 m/s a moving camera lead is never matched to a radar track that has never moved. |
| **Radar Anticipation** + mode | Caution (no acceleration, at least 1.5 s) when the car ahead of the lead brakes, when a vehicle nearer than the lead moves into our lane, or when a standing vehicle is in our lane 25-100 m ahead **and** the camera/model agrees. With *Caps + Braking*, a stop-point speed cap behind a standing vehicle the model's lead or leadOne confirms, never asking more than 1.0 m/s². |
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

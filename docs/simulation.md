# The kinematic follow simulation

`src/follow_me/sim.py` flies a point drone after a rider, using the council's commands. It sits between the replay tool and the SITL gate. It closes the loop: where the drone goes changes what the next reading says. Like the rest of the repo, it was written by AI coding agents at the owner's direction, and nothing here has flown.

## Offline estimate-loss report and replay CLI options

```bash
PYTHONPATH=src python3 -m follow_me.replay --outages examples/replay.example.json
PYTHONPATH=src python3 -m follow_me.replay --help
```

The JSON report groups consecutive ticks without a fused estimate. Each group records the preceding estimate time, the first and last missing samples, the number of missing ticks, every sampled fallback transition, and the first recovered estimate and its mode. A missing preceding estimate marks loss from the start of the log. A `null` recovery marks an outage still open at the end. A degraded estimate counts as recovery. The timestamps bracket onset and recovery at the log's sampling resolution. The report requires finite timestamps in nondecreasing order and rejects them before replay. Keep any private input logs local.

`follow_me.replay` also accepts optional per-tick `"pose": {"east": ..., "north": ..., "heading_deg": ...}` objects in JSON sensor logs (enabling `RiderTracker` motion estimation, feed-forward, and filtered follow when present) and exposes opt-in `Council` CLI flags across text, `--json`, and `--outages` outputs: `--degraded-variance`, `--dead-reckon-s`, `--return-home-s`, `--margin-sigmas`, `--no-feed-forward`, `--follow-filtered`, and `--camera-gate` (as well as `outage_report(log, council=None)` in Python). All flags are off/default unless specified, reject non-finite/out-of-range values with exit status `2` (never leaking `SystemExit`), and leave default `replay-example` and `sim-example-before` trace JSON byte-identical (`trace_settings()` intentionally omits `"feed_forward"`).

## What it is, and what it is not

- **The drone** is a point in a flat local frame, in meters east and north of the track's first fix. Each tick, 0.5 s by default, it does two things, both scaled by the council's normalized commands:
  - it turns at up to 90 degrees per second (the yaw command);
  - it moves along its nose at up to 10 m/s (the forward command).

  Both limits are placeholders, which an autopilot and a real airframe would set.
- **No physics, wind, battery, autopilot or camera.** Climb is ignored. A return-home request is recorded, not flown.
- **The rider** is a track of timed fixes:
  - Each tick, the latest fix no older than 2 s becomes a `phone_gnss` reading, seen from where the drone is, through the same body-frame math as `companion.py`.
  - Older fixes give no reading.
  - While the mode machine allows it (dead reckoning), the drone keeps flying its last command.
- **It does not replace the SITL gate** (decision D02). Passing it says nothing about flight safety.

## Findings: before and after feed-forward (2026-10-26, default settings)

These numbers come from the model with its placeholder limits. They show how the follow logic behaves, not how a real drone would fly.

**Iteration 21 found these problems with the original controller:**
- **The drone trails a moving rider.** The controller acted on distance alone, so the drone settled where its forward command times the top speed equalled the rider's speed.
- **There is a speed ceiling.** The forward command topped out at 0.6, the gain times the target box height minus the deadband, so the drone never passed 6 m/s with the 10 m/s placeholder.
- **A phone alone is degraded.** A 4 m fix has a 16 m² variance, above the mode machine's 9 m² threshold, so every tick is degraded at half gain.
- **Falling behind makes it worse.** The 3 degree heading uncertainty adds variance in proportion to range, so past about 54 m even a 1 m fix is degraded.

**Iteration 27 added feed-forward.** `motion.py` estimates the rider's speed over the ground with a Kalman filter, and the controller adds the part along the drone's nose to its forward command:
- The added share shrinks when the speed estimate is uncertain.
- The approaching part fades out across the follow band, so it cannot push the drone inside the band.
- The mode's gain still scales the whole command.

The table shows where the drone settles behind a rider moving in a straight line, with one fix a second, like a phone:

| Rider | Fix accuracy (one sigma) | Before | With feed-forward |
|---|---|---|---|
| Standing | 1 m | 4.4 m, where it starts, inside the band | 4.4 m |
| 2 m/s | 1 m | 8.0 to 8.2 m | 6.2 to 6.5 m |
| 3 m/s | 1 m | 10.9 m | 6.3 to 6.9 m |
| 4 m/s | 1 m | 16.2 m | 6.7 to 7.4 m |
| 5 m/s | 1 m | 31.2 to 31.6 m | 7.1 to 8.0 m |
| 7 m/s | 1 m | Falls behind without limit | 7.7 to 10.0 m |
| 2 m/s | 4 m, like a phone, degraded | 15.7 m | 10.9 m |
| 3 m/s | 4 m, like a phone, degraded | Falls behind without limit | 16.3 m |

Other cases:
- **A rider who stops suddenly from 4 m/s:** the closest approach is 3.4 m, just inside the band's 3.79 m near edge, because a 1 Hz fix lags the rider. Without the fade, the drone came within 2 m.
- **A 90 degree turn at 4 m/s:** the drone stays 5.1 to 7.6 m from the rider, against 11 to 16 m before.
- **The made-up example ride:**
  - the median distance is 7.0 m, against 20.4 m before;
  - it is in the band 17% of the time, against 7%;
  - it tracks for 98 s of 145, against 64.5 s, because staying close keeps the range term small.

**Iteration 27 also found that noisy fixes bring the drone too close.** A standing rider with made-up 3 m errors on each fix was approached to between 0.3 and 1.8 m in five runs, with or without feed-forward. The drone held 4 to 5 m from where the fixes said the rider was, which can be next to where the rider really was.

## The safety margin (iteration 29)

The council now shows the controller the rider closer than estimated, by 2.5 times the estimate's one-sigma uncertainty (`margin_sigmas`). The drone therefore holds back further when it is less sure where the rider is. If the reported accuracy is honest, 2.5 one-sided sigmas keep the real rider outside the band's near edge about 99% of the time.

Where the drone settles behind a rider moving in a straight line, one fix a second:

| Rider | Fix accuracy | Original | Feed-forward | Feed-forward and margin (now) |
|---|---|---|---|---|
| 2 m/s | 1 m | 8.0 to 8.2 m | 6.2 to 6.5 m | 8.9 to 9.3 m |
| 3 m/s | 1 m | 10.9 m | 6.3 to 6.9 m | 9.1 to 9.6 m |
| 4 m/s | 1 m | 16.2 m | 6.7 to 7.4 m | 9.4 to 10.1 m |
| 5 m/s | 1 m | 31.2 to 31.6 m | 7.1 to 8.0 m | 9.8 to 10.7 m |
| 7 m/s | 1 m | Falls behind without limit | 7.7 to 10.0 m | 10.4 to 12.5 m |
| 2 m/s | 4 m, like a phone | 15.7 m | 10.9 m | 21.3 m |
| 3 m/s | 4 m, like a phone | Falls behind without limit | 16.3 m | 27.0 m |

The closest the drone came, after the first 10 s where noted:

| Case | Original | Feed-forward | Now |
|---|---|---|---|
| Standing rider, 3 m errors reported honestly, five runs, after 10 s | 0.3 to 1.8 m | 0.4 to 1.5 m | 8.2 to 9.5 m |
| The same errors reported as 2 m, after 10 s | 0.3 to 1.2 m | 0.0 to 0.7 m | 2.9 to 4.9 m |
| Sudden stop from 4 m/s | 5.1 m | 3.4 m | 6.1 m |
| 90 degree turn at 4 m/s | 11.1 m | 5.1 m | 7.3 m |

What this shows:
- **The margin fixes the close approach when the accuracy is honest.**
- **It is only as good as the reported accuracy.** When a receiver reports 2 m for 3 m errors, the clearance falls to 3 to 5 m. Phones are often optimistic, so the reported accuracy needs checking against real data. Recording the same walk on two phones at once would show how far apart they really are.
- **It costs distance.** Clean following moves about 2.7 m further back, and a phone alone (degraded) is followed 21 to 27 m back.

**Status of follow-up items:**
- Check reported accuracy against real recordings: **still open** (no real two-phone recordings committed).
- Follow the filtered position instead of the raw estimate: **implemented as opt-in** (`Council(follow_filtered=True)` using `RiderTracker.predicted_estimate`, Wave A 2026-12-08, and also exercised in the pinned SITL `--scenario dynamic_rtl` gate; default remains `False`).
- Require the camera to confirm before following close: **implemented as opt-in** (`Council(close_approach_camera_gate_m=...)`, Wave A 2026-12-08; default remains `None`).
- Review the degraded threshold with real phone and tag data: **still open**.

Each change to the follow logic keeps simulation tests first.

## A simulated camera (iterations 31 and 35)

`simulate(..., camera=Camera())` adds a camera on the drone's nose, as a stand-in for the person detector:
- **What it sees.** Only inside the field of view and within 60 m. Since iteration 35, it sees the rider only as often as the detector found people of the rider's height on screen in 500 COCO photos (`MEASURED_RECALL`; see [camera.md](camera.md)). Decision **D57** also exposes five immutable permissive-licence detector profiles (`sim.DETECTOR_PROFILES`: `yolox_nano`, `yolox_tiny`, `yolox_tiny_int8`, `yolox_s`, `ssdlite320`) via `Camera.for_profile(name, crop=...)`, verified bin-for-bin against [colab-benchmarks.md](colab-benchmarks.md) (with Decision **D58** unlocking `3×` crop-zoom recall `76.05%` on `yolox_tiny_int8`, leaving only `ssdlite320` whole-frame-only and rejecting `crop=True`). Default `Camera()` stays unchanged and omits `settings["camera"]["detector"]`.
- **Cropping.** With `crop=True` (iteration 38), the camera crops around where the council last placed the rider: three times the expected height, at least a third of the frame. When that crop really holds the rider, the recall measured on such crops applies (`MEASURED_RECALL_CROP`). Otherwise the whole frame's recall applies, as it does when there is no estimate or the rider is close.
- **How its readings are made.** It makes the box a detector would, with the error `sources.camera_estimate` assumes, and passes the box through that function.
- **What it leaves out.** By default there are no other people, no wrong detections and nothing in the way (an opt-in synthetic bystander false-positive mode `false_positive_rate > 0` exists in `sim.Camera` solely to test the council's outlier gate offline).

Iteration 31 first gave it a placeholder that saw 90% of the time out to 30 m, which made the camera look far more useful than the measurement does.

Median distance behind the rider, and the share of time in full tracking. All columns use the simulation's default camera, 90 degrees across and 60 high:

| Case | Phone only | Phone and camera | Phone and camera, cropping (measured) |
|---|---|---|---|
| 2 m/s, phone at 4 m | 21.3 m, 0% tracking | 17.6 m, 29% | 14.2 m, 66% |
| 4 m/s, phone at 4 m | 38.0 m, 0% | 36.8 m, 4% | 15.7 m, 65% |
| 4 m/s, phone at 1 m | 10.1 m, 100% | 9.1 m, 100% | 8.8 m, 100% |
| The example ride | 12.2 m, 60% | 11.7 m, 72% | 10.7 m, 89% |

A camera with spare pixels, zooming 2x into a larger frame (`frame_px` doubled), does about as well as the measured crop: 16.1 m and 62% at 4 m/s.

What this shows:
- **At phone accuracy, the camera alone barely helps.** The safety margin keeps the drone far back, where the rider is small on screen and seldom found. That keeps the estimate uncertain and the drone back: a trap.
- **Cropping breaks the trap.** Detection runs on a crop around where the council expects the rider, using the GPS estimate, which a phone already gives. It needs a camera with enough real pixels to crop into.
- **It is never too close.** In no case did the drone come closer than the band's near edge.

## Replaying your own recording

Record a walk or ride with a GPS-logging app on your phone, and export it as GPX. Keep the file outside the repo. These apps' GPX writers were read in their source code on 2026-10-26:

| App | Phones | Accuracy in its GPX |
|---|---|---|
| OsmAnd | Android and iPhone | The phone's own accuracy estimate, in meters, in `hdop`. The best choice here. |
| GPSLogger | Android | HDOP, a unitless ratio, sometimes missing. The importer turns it into a guess. |
| Open GPX Tracker | iPhone | None, so the importer uses its 5 m guess. |

Then run, or open the file on the website's replay page:

```
PYTHONPATH=src python3 -m follow_me.recording ~/walk.gpx                          # a summary
PYTHONPATH=src python3 -m follow_me.recording --json ~/walk.gpx > ~/walk.trace.json  # open it in the replay viewer
PYTHONPATH=src python3 -m follow_me.recording --help                              # list all opt-in simulation flags
```

The command line supports the same opt-in simulation options as `run_gpx()` and the browser Replay page: `--dt`, `--follow-filtered`, `--camera`, `--camera-detector` (`yolox_nano`, `yolox_tiny`, `yolox_tiny_int8`, `yolox_s`, `ssdlite320`), `--camera-crop`, `--camera-gate`, `--ble`, `--tof`, `--ble-noise-db`, `--tof-noise-m`, `--range-seed`, `--noise-m`, `--seed`, `--gnss-bias-east`, and `--gnss-bias-north`. Orphan or incompatible sub-options (such as `--camera-detector` or `--camera-crop` without `--camera`, `--camera-crop` with whole-frame-only `ssdlite320`, `--ble-noise-db` without `--ble`, or `--seed` without `--noise-m > 0`) exit with status 2. Default summaries are unchanged; traces made with opt-in options or range checks append conditional `options:` and `range check:` lines.

- **What it keeps.** `recording.py` keeps each fix's seconds and meters from the first fix, and its accuracy. It drops the coordinates, dates and names as it reads them, and writes no files. See [privacy-and-rules.md](privacy-and-rules.md).
- **Where the drone starts.** The simulated drone starts mid-band behind the rider, against the direction of their first 10 m.
- **How long a recording can be.** Up to 2 hours. A longer trace is too big for a browser tab.
- **Accuracy.** GPX has no standard accuracy field, so the summary counts where each fix's accuracy came from:
  - **Recorded:** an accuracy extension. In OsmAnd files, the `hdop` field, which OsmAnd fills with the phone's accuracy in meters.
  - **HDOP:** in other files, `hdop` is a unitless ratio (GPSLogger writes it this way), so the accuracy is taken as HDOP times 4 m, a guess.
  - **Default:** 5 m when the file has neither, also a guess.

  With a phone's typical accuracy, expect most of the track to be degraded (see the findings above).

## Two phones on the same walk (iteration 36)

Record the same walk on two phones at once, for example with OsmAnd on both, and give both files:

```
PYTHONPATH=src python3 -m follow_me.recording ~/android.gpx ~/iphone.gpx
```

How it works:
- **One origin.** The two recordings share one origin: the first recording's first fix, and the earlier start time. GPX times are UTC, so they line up.
- **Two sources.** The first phone is the `phone_gnss` source, and the second stands in for the tag (`tag_gnss`). So the council's gate meets real disagreement between two receivers.
- **A comparison.** The summary says how far apart the phones were (median and 95%), against the median their reported accuracies predict if both are honest. It reads the accuracies as 68% radii, as Android reports them. A ratio above 1.5 is called optimistic.
- **A lower bound.** Errors both phones share, from the sky and nearby buildings, cancel. So each phone is off by at least the separation.
- **No ground truth.** With two recordings, the rider's position is the midpoint of the phones, which is itself uncertain. Distances to the rider are to that midpoint.

A made-up check, two walks with 2 m of error per axis on each phone:

| Reported accuracy | Verdict | Median distance | Closer than the band | Dead reckoning |
|---|---|---|---|---|
| 3.02 m, honest as a 68% radius | About right, ratio 1.05 | 11.7 m | 0% | None |
| 1 m, understated | Optimistic, ratio 3.18 | 7.7 m | 2% | 11.5 s |

Understated accuracy makes the safety margin too small, so the drone comes too close. It also makes the gate throw out readings that disagree by more than their claimed accuracy allows. This is why the margin needs a check on real recordings.

## In the browser

The website's replay page has the made-up example ride, and it opens a GPX recording too. It runs this same Python in the browser tab with Pyodide, and opens one recording or two (two phones, as above). It draws three things:
- the distance to the rider over time, with the follow band shaded;
- a top-down view of both paths, relative to the start, with no map;
- the time in each mode.

The recording is not uploaded. See [website.md](website.md).

### Simulation options (opt-in, synthetic only)

`run_gpx()` and `python -m follow_me.recording` take opt-in simulation options, all off by default, and the replay page offers them in a collapsed "Simulation options" section that applies to every GPX recording opened until changed or forgotten:
- `follow_filtered=True` (`--follow-filtered`): the council steers from its Kalman-predicted position when the pose is known;
- `camera=True` (`--camera`), optional `camera_detector` (`--camera-detector <id>` choosing one of the five measured permissive-licence profiles in `sim.DETECTOR_PROFILES`), optional `camera_crop=True` (`--camera-crop`), and optional `close_approach_camera_gate_m=N` (`--camera-gate N`): a simulated camera with default recall and noise (or the chosen measured detector curve), optional cropping around the council's expected rider position (`Camera(crop=True)`, unlocked on `yolox_tiny_int8` in Decision D58 and rejected on whole-frame-only `ssdlite320`), and a gate that blocks forward approach inside N meters unless the camera is kept. In Python and the CLI, `camera_detector` and `camera_crop=True` require `camera=True`; in the browser UI, detector profile, crop, and the gate are paired with the simulated-camera checkbox (and selecting whole-frame-only `ssdlite320` automatically disables and unchecks crop);
- `range_sensor={"ble": true, "tof": false, ...}` (`--ble`, `--tof`, `--ble-noise-db`, `--tof-noise-m`, `--range-seed`): synthetic BLE and/or ToF distance readings made from the simulation's true distance. They are a consistency check: they only inflate the estimate's uncertainty and never steer or vote on bearing;
- `noise_m` / `seed` (`--noise-m`, `--seed`) and `gnss_bias_en` (`--gnss-bias-east`, `--gnss-bias-north`): synthetic per-fix Gaussian noise (0 to 100 m) and/or constant east/north bias (−500 to 500 m) applied to `phone_gnss` fixes relative to the true rider track, so range checks and safety margins can be exercised on a single-phone GPX recording.

All options are checked as untrusted input: `dt` must be finite in `[0.1, 10]` s, flags must be real booleans, `camera_detector` (when given) must be a known permissive profile in `sim.DETECTOR_PROFILES` and requires `camera=True` (and `camera_crop=True` is refused on whole-frame-only `ssdlite320`), `range_sensor` must be a plain `dict` with string keys, numbers may not be booleans, NaN, infinite, or overflowing integers, `ble_noise_db`, `tof_noise_m`, and `noise_m` must be finite numbers in `[0, 100]`, `gnss_bias_en` must be a 2-element pair of finite numbers in `[-500, 500]`, `seed` must be an integer, the gate must be finite and above zero (at least `0.01` m in the browser UI), unknown keys are refused, and at least one range sensor must be on. With no option set, default traces (`run_gpx(text)` and built-in `sim-example` / `sim-example-before`) stay byte-identical to before, and `sim-example-camera` keeps exact `settings["camera"] = {"simulated": True}` (without `"crop"` or `"detector"` keys) and shows the `"Simulated camera"` pill. When options are set, `settings` gains `follow_filtered`, `close_approach_camera_gate_m`, `camera` (with `"crop": True` only when `camera_crop=True` and `"detector": "<profile_id>"` only when `camera_detector` is set), `range_sensor`, `gnss_noise`, and `gnss_bias_en` keys (each only when non-default), and ticks gain `range_check`. Nothing here is a measurement and nothing has flown.

## Tests

`tests/test_sim.py` checks:
- the follow band's edges, and turning toward a rider off to one side;
- stale fixes, the dead-reckoning hold, and fallback timing at two loop rates;
- the trace format and the summary, including the closest approach;
- for the original controller (`feed_forward=False, margin_sigmas=0`), the iteration 21 findings: the trailing distance against the controller's arithmetic, the speed ceiling, and the phone case;
- the simulated camera:
  - seen only in view and in range, with readings through `camera_estimate`;
  - the measured recall curve and its sampling;
  - a gap bridged by a camera that always sees;
  - a degraded phone follow helped only a little at the measured recall, and the trap broken by cropping (measured) or by a 2x zoom;
  - when a crop holds the rider: centred near them, and they fit;
  - never too close with noisy fixes;
- the safety margin: noisy fixes kept at a distance, the limit when accuracy is under-reported, following and stopping with the margin, and the margin's size;
- with feed-forward and no margin:
  - riders at 2 to 7 m/s are kept close;
  - a sudden stop is never approached closer than 3 m;
  - a turn is followed without a large overshoot;
  - noisy fixes make the drone move at most 25% more;
  - degraded still halves the whole command.

`tests/test_motion.py` checks the Kalman filter, and `tests/test_controller.py` the feed-forward and its fade.


Separately, `src/follow_me/safety_wind.py::simulate_3d_wind()` runs an isolated synthetic 3D point-mass wind/climb verification rollout (kept outside `PY_MODULES`). By default (`altitude_hold_gain_per_m=None`) it uses `FollowController`'s angular framing climb law verbatim; passing opt-in `altitude_hold_gain_per_m > 0` (Decision D57) delegates to `controller.altitude_hold_climb(..., max_command=council.controller.max_command)` for a metric baro/AGL altitude-hold loop independent of horizontal range and GNSS dropouts (recording `Sim3DTick.altitude_hold_active` / `altitude_hold_overflow`, still outranked by `SafetySupervisor` ceiling/floor clamps and `manual_kill`), reducing Decision D56's worst-50 stress-seed altitude breaches from `14/50` to `0/50` at `kp = 0.60 / m`, and across Decision **D58**'s paired `300,000`-episode (`50,000 × 6`) ablation combining `kp = 0.60 / m` with `safety_geometry.corridor_envelope()` (`±30 m` convex surveyed corridor) cuts total envelope breaches from `79.59%` to `40.20%` and ground hits from `35.98%` to `0.00%` (see [colab-benchmarks.md](colab-benchmarks.md)).

## Independent 3D scenario sandbox (iterations 42 and 43)

`src/follow_me/scenario.py` is a second, deliberately independent model for interactive retrieval and follow-footage scenarios. It does not reuse or change `sim.py`, the controller, motion filter, or their 2D behavior. It uses local z-up metres and fixed 0.1 s steps to generate serializable frames, events, and summaries for six presets: follow ride, soccer on land, soccer in shallow water, indoor soda, pennyboard on land, and a generic-object sandbox.

The retrieval sequence is approach, align, descend, extend, grasp, lift, carry, release, complete. Waterproof-off water configurations stop before submerging; supported water retrievals submerge only the schematic tentacle tip while the drone body remains dry. The follow preset uses a synthetic explicitly consenting rider and reports ideal camera-framing statistics. Drone flight state, onboard camera pose, and the external viewer camera are separate fields.

The website renders these traces as a procedural three.js world or a top-down SVG fallback. Default traces are generated at build time; customized settings run this same Python in a same-origin Pyodide worker. Controls, mission descriptions, and event tables remain available if 3D cannot start. See [scenarios.md](scenarios.md) for the API, controls, presets, and commands.

This model is **not** more physically realistic than the old point simulation merely because it is drawn in 3D. It has no aerodynamics, wind, battery, collision or obstacle model, contact dynamics, flexible tentacle, fluid physics, PX4, or ArduPilot. Water is a translucent plane with fixed-depth illustrative buoyancy and zero drag. Objects attach and release scriptingly. Nothing has flown, no tentacle or waterproof hardware exists, and this sandbox does not satisfy the SITL gate (separate opt-in synthetic ArduPilot `Copter-4.6.3` SITL runs are recorded in [sitl-bridge.md](sitl-bridge.md); PX4, hardware, and real flight remain open).

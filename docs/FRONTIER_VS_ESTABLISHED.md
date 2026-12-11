# Frontier versus established evidence

**Evidence date: 2026-12-08.**

This boundary records what agent-run checks actually reproduced in the offline software environment. It does not turn simulation into flight evidence, and no owner review is recorded.

## Established: reproduced offline software behavior

- The bounded pre-merge run passed **434 Python tests** with `python3 -m pytest` in the repository's existing Python 3.12.16 virtual environment.
- After fetching and safely reconciling `origin/main`, the exact staged publication snapshot passed **443 Python tests**. The increase comes from incoming main history; neither result is hardware or flight validation.
- The JavaScript suite passed **28 tests**, including deterministic import-generation regressions.
- In offline Chromium with the real vendored Pyodide runtime, Forget was triggered while a synthetic GPX worker job was active. The worker subsequently returned a nonempty trace, but the imported trace remained absent and exactly four built-in examples remained available.
- A valid synthetic two-tick JSON trace loaded and stepped. Malformed JSON was rejected without adding an entry.
- The original replay reproducer and the extended worker check passed. Their measured browser traffic was loopback-only static GET requests: 55 requests over 10 allowed paths for the original check and 66 requests over 33 unique paths for the extended check. Neither observed unexpected requests, request bodies, WebSockets, or page errors.
- The detailed synthetic fixtures, commands, input hashes, and limitations are recorded in [progress.md](progress.md); the extended check writes `_site/replay-forget-receipt.json` locally when given that output path.

These results establish only the named replay and regression behavior in the tested environment. They do not establish that every browser, runtime version, input, or future revision behaves identically.

## Frontier / not established

- Hardware behavior, physical performance, mechanical integrity, radio range, sensing performance, and outdoor operation.
- Flight safety, flight readiness, autonomy claims, and behavior around real people.
- Real routes, real location data, field recordings, and operation outside synthetic fixtures.
- PX4 SITL, other ArduPilot versions or tags, hardware-in-the-loop, tethered, free-flight, or other physical validation. A pinned ArduPilot Copter SITL harness run is recorded below, but it is synthetic and scripted.
- Privacy, consent, data handling, and bystander protection outside the declared static synthetic fixtures and loopback-only test scope.

## Update when evidence changes

Update this document whenever new evidence changes one of these boundaries. Record the date, exact command or procedure, software revision, fixture or dataset identity, environment, measured result, and limitations. Move an item into **Established** only when the cited result has actually been reproduced; otherwise keep it in **Frontier / not established** with the remaining gap. Never infer hardware, flight, outdoor, SITL, or real-world privacy evidence from these offline software checks.

## Update — synthetic survey and replay-input diagnostics (2026-11-27, agent-run)

The working-tree continuation is based on HEAD
`899bd26c291334e9c159efd3bb17937e96ceec7c`. It retains
`examples/bunker-corridor-survey.gpx`, whose SHA-256 is
`e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22`.
Every coordinate and timestamp is invented: this is not a flight, real route,
person, or place. `.gitignore` still excludes `*.gpx` and `*.trace.json`; its
only GPX exception is the exact declared path
`!/examples/bunker-corridor-survey.gpx`.

The accidentally removed replay input handler and its nine parameterized cases
were restored. Missing files, invalid UTF-8, and malformed JSON again produce a
diagnostic on standard error and exit 2 in text, `--json`, and `--outages`
modes. `src/follow_me/replay.py` and `tests/test_replay.py` otherwise match
HEAD, preserving the newer outage and Forget behavior.

Fresh checks in the repository's existing virtual environment and installed
Node.js produced:

- `.venv/bin/python -m pytest -q`: **445 passed**.
- `node --test "tests/js/*.test.mjs"`: **28 passed, 0 failed**.
- `PYTHONPATH=src .venv/bin/python -m follow_me.docs_sync --check`: passed.
- `PYTHONPATH=src .venv/bin/python -m follow_me.recording examples/bunker-corridor-survey.gpx`: parsed **10 fixes, 0 skipped**, then produced a **9 s, 901.9 m** synthetic track sampled every **0.5 s**, with **9.5 s degraded**. All fixes used the default accuracy guess; these are simulation outputs, not site or vehicle measurements.
- `PYTHONPATH=src .venv/bin/python -m follow_me.replay --outages examples/replay.example.json`: retained one **104-tick** synthetic outage from **3.5 through 55.0 s**, recovering at **55.5 s in tracking**.

No browser check was run or required for this continuation. The parser and
offline simulation establish only deterministic handling of the declared
synthetic bytes and the existing synthetic JSON log. They establish no real
survey privacy, corridor accessibility, hardware performance, flight safety,
flight readiness, SITL validation, or outdoor-operation evidence. No network,
hardware, flight, commit, push, installation, deployment, or owner review
occurred.


## Update — versioned synthetic survey trace receipt (2026-11-28, agent-run)

On unchanged HEAD `899bd26c291334e9c159efd3bb17937e96ceec7c`, the fixed invented
fixture's receipt advanced to `follow-me-synthetic-survey-receipt/2`. The fixture
pin, CRLF normalization, 4,096-byte bound, and rejection of other inputs remain.
The new trace SHA-256 is computed over the complete in-memory trace using compact
sorted-key JSON with `allow_nan=False`; emitted output remains aggregate-only.

The reproduced receipt has trace SHA-256
`be08325f83cfb019deeb311ed0ea3dbd7684b2dd2d6fd0dcbed61ddd43a73582`, 19 samples,
a 3.79–5.05 m band, minimum/median/maximum distances of 4.42/252.12/489.8 m,
0.0526 in-band share, 0.0 too-close share, 9.5 seconds degraded, and no
return-home request. Separate CLI processes produced byte-identical 1,276-byte
stdout. Tests independently recompute the digest and every field, mutate
settings/results/ticks to check digest sensitivity, recursively reject
route/tick-shaped fields, and retain tamper, CRLF, and oversize cases.

Fresh offline evidence:

- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q tests/test_survey_example.py tests/test_recording.py tests/test_sim.py`: **85 passed**.
- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q`: **453 passed**.
- `node --test "tests/js/*.test.mjs"`: **28 passed, 0 failed**.
- Two `PYTHONPATH=src .venv/bin/python -m follow_me.survey_receipt` processes: byte-identical stdout and the digest above.
- `PYTHONPATH=src .venv/bin/python -m follow_me.docs_sync --check` and `git diff --check`: passed.

**The distances are sampled 2D point-model diagnostics, not physical clearance
or flight safety.** This establishes deterministic handling and digesting of the
one fixed invented fixture, not vehicle clearance, corridor accessibility,
flight readiness, real-world privacy, or safety. The trace digest is safe only
for that fixture and must not be expanded to private GPX. No controller or
kinematics changed, and no score or pass/fail judgment was added. No network,
hardware, real flight, staging, commit, push, deployment, or owner review occurred.

## Update — Wave A autonomy prep, Iteration 15 range-only, pre-SITL safety supervisor, and site SPC panel (2026-12-08, agent-run)

On local branch `agy/autonomy-prep-001` branched off `agy/settlement-007` (`394f43e`, uncommitted for review; `main` untouched), offline checks reproduced:

- `.venv/bin/python -B -m pytest -p no:cacheprovider -q`: **713 passed** (including new regression suites for `fusion.py`/`replay.py` finite/positive validation, overflow guards, and exit-2 error paths, `tests/test_range_only.py`, `tests/test_motion.py` `predicted_estimate`/`follow_filtered`/`close_approach_camera_gate_m`/bystander false-positive rejection, `tests/test_safety_supervisor.py` simple concave polygon `segment_in_polygon`, step-aware geofence/altitude clamping, latching kill, and 3D wind harness, and `tests/test_website.py` `data/spc_summary.json`).
- `node --test "tests/js/*.test.mjs"`: **37 passed, 0 failed**.
- `PYTHONPATH=src .venv/bin/python -B -m follow_me.docs_sync --check`: passed.
- `PYTHONPATH=src .venv/bin/python -B -m follow_me.settlement_007 check`: passed (`r3-spc-batch-and-lip-trade.json` SHA-256 unchanged `7e3c591198a2129f7ab61553abcf9dc34d2f08fc310c6ef0395b30575b533c12`).
- `PYTHONPATH=src .venv/bin/python -B -m follow_me.website --vendor --render-parts --render-previews`: built `99` files offline into `_site/` from cached vendor archives, rendering all 4 default STLs, GLBs, and headless Blender previews plus read-only `data/spc_summary.json`.
- Offline headless Chromium regressions against `_site/`:
  - `tests/browser/parts-readiness.cjs`: passed (`ok: true`, 4 interactive part tabs preserved, 4 SPC regimes and 15 `tag_enclosure` lip-trade rows rendered with unprinted disclaimers in light and dark themes, sticky corner headers aligned on horizontal scroll, zero horizontal overflow at both 1280 px and 390 px viewports, zero page/console errors, zero unexpected requests).
  - `tests/browser/replay-forget.cjs`: passed (`84` local static GET requests including `/py/follow_me/range_only.py` inside real vendored Pyodide, zero unexpected requests or page errors).
- Pin-preservation verification confirmed unchanged SHA-256 digests for `docs/survey-replay.md`, `src/follow_me/fleet_survey.py`, `examples/bunker-corridor-gap-survey.gpx`, `examples/farm-screenhouse-yard-survey.gpx`, `examples/settlement-007/r3-spc-batch-and-lip-trade.json`, `cad/parts.json`, `fabrication/readiness.json`, and all 6 survey fixture `trace_sha256` hashes.

**Frontier / still NOT established at that point:** All range-only BLE/ToF models, opt-in Kalman tracking, `SafetySupervisor` geofence/kill rules, 3D climb+wind point-mass rollouts, and R3 SPC dry-run panels were strictly **synthetic pre-SITL offline software**. Nothing had flown; no hardware or printable part had been printed, weighed, or tested (`all_cad_parts_unprinted=true`, `r3_printed=false`, `r4_tested=false`, `r5_released=false`, `physical_flight_ready=false`); no PX4 or other ArduPilot SITL, real autopilot driver, aerodynamic model, real BLE/ToF RF measurement, outdoor route, or owner review existed. The separate 2026-12-11 entry below later added a pinned SITL run with gate 1 met only there.

## Update — offline MAVLink 2 bridge skeleton (2026-12-09, agent-run)

On local branch `agy/sitl-bridge-001` from `main` (`bedc197`), a pure-standard-library MAVLink 2 byte layer and `AutopilotAdapter` skeleton was added and tested offline. It covers CRC-16/MCRF4XX, five-message strict encode/decode, a loopback-only UDP transport, fail-closed staleness, and a latching RC kill channel. The expected golden hex is hardcoded and was reproduced by a separate bitwise CRC implementation; the zero HEARTBEAT frame is likewise a hand-built vector, not an external reference.

The offline suite, JavaScript suite, docs sync, and `settlement-007` check passed. Pinned files stayed byte-identical.

### Review fixes (2026-12-09)

A follow-up fix corrected the NED axis mapping (`x` north, `y` east, heading as course over ground from `atan2(vy, vx)` above 0.3 m/s), hardened altitude fallback, added system/component filtering, sequence tracking, an automatic rate-limited heartbeat, and zero-length payload rejection. A geofence integration test now proves a northbound command inside a north corridor is not clamped.

A later fleet-review pass made the sequence contract tolerate duplicate/constant `seq` and sender restarts, added a `poll`/`close` lifecycle, separated the `rc`/`rc_invalid`/`stale` kill causes, pinned UDP peers against spoofed sources, exposed decode/transport/link counters, and made `step_adapter` predict with the adapter's own speed limits and elapsed time. The Quickstart now runs end-to-end, with regression tests for the new sequence, lifecycle, kill-cause, source-trust and limit-prediction behavior, plus behavior tests for the heading gate and freshness edges that also pass on the earlier baseline.

**Still frontier at that point:** no PX4 or other ArduPilot SITL process was launched, no mode/offboard handshake, arming sequence, packet-loss run, or kill test against a simulator was performed, no MAVLink signing exists, and no hardware or owner review was involved. The separate 2026-12-11 entry below later established a pinned ArduPilot SITL run and gate 1 for it only.

## Update — pinned ArduPilot SITL bridge gate (2026-12-11, agent-run)

**Established for exactly one pinned binary and host, and only for safety gate 1.** The harness and setup script are tracked, but run identity is still recorded by their SHA-256 values; that entry's harness SHA-256 `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`, setup SHA-256 `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`, and the pinned assets below. An opt-in harness ran ArduPilot Copter tag `Copter-4.6.3` at commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, under `/tmp` with `pymavlink==2.4.50` and Python 3.12.16 on Linux 5.15 WSL2. The gate run for that hash, `/tmp/follow-me-sitl-final7/report.json`, passed **90 checks** in a 68.3 s report span (69.5 s external process time) with `non_fatal=[]`, a clean `SIGTERM`, returncode 0, `sigkill_used=false` and no spawned arducopter process, and measured 251 synthetic altitudes, zero known-frame and zero outbound decode failures, adapter decode errors 1,603 / 106, a GUIDED confirmation, accepted arm and takeoff ACKs, a hover at 4.997 m over 0.052 m, 1.952 m forward travel at mask `0x05C7` with `vx` 0.5206 m/s and zero `vy`/`yaw_rate`, radius clamp forward 0.5, a full-precision ceiling of 4.7177 m from a sampled 4.968 m with climb 0, a kill at 0.489 m/s with the first zero 0.1031 s after the RC kill request and 0.290 m drift in 1 s, the first stale zero at 2.0073 s, freshness 1.0052 s after `SIGCONT`, 1.915 m recovery in 2 s and 236 recovered position frames, 1,039 adapter-A and 145 adapter-B frames, zero transport errors, one injected older frame dropped, one duplicate counted and one spoofed sender rejected. The pre-margin harness produced final5, which exposed a harness ceiling-snapshot race (not a `step_adapter` bug); the 0.25 m clamp margin produced final6 on the previous hash and byte-identical code before a docstring-only harness edit, and final7 is that hash's run. An earlier pair, `/tmp/follow-me-sitl-final3/report.json` and `/tmp/follow-me-sitl-final4/report.json`, passed 90 of 90 in 66.5 s and 66.6 s respectively with 245 synthetic altitudes and predates that hash and the margin fix; on the first run that pair measured a 4.996 m hover, 1.937 m (1.971 m) forward travel, radius clamp forward 0.5, a 0.1013 s (0.1518 s) first zero, 0.340 m (0.325 m) drift, a 2.0028 s (2.0031 s) stale zero, 1.0018 s (1.0021 s) freshness, 1.781 m (1.768 m) recovery, 1,033/124 frames (1,035/121) and adapter decode errors 1,594/90 (1,596/88). An earlier audit pair, `/tmp/follow-me-sitl-audit1/report.json` and `/tmp/follow-me-sitl-audit2/report.json`, also passed 90 of 90 before the last harness-only robustness edits and predates that hash; its corrected first-run first zero is 0.1011 s (0.1012 s was that run's RC report time; reproduction 0.1013 s). The wrapper suite (gate, SIGTERM cleanup and early-SIGTERM report tests) was rerun on that hash and passed 3 of 3 in 72.63 s (79.7 s overall) under `FOLLOW_ME_SITL=1` with a 90 of 90 gate report, a 12 of 12 cleanup report and a `SIGTERM`-report test pass; the external-SIGTERM test passed 8 of 8 repetitions on the same hash with no surviving SITL. Every cleanup report recorded `sitl_terminated` and `no_spawned_sitl_remains` true, `sitl_returncode` -15, `sigterm_clean` true and `sigkill_used` false with no arducopter.

Gate status, using the list in [safety.md](safety.md):

- **Gate 1 (simulation): met only for this pinned, synthetic SITL run.** No PX4 and no other ArduPilot tag or version.
- **Gate 2 (autopilot-enforced fence/geofence): met by the separate additive circle and altitude entries below, only for those synthetic scenarios.** The default gate still sets `FENCE_ENABLE 0`; its radius clamp is the software supervisor's.
- **Gate 3 (kill path): half-tested, software side only.** An RC channel value is injected and echoed through SITL; no real receiver and no bench kill exists.

The harness also disables `ARMING_CHECK`, `FS_THR_ENABLE` and `FS_GCS_ENABLE`.

The tested behavior is the bridge byte/state layer, adapter heartbeat/sequence/source handling, the synthetic `ALTITUDE` refresh, supervisor latching and clamping, and the scripted SITL handshake and lifecycle. It is still synthetic: the council's input is a placed phone-GNSS reading, not a camera or radio, and the vehicle model is SITL.

**Still frontier:** PX4 SITL, any other ArduPilot version or tag, hardware-in-the-loop, a real receiver and bench RC kill, real flight, aerodynamic and radio validation, and the human flight review. The safety gate is not closed. No hardware was attached and nothing flew.

## Update — pinned synthetic autopilot fence gate (2026-12-11, agent-run)

**Established only for one pinned binary and host, and only when both additive scenarios pass.** The default 90-of-90 gate and its `FENCE_ENABLE 0` base stay untouched. Both scenarios remove that line, emit exactly one `FENCE_ENABLE 1` plus a common block (`FENCE_ACTION 1` = `RTL_AND_LAND`, `FENCE_RADIUS 30`, `FENCE_MARGIN 2`, `FENCE_AUTOENABLE 0`, `AVOID_ENABLE 0`, `RTL_ALT 500` cm, `RTL_SPEED 500` cm/s, `RTL_CONE_SLOPE 3`), read every value back, disable avoidance so commanded setpoints cross, and keep the software supervisor out of range. `RTL_AND_LAND` is the ArduPilot name; these runs observe RTL, not landing.

- **`--scenario fence`** is circle-only (`FENCE_TYPE 2`, `FENCE_ALT_MAX 30`) under a 500 m supervisor envelope, commands forward through the radius, and requires a boundary `FENCE_STATUS`, the `Circle fence breached` STATUSTEXT, component-1 RTL with the vehicle armed, no supervisor clamp/kill, a forward frame at breach, at least 2 m of return, breach clearing and the final position inside. Distance is the maximum observed value through the mode response, not a sampled tolerance.
- **`--scenario altitude`** is altitude-only (`FENCE_TYPE 1`, `FENCE_ALT_MAX 12`) under a 50 m supervisor ceiling, commands climb through the cap, and requires a `MAXALT` `FENCE_STATUS`, the `Max Alt fence breached` STATUSTEXT, component-1 RTL with the vehicle armed, no supervisor clamp/kill, a climb frame at breach, at least 2 m of descent, breach clearing and the final altitude below the cap.

Final-hash evidence on the same pinned ArduPilot Copter `Copter-4.6.3` (`92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`), binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`:

- Circle: `/tmp/follow-me-fence-21/report.json`, `/tmp/follow-me-fence-22/report.json` and `/tmp/follow-me-fence-23/report.json`, **71 of 71 checks true each** in 77.6 s, 77.1 s and 78.4 s external time, breaches at 30.587 m, 31.464 m and 31.364 m, all `non_fatal=[]`, `Circle fence breached`, zero transport errors, clean `SIGTERM`, returncode 0 and no spawned arducopter.
- Altitude: `/tmp/follow-me-alt-3/report.json` and `/tmp/follow-me-alt-4/report.json`, **71 of 71 checks true each** in 75.7 s and 76.2 s, `MAXALT` breaches at 12.373 m and 12.370 m, descent 2.048 m and 2.047 m, final 10.325 m and 10.323 m, `Max Alt fence breached`, zero transport errors, clean `SIGTERM`, returncode 0 and no spawned arducopter.

The same final opt-in wrapper run passed **5 of 5**: unchanged default **90 of 90** (`/tmp/follow-me-sitl-0_r91d3y/report.json`), circle **71 of 71** (`/tmp/follow-me-sitl-87xjcymb/report.json`, 31.440 m breach) and altitude **71 of 71** (`/tmp/follow-me-sitl-br5g713v/report.json`, 12.289 m breach), plus both SIGTERM tests. The external-`SIGTERM` cleanup test passed **8 of 8** final-hash repetitions with returncode -15, `sitl_terminated`/`no_spawned_sitl_remains` true and no arducopter. Harness SHA-256 `826ac5774ca5e9887d33589e54cfbf7d13bef5a76523cff2f01084a024a199ac`, setup unchanged at `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`.

Gate 2 is therefore met **only** for these pinned synthetic circle and altitude scenarios. Still frontier: PX4, other ArduPilot versions, other fence types and actions, hardware fences, hardware-in-the-loop, real flight and human review. The overall safety gate is not fully closed and nothing flew.

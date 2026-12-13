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

## Update — pinned synthetic autopilot RC-loss and GCS-loss failsafe gate (2026-12-11, agent-run)

**Established only for one pinned binary and host, and only as software-only partial gate-3 evidence.** Two additive scenarios enable all arming checks and exactly one autopilot failsafe on the unchanged default parameter base, read every value back, and keep the software supervisor on a 500 m/50 m envelope with zero setpoints so it cannot clamp or kill. In GUIDED and disarmed, each scenario induces its failsafe, requires the component-1 failsafe STATUSTEXT and critical heartbeat status, proves a checked (non-forced) arm is rejected with the matching `PreArm` text, clears the failsafe, and proves checked arming and takeoff work. In the air it requires `Radio Failsafe` or `GCS Failsafe`, a critical status, component-1 RTL, the mode staying RTL, still-armed, no supervisor clamp/kill, a still-ticking supervisor, a fresh adapter with no kill reason, and a response inside 6 s or 8 s respectively. Failure to observe any of it fails the run.

- RC loss uses SITL's supported `SIM_RC_FAIL 1` switch (no RC pulses) with `FS_THR_ENABLE 1`, `FS_THR_VALUE 975` and `RC_FS_TIMEOUT 1`; it is not a faked supervisor event. The adapter's channel-6 kill is not involved.
- GCS loss uses a dedicated system-255 heartbeat on the real GCS link with `FS_GCS_ENABLE 1`, `FS_GCS_TIMEOUT 2` and `SYSID_MYGCS 255`; pausing it stops only heartbeats while the TCP link, RC sender, bridge, supervisor and poller keep running.

Final harness SHA-256 `e93edca90d116e4598c684ccd0bc665372db24d306064cd6bb53dbf42bbd293b` on ArduPilot Copter `Copter-4.6.3` commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`, Python 3.12.16:

- RC loss passed **74 of 74** checks three times: `/tmp/follow-me-sitl-u5j5i8yi/report.json` (66.3 s, 1.0041 s response, SHA-256 `a44d5a33e0e6c4e646946a334c5f9ca8c22da57607bd909280db81e8c72a28b1`), `/tmp/fm-rc-final1.json` (66.3 s, 1.0045 s, SHA-256 `4cb0e4047e5d0b3ca240f9295086ffbbf187bfe716fdf70af588461361671c45`) and `/tmp/fm-rc-final2.json` (66.31 s, 1.0048 s, SHA-256 `9e8afc1650cc24e2ceecc60d00f556232c5756ead0ebc8a04b0734396c9a611b`).
- GCS loss passed **71 of 71** three times: `/tmp/follow-me-sitl-8agof9b5/report.json` (67.06 s, 1.7559 s, SHA-256 `1016736c2180050e39616172381875849d925a1ded87ffafb72416ae5e6ce800`), `/tmp/fm-gcs-final1.json` (68.06 s, 1.7569 s, SHA-256 `fc6dfcb66f56d6b63bf6347be92e027d4ac822993bb5a9c1bc8189340d49c69b`) and `/tmp/fm-gcs-final2.json` (68.07 s, 1.7584 s, SHA-256 `ac89c3b5ef242c285acd5199dac555158fea85447e4b50d4304ec19cb7f22766`).
- Every run: `non_fatal=[]`, component-1 RTL, `supervisor_clamped=false`, `supervisor_kill=false`, a fresh adapter with no kill reason, zero transport errors, clean `SIGTERM`, returncode 0 and no spawned arducopter.
- The full wrapper passed **7 of 7 in 355.37 s** on that hash, including the unchanged default **90 of 90** (`/tmp/follow-me-sitl-p_asigrq/report.json`), circle **71 of 71** (`/tmp/follow-me-sitl-wzwyna_a/report.json`) and altitude **71 of 71** (`/tmp/follow-me-sitl-8v1swdcp/report.json`). The external-`SIGTERM` cleanup test passed 8 of 8 additional repetitions (returncode -15, no orphan, `sigkill_used=false`), and setup `--check` verified the pins.

Gate 2 remains met only for the separate pinned circle and altitude fence scenarios, and gate 1 only for the pinned SITL run. Gate 3 is now **partly** met from the software side: the autopilot failsafe response and checked-arming rejection/recovery are demonstrated in SITL, but a real receiver loss and a bench kill are not. Still frontier: PX4, other ArduPilot versions, other failsafe actions and FS_OPTIONS, landing outcomes, recovery to the original mode, hardware-in-the-loop, real radio timing and packet loss, real flight, and human review. Nothing flew.

## Update — bridge telemetry hardening, unified combined-safety SITL gate, and site sync (2026-12-13, agent-run)

**Established only for the pinned ArduPilot Copter binary (`Copter-4.6.3`) and offline software checks recorded below.** On stacked local branch `agy/sitl-combined-001` off `agy/sitl-failsafe-001` (`08df7ea`, leaving `origin/main` and all 33 directly pinned files byte-identical):

- **Bridge hardening (`src/follow_me/sitl_bridge.py`, SHA-256 `a91f6a35c17e0617c89acd93f80430422ee245fbc2a9496139a2aeab40f02a24`):** extended the pure-stdlib MAVLink 2 subset from 5 to 6 messages with `ATTITUDE` (ID 30, `CRC_EXTRA` 39, `<I6f`, 28 bytes) supplying true nose yaw (`[0, 360)` clockwise from north) from the accepted autopilot source with seamless `LOCAL_POSITION_NED` course-over-ground fallback when stale/absent (and non-finite position/velocity guards); exposed frozen read-only `AutopilotState` (`armed`, `custom_mode`, `system_status`, `base_mode`, `updated_s`) from accepted autopilot `HEARTBEAT` frames without altering default kill or `SafetySupervisor` semantics; forwarded `MavlinkAdapter.poll(max_datagrams=...)` via cached callable-identity dispatch while keeping zero-arg custom transport compatibility; and added `AltitudeRefreshTransport.recent_frames` to close the latent `default` duplicate-injection sequence race.
- **Unified combined-safety SITL gate (`tools/sitl_bridge_live_harness.py`, SHA-256 `010fd9d096e5d666852957a864981e3b0f1fb69ec3b9b664dd95065664c796c3`; `tools/setup_sitl_live.sh` unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`):** added `--scenario combined` enabling `ARMING_CHECK 1`, circle + altitude fences (`FENCE_TYPE 3`, `FENCE_ACTION 1`), `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, and low-battery RTL (`BATT_FS_LOW_ACT 2`, `BATT_LOW_TIMER 1`, `BATT_LOW_VOLT 10.5`, `BATT_ARM_VOLT 11.2`, `RTL_ALT_FINAL 0`, `RTL_LOIT_TIME 0`) concurrently under live `Council -> SafetySupervisor -> MavlinkAdapter` control. Verified on pinned `Copter-4.6.3` (`92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`):
  - Two consecutive standalone `--scenario combined` passes: **104 of 104 checks true** each (`/tmp/fm-combined-review1.json`, `91.04 s`, SHA-256 `2b3333031767bcafcc953f9689f306efc7e9f723cb7c33736b45ee92f71a99f8`; `/tmp/fm-combined-review2.json`, `90.09 s`, SHA-256 `ed036f5c639e75a7aa92eb137788c83855fef3793083487d53b85c66af4dddad`): 26/26 parameters read back, `BATT_ARM_VOLT` negative arm rejected (`result=4`) and nominal checked arm accepted (`result=0`), `177`/`175` decoded `ATTITUDE` frames (`352.747°`/`352.75°` nose heading), `2.071 m`/`2.072 m` live follow, `Battery Failsafe` RTL in `1.2567 s`/`1.2555 s`, `SIM Hit ground`, and auto-disarm on both GCS and bridge `AutopilotState` in `20.5076 s`/`19.7552 s` at `-0.014 m`/`0.0 m` altitude and `0.013 m` from home, zero fence breaches, zero supervisor clamps/kills, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, no surviving `arducopter`.
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **8 of 8 passed in 444.59 s** on the same final hashes: unchanged `default` **90 of 90** (`/tmp/follow-me-sitl-x5o74o1f/report.json`, confirming `dup_len=40` `ATTITUDE` duplicate injection), `fence` **71 of 71** (`/tmp/follow-me-sitl-_5d3u01q/report.json`), `altitude` **71 of 71** (`/tmp/follow-me-sitl-b21rzfbv/report.json`), `rc_loss` **74 of 74** (`/tmp/follow-me-sitl-bjyu4aiw/report.json`), `gcs_loss` **71 of 71** (`/tmp/follow-me-sitl-qo1ty2wy/report.json`), `combined` **104 of 104** (`/tmp/follow-me-sitl-owh8lfad/report.json`, SHA-256 `521f24ec0dabf1f526e959efffa3f15d57691b8c0af407607219484111b4974c`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website contradiction fix & offline Chromium check:** resolved the stale `"not been run on a drone or in a flight simulator yet"` / Gate 3 `"Not started"` contradiction in `site/index.html` while keeping `"Nothing has flown"` and `"not flight-ready"` prominent; verified built `_site/index.html` offline in headless Chromium (`chromium-1247`) across desktop (`1280x900`) and mobile (`390x844`) viewports in light and dark themes with zero console/page errors, zero external requests, and zero horizontal overflow.

**Still frontier / not established:** PX4 SITL, any other ArduPilot version or tag, MAVLink signing, real battery discharge/sag dynamics, polygon fences, other failsafe actions/`FS_OPTIONS`, original-mode recovery, real receiver loss and bench RC kill, hardware-in-the-loop, real aerodynamics/radio/packet-loss, real flight, and owner/human flight review. Nothing physical has flown and the safety gate is not closed.

## Update — 10-message MAVLink 2 bridge, opt-in mission-RTL supervisor, polygon fence & dynamic wind/RTL SITL gates, and site matrix (2026-12-13, agent-run)

**Established only for the pinned ArduPilot Copter binary (`Copter-4.6.3`) and offline software checks recorded below.** On stacked local branch `agy/sitl-mission-001` off `agy/sitl-combined-001` (`d9b32d8`, leaving `origin/main` and all 33 directly pinned files byte-identical):

- **Bridge & opt-in supervisor (`src/follow_me/sitl_bridge.py` SHA-256 `d37c2ae0dcdfb3d0ceda8ca75147ef04ef34351060ee6c10b6773023f277ad72`; `src/follow_me/safety_supervisor.py` SHA-256 `591fc3a692323334bcad10b14f98e478dd69925c480d4882c7354b12d68465d8`):** extended the pure-stdlib MAVLink 2 subset from 6 to 10 messages (`SYS_STATUS` ID 1 43-byte MAVLink 2 common layout `<3IHHhHHHHHHb3I` `CRC_EXTRA=124` decoding both `Copter-4.6.3`'s 31-byte base frames and `pymavlink==2.4.50`'s 43-byte extended frames with strict `_check_int` encoder bounds, `COMMAND_LONG` ID 76 33B `CRC_EXTRA=152`, `COMMAND_ACK` ID 77 10B `CRC_EXTRA=143`, `FENCE_STATUS` ID 162 9B `CRC_EXTRA=189`) with byte-exact `pymavlink==2.4.50` parity; separated `UnknownMessageError` from `FrameError` (`unknown_msgid_count` vs `framing_error_count`, preserving `decode_error_count == unknown_msgid_count + framing_error_count`); added source/target-gated read-only `CommandAck`, `FenceStatus`, and `SysStatus` getters plus opt-in `MavlinkAdapter.request_return_to_launch()`; and added opt-in single-shot `SafetySupervisor` mission-RTL escalation (`escalate_return_home=True`, always outranked by manual kill, retrying only if local transmit fails with a transport error or raises) and fail-closed non-GUIDED setpoint suppression (`suppress_non_guided=True, guided_custom_mode=...`, default off).
- **Additive polygon fence & dynamic wind/mission-RTL SITL gates (`tools/sitl_bridge_live_harness.py` SHA-256 `d7e6883f46f9cc689913a393cc936129dad871d63fc10b5549d070a9fd568457`; `tools/setup_sitl_live.sh` unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`):** verified on pinned `Copter-4.6.3` (`92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`):
  - Two consecutive standalone `--scenario polygon` passes (**82 of 82 checks true** each): `/tmp/fm-polygon-review1.json` (`69.46 s`, SHA-256 `6e39ad9adf298bf6b5681f670214549991de7a28ec7a9d6facd647da8f6ea62e`, peak `26.280 m`, return `2.786 m`, `FENCE_STATUS=134`, `SYS_STATUS=134` at `12.6 V`) and `/tmp/fm-polygon-review2.json` (`69.25 s`, SHA-256 `4fdcd7c20a9cb6282175b5b8952ee878aa588c4bcedb2cc2626b21e0c6ca8397`, peak `26.272 m`, return `2.631 m`, `FENCE_STATUS=133`, `SYS_STATUS=133` at `12.6 V`) — both proving 4-vertex `MAV_MISSION_TYPE_FENCE` inclusion polygon upload before checked arming, direct `MavlinkAdapter.fence_status()` breach (`breach_type=3, breach_mitigation=1`) on serial1, `"Polygon fence breached"` / `"Fence breach cleared"`, component-1 RTL, `framing_errors_startup=3` (`<= 5`), `framing_errors_delta=0` across upload/arm/takeoff/flight/RTL/clear, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, no orphan.
  - Two consecutive standalone `--scenario dynamic_rtl` passes (**106 of 106 checks true** each): `/tmp/fm-dynamic-rtl-review1.json` (`95.14 s`, SHA-256 `6dcf33321f8e0cb114cf5b81865e18cff9791c1a94443a4d3cbed3886eac84e7`, `4.375 m` follow, `max_abs_yaw_rate=0.259 rad/s`, `max_yaw_change=94.543°`, `COMMAND_LONG` out `1`, serial1 `COMMAND_ACK` in `0.2495 s`, RTL in `0.0003 s`, `post_rtl_nonzero=0`, `SIM Hit ground at 0.476963 m/s`, auto-disarm `19.7507 s` at `0.0 m` altitude and `0.080 m` from home) and `/tmp/fm-dynamic-rtl-review2.json` (`95.13 s`, SHA-256 `ef1b230e25404501801dcbe4be572be08781fb83526d21f5e1a0b0ea8a06d471`, `4.378 m` follow, `max_abs_yaw_rate=0.2587 rad/s`, `max_yaw_change=94.583°`, `COMMAND_LONG` out `1`, `COMMAND_ACK` in `0.2501 s`, RTL in `0.2512 s`, `SIM Hit ground at 0.509173 m/s`, auto-disarm `19.7508 s` at `-0.008 m` altitude and `0.077 m` from home), both with `SYS_STATUS=185` (`12.6 V`), `framing_errors_startup=3` (`<= 5`), `framing_errors_delta=0` across arm/takeoff/follow/RTL/disarm, zero fence breaches, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, no orphan.
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **10 of 10 passed in 611.71 s** on the same final hashes — unchanged `default` **90/90** (`/tmp/follow-me-sitl-9qtmwz1z/report.json`), `fence` **71/71** (`/tmp/follow-me-sitl-1kn_f405/report.json`), `altitude` **71/71** (`/tmp/follow-me-sitl-b6isv5l_/report.json`), `rc_loss` **74/74** (`/tmp/follow-me-sitl-ubaeq7_x/report.json`), `gcs_loss` **71/71** (`/tmp/follow-me-sitl-mhgoyxku/report.json`), `combined` **104/104** (`/tmp/follow-me-sitl-ksywt0r_/report.json`), `polygon` **82/82** (`/tmp/follow-me-sitl-jww9m43y/report.json`, SHA-256 `52224a474cab78cc9d506ceb0ad89539d87da629a7781a3b65421645e746099d`), `dynamic_rtl` **106/106** (`/tmp/follow-me-sitl-xtuct8y5/report.json`, SHA-256 `f9159c267082f2af903394e3cdca4dd0d9c29385bd83fe5f089fad9a62653c96`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Offline gates, site matrix & Chromium check:** offline pytest **1010 passed, 10 skipped**; Node JS tests **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files including the read-only `#sitl-safety-matrix` table on `site/index.html`; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across `1280x900` and `390x844` in light and dark themes (zero console/page errors, zero external requests, zero viewport overflow).

**Still frontier / not established:** PX4 SITL, any other ArduPilot version or tag, MAVLink signing, exclusion/multi-polygon fences, real battery discharge/sag dynamics, real wind aerodynamics, other failsafe actions/`FS_OPTIONS`, original-mode recovery, real receiver loss and bench RC kill, hardware-in-the-loop, real radio/packet-loss, real flight, and owner/human flight review. Nothing physical has flown and the safety gate is not closed.

## Update — 12-message MAVLink 2 bridge with opt-in SHA-256-48 signing, exclusion polygon fences, and signed multi-sensor RTL SITL gates (2026-12-13, agent-run)

**Established only for the pinned ArduPilot Copter binary (`Copter-4.6.3`) and offline software checks recorded below.** On stacked local branch `agy/sitl-security-001` off `agy/sitl-mission-001` (`ce0e33a`, leaving `origin/main` and all 33 directly pinned files byte-identical):

- **Bridge signing, 12-message subset & software exclusion polygons (`src/follow_me/sitl_bridge.py` SHA-256 `274dff429feed6b9bbe5bd70a95805380d9763605064b0c8e9e4625916149bef`; `src/follow_me/safety_supervisor.py` SHA-256 `6d807fb646d3b07822aa834bde4630bd9a4460af3711cabe9430b0aeb8784225`):** extended the pure-stdlib MAVLink 2 subset from 10 to 12 messages (`STATUSTEXT` ID 253 `<B50sHB` 54B `CRC_EXTRA=83`, `SETUP_SIGNING` ID 256 `<QBB32s` 42B `CRC_EXTRA=71`) with byte-exact `pymavlink==2.4.50` parity; added pure-stdlib opt-in MAVLink 2 SHA-256-48 signing (`MavlinkSigning`, `SignatureError(FrameError)`, `signing_timestamp_now()`, `MavlinkAdapter.setup_signing()`, `AltitudeRefreshTransport.set_signing()`) verifying MAC via `hmac.compare_digest` before updating per-`(link_id, sysid, compid)` replay timestamps (preventing unauthenticated timestamp-poisoning DoS) with fail-closed `allow_unsigned=False` by default and `decode_error_count == unknown_msgid_count + framing_error_count + signature_error_count`; added read-only source-gated `StatusText` (`last_status_text()`, bounded 64-entry `status_texts()`) and deeper sequence counters (`frames_seq_restarts`, `seq_gap_events`, `seq_gap_frames`); and added opt-in `SafetyEnvelope.exclusion_polygons_en` with shared simple-polygon validation and ray-split `"geofence_exclusion"` clamping across step-aware and lookahead paths.
- **Additive exclusion-polygon & MAVLink 2 signed multi-sensor RTL SITL gates (`tools/sitl_bridge_live_harness.py` SHA-256 `e1397ee6a1e93f3497f81d1ad3c474adc096deaa26d8484b2e4feaed37d9b64e`; `tools/setup_sitl_live.sh` unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`):** verified on pinned `Copter-4.6.3` (`92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`):
  - Two consecutive standalone `--scenario exclusion` passes (**86 of 86 checks true** each): `/tmp/fm-exclusion-final1.json` (`65.01 s`, SHA-256 `652530b77cf1e9e242f9abaf0fb00ceb9d17023721853608ffb0b3aba1cb4d76`, peak `12.869 m`, `max_abs_coord=14.542 m < 35 m`, return `2.668 m`, final `[-1.293, 10.119]`, `FENCE_STATUS=125`, `SYS_STATUS=125` at `12.6 V`, `STATUSTEXT=28`) and `/tmp/fm-exclusion-final2.json` (`65.02 s`, SHA-256 `869bb573525f702573073d3d3cc1da91ca543000ad310f6a23a00518f48105b8`, peak `12.863 m`, `max_abs_coord=14.553 m`, return `2.250 m`, final `[-1.344, 10.527]`, `FENCE_STATUS=125`, `SYS_STATUS=125`, `STATUSTEXT=28`) — both proving 8-item `MAV_MISSION_TYPE_FENCE` (`4` inclusion `5001` + `4` exclusion `5002`) upload before checked arming, software exclusion clamp probe (`edge_forward=0.1333`, `inside_forward=0.0`, `"geofence_exclusion"`), interior exclusion breach strictly inside the outer inclusion square, direct serial1 `FENCE_STATUS`/`STATUSTEXT`/`SYS_STATUS`, component-1 RTL & clear, `framing_startup=3`, `framing_delta=0`, clean `SIGTERM`, no orphan.
  - Two consecutive standalone `--scenario signed_rtl` passes (**111 of 111 checks true** each): `/tmp/fm-signed-rtl-final1.json` (`89.36 s`, SHA-256 `e2da1a1c42d400fb3fc3a54ae36ba9be82970fe698fc390d0eb502670a8b4b1a`, verified `1642`, sent `209`, `sig_errors_transition=0`, `signature_errors_delta=3`, follow `2.079 m`, close-approach gate `0.1836 -> 0.0`, signed `COMMAND_ACK` `0.2487 s`, RTL `0.2491 s`, `SIM Hit ground at 0.497630 m/s`, auto-disarm `17.0011 s` at `-0.005 m` alt / `0.013 m` home) and `/tmp/fm-signed-rtl-final2.json` (`88.97 s`, SHA-256 `162a3329d636964d9dc8c47fbe717bf7c84dee29e648393915fdb600ab0d2779`, verified `1637`, sent `208`, `sig_errors_transition=0`, `signature_errors_delta=3`, follow `2.077 m`, close-approach gate `0.1836 -> 0.0`, signed `COMMAND_ACK` `0.2502 s`, RTL `0.2506 s`, `SIM Hit ground at 0.497755 m/s`, auto-disarm `17.0009 s` at `0.0 m` alt / `0.013 m` home), both proving negative unsigned/tampered-anti-DoS/replayed rejection, autopilot serial1 rejection of unsigned `COMMAND_LONG(RTL)`, armed `SETUP_SIGNING` rejection via signed `STATUSTEXT`, BLE/ToF consistency + close-approach camera gate, single-shot signed `COMMAND_LONG(RTL)`, non-GUIDED suppression, `framing_startup=3`, `framing_delta=0`, clean `SIGTERM`, no orphan.
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **12 of 12 passed in 767.45 s** on the same final hashes — unchanged `default` **90/90** (`/tmp/follow-me-sitl-30ta3k3x/report.json`), `fence` **71/71** (`/tmp/follow-me-sitl-fwu_kquv/report.json`), `altitude` **71/71** (`/tmp/follow-me-sitl-unkv3m7a/report.json`), `rc_loss` **74/74** (`/tmp/follow-me-sitl-xmml3u1t/report.json`), `gcs_loss` **71/71** (`/tmp/follow-me-sitl-jrhdlvz2/report.json`), `combined` **104/104** (`/tmp/follow-me-sitl-potkjy11/report.json`), `polygon` **82/82** (`/tmp/follow-me-sitl-315hg61p/report.json`), `dynamic_rtl` **106/106** (`/tmp/follow-me-sitl-2xm7kaw7/report.json`), `exclusion` **86/86** (`/tmp/follow-me-sitl-98jxkqvv/report.json`, SHA-256 `26101ceb503c7191e38a5987ab3595f78e9d77618dd98e7bd01c4ad55e28df85`), `signed_rtl` **111/111** (`/tmp/follow-me-sitl-rsjhg7y7/report.json`, SHA-256 `d71a0d57cd421ddcea57577af3d0c625445329dd919b2fd7d340c817d47dad04`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Offline gates, site matrix & Chromium check:** offline pytest **1107 passed, 12 skipped**; Node JS tests **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files with all 10 scenarios in `#sitl-safety-matrix` on `site/index.html`; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across `1280x900` and `390x844` in light and dark themes (`28` loopback GETs, `0` overflow, `0` console/page errors, `0` external requests).

**Still frontier / not established:** PX4 SITL, any other ArduPilot version or tag, hardware key storage/provisioning security, real battery discharge/sag dynamics, real wind aerodynamics, other failsafe actions/`FS_OPTIONS`, original-mode recovery, real receiver loss and bench RC kill, hardware-in-the-loop, real radio/packet-loss, real flight, and owner/human flight review. Nothing physical has flown and the safety gate is not closed.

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
- PX4/ArduPilot SITL, hardware-in-the-loop, tethered, free-flight, or other physical validation.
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

**Frontier / still NOT established:** All range-only BLE/ToF models, opt-in Kalman tracking, `SafetySupervisor` geofence/kill rules, 3D climb+wind point-mass rollouts, and R3 SPC dry-run panels are strictly **synthetic pre-SITL offline software**. Nothing has flown; no hardware or printable part has been printed, weighed, or tested (`all_cad_parts_unprinted=true`, `r3_printed=false`, `r4_tested=false`, `r5_released=false`, `physical_flight_ready=false`); no PX4/ArduPilot SITL, real autopilot driver, aerodynamic model, real BLE/ToF RF measurement, outdoor route, or owner review exists.

## Update — offline MAVLink 2 bridge skeleton (2026-12-09, agent-run)

On local branch `agy/sitl-bridge-001` from `main` (`bedc197`), a pure-standard-library MAVLink 2 byte layer and `AutopilotAdapter` skeleton was added and tested offline. It covers CRC-16/MCRF4XX, five-message strict encode/decode, a loopback-only UDP transport, fail-closed staleness, and a latching RC kill channel. The expected golden hex is hardcoded and was reproduced by a separate bitwise CRC implementation; the zero HEARTBEAT frame is likewise a hand-built vector, not an external reference.

The offline suite, JavaScript suite, docs sync, and `settlement-007` check passed. Pinned files stayed byte-identical.

### Review fixes (2026-12-09)

A follow-up fix corrected the NED axis mapping (`x` north, `y` east, heading as course over ground from `atan2(vy, vx)` above 0.3 m/s), hardened altitude fallback, added system/component filtering, sequence tracking, an automatic rate-limited heartbeat, and zero-length payload rejection. A geofence integration test now proves a northbound command inside a north corridor is not clamped.

A later fleet-review pass made the sequence contract tolerate duplicate/constant `seq` and sender restarts, added a `poll`/`close` lifecycle, separated the `rc`/`rc_invalid`/`stale` kill causes, pinned UDP peers against spoofed sources, exposed decode/transport/link counters, and made `step_adapter` predict with the adapter's own speed limits and elapsed time. The Quickstart now runs end-to-end, with regression tests for the new sequence, lifecycle, kill-cause, source-trust and limit-prediction behavior, plus behavior tests for the heading gate and freshness edges that also pass on the earlier baseline.

**Still frontier:** no PX4/ArduPilot SITL process was launched, no mode/offboard handshake, arming sequence, packet-loss run, or kill test against a simulator was performed, no MAVLink signing exists, and no hardware or owner review is involved. The SITL gate in [safety.md](safety.md) remains open.

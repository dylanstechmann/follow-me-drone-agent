# History: what was discussed and done

A plain account for agents and for the owner. It follows the order of events. The first fifteen commits were all made on 2026-10-10, in one long working session. The vision and this record were added on 2026-10-24.

## Who did what

- **The owner** gave the direction and the decisions, and supplied facts only the owner knows: the $100 budget, access to 3D printers at FAU's engineering building and the IEEE club, that the IEEE club can run group orders, the purchase of a used Pixel 8a for $250, the preference not to ask for money, and the interest in building many drones.
- **AI coding agents** wrote all the code, tests and docs, ran the web research, and did the calculations. Claude Code wrote the earlier sessions (the commit trailers show Claude Haiku 5.5 for the first thirteen commits, Claude Opus 5.5 for one, and Claude Sonnet 5.5 for one); Kilo wrote the 2026-11-15 scenario integration.
- **Not done by anyone yet:** building or testing any hardware, contacting any supplier, ordering anything, reading the licence files, visiting a lab, running a flight, printing a part, or opening a PCB file. The only CAD files are the four OpenSCAD parts an agent wrote and rendered on 2026-10-26. No review of the code by the owner is recorded.

## Phase 0: origin

The owner pasted a Perplexity comparison of Claude Code, Codex and Grok Build for a repo "similar to my machine-cad-agent repo, but for a drone that would follow me around for footage of me pennyboarding". The shared link could not be opened by the agent, so the pasted text was used. Its claims about pricing, benchmarks and the other repo's structure were not verified and are not used anywhere in the repo. The comparison explains why the repo is written for several agents: the owner works with more than one.

The owner asked for the project and a public GitHub repo. The first agent created `follow-me-drone-agent` (`cbc4cb4`) with a README, safety rules and a rule set for agents.

## Phase 1: skeleton and first code (`b43888f`)

The owner added: the budget is $100, the parts could be built from scratch, and FAU or the FAU IEEE chapter is a possible funding source. The agent wrote the follow controller, which turns a person's box in the camera frame into yaw, forward and climb commands, with unit tests, and added the budget and funding notes. The funding note is now optional (see [vision.md](vision.md)).

## Phase 2: the council (iterations 1 to 5)

The owner described the design idea: like an autonomous vehicle, use many sensors (camera, lidar, radar, geofencing, satellite and cellular and local positioning), where each could do the job alone, but the variety gives fallbacks and acts like a council. Add data for places that trip some sensors (the example was a shed that fools some sensors), adjust sensor attention by local weather, and use a device worn by the rider. The owner also wanted drones built cheaply from individually bought or repurposed parts, 3D printing and low-data SIM cards. The owner asked the agent to plan, do, record, and repeat until told to stop.

Built: architecture, sensors and safety docs (`b50ecd4`), the fusion core (`2e8a8eb`), weather and attention (`4cd6a0d`), place profiles (`0d28898`), and the mode machine, council tick and replay tool (`8b14c7f`). Found and fixed C01 in [decisions.md](decisions.md).

## Phase 3: companions (iteration 6, `33e5978`)

The owner chose a dedicated tag plus the phone app, and worried that it could get "ridiculous" with a motion-capture suit and a sack of transmitters. That produced the rule that any extra device must earn its place, and that the default is none. Built: companion GNSS for the phone and tag. Found C02.

## Phase 4: parts, prices and 3D printing (iterations 7 and 8, `668ec60`, `d1fc007`)

The owner asked to document parts and 3D printing ideas, to explore prices, and to reduce them repeatedly. Built: a parts catalog, cost passes, a cost report, and docs on printing, cost reduction and companion tiers. Found C03, C04 and C10. Main finding: the bench kit fits $100, and a flying drone does not.

## Phase 5: owning the pipeline (iteration 9, `90afffb`)

The owner said the prices were inflated, that FAU engineering and the IEEE club have 3D printers, that they had bought a used Pixel 8a on Swappa for $250, and that they want to own the whole pipeline without paying supplier markups. Built: a raw-materials file, made items costed from materials, a dependency check, and plans for PCBs, motors and lab access. Found C05, C06 and C11. Main finding: an outsourced two-layer board costs less than etching one, so owning the pipeline means owning the design and the ability to swap suppliers, not making every part.

## Phase 6: price audit and the make-or-own ladder (iteration 10, `d9e34e7`)

The owner said the prices were not 2026, asked how to make the chips, lithium cells, autopilot, GPS, ESC, transmitter, motors, steel core, ESP32 and LoRa chip, and said the Pixel was only an example of a cheap used phone. Built: a date on every price, a freshness audit, new research on 2026 prices, and a part-by-part make-or-own ladder. Found C07. Main finding: chips, radios and lithium cells cannot be made at home, while the design, firmware, boards, structure and motors' build can be owned.

## Phase 7: the supply side (iteration 11, `a8bccee`)

The owner asked to make it cheaper, own more, and get closer to the supply side, the factory, the fab and the lab. Built: minimum orders, the cash needed to start, factory-assembled designs, and a supply-side doc. Found C08 and C09. Main finding: going upstream pays for magnets, bearings and assembled boards (the GPS board saves the most), and does not pay for complete motors, props, cells or filament pellets.

## Phase 8: the group order (iteration 12, `bee2c60`)

The owner said the IEEE club can run group orders, and asked for the details to go on GitHub and be kept updated. Built: a public group order plan with roles only, a sync tool that keeps generated doc tables equal to the data, and tests that fail when they drift. No supplier has been contacted and no quote exists.

## Phase 9: the record and the vision (iteration 13, 2026-10-24)

The owner asked for everything discussed to be saved for other AI agents, and stated the money stance and the interest in many drones and in making each part, somewhat. Built: [project-context.md](project-context.md), [vision.md](vision.md), [decisions.md](decisions.md) and this history, with consistency updates to older docs.

## Phase 10: a website, printable parts and new facts (iterations 16 to 20, 2026-10-26)

The owner asked what else could be done for the repo: visualizations and easy dashboards, 3D, databases, AI models, and a website on GitHub Pages where the 3D runs in the visitor's browser, with heavy work on the owner's laptop or a cloud sandbox if needed. The owner added that they can use the printers in FAU's engineering building and can work with a drone club. The agent proposed a menu and a first batch, and the owner said "ok".

- **Iteration 16:** an agent web search found that FAU's safety office prohibits recreational drone use on university property, and that the Boca Raton campus borders Boca Raton Airport's Class D airspace. Both are recorded as rules to confirm. The drone club is recorded as owner-reported, because the search found no university-level FAU drone club. Found C13: the replay example did not reach the modes the progress log said it did. The example now walks every mode at default settings.
- **Iteration 17:** found C14, the cash at minimum orders leaving out the waste allowance, and fixed it. Added the cost per drone for any number of drones, with the PCB assembly fees paid once per order. It is for exploring; the owner has not set a number.
- **Iteration 18:** built the website: an overview, a replay viewer and a cost explorer, built from the repo's data by `follow_me.website` and published by a GitHub Actions workflow. Fusion now reports its gate decisions, and the replay tool writes them into a JSON trace. The agent checked every page in a headless browser at desktop and phone widths, in light and dark themes.
- **Iteration 19:** wrote four printable parts as adjustable OpenSCAD models (test bars, a hole-size gauge, a thrust-stand jig and the tag case) with print cards, and a parts page that shows them in 3D and re-renders them in the browser. OpenSCAD's WebAssembly build made this possible without installing anything, and its Manifold engine renders a part in about 0.15 s. Nothing has been printed.
- **Iteration 20:** the owner asked what to do next and said "ok" to the agent's recommendation. With that agreement, the agent added the MIT licence, updated the workflow's GitHub actions to current versions, turned on GitHub Pages and pushed iterations 16 to 20. The first workflow run passed and published the site at https://dylanstechmann.github.io/follow-me-drone-agent/, and the agent checked the live pages in a headless browser. The agreed next steps: the owner prints the hole-size gauge and the test bars, then a batch that runs the owner's own phone recording through the council, then a camera batch.

## Phase 11: the owner's own recording through the council (iterations 21 to 24, 2026-10-26)

The owner asked whether anything else could be done before going to the printers. The agent listed what to bring and record, and started the phone-data batch the owner had agreed to, which does not depend on the prints.

- **Iteration 21:** a kinematic follow simulation, a point drone flown by the council's commands. It is not a flight simulator. It found that the drone trails a moving rider (the controller has no feed-forward of the rider's speed), that its forward command tops out at 0.6, and that a phone fix alone (4 m) is degraded on every tick, which halves the speed.
- **Iteration 22:** the mode machine's fallbacks are timed in seconds, not ticks, checked at several loop rates in the simulation.
- **Iteration 23:** a GPX importer that keeps only meters and seconds from the first fix. Reading the apps' code showed that `hdop` means different things in GPSLogger and OsmAnd.
- **Iteration 24:** the replay page runs the same Python in the visitor's browser with Pyodide, so a recording can be simulated without uploading it. It also shows a made-up simulated ride, with the distance to the rider over time and a top-down view of both paths.

## Phase 12: the simulated drone keeps up, and holds back when unsure (iterations 26 to 30, 2026-10-26)

The owner asked what else could be done before work away from the computer. The agent recommended fixing the follow logic the simulation had exposed, then the camera batch, then two-phone support, and started the first.

- **Iteration 26:** a Kalman filter estimates the rider's velocity over the ground from the fused estimates and the drone's pose. Readings now carry their measurement's age, so a 1 Hz phone fix on a 2 Hz loop is used once.
- **Iteration 27:** the rider's speed is fed forward into the forward command. In simulation, riders at 2 to 7 m/s are followed 6 to 10 m behind instead of 8 to 31 m. A sudden stop brought the drone within 2 m, so the approaching part now fades out across the follow band (3.4 m). The simulation also found that 3 m noisy fixes bring the drone within 0.3 to 1.8 m of a standing rider, with or without the change. That is recorded as open.
- **Iteration 28:** the website shows the made-up ride with the new controller and the old one side by side, and the replay panel shows the rider's estimated speed and how much of it was fed forward.
- **Iteration 29:** after the owner's "yeah", the agent pushed iterations 26 to 28 and added a safety margin: the controller is shown the rider 2.5 sigmas of the estimate's uncertainty closer than estimated. With honest 3 m errors, a standing rider is no longer approached closer than 8 m, against 0.3 to 1.8 m. The margin relies on honest reported accuracy, which real recordings must check.
- **Iteration 30:** the website's distance chart shows the band the controller aims for, pushed out by the margin, with a too-close line. A tile shows the time spent closer than the band.

## Phase 13: the camera (iterations 31 to 34, 2026-10-26 and 27)

After the owner's "ok", the agent pushed the safety margin and started the camera batch agreed earlier.

- **Iteration 31:** a simulated camera in the kinematic simulation. It is idealised, and passes its boxes through `camera_estimate`. With a phone at 4 m accuracy, adding it turned a degraded follow 21 to 38 m behind into tracking about 87% of the time at about 11 m, and it bridged a gap in the fixes.
- **Iteration 32:** a person detector, YOLOX-Nano (Apache-2.0), in onnxruntime-web (MIT). Ultralytics' YOLOs are AGPL-3.0 and YOLOv7 and v9 GPL-3.0, so they were passed over. It takes about 70 ms a frame on this laptop-class machine. About 4 frames a second on a Pi Zero 2 W is an estimate from ncnn's published benchmark. Checked on three COCO photos.
- **Iteration 33:** the website's camera page. It follows only the person holding a printed marker, blurs everything else before drawing, and runs the repo's Python for what the drone would do. It was checked with a photo and with Chromium's fake camera.
- **Iteration 34:** final checks of all five pages, and the docs.

## Phase 14: measuring the detector, and two phones (iterations 35 and 36, 2026-10-27)

The owner asked again what could be done before work away from the computer. The agent recommended measuring the detector's range, then two-phone support, then refreshing stale prices, and started the first two.

- **Iteration 35:** a tool that measures the detector on COCO photos.
  - It found 89% of people closer than about 4 m with a 70 degree camera, two thirds at 5 to 11 m, half at 11 to 16 m, and few beyond 22 m.
  - The simulated camera now uses that curve instead of an optimistic placeholder.
  - That showed a trap at phone accuracy, which a crop around the expected rider breaks in simulation.
- **Iteration 36:** two recordings of the same walk, from two phones, run as phone and tag. The summary checks the phones' reported accuracy against how far apart they really were. A made-up check showed understated accuracy bringing the drone too close.

## Phase 15: cropping around the rider (iterations 37 to 39, 2026-10-27)

After the owner's "ok", the agent pushed iterations 35 and 36 and added cropping.

- **Iteration 37:** measured on COCO, a crop around a person, enlarged with no extra camera detail, found people 16 to 48 pixels tall 57 to 70% of the time, against 12 to 46% in the whole photo.
- **Iteration 38:** the simulated camera crops around where the council last placed the rider. At phone accuracy, a 4 m/s follow went from 36.8 m behind with 4% tracking to 15.7 m with 65%.
- **Iteration 39:** the camera page. The marker starts a follow, box overlap continues it, and ambiguity stops it. The detector crops around the rider. A fake-camera check followed a rider shrinking to 93 pixels tall, where the whole frame lost them.

## Phase 16: the prices re-checked (iteration 40, 2026-10-27)

After the owner's "ok", the agent pushed iterations 37 to 39 and re-checked the cost model's out-of-date prices.

- **Iteration 40:** 37 of the 41 undated or stale prices were seen on sellers' pages on 2026-10-27, so 47 of 51 sourced prices are now dated within 12 months. The Raspberry Pi 5 4 GB costs $110, not $70. The ESC gate driver the model prices was out of stock at LCSC, and its cheaper second source is no longer listed there. The bare M9N and known-brand 2207 motors cost more. Pass 10 is $239.66 to $544.96 per drone, and the bench kit with a made tag still fits $100, at $69.13 to $99.20.

## Standing instructions from the owner

- Work in plan, do and record cycles, and keep going until told to stop. Each plan goes in [progress.md](progress.md) before the work.
- Report outcomes faithfully. Keep AI assistance visible. Keep the hobby and learning framing.
- Keep the repo public and free of personal data.
- Do not ask for money on the owner's behalf.


## Phase 17: the interactive scenario field lab (iterations 42 and 43, 2026-11-15)

The owner requested outdoor ball and board retrieval, shallow-water pickup with waterproof tentacles, an indoor soda mission, generic objects, and footage following a consenting synthetic pennyboard rider. An AI agent first added an independent standard-library `scenario.py` core with six stable presets, fixed-step z-up traces, retrieval phases, water/capability checks, explicit follow consent metadata, separate drone/onboard/external camera state, events and summaries. Its 61 focused tests and 78 regression tests passed without changing the old 2D follow implementation.

A second AI coding wave connected that core to the static site. `follow_me.website` now generates all six default traces, so presets work without downloading Python. Custom settings run the same module in a same-origin Pyodide worker with stale-response rejection. The new page offers accessible transport and sandbox controls, status and event views, external orbit and simulated onboard cameras, and explicit non-waterproof failure explanations. A procedural three.js renderer draws the schematic world on demand; import/WebGL failure or a non-vendored build uses a top-down SVG instead. No backend, uploads, analytics, external runtime requests, or new vendor dependency were added.

The result is a visualization of simplified synthetic kinematics only. Nothing has flown; no drone, tentacle, gripper, or waterproof hardware exists or has been tested; it is not PX4/ArduPilot SITL and has no realistic fluid or contact physics. The full validation after integration was 401 Python tests and 26 JavaScript tests passing, generated-docs and whitespace checks passing, both non-vendored and fully vendored/rendered site builds succeeding, and a direct vendored-Pyodide custom non-waterproof run returning the expected stopped result. No commit, push, deployment, owner review, or hardware action was performed.

## Phase 18: offline replay outage diagnostics (iteration 44, 2026-11-26)

At the owner's request to reconcile the replay outage-report update with the uncommitted scenario work, an AI coding agent added a replay command that groups intervals without a fused estimate and reports sampled fallback and recovery modes. It validates finite, nondecreasing timestamps before replay and covers startup loss, recovery, end-of-log outages, and conflicting output formats with synthetic tests. The independent 3D scenario implementation and its privacy and synthetic-only framing remain intact.
Runtime verification passed 406 Python tests and 26 JavaScript tests, generated-docs checks, and the synthetic outage example. Interactive WebGL/browser checks remained unrun in the direct repo environment. No commit, push, deployment, owner review, hardware, or SITL flight action was performed.


## Phase 19: offline synthetic handoff export (iteration 45, 2026-11-26)

At the owner's request, an AI coding agent preserved the uncommitted scenario and replay-outage work and added a separate offline handoff report plus conversion CLI. It reads existing synthetic retrieval traces, uses anonymous IDs and deterministic relative-minute conversion, and targets the read-only `synthetic-aerial-handoffs/1` consumer contract without importing or editing the aerial repository. Because the source traces contain no deadlines, prerequisites, or evidence-receipt events, conversion requires an explicit synthetic deadline and never fabricates the other fields. Script phases, grasp, and completion are not physical validation, real delivery, inspection acceptance, or flight readiness.

The 28 focused export tests, 126 focused export/scenario/replay/website tests, full 434 Python tests, 26 JavaScript tests, generated-docs check, and offline `soccer_land` example passed. No commit, push, deployment, owner review, hardware, SITL, or flight action was performed.

## Phase 20: Forget completes the GPX worker race (iteration 46, 2026-11-27)

The bounded portfolio follow-up required an offline repeat with the real Python-enabled GPX worker active. The first new browser regression failed because Forget reloaded the page and terminated the worker before parsing completed. An AI agent added generation-checked local import callbacks and an in-place reset only for that active-worker case, preserving the existing reload behavior checked by the original JSON reproducer. The worker's absent-second-recording value was also corrected so Pyodide 314 receives Python `None` rather than `JsNull`.

The final Chromium run triggered Forget before a delayed real Pyodide parse completed, waited for a nonempty worker trace, and verified that only the four built-ins remained. Valid two-tick stepping and malformed-JSON rejection remained green. The original replay reproducer passed with 55 local static GET requests; the extended worker check recorded 66 local static GET requests across 33 unique paths, no unexpected requests or sockets, and no page errors. All 434 Python tests and 28 JavaScript tests passed, as did generated-docs and diff checks. Fixtures were static and synthetic; no real route, external request, hardware, SITL, flight, commit, push, deployment, or owner review occurred.

## Phase 21: synthetic survey replay and restored input diagnostics (iteration 47, 2026-11-27)

An AI coding agent preserved the survey, outage, scenario, handoff, and Forget work while applying only the prepared `.gitignore` exception for the already-present synthetic bunker-corridor GPX. Its SHA-256 remained `e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22`; all coordinates and timestamps are invented. The broad real-GPX and trace exclusions remain in force.

Inspection confirmed that the local batch had removed the replay CLI's graceful input-file handling and nine missing-file, invalid-UTF-8, and malformed-JSON cases. Both were restored without changing outage or Forget behavior. Fresh offline checks passed 445 Python tests, 28 JavaScript tests, generated-docs validation, GPX parsing and simulation, and the synthetic replay outage example. No browser, network, hardware, flight, commit, push, installation, deployment, or owner review occurred.

## Phase 22: fabrication readiness and synthetic settlement-001 through settlement-007 waves (2026-11-28 to 2026-12-02)

AI coding agents extended the synthetic survey receipt and fleet-coverage pipeline (`survey_receipt.py`, `fleet_survey.py`, gap-distribution fixtures), added the pure-stdlib R0–R5 printable-parts readiness checker (`fabrication.py`, `fabrication/readiness.json`, pinned PrusaSlicer/Blender tooling, and browser overhang/bed/measurement-form upgrades in `agy/fabrication-001`), and built deterministic synthetic portfolio contributions `settlement-001` through `settlement-007` (`settlement.py`, `settlement_multisite.py`, `settlement_ops.py`, `settlement_004.py`..`settlement_007.py`, `r3_tolerance_analyzer.py`, `r3_spc_batch_harness.py`). By `agy/settlement-007` (`394f43e`), the repository had `581` passing Python tests and `37` passing JavaScript tests, including a `48`-batch / `720`-sample synthetic R3 SPC dry-run (`180/180` adversarial rejections) and a 15-row `tag_enclosure` lip-thickness × extrusion-width analytical trade table. All four OpenSCAD parts remained `status: "unprinted"`, no hardware or flight occurred, and no owner review was recorded.

## Phase 23: Wave A autonomy prep — hardening, Iteration 15 range-only, opt-in Kalman follow, pre-SITL safety supervisor, and site SPC panel (2026-12-08)

On isolated local branch `agy/autonomy-prep-001` off `agy/settlement-007` (`394f43e`, leaving `main` and all pinned digests untouched), an AI coding agent executed Wave A (Components A0–A3):

- **A0:** Added strict finite/positive variance and coordinate validation to `fusion.Estimate` and finite non-negative `reliability`/`age_s` validation to `fusion.Reading`, and aligned `replay.main` text/`--json` error handling with `--outages` (exit code `2`, clean stderr, `allow_nan=False`).
- **A1 (Iteration 15):** Added `src/follow_me/range_only.py` (BLE log-distance path-loss model and short-range ToF consistency checks reusing existing `companion_ble`/`tof` attention keys), opt-in `Council.tick(..., range_readings=...)` uncertainty inflation without pulling bearing, conditional trace output, opt-in `sim.RangeSensor`, and `"range_only"` in `website.PY_MODULES`.
- **A2:** Added read-only `RiderTracker.predicted_estimate`, opt-in `Council(follow_filtered=..., close_approach_camera_gate_m=...)`, opt-in synthetic bystander false-positive camera injection in `sim.Camera` (default off, documenting bystander privacy boundaries), and standalone pre-SITL `src/follow_me/safety_supervisor.py` (`AutopilotAdapter` `Protocol`, `SafetyEnvelope` radius/polygon/altitude bounds, latching manual-kill override, and isolated 3D climb + constant/gust wind kinematic harness).
- **A3:** Exported read-only `data/spc_summary.json` from `settlement-007` and rendered a "Synthetic R3 SPC & Lip Trade (Unprinted Dry-Run)" section on `site/parts.html` (preserving the 4 interactive part tabs), and synced `docs/project-context.md`, `docs/progress.md`, `docs/history.md`, and `docs/FRONTIER_VS_ESTABLISHED.md`.

Offline verification passed **713 Python tests**, **37 JavaScript tests**, `docs_sync --check`, `settlement_007 check`, a 99-file offline site build (`--vendor --render-parts --render-previews`), and offline headless Chromium regressions (`parts-readiness.cjs` in light and dark themes at 1280 px & 390 px including sticky-header scroll alignment, and `replay-forget.cjs` with real vendored Pyodide). Everything remains synthetic offline software: nothing has flown, no part has been printed or tested, and at that point no PX4 or ArduPilot SITL had run; no commit, push, deployment, or owner review occurred.

## Phase 24: offline MAVLink 2 SITL bridge skeleton (2026-12-09)

On local branch `agy/sitl-bridge-001` from `main` (`bedc197`), an AI coding agent added the documented next step: a pure-stdlib, offline MAVLink 2 byte layer implementing the pre-SITL `AutopilotAdapter` contract. `src/follow_me/sitl_bridge.py` adds CRC-16/MCRF4XX, strict encode/decode for HEARTBEAT, LOCAL_POSITION_NED, RC_CHANNELS, SET_POSITION_TARGET_LOCAL_NED and ALTITUDE, a loopback-only UDP transport, and a fail-closed `MavlinkAdapter` with latching RC kill, staleness, and body-frame velocity/yaw-rate mapping. `tests/test_sitl_bridge.py` covers reference CRC agreement, golden bytes, truncation, strict decode rejections, adapter state, supervisor integration, and loopback UDP. `docs/sitl-bridge.md` records the subset, limits, non-claims and next steps.

No PX4/ArduPilot SITL process was started, no hardware was attached, and nothing flew. Full offline verification passed, but the actual SITL gate remains open. No owner review is recorded.

## Phase 25: sitl-bridge-001 review fixes (2026-12-09)

On the same local branch, an AI coding agent fixed a review finding that had swapped the NED axes: `LOCAL_POSITION_NED` `x` now maps to north and `y` to east, with heading as course over ground from `atan2(vy, vx)` above 0.3 m/s, and a geofence integration test covers a northbound command inside a north corridor. The altitude fallback was kept relative-then-local-then-previous and covered with truncated-frame and NaN-relative tests. Link handling added optional system/component filtering, duplicate/out-of-order sequence drops, an automatic rate-limited heartbeat, and zero-length payload rejection. Documentation was corrected, and all offline gates passed. No SITL run, hardware, or flight occurred, and no owner review is recorded.

## Phase 26: sitl-bridge-001 fix2 test and counter gaps (2026-12-09)

On the same local branch, an AI coding agent closed the remaining review gaps. `tests/test_sitl_bridge.py` now explicitly proves the 255→0 sequence wrap is accepted (two frames sent through a fake transport, both decoded as 255 then 0, with no stale drop), exercises the `ALTITUDE` keep-previous branch with both altitude fields NaN (previous 6.5 m value kept, altitude freshness not refreshed), and proves `heartbeat_interval_s=None` sends no automatic heartbeat, so the earlier wording about a tested previous-altitude fallback is now accurate. A `frames_filtered` counter records `accept_system_id`/`accept_component_id` drops, and `poll(max_datagrams=0)` is now a documented `ValueError`. Documentation was corrected, and all offline gates passed. No SITL run, hardware, or flight occurred, and no owner review is recorded.

## Phase 27: sitl-bridge-001 fleet-review hardening (2026-12-10)

On the same local branch, an AI coding agent fixed a high-severity independent fleet review of the pre-SITL bridge. Sequence handling now accepts duplicate/constant `seq` and restarted senders (resynchronising from the second restart frame) while dropping only genuinely older frames. The adapter gained a `poll`/`close` lifecycle, `kill_reason()` separating `rc`/`rc_invalid`/`stale`, peer/link state, decode and transport error text, and source-rejected counters; UDP peers are pinned against spoofed senders, and transport `OSError`s no longer escape polling or sending. `step_adapter` polls before reading state and predicts geofence/altitude clipping with the adapter's real speed limits and elapsed time. The Quickstart now runs end-to-end, and regression tests cover each finding. No SITL run, hardware, push, or flight occurred, and no owner review is recorded.

## Phase 28: live SITL gate on `agy/sitl-bridge-001` (2026-12-11, agent-run)

The owner asked for an opt-in live ArduPilot SITL gate, not another offline skeleton. The prepared external assets were an ArduPilot Copter `Copter-4.6.3` build at commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538` under `/tmp/ardupilot-sitl`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, and `/tmp/sitl-venv` with `pymavlink` 2.4.50.

Added `AltitudeRefreshTransport` because ArduPilot never sends `ALTITUDE` (141): on poll it appends a synthetic frame whenever a last position exists, at most every 100 ms, with component 190 and its own sequence under a shared lock. The harness launches SITL in a fresh `/tmp` directory on an explicitly reserved port block and instance 55, connects a pymavlink GCS on serial0, waits for EKF and GUIDED, arms and takes off, then drives the real council and supervisor through the adapter. It clamps with a temporary radius envelope and a temporary altitude ceiling, injects channel 6, releases, creates adapter B, freezes SITL for staleness, resumes for recovery, injects an older frame, a duplicate and a spoofed sender, closes everything and writes one JSON report. The pytest wrapper skips by default, uses a 480 s timeout, and runs the harness under the SITL venv with its own process group; a second wrapper test sends `SIGTERM` and checks the cleanup.

Bring-up found real issues: ArduPilot drops packets whose system and component id both equal its own 1/1, TCP must connect after the listener exists, SITL emits short 2-byte startup fragments, and the healthy staleness loop was already sending zero, so the two zero cases had to be separated. After the adversarial review, the pins became fatal, the port block and cleanup were hardened, a real temporary-supervisor radius/altitude clamp phase and old/duplicate/spoof injections were added, and the run still passed, not weakened: two consecutive 88-of-88 passes on 2026-12-11, 67.6 s and 66.6 s of report wall time, with first zeros 0.1012/0.1019 s and stale zeros 2.0032/2.0038 s, 0.290 m kill drift on both and about 1.91 m recovery motion. Reports are `/tmp/follow-me-sitl-final1/report.json` and `/tmp/follow-me-sitl-final2/report.json`.

The ordinary suite stayed green with both live tests skipped: 782 Python tests passed with two skips, 37 JavaScript tests passed, and the docs-sync and settlement-007 checks passed. The safety gate is still not fully closed: no hardware, receiver, bench kill, PX4 run, real flight or human review. Nothing was committed.

## Phase 29: sitl-bridge-001 remaining audit fixes (2026-12-11)

On the same local branch, an AI coding agent applied the remaining audit fixes without committing. The setup script now reruns over an existing venv (`uv venv --allow-existing`) and the source checkout, keeps exact pins, and documents that `--check` fails by default, warns and exits 0 under `--allow-other`, and needs `--allow-other` at a custom root because the binary hash is path-dependent. The harness documents the defensive base-port block and warns on either 9555 bind failure, serializes `non_fatal`, and hard-checks both poller errors. The synthetic altitude respects `max_datagrams`. Documentation now says the harness is the only tool/runtime Python module that requires pymavlink (the regression test imports it only optionally), records hash-based run identity, the persistent-position synthesis caveat, the filter and the two component-190 reasons, and corrects the stale pre-SITL, count, `TERM/INT`, `--check`, gate and reference wording.

The setup rerun rebuilt to the same binary hash and two `--check` runs passed. Two live runs after the fixes passed 90 of 90 checks in 66.5 s each, and the wrapper suite passed twice; ordinary pytest still skips the live tests. No hardware, real flight, owner review, commit, push, tag or `main` change occurred.

## Phase 30: sitl-bridge-001 residual audit fixes (2026-12-11, agent-run)

On the same local branch, an AI coding agent closed the last residual review findings without committing. Current-state wording now says SITL-exercised/pre-flight and keeps `SYNTHETIC_PRE_SITL` only as a commented legacy name; the adapter/harness status, `accept_component_id` regression-only scope, 9555 Irlock origin, `--check` default-mode behavior, first-zero timing and README hardware gap were corrected.

The harness now takes the shared lock around temporary clamp steps, preflights `pgrep`, raises an explicit error instead of a stripped `assert`, sets the report path and signal handlers before setup so an early `SIGTERM` still writes a report, and sets `sitl_stopped` before each `SIGSTOP`. The 9555 probe binds without `SO_REUSEADDR` so reuse-masked UDP occupancy warns, proven with separate UDP and TCP occupants. The setup verifier now requires an executable binary.

The setup rerun rebuilt to the same hash and `--check` passed twice; a non-executable binary failed both modes. Two live runs passed 90 of 90 checks each (both pre-current hash), the wrapper suite passed three tests including the new early-SIGTERM report test, and the ordinary suite stayed green with three live skips. The safety gate remains not fully closed, and nothing was committed, pushed, tagged or merged to `main`.

## Phase 31: sitl-bridge-001 thread-stop race (2026-12-11, agent-run)

On the same local branch, an AI coding agent closed the last shutdown race without committing. A `SIGTERM` between worker construction and `start()` made cleanup join an unstarted thread; `RcSender.stop()` and `Poller.stop()` now set the stop event, join only when started, and the RC socket closes exactly once, with repeated stops safe. The regression test stops both threads twice before starting them.

The external-`SIGTERM` wrapper test passed 8 of 8 with `sitl_terminated` and `no_spawned_sitl_remains` true, returncode -15 and no orphan each time; the full three-test wrapper passed 3 of 3, one fresh gate passed 90 of 90, and the ordinary suite stayed green with 784 passed and the three live tests skipped; the new regression test runs with or without pymavlink. Setup `--check` passed. That gate (`/tmp/follow-me-sitl-q2xl4bk6/report.json`) and the final3/final4 pair are historical and predate the current harness hash, and both wrapper runs above were pre-margin; a later harness-only ceiling-margin fix produced final6. Rerun on the current hash, the wrapper passed 3 of 3 in 72.63 s (79.7 s overall) with a 90 of 90 gate (`/tmp/follow-me-sitl-jo0lix1s/report.json`), a 12 of 12 cleanup report (`/tmp/follow-me-sitl-3kxxqdf5/report.json`) and an early-`SIGTERM` report, with `sitl_terminated`/`no_spawned_sitl_remains` true, `sitl_returncode -15`, `sigterm_clean=true`, `sigkill_used=false` and no arducopter; the external-`SIGTERM` test also passed 8 of 8 on the current hash. Nothing was committed, pushed, tagged or merged to `main`.

## Phase 32: sitl-bridge-001 ceiling-snapshot jitter fix (2026-12-11, agent-run)

On the same local branch, an AI coding agent fixed a harness race without touching source. The temporary live altitude ceiling had been pinned exactly to the sampled altitude, so a hover jitter drop of less than 0.06 m produced a tiny nonzero proportional climb; the supervisor and `step_adapter` were not defective. The harness now sets the ceiling 0.25 m below the sampled altitude and records the full-precision ceiling.

`/tmp/follow-me-sitl-final5/report.json` first exposed the jitter; `/tmp/follow-me-sitl-final6/report.json` then passed 90 of 90 on the previous harness hash (the docstring-only predecessor to final7) in a 69.7 s report span with `non_fatal=[]`, a clean `SIGTERM` (returncode 0) and no spawned arducopter. It measured 252 synthetic altitudes, zero known-frame and zero outbound decode failures, adapter decode errors 1,603 / 106, a 4.997 m hover over 0.052 m, 1.964 m forward at mask `0x05C7` with `vx` 0.5206 m/s and zero `vy`/`yaw_rate`, radius clamp forward 0.245, a 4.7175 m ceiling from a sampled 4.968 m with climb 0, a 0.489 m/s kill with first zero 0.1144 s after RC and 0.318 m drift in 1 s, a 2.0268 s stale zero, 1.0078 s freshness after `SIGCONT`, 1.857 m recovery in 2 s and 236 recovered frames, 1,040/144 frames, zero transport errors and the injected old/duplicate/spoof outcomes. The full wrapper 3 of 3 and external-SIGTERM 8 of 8 from this phase predate the margin edit and the later docstring edit; rerun on the current hash, the wrapper passed 3 of 3 in 72.63 s (79.7 s overall; 90 of 90 gate, 12 of 12 cleanup report, early-report test passed) and external-SIGTERM passed 8 of 8, all with `sitl_terminated`/`no_spawned_sitl_remains` true, `sitl_returncode -15`, `sigterm_clean=true`, `sigkill_used=false` and no arducopter. Nothing was committed, pushed, tagged or merged to `main`.

## Phase 33: sitl-bridge-001 harness docstring refresh (2026-12-11, agent-run)

On the same local branch, an AI coding agent corrected the stale harness docstring only, with no behavior change. The harness SHA-256 moved from `8c7a609e2245607477862425fcbd103b080820f9d46199807bfe51208699d969` to `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`; setup stayed `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`. `/tmp/follow-me-sitl-final6/report.json` remains the previous-hash, docstring-only predecessor.

`/tmp/follow-me-sitl-final7/report.json` then passed 90 of 90 on the byte-identical code in a 68.3 s report span (69.5 s external process time) with `non_fatal=[]`, a clean `SIGTERM`, returncode 0, `sigkill_used=false` and no spawned arducopter. It measured 251 synthetic altitudes, zero known-frame and zero outbound decode failures, adapter decode errors 1,603 / 106, a 4.997 m hover over 0.052 m, 1.952 m forward at mask `0x05C7` with `vx` 0.5206 m/s and zero `vy`/`yaw_rate`, radius clamp forward 0.5, a 4.7177 m ceiling from a sampled 4.968 m with climb 0, a 0.489 m/s kill with first zero 0.1031 s after RC and 0.290 m drift in 1 s, a 2.0073 s stale zero, 1.0052 s freshness after `SIGCONT`, 1.915 m recovery in 2 s and 236 recovered frames, 1,039/145 frames, zero transport errors and the injected old/duplicate/spoof outcomes. The full wrapper and external-SIGTERM test were then rerun on the current hash: 3 passed in 72.63 s (79.7 s overall; 90 of 90 gate `/tmp/follow-me-sitl-jo0lix1s/report.json`, 12 of 12 cleanup `/tmp/follow-me-sitl-3kxxqdf5/report.json`, early-report test wrote a `SIGTERM` report) and 8 of 8 external-SIGTERM passes. Every cleanup report had `sitl_terminated` and `no_spawned_sitl_remains` true, `sitl_returncode -15` (0 for the gate), `sigterm_clean=true`, `sigkill_used=false`, empty post-run PID lists and no surviving arducopter. Nothing was committed, pushed, tagged or merged to `main`.

## Phase 34: sitl-fence-001 branch and documentation housekeeping (2026-12-11)

On local branch `agy/sitl-fence-001` from `origin/main` (`c52a87d`), an AI coding agent corrected stale documentation before the fence work: the architecture principle and out-of-scope list now say the MAVLink adapter and opt-in pinned SITL harness exist, the SITL and frontier docs say the harness and setup script are tracked but keep SHA-256 values as run identity, the camera doc lists cropping as implemented in simulation and the page rather than missing, and the replay log note regains `role="status"`. No behavior changed and no gate closed.

## Phase 35: sitl-fence-001 additive autopilot fence scenario (2026-12-11, agent-run)

On the same local branch, an AI coding agent added an opt-in `--scenario fence` to the live harness without changing the default gate or its `FENCE_ENABLE 0` base. The scenario configures a Copter circle fence (`FENCE_TYPE 2`, `FENCE_ACTION 1` RTL, 30 m radius, 2 m margin, 30 m altitude parameter), disables fence avoidance so a forward setpoint crosses the boundary, and drives the vehicle under a 500 m software-supervisor envelope that only commands forward. It requires exact parameter read-back, an initial clear FENCE_STATUS, a boundary breach with pose over 30 m, the fence STATUSTEXT, RTL with the vehicle armed, no supervisor clamp/kill, a forward frame beyond the radius, at least 2 m of return, a cleared breach, and a final position inside the circle.

The first live attempt exposed that `FENCE_TYPE 1` is the altitude bit, not circle; the vehicle flew 214.8 m without a breach. A later run sampled the first breach pose at 29.983 m, so the distance check now allows a 0.25 m sampling tolerance while still requiring status/type/count. With `FENCE_TYPE 2` and that tolerance, two consecutive final-hash runs passed 69 of 69 checks each (`/tmp/follow-me-fence-14/report.json`, 76.8 s; `/tmp/follow-me-fence-15/report.json`, 76.8 s), with breaches at 30.399 m and 30.400 m, RTL in 0.9120 s and 0.4019 s, 2.451 m and 2.625 m of return, 27.948 m and 27.776 m final distance, `fence_supervisor_clamped=false`, zero transport errors, clean `SIGTERM`, returncode 0 and no spawned arducopter. The final wrapper run also passed the unchanged default gate at 90 of 90 and the fence gate at 69 of 69; the external-`SIGTERM` test passed 8 of 8 with returncode -15 and no orphan.

Focused offline tests cover parsing, additive parameters, read-back mismatches, status/text parsing, every fail-closed observation, and report failure paths. The ordinary suite passed 807 with the four live tests skipped; the 37 JavaScript tests, docs sync, settlement-007, BOM, compileall, diff check, and setup `--check` all passed. At that point this closed safety gate 2 only for the pinned synthetic circle/RTL scenario (superseded by Phase 36); gate 1 remains pinned-SITL-only, gate 3 remains software-half-tested, and no hardware, PX4, real flight or human review exists. Nothing was pushed, tagged, merged, or published.

## Phase 36: sitl-fence-001 independent-review fixes (2026-12-11, agent-run)

An independent reviewer failed the first fence commit primarily because circle-only enforcement cannot close an altitude-cap gate. On the same local branch, an AI coding agent added a second additive `--scenario altitude`: altitude-only `FENCE_TYPE 1` at a 12 m cap, a 50 m supervisor ceiling, full climb through the cap, and fail-closed MAXALT FENCE_STATUS, `Max Alt fence breached`, component-1 RTL, no supervisor clamp/kill, climb frame, 2 m descent, breach clearing and final altitude below the cap. Gate 2 now requires both circle and altitude.

The remaining findings were fixed together: one `FENCE_ENABLE 1` emission; scenario set before temp creation; autopilot mode filtered to component 1 with the mixed mode metric removed; maximum-observed radius tracking instead of a tolerance; poller stopped before close; `RTL_AND_LAND` named accurately without landing claims; `FENCE_AUTOENABLE`/`RTL_CONE_SLOPE` read back; and the old 9f06/final7 evidence labelled historical.

Final-hash evidence: circle passed 71/71 in `/tmp/follow-me-fence-21`, `-22` and `-23` (77.6/77.1/78.4 s, breaches 30.587/31.464/31.364 m); altitude passed 71/71 in `/tmp/follow-me-alt-3`, `-4` and wrapper `/tmp/follow-me-sitl-br5g713v` (75.7/76.2/75.8 s, MAXALT breaches 12.373/12.370/12.289 m, descent 2.048/2.047/2.086 m). The full wrapper passed 5 of 5 in 226.91 s with the unchanged default at 90/90; the external `SIGTERM` test passed 8 of 8 with returncode -15, clean termination and no orphan. The ordinary suite passed 826 with five live skips; JavaScript, docs sync, settlement-007, BOM, compileall, diff check and setup `--check` all passed. Gate 2 is closed only for the pinned synthetic circle and altitude scenarios; nothing was pushed, tagged, merged or published.

## Phase 37: sitl-failsafe-001 autopilot RC-loss and GCS-loss failsafe scenarios (2026-12-11, agent-run)

On local branch `agy/sitl-failsafe-001` from `origin/main` `02d0fca` (including PR #7), an AI coding agent added two additive opt-in SITL scenarios without changing default/circle/altitude behavior. Both enable `ARMING_CHECK` and exactly one autopilot failsafe, read back every parameter, use a 500 m/50 m zero-setpoint supervisor envelope, and fail closed if the autopilot reaction is missing. On the ground each proves a checked arm is rejected while the failsafe is active and accepted after it clears; in the air each requires the component-1 STATUSTEXT, critical status, RTL, staying armed and RTL, no supervisor clamp/kill, a still-ticking supervisor, a fresh adapter with no kill reason, and a bounded response. RC loss uses SITL's `SIM_RC_FAIL 1` no-pulse mechanism with `FS_THR_ENABLE 1`; GCS loss pauses a real system-255 heartbeat with `FS_GCS_ENABLE 1` and a 2 s timeout while every non-GCS process stays up.

The final harness SHA-256 is `e93edca90d116e4598c684ccd0bc665372db24d306064cd6bb53dbf42bbd293b`. RC loss passed 74 of 74 three times (`/tmp/follow-me-sitl-u5j5i8yi`, `/tmp/fm-rc-final1`, `/tmp/fm-rc-final2`, 66.3/66.3/66.31 s, 1.0041/1.0045/1.0048 s responses); GCS loss passed 71 of 71 three times (`/tmp/follow-me-sitl-8agof9b5`, `/tmp/fm-gcs-final1`, `/tmp/fm-gcs-final2`, 67.06/68.06/68.07 s, 1.7559/1.7569/1.7584 s responses). All had `non_fatal=[]`, RTL, no clamp/kill, zero transport errors, clean `SIGTERM` and no orphan. The full wrapper passed 7 of 7 in 355.37 s with the unchanged default at 90/90, circle at 71/71 and altitude at 71/71; external `SIGTERM` passed 8 of 8 additional repetitions with returncode -15 and no orphan. Offline, 848 tests passed with the seven live tests skipped; JavaScript, docs sync, settlement-007, BOM, compileall, diff check and setup `--check` passed. Gate 3 is now partly met from the software side only; a real receiver, bench kill, hardware/HITL and human review remain open. Nothing was pushed, tagged, merged or published.

## Phase 38: sitl-combined-001 bridge telemetry hardening, unified combined-safety SITL gate, and site sync (2026-12-13, agent-run)

On stacked local branch `agy/sitl-combined-001` off `agy/sitl-failsafe-001` (`08df7ea`, leaving `origin/main` and all 33 directly pinned files byte-identical), an AI coding agent hardened the pure-stdlib MAVLink 2 bridge, fixed a latent live-harness sequence race, added an additive combined-safety SITL scenario through RTL landing/auto-disarm, and resolved the simulator contradiction on the website overview page:

- **Bridge (`src/follow_me/sitl_bridge.py`, SHA-256 `a91f6a35c17e0617c89acd93f80430422ee245fbc2a9496139a2aeab40f02a24`):** extended D27 from 5 to 6 messages with `ATTITUDE` (ID 30, `CRC_EXTRA` 39, `<I6f`, 28 bytes) supplying true nose yaw (`[0, 360)` clockwise from north) from the accepted autopilot source with seamless `LOCAL_POSITION_NED` course-over-ground fallback when stale/absent (and non-finite position/velocity guards); exposed read-only frozen `AutopilotState` (`armed`, `custom_mode`, `system_status`, `base_mode`, `updated_s`) from accepted autopilot `HEARTBEAT` frames without altering default kill or `SafetySupervisor` behavior; forwarded `MavlinkAdapter.poll(max_datagrams)` via cached callable-identity dispatch while keeping zero-arg custom transport compatibility; and added `AltitudeRefreshTransport.recent_frames`.
- **Harness (`tools/sitl_bridge_live_harness.py`, SHA-256 `010fd9d096e5d666852957a864981e3b0f1fb69ec3b9b664dd95065664c796c3`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`):** fixed the latent `default` duplicate-injection race via `select_injection_frames` over `recent_frames` (proven live when `last_seq` landed on a 40-byte `ATTITUDE` frame); left the 5 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`) and their parameter sets and check counts unchanged; and added additive `--scenario combined` enabling `ARMING_CHECK 1`, circle + altitude fences (`FENCE_TYPE 3`, `FENCE_ACTION 1`), `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, and low-battery RTL (`BATT_FS_LOW_ACT 2`, `BATT_LOW_TIMER 1`, `BATT_LOW_VOLT 10.5`, `BATT_ARM_VOLT 11.2`, `RTL_ALT_FINAL 0`, `RTL_LOIT_TIME 0`) concurrently under live `Council -> SafetySupervisor -> MavlinkAdapter` follow control through RTL return, descent, touchdown, and auto-disarm (latching RTL exits, post-disarm re-arms, and `breach_count > 0` transient fence breaches fail-closed).
- **Live SITL evidence (pinned `Copter-4.6.3` / `pymavlink==2.4.50`):** two consecutive standalone `--scenario combined` passes achieved **104 of 104 checks true** each (`/tmp/fm-combined-review1.json` in `91.04 s`, `/tmp/fm-combined-review2.json` in `90.09 s`; `177`/`175` decoded `ATTITUDE` frames, `352.747°`/`352.75°` takeoff nose yaw, `2.071 m`/`2.072 m` live follow, `Battery Failsafe` RTL in `1.2567 s`/`1.2555 s`, `SIM Hit ground`, auto-disarm on both GCS and bridge `AutopilotState` in `20.5076 s`/`19.7552 s` at `-0.014 m`/`0.0 m` altitude and `0.013 m` from home, zero fence breaches, zero supervisor clamps/kills, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, no orphan). The full opt-in wrapper passed **8 of 8 in 444.59 s** on the same final hashes: `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, and both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website & docs:** fixed the stale `"not been run on a drone or in a flight simulator yet"` / Gate 3 `"Not started"` contradiction in `site/index.html` while keeping `"Nothing has flown"` and `"not flight-ready"` prominent; recorded Decisions D30 and D31 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/progress.md`, and `README.md`. Offline verification passed **911 passed, 8 skipped** in pytest, **37 passed** in Node JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, website build (`68` files), offline headless Chromium (`chromium-1247`) verification of `_site/index.html` across 4 viewport/theme combinations (`28` loopback-only GETs, zero console/page errors, zero overflow), and `git diff --check`. Nothing physical flew, no hardware/PX4/real receiver/human review exists, and nothing was pushed, tagged, or merged to `main`.

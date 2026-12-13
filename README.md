# follow-me-drone-agent

A personal hobby and learning project: a drone that follows a skater (pennyboarding) and records footage. Today it is a planning, modelling and simulation repo. There is no real-flight code, and nothing physical or real has flown.

## Start here

- **AI agents:** read [AGENTS.md](AGENTS.md) for the rules, then [docs/project-context.md](docs/project-context.md) for what exists, what is only a plan, and how to continue.
- **Why this exists and where it is going:** [docs/vision.md](docs/vision.md).
- **What was decided, and what was corrected:** [docs/decisions.md](docs/decisions.md).
- **What was discussed and done, in order:** [docs/history.md](docs/history.md).
- **The website:** https://dylanstechmann.github.io/follow-me-drone-agent/, a replay viewer, an interactive synthetic 3D scenario sandbox, a cost explorer and printable parts in 3D, built from this repo's data and published by GitHub Actions ([docs/website.md](docs/website.md)).

## Direction

The owner's stated direction (2026-10-24): to be curious about building many drones, and the software that may power them, by getting each part themselves, somewhat, instead of using off-the-shelf components. The owner expects that to bring more control, power, money, understanding and capabilities. This is a direction for choosing between options, not a plan of record. See [docs/vision.md](docs/vision.md).

The owner does not like asking for money. Nothing in the plan depends on outside funding.

## Status

- **Built and tested (standard-library Python plus pytest):** the follow controller, fusion of several position sources, weather and place-based weights, a mode machine that falls back when sensors drop out, companion GNSS for a phone and a tag, a replay tool, a Kalman filter for the rider's motion with the speed fed forward into the follow command, a safety margin that holds the drone back when the rider's position is uncertain, a kinematic follow simulation (a point drone flown by the follow logic, not a flight simulator), a data-driven cost and supply model with a dependency check and costs for any number of drones, a synthetic sortie-to-settlement telemetry summary and `settlement-001` contribution emitter ([docs/settlement-001.md](docs/settlement-001.md)), a 7-site `settlement-002` multi-site contribution and unprinted-parts fabrication handoff emitter ([docs/settlement-002.md](docs/settlement-002.md)), a 9-site `settlement-003` operations contribution emitter (`operations-contribution/1`, simulation/`R0` concept only; [docs/settlement-003.md](docs/settlement-003.md)), and a 9-site `settlement-004` operations contribution and unprinted-spares/midday-solar-charging coupling emitter (`operations-contribution/2`, simulation/`R0` concept only; [docs/settlement-004.md](docs/settlement-004.md)), and a 9-site, 14-repo `settlement-005` operations contribution, reconciled spares/solar coupling v2, and blank non-authorizing R3 calibration worksheet emitter (`operations-contribution/3`, simulation/`R0` concept only; [docs/settlement-005.md](docs/settlement-005.md)), and a 9-site, 14-repo `settlement-006` R3 benchtop tolerance analyzer, offline dry-run measurement validator, solid-STL mass/DFM proofs, Florida Day-2 convective storm charging/scouting coupling, and operations contribution emitter (`operations-contribution/4`, simulation/`R0` concept only; [docs/settlement-006.md](docs/settlement-006.md)), and a 9-site, 14-repo `settlement-007` seeded multi-print R3 SPC batch dry-run harness, quantitative `tag_enclosure` lip-thickness × extrusion-width trade study, and operations contribution emitter (`operations-contribution/5`, simulation/`R0` concept only; [docs/settlement-007.md](docs/settlement-007.md)). A separate 3D scenario core generates six deterministic follow/retrieval presets and configurable sandbox traces; it is simplified kinematics, not PX4/ArduPilot SITL. A pure-standard-library MAVLink 2 byte layer and adapter (`sitl_bridge.py`, ten-message subset including `ATTITUDE` nose yaw, read-only `HEARTBEAT`, `SYS_STATUS`, `FENCE_STATUS`, and `COMMAND_ACK` state, split unknown-msgid vs framing counters, and opt-in `request_return_to_launch()`) implements the `AutopilotAdapter` contract; an opt-in pymavlink harness in `tools/` (test-only; SITL assets stay out of repo and the runtime, and the default suite never runs it) has passed repeated live runs against pinned ArduPilot Copter SITL across eight scenarios, including additive autopilot-owned circle, altitude, and uploaded inclusion-polygon fence/RTL scenarios, RC-loss and GCS-loss failsafe scenarios with arming checks enabled, a unified combined-safety scenario through low-battery RTL descent, touchdown, and auto-disarm, and a windy/turning `follow_filtered` scenario escalating a sensor dropout through bridge `COMMAND_LONG(RTL)`, serial1 `COMMAND_ACK`, non-GUIDED setpoint suppression, and auto-disarm (2026-12-11 / 2026-12-13, [docs/sitl-bridge.md](docs/sitl-bridge.md)). These run on recorded or synthetic data only. A website shows the replay, the simulated follow, an interactive 3D scenario sandbox and the costs in the browser, and runs the simulation on a visitor's own GPX recording without uploading it. Its camera page runs a person detector in the browser, follows only the person holding a printed marker, and blurs everyone else.
- **Planned and documented:** the routes to make each part ([docs/make-own-ladder.md](docs/make-own-ladder.md)), the factory and lab routes ([docs/supply-side.md](docs/supply-side.md)), and a public IEEE group order plan ([docs/group-order.md](docs/group-order.md)) that nobody has acted on yet.
- **Designed, not printed:** four printable parts as adjustable OpenSCAD models (test bars, a hole-size gauge, a thrust-stand jig and the tag case), shown in 3D on the website with R0–R5 readiness checks, an assumed printer-bed outline, live overhang shading, PrusaSlicer R2 estimates alongside catalog estimates, build-time headless Blender turntable previews/GLBs, and a local-only print measurement form ([docs/fabrication-readiness.md](docs/fabrication-readiness.md)). None has been printed or tested.
- **Not built:** person detection on a drone (it runs only in the browser so far), a PX4 or hardware-in-the-loop run, any hardware driver or hardware connection for the adapter (it emits MAVLink, but nothing talks to a real flight controller), and any PCB or firmware file. The ArduPilot SITL harness is synthetic; its default scenario disables `FENCE_ENABLE`, `ARMING_CHECK` and the failsafe parameters, while opt-in circle/altitude/polygon fence, failsafe, combined-safety, and dynamic-wind/mission-RTL scenarios enable those layers on the pinned binary and passed, so safety gates 1–2 and the software half of gate 3 have pinned synthetic SITL evidence only ([docs/sitl-bridge.md](docs/sitl-bridge.md)).
- **Never done:** flying, building or testing hardware, contacting a supplier, or placing an order. No tentacle or waterproof gripper hardware exists; those are schematic scenario elements only.
- Do not use this code to fly anything near people until the safety plan in [docs/safety.md](docs/safety.md) is met.

## Budget

The working budget is $100 for the bench and pipeline work, so simulation comes first. The cost passes in [docs/cost-reduction.md](docs/cost-reduction.md) show on paper that a bench kit with a made tag fits $100, and that a flying drone does not. Prices carry their own dates, and most were re-checked on 2026-10-27 ([docs/price-audit.md](docs/price-audit.md)). See [docs/budget.md](docs/budget.md) and [docs/pipeline.md](docs/pipeline.md).

## Planned scope

- Person tracking from a camera feed, so the drone keeps the rider in frame.
- Follow-distance and framing control, with the rider as the target.
- Simulation first (PX4 or ArduPilot SITL) before any real flight.
- A logging path that keeps flight and footage metadata for review.

## Development

The code is Python 3.10 or later with pytest only. Run `python3 -m pytest`. Docker Compose and uv, which the owner's other repos use, are planned and not added yet. Tables in the docs are generated from the data under `bom/`: run `PYTHONPATH=src python3 -m follow_me.docs_sync` after changing it. Build the website with `PYTHONPATH=src python3 -m follow_me.website` and preview it with `python3 -m http.server -d _site 8000`. Add `--vendor` to include the pinned three.js/Pyodide runtime for scenario customization and 3D; all six default scenario traces work without it. Run JavaScript helper tests with `node --test "tests/js/*.test.mjs"`. The commands are in [docs/project-context.md](docs/project-context.md) and the sandbox is documented in [docs/scenarios.md](docs/scenarios.md).

## How this was built

This is an AI-assisted hobby project. All the code, tests, docs, part models and the website so far were written by AI coding agents (including Claude Code and Kilo, with several assistant models over the sessions) at the owner's direction. The owner supplied the direction, the decisions and the real-world facts: the budget, access to 3D printers, that the IEEE club can run group orders, and the preference not to ask for money. No review of the code by the owner is recorded.

The agents ran the web research. Search snippets and fetched pages are not verified, and the prices and licence notes drawn from them are provisional. Design research draws on public PX4, ArduPilot and MAVSDK documentation. The website uses three.js and a WebAssembly build of OpenSCAD. Sources are in [docs/references.md](docs/references.md).

## License

MIT, see [LICENSE](LICENSE). It covers this repo's contents. The website's build downloads three.js (MIT) and an unmodified WebAssembly build of OpenSCAD (GPL-2.0-or-later) from the npm registry. Neither is stored in this repo, and the site serves each with its own licence file.

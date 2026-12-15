# Build plan (low budget, one part at a time)

Budget: $100 total (see [budget.md](budget.md)). Build in gates. A later gate starts only when the earlier one passes.

## Gates

1. **Software core (no hardware).** Fusion, context, places, mode machine, companion GNSS for a phone and a tag, range-only consistency (`range_only.py`), safety supervisor, pure-stdlib MAVLink 2 bridge, replay tool, and a priced parts catalog with cost passes. Built and tested offline.
2. **Replay.** Feed recorded or synthetic sensor logs through the core. Measure how it behaves when sources fail or disagree. Synthetic/made-up logs only so far; real field recordings remain open.
3. **SITL.** Run the follow logic against a PX4 or ArduPilot simulated drone. No real hardware. Opt-in pinned synthetic ArduPilot SITL gates have passed across two pinned release lines (`Copter-4.6.3` default and `Copter-4.5.7`) and fifteen scenarios covering bridge lifecycle, circle/altitude/inclusion-polygon/exclusion-polygon/Report-Only fences, RC/GCS/two-tier battery failsafes, wind/turning follow with dropout mission-RTL, MAVLink 2 SHA-256-48 signing and disarmed key rotation with multi-sensor BLE/ToF/camera/weather/bystander follow, GNSS-loss EKF LAND and active supervisor GPS-loss LAND escalation with RC-kill override, signed RF link impairment/blackout with `BRAKE -> GUIDED` fence recovery, proximity virtual-wall avoidance with downward rangefinder AGL, ACK-/mode-confirmed bounded escalation retries under dropped commands/ACKs with wire-level sequence-gap separation and UTF-8 multi-chunk `STATUSTEXT` reassembly, and touchdown/auto-disarm ([sitl-bridge.md](sitl-bridge.md)); PX4 and other autopilot versions remain open.
4. **Bench.** Test sensors and the companion on a desk. Motors off, props removed. Not started.
5. **Tethered or caged.** Only after the bench passes and with a human safety pilot. Not planned for v0.
6. **Free flight.** Out of scope until gates 1 to 5 pass and the rules in [privacy-and-rules.md](privacy-and-rules.md) are checked.

## Hardware path (to be decided, not purchased)

- Start with the companions the owner chose: the phone app (already owned, $0) and one tag (about $32 to $51 of parts, see [parts-catalog.md](parts-catalog.md)).
- Then the bench kit from pass 3 / pass 5 in [cost-reduction.md](cost-reduction.md): a Pi Zero 2 W, a camera, the tag, and filament. Pass 3 fits $100 at low prices, and pass 5 (with an in-house made tag) fits $100 at both ends. It collects real logs for gate 2.
- Frame and drone parts only after gate 2 has data to justify them. Prototype frames can be printed in PETG first, following [3d-printing.md](3d-printing.md).
- A flying drone does not fit in $100 with any pass so far. See the findings in [cost-reduction.md](cost-reduction.md).

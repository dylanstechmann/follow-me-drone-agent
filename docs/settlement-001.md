# Synthetic `settlement-001` contribution (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All quantities, sortie
> cadences, battery-charging placeholders, and cross-zone service links in this
> document and under `examples/settlement-001/` are synthetic and illustrative
> (agent-run; no owner review is recorded). No flight code, autopilot adapter,
> SITL validation, bench power measurement, or hardware exists; nothing has
> flown, and no real-flight safety, regulatory approval, or hardware readiness
> is claimed. `BG-001..015` remain UNRESOLVED and `sustainability` remains
> `not_assessed`.

This page documents how `follow_me.settlement` summarizes synthetic GPX and
replay sorties into `examples/settlement-001/contribution.json` for zone
`drone-ops` (`site: "earth-subsurface"`) under the `settlement-contribution/1`
contract defined by the sibling `habitat-resource-sandbox` repository.

## Vendored scenario and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-001/scenario.json` | 6432 | `7f0afd3e4553a3ba2560fba8256aba6ba68c4c8fb0c75b495e51cb2317f73e00` |
| `examples/settlement-001/contribution.json` | 8404 | `f4084af57268009d4eb9cc74be972e99b291c9b9a6c780da657b5e4225f45f2b` |

`examples/settlement-001/scenario.json` is a byte-exact copy of the canonical
`settlement-001` scenario (`settlement-scenario/1`, 24 synthetic residents,
30-day horizon). `follow_me.settlement` fails closed if the scenario's bytes or
SHA-256 digest drift.

## CLI commands

```sh
# Inspect privacy-reduced sortie telemetry for the default pinned fixtures
PYTHONPATH=src python3 -B -m follow_me.settlement telemetry

# Summarize any GPX track or council replay log (coordinates/timestamps stripped via recording.read_gpx)
PYTHONPATH=src python3 -B -m follow_me.settlement telemetry --gpx examples/farm-screenhouse-yard-survey.gpx

# Emit canonical examples/settlement-001/contribution.json (exact generated_by command)
PYTHONPATH=src python3 -B -m follow_me.settlement emit --out examples/settlement-001/contribution.json

# Verify the committed contribution matches the deterministic emitter byte-for-byte
PYTHONPATH=src python3 -B -m follow_me.settlement check examples/settlement-001/contribution.json
```

Read-only cross-repo contract validation (from the workspace containing
`habitat-resource-sandbox`):

```sh
python3 -B /workspace/habitat-resource-sandbox/settlement.py validate-contribution examples/settlement-001/contribution.json
```

## Sortie-to-settlement telemetry helper

`src/follow_me/settlement.py` implements a sortie-to-settlement telemetry
summary helper (`summarize_gpx_sortie`, `summarize_pinned_fixture_sortie`,
`summarize_replay_sortie`, `summarize_settlement_sorties`) that:

1. Parses GPX tracks through `follow_me.recording.read_gpx()` so raw
   coordinates and absolute timestamps are discarded immediately, computing
   waypoints, skipped points, elapsed duration, cumulative 2D ENU track length,
   east/north/diagonal track span, max radius, mean ground speed, and max
   inter-fix gap.
2. Replays council JSON logs through `follow_me.replay.outage_report()` to
   extract tick count, elapsed duration, outage count, and missing estimate
   ticks.
3. Reads the `4S 1500 mAh` pack specification from `battery_4s1500` (and checks
   `charger_4s_balance`) in `bom/catalog.json` (`14.8 V` nominal at `3.7 V`/cell
   = `22.2 Wh` nominal; catalog also notes `15.2 V` HV packs). Because no bench
   thrust-stand or flight power measurements exist yet (`docs/motors-plan.md`),
   battery discharge reserve (`80%` -> `17.76 Wh` usable), reference flight
   endurance (`10.0 min/pack` -> `106.56 W` average draw), and balance-charger
   efficiency (`85%`) are explicit unmeasured placeholders (`measured_hardware_power: false`).

### Default pinned fixture telemetry (1 sortie/day each)

| Sortie fixture | Kind | Waypoints (skipped) | Duration (s) | Track length (m) | Track span (m) | Charge energy (Wh) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `bunker-corridor-survey` | GPX | 10 (0) | 9.0 | 901.915 | 500.501 | 0.313412 |
| `bunker-corridor-gap-survey` | GPX | 7 (3) | 9.0 | 901.503 | 500.501 | 0.313412 |
| `farm-screenhouse-yard-survey` | GPX | 9 (0) | 16.0 | 160.121 | 56.611 | 0.557176 |
| `replay-example` | Replay | 113 (0; 1 outage) | 56.0 | 0.0 | 0.0 | 1.950118 |
| **Total (4 sorties/day)** | — | **139 (3)** | **90.0 (1.5 min)** | **1963.539** | **max 500.501** | **3.134118 (0.003134 kWh)** |

This uses the exact three pinned fleet fixtures from `follow_me.fleet_survey`
(`34.0 s`) plus `examples/replay.example.json` (`56.0 s`) at one synthetic
cycle per day (`90.0 s = 1.5 min/day`), without inventing a fleet size.
Unlocated skips in `bunker-corridor-gap-survey` remain unconfirmed and are
tracked explicitly (`sorties_with_unlocated_skips: 1`).

## Resource ledger (`examples/settlement-001/contribution.json`)

| Resource | Direction | Value | Status | Source reference |
| --- | --- | ---: | --- | --- |
| `drone_flight_minutes_per_day` | `supply` | `1.5` | `derived` | Pinned GPX survey fixtures + `examples/replay.example.json` |
| `electricity_kwh_per_day` | `demand` | `0.003134` | `declared_assumption` | `bom/catalog.json` (`battery_4s1500`, `charger_4s_balance`) + pinned fixtures |
| `crew_hours_per_day` | `demand` | `0.425` | `declared_assumption` | `docs/safety.md`, `docs/sensors-and-companion.md`, `docs/survey-replay.md` (6 min/sortie preflight/charge/review + 1.5 min flight oversight) |
| `water_l_per_day` | `demand` | `null` | `not_assessed` | `docs/project-context.md` |
| `floor_area_m2` | `demand` | `null` | `not_assessed` | `docs/project-context.md` |
| `robot_hours_per_day` | `demand` | `null` | `not_assessed` | `examples/farm-screenhouse-yard-survey.gpx` |
| `oxygen_kg_per_day` | `demand` | `null` | `not_assessed` | `bom/catalog.json` |
| `consumables_kg_per_day` | `demand` | `null` | `not_assessed` | `bom/catalog.json`, `docs/project-context.md` (build filament masses exist, daily wear/crash rate not modeled) |
| `food_kcal_per_day` | `demand` | `null` | `not_assessed` | `docs/project-context.md` |

All six unmodeled resources stay `not_assessed` with `value: null` and are
never imputed.

## Cross-zone services and dependencies

| Service ID | Direction | Counterpart zone | Status |
| --- | --- | --- | --- |
| `aerial_inspection` | `provides` | `farm` | `derived` |
| `aerial_task_scheduling` | `needs` | `drone-ops` | `derived` |
| `fabrication_bay_time` | `needs` | `fabrication-yard` | `planned` |
| `equipment_maintenance` | `needs` | `fabrication-yard` | `planned` |
| `power_and_water_utilities` | `needs` | `life-support` | `declared_assumption` |

Declared sibling repository dependencies: `aerial-workload-study`,
`habitat-resource-sandbox`, `open-construction-equipment`,
`rural-florida-agriculture`, and `humanoid-robotics`. `follow_me.settlement`
runs purely on local files in this repository and does not import code from
sibling repositories at runtime.

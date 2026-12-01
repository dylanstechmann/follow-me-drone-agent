# Synthetic `settlement-002` multi-site contribution (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All quantities, 7-site
> multi-sortie scaling assumptions, printable-part filament and workshop-hour
> estimates, and cross-zone service links in this document and under
> `examples/settlement-002/` are synthetic and illustrative (agent-run; no
> owner review is recorded). All four OpenSCAD parts in `cad/parts.json` remain
> `status: "unprinted"`, no flight code, autopilot adapter, SITL validation,
> bench power measurement, or hardware exists; nothing has flown, and no
> real-flight safety, regulatory approval, or hardware readiness is claimed.
> `BG-001..015` remain UNRESOLVED, `deep-space-ship` remains deferred, and
> `sustainability` remains `not_assessed`.

This page documents how `follow_me.settlement_multisite` emits:

1. `examples/settlement-002/parts-fab-handoff.json` (`follow-me-drone-agent/parts-fab-handoff/1`):
   a deterministic printable-parts fabrication handoff manifest built from
   `cad/parts.json` and `bom/catalog.json` for `open-construction-equipment`'s
   `fabrication_bay_time` service.
2. `examples/settlement-002/contribution.json` (`settlement-contribution/2`):
   `follow-me-drone-agent`'s 7-site comparative contribution for zone
   `drone-ops` under the `settlement-scenario/2` contract defined by the
   sibling `habitat-resource-sandbox` repository.

## Vendored scenario and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-002/scenario.json` | 9129 | `6ea84242c01b3dfdb44ce62723e6de99651c0ccab531f7f120cfd0ea1b35e9ea` |
| `examples/settlement-002/parts-fab-handoff.json` | 8639 | `c7ee26d6622294a4257d77ef2bd9dd529324052c928c5b3d06b1b12e144536ad` |
| `examples/settlement-002/contribution.json` | 36330 | `701d939feafaa274924011662c7e326d4c5cbb4087e60ecf91479fa973f87f65` |

`examples/settlement-002/scenario.json` is a byte-exact copy of the canonical
`settlement-002` scenario (`settlement-scenario/2`, 24 synthetic residents,
30-day horizon, 7 modeled sites plus deferred `deep-space-ship`).
`follow_me.settlement_multisite` fails closed if the scenario's bytes or
SHA-256 digest drift. `examples/settlement-001/*` and `docs/survey-replay.md`
remain untouched.

## CLI commands

```sh
# Emit the printable-parts fabrication handoff manifest (cad/parts.json + bom/catalog.json)
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite parts-handoff --out examples/settlement-002/parts-fab-handoff.json

# Emit canonical examples/settlement-002/contribution.json (exact generated_by command)
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite emit --out examples/settlement-002/contribution.json

# Verify both committed settlement-002 artifacts match the deterministic emitter byte-for-byte
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite check
```

Read-only cross-repo contract validation (from the workspace containing
`habitat-resource-sandbox`):

```sh
python3 -B /workspace/habitat-resource-sandbox/settlement_multisite.py validate-contribution examples/settlement-002/contribution.json
```

## Printable-parts fabrication handoff (`parts-fab-handoff.json`)

`build_parts_fab_handoff()` loads all four OpenSCAD print cards through
`follow_me.parts.load_parts()` (preserving `status: "unprinted"` and
`measured: false` on every part) alongside the three unmodeled
`category == "printing"` airframe items in `bom/catalog.json`. Because no part
has been sliced, printed, or weighed yet, filament throughput (`15.0 g/h`),
per-job workshop setup/inspection (`0.25 h`), PETG density upper-bound for
uncataloged calibration prints (`1.27 g/cm³` from `follow_me.parts.DENSITY`),
and the catalog's `1.2x` `waste_high` factor are declared unmeasured
placeholders.

| Group / ID | Source | Status | Nominal mass (kg) | With `1.2x` waste (kg) | Est. bay hours (30 d) |
| --- | --- | --- | ---: | ---: | ---: |
| `fit_gauge` (`cad/fit_gauge.scad`) | `docs/3d-printing.md` solid vol (`5.1 cm³`) × PETG | `unprinted` | `0.006477` | `0.007772` | `0.6818` |
| `flex_test_bars` (`cad/flex_test_bars.scad`) | OpenSCAD defaults (`9.6 cm³`) × PETG | `unprinted` | `0.012192` | `0.01463` | `1.0628` |
| `thrust_stand` (`cad/thrust_stand.scad`) | `bom/catalog.json:thrust_stand_make` | `unprinted` | `0.08` | `0.096` | `5.583333` |
| `tag_enclosure` (`cad/tag_enclosure.scad`) | `bom/catalog.json:tag_enclosure_printed` | `unprinted` | `0.025` | `0.03` | `1.916667` |
| **4 OpenSCAD `cad/` parts subtotal** | `cad/parts.json` | **4 unprinted** | **`0.123669`** | **`0.148403`** | **`9.2446`** |
| `frame_printed_petg` | `bom/catalog.json` (no `.scad` yet) | `unprinted` | `0.15` | `0.18` | `10.25` |
| `guard_printed_set` | `bom/catalog.json` (no `.scad` yet) | `unprinted` | `0.03` | `0.036` | `2.25` |
| `cam_mount_printed` | `bom/catalog.json` (no `.scad` yet) | `unprinted` | `0.03` | `0.036` | `2.25` |
| **Combined 30-day request (7 jobs)** | `cad/` + `bom/catalog.json` | **0 printed** | **`0.333669`** | **`0.400403`** | **`23.9946`** |

Amortized over the 30-day `settlement-002` horizon:

- **Filament consumables (`consumables_kg_per_day`, `declared_assumption`):**
  `0.013347 kg/day` with the catalog `1.2x` waste allowance (`0.011122 kg/day` nominal).
- **Workshop capacity (`fabrication_bay_time`, requested from `open-construction-equipment`):**
  `23.9946 h` over 30 days (`0.79982 h/day`: `22.2446 h` printer occupancy plus
  `1.75 h` attended bed-prep/fit-check setup).

## 7-site applicability and resource scaling (`contribution.json`)

The multi-sortie fleet cadences on `earth-subsurface` (`12` sorties/day ×
`10 min/pack`) and `sky-island` (`6` sorties/day × `10 min/pack`) are
illustrative `settlement-002` comparative scenario assumptions grounded in
`battery_4s1500` (`4S 1500 mAh` = `17.76 Wh` usable/pack at 80% discharge,
`85%` `charger_4s_balance` efficiency) and anchored alongside the `1.5 min/day`
(`90 s`) pinned GPX/replay baseline; they are **not** a real owner fleet plan
([AGENTS.md](../AGENTS.md)).

| `site_id` | Applicability | `drone_flight_minutes_per_day` (supply) | `electricity_kwh_per_day` (demand) | `crew_hours_per_day` (demand) | `consumables_kg_per_day` (demand) | Envelope summary |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `earth-subsurface` | `applicable` | `120.0` (`declared_assumption`) | `0.250729` (`declared_assumption`) | `3.2` (`declared_assumption`) | `0.013347` (`declared_assumption`) | 12 × 10 min/pack sorties/day narrowing the 180 min/day `aerial-workload-study` gap; 1.5 min/day pinned GPX fixture baseline retained as reference. |
| `earth-underwater` | `not_applicable` | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | Subsea water column incompatible with non-waterproof open-air 4S multirotor (`scenario.py` stops non-waterproof vehicles at water). |
| `mars-subsurface` | `limited_envelope` | `1.5` (`derived`) | `0.003134` (`declared_assumption`) | `0.425` (`declared_assumption`) | `0.013347` (`declared_assumption`) | Indoor pressurized habitat corridors only (pinned GPX/replay baseline); exterior ~6 mbar thin CO₂ atmosphere explicitly out of scope for 4S multirotor. |
| `moon-subsurface` | `not_applicable` | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | External lunar hard vacuum provides zero aerodynamic lift; miniature 9 m² subsurface fixture unsuitable for 5-inch open-prop flight. |
| `orbital-station` | `limited_envelope` | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `null` (`not_assessed`) | Internal pressurized microgravity boundary: open-prop 4S multirotor prop-wash incompatible without a ducted Astrobee-style 6-DOF free-flyer redesign. |
| `satellite-platform` | `not_applicable` | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | `0.0` (`declared_assumption`) | Uncrewed/tended external vacuum and microgravity platform with no aerodynamic flight volume or onsite operator. |
| `sky-island` | `applicable` | `60.0` (`declared_assumption`) | `0.125365` (`declared_assumption`) | `1.6` (`declared_assumption`) | `0.013347` (`declared_assumption`) | Wind-constrained high-altitude aerodynamic sorties (6 × 10 min/pack = 50% duty-cycle derating vs `earth-subsurface`). |

Across all 7 sites, the five unmodeled resources (`water_l_per_day`,
`floor_area_m2`, `robot_hours_per_day`, `oxygen_kg_per_day`,
`food_kcal_per_day`) remain `status: "not_assessed"` with `value: null` and are
never imputed.

## Cross-zone services and dependencies

| Service ID | Direction | Counterpart zone | Status | Notes |
| --- | --- | --- | --- | --- |
| `aerial_inspection` | `provides` | `farm` | `derived` | Offline GPX/replay inspection sorties scaled across applicable atmospheric sites; software bookkeeping only. |
| `aerial_task_scheduling` | `needs` | `drone-ops` | `derived` | Multi-site dispatch scheduling and coverage-gap auditing from `aerial-workload-study`. |
| `fabrication_bay_time` | `needs` | `fabrication-yard` | `declared_assumption` | Cites `examples/settlement-002/parts-fab-handoff.json` (`23.9946 h` / 30 d, `0.400403 kg` filament w/ waste) from `open-construction-equipment`. |
| `equipment_maintenance` | `needs` | `fabrication-yard` | `planned` | Bench motor/ESC/airframe inspection and repair once hardware exists. |
| `power_and_water_utilities` | `needs` | `life-support` | `declared_assumption` | Daily electrical bus power for 4S LiPo charging across applicable/limited sites; water `not_assessed`. |

Declared sibling repository dependencies: `aerial-workload-study`,
`habitat-resource-sandbox`, `open-construction-equipment`,
`rural-florida-agriculture`, and `humanoid-robotics`.
`follow_me.settlement_multisite` runs purely on local files in this repository
and does not import sibling repository code at runtime.

# Synthetic `settlement-004` operations contribution and spares/solar coupling (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All drone performer
> capacities, spare-printing weekly bay hours, midday solar charging couplings,
> weekly maintenance/pre-flight/spot-inspection task hours, and cross-repo
> contract references in this document and under `examples/settlement-004/` are
> synthetic and illustrative simulation/`R0` concepts only (agent-run; no owner
> review is recorded). No flight code, autopilot adapter, PX4/ArduPilot SITL
> validation, bench thrust-stand power measurement, or flying hardware exists;
> **nothing has flown**, all four OpenSCAD parts in `cad/parts.json` remain
> `status: "unprinted"` (`R2` PrusaSlicer estimates only under an assumed
> generic printer profile; `r3_printed=false`, `r4_tested=false`,
> `r5_released=false`), and no autonomous outdoor flight, real-flight safety,
> regulatory approval, fabrication, or hardware readiness is claimed.
> `BG-001..015` remain UNRESOLVED, `sustainability` remains `not_assessed`,
> `physical_flight_ready` remains `false`, `habitability_assessed` remains
> `false`, and `deep-space-ship` is excluded from multirotor scope (vacuum
> exterior and closed pressurized microgravity cabin).

This page documents how `follow_me.settlement_004` emits and checks:

- `examples/settlement-004/spares-fab-coupling.json`
  (`follow-me-drone-spares-fab-coupling/1`), linking `cad/parts.json` (plus
  unmodeled `bom/catalog.json` airframe/mount printed items) to
  `open-construction-equipment`'s `fabrication_bay` slot category
  `drone_airframe_and_mount_spares` (`WO-DRN-001`, `BAY-FAB-01`) across the
  three active atmospheric sites, and coupling to
  `rural-florida-agriculture`'s midday drone-pad solar charging block
  (`11:30–12:30`, `1 kW`, `6 kWh/wk`).
- `examples/settlement-004/operations-contribution.json`
  (`operations-contribution/2`) for zone `drone-ops` under the 9-site, 20-repo
  `settlement-operations-scenario/2` contract defined by the sibling
  `habitat-resource-sandbox` repository.

## Vendored contract files and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-004/scenario.json` | 12094 | `a6294aebab8d506ac3039c3cfb3256060952581cf8ce54d9908264246b12846b` |
| `src/follow_me/settlement_004_contract.py` | 47100 | `79caca0e4e5c874382bf08ba822a8ce6b73cd934e2cd99ef1244705afa416a47` |
| `examples/settlement-004/spares-fab-coupling.json` | 25341 | `e97301c5714ea6894cabeb38ca97b281e6718517d7aa561b98d18cdcc81894a8` |
| `examples/settlement-004/operations-contribution.json` | 9672 | `18ecdceb6123abafb6983dd011bffd5d9489493cf415aa69a64494c7804e9990` |

- `examples/settlement-004/scenario.json` is a byte-exact copy of the canonical
  `settlement-004` scenario (`settlement-operations-scenario/2`, weekly
  horizon, 9 sites including `comparative_transit_ledger` `deep-space-ship`
  with `physical_flight_ready=false` and `habitability_assessed=false`, 20
  contributing repositories, and `evidence_depth_grades`).
- `src/follow_me/settlement_004_contract.py` is a byte-exact vendored copy of
  the pure-stdlib contract validator and helper module from
  `habitat-resource-sandbox`.
- `follow_me.settlement_004` fails closed if the vendored scenario or contract
  bytes drift. `examples/settlement-001/*`, `examples/settlement-002/*`,
  `examples/settlement-003/*`, `src/follow_me/settlement_operations.py`, and
  `fabrication/*` remain untouched.

## CLI commands

```sh
# Emit canonical examples/settlement-004/spares-fab-coupling.json
PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-spares-coupling --out examples/settlement-004/spares-fab-coupling.json

# Emit canonical examples/settlement-004/operations-contribution.json (exact generated_by command)
PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-settlement-004 --out examples/settlement-004/operations-contribution.json

# Verify vendored pins, deterministic spares coupling, deterministic contribution, and source_refs
PYTHONPATH=src python3 -B -m follow_me.settlement_004 check
```

Read-only cross-repo contract validation (from the workspace containing
`habitat-resource-sandbox`):

```sh
python3 -B /workspace/habitat-resource-sandbox/settlement_004_contract.py validate-contribution examples/settlement-004/operations-contribution.json --scenario examples/settlement-004/scenario.json --repo-root .
```

## Spares fabrication coupling (`follow-me-drone-spares-fab-coupling/1`)

All printable parts remain **`unprinted`** (`R2` PrusaSlicer estimates only for
the four `cad/parts.json` models from `fabrication/readiness.json` under the
assumed `generic-fdm-220-0.4mm` profile, and `R0` `15 g/h` placeholders for the
three unmodeled `bom/catalog.json` airframe/mount items). Each print job adds a
synthetic `0.25 h` bed setup and inspection allowance and targets
`open-construction-equipment`'s `fabrication_bay` slot category
`drone_airframe_and_mount_spares` (`WO-DRN-001`, `BAY-FAB-01`, `0.5 h/day = 3.5 h/week`).

| Source | Part ID | Status / Readiness | Timing basis | Total bay h / job | Replenishment cycle (wk) | Weekly bay h (baseline) |
| --- | --- | --- | --- | ---: | ---: | ---: |
| `cad/fit_gauge.scad` | `fit_gauge` | `unprinted` / `R2` | `2292 s` slicer + `0.25 h` | `0.886667` | 12 | `0.073889` |
| `cad/flex_test_bars.scad` | `flex_test_bars` | `unprinted` / `R2` | `2402 s` slicer + `0.25 h` | `0.917222` | 12 | `0.076435` |
| `cad/thrust_stand.scad` | `thrust_stand` | `unprinted` / `R2` | `10564 s` slicer + `0.25 h` | `3.184444` | 12 | `0.26537` |
| `cad/tag_enclosure.scad` | `tag_enclosure` | `unprinted` / `R2` | `4793 s` slicer + `0.25 h` | `1.581389` | 8 | `0.197674` |
| `bom/catalog.json` | `frame_printed_petg` | `unprinted` / `R0` | `150 g / 15 g/h` + `0.25 h` | `10.25` | 8 | `1.28125` |
| `bom/catalog.json` | `guard_printed_set` | `unprinted` / `R0` | `30 g / 15 g/h` + `0.25 h` | `2.25` | 4 | `0.5625` |
| `bom/catalog.json` | `cam_mount_printed` | `unprinted` / `R0` | `30 g / 15 g/h` + `0.25 h` | `2.25` | 4 | `0.5625` |
| **Subtotal (`cad/parts.json`)** | *(4 parts)* | all `unprinted` | R2 slicer | `6.569722` | — | **`0.613368`** |
| **Subtotal (`bom/catalog.json`)** | *(3 parts)* | all `unprinted` | `15 g/h` placeholder | `14.75` | — | **`2.40625`** |
| **Combined baseline per site** | *(7 parts)* | all `unprinted` | R2 + placeholder | `21.319722` | — | **`3.019618`** |

### Weekly spare-print hours across the 3 active atmospheric sites

| `site_id` | Flight h/wk | Duty scale | OCE `fabrication_bay` ref | Envelope h/wk | Duty-scaled h/wk | OCE `WO-DRN-001` (`3.5 h/wk`) margin (envelope / duty-scaled) |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| `earth-subsurface` | `14` | `1` | `fabrication-bay-earth-terrestrial` (`35 h/wk`) | `3.019618` | `3.019618` | `0.480382` / `0.480382` |
| `earth-surface-rural-florida` | `12` | `0.857143` | `fabrication-bay-earth-terrestrial` (`35 h/wk`) | `3.019618` | `2.588244` | `0.480382` / `0.911756` |
| `sky-island` | `7` | `0.5` | `fabrication-bay-compact-indoor` (`29.75 h/wk`) | `3.019618` | `1.509809` | `0.480382` / `1.990191` |
| **3-site sum** | `33` | — | — | **`9.058854`** | **`7.117671`** | Fits inside `WO-DRN-001` on all 3 sites |

### Rural Florida midday drone-pad solar charging coupling

On `earth-surface-rural-florida`, `spares-fab-coupling.json` couples the
synthetic `12 h/week` (`72` packs/week across 6 operating days Mon–Sat, `12`
packs/operating-day) `4S 1500 mAh` LiPo demand (`bom/catalog.json:battery_4s1500`
at `17.76 Wh` usable / `85%` `charger_4s_balance` efficiency = `20.894118 Wh/pack`
wall-side) to `rural-florida-agriculture`'s scheduled midday drone-pad solar
charging block (`yard-charger-3-drone-dock` on `dry-yard-drone-pad`,
`11:30–12:30`, `1 kW`, `1 kWh/operating-day`, `6 kWh/wk`, inside the
`09:00–14:00` curtailed solar window and outside the `15:00–19:00` storm outage
window):

- Modeled weekly LiPo recharge demand: **`1.504376 kWh/wk`** (`0.250729 kWh/operating-day`, average power `0.250729 kW` inside the `1 kW` ceiling).
- Midday solar block utilization: **`25.0729%`** (`0.250729`), leaving **`4.495624 kWh/wk`** of headroom within the `6 kWh/wk` block.
- All LiPo charging remains an unmeasured `R0` planning assumption subject to
  `docs/safety.md` (attended charging inside fire-retardant `lipo_bag`
  containers; no physical dock or flying drone exists).

## Drone capabilities by site (`readiness: "R0"`)

Same four `drone` capability entries as `settlement-003` (`performer_class: "drone"`,
`skills: ["aerial_spot_inspection", "aerial_survey", "crop_scouting"]`,
`max_safety_class: "S1_supervised_low_risk"`, `readiness: "R0"`):

| `site_id` | Capability ID | `hours_per_week` | `status` | `source_ref` | Basis / physical boundary |
| --- | --- | ---: | --- | --- | --- |
| `earth-subsurface` | `follow-me-drone-agent:drone-earth-subsurface` | `14` | `derived` | `examples/settlement-002/contribution.json` | Surface perimeter / solar-array envelope: `7 × 120 min/day / 60 = 14 h/week` derived from `settlement-002`. |
| `earth-surface-rural-florida` | `follow-me-drone-agent:drone-earth-surface-rural-florida` | `12` | `declared_assumption` | `examples/farm-screenhouse-yard-survey.gpx` | Terrestrial open-air humid-subtropical farm field site: synthetic `12 h/week` illustrative `R0` assumption coupled to midday `11:30–12:30` (`1 kW`, `6 kWh/wk`) solar charging. |
| `sky-island` | `follow-me-drone-agent:drone-sky-island` | `7` | `derived` | `examples/settlement-002/contribution.json` | Wind-constrained high-altitude atmospheric envelope: `7 × 60 min/day / 60 = 7 h/week` derived from `settlement-002`. |
| `mars-subsurface` | `follow-me-drone-agent:drone-mars-subsurface` | `0` | `declared_assumption` | `examples/settlement-002/contribution.json` | Explicit `R0` exploratory entry (`0 h/week`): exterior ~6 mbar thin CO₂ atmosphere is out of scope for a 5-inch 4S multirotor without a dedicated thin-atmosphere rotorcraft redesign. |
| `deep-space-ship` | *(none)* | — | — | — | Upgraded to `comparative_transit_ledger` in `settlement-004` (`physical_flight_ready=false`, `habitability_assessed=false`), but explicitly **excluded** from multirotor capabilities and spare printing: vacuum exterior provides zero aerodynamic lift and the closed pressurized microgravity cabin (`0.0 g`) is out of open-air 4S multirotor scope. |
| `moon-subsurface` | *(none)* | — | — | — | External lunar vacuum provides zero aerodynamic lift; no drone capability emitted. |
| `satellite-platform` | *(none)* | — | — | — | Uncrewed/tended external vacuum and microgravity platform; no drone capability emitted. |
| `earth-underwater` | *(none)* | — | — | — | Subsea water column incompatible with non-waterproof open-air 4S multirotor; no drone capability emitted. |
| `orbital-station` | *(none)* | — | — | — | Pressurized microgravity cabin incompatible with exposed-prop 4S multirotor without a ducted Astrobee-style redesign; no drone capability emitted. |

## Weekly `drone-ops` tasks on active atmospheric sites

All four tasks apply to the three active atmospheric sites (`earth-subsurface`,
`earth-surface-rural-florida`, and `sky-island`) with `longevity_hallmarks: []`:

| Task ID | Title | Required skills | Safety class | `hours_per_week` | `status` | `source_ref` |
| --- | --- | --- | --- | ---: | --- | --- |
| `follow-me-drone-agent:airframe-and-mount-spare-printing` | Supervised FDM 3D printing of unprinted drone airframe, mount, and bench-qualification spares (OCE `WO-DRN-001` `drone_airframe_and_mount_spares`) | `additive_fabrication` | `S1_supervised_low_risk` | `3.019618` | `derived` | `examples/settlement-004/spares-fab-coupling.json` |
| `follow-me-drone-agent:battery-and-propeller-maintenance` | 4S LiPo battery balance-charging, storage inspection, and 5-inch propeller maintenance | `machine_maintenance` | `S2_human_in_loop` | `3` | `declared_assumption` | `bom/catalog.json` |
| `follow-me-drone-agent:preflight-airframe-sensor-checks` | Pre-flight airframe, companion GNSS/camera sensor, and kill-switch checks | `instrument_operation` | `S1_supervised_low_risk` | `3.5` | `declared_assumption` | `docs/safety.md` |
| `follow-me-drone-agent:surface-perimeter-spot-inspection` | Supervised surface perimeter, solar-array, and yard aerial spot-inspection | `aerial_spot_inspection` | `S1_supervised_low_risk` | `3` | `declared_assumption` | `examples/farm-screenhouse-yard-survey.gpx` |

## Longevity scope and dependencies

- **`longevity_links: []`**: `follow-me-drone-agent` models synthetic
  follow-control, offline survey-replay bookkeeping, BOM/cost analysis, and
  unprinted OpenSCAD/airframe spare-printing and charging planning rather than
  biological aging hallmarks directly (see the `longevity_note` field in
  `examples/settlement-004/operations-contribution.json`). Longevity evidence
  links with `evidence_depth` grades are authored in the `bio-lab`,
  `gene-editing-evidence`, `medical-research`, `neonatal-support-research`, and
  `training-center` repositories.
- **Declared sibling repository dependencies**: `aerial-workload-study`,
  `habitat-resource-sandbox`, `humanoid-robotics`,
  `open-construction-equipment`, `rural-florida-agriculture`, and
  `uniStemCourseSimulators`. `follow_me.settlement_004` runs strictly on local
  files in this repository and does not import sibling repository code or read
  sibling repository paths at runtime.

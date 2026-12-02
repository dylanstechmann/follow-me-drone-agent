# Synthetic `settlement-005` operations contribution, spares/solar coupling v2, and blank R3 worksheets (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All drone performer
> capacities, spare-printing weekly bay hours, one-time 4-part CAD
> commissioning kit timings, midday solar charging couplings, blank R3 benchtop
> measurement intake templates, weekly maintenance/pre-flight/spot-inspection
> task hours, and cross-repo contract references in this document and under
> `examples/settlement-005/` are synthetic and illustrative simulation/`R0`
> concepts only (agent-run; no owner review is recorded). No flight code,
> autopilot adapter, PX4/ArduPilot SITL validation, bench thrust-stand power
> measurement, or flying hardware exists; **nothing has flown**, all four
> OpenSCAD parts in `cad/parts.json` remain `status: "unprinted"` (`R2`
> PrusaSlicer estimates only under an assumed generic printer profile;
> `r3_printed=false`, `r4_tested=false`, `r5_released=false`,
> `owner_measurement_pending=true`), and no autonomous outdoor flight,
> real-flight safety, regulatory approval, fabrication, or hardware readiness
> is claimed. `BG-001..015` remain UNRESOLVED, `sustainability` remains
> `not_assessed`, `physical_flight_ready` remains `false`,
> `habitability_assessed` remains `false`, and `deep-space-ship` is explicitly
> excluded from atmospheric flight and multirotor scope (vacuum exterior and
> closed pressurized microgravity cabin).

This page documents how `follow_me.settlement_005` emits and verifies:

- `examples/settlement-005/spares-fab-coupling-v2.json`
  (`follow-me-drone-spares-fab-coupling/2`), explicitly reconciling
  `open-construction-equipment`'s `WO-DRN-001` (`3.5 h/wk`, `BAY-FAB-01`,
  `drone_airframe_and_mount_spares`) **recurring steady-state schedule**
  separately from the **setup-inclusive one-time 4-part CAD commissioning kit**,
  alongside `rural-florida-agriculture`'s midday drone-pad solar charging block
  (`11:30–12:30`, `1 kW`, `6 kWh/wk`).
- `examples/settlement-005/r3-calibration-worksheets.json`
  (`follow-me-drone-r3-calibration-worksheets/1`), providing owner-ready,
  non-authorizing blank R3 benchtop measurement intake templates matching
  `fabrication/measurement-template.json`
  (`follow-me-drone-agent/print-measurement/1`) for the four OpenSCAD
  calibration/fixture parts (`flex_test_bars`, `fit_gauge`, `thrust_stand`,
  `tag_enclosure`) while surfacing the two catalog mass discrepancies and
  `tag_enclosure` `lid_lip_thickness` advisory from `fabrication/readiness.json`.
- `examples/settlement-005/operations-contribution.json`
  (`operations-contribution/3`) for zone `drone-ops` under the 9-site, 14-repo
  active portfolio `settlement-operations-scenario/3` contract defined by the
  sibling `habitat-resource-sandbox` repository (with zero retired dependencies).

## Vendored contract files and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-005/scenario.json` | 15581 | `0be359efe13d7fd471f9e825d8a384507638dda0080895e984ff94ad61611217` |
| `src/follow_me/settlement_005_contract.py` | 66976 | `e7835fac2ac0c7d4af753f0c92c229546ca0ee2c5e6a015a1b4ac8db3dfd5607` |
| `examples/settlement-005/spares-fab-coupling-v2.json` | 39723 | `86b1d10caa1b3d91f9a72b886e94db34b03c4b8bec3fc3ad296bf32bd3f6a18e` |
| `examples/settlement-005/r3-calibration-worksheets.json` | 32918 | `073cde6b74d3de555b985ed1c683baeef46121fe8b9b36093604a409359497b4` |
| `examples/settlement-005/operations-contribution.json` | 10437 | `7028b13fdc5eb8720e99c700207837d011a25d05d3a5d9561f17c8d9d05c2555` |

- `examples/settlement-005/scenario.json` is a byte-exact copy of the canonical
  `settlement-005` scenario (`settlement-operations-scenario/3`, weekly
  horizon, 9 sites retaining `comparative_transit_ledger` `deep-space-ship` via
  frozen 5/5 synthetic ledgers with `physical_flight_ready=false` and
  `habitability_assessed=false`, 14 active contributing repositories across 10
  zones, 6 retired `settlement-004` repositories recorded read-only in
  `retired_repos`, `evidence_depth_grades`, and `owner_review_statuses`).
- `src/follow_me/settlement_005_contract.py` is a byte-exact vendored copy of
  the pure-stdlib contract validator and helper module from
  `habitat-resource-sandbox`.
- `follow_me.settlement_005` fails closed if the vendored scenario or contract
  bytes drift. `examples/settlement-001..004/*`, `src/follow_me/settlement_004.py`,
  `src/follow_me/settlement_004_contract.py`, and `fabrication/*` remain untouched.

## CLI commands

```sh
# Emit canonical examples/settlement-005/spares-fab-coupling-v2.json
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-spares-coupling-v2 --out examples/settlement-005/spares-fab-coupling-v2.json

# Emit canonical examples/settlement-005/r3-calibration-worksheets.json
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-r3-worksheets --out examples/settlement-005/r3-calibration-worksheets.json

# Emit canonical examples/settlement-005/operations-contribution.json (exact generated_by command)
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-settlement-005 --out examples/settlement-005/operations-contribution.json

# Verify vendored pins, deterministic coupling v2, blank R3 worksheets, contribution, and source_refs
PYTHONPATH=src python3 -B -m follow_me.settlement_005 check

# Validate operations-contribution.json directly with the vendored contract module
PYTHONPATH=src python3 -B -m follow_me.settlement_005_contract validate-contribution examples/settlement-005/operations-contribution.json --scenario examples/settlement-005/scenario.json --repo-root .
```

## Spares fabrication coupling v2 (`follow-me-drone-spares-fab-coupling/2`)

`spares-fab-coupling-v2.json` explicitly separates two mutually exclusive
`open-construction-equipment` `WO-DRN-001` (`BAY-FAB-01`, `3.5 h/wk`) streams
inside `wo_drn_001_reconciliation` so OCE Phase 4 can consume both with zero
discrepancy and zero double-counting:

1. **Stream A — Recurring steady-state spares replenishment (`recurring_steady_state_schedule`):**
   - Links the 4 unprinted OpenSCAD `cad/parts.json` parts (`0.519618 h/wk` print +
     `0.09375 h/wk` setup = **`0.613368 h/wk`**) plus the 3 unprinted
     `bom/catalog.json` airframe/mount spares (`2.25 h/wk` print + `0.15625 h/wk`
     setup = **`2.40625 h/wk`**) for a combined conservative per-site envelope of
     **`3.019618 h/wk`** (`2.769618 h/wk` print + `0.25 h/wk` setup), leaving
     **`0.480382 h/wk`** of headroom inside OCE's `3.5 h/wk` `WO-DRN-001` slot
     (`86.2748%` utilization).
   - Duty-scaled per atmospheric site (referenced to `earth-subsurface` `14 h/wk`):
     - `earth-subsurface` (`14 h/wk`, scale `1`): **`3.019618 h/wk`** (`0.480382 h/wk` headroom)
     - `earth-surface-rural-florida` (`12 h/wk`, scale `0.857143`): **`2.588244 h/wk`** (`0.911756 h/wk` headroom)
     - `sky-island` (`7 h/wk`, scale `0.5`): **`1.509809 h/wk`** (`1.990191 h/wk` headroom)
     - 3-site comparative conservation sums (non-concurrent): **`9.058854 h/wk`** envelope / **`7.117671 h/wk`** duty-scaled.
   - `examples/settlement-005/operations-contribution.json` binds the conservative
     per-site recurring envelope (`3.019618 h/wk`) to task
     `follow-me-drone-agent:airframe-and-mount-spare-printing`.

2. **Stream B — One-time 4-part CAD commissioning kit (`one_time_cad_commissioning_kit`, OCE `DRONE-PRINTABLE-SPARES-KIT`):**
   - Reconciles the exact `1 h/kit` difference between OCE's `settlement-004`
     raw R2 slicer print sum (`20051 s` = **`5.569722 h/kit`**, `16.709167 h`
     across 3 comparative sites) and the setup-inclusive bay time (**`6.569722 h/kit`**
     = `5.569722 h` print + `4 × 0.25 h = 1 h` bed prep/removal/inspection,
     `19.709167 h` across 3 comparative sites, `61.64 g` R2 slicer mass).
   - Dedicated `WO-DRN-001` (`3.5 h/wk`) amortization span: `1.591349 wk` print-only /
     `1.877063 wk` setup-inclusive. One-time commissioning hours are never summed
     into steady-state weekly `hours_per_week`.
   - Non-atmospheric sites (`deep-space-ship`, `earth-underwater`, `mars-subsurface`,
     `moon-subsurface`, `orbital-station`, `satellite-platform`) carry `0 h` drone
     commissioning kit and `0 h/wk` drone spare-printing demand.

| Sequence | Part ID | `r2_slicer_seconds` | Print h | Setup h | Setup-inclusive bay h | `r2_slicer_grams` | Material (assumed) | Replenishment cycle (wk) | Recurring weekly bay h |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| 1 | `flex_test_bars` | `2402` | `0.667222` | `0.25` | `0.917222` | `7.47` | `PLA` | 12 | `0.076435` |
| 2 | `fit_gauge` | `2292` | `0.636667` | `0.25` | `0.886667` | `4.68` | `PLA` | 12 | `0.073889` |
| 3 | `thrust_stand` | `10564` | `2.934444` | `0.25` | `3.184444` | `36.16` | `PETG` | 12 | `0.26537` |
| 4 | `tag_enclosure` | `4793` | `1.331389` | `0.25` | `1.581389` | `13.33` | `PLA` | 8 | `0.197674` |
| **Total** | **4 CAD parts** (`r3_printed=false`) | **`20051`** | **`5.569722`** | **`1`** | **`6.569722`** | **`61.64`** | — | — | **`0.613368`** |

### Rural Florida midday drone-pad solar charging coupling

On `earth-surface-rural-florida`, `spares-fab-coupling-v2.json` couples the
synthetic `12 h/week` (`72` packs/week across 6 operating days Mon–Sat, Sunday
rest; `12` packs/operating-day) `4S 1500 mAh` LiPo load
(`bom/catalog.json:battery_4s1500` at `17.76 Wh` usable / `85%`
`charger_4s_balance` efficiency = `20.894118 Wh/pack` wall-side) to
`rural-florida-agriculture`'s midday drone-pad solar charging block
(`yard-charger-3-drone-dock` on `dry-yard-drone-pad`, `11:30–12:30`, `1 kW`,
`1 kWh/operating-day`, `6 kWh/wk` reserved):

- Modeled weekly LiPo recharge load: **`1.504376 kWh/wk`** = **`0.250729 kWh/operating-day`** (average power `0.250729 kW` inside the `1 kW` ceiling).
- Midday solar block utilization: **`25.0729%`** (`0.250729`), leaving **`4.495624 kWh/wk`** headroom within the `6 kWh/wk` block.
- All LiPo charging remains an unmeasured `R0` planning assumption subject to
  `docs/safety.md` (attended charging inside fire-retardant `lipo_bag`
  containers; no physical charging dock or flying drone exists).

## Blank R3 calibration worksheets (`follow-me-drone-r3-calibration-worksheets/1`)

`examples/settlement-005/r3-calibration-worksheets.json` packages four
owner-ready, non-authorizing blank measurement intake worksheets matching
`fabrication/measurement-template.json` (`follow-me-drone-agent/print-measurement/1`)
in recommended print/gate sequence (`flex_test_bars`, `fit_gauge`,
`thrust_stand`, `tag_enclosure`):

- **Strictly non-authorizing:** `r3_printed: false`, `r4_tested: false`,
  `r5_released: false`, `r5_manual_only: true`, `owner_measurement_pending: true`,
  `physical_print_authorized: false`, `is_flight_part: false`, with
  `printed.measured_grams: null`, `printed.measured_minutes: null`,
  `printed.printer: ""`, `printed.date: "YYYY-MM-DD"`, and `test.completed: false`.
  Blank templates are rejected by `follow_me.fabrication.validate_measurement()`
  until filled by the owner after real benchtop printing and weighing/timing;
  roles only (`recorded_by_role: "owner"`), zero PII, and `R5` can never be set
  by any tool or measurement file.
- **Explicitly surfaced catalog mass discrepancies (from `fabrication/readiness.json`):**
  1. `thrust_stand` (`bom/catalog.json:thrust_stand_make`): R2 PrusaSlicer
     estimate **`36.16 g PETG`** vs **`80.0 g PLA`** catalog placeholder
     (`-43.84 g`, `-54.8%`; exceeds 100% solid STL mass `~55.04 g PLA`; material
     mismatch PETG on print card vs PLA in catalog).
  2. `tag_enclosure` (`bom/catalog.json:tag_enclosure_printed`): R2 PrusaSlicer
     estimate **`13.33 g PLA`** vs **`25.0 g PLA`** catalog placeholder
     (`-11.67 g`, `-46.7%`; exceeds 100% solid STL mass `~14.41 g PLA`).
- **Explicitly surfaced DFM advisories (from `fabrication/readiness.json`):**
  - Thin-wall advisory on `tag_enclosure`: `lid_lip_thickness` is **`1.2 mm < 1.35 mm`**
    (`3 walls × 0.45 mm` extrusion width; status `advisory_below_card_perimeters`,
    above `min_wall_mm = 0.8 mm` so prints with fewer perimeters).
  - Overhang advisories on `thrust_stand` (`60.07 mm²`, 160 triangles, max `90.0°`)
    and `tag_enclosure` (`17.1 mm²`, 2 triangles, max `90.0°`).

## Operations contribution (`operations-contribution/3`)

- **Drone capabilities (`readiness: "R0"`, `S1_supervised_low_risk`, `skills: ["aerial_spot_inspection", "aerial_survey", "crop_scouting"]`):**
  - `earth-subsurface`: `14 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `earth-surface-rural-florida`: `12 h/wk` (`declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
  - `sky-island`: `7 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `mars-subsurface`: `0 h/wk` (`declared_assumption`, explicit `R0` exploratory thin-CO₂ boundary)
  - `deep-space-ship`, `earth-underwater`, `moon-subsurface`, `orbital-station`, and `satellite-platform` are **excluded** (no drone capabilities and zero drone tasks).
- **Weekly `drone-ops` tasks (all 3 active atmospheric sites, `longevity_hallmarks: []`):**
  - `follow-me-drone-agent:airframe-and-mount-spare-printing`: `3.019618 h/wk` (`additive_fabrication`, `S1_supervised_low_risk`, `derived`, `examples/settlement-005/spares-fab-coupling-v2.json`)
  - `follow-me-drone-agent:battery-and-propeller-maintenance`: `3 h/wk` (`machine_maintenance`, `S2_human_in_loop`, `declared_assumption`, `bom/catalog.json`)
  - `follow-me-drone-agent:preflight-airframe-sensor-checks`: `3.5 h/wk` (`instrument_operation`, `S1_supervised_low_risk`, `declared_assumption`, `docs/safety.md`)
  - `follow-me-drone-agent:surface-perimeter-spot-inspection`: `3 h/wk` (`aerial_spot_inspection`, `S1_supervised_low_risk`, `declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
- **`longevity_links: []`:** explanatory `longevity_note` delegates biological aging hallmarks, `evidence_depth` grades, and `owner_review_status` annotations to the active bio-lab, gene-editing-evidence, medical-research, neonatal-support-research, and training-center repositories.
- **Live dependencies (6 active repos, 0 retired repos):** `aerial-workload-study`, `habitat-resource-sandbox`, `humanoid-robotics`, `open-construction-equipment`, `rural-florida-agriculture`, and `uniStemCourseSimulators`. `follow_me.settlement_005` runs strictly on local files in this repository and never imports sibling repository code or reads sibling repository paths at runtime.

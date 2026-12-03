# Synthetic `settlement-007` R3 SPC batch dry-run harness, `tag_enclosure` lip trade table, and operations contribution (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All drone performer
> capacities, seeded multi-print R3 SPC batch dry-run metrics (`Cp`, `Cpk`,
> `X-bar`, `R`, `s`, Shewhart control limits, out-of-spec defect rates),
> adversarial fail-closed verification results, quantitative `tag_enclosure`
> lip-thickness × extrusion-width trade calculations, OCE `WO-DRN-001`
> recurring spare-printing budgets, and weekly task hours in this document and
> under `examples/settlement-007/` are synthetic and illustrative
> simulation/`R0` concepts only (agent-run; no owner review is recorded). No
> flight code, autopilot adapter, PX4/ArduPilot SITL validation, bench
> thrust-stand power measurement, or flying hardware exists; **nothing has
> flown**, all four OpenSCAD parts in `cad/parts.json` remain
> `status: "unprinted"` (`R2` PrusaSlicer estimates only under an assumed
> generic printer profile; `r3_printed=false`, `r4_tested=false`,
> `r5_released=false`, `owner_measurement_pending=true`, `auto_applied=false`,
> `cad_file_modified=false`), and no autonomous outdoor flight, real-flight
> safety, regulatory approval, fabrication, or hardware readiness is claimed.
> `BG-001..015` remain UNRESOLVED, `sustainability` remains `not_assessed`,
> `physical_flight_ready` remains `false`, `habitability_assessed` remains
> `false`, and `deep-space-ship` is explicitly excluded from atmospheric flight
> and multirotor scope (vacuum exterior and closed pressurized microgravity
> cabin).

This page documents how `follow_me.r3_spc_batch_harness` and
`follow_me.settlement_007` emit and verify:

- `examples/settlement-007/r3-spc-batch-and-lip-trade.json`
  (`follow-me-drone-r3-spc-batch-and-lip-trade/1`), containing:
  1. Seeded deterministic multi-print R3 statistical tolerance / SPC dry-run
     batches (`N in {5, 10, 30}` across all 4 OpenSCAD parts:
     `flex_test_bars`, `fit_gauge`, `thrust_stand`, `tag_enclosure`, and 4
     regimes: `nominal_centered`, `calibration_drift`, `extrusion_jitter`,
     `adversarial` = `48` batches / `720` samples) evaluated directly through
     `follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement()`.
  2. Quantitative 15-row `tag_enclosure` lid alignment lip trade table
     (`lid_lip_thickness in {1.20, 1.25, 1.30, 1.35, 1.40} mm` ×
     `extrusion_width in {0.40, 0.42, 0.45} mm`) against `board_l=45,
     board_w=30 mm` and the `14.40632 g` PLA solid-STL ceiling
     (`auto_applied=false`, `cad_file_modified=false`).
- `examples/settlement-007/operations-contribution.json`
  (`operations-contribution/5`) for zone `drone-ops` under the 9-site, 14-repo
  active portfolio `settlement-operations-scenario/5` contract defined by the
  sibling `habitat-resource-sandbox` repository (primary tie-break policy
  `prefer_non_humanoid_stationary_first`, 6 retired `settlement-004` repos
  pinned read-only in `retired_repos`, zero retired dependencies).

## Vendored contract files and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-007/scenario.json` | 16908 | `c116fd948ed6bd31aa4b4f4145330ab20ae06b77cb656273a021050c145ab475` |
| `src/follow_me/settlement_007_contract.py` | 107744 | `90c3245a41067833281c309ffb885be0e30c7be7a5256885f92b5f444c2f511e` |
| `examples/settlement-007/r3-spc-batch-and-lip-trade.json` | 437141 | `7e3c591198a2129f7ab61553abcf9dc34d2f08fc310c6ef0395b30575b533c12` |
| `examples/settlement-007/operations-contribution.json` | 11763 | `f5924a606e0f0357352b6c6ceb0566d1d8842136267002bb10d3849759d4b575` |

`cad/`, `bom/*.json`, `fabrication/readiness.json`,
`fabrication/measurements/*`, all `<!-- generated:... -->` doc blocks, and all
`settlement-001..006` files remain completely untouched.

## CLI commands

```sh
# Emit canonical examples/settlement-007/r3-spc-batch-and-lip-trade.json
PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness emit --out examples/settlement-007/r3-spc-batch-and-lip-trade.json

# Verify deterministic R3 SPC batch dry-run harness & tag_enclosure lip trade table
PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness check

# Emit canonical examples/settlement-007/operations-contribution.json
PYTHONPATH=src python3 -B -m follow_me.settlement_007 emit-settlement-007 --out examples/settlement-007/operations-contribution.json

# Verify vendored pins, deterministic SPC/lip analysis, contribution v5, and source_refs
PYTHONPATH=src python3 -B -m follow_me.settlement_007 check

# Validate operations-contribution.json directly with the vendored contract module
PYTHONPATH=src python3 -B -m follow_me.settlement_007_contract validate-contribution examples/settlement-007/operations-contribution.json --scenario examples/settlement-007/scenario.json --repo-root .
```

## Multi-print R3 SPC batch dry-run harness (`48` batches / `720` samples)

Each `(part_id, regime, N)` batch derives a SHA-256-seeded deterministic PRNG
stream (`N in {5, 10, 30}`, rational subgroup size `n = 5`, ASTM E2587
constants `A2=0.577`, `D3=0`, `D4=2.114`, `A3=1.427`, `B3=0`, `B4=2.089`) and
evaluates every synthetic sample through
`follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement()` across
`x_mm`, `y_mm`, `z_mm`, `mass_g`, and `time_min`:

| Regime | Batches | Samples | `N=30` min dim `Cp` | `N=30` min dim `Cpk` | Any-char OOS rate | Validator rejection rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `nominal_centered` | 12 | 180 | `1.474553` | `1.451206` | `0%` (`0/180`) | `0%` (`0/180`) |
| `calibration_drift` | 12 | 180 | `1.458796` | `0.397741` | `19.4444%` (`35/180`) | `19.4444%` (`35/180`) |
| `extrusion_jitter` | 12 | 180 | `0.367425` | `0.290581` | `68.8889%` (`124/180`) | `45.5556%` (`82/180`) |
| `adversarial` | 12 | 180 | `1.652764` | `1.628921` | `22.2222%` (`40/180`) | **`100%` (`180/180`)** |

- **Fail-closed adversarial verification (`180/180 = 100%` rejected, `0`
  accepted):** every adversarial batch (`N in {5, 10, 30}` across all 4 parts)
  exercises all four attack classes — PII injection (email, phone, SSN, street
  address, personal name in `recorded_by_role`), `r5_released=true` / `R5` /
  `physical_flight_ready=true` claims, over-solid-STL mass, and dynamically
  injected host workspace paths — and achieves `100%` rejection per attack
  class. All `720/720` samples preserve `r3_printed=false`, `r4_tested=false`,
  `r5_released=false`, `physical_flight_ready=false`, and
  `mutates_repository_state=false`.

## Quantitative `tag_enclosure` lip-thickness × extrusion-width trade table

Parsed read-only from `cad/tag_enclosure.scad` (`board_l=45 mm`,
`board_w=30 mm`, `side_gap=1 mm`, `wall=1.8 mm`, `fit=0.3 mm`,
`lip_outer_span = 46.4 × 31.4 mm`, `lip_h=2.5 mm`, protruding height `2.49 mm`,
USB cutout width `11.5 mm`, vertical Z-clearance above PCB `3.5 mm`, baseline
PLA solid-STL ceiling **`14.40632 g`**, baseline R2 slicer mass `13.33 g`,
`auto_applied=false`, `cad_file_modified=false`):

| `lid_lip_thickness` (mm) | `extrusion_width` (mm) | Inner cavity `[L, W]` (mm) | Board margin `[ΔL, ΔW]` (mm) | Full perimeters | Gap fill (mm) | Lip vol (cm³) | Est. PLA Δmass (g) | Advisory status |
| ---: | ---: | --- | --- | ---: | ---: | ---: | ---: | --- |
| `1.2` | `0.4` | `44 × 29` | `-1, -1` | `3` | `0` | `0.415031` | `0` | `clears_3_perimeter_advisory` |
| `1.2` | `0.42` | `44 × 29` | `-1, -1` | `2` | `0.36` | `0.415031` | `0` | `advisory_below_3_perimeters` |
| `1.2` | `0.45` | `44 × 29` | `-1, -1` | `2` | `0.3` | `0.415031` | `0` | `advisory_below_3_perimeters` |
| `1.25` | `0.4` | `43.9 × 28.9` | `-1.1, -1.1` | `3` | `0.05` | `0.431752` | `+0.020733` | `clears_3_perimeter_advisory` |
| `1.25` | `0.42` | `43.9 × 28.9` | `-1.1, -1.1` | `2` | `0.41` | `0.431752` | `+0.020733` | `advisory_below_3_perimeters` |
| `1.25` | `0.45` | `43.9 × 28.9` | `-1.1, -1.1` | `2` | `0.35` | `0.431752` | `+0.020733` | `advisory_below_3_perimeters` |
| `1.3` | `0.4` | `43.8 × 28.8` | `-1.2, -1.2` | `3` | `0.1` | `0.448422` | `+0.041405` | `clears_3_perimeter_advisory` |
| `1.3` | `0.42` | `43.8 × 28.8` | `-1.2, -1.2` | `3` | `0.04` | `0.448422` | `+0.041405` | `clears_3_perimeter_advisory` |
| `1.3` | `0.45` | `43.8 × 28.8` | `-1.2, -1.2` | `2` | `0.4` | `0.448422` | `+0.041405` | `advisory_below_3_perimeters` |
| `1.35` | `0.4` | `43.7 × 28.7` | `-1.3, -1.3` | `3` | `0.15` | `0.465043` | `+0.062014` | `clears_3_perimeter_advisory` |
| `1.35` | `0.42` | `43.7 × 28.7` | `-1.3, -1.3` | `3` | `0.09` | `0.465043` | `+0.062014` | `clears_3_perimeter_advisory` |
| `1.35` | `0.45` | `43.7 × 28.7` | `-1.3, -1.3` | `3` | `0` | `0.465043` | `+0.062014` | `clears_3_perimeter_advisory` |
| `1.4` | `0.4` | `43.6 × 28.6` | `-1.4, -1.4` | `3` | `0.2` | `0.481614` | `+0.082562` | `clears_3_perimeter_advisory` |
| `1.4` | `0.42` | `43.6 × 28.6` | `-1.4, -1.4` | `3` | `0.14` | `0.481614` | `+0.082562` | `clears_3_perimeter_advisory` |
| `1.4` | `0.45` | `43.6 × 28.6` | `-1.4, -1.4` | `3` | `0.05` | `0.481614` | `+0.082562` | `clears_3_perimeter_advisory` |

- `10` of `15` combinations clear the 3-perimeter advisory (`5` at `0.40 mm`,
  `3` at `0.42 mm`, `2` at `0.45 mm`), with maximum PLA mass delta `+0.082562 g`
  (projected R2 mass `13.412562 g`, leaving `0.993758 g` headroom below the
  `14.40632 g` baseline solid-STL ceiling). All rows keep `auto_applied=false`
  and `cad_file_modified=false`.

## Operations contribution (`operations-contribution/5`)

- **Drone capabilities (`R0`, `S1_supervised_low_risk`, `aerial_spot_inspection`, `aerial_survey`, `crop_scouting`):**
  - `earth-subsurface`: `14 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `earth-surface-rural-florida`: `12 h/wk` (`declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
  - `sky-island`: `7 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `mars-subsurface`: `0 h/wk` (`declared_assumption`, explicit `R0` exploratory thin-CO₂ boundary)
  - `deep-space-ship`, `earth-underwater`, `moon-subsurface`, `orbital-station`, and `satellite-platform` remain excluded.
- **Weekly `drone-ops` tasks (all 3 active atmospheric sites, `longevity_hallmarks: []`):**
  - `follow-me-drone-agent:airframe-and-mount-spare-printing`: `3.019618 h/wk` (`additive_fabrication`, `S1_supervised_low_risk`, `derived`, `examples/settlement-007/r3-spc-batch-and-lip-trade.json`; `0.480382 h/wk` headroom within OCE `WO-DRN-001` `3.5 h/wk` slot)
  - `follow-me-drone-agent:battery-and-propeller-maintenance`: `3 h/wk` (`machine_maintenance`, `S2_human_in_loop`, `declared_assumption`, `bom/catalog.json`)
  - `follow-me-drone-agent:preflight-airframe-sensor-checks`: `3.5 h/wk` (`instrument_operation`, `S1_supervised_low_risk`, `declared_assumption`, `docs/safety.md`)
  - `follow-me-drone-agent:surface-perimeter-spot-inspection`: `3 h/wk` (`aerial_spot_inspection`, `S1_supervised_low_risk`, `declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
- **`longevity_links: []`** with explanatory `longevity_note`, and **6 active live dependencies** (`aerial-workload-study`, `habitat-resource-sandbox`, `humanoid-robotics`, `open-construction-equipment`, `rural-florida-agriculture`, `uniStemCourseSimulators`; 0 retired dependencies).

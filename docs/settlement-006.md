# Synthetic `settlement-006` R3 tolerance analyzer, weather coupling, and operations contribution (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All drone performer
> capacities, R3 benchtop pass-fail tolerance envelopes, offline dry-run
> measurement validator self-checks, solid-STL mass/DFM proofs, lip-clearance
> remediation options, OCE `WO-DRN-001` recurring spare-printing budgets,
> Florida Day-2 convective outage (`12:00–19:00`) charging/scouting couplings,
> and weekly task hours in this document and under `examples/settlement-006/`
> are synthetic and illustrative simulation/`R0` concepts only (agent-run; no
> owner review is recorded). No flight code, autopilot adapter, PX4/ArduPilot
> SITL validation, bench thrust-stand power measurement, or flying hardware
> exists; **nothing has flown**, all four OpenSCAD parts in `cad/parts.json`
> remain `status: "unprinted"` (`R2` PrusaSlicer estimates only under an assumed
> generic printer profile; `r3_printed=false`, `r4_tested=false`,
> `r5_released=false`, `owner_measurement_pending=true`), and no autonomous
> outdoor flight, real-flight safety, regulatory approval, fabrication, or
> hardware readiness is claimed. `BG-001..015` remain UNRESOLVED,
> `sustainability` remains `not_assessed`, `physical_flight_ready` remains
> `false`, `habitability_assessed` remains `false`, and `deep-space-ship` is
> explicitly excluded from atmospheric flight and multirotor scope (vacuum
> exterior and closed pressurized microgravity cabin).

This page documents how `follow_me.r3_tolerance_analyzer` and
`follow_me.settlement_006` emit and verify:

- `examples/settlement-006/r3-tolerance-and-weather-analysis.json`
  (`follow-me-drone-r3-tolerance-and-weather-analysis/1`), containing
  deterministic dimensional/mass/time pass-fail tolerance envelopes for all four
  OpenSCAD parts (`flex_test_bars`, `fit_gauge` `M2..M4` `+0.1..+0.5 mm` mapped
  through `follow_me.fabrication.suggest_hole_sizes`, `thrust_stand`,
  `tag_enclosure`), offline `evaluate_candidate_measurement(payload)` dry-run
  validation rejecting PII patterns and any `R5` release claim, solid-STL mass
  and `tag_enclosure` lip-clearance proofs, reconciled `WO-DRN-001` recurring
  spares headroom (`0.480382 h/wk`), and Florida wet / Day-2 convective outage
  (`12:00–19:00`) charging & post-storm scouting coupling (`11:30–12:00`
  `0.5 kWh >= 0.250729 kWh`).
- `examples/settlement-006/operations-contribution.json`
  (`operations-contribution/4`) for zone `drone-ops` under the 9-site, 14-repo
  active portfolio `settlement-operations-scenario/4` contract defined by the
  sibling `habitat-resource-sandbox` repository (primary tie-break policy
  `prefer_non_humanoid_stationary_first`, 6 retired `settlement-004` repos
  pinned read-only in `retired_repos`, zero retired dependencies).

## Vendored contract files and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-006/scenario.json` | 16069 | `ede4fbba0218b1fc2a05c4cf329e0730f952c81094161a45395d13ed16e92ff8` |
| `src/follow_me/settlement_006_contract.py` | 96957 | `334ecabac318a5b1de02e80c9c0de48862f680bea3ca8269428d02e5cadc6aca` |
| `examples/settlement-006/r3-tolerance-and-weather-analysis.json` | 41086 | `6e6a7afe1dd702661967e112b941445c6385ce82d5ee168d0253dadacf2e1076` |
| `examples/settlement-006/operations-contribution.json` | 11710 | `02e3ed4a9493ce56256d91d14f4cded2ccb19ee616502d092e7c7acf13614595` |

`bom/*.json`, `fabrication/readiness.json`, `fabrication/measurements/*`, all
`<!-- generated:... -->` doc blocks, and all `settlement-001..005` files remain
completely untouched.

## CLI commands

```sh
# Emit canonical examples/settlement-006/r3-tolerance-and-weather-analysis.json
PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer emit --out examples/settlement-006/r3-tolerance-and-weather-analysis.json

# Verify deterministic R3 tolerance & weather analysis
PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer check

# Emit canonical examples/settlement-006/operations-contribution.json
PYTHONPATH=src python3 -B -m follow_me.settlement_006 emit-settlement-006 --out examples/settlement-006/operations-contribution.json

# Verify vendored pins, deterministic analysis, contribution v4, and source_refs
PYTHONPATH=src python3 -B -m follow_me.settlement_006 check

# Validate operations-contribution.json directly with the vendored contract module
PYTHONPATH=src python3 -B -m follow_me.settlement_006_contract validate-contribution examples/settlement-006/operations-contribution.json --scenario examples/settlement-006/scenario.json --repo-root .
```

## R3 pass-fail tolerance envelopes and `fit_gauge` clearance sweep

| Seq | Part ID | Nominal size (mm) | XY / Z tol (mm) | R2 mass (g) | Nominal pass mass (g) | Solid STL ceiling (g) | R2 time (min) | Nominal pass time (min) |
| ---: | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 1 | `flex_test_bars` | `80 × 40 × 4` | `±0.3 / ±0.2` | `7.47` (PLA) | `6.3495 – 8.5905` | `11.88912` (PLA) | `40` | `30 – 56` |
| 2 | `fit_gauge` | `48 × 39 × 3` | `±0.25 / ±0.2` | `4.68` (PLA) | `3.978 – 5.382` | `6.32524` (PLA) | `38.2` | `28.65 – 53.48` |
| 3 | `thrust_stand` | `103 × 80 × 20` | `±0.3 / ±0.2` | `36.16` (PETG) | `30.736 – 41.584` | `56.37276` (PETG) | `176.1` | `132.075 – 246.54` |
| 4 | `tag_enclosure` | `50.6 × 91.2 × 15.7` | `±0.25 / ±0.2` | `13.33` (PLA) | `11.3305 – 14.40632` (capped at solid STL) | `14.40632` (PLA) | `79.9` | `59.925 – 111.86` |

- **`fit_gauge` `M2..M4` (`+0.1..+0.5 mm`) mapping:** Every clearance step
  (`0.1, 0.2, 0.3, 0.4, 0.5 mm`) across `M2, M2.5, M3, M4` is mapped directly
  through `follow_me.fabrication.suggest_hole_sizes()` with `auto_applied=false`,
  producing exact non-automatic Customizer/SCAD suggestions for
  `thrust_stand.bolt_d` (`4.1..4.5 mm`), `thrust_stand.motor_screw_d`
  (`3.1..3.5 mm`), `tag_enclosure.fit` (`0.1..0.5 mm`), and hidden
  `tag_enclosure.screw_pilot` (`1.5..1.9 mm`).
- **Offline dry-run validator (`evaluate_candidate_measurement(payload)`):**
  Validates candidate measurement JSON payloads strictly read-only without
  mutating repo state (`r3_printed=false`, `r4_tested=false`,
  `r5_released=false`, `physical_flight_ready=false`). Rejects PII patterns
  (emails, phone numbers, SSNs, street addresses, personal names in
  `recorded_by_role`), host path leaks, any `R5` release claim, blank templates,
  and physically impossible masses exceeding 100% solid STL mass.

## Solid-STL mass proofs and `tag_enclosure` lip-clearance options

1. **`thrust_stand` (`bom/catalog.json:thrust_stand_make`):**
   - Closed-manifold STL volume `44.388 cm³` (`2540` triangles,
     `stl_sha256=7304828227c37f8365d184caed91302514cde4304d3fbbee269461d108f5bf6e`)
     gives 100%-solid mass **`55.04112 g` PLA** (`1.24 g/cm³`, rounded `~55.04 g`)
     and **`56.37276 g` PETG** (`1.27 g/cm³`, rounded `~56.37 g`).
   - Catalog print budget **`80 g` PLA** (`96 g` with `1.2×` waste) strictly
     exceeds 100% solid STL mass in both PLA (`+24.95888 g`, `+45.3459%`) and
     PETG (`+23.62724 g`, `+41.9125%`); R2 slicer estimate is **`36.16 g` PETG**
     (`64.1445%` solid fill ratio, `-54.8%` vs catalog). Catalog estimates remain
     untouched in `bom/catalog.json` until physical R3 weighing.
2. **`tag_enclosure` (`bom/catalog.json:tag_enclosure_printed`):**
   - Closed-manifold STL volume `11.618 cm³` (`2204` triangles,
     `stl_sha256=6b4f57f0275de77821f9242389122a079da64b9586a33144435b83424a9ce8e6`)
     gives 100%-solid mass **`14.40632 g` PLA** (`~14.41 g`) and **`14.75486 g`
     PETG** (`~14.75 g`).
   - Catalog print budget **`25 g` PLA** (`30 g` with `1.2×` waste) strictly
     exceeds 100% solid STL mass in both PLA (`+10.59368 g`, `+73.5349%`) and
     PETG (`+10.24514 g`, `+69.4357%`); R2 slicer estimate is **`13.33 g` PLA**
     (`92.5288%` solid fill ratio, `-46.7%` vs catalog).
   - **`lid_lip_thickness` (`1.2 mm < 1.35 mm`) options (`auto_applied=false`,
     `cad/tag_enclosure.scad` unmodified):** evaluates four explicit options
     (keep `1.2 mm` with 2 perimeters + gap fill; widen lip to `1.35 mm` exact 3
     perimeters, cavity `43.7 × 28.7 mm`; widen lip to `1.4 mm` nominal margin,
     cavity `43.6 × 28.6 mm`; or slice at `0.40 mm` extrusion width on a real
     lab printer profile so `3 × 0.40 = 1.20 mm`).

## Florida wet / Day-2 convective outage (`12:00–19:00`) charging and post-storm scouting coupling

- On `earth-surface-rural-florida`, the modeled daily `4S 1500 mAh` LiPo demand
  is **`0.250729 kWh/operating-day`** (`1.504376 kWh/wk` over 6 Mon–Sat
  operating days, `12` packs/day at `20.894118 Wh/pack` wall-side).
- Under the `rural-florida-agriculture` Day-2 extended convective outage
  (`storm-day-2`: **`12:00–19:00`**, `420 min`, intervals `12..18`), the nominal
  `11:30–12:30` drone-pad charging block collides with the outage by `30 min`
  (`12:00–12:30`).
- Clipping charging to the pre-storm partial window **`11:30–12:00`** (`30 min =
  0.5 h`, `1 kW` ceiling on `yard-charger-3-drone-dock` = **`0.5 kWh`**) yields
  **`0` minutes of outage overlap** while satisfying **`0.5 kWh >= 0.250729 kWh`**
  with **`0.249271 kWh` margin** (`50.1459%` utilization, `0.501459 kW <= 1.0 kW`
  ceiling, `0.9426%` of wet-season interval-11 `26.6 kWh` curtailed solar).
- All flights are strictly grounded during convective storm outages
  (`12:00–19:00` Day 2; `15:00–19:00` Day 1/3); post-storm damage scouting
  (`30–60 min`, `3–6` packs, `0.062682–0.125365 kWh`) is deferred to the next
  morning calm window (`storm-day-3` `06:00–10:00`, `0` min outage overlap) with
  `physical_flight_ready=false` and `nothing_has_flown=true`.

## Operations contribution (`operations-contribution/4`)

- **Drone capabilities (`R0`, `S1_supervised_low_risk`, `aerial_spot_inspection`, `aerial_survey`, `crop_scouting`):**
  - `earth-subsurface`: `14 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `earth-surface-rural-florida`: `12 h/wk` (`declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
  - `sky-island`: `7 h/wk` (`derived`, `examples/settlement-002/contribution.json`)
  - `mars-subsurface`: `0 h/wk` (`declared_assumption`, explicit `R0` exploratory thin-CO₂ boundary)
  - `deep-space-ship`, `earth-underwater`, `moon-subsurface`, `orbital-station`, and `satellite-platform` remain excluded.
- **Weekly `drone-ops` tasks (all 3 active atmospheric sites, `longevity_hallmarks: []`):**
  - `follow-me-drone-agent:airframe-and-mount-spare-printing`: `3.019618 h/wk` (`additive_fabrication`, `S1_supervised_low_risk`, `derived`, `examples/settlement-006/r3-tolerance-and-weather-analysis.json`; `0.480382 h/wk` headroom within OCE `WO-DRN-001` `3.5 h/wk` slot)
  - `follow-me-drone-agent:battery-and-propeller-maintenance`: `3 h/wk` (`machine_maintenance`, `S2_human_in_loop`, `declared_assumption`, `bom/catalog.json`)
  - `follow-me-drone-agent:preflight-airframe-sensor-checks`: `3.5 h/wk` (`instrument_operation`, `S1_supervised_low_risk`, `declared_assumption`, `docs/safety.md`)
  - `follow-me-drone-agent:surface-perimeter-spot-inspection`: `3 h/wk` (`aerial_spot_inspection`, `S1_supervised_low_risk`, `declared_assumption`, `examples/farm-screenhouse-yard-survey.gpx`)
- **`longevity_links: []`** with explanatory `longevity_note`, and **6 active live dependencies** (`aerial-workload-study`, `habitat-resource-sandbox`, `humanoid-robotics`, `open-construction-equipment`, `rural-florida-agriculture`, `uniStemCourseSimulators`; 0 retired dependencies).

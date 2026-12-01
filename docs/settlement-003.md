# Synthetic `settlement-003` operations contribution (`drone-ops`)

> **AI-assisted personal hobby and learning artifact.** All drone performer
> capacities, weekly maintenance/pre-flight/spot-inspection task hours, and
> cross-repo links in this document and under `examples/settlement-003/` are
> synthetic and illustrative simulation/`R0` concepts only (agent-run; no owner
> review is recorded). No flight code, autopilot adapter, PX4/ArduPilot SITL
> validation, bench power measurement, or flying hardware exists; nothing has
> flown, and no autonomous outdoor flight, real-flight safety, regulatory
> approval, or hardware readiness is claimed. `BG-001..015` remain UNRESOLVED,
> `sustainability` remains `not_assessed`, and `deep-space-ship` remains
> `exploratory_deferred`.

This page documents how `follow_me.settlement_ops` emits and checks
`examples/settlement-003/operations-contribution.json`
(`operations-contribution/1`) for zone `drone-ops` under the 9-site
`settlement-operations-scenario/1` contract defined by the sibling
`habitat-resource-sandbox` repository.

## Vendored contract files and pinned digests

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `examples/settlement-003/scenario.json` | 11221 | `c5ec0463af9f6ed752ff8cb39713ca837bd8c80b98f7d0114fa46f3c4c8219c6` |
| `src/follow_me/settlement_operations.py` | 43666 | `fb45a5010c0db2917913efa9fc7dfab8d63b81b9a0612ff7718751b9122ec402` |
| `examples/settlement-003/operations-contribution.json` | 7969 | `4a818ded9f6db438950284a670d7244085ab219e02f6138bdf63dc17ebf00d7b` |

- `examples/settlement-003/scenario.json` is a byte-exact copy of the canonical
  `settlement-003` scenario (`settlement-operations-scenario/1`, weekly
  horizon, 9 sites including `earth-surface-rural-florida` and
  `exploratory_deferred` `deep-space-ship`, 15 contributing repositories).
- `src/follow_me/settlement_operations.py` is a byte-exact vendored copy of the
  pure-stdlib contract validator and helper module from
  `habitat-resource-sandbox`.
- `follow_me.settlement_ops` fails closed if the vendored scenario or validator
  bytes drift. `examples/settlement-001/*`, `examples/settlement-002/*`, and
  `fabrication/*` remain untouched.

## CLI commands

```sh
# Emit canonical examples/settlement-003/operations-contribution.json (exact generated_by command)
PYTHONPATH=src python3 -B -m follow_me.settlement_ops emit-settlement-003 --out examples/settlement-003/operations-contribution.json

# Verify the committed settlement-003 contribution, scenario pin, validator pin, and source_refs
PYTHONPATH=src python3 -B -m follow_me.settlement_ops check
```

Read-only cross-repo contract validation (from the workspace containing
`habitat-resource-sandbox`):

```sh
python3 -B /workspace/habitat-resource-sandbox/settlement_operations.py validate-contribution examples/settlement-003/operations-contribution.json --scenario examples/settlement-003/scenario.json --repo-root .
```

## Drone capabilities by site (`readiness: "R0"`)

All emitted capabilities use `performer_class: "drone"`,
`skills: ["aerial_spot_inspection", "aerial_survey", "crop_scouting"]`,
`max_safety_class: "S1_supervised_low_risk"`, and `readiness: "R0"`.

| `site_id` | Capability ID | `hours_per_week` | `status` | `source_ref` | Basis / physical boundary |
| --- | --- | ---: | --- | --- | --- |
| `earth-subsurface` | `follow-me-drone-agent:drone-earth-subsurface` | `14` | `derived` | `examples/settlement-002/contribution.json` | Surface perimeter / solar-array envelope: `7 × 120 min/day / 60 = 14 h/week` derived from `settlement-002`. |
| `earth-surface-rural-florida` | `follow-me-drone-agent:drone-earth-surface-rural-florida` | `12` | `declared_assumption` | `examples/farm-screenhouse-yard-survey.gpx` | Terrestrial open-air humid-subtropical farm field site: synthetic `12 h/week` illustrative `R0` assumption. |
| `sky-island` | `follow-me-drone-agent:drone-sky-island` | `7` | `derived` | `examples/settlement-002/contribution.json` | Wind-constrained high-altitude atmospheric envelope: `7 × 60 min/day / 60 = 7 h/week` derived from `settlement-002`. |
| `mars-subsurface` | `follow-me-drone-agent:drone-mars-subsurface` | `0` | `declared_assumption` | `examples/settlement-002/contribution.json` | Explicit `R0` exploratory entry (`0 h/week`): exterior ~6 mbar thin CO₂ atmosphere is out of scope for a 5-inch 4S multirotor without a dedicated thin-atmosphere rotorcraft redesign. |
| `moon-subsurface` | *(none)* | — | — | — | External lunar vacuum provides zero aerodynamic lift; no drone capability emitted. |
| `satellite-platform` | *(none)* | — | — | — | Uncrewed/tended external vacuum and microgravity platform; no drone capability emitted. |
| `deep-space-ship` | *(none)* | — | — | — | `exploratory_deferred` closed-cabin microgravity transit concept; no drone capability emitted. |
| `earth-underwater` | *(none)* | — | — | — | Subsea water column incompatible with non-waterproof open-air 4S multirotor; no drone capability emitted. |
| `orbital-station` | *(none)* | — | — | — | Pressurized microgravity cabin incompatible with exposed-prop 4S multirotor without a ducted Astrobee-style redesign; no drone capability emitted. |

## Weekly `drone-ops` tasks on active atmospheric sites

Tasks apply to the three active atmospheric drone sites (`earth-subsurface`,
`earth-surface-rural-florida`, and `sky-island`), all marked
`status: "declared_assumption"` with `longevity_hallmarks: []`:

| Task ID | Title | Required skills | Safety class | `hours_per_week` | `source_ref` |
| --- | --- | --- | --- | ---: | --- |
| `follow-me-drone-agent:battery-and-propeller-maintenance` | 4S LiPo battery balance-charging, storage inspection, and 5-inch propeller maintenance | `machine_maintenance` | `S2_human_in_loop` | `3` | `bom/catalog.json` |
| `follow-me-drone-agent:preflight-airframe-sensor-checks` | Pre-flight airframe, companion GNSS/camera sensor, and kill-switch checks | `instrument_operation` | `S1_supervised_low_risk` | `3.5` | `docs/safety.md` |
| `follow-me-drone-agent:surface-perimeter-spot-inspection` | Supervised surface perimeter, solar-array, and yard aerial spot-inspection | `aerial_spot_inspection` | `S1_supervised_low_risk` | `3` | `examples/farm-screenhouse-yard-survey.gpx` |

## Longevity scope and dependencies

- **`longevity_links: []`**: `follow-me-drone-agent` models synthetic
  follow-control, offline survey-replay bookkeeping, BOM/cost analysis, and
  unprinted OpenSCAD/airframe planning rather than biological aging hallmarks
  directly (see the `longevity_note` field in
  `examples/settlement-003/operations-contribution.json`).
- **Declared sibling repository dependencies**: `aerial-workload-study`,
  `habitat-resource-sandbox`, `humanoid-robotics`,
  `open-construction-equipment`, `rural-florida-agriculture`, and
  `uniStemCourseSimulators`. `follow_me.settlement_ops` runs purely on local
  files in this repository and does not import sibling repository code at
  runtime.

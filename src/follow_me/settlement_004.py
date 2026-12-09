"""Synthetic settlement-004 Operations & Longevity emitter, spares/solar coupling, and checker.

AI-assisted personal hobby and learning module. All drone performer capacities,
spare-printing schedules, midday solar charging couplings, and weekly
maintenance/pre-flight/spot-inspection task hours are synthetic and illustrative
simulation/R0 concepts only (agent-run; no owner review is recorded). No flight
code, autopilot adapter, PX4/ArduPilot SITL validation, bench thrust-stand
power measurement, or flying hardware exists; nothing has flown, all printable
CAD parts remain ``status: "unprinted"`` (R2 PrusaSlicer estimates only under an
assumed generic printer profile; no physical R3/R4 prints or measurements
exist), and no autonomous outdoor flight, real-flight safety, regulatory
approval, fabrication, or hardware readiness is claimed. ``BG-001..015`` remain
UNRESOLVED, ``sustainability`` remains ``not_assessed``,
``physical_flight_ready`` remains ``false``, ``habitability_assessed`` remains
``false``, and ``deep-space-ship`` is explicitly excluded from multirotor scope
(vacuum exterior and closed pressurized microgravity cabin).

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-spares-coupling --out examples/settlement-004/spares-fab-coupling.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-settlement-004 --out examples/settlement-004/operations-contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_004 check
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
from typing import Any

from follow_me import bom
from follow_me import parts as parts_mod
from follow_me import settlement_004_contract as contract

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

SPARES_COUPLING_SCHEMA = "follow-me-drone-spares-fab-coupling/1"

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-004" / "scenario.json"
DEFAULT_SETTLEMENT_002_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_CAD_DIR = ROOT / "cad"
DEFAULT_READINESS_PATH = ROOT / "fabrication" / "readiness.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"
DEFAULT_SPARES_COUPLING_PATH = (
    ROOT / "examples" / "settlement-004" / "spares-fab-coupling.json"
)
DEFAULT_CONTRIBUTION_PATH = (
    ROOT / "examples" / "settlement-004" / "operations-contribution.json"
)
VENDORED_CONTRACT_PATH = Path(__file__).resolve().parent / "settlement_004_contract.py"

EXPECTED_SCENARIO_BYTES = 12094
EXPECTED_SCENARIO_SHA256 = (
    "a6294aebab8d506ac3039c3cfb3256060952581cf8ce54d9908264246b12846b"
)
EXPECTED_CONTRACT_BYTES = 47100
EXPECTED_CONTRACT_SHA256 = (
    "79caca0e4e5c874382bf08ba822a8ce6b73cd934e2cd99ef1244705afa416a47"
)

DEFAULT_SPARES_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-spares-coupling "
    "--out examples/settlement-004/spares-fab-coupling.json"
)
DEFAULT_CONTRIBUTION_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-settlement-004 "
    "--out examples/settlement-004/operations-contribution.json"
)

DRONE_SKILLS: tuple[str, ...] = (
    "aerial_spot_inspection",
    "aerial_survey",
    "crop_scouting",
)
ACTIVE_DRONE_SITES: tuple[str, ...] = (
    "earth-subsurface",
    "earth-surface-rural-florida",
    "sky-island",
)
EXCLUDED_DRONE_SITES: tuple[str, ...] = (
    "deep-space-ship",
    "earth-underwater",
    "moon-subsurface",
    "orbital-station",
    "satellite-platform",
)

# OCE fabrication_bay cross-repo target metadata (contract reference only; no sibling runtime read).
OCE_PROVIDER_REPO = "open-construction-equipment"
OCE_PROVIDER_ZONE = "fabrication-yard"
OCE_SLOT_CATEGORY = "drone_airframe_and_mount_spares"
OCE_WORK_ORDER_ID = "WO-DRN-001"
OCE_STATION_ID = "BAY-FAB-01"
OCE_SERVICE_ID = "fabrication_bay_time"
OCE_SLOT_HOURS_PER_DAY = Fraction(1, 2)
OCE_SLOT_HOURS_PER_WEEK = Fraction(7, 2)
OCE_SITE_CAPABILITY_REFS: dict[str, tuple[str, str]] = {
    "earth-subsurface": (
        "open-construction-equipment:fabrication-bay-earth-terrestrial",
        "35",
    ),
    "earth-surface-rural-florida": (
        "open-construction-equipment:fabrication-bay-earth-terrestrial",
        "35",
    ),
    "sky-island": (
        "open-construction-equipment:fabrication-bay-compact-indoor",
        "29.75",
    ),
}

# Printable parts linkage: 4 OpenSCAD cad/parts.json parts + 3 unmodeled bom/catalog.json airframe/mount items.
CAD_PART_SPECS: tuple[tuple[str, str, int], ...] = (
    ("fit_gauge", "bench_fastener_clearance_qualification", 12),
    ("flex_test_bars", "material_spool_flexural_qualification", 12),
    ("thrust_stand", "bench_motor_and_mount_qualification_jig", 12),
    ("tag_enclosure", "rider_companion_tag_enclosure_and_mount", 8),
)
BOM_AIRFRAME_MOUNT_SPECS: tuple[tuple[str, str, int], ...] = (
    ("frame_printed_petg", "airframe_petg_chassis_spare", 8),
    ("guard_printed_set", "airframe_propeller_guard_set_spare", 4),
    ("cam_mount_printed", "optical_camera_mount_spare", 4),
)

SETUP_HOURS_PER_JOB = Fraction(1, 4)  # 0.25 h bed prep / removal / inspection per job
UNMODELED_BOM_FDM_RATE_G_PER_HOUR = Fraction(15, 1)  # 15 g/h placeholder matching settlement-002
DEFAULT_CAD_WASTE_HIGH = Fraction(6, 5)  # 1.2x purge/test/rework factor

# Synthetic illustrative R0 assumptions for weekly drone operations (hours/week).
RURAL_FLORIDA_HOURS_PER_WEEK = Decimal("12")
MARS_EXPLORATORY_HOURS_PER_WEEK = Decimal("0")
BATTERY_PROP_MAINT_HOURS_PER_WEEK = Decimal("3")
PREFLIGHT_CHECKS_HOURS_PER_WEEK = Decimal("3.5")
PERIMETER_SPOT_INSPECTION_HOURS_PER_WEEK = Decimal("3")

# Reference 4S 1500 mAh LiPo pack charging physics (bom/catalog.json:battery_4s1500, charger_4s_balance).
PACK_NOMINAL_WH = Fraction(222, 10)  # 14.8 V * 1.5 Ah = 22.2 Wh
PACK_USABLE_DOD = Fraction(80, 100)  # 80% usable = 17.76 Wh/pack
CHARGER_EFFICIENCY = Fraction(85, 100)  # 85% balance-charger efficiency placeholder
PACKS_PER_FLIGHT_HOUR = 6  # 10 min/pack reference endurance

# Rural Florida agriculture midday drone-pad solar charging block (contract reference only).
RFA_SOLAR_WINDOW_START_HHMM = "11:30"
RFA_SOLAR_WINDOW_END_HHMM = "12:30"
RFA_SOLAR_WINDOW_START_MINUTE = 690
RFA_SOLAR_WINDOW_END_MINUTE = 750
RFA_SOLAR_POWER_KW = Fraction(1, 1)
RFA_SOLAR_DURATION_HOURS_PER_DAY = Fraction(1, 1)
RFA_OPERATING_DAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)
RFA_REST_DAY = "Sunday"

SPARES_TASK_ID = f"{REPO_NAME}:airframe-and-mount-spare-printing"
SPARES_TASK_TITLE = (
    "Supervised FDM 3D printing of unprinted drone airframe, mount, and "
    "bench-qualification spares (OCE WO-DRN-001 drone_airframe_and_mount_spares)"
)

SPARES_DISCLAIMER = (
    "AI-assisted personal hobby and learning spares-fabrication and solar-charging "
    "coupling artifact for follow-me-drone-agent (settlement-004, zone: drone-ops). "
    "All spare-print weekly hours, OCE fabrication_bay slot mappings "
    "(drone_airframe_and_mount_spares / WO-DRN-001), and rural-florida-agriculture "
    "midday drone-pad solar charging figures (11:30-12:30, 1 kW, 6 kWh/wk) are "
    "synthetic and illustrative R0/R2 planning estimates only (agent-run; no owner "
    "review is recorded). Nothing has flown; all four OpenSCAD parts in "
    "cad/parts.json remain status: unprinted (R2 PrusaSlicer estimates only under "
    "an assumed generic printer profile; no physical R3/R4 prints or measurements "
    "exist), and all three bom/catalog.json printed airframe/mount items remain "
    "unmodeled and unprinted. BG-001..015 remain UNRESOLVED, sustainability remains "
    "not_assessed, physical_flight_ready remains false, habitability_assessed "
    "remains false, and deep-space-ship is explicitly excluded (vacuum exterior "
    "and closed pressurized microgravity cabin are out of open-air 4S multirotor "
    "scope). No flight, safety, regulatory, fabrication, or hardware readiness is "
    "claimed."
)

CONTRIBUTION_DISCLAIMER = (
    "AI-assisted personal hobby and learning operations contribution for "
    "follow-me-drone-agent (settlement-004, zone: drone-ops). All drone performer "
    "capacities, recurring airframe/mount spare-printing hours derived from "
    "examples/settlement-004/spares-fab-coupling.json, and maintenance, pre-flight, "
    "and spot-inspection task hours are synthetic and illustrative simulation/R0 "
    "concepts only (agent-run; no owner review is recorded). No flight code, "
    "autopilot adapter, PX4/ArduPilot SITL validation, bench thrust-stand power "
    "measurement, or flying hardware exists; nothing has flown, all printable CAD "
    "and BOM parts remain unprinted, and no autonomous outdoor flight, safety, "
    "regulatory, fabrication, or hardware readiness is claimed. BG-001..015 remain "
    "UNRESOLVED, sustainability remains not_assessed, physical_flight_ready remains "
    "false, habitability_assessed remains false, and deep-space-ship is excluded "
    "from multirotor capabilities and tasks (vacuum exterior and closed pressurized "
    "microgravity cabin)."
)

LONGEVITY_NOTE = (
    "follow-me-drone-agent models synthetic follow-control, offline "
    "survey-replay bookkeeping, BOM/cost analysis, and unprinted "
    "OpenSCAD/airframe spare-printing and charging planning for aerial drone "
    "operations rather than biological aging hallmarks directly; longevity "
    "evidence links with evidence_depth grades are authored in the bio-lab, "
    "gene-editing-evidence, medical-research, neonatal-support-research, and "
    "training-center repositories."
)

EXCLUDED_AND_EXPLORATORY_SITE_NOTES: tuple[tuple[str, str, str], ...] = (
    (
        "deep-space-ship",
        "excluded_out_of_scope",
        (
            "Upgraded to comparative_transit_ledger in settlement-004 "
            "(physical_flight_ready=false, habitability_assessed=false), but "
            "explicitly excluded from follow-me-drone-agent multirotor "
            "capabilities and spare printing: vacuum exterior provides zero "
            "aerodynamic lift and the closed pressurized microgravity cabin "
            "(0.0 g) is out of scope for an exposed-prop 5-inch 4S multirotor."
        ),
    ),
    (
        "earth-underwater",
        "excluded_out_of_scope",
        (
            "Subsea water column is physically incompatible with a "
            "non-waterproof open-air 4S multirotor, and pressurized seabed "
            "chambers are unsuitable for exposed-prop flight; zero drone "
            "capabilities and zero spare-print hours."
        ),
    ),
    (
        "mars-subsurface",
        "r0_exploratory_zero_hours",
        (
            "Carries an explicit 0 h/week R0 exploratory drone capability entry "
            "in operations-contribution.json: exterior ~6 mbar thin CO2 "
            "atmosphere is out of scope for a 5-inch 4S multirotor without a "
            "dedicated low-density rotorcraft redesign; zero active spare-print "
            "hours scheduled."
        ),
    ),
    (
        "moon-subsurface",
        "excluded_out_of_scope",
        (
            "External lunar vacuum provides zero aerodynamic lift and the "
            "small pressurized lunar cabin is unsuitable for open-prop "
            "multirotors; zero drone capabilities and zero spare-print hours."
        ),
    ),
    (
        "orbital-station",
        "excluded_out_of_scope",
        (
            "Pressurized microgravity cabin (0.0 g) is incompatible with an "
            "exposed-prop 4S multirotor without a ducted Astrobee-style 6-DOF "
            "free-flyer redesign; zero drone capabilities and zero spare-print "
            "hours."
        ),
    ),
    (
        "satellite-platform",
        "excluded_out_of_scope",
        (
            "Uncrewed/tended external vacuum and microgravity platform with no "
            "aerodynamic flight volume; zero drone capabilities and zero "
            "spare-print hours."
        ),
    ),
)

GATES: tuple[str, ...] = (
    (
        "Owner review and approval of synthetic settlement-004 operations "
        "contribution, spares-fabrication coupling, midday solar charging "
        "coupling, and weekly task estimates pending (AI-assisted personal "
        "hobby and learning prototype; no owner review recorded)."
    ),
    (
        "BG-001..015 remain UNRESOLVED (human authority required), "
        "sustainability remains not_assessed across all 9 settlement-004 sites, "
        "physical_flight_ready remains false, and habitability_assessed remains "
        "false."
    ),
    (
        "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, "
        "bench thrust-stand power measurement, or flying hardware exists; "
        "nothing has flown and no autonomous outdoor flight, real-flight "
        "safety, regulatory approval, fabrication, or hardware readiness is "
        "claimed."
    ),
    (
        "Safety plan gates in docs/safety.md (SITL, autopilot-enforced "
        "geofence, bench-tested manual kill path, bystander clearance, rider "
        "consent, attended LiPo charging in fire-retardant lipo_bag containers, "
        "and human review of hardware changes) remain open."
    ),
    (
        "All four OpenSCAD printable parts in cad/parts.json remain status: "
        "unprinted (R2 PrusaSlicer estimates only under assumed profile "
        "generic-fdm-220-0.4mm; r3_printed=false, r4_tested=false, "
        "r5_released=false), and the three bom/catalog.json printed airframe/"
        "mount items remain unmodeled and unprinted."
    ),
    (
        "Physical environment boundaries remain enforced: vacuum sites "
        "(moon-subsurface, satellite-platform), subsea earth-underwater, "
        "microgravity orbital-station, and comparative_transit_ledger "
        "deep-space-ship (vacuum exterior / enclosed pressurized microgravity "
        "cabin) are excluded from multirotor drone capabilities and spare-"
        "printing tasks; mars-subsurface carries an explicit 0 h/week R0 "
        "exploratory entry pending a thin-CO2 rotorcraft redesign."
    ),
)

DEPENDENCIES: tuple[dict[str, str], ...] = (
    {
        "on_repo": "aerial-workload-study",
        "reason": (
            "Shares the drone-ops zone for multi-site aerial sortie dispatch "
            "scheduling, workload auditing, and coverage-gap evidence review."
        ),
    },
    {
        "on_repo": "habitat-resource-sandbox",
        "reason": (
            "Hosts the canonical settlement-004 scenario contract, validator, "
            "crew capacity ledger, and electrical utility power assumptions "
            "for LiPo battery charging."
        ),
    },
    {
        "on_repo": "humanoid-robotics",
        "reason": (
            "Potential supervised ground assistance for S1/S2 battery-charging "
            "bay handling, airframe checks, and shared-yard coordination "
            "alongside human crew."
        ),
    },
    {
        "on_repo": "open-construction-equipment",
        "reason": (
            "Provides fabrication_bay additive_fabrication capacity "
            "(slot category drone_airframe_and_mount_spares / WO-DRN-001 on "
            "BAY-FAB-01) and workshop maintenance for unprinted CAD/airframe "
            "spares coupled via examples/settlement-004/spares-fab-coupling.json."
        ),
    },
    {
        "on_repo": "rural-florida-agriculture",
        "reason": (
            "Primary terrestrial field-site (earth-surface-rural-florida) "
            "consumer of supervised aerial sorties and host of the midday "
            "dry-yard-drone-pad solar charging block (11:30-12:30, 1 kW, "
            "6 kWh/wk on yard-charger-3-drone-dock) coupled via "
            "examples/settlement-004/spares-fab-coupling.json."
        ),
    },
    {
        "on_repo": "uniStemCourseSimulators",
        "reason": (
            "Operator safety, pre-flight check, and synthetic drone-operations "
            "procedure training simulations."
        ),
    },
)


def _fmt_frac(value: Fraction) -> str:
    """Format an exact ``Fraction`` to canonical <=6 dp string via ``ROUND_HALF_EVEN``."""
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    return contract.fmt_decimal(dec)


def verify_vendored_contract_pin(path: Path = VENDORED_CONTRACT_PATH) -> str:
    """Verify the byte length and SHA-256 digest of vendored ``settlement_004_contract.py``."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if len(raw) != EXPECTED_CONTRACT_BYTES:
        raise contract.OperationsError(
            f"{path}: vendored contract byte-length mismatch "
            f"(expected {EXPECTED_CONTRACT_BYTES}, got {len(raw)})"
        )
    if actual_sha != EXPECTED_CONTRACT_SHA256:
        raise contract.OperationsError(
            f"{path}: vendored contract SHA-256 mismatch "
            f"(expected {EXPECTED_CONTRACT_SHA256}, got {actual_sha})"
        )
    return actual_sha


def load_scenario_v4(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify the vendored settlement-004 scenario."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if verify_pin:
        if len(raw) != EXPECTED_SCENARIO_BYTES:
            raise contract.OperationsError(
                f"{path}: byte-length mismatch (expected {EXPECTED_SCENARIO_BYTES}, "
                f"got {len(raw)})"
            )
        if actual_sha != EXPECTED_SCENARIO_SHA256:
            raise contract.OperationsError(
                f"{path}: SHA-256 mismatch (expected {EXPECTED_SCENARIO_SHA256}, "
                f"got {actual_sha})"
            )
    return contract.load_scenario(path)


def _extract_settlement_002_drone_weekly_hours(
    settlement_002_path: Path,
) -> dict[str, Decimal]:
    """Derive weekly drone flight hours (7 * min/day / 60) from settlement-002."""
    obj, _ = contract.load_strict_json(settlement_002_path)
    if not isinstance(obj, dict) or obj.get("schema") != "settlement-contribution/2":
        raise contract.OperationsError(
            f"expected settlement-contribution/2 object at {settlement_002_path}"
        )
    if obj.get("repo") != REPO_NAME:
        raise contract.OperationsError(
            f"expected repo {REPO_NAME!r} in {settlement_002_path}, got {obj.get('repo')!r}"
        )
    profiles = obj.get("site_profiles")
    if not isinstance(profiles, list):
        raise contract.OperationsError(f"{settlement_002_path}: missing site_profiles list")

    weekly_hours: dict[str, Decimal] = {}
    for profile in profiles:
        if not isinstance(profile, dict) or not isinstance(profile.get("site_id"), str):
            continue
        site_id = profile["site_id"]
        resources = profile.get("resources")
        if not isinstance(resources, list):
            continue
        for res in resources:
            if (
                isinstance(res, dict)
                and res.get("resource") == "drone_flight_minutes_per_day"
                and res.get("direction") == "supply"
                and res.get("value") is not None
            ):
                minutes_per_day = Decimal(str(res["value"]))
                weekly_hours[site_id] = minutes_per_day * Decimal(7) / Decimal(60)
                break
    return weekly_hours


def _load_readiness_by_part_id(readiness_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Load ``fabrication/readiness.json`` strictly and index part records by ``id``."""
    obj, _ = contract.load_strict_json(readiness_path)
    if not isinstance(obj, dict) or obj.get("schema") != "follow-me-drone-agent/fabrication-readiness/1":
        raise contract.OperationsError(
            f"expected follow-me-drone-agent/fabrication-readiness/1 at {readiness_path}"
        )
    parts_list = obj.get("parts")
    if not isinstance(parts_list, list):
        raise contract.OperationsError(f"{readiness_path}: missing parts list")
    by_id: dict[str, dict[str, Any]] = {}
    for entry in parts_list:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            by_id[entry["id"]] = entry
    return by_id, obj


def _extract_bom_filament_grams(item: bom.Item) -> tuple[Fraction, Fraction, str]:
    """Return ``(nominal_grams, waste_high, material_key)`` for a printed BOM catalog item."""
    if not isinstance(item.make, dict) or not isinstance(item.make.get("inputs"), dict):
        raise contract.OperationsError(f"bom/catalog.json item {item.id!r} missing make.inputs")
    filament_inputs = {
        k: Fraction(str(v)) * item.qty
        for k, v in item.make["inputs"].items()
        if k.endswith("_per_kg")
    }
    if len(filament_inputs) != 1:
        raise contract.OperationsError(
            f"bom/catalog.json item {item.id!r} expected single filament *_per_kg input, "
            f"got {sorted(filament_inputs)}"
        )
    mat_key, kg_val = next(iter(filament_inputs.items()))
    return kg_val * 1000, Fraction(str(item.make.get("waste_high", 1))), mat_key


def build_spares_fab_coupling(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    settlement_002_path: Path = DEFAULT_SETTLEMENT_002_PATH,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build deterministic ``follow-me-drone-spares-fab-coupling/1`` coupling object."""
    scenario, scenario_sha = load_scenario_v4(
        scenario_path, verify_pin=verify_scenario_pin
    )
    scenario_sites = {s["site_id"]: s for s in scenario["sites"]}
    for site_id in (*ACTIVE_DRONE_SITES, "mars-subsurface", *EXCLUDED_DRONE_SITES):
        if site_id not in scenario_sites:
            raise contract.OperationsError(
                f"scenario {scenario_path} missing expected site {site_id!r}"
            )

    s2_weekly = _extract_settlement_002_drone_weekly_hours(settlement_002_path)
    for required_s2_site in ("earth-subsurface", "sky-island"):
        if required_s2_site not in s2_weekly:
            raise contract.OperationsError(
                f"missing drone_flight_minutes_per_day for {required_s2_site!r} "
                f"in {settlement_002_path}"
            )

    catalog = bom.load_catalog(catalog_path)
    loaded_cad_parts = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, readiness_doc = _load_readiness_by_part_id(readiness_path)

    cad_records: list[dict[str, Any]] = []
    cad_weekly_hours_total = Fraction(0)
    cad_weekly_nominal_g_total = Fraction(0)
    cad_weekly_with_waste_g_total = Fraction(0)
    cad_kit_hours_total = Fraction(0)
    cad_kit_grams_total = Fraction(0)
    unprinted_cad_count = 0

    for part_id, part_role, cycle_weeks in CAD_PART_SPECS:
        if part_id not in loaded_cad_parts:
            raise contract.OperationsError(
                f"{cad_dir / 'parts.json'}: missing expected part {part_id!r}"
            )
        if part_id not in readiness_by_id:
            raise contract.OperationsError(
                f"{readiness_path}: missing expected readiness entry {part_id!r}"
            )
        part = loaded_cad_parts[part_id]
        r_entry = readiness_by_id[part_id]
        slicer = r_entry.get("r2_slicer")
        if not isinstance(slicer, dict):
            raise contract.OperationsError(
                f"{readiness_path}: part {part_id!r} missing r2_slicer block"
            )
        if part.status == "unprinted":
            unprinted_cad_count += 1

        slicer_seconds = int(slicer["estimated_seconds"])
        slicer_grams = Fraction(str(slicer["estimated_grams"]))
        print_hours = Fraction(slicer_seconds, 3600)
        total_bay_hours = print_hours + SETUP_HOURS_PER_JOB
        weekly_bay_hours = total_bay_hours / cycle_weeks
        weekly_nominal_g = slicer_grams / cycle_weeks
        weekly_with_waste_g = weekly_nominal_g * DEFAULT_CAD_WASTE_HIGH

        cad_kit_hours_total += total_bay_hours
        cad_kit_grams_total += slicer_grams
        cad_weekly_hours_total += weekly_bay_hours
        cad_weekly_nominal_g_total += weekly_nominal_g
        cad_weekly_with_waste_g_total += weekly_with_waste_g

        cad_records.append(
            {
                "catalog_item": part.catalog_item,
                "file": f"cad/{part.file}",
                "id": part.id,
                "layer_mm": contract.fmt_decimal(part.layer_mm),
                "material_card": part.material,
                "material_slicer_assumed": str(slicer["material"]),
                "measured": part.measured is not None,
                "oce_slot_category": OCE_SLOT_CATEGORY,
                "oce_work_order_id": OCE_WORK_ORDER_ID,
                "part_role": part_role,
                "print_hours_per_job": _fmt_frac(print_hours),
                "r2_slicer_assumed_profile_id": str(slicer["assumed_profile_id"]),
                "r2_slicer_grams": _fmt_frac(slicer_grams),
                "r2_slicer_seconds": slicer_seconds,
                "r3_printed": bool(r_entry.get("r3_printed", False)),
                "r4_tested": bool(r_entry.get("r4_tested", False)),
                "r5_released": bool(r_entry.get("r5_released", False)),
                "readiness_level": str(r_entry.get("level", "R0")),
                "replenishment_cycle_weeks": cycle_weeks,
                "setup_hours_per_job": _fmt_frac(SETUP_HOURS_PER_JOB),
                "status": part.status,
                "timing_source": "fabrication/readiness.json:r2_slicer.estimated_seconds",
                "title": part.title,
                "total_bay_hours_per_job": _fmt_frac(total_bay_hours),
                "waste_high_factor": _fmt_frac(DEFAULT_CAD_WASTE_HIGH),
                "weekly_bay_hours_baseline": _fmt_frac(weekly_bay_hours),
                "weekly_nominal_grams_baseline": _fmt_frac(weekly_nominal_g),
                "weekly_with_waste_grams_baseline": _fmt_frac(weekly_with_waste_g),
            }
        )

    bom_records: list[dict[str, Any]] = []
    bom_weekly_hours_total = Fraction(0)
    bom_weekly_nominal_g_total = Fraction(0)
    bom_weekly_with_waste_g_total = Fraction(0)
    bom_kit_hours_total = Fraction(0)
    bom_kit_grams_total = Fraction(0)

    for item_id, part_role, cycle_weeks in BOM_AIRFRAME_MOUNT_SPECS:
        if item_id not in catalog:
            raise contract.OperationsError(
                f"{catalog_path}: missing expected printed airframe/mount item {item_id!r}"
            )
        item = catalog[item_id]
        nominal_g, waste_high, mat_key = _extract_bom_filament_grams(item)
        print_hours = nominal_g / UNMODELED_BOM_FDM_RATE_G_PER_HOUR
        total_bay_hours = print_hours + SETUP_HOURS_PER_JOB
        weekly_bay_hours = total_bay_hours / cycle_weeks
        weekly_nominal_g = nominal_g / cycle_weeks
        weekly_with_waste_g = weekly_nominal_g * waste_high

        bom_kit_hours_total += total_bay_hours
        bom_kit_grams_total += nominal_g
        bom_weekly_hours_total += weekly_bay_hours
        bom_weekly_nominal_g_total += weekly_nominal_g
        bom_weekly_with_waste_g_total += weekly_with_waste_g

        bom_records.append(
            {
                "cad_modeled": False,
                "catalog_status": item.status,
                "category": item.category,
                "id": item.id,
                "material_input_key": mat_key,
                "measured": False,
                "name": item.name,
                "nominal_grams": _fmt_frac(nominal_g),
                "oce_slot_category": OCE_SLOT_CATEGORY,
                "oce_work_order_id": OCE_WORK_ORDER_ID,
                "part_role": part_role,
                "print_hours_per_job": _fmt_frac(print_hours),
                "readiness_level": "R0",
                "replenishment_cycle_weeks": cycle_weeks,
                "setup_hours_per_job": _fmt_frac(SETUP_HOURS_PER_JOB),
                "source_ref": f"bom/catalog.json:{item.id}",
                "status": "unprinted",
                "timing_source": "bom/catalog.json mass / 15 g/h placeholder + 0.25 h setup",
                "total_bay_hours_per_job": _fmt_frac(total_bay_hours),
                "waste_high_factor": _fmt_frac(waste_high),
                "weekly_bay_hours_baseline": _fmt_frac(weekly_bay_hours),
                "weekly_nominal_grams_baseline": _fmt_frac(weekly_nominal_g),
                "weekly_with_waste_grams_baseline": _fmt_frac(weekly_with_waste_g),
            }
        )

    combined_weekly_hours_baseline = cad_weekly_hours_total + bom_weekly_hours_total
    combined_weekly_nominal_g = cad_weekly_nominal_g_total + bom_weekly_nominal_g_total
    combined_weekly_with_waste_g = (
        cad_weekly_with_waste_g_total + bom_weekly_with_waste_g_total
    )

    # Battery pack recharge physics (exact Fractions).
    pack_usable_wh = PACK_NOMINAL_WH * PACK_USABLE_DOD
    wall_wh_per_pack = pack_usable_wh / CHARGER_EFFICIENCY
    wall_kwh_per_pack = wall_wh_per_pack / 1000

    site_flight_hours: dict[str, Fraction] = {
        "earth-subsurface": Fraction(str(s2_weekly["earth-subsurface"])),
        "earth-surface-rural-florida": Fraction(str(RURAL_FLORIDA_HOURS_PER_WEEK)),
        "sky-island": Fraction(str(s2_weekly["sky-island"])),
    }
    reference_flight_hours = site_flight_hours["earth-subsurface"]

    active_site_entries: list[dict[str, Any]] = []
    duty_scaled_sum_3_sites = Fraction(0)
    envelope_sum_3_sites = Fraction(0)

    for site_id in ACTIVE_DRONE_SITES:
        flight_h = site_flight_hours[site_id]
        duty_scale = flight_h / reference_flight_hours
        duty_scaled_hours = combined_weekly_hours_baseline * duty_scale
        envelope_hours = combined_weekly_hours_baseline
        duty_scaled_sum_3_sites += duty_scaled_hours
        envelope_sum_3_sites += envelope_hours

        oce_cap_id, oce_cap_hours = OCE_SITE_CAPABILITY_REFS[site_id]
        packs_per_week = int(flight_h * PACKS_PER_FLIGHT_HOUR)
        recharge_kwh_wk = packs_per_week * wall_kwh_per_pack

        active_site_entries.append(
            {
                "atmosphere_mode": scenario_sites[site_id]["atmosphere_mode"],
                "baseline_envelope_spare_print_hours_per_week": _fmt_frac(envelope_hours),
                "drone_capability_id": f"{REPO_NAME}:drone-{site_id}",
                "drone_flight_hours_per_week": _fmt_frac(flight_h),
                "duty_scale_vs_earth_subsurface": _fmt_frac(duty_scale),
                "duty_scaled_spare_print_hours_per_week": _fmt_frac(duty_scaled_hours),
                "estimated_lipo_recharge_kwh_per_week": _fmt_frac(recharge_kwh_wk),
                "estimated_packs_per_week": packs_per_week,
                "headroom_within_oce_wo_drn_001_duty_scaled_hours_per_week": _fmt_frac(
                    OCE_SLOT_HOURS_PER_WEEK - duty_scaled_hours
                ),
                "headroom_within_oce_wo_drn_001_envelope_hours_per_week": _fmt_frac(
                    OCE_SLOT_HOURS_PER_WEEK - envelope_hours
                ),
                "oce_fabrication_bay_capability_id": oce_cap_id,
                "oce_fabrication_bay_capacity_hours_per_week": oce_cap_hours,
                "oce_slot_budget_hours_per_week": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
                "oce_slot_category": OCE_SLOT_CATEGORY,
                "oce_work_order_id": OCE_WORK_ORDER_ID,
                "site_id": site_id,
                "site_tier": scenario_sites[site_id]["tier"],
                "solar_charging_coupling_applicable": site_id == "earth-surface-rural-florida",
                "within_oce_wo_drn_001_slot": (
                    envelope_hours <= OCE_SLOT_HOURS_PER_WEEK
                    and duty_scaled_hours <= OCE_SLOT_HOURS_PER_WEEK
                ),
            }
        )

    # Rural Florida midday drone-pad solar charging coupling (11:30-12:30, 1 kW, 6 kWh/wk).
    rfa_operating_days_count = len(RFA_OPERATING_DAYS)
    rfa_solar_kwh_per_day = RFA_SOLAR_POWER_KW * RFA_SOLAR_DURATION_HOURS_PER_DAY
    rfa_solar_kwh_per_week = rfa_solar_kwh_per_day * rfa_operating_days_count

    rfa_flight_hours = site_flight_hours["earth-surface-rural-florida"]
    rfa_packs_per_week = int(rfa_flight_hours * PACKS_PER_FLIGHT_HOUR)
    rfa_packs_per_op_day = Fraction(rfa_packs_per_week, rfa_operating_days_count)
    rfa_recharge_kwh_per_week = rfa_packs_per_week * wall_kwh_per_pack
    rfa_recharge_kwh_per_op_day = rfa_packs_per_op_day * wall_kwh_per_pack
    rfa_avg_charge_kw = rfa_recharge_kwh_per_op_day / RFA_SOLAR_DURATION_HOURS_PER_DAY
    rfa_solar_util_fraction = rfa_recharge_kwh_per_week / rfa_solar_kwh_per_week
    rfa_solar_headroom_kwh_wk = rfa_solar_kwh_per_week - rfa_recharge_kwh_per_week

    excluded_site_entries = [
        {
            "atmosphere_mode": scenario_sites[site_id]["atmosphere_mode"],
            "drone_capability_emitted": site_id == "mars-subsurface",
            "drone_flight_hours_per_week": "0",
            "gravity_g": scenario_sites[site_id]["gravity_g"],
            "handling": handling,
            "reason": reason,
            "site_id": site_id,
            "site_tier": scenario_sites[site_id]["tier"],
            "spare_print_hours_per_week": "0",
        }
        for site_id, handling, reason in EXCLUDED_AND_EXPLORATORY_SITE_NOTES
    ]

    return {
        "active_atmospheric_sites": active_site_entries,
        "all_cad_parts_unprinted": unprinted_cad_count == len(cad_records),
        "assumptions": {
            "basis": (
                "Deterministic weekly spare-print bay hours linking all 4 unprinted "
                "OpenSCAD parts in cad/parts.json (timed from fabrication/readiness.json "
                "R2 PrusaSlicer estimates under assumed generic-fdm-220-0.4mm profile) "
                "plus 3 unprinted category=printing airframe/mount spares in "
                "bom/catalog.json (timed at 15 g/h placeholder matching settlement-002), "
                "each with 0.25 h bed setup/inspection per job, mapped to OCE "
                "fabrication_bay slot category drone_airframe_and_mount_spares "
                "(WO-DRN-001, 0.5 h/day = 3.5 h/wk). Replenishment cycles (12 wk for "
                "bench qualification fixtures fit_gauge/flex_test_bars/thrust_stand, "
                "8 wk for tag_enclosure and frame_printed_petg, 4 wk for high-wear "
                "guard_printed_set and cam_mount_printed) are synthetic illustrative "
                "R0 planning placeholders."
            ),
            "cad_waste_high_factor": _fmt_frac(DEFAULT_CAD_WASTE_HIGH),
            "setup_and_inspection_hours_per_job": _fmt_frac(SETUP_HOURS_PER_JOB),
            "unmodeled_bom_fdm_print_rate_g_per_hour": _fmt_frac(
                UNMODELED_BOM_FDM_RATE_G_PER_HOUR
            ),
        },
        "bom_airframe_mount_parts": bom_records,
        "cad_max_automated_readiness": str(
            readiness_doc.get("max_automated_level", "R2")
        ),
        "cad_parts": cad_records,
        "disclaimer": SPARES_DISCLAIMER,
        "excluded_and_exploratory_sites": excluded_site_entries,
        "gates": list(GATES),
        "generated_by": DEFAULT_SPARES_GENERATED_BY,
        "habitability_assessed": False,
        "hardware_readiness": "R0",
        "horizon": "week",
        "measured_hardware_mass_or_time": False,
        "nothing_has_flown": True,
        "oce_fabrication_bay_target": {
            "nominal_oce_slot_hours_per_day": _fmt_frac(OCE_SLOT_HOURS_PER_DAY),
            "nominal_oce_slot_hours_per_week": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
            "note": (
                "Cross-repo contract reference to open-construction-equipment's "
                "BAY-FAB-01 WO-DRN-001 slot (part_family: drone_airframe_and_mount_spares, "
                "0.5 h/day = 3.5 h/week). follow_me.settlement_004 runs strictly on "
                "local repository files and does not read sibling repository paths "
                "at runtime."
            ),
            "performer_class": "fabrication_bay",
            "provider_repo": OCE_PROVIDER_REPO,
            "provider_zone": OCE_PROVIDER_ZONE,
            "required_skill": "additive_fabrication",
            "service_id": OCE_SERVICE_ID,
            "site_capability_refs": {
                sid: {
                    "capability_id": cap_id,
                    "capacity_hours_per_week": cap_hours,
                }
                for sid, (cap_id, cap_hours) in OCE_SITE_CAPABILITY_REFS.items()
            },
            "slot_category": OCE_SLOT_CATEGORY,
            "station_id": OCE_STATION_ID,
            "status": "declared_assumption",
            "work_order_id": OCE_WORK_ORDER_ID,
        },
        "operations_task_binding": {
            "basis": (
                "Conservative per-site baseline spare-print envelope (3.019618 h/wk = "
                "0.613368 h/wk across 4 unprinted cad/parts.json R2-sliced parts + "
                "2.40625 h/wk across 3 unprinted bom/catalog.json airframe/mount "
                "parts) applied to the 3 active atmospheric sites in "
                "examples/settlement-004/operations-contribution.json; fits inside "
                "OCE's 3.5 h/wk WO-DRN-001 drone_airframe_and_mount_spares slot "
                "(0.480382 h/wk margin)."
            ),
            "hours_per_week": _fmt_frac(combined_weekly_hours_baseline),
            "required_skills": ["additive_fabrication"],
            "safety_class": "S1_supervised_low_risk",
            "site_ids": list(ACTIVE_DRONE_SITES),
            "source_ref": "examples/settlement-004/spares-fab-coupling.json",
            "status": "derived",
            "task_id": SPARES_TASK_ID,
            "title": SPARES_TASK_TITLE,
            "zone_id": ZONE_ID,
        },
        "physical_flight_ready": False,
        "physical_operation_authorized": False,
        "repo": REPO_NAME,
        "resolves_human_gate": False,
        "rural_florida_solar_charging_coupling": {
            "battery_pack_ref": "bom/catalog.json:battery_4s1500",
            "block_slug": "drone-battery-midday-solar-charge",
            "charger_efficiency": _fmt_frac(CHARGER_EFFICIENCY),
            "charger_id": "yard-charger-3-drone-dock",
            "charger_ref": "bom/catalog.json:charger_4s_balance",
            "counterpart_artifact_ref": (
                "rural-florida-agriculture/examples/settlement-003/"
                "weekly-operations-calendar.json"
            ),
            "counterpart_repo": "rural-florida-agriculture",
            "counterpart_zone": "farm",
            "drone_capability_id": f"{REPO_NAME}:drone-earth-surface-rural-florida",
            "duration_hours_per_operating_day": _fmt_frac(
                RFA_SOLAR_DURATION_HOURS_PER_DAY
            ),
            "energy_kwh_per_operating_day": _fmt_frac(rfa_solar_kwh_per_day),
            "fits_within_midday_solar_block": (
                rfa_recharge_kwh_per_week <= rfa_solar_kwh_per_week
                and rfa_avg_charge_kw <= RFA_SOLAR_POWER_KW
            ),
            "modeled_average_charge_power_kw": _fmt_frac(rfa_avg_charge_kw),
            "modeled_flight_hours_per_week": _fmt_frac(rfa_flight_hours),
            "modeled_packs_per_operating_day": _fmt_frac(rfa_packs_per_op_day),
            "modeled_packs_per_week": rfa_packs_per_week,
            "modeled_recharge_kwh_per_operating_day": _fmt_frac(
                rfa_recharge_kwh_per_op_day
            ),
            "modeled_recharge_kwh_per_week": _fmt_frac(rfa_recharge_kwh_per_week),
            "operating_days": list(RFA_OPERATING_DAYS),
            "operating_days_per_week": rfa_operating_days_count,
            "outside_storm_outage_window": True,
            "pack_nominal_wh": _fmt_frac(PACK_NOMINAL_WH),
            "pack_usable_wh": _fmt_frac(pack_usable_wh),
            "pad_zone": "dry-yard-drone-pad",
            "power_kw": _fmt_frac(RFA_SOLAR_POWER_KW),
            "reference_endurance_min_per_pack": "10",
            "rest_day": RFA_REST_DAY,
            "safety_bag_ref": "bom/catalog.json:lipo_bag",
            "safety_notes": (
                "All LiPo balance charging must be attended inside fire-retardant "
                "lipo_bag containers (docs/safety.md, docs/pcb-plan.md). "
                "charger_4s_balance (85% efficiency) and battery_4s1500 flight "
                "endurance (10 min/pack) are unmeasured placeholders; nothing has "
                "flown and no physical charging dock exists."
            ),
            "site_id": "earth-surface-rural-florida",
            "solar_block_headroom_kwh_per_week": _fmt_frac(rfa_solar_headroom_kwh_wk),
            "solar_block_utilization_fraction": _fmt_frac(rfa_solar_util_fraction),
            "status": "declared_assumption",
            "wall_energy_wh_per_pack": _fmt_frac(wall_wh_per_pack),
            "weekly_energy_kwh": _fmt_frac(rfa_solar_kwh_per_week),
            "window_end_hhmm": RFA_SOLAR_WINDOW_END_HHMM,
            "window_end_minute": RFA_SOLAR_WINDOW_END_MINUTE,
            "window_start_hhmm": RFA_SOLAR_WINDOW_START_HHMM,
            "window_start_minute": RFA_SOLAR_WINDOW_START_MINUTE,
            "within_curtailed_solar_window": True,
        },
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "schema": SPARES_COUPLING_SCHEMA,
        "sources": [
            "examples/settlement-004/scenario.json",
            "cad/parts.json",
            "cad/fit_gauge.scad",
            "cad/flex_test_bars.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "fabrication/readiness.json",
            "bom/catalog.json",
            "examples/settlement-002/contribution.json",
            "docs/3d-printing.md",
            "docs/fabrication-readiness.md",
            "docs/safety.md",
        ],
        "sustainability": "not_assessed",
        "synthetic": True,
        "totals": {
            "active_atmospheric_site_count": len(active_site_entries),
            "bom_airframe_mount_kit_bay_hours": _fmt_frac(bom_kit_hours_total),
            "bom_airframe_mount_kit_grams": _fmt_frac(bom_kit_grams_total),
            "bom_airframe_mount_part_count": len(bom_records),
            "bom_airframe_mount_weekly_bay_hours_baseline": _fmt_frac(
                bom_weekly_hours_total
            ),
            "cad_kit_bay_hours": _fmt_frac(cad_kit_hours_total),
            "cad_kit_r2_slicer_grams": _fmt_frac(cad_kit_grams_total),
            "cad_part_count": len(cad_records),
            "cad_unprinted_count": unprinted_cad_count,
            "cad_weekly_bay_hours_baseline": _fmt_frac(cad_weekly_hours_total),
            "combined_weekly_bay_hours_3_sites_duty_scaled": _fmt_frac(
                duty_scaled_sum_3_sites
            ),
            "combined_weekly_bay_hours_3_sites_envelope": _fmt_frac(
                envelope_sum_3_sites
            ),
            "combined_weekly_bay_hours_baseline_per_site": _fmt_frac(
                combined_weekly_hours_baseline
            ),
            "combined_weekly_nominal_grams_baseline_per_site": _fmt_frac(
                combined_weekly_nominal_g
            ),
            "combined_weekly_with_waste_grams_baseline_per_site": _fmt_frac(
                combined_weekly_with_waste_g
            ),
            "excluded_or_exploratory_site_count": len(excluded_site_entries),
            "rural_florida_modeled_lipo_recharge_kwh_per_week": _fmt_frac(
                rfa_recharge_kwh_per_week
            ),
            "rural_florida_solar_charging_block_kwh_per_week": _fmt_frac(
                rfa_solar_kwh_per_week
            ),
            "total_linked_part_count": len(cad_records) + len(bom_records),
        },
        "zone_id": ZONE_ID,
    }


def _make_drone_capability(
    site_id: str,
    hours_per_week: Decimal,
    status: str,
    source_ref: str,
) -> dict[str, Any]:
    return {
        "capability_id": f"{REPO_NAME}:drone-{site_id}",
        "performer_class": "drone",
        "skills": list(DRONE_SKILLS),
        "site_ids": [site_id],
        "max_safety_class": "S1_supervised_low_risk",
        "hours_per_week": contract.fmt_decimal(hours_per_week),
        "readiness": "R0",
        "status": status,
        "source_ref": source_ref,
    }


def build_operations_contribution(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    settlement_002_path: Path = DEFAULT_SETTLEMENT_002_PATH,
    repo_root: Path | None = ROOT,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build follow-me-drone-agent's canonical ``operations-contribution/2`` object."""
    scenario, scenario_sha = load_scenario_v4(
        scenario_path, verify_pin=verify_scenario_pin
    )
    coupling = build_spares_fab_coupling(
        scenario_path=scenario_path,
        cad_dir=cad_dir,
        readiness_path=readiness_path,
        catalog_path=catalog_path,
        settlement_002_path=settlement_002_path,
        verify_scenario_pin=verify_scenario_pin,
    )
    s2_weekly = _extract_settlement_002_drone_weekly_hours(settlement_002_path)
    for required_s2_site in ("earth-subsurface", "sky-island", "mars-subsurface"):
        if required_s2_site not in s2_weekly:
            raise contract.OperationsError(
                f"missing drone_flight_minutes_per_day for {required_s2_site!r} "
                f"in {settlement_002_path}"
            )

    s2_relref = "examples/settlement-002/contribution.json"
    capabilities = [
        _make_drone_capability(
            "earth-subsurface",
            s2_weekly["earth-subsurface"],
            "derived",
            s2_relref,
        ),
        _make_drone_capability(
            "earth-surface-rural-florida",
            RURAL_FLORIDA_HOURS_PER_WEEK,
            "declared_assumption",
            "examples/farm-screenhouse-yard-survey.gpx",
        ),
        _make_drone_capability(
            "sky-island",
            s2_weekly["sky-island"],
            "derived",
            s2_relref,
        ),
        # Explicit R0 exploratory Mars entry (0 h/week): exterior ~6 mbar thin CO2
        # is out of scope for a 5-inch 4S open-air multirotor without a dedicated
        # low-density rotorcraft redesign. Vacuum, subsea, orbital microgravity,
        # and deep-space-ship sites intentionally have no drone capability entries.
        _make_drone_capability(
            "mars-subsurface",
            MARS_EXPLORATORY_HOURS_PER_WEEK,
            "declared_assumption",
            s2_relref,
        ),
    ]

    binding = coupling["operations_task_binding"]
    active_sites = list(ACTIVE_DRONE_SITES)
    tasks = [
        {
            "task_id": binding["task_id"],
            "title": binding["title"],
            "zone_id": binding["zone_id"],
            "site_ids": list(binding["site_ids"]),
            "required_skills": list(binding["required_skills"]),
            "safety_class": binding["safety_class"],
            "hours_per_week": binding["hours_per_week"],
            "status": binding["status"],
            "source_ref": binding["source_ref"],
            "longevity_hallmarks": [],
        },
        {
            "task_id": f"{REPO_NAME}:battery-and-propeller-maintenance",
            "title": (
                "4S LiPo battery balance-charging, storage inspection, and "
                "5-inch propeller maintenance"
            ),
            "zone_id": ZONE_ID,
            "site_ids": list(active_sites),
            "required_skills": ["machine_maintenance"],
            "safety_class": "S2_human_in_loop",
            "hours_per_week": contract.fmt_decimal(BATTERY_PROP_MAINT_HOURS_PER_WEEK),
            "status": "declared_assumption",
            "source_ref": "bom/catalog.json",
            "longevity_hallmarks": [],
        },
        {
            "task_id": f"{REPO_NAME}:preflight-airframe-sensor-checks",
            "title": (
                "Pre-flight airframe, companion GNSS/camera sensor, and "
                "kill-switch checks"
            ),
            "zone_id": ZONE_ID,
            "site_ids": list(active_sites),
            "required_skills": ["instrument_operation"],
            "safety_class": "S1_supervised_low_risk",
            "hours_per_week": contract.fmt_decimal(PREFLIGHT_CHECKS_HOURS_PER_WEEK),
            "status": "declared_assumption",
            "source_ref": "docs/safety.md",
            "longevity_hallmarks": [],
        },
        {
            "task_id": f"{REPO_NAME}:surface-perimeter-spot-inspection",
            "title": (
                "Supervised surface perimeter, solar-array, and yard aerial "
                "spot-inspection"
            ),
            "zone_id": ZONE_ID,
            "site_ids": list(active_sites),
            "required_skills": ["aerial_spot_inspection"],
            "safety_class": "S1_supervised_low_risk",
            "hours_per_week": contract.fmt_decimal(
                PERIMETER_SPOT_INSPECTION_HOURS_PER_WEEK
            ),
            "status": "declared_assumption",
            "source_ref": "examples/farm-screenhouse-yard-survey.gpx",
            "longevity_hallmarks": [],
        },
    ]

    contribution = contract.canonicalize_contribution(
        {
            "schema": contract.CONTRIBUTION_SCHEMA,
            "scenario_id": scenario["scenario_id"],
            "scenario_sha256": scenario_sha,
            "repo": REPO_NAME,
            "zone_id": ZONE_ID,
            "generated_by": DEFAULT_CONTRIBUTION_GENERATED_BY,
            "disclaimer": CONTRIBUTION_DISCLAIMER,
            "tasks": tasks,
            "capabilities": capabilities,
            "longevity_links": [],
            "longevity_note": LONGEVITY_NOTE,
            "gates": list(GATES),
            "dependencies": [dict(dep) for dep in DEPENDENCIES],
        }
    )

    errors = contract.validate_contribution(
        contribution, scenario, scenario_sha, repo_root=repo_root
    )
    if errors:
        raise contract.OperationsError(
            "built invalid settlement-004 contribution: " + "; ".join(errors)
        )
    return contribution


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise contract.OperationsError(f"refusing to write through symlink path: {path}")


def _emit_payload(payload: bytes, out: Path | None, print_json: bool) -> None:
    if out is not None:
        _check_safe_output_path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(payload)
        if print_json:
            sys.stdout.write(payload.decode("utf-8"))
        else:
            print(
                f"Wrote {out} ({len(payload)} bytes, "
                f"sha256={contract.sha256_bytes(payload)})"
            )
    else:
        sys.stdout.write(payload.decode("utf-8"))


def _cmd_emit_spares_coupling(args: argparse.Namespace) -> int:
    try:
        coupling = build_spares_fab_coupling(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            catalog_path=args.catalog,
            settlement_002_path=args.settlement_002,
        )
        payload = contract.canonical_json_bytes(coupling)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_004 emit-spares-coupling: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit_settlement_004(args: argparse.Namespace) -> int:
    try:
        contribution = build_operations_contribution(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            catalog_path=args.catalog,
            settlement_002_path=args.settlement_002,
            repo_root=args.repo_root,
        )
        payload = contract.canonical_json_bytes(contribution)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_004 emit-settlement-004: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        verify_vendored_contract_pin()
        scenario, scenario_sha = load_scenario_v4(args.scenario, verify_pin=True)

        expected_spares = contract.canonical_json_bytes(
            build_spares_fab_coupling(
                scenario_path=args.scenario,
                cad_dir=args.cad_dir,
                readiness_path=args.readiness,
                catalog_path=args.catalog,
                settlement_002_path=args.settlement_002,
            )
        )
        _, actual_spares = contract.load_strict_json(args.spares_file)
        if actual_spares != expected_spares:
            raise contract.OperationsError(
                f"{args.spares_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_spares)}, "
                f"expected sha256={contract.sha256_bytes(expected_spares)})"
            )

        expected_contrib = contract.canonical_json_bytes(
            build_operations_contribution(
                scenario_path=args.scenario,
                cad_dir=args.cad_dir,
                readiness_path=args.readiness,
                catalog_path=args.catalog,
                settlement_002_path=args.settlement_002,
                repo_root=args.repo_root,
            )
        )
        committed_obj, actual_contrib = contract.load_strict_json(args.contribution_file)
        if actual_contrib != expected_contrib:
            raise contract.OperationsError(
                f"{args.contribution_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_contrib)}, "
                f"expected sha256={contract.sha256_bytes(expected_contrib)})"
            )

        errors = contract.validate_contribution(
            committed_obj, scenario, scenario_sha, repo_root=args.repo_root
        )
        if errors:
            raise contract.OperationsError("; ".join(errors))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_004 check: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.spares_file} ({len(expected_spares)} bytes, "
        f"sha256={contract.sha256_bytes(expected_spares)}) and "
        f"{args.contribution_file} ({len(expected_contrib)} bytes, "
        f"sha256={contract.sha256_bytes(expected_contrib)}) match deterministic "
        "settlement-004 output"
    )
    return 0


def _add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-004 scenario.json.",
    )
    parser.add_argument(
        "--cad-dir",
        type=Path,
        default=DEFAULT_CAD_DIR,
        help="Path to cad/ directory containing parts.json and .scad sources.",
    )
    parser.add_argument(
        "--readiness",
        type=Path,
        default=DEFAULT_READINESS_PATH,
        help="Path to fabrication/readiness.json (R2 PrusaSlicer estimates).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    parser.add_argument(
        "--settlement-002",
        type=Path,
        default=DEFAULT_SETTLEMENT_002_PATH,
        help="Path to settlement-002 contribution.json for derived flight hours.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the settlement-004 operations and spares-coupling CLI parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Emit and verify follow-me-drone-agent's synthetic settlement-004 "
            "spares-fabrication coupling and operations-contribution/2 JSON."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_spares = sub.add_parser(
        "emit-spares-coupling",
        help="Emit canonical follow-me-drone-spares-fab-coupling/1 JSON.",
    )
    _add_common_input_args(p_spares)
    p_spares.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output spares-fab-coupling JSON path (omit to print JSON to stdout).",
    )
    p_spares.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_spares.set_defaults(func=_cmd_emit_spares_coupling)

    p_emit = sub.add_parser(
        "emit-settlement-004",
        help="Emit canonical operations-contribution/2 JSON for settlement-004.",
    )
    _add_common_input_args(p_emit)
    p_emit.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="Repository root used to verify source_ref paths.",
    )
    p_emit.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output contribution JSON path (omit to print JSON to stdout).",
    )
    p_emit.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_emit.set_defaults(func=_cmd_emit_settlement_004)

    p_check = sub.add_parser(
        "check",
        help=(
            "Verify committed settlement-004 spares coupling and operations "
            "contribution match deterministic emitter output and pass validation."
        ),
    )
    _add_common_input_args(p_check)
    p_check.add_argument(
        "--spares-file",
        type=Path,
        default=DEFAULT_SPARES_COUPLING_PATH,
        help=(
            "Spares coupling JSON path to check "
            "(default: examples/settlement-004/spares-fab-coupling.json)."
        ),
    )
    p_check.add_argument(
        "--contribution-file",
        type=Path,
        default=DEFAULT_CONTRIBUTION_PATH,
        help=(
            "Operations contribution JSON path to check "
            "(default: examples/settlement-004/operations-contribution.json)."
        ),
    )
    p_check.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="Repository root used to verify source_ref paths.",
    )
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

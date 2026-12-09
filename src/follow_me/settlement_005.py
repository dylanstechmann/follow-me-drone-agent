"""Synthetic settlement-005 Operations & Longevity emitter, spares/solar coupling v2,
owner-ready blank R3 calibration worksheets, and deterministic verifier.

AI-assisted personal hobby and learning module. All drone performer capacities,
spare-printing schedules, one-time 4-part CAD commissioning kit hours, midday
solar charging couplings, blank R3 benchtop measurement intake templates, and
weekly maintenance/pre-flight/spot-inspection task hours are synthetic and
illustrative simulation/R0 concepts only (agent-run; no owner review is
recorded). No flight code, autopilot adapter, PX4/ArduPilot SITL validation,
bench thrust-stand power measurement, or flying hardware exists; nothing has
flown, all printable CAD parts remain ``status: "unprinted"`` (R2 PrusaSlicer
estimates only under an assumed generic printer profile; ``r3_printed=false``,
``r4_tested=false``, ``r5_released=false``, ``owner_measurement_pending=true``),
and no autonomous outdoor flight, real-flight safety, regulatory approval,
fabrication, or hardware readiness is claimed. ``BG-001..015`` remain
UNRESOLVED, ``sustainability`` remains ``not_assessed``,
``physical_flight_ready`` remains ``false``, ``habitability_assessed`` remains
``false``, and ``deep-space-ship`` is explicitly excluded from atmospheric
flight and multirotor scope (vacuum exterior and closed pressurized
microgravity cabin).

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-spares-coupling-v2 --out examples/settlement-005/spares-fab-coupling-v2.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-r3-worksheets --out examples/settlement-005/r3-calibration-worksheets.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-settlement-005 --out examples/settlement-005/operations-contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_005 check
"""

from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
from pathlib import Path
import sys
from typing import Any

from follow_me import bom
from follow_me import fabrication as fab
from follow_me import parts as parts_mod
from follow_me import settlement_005_contract as contract

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

SPARES_COUPLING_V2_SCHEMA = "follow-me-drone-spares-fab-coupling/2"
R3_WORKSHEETS_SCHEMA = "follow-me-drone-r3-calibration-worksheets/1"

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-005" / "scenario.json"
DEFAULT_SETTLEMENT_002_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_CAD_DIR = ROOT / "cad"
DEFAULT_READINESS_PATH = ROOT / "fabrication" / "readiness.json"
DEFAULT_MEASUREMENT_TEMPLATE_PATH = ROOT / "fabrication" / "measurement-template.json"
DEFAULT_PRINTER_PROFILE_PATH = ROOT / "fabrication" / "printer-profile.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"
DEFAULT_SPARES_COUPLING_PATH = (
    ROOT / "examples" / "settlement-005" / "spares-fab-coupling-v2.json"
)
DEFAULT_R3_WORKSHEETS_PATH = (
    ROOT / "examples" / "settlement-005" / "r3-calibration-worksheets.json"
)
DEFAULT_CONTRIBUTION_PATH = (
    ROOT / "examples" / "settlement-005" / "operations-contribution.json"
)
VENDORED_CONTRACT_PATH = Path(__file__).resolve().parent / "settlement_005_contract.py"

EXPECTED_SCENARIO_BYTES = 15581
EXPECTED_SCENARIO_SHA256 = (
    "0be359efe13d7fd471f9e825d8a384507638dda0080895e984ff94ad61611217"
)
EXPECTED_CONTRACT_BYTES = 66976
EXPECTED_CONTRACT_SHA256 = (
    "e7835fac2ac0c7d4af753f0c92c229546ca0ee2c5e6a015a1b4ac8db3dfd5607"
)

DEFAULT_SPARES_V2_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-spares-coupling-v2 "
    "--out examples/settlement-005/spares-fab-coupling-v2.json"
)
DEFAULT_R3_WORKSHEETS_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-r3-worksheets "
    "--out examples/settlement-005/r3-calibration-worksheets.json"
)
DEFAULT_CONTRIBUTION_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-settlement-005 "
    "--out examples/settlement-005/operations-contribution.json"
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
OCE_COMMISSIONING_JOB_ID = "DRONE-PRINTABLE-SPARES-KIT"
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

# Printable parts linkage in recommended physical build/gate order matching cad/parts.json:
# 4 OpenSCAD cad/parts.json parts + 3 unmodeled bom/catalog.json airframe/mount items.
CAD_PART_SPECS: tuple[tuple[str, str, int], ...] = (
    ("flex_test_bars", "material_spool_flexural_qualification", 12),
    ("fit_gauge", "bench_fastener_clearance_qualification", 12),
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

SPARES_V2_DISCLAIMER = (
    "AI-assisted personal hobby and learning spares-fabrication and solar-charging "
    "coupling v2 artifact for follow-me-drone-agent (settlement-005, zone: drone-ops). "
    "Explicitly reconciles the OCE WO-DRN-001 (3.5 h/wk) recurring steady-state "
    "spares schedule (3.019618 h/wk envelope with 0.480382 h/wk headroom; duty-scaled "
    "3.019618 Earth / 2.588244 Florida / 1.509809 Sky) SEPARATELY from the one-time "
    "4-part CAD commissioning kit (5.569722 h pure print + 4x0.25 = 1 h setup = "
    "6.569722 h/kit), alongside rural-florida-agriculture's midday drone-pad solar "
    "charging block (11:30-12:30, 1 kW, 6 kWh/wk reserved; 1.504376 kWh/wk = "
    "0.250729 kWh/operating-day = 25.0729% modeled utilization). All quantities are "
    "synthetic and illustrative R0/R2 planning estimates only (agent-run; no owner "
    "review is recorded). Nothing has flown; all four OpenSCAD parts in "
    "cad/parts.json remain status: unprinted (r3_printed=false, r4_tested=false, "
    "r5_released=false, owner_measurement_pending=true; R2 PrusaSlicer estimates only "
    "under assumed profile generic-fdm-220-0.4mm), and all three bom/catalog.json "
    "printed airframe/mount items remain unmodeled and unprinted. BG-001..015 remain "
    "UNRESOLVED, sustainability remains not_assessed, physical_flight_ready remains "
    "false, habitability_assessed remains false, and deep-space-ship is explicitly "
    "excluded from atmospheric flight and multirotor scope (vacuum exterior and closed "
    "pressurized microgravity cabin). No flight, safety, regulatory, fabrication, or "
    "hardware readiness is claimed."
)

R3_WORKSHEETS_DISCLAIMER = (
    "AI-assisted personal hobby and learning owner-ready, non-authorizing blank R3 "
    "benchtop measurement intake worksheets for follow-me-drone-agent (settlement-005, "
    "zone: drone-ops). Templates match fabrication/measurement-template.json "
    "(follow-me-drone-agent/print-measurement/1) for all four OpenSCAD calibration and "
    "fixture parts (flex_test_bars, fit_gauge, thrust_stand, tag_enclosure) and stay "
    "strictly r3_printed=false, r4_tested=false, r5_released=false, and "
    "owner_measurement_pending=true with measured_grams=null and measured_minutes=null. "
    "No physical prints or benchtop measurements exist, nothing has flown, none of "
    "these parts is a flight part, and R5 (Released) can never be set by any tool, "
    "agent, or measurement file. Never record personal names, email addresses, or "
    "phone numbers (use roles only). BG-001..015 remain UNRESOLVED, sustainability "
    "remains not_assessed, physical_flight_ready remains false, habitability_assessed "
    "remains false, and no fabrication or flight authorization is claimed."
)

CONTRIBUTION_DISCLAIMER = (
    "AI-assisted personal hobby and learning operations contribution for "
    "follow-me-drone-agent (settlement-005, 14-repo active portfolio, zone: drone-ops). "
    "All drone performer capacities, recurring airframe/mount spare-printing hours "
    "derived from examples/settlement-005/spares-fab-coupling-v2.json, blank R3 "
    "calibration intake worksheets in examples/settlement-005/r3-calibration-worksheets.json, "
    "and maintenance, pre-flight, and spot-inspection task hours are synthetic and "
    "illustrative simulation/R0 concepts only (agent-run; no owner review is recorded). "
    "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, bench "
    "thrust-stand power measurement, or flying hardware exists; nothing has flown, all "
    "printable CAD and BOM parts remain unprinted (r3_printed=false, "
    "owner_measurement_pending=true), and no autonomous outdoor flight, safety, "
    "regulatory, fabrication, or hardware readiness is claimed. BG-001..015 remain "
    "UNRESOLVED, sustainability remains not_assessed, physical_flight_ready remains "
    "false, habitability_assessed remains false, and deep-space-ship is explicitly "
    "excluded from atmospheric flight, multirotor capabilities, and drone spare-printing "
    "tasks (vacuum exterior and closed pressurized microgravity cabin)."
)

LONGEVITY_NOTE = (
    "follow-me-drone-agent models synthetic follow-control, offline "
    "survey-replay bookkeeping, BOM/cost analysis, and unprinted "
    "OpenSCAD/airframe spare-printing, blank R3 benchtop measurement intake, "
    "and charging planning for aerial drone operations rather than biological "
    "aging hallmarks directly; longevity evidence links with evidence_depth "
    "grades and owner_review_status annotations are authored in the active "
    "bio-lab, gene-editing-evidence, medical-research, "
    "neonatal-support-research, and training-center repositories."
)

EXCLUDED_AND_EXPLORATORY_SITE_NOTES: tuple[tuple[str, str, str], ...] = (
    (
        "deep-space-ship",
        "excluded_out_of_scope",
        (
            "Retained as comparative_transit_ledger in settlement-005 via frozen "
            "5/5 physical ledgers (physical_flight_ready=false, "
            "habitability_assessed=false), and explicitly excluded from "
            "follow-me-drone-agent atmospheric flight, multirotor capabilities, "
            "commissioning kits, and spare printing: vacuum exterior provides "
            "zero aerodynamic lift and the closed pressurized microgravity cabin "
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
            "capabilities, zero commissioning kit hours, and zero spare-print hours."
        ),
    ),
    (
        "mars-subsurface",
        "r0_exploratory_zero_hours",
        (
            "Carries an explicit 0 h/week R0 exploratory drone capability entry "
            "in operations-contribution.json: exterior ~6 mbar thin CO2 "
            "atmosphere is out of scope for a 5-inch 4S multirotor without a "
            "dedicated low-density rotorcraft redesign; zero active commissioning "
            "kit or spare-print hours scheduled."
        ),
    ),
    (
        "moon-subsurface",
        "excluded_out_of_scope",
        (
            "External lunar vacuum provides zero aerodynamic lift and the "
            "small pressurized lunar cabin is unsuitable for open-prop "
            "multirotors; zero drone capabilities, zero commissioning kit hours, "
            "and zero spare-print hours."
        ),
    ),
    (
        "orbital-station",
        "excluded_out_of_scope",
        (
            "Pressurized microgravity cabin (0.0 g) is incompatible with an "
            "exposed-prop 4S multirotor without a ducted Astrobee-style 6-DOF "
            "free-flyer redesign; zero drone capabilities, zero commissioning "
            "kit hours, and zero spare-print hours."
        ),
    ),
    (
        "satellite-platform",
        "excluded_out_of_scope",
        (
            "Uncrewed/tended external vacuum and microgravity platform with no "
            "aerodynamic flight volume; zero drone capabilities, zero "
            "commissioning kit hours, and zero spare-print hours."
        ),
    ),
)

GATES: tuple[str, ...] = (
    (
        "Owner review and approval of synthetic settlement-005 operations "
        "contribution, spares-fabrication coupling v2 (separating recurring "
        "WO-DRN-001 replenishment from one-time 4-part CAD commissioning kits), "
        "blank R3 calibration worksheets, midday solar charging coupling, and "
        "weekly task estimates pending (AI-assisted personal hobby and learning "
        "prototype; no owner review recorded)."
    ),
    (
        "BG-001..015 remain UNRESOLVED (human authority required), "
        "sustainability remains not_assessed across all 9 settlement-005 sites, "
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
        "r5_released=false, owner_measurement_pending=true; blank owner intake "
        "worksheets in examples/settlement-005/r3-calibration-worksheets.json "
        "surface the 2 catalog mass discrepancies on thrust_stand and "
        "tag_enclosure plus the tag_enclosure lid_lip_thickness 1.2 mm < 1.35 mm "
        "advisory), and the three bom/catalog.json printed airframe/mount items "
        "remain unmodeled and unprinted."
    ),
    (
        "Physical environment boundaries remain enforced: vacuum sites "
        "(moon-subsurface, satellite-platform), subsea earth-underwater, "
        "microgravity orbital-station, and comparative_transit_ledger "
        "deep-space-ship (vacuum exterior / enclosed pressurized microgravity "
        "cabin) are excluded from atmospheric flight, multirotor drone "
        "capabilities, commissioning kits, and spare-printing tasks; "
        "mars-subsurface carries an explicit 0 h/week R0 exploratory entry "
        "pending a thin-CO2 rotorcraft redesign."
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
            "Hosts the canonical settlement-005 scenario contract, validator, "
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
            "spares reconciled cleanly via "
            "examples/settlement-005/spares-fab-coupling-v2.json."
        ),
    },
    {
        "on_repo": "rural-florida-agriculture",
        "reason": (
            "Primary terrestrial field-site (earth-surface-rural-florida) "
            "consumer of supervised aerial sorties and host of the midday "
            "dry-yard-drone-pad solar charging block (11:30-12:30, 1 kW, "
            "6 kWh/wk on yard-charger-3-drone-dock) coupled via "
            "examples/settlement-005/spares-fab-coupling-v2.json."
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

HOLE_GAUGE_DEPENDENCIES: dict[str, dict[str, Any]] = {
    "flex_test_bars": {
        "role": "material_baseline",
        "consumes_fit_gauge_suggestions": False,
        "produces_fit_gauge_suggestions": False,
        "note": (
            "Print first to verify layer adhesion and flexural break behavior "
            "for the chosen filament spool before trusting any printed fixture."
        ),
    },
    "fit_gauge": {
        "role": "clearance_calibrator",
        "consumes_fit_gauge_suggestions": False,
        "produces_fit_gauge_suggestions": True,
        "unlocks_parameters": [
            {"part_id": "thrust_stand", "parameter": "bolt_d", "source_screw": "M4"},
            {"part_id": "thrust_stand", "parameter": "motor_screw_d", "source_screw": "M3"},
            {"part_id": "tag_enclosure", "parameter": "fit", "source_screw": "M3"},
            {"part_id": "tag_enclosure", "parameter": "screw_pilot", "source_screw": "M2"},
        ],
        "note": (
            "Record M2, M2.5, M3, and M4 sliding-fit clearances in "
            "fabrication/measurements/fit_gauge.json to unlock non-automatic "
            "hole-size suggestions for thrust_stand and tag_enclosure."
        ),
    },
    "thrust_stand": {
        "role": "bench_fixture",
        "consumes_fit_gauge_suggestions": True,
        "produces_fit_gauge_suggestions": False,
        "suggested_parameters_from_fit_gauge": ["bolt_d", "motor_screw_d"],
        "note": (
            "Print fit_gauge first; follow_me.fabrication emits non-automatic "
            "bolt_d (M4) and motor_screw_d (M3) Customizer suggestions once "
            "fit_gauge.json is recorded."
        ),
    },
    "tag_enclosure": {
        "role": "companion_enclosure_fixture",
        "consumes_fit_gauge_suggestions": True,
        "produces_fit_gauge_suggestions": False,
        "suggested_parameters_from_fit_gauge": ["fit", "screw_pilot"],
        "note": (
            "Print fit_gauge first; follow_me.fabrication emits non-automatic "
            "fit (M3 clearance) and M2 screw_pilot suggestions once "
            "fit_gauge.json is recorded."
        ),
    },
}


def _fmt_frac(value: Fraction) -> str:
    """Format an exact ``Fraction`` to canonical <=6 dp string via ``ROUND_HALF_EVEN``."""
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    return contract.fmt_decimal(dec)


def _fmt_pct_4dp(ratio: Fraction) -> str:
    """Format an exact ratio ``[0, 1]`` as a <=4 dp percentage string (``ROUND_HALF_EVEN``)."""
    pct = (Decimal(ratio.numerator * 100) / Decimal(ratio.denominator)).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_EVEN
    )
    return contract.fmt_decimal(pct)


def verify_vendored_contract_pin(path: Path = VENDORED_CONTRACT_PATH) -> str:
    """Verify the byte length and SHA-256 digest of vendored ``settlement_005_contract.py``."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if len(raw) != EXPECTED_CONTRACT_BYTES:
        raise contract.ContractError(
            f"{path}: vendored contract byte-length mismatch "
            f"(expected {EXPECTED_CONTRACT_BYTES}, got {len(raw)})"
        )
    if actual_sha != EXPECTED_CONTRACT_SHA256:
        raise contract.ContractError(
            f"{path}: vendored contract SHA-256 mismatch "
            f"(expected {EXPECTED_CONTRACT_SHA256}, got {actual_sha})"
        )
    return actual_sha


def load_scenario_v5(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify the vendored settlement-005 scenario."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if verify_pin:
        if len(raw) != EXPECTED_SCENARIO_BYTES:
            raise contract.ContractError(
                f"{path}: byte-length mismatch (expected {EXPECTED_SCENARIO_BYTES}, "
                f"got {len(raw)})"
            )
        if actual_sha != EXPECTED_SCENARIO_SHA256:
            raise contract.ContractError(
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
        raise contract.ContractError(
            f"expected settlement-contribution/2 object at {settlement_002_path}"
        )
    if obj.get("repo") != REPO_NAME:
        raise contract.ContractError(
            f"expected repo {REPO_NAME!r} in {settlement_002_path}, got {obj.get('repo')!r}"
        )
    profiles = obj.get("site_profiles")
    if not isinstance(profiles, list):
        raise contract.ContractError(f"{settlement_002_path}: missing site_profiles list")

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


def _load_readiness_by_part_id(
    readiness_path: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Load ``fabrication/readiness.json`` strictly and index part records by ``id``."""
    obj, _ = contract.load_strict_json(readiness_path)
    if not isinstance(obj, dict) or obj.get("schema") != fab.READINESS_SCHEMA:
        raise contract.ContractError(
            f"expected {fab.READINESS_SCHEMA} at {readiness_path}"
        )
    parts_list = obj.get("parts")
    if not isinstance(parts_list, list):
        raise contract.ContractError(f"{readiness_path}: missing parts list")
    by_id: dict[str, dict[str, Any]] = {}
    for entry in parts_list:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            by_id[entry["id"]] = entry
    return by_id, obj


def _load_measurement_template(template_path: Path) -> dict[str, Any]:
    """Load ``fabrication/measurement-template.json`` strictly and verify blank R3 invariants."""
    obj, _ = contract.load_strict_json(template_path)
    if not isinstance(obj, dict) or obj.get("schema") != fab.MEASUREMENT_SCHEMA:
        raise contract.ContractError(
            f"expected {fab.MEASUREMENT_SCHEMA} at {template_path}"
        )
    printed = obj.get("printed")
    test_block = obj.get("test")
    if not isinstance(printed, dict) or not isinstance(test_block, dict):
        raise contract.ContractError(
            f"{template_path}: template missing printed or test object"
        )
    if printed.get("measured_grams") is not None or printed.get("measured_minutes") is not None:
        raise contract.ContractError(
            f"{template_path}: blank template must keep measured_grams and measured_minutes null"
        )
    if test_block.get("completed") is not False:
        raise contract.ContractError(
            f"{template_path}: blank template must keep test.completed=false"
        )
    return obj


def _extract_bom_filament_grams(item: bom.Item) -> tuple[Fraction, Fraction, str]:
    """Return ``(nominal_grams, waste_high, material_key)`` for a printed BOM catalog item."""
    if not isinstance(item.make, dict) or not isinstance(item.make.get("inputs"), dict):
        raise contract.ContractError(
            f"bom/catalog.json item {item.id!r} missing make.inputs"
        )
    filament_inputs = {
        k: Fraction(str(v)) * item.qty
        for k, v in item.make["inputs"].items()
        if k.endswith("_per_kg")
    }
    if len(filament_inputs) != 1:
        raise contract.ContractError(
            f"bom/catalog.json item {item.id!r} expected single filament *_per_kg input, "
            f"got {sorted(filament_inputs)}"
        )
    mat_key, kg_val = next(iter(filament_inputs.items()))
    return kg_val * 1000, Fraction(str(item.make.get("waste_high", 1))), mat_key


def build_spares_fab_coupling_v2(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    settlement_002_path: Path = DEFAULT_SETTLEMENT_002_PATH,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build deterministic ``follow-me-drone-spares-fab-coupling/2`` object.

    Explicitly separates OCE ``WO-DRN-001`` (3.5 h/wk) recurring steady-state
    spares replenishment from the setup-inclusive one-time 4-part CAD
    commissioning kit (5.569722 h print + 1.0 h setup = 6.569722 h/kit), and
    couples rural Florida's midday drone-pad solar charging block (1.504376
    kWh/wk = 0.250729 kWh/operating-day = 25.0729% of the 6 kWh/wk block).
    """
    scenario, scenario_sha = load_scenario_v5(
        scenario_path, verify_pin=verify_scenario_pin
    )
    scenario_sites = {s["site_id"]: s for s in scenario["sites"]}
    for site_id in (*ACTIVE_DRONE_SITES, "mars-subsurface", *EXCLUDED_DRONE_SITES):
        if site_id not in scenario_sites:
            raise contract.ContractError(
                f"scenario {scenario_path} missing expected site {site_id!r}"
            )

    s2_weekly = _extract_settlement_002_drone_weekly_hours(settlement_002_path)
    for required_s2_site in ("earth-subsurface", "sky-island"):
        if required_s2_site not in s2_weekly:
            raise contract.ContractError(
                f"missing drone_flight_minutes_per_day for {required_s2_site!r} "
                f"in {settlement_002_path}"
            )

    catalog = bom.load_catalog(catalog_path)
    loaded_cad_parts = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, readiness_doc = _load_readiness_by_part_id(readiness_path)

    cad_records: list[dict[str, Any]] = []
    commissioning_kit_parts: list[dict[str, Any]] = []
    cad_weekly_print_only_total = Fraction(0)
    cad_weekly_setup_total = Fraction(0)
    cad_weekly_hours_total = Fraction(0)
    cad_weekly_nominal_g_total = Fraction(0)
    cad_weekly_with_waste_g_total = Fraction(0)
    cad_kit_seconds_total = 0
    cad_kit_print_hours_total = Fraction(0)
    cad_kit_setup_hours_total = Fraction(0)
    cad_kit_bay_hours_total = Fraction(0)
    cad_kit_grams_total = Fraction(0)
    unprinted_cad_count = 0

    for seq_idx, (part_id, part_role, cycle_weeks) in enumerate(CAD_PART_SPECS, start=1):
        if part_id not in loaded_cad_parts:
            raise contract.ContractError(
                f"{cad_dir / 'parts.json'}: missing expected part {part_id!r}"
            )
        if part_id not in readiness_by_id:
            raise contract.ContractError(
                f"{readiness_path}: missing expected readiness entry {part_id!r}"
            )
        part = loaded_cad_parts[part_id]
        r_entry = readiness_by_id[part_id]
        slicer = r_entry.get("r2_slicer")
        if not isinstance(slicer, dict):
            raise contract.ContractError(
                f"{readiness_path}: part {part_id!r} missing r2_slicer block"
            )
        if bool(r_entry.get("r3_printed", False)) or bool(r_entry.get("r5_released", False)):
            raise contract.ContractError(
                f"{readiness_path}: part {part_id!r} unexpectedly marked r3_printed or r5_released"
            )
        if part.status == "unprinted":
            unprinted_cad_count += 1

        slicer_seconds = int(slicer["estimated_seconds"])
        slicer_grams = Fraction(str(slicer["estimated_grams"]))
        print_hours = Fraction(slicer_seconds, 3600)
        total_bay_hours = print_hours + SETUP_HOURS_PER_JOB
        weekly_print_hours = print_hours / cycle_weeks
        weekly_setup_hours = SETUP_HOURS_PER_JOB / cycle_weeks
        weekly_bay_hours = total_bay_hours / cycle_weeks
        weekly_nominal_g = slicer_grams / cycle_weeks
        weekly_with_waste_g = weekly_nominal_g * DEFAULT_CAD_WASTE_HIGH

        cad_kit_seconds_total += slicer_seconds
        cad_kit_print_hours_total += print_hours
        cad_kit_setup_hours_total += SETUP_HOURS_PER_JOB
        cad_kit_bay_hours_total += total_bay_hours
        cad_kit_grams_total += slicer_grams
        cad_weekly_print_only_total += weekly_print_hours
        cad_weekly_setup_total += weekly_setup_hours
        cad_weekly_hours_total += weekly_bay_hours
        cad_weekly_nominal_g_total += weekly_nominal_g
        cad_weekly_with_waste_g_total += weekly_with_waste_g

        cat_cmp = r_entry.get("catalog_comparison")
        thin_walls = r_entry.get("thin_walls") or {}
        geom = r_entry.get("geometry") or {}

        cad_records.append(
            {
                "catalog_discrepancy_flagged": bool(
                    isinstance(cat_cmp, dict) and cat_cmp.get("flagged")
                ),
                "catalog_item": part.catalog_item,
                "file": f"cad/{part.file}",
                "id": part.id,
                "layer_mm": contract.fmt_decimal(part.layer_mm),
                "material_card": part.material,
                "material_slicer_assumed": str(slicer["material"]),
                "measured": part.measured is not None,
                "oce_slot_category": OCE_SLOT_CATEGORY,
                "oce_work_order_id": OCE_WORK_ORDER_ID,
                "overhang_flagged": bool(geom.get("overhang_flagged", False)),
                "owner_measurement_pending": True,
                "part_role": part_role,
                "print_hours_per_job": _fmt_frac(print_hours),
                "r2_slicer_assumed_profile_id": str(slicer["assumed_profile_id"]),
                "r2_slicer_grams": _fmt_frac(slicer_grams),
                "r2_slicer_seconds": slicer_seconds,
                "r3_printed": False,
                "r3_worksheet_ref": "examples/settlement-005/r3-calibration-worksheets.json",
                "r4_tested": False,
                "r5_released": False,
                "readiness_level": str(r_entry.get("level", "R0")),
                "recommended_commissioning_order": seq_idx,
                "replenishment_cycle_weeks": cycle_weeks,
                "setup_hours_per_job": _fmt_frac(SETUP_HOURS_PER_JOB),
                "status": part.status,
                "thin_wall_advisory_flagged": bool(thin_walls.get("flagged", False)),
                "timing_source": "fabrication/readiness.json:r2_slicer.estimated_seconds",
                "title": part.title,
                "total_bay_hours_per_job": _fmt_frac(total_bay_hours),
                "waste_high_factor": _fmt_frac(DEFAULT_CAD_WASTE_HIGH),
                "weekly_bay_hours_baseline": _fmt_frac(weekly_bay_hours),
                "weekly_nominal_grams_baseline": _fmt_frac(weekly_nominal_g),
                "weekly_print_only_hours_baseline": _fmt_frac(weekly_print_hours),
                "weekly_setup_hours_baseline": _fmt_frac(weekly_setup_hours),
                "weekly_with_waste_grams_baseline": _fmt_frac(weekly_with_waste_g),
            }
        )

        commissioning_kit_parts.append(
            {
                "file": f"cad/{part.file}",
                "material_slicer_assumed": str(slicer["material"]),
                "owner_measurement_pending": True,
                "part_id": part.id,
                "print_only_hours": _fmt_frac(print_hours),
                "r2_slicer_grams": _fmt_frac(slicer_grams),
                "r2_slicer_seconds": slicer_seconds,
                "r3_printed": False,
                "sequence_order": seq_idx,
                "setup_hours": _fmt_frac(SETUP_HOURS_PER_JOB),
                "setup_inclusive_bay_hours": _fmt_frac(total_bay_hours),
            }
        )

    bom_records: list[dict[str, Any]] = []
    bom_weekly_print_only_total = Fraction(0)
    bom_weekly_setup_total = Fraction(0)
    bom_weekly_hours_total = Fraction(0)
    bom_weekly_nominal_g_total = Fraction(0)
    bom_weekly_with_waste_g_total = Fraction(0)
    bom_kit_print_hours_total = Fraction(0)
    bom_kit_setup_hours_total = Fraction(0)
    bom_kit_bay_hours_total = Fraction(0)
    bom_kit_grams_total = Fraction(0)

    for item_id, part_role, cycle_weeks in BOM_AIRFRAME_MOUNT_SPECS:
        if item_id not in catalog:
            raise contract.ContractError(
                f"{catalog_path}: missing expected printed airframe/mount item {item_id!r}"
            )
        item = catalog[item_id]
        nominal_g, waste_high, mat_key = _extract_bom_filament_grams(item)
        print_hours = nominal_g / UNMODELED_BOM_FDM_RATE_G_PER_HOUR
        total_bay_hours = print_hours + SETUP_HOURS_PER_JOB
        weekly_print_hours = print_hours / cycle_weeks
        weekly_setup_hours = SETUP_HOURS_PER_JOB / cycle_weeks
        weekly_bay_hours = total_bay_hours / cycle_weeks
        weekly_nominal_g = nominal_g / cycle_weeks
        weekly_with_waste_g = weekly_nominal_g * waste_high

        bom_kit_print_hours_total += print_hours
        bom_kit_setup_hours_total += SETUP_HOURS_PER_JOB
        bom_kit_bay_hours_total += total_bay_hours
        bom_kit_grams_total += nominal_g
        bom_weekly_print_only_total += weekly_print_hours
        bom_weekly_setup_total += weekly_setup_hours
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
                "weekly_print_only_hours_baseline": _fmt_frac(weekly_print_hours),
                "weekly_setup_hours_baseline": _fmt_frac(weekly_setup_hours),
                "weekly_with_waste_grams_baseline": _fmt_frac(weekly_with_waste_g),
            }
        )

    combined_weekly_print_only = cad_weekly_print_only_total + bom_weekly_print_only_total
    combined_weekly_setup = cad_weekly_setup_total + bom_weekly_setup_total
    combined_weekly_hours_baseline = cad_weekly_hours_total + bom_weekly_hours_total
    combined_weekly_nominal_g = cad_weekly_nominal_g_total + bom_weekly_nominal_g_total
    combined_weekly_with_waste_g = (
        cad_weekly_with_waste_g_total + bom_weekly_with_waste_g_total
    )
    envelope_headroom_wo_drn_001 = (
        OCE_SLOT_HOURS_PER_WEEK - combined_weekly_hours_baseline
    )
    envelope_util_wo_drn_001 = combined_weekly_hours_baseline / OCE_SLOT_HOURS_PER_WEEK

    # Commissioning kit timing relative to OCE WO-DRN-001 (3.5 h/wk) and 3-site comparative study sums.
    kit_weeks_print_only = cad_kit_print_hours_total / OCE_SLOT_HOURS_PER_WEEK
    kit_weeks_setup_inclusive = cad_kit_bay_hours_total / OCE_SLOT_HOURS_PER_WEEK
    active_site_count = len(ACTIVE_DRONE_SITES)
    kit_3_sites_print_only = cad_kit_print_hours_total * active_site_count
    kit_3_sites_setup = cad_kit_setup_hours_total * active_site_count
    kit_3_sites_bay = cad_kit_bay_hours_total * active_site_count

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
    reconciliation_per_site: list[dict[str, Any]] = []
    duty_scaled_sum_3_sites = Fraction(0)
    envelope_sum_3_sites = Fraction(0)

    for site_id in ACTIVE_DRONE_SITES:
        flight_h = site_flight_hours[site_id]
        duty_scale = flight_h / reference_flight_hours
        duty_scaled_hours = combined_weekly_hours_baseline * duty_scale
        envelope_hours = combined_weekly_hours_baseline
        duty_scaled_headroom = OCE_SLOT_HOURS_PER_WEEK - duty_scaled_hours
        envelope_headroom = OCE_SLOT_HOURS_PER_WEEK - envelope_hours
        duty_scaled_sum_3_sites += duty_scaled_hours
        envelope_sum_3_sites += envelope_hours

        oce_cap_id, oce_cap_hours = OCE_SITE_CAPABILITY_REFS[site_id]
        packs_per_week = int(flight_h * PACKS_PER_FLIGHT_HOUR)
        recharge_kwh_wk = packs_per_week * wall_kwh_per_pack
        fits_slot = (
            envelope_hours <= OCE_SLOT_HOURS_PER_WEEK
            and duty_scaled_hours <= OCE_SLOT_HOURS_PER_WEEK
        )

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
                    duty_scaled_headroom
                ),
                "headroom_within_oce_wo_drn_001_envelope_hours_per_week": _fmt_frac(
                    envelope_headroom
                ),
                "oce_fabrication_bay_capability_id": oce_cap_id,
                "oce_fabrication_bay_capacity_hours_per_week": oce_cap_hours,
                "oce_slot_budget_hours_per_week": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
                "oce_slot_category": OCE_SLOT_CATEGORY,
                "oce_work_order_id": OCE_WORK_ORDER_ID,
                "one_time_cad_commissioning_kit_print_only_hours": _fmt_frac(
                    cad_kit_print_hours_total
                ),
                "one_time_cad_commissioning_kit_setup_hours": _fmt_frac(
                    cad_kit_setup_hours_total
                ),
                "one_time_cad_commissioning_kit_setup_inclusive_bay_hours": _fmt_frac(
                    cad_kit_bay_hours_total
                ),
                "site_id": site_id,
                "site_tier": scenario_sites[site_id]["tier"],
                "solar_charging_coupling_applicable": (
                    site_id == "earth-surface-rural-florida"
                ),
                "within_oce_wo_drn_001_slot": fits_slot,
            }
        )

        reconciliation_per_site.append(
            {
                "drone_flight_hours_per_week": _fmt_frac(flight_h),
                "duty_scale_vs_earth_subsurface": _fmt_frac(duty_scale),
                "duty_scaled_headroom_hours_per_week": _fmt_frac(duty_scaled_headroom),
                "duty_scaled_hours_per_week": _fmt_frac(duty_scaled_hours),
                "envelope_headroom_hours_per_week": _fmt_frac(envelope_headroom),
                "envelope_hours_per_week": _fmt_frac(envelope_hours),
                "fits_within_wo_drn_001_slot": fits_slot,
                "oce_fabrication_bay_capability_id": oce_cap_id,
                "oce_fabrication_bay_capacity_hours_per_week": oce_cap_hours,
                "site_id": site_id,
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
            "one_time_cad_commissioning_kit_bay_hours": "0",
            "reason": reason,
            "site_id": site_id,
            "site_tier": scenario_sites[site_id]["tier"],
            "spare_print_hours_per_week": "0",
        }
        for site_id, handling, reason in EXCLUDED_AND_EXPLORATORY_SITE_NOTES
    ]

    result = {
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
                "bench qualification fixtures flex_test_bars/fit_gauge/thrust_stand, "
                "8 wk for tag_enclosure and frame_printed_petg, 4 wk for high-wear "
                "guard_printed_set and cam_mount_printed) are synthetic illustrative "
                "R0 planning placeholders. The one-time 4-part CAD commissioning kit "
                "(5.569722 h pure print + 4x0.25 = 1 h setup = 6.569722 h/kit) is "
                "reconciled separately from the recurring weekly schedule so OCE "
                "Phase 4 can consume both streams with zero double-counting."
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
        "disclaimer": SPARES_V2_DISCLAIMER,
        "excluded_and_exploratory_sites": excluded_site_entries,
        "gates": list(GATES),
        "generated_by": DEFAULT_SPARES_V2_GENERATED_BY,
        "habitability_assessed": False,
        "hardware_readiness": "R0",
        "horizon": "week",
        "measured_hardware_mass_or_time": False,
        "nothing_has_flown": True,
        "oce_fabrication_bay_target": {
            "commissioning_job_id": OCE_COMMISSIONING_JOB_ID,
            "nominal_oce_slot_hours_per_day": _fmt_frac(OCE_SLOT_HOURS_PER_DAY),
            "nominal_oce_slot_hours_per_week": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
            "note": (
                "Cross-repo contract reference to open-construction-equipment's "
                "BAY-FAB-01 WO-DRN-001 slot (part_family: drone_airframe_and_mount_spares, "
                "0.5 h/day = 3.5 h/week) and one-time commissioning job "
                "DRONE-PRINTABLE-SPARES-KIT. follow_me.settlement_005 runs strictly "
                "on local repository files and does not read sibling repository "
                "paths at runtime."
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
                "Conservative per-site steady-state recurring spare-print envelope "
                "(3.019618 h/wk = 0.613368 h/wk across 4 unprinted cad/parts.json "
                "R2-sliced parts + 2.40625 h/wk across 3 unprinted bom/catalog.json "
                "airframe/mount parts; 2.769618 h/wk print + 0.25 h/wk setup) "
                "applied to the 3 active atmospheric sites in "
                "examples/settlement-005/operations-contribution.json; fits inside "
                "OCE's 3.5 h/wk WO-DRN-001 drone_airframe_and_mount_spares slot "
                "(0.480382 h/wk headroom). One-time 4-part CAD commissioning kit "
                "hours (5.569722 h print + 1 h setup = 6.569722 h/kit) are tracked "
                "separately in wo_drn_001_reconciliation.one_time_cad_commissioning_kit "
                "and are never summed into this weekly recurring task."
            ),
            "hours_per_week": _fmt_frac(combined_weekly_hours_baseline),
            "required_skills": ["additive_fabrication"],
            "safety_class": "S1_supervised_low_risk",
            "site_ids": list(ACTIVE_DRONE_SITES),
            "source_ref": "examples/settlement-005/spares-fab-coupling-v2.json",
            "status": "derived",
            "task_id": SPARES_TASK_ID,
            "title": SPARES_TASK_TITLE,
            "zone_id": ZONE_ID,
        },
        "owner_measurement_pending": True,
        "physical_flight_ready": False,
        "physical_operation_authorized": False,
        "r3_printed": False,
        "r3_worksheets_ref": "examples/settlement-005/r3-calibration-worksheets.json",
        "r4_tested": False,
        "r5_released": False,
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
            "counterpart_coupling_refs": [
                "rural-florida-agriculture/examples/settlement-003/weekly-operations-calendar.json",
                "rural-florida-agriculture/examples/settlement-004/solar-microgrid-coupling.json",
            ],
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
            "solar_block_utilization_percent": _fmt_pct_4dp(rfa_solar_util_fraction),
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
        "schema": SPARES_COUPLING_V2_SCHEMA,
        "sources": [
            "examples/settlement-005/scenario.json",
            "cad/parts.json",
            "cad/flex_test_bars.scad",
            "cad/fit_gauge.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "fabrication/readiness.json",
            "fabrication/printer-profile.json",
            "bom/catalog.json",
            "examples/settlement-002/contribution.json",
            "docs/3d-printing.md",
            "docs/fabrication-readiness.md",
            "docs/safety.md",
        ],
        "sustainability": "not_assessed",
        "synthetic": True,
        "totals": {
            "active_atmospheric_site_count": active_site_count,
            "bom_airframe_mount_kit_bay_hours": _fmt_frac(bom_kit_bay_hours_total),
            "bom_airframe_mount_kit_grams": _fmt_frac(bom_kit_grams_total),
            "bom_airframe_mount_kit_print_only_hours": _fmt_frac(
                bom_kit_print_hours_total
            ),
            "bom_airframe_mount_kit_setup_hours": _fmt_frac(bom_kit_setup_hours_total),
            "bom_airframe_mount_part_count": len(bom_records),
            "bom_airframe_mount_weekly_bay_hours_baseline": _fmt_frac(
                bom_weekly_hours_total
            ),
            "bom_airframe_mount_weekly_print_only_hours_baseline": _fmt_frac(
                bom_weekly_print_only_total
            ),
            "bom_airframe_mount_weekly_setup_hours_baseline": _fmt_frac(
                bom_weekly_setup_total
            ),
            "cad_commissioning_kit_3_sites_print_only_hours": _fmt_frac(
                kit_3_sites_print_only
            ),
            "cad_commissioning_kit_3_sites_setup_hours": _fmt_frac(kit_3_sites_setup),
            "cad_commissioning_kit_3_sites_setup_inclusive_bay_hours": _fmt_frac(
                kit_3_sites_bay
            ),
            "cad_commissioning_kit_print_only_hours": _fmt_frac(
                cad_kit_print_hours_total
            ),
            "cad_commissioning_kit_print_only_seconds": cad_kit_seconds_total,
            "cad_commissioning_kit_r2_slicer_grams": _fmt_frac(cad_kit_grams_total),
            "cad_commissioning_kit_setup_hours": _fmt_frac(cad_kit_setup_hours_total),
            "cad_commissioning_kit_setup_inclusive_bay_hours": _fmt_frac(
                cad_kit_bay_hours_total
            ),
            "cad_kit_bay_hours": _fmt_frac(cad_kit_bay_hours_total),
            "cad_kit_r2_slicer_grams": _fmt_frac(cad_kit_grams_total),
            "cad_part_count": len(cad_records),
            "cad_unprinted_count": unprinted_cad_count,
            "cad_weekly_bay_hours_baseline": _fmt_frac(cad_weekly_hours_total),
            "cad_weekly_print_only_hours_baseline": _fmt_frac(
                cad_weekly_print_only_total
            ),
            "cad_weekly_setup_hours_baseline": _fmt_frac(cad_weekly_setup_total),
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
            "combined_weekly_print_only_hours_baseline_per_site": _fmt_frac(
                combined_weekly_print_only
            ),
            "combined_weekly_setup_hours_baseline_per_site": _fmt_frac(
                combined_weekly_setup
            ),
            "combined_weekly_with_waste_grams_baseline_per_site": _fmt_frac(
                combined_weekly_with_waste_g
            ),
            "excluded_or_exploratory_site_count": len(excluded_site_entries),
            "rural_florida_modeled_lipo_recharge_kwh_per_operating_day": _fmt_frac(
                rfa_recharge_kwh_per_op_day
            ),
            "rural_florida_modeled_lipo_recharge_kwh_per_week": _fmt_frac(
                rfa_recharge_kwh_per_week
            ),
            "rural_florida_solar_block_headroom_kwh_per_week": _fmt_frac(
                rfa_solar_headroom_kwh_wk
            ),
            "rural_florida_solar_block_utilization_fraction": _fmt_frac(
                rfa_solar_util_fraction
            ),
            "rural_florida_solar_block_utilization_percent": _fmt_pct_4dp(
                rfa_solar_util_fraction
            ),
            "rural_florida_solar_charging_block_kwh_per_week": _fmt_frac(
                rfa_solar_kwh_per_week
            ),
            "total_linked_part_count": len(cad_records) + len(bom_records),
            "wo_drn_001_envelope_headroom_hours_per_week": _fmt_frac(
                envelope_headroom_wo_drn_001
            ),
        },
        "wo_drn_001_reconciliation": {
            "double_counting_prevented": True,
            "oce_slot_category": OCE_SLOT_CATEGORY,
            "oce_station_id": OCE_STATION_ID,
            "oce_weekly_slot_budget_hours": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
            "oce_work_order_id": OCE_WORK_ORDER_ID,
            "one_time_cad_commissioning_kit": {
                "all_parts_unprinted": unprinted_cad_count == len(cad_records),
                "bom_unmodeled_initial_airframe_kit_note": (
                    "The 3 unmodeled bom/catalog.json airframe/mount spares "
                    "(frame_printed_petg, guard_printed_set, cam_mount_printed: "
                    "14 h print + 0.75 h setup = 14.75 h bay time, 210 g R0 "
                    "placeholders) are NOT part of this 4-part CAD commissioning "
                    "kit and are accounted for in recurring_steady_state_schedule "
                    "(2.40625 h/wk)."
                ),
                "dedicated_wo_drn_001_weeks_print_only": _fmt_frac(kit_weeks_print_only),
                "dedicated_wo_drn_001_weeks_setup_inclusive": _fmt_frac(
                    kit_weeks_setup_inclusive
                ),
                "included_part_ids": [p["part_id"] for p in commissioning_kit_parts],
                "non_atmospheric_site_policy": "zero_drone_commissioning_kit_hours",
                "oce_job_id": OCE_COMMISSIONING_JOB_ID,
                "oce_settlement_004_delta_explanation": (
                    "In settlement-004, open-construction-equipment tracked the raw "
                    "R2 PrusaSlicer print duration of the 4 CAD parts (20051 s = "
                    "5.569722 h/kit, 16.709167 h across 3 comparative atmospheric "
                    "sites) without per-job bed setup/removal/inspection allowances. "
                    "Adding 4 x 0.25 h = 1 h/kit setup yields the setup-inclusive "
                    "6.569722 h/kit bay-time figure (19.709167 h across 3 "
                    "comparative sites), explaining the exact 1 h/kit delta with "
                    "zero remaining discrepancy."
                ),
                "oce_settlement_004_delta_hours_per_kit": _fmt_frac(
                    cad_kit_setup_hours_total
                ),
                "owner_measurement_pending": True,
                "part_count": len(commissioning_kit_parts),
                "per_part_breakdown": commissioning_kit_parts,
                "print_only_hours_per_kit": _fmt_frac(cad_kit_print_hours_total),
                "print_only_seconds_per_kit": cad_kit_seconds_total,
                "r2_slicer_grams_per_kit": _fmt_frac(cad_kit_grams_total),
                "r3_printed": False,
                "scope": "one_time_pre_ops_bench_qualification_kit",
                "setup_hours_per_job": _fmt_frac(SETUP_HOURS_PER_JOB),
                "setup_hours_per_kit": _fmt_frac(cad_kit_setup_hours_total),
                "setup_inclusive_bay_hours_per_kit": _fmt_frac(cad_kit_bay_hours_total),
                "setup_jobs_per_kit": len(commissioning_kit_parts),
                "three_site_comparative_study_sums": {
                    "comparison_basis": (
                        "Comparative alternative atmospheric sites are evaluated "
                        "individually per site and are never summed as concurrent "
                        "multi-site deployments; 3-site totals are reported strictly "
                        "for cross-repo conservation."
                    ),
                    "print_only_hours": _fmt_frac(kit_3_sites_print_only),
                    "setup_hours": _fmt_frac(kit_3_sites_setup),
                    "setup_inclusive_bay_hours": _fmt_frac(kit_3_sites_bay),
                },
            },
            "reconciliation_policy": (
                "OCE Phase 4 consumes recurring_steady_state_schedule (weekly "
                "WO-DRN-001 bay demand during active atmospheric operations: "
                "3.019618 h/wk conservative envelope -> 0.480382 h/wk headroom; "
                "or duty-scaled 3.019618 Earth / 2.588244 Florida / 1.509809 Sky) "
                "SEPARATELY from one_time_cad_commissioning_kit (5.569722 h print + "
                "1 h setup = 6.569722 h/kit one-time pre-operations bench "
                "qualification). Never add one-time commissioning hours into "
                "steady-state weekly hours_per_week."
            ),
            "recurring_steady_state_schedule": {
                "bom_parts_count": len(bom_records),
                "bom_weekly_bay_hours_baseline": _fmt_frac(bom_weekly_hours_total),
                "bom_weekly_print_only_hours_baseline": _fmt_frac(
                    bom_weekly_print_only_total
                ),
                "bom_weekly_setup_hours_baseline": _fmt_frac(bom_weekly_setup_total),
                "cad_parts_count": len(cad_records),
                "cad_weekly_bay_hours_baseline": _fmt_frac(cad_weekly_hours_total),
                "cad_weekly_print_only_hours_baseline": _fmt_frac(
                    cad_weekly_print_only_total
                ),
                "cad_weekly_setup_hours_baseline": _fmt_frac(cad_weekly_setup_total),
                "combined_weekly_print_only_hours_baseline": _fmt_frac(
                    combined_weekly_print_only
                ),
                "combined_weekly_setup_hours_baseline": _fmt_frac(
                    combined_weekly_setup
                ),
                "envelope_fits_within_wo_drn_001": (
                    combined_weekly_hours_baseline <= OCE_SLOT_HOURS_PER_WEEK
                ),
                "envelope_headroom_within_wo_drn_001_hours_per_week": _fmt_frac(
                    envelope_headroom_wo_drn_001
                ),
                "envelope_hours_per_week_per_site": _fmt_frac(
                    combined_weekly_hours_baseline
                ),
                "envelope_utilization_of_wo_drn_001_fraction": _fmt_frac(
                    envelope_util_wo_drn_001
                ),
                "envelope_utilization_of_wo_drn_001_percent": _fmt_pct_4dp(
                    envelope_util_wo_drn_001
                ),
                "operations_contribution_hours_per_week": _fmt_frac(
                    combined_weekly_hours_baseline
                ),
                "operations_contribution_task_id": SPARES_TASK_ID,
                "per_site_breakdown": reconciliation_per_site,
                "scope": "steady_state_weekly_replenishment",
                "three_site_comparative_sums": {
                    "comparison_basis": (
                        "Comparative alternative atmospheric sites are evaluated "
                        "individually per site and are never summed as concurrent "
                        "multi-site deployments; 3-site totals are reported strictly "
                        "for cross-repo conservation."
                    ),
                    "duty_scaled_hours_per_week": _fmt_frac(duty_scaled_sum_3_sites),
                    "envelope_hours_per_week": _fmt_frac(envelope_sum_3_sites),
                },
            },
            "streams_are_mutually_exclusive_phases": True,
        },
        "zone_id": ZONE_ID,
    }
    fab._scan_privacy(result, "spares-fab-coupling-v2")
    return result


def build_r3_calibration_worksheets(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    measurement_template_path: Path = DEFAULT_MEASUREMENT_TEMPLATE_PATH,
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build deterministic ``follow-me-drone-r3-calibration-worksheets/1`` object.

    Emits owner-ready, non-authorizing blank R3 benchtop measurement intake
    templates matching ``fabrication/measurement-template.json``
    (``follow-me-drone-agent/print-measurement/1``) for the 4 OpenSCAD
    calibration/fixture parts, staying strictly ``r3_printed=false`` and
    ``owner_measurement_pending=true``, while surfacing the 2 catalog mass
    discrepancies and the ``tag_enclosure`` ``lid_lip_thickness`` advisory from
    ``fabrication/readiness.json``.
    """
    scenario, scenario_sha = load_scenario_v5(
        scenario_path, verify_pin=verify_scenario_pin
    )
    template_doc = _load_measurement_template(measurement_template_path)
    profile_doc = fab.load_printer_profile(printer_profile_path)
    catalog = bom.load_catalog(catalog_path)
    loaded_cad_parts = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, readiness_doc = _load_readiness_by_part_id(readiness_path)

    worksheets: list[dict[str, Any]] = []
    catalog_mass_discrepancies: list[dict[str, Any]] = []
    thin_wall_advisories: list[dict[str, Any]] = []
    overhang_advisories: list[dict[str, Any]] = []

    kit_print_seconds = 0
    kit_print_hours = Fraction(0)
    kit_setup_hours = Fraction(0)
    kit_bay_hours = Fraction(0)
    kit_grams = Fraction(0)

    for seq_idx, (part_id, part_role, _) in enumerate(CAD_PART_SPECS, start=1):
        if part_id not in loaded_cad_parts:
            raise contract.ContractError(
                f"{cad_dir / 'parts.json'}: missing expected part {part_id!r}"
            )
        if part_id not in readiness_by_id:
            raise contract.ContractError(
                f"{readiness_path}: missing expected readiness entry {part_id!r}"
            )
        part = loaded_cad_parts[part_id]
        r_entry = readiness_by_id[part_id]
        slicer = r_entry.get("r2_slicer")
        geom = r_entry.get("geometry")
        thin_walls = r_entry.get("thin_walls")
        r1_geom = r_entry.get("r1_geometry")
        if (
            not isinstance(slicer, dict)
            or not isinstance(geom, dict)
            or not isinstance(thin_walls, dict)
            or not isinstance(r1_geom, dict)
        ):
            raise contract.ContractError(
                f"{readiness_path}: part {part_id!r} missing required R1/R2 blocks"
            )
        if (
            r_entry.get("r3_printed") is not False
            or r_entry.get("r4_tested") is not False
            or r_entry.get("r5_released") is not False
            or r_entry.get("measurement") is not None
        ):
            raise contract.ContractError(
                f"{readiness_path}: part {part_id!r} must remain unprinted (r3_printed=false) "
                "for blank R3 calibration worksheet generation"
            )

        slicer_seconds = int(slicer["estimated_seconds"])
        slicer_grams = Fraction(str(slicer["estimated_grams"]))
        print_hours = Fraction(slicer_seconds, 3600)
        bay_hours = print_hours + SETUP_HOURS_PER_JOB

        kit_print_seconds += slicer_seconds
        kit_print_hours += print_hours
        kit_setup_hours += SETUP_HOURS_PER_JOB
        kit_bay_hours += bay_hours
        kit_grams += slicer_grams

        # Exact schema match to fabrication/measurement-template.json (blank & non-authorizing).
        blank_template: dict[str, Any] = {
            "disclaimer": (
                f"Blank owner measurement template for {part.id} (R3 Printed / R4 Tested). "
                "Fill in after printing and weighing/timing a physical part, save as "
                f"fabrication/measurements/{part.id}.json, and run "
                "`PYTHONPATH=src python3 -m follow_me.fabrication report`. "
                "Never include personal names, email addresses, or phone numbers (roles only). "
                "R5 (Released) cannot be set by this file or any tool."
            ),
            "hole_gauge_results": {
                "M2": None,
                "M2.5": None,
                "M3": None,
                "M4": None,
            },
            "notes": "",
            "part_id": part.id,
            "printed": {
                "date": "YYYY-MM-DD",
                "infill_pct": int(slicer["infill_pct"]),
                "layer_mm": float(slicer["layer_mm"]),
                "material": str(slicer["material"]),
                "measured_grams": None,
                "measured_minutes": None,
                "nozzle_mm": float(slicer["nozzle_mm"]),
                "parameter_overrides": {},
                "printer": "",
                "walls": int(slicer["walls"]),
            },
            "recorded_by_role": "owner",
            "schema": fab.MEASUREMENT_SCHEMA,
            "test": {
                "completed": False,
                "date": None,
                "notes": "",
                "passed": None,
            },
        }
        # Assert structural key parity against fabrication/measurement-template.json.
        if set(blank_template.keys()) != set(template_doc.keys()):
            raise contract.ContractError(
                f"blank measurement template top-level keys diverged for {part.id!r}"
            )
        if set(blank_template["printed"].keys()) != set(template_doc["printed"].keys()):
            raise contract.ContractError(
                f"blank measurement template printed keys diverged for {part.id!r}"
            )
        if set(blank_template["test"].keys()) != set(template_doc["test"].keys()):
            raise contract.ContractError(
                f"blank measurement template test keys diverged for {part.id!r}"
            )
        if set(blank_template["hole_gauge_results"].keys()) != set(
            template_doc["hole_gauge_results"].keys()
        ):
            raise contract.ContractError(
                f"blank measurement template hole_gauge_results keys diverged for {part.id!r}"
            )

        cat_cmp = r_entry.get("catalog_comparison")
        cat_discrepancy_record: dict[str, Any] | None = None
        if isinstance(cat_cmp, dict):
            cat_discrepancy_record = {
                "catalog_estimate_kept": bool(cat_cmp["catalog_estimate_kept"]),
                "catalog_grams": cat_cmp["catalog_grams"],
                "catalog_item": cat_cmp["catalog_item"],
                "catalog_material": cat_cmp["catalog_material"],
                "catalog_name": cat_cmp["catalog_name"],
                "delta_grams": cat_cmp["delta_grams"],
                "delta_pct": cat_cmp["delta_pct"],
                "flag_reasons": list(cat_cmp["flag_reasons"]),
                "flagged": bool(cat_cmp["flagged"]),
                "policy": str(cat_cmp["policy"]),
                "slicer_grams": cat_cmp["slicer_grams"],
                "slicer_material": cat_cmp["slicer_material"],
                "solid_max_grams_in_catalog_material": cat_cmp[
                    "solid_max_grams_in_catalog_material"
                ],
            }
            if cat_discrepancy_record["flagged"]:
                catalog_mass_discrepancies.append(
                    {
                        "part_id": part.id,
                        "source_ref": "fabrication/readiness.json",
                        **cat_discrepancy_record,
                    }
                )

        for feat in thin_walls.get("checked_features", []):
            if isinstance(feat, dict) and feat.get("status") != "ok":
                thin_wall_advisories.append(
                    {
                        "advisories": list(thin_walls.get("advisories", [])),
                        "feature": str(feat["feature"]),
                        "min_wall_mm": float(thin_walls["min_wall_mm"]),
                        "part_id": part.id,
                        "recommended_perimeter_width_mm": float(
                            thin_walls["recommended_perimeter_width_mm"]
                        ),
                        "source": str(feat["source"]),
                        "source_ref": "fabrication/readiness.json",
                        "status": str(feat["status"]),
                        "thickness_mm": float(feat["thickness_mm"]),
                    }
                )

        if bool(geom.get("overhang_flagged", False)):
            overhang_advisories.append(
                {
                    "max_overhang_angle_deg": float(geom["max_overhang_angle_deg"]),
                    "overhang_area_mm2": float(geom["overhang_area_mm2"]),
                    "overhang_share_pct": float(geom["overhang_share_pct"]),
                    "overhang_threshold_deg": float(geom["overhang_threshold_deg"]),
                    "overhang_triangles": int(geom["overhang_triangles"]),
                    "part_id": part.id,
                    "source_ref": "fabrication/readiness.json",
                }
            )

        worksheets.append(
            {
                "blank_measurement_template": blank_template,
                "card_status": str(r_entry["card_status"]),
                "catalog_discrepancy": cat_discrepancy_record,
                "current_readiness_level": str(r_entry["level"]),
                "file": f"cad/{part.file}",
                "gate": part.gate,
                "geometry_and_dfm_checks": {
                    "bed_margin_mm": list(geom["bed_margin_mm"]),
                    "checked_wall_features": [
                        dict(f) for f in thin_walls.get("checked_features", [])
                    ],
                    "closed_manifold": bool(geom["closed_manifold"]),
                    "fits_bed": bool(geom["fits_bed"]),
                    "max_overhang_angle_deg": float(geom["max_overhang_angle_deg"]),
                    "min_wall_mm": float(thin_walls["min_wall_mm"]),
                    "overhang_area_mm2": float(geom["overhang_area_mm2"]),
                    "overhang_flagged": bool(geom["overhang_flagged"]),
                    "overhang_triangles": int(geom["overhang_triangles"]),
                    "r1_flags": list(r1_geom.get("flags", [])),
                    "recommended_perimeter_width_mm": float(
                        thin_walls["recommended_perimeter_width_mm"]
                    ),
                    "size_mm": list(geom["size_mm"]),
                    "solid_mass_g": dict(geom["solid_mass_g"]),
                    "thin_wall_advisories": list(thin_walls.get("advisories", [])),
                    "thin_wall_errors": list(thin_walls.get("errors", [])),
                    "thin_walls_flagged": bool(thin_walls["flagged"]),
                },
                "hole_gauge_dependency": dict(HOLE_GAUGE_DEPENDENCIES[part.id]),
                "is_flight_part": False,
                "material_card": part.material,
                "orientation": part.orientation,
                "owner_measurement_pending": True,
                "part_id": part.id,
                "part_role": part_role,
                "physical_print_authorized": False,
                "print_card_test": part.test,
                "purpose": part.purpose,
                "r2_slicer_reference": {
                    "assumed_profile_id": str(slicer["assumed_profile_id"]),
                    "estimated_grams": slicer["estimated_grams"],
                    "estimated_minutes": slicer["estimated_minutes"],
                    "estimated_seconds": slicer_seconds,
                    "estimated_time_label": str(slicer["estimated_time_label"]),
                    "infill_pct": int(slicer["infill_pct"]),
                    "kind": str(slicer["kind"]),
                    "layer_mm": float(slicer["layer_mm"]),
                    "material": str(slicer["material"]),
                    "material_basis": str(slicer["material_basis"]),
                    "measured": False,
                    "nozzle_mm": float(slicer["nozzle_mm"]),
                    "print_only_hours": _fmt_frac(print_hours),
                    "setup_hours_assumed": _fmt_frac(SETUP_HOURS_PER_JOB),
                    "setup_inclusive_bay_hours": _fmt_frac(bay_hours),
                    "slicer_version": str(slicer["slicer_version"]),
                    "supports_enabled": bool(slicer["supports_enabled"]),
                    "walls": int(slicer["walls"]),
                },
                "r3_printed": False,
                "r4_tested": False,
                "r5_released": False,
                "safety_instructions": part.safety,
                "sequence_order": seq_idx,
                "supports": part.supports,
                "target_measurement_path": f"fabrication/measurements/{part.id}.json",
                "title": part.title,
            }
        )

    result = {
        "all_cad_parts_unprinted": True,
        "assumed_printer_profile": {
            "assumed": bool(profile_doc["assumed"]),
            "bed_mm": list(profile_doc["bed_mm"]),
            "extrusion_width_mm": float(profile_doc["extrusion_width_mm"]),
            "min_wall_mm": float(profile_doc["min_wall_mm"]),
            "name": str(profile_doc["name"]),
            "nozzle_mm": float(profile_doc["nozzle_mm"]),
            "overhang_threshold_deg": float(profile_doc["overhang_threshold_deg"]),
            "profile_id": str(profile_doc["profile_id"]),
        },
        "cad_max_automated_readiness": str(
            readiness_doc.get("max_automated_level", "R2")
        ),
        "catalog_mass_discrepancies": catalog_mass_discrepancies,
        "commissioning_kit_timing_ref": {
            "coupling_ref": "examples/settlement-005/spares-fab-coupling-v2.json",
            "oce_job_id": OCE_COMMISSIONING_JOB_ID,
            "oce_work_order_id": OCE_WORK_ORDER_ID,
            "print_only_hours_per_kit": _fmt_frac(kit_print_hours),
            "print_only_seconds_per_kit": kit_print_seconds,
            "r2_slicer_grams_per_kit": _fmt_frac(kit_grams),
            "setup_hours_per_kit": _fmt_frac(kit_setup_hours),
            "setup_inclusive_bay_hours_per_kit": _fmt_frac(kit_bay_hours),
        },
        "dfm_advisories": {
            "overhang_advisories": overhang_advisories,
            "thin_wall_advisories": thin_wall_advisories,
        },
        "disclaimer": R3_WORKSHEETS_DISCLAIMER,
        "gates": list(GATES),
        "generated_by": DEFAULT_R3_WORKSHEETS_GENERATED_BY,
        "habitability_assessed": False,
        "hardware_readiness": "R0",
        "intake_workflow": {
            "privacy_rule": (
                "Roles only in recorded_by_role (e.g., owner, ieee-member). "
                "Never include personal names, email addresses, phone numbers, "
                "or street addresses; follow_me.fabrication rejects PII."
            ),
            "r5_rule": (
                "R5 (Released) is manual owner release only and can NEVER be set "
                "by tools, agents, worksheets, or measurement files."
            ),
            "recommended_print_order": [w["part_id"] for w in worksheets],
            "steps": [
                "1. Print flex_test_bars first and record real weighed grams, timed minutes, printer, material, and break-test observations.",
                "2. Print fit_gauge next, measure M2/M2.5/M3/M4 sliding-fit clearances, and save fabrication/measurements/fit_gauge.json to unlock non-automatic hole-size suggestions.",
                "3. Review the non-automatic hole suggestions and DFM advisories (including tag_enclosure lid_lip_thickness 1.2 mm < 1.35 mm and overhangs on thrust_stand and tag_enclosure) before printing thrust_stand and tag_enclosure.",
                "4. Save each owner-completed blank_measurement_template as fabrication/measurements/<part_id>.json (never setting R5) and run `PYTHONPATH=src python3 -m follow_me.fabrication check` (and `report` to update fabrication/readiness.json) to verify R3/R4 promotion and compare real weights against the flagged catalog estimates.",
            ],
            "verification_command": "PYTHONPATH=src python3 -m follow_me.fabrication check",
        },
        "measured_hardware_mass_or_time": False,
        "measurement_template_ref": "fabrication/measurement-template.json",
        "measurement_template_schema": fab.MEASUREMENT_SCHEMA,
        "nothing_has_flown": True,
        "owner_measurement_pending": True,
        "physical_flight_ready": False,
        "physical_operation_authorized": False,
        "r3_printed": False,
        "r4_tested": False,
        "r5_manual_only": True,
        "r5_released": False,
        "repo": REPO_NAME,
        "resolves_human_gate": False,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "schema": R3_WORKSHEETS_SCHEMA,
        "sources": [
            "examples/settlement-005/scenario.json",
            "cad/parts.json",
            "cad/flex_test_bars.scad",
            "cad/fit_gauge.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "fabrication/readiness.json",
            "fabrication/measurement-template.json",
            "fabrication/printer-profile.json",
            "fabrication/measurements/README.md",
            "bom/catalog.json",
            "docs/fabrication-readiness.md",
            "docs/3d-printing.md",
        ],
        "summary": {
            "catalog_discrepancy_count": len(catalog_mass_discrepancies),
            "overhang_flagged_count": len(overhang_advisories),
            "pending_owner_measurement_count": len(worksheets),
            "printed_count": 0,
            "released_count": 0,
            "tested_count": 0,
            "thin_wall_advisory_count": len(thin_wall_advisories),
            "worksheet_count": len(worksheets),
        },
        "sustainability": "not_assessed",
        "synthetic": True,
        "worksheets": worksheets,
        "zone_id": ZONE_ID,
    }
    fab._scan_privacy(result, "r3-calibration-worksheets")
    return result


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
    """Build follow-me-drone-agent's canonical ``operations-contribution/3`` object."""
    scenario, scenario_sha = load_scenario_v5(
        scenario_path, verify_pin=verify_scenario_pin
    )
    coupling = build_spares_fab_coupling_v2(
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
            raise contract.ContractError(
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
        contribution, scenario, scenario_sha, repo_root=repo_root, raise_on_error=False
    )
    if errors:
        raise contract.ContractError(
            "built invalid settlement-005 contribution: " + "; ".join(errors),
            errors=errors,
        )
    fab._scan_privacy(contribution, "operations-contribution")
    return contribution


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise contract.ContractError(f"refusing to write through symlink path: {path}")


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


def _cmd_emit_spares_coupling_v2(args: argparse.Namespace) -> int:
    try:
        coupling = build_spares_fab_coupling_v2(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            catalog_path=args.catalog,
            settlement_002_path=args.settlement_002,
        )
        payload = contract.canonical_json_bytes(coupling)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_005 emit-spares-coupling-v2: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit_r3_worksheets(args: argparse.Namespace) -> int:
    try:
        worksheets = build_r3_calibration_worksheets(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            measurement_template_path=args.measurement_template,
            printer_profile_path=args.printer_profile,
            catalog_path=args.catalog,
        )
        payload = contract.canonical_json_bytes(worksheets)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_005 emit-r3-worksheets: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit_settlement_005(args: argparse.Namespace) -> int:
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
        print(f"settlement_005 emit-settlement-005: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        verify_vendored_contract_pin()
        scenario, scenario_sha = load_scenario_v5(args.scenario, verify_pin=True)

        expected_spares = contract.canonical_json_bytes(
            build_spares_fab_coupling_v2(
                scenario_path=args.scenario,
                cad_dir=args.cad_dir,
                readiness_path=args.readiness,
                catalog_path=args.catalog,
                settlement_002_path=args.settlement_002,
            )
        )
        _, actual_spares = contract.load_strict_json(args.spares_file)
        if actual_spares != expected_spares:
            raise contract.ContractError(
                f"{args.spares_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_spares)}, "
                f"expected sha256={contract.sha256_bytes(expected_spares)})"
            )

        expected_worksheets = contract.canonical_json_bytes(
            build_r3_calibration_worksheets(
                scenario_path=args.scenario,
                cad_dir=args.cad_dir,
                readiness_path=args.readiness,
                measurement_template_path=args.measurement_template,
                printer_profile_path=args.printer_profile,
                catalog_path=args.catalog,
            )
        )
        worksheets_obj, actual_worksheets = contract.load_strict_json(
            args.worksheets_file
        )
        if actual_worksheets != expected_worksheets:
            raise contract.ContractError(
                f"{args.worksheets_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_worksheets)}, "
                f"expected sha256={contract.sha256_bytes(expected_worksheets)})"
            )
        if (
            not isinstance(worksheets_obj, dict)
            or worksheets_obj.get("r3_printed") is not False
            or worksheets_obj.get("owner_measurement_pending") is not True
            or worksheets_obj.get("r5_released") is not False
        ):
            raise contract.ContractError(
                f"{args.worksheets_file} violates R0/unprinted/non-authorizing guardrails"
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
        committed_obj, actual_contrib = contract.load_strict_json(
            args.contribution_file
        )
        if actual_contrib != expected_contrib:
            raise contract.ContractError(
                f"{args.contribution_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_contrib)}, "
                f"expected sha256={contract.sha256_bytes(expected_contrib)})"
            )

        errors = contract.validate_contribution(
            committed_obj,
            scenario,
            scenario_sha,
            repo_root=args.repo_root,
            raise_on_error=False,
        )
        if errors:
            raise contract.ContractError("; ".join(errors), errors=errors)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_005 check: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.spares_file} ({len(expected_spares)} bytes, "
        f"sha256={contract.sha256_bytes(expected_spares)}), "
        f"{args.worksheets_file} ({len(expected_worksheets)} bytes, "
        f"sha256={contract.sha256_bytes(expected_worksheets)}), and "
        f"{args.contribution_file} ({len(expected_contrib)} bytes, "
        f"sha256={contract.sha256_bytes(expected_contrib)}) match deterministic "
        "settlement-005 output"
    )
    return 0


def _add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-005 scenario.json.",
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


def _add_worksheet_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--measurement-template",
        type=Path,
        default=DEFAULT_MEASUREMENT_TEMPLATE_PATH,
        help="Path to fabrication/measurement-template.json.",
    )
    parser.add_argument(
        "--printer-profile",
        type=Path,
        default=DEFAULT_PRINTER_PROFILE_PATH,
        help="Path to fabrication/printer-profile.json.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the settlement-005 operations, spares-coupling v2, and R3 worksheet CLI parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Emit and verify follow-me-drone-agent's synthetic settlement-005 "
            "spares-fabrication coupling v2, blank R3 calibration worksheets, "
            "and operations-contribution/3 JSON."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_spares = sub.add_parser(
        "emit-spares-coupling-v2",
        help="Emit canonical follow-me-drone-spares-fab-coupling/2 JSON.",
    )
    _add_common_input_args(p_spares)
    p_spares.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output spares-fab-coupling-v2 JSON path (omit to print JSON to stdout).",
    )
    p_spares.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_spares.set_defaults(func=_cmd_emit_spares_coupling_v2)

    p_worksheets = sub.add_parser(
        "emit-r3-worksheets",
        help="Emit canonical follow-me-drone-r3-calibration-worksheets/1 JSON.",
    )
    _add_common_input_args(p_worksheets)
    _add_worksheet_input_args(p_worksheets)
    p_worksheets.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output r3-calibration-worksheets JSON path (omit to print JSON to stdout).",
    )
    p_worksheets.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_worksheets.set_defaults(func=_cmd_emit_r3_worksheets)

    p_emit = sub.add_parser(
        "emit-settlement-005",
        help="Emit canonical operations-contribution/3 JSON for settlement-005.",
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
    p_emit.set_defaults(func=_cmd_emit_settlement_005)

    p_check = sub.add_parser(
        "check",
        help=(
            "Verify committed settlement-005 spares coupling v2, blank R3 "
            "calibration worksheets, and operations contribution match "
            "deterministic emitter output and pass validation."
        ),
    )
    _add_common_input_args(p_check)
    _add_worksheet_input_args(p_check)
    p_check.add_argument(
        "--spares-file",
        type=Path,
        default=DEFAULT_SPARES_COUPLING_PATH,
        help=(
            "Spares coupling v2 JSON path to check "
            "(default: examples/settlement-005/spares-fab-coupling-v2.json)."
        ),
    )
    p_check.add_argument(
        "--worksheets-file",
        type=Path,
        default=DEFAULT_R3_WORKSHEETS_PATH,
        help=(
            "R3 calibration worksheets JSON path to check "
            "(default: examples/settlement-005/r3-calibration-worksheets.json)."
        ),
    )
    p_check.add_argument(
        "--contribution-file",
        type=Path,
        default=DEFAULT_CONTRIBUTION_PATH,
        help=(
            "Operations contribution JSON path to check "
            "(default: examples/settlement-005/operations-contribution.json)."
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

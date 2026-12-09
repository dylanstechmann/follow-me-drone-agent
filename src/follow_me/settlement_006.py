"""Synthetic settlement-006 Operations & Longevity contribution emitter and verifier for
``follow-me-drone-agent`` (zone ``drone-ops``, ``operations-contribution/4``).

Pure Python standard library (Python 3.11+ compatible). Pairs the deterministic R3 benchtop
tolerance envelope analyzer, offline dry-run measurement validator, solid-STL mass/DFM proofs,
and Florida Day-2 convective outage (12:00-19:00) charging/post-storm scouting coupling in
``follow_me.r3_tolerance_analyzer`` with the frozen ``settlement-006`` operations contract
vendored byte-identically in ``follow_me.settlement_006_contract``.

AI-assisted personal hobby and learning module (agent-run; no owner review is recorded).
Nothing has flown; all four OpenSCAD parts remain ``status: "unprinted"``
(``r3_printed=false``, ``r4_tested=false``, ``r5_released=false``,
``owner_measurement_pending=true``), ``BG-001..015`` remain UNRESOLVED, ``sustainability``
remains ``not_assessed``, ``physical_flight_ready`` remains ``false``,
``habitability_assessed`` remains ``false``, and ``deep-space-ship`` is explicitly excluded
from atmospheric flight and multirotor scope.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement_006 emit-r3-analysis --out examples/settlement-006/r3-tolerance-and-weather-analysis.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_006 emit-settlement-006 --out examples/settlement-006/operations-contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_006 check
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import sys
from typing import Any

from follow_me import fabrication as fab
from follow_me import r3_tolerance_analyzer as r3
from follow_me import settlement_006_contract as contract

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-006" / "scenario.json"
DEFAULT_SETTLEMENT_002_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_CAD_DIR = ROOT / "cad"
DEFAULT_READINESS_PATH = ROOT / "fabrication" / "readiness.json"
DEFAULT_PRINTER_PROFILE_PATH = ROOT / "fabrication" / "printer-profile.json"
DEFAULT_MEASUREMENT_TEMPLATE_PATH = ROOT / "fabrication" / "measurement-template.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"
DEFAULT_R3_ANALYSIS_PATH = (
    ROOT / "examples" / "settlement-006" / "r3-tolerance-and-weather-analysis.json"
)
DEFAULT_CONTRIBUTION_PATH = (
    ROOT / "examples" / "settlement-006" / "operations-contribution.json"
)
VENDORED_CONTRACT_PATH = Path(__file__).resolve().parent / "settlement_006_contract.py"

EXPECTED_SCENARIO_BYTES = r3.EXPECTED_SCENARIO_BYTES
EXPECTED_SCENARIO_SHA256 = r3.EXPECTED_SCENARIO_SHA256
EXPECTED_CONTRACT_BYTES = r3.EXPECTED_CONTRACT_BYTES
EXPECTED_CONTRACT_SHA256 = r3.EXPECTED_CONTRACT_SHA256

DEFAULT_CONTRIBUTION_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_006 emit-settlement-006 "
    "--out examples/settlement-006/operations-contribution.json"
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

# Synthetic illustrative R0 assumptions for weekly drone operations (hours/week).
RURAL_FLORIDA_HOURS_PER_WEEK = Decimal("12")
MARS_EXPLORATORY_HOURS_PER_WEEK = Decimal("0")
BATTERY_PROP_MAINT_HOURS_PER_WEEK = Decimal("3")
PREFLIGHT_CHECKS_HOURS_PER_WEEK = Decimal("3.5")
PERIMETER_SPOT_INSPECTION_HOURS_PER_WEEK = Decimal("3")

SPARES_TASK_ID = f"{REPO_NAME}:airframe-and-mount-spare-printing"
SPARES_TASK_TITLE = (
    "Supervised FDM 3D printing of unprinted drone airframe, mount, and "
    "bench-qualification spares (OCE WO-DRN-001 drone_airframe_and_mount_spares)"
)

CONTRIBUTION_DISCLAIMER = (
    "AI-assisted personal hobby and learning operations contribution for "
    "follow-me-drone-agent (settlement-006, 14-repo active portfolio, zone: drone-ops, "
    "primary tie-break policy prefer_non_humanoid_stationary_first). All drone performer "
    "capacities, recurring airframe/mount spare-printing hours (3.019618 h/wk within OCE "
    "WO-DRN-001 3.5 h/wk slot, 0.480382 h/wk headroom), R3 benchtop tolerance envelopes, "
    "offline dry-run measurement validation, solid-STL mass/DFM proofs (thrust_stand 80 g "
    "> 55.04 g PLA / 56.37 g PETG; tag_enclosure 25 g > 14.41 g PLA / 14.75 g PETG + "
    "1.2 mm < 1.35 mm lip options), and Florida wet / Day-2 convective outage "
    "(12:00-19:00) pre-storm charging (11:30-12:00, 0.5 kWh >= 0.250729 kWh) and "
    "post-storm scouting coupling in "
    "examples/settlement-006/r3-tolerance-and-weather-analysis.json, together with "
    "weekly maintenance, pre-flight, and spot-inspection task hours, are synthetic and "
    "illustrative simulation/R0 concepts only (agent-run; no owner review is recorded). "
    "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, bench thrust-stand "
    "power measurement, or flying hardware exists; nothing has flown, all printable CAD "
    "and BOM parts remain unprinted (r3_printed=false, r4_tested=false, "
    "r5_released=false, owner_measurement_pending=true), and no autonomous outdoor "
    "flight, safety, regulatory, fabrication, or hardware readiness is claimed. "
    "BG-001..015 remain UNRESOLVED, sustainability remains not_assessed, "
    "physical_flight_ready remains false, habitability_assessed remains false, and "
    "deep-space-ship is explicitly excluded from atmospheric flight, multirotor "
    "capabilities, and drone spare-printing tasks (vacuum exterior and closed "
    "pressurized microgravity cabin)."
)

LONGEVITY_NOTE = (
    "follow-me-drone-agent models synthetic follow-control, offline survey-replay "
    "bookkeeping, BOM/cost analysis, unprinted OpenSCAD/airframe R3 tolerance analysis, "
    "offline dry-run measurement validation, solid-STL mass/DFM proofs, and Florida "
    "storm-charging planning for aerial drone operations rather than biological aging "
    "hallmarks directly; longevity evidence links with evidence_depth grades, "
    "owner_review_status annotations, and non-authorizing "
    "owner-s3-adjudication-worksheet/1 packets are authored in the active bio-lab, "
    "gene-editing-evidence, medical-research, neonatal-support-research, and "
    "training-center repositories."
)

GATES: tuple[str, ...] = (
    (
        "Owner review and approval of synthetic settlement-006 operations contribution, "
        "R3 benchtop tolerance envelopes, offline dry-run validator self-checks, "
        "solid-STL mass/DFM proofs, Florida Day-2 convective outage (12:00-19:00) "
        "pre-storm charging (11:30-12:00, 0.5 kWh >= 0.250729 kWh) and post-storm "
        "scouting coupling in examples/settlement-006/r3-tolerance-and-weather-analysis.json, "
        "and weekly task estimates pending (AI-assisted personal hobby and learning "
        "prototype; no owner review recorded)."
    ),
    (
        "BG-001..015 remain UNRESOLVED (human authority required), sustainability "
        "remains not_assessed across all 9 settlement-006 sites, physical_flight_ready "
        "remains false, and habitability_assessed remains false."
    ),
    (
        "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, bench "
        "thrust-stand power measurement, or flying hardware exists; nothing has flown "
        "and no autonomous outdoor flight, real-flight safety, regulatory approval, "
        "fabrication, or hardware readiness is claimed."
    ),
    (
        "Safety plan gates in docs/safety.md (SITL, autopilot-enforced geofence, "
        "bench-tested manual kill path, bystander clearance, rider consent, attended "
        "LiPo charging in fire-retardant lipo_bag containers, and human review of "
        "hardware changes) remain open."
    ),
    (
        "All four OpenSCAD printable parts in cad/parts.json remain status: unprinted "
        "(R2 PrusaSlicer estimates only under assumed profile generic-fdm-220-0.4mm; "
        "r3_printed=false, r4_tested=false, r5_released=false, "
        "owner_measurement_pending=true; solid-STL proofs in "
        "examples/settlement-006/r3-tolerance-and-weather-analysis.json verify "
        "thrust_stand 80 g > 55.04 g PLA / 56.37 g PETG and tag_enclosure 25 g > "
        "14.41 g PLA / 14.75 g PETG plus tag_enclosure lid_lip_thickness 1.2 mm < "
        "1.35 mm clearance/remediation options with auto_applied=false), and the three "
        "bom/catalog.json printed airframe/mount items remain unmodeled and unprinted."
    ),
    (
        "Physical environment boundaries remain enforced: vacuum sites "
        "(moon-subsurface, satellite-platform), subsea earth-underwater, microgravity "
        "orbital-station, and comparative_transit_ledger deep-space-ship (vacuum "
        "exterior / enclosed pressurized microgravity cabin) are excluded from "
        "atmospheric flight, multirotor drone capabilities, commissioning kits, and "
        "spare-printing tasks; mars-subsurface carries an explicit 0 h/week R0 "
        "exploratory entry pending a thin-CO2 rotorcraft redesign."
    ),
    (
        "Primary settlement-006 allocation tie-break policy is "
        "prefer_non_humanoid_stationary_first (with standard retained read-only for "
        "legacy comparison); all 6 pruned settlement-004 repositories are recorded "
        "read-only in scenario.retired_repos and zero retired dependencies are declared."
    ),
)

DEPENDENCIES: tuple[dict[str, str], ...] = (
    {
        "on_repo": "aerial-workload-study",
        "reason": (
            "Shares the drone-ops zone for multi-site aerial sortie dispatch "
            "scheduling, minute-level storm/workshop/orbital interval collision "
            "auditing, and coverage-gap evidence review."
        ),
    },
    {
        "on_repo": "habitat-resource-sandbox",
        "reason": (
            "Hosts the canonical settlement-006 scenario contract, validator, "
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
            "BAY-FAB-01, 3.5 h/wk budget vs 3.019618 h/wk recurring demand = "
            "0.480382 h/wk headroom) and workshop maintenance for unprinted "
            "CAD/airframe spares verified in "
            "examples/settlement-006/r3-tolerance-and-weather-analysis.json."
        ),
    },
    {
        "on_repo": "rural-florida-agriculture",
        "reason": (
            "Primary terrestrial field-site (earth-surface-rural-florida) "
            "consumer of supervised aerial sorties and host of the midday "
            "dry-yard-drone-pad solar charging block (11:30-12:30 nominal; "
            "clipped to 11:30-12:00 pre-storm window on Day-2 12:00-19:00 "
            "convective outage with 0.5 kWh >= 0.250729 kWh margin) coupled via "
            "examples/settlement-006/r3-tolerance-and-weather-analysis.json."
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


def verify_vendored_contract_pin(path: Path = VENDORED_CONTRACT_PATH) -> str:
    """Verify byte length and SHA-256 of vendored ``settlement_006_contract.py``."""
    return r3.verify_vendored_contract_pin(path)


def load_scenario_v6(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify vendored ``settlement-006`` scenario."""
    return r3.load_scenario_v6(path, verify_pin=verify_pin)


def _extract_settlement_002_drone_weekly_hours(
    settlement_002_path: Path,
) -> dict[str, Decimal]:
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
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    measurement_template_path: Path = DEFAULT_MEASUREMENT_TEMPLATE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    settlement_002_path: Path = DEFAULT_SETTLEMENT_002_PATH,
    repo_root: Path | None = ROOT,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build follow-me-drone-agent's canonical ``operations-contribution/4`` object."""
    scenario, scenario_sha = load_scenario_v6(
        scenario_path, verify_pin=verify_scenario_pin
    )
    analysis = r3.build_r3_tolerance_and_weather_analysis(
        scenario_path=scenario_path,
        cad_dir=cad_dir,
        readiness_path=readiness_path,
        printer_profile_path=printer_profile_path,
        measurement_template_path=measurement_template_path,
        catalog_path=catalog_path,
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
        _make_drone_capability(
            "mars-subsurface",
            MARS_EXPLORATORY_HOURS_PER_WEEK,
            "declared_assumption",
            s2_relref,
        ),
    ]

    wo_summary = analysis["wo_drn_001_recurring_spares_summary"]
    active_sites = list(ACTIVE_DRONE_SITES)
    tasks = [
        {
            "task_id": SPARES_TASK_ID,
            "title": SPARES_TASK_TITLE,
            "zone_id": ZONE_ID,
            "site_ids": list(active_sites),
            "required_skills": ["additive_fabrication"],
            "safety_class": "S1_supervised_low_risk",
            "hours_per_week": wo_summary["combined_weekly_bay_hours_per_site"],
            "status": "derived",
            "source_ref": "examples/settlement-006/r3-tolerance-and-weather-analysis.json",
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
            "built invalid settlement-006 contribution: " + "; ".join(errors),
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


def _cmd_emit_r3_analysis(args: argparse.Namespace) -> int:
    try:
        analysis = r3.build_r3_tolerance_and_weather_analysis(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            measurement_template_path=args.measurement_template,
            catalog_path=args.catalog,
        )
        payload = contract.canonical_json_bytes(analysis)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_006 emit-r3-analysis: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit_settlement_006(args: argparse.Namespace) -> int:
    try:
        contribution = build_operations_contribution(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            measurement_template_path=args.measurement_template,
            catalog_path=args.catalog,
            settlement_002_path=args.settlement_002,
            repo_root=args.repo_root,
        )
        payload = contract.canonical_json_bytes(contribution)
        _emit_payload(payload, args.out, args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_006 emit-settlement-006: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        verify_vendored_contract_pin()
        scenario, scenario_sha = load_scenario_v6(args.scenario, verify_pin=True)

        expected_analysis_obj = r3.build_r3_tolerance_and_weather_analysis(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            measurement_template_path=args.measurement_template,
            catalog_path=args.catalog,
        )
        expected_analysis = contract.canonical_json_bytes(expected_analysis_obj)
        analysis_obj, actual_analysis = contract.load_strict_json(args.analysis_file)
        if actual_analysis != expected_analysis:
            raise contract.ContractError(
                f"{args.analysis_file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_analysis)}, "
                f"expected sha256={contract.sha256_bytes(expected_analysis)})"
            )
        if (
            not isinstance(analysis_obj, dict)
            or analysis_obj.get("r3_printed") is not False
            or analysis_obj.get("r5_released") is not False
            or analysis_obj.get("physical_flight_ready") is not False
            or analysis_obj.get("owner_measurement_pending") is not True
        ):
            raise contract.ContractError(
                f"{args.analysis_file} violates R0/unprinted/non-authorizing guardrails"
            )

        expected_contrib = contract.canonical_json_bytes(
            build_operations_contribution(
                scenario_path=args.scenario,
                cad_dir=args.cad_dir,
                readiness_path=args.readiness,
                printer_profile_path=args.printer_profile,
                measurement_template_path=args.measurement_template,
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
        print(f"settlement_006 check: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.analysis_file} ({len(expected_analysis)} bytes, "
        f"sha256={contract.sha256_bytes(expected_analysis)}) and "
        f"{args.contribution_file} ({len(expected_contrib)} bytes, "
        f"sha256={contract.sha256_bytes(expected_contrib)}) match deterministic "
        "settlement-006 output"
    )
    return 0


def _add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scenario", type=Path, default=DEFAULT_SCENARIO_PATH)
    parser.add_argument("--cad-dir", type=Path, default=DEFAULT_CAD_DIR)
    parser.add_argument("--readiness", type=Path, default=DEFAULT_READINESS_PATH)
    parser.add_argument("--printer-profile", type=Path, default=DEFAULT_PRINTER_PROFILE_PATH)
    parser.add_argument(
        "--measurement-template", type=Path, default=DEFAULT_MEASUREMENT_TEMPLATE_PATH
    )
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)
    parser.add_argument("--settlement-002", type=Path, default=DEFAULT_SETTLEMENT_002_PATH)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Emit and verify follow-me-drone-agent's synthetic settlement-006 "
            "R3 tolerance/weather analysis and operations-contribution/4 JSON."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_r3 = sub.add_parser(
        "emit-r3-analysis",
        help="Emit canonical follow-me-drone-r3-tolerance-and-weather-analysis/1 JSON.",
    )
    _add_common_input_args(p_r3)
    p_r3.add_argument("--out", type=Path, default=None)
    p_r3.add_argument("--json", action="store_true")
    p_r3.set_defaults(func=_cmd_emit_r3_analysis)

    p_emit = sub.add_parser(
        "emit-settlement-006",
        help="Emit canonical operations-contribution/4 JSON for settlement-006.",
    )
    _add_common_input_args(p_emit)
    p_emit.add_argument("--repo-root", type=Path, default=ROOT)
    p_emit.add_argument("--out", type=Path, default=None)
    p_emit.add_argument("--json", action="store_true")
    p_emit.set_defaults(func=_cmd_emit_settlement_006)

    p_check = sub.add_parser(
        "check",
        help="Verify committed settlement-006 analysis and operations contribution.",
    )
    _add_common_input_args(p_check)
    p_check.add_argument("--analysis-file", type=Path, default=DEFAULT_R3_ANALYSIS_PATH)
    p_check.add_argument("--contribution-file", type=Path, default=DEFAULT_CONTRIBUTION_PATH)
    p_check.add_argument("--repo-root", type=Path, default=ROOT)
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

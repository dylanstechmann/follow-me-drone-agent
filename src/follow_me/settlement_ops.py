"""Synthetic settlement-003 Operations & Longevity contribution emitter and checker.

AI-assisted personal hobby and learning module. All drone performer capacities
and maintenance, pre-flight, and aerial spot-inspection task hours are synthetic
and illustrative simulation/R0 concepts only (agent-run; no owner review is
recorded). No flight code, autopilot adapter, PX4/ArduPilot SITL validation, or
flying hardware exists; nothing has flown, and no autonomous outdoor flight,
real-flight safety, regulatory approval, or hardware readiness is claimed.
``BG-001..015`` remain UNRESOLVED, ``sustainability`` remains ``not_assessed``,
and ``deep-space-ship`` remains ``exploratory_deferred``.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement_ops emit-settlement-003 --out examples/settlement-003/operations-contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_ops check
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import sys
from typing import Any

from follow_me import settlement_operations as ops

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-003" / "scenario.json"
DEFAULT_SETTLEMENT_002_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_CONTRIBUTION_PATH = (
    ROOT / "examples" / "settlement-003" / "operations-contribution.json"
)
VENDORED_VALIDATOR_PATH = Path(__file__).resolve().parent / "settlement_operations.py"

EXPECTED_SCENARIO_BYTES = 11221
EXPECTED_SCENARIO_SHA256 = (
    "c5ec0463af9f6ed752ff8cb39713ca837bd8c80b98f7d0114fa46f3c4c8219c6"
)
EXPECTED_VALIDATOR_BYTES = 43666
EXPECTED_VALIDATOR_SHA256 = (
    "fb45a5010c0db2917913efa9fc7dfab8d63b81b9a0612ff7718751b9122ec402"
)

DEFAULT_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_ops emit-settlement-003 "
    "--out examples/settlement-003/operations-contribution.json"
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

DISCLAIMER = (
    "AI-assisted personal hobby and learning operations contribution for "
    "follow-me-drone-agent (zone: drone-ops). All drone performer capacities "
    "and maintenance, pre-flight, and spot-inspection task hours are synthetic "
    "and illustrative simulation/R0 concepts only (agent-run; no owner review "
    "is recorded). No flight code, autopilot adapter, PX4/ArduPilot SITL "
    "validation, or flying hardware exists; nothing has flown, and no "
    "autonomous outdoor flight, safety, regulatory, or hardware readiness is "
    "claimed. BG-001..015 remain UNRESOLVED, sustainability remains "
    "not_assessed, and deep-space-ship remains exploratory_deferred."
)

LONGEVITY_NOTE = (
    "follow-me-drone-agent models synthetic follow-control, offline "
    "survey-replay bookkeeping, BOM/cost analysis, and unprinted "
    "OpenSCAD/airframe planning for aerial drone operations rather than "
    "biological aging hallmarks directly; longevity evidence and biological "
    "modeling links are authored in the bio-lab, gene-editing-evidence, "
    "medical-research, neonatal-support-research, and training-center "
    "repositories."
)

GATES: tuple[str, ...] = (
    (
        "Owner review and approval of synthetic settlement-003 operations "
        "contribution, weekly flight-hour assumptions, and maintenance/"
        "pre-flight task estimates pending (AI-assisted personal hobby and "
        "learning prototype; no owner review recorded)."
    ),
    (
        "BG-001..015 remain UNRESOLVED (human authority required) and "
        "sustainability remains not_assessed across all 9 settlement-003 sites."
    ),
    (
        "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, "
        "bench thrust-stand power measurement, or flying hardware exists; "
        "nothing has flown and no autonomous outdoor flight, real-flight "
        "safety, regulatory approval, or hardware readiness is claimed."
    ),
    (
        "Safety plan gates in docs/safety.md (SITL, autopilot-enforced "
        "geofence, bench-tested manual kill path, bystander clearance, rider "
        "consent, and human review of hardware changes) remain open."
    ),
    (
        "All four OpenSCAD printable parts in cad/parts.json remain status: "
        "unprinted (R2 slicer estimates only under an assumed printer profile; "
        "no physical R3/R4 prints or measurements exist)."
    ),
    (
        "Physical environment boundaries remain enforced: vacuum sites "
        "(moon-subsurface, satellite-platform, deep-space-ship), subsea "
        "earth-underwater, and microgravity orbital-station have no multirotor "
        "drone capabilities; mars-subsurface carries an explicit 0 h/week R0 "
        "exploratory entry pending a thin-CO2 rotorcraft redesign; "
        "deep-space-ship remains exploratory_deferred."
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
            "Hosts the canonical settlement-003 scenario contract, validator, "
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
            "Provides fabrication-bay 3D-printing and workshop maintenance "
            "capacity for unprinted CAD/airframe spares and bench repairs."
        ),
    },
    {
        "on_repo": "rural-florida-agriculture",
        "reason": (
            "Primary terrestrial field-site (earth-surface-rural-florida) "
            "consumer of supervised aerial survey, perimeter spot-inspection, "
            "and crop-scouting sorties."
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


def load_scenario_v3(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify the vendored settlement-003 scenario."""
    raw = path.read_bytes()
    actual_sha = ops.sha256_bytes(raw)
    if verify_pin:
        if len(raw) != EXPECTED_SCENARIO_BYTES:
            raise ops.OperationsError(
                f"{path}: byte-length mismatch (expected {EXPECTED_SCENARIO_BYTES}, "
                f"got {len(raw)})"
            )
        if actual_sha != EXPECTED_SCENARIO_SHA256:
            raise ops.OperationsError(
                f"{path}: SHA-256 mismatch (expected {EXPECTED_SCENARIO_SHA256}, "
                f"got {actual_sha})"
            )
    return ops.load_scenario(path)


def _extract_settlement_002_drone_weekly_hours(
    settlement_002_path: Path,
) -> dict[str, Decimal]:
    """Derive weekly drone flight hours (7 * min/day / 60) from settlement-002."""
    obj, _ = ops.load_strict_json(settlement_002_path)
    if not isinstance(obj, dict) or obj.get("schema") != "settlement-contribution/2":
        raise ops.OperationsError(
            f"expected settlement-contribution/2 object at {settlement_002_path}"
        )
    if obj.get("repo") != REPO_NAME:
        raise ops.OperationsError(
            f"expected repo {REPO_NAME!r} in {settlement_002_path}, got {obj.get('repo')!r}"
        )
    profiles = obj.get("site_profiles")
    if not isinstance(profiles, list):
        raise ops.OperationsError(f"{settlement_002_path}: missing site_profiles list")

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
        "hours_per_week": ops.fmt_decimal(hours_per_week),
        "readiness": "R0",
        "status": status,
        "source_ref": source_ref,
    }


def build_operations_contribution(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    settlement_002_path: Path = DEFAULT_SETTLEMENT_002_PATH,
    repo_root: Path | None = ROOT,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build follow-me-drone-agent's canonical operations-contribution/1 object."""
    scenario, scenario_sha = load_scenario_v3(
        scenario_path, verify_pin=verify_scenario_pin
    )
    s2_weekly = _extract_settlement_002_drone_weekly_hours(settlement_002_path)

    for required_s2_site in ("earth-subsurface", "sky-island", "mars-subsurface"):
        if required_s2_site not in s2_weekly:
            raise ops.OperationsError(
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
        # low-density rotorcraft redesign. Vacuum, subsea, and orbital microgravity
        # sites intentionally have no drone capability entries.
        _make_drone_capability(
            "mars-subsurface",
            MARS_EXPLORATORY_HOURS_PER_WEEK,
            "declared_assumption",
            s2_relref,
        ),
    ]

    active_sites = list(ACTIVE_DRONE_SITES)
    tasks = [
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
            "hours_per_week": ops.fmt_decimal(BATTERY_PROP_MAINT_HOURS_PER_WEEK),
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
            "hours_per_week": ops.fmt_decimal(PREFLIGHT_CHECKS_HOURS_PER_WEEK),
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
            "hours_per_week": ops.fmt_decimal(
                PERIMETER_SPOT_INSPECTION_HOURS_PER_WEEK
            ),
            "status": "declared_assumption",
            "source_ref": "examples/farm-screenhouse-yard-survey.gpx",
            "longevity_hallmarks": [],
        },
    ]

    contribution = ops.canonicalize_contribution(
        {
            "schema": ops.CONTRIBUTION_SCHEMA,
            "scenario_id": scenario["scenario_id"],
            "scenario_sha256": scenario_sha,
            "repo": REPO_NAME,
            "zone_id": ZONE_ID,
            "generated_by": DEFAULT_GENERATED_BY,
            "disclaimer": DISCLAIMER,
            "tasks": tasks,
            "capabilities": capabilities,
            "longevity_links": [],
            "longevity_note": LONGEVITY_NOTE,
            "gates": list(GATES),
            "dependencies": [dict(dep) for dep in DEPENDENCIES],
        }
    )

    errors = ops.validate_contribution(
        contribution, scenario, scenario_sha, repo_root=repo_root
    )
    if errors:
        raise ops.OperationsError(
            "built invalid settlement-003 contribution: " + "; ".join(errors)
        )
    return contribution


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise ops.OperationsError(f"refusing to write through symlink path: {path}")


def _cmd_emit_settlement_003(args: argparse.Namespace) -> int:
    try:
        contribution = build_operations_contribution(
            scenario_path=args.scenario,
            settlement_002_path=args.settlement_002,
            repo_root=args.repo_root,
        )
        payload = ops.canonical_json_bytes(contribution)
        if args.out is not None:
            _check_safe_output_path(args.out)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(payload)
            if args.json:
                sys.stdout.write(payload.decode("utf-8"))
            else:
                print(
                    f"Wrote {args.out} ({len(payload)} bytes, "
                    f"sha256={ops.sha256_bytes(payload)})"
                )
        else:
            sys.stdout.write(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_ops emit-settlement-003: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        validator_raw = VENDORED_VALIDATOR_PATH.read_bytes()
        if (
            len(validator_raw) != EXPECTED_VALIDATOR_BYTES
            or ops.sha256_bytes(validator_raw) != EXPECTED_VALIDATOR_SHA256
        ):
            raise ops.OperationsError(
                f"{VENDORED_VALIDATOR_PATH}: vendored validator digest mismatch "
                f"(expected {EXPECTED_VALIDATOR_SHA256}, "
                f"got {ops.sha256_bytes(validator_raw)})"
            )
        scenario, scenario_sha = load_scenario_v3(args.scenario, verify_pin=True)
        expected = ops.canonical_json_bytes(
            build_operations_contribution(
                scenario_path=args.scenario,
                settlement_002_path=args.settlement_002,
                repo_root=args.repo_root,
            )
        )
        committed_obj, actual = ops.load_strict_json(args.file)
        if actual != expected:
            raise ops.OperationsError(
                f"{args.file} differs from deterministic emitter output "
                f"(actual sha256={ops.sha256_bytes(actual)}, "
                f"expected sha256={ops.sha256_bytes(expected)})"
            )
        errors = ops.validate_contribution(
            committed_obj, scenario, scenario_sha, repo_root=args.repo_root
        )
        if errors:
            raise ops.OperationsError("; ".join(errors))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_ops check: {exc}", file=sys.stderr)
        return 1
    print(
        f"OK: {args.file} matches deterministic settlement-003 contribution "
        f"({len(expected)} bytes, sha256={ops.sha256_bytes(expected)})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the settlement-003 operations CLI argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Emit and verify follow-me-drone-agent's synthetic settlement-003 "
            "operations-contribution/1 JSON."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_emit = sub.add_parser(
        "emit-settlement-003",
        help="Emit canonical operations-contribution/1 JSON for settlement-003.",
    )
    p_emit.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-003 scenario.json.",
    )
    p_emit.add_argument(
        "--settlement-002",
        type=Path,
        default=DEFAULT_SETTLEMENT_002_PATH,
        help="Path to settlement-002 contribution.json for derived flight hours.",
    )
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
    p_emit.set_defaults(func=_cmd_emit_settlement_003)

    p_check = sub.add_parser(
        "check",
        help="Verify committed settlement-003 JSON matches deterministic emitter output.",
    )
    p_check.add_argument(
        "file",
        type=Path,
        nargs="?",
        default=DEFAULT_CONTRIBUTION_PATH,
        help=(
            "Contribution JSON path to check "
            "(default: examples/settlement-003/operations-contribution.json)."
        ),
    )
    p_check.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-003 scenario.json.",
    )
    p_check.add_argument(
        "--settlement-002",
        type=Path,
        default=DEFAULT_SETTLEMENT_002_PATH,
        help="Path to settlement-002 contribution.json.",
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

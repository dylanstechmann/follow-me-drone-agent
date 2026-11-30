"""Aggregate synthetic multi-vehicle fleet coverage over the pinned survey fixtures.

This module is aggregate bookkeeping only. It replays the fixed invented
fixtures through the same offline point-model diagnostics as
``follow_me.survey_receipt``, assigns each a deterministic synthetic vehicle
ID, and writes one fleet document. It never controls a vehicle or a flight,
never resolves a human gate, and never marks a survey with unlocated skipped
points as confirmed.
"""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

from follow_me.survey_receipt import (
    DEFAULT_GAP_THRESHOLD_S,
    FIXTURES,
    survey_coverage,
    survey_evidence,
    survey_receipt,
)


FLEET_SCHEMA = "follow-me-synthetic-fleet-coverage/1"
MAX_FLEET_BYTES = 16_384
VEHICLE_ID_PREFIX = "synthetic-vehicle-"
FLEET_SCOPE = (
    "Fleet aggregate replay of invented survey fixtures with deterministic "
    "synthetic vehicle IDs. No real survey, physical-clearance, flight-safety, "
    "or fleet-autonomy evidence."
)


def _vehicle_id(index: int) -> str:
    return f"{VEHICLE_ID_PREFIX}{index:02d}"


def _vehicle_entry(index: int, fixture: str) -> dict:
    coverage = survey_coverage(fixture)
    evidence = survey_evidence(survey_receipt(fixture))
    skipped = coverage["skipped"]
    return {
        "vehicle_id": _vehicle_id(index),
        "fixture_id": coverage["fixture_id"],
        "domain_target": coverage["domain_target"],
        "receipt_sha256": evidence["receipt_sha256"],
        "evidence_sha256": coverage["evidence_sha256"],
        "gpx_sha256": coverage["gpx_sha256"],
        "fixes": coverage["fixes"],
        "skipped": skipped,
        "duration_s": coverage["duration_s"],
        "gap_threshold_s": coverage["gap_threshold_s"],
        "max_inter_fix_gap_s": coverage["max_inter_fix_gap_s"],
        "gap_count_over_threshold": coverage["gap_count_over_threshold"],
        "has_unlocated_skips": coverage["has_unlocated_skips"],
        "coverage_confirmed": skipped == 0,
        "aggregate_only_scope": True,
    }


def fleet_coverage() -> dict:
    """Return one deterministic aggregate fleet document over the fixed fixtures."""
    vehicles = [
        _vehicle_entry(index, fixture)
        for index, fixture in enumerate(FIXTURES, start=1)
    ]
    return {
        "schema": FLEET_SCHEMA,
        "synthetic": True,
        "gap_threshold_s": DEFAULT_GAP_THRESHOLD_S,
        "vehicles": vehicles,
        "fleet_totals": {
            "vehicle_count": len(vehicles),
            "fixes": sum(vehicle["fixes"] for vehicle in vehicles),
            "skipped": sum(vehicle["skipped"] for vehicle in vehicles),
            "duration_s": round(
                sum(vehicle["duration_s"] for vehicle in vehicles), 3
            ),
            "gap_count_over_threshold": sum(
                vehicle["gap_count_over_threshold"] for vehicle in vehicles
            ),
            "max_inter_fix_gap_s": max(
                vehicle["max_inter_fix_gap_s"] for vehicle in vehicles
            ),
            "vehicles_with_unlocated_skips": sum(
                1 for vehicle in vehicles if vehicle["has_unlocated_skips"]
            ),
            "vehicles_coverage_confirmed": sum(
                1 for vehicle in vehicles if vehicle["coverage_confirmed"]
            ),
        },
        "controls_robot_or_flight": False,
        "resolves_human_gate": False,
        "physical_operation_authorized": False,
        "fleet_autonomy_validated": False,
        "aggregate_only_scope": True,
        "scope": FLEET_SCOPE,
    }


def _fleet_text(fleet: dict) -> bytes:
    payload = (
        json.dumps(fleet, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(payload) > MAX_FLEET_BYTES:
        raise ValueError("fleet document exceeds the write bound")
    return payload


def _write_fleet(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o644)
    except FileExistsError as exc:
        raise ValueError("fleet document destination already exists") from exc
    except OSError as exc:
        raise ValueError("fleet document destination could not be created") from exc
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("fleet document destination must be a regular file")
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise ValueError("fleet document write made no progress")
            view = view[written:]
    finally:
        os.close(descriptor)


def _summary_text(fleet: dict) -> str:
    totals = fleet["fleet_totals"]
    return (
        "fleet coverage: {vehicle_count} synthetic vehicles, {fixes} fixes, "
        "{skipped} skipped, {gap_count_over_threshold} gaps over "
        "{gap_threshold_s:g} s, {vehicles_with_unlocated_skips} with unlocated "
        "skips; aggregate-only, no flight control, no gate resolution\n"
    ).format(gap_threshold_s=fleet["gap_threshold_s"], **totals)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, metavar="PATH",
        help="write the aggregate-only synthetic fleet document to a new file",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="print the complete fleet document JSON to standard output",
    )
    args = parser.parse_args(argv)
    try:
        fleet = fleet_coverage()
        payload = _fleet_text(fleet)
        _write_fleet(args.out, payload)
    except (OSError, ValueError) as exc:
        print(f"fleet survey: {exc}", file=sys.stderr)
        return 1
    if args.json:
        sys.stdout.write(payload.decode("utf-8"))
    else:
        sys.stdout.write(_summary_text(fleet))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

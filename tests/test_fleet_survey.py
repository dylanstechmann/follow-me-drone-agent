"""Aggregate-only multi-vehicle fleet coverage over the pinned survey fixtures."""

import json
from pathlib import Path
import re

import pytest

from follow_me import fleet_survey, survey_receipt


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RECEIPT_SHA256 = "6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272"
DEFAULT_EVIDENCE_SHA256 = "e75cb33acd935201ad55d92549a81b07e7c70f14111c198fe1cb1ad7e2efe973"

FLEET_FIELDS = {
    "schema",
    "synthetic",
    "gap_threshold_s",
    "vehicles",
    "fleet_totals",
    "controls_robot_or_flight",
    "resolves_human_gate",
    "physical_operation_authorized",
    "fleet_autonomy_validated",
    "aggregate_only_scope",
    "scope",
}

VEHICLE_FIELDS = {
    "vehicle_id",
    "fixture_id",
    "domain_target",
    "receipt_sha256",
    "evidence_sha256",
    "gpx_sha256",
    "fixes",
    "skipped",
    "duration_s",
    "gap_threshold_s",
    "max_inter_fix_gap_s",
    "gap_count_over_threshold",
    "has_unlocated_skips",
    "coverage_confirmed",
    "aggregate_only_scope",
}

TOTAL_FIELDS = {
    "vehicle_count",
    "fixes",
    "skipped",
    "duration_s",
    "gap_count_over_threshold",
    "max_inter_fix_gap_s",
    "vehicles_with_unlocated_skips",
    "vehicles_coverage_confirmed",
}

FORBIDDEN_KEYS = {
    "tick", "ticks", "world", "readings", "route", "routes", "coordinate",
    "coordinates", "lat", "lon", "latitude", "longitude", "filename",
    "file_name", "path", "relative_path", "absolute_path", "timestamp",
    "time", "datetime", "date",
}


def _assert_aggregate_only(payload):
    def check(value):
        if isinstance(value, dict):
            for key, child in value.items():
                assert key.lower() not in FORBIDDEN_KEYS
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
        elif isinstance(value, str):
            assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value)
            assert ".gpx" not in value and ".trace.json" not in value
            assert "examples/" not in value and "/workspace/" not in value

    check(payload)


def test_fleet_document_shape_flags_vehicle_ids_and_totals():
    fleet = fleet_survey.fleet_coverage()
    assert set(fleet) == FLEET_FIELDS
    assert fleet["schema"] == "follow-me-synthetic-fleet-coverage/1"
    assert fleet["schema"] == fleet_survey.FLEET_SCHEMA
    assert fleet["synthetic"] is True
    assert fleet["gap_threshold_s"] == 2.0
    assert fleet["controls_robot_or_flight"] is False
    assert fleet["resolves_human_gate"] is False
    assert fleet["physical_operation_authorized"] is False
    assert fleet["fleet_autonomy_validated"] is False
    assert fleet["aggregate_only_scope"] is True

    vehicles = fleet["vehicles"]
    assert [vehicle["vehicle_id"] for vehicle in vehicles] == [
        "synthetic-vehicle-01", "synthetic-vehicle-02", "synthetic-vehicle-03",
    ]
    assert [vehicle["fixture_id"] for vehicle in vehicles] == [
        spec.fixture_id for spec in survey_receipt.FIXTURES.values()
    ]
    for vehicle in vehicles:
        assert set(vehicle) == VEHICLE_FIELDS
        assert vehicle["aggregate_only_scope"] is True

    totals = fleet["fleet_totals"]
    assert set(totals) == TOTAL_FIELDS
    assert totals["vehicle_count"] == len(vehicles) == 3
    assert totals["fixes"] == sum(vehicle["fixes"] for vehicle in vehicles)
    assert totals["skipped"] == sum(vehicle["skipped"] for vehicle in vehicles)
    assert totals["duration_s"] == round(
        sum(vehicle["duration_s"] for vehicle in vehicles), 3
    )
    assert totals["gap_count_over_threshold"] == sum(
        vehicle["gap_count_over_threshold"] for vehicle in vehicles
    )
    assert totals["max_inter_fix_gap_s"] == max(
        vehicle["max_inter_fix_gap_s"] for vehicle in vehicles
    )
    assert totals["vehicles_with_unlocated_skips"] == sum(
        1 for vehicle in vehicles if vehicle["has_unlocated_skips"]
    )
    assert totals["vehicles_coverage_confirmed"] == sum(
        1 for vehicle in vehicles if vehicle["coverage_confirmed"]
    )
    _assert_aggregate_only(fleet)


def test_per_vehicle_entries_match_individual_coverage_outputs():
    fleet = fleet_survey.fleet_coverage()
    for index, fixture in enumerate(survey_receipt.FIXTURES, start=1):
        coverage = survey_receipt.survey_coverage(fixture)
        receipt = survey_receipt.survey_receipt(fixture)
        evidence = survey_receipt.survey_evidence(receipt)
        vehicle = fleet["vehicles"][index - 1]
        assert vehicle["vehicle_id"] == f"synthetic-vehicle-{index:02d}"
        assert vehicle["fixture_id"] == coverage["fixture_id"]
        assert vehicle["domain_target"] == coverage["domain_target"]
        assert vehicle["receipt_sha256"] == evidence["receipt_sha256"]
        assert vehicle["evidence_sha256"] == coverage["evidence_sha256"]
        assert vehicle["gpx_sha256"] == coverage["gpx_sha256"]
        for key in (
            "fixes", "skipped", "duration_s", "gap_threshold_s",
            "max_inter_fix_gap_s", "gap_count_over_threshold",
            "has_unlocated_skips",
        ):
            assert vehicle[key] == coverage[key]
        assert vehicle["coverage_confirmed"] is (coverage["skipped"] == 0)


def test_pinned_default_digests_survive_fleet_aggregation_and_stay_deterministic():
    fleet = fleet_survey.fleet_coverage()
    first = fleet["vehicles"][0]
    assert first["fixture_id"] == "bunker-corridor-survey"
    assert first["receipt_sha256"] == DEFAULT_RECEIPT_SHA256
    assert first["evidence_sha256"] == DEFAULT_EVIDENCE_SHA256
    assert fleet_survey.fleet_coverage() == fleet
    assert fleet_survey._fleet_text(fleet) == fleet_survey._fleet_text(
        fleet_survey.fleet_coverage()
    )


def test_gap_fixture_never_marked_confirmed():
    fleet = fleet_survey.fleet_coverage()
    by_fixture = {vehicle["fixture_id"]: vehicle for vehicle in fleet["vehicles"]}
    gap = by_fixture["bunker-corridor-gap-survey"]
    assert gap["skipped"] > 0
    assert gap["has_unlocated_skips"] is True
    assert gap["coverage_confirmed"] is False
    assert gap["gap_count_over_threshold"] >= 1
    assert gap["max_inter_fix_gap_s"] > fleet["gap_threshold_s"]
    for vehicle in fleet["vehicles"]:
        if vehicle["has_unlocated_skips"]:
            assert vehicle["coverage_confirmed"] is False
    assert fleet["fleet_totals"]["vehicles_with_unlocated_skips"] == 1
    assert fleet["fleet_totals"]["vehicles_coverage_confirmed"] == 2


def test_cli_json_stdout_matches_written_file_and_is_deterministic(tmp_path, capsys):
    first_path = tmp_path / "fleet-a.json"
    assert fleet_survey.main(["--out", str(first_path), "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == fleet_survey.fleet_coverage()
    assert captured.out.encode("utf-8") == first_path.read_bytes()

    second_path = tmp_path / "fleet-b.json"
    assert fleet_survey.main(["--out", str(second_path), "--json"]) == 0
    second = capsys.readouterr()
    assert second.err == ""
    assert second.out == captured.out
    assert second_path.read_bytes() == first_path.read_bytes()


def test_cli_summary_stdout_without_json_is_stable(tmp_path, capsys):
    path = tmp_path / "fleet.json"
    assert fleet_survey.main(["--out", str(path)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith("fleet coverage: 3 synthetic vehicles")
    assert "with unlocated skips" in captured.out
    assert "no flight control" in captured.out
    assert json.loads(path.read_text(encoding="utf-8")) == fleet_survey.fleet_coverage()

    path_again = tmp_path / "fleet-again.json"
    assert fleet_survey.main(["--out", str(path_again)]) == 0
    assert capsys.readouterr().out == captured.out


def test_cli_refuses_existing_destination(tmp_path, capsys):
    destination = tmp_path / "fleet.json"
    destination.write_bytes(b"keep this archive")
    assert fleet_survey.main(["--out", str(destination)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "already exists" in captured.err
    assert destination.read_bytes() == b"keep this archive"


def test_cli_refuses_non_file_destination(tmp_path, capsys):
    assert fleet_survey.main(["--out", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err != ""


def test_fleet_fails_closed_on_tampered_default_fixture(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "survey.gpx"
    raw = (ROOT / "examples" / "bunker-corridor-survey.gpx").read_bytes()
    fixture.write_bytes(raw + b" ")
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    with pytest.raises(ValueError, match="does not match"):
        fleet_survey.fleet_coverage()
    out = tmp_path / "fleet.json"
    assert fleet_survey.main(["--out", str(out)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "does not match" in captured.err
    assert not out.exists()


def test_fleet_fails_closed_on_tampered_gap_fixture(tmp_path, monkeypatch):
    examples = tmp_path / "examples"
    examples.mkdir()
    for spec in survey_receipt.FIXTURES.values():
        (examples / spec.filename).write_bytes(
            (ROOT / "examples" / spec.filename).read_bytes()
        )
    gap = examples / "bunker-corridor-gap-survey.gpx"
    gap.write_bytes(gap.read_bytes() + b" ")
    monkeypatch.setattr(survey_receipt, "_EXAMPLES", examples)
    monkeypatch.setattr(
        survey_receipt, "FIXTURE", examples / "bunker-corridor-survey.gpx"
    )
    with pytest.raises(ValueError, match="does not match"):
        fleet_survey.fleet_coverage()


def test_fleet_write_is_bounded():
    fleet = fleet_survey.fleet_coverage()
    fleet["scope"] = "x" * fleet_survey.MAX_FLEET_BYTES
    with pytest.raises(ValueError, match="write bound"):
        fleet_survey._fleet_text(fleet)

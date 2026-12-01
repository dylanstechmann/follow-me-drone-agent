"""Agriculture-yard coverage gap: one contiguous unlocated loss in the farm yard.

The additive farm gap fixture replays through the same receipt/coverage path as
the bunker gap fixtures while targeting the agriculture-yard domain. Its two
skipped points are unlocated, so the aggregate stays unconfirmed and exposes no
per-skip location information: an aggregate count alone cannot localize the
loss or confirm yard coverage.
"""

import hashlib
import json
from pathlib import Path
import re

import pytest

from follow_me import fleet_survey, survey_receipt
from follow_me.recording import read_gpx


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"

FARM_GAP = "farm-screenhouse-yard-gap"
FARM_GAP_FILENAME = "farm-screenhouse-yard-gap-survey.gpx"
FARM_GAP_SHA256_LF = "54a8e3baabcdcc99a813410fe4e4c8e394c34808549d35d6b13c8df43757365c"
FARM_GAP_GAPS = [1.0, 1.0, 1.0, 1.0, 3.0, 1.0, 1.0, 1.0, 1.0, 1.0]
PINNED_FLEET_FIXTURE_IDS = (
    "bunker-corridor-survey",
    "bunker-corridor-gap-survey",
    "farm-screenhouse-yard-survey",
)
FORBIDDEN_KEYS = {
    "tick", "ticks", "world", "readings", "route", "routes", "coordinate",
    "coordinates", "lat", "lon", "latitude", "longitude", "filename",
    "file_name", "path", "relative_path", "absolute_path", "timestamp",
    "time", "datetime", "date",
}


def _fixture_text(name):
    spec = survey_receipt.ALL_FIXTURES[name]
    return (EXAMPLES / spec.filename).read_text(encoding="utf-8")


def _gap_vector(name):
    rec = read_gpx(_fixture_text(name))
    gaps = [round(b.t - a.t, 3) for a, b in zip(rec.fixes, rec.fixes[1:])]
    return rec, gaps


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


def test_farm_gap_fixture_is_pinned_synthetic_and_declares_invented_provenance():
    raw = (EXAMPLES / FARM_GAP_FILENAME).read_bytes()
    assert b"\r" not in raw
    assert hashlib.sha256(raw).hexdigest() == FARM_GAP_SHA256_LF
    assert survey_receipt.ALL_FIXTURES[FARM_GAP].sha256_lf == FARM_GAP_SHA256_LF
    assert survey_receipt.FIXTURES.get(FARM_GAP) is None  # fleet registry unchanged
    text = raw.decode("utf-8")
    assert "synthetic" in text.lower()
    assert "not a flight" in text.lower()
    assert "no real place" in text.lower()
    assert "rural-florida-agriculture" in text


def test_farm_gap_fixture_replays_with_bounded_invented_offsets():
    rec, gaps = _gap_vector(FARM_GAP)
    assert len(rec.fixes) == 11
    assert rec.skipped == 2
    assert gaps == FARM_GAP_GAPS
    assert rec.fixes[-1].t > rec.fixes[0].t
    for fix in rec.fixes:
        assert abs(fix.east) <= 600.0
        assert abs(fix.north) <= 600.0


def test_farm_gap_coverage_reports_one_unlocated_loss_and_stays_unconfirmed():
    coverage = survey_receipt.survey_coverage(FARM_GAP)
    assert coverage["domain_target"] == "agriculture-yard"
    assert coverage["fixes"] == 11
    assert coverage["skipped"] == 2
    assert coverage["gap_threshold_s"] == 2.0
    assert coverage["max_inter_fix_gap_s"] == 3.0
    assert coverage["gap_count_over_threshold"] == 1
    assert coverage["has_unlocated_skips"] is True
    assert coverage["aggregate_only_scope"] is True
    assert coverage["controls_robot_or_flight"] is False
    assert coverage["resolves_human_gate"] is False
    assert (coverage["skipped"] == 0) is False  # the fleet confirmation rule
    vehicle = fleet_survey._vehicle_entry(4, FARM_GAP)
    assert vehicle["has_unlocated_skips"] is True
    assert vehicle["coverage_confirmed"] is False


def test_farm_gap_aggregates_expose_no_per_skip_location_information():
    receipt = survey_receipt.survey_receipt(FARM_GAP)
    evidence = survey_receipt.survey_evidence(receipt)
    coverage = survey_receipt.survey_coverage(FARM_GAP)
    assert receipt["format"] == "follow-me-synthetic-survey-receipt/2"
    assert evidence["schema"] == "follow-me-synthetic-survey-evidence/1"
    assert coverage["schema"] == "follow-me-synthetic-survey-coverage/1"
    assert receipt["fixture_id"] == "farm-screenhouse-yard-gap-survey"
    assert set(receipt["recording"]) == {
        "fixes", "skipped", "accuracy_from", "duration_s", "path_m",
    }
    assert receipt["recording"]["skipped"] == 2
    assert evidence["skipped"] == coverage["skipped"] == 2
    assert coverage["gpx_sha256"] == survey_receipt.ALL_FIXTURES[FARM_GAP].sha256_lf
    assert evidence["boundaries"] == {
        "not_survey_control": True,
        "not_gate_acceptance": True,
        "not_flight_evidence": True,
    }
    for document in (receipt, evidence, coverage):
        _assert_aggregate_only(document)
    assert survey_receipt._receipt_text(receipt) == survey_receipt._receipt_text(
        survey_receipt.survey_receipt(FARM_GAP)
    )


def test_fleet_document_still_pins_only_the_three_original_fixtures():
    fleet = fleet_survey.fleet_coverage()
    assert [vehicle["fixture_id"] for vehicle in fleet["vehicles"]] == list(PINNED_FLEET_FIXTURE_IDS)
    assert fleet["fleet_totals"]["vehicle_count"] == 3
    assert fleet["fleet_totals"]["vehicles_with_unlocated_skips"] == 1
    assert set(survey_receipt.FIXTURES) == {
        "bunker-corridor", "bunker-corridor-gap", "farm-screenhouse-yard",
    }
    assert FARM_GAP in survey_receipt.GAP_DISTRIBUTION_FIXTURES
    assert survey_receipt.FIXTURES.get(FARM_GAP) is None


def test_gitignore_carries_explicit_exception_for_the_farm_gap_fixture():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert f"!/examples/{FARM_GAP_FILENAME}" in lines


def test_cli_replays_farm_gap_fixture_and_writes_checked_coverage(tmp_path, capsys):
    evidence_path = tmp_path / "farm-gap-evidence.json"
    coverage_path = tmp_path / "farm-gap-coverage.json"
    assert survey_receipt.main([
        "--fixture", FARM_GAP,
        "--evidence-out", str(evidence_path),
        "--coverage-out", str(coverage_path),
    ]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["fixture_id"] == "farm-screenhouse-yard-gap-survey"
    assert json.loads(coverage_path.read_text(encoding="utf-8")) == survey_receipt.survey_coverage(FARM_GAP)
    assert survey_receipt.main([
        "--fixture", FARM_GAP, "--check-evidence", str(evidence_path),
    ]) == 0
    assert "manifest matches" in capsys.readouterr().out


def test_farm_gap_fixture_pin_fails_closed_on_tamper(tmp_path, monkeypatch):
    examples = tmp_path / "examples"
    examples.mkdir()
    for spec in survey_receipt.ALL_FIXTURES.values():
        (examples / spec.filename).write_bytes((EXAMPLES / spec.filename).read_bytes())
    monkeypatch.setattr(survey_receipt, "_EXAMPLES", examples)
    monkeypatch.setattr(
        survey_receipt, "FIXTURE", examples / "bunker-corridor-survey.gpx"
    )
    tampered = examples / FARM_GAP_FILENAME
    tampered.write_bytes(tampered.read_bytes() + b" ")
    with pytest.raises(ValueError, match="does not match"):
        survey_receipt.survey_coverage(FARM_GAP)

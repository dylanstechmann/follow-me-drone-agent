"""Clustered vs spread unlocated coverage gaps: identical aggregate counts, no localization.

The two additive gap-distribution fixtures replay to the same aggregate gap
counts while their skip distributions differ. Because the skipped points are
unlocated, both stay unconfirmed and the aggregate documents expose no
per-skip location information: an aggregate count alone cannot localize a gap
or confirm coverage.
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

CLUSTER = "bunker-corridor-gap-cluster"
SPREAD = "bunker-corridor-gap-spread"
FARM_GAP = "farm-screenhouse-yard-gap"
CLUSTER_FILENAME = "bunker-corridor-gap-cluster-survey.gpx"
SPREAD_FILENAME = "bunker-corridor-gap-spread-survey.gpx"
CLUSTER_SHA256_LF = "e48584eeb2f36e14e537f976922e56b5b9d517f22753cad34f0b258360ec5fda"
SPREAD_SHA256_LF = "35d8008ddc0ea45fa601b1d3c5af14c731a5176fdb7f2bc9034cf6e8b595630a"
CLUSTER_GAPS = [1.0, 1.0, 1.0, 3.0, 1.0, 1.0, 1.0, 1.0, 1.0]
SPREAD_GAPS = [1.0, 1.0, 1.0, 3.0, 1.0, 2.0, 1.0, 1.0, 1.0]
SHARED_GAP_COUNTS = {
    "fixes": 10,
    "skipped": 2,
    "gap_threshold_s": 2.0,
    "gap_count_over_threshold": 1,
    "max_inter_fix_gap_s": 3.0,
}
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


def test_new_fixtures_are_pinned_synthetic_and_declare_invented_provenance():
    for name, filename, digest in (
        (CLUSTER, CLUSTER_FILENAME, CLUSTER_SHA256_LF),
        (SPREAD, SPREAD_FILENAME, SPREAD_SHA256_LF),
    ):
        raw = (EXAMPLES / filename).read_bytes()
        assert b"\r" not in raw
        assert hashlib.sha256(raw).hexdigest() == digest
        assert survey_receipt.ALL_FIXTURES[name].sha256_lf == digest
        assert survey_receipt.FIXTURES.get(name) is None  # fleet registry unchanged
        text = raw.decode("utf-8")
        assert "synthetic" in text.lower()
        assert "not a flight" in text.lower()
        assert "no real place" in text.lower()


def test_new_fixtures_replay_with_bounded_invented_offsets():
    for name in (CLUSTER, SPREAD):
        rec, _ = _gap_vector(name)
        assert len(rec.fixes) == 10
        assert rec.skipped == 2
        assert rec.fixes[-1].t > rec.fixes[0].t
        for fix in rec.fixes:
            assert abs(fix.east) <= 600.0
            assert abs(fix.north) <= 600.0


def test_identical_aggregate_gap_counts_hide_different_skip_distributions():
    _, cluster_gaps = _gap_vector(CLUSTER)
    _, spread_gaps = _gap_vector(SPREAD)
    assert cluster_gaps == CLUSTER_GAPS
    assert spread_gaps == SPREAD_GAPS
    assert cluster_gaps != spread_gaps  # one contiguous loss vs two isolated losses

    cluster = survey_receipt.survey_coverage(CLUSTER)
    spread = survey_receipt.survey_coverage(SPREAD)
    for key, expected in SHARED_GAP_COUNTS.items():
        assert cluster[key] == spread[key] == expected
    for coverage in (cluster, spread):
        assert "gaps" not in coverage
        assert all(not isinstance(value, (list, dict)) for value in coverage.values())


def test_unlocated_skips_leave_both_distributions_unconfirmed():
    for name in (CLUSTER, SPREAD):
        coverage = survey_receipt.survey_coverage(name)
        assert coverage["skipped"] > 0
        assert coverage["has_unlocated_skips"] is True
        assert coverage["aggregate_only_scope"] is True
        assert coverage["controls_robot_or_flight"] is False
        assert coverage["resolves_human_gate"] is False
        assert (coverage["skipped"] == 0) is False  # the fleet confirmation rule
        vehicle = fleet_survey._vehicle_entry(4, name)
        assert vehicle["has_unlocated_skips"] is True
        assert vehicle["coverage_confirmed"] is False


def test_aggregate_receipts_expose_no_per_skip_location_information():
    for name in (CLUSTER, SPREAD):
        receipt = survey_receipt.survey_receipt(name)
        evidence = survey_receipt.survey_evidence(receipt)
        coverage = survey_receipt.survey_coverage(name)
        assert receipt["format"] == "follow-me-synthetic-survey-receipt/2"
        assert evidence["schema"] == "follow-me-synthetic-survey-evidence/1"
        assert coverage["schema"] == "follow-me-synthetic-survey-coverage/1"
        assert set(receipt["recording"]) == {
            "fixes", "skipped", "accuracy_from", "duration_s", "path_m",
        }
        assert isinstance(coverage["skipped"], int)
        assert receipt["recording"]["skipped"] == 2
        assert evidence["skipped"] == coverage["skipped"] == 2
        assert coverage["gpx_sha256"] == survey_receipt.ALL_FIXTURES[name].sha256_lf
        assert evidence["boundaries"] == {
            "not_survey_control": True,
            "not_gate_acceptance": True,
            "not_flight_evidence": True,
        }
        for document in (receipt, evidence, coverage):
            _assert_aggregate_only(document)
        assert survey_receipt._receipt_text(receipt) == survey_receipt._receipt_text(
            survey_receipt.survey_receipt(name)
        )


def test_fleet_document_still_pins_only_the_three_original_fixtures():
    fleet = fleet_survey.fleet_coverage()
    assert [vehicle["fixture_id"] for vehicle in fleet["vehicles"]] == list(PINNED_FLEET_FIXTURE_IDS)
    assert fleet["fleet_totals"]["vehicle_count"] == 3
    assert fleet["fleet_totals"]["vehicles_with_unlocated_skips"] == 1
    assert set(survey_receipt.FIXTURES) == {
        "bunker-corridor", "bunker-corridor-gap", "farm-screenhouse-yard",
    }
    assert tuple(survey_receipt.ALL_FIXTURES) == tuple(survey_receipt.FIXTURE_NAMES)
    assert set(survey_receipt.GAP_DISTRIBUTION_FIXTURES) == {CLUSTER, SPREAD, FARM_GAP}


def test_gitignore_carries_explicit_exceptions_for_the_new_fixtures():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert f"!/examples/{CLUSTER_FILENAME}" in lines
    assert f"!/examples/{SPREAD_FILENAME}" in lines


def test_cli_replays_new_fixtures_and_writes_checked_coverage(tmp_path, capsys):
    for name, fixture_id in (
        (CLUSTER, "bunker-corridor-gap-cluster-survey"),
        (SPREAD, "bunker-corridor-gap-spread-survey"),
    ):
        evidence_path = tmp_path / f"{name}-evidence.json"
        coverage_path = tmp_path / f"{name}-coverage.json"
        assert survey_receipt.main([
            "--fixture", name,
            "--evidence-out", str(evidence_path),
            "--coverage-out", str(coverage_path),
        ]) == 0
        captured = capsys.readouterr()
        assert captured.err == ""
        assert json.loads(captured.out)["fixture_id"] == fixture_id
        assert json.loads(coverage_path.read_text(encoding="utf-8")) == survey_receipt.survey_coverage(name)
        assert survey_receipt.main([
            "--fixture", name, "--check-evidence", str(evidence_path),
        ]) == 0
        assert "manifest matches" in capsys.readouterr().out


def test_new_fixture_pin_fails_closed_on_tamper(tmp_path, monkeypatch):
    examples = tmp_path / "examples"
    examples.mkdir()
    for spec in survey_receipt.ALL_FIXTURES.values():
        (examples / spec.filename).write_bytes((EXAMPLES / spec.filename).read_bytes())
    monkeypatch.setattr(survey_receipt, "_EXAMPLES", examples)
    monkeypatch.setattr(
        survey_receipt, "FIXTURE", examples / "bunker-corridor-survey.gpx"
    )
    tampered = examples / CLUSTER_FILENAME
    tampered.write_bytes(tampered.read_bytes() + b" ")
    with pytest.raises(ValueError, match="does not match"):
        survey_receipt.survey_coverage(CLUSTER)

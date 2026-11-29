"""Multi-domain synthetic survey fixtures, coverage-gap reporting, and batch handoff export."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from follow_me import handoff, survey_receipt
from follow_me.recording import read_gpx, run_gpx
from follow_me.scenario import trace_scenario


ROOT = Path(__file__).resolve().parents[1]
SURVEY_DOC = ROOT / "docs" / "survey-replay.md"
SURVEY_DOC_PINNED_SHA256 = "baf10b5c9c3078f51e2c8ab5baed652235e93c3e617e35c85604a7ccb91d225f"
DEFAULT_RECEIPT_SHA256 = "6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272"
DEFAULT_EVIDENCE_SHA256 = "e75cb33acd935201ad55d92549a81b07e7c70f14111c198fe1cb1ad7e2efe973"

COVERAGE_FIELDS = {
    "schema",
    "fixture_id",
    "domain_target",
    "gpx_sha256",
    "evidence_sha256",
    "fixes",
    "skipped",
    "duration_s",
    "gap_threshold_s",
    "max_inter_fix_gap_s",
    "gap_count_over_threshold",
    "has_unlocated_skips",
    "aggregate_only_scope",
    "controls_robot_or_flight",
    "resolves_human_gate",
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


def test_pinned_survey_replay_doc_and_default_evidence_are_unchanged(tmp_path):
    assert hashlib.sha256(SURVEY_DOC.read_bytes()).hexdigest() == SURVEY_DOC_PINNED_SHA256

    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONDONTWRITEBYTECODE="1")
    evidence_path = tmp_path / "survey-evidence.json"
    emit = subprocess.run(
        [sys.executable, "-m", "follow_me.survey_receipt", "--evidence-out", str(evidence_path)],
        cwd=ROOT, env=env, check=True, capture_output=True,
    )
    assert emit.stderr == b""
    assert len(emit.stdout) == 1276
    assert hashlib.sha256(emit.stdout).hexdigest() == DEFAULT_RECEIPT_SHA256
    assert hashlib.sha256(evidence_path.read_bytes()).hexdigest() == DEFAULT_EVIDENCE_SHA256

    check = subprocess.run(
        [sys.executable, "-m", "follow_me.survey_receipt", "--check-evidence", str(evidence_path)],
        cwd=ROOT, env=env, check=True, capture_output=True,
    )
    assert check.stderr == b""
    assert b"manifest matches" in check.stdout


def test_gitignore_retains_gpx_exclusion_with_explicit_fixture_exceptions():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.gpx" in lines
    assert "*.trace.json" in lines
    assert "!/examples/bunker-corridor-survey.gpx" in lines
    assert "!/examples/bunker-corridor-gap-survey.gpx" in lines
    assert "!/examples/farm-screenhouse-yard-survey.gpx" in lines


@pytest.mark.parametrize(
    "fixture_name, filename, expected_domain, expect_skips",
    [
        ("bunker-corridor", "bunker-corridor-survey.gpx", "bunker-construction", False),
        ("bunker-corridor-gap", "bunker-corridor-gap-survey.gpx", "bunker-construction", True),
        ("farm-screenhouse-yard", "farm-screenhouse-yard-survey.gpx", "agriculture-yard", False),
    ],
)
def test_multidomain_fixtures_replay_offline_strip_coordinates_and_emit_coverage(
    tmp_path, capsys, fixture_name, filename, expected_domain, expect_skips,
):
    path = ROOT / "examples" / filename
    raw_text = path.read_text(encoding="utf-8")
    assert "synthetic" in raw_text.lower()
    assert "not a flight" in raw_text.lower()

    rec = read_gpx(raw_text)
    trace = run_gpx(raw_text)
    trace_json = json.dumps(trace)
    assert '"lat' not in trace_json and '"lon' not in trace_json
    assert "2026-" not in trace_json
    for fix in rec.fixes:
        assert abs(fix.east) <= 600.0
        assert abs(fix.north) <= 600.0

    evidence_path = tmp_path / f"{fixture_name}-evidence.json"
    coverage_path = tmp_path / f"{fixture_name}-coverage.json"
    assert survey_receipt.main([
        "--fixture", fixture_name,
        "--evidence-out", str(evidence_path),
        "--coverage-out", str(coverage_path),
    ]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    receipt = json.loads(captured.out)
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))

    assert survey_receipt.main([
        "--fixture", fixture_name, "--check-evidence", str(evidence_path),
    ]) == 0
    assert "manifest matches" in capsys.readouterr().out

    assert set(coverage) == COVERAGE_FIELDS
    assert coverage["schema"] == survey_receipt.COVERAGE_SCHEMA == "follow-me-synthetic-survey-coverage/1"
    assert coverage["fixture_id"] == receipt["fixture_id"] == evidence["fixture_id"]
    assert coverage["domain_target"] == expected_domain
    assert coverage["gpx_sha256"] == hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert coverage["evidence_sha256"] == hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    assert coverage["fixes"] == len(rec.fixes) == evidence["fixes"]
    assert coverage["skipped"] == rec.skipped == evidence["skipped"]
    assert coverage["duration_s"] == evidence["duration_s"]
    assert coverage["aggregate_only_scope"] is True
    assert coverage["controls_robot_or_flight"] is False
    assert coverage["resolves_human_gate"] is False
    _assert_aggregate_only(evidence)
    _assert_aggregate_only(coverage)

    if expect_skips:
        assert coverage["skipped"] > 0
        assert coverage["has_unlocated_skips"] is True
        assert coverage["max_inter_fix_gap_s"] > 2.0
        assert coverage["gap_count_over_threshold"] >= 1
    else:
        assert coverage["skipped"] == 0
        assert coverage["has_unlocated_skips"] is False
        assert coverage["gap_count_over_threshold"] == 0

    # Deterministic across repeated calls
    assert survey_receipt.survey_coverage(fixture_name) == coverage


def test_farm_fixture_declares_agriculture_and_humanoid_shared_yard_scope():
    text = (ROOT / "examples" / "farm-screenhouse-yard-survey.gpx").read_text(encoding="utf-8")
    assert "rural-florida-agriculture" in text
    assert "humanoid-robotics" in text
    coverage = survey_receipt.survey_coverage("farm-screenhouse-yard")
    assert coverage["domain_target"] == "agriculture-yard"
    assert coverage["fixes"] == 9
    assert coverage["skipped"] == 0
    assert coverage["max_inter_fix_gap_s"] == 2.0


def test_coverage_out_refuses_existing_file_and_check_combinations(tmp_path, capsys):
    existing = tmp_path / "coverage.json"
    existing.write_bytes(b"keep")
    assert survey_receipt.main(["--fixture", "bunker-corridor-gap", "--coverage-out", str(existing)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert existing.read_bytes() == b"keep"

    archive = tmp_path / "receipt.json"
    archive.write_bytes(b"{}")
    assert survey_receipt.main([
        "--check", str(archive), "--coverage-out", str(tmp_path / "new.json"),
    ]) == 1
    assert "cannot be combined" in capsys.readouterr().err


def test_batch_convert_traces_and_presets_emit_valid_multi_job_handoffs(tmp_path, capsys):
    traces = [
        trace_scenario("soccer_land"),
        trace_scenario("indoor_soda"),
        trace_scenario("pennyboard_land", max_frames=2),  # incomplete retrieval: no handoff
    ]
    trace_paths = []
    for index, trace in enumerate(traces, start=1):
        path = tmp_path / f"trace-{index}.json"
        path.write_bytes(handoff.json_bytes(trace))
        trace_paths.append(str(path))

    out_from_files = tmp_path / "batch-files.json"
    assert handoff.main([
        "batch-convert",
        *trace_paths,
        "--due-minute", "10",
        "--stagger-minutes", "5",
        "--sequential",
        "--scenario-id", "shared-yard-batch-01",
        "--job-prefix", "inspect",
        "--output", str(out_from_files),
    ]) == 0
    capsys.readouterr()

    document = json.loads(out_from_files.read_text(encoding="utf-8"))
    assert set(document) == {"schema", "scenarios"}
    assert document["schema"] == handoff.AERIAL_SCHEMA == "synthetic-aerial-handoffs/1"
    assert len(document["scenarios"]) == 1
    scenario = document["scenarios"][0]
    assert set(scenario) == {"id", "jobs", "handoffs"}
    assert scenario["id"] == "shared-yard-batch-01"

    assert scenario["jobs"] == [
        {"id": "inspect-01", "ready_minute": 0, "due_minute": 10},
        {"id": "inspect-02", "ready_minute": 5, "due_minute": 15, "depends_on": ["inspect-01"]},
        {"id": "inspect-03", "ready_minute": 10, "due_minute": 20, "depends_on": ["inspect-02"]},
    ]
    assert scenario["handoffs"] == [
        {"job_id": "inspect-01", "completed_minute": 1, "evidence_recorded": False},
        {"job_id": "inspect-02", "completed_minute": 6, "evidence_recorded": False},
    ]
    for record in scenario["handoffs"]:
        assert record["evidence_recorded"] is False
        assert "evidence_minute" not in record

    out_from_presets = tmp_path / "batch-presets.json"
    assert handoff.main([
        "batch-convert",
        "--presets", "soccer_land", "indoor_soda", "object_sandbox",
        "--due-minute", "8",
        "--stagger-minutes", "4",
        "--sequential",
        "--output", str(out_from_presets),
    ]) == 0
    capsys.readouterr()
    preset_doc = json.loads(out_from_presets.read_text(encoding="utf-8"))
    assert preset_doc["schema"] == "synthetic-aerial-handoffs/1"
    preset_scenario = preset_doc["scenarios"][0]
    assert [job["id"] for job in preset_scenario["jobs"]] == ["job-01", "job-02", "job-03"]
    assert "depends_on" not in preset_scenario["jobs"][0]
    assert preset_scenario["jobs"][1]["depends_on"] == ["job-01"]
    assert preset_scenario["jobs"][2]["depends_on"] == ["job-02"]
    assert len(preset_scenario["handoffs"]) == 3
    assert all(h["evidence_recorded"] is False for h in preset_scenario["handoffs"])

    # Deterministic serialization
    out_from_presets_2 = tmp_path / "batch-presets-2.json"
    assert handoff.main([
        "batch-convert",
        "--presets", "soccer_land", "indoor_soda", "object_sandbox",
        "--due-minute", "8",
        "--stagger-minutes", "4",
        "--sequential",
        "--output", str(out_from_presets_2),
    ]) == 0
    capsys.readouterr()
    assert out_from_presets.read_bytes() == out_from_presets_2.read_bytes()


def test_batch_convert_rejects_follow_presets_controls_flight_and_bad_inputs(tmp_path, capsys):
    with pytest.raises(ValueError, match="controls_flight"):
        handoff.batch_convert_traces([trace_scenario("soccer_land")], due_minute=5, controls_flight=True)

    with pytest.raises(ValueError, match="at least one"):
        handoff.batch_convert_traces([], due_minute=5)

    out = tmp_path / "bad.json"
    assert handoff.main([
        "batch-convert", "--presets", "follow_ride", "--due-minute", "5", "--output", str(out),
    ]) == 2
    assert not out.exists()
    assert "object-only synthetic retrieval" in capsys.readouterr().err

    assert handoff.main([
        "batch-convert", "--due-minute", "5", "--output", str(out),
    ]) == 2
    assert not out.exists()
    assert "either trace files or --presets" in capsys.readouterr().err

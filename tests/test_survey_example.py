"""The fixed synthetic survey fixture and its aggregate-only replay receipt."""

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from follow_me import survey_receipt
from follow_me.recording import read_gpx, run_gpx


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "bunker-corridor-survey.gpx"
SUMMARY_FIELDS = (
    "seconds_in_mode", "band_m", "min_distance_m", "median_distance_m",
    "max_distance_m", "in_band_share", "too_close_share", "return_home_requested",
)


def trace_digest(trace):
    canonical = json.dumps(
        trace, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def fixed_trace():
    raw = EXAMPLE.read_bytes().replace(b"\r\n", b"\n")
    return run_gpx(raw.decode("utf-8"))


def test_survey_example_parses_with_bounded_offsets():
    recording = read_gpx(EXAMPLE.read_text(encoding="utf-8"))
    assert len(recording.fixes) == 10
    assert recording.skipped == 0
    for fix in recording.fixes:
        assert abs(fix.east) <= 600
        assert abs(fix.north) <= 600
    assert recording.fixes[-1].t > recording.fixes[0].t


def test_survey_example_declares_synthetic_provenance():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert "synthetic" in text.lower()
    assert "not a flight" in text.lower()


def test_survey_receipt_recomputes_digest_and_every_aggregate_field():
    trace = fixed_trace()
    recording = trace["recording"]
    assert survey_receipt.survey_receipt() == {
        "format": "follow-me-synthetic-survey-receipt/2",
        "evidence_kind": "software_fixture",
        "synthetic": True,
        "fixture_id": "bunker-corridor-survey",
        "fixture_sha256_lf": hashlib.sha256(
            EXAMPLE.read_bytes().replace(b"\r\n", b"\n"),
        ).hexdigest(),
        "trace_sha256": trace_digest(trace),
        "recording": {key: recording[key] for key in (
            "fixes", "skipped", "accuracy_from", "duration_s", "path_m",
        )},
        "trace_settings": trace["settings"],
        "simulation": {
            "sample_interval_s": trace["settings"]["dt_s"],
            "sample_count": len(trace["ticks"]),
            **{key: trace["summary"][key] for key in SUMMARY_FIELDS},
        },
        "scope": (
            "Aggregate replay of an invented track using sampled 2D point-model "
            "diagnostics. No real survey, physical-clearance, or flight-safety evidence."
        ),
    }


def test_survey_receipt_cli_is_byte_identical_across_processes():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-m", "follow_me.survey_receipt"]
    first = subprocess.run(command, cwd=ROOT, env=env, check=True, capture_output=True)
    second = subprocess.run(command, cwd=ROOT, env=env, check=True, capture_output=True)
    assert first.stderr == second.stderr == b""
    assert first.stdout == second.stdout
    assert json.loads(first.stdout)["format"] == "follow-me-synthetic-survey-receipt/2"


@pytest.mark.parametrize("change", ["settings", "summary", "ticks"])
def test_changed_trace_settings_or_results_change_digest(monkeypatch, change):
    original = survey_receipt.survey_receipt()
    real_run_gpx = survey_receipt.run_gpx

    def changed_run_gpx(text):
        trace = copy.deepcopy(real_run_gpx(text))
        if change == "settings":
            trace["settings"]["dt_s"] = 1.0
        elif change == "summary":
            trace["summary"]["median_distance_m"] += 1.0
        else:
            trace["ticks"][0]["world"]["distance"] += 1.0
        return trace

    monkeypatch.setattr(survey_receipt, "run_gpx", changed_run_gpx)
    changed = survey_receipt.survey_receipt()
    assert changed["trace_sha256"] != original["trace_sha256"]


def test_survey_receipt_recursively_rejects_route_and_tick_shaped_output():
    report = survey_receipt.survey_receipt()
    forbidden_keys = {
        "tick", "ticks", "world", "readings", "route", "routes", "coordinate",
        "coordinates", "lat", "lon", "latitude", "longitude", "filename",
        "file_name", "path", "relative_path", "absolute_path",
    }

    def check(value):
        if isinstance(value, dict):
            for key, child in value.items():
                assert key.lower() not in forbidden_keys
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
        elif isinstance(value, str):
            assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value)
            assert ".gpx" not in value and ".trace.json" not in value
            assert "examples/" not in value and "/workspace/" not in value

    check(report)


def test_survey_receipt_accepts_actual_crlf(tmp_path, monkeypatch, capsys):
    expected = survey_receipt.survey_receipt()
    fixture = tmp_path / "survey.gpx"
    raw = EXAMPLE.read_bytes().replace(b"\n", b"\r\n")
    assert b"\r\n" in raw
    assert raw.replace(b"\r\n", b"\n") == EXAMPLE.read_bytes()
    fixture.write_bytes(raw)
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    assert survey_receipt.main([]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == expected


def test_survey_receipt_canonicalizes_mixed_lf_and_crlf(tmp_path, monkeypatch):
    expected = survey_receipt.survey_receipt()
    fixture = tmp_path / "survey.gpx"
    raw = EXAMPLE.read_bytes().replace(b"\n", b"\r\n", 1)
    assert b"\r\n" in raw
    assert b"\n" in raw.replace(b"\r\n", b"")
    fixture.write_bytes(raw)
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    assert survey_receipt.survey_receipt() == expected


@pytest.mark.parametrize("mixed", [False, True])
def test_survey_receipt_rejects_bare_cr(tmp_path, monkeypatch, capsys, mixed):
    fixture = tmp_path / "survey.gpx"
    raw = EXAMPLE.read_bytes()
    if mixed:
        raw = raw.replace(b"\n", b"\r", 1).replace(b"\n", b"\r\n", 1)
        assert b"\r\n" in raw
    else:
        raw = raw.replace(b"\n", b"\r")
    assert b"\r" in raw.replace(b"\r\n", b"")
    fixture.write_bytes(raw)
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    assert survey_receipt.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "bare CR" in captured.err


def test_survey_receipt_rejects_unpinned_input(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "survey.gpx"
    raw = EXAMPLE.read_bytes()
    fixture.write_bytes(raw.replace(b"0.00090", b"0.00091", 1))
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    assert survey_receipt.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "does not match" in captured.err


def test_survey_receipt_rejects_oversize_input(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "survey.gpx"
    raw = EXAMPLE.read_bytes().replace(b"\r\n", b"\n")
    fixture.write_bytes(raw + b" " * (survey_receipt.MAX_FIXTURE_BYTES + 1 - len(raw)))
    assert fixture.stat().st_size == survey_receipt.MAX_FIXTURE_BYTES + 1
    monkeypatch.setattr(survey_receipt, "FIXTURE", fixture)
    assert survey_receipt.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "does not match" in captured.err


def test_archive_verification_replays_the_fixture_without_modifying_archive(tmp_path, capsys):
    assert survey_receipt.main([]) == 0
    emitted = capsys.readouterr().out.encode()
    archive = tmp_path / "archived.json"
    mixed = emitted.replace(b"\n", b"\r\n", 1)
    for data in (emitted, emitted.replace(b"\n", b"\r\n"), mixed):
        archive.write_bytes(data)
        assert survey_receipt.main(["--check", str(archive)]) == 0
        captured = capsys.readouterr()
        assert "matches" in captured.out and captured.err == ""
        assert archive.read_bytes() == data


@pytest.mark.parametrize("change", ["edited", "truncated", "appended", "encoding", "absent"])
def test_archive_verification_rejects_drift_or_missing_files(tmp_path, capsys, change):
    assert survey_receipt.main([]) == 0
    data = capsys.readouterr().out.encode()
    archive = tmp_path / "archived.json"
    if change == "edited":
        data = data.replace(b'"sample_count": 19', b'"sample_count": 18')
        assert b'"sample_count": 18' in data
    elif change == "truncated":
        data = data[:-1]
    elif change == "appended":
        data += b" " * 5000
    elif change == "encoding":
        data = b"\xff"
    if change != "absent":
        archive.write_bytes(data)
    assert survey_receipt.main(["--check", str(archive)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "survey fixture receipt" in captured.err
    if change != "absent":
        assert archive.read_bytes() == data


@pytest.mark.parametrize("mixed", [False, True])
def test_archive_verification_rejects_bare_cr(tmp_path, capsys, mixed):
    assert survey_receipt.main([]) == 0
    data = capsys.readouterr().out.encode()
    archive = tmp_path / "archive.json"
    if mixed:
        data = data.replace(b"\n", b"\r", 1).replace(b"\n", b"\r\n", 1)
    else:
        data = data.replace(b"\n", b"\r")
    archive.write_bytes(data)
    assert survey_receipt.main(["--check", str(archive)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "bare CR" in captured.err
    assert archive.read_bytes() == data


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="platform lacks POSIX FIFOs")
def test_archive_verification_rejects_fifo_without_waiting_for_a_writer(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    result = subprocess.run(
        [sys.executable, "-m", "follow_me.survey_receipt", "--check", str(fifo)],
        cwd=ROOT, env=env, timeout=5, capture_output=True,
    )
    assert result.returncode == 1
    assert result.stdout == b"" and b"regular file" in result.stderr


EVIDENCE_FIELDS = {
    "schema", "fixture_id", "receipt_sha256", "trace_sha256", "sample_count",
    "sample_interval_s", "fixes", "skipped", "duration_s", "path_m", "band_m",
    "min_distance_m", "median_distance_m", "max_distance_m", "in_band_share",
    "too_close_share", "return_home_requested", "seconds_in_mode", "degraded_s",
    "accuracy_from", "synthetic", "boundaries",
}


def test_survey_evidence_matches_receipt_and_is_deterministic(tmp_path, capsys):
    assert survey_receipt.main([]) == 0
    receipt_bytes = capsys.readouterr().out.encode()
    receipt = json.loads(receipt_bytes)
    evidence = survey_receipt.survey_evidence(receipt)
    assert set(evidence) == EVIDENCE_FIELDS
    assert evidence["schema"] == "follow-me-synthetic-survey-evidence/1"
    assert evidence["fixture_id"] == "bunker-corridor-survey"
    assert evidence["receipt_sha256"] == hashlib.sha256(receipt_bytes).hexdigest()
    assert evidence["receipt_sha256"] == (
        "6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272"
    )
    assert evidence["trace_sha256"] == receipt["trace_sha256"]
    assert evidence["sample_count"] == receipt["simulation"]["sample_count"]
    assert evidence["sample_interval_s"] == receipt["simulation"]["sample_interval_s"]
    assert evidence["fixes"] == receipt["recording"]["fixes"]
    assert evidence["skipped"] == receipt["recording"]["skipped"]
    assert evidence["duration_s"] == receipt["recording"]["duration_s"]
    assert evidence["path_m"] == receipt["recording"]["path_m"]
    assert evidence["band_m"] == receipt["simulation"]["band_m"]
    for key in (
        "min_distance_m", "median_distance_m", "max_distance_m", "in_band_share",
        "too_close_share", "return_home_requested", "seconds_in_mode",
    ):
        assert evidence[key] == receipt["simulation"][key]
    assert evidence["degraded_s"] == receipt["simulation"]["seconds_in_mode"]["degraded"]
    assert evidence["accuracy_from"] == receipt["recording"]["accuracy_from"]
    assert evidence["synthetic"] is True
    assert evidence["boundaries"] == {
        "not_survey_control": True,
        "not_gate_acceptance": True,
        "not_flight_evidence": True,
    }

    first_path = tmp_path / "evidence.json"
    assert survey_receipt.main(["--evidence-out", str(first_path)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.encode() == receipt_bytes
    first = first_path.read_bytes()
    assert json.loads(first) == evidence

    second_path = tmp_path / "evidence-again.json"
    assert survey_receipt.main(["--evidence-out", str(second_path)]) == 0
    capsys.readouterr()
    assert second_path.read_bytes() == first


def test_survey_evidence_is_aggregate_only():
    evidence = survey_receipt.survey_evidence()
    forbidden_keys = {
        "tick", "ticks", "world", "readings", "route", "routes", "coordinate",
        "coordinates", "lat", "lon", "latitude", "longitude", "filename",
        "file_name", "path", "relative_path", "absolute_path", "timestamp",
        "time", "datetime", "date",
    }

    def check(value):
        if isinstance(value, dict):
            for key, child in value.items():
                assert key.lower() not in forbidden_keys
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
        elif isinstance(value, str):
            assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value)
            assert ".gpx" not in value and ".trace.json" not in value
            assert "examples/" not in value and "/workspace/" not in value

    check(evidence)


def test_evidence_flag_absence_keeps_receipt_stdout_byte_identical(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-m", "follow_me.survey_receipt"]
    plain = subprocess.run(command, cwd=ROOT, env=env, check=True, capture_output=True)
    with_flag = subprocess.run(
        command + ["--evidence-out", str(tmp_path / "evidence.json")],
        cwd=ROOT, env=env, check=True, capture_output=True,
    )
    assert plain.stderr == with_flag.stderr == b""
    assert plain.stdout == with_flag.stdout
    assert len(plain.stdout) == 1276
    assert hashlib.sha256(plain.stdout).hexdigest() == (
        "6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272"
    )


def test_evidence_out_refuses_existing_destination(tmp_path, capsys):
    destination = tmp_path / "evidence.json"
    destination.write_bytes(b"keep this archive")
    assert survey_receipt.main(["--evidence-out", str(destination)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "already exists" in captured.err
    assert destination.read_bytes() == b"keep this archive"


def test_evidence_out_refuses_non_file_destination(tmp_path, capsys):
    assert survey_receipt.main(["--evidence-out", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err != ""


def test_evidence_manifest_write_is_bounded():
    evidence = survey_receipt.survey_evidence()
    evidence["fixture_id"] = "x" * survey_receipt.MAX_EVIDENCE_BYTES
    with pytest.raises(ValueError, match="write bound"):
        survey_receipt._evidence_text(evidence)


def test_evidence_out_and_check_are_mutually_exclusive(tmp_path):
    with pytest.raises(SystemExit) as exc:
        survey_receipt.main([
            "--check", str(tmp_path / "receipt.json"),
            "--evidence-out", str(tmp_path / "evidence.json"),
        ])
    assert exc.value.code == 2


def test_downstream_evidence_archive_check(tmp_path, capsys):
    dest = tmp_path / "survey-evidence.json"
    assert survey_receipt.main(["--evidence-out", str(dest)]) == 0
    capsys.readouterr()
    original = dest.read_bytes()
    for payload in (original, original.replace(b"\n", b"\r\n", 1)):
        dest.write_bytes(payload)
        assert survey_receipt.main(["--check-evidence", str(dest)]) == 0
        assert "manifest matches" in capsys.readouterr().out
        assert dest.read_bytes() == payload
    for change in (b'"fixes": 11', b'"unknown": 10'):
        drift = original.replace(b'"fixes": 10', change)
        assert drift != original
        dest.write_bytes(drift)
        assert survey_receipt.main(["--check-evidence", str(dest)]) == 1
        result = capsys.readouterr()
        assert result.out == "" and "manifest differs" in result.err
        assert dest.read_bytes() == drift

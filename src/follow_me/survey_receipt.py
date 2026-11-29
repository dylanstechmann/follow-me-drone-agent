"""Emit aggregate replay evidence for the pinned, invented survey fixture."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from follow_me.recording import run_gpx


FIXTURE = Path(__file__).resolve().parents[2] / "examples" / "bunker-corridor-survey.gpx"
FIXTURE_SHA256_LF = "e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22"
MAX_FIXTURE_BYTES = 4_096
EVIDENCE_SCHEMA = "follow-me-synthetic-survey-evidence/1"
MAX_EVIDENCE_BYTES = 16_384
SUMMARY_FIELDS = (
    "seconds_in_mode", "band_m", "min_distance_m", "median_distance_m",
    "max_distance_m", "in_band_share", "too_close_share", "return_home_requested",
)


def _trace_sha256(trace: dict) -> str:
    canonical = json.dumps(
        trace, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _normalize_line_endings(raw: bytes, source: str) -> bytes:
    canonical = raw.replace(b"\r\n", b"\n")
    if b"\r" in canonical:
        raise ValueError(f"{source} contains a bare CR line ending")
    return canonical


def _receipt_text(receipt: dict) -> str:
    return json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _check_archive(path: Path, expected: bytes) -> None:
    if not path.is_file():
        raise ValueError("archived receipt must be a regular file")
    # O_NONBLOCK also covers a regular file replaced by a FIFO before open.
    def open_archive(name: str, flags: int) -> int:
        return os.open(name, flags | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=open_archive) as archive:
        if not stat.S_ISREG(os.fstat(archive.fileno()).st_mode):
            raise ValueError("archived receipt must be a regular file")
        limit = len(expected) + expected.count(b"\n")
        raw = archive.read(limit + 1)
    if _normalize_line_endings(raw, "archived receipt") != expected:
        raise ValueError("archived receipt differs from the fixed fixture replay")


def survey_receipt() -> dict:
    with FIXTURE.open("rb") as stream:
        raw = stream.read(MAX_FIXTURE_BYTES + 1)
    if len(raw) > MAX_FIXTURE_BYTES:
        raise ValueError("the synthetic survey fixture does not match its reviewed bytes")
    canonical = _normalize_line_endings(raw, "the synthetic survey fixture")
    if hashlib.sha256(canonical).hexdigest() != FIXTURE_SHA256_LF:
        raise ValueError("the synthetic survey fixture does not match its reviewed bytes")
    trace = run_gpx(canonical.decode("utf-8"))
    recording = trace["recording"]
    return {
        "format": "follow-me-synthetic-survey-receipt/2",
        "evidence_kind": "software_fixture",
        "synthetic": True,
        "fixture_id": "bunker-corridor-survey",
        "fixture_sha256_lf": FIXTURE_SHA256_LF,
        "trace_sha256": _trace_sha256(trace),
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


def survey_evidence(receipt: dict | None = None) -> dict:
    if receipt is None:
        receipt = survey_receipt()
    recording = receipt["recording"]
    simulation = receipt["simulation"]
    return {
        "schema": EVIDENCE_SCHEMA,
        "fixture_id": receipt["fixture_id"],
        "receipt_sha256": hashlib.sha256(_receipt_text(receipt).encode("utf-8")).hexdigest(),
        "trace_sha256": receipt["trace_sha256"],
        "sample_count": simulation["sample_count"],
        "sample_interval_s": simulation["sample_interval_s"],
        "fixes": recording["fixes"],
        "skipped": recording["skipped"],
        "duration_s": recording["duration_s"],
        "path_m": recording["path_m"],
        "band_m": simulation["band_m"],
        "min_distance_m": simulation["min_distance_m"],
        "median_distance_m": simulation["median_distance_m"],
        "max_distance_m": simulation["max_distance_m"],
        "in_band_share": simulation["in_band_share"],
        "too_close_share": simulation["too_close_share"],
        "return_home_requested": simulation["return_home_requested"],
        "seconds_in_mode": simulation["seconds_in_mode"],
        "degraded_s": simulation["seconds_in_mode"]["degraded"],
        "accuracy_from": recording["accuracy_from"],
        "synthetic": True,
        "boundaries": {
            "not_survey_control": True,
            "not_gate_acceptance": True,
            "not_flight_evidence": True,
        },
    }


def _evidence_text(evidence: dict) -> bytes:
    payload = (
        json.dumps(evidence, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(payload) > MAX_EVIDENCE_BYTES:
        raise ValueError("evidence manifest exceeds the write bound")
    return payload


def _write_evidence(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o644)
    except FileExistsError as exc:
        raise ValueError("evidence destination already exists") from exc
    except OSError as exc:
        raise ValueError("evidence destination could not be created") from exc
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("evidence destination must be a regular file")
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise ValueError("evidence write made no progress")
            view = view[written:]
    finally:
        os.close(descriptor)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", type=Path, metavar="RECEIPT",
        help="compare an archived UTF-8 receipt with the fixed fixture's replay",
    )
    mode.add_argument(
        "--evidence-out", type=Path, metavar="PATH",
        help="write an aggregate-only synthetic evidence manifest to a new file",
    )
    args = parser.parse_args(argv)
    try:
        receipt = survey_receipt()
        expected = _receipt_text(receipt)
        if args.check is not None:
            _check_archive(args.check, expected.encode("utf-8"))
            print("Archived survey receipt matches the fixed fixture replay.")
            return 0
        if args.evidence_out is not None:
            _write_evidence(args.evidence_out, _evidence_text(survey_evidence(receipt)))
    except (OSError, ValueError) as exc:
        print(f"survey fixture receipt: {exc}", file=sys.stderr)
        return 1
    print(expected, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

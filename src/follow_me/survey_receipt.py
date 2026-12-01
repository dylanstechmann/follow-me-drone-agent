"""Emit aggregate replay evidence for pinned, invented survey fixtures."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

from follow_me.recording import read_gpx, run_gpx


_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
FIXTURE = _EXAMPLES / "bunker-corridor-survey.gpx"
FIXTURE_SHA256_LF = "e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22"
MAX_FIXTURE_BYTES = 4_096
EVIDENCE_SCHEMA = "follow-me-synthetic-survey-evidence/1"
COVERAGE_SCHEMA = "follow-me-synthetic-survey-coverage/1"
DEFAULT_FIXTURE = "bunker-corridor"
DEFAULT_GAP_THRESHOLD_S = 2.0
MAX_EVIDENCE_BYTES = 16_384
SUMMARY_FIELDS = (
    "seconds_in_mode", "band_m", "min_distance_m", "median_distance_m",
    "max_distance_m", "in_band_share", "too_close_share", "return_home_requested",
)


@dataclass(frozen=True)
class FixtureSpec:
    name: str
    fixture_id: str
    filename: str
    sha256_lf: str
    domain_target: str


FIXTURES: dict[str, FixtureSpec] = {
    "bunker-corridor": FixtureSpec(
        name="bunker-corridor",
        fixture_id="bunker-corridor-survey",
        filename="bunker-corridor-survey.gpx",
        sha256_lf=FIXTURE_SHA256_LF,
        domain_target="bunker-construction",
    ),
    "bunker-corridor-gap": FixtureSpec(
        name="bunker-corridor-gap",
        fixture_id="bunker-corridor-gap-survey",
        filename="bunker-corridor-gap-survey.gpx",
        sha256_lf="38bec89d264d36180ea3067aaddb239a21b987b524ddab63e21f47639e464349",
        domain_target="bunker-construction",
    ),
    "farm-screenhouse-yard": FixtureSpec(
        name="farm-screenhouse-yard",
        fixture_id="farm-screenhouse-yard-survey",
        filename="farm-screenhouse-yard-survey.gpx",
        sha256_lf="415faa47dbf071d0906162b371756a788a6cb5005d25718c7cd5ac53b5e3bc3a",
        domain_target="agriculture-yard",
    ),
}
# Additive gap-distribution fixtures exercised through the receipt/coverage CLI
# and tests. They are deliberately not part of FIXTURES, which stays the fleet
# registry that downstream consumers (humanoid-robotics audit-fleet) pin to
# exactly the three fixture IDs above.
GAP_DISTRIBUTION_FIXTURES: dict[str, FixtureSpec] = {
    "bunker-corridor-gap-cluster": FixtureSpec(
        name="bunker-corridor-gap-cluster",
        fixture_id="bunker-corridor-gap-cluster-survey",
        filename="bunker-corridor-gap-cluster-survey.gpx",
        sha256_lf="e48584eeb2f36e14e537f976922e56b5b9d517f22753cad34f0b258360ec5fda",
        domain_target="bunker-construction",
    ),
    "bunker-corridor-gap-spread": FixtureSpec(
        name="bunker-corridor-gap-spread",
        fixture_id="bunker-corridor-gap-spread-survey",
        filename="bunker-corridor-gap-spread-survey.gpx",
        sha256_lf="35d8008ddc0ea45fa601b1d3c5af14c731a5176fdb7f2bc9034cf6e8b595630a",
        domain_target="bunker-construction",
    ),
    "farm-screenhouse-yard-gap": FixtureSpec(
        name="farm-screenhouse-yard-gap",
        fixture_id="farm-screenhouse-yard-gap-survey",
        filename="farm-screenhouse-yard-gap-survey.gpx",
        sha256_lf="54a8e3baabcdcc99a813410fe4e4c8e394c34808549d35d6b13c8df43757365c",
        domain_target="agriculture-yard",
    ),
}
ALL_FIXTURES: dict[str, FixtureSpec] = {**FIXTURES, **GAP_DISTRIBUTION_FIXTURES}
FIXTURE_NAMES = tuple(ALL_FIXTURES)


def _fixture_spec(fixture: str = DEFAULT_FIXTURE) -> FixtureSpec:
    if fixture not in ALL_FIXTURES:
        raise ValueError(f"unknown synthetic survey fixture: {fixture!r}")
    return ALL_FIXTURES[fixture]


def _fixture_path(spec: FixtureSpec) -> Path:
    if spec.name == DEFAULT_FIXTURE:
        return FIXTURE
    return _EXAMPLES / spec.filename


def _read_pinned_fixture(fixture: str = DEFAULT_FIXTURE) -> tuple[FixtureSpec, bytes]:
    spec = _fixture_spec(fixture)
    path = _fixture_path(spec)
    with path.open("rb") as stream:
        raw = stream.read(MAX_FIXTURE_BYTES + 1)
    if len(raw) > MAX_FIXTURE_BYTES:
        raise ValueError("the synthetic survey fixture does not match its reviewed bytes")
    canonical = _normalize_line_endings(raw, "the synthetic survey fixture")
    expected_sha = FIXTURE_SHA256_LF if spec.name == DEFAULT_FIXTURE else spec.sha256_lf
    if hashlib.sha256(canonical).hexdigest() != expected_sha:
        raise ValueError("the synthetic survey fixture does not match its reviewed bytes")
    return spec, canonical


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


def _check_archive(path: Path, expected: bytes, kind: str) -> None:
    if not path.is_file():
        raise ValueError(f"archived {kind} must be a regular file")
    # O_NONBLOCK also covers a regular file replaced by a FIFO before open.
    def open_archive(name: str, flags: int) -> int:
        return os.open(name, flags | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=open_archive) as archive:
        if not stat.S_ISREG(os.fstat(archive.fileno()).st_mode):
            raise ValueError(f"archived {kind} must be a regular file")
        limit = len(expected) + expected.count(b"\n")
        raw = archive.read(limit + 1)
    if _normalize_line_endings(raw, f"archived {kind}") != expected:
        raise ValueError(f"archived {kind} differs from the fixed fixture replay")


def survey_receipt(fixture: str = DEFAULT_FIXTURE) -> dict:
    spec, canonical = _read_pinned_fixture(fixture)
    expected_sha = FIXTURE_SHA256_LF if spec.name == DEFAULT_FIXTURE else spec.sha256_lf
    trace = run_gpx(canonical.decode("utf-8"))
    recording = trace["recording"]
    return {
        "format": "follow-me-synthetic-survey-receipt/2",
        "evidence_kind": "software_fixture",
        "synthetic": True,
        "fixture_id": spec.fixture_id,
        "fixture_sha256_lf": expected_sha,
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


def survey_evidence(receipt: dict | None = None, *, fixture: str = DEFAULT_FIXTURE) -> dict:
    if receipt is None:
        receipt = survey_receipt(fixture)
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


def survey_coverage(
    fixture: str = DEFAULT_FIXTURE,
    *,
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
) -> dict:
    if isinstance(gap_threshold_s, bool) or not isinstance(gap_threshold_s, (int, float)):
        raise ValueError("gap_threshold_s must be a positive finite number")
    threshold = float(gap_threshold_s)
    if threshold <= 0.0 or threshold != threshold or threshold == float("inf"):
        raise ValueError("gap_threshold_s must be a positive finite number")
    spec, canonical = _read_pinned_fixture(fixture)
    gpx_text = canonical.decode("utf-8")
    rec = read_gpx(gpx_text)
    receipt = survey_receipt(fixture)
    evidence = survey_evidence(receipt)
    evidence_bytes = _evidence_text(evidence)
    gaps = [round(b.t - a.t, 3) for a, b in zip(rec.fixes, rec.fixes[1:])]
    max_gap_s = max(gaps) if gaps else 0.0
    gap_count_over_threshold = sum(1 for gap in gaps if gap > threshold)
    return {
        "schema": COVERAGE_SCHEMA,
        "fixture_id": spec.fixture_id,
        "domain_target": spec.domain_target,
        "gpx_sha256": hashlib.sha256(canonical).hexdigest(),
        "evidence_sha256": hashlib.sha256(evidence_bytes).hexdigest(),
        "fixes": receipt["recording"]["fixes"],
        "skipped": receipt["recording"]["skipped"],
        "duration_s": receipt["recording"]["duration_s"],
        "gap_threshold_s": threshold,
        "max_inter_fix_gap_s": max_gap_s,
        "gap_count_over_threshold": gap_count_over_threshold,
        "has_unlocated_skips": receipt["recording"]["skipped"] > 0,
        "aggregate_only_scope": True,
        "controls_robot_or_flight": False,
        "resolves_human_gate": False,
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
    parser.add_argument(
        "--fixture", choices=FIXTURE_NAMES, default=DEFAULT_FIXTURE,
        help="named pinned synthetic survey fixture to replay",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", type=Path, metavar="RECEIPT",
        help="compare an archived UTF-8 receipt with the fixed fixture's replay",
    )
    mode.add_argument(
        "--check-evidence", type=Path, metavar="MANIFEST",
        help="compare an archived aggregate manifest with the fixed fixture's replay",
    )
    mode.add_argument(
        "--evidence-out", type=Path, metavar="PATH",
        help="write an aggregate-only synthetic evidence manifest to a new file",
    )
    parser.add_argument(
        "--coverage-out", type=Path, metavar="PATH",
        help="write an aggregate-only synthetic coverage summary to a new file",
    )
    args = parser.parse_args(argv)
    try:
        if args.coverage_out is not None and (args.check is not None or args.check_evidence is not None):
            raise ValueError("--coverage-out cannot be combined with --check or --check-evidence")
        receipt = survey_receipt(args.fixture)
        expected = _receipt_text(receipt)
        if args.check is not None:
            _check_archive(args.check, expected.encode("utf-8"), "receipt")
            print("Archived survey receipt matches the fixed fixture replay.")
            return 0
        if args.check_evidence is not None:
            _check_archive(args.check_evidence, _evidence_text(survey_evidence(receipt)), "manifest")
            print("Archived survey manifest matches the fixed fixture replay.")
            return 0
        if args.evidence_out is not None:
            _write_evidence(args.evidence_out, _evidence_text(survey_evidence(receipt)))
        if args.coverage_out is not None:
            coverage = survey_coverage(args.fixture)
            _write_evidence(args.coverage_out, _evidence_text(coverage))
    except (OSError, ValueError) as exc:
        print(f"survey fixture receipt: {exc}", file=sys.stderr)
        return 1
    print(expected, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

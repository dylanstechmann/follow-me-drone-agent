"""Declarative multi-capture policy-suite gate runner and fail-closed POSIX directory-campaign
sweep runner for `follow_me.blackbox`.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Imports only pure Python stdlib, public contracts from `follow_me.sitl_bridge` and
`follow_me.safety_supervisor`, `follow_me.blackbox_io`, and `follow_me.blackbox_core`.
Zero dependency on `follow_me.blackbox`.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import follow_me.blackbox_core as blackbox_core
import follow_me.blackbox_io as blackbox_io
from follow_me.blackbox_core import (
    _build_signing,
    _make_adapter,
    _resolve_safety_envelope,
    _validate_audit_dict,
)
from follow_me.blackbox_io import (
    BlackboxError,
    _UNSET,
    _check_finite_float,
    _check_int,
    _check_no_symlink_components,
    _check_output_not_in_dir,
    _dumps_bounded_json,
    _escape_path_segment,
    _loads_strict_json,
    _open_existing_dir_fd,
    _read_bounded_text,
    _read_bounded_text_in_dir_fd,
    _resolve_signing_key_hex,
    _scan_strict_json_entries,
    _validate_existing_dir_path,
    assert_no_forbidden_geo_keys,
    assert_no_forbidden_privacy_keys,
    check_distinct_output_paths,
    validate_output_destination,
)
from follow_me.safety_supervisor import (
    DEFAULT_MAX_DECISION_LOG,
    SafetyEnvelope,
    SafetySupervisor,
)
from follow_me.sitl_bridge import (
    CaptureEnvelope,
    DEFAULT_CLIMB_SPEED_MPS,
    DEFAULT_HOVER_SPEED_MPS,
    DEFAULT_MAX_CAPTURED_FRAMES,
    DEFAULT_STALE_AFTER_S,
    DEFAULT_YAW_RATE_DPS,
    KILL_THRESHOLD_US,
    ReplayTransport,
    loads_capture_envelope,
)

__all__ = (
    "GATE_SCHEMA",
    "GATE_SUITE_SCHEMA",
    "MAX_GATE_CASES",
    "MAX_GATE_SUITE_BYTES",
    "run_gate_suite",
    "sweep_capture_dir",
)

GATE_SCHEMA: Final[str] = "follow-me-blackbox-gate/1"
GATE_SUITE_SCHEMA: Final[str] = "follow-me-blackbox-gate-suite/1"
MAX_GATE_SUITE_BYTES: Final[int] = 1 * 1024 * 1024
MAX_GATE_CASES: Final[int] = 32
_GATE_CASE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")

_GATE_SUITE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"schema", "cases", "description"})
_GATE_CASE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"id", "capture", "description", "schedule", "envelope_file", "signing_key_file", "gates", "expect"}
)
_GATE_EXPECT_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "max_framing_errors",
        "max_signature_errors",
        "max_unknown_msgids",
        "require_reasons",
        "forbid_reasons",
        "min_passed_decisions",
        "max_clamped_decisions",
        "min_clamped_decisions",
        "exact_escalated_decisions",
        "baseline_audit",
        "float_tol",
    }
)
_GATE_BOOL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "probe_request_return_home",
        "signing_accept_unsigned",
        "suppress_non_guided",
        "require_gps_3d_fix",
        "escalate_on_gps_loss",
        "require_battery_ok",
        "require_ekf_healthy",
        "escalate_on_ekf_unhealthy",
        "suppress_on_fence_breach",
        "escalate_return_home",
    }
)
_GATE_INT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "system_id",
        "component_id",
        "target_system",
        "target_component",
        "accept_system_id",
        "accept_component_id",
        "kill_channel",
        "kill_threshold_us",
        "guided_custom_mode",
        "min_gps_satellites",
        "max_servo_saturation_us",
        "max_saturated_motors",
        "servo_motor_channels",
        "require_firmware_capabilities",
        "max_system_time_rollback_ms",
        "require_sensor_health_mask",
        "pilot_stick_deadband_us",
        "pilot_stick_trim_us",
        "min_battery_remaining_pct",
        "escalation_max_attempts",
        "rtl_custom_mode",
        "land_custom_mode",
        "max_decision_log",
    }
)
_GATE_FLOAT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "sample_hz",
        "probe_yaw",
        "probe_forward",
        "probe_climb",
        "max_radius_m",
        "min_altitude_m",
        "max_altitude_m",
        "home_east_m",
        "home_north_m",
        "lookahead_m",
        "hover_speed_mps",
        "climb_speed_mps",
        "yaw_rate_dps",
        "stale_after_s",
        "max_gps_hdop",
        "max_gps_h_acc_m",
        "min_board_voltage_v",
        "min_battery_voltage_v",
        "max_ekf_variance",
        "max_vibration_mps2",
        "max_tilt_deg",
        "max_ahrs_error_rp",
        "max_attitude_target_thrust",
        "max_attitude_tracking_error_deg",
        "max_imu_accel_g",
        "max_imu_disagreement_g",
        "max_baro_discrepancy_hpa",
        "max_esc_rpm",
        "max_esc_rpm_imbalance_pct",
        "max_esc_temp_c",
        "min_obstacle_distance_m",
        "min_ground_clearance_m",
        "escalation_retry_interval_s",
    }
)
_GATE_STR_KEYS: Final[frozenset[str]] = frozenset({"escalate_action"})
_GATE_INT_LIST_KEYS: Final[frozenset[str]] = frozenset({"pilot_stick_channels"})
_GATE_ALLOWED_KWARGS: Final[frozenset[str]] = (
    _GATE_BOOL_KEYS
    | _GATE_INT_KEYS
    | _GATE_FLOAT_KEYS
    | _GATE_STR_KEYS
    | _GATE_INT_LIST_KEYS
)


def _validate_gate_case_id(
    case_id: object,
    *,
    label: str,
    forbid_leading_dot: bool = False,
) -> str:
    """Validate a single gate-suite or sweep case ID against the strict ASCII naming policy."""
    if (
        not isinstance(case_id, str)
        or not case_id
        or case_id in (".", "..")
        or (forbid_leading_dot and case_id.startswith("."))
        or not _GATE_CASE_ID_RE.fullmatch(case_id)
    ):
        raise BlackboxError(
            f"{label} must match ^[A-Za-z0-9._-]{{1,64}}$ (excluding '.' and '..')"
        )
    return case_id


def _resolve_suite_relative_path(suite_dir: Path, raw_rel: object, *, label: str) -> Path:
    """Resolve a portable relative path strictly inside `suite_dir`, rejecting symlinks/escapes."""
    if not isinstance(raw_rel, str) or not raw_rel or "\x00" in raw_rel:
        raise BlackboxError(f"{label} must be a non-empty NUL-free relative path string")
    if "\\" in raw_rel or raw_rel.startswith("/") or raw_rel.endswith("/"):
        raise BlackboxError(f"{label} must be a portable relative file path inside the suite directory")
    if len(raw_rel) >= 2 and raw_rel[1] == ":":
        raise BlackboxError(f"{label} must not contain a drive prefix")
    rel_path = Path(raw_rel)
    if rel_path.is_absolute():
        raise BlackboxError(f"{label} must be a relative path inside the suite directory")

    # Walk raw components relative to suite_dir to reject symlink traversal or '..' after non-dir.
    cur = suite_dir
    for part in rel_path.parts:
        if part == "..":
            if not os.path.isdir(cur):
                raise BlackboxError(f"{label} contains '..' after a non-directory component")
            cur = cur / part
        else:
            cur = cur / part
        if os.path.islink(cur):
            raise BlackboxError(f"refusing symlink in {label} path")

    norm_str = os.path.normpath(raw_rel)
    norm_rel = Path(norm_str)
    if (
        not norm_rel.parts
        or norm_rel.is_absolute()
        or norm_str in (".", "..")
        or norm_rel.parts[0] == ".."
    ):
        raise BlackboxError(f"{label} escapes the suite directory")

    candidate = suite_dir / norm_rel
    _check_no_symlink_components(candidate, label=label)
    try:
        suite_real = suite_dir.resolve(strict=True)
        cand_real = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise BlackboxError(f"{label} file does not exist inside the suite directory") from exc
    except OSError as exc:
        raise BlackboxError(
            f"cannot resolve {label}: {exc.strerror or type(exc).__name__}"
        ) from exc

    if os.path.islink(candidate):
        raise BlackboxError(f"refusing symlink in {label} path")
    try:
        cand_st = os.lstat(candidate)
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    if stat.S_ISLNK(cand_st.st_mode) or not stat.S_ISREG(cand_st.st_mode):
        raise BlackboxError(f"{label} must be a regular file inside the suite directory")
    try:
        rel_resolved = cand_real.relative_to(suite_real)
    except ValueError as exc:
        raise BlackboxError(f"{label} resolves outside the suite directory") from exc
    if not rel_resolved.parts:
        raise BlackboxError(f"{label} must be a regular file inside the suite directory")
    return candidate


def _parse_gate_kwargs(raw_gates: object, *, case_id: str) -> dict[str, Any]:
    if raw_gates is None:
        return {}
    if not isinstance(raw_gates, dict):
        raise BlackboxError(f"case {case_id!r}.gates must be an object")
    extra = sorted(set(raw_gates.keys()) - _GATE_ALLOWED_KWARGS)
    if extra:
        raise BlackboxError(f"case {case_id!r}.gates has unknown keys: {extra}")
    parsed: dict[str, Any] = {}
    for key, val in raw_gates.items():
        field = f"case {case_id!r}.gates.{key}"
        if key in _GATE_BOOL_KEYS:
            if not isinstance(val, bool):
                raise BlackboxError(f"{field} must be a bool")
            parsed[key] = val
        elif key in _GATE_INT_KEYS:
            parsed[key] = _check_int(val, field)
        elif key in _GATE_FLOAT_KEYS:
            parsed[key] = _check_finite_float(val, field)
        elif key in _GATE_STR_KEYS:
            if not isinstance(val, str) or not val:
                raise BlackboxError(f"{field} must be a non-empty string")
            parsed[key] = val
        elif key in _GATE_INT_LIST_KEYS:
            if not isinstance(val, list) or not val:
                raise BlackboxError(
                    f"{field} must be a non-empty list of distinct integers in 1..18"
                )
            channels: list[int] = []
            seen: set[int] = set()
            for idx, item in enumerate(val):
                ch = _check_int(item, f"{field}[{idx}]", minimum=1, maximum=18)
                if ch in seen:
                    raise BlackboxError(f"{field} must not contain duplicate channel {ch}")
                seen.add(ch)
                channels.append(ch)
            parsed[key] = tuple(channels)
    return parsed


def _parse_reason_list(raw: object, field: str) -> list[str]:
    if not isinstance(raw, list):
        raise BlackboxError(f"{field} must be a list of non-empty strings")
    out: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not item:
            raise BlackboxError(f"{field}[{idx}] must be a non-empty string")
        out.append(item)
    return out


def _parse_gate_expect(
    raw_expect: object, *, suite_dir: Path, case_id: str
) -> dict[str, Any]:
    if raw_expect is None:
        raw_expect = {}
    if not isinstance(raw_expect, dict):
        raise BlackboxError(f"case {case_id!r}.expect must be an object")
    extra = sorted(set(raw_expect.keys()) - _GATE_EXPECT_ALLOWED_KEYS)
    if extra:
        raise BlackboxError(f"case {case_id!r}.expect has unknown keys: {extra}")

    max_framing_errors = (
        _check_int(
            raw_expect["max_framing_errors"],
            f"case {case_id!r}.expect.max_framing_errors",
            minimum=0,
        )
        if "max_framing_errors" in raw_expect
        else 0
    )
    max_signature_errors = (
        _check_int(
            raw_expect["max_signature_errors"],
            f"case {case_id!r}.expect.max_signature_errors",
            minimum=0,
        )
        if "max_signature_errors" in raw_expect
        else 0
    )
    max_unknown_msgids = (
        _check_int(
            raw_expect["max_unknown_msgids"],
            f"case {case_id!r}.expect.max_unknown_msgids",
            minimum=0,
        )
        if "max_unknown_msgids" in raw_expect
        else None
    )
    require_reasons = (
        _parse_reason_list(
            raw_expect["require_reasons"], f"case {case_id!r}.expect.require_reasons"
        )
        if "require_reasons" in raw_expect
        else []
    )
    forbid_reasons = (
        _parse_reason_list(
            raw_expect["forbid_reasons"], f"case {case_id!r}.expect.forbid_reasons"
        )
        if "forbid_reasons" in raw_expect
        else []
    )
    min_passed_decisions = (
        _check_int(
            raw_expect["min_passed_decisions"],
            f"case {case_id!r}.expect.min_passed_decisions",
            minimum=0,
        )
        if "min_passed_decisions" in raw_expect
        else None
    )
    max_clamped_decisions = (
        _check_int(
            raw_expect["max_clamped_decisions"],
            f"case {case_id!r}.expect.max_clamped_decisions",
            minimum=0,
        )
        if "max_clamped_decisions" in raw_expect
        else None
    )
    min_clamped_decisions = (
        _check_int(
            raw_expect["min_clamped_decisions"],
            f"case {case_id!r}.expect.min_clamped_decisions",
            minimum=0,
        )
        if "min_clamped_decisions" in raw_expect
        else None
    )
    exact_escalated_decisions = (
        _check_int(
            raw_expect["exact_escalated_decisions"],
            f"case {case_id!r}.expect.exact_escalated_decisions",
            minimum=0,
        )
        if "exact_escalated_decisions" in raw_expect
        else None
    )
    float_tol = (
        _check_finite_float(
            raw_expect["float_tol"],
            f"case {case_id!r}.expect.float_tol",
            minimum=0.0,
        )
        if "float_tol" in raw_expect
        else blackbox_core.DEFAULT_FLOAT_TOL
    )

    baseline_path: Path | None = None
    baseline_obj: dict[str, Any] | None = None
    if "baseline_audit" in raw_expect:
        baseline_path = _resolve_suite_relative_path(
            suite_dir,
            raw_expect["baseline_audit"],
            label=f"case {case_id!r}.expect.baseline_audit",
        )
        base_text = _read_bounded_text(
            baseline_path,
            max_bytes=blackbox_io.MAX_AUDIT_BYTES,
            label=f"case {case_id!r} baseline_audit",
        )
        base_parsed = _loads_strict_json(base_text, label=f"case {case_id!r} baseline_audit")
        if not isinstance(base_parsed, dict):
            raise BlackboxError(f"case {case_id!r} baseline_audit root must be a JSON object")
        baseline_obj = _validate_audit_dict(
            base_parsed, label=f"case {case_id!r}.expect.baseline_audit"
        )
        assert_no_forbidden_privacy_keys(baseline_obj)

    return {
        "max_framing_errors": max_framing_errors,
        "max_signature_errors": max_signature_errors,
        "max_unknown_msgids": max_unknown_msgids,
        "require_reasons": require_reasons,
        "forbid_reasons": forbid_reasons,
        "min_passed_decisions": min_passed_decisions,
        "max_clamped_decisions": max_clamped_decisions,
        "min_clamped_decisions": min_clamped_decisions,
        "exact_escalated_decisions": exact_escalated_decisions,
        "baseline_path": baseline_path,
        "baseline_obj": baseline_obj,
        "float_tol": float_tol,
    }


def _evaluate_gate_case(
    case_id: str,
    audit: Mapping[str, Any],
    wire_diag: Mapping[str, int],
    expect: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate one capture's audit & wire diagnostics into an exact 12-key gate case record."""
    framing_errors = int(wire_diag["framing_errors"])
    signature_errors = int(wire_diag["signature_errors"])
    unknown_msgid_count = int(wire_diag["unknown_msgid_count"])
    escalated_decisions = int(wire_diag["escalated_decisions"])
    total_decisions = int(audit["total_decisions"])
    passed_decisions = int(audit["passed_decisions"])
    clamped_decisions = int(audit["clamped_decisions"])
    reason_counts = {str(k): int(v) for k, v in sorted(audit["reason_counts"].items())}

    failures: list[str] = []
    if framing_errors > expect["max_framing_errors"]:
        failures.append(
            f"framing_errors ({framing_errors}) > max_framing_errors ({expect['max_framing_errors']})"
        )
    if signature_errors > expect["max_signature_errors"]:
        failures.append(
            f"signature_errors ({signature_errors}) > max_signature_errors ({expect['max_signature_errors']})"
        )
    if (
        expect["max_unknown_msgids"] is not None
        and unknown_msgid_count > expect["max_unknown_msgids"]
    ):
        failures.append(
            f"unknown_msgid_count ({unknown_msgid_count}) > max_unknown_msgids ({expect['max_unknown_msgids']})"
        )
    for req_reason in expect["require_reasons"]:
        if reason_counts.get(req_reason, 0) < 1:
            failures.append(f"required reason {_escape_path_segment(req_reason)!r} not observed")
    for forb_reason in expect["forbid_reasons"]:
        count = reason_counts.get(forb_reason, 0)
        if count > 0:
            failures.append(
                f"forbidden reason {_escape_path_segment(forb_reason)!r} observed ({count})"
            )
    if (
        expect["min_passed_decisions"] is not None
        and passed_decisions < expect["min_passed_decisions"]
    ):
        failures.append(
            f"passed_decisions ({passed_decisions}) < min_passed_decisions ({expect['min_passed_decisions']})"
        )
    if (
        expect["max_clamped_decisions"] is not None
        and clamped_decisions > expect["max_clamped_decisions"]
    ):
        failures.append(
            f"clamped_decisions ({clamped_decisions}) > max_clamped_decisions ({expect['max_clamped_decisions']})"
        )
    if (
        expect["min_clamped_decisions"] is not None
        and clamped_decisions < expect["min_clamped_decisions"]
    ):
        failures.append(
            f"clamped_decisions ({clamped_decisions}) < min_clamped_decisions ({expect['min_clamped_decisions']})"
        )
    exact_esc = expect.get("exact_escalated_decisions")
    if exact_esc is not None and escalated_decisions != exact_esc:
        failures.append(
            f"escalated_decisions ({escalated_decisions}) != exact_escalated_decisions ({exact_esc})"
        )
    max_esc = expect.get("max_escalated_decisions")
    if max_esc is not None and escalated_decisions > max_esc:
        failures.append(
            f"escalated_decisions ({escalated_decisions}) > max_escalated_decisions ({max_esc})"
        )

    baseline_obj = expect.get("baseline_obj")
    baseline_identical: bool | None = None
    if baseline_obj is not None:
        diff = blackbox_core.diff_audits(baseline_obj, audit, float_tol=expect["float_tol"])
        baseline_identical = bool(diff["identical"])
        if not baseline_identical:
            dc = diff["decision_comparison"]
            failures.append(
                f"baseline_audit diff mismatch (status={dc['status']}, "
                f"divergent_steps={dc['divergent_steps']})"
            )

    return {
        "id": case_id,
        "passed": len(failures) == 0,
        "failures": failures,
        "framing_errors": framing_errors,
        "signature_errors": signature_errors,
        "unknown_msgid_count": unknown_msgid_count,
        "total_decisions": total_decisions,
        "passed_decisions": passed_decisions,
        "clamped_decisions": clamped_decisions,
        "escalated_decisions": escalated_decisions,
        "reason_counts": reason_counts,
        "baseline_identical": baseline_identical,
    }


def _build_gate_report(
    case_results: Sequence[dict[str, Any]],
    *,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Assemble and optionally atomically write a standard 8-key `follow-me-blackbox-gate/1` report."""
    cases_list = list(case_results)
    passed_cases = sum(1 for c in cases_list if c["passed"])
    failed_cases = len(cases_list) - passed_cases
    report: dict[str, Any] = {
        "schema": GATE_SCHEMA,
        "synthetic": True,
        "flight_ready": False,
        "passed": failed_cases == 0,
        "total_cases": len(cases_list),
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "cases": cases_list,
    }
    assert_no_forbidden_geo_keys(report)
    assert_no_forbidden_privacy_keys(report)
    if output_path is not None:
        report_text = _dumps_bounded_json(
            report,
            max_bytes=blackbox_io.MAX_AUDIT_BYTES,
            label="gate report",
        )
        blackbox_io.atomic_write_pairs(((output_path, report_text, "gate report"),))
    return report


def _open_and_scan_sweep_dir(
    raw_dir: Path | str, *, label: str
) -> tuple[Path, int | None, os.stat_result, list[tuple[str, str]]]:
    """Validate, open (with `O_DIRECTORY | O_NOFOLLOW` when supported), and strictly scan a sweep directory.

    Caller owns the returned `dir_fd` (when not `None`) and MUST close it in a `finally:` block.
    """
    norm_dir = _validate_existing_dir_path(raw_dir, label=label)

    def _validate_stem(stem: str) -> str:
        return _validate_gate_case_id(
            stem,
            label=f"invalid case id stem {_escape_path_segment(stem)!r} in {label}",
            forbid_leading_dot=True,
        )

    if blackbox_io._SUPPORTS_DIR_FD:
        dir_fd, dir_st = _open_existing_dir_fd(norm_dir, label=label)
        try:
            entries = _scan_strict_json_entries(
                norm_dir,
                dir_fd=dir_fd,
                label=label,
                max_entries=MAX_GATE_CASES,
                validate_stem=_validate_stem,
            )
        except BaseException:
            os.close(dir_fd)
            raise
        return norm_dir, dir_fd, dir_st, entries

    try:
        dir_st_fb = os.lstat(norm_dir)
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    entries = _scan_strict_json_entries(
        norm_dir,
        dir_fd=None,
        label=label,
        max_entries=MAX_GATE_CASES,
        validate_stem=_validate_stem,
    )
    return norm_dir, None, dir_st_fb, entries


def _read_and_parse_sweep_capture(
    norm_dir: Path,
    dir_fd: int | None,
    *,
    case_id: str,
    name: str,
    max_frames: int,
) -> CaptureEnvelope:
    """Read and parse a single capture file via open `dir_fd` (or bounded fallback path)."""
    max_capture = blackbox_io.MAX_CAPTURE_BYTES
    if dir_fd is not None:
        text = _read_bounded_text_in_dir_fd(
            dir_fd, name, max_bytes=max_capture, label=f"capture {case_id!r}"
        )
    else:
        text = _read_bounded_text(
            norm_dir / name, max_bytes=max_capture, label=f"capture {case_id!r}"
        )
    try:
        return loads_capture_envelope(text, max_frames=max_frames)
    except ValueError as exc:
        raise BlackboxError(f"capture {case_id!r}: {exc}") from exc


def _read_and_validate_sweep_baseline(
    norm_dir: Path,
    dir_fd: int | None,
    *,
    case_id: str,
    name: str,
) -> dict[str, Any]:
    """Read and validate a single baseline safety audit via open `dir_fd` (or bounded fallback path)."""
    max_audit = blackbox_io.MAX_AUDIT_BYTES
    if dir_fd is not None:
        text = _read_bounded_text_in_dir_fd(
            dir_fd, name, max_bytes=max_audit, label=f"baseline {case_id!r}"
        )
    else:
        text = _read_bounded_text(
            norm_dir / name, max_bytes=max_audit, label=f"baseline {case_id!r}"
        )
    parsed = _loads_strict_json(text, label=f"baseline {case_id!r}")
    if not isinstance(parsed, dict):
        raise BlackboxError(f"baseline {case_id!r} root must be a JSON object")
    validated = _validate_audit_dict(parsed, label=f"baseline {case_id!r}")
    assert_no_forbidden_geo_keys(validated)
    assert_no_forbidden_privacy_keys(validated)
    return validated


def _normalize_reason_filter(raw: Sequence[str] | None, field: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray, memoryview)):
        raise BlackboxError(f"{field} must be a sequence of non-empty strings")
    out: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not item:
            raise BlackboxError(f"{field}[{idx}] must be a non-empty string")
        out.append(item)
    return out


def sweep_capture_dir(
    capture_dir: Path | str,
    *,
    sample_hz: float | None = None,
    probe_yaw: float | None = None,
    probe_forward: float | None = None,
    probe_climb: float | None = None,
    probe_request_return_home: bool = False,
    envelope: SafetyEnvelope | None = None,
    envelope_file: Path | str | None = None,
    max_radius_m: Any = _UNSET,
    min_altitude_m: Any = _UNSET,
    max_altitude_m: Any = _UNSET,
    home_east_m: Any = _UNSET,
    home_north_m: Any = _UNSET,
    lookahead_m: float = 0.5,
    hover_speed_mps: float = DEFAULT_HOVER_SPEED_MPS,
    climb_speed_mps: float = DEFAULT_CLIMB_SPEED_MPS,
    yaw_rate_dps: float = DEFAULT_YAW_RATE_DPS,
    stale_after_s: float = DEFAULT_STALE_AFTER_S,
    system_id: int = 1,
    component_id: int = 1,
    target_system: int = 1,
    target_component: int = 1,
    accept_system_id: int | None = None,
    accept_component_id: int | None = None,
    kill_channel: int | None = None,
    kill_threshold_us: int = KILL_THRESHOLD_US,
    suppress_non_guided: bool = False,
    guided_custom_mode: int | None = None,
    require_gps_3d_fix: bool = False,
    escalate_on_gps_loss: bool = False,
    min_gps_satellites: int | None = None,
    max_gps_hdop: float | None = None,
    max_gps_h_acc_m: float | None = None,
    min_board_voltage_v: float | None = None,
    max_servo_saturation_us: int | None = None,
    max_saturated_motors: int = 1,
    servo_motor_channels: int = 4,
    require_firmware_capabilities: int | None = None,
    max_system_time_rollback_ms: int | None = None,
    require_sensor_health_mask: int | None = None,
    pilot_stick_deadband_us: int | None = None,
    pilot_stick_channels: Sequence[int] = (1, 2, 4),
    pilot_stick_trim_us: int = 1500,
    max_ahrs_error_rp: float | None = None,
    max_attitude_target_thrust: float | None = None,
    max_attitude_tracking_error_deg: float | None = None,
    max_imu_accel_g: float | None = None,
    max_imu_disagreement_g: float | None = None,
    max_baro_discrepancy_hpa: float | None = None,
    max_esc_rpm: int | float | None = None,
    max_esc_rpm_imbalance_pct: float | None = None,
    max_esc_temp_c: int | float | None = None,
    min_battery_voltage_v: float | None = None,
    require_battery_ok: bool = False,
    min_battery_remaining_pct: int | None = None,
    require_ekf_healthy: bool = False,
    max_ekf_variance: float | None = None,
    escalate_on_ekf_unhealthy: bool = False,
    max_vibration_mps2: float | None = None,
    max_tilt_deg: float | None = None,
    min_obstacle_distance_m: float | None = None,
    min_ground_clearance_m: float | None = None,
    suppress_on_fence_breach: bool = False,
    escalate_return_home: bool = False,
    escalate_action: str = "rtl",
    escalation_retry_interval_s: float | None = None,
    escalation_max_attempts: int = 1,
    rtl_custom_mode: int | None = None,
    land_custom_mode: int | None = None,
    max_decision_log: int = DEFAULT_MAX_DECISION_LOG,
    signing_key_hex: str | None = None,
    signing_key_file: Path | str | None = None,
    signing_accept_unsigned: bool = False,
    max_framing_errors: int = 0,
    max_signature_errors: int = 0,
    max_unknown_msgids: int | None = None,
    require_reasons: Sequence[str] = (),
    forbid_reasons: Sequence[str] = (),
    min_passed_decisions: int | None = None,
    max_clamped: int | None = None,
    min_clamped: int | None = None,
    max_escalations: int | None = None,
    require_no_escalation: bool = False,
    baseline_dir: Path | str | None = None,
    float_tol: float = blackbox_core.DEFAULT_FLOAT_TOL,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Fail-closed campaign sweep over a directory of 1..32 `.json` captures emitting `follow-me-blackbox-gate/1`."""
    _check_int(max_frames, "--max-frames", minimum=1, maximum=1_000_000)
    max_framing_checked = _check_int(max_framing_errors, "--max-framing-errors", minimum=0)
    max_sig_checked = _check_int(max_signature_errors, "--max-signature-errors", minimum=0)
    max_unk_checked = (
        _check_int(max_unknown_msgids, "--max-unknown-msgids", minimum=0)
        if max_unknown_msgids is not None
        else None
    )
    req_reasons = _normalize_reason_filter(require_reasons, "--require-reason")
    forb_reasons = _normalize_reason_filter(forbid_reasons, "--forbid-reason")
    min_passed_checked = (
        _check_int(min_passed_decisions, "--min-passed-decisions", minimum=0)
        if min_passed_decisions is not None
        else None
    )
    max_clamped_checked = (
        _check_int(max_clamped, "--max-clamped", minimum=0)
        if max_clamped is not None
        else None
    )
    min_clamped_checked = (
        _check_int(min_clamped, "--min-clamped", minimum=0)
        if min_clamped is not None
        else None
    )
    if not isinstance(require_no_escalation, bool):
        raise BlackboxError("--require-no-escalation must be a bool")
    if require_no_escalation and max_escalations is not None:
        raise BlackboxError(
            "--require-no-escalation and --max-escalations are mutually exclusive"
        )
    max_esc_checked = (
        0
        if require_no_escalation
        else (
            _check_int(max_escalations, "--max-escalations", minimum=0)
            if max_escalations is not None
            else None
        )
    )
    tol_checked = _check_finite_float(float_tol, "--float-tol", minimum=0.0)

    output_norm: Path | None = None
    if output_path is not None:
        output_norm = validate_output_destination(output_path, label="gate report")
        if envelope_file is not None:
            check_distinct_output_paths(
                output_norm, envelope_file, label_a="gate report", label_b="envelope file"
            )
        if signing_key_file is not None:
            check_distinct_output_paths(
                output_norm, signing_key_file, label_a="gate report", label_b="signing key file"
            )

    resolved_envelope = _resolve_safety_envelope(
        envelope=envelope,
        envelope_file=envelope_file,
        max_radius_m=max_radius_m,
        min_altitude_m=min_altitude_m,
        max_altitude_m=max_altitude_m,
        home_east_m=home_east_m,
        home_north_m=home_north_m,
    )
    resolved_key_hex = _resolve_signing_key_hex(signing_key_hex, signing_key_file)
    # Fail closed upfront on malformed probe, signing, supervisor, or adapter parameters
    # before opening or reading any capture/baseline file body.
    _check_finite_float(
        blackbox_core.DEFAULT_SAMPLE_HZ if sample_hz is None else sample_hz,
        "--sample-hz",
        minimum=blackbox_core.MIN_SAMPLE_HZ,
        maximum=blackbox_core.MAX_SAMPLE_HZ,
    )
    _check_finite_float(
        0.0 if probe_yaw is None else probe_yaw, "--probe-yaw", minimum=-1.0, maximum=1.0
    )
    _check_finite_float(
        0.5 if probe_forward is None else probe_forward,
        "--probe-forward",
        minimum=-1.0,
        maximum=1.0,
    )
    _check_finite_float(
        0.0 if probe_climb is None else probe_climb, "--probe-climb", minimum=-1.0, maximum=1.0
    )
    if not isinstance(probe_request_return_home, bool):
        raise BlackboxError("--probe-request-return-home must be a bool")

    probe_signing = _build_signing(
        resolved_key_hex, signing_accept_unsigned=signing_accept_unsigned
    )
    try:
        SafetySupervisor(
            resolved_envelope,
            lookahead_m=lookahead_m,
            escalate_return_home=escalate_return_home,
            escalate_action=escalate_action,
            suppress_non_guided=suppress_non_guided,
            guided_custom_mode=guided_custom_mode,
            require_gps_3d_fix=require_gps_3d_fix,
            escalate_on_gps_loss=escalate_on_gps_loss,
            min_battery_voltage_v=min_battery_voltage_v,
            suppress_on_fence_breach=suppress_on_fence_breach,
            min_obstacle_distance_m=min_obstacle_distance_m,
            min_ground_clearance_m=min_ground_clearance_m,
            max_tilt_deg=max_tilt_deg,
            escalation_retry_interval_s=escalation_retry_interval_s,
            escalation_max_attempts=escalation_max_attempts,
            rtl_custom_mode=rtl_custom_mode,
            land_custom_mode=land_custom_mode,
            require_ekf_healthy=require_ekf_healthy,
            max_ekf_variance=max_ekf_variance,
            escalate_on_ekf_unhealthy=escalate_on_ekf_unhealthy,
            require_battery_ok=require_battery_ok,
            min_battery_remaining_pct=min_battery_remaining_pct,
            max_vibration_mps2=max_vibration_mps2,
            min_gps_satellites=min_gps_satellites,
            max_gps_hdop=max_gps_hdop,
            max_gps_h_acc_m=max_gps_h_acc_m,
            min_board_voltage_v=min_board_voltage_v,
            max_servo_saturation_us=max_servo_saturation_us,
            max_saturated_motors=max_saturated_motors,
            servo_motor_channels=servo_motor_channels,
            require_firmware_capabilities=require_firmware_capabilities,
            max_system_time_rollback_ms=max_system_time_rollback_ms,
            require_sensor_health_mask=require_sensor_health_mask,
            pilot_stick_deadband_us=pilot_stick_deadband_us,
            pilot_stick_channels=pilot_stick_channels,
            pilot_stick_trim_us=pilot_stick_trim_us,
            max_ahrs_error_rp=max_ahrs_error_rp,
            max_attitude_target_thrust=max_attitude_target_thrust,
            max_attitude_tracking_error_deg=max_attitude_tracking_error_deg,
            max_imu_accel_g=max_imu_accel_g,
            max_imu_disagreement_g=max_imu_disagreement_g,
            max_baro_discrepancy_hpa=max_baro_discrepancy_hpa,
            max_esc_rpm=max_esc_rpm,
            max_esc_rpm_imbalance_pct=max_esc_rpm_imbalance_pct,
            max_esc_temp_c=max_esc_temp_c,
            record_decisions=True,
            max_decision_log=max_decision_log,
        )
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc
    _make_adapter(
        ReplayTransport(()),
        system_id=system_id,
        component_id=component_id,
        target_system=target_system,
        target_component=target_component,
        accept_system_id=accept_system_id,
        accept_component_id=accept_component_id,
        hover_speed_mps=hover_speed_mps,
        climb_speed_mps=climb_speed_mps,
        yaw_rate_dps=yaw_rate_dps,
        stale_after_s=stale_after_s,
        kill_channel=kill_channel,
        kill_threshold_us=kill_threshold_us,
        signing=probe_signing,
    )

    cap_fd: int | None = None
    base_fd: int | None = None
    try:
        cap_dir_norm, cap_fd, cap_dir_st, cap_entries = _open_and_scan_sweep_dir(
            capture_dir, label="capture directory"
        )
        if output_norm is not None:
            _check_output_not_in_dir(
                output_norm,
                cap_dir_norm,
                cap_dir_st,
                output_label="gate report",
                dir_label="capture directory",
            )
            for cid, fname in cap_entries:
                check_distinct_output_paths(
                    output_norm,
                    cap_dir_norm / fname,
                    label_a="gate report",
                    label_b=f"capture {cid!r}",
                )

        base_dir_norm: Path | None = None
        base_by_id: dict[str, str] = {}
        if baseline_dir is not None:
            base_dir_norm, base_fd, base_dir_st, base_entries = _open_and_scan_sweep_dir(
                baseline_dir, label="baseline directory"
            )
            if (
                os.path.abspath(os.path.normpath(str(base_dir_norm)))
                == os.path.abspath(os.path.normpath(str(cap_dir_norm)))
                or os.path.samestat(cap_dir_st, base_dir_st)
            ):
                raise BlackboxError(
                    "--baseline-dir must be a different directory from capture directory"
                )
            base_by_id = dict(base_entries)
            for cid, _fname in cap_entries:
                if cid not in base_by_id:
                    raise BlackboxError(
                        f"baseline directory missing baseline audit for case {cid!r}"
                    )
            if output_norm is not None:
                _check_output_not_in_dir(
                    output_norm,
                    base_dir_norm,
                    base_dir_st,
                    output_label="gate report",
                    dir_label="baseline directory",
                )
                for b_cid, bname in base_entries:
                    check_distinct_output_paths(
                        output_norm,
                        base_dir_norm / bname,
                        label_a="gate report",
                        label_b=f"baseline {b_cid!r}",
                    )

        case_results: list[dict[str, Any]] = []
        for case_id, fname in cap_entries:
            capture_env = _read_and_parse_sweep_capture(
                cap_dir_norm, cap_fd, case_id=case_id, name=fname, max_frames=max_frames
            )
            baseline_obj: dict[str, Any] | None = None
            if base_dir_norm is not None:
                baseline_obj = _read_and_validate_sweep_baseline(
                    base_dir_norm, base_fd, case_id=case_id, name=base_by_id[case_id]
                )
            include_decisions = baseline_obj is not None and "decisions" in baseline_obj

            audit, wire_diag = blackbox_core._evaluate_capture_core(
                None,
                schedule_path=None,
                sample_hz=sample_hz,
                probe_yaw=probe_yaw,
                probe_forward=probe_forward,
                probe_climb=probe_climb,
                probe_request_return_home=probe_request_return_home,
                envelope=resolved_envelope,
                envelope_file=None,
                lookahead_m=lookahead_m,
                hover_speed_mps=hover_speed_mps,
                climb_speed_mps=climb_speed_mps,
                yaw_rate_dps=yaw_rate_dps,
                stale_after_s=stale_after_s,
                system_id=system_id,
                component_id=component_id,
                target_system=target_system,
                target_component=target_component,
                accept_system_id=accept_system_id,
                accept_component_id=accept_component_id,
                kill_channel=kill_channel,
                kill_threshold_us=kill_threshold_us,
                suppress_non_guided=suppress_non_guided,
                guided_custom_mode=guided_custom_mode,
                require_gps_3d_fix=require_gps_3d_fix,
                escalate_on_gps_loss=escalate_on_gps_loss,
                min_gps_satellites=min_gps_satellites,
                max_gps_hdop=max_gps_hdop,
                max_gps_h_acc_m=max_gps_h_acc_m,
                min_board_voltage_v=min_board_voltage_v,
                max_servo_saturation_us=max_servo_saturation_us,
                max_saturated_motors=max_saturated_motors,
                servo_motor_channels=servo_motor_channels,
                require_firmware_capabilities=require_firmware_capabilities,
                max_system_time_rollback_ms=max_system_time_rollback_ms,
                require_sensor_health_mask=require_sensor_health_mask,
                pilot_stick_deadband_us=pilot_stick_deadband_us,
                pilot_stick_channels=pilot_stick_channels,
                pilot_stick_trim_us=pilot_stick_trim_us,
                max_ahrs_error_rp=max_ahrs_error_rp,
                max_attitude_target_thrust=max_attitude_target_thrust,
                max_attitude_tracking_error_deg=max_attitude_tracking_error_deg,
                max_imu_accel_g=max_imu_accel_g,
                max_imu_disagreement_g=max_imu_disagreement_g,
                max_baro_discrepancy_hpa=max_baro_discrepancy_hpa,
                max_esc_rpm=max_esc_rpm,
                max_esc_rpm_imbalance_pct=max_esc_rpm_imbalance_pct,
                max_esc_temp_c=max_esc_temp_c,
                min_battery_voltage_v=min_battery_voltage_v,
                require_battery_ok=require_battery_ok,
                min_battery_remaining_pct=min_battery_remaining_pct,
                require_ekf_healthy=require_ekf_healthy,
                max_ekf_variance=max_ekf_variance,
                escalate_on_ekf_unhealthy=escalate_on_ekf_unhealthy,
                max_vibration_mps2=max_vibration_mps2,
                max_tilt_deg=max_tilt_deg,
                min_obstacle_distance_m=min_obstacle_distance_m,
                min_ground_clearance_m=min_ground_clearance_m,
                suppress_on_fence_breach=suppress_on_fence_breach,
                escalate_return_home=escalate_return_home,
                escalate_action=escalate_action,
                escalation_retry_interval_s=escalation_retry_interval_s,
                escalation_max_attempts=escalation_max_attempts,
                rtl_custom_mode=rtl_custom_mode,
                land_custom_mode=land_custom_mode,
                max_decision_log=max_decision_log,
                signing_key_hex=resolved_key_hex,
                signing_key_file=None,
                signing_accept_unsigned=signing_accept_unsigned,
                include_decisions=include_decisions,
                max_frames=max_frames,
                output_path=None,
                drain_remaining_wire=True,
                _preloaded_frames=capture_env.frames,
            )

            expect = {
                "max_framing_errors": max_framing_checked,
                "max_signature_errors": max_sig_checked,
                "max_unknown_msgids": max_unk_checked,
                "require_reasons": req_reasons,
                "forbid_reasons": forb_reasons,
                "min_passed_decisions": min_passed_checked,
                "max_clamped_decisions": max_clamped_checked,
                "min_clamped_decisions": min_clamped_checked,
                "exact_escalated_decisions": None,
                "max_escalated_decisions": max_esc_checked,
                "baseline_obj": baseline_obj,
                "float_tol": tol_checked,
            }
            case_results.append(_evaluate_gate_case(case_id, audit, wire_diag, expect))
            del capture_env, baseline_obj, audit
    finally:
        try:
            if base_fd is not None:
                try:
                    os.close(base_fd)
                except OSError:
                    pass
        finally:
            if cap_fd is not None:
                try:
                    os.close(cap_fd)
                except OSError:
                    pass

    return _build_gate_report(case_results, output_path=output_norm)


def run_gate_suite(
    suite_path: Path | str,
    *,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run a declarative multi-capture CI policy suite and emit `follow-me-blackbox-gate/1`."""
    _check_int(max_frames, "--max-frames", minimum=1, maximum=1_000_000)
    if output_path is not None:
        validate_output_destination(output_path, label="gate report")

    suite_p = Path(suite_path)
    if output_path is not None:
        check_distinct_output_paths(
            output_path, suite_p, label_a="gate report", label_b="gate suite"
        )
    text = _read_bounded_text(
        suite_p,
        max_bytes=MAX_GATE_SUITE_BYTES,
        label="gate suite",
    )
    obj = _loads_strict_json(text, label="gate suite")
    if not isinstance(obj, dict):
        raise BlackboxError("gate suite root must be a JSON object")
    assert_no_forbidden_geo_keys(obj, _path="gate_suite")
    assert_no_forbidden_privacy_keys(obj, _path="gate_suite")

    extra_root = sorted(set(obj.keys()) - _GATE_SUITE_ALLOWED_KEYS)
    if extra_root:
        raise BlackboxError(f"gate suite has unexpected keys: {extra_root}")
    if obj.get("schema") != GATE_SUITE_SCHEMA:
        raise BlackboxError(f"unsupported gate suite schema: {obj.get('schema')!r}")
    if "description" in obj and not isinstance(obj["description"], str):
        raise BlackboxError("gate suite description must be a string")

    raw_cases = obj.get("cases")
    max_cases = MAX_GATE_CASES
    if not isinstance(raw_cases, list) or not (1 <= len(raw_cases) <= max_cases):
        raise BlackboxError(
            f"gate suite 'cases' must be a list of 1..{max_cases} case objects"
        )

    suite_dir = suite_p.parent
    _check_no_symlink_components(suite_dir, label="gate suite directory", allow_dot=True)

    # Validate every case upfront so malformed suites fail closed before running or writing output.
    parsed_cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, raw_case in enumerate(raw_cases):
        if not isinstance(raw_case, dict):
            raise BlackboxError(f"gate suite cases[{idx}] must be a JSON object")
        extra_case = sorted(set(raw_case.keys()) - _GATE_CASE_ALLOWED_KEYS)
        if extra_case:
            raise BlackboxError(f"gate suite cases[{idx}] has unexpected keys: {extra_case}")
        case_id = _validate_gate_case_id(
            raw_case.get("id"), label=f"gate suite cases[{idx}].id"
        )
        if case_id in seen_ids:
            raise BlackboxError(f"duplicate gate suite case id {case_id!r}")
        seen_ids.add(case_id)
        if "description" in raw_case and not isinstance(raw_case["description"], str):
            raise BlackboxError(f"case {case_id!r}.description must be a string")
        if "capture" not in raw_case:
            raise BlackboxError(f"case {case_id!r} missing required key 'capture'")

        capture_path = _resolve_suite_relative_path(
            suite_dir, raw_case["capture"], label=f"case {case_id!r}.capture"
        )
        schedule_path = (
            _resolve_suite_relative_path(
                suite_dir, raw_case["schedule"], label=f"case {case_id!r}.schedule"
            )
            if "schedule" in raw_case
            else None
        )
        envelope_file = (
            _resolve_suite_relative_path(
                suite_dir, raw_case["envelope_file"], label=f"case {case_id!r}.envelope_file"
            )
            if "envelope_file" in raw_case
            else None
        )
        signing_key_file = (
            _resolve_suite_relative_path(
                suite_dir,
                raw_case["signing_key_file"],
                label=f"case {case_id!r}.signing_key_file",
            )
            if "signing_key_file" in raw_case
            else None
        )
        gates = _parse_gate_kwargs(raw_case.get("gates"), case_id=case_id)
        expect = _parse_gate_expect(raw_case.get("expect"), suite_dir=suite_dir, case_id=case_id)
        parsed_cases.append(
            {
                "id": case_id,
                "capture_path": capture_path,
                "schedule_path": schedule_path,
                "envelope_file": envelope_file,
                "signing_key_file": signing_key_file,
                "gates": gates,
                "expect": expect,
            }
        )

    if output_path is not None:
        for spec in parsed_cases:
            cid = spec["id"]
            for input_label, input_path in (
                (f"case {cid!r}.capture", spec["capture_path"]),
                (f"case {cid!r}.schedule", spec["schedule_path"]),
                (f"case {cid!r}.envelope_file", spec["envelope_file"]),
                (f"case {cid!r}.signing_key_file", spec["signing_key_file"]),
                (f"case {cid!r}.expect.baseline_audit", spec["expect"]["baseline_path"]),
            ):
                if input_path is not None:
                    check_distinct_output_paths(
                        output_path, input_path, label_a="gate report", label_b=input_label
                    )

    case_results: list[dict[str, Any]] = []
    for spec in parsed_cases:
        case_id = spec["id"]
        expect = spec["expect"]
        baseline_obj = expect["baseline_obj"]
        include_decisions = baseline_obj is not None and "decisions" in baseline_obj

        audit, wire_diag = blackbox_core._evaluate_capture_core(
            spec["capture_path"],
            schedule_path=spec["schedule_path"],
            envelope_file=spec["envelope_file"],
            signing_key_file=spec["signing_key_file"],
            include_decisions=include_decisions,
            max_frames=max_frames,
            output_path=None,
            drain_remaining_wire=True,
            **spec["gates"],
        )
        case_results.append(_evaluate_gate_case(case_id, audit, wire_diag, expect))

    return _build_gate_report(case_results, output_path=output_path)

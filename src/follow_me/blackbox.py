"""Offline pure-stdlib MAVLink 2 black-box capture inspector, privacy stripper,
counterfactual `SafetySupervisor` evaluator, safety-audit differ, declarative policy-suite
gate runner, and directory-campaign sweep runner.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Thin CLI and backward-compatible re-export facade backed by three strictly acyclic
single-concern modules (`blackbox_io` -> `blackbox_core` -> `blackbox_gate` -> `blackbox`).
Composes only unmodified public APIs from `follow_me.sitl_bridge`,
`follow_me.safety_supervisor`, and `follow_me.controller.Command`. Never touches
live network sockets, real hardware, or flight controllers, and never emits global
latitude/longitude keys (`lat`, `lon`, `latitude`, `longitude`, `lat_deg`, `lon_deg`)
or hardware/wall-clock privacy keys (`uid`, `uid2`, `time_unix_usec`)
in any `inspect`, `evaluate`, `diff`, `gate`, or `sweep` JSON output.

Usage:
  PYTHONPATH=src python3 -m follow_me.blackbox inspect <capture.json> [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox strip <capture.json> --output <clean.json> [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox evaluate <capture.json> [--schedule <file.json> | --sample-hz HZ] [--envelope-file <env.json>] [gates...] [--output <audit.json>] [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox diff <audit_a.json> <audit_b.json> [--fail-on-diff] [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox gate <suite.json> [--output <report.json>] [--json] [--max-frames N]
  PYTHONPATH=src python3 -m follow_me.blackbox sweep <capture_dir> [--baseline-dir <dir>] [--envelope-file <env.json>] [gates...] [expectations...] [--output <report.json>] [--json] [--fail-on-fail]
"""

from __future__ import annotations

import argparse
import json  # Re-exported so `monkeypatch.setattr(blackbox.json, "loads", ...)` stays intact.
import sys
import types
from collections.abc import Mapping
from typing import Any

import follow_me.blackbox_core as _blackbox_core
import follow_me.blackbox_gate as _blackbox_gate
import follow_me.blackbox_io as _blackbox_io
from follow_me.blackbox_core import (
    AUDIT_DIFF_SCHEMA,
    DEFAULT_FLOAT_TOL,
    DEFAULT_MAX_DIVERGENCES,
    DEFAULT_SAMPLE_HZ,
    ENVELOPE_SCHEMA,
    INSPECT_SCHEMA,
    MAX_DIVERGENCES_CAP,
    MAX_EXCLUSION_POLYGONS,
    MAX_POLYGON_VERTICES,
    MAX_SAMPLE_HZ,
    MAX_SCHEDULE_STEPS,
    MAX_STATUSTEXTS,
    MIN_SAMPLE_HZ,
    STRIP_SCHEMA,
    StripFilterResult,
    _DEFAULT_HOME_EAST_M,
    _DEFAULT_HOME_NORTH_M,
    _DEFAULT_MAX_ALTITUDE_M,
    _DEFAULT_MAX_RADIUS_M,
    _DEFAULT_MIN_ALTITUDE_M,
    _decision_snapshot,
    _evaluate_capture_core,
    diff_audit_files,
    diff_audits,
    evaluate_capture,
    filter_capture_frames_for_strip,
    inspect_capture,
    load_envelope_file,
    strip_capture,
)
from follow_me.blackbox_gate import (
    GATE_SCHEMA,
    GATE_SUITE_SCHEMA,
    MAX_GATE_CASES,
    MAX_GATE_SUITE_BYTES,
    _normalize_reason_filter,
    _read_and_parse_sweep_capture,
    run_gate_suite,
    sweep_capture_dir,
)
from follow_me.blackbox_io import (
    BlackboxError,
    FORBIDDEN_GEO_KEYS,
    FORBIDDEN_PRIVACY_KEYS,
    MAX_AUDIT_BYTES,
    MAX_CAPTURE_BYTES,
    MAX_ENVELOPE_BYTES,
    MAX_JSON_DEPTH,
    MAX_SCHEDULE_BYTES,
    MAX_SIGNING_KEY_FILE_BYTES,
    _SUPPORTS_DIR_FD,
    _UNSET,
    _assert_no_forbidden_geo_keys,
    _dumps_bounded_json,
    _dumps_strict_json,
    _escape_path_segment,
    _strip_forbidden_geo_keys,
    assert_no_forbidden_geo_keys,
    assert_no_forbidden_privacy_keys,
    atomic_write_pairs,
    atomic_write_text,
    check_distinct_output_paths,
    validate_output_destination,
)
from follow_me.safety_supervisor import DEFAULT_MAX_DECISION_LOG
from follow_me.sitl_bridge import (
    DEFAULT_CLIMB_SPEED_MPS,
    DEFAULT_HOVER_SPEED_MPS,
    DEFAULT_MAX_CAPTURED_FRAMES,
    DEFAULT_STALE_AFTER_S,
    DEFAULT_YAW_RATE_DPS,
    KILL_THRESHOLD_US,
    MavlinkError,
)

__all__ = (
    "AUDIT_DIFF_SCHEMA",
    "BlackboxError",
    "DEFAULT_FLOAT_TOL",
    "DEFAULT_MAX_DIVERGENCES",
    "DEFAULT_SAMPLE_HZ",
    "ENVELOPE_SCHEMA",
    "FORBIDDEN_GEO_KEYS",
    "FORBIDDEN_PRIVACY_KEYS",
    "GATE_SCHEMA",
    "GATE_SUITE_SCHEMA",
    "INSPECT_SCHEMA",
    "MAX_AUDIT_BYTES",
    "MAX_CAPTURE_BYTES",
    "MAX_DIVERGENCES_CAP",
    "MAX_ENVELOPE_BYTES",
    "MAX_EXCLUSION_POLYGONS",
    "MAX_GATE_CASES",
    "MAX_GATE_SUITE_BYTES",
    "MAX_JSON_DEPTH",
    "MAX_POLYGON_VERTICES",
    "MAX_SAMPLE_HZ",
    "MAX_SCHEDULE_BYTES",
    "MAX_SCHEDULE_STEPS",
    "MAX_SIGNING_KEY_FILE_BYTES",
    "MAX_STATUSTEXTS",
    "MIN_SAMPLE_HZ",
    "STRIP_SCHEMA",
    "StripFilterResult",
    "assert_no_forbidden_geo_keys",
    "assert_no_forbidden_privacy_keys",
    "atomic_write_pairs",
    "atomic_write_text",
    "build_parser",
    "check_distinct_output_paths",
    "diff_audit_files",
    "diff_audits",
    "evaluate_capture",
    "filter_capture_frames_for_strip",
    "inspect_capture",
    "load_envelope_file",
    "main",
    "run_gate_suite",
    "strip_capture",
    "sweep_capture_dir",
    "validate_output_destination",
)

_OWNER_MODULES: dict[str, types.ModuleType] = {
    **{
        name: _blackbox_io
        for name in (
            *_blackbox_io.__all__,
            "_SUPPORTS_DIR_FD",
            "_UNSET",
            "_assert_no_forbidden_geo_keys",
            "_dumps_bounded_json",
            "_dumps_strict_json",
            "_escape_path_segment",
            "_strip_forbidden_geo_keys",
        )
    },
    **{
        name: _blackbox_core
        for name in (
            *_blackbox_core.__all__,
            "_DEFAULT_HOME_EAST_M",
            "_DEFAULT_HOME_NORTH_M",
            "_DEFAULT_MAX_ALTITUDE_M",
            "_DEFAULT_MAX_RADIUS_M",
            "_DEFAULT_MIN_ALTITUDE_M",
            "_decision_snapshot",
            "_evaluate_capture_core",
        )
    },
    **{
        name: _blackbox_gate
        for name in (
            *_blackbox_gate.__all__,
            "_normalize_reason_filter",
            "_read_and_parse_sweep_capture",
        )
    },
}


class _BlackboxFacadeModule(types.ModuleType):
    """Module subclass propagating re-exported attribute reads, writes, and deletes to owners."""

    def __getattribute__(self, name: str) -> Any:
        owner = _OWNER_MODULES.get(name)
        if owner is not None:
            return getattr(owner, name)
        return super().__getattribute__(name)

    def __setattr__(self, name: str, value: Any) -> None:
        owner = _OWNER_MODULES.get(name)
        if owner is not None:
            setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        owner = _OWNER_MODULES.get(name)
        if owner is not None and hasattr(owner, name):
            delattr(owner, name)
        super().__delattr__(name)


class _CliExit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _BlackboxParser(argparse.ArgumentParser):
    """Non-exiting ArgumentParser returning clean status codes without raw SystemExit."""

    def exit(self, status: int = 0, message: str | None = None) -> None:  # type: ignore[override]
        if message:
            stream = sys.stdout if status == 0 else sys.stderr
            stream.write(message)
        raise _CliExit(status)

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n")


def _format_bounds_pair(bounds: Mapping[str, Any] | None, *, fmt: str = ".2f") -> str | None:
    if bounds is None:
        return None
    return f"{bounds['min']:{fmt}}..{bounds['max']:{fmt}}"


def _format_inspect_text(report: Mapping[str, Any]) -> str:
    ws = report["wire_summary"]
    diag = report["adapter_diagnostics"]
    tb = report["telemetry_bounds"]
    priv = report["privacy"]
    ap = diag["autopilot_state"]
    if ap is None:
        ap_str = "none"
    else:
        ap_str = (
            f"armed={ap['armed']} mode={ap['custom_mode']} "
            f"guided_ready={ap['guided_ready']} status={ap['system_status']}"
        )

    bound_parts: list[str] = []
    alt_str = _format_bounds_pair(tb["altitude_m"])
    if alt_str is not None:
        bound_parts.append(f"alt={alt_str}m")
    gs_str = _format_bounds_pair(tb["groundspeed_mps"])
    if gs_str is not None:
        bound_parts.append(f"gs={gs_str}m/s")
    bv_str = _format_bounds_pair(tb["battery_voltage_v"])
    if bv_str is not None:
        bound_parts.append(f"batt={bv_str}V")
    vcc_str = _format_bounds_pair(tb["board_voltage_v"])
    if vcc_str is not None:
        bound_parts.append(f"vcc={vcc_str}V")
    if tb["max_vibration_mps2"] is not None:
        bound_parts.append(f"max_vib={tb['max_vibration_mps2']:.2f}")
    if tb["max_tilt_deg"] is not None:
        bound_parts.append(f"max_tilt={tb['max_tilt_deg']:.1f}deg")
    if tb["min_gps_satellites"] is not None:
        bound_parts.append(f"min_sats={tb['min_gps_satellites']}")
    if tb["max_gps_hdop"] is not None:
        bound_parts.append(f"max_hdop={tb['max_gps_hdop']:.2f}")
    if tb["max_gps_h_acc_m"] is not None:
        bound_parts.append(f"max_h_acc={tb['max_gps_h_acc_m']:.2f}m")
    if tb["max_ekf_variance"] is not None:
        bound_parts.append(f"max_ekf_var={tb['max_ekf_variance']:.2f}")
    if tb["ekf_unhealthy_samples"]:
        bound_parts.append(f"ekf_unhealthy={tb['ekf_unhealthy_samples']}")
    if tb["fence_breach_samples"]:
        bound_parts.append(f"fence_breaches={tb['fence_breach_samples']}")
    if tb.get("max_servo_raw_us") is not None:
        bound_parts.append(f"max_servo={tb['max_servo_raw_us']}us")
    if tb.get("nav_max_xtrack_error_m") is not None:
        bound_parts.append(f"max_xtrack={tb['nav_max_xtrack_error_m']:.2f}m")
    if tb.get("system_time_max_rollback_ms") is not None:
        bound_parts.append(
            f"clock_rollback={tb['system_time_max_rollback_ms']}ms(n={tb['system_time_rollback_count']})"
        )
    if tb.get("imu_max_accel_g") is not None:
        bound_parts.append(f"imu_max_g={tb['imu_max_accel_g']:.2f}g")
    baro_str = _format_bounds_pair(tb.get("baro_pressure_hpa"))
    if baro_str is not None:
        bound_parts.append(f"baro={baro_str}hPa")
    if tb.get("ahrs_max_error_rp") is not None:
        bound_parts.append(f"ahrs_err_rp={tb['ahrs_max_error_rp']:.3f}")
    if tb.get("attitude_target_max_thrust") is not None:
        bound_parts.append(f"att_thrust={tb['attitude_target_max_thrust']:.2f}")
    if tb.get("max_attitude_tracking_error_deg") is not None:
        bound_parts.append(f"att_err={tb['max_attitude_tracking_error_deg']:.1f}deg")
    if tb.get("max_imu_disagreement_g") is not None:
        bound_parts.append(f"imu_dis={tb['max_imu_disagreement_g']:.3f}g")
    if tb.get("max_baro_discrepancy_hpa") is not None:
        bound_parts.append(f"baro_dis={tb['max_baro_discrepancy_hpa']:.2f}hPa")
    if tb.get("max_esc_rpm") is not None:
        bound_parts.append(f"esc_rpm={tb['max_esc_rpm']}")
    if tb.get("max_esc_rpm_imbalance_pct") is not None:
        bound_parts.append(f"esc_imb={tb['max_esc_rpm_imbalance_pct']:.1f}%")
    if tb.get("max_esc_temp_c") is not None:
        bound_parts.append(f"esc_temp={tb['max_esc_temp_c']}C")
    if tb.get("rc_max_stick_deflection_us") is not None:
        bound_parts.append(f"rc_max_defl={tb['rc_max_stick_deflection_us']}us")
    if tb.get("sys_status_unhealthy_samples"):
        bound_parts.append(f"sys_unhealthy={tb['sys_status_unhealthy_samples']}")
    bounds_str = " ".join(bound_parts) if bound_parts else "none"
    av = report.get("autopilot_version")
    av_str = (
        f" fw={av['fw_version']}(type={av['fw_type']},caps=0x{av['capabilities']:x})"
        if isinstance(av, Mapping)
        else ""
    )

    kill_str = (
        f"manual_kill_latched={diag['manual_kill_latched']} "
        f"(cause={diag['manual_kill_cause']})"
        if diag["manual_kill_latched"]
        else f"manual_kill_latched={diag['manual_kill_latched']}"
    )

    lines = [
        f"schema={report['schema']} synthetic={report['synthetic']} flight_ready={report['flight_ready']}",
        (
            f"frames={ws['frame_count']} (in={ws['inbound_count']}, out={ws['outbound_count']}) "
            f"duration_s={ws['duration_s']:.3f} v2={ws['mavlink_v2_packets']} "
            f"v1={ws['mavlink_v1_packets']} signed={ws['signed_packets']} "
            f"malformed={ws['malformed_packets']}"
        ),
        (
            f"decoded={diag['frames_decoded']} signed_verified={diag['frames_signed_verified']} "
            f"filtered={diag['frames_filtered']} dropped_stale={diag['frames_dropped_stale']} "
            f"duplicate={diag['frames_duplicate']} seq_restarts={diag['frames_seq_restarts']} "
            f"heartbeats={diag['heartbeat_count']} framing_errors={diag['framing_error_count']} "
            f"signature_errors={diag['signature_error_count']} "
            f"unknown_msgids={diag['unknown_msgid_count']} "
            f"wire_seq_gaps={diag['wire_seq_gap_count']} "
            f"statustext_incomplete_dropped={diag['statustext_incomplete_dropped']}"
        ),
        f"autopilot: {ap_str}{av_str} {kill_str}",
        f"bounds: {bounds_str}",
        (
            f"params={len(report['parameters'])} statustexts={len(report['statustexts'])} "
            f"(truncated={report['statustexts_truncated']})"
        ),
        (
            f"privacy: contains_global={priv['contains_global_position_frames']} "
            f"stripped_global={priv['stripped_global_position_frames']} "
            f"redacted_meta_geo={priv['redacted_metadata_geo_keys']} "
            f"audit_output_geo_free={priv['audit_output_geo_free']}"
        ),
    ]
    return "\n".join(lines) + "\n"


def _format_strip_text(receipt: Mapping[str, Any]) -> str:
    return (
        f"schema={receipt['schema']} flight_ready={receipt['flight_ready']} "
        f"input_frames={receipt['input_frames']} output_frames={receipt['output_frames']} "
        f"stripped_frames={receipt['stripped_frames']} "
        f"(global={receipt['stripped_global_position_frames']} "
        f"secret={receipt['stripped_secret_frames']} "
        f"other={receipt['stripped_unallowlisted_or_malformed_frames']}) "
        f"stripped_total={receipt['stripped_total_including_prior']} "
        f"redacted_meta_geo={receipt['redacted_metadata_geo_keys']} "
        f"contains_global={receipt['contains_global_position_frames']}\n"
    )


def _format_evaluate_text(audit: Mapping[str, Any]) -> str:
    esc = audit["escalation"]
    reasons = audit["reason_counts"]
    reasons_str = (
        ",".join(f"{_escape_path_segment(k)}={v}" for k, v in sorted(reasons.items()))
        if reasons
        else "none"
    )
    return (
        f"schema={audit['schema']} flight_ready={audit['flight_ready']} "
        f"total={audit['total_decisions']} passed={audit['passed_decisions']} "
        f"clamped={audit['clamped_decisions']} kill_latched={audit['kill_latched_decisions']} "
        f"dropped={audit['dropped_decisions']} "
        f"reasons={reasons_str} "
        f"rtl={esc['rtl_requested']} land={esc['land_requested']}\n"
    )


def _format_diff_text(diff: Mapping[str, Any]) -> str:
    dc = diff["decision_comparison"]
    td = diff["totals_delta"]
    totals_parts = [
        f"total={td['total_decisions']['delta']:+d}",
        f"passed={td['passed_decisions']['delta']:+d}",
        f"clamped={td['clamped_decisions']['delta']:+d}",
        f"kill_latched={td['kill_latched_decisions']['delta']:+d}",
    ]
    if td["retained_decisions"]["delta"] != 0 or td["dropped_decisions"]["delta"] != 0:
        totals_parts.append(f"retained={td['retained_decisions']['delta']:+d}")
        totals_parts.append(f"dropped={td['dropped_decisions']['delta']:+d}")

    nonzero_reasons = [
        f"{_escape_path_segment(k)}={v['delta']:+d}"
        for k, v in sorted(diff["reason_count_deltas"].items())
        if v["delta"] != 0
    ]
    reason_deltas_str = ",".join(nonzero_reasons) if nonzero_reasons else "none"
    added_escaped = [_escape_path_segment(r) for r in diff["added_reasons"]]
    removed_escaped = [_escape_path_segment(r) for r in diff["removed_reasons"]]

    if dc["status"] == "presence_mismatch":
        dec_line = (
            f"decisions ({dc['status']}): before_count={dc['before_count']} "
            f"after_count={dc['after_count']}"
        )
    else:
        dec_line = (
            f"decisions ({dc['status']}): compared={dc['compared_steps']} "
            f"matching={dc['matching_steps']} divergent={dc['divergent_steps']}"
        )

    lines = [
        f"schema={diff['schema']} flight_ready={diff['flight_ready']} identical={diff['identical']}",
        f"totals_delta: {' '.join(totals_parts)}",
        (
            f"reasons: added={added_escaped} removed={removed_escaped} "
            f"deltas={reason_deltas_str} "
            f"escalation_changes={sorted(diff['escalation_changes'].keys())}"
        ),
        dec_line,
    ]
    if diff.get("record_decisions_change") is not None:
        rdc = diff["record_decisions_change"]
        lines.append(
            f"record_decisions_change: before={rdc['before']} after={rdc['after']}"
        )
    if dc.get("first_divergence") is not None:
        fd = dc["first_divergence"]
        before_seq = fd["before"]["seq"] if fd["before"] is not None else None
        after_seq = fd["after"]["seq"] if fd["after"] is not None else None
        lines.append(
            f"first_divergence: index={fd['index']} kind={fd['kind']} "
            f"fields={fd['fields']} before_seq={before_seq} after_seq={after_seq}"
        )
    return "\n".join(lines) + "\n"


def _format_gate_text(report: Mapping[str, Any]) -> str:
    lines = [
        (
            f"schema={report['schema']} flight_ready={report['flight_ready']} "
            f"passed={report['passed']} cases={report['passed_cases']}/{report['total_cases']} "
            f"failed={report['failed_cases']}"
        )
    ]
    for case in report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        reasons = case["reason_counts"]
        reasons_str = (
            ",".join(f"{_escape_path_segment(k)}={v}" for k, v in sorted(reasons.items()))
            if reasons
            else "none"
        )
        base_str = (
            f" baseline_identical={case['baseline_identical']}"
            if case["baseline_identical"] is not None
            else ""
        )
        lines.append(
            f"  [{status}] {_escape_path_segment(case['id'])}: "
            f"decisions={case['total_decisions']} (pass={case['passed_decisions']}, "
            f"clamp={case['clamped_decisions']}, esc={case['escalated_decisions']}) "
            f"wire=(framing={case['framing_errors']}, sig={case['signature_errors']}, "
            f"unknown={case['unknown_msgid_count']}){base_str} reasons={reasons_str}"
        )
        for failure in case["failures"]:
            lines.append(f"    - {_escape_path_segment(failure)}")
    return "\n".join(lines) + "\n"


def _parse_int_mask(text: str) -> int:
    raw = text.strip()
    if not raw:
        raise argparse.ArgumentTypeError("bitmask must be a non-empty integer (decimal or 0x hex)")
    try:
        return int(raw, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid integer bitmask {text!r} (expected decimal or 0x hex)"
        ) from exc


def _parse_pilot_stick_channels_arg(raw: str) -> tuple[int, ...]:
    if not raw or not raw.strip():
        raise BlackboxError(
            "--pilot-stick-channels must be a comma-separated list of distinct integers in 1..18"
        )
    out: list[int] = []
    seen: set[int] = set()
    for token in raw.split(","):
        part = token.strip()
        if not part:
            raise BlackboxError(
                "--pilot-stick-channels must not contain empty entries"
            )
        try:
            ch = int(part, 10)
        except ValueError as exc:
            raise BlackboxError(
                f"invalid channel {part!r} in --pilot-stick-channels (expected integer in 1..18)"
            ) from exc
        if not 1 <= ch <= 18:
            raise BlackboxError(
                f"channel {ch} in --pilot-stick-channels out of range 1..18"
            )
        if ch in seen:
            raise BlackboxError(
                f"duplicate channel {ch} in --pilot-stick-channels"
            )
        seen.add(ch)
        out.append(ch)
    return tuple(out)


def _collect_numeric_flags(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Derive all `int`/`float` option flags dynamically from `build_parser()`."""
    flags: set[str] = set()
    stack: list[argparse.ArgumentParser] = [parser]
    while stack:
        current = stack.pop()
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                stack.extend(action.choices.values())
            elif action.type in (int, float, _parse_int_mask):
                for opt in action.option_strings:
                    if opt.startswith("-"):
                        flags.add(opt)
    return frozenset(flags)


def _bind_numeric_option_values(
    argv: list[str], *, numeric_flags: frozenset[str]
) -> list[str]:
    """Bind `--flag -val` into `--flag=-val` for numeric options so negative values parse cleanly."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            out.extend(argv[i:])
            break
        if token in numeric_flags and i + 1 < len(argv):
            nxt = argv[i + 1]
            if nxt.startswith("-") and not nxt.startswith("--") and nxt not in ("-h", "-"):
                out.append(f"{token}={nxt}")
                i += 2
                continue
        out.append(token)
        i += 1
    return out


def _add_adapter_args(
    parser: argparse.ArgumentParser, *, include_eval_only: bool = True
) -> None:
    if include_eval_only:
        parser.add_argument(
            "--system-id",
            type=int,
            default=1,
            help="Adapter MAVLink system ID for outbound frames (1..255)",
        )
        parser.add_argument(
            "--component-id",
            type=int,
            default=1,
            help="Adapter MAVLink component ID for outbound frames and ACK filtering (1..255)",
        )
    parser.add_argument(
        "--target-system",
        type=int,
        default=1,
        help="Autopilot target system ID (0..255)",
    )
    parser.add_argument(
        "--target-component",
        type=int,
        default=1,
        help="Autopilot target component ID (0..255)",
    )
    parser.add_argument(
        "--accept-system-id",
        type=int,
        default=None,
        help="Optional inbound sender system ID allowlist filter (1..255)",
    )
    parser.add_argument(
        "--accept-component-id",
        type=int,
        default=None,
        help="Optional inbound sender component ID allowlist filter (1..255)",
    )
    parser.add_argument(
        "--kill-channel",
        type=int,
        default=None,
        help="Optional 1-based RC channel index (1..18) that latches manual kill above threshold",
    )
    parser.add_argument(
        "--kill-threshold-us",
        type=int,
        default=KILL_THRESHOLD_US,
        help="RC PWM kill threshold in microseconds (1000..2000)",
    )
    if include_eval_only:
        parser.add_argument(
            "--stale-after-s",
            type=float,
            default=DEFAULT_STALE_AFTER_S,
            help="Telemetry staleness timeout in seconds (> 0)",
        )


def _add_signing_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--signing-key-hex",
        default=None,
        help="64-hex-char (32-byte) MAVLink 2 SHA-256-48 signing key (mutually exclusive with --signing-key-file)",
    )
    parser.add_argument(
        "--signing-key-file",
        default=None,
        help="Regular file containing 64-hex-char signing key (<= 256 B; mutually exclusive with --signing-key-hex)",
    )
    parser.add_argument(
        "--signing-accept-unsigned",
        action="store_true",
        help="Allow unsigned frames alongside --signing-key-hex or --signing-key-file",
    )


def _add_evaluation_policy_args(
    parser: argparse.ArgumentParser, *, has_schedule: bool = False
) -> None:
    """Register shared constant-probe, envelope, adapter, supervisor-gate, and signing flags."""
    sched_note = " when --schedule omitted" if has_schedule else ""
    parser.add_argument(
        "--sample-hz",
        type=float,
        default=None,
        help=f"Constant-probe sampling rate in Hz ({MIN_SAMPLE_HZ}..{MAX_SAMPLE_HZ}; uses {DEFAULT_SAMPLE_HZ}{sched_note})",
    )
    parser.add_argument(
        "--probe-yaw",
        type=float,
        default=None,
        help=f"Constant-probe normalized yaw in [-1.0, 1.0] (uses 0.0{sched_note})",
    )
    parser.add_argument(
        "--probe-forward",
        type=float,
        default=None,
        help=f"Constant-probe normalized forward in [-1.0, 1.0] (uses 0.5{sched_note})",
    )
    parser.add_argument(
        "--probe-climb",
        type=float,
        default=None,
        help=f"Constant-probe normalized climb in [-1.0, 1.0] (uses 0.0{sched_note})",
    )
    parser.add_argument(
        "--probe-request-return-home",
        action="store_true",
        help=(
            "Pass request_return_home=True on each probe step (mutually exclusive with --schedule)"
            if has_schedule
            else "Pass request_return_home=True on each probe step"
        ),
    )

    # SafetyEnvelope & adapter kinematics
    parser.add_argument(
        "--envelope-file",
        default=None,
        help="Path to follow-me-safety-envelope/1 JSON (inclusion/exclusion polygons; mutually exclusive with scalar envelope flags)",
    )
    parser.add_argument(
        "--max-radius-m",
        type=float,
        default=None,
        help=f"Horizontal geofence radius around home in meters (> 0; uses {_DEFAULT_MAX_RADIUS_M} when --envelope-file omitted)",
    )
    parser.add_argument(
        "--min-altitude-m",
        type=float,
        default=None,
        help=f"Minimum allowed local altitude floor in meters (>= 0; uses {_DEFAULT_MIN_ALTITUDE_M} when --envelope-file omitted)",
    )
    parser.add_argument(
        "--max-altitude-m",
        type=float,
        default=None,
        help=f"Maximum allowed local altitude ceiling in meters (> --min-altitude-m; uses {_DEFAULT_MAX_ALTITUDE_M} when --envelope-file omitted)",
    )
    parser.add_argument(
        "--home-east-m",
        type=float,
        default=None,
        help=f"Local EN home origin east offset in meters (uses {_DEFAULT_HOME_EAST_M} when --envelope-file omitted)",
    )
    parser.add_argument(
        "--home-north-m",
        type=float,
        default=None,
        help=f"Local EN home origin north offset in meters (uses {_DEFAULT_HOME_NORTH_M} when --envelope-file omitted)",
    )
    parser.add_argument(
        "--lookahead-m",
        type=float,
        default=0.5,
        help="Fallback geofence lookahead distance in meters (> 0)",
    )
    parser.add_argument(
        "--hover-speed-mps",
        type=float,
        default=DEFAULT_HOVER_SPEED_MPS,
        help="Adapter horizontal speed scale in m/s (> 0)",
    )
    parser.add_argument(
        "--climb-speed-mps",
        type=float,
        default=DEFAULT_CLIMB_SPEED_MPS,
        help="Adapter vertical climb speed scale in m/s (> 0)",
    )
    parser.add_argument(
        "--yaw-rate-dps",
        type=float,
        default=DEFAULT_YAW_RATE_DPS,
        help="Adapter yaw rate scale in deg/s (> 0)",
    )
    _add_adapter_args(parser, include_eval_only=True)

    # SafetySupervisor opt-in gates
    parser.add_argument(
        "--suppress-non-guided",
        action="store_true",
        help="Clamp commands to zero when autopilot custom_mode != --guided-custom-mode",
    )
    parser.add_argument(
        "--guided-custom-mode",
        type=int,
        default=None,
        help="Autopilot GUIDED custom_mode integer required by --suppress-non-guided (e.g. 4)",
    )
    parser.add_argument(
        "--require-gps-3d-fix",
        action="store_true",
        help="Fail closed to zero commands when GPS_RAW_INT lacks a fresh 3D fix",
    )
    parser.add_argument(
        "--escalate-on-gps-loss",
        action="store_true",
        help="Latch LAND escalation on GPS 3D-fix loss (requires --require-gps-3d-fix)",
    )
    parser.add_argument(
        "--min-gps-satellites",
        type=int,
        default=None,
        help="Fail closed when visible GPS satellites drop below this threshold (1..254)",
    )
    parser.add_argument(
        "--max-gps-hdop",
        type=float,
        default=None,
        help="Fail closed when GPS horizontal dilution (HDOP) exceeds this value (> 0)",
    )
    parser.add_argument(
        "--max-gps-h-acc-m",
        type=float,
        default=None,
        help="Fail closed when GPS horizontal accuracy estimate exceeds this limit in meters (> 0)",
    )
    parser.add_argument(
        "--min-board-voltage-v",
        type=float,
        default=None,
        help="Fail closed when POWER_STATUS board rail Vcc drops below this voltage in V (> 0)",
    )
    parser.add_argument(
        "--max-servo-saturation-us",
        type=int,
        default=None,
        help="Fail closed when at least --max-saturated-motors motor channels reach this PWM in us (1000..2500)",
    )
    parser.add_argument(
        "--max-saturated-motors",
        type=int,
        default=1,
        help="Number of saturated motor channels required to trip --max-servo-saturation-us (1..16)",
    )
    parser.add_argument(
        "--servo-motor-channels",
        type=int,
        default=4,
        help="Number of leading SERVO_OUTPUT_RAW channels monitored as motors (1..16, >= --max-saturated-motors)",
    )
    parser.add_argument(
        "--require-firmware-capabilities",
        type=int,
        default=None,
        help="Fail closed unless AUTOPILOT_VERSION.capabilities contains all bits in this integer bitmask (>= 1)",
    )
    parser.add_argument(
        "--max-system-time-rollback-ms",
        type=int,
        default=None,
        help="Fail closed when SYSTEM_TIME.time_boot_ms rolls back past this tolerance in ms (>= 0)",
    )
    parser.add_argument(
        "--require-sensor-health-mask",
        type=_parse_int_mask,
        default=None,
        help="Fail closed unless all bits in this SYS_STATUS sensor bitmask (decimal or 0x hex, 1..0xFFFFFFFF) are present, enabled, and healthy",
    )
    parser.add_argument(
        "--pilot-stick-deadband-us",
        type=int,
        default=None,
        help="Clamp to zero with pilot_stick_override when any watched RC channel deviates from trim by more than this deadband in us (>= 0)",
    )
    parser.add_argument(
        "--pilot-stick-channels",
        default=None,
        help="Comma-separated 1-based RC channels watched for pilot stick override (default: 1,2,4; distinct ints in 1..18)",
    )
    parser.add_argument(
        "--pilot-stick-trim-us",
        type=int,
        default=1500,
        help="Center trim PWM in microseconds for pilot stick override deadband (800..2200)",
    )
    parser.add_argument(
        "--max-ahrs-error-rp",
        type=float,
        default=None,
        help="Fail closed when AHRS |error_rp| exceeds this limit (> 0)",
    )
    parser.add_argument(
        "--max-attitude-target-thrust",
        type=float,
        default=None,
        help="Fail closed when ATTITUDE_TARGET.thrust exceeds this normalized limit in (0, 1]",
    )
    parser.add_argument(
        "--max-attitude-tracking-error-deg",
        type=float,
        default=None,
        help="Fail closed when geodesic 3D attitude tracking error exceeds this limit in (0, 180] deg",
    )
    parser.add_argument(
        "--max-imu-accel-g",
        type=float,
        default=None,
        help="Fail closed when SCALED_IMU Euclidean specific-force norm exceeds this limit in g (> 0)",
    )
    parser.add_argument(
        "--max-imu-disagreement-g",
        type=float,
        default=None,
        help="Fail closed when dual-IMU 3D accelerometer disagreement ||a1 - a2||_2 exceeds this limit in g (> 0)",
    )
    parser.add_argument(
        "--max-baro-discrepancy-hpa",
        type=float,
        default=None,
        help="Fail closed when dual-barometer pressure discrepancy |p1 - p2| exceeds this limit in hPa (> 0)",
    )
    parser.add_argument(
        "--max-esc-rpm",
        type=float,
        default=None,
        help="Fail closed when ESC_TELEMETRY_1_TO_4 max motor RPM exceeds this limit (> 0)",
    )
    parser.add_argument(
        "--max-esc-rpm-imbalance-pct",
        type=float,
        default=None,
        help="Fail closed when ESC_TELEMETRY_1_TO_4 active RPM spread exceeds this limit in (0, 100] percent",
    )
    parser.add_argument(
        "--max-esc-temp-c",
        type=float,
        default=None,
        help="Fail closed when ESC_TELEMETRY_1_TO_4 max ESC temperature exceeds this limit in degC (> 0)",
    )
    parser.add_argument(
        "--min-battery-voltage-v",
        type=float,
        default=None,
        help="Fail closed when SYS_STATUS battery voltage drops below this voltage in V (> 0)",
    )
    parser.add_argument(
        "--require-battery-ok",
        action="store_true",
        help="Fail closed when BATTERY_STATUS charge_state is not OK or fault bits are set",
    )
    parser.add_argument(
        "--min-battery-remaining-pct",
        type=int,
        default=None,
        help="Fail closed when BATTERY_STATUS remaining percent drops below threshold (0..100)",
    )
    parser.add_argument(
        "--require-ekf-healthy",
        action="store_true",
        help="Fail closed when EKF_STATUS_REPORT health flags degrade",
    )
    parser.add_argument(
        "--max-ekf-variance",
        type=float,
        default=None,
        help="Fail closed when EKF_STATUS_REPORT max variance exceeds this limit (> 0)",
    )
    parser.add_argument(
        "--escalate-on-ekf-unhealthy",
        action="store_true",
        help="Latch LAND escalation on EKF degradation (requires --require-ekf-healthy or --max-ekf-variance)",
    )
    parser.add_argument(
        "--max-vibration-mps2",
        type=float,
        default=None,
        help="Fail closed when VIBRATION max axis exceeds this limit in m/s^2 (> 0)",
    )
    parser.add_argument(
        "--max-tilt-deg",
        type=float,
        default=None,
        help="Fail closed when ATTITUDE total tilt exceeds this angle in degrees (0..90)",
    )
    parser.add_argument(
        "--min-obstacle-distance-m",
        type=float,
        default=None,
        help="Clamp forward approach when forward rangefinder/obstacle distance is below meters (> 0)",
    )
    parser.add_argument(
        "--min-ground-clearance-m",
        type=float,
        default=None,
        help="Clamp downward descent when downward AGL rangefinder is below meters (> 0)",
    )
    parser.add_argument(
        "--suppress-on-fence-breach",
        action="store_true",
        help="Fail closed to zero commands whenever FENCE_STATUS reports an active breach",
    )
    parser.add_argument(
        "--escalate-return-home",
        action="store_true",
        help="Enable mission return-home escalation on schedule/probe request_return_home=True",
    )
    parser.add_argument(
        "--escalate-action",
        choices=("rtl", "land"),
        default="rtl",
        help="Command issued when --escalate-return-home triggers",
    )
    parser.add_argument(
        "--escalation-retry-interval-s",
        type=float,
        default=None,
        help="Bounded escalation retry interval in seconds (> 0, requires --escalation-max-attempts > 1)",
    )
    parser.add_argument(
        "--escalation-max-attempts",
        type=int,
        default=1,
        help="Maximum bounded escalation transmit attempts (1..20)",
    )
    parser.add_argument(
        "--rtl-custom-mode",
        type=int,
        default=None,
        help="Optional autopilot RTL custom_mode integer for mode-transition confirmation (e.g. 6)",
    )
    parser.add_argument(
        "--land-custom-mode",
        type=int,
        default=None,
        help="Optional autopilot LAND custom_mode integer for mode-transition confirmation (e.g. 9)",
    )
    parser.add_argument(
        "--max-decision-log",
        type=int,
        default=DEFAULT_MAX_DECISION_LOG,
        help="Bounded in-memory decision ring-buffer capacity (1..1000000)",
    )
    _add_signing_args(parser)


def _extract_evaluation_policy_kwargs(ns: argparse.Namespace) -> dict[str, Any]:
    """Extract shared evaluation policy keyword arguments from parsed CLI namespace."""
    stick_channels = (
        (1, 2, 4)
        if ns.pilot_stick_channels is None
        else _parse_pilot_stick_channels_arg(ns.pilot_stick_channels)
    )
    return {
        "sample_hz": ns.sample_hz,
        "probe_yaw": ns.probe_yaw,
        "probe_forward": ns.probe_forward,
        "probe_climb": ns.probe_climb,
        "probe_request_return_home": ns.probe_request_return_home,
        "envelope_file": ns.envelope_file,
        "max_radius_m": _UNSET if ns.max_radius_m is None else ns.max_radius_m,
        "min_altitude_m": _UNSET if ns.min_altitude_m is None else ns.min_altitude_m,
        "max_altitude_m": _UNSET if ns.max_altitude_m is None else ns.max_altitude_m,
        "home_east_m": _UNSET if ns.home_east_m is None else ns.home_east_m,
        "home_north_m": _UNSET if ns.home_north_m is None else ns.home_north_m,
        "lookahead_m": ns.lookahead_m,
        "hover_speed_mps": ns.hover_speed_mps,
        "climb_speed_mps": ns.climb_speed_mps,
        "yaw_rate_dps": ns.yaw_rate_dps,
        "stale_after_s": ns.stale_after_s,
        "system_id": ns.system_id,
        "component_id": ns.component_id,
        "target_system": ns.target_system,
        "target_component": ns.target_component,
        "accept_system_id": ns.accept_system_id,
        "accept_component_id": ns.accept_component_id,
        "kill_channel": ns.kill_channel,
        "kill_threshold_us": ns.kill_threshold_us,
        "suppress_non_guided": ns.suppress_non_guided,
        "guided_custom_mode": ns.guided_custom_mode,
        "require_gps_3d_fix": ns.require_gps_3d_fix,
        "escalate_on_gps_loss": ns.escalate_on_gps_loss,
        "min_gps_satellites": ns.min_gps_satellites,
        "max_gps_hdop": ns.max_gps_hdop,
        "max_gps_h_acc_m": ns.max_gps_h_acc_m,
        "min_board_voltage_v": ns.min_board_voltage_v,
        "max_servo_saturation_us": ns.max_servo_saturation_us,
        "max_saturated_motors": ns.max_saturated_motors,
        "servo_motor_channels": ns.servo_motor_channels,
        "require_firmware_capabilities": ns.require_firmware_capabilities,
        "max_system_time_rollback_ms": ns.max_system_time_rollback_ms,
        "require_sensor_health_mask": ns.require_sensor_health_mask,
        "pilot_stick_deadband_us": ns.pilot_stick_deadband_us,
        "pilot_stick_channels": stick_channels,
        "pilot_stick_trim_us": ns.pilot_stick_trim_us,
        "max_ahrs_error_rp": ns.max_ahrs_error_rp,
        "max_attitude_target_thrust": ns.max_attitude_target_thrust,
        "max_attitude_tracking_error_deg": ns.max_attitude_tracking_error_deg,
        "max_imu_accel_g": ns.max_imu_accel_g,
        "max_imu_disagreement_g": ns.max_imu_disagreement_g,
        "max_baro_discrepancy_hpa": ns.max_baro_discrepancy_hpa,
        "max_esc_rpm": ns.max_esc_rpm,
        "max_esc_rpm_imbalance_pct": ns.max_esc_rpm_imbalance_pct,
        "max_esc_temp_c": ns.max_esc_temp_c,
        "min_battery_voltage_v": ns.min_battery_voltage_v,
        "require_battery_ok": ns.require_battery_ok,
        "min_battery_remaining_pct": ns.min_battery_remaining_pct,
        "require_ekf_healthy": ns.require_ekf_healthy,
        "max_ekf_variance": ns.max_ekf_variance,
        "escalate_on_ekf_unhealthy": ns.escalate_on_ekf_unhealthy,
        "max_vibration_mps2": ns.max_vibration_mps2,
        "max_tilt_deg": ns.max_tilt_deg,
        "min_obstacle_distance_m": ns.min_obstacle_distance_m,
        "min_ground_clearance_m": ns.min_ground_clearance_m,
        "suppress_on_fence_breach": ns.suppress_on_fence_breach,
        "escalate_return_home": ns.escalate_return_home,
        "escalate_action": ns.escalate_action,
        "escalation_retry_interval_s": ns.escalation_retry_interval_s,
        "escalation_max_attempts": ns.escalation_max_attempts,
        "rtl_custom_mode": ns.rtl_custom_mode,
        "land_custom_mode": ns.land_custom_mode,
        "max_decision_log": ns.max_decision_log,
        "signing_key_hex": ns.signing_key_hex,
        "signing_key_file": ns.signing_key_file,
        "signing_accept_unsigned": ns.signing_accept_unsigned,
    }


def build_parser() -> _BlackboxParser:
    fmt = argparse.ArgumentDefaultsHelpFormatter
    parser = _BlackboxParser(
        prog="python3 -m follow_me.blackbox",
        description=(
            "Offline pure-stdlib MAVLink 2 black-box capture inspector, privacy stripper, "
            "counterfactual SafetySupervisor evaluator, safety-audit differ, policy-suite "
            "CI gate runner, and directory-campaign sweep runner (synthetic / pre-flight only; "
            "flight_ready=false; zero lat/lon output). Exit codes: 0 ok, 1 diff mismatch with "
            "--fail-on-diff, gate policy failure, or sweep failure with --fail-on-fail, "
            "2 usage/validation/I/O error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # inspect
    p_inspect = sub.add_parser(
        "inspect",
        help="Inspect a follow-me-mavlink-capture/1 file without emitting lat/lon keys.",
        description=(
            "Inspect a follow-me-mavlink-capture/1 file chronologically through ReplayTransport -> "
            "MavlinkAdapter and emit follow-me-mavlink-inspect/1 (flight_ready=false, zero lat/lon). "
            "Exit codes: 0 ok, 2 usage/validation/I/O error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_inspect.add_argument("capture", help="Path to input follow-me-mavlink-capture/1 JSON file")
    _add_signing_args(p_inspect)
    _add_adapter_args(p_inspect, include_eval_only=False)
    p_inspect.add_argument(
        "--guided-custom-mode",
        type=int,
        default=None,
        help="Optional autopilot custom_mode integer treated as GUIDED for guided_ready (e.g. 4 on ArduCopter)",
    )
    p_inspect.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_CAPTURED_FRAMES,
        help="Maximum frames allowed when loading capture JSON (1..1000000)",
    )
    p_inspect.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-mavlink-inspect/1 JSON on stdout",
    )

    # strip
    p_strip = sub.add_parser(
        "strip",
        help="Fail-closed privacy/secret strip of a capture file written atomically.",
        description=(
            "Strip global-position frames (IDs 24/33/242), plaintext signing secrets (ID 256 "
            "SETUP_SIGNING), privacy-sensitive hardware/wall-clock frames (ID 148 AUTOPILOT_VERSION "
            "and ID 2 SYSTEM_TIME), unknown/dialect frames (e.g. AHRS2 178, SIMSTATE 164, "
            "GPS_GLOBAL_ORIGIN 49), geo-bearing COMMAND_LONG frames, malformed frames, and "
            "forbidden geo and hardware/wall-clock privacy metadata keys (lat/lon/..., "
            "uid/uid2/time_unix_usec) using a fail-closed allowlist, writing atomically "
            "(safe when --output equals input) and emitting follow-me-mavlink-strip/1 "
            "(flight_ready=false). WARNING: stripping ID 24 (GPS_RAW_INT) removes GNSS "
            "fix/satellite/HDOP/h_acc telemetry, and stripping ID 148 (AUTOPILOT_VERSION) and "
            "ID 2 (SYSTEM_TIME) removes telemetry required for --require-firmware-capabilities "
            "and --max-system-time-rollback-ms, so gated `evaluate` parity requires the "
            "unstripped capture. Exit codes: 0 ok, 2 usage/validation/I/O error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_strip.add_argument("capture", help="Path to input follow-me-mavlink-capture/1 JSON file")
    p_strip.add_argument(
        "--output",
        required=True,
        help="Destination path for privacy-stripped capture JSON (non-symlink regular file)",
    )
    p_strip.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_CAPTURED_FRAMES,
        help="Maximum frames allowed when loading capture JSON (1..1000000)",
    )
    p_strip.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-mavlink-strip/1 JSON receipt on stdout",
    )

    # evaluate
    p_eval = sub.add_parser(
        "evaluate",
        help="Replay a capture offline through ReplayTransport -> MavlinkAdapter -> SafetySupervisor.",
        description=(
            "Deterministically replay a capture through ReplayTransport -> MavlinkAdapter -> "
            "SafetySupervisor.step_adapter() and emit follow-me-safety-audit/1 (flight_ready=false, "
            "zero lat/lon). Use either --schedule <file.json> (follow-me-safety-audit/1 with "
            "decisions or explicit 4/5-key step list) OR constant-probe sampling (--sample-hz/"
            "--probe-*); the two modes are mutually exclusive. Required pairings: "
            "--suppress-non-guided needs --guided-custom-mode; --escalate-on-gps-loss needs "
            "--require-gps-3d-fix; --escalate-on-ekf-unhealthy needs --require-ekf-healthy or "
            "--max-ekf-variance; --signing-accept-unsigned needs --signing-key-hex or "
            "--signing-key-file. Use --envelope-file <env.json> (follow-me-safety-envelope/1, "
            "mutually exclusive with --max-radius-m/--min-altitude-m/--max-altitude-m/"
            "--home-east-m/--home-north-m) or Python evaluate_capture(..., envelope=SafetyEnvelope(...)) "
            "for inclusion/exclusion polygon geofences. Exit codes: 0 ok, 2 error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_eval.add_argument("capture", help="Path to input follow-me-mavlink-capture/1 JSON file")
    p_eval.add_argument(
        "--schedule",
        default=None,
        help="Path to follow-me-safety-audit/1 (with decisions) or step-list JSON (mutually exclusive with --sample-hz/--probe-*)",
    )
    _add_evaluation_policy_args(p_eval, has_schedule=True)
    p_eval.add_argument(
        "--include-decisions",
        action="store_true",
        help="Include per-step local-only decisions list in the emitted follow-me-safety-audit/1 JSON",
    )
    p_eval.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_CAPTURED_FRAMES,
        help="Maximum frames allowed when loading capture JSON (1..1000000)",
    )
    p_eval.add_argument(
        "--output",
        default=None,
        help="Optional destination path to atomically write follow-me-safety-audit/1 JSON",
    )
    p_eval.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-safety-audit/1 JSON on stdout",
    )

    # diff
    p_diff = sub.add_parser(
        "diff",
        help="Diff two follow-me-safety-audit/1 JSON files with exact antisymmetry.",
        description=(
            "Strictly validate and compare two follow-me-safety-audit/1 JSON files, emitting "
            "follow-me-safety-audit-diff/1 (flight_ready=false, zero lat/lon) with exact swap "
            "antisymmetry. When both files include decisions, step equality compares 5 outcome "
            "fields (seq, clamped, kill_latched, reasons, safe_command within --float-tol) and "
            "ignores 4 context fields (timestamp_s, pose_en_m, altitude_m, raw_command). "
            "Exit codes: 0 identical or --fail-on-diff omitted, 1 different with --fail-on-diff, "
            "2 usage/validation/I/O error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_diff.add_argument("audit_a", help="Baseline follow-me-safety-audit/1 JSON file")
    p_diff.add_argument("audit_b", help="Comparison follow-me-safety-audit/1 JSON file")
    p_diff.add_argument(
        "--float-tol",
        type=float,
        default=DEFAULT_FLOAT_TOL,
        help="Absolute tolerance for comparing safe_command float axes (>= 0.0)",
    )
    p_diff.add_argument(
        "--max-divergences",
        type=int,
        default=DEFAULT_MAX_DIVERGENCES,
        help=f"Maximum per-step divergence records retained (1..{MAX_DIVERGENCES_CAP})",
    )
    p_diff.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-safety-audit-diff/1 JSON on stdout",
    )
    p_diff.add_argument(
        "--fail-on-diff",
        action="store_true",
        help="Return exit code 1 when identical is false (CI gate mode)",
    )

    # gate
    p_gate = sub.add_parser(
        "gate",
        help="Run a declarative multi-capture CI policy suite and emit follow-me-blackbox-gate/1.",
        description=(
            "Validate and run a declarative follow-me-blackbox-gate-suite/1 JSON bundle (1..32 "
            "cases; all relative paths strictly inside the suite directory, zero symlinks, zero "
            "lat/lon/uid/time_unix_usec), emitting follow-me-blackbox-gate/1 (synthetic=true, "
            "flight_ready=false, zero host paths). Exit codes: 0 all cases passed, 1 policy "
            "assertion failure, 2 usage/schema/I/O error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_gate.add_argument(
        "suite",
        help="Path to follow-me-blackbox-gate-suite/1 JSON file (<= 1 MiB)",
    )
    p_gate.add_argument(
        "--output",
        default=None,
        help="Optional destination path to atomically write follow-me-blackbox-gate/1 JSON",
    )
    p_gate.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-blackbox-gate/1 JSON on stdout",
    )
    p_gate.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_CAPTURED_FRAMES,
        help="Maximum frames allowed per capture JSON (1..1000000)",
    )

    # sweep
    p_sweep = sub.add_parser(
        "sweep",
        help="Evaluate a directory of 1..32 captures under one shared policy, emitting follow-me-blackbox-gate/1.",
        description=(
            "Fail-closed POSIX directory campaign runner scanning 1..32 regular lowercase .json "
            "capture files (zero symlinks, FIFOs, subdirs, or stray files) under one shared "
            "SafetySupervisor policy and campaign expectation set, emitting standard "
            "follow-me-blackbox-gate/1 (synthetic=true, flight_ready=false, zero host paths, "
            "zero lat/lon/uid/time_unix_usec). Exit codes: 0 all cases passed or --fail-on-fail "
            "omitted, 1 policy failure with --fail-on-fail, 2 usage/schema/I/O/symlink/overlap error."
        ),
        formatter_class=fmt,
        allow_abbrev=False,
    )
    p_sweep.add_argument(
        "capture_dir",
        help="Directory containing 1..32 regular lowercase .json follow-me-mavlink-capture/1 files",
    )
    _add_evaluation_policy_args(p_sweep, has_schedule=False)
    p_sweep.add_argument(
        "--max-framing-errors",
        type=int,
        default=0,
        help="Maximum wire framing errors permitted per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--max-signature-errors",
        type=int,
        default=0,
        help="Maximum MAVLink 2 signature errors permitted per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--max-unknown-msgids",
        type=int,
        default=None,
        help="Optional maximum unknown message IDs permitted per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--require-reason",
        action="append",
        default=None,
        help="SafetySupervisor reason code required at least once per capture (repeatable)",
    )
    p_sweep.add_argument(
        "--forbid-reason",
        action="append",
        default=None,
        help="SafetySupervisor reason code forbidden across all captures (repeatable)",
    )
    p_sweep.add_argument(
        "--min-passed-decisions",
        type=int,
        default=None,
        help="Optional minimum passed decisions required per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--max-clamped",
        type=int,
        default=None,
        help="Optional maximum clamped decisions permitted per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--min-clamped",
        type=int,
        default=None,
        help="Optional minimum clamped decisions required per capture (>= 0)",
    )
    p_sweep.add_argument(
        "--max-escalations",
        type=int,
        default=None,
        help="Optional maximum escalated decisions permitted per capture (>= 0; mutually exclusive with --require-no-escalation)",
    )
    p_sweep.add_argument(
        "--require-no-escalation",
        action="store_true",
        help="Require zero escalated decisions per capture (mutually exclusive with --max-escalations)",
    )
    p_sweep.add_argument(
        "--baseline-dir",
        default=None,
        help="Optional directory containing matching <case_id>.json follow-me-safety-audit/1 baseline files",
    )
    p_sweep.add_argument(
        "--float-tol",
        type=float,
        default=DEFAULT_FLOAT_TOL,
        help="Absolute float tolerance when comparing against --baseline-dir audits (>= 0.0)",
    )
    p_sweep.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_CAPTURED_FRAMES,
        help="Maximum frames allowed per capture JSON (1..1000000)",
    )
    p_sweep.add_argument(
        "--output",
        default=None,
        help="Optional destination path to atomically write follow-me-blackbox-gate/1 JSON (must not overlap input dirs/files)",
    )
    p_sweep.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict follow-me-blackbox-gate/1 JSON on stdout",
    )
    p_sweep.add_argument(
        "--fail-on-fail",
        action="store_true",
        help="Return exit code 1 when failed_cases > 0 (CI gate mode)",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    numeric_flags = _collect_numeric_flags(parser)
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        ns = parser.parse_args(
            _bind_numeric_option_values(raw_argv, numeric_flags=numeric_flags)
        )
    except _CliExit as exc:
        return exc.status

    try:
        if ns.subcommand == "inspect":
            report = _blackbox_core.inspect_capture(
                ns.capture,
                signing_key_hex=ns.signing_key_hex,
                signing_key_file=ns.signing_key_file,
                signing_accept_unsigned=ns.signing_accept_unsigned,
                guided_custom_mode=ns.guided_custom_mode,
                target_system=ns.target_system,
                target_component=ns.target_component,
                accept_system_id=ns.accept_system_id,
                accept_component_id=ns.accept_component_id,
                kill_channel=ns.kill_channel,
                kill_threshold_us=ns.kill_threshold_us,
                max_frames=ns.max_frames,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(report)
                if ns.as_json
                else _format_inspect_text(report)
            )
            return 0

        if ns.subcommand == "strip":
            receipt = _blackbox_core.strip_capture(
                ns.capture,
                ns.output,
                max_frames=ns.max_frames,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(receipt)
                if ns.as_json
                else _format_strip_text(receipt)
            )
            return 0

        if ns.subcommand == "evaluate":
            policy_kwargs = _extract_evaluation_policy_kwargs(ns)
            audit = _blackbox_core.evaluate_capture(
                ns.capture,
                schedule_path=ns.schedule,
                include_decisions=ns.include_decisions,
                max_frames=ns.max_frames,
                output_path=ns.output,
                **policy_kwargs,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(audit)
                if ns.as_json
                else _format_evaluate_text(audit)
            )
            return 0

        if ns.subcommand == "diff":
            diff = _blackbox_core.diff_audit_files(
                ns.audit_a,
                ns.audit_b,
                float_tol=ns.float_tol,
                max_divergences=ns.max_divergences,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(diff) if ns.as_json else _format_diff_text(diff)
            )
            if ns.fail_on_diff and not diff["identical"]:
                return 1
            return 0

        if ns.subcommand == "gate":
            report = _blackbox_gate.run_gate_suite(
                ns.suite,
                max_frames=ns.max_frames,
                output_path=ns.output,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(report)
                if ns.as_json
                else _format_gate_text(report)
            )
            return 0 if report["passed"] else 1

        if ns.subcommand == "sweep":
            policy_kwargs = _extract_evaluation_policy_kwargs(ns)
            report = _blackbox_gate.sweep_capture_dir(
                ns.capture_dir,
                max_framing_errors=ns.max_framing_errors,
                max_signature_errors=ns.max_signature_errors,
                max_unknown_msgids=ns.max_unknown_msgids,
                require_reasons=() if ns.require_reason is None else ns.require_reason,
                forbid_reasons=() if ns.forbid_reason is None else ns.forbid_reason,
                min_passed_decisions=ns.min_passed_decisions,
                max_clamped=ns.max_clamped,
                min_clamped=ns.min_clamped,
                max_escalations=ns.max_escalations,
                require_no_escalation=ns.require_no_escalation,
                baseline_dir=ns.baseline_dir,
                float_tol=ns.float_tol,
                max_frames=ns.max_frames,
                output_path=ns.output,
                **policy_kwargs,
            )
            sys.stdout.write(
                _blackbox_io._dumps_strict_json(report)
                if ns.as_json
                else _format_gate_text(report)
            )
            if ns.fail_on_fail and not report["passed"]:
                return 1
            return 0
    except (BlackboxError, MavlinkError, ValueError, OSError, UnicodeError) as exc:
        sys.stderr.write(f"blackbox: error: {exc}\n")
        return 2

    return 2


_facade_module = sys.modules.get(__name__)
if _facade_module is not None:
    _facade_module.__class__ = _BlackboxFacadeModule


if __name__ == "__main__":
    raise SystemExit(main())

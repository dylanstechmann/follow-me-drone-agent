"""Offline MAVLink 2 capture inspection, fail-closed privacy stripping, counterfactual
`SafetySupervisor` evaluation, and antisymmetric safety-audit diffing for `follow_me.blackbox`.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Imports only pure Python stdlib, public contracts from `follow_me.sitl_bridge`,
`follow_me.safety_supervisor`, `follow_me.controller.Command`, and `follow_me.blackbox_io`.
Zero dependency on `blackbox_gate` or `blackbox`.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import follow_me.blackbox_io as blackbox_io
from follow_me.blackbox_io import (
    BlackboxError,
    _UNSET,
    _check_finite_float,
    _check_int,
    _dumps_bounded_json,
    _loads_strict_json,
    _normalize_zero,
    _read_bounded_text,
    _resolve_signing_key_hex,
    _strip_forbidden_geo_keys,
    assert_no_forbidden_geo_keys,
    assert_no_forbidden_privacy_keys,
    check_distinct_output_paths,
    validate_output_destination,
)
from follow_me.controller import Command
from follow_me.safety_supervisor import (
    DEFAULT_MAX_DECISION_LOG,
    SafetyEnvelope,
    SafetySupervisor,
    validate_safety_audit,
)
from follow_me.sitl_bridge import (
    CaptureEnvelope,
    CapturedFrame,
    DEFAULT_CLIMB_SPEED_MPS,
    DEFAULT_HOVER_SPEED_MPS,
    DEFAULT_MAX_CAPTURED_FRAMES,
    DEFAULT_STALE_AFTER_S,
    DEFAULT_YAW_RATE_DPS,
    KILL_THRESHOLD_US,
    MAV_CMD_DO_SET_MODE,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_REQUEST_MESSAGE,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_MODE_FLAG_GUIDED_ENABLED,
    MESSAGE_LENGTHS,
    MESSAGE_NAMES,
    MSG_AHRS,
    MSG_ALTITUDE,
    MSG_ATTITUDE,
    MSG_ATTITUDE_QUATERNION,
    MSG_ATTITUDE_TARGET,
    MSG_BATTERY_STATUS,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_DISTANCE_SENSOR,
    MSG_EKF_STATUS_REPORT,
    MSG_ESC_TELEMETRY_1_TO_4,
    MSG_EXTENDED_SYS_STATE,
    MSG_FENCE_STATUS,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HEARTBEAT,
    MSG_HOME_POSITION,
    MSG_LOCAL_POSITION_NED,
    MSG_MISSION_CURRENT,
    MSG_NAV_CONTROLLER_OUTPUT,
    MSG_OBSTACLE_DISTANCE,
    MSG_PARAM_REQUEST_READ,
    MSG_PARAM_VALUE,
    MSG_POSITION_TARGET_LOCAL_NED,
    MSG_POWER_STATUS,
    MSG_RC_CHANNELS,
    MSG_SCALED_IMU,
    MSG_SCALED_IMU2,
    MSG_SCALED_PRESSURE,
    MSG_SCALED_PRESSURE2,
    MSG_SERVO_OUTPUT_RAW,
    MSG_SETUP_SIGNING,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MSG_STATUSTEXT,
    MSG_SYSTEM_TIME,
    MSG_SYS_STATUS,
    MSG_VFR_HUD,
    MSG_VIBRATION,
    MavlinkAdapter,
    MavlinkError,
    MavlinkSigning,
    ReplayTransport,
    SIGNATURE_SECRET_KEY_LEN,
    export_capture_dict,
    iter_wire_packets,
    loads_capture_envelope,
)

__all__ = (
    "AUDIT_DIFF_SCHEMA",
    "DEFAULT_FLOAT_TOL",
    "DEFAULT_MAX_DIVERGENCES",
    "DEFAULT_SAMPLE_HZ",
    "ENVELOPE_SCHEMA",
    "INSPECT_SCHEMA",
    "MAX_DIVERGENCES_CAP",
    "MAX_EXCLUSION_POLYGONS",
    "MAX_POLYGON_VERTICES",
    "MAX_SAMPLE_HZ",
    "MAX_SCHEDULE_STEPS",
    "MAX_STATUSTEXTS",
    "MIN_SAMPLE_HZ",
    "STRIP_SCHEMA",
    "StripFilterResult",
    "diff_audit_files",
    "diff_audits",
    "evaluate_capture",
    "filter_capture_frames_for_strip",
    "inspect_capture",
    "load_envelope_file",
    "strip_capture",
)

INSPECT_SCHEMA: Final[str] = "follow-me-mavlink-inspect/1"
STRIP_SCHEMA: Final[str] = "follow-me-mavlink-strip/1"
AUDIT_DIFF_SCHEMA: Final[str] = "follow-me-safety-audit-diff/1"
ENVELOPE_SCHEMA: Final[str] = "follow-me-safety-envelope/1"

MAX_POLYGON_VERTICES: Final[int] = 256
MAX_EXCLUSION_POLYGONS: Final[int] = 32
MAX_STATUSTEXTS: Final[int] = 200
MAX_SCHEDULE_STEPS: Final[int] = 100_000
MIN_SAMPLE_HZ: Final[float] = 0.1
MAX_SAMPLE_HZ: Final[float] = 50.0
DEFAULT_SAMPLE_HZ: Final[float] = 2.0
DEFAULT_FLOAT_TOL: Final[float] = 1e-6
DEFAULT_MAX_DIVERGENCES: Final[int] = 25
MAX_DIVERGENCES_CAP: Final[int] = 10_000

_DEFAULT_MAX_RADIUS_M: Final[float] = 100.0
_DEFAULT_MIN_ALTITUDE_M: Final[float] = 1.5
_DEFAULT_MAX_ALTITUDE_M: Final[float] = 30.0
_DEFAULT_HOME_EAST_M: Final[float] = 0.0
_DEFAULT_HOME_NORTH_M: Final[float] = 0.0
_HEX_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

# Fail-closed privacy & secret stripping sets:
# - Known global-position frames (IDs 24, 33, 242) are counted as global-position strips.
# - SETUP_SIGNING (ID 256) carries a plaintext 32-byte signing secret and is always dropped.
# - AUTOPILOT_VERSION (ID 148, board hardware uid/uid2) and SYSTEM_TIME (ID 2, wall-clock
#   Unix epoch time_unix_usec) stay excluded from `_STRIP_SAFE_MSGIDS` (fail-closed stripped).
# - Only explicitly audited non-geo, non-secret known messages (including SERVO_OUTPUT_RAW 36
#   and NAV_CONTROLLER_OUTPUT 62, plus non-geo COMMAND_LONG commands with zeroed param5/param6)
#   survive stripping; all unknown/dialect messages (e.g. AHRS2 178, SIMSTATE 164,
#   GPS_GLOBAL_ORIGIN 49) and malformed/garbage frames drop.
_STRIP_GLOBAL_POSITION_MSGIDS: Final[frozenset[int]] = frozenset(
    {MSG_GPS_RAW_INT, MSG_GLOBAL_POSITION_INT, MSG_HOME_POSITION}
)
_STRIP_SAFE_MSGIDS: Final[frozenset[int]] = frozenset(
    {
        MSG_HEARTBEAT,
        MSG_SYS_STATUS,
        MSG_PARAM_REQUEST_READ,
        MSG_PARAM_VALUE,
        MSG_SCALED_IMU,
        MSG_SCALED_IMU2,
        MSG_SCALED_PRESSURE,
        MSG_SCALED_PRESSURE2,
        MSG_ATTITUDE,
        MSG_ATTITUDE_QUATERNION,
        MSG_LOCAL_POSITION_NED,
        MSG_SERVO_OUTPUT_RAW,
        MSG_MISSION_CURRENT,
        MSG_NAV_CONTROLLER_OUTPUT,
        MSG_RC_CHANNELS,
        MSG_VFR_HUD,
        MSG_COMMAND_ACK,
        MSG_ATTITUDE_TARGET,
        MSG_SET_POSITION_TARGET_LOCAL_NED,
        MSG_POSITION_TARGET_LOCAL_NED,
        MSG_POWER_STATUS,
        MSG_DISTANCE_SENSOR,
        MSG_ALTITUDE,
        MSG_BATTERY_STATUS,
        MSG_FENCE_STATUS,
        MSG_AHRS,
        MSG_EKF_STATUS_REPORT,
        MSG_VIBRATION,
        MSG_EXTENDED_SYS_STATE,
        MSG_STATUSTEXT,
        MSG_OBSTACLE_DISTANCE,
        MSG_ESC_TELEMETRY_1_TO_4,
    }
)
_SAFE_COMMAND_LONG_IDS: Final[frozenset[int]] = frozenset(
    {
        MAV_CMD_NAV_RETURN_TO_LAUNCH,
        MAV_CMD_NAV_LAND,
        MAV_CMD_DO_SET_MODE,
        MAV_CMD_SET_MESSAGE_INTERVAL,
        MAV_CMD_REQUEST_MESSAGE,
    }
)

_AUDIT_TOTAL_KEYS: Final[tuple[str, ...]] = (
    "total_decisions",
    "retained_decisions",
    "dropped_decisions",
    "clamped_decisions",
    "passed_decisions",
    "kill_latched_decisions",
)
_AUDIT_ESCALATION_KEYS: Final[frozenset[str]] = frozenset(
    {
        "kill_latched",
        "kill_cause",
        "rtl_requested",
        "land_requested",
        "escalation_attempts",
        "escalation_confirmed",
        "escalation_exhausted",
        "escalation_last_ack_result",
    }
)
_STEP_SCHEDULE_REQUIRED_KEYS: Final[frozenset[str]] = frozenset({"t_s", "yaw", "forward", "climb"})
_STEP_SCHEDULE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"t_s", "yaw", "forward", "climb", "request_return_home"}
)
_ENVELOPE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema",
        "max_radius_m",
        "min_altitude_m",
        "max_altitude_m",
        "home_east_m",
        "home_north_m",
        "polygon_en",
        "exclusion_polygons_en",
    }
)
_ESCALATION_REASONS: Final[frozenset[str]] = frozenset(
    {
        "mission_rtl_requested",
        "mission_land_requested",
        "gps_loss_land_requested",
        "ekf_unhealthy_land_requested",
    }
)


@dataclass(frozen=True)
class StripFilterResult:
    """Result of fail-closed privacy/secret allowlist filtering of captured MAVLink frames."""

    kept_frames: tuple[CapturedFrame, ...]
    stripped_global_position_frames: int
    stripped_secret_frames: int
    stripped_unallowlisted_or_malformed_frames: int

    @property
    def total_stripped(self) -> int:
        return (
            self.stripped_global_position_frames
            + self.stripped_secret_frames
            + self.stripped_unallowlisted_or_malformed_frames
        )


def _build_signing(
    signing_key_hex: str | None,
    *,
    signing_key_file: Path | str | None = None,
    signing_accept_unsigned: bool = False,
) -> MavlinkSigning | None:
    if not isinstance(signing_accept_unsigned, bool):
        raise BlackboxError("--signing-accept-unsigned must be a bool")
    resolved_hex = _resolve_signing_key_hex(signing_key_hex, signing_key_file)
    if resolved_hex is None:
        if signing_accept_unsigned:
            raise BlackboxError(
                "--signing-accept-unsigned requires --signing-key-hex or --signing-key-file"
            )
        return None
    if not isinstance(resolved_hex, str):
        raise BlackboxError("--signing-key-hex must be a 64-character hex string")
    expected_len = SIGNATURE_SECRET_KEY_LEN * 2
    if len(resolved_hex) != expected_len or any(ch not in _HEX_CHARS for ch in resolved_hex):
        raise BlackboxError(
            f"signing key must be exactly {expected_len} ASCII hex characters (32 bytes)"
        )
    key_bytes = bytes.fromhex(resolved_hex)
    try:
        # Offline captures may predate current wall clock by more than 60 s;
        # initial_timestamp=0 lets the capture's first valid signed stream establish
        # the signing clock while preserving strict MAC and monotonic replay checks.
        return MavlinkSigning(
            key_bytes,
            link_id=1,
            initial_timestamp=0,
            allow_unsigned=signing_accept_unsigned,
        )
    except ValueError as exc:
        raise BlackboxError(f"invalid signing key: {exc}") from exc


def _load_capture_file(
    path: Path | str,
    *,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
) -> CaptureEnvelope:
    _check_int(max_frames, "--max-frames", minimum=1, maximum=1_000_000)
    text = _read_bounded_text(
        path,
        max_bytes=blackbox_io.MAX_CAPTURE_BYTES,
        label="capture file",
    )
    try:
        return loads_capture_envelope(text, max_frames=max_frames)
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc


def _is_safe_command_long_payload(payload: bytes) -> bool:
    """Return True only for audited non-geo COMMAND_LONG commands with zeroed param5/param6."""
    max_len = MESSAGE_LENGTHS[MSG_COMMAND_LONG]
    if len(payload) > max_len:
        return False
    padded = payload + b"\x00" * (max_len - len(payload))
    _p1, _p2, _p3, _p4, p5, p6, _p7, command = struct.unpack_from("<7fH", padded, 0)
    if command not in _SAFE_COMMAND_LONG_IDS:
        return False
    return math.isfinite(p5) and math.isfinite(p6) and p5 == 0.0 and p6 == 0.0


def filter_capture_frames_for_strip(
    frames: Iterable[CapturedFrame],
) -> StripFilterResult:
    """Fail-closed allowlist filter dropping geo, secret, unknown/dialect, and malformed frames.

    Only cleanly framed MAVLink 1/2 datagrams (zero leading/trailing garbage, bounded payload
    lengths) whose EVERY packet is an explicitly audited non-geo, non-secret message (or an
    audited non-geo `COMMAND_LONG` with zeroed `param5`/`param6`) are retained.
    """
    kept: list[CapturedFrame] = []
    stripped_global = 0
    stripped_secret = 0
    stripped_other = 0

    for idx, frame in enumerate(frames):
        if not isinstance(frame, CapturedFrame):
            raise BlackboxError(f"frames[{idx}] must be a CapturedFrame")
        packets = 0
        saw_global = False
        saw_secret = False
        saw_unallowlisted = False

        for pkt in iter_wire_packets(frame.data):
            if pkt.msgid in _STRIP_GLOBAL_POSITION_MSGIDS:
                saw_global = True
                if pkt.malformed:
                    break
                packets += 1
                continue
            if pkt.msgid == MSG_SETUP_SIGNING:
                saw_secret = True
                if pkt.malformed:
                    break
                packets += 1
                continue
            if pkt.malformed:
                saw_unallowlisted = True
                break
            packets += 1
            if pkt.msgid == MSG_COMMAND_LONG:
                if not _is_safe_command_long_payload(pkt.payload):
                    saw_unallowlisted = True
            elif pkt.msgid in _STRIP_SAFE_MSGIDS:
                assert pkt.msgid is not None
                if pkt.payload_len > MESSAGE_LENGTHS[pkt.msgid]:
                    saw_unallowlisted = True
            else:
                saw_unallowlisted = True

        if saw_global:
            stripped_global += 1
        elif saw_secret:
            stripped_secret += 1
        elif saw_unallowlisted or packets == 0:
            stripped_other += 1
        else:
            kept.append(frame)

    return StripFilterResult(
        kept_frames=tuple(kept),
        stripped_global_position_frames=stripped_global,
        stripped_secret_frames=stripped_secret,
        stripped_unallowlisted_or_malformed_frames=stripped_other,
    )


def _walk_wire_summary(frames: Sequence[CapturedFrame]) -> dict[str, Any]:
    """Walk single & concatenated MAVLink 2 (0xFD) and MAVLink 1 (0xFE) packets safely."""
    inbound_count = 0
    outbound_count = 0
    mavlink_v2_packets = 0
    mavlink_v1_packets = 0
    signed_packets = 0
    unsigned_packets = 0
    malformed_packets = 0
    known_counts: dict[int, int] = {}
    unknown_counts: dict[int, int] = {}

    for frame in frames:
        if frame.direction == "in":
            inbound_count += 1
        else:
            outbound_count += 1
        for pkt in iter_wire_packets(frame.data):
            if pkt.malformed:
                malformed_packets += 1
                break
            if pkt.version == 2:
                mavlink_v2_packets += 1
            elif pkt.version == 1:
                mavlink_v1_packets += 1
            if pkt.signed:
                signed_packets += 1
            else:
                unsigned_packets += 1
            assert pkt.msgid is not None
            if pkt.msgid in MESSAGE_NAMES:
                known_counts[pkt.msgid] = known_counts.get(pkt.msgid, 0) + 1
            else:
                unknown_counts[pkt.msgid] = unknown_counts.get(pkt.msgid, 0) + 1

    first_t_s: float | None = _normalize_zero(frames[0].t_s) if frames else None
    last_t_s: float | None = _normalize_zero(frames[-1].t_s) if frames else None
    duration_s = 0.0 if not frames else _normalize_zero(frames[-1].t_s - frames[0].t_s)

    known_msgids = {
        MESSAGE_NAMES[msgid]: {"msgid": msgid, "count": count}
        for msgid, count in sorted(known_counts.items(), key=lambda kv: MESSAGE_NAMES[kv[0]])
    }
    unknown_msgids = {str(msgid): count for msgid, count in sorted(unknown_counts.items())}

    return {
        "frame_count": len(frames),
        "inbound_count": inbound_count,
        "outbound_count": outbound_count,
        "first_t_s": first_t_s,
        "last_t_s": last_t_s,
        "duration_s": duration_s,
        "mavlink_v2_packets": mavlink_v2_packets,
        "mavlink_v1_packets": mavlink_v1_packets,
        "signed_packets": signed_packets,
        "unsigned_packets": unsigned_packets,
        "malformed_packets": malformed_packets,
        "known_msgids": known_msgids,
        "unknown_msgids": unknown_msgids,
    }


def _update_bounds(
    lo: float | None, hi: float | None, val: float
) -> tuple[float, float]:
    clean = _normalize_zero(float(val))
    return (
        clean if lo is None else min(lo, clean),
        clean if hi is None else max(hi, clean),
    )


def _update_int_bounds(lo: int | None, hi: int | None, val: int) -> tuple[int, int]:
    return (
        val if lo is None else min(lo, val),
        val if hi is None else max(hi, val),
    )


def _update_max(cur: float | None, val: float) -> float:
    clean = _normalize_zero(float(val))
    return clean if cur is None else max(cur, clean)


def _bounds_dict(lo: float | None, hi: float | None) -> dict[str, float] | None:
    if lo is None or hi is None:
        return None
    return {"min": _normalize_zero(lo), "max": _normalize_zero(hi)}


def _int_bounds_dict(lo: int | None, hi: int | None) -> dict[str, int] | None:
    if lo is None or hi is None:
        return None
    return {"min": lo, "max": hi}


def _make_adapter(
    transport: ReplayTransport,
    *,
    system_id: int = 1,
    component_id: int = 1,
    target_system: int = 1,
    target_component: int = 1,
    accept_system_id: int | None = None,
    accept_component_id: int | None = None,
    hover_speed_mps: float = DEFAULT_HOVER_SPEED_MPS,
    climb_speed_mps: float = DEFAULT_CLIMB_SPEED_MPS,
    yaw_rate_dps: float = DEFAULT_YAW_RATE_DPS,
    stale_after_s: float = DEFAULT_STALE_AFTER_S,
    kill_channel: int | None = None,
    kill_threshold_us: int = KILL_THRESHOLD_US,
    signing: MavlinkSigning | None = None,
) -> MavlinkAdapter:
    try:
        return MavlinkAdapter(
            transport,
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
            heartbeat_interval_s=None,
            kill_channel=kill_channel,
            kill_threshold_us=kill_threshold_us,
            clock=transport.now,
            signing=signing,
        )
    except (ValueError, MavlinkError) as exc:
        raise BlackboxError(str(exc)) from exc


def inspect_capture(
    path: Path | str,
    *,
    signing_key_hex: str | None = None,
    signing_key_file: Path | str | None = None,
    signing_accept_unsigned: bool = False,
    guided_custom_mode: int | None = None,
    target_system: int = 1,
    target_component: int = 1,
    accept_system_id: int | None = None,
    accept_component_id: int | None = None,
    kill_channel: int | None = None,
    kill_threshold_us: int = KILL_THRESHOLD_US,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
) -> dict[str, Any]:
    """Inspect a `follow-me-mavlink-capture/1` file and emit `follow-me-mavlink-inspect/1`.

    Cross-sensor pair metrics (`max_imu_disagreement_g`, `max_baro_discrepancy_hpa`,
    `max_attitude_tracking_error_deg`) flush immediately whenever both sides of a pair
    decode fresh snapshots within the current `batch_t_s` (preserving multi-epoch bursts at
    identical `t_s` before a later epoch overwrites them) and at timestamp boundaries /
    end-of-stream for unpaired single-sided updates, so co-timestamped pairs
    (`SCALED_IMU`/`SCALED_IMU2`, `SCALED_PRESSURE`/`SCALED_PRESSURE2`,
    `ATTITUDE`/`ATTITUDE_TARGET`) compare completed co-timestamped state rather than
    mid-timestamp ordering transitions, matching `evaluate_capture()`'s co-timestamped semantics.
    """
    if guided_custom_mode is not None:
        _check_int(guided_custom_mode, "--guided-custom-mode", minimum=0)
    signing = _build_signing(
        signing_key_hex,
        signing_key_file=signing_key_file,
        signing_accept_unsigned=signing_accept_unsigned,
    )
    envelope = _load_capture_file(path, max_frames=max_frames)
    frames = envelope.frames
    clean_meta, redacted_meta_geo_keys = _strip_forbidden_geo_keys(envelope.metadata)
    assert isinstance(clean_meta, dict)

    wire_summary = _walk_wire_summary(frames)
    replay_transport = ReplayTransport(frames)
    adapter = _make_adapter(
        replay_transport,
        target_system=target_system,
        target_component=target_component,
        accept_system_id=accept_system_id,
        accept_component_id=accept_component_id,
        kill_channel=kill_channel,
        kill_threshold_us=kill_threshold_us,
        signing=signing,
    )

    inbound_frames = [f for f in frames if f.direction == "in"]
    heartbeat_count = 0
    alt_min: float | None = None
    alt_max: float | None = None
    gs_min: float | None = None
    gs_max: float | None = None
    as_min: float | None = None
    as_max: float | None = None
    batt_v_min: float | None = None
    batt_v_max: float | None = None
    batt_pct_min: int | None = None
    batt_pct_max: int | None = None
    vcc_min: float | None = None
    vcc_max: float | None = None
    max_vib: float | None = None
    max_tilt: float | None = None
    min_sats: int | None = None
    max_hdop: float | None = None
    max_h_acc: float | None = None
    max_ekf_var: float | None = None
    ekf_unhealthy_samples = 0
    fence_breach_samples = 0
    max_servo_raw_us: int | None = None
    nav_max_xtrack_error_m: float | None = None
    system_time_max_rollback_ms: int | None = None
    system_time_rollback_count = 0
    imu_max_accel_g: float | None = None
    baro_min: float | None = None
    baro_max: float | None = None
    ahrs_max_error_rp: float | None = None
    att_target_max_thrust: float | None = None
    max_attitude_tracking_error_deg: float | None = None
    max_imu_disagreement_g: float | None = None
    max_baro_discrepancy_hpa: float | None = None
    max_esc_rpm: int | None = None
    max_esc_rpm_imbalance_pct: float | None = None
    max_esc_temp_c: int | None = None
    rc_max_stick_deflection_us: int | None = None
    sys_status_unhealthy_samples = 0
    max_statustexts = MAX_STATUSTEXTS
    statustexts: list[dict[str, Any]] = []
    statustexts_truncated = False

    batch_t_s: float | None = None
    pending_imu_pair = False
    pending_baro_pair = False
    pending_att_pair = False
    seen_imu1 = False
    seen_imu2 = False
    seen_baro1 = False
    seen_baro2 = False
    seen_att = False
    seen_att_target = False

    def _flush_imu_pair(flush_t_s: float) -> None:
        nonlocal max_imu_disagreement_g, pending_imu_pair, seen_imu1, seen_imu2
        imu_dis = adapter.imu_disagreement_g(now=flush_t_s)
        if imu_dis is not None and math.isfinite(imu_dis):
            max_imu_disagreement_g = _update_max(max_imu_disagreement_g, imu_dis)
        pending_imu_pair = False
        seen_imu1 = False
        seen_imu2 = False

    def _flush_baro_pair(flush_t_s: float) -> None:
        nonlocal max_baro_discrepancy_hpa, pending_baro_pair, seen_baro1, seen_baro2
        b_dis = adapter.baro_discrepancy_hpa(now=flush_t_s)
        if b_dis is not None and math.isfinite(b_dis):
            max_baro_discrepancy_hpa = _update_max(max_baro_discrepancy_hpa, b_dis)
        pending_baro_pair = False
        seen_baro1 = False
        seen_baro2 = False

    def _flush_att_pair(flush_t_s: float) -> None:
        nonlocal max_attitude_tracking_error_deg, pending_att_pair, seen_att, seen_att_target
        trk_err = adapter.attitude_tracking_error_deg(now=flush_t_s)
        if trk_err is not None and math.isfinite(trk_err):
            max_attitude_tracking_error_deg = _update_max(
                max_attitude_tracking_error_deg, trk_err
            )
        pending_att_pair = False
        seen_att = False
        seen_att_target = False

    def _flush_pending_pairs(flush_t_s: float) -> None:
        nonlocal seen_imu1, seen_imu2, seen_baro1, seen_baro2, seen_att, seen_att_target
        if pending_imu_pair:
            _flush_imu_pair(flush_t_s)
        else:
            seen_imu1 = False
            seen_imu2 = False
        if pending_baro_pair:
            _flush_baro_pair(flush_t_s)
        else:
            seen_baro1 = False
            seen_baro2 = False
        if pending_att_pair:
            _flush_att_pair(flush_t_s)
        else:
            seen_att = False
            seen_att_target = False

    for frame in inbound_frames:
        if batch_t_s is not None and frame.t_s != batch_t_s:
            _flush_pending_pairs(batch_t_s)
        batch_t_s = frame.t_s
        if frame.t_s > replay_transport.now():
            replay_transport.advance_to(frame.t_s)
        prev_decoded = adapter.frames_decoded
        first_pkt = next(iter_wire_packets(frame.data), None)
        peek_msgid: int | None = (
            first_pkt.msgid
            if first_pkt is not None and first_pkt.version == 2 and not first_pkt.malformed
            else None
        )

        # Snapshot only the single getter relevant to `peek_msgid` to avoid per-frame dict copies.
        prev_snapshot: Any = None
        if peek_msgid in (MSG_LOCAL_POSITION_NED, MSG_ALTITUDE):
            prev_snapshot = adapter.altitude_snapshot()
        elif peek_msgid == MSG_VFR_HUD:
            prev_snapshot = adapter.vfr_hud()
        elif peek_msgid == MSG_SYS_STATUS:
            prev_snapshot = adapter.sys_status()
        elif peek_msgid == MSG_BATTERY_STATUS:
            prev_snapshot = adapter.battery_statuses()
        elif peek_msgid == MSG_POWER_STATUS:
            prev_snapshot = adapter.power_status()
        elif peek_msgid == MSG_VIBRATION:
            prev_snapshot = adapter.vibration()
        elif peek_msgid == MSG_ATTITUDE:
            prev_snapshot = adapter.attitude()
        elif peek_msgid == MSG_GPS_RAW_INT:
            prev_snapshot = adapter.gps_raw()
        elif peek_msgid == MSG_EKF_STATUS_REPORT:
            prev_snapshot = adapter.ekf_status()
        elif peek_msgid == MSG_FENCE_STATUS:
            prev_snapshot = adapter.fence_status()
        elif peek_msgid == MSG_SERVO_OUTPUT_RAW:
            prev_snapshot = adapter.servo_outputs()
        elif peek_msgid == MSG_NAV_CONTROLLER_OUTPUT:
            prev_snapshot = adapter.nav_controller_output()
        elif peek_msgid == MSG_SYSTEM_TIME:
            prev_snapshot = adapter.system_time()
        elif peek_msgid == MSG_SCALED_IMU:
            prev_snapshot = adapter.scaled_imu()
        elif peek_msgid == MSG_SCALED_IMU2:
            prev_snapshot = adapter.scaled_imu2()
        elif peek_msgid == MSG_SCALED_PRESSURE:
            prev_snapshot = adapter.scaled_pressure()
        elif peek_msgid == MSG_SCALED_PRESSURE2:
            prev_snapshot = adapter.scaled_pressure2()
        elif peek_msgid == MSG_ESC_TELEMETRY_1_TO_4:
            prev_snapshot = adapter.esc_telemetry_1_to_4()
        elif peek_msgid == MSG_AHRS:
            prev_snapshot = adapter.ahrs()
        elif peek_msgid == MSG_ATTITUDE_TARGET:
            prev_snapshot = adapter.attitude_target()
        elif peek_msgid == MSG_RC_CHANNELS:
            prev_snapshot = adapter.rc_channels()
        elif peek_msgid == MSG_STATUSTEXT:
            prev_snapshot = adapter.last_reassembled_status_text()

        adapter.poll(max_datagrams=1)

        if adapter.frames_decoded <= prev_decoded or peek_msgid is None:
            continue

        if peek_msgid == MSG_HEARTBEAT:
            heartbeat_count += 1
        elif peek_msgid in (MSG_LOCAL_POSITION_NED, MSG_ALTITUDE):
            alt_snap = adapter.altitude_snapshot()
            if alt_snap is not None and alt_snap is not prev_snapshot and math.isfinite(alt_snap.altitude_m):
                alt_min, alt_max = _update_bounds(alt_min, alt_max, alt_snap.altitude_m)
        elif peek_msgid == MSG_VFR_HUD:
            hud = adapter.vfr_hud()
            if hud is not None and hud is not prev_snapshot:
                if math.isfinite(hud.groundspeed_mps):
                    gs_min, gs_max = _update_bounds(gs_min, gs_max, hud.groundspeed_mps)
                if math.isfinite(hud.airspeed_mps):
                    as_min, as_max = _update_bounds(as_min, as_max, hud.airspeed_mps)
        elif peek_msgid == MSG_SYS_STATUS:
            ss = adapter.sys_status()
            if ss is not None and ss is not prev_snapshot:
                if ss.voltage_battery_v is not None and math.isfinite(ss.voltage_battery_v):
                    batt_v_min, batt_v_max = _update_bounds(
                        batt_v_min, batt_v_max, ss.voltage_battery_v
                    )
                if 0 <= ss.battery_remaining_pct <= 100:
                    batt_pct_min, batt_pct_max = _update_int_bounds(
                        batt_pct_min, batt_pct_max, ss.battery_remaining_pct
                    )
                active_mask = (
                    ss.onboard_control_sensors_present & ss.onboard_control_sensors_enabled
                )
                if (active_mask & ~ss.onboard_control_sensors_health) != 0:
                    sys_status_unhealthy_samples += 1
        elif peek_msgid == MSG_BATTERY_STATUS:
            prev_bs = prev_snapshot
            for bid, bs in adapter.battery_statuses().items():
                if bs is prev_bs.get(bid):
                    continue
                if bs.pack_voltage_v is not None and math.isfinite(bs.pack_voltage_v):
                    batt_v_min, batt_v_max = _update_bounds(
                        batt_v_min, batt_v_max, bs.pack_voltage_v
                    )
                if bs.battery_remaining_pct is not None and 0 <= bs.battery_remaining_pct <= 100:
                    batt_pct_min, batt_pct_max = _update_int_bounds(
                        batt_pct_min, batt_pct_max, bs.battery_remaining_pct
                    )
        elif peek_msgid == MSG_POWER_STATUS:
            ps = adapter.power_status()
            if ps is not None and ps is not prev_snapshot and ps.vcc_v is not None and math.isfinite(ps.vcc_v):
                vcc_min, vcc_max = _update_bounds(vcc_min, vcc_max, ps.vcc_v)
        elif peek_msgid == MSG_VIBRATION:
            vib = adapter.vibration()
            if vib is not None and vib is not prev_snapshot:
                val = vib.max_vibration_mps2
                if math.isfinite(val):
                    max_vib = _update_max(max_vib, val)
        elif peek_msgid == MSG_ATTITUDE:
            att = adapter.attitude()
            if att is not None and att is not prev_snapshot:
                val = att.total_tilt_deg
                if math.isfinite(val):
                    max_tilt = _update_max(max_tilt, val)
                pending_att_pair = True
                seen_att = True
                if seen_att and seen_att_target:
                    _flush_att_pair(batch_t_s)
        elif peek_msgid == MSG_GPS_RAW_INT:
            gps = adapter.gps_raw()
            if gps is not None and gps is not prev_snapshot:
                if 0 <= gps.satellites_visible < 255:
                    min_sats = (
                        gps.satellites_visible
                        if min_sats is None
                        else min(min_sats, gps.satellites_visible)
                    )
                if gps.eph_m is not None and math.isfinite(gps.eph_m) and gps.eph_m > 0.0:
                    max_hdop = _update_max(max_hdop, gps.eph_m)
                if math.isfinite(gps.h_acc_m) and gps.h_acc_m > 0.0:
                    max_h_acc = _update_max(max_h_acc, gps.h_acc_m)
        elif peek_msgid == MSG_EKF_STATUS_REPORT:
            ekf = adapter.ekf_status()
            if ekf is not None and ekf is not prev_snapshot:
                val = ekf.max_variance
                if math.isfinite(val):
                    max_ekf_var = _update_max(max_ekf_var, val)
                if not ekf.is_healthy:
                    ekf_unhealthy_samples += 1
        elif peek_msgid == MSG_FENCE_STATUS:
            fs = adapter.fence_status()
            if fs is not None and fs is not prev_snapshot and fs.breach_status != 0:
                fence_breach_samples += 1
        elif peek_msgid == MSG_SERVO_OUTPUT_RAW:
            prev_so = prev_snapshot
            for port, so in adapter.servo_outputs().items():
                if so is prev_so.get(port):
                    continue
                peak_us = so.max_servo_raw_us
                max_servo_raw_us = (
                    peak_us if max_servo_raw_us is None else max(max_servo_raw_us, peak_us)
                )
        elif peek_msgid == MSG_NAV_CONTROLLER_OUTPUT:
            nav = adapter.nav_controller_output()
            if nav is not None and nav is not prev_snapshot and math.isfinite(nav.xtrack_error_m):
                nav_max_xtrack_error_m = _update_max(
                    nav_max_xtrack_error_m, abs(nav.xtrack_error_m)
                )
        elif peek_msgid == MSG_SYSTEM_TIME:
            st = adapter.system_time()
            if st is not None and st is not prev_snapshot:
                system_time_max_rollback_ms = st.max_rollback_ms
                system_time_rollback_count = st.rollback_count
        elif peek_msgid == MSG_SCALED_IMU:
            imu = adapter.scaled_imu()
            if imu is not None and imu is not prev_snapshot:
                if math.isfinite(imu.accel_norm_g):
                    imu_max_accel_g = _update_max(imu_max_accel_g, imu.accel_norm_g)
                pending_imu_pair = True
                seen_imu1 = True
                if seen_imu1 and seen_imu2:
                    _flush_imu_pair(batch_t_s)
        elif peek_msgid == MSG_SCALED_IMU2:
            imu2 = adapter.scaled_imu2()
            if imu2 is not None and imu2 is not prev_snapshot:
                pending_imu_pair = True
                seen_imu2 = True
                if seen_imu1 and seen_imu2:
                    _flush_imu_pair(batch_t_s)
        elif peek_msgid == MSG_SCALED_PRESSURE:
            sp = adapter.scaled_pressure()
            if sp is not None and sp is not prev_snapshot:
                if math.isfinite(sp.press_abs):
                    baro_min, baro_max = _update_bounds(baro_min, baro_max, sp.press_abs)
                pending_baro_pair = True
                seen_baro1 = True
                if seen_baro1 and seen_baro2:
                    _flush_baro_pair(batch_t_s)
        elif peek_msgid == MSG_SCALED_PRESSURE2:
            sp2 = adapter.scaled_pressure2()
            if sp2 is not None and sp2 is not prev_snapshot:
                pending_baro_pair = True
                seen_baro2 = True
                if seen_baro1 and seen_baro2:
                    _flush_baro_pair(batch_t_s)
        elif peek_msgid == MSG_ESC_TELEMETRY_1_TO_4:
            esc = adapter.esc_telemetry_1_to_4()
            if (
                esc is not None
                and esc is not prev_snapshot
                and adapter.esc_telemetry_1_to_4_fresh(now=replay_transport.now())
            ):
                max_esc_rpm = (
                    esc.max_rpm if max_esc_rpm is None else max(max_esc_rpm, esc.max_rpm)
                )
                imb = esc.rpm_imbalance_pct()
                if imb is not None and math.isfinite(imb):
                    max_esc_rpm_imbalance_pct = _update_max(max_esc_rpm_imbalance_pct, imb)
                max_esc_temp_c = (
                    esc.max_temp_c
                    if max_esc_temp_c is None
                    else max(max_esc_temp_c, esc.max_temp_c)
                )
        elif peek_msgid == MSG_AHRS:
            ahrs = adapter.ahrs()
            if ahrs is not None and ahrs is not prev_snapshot and math.isfinite(ahrs.error_rp):
                ahrs_max_error_rp = _update_max(ahrs_max_error_rp, abs(ahrs.error_rp))
        elif peek_msgid == MSG_ATTITUDE_TARGET:
            att_t = adapter.attitude_target()
            if att_t is not None and att_t is not prev_snapshot:
                if math.isfinite(att_t.thrust):
                    att_target_max_thrust = _update_max(att_target_max_thrust, att_t.thrust)
                pending_att_pair = True
                seen_att_target = True
                if seen_att and seen_att_target:
                    _flush_att_pair(batch_t_s)
        elif peek_msgid == MSG_RC_CHANNELS:
            rc_ch = adapter.rc_channels()
            if rc_ch is not None and rc_ch is not prev_snapshot:
                for ch in (1, 2, 4):
                    pwm = rc_ch.channel_pwm(ch)
                    if pwm is not None:
                        defl = abs(pwm - 1500)
                        rc_max_stick_deflection_us = (
                            defl
                            if rc_max_stick_deflection_us is None
                            else max(rc_max_stick_deflection_us, defl)
                        )
        elif peek_msgid == MSG_STATUSTEXT:
            reass = adapter.last_reassembled_status_text()
            if reass is not None and reass is not prev_snapshot:
                if len(statustexts) < max_statustexts:
                    statustexts.append(
                        {
                            "t_s": _normalize_zero(reass.updated_s),
                            "severity": reass.severity,
                            "text": reass.text,
                            "chunk_count": reass.chunk_count,
                        }
                    )
                else:
                    statustexts_truncated = True

    if batch_t_s is not None:
        _flush_pending_pairs(batch_t_s)

    ap = adapter.autopilot_state()
    if ap is None:
        ap_dict: dict[str, Any] | None = None
    else:
        if guided_custom_mode is not None:
            guided_ready = bool(ap.armed and ap.custom_mode == guided_custom_mode)
        else:
            guided_ready = bool(ap.armed and ((ap.base_mode & MAV_MODE_FLAG_GUIDED_ENABLED) != 0))
        ap_dict = {
            "armed": ap.armed,
            "base_mode": ap.base_mode,
            "custom_mode": ap.custom_mode,
            "guided_ready": guided_ready,
            "system_status": ap.system_status,
        }

    av = adapter.autopilot_version()
    if av is None:
        av_dict: dict[str, Any] | None = None
    else:
        # Privacy: expose only firmware/capability metadata; hardware uid/uid2 never emitted.
        av_dict = {
            "fw_version": av.fw_version_str,
            "fw_type": av.fw_type,
            "flight_custom_version_hex": av.flight_custom_version_hex,
            "capabilities": av.capabilities,
        }

    parameters = {
        name: {
            "value": _normalize_zero(pv.param_value),
            "type": pv.param_type,
            "index": pv.param_index,
            "count": pv.param_count,
        }
        for name, pv in sorted(adapter.param_values().items())
    }

    manual_kill_latched = bool(adapter.manual_kill_latched())
    manual_kill_cause = (
        adapter.kill_reason(now=replay_transport.now()) if manual_kill_latched else None
    )

    report: dict[str, Any] = {
        "schema": INSPECT_SCHEMA,
        "synthetic": bool(envelope.synthetic),
        "flight_ready": False,
        "capture_metadata": clean_meta,
        "wire_summary": wire_summary,
        "adapter_diagnostics": {
            "frames_decoded": adapter.frames_decoded,
            "frames_signed_verified": adapter.frames_signed_verified,
            "frames_filtered": adapter.frames_filtered,
            "frames_dropped_stale": adapter.frames_dropped_stale,
            "frames_duplicate": adapter.frames_duplicate,
            "frames_seq_restarts": adapter.frames_seq_restarts,
            "framing_error_count": adapter.framing_error_count,
            "signature_error_count": adapter.signature_error_count,
            "unknown_msgid_count": adapter.unknown_msgid_count,
            "wire_seq_gap_count": adapter.wire_seq_gap_events,
            "wire_seq_gap_frames": adapter.wire_seq_gap_frames,
            "statustext_incomplete_dropped": adapter.statustext_incomplete_dropped,
            "heartbeat_count": heartbeat_count,
            "manual_kill_latched": manual_kill_latched,
            "manual_kill_cause": manual_kill_cause,
            "autopilot_state": ap_dict,
        },
        "autopilot_version": av_dict,
        "parameters": parameters,
        "statustexts": statustexts,
        "statustexts_truncated": statustexts_truncated,
        "telemetry_bounds": {
            "altitude_m": _bounds_dict(alt_min, alt_max),
            "groundspeed_mps": _bounds_dict(gs_min, gs_max),
            "airspeed_mps": _bounds_dict(as_min, as_max),
            "battery_voltage_v": _bounds_dict(batt_v_min, batt_v_max),
            "battery_remaining_pct": _int_bounds_dict(batt_pct_min, batt_pct_max),
            "board_voltage_v": _bounds_dict(vcc_min, vcc_max),
            "max_vibration_mps2": max_vib,
            "max_tilt_deg": max_tilt,
            "min_gps_satellites": min_sats,
            "max_gps_hdop": max_hdop,
            "max_gps_h_acc_m": max_h_acc,
            "max_ekf_variance": max_ekf_var,
            "ekf_unhealthy_samples": ekf_unhealthy_samples,
            "fence_breach_samples": fence_breach_samples,
            "max_servo_raw_us": max_servo_raw_us,
            "nav_max_xtrack_error_m": nav_max_xtrack_error_m,
            "system_time_max_rollback_ms": system_time_max_rollback_ms,
            "system_time_rollback_count": system_time_rollback_count,
            "imu_max_accel_g": imu_max_accel_g,
            "baro_pressure_hpa": _bounds_dict(baro_min, baro_max),
            "ahrs_max_error_rp": ahrs_max_error_rp,
            "attitude_target_max_thrust": att_target_max_thrust,
            "max_attitude_tracking_error_deg": max_attitude_tracking_error_deg,
            "max_imu_disagreement_g": max_imu_disagreement_g,
            "max_baro_discrepancy_hpa": max_baro_discrepancy_hpa,
            "max_esc_rpm": max_esc_rpm,
            "max_esc_rpm_imbalance_pct": max_esc_rpm_imbalance_pct,
            "max_esc_temp_c": max_esc_temp_c,
            "rc_max_stick_deflection_us": rc_max_stick_deflection_us,
            "sys_status_unhealthy_samples": sys_status_unhealthy_samples,
        },
        "privacy": {
            "contains_global_position_frames": bool(envelope.contains_global_position_frames),
            "stripped_global_position_frames": int(envelope.stripped_global_position_frames),
            "redacted_metadata_geo_keys": redacted_meta_geo_keys,
            "audit_output_geo_free": True,
        },
    }
    assert_no_forbidden_geo_keys(report)
    assert_no_forbidden_privacy_keys(report)
    return report


def strip_capture(
    input_path: Path | str,
    output_path: Path | str,
    *,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
) -> dict[str, Any]:
    """Fail-closed strip of geo frames (24/33/242), signing secrets (256), privacy-sensitive
    hardware/wall-clock frames (148 AUTOPILOT_VERSION, 2 SYSTEM_TIME), unknown/malformed frames,
    geo-bearing COMMAND_LONG frames, and forbidden geo (`lat`/`lon`/...) and hardware/wall-clock
    privacy (`uid`/`uid2`/`time_unix_usec`) metadata keys.

    Warning: stripping `GPS_RAW_INT` (ID 24) removes GNSS fix/satellite/HDOP/`h_acc` telemetry,
    and stripping `AUTOPILOT_VERSION` (ID 148) and `SYSTEM_TIME` (ID 2) removes telemetry
    required for `--require-firmware-capabilities` and `--max-system-time-rollback-ms`, so
    gated `evaluate` parity requires the unstripped capture.
    """
    validate_output_destination(output_path, label="stripped capture")
    envelope = _load_capture_file(input_path, max_frames=max_frames)
    frames = envelope.frames
    prior_stripped = int(envelope.stripped_global_position_frames)
    synthetic_flag = bool(envelope.synthetic)
    clean_meta, redacted_meta_geo_keys = _strip_forbidden_geo_keys(envelope.metadata)
    assert isinstance(clean_meta, dict)

    filtered = filter_capture_frames_for_strip(frames)
    exported = export_capture_dict(
        filtered.kept_frames,
        synthetic=synthetic_flag,
        strip_global_position_frames=True,
        metadata=clean_meta,
    )
    if exported["contains_global_position_frames"] is not False:
        raise BlackboxError("stripped capture unexpectedly reports global position frames")
    total_global_stripped = prior_stripped + filtered.stripped_global_position_frames
    exported["stripped_global_position_frames"] = total_global_stripped
    assert_no_forbidden_geo_keys(exported)
    assert_no_forbidden_privacy_keys(exported)

    stripped_json = _dumps_bounded_json(
        exported,
        max_bytes=blackbox_io.MAX_CAPTURE_BYTES,
        label="stripped capture",
    )
    # Round-trip validate via strict parser before touching destination.
    try:
        reloaded = loads_capture_envelope(stripped_json, max_frames=max_frames).frames
    except ValueError as exc:
        raise BlackboxError(f"stripped capture failed round-trip validation: {exc}") from exc
    if len(reloaded) != exported["frame_count"]:
        raise BlackboxError("stripped capture round-trip frame count mismatch")

    blackbox_io.atomic_write_text(output_path, stripped_json, label="stripped capture")

    receipt: dict[str, Any] = {
        "schema": STRIP_SCHEMA,
        "synthetic": synthetic_flag,
        "flight_ready": False,
        "input_frames": len(frames),
        "output_frames": int(exported["frame_count"]),
        "stripped_frames": filtered.total_stripped,
        "stripped_global_position_frames": filtered.stripped_global_position_frames,
        "stripped_secret_frames": filtered.stripped_secret_frames,
        "stripped_unallowlisted_or_malformed_frames": (
            filtered.stripped_unallowlisted_or_malformed_frames
        ),
        "stripped_total_including_prior": total_global_stripped,
        "redacted_metadata_geo_keys": redacted_meta_geo_keys,
        "contains_global_position_frames": False,
    }
    assert_no_forbidden_geo_keys(receipt)
    assert_no_forbidden_privacy_keys(receipt)
    return receipt


def _validate_audit_dict(
    obj: object,
    *,
    label: str = "audit",
    require_decisions: bool = False,
) -> dict[str, Any]:
    """Delegate `follow-me-safety-audit/1` validation to `safety_supervisor.validate_safety_audit()`."""
    try:
        return validate_safety_audit(obj, label=label, require_decisions=require_decisions)
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc


def _load_schedule_file(path: Path | str) -> list[tuple[float, Command, bool]]:
    """Load and validate a command schedule from either `follow-me-safety-audit/1` or step-list JSON."""
    text = _read_bounded_text(
        path,
        max_bytes=blackbox_io.MAX_SCHEDULE_BYTES,
        label="schedule file",
    )
    obj = _loads_strict_json(text, label="schedule")

    steps: list[tuple[float, Command, bool]] = []
    prev_t: float | None = None

    if isinstance(obj, dict):
        audit = _validate_audit_dict(obj, label="schedule audit", require_decisions=True)
        decs = audit["decisions"]
        if not decs:
            raise BlackboxError("schedule audit 'decisions' must be non-empty")
        if len(decs) > MAX_SCHEDULE_STEPS:
            raise BlackboxError(
                f"schedule step count {len(decs)} exceeds cap {MAX_SCHEDULE_STEPS}"
            )
        for idx, dec in enumerate(decs):
            raw_t = dec["timestamp_s"]
            if raw_t is None:
                raise BlackboxError(
                    f"schedule audit decisions[{idx}].timestamp_s must not be null"
                )
            t_s = _check_finite_float(
                raw_t, f"schedule.decisions[{idx}].timestamp_s", minimum=0.0
            )
            if prev_t is not None and t_s < prev_t:
                raise BlackboxError(
                    f"schedule.decisions[{idx}].timestamp_s ({t_s}) < previous ({prev_t})"
                )
            prev_t = t_s
            rcmd = dec["raw_command"]
            vals: dict[str, float] = {}
            for axis in ("yaw", "forward", "climb"):
                v = rcmd[axis]
                if v is None:
                    raise BlackboxError(
                        f"schedule audit decisions[{idx}].raw_command.{axis} must not be null"
                    )
                vals[axis] = _check_finite_float(
                    v, f"schedule.decisions[{idx}].raw_command.{axis}"
                )
            steps.append(
                (t_s, Command(yaw=vals["yaw"], forward=vals["forward"], climb=vals["climb"]), False)
            )
        return steps

    if isinstance(obj, list):
        if not obj:
            raise BlackboxError("schedule list must be non-empty")
        if len(obj) > MAX_SCHEDULE_STEPS:
            raise BlackboxError(
                f"schedule step count {len(obj)} exceeds cap {MAX_SCHEDULE_STEPS}"
            )
        for idx, item in enumerate(obj):
            if not isinstance(item, dict):
                raise BlackboxError(
                    f"schedule[{idx}] must be an object with keys t_s, yaw, forward, climb "
                    "(and optional boolean request_return_home)"
                )
            keys = set(item.keys())
            if not (_STEP_SCHEDULE_REQUIRED_KEYS <= keys <= _STEP_SCHEDULE_ALLOWED_KEYS):
                raise BlackboxError(
                    f"schedule[{idx}] must have keys t_s, yaw, forward, climb "
                    "(and optional boolean request_return_home)"
                )
            t_s = _check_finite_float(item["t_s"], f"schedule[{idx}].t_s", minimum=0.0)
            if prev_t is not None and t_s < prev_t:
                raise BlackboxError(
                    f"schedule[{idx}].t_s ({t_s}) < previous ({prev_t})"
                )
            prev_t = t_s
            yaw = _check_finite_float(
                item["yaw"], f"schedule[{idx}].yaw", minimum=-1.0, maximum=1.0
            )
            forward = _check_finite_float(
                item["forward"], f"schedule[{idx}].forward", minimum=-1.0, maximum=1.0
            )
            climb = _check_finite_float(
                item["climb"], f"schedule[{idx}].climb", minimum=-1.0, maximum=1.0
            )
            req_rtl = item.get("request_return_home", False)
            if not isinstance(req_rtl, bool):
                raise BlackboxError(f"schedule[{idx}].request_return_home must be a bool")
            steps.append((t_s, Command(yaw=yaw, forward=forward, climb=climb), req_rtl))
        return steps

    raise BlackboxError(
        "schedule JSON must be a follow-me-safety-audit/1 object or a list of step objects"
    )


def _build_probe_schedule(
    frames: Sequence[CapturedFrame],
    *,
    sample_hz: float,
    probe_yaw: float,
    probe_forward: float,
    probe_climb: float,
    probe_request_return_home: bool = False,
) -> list[tuple[float, Command, bool]]:
    hz = _check_finite_float(
        sample_hz, "--sample-hz", minimum=MIN_SAMPLE_HZ, maximum=MAX_SAMPLE_HZ
    )
    yaw = _check_finite_float(probe_yaw, "--probe-yaw", minimum=-1.0, maximum=1.0)
    forward = _check_finite_float(probe_forward, "--probe-forward", minimum=-1.0, maximum=1.0)
    climb = _check_finite_float(probe_climb, "--probe-climb", minimum=-1.0, maximum=1.0)
    if not isinstance(probe_request_return_home, bool):
        raise BlackboxError("--probe-request-return-home must be a bool")
    cmd = Command(yaw=yaw, forward=forward, climb=climb)

    inbound = [f for f in frames if f.direction == "in"]
    if inbound:
        start_t = inbound[0].t_s
        end_t = inbound[-1].t_s
    elif frames:
        start_t = frames[0].t_s
        end_t = frames[-1].t_s
    else:
        return [(0.0, cmd, probe_request_return_home)]

    span = end_t - start_t
    if not math.isfinite(span) or span < 0.0:
        raise BlackboxError("capture duration span must be finite and non-negative")
    scaled = span * hz
    if not math.isfinite(scaled) or scaled > MAX_SCHEDULE_STEPS:
        raise BlackboxError(f"sample grid exceeds cap {MAX_SCHEDULE_STEPS}")
    step_count = int(math.floor(scaled + 1e-9)) + 1
    if step_count > MAX_SCHEDULE_STEPS:
        raise BlackboxError(
            f"sample grid produces {step_count} steps, exceeding cap {MAX_SCHEDULE_STEPS}"
        )
    dt = 1.0 / hz
    out: list[tuple[float, Command, bool]] = []
    prev_t = start_t
    for k in range(step_count):
        t_s = start_t + k * dt
        if t_s > end_t:
            t_s = end_t
        if t_s < prev_t:
            t_s = prev_t
        prev_t = t_s
        out.append((_normalize_zero(t_s), cmd, probe_request_return_home))
    return out


def _parse_polygon_en(raw: object, name: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(raw, list):
        raise BlackboxError(f"{name} must be a list of [east_m, north_m] pairs")
    if len(raw) < 3 or len(raw) > MAX_POLYGON_VERTICES:
        raise BlackboxError(f"{name} must have between 3 and {MAX_POLYGON_VERTICES} vertices")
    verts: list[tuple[float, float]] = []
    for idx, pair in enumerate(raw):
        if not isinstance(pair, list) or len(pair) != 2:
            raise BlackboxError(f"{name}[{idx}] must be a 2-element [east_m, north_m] list")
        east = _check_finite_float(pair[0], f"{name}[{idx}][0]")
        north = _check_finite_float(pair[1], f"{name}[{idx}][1]")
        verts.append((east, north))
    return tuple(verts)


def load_envelope_file(path: Path | str) -> SafetyEnvelope:
    """Load and strictly validate a local-only `follow-me-safety-envelope/1` JSON file."""
    text = _read_bounded_text(
        path,
        max_bytes=blackbox_io.MAX_ENVELOPE_BYTES,
        label="envelope file",
    )
    obj = _loads_strict_json(text, label="envelope")
    if not isinstance(obj, dict):
        raise BlackboxError("envelope root must be a JSON object")
    assert_no_forbidden_geo_keys(obj, _path="envelope")
    assert_no_forbidden_privacy_keys(obj, _path="envelope")

    extra = sorted(set(obj.keys()) - _ENVELOPE_ALLOWED_KEYS)
    if extra:
        raise BlackboxError(f"envelope has unexpected keys: {extra}")
    if "schema" in obj:
        if obj["schema"] != ENVELOPE_SCHEMA:
            raise BlackboxError(f"unsupported envelope schema: {obj['schema']!r}")

    max_radius_m = (
        _check_finite_float(obj["max_radius_m"], "envelope.max_radius_m")
        if "max_radius_m" in obj
        else _DEFAULT_MAX_RADIUS_M
    )
    min_altitude_m = (
        _check_finite_float(obj["min_altitude_m"], "envelope.min_altitude_m")
        if "min_altitude_m" in obj
        else _DEFAULT_MIN_ALTITUDE_M
    )
    max_altitude_m = (
        _check_finite_float(obj["max_altitude_m"], "envelope.max_altitude_m")
        if "max_altitude_m" in obj
        else _DEFAULT_MAX_ALTITUDE_M
    )
    home_east_m = (
        _check_finite_float(obj["home_east_m"], "envelope.home_east_m")
        if "home_east_m" in obj
        else _DEFAULT_HOME_EAST_M
    )
    home_north_m = (
        _check_finite_float(obj["home_north_m"], "envelope.home_north_m")
        if "home_north_m" in obj
        else _DEFAULT_HOME_NORTH_M
    )

    polygon_en: tuple[tuple[float, float], ...] | None = None
    if "polygon_en" in obj and obj["polygon_en"] is not None:
        polygon_en = _parse_polygon_en(obj["polygon_en"], "envelope.polygon_en")

    exclusion_polygons: list[tuple[tuple[float, float], ...]] = []
    if "exclusion_polygons_en" in obj:
        raw_excls = obj["exclusion_polygons_en"]
        if not isinstance(raw_excls, list):
            raise BlackboxError("envelope.exclusion_polygons_en must be a list of polygons")
        if len(raw_excls) > MAX_EXCLUSION_POLYGONS:
            raise BlackboxError(
                f"envelope.exclusion_polygons_en exceeds cap {MAX_EXCLUSION_POLYGONS}"
            )
        for idx, raw_poly in enumerate(raw_excls):
            exclusion_polygons.append(
                _parse_polygon_en(raw_poly, f"envelope.exclusion_polygons_en[{idx}]")
            )

    try:
        return SafetyEnvelope(
            max_radius_m=max_radius_m,
            min_altitude_m=min_altitude_m,
            max_altitude_m=max_altitude_m,
            polygon_en=polygon_en,
            home_en=(home_east_m, home_north_m),
            exclusion_polygons_en=tuple(exclusion_polygons),
        )
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc


def _resolve_safety_envelope(
    *,
    envelope: SafetyEnvelope | None,
    envelope_file: Path | str | None,
    max_radius_m: Any,
    min_altitude_m: Any,
    max_altitude_m: Any,
    home_east_m: Any,
    home_north_m: Any,
) -> SafetyEnvelope:
    flat_envelope_args = (max_radius_m, min_altitude_m, max_altitude_m, home_east_m, home_north_m)
    if envelope is not None and envelope_file is not None:
        raise BlackboxError("envelope and --envelope-file are mutually exclusive")
    if envelope is not None:
        if not isinstance(envelope, SafetyEnvelope):
            raise BlackboxError("envelope must be a SafetyEnvelope")
        if any(val is not _UNSET for val in flat_envelope_args):
            raise BlackboxError(
                "envelope cannot be combined with max_radius_m, min_altitude_m, "
                "max_altitude_m, home_east_m, or home_north_m"
            )
        return envelope
    if envelope_file is not None:
        if any(val is not _UNSET for val in flat_envelope_args):
            raise BlackboxError(
                "--envelope-file cannot be combined with --max-radius-m, --min-altitude-m, "
                "--max-altitude-m, --home-east-m, or --home-north-m"
            )
        return load_envelope_file(envelope_file)
    try:
        return SafetyEnvelope(
            max_radius_m=_DEFAULT_MAX_RADIUS_M if max_radius_m is _UNSET else max_radius_m,
            min_altitude_m=(
                _DEFAULT_MIN_ALTITUDE_M if min_altitude_m is _UNSET else min_altitude_m
            ),
            max_altitude_m=(
                _DEFAULT_MAX_ALTITUDE_M if max_altitude_m is _UNSET else max_altitude_m
            ),
            home_en=(
                _DEFAULT_HOME_EAST_M if home_east_m is _UNSET else home_east_m,
                _DEFAULT_HOME_NORTH_M if home_north_m is _UNSET else home_north_m,
            ),
        )
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc


def _evaluate_capture_core(
    path: Path | str | None,
    *,
    schedule_path: Path | str | None = None,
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
    include_decisions: bool = False,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    output_path: Path | str | None = None,
    drain_remaining_wire: bool = False,
    _preloaded_frames: Sequence[CapturedFrame] | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    if not isinstance(include_decisions, bool):
        raise BlackboxError("--include-decisions must be a bool")
    if not isinstance(probe_request_return_home, bool):
        raise BlackboxError("--probe-request-return-home must be a bool")
    if output_path is not None:
        validate_output_destination(output_path, label="safety audit")
        if path is not None:
            check_distinct_output_paths(
                output_path, path, label_a="safety audit", label_b="capture file"
            )
        if schedule_path is not None:
            check_distinct_output_paths(
                output_path, schedule_path, label_a="safety audit", label_b="schedule file"
            )
        if envelope_file is not None:
            check_distinct_output_paths(
                output_path, envelope_file, label_a="safety audit", label_b="envelope file"
            )
        if signing_key_file is not None:
            check_distinct_output_paths(
                output_path, signing_key_file, label_a="safety audit", label_b="signing key file"
            )
    if schedule_path is not None and (
        probe_request_return_home
        or any(val is not None for val in (sample_hz, probe_yaw, probe_forward, probe_climb))
    ):
        raise BlackboxError("--schedule cannot be combined with --sample-hz or --probe-*")

    resolved_envelope = _resolve_safety_envelope(
        envelope=envelope,
        envelope_file=envelope_file,
        max_radius_m=max_radius_m,
        min_altitude_m=min_altitude_m,
        max_altitude_m=max_altitude_m,
        home_east_m=home_east_m,
        home_north_m=home_north_m,
    )

    signing = _build_signing(
        signing_key_hex,
        signing_key_file=signing_key_file,
        signing_accept_unsigned=signing_accept_unsigned,
    )

    try:
        supervisor = SafetySupervisor(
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

    if _preloaded_frames is not None:
        frames: Sequence[CapturedFrame] = _preloaded_frames
    else:
        if path is None:
            raise BlackboxError("capture file path is required")
        frames = _load_capture_file(path, max_frames=max_frames).frames
    if schedule_path is not None:
        schedule = _load_schedule_file(schedule_path)
    else:
        schedule = _build_probe_schedule(
            frames,
            sample_hz=DEFAULT_SAMPLE_HZ if sample_hz is None else sample_hz,
            probe_yaw=0.0 if probe_yaw is None else probe_yaw,
            probe_forward=0.5 if probe_forward is None else probe_forward,
            probe_climb=0.0 if probe_climb is None else probe_climb,
            probe_request_return_home=probe_request_return_home,
        )

    replay_transport = ReplayTransport(frames)
    replay_adapter = _make_adapter(
        replay_transport,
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
        signing=signing,
    )

    escalated_decisions = 0
    for step_t, cmd, req_rtl in schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        safe = supervisor.step_adapter(
            replay_adapter,
            cmd,
            now=replay_transport.now(),
            request_return_home=req_rtl,
        )
        if safe.kill_latched or any(r in _ESCALATION_REASONS for r in safe.reasons):
            escalated_decisions += 1

    audit = supervisor.audit_summary(include_decisions=include_decisions)
    if drain_remaining_wire:
        remaining_guard = len(frames) + 1
        while replay_transport.next_inbound_t_s is not None and remaining_guard > 0:
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            remaining_guard -= 1

    if output_path is not None:
        audit_text = _dumps_bounded_json(
            audit,
            max_bytes=blackbox_io.MAX_AUDIT_BYTES,
            label="safety audit",
        )
        blackbox_io.atomic_write_text(output_path, audit_text, label="safety audit")
    else:
        assert_no_forbidden_geo_keys(audit)
        assert_no_forbidden_privacy_keys(audit)

    wire_diag = {
        "framing_errors": int(replay_adapter.framing_error_count),
        "signature_errors": int(replay_adapter.signature_error_count),
        "unknown_msgid_count": int(replay_adapter.unknown_msgid_count),
        "escalated_decisions": escalated_decisions,
    }
    return audit, wire_diag


def evaluate_capture(
    path: Path | str,
    *,
    schedule_path: Path | str | None = None,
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
    include_decisions: bool = False,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Deterministically replay a capture through `ReplayTransport -> MavlinkAdapter -> SafetySupervisor`.

    Pass `envelope=SafetyEnvelope(...)` or `envelope_file=<path>` for inclusion/exclusion polygon
    geofences (mutually exclusive with each other and with flat
    `max_radius_m`/`min_altitude_m`/`max_altitude_m`/`home_*` kwargs).
    """
    audit, _diag = _evaluate_capture_core(
        path,
        schedule_path=schedule_path,
        sample_hz=sample_hz,
        probe_yaw=probe_yaw,
        probe_forward=probe_forward,
        probe_climb=probe_climb,
        probe_request_return_home=probe_request_return_home,
        envelope=envelope,
        envelope_file=envelope_file,
        max_radius_m=max_radius_m,
        min_altitude_m=min_altitude_m,
        max_altitude_m=max_altitude_m,
        home_east_m=home_east_m,
        home_north_m=home_north_m,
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
        signing_key_hex=signing_key_hex,
        signing_key_file=signing_key_file,
        signing_accept_unsigned=signing_accept_unsigned,
        include_decisions=include_decisions,
        max_frames=max_frames,
        output_path=output_path,
        drain_remaining_wire=False,
    )
    return audit


def _decision_snapshot(dec: Mapping[str, Any]) -> dict[str, Any]:
    raw_t = dec.get("timestamp_s")
    norm_t = None if raw_t is None else _normalize_zero(float(raw_t))
    return {
        "seq": dec["seq"],
        "timestamp_s": norm_t,
        "clamped": dec["clamped"],
        "kill_latched": dec["kill_latched"],
        "reasons": list(dec["reasons"]),
        "safe_command": {
            axis: (
                None
                if dec["safe_command"][axis] is None
                else _normalize_zero(float(dec["safe_command"][axis]))
            )
            for axis in ("yaw", "forward", "climb")
        },
    }


def _commands_close(
    cmd_a: Mapping[str, Any], cmd_b: Mapping[str, Any], float_tol: float
) -> bool:
    for axis in ("yaw", "forward", "climb"):
        va = cmd_a[axis]
        vb = cmd_b[axis]
        if va is None and vb is None:
            continue
        if va is None or vb is None:
            return False
        if abs(float(va) - float(vb)) > float_tol:
            return False
    return True


def diff_audits(
    audit_a: Mapping[str, object],
    audit_b: Mapping[str, object],
    *,
    float_tol: float = DEFAULT_FLOAT_TOL,
    max_divergences: int = DEFAULT_MAX_DIVERGENCES,
) -> dict[str, Any]:
    """Compare two validated `follow-me-safety-audit/1` objects with exact antisymmetry.

    When both audits include `"decisions"`, step-by-step equality compares the 5 safety-outcome
    fields (`seq`, `clamped`, `kill_latched`, `reasons`, and `safe_command` within `float_tol`)
    and intentionally ignores the 4 context/input fields (`timestamp_s`, `pose_en_m`,
    `altitude_m`, and `raw_command`) so live vs offline replay audits with differing wall clocks
    compare cleanly (`timestamp_s` is still included in divergence snapshots for diagnosis).
    """
    tol = _check_finite_float(float_tol, "--float-tol", minimum=0.0)
    max_div = _check_int(
        max_divergences, "--max-divergences", minimum=1, maximum=MAX_DIVERGENCES_CAP
    )
    if not isinstance(audit_a, Mapping):
        raise BlackboxError("audit_a root must be a JSON object")
    if not isinstance(audit_b, Mapping):
        raise BlackboxError("audit_b root must be a JSON object")
    a = _validate_audit_dict(dict(audit_a), label="audit_a")
    b = _validate_audit_dict(dict(audit_b), label="audit_b")

    record_decisions_change: dict[str, bool] | None = (
        None
        if a["record_decisions"] == b["record_decisions"]
        else {"before": bool(a["record_decisions"]), "after": bool(b["record_decisions"])}
    )

    totals_delta: dict[str, dict[str, int]] = {}
    for key in _AUDIT_TOTAL_KEYS:
        va = int(a[key])
        vb = int(b[key])
        totals_delta[key] = {"before": va, "after": vb, "delta": vb - va}

    reasons_a: dict[str, int] = {k: int(v) for k, v in a["reason_counts"].items()}
    reasons_b: dict[str, int] = {k: int(v) for k, v in b["reason_counts"].items()}
    all_reasons = sorted(set(reasons_a.keys()) | set(reasons_b.keys()))
    reason_count_deltas: dict[str, dict[str, int]] = {}
    added_reasons: list[str] = []
    removed_reasons: list[str] = []
    for reason in all_reasons:
        ca = reasons_a.get(reason, 0)
        cb = reasons_b.get(reason, 0)
        reason_count_deltas[reason] = {"before": ca, "after": cb, "delta": cb - ca}
        if ca == 0 and cb > 0:
            added_reasons.append(reason)
        elif ca > 0 and cb == 0:
            removed_reasons.append(reason)

    esc_a = a["escalation"]
    esc_b = b["escalation"]
    escalation_changes: dict[str, dict[str, Any]] = {}
    for ek in sorted(_AUDIT_ESCALATION_KEYS):
        if esc_a[ek] != esc_b[ek]:
            escalation_changes[ek] = {"before": esc_a[ek], "after": esc_b[ek]}

    has_a = "decisions" in a
    has_b = "decisions" in b
    if has_a and has_b:
        decs_a: list[dict[str, Any]] = a["decisions"]
        decs_b: list[dict[str, Any]] = b["decisions"]
        before_count = len(decs_a)
        after_count = len(decs_b)
        compared_steps = min(before_count, after_count)
        matching_steps = 0
        divergent_steps = 0
        divergences: list[dict[str, Any]] = []
        divergences_truncated = False

        for idx in range(compared_steps):
            da = decs_a[idx]
            db = decs_b[idx]
            diff_fields: list[str] = []
            if da["seq"] != db["seq"]:
                diff_fields.append("seq")
            if da["clamped"] != db["clamped"]:
                diff_fields.append("clamped")
            if da["kill_latched"] != db["kill_latched"]:
                diff_fields.append("kill_latched")
            if da["reasons"] != db["reasons"]:
                diff_fields.append("reasons")
            if not _commands_close(da["safe_command"], db["safe_command"], tol):
                diff_fields.append("safe_command")
            if diff_fields:
                divergent_steps += 1
                if len(divergences) < max_div:
                    divergences.append(
                        {
                            "index": idx,
                            "kind": "mismatch",
                            "fields": sorted(diff_fields),
                            "before": _decision_snapshot(da),
                            "after": _decision_snapshot(db),
                        }
                    )
                else:
                    divergences_truncated = True
            else:
                matching_steps += 1

        max_len = max(before_count, after_count)
        for idx in range(compared_steps, max_len):
            divergent_steps += 1
            if len(divergences) < max_div:
                divergences.append(
                    {
                        "index": idx,
                        "kind": "length_mismatch",
                        "fields": ["decision_count"],
                        "before": _decision_snapshot(decs_a[idx]) if idx < before_count else None,
                        "after": _decision_snapshot(decs_b[idx]) if idx < after_count else None,
                    }
                )
            else:
                divergences_truncated = True

        decision_comparison: dict[str, Any] = {
            "status": "both_present",
            "before_count": before_count,
            "after_count": after_count,
            "compared_steps": compared_steps,
            "matching_steps": matching_steps,
            "divergent_steps": divergent_steps,
            "first_divergence": divergences[0] if divergences else None,
            "divergences": divergences,
            "divergences_truncated": divergences_truncated,
        }
    elif not has_a and not has_b:
        decision_comparison = {
            "status": "neither_present",
            "before_count": None,
            "after_count": None,
            "compared_steps": 0,
            "matching_steps": 0,
            "divergent_steps": 0,
            "first_divergence": None,
            "divergences": [],
            "divergences_truncated": False,
        }
    else:
        decision_comparison = {
            "status": "presence_mismatch",
            "before_count": len(a["decisions"]) if has_a else None,
            "after_count": len(b["decisions"]) if has_b else None,
            "compared_steps": 0,
            "matching_steps": 0,
            "divergent_steps": 0,
            "first_divergence": None,
            "divergences": [],
            "divergences_truncated": False,
        }

    identical = (
        record_decisions_change is None
        and all(entry["delta"] == 0 for entry in totals_delta.values())
        and all(entry["delta"] == 0 for entry in reason_count_deltas.values())
        and not escalation_changes
        and decision_comparison["status"] != "presence_mismatch"
        and decision_comparison["divergent_steps"] == 0
        and decision_comparison["before_count"] == decision_comparison["after_count"]
    )

    result: dict[str, Any] = {
        "schema": AUDIT_DIFF_SCHEMA,
        "synthetic": bool(a["synthetic"] or b["synthetic"]),
        "flight_ready": False,
        "float_tol": tol,
        "identical": identical,
        "record_decisions_change": record_decisions_change,
        "totals_delta": totals_delta,
        "reason_count_deltas": reason_count_deltas,
        "added_reasons": added_reasons,
        "removed_reasons": removed_reasons,
        "escalation_changes": escalation_changes,
        "decision_comparison": decision_comparison,
    }
    assert_no_forbidden_geo_keys(result)
    assert_no_forbidden_privacy_keys(result)
    return result


def diff_audit_files(
    path_a: Path | str,
    path_b: Path | str,
    *,
    float_tol: float = DEFAULT_FLOAT_TOL,
    max_divergences: int = DEFAULT_MAX_DIVERGENCES,
) -> dict[str, Any]:
    """Load and diff two `follow-me-safety-audit/1` JSON files."""
    max_audit = blackbox_io.MAX_AUDIT_BYTES
    text_a = _read_bounded_text(path_a, max_bytes=max_audit, label="audit_a file")
    text_b = _read_bounded_text(path_b, max_bytes=max_audit, label="audit_b file")
    obj_a = _loads_strict_json(text_a, label="audit_a")
    obj_b = _loads_strict_json(text_b, label="audit_b")
    if not isinstance(obj_a, dict):
        raise BlackboxError("audit_a root must be a JSON object")
    if not isinstance(obj_b, dict):
        raise BlackboxError("audit_b root must be a JSON object")
    return diff_audits(
        obj_a, obj_b, float_tol=float_tol, max_divergences=max_divergences
    )

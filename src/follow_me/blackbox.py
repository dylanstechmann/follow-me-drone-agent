"""Offline pure-stdlib MAVLink 2 black-box capture inspector, privacy stripper,
counterfactual `SafetySupervisor` evaluator, safety-audit differ, declarative policy-suite
gate runner, and directory-campaign sweep runner.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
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
import errno
import json
import math
import os
import re
import secrets
import stat
import struct
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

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

INSPECT_SCHEMA: Final[str] = "follow-me-mavlink-inspect/1"
STRIP_SCHEMA: Final[str] = "follow-me-mavlink-strip/1"
AUDIT_DIFF_SCHEMA: Final[str] = "follow-me-safety-audit-diff/1"
ENVELOPE_SCHEMA: Final[str] = "follow-me-safety-envelope/1"
GATE_SCHEMA: Final[str] = "follow-me-blackbox-gate/1"
GATE_SUITE_SCHEMA: Final[str] = "follow-me-blackbox-gate-suite/1"

MAX_CAPTURE_BYTES: Final[int] = 32 * 1024 * 1024
MAX_AUDIT_BYTES: Final[int] = 16 * 1024 * 1024
MAX_SCHEDULE_BYTES: Final[int] = 8 * 1024 * 1024
MAX_ENVELOPE_BYTES: Final[int] = 1 * 1024 * 1024
MAX_GATE_SUITE_BYTES: Final[int] = 1 * 1024 * 1024
MAX_SIGNING_KEY_FILE_BYTES: Final[int] = 256
MAX_JSON_DEPTH: Final[int] = 256
MAX_POLYGON_VERTICES: Final[int] = 256
MAX_EXCLUSION_POLYGONS: Final[int] = 32
MAX_GATE_CASES: Final[int] = 32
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
_UNSET: Final[object] = object()

FORBIDDEN_GEO_KEYS: Final[frozenset[str]] = frozenset(
    {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
)
_FORBIDDEN_PRIVACY_METADATA_KEYS: Final[frozenset[str]] = frozenset(
    {"uid", "uid2", "time_unix_usec"}
)
_IGNORED_DIR_FSYNC_ERRNOS: Final[frozenset[int]] = frozenset(
    {
        errno.EINVAL,
        errno.EROFS,
        errno.EBADF,
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
        getattr(errno, "ENOTSUP", errno.EINVAL),
    }
)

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

_HEX_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_SUPPORTS_DIR_FD: Final[bool] = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in os.supports_dir_fd
    and os.mkdir in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
    and os.replace in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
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


class BlackboxError(ValueError):
    """Fail-closed validation, I/O, or privacy error raised by `follow_me.blackbox`."""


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


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _check_int(
    value: object,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BlackboxError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise BlackboxError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise BlackboxError(f"{name} must be <= {maximum}")
    return value


def _check_finite_float(
    value: object,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BlackboxError(f"{name} must be a finite number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise BlackboxError(f"{name} must be a finite number") from exc
    if not math.isfinite(out):
        raise BlackboxError(f"{name} must be a finite number")
    if minimum is not None and out < minimum:
        raise BlackboxError(f"{name} must be >= {minimum}")
    if maximum is not None and out > maximum:
        raise BlackboxError(f"{name} must be <= {maximum}")
    return _normalize_zero(out)


def _reject_json_constant(token: str) -> object:
    raise BlackboxError(f"non-standard JSON constant {token!r} is not allowed")


def _parse_finite_json_float(token: str) -> float:
    val = float(token)
    if not math.isfinite(val):
        raise BlackboxError(f"non-finite JSON float {token!r} is not allowed")
    return _normalize_zero(val)


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise BlackboxError(f"duplicate JSON key {key!r} is not allowed")
        out[key] = value
    return out


def _loads_strict_json(text: str, *, label: str) -> object:
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_json_float,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except BlackboxError:
        raise
    except RecursionError as exc:
        raise BlackboxError(f"{label} JSON nesting depth exceeds limit") from exc
    except (json.JSONDecodeError, ValueError) as exc:
        raise BlackboxError(f"invalid {label} JSON: {exc}") from exc


def _has_surrogates(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _check_no_symlink_components(path: Path, *, label: str, allow_dot: bool = False) -> None:
    raw = str(path)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")
    parts = path.parts
    if not parts:
        if allow_dot:
            if os.path.islink("."):
                raise BlackboxError(f"refusing symlink in {label} path")
            return
        raise BlackboxError(f"{label} path is empty")
    current = Path(parts[0])
    if os.path.islink(current):
        raise BlackboxError(f"refusing symlink in {label} path")
    for part in parts[1:]:
        current = current / part
        if os.path.islink(current):
            raise BlackboxError(f"refusing symlink in {label} path")


def _read_bounded_fd(fd: int, *, max_bytes: int, label: str) -> str:
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise BlackboxError(f"{label} must be a regular file")
        if st.st_size > max_bytes:
            raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")
        chunks: list[bytes] = []
        total = 0
        while True:
            remaining = (max_bytes + 1) - total
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")
        raw = b"".join(chunks)
    except OSError as exc:
        raise BlackboxError(
            f"cannot read {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BlackboxError(f"{label} is not valid UTF-8") from exc


def _read_bounded_text(path: Path | str, *, max_bytes: int, label: str) -> str:
    p = Path(path)
    _check_no_symlink_components(p, label=label)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(p, flags)
    except OSError as exc:
        raise BlackboxError(
            f"cannot open {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    return _read_bounded_fd(fd, max_bytes=max_bytes, label=label)


def _read_bounded_text_in_dir_fd(
    dir_fd: int, name: str, *, max_bytes: int, label: str
) -> str:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BlackboxError(f"refusing symlink for {label}") from exc
        raise BlackboxError(
            f"cannot open {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    return _read_bounded_fd(fd, max_bytes=max_bytes, label=label)


def validate_output_destination(path: Path | str, *, label: str) -> Path:
    """Validate that `path` is a safe non-symlink regular-file destination without mutating disk."""
    raw = str(path)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")
    raw_leaf = raw.rsplit("/", 1)[-1]
    if os.sep != "/":
        raw_leaf = raw_leaf.rsplit(os.sep, 1)[-1]
    if raw_leaf in ("", ".", ".."):
        raise BlackboxError(f"{label} destination must be a regular file, not a directory path")
    p = Path(raw)
    parts = p.parts
    if not parts:
        raise BlackboxError(f"{label} destination must be a regular file")
    prefix: Path | None = None
    for part in parts:
        if part == "..":
            if prefix is not None and not os.path.isdir(prefix):
                raise BlackboxError(
                    f"{label} path contains '..' after a non-directory component"
                )
            prefix = Path(part) if prefix is None else prefix / part
        else:
            prefix = Path(part) if prefix is None else prefix / part
        if os.path.islink(prefix):
            raise BlackboxError(f"refusing symlink in {label} path")

    norm = Path(os.path.normpath(raw))
    if norm.name in ("", ".", ".."):
        raise BlackboxError(f"{label} destination must be a regular file")
    norm_prefix: Path | None = None
    for part in norm.parts:
        norm_prefix = Path(part) if norm_prefix is None else norm_prefix / part
        if os.path.islink(norm_prefix):
            raise BlackboxError(f"refusing symlink in {label} path")
    try:
        st = os.lstat(norm)
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label} destination: {exc.strerror or type(exc).__name__}"
        ) from exc
    if st is not None and (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)):
        raise BlackboxError(f"{label} destination must be a regular file")
    _check_no_symlink_components(norm.parent, label=f"{label} parent", allow_dot=True)
    return norm


_validate_output_destination = validate_output_destination


def check_distinct_output_paths(
    path_a: Path | str,
    path_b: Path | str,
    *,
    label_a: str = "first",
    label_b: str = "second",
) -> None:
    """Reject two output paths that normalize or hardlink to the same file."""
    abs_a = os.path.abspath(os.path.normpath(str(path_a)))
    abs_b = os.path.abspath(os.path.normpath(str(path_b)))
    if abs_a == abs_b:
        raise BlackboxError(f"{label_a} and {label_b} must point to different files")
    if os.path.exists(abs_a) and os.path.exists(abs_b) and os.path.samefile(abs_a, abs_b):
        raise BlackboxError(f"{label_a} and {label_b} must point to different files")


def _bounded_temp_prefix(filename: str, *, max_utf8_bytes: int = 128) -> str:
    encoded = filename.encode("utf-8")
    if len(encoded) > max_utf8_bytes:
        stem = encoded[:max_utf8_bytes].decode("utf-8", errors="ignore")
    else:
        stem = filename
    safe = stem or "tmp"
    return f".{safe}."


def _open_existing_dir_fd(norm: Path, *, label: str) -> tuple[int, os.stat_result]:
    """Read-only sibling of `_open_or_create_dir_fd`: open existing `norm` with `O_DIRECTORY | O_NOFOLLOW`."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = norm.parts
    if not parts or parts == (".",):
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise BlackboxError(f"refusing symlink in {label} directory") from exc
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts: tuple[str, ...] = ()
    elif norm.is_absolute() and parts[0].startswith(os.sep):
        try:
            cur_fd = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts[1:]
    else:
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts

    try:
        for part in walk_parts:
            if part in ("", "."):
                continue
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise BlackboxError(f"refusing symlink in {label} directory") from exc
                if exc.errno == errno.ENOTDIR:
                    raise BlackboxError(f"{label} must be a directory") from exc
                raise BlackboxError(
                    f"cannot open {label}: {exc.strerror or type(exc).__name__}"
                ) from exc
            old_fd = cur_fd
            cur_fd = next_fd
            os.close(old_fd)

        try:
            dir_st = os.fstat(cur_fd)
            if not stat.S_ISDIR(dir_st.st_mode):
                raise BlackboxError(f"{label} must be a directory")
            lstat_st = os.lstat(norm)
            if (
                stat.S_ISLNK(lstat_st.st_mode)
                or not stat.S_ISDIR(lstat_st.st_mode)
                or not os.path.samestat(dir_st, lstat_st)
            ):
                raise BlackboxError(f"{label} changed or is not a real directory")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd, dir_st


def _validate_existing_dir_path(raw_dir: Path | str, *, label: str) -> Path:
    """Validate an existing directory path via dual raw and normalized ancestor `os.lstat` checks."""
    if not isinstance(raw_dir, (str, Path)):
        raise BlackboxError(f"{label} path must be a str or Path")
    raw = str(raw_dir)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")

    p = Path(raw)
    if not p.parts:
        try:
            dot_st = os.lstat(".")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(dot_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
        if not stat.S_ISDIR(dot_st.st_mode):
            raise BlackboxError(f"{label} must be a directory")
    else:
        prefix: Path | None = None
        for part in p.parts:
            if part == "..":
                if prefix is not None and not os.path.isdir(prefix):
                    raise BlackboxError(
                        f"{label} path contains '..' after a non-directory component"
                    )
                prefix = Path(part) if prefix is None else prefix / part
            else:
                prefix = Path(part) if prefix is None else prefix / part
            try:
                st = os.lstat(prefix)
            except OSError as exc:
                raise BlackboxError(
                    f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
                ) from exc
            if stat.S_ISLNK(st.st_mode):
                raise BlackboxError(f"refusing symlink in {label} path")

    norm = Path(os.path.normpath(raw))
    if not norm.parts:
        try:
            leaf_st = os.lstat(".")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(leaf_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
        if not stat.S_ISDIR(leaf_st.st_mode):
            raise BlackboxError(f"{label} must be a directory")
        return Path(".")

    norm_prefix: Path | None = None
    leaf_st: os.stat_result | None = None
    for part in norm.parts:
        norm_prefix = Path(part) if norm_prefix is None else norm_prefix / part
        try:
            leaf_st = os.lstat(norm_prefix)
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(leaf_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
    assert leaf_st is not None
    if not stat.S_ISDIR(leaf_st.st_mode):
        raise BlackboxError(f"{label} must be a directory")
    return norm


def _scan_strict_json_entries(
    norm_dir: Path, *, dir_fd: int | None, label: str
) -> list[tuple[str, str]]:
    """Fail-closed scan requiring 1..MAX_GATE_CASES regular lowercase `.json` files with valid stems."""
    raw_names: list[str] = []
    try:
        target: int | Path = dir_fd if dir_fd is not None else norm_dir
        with os.scandir(target) as it:
            for entry in it:
                raw_names.append(entry.name)
                if len(raw_names) > MAX_GATE_CASES:
                    raise BlackboxError(
                        f"{label} exceeds maximum of {MAX_GATE_CASES} entries"
                    )
    except BlackboxError:
        raise
    except OSError as exc:
        raise BlackboxError(
            f"cannot scan {label}: {exc.strerror or type(exc).__name__}"
        ) from exc

    if not raw_names:
        raise BlackboxError(f"{label} contains no .json files")

    raw_names.sort()
    discovered: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for name in raw_names:
        if not name or "\x00" in name or _has_surrogates(name):
            raise BlackboxError(f"{label} contains an invalid non-UTF-8 filename")
        try:
            if dir_fd is not None:
                st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            else:
                st = os.lstat(norm_dir / name)
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect entry in {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            raise BlackboxError(f"refusing symlink entry in {label}")
        if stat.S_ISDIR(st.st_mode):
            raise BlackboxError(f"refusing subdirectory in {label}")
        if not stat.S_ISREG(st.st_mode):
            raise BlackboxError(f"refusing non-regular entry in {label}")
        if name.startswith("."):
            raise BlackboxError(
                f"refusing hidden file {_escape_path_segment(name)!r} in {label}"
            )
        if not name.endswith(".json"):
            raise BlackboxError(
                f"refusing non-.json file {_escape_path_segment(name)!r} in {label}"
            )
        case_id = name[:-5]
        if (
            not case_id
            or case_id in (".", "..")
            or case_id.startswith(".")
            or not _GATE_CASE_ID_RE.fullmatch(case_id)
        ):
            raise BlackboxError(
                f"invalid case id stem {_escape_path_segment(case_id)!r} in {label} "
                "(must match ^[A-Za-z0-9._-]{1,64}$ excluding '.' and '..')"
            )
        folded_id = case_id.casefold()
        if folded_id in seen_ids:
            raise BlackboxError(
                f"duplicate or case-colliding case id {case_id!r} in {label}"
            )
        seen_ids.add(folded_id)
        discovered.append((case_id, name))
    return discovered


def _check_output_not_in_dir(
    output_norm: Path,
    dir_norm: Path,
    dir_st: os.stat_result | None,
    *,
    output_label: str,
    dir_label: str,
) -> None:
    """Reject `--output` equal to or anywhere inside `dir_norm` via both lexical and inode checks."""
    out_abs = os.path.abspath(os.path.normpath(str(output_norm)))
    dir_abs = os.path.abspath(os.path.normpath(str(dir_norm)))
    dir_prefix = dir_abs if dir_abs.endswith(os.sep) else dir_abs + os.sep
    if out_abs == dir_abs or out_abs.startswith(dir_prefix):
        raise BlackboxError(f"{output_label} must not be inside {dir_label}")
    if dir_st is not None:
        anc = Path(out_abs).parent
        visited: set[Path] = set()
        while anc not in visited:
            visited.add(anc)
            try:
                anc_st = os.lstat(anc)
            except OSError:
                anc_st = None
            if anc_st is not None and os.path.samestat(anc_st, dir_st):
                raise BlackboxError(f"{output_label} must not be inside {dir_label}")
            if anc.parent == anc:
                break
            anc = anc.parent


def _open_or_create_dir_fd(parent: Path, *, label: str) -> int:
    """Walk/create `parent` step-by-step using `O_DIRECTORY | O_NOFOLLOW` + `dir_fd`."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = parent.parts
    if not parts or parts == (".",):
        try:
            return os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc

    if parts[0] == os.sep:
        try:
            cur_fd = os.open(os.sep, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts[1:]
    else:
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts

    for part in walk_parts:
        if part in ("", "."):
            continue
        try:
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if part == "..":
                    raise
                try:
                    os.mkdir(part, 0o777, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
        except OSError as exc:
            os.close(cur_fd)
            if exc.errno == errno.ELOOP:
                raise BlackboxError(f"refusing symlink in {label} directory") from exc
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        os.close(cur_fd)
        cur_fd = next_fd
    return cur_fd


def _verify_regular_or_missing_in_dir_fd(dir_fd: int, name: str, *, label: str) -> None:
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label} destination: {exc.strerror or type(exc).__name__}"
        ) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise BlackboxError(f"{label} destination must be a regular file")


@dataclass
class _StagedPosixWrite:
    dir_fd: int
    tmp_name: str
    dst_name: str
    label: str
    committed: bool = False


@dataclass
class _StagedFallbackWrite:
    tmp_path: Path
    dst_path: Path
    label: str
    committed: bool = False


def atomic_write_pairs(items: Sequence[tuple[Path | str, str, str]]) -> None:
    """Validate and stage all `(path, text, label)` items before committing atomic replaces.

    On POSIX systems supporting `dir_fd`, opens/creates parent directories step-by-step with
    `O_DIRECTORY | O_NOFOLLOW`, creates `0o600` temp files with `O_CREAT | O_EXCL | O_NOFOLLOW`,
    writes UTF-8 with `newline="\\n"` + `os.fsync()`, and commits with `os.replace(..., src_dir_fd,
    dst_dir_fd)` only after every item is staged.
    """
    if not items:
        return
    validated: list[tuple[Path, str, str]] = [
        (validate_output_destination(path, label=label), text, label)
        for path, text, label in items
    ]
    for i in range(len(validated)):
        for j in range(i + 1, len(validated)):
            check_distinct_output_paths(
                validated[i][0],
                validated[j][0],
                label_a=validated[i][2],
                label_b=validated[j][2],
            )

    if _SUPPORTS_DIR_FD:
        staged_posix: list[_StagedPosixWrite] = []
        try:
            for norm, text, label in validated:
                dir_fd = _open_or_create_dir_fd(norm.parent, label=label)
                tmp_name: str | None = None
                tmp_fd: int | None = None
                try:
                    _verify_regular_or_missing_in_dir_fd(dir_fd, norm.name, label=label)
                    prefix = _bounded_temp_prefix(norm.name)
                    open_flags = (
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_EXCL
                        | os.O_NOFOLLOW
                        | getattr(os, "O_BINARY", 0)
                    )
                    for _ in range(32):
                        candidate = f"{prefix}{secrets.token_hex(8)}.tmp"
                        try:
                            tmp_fd = os.open(candidate, open_flags, 0o600, dir_fd=dir_fd)
                            tmp_name = candidate
                            break
                        except FileExistsError:
                            continue
                    if tmp_fd is None or tmp_name is None:
                        raise BlackboxError(f"cannot allocate temporary file for {label}")
                    fd_to_wrap = tmp_fd
                    tmp_fd = None
                    with os.fdopen(fd_to_wrap, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write(text)
                        handle.flush()
                        os.fsync(handle.fileno())
                except BaseException:
                    if tmp_fd is not None:
                        try:
                            os.close(tmp_fd)
                        except OSError:
                            pass
                    if tmp_name is not None:
                        try:
                            os.unlink(tmp_name, dir_fd=dir_fd)
                        except OSError:
                            pass
                    try:
                        os.close(dir_fd)
                    except OSError:
                        pass
                    raise
                staged_posix.append(
                    _StagedPosixWrite(
                        dir_fd=dir_fd,
                        tmp_name=tmp_name,
                        dst_name=norm.name,
                        label=label,
                    )
                )

            for entry in staged_posix:
                _verify_regular_or_missing_in_dir_fd(
                    entry.dir_fd, entry.dst_name, label=entry.label
                )
                os.replace(
                    entry.tmp_name,
                    entry.dst_name,
                    src_dir_fd=entry.dir_fd,
                    dst_dir_fd=entry.dir_fd,
                )
                entry.committed = True
                try:
                    os.fsync(entry.dir_fd)
                except OSError as exc:
                    if exc.errno not in _IGNORED_DIR_FSYNC_ERRNOS:
                        raise
        except BlackboxError:
            raise
        except OSError as exc:
            raise BlackboxError(
                f"cannot write output file: {exc.strerror or type(exc).__name__}"
            ) from exc
        finally:
            for entry in staged_posix:
                if not entry.committed:
                    try:
                        os.unlink(entry.tmp_name, dir_fd=entry.dir_fd)
                    except OSError:
                        pass
                try:
                    os.close(entry.dir_fd)
                except OSError:
                    pass
        return

    # Non-POSIX fallback (still stages every temp file before committing replaces).
    staged_fb: list[_StagedFallbackWrite] = []
    try:
        for norm, text, label in validated:
            parent = norm.parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
                parent_st = os.lstat(parent)
            except OSError as exc:
                raise BlackboxError(
                    f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
                ) from exc
            if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
                raise BlackboxError(f"{label} parent must be a real directory")
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=parent,
                prefix=_bounded_temp_prefix(norm.name),
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            staged_fb.append(_StagedFallbackWrite(tmp_path=tmp_path, dst_path=norm, label=label))

        for entry in staged_fb:
            _check_no_symlink_components(entry.dst_path, label=entry.label)
            try:
                st_after = os.lstat(entry.dst_path)
            except FileNotFoundError:
                st_after = None
            if st_after is not None and (
                stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode)
            ):
                raise BlackboxError(f"{entry.label} destination must be a regular file")
            os.replace(entry.tmp_path, entry.dst_path)
            entry.committed = True
    except BlackboxError:
        raise
    except OSError as exc:
        raise BlackboxError(
            f"cannot write output file: {exc.strerror or type(exc).__name__}"
        ) from exc
    finally:
        for entry in staged_fb:
            if not entry.committed:
                try:
                    entry.tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass


def atomic_write_text(path: Path | str, text: str, *, label: str) -> None:
    """Atomically write UTF-8 text (`newline='\\n'`) to a validated non-symlink regular file."""
    atomic_write_pairs(((path, text, label),))


_atomic_write_text = atomic_write_text


def _escape_path_segment(seg: object) -> str:
    text = str(seg)
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or not ch.isprintable():
            if code <= 0xFF:
                out.append(f"\\x{code:02x}")
            elif code <= 0xFFFF:
                out.append(f"\\u{code:04x}")
            else:
                out.append(f"\\U{code:08x}")
        else:
            out.append(ch)
    return "".join(out)


def _format_geo_path(node: tuple[Any, str, object] | None) -> str:
    """Lazily materialize a control-escaped dotted/indexed path from an O(1) parent chain."""
    parts: list[str] = []
    cur = node
    while cur is not None:
        parent, sep, seg = cur
        escaped = _escape_path_segment(seg)
        if sep == "[":
            parts.append(f"[{escaped}]")
        elif sep:
            parts.append(f"{sep}{escaped}")
        else:
            parts.append(escaped)
        cur = parent
    parts.reverse()
    return "".join(parts)


def _assert_no_forbidden_keys(
    payload: object,
    forbidden_keys: frozenset[str],
    *,
    kind_label: str,
    _path: str = "root",
) -> None:
    """Iteratively enforce zero forbidden keys and bounded depth before emitting JSON."""
    if not isinstance(payload, (Mapping, list, tuple)):
        return
    stack: list[tuple[object, tuple[Any, str, object], int]] = [
        (payload, (None, "", _path), 0)
    ]
    while stack:
        current, node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise BlackboxError("JSON nesting depth exceeds limit")
        if isinstance(current, Mapping):
            child_depth = depth + 1
            for key, value in current.items():
                if isinstance(key, str) and key.lower() in forbidden_keys:
                    full_path = _format_geo_path((node, ".", key))
                    raise BlackboxError(
                        f"forbidden {kind_label} key {_escape_path_segment(key)!r} detected at {full_path}"
                    )
                if child_depth > MAX_JSON_DEPTH:
                    raise BlackboxError("JSON nesting depth exceeds limit")
                if isinstance(value, (Mapping, list, tuple)):
                    stack.append((value, (node, ".", key), child_depth))
        elif isinstance(current, (list, tuple)):
            child_depth = depth + 1
            for idx, item in enumerate(current):
                if child_depth > MAX_JSON_DEPTH:
                    raise BlackboxError("JSON nesting depth exceeds limit")
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, (node, "[", idx), child_depth))


def assert_no_forbidden_geo_keys(payload: object, _path: str = "root") -> None:
    """Iteratively enforce zero forbidden geographic keys and bounded depth before emitting JSON."""
    _assert_no_forbidden_keys(
        payload, FORBIDDEN_GEO_KEYS, kind_label="geographic", _path=_path
    )


def assert_no_forbidden_privacy_keys(payload: object, _path: str = "root") -> None:
    """Iteratively enforce zero forbidden hardware/wall-clock privacy keys before emitting JSON."""
    _assert_no_forbidden_keys(
        payload,
        _FORBIDDEN_PRIVACY_METADATA_KEYS,
        kind_label="privacy",
        _path=_path,
    )


_assert_no_forbidden_privacy_keys = assert_no_forbidden_privacy_keys
_assert_no_forbidden_geo_keys = assert_no_forbidden_geo_keys


def _strip_forbidden_geo_keys(payload: object) -> tuple[object, int]:
    """Iteratively remove forbidden geo and hardware/wall-clock privacy keys from capture metadata.

    Returns `(cleaned, removed_geo_count)` so `redacted_metadata_geo_keys` retains its exact
    geographic-key count semantics while `uid`/`uid2`/`time_unix_usec` are also scrubbed.
    """
    removed = 0
    root_holder: list[object] = [None]
    stack: list[tuple[Any, Any, object, int]] = [(root_holder, 0, payload, 0)]
    while stack:
        container, slot, value, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise BlackboxError("JSON nesting depth exceeds limit")
        if isinstance(value, Mapping):
            new_dict: dict[str, object] = {}
            container[slot] = new_dict
            kept: list[tuple[str, object]] = []
            for key, sub_val in value.items():
                if isinstance(key, str):
                    low = key.lower()
                    if low in FORBIDDEN_GEO_KEYS:
                        removed += 1
                        continue
                    if low in _FORBIDDEN_PRIVACY_METADATA_KEYS:
                        continue
                k_str = str(key)
                new_dict[k_str] = None
                kept.append((k_str, sub_val))
            for k_str, sub_val in reversed(kept):
                stack.append((new_dict, k_str, sub_val, depth + 1))
        elif isinstance(value, list):
            new_list: list[object] = [None] * len(value)
            container[slot] = new_list
            for idx in range(len(value) - 1, -1, -1):
                stack.append((new_list, idx, value[idx], depth + 1))
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise BlackboxError("non-finite float in JSON payload")
            container[slot] = _normalize_zero(value)
        else:
            container[slot] = value
    return root_holder[0], removed


def _dumps_strict_json(payload: object) -> str:
    assert_no_forbidden_geo_keys(payload)
    _assert_no_forbidden_privacy_keys(payload)
    try:
        return json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc


def _dumps_bounded_json(payload: object, *, max_bytes: int, label: str) -> str:
    """Serialize strict geo/privacy-free JSON within `max_bytes`, falling back to compact JSON."""
    assert_no_forbidden_geo_keys(payload)
    _assert_no_forbidden_privacy_keys(payload)
    try:
        pretty = json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc
    if len(pretty.encode("utf-8")) <= max_bytes:
        return pretty
    try:
        compact = (
            json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True) + "\n"
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc
    if len(compact.encode("utf-8")) <= max_bytes:
        return compact
    raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")


def _resolve_signing_key_hex(
    signing_key_hex: str | None,
    signing_key_file: Path | str | None,
) -> str | None:
    if signing_key_hex is not None and signing_key_file is not None:
        raise BlackboxError("--signing-key-hex and --signing-key-file are mutually exclusive")
    if signing_key_file is not None:
        return _read_bounded_text(
            signing_key_file,
            max_bytes=MAX_SIGNING_KEY_FILE_BYTES,
            label="signing key file",
        ).strip()
    return signing_key_hex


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
    text = _read_bounded_text(path, max_bytes=MAX_CAPTURE_BYTES, label="capture file")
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
    """Inspect a `follow-me-mavlink-capture/1` file and emit `follow-me-mavlink-inspect/1`."""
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
    statustexts: list[dict[str, Any]] = []
    statustexts_truncated = False

    for frame in inbound_frames:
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
                trk_err = adapter.attitude_tracking_error_deg(now=replay_transport.now())
                if trk_err is not None and math.isfinite(trk_err):
                    max_attitude_tracking_error_deg = _update_max(
                        max_attitude_tracking_error_deg, trk_err
                    )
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
                imu_dis = adapter.imu_disagreement_g(now=replay_transport.now())
                if imu_dis is not None and math.isfinite(imu_dis):
                    max_imu_disagreement_g = _update_max(max_imu_disagreement_g, imu_dis)
        elif peek_msgid == MSG_SCALED_IMU2:
            imu2 = adapter.scaled_imu2()
            if imu2 is not None and imu2 is not prev_snapshot:
                imu_dis = adapter.imu_disagreement_g(now=replay_transport.now())
                if imu_dis is not None and math.isfinite(imu_dis):
                    max_imu_disagreement_g = _update_max(max_imu_disagreement_g, imu_dis)
        elif peek_msgid == MSG_SCALED_PRESSURE:
            sp = adapter.scaled_pressure()
            if sp is not None and sp is not prev_snapshot:
                if math.isfinite(sp.press_abs):
                    baro_min, baro_max = _update_bounds(baro_min, baro_max, sp.press_abs)
                b_dis = adapter.baro_discrepancy_hpa(now=replay_transport.now())
                if b_dis is not None and math.isfinite(b_dis):
                    max_baro_discrepancy_hpa = _update_max(max_baro_discrepancy_hpa, b_dis)
        elif peek_msgid == MSG_SCALED_PRESSURE2:
            sp2 = adapter.scaled_pressure2()
            if sp2 is not None and sp2 is not prev_snapshot:
                b_dis = adapter.baro_discrepancy_hpa(now=replay_transport.now())
                if b_dis is not None and math.isfinite(b_dis):
                    max_baro_discrepancy_hpa = _update_max(max_baro_discrepancy_hpa, b_dis)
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
                trk_err = adapter.attitude_tracking_error_deg(now=replay_transport.now())
                if trk_err is not None and math.isfinite(trk_err):
                    max_attitude_tracking_error_deg = _update_max(
                        max_attitude_tracking_error_deg, trk_err
                    )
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
                if len(statustexts) < MAX_STATUSTEXTS:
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
    _assert_no_forbidden_privacy_keys(report)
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
    _assert_no_forbidden_privacy_keys(exported)

    stripped_json = _dumps_bounded_json(
        exported, max_bytes=MAX_CAPTURE_BYTES, label="stripped capture"
    )
    # Round-trip validate via strict parser before touching destination.
    try:
        reloaded = loads_capture_envelope(stripped_json, max_frames=max_frames).frames
    except ValueError as exc:
        raise BlackboxError(f"stripped capture failed round-trip validation: {exc}") from exc
    if len(reloaded) != exported["frame_count"]:
        raise BlackboxError("stripped capture round-trip frame count mismatch")

    atomic_write_text(output_path, stripped_json, label="stripped capture")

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
    _assert_no_forbidden_privacy_keys(receipt)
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
    text = _read_bounded_text(path, max_bytes=MAX_SCHEDULE_BYTES, label="schedule file")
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
    text = _read_bounded_text(path, max_bytes=MAX_ENVELOPE_BYTES, label="envelope file")
    obj = _loads_strict_json(text, label="envelope")
    if not isinstance(obj, dict):
        raise BlackboxError("envelope root must be a JSON object")
    assert_no_forbidden_geo_keys(obj, _path="envelope")
    _assert_no_forbidden_privacy_keys(obj, _path="envelope")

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
            audit, max_bytes=MAX_AUDIT_BYTES, label="safety audit"
        )
        atomic_write_text(output_path, audit_text, label="safety audit")
    else:
        assert_no_forbidden_geo_keys(audit)
        _assert_no_forbidden_privacy_keys(audit)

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
    _assert_no_forbidden_privacy_keys(result)
    return result


def diff_audit_files(
    path_a: Path | str,
    path_b: Path | str,
    *,
    float_tol: float = DEFAULT_FLOAT_TOL,
    max_divergences: int = DEFAULT_MAX_DIVERGENCES,
) -> dict[str, Any]:
    """Load and diff two `follow-me-safety-audit/1` JSON files."""
    text_a = _read_bounded_text(path_a, max_bytes=MAX_AUDIT_BYTES, label="audit_a file")
    text_b = _read_bounded_text(path_b, max_bytes=MAX_AUDIT_BYTES, label="audit_b file")
    obj_a = _loads_strict_json(text_a, label="audit_a")
    obj_b = _loads_strict_json(text_b, label="audit_b")
    if not isinstance(obj_a, dict):
        raise BlackboxError("audit_a root must be a JSON object")
    if not isinstance(obj_b, dict):
        raise BlackboxError("audit_b root must be a JSON object")
    return diff_audits(
        obj_a, obj_b, float_tol=float_tol, max_divergences=max_divergences
    )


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
        else DEFAULT_FLOAT_TOL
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
            baseline_path, max_bytes=MAX_AUDIT_BYTES, label=f"case {case_id!r} baseline_audit"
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
        diff = diff_audits(baseline_obj, audit, float_tol=expect["float_tol"])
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
    _assert_no_forbidden_privacy_keys(report)
    if output_path is not None:
        report_text = _dumps_bounded_json(
            report, max_bytes=MAX_AUDIT_BYTES, label="gate report"
        )
        atomic_write_pairs(((output_path, report_text, "gate report"),))
    return report


def _open_and_scan_sweep_dir(
    raw_dir: Path | str, *, label: str
) -> tuple[Path, int | None, os.stat_result, list[tuple[str, str]]]:
    """Validate, open (with `O_DIRECTORY | O_NOFOLLOW` when supported), and strictly scan a sweep directory.

    Caller owns the returned `dir_fd` (when not `None`) and MUST close it in a `finally:` block.
    """
    norm_dir = _validate_existing_dir_path(raw_dir, label=label)
    if _SUPPORTS_DIR_FD:
        dir_fd, dir_st = _open_existing_dir_fd(norm_dir, label=label)
        try:
            entries = _scan_strict_json_entries(norm_dir, dir_fd=dir_fd, label=label)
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
    entries = _scan_strict_json_entries(norm_dir, dir_fd=None, label=label)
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
    if dir_fd is not None:
        text = _read_bounded_text_in_dir_fd(
            dir_fd, name, max_bytes=MAX_CAPTURE_BYTES, label=f"capture {case_id!r}"
        )
    else:
        text = _read_bounded_text(
            norm_dir / name, max_bytes=MAX_CAPTURE_BYTES, label=f"capture {case_id!r}"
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
    if dir_fd is not None:
        text = _read_bounded_text_in_dir_fd(
            dir_fd, name, max_bytes=MAX_AUDIT_BYTES, label=f"baseline {case_id!r}"
        )
    else:
        text = _read_bounded_text(
            norm_dir / name, max_bytes=MAX_AUDIT_BYTES, label=f"baseline {case_id!r}"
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
    float_tol: float = DEFAULT_FLOAT_TOL,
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
        DEFAULT_SAMPLE_HZ if sample_hz is None else sample_hz,
        "--sample-hz",
        minimum=MIN_SAMPLE_HZ,
        maximum=MAX_SAMPLE_HZ,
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

            audit, wire_diag = _evaluate_capture_core(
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
    text = _read_bounded_text(suite_p, max_bytes=MAX_GATE_SUITE_BYTES, label="gate suite")
    obj = _loads_strict_json(text, label="gate suite")
    if not isinstance(obj, dict):
        raise BlackboxError("gate suite root must be a JSON object")
    assert_no_forbidden_geo_keys(obj, _path="gate_suite")
    _assert_no_forbidden_privacy_keys(obj, _path="gate_suite")

    extra_root = sorted(set(obj.keys()) - _GATE_SUITE_ALLOWED_KEYS)
    if extra_root:
        raise BlackboxError(f"gate suite has unexpected keys: {extra_root}")
    if obj.get("schema") != GATE_SUITE_SCHEMA:
        raise BlackboxError(f"unsupported gate suite schema: {obj.get('schema')!r}")
    if "description" in obj and not isinstance(obj["description"], str):
        raise BlackboxError("gate suite description must be a string")

    raw_cases = obj.get("cases")
    if not isinstance(raw_cases, list) or not (1 <= len(raw_cases) <= MAX_GATE_CASES):
        raise BlackboxError(
            f"gate suite 'cases' must be a list of 1..{MAX_GATE_CASES} case objects"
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
        case_id = raw_case.get("id")
        if (
            not isinstance(case_id, str)
            or case_id in (".", "..")
            or not _GATE_CASE_ID_RE.fullmatch(case_id)
        ):
            raise BlackboxError(
                f"gate suite cases[{idx}].id must match ^[A-Za-z0-9._-]{{1,64}}$ (excluding '.' and '..')"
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

        audit, wire_diag = _evaluate_capture_core(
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
            report = inspect_capture(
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
                _dumps_strict_json(report) if ns.as_json else _format_inspect_text(report)
            )
            return 0

        if ns.subcommand == "strip":
            receipt = strip_capture(
                ns.capture,
                ns.output,
                max_frames=ns.max_frames,
            )
            sys.stdout.write(
                _dumps_strict_json(receipt) if ns.as_json else _format_strip_text(receipt)
            )
            return 0

        if ns.subcommand == "evaluate":
            policy_kwargs = _extract_evaluation_policy_kwargs(ns)
            audit = evaluate_capture(
                ns.capture,
                schedule_path=ns.schedule,
                include_decisions=ns.include_decisions,
                max_frames=ns.max_frames,
                output_path=ns.output,
                **policy_kwargs,
            )
            sys.stdout.write(
                _dumps_strict_json(audit) if ns.as_json else _format_evaluate_text(audit)
            )
            return 0

        if ns.subcommand == "diff":
            diff = diff_audit_files(
                ns.audit_a,
                ns.audit_b,
                float_tol=ns.float_tol,
                max_divergences=ns.max_divergences,
            )
            sys.stdout.write(
                _dumps_strict_json(diff) if ns.as_json else _format_diff_text(diff)
            )
            if ns.fail_on_diff and not diff["identical"]:
                return 1
            return 0

        if ns.subcommand == "gate":
            report = run_gate_suite(
                ns.suite,
                max_frames=ns.max_frames,
                output_path=ns.output,
            )
            sys.stdout.write(
                _dumps_strict_json(report) if ns.as_json else _format_gate_text(report)
            )
            return 0 if report["passed"] else 1

        if ns.subcommand == "sweep":
            policy_kwargs = _extract_evaluation_policy_kwargs(ns)
            report = sweep_capture_dir(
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
                _dumps_strict_json(report) if ns.as_json else _format_gate_text(report)
            )
            if ns.fail_on_fail and not report["passed"]:
                return 1
            return 0
    except (BlackboxError, MavlinkError, ValueError, OSError, UnicodeError) as exc:
        sys.stderr.write(f"blackbox: error: {exc}\n")
        return 2

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

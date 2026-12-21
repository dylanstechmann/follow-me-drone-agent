"""Offline pure-stdlib MAVLink 2 black-box capture inspector, privacy stripper,
counterfactual `SafetySupervisor` evaluator, and safety-audit differ.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Composes only unmodified public APIs from `follow_me.sitl_bridge`,
`follow_me.safety_supervisor`, and `follow_me.controller.Command`. Never touches
live network sockets, real hardware, or flight controllers, and never emits global
latitude/longitude keys (`lat`, `lon`, `latitude`, `longitude`, `lat_deg`, `lon_deg`)
in any `inspect`, `evaluate`, or `diff` JSON output.

Usage:
  PYTHONPATH=src python3 -m follow_me.blackbox inspect <capture.json> [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox strip <capture.json> --output <clean.json> [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox evaluate <capture.json> [--schedule <file.json> | --sample-hz HZ] [gates...] [--output <audit.json>] [--json]
  PYTHONPATH=src python3 -m follow_me.blackbox diff <audit_a.json> <audit_b.json> [--fail-on-diff] [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from follow_me.controller import Command
from follow_me.safety_supervisor import (
    DEFAULT_MAX_DECISION_LOG,
    SAFETY_AUDIT_SCHEMA,
    SafetyEnvelope,
    SafetySupervisor,
)
from follow_me.sitl_bridge import (
    CAPTURE_SCHEMA,
    CHECKSUM_LEN,
    CapturedFrame,
    DEFAULT_CLIMB_SPEED_MPS,
    DEFAULT_HOVER_SPEED_MPS,
    DEFAULT_MAX_CAPTURED_FRAMES,
    DEFAULT_STALE_AFTER_S,
    DEFAULT_YAW_RATE_DPS,
    HEADER_LEN,
    KILL_THRESHOLD_US,
    MAVLINK_IFLAG_SIGNED,
    MAVLINK_V2_STX,
    MESSAGE_NAMES,
    MSG_ALTITUDE,
    MSG_ATTITUDE,
    MSG_BATTERY_STATUS,
    MSG_EKF_STATUS_REPORT,
    MSG_FENCE_STATUS,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HEARTBEAT,
    MSG_HOME_POSITION,
    MSG_LOCAL_POSITION_NED,
    MSG_POWER_STATUS,
    MSG_STATUSTEXT,
    MSG_SYS_STATUS,
    MSG_VFR_HUD,
    MSG_VIBRATION,
    MavlinkAdapter,
    MavlinkError,
    MavlinkSigning,
    ReplayTransport,
    SIGNATURE_LEN,
    SIGNATURE_SECRET_KEY_LEN,
    decode_frame,
    export_capture_dict,
    loads_capture_json,
)

# Synthetic / pre-flight markers matching sitl_bridge and safety_supervisor.
SYNTHETIC_PRE_SITL: Final[bool] = True
FLIGHT_READY: Final[bool] = False

INSPECT_SCHEMA: Final[str] = "follow-me-mavlink-inspect/1"
STRIP_SCHEMA: Final[str] = "follow-me-mavlink-strip/1"
AUDIT_DIFF_SCHEMA: Final[str] = "follow-me-safety-audit-diff/1"

MAX_CAPTURE_BYTES: Final[int] = 32 * 1024 * 1024
MAX_AUDIT_BYTES: Final[int] = 16 * 1024 * 1024
MAX_SCHEDULE_BYTES: Final[int] = 8 * 1024 * 1024
MAX_JSON_DEPTH: Final[int] = 256
MAX_STATUSTEXTS: Final[int] = 200
MAX_SCHEDULE_STEPS: Final[int] = 100_000
MIN_SAMPLE_HZ: Final[float] = 0.1
MAX_SAMPLE_HZ: Final[float] = 50.0
DEFAULT_SAMPLE_HZ: Final[float] = 2.0
DEFAULT_FLOAT_TOL: Final[float] = 1e-6
DEFAULT_MAX_DIVERGENCES: Final[int] = 25
MAX_DIVERGENCES_CAP: Final[int] = 10_000

FORBIDDEN_GEO_KEYS: Final[frozenset[str]] = frozenset(
    {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
)
GLOBAL_POSITION_MSGIDS: Final[frozenset[int]] = frozenset(
    {MSG_GPS_RAW_INT, MSG_GLOBAL_POSITION_INT, MSG_HOME_POSITION}
)

MAVLINK_V1_STX: Final[int] = 0xFE
MAVLINK_V1_HEADER_LEN: Final[int] = 6
_MAV_MODE_FLAG_GUIDED_ENABLED: Final[int] = 0x08
_HEX_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_AUDIT_BASE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema",
        "synthetic",
        "flight_ready",
        "record_decisions",
        "max_decision_log",
        "total_decisions",
        "retained_decisions",
        "dropped_decisions",
        "clamped_decisions",
        "passed_decisions",
        "kill_latched_decisions",
        "reason_counts",
        "escalation",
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
_AUDIT_DECISION_KEYS: Final[frozenset[str]] = frozenset(
    {
        "seq",
        "timestamp_s",
        "pose_en_m",
        "altitude_m",
        "raw_command",
        "safe_command",
        "clamped",
        "kill_latched",
        "reasons",
    }
)
_POSE_EN_KEYS: Final[frozenset[str]] = frozenset({"east_m", "north_m", "heading_deg"})
_CMD_KEYS: Final[frozenset[str]] = frozenset({"yaw", "forward", "climb"})
_STEP_SCHEDULE_KEYS: Final[frozenset[str]] = frozenset({"t_s", "yaw", "forward", "climb"})

_NUMERIC_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--sample-hz",
        "--probe-yaw",
        "--probe-forward",
        "--probe-climb",
        "--max-radius-m",
        "--min-altitude-m",
        "--max-altitude-m",
        "--home-east-m",
        "--home-north-m",
        "--lookahead-m",
        "--hover-speed-mps",
        "--climb-speed-mps",
        "--yaw-rate-dps",
        "--stale-after-s",
        "--system-id",
        "--component-id",
        "--target-system",
        "--target-component",
        "--accept-system-id",
        "--accept-component-id",
        "--kill-channel",
        "--kill-threshold-us",
        "--guided-custom-mode",
        "--min-gps-satellites",
        "--max-gps-hdop",
        "--max-gps-h-acc-m",
        "--min-board-voltage-v",
        "--min-battery-voltage-v",
        "--min-battery-remaining-pct",
        "--max-ekf-variance",
        "--max-vibration-mps2",
        "--max-tilt-deg",
        "--min-obstacle-distance-m",
        "--min-ground-clearance-m",
        "--escalation-retry-interval-s",
        "--escalation-max-attempts",
        "--rtl-custom-mode",
        "--land-custom-mode",
        "--max-decision-log",
        "--max-frames",
        "--float-tol",
        "--max-divergences",
    }
)


class BlackboxError(ValueError):
    """Fail-closed validation, I/O, or privacy error raised by `follow_me.blackbox`."""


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
    strict_min: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BlackboxError(f"{name} must be a finite number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise BlackboxError(f"{name} must be a finite number") from exc
    if not math.isfinite(out):
        raise BlackboxError(f"{name} must be a finite number")
    if minimum is not None:
        if strict_min and out <= minimum:
            raise BlackboxError(f"{name} must be > {minimum}")
        if not strict_min and out < minimum:
            raise BlackboxError(f"{name} must be >= {minimum}")
    if maximum is not None and out > maximum:
        raise BlackboxError(f"{name} must be <= {maximum}")
    return _normalize_zero(out)


def _check_optional_finite_float(value: object, name: str) -> float | None:
    if value is None:
        return None
    return _check_finite_float(value, name)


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


def _check_no_symlink_components(path: Path, *, label: str, allow_dot: bool = False) -> None:
    raw = str(path)
    if not raw or "\x00" in raw:
        raise BlackboxError(f"{label} path must be a non-empty NUL-free path")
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


def _read_bounded_text(path: Path | str, *, max_bytes: int, label: str) -> str:
    p = Path(path)
    _check_no_symlink_components(p, label=label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(p, flags)
    except OSError as exc:
        raise BlackboxError(
            f"cannot open {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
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


def _validate_output_destination(path: Path | str, *, label: str) -> Path:
    raw = str(path)
    if not raw or "\x00" in raw:
        raise BlackboxError(f"{label} path must be a non-empty NUL-free path")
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


def _atomic_write_text(path: Path | str, text: str, *, label: str) -> None:
    p = _validate_output_destination(path, label=label)
    parent = p.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
        parent_st = os.lstat(parent)
    except OSError as exc:
        raise BlackboxError(
            f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
        ) from exc
    if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
        raise BlackboxError(f"{label} parent must be a real directory")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=f".{p.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _check_no_symlink_components(p, label=label)
        try:
            st_after = os.lstat(p)
        except FileNotFoundError:
            st_after = None
        if st_after is not None and (
            stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode)
        ):
            raise BlackboxError(f"{label} destination must be a regular file")
        os.replace(tmp_path, p)
        tmp_path = None
    except BlackboxError:
        raise
    except OSError as exc:
        raise BlackboxError(
            f"cannot write {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _format_geo_path(node: tuple[Any, str, object] | None) -> str:
    """Lazily materialize a dotted/indexed path from an O(1) linked parent chain."""
    parts: list[str] = []
    cur = node
    while cur is not None:
        parent, sep, seg = cur
        if sep == "[":
            parts.append(f"[{seg}]")
        elif sep:
            parts.append(f"{sep}{seg}")
        else:
            parts.append(str(seg))
        cur = parent
    parts.reverse()
    return "".join(parts)


def _assert_no_forbidden_geo_keys(payload: object, _path: str = "root") -> None:
    """Iteratively enforce zero forbidden geographic keys and bounded depth before emitting JSON."""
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
                if isinstance(key, str) and key.lower() in FORBIDDEN_GEO_KEYS:
                    full_path = _format_geo_path((node, ".", key))
                    raise BlackboxError(
                        f"forbidden geographic key {key!r} detected at {full_path}"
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


def _strip_forbidden_geo_keys(payload: object) -> tuple[object, int]:
    """Iteratively remove any forbidden geographic keys from untrusted capture metadata."""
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
                if isinstance(key, str) and key.lower() in FORBIDDEN_GEO_KEYS:
                    removed += 1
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


def _dumps_strict_json(payload: object, *, enforce_geo_free: bool = True) -> str:
    if enforce_geo_free:
        _assert_no_forbidden_geo_keys(payload)
    try:
        return json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc


def _build_signing(
    signing_key_hex: str | None,
    *,
    signing_accept_unsigned: bool = False,
) -> MavlinkSigning | None:
    if not isinstance(signing_accept_unsigned, bool):
        raise BlackboxError("signing_accept_unsigned must be a bool")
    if signing_key_hex is None:
        if signing_accept_unsigned:
            raise BlackboxError("--signing-accept-unsigned requires --signing-key-hex")
        return None
    if not isinstance(signing_key_hex, str):
        raise BlackboxError("signing_key_hex must be a 64-character hex string")
    expected_len = SIGNATURE_SECRET_KEY_LEN * 2
    if len(signing_key_hex) != expected_len or any(ch not in _HEX_CHARS for ch in signing_key_hex):
        raise BlackboxError(
            f"--signing-key-hex must be exactly {expected_len} ASCII hex characters (32 bytes)"
        )
    key_bytes = bytes.fromhex(signing_key_hex)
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
) -> tuple[tuple[CapturedFrame, ...], dict[str, Any]]:
    _check_int(max_frames, "max_frames", minimum=1, maximum=1_000_000)
    text = _read_bounded_text(path, max_bytes=MAX_CAPTURE_BYTES, label="capture file")
    root = _loads_strict_json(text, label="capture")
    if not isinstance(root, dict):
        raise BlackboxError("capture JSON root must be an object")
    if root.get("schema") != CAPTURE_SCHEMA:
        raise BlackboxError(f"unsupported capture schema: {root.get('schema')!r}")
    try:
        frames = loads_capture_json(text, max_frames=max_frames)
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc
    return frames, root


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
        data = frame.data
        offset = 0
        n = len(data)
        while offset < n:
            stx = data[offset]
            if stx == MAVLINK_V2_STX:
                if offset + HEADER_LEN > n:
                    malformed_packets += 1
                    break
                payload_len = data[offset + 1]
                incompat_flags = data[offset + 2]
                if incompat_flags & ~MAVLINK_IFLAG_SIGNED:
                    malformed_packets += 1
                    break
                is_signed = bool(incompat_flags & MAVLINK_IFLAG_SIGNED)
                sig_len = SIGNATURE_LEN if is_signed else 0
                frame_len = HEADER_LEN + payload_len + CHECKSUM_LEN + sig_len
                if offset + frame_len > n:
                    malformed_packets += 1
                    break
                msgid = int.from_bytes(data[offset + 7 : offset + 10], "little")
                mavlink_v2_packets += 1
                if is_signed:
                    signed_packets += 1
                else:
                    unsigned_packets += 1
                if msgid in MESSAGE_NAMES:
                    known_counts[msgid] = known_counts.get(msgid, 0) + 1
                else:
                    unknown_counts[msgid] = unknown_counts.get(msgid, 0) + 1
                offset += frame_len
            elif stx == MAVLINK_V1_STX:
                if offset + MAVLINK_V1_HEADER_LEN > n:
                    malformed_packets += 1
                    break
                payload_len = data[offset + 1]
                frame_len = MAVLINK_V1_HEADER_LEN + payload_len + CHECKSUM_LEN
                if offset + frame_len > n:
                    malformed_packets += 1
                    break
                msgid = data[offset + 5]
                mavlink_v1_packets += 1
                unsigned_packets += 1
                if msgid in MESSAGE_NAMES:
                    known_counts[msgid] = known_counts.get(msgid, 0) + 1
                else:
                    unknown_counts[msgid] = unknown_counts.get(msgid, 0) + 1
                offset += frame_len
            else:
                malformed_packets += 1
                break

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
    signing_accept_unsigned: bool = False,
    guided_custom_mode: int | None = None,
    system_id: int = 1,
    component_id: int = 1,
    target_system: int = 1,
    target_component: int = 1,
    accept_system_id: int | None = None,
    accept_component_id: int | None = None,
    kill_channel: int | None = None,
    kill_threshold_us: int = KILL_THRESHOLD_US,
    stale_after_s: float = DEFAULT_STALE_AFTER_S,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
) -> dict[str, Any]:
    """Inspect a `follow-me-mavlink-capture/1` file and emit `follow-me-mavlink-inspect/1`."""
    if guided_custom_mode is not None:
        _check_int(guided_custom_mode, "guided_custom_mode", minimum=0)
    signing = _build_signing(
        signing_key_hex, signing_accept_unsigned=signing_accept_unsigned
    )
    frames, root = _load_capture_file(path, max_frames=max_frames)
    clean_meta, redacted_meta_geo_keys = _strip_forbidden_geo_keys(root["metadata"])
    assert isinstance(clean_meta, dict)

    wire_summary = _walk_wire_summary(frames)
    replay_transport = ReplayTransport(frames)
    adapter = _make_adapter(
        replay_transport,
        system_id=system_id,
        component_id=component_id,
        target_system=target_system,
        target_component=target_component,
        accept_system_id=accept_system_id,
        accept_component_id=accept_component_id,
        kill_channel=kill_channel,
        kill_threshold_us=kill_threshold_us,
        stale_after_s=stale_after_s,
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
    statustexts: list[dict[str, Any]] = []
    statustexts_truncated = False

    for frame in inbound_frames:
        if frame.t_s > replay_transport.now():
            replay_transport.advance_to(frame.t_s)
        prev_decoded = adapter.frames_decoded
        prev_reass = adapter.last_reassembled_status_text()
        prev_hud = adapter.vfr_hud()
        prev_ss = adapter.sys_status()
        prev_bs = adapter.battery_statuses()
        prev_ps = adapter.power_status()
        prev_vib = adapter.vibration()
        prev_att = adapter.attitude()
        prev_gps = adapter.gps_raw()
        prev_ekf = adapter.ekf_status()
        prev_fence = adapter.fence_status()

        decoded_alt_peek = None
        if len(frame.data) >= HEADER_LEN and frame.data[0] == MAVLINK_V2_STX:
            peek_msgid = int.from_bytes(frame.data[7:10], "little")
            if peek_msgid in (MSG_LOCAL_POSITION_NED, MSG_ALTITUDE):
                try:
                    decoded_alt_peek = decode_frame(
                        frame.data, signing=signing, commit_signature=False
                    )
                except MavlinkError:
                    decoded_alt_peek = None

        adapter.poll(max_datagrams=1)

        if adapter.frames_decoded <= prev_decoded:
            continue
        msgid = int.from_bytes(frame.data[7:10], "little")
        if msgid == MSG_HEARTBEAT:
            heartbeat_count += 1
        elif msgid == MSG_LOCAL_POSITION_NED:
            if decoded_alt_peek is not None and all(
                math.isfinite(decoded_alt_peek.fields[k]) for k in ("x", "y", "z")
            ):
                alt = adapter.altitude_m()
                if math.isfinite(alt):
                    alt_min, alt_max = _update_bounds(alt_min, alt_max, alt)
        elif msgid == MSG_ALTITUDE:
            if decoded_alt_peek is not None and (
                math.isfinite(decoded_alt_peek.fields["altitude_relative"])
                or math.isfinite(decoded_alt_peek.fields["altitude_local"])
            ):
                alt = adapter.altitude_m()
                if math.isfinite(alt):
                    alt_min, alt_max = _update_bounds(alt_min, alt_max, alt)
        elif msgid == MSG_VFR_HUD:
            hud = adapter.vfr_hud()
            if hud is not None and hud is not prev_hud:
                if math.isfinite(hud.groundspeed_mps):
                    gs_min, gs_max = _update_bounds(gs_min, gs_max, hud.groundspeed_mps)
                if math.isfinite(hud.airspeed_mps):
                    as_min, as_max = _update_bounds(as_min, as_max, hud.airspeed_mps)
        elif msgid == MSG_SYS_STATUS:
            ss = adapter.sys_status()
            if ss is not None and ss is not prev_ss:
                if ss.voltage_battery_v is not None and math.isfinite(ss.voltage_battery_v):
                    batt_v_min, batt_v_max = _update_bounds(
                        batt_v_min, batt_v_max, ss.voltage_battery_v
                    )
                if 0 <= ss.battery_remaining_pct <= 100:
                    batt_pct_min = (
                        ss.battery_remaining_pct
                        if batt_pct_min is None
                        else min(batt_pct_min, ss.battery_remaining_pct)
                    )
                    batt_pct_max = (
                        ss.battery_remaining_pct
                        if batt_pct_max is None
                        else max(batt_pct_max, ss.battery_remaining_pct)
                    )
        elif msgid == MSG_BATTERY_STATUS:
            for bid, bs in adapter.battery_statuses().items():
                if bs is prev_bs.get(bid):
                    continue
                if bs.pack_voltage_v is not None and math.isfinite(bs.pack_voltage_v):
                    batt_v_min, batt_v_max = _update_bounds(
                        batt_v_min, batt_v_max, bs.pack_voltage_v
                    )
                if bs.battery_remaining_pct is not None and 0 <= bs.battery_remaining_pct <= 100:
                    batt_pct_min = (
                        bs.battery_remaining_pct
                        if batt_pct_min is None
                        else min(batt_pct_min, bs.battery_remaining_pct)
                    )
                    batt_pct_max = (
                        bs.battery_remaining_pct
                        if batt_pct_max is None
                        else max(batt_pct_max, bs.battery_remaining_pct)
                    )
        elif msgid == MSG_POWER_STATUS:
            ps = adapter.power_status()
            if ps is not None and ps is not prev_ps and ps.vcc_v is not None and math.isfinite(ps.vcc_v):
                vcc_min, vcc_max = _update_bounds(vcc_min, vcc_max, ps.vcc_v)
        elif msgid == MSG_VIBRATION:
            vib = adapter.vibration()
            if vib is not None and vib is not prev_vib:
                val = vib.max_vibration_mps2
                if math.isfinite(val):
                    max_vib = _normalize_zero(val) if max_vib is None else max(max_vib, _normalize_zero(val))
        elif msgid == MSG_ATTITUDE:
            att = adapter.attitude()
            if att is not None and att is not prev_att:
                val = att.total_tilt_deg
                if math.isfinite(val):
                    max_tilt = _normalize_zero(val) if max_tilt is None else max(max_tilt, _normalize_zero(val))
        elif msgid == MSG_GPS_RAW_INT:
            gps = adapter.gps_raw()
            if gps is not None and gps is not prev_gps:
                if 0 <= gps.satellites_visible < 255:
                    min_sats = (
                        gps.satellites_visible
                        if min_sats is None
                        else min(min_sats, gps.satellites_visible)
                    )
                if gps.eph_m is not None and math.isfinite(gps.eph_m) and gps.eph_m > 0.0:
                    max_hdop = gps.eph_m if max_hdop is None else max(max_hdop, gps.eph_m)
                if math.isfinite(gps.h_acc_m) and gps.h_acc_m > 0.0:
                    max_h_acc = gps.h_acc_m if max_h_acc is None else max(max_h_acc, gps.h_acc_m)
        elif msgid == MSG_EKF_STATUS_REPORT:
            ekf = adapter.ekf_status()
            if ekf is not None and ekf is not prev_ekf:
                val = ekf.max_variance
                if math.isfinite(val):
                    max_ekf_var = (
                        _normalize_zero(val)
                        if max_ekf_var is None
                        else max(max_ekf_var, _normalize_zero(val))
                    )
                if not ekf.is_healthy:
                    ekf_unhealthy_samples += 1
        elif msgid == MSG_FENCE_STATUS:
            fs = adapter.fence_status()
            if fs is not None and fs is not prev_fence and fs.breach_status != 0:
                fence_breach_samples += 1
        elif msgid == MSG_STATUSTEXT:
            reass = adapter.last_reassembled_status_text()
            if reass is not None and reass is not prev_reass:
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
            guided_ready = bool(ap.armed and ((ap.base_mode & _MAV_MODE_FLAG_GUIDED_ENABLED) != 0))
        ap_dict = {
            "armed": ap.armed,
            "base_mode": ap.base_mode,
            "custom_mode": ap.custom_mode,
            "guided_ready": guided_ready,
            "system_status": ap.system_status,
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

    report: dict[str, Any] = {
        "schema": INSPECT_SCHEMA,
        "synthetic": bool(root["synthetic"]),
        "flight_ready": False,
        "capture_metadata": clean_meta,
        "wire_summary": wire_summary,
        "adapter_diagnostics": {
            "frames_decoded": adapter.frames_decoded,
            "frames_signed_verified": adapter.frames_signed_verified,
            "frames_filtered": adapter.frames_filtered,
            "framing_error_count": adapter.framing_error_count,
            "signature_error_count": adapter.signature_error_count,
            "unknown_msgid_count": adapter.unknown_msgid_count,
            "wire_seq_gap_count": adapter.wire_seq_gap_events,
            "wire_seq_gap_frames": adapter.wire_seq_gap_frames,
            "heartbeat_count": heartbeat_count,
            "autopilot_state": ap_dict,
        },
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
        },
        "privacy": {
            "contains_global_position_frames": bool(root["contains_global_position_frames"]),
            "stripped_global_position_frames": int(root["stripped_global_position_frames"]),
            "redacted_metadata_geo_keys": redacted_meta_geo_keys,
            "audit_output_geo_free": True,
        },
    }
    _assert_no_forbidden_geo_keys(report)
    return report


def strip_capture(
    input_path: Path | str,
    output_path: Path | str,
    *,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
) -> dict[str, Any]:
    """Strip global-position frames (IDs 24/33/242, v1+v2) and forbidden geo metadata keys."""
    _validate_output_destination(output_path, label="stripped capture")
    frames, root = _load_capture_file(input_path, max_frames=max_frames)
    prior_stripped = int(root["stripped_global_position_frames"])
    synthetic_flag = bool(root["synthetic"])
    clean_meta, redacted_meta_geo_keys = _strip_forbidden_geo_keys(root["metadata"])
    assert isinstance(clean_meta, dict)

    exported = export_capture_dict(
        frames,
        synthetic=synthetic_flag,
        strip_global_position_frames=True,
        metadata=clean_meta,
    )
    if exported["contains_global_position_frames"] is not False:
        raise BlackboxError("stripped capture unexpectedly reports global position frames")
    stripped_now = int(exported["stripped_global_position_frames"])
    total_stripped = prior_stripped + stripped_now
    exported["stripped_global_position_frames"] = total_stripped
    _assert_no_forbidden_geo_keys(exported)

    stripped_json = _dumps_strict_json(exported)
    # Round-trip validate via strict parser before touching destination.
    try:
        reloaded = loads_capture_json(stripped_json, max_frames=max_frames)
    except ValueError as exc:
        raise BlackboxError(f"stripped capture failed round-trip validation: {exc}") from exc
    if len(reloaded) != exported["frame_count"]:
        raise BlackboxError("stripped capture round-trip frame count mismatch")

    _atomic_write_text(output_path, stripped_json, label="stripped capture")

    receipt: dict[str, Any] = {
        "schema": STRIP_SCHEMA,
        "synthetic": synthetic_flag,
        "flight_ready": False,
        "input_frames": len(frames),
        "output_frames": int(exported["frame_count"]),
        "stripped_frames": stripped_now,
        "stripped_total_including_prior": total_stripped,
        "redacted_metadata_geo_keys": redacted_meta_geo_keys,
        "contains_global_position_frames": False,
    }
    _assert_no_forbidden_geo_keys(receipt)
    return receipt


def _validate_audit_dict(
    obj: object,
    *,
    label: str = "audit",
    require_decisions: bool = False,
) -> dict[str, Any]:
    """Strictly validate a `follow-me-safety-audit/1` dict (fail-closed, zero geo keys)."""
    if not isinstance(obj, dict):
        raise BlackboxError(f"{label} root must be a JSON object")
    _assert_no_forbidden_geo_keys(obj, _path=label)
    keys = set(obj.keys())
    missing = _AUDIT_BASE_KEYS - keys
    extra = keys - (_AUDIT_BASE_KEYS | {"decisions"})
    if missing:
        raise BlackboxError(f"{label} missing keys: {sorted(missing)}")
    if extra:
        raise BlackboxError(f"{label} has unexpected keys: {sorted(extra)}")
    if obj["schema"] != SAFETY_AUDIT_SCHEMA:
        raise BlackboxError(f"{label} unsupported schema: {obj['schema']!r}")
    if not isinstance(obj["synthetic"], bool):
        raise BlackboxError(f"{label}.synthetic must be a bool")
    if obj["flight_ready"] is not False:
        raise BlackboxError(f"{label}.flight_ready must be false")
    if not isinstance(obj["record_decisions"], bool):
        raise BlackboxError(f"{label}.record_decisions must be a bool")
    max_log = _check_int(
        obj["max_decision_log"], f"{label}.max_decision_log", minimum=1, maximum=1_000_000
    )

    totals: dict[str, int] = {}
    for key in _AUDIT_TOTAL_KEYS:
        totals[key] = _check_int(obj[key], f"{label}.{key}", minimum=0)
    if obj["record_decisions"] is False and totals["total_decisions"] != 0:
        raise BlackboxError(f"{label} record_decisions=false contradicts total_decisions > 0")
    if totals["clamped_decisions"] + totals["passed_decisions"] != totals["total_decisions"]:
        raise BlackboxError(
            f"{label} clamped_decisions + passed_decisions != total_decisions"
        )
    if totals["retained_decisions"] + totals["dropped_decisions"] != totals["total_decisions"]:
        raise BlackboxError(
            f"{label} retained_decisions + dropped_decisions != total_decisions"
        )
    if totals["retained_decisions"] > max_log:
        raise BlackboxError(f"{label} retained_decisions exceeds max_decision_log")
    if totals["dropped_decisions"] > 0 and totals["retained_decisions"] != max_log:
        raise BlackboxError(
            f"{label} dropped_decisions > 0 requires retained_decisions == max_decision_log"
        )
    if totals["kill_latched_decisions"] > totals["clamped_decisions"]:
        raise BlackboxError(f"{label} kill_latched_decisions exceeds clamped_decisions")

    raw_reasons = obj["reason_counts"]
    if not isinstance(raw_reasons, dict):
        raise BlackboxError(f"{label}.reason_counts must be an object")
    for r_key, r_val in raw_reasons.items():
        if not isinstance(r_key, str) or not r_key:
            raise BlackboxError(f"{label}.reason_counts keys must be non-empty strings")
        _check_int(r_val, f"{label}.reason_counts[{r_key!r}]", minimum=0)

    esc = obj["escalation"]
    if not isinstance(esc, dict) or set(esc.keys()) != _AUDIT_ESCALATION_KEYS:
        raise BlackboxError(f"{label}.escalation has invalid keys")
    for bool_key in (
        "kill_latched",
        "rtl_requested",
        "land_requested",
        "escalation_confirmed",
        "escalation_exhausted",
    ):
        if not isinstance(esc[bool_key], bool):
            raise BlackboxError(f"{label}.escalation.{bool_key} must be a bool")
    if esc["kill_cause"] is not None and not isinstance(esc["kill_cause"], str):
        raise BlackboxError(f"{label}.escalation.kill_cause must be a string or null")
    _check_int(esc["escalation_attempts"], f"{label}.escalation.escalation_attempts", minimum=0)
    if esc["escalation_last_ack_result"] is not None:
        _check_int(
            esc["escalation_last_ack_result"],
            f"{label}.escalation.escalation_last_ack_result",
        )

    if "decisions" in obj:
        decs = obj["decisions"]
        if not isinstance(decs, list):
            raise BlackboxError(f"{label}.decisions must be a list")
        if len(decs) != totals["retained_decisions"]:
            raise BlackboxError(
                f"{label}.decisions length ({len(decs)}) != retained_decisions ({totals['retained_decisions']})"
            )
        prev_seq: int | None = None
        for idx, item in enumerate(decs):
            if not isinstance(item, dict) or set(item.keys()) != _AUDIT_DECISION_KEYS:
                raise BlackboxError(f"{label}.decisions[{idx}] has invalid keys")
            seq_val = _check_int(
                item["seq"],
                f"{label}.decisions[{idx}].seq",
                minimum=1,
                maximum=totals["total_decisions"],
            )
            if prev_seq is not None and seq_val <= prev_seq:
                raise BlackboxError(
                    f"{label}.decisions[{idx}].seq ({seq_val}) must be strictly increasing"
                )
            prev_seq = seq_val
            _check_optional_finite_float(
                item["timestamp_s"], f"{label}.decisions[{idx}].timestamp_s"
            )
            _check_optional_finite_float(
                item["altitude_m"], f"{label}.decisions[{idx}].altitude_m"
            )
            pose = item["pose_en_m"]
            if not isinstance(pose, dict) or set(pose.keys()) != _POSE_EN_KEYS:
                raise BlackboxError(f"{label}.decisions[{idx}].pose_en_m has invalid keys")
            for pk in _POSE_EN_KEYS:
                _check_optional_finite_float(
                    pose[pk], f"{label}.decisions[{idx}].pose_en_m.{pk}"
                )
            for cmd_key in ("raw_command", "safe_command"):
                cobj = item[cmd_key]
                if not isinstance(cobj, dict) or set(cobj.keys()) != _CMD_KEYS:
                    raise BlackboxError(
                        f"{label}.decisions[{idx}].{cmd_key} has invalid keys"
                    )
                for ck in _CMD_KEYS:
                    _check_optional_finite_float(
                        cobj[ck], f"{label}.decisions[{idx}].{cmd_key}.{ck}"
                    )
            if not isinstance(item["clamped"], bool):
                raise BlackboxError(f"{label}.decisions[{idx}].clamped must be a bool")
            if not isinstance(item["kill_latched"], bool):
                raise BlackboxError(f"{label}.decisions[{idx}].kill_latched must be a bool")
            reasons = item["reasons"]
            if not isinstance(reasons, list) or not all(
                isinstance(r, str) and bool(r) for r in reasons
            ):
                raise BlackboxError(
                    f"{label}.decisions[{idx}].reasons must be a list of non-empty strings"
                )
    elif require_decisions:
        raise BlackboxError(f"{label} must include non-empty 'decisions' for schedule replay")

    return obj


def _load_schedule_file(path: Path | str) -> list[tuple[float, Command]]:
    """Load and validate a command schedule from either `follow-me-safety-audit/1` or step-list JSON."""
    text = _read_bounded_text(path, max_bytes=MAX_SCHEDULE_BYTES, label="schedule file")
    obj = _loads_strict_json(text, label="schedule")

    steps: list[tuple[float, Command]] = []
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
            steps.append((t_s, Command(yaw=vals["yaw"], forward=vals["forward"], climb=vals["climb"])))
        return steps

    if isinstance(obj, list):
        if not obj:
            raise BlackboxError("schedule list must be non-empty")
        if len(obj) > MAX_SCHEDULE_STEPS:
            raise BlackboxError(
                f"schedule step count {len(obj)} exceeds cap {MAX_SCHEDULE_STEPS}"
            )
        for idx, item in enumerate(obj):
            if not isinstance(item, dict) or set(item.keys()) != _STEP_SCHEDULE_KEYS:
                raise BlackboxError(
                    f"schedule[{idx}] must be an object with exact keys t_s, yaw, forward, climb"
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
            steps.append((t_s, Command(yaw=yaw, forward=forward, climb=climb)))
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
) -> list[tuple[float, Command]]:
    hz = _check_finite_float(
        sample_hz, "sample_hz", minimum=MIN_SAMPLE_HZ, maximum=MAX_SAMPLE_HZ
    )
    yaw = _check_finite_float(probe_yaw, "probe_yaw", minimum=-1.0, maximum=1.0)
    forward = _check_finite_float(probe_forward, "probe_forward", minimum=-1.0, maximum=1.0)
    climb = _check_finite_float(probe_climb, "probe_climb", minimum=-1.0, maximum=1.0)
    cmd = Command(yaw=yaw, forward=forward, climb=climb)

    inbound = [f for f in frames if f.direction == "in"]
    if inbound:
        start_t = inbound[0].t_s
        end_t = inbound[-1].t_s
    elif frames:
        start_t = frames[0].t_s
        end_t = frames[-1].t_s
    else:
        return [(0.0, cmd)]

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
    out: list[tuple[float, Command]] = []
    prev_t = start_t
    for k in range(step_count):
        t_s = start_t + k * dt
        if t_s > end_t:
            t_s = end_t
        if t_s < prev_t:
            t_s = prev_t
        prev_t = t_s
        out.append((_normalize_zero(t_s), cmd))
    return out


def evaluate_capture(
    path: Path | str,
    *,
    schedule_path: Path | str | None = None,
    sample_hz: float | None = None,
    probe_yaw: float | None = None,
    probe_forward: float | None = None,
    probe_climb: float | None = None,
    max_radius_m: float = 100.0,
    min_altitude_m: float = 1.5,
    max_altitude_m: float = 30.0,
    home_east_m: float = 0.0,
    home_north_m: float = 0.0,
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
    signing_accept_unsigned: bool = False,
    include_decisions: bool = False,
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    output_path: Path | str | None = None,
) -> dict[str, Any]:
    """Deterministically replay a capture through `ReplayTransport -> MavlinkAdapter -> SafetySupervisor`."""
    if not isinstance(include_decisions, bool):
        raise BlackboxError("include_decisions must be a bool")
    if output_path is not None:
        _validate_output_destination(output_path, label="safety audit")
    if schedule_path is not None and any(
        val is not None for val in (sample_hz, probe_yaw, probe_forward, probe_climb)
    ):
        raise BlackboxError("--schedule cannot be combined with --sample-hz or --probe-*")

    signing = _build_signing(
        signing_key_hex, signing_accept_unsigned=signing_accept_unsigned
    )

    try:
        envelope = SafetyEnvelope(
            max_radius_m=max_radius_m,
            min_altitude_m=min_altitude_m,
            max_altitude_m=max_altitude_m,
            home_en=(home_east_m, home_north_m),
        )
        supervisor = SafetySupervisor(
            envelope,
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
            record_decisions=True,
            max_decision_log=max_decision_log,
        )
    except ValueError as exc:
        raise BlackboxError(str(exc)) from exc

    frames, _root = _load_capture_file(path, max_frames=max_frames)
    if schedule_path is not None:
        schedule = _load_schedule_file(schedule_path)
    else:
        schedule = _build_probe_schedule(
            frames,
            sample_hz=DEFAULT_SAMPLE_HZ if sample_hz is None else sample_hz,
            probe_yaw=0.0 if probe_yaw is None else probe_yaw,
            probe_forward=0.5 if probe_forward is None else probe_forward,
            probe_climb=0.0 if probe_climb is None else probe_climb,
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

    for step_t, cmd in schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        supervisor.step_adapter(replay_adapter, cmd, now=replay_transport.now())

    audit = supervisor.audit_summary(include_decisions=include_decisions)
    _assert_no_forbidden_geo_keys(audit)
    if output_path is not None:
        _atomic_write_text(output_path, _dumps_strict_json(audit), label="safety audit")
    return audit


def _decision_snapshot(dec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "seq": dec["seq"],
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
    """Compare two validated `follow-me-safety-audit/1` objects with exact antisymmetry."""
    tol = _check_finite_float(float_tol, "float_tol", minimum=0.0)
    max_div = _check_int(
        max_divergences, "max_divergences", minimum=1, maximum=MAX_DIVERGENCES_CAP
    )
    if not isinstance(audit_a, Mapping):
        raise BlackboxError("audit_a root must be a JSON object")
    if not isinstance(audit_b, Mapping):
        raise BlackboxError("audit_b root must be a JSON object")
    a = _validate_audit_dict(dict(audit_a), label="audit_a")
    b = _validate_audit_dict(dict(audit_b), label="audit_b")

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
        all(entry["delta"] == 0 for entry in totals_delta.values())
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
        "totals_delta": totals_delta,
        "reason_count_deltas": reason_count_deltas,
        "added_reasons": added_reasons,
        "removed_reasons": removed_reasons,
        "escalation_changes": escalation_changes,
        "decision_comparison": decision_comparison,
    }
    _assert_no_forbidden_geo_keys(result)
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


def _format_inspect_text(report: Mapping[str, Any]) -> str:
    ws = report["wire_summary"]
    diag = report["adapter_diagnostics"]
    priv = report["privacy"]
    lines = [
        f"schema={report['schema']} synthetic={report['synthetic']} flight_ready={report['flight_ready']}",
        (
            f"frames={ws['frame_count']} (in={ws['inbound_count']}, out={ws['outbound_count']}) "
            f"duration_s={ws['duration_s']:.3f} v2={ws['mavlink_v2_packets']} "
            f"v1={ws['mavlink_v1_packets']} signed={ws['signed_packets']} "
            f"malformed={ws['malformed_packets']}"
        ),
        (
            f"decoded={diag['frames_decoded']} heartbeats={diag['heartbeat_count']} "
            f"framing_errors={diag['framing_error_count']} "
            f"signature_errors={diag['signature_error_count']} "
            f"unknown_msgids={diag['unknown_msgid_count']} "
            f"wire_seq_gaps={diag['wire_seq_gap_count']}"
        ),
        (
            f"params={len(report['parameters'])} statustexts={len(report['statustexts'])} "
            f"(truncated={report['statustexts_truncated']})"
        ),
        (
            f"privacy: contains_global={priv['contains_global_position_frames']} "
            f"stripped_global={priv['stripped_global_position_frames']} "
            f"audit_output_geo_free={priv['audit_output_geo_free']}"
        ),
    ]
    return "\n".join(lines) + "\n"


def _format_strip_text(receipt: Mapping[str, Any]) -> str:
    return (
        f"schema={receipt['schema']} flight_ready={receipt['flight_ready']} "
        f"input_frames={receipt['input_frames']} output_frames={receipt['output_frames']} "
        f"stripped_frames={receipt['stripped_frames']} "
        f"stripped_total={receipt['stripped_total_including_prior']} "
        f"contains_global={receipt['contains_global_position_frames']}\n"
    )


def _format_evaluate_text(audit: Mapping[str, Any]) -> str:
    esc = audit["escalation"]
    return (
        f"schema={audit['schema']} flight_ready={audit['flight_ready']} "
        f"total={audit['total_decisions']} passed={audit['passed_decisions']} "
        f"clamped={audit['clamped_decisions']} kill_latched={audit['kill_latched_decisions']} "
        f"reasons={audit['reason_counts']} "
        f"rtl={esc['rtl_requested']} land={esc['land_requested']}\n"
    )


def _format_diff_text(diff: Mapping[str, Any]) -> str:
    dc = diff["decision_comparison"]
    td = diff["totals_delta"]
    lines = [
        f"schema={diff['schema']} flight_ready={diff['flight_ready']} identical={diff['identical']}",
        (
            f"totals_delta: total={td['total_decisions']['delta']:+d} "
            f"passed={td['passed_decisions']['delta']:+d} "
            f"clamped={td['clamped_decisions']['delta']:+d} "
            f"kill_latched={td['kill_latched_decisions']['delta']:+d}"
        ),
        (
            f"reasons: added={diff['added_reasons']} removed={diff['removed_reasons']} "
            f"escalation_changes={sorted(diff['escalation_changes'].keys())}"
        ),
        (
            f"decisions ({dc['status']}): compared={dc['compared_steps']} "
            f"matching={dc['matching_steps']} divergent={dc['divergent_steps']}"
        ),
    ]
    return "\n".join(lines) + "\n"


def _bind_numeric_option_values(argv: list[str]) -> list[str]:
    """Bind `--flag -val` into `--flag=-val` for numeric options so negative values parse cleanly."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--":
            out.extend(argv[i:])
            break
        if token in _NUMERIC_FLAGS and i + 1 < len(argv):
            nxt = argv[i + 1]
            if nxt.startswith("-") and not nxt.startswith("--") and nxt not in ("-h", "-"):
                out.append(f"{token}={nxt}")
                i += 2
                continue
        out.append(token)
        i += 1
    return out


def _add_adapter_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--system-id", type=int, default=1)
    parser.add_argument("--component-id", type=int, default=1)
    parser.add_argument("--target-system", type=int, default=1)
    parser.add_argument("--target-component", type=int, default=1)
    parser.add_argument("--accept-system-id", type=int, default=None)
    parser.add_argument("--accept-component-id", type=int, default=None)
    parser.add_argument("--kill-channel", type=int, default=None)
    parser.add_argument("--kill-threshold-us", type=int, default=KILL_THRESHOLD_US)
    parser.add_argument("--stale-after-s", type=float, default=DEFAULT_STALE_AFTER_S)


def _add_signing_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--signing-key-hex",
        default=None,
        help="64-hex-char (32-byte) MAVLink 2 SHA-256-48 signing key",
    )
    parser.add_argument(
        "--signing-accept-unsigned",
        action="store_true",
        help="allow unsigned frames alongside --signing-key-hex",
    )


def build_parser() -> _BlackboxParser:
    parser = _BlackboxParser(
        prog="python3 -m follow_me.blackbox",
        description=(
            "Offline pure-stdlib MAVLink 2 black-box capture inspector, privacy stripper, "
            "counterfactual SafetySupervisor evaluator, and safety-audit differ "
            "(synthetic / pre-flight only; flight_ready=false)."
        ),
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # inspect
    p_inspect = sub.add_parser(
        "inspect",
        help="Inspect a follow-me-mavlink-capture/1 file without emitting lat/lon keys.",
        allow_abbrev=False,
    )
    p_inspect.add_argument("capture", help="Path to follow-me-mavlink-capture/1 JSON file")
    _add_signing_args(p_inspect)
    _add_adapter_args(p_inspect)
    p_inspect.add_argument("--guided-custom-mode", type=int, default=None)
    p_inspect.add_argument("--max-frames", type=int, default=DEFAULT_MAX_CAPTURED_FRAMES)
    p_inspect.add_argument("--json", action="store_true", dest="as_json")

    # strip
    p_strip = sub.add_parser(
        "strip",
        help="Strip global-position frames (IDs 24/33/242, v1+v2) and write atomically.",
        allow_abbrev=False,
    )
    p_strip.add_argument("capture", help="Path to input follow-me-mavlink-capture/1 JSON file")
    p_strip.add_argument(
        "--output", required=True, help="Destination path for privacy-stripped capture JSON"
    )
    p_strip.add_argument("--max-frames", type=int, default=DEFAULT_MAX_CAPTURED_FRAMES)
    p_strip.add_argument("--json", action="store_true", dest="as_json")

    # evaluate
    p_eval = sub.add_parser(
        "evaluate",
        help="Replay a capture offline through ReplayTransport -> MavlinkAdapter -> SafetySupervisor.",
        allow_abbrev=False,
    )
    p_eval.add_argument("capture", help="Path to follow-me-mavlink-capture/1 JSON file")
    p_eval.add_argument(
        "--schedule",
        default=None,
        help="Path to follow-me-safety-audit/1 (with decisions) or step-list schedule JSON",
    )
    p_eval.add_argument("--sample-hz", type=float, default=None)
    p_eval.add_argument("--probe-yaw", type=float, default=None)
    p_eval.add_argument("--probe-forward", type=float, default=None)
    p_eval.add_argument("--probe-climb", type=float, default=None)

    # SafetyEnvelope & adapter kinematics
    p_eval.add_argument("--max-radius-m", type=float, default=100.0)
    p_eval.add_argument("--min-altitude-m", type=float, default=1.5)
    p_eval.add_argument("--max-altitude-m", type=float, default=30.0)
    p_eval.add_argument("--home-east-m", type=float, default=0.0)
    p_eval.add_argument("--home-north-m", type=float, default=0.0)
    p_eval.add_argument("--lookahead-m", type=float, default=0.5)
    p_eval.add_argument("--hover-speed-mps", type=float, default=DEFAULT_HOVER_SPEED_MPS)
    p_eval.add_argument("--climb-speed-mps", type=float, default=DEFAULT_CLIMB_SPEED_MPS)
    p_eval.add_argument("--yaw-rate-dps", type=float, default=DEFAULT_YAW_RATE_DPS)
    _add_adapter_args(p_eval)

    # SafetySupervisor opt-in gates
    p_eval.add_argument("--suppress-non-guided", action="store_true")
    p_eval.add_argument("--guided-custom-mode", type=int, default=None)
    p_eval.add_argument("--require-gps-3d-fix", action="store_true")
    p_eval.add_argument("--escalate-on-gps-loss", action="store_true")
    p_eval.add_argument("--min-gps-satellites", type=int, default=None)
    p_eval.add_argument("--max-gps-hdop", type=float, default=None)
    p_eval.add_argument("--max-gps-h-acc-m", type=float, default=None)
    p_eval.add_argument("--min-board-voltage-v", type=float, default=None)
    p_eval.add_argument("--min-battery-voltage-v", type=float, default=None)
    p_eval.add_argument("--require-battery-ok", action="store_true")
    p_eval.add_argument("--min-battery-remaining-pct", type=int, default=None)
    p_eval.add_argument("--require-ekf-healthy", action="store_true")
    p_eval.add_argument("--max-ekf-variance", type=float, default=None)
    p_eval.add_argument("--escalate-on-ekf-unhealthy", action="store_true")
    p_eval.add_argument("--max-vibration-mps2", type=float, default=None)
    p_eval.add_argument("--max-tilt-deg", type=float, default=None)
    p_eval.add_argument("--min-obstacle-distance-m", type=float, default=None)
    p_eval.add_argument("--min-ground-clearance-m", type=float, default=None)
    p_eval.add_argument("--suppress-on-fence-breach", action="store_true")
    p_eval.add_argument("--escalate-return-home", action="store_true")
    p_eval.add_argument("--escalate-action", choices=("rtl", "land"), default="rtl")
    p_eval.add_argument("--escalation-retry-interval-s", type=float, default=None)
    p_eval.add_argument("--escalation-max-attempts", type=int, default=1)
    p_eval.add_argument("--rtl-custom-mode", type=int, default=None)
    p_eval.add_argument("--land-custom-mode", type=int, default=None)
    p_eval.add_argument("--max-decision-log", type=int, default=DEFAULT_MAX_DECISION_LOG)

    _add_signing_args(p_eval)
    p_eval.add_argument("--include-decisions", action="store_true")
    p_eval.add_argument("--max-frames", type=int, default=DEFAULT_MAX_CAPTURED_FRAMES)
    p_eval.add_argument("--output", default=None)
    p_eval.add_argument("--json", action="store_true", dest="as_json")

    # diff
    p_diff = sub.add_parser(
        "diff",
        help="Diff two follow-me-safety-audit/1 JSON files with exact antisymmetry.",
        allow_abbrev=False,
    )
    p_diff.add_argument("audit_a", help="Baseline follow-me-safety-audit/1 JSON file")
    p_diff.add_argument("audit_b", help="Comparison follow-me-safety-audit/1 JSON file")
    p_diff.add_argument("--float-tol", type=float, default=DEFAULT_FLOAT_TOL)
    p_diff.add_argument("--max-divergences", type=int, default=DEFAULT_MAX_DIVERGENCES)
    p_diff.add_argument("--json", action="store_true", dest="as_json")
    p_diff.add_argument("--fail-on-diff", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        ns = parser.parse_args(_bind_numeric_option_values(raw_argv))
    except _CliExit as exc:
        return exc.status

    try:
        if ns.subcommand == "inspect":
            report = inspect_capture(
                ns.capture,
                signing_key_hex=ns.signing_key_hex,
                signing_accept_unsigned=ns.signing_accept_unsigned,
                guided_custom_mode=ns.guided_custom_mode,
                system_id=ns.system_id,
                component_id=ns.component_id,
                target_system=ns.target_system,
                target_component=ns.target_component,
                accept_system_id=ns.accept_system_id,
                accept_component_id=ns.accept_component_id,
                kill_channel=ns.kill_channel,
                kill_threshold_us=ns.kill_threshold_us,
                stale_after_s=ns.stale_after_s,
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
            audit = evaluate_capture(
                ns.capture,
                schedule_path=ns.schedule,
                sample_hz=ns.sample_hz,
                probe_yaw=ns.probe_yaw,
                probe_forward=ns.probe_forward,
                probe_climb=ns.probe_climb,
                max_radius_m=ns.max_radius_m,
                min_altitude_m=ns.min_altitude_m,
                max_altitude_m=ns.max_altitude_m,
                home_east_m=ns.home_east_m,
                home_north_m=ns.home_north_m,
                lookahead_m=ns.lookahead_m,
                hover_speed_mps=ns.hover_speed_mps,
                climb_speed_mps=ns.climb_speed_mps,
                yaw_rate_dps=ns.yaw_rate_dps,
                stale_after_s=ns.stale_after_s,
                system_id=ns.system_id,
                component_id=ns.component_id,
                target_system=ns.target_system,
                target_component=ns.target_component,
                accept_system_id=ns.accept_system_id,
                accept_component_id=ns.accept_component_id,
                kill_channel=ns.kill_channel,
                kill_threshold_us=ns.kill_threshold_us,
                suppress_non_guided=ns.suppress_non_guided,
                guided_custom_mode=ns.guided_custom_mode,
                require_gps_3d_fix=ns.require_gps_3d_fix,
                escalate_on_gps_loss=ns.escalate_on_gps_loss,
                min_gps_satellites=ns.min_gps_satellites,
                max_gps_hdop=ns.max_gps_hdop,
                max_gps_h_acc_m=ns.max_gps_h_acc_m,
                min_board_voltage_v=ns.min_board_voltage_v,
                min_battery_voltage_v=ns.min_battery_voltage_v,
                require_battery_ok=ns.require_battery_ok,
                min_battery_remaining_pct=ns.min_battery_remaining_pct,
                require_ekf_healthy=ns.require_ekf_healthy,
                max_ekf_variance=ns.max_ekf_variance,
                escalate_on_ekf_unhealthy=ns.escalate_on_ekf_unhealthy,
                max_vibration_mps2=ns.max_vibration_mps2,
                max_tilt_deg=ns.max_tilt_deg,
                min_obstacle_distance_m=ns.min_obstacle_distance_m,
                min_ground_clearance_m=ns.min_ground_clearance_m,
                suppress_on_fence_breach=ns.suppress_on_fence_breach,
                escalate_return_home=ns.escalate_return_home,
                escalate_action=ns.escalate_action,
                escalation_retry_interval_s=ns.escalation_retry_interval_s,
                escalation_max_attempts=ns.escalation_max_attempts,
                rtl_custom_mode=ns.rtl_custom_mode,
                land_custom_mode=ns.land_custom_mode,
                max_decision_log=ns.max_decision_log,
                signing_key_hex=ns.signing_key_hex,
                signing_accept_unsigned=ns.signing_accept_unsigned,
                include_decisions=ns.include_decisions,
                max_frames=ns.max_frames,
                output_path=ns.output,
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
    except (BlackboxError, MavlinkError, ValueError, OSError, UnicodeError) as exc:
        sys.stderr.write(f"blackbox: error: {exc}\n")
        return 2

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

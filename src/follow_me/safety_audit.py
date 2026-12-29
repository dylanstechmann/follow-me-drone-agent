"""Local-only safety-audit (`follow-me-safety-audit/1`) dataclasses and validator.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Pure-stdlib module of the acyclic 4-module `safety_supervisor` stack
(`safety_geometry` -> `safety_audit` -> `safety_supervisor`).
Imports only stdlib, `follow_me.controller.Command`, and `follow_me.safety_geometry`;
zero `sitl_*`, `council`, or `sim` imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from follow_me.controller import Command
from follow_me.safety_geometry import _is_finite_number, _sanitize_finite

__all__ = (
    "DEFAULT_MAX_DECISION_LOG",
    "FLIGHT_READY",
    "SAFETY_AUDIT_SCHEMA",
    "SYNTHETIC_PRE_SITL",
    "SafeCommand",
    "SafetyDecisionRecord",
    "validate_safety_audit",
)

# Retained legacy name; the module is SITL-exercised but pre-flight only.
SYNTHETIC_PRE_SITL: Final[bool] = True
FLIGHT_READY: Final[bool] = False
SAFETY_AUDIT_SCHEMA: Final[str] = "follow-me-safety-audit/1"
DEFAULT_MAX_DECISION_LOG: Final[int] = 10_000
_MAX_AUDIT_JSON_DEPTH: Final[int] = 256
_FORBIDDEN_GEO_KEYS: Final[frozenset[str]] = frozenset(
    {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
)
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


@dataclass(frozen=True)
class SafeCommand:
    """Filtered command returned by SafetySupervisor.filter()."""

    command: Command
    clamped: bool
    kill_latched: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class SafetyDecisionRecord:
    """One recorded SafetySupervisor.filter() decision (local EN & normalized commands only).

    Never records raw global latitude/longitude coordinates; non-finite input fields are
    sanitized to `None` so `to_dict()` always serializes under `json.dumps(..., allow_nan=False)`.
    """

    seq: int
    timestamp_s: float | None
    pose_east_m: float | None
    pose_north_m: float | None
    heading_deg: float | None
    altitude_m: float | None
    raw_yaw: float | None
    raw_forward: float | None
    raw_climb: float | None
    safe_yaw: float
    safe_forward: float
    safe_climb: float
    clamped: bool
    kill_latched: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize to a plain JSON-safe dict with strictly local EN coordinates (zero lat/lon)."""
        return {
            "seq": self.seq,
            "timestamp_s": _sanitize_finite(self.timestamp_s),
            "pose_en_m": {
                "east_m": _sanitize_finite(self.pose_east_m),
                "north_m": _sanitize_finite(self.pose_north_m),
                "heading_deg": _sanitize_finite(self.heading_deg),
            },
            "altitude_m": _sanitize_finite(self.altitude_m),
            "raw_command": {
                "yaw": _sanitize_finite(self.raw_yaw),
                "forward": _sanitize_finite(self.raw_forward),
                "climb": _sanitize_finite(self.raw_climb),
            },
            "safe_command": {
                "yaw": _sanitize_finite(self.safe_yaw),
                "forward": _sanitize_finite(self.safe_forward),
                "climb": _sanitize_finite(self.safe_climb),
            },
            "clamped": self.clamped,
            "kill_latched": self.kill_latched,
            "reasons": list(self.reasons),
        }


def _escape_audit_key(seg: object) -> str:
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


def _check_audit_int(
    value: object,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return value


def _check_audit_optional_finite(value: object, name: str) -> None:
    if value is None:
        return
    if not _is_finite_number(value):
        raise ValueError(f"{name} must be a finite number or null")


def _format_audit_geo_path(node: tuple[object, str, object] | None) -> str:
    parts: list[str] = []
    cur = node
    while cur is not None:
        parent, sep, seg = cur
        escaped = _escape_audit_key(seg)
        if sep == "[":
            parts.append(f"[{escaped}]")
        elif sep:
            parts.append(f"{sep}{escaped}")
        else:
            parts.append(escaped)
        cur = parent  # type: ignore[assignment]
    parts.reverse()
    return "".join(parts)


def _assert_audit_no_geo_keys(payload: object, root_label: str) -> None:
    if not isinstance(payload, (Mapping, list, tuple)):
        return
    stack: list[tuple[object, tuple[object, str, object], int]] = [
        (payload, (None, "", root_label), 0)
    ]
    while stack:
        current, node, depth = stack.pop()
        if depth > _MAX_AUDIT_JSON_DEPTH:
            raise ValueError("JSON nesting depth exceeds limit")
        if isinstance(current, Mapping):
            child_depth = depth + 1
            for key, value in current.items():
                if isinstance(key, str) and key.lower() in _FORBIDDEN_GEO_KEYS:
                    full_path = _format_audit_geo_path((node, ".", key))
                    raise ValueError(
                        f"forbidden geographic key {_escape_audit_key(key)!r} detected at {full_path}"
                    )
                if child_depth > _MAX_AUDIT_JSON_DEPTH:
                    raise ValueError("JSON nesting depth exceeds limit")
                if isinstance(value, (Mapping, list, tuple)):
                    stack.append((value, (node, ".", key), child_depth))
        elif isinstance(current, (list, tuple)):
            child_depth = depth + 1
            for idx, item in enumerate(current):
                if child_depth > _MAX_AUDIT_JSON_DEPTH:
                    raise ValueError("JSON nesting depth exceeds limit")
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, (node, "[", idx), child_depth))


def validate_safety_audit(
    obj: object,
    *,
    label: str = "audit",
    require_decisions: bool = False,
) -> dict[str, object]:
    """Single authoritative validator for `follow-me-safety-audit/1` objects.

    Enforces exact schema, `flight_ready is False`, non-bool non-negative integer
    count and ring-buffer invariants, escalation schema, strictly increasing
    `decisions[i].seq`, finite/null floats, and recursive zero `lat`/`lon` keys.
    Raises `ValueError` on any violation.
    """
    if not isinstance(require_decisions, bool):
        raise ValueError("require_decisions must be a bool")
    if not isinstance(obj, dict):
        raise ValueError(f"{label} root must be a JSON object")
    _assert_audit_no_geo_keys(obj, label)
    keys = set(obj.keys())
    missing = _AUDIT_BASE_KEYS - keys
    extra = keys - (_AUDIT_BASE_KEYS | {"decisions"})
    if missing:
        raise ValueError(f"{label} missing keys: {sorted(missing)}")
    if extra:
        raise ValueError(f"{label} has unexpected keys: {sorted(extra)}")
    if obj["schema"] != SAFETY_AUDIT_SCHEMA:
        raise ValueError(f"{label} unsupported schema: {obj['schema']!r}")
    if not isinstance(obj["synthetic"], bool):
        raise ValueError(f"{label}.synthetic must be a bool")
    if obj["flight_ready"] is not False:
        raise ValueError(f"{label}.flight_ready must be false")
    if not isinstance(obj["record_decisions"], bool):
        raise ValueError(f"{label}.record_decisions must be a bool")
    max_log = _check_audit_int(
        obj["max_decision_log"], f"{label}.max_decision_log", minimum=1, maximum=1_000_000
    )

    totals: dict[str, int] = {}
    for key in _AUDIT_TOTAL_KEYS:
        totals[key] = _check_audit_int(obj[key], f"{label}.{key}", minimum=0)
    if obj["record_decisions"] is False and totals["total_decisions"] != 0:
        raise ValueError(f"{label} record_decisions=false contradicts total_decisions > 0")
    if totals["clamped_decisions"] + totals["passed_decisions"] != totals["total_decisions"]:
        raise ValueError(f"{label} clamped_decisions + passed_decisions != total_decisions")
    if totals["retained_decisions"] + totals["dropped_decisions"] != totals["total_decisions"]:
        raise ValueError(f"{label} retained_decisions + dropped_decisions != total_decisions")
    if totals["retained_decisions"] > max_log:
        raise ValueError(f"{label} retained_decisions exceeds max_decision_log")
    if totals["dropped_decisions"] > 0 and totals["retained_decisions"] != max_log:
        raise ValueError(
            f"{label} dropped_decisions > 0 requires retained_decisions == max_decision_log"
        )
    if totals["kill_latched_decisions"] > totals["clamped_decisions"]:
        raise ValueError(f"{label} kill_latched_decisions exceeds clamped_decisions")

    raw_reasons = obj["reason_counts"]
    if not isinstance(raw_reasons, dict):
        raise ValueError(f"{label}.reason_counts must be an object")
    for r_key, r_val in raw_reasons.items():
        if not isinstance(r_key, str) or not r_key:
            raise ValueError(f"{label}.reason_counts keys must be non-empty strings")
        _check_audit_int(r_val, f"{label}.reason_counts[{r_key!r}]", minimum=0)

    esc = obj["escalation"]
    if not isinstance(esc, dict) or set(esc.keys()) != _AUDIT_ESCALATION_KEYS:
        raise ValueError(f"{label}.escalation has invalid keys")
    for bool_key in (
        "kill_latched",
        "rtl_requested",
        "land_requested",
        "escalation_confirmed",
        "escalation_exhausted",
    ):
        if not isinstance(esc[bool_key], bool):
            raise ValueError(f"{label}.escalation.{bool_key} must be a bool")
    if esc["kill_cause"] is not None and not isinstance(esc["kill_cause"], str):
        raise ValueError(f"{label}.escalation.kill_cause must be a string or null")
    _check_audit_int(esc["escalation_attempts"], f"{label}.escalation.escalation_attempts", minimum=0)
    if esc["escalation_last_ack_result"] is not None:
        _check_audit_int(
            esc["escalation_last_ack_result"],
            f"{label}.escalation.escalation_last_ack_result",
        )

    if "decisions" in obj:
        decs = obj["decisions"]
        if not isinstance(decs, list):
            raise ValueError(f"{label}.decisions must be a list")
        if len(decs) != totals["retained_decisions"]:
            raise ValueError(
                f"{label}.decisions length ({len(decs)}) != retained_decisions ({totals['retained_decisions']})"
            )
        prev_seq: int | None = None
        for idx, item in enumerate(decs):
            if not isinstance(item, dict) or set(item.keys()) != _AUDIT_DECISION_KEYS:
                raise ValueError(f"{label}.decisions[{idx}] has invalid keys")
            seq_val = _check_audit_int(
                item["seq"],
                f"{label}.decisions[{idx}].seq",
                minimum=1,
                maximum=totals["total_decisions"],
            )
            if prev_seq is not None and seq_val <= prev_seq:
                raise ValueError(
                    f"{label}.decisions[{idx}].seq ({seq_val}) must be strictly increasing"
                )
            prev_seq = seq_val
            _check_audit_optional_finite(
                item["timestamp_s"], f"{label}.decisions[{idx}].timestamp_s"
            )
            _check_audit_optional_finite(
                item["altitude_m"], f"{label}.decisions[{idx}].altitude_m"
            )
            pose = item["pose_en_m"]
            if not isinstance(pose, dict) or set(pose.keys()) != _POSE_EN_KEYS:
                raise ValueError(f"{label}.decisions[{idx}].pose_en_m has invalid keys")
            for pk in _POSE_EN_KEYS:
                _check_audit_optional_finite(
                    pose[pk], f"{label}.decisions[{idx}].pose_en_m.{pk}"
                )
            for cmd_key in ("raw_command", "safe_command"):
                cobj = item[cmd_key]
                if not isinstance(cobj, dict) or set(cobj.keys()) != _CMD_KEYS:
                    raise ValueError(f"{label}.decisions[{idx}].{cmd_key} has invalid keys")
                for ck in _CMD_KEYS:
                    _check_audit_optional_finite(
                        cobj[ck], f"{label}.decisions[{idx}].{cmd_key}.{ck}"
                    )
            if not isinstance(item["clamped"], bool):
                raise ValueError(f"{label}.decisions[{idx}].clamped must be a bool")
            if not isinstance(item["kill_latched"], bool):
                raise ValueError(f"{label}.decisions[{idx}].kill_latched must be a bool")
            reasons = item["reasons"]
            if not isinstance(reasons, list) or not all(
                isinstance(r, str) and bool(r) for r in reasons
            ):
                raise ValueError(
                    f"{label}.decisions[{idx}].reasons must be a list of non-empty strings"
                )
    elif require_decisions:
        raise ValueError(f"{label} must include 'decisions'")

    return obj

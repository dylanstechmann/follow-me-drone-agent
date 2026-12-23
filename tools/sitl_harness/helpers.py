"""Shared STATUSTEXT predicates, geometry/fence upload helpers, and black-box export utilities."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from follow_me.blackbox import (
    MAX_CAPTURE_BYTES,
    assert_no_forbidden_geo_keys,
    assert_no_forbidden_privacy_keys,
    atomic_write_pairs,
    check_distinct_output_paths,
    filter_capture_frames_for_strip,
    validate_output_destination,
)
from follow_me.controller import Command
from follow_me.motion import Pose
from follow_me.sitl_bridge import (
    OBSTACLE_DISTANCE_BINS,
    OBSTACLE_DISTANCE_UNKNOWN_CM,
    dumps_capture_json,
    export_capture_dict,
    loads_capture_envelope,
)

from .config import (
    AUTOPILOT_COMPONENT,
    DYNAMIC_RTL_RIDER_RADIUS_M,
    DYNAMIC_RTL_TURN_DEG,
    DYNAMIC_RTL_TURN_DURATION_S,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
    MAV_FRAME_GLOBAL_INT,
    MAV_MISSION_ACCEPTED,
    MAV_MISSION_TYPE_FENCE,
)


def fence_status_fields(msg: object) -> dict[str, int]:
    """Normalize one FENCE_STATUS message into report-safe integers."""
    return {
        "breach_status": int(getattr(msg, "breach_status", 0)),
        "breach_count": int(getattr(msg, "breach_count", 0)),
        "breach_type": int(getattr(msg, "breach_type", 0)),
        "breach_time_ms": int(getattr(msg, "breach_time", 0)),
    }


def is_fence_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "fence" in lowered and "breach" in lowered and not is_fence_cleared_text(text)


def is_maxalt_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "max alt" in lowered and "breach" in lowered


def is_proximity_prearm_text(text: str) -> bool:
    lowered = text.lower()
    return "prx1" in lowered or "proximity" in lowered


def virtual_wall_obstacle_bins(
    pose: Pose,
    home_e: float,
    home_n: float,
    wall_heading_deg: float,
    wall_along_m: float,
    *,
    min_distance_cm: int = 20,
    max_distance_cm: int = 2500,
) -> tuple[list[int], float]:
    """Build 72-bin BODY_FRD OBSTACLE_DISTANCE distances (cm) for a vertical wall at `wall_along_m`.

    Returns `(distances_cm, perpendicular_distance_m)`.
    """
    wh = math.radians(wall_heading_deg)
    hx = math.sin(wh)
    hy = math.cos(wh)
    along = (pose.east - home_e) * hx + (pose.north - home_n) * hy
    perp_dist = wall_along_m - along
    bins = [OBSTACLE_DISTANCE_UNKNOWN_CM] * OBSTACLE_DISTANCE_BINS
    for idx in range(OBSTACLE_DISTANCE_BINS):
        ray_rad = math.radians(pose.heading_deg + idx * 5.0)
        cos_rel = math.sin(ray_rad) * hx + math.cos(ray_rad) * hy
        if cos_rel <= 0.15:
            continue
        if perp_dist <= 0.0:
            bins[idx] = min_distance_cm
            continue
        d_cm = int(round((perp_dist / cos_rel) * 100.0))
        if d_cm <= max_distance_cm:
            bins[idx] = max(min_distance_cm, d_cm)
    return bins, perp_dist


def is_ekf_failsafe_text(text: str) -> bool:
    lowered = text.lower()
    return "ekf failsafe" in lowered and "land" in lowered


def is_battery_low_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "is low" in lowered


def is_battery_critical_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "is critical" in lowered


def is_signing_armed_error_text(text: str) -> bool:
    lowered = text.lower()
    return "signing" in lowered and "armed" in lowered


def en_to_latlon(
    home_lat: float, home_lon: float, east_m: float, north_m: float
) -> tuple[float, float]:
    """Convert local (east_m, north_m) offsets around (home_lat, home_lon) to (lat, lon)."""
    dlat = north_m / 111320.0
    dlon = east_m / (111320.0 * math.cos(math.radians(home_lat)))
    return home_lat + dlat, home_lon + dlon


def is_polygon_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "polygon" in lowered and "breach" in lowered


def is_fence_cleared_text(text: str) -> bool:
    return "fence breach cleared" in text.lower()


def dynamic_rider_position(
    elapsed_s: float,
    home_e: float,
    home_n: float,
    base_heading_deg: float,
    *,
    radius_m: float = DYNAMIC_RTL_RIDER_RADIUS_M,
    turn_duration_s: float = DYNAMIC_RTL_TURN_DURATION_S,
    total_turn_deg: float = DYNAMIC_RTL_TURN_DEG,
) -> tuple[float, float, bool]:
    """Deterministic turning-then-stopping rider path centered inside the 30 m fence.

    Returns `(east_m, north_m, stopped)`.
    """
    t = max(0.0, float(elapsed_s))
    stopped = t >= turn_duration_s
    frac = 1.0 if stopped else t / turn_duration_s
    bearing_rad = math.radians(base_heading_deg + total_turn_deg * frac)
    east = home_e + radius_m * math.sin(bearing_rad)
    north = home_n + radius_m * math.cos(bearing_rad)
    return east, north, stopped


def upload_fence_polygons(
    master,
    polygons: list[tuple[int, list[tuple[float, float]]]],
    *,
    timeout: float = 15.0,
) -> tuple[bool, list[int], int | None, list[str]]:
    """Upload one or more MAV_MISSION_TYPE_FENCE polygons (inclusion/exclusion)."""
    if not polygons:
        raise ValueError("at least one fence polygon is required")
    items: list[tuple[int, float, float, float]] = []
    for cmd_id, vertices_latlon in polygons:
        if cmd_id not in (
            MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
            MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION,
        ):
            raise ValueError(f"unsupported fence polygon command {cmd_id}")
        if len(vertices_latlon) < 3:
            raise ValueError("each fence polygon requires at least 3 vertices")
        vcount = float(len(vertices_latlon))
        for lat, lon in vertices_latlon:
            items.append((cmd_id, vcount, lat, lon))
    count = len(items)
    master.mav.mission_count_send(
        master.target_system,
        master.target_component,
        count,
        MAV_MISSION_TYPE_FENCE,
    )
    requested: list[int] = []
    ack_type: int | None = None
    statustexts: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = master.recv_msg()
        if msg is None:
            time.sleep(0.01)
            continue
        kind = msg.get_type()
        if kind in ("MISSION_REQUEST_INT", "MISSION_REQUEST"):
            if not _is_autopilot_msg(msg, master.target_system):
                continue
            mtype = getattr(msg, "mission_type", None)
            if mtype is None or int(mtype) != MAV_MISSION_TYPE_FENCE:
                continue
            seq = int(msg.seq)
            if not 0 <= seq < count:
                continue
            requested.append(seq)
            cmd_id, vcount, lat, lon = items[seq]
            master.mav.mission_item_int_send(
                master.target_system,
                master.target_component,
                seq,
                MAV_FRAME_GLOBAL_INT,
                cmd_id,
                0,
                0,
                vcount,
                0.0,
                0.0,
                0.0,
                int(round(lat * 1e7)),
                int(round(lon * 1e7)),
                0.0,
                MAV_MISSION_TYPE_FENCE,
            )
        elif kind == "MISSION_ACK":
            if not _is_autopilot_msg(msg, master.target_system):
                continue
            mtype = getattr(msg, "mission_type", None)
            if mtype is None or int(mtype) != MAV_MISSION_TYPE_FENCE:
                continue
            ack_type = int(msg.type)
            break
        elif kind == "STATUSTEXT":
            if _is_autopilot_msg(msg, master.target_system):
                statustexts.append(str(getattr(msg, "text", "")))
    ok = ack_type == MAV_MISSION_ACCEPTED and set(requested) == set(range(count))
    return ok, requested, ack_type, statustexts


def upload_inclusion_polygon(
    master,
    vertices_latlon: list[tuple[float, float]],
    *,
    timeout: float = 15.0,
) -> tuple[bool, list[int], int | None, list[str]]:
    """Upload a MAV_MISSION_TYPE_FENCE inclusion polygon before checked arming."""
    if len(vertices_latlon) < 3:
        raise ValueError("inclusion polygon requires at least 3 vertices")
    return upload_fence_polygons(
        master,
        [(MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, vertices_latlon)],
        timeout=timeout,
    )


def angular_diff_deg(a: float, b: float) -> float:
    """Smallest absolute angular difference in degrees on [0, 180]."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def is_battery_prearm_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "minimum arming voltage" in lowered


def is_battery_failsafe_text(text: str) -> bool:
    lowered = text.lower()
    return "battery failsafe" in lowered


def is_disarming_text(text: str) -> bool:
    return "disarming motors" in text.lower()


def select_injection_frames(
    recent_frames: Iterable[tuple[int, int, int, bytes]],
    last_seq: int | None,
) -> tuple[bytes | None, bytes | None, list[tuple[int, bytes]]]:
    """Pick a duplicate and an older (1, 1) frame matching `last_seq` from all known frames."""
    captured = [
        (seq, datagram)
        for sysid, compid, seq, datagram in recent_frames
        if (sysid, compid) == (1, AUTOPILOT_COMPONENT)
    ]
    duplicate_frame = next(
        (datagram for seq, datagram in reversed(captured) if last_seq is not None and seq == last_seq),
        None,
    )
    older_frame = next(
        (
            datagram
            for seq, datagram in reversed(captured)
            if last_seq is not None and (seq - last_seq) % 256 > 128
        ),
        None,
    )
    return duplicate_frame, older_frame, captured


def _is_failsafe_text(marker: str, text: str) -> bool:
    lowered = text.lower()
    return marker in lowered and "cleared" not in lowered


def _is_prearm_text(marker: str, text: str) -> bool:
    lowered = text.lower()
    return marker + " on" in lowered


def _is_cleared_text(marker: str, text: str) -> bool:
    return marker + " cleared" in text.lower()


def _is_autopilot_msg(msg: object, target_system: int) -> bool:
    src_sys = getattr(msg, "get_srcSystem", None)
    src_comp = getattr(msg, "get_srcComponent", None)
    if callable(src_sys) and src_sys() != target_system:
        return False
    if callable(src_comp) and src_comp() != AUTOPILOT_COMPONENT:
        return False
    return True


def _drain_messages(master) -> list[object]:
    messages: list[object] = []
    while True:
        msg = master.recv_msg()
        if msg is None:
            return messages
        messages.append(msg)


def _collect_dict_keys(obj: object) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_collect_dict_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.update(_collect_dict_keys(item))
    return found


def build_exportable_live_audit(
    live_audit: Mapping[str, object],
    live_step_schedule: Sequence[tuple[float, Command]],
) -> dict[str, object]:
    """Return a JSON-safe copy of `live_audit` with capture-relative decision timestamps.

    Live `MavlinkAdapter` uses host `time.monotonic()` while `RecordingTransport`
    stores capture-relative `t_s >= 0`. Aligning exported `decisions[i].timestamp_s`
    to `live_step_schedule[i][0]` avoids leaking host uptime and guarantees exact
    offline replay parity via `follow_me.blackbox evaluate --schedule live-audit.json`.
    Fails closed if decisions are missing, truncated (`dropped_decisions != 0`),
    length-mismatched, or contain non-finite/negative/non-monotonic timestamps.
    """
    exported: dict[str, object] = json.loads(json.dumps(live_audit, allow_nan=False))
    if not isinstance(exported, dict):
        raise ValueError("live_audit must be a mapping")
    dropped = exported.get("dropped_decisions")
    if isinstance(dropped, bool) or not isinstance(dropped, int) or dropped != 0:
        raise ValueError("cannot align live_audit timestamps when dropped_decisions != 0")
    decisions = exported.get("decisions")
    if not isinstance(decisions, list):
        raise ValueError("live_audit must include a 'decisions' list")
    if len(decisions) != len(live_step_schedule):
        raise ValueError(
            f"live_audit decisions length ({len(decisions)}) != "
            f"live_step_schedule length ({len(live_step_schedule)})"
        )
    prev_t: float | None = None
    for idx, (dec, entry) in enumerate(zip(decisions, live_step_schedule)):
        if not isinstance(dec, dict):
            raise ValueError(f"live_audit decisions[{idx}] must be an object")
        step_t, _cmd = entry
        if isinstance(step_t, bool) or not isinstance(step_t, (int, float)):
            raise ValueError(f"live_step_schedule[{idx}] timestamp must be a finite number")
        try:
            t_val = float(step_t)
        except OverflowError as exc:
            raise ValueError(f"live_step_schedule[{idx}] timestamp overflows float") from exc
        if not math.isfinite(t_val) or t_val < 0.0:
            raise ValueError("capture step timestamp must be finite and non-negative")
        t_val = 0.0 if t_val == 0.0 else t_val
        if prev_t is not None and t_val < prev_t:
            raise ValueError(
                f"capture step timestamp {t_val} at index {idx} is earlier than previous {prev_t}"
            )
        prev_t = t_val
        dec["timestamp_s"] = t_val
    assert_no_forbidden_geo_keys(exported, _path="live_audit")
    return exported


def write_capture_and_audit_exports(
    *,
    captured_frames: Iterable[object],
    live_audit: Mapping[str, object] | None = None,
    live_step_schedule: Sequence[tuple[float, Command]] | None = None,
    profile: str,
    scenario: str = "param_audit_replay",
    fw_version: str | None = None,
    capture_out: Path | None = None,
    capture_strip_global: bool = False,
    audit_out: Path | None = None,
) -> None:
    """Atomically write optional black-box capture and safety-audit JSON files."""
    if capture_strip_global and capture_out is None:
        raise ValueError("--capture-strip-global requires --capture-out")
    if audit_out is not None and (live_audit is None or live_step_schedule is None):
        raise ValueError("--audit-out requires live_audit and live_step_schedule")
    validated_cap = (
        validate_output_destination(capture_out, label="--capture-out")
        if capture_out is not None
        else None
    )
    validated_aud = (
        validate_output_destination(audit_out, label="--audit-out")
        if audit_out is not None
        else None
    )
    if validated_cap is not None and validated_aud is not None:
        check_distinct_output_paths(
            validated_cap,
            validated_aud,
            label_a="--capture-out",
            label_b="--audit-out",
        )
    writes: list[tuple[Path, str, str]] = []
    if validated_cap is not None:
        metadata: dict[str, object] = {
            "scenario": scenario,
            "profile": profile,
            "strip_global_position_frames": bool(capture_strip_global),
        }
        if fw_version is not None:
            metadata["fw_version"] = str(fw_version)
        assert_no_forbidden_geo_keys(metadata, _path="capture_metadata")
        assert_no_forbidden_privacy_keys(metadata, _path="capture_metadata")
        frames_tuple = tuple(captured_frames)
        if capture_strip_global:
            filtered = filter_capture_frames_for_strip(frames_tuple)  # type: ignore[arg-type]
            exported_cap = export_capture_dict(
                filtered.kept_frames,
                synthetic=True,
                strip_global_position_frames=True,
                metadata=metadata,
            )
            exported_cap["stripped_global_position_frames"] = (
                filtered.stripped_global_position_frames
            )
            cap_text = json.dumps(exported_cap, allow_nan=False, indent=2, sort_keys=True) + "\n"
            if len(cap_text.encode("utf-8")) > MAX_CAPTURE_BYTES:
                cap_text = (
                    json.dumps(
                        exported_cap,
                        allow_nan=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    + "\n"
                )
            loads_capture_envelope(cap_text, max_frames=max(50_000, len(filtered.kept_frames)))
        else:
            cap_text = (
                dumps_capture_json(
                    frames_tuple,  # type: ignore[arg-type]
                    synthetic=True,
                    strip_global_position_frames=False,
                    metadata=metadata,
                    indent=2,
                )
                + "\n"
            )
            if len(cap_text.encode("utf-8")) > MAX_CAPTURE_BYTES:
                cap_text = (
                    dumps_capture_json(
                        frames_tuple,  # type: ignore[arg-type]
                        synthetic=True,
                        strip_global_position_frames=False,
                        metadata=metadata,
                        indent=None,
                    )
                    + "\n"
                )
        writes.append((validated_cap, cap_text, "--capture-out"))
    if validated_aud is not None:
        assert live_audit is not None and live_step_schedule is not None
        exported_audit = build_exportable_live_audit(live_audit, live_step_schedule)
        audit_text = json.dumps(exported_audit, allow_nan=False, indent=2, sort_keys=True) + "\n"
        writes.append((validated_aud, audit_text, "--audit-out"))
    if writes:
        atomic_write_pairs(writes)


write_param_audit_replay_exports = write_capture_and_audit_exports

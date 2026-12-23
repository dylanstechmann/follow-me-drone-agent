"""Core scenario observation dataclasses, evaluators, and GCS/adapter ingest helpers."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from follow_me.sitl_bridge import MAV_CMD_NAV_RETURN_TO_LAUNCH

from .config import (
    AUTOPILOT_COMPONENT,
    COMBINED_DISARM_LIMIT_S,
    COMBINED_HEADING_TOL_DEG,
    COMBINED_HOME_RADIUS_M,
    COMBINED_RTL_RESPONSE_LIMIT_S,
    COMBINED_TOUCHDOWN_ALT_M,
    COMBINED_TOUCHDOWN_MIN_ALT_M,
    DYNAMIC_RTL_ACK_LIMIT_S,
    DYNAMIC_RTL_DISARM_LIMIT_S,
    DYNAMIC_RTL_HOME_RADIUS_M,
    DYNAMIC_RTL_MIN_MOTION_M,
    DYNAMIC_RTL_MIN_YAW_CHANGE_DEG,
    DYNAMIC_RTL_MIN_YAW_RATE_RPS,
    DYNAMIC_RTL_RTL_RESPONSE_LIMIT_S,
    EXCLUSION_OUTER_CLEARANCE_M,
    FENCE_BREACH_BOUNDARY,
    FENCE_BREACH_MAXALT,
    FENCE_MITIGATE_RTL,
    HOME_HEADING_DEG,
    MAV_MODE_FLAG_SAFETY_ARMED,
    MAV_RESULT_ACCEPTED,
    MAV_STATE_CRITICAL,
    MAX_STARTUP_FRAMING_ERRORS,
    SIGNED_RTL_ACK_LIMIT_S,
    SIGNED_RTL_DISARM_LIMIT_S,
    SIGNED_RTL_HOME_RADIUS_M,
    SIGNED_RTL_MAX_TRANSITION_SIG_ERRORS,
    SIGNED_RTL_MIN_MOTION_M,
    SIGNED_RTL_RTL_RESPONSE_LIMIT_S,
)
from .helpers import (
    _is_autopilot_msg,
    _is_prearm_text,
    angular_diff_deg,
    fence_status_fields,
    is_battery_failsafe_text,
    is_battery_prearm_text,
    is_disarming_text,
    is_fence_breach_text,
    is_fence_cleared_text,
    is_maxalt_breach_text,
    is_polygon_breach_text,
)

if TYPE_CHECKING:
    from .runtime import Report


@dataclass
class FenceObservation:
    initial_status_seen: bool = False
    breach_status_seen: bool = False
    breach_type: int | None = None
    breach_count: int = 0
    breach_distance_m: float | None = None
    breach_event: dict[str, int] | None = None
    clear_event: dict[str, int] | None = None
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_beyond_fence: bool = False
    return_decrease_m: float = 0.0
    breach_cleared: bool = False
    final_distance_m: float | None = None


def evaluate_fence_observation(report: Report, obs: FenceObservation, radius_m: float) -> bool:
    """Apply the fence checks; every one must hold for the scenario to pass."""
    results = [
        report.check("fence_status_stream_clear_before_breach", obs.initial_status_seen),
        report.check("fence_breach_status", obs.breach_status_seen),
        report.check("fence_breach_type_boundary", obs.breach_type == FENCE_BREACH_BOUNDARY, obs.breach_type),
        report.check("fence_breach_count", obs.breach_count >= 1, obs.breach_count),
        report.check(
            "fence_breach_distance_over_radius",
            obs.breach_distance_m is not None and obs.breach_distance_m >= radius_m,
            obs.breach_distance_m,
        ),
        report.check("fence_statustext_breach", any(is_fence_breach_text(text) for text in obs.statustexts)),
        report.check("fence_mode_rtl", obs.mode_rtl),
        report.check("fence_mode_stays_rtl", obs.mode_rtl_last),
        report.check("fence_still_armed", obs.armed),
        report.check("fence_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("fence_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "fence_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("fence_forward_frame_beyond_fence", obs.forward_frame_beyond_fence),
        report.check("fence_return_motion_2m", obs.return_decrease_m >= 2.0, round(obs.return_decrease_m, 3)),
        report.check("fence_breach_cleared", obs.breach_cleared),
        report.check(
            "fence_final_inside_radius",
            obs.final_distance_m is not None and obs.final_distance_m < radius_m,
            obs.final_distance_m,
        ),
    ]
    return all(results)


def _fence_ingest(
    obs: FenceObservation,
    events: list[dict[str, int]],
    messages: list[object],
    distance_m: float,
    radius_m: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            fields = fence_status_fields(msg)
            events.append(fields)
            if fields["breach_status"]:
                if not obs.breach_status_seen:
                    obs.breach_status_seen = True
                    obs.breach_type = fields["breach_type"]
                    obs.breach_distance_m = distance_m
                    obs.breach_event = fields
                obs.breach_count = max(obs.breach_count, fields["breach_count"])
            else:
                if not obs.initial_status_seen:
                    obs.initial_status_seen = True
                if obs.breach_status_seen and distance_m < radius_m:
                    if not obs.breach_cleared:
                        obs.clear_event = fields
                    obs.breach_cleared = True
        elif kind == "STATUSTEXT":
            obs.statustexts.append(str(getattr(msg, "text", "")))


def _track_fence_heartbeat(obs: FenceObservation, master, rtl_custom_mode: int, msg: object) -> None:
    # The bridge also sends system 1 heartbeats; unlike the autopilot its
    # component is 190 and its base/custom mode are zero. Only component 1 is
    # the vehicle state.
    if msg.get_type() != "HEARTBEAT":
        return
    if msg.get_srcSystem() != master.target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
        return
    obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
    obs.last_custom_mode = int(msg.custom_mode)
    obs.mode_rtl_last = obs.last_custom_mode == rtl_custom_mode
    if obs.mode_rtl_last:
        obs.mode_rtl = True


@dataclass
class AltitudeFenceObservation:
    initial_status_seen: bool = False
    breach_status_seen: bool = False
    breach_type: int | None = None
    breach_count: int = 0
    breach_altitude_m: float | None = None
    breach_event: dict[str, int] | None = None
    clear_event: dict[str, int] | None = None
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_climb_at_breach: float | None = None
    climb_frame_above_cap: bool = False
    altitude_decrease_m: float = 0.0
    breach_cleared: bool = False
    final_altitude_m: float | None = None


def evaluate_altitude_fence_observation(
    report: Report,
    obs: AltitudeFenceObservation,
    cap_m: float,
    *,
    fence_breach_type_in_statustext: bool = True,
) -> bool:
    """Apply the altitude-fence checks; every one must hold for the scenario to pass."""
    maxalt_text_ok = (
        any(is_maxalt_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.breach_type == FENCE_BREACH_MAXALT
        )
    )
    results = [
        report.check("altitude_fence_status_stream_clear_before_breach", obs.initial_status_seen),
        report.check("altitude_fence_breach_status", obs.breach_status_seen),
        report.check("altitude_fence_breach_type_maxalt", obs.breach_type == FENCE_BREACH_MAXALT, obs.breach_type),
        report.check("altitude_fence_breach_count", obs.breach_count >= 1, obs.breach_count),
        report.check(
            "altitude_fence_breach_at_or_above_cap",
            obs.breach_altitude_m is not None and obs.breach_altitude_m >= cap_m,
            obs.breach_altitude_m,
        ),
        report.check(
            "altitude_fence_statustext_maxalt",
            maxalt_text_ok,
        ),
        report.check("altitude_fence_mode_rtl", obs.mode_rtl),
        report.check("altitude_fence_mode_stays_rtl", obs.mode_rtl_last),
        report.check("altitude_fence_still_armed", obs.armed),
        report.check("altitude_fence_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("altitude_fence_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "altitude_fence_supervisor_climb_at_breach",
            obs.supervisor_climb_at_breach is not None and obs.supervisor_climb_at_breach > 0.5,
            obs.supervisor_climb_at_breach,
        ),
        report.check("altitude_fence_climb_frame_above_cap", obs.climb_frame_above_cap),
        report.check(
            "altitude_fence_descent_2m",
            obs.altitude_decrease_m >= 2.0,
            round(obs.altitude_decrease_m, 3),
        ),
        report.check("altitude_fence_breach_cleared", obs.breach_cleared),
        report.check(
            "altitude_fence_final_below_cap",
            obs.final_altitude_m is not None and obs.final_altitude_m < cap_m,
            obs.final_altitude_m,
        ),
    ]
    return all(results)


@dataclass
class FailsafeObservation:
    marker: str
    statustexts: list[str] = field(default_factory=list)
    prearm_statustext_seen: bool = False
    negative_failsafe_seen: bool = False
    negative_status_critical: bool = False
    negative_arming_result: int | None = None
    negative_armed: bool = True
    cleared_statustext_seen: bool = False
    clear_status_ok: bool = False
    failsafe_statustext_seen: bool = False
    status_critical_seen: bool = False
    mode_response: bool = False
    mode_response_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    response_s: float | None = None


def evaluate_negative_arming(
    report: Report, obs: FailsafeObservation, prefix: str
) -> bool:
    """The armed-with-checks path must reject the active autopilot failsafe."""
    marker = obs.marker
    results = [
        report.check(f"{prefix}_negative_failsafe_observed", obs.negative_failsafe_seen),
        report.check(f"{prefix}_negative_status_critical", obs.negative_status_critical),
        report.check(
            f"{prefix}_negative_arming_rejected",
            obs.negative_arming_result is not None
            and obs.negative_arming_result != MAV_RESULT_ACCEPTED,
            obs.negative_arming_result,
        ),
        report.check(f"{prefix}_negative_arming_not_armed", not obs.negative_armed),
        report.check(
            f"{prefix}_negative_arming_statustext",
            any(_is_prearm_text(marker, text) for text in obs.statustexts),
        ),
    ]
    return all(results)


def evaluate_failsafe_clear(report: Report, obs: FailsafeObservation, prefix: str) -> bool:
    results = [
        report.check(f"{prefix}_negative_failsafe_cleared", obs.cleared_statustext_seen),
        report.check(f"{prefix}_negative_clear_status_ok", obs.clear_status_ok),
    ]
    return all(results)


def evaluate_failsafe_observation(
    report: Report, obs: FailsafeObservation, prefix: str, response_limit_s: float
) -> bool:
    """Apply the in-air autopilot-failsafe checks; every one must hold."""
    results = [
        report.check(f"{prefix}_failsafe_statustext", obs.failsafe_statustext_seen),
        report.check(f"{prefix}_failsafe_status_critical", obs.status_critical_seen),
        report.check(f"{prefix}_failsafe_mode_rtl", obs.mode_response),
        report.check(f"{prefix}_failsafe_mode_stays_rtl", obs.mode_response_last),
        report.check(f"{prefix}_failsafe_still_armed", obs.armed),
        report.check(f"{prefix}_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check(f"{prefix}_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            f"{prefix}_supervisor_ticking_after_failsafe",
            obs.supervisor_tick_count >= 3,
            obs.supervisor_tick_count,
        ),
        report.check(
            f"{prefix}_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check(f"{prefix}_adapter_fresh", obs.adapter_fresh),
        report.check(
            f"{prefix}_failsafe_response_time",
            obs.response_s is not None and obs.response_s <= response_limit_s,
            obs.response_s,
        ),
    ]
    return all(results)


@dataclass
class CombinedSafetyObservation:
    attitude_received: bool = False
    attitude_heading_deg: float | None = None
    initial_autopilot_guided_disarmed: bool = False
    negative_arm_result: int | None = None
    negative_armed: bool = True
    negative_statustexts: list[str] = field(default_factory=list)
    valid_arm_result: int | None = None
    valid_armed: bool = False
    follow_autopilot_guided_armed: bool = False
    follow_council_positive: bool = False
    follow_frame_sent: bool = False
    follow_motion_m: float = 0.0
    follow_attitude_fresh: bool = False
    follow_no_clamp_or_kill: bool = False
    statustexts: list[str] = field(default_factory=list)
    battery_failsafe_statustext: bool = False
    status_critical_seen: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    last_custom_mode: int | None = None
    armed_last: bool = True
    sim_hit_ground_seen: bool = False


def evaluate_combined_observation(
    report: Report,
    obs: CombinedSafetyObservation,
    *,
    home_heading_deg: float = HOME_HEADING_DEG,
    heading_tol_deg: float = COMBINED_HEADING_TOL_DEG,
    rtl_limit_s: float = COMBINED_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = COMBINED_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = COMBINED_HOME_RADIUS_M,
) -> bool:
    """Apply the unified combined-safety + landing/disarm checks fail-closed."""
    heading_ok = (
        obs.attitude_heading_deg is not None
        and math.isfinite(obs.attitude_heading_deg)
        and obs.attitude_heading_deg != 0.0
        and angular_diff_deg(obs.attitude_heading_deg, home_heading_deg) <= heading_tol_deg
    )
    follow_motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= 2.0
    altitude_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    results = [
        report.check("combined_attitude_received", obs.attitude_received),
        report.check("combined_attitude_heading_aligned", heading_ok, obs.attitude_heading_deg),
        report.check("combined_initial_autopilot_guided_disarmed", obs.initial_autopilot_guided_disarmed),
        report.check(
            "combined_negative_arm_rejected",
            obs.negative_arm_result is not None and obs.negative_arm_result != MAV_RESULT_ACCEPTED,
            obs.negative_arm_result,
        ),
        report.check("combined_negative_arm_not_armed", not obs.negative_armed),
        report.check(
            "combined_negative_arm_prearm_text",
            any(is_battery_prearm_text(text) for text in obs.negative_statustexts),
        ),
        report.check(
            "combined_valid_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("combined_follow_autopilot_guided_armed", obs.follow_autopilot_guided_armed),
        report.check("combined_follow_council_positive", obs.follow_council_positive),
        report.check("combined_follow_frame_sent", obs.follow_frame_sent),
        report.check(
            "combined_follow_motion_2m",
            follow_motion_ok,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("combined_follow_attitude_fresh", obs.follow_attitude_fresh),
        report.check("combined_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("combined_battery_failsafe_statustext", obs.battery_failsafe_statustext),
        report.check("combined_status_critical_seen", obs.status_critical_seen),
        report.check("combined_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "combined_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("combined_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("combined_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("combined_no_fence_breach", obs.no_fence_breach),
        report.check(
            "combined_altitude_before_rtl_4m",
            altitude_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "combined_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("combined_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("combined_disarm_statustext", obs.disarm_statustext),
        report.check(
            "combined_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("combined_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("combined_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("combined_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("combined_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "combined_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "combined_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("combined_adapter_fresh", obs.adapter_fresh),
    ]
    return all(results)


def _ingest_combined_messages(
    obs: CombinedSafetyObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if msg.get_srcSystem() != target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_battery_failsafe_text(text):
                obs.battery_failsafe_statustext = True
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if msg.get_srcSystem() != target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                continue
            status = int(msg.system_status)
            if status == MAV_STATE_CRITICAL:
                obs.status_critical_seen = True
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class PolygonFenceObservation:
    upload_accepted: bool = False
    upload_vertex_count: int = 0
    upload_ack_type: int | None = None
    valid_arm_result: int | None = None
    valid_armed: bool = False
    adapter_initial_clear_seen: bool = False
    adapter_sys_status_seen: bool = False
    adapter_breach_status_seen: bool = False
    adapter_breach_type: int | None = None
    adapter_breach_count: int = 0
    adapter_breach_mitigation: int | None = None
    pose_outside_polygon_seen: bool = False
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    mode_rtl_exited: bool = False
    adapter_mode_rtl: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_at_breach: bool = False
    return_decrease_m: float = 0.0
    adapter_breach_cleared: bool = False
    final_inside_polygon: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    adapter_fresh: bool = False
    adapter_kill_reason: str | None = None


def evaluate_polygon_fence_observation(
    report: Report,
    obs: PolygonFenceObservation,
    *,
    fence_breach_type_in_statustext: bool = True,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply the polygon-inclusion-fence checks fail-closed."""
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.statustexts)
        if fence_clear_statustext
        else (obs.adapter_breach_cleared and obs.final_inside_polygon)
    )
    results = [
        report.check("polygon_upload_accepted", obs.upload_accepted, obs.upload_ack_type),
        report.check(
            "polygon_upload_vertices_4",
            obs.upload_vertex_count == 4,
            obs.upload_vertex_count,
        ),
        report.check(
            "polygon_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check(
            "polygon_adapter_fence_status_initial_clear", obs.adapter_initial_clear_seen
        ),
        report.check("polygon_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("polygon_adapter_breach_status", obs.adapter_breach_status_seen),
        report.check(
            "polygon_adapter_breach_type_boundary",
            obs.adapter_breach_type == FENCE_BREACH_BOUNDARY,
            obs.adapter_breach_type,
        ),
        report.check(
            "polygon_adapter_breach_mitigation_rtl",
            obs.adapter_breach_mitigation == FENCE_MITIGATE_RTL,
            obs.adapter_breach_mitigation,
        ),
        report.check(
            "polygon_adapter_breach_count",
            obs.adapter_breach_count >= 1,
            obs.adapter_breach_count,
        ),
        report.check("polygon_pose_crossed_boundary", obs.pose_outside_polygon_seen),
        report.check(
            "polygon_statustext_breach",
            breach_text_ok,
        ),
        report.check("polygon_mode_rtl", obs.mode_rtl),
        report.check(
            "polygon_mode_stays_rtl", obs.mode_rtl_last and not obs.mode_rtl_exited
        ),
        report.check("polygon_adapter_mode_rtl", obs.adapter_mode_rtl),
        report.check("polygon_still_armed", obs.armed),
        report.check("polygon_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("polygon_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "polygon_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None
            and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("polygon_forward_frame_at_breach", obs.forward_frame_at_breach),
        report.check(
            "polygon_return_motion_2m",
            math.isfinite(obs.return_decrease_m) and obs.return_decrease_m >= 2.0,
            round(obs.return_decrease_m, 3)
            if math.isfinite(obs.return_decrease_m)
            else obs.return_decrease_m,
        ),
        report.check("polygon_adapter_breach_cleared", obs.adapter_breach_cleared),
        report.check(
            "polygon_statustext_cleared",
            clear_text_ok,
        ),
        report.check("polygon_final_inside_polygon", obs.final_inside_polygon),
        report.check(
            "polygon_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "polygon_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
        report.check("polygon_adapter_fresh", obs.adapter_fresh),
        report.check(
            "polygon_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
    ]
    return all(results)


def _ingest_polygon_gcs_messages(
    obs: PolygonFenceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.statustexts.append(str(getattr(msg, "text", "")))
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                obs.mode_rtl = True
                obs.mode_rtl_last = not obs.mode_rtl_exited
            elif obs.mode_rtl:
                obs.mode_rtl_exited = True
                obs.mode_rtl_last = False
            else:
                obs.mode_rtl_last = False


@dataclass
class DynamicRtlObservation:
    valid_arm_result: int | None = None
    valid_armed: bool = False
    follow_filtered_enabled: bool = False
    adapter_sys_status_seen: bool = False
    tracking_mode_seen: bool = False
    max_abs_yaw_rate_rps: float = 0.0
    max_yaw_change_deg: float = 0.0
    follow_motion_m: float = 0.0
    stop_phase_completed: bool = False
    follow_no_clamp_or_kill: bool = False
    dead_reckoning_seen: bool = False
    hold_seen: bool = False
    return_home_requested_seen: bool = False
    escalation_order: list[str] = field(default_factory=list)
    command_long_rtl_count: int = 0
    supervisor_rtl_latched: bool = False
    command_ack_command: int | None = None
    command_ack_result: int | None = None
    command_ack_target_system: int | None = None
    command_ack_target_component: int | None = None
    command_ack_s: float | None = None
    non_guided_suppressed: bool = False
    post_rtl_nonzero_setpoints: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    sim_hit_ground_seen: bool = False
    disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_dynamic_rtl_observation(
    report: Report,
    obs: DynamicRtlObservation,
    *,
    min_yaw_rate_rps: float = DYNAMIC_RTL_MIN_YAW_RATE_RPS,
    min_yaw_change_deg: float = DYNAMIC_RTL_MIN_YAW_CHANGE_DEG,
    min_motion_m: float = DYNAMIC_RTL_MIN_MOTION_M,
    ack_limit_s: float = DYNAMIC_RTL_ACK_LIMIT_S,
    rtl_limit_s: float = DYNAMIC_RTL_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = DYNAMIC_RTL_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = DYNAMIC_RTL_HOME_RADIUS_M,
) -> bool:
    """Apply the dynamic wind/turning follow + dropout mission-RTL checks fail-closed."""
    yaw_rate_ok = (
        math.isfinite(obs.max_abs_yaw_rate_rps) and obs.max_abs_yaw_rate_rps >= min_yaw_rate_rps
    )
    yaw_change_ok = (
        math.isfinite(obs.max_yaw_change_deg) and obs.max_yaw_change_deg >= min_yaw_change_deg
    )
    motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= min_motion_m
    ack_ok = (
        obs.command_ack_command == MAV_CMD_NAV_RETURN_TO_LAUNCH
        and obs.command_ack_result == MAV_RESULT_ACCEPTED
        and obs.command_ack_target_system == 1
        and obs.command_ack_target_component == 190
    )
    ack_time_ok = (
        obs.command_ack_s is not None
        and math.isfinite(obs.command_ack_s)
        and 0.0 <= obs.command_ack_s <= ack_limit_s
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "dynamic_rtl_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("dynamic_rtl_follow_filtered_enabled", obs.follow_filtered_enabled),
        report.check("dynamic_rtl_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("dynamic_rtl_tracking_mode_seen", obs.tracking_mode_seen),
        report.check(
            "dynamic_rtl_nonzero_yaw_rate_sent",
            yaw_rate_ok,
            round(obs.max_abs_yaw_rate_rps, 4)
            if math.isfinite(obs.max_abs_yaw_rate_rps)
            else obs.max_abs_yaw_rate_rps,
        ),
        report.check(
            "dynamic_rtl_attitude_yaw_rotated",
            yaw_change_ok,
            round(obs.max_yaw_change_deg, 3)
            if math.isfinite(obs.max_yaw_change_deg)
            else obs.max_yaw_change_deg,
        ),
        report.check(
            "dynamic_rtl_follow_motion_2m",
            motion_ok,
            round(obs.follow_motion_m, 3)
            if math.isfinite(obs.follow_motion_m)
            else obs.follow_motion_m,
        ),
        report.check("dynamic_rtl_stop_phase_completed", obs.stop_phase_completed),
        report.check("dynamic_rtl_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("dynamic_rtl_mode_dead_reckoning_seen", obs.dead_reckoning_seen),
        report.check("dynamic_rtl_mode_hold_seen", obs.hold_seen),
        report.check("dynamic_rtl_mode_return_home_seen", obs.return_home_requested_seen),
        report.check(
            "dynamic_rtl_escalation_order_valid",
            obs.escalation_order == ["tracking", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "dynamic_rtl_command_long_sent",
            obs.command_long_rtl_count == 1,
            obs.command_long_rtl_count,
        ),
        report.check("dynamic_rtl_supervisor_rtl_latched", obs.supervisor_rtl_latched),
        report.check(
            "dynamic_rtl_command_ack_accepted",
            ack_ok,
            (
                obs.command_ack_command,
                obs.command_ack_result,
                obs.command_ack_target_system,
                obs.command_ack_target_component,
            ),
        ),
        report.check("dynamic_rtl_command_ack_time", ack_time_ok, obs.command_ack_s),
        report.check("dynamic_rtl_non_guided_suppressed", obs.non_guided_suppressed),
        report.check(
            "dynamic_rtl_post_rtl_setpoints_zero",
            obs.post_rtl_nonzero_setpoints == 0,
            obs.post_rtl_nonzero_setpoints,
        ),
        report.check("dynamic_rtl_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "dynamic_rtl_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("dynamic_rtl_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("dynamic_rtl_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("dynamic_rtl_no_fence_breach", obs.no_fence_breach),
        report.check(
            "dynamic_rtl_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "dynamic_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("dynamic_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("dynamic_rtl_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("dynamic_rtl_disarm_statustext", obs.disarm_statustext),
        report.check(
            "dynamic_rtl_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("dynamic_rtl_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("dynamic_rtl_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("dynamic_rtl_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "dynamic_rtl_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "dynamic_rtl_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("dynamic_rtl_adapter_fresh", obs.adapter_fresh),
        report.check(
            "dynamic_rtl_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "dynamic_rtl_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_dynamic_rtl_messages(
    obs: DynamicRtlObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class ExclusionFenceObservation:
    upload_accepted: bool = False
    upload_item_count: int = 0
    upload_ack_type: int | None = None
    valid_arm_result: int | None = None
    valid_armed: bool = False
    software_exclusion_clamp_ok: bool = False
    adapter_initial_clear_seen: bool = False
    adapter_sys_status_seen: bool = False
    adapter_breach_status_seen: bool = False
    adapter_breach_type: int | None = None
    adapter_breach_count: int = 0
    adapter_breach_mitigation: int | None = None
    pose_entered_exclusion_seen: bool = False
    all_poses_inside_inclusion: bool = True
    max_abs_coord_m: float = 0.0
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    mode_rtl_exited: bool = False
    adapter_mode_rtl: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_at_breach: bool = False
    return_decrease_m: float = 0.0
    adapter_breach_cleared: bool = False
    final_outside_exclusion: bool = False
    final_inside_inclusion: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    adapter_fresh: bool = False
    adapter_kill_reason: str | None = None


def evaluate_exclusion_fence_observation(
    report: Report,
    obs: ExclusionFenceObservation,
    *,
    fence_breach_type_in_statustext: bool = True,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply the multi-polygon inclusion + exclusion fence checks fail-closed."""
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    adapter_breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.adapter_statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.adapter_statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    geom_cleared = (
        obs.adapter_breach_cleared
        and obs.final_outside_exclusion
        and obs.final_inside_inclusion
    )
    clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.statustexts)
        if fence_clear_statustext
        else geom_cleared
    )
    adapter_clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.adapter_statustexts)
        if fence_clear_statustext
        else geom_cleared
    )
    results = [
        report.check("exclusion_upload_accepted", obs.upload_accepted, obs.upload_ack_type),
        report.check(
            "exclusion_upload_items_8",
            obs.upload_item_count == 8,
            obs.upload_item_count,
        ),
        report.check(
            "exclusion_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("exclusion_software_clamp_probe", obs.software_exclusion_clamp_ok),
        report.check(
            "exclusion_adapter_fence_status_initial_clear", obs.adapter_initial_clear_seen
        ),
        report.check("exclusion_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("exclusion_adapter_breach_status", obs.adapter_breach_status_seen),
        report.check(
            "exclusion_adapter_breach_type_boundary",
            obs.adapter_breach_type == FENCE_BREACH_BOUNDARY,
            obs.adapter_breach_type,
        ),
        report.check(
            "exclusion_adapter_breach_mitigation_rtl",
            obs.adapter_breach_mitigation == FENCE_MITIGATE_RTL,
            obs.adapter_breach_mitigation,
        ),
        report.check(
            "exclusion_adapter_breach_count",
            obs.adapter_breach_count >= 1,
            obs.adapter_breach_count,
        ),
        report.check(
            "exclusion_pose_entered_exclusion_zone", obs.pose_entered_exclusion_seen
        ),
        report.check(
            "exclusion_all_poses_inside_inclusion",
            obs.all_poses_inside_inclusion
            and math.isfinite(obs.max_abs_coord_m)
            and obs.max_abs_coord_m < EXCLUSION_OUTER_CLEARANCE_M,
            round(obs.max_abs_coord_m, 3)
            if math.isfinite(obs.max_abs_coord_m)
            else obs.max_abs_coord_m,
        ),
        report.check(
            "exclusion_statustext_breach",
            breach_text_ok,
        ),
        report.check(
            "exclusion_adapter_statustext_breach",
            adapter_breach_text_ok,
        ),
        report.check("exclusion_mode_rtl", obs.mode_rtl),
        report.check(
            "exclusion_mode_stays_rtl", obs.mode_rtl_last and not obs.mode_rtl_exited
        ),
        report.check("exclusion_adapter_mode_rtl", obs.adapter_mode_rtl),
        report.check("exclusion_still_armed", obs.armed),
        report.check("exclusion_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("exclusion_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "exclusion_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None
            and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("exclusion_forward_frame_at_breach", obs.forward_frame_at_breach),
        report.check(
            "exclusion_return_motion_2m",
            math.isfinite(obs.return_decrease_m) and obs.return_decrease_m >= 2.0,
            round(obs.return_decrease_m, 3)
            if math.isfinite(obs.return_decrease_m)
            else obs.return_decrease_m,
        ),
        report.check("exclusion_adapter_breach_cleared", obs.adapter_breach_cleared),
        report.check(
            "exclusion_statustext_cleared",
            clear_text_ok,
        ),
        report.check(
            "exclusion_adapter_statustext_cleared",
            adapter_clear_text_ok,
        ),
        report.check(
            "exclusion_final_outside_exclusion_inside_inclusion",
            obs.final_outside_exclusion and obs.final_inside_inclusion,
        ),
        report.check(
            "exclusion_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "exclusion_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
        report.check("exclusion_adapter_fresh", obs.adapter_fresh),
        report.check(
            "exclusion_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
    ]
    return all(results)


def _ingest_exclusion_gcs_messages(
    obs: ExclusionFenceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.statustexts.append(str(getattr(msg, "text", "")))
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                obs.mode_rtl = True
                obs.mode_rtl_last = not obs.mode_rtl_exited
            elif obs.mode_rtl:
                obs.mode_rtl_exited = True
                obs.mode_rtl_last = False
            else:
                obs.mode_rtl_last = False


@dataclass
class SignedRtlObservation:
    setup_signing_sent: bool = False
    signing_active: bool = False
    signed_frames_verified: int = 0
    signed_frames_sent: int = 0
    unsigned_rejected: bool = False
    unsigned_pose_unchanged: bool = False
    tampered_rejected: bool = False
    post_tamper_stream_healthy: bool = False
    replayed_rejected: bool = False
    autopilot_rejected_unsigned_cmd: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    armed_setup_signing_rejected_statustext: bool = False
    adapter_sys_status_seen: bool = False
    multisensor_tracking_seen: bool = False
    consistent_ble_checked: bool = False
    follow_motion_m: float = 0.0
    close_approach_camera_gate_blocked: bool = False
    range_inconsistency_degraded: bool = False
    follow_no_clamp_or_kill: bool = False
    escalation_order: list[str] = field(default_factory=list)
    command_long_rtl_count: int = 0
    command_long_rtl_signed: bool = False
    supervisor_rtl_latched: bool = False
    command_ack_command: int | None = None
    command_ack_result: int | None = None
    command_ack_target_system: int | None = None
    command_ack_target_component: int | None = None
    command_ack_s: float | None = None
    non_guided_suppressed: bool = False
    post_rtl_nonzero_setpoints: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    sim_hit_ground_seen: bool = False
    disarm_statustext: bool = False
    adapter_disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    signature_errors_transition: int = -1
    signature_errors_delta: int = -1
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_signed_rtl_observation(
    report: Report,
    obs: SignedRtlObservation,
    *,
    min_motion_m: float = SIGNED_RTL_MIN_MOTION_M,
    ack_limit_s: float = SIGNED_RTL_ACK_LIMIT_S,
    rtl_limit_s: float = SIGNED_RTL_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = SIGNED_RTL_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = SIGNED_RTL_HOME_RADIUS_M,
) -> bool:
    """Apply the signed MAVLink 2 + multi-sensor follow + RTL checks fail-closed."""
    motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= min_motion_m
    ack_ok = (
        obs.command_ack_command == MAV_CMD_NAV_RETURN_TO_LAUNCH
        and obs.command_ack_result == MAV_RESULT_ACCEPTED
        and obs.command_ack_target_system == 1
        and obs.command_ack_target_component == 190
    )
    ack_time_ok = (
        obs.command_ack_s is not None
        and math.isfinite(obs.command_ack_s)
        and 0.0 <= obs.command_ack_s <= ack_limit_s
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    sig_err_ok = (
        0 <= obs.signature_errors_transition <= SIGNED_RTL_MAX_TRANSITION_SIG_ERRORS
        and obs.signature_errors_delta == 3
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "signed_rtl_setup_signing_sent", obs.setup_signing_sent and obs.signing_active
        ),
        report.check(
            "signed_rtl_inbound_signed_verified",
            obs.signed_frames_verified >= 50,
            obs.signed_frames_verified,
        ),
        report.check(
            "signed_rtl_outbound_signed_sent",
            obs.signed_frames_sent >= 20,
            obs.signed_frames_sent,
        ),
        report.check(
            "signed_rtl_unsigned_frame_rejected",
            obs.unsigned_rejected and obs.unsigned_pose_unchanged,
        ),
        report.check(
            "signed_rtl_tampered_frame_rejected_no_dos",
            obs.tampered_rejected and obs.post_tamper_stream_healthy,
        ),
        report.check("signed_rtl_replayed_frame_rejected", obs.replayed_rejected),
        report.check(
            "signed_rtl_autopilot_rejected_unsigned_cmd",
            obs.autopilot_rejected_unsigned_cmd,
        ),
        report.check(
            "signed_rtl_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check(
            "signed_rtl_armed_setup_signing_rejected_statustext",
            obs.armed_setup_signing_rejected_statustext,
        ),
        report.check("signed_rtl_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "signed_rtl_multisensor_tracking_seen",
            obs.multisensor_tracking_seen and obs.consistent_ble_checked,
        ),
        report.check(
            "signed_rtl_follow_motion_2m",
            motion_ok,
            round(obs.follow_motion_m, 3)
            if math.isfinite(obs.follow_motion_m)
            else obs.follow_motion_m,
        ),
        report.check(
            "signed_rtl_close_approach_camera_gate_blocked",
            obs.close_approach_camera_gate_blocked,
        ),
        report.check(
            "signed_rtl_range_inconsistency_degraded", obs.range_inconsistency_degraded
        ),
        report.check("signed_rtl_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "signed_rtl_escalation_order_valid",
            obs.escalation_order
            == ["tracking", "degraded", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "signed_rtl_command_long_signed_once",
            obs.command_long_rtl_count == 1 and obs.command_long_rtl_signed,
            f"count={obs.command_long_rtl_count} signed={obs.command_long_rtl_signed}",
        ),
        report.check("signed_rtl_supervisor_rtl_latched", obs.supervisor_rtl_latched),
        report.check(
            "signed_rtl_command_ack_accepted",
            ack_ok,
            (
                obs.command_ack_command,
                obs.command_ack_result,
                obs.command_ack_target_system,
                obs.command_ack_target_component,
            ),
        ),
        report.check("signed_rtl_command_ack_time", ack_time_ok, obs.command_ack_s),
        report.check("signed_rtl_non_guided_suppressed", obs.non_guided_suppressed),
        report.check(
            "signed_rtl_post_rtl_setpoints_zero",
            obs.post_rtl_nonzero_setpoints == 0,
            obs.post_rtl_nonzero_setpoints,
        ),
        report.check("signed_rtl_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "signed_rtl_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("signed_rtl_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("signed_rtl_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("signed_rtl_no_fence_breach", obs.no_fence_breach),
        report.check(
            "signed_rtl_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "signed_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("signed_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("signed_rtl_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("signed_rtl_disarm_statustext", obs.disarm_statustext),
        report.check(
            "signed_rtl_adapter_disarm_statustext", obs.adapter_disarm_statustext
        ),
        report.check(
            "signed_rtl_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("signed_rtl_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("signed_rtl_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("signed_rtl_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "signed_rtl_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "signed_rtl_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("signed_rtl_adapter_fresh", obs.adapter_fresh),
        report.check(
            "signed_rtl_signature_errors_exact",
            sig_err_ok,
            f"transition={obs.signature_errors_transition} delta={obs.signature_errors_delta}",
        ),
        report.check(
            "signed_rtl_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "signed_rtl_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_signed_rtl_messages(
    obs: SignedRtlObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False

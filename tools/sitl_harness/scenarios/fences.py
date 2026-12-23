"""Fence scenarios: circle (`fence`), altitude cap (`altitude`), inclusion polygon (`polygon`), and exclusion (`exclusion`)."""

from __future__ import annotations

import math
import time

from follow_me.controller import Command
from follow_me.motion import Pose
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor, point_in_polygon
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MSG_FENCE_STATUS,
    MSG_STATUSTEXT,
    MSG_SYS_STATUS,
    MavlinkAdapter,
)

from ..config import (
    ALT_FENCE_ALT_MAX_M,
    ALT_FENCE_SUPERVISOR_ALT_M,
    EXCLUSION_INCLUSION_VERTICES_EN,
    EXCLUSION_SUPERVISOR_ALT_M,
    EXCLUSION_SUPERVISOR_RADIUS_M,
    EXCLUSION_ZONE_VERTICES_EN,
    FENCE_MARGIN_M,
    FENCE_RADIUS_M,
    FENCE_SUPERVISOR_RADIUS_M,
    HOME_LAT,
    HOME_LON,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
    MAV_RESULT_ACCEPTED,
    POLYGON_SUPERVISOR_ALT_M,
    POLYGON_SUPERVISOR_RADIUS_M,
    POLYGON_VERTICES_EN,
    TICK_S,
    resolve_profile,
)
from ..helpers import (
    _drain_messages,
    en_to_latlon,
    is_fence_cleared_text,
    upload_fence_polygons,
    upload_inclusion_polygon,
)
from ..observations_core import (
    AltitudeFenceObservation,
    ExclusionFenceObservation,
    FailsafeObservation,
    FenceObservation,
    PolygonFenceObservation,
    _fence_ingest,
    _ingest_exclusion_gcs_messages,
    _ingest_polygon_gcs_messages,
    _track_fence_heartbeat,
    evaluate_altitude_fence_observation,
    evaluate_exclusion_fence_observation,
    evaluate_fence_observation,
    evaluate_polygon_fence_observation,
)
from ..runtime import RcSender, Report, Runner


def run_fence_phase(runner: Runner, report: Report, adapter_a: MavlinkAdapter, transport, master) -> None:
    """Prove the autopilot's own fence response, not the software supervisor's.

    The supervisor uses a 500 m envelope and only ever commands forward, so its
    clamp cannot stop the vehicle. With avoidance disabled, the forward setpoint
    crosses the 30 m circle; only the autopilot fence can trigger RTL. The
    observation is evaluated fail-closed: every field must be present.
    """
    radius = FENCE_RADIUS_M
    with runner.lock:
        home = adapter_a.pose()
    report.metric("fence_center_en", [round(home.east, 3), round(home.north, 3)])
    report.metric("fence_radius_m", radius)
    report.metric("fence_margin_m", FENCE_MARGIN_M)
    report.metric("fence_supervisor_radius_m", FENCE_SUPERVISOR_RADIUS_M)

    def distance_m() -> float:
        with runner.lock:
            pose = adapter_a.pose()
        return math.hypot(pose.east - home.east, pose.north - home.north)

    obs = FenceObservation()
    events: list[dict[str, int]] = []
    breach_t: float | None = None
    max_distance_m = 0.0

    preflight_deadline = time.monotonic() + 5.0
    while time.monotonic() < preflight_deadline and not obs.initial_status_seen:
        runner.fence_tick(Command(0.0, 0.0, 0.0))
        _fence_ingest(obs, events, _drain_messages(master), distance_m(), radius)
        time.sleep(0.05)
    report.require("fence_initial_status_seen_required", obs.initial_status_seen)

    fly_deadline = time.monotonic() + 45.0
    while time.monotonic() < fly_deadline and not obs.breach_status_seen:
        mark = len(transport.sent_log)
        safe = runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        max_distance_m = max(max_distance_m, current)
        if safe.clamped or any(reason.startswith(("geofence", "altitude")) for reason in safe.reasons):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        _fence_ingest(obs, events, _drain_messages(master), current, radius)
        if obs.breach_status_seen:
            obs.breach_distance_m = max_distance_m
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_beyond_fence = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    report.metric("fence_status_events", events[:20])
    report.metric("fence_statustexts", obs.statustexts[:20])
    report.metric("fence_breach_count", obs.breach_count)
    report.metric("fence_breach_type", obs.breach_type)
    report.metric("fence_breach_event", obs.breach_event)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("fence_rtl_mode_available", rtl_custom_mode is not None)

    mode_start = time.monotonic()
    report.metric("fence_master_target", [master.target_system, master.target_component])
    heartbeat_components: set[tuple[int, int]] = set()
    mode_deadline = mode_start + 8.0
    while time.monotonic() < mode_deadline and not obs.mode_rtl:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        max_distance_m = max(max_distance_m, current)
        obs.breach_distance_m = max_distance_m
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            if msg.get_type() == "HEARTBEAT":
                heartbeat_components.add((msg.get_srcSystem(), msg.get_srcComponent()))
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    report.timing("fence_mode_switch_s", time.monotonic() - (breach_t or mode_start))
    obs.breach_distance_m = max_distance_m
    report.metric("fence_heartbeat_components", sorted(heartbeat_components))

    peak = obs.breach_distance_m if obs.breach_distance_m is not None else distance_m()
    return_t = time.monotonic()
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        obs.return_decrease_m = max(obs.return_decrease_m, peak - current)
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        if obs.return_decrease_m >= 2.0:
            break
        time.sleep(TICK_S)
    report.timing("fence_return_2m_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 25.0
    while time.monotonic() < clear_deadline and not obs.breach_cleared:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        obs.final_distance_m = current
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    obs.final_distance_m = distance_m()
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last

    report.metric("fence_breach_distance_m", None if obs.breach_distance_m is None else round(obs.breach_distance_m, 3))
    report.metric("fence_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("fence_final_distance_m", round(obs.final_distance_m, 3))
    report.metric("fence_last_custom_mode", obs.last_custom_mode)
    report.metric("fence_armed_final", obs.armed)
    report.metric("fence_clear_event", obs.clear_event)
    report.metric("fence_supervisor_clamped", obs.supervisor_clamped)
    report.metric("fence_supervisor_forward_at_breach", obs.supervisor_forward_at_breach)
    report.metric("fence_mode_last_custom", obs.last_custom_mode)
    report.require("fence_response_complete", evaluate_fence_observation(report, obs, radius))


def run_altitude_phase(runner: Runner, report: Report, adapter_a: MavlinkAdapter, master) -> None:
    """Prove the autopilot's altitude fence, not the software supervisor's.

    The supervisor ceiling is 50 m, well above the 12 m autopilot cap, and only
    ever commands climb. With avoidance disabled the climb crosses the cap; only
    the autopilot fence can trigger RTL and the descent that clears it.
    """
    cap = ALT_FENCE_ALT_MAX_M
    report.metric("altitude_fence_cap_m", cap)
    report.metric("altitude_fence_margin_m", FENCE_MARGIN_M)
    report.metric("altitude_fence_supervisor_alt_m", ALT_FENCE_SUPERVISOR_ALT_M)

    def altitude_m() -> float:
        with runner.lock:
            return adapter_a.altitude_m()

    obs = AltitudeFenceObservation()
    events: list[dict[str, int]] = []
    breach_t: float | None = None
    max_altitude_m = 0.0

    preflight_deadline = time.monotonic() + 5.0
    while time.monotonic() < preflight_deadline and not obs.initial_status_seen:
        runner.fence_tick(Command(0.0, 0.0, 0.0))
        _fence_ingest(obs, events, _drain_messages(master), altitude_m(), FENCE_RADIUS_M)
        time.sleep(0.05)
    report.require("altitude_fence_initial_status_seen_required", obs.initial_status_seen)

    climb_deadline = time.monotonic() + 45.0
    while time.monotonic() < climb_deadline and not obs.breach_status_seen:
        mark = len(transport.sent_log) if (transport := runner.transport) is not None else 0
        safe = runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        max_altitude_m = max(max_altitude_m, current)
        if safe.clamped or any(reason.startswith(("geofence", "altitude")) for reason in safe.reasons):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        _fence_ingest(obs, events, _drain_messages(master), current, FENCE_RADIUS_M)
        if obs.breach_status_seen:
            obs.breach_altitude_m = max_altitude_m
            obs.supervisor_climb_at_breach = safe.command.climb
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vz"] < 0.0:
                    obs.climb_frame_above_cap = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    report.metric("altitude_fence_status_events", events[:20])
    report.metric("altitude_fence_statustexts", obs.statustexts[:20])
    report.metric("altitude_fence_breach_count", obs.breach_count)
    report.metric("altitude_fence_breach_type", obs.breach_type)
    report.metric("altitude_fence_breach_event", obs.breach_event)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("altitude_fence_rtl_mode_available", rtl_custom_mode is not None)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    while time.monotonic() < mode_deadline and not obs.mode_rtl:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        max_altitude_m = max(max_altitude_m, current)
        obs.breach_altitude_m = max_altitude_m
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    report.timing("altitude_fence_mode_switch_s", time.monotonic() - (breach_t or mode_start))
    obs.breach_altitude_m = max_altitude_m

    peak = obs.breach_altitude_m if obs.breach_altitude_m is not None else altitude_m()
    descent_t = time.monotonic()
    descent_deadline = descent_t + 30.0
    while time.monotonic() < descent_deadline:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        obs.altitude_decrease_m = max(obs.altitude_decrease_m, peak - current)
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        if obs.altitude_decrease_m >= 2.0:
            break
        time.sleep(TICK_S)
    report.timing("altitude_fence_descent_2m_s", time.monotonic() - descent_t)

    clear_deadline = time.monotonic() + 30.0
    while time.monotonic() < clear_deadline and not obs.breach_cleared:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        obs.final_altitude_m = current
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    obs.final_altitude_m = altitude_m()
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last

    report.metric(
        "altitude_fence_breach_altitude_m",
        None if obs.breach_altitude_m is None else round(obs.breach_altitude_m, 3),
    )
    report.metric("altitude_fence_descent_m", round(obs.altitude_decrease_m, 3))
    report.metric("altitude_fence_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("altitude_fence_last_custom_mode", obs.last_custom_mode)
    report.metric("altitude_fence_armed_final", obs.armed)
    report.metric("altitude_fence_clear_event", obs.clear_event)
    report.metric("altitude_fence_supervisor_clamped", obs.supervisor_clamped)
    report.metric("altitude_fence_supervisor_climb_at_breach", obs.supervisor_climb_at_breach)
    active_profile = resolve_profile(report.profile)
    report.require(
        "altitude_fence_response_complete",
        evaluate_altitude_fence_observation(
            report,
            obs,
            cap,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
        ),
    )


def run_polygon_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Upload a 4-vertex inclusion polygon before checked arming and prove autopilot breach/RTL."""
    obs = PolygonFenceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("polygon_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("polygon_rtl_mode_available", rtl_custom_mode is not None)
    rtl_mode = int(rtl_custom_mode)

    vertices_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in POLYGON_VERTICES_EN
    ]
    report.metric("polygon_vertices_en", [list(v) for v in POLYGON_VERTICES_EN])
    upload_ok, requested_seqs, ack_type, upload_texts = upload_inclusion_polygon(
        master, vertices_latlon
    )
    obs.upload_accepted = upload_ok
    obs.upload_vertex_count = len(set(requested_seqs))
    obs.upload_ack_type = ack_type
    obs.statustexts.extend(upload_texts)
    report.metric("polygon_upload_requested_seqs", requested_seqs)
    report.metric("polygon_upload_ack_type", ack_type)
    report.metric("polygon_upload_statustexts", upload_texts[:10])
    report.require("polygon_upload_required", upload_ok)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="fence")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    obs.statustexts.extend(arm_obs.statustexts)
    report.metric("polygon_valid_arm_result", arm_res)
    report.metric("polygon_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("polygon_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    runner.setup_supervisor(
        max_radius_m=POLYGON_SUPERVISOR_RADIUS_M,
        max_altitude_m=POLYGON_SUPERVISOR_ALT_M,
    )
    report.check(
        "polygon_supervisor_envelope_500",
        runner.supervisor.envelope.max_radius_m == POLYGON_SUPERVISOR_RADIUS_M
        and runner.supervisor.envelope.max_altitude_m == POLYGON_SUPERVISOR_ALT_M
        and runner.supervisor.envelope.polygon_en is None,
        [
            runner.supervisor.envelope.max_radius_m,
            runner.supervisor.envelope.max_altitude_m,
        ],
    )
    adapter_a.hover_speed_mps = 3.0

    with runner.lock:
        home_pose = adapter_a.pose()
    report.metric("polygon_home_en", [round(home_pose.east, 3), round(home_pose.north, 3)])

    def rel_en() -> tuple[float, float]:
        with runner.lock:
            pose = adapter_a.pose()
        return pose.east - home_pose.east, pose.north - home_pose.north

    def tick_and_record(cmd: Command):
        safe = runner.fence_tick(cmd)
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        return safe

    # Confirm clear FENCE_STATUS and SYS_STATUS directly on MavlinkAdapter over serial1.
    preflight_deadline = time.monotonic() + 8.0
    while time.monotonic() < preflight_deadline:
        tick_and_record(Command(0.0, 0.0, 0.0))
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            fs_fresh = adapter_a.fence_status_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if fs is not None and fs_fresh and fs.breach_status == 0 and fs.breach_count == 0:
            obs.adapter_initial_clear_seen = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.adapter_initial_clear_seen and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)
    report.require("polygon_initial_clear_required", obs.adapter_initial_clear_seen)

    # Fly forward across the north inclusion edge with supervisor envelope out of range.
    breach_t: float | None = None
    max_distance_m = 0.0
    fly_deadline = time.monotonic() + 45.0
    while time.monotonic() < fly_deadline and not obs.adapter_breach_status_seen:
        mark = len(transport.sent_log)
        safe = tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        current = math.hypot(de, dn)
        max_distance_m = max(max_distance_m, current)
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and fs.breach_status != 0:
            obs.adapter_breach_status_seen = True
            obs.adapter_breach_type = fs.breach_type
            obs.adapter_breach_count = max(obs.adapter_breach_count, fs.breach_count)
            obs.adapter_breach_mitigation = fs.breach_mitigation
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_at_breach = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    adapter_rtl_exited = False
    while time.monotonic() < mode_deadline and not (obs.mode_rtl and obs.adapter_mode_rtl):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.adapter_mode_rtl = True
            elif obs.adapter_mode_rtl:
                adapter_rtl_exited = True
        time.sleep(0.05)
    report.timing("polygon_mode_switch_s", time.monotonic() - (breach_t or mode_start))

    peak = max_distance_m
    return_t = time.monotonic()
    active_profile = resolve_profile(report.profile)
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        current = math.hypot(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - current)
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and point_in_polygon(
            de, dn, POLYGON_VERTICES_EN
        ):
            obs.adapter_breach_cleared = True
        if obs.return_decrease_m >= 2.0 and obs.adapter_breach_cleared and (
            not active_profile.fence_clear_statustext
            or any(is_fence_cleared_text(t) for t in obs.statustexts)
        ):
            break
        time.sleep(TICK_S)
    report.timing("polygon_return_clear_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 20.0
    while time.monotonic() < clear_deadline and not (
        obs.adapter_breach_cleared
        and (
            not active_profile.fence_clear_statustext
            or any(is_fence_cleared_text(t) for t in obs.statustexts)
        )
    ):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and point_in_polygon(
            de, dn, POLYGON_VERTICES_EN
        ):
            obs.adapter_breach_cleared = True
        time.sleep(0.05)

    final_de, final_dn = rel_en()
    obs.final_inside_polygon = point_in_polygon(final_de, final_dn, POLYGON_VERTICES_EN)
    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count + adapter_a.framing_error_count
        )
        obs.adapter_fresh = adapter_a.fresh()
        obs.adapter_kill_reason = adapter_a.kill_reason()
        fence_status_count_s1 = transport.inbound_msg_counts.get(MSG_FENCE_STATUS, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
    obs.adapter_mode_rtl = (
        obs.adapter_mode_rtl
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last and not obs.mode_rtl_exited

    report.metric("polygon_peak_distance_m", round(peak, 3))
    report.metric("polygon_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("polygon_final_rel_en", [round(final_de, 3), round(final_dn, 3)])
    report.metric("polygon_adapter_breach_type", obs.adapter_breach_type)
    report.metric("polygon_adapter_breach_count", obs.adapter_breach_count)
    report.metric("polygon_adapter_breach_mitigation", obs.adapter_breach_mitigation)
    report.metric("polygon_fence_status_count_s1", fence_status_count_s1)
    report.metric("polygon_sys_status_count_s1", sys_status_count_s1)
    report.metric(
        "polygon_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("polygon_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("polygon_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("polygon_statustexts", obs.statustexts[:30])
    report.metric("polygon_last_custom_mode", obs.last_custom_mode)
    report.require(
        "polygon_response_complete",
        evaluate_polygon_fence_observation(
            report,
            obs,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def run_exclusion_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Upload inclusion + interior exclusion polygons and prove autopilot exclusion breach/RTL."""
    obs = ExclusionFenceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("exclusion_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("exclusion_rtl_mode_available", rtl_custom_mode is not None)
    rtl_mode = int(rtl_custom_mode)

    # Capture ground origin at HOME_LAT/HOME_LON before takeoff drift.
    with runner.lock:
        origin_pose = adapter_a.pose()
    report.metric("exclusion_origin_en", [round(origin_pose.east, 3), round(origin_pose.north, 3)])

    incl_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in EXCLUSION_INCLUSION_VERTICES_EN
    ]
    excl_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in EXCLUSION_ZONE_VERTICES_EN
    ]
    report.metric("exclusion_inclusion_vertices_en", [list(v) for v in EXCLUSION_INCLUSION_VERTICES_EN])
    report.metric("exclusion_zone_vertices_en", [list(v) for v in EXCLUSION_ZONE_VERTICES_EN])
    upload_ok, requested_seqs, ack_type, upload_texts = upload_fence_polygons(
        master,
        [
            (MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, incl_latlon),
            (MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION, excl_latlon),
        ],
    )
    obs.upload_accepted = upload_ok
    obs.upload_item_count = len(set(requested_seqs))
    obs.upload_ack_type = ack_type
    obs.statustexts.extend(upload_texts)
    report.metric("exclusion_upload_requested_seqs", requested_seqs)
    report.metric("exclusion_upload_ack_type", ack_type)
    report.metric("exclusion_upload_statustexts", upload_texts[:10])
    report.require("exclusion_upload_required", upload_ok)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="fence")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    obs.statustexts.extend(arm_obs.statustexts)
    report.metric("exclusion_valid_arm_result", arm_res)
    report.metric("exclusion_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("exclusion_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    runner.setup_supervisor(
        max_radius_m=EXCLUSION_SUPERVISOR_RADIUS_M,
        max_altitude_m=EXCLUSION_SUPERVISOR_ALT_M,
    )
    report.check(
        "exclusion_supervisor_envelope_500",
        runner.supervisor.envelope.max_radius_m == EXCLUSION_SUPERVISOR_RADIUS_M
        and runner.supervisor.envelope.max_altitude_m == EXCLUSION_SUPERVISOR_ALT_M
        and runner.supervisor.envelope.polygon_en is None
        and not runner.supervisor.envelope.exclusion_polygons_en,
        [
            runner.supervisor.envelope.max_radius_m,
            runner.supervisor.envelope.max_altitude_m,
        ],
    )
    adapter_a.hover_speed_mps = 3.0

    # Probe software exclusion-polygon clamping on an isolated temporary supervisor
    # without altering the out-of-range main scenario supervisor.
    shifted_incl = tuple(
        (origin_pose.east + e, origin_pose.north + n)
        for e, n in EXCLUSION_INCLUSION_VERTICES_EN
    )
    shifted_excl = tuple(
        (origin_pose.east + e, origin_pose.north + n)
        for e, n in EXCLUSION_ZONE_VERTICES_EN
    )
    temp_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=EXCLUSION_SUPERVISOR_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=EXCLUSION_SUPERVISOR_ALT_M,
            polygon_en=shifted_incl,
            exclusion_polygons_en=(shifted_excl,),
            home_en=(origin_pose.east, origin_pose.north),
        )
    )
    probe_edge = temp_sup.filter(
        Command(0.0, 1.0, 0.0),
        Pose(origin_pose.east, origin_pose.north + 11.8, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=3.0,
    )
    probe_inside = temp_sup.filter(
        Command(0.0, 0.5, 0.0),
        Pose(origin_pose.east, origin_pose.north + 15.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=3.0,
    )
    obs.software_exclusion_clamp_ok = (
        probe_edge.clamped
        and "geofence_exclusion" in probe_edge.reasons
        and 0.0 < probe_edge.command.forward < 0.2
        and probe_inside.clamped
        and "geofence_exclusion" in probe_inside.reasons
        and probe_inside.command.forward == 0.0
    )
    report.metric(
        "exclusion_software_clamp_probe",
        {
            "edge_forward": round(probe_edge.command.forward, 4),
            "edge_reasons": list(probe_edge.reasons),
            "inside_forward": probe_inside.command.forward,
            "inside_reasons": list(probe_inside.reasons),
        },
    )

    def rel_en() -> tuple[float, float]:
        with runner.lock:
            pose = adapter_a.pose()
        return pose.east - origin_pose.east, pose.north - origin_pose.north

    def record_pose(de: float, dn: float) -> None:
        obs.max_abs_coord_m = max(obs.max_abs_coord_m, abs(de), abs(dn))
        if not point_in_polygon(de, dn, EXCLUSION_INCLUSION_VERTICES_EN):
            obs.all_poses_inside_inclusion = False
        if point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN):
            obs.pose_entered_exclusion_seen = True

    def tick_and_record(cmd: Command):
        safe = runner.fence_tick(cmd)
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        return safe

    # Confirm clear FENCE_STATUS and fresh SYS_STATUS directly on MavlinkAdapter over serial1.
    preflight_deadline = time.monotonic() + 8.0
    while time.monotonic() < preflight_deadline:
        tick_and_record(Command(0.0, 0.0, 0.0))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            fs_fresh = adapter_a.fence_status_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if fs is not None and fs_fresh and fs.breach_status == 0 and fs.breach_count == 0:
            obs.adapter_initial_clear_seen = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.adapter_initial_clear_seen and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)
    report.require("exclusion_initial_clear_required", obs.adapter_initial_clear_seen)

    # Fly north into the interior exclusion box while staying well inside the outer inclusion square.
    breach_t: float | None = None
    max_distance_m = 0.0
    fly_deadline = time.monotonic() + 30.0
    while time.monotonic() < fly_deadline and not obs.adapter_breach_status_seen:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = runner.fence_tick(Command(0.0, 1.0, 0.0))
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        de, dn = rel_en()
        record_pose(de, dn)
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and fs.breach_status != 0:
            obs.adapter_breach_status_seen = True
            obs.adapter_breach_type = fs.breach_type
            obs.adapter_breach_count = max(obs.adapter_breach_count, fs.breach_count)
            obs.adapter_breach_mitigation = fs.breach_mitigation
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_at_breach = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    adapter_rtl_exited = False
    while time.monotonic() < mode_deadline and not (obs.mode_rtl and obs.adapter_mode_rtl):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.adapter_mode_rtl = True
            elif obs.adapter_mode_rtl:
                adapter_rtl_exited = True
        time.sleep(0.05)
    report.timing("exclusion_mode_switch_s", time.monotonic() - (breach_t or mode_start))

    peak = max_distance_m
    return_t = time.monotonic()
    active_profile = resolve_profile(report.profile)
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if (
            fs is not None
            and fs.breach_status == 0
            and fs.breach_count >= 1
            and not point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN)
        ):
            obs.adapter_breach_cleared = True
        if (
            obs.return_decrease_m >= 2.0
            and obs.adapter_breach_cleared
            and (
                not active_profile.fence_clear_statustext
                or (
                    any(is_fence_cleared_text(t) for t in obs.statustexts)
                    and any(is_fence_cleared_text(t) for t in ad_texts)
                )
            )
        ):
            break
        time.sleep(TICK_S)
    report.timing("exclusion_return_clear_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 20.0
    while time.monotonic() < clear_deadline:
        with runner.lock:
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if obs.adapter_breach_cleared and (
            not active_profile.fence_clear_statustext
            or (
                any(is_fence_cleared_text(t) for t in obs.statustexts)
                and any(is_fence_cleared_text(t) for t in ad_texts)
            )
        ):
            break
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if (
            fs is not None
            and fs.breach_status == 0
            and fs.breach_count >= 1
            and not point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN)
        ):
            obs.adapter_breach_cleared = True
        time.sleep(0.05)

    final_de, final_dn = rel_en()
    record_pose(final_de, final_dn)
    obs.final_outside_exclusion = not point_in_polygon(final_de, final_dn, EXCLUSION_ZONE_VERTICES_EN)
    obs.final_inside_inclusion = point_in_polygon(final_de, final_dn, EXCLUSION_INCLUSION_VERTICES_EN)
    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        obs.adapter_fresh = adapter_a.fresh()
        obs.adapter_kill_reason = adapter_a.kill_reason()
        fence_status_count_s1 = transport.inbound_msg_counts.get(MSG_FENCE_STATUS, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
        statustext_count_s1 = transport.inbound_msg_counts.get(MSG_STATUSTEXT, 0)
    obs.adapter_mode_rtl = (
        obs.adapter_mode_rtl
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last and not obs.mode_rtl_exited

    report.metric("exclusion_peak_distance_m", round(peak, 3))
    report.metric("exclusion_max_abs_coord_m", round(obs.max_abs_coord_m, 3))
    report.metric("exclusion_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("exclusion_final_rel_en", [round(final_de, 3), round(final_dn, 3)])
    report.metric("exclusion_adapter_breach_type", obs.adapter_breach_type)
    report.metric("exclusion_adapter_breach_count", obs.adapter_breach_count)
    report.metric("exclusion_adapter_breach_mitigation", obs.adapter_breach_mitigation)
    report.metric("exclusion_fence_status_count_s1", fence_status_count_s1)
    report.metric("exclusion_sys_status_count_s1", sys_status_count_s1)
    report.metric("exclusion_statustext_count_s1", statustext_count_s1)
    report.metric(
        "exclusion_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("exclusion_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("exclusion_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("exclusion_statustexts", obs.statustexts[:30])
    report.metric("exclusion_adapter_statustexts", obs.adapter_statustexts[:30])
    report.metric("exclusion_last_custom_mode", obs.last_custom_mode)
    report.require(
        "exclusion_response_complete",
        evaluate_exclusion_fence_observation(
            report,
            obs,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )

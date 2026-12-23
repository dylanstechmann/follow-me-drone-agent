"""Proximity avoidance and health-gate scenarios: `avoidance` and `health_gates`."""

from __future__ import annotations

import math
import time

from follow_me.controller import Command
from follow_me.geo import haversine_m
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MAV_BATTERY_CHARGE_STATE_CRITICAL,
    MAV_BATTERY_CHARGE_STATE_LOW,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_REQUEST_MESSAGE,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_SYS_STATUS_SENSOR_PROXIMITY,
    MSG_BATTERY_STATUS,
    MSG_COMMAND_LONG,
    MSG_DISTANCE_SENSOR,
    MSG_EKF_STATUS_REPORT,
    MSG_EXTENDED_SYS_STATE,
    MSG_HOME_POSITION,
    MSG_OBSTACLE_DISTANCE,
    MSG_VIBRATION,
    MavlinkAdapter,
    MavlinkError,
    OBSTACLE_DISTANCE_BINS,
    OBSTACLE_DISTANCE_UNKNOWN_CM,
    decode_frame,
)

from ..config import (
    ALT_FENCE_SUPERVISOR_ALT_M,
    AVOIDANCE_CLIMB_TARGET_AGL_M,
    AVOIDANCE_DESCENT_TARGET_AGL_M,
    AVOIDANCE_DISARM_LIMIT_S,
    AVOIDANCE_FENCE_RADIUS_M,
    AVOIDANCE_MAX_TILT_DEG,
    AVOIDANCE_WALL_ALONG_M,
    DISTANCE_SENSOR_INTERVAL_US,
    EXTENDED_SYS_STATE_INTERVAL_US,
    FENCE_SUPERVISOR_RADIUS_M,
    HEALTH_GATES_BATT_CRT_TEST_VOLT,
    HEALTH_GATES_BATT_INTERVAL_US,
    HEALTH_GATES_BATT_LOW_TEST_VOLT,
    HEALTH_GATES_BATT_NOMINAL_VOLT,
    HEALTH_GATES_DISARM_LIMIT_S,
    HEALTH_GATES_EKF_INTERVAL_US,
    HEALTH_GATES_EKF_MAX_VAR,
    HEALTH_GATES_VIB_ACC_RND_MPS2,
    HEALTH_GATES_VIB_INTERVAL_US,
    HEALTH_GATES_VIB_MOT_MAX_HZ,
    HEALTH_GATES_VIB_TARGET_MPS2,
    HOME_LAT,
    HOME_LON,
    MAV_RESULT_ACCEPTED,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    TICK_S,
    resolve_profile,
)
from ..helpers import (
    _drain_messages,
    is_disarming_text,
    is_fence_cleared_text,
    is_proximity_prearm_text,
    virtual_wall_obstacle_bins,
)
from ..observations_advanced import (
    AvoidanceObservation,
    HealthGatesObservation,
    _ingest_avoidance_messages,
    _ingest_health_gates_messages,
    _record_health_gates_fence_status,
    evaluate_avoidance_observation,
    evaluate_health_gates_observation,
)
from ..observations_core import FailsafeObservation
from ..runtime import (
    ClearObstaclePumper,
    RcSender,
    Report,
    Runner,
)


def run_avoidance_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Prove HOME_POSITION request, PRX1_TYPE=2 proximity avoidance, downward DISTANCE_SENSOR AGL, and Report-Only fence suppression."""
    obs = AvoidanceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("avoidance_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    rtl_cm = mapping.get("RTL")
    report.require("avoidance_modes_available", guided_cm is not None and rtl_cm is not None)
    guided_mode = int(guided_cm)
    rtl_mode = int(rtl_cm)
    clear_bins = [OBSTACLE_DISTANCE_UNKNOWN_CM] * OBSTACLE_DISTANCE_BINS

    # Phase 1: Request HOME_POSITION (512 -> 242), DISTANCE_SENSOR (511 -> 132), and EXTENDED_SYS_STATE (511 -> 245).
    with runner.lock:
        t_home_req = adapter_a.now()
        adapter_a.request_message(MSG_HOME_POSITION)
    home_deadline = time.monotonic() + 6.0
    while time.monotonic() < home_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_home = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            hp = adapter_a.home_position()
            hp_fresh = adapter_a.home_position_fresh()
        if (
            ack_home is not None
            and ack_home.command == MAV_CMD_REQUEST_MESSAGE
            and ack_home.result == MAV_RESULT_ACCEPTED
            and ack_home.target_system in (0, 1)
            and ack_home.target_component in (0, 190)
            and ack_home.updated_s >= t_home_req
        ):
            obs.home_ack_accepted = True
        if hp is not None and hp_fresh and hp.updated_s >= t_home_req:
            dist_home = haversine_m(hp.lat_deg, hp.lon_deg, HOME_LAT, HOME_LON)
            obs.home_distance_m = round(dist_home, 3)
            if dist_home <= 2.0:
                obs.home_position_aligned = True
        if obs.home_ack_accepted and obs.home_position_aligned:
            break
        time.sleep(0.05)

    with runner.lock:
        t_ds_req = adapter_a.now()
        adapter_a.request_message_interval(MSG_DISTANCE_SENSOR, DISTANCE_SENSOR_INTERVAL_US)
    ds_ack_deadline = time.monotonic() + 6.0
    while time.monotonic() < ds_ack_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ds = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
        if (
            ack_ds is not None
            and ack_ds.result == MAV_RESULT_ACCEPTED
            and ack_ds.target_system in (0, 1)
            and ack_ds.target_component in (0, 190)
            and ack_ds.updated_s >= t_ds_req
        ):
            obs.distance_interval_ack_accepted = True
            break
        time.sleep(0.05)

    with runner.lock:
        t_ext_req = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_req
        ):
            obs.ext_interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if (
            ss is not None
            and ss_fresh
            and not ss.sensor_healthy(MAV_SYS_STATUS_SENSOR_PROXIMITY)
        ):
            obs.initial_proximity_unhealthy = True
        if obs.ext_interval_ack_accepted and obs.ground_landed_state_ok and obs.initial_proximity_unhealthy:
            break
        time.sleep(0.05)

    # Phase 2: Negative checked arming without proximity data -> stream OBSTACLE_DISTANCE -> positive checked arming & takeoff.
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
    _drain_messages(master)
    neg_obs = FailsafeObservation(marker="proximity")
    neg_res, neg_armed = runner.arm_checked(obs=neg_obs, phase="negative")
    obs.negative_arm_result = neg_res
    obs.negative_armed = neg_armed
    with runner.lock:
        adapter_a.poll()
        ad_neg_texts = [entry.text for entry in adapter_a.status_texts()]
    obs.negative_arm_prearm_text = any(
        is_proximity_prearm_text(t) for t in (*neg_obs.statustexts, *ad_neg_texts)
    )
    report.metric("avoidance_negative_arm_result", neg_res)
    report.metric("avoidance_negative_arm_texts", neg_obs.statustexts[:10])

    # Stream clear OBSTACLE_DISTANCE until proximity sensor reports healthy in SYS_STATUS, then arm and take off.
    pumper = ClearObstaclePumper(adapter_a, runner.lock, interval_s=0.1)
    pumper.start()
    try:
        prx_deadline = time.monotonic() + 6.0
        while time.monotonic() < prx_deadline:
            with runner.lock:
                adapter_a.poll()
                ss = adapter_a.sys_status()
                ss_fresh = adapter_a.sys_status_fresh()
            if (
                ss is not None
                and ss_fresh
                and ss.sensor_healthy(MAV_SYS_STATUS_SENSOR_PROXIMITY)
            ):
                obs.proximity_healthy_after_stream = True
                break
            time.sleep(0.05)

        pos_obs = FailsafeObservation(marker="avoidance")
        arm_res, arm_armed = runner.arm_checked(obs=pos_obs, phase="clear")
        rc.neutral = False
        obs.valid_arm_result = arm_res
        obs.valid_armed = arm_armed
        report.metric("avoidance_valid_arm_result", arm_res)
        report.require("avoidance_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
        runner.takeoff()
    finally:
        rc.neutral = False
        pumper.stop()
    report.check("avoidance_pumper_error_none", pumper.error is None, pumper.error)

    # Confirm IN_AIR and downward DISTANCE_SENSOR alignment at ~5 m hover.
    hover_deadline = time.monotonic() + 6.0
    while time.monotonic() < hover_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            rng_m = adapter_a.downward_range_m()
            alt_m = adapter_a.altitude_m()
            att = adapter_a.attitude()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.hover_rangefinder_m = round(rng_m, 3)
            if abs(rng_m - alt_m) <= 0.6 and 4.0 <= rng_m <= 6.0:
                obs.hover_rangefinder_aligned = True
        if obs.in_air_landed_state_ok and obs.hover_rangefinder_aligned and obs.attitude_state_seen:
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.climb_speed_mps = 1.2
        adapter_a.hover_speed_mps = 2.0

    # Phase 3: Live 3D vertical climb/descent tracked by real downward DISTANCE_SENSOR + min_ground_clearance_m floor probe.
    wide_env = SafetyEnvelope(
        max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
        min_altitude_m=1.5,
        max_altitude_m=ALT_FENCE_SUPERVISOR_ALT_M,
        home_en=(home_pose.east, home_pose.north),
    )
    vert_sup = SafetySupervisor(
        wide_env,
        min_ground_clearance_m=2.0,
        max_tilt_deg=AVOIDANCE_MAX_TILT_DEG,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    climb_deadline = time.monotonic() + 8.0
    while time.monotonic() < climb_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            safe_v = vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, 1.0), now=adapter_a.now())
            rng_m = adapter_a.downward_range_m()
            att = adapter_a.attitude()
        if safe_v.clamped or safe_v.kill_latched:
            obs.vertical_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.peak_rangefinder_m = max(obs.peak_rangefinder_m, rng_m)
            if rng_m >= AVOIDANCE_CLIMB_TARGET_AGL_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    descent_deadline = time.monotonic() + 8.0
    while time.monotonic() < descent_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            safe_v = vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, -1.0), now=adapter_a.now())
            rng_m = adapter_a.downward_range_m()
            att = adapter_a.attitude()
        if safe_v.clamped or safe_v.kill_latched:
            obs.vertical_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.post_descent_rangefinder_m = round(rng_m, 3)
            if rng_m <= AVOIDANCE_DESCENT_TARGET_AGL_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    # Settle vertical motion briefly and run live temporary min_ground_clearance_m floor clamp probe.
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
        cur_agl = adapter_a.downward_range_m()
        if cur_agl is not None:
            floor_probe = SafetySupervisor(wide_env, min_ground_clearance_m=cur_agl + 1.0)
            mark_dn = len(transport.sent_log)
            s_dn = floor_probe.step_adapter(adapter_a, Command(0.0, 0.0, -0.5), now=adapter_a.now())
            dn_frames = runner.id84_since(mark_dn)
            mark_up = len(transport.sent_log)
            s_up = floor_probe.step_adapter(adapter_a, Command(0.0, 0.0, 0.5), now=adapter_a.now())
            up_frames = runner.id84_since(mark_up)
            if (
                s_dn.clamped
                and s_dn.command.climb == 0.0
                and "ground_clearance_floor" in s_dn.reasons
                and dn_frames
                and all(f["vz"] == 0.0 for _s, _d, f in dn_frames)
            ):
                obs.ground_clearance_clamp_blocked_down = True
            if (
                not s_up.clamped
                and s_up.command.climb == 0.5
                and up_frames
                and all(f["vz"] < 0.0 for _s, _d, f in up_frames)
            ):
                obs.ground_clearance_clamp_allowed_up = True

    # Phase 4: Autopilot-enforced MAVLink proximity avoidance against a virtual wall at 10 m along heading.
    wh = math.radians(home_pose.heading_deg)
    hx = math.sin(wh)
    hy = math.cos(wh)
    wide_sup = SafetySupervisor(wide_env)
    with runner.lock:
        obs_before = transport.outbound_msg_counts.get(MSG_OBSTACLE_DISTANCE, 0)
    wall_start = time.monotonic()
    wall_deadline = wall_start + 11.0
    last_along = 0.0
    last_perp = AVOIDANCE_WALL_ALONG_M
    while time.monotonic() < wall_deadline:
        with runner.lock:
            pose = adapter_a.pose()
            wall_bins, perp_dist = virtual_wall_obstacle_bins(
                pose,
                home_pose.east,
                home_pose.north,
                home_pose.heading_deg,
                AVOIDANCE_WALL_ALONG_M,
            )
            adapter_a.send_obstacle_distance(wall_bins)
            safe_w = wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            pose_after = adapter_a.pose()
            att = adapter_a.attitude()
        if safe_w.clamped or safe_w.kill_latched:
            obs.wall_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        last_along = (pose_after.east - home_pose.east) * hx + (pose_after.north - home_pose.north) * hy
        last_perp = AVOIDANCE_WALL_ALONG_M - last_along
        obs.max_along_with_wall_m = max(obs.max_along_with_wall_m, last_along)
        _drain_messages(master)
        time.sleep(0.1)
    obs.final_along_with_wall_m = last_along
    with runner.lock:
        obs.outbound_obstacle_frames = (
            transport.outbound_msg_counts.get(MSG_OBSTACLE_DISTANCE, 0) - obs_before
        )

    # Software min_obstacle_distance_m probe against live perpendicular distance to the virtual wall.
    live_obs_dist = max(0.5, last_perp)
    obs_probe = SafetySupervisor(wide_env, min_obstacle_distance_m=live_obs_dist + 1.0)
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        mark_obs = len(transport.sent_log)
        s_fwd = obs_probe.step_adapter(
            adapter_a,
            Command(0.2, 0.8, 0.0),
            now=adapter_a.now(),
            forward_obstacle_m=live_obs_dist,
        )
        fwd_frames = runner.id84_since(mark_obs)
        mark_back = len(transport.sent_log)
        s_back = obs_probe.step_adapter(
            adapter_a,
            Command(0.2, -0.5, 0.0),
            now=adapter_a.now(),
            forward_obstacle_m=live_obs_dist,
        )
        back_frames = runner.id84_since(mark_back)
    if (
        s_fwd.clamped
        and s_fwd.command.forward == 0.0
        and abs(s_fwd.command.yaw - 0.2) <= 1e-6
        and "obstacle_proximity" in s_fwd.reasons
        and bool(fwd_frames)
        and all(
            f["vx"] == 0.0
            and abs(f["yaw_rate"] - math.radians(0.2 * adapter_a.yaw_rate_dps)) <= 1e-4
            for _s, _d, f in fwd_frames
        )
    ):
        obs.software_obstacle_clamp_blocked_fwd = True
    if (
        not s_back.clamped
        and abs(s_back.command.forward - (-0.5)) <= 1e-6
        and bool(back_frames)
        and all(f["vx"] < 0.0 for _s, _d, f in back_frames)
    ):
        obs.software_obstacle_clamp_allowed_back = True

    # Phase 5: Clear wall, fly across 15 m Report-Only circle fence (FENCE_ACTION=0), prove live SafetySupervisor(suppress_on_fence_breach=True), then RTL & auto-disarm.
    with runner.lock:
        adapter_a.hover_speed_mps = 3.0
    breach_deadline = time.monotonic() + 20.0
    report_only_left_guided = False
    while time.monotonic() < breach_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            pose = adapter_a.pose()
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        rad_now = math.hypot(pose.east - home_pose.east, pose.north - home_pose.north)
        obs.report_only_max_radius_m = max(obs.report_only_max_radius_m, rad_now)
        if ap_now is not None and ap_now.custom_mode != guided_mode:
            report_only_left_guided = True
        if fs is not None and fs.breach_status != 0:
            obs.report_only_breach_seen = True
            obs.report_only_breach_type = fs.breach_type
            obs.report_only_breach_mitigation = fs.breach_mitigation
            obs.report_only_breach_count = max(obs.report_only_breach_count, fs.breach_count)
            if ap_now is not None and ap_now.custom_mode == guided_mode and not report_only_left_guided:
                obs.report_only_stayed_guided = True
            else:
                obs.report_only_stayed_guided = False
            if obs.report_only_stayed_guided and obs.report_only_max_radius_m >= AVOIDANCE_FENCE_RADIUS_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    # Step live SafetySupervisor(suppress_on_fence_breach=True) while breached in GUIDED!
    fence_gate_sup = SafetySupervisor(
        wide_env,
        suppress_on_fence_breach=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        mark_fg = len(transport.sent_log)
        s_fg = fence_gate_sup.step_adapter(adapter_a, Command(0.2, 0.6, 0.1), now=adapter_a.now())
        fg_frames = runner.id84_since(mark_fg)
        ap_fg = adapter_a.autopilot_state()
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    if ap_fg is None or ap_fg.custom_mode != guided_mode:
        report_only_left_guided = True
        obs.report_only_stayed_guided = False
    if (
        s_fg.clamped
        and s_fg.command == Command(0.0, 0.0, 0.0)
        and "autopilot_fence_breach" in s_fg.reasons
        and bool(fg_frames)
        and all(runner.all_zero(f) for _s, _d, f in fg_frames)
    ):
        obs.software_fence_breach_suppressed = True

    # Request RTL via bridge, observe breach clear, descent, touchdown, and persistent auto-disarm.
    with runner.lock:
        t_rtl_cmd = adapter_a.now()
        t_rtl_wall = time.monotonic()
        adapter_a.request_return_to_launch()
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    rtl_deadline = t_rtl_wall + AVOIDANCE_DISARM_LIMIT_S + 10.0
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap_now = adapter_a.autopilot_state()
            fs_now = adapter_a.fence_status()
            pose_now = adapter_a.pose()
            ext_now = adapter_a.extended_sys_state()
            alt_now = adapter_a.altitude_m()
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_rtl_cmd
            ]
        if (
            not obs.rtl_ack_accepted
            and ack_rtl is not None
            and ack_rtl.result == MAV_RESULT_ACCEPTED
            and ack_rtl.target_system in (0, 1)
            and ack_rtl.target_component in (0, 190)
            and ack_rtl.updated_s >= t_rtl_cmd
        ):
            obs.rtl_ack_accepted = True
            obs.rtl_ack_s = time.monotonic() - t_rtl_wall
        if (
            fs_now is not None
            and fs_now.updated_s >= t_rtl_cmd
            and fs_now.breach_status == 0
            and fs_now.breach_count >= 1
            and obs.report_only_breach_seen
            and pose_now is not None
            and math.hypot(pose_now.east - home_pose.east, pose_now.north - home_pose.north)
            < AVOIDANCE_FENCE_RADIUS_M
        ):
            obs.rtl_breach_cleared = True
        if any(is_fence_cleared_text(t) for t in ad_texts):
            obs.rtl_statustext_cleared = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.rtl_mode_adapter = True
            elif obs.rtl_mode_adapter:
                adapter_rtl_exited = True
            if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_avoidance_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            phase="rtl",
            t0=t_rtl_wall,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(0.1)

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.rtl_mode_stays_rtl = (
        obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    )
    obs.rtl_mode_adapter = (
        obs.rtl_mode_adapter
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == rtl_mode
    )

    if obs.rtl_ack_s is not None:
        report.timing("avoidance_rtl_ack_s", obs.rtl_ack_s)
    if obs.disarm_time_s is not None:
        report.timing("avoidance_auto_disarm_s", obs.disarm_time_s)
    report.metric("avoidance_home_distance_m", obs.home_distance_m)
    report.metric("avoidance_hover_rangefinder_m", obs.hover_rangefinder_m)
    report.metric("avoidance_peak_rangefinder_m", round(obs.peak_rangefinder_m, 3))
    report.metric("avoidance_post_descent_rangefinder_m", obs.post_descent_rangefinder_m)
    report.metric("avoidance_max_tilt_deg", round(obs.max_tilt_observed_deg, 2))
    report.metric("avoidance_outbound_obstacle_frames", obs.outbound_obstacle_frames)
    report.metric("avoidance_max_along_with_wall_m", round(obs.max_along_with_wall_m, 3))
    report.metric("avoidance_final_along_with_wall_m", round(obs.final_along_with_wall_m, 3))
    report.metric("avoidance_report_only_max_radius_m", round(obs.report_only_max_radius_m, 3))
    report.metric("avoidance_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("avoidance_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("avoidance_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("avoidance_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("avoidance_statustexts", obs.statustexts[-30:])
    report.metric("avoidance_adapter_statustexts", obs.adapter_statustexts[-30:])
    active_profile = resolve_profile(report.profile)
    report.require(
        "avoidance_response_complete",
        evaluate_avoidance_observation(
            report,
            obs,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def run_health_gates_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Exercise live BATTERY_STATUS (147), EKF_STATUS_REPORT (193), and VIBRATION (241) health gates."""
    obs = HealthGatesObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    land_mode = modes.get("LAND")
    obs.modes_available = guided_mode is not None and land_mode is not None
    report.require("health_gates_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and land_mode is not None
    obs.guided_custom_mode = guided_mode

    # Phase 1: Explicitly request IDs 147, 193, 241, 245 via MAV_CMD_SET_MESSAGE_INTERVAL
    # while leaving SR1_EXTRA3=0 untouched on all existing scenarios.
    all_interval_acks = True
    for msgid, interval_us in (
        (MSG_BATTERY_STATUS, HEALTH_GATES_BATT_INTERVAL_US),
        (MSG_EKF_STATUS_REPORT, HEALTH_GATES_EKF_INTERVAL_US),
        (MSG_VIBRATION, HEALTH_GATES_VIB_INTERVAL_US),
        (MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US),
    ):
        with runner.lock:
            t_req = adapter_a.now()
            adapter_a.request_message_interval(msgid, interval_us)
        acked = False
        ack_deadline = time.monotonic() + 4.0
        while time.monotonic() < ack_deadline:
            with runner.lock:
                adapter_a.poll()
                ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            if (
                ack is not None
                and ack.result == MAV_RESULT_ACCEPTED
                and ack.target_system in (0, 1)
                and ack.target_component in (0, 190)
                and ack.updated_s >= t_req
            ):
                acked = True
                break
            _record_health_gates_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_interval_acks = False
    obs.interval_acks_accepted = all_interval_acks

    # Wait for fresh baseline BATTERY_STATUS (id=0), EKF_STATUS_REPORT, VIBRATION, and ON_GROUND state.
    base_deadline = time.monotonic() + 10.0
    while time.monotonic() < base_deadline:
        with runner.lock:
            adapter_a.poll()
            bs = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            ekf = adapter_a.ekf_status()
            ekf_fresh = adapter_a.ekf_status_fresh()
            vib = adapter_a.vibration()
            vib_fresh = adapter_a.vibration_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        if bs is not None and bs_fresh and bs.is_healthy and bs.pack_voltage_v is not None:
            obs.baseline_battery_ok = True
            obs.baseline_battery_voltage_v = bs.pack_voltage_v
            obs.baseline_battery_remaining_pct = bs.battery_remaining_pct
        if ekf is not None and ekf_fresh and ekf.is_healthy:
            obs.baseline_ekf_healthy = True
            obs.baseline_ekf_max_variance = ekf.max_variance
        if vib is not None and vib_fresh:
            obs.baseline_vibration_seen = True
            obs.baseline_vibration_max_mps2 = vib.max_vibration_mps2
            obs.baseline_vibration_clipping = vib.total_clipping
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            obs.ground_landed_state_seen
            and obs.baseline_battery_ok
            and obs.baseline_ekf_healthy
            and obs.baseline_vibration_seen
        ):
            break
        time.sleep(0.1)

    # Checked arming (neutral throttle first) and takeoff to ~5 m GUIDED hover.
    runner.guided()
    rc.neutral = True
    rc_wait = time.monotonic() + 5.0
    while time.monotonic() < rc_wait:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="health_gates")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("health_gates_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.hover_speed_mps = 1.0
    wide_env = SafetyEnvelope(
        max_radius_m=500.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        home_en=(home_pose.east, home_pose.north),
    )

    # Confirm all Wave 10 health gates PASS unclamped during healthy GUIDED hover.
    healthy_sup = SafetySupervisor(
        wide_env,
        require_ekf_healthy=True,
        max_ekf_variance=HEALTH_GATES_EKF_MAX_VAR,
        require_battery_ok=True,
        min_battery_remaining_pct=50,
        max_vibration_mps2=30.0,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    with runner.lock:
        mark_ok = len(transport.sent_log)
        safe_ok = healthy_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        ok_frames = runner.id84_since(mark_ok)
    if (
        not safe_ok.clamped
        and not safe_ok.kill_latched
        and abs(safe_ok.command.forward - 0.4) <= 1e-6
        and bool(ok_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in ok_frames)
    ):
        obs.healthy_command_passed = True

    # Phase 2: Live VIBRATION (241) elevation via SIM_VIB_MOT_MAX + SIM_ACC1_RND
    # (AP_InertialSensor_SITL multiplies motor-harmonic sin(phase) by accel_noise[0])
    # and deterministic max_vibration_mps2 pass/clamp verification.
    vib_mot_val = runner.set_param(
        "SIM_VIB_MOT_MAX", HEALTH_GATES_VIB_MOT_MAX_HZ, PARAM_TYPE_REAL32
    )
    vib_acc_val = runner.set_param(
        "SIM_ACC1_RND", HEALTH_GATES_VIB_ACC_RND_MPS2, PARAM_TYPE_REAL32
    )
    obs.sim_vib_set = (
        vib_mot_val is not None
        and abs(vib_mot_val - HEALTH_GATES_VIB_MOT_MAX_HZ) <= 0.1
        and vib_acc_val is not None
        and abs(vib_acc_val - HEALTH_GATES_VIB_ACC_RND_MPS2) <= 0.1
    )
    vib_deadline = time.monotonic() + 8.0
    elevated_vib = 0.0
    while time.monotonic() < vib_deadline:
        with runner.lock:
            adapter_a.poll()
            vib = adapter_a.vibration()
            vib_fresh = adapter_a.vibration_fresh()
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if vib is not None and vib_fresh and vib.max_vibration_mps2 >= HEALTH_GATES_VIB_TARGET_MPS2:
            elevated_vib = vib.max_vibration_mps2
            break
        if vib is not None and vib_fresh:
            elevated_vib = max(elevated_vib, vib.max_vibration_mps2)
        time.sleep(0.1)
    with runner.lock:
        adapter_a.poll()
        vib_probe = adapter_a.vibration()
        vib_cur = (
            vib_probe.max_vibration_mps2
            if vib_probe is not None and adapter_a.vibration_fresh()
            else elevated_vib
        )
        obs.elevated_vibration_max_mps2 = max(elevated_vib, vib_cur)
        if vib_cur > 0.0:
            vib_pass_sup = SafetySupervisor(wide_env, max_vibration_mps2=vib_cur + 5.0)
            vib_clamp_sup = SafetySupervisor(wide_env, max_vibration_mps2=vib_cur * 0.5)
            s_vp = vib_pass_sup.step_adapter(
                adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now()
            )
            mark_vc = len(transport.sent_log)
            s_vc = vib_clamp_sup.step_adapter(
                adapter_a, Command(0.2, 0.5, 0.0), now=adapter_a.now()
            )
            vc_frames = runner.id84_since(mark_vc)
            if not s_vp.clamped and abs(s_vp.command.forward - 0.3) <= 1e-6:
                obs.vibration_gate_passed_above = True
            if (
                s_vc.clamped
                and s_vc.command == Command(0.0, 0.0, 0.0)
                and "excessive_vibration" in s_vc.reasons
                and bool(vc_frames)
                and all(runner.all_zero(f) for _s, _d, f in vc_frames)
            ):
                obs.vibration_gate_clamped_below = True
    vib_mot_reset = runner.set_param("SIM_VIB_MOT_MAX", 0.0, PARAM_TYPE_REAL32)
    vib_acc_reset = runner.set_param("SIM_ACC1_RND", 0.0, PARAM_TYPE_REAL32)
    obs.sim_vib_restored = (
        vib_mot_reset is not None
        and abs(vib_mot_reset) <= 0.1
        and vib_acc_reset is not None
        and abs(vib_acc_reset) <= 0.1
    )

    # Phase 3: Live BATTERY_STATUS (147) OK -> LOW -> CRITICAL via SIM_BATT_VOLTAGE + battery gates.
    # Brief hover until battery_remaining_pct drops strictly below 100% (BATT_CAPACITY=500 mAh).
    rem_deadline = time.monotonic() + 8.0
    while time.monotonic() < rem_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_now.battery_remaining_pct is not None
            and bs_now.battery_remaining_pct < 100
        ):
            break
        time.sleep(0.2)

    low_val = runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_LOW_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_low_set = (
        low_val is not None and abs(low_val - HEALTH_GATES_BATT_LOW_TEST_VOLT) <= 0.05
    )
    batt_low_deadline = time.monotonic() + 10.0
    while time.monotonic() < batt_low_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_fresh
            and bs_now.charge_state == MAV_BATTERY_CHARGE_STATE_LOW
            and not bs_now.is_healthy
            and bs_now.is_low_or_worse
            and bs_now.pack_voltage_v is not None
        ):
            obs.battery_low_state_seen = True
            obs.battery_low_voltage_v = bs_now.pack_voltage_v
            live_rem = bs_now.battery_remaining_pct
            batt_ok_sup = SafetySupervisor(wide_env, require_battery_ok=True)
            with runner.lock:
                mark_bo = len(transport.sent_log)
                s_bo = batt_ok_sup.step_adapter(
                    adapter_a, Command(0.2, 0.6, 0.0), now=adapter_a.now()
                )
                bo_frames = runner.id84_since(mark_bo)
            if (
                s_bo.clamped
                and s_bo.command == Command(0.0, 0.0, 0.0)
                and "battery_status_unhealthy" in s_bo.reasons
                and bool(bo_frames)
                and all(runner.all_zero(f) for _s, _d, f in bo_frames)
            ):
                obs.battery_ok_gate_clamped = True
            if live_rem is not None:
                rem_pass_sup = SafetySupervisor(
                    wide_env, min_battery_remaining_pct=max(0, live_rem - 2)
                )
                rem_clamp_thresh = min(100, live_rem + 1)
                rem_clamp_sup = SafetySupervisor(
                    wide_env, min_battery_remaining_pct=rem_clamp_thresh
                )
                with runner.lock:
                    s_rp = rem_pass_sup.step_adapter(
                        adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now()
                    )
                    mark_rc = len(transport.sent_log)
                    s_rc = rem_clamp_sup.step_adapter(
                        adapter_a, Command(0.2, 0.5, 0.0), now=adapter_a.now()
                    )
                    rc_frames = runner.id84_since(mark_rc)
                if not s_rp.clamped and abs(s_rp.command.forward - 0.3) <= 1e-6:
                    obs.battery_remaining_gate_passed = True
                if (
                    live_rem < rem_clamp_thresh
                    and s_rc.clamped
                    and s_rc.command == Command(0.0, 0.0, 0.0)
                    and "battery_remaining_low" in s_rc.reasons
                    and bool(rc_frames)
                    and all(runner.all_zero(f) for _s, _d, f in rc_frames)
                ):
                    obs.battery_remaining_gate_clamped = True
            break
        time.sleep(0.1)

    crt_val = runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_CRT_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_crt_set = (
        crt_val is not None and abs(crt_val - HEALTH_GATES_BATT_CRT_TEST_VOLT) <= 0.05
    )
    batt_crt_deadline = time.monotonic() + 10.0
    while time.monotonic() < batt_crt_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_fresh
            and bs_now.charge_state == MAV_BATTERY_CHARGE_STATE_CRITICAL
            and not bs_now.is_healthy
            and bs_now.is_low_or_worse
            and bs_now.pack_voltage_v is not None
        ):
            obs.battery_crt_state_seen = True
            obs.battery_crt_voltage_v = bs_now.pack_voltage_v
            break
        time.sleep(0.1)
    runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_NOMINAL_VOLT, PARAM_TYPE_REAL32)

    # Phase 4: Live EKF_STATUS_REPORT (193) degradation via SIM_GPS_DISABLE=1 with
    # FS_EKF_ACTION=2 (AltHold) so ArduCopter cannot autonomously switch GUIDED -> LAND,
    # proving SafetySupervisor(require_ekf_healthy=True, max_ekf_variance=0.5,
    # escalate_on_ekf_unhealthy=True) drives GUIDED -> LAND via MAV_CMD_NAV_LAND.
    with runner.lock:
        gp_pre = adapter_a.global_position()
        obs.altitude_before_ekf_m = (
            gp_pre.relative_alt_m if gp_pre is not None else adapter_a.altitude_m()
        )
        cmd_long_mark = len(transport.sent_log)
        t_ekf_adapter = adapter_a.now()
    ekf_sup = SafetySupervisor(
        wide_env,
        require_ekf_healthy=True,
        max_ekf_variance=HEALTH_GATES_EKF_MAX_VAR,
        escalate_on_ekf_unhealthy=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        land_custom_mode=land_mode,
    )
    _record_health_gates_fence_status(
        obs, _drain_messages(master), target_system=master.target_system
    )
    t_ekf_wall = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("health_gates_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    post_degrade_mark: int | None = None
    ekf_deadline = t_ekf_wall + HEALTH_GATES_DISARM_LIMIT_S + 25.0
    step_idx = 0
    while time.monotonic() < ekf_deadline:
        # Gentle oscillating setpoint stays near home while exciting EKF horizontal innovations.
        fwd_cmd = 0.3 if (step_idx // 6) % 2 == 0 else -0.3
        step_idx += 1
        with runner.lock:
            now = adapter_a.now()
            was_land_latched = ekf_sup.land_requested
            ap_before = adapter_a.autopilot_state()
            mark_step = len(transport.sent_log)
            safe_e = ekf_sup.step_adapter(adapter_a, Command(0.0, fwd_cmd, 0.0), now=now)
            if not was_land_latched and ekf_sup.land_requested and obs.mode_before_land_cmd is None:
                obs.mode_before_land_cmd = ap_before.custom_mode if ap_before is not None else None
            ekf_now = adapter_a.ekf_status()
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            alt_now = (
                gp_now.relative_alt_m if gp_now is not None else adapter_a.altitude_m()
            )
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_ekf_adapter
            ]
        _record_health_gates_fence_status(
            obs, [], target_system=master.target_system, fence_status=fs_now
        )
        if ekf_now is not None and (
            not ekf_now.is_healthy or ekf_now.max_variance > HEALTH_GATES_EKF_MAX_VAR
        ):
            obs.ekf_degraded_seen = True
            if obs.ekf_degraded_max_variance is None:
                obs.ekf_degraded_max_variance = ekf_now.max_variance
            else:
                obs.ekf_degraded_max_variance = max(
                    obs.ekf_degraded_max_variance, ekf_now.max_variance
                )
            obs.ekf_degraded_flags = ekf_now.flags
        if ekf_sup.land_requested:
            obs.ekf_supervisor_land_latched = True
            if post_degrade_mark is None:
                post_degrade_mark = mark_step
        if "ekf_unhealthy_land_requested" in safe_e.reasons:
            obs.ekf_supervisor_land_reason_seen = True
        if ekf_sup.escalation_confirmed:
            obs.ekf_escalation_confirmed = True
        if (
            not obs.ekf_land_ack_accepted
            and ack_land is not None
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_ekf_adapter
        ):
            obs.ekf_land_ack_accepted = True
        if obs.ekf_supervisor_land_latched:
            obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
            obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any("ekf failsafe" in t.lower() for t in ad_texts):
            obs.ekf_failsafe_text_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_health_gates_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_ekf_wall,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    land_cmds = 0
    with runner.lock:
        sent_since_ekf = list(transport.sent_log)[cmd_long_mark:]
        post_frames = [] if post_degrade_mark is None else runner.id84_since(post_degrade_mark)
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        fs_final = adapter_a.fence_status()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
    _record_health_gates_fence_status(
        obs, [], target_system=master.target_system, fence_status=fs_final
    )
    for _ts, dgram in sent_since_ekf:
        try:
            fr = decode_frame(dgram)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
            land_cmds += 1
    obs.ekf_land_cmd_sent = land_cmds >= 1
    obs.post_degrade_setpoints_zero = bool(post_frames) and all(
        runner.all_zero(f) for _s, _d, f in post_frames
    )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.disarm_s is not None:
        report.timing("health_gates_auto_disarm_s", obs.disarm_s)
    report.metric("health_gates_baseline_battery_v", obs.baseline_battery_voltage_v)
    report.metric("health_gates_baseline_battery_rem_pct", obs.baseline_battery_remaining_pct)
    report.metric("health_gates_baseline_ekf_max_var", obs.baseline_ekf_max_variance)
    report.metric("health_gates_baseline_vib_max_mps2", obs.baseline_vibration_max_mps2)
    report.metric("health_gates_elevated_vib_max_mps2", obs.elevated_vibration_max_mps2)
    report.metric("health_gates_battery_low_v", obs.battery_low_voltage_v)
    report.metric("health_gates_battery_crt_v", obs.battery_crt_voltage_v)
    report.metric("health_gates_ekf_degraded_max_var", obs.ekf_degraded_max_variance)
    report.metric("health_gates_ekf_degraded_flags", obs.ekf_degraded_flags)
    report.metric("health_gates_mode_before_land_cmd", obs.mode_before_land_cmd)
    report.metric("health_gates_ekf_failsafe_text_seen", obs.ekf_failsafe_text_seen)
    report.metric("health_gates_no_fence_breach", obs.no_fence_breach)
    report.metric("health_gates_ekf_land_cmds_sent", land_cmds)
    report.metric("health_gates_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("health_gates_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("health_gates_statustexts", obs.statustexts[-25:])
    report.metric("health_gates_adapter_statustexts", obs.adapter_statustexts[-25:])
    report.require(
        "health_gates_response_complete", evaluate_health_gates_observation(report, obs)
    )

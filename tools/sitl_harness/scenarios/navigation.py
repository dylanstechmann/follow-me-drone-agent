"""Dynamic navigation scenarios: windy turning/stopping `dynamic_rtl` and `gnss_land`."""

from __future__ import annotations

import math
import time

from follow_me.companion import CompanionFix, companion_estimate, offset_estimate
from follow_me.context import Conditions
from follow_me.controller import Command
from follow_me.council import Council
from follow_me.fusion import Reading
from follow_me.geo import haversine_m
from follow_me.mode import Mode, ModeMachine
from follow_me.places import Place, active_places, combined_attention
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_EXTENDED_SYS_STATE,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MSG_SYS_STATUS,
    MavlinkAdapter,
    MavlinkError,
    decode_frame,
)

from ..config import (
    COMBINED_HEADING_TOL_DEG,
    DYNAMIC_RTL_DEAD_RECKON_S,
    DYNAMIC_RTL_DISARM_LIMIT_S,
    DYNAMIC_RTL_RETURN_HOME_S,
    DYNAMIC_RTL_STOP_DURATION_S,
    DYNAMIC_RTL_TURN_DURATION_S,
    EXTENDED_SYS_STATE_INTERVAL_US,
    FENCE_ALT_MAX_M,
    FENCE_RADIUS_M,
    GNSS_LAND_DISARM_LIMIT_S,
    GNSS_LAND_EKF_RESPONSE_LIMIT_S,
    GNSS_LAND_MIN_MOTION_M,
    GNSS_LAND_PLACE_CAMERA_FACTOR,
    HOME_HEADING_DEG,
    HOME_LAT,
    HOME_LON,
    MAV_RESULT_ACCEPTED,
    PARAM_TYPE_INT8,
    TICK_S,
)
from ..helpers import (
    _drain_messages,
    _is_autopilot_msg,
    angular_diff_deg,
    dynamic_rider_position,
    en_to_latlon,
    fence_status_fields,
    is_disarming_text,
    is_ekf_failsafe_text,
)
from ..observations_advanced import (
    GnssLandObservation,
    _ingest_gnss_land_messages,
    evaluate_gnss_land_observation,
)
from ..observations_core import (
    DynamicRtlObservation,
    FailsafeObservation,
    _ingest_dynamic_rtl_messages,
    evaluate_dynamic_rtl_observation,
)
from ..runtime import RcSender, Report, Runner


def run_dynamic_rtl_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Fly live Council(follow_filtered=True) under wind/turning then sensor-dropout mission RTL."""
    obs = DynamicRtlObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("dynamic_rtl_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("dynamic_rtl_guided_mode_available", guided_custom_mode is not None)
    report.require("dynamic_rtl_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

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
    arm_obs = FailsafeObservation(marker="wind")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("dynamic_rtl_valid_arm_result", arm_res)
    report.metric("dynamic_rtl_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("dynamic_rtl_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    with runner.lock:
        home_pose = adapter_a.pose()
        ss_init = adapter_a.sys_status()
        ss_init_fresh = adapter_a.sys_status_fresh()
    takeoff_heading = home_pose.heading_deg
    report.metric("dynamic_rtl_home_en", [round(home_pose.east, 3), round(home_pose.north, 3)])
    report.metric("dynamic_rtl_takeoff_heading_deg", round(takeoff_heading, 3))
    report.metric("dynamic_rtl_dead_reckon_s", DYNAMIC_RTL_DEAD_RECKON_S)
    report.metric("dynamic_rtl_return_home_s", DYNAMIC_RTL_RETURN_HOME_S)
    if (
        ss_init is not None
        and ss_init_fresh
        and ss_init.voltage_battery_v is not None
        and ss_init.voltage_battery_v > 0.0
    ):
        obs.adapter_sys_status_seen = True

    council = Council(
        machine=ModeMachine(
            dead_reckon_s=DYNAMIC_RTL_DEAD_RECKON_S,
            return_home_s=DYNAMIC_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
    )
    obs.follow_filtered_enabled = council.follow_filtered
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    def record_mode(mode_value: str) -> None:
        if not obs.escalation_order or obs.escalation_order[-1] != mode_value:
            obs.escalation_order.append(mode_value)

    def check_adapter_fence() -> None:
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and (fs.breach_status != 0 or fs.breach_count > 0):
            obs.no_fence_breach = False

    # Phase 1: Turning + stopping rider under SIM_WIND_SPD / SIM_WIND_TURB with follow_filtered=True.
    _drain_messages(master)
    last_command: Command | None = None
    follow_no_clamp = True
    follow_no_kill = True
    follow_duration = DYNAMIC_RTL_TURN_DURATION_S + DYNAMIC_RTL_STOP_DURATION_S
    follow_start = time.monotonic()
    next_t = follow_start
    while time.monotonic() - follow_start < follow_duration:
        elapsed = time.monotonic() - follow_start
        rider_e, rider_n, stopped = dynamic_rider_position(
            elapsed, home_pose.east, home_pose.north, takeoff_heading
        )
        mark = len(transport.sent_log)
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            est = offset_estimate(
                rider_e - pose.east, rider_n - pose.north, 1.0, pose.heading_deg
            )
            reading = Reading("phone_gnss", est, age_s=0.0)
            result = council.tick([reading], Conditions(), now=now, pose=pose)
            if result.hold_last_command and last_command is not None:
                command = last_command
            else:
                command = result.command
                last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            ss_now = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
            kill_reason_now = adapter_a.kill_reason()
        if (
            ss_now is not None
            and ss_fresh
            and ss_now.voltage_battery_v is not None
            and ss_now.voltage_battery_v > 0.0
        ):
            obs.adapter_sys_status_seen = True
        record_mode(result.mode.value)
        if result.mode is Mode.TRACKING:
            obs.tracking_mode_seen = True
        if stopped and elapsed >= follow_duration - 2 * TICK_S:
            obs.stop_phase_completed = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        obs.max_yaw_change_deg = max(
            obs.max_yaw_change_deg, angular_diff_deg(pose_after.heading_deg, takeoff_heading)
        )
        for _stamp, _datagram, fields in runner.id84_since(mark):
            obs.max_abs_yaw_rate_rps = max(obs.max_abs_yaw_rate_rps, abs(fields["yaw_rate"]))
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            follow_no_clamp = False
        if safe.kill_latched or kill_reason_now is not None:
            follow_no_kill = False
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        check_adapter_fence()
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    report.metric("dynamic_rtl_max_abs_yaw_rate_rps", round(obs.max_abs_yaw_rate_rps, 4))
    report.metric("dynamic_rtl_max_yaw_change_deg", round(obs.max_yaw_change_deg, 3))
    report.metric("dynamic_rtl_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("dynamic_rtl_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Phase 2: Sensor dropout -> DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED -> bridge RTL -> disarm.
    _drain_messages(master)
    t_rtl_req: float | None = None
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    phase2_rtl_cmd_long_count = 0
    live_non_guided_seen = False
    probe_non_guided_ok = False
    dropout_deadline = time.monotonic() + DYNAMIC_RTL_RETURN_HOME_S + DYNAMIC_RTL_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        mark = len(transport.sent_log)
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            result = council.tick([], Conditions(), now=now, pose=pose)
            if result.hold_last_command and last_command is not None:
                command = last_command
            else:
                command = result.command
                last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            alt_now = adapter_a.altitude_m()
            pose_now = adapter_a.pose()
            ap_now = adapter_a.autopilot_state()
            ack_now = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            rtl_latched_now = supervisor.rtl_requested

        record_mode(result.mode.value)
        if result.mode is Mode.DEAD_RECKONING:
            obs.dead_reckoning_seen = True
        elif result.mode is Mode.HOLD:
            obs.hold_seen = True
        elif result.mode is Mode.RETURN_HOME_REQUESTED:
            obs.return_home_requested_seen = True
            if t_rtl_req is None:
                t_rtl_req = time.monotonic()
            if rtl_latched_now:
                obs.supervisor_rtl_latched = True

        if safe.kill_latched:
            obs.supervisor_kill = True

        for _stamp, datagram in runner.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram)
            except MavlinkError:
                continue
            if (
                frame.msgid == MSG_COMMAND_LONG
                and int(frame.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH
            ):
                phase2_rtl_cmd_long_count += 1
            elif (
                t_rtl_req is not None
                and frame.msgid == MSG_SET_POSITION_TARGET_LOCAL_NED
                and not runner.all_zero(dict(frame.fields))
            ):
                obs.post_rtl_nonzero_setpoints += 1

        if t_rtl_req is not None:
            obs.supervisor_tick_count += 1
            if ack_now is not None and obs.command_ack_s is None:
                obs.command_ack_s = time.monotonic() - t_rtl_req
                obs.command_ack_command = ack_now.command
                obs.command_ack_result = ack_now.result
                obs.command_ack_target_system = ack_now.target_system
                obs.command_ack_target_component = ack_now.target_component

            _ingest_dynamic_rtl_messages(
                obs,
                _drain_messages(master),
                target_system=master.target_system,
                rtl_custom_mode=rtl_mode,
                t0=t_rtl_req,
            )
            obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
            obs.final_altitude_m = alt_now
            obs.final_home_distance_m = math.hypot(
                pose_now.east - home_pose.east, pose_now.north - home_pose.north
            )
            if ap_now is not None:
                if ap_now.custom_mode == rtl_mode:
                    obs.rtl_mode_adapter = True
                    if "autopilot_non_guided" in safe.reasons:
                        live_non_guided_seen = True
                    # Prove opt-in non-GUIDED suppression independently while live autopilot is in RTL.
                    if not probe_non_guided_ok:
                        probe_sup = SafetySupervisor(
                            supervisor.envelope,
                            suppress_non_guided=True,
                            guided_custom_mode=guided_mode,
                        )
                        with runner.lock:
                            probe_mark = len(transport.sent_log)
                            probe_safe = probe_sup.step_adapter(
                                adapter_a, Command(0.3, 0.8, 0.2), now=adapter_a.now()
                            )
                            probe_frames = runner.id84_since(probe_mark)
                        probe_zeros = bool(probe_frames) and all(
                            runner.all_zero(fields) for _s, _d, fields in probe_frames
                        )
                        if (
                            probe_safe.clamped
                            and probe_safe.command == Command(0.0, 0.0, 0.0)
                            and "autopilot_non_guided" in probe_safe.reasons
                            and probe_zeros
                        ):
                            probe_non_guided_ok = True
                    if live_non_guided_seen and probe_non_guided_ok:
                        obs.non_guided_suppressed = True
                elif obs.rtl_mode_adapter:
                    adapter_rtl_exited = True
                if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                    obs.adapter_disarmed = not adapter_rearmed
                elif obs.adapter_disarmed and ap_now.armed:
                    adapter_rearmed = True
                    obs.adapter_disarmed = False
            if obs.gcs_disarmed and obs.adapter_disarmed:
                if disarm_seen_t is None:
                    disarm_seen_t = time.monotonic()
                elif time.monotonic() - disarm_seen_t >= 1.5:
                    break
        else:
            for msg in _drain_messages(master):
                if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                    fields = fence_status_fields(msg)
                    if fields["breach_status"] or fields["breach_count"] > 0:
                        obs.no_fence_breach = False
        check_adapter_fence()
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.adapter_kill_reason = adapter_a.kill_reason()
        obs.adapter_fresh = adapter_a.fresh()
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count + adapter_a.framing_error_count
        )
        command_ack_count_s1 = transport.inbound_msg_counts.get(MSG_COMMAND_ACK, 0)
        command_long_count_out = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
    if phase2_rtl_cmd_long_count == 0:
        obs.command_long_rtl_count = 0
    elif command_long_count_out != phase2_rtl_cmd_long_count:
        obs.command_long_rtl_count = command_long_count_out
    else:
        obs.command_long_rtl_count = phase2_rtl_cmd_long_count
    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    obs.rtl_mode_gcs = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl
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

    if obs.command_ack_s is not None:
        report.timing("dynamic_rtl_command_ack_s", obs.command_ack_s)
    if obs.rtl_response_s is not None:
        report.timing("dynamic_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("dynamic_rtl_auto_disarm_s", obs.disarm_time_s)
    report.metric("dynamic_rtl_escalation_order", obs.escalation_order)
    report.metric(
        "dynamic_rtl_command_ack",
        {
            "command": obs.command_ack_command,
            "result": obs.command_ack_result,
            "target_system": obs.command_ack_target_system,
            "target_component": obs.command_ack_target_component,
        },
    )
    report.metric("dynamic_rtl_command_ack_count_s1", command_ack_count_s1)
    report.metric("dynamic_rtl_command_long_count_out", command_long_count_out)
    report.metric("dynamic_rtl_sys_status_count_s1", sys_status_count_s1)
    report.metric(
        "dynamic_rtl_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("dynamic_rtl_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("dynamic_rtl_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "dynamic_rtl_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("dynamic_rtl_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("dynamic_rtl_post_rtl_nonzero_setpoints", obs.post_rtl_nonzero_setpoints)
    report.metric("dynamic_rtl_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("dynamic_rtl_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("dynamic_rtl_statustexts", obs.statustexts[:30])
    report.metric("dynamic_rtl_last_custom_mode", obs.last_custom_mode)
    report.metric("dynamic_rtl_armed_final_gcs", obs.armed_last)
    report.metric(
        "dynamic_rtl_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.require(
        "dynamic_rtl_response_complete", evaluate_dynamic_rtl_observation(report, obs)
    )


def run_gnss_land_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Exercise GLOBAL_POSITION_INT/GPS_RAW_INT/EXTENDED_SYS_STATE, companion+places follow, and GPS-loss EKF LAND."""
    obs = GnssLandObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("gnss_land_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    land_custom_mode = mapping.get("LAND")
    report.require("gnss_land_guided_mode_available", guided_custom_mode is not None)
    report.require("gnss_land_land_mode_available", land_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    land_mode = int(land_custom_mode)

    # Phase 1: Request EXTENDED_SYS_STATE stream on serial1 and check ground GNSS/global/landed telemetry.
    with runner.lock:
        adapter_a.request_message_interval(
            MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US
        )
    p1_deadline = time.monotonic() + 8.0
    while time.monotonic() < p1_deadline:
        with runner.lock:
            adapter_a.poll()
            ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            gps = adapter_a.gps_raw()
            gps_fresh = adapter_a.gps_raw_fresh()
            gp = adapter_a.global_position()
            gp_fresh = adapter_a.global_position_fresh()
            dp = adapter_a.drone_pose()
            att_fresh = adapter_a.attitude_fresh()
        if ack is not None:
            obs.interval_ack_command = ack.command
            obs.interval_ack_result = ack.result
            obs.interval_ack_target_system = ack.target_system
            obs.interval_ack_target_component = ack.target_component
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if (
            gps is not None
            and gps_fresh
            and gps.has_3d_fix
            and gps.satellites_visible >= 6
            and gps.eph_m is not None
        ):
            obs.ground_gps_3d_fix_ok = True
        if (
            gp is not None
            and gp_fresh
            and dp is not None
            and att_fresh
            and haversine_m(dp.lat, dp.lon, HOME_LAT, HOME_LON) < 10.0
            and angular_diff_deg(dp.heading_deg, HOME_HEADING_DEG) <= COMBINED_HEADING_TOL_DEG
        ):
            obs.ground_global_pose_aligned = True
        if (
            ack is not None
            and obs.ground_landed_state_ok
            and obs.ground_gps_3d_fix_ok
            and obs.ground_global_pose_aligned
        ):
            break
        time.sleep(0.05)

    # Phase 2: Checked arming + takeoff + confirm IN_AIR EXTENDED_SYS_STATE.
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
    arm_obs = FailsafeObservation(marker="gnss_land")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("gnss_land_valid_arm_result", arm_res)
    report.require("gnss_land_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)

    # Phase 3: Live GLOBAL_POSITION_INT -> adapter.drone_pose() -> companion_estimate() + places.active_places() follow.
    with runner.lock:
        home_pose = adapter_a.pose()
        home_dp = adapter_a.drone_pose()
    report.require("gnss_land_drone_pose_available", home_dp is not None)
    assert home_dp is not None
    hx = math.sin(math.radians(home_dp.heading_deg))
    hy = math.cos(math.radians(home_dp.heading_deg))
    place_lat, place_lon = en_to_latlon(home_dp.lat, home_dp.lon, 6.0 * hx, 6.0 * hy)
    far_lat, far_lon = en_to_latlon(home_dp.lat, home_dp.lon, -300.0 * hx, -300.0 * hy)
    glare_place = Place(
        name="synthetic-glare-zone",
        lat=place_lat,
        lon=place_lon,
        radius_m=8.0,
        attention={"camera": GNSS_LAND_PLACE_CAMERA_FACTOR},
    )
    far_place = Place(
        name="synthetic-distant-zone",
        lat=far_lat,
        lon=far_lon,
        radius_m=8.0,
        attention={"phone_gnss": 0.1},
    )
    all_places = [glare_place, far_place]

    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        require_gps_3d_fix=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 15.0
    next_t = follow_start
    follow_no_clamp = True
    follow_no_kill = True
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 13.0 + 0.4 * elapsed
        rider_lat, rider_lon = en_to_latlon(
            home_dp.lat, home_dp.lon, rider_dist * hx, rider_dist * hy
        )
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            if dp is not None:
                matched_places = active_places(all_places, dp.lat, dp.lon, dp.heading_deg)
                overrides = combined_attention(matched_places)
                est = companion_estimate(
                    CompanionFix(lat=rider_lat, lon=rider_lon, accuracy_m=1.0, t=now),
                    dp,
                    now=now,
                )
            else:
                matched_places = []
                overrides = {}
                est = None
            readings = [] if est is None else [Reading("phone_gnss", est, age_s=0.0)]
            result = council.tick(
                readings,
                Conditions(),
                overrides=overrides,
                now=now,
                pose=pose,
            )
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            kill_reason_now = adapter_a.kill_reason()
            fs = adapter_a.fence_status()
        if result.mode is Mode.TRACKING and est is not None:
            obs.companion_tracking_seen = True
        if [p.name for p in matched_places] == ["synthetic-glare-zone"]:
            obs.place_override_selective = True
            obs.place_camera_weight = result.weights.get("camera")
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped:
            follow_no_clamp = False
        if safe.kill_latched or kill_reason_now is not None:
            follow_no_kill = False
        if fs is not None and (fs.breach_status != 0 or fs.breach_count > 0):
            obs.no_fence_breach = False
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        if (
            obs.companion_tracking_seen
            and obs.place_override_selective
            and obs.follow_motion_m >= GNSS_LAND_MIN_MOTION_M
        ):
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))
    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        gp_before = adapter_a.global_position()
        obs.altitude_before_loss_m = (
            gp_before.relative_alt_m if gp_before is not None else adapter_a.altitude_m()
        )
    report.metric("gnss_land_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("gnss_land_place_camera_weight", obs.place_camera_weight)
    report.metric("gnss_land_altitude_before_loss_m", round(obs.altitude_before_loss_m, 3))

    # Phase 4: Inject SIM_GPS_DISABLE=1 -> early software gps_no_3d_fix clamp -> EKF LAND -> touchdown & auto-disarm.
    _drain_messages(master)
    t_gps_disable = time.monotonic()
    set_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = set_val is not None and abs(set_val - 1.0) <= 0.01
    report.require("gnss_land_sim_gps_disable_required", obs.sim_gps_disable_set, str(set_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    probe_non_guided_ok = False
    gps_loss_mark: int | None = None
    phase4_deadline = t_gps_disable + GNSS_LAND_EKF_RESPONSE_LIMIT_S + GNSS_LAND_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < phase4_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
            now = adapter_a.now()
            safe = supervisor.step_adapter(
                adapter_a,
                Command(0.0, 0.5, 0.0),
                now=now,
            )
            gps_now = adapter_a.gps_raw()
            dp_gated_now = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            gp_now = adapter_a.global_position()
            ap_now = adapter_a.autopilot_state()
            ext_now = adapter_a.extended_sys_state()
            ad_texts_now = [entry.text for entry in adapter_a.status_texts()]
            fresh_now = adapter_a.fresh()
            kill_reason_now = adapter_a.kill_reason()
            fs_now = adapter_a.fence_status()
            id84_batch = runner.id84_since(mark)

        obs.supervisor_tick_count += 1
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix:
            if obs.gps_loss_detected_s is None:
                obs.gps_loss_detected_s = time.monotonic() - t_gps_disable
                obs.gps_loss_fix_type = gps_now.fix_type
                gps_loss_mark = mark
            if dp_gated_now is None:
                obs.drone_pose_gated_on_loss = True
            if (
                "gps_no_3d_fix" in safe.reasons
                and safe.command == Command(0.0, 0.0, 0.0)
                and ap_now is not None
                and ap_now.custom_mode == guided_mode
            ):
                obs.gps_supervisor_clamped_before_ekf = True
        if gps_loss_mark is not None:
            for _s, _d, fields in id84_batch:
                if not runner.all_zero(fields):
                    obs.post_loss_nonzero_setpoints += 1
        if not fresh_now and kill_reason_now == "stale" and safe.kill_latched and "telemetry_stale" in safe.reasons:
            obs.local_pos_stale_failclosed = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts_now):
            obs.ekf_failsafe_statustext_adapter = True
        if any(is_disarming_text(t) for t in ad_texts_now):
            obs.disarm_statustext_adapter = True
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
                if not probe_non_guided_ok and fresh_now:
                    probe_sup = SafetySupervisor(
                        supervisor.envelope,
                        suppress_non_guided=True,
                        guided_custom_mode=guided_mode,
                    )
                    with runner.lock:
                        p_mark = len(transport.sent_log)
                        probe_safe = probe_sup.step_adapter(
                            adapter_a,
                            Command(0.3, 0.8, 0.2),
                            now=adapter_a.now(),
                        )
                        p_frames = runner.id84_since(p_mark)
                    if (
                        probe_safe.clamped
                        and not probe_safe.kill_latched
                        and probe_safe.command == Command(0.0, 0.0, 0.0)
                        and "autopilot_non_guided" in probe_safe.reasons
                        and "autopilot_non_guided" in safe.reasons
                        and bool(p_frames)
                        and all(runner.all_zero(fields) for _s, _d, fields in p_frames)
                    ):
                        probe_non_guided_ok = True
                        obs.non_guided_suppressed = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False

        _ingest_gnss_land_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_gps_disable,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.global_position_fresh_final = adapter_a.global_position_fresh()
        obs.autopilot_state_fresh_final = adapter_a.autopilot_state_fresh()
        obs.ext_state_fresh_final = adapter_a.extended_sys_state_fresh()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_ekf_failsafe_text(t) for t in obs.adapter_statustexts):
            obs.ekf_failsafe_statustext_adapter = True
        if any(is_disarming_text(t) for t in obs.adapter_statustexts):
            obs.disarm_statustext_adapter = True
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        gps_raw_count_s1 = transport.inbound_msg_counts.get(MSG_GPS_RAW_INT, 0)
        global_pos_count_s1 = transport.inbound_msg_counts.get(MSG_GLOBAL_POSITION_INT, 0)
        ext_sys_count_s1 = transport.inbound_msg_counts.get(MSG_EXTENDED_SYS_STATE, 0)
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_gcs and obs.land_mode_stays_land and not obs.land_mode_exited
    )
    obs.land_mode_gcs = obs.land_mode_gcs and obs.land_mode_stays_land
    obs.land_mode_adapter = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.gps_loss_detected_s is not None:
        report.timing("gnss_land_gps_loss_detected_s", obs.gps_loss_detected_s)
    if obs.ekf_response_s is not None:
        report.timing("gnss_land_ekf_response_s", obs.ekf_response_s)
    if obs.disarm_time_s is not None:
        report.timing("gnss_land_auto_disarm_s", obs.disarm_time_s)
    report.metric("gnss_land_gps_loss_fix_type", obs.gps_loss_fix_type)
    report.metric("gnss_land_gps_raw_count_s1", gps_raw_count_s1)
    report.metric("gnss_land_global_pos_count_s1", global_pos_count_s1)
    report.metric("gnss_land_ext_sys_count_s1", ext_sys_count_s1)
    report.metric("gnss_land_min_global_rel_alt_m", round(obs.min_global_rel_alt_m, 3))
    report.metric("gnss_land_final_global_rel_alt_m", round(obs.final_global_rel_alt_m, 3))
    report.metric("gnss_land_post_loss_nonzero_setpoints", obs.post_loss_nonzero_setpoints)
    report.metric("gnss_land_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("gnss_land_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("gnss_land_statustexts", obs.statustexts[-30:])
    report.metric("gnss_land_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "gnss_land_response_complete", evaluate_gnss_land_observation(report, obs)
    )

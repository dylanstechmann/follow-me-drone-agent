"""Failsafe scenarios: `rc_loss`, `gcs_loss`, and unified `combined` safety gate."""

from __future__ import annotations

import math
import time

from follow_me.sitl_bridge import AltitudeRefreshTransport, MSG_ATTITUDE, MavlinkAdapter

from ..config import (
    COMBINED_DISARM_LIMIT_S,
    COMBINED_FAILSAFE_VOLT,
    COMBINED_LOW_ARM_TEST_VOLT,
    COMBINED_NOMINAL_VOLT,
    FAILSAFE_MARKER,
    FAILSAFE_RESPONSE_LIMIT_S,
    FAILSAFE_SUPERVISOR_ALT_M,
    FAILSAFE_SUPERVISOR_RADIUS_M,
    FENCE_ALT_MAX_M,
    FENCE_RADIUS_M,
    MAV_RESULT_ACCEPTED,
    MAV_STATE_ACTIVE,
    MAV_STATE_CRITICAL,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    TICK_S,
)
from ..helpers import _drain_messages, _is_autopilot_msg, fence_status_fields
from ..observations_core import (
    CombinedSafetyObservation,
    FailsafeObservation,
    _ingest_combined_messages,
    evaluate_combined_observation,
    evaluate_failsafe_clear,
    evaluate_failsafe_observation,
    evaluate_negative_arming,
)
from ..runtime import (
    GcsHeartbeat,
    RcSender,
    Report,
    Runner,
)


def run_failsafe_negative_phase(
    runner: Runner,
    report: Report,
    master,
    scenario: str,
    rc: RcSender,
    gcs_heartbeat: GcsHeartbeat | None,
) -> None:
    """Induce the configured autopilot failsafe on the ground and prove ARMING_CHECK.

    The failsafe is autopilot-owned: `SIM_RC_FAIL` removes RC pulses for the RC
    case and a paused system-255 heartbeat removes the GCS heartbeat for the GCS
    case. A checked (non-forced) arm must be rejected with the matching pre-arm
    text, then accepted after the failsafe is cleared.
    """
    marker = FAILSAFE_MARKER[scenario]
    obs = FailsafeObservation(marker=marker)
    report.metric(f"{scenario}_negative_marker", marker)
    report.metric(f"{scenario}_arming_check", runner.param("ARMING_CHECK"))

    rc.neutral = True
    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 1.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_set", value == 1.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.pause()
        report.metric("gcs_loss_heartbeats_at_pause", gcs_heartbeat.sent)
        report.metric("gcs_loss_heartbeats_before_pause", gcs_heartbeat.sent)

    detect_start = time.monotonic()
    detected = runner.wait_failsafe_event(obs, phase="negative", timeout=8.0)
    report.timing(f"{scenario}_negative_detect_s", time.monotonic() - detect_start)
    report.metric(f"{scenario}_negative_statustexts", obs.statustexts[:20])
    report.require(
        f"{scenario}_negative_failsafe_detected",
        detected is not None and obs.negative_failsafe_seen and obs.negative_status_critical,
        detected,
    )

    attempt_start = time.monotonic()
    result, armed = runner.arm_checked(obs=obs, phase="negative")
    report.timing(f"{scenario}_negative_arm_s", time.monotonic() - attempt_start)
    obs.negative_arming_result = result
    obs.negative_armed = armed
    report.metric(f"{scenario}_negative_arm_result", result)
    report.metric(f"{scenario}_negative_prearm_text", obs.prearm_statustext_seen)
    report.require(
        f"{scenario}_negative_arming_evaluated",
        evaluate_negative_arming(report, obs, scenario),
    )

    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 0.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_restored", value == 0.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.resume()

    clear_start = time.monotonic()
    cleared = runner.wait_failsafe_clear(obs, timeout=8.0)
    report.timing(f"{scenario}_negative_clear_s", time.monotonic() - clear_start)
    report.require(
        f"{scenario}_negative_clear_evaluated",
        evaluate_failsafe_clear(report, obs, scenario),
    )
    report.require(f"{scenario}_negative_failsafe_cleared_in_time", cleared)

    result, armed = runner.arm_checked(obs=obs, phase="clear")
    report.metric(f"{scenario}_valid_arm_result", result)
    report.metric(f"{scenario}_valid_arm_statustexts", obs.statustexts[-30:])
    report.check(
        f"{scenario}_valid_arming_ack",
        result == MAV_RESULT_ACCEPTED,
        result,
    )
    report.require(f"{scenario}_valid_arming_accepted", result == MAV_RESULT_ACCEPTED and armed)
    rc.neutral = False


def run_failsafe_in_air(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    master,
    scenario: str,
    rc: RcSender,
    gcs_heartbeat: GcsHeartbeat | None,
) -> None:
    """Induce the failsafe in the air and require the autopilot's own RTL response.

    The supervisor envelope is 500 m/50 m and only zero setpoints are sent, so a
    supervisor clamp or kill cannot be the cause. Only component-1 autopilot
    heartbeats and STATUSTEXT are trusted; the bridge heartbeat stays component 190.
    """
    marker = FAILSAFE_MARKER[scenario]
    response_limit = FAILSAFE_RESPONSE_LIMIT_S[scenario]
    report.metric(f"{scenario}_supervisor_radius_m", FAILSAFE_SUPERVISOR_RADIUS_M)
    report.metric(f"{scenario}_supervisor_alt_m", FAILSAFE_SUPERVISOR_ALT_M)
    report.metric(f"{scenario}_response_limit_s", response_limit)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require(f"{scenario}_rtl_mode_available", rtl_custom_mode is not None)

    obs = FailsafeObservation(marker=marker)
    report.metric(f"{scenario}_heading_before_deg", round(runner.adapter.pose().heading_deg, 3))
    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 1.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_set_in_air", value == 1.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.pause()
        report.metric("gcs_loss_heartbeats_at_pause", gcs_heartbeat.sent)

    trigger = time.monotonic()
    response = runner.wait_failsafe_event(
        obs, phase="active", timeout=response_limit + 2.0, rtl_custom_mode=int(rtl_custom_mode)
    )
    obs.response_s = response
    report.timing(f"{scenario}_failsafe_response_s", time.monotonic() - trigger)

    stable_deadline = time.monotonic() + 3.0
    while time.monotonic() < stable_deadline:
        runner.failsafe_tick(
            obs, phase="active", rtl_custom_mode=int(rtl_custom_mode)
        )
        time.sleep(TICK_S)

    obs.adapter_kill_reason = adapter_a.kill_reason()
    obs.adapter_fresh = adapter_a.fresh()
    obs.mode_response = obs.mode_response and obs.mode_response_last
    report.metric(f"{scenario}_statustexts", obs.statustexts[:20])
    report.metric(f"{scenario}_last_custom_mode", obs.last_custom_mode)
    report.metric(f"{scenario}_armed_final", obs.armed)
    report.metric(f"{scenario}_supervisor_clamped", obs.supervisor_clamped)
    report.metric(f"{scenario}_supervisor_kill", obs.supervisor_kill)
    report.metric(f"{scenario}_supervisor_ticks", obs.supervisor_tick_count)
    report.metric(f"{scenario}_adapter_kill_reason", obs.adapter_kill_reason)
    report.metric(f"{scenario}_adapter_fresh", obs.adapter_fresh)
    report.require(
        f"{scenario}_response_complete",
        evaluate_failsafe_observation(report, obs, scenario, response_limit),
    )


def run_combined_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
) -> None:
    """Run all autopilot safety layers concurrently under live follow through RTL touchdown/disarm."""
    obs = CombinedSafetyObservation()

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("combined_guided_mode_available", guided_custom_mode is not None)
    report.require("combined_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

    # Confirm ATTITUDE and read-only HEARTBEAT state arrive over serial1.
    att_deadline = time.monotonic() + 5.0
    while time.monotonic() < att_deadline:
        with runner.lock:
            att_ready = (
                transport.inbound_msg_counts.get(MSG_ATTITUDE, 0) > 0
                and adapter_a.attitude_fresh()
                and adapter_a.autopilot_state() is not None
            )
        if att_ready:
            break
        time.sleep(0.05)

    runner.guided()
    guided_deadline = time.monotonic() + 5.0
    ap_initial = None
    while time.monotonic() < guided_deadline:
        with runner.lock:
            ap_initial = adapter_a.autopilot_state()
            ap_fresh = adapter_a.autopilot_state_fresh()
        if (
            ap_initial is not None
            and ap_fresh
            and not ap_initial.armed
            and ap_initial.custom_mode == guided_mode
        ):
            obs.initial_autopilot_guided_disarmed = True
            break
        time.sleep(0.05)
    report.metric(
        "combined_initial_autopilot_state",
        None
        if ap_initial is None
        else {
            "armed": ap_initial.armed,
            "custom_mode": ap_initial.custom_mode,
            "system_status": ap_initial.system_status,
        },
    )

    # Checked arming negative proof below BATT_ARM_VOLT, then valid checked arm at 12.6 V.
    rc.neutral = True
    low_arm_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_LOW_ARM_TEST_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_low_arm_set",
        low_arm_v is not None and abs(low_arm_v - COMBINED_LOW_ARM_TEST_VOLT) <= 0.05,
        low_arm_v,
    )
    time.sleep(1.0)
    neg_obs = FailsafeObservation(marker="battery")
    neg_res, neg_armed = runner.arm_checked(obs=neg_obs, phase="negative")
    obs.negative_arm_result = neg_res
    obs.negative_armed = neg_armed
    obs.negative_statustexts = list(neg_obs.statustexts)
    report.metric("combined_negative_arm_result", neg_res)
    report.metric("combined_negative_statustexts", obs.negative_statustexts[:20])

    nom_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_NOMINAL_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_nominal_restored",
        nom_v is not None and abs(nom_v - COMBINED_NOMINAL_VOLT) <= 0.05,
        nom_v,
    )
    time.sleep(1.0)
    pos_obs = FailsafeObservation(marker="battery")
    pos_res, pos_armed = runner.arm_checked(obs=pos_obs, phase="clear")
    obs.valid_arm_result = pos_res
    obs.valid_armed = pos_armed
    report.metric("combined_valid_arm_result", pos_res)
    report.require("combined_valid_arm_required", pos_res == MAV_RESULT_ACCEPTED and pos_armed)
    rc.neutral = False

    runner.takeoff()
    with runner.lock:
        obs.attitude_received = (
            transport.inbound_msg_counts.get(MSG_ATTITUDE, 0) > 0 and adapter_a.attitude_fresh()
        )
        takeoff_pose = adapter_a.pose()
        obs.attitude_heading_deg = takeoff_pose.heading_deg
    report.metric("combined_attitude_count_takeoff", transport.inbound_msg_counts.get(MSG_ATTITUDE, 0))
    report.metric("combined_takeoff_heading_deg", round(takeoff_pose.heading_deg, 3))

    air_ap_deadline = time.monotonic() + 3.0
    ap_air = None
    while time.monotonic() < air_ap_deadline:
        with runner.lock:
            ap_air = adapter_a.autopilot_state()
        if (
            ap_air is not None
            and ap_air.armed
            and ap_air.custom_mode == guided_mode
            and ap_air.system_status == MAV_STATE_ACTIVE
        ):
            obs.follow_autopilot_guided_armed = True
            break
        time.sleep(0.05)

    # Live Council -> SafetySupervisor -> MavlinkAdapter follow inside the enabled 30 m / 30 m fence.
    runner.setup_supervisor(max_radius_m=FENCE_RADIUS_M, max_altitude_m=FENCE_ALT_MAX_M)
    adapter_a.hover_speed_mps = 1.0
    with runner.lock:
        home_pose = adapter_a.pose()
    runner.start_e = home_pose.east
    runner.start_n = home_pose.north
    runner.anchor_t = adapter_a.now()
    runner.anchor_heading = home_pose.heading_deg
    runner.anchor_e = home_pose.east + 12.0 * math.sin(math.radians(home_pose.heading_deg))
    runner.anchor_n = home_pose.north + 12.0 * math.cos(math.radians(home_pose.heading_deg))

    _drain_messages(master)
    follow_deadline = time.monotonic() + 18.0
    next_t = time.monotonic()
    while time.monotonic() < follow_deadline:
        mark = len(transport.sent_log)
        result, safe = runner.tick()
        runner.observe_setpoints(mark, "forward")
        runner.update_along()
        if result.command.forward > 0.0:
            runner.forward_raw_positive = True
        runner.forward_no_kill = (
            runner.forward_no_kill and not safe.kill_latched and adapter_a.kill_reason() is None
        )
        runner.forward_no_geofence = runner.forward_no_geofence and not any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        )
        runner.forward_unlatched = runner.forward_unlatched and not safe.kill_latched
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        if runner.forward_raw_positive and runner.forward_frame and runner.along_track_max >= 2.0:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.follow_attitude_fresh = adapter_a.attitude_fresh()
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    obs.follow_council_positive = runner.forward_raw_positive
    obs.follow_frame_sent = runner.forward_frame
    obs.follow_motion_m = runner.along_track_max
    obs.follow_no_clamp_or_kill = (
        runner.forward_no_kill and runner.forward_no_geofence and runner.forward_unlatched
    )
    report.metric("combined_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("combined_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Trigger low-battery failsafe -> autonomous RTL return, descent, touchdown, and auto-disarm.
    _drain_messages(master)
    t_trigger = time.monotonic()
    trig_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_FAILSAFE_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_failsafe_set",
        trig_v is not None and abs(trig_v - COMBINED_FAILSAFE_VOLT) <= 0.05,
        trig_v,
    )

    rtl_deadline = t_trigger + COMBINED_DISARM_LIMIT_S + 5.0
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    next_t = time.monotonic()
    while time.monotonic() < rtl_deadline:
        _result, safe = runner.tick()
        obs.supervisor_tick_count += 1
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True

        _ingest_combined_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_trigger,
        )
        with runner.lock:
            alt_now = adapter_a.altitude_m()
            pose_now = adapter_a.pose()
            ap_now = adapter_a.autopilot_state()
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        obs.final_home_distance_m = math.hypot(
            pose_now.east - home_pose.east, pose_now.north - home_pose.north
        )
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode and ap_now.system_status == MAV_STATE_CRITICAL:
                obs.rtl_mode_adapter = True
            elif obs.rtl_mode_adapter and ap_now.custom_mode != rtl_mode:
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
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.adapter_kill_reason = adapter_a.kill_reason()
        obs.adapter_fresh = adapter_a.fresh()
        ap_final = adapter_a.autopilot_state()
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

    if obs.rtl_response_s is not None:
        report.timing("combined_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("combined_auto_disarm_s", obs.disarm_time_s)
    report.metric("combined_statustexts", obs.statustexts[:30])
    report.metric("combined_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("combined_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "combined_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("combined_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("combined_last_custom_mode", obs.last_custom_mode)
    report.metric("combined_armed_final_gcs", obs.armed_last)
    report.metric(
        "combined_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.metric("combined_supervisor_ticks", obs.supervisor_tick_count)
    report.metric("combined_adapter_kill_reason", obs.adapter_kill_reason)
    report.metric("combined_attitude_count_final", transport.inbound_msg_counts.get(MSG_ATTITUDE, 0))
    report.require("combined_response_complete", evaluate_combined_observation(report, obs))

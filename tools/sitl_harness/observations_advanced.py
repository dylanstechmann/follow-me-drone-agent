"""Advanced scenario observation dataclasses, evaluators, parity matchers, and ingest helpers."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from follow_me.sitl_bridge import MAV_CMD_SET_MESSAGE_INTERVAL

from .config import (
    AUTOPILOT_COMPONENT,
    AVOIDANCE_ACK_LIMIT_S,
    AVOIDANCE_CLIMB_TARGET_AGL_M,
    AVOIDANCE_DESCENT_TARGET_AGL_M,
    AVOIDANCE_DISARM_LIMIT_S,
    AVOIDANCE_FENCE_RADIUS_M,
    AVOIDANCE_MAX_TILT_DEG,
    AVOIDANCE_MIN_CLIMB_DELTA_M,
    AVOIDANCE_WALL_MAX_ALONG_M,
    AVOIDANCE_WALL_MIN_ADVANCE_M,
    AVOIDANCE_WALL_SETTLE_MAX_ALONG_M,
    COMBINED_TOUCHDOWN_ALT_M,
    COMBINED_TOUCHDOWN_MIN_ALT_M,
    FENCE_BREACH_BOUNDARY,
    FENCE_MITIGATE_NONE,
    GNSS_LAND_DISARM_LIMIT_S,
    GNSS_LAND_EKF_RESPONSE_LIMIT_S,
    GNSS_LAND_GPS_LOSS_LIMIT_S,
    GNSS_LAND_MIN_MOTION_M,
    GPS_LAND_ESC_ACK_LIMIT_S,
    GPS_LAND_ESC_DISARM_LIMIT_S,
    GPS_LAND_ESC_GPS_LOSS_LIMIT_S,
    GPS_LAND_ESC_LAND_MODE_LIMIT_S,
    GPS_LAND_ESC_MAX_TILT_DEG,
    GPS_LAND_ESC_MIN_MOTION_M,
    HEALTH_GATES_BATT_CRT_TEST_VOLT,
    HEALTH_GATES_BATT_LOW_TEST_VOLT,
    HEALTH_GATES_DISARM_LIMIT_S,
    HEALTH_GATES_EKF_MAX_VAR,
    HEALTH_GATES_VIB_TARGET_MPS2,
    IMPAIRED_ESC_DISARM_LIMIT_S,
    IMPAIRED_ESC_GPS_LOSS_LIMIT_S,
    IMPAIRED_ESC_LAND_MODE_LIMIT_S,
    IMPAIRED_ESC_MIN_MOTION_M,
    IMPAIRED_ESC_RTL_RESPONSE_LIMIT_S,
    LINK_RECOVERY_ACK_LIMIT_S,
    LINK_RECOVERY_BATT_RESPONSE_LIMIT_S,
    LINK_RECOVERY_DISARM_LIMIT_S,
    LINK_RECOVERY_MIN_MOTION_M,
    MAV_MODE_FLAG_SAFETY_ARMED,
    MAV_RESULT_ACCEPTED,
    MAX_STARTUP_FRAMING_ERRORS,
    PARAM_AUDIT_REPLAY_AUDIT_NAMES,
    PARAM_AUDIT_REPLAY_DISARM_LIMIT_S,
    PARAM_AUDIT_REPLAY_LOW_SATS,
    PILOT_TAKEOVER_DISARM_LIMIT_S,
    PILOT_TAKEOVER_SATURATION_US,
    REDUNDANCY_ESC_DISARM_LIMIT_S,
    REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA,
    REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA,
    REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G,
    REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT,
    REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G,
    REDUNDANCY_ESC_MAX_QUAT_EULER_ERR_DEG,
    REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT,
    SENSOR_HEALTH_BARO_MIN_DROP_HPA,
    SENSOR_HEALTH_DISARM_LIMIT_S,
    SENSOR_HEALTH_STICK_DEFLECT_PWM,
    WIND_AUTHORITY_DISARM_LIMIT_S,
    WIND_AUTHORITY_ECHO_VEL_TOL_MPS,
    WIND_AUTHORITY_MAX_IMU_ACCEL_G,
    WIND_AUTHORITY_MAX_THRUST,
    WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG,
)
from .helpers import (
    _is_autopilot_msg,
    fence_status_fields,
    is_battery_critical_text,
    is_battery_low_text,
    is_disarming_text,
    is_ekf_failsafe_text,
    is_fence_breach_text,
    is_fence_cleared_text,
)

if TYPE_CHECKING:
    from .runtime import Report


@dataclass
class GnssLandObservation:
    interval_ack_command: int | None = None
    interval_ack_result: int | None = None
    interval_ack_target_system: int | None = None
    interval_ack_target_component: int | None = None
    ground_landed_state_ok: bool = False
    ground_gps_3d_fix_ok: bool = False
    ground_global_pose_aligned: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    companion_tracking_seen: bool = False
    place_override_selective: bool = False
    place_camera_weight: float | None = None
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_loss_fix_type: int | None = None
    drone_pose_gated_on_loss: bool = False
    gps_supervisor_clamped_before_ekf: bool = False
    ekf_failsafe_statustext_gcs: bool = False
    ekf_failsafe_statustext_adapter: bool = False
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    ekf_response_s: float | None = None
    post_loss_nonzero_setpoints: int = 0
    non_guided_suppressed: bool = False
    local_pos_stale_failclosed: bool = False
    no_fence_breach: bool = True
    altitude_before_loss_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_tick_count: int = 0
    global_position_fresh_final: bool = False
    autopilot_state_fresh_final: bool = False
    ext_state_fresh_final: bool = False
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_gnss_land_observation(report: Report, obs: GnssLandObservation) -> bool:
    """Apply fail-closed checks for `--scenario gnss_land`."""
    interval_ack_ok = (
        obs.interval_ack_command == MAV_CMD_SET_MESSAGE_INTERVAL
        and obs.interval_ack_result == MAV_RESULT_ACCEPTED
        and obs.interval_ack_target_system in (0, 1)
        and obs.interval_ack_target_component in (0, 190)
    )
    place_ok = (
        obs.place_override_selective
        and obs.place_camera_weight is not None
        and math.isfinite(obs.place_camera_weight)
        and 0.0 < obs.place_camera_weight <= 0.30
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and 0.0 <= obs.gps_loss_detected_s <= GNSS_LAND_GPS_LOSS_LIMIT_S
        and obs.gps_loss_fix_type is not None
        and obs.gps_loss_fix_type < 3
    )
    ekf_time_ok = (
        obs.ekf_response_s is not None
        and 0.0 <= obs.ekf_response_s <= GNSS_LAND_EKF_RESPONSE_LIMIT_S
    )
    alt_before_ok = math.isfinite(obs.altitude_before_loss_m) and obs.altitude_before_loss_m >= 4.0
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and 0.0 <= obs.disarm_time_s <= GNSS_LAND_DISARM_LIMIT_S
    )
    framing_ok = (
        obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "gnss_land_interval_ack_accepted",
            interval_ack_ok,
            (
                obs.interval_ack_command,
                obs.interval_ack_result,
                obs.interval_ack_target_system,
                obs.interval_ack_target_component,
            ),
        ),
        report.check("gnss_land_ground_landed_state", obs.ground_landed_state_ok),
        report.check("gnss_land_ground_gps_3d_fix", obs.ground_gps_3d_fix_ok),
        report.check("gnss_land_ground_global_pose_aligned", obs.ground_global_pose_aligned),
        report.check(
            "gnss_land_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("gnss_land_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("gnss_land_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("gnss_land_companion_tracking_seen", obs.companion_tracking_seen),
        report.check("gnss_land_place_override_applied", place_ok, obs.place_camera_weight),
        report.check(
            "gnss_land_follow_motion_2m",
            obs.follow_motion_m >= GNSS_LAND_MIN_MOTION_M,
            round(obs.follow_motion_m, 3),
        ),
        report.check("gnss_land_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("gnss_land_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "gnss_land_adapter_gps_loss_detected",
            gps_loss_ok,
            f"t={obs.gps_loss_detected_s} fix={obs.gps_loss_fix_type}",
        ),
        report.check(
            "gnss_land_drone_pose_gated_on_loss",
            obs.drone_pose_gated_on_loss,
        ),
        report.check(
            "gnss_land_supervisor_clamped_before_ekf",
            obs.gps_supervisor_clamped_before_ekf,
        ),
        report.check("gnss_land_ekf_statustext_gcs", obs.ekf_failsafe_statustext_gcs),
        report.check("gnss_land_ekf_statustext_adapter", obs.ekf_failsafe_statustext_adapter),
        report.check("gnss_land_mode_gcs", obs.land_mode_gcs),
        report.check(
            "gnss_land_mode_stays_land",
            obs.land_mode_stays_land and not obs.land_mode_exited,
        ),
        report.check("gnss_land_mode_adapter", obs.land_mode_adapter),
        report.check("gnss_land_ekf_response_time", ekf_time_ok, obs.ekf_response_s),
        report.check(
            "gnss_land_post_loss_setpoints_zero",
            obs.post_loss_nonzero_setpoints == 0,
            obs.post_loss_nonzero_setpoints,
        ),
        report.check("gnss_land_non_guided_suppressed", obs.non_guided_suppressed),
        report.check("gnss_land_local_pos_stale_failclosed", obs.local_pos_stale_failclosed),
        report.check("gnss_land_no_fence_breach", obs.no_fence_breach),
        report.check(
            "gnss_land_altitude_before_loss_4m",
            alt_before_ok,
            round(obs.altitude_before_loss_m, 3)
            if math.isfinite(obs.altitude_before_loss_m)
            else obs.altitude_before_loss_m,
        ),
        report.check(
            "gnss_land_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("gnss_land_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("gnss_land_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("gnss_land_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("gnss_land_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("gnss_land_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "gnss_land_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("gnss_land_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("gnss_land_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "gnss_land_supervisor_ticking_during_land",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "gnss_land_global_and_state_fresh_final",
            obs.global_position_fresh_final
            and obs.autopilot_state_fresh_final
            and obs.ext_state_fresh_final,
        ),
        report.check(
            "gnss_land_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "gnss_land_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_gnss_land_messages(
    obs: GnssLandObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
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
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_statustext_gcs = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_seen = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == land_custom_mode:
                if not obs.land_mode_gcs and t0 is not None:
                    obs.ekf_response_s = time.monotonic() - t0
                obs.land_mode_gcs = True
                obs.land_mode_stays_land = not obs.land_mode_exited
            elif obs.land_mode_gcs:
                obs.land_mode_exited = True
                obs.land_mode_stays_land = False
            else:
                obs.land_mode_stays_land = False
            if obs.land_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class LinkRecoveryObservation:
    setup_signing_sent: bool = False
    signing_active: bool = False
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    impaired_follow_motion_m: float = 0.0
    impaired_inbound_dropped: int = 0
    impaired_outbound_dropped: int = 0
    impaired_inbound_reordered: int = 0
    impaired_seq_gap_events: int = 0
    impaired_seq_gap_frames: int = 0
    impaired_reordered_sig_errors: int = 0
    impaired_follow_no_kill: bool = True
    impaired_follow_fresh: bool = False
    short_blackout_dropped: int = 0
    short_blackout_no_false_stale: bool = False
    brake_breach_status_seen: bool = False
    brake_breach_type: int | None = None
    brake_statustext_gcs: bool = False
    brake_statustext_adapter: bool = False
    brake_mode_gcs: bool = False
    brake_mode_adapter: bool = False
    brake_non_guided_suppressed: bool = False
    recovery_mode_ack_accepted: bool = False
    recovery_mode_ack_s: float | None = None
    recovery_guided_gcs: bool = False
    recovery_guided_adapter: bool = False
    recovery_breach_cleared: bool = False
    recovery_statustext_cleared: bool = False
    recovery_final_inside_radius: bool = False
    signed_land_ack_accepted: bool = False
    signed_land_ack_s: float | None = None
    signed_land_mode_gcs: bool = False
    signed_land_mode_adapter: bool = False
    sim_batt_low_set: bool = False
    adapter_low_voltage_seen: bool = False
    software_battery_gate_clamped: bool = False
    batt_low_statustext_seen: bool = False
    batt_low_rtl_gcs: bool = False
    batt_low_rtl_adapter: bool = False
    batt_low_response_s: float | None = None
    sim_batt_crt_set: bool = False
    batt_crt_statustext_seen: bool = False
    batt_crt_land_gcs: bool = False
    batt_crt_land_stays_land: bool = False
    batt_crt_land_exited: bool = False
    batt_crt_land_adapter: bool = False
    batt_crt_response_s: float | None = None
    altitude_before_batt_m: float = 0.0
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    long_blackout_stale_s: float | None = None
    long_blackout_fresh_false: bool = False
    long_blackout_kill_reason: str | None = None
    long_blackout_supervisor_reason: str | None = None
    long_blackout_zero_setpoints: bool = False
    long_blackout_recovered_fresh: bool = False
    long_blackout_supervisor_stays_latched: bool = False
    signed_frames_verified: int = 0
    signed_frames_sent: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_link_recovery_observation(
    report: Report,
    obs: LinkRecoveryObservation,
    *,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply fail-closed checks for `--scenario link_recovery`."""
    recovery_ack_ok = (
        obs.recovery_mode_ack_accepted
        and obs.recovery_mode_ack_s is not None
        and 0.0 <= obs.recovery_mode_ack_s <= LINK_RECOVERY_ACK_LIMIT_S
    )
    signed_land_ack_ok = (
        obs.signed_land_ack_accepted
        and obs.signed_land_ack_s is not None
        and 0.0 <= obs.signed_land_ack_s <= LINK_RECOVERY_ACK_LIMIT_S
    )
    batt_low_time_ok = (
        obs.batt_low_response_s is not None
        and 0.0 <= obs.batt_low_response_s <= LINK_RECOVERY_BATT_RESPONSE_LIMIT_S
    )
    batt_crt_time_ok = (
        obs.batt_crt_response_s is not None
        and 0.0 <= obs.batt_crt_response_s <= LINK_RECOVERY_BATT_RESPONSE_LIMIT_S
    )
    alt_before_ok = math.isfinite(obs.altitude_before_batt_m) and obs.altitude_before_batt_m >= 4.0
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and 0.0 <= obs.disarm_time_s <= LINK_RECOVERY_DISARM_LIMIT_S
    )
    blackout_stale_ok = (
        obs.long_blackout_stale_s is not None
        and 1.9 <= obs.long_blackout_stale_s <= 3.2
        and obs.long_blackout_fresh_false
        and obs.long_blackout_kill_reason == "stale"
        and obs.long_blackout_supervisor_reason == "telemetry_stale"
        and obs.long_blackout_zero_setpoints
    )
    framing_ok = (
        obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "link_recovery_setup_signing_sent",
            obs.setup_signing_sent and obs.signing_active,
        ),
        report.check("link_recovery_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("link_recovery_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "link_recovery_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("link_recovery_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("link_recovery_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "link_recovery_impaired_follow_motion_2m",
            obs.impaired_follow_motion_m >= LINK_RECOVERY_MIN_MOTION_M,
            round(obs.impaired_follow_motion_m, 3),
        ),
        report.check(
            "link_recovery_impaired_drops_observed",
            obs.impaired_inbound_dropped >= 5
            and obs.impaired_outbound_dropped >= 1
            and obs.impaired_inbound_reordered >= 1,
            f"in_drop={obs.impaired_inbound_dropped} out_drop={obs.impaired_outbound_dropped} reord={obs.impaired_inbound_reordered}",
        ),
        report.check(
            "link_recovery_impaired_seq_gaps_observed",
            obs.impaired_seq_gap_events > 0 and obs.impaired_seq_gap_frames > 0,
            f"events={obs.impaired_seq_gap_events} frames={obs.impaired_seq_gap_frames}",
        ),
        report.check(
            "link_recovery_impaired_reordered_signed_rejected",
            obs.impaired_reordered_sig_errors >= 1,
            obs.impaired_reordered_sig_errors,
        ),
        report.check(
            "link_recovery_impaired_follow_healthy",
            obs.impaired_follow_no_kill and obs.impaired_follow_fresh,
        ),
        report.check(
            "link_recovery_short_blackout_no_false_stale",
            obs.short_blackout_dropped > 0 and obs.short_blackout_no_false_stale,
            obs.short_blackout_dropped,
        ),
        report.check(
            "link_recovery_brake_fence_breach_observed",
            obs.brake_breach_status_seen and obs.brake_breach_type == FENCE_BREACH_BOUNDARY,
            obs.brake_breach_type,
        ),
        report.check(
            "link_recovery_brake_statustext",
            obs.brake_statustext_gcs and obs.brake_statustext_adapter,
        ),
        report.check(
            "link_recovery_brake_mode_active",
            obs.brake_mode_gcs and obs.brake_mode_adapter,
        ),
        report.check(
            "link_recovery_brake_non_guided_suppressed",
            obs.brake_non_guided_suppressed,
        ),
        report.check(
            "link_recovery_mode_ack_accepted",
            recovery_ack_ok,
            obs.recovery_mode_ack_s,
        ),
        report.check(
            "link_recovery_guided_restored",
            obs.recovery_guided_gcs and obs.recovery_guided_adapter,
        ),
        report.check(
            "link_recovery_fence_breach_cleared",
            obs.recovery_breach_cleared
            and (obs.recovery_statustext_cleared if fence_clear_statustext else True)
            and obs.recovery_final_inside_radius,
        ),
        report.check(
            "link_recovery_signed_land_ack_accepted",
            signed_land_ack_ok,
            obs.signed_land_ack_s,
        ),
        report.check(
            "link_recovery_signed_land_mode_entered",
            obs.signed_land_mode_gcs and obs.signed_land_mode_adapter,
        ),
        report.check("link_recovery_sim_batt_low_set", obs.sim_batt_low_set),
        report.check("link_recovery_adapter_low_voltage_seen", obs.adapter_low_voltage_seen),
        report.check(
            "link_recovery_software_battery_gate_clamped",
            obs.software_battery_gate_clamped,
        ),
        report.check("link_recovery_batt_low_statustext", obs.batt_low_statustext_seen),
        report.check(
            "link_recovery_batt_low_rtl",
            obs.batt_low_rtl_gcs and obs.batt_low_rtl_adapter and batt_low_time_ok,
            obs.batt_low_response_s,
        ),
        report.check("link_recovery_sim_batt_crt_set", obs.sim_batt_crt_set),
        report.check("link_recovery_batt_crt_statustext", obs.batt_crt_statustext_seen),
        report.check(
            "link_recovery_batt_crt_land",
            obs.batt_crt_land_gcs
            and obs.batt_crt_land_stays_land
            and not obs.batt_crt_land_exited
            and obs.batt_crt_land_adapter
            and batt_crt_time_ok,
            obs.batt_crt_response_s,
        ),
        report.check(
            "link_recovery_altitude_before_batt_4m",
            alt_before_ok,
            round(obs.altitude_before_batt_m, 3)
            if math.isfinite(obs.altitude_before_batt_m)
            else obs.altitude_before_batt_m,
        ),
        report.check(
            "link_recovery_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("link_recovery_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("link_recovery_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("link_recovery_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("link_recovery_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("link_recovery_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "link_recovery_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("link_recovery_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("link_recovery_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "link_recovery_long_blackout_stale_failclosed",
            blackout_stale_ok,
            f"stale_s={obs.long_blackout_stale_s} reason={obs.long_blackout_kill_reason}/{obs.long_blackout_supervisor_reason}",
        ),
        report.check(
            "link_recovery_long_blackout_recovered",
            obs.long_blackout_recovered_fresh and obs.long_blackout_supervisor_stays_latched,
        ),
        report.check(
            "link_recovery_signed_traffic_active",
            obs.signed_frames_verified >= 50 and obs.signed_frames_sent >= 30,
            f"verified={obs.signed_frames_verified} sent={obs.signed_frames_sent}",
        ),
        report.check(
            "link_recovery_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "link_recovery_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_link_recovery_messages(
    obs: LinkRecoveryObservation,
    messages: list[object],
    *,
    target_system: int,
    guided_custom_mode: int,
    brake_custom_mode: int,
    rtl_custom_mode: int,
    land_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "brake" and is_fence_breach_text(text):
                obs.brake_statustext_gcs = True
            if phase == "recover" and is_fence_cleared_text(text):
                obs.recovery_statustext_cleared = True
            if phase in ("batt_low", "batt_crt"):
                if is_battery_low_text(text):
                    obs.batt_low_statustext_seen = True
                if is_battery_critical_text(text):
                    obs.batt_crt_statustext_seen = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if phase == "brake" and obs.last_custom_mode == brake_custom_mode:
                obs.brake_mode_gcs = True
            elif phase == "recover" and obs.last_custom_mode == guided_custom_mode:
                obs.recovery_guided_gcs = True
            elif phase == "signed_land" and obs.last_custom_mode == land_custom_mode:
                obs.signed_land_mode_gcs = True
            elif phase == "batt_low" and obs.last_custom_mode == rtl_custom_mode:
                if not obs.batt_low_rtl_gcs and t0 is not None:
                    obs.batt_low_response_s = time.monotonic() - t0
                obs.batt_low_rtl_gcs = True
            elif phase == "batt_crt":
                if obs.last_custom_mode == land_custom_mode:
                    if not obs.batt_crt_land_gcs and t0 is not None:
                        obs.batt_crt_response_s = time.monotonic() - t0
                    obs.batt_crt_land_gcs = True
                    obs.batt_crt_land_stays_land = not obs.batt_crt_land_exited
                elif obs.batt_crt_land_gcs:
                    obs.batt_crt_land_exited = True
                    obs.batt_crt_land_stays_land = False
                if obs.batt_crt_land_gcs and not obs.armed_last:
                    if (
                        not obs.gcs_disarmed
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


@dataclass
class AvoidanceObservation:
    """Recorded observations for the additive proximity avoidance, rangefinder AGL & report-only fence gate."""

    home_ack_accepted: bool = False
    home_position_aligned: bool = False
    home_distance_m: float | None = None
    distance_interval_ack_accepted: bool = False
    ext_interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    initial_proximity_unhealthy: bool = False
    negative_arm_result: int | None = None
    negative_armed: bool = False
    negative_arm_prearm_text: bool = False
    proximity_healthy_after_stream: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    hover_rangefinder_m: float | None = None
    hover_rangefinder_aligned: bool = False
    peak_rangefinder_m: float = 0.0
    post_descent_rangefinder_m: float | None = None
    vertical_supervisor_no_clamp_or_kill: bool = True
    attitude_state_seen: bool = False
    max_tilt_observed_deg: float = 0.0
    ground_clearance_clamp_blocked_down: bool = False
    ground_clearance_clamp_allowed_up: bool = False
    outbound_obstacle_frames: int = 0
    max_along_with_wall_m: float = 0.0
    final_along_with_wall_m: float = 0.0
    wall_supervisor_no_clamp_or_kill: bool = True
    software_obstacle_clamp_blocked_fwd: bool = False
    software_obstacle_clamp_allowed_back: bool = False
    report_only_breach_seen: bool = False
    report_only_breach_type: int | None = None
    report_only_breach_mitigation: int | None = None
    report_only_breach_count: int = 0
    report_only_stayed_guided: bool = False
    report_only_max_radius_m: float = 0.0
    software_fence_breach_suppressed: bool = False
    rtl_ack_accepted: bool = False
    rtl_ack_s: float | None = None
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_breach_cleared: bool = False
    rtl_statustext_cleared: bool = False
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    armed_last: bool = True
    last_custom_mode: int | None = None
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_avoidance_observation(
    report: Report,
    obs: AvoidanceObservation,
    *,
    fence_clear_statustext: bool = True,
) -> bool:
    """Check proximity avoidance, rangefinder AGL, report-only fence suppression, and touchdown fail-closed."""
    climb_ok = (
        math.isfinite(obs.peak_rangefinder_m)
        and obs.peak_rangefinder_m >= AVOIDANCE_CLIMB_TARGET_AGL_M
        and obs.post_descent_rangefinder_m is not None
        and math.isfinite(obs.post_descent_rangefinder_m)
        and 0.0 <= obs.post_descent_rangefinder_m <= AVOIDANCE_DESCENT_TARGET_AGL_M
        and (obs.peak_rangefinder_m - obs.post_descent_rangefinder_m) >= AVOIDANCE_MIN_CLIMB_DELTA_M
    )
    wall_ok = (
        obs.outbound_obstacle_frames >= 50
        and math.isfinite(obs.max_along_with_wall_m)
        and math.isfinite(obs.final_along_with_wall_m)
        and AVOIDANCE_WALL_MIN_ADVANCE_M <= obs.max_along_with_wall_m <= AVOIDANCE_WALL_MAX_ALONG_M
        and obs.final_along_with_wall_m <= AVOIDANCE_WALL_SETTLE_MAX_ALONG_M
    )
    rtl_ack_ok = (
        obs.rtl_ack_accepted
        and obs.rtl_ack_s is not None
        and math.isfinite(obs.rtl_ack_s)
        and 0.0 <= obs.rtl_ack_s <= AVOIDANCE_ACK_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= AVOIDANCE_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check("avoidance_home_ack_accepted", obs.home_ack_accepted),
        report.check(
            "avoidance_home_position_aligned",
            obs.home_position_aligned
            and obs.home_distance_m is not None
            and math.isfinite(obs.home_distance_m)
            and 0.0 <= obs.home_distance_m <= 2.0,
            obs.home_distance_m,
        ),
        report.check(
            "avoidance_interval_acks_accepted",
            obs.distance_interval_ack_accepted and obs.ext_interval_ack_accepted,
        ),
        report.check("avoidance_ground_landed_state", obs.ground_landed_state_ok),
        report.check("avoidance_initial_proximity_unhealthy", obs.initial_proximity_unhealthy),
        report.check(
            "avoidance_negative_arm_rejected_no_prx",
            obs.negative_arm_result is not None
            and obs.negative_arm_result != MAV_RESULT_ACCEPTED
            and not obs.negative_armed
            and obs.negative_arm_prearm_text,
            obs.negative_arm_result,
        ),
        report.check("avoidance_proximity_healthy_after_stream", obs.proximity_healthy_after_stream),
        report.check(
            "avoidance_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("avoidance_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check(
            "avoidance_hover_rangefinder_aligned",
            obs.hover_rangefinder_aligned
            and obs.hover_rangefinder_m is not None
            and math.isfinite(obs.hover_rangefinder_m)
            and obs.hover_rangefinder_m > 0.0,
            obs.hover_rangefinder_m,
        ),
        report.check(
            "avoidance_3d_climb_descent_rangefinder",
            climb_ok and obs.vertical_supervisor_no_clamp_or_kill,
            f"peak={obs.peak_rangefinder_m:.2f} post={obs.post_descent_rangefinder_m}",
        ),
        report.check(
            "avoidance_attitude_within_tilt_limit",
            obs.attitude_state_seen
            and math.isfinite(obs.max_tilt_observed_deg)
            and 0.0 <= obs.max_tilt_observed_deg < AVOIDANCE_MAX_TILT_DEG,
            round(obs.max_tilt_observed_deg, 2) if math.isfinite(obs.max_tilt_observed_deg) else obs.max_tilt_observed_deg,
        ),
        report.check(
            "avoidance_ground_clearance_probe",
            obs.ground_clearance_clamp_blocked_down and obs.ground_clearance_clamp_allowed_up,
        ),
        report.check(
            "avoidance_autopilot_wall_braked",
            wall_ok and obs.wall_supervisor_no_clamp_or_kill,
            f"obs={obs.outbound_obstacle_frames} max={obs.max_along_with_wall_m:.2f} final={obs.final_along_with_wall_m:.2f}",
        ),
        report.check(
            "avoidance_software_obstacle_probe",
            obs.software_obstacle_clamp_blocked_fwd and obs.software_obstacle_clamp_allowed_back,
        ),
        report.check(
            "avoidance_report_only_fence_breach_guided",
            obs.report_only_breach_seen
            and obs.report_only_breach_type == FENCE_BREACH_BOUNDARY
            and obs.report_only_breach_mitigation == FENCE_MITIGATE_NONE
            and obs.report_only_breach_count >= 1
            and obs.report_only_stayed_guided
            and math.isfinite(obs.report_only_max_radius_m)
            and obs.report_only_max_radius_m >= AVOIDANCE_FENCE_RADIUS_M,
            f"r={obs.report_only_max_radius_m:.2f} type={obs.report_only_breach_type} mit={obs.report_only_breach_mitigation} guided={obs.report_only_stayed_guided}",
        ),
        report.check(
            "avoidance_software_fence_breach_suppressed",
            obs.software_fence_breach_suppressed,
        ),
        report.check("avoidance_rtl_ack_accepted", rtl_ack_ok, obs.rtl_ack_s),
        report.check(
            "avoidance_rtl_mode_entered",
            obs.rtl_mode_gcs
            and obs.rtl_mode_stays_rtl
            and not obs.rtl_mode_exited
            and obs.rtl_mode_adapter,
        ),
        report.check(
            "avoidance_rtl_fence_breach_cleared",
            obs.rtl_breach_cleared
            and (obs.rtl_statustext_cleared if fence_clear_statustext else True),
        ),
        report.check(
            "avoidance_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else obs.altitude_before_rtl_m,
        ),
        report.check(
            "avoidance_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("avoidance_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("avoidance_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("avoidance_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("avoidance_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("avoidance_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "avoidance_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("avoidance_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("avoidance_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "avoidance_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "avoidance_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_avoidance_messages(
    obs: AvoidanceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "rtl":
                if is_fence_cleared_text(text):
                    obs.rtl_statustext_cleared = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if phase == "rtl":
                if obs.last_custom_mode == rtl_custom_mode:
                    obs.rtl_mode_gcs = True
                    obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
                elif obs.rtl_mode_gcs:
                    obs.rtl_mode_exited = True
                    obs.rtl_mode_stays_rtl = False
                if obs.rtl_mode_gcs and not obs.armed_last:
                    if (
                        not obs.gcs_disarmed
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


@dataclass
class GpsLandEscalationObservation:
    """Recorded observations for disarmed key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation & RC-kill priority."""

    key_a_verified_frames: int = 0
    key_b_rotation_sent: bool = False
    key_b_verified_frames: int = 0
    retired_key_a_inbound_rejected: bool = False
    retired_key_a_pose_unchanged: bool = False
    retired_key_a_cmd_rejected_by_autopilot: bool = False
    signed_home_ack_accepted: bool = False
    signed_home_position_aligned: bool = False
    signed_home_distance_m: float | None = None
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    clear_camera_kept: bool = False
    clear_camera_weight: float | None = None
    rain_wind_camera_weight: float | None = None
    bystander_camera_rejected: bool = False
    bystander_gnss_kept: bool = False
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    attitude_state_seen: bool = False
    max_tilt_observed_deg: float = 0.0
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_fix_type_after_loss: int | None = None
    supervisor_land_latched: bool = False
    supervisor_land_reason_seen: bool = False
    signed_land_command_count: int = 0
    rtl_command_not_sent: bool = True
    signed_land_ack_accepted: bool = False
    signed_land_ack_s: float | None = None
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    land_mode_response_s: float | None = None
    ekf_failsafe_seen: bool = False
    post_loss_nonzero_setpoints: int = 0
    non_guided_suppressed: bool = False
    no_fence_breach: bool = True
    altitude_before_loss_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    rc_kill_reported: bool = False
    rc_kill_outranked_land_escalation: bool = False
    rc_kill_no_extra_command_long: bool = False
    armed_last: bool = True
    last_custom_mode: int | None = None
    signed_frames_verified_final: int = 0
    signed_frames_sent_final: int = 0
    signature_errors_transition: int = 0
    signature_errors_delta: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_gps_land_escalation_observation(
    report: Report, obs: GpsLandEscalationObservation
) -> bool:
    """Check key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation, and RC-kill override fail-closed."""
    weather_ok = (
        obs.clear_camera_weight is not None
        and math.isfinite(obs.clear_camera_weight)
        and abs(obs.clear_camera_weight - 1.0) <= 0.02
        and obs.rain_wind_camera_weight is not None
        and math.isfinite(obs.rain_wind_camera_weight)
        and abs(obs.rain_wind_camera_weight - 0.28) <= 0.02
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and math.isfinite(obs.gps_loss_detected_s)
        and 0.0 <= obs.gps_loss_detected_s <= GPS_LAND_ESC_GPS_LOSS_LIMIT_S
        and obs.gps_fix_type_after_loss is not None
        and obs.gps_fix_type_after_loss < 3
    )
    ack_ok = (
        obs.signed_land_ack_accepted
        and obs.signed_land_ack_s is not None
        and math.isfinite(obs.signed_land_ack_s)
        and 0.0 <= obs.signed_land_ack_s <= GPS_LAND_ESC_ACK_LIMIT_S
    )
    land_time_ok = (
        obs.land_mode_response_s is not None
        and math.isfinite(obs.land_mode_response_s)
        and 0.0 <= obs.land_mode_response_s <= GPS_LAND_ESC_LAND_MODE_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_loss_m) and obs.altitude_before_loss_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= GPS_LAND_ESC_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "gps_land_esc_key_rotation_succeeded",
            obs.key_a_verified_frames >= 5
            and obs.key_b_rotation_sent
            and obs.key_b_verified_frames >= 10,
            f"a={obs.key_a_verified_frames} b={obs.key_b_verified_frames}",
        ),
        report.check(
            "gps_land_esc_retired_key_a_inbound_rejected",
            obs.retired_key_a_inbound_rejected and obs.retired_key_a_pose_unchanged,
        ),
        report.check(
            "gps_land_esc_retired_key_a_cmd_rejected",
            obs.retired_key_a_cmd_rejected_by_autopilot,
        ),
        report.check(
            "gps_land_esc_signed_home_position",
            obs.signed_home_ack_accepted
            and obs.signed_home_position_aligned
            and obs.signed_home_distance_m is not None
            and math.isfinite(obs.signed_home_distance_m)
            and 0.0 <= obs.signed_home_distance_m <= 2.0,
            obs.signed_home_distance_m,
        ),
        report.check("gps_land_esc_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("gps_land_esc_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "gps_land_esc_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("gps_land_esc_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("gps_land_esc_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "gps_land_esc_camera_weather_attention",
            obs.clear_camera_kept and weather_ok,
            f"clear={obs.clear_camera_weight} rain_wind={obs.rain_wind_camera_weight}",
        ),
        report.check(
            "gps_land_esc_bystander_camera_rejected",
            obs.bystander_camera_rejected and obs.bystander_gnss_kept,
        ),
        report.check(
            "gps_land_esc_follow_motion_2m",
            math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= GPS_LAND_ESC_MIN_MOTION_M,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("gps_land_esc_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "gps_land_esc_attitude_within_tilt_limit",
            obs.attitude_state_seen
            and math.isfinite(obs.max_tilt_observed_deg)
            and 0.0 <= obs.max_tilt_observed_deg < GPS_LAND_ESC_MAX_TILT_DEG,
            round(obs.max_tilt_observed_deg, 2) if math.isfinite(obs.max_tilt_observed_deg) else obs.max_tilt_observed_deg,
        ),
        report.check("gps_land_esc_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "gps_land_esc_gps_loss_detected",
            gps_loss_ok,
            f"s={obs.gps_loss_detected_s} fix={obs.gps_fix_type_after_loss}",
        ),
        report.check(
            "gps_land_esc_supervisor_land_latched",
            obs.supervisor_land_latched and obs.supervisor_land_reason_seen,
        ),
        report.check(
            "gps_land_esc_single_shot_signed_land_cmd",
            obs.signed_land_command_count == 1 and obs.rtl_command_not_sent,
            f"land_cmds={obs.signed_land_command_count} no_rtl={obs.rtl_command_not_sent}",
        ),
        report.check("gps_land_esc_signed_land_ack", ack_ok, obs.signed_land_ack_s),
        report.check(
            "gps_land_esc_land_mode_before_ekf",
            obs.land_mode_gcs
            and obs.land_mode_stays_land
            and not obs.land_mode_exited
            and obs.land_mode_adapter
            and not obs.ekf_failsafe_seen
            and land_time_ok,
            obs.land_mode_response_s,
        ),
        report.check(
            "gps_land_esc_post_loss_setpoints_zero",
            obs.post_loss_nonzero_setpoints == 0,
            obs.post_loss_nonzero_setpoints,
        ),
        report.check("gps_land_esc_non_guided_suppressed", obs.non_guided_suppressed),
        report.check("gps_land_esc_no_fence_breach", obs.no_fence_breach),
        report.check(
            "gps_land_esc_altitude_before_loss_4m",
            alt_before_ok,
            round(obs.altitude_before_loss_m, 3) if math.isfinite(obs.altitude_before_loss_m) else obs.altitude_before_loss_m,
        ),
        report.check(
            "gps_land_esc_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("gps_land_esc_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("gps_land_esc_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("gps_land_esc_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("gps_land_esc_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("gps_land_esc_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "gps_land_esc_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("gps_land_esc_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("gps_land_esc_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "gps_land_esc_rc_kill_outranks_escalation",
            obs.rc_kill_reported
            and obs.rc_kill_outranked_land_escalation
            and obs.rc_kill_no_extra_command_long,
        ),
        report.check(
            "gps_land_esc_signature_errors_exact",
            0 <= obs.signature_errors_transition <= 60
            and obs.signature_errors_delta == 1
            and obs.signed_frames_verified_final >= 50
            and obs.signed_frames_sent_final >= 30,
            f"sig_trans={obs.signature_errors_transition} sig_delta={obs.signature_errors_delta} verified={obs.signed_frames_verified_final} sent={obs.signed_frames_sent_final}",
        ),
        report.check(
            "gps_land_esc_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "gps_land_esc_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_gps_land_esc_messages(
    obs: GpsLandEscalationObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_seen = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == land_custom_mode:
                if not obs.land_mode_gcs and t0 is not None:
                    obs.land_mode_response_s = time.monotonic() - t0
                obs.land_mode_gcs = True
                obs.land_mode_stays_land = not obs.land_mode_exited
            elif obs.land_mode_gcs:
                obs.land_mode_exited = True
                obs.land_mode_stays_land = False
            if obs.land_mode_gcs and not obs.armed_last:
                if (
                    not obs.gcs_disarmed
                    and not obs.gcs_rearmed_after_disarm
                    and t0 is not None
                ):
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class HealthGatesObservation:
    """Observed live telemetry & SafetySupervisor health-gate outcomes."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_battery_ok: bool = False
    baseline_battery_voltage_v: float | None = None
    baseline_battery_remaining_pct: int | None = None
    baseline_ekf_healthy: bool = False
    baseline_ekf_max_variance: float | None = None
    baseline_vibration_seen: bool = False
    baseline_vibration_max_mps2: float | None = None
    baseline_vibration_clipping: int | None = None
    healthy_command_passed: bool = False
    sim_vib_set: bool = False
    elevated_vibration_max_mps2: float | None = None
    vibration_gate_passed_above: bool = False
    vibration_gate_clamped_below: bool = False
    sim_vib_restored: bool = False
    sim_batt_low_set: bool = False
    battery_low_state_seen: bool = False
    battery_low_voltage_v: float | None = None
    battery_ok_gate_clamped: bool = False
    battery_remaining_gate_passed: bool = False
    battery_remaining_gate_clamped: bool = False
    sim_batt_crt_set: bool = False
    battery_crt_state_seen: bool = False
    battery_crt_voltage_v: float | None = None
    altitude_before_ekf_m: float = 0.0
    sim_gps_disable_set: bool = False
    ekf_degraded_seen: bool = False
    ekf_degraded_max_variance: float | None = None
    ekf_degraded_flags: int | None = None
    mode_before_land_cmd: int | None = None
    ekf_failsafe_text_seen: bool = False
    ekf_supervisor_land_latched: bool = False
    ekf_supervisor_land_reason_seen: bool = False
    ekf_land_cmd_sent: bool = False
    ekf_land_ack_accepted: bool = False
    ekf_escalation_confirmed: bool = False
    land_mode_gcs: bool = False
    land_mode_adapter: bool = False
    land_mode_stays_land: bool = False
    gcs_land_mode_exited: bool = False
    post_degrade_setpoints_zero: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_health_gates_observation(report: Report, obs: HealthGatesObservation) -> bool:
    """Record every live health_gates check fail-closed and return overall pass."""
    results = [
        report.check("health_gates_modes_available", obs.modes_available),
        report.check("health_gates_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("health_gates_ground_landed_state", obs.ground_landed_state_seen),
        report.check("health_gates_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("health_gates_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "health_gates_baseline_battery_ok",
            obs.baseline_battery_ok
            and obs.baseline_battery_voltage_v is not None
            and math.isfinite(obs.baseline_battery_voltage_v)
            and 11.0 <= obs.baseline_battery_voltage_v <= 14.0
            and obs.baseline_battery_remaining_pct is not None
            and 0 <= obs.baseline_battery_remaining_pct <= 100,
            f"v={obs.baseline_battery_voltage_v!r} rem={obs.baseline_battery_remaining_pct!r}",
        ),
        report.check(
            "health_gates_baseline_ekf_healthy",
            obs.baseline_ekf_healthy
            and obs.baseline_ekf_max_variance is not None
            and math.isfinite(obs.baseline_ekf_max_variance)
            and 0.0 <= obs.baseline_ekf_max_variance < HEALTH_GATES_EKF_MAX_VAR,
            obs.baseline_ekf_max_variance,
        ),
        report.check(
            "health_gates_baseline_vibration_seen",
            obs.baseline_vibration_seen
            and obs.baseline_vibration_max_mps2 is not None
            and math.isfinite(obs.baseline_vibration_max_mps2)
            and obs.baseline_vibration_max_mps2 >= 0.0
            and obs.baseline_vibration_clipping is not None
            and obs.baseline_vibration_clipping >= 0,
            f"max={obs.baseline_vibration_max_mps2!r} clip={obs.baseline_vibration_clipping!r}",
        ),
        report.check("health_gates_healthy_command_passed", obs.healthy_command_passed),
        report.check(
            "health_gates_vibration_gate_clamped",
            obs.sim_vib_set
            and obs.sim_vib_restored
            and obs.baseline_vibration_max_mps2 is not None
            and math.isfinite(obs.baseline_vibration_max_mps2)
            and obs.elevated_vibration_max_mps2 is not None
            and math.isfinite(obs.elevated_vibration_max_mps2)
            and obs.elevated_vibration_max_mps2 >= HEALTH_GATES_VIB_TARGET_MPS2
            and obs.elevated_vibration_max_mps2 > obs.baseline_vibration_max_mps2 * 2.0
            and obs.vibration_gate_passed_above
            and obs.vibration_gate_clamped_below,
            f"base={obs.baseline_vibration_max_mps2!r} elev={obs.elevated_vibration_max_mps2!r}",
        ),
        report.check(
            "health_gates_battery_low_state_seen",
            obs.sim_batt_low_set
            and obs.battery_low_state_seen
            and obs.battery_low_voltage_v is not None
            and math.isfinite(obs.battery_low_voltage_v)
            and 8.0 <= obs.battery_low_voltage_v <= HEALTH_GATES_BATT_LOW_TEST_VOLT + 0.25,
            obs.battery_low_voltage_v,
        ),
        report.check("health_gates_battery_ok_gate_clamped", obs.battery_ok_gate_clamped),
        report.check(
            "health_gates_battery_remaining_gate_clamped",
            obs.battery_remaining_gate_passed and obs.battery_remaining_gate_clamped,
        ),
        report.check(
            "health_gates_battery_crt_state_seen",
            obs.sim_batt_crt_set
            and obs.battery_crt_state_seen
            and obs.battery_crt_voltage_v is not None
            and math.isfinite(obs.battery_crt_voltage_v)
            and 8.0 <= obs.battery_crt_voltage_v <= HEALTH_GATES_BATT_CRT_TEST_VOLT + 0.25,
            obs.battery_crt_voltage_v,
        ),
        report.check(
            "health_gates_altitude_before_ekf_4m",
            math.isfinite(obs.altitude_before_ekf_m) and obs.altitude_before_ekf_m >= 4.0,
            round(obs.altitude_before_ekf_m, 3) if math.isfinite(obs.altitude_before_ekf_m) else None,
        ),
        report.check("health_gates_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "health_gates_ekf_degraded_seen",
            obs.ekf_degraded_seen,
            f"var={obs.ekf_degraded_max_variance!r} flags={obs.ekf_degraded_flags!r}",
        ),
        report.check(
            "health_gates_mode_guided_before_land_cmd",
            obs.guided_custom_mode is not None
            and obs.mode_before_land_cmd == obs.guided_custom_mode
            and not obs.ekf_failsafe_text_seen,
            f"mode_before={obs.mode_before_land_cmd!r} guided={obs.guided_custom_mode!r} "
            f"ekf_fs_txt={obs.ekf_failsafe_text_seen!r}",
        ),
        report.check(
            "health_gates_ekf_supervisor_land_latched",
            obs.ekf_supervisor_land_latched and obs.ekf_supervisor_land_reason_seen,
        ),
        report.check("health_gates_ekf_land_cmd_sent", obs.ekf_land_cmd_sent),
        report.check("health_gates_ekf_land_ack_accepted", obs.ekf_land_ack_accepted),
        report.check("health_gates_ekf_escalation_confirmed", obs.ekf_escalation_confirmed),
        report.check(
            "health_gates_land_mode_confirmed",
            obs.land_mode_gcs
            and obs.land_mode_adapter
            and obs.land_mode_stays_land
            and not obs.gcs_land_mode_exited,
        ),
        report.check(
            "health_gates_post_degrade_setpoints_zero",
            obs.post_degrade_setpoints_zero,
        ),
        report.check(
            "health_gates_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("health_gates_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("health_gates_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("health_gates_sim_hit_ground", obs.sim_hit_ground),
        report.check("health_gates_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("health_gates_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "health_gates_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("health_gates_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "health_gates_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= HEALTH_GATES_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("health_gates_no_fence_breach", obs.no_fence_breach),
        report.check(
            "health_gates_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "health_gates_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_health_gates_fence_status(
    obs: HealthGatesObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    for msg in messages:
        if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
    if fence_status is not None and (
        getattr(fence_status, "breach_status", 0) != 0
        or getattr(fence_status, "breach_count", 0) > 0
    ):
        obs.no_fence_breach = False


def _ingest_health_gates_messages(
    obs: HealthGatesObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if "ekf failsafe" in text.lower():
                obs.ekf_failsafe_text_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            custom_mode = int(getattr(msg, "custom_mode", -1))
            obs.armed_last = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            if custom_mode == land_custom_mode:
                obs.land_mode_gcs = True
            elif obs.land_mode_gcs:
                obs.gcs_land_mode_exited = True
            if obs.land_mode_gcs and not obs.armed_last and custom_mode == land_custom_mode:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm:
                    obs.disarm_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class ParamAuditReplayObservation:
    """Observed live param-audit, GNSS/board-voltage gating, decision audit & offline replay outcomes."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    ground_landed_state_seen: bool = False
    audited_params_ok: bool = False
    audited_param_count: int = 0
    param_index_read_ok: bool = False
    vfr_hud_received: bool = False
    vfr_hud_airborne_throttle_ok: bool = False
    power_status_received: bool = False
    board_voltage_v: float | None = None
    board_voltage_pass_ok: bool = False
    board_voltage_clamp_ok: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_supervised_pass: bool = False
    sim_gps_numsats_set: bool = False
    sats_low_clamped: bool = False
    sats_low_observed: int | None = None
    sim_gps_numsats_restored: bool = False
    sats_restored_passed: bool = False
    sim_gps_acc_set: bool = False
    h_acc_high_clamped: bool = False
    h_acc_high_observed_m: float | None = None
    sim_gps_acc_restored: bool = False
    h_acc_restored_passed: bool = False
    live_hdop_observed: float | None = None
    hdop_pass_ok: bool = False
    hdop_clamp_ok: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_json_roundtrip_ok: bool = False
    privacy_strip_ok: bool = False
    replay_params_matched: bool = False
    replay_vfr_and_power_matched: bool = False
    replay_degraded_gnss_observed: bool = False
    replay_audit_parity_exact: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_privacy_no_lat_lon: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def param_audit_replay_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_count: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity between live and replay audits."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_count or len(replay_decisions) != expected_count:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_count
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("gps_satellites_low", 0)) >= 1
        and int(live_reasons.get("gps_h_acc_high", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_param_audit_replay_observation(
    report: Report, obs: ParamAuditReplayObservation
) -> bool:
    """Record every live param_audit_replay check fail-closed and return overall pass."""
    results = [
        report.check("par_modes_available", obs.modes_available),
        report.check("par_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("par_ground_landed_state", obs.ground_landed_state_seen),
        report.check(
            "par_serial1_param_audit",
            obs.audited_params_ok
            and obs.audited_param_count == len(PARAM_AUDIT_REPLAY_AUDIT_NAMES)
            and obs.param_index_read_ok,
            f"count={obs.audited_param_count} idx_ok={obs.param_index_read_ok}",
        ),
        report.check(
            "par_vfr_hud_live",
            obs.vfr_hud_received and obs.vfr_hud_airborne_throttle_ok,
        ),
        report.check(
            "par_power_status_and_voltage_bracket",
            obs.power_status_received
            and obs.board_voltage_v is not None
            and math.isfinite(obs.board_voltage_v)
            and abs(obs.board_voltage_v - 5.0) <= 0.15
            and obs.board_voltage_pass_ok
            and obs.board_voltage_clamp_ok,
            f"vcc={obs.board_voltage_v!r} pass={obs.board_voltage_pass_ok} clamp={obs.board_voltage_clamp_ok}",
        ),
        report.check("par_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("par_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check("par_baseline_supervised_pass", obs.baseline_supervised_pass),
        report.check(
            "par_gps_sats_gate",
            obs.sim_gps_numsats_set
            and obs.sats_low_clamped
            and obs.sats_low_observed is not None
            and obs.sats_low_observed <= PARAM_AUDIT_REPLAY_LOW_SATS
            and obs.sim_gps_numsats_restored
            and obs.sats_restored_passed,
            f"obs_sats={obs.sats_low_observed!r}",
        ),
        report.check(
            "par_gps_h_acc_gate",
            obs.sim_gps_acc_set
            and obs.h_acc_high_clamped
            and obs.h_acc_high_observed_m is not None
            and math.isfinite(obs.h_acc_high_observed_m)
            and obs.h_acc_high_observed_m >= 2.0
            and obs.sim_gps_acc_restored
            and obs.h_acc_restored_passed,
            f"obs_h_acc={obs.h_acc_high_observed_m!r}",
        ),
        report.check(
            "par_gps_hdop_bracket",
            obs.live_hdop_observed is not None
            and math.isfinite(obs.live_hdop_observed)
            and 1.0 < obs.live_hdop_observed < 2.0
            and obs.hdop_pass_ok
            and obs.hdop_clamp_ok,
            f"hdop={obs.live_hdop_observed!r}",
        ),
        report.check(
            "par_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else None,
        ),
        report.check("par_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "par_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "par_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("par_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("par_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("par_sim_hit_ground", obs.sim_hit_ground),
        report.check("par_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("par_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "par_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("par_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "par_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= PARAM_AUDIT_REPLAY_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("par_no_fence_breach", obs.no_fence_breach),
        report.check(
            "par_capture_json_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_json_roundtrip_ok
            and obs.privacy_strip_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check(
            "par_replay_telemetry_parity",
            obs.replay_params_matched
            and obs.replay_vfr_and_power_matched
            and obs.replay_degraded_gnss_observed
            and obs.replay_disarmed_final,
        ),
        report.check("par_replay_audit_parity_exact", obs.replay_audit_parity_exact),
        report.check(
            "par_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("par_audit_privacy_no_lat_lon", obs.audit_privacy_no_lat_lon),
        report.check(
            "par_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "par_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_par_fence_status(
    obs: ParamAuditReplayObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    for msg in messages:
        if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
    if fence_status is not None and (
        getattr(fence_status, "breach_status", 0) != 0
        or getattr(fence_status, "breach_count", 0) > 0
    ):
        obs.no_fence_breach = False


def _ingest_par_messages(
    obs: ParamAuditReplayObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            custom_mode = int(getattr(msg, "custom_mode", -1))
            obs.armed_last = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            if custom_mode == rtl_custom_mode:
                obs.rtl_mode_gcs = True
            elif obs.rtl_mode_gcs:
                obs.gcs_rtl_mode_exited = True
            if obs.rtl_mode_gcs and not obs.armed_last and custom_mode == rtl_custom_mode:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm:
                    obs.disarm_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class PilotTakeoverActuatorObservation:
    """Collected live observations for Scenario #18 (`pilot_takeover_actuator`)."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    loiter_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    autopilot_version_received: bool = False
    firmware_version_matched: bool = False
    firmware_custom_hash_matched: bool = False
    firmware_capabilities_ok: bool = False
    interval_acks_accepted: bool = False
    nav_controller_output_received: bool = False
    system_time_received: bool = False
    system_time_monotonic_ok: bool = False
    system_time_rollback_count: int = 0
    system_time_max_rollback_ms: int = 0
    servo_output_raw_received: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_guided_follow_pass: bool = False
    nominal_hover_max_motor_us: int | None = None
    pilot_loiter_mode_adapter: bool = False
    pilot_loiter_mode_gcs: bool = False
    pilot_takeover_clamped_zero: bool = False
    pilot_takeover_zero_fighting: bool = False
    pilot_return_guided_ok: bool = False
    post_takeover_follow_resumed: bool = False
    sim_engine_fail_set: bool = False
    sim_engine_mul_set: bool = False
    saturated_motor1_peak_us: int | None = None
    servo_saturation_clamped: bool = False
    sim_engine_mul_restored: bool = False
    post_recovery_motor1_us: int | None = None
    post_recovery_follow_passed: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_envelope_roundtrip_ok: bool = False
    privacy_strip_policy_ok: bool = False
    replay_telemetry_parity_ok: bool = False
    replay_audit_parity_exact: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_privacy_clean: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def pilot_takeover_actuator_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_count: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity for Scenario #18."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_count or len(replay_decisions) != expected_count:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_count
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("autopilot_non_guided", 0)) >= 1
        and int(live_reasons.get("servo_output_saturated", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_pilot_takeover_actuator_observation(
    report: Report, obs: PilotTakeoverActuatorObservation
) -> bool:
    """Record every live pilot_takeover_actuator check fail-closed and return overall pass."""
    results = [
        report.check("pta_modes_available", obs.modes_available),
        report.check(
            "pta_autopilot_version_and_capabilities",
            obs.autopilot_version_received
            and obs.firmware_version_matched
            and obs.firmware_custom_hash_matched
            and obs.firmware_capabilities_ok,
        ),
        report.check("pta_interval_acks_accepted", obs.interval_acks_accepted),
        report.check(
            "pta_nav_and_servo_streams_live",
            obs.nav_controller_output_received and obs.servo_output_raw_received,
        ),
        report.check(
            "pta_system_time_monotonic",
            obs.system_time_received
            and obs.system_time_monotonic_ok
            and obs.system_time_rollback_count == 0
            and obs.system_time_max_rollback_ms == 0,
            f"rollbacks={obs.system_time_rollback_count} max_ms={obs.system_time_max_rollback_ms}",
        ),
        report.check("pta_ground_landed_state", obs.ground_landed_state_seen),
        report.check("pta_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("pta_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "pta_baseline_guided_follow_pass",
            obs.baseline_guided_follow_pass
            and obs.nominal_hover_max_motor_us is not None
            and 1100 <= obs.nominal_hover_max_motor_us < PILOT_TAKEOVER_SATURATION_US,
            f"hover_max_us={obs.nominal_hover_max_motor_us!r}",
        ),
        report.check(
            "pta_pilot_takeover_loiter_mode",
            obs.pilot_loiter_mode_adapter and obs.pilot_loiter_mode_gcs,
        ),
        report.check(
            "pta_pilot_takeover_clamped",
            obs.pilot_takeover_clamped_zero and obs.pilot_takeover_zero_fighting,
        ),
        report.check(
            "pta_pilot_return_guided_resumed",
            obs.pilot_return_guided_ok and obs.post_takeover_follow_resumed,
        ),
        report.check(
            "pta_motor_saturation_gate",
            obs.sim_engine_fail_set
            and obs.sim_engine_mul_set
            and obs.saturated_motor1_peak_us is not None
            and obs.saturated_motor1_peak_us >= PILOT_TAKEOVER_SATURATION_US
            and obs.servo_saturation_clamped,
            f"peak_m1_us={obs.saturated_motor1_peak_us!r}",
        ),
        report.check(
            "pta_motor_recovery_resumed",
            obs.sim_engine_mul_restored
            and obs.post_recovery_motor1_us is not None
            and obs.post_recovery_motor1_us < PILOT_TAKEOVER_SATURATION_US
            and obs.post_recovery_follow_passed,
            f"rec_m1_us={obs.post_recovery_motor1_us!r}",
        ),
        report.check(
            "pta_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else None,
        ),
        report.check("pta_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "pta_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "pta_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("pta_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("pta_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("pta_sim_hit_ground", obs.sim_hit_ground),
        report.check("pta_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("pta_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "pta_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("pta_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "pta_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= PILOT_TAKEOVER_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("pta_no_fence_breach", obs.no_fence_breach),
        report.check(
            "pta_capture_envelope_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_envelope_roundtrip_ok
            and obs.privacy_strip_policy_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check("pta_replay_telemetry_parity", obs.replay_telemetry_parity_ok and obs.replay_disarmed_final),
        report.check("pta_replay_audit_parity_exact", obs.replay_audit_parity_exact),
        report.check(
            "pta_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("pta_audit_privacy_clean", obs.audit_privacy_clean),
        report.check(
            "pta_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "pta_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_pta_fence_status(
    obs: PilotTakeoverActuatorObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    if fence_status is not None and getattr(fence_status, "breach_status", 0) != 0:
        obs.no_fence_breach = False
    for msg in messages:
        if (
            msg.get_srcSystem() != target_system
            or msg.get_srcComponent() != AUTOPILOT_COMPONENT
        ):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False


def _ingest_pta_rtl_messages(
    obs: PilotTakeoverActuatorObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            cm = int(getattr(msg, "custom_mode", -1))
            armed = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.armed_last = armed
            if cm == rtl_custom_mode:
                obs.rtl_mode_gcs = True
            elif obs.rtl_mode_gcs and armed:
                obs.gcs_rtl_mode_exited = True
            if obs.rtl_mode_gcs and not armed:
                if not obs.gcs_disarmed:
                    obs.disarm_s = round(time.monotonic() - t0, 3)
                obs.gcs_disarmed = True
            elif obs.gcs_disarmed and armed:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


@dataclass
class ImpairedEscalationObservation:
    """Recorded observations for wire-seq baseline, STATUSTEXT reassembly, dropped COMMAND_LONG(RTL) retries, and dropped COMMAND_ACK(LAND) mode confirmation."""

    signed_stream_verified: int = 0
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    wire_seq_gap_events_clean: int = -1
    wire_seq_gap_frames_clean: int = -1
    legacy_seq_gap_events_clean: int = 0
    legacy_seq_gap_frames_clean: int = 0
    unknown_msgid_delta_clean: int = 0
    statustext_utf8_reassembled_ok: bool = False
    statustext_utf8_chunk_count: int = 0
    statustext_incomplete_dropped: int = 0
    escalation_order: list[str] = field(default_factory=list)
    rtl_dropped_confirmations: list[int] = field(default_factory=list)
    rtl_stayed_guided_during_drops: bool = False
    rtl_supervisor_confirmed: bool = False
    rtl_supervisor_attempts: int = 0
    rtl_supervisor_exhausted: bool = False
    rtl_supervisor_last_ack_result: int | None = None
    rtl_pending_confirmation: int | None = None
    rtl_pending_attempts: int = 0
    rtl_pending_ack_accepted: bool = False
    rtl_command_long_count: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    rtl_non_guided_suppressed: bool = False
    rtl_post_dropout_setpoints_count: int = 0
    rtl_post_dropout_nonzero_setpoints: int = 0
    guided_recovery_ack_accepted: bool = False
    guided_restored_gcs: bool = False
    guided_restored_adapter: bool = False
    supervisor_reset_clean: bool = False
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_fix_type_after_loss: int | None = None
    land_dropped_ack_count: int = 0
    land_adapter_ack_is_none: bool = False
    wire_seq_gap_events_post_ack_drop: int = 0
    land_supervisor_confirmed: bool = False
    land_supervisor_attempts: int = 0
    land_supervisor_exhausted: bool = False
    land_supervisor_last_ack_result: int | None = None
    land_command_long_count: int = 0
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    land_mode_response_s: float | None = None
    ekf_failsafe_seen: bool = False
    land_post_loss_setpoints_count: int = 0
    land_post_loss_nonzero_setpoints: int = 0
    land_non_guided_suppressed: bool = False
    no_fence_breach: bool = True
    altitude_before_land_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter_reassembled: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    armed_last: bool = True
    last_custom_mode: int | None = None
    signed_frames_verified_final: int = 0
    signed_frames_sent_final: int = 0
    signature_errors_transition: int = 0
    signature_errors_delta: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_reassembled_statustexts: list[str] = field(default_factory=list)


def evaluate_impaired_escalation_observation(
    report: Report, obs: ImpairedEscalationObservation
) -> bool:
    """Fail-closed checks for --scenario impaired_escalation."""
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.5 <= obs.rtl_response_s <= IMPAIRED_ESC_RTL_RESPONSE_LIMIT_S
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and math.isfinite(obs.gps_loss_detected_s)
        and 0.0 <= obs.gps_loss_detected_s <= IMPAIRED_ESC_GPS_LOSS_LIMIT_S
        and obs.gps_fix_type_after_loss is not None
        and obs.gps_fix_type_after_loss < 3
    )
    land_time_ok = (
        obs.land_mode_response_s is not None
        and math.isfinite(obs.land_mode_response_s)
        and 0.0 <= obs.land_mode_response_s <= IMPAIRED_ESC_LAND_MODE_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_land_m) and obs.altitude_before_land_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= IMPAIRED_ESC_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check("imp_esc_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("imp_esc_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "imp_esc_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("imp_esc_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("imp_esc_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "imp_esc_follow_motion_2m",
            math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= IMPAIRED_ESC_MIN_MOTION_M,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("imp_esc_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "imp_esc_wire_seq_zero_gap_under_clean_link",
            obs.wire_seq_gap_events_clean == 0
            and obs.wire_seq_gap_frames_clean == 0
            and obs.legacy_seq_gap_events_clean > 0
            and obs.legacy_seq_gap_frames_clean > 0
            and obs.unknown_msgid_delta_clean > 0,
            f"wire=({obs.wire_seq_gap_events_clean},{obs.wire_seq_gap_frames_clean}) "
            f"legacy=({obs.legacy_seq_gap_events_clean},{obs.legacy_seq_gap_frames_clean}) "
            f"unk={obs.unknown_msgid_delta_clean}",
        ),
        report.check(
            "imp_esc_statustext_utf8_multichunk_reassembled",
            obs.statustext_utf8_reassembled_ok
            and obs.statustext_utf8_chunk_count == 3
            and obs.statustext_incomplete_dropped == 0,
            f"chunks={obs.statustext_utf8_chunk_count} dropped={obs.statustext_incomplete_dropped}",
        ),
        report.check(
            "imp_esc_dropout_escalation_order_valid",
            obs.escalation_order
            == ["tracking", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "imp_esc_rtl_first_two_attempts_dropped",
            obs.rtl_dropped_confirmations == [0, 1] and obs.rtl_stayed_guided_during_drops,
            obs.rtl_dropped_confirmations,
        ),
        report.check(
            "imp_esc_rtl_retry_confirmed_at_confirmation_2",
            obs.rtl_supervisor_confirmed
            and obs.rtl_supervisor_attempts == 3
            and not obs.rtl_supervisor_exhausted
            and obs.rtl_supervisor_last_ack_result == MAV_RESULT_ACCEPTED
            and obs.rtl_pending_confirmation == 2
            and obs.rtl_pending_attempts == 3
            and obs.rtl_pending_ack_accepted,
            f"att={obs.rtl_supervisor_attempts} conf={obs.rtl_pending_confirmation} ack={obs.rtl_supervisor_last_ack_result}",
        ),
        report.check(
            "imp_esc_rtl_no_extra_commands_after_confirm",
            obs.rtl_command_long_count == 3,
            obs.rtl_command_long_count,
        ),
        report.check(
            "imp_esc_rtl_mode_entered",
            obs.rtl_mode_gcs and obs.rtl_mode_adapter and rtl_time_ok,
            obs.rtl_response_s,
        ),
        report.check(
            "imp_esc_rtl_non_guided_and_zero_setpoints",
            obs.rtl_non_guided_suppressed
            and obs.rtl_post_dropout_setpoints_count > 0
            and obs.rtl_post_dropout_nonzero_setpoints == 0,
            f"total={obs.rtl_post_dropout_setpoints_count} nonzero={obs.rtl_post_dropout_nonzero_setpoints}",
        ),
        report.check(
            "imp_esc_guided_recovery_and_reset",
            obs.guided_recovery_ack_accepted
            and obs.guided_restored_gcs
            and obs.guided_restored_adapter
            and obs.supervisor_reset_clean,
        ),
        report.check("imp_esc_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "imp_esc_gps_loss_detected",
            gps_loss_ok,
            f"s={obs.gps_loss_detected_s} fix={obs.gps_fix_type_after_loss}",
        ),
        report.check(
            "imp_esc_land_ack_dropped_in_transport",
            obs.land_dropped_ack_count >= 1
            and obs.land_adapter_ack_is_none
            and obs.wire_seq_gap_events_post_ack_drop >= 1,
            f"dropped={obs.land_dropped_ack_count} wire_gaps={obs.wire_seq_gap_events_post_ack_drop}",
        ),
        report.check(
            "imp_esc_land_confirmed_via_mode_transition",
            obs.land_supervisor_confirmed
            and 1 <= obs.land_supervisor_attempts <= 3
            and not obs.land_supervisor_exhausted
            and obs.land_supervisor_last_ack_result is None
            and obs.land_command_long_count == obs.land_supervisor_attempts,
            f"att={obs.land_supervisor_attempts} cmds={obs.land_command_long_count} ack={obs.land_supervisor_last_ack_result}",
        ),
        report.check(
            "imp_esc_land_mode_before_ekf",
            obs.land_mode_gcs
            and obs.land_mode_stays_land
            and not obs.land_mode_exited
            and obs.land_mode_adapter
            and not obs.ekf_failsafe_seen
            and land_time_ok,
            obs.land_mode_response_s,
        ),
        report.check(
            "imp_esc_land_post_loss_setpoints_zero",
            obs.land_post_loss_setpoints_count > 0
            and obs.land_post_loss_nonzero_setpoints == 0
            and obs.land_non_guided_suppressed,
            f"total={obs.land_post_loss_setpoints_count} nonzero={obs.land_post_loss_nonzero_setpoints}",
        ),
        report.check("imp_esc_no_fence_breach", obs.no_fence_breach),
        report.check(
            "imp_esc_altitude_before_land_4m",
            alt_before_ok,
            round(obs.altitude_before_land_m, 3) if math.isfinite(obs.altitude_before_land_m) else obs.altitude_before_land_m,
        ),
        report.check(
            "imp_esc_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("imp_esc_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("imp_esc_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("imp_esc_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("imp_esc_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check(
            "imp_esc_disarm_statustext_adapter_reassembled",
            obs.disarm_statustext_adapter_reassembled,
        ),
        report.check(
            "imp_esc_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("imp_esc_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("imp_esc_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "imp_esc_signed_traffic_and_errors_clean",
            0 <= obs.signature_errors_transition <= 60
            and obs.signature_errors_delta == 0
            and obs.signed_frames_verified_final >= 50
            and obs.signed_frames_sent_final >= 30,
            f"sig_trans={obs.signature_errors_transition} sig_delta={obs.signature_errors_delta} verified={obs.signed_frames_verified_final} sent={obs.signed_frames_sent_final}",
        ),
        report.check(
            "imp_esc_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "imp_esc_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _ingest_impaired_escalation_messages(
    obs: ImpairedEscalationObservation,
    messages: list[object],
    *,
    target_system: int,
    guided_custom_mode: int,
    rtl_custom_mode: int,
    land_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            fields = fence_status_fields(msg)
            if fields["breach_status"] != 0 or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "land":
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if is_ekf_failsafe_text(text):
                    obs.ekf_failsafe_seen = True
        elif kind == "HEARTBEAT":
            cm = int(msg.custom_mode)
            obs.last_custom_mode = cm
            obs.armed_last = bool(int(msg.base_mode) & MAV_MODE_FLAG_SAFETY_ARMED)
            if phase == "rtl" and cm == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
            elif phase == "recover" and cm == guided_custom_mode:
                obs.guided_restored_gcs = True
            elif phase == "land":
                if cm == land_custom_mode:
                    if not obs.land_mode_gcs and t0 is not None:
                        obs.land_mode_response_s = time.monotonic() - t0
                    obs.land_mode_gcs = True
                    if not obs.land_mode_exited:
                        obs.land_mode_stays_land = True
                elif obs.land_mode_gcs:
                    obs.land_mode_exited = True
                    obs.land_mode_stays_land = False
                if obs.land_mode_gcs and not obs.armed_last and cm == land_custom_mode:
                    if (
                        obs.disarm_time_s is None
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


@dataclass
class SensorHealthStickOverrideObservation:
    """Observed live outcomes for Scenario #19 (`sensor_health_stick_override`)."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    scaled_imu_received: bool = False
    scaled_imu_accel_norm_g: float | None = None
    scaled_pressure_received: bool = False
    baseline_pressure_hpa: float | None = None
    mission_current_received: bool = False
    attitude_target_received: bool = False
    ahrs_received: bool = False
    ahrs_baseline_error_rp: float | None = None
    rc_channels_received: bool = False
    core_sensor_health_ok_ground: bool = False
    rc_receiver_health_observed: bool | None = None
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_guided_follow_pass: bool = False
    stick_override_rc_observed: int | None = None
    stick_override_stayed_guided: bool = False
    stick_override_clamped_zero: bool = False
    stick_override_restored_passed: bool = False
    sim_baro_glitch_set: bool = False
    baro_glitch_pressure_hpa: float | None = None
    baro_glitch_pressure_drop_hpa: float | None = None
    sim_baro_disable_set: bool = False
    baro_health_bit_cleared: bool = False
    baro_disable_stayed_guided: bool = False
    baro_disable_sensor_unhealthy_clamped: bool = False
    sim_baro_restored: bool = False
    baro_health_recovered: bool = False
    post_baro_recovery_follow_passed: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = math.inf
    final_altitude_m: float = math.inf
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    armed_last: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_envelope_roundtrip_ok: bool = False
    privacy_strip_policy_ok: bool = False
    replay_telemetry_parity_ok: bool = False
    audit_decisions_match: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_output_geo_free: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def sensor_health_stick_override_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_steps: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity for Scenario #19."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_steps or len(replay_decisions) != expected_steps:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_steps
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("pilot_stick_override", 0)) >= 1
        and int(live_reasons.get("sensor_unhealthy", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_sensor_health_stick_override_observation(
    report: Report, obs: SensorHealthStickOverrideObservation
) -> bool:
    """Record every live sensor_health_stick_override check fail-closed and return overall pass."""
    baro_drop_ok = (
        obs.baro_glitch_pressure_drop_hpa is not None
        and math.isfinite(obs.baro_glitch_pressure_drop_hpa)
        and obs.baro_glitch_pressure_drop_hpa >= SENSOR_HEALTH_BARO_MIN_DROP_HPA
    )
    results = [
        report.check("shso_modes_available", obs.modes_available),
        report.check("shso_interval_acks_accepted", obs.interval_acks_accepted),
        report.check(
            "shso_new_5msg_and_rc_live",
            obs.scaled_imu_received
            and obs.scaled_imu_accel_norm_g is not None
            and 0.5 <= obs.scaled_imu_accel_norm_g <= 2.5
            and obs.scaled_pressure_received
            and obs.baseline_pressure_hpa is not None
            and 700.0 <= obs.baseline_pressure_hpa <= 1100.0
            and obs.mission_current_received
            and obs.attitude_target_received
            and obs.ahrs_received
            and obs.ahrs_baseline_error_rp is not None
            and abs(obs.ahrs_baseline_error_rp) < 0.5
            and obs.rc_channels_received,
            f"imu={obs.scaled_imu_received} press={obs.scaled_pressure_received} "
            f"mc={obs.mission_current_received} att_t={obs.attitude_target_received} "
            f"ahrs={obs.ahrs_received} rc={obs.rc_channels_received}",
        ),
        report.check("shso_core_sensor_health_ground", obs.core_sensor_health_ok_ground),
        report.check("shso_ground_landed_state", obs.ground_landed_state_seen),
        report.check("shso_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("shso_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check("shso_baseline_guided_follow_pass", obs.baseline_guided_follow_pass),
        report.check(
            "shso_pilot_stick_override_clamped_in_guided",
            obs.stick_override_rc_observed == SENSOR_HEALTH_STICK_DEFLECT_PWM
            and obs.stick_override_stayed_guided
            and obs.stick_override_clamped_zero,
            f"rc1={obs.stick_override_rc_observed!r} guided={obs.stick_override_stayed_guided} "
            f"clamped={obs.stick_override_clamped_zero}",
        ),
        report.check("shso_pilot_stick_restored_resumed", obs.stick_override_restored_passed),
        report.check(
            "shso_baro_glitch_pressure_drop",
            obs.sim_baro_glitch_set and baro_drop_ok,
            f"drop_hpa={obs.baro_glitch_pressure_drop_hpa!r}",
        ),
        report.check(
            "shso_baro_disable_sensor_unhealthy_clamped",
            obs.sim_baro_disable_set
            and obs.baro_health_bit_cleared
            and obs.baro_disable_stayed_guided
            and obs.baro_disable_sensor_unhealthy_clamped,
            f"cleared={obs.baro_health_bit_cleared} guided={obs.baro_disable_stayed_guided} "
            f"clamped={obs.baro_disable_sensor_unhealthy_clamped}",
        ),
        report.check(
            "shso_baro_recovery_resumed",
            obs.sim_baro_restored
            and obs.baro_health_recovered
            and obs.post_baro_recovery_follow_passed,
        ),
        report.check(
            "shso_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else None,
        ),
        report.check("shso_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "shso_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "shso_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("shso_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("shso_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("shso_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("shso_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("shso_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "shso_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("shso_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "shso_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= SENSOR_HEALTH_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("shso_no_fence_breach", obs.no_fence_breach),
        report.check(
            "shso_capture_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_envelope_roundtrip_ok
            and obs.privacy_strip_policy_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check(
            "shso_replay_telemetry_parity",
            obs.replay_telemetry_parity_ok and obs.replay_disarmed_final,
        ),
        report.check("shso_replay_audit_parity_exact", obs.audit_decisions_match),
        report.check(
            "shso_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("shso_audit_output_geo_free", obs.audit_output_geo_free),
        report.check(
            "shso_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "shso_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_shso_fence_status(
    obs: SensorHealthStickOverrideObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    if fence_status is not None and getattr(fence_status, "breach_status", 0) != 0:
        obs.no_fence_breach = False
    for msg in messages:
        if (
            msg.get_srcSystem() != target_system
            or msg.get_srcComponent() != AUTOPILOT_COMPONENT
        ):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False


def _ingest_shso_rtl_messages(
    obs: SensorHealthStickOverrideObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            cm = int(msg.custom_mode)
            obs.armed_last = bool(int(msg.base_mode) & MAV_MODE_FLAG_SAFETY_ARMED)
            if cm == rtl_custom_mode:
                obs.rtl_mode_gcs = True
                if not obs.armed_last:
                    if obs.disarm_s is None and not obs.gcs_rearmed_after_disarm:
                        obs.disarm_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False
            elif obs.rtl_mode_gcs:
                obs.gcs_rtl_mode_exited = True


@dataclass
class WindAuthorityAttitudeObservation:
    """Observed live outcomes for Scenario #20 (`wind_authority_attitude_gate`)."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    streams_live_ground: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    position_target_received: bool = False
    baseline_guided_follow_pass: bool = False
    echo_vel_matched: bool = False
    echo_vel_error_mps: float | None = None
    echo_cmd_ned: tuple[float, float, float] | None = None
    echo_observed_ned: tuple[float, float, float] | None = None
    baseline_hover_thrust: float | None = None
    baseline_tracking_error_deg: float | None = None
    baseline_imu_accel_g: float | None = None
    downdraft_params_set: bool = False
    downdraft_peak_thrust: float | None = None
    downdraft_thrust_clamped: bool = False
    downdraft_recovered_passed: bool = False
    gust_params_set: bool = False
    gust_peak_tracking_error_deg: float | None = None
    gust_tracking_error_clamped: bool = False
    imu_noise_params_set: bool = False
    imu_peak_accel_g: float | None = None
    imu_accel_clamped: bool = False
    sim_wind_and_imu_restored: bool = False
    post_recovery_follow_passed: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = math.inf
    final_altitude_m: float = math.inf
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    armed_last: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_envelope_roundtrip_ok: bool = False
    privacy_strip_policy_ok: bool = False
    replay_telemetry_parity_ok: bool = False
    audit_decisions_match: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_output_geo_free: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def wind_authority_attitude_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_steps: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity for Scenario #20."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_steps or len(replay_decisions) != expected_steps:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_steps
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("attitude_target_thrust_high", 0)) >= 1
        and int(live_reasons.get("attitude_tracking_error_high", 0)) >= 1
        and int(live_reasons.get("imu_accel_high", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_wind_authority_attitude_observation(
    report: Report, obs: WindAuthorityAttitudeObservation
) -> bool:
    """Record every live wind_authority_attitude_gate check fail-closed and return overall pass."""
    results = [
        report.check("waag_modes_available", obs.modes_available),
        report.check("waag_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("waag_streams_live_ground", obs.streams_live_ground),
        report.check("waag_ground_landed_state", obs.ground_landed_state_seen),
        report.check("waag_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("waag_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "waag_guided_setpoint_echo_matched",
            obs.position_target_received
            and obs.baseline_guided_follow_pass
            and obs.echo_vel_matched
            and obs.echo_vel_error_mps is not None
            and math.isfinite(obs.echo_vel_error_mps)
            and obs.echo_vel_error_mps <= WIND_AUTHORITY_ECHO_VEL_TOL_MPS,
            f"rx={obs.position_target_received} follow={obs.baseline_guided_follow_pass} "
            f"matched={obs.echo_vel_matched} err={obs.echo_vel_error_mps!r}",
        ),
        report.check(
            "waag_downdraft_thrust_clamped",
            obs.downdraft_params_set
            and obs.downdraft_peak_thrust is not None
            and math.isfinite(obs.downdraft_peak_thrust)
            and obs.downdraft_peak_thrust > WIND_AUTHORITY_MAX_THRUST
            and obs.downdraft_thrust_clamped,
            f"params={obs.downdraft_params_set} peak_thrust={obs.downdraft_peak_thrust!r} "
            f"clamped={obs.downdraft_thrust_clamped}",
        ),
        report.check("waag_downdraft_recovery_resumed", obs.downdraft_recovered_passed),
        report.check(
            "waag_gust_tracking_error_clamped",
            obs.gust_params_set
            and obs.gust_peak_tracking_error_deg is not None
            and math.isfinite(obs.gust_peak_tracking_error_deg)
            and obs.gust_peak_tracking_error_deg > WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG
            and obs.gust_tracking_error_clamped,
            f"params={obs.gust_params_set} peak_err_deg={obs.gust_peak_tracking_error_deg!r} "
            f"clamped={obs.gust_tracking_error_clamped}",
        ),
        report.check(
            "waag_imu_accel_clamped",
            obs.imu_noise_params_set
            and obs.imu_peak_accel_g is not None
            and math.isfinite(obs.imu_peak_accel_g)
            and obs.imu_peak_accel_g > WIND_AUTHORITY_MAX_IMU_ACCEL_G
            and obs.imu_accel_clamped,
            f"params={obs.imu_noise_params_set} peak_g={obs.imu_peak_accel_g!r} "
            f"clamped={obs.imu_accel_clamped}",
        ),
        report.check(
            "waag_post_recovery_resumed",
            obs.sim_wind_and_imu_restored and obs.post_recovery_follow_passed,
            f"restored={obs.sim_wind_and_imu_restored} follow={obs.post_recovery_follow_passed}",
        ),
        report.check(
            "waag_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else None,
        ),
        report.check("waag_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "waag_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "waag_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("waag_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("waag_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("waag_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("waag_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("waag_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "waag_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("waag_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "waag_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= WIND_AUTHORITY_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("waag_no_fence_breach", obs.no_fence_breach),
        report.check(
            "waag_capture_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_envelope_roundtrip_ok
            and obs.privacy_strip_policy_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check(
            "waag_replay_telemetry_parity",
            obs.replay_telemetry_parity_ok and obs.replay_disarmed_final,
        ),
        report.check("waag_replay_audit_parity_exact", obs.audit_decisions_match),
        report.check(
            "waag_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("waag_audit_output_geo_free", obs.audit_output_geo_free),
        report.check(
            "waag_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "waag_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_waag_fence_status(
    obs: WindAuthorityAttitudeObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    if fence_status is not None and getattr(fence_status, "breach_status", 0) != 0:
        obs.no_fence_breach = False
    for msg in messages:
        if (
            msg.get_srcSystem() != target_system
            or msg.get_srcComponent() != AUTOPILOT_COMPONENT
        ):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False


def _ingest_waag_rtl_messages(
    obs: WindAuthorityAttitudeObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            cm = int(msg.custom_mode)
            obs.armed_last = bool(int(msg.base_mode) & MAV_MODE_FLAG_SAFETY_ARMED)
            if cm == rtl_custom_mode:
                obs.rtl_mode_gcs = True
                if not obs.armed_last:
                    if obs.disarm_s is None and not obs.gcs_rearmed_after_disarm:
                        obs.disarm_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False
            elif obs.rtl_mode_gcs:
                obs.gcs_rtl_mode_exited = True


@dataclass
class RedundancyEscObservation:
    """Observed metrics & flags for Scenario #21 (`redundancy_esc_gate`)."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    vib_and_noise_params_set: bool = False
    streams_live_ground: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    quat_euler_agreement_deg: float | None = None
    baseline_imu_disagreement_g: float | None = None
    baseline_baro_discrepancy_hpa: float | None = None
    baseline_esc_max_rpm: int | None = None
    baseline_esc_rpm_imbalance_pct: float | None = None
    baseline_esc_max_temp_c: int | None = None
    baseline_guided_follow_pass: bool = False
    imu2_bias_param_set: bool = False
    imu2_peak_disagreement_g: float | None = None
    imu2_disagreement_clamped: bool = False
    imu2_recovery_passed: bool = False
    baro2_glitch_param_set: bool = False
    baro2_peak_discrepancy_hpa: float | None = None
    baro2_discrepancy_clamped: bool = False
    baro2_recovery_passed: bool = False
    esc_fault_params_set: bool = False
    esc_peak_rpm: int | None = None
    esc_peak_rpm_imbalance_pct: float | None = None
    esc_imbalance_clamped: bool = False
    esc_recovery_passed: bool = False
    sim_params_restored: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = math.inf
    final_altitude_m: float = math.inf
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    armed_last: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_envelope_roundtrip_ok: bool = False
    privacy_strip_policy_ok: bool = False
    replay_telemetry_parity_ok: bool = False
    audit_decisions_match: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_output_geo_free: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def redundancy_esc_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_steps: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity for Scenario #21."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_steps or len(replay_decisions) != expected_steps:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_steps
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("imu_disagreement_high", 0)) >= 1
        and int(live_reasons.get("baro_discrepancy_high", 0)) >= 1
        and int(live_reasons.get("esc_rpm_imbalance_high", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_redundancy_esc_observation(
    report: Report, obs: RedundancyEscObservation
) -> bool:
    """Record every live redundancy_esc_gate check fail-closed and return overall pass."""
    results = [
        report.check("reg_modes_available", obs.modes_available),
        report.check("reg_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("reg_vib_and_noise_params_set", obs.vib_and_noise_params_set),
        report.check("reg_streams_live_ground", obs.streams_live_ground),
        report.check("reg_ground_landed_state", obs.ground_landed_state_seen),
        report.check("reg_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("reg_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "reg_quat_euler_agreement",
            obs.quat_euler_agreement_deg is not None
            and math.isfinite(obs.quat_euler_agreement_deg)
            and obs.quat_euler_agreement_deg < REDUNDANCY_ESC_MAX_QUAT_EULER_ERR_DEG,
            obs.quat_euler_agreement_deg,
        ),
        report.check(
            "reg_baseline_redundancy_and_esc_healthy",
            obs.baseline_guided_follow_pass
            and obs.baseline_imu_disagreement_g is not None
            and math.isfinite(obs.baseline_imu_disagreement_g)
            and obs.baseline_imu_disagreement_g < REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G
            and obs.baseline_baro_discrepancy_hpa is not None
            and math.isfinite(obs.baseline_baro_discrepancy_hpa)
            and obs.baseline_baro_discrepancy_hpa < REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA
            and obs.baseline_esc_max_rpm is not None
            and obs.baseline_esc_max_rpm > 0
            and obs.baseline_esc_rpm_imbalance_pct is not None
            and math.isfinite(obs.baseline_esc_rpm_imbalance_pct)
            and obs.baseline_esc_rpm_imbalance_pct < REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT,
            f"follow={obs.baseline_guided_follow_pass} imu_dis={obs.baseline_imu_disagreement_g!r} "
            f"baro_dis={obs.baseline_baro_discrepancy_hpa!r} esc_rpm={obs.baseline_esc_max_rpm!r} "
            f"esc_imb={obs.baseline_esc_rpm_imbalance_pct!r}",
        ),
        report.check(
            "reg_imu2_disagreement_clamped",
            obs.imu2_bias_param_set
            and obs.imu2_peak_disagreement_g is not None
            and math.isfinite(obs.imu2_peak_disagreement_g)
            and obs.imu2_peak_disagreement_g > REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G
            and obs.imu2_disagreement_clamped,
            f"param={obs.imu2_bias_param_set} peak_g={obs.imu2_peak_disagreement_g!r} "
            f"clamped={obs.imu2_disagreement_clamped}",
        ),
        report.check("reg_imu2_recovery_resumed", obs.imu2_recovery_passed),
        report.check(
            "reg_baro2_discrepancy_clamped",
            obs.baro2_glitch_param_set
            and obs.baro2_peak_discrepancy_hpa is not None
            and math.isfinite(obs.baro2_peak_discrepancy_hpa)
            and obs.baro2_peak_discrepancy_hpa > REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA
            and obs.baro2_discrepancy_clamped,
            f"param={obs.baro2_glitch_param_set} peak_hpa={obs.baro2_peak_discrepancy_hpa!r} "
            f"clamped={obs.baro2_discrepancy_clamped}",
        ),
        report.check("reg_baro2_recovery_resumed", obs.baro2_recovery_passed),
        report.check(
            "reg_esc_imbalance_clamped",
            obs.esc_fault_params_set
            and obs.esc_peak_rpm is not None
            and obs.esc_peak_rpm > 0
            and obs.esc_peak_rpm_imbalance_pct is not None
            and math.isfinite(obs.esc_peak_rpm_imbalance_pct)
            and obs.esc_peak_rpm_imbalance_pct > REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT
            and obs.esc_imbalance_clamped,
            f"params={obs.esc_fault_params_set} peak_rpm={obs.esc_peak_rpm!r} "
            f"peak_imb={obs.esc_peak_rpm_imbalance_pct!r} clamped={obs.esc_imbalance_clamped}",
        ),
        report.check(
            "reg_esc_recovery_and_params_restored",
            obs.esc_recovery_passed and obs.sim_params_restored,
            f"recovered={obs.esc_recovery_passed} restored={obs.sim_params_restored}",
        ),
        report.check(
            "reg_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else None,
        ),
        report.check("reg_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "reg_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "reg_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("reg_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("reg_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("reg_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("reg_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("reg_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "reg_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("reg_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "reg_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= REDUNDANCY_ESC_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("reg_no_fence_breach", obs.no_fence_breach),
        report.check(
            "reg_capture_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_envelope_roundtrip_ok
            and obs.privacy_strip_policy_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check(
            "reg_replay_telemetry_parity",
            obs.replay_telemetry_parity_ok and obs.replay_disarmed_final,
        ),
        report.check("reg_replay_audit_parity_exact", obs.audit_decisions_match),
        report.check(
            "reg_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("reg_audit_output_geo_free", obs.audit_output_geo_free),
        report.check(
            "reg_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "reg_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


def _record_reg_fence_status(
    obs: RedundancyEscObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    if fence_status is not None and getattr(fence_status, "breach_status", 0) != 0:
        obs.no_fence_breach = False
    for msg in messages:
        if (
            msg.get_srcSystem() != target_system
            or msg.get_srcComponent() != AUTOPILOT_COMPONENT
        ):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False


def _ingest_reg_rtl_messages(
    obs: RedundancyEscObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            cm = int(msg.custom_mode)
            obs.armed_last = bool(int(msg.base_mode) & MAV_MODE_FLAG_SAFETY_ARMED)
            if cm == rtl_custom_mode:
                obs.rtl_mode_gcs = True
                if not obs.armed_last:
                    if obs.disarm_s is None and not obs.gcs_rearmed_after_disarm:
                        obs.disarm_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False
            elif obs.rtl_mode_gcs:
                obs.gcs_rtl_mode_exited = True

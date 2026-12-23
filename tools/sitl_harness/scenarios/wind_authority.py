"""Scenario #20 (`wind_authority_attitude_gate`): 35-msg setpoint echo, downdraft thrust, gust tracking error & IMU gate."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

from follow_me.blackbox import filter_capture_frames_for_strip
from follow_me.controller import Command
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_FRAME_LOCAL_NED,
    MSG_AHRS,
    MSG_ATTITUDE,
    MSG_ATTITUDE_TARGET,
    MSG_AUTOPILOT_VERSION,
    MSG_EXTENDED_SYS_STATE,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HOME_POSITION,
    MSG_MISSION_CURRENT,
    MSG_POSITION_TARGET_LOCAL_NED,
    MSG_SCALED_IMU,
    MSG_SCALED_PRESSURE,
    MSG_SETUP_SIGNING,
    MSG_SYSTEM_TIME,
    MavlinkAdapter,
    RecordingTransport,
    ReplayTransport,
    dumps_capture_json,
    iter_wire_packets,
    loads_capture_envelope,
)

from ..config import (
    EXTENDED_SYS_STATE_INTERVAL_US,
    MAV_RESULT_ACCEPTED,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    WIND_AUTHORITY_ACC_RND_MPS2,
    WIND_AUTHORITY_AHRS_INTERVAL_US,
    WIND_AUTHORITY_ATTITUDE_INTERVAL_US,
    WIND_AUTHORITY_ATT_TARGET_INTERVAL_US,
    WIND_AUTHORITY_DISARM_LIMIT_S,
    WIND_AUTHORITY_DOWNDRAFT_DIR_Z_DEG,
    WIND_AUTHORITY_DOWNDRAFT_SPD_MPS,
    WIND_AUTHORITY_ECHO_CMD_CLIMB,
    WIND_AUTHORITY_ECHO_CMD_FORWARD,
    WIND_AUTHORITY_ECHO_VEL_TOL_MPS,
    WIND_AUTHORITY_GUST_SPD_MPS,
    WIND_AUTHORITY_GUST_TURB,
    WIND_AUTHORITY_HOVER_SPEED_MPS,
    WIND_AUTHORITY_IMU_INTERVAL_US,
    WIND_AUTHORITY_MAX_IMU_ACCEL_G,
    WIND_AUTHORITY_MAX_THRUST,
    WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG,
    WIND_AUTHORITY_MISSION_INTERVAL_US,
    WIND_AUTHORITY_POS_TARGET_INTERVAL_US,
    WIND_AUTHORITY_PRESSURE_INTERVAL_US,
    WIND_AUTHORITY_VIB_FREQ_Z_HZ,
)
from ..helpers import (
    _collect_dict_keys,
    _drain_messages,
    is_disarming_text,
    write_capture_and_audit_exports,
)
from ..observations_advanced import (
    WindAuthorityAttitudeObservation,
    _ingest_waag_rtl_messages,
    _record_waag_fence_status,
    evaluate_wind_authority_attitude_observation,
    wind_authority_attitude_decisions_match,
)
from ..observations_core import FailsafeObservation
from ..runtime import (
    RcSender,
    Report,
    Runner,
    adapter_arguments,
)


def run_wind_authority_attitude_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    recorder: RecordingTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
    capture_out: Path | None = None,
    capture_strip_global: bool = False,
    audit_out: Path | None = None,
) -> None:
    """Exercise 35-msg GUIDED echo-back, downdraft thrust, wind-gust tracking error, IMU clamp & replay parity."""
    obs = WindAuthorityAttitudeObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    rtl_mode = modes.get("RTL")
    obs.modes_available = guided_mode is not None and rtl_mode is not None
    report.require("waag_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.rtl_custom_mode = rtl_mode

    # Start capture cleanly after EKF ready and startup_fresh so framing errors start at zero.
    with runner.lock:
        recorder.clear()

    # Phase 1: Request POSITION_TARGET_LOCAL_NED (85) + Wave 18 streams (26, 29, 42, 83, 163)
    # + 10 Hz ATTITUDE (30) + EXTENDED_SYS_STATE (245) via MAV_CMD_SET_MESSAGE_INTERVAL
    # while leaving SR1_EXTRA2 = SR1_EXTRA3 = 0 omitted.
    all_acks = True
    for msgid, interval_us in (
        (MSG_POSITION_TARGET_LOCAL_NED, WIND_AUTHORITY_POS_TARGET_INTERVAL_US),
        (MSG_ATTITUDE_TARGET, WIND_AUTHORITY_ATT_TARGET_INTERVAL_US),
        (MSG_ATTITUDE, WIND_AUTHORITY_ATTITUDE_INTERVAL_US),
        (MSG_SCALED_IMU, WIND_AUTHORITY_IMU_INTERVAL_US),
        (MSG_SCALED_PRESSURE, WIND_AUTHORITY_PRESSURE_INTERVAL_US),
        (MSG_MISSION_CURRENT, WIND_AUTHORITY_MISSION_INTERVAL_US),
        (MSG_AHRS, WIND_AUTHORITY_AHRS_INTERVAL_US),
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
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Wait for live decode on ground of IMU, baro, mission, ATTITUDE_TARGET, AHRS, and landed state.
    # (ArduCopter emits POSITION_TARGET_LOCAL_NED only once in GUIDED mode.)
    stream_deadline = time.monotonic() + 12.0
    while time.monotonic() < stream_deadline:
        with runner.lock:
            adapter_a.poll()
            imu_ok = adapter_a.scaled_imu() is not None and adapter_a.scaled_imu_fresh()
            sp_ok = adapter_a.scaled_pressure() is not None and adapter_a.scaled_pressure_fresh()
            mc_ok = adapter_a.mission_current() is not None and adapter_a.mission_current_fresh()
            att_t_ok = adapter_a.attitude_target() is not None and adapter_a.attitude_target_fresh()
            ahrs_ok = adapter_a.ahrs() is not None and adapter_a.ahrs_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if imu_ok and sp_ok and mc_ok and att_t_ok and ahrs_ok:
            obs.streams_live_ground = True
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        _record_waag_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if obs.streams_live_ground and obs.ground_landed_state_seen:
            break
        time.sleep(0.1)

    # Phase 2: Checked arming + GUIDED takeoff to ~5 m hover.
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
    arm_obs = FailsafeObservation(marker="wind_authority_attitude_gate")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("waag_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    # Wait for IN_AIR hover + live POSITION_TARGET_LOCAL_NED and baseline readings.
    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            pt = adapter_a.position_target_local_ned()
            pt_fresh = adapter_a.position_target_local_ned_fresh()
            att_t = adapter_a.attitude_target()
            trk_err = adapter_a.attitude_tracking_error_deg()
            imu = adapter_a.scaled_imu()
            fs = adapter_a.fence_status()
        _record_waag_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if pt is not None and pt_fresh:
            obs.position_target_received = True
        if att_t is not None:
            obs.baseline_hover_thrust = att_t.thrust
        if trk_err is not None:
            obs.baseline_tracking_error_deg = trk_err
        if imu is not None:
            obs.baseline_imu_accel_g = imu.accel_norm_g
        if obs.in_air_landed_state_seen and obs.position_target_received:
            break
        time.sleep(0.1)

    # Settle hover briefly so initial climb transients decay before baseline follow.
    time.sleep(1.5)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.hover_speed_mps = WIND_AUTHORITY_HOVER_SPEED_MPS
    wide_env = SafetyEnvelope(
        max_radius_m=500.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        home_en=(home_pose.east, home_pose.north),
    )

    main_sup = SafetySupervisor(
        wide_env,
        max_attitude_target_thrust=WIND_AUTHORITY_MAX_THRUST,
        max_attitude_tracking_error_deg=WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG,
        max_imu_accel_g=WIND_AUTHORITY_MAX_IMU_ACCEL_G,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )
    live_step_schedule: list[tuple[float, Command]] = []

    def _supervised_step(
        cmd: Command,
    ) -> tuple[object, list[tuple[float, bytes, dict[str, object]]]]:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = main_sup.step_adapter(adapter_a, cmd, now=adapter_a.now())
            frames_out = runner.id84_since(mark)
            snap = recorder.frames()
            step_t = snap[-1].t_s if snap else 0.0
            live_step_schedule.append((step_t, cmd))
            time.sleep(0.002)
            return safe, frames_out

    try:
        # Phase 2B: Closed-loop GUIDED velocity setpoint echo-back via POSITION_TARGET_LOCAL_NED (85).
        echo_cmd = Command(0.0, WIND_AUTHORITY_ECHO_CMD_FORWARD, WIND_AUTHORITY_ECHO_CMD_CLIMB)
        vx_body = echo_cmd.forward * WIND_AUTHORITY_HOVER_SPEED_MPS
        vz_ned_exp = -echo_cmd.climb * adapter_a.climb_speed_mps
        echo_deadline = time.monotonic() + 4.0
        while time.monotonic() < echo_deadline:
            safe_echo, echo_frames = _supervised_step(echo_cmd)
            if (
                not safe_echo.clamped
                and not safe_echo.kill_latched
                and abs(safe_echo.command.forward - echo_cmd.forward) <= 1e-6
                and bool(echo_frames)
                and any(f["vx"] > 0.4 for _s, _d, f in echo_frames)
            ):
                obs.baseline_guided_follow_pass = True
            time.sleep(0.18)
            with runner.lock:
                adapter_a.poll()
                pt_now = adapter_a.position_target_local_ned()
                att_now = adapter_a.attitude()
                fs = adapter_a.fence_status()
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if pt_now is not None and att_now is not None:
                obs.position_target_received = True
                yaw_rad = math.radians(att_now.yaw_deg)
                vx_ned_exp = vx_body * math.cos(yaw_rad)
                vy_ned_exp = vx_body * math.sin(yaw_rad)
                err_mps = math.sqrt(
                    (pt_now.vx - vx_ned_exp) ** 2
                    + (pt_now.vy - vy_ned_exp) ** 2
                    + (pt_now.vz - vz_ned_exp) ** 2
                )
                if obs.echo_vel_error_mps is None or err_mps < obs.echo_vel_error_mps:
                    obs.echo_vel_error_mps = err_mps
                    obs.echo_cmd_ned = (round(vx_ned_exp, 3), round(vy_ned_exp, 3), round(vz_ned_exp, 3))
                    obs.echo_observed_ned = (round(pt_now.vx, 3), round(pt_now.vy, 3), round(pt_now.vz, 3))
                if (
                    pt_now.coordinate_frame == MAV_FRAME_LOCAL_NED
                    and err_mps <= WIND_AUTHORITY_ECHO_VEL_TOL_MPS
                    and math.hypot(pt_now.vx, pt_now.vy) >= 0.4
                    and pt_now.vz <= -0.1
                ):
                    obs.echo_vel_matched = True
                    break

        # Return to stationary hover before injecting downdraft.
        with runner.lock:
            adapter_a.send(Command(0.0, 0.0, 0.0))
        time.sleep(1.5)

        # Phase 3: Live downdraft collective thrust saturation (`SIM_WIND_T=1`, `SIM_WIND_DIR_Z=-90`).
        # `AC_AttitudeControl_Multi` stores `_throttle_in` before `angle_boost`, so vertical downdraft
        # drives genuine `ATTITUDE_TARGET.thrust` elevation across both Copter-4.6.3 and 4.5.7.
        wt_val = runner.set_param("SIM_WIND_T", 1.0, PARAM_TYPE_INT8)
        wdz_val = runner.set_param(
            "SIM_WIND_DIR_Z", WIND_AUTHORITY_DOWNDRAFT_DIR_Z_DEG, PARAM_TYPE_REAL32
        )
        wturb_val = runner.set_param("SIM_WIND_TURB", 0.0, PARAM_TYPE_REAL32)
        wspd_val = runner.set_param(
            "SIM_WIND_SPD", WIND_AUTHORITY_DOWNDRAFT_SPD_MPS, PARAM_TYPE_REAL32
        )
        obs.downdraft_params_set = (
            wt_val is not None
            and abs(wt_val - 1.0) <= 0.1
            and wdz_val is not None
            and abs(wdz_val - WIND_AUTHORITY_DOWNDRAFT_DIR_Z_DEG) <= 0.5
            and wturb_val is not None
            and abs(wturb_val) <= 0.1
            and wspd_val is not None
            and abs(wspd_val - WIND_AUTHORITY_DOWNDRAFT_SPD_MPS) <= 0.5
        )

        downdraft_deadline = time.monotonic() + 12.0
        while time.monotonic() < downdraft_deadline:
            with runner.lock:
                adapter_a.poll()
                att_t_now = adapter_a.attitude_target()
                fs = adapter_a.fence_status()
                if att_t_now is not None and math.isfinite(att_t_now.thrust):
                    if (
                        obs.downdraft_peak_thrust is None
                        or att_t_now.thrust > obs.downdraft_peak_thrust
                    ):
                        obs.downdraft_peak_thrust = att_t_now.thrust
                    if att_t_now.thrust > WIND_AUTHORITY_MAX_THRUST:
                        s_thr, thr_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                        if (
                            s_thr.clamped
                            and not s_thr.kill_latched
                            and s_thr.command == Command(0.0, 0.0, 0.0)
                            and "attitude_target_thrust_high" in s_thr.reasons
                            and bool(thr_frames)
                            and all(runner.all_zero(f) for _s, _d, f in thr_frames)
                        ):
                            obs.downdraft_thrust_clamped = True
                            break
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        # Clear downdraft and confirm thrust & unclamped follow recover cleanly.
        runner.set_param("SIM_WIND_SPD", 0.0, PARAM_TYPE_REAL32)
        runner.set_param("SIM_WIND_DIR_Z", 0.0, PARAM_TYPE_REAL32)
        dd_rec_deadline = time.monotonic() + 10.0
        while time.monotonic() < dd_rec_deadline:
            with runner.lock:
                adapter_a.poll()
                att_t_now = adapter_a.attitude_target()
                trk_now = adapter_a.attitude_tracking_error_deg()
                imu_now = adapter_a.scaled_imu()
                fs = adapter_a.fence_status()
                if (
                    att_t_now is not None
                    and att_t_now.thrust <= WIND_AUTHORITY_MAX_THRUST - 0.05
                    and trk_now is not None
                    and trk_now <= WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG * 0.6
                    and imu_now is not None
                    and imu_now.accel_norm_g <= WIND_AUTHORITY_MAX_IMU_ACCEL_G - 0.15
                ):
                    s_dd_rec, dd_rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
                    if (
                        not s_dd_rec.clamped
                        and not s_dd_rec.kill_latched
                        and abs(s_dd_rec.command.forward - 0.3) <= 1e-6
                        and bool(dd_rec_frames)
                        and any(f["vx"] > 0.1 for _s, _d, f in dd_rec_frames)
                    ):
                        obs.downdraft_recovered_passed = True
                        break
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.1)

        with runner.lock:
            adapter_a.send(Command(0.0, 0.0, 0.0))
        time.sleep(0.5)

        # Phase 4A: Live step horizontal wind-gust attitude-tracking excursion (`SIM_WIND_T=1`,
        # `SIM_WIND_DIR_Z=0`, `SIM_WIND_SPD=13`, `SIM_WIND_TURB=3`), reversing gust azimuth if needed
        # so the attitude controller exhibits a crisp geodesic tracking excursion without drifting out.
        g_dz = runner.set_param("SIM_WIND_DIR_Z", 0.0, PARAM_TYPE_REAL32)
        g_dir = runner.set_param("SIM_WIND_DIR", 0.0, PARAM_TYPE_REAL32)
        g_turb = runner.set_param("SIM_WIND_TURB", WIND_AUTHORITY_GUST_TURB, PARAM_TYPE_REAL32)
        g_spd = runner.set_param("SIM_WIND_SPD", WIND_AUTHORITY_GUST_SPD_MPS, PARAM_TYPE_REAL32)
        obs.gust_params_set = (
            g_dz is not None
            and abs(g_dz) <= 0.1
            and g_dir is not None
            and g_turb is not None
            and abs(g_turb - WIND_AUTHORITY_GUST_TURB) <= 0.2
            and g_spd is not None
            and abs(g_spd - WIND_AUTHORITY_GUST_SPD_MPS) <= 0.5
        )

        gust_t0 = time.monotonic()
        gust_deadline = gust_t0 + 10.0
        next_dir_flip_s = 1.5
        flip_dir_deg = 180.0
        while time.monotonic() < gust_deadline:
            elapsed = time.monotonic() - gust_t0
            if elapsed >= next_dir_flip_s:
                runner.set_param("SIM_WIND_DIR", flip_dir_deg, PARAM_TYPE_REAL32)
                flip_dir_deg = (flip_dir_deg + 180.0) % 360.0
                next_dir_flip_s += 1.5
            with runner.lock:
                adapter_a.poll()
                trk_now = adapter_a.attitude_tracking_error_deg()
                fs = adapter_a.fence_status()
                if trk_now is not None and math.isfinite(trk_now):
                    if (
                        obs.gust_peak_tracking_error_deg is None
                        or trk_now > obs.gust_peak_tracking_error_deg
                    ):
                        obs.gust_peak_tracking_error_deg = trk_now
                    if trk_now > WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG:
                        s_trk, trk_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                        if (
                            s_trk.clamped
                            and not s_trk.kill_latched
                            and s_trk.command == Command(0.0, 0.0, 0.0)
                            and "attitude_tracking_error_high" in s_trk.reasons
                            and bool(trk_frames)
                            and all(runner.all_zero(f) for _s, _d, f in trk_frames)
                        ):
                            obs.gust_tracking_error_clamped = True
                            break
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.05)

        # Clear wind before brief controlled IMU specific-force burst so EKF stays centered & healthy.
        runner.set_param("SIM_WIND_SPD", 0.0, PARAM_TYPE_REAL32)
        runner.set_param("SIM_WIND_TURB", 0.0, PARAM_TYPE_REAL32)
        time.sleep(0.8)

        # Phase 4B: Brief controlled `SIM_ACC1_RND` + `SIM_VIB_FREQ_Z` low-frequency vibration
        # burst (inside the 20 Hz INS LPF passband, zero-mean so EKF stays rock-solid) ->
        # `SCALED_IMU.accel_norm_g` exceeds bracket and triggers `"imu_accel_high"` clamp cleanly,
        # then immediately cleared in `finally:`.
        vfz_val = runner.set_param(
            "SIM_VIB_FREQ_Z", WIND_AUTHORITY_VIB_FREQ_Z_HZ, PARAM_TYPE_REAL32
        )
        acc_val = runner.set_param("SIM_ACC1_RND", WIND_AUTHORITY_ACC_RND_MPS2, PARAM_TYPE_REAL32)
        obs.imu_noise_params_set = (
            vfz_val is not None
            and abs(vfz_val - WIND_AUTHORITY_VIB_FREQ_Z_HZ) <= 0.2
            and acc_val is not None
            and abs(acc_val - WIND_AUTHORITY_ACC_RND_MPS2) <= 0.5
        )
        imu_deadline = time.monotonic() + 6.0
        while time.monotonic() < imu_deadline:
            with runner.lock:
                adapter_a.poll()
                imu_now = adapter_a.scaled_imu()
                fs = adapter_a.fence_status()
                if imu_now is not None and math.isfinite(imu_now.accel_norm_g):
                    if (
                        obs.imu_peak_accel_g is None
                        or imu_now.accel_norm_g > obs.imu_peak_accel_g
                    ):
                        obs.imu_peak_accel_g = imu_now.accel_norm_g
                    if imu_now.accel_norm_g > WIND_AUTHORITY_MAX_IMU_ACCEL_G:
                        s_imu, imu_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                        if (
                            s_imu.clamped
                            and not s_imu.kill_latched
                            and s_imu.command == Command(0.0, 0.0, 0.0)
                            and "imu_accel_high" in s_imu.reasons
                            and bool(imu_frames)
                            and all(runner.all_zero(f) for _s, _d, f in imu_frames)
                        ):
                            obs.imu_accel_clamped = True
                            break
            _record_waag_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.05)
    finally:
        # Always restore all injected wind & IMU noise parameters to calm defaults.
        r_vfz = runner.set_param("SIM_VIB_FREQ_Z", 0.0, PARAM_TYPE_REAL32)
        r_acc = runner.set_param("SIM_ACC1_RND", 0.0, PARAM_TYPE_REAL32)
        r_spd = runner.set_param("SIM_WIND_SPD", 0.0, PARAM_TYPE_REAL32)
        r_dz = runner.set_param("SIM_WIND_DIR_Z", 0.0, PARAM_TYPE_REAL32)
        r_turb = runner.set_param("SIM_WIND_TURB", 0.0, PARAM_TYPE_REAL32)
        obs.sim_wind_and_imu_restored = (
            r_vfz is not None
            and abs(r_vfz) <= 0.1
            and r_acc is not None
            and abs(r_acc) <= 0.1
            and r_spd is not None
            and abs(r_spd) <= 0.1
            and r_dz is not None
            and abs(r_dz) <= 0.1
            and r_turb is not None
            and abs(r_turb) <= 0.1
        )

    # Confirm unclamped follow resumes cleanly once wind & accel noise are cleared.
    rec_deadline = time.monotonic() + 10.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            att_t_now = adapter_a.attitude_target()
            trk_now = adapter_a.attitude_tracking_error_deg()
            imu_now = adapter_a.scaled_imu()
            fs = adapter_a.fence_status()
            if (
                att_t_now is not None
                and att_t_now.thrust <= WIND_AUTHORITY_MAX_THRUST - 0.05
                and trk_now is not None
                and trk_now <= WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG * 0.6
                and imu_now is not None
                and imu_now.accel_norm_g <= WIND_AUTHORITY_MAX_IMU_ACCEL_G - 0.15
            ):
                s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
                if (
                    not s_rec.clamped
                    and not s_rec.kill_latched
                    and abs(s_rec.command.forward - 0.3) <= 1e-6
                    and bool(rec_frames)
                    and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
                ):
                    obs.post_recovery_follow_passed = True
                    break
        _record_waag_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        time.sleep(0.1)

    # Phase 5: RTL descent, touchdown, and auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + WIND_AUTHORITY_DISARM_LIMIT_S + 15.0
    disarm_hold_until: float | None = None
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap = adapter_a.autopilot_state()
            alt = adapter_a.altitude_m()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
            ap_texts = [s.text for s in adapter_a.status_texts()]
        if (
            ack_rtl is not None
            and ack_rtl.result == MAV_RESULT_ACCEPTED
            and ack_rtl.updated_s >= t_rtl_req
        ):
            obs.rtl_ack_accepted = True
        if ap is not None and ap.custom_mode == rtl_mode:
            obs.rtl_mode_adapter = True
        if ap is not None and obs.rtl_mode_adapter and not ap.armed:
            obs.adapter_disarmed = True
        if math.isfinite(alt):
            obs.min_altitude_m = min(obs.min_altitude_m, alt)
            obs.final_altitude_m = alt
        if ext is not None and ext.is_landing:
            obs.ext_state_landing_seen = True
        if ext is not None and ext.is_on_ground and obs.gcs_disarmed:
            obs.ext_state_on_ground_final = True
        for txt in ap_texts:
            if is_disarming_text(txt):
                obs.disarm_statustext_adapter = True
        _ingest_waag_rtl_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_waag_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
        if obs.gcs_disarmed and obs.adapter_disarmed and disarm_hold_until is None:
            disarm_hold_until = time.monotonic() + 1.5
        if disarm_hold_until is not None and time.monotonic() >= disarm_hold_until:
            break
        time.sleep(0.1)

    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and not obs.gcs_rtl_mode_exited
    with runner.lock:
        adapter_a.poll()
        ext_final = adapter_a.extended_sys_state()
        if ext_final is not None and ext_final.is_on_ground:
            obs.ext_state_on_ground_final = True
        obs.adapter_statustexts = [s.text for s in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        captured_frames = recorder.frames()
        obs.captured_frame_count = len(captured_frames)
        obs.captured_frames_dropped = recorder.frames_dropped

    # Phase 6: RecordingTransport -> blackbox strip -> ReplayTransport exact audit parity.
    filtered = filter_capture_frames_for_strip(captured_frames)
    kept_msgids: set[int] = set()
    for kf in filtered.kept_frames:
        for pkt in iter_wire_packets(kf.data):
            if pkt.msgid is not None:
                kept_msgids.add(pkt.msgid)
    obs.privacy_strip_policy_ok = (
        {
            MSG_POSITION_TARGET_LOCAL_NED,
            MSG_ATTITUDE_TARGET,
            MSG_ATTITUDE,
            MSG_SCALED_IMU,
            MSG_SCALED_PRESSURE,
            MSG_MISSION_CURRENT,
            MSG_AHRS,
        }.issubset(kept_msgids)
        and kept_msgids.isdisjoint(
            {
                MSG_SYSTEM_TIME,
                MSG_GPS_RAW_INT,
                MSG_GLOBAL_POSITION_INT,
                MSG_AUTOPILOT_VERSION,
                MSG_HOME_POSITION,
                MSG_SETUP_SIGNING,
            }
        )
        and filtered.stripped_global_position_frames > 0
    )

    stripped_json = dumps_capture_json(
        filtered.kept_frames,
        synthetic=True,
        strip_global_position_frames=True,
        metadata={"scenario": "wind_authority_attitude_gate", "profile": report.profile},
    )
    envelope = loads_capture_envelope(stripped_json)
    obs.capture_envelope_roundtrip_ok = (
        envelope.frames == filtered.kept_frames
        and envelope.synthetic is True
        and envelope.contains_global_position_frames is False
        and envelope.metadata.get("scenario") == "wind_authority_attitude_gate"
    )

    replay_transport = ReplayTransport(envelope.frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = WIND_AUTHORITY_HOVER_SPEED_MPS
    replay_sup = SafetySupervisor(
        wide_env,
        max_attitude_target_thrust=WIND_AUTHORITY_MAX_THRUST,
        max_attitude_tracking_error_deg=WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG,
        max_imu_accel_g=WIND_AUTHORITY_MAX_IMU_ACCEL_G,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )

    replay_saw_pt = False
    replay_saw_thrust_high = False
    replay_saw_trk_high = False
    replay_saw_imu_high = False

    def _observe_waag_replay() -> None:
        nonlocal replay_saw_pt, replay_saw_thrust_high, replay_saw_trk_high, replay_saw_imu_high
        if replay_adapter.position_target_local_ned() is not None:
            replay_saw_pt = True
        att_t_r = replay_adapter.attitude_target()
        if att_t_r is not None and att_t_r.thrust > WIND_AUTHORITY_MAX_THRUST:
            replay_saw_thrust_high = True
        trk_r = replay_adapter.attitude_tracking_error_deg(now=replay_transport.now())
        if trk_r is not None and trk_r > WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG:
            replay_saw_trk_high = True
        imu_r = replay_adapter.scaled_imu()
        if imu_r is not None and imu_r.accel_norm_g > WIND_AUTHORITY_MAX_IMU_ACCEL_G:
            replay_saw_imu_high = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_waag_replay()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_waag_replay()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_waag_replay()

    obs.replay_telemetry_parity_ok = (
        replay_saw_pt and replay_saw_thrust_high and replay_saw_trk_high and replay_saw_imu_high
    )
    obs.replay_framing_errors = replay_adapter.framing_error_count
    replay_ap = replay_adapter.autopilot_state()
    obs.replay_disarmed_final = replay_ap is not None and not replay_ap.armed

    live_audit = main_sup.audit_summary(include_decisions=True)
    replay_audit = replay_sup.audit_summary(include_decisions=True)
    json.dumps(live_audit, allow_nan=False)
    json.dumps(replay_audit, allow_nan=False)
    forbidden_keys = {
        "lat",
        "lon",
        "latitude",
        "longitude",
        "lat_deg",
        "lon_deg",
        "uid",
        "uid2",
        "time_unix_usec",
    }
    obs.audit_output_geo_free = not (
        (_collect_dict_keys(live_audit) | _collect_dict_keys(replay_audit)) & forbidden_keys
    )
    obs.audit_decisions_match = wind_authority_attitude_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )

    if obs.disarm_s is not None:
        report.timing("waag_auto_disarm_s", obs.disarm_s)
    report.metric("waag_baseline_hover_thrust", obs.baseline_hover_thrust)
    report.metric("waag_baseline_tracking_error_deg", obs.baseline_tracking_error_deg)
    report.metric("waag_baseline_imu_accel_g", obs.baseline_imu_accel_g)
    report.metric("waag_echo_cmd_ned", obs.echo_cmd_ned)
    report.metric("waag_echo_observed_ned", obs.echo_observed_ned)
    report.metric("waag_echo_vel_error_mps", obs.echo_vel_error_mps)
    report.metric("waag_downdraft_peak_thrust", obs.downdraft_peak_thrust)
    report.metric("waag_gust_peak_tracking_error_deg", obs.gust_peak_tracking_error_deg)
    report.metric("waag_imu_peak_accel_g", obs.imu_peak_accel_g)
    report.metric("waag_captured_frame_count", obs.captured_frame_count)
    report.metric("waag_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("waag_stripped_global_pos_frames", filtered.stripped_global_position_frames)
    report.metric("waag_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("waag_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("waag_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("waag_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("waag_statustexts", obs.statustexts[-25:])
    report.metric("waag_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        with runner.lock:
            av = adapter_a.autopilot_version()
        write_capture_and_audit_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="wind_authority_attitude_gate",
            fw_version=av.fw_version_str if av is not None else None,
            capture_out=capture_out,
            capture_strip_global=capture_strip_global,
            audit_out=audit_out,
        )
        if capture_out is not None:
            report.paths["capture_out"] = str(Path(capture_out).resolve())
        if audit_out is not None:
            report.paths["audit_out"] = str(Path(audit_out).resolve())
    report.require(
        "waag_response_complete",
        evaluate_wind_authority_attitude_observation(report, obs),
    )

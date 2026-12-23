"""Scenario #21 (`redundancy_esc_gate`): 39-msg quaternion, dual-IMU, dual-baro & ESC propulsion gate."""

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
    MSG_ATTITUDE,
    MSG_ATTITUDE_QUATERNION,
    MSG_AUTOPILOT_VERSION,
    MSG_ESC_TELEMETRY_1_TO_4,
    MSG_EXTENDED_SYS_STATE,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HOME_POSITION,
    MSG_SCALED_IMU,
    MSG_SCALED_IMU2,
    MSG_SCALED_PRESSURE,
    MSG_SCALED_PRESSURE2,
    MSG_SETUP_SIGNING,
    MSG_SYSTEM_TIME,
    MavlinkAdapter,
    RecordingTransport,
    ReplayTransport,
    attitude_tracking_error_deg,
    dumps_capture_json,
    iter_wire_packets,
    loads_capture_envelope,
)

from ..config import (
    EXTENDED_SYS_STATE_INTERVAL_US,
    MAV_RESULT_ACCEPTED,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    REDUNDANCY_ESC_ACC2_BIAS_Z_MPS2,
    REDUNDANCY_ESC_ATTITUDE_INTERVAL_US,
    REDUNDANCY_ESC_ATT_QUAT_INTERVAL_US,
    REDUNDANCY_ESC_BAR2_GLITCH_M,
    REDUNDANCY_ESC_DISARM_LIMIT_S,
    REDUNDANCY_ESC_ENGINE_FAIL_MOTOR,
    REDUNDANCY_ESC_ENGINE_MUL,
    REDUNDANCY_ESC_HOVER_SPEED_MPS,
    REDUNDANCY_ESC_IMU2_INTERVAL_US,
    REDUNDANCY_ESC_IMU_INTERVAL_US,
    REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA,
    REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA,
    REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G,
    REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT,
    REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G,
    REDUNDANCY_ESC_MAX_QUAT_EULER_ERR_DEG,
    REDUNDANCY_ESC_MAX_RPM,
    REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT,
    REDUNDANCY_ESC_MAX_TEMP_C,
    REDUNDANCY_ESC_PRESSURE2_INTERVAL_US,
    REDUNDANCY_ESC_PRESSURE_INTERVAL_US,
    REDUNDANCY_ESC_TELEM_INTERVAL_US,
    REDUNDANCY_ESC_VIB_MOT_MAX_HZ,
)
from ..helpers import (
    _collect_dict_keys,
    _drain_messages,
    is_disarming_text,
    write_capture_and_audit_exports,
)
from ..observations_advanced import (
    RedundancyEscObservation,
    _ingest_reg_rtl_messages,
    _record_reg_fence_status,
    evaluate_redundancy_esc_observation,
    redundancy_esc_decisions_match,
)
from ..observations_core import FailsafeObservation
from ..runtime import (
    RcSender,
    Report,
    Runner,
    adapter_arguments,
)


def run_redundancy_esc_phase(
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
    """Exercise 39-msg quaternion agreement, dual-IMU, dual-baro & ESC propulsion gates + replay parity."""
    obs = RedundancyEscObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    rtl_mode = modes.get("RTL")
    obs.modes_available = guided_mode is not None and rtl_mode is not None
    report.require("reg_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.rtl_custom_mode = rtl_mode

    # Start capture cleanly after EKF ready and startup_fresh so framing errors start at zero.
    with runner.lock:
        recorder.clear()

    # Phase 1: Request IDs 31, 30, 26, 116, 29, 137, 11030, and 245 via MAV_CMD_SET_MESSAGE_INTERVAL
    # while leaving SR1_EXTRA2 = SR1_EXTRA3 = 0 omitted.
    all_acks = True
    for msgid, interval_us in (
        (MSG_ATTITUDE_QUATERNION, REDUNDANCY_ESC_ATT_QUAT_INTERVAL_US),
        (MSG_ATTITUDE, REDUNDANCY_ESC_ATTITUDE_INTERVAL_US),
        (MSG_SCALED_IMU, REDUNDANCY_ESC_IMU_INTERVAL_US),
        (MSG_SCALED_IMU2, REDUNDANCY_ESC_IMU2_INTERVAL_US),
        (MSG_SCALED_PRESSURE, REDUNDANCY_ESC_PRESSURE_INTERVAL_US),
        (MSG_SCALED_PRESSURE2, REDUNDANCY_ESC_PRESSURE2_INTERVAL_US),
        (MSG_ESC_TELEMETRY_1_TO_4, REDUNDANCY_ESC_TELEM_INTERVAL_US),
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
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    live_step_schedule: list[tuple[float, Command]] = []
    wide_env: SafetyEnvelope | None = None
    main_sup: SafetySupervisor | None = None

    try:
        # Enable clean simulated motor RPM in ESC_TELEMETRY_1_TO_4 without IMU vibration noise.
        v_mot = runner.set_param(
            "SIM_VIB_MOT_MAX", REDUNDANCY_ESC_VIB_MOT_MAX_HZ, PARAM_TYPE_REAL32
        )
        a1_rnd = runner.set_param("SIM_ACC1_RND", 0.0, PARAM_TYPE_REAL32)
        a2_rnd = runner.set_param("SIM_ACC2_RND", 0.0, PARAM_TYPE_REAL32)
        obs.vib_and_noise_params_set = (
            v_mot is not None
            and abs(v_mot - REDUNDANCY_ESC_VIB_MOT_MAX_HZ) <= 1.0
            and a1_rnd is not None
            and abs(a1_rnd) <= 0.05
            and a2_rnd is not None
            and abs(a2_rnd) <= 0.05
        )

        # Wait on ground (AP_ESC_Telem_SITL becomes active after boot > 6s) for all 4 new streams.
        stream_deadline = time.monotonic() + 15.0
        while time.monotonic() < stream_deadline:
            with runner.lock:
                adapter_a.poll()
                aq_ok = (
                    adapter_a.attitude_quaternion() is not None
                    and adapter_a.attitude_quaternion_fresh()
                )
                imu_ok = (
                    adapter_a.scaled_imu() is not None
                    and adapter_a.scaled_imu_fresh()
                    and adapter_a.scaled_imu2() is not None
                    and adapter_a.scaled_imu2_fresh()
                )
                baro_ok = (
                    adapter_a.scaled_pressure() is not None
                    and adapter_a.scaled_pressure_fresh()
                    and adapter_a.scaled_pressure2() is not None
                    and adapter_a.scaled_pressure2_fresh()
                )
                esc_ok = (
                    adapter_a.esc_telemetry_1_to_4() is not None
                    and adapter_a.esc_telemetry_1_to_4_fresh()
                )
                ext = adapter_a.extended_sys_state()
                fs = adapter_a.fence_status()
            if aq_ok and imu_ok and baro_ok and esc_ok:
                obs.streams_live_ground = True
            if ext is not None and ext.is_on_ground:
                obs.ground_landed_state_seen = True
            _record_reg_fence_status(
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
        arm_obs = FailsafeObservation(marker="redundancy_esc_gate")
        arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
        rc.neutral = False
        obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
        report.require("reg_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
        runner.takeoff()

        in_air_deadline = time.monotonic() + 10.0
        while time.monotonic() < in_air_deadline:
            with runner.lock:
                adapter_a.poll()
                ext = adapter_a.extended_sys_state()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if ext is not None and ext.is_in_air:
                obs.in_air_landed_state_seen = True
            if obs.in_air_landed_state_seen and esc_now is not None and esc_now.max_rpm > 500:
                break
            time.sleep(0.1)

        # Settle hover briefly so initial climb transients decay before baseline checks.
        time.sleep(1.5)

        with runner.lock:
            home_pose = adapter_a.pose()
            adapter_a.hover_speed_mps = REDUNDANCY_ESC_HOVER_SPEED_MPS
        wide_env = SafetyEnvelope(
            max_radius_m=500.0,
            min_altitude_m=0.5,
            max_altitude_m=50.0,
            home_en=(home_pose.east, home_pose.north),
        )
        main_sup = SafetySupervisor(
            wide_env,
            max_imu_disagreement_g=REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G,
            max_baro_discrepancy_hpa=REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA,
            max_esc_rpm=REDUNDANCY_ESC_MAX_RPM,
            max_esc_rpm_imbalance_pct=REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT,
            max_esc_temp_c=REDUNDANCY_ESC_MAX_TEMP_C,
            suppress_non_guided=True,
            guided_custom_mode=guided_mode,
            record_decisions=True,
        )

        def _supervised_step(
            cmd: Command,
        ) -> tuple[object, list[tuple[float, bytes, dict[str, object]]]]:
            assert main_sup is not None
            with runner.lock:
                mark = len(transport.sent_log)
                safe = main_sup.step_adapter(adapter_a, cmd, now=adapter_a.now())
                frames_out = runner.id84_since(mark)
                snap = recorder.frames()
                step_t = snap[-1].t_s if snap else 0.0
                live_step_schedule.append((step_t, cmd))
                time.sleep(0.002)
                return safe, frames_out

        # Phase 2B: Verify live ATTITUDE_QUATERNION vs ATTITUDE geodesic agreement (< 1.0 deg)
        # and healthy baseline dual-IMU, dual-baro, and 4-motor ESC telemetry.
        base_deadline = time.monotonic() + 8.0
        while time.monotonic() < base_deadline:
            with runner.lock:
                adapter_a.poll()
                att_now = adapter_a.attitude()
                aq_now = adapter_a.attitude_quaternion()
                imu_dis = adapter_a.imu_disagreement_g()
                baro_dis = adapter_a.baro_discrepancy_hpa()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if att_now is not None and aq_now is not None:
                err_deg = attitude_tracking_error_deg(
                    math.radians(att_now.roll_deg),
                    math.radians(att_now.pitch_deg),
                    math.radians(att_now.yaw_deg),
                    aq_now.q,
                )
                if err_deg is not None and (
                    obs.quat_euler_agreement_deg is None
                    or err_deg < obs.quat_euler_agreement_deg
                ):
                    obs.quat_euler_agreement_deg = err_deg
            if imu_dis is not None:
                obs.baseline_imu_disagreement_g = imu_dis
            if baro_dis is not None:
                obs.baseline_baro_discrepancy_hpa = baro_dis
            if esc_now is not None and esc_now.max_rpm > 0:
                imb = esc_now.rpm_imbalance_pct()
                obs.baseline_esc_max_rpm = esc_now.max_rpm
                obs.baseline_esc_rpm_imbalance_pct = imb
                obs.baseline_esc_max_temp_c = esc_now.max_temp_c
            if (
                obs.quat_euler_agreement_deg is not None
                and obs.quat_euler_agreement_deg < REDUNDANCY_ESC_MAX_QUAT_EULER_ERR_DEG
                and obs.baseline_imu_disagreement_g is not None
                and obs.baseline_imu_disagreement_g < REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G
                and obs.baseline_baro_discrepancy_hpa is not None
                and obs.baseline_baro_discrepancy_hpa < REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA
                and obs.baseline_esc_max_rpm is not None
                and obs.baseline_esc_max_rpm > 0
                and obs.baseline_esc_rpm_imbalance_pct is not None
                and obs.baseline_esc_rpm_imbalance_pct < REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT
            ):
                s_base, base_frames = _supervised_step(Command(0.0, 0.35, 0.0))
                if (
                    not s_base.clamped
                    and not s_base.kill_latched
                    and abs(s_base.command.forward - 0.35) <= 1e-6
                    and bool(base_frames)
                    and any(f["vx"] > 0.15 for _s, _d, f in base_frames)
                ):
                    obs.baseline_guided_follow_pass = True
                    break
            time.sleep(0.1)

        with runner.lock:
            adapter_a.send(Command(0.0, 0.0, 0.0))
        time.sleep(0.8)

        # Phase 3 (Fault A): Dual-IMU disagreement (`SIM_ACC2_BIAS_Z = 4.0` ~0.41 g on IMU2 only).
        bias_val = runner.set_param(
            "SIM_ACC2_BIAS_Z", REDUNDANCY_ESC_ACC2_BIAS_Z_MPS2, PARAM_TYPE_REAL32
        )
        obs.imu2_bias_param_set = (
            bias_val is not None
            and abs(bias_val - REDUNDANCY_ESC_ACC2_BIAS_Z_MPS2) <= 0.1
        )
        imu_fault_deadline = time.monotonic() + 8.0
        while time.monotonic() < imu_fault_deadline:
            with runner.lock:
                adapter_a.poll()
                imu_dis = adapter_a.imu_disagreement_g()
                fs = adapter_a.fence_status()
                if imu_dis is not None and math.isfinite(imu_dis):
                    if (
                        obs.imu2_peak_disagreement_g is None
                        or imu_dis > obs.imu2_peak_disagreement_g
                    ):
                        obs.imu2_peak_disagreement_g = imu_dis
                    if imu_dis > REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G:
                        s_imu, imu_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                        if (
                            s_imu.clamped
                            and not s_imu.kill_latched
                            and s_imu.command == Command(0.0, 0.0, 0.0)
                            and "imu_disagreement_high" in s_imu.reasons
                            and bool(imu_frames)
                            and all(runner.all_zero(f) for _s, _d, f in imu_frames)
                        ):
                            obs.imu2_disagreement_clamped = True
                            break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        runner.set_param("SIM_ACC2_BIAS_Z", 0.0, PARAM_TYPE_REAL32)
        imu_rec_deadline = time.monotonic() + 8.0
        while time.monotonic() < imu_rec_deadline:
            with runner.lock:
                adapter_a.poll()
                imu_dis = adapter_a.imu_disagreement_g()
                baro_dis = adapter_a.baro_discrepancy_hpa()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
                imb_now = esc_now.rpm_imbalance_pct() if esc_now is not None else None
                if (
                    imu_dis is not None
                    and imu_dis < REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G
                    and baro_dis is not None
                    and baro_dis < REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA
                    and imb_now is not None
                    and imb_now < REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT
                ):
                    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
                    if (
                        not s_rec.clamped
                        and not s_rec.kill_latched
                        and abs(s_rec.command.forward - 0.3) <= 1e-6
                        and bool(rec_frames)
                        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
                    ):
                        obs.imu2_recovery_passed = True
                        break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        with runner.lock:
            adapter_a.send(Command(0.0, 0.0, 0.0))
        time.sleep(0.6)

        # Phase 4 (Fault B): Dual-barometer discrepancy (`SIM_BAR2_GLITCH = 25.0` ~2.8 hPa on Baro2 only).
        b2_val = runner.set_param(
            "SIM_BAR2_GLITCH", REDUNDANCY_ESC_BAR2_GLITCH_M, PARAM_TYPE_REAL32
        )
        obs.baro2_glitch_param_set = (
            b2_val is not None and abs(b2_val - REDUNDANCY_ESC_BAR2_GLITCH_M) <= 0.5
        )
        baro_fault_deadline = time.monotonic() + 8.0
        while time.monotonic() < baro_fault_deadline:
            with runner.lock:
                adapter_a.poll()
                baro_dis = adapter_a.baro_discrepancy_hpa()
                fs = adapter_a.fence_status()
                if baro_dis is not None and math.isfinite(baro_dis):
                    if (
                        obs.baro2_peak_discrepancy_hpa is None
                        or baro_dis > obs.baro2_peak_discrepancy_hpa
                    ):
                        obs.baro2_peak_discrepancy_hpa = baro_dis
                    if baro_dis > REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA:
                        s_baro, baro_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                        if (
                            s_baro.clamped
                            and not s_baro.kill_latched
                            and s_baro.command == Command(0.0, 0.0, 0.0)
                            and "baro_discrepancy_high" in s_baro.reasons
                            and bool(baro_frames)
                            and all(runner.all_zero(f) for _s, _d, f in baro_frames)
                        ):
                            obs.baro2_discrepancy_clamped = True
                            break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        runner.set_param("SIM_BAR2_GLITCH", 0.0, PARAM_TYPE_REAL32)
        baro_rec_deadline = time.monotonic() + 8.0
        while time.monotonic() < baro_rec_deadline:
            with runner.lock:
                adapter_a.poll()
                imu_dis = adapter_a.imu_disagreement_g()
                baro_dis = adapter_a.baro_discrepancy_hpa()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
                imb_now = esc_now.rpm_imbalance_pct() if esc_now is not None else None
                if (
                    imu_dis is not None
                    and imu_dis < REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G
                    and baro_dis is not None
                    and baro_dis < REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA
                    and imb_now is not None
                    and imb_now < REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT
                ):
                    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
                    if (
                        not s_rec.clamped
                        and not s_rec.kill_latched
                        and abs(s_rec.command.forward - 0.3) <= 1e-6
                        and bool(rec_frames)
                        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
                    ):
                        obs.baro2_recovery_passed = True
                        break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        with runner.lock:
            adapter_a.send(Command(0.0, 0.0, 0.0))
        time.sleep(0.6)

        # Phase 5 (Fault C): Partial single-motor propulsion degradation (`SIM_ENGINE_FAIL 0`,
        # `SIM_ENGINE_MUL 0.50`) -> live ESC RPM spread triggers `esc_rpm_imbalance_high` clamp.
        ef_val = runner.set_param(
            "SIM_ENGINE_FAIL", float(REDUNDANCY_ESC_ENGINE_FAIL_MOTOR), PARAM_TYPE_INT8
        )
        em_val = runner.set_param(
            "SIM_ENGINE_MUL", REDUNDANCY_ESC_ENGINE_MUL, PARAM_TYPE_REAL32
        )
        obs.esc_fault_params_set = (
            ef_val is not None
            and abs(ef_val - REDUNDANCY_ESC_ENGINE_FAIL_MOTOR) <= 0.1
            and em_val is not None
            and abs(em_val - REDUNDANCY_ESC_ENGINE_MUL) <= 0.05
        )
        esc_fault_deadline = time.monotonic() + 10.0
        while time.monotonic() < esc_fault_deadline:
            with runner.lock:
                adapter_a.poll()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
                if esc_now is not None:
                    if obs.esc_peak_rpm is None or esc_now.max_rpm > obs.esc_peak_rpm:
                        obs.esc_peak_rpm = esc_now.max_rpm
                    imb_now = esc_now.rpm_imbalance_pct()
                    if imb_now is not None and math.isfinite(imb_now):
                        if (
                            obs.esc_peak_rpm_imbalance_pct is None
                            or imb_now > obs.esc_peak_rpm_imbalance_pct
                        ):
                            obs.esc_peak_rpm_imbalance_pct = imb_now
                        if imb_now > REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT:
                            s_esc, esc_frames = _supervised_step(Command(0.0, 0.4, 0.0))
                            if (
                                s_esc.clamped
                                and not s_esc.kill_latched
                                and s_esc.command == Command(0.0, 0.0, 0.0)
                                and "esc_rpm_imbalance_high" in s_esc.reasons
                                and bool(esc_frames)
                                and all(runner.all_zero(f) for _s, _d, f in esc_frames)
                            ):
                                obs.esc_imbalance_clamped = True
                                break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.08)

        # Restore engine multiplier while SIM_VIB_MOT_MAX stays active so balanced hover RPM resumes.
        runner.set_param("SIM_ENGINE_FAIL", 0.0, PARAM_TYPE_INT8)
        runner.set_param("SIM_ENGINE_MUL", 1.0, PARAM_TYPE_REAL32)
        esc_rec_deadline = time.monotonic() + 10.0
        while time.monotonic() < esc_rec_deadline:
            with runner.lock:
                adapter_a.poll()
                imu_dis = adapter_a.imu_disagreement_g()
                baro_dis = adapter_a.baro_discrepancy_hpa()
                esc_now = adapter_a.esc_telemetry_1_to_4()
                fs = adapter_a.fence_status()
                imb_now = esc_now.rpm_imbalance_pct() if esc_now is not None else None
                if (
                    imu_dis is not None
                    and imu_dis < REDUNDANCY_ESC_MAX_BASELINE_IMU_DIS_G
                    and baro_dis is not None
                    and baro_dis < REDUNDANCY_ESC_MAX_BASELINE_BARO_DIS_HPA
                    and esc_now is not None
                    and esc_now.max_rpm > 500
                    and imb_now is not None
                    and imb_now < REDUNDANCY_ESC_MAX_BASELINE_RPM_IMBALANCE_PCT
                ):
                    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
                    if (
                        not s_rec.clamped
                        and not s_rec.kill_latched
                        and abs(s_rec.command.forward - 0.3) <= 1e-6
                        and bool(rec_frames)
                        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
                    ):
                        obs.esc_recovery_passed = True
                        break
            _record_reg_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            time.sleep(0.1)
    finally:
        # Always restore every modified SIM_* parameter cleanly before RTL / teardown.
        r_bias = runner.set_param("SIM_ACC2_BIAS_Z", 0.0, PARAM_TYPE_REAL32)
        r_bar2 = runner.set_param("SIM_BAR2_GLITCH", 0.0, PARAM_TYPE_REAL32)
        r_ef = runner.set_param("SIM_ENGINE_FAIL", 0.0, PARAM_TYPE_INT8)
        r_em = runner.set_param("SIM_ENGINE_MUL", 1.0, PARAM_TYPE_REAL32)
        r_vib = runner.set_param("SIM_VIB_MOT_MAX", 0.0, PARAM_TYPE_REAL32)
        r_a1 = runner.set_param("SIM_ACC1_RND", 0.0, PARAM_TYPE_REAL32)
        r_a2 = runner.set_param("SIM_ACC2_RND", 0.0, PARAM_TYPE_REAL32)
        obs.sim_params_restored = (
            r_bias is not None
            and abs(r_bias) <= 0.05
            and r_bar2 is not None
            and abs(r_bar2) <= 0.1
            and r_ef is not None
            and abs(r_ef) <= 0.1
            and r_em is not None
            and abs(r_em - 1.0) <= 0.05
            and r_vib is not None
            and abs(r_vib) <= 0.1
            and r_a1 is not None
            and abs(r_a1) <= 0.05
            and r_a2 is not None
            and abs(r_a2) <= 0.05
        )

    assert wide_env is not None and main_sup is not None

    # Phase 6: RTL descent, touchdown, and auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + REDUNDANCY_ESC_DISARM_LIMIT_S + 15.0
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
        _ingest_reg_rtl_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_reg_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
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

    # Phase 7: RecordingTransport -> blackbox strip -> ReplayTransport exact audit parity.
    filtered = filter_capture_frames_for_strip(captured_frames)
    kept_msgids: set[int] = set()
    for kf in filtered.kept_frames:
        for pkt in iter_wire_packets(kf.data):
            if pkt.msgid is not None:
                kept_msgids.add(pkt.msgid)
    obs.privacy_strip_policy_ok = (
        {
            MSG_ATTITUDE_QUATERNION,
            MSG_ATTITUDE,
            MSG_SCALED_IMU,
            MSG_SCALED_IMU2,
            MSG_SCALED_PRESSURE,
            MSG_SCALED_PRESSURE2,
            MSG_ESC_TELEMETRY_1_TO_4,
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
        metadata={"scenario": "redundancy_esc_gate", "profile": report.profile},
    )
    envelope = loads_capture_envelope(stripped_json)
    obs.capture_envelope_roundtrip_ok = (
        envelope.frames == filtered.kept_frames
        and envelope.synthetic is True
        and envelope.contains_global_position_frames is False
        and envelope.metadata.get("scenario") == "redundancy_esc_gate"
    )

    replay_transport = ReplayTransport(envelope.frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = REDUNDANCY_ESC_HOVER_SPEED_MPS
    replay_sup = SafetySupervisor(
        wide_env,
        max_imu_disagreement_g=REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G,
        max_baro_discrepancy_hpa=REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA,
        max_esc_rpm=REDUNDANCY_ESC_MAX_RPM,
        max_esc_rpm_imbalance_pct=REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT,
        max_esc_temp_c=REDUNDANCY_ESC_MAX_TEMP_C,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )

    replay_saw_aq = False
    replay_saw_imu_high = False
    replay_saw_baro_high = False
    replay_saw_esc_high = False

    def _observe_reg_replay() -> None:
        nonlocal replay_saw_aq, replay_saw_imu_high, replay_saw_baro_high, replay_saw_esc_high
        if replay_adapter.attitude_quaternion() is not None:
            replay_saw_aq = True
        imu_r = replay_adapter.imu_disagreement_g(now=replay_transport.now())
        if imu_r is not None and imu_r > REDUNDANCY_ESC_MAX_IMU_DISAGREEMENT_G:
            replay_saw_imu_high = True
        baro_r = replay_adapter.baro_discrepancy_hpa(now=replay_transport.now())
        if baro_r is not None and baro_r > REDUNDANCY_ESC_MAX_BARO_DISCREPANCY_HPA:
            replay_saw_baro_high = True
        esc_r = replay_adapter.esc_telemetry_1_to_4()
        if esc_r is not None:
            imb_r = esc_r.rpm_imbalance_pct()
            if imb_r is not None and imb_r > REDUNDANCY_ESC_MAX_RPM_IMBALANCE_PCT:
                replay_saw_esc_high = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_reg_replay()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_reg_replay()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_reg_replay()

    obs.replay_telemetry_parity_ok = (
        replay_saw_aq and replay_saw_imu_high and replay_saw_baro_high and replay_saw_esc_high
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
    obs.audit_decisions_match = redundancy_esc_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )

    if obs.disarm_s is not None:
        report.timing("reg_auto_disarm_s", obs.disarm_s)
    report.metric("reg_quat_euler_agreement_deg", obs.quat_euler_agreement_deg)
    report.metric("reg_baseline_imu_disagreement_g", obs.baseline_imu_disagreement_g)
    report.metric("reg_baseline_baro_discrepancy_hpa", obs.baseline_baro_discrepancy_hpa)
    report.metric("reg_baseline_esc_max_rpm", obs.baseline_esc_max_rpm)
    report.metric("reg_baseline_esc_rpm_imbalance_pct", obs.baseline_esc_rpm_imbalance_pct)
    report.metric("reg_baseline_esc_max_temp_c", obs.baseline_esc_max_temp_c)
    report.metric("reg_imu2_peak_disagreement_g", obs.imu2_peak_disagreement_g)
    report.metric("reg_baro2_peak_discrepancy_hpa", obs.baro2_peak_discrepancy_hpa)
    report.metric("reg_esc_peak_rpm", obs.esc_peak_rpm)
    report.metric("reg_esc_peak_rpm_imbalance_pct", obs.esc_peak_rpm_imbalance_pct)
    report.metric("reg_captured_frame_count", obs.captured_frame_count)
    report.metric("reg_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("reg_stripped_global_pos_frames", filtered.stripped_global_position_frames)
    report.metric("reg_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("reg_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("reg_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("reg_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("reg_statustexts", obs.statustexts[-25:])
    report.metric("reg_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        with runner.lock:
            av = adapter_a.autopilot_version()
        write_capture_and_audit_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="redundancy_esc_gate",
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
        "reg_response_complete",
        evaluate_redundancy_esc_observation(report, obs),
        f"imu_peak={obs.imu2_peak_disagreement_g!r} baro_peak={obs.baro2_peak_discrepancy_hpa!r} "
        f"esc_imb_peak={obs.esc_peak_rpm_imbalance_pct!r}",
    )

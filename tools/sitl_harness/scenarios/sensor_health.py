"""Scenario #19 (`sensor_health_stick_override`): 34-msg telemetry, pilot stick override & baro sensor health."""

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
    CORE_SENSOR_HEALTH_MASK,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE,
    MAV_SYS_STATUS_SENSOR_RC_RECEIVER,
    MSG_AHRS,
    MSG_ATTITUDE_TARGET,
    MSG_EXTENDED_SYS_STATE,
    MSG_MISSION_CURRENT,
    MSG_RC_CHANNELS,
    MSG_SCALED_IMU,
    MSG_SCALED_PRESSURE,
    MSG_SYS_STATUS,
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
    SENSOR_HEALTH_AHRS_INTERVAL_US,
    SENSOR_HEALTH_ATT_TARGET_INTERVAL_US,
    SENSOR_HEALTH_BARO_GLITCH_M,
    SENSOR_HEALTH_BARO_MIN_DROP_HPA,
    SENSOR_HEALTH_DISARM_LIMIT_S,
    SENSOR_HEALTH_IMU_INTERVAL_US,
    SENSOR_HEALTH_MAX_AHRS_ERROR_RP,
    SENSOR_HEALTH_MISSION_INTERVAL_US,
    SENSOR_HEALTH_PRESSURE_INTERVAL_US,
    SENSOR_HEALTH_STICK_DEADBAND_US,
    SENSOR_HEALTH_STICK_DEFLECT_PWM,
    SENSOR_HEALTH_STICK_TRIM_PWM,
)
from ..helpers import (
    _collect_dict_keys,
    _drain_messages,
    is_disarming_text,
    write_capture_and_audit_exports,
)
from ..observations_advanced import (
    SensorHealthStickOverrideObservation,
    _ingest_shso_rtl_messages,
    _record_shso_fence_status,
    evaluate_sensor_health_stick_override_observation,
    sensor_health_stick_override_decisions_match,
)
from ..observations_core import FailsafeObservation
from ..runtime import (
    RcSender,
    Report,
    Runner,
    adapter_arguments,
)


def run_sensor_health_stick_override_phase(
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
    """Exercise 34-message telemetry, live RC1 pilot stick override, baro glitch/disable & stripped replay parity."""
    obs = SensorHealthStickOverrideObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    rtl_mode = modes.get("RTL")
    obs.modes_available = guided_mode is not None and rtl_mode is not None
    report.require("shso_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.rtl_custom_mode = rtl_mode

    # Start capture cleanly after EKF ready and startup_fresh so framing errors start at zero.
    with runner.lock:
        recorder.clear()

    # Phase 1: Request all 5 new messages (26, 29, 42, 83, 163) + EXTENDED_SYS_STATE (245)
    # via MAV_CMD_SET_MESSAGE_INTERVAL while leaving SR1_EXTRA2 = SR1_EXTRA3 = 0 omitted.
    all_acks = True
    for msgid, interval_us in (
        (MSG_SCALED_IMU, SENSOR_HEALTH_IMU_INTERVAL_US),
        (MSG_SCALED_PRESSURE, SENSOR_HEALTH_PRESSURE_INTERVAL_US),
        (MSG_MISSION_CURRENT, SENSOR_HEALTH_MISSION_INTERVAL_US),
        (MSG_ATTITUDE_TARGET, SENSOR_HEALTH_ATT_TARGET_INTERVAL_US),
        (MSG_AHRS, SENSOR_HEALTH_AHRS_INTERVAL_US),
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
            _record_shso_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Wait for live decode on ground of all 5 new messages + RcChannels + SYS_STATUS CORE_SENSOR_HEALTH_MASK.
    stream_deadline = time.monotonic() + 12.0
    while time.monotonic() < stream_deadline:
        with runner.lock:
            adapter_a.poll()
            imu = adapter_a.scaled_imu()
            imu_fresh = adapter_a.scaled_imu_fresh()
            sp = adapter_a.scaled_pressure()
            sp_fresh = adapter_a.scaled_pressure_fresh()
            mc = adapter_a.mission_current()
            mc_fresh = adapter_a.mission_current_fresh()
            att_t = adapter_a.attitude_target()
            att_t_fresh = adapter_a.attitude_target_fresh()
            ahrs = adapter_a.ahrs()
            ahrs_fresh = adapter_a.ahrs_fresh()
            rc_ch = adapter_a.rc_channels()
            rc_ch_fresh = adapter_a.rc_channels_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if imu is not None and imu_fresh:
            obs.scaled_imu_received = True
            obs.scaled_imu_accel_norm_g = imu.accel_norm_g
        if sp is not None and sp_fresh:
            obs.scaled_pressure_received = True
            obs.baseline_pressure_hpa = sp.press_abs
        if mc is not None and mc_fresh:
            obs.mission_current_received = True
        if att_t is not None and att_t_fresh:
            obs.attitude_target_received = True
        if ahrs is not None and ahrs_fresh:
            obs.ahrs_received = True
            obs.ahrs_baseline_error_rp = ahrs.error_rp
        if rc_ch is not None and rc_ch_fresh and rc_ch.channel_pwm(1) is not None:
            obs.rc_channels_received = True
        if ss is not None and ss_fresh:
            if ss.sensor_healthy(CORE_SENSOR_HEALTH_MASK):
                obs.core_sensor_health_ok_ground = True
            obs.rc_receiver_health_observed = ss.sensor_healthy(
                MAV_SYS_STATUS_SENSOR_RC_RECEIVER
            )
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        _record_shso_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            obs.scaled_imu_received
            and obs.scaled_pressure_received
            and obs.mission_current_received
            and obs.attitude_target_received
            and obs.ahrs_received
            and obs.rc_channels_received
            and obs.core_sensor_health_ok_ground
            and obs.ground_landed_state_seen
        ):
            break
        time.sleep(0.1)

    # Phase 2: Checked arming + GUIDED takeoff to ~5 m hover.
    rc.roll_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
    rc.pitch_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
    rc.yaw_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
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
    arm_obs = FailsafeObservation(marker="sensor_health_stick_override")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("shso_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    # Wait for IN_AIR hover (and capture ATTITUDE_TARGET if emitted only once airborne).
    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            att_t = adapter_a.attitude_target()
            att_t_fresh = adapter_a.attitude_target_fresh()
            fs = adapter_a.fence_status()
        _record_shso_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if att_t is not None and att_t_fresh:
            obs.attitude_target_received = True
        if obs.in_air_landed_state_seen and obs.attitude_target_received:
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

    main_sup = SafetySupervisor(
        wide_env,
        require_sensor_health_mask=CORE_SENSOR_HEALTH_MASK,
        pilot_stick_deadband_us=SENSOR_HEALTH_STICK_DEADBAND_US,
        pilot_stick_channels=(1, 2, 4),
        pilot_stick_trim_us=SENSOR_HEALTH_STICK_TRIM_PWM,
        max_ahrs_error_rp=SENSOR_HEALTH_MAX_AHRS_ERROR_RP,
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
        # Phase 2B: Baseline unclamped GUIDED follow pass.
        safe_base, base_frames = _supervised_step(Command(0.0, 0.4, 0.0))
        if (
            not safe_base.clamped
            and not safe_base.kill_latched
            and abs(safe_base.command.forward - 0.4) <= 1e-6
            and bool(base_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in base_frames)
        ):
            obs.baseline_guided_follow_pass = True

        # Phase 3: Live pilot roll stick deflection (RC1 = 1750 us) while staying in GUIDED (mode 4).
        rc.roll_pwm = SENSOR_HEALTH_STICK_DEFLECT_PWM
        stick_deadline = time.monotonic() + 6.0
        while time.monotonic() < stick_deadline:
            with runner.lock:
                adapter_a.poll()
                rc_now = adapter_a.rc_channels()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            _record_shso_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if (
                rc_now is not None
                and rc_now.channel_pwm(1) == SENSOR_HEALTH_STICK_DEFLECT_PWM
            ):
                obs.stick_override_rc_observed = rc_now.channel_pwm(1)
                if ap_now is not None and ap_now.custom_mode == guided_mode:
                    obs.stick_override_stayed_guided = True
                break
            time.sleep(0.05)

        stick_clamps = 0
        stick_zero_ok = True
        for _ in range(3):
            s_stick, stick_frames = _supervised_step(Command(0.1, 0.5, 0.0))
            with runner.lock:
                ap_chk = adapter_a.autopilot_state()
            if ap_chk is None or ap_chk.custom_mode != guided_mode:
                obs.stick_override_stayed_guided = False
            if (
                s_stick.clamped
                and not s_stick.kill_latched
                and s_stick.command == Command(0.0, 0.0, 0.0)
                and "pilot_stick_override" in s_stick.reasons
            ):
                stick_clamps += 1
            if not stick_frames or any(not runner.all_zero(f) for _s, _d, f in stick_frames):
                stick_zero_ok = False
            time.sleep(0.1)
        obs.stick_override_clamped_zero = stick_clamps == 3 and stick_zero_ok

        # Restore RC1 = 1500 us and verify unclamped follow resumes cleanly.
        rc.roll_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
        restore_rc_deadline = time.monotonic() + 6.0
        while time.monotonic() < restore_rc_deadline:
            with runner.lock:
                adapter_a.poll()
                rc_now = adapter_a.rc_channels()
                fs = adapter_a.fence_status()
            _record_shso_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if (
                rc_now is not None
                and rc_now.channel_pwm(1) == SENSOR_HEALTH_STICK_TRIM_PWM
            ):
                break
            time.sleep(0.05)

        s_rc_ok, rc_ok_frames = _supervised_step(Command(0.0, 0.35, 0.0))
        if (
            not s_rc_ok.clamped
            and not s_rc_ok.kill_latched
            and abs(s_rc_ok.command.forward - 0.35) <= 1e-6
            and bool(rc_ok_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in rc_ok_frames)
        ):
            obs.stick_override_restored_passed = True

        # Phase 4A: Inject SIM_BARO_GLITCH = 25 m and confirm SCALED_PRESSURE.press_abs drops measurably.
        with runner.lock:
            sp_before = adapter_a.scaled_pressure()
        hover_press_before = sp_before.press_abs if sp_before is not None else obs.baseline_pressure_hpa
        glitch_val = runner.set_param(
            "SIM_BARO_GLITCH", SENSOR_HEALTH_BARO_GLITCH_M, PARAM_TYPE_REAL32
        )
        obs.sim_baro_glitch_set = (
            glitch_val is not None and abs(glitch_val - SENSOR_HEALTH_BARO_GLITCH_M) <= 0.1
        )
        glitch_deadline = time.monotonic() + 8.0
        while time.monotonic() < glitch_deadline:
            with runner.lock:
                adapter_a.poll()
                sp_now = adapter_a.scaled_pressure()
                fs = adapter_a.fence_status()
            _record_shso_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if sp_now is not None and hover_press_before is not None:
                drop = hover_press_before - sp_now.press_abs
                if (
                    obs.baro_glitch_pressure_drop_hpa is None
                    or drop > obs.baro_glitch_pressure_drop_hpa
                ):
                    obs.baro_glitch_pressure_hpa = sp_now.press_abs
                    obs.baro_glitch_pressure_drop_hpa = drop
                if drop >= SENSOR_HEALTH_BARO_MIN_DROP_HPA:
                    break
            time.sleep(0.1)

        # Phase 4B: Inject SIM_BARO_DISABLE = 1 -> MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE clears
        # while redundant baro[1] keeps flying in GUIDED, triggering "sensor_unhealthy" clamp!
        dis_val = runner.set_param("SIM_BARO_DISABLE", 1.0, PARAM_TYPE_INT8)
        obs.sim_baro_disable_set = dis_val is not None and abs(dis_val - 1.0) <= 0.1
        baro_fail_deadline = time.monotonic() + 10.0
        while time.monotonic() < baro_fail_deadline:
            with runner.lock:
                adapter_a.poll()
                ss_now = adapter_a.sys_status()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            _record_shso_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if (
                ss_now is not None
                and not ss_now.sensor_healthy(MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE)
            ):
                obs.baro_health_bit_cleared = True
                if ap_now is not None and ap_now.custom_mode == guided_mode:
                    obs.baro_disable_stayed_guided = True
                break
            time.sleep(0.1)

        s_baro, baro_frames = _supervised_step(Command(0.1, 0.5, 0.0))
        with runner.lock:
            ap_baro = adapter_a.autopilot_state()
        if ap_baro is None or ap_baro.custom_mode != guided_mode:
            obs.baro_disable_stayed_guided = False
        if (
            s_baro.clamped
            and not s_baro.kill_latched
            and s_baro.command == Command(0.0, 0.0, 0.0)
            and "sensor_unhealthy" in s_baro.reasons
            and bool(baro_frames)
            and all(runner.all_zero(f) for _s, _d, f in baro_frames)
        ):
            obs.baro_disable_sensor_unhealthy_clamped = True
    finally:
        rc.roll_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
        rc.pitch_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
        rc.yaw_pwm = SENSOR_HEALTH_STICK_TRIM_PWM
        dis_rest = runner.set_param("SIM_BARO_DISABLE", 0.0, PARAM_TYPE_INT8)
        gl_rest = runner.set_param("SIM_BARO_GLITCH", 0.0, PARAM_TYPE_REAL32)
        obs.sim_baro_restored = (
            dis_rest is not None
            and abs(dis_rest) <= 0.1
            and gl_rest is not None
            and abs(gl_rest) <= 0.1
        )

    # Wait for SYS_STATUS CORE_SENSOR_HEALTH_MASK recovery and confirm unclamped follow resumes.
    baro_rec_deadline = time.monotonic() + 10.0
    while time.monotonic() < baro_rec_deadline:
        with runner.lock:
            adapter_a.poll()
            ss_now = adapter_a.sys_status()
            fs = adapter_a.fence_status()
        _record_shso_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ss_now is not None and ss_now.sensor_healthy(CORE_SENSOR_HEALTH_MASK):
            obs.baro_health_recovered = True
            break
        time.sleep(0.1)

    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
    if (
        not s_rec.clamped
        and not s_rec.kill_latched
        and abs(s_rec.command.forward - 0.3) <= 1e-6
        and bool(rec_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
    ):
        obs.post_baro_recovery_follow_passed = True

    # Phase 5: RTL touchdown + auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + SENSOR_HEALTH_DISARM_LIMIT_S + 15.0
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
        _ingest_shso_rtl_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_shso_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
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
            MSG_SCALED_IMU,
            MSG_SCALED_PRESSURE,
            MSG_MISSION_CURRENT,
            MSG_ATTITUDE_TARGET,
            MSG_AHRS,
            MSG_RC_CHANNELS,
            MSG_SYS_STATUS,
        }.issubset(kept_msgids)
        and filtered.stripped_global_position_frames > 0
    )

    stripped_json = dumps_capture_json(
        filtered.kept_frames,
        synthetic=True,
        strip_global_position_frames=True,
        metadata={"scenario": "sensor_health_stick_override", "profile": report.profile},
    )
    envelope = loads_capture_envelope(stripped_json)
    obs.capture_envelope_roundtrip_ok = (
        envelope.frames == filtered.kept_frames
        and envelope.synthetic is True
        and envelope.contains_global_position_frames is False
        and envelope.metadata.get("scenario") == "sensor_health_stick_override"
    )

    replay_transport = ReplayTransport(envelope.frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = 1.0
    replay_sup = SafetySupervisor(
        wide_env,
        require_sensor_health_mask=CORE_SENSOR_HEALTH_MASK,
        pilot_stick_deadband_us=SENSOR_HEALTH_STICK_DEADBAND_US,
        pilot_stick_channels=(1, 2, 4),
        pilot_stick_trim_us=SENSOR_HEALTH_STICK_TRIM_PWM,
        max_ahrs_error_rp=SENSOR_HEALTH_MAX_AHRS_ERROR_RP,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )

    replay_saw_imu = False
    replay_saw_press = False
    replay_saw_mc = False
    replay_saw_att_t = False
    replay_saw_ahrs = False
    replay_saw_stick_1750 = False
    replay_saw_baro_unhealthy = False

    def _observe_shso_replay() -> None:
        nonlocal replay_saw_imu, replay_saw_press, replay_saw_mc, replay_saw_att_t
        nonlocal replay_saw_ahrs, replay_saw_stick_1750, replay_saw_baro_unhealthy
        if replay_adapter.scaled_imu() is not None:
            replay_saw_imu = True
        if replay_adapter.scaled_pressure() is not None:
            replay_saw_press = True
        if replay_adapter.mission_current() is not None:
            replay_saw_mc = True
        if replay_adapter.attitude_target() is not None:
            replay_saw_att_t = True
        if replay_adapter.ahrs() is not None:
            replay_saw_ahrs = True
        rc_r = replay_adapter.rc_channels()
        if rc_r is not None and rc_r.channel_pwm(1) == SENSOR_HEALTH_STICK_DEFLECT_PWM:
            replay_saw_stick_1750 = True
        ss_r = replay_adapter.sys_status()
        if ss_r is not None and not ss_r.sensor_healthy(
            MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE
        ):
            replay_saw_baro_unhealthy = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_shso_replay()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_shso_replay()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_shso_replay()

    obs.replay_telemetry_parity_ok = (
        replay_saw_imu
        and replay_saw_press
        and replay_saw_mc
        and replay_saw_att_t
        and replay_saw_ahrs
        and replay_saw_stick_1750
        and replay_saw_baro_unhealthy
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
    obs.audit_decisions_match = sensor_health_stick_override_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )

    if obs.disarm_s is not None:
        report.timing("shso_auto_disarm_s", obs.disarm_s)
    report.metric("shso_imu_accel_norm_g", obs.scaled_imu_accel_norm_g)
    report.metric("shso_baseline_pressure_hpa", obs.baseline_pressure_hpa)
    report.metric("shso_baro_glitch_pressure_hpa", obs.baro_glitch_pressure_hpa)
    report.metric("shso_baro_glitch_drop_hpa", obs.baro_glitch_pressure_drop_hpa)
    report.metric("shso_ahrs_baseline_error_rp", obs.ahrs_baseline_error_rp)
    report.metric("shso_rc_receiver_health_observed", obs.rc_receiver_health_observed)
    report.metric("shso_stick_override_rc1_us", obs.stick_override_rc_observed)
    report.metric("shso_captured_frame_count", obs.captured_frame_count)
    report.metric("shso_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("shso_stripped_global_pos_frames", filtered.stripped_global_position_frames)
    report.metric("shso_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("shso_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("shso_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("shso_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("shso_statustexts", obs.statustexts[-25:])
    report.metric("shso_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        with runner.lock:
            av = adapter_a.autopilot_version()
        write_capture_and_audit_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="sensor_health_stick_override",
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
        "shso_response_complete",
        evaluate_sensor_health_stick_override_observation(report, obs),
    )

"""Parameter audit, black-box replay, pilot takeover, and motor saturation scenarios: `param_audit_replay` and `pilot_takeover_actuator`."""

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
    MSG_AUTOPILOT_VERSION,
    MSG_EXTENDED_SYS_STATE,
    MSG_NAV_CONTROLLER_OUTPUT,
    MSG_POWER_STATUS,
    MSG_SERVO_OUTPUT_RAW,
    MSG_SYSTEM_TIME,
    MSG_VFR_HUD,
    MavlinkAdapter,
    RecordingTransport,
    ReplayTransport,
    dumps_capture_json,
    export_capture_dict,
    iter_wire_packets,
    loads_capture_envelope,
    loads_capture_json,
)

from ..config import (
    EXTENDED_SYS_STATE_INTERVAL_US,
    FENCE_RADIUS_M,
    MAV_RESULT_ACCEPTED,
    PARAM_AUDIT_REPLAY_AUDIT_NAMES,
    PARAM_AUDIT_REPLAY_DISARM_LIMIT_S,
    PARAM_AUDIT_REPLAY_HIGH_ACC_M,
    PARAM_AUDIT_REPLAY_LOW_SATS,
    PARAM_AUDIT_REPLAY_NOMINAL_ACC_M,
    PARAM_AUDIT_REPLAY_NOMINAL_SATS,
    PARAM_AUDIT_REPLAY_PWR_INTERVAL_US,
    PARAM_AUDIT_REPLAY_VALID_TYPES,
    PARAM_AUDIT_REPLAY_VFR_INTERVAL_US,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    PILOT_TAKEOVER_DISARM_LIMIT_S,
    PILOT_TAKEOVER_ENGINE_FAIL_MOTOR,
    PILOT_TAKEOVER_ENGINE_MUL,
    PILOT_TAKEOVER_NAV_INTERVAL_US,
    PILOT_TAKEOVER_PWM_GUIDED,
    PILOT_TAKEOVER_PWM_LOITER,
    PILOT_TAKEOVER_REQUIRED_CAPS,
    PILOT_TAKEOVER_SATURATION_US,
    PILOT_TAKEOVER_SYSTIME_INTERVAL_US,
    resolve_profile,
)
from ..helpers import (
    _collect_dict_keys,
    _drain_messages,
    _is_autopilot_msg,
    is_disarming_text,
    write_capture_and_audit_exports,
)
from ..observations_advanced import (
    ParamAuditReplayObservation,
    PilotTakeoverActuatorObservation,
    _ingest_par_messages,
    _ingest_pta_rtl_messages,
    _record_par_fence_status,
    _record_pta_fence_status,
    evaluate_param_audit_replay_observation,
    evaluate_pilot_takeover_actuator_observation,
    param_audit_replay_decisions_match,
    pilot_takeover_actuator_decisions_match,
)
from ..observations_core import FailsafeObservation
from ..runtime import (
    RcSender,
    Report,
    Runner,
    adapter_arguments,
)


def run_param_audit_replay_phase(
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
    """Exercise serial1 param readback, VFR_HUD/POWER_STATUS, GNSS/power gates, audit trail & offline replay."""
    obs = ParamAuditReplayObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    rtl_mode = modes.get("RTL")
    obs.modes_available = guided_mode is not None and rtl_mode is not None
    report.require("par_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.rtl_custom_mode = rtl_mode

    # Clear startup boot fragments from recorder so the black-box capture starts cleanly
    # after EKF ready and startup_fresh with zero framing errors.
    with runner.lock:
        recorder.clear()

    # Phase 0: Request VFR_HUD (74), POWER_STATUS (125), and EXTENDED_SYS_STATE (245) on serial1
    # while keeping SR1_EXTRA2 and SR1_EXTRA3 absent/0 across all scenarios.
    all_acks = True
    for msgid, interval_us in (
        (MSG_VFR_HUD, PARAM_AUDIT_REPLAY_VFR_INTERVAL_US),
        (MSG_POWER_STATUS, PARAM_AUDIT_REPLAY_PWR_INTERVAL_US),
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
            _record_par_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Phase 1: Pure-stdlib serial1 PARAM_REQUEST_READ / PARAM_VALUE readback of safety & SIM_GPS params.
    audited_expected: dict[str, tuple[float, float]] = {
        "ARMING_CHECK": (1.0, 1.0),
        "FENCE_ENABLE": (1.0, 1.0),
        "FENCE_RADIUS": (FENCE_RADIUS_M - 0.1, FENCE_RADIUS_M + 0.1),
        "FS_THR_ENABLE": (1.0, 1.0),
        "FS_GCS_ENABLE": (1.0, 1.0),
        "SIM_GPS_NUMSATS": (8.0, 20.0),
        "SIM_GPS_ACC": (0.05, 1.0),
    }
    audited_live: dict[str, dict[str, object]] = {}
    all_params_ok = True
    for pname in PARAM_AUDIT_REPLAY_AUDIT_NAMES:
        pv = None
        for attempt in range(2):
            with runner.lock:
                adapter_a.request_param_read(pname)
            p_deadline = time.monotonic() + 2.5
            while time.monotonic() < p_deadline:
                with runner.lock:
                    adapter_a.poll()
                    cand = adapter_a.param_value(pname)
                if cand is not None:
                    pv = cand
                    break
                time.sleep(0.05)
            if pv is not None:
                break
        lo, hi = audited_expected[pname]
        ok = (
            pv is not None
            and pv.param_type in PARAM_AUDIT_REPLAY_VALID_TYPES
            and pv.param_count > 0
            and lo <= pv.param_value <= hi
        )
        if ok and pv is not None:
            audited_live[pname] = {
                "value": round(pv.param_value, 4),
                "type": pv.param_type,
                "index": pv.param_index,
                "count": pv.param_count,
            }
        else:
            all_params_ok = False
    obs.audited_param_count = len(audited_live)
    obs.audited_params_ok = all_params_ok and len(audited_live) == len(
        PARAM_AUDIT_REPLAY_AUDIT_NAMES
    )

    # Also verify index-based PARAM_REQUEST_READ(param_index=0) on serial1.
    with runner.lock:
        adapter_a.request_param_read(param_index=0)
    idx_deadline = time.monotonic() + 3.0
    while time.monotonic() < idx_deadline:
        with runner.lock:
            adapter_a.poll()
            pvals = adapter_a.param_values()
        if any(p.param_index == 0 for p in pvals.values()):
            obs.param_index_read_ok = True
            break
        time.sleep(0.05)

    # Phase 2: Wait for fresh ground VFR_HUD, POWER_STATUS, and ON_GROUND EXTENDED_SYS_STATE.
    base_deadline = time.monotonic() + 10.0
    while time.monotonic() < base_deadline:
        with runner.lock:
            adapter_a.poll()
            hud = adapter_a.vfr_hud()
            hud_fresh = adapter_a.vfr_hud_fresh()
            ps = adapter_a.power_status()
            ps_fresh = adapter_a.power_status_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        if hud is not None and hud_fresh:
            obs.vfr_hud_received = True
        if ps is not None and ps_fresh and ps.vcc_v is not None:
            obs.power_status_received = True
            obs.board_voltage_v = ps.vcc_v
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if obs.ground_landed_state_seen and obs.vfr_hud_received and obs.power_status_received:
            break
        time.sleep(0.1)

    # Phase 3: Checked arming + GUIDED takeoff to ~5 m hover.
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
    arm_obs = FailsafeObservation(marker="param_audit_replay")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("par_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            hud = adapter_a.vfr_hud()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if hud is not None and hud.throttle_pct > 0 and 0 <= hud.heading_deg <= 360:
            obs.vfr_hud_airborne_throttle_ok = True
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if obs.in_air_landed_state_seen and obs.vfr_hud_airborne_throttle_ok:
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
        require_gps_3d_fix=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )
    live_step_schedule: list[tuple[float, Command]] = []

    def _supervised_step(cmd: Command) -> tuple[object, list[tuple[float, bytes, dict[str, object]]]]:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = main_sup.step_adapter(adapter_a, cmd, now=adapter_a.now())
            frames_out = runner.id84_since(mark)
            snap = recorder.frames()
            step_t = snap[-1].t_s if snap else 0.0
            live_step_schedule.append((step_t, cmd))
            # Guarantee strictly larger capture timestamp for any later background Poller batch.
            time.sleep(0.002)
            return safe, frames_out

    # Baseline healthy pass + board-voltage bracket (4.5 V pass vs 5.2 V clamp -> board_voltage_low).
    safe_base, base_frames = _supervised_step(Command(0.0, 0.4, 0.0))
    if (
        not safe_base.clamped
        and not safe_base.kill_latched
        and abs(safe_base.command.forward - 0.4) <= 1e-6
        and bool(base_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in base_frames)
    ):
        obs.baseline_supervised_pass = True

    with runner.lock:
        pwr_pass_sup = SafetySupervisor(wide_env, min_board_voltage_v=4.5)
        pwr_clamp_sup = SafetySupervisor(wide_env, min_board_voltage_v=5.2)
        s_pp = pwr_pass_sup.step_adapter(adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now())
        mark_pc = len(transport.sent_log)
        s_pc = pwr_clamp_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        pc_frames = runner.id84_since(mark_pc)
        if not s_pp.clamped and abs(s_pp.command.forward - 0.3) <= 1e-6:
            obs.board_voltage_pass_ok = True
        if (
            s_pc.clamped
            and s_pc.command == Command(0.0, 0.0, 0.0)
            and "board_voltage_low" in s_pc.reasons
            and bool(pc_frames)
            and all(runner.all_zero(f) for _s, _d, f in pc_frames)
        ):
            obs.board_voltage_clamp_ok = True

    # Phase 4A: Live SIM_GPS_NUMSATS=7 probe (keeps EKF3 healthy >= 6 while triggering min_gps_satellites=8).
    sats_low_val = runner.set_param(
        "SIM_GPS_NUMSATS", float(PARAM_AUDIT_REPLAY_LOW_SATS), PARAM_TYPE_INT8
    )
    obs.sim_gps_numsats_set = (
        sats_low_val is not None and abs(sats_low_val - PARAM_AUDIT_REPLAY_LOW_SATS) <= 0.1
    )
    sats_deadline = time.monotonic() + 8.0
    while time.monotonic() < sats_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.satellites_visible <= PARAM_AUDIT_REPLAY_LOW_SATS:
            obs.sats_low_observed = gps_now.satellites_visible
            break
        time.sleep(0.1)
    s_sats_low, sats_low_frames = _supervised_step(Command(0.1, 0.5, 0.0))
    if (
        s_sats_low.clamped
        and s_sats_low.command == Command(0.0, 0.0, 0.0)
        and "gps_satellites_low" in s_sats_low.reasons
        and bool(sats_low_frames)
        and all(runner.all_zero(f) for _s, _d, f in sats_low_frames)
    ):
        obs.sats_low_clamped = True

    sats_rest_val = runner.set_param(
        "SIM_GPS_NUMSATS", float(PARAM_AUDIT_REPLAY_NOMINAL_SATS), PARAM_TYPE_INT8
    )
    obs.sim_gps_numsats_restored = (
        sats_rest_val is not None and abs(sats_rest_val - PARAM_AUDIT_REPLAY_NOMINAL_SATS) <= 0.1
    )
    sats_ok_deadline = time.monotonic() + 8.0
    while time.monotonic() < sats_ok_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.satellites_visible >= PARAM_AUDIT_REPLAY_NOMINAL_SATS:
            break
        time.sleep(0.1)
    s_sats_ok, _ = _supervised_step(Command(0.0, 0.3, 0.0))
    if not s_sats_ok.clamped and abs(s_sats_ok.command.forward - 0.3) <= 1e-6:
        obs.sats_restored_passed = True

    # Phase 4B: Live SIM_GPS_ACC=3.5 probe (triggers max_gps_h_acc_m=1.5 -> gps_h_acc_high).
    acc_high_val = runner.set_param(
        "SIM_GPS_ACC", PARAM_AUDIT_REPLAY_HIGH_ACC_M, PARAM_TYPE_REAL32
    )
    obs.sim_gps_acc_set = (
        acc_high_val is not None and abs(acc_high_val - PARAM_AUDIT_REPLAY_HIGH_ACC_M) <= 0.1
    )
    acc_deadline = time.monotonic() + 8.0
    while time.monotonic() < acc_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.h_acc_m >= 2.0:
            obs.h_acc_high_observed_m = gps_now.h_acc_m
            break
        time.sleep(0.1)
    s_acc_high, acc_high_frames = _supervised_step(Command(0.1, 0.5, 0.0))
    if (
        s_acc_high.clamped
        and s_acc_high.command == Command(0.0, 0.0, 0.0)
        and "gps_h_acc_high" in s_acc_high.reasons
        and bool(acc_high_frames)
        and all(runner.all_zero(f) for _s, _d, f in acc_high_frames)
    ):
        obs.h_acc_high_clamped = True

    acc_rest_val = runner.set_param(
        "SIM_GPS_ACC", PARAM_AUDIT_REPLAY_NOMINAL_ACC_M, PARAM_TYPE_REAL32
    )
    obs.sim_gps_acc_restored = (
        acc_rest_val is not None and abs(acc_rest_val - PARAM_AUDIT_REPLAY_NOMINAL_ACC_M) <= 0.05
    )
    acc_ok_deadline = time.monotonic() + 8.0
    while time.monotonic() < acc_ok_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and 0.0 < gps_now.h_acc_m <= 1.0:
            break
        time.sleep(0.1)
    s_acc_ok, _ = _supervised_step(Command(0.0, 0.3, 0.0))
    if not s_acc_ok.clamped and abs(s_acc_ok.command.forward - 0.3) <= 1e-6:
        obs.h_acc_restored_passed = True

    # Phase 4C: Live HDOP threshold bracket (2.0 passes, 1.0 clamps with gps_hdop_high against live ~1.21).
    with runner.lock:
        adapter_a.poll()
        gps_hdop_snap = adapter_a.gps_raw()
        obs.live_hdop_observed = None if gps_hdop_snap is None else gps_hdop_snap.eph_m
        hdop_pass_sup = SafetySupervisor(wide_env, max_gps_hdop=2.0)
        hdop_clamp_sup = SafetySupervisor(wide_env, max_gps_hdop=1.0)
        s_hp = hdop_pass_sup.step_adapter(adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now())
        mark_hc = len(transport.sent_log)
        s_hc = hdop_clamp_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        hc_frames = runner.id84_since(mark_hc)
        if not s_hp.clamped and abs(s_hp.command.forward - 0.3) <= 1e-6:
            obs.hdop_pass_ok = True
        if (
            s_hc.clamped
            and s_hc.command == Command(0.0, 0.0, 0.0)
            and "gps_hdop_high" in s_hc.reasons
            and bool(hc_frames)
            and all(runner.all_zero(f) for _s, _d, f in hc_frames)
        ):
            obs.hdop_clamp_ok = True

    # Phase 5: RTL touchdown & persistent auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + PARAM_AUDIT_REPLAY_DISARM_LIMIT_S + 15.0
    disarm_hold_until: float | None = None
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap = adapter_a.autopilot_state()
            alt = adapter_a.altitude_m()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
            ap_texts = [st.text for st in adapter_a.status_texts()]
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
        _ingest_par_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_par_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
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
        obs.adapter_statustexts = [st.text for st in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        live_param_snapshots = adapter_a.param_values()
        captured_frames = recorder.frames()
        obs.captured_frame_count = len(captured_frames)
        obs.captured_frames_dropped = recorder.frames_dropped

    # Phase 6: Black-box JSON capture export, privacy stripping, strict reload & deterministic
    # offline ReplayTransport -> MavlinkAdapter -> SafetySupervisor parity verification.
    capture_json = dumps_capture_json(
        captured_frames,
        synthetic=True,
        metadata={"scenario": "param_audit_replay", "profile": report.profile},
    )
    reloaded_frames = loads_capture_json(capture_json)
    obs.capture_json_roundtrip_ok = reloaded_frames == captured_frames

    stripped_dict = export_capture_dict(
        captured_frames,
        synthetic=True,
        strip_global_position_frames=True,
    )
    obs.privacy_strip_ok = (
        stripped_dict["contains_global_position_frames"] is False
        and isinstance(stripped_dict["stripped_global_position_frames"], int)
        and stripped_dict["stripped_global_position_frames"] > 0
        and isinstance(stripped_dict["frame_count"], int)
        and stripped_dict["frame_count"] < len(captured_frames)
    )

    replay_transport = ReplayTransport(reloaded_frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = 1.0
    replay_sup = SafetySupervisor(
        wide_env,
        require_gps_3d_fix=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )

    replay_min_sats: int | None = None
    replay_max_h_acc: float | None = None
    replay_saw_vfr = False
    replay_saw_pwr_5v = False

    def _observe_replay_state() -> None:
        nonlocal replay_min_sats, replay_max_h_acc, replay_saw_vfr, replay_saw_pwr_5v
        g = replay_adapter.gps_raw()
        if g is not None:
            if g.satellites_visible < 255:
                replay_min_sats = (
                    g.satellites_visible
                    if replay_min_sats is None
                    else min(replay_min_sats, g.satellites_visible)
                )
            if g.h_acc_m > 0.0:
                replay_max_h_acc = (
                    g.h_acc_m
                    if replay_max_h_acc is None
                    else max(replay_max_h_acc, g.h_acc_m)
                )
        if replay_adapter.vfr_hud() is not None:
            replay_saw_vfr = True
        p = replay_adapter.power_status()
        if p is not None and p.vcc_v is not None and abs(p.vcc_v - 5.0) <= 0.15:
            replay_saw_pwr_5v = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_replay_state()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_replay_state()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_replay_state()

    replay_param_snapshots = replay_adapter.param_values()
    obs.replay_params_matched = all(
        pname in live_param_snapshots
        and pname in replay_param_snapshots
        and abs(
            replay_param_snapshots[pname].param_value - live_param_snapshots[pname].param_value
        )
        <= 1e-5
        and replay_param_snapshots[pname].param_type == live_param_snapshots[pname].param_type
        for pname in PARAM_AUDIT_REPLAY_AUDIT_NAMES
    )
    obs.replay_vfr_and_power_matched = replay_saw_vfr and replay_saw_pwr_5v
    obs.replay_degraded_gnss_observed = (
        replay_min_sats is not None
        and replay_min_sats <= PARAM_AUDIT_REPLAY_LOW_SATS
        and replay_max_h_acc is not None
        and replay_max_h_acc >= 2.0
    )
    obs.replay_framing_errors = replay_adapter.framing_error_count
    replay_ap = replay_adapter.autopilot_state()
    obs.replay_disarmed_final = replay_ap is not None and not replay_ap.armed

    live_audit = main_sup.audit_summary(include_decisions=True)
    replay_audit = replay_sup.audit_summary(include_decisions=True)
    # Strict allow_nan=False serialization and zero-lat/lon privacy invariant on both audits.
    json.dumps(live_audit, allow_nan=False)
    json.dumps(replay_audit, allow_nan=False)
    forbidden_keys = {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
    obs.audit_privacy_no_lat_lon = not (
        (_collect_dict_keys(live_audit) | _collect_dict_keys(replay_audit)) & forbidden_keys
    )
    obs.replay_audit_parity_exact = param_audit_replay_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )
    if obs.disarm_s is not None:
        report.timing("par_auto_disarm_s", obs.disarm_s)
    report.metric("par_audited_params", audited_live)
    report.metric("par_board_voltage_v", obs.board_voltage_v)
    report.metric("par_sats_low_observed", obs.sats_low_observed)
    report.metric("par_h_acc_high_observed_m", obs.h_acc_high_observed_m)
    report.metric("par_live_hdop_observed", obs.live_hdop_observed)
    report.metric("par_captured_frame_count", obs.captured_frame_count)
    report.metric("par_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("par_stripped_global_pos_frames", stripped_dict["stripped_global_position_frames"])
    report.metric("par_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("par_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("par_replay_min_sats", replay_min_sats)
    report.metric("par_replay_max_h_acc_m", replay_max_h_acc)
    report.metric("par_replay_framing_errors", obs.replay_framing_errors)
    report.metric("par_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("par_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("par_statustexts", obs.statustexts[-25:])
    report.metric("par_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        with runner.lock:
            av = adapter_a.autopilot_version()
        write_capture_and_audit_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="param_audit_replay",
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
        "par_response_complete", evaluate_param_audit_replay_observation(report, obs)
    )


def run_pilot_takeover_actuator_phase(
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
    """Scenario #18: 29-msg firmware/nav/clock/servo telemetry, live FLTMODE_CH 5 pilot takeover,
    motor saturation gating via SIM_ENGINE_FAIL/MUL, and offline ReplayTransport audit parity."""
    obs = PilotTakeoverActuatorObservation()
    profile = resolve_profile(report.profile)
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    loiter_mode = modes.get("LOITER")
    rtl_mode = modes.get("RTL")
    obs.modes_available = (
        guided_mode is not None and loiter_mode is not None and rtl_mode is not None
    )
    report.require("pta_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and loiter_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.loiter_custom_mode = loiter_mode
    obs.rtl_custom_mode = rtl_mode

    # Clear startup boot fragments from recorder so capture starts cleanly after startup_fresh.
    with runner.lock:
        recorder.clear()

    # Phase 1: Request AUTOPILOT_VERSION (148) via MAV_CMD_REQUEST_MESSAGE and explicit
    # intervals for NAV_CONTROLLER_OUTPUT (62), SYSTEM_TIME (2), and EXTENDED_SYS_STATE (245).
    # SR1_EXTRA2 and SR1_EXTRA3 remain absent (0); SERVO_OUTPUT_RAW (36) streams via SR1_RC_CHAN.
    for _attempt in range(2):
        with runner.lock:
            adapter_a.request_message(MSG_AUTOPILOT_VERSION)
        av_deadline = time.monotonic() + 3.0
        while time.monotonic() < av_deadline:
            with runner.lock:
                adapter_a.poll()
                av_now = adapter_a.autopilot_version()
            if av_now is not None:
                break
            time.sleep(0.05)
        if adapter_a.autopilot_version() is not None:
            break

    with runner.lock:
        av = adapter_a.autopilot_version()
    if av is not None:
        obs.autopilot_version_received = True
        obs.firmware_version_matched = (
            (av.fw_major, av.fw_minor, av.fw_patch) == profile.expected_fw_version
        )
        obs.firmware_custom_hash_matched = av.flight_custom_version_ascii == profile.commit[:8]
        obs.firmware_capabilities_ok = av.has_capabilities(PILOT_TAKEOVER_REQUIRED_CAPS)
        report.metric(
            "pta_autopilot_version",
            {
                "fw_version": av.fw_version_str,
                "fw_type": av.fw_type,
                "custom_ascii": av.flight_custom_version_ascii,
                "capabilities": av.capabilities,
            },
        )

    all_acks = True
    for msgid, interval_us in (
        (MSG_NAV_CONTROLLER_OUTPUT, PILOT_TAKEOVER_NAV_INTERVAL_US),
        (MSG_SYSTEM_TIME, PILOT_TAKEOVER_SYSTIME_INTERVAL_US),
        (MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US),
    ):
        with runner.lock:
            prev_ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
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
                and ack is not prev_ack
                and ack.result == MAV_RESULT_ACCEPTED
                and ack.target_system in (0, 1)
                and ack.target_component in (0, 190)
                and ack.updated_s >= t_req
            ):
                acked = True
                break
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Wait for live SERVO_OUTPUT_RAW (36), NAV_CONTROLLER_OUTPUT (62), monotonic SYSTEM_TIME (2)
    # advancing across >= 2 ticks, and ON_GROUND EXTENDED_SYS_STATE (245).
    first_boot_ms: int | None = None
    stream_deadline = time.monotonic() + 10.0
    while time.monotonic() < stream_deadline:
        with runner.lock:
            adapter_a.poll()
            so = adapter_a.servo_output_raw()
            so_fresh = adapter_a.servo_output_raw_fresh()
            nav = adapter_a.nav_controller_output()
            nav_fresh = adapter_a.nav_controller_output_fresh()
            st = adapter_a.system_time()
            st_fresh = adapter_a.system_time_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if so is not None and so_fresh:
            obs.servo_output_raw_received = True
        if nav is not None and nav_fresh:
            obs.nav_controller_output_received = True
        if st is not None and st_fresh:
            obs.system_time_received = True
            if first_boot_ms is None:
                first_boot_ms = st.time_boot_ms
            elif st.time_boot_ms > first_boot_ms:
                obs.system_time_monotonic_ok = True
            obs.system_time_rollback_count = st.rollback_count
            obs.system_time_max_rollback_ms = st.max_rollback_ms
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            obs.servo_output_raw_received
            and obs.nav_controller_output_received
            and obs.system_time_monotonic_ok
            and obs.ground_landed_state_seen
        ):
            break
        time.sleep(0.1)

    # Phase 2: Checked arming + GUIDED takeoff with FLTMODE_CH 5 held at GUIDED (1500 us).
    rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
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
    arm_obs = FailsafeObservation(marker="pilot_takeover_actuator")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("pta_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    # Wait for IN_AIR hover and stabilized nominal motor PWM below saturation threshold.
    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            so = adapter_a.servo_output_raw()
            fs = adapter_a.fence_status()
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if (
            so is not None
            and max(so.servos[:4]) < PILOT_TAKEOVER_SATURATION_US
            and min(so.servos[:4]) >= 1100
        ):
            obs.nominal_hover_max_motor_us = max(so.servos[:4])
        if obs.in_air_landed_state_seen and obs.nominal_hover_max_motor_us is not None:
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
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        max_servo_saturation_us=PILOT_TAKEOVER_SATURATION_US,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=PILOT_TAKEOVER_REQUIRED_CAPS,
        max_system_time_rollback_ms=0,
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
        # Phase 2A: Baseline GUIDED active follow passes cleanly.
        safe_base, base_frames = _supervised_step(Command(0.0, 0.4, 0.0))
        if (
            not safe_base.clamped
            and not safe_base.kill_latched
            and abs(safe_base.command.forward - 0.4) <= 1e-6
            and bool(base_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in base_frames)
        ):
            obs.baseline_guided_follow_pass = True

        # Phase 2B: Pilot flips RC ch 5 switch (FLTMODE1=LOITER, 1165 us) -> takeover!
        rc.mode_pwm = PILOT_TAKEOVER_PWM_LOITER
        loiter_deadline = time.monotonic() + 8.0
        while time.monotonic() < loiter_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            if ap_now is not None and ap_now.custom_mode == loiter_mode:
                obs.pilot_loiter_mode_adapter = True
            other_msgs: list[object] = []
            for msg in _drain_messages(master):
                if (
                    msg.get_type() == "HEARTBEAT"
                    and _is_autopilot_msg(msg, master.target_system)
                    and int(getattr(msg, "custom_mode", -1)) == loiter_mode
                ):
                    obs.pilot_loiter_mode_gcs = True
                else:
                    other_msgs.append(msg)
            _record_pta_fence_status(
                obs, other_msgs, target_system=master.target_system, fence_status=fs
            )
            if obs.pilot_loiter_mode_adapter and obs.pilot_loiter_mode_gcs:
                break
            time.sleep(0.05)

        # Drive companion follow commands while in pilot LOITER -> supervisor clamps to zero, zero fighting!
        takeover_clamps = 0
        fighting_seen = False
        for _ in range(3):
            s_loit, loit_frames = _supervised_step(Command(0.1, 0.5, 0.0))
            if (
                s_loit.clamped
                and s_loit.command == Command(0.0, 0.0, 0.0)
                and "autopilot_non_guided" in s_loit.reasons
            ):
                takeover_clamps += 1
            if not loit_frames or any(not runner.all_zero(f) for _s, _d, f in loit_frames):
                fighting_seen = True
            time.sleep(0.15)
        obs.pilot_takeover_clamped_zero = takeover_clamps == 3
        obs.pilot_takeover_zero_fighting = not fighting_seen

        # Phase 2C: Pilot flips RC ch 5 switch back to GUIDED (1500 us) -> clean resumption!
        rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
        guided_deadline = time.monotonic() + 8.0
        while time.monotonic() < guided_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if ap_now is not None and ap_now.custom_mode == guided_mode:
                obs.pilot_return_guided_ok = True
                break
            time.sleep(0.05)

        s_resumed, resumed_frames = _supervised_step(Command(0.0, 0.35, 0.0))
        if (
            not s_resumed.clamped
            and not s_resumed.kill_latched
            and abs(s_resumed.command.forward - 0.35) <= 1e-6
            and bool(resumed_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in resumed_frames)
        ):
            obs.post_takeover_follow_resumed = True

        # Phase 3: Motor degradation / actuator saturation via SIM_ENGINE_FAIL 0 + partial SIM_ENGINE_MUL.
        ef_val = runner.set_param(
            "SIM_ENGINE_FAIL", float(PILOT_TAKEOVER_ENGINE_FAIL_MOTOR), PARAM_TYPE_INT8
        )
        obs.sim_engine_fail_set = (
            ef_val is not None and abs(ef_val - PILOT_TAKEOVER_ENGINE_FAIL_MOTOR) <= 0.1
        )
        em_val = runner.set_param(
            "SIM_ENGINE_MUL", PILOT_TAKEOVER_ENGINE_MUL, PARAM_TYPE_REAL32
        )
        obs.sim_engine_mul_set = (
            em_val is not None and abs(em_val - PILOT_TAKEOVER_ENGINE_MUL) <= 0.05
        )
        sat_deadline = time.monotonic() + 10.0
        while time.monotonic() < sat_deadline:
            with runner.lock:
                adapter_a.poll()
                so_now = adapter_a.servo_output_raw()
                fs = adapter_a.fence_status()
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if so_now is not None:
                m1 = so_now.servos[0]
                if obs.saturated_motor1_peak_us is None or m1 > obs.saturated_motor1_peak_us:
                    obs.saturated_motor1_peak_us = m1
                if m1 >= PILOT_TAKEOVER_SATURATION_US:
                    break
            time.sleep(0.05)

        s_sat, sat_frames = _supervised_step(Command(0.1, 0.5, 0.0))
        if (
            s_sat.clamped
            and s_sat.command == Command(0.0, 0.0, 0.0)
            and "servo_output_saturated" in s_sat.reasons
            and bool(sat_frames)
            and all(runner.all_zero(f) for _s, _d, f in sat_frames)
        ):
            obs.servo_saturation_clamped = True
    finally:
        rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
        em_rest = runner.set_param("SIM_ENGINE_MUL", 1.0, PARAM_TYPE_REAL32)
        obs.sim_engine_mul_restored = em_rest is not None and abs(em_rest - 1.0) <= 0.05

    # Wait for motor 1 PWM to settle back below saturation threshold, then resume follow cleanly.
    rec_deadline = time.monotonic() + 10.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            so_now = adapter_a.servo_output_raw()
            fs = adapter_a.fence_status()
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if so_now is not None and max(so_now.servos[:4]) < PILOT_TAKEOVER_SATURATION_US:
            obs.post_recovery_motor1_us = so_now.servos[0]
            break
        time.sleep(0.05)

    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
    if (
        not s_rec.clamped
        and not s_rec.kill_latched
        and abs(s_rec.command.forward - 0.3) <= 1e-6
        and bool(rec_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
    ):
        obs.post_recovery_follow_passed = True

    # Phase 3B: RTL touchdown & persistent auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + PILOT_TAKEOVER_DISARM_LIMIT_S + 15.0
    disarm_hold_until: float | None = None
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap = adapter_a.autopilot_state()
            alt = adapter_a.altitude_m()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
            st = adapter_a.system_time()
            ap_texts = [s.text for s in adapter_a.status_texts()]
        if st is not None:
            obs.system_time_rollback_count = st.rollback_count
            obs.system_time_max_rollback_ms = st.max_rollback_ms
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
        _ingest_pta_rtl_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_pta_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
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
        st_final = adapter_a.system_time()
        if st_final is not None:
            obs.system_time_rollback_count = st_final.rollback_count
            obs.system_time_max_rollback_ms = st_final.max_rollback_ms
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

    # Phase 4: Black-box RecordingTransport -> dumps_capture_json -> loads_capture_envelope ->
    # privacy strip check (keep 36 & 62, drop 148 & 2 & geo) -> exact ReplayTransport audit parity.
    capture_json = dumps_capture_json(
        captured_frames,
        synthetic=True,
        metadata={"scenario": "pilot_takeover_actuator", "profile": report.profile},
    )
    envelope = loads_capture_envelope(capture_json)
    obs.capture_envelope_roundtrip_ok = (
        envelope.frames == captured_frames
        and envelope.synthetic is True
        and envelope.metadata.get("scenario") == "pilot_takeover_actuator"
    )

    filtered = filter_capture_frames_for_strip(captured_frames)
    kept_msgids: set[int] = set()
    for kf in filtered.kept_frames:
        for pkt in iter_wire_packets(kf.data):
            if pkt.msgid is not None:
                kept_msgids.add(pkt.msgid)
    obs.privacy_strip_policy_ok = (
        MSG_SERVO_OUTPUT_RAW in kept_msgids
        and MSG_NAV_CONTROLLER_OUTPUT in kept_msgids
        and MSG_AUTOPILOT_VERSION not in kept_msgids
        and MSG_SYSTEM_TIME not in kept_msgids
        and filtered.stripped_global_position_frames > 0
        and filtered.stripped_unallowlisted_or_malformed_frames > 0
    )

    replay_transport = ReplayTransport(envelope.frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = 1.0
    replay_sup = SafetySupervisor(
        wide_env,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        max_servo_saturation_us=PILOT_TAKEOVER_SATURATION_US,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=PILOT_TAKEOVER_REQUIRED_CAPS,
        max_system_time_rollback_ms=0,
        record_decisions=True,
    )

    replay_peak_m1 = 0
    replay_saw_nav = False
    replay_saw_loiter = False

    def _observe_pta_replay() -> None:
        nonlocal replay_peak_m1, replay_saw_nav, replay_saw_loiter
        so_r = replay_adapter.servo_output_raw()
        if so_r is not None and so_r.servos[0] > replay_peak_m1:
            replay_peak_m1 = so_r.servos[0]
        if replay_adapter.nav_controller_output() is not None:
            replay_saw_nav = True
        ap_r = replay_adapter.autopilot_state()
        if ap_r is not None and ap_r.custom_mode == loiter_mode:
            replay_saw_loiter = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_pta_replay()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_pta_replay()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_pta_replay()

    replay_av = replay_adapter.autopilot_version()
    replay_st = replay_adapter.system_time()
    obs.replay_telemetry_parity_ok = (
        replay_av is not None
        and (replay_av.fw_major, replay_av.fw_minor, replay_av.fw_patch)
        == profile.expected_fw_version
        and replay_av.has_capabilities(PILOT_TAKEOVER_REQUIRED_CAPS)
        and replay_st is not None
        and replay_st.rollback_count == 0
        and replay_saw_nav
        and replay_saw_loiter
        and replay_peak_m1 >= PILOT_TAKEOVER_SATURATION_US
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
    obs.audit_privacy_clean = not (
        (_collect_dict_keys(live_audit) | _collect_dict_keys(replay_audit)) & forbidden_keys
    )
    obs.replay_audit_parity_exact = pilot_takeover_actuator_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )

    if obs.disarm_s is not None:
        report.timing("pta_auto_disarm_s", obs.disarm_s)
    report.metric("pta_nominal_hover_max_motor_us", obs.nominal_hover_max_motor_us)
    report.metric("pta_saturated_motor1_peak_us", obs.saturated_motor1_peak_us)
    report.metric("pta_post_recovery_motor1_us", obs.post_recovery_motor1_us)
    report.metric("pta_replay_peak_m1_us", replay_peak_m1)
    report.metric("pta_captured_frame_count", obs.captured_frame_count)
    report.metric("pta_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("pta_stripped_global_pos_frames", filtered.stripped_global_position_frames)
    report.metric("pta_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("pta_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("pta_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("pta_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("pta_statustexts", obs.statustexts[-25:])
    report.metric("pta_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        with runner.lock:
            av = adapter_a.autopilot_version()
        write_capture_and_audit_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="pilot_takeover_actuator",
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
        "pta_response_complete", evaluate_pilot_takeover_actuator_observation(report, obs)
    )

"""Signing and link-resilience scenarios: `signed_rtl`, `link_recovery`, `gps_land_escalation`, and `impaired_escalation`."""

from __future__ import annotations

import math
import threading
import time

from follow_me.companion import CompanionFix, companion_estimate, offset_estimate
from follow_me.context import Conditions, WeatherReport
from follow_me.controller import Command, Detection
from follow_me.council import Council
from follow_me.fusion import Reading
from follow_me.geo import haversine_m
from follow_me.mode import Mode, ModeMachine
from follow_me.range_only import rssi_to_range, tof_range
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    LinkImpairmentTransport,
    MAVLINK_IFLAG_SIGNED,
    MAV_CMD_DO_SET_MODE,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_REQUEST_MESSAGE,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_EXTENDED_SYS_STATE,
    MSG_HOME_POSITION,
    MSG_SETUP_SIGNING,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MSG_STATUSTEXT,
    MSG_SYS_STATUS,
    MavlinkAdapter,
    MavlinkError,
    MavlinkSigning,
    SYNTHETIC_ALTITUDE_COMPID,
    decode_frame,
    encode_command_long,
    encode_local_position_ned,
    encode_setup_signing,
    encode_statustext,
)
from follow_me.sources import camera_estimate, estimate_to_detection

from ..config import (
    AUTOPILOT_COMPONENT,
    EXTENDED_SYS_STATE_INTERVAL_US,
    FENCE_ALT_MAX_M,
    FENCE_RADIUS_M,
    FENCE_SUPERVISOR_RADIUS_M,
    GPS_LAND_ESC_DISARM_LIMIT_S,
    GPS_LAND_ESC_KEY_A,
    GPS_LAND_ESC_KEY_B,
    GPS_LAND_ESC_MAX_TILT_DEG,
    GPS_LAND_ESC_MIN_MOTION_M,
    HOME_LAT,
    HOME_LON,
    IMPAIRED_ESC_DISARM_LIMIT_S,
    IMPAIRED_ESC_KEY,
    IMPAIRED_ESC_MAX_ATTEMPTS,
    IMPAIRED_ESC_MIN_MOTION_M,
    IMPAIRED_ESC_RETRY_INTERVAL_S,
    LINK_RECOVERY_BATT_CRT_TEST_VOLT,
    LINK_RECOVERY_BATT_LOW_TEST_VOLT,
    LINK_RECOVERY_DISARM_LIMIT_S,
    LINK_RECOVERY_FENCE_RADIUS_M,
    LINK_RECOVERY_IMPAIRED_STALE_AFTER_S,
    LINK_RECOVERY_INBOUND_DROP,
    LINK_RECOVERY_INBOUND_REORDER,
    LINK_RECOVERY_LONG_BLACKOUT_S,
    LINK_RECOVERY_MIN_MOTION_M,
    LINK_RECOVERY_OUTBOUND_DROP,
    LINK_RECOVERY_SHORT_BLACKOUT_S,
    LINK_RECOVERY_SOFTWARE_MIN_VOLT,
    MAV_RESULT_ACCEPTED,
    PARAM_TYPE_INT8,
    PARAM_TYPE_REAL32,
    SIGNED_RTL_ALT_TEST_KEY,
    SIGNED_RTL_CLOSE_CAMERA_GATE_M,
    SIGNED_RTL_DEAD_RECKON_S,
    SIGNED_RTL_DISARM_LIMIT_S,
    SIGNED_RTL_GCS_LINK_ID,
    SIGNED_RTL_LINK_ID,
    SIGNED_RTL_MIN_MOTION_M,
    SIGNED_RTL_RETURN_HOME_S,
    SIGNED_RTL_TEST_KEY,
    TICK_S,
    resolve_profile,
)
from ..helpers import (
    _drain_messages,
    _is_autopilot_msg,
    en_to_latlon,
    fence_status_fields,
    is_battery_critical_text,
    is_battery_low_text,
    is_disarming_text,
    is_ekf_failsafe_text,
    is_fence_breach_text,
    is_fence_cleared_text,
    is_signing_armed_error_text,
)
from ..observations_advanced import (
    GpsLandEscalationObservation,
    ImpairedEscalationObservation,
    LinkRecoveryObservation,
    _ingest_gps_land_esc_messages,
    _ingest_impaired_escalation_messages,
    _ingest_link_recovery_messages,
    evaluate_gps_land_escalation_observation,
    evaluate_impaired_escalation_observation,
    evaluate_link_recovery_observation,
)
from ..observations_core import (
    FailsafeObservation,
    SignedRtlObservation,
    _ingest_signed_rtl_messages,
    evaluate_signed_rtl_observation,
)
from ..runtime import (
    GcsHeartbeat,
    HarnessFailure,
    RcSender,
    Report,
    Runner,
    SelectiveDropTransport,
)


def run_signed_rtl_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Provision MAVLink 2 signing on serial1 and GCS serial0, prove negative crypto checks, multi-sensor follow, and signed RTL."""
    obs = SignedRtlObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("signed_rtl_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("signed_rtl_guided_mode_available", guided_custom_mode is not None)
    report.require("signed_rtl_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

    # Phase 1: Provision MAVLink 2 signing while disarmed (strict allow_unsigned=False on serial1,
    # and matching signed GCS link_id=3 on serial0 so routed GCS heartbeats arrive signed too).
    adapter_signing = MavlinkSigning(
        SIGNED_RTL_TEST_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    orig_master_send = master.mav.send
    try:
        with runner.lock:
            adapter_a.poll()
            init_ts = adapter_a.setup_signing(adapter_signing, send_setup=True)
            transport_signing = adapter_signing.derive_link(SYNTHETIC_ALTITUDE_COMPID)
            transport.set_signing(transport_signing)
            obs.setup_signing_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) >= 1
            )
            obs.signing_active = adapter_a.signing_active
        master_send_lock = threading.RLock()

        def _locked_master_send(*args, **kwargs):
            with master_send_lock:
                return orig_master_send(*args, **kwargs)

        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                SIGNED_RTL_TEST_KEY,
                sign_outgoing=True,
                initial_timestamp=adapter_signing.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()
    report.metric("signed_rtl_initial_timestamp", init_ts)
    report.require("signed_rtl_setup_required", obs.setup_signing_sent and obs.signing_active)

    # Wait for signed telemetry to stream steadily over serial1 and drain any pre-signing transition packets.
    sign_deadline = time.monotonic() + 8.0
    signed_ready = False
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            verified = adapter_a.frames_signed_verified
            fresh = adapter_a.fresh()
            ss_now = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if verified >= 10 and fresh and ss_now is not None and ss_fresh:
            signed_ready = True
            break
        time.sleep(0.05)
    report.require("signed_rtl_stream_established", signed_ready)
    time.sleep(0.3)
    with runner.lock:
        adapter_a.poll()
        sig_errors_base = adapter_a.signature_error_count
        framing_errors_after_setup = adapter_a.framing_error_count
    obs.signature_errors_transition = sig_errors_base
    report.metric("signed_rtl_sig_errors_transition", sig_errors_base)
    report.metric("signed_rtl_framing_errors_after_setup", framing_errors_after_setup)

    # Switch to GUIDED before negative command test so mode stays observable.
    runner.guided()

    # Phase 2: Live negative cryptographic proofs on the signed serial1 link.
    # Capture an already-processed signed (1, 1) autopilot frame from recent_frames.
    with runner.lock:
        adapter_a.poll()
        captured_signed = [
            datagram
            for sysid, compid, _seq, datagram in transport.recent_frames
            if (sysid, compid) == (1, AUTOPILOT_COMPONENT)
            and len(datagram) >= 25
            and (datagram[2] & MAVLINK_IFLAG_SIGNED) != 0
        ]
    report.require("signed_rtl_captured_frame_available", bool(captured_signed))
    sample_signed = captured_signed[0]

    # Negative proof 1: unsigned LOCAL_POSITION_NED is rejected fail-closed without moving pose.
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        unsigned_pos = encode_local_position_ned(
            seq=250,
            time_boot_ms=999999,
            x=99.0,
            y=99.0,
            z=-5.0,
            vx=0.0,
            vy=0.0,
            vz=0.0,
            sysid=1,
            compid=1,
        )
        transport.inject(unsigned_pos)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        pose_after_uns = adapter_a.pose()
    obs.unsigned_rejected = sig_after == sig_before + 1
    obs.unsigned_pose_unchanged = (
        abs(pose_after_uns.north - 99.0) > 10.0 and abs(pose_after_uns.east - 99.0) > 10.0
    )

    # Negative proof 2: tampered MAC with huge future timestamp is rejected WITHOUT poisoning replay window.
    tampered = bytearray(sample_signed)
    tampered[-12:-6] = (0xFFFFFFFFFF00).to_bytes(6, "little")
    tampered[-1] ^= 0x01
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        verified_before_tamper = adapter_a.frames_signed_verified
        transport.inject(bytes(tampered))
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
    obs.tampered_rejected = sig_after == sig_before + 1
    time.sleep(0.5)
    with runner.lock:
        adapter_a.poll()
        verified_after_tamper = adapter_a.frames_signed_verified
        sig_after_wait = adapter_a.signature_error_count
    obs.post_tamper_stream_healthy = (
        verified_after_tamper >= verified_before_tamper + 3 and sig_after_wait == sig_after
    )

    # Negative proof 3: exact replay of previously accepted signed frame is rejected fail-closed
    # on both AltitudeRefreshTransport (blocking replay-to-synthetic-ALTITUDE laundering) and MavlinkAdapter.
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        transport_sig_before = transport.signature_failures
        transport.inject(sample_signed)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        transport_sig_after = transport.signature_failures
    obs.replayed_rejected = (
        sig_after == sig_before + 1 and transport_sig_after == transport_sig_before + 1
    )

    # Negative proof 4: ArduPilot on serial1 rejects raw unsigned COMMAND_LONG(RTL).
    with runner.lock:
        unsigned_rtl = encode_command_long(
            seq=adapter_a._seq,
            command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
            target_system=1,
            target_component=1,
            sysid=1,
            compid=190,
        )
        transport.inner.send(unsigned_rtl)
    uns_cmd_deadline = time.monotonic() + 1.5
    stayed_guided_no_ack = True
    while time.monotonic() < uns_cmd_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_uns = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap_uns = adapter_a.autopilot_state()
        if ack_uns is not None:
            stayed_guided_no_ack = False
        if ap_uns is not None and ap_uns.custom_mode != guided_mode:
            stayed_guided_no_ack = False
        _drain_messages(master)
        time.sleep(0.05)
    obs.autopilot_rejected_unsigned_cmd = stayed_guided_no_ack

    # Phase 3: Checked arming, takeoff, and armed SETUP_SIGNING rejection via signed STATUSTEXT.
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="signed")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("signed_rtl_valid_arm_result", arm_res)
    report.metric("signed_rtl_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("signed_rtl_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    with runner.lock:
        home_pose = adapter_a.pose()
        ss_init = adapter_a.sys_status()
        ss_init_fresh = adapter_a.sys_status_fresh()
    if (
        ss_init is not None
        and ss_init_fresh
        and ss_init.voltage_battery_v is not None
        and ss_init.voltage_battery_v > 0.0
    ):
        obs.adapter_sys_status_seen = True

    # While armed, send signed SETUP_SIGNING with an alternate key -> Copter must reject it via signed STATUSTEXT.
    with runner.lock:
        armed_setup_pkt = encode_setup_signing(
            seq=adapter_a._seq,
            target_system=1,
            target_component=1,
            secret_key=SIGNED_RTL_ALT_TEST_KEY,
            initial_timestamp=adapter_signing.timestamp,
            sysid=1,
            compid=190,
            signing=adapter_signing,
        )
        adapter_a._seq = (adapter_a._seq + 1) % 256
        transport.send(armed_setup_pkt)
        adapter_a.frames_signed_sent += 1
    armed_rej_deadline = time.monotonic() + 4.0
    while time.monotonic() < armed_rej_deadline:
        with runner.lock:
            adapter_a.poll()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_signing_armed_error_text(text) for text in ad_texts):
            obs.armed_setup_signing_rejected_statustext = True
            break
        time.sleep(0.05)

    # Phase 4: Live multi-sensor signed follow (phone_gnss + tag_gnss + BLE/ToF range_only + close_approach_camera_gate).
    council = Council(
        machine=ModeMachine(
            dead_reckon_s=SIGNED_RTL_DEAD_RECKON_S,
            return_home_s=SIGNED_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
        close_approach_camera_gate_m=SIGNED_RTL_CLOSE_CAMERA_GATE_M,
    )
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

    takeoff_heading = home_pose.heading_deg
    hx = math.sin(math.radians(takeoff_heading))
    hy = math.cos(math.radians(takeoff_heading))
    _drain_messages(master)
    last_command: Command | None = None
    follow_no_clamp = True
    follow_no_kill = True

    # Phase 4a: Nominal phone_gnss + tag_gnss + consistent BLE range reading (> 9 m gate) until >= 2 m travel.
    follow_start = time.monotonic()
    follow_deadline = follow_start + 12.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.4 * elapsed
        rider_e = home_pose.east + rider_dist * hx
        rider_n = home_pose.north + rider_dist * hy
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dx_e = rider_e - pose.east
            dx_n = rider_n - pose.north
            true_range = max(0.5, math.hypot(dx_e, dx_n))
            est_phone = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_tag = offset_estimate(dx_e + 0.1, dx_n - 0.1, 1.0, pose.heading_deg)
            ble_rssi = -59.0 - 22.0 * math.log10(true_range)
            ble_reading = rssi_to_range(ble_rssi)
            result = council.tick(
                [
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                Conditions(),
                now=now,
                pose=pose,
                range_readings=[ble_reading],
            )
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
            kill_reason_now = adapter_a.kill_reason()
        record_mode(result.mode.value)
        if result.mode is Mode.TRACKING:
            obs.multisensor_tracking_seen = True
        if (
            result.range_check is not None
            and result.range_check.consistent
            and "companion_ble" in result.range_check.checked_sources
        ):
            obs.consistent_ble_checked = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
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
        if obs.multisensor_tracking_seen and obs.consistent_ble_checked and obs.follow_motion_m >= SIGNED_RTL_MIN_MOTION_M:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    # Phase 4b: Paired counter-factual close-approach camera gate check on live pose
    # (8 m <= 9 m gate, no camera: ungated Council approaches forward > 0, gated Council zeros forward == 0
    # and transmits signed zero-vx setpoint through the live SafetySupervisor).
    ungated_probe = Council(
        speed_scale_mps=adapter_a.hover_speed_mps,
        close_approach_camera_gate_m=None,
    )
    gated_probe = Council(
        speed_scale_mps=adapter_a.hover_speed_mps,
        close_approach_camera_gate_m=SIGNED_RTL_CLOSE_CAMERA_GATE_M,
    )
    ungated_fwd_sample: float | None = None
    gated_fwd_sample: float | None = None
    for _ in range(2):
        with runner.lock:
            mark = len(transport.sent_log)
            now = adapter_a.now()
            pose = adapter_a.pose()
            h_now = math.radians(pose.heading_deg)
            dx_e = 8.0 * math.sin(h_now)
            dx_n = 8.0 * math.cos(h_now)
            est_p = offset_estimate(dx_e, dx_n, 0.5, pose.heading_deg)
            est_t = offset_estimate(dx_e, dx_n, 0.5, pose.heading_deg)
            pair_readings = [
                Reading("phone_gnss", est_p, age_s=0.0),
                Reading("tag_gnss", est_t, age_s=0.0),
            ]
            ungated_res = ungated_probe.tick(pair_readings, Conditions(), now=now, pose=pose)
            gated_res = gated_probe.tick(pair_readings, Conditions(), now=now, pose=pose)
            last_command = gated_res.command
            safe = supervisor.step_adapter(
                adapter_a,
                gated_res.command,
                now=now,
                mode=gated_res.mode,
                request_return_home=gated_res.request_return_home,
            )
            sent_id84 = runner.id84_since(mark, signing=adapter_signing)
        ungated_fwd_sample = ungated_res.command.forward
        gated_fwd_sample = gated_res.command.forward
        if (
            ungated_res.mode is Mode.TRACKING
            and ungated_res.command.forward > 0.0
            and gated_res.mode is Mode.TRACKING
            and gated_res.command.forward == 0.0
            and sent_id84
            and all(fields["vx"] == 0.0 for _s, _d, fields in sent_id84)
        ):
            obs.close_approach_camera_gate_blocked = True
        if safe.clamped or safe.kill_latched:
            follow_no_clamp = False
        check_adapter_fence()
        time.sleep(TICK_S)
    report.metric(
        "signed_rtl_close_gate_ungated_forward",
        None if ungated_fwd_sample is None else round(ungated_fwd_sample, 4),
    )
    report.metric(
        "signed_rtl_close_gate_gated_forward",
        None if gated_fwd_sample is None else round(gated_fwd_sample, 4),
    )

    # Phase 4c: Range-only ToF inconsistency (1.2 m ToF vs 12 m GNSS -> variance inflated -> DEGRADED).
    for _ in range(2):
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            h_now = math.radians(pose.heading_deg)
            dx_e = 12.0 * math.sin(h_now)
            dx_n = 12.0 * math.cos(h_now)
            est_p = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_t = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            bad_tof = tof_range(1.2, sigma_m=0.15)
            if bad_tof is None:
                raise HarnessFailure("tof_range(1.2) returned None")
            result = council.tick(
                [Reading("phone_gnss", est_p, age_s=0.0), Reading("tag_gnss", est_t, age_s=0.0)],
                Conditions(),
                now=now,
                pose=pose,
                range_readings=[bad_tof],
            )
            last_command = result.command
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
        record_mode(result.mode.value)
        if (
            result.mode is Mode.DEGRADED
            and result.range_check is not None
            and not result.range_check.consistent
            and result.range_check.variance_scale > 1.0
        ):
            obs.range_inconsistency_degraded = True
        if safe.clamped or safe.kill_latched:
            follow_no_clamp = False
        check_adapter_fence()
        time.sleep(TICK_S)

    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    report.metric("signed_rtl_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("signed_rtl_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Phase 5: Sensor dropout -> DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED -> signed RTL -> disarm.
    _drain_messages(master)
    t_rtl_req: float | None = None
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    phase5_rtl_cmd_long_count = 0
    phase5_rtl_cmd_long_all_signed = True
    live_non_guided_seen = False
    probe_non_guided_ok = False
    dropout_deadline = time.monotonic() + SIGNED_RTL_RETURN_HOME_S + SIGNED_RTL_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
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
            ad_texts_now = [entry.text for entry in adapter_a.status_texts()]

        record_mode(result.mode.value)
        if result.mode is Mode.RETURN_HOME_REQUESTED:
            if t_rtl_req is None:
                t_rtl_req = time.monotonic()
            if rtl_latched_now:
                obs.supervisor_rtl_latched = True

        if safe.kill_latched:
            obs.supervisor_kill = True

        for _stamp, datagram in runner.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram, signing=adapter_signing, commit_signature=False)
            except MavlinkError:
                continue
            if (
                frame.msgid == MSG_COMMAND_LONG
                and int(frame.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH
            ):
                phase5_rtl_cmd_long_count += 1
                if not frame.signed:
                    phase5_rtl_cmd_long_all_signed = False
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
            if any(is_disarming_text(text) for text in ad_texts_now):
                obs.adapter_disarm_statustext = True

            _ingest_signed_rtl_messages(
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
                            probe_frames = runner.id84_since(probe_mark, signing=adapter_signing)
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
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_disarming_text(text) for text in obs.adapter_statustexts):
            obs.adapter_disarm_statustext = True
        obs.signed_frames_verified = adapter_a.frames_signed_verified
        obs.signed_frames_sent = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_base
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_after_setup
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        command_ack_count_s1 = transport.inbound_msg_counts.get(MSG_COMMAND_ACK, 0)
        command_long_count_out = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
        statustext_count_s1 = transport.inbound_msg_counts.get(MSG_STATUSTEXT, 0)
        seq_gap_events = adapter_a.seq_gap_events
        seq_gap_frames = adapter_a.seq_gap_frames
    obs.command_long_rtl_count = (
        0
        if phase5_rtl_cmd_long_count == 0
        else (
            command_long_count_out
            if command_long_count_out != phase5_rtl_cmd_long_count
            else phase5_rtl_cmd_long_count
        )
    )
    obs.command_long_rtl_signed = (
        phase5_rtl_cmd_long_count == 1 and phase5_rtl_cmd_long_all_signed
    )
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
        report.timing("signed_rtl_command_ack_s", obs.command_ack_s)
    if obs.rtl_response_s is not None:
        report.timing("signed_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("signed_rtl_auto_disarm_s", obs.disarm_time_s)
    report.metric("signed_rtl_escalation_order", obs.escalation_order)
    report.metric("signed_rtl_frames_verified", obs.signed_frames_verified)
    report.metric("signed_rtl_frames_sent", obs.signed_frames_sent)
    report.metric("signed_rtl_signature_errors_delta", obs.signature_errors_delta)
    report.metric("signed_rtl_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("signed_rtl_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("signed_rtl_seq_gap_events", seq_gap_events)
    report.metric("signed_rtl_seq_gap_frames", seq_gap_frames)
    report.metric(
        "signed_rtl_command_ack",
        {
            "command": obs.command_ack_command,
            "result": obs.command_ack_result,
            "target_system": obs.command_ack_target_system,
            "target_component": obs.command_ack_target_component,
        },
    )
    report.metric("signed_rtl_command_ack_count_s1", command_ack_count_s1)
    report.metric("signed_rtl_command_long_count_out", command_long_count_out)
    report.metric("signed_rtl_sys_status_count_s1", sys_status_count_s1)
    report.metric("signed_rtl_statustext_count_s1", statustext_count_s1)
    report.metric(
        "signed_rtl_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("signed_rtl_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("signed_rtl_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "signed_rtl_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("signed_rtl_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("signed_rtl_post_rtl_nonzero_setpoints", obs.post_rtl_nonzero_setpoints)
    report.metric("signed_rtl_statustexts", obs.statustexts[:30])
    report.metric("signed_rtl_adapter_statustexts", obs.adapter_statustexts[:30])
    report.metric("signed_rtl_last_custom_mode", obs.last_custom_mode)
    report.metric("signed_rtl_armed_final_gcs", obs.armed_last)
    report.metric(
        "signed_rtl_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.require(
        "signed_rtl_response_complete", evaluate_signed_rtl_observation(report, obs)
    )


def run_link_recovery_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    impaired: LinkImpairmentTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove signed RF impairment, BRAKE fence + GUIDED recovery, 2-tier battery RTL->LAND, and RF blackout staleness."""
    active_profile = resolve_profile(report.profile)
    obs = LinkRecoveryObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("link_recovery_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    brake_cm = mapping.get("BRAKE")
    rtl_cm = mapping.get("RTL")
    land_cm = mapping.get("LAND")
    report.require(
        "link_recovery_modes_available",
        all(m is not None for m in (guided_cm, brake_cm, rtl_cm, land_cm)),
    )
    guided_mode = int(guided_cm)
    brake_mode = int(brake_cm)
    rtl_mode = int(rtl_cm)
    land_mode = int(land_cm)

    # Phase 1: Provision MAVLink 2 SHA-256-48 signing on serial1 and GCS serial0, request EXTENDED_SYS_STATE, arm, takeoff.
    adapter_signing = MavlinkSigning(
        SIGNED_RTL_TEST_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    orig_master_send = master.mav.send
    try:
        with runner.lock:
            adapter_a.poll()
            init_ts = adapter_a.setup_signing(adapter_signing, send_setup=True)
            transport_signing = adapter_signing.derive_link(SYNTHETIC_ALTITUDE_COMPID)
            transport.set_signing(transport_signing)
            obs.setup_signing_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) >= 1
            )
            obs.signing_active = adapter_a.signing_active
        master_send_lock = threading.RLock()

        def _locked_master_send(*args, **kwargs):
            with master_send_lock:
                return orig_master_send(*args, **kwargs)

        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                SIGNED_RTL_TEST_KEY,
                sign_outgoing=True,
                initial_timestamp=adapter_signing.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()
    report.metric("link_recovery_initial_timestamp", init_ts)
    report.require("link_recovery_setup_required", obs.setup_signing_sent and obs.signing_active)

    sign_deadline = time.monotonic() + 8.0
    signed_ready = False
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            if (
                adapter_a.frames_signed_verified >= 10
                and adapter_a.fresh()
                and adapter_a.sys_status() is not None
                and adapter_a.sys_status_fresh()
            ):
                signed_ready = True
                break
        time.sleep(0.05)
    report.require("link_recovery_signed_stream_ready", signed_ready)

    with runner.lock:
        t_ext_cmd_adapter = adapter_a.now()
        adapter_a.request_message_interval(
            MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US
        )
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack is not None
            and ack.command == MAV_CMD_SET_MESSAGE_INTERVAL
            and ack.result == MAV_RESULT_ACCEPTED
            and ack.target_system in (0, 1)
            and ack.target_component in (0, 190)
            and ack.updated_s >= t_ext_cmd_adapter
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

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
    arm_obs = FailsafeObservation(marker="link_recovery")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("link_recovery_valid_arm_result", arm_res)
    report.require("link_recovery_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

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

    with runner.lock:
        home_pose = adapter_a.pose()
        framing_errors_after_setup = adapter_a.framing_error_count
        sig_errors_after_setup = adapter_a.signature_error_count
        seq_gap_events_before = adapter_a.seq_gap_events
        seq_gap_frames_before = adapter_a.seq_gap_frames

    def _align_heartbeat_edge() -> None:
        with runner.lock:
            ap0 = adapter_a.autopilot_state()
            prev_hb_s = None if ap0 is None else ap0.updated_s
        hb_deadline = time.monotonic() + 2.0
        while time.monotonic() < hb_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_cur = adapter_a.autopilot_state()
            if ap_cur is not None and (prev_hb_s is None or ap_cur.updated_s > prev_hb_s):
                break
            time.sleep(0.02)

    # Phase 2: Live signed follow under synthetic RF drop + reorder + short 0.7 s burst fade.
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))
    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=LINK_RECOVERY_FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    _align_heartbeat_edge()
    orig_stale_after_s = adapter_a.stale_after_s
    report.metric("link_recovery_impaired_stale_after_s", LINK_RECOVERY_IMPAIRED_STALE_AFTER_S)
    with runner.lock:
        adapter_a.stale_after_s = LINK_RECOVERY_IMPAIRED_STALE_AFTER_S
    impaired.set_impairment(
        inbound_drop_rate=LINK_RECOVERY_INBOUND_DROP,
        outbound_drop_rate=LINK_RECOVERY_OUTBOUND_DROP,
        inbound_reorder_rate=LINK_RECOVERY_INBOUND_REORDER,
    )
    try:
        p2_start = time.monotonic()
        p2_deadline = p2_start + 15.0
        next_t = p2_start
        while time.monotonic() < p2_deadline:
            rider_e = home_pose.east + 11.5 * hx
            rider_n = home_pose.north + 11.5 * hy
            with runner.lock:
                now = adapter_a.now()
                pose = adapter_a.pose()
                est = offset_estimate(
                    rider_e - pose.east, rider_n - pose.north, 0.6, pose.heading_deg
                )
                result = council.tick(
                    [Reading("phone_gnss", est, age_s=0.0)], Conditions(), now=now, pose=pose
                )
                safe = supervisor.step_adapter(adapter_a, result.command, now=now, mode=result.mode)
                pose_after = adapter_a.pose()
                kill_now = adapter_a.kill_reason()
                fresh_now = adapter_a.fresh()
                sig_delta = adapter_a.signature_error_count - sig_errors_after_setup
                in_drop = impaired.inbound_dropped
                out_drop = impaired.outbound_dropped
                in_reord = impaired.inbound_reordered
                gap_ev = adapter_a.seq_gap_events - seq_gap_events_before
                gap_fr = adapter_a.seq_gap_frames - seq_gap_frames_before
            obs.impaired_follow_motion_m = max(
                obs.impaired_follow_motion_m,
                math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
            )
            if safe.kill_latched or kill_now is not None:
                obs.impaired_follow_no_kill = False
            obs.impaired_follow_fresh = fresh_now
            _drain_messages(master)
            if (
                obs.impaired_follow_motion_m >= LINK_RECOVERY_MIN_MOTION_M
                and in_drop >= 5
                and out_drop >= 1
                and in_reord >= 1
                and gap_ev > 0
                and gap_fr > 0
                and sig_delta >= 1
            ):
                break
            next_t += TICK_S
            time.sleep(max(0.0, next_t - time.monotonic()))

        with runner.lock:
            obs.impaired_inbound_dropped = impaired.inbound_dropped
            obs.impaired_outbound_dropped = impaired.outbound_dropped
            obs.impaired_inbound_reordered = impaired.inbound_reordered
            obs.impaired_seq_gap_events = adapter_a.seq_gap_events - seq_gap_events_before
            obs.impaired_seq_gap_frames = adapter_a.seq_gap_frames - seq_gap_frames_before
            obs.impaired_reordered_sig_errors = adapter_a.signature_error_count - sig_errors_after_setup
            obs.impaired_follow_fresh = adapter_a.fresh()
    finally:
        impaired.set_impairment(
            inbound_drop_rate=0.0, outbound_drop_rate=0.0, inbound_reorder_rate=0.0
        )
        _align_heartbeat_edge()
        with runner.lock:
            adapter_a.stale_after_s = orig_stale_after_s

    # Short 0.7 s RF burst blackout (< restored stale_after_s=2.0 s) must NOT falsely latch stale kill.
    with runner.lock:
        short_bo_before = impaired.inbound_blackout_dropped
    impaired.start_blackout(LINK_RECOVERY_SHORT_BLACKOUT_S, drop_outbound=False)
    short_ok = True
    short_end = time.monotonic() + LINK_RECOVERY_SHORT_BLACKOUT_S + 0.8
    while time.monotonic() < short_end:
        with runner.lock:
            safe_s = supervisor.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
            if not adapter_a.fresh() or adapter_a.kill_reason() is not None or safe_s.kill_latched:
                short_ok = False
        _drain_messages(master)
        time.sleep(0.1)
    with runner.lock:
        obs.short_blackout_dropped = impaired.inbound_blackout_dropped - short_bo_before
        adapter_a.hover_speed_mps = 3.0
    obs.short_blackout_no_false_stale = short_ok

    # Phase 3: Circle fence breach with FENCE_ACTION=4 (BRAKE) -> non-GUIDED suppression -> signed request_mode(GUIDED) -> clear breach.
    wide_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        )
    )
    _drain_messages(master)
    brake_deadline = time.monotonic() + 25.0
    while time.monotonic() < brake_deadline:
        with runner.lock:
            wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if fs is not None and fs.breach_status != 0:
            obs.brake_breach_status_seen = True
            obs.brake_breach_type = fs.breach_type
        if ap_now is not None and ap_now.custom_mode == brake_mode:
            obs.brake_mode_adapter = True
        if any(is_fence_breach_text(t) for t in ad_texts):
            obs.brake_statustext_adapter = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="brake",
        )
        if (
            obs.brake_breach_status_seen
            and obs.brake_mode_gcs
            and obs.brake_mode_adapter
            and obs.brake_statustext_gcs
            and obs.brake_statustext_adapter
        ):
            break
        time.sleep(TICK_S)

    # Probe opt-in suppress_non_guided while autopilot is in BRAKE (17).
    probe_brake_sup = SafetySupervisor(
        wide_sup.envelope, suppress_non_guided=True, guided_custom_mode=guided_mode
    )
    with runner.lock:
        probe_mark = len(transport.sent_log)
        probe_safe = probe_brake_sup.step_adapter(
            adapter_a, Command(0.2, 0.8, 0.0), now=adapter_a.now()
        )
        probe_frames = runner.id84_since(probe_mark, signing=adapter_signing)
    obs.brake_non_guided_suppressed = (
        probe_safe.clamped
        and probe_safe.command == Command(0.0, 0.0, 0.0)
        and "autopilot_non_guided" in probe_safe.reasons
        and bool(probe_frames)
        and all(runner.all_zero(fields) for _s, _d, fields in probe_frames)
    )

    # Controlled original-mode recovery: BRAKE (17) -> GUIDED (4) via signed adapter.request_mode(4).
    t_rec_cmd = time.monotonic()
    with runner.lock:
        t_rec_cmd_adapter = adapter_a.now()
        adapter_a.request_mode(guided_mode)
    rec_deadline = time.monotonic() + 20.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_mode = adapter_a.last_command_ack(command=MAV_CMD_DO_SET_MODE)
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if (
            ack_mode is not None
            and ack_mode.command == MAV_CMD_DO_SET_MODE
            and ack_mode.result == MAV_RESULT_ACCEPTED
            and ack_mode.target_system in (0, 1)
            and ack_mode.target_component in (0, 190)
            and ack_mode.updated_s >= t_rec_cmd_adapter
            and obs.recovery_mode_ack_s is None
        ):
            obs.recovery_mode_ack_accepted = True
            obs.recovery_mode_ack_s = time.monotonic() - t_rec_cmd
        if ap_now is not None and ap_now.custom_mode == guided_mode:
            obs.recovery_guided_adapter = True
        if obs.recovery_guided_adapter:
            with runner.lock:
                wide_sup.step_adapter(adapter_a, Command(0.0, -1.0, 0.0), now=adapter_a.now())
                pose_rec = adapter_a.pose()
                fs = adapter_a.fence_status()
                ad_texts = [entry.text for entry in adapter_a.status_texts()]
            dist_rec = math.hypot(pose_rec.east - home_pose.east, pose_rec.north - home_pose.north)
            if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and dist_rec < LINK_RECOVERY_FENCE_RADIUS_M - 1.0:
                obs.recovery_breach_cleared = True
                obs.recovery_final_inside_radius = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="recover",
        )
        if any(is_fence_cleared_text(t) for t in ad_texts):
            obs.recovery_statustext_cleared = True
        if (
            obs.recovery_mode_ack_accepted
            and obs.recovery_guided_gcs
            and obs.recovery_guided_adapter
            and obs.recovery_breach_cleared
            and (
                not active_profile.fence_clear_statustext
                or obs.recovery_statustext_cleared
            )
        ):
            break
        time.sleep(TICK_S)

    # Phase 3b: Live signed MavlinkAdapter.request_land() wire acceptance (COMMAND_LONG NAV_LAND=21
    # -> signed serial1 COMMAND_ACK(21, 0, target=1/190) -> LAND mode 9 -> restore GUIDED before Phase 4).
    _drain_messages(master)
    t_land_cmd = time.monotonic()
    with runner.lock:
        t_land_cmd_adapter = adapter_a.now()
        adapter_a.request_land()
    land_probe_deadline = t_land_cmd + 6.0
    while time.monotonic() < land_probe_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
        if (
            ack_land is not None
            and ack_land.command == MAV_CMD_NAV_LAND
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_land_cmd_adapter
            and obs.signed_land_ack_s is None
        ):
            obs.signed_land_ack_accepted = True
            obs.signed_land_ack_s = time.monotonic() - t_land_cmd
        if ap_now is not None and ap_now.custom_mode == land_mode:
            obs.signed_land_mode_adapter = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="signed_land",
        )
        if (
            obs.signed_land_ack_accepted
            and obs.signed_land_mode_gcs
            and obs.signed_land_mode_adapter
        ):
            break
        time.sleep(0.05)

    # Restore GUIDED and ensure >= 4.5 m altitude before two-tier battery Phase 4.
    with runner.lock:
        adapter_a.request_mode(guided_mode)
    restore_deadline = time.monotonic() + 6.0
    while time.monotonic() < restore_deadline:
        with runner.lock:
            adapter_a.poll()
            ap_now = adapter_a.autopilot_state()
        _drain_messages(master)
        if ap_now is not None and ap_now.custom_mode == guided_mode:
            break
        time.sleep(0.05)
    climb_deadline = time.monotonic() + 4.0
    while time.monotonic() < climb_deadline:
        with runner.lock:
            alt_cur = adapter_a.altitude_m()
            if alt_cur >= 4.7:
                wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
                break
            wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.8), now=adapter_a.now())
        _drain_messages(master)
        time.sleep(TICK_S)

    with runner.lock:
        wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
        obs.altitude_before_batt_m = adapter_a.altitude_m()

    # Phase 4: Two-tier battery failsafe: LOW (10.4 V -> RTL 6 + software min_battery_voltage_v gate),
    # then CRITICAL (9.6 V -> LAND 9 -> EXTENDED_SYS_STATE touchdown & persistent auto-disarm).
    _drain_messages(master)
    t_batt_low = time.monotonic()
    low_val = runner.set_param("SIM_BATT_VOLTAGE", LINK_RECOVERY_BATT_LOW_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_low_set = low_val is not None and abs(low_val - LINK_RECOVERY_BATT_LOW_TEST_VOLT) <= 0.05
    report.require("link_recovery_sim_batt_low_required", obs.sim_batt_low_set, str(low_val))

    batt_low_deadline = t_batt_low + 10.0
    while time.monotonic() < batt_low_deadline:
        with runner.lock:
            adapter_a.poll()
            ss = adapter_a.sys_status()
            ap_now = adapter_a.autopilot_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if ss is not None and ss.voltage_battery_v is not None and ss.voltage_battery_v <= LINK_RECOVERY_BATT_LOW_TEST_VOLT + 0.15:
            obs.adapter_low_voltage_seen = True
            if not obs.software_battery_gate_clamped:
                batt_probe_sup = SafetySupervisor(
                    wide_sup.envelope, min_battery_voltage_v=LINK_RECOVERY_SOFTWARE_MIN_VOLT
                )
                with runner.lock:
                    b_mark = len(transport.sent_log)
                    b_safe = batt_probe_sup.step_adapter(
                        adapter_a, Command(0.2, 0.6, 0.0), now=adapter_a.now()
                    )
                    b_frames = runner.id84_since(b_mark, signing=adapter_signing)
                if (
                    b_safe.clamped
                    and b_safe.command == Command(0.0, 0.0, 0.0)
                    and "battery_low" in b_safe.reasons
                    and bool(b_frames)
                    and all(runner.all_zero(fields) for _s, _d, fields in b_frames)
                ):
                    obs.software_battery_gate_clamped = True
        if ap_now is not None and ap_now.custom_mode == rtl_mode:
            obs.batt_low_rtl_adapter = True
        if any(is_battery_low_text(t) for t in ad_texts):
            obs.batt_low_statustext_seen = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="batt_low",
            t0=t_batt_low,
        )
        if (
            obs.adapter_low_voltage_seen
            and obs.software_battery_gate_clamped
            and obs.batt_low_rtl_gcs
            and obs.batt_low_rtl_adapter
            and obs.batt_low_statustext_seen
        ):
            break
        time.sleep(0.05)

    t_batt_crt = time.monotonic()
    crt_val = runner.set_param("SIM_BATT_VOLTAGE", LINK_RECOVERY_BATT_CRT_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_crt_set = crt_val is not None and abs(crt_val - LINK_RECOVERY_BATT_CRT_TEST_VOLT) <= 0.05
    report.require("link_recovery_sim_batt_crt_required", obs.sim_batt_crt_set, str(crt_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    batt_crt_deadline = t_batt_crt + LINK_RECOVERY_DISARM_LIMIT_S + 10.0
    while time.monotonic() < batt_crt_deadline:
        with runner.lock:
            adapter_a.poll()
            alt_now = adapter_a.altitude_m()
            ap_now = adapter_a.autopilot_state()
            ext_now = adapter_a.extended_sys_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_battery_critical_text(t) for t in ad_texts):
            obs.batt_crt_statustext_seen = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts):
            obs.ekf_failsafe_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.batt_crt_land_adapter = True
            elif obs.batt_crt_land_adapter:
                adapter_land_exited = True
            if obs.batt_crt_land_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="batt_crt",
            t0=t_batt_crt,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(0.05)

    # Phase 5: Transport-layer long RF blackout (2.6 s > stale_after_s=2.0 s) without SIGSTOP.
    blackout_sup = SafetySupervisor(wide_sup.envelope)
    _align_heartbeat_edge()
    t_long_bo = time.monotonic()
    impaired.start_blackout(LINK_RECOVERY_LONG_BLACKOUT_S, drop_outbound=False)
    stale_mark: int | None = None
    stale_deadline = t_long_bo + 4.0
    while time.monotonic() < stale_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
            safe_bo = blackout_sup.step_adapter(
                adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now()
            )
            fresh_bo = adapter_a.fresh()
            reason_bo = adapter_a.kill_reason()
            sent_bo = runner.id84_since(mark, signing=adapter_signing)
        if (
            not fresh_bo
            and safe_bo.kill_latched
            and sent_bo
            and all(runner.all_zero(f) for _s, _d, f in sent_bo)
        ):
            obs.long_blackout_stale_s = time.monotonic() - t_long_bo
            obs.long_blackout_fresh_false = True
            obs.long_blackout_kill_reason = reason_bo
            obs.long_blackout_supervisor_reason = (
                safe_bo.reasons[0] if safe_bo.reasons else None
            )
            stale_mark = mark
            break
        time.sleep(TICK_S)

    rec_bo_deadline = t_long_bo + LINK_RECOVERY_LONG_BLACKOUT_S + 6.0
    while time.monotonic() < rec_bo_deadline:
        with runner.lock:
            blackout_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            if adapter_a.fresh() and adapter_a.kill_reason() is None:
                # One extra tick after recovery to prove latched supervisor still emits zero.
                blackout_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
                obs.long_blackout_recovered_fresh = True
                break
        time.sleep(TICK_S)
    with runner.lock:
        stale_frames = [] if stale_mark is None else runner.id84_since(stale_mark, signing=adapter_signing)
        obs.long_blackout_zero_setpoints = bool(stale_frames) and all(
            runner.all_zero(f) for _s, _d, f in stale_frames
        )
        obs.long_blackout_supervisor_stays_latched = blackout_sup.kill_latched
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.signed_frames_verified = adapter_a.frames_signed_verified
        obs.signed_frames_sent = adapter_a.frames_signed_sent
        obs.adapter_framing_errors_delta = (
            adapter_a.framing_error_count - framing_errors_after_setup
        )
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        total_blackout_dropped = impaired.inbound_blackout_dropped
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.batt_crt_land_stays_land = (
        obs.batt_crt_land_gcs and obs.batt_crt_land_stays_land and not obs.batt_crt_land_exited
    )
    obs.batt_crt_land_gcs = obs.batt_crt_land_gcs and obs.batt_crt_land_stays_land
    obs.batt_crt_land_adapter = (
        obs.batt_crt_land_adapter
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

    if obs.recovery_mode_ack_s is not None:
        report.timing("link_recovery_mode_ack_s", obs.recovery_mode_ack_s)
    if obs.signed_land_ack_s is not None:
        report.timing("link_recovery_signed_land_ack_s", obs.signed_land_ack_s)
    if obs.batt_low_response_s is not None:
        report.timing("link_recovery_batt_low_rtl_s", obs.batt_low_response_s)
    if obs.batt_crt_response_s is not None:
        report.timing("link_recovery_batt_crt_land_s", obs.batt_crt_response_s)
    if obs.disarm_time_s is not None:
        report.timing("link_recovery_auto_disarm_s", obs.disarm_time_s)
    if obs.long_blackout_stale_s is not None:
        report.timing("link_recovery_long_blackout_stale_s", obs.long_blackout_stale_s)
    report.metric("link_recovery_impaired_follow_motion_m", round(obs.impaired_follow_motion_m, 3))
    report.metric(
        "link_recovery_impairment_stats",
        {
            "inbound_dropped": obs.impaired_inbound_dropped,
            "outbound_dropped": obs.impaired_outbound_dropped,
            "inbound_reordered": obs.impaired_inbound_reordered,
            "seq_gap_events": obs.impaired_seq_gap_events,
            "seq_gap_frames": obs.impaired_seq_gap_frames,
            "reordered_sig_errors": obs.impaired_reordered_sig_errors,
            "short_blackout_dropped": obs.short_blackout_dropped,
            "total_blackout_dropped": total_blackout_dropped,
        },
    )
    report.metric("link_recovery_frames_verified", obs.signed_frames_verified)
    report.metric("link_recovery_frames_sent", obs.signed_frames_sent)
    report.metric("link_recovery_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("link_recovery_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("link_recovery_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("link_recovery_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("link_recovery_statustexts", obs.statustexts[-30:])
    report.metric("link_recovery_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "link_recovery_response_complete",
        evaluate_link_recovery_observation(
            report,
            obs,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def run_gps_land_escalation_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove disarmed key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation & RC-kill priority."""
    obs = GpsLandEscalationObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("gps_land_esc_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    land_cm = mapping.get("LAND")
    report.require("gps_land_esc_modes_available", guided_cm is not None and land_cm is not None)
    guided_mode = int(guided_cm)
    land_mode = int(land_cm)

    # Phase 1: Provision key_a, verify stream, then rotate disarmed to key_b and revoke key_a.
    sig_a = MavlinkSigning(
        GPS_LAND_ESC_KEY_A,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    master_send_lock = threading.RLock()
    orig_master_send = master.mav.send

    def _locked_master_send(*args, **kwargs):
        with master_send_lock:
            return orig_master_send(*args, **kwargs)

    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            adapter_a.setup_signing(sig_a, send_setup=True)
            transport.set_signing(sig_a.derive_link(SYNTHETIC_ALTITUDE_COMPID))
        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                GPS_LAND_ESC_KEY_A,
                sign_outgoing=True,
                initial_timestamp=sig_a.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    ka_deadline = time.monotonic() + 6.0
    while time.monotonic() < ka_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.key_a_verified_frames = adapter_a.frames_signed_verified
        if obs.key_a_verified_frames >= 5:
            break
        time.sleep(0.05)
    report.require("gps_land_esc_key_a_ready", obs.key_a_verified_frames >= 5, obs.key_a_verified_frames)

    # Rotate disarmed from key_a -> key_b (SETUP_SIGNING(key_b) is signed under prior key_a).
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    rot_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            verified_before_rot = adapter_a.frames_signed_verified
            setup_count_before = transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0)
            sig_b = MavlinkSigning(
                GPS_LAND_ESC_KEY_B,
                link_id=SIGNED_RTL_LINK_ID,
                initial_timestamp=sig_a.timestamp + 100,
                allow_unsigned=False,
                sign_outgoing=True,
            )
            adapter_a.setup_signing(sig_b, send_setup=True)
            obs.key_b_rotation_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) > setup_count_before
            )
            transport.set_signing(sig_b.derive_link(SYNTHETIC_ALTITUDE_COMPID))
        with master_send_lock:
            master.setup_signing(
                GPS_LAND_ESC_KEY_B,
                sign_outgoing=True,
                initial_timestamp=sig_b.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        rot_ok = True
    finally:
        if rot_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    kb_deadline = time.monotonic() + 8.0
    while time.monotonic() < kb_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.key_b_verified_frames = adapter_a.frames_signed_verified - verified_before_rot
            ready_b = obs.key_b_verified_frames >= 10 and adapter_a.fresh()
        if ready_b:
            break
        time.sleep(0.05)
    report.require("gps_land_esc_key_b_ready", obs.key_b_verified_frames >= 10, obs.key_b_verified_frames)

    with runner.lock:
        sig_errors_after_rot = adapter_a.signature_error_count
    obs.signature_errors_transition = sig_errors_after_rot

    # Negative Proof 1: Retired key_a inbound frame rejected by both transport and adapter without moving pose.
    retired_signer_in = sig_a.derive_link(1, initial_timestamp=sig_b.timestamp + 100)
    retired_pos_pkt = encode_local_position_ned(
        seq=240,
        time_boot_ms=999999,
        x=99.0,
        y=99.0,
        z=-5.0,
        vx=0.0,
        vy=0.0,
        vz=0.0,
        sysid=1,
        compid=1,
        signing=retired_signer_in,
    )
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        transport_sig_before = transport.signature_failures
        transport.inject(retired_pos_pkt)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        transport_sig_after = transport.signature_failures
        pose_after_ret = adapter_a.pose()
    obs.retired_key_a_inbound_rejected = (
        sig_after == sig_before + 1 and transport_sig_after == transport_sig_before + 1
    )
    obs.retired_key_a_pose_unchanged = (
        abs(pose_after_ret.north - 99.0) > 10.0 and abs(pose_after_ret.east - 99.0) > 10.0
    )

    # Negative Proof 2: Retired key_a COMMAND_LONG(REQUEST_MESSAGE, HOME_POSITION) rejected by Copter.
    retired_signer_out = sig_a.derive_link(SIGNED_RTL_LINK_ID, initial_timestamp=sig_b.timestamp + 200)
    with runner.lock:
        t_ret_cmd = adapter_a.now()
        retired_req_pkt = encode_command_long(
            seq=241,
            command=MAV_CMD_REQUEST_MESSAGE,
            target_system=1,
            target_component=1,
            param1=float(MSG_HOME_POSITION),
            sysid=1,
            compid=190,
            signing=retired_signer_out,
        )
        transport.inner.send(retired_req_pkt)
    ret_cmd_deadline = time.monotonic() + 1.5
    no_ret_ack = True
    while time.monotonic() < ret_cmd_deadline:
        with runner.lock:
            adapter_a.poll()
            ret_ack = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            if ret_ack is not None and ret_ack.updated_s >= t_ret_cmd:
                no_ret_ack = False
        _drain_messages(master)
        time.sleep(0.05)
    obs.retired_key_a_cmd_rejected_by_autopilot = no_ret_ack

    # Positive Proof: Active key_b request_message(HOME_POSITION) returns signed ACK + signed HOME_POSITION.
    with runner.lock:
        t_home_cmd = adapter_a.now()
        adapter_a.request_message(MSG_HOME_POSITION)
    home_deadline = time.monotonic() + 6.0
    while time.monotonic() < home_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_h = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            hp = adapter_a.home_position()
            hp_fresh = adapter_a.home_position_fresh()
        if (
            ack_h is not None
            and ack_h.result == MAV_RESULT_ACCEPTED
            and ack_h.target_system in (0, 1)
            and ack_h.target_component in (0, 190)
            and ack_h.updated_s >= t_home_cmd
        ):
            obs.signed_home_ack_accepted = True
        if hp is not None and hp_fresh and hp.updated_s >= t_home_cmd:
            dist_h = haversine_m(hp.lat_deg, hp.lon_deg, HOME_LAT, HOME_LON)
            obs.signed_home_distance_m = round(dist_h, 3)
            if dist_h <= 2.0:
                obs.signed_home_position_aligned = True
        if obs.signed_home_ack_accepted and obs.signed_home_position_aligned:
            break
        time.sleep(0.05)

    # Request signed EXTENDED_SYS_STATE, arm with checks, and take off.
    with runner.lock:
        t_ext_cmd = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_cmd
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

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
    arm_obs = FailsafeObservation(marker="gps_land_esc")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("gps_land_esc_valid_arm_result", arm_res)
    report.require("gps_land_esc_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
    runner.takeoff()

    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
            att = adapter_a.attitude()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen and obs.attitude_state_seen:
            break
        time.sleep(0.05)

    # Phase 2: Camera-in-the-loop + WeatherReport attention + bystander outlier rejection live signed follow.
    with runner.lock:
        home_pose = adapter_a.pose()
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))
    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        max_tilt_deg=GPS_LAND_ESC_MAX_TILT_DEG,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    clear_cond = Conditions(weather=WeatherReport(precipitation_mm=0.0, wind_mps=2.0, fog=False))
    rain_wind_cond = Conditions(weather=WeatherReport(precipitation_mm=2.5, wind_mps=9.5, fog=False))

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 14.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.4 * elapsed
        rider_lat, rider_lon = en_to_latlon(
            HOME_LAT, HOME_LON, rider_dist * hx, rider_dist * hy
        )
        with runner.lock:
            now = adapter_a.now()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            pose = adapter_a.pose()
            att = adapter_a.attitude()
            if dp is None:
                obs.follow_no_clamp_or_kill = False
                break
            est_phone = companion_estimate(CompanionFix(rider_lat, rider_lon, 1.0, now), dp, now=now)
            est_tag = companion_estimate(CompanionFix(rider_lat, rider_lon, 1.0, now), dp, now=now)
            assert est_phone is not None and est_tag is not None
            cam_det = estimate_to_detection(est_phone, council.hfov_rad, council.vfov_rad)
            est_cam = camera_estimate(cam_det, council.hfov_rad, council.vfov_rad)
            result = council.tick(
                [
                    Reading("camera", est_cam, age_s=0.0),
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                clear_cond,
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
            kill_now = adapter_a.kill_reason()
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        obs.clear_camera_weight = result.weights.get("camera")
        if (
            result.fusion is not None
            and len(result.fusion.status) == 3
            and result.fusion.status[0] == "kept"
            and result.mode is Mode.TRACKING
        ):
            obs.clear_camera_kept = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped or safe.kill_latched or kill_now is not None:
            obs.follow_no_clamp_or_kill = False
        _ingest_gps_land_esc_messages(
            obs, _drain_messages(master), target_system=master.target_system, land_custom_mode=land_mode
        )
        if obs.clear_camera_kept and obs.follow_motion_m >= GPS_LAND_ESC_MIN_MOTION_M:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    # Phase 2b: Rain+wind WeatherReport + bystander false-positive camera outlier rejected by Council!
    for _ in range(2):
        with runner.lock:
            now = adapter_a.now()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            pose = adapter_a.pose()
            if dp is not None:
                rider_lat, rider_lon = en_to_latlon(HOME_LAT, HOME_LON, 15.0 * hx, 15.0 * hy)
                est_phone = companion_estimate(CompanionFix(rider_lat, rider_lon, 0.8, now), dp, now=now)
                est_tag = companion_estimate(CompanionFix(rider_lat, rider_lon, 0.8, now), dp, now=now)
                assert est_phone is not None and est_tag is not None
                # Bystander box far to the left (~36 deg off-axis) and wrong range -> outlier gate rejects camera!
                bystander_est = camera_estimate(
                    Detection(cx=0.10, cy=0.50, height=0.12), council.hfov_rad, council.vfov_rad
                )
                b_res = council.tick(
                    [
                        Reading("camera", bystander_est, age_s=0.0),
                        Reading("phone_gnss", est_phone, age_s=0.0),
                        Reading("tag_gnss", est_tag, age_s=0.0),
                    ],
                    rain_wind_cond,
                    now=now,
                    pose=pose,
                )
                obs.rain_wind_camera_weight = b_res.weights.get("camera")
                if b_res.fusion is not None and len(b_res.fusion.status) == 3:
                    if b_res.fusion.status[0] == "rejected":
                        obs.bystander_camera_rejected = True
                    if b_res.fusion.status[1] == "kept" and b_res.fusion.status[2] == "kept":
                        obs.bystander_gnss_kept = True
                safe_b = supervisor.step_adapter(
                    adapter_a,
                    b_res.command,
                    now=now,
                    mode=b_res.mode,
                    request_return_home=b_res.request_return_home,
                )
                if safe_b.clamped or safe_b.kill_latched:
                    obs.follow_no_clamp_or_kill = False
        _drain_messages(master)
        time.sleep(TICK_S)

    # Phase 3: SIM_GPS_DISABLE=1 -> active SafetySupervisor(escalate_on_gps_loss=True) sends single-shot signed LAND ahead of EKF!
    with runner.lock:
        gp_pre = adapter_a.global_position()
        obs.altitude_before_loss_m = (
            gp_pre.relative_alt_m if gp_pre is not None else adapter_a.altitude_m()
        )
        cmd_long_mark_log = len(transport.sent_log)
        t_loss_adapter = adapter_a.now()
    t_loss = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("gps_land_esc_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    loss_deadline = t_loss + GPS_LAND_ESC_DISARM_LIMIT_S + 10.0
    post_loss_mark: int | None = None
    while time.monotonic() < loss_deadline:
        with runner.lock:
            now = adapter_a.now()
            # Once GPS loss latches LAND, also feed Mode.RETURN_HOME_REQUESTED to prove RTL never overrides LAND!
            step_mode = Mode.RETURN_HOME_REQUESTED if supervisor.land_requested else Mode.TRACKING
            mark_step = len(transport.sent_log)
            safe_l = supervisor.step_adapter(
                adapter_a, Command(0.0, 0.6, 0.0), now=now, mode=step_mode
            )
            gps_now = adapter_a.gps_raw()
            step_id84 = runner.id84_since(mark_step, signing=sig_b)
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_loss_adapter
            ]
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix and obs.gps_loss_detected_s is None:
            obs.gps_loss_detected_s = time.monotonic() - t_loss
            obs.gps_fix_type_after_loss = gps_now.fix_type
            post_loss_mark = mark_step
        if supervisor.land_requested:
            obs.supervisor_land_latched = True
        if "gps_loss_land_requested" in safe_l.reasons:
            obs.supervisor_land_reason_seen = True
        if (
            "autopilot_non_guided" in safe_l.reasons
            and safe_l.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.non_guided_suppressed = True
        if (
            not obs.signed_land_ack_accepted
            and ack_land is not None
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_loss_adapter
        ):
            obs.signed_land_ack_accepted = True
            obs.signed_land_ack_s = time.monotonic() - t_loss
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts):
            obs.ekf_failsafe_seen = True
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
        _ingest_gps_land_esc_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_loss,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    # Count signed COMMAND_LONG frames emitted since GPS loss began (must be exactly 1 LAND, 0 RTL).
    land_cmds = 0
    rtl_cmds = 0
    with runner.lock:
        sent_since_loss = list(transport.sent_log)[cmd_long_mark_log:]
        post_loss_frames = (
            [] if post_loss_mark is None else runner.id84_since(post_loss_mark, signing=sig_b)
        )
    for _ts, dgram in sent_since_loss:
        try:
            fr = decode_frame(dgram, signing=sig_b.derive_link(sig_b.link_id, initial_timestamp=0), commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed:
            if int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
                land_cmds += 1
            elif int(fr.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH:
                rtl_cmds += 1
    obs.signed_land_command_count = land_cmds
    obs.rtl_command_not_sent = rtl_cmds == 0
    obs.post_loss_nonzero_setpoints = sum(
        1 for _s, _d, f in post_loss_frames if not runner.all_zero(f)
    )

    # Phase 4: Live Manual RC Kill Priority Over Active LAND Escalation!
    fresh_gps_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
    )
    with runner.lock:
        cmd_long_before_rc = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
    rc.kill = True
    try:
        rc_latch_deadline = time.monotonic() + 3.0
        while time.monotonic() < rc_latch_deadline:
            with runner.lock:
                adapter_a.poll()
                channels = transport.last_rc_channels
                if channels is not None and channels[5] >= 1700:
                    obs.rc_kill_reported = True
                if (
                    obs.rc_kill_reported
                    and adapter_a.manual_kill_latched()
                    and adapter_a.kill_reason() == "rc"
                ):
                    break
            time.sleep(0.05)
        with runner.lock:
            mark_rc = len(transport.sent_log)
            safe_rc = supervisor.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            fresh_rc = fresh_gps_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            rc_frames = runner.id84_since(mark_rc, signing=sig_b)
            cmd_long_after_rc = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
    finally:
        rc.kill = False
    obs.rc_kill_outranked_land_escalation = (
        supervisor.land_requested
        and safe_rc.kill_latched
        and safe_rc.reasons == ("manual_kill_latched",)
        and safe_rc.command == Command(0.0, 0.0, 0.0)
        and not fresh_gps_sup.land_requested
        and fresh_rc.kill_latched
        and fresh_rc.reasons == ("manual_kill_latched",)
        and fresh_rc.command == Command(0.0, 0.0, 0.0)
        and len(rc_frames) >= 2
        and all(runner.all_zero(f) for _s, _d, f in rc_frames)
    )
    obs.rc_kill_no_extra_command_long = cmd_long_after_rc == cmd_long_before_rc

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.signed_frames_verified_final = adapter_a.frames_signed_verified
        obs.signed_frames_sent_final = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_after_rot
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
        report.timing("gps_land_esc_gps_loss_s", obs.gps_loss_detected_s)
    if obs.signed_land_ack_s is not None:
        report.timing("gps_land_esc_land_ack_s", obs.signed_land_ack_s)
    if obs.land_mode_response_s is not None:
        report.timing("gps_land_esc_land_mode_s", obs.land_mode_response_s)
    if obs.disarm_time_s is not None:
        report.timing("gps_land_esc_auto_disarm_s", obs.disarm_time_s)
    report.metric("gps_land_esc_key_a_verified", obs.key_a_verified_frames)
    report.metric("gps_land_esc_key_b_verified", obs.key_b_verified_frames)
    report.metric("gps_land_esc_signed_home_distance_m", obs.signed_home_distance_m)
    report.metric("gps_land_esc_clear_camera_weight", obs.clear_camera_weight)
    report.metric("gps_land_esc_rain_wind_camera_weight", obs.rain_wind_camera_weight)
    report.metric("gps_land_esc_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("gps_land_esc_max_tilt_deg", round(obs.max_tilt_observed_deg, 2))
    report.metric("gps_land_esc_signed_land_cmds", obs.signed_land_command_count)
    report.metric("gps_land_esc_post_loss_nonzero", obs.post_loss_nonzero_setpoints)
    report.metric("gps_land_esc_min_global_rel_alt_m", round(obs.min_global_rel_alt_m, 3))
    report.metric("gps_land_esc_final_global_rel_alt_m", round(obs.final_global_rel_alt_m, 3))
    report.metric("gps_land_esc_sig_errors_transition", obs.signature_errors_transition)
    report.metric("gps_land_esc_sig_errors_delta", obs.signature_errors_delta)
    report.metric("gps_land_esc_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("gps_land_esc_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("gps_land_esc_statustexts", obs.statustexts[-30:])
    report.metric("gps_land_esc_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "gps_land_esc_response_complete", evaluate_gps_land_escalation_observation(report, obs)
    )


def run_impaired_escalation_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    selective_drop: SelectiveDropTransport,
    impaired: LinkImpairmentTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove clean wire-seq baseline, UTF-8 multi-chunk STATUSTEXT reassembly, dropped COMMAND_LONG(RTL) retries, and dropped COMMAND_ACK(LAND) mode confirmation."""
    obs = ImpairedEscalationObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("imp_esc_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    rtl_cm = mapping.get("RTL")
    land_cm = mapping.get("LAND")
    report.require(
        "imp_esc_modes_available",
        guided_cm is not None and rtl_cm is not None and land_cm is not None,
    )
    guided_mode = int(guided_cm)
    rtl_mode = int(rtl_cm)
    land_mode = int(land_cm)

    # Ensure 0% random impairment baseline before activating signing.
    impaired.set_impairment(
        inbound_drop_rate=0.0, outbound_drop_rate=0.0, inbound_reorder_rate=0.0
    )
    selective_drop.clear_drops()

    # Phase 1a: Provision signed MAVLink 2 on serial1 + GCS serial0 (allow_unsigned=False).
    sig = MavlinkSigning(
        IMPAIRED_ESC_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    sig_ro = sig.derive_link(99, initial_timestamp=0)
    master_send_lock = threading.RLock()
    orig_master_send = master.mav.send

    def _locked_master_send(*args, **kwargs):
        with master_send_lock:
            return orig_master_send(*args, **kwargs)

    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            adapter_a.setup_signing(sig, send_setup=True)
            transport.set_signing(sig.derive_link(SYNTHETIC_ALTITUDE_COMPID))
            selective_drop.set_signing(sig_ro)
        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                IMPAIRED_ESC_KEY,
                sign_outgoing=True,
                initial_timestamp=sig.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    ready_signed = False
    sign_deadline = time.monotonic() + 8.0
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.signed_stream_verified = adapter_a.frames_signed_verified
            ready_signed = obs.signed_stream_verified >= 15 and adapter_a.fresh()
        if ready_signed:
            break
        time.sleep(0.05)
    report.require(
        "imp_esc_signed_stream_ready",
        ready_signed,
        obs.signed_stream_verified,
    )
    with runner.lock:
        sig_errors_after_setup = adapter_a.signature_error_count
    obs.signature_errors_transition = sig_errors_after_setup

    # Request signed EXTENDED_SYS_STATE stream, arm with checks, and take off.
    with runner.lock:
        t_ext_cmd = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_cmd
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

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
    arm_obs = FailsafeObservation(marker="imp_esc")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("imp_esc_valid_arm_result", arm_res)
    report.require("imp_esc_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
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

    # Phase 1b: Live signed follow under 0% impairment -> prove wire_seq_gap == 0 while legacy seq_gap > 0.
    with runner.lock:
        adapter_a.poll()
        home_pose = adapter_a.pose()
        wire_ev_before = adapter_a.wire_seq_gap_events
        wire_fr_before = adapter_a.wire_seq_gap_frames
        legacy_ev_before = adapter_a.seq_gap_events
        legacy_fr_before = adapter_a.seq_gap_frames
        unk_before = adapter_a.unknown_msgid_count
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))

    council = Council(
        machine=ModeMachine(
            dead_reckon_s=SIGNED_RTL_DEAD_RECKON_S,
            return_home_s=SIGNED_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
    )
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        escalation_retry_interval_s=IMPAIRED_ESC_RETRY_INTERVAL_S,
        escalation_max_attempts=IMPAIRED_ESC_MAX_ATTEMPTS,
        rtl_custom_mode=rtl_mode,
        land_custom_mode=land_mode,
    )
    cond = Conditions()

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 12.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.5 * elapsed
        rider_e = home_pose.east + rider_dist * hx
        rider_n = home_pose.north + rider_dist * hy
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dx_e = rider_e - pose.east
            dx_n = rider_n - pose.north
            est_phone = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_tag = offset_estimate(dx_e + 0.1, dx_n - 0.1, 1.0, pose.heading_deg)
            result = council.tick(
                [
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                cond,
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
            kill_now = adapter_a.kill_reason(now=now)
        if result.mode.value not in obs.escalation_order:
            obs.escalation_order.append(result.mode.value)
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped or safe.kill_latched or kill_now is not None:
            obs.follow_no_clamp_or_kill = False
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="follow",
        )
        if obs.follow_motion_m >= IMPAIRED_ESC_MIN_MOTION_M and elapsed >= 3.0:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        adapter_a.poll()
        obs.wire_seq_gap_events_clean = adapter_a.wire_seq_gap_events - wire_ev_before
        obs.wire_seq_gap_frames_clean = adapter_a.wire_seq_gap_frames - wire_fr_before
        obs.legacy_seq_gap_events_clean = adapter_a.seq_gap_events - legacy_ev_before
        obs.legacy_seq_gap_frames_clean = adapter_a.seq_gap_frames - legacy_fr_before
        obs.unknown_msgid_delta_clean = adapter_a.unknown_msgid_count - unk_before
        st_signer = sig.derive_link(77, initial_timestamp=sig.timestamp + 100)
        st_verifier = sig.derive_link(77, initial_timestamp=0)

    # Phase 1c: Isolated signed 3-chunk out-of-order UTF-8 boundary-split STATUSTEXT reassembly self-check
    # using a derived session signer so live adapter_a wire-seq counters stay 100% unpolluted and race-free.
    class _IsolatedQueueTransport:
        def __init__(self, frames: list[bytes]) -> None:
            self._frames = list(frames)

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            out = self._frames[:max_datagrams]
            del self._frames[:max_datagrams]
            return out

        def send(self, datagram: bytes) -> None:
            pass

        def close(self) -> None:
            self._frames.clear()

    utf8_msg = ("W" * 48) + "\U0001F680" + ("6" * 52)
    utf8_raw = utf8_msg.encode("utf-8")
    chunks_ooo = [
        encode_statustext(seq=10, severity=6, text=utf8_raw[50:100], id=77, chunk_seq=1, sysid=1, compid=1, signing=st_signer),
        encode_statustext(seq=11, severity=6, text=utf8_raw[0:50], id=77, chunk_seq=0, sysid=1, compid=1, signing=st_signer),
        encode_statustext(seq=12, severity=6, text=utf8_raw[100:], id=77, chunk_seq=2, sysid=1, compid=1, signing=st_signer),
    ]
    st_probe = MavlinkAdapter(
        _IsolatedQueueTransport(chunks_ooo),
        signing=st_verifier,
        heartbeat_interval_s=None,
    )
    try:
        for _ in range(4):
            if st_probe.poll() == 0:
                break
        matched_reass = [
            entry for entry in st_probe.reassembled_status_texts() if entry.chunk_id == 77
        ]
        if matched_reass:
            reass = matched_reass[-1]
            obs.statustext_utf8_chunk_count = reass.chunk_count
            obs.statustext_utf8_reassembled_ok = (
                reass.text == utf8_msg
                and "\ufffd" not in reass.text
                and st_probe.frames_signed_verified == 3
                and st_probe.signature_error_count == 0
                and st_probe.statustext_incomplete_dropped == 0
            )
    finally:
        st_probe.close()

    # Phase 2: Drop first 2 outbound COMMAND_LONG(RTL) attempts (confirmation=0, 1); prove confirmation=2 retry acceptance.
    with runner.lock:
        selective_drop.set_drop_outbound_command(MAV_CMD_NAV_RETURN_TO_LAUNCH, 2)
        rtl_cmd_log_mark = len(transport.sent_log)
    t_rtl_trigger: float | None = None
    rtl_confirmed_t: float | None = None
    rtl_post_dropout_mark: int | None = None
    saw_guided_during_drop_0 = False
    saw_guided_during_drop_1 = False
    dropout_deadline = time.monotonic() + SIGNED_RTL_RETURN_HOME_S + 10.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            result = council.tick([], cond, now=now, pose=pose)
            if result.mode.value not in obs.escalation_order:
                obs.escalation_order.append(result.mode.value)
            mark_step = len(transport.sent_log)
            if result.mode is Mode.RETURN_HOME_REQUESTED and t_rtl_trigger is None:
                t_rtl_trigger = time.monotonic()
                rtl_post_dropout_mark = mark_step
            safe_r = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            step_id84 = runner.id84_since(mark_step, signing=sig_ro)
            ap_now = adapter_a.autopilot_state()
            dropped_now = list(selective_drop.dropped_outbound_confirmations)
        if dropped_now == [0] and ap_now is not None and ap_now.custom_mode == guided_mode:
            saw_guided_during_drop_0 = True
        if dropped_now == [0, 1] and ap_now is not None and ap_now.custom_mode == guided_mode:
            saw_guided_during_drop_1 = True
        if ap_now is not None and ap_now.custom_mode == rtl_mode:
            obs.rtl_mode_adapter = True
        if (
            "autopilot_non_guided" in safe_r.reasons
            and safe_r.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.rtl_non_guided_suppressed = True
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="rtl",
            t0=t_rtl_trigger,
        )
        if (
            supervisor.escalation_confirmed
            and obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_non_guided_suppressed
        ):
            if rtl_confirmed_t is None:
                rtl_confirmed_t = time.monotonic()
            elif time.monotonic() - rtl_confirmed_t >= 0.8:
                break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.rtl_dropped_confirmations = list(selective_drop.dropped_outbound_confirmations)
        obs.rtl_stayed_guided_during_drops = saw_guided_during_drop_0 and saw_guided_during_drop_1
        obs.rtl_supervisor_confirmed = supervisor.escalation_confirmed
        obs.rtl_supervisor_attempts = supervisor.escalation_attempts
        obs.rtl_supervisor_exhausted = supervisor.escalation_exhausted
        obs.rtl_supervisor_last_ack_result = supervisor.escalation_last_ack_result
        pend_rtl = adapter_a.pending_command(MAV_CMD_NAV_RETURN_TO_LAUNCH)
        if pend_rtl is not None:
            obs.rtl_pending_confirmation = pend_rtl.confirmation
            obs.rtl_pending_attempts = pend_rtl.attempts
            obs.rtl_pending_ack_accepted = (
                pend_rtl.ack is not None and pend_rtl.ack.result == MAV_RESULT_ACCEPTED
            )
        rtl_sent_frames = list(transport.sent_log)[rtl_cmd_log_mark:]
        rtl_post_id84 = (
            [] if rtl_post_dropout_mark is None else runner.id84_since(rtl_post_dropout_mark, signing=sig_ro)
        )
    rtl_cmds = 0
    for _ts, dgram in rtl_sent_frames:
        try:
            fr = decode_frame(dgram, signing=sig_ro, commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed and int(fr.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH:
            rtl_cmds += 1
    obs.rtl_command_long_count = rtl_cmds
    obs.rtl_post_dropout_setpoints_count = len(rtl_post_id84)
    obs.rtl_post_dropout_nonzero_setpoints = sum(
        1 for _s, _d, f in rtl_post_id84 if not runner.all_zero(f)
    )

    # Phase 3: Recover to GUIDED (4) via signed request_mode(4), reset_escalation(), drop inbound COMMAND_ACK(LAND), SIM_GPS_DISABLE=1.
    with runner.lock:
        selective_drop.clear_drops()
        t_rec_cmd = adapter_a.now()
        adapter_a.request_mode(guided_mode, now=t_rec_cmd)
    rec_deadline = time.monotonic() + 6.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rec = adapter_a.last_command_ack(command=MAV_CMD_DO_SET_MODE)
            ap_rec = adapter_a.autopilot_state()
        if (
            ack_rec is not None
            and ack_rec.result == MAV_RESULT_ACCEPTED
            and ack_rec.target_system in (0, 1)
            and ack_rec.target_component in (0, 190)
            and ack_rec.updated_s >= t_rec_cmd
        ):
            obs.guided_recovery_ack_accepted = True
        if ap_rec is not None and ap_rec.custom_mode == guided_mode:
            obs.guided_restored_adapter = True
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="recover",
        )
        if obs.guided_recovery_ack_accepted and obs.guided_restored_gcs and obs.guided_restored_adapter:
            break
        time.sleep(0.05)

    supervisor.reset_escalation(confirmed_disarmed=True)
    obs.supervisor_reset_clean = (
        not supervisor.rtl_requested
        and not supervisor.land_requested
        and supervisor.escalation_attempts == 0
        and not supervisor.escalation_confirmed
        and not supervisor.escalation_exhausted
        and supervisor.escalation_last_ack_result is None
    )

    with runner.lock:
        gp_pre_land = adapter_a.global_position()
        obs.altitude_before_land_m = (
            gp_pre_land.relative_alt_m if gp_pre_land is not None else adapter_a.altitude_m()
        )
        wire_ev_before_ack_drop = adapter_a.wire_seq_gap_events
        selective_drop.set_drop_inbound_ack(MAV_CMD_NAV_LAND)
        land_cmd_log_mark = len(transport.sent_log)
        t_loss_adapter = adapter_a.now()

    t_loss = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("imp_esc_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    land_post_loss_mark: int | None = None
    loss_deadline = t_loss + IMPAIRED_ESC_DISARM_LIMIT_S + 10.0
    while time.monotonic() < loss_deadline:
        with runner.lock:
            now = adapter_a.now()
            mark_step = len(transport.sent_log)
            safe_l = supervisor.step_adapter(
                adapter_a, Command(0.0, 0.6, 0.0), now=now, mode=Mode.TRACKING
            )
            gps_now = adapter_a.gps_raw()
            step_id84 = runner.id84_since(mark_step, signing=sig_ro)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            reass_texts_since_loss = [
                entry.text
                for entry in adapter_a.reassembled_status_texts()
                if entry.updated_s >= t_loss_adapter
            ]
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix and obs.gps_loss_detected_s is None:
            obs.gps_loss_detected_s = time.monotonic() - t_loss
            obs.gps_fix_type_after_loss = gps_now.fix_type
            land_post_loss_mark = mark_step
        if (
            "autopilot_non_guided" in safe_l.reasons
            and safe_l.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.land_non_guided_suppressed = True
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in reass_texts_since_loss):
            obs.disarm_statustext_adapter_reassembled = True
        if any(is_ekf_failsafe_text(t) for t in reass_texts_since_loss):
            obs.ekf_failsafe_seen = True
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
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="land",
            t0=t_loss,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    with runner.lock:
        selective_drop.clear_drops()
        obs.land_dropped_ack_count = selective_drop.dropped_inbound_acks
        pend_land = adapter_a.pending_command(MAV_CMD_NAV_LAND)
        obs.land_adapter_ack_is_none = (
            adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND) is None
            and pend_land is not None
            and pend_land.ack is None
        )
        obs.wire_seq_gap_events_post_ack_drop = (
            adapter_a.wire_seq_gap_events - wire_ev_before_ack_drop
        )
        obs.land_supervisor_confirmed = supervisor.escalation_confirmed
        obs.land_supervisor_attempts = supervisor.escalation_attempts
        obs.land_supervisor_exhausted = supervisor.escalation_exhausted
        obs.land_supervisor_last_ack_result = supervisor.escalation_last_ack_result
        land_sent_frames = list(transport.sent_log)[land_cmd_log_mark:]
        land_post_id84 = (
            [] if land_post_loss_mark is None else runner.id84_since(land_post_loss_mark, signing=sig_ro)
        )
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_reassembled_statustexts = [
            entry.text for entry in adapter_a.reassembled_status_texts()
        ]
        obs.statustext_incomplete_dropped = adapter_a.statustext_incomplete_dropped
        obs.signed_frames_verified_final = adapter_a.frames_signed_verified
        obs.signed_frames_sent_final = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_after_setup
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )

    land_cmds = 0
    for _ts, dgram in land_sent_frames:
        try:
            fr = decode_frame(dgram, signing=sig_ro, commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed and int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
            land_cmds += 1
    obs.land_command_long_count = land_cmds
    obs.land_post_loss_setpoints_count = len(land_post_id84)
    obs.land_post_loss_nonzero_setpoints = sum(
        1 for _s, _d, f in land_post_id84 if not runner.all_zero(f)
    )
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

    if obs.rtl_response_s is not None:
        report.timing("imp_esc_rtl_response_s", obs.rtl_response_s)
    if obs.gps_loss_detected_s is not None:
        report.timing("imp_esc_gps_loss_s", obs.gps_loss_detected_s)
    if obs.land_mode_response_s is not None:
        report.timing("imp_esc_land_mode_s", obs.land_mode_response_s)
    if obs.disarm_time_s is not None:
        report.timing("imp_esc_auto_disarm_s", obs.disarm_time_s)
    report.metric(
        "imp_esc_follow_motion_m",
        round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else None,
    )
    report.metric("imp_esc_wire_seq_gap_events_clean", obs.wire_seq_gap_events_clean)
    report.metric("imp_esc_wire_seq_gap_frames_clean", obs.wire_seq_gap_frames_clean)
    report.metric("imp_esc_legacy_seq_gap_events_clean", obs.legacy_seq_gap_events_clean)
    report.metric("imp_esc_legacy_seq_gap_frames_clean", obs.legacy_seq_gap_frames_clean)
    report.metric("imp_esc_unknown_msgid_delta_clean", obs.unknown_msgid_delta_clean)
    report.metric("imp_esc_statustext_incomplete_dropped", obs.statustext_incomplete_dropped)
    report.metric("imp_esc_rtl_dropped_confirmations", obs.rtl_dropped_confirmations)
    report.metric("imp_esc_rtl_attempts", obs.rtl_supervisor_attempts)
    report.metric("imp_esc_rtl_pending_confirmation", obs.rtl_pending_confirmation)
    report.metric("imp_esc_rtl_command_long_count", obs.rtl_command_long_count)
    report.metric("imp_esc_land_dropped_acks", obs.land_dropped_ack_count)
    report.metric("imp_esc_land_attempts", obs.land_supervisor_attempts)
    report.metric("imp_esc_land_command_long_count", obs.land_command_long_count)
    report.metric("imp_esc_wire_seq_gap_events_post_ack_drop", obs.wire_seq_gap_events_post_ack_drop)
    report.metric(
        "imp_esc_min_global_rel_alt_m",
        round(obs.min_global_rel_alt_m, 3) if math.isfinite(obs.min_global_rel_alt_m) else None,
    )
    report.metric(
        "imp_esc_final_global_rel_alt_m",
        round(obs.final_global_rel_alt_m, 3) if math.isfinite(obs.final_global_rel_alt_m) else None,
    )
    report.metric("imp_esc_sig_errors_transition", obs.signature_errors_transition)
    report.metric("imp_esc_sig_errors_delta", obs.signature_errors_delta)
    report.metric("imp_esc_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("imp_esc_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("imp_esc_statustexts", obs.statustexts[-30:])
    report.metric("imp_esc_adapter_reassembled_statustexts", obs.adapter_reassembled_statustexts[-30:])
    report.require(
        "imp_esc_response_complete", evaluate_impaired_escalation_observation(report, obs)
    )

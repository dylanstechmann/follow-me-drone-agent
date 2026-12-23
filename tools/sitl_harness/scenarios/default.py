"""Default live SITL gate scenario: forward follow, clamp, RC kill/release, SIGSTOP/SIGCONT staleness, injection & spoof."""

from __future__ import annotations

import math
import os
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable

from follow_me.controller import Command
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MavlinkAdapter,
    MavlinkError,
    RecordingTransport,
    TYPE_MASK_VELOCITY_YAW_RATE,
    encode_heartbeat,
)

from ..config import TICK_S
from ..helpers import select_injection_frames
from ..runtime import (
    DefaultCleanupState,
    Poller,
    RcSender,
    Report,
    Runner,
    _decode_ok,
    _send_raises,
    adapter_arguments,
)


def run_default_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    poller_a: Poller,
    rc: RcSender,
    proc: subprocess.Popen,
    lock: threading.RLock,
    cleanup_state: DefaultCleanupState,
    *,
    recorder: RecordingTransport | None = None,
    on_before_close: Callable[[], None] | None = None,
) -> None:
    """Execute the default forward-follow, clamp, RC-kill, SIGSTOP/SIGCONT, and injection checks."""
    runner.setup_supervisor()
    supervisor = runner.supervisor

    # The council keeps its required 2 m/s feed scale. The transmitted setpoint
    # scale is halved so a kill stops inside the 0.4 m drift budget; the
    # supervisor predicts with the same changed scale.
    adapter_a.hover_speed_mps = 1.0
    pose = adapter_a.pose()
    runner.start_e = pose.east
    runner.start_n = pose.north
    runner.anchor_t = adapter_a.now()
    runner.anchor_heading = pose.heading_deg
    runner.anchor_e = pose.east + 12.0 * math.sin(math.radians(pose.heading_deg))
    runner.anchor_n = pose.north + 12.0 * math.cos(math.radians(pose.heading_deg))

    runner.drive_for(
        20.0,
        until=lambda: runner.forward_raw_positive and runner.forward_frame and runner.along_track_max > 1.5,
    )
    report.check("council_forward_positive", runner.forward_raw_positive)
    report.check("outbound_id84_forward", runner.forward_frame)
    report.check("outbound_mask_0x05c7", report.metrics.get("forward_frame_mask") == TYPE_MASK_VELOCITY_YAW_RATE)
    report.check("outbound_vy_zero", report.metrics.get("forward_frame_vy_mps") == 0.0)
    report.check("outbound_yawrate_zero", report.metrics.get("forward_frame_yaw_rate_rps") == 0.0)
    report.check("forward_no_kill", runner.forward_no_kill)
    report.check("forward_no_geofence", runner.forward_no_geofence)
    report.check("forward_unlatched", runner.forward_unlatched and not supervisor.kill_latched)
    if not (runner.forward_raw_positive and runner.forward_frame and runner.along_track_max > 1.5):
        report.require("forward_phase", False)

    runner.clamp_phase()

    rc.kill = True
    rc_request = time.monotonic()
    reported = runner.wait_report_rc(1700)
    t_reported = time.monotonic()
    report.timing("rc_report_s", t_reported - rc_request)
    report.require("sitl_rc_reported_1700", reported, rc.kill)
    latch_deadline = time.monotonic() + 1.0
    while time.monotonic() < latch_deadline and not adapter_a.manual_kill_latched():
        with lock:
            adapter_a.poll()
        time.sleep(0.02)
    report.check(
        "adapter_latch_rc",
        adapter_a.manual_kill_latched() and adapter_a.kill_reason() == "rc",
        adapter_a.kill_reason(),
    )
    zero = runner.wait_zero(0.5)
    report.require("first_zero_seen", zero)
    first_zero = runner.first_zero_t
    zero_after_rc = None if first_zero is None else first_zero - rc_request
    zero_minus_report = None if first_zero is None else first_zero - t_reported
    if zero_after_rc is not None:
        report.timing("first_zero_after_rc_s", zero_after_rc)
        report.timing("first_zero_minus_rc_report_s", zero_minus_report)
    velocity = transport.last_velocity_ne
    if velocity is not None:
        report.metric("kill_velocity_mps", round(math.hypot(*velocity), 3))
    report.require("first_zero_within_0_5s", zero_after_rc is not None and 0.0 <= zero_after_rc <= 0.5)
    report.check("first_zero_not_before_rc", zero_after_rc is not None and zero_after_rc >= 0.0, zero_after_rc)
    drift = runner.drift_for(1.0)
    report.metric("kill_drift_m", round(drift, 3))
    report.check("kill_drift_under_0_4m", drift < 0.4, f"{drift:.3f}")
    runner.update_along()
    report.metric("along_track_m", round(runner.along_track_max, 3))
    report.check("along_track_half_metre", runner.along_track_max > 0.5, f"{runner.along_track_max:.3f}")
    report.check("supervisor_latch_manual_kill", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
    report.check("all_subsequent_zero_kill", runner.zero_violations == 0, runner.zero_violations)

    rc.kill = False
    runner.drive_for(1.0, phase="release")
    report.check("release_adapter_latch_stays", adapter_a.manual_kill_latched() and adapter_a.kill_reason() == "rc")
    report.check("release_supervisor_latch_stays", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
    report.check("release_zero_violations", runner.zero_violations == 0, runner.zero_violations)
    supervisor.reset_kill(confirmed_disarmed=True)
    report.check("reset_cleared", not supervisor.kill_latched)
    runner.drive_for(0.5, phase="relatch")
    report.check("reset_relatches_from_adapter", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
    report.check("all_subsequent_zero_relatch", runner.zero_violations == 0, runner.zero_violations)

    poller_a.stop()
    report.check("poller_a_error_none", poller_a.error is None, poller_a.error)
    adapter_b = MavlinkAdapter(
        transport if recorder is None else recorder, **adapter_arguments()
    )
    cleanup_state.adapter_b = adapter_b
    poller_b = Poller(adapter_b, lock)
    cleanup_state.poller_b = poller_b
    poller_b.start()
    b_wait = runner.wait_fresh_adapter(adapter_b)
    report.timing("adapter_b_fresh_s", b_wait)
    b_supervisor = SafetySupervisor(
        SafetyEnvelope(max_radius_m=30.0, min_altitude_m=1.5, max_altitude_m=10.0, home_en=(pose.east, pose.north))
    )
    b_supervisor.reset_kill(confirmed_disarmed=True)
    report.check("adapter_b_healthy", adapter_b.fresh() and adapter_b.kill_reason() is None, adapter_b.kill_reason())

    def b_tick(command: Command | None = None) -> object:
        if command is None:
            command = Command(0.0, 0.0, 0.0)
        with lock:
            return b_supervisor.step_adapter(adapter_b, command, now=adapter_b.now())

    def b_zero_since(mark: int) -> bool:
        for _stamp, _datagram, fields in runner.id84_since(mark):
            if runner.all_zero(fields):
                return True
        return False

    t_stop = time.monotonic()
    cleanup_state.sitl_stopped = True
    os.kill(proc.pid, signal.SIGSTOP)
    zero_at: float | None = None
    legit_mark: int | None = None
    deadline = t_stop + 4.0
    while time.monotonic() < deadline:
        mark = len(transport.sent_log)
        b_tick(Command(0.0, 0.4, 0.0))
        if not adapter_b.fresh() and b_zero_since(mark):
            zero_at = time.monotonic()
            legit_mark = mark
            break
        time.sleep(TICK_S)
    report.require("stale_zero_seen", zero_at is not None)
    t_first_zero = zero_at - t_stop
    report.timing("stale_first_zero_s", t_first_zero)
    report.check("stale_first_zero_1_9_3_2s", 1.9 <= t_first_zero <= 3.2, f"{t_first_zero:.3f}")
    report.check("stale_fresh_false", not adapter_b.fresh())
    report.check("stale_kill_reason", adapter_b.kill_reason() == "stale", adapter_b.kill_reason())
    report.check("stale_supervisor_reason", b_supervisor.kill_latched and b_supervisor._kill_cause == "telemetry_stale")
    stale_zero_ok = legit_mark is not None and all(
        runner.all_zero(fields) for _s, _d, fields in runner.id84_since(legit_mark)
    )
    report.check("stale_zero_setpoints", stale_zero_ok)

    time.sleep(0.2)
    os.kill(proc.pid, signal.SIGCONT)
    cleanup_state.sitl_stopped = False
    t_cont = time.monotonic()
    recovered = False
    deadline = t_cont + 15.0
    while time.monotonic() < deadline:
        b_tick(Command(0.0, 0.0, 0.0))
        if adapter_b.fresh() and adapter_b.kill_reason() is None:
            recovered = True
            break
        time.sleep(TICK_S)
    fresh_after = time.monotonic() - t_cont
    report.timing("sigcont_fresh_s", fresh_after)
    report.check("sigcont_fresh_15s", recovered and fresh_after <= 15.0, f"{fresh_after:.3f}")
    report.check("sigcont_reason_none", adapter_b.kill_reason() is None, adapter_b.kill_reason())
    b_zero_before_reset = legit_mark is not None and all(
        runner.all_zero(fields) for _s, _d, fields in runner.id84_since(legit_mark)
    )
    report.check("sigcont_supervisor_stays_latched_zero", b_supervisor.kill_latched and b_zero_before_reset)
    report.require("sigcont_recovered", recovered)

    runner.ensure_guided_armed()
    b_supervisor.reset_kill(confirmed_disarmed=True)
    recovery_mark = len(transport.sent_log)
    recovery_pose = adapter_b.pose()
    recovery_start = time.monotonic()
    nonzero = False
    while time.monotonic() - recovery_start < 2.0:
        b_tick(Command(0.0, 0.8, 0.0))
        if not nonzero:
            for _stamp, _datagram, fields in runner.id84_since(recovery_mark):
                if fields["vx"] != 0.0:
                    nonzero = True
                    break
        time.sleep(TICK_S)
    end_pose = adapter_b.pose()
    moved = math.hypot(end_pose.east - recovery_pose.east, end_pose.north - recovery_pose.north)
    report.check("recovery_nonzero_frames", nonzero)
    report.metric("recovery_motion_m", round(moved, 3))
    report.check("recovery_motion_0_2m_2s", moved > 0.2, f"{moved:.3f}")

    poller_b.stop()
    report.check("poller_b_error_none", poller_b.error is None, poller_b.error)
    cleanup_state.sitl_stopped = True
    os.kill(proc.pid, signal.SIGSTOP)
    with lock:
        while adapter_b.poll():
            pass
    last_seq = adapter_b._last_seqs.get((1, 1))
    captured_positions = [
        (seq, datagram)
        for sysid, compid, seq, datagram in transport.recent_positions
        if (sysid, compid) == (1, 1)
    ]
    duplicate_frame, older_frame, captured = select_injection_frames(
        transport.recent_frames, last_seq
    )
    report.check(
        "injection_frames_available",
        duplicate_frame is not None and older_frame is not None,
        f"captured={len(captured)}",
    )
    report.metric("recovered_position_frames", len(captured_positions))
    dup_seq = next((seq for seq, datagram in reversed(captured) if datagram == duplicate_frame), None)
    old_seq = next((seq for seq, datagram in reversed(captured) if datagram == older_frame), None)
    report.metric("injection_last_decode_error", adapter_b.last_decode_error)
    report.metric("injection_filtered", adapter_b.frames_filtered)
    report.metric(
        "injection_debug",
        {
            "last_seq": last_seq,
            "dup_seq": dup_seq,
            "old_seq": old_seq,
            "dup_len": len(duplicate_frame) if duplicate_frame is not None else None,
            "old_len": len(older_frame) if older_frame is not None else None,
            "dup_decodes": _decode_ok(duplicate_frame),
            "old_decodes": _decode_ok(older_frame),
        },
    )
    duplicate_before = adapter_b.frames_duplicate
    if duplicate_frame is not None:
        transport.inject(duplicate_frame)
        with lock:
            report.metric("injection_dup_decoded", adapter_b.poll())
    report.metric("injected_duplicate_counted", adapter_b.frames_duplicate - duplicate_before)
    report.check("injected_duplicate_counted", adapter_b.frames_duplicate == duplicate_before + 1)
    stale_before = adapter_b.frames_dropped_stale
    if older_frame is not None:
        transport.inject(older_frame)
        with lock:
            report.metric("injection_old_decoded", adapter_b.poll())
    report.metric("injected_older_dropped", adapter_b.frames_dropped_stale - stale_before)
    report.check("injected_older_frame_dropped", adapter_b.frames_dropped_stale == stale_before + 1)
    if duplicate_frame is not None:
        rejectable = duplicate_frame
    elif older_frame is not None:
        rejectable = older_frame
    else:
        rejectable = encode_heartbeat(seq=0)
    rejected_before = transport.source_rejected
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as spoof:
        spoof.bind(("127.0.0.1", 0))
        spoof.sendto(rejectable, transport.local_address)
    time.sleep(0.05)
    with lock:
        transport.poll()
    report.metric("source_spoof_delta", transport.source_rejected - rejected_before)
    report.check("source_spoof_rejected", transport.source_rejected == rejected_before + 1, transport.source_rejected)
    os.kill(proc.pid, signal.SIGCONT)
    cleanup_state.sitl_stopped = False
    if on_before_close is not None:
        on_before_close()
    adapter_b.close()
    report.check("closed_transport_poll_zero", len(transport.poll()) == 0)
    report.check("closed_adapter_poll_zero", adapter_b.poll() == 0)
    raised = False
    try:
        adapter_b.send(Command(0.0, 0.0, 0.0))
    except MavlinkError:
        raised = True
    report.check("closed_send_raises", raised)
    adapter_a.close()
    adapter_a.close()
    report.check("a_close_idempotent", adapter_a.link_state == "closed")
    report.check("a_closed_send_raises", _send_raises(adapter_a))
    report.check("transport_errors_zero", transport.transport_errors == 0, transport.transport_errors)
    report.check("source_rejected_exactly_one_spoof", transport.source_rejected == 1, transport.source_rejected)
    report.metric("transport_errors", transport.transport_errors)
    report.metric("source_rejected", transport.source_rejected)
    report.metric("adapter_a_transport_errors", adapter_a.transport_error_count)
    report.metric("adapter_b_transport_errors", adapter_b.transport_error_count)
    report.metric("adapter_a_frames", adapter_a.frames_decoded)
    report.metric("adapter_b_frames", adapter_b.frames_decoded)
    report.metric("adapter_a_decode_errors_final", adapter_a.decode_error_count)
    report.metric("adapter_b_decode_errors_final", adapter_b.decode_error_count)
    report.metric("synthetic_altitudes", transport.synthetic_altitudes)
    report.metric("known_decode_failures", transport.known_decode_failures)
    report.metric("unknown_frames_final", transport.unknown_frames)
    report.metric("outbound_decode_failures", transport.outbound_decode_failures)
    report.metric("inbound_message_counts", {str(k): v for k, v in sorted(transport.inbound_msg_counts.items())})
    report.metric("outbound_message_counts", {str(k): v for k, v in sorted(transport.outbound_msg_counts.items())})
    report.check("outbound_decode_failures_zero", transport.outbound_decode_failures == 0, transport.outbound_decode_failures)
    report.check(
        "known_decode_failures_final_zero",
        transport.known_decode_failures == 0,
        transport.known_decode_failures,
    )

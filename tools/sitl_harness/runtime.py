"""SITL runtime plumbing: Report, signal handling, port reservation, worker threads, transports, and Runner."""

from __future__ import annotations

import json
import math
import os
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from follow_me.companion import offset_estimate
from follow_me.context import Conditions
from follow_me.controller import Command
from follow_me.council import Council
from follow_me.fusion import Reading
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    MAV_FRAME_BODY_FRD,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MavlinkAdapter,
    MavlinkError,
    MavlinkSigning,
    OBSTACLE_DISTANCE_BINS,
    OBSTACLE_DISTANCE_UNKNOWN_CM,
    TYPE_MASK_VELOCITY_YAW_RATE,
    decode_frame,
)

from .config import (
    AUTOPILOT_COMPONENT,
    BOOT_TIMEOUT_S,
    DEFAULT_PROFILE,
    INSTANCE,
    MAV_AUTOPILOT_INVALID,
    MAV_MODE_FLAG_SAFETY_ARMED,
    MAV_RESULT_ACCEPTED,
    MAV_STATE_CRITICAL,
    MAV_TYPE_GCS,
    RC_HZ,
    SitlProfile,
    TICK_S,
    mavutil,
)
from .helpers import (
    _drain_messages,
    _is_cleared_text,
    _is_failsafe_text,
    _is_prearm_text,
)
from .observations_core import FailsafeObservation
from .params import (
    avoidance_expected,
    avoidance_param_mismatches,
    combined_expected,
    combined_param_mismatches,
    dynamic_rtl_expected,
    dynamic_rtl_param_mismatches,
    exclusion_expected,
    exclusion_param_mismatches,
    failsafe_expected,
    failsafe_param_mismatches,
    fence_expected,
    fence_param_mismatches,
    gnss_land_expected,
    gnss_land_param_mismatches,
    gps_land_escalation_expected,
    gps_land_escalation_param_mismatches,
    health_gates_expected,
    health_gates_param_mismatches,
    impaired_escalation_expected,
    impaired_escalation_param_mismatches,
    link_recovery_expected,
    link_recovery_param_mismatches,
    param_audit_replay_expected,
    param_audit_replay_param_mismatches,
    pilot_takeover_actuator_expected,
    pilot_takeover_actuator_param_mismatches,
    polygon_expected,
    polygon_param_mismatches,
    sensor_health_stick_override_expected,
    sensor_health_stick_override_param_mismatches,
    signed_rtl_expected,
    signed_rtl_param_mismatches,
    redundancy_esc_gate_expected,
    redundancy_esc_gate_param_mismatches,
    wind_authority_attitude_gate_expected,
    wind_authority_attitude_gate_param_mismatches,
)


class HarnessFailure(RuntimeError):
    pass


_STOP_SIGNAL: int | None = None


_CLEANING_UP = False


def _handle_stop(signum: int, _frame: object) -> None:
    """Turn SIGTERM/SIGINT into a failure so the normal cleanup path runs."""
    global _STOP_SIGNAL
    if _STOP_SIGNAL is not None:
        return
    _STOP_SIGNAL = signum
    if not _CLEANING_UP:
        name = signal.Signals(signum).name
        raise HarnessFailure(f"interrupted by {name}")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Report:
    def __init__(self) -> None:
        self.started_at = utc_now()
        self.finished_at: str | None = None
        self.pass_ = False
        self.checks: dict[str, bool] = {}
        self.metrics: dict[str, object] = {}
        self.timings: dict[str, float] = {}
        self.failures: list[str] = []
        self.notes: list[str] = []
        self.preflight: dict[str, object] = {}
        self.ports: dict[str, int] = {}
        self.paths: dict[str, str] = {}
        self.command: list[str] = []
        self.env: dict[str, object] = {}
        self.cleanup: dict[str, object] = {}
        self.sitl_pid: int | None = None
        self.report_path: Path | None = None
        self.fatal: str | None = None
        self.non_fatal: set[str] = set()
        self.scenario = "default"
        self.profile = DEFAULT_PROFILE

    def check(self, name: str, ok: bool, detail: str | None = None) -> bool:
        self.checks[name] = bool(ok)
        if not ok:
            text = name if detail is None else f"{name}: {detail}"
            self.failures.append(text)
        return bool(ok)

    def require(self, name: str, ok: bool, detail: str | None = None) -> None:
        if not self.check(name, ok, detail):
            raise HarnessFailure(name if detail is None else f"{name}: {detail}")

    def metric(self, name: str, value: object) -> None:
        self.metrics[name] = value

    def timing(self, name: str, value: float) -> None:
        self.timings[name] = round(float(value), 4)

    def note(self, text: str) -> None:
        self.notes.append(text)

    def write(self) -> None:
        self.finished_at = utc_now()
        self.pass_ = (
            bool(self.checks)
            and all(ok for name, ok in self.checks.items() if name not in self.non_fatal)
            and not self.fatal
        )
        payload = {
            "harness": "follow-me-drone-agent/tools/sitl_bridge_live_harness.py",
            "schema": 1,
            "profile": self.profile,
            "scenario": self.scenario,
            "pass": self.pass_,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "fatal": self.fatal,
            "checks": self.checks,
            "metrics": self.metrics,
            "timings_s": self.timings,
            "failures": self.failures,
            "non_fatal": sorted(self.non_fatal),
            "notes": self.notes,
            "preflight": self.preflight,
            "ports": self.ports,
            "paths": self.paths,
            "command": self.command,
            "environment": self.env,
            "cleanup": self.cleanup,
            "sitl_pid": self.sitl_pid,
        }
        if self.report_path is None:
            raise RuntimeError("report_path was never assigned")
        self.report_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _bind_port(kind: int, port: int = 0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, kind)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    return sock


def _port_occupied(kind: int, port: int) -> bool:
    """Probe without SO_REUSEADDR, so a UDP occupant using reuse is still seen."""
    sock = socket.socket(socket.AF_INET, kind)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return True
    finally:
        sock.close()
    return False


def _arducopter_pids() -> set[int]:
    if shutil.which("pgrep") is None:
        return set()
    result = subprocess.run(["pgrep", "-x", "arducopter"], capture_output=True, text=True, check=False)
    return set(result.stdout.split())


def _ephemeral(kind: int, held: list[socket.socket], used: set[int], *, above: int = 2000) -> int:
    while True:
        sock = _bind_port(kind)
        port = sock.getsockname()[1]
        if port <= above or port in used:
            sock.close()
            continue
        held.append(sock)
        used.add(port)
        return port


def reserve_ports() -> tuple[dict[str, int], list[socket.socket], list[str]]:
    """Reserve every port SITL or the harness may bind.

    The base block is reserved defensively: serial0..2 are all overridden, so in
    the observed run only serial0 and serial2 bind, each to its explicit port, and
    the base block stays free; a future serial override change may need it.
    Port 9555 is SITL's Irlock port derived for instance 55 (9005 + 55*10), not a
    generic external port; real occupancy of either protocol is recorded as a warning.
    """
    held: list[socket.socket] = []
    ports: dict[str, int] = {}
    used: set[int] = set()
    warnings: list[str] = []
    ports["bridge"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["rc"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["sim_in"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["sim_out"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["serial2"] = _ephemeral(socket.SOCK_STREAM, held, used)
    ports["gcs"] = _ephemeral(socket.SOCK_STREAM, held, used)
    while True:
        base = _ephemeral(socket.SOCK_STREAM, held, used)
        if base + 8 > 65000:
            continue
        block: list[socket.socket] = []
        try:
            for offset in (2, 3, 5, 6, 7, 8):
                block.append(_bind_port(socket.SOCK_STREAM, base + offset))
        except OSError:
            for sock in block:
                sock.close()
            continue
        held.extend(block)
        used.update(base + offset for offset in (2, 3, 5, 6, 7, 8))
        ports["base"] = base
        break
    for kind, label in ((socket.SOCK_STREAM, "tcp"), (socket.SOCK_DGRAM, "udp")):
        if _port_occupied(kind, 9555):
            warnings.append(
                f"port 9555/{label} is occupied (SITL Irlock for instance {INSTANCE}); "
                "external console/Irlock collision possible"
            )
            continue
        try:
            held.append(_bind_port(kind, 9555))
        except OSError:
            warnings.append(
                f"port 9555/{label} is occupied (SITL Irlock for instance {INSTANCE}); "
                "external console/Irlock collision possible"
            )
    return ports, held, warnings


class RcSender(threading.Thread):
    def __init__(self, port: int) -> None:
        super().__init__(name="rc-sender", daemon=True)
        self.port = port
        self.kill = False
        self.neutral = False
        self.roll_pwm = 1500
        self.pitch_pwm = 1500
        self.yaw_pwm = 1500
        self.mode_pwm = 1500
        self._stop_event = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._was_started = False
        self._closed = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        next_t = time.monotonic()
        while not self._stop_event.is_set():
            values = [1500] * 16
            values[0] = max(1000, min(2000, int(self.roll_pwm)))
            values[1] = max(1000, min(2000, int(self.pitch_pwm)))
            values[2] = 1000 if self.neutral else 1500
            values[3] = max(1000, min(2000, int(self.yaw_pwm)))
            values[4] = max(1000, min(2000, int(self.mode_pwm)))
            values[5] = 1800 if self.kill else 1000
            try:
                self._sock.sendto(struct.pack("<16H", *values), ("127.0.0.1", self.port))
            except OSError:
                pass
            next_t += 1.0 / RC_HZ
            self._stop_event.wait(max(0.0, next_t - time.monotonic()))

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass
        if not self._closed:
            self._closed = True
            self._sock.close()


class GcsHeartbeat(threading.Thread):
    """Send a real GCS heartbeat from the connected master, pausable for failsafe.

    The bridge heartbeat is system 1 component 190, so only this system-255
    heartbeat updates ArduPilot's `SYSID_MYGCS` last-seen time. Pausing stops the
    sends but leaves the GCS TCP connection and every non-GCS process running.
    """

    def __init__(self, master) -> None:
        super().__init__(name="gcs-heartbeat", daemon=True)
        self.master = master
        self.error: str | None = None
        self.sent = 0
        self._paused = threading.Event()
        self._stop_event = threading.Event()
        self._send_lock = threading.RLock()
        self._was_started = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        while not self._stop_event.is_set():
            if not self._paused.is_set():
                try:
                    with self._send_lock:
                        if not self._paused.is_set() and not self._stop_event.is_set():
                            self.master.mav.heartbeat_send(
                                MAV_TYPE_GCS,
                                MAV_AUTOPILOT_INVALID,
                                0,
                                0,
                                0,
                            )
                            self.sent += 1
                except Exception as exc:  # pragma: no cover - diagnostic only
                    self.error = f"{type(exc).__name__}: {exc}"
            self._stop_event.wait(0.5)

    def pause(self) -> None:
        self._paused.set()
        with self._send_lock:
            pass

    def resume(self) -> None:
        self._paused.clear()

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass


class Poller(threading.Thread):
    def __init__(self, adapter: MavlinkAdapter, lock: "threading.RLock") -> None:
        super().__init__(name="adapter-poller", daemon=True)
        self.adapter = adapter
        self.lock = lock
        self._stop_event = threading.Event()
        self.error: str | None = None
        self._was_started = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                with self.lock:
                    self.adapter.poll()
            except Exception as exc:  # pragma: no cover - diagnostic only
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop_event.wait(0.05)

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass


class SelectiveDropTransport:
    """Test/SITL transport wrapper selectively dropping targeted COMMAND_LONG or COMMAND_ACK frames."""

    def __init__(self, inner, *, lock: threading.RLock | None = None) -> None:
        self._inner = inner
        self._lock = lock if lock is not None else threading.RLock()
        self._signing: MavlinkSigning | None = None
        self._drop_outbound_cmd: int | None = None
        self._drop_outbound_remaining: int = 0
        self._drop_inbound_ack_cmd: int | None = None
        self.dropped_outbound_confirmations: list[int] = []
        self.dropped_inbound_acks: int = 0

    @property
    def inner(self):
        return self._inner

    def set_signing(self, signing: MavlinkSigning | None) -> None:
        with self._lock:
            self._signing = signing

    def set_drop_outbound_command(self, command: int, count: int) -> None:
        if isinstance(command, bool) or not isinstance(command, int) or not 0 <= command <= 0xFFFF:
            raise ValueError("command must be an int in 0..65535")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("count must be a non-negative int")
        with self._lock:
            self._drop_outbound_cmd = command if count > 0 else None
            self._drop_outbound_remaining = count

    def set_drop_inbound_ack(self, command: int | None) -> None:
        if command is not None and (
            isinstance(command, bool) or not isinstance(command, int) or not 0 <= command <= 0xFFFF
        ):
            raise ValueError("command must be None or an int in 0..65535")
        with self._lock:
            self._drop_inbound_ack_cmd = command

    def clear_drops(self) -> None:
        with self._lock:
            self._drop_outbound_cmd = None
            self._drop_outbound_remaining = 0
            self._drop_inbound_ack_cmd = None

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._drop_outbound_cmd is not None and self._drop_outbound_remaining > 0:
                try:
                    fr = decode_frame(datagram, signing=self._signing, commit_signature=False)
                except MavlinkError:
                    fr = None
                if (
                    fr is not None
                    and fr.msgid == MSG_COMMAND_LONG
                    and int(fr.fields["command"]) == self._drop_outbound_cmd
                ):
                    self._drop_outbound_remaining -= 1
                    self.dropped_outbound_confirmations.append(int(fr.fields["confirmation"]))
                    return
            self._inner.send(datagram)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        with self._lock:
            try:
                raw = list(self._inner.poll(max_datagrams=max_datagrams))[:max_datagrams]
            except TypeError:
                raw = list(self._inner.poll())[:max_datagrams]
            if self._drop_inbound_ack_cmd is None:
                return raw
            kept: list[bytes] = []
            for dgram in raw:
                try:
                    fr = decode_frame(dgram, signing=self._signing, commit_signature=False)
                except MavlinkError:
                    fr = None
                if (
                    fr is not None
                    and fr.msgid == MSG_COMMAND_ACK
                    and int(fr.fields["command"]) == self._drop_inbound_ack_cmd
                ):
                    self.dropped_inbound_acks += 1
                    continue
                kept.append(dgram)
            return kept

    @property
    def local_address(self):
        return getattr(self._inner, "local_address")

    @property
    def peer(self):
        return getattr(self._inner, "peer", None)

    @property
    def link_state(self) -> str:
        state = getattr(self._inner, "link_state", None)
        return state if isinstance(state, str) else "unknown"

    @property
    def source_rejected(self) -> int:
        value = getattr(self._inner, "source_rejected", 0)
        return value if isinstance(value, int) else 0

    @property
    def transport_errors(self) -> int:
        value = getattr(self._inner, "transport_errors", 0)
        return value if isinstance(value, int) else 0

    @property
    def last_error(self) -> str | None:
        value = getattr(self._inner, "last_error", None)
        return value if isinstance(value, str) else None

    def close(self) -> None:
        with self._lock:
            closer = getattr(self._inner, "close", None)
            if callable(closer):
                closer()


class ClearObstaclePumper:
    """Short-lived thread streaming clear OBSTACLE_DISTANCE frames during checked arm/takeoff."""

    def __init__(self, adapter: MavlinkAdapter, lock: threading.RLock, interval_s: float = 0.1) -> None:
        self._adapter = adapter
        self._lock = lock
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent = 0
        self.error: str | None = None
        self._clear_bins = (OBSTACLE_DISTANCE_UNKNOWN_CM,) * OBSTACLE_DISTANCE_BINS

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="clear-obstacle-pumper", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    self._adapter.send_obstacle_distance(
                        self._clear_bins,
                        min_distance_cm=20,
                        max_distance_cm=2500,
                        increment_deg=5,
                        increment_f=5.0,
                        angle_offset_deg=0.0,
                        frame=MAV_FRAME_BODY_FRD,
                    )
                self.sent += 1
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                return
            self._stop.wait(self._interval_s)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def adapter_arguments() -> dict[str, object]:
    return dict(
        system_id=1,
        # ArduPilot drops packets whose sysid+compid equal its own (1/1) in
        # MAVLink_routing::check_and_forward, so the bridge uses the planner
        # component id instead of 1.
        component_id=190,
        target_system=1,
        target_component=1,
        accept_system_id=1,
        kill_channel=6,
        kill_threshold_us=1500,
        hover_speed_mps=2.0,
        climb_speed_mps=1.0,
        yaw_rate_dps=60.0,
        stale_after_s=2.0,
        heartbeat_interval_s=0.5,
    )


def finish_adapter_a(
    report: Report, poller: Poller, adapter: MavlinkAdapter, transport: AltitudeRefreshTransport
) -> None:
    """Stop the poller before closing so transport error checks cannot race close."""
    poller.stop()
    report.check("poller_a_error_none", poller.error is None, poller.error)
    adapter.close()
    adapter.close()
    report.check("a_close_idempotent", adapter.link_state == "closed")
    report.check("a_closed_send_raises", _send_raises(adapter))
    report.check("transport_errors_zero", transport.transport_errors == 0, transport.transport_errors)
    report.check(
        "outbound_decode_failures_zero",
        transport.outbound_decode_failures == 0,
        transport.outbound_decode_failures,
    )
    report.check(
        "known_decode_failures_final_zero",
        transport.known_decode_failures == 0,
        transport.known_decode_failures,
    )
    report.metric("transport_errors", transport.transport_errors)
    report.metric("source_rejected", transport.source_rejected)
    report.metric("adapter_a_frames", adapter.frames_decoded)
    report.metric("adapter_a_decode_errors_final", adapter.decode_error_count)
    report.metric("synthetic_altitudes", transport.synthetic_altitudes)
    report.metric("known_decode_failures", transport.known_decode_failures)
    report.metric("unknown_frames_final", transport.unknown_frames)
    report.metric("outbound_decode_failures", transport.outbound_decode_failures)


def verify_profile_pins(
    report: Report,
    profile: SitlProfile,
    *,
    head: str,
    tag: str,
    digest: str,
    allow_other: bool,
) -> None:
    """Verify source commit/tag and binary SHA-256 against the active SITL profile."""
    report.preflight["profile"] = profile.name
    report.preflight["source_commit"] = head
    report.preflight["source_tag"] = tag
    report.preflight["source_commit_expected"] = profile.commit
    report.preflight["source_tag_expected"] = profile.tag
    report.preflight["fence_breach_type_in_statustext"] = profile.fence_breach_type_in_statustext
    report.preflight["fence_clear_statustext"] = profile.fence_clear_statustext
    source_ok = head == profile.commit and tag == profile.tag
    report.check(
        "preflight_source_pin",
        source_ok,
        f"{head or 'none'} / {tag or 'none'} != {profile.commit} / {profile.tag}",
    )
    if not source_ok:
        if allow_other:
            report.non_fatal.add("preflight_source_pin")
            report.note("source pin mismatch allowed by FOLLOW_ME_SITL_ALLOW_OTHER=1")
        else:
            report.require("preflight_source_pin_fatal", False, "source commit/tag mismatch")

    report.preflight["binary_sha256"] = digest
    report.preflight["binary_sha256_expected"] = profile.sha256
    hash_ok = digest == profile.sha256
    report.check("preflight_binary_hash_match", hash_ok, digest or "missing")
    if not hash_ok:
        if allow_other:
            report.non_fatal.add("preflight_binary_hash_match")
            report.note("binary hash mismatch allowed by FOLLOW_ME_SITL_ALLOW_OTHER=1")
        else:
            report.require("preflight_binary_hash_fatal", False, "binary SHA-256 mismatch")


def _decode_ok(datagram: bytes | None) -> bool:
    if datagram is None:
        return False
    try:
        decode_frame(datagram)
    except MavlinkError:
        return False
    return True


def _send_raises(adapter: MavlinkAdapter) -> bool:
    try:
        adapter.send(Command(0.0, 0.0, 0.0))
    except MavlinkError:
        return True
    return False


class Runner:
    def __init__(
        self,
        report: Report,
        temp: Path,
        proc: subprocess.Popen,
        master,
        transport,
        adapter,
        lock: "threading.RLock",
    ) -> None:
        self.report = report
        self.temp = temp
        self.proc = proc
        self.master = master
        self.transport = transport
        self.adapter = adapter
        self.lock = lock
        self.council = Council(speed_scale_mps=adapter.hover_speed_mps)
        self.supervisor: SafetySupervisor | None = None
        self.last_command: Command | None = None
        self.anchor_t = 0.0
        self.anchor_e = 0.0
        self.anchor_n = 0.0
        self.anchor_heading = 0.0
        self.start_e = 0.0
        self.start_n = 0.0
        self.forward_raw_positive = False
        self.forward_frame = False
        self.along_track_max = 0.0
        self.forward_unlatched = True
        self.forward_no_kill = True
        self.forward_no_geofence = True
        self.zero_seen = False
        self.zero_violations = 0
        self.first_zero_t: float | None = None
        self.kill_checked = False
        self.release_checked = False

    def guided(self) -> None:
        mapping = self.master.mode_mapping() or {}
        if "GUIDED" not in mapping:
            raise HarnessFailure("GUIDED missing from mode mapping")
        guided = int(mapping["GUIDED"])
        self.master.mav.set_mode_send(
            self.master.target_system,
            mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            guided,
        )
        deadline = time.monotonic() + 10.0
        confirmed = 0
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=1.0)
            if hb is None or hb.get_srcSystem() != self.master.target_system:
                continue
            if hb.custom_mode == guided:
                confirmed += 1
                if confirmed >= 3:
                    break
        self.report.check("guided_heartbeats_3", confirmed >= 3, f"got {confirmed}")
        self.report.check("guided_custom_mode", confirmed >= 1)
        self.report.check("guided_flightmode", self.master.flightmode == "GUIDED", self.master.flightmode)
        self.report.require("guided_confirmed", confirmed >= 3 and self.master.flightmode == "GUIDED")

    def param(self, name: str) -> float | None:
        self.master.mav.param_request_read_send(
            self.master.target_system, self.master.target_component, name.encode(), -1
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
            if msg is not None and msg.param_id == name:
                return float(msg.param_value)
        return None

    def set_param(self, name: str, value: float, param_type: int, timeout: float = 3.0) -> float | None:
        self.master.mav.param_set_send(
            self.master.target_system,
            self.master.target_component,
            name.encode(),
            float(value),
            param_type,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
            if msg is not None and msg.param_id.rstrip("\x00") == name:
                return float(msg.param_value)
        return None

    def arm_checked(
        self,
        obs: FailsafeObservation | None = None,
        phase: str = "negative",
        timeout: float = 10.0,
    ) -> tuple[int | None, bool]:
        """Arm with GCS arming checks enabled (no force bit).

        STATUSTEXT pre-arm messages are fed to `obs` so the rejection reason is
        observable instead of being swallowed by `recv_match`.
        """
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            1,
            0,
            0,
            0,
            0,
            0,
            0,
        )
        deadline = time.monotonic() + timeout
        result: int | None = None
        last_send = time.monotonic()
        while time.monotonic() < deadline:
            msg = self.master.recv_msg()
            if msg is None:
                if result is not None:
                    break
                if time.monotonic() - last_send > 2.0:
                    self.master.mav.command_long_send(
                        self.master.target_system,
                        self.master.target_component,
                        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                        0,
                        1,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                    )
                    last_send = time.monotonic()
                time.sleep(0.02)
                continue
            if obs is not None:
                self.ingest_failsafe(obs, [msg], phase=phase)
            if (
                msg.get_type() == "COMMAND_ACK"
                and msg.command == mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM
            ):
                result = int(msg.result)
                if result != mavutil.mavlink.MAV_RESULT_IN_PROGRESS:
                    break
        deadline = time.monotonic() + 5.0
        armed = False
        while time.monotonic() < deadline:
            msg = self.master.recv_msg()
            if msg is None:
                time.sleep(0.02)
                continue
            if obs is not None:
                self.ingest_failsafe(obs, [msg], phase=phase)
            if msg.get_type() == "HEARTBEAT" and msg.get_srcSystem() == self.master.target_system:
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                if armed:
                    break
        return result, armed

    def wait_ekf(self) -> None:
        required = mavutil.mavlink.EKF_POS_HORIZ_ABS | mavutil.mavlink.EKF_POS_VERT_ABS
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        flags = 0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="EKF_STATUS_REPORT", blocking=True, timeout=2.0)
            if msg is None:
                continue
            flags = int(msg.flags)
            if flags & required == required:
                self.report.metric("ekf_flags", flags)
                self.report.timing("ekf_ready_s", BOOT_TIMEOUT_S - (deadline - time.monotonic()))
                return
        self.report.metric("ekf_flags", flags)
        self.report.require("ekf_position_flags", False, f"flags={flags}")

    def arm(self) -> None:
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            1,
            21196,
            0,
            0,
            0,
            0,
            0,
        )
        deadline = time.monotonic() + 10.0
        ack = None
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="COMMAND_ACK", blocking=True, timeout=1.0)
            if msg is not None and msg.command == mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM:
                ack = msg
                break
        self.report.require("arm_ack_accepted", ack is not None and ack.result == MAV_RESULT_ACCEPTED)
        deadline = time.monotonic() + 5.0
        armed = False
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=0.5)
            if hb is not None and hb.get_srcSystem() == self.master.target_system:
                armed = bool(hb.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                if armed:
                    break
        self.report.require("armed_bit", armed)

    def takeoff(self) -> None:
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            5.0,
        )
        deadline = time.monotonic() + 10.0
        ack = None
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="COMMAND_ACK", blocking=True, timeout=1.0)
            if msg is not None and msg.command == mavutil.mavlink.MAV_CMD_NAV_TAKEOFF:
                ack = msg
                break
        self.report.require("takeoff_ack", ack is not None and ack.result == MAV_RESULT_ACCEPTED)

        deadline = time.monotonic() + 40.0
        reached = False
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="GLOBAL_POSITION_INT", blocking=True, timeout=1.0)
            if msg is None:
                continue
            if msg.relative_alt / 1000.0 >= 3.0:
                reached = True
                break
        self.report.require("air_altitude_3m", reached)
        self.report.require("air_state_active", self.wait_air_state())

        self.wait_stable_hover()
        hover_altitude = self.report.metrics.get("hover_altitude_m")
        self.report.check(
            "hover_altitude_4_5_5_5m",
            isinstance(hover_altitude, (int, float)) and 4.5 <= hover_altitude <= 5.5,
            hover_altitude,
        )
        self.report.require("adapter_altitude_2_5m", self.adapter.altitude_m() >= 2.5, f"{self.adapter.altitude_m():.2f}")

    def wait_air_state(self) -> bool:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=0.5)
            if hb is None or hb.get_srcSystem() != self.master.target_system:
                continue
            armed = bool(hb.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            if armed and hb.system_status == mavutil.mavlink.MAV_STATE_ACTIVE:
                return True
        return False

    def wait_stable_hover(self) -> None:
        samples: list[tuple[float, float, float]] = []
        start = time.monotonic()
        deadline = start + 20.0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="GLOBAL_POSITION_INT", blocking=True, timeout=0.5)
            if msg is None:
                continue
            now = time.monotonic()
            alt = msg.relative_alt / 1000.0
            vz = msg.vz / 100.0
            samples.append((now, alt, vz))
            recent = [row for row in samples if now - row[0] <= 2.0]
            if len(recent) >= 3:
                span = recent[-1][0] - recent[0][0]
                lo = min(a for _, a, _ in recent)
                hi = max(a for _, a, _ in recent)
                calm = all(abs(v) <= 0.3 for _, _, v in recent)
                self.report.metric("hover_altitude_m", round(sum(a for _, a, _ in recent) / len(recent), 3))
                if span >= 1.5 and hi - lo <= 0.3 and calm:
                    self.report.timing("hover_stable_s", now - start)
                    self.report.metric("hover_altitude_range_m", hi - lo)
                    return
        recent = [row for row in samples if time.monotonic() - row[0] <= 2.0]
        if recent:
            self.report.metric("hover_altitude_m", round(sum(a for _, a, _ in recent) / len(recent), 3))
        self.report.metric("hover_sample_count", len(samples))
        self.report.metric("hover_last_span_s", round(recent[-1][0] - recent[0][0], 3) if len(recent) >= 2 else 0.0)
        self.report.metric("hover_last_range_m", round(max(a for _, a, _ in recent) - min(a for _, a, _ in recent), 3) if recent else None)
        self.report.metric("hover_last_max_vz_mps", round(max(abs(v) for _, _, v in recent), 3) if recent else None)
        self.report.require("stable_hover", False)

    def wait_fresh_adapter(self, adapter: MavlinkAdapter, timeout: float = 20.0) -> float:
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            with self.lock:
                adapter.poll()
            if adapter.fresh():
                return time.monotonic() - start
            time.sleep(0.05)
        raise HarnessFailure("adapter telemetry never became fresh")

    def setup_supervisor(
        self, *, max_radius_m: float = 30.0, max_altitude_m: float = 10.0
    ) -> SafetySupervisor:
        pose = self.adapter.pose()
        supervisor = SafetySupervisor(
            SafetyEnvelope(
                max_radius_m=max_radius_m,
                min_altitude_m=1.5,
                max_altitude_m=max_altitude_m,
                home_en=(pose.east, pose.north),
            )
        )
        supervisor.reset_kill(confirmed_disarmed=True)
        self.supervisor = supervisor
        return supervisor

    def fence_params(self, report: Report, scenario: str) -> dict[str, float | None]:
        expected = fence_expected(scenario)
        values = {name: self.param(name) for name in expected}
        report.metric("fence_params", values)
        mismatches = fence_param_mismatches(values, scenario)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"fence_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("fence_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def fence_tick(self, command: Command):
        with self.lock:
            return self.supervisor.step_adapter(self.adapter, command, now=self.adapter.now())

    def failsafe_params(self, report: Report, scenario: str) -> dict[str, float | None]:
        expected = failsafe_expected(scenario)
        values = {name: self.param(name) for name in expected}
        report.metric("failsafe_params", values)
        mismatches = failsafe_param_mismatches(values, scenario)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"failsafe_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("failsafe_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def combined_params(self, report: Report) -> dict[str, float | None]:
        expected = combined_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("combined_params", values)
        mismatches = combined_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"combined_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("combined_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def polygon_params(self, report: Report) -> dict[str, float | None]:
        expected = polygon_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("polygon_params", values)
        mismatches = polygon_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"polygon_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("polygon_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def dynamic_rtl_params(self, report: Report) -> dict[str, float | None]:
        expected = dynamic_rtl_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("dynamic_rtl_params", values)
        mismatches = dynamic_rtl_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"dynamic_rtl_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("dynamic_rtl_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def exclusion_params(self, report: Report) -> dict[str, float | None]:
        expected = exclusion_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("exclusion_params", values)
        mismatches = exclusion_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"exclusion_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("exclusion_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def signed_rtl_params(self, report: Report) -> dict[str, float | None]:
        expected = signed_rtl_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("signed_rtl_params", values)
        mismatches = signed_rtl_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"signed_rtl_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("signed_rtl_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def gnss_land_params(self, report: Report) -> dict[str, float | None]:
        expected = gnss_land_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("gnss_land_params", values)
        mismatches = gnss_land_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"gnss_land_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("gnss_land_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def link_recovery_params(self, report: Report) -> dict[str, float | None]:
        expected = link_recovery_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("link_recovery_params", values)
        mismatches = link_recovery_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"link_recovery_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("link_recovery_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def avoidance_params(self, report: Report) -> dict[str, float | None]:
        expected = avoidance_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("avoidance_params", values)
        mismatches = avoidance_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"avoidance_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("avoidance_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def gps_land_escalation_params(self, report: Report) -> dict[str, float | None]:
        expected = gps_land_escalation_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("gps_land_escalation_params", values)
        mismatches = gps_land_escalation_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"gps_land_esc_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("gps_land_esc_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def impaired_escalation_params(self, report: Report) -> dict[str, float | None]:
        expected = impaired_escalation_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("impaired_escalation_params", values)
        mismatches = impaired_escalation_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"imp_esc_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("imp_esc_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def health_gates_params(self, report: Report) -> dict[str, float | None]:
        expected = health_gates_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("health_gates_params", values)
        mismatches = health_gates_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(
                f"health_gates_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("health_gates_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def param_audit_replay_params(self, report: Report) -> dict[str, float | None]:
        expected = param_audit_replay_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("param_audit_replay_params", values)
        mismatches = param_audit_replay_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"par_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("par_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def pilot_takeover_actuator_params(self, report: Report) -> dict[str, float | None]:
        expected = pilot_takeover_actuator_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("pilot_takeover_actuator_params", values)
        mismatches = pilot_takeover_actuator_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"pta_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("pta_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def sensor_health_stick_override_params(self, report: Report) -> dict[str, float | None]:
        expected = sensor_health_stick_override_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("sensor_health_stick_override_params", values)
        mismatches = sensor_health_stick_override_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"shso_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("shso_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def wind_authority_attitude_gate_params(
        self, report: Report
    ) -> dict[str, float | None]:
        expected = wind_authority_attitude_gate_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("wind_authority_attitude_gate_params", values)
        mismatches = wind_authority_attitude_gate_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"waag_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("waag_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def redundancy_esc_gate_params(
        self, report: Report
    ) -> dict[str, float | None]:
        expected = redundancy_esc_gate_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("redundancy_esc_gate_params", values)
        mismatches = redundancy_esc_gate_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"reg_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("reg_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def ingest_failsafe(
        self,
        obs: FailsafeObservation,
        messages: list[object],
        *,
        phase: str,
        rtl_custom_mode: int | None = None,
    ) -> None:
        for msg in messages:
            kind = msg.get_type()
            if kind == "STATUSTEXT":
                if msg.get_srcSystem() != self.master.target_system:
                    continue
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                text = str(getattr(msg, "text", ""))
                obs.statustexts.append(text)
                if _is_failsafe_text(obs.marker, text):
                    if phase == "negative":
                        obs.negative_failsafe_seen = True
                    else:
                        obs.failsafe_statustext_seen = True
                if _is_prearm_text(obs.marker, text):
                    obs.prearm_statustext_seen = True
                if _is_cleared_text(obs.marker, text):
                    obs.cleared_statustext_seen = True
            elif kind == "HEARTBEAT":
                if msg.get_srcSystem() != self.master.target_system:
                    continue
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                status = int(msg.system_status)
                if status == MAV_STATE_CRITICAL:
                    if phase == "negative":
                        obs.negative_status_critical = True
                    else:
                        obs.status_critical_seen = True
                elif phase == "clear":
                    obs.clear_status_ok = True
                obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                obs.last_custom_mode = int(msg.custom_mode)
                if rtl_custom_mode is not None:
                    obs.mode_response_last = obs.last_custom_mode == rtl_custom_mode
                    if obs.mode_response_last:
                        obs.mode_response = True

    def failsafe_tick(
        self, obs: FailsafeObservation, *, phase: str, rtl_custom_mode: int | None = None
    ) -> None:
        if self.supervisor is not None:
            safe = self.fence_tick(Command(0.0, 0.0, 0.0))
            obs.supervisor_tick_count += 1
            if safe.clamped or any(
                reason.startswith(("geofence", "altitude")) for reason in safe.reasons
            ):
                obs.supervisor_clamped = True
            if safe.kill_latched:
                obs.supervisor_kill = True
        self.ingest_failsafe(
            obs, _drain_messages(self.master), phase=phase, rtl_custom_mode=rtl_custom_mode
        )

    def wait_failsafe_event(
        self,
        obs: FailsafeObservation,
        *,
        phase: str,
        timeout: float,
        rtl_custom_mode: int | None = None,
    ) -> float | None:
        start = time.monotonic()
        deadline = start + timeout
        while time.monotonic() < deadline:
            self.failsafe_tick(obs, phase=phase, rtl_custom_mode=rtl_custom_mode)
            if phase == "negative":
                if obs.negative_failsafe_seen and obs.negative_status_critical:
                    return time.monotonic() - start
            elif obs.failsafe_statustext_seen and obs.status_critical_seen:
                return time.monotonic() - start
            time.sleep(TICK_S)
        return None

    def wait_failsafe_clear(self, obs: FailsafeObservation, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.failsafe_tick(obs, phase="clear")
            if obs.cleared_statustext_seen and obs.clear_status_ok:
                return True
            time.sleep(TICK_S)
        return False

    def clamp_phase(self) -> None:
        """Exercise a temporary supervisor against live pose/altitude.

        The main supervisor and its state are untouched. Radius is measured from
        the current pose with a 0.1 m envelope; the temporary altitude ceiling is
        set 0.25 m below the sampled live altitude.
        """
        with self.lock:
            pose = self.adapter.pose()
            altitude = self.adapter.altitude_m()
            now = self.adapter.now()
        report = self.report
        report.metric("clamp_radius_pose_en", [round(pose.east, 3), round(pose.north, 3)])
        report.metric("clamp_altitude_before_m", round(altitude, 3))
        # The 0.25 m margin exceeds observed hover jitter, so a live re-poll
        # during step_adapter cannot cross back above the exact ceiling.
        ceiling_m = max(0.2, altitude - 0.25)
        report.metric("clamp_altitude_ceiling_m", ceiling_m)

        radius_supervisor = SafetySupervisor(
            SafetyEnvelope(max_radius_m=0.1, min_altitude_m=0.0, max_altitude_m=30.0, home_en=(pose.east, pose.north))
        )
        with self.lock:
            radius_safe = radius_supervisor.step_adapter(
                self.adapter,
                Command(0.0, 1.0, 0.0),
                now=now,
                dt=0.2,
                max_speed_mps=1.0,
                max_climb_mps=1.0,
            )
        report.metric("clamp_radius_forward", radius_safe.command.forward)
        report.check("clamp_radius_reason", "geofence_radius" in radius_safe.reasons, radius_safe.reasons)
        report.check("clamp_radius_clamped", radius_safe.clamped)
        report.check(
            "clamp_radius_forward_reduced",
            0.0 <= radius_safe.command.forward < 1.0,
            radius_safe.command.forward,
        )

        altitude_supervisor = SafetySupervisor(
            SafetyEnvelope(
                max_radius_m=50.0,
                min_altitude_m=0.0,
                max_altitude_m=ceiling_m,
                home_en=(pose.east, pose.north),
            )
        )
        with self.lock:
            altitude_safe = altitude_supervisor.step_adapter(
                self.adapter,
                Command(0.0, 0.0, 1.0),
                now=self.adapter.now(),
                dt=0.2,
                max_speed_mps=1.0,
                max_climb_mps=1.0,
            )
        report.metric("clamp_altitude_climb", altitude_safe.command.climb)
        report.check("clamp_altitude_reason", "altitude_ceiling" in altitude_safe.reasons, altitude_safe.reasons)
        report.check("clamp_altitude_clamped", altitude_safe.clamped)
        report.check("clamp_altitude_climb_zero", altitude_safe.command.climb == 0.0, altitude_safe.command.climb)

    def reading(self) -> Reading:
        pose = self.adapter.pose()
        elapsed = max(0.0, self.adapter.now() - self.anchor_t)
        east = self.anchor_e + 1.0 * elapsed * math.sin(math.radians(self.anchor_heading))
        north = self.anchor_n + 1.0 * elapsed * math.cos(math.radians(self.anchor_heading))
        estimate = offset_estimate(east - pose.east, north - pose.north, 1.0, pose.heading_deg)
        return Reading("phone_gnss", estimate, age_s=0.0)

    def tick(self) -> tuple[object, object]:
        with self.lock:
            now = self.adapter.now()
            result = self.council.tick([self.reading()], Conditions(), now=now, pose=self.adapter.pose())
            if result.hold_last_command and self.last_command is not None:
                command = self.last_command
            else:
                command = result.command
                self.last_command = command
            safe = self.supervisor.step_adapter(self.adapter, command, now=now)
            return result, safe

    def outbound_frames_since(self, mark: int) -> list[tuple[float, bytes]]:
        log = list(self.transport.sent_log)
        return log[mark:]

    def id84_since(
        self, mark: int, *, signing: MavlinkSigning | None = None
    ) -> list[tuple[float, bytes, dict[str, float]]]:
        rows = []
        for stamp, datagram in self.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram, signing=signing, commit_signature=False)
            except MavlinkError:
                continue
            if frame.msgid == MSG_SET_POSITION_TARGET_LOCAL_NED:
                rows.append((stamp, datagram, dict(frame.fields)))
        return rows

    @staticmethod
    def all_zero(fields: dict[str, float]) -> bool:
        return (
            fields["vx"] == 0.0
            and fields["vy"] == 0.0
            and fields["vz"] == 0.0
            and fields["yaw_rate"] == 0.0
        )

    def observe_setpoints(self, mark: int, phase: str) -> None:
        for _stamp, _datagram, fields in self.id84_since(mark):
            zero = self.all_zero(fields)
            if phase == "forward":
                if fields["vx"] > 0.0 and "first_forward_vx_mps" not in self.report.metrics:
                    self.report.metric("first_forward_vx_mps", fields["vx"])
                if 0.4 <= fields["vx"] <= 1.4 and fields["vy"] == 0.0 and fields["yaw_rate"] == 0.0:
                    if int(fields["type_mask"]) == TYPE_MASK_VELOCITY_YAW_RATE:
                        self.forward_frame = True
                        self.report.metric("forward_frame_vx_mps", fields["vx"])
                        self.report.metric("forward_frame_mask", int(fields["type_mask"]))
                        self.report.metric("forward_frame_vy_mps", fields["vy"])
                        self.report.metric("forward_frame_yaw_rate_rps", fields["yaw_rate"])
            elif phase in ("kill", "release", "relatch"):
                if self.zero_seen and not zero:
                    self.zero_violations += 1
                elif zero and not self.zero_seen:
                    self.zero_seen = True
                    self.first_zero_t = time.monotonic()

    def update_along(self) -> float:
        pose = self.adapter.pose()
        h = math.radians(self.anchor_heading)
        along = (pose.east - self.start_e) * math.sin(h) + (pose.north - self.start_n) * math.cos(h)
        self.along_track_max = max(self.along_track_max, along)
        return along

    def drive_for(self, seconds: float, *, phase: str = "forward", until=None) -> None:
        deadline = time.monotonic() + seconds
        next_t = time.monotonic()
        while time.monotonic() < deadline:
            mark = len(self.transport.sent_log)
            result, safe = self.tick()
            self.observe_setpoints(mark, phase)
            self.update_along()
            if phase == "forward":
                if result.command.forward > 0.0:
                    self.forward_raw_positive = True
                self.forward_no_kill = self.forward_no_kill and not safe.kill_latched and self.adapter.kill_reason() is None
                self.forward_no_geofence = self.forward_no_geofence and not any(
                    reason.startswith("geofence") for reason in safe.reasons
                )
                self.forward_unlatched = self.forward_unlatched and not safe.kill_latched
            if until is not None and until():
                return
            next_t += TICK_S
            time.sleep(max(0.0, next_t - time.monotonic()))

    def wait_report_rc(self, threshold: int, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            channels = self.transport.last_rc_channels
            if channels is not None and channels[5] >= threshold:
                return True
            time.sleep(0.05)
        return False

    def wait_zero(self, timeout: float = 0.5) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.zero_seen:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            time.sleep(0.05)
        return self.zero_seen

    def drift_for(self, seconds: float) -> float:
        start_pose = self.adapter.pose()
        start = time.monotonic()
        peak = 0.0
        samples: list[tuple[float, float, float]] = []
        while time.monotonic() - start < seconds:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            self.update_along()
            pose = self.adapter.pose()
            elapsed = time.monotonic() - start
            distance = math.hypot(pose.east - start_pose.east, pose.north - start_pose.north)
            peak = max(peak, distance)
            velocity = self.transport.last_velocity_ne
            speed = math.hypot(*velocity) if velocity is not None else None
            samples.append((round(elapsed, 2), round(distance, 3), round(speed, 3) if speed is not None else -1.0))
            time.sleep(0.05)
        self.report.metric("kill_drift_samples", samples)
        return peak

    def ensure_guided_armed(self) -> None:
        if self.master.flightmode != "GUIDED":
            self.guided()
        if not self.master.motors_armed():
            self.arm()
            self.takeoff()


def mark_cleaning_up(value: bool = True) -> None:
    """Toggle signal-handler cleanup guard so teardown is not interrupted."""
    global _CLEANING_UP
    _CLEANING_UP = value


def reset_stop_state() -> None:
    """Reset process-global signal/cleanup guards between in-process harness invocations."""
    global _CLEANING_UP, _STOP_SIGNAL
    _CLEANING_UP = False
    _STOP_SIGNAL = None


@dataclass
class DefaultCleanupState:
    """Mutable cleanup handles populated by the default scenario for outer finally teardown."""

    adapter_b: MavlinkAdapter | None = None
    poller_b: Poller | None = None
    sitl_stopped: bool = False

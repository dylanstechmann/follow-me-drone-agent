"""CLI argument parsing, report initialization, orchestration (`run`), and `main` entrypoint."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path

from follow_me.blackbox import (
    check_distinct_output_paths,
    validate_output_destination,
)
from follow_me.sitl_bridge import (
    AltitudeRefreshTransport,
    LinkImpairmentTransport,
    MavlinkAdapter,
    RecordingTransport,
    SYNTHETIC_ALTITUDE_COMPID,
    UdpTransport,
)

from .config import (
    ALLOW_OTHER,
    ALT_FENCE_SUPERVISOR_ALT_M,
    AUDIT_EXPORT_SCENARIOS,
    DEFAULT_PROFILE,
    FAILSAFE_SCENARIOS,
    FAILSAFE_SUPERVISOR_ALT_M,
    FAILSAFE_SUPERVISOR_RADIUS_M,
    FENCE_ALT_MAX_M,
    FENCE_SUPERVISOR_RADIUS_M,
    HARNESS_DESCRIPTION,
    HOME,
    IMPAIRED_ESC_SEED,
    INSTANCE,
    LINK_RECOVERY_SEED,
    PINNED_PYMAVLINK,
    SCENARIOS,
    SITL_PROFILES,
    mavutil,
    pymavlink,
    resolve_profile,
    resolve_sitl_paths,
)
from .helpers import write_capture_and_audit_exports
from .params import FENCE_SCENARIO_PARAM_LINES, param_lines
from .runtime import (
    DefaultCleanupState,
    GcsHeartbeat,
    HarnessFailure,
    Poller,
    RcSender,
    Report,
    Runner,
    SelectiveDropTransport,
    _arducopter_pids,
    _handle_stop,
    _pid_alive,
    adapter_arguments,
    finish_adapter_a,
    mark_cleaning_up,
    reserve_ports,
    reset_stop_state,
    verify_profile_pins,
)
from .scenarios import (
    run_altitude_phase,
    run_avoidance_phase,
    run_combined_phase,
    run_default_phase,
    run_dynamic_rtl_phase,
    run_exclusion_phase,
    run_failsafe_in_air,
    run_failsafe_negative_phase,
    run_fence_phase,
    run_gnss_land_phase,
    run_gps_land_escalation_phase,
    run_health_gates_phase,
    run_impaired_escalation_phase,
    run_link_recovery_phase,
    run_param_audit_replay_phase,
    run_pilot_takeover_actuator_phase,
    run_polygon_phase,
    run_redundancy_esc_phase,
    run_sensor_health_stick_override_phase,
    run_signed_rtl_phase,
    run_wind_authority_attitude_phase,
)


def parse_args(
    argv: list[str],
    env: Mapping[str, str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=HARNESS_DESCRIPTION)
    parser.add_argument("--report", help="report path (default: <temp>/report.json)")
    parser.add_argument("--scenario", choices=SCENARIOS, default="default")
    parser.add_argument(
        "--profile",
        default=None,
        help=(
            "pinned ArduPilot SITL profile "
            f"(choices: {', '.join(SITL_PROFILES)}; overrides FOLLOW_ME_SITL_PROFILE; "
            f"default: {DEFAULT_PROFILE})"
        ),
    )
    parser.add_argument(
        "--capture-out",
        default=None,
        help=(
            "export follow-me-mavlink-capture/1 JSON on any of the 20 scenarios "
            "(must be a non-symlink regular file distinct from --audit-out and --report; "
            "NOTE: unstripped captures of signed scenarios signed_rtl, link_recovery, "
            "gps_land_escalation, and impaired_escalation retain deterministic test "
            "SETUP_SIGNING (ID 256) frames)"
        ),
    )
    parser.add_argument(
        "--capture-strip-global",
        action="store_true",
        help=(
            "apply fail-closed privacy/secret allowlist when writing --capture-out "
            "(strips SETUP_SIGNING 256, AUTOPILOT_VERSION 148, SYSTEM_TIME 2, "
            "global-position IDs 24/33/242, unknown/dialect & malformed frames fail-closed; "
            "WARNING: stripping ID 24 GPS_RAW_INT removes GNSS telemetry, and stripping "
            "ID 148 AUTOPILOT_VERSION and ID 2 SYSTEM_TIME removes telemetry required for "
            "--require-firmware-capabilities and --max-system-time-rollback-ms in "
            "blackbox evaluate)"
        ),
    )
    parser.add_argument(
        "--audit-out",
        default=None,
        help=(
            "export follow-me-safety-audit/1 JSON (only with --scenario "
            "param_audit_replay, pilot_takeover_actuator, sensor_health_stick_override, "
            "wind_authority_attitude_gate, or redundancy_esc_gate; "
            "multi-supervisor and non-audit scenarios do not emit a single canonical "
            "supervisor audit; must be a non-symlink regular file distinct from "
            "--capture-out and --report)"
        ),
    )
    args = parser.parse_args(argv)
    try:
        profile = resolve_profile(args.profile, env=env)
    except ValueError as exc:
        parser.error(str(exc))
    args.profile = profile.name
    if args.audit_out is not None and args.scenario not in AUDIT_EXPORT_SCENARIOS:
        parser.error(
            "--audit-out is only supported with --scenario param_audit_replay, "
            "pilot_takeover_actuator, sensor_health_stick_override, "
            "wind_authority_attitude_gate, or redundancy_esc_gate (other scenarios do "
            "not emit a single canonical supervisor audit; --capture-out is supported on "
            "all 21 scenarios)"
        )
    if args.capture_strip_global and args.capture_out is None:
        parser.error("--capture-strip-global requires --capture-out")
    validated_cap: Path | None = None
    validated_aud: Path | None = None
    validated_rep: Path | None = None
    if args.capture_out is not None:
        try:
            validated_cap = validate_output_destination(args.capture_out, label="--capture-out")
        except ValueError as exc:
            parser.error(str(exc))
    if args.audit_out is not None:
        try:
            validated_aud = validate_output_destination(args.audit_out, label="--audit-out")
        except ValueError as exc:
            parser.error(str(exc))
    if args.report is not None:
        try:
            validated_rep = validate_output_destination(args.report, label="--report")
        except ValueError as exc:
            parser.error(str(exc))
    if validated_cap is not None and validated_aud is not None:
        try:
            check_distinct_output_paths(
                validated_cap,
                validated_aud,
                label_a="--capture-out",
                label_b="--audit-out",
            )
        except ValueError as exc:
            parser.error(str(exc))
    if validated_cap is not None and validated_rep is not None:
        try:
            check_distinct_output_paths(
                validated_cap,
                validated_rep,
                label_a="--capture-out",
                label_b="--report",
            )
        except ValueError as exc:
            parser.error(str(exc))
    if validated_aud is not None and validated_rep is not None:
        try:
            check_distinct_output_paths(
                validated_aud,
                validated_rep,
                label_a="--audit-out",
                label_b="--report",
            )
        except ValueError as exc:
            parser.error(str(exc))
    return args


def export_universal_capture(
    *,
    report: Report,
    scenario: str,
    capture_out_path: Path | None,
    capture_strip_global: bool,
    recorder: RecordingTransport | None,
    lock: threading.RLock,
    adapter_a: MavlinkAdapter | None = None,
    adapter_b: MavlinkAdapter | None = None,
    already_exported: bool = False,
    require_nonempty: bool = False,
    contain_errors: bool = False,
    exporter: Callable[..., None] = write_capture_and_audit_exports,
) -> bool:
    """Export captured MAVLink frames once for any scenario, optionally containing post-mortem errors.

    Returns True when a capture has been exported (either previously or in this call),
    and False when skipped (e.g. empty frames with `require_nonempty=True`) or contained.
    """
    if (
        already_exported
        or "capture_out" in report.paths
        or capture_out_path is None
        or recorder is None
    ):
        return bool(already_exported or "capture_out" in report.paths)
    try:
        with lock:
            frames_snapshot = recorder.frames()
            frames_dropped = recorder.frames_dropped
            av = adapter_a.autopilot_version() if adapter_a is not None else None
            if av is None and adapter_b is not None:
                av = adapter_b.autopilot_version()
        if require_nonempty and not frames_snapshot:
            return False
        fw_version = av.fw_version_str if av is not None else None
        report.metric("capture_frame_count", len(frames_snapshot))
        report.metric("capture_frames_dropped", frames_dropped)
        exporter(
            captured_frames=frames_snapshot,
            profile=report.profile,
            scenario=scenario,
            fw_version=fw_version,
            capture_out=capture_out_path,
            capture_strip_global=capture_strip_global,
        )
        report.paths["capture_out"] = str(capture_out_path.resolve())
        return True
    except Exception as exc:
        if not contain_errors:
            raise
        report.note(f"post-mortem capture export failed: {type(exc).__name__}: {exc}")
        return False


def run(report: Report, args: argparse.Namespace, temp: Path) -> None:
    reset_stop_state()
    profile = resolve_profile(getattr(args, "profile", None))
    report.profile = profile.name
    report.scenario = args.scenario
    report.report_path.parent.mkdir(parents=True, exist_ok=True)
    report.paths["report"] = str(report.report_path)
    report.paths["sitl_stdout"] = str(temp / "sitl.stdout.log")
    report.paths["sitl_stderr"] = str(temp / "sitl.stderr.log")
    report.paths["sitl_log"] = str(temp / "sitl.stderr.log")
    print(f"TEMP_DIR={temp}", flush=True)
    print(f"REPORT_PATH={report.report_path}", flush=True)
    print(f"SITL_LOG={report.paths['sitl_log']}", flush=True)
    print(f"SITL_STDOUT={report.paths['sitl_stdout']}", flush=True)
    print(f"SITL_STDERR={report.paths['sitl_stderr']}", flush=True)

    allow_other = ALLOW_OTHER or os.environ.get("FOLLOW_ME_SITL_ALLOW_OTHER") == "1"
    _root, venv, ardupilot_root, binary = resolve_sitl_paths(profile)
    report.preflight.update(
        {
            "profile": profile.name,
            "ardupilot_root": str(ardupilot_root),
            "binary": str(binary),
            "venv": str(venv),
            "python": sys.executable,
            "pymavlink": getattr(pymavlink, "__version__", "unknown"),
            "pymavlink_expected": PINNED_PYMAVLINK,
            "source_commit_expected": profile.commit,
            "source_tag_expected": profile.tag,
            "binary_sha256_expected": profile.sha256,
            "fence_breach_type_in_statustext": profile.fence_breach_type_in_statustext,
            "fence_clear_statustext": profile.fence_clear_statustext,
            "adapter_component_id": adapter_arguments()["component_id"],
            "synthetic_compid": SYNTHETIC_ALTITUDE_COMPID,
            "platform": platform.platform(),
            "allow_other_source": allow_other,
            "pgrep": shutil.which("pgrep") or "",
        }
    )
    report.env = {
        "FOLLOW_ME_SITL": os.environ.get("FOLLOW_ME_SITL"),
        "FOLLOW_ME_SITL_PROFILE": os.environ.get("FOLLOW_ME_SITL_PROFILE"),
        "FOLLOW_ME_SITL_ROOT": os.environ.get("FOLLOW_ME_SITL_ROOT"),
        "FOLLOW_ME_SITL_VENV": os.environ.get("FOLLOW_ME_SITL_VENV"),
        "ARDUPILOT_ROOT": os.environ.get("ARDUPILOT_ROOT"),
        "PYTHONPATH": os.environ.get("PYTHONPATH"),
        "python": sys.version,
    }

    report.require("posix", os.name == "posix")
    if not report.preflight["pgrep"]:
        report.note("pgrep missing; process-name cleanup checks are best-effort")
    installed_pymavlink = getattr(pymavlink, "__version__", "unknown")
    report.require("pymavlink_exact_version", installed_pymavlink == PINNED_PYMAVLINK, installed_pymavlink)
    report.require("ardupilot_root_exists", ardupilot_root.is_dir(), str(ardupilot_root))
    report.require("binary_exists", binary.is_file() and os.access(binary, os.X_OK), str(binary))
    report.require("sitl_venv_python", (venv / "bin" / "python").is_file())

    if (ardupilot_root / ".git").exists():
        head = subprocess.run(
            ["git", "-C", str(ardupilot_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        tag = subprocess.run(
            ["git", "-C", str(ardupilot_root), "describe", "--tags", "--exact-match"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    else:
        head, tag = "", ""
    digest = hashlib.sha256(binary.read_bytes()).hexdigest() if binary.is_file() else ""
    verify_profile_pins(
        report,
        profile,
        head=head,
        tag=tag,
        digest=digest,
        allow_other=allow_other,
    )
    report.preflight["binary_size"] = binary.stat().st_size if binary.is_file() else 0

    capture_out_arg = getattr(args, "capture_out", None)
    capture_strip_global = bool(getattr(args, "capture_strip_global", False))
    audit_out_arg = getattr(args, "audit_out", None)
    if audit_out_arg is not None and args.scenario not in AUDIT_EXPORT_SCENARIOS:
        raise HarnessFailure(
            "--audit-out is only supported with --scenario param_audit_replay, "
            "pilot_takeover_actuator, sensor_health_stick_override, "
            "wind_authority_attitude_gate, or redundancy_esc_gate"
        )
    if capture_strip_global and capture_out_arg is None:
        raise HarnessFailure("--capture-strip-global requires --capture-out")
    capture_out_path = (
        validate_output_destination(capture_out_arg, label="--capture-out")
        if capture_out_arg is not None
        else None
    )
    audit_out_path = (
        validate_output_destination(audit_out_arg, label="--audit-out")
        if audit_out_arg is not None
        else None
    )
    if capture_out_path is not None and audit_out_path is not None:
        check_distinct_output_paths(
            capture_out_path,
            audit_out_path,
            label_a="--capture-out",
            label_b="--audit-out",
        )
    if report.report_path is not None:
        if capture_out_path is not None:
            check_distinct_output_paths(
                capture_out_path,
                report.report_path,
                label_a="--capture-out",
                label_b="--report",
            )
        if audit_out_path is not None:
            check_distinct_output_paths(
                audit_out_path,
                report.report_path,
                label_a="--audit-out",
                label_b="--report",
            )

    (temp / "harness.parm").write_text("\n".join(param_lines(args.scenario)) + "\n", encoding="utf-8")
    tools_link = temp / "Tools"
    if not tools_link.exists():
        tools_link.symlink_to(ardupilot_root / "Tools", target_is_directory=True)

    ports, held, port_warnings = reserve_ports()
    report.ports.update(ports)
    for sock in held:
        sock.close()
    for warning in port_warnings:
        report.note(warning)

    rc: RcSender | None = None
    proc: subprocess.Popen | None = None
    transport: AltitudeRefreshTransport | None = None
    recorder: RecordingTransport | None = None
    adapter_a: MavlinkAdapter | None = None
    poller_a: Poller | None = None
    gcs_heartbeat: GcsHeartbeat | None = None
    master = None
    sitl_sigterm_clean = False
    sitl_sigkill_used = False
    capture_exported = False
    default_cleanup = DefaultCleanupState()
    lock = threading.RLock()
    spawned_pids: set[int] = set()
    pids_before = _arducopter_pids()
    report.cleanup["arducopter_pids_preexisting"] = sorted(pids_before)

    def _export_universal_capture(
        *, require_nonempty: bool = False, contain_errors: bool = False
    ) -> None:
        nonlocal capture_exported
        if export_universal_capture(
            report=report,
            scenario=args.scenario,
            capture_out_path=capture_out_path,
            capture_strip_global=capture_strip_global,
            recorder=recorder,
            lock=lock,
            adapter_a=adapter_a,
            adapter_b=default_cleanup.adapter_b,
            already_exported=capture_exported,
            require_nonempty=require_nonempty,
            contain_errors=contain_errors,
        ):
            capture_exported = True

    try:
        rc = RcSender(ports["rc"])
        rc.start()
        stdout = open(report.paths["sitl_stdout"], "wb")
        stderr = open(report.paths["sitl_stderr"], "wb")
        command = [
            str(binary),
            "--wipe",
            "--model",
            "quad",
            "--speedup",
            "1",
            "--instance",
            str(INSTANCE),
            "--home",
            HOME,
            "--defaults",
            f"Tools/autotest/default_params/copter.parm,{temp / 'harness.parm'}",
            "--serial0",
            f"tcp:{ports['gcs']}",
            "--serial1",
            f"udpclient:127.0.0.1:{ports['bridge']}",
            "--serial2",
            f"tcp:{ports['serial2']}",
            "--base-port",
            str(ports["base"]),
            "--rc-in-port",
            str(ports["rc"]),
            "--sim-port-in",
            str(ports["sim_in"]),
            "--sim-port-out",
            str(ports["sim_out"]),
        ]
        report.command = command
        proc = subprocess.Popen(command, cwd=temp, stdout=stdout, stderr=stderr)
        report.sitl_pid = proc.pid
        spawned_pids.add(proc.pid)
        report.cleanup["spawned_pids"] = sorted(spawned_pids)
        print(f"SITL_PID={proc.pid}", flush=True)
        stdout.close()
        stderr.close()

        impaired: LinkImpairmentTransport | None = None
        selective_drop: SelectiveDropTransport | None = None
        want_capture = (
            capture_out_path is not None or args.scenario in AUDIT_EXPORT_SCENARIOS
        )
        udp_transport = UdpTransport(local_port=ports["bridge"])
        if args.scenario == "link_recovery":
            impaired = LinkImpairmentTransport(
                udp_transport, seed=LINK_RECOVERY_SEED, lock=lock
            )
            transport = AltitudeRefreshTransport(impaired, lock=lock)
        elif args.scenario == "impaired_escalation":
            impaired = LinkImpairmentTransport(
                udp_transport, seed=IMPAIRED_ESC_SEED, lock=lock
            )
            selective_drop = SelectiveDropTransport(impaired, lock=lock)
            transport = AltitudeRefreshTransport(selective_drop, lock=lock)
        else:
            transport = AltitudeRefreshTransport(udp_transport, lock=lock)
        if want_capture:
            recorder = RecordingTransport(transport, lock=lock)
            adapter_a = MavlinkAdapter(recorder, **adapter_arguments())
        else:
            adapter_a = MavlinkAdapter(transport, **adapter_arguments())
        poller_a = Poller(adapter_a, lock)
        poller_a.start()

        master = None
        connect_deadline = time.monotonic() + 30.0
        last_connect_error: str | None = None
        while time.monotonic() < connect_deadline:
            try:
                master = mavutil.mavlink_connection(
                    f"tcp:127.0.0.1:{ports['gcs']}",
                    timeout=10,
                    source_system=255,
                    source_component=190,
                    autoreconnect=False,
                )
                break
            except OSError as exc:
                last_connect_error = f"{type(exc).__name__}: {exc}"
                time.sleep(0.2)
        report.require("gcs_connected", master is not None, last_connect_error)
        heartbeat = master.wait_heartbeat(timeout=40)
        report.require("gcs_heartbeat", heartbeat is not None)
        report.metric("gcs_heartbeat_sysid", heartbeat.get_srcSystem())
        report.metric("gcs_heartbeat_compid", heartbeat.get_srcComponent())
        if args.scenario in (
            "gcs_loss",
            "combined",
            "dynamic_rtl",
            "signed_rtl",
            "gnss_land",
            "link_recovery",
            "avoidance",
            "gps_land_escalation",
            "impaired_escalation",
            "health_gates",
            "param_audit_replay",
            "pilot_takeover_actuator",
            "sensor_health_stick_override",
            "wind_authority_attitude_gate",
            "redundancy_esc_gate",
        ):
            gcs_heartbeat = GcsHeartbeat(master)
            gcs_heartbeat.start()
            report.metric("gcs_heartbeat_started", True)
            report.metric(
                "gcs_heartbeat_source",
                [master.source_system, master.source_component],
            )

        runner = Runner(report, temp, proc, master, transport, adapter_a, lock)
        runner.master = master
        runner.wait_ekf()
        for name in ("WPNAV_ACCEL", "PSC_JERK_XY", "PSC_VELXY_P"):
            report.metric(f"param_{name}", runner.param(name))
        fresh_wait = runner.wait_fresh_adapter(adapter_a)
        report.timing("startup_fresh_s", fresh_wait)

        report.check("startup_heartbeat", adapter_a.link_state == "peer_seen", adapter_a.link_state)
        report.check("startup_frames_decoded", adapter_a.frames_decoded > 0, adapter_a.frames_decoded)
        report.check("startup_position_observed", transport.inbound_msg_counts.get(32, 0) > 0, transport.inbound_msg_counts.get(32, 0))
        report.check("startup_rc_observed", transport.last_rc_channels is not None)
        report.check("startup_known_decode_failures_zero", transport.known_decode_failures == 0, transport.known_decode_failures)
        if transport.known_decode_failures:
            report.metric("known_decode_error_samples", transport.known_decode_error_samples)
        report.check("startup_outbound_decode_failures_zero", transport.outbound_decode_failures == 0, transport.outbound_decode_failures)
        report.check(
            "startup_synthetic_altitude",
            transport.synthetic_altitudes > 0 and transport.last_synthetic_altitude_m is not None,
            transport.last_synthetic_altitude_m,
        )
        report.check("startup_mavlink2", transport.last_heartbeat_mavlink_version == 3, transport.last_heartbeat_mavlink_version)
        report.check("synthetic_compid_literal_190", transport.synthetic_compid == 190, transport.synthetic_compid)
        report.metric("adapter_a_decode_errors", adapter_a.decode_error_count)
        report.metric("unknown_frames", transport.unknown_frames)
        with lock:
            framing_errors_at_fresh = adapter_a.framing_error_count
            if recorder is not None:
                recorder.clear()

        def _finish_with_capture() -> None:
            _export_universal_capture()
            finish_adapter_a(report, poller_a, adapter_a, transport)

        if args.scenario in FENCE_SCENARIO_PARAM_LINES:
            runner.fence_params(report, args.scenario)
        elif args.scenario in FAILSAFE_SCENARIOS:
            runner.failsafe_params(report, args.scenario)
        elif args.scenario == "combined":
            runner.combined_params(report)
        elif args.scenario == "polygon":
            runner.polygon_params(report)
        elif args.scenario == "dynamic_rtl":
            runner.dynamic_rtl_params(report)
        elif args.scenario == "exclusion":
            runner.exclusion_params(report)
        elif args.scenario == "signed_rtl":
            runner.signed_rtl_params(report)
        elif args.scenario == "gnss_land":
            runner.gnss_land_params(report)
        elif args.scenario == "link_recovery":
            runner.link_recovery_params(report)
        elif args.scenario == "avoidance":
            runner.avoidance_params(report)
        elif args.scenario == "gps_land_escalation":
            runner.gps_land_escalation_params(report)
        elif args.scenario == "impaired_escalation":
            runner.impaired_escalation_params(report)
        elif args.scenario == "health_gates":
            runner.health_gates_params(report)
        elif args.scenario == "param_audit_replay":
            runner.param_audit_replay_params(report)
        elif args.scenario == "pilot_takeover_actuator":
            runner.pilot_takeover_actuator_params(report)
        elif args.scenario == "sensor_health_stick_override":
            runner.sensor_health_stick_override_params(report)
        elif args.scenario == "wind_authority_attitude_gate":
            runner.wind_authority_attitude_gate_params(report)
        elif args.scenario == "redundancy_esc_gate":
            runner.redundancy_esc_gate_params(report)

        if args.scenario == "combined":
            run_combined_phase(runner, report, adapter_a, transport, master, rc)
            _finish_with_capture()
            return
        if args.scenario == "polygon":
            run_polygon_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "dynamic_rtl":
            run_dynamic_rtl_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "exclusion":
            run_exclusion_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "signed_rtl":
            run_signed_rtl_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "gnss_land":
            run_gnss_land_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "link_recovery":
            assert impaired is not None
            run_link_recovery_phase(
                runner,
                report,
                adapter_a,
                transport,
                impaired,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "avoidance":
            run_avoidance_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "gps_land_escalation":
            run_gps_land_escalation_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "impaired_escalation":
            assert impaired is not None and selective_drop is not None
            run_impaired_escalation_phase(
                runner,
                report,
                adapter_a,
                transport,
                selective_drop,
                impaired,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "health_gates":
            run_health_gates_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            _finish_with_capture()
            return
        if args.scenario == "param_audit_replay":
            assert recorder is not None
            run_param_audit_replay_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=capture_out_path,
                capture_strip_global=capture_strip_global,
                audit_out=audit_out_path,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "pilot_takeover_actuator":
            assert recorder is not None
            run_pilot_takeover_actuator_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=capture_out_path,
                capture_strip_global=capture_strip_global,
                audit_out=audit_out_path,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "sensor_health_stick_override":
            assert recorder is not None
            run_sensor_health_stick_override_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=capture_out_path,
                capture_strip_global=capture_strip_global,
                audit_out=audit_out_path,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "wind_authority_attitude_gate":
            assert recorder is not None
            run_wind_authority_attitude_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=capture_out_path,
                capture_strip_global=capture_strip_global,
                audit_out=audit_out_path,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "redundancy_esc_gate":
            assert recorder is not None
            run_redundancy_esc_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=capture_out_path,
                capture_strip_global=capture_strip_global,
                audit_out=audit_out_path,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario in FAILSAFE_SCENARIOS:
            runner.setup_supervisor(
                max_radius_m=FAILSAFE_SUPERVISOR_RADIUS_M,
                max_altitude_m=FAILSAFE_SUPERVISOR_ALT_M,
            )
            report.check(
                f"{args.scenario}_supervisor_envelope_500",
                runner.supervisor.envelope.max_radius_m == FAILSAFE_SUPERVISOR_RADIUS_M
                and runner.supervisor.envelope.max_altitude_m == FAILSAFE_SUPERVISOR_ALT_M,
                [
                    runner.supervisor.envelope.max_radius_m,
                    runner.supervisor.envelope.max_altitude_m,
                ],
            )
            runner.guided()
            run_failsafe_negative_phase(runner, report, master, args.scenario, rc, gcs_heartbeat)
            runner.takeoff()
            run_failsafe_in_air(
                runner, report, adapter_a, master, args.scenario, rc, gcs_heartbeat
            )
            _finish_with_capture()
            return
        runner.guided()
        runner.arm()
        runner.takeoff()
        if args.scenario == "fence":
            runner.setup_supervisor(
                max_radius_m=FENCE_SUPERVISOR_RADIUS_M, max_altitude_m=FENCE_ALT_MAX_M
            )
            report.check(
                "fence_supervisor_envelope_500",
                runner.supervisor.envelope.max_radius_m == FENCE_SUPERVISOR_RADIUS_M,
                runner.supervisor.envelope.max_radius_m,
            )
            run_fence_phase(runner, report, adapter_a, transport, master)
            _finish_with_capture()
            return
        if args.scenario == "altitude":
            runner.setup_supervisor(
                max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
                max_altitude_m=ALT_FENCE_SUPERVISOR_ALT_M,
            )
            report.check(
                "altitude_fence_supervisor_envelope",
                runner.supervisor.envelope.max_radius_m == FENCE_SUPERVISOR_RADIUS_M
                and runner.supervisor.envelope.max_altitude_m == ALT_FENCE_SUPERVISOR_ALT_M,
                [
                    runner.supervisor.envelope.max_radius_m,
                    runner.supervisor.envelope.max_altitude_m,
                ],
            )
            run_altitude_phase(runner, report, adapter_a, master)
            _finish_with_capture()
            return
        run_default_phase(
            runner,
            report,
            adapter_a,
            transport,
            poller_a,
            rc,
            proc,
            lock,
            default_cleanup,
            recorder=recorder,
            on_before_close=_export_universal_capture,
        )
    finally:
        mark_cleaning_up(True)
        if default_cleanup.sitl_stopped and proc is not None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except OSError:
                pass
        if default_cleanup.poller_b is not None:
            default_cleanup.poller_b.stop()
            if "poller_b_error_none" not in report.checks:
                report.check(
                    "poller_b_error_none",
                    default_cleanup.poller_b.error is None,
                    default_cleanup.poller_b.error,
                )
        if poller_a is not None:
            poller_a.stop()
            if "poller_a_error_none" not in report.checks:
                report.check("poller_a_error_none", poller_a.error is None, poller_a.error)
        _export_universal_capture(require_nonempty=True, contain_errors=True)
        for adapter in (default_cleanup.adapter_b, adapter_a):
            if adapter is not None:
                try:
                    adapter.close()
                except Exception:
                    pass
        if gcs_heartbeat is not None:
            gcs_heartbeat.stop()
            if "gcs_heartbeat_error_none" not in report.checks:
                report.check(
                    "gcs_heartbeat_error_none",
                    gcs_heartbeat.error is None,
                    gcs_heartbeat.error,
                )
            report.metric("gcs_heartbeats_sent", gcs_heartbeat.sent)
        if rc is not None:
            rc.stop()
        if master is not None:
            try:
                master.close()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=10)
                sitl_sigterm_clean = True
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                proc.wait(timeout=10)
                sitl_sigkill_used = True
        if proc is not None:
            report.cleanup["sitl_returncode"] = proc.returncode
        report.cleanup["sigterm_clean"] = sitl_sigterm_clean
        report.cleanup["sigkill_used"] = sitl_sigkill_used
        time.sleep(0.2)
        alive = [pid for pid in spawned_pids if _pid_alive(pid)]
        pids_after = _arducopter_pids()
        report.cleanup["arducopter_pids_after"] = sorted(pids_after)
        report.cleanup["spawned_pids_alive"] = alive
        report.check("sitl_terminated", proc is not None and proc.poll() is not None)
        report.check("no_spawned_sitl_remains", not alive, ",".join(str(pid) for pid in alive))
        if proc is not None:
            report.check("sitl_sigterm_clean", sitl_sigterm_clean)
        report.check("sitl_sigkill_not_used", not sitl_sigkill_used)


def new_report(args: argparse.Namespace) -> Report:
    """Build the report before any temp directory exists so early failures keep their scenario."""
    report = Report()
    report.profile = getattr(args, "profile", DEFAULT_PROFILE)
    report.scenario = args.scenario
    report.report_path = (
        Path(args.report).resolve()
        if args.report
        else Path(tempfile.gettempdir()) / f"follow-me-sitl-report-{os.getpid()}.json"
    )
    return report


def main(argv: list[str]) -> int:
    reset_stop_state()
    args = parse_args(argv)
    report = new_report(args)
    report.report_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, _handle_stop)
        print("HANDLERS_READY=1", flush=True)
        temp = Path(tempfile.mkdtemp(prefix="follow-me-sitl-"))
        if args.report is None:
            report.report_path = temp / "report.json"
        report.paths["temp_dir"] = str(temp)
        run(report, args, temp)
    except HarnessFailure as exc:
        report.fatal = str(exc)
    except Exception:
        report.fatal = traceback.format_exc()
    finally:
        try:
            report.write()
        except Exception:
            traceback.print_exc()
    print(f"REPORT={report.report_path}", flush=True)
    print(f"PASS={report.pass_}", flush=True)
    for failure in report.failures:
        check_name = failure.split(":", 1)[0]
        label = "WARN" if check_name in report.non_fatal else "FAIL"
        print(f"{label} {failure}", flush=True)
    if report.fatal:
        print(report.fatal, flush=True)
    return 0 if report.pass_ else 1

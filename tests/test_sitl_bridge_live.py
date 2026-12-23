"""Opt-in live ArduPilot SITL gate. Skipped unless FOLLOW_ME_SITL=1 on POSIX.

Selects pinned ArduPilot release line via `FOLLOW_ME_SITL_PROFILE` (`copter-4.6.3`
default under `/tmp/ardupilot-sitl`, or `copter-4.5.7` under `/tmp/ardupilot-sitl-45`).

The test itself never imports pymavlink. It runs the live harness under the pinned
SITL virtual environment, with the repository src on PYTHONPATH, a 480 s timeout and
its own process group, then dumps the JSON report plus both SITL output logs on
failure. Separate opt-in tests cover:
- default bridge/supervisor/council gate (`--scenario default`)
- autopilot circle fence (`--scenario fence`) and altitude cap (`--scenario altitude`)
- autopilot RC-loss (`--scenario rc_loss`) and GCS-loss (`--scenario gcs_loss`) failsafes
- unified combined-safety gate with live follow, ATTITUDE yaw, read-only HEARTBEAT
  state, low-battery RTL, descent, touchdown and auto-disarm (`--scenario combined`)
- autopilot polygon inclusion fence uploaded via MAV_MISSION_TYPE_FENCE before checked
  arming, breached with direct MavlinkAdapter FENCE_STATUS and SYS_STATUS telemetry
  (`--scenario polygon`)
- dynamic wind/turbulence turning-and-stopping live Council(follow_filtered=True) follow
  with sensor-dropout escalation through DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED
  -> bridge COMMAND_LONG(RTL) -> serial1 COMMAND_ACK -> non-GUIDED setpoint suppression ->
  autonomous RTL descent, SIM Hit ground, and persistent auto-disarm (`--scenario dynamic_rtl`)
- multi-polygon inclusion + interior exclusion fence uploaded via MAV_MISSION_TYPE_FENCE
  before checked arming, software exclusion-clamp probe, autopilot interior exclusion breach
  while inside outer inclusion square, direct MavlinkAdapter FENCE_STATUS/STATUSTEXT/SYS_STATUS,
  RTL return and breach clear (`--scenario exclusion`)
- cryptographically signed MAVLink 2 link provisioned via SETUP_SIGNING on serial1 with
  negative unsigned/tampered/replayed/armed-rotation proofs, multi-sensor signed follow
  (phone_gnss + tag_gnss + BLE/ToF range_only + close_approach_camera_gate_m), signed
  COMMAND_LONG(RTL) / COMMAND_ACK / STATUSTEXT, non-GUIDED suppression, touchdown, and
  persistent auto-disarm (`--scenario signed_rtl`)
- 15-message bridge GNSS/global/landed telemetry (`GPS_RAW_INT`, `GLOBAL_POSITION_INT`,
  `EXTENDED_SYS_STATE`), live `drone_pose()` + `companion_estimate()` + `places.active_places()`
  follow, `SIM_GPS_DISABLE=1` early software `gps_no_3d_fix` clamp ahead of EKF variance,
  autopilot EKF failsafe `LAND`, `LOCAL_POSITION_NED` stale fail-closed layer while
  `GLOBAL_POSITION_INT` + `EXTENDED_SYS_STATE` stay fresh through touchdown/auto-disarm
  (`--scenario gnss_land`)
- signed link under deterministic RF drop/reorder/blackout (`LinkImpairmentTransport`),
  short non-stale burst fade, `FENCE_ACTION=4` (`BRAKE`) non-GUIDED suppression and
  signed `COMMAND_LONG(DO_SET_MODE -> GUIDED)` breach-clear recovery, two-tier battery
  failsafe (`LOW -> RTL` + software `min_battery_voltage_v` gate, `CRT -> LAND` ->
  `EXTENDED_SYS_STATE` touchdown/auto-disarm), and transport-layer 2.6 s RF blackout
  stale fail-closed + latched recovery (`--scenario link_recovery`)
- 18-message bridge proximity avoidance, downward rangefinder AGL & Report-Only fence
  gate (`HOME_POSITION`, `DISTANCE_SENSOR`, `OBSTACLE_DISTANCE`): `MAV_CMD_REQUEST_MESSAGE`
  home alignment, negative PreArm without proximity data -> positive checked arming after
  `OBSTACLE_DISTANCE` health, 3D rangefinder climb/descent + `min_ground_clearance_m`
  floor clamp, autopilot virtual-wall avoidance (`PRX1_TYPE=2`, `AVOID_ENABLE=2`) +
  software `min_obstacle_distance_m` clamp, `FENCE_ACTION=0` Report-Only breach +
  `SafetySupervisor(suppress_on_fence_breach=True)`, and RTL touchdown/auto-disarm
  (`--scenario avoidance`)
- disarmed MAVLink 2 key rotation (`key_a -> key_b`) revoking retired `key_a` on both
  inbound telemetry and outbound autopilot commands, signed `HOME_POSITION`, live
  camera-in-the-loop + `WeatherReport` attention + bystander outlier rejection, active
  `SafetySupervisor(escalate_on_gps_loss=True)` single-shot signed `LAND` ahead of EKF
  failsafe on `SIM_GPS_DISABLE=1`, touchdown/auto-disarm, and live manual RC kill
  priority over active LAND escalation (`--scenario gps_land_escalation`)
- reliable ACK- and mode-confirmed bounded escalation retries under RF loss, wire-level
  sequence-gap separation (`wire_seq_gap_events == 0` under 0% impairment while legacy
  `seq_gap_events > 0`), signed out-of-order UTF-8 multi-chunk `STATUSTEXT` reassembly,
  dropped outbound `COMMAND_LONG(RTL)` recovery at `confirmation=2`, `GUIDED` recovery +
  `reset_escalation()`, and dropped inbound `COMMAND_ACK(LAND)` mode-transition
  confirmation through `EXTENDED_SYS_STATE` touchdown and auto-disarm
  (`--scenario impaired_escalation`)
- 21-message bridge health telemetry & opt-in `SafetySupervisor` gates (`BATTERY_STATUS`
  147, `EKF_STATUS_REPORT` 193 `ardupilotmega`, `VIBRATION` 241): explicit
  `MAV_CMD_SET_MESSAGE_INTERVAL` stream requests (keeping `SR1_EXTRA3=0` on all scenarios),
  baseline OK battery + healthy EKF + live vibration decode, `SIM_VIB_MOT_MAX` +
  `SIM_ACC1_RND` elevation + `max_vibration_mps2` clamp, `SIM_BATT_VOLTAGE` drop
  (`OK -> LOW -> CRITICAL`) + `require_battery_ok` / `min_battery_remaining_pct` clamping,
  and `SIM_GPS_DISABLE=1` EKF degradation with `FS_EKF_ACTION=2` (`AltHold`) + active
  `escalate_on_ekf_unhealthy=True` `LAND` from `GUIDED` (`mode_before_land_cmd == 4`)
  confirmed by live `HEARTBEAT` through touchdown and auto-disarm with zero fence breach
  (`--scenario health_gates`)
- 25-message bridge serial1 parameter readback (`PARAM_REQUEST_READ` 20 / `PARAM_VALUE` 22),
  live `VFR_HUD` (74) & `POWER_STATUS` (125) with `min_board_voltage_v` pass/clamp bracket,
  opt-in GNSS quality gates (`SIM_GPS_NUMSATS=7`, `SIM_GPS_ACC=3.5`, live HDOP bracket),
  local-only `SafetyDecisionRecord` / `audit_summary()` trail, RTL touchdown/auto-disarm with
  zero fence breach, and black-box `RecordingTransport` JSON capture -> privacy strip ->
  deterministic offline `ReplayTransport` parity (`--scenario param_audit_replay`)
- 29-message bridge firmware/capability (`AUTOPILOT_VERSION` 148), nav/actuator/clock
  telemetry (`NAV_CONTROLLER_OUTPUT` 62, `SERVO_OUTPUT_RAW` 36, `SYSTEM_TIME` 2), live
  `FLTMODE_CH 5` pilot RC takeover (`GUIDED -> LOITER -> GUIDED`) with `autopilot_non_guided`
  clamping and resumption, `SIM_ENGINE_FAIL 0` + partial `SIM_ENGINE_MUL` motor saturation
  gating (`servo_output_saturated`) and recovery, RTL touchdown/auto-disarm with zero fence
  breach, and `RecordingTransport -> loads_capture_envelope() -> ReplayTransport` exact audit
  parity (`--scenario pilot_takeover_actuator`)
- external SIGTERM cleanup once SITL is running, and early SIGTERM report writing.
"""

import json
import os
import re
import select
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OPT_IN = os.environ.get("FOLLOW_ME_SITL") == "1"
POSIX = os.name == "posix"
VENV_PYTHON = Path(os.environ.get("FOLLOW_ME_SITL_VENV", "/tmp/sitl-venv")) / "bin" / "python"
HARNESS = ROOT / "tools" / "sitl_bridge_live_harness.py"
TIMEOUT_S = 480

pytestmark = pytest.mark.skipif(
    not (OPT_IN and POSIX),
    reason="set FOLLOW_ME_SITL=1 on POSIX to run the live SITL gate",
)


def _expected_profile() -> str:
    return os.environ.get("FOLLOW_ME_SITL_PROFILE") or "copter-4.6.3"


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env.setdefault("FOLLOW_ME_SITL_VENV", "/tmp/sitl-venv")
    if not env.get("FOLLOW_ME_SITL_PROFILE"):
        env.setdefault("FOLLOW_ME_SITL_ROOT", "/tmp/ardupilot-sitl")
    return env


def _marker(text: str, name: str) -> Path | None:
    match = re.search(rf"^{name}=(.+)$", text, re.MULTILINE)
    return Path(match.group(1).strip()) if match else None


def _tail(path: Path | None, lines: int = 80) -> str:
    if path is None or not path.is_file():
        return "(missing)"
    try:
        data = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return f"(unreadable: {exc})"
    return "\n".join(data[-lines:])


def _dump(stdout: str, stderr: str, outcome: str) -> str:
    combined = stdout + "\n" + stderr
    report_path = _marker(combined, "REPORT_PATH")
    sitl_stdout = _marker(combined, "SITL_STDOUT")
    sitl_stderr = _marker(combined, "SITL_STDERR")
    temp_dir = _marker(combined, "TEMP_DIR")
    parts = [outcome, f"report_path={report_path}", f"temp_dir={temp_dir}"]
    if report_path is not None and report_path.is_file():
        try:
            parts.append("report:\n" + json.dumps(json.loads(report_path.read_text(encoding="utf-8")), indent=2))
        except (OSError, json.JSONDecodeError) as exc:
            parts.append(f"report unreadable: {exc}")
    parts.append(f"sitl_stdout_tail ({sitl_stdout}):\n{_tail(sitl_stdout)}")
    parts.append(f"sitl_stderr_tail ({sitl_stderr}):\n{_tail(sitl_stderr)}")
    parts.append(f"harness_stdout:\n{stdout[-4000:]}")
    parts.append(f"harness_stderr:\n{stderr[-4000:]}")
    return "\n\n".join(parts)


def _signal_group(proc: subprocess.Popen, signum: int) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signum)
    except ProcessLookupError:
        pass


def _start_harness(extra: list[str] | None = None) -> subprocess.Popen:
    assert VENV_PYTHON.is_file(), f"missing SITL venv python: {VENV_PYTHON}"
    return subprocess.Popen(
        [str(VENV_PYTHON), str(HARNESS), *(extra or [])],
        cwd=ROOT,
        env=_child_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def test_live_sitl_gate() -> None:
    proc = _start_harness()
    try:
        stdout, stderr = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        pytest.fail(_dump(stdout, stderr, f"harness timed out after {TIMEOUT_S} s"))

    if proc.returncode != 0:
        pytest.fail(_dump(stdout, stderr, f"harness exited {proc.returncode}"))

    combined = stdout + "\n" + stderr
    report_path = _marker(combined, "REPORT_PATH")
    assert report_path is not None and report_path.is_file(), "harness did not write a report"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(f"live SITL report: {report_path}")
    print(json.dumps(report.get("checks", {}), indent=2, sort_keys=True))
    print(json.dumps(report.get("metrics", {}), indent=2, sort_keys=True))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    assert report.get("pass") is True, _dump(stdout, stderr, "report did not pass")


FENCE_REQUIRED_CHECKS = (
    "fence_params_applied",
    "fence_supervisor_envelope_500",
    "fence_status_stream_clear_before_breach",
    "fence_breach_status",
    "fence_breach_type_boundary",
    "fence_breach_count",
    "fence_breach_distance_over_radius",
    "fence_statustext_breach",
    "fence_mode_rtl",
    "fence_mode_stays_rtl",
    "fence_still_armed",
    "fence_supervisor_no_clamp",
    "fence_supervisor_no_kill",
    "fence_supervisor_forward_at_breach",
    "fence_forward_frame_beyond_fence",
    "fence_return_motion_2m",
    "fence_breach_cleared",
    "fence_final_inside_radius",
    "fence_response_complete",
)


def test_live_sitl_fence_gate() -> None:
    proc = _start_harness(["--scenario", "fence"])
    try:
        stdout, stderr = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        pytest.fail(_dump(stdout, stderr, f"fence harness timed out after {TIMEOUT_S} s"))

    if proc.returncode != 0:
        pytest.fail(_dump(stdout, stderr, f"fence harness exited {proc.returncode}"))

    combined = stdout + "\n" + stderr
    report_path = _marker(combined, "REPORT_PATH")
    assert report_path is not None and report_path.is_file(), "fence harness did not write a report"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(f"live SITL fence report: {report_path}")
    print(json.dumps(report.get("checks", {}), indent=2, sort_keys=True))
    print(json.dumps(report.get("metrics", {}), indent=2, sort_keys=True))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    assert report.get("scenario") == "fence", report.get("scenario")
    assert report.get("pass") is True, _dump(stdout, stderr, "fence report did not pass")
    checks = report.get("checks", {})
    for name in FENCE_REQUIRED_CHECKS:
        assert checks.get(name) is True, f"{name} was not true: {checks.get(name)!r}"


ALTITUDE_REQUIRED_CHECKS = (
    "fence_params_applied",
    "fence_param_fence_type",
    "fence_param_fence_alt_max",
    "fence_param_fence_enable",
    "altitude_fence_supervisor_envelope",
    "altitude_fence_status_stream_clear_before_breach",
    "altitude_fence_breach_status",
    "altitude_fence_breach_type_maxalt",
    "altitude_fence_breach_count",
    "altitude_fence_breach_at_or_above_cap",
    "altitude_fence_statustext_maxalt",
    "altitude_fence_mode_rtl",
    "altitude_fence_mode_stays_rtl",
    "altitude_fence_still_armed",
    "altitude_fence_supervisor_no_clamp",
    "altitude_fence_supervisor_no_kill",
    "altitude_fence_supervisor_climb_at_breach",
    "altitude_fence_climb_frame_above_cap",
    "altitude_fence_descent_2m",
    "altitude_fence_breach_cleared",
    "altitude_fence_final_below_cap",
    "altitude_fence_response_complete",
)


def test_live_sitl_altitude_fence_gate() -> None:
    proc = _start_harness(["--scenario", "altitude"])
    try:
        stdout, stderr = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        pytest.fail(_dump(stdout, stderr, f"altitude harness timed out after {TIMEOUT_S} s"))

    if proc.returncode != 0:
        pytest.fail(_dump(stdout, stderr, f"altitude harness exited {proc.returncode}"))

    combined = stdout + "\n" + stderr
    report_path = _marker(combined, "REPORT_PATH")
    assert report_path is not None and report_path.is_file(), "altitude harness did not write a report"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(f"live SITL altitude report: {report_path}")
    print(json.dumps(report.get("checks", {}), indent=2, sort_keys=True))
    print(json.dumps(report.get("metrics", {}), indent=2, sort_keys=True))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    assert report.get("scenario") == "altitude", report.get("scenario")
    assert report.get("pass") is True, _dump(stdout, stderr, "altitude report did not pass")
    checks = report.get("checks", {})
    for name in ALTITUDE_REQUIRED_CHECKS:
        assert checks.get(name) is True, f"{name} was not true: {checks.get(name)!r}"


def test_live_sitl_harness_sigterm_cleans_up() -> None:
    proc = _start_harness()
    collected: list[str] = []
    pid_line: str | None = None
    deadline = time.monotonic() + 90.0
    try:
        while time.monotonic() < deadline and proc.poll() is None:
            ready, _, _ = select.select([proc.stdout], [], [], 1.0)
            if not ready:
                continue
            line = proc.stdout.readline()
            if not line:
                break
            collected.append(line)
            if line.startswith("SITL_PID="):
                pid_line = line.strip()
                break
        assert pid_line is not None, "harness never reported its SITL PID:\n" + "".join(collected)
        assert proc.poll() is None, "harness exited before SIGTERM"
        proc.send_signal(signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=90)
    except BaseException:
        if proc.poll() is None:
            _signal_group(proc, signal.SIGKILL)
            proc.communicate()
        raise

    combined = "".join(collected) + "\n" + stdout + "\n" + stderr
    assert proc.returncode != 0, "SIGTERM should produce a nonzero exit"
    report_path = _marker(combined, "REPORT_PATH")
    assert report_path is not None and report_path.is_file(), _dump(stdout, stderr, "no report after SIGTERM")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    checks = report.get("checks", {})
    assert report.get("fatal") and "SIGTERM" in report["fatal"], report.get("fatal")
    assert checks.get("sitl_terminated") is True, _dump(stdout, stderr, "SITL was not terminated")
    assert checks.get("no_spawned_sitl_remains") is True, _dump(stdout, stderr, "SITL survived SIGTERM cleanup")
    assert report.get("cleanup", {}).get("sitl_returncode") is not None


def test_live_sitl_harness_early_sigterm_writes_report() -> None:
    proc = _start_harness()
    collected: list[str] = []
    ready = False
    deadline = time.monotonic() + 60.0
    try:
        while time.monotonic() < deadline and proc.poll() is None:
            selected, _, _ = select.select([proc.stdout], [], [], 1.0)
            if not selected:
                continue
            line = proc.stdout.readline()
            if not line:
                break
            collected.append(line)
            if line.startswith("HANDLERS_READY="):
                ready = True
                break
        assert ready, "harness never installed its signal handlers:\n" + "".join(collected)
        assert proc.poll() is None, "harness exited before the early SIGTERM"
        proc.send_signal(signal.SIGTERM)
        stdout, stderr = proc.communicate(timeout=90)
    except BaseException:
        if proc.poll() is None:
            _signal_group(proc, signal.SIGKILL)
            proc.communicate()
        raise

    combined = "".join(collected) + "\n" + stdout + "\n" + stderr
    assert proc.returncode != 0, "SIGTERM should produce a nonzero exit"
    report_path = _marker(combined, "REPORT_PATH") or _marker(combined, "REPORT")
    if report_path is None:
        report_path = Path(f"/tmp/follow-me-sitl-report-{proc.pid}.json")
    assert report_path.is_file(), _dump(stdout, stderr, "no report after early SIGTERM")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    assert report.get("fatal") and "SIGTERM" in report["fatal"], report.get("fatal")


FAILSAFE_PARAM_CHECKS = (
    "failsafe_params_applied",
    "failsafe_param_arming_check",
    "failsafe_param_fs_thr_enable",
    "failsafe_param_fs_gcs_enable",
    "failsafe_param_sysid_mygcs",
)

RC_FAILSAFE_REQUIRED_CHECKS = FAILSAFE_PARAM_CHECKS + (
    "failsafe_param_fs_thr_value",
    "failsafe_param_rc_fs_timeout",
    "rc_loss_supervisor_envelope_500",
    "rc_loss_sim_rc_fail_set",
    "rc_loss_negative_failsafe_detected",
    "rc_loss_negative_failsafe_observed",
    "rc_loss_negative_status_critical",
    "rc_loss_negative_arming_evaluated",
    "rc_loss_negative_arming_rejected",
    "rc_loss_negative_arming_not_armed",
    "rc_loss_negative_arming_statustext",
    "rc_loss_sim_rc_fail_restored",
    "rc_loss_negative_clear_evaluated",
    "rc_loss_negative_failsafe_cleared",
    "rc_loss_negative_clear_status_ok",
    "rc_loss_negative_failsafe_cleared_in_time",
    "rc_loss_valid_arming_ack",
    "rc_loss_valid_arming_accepted",
    "rc_loss_rtl_mode_available",
    "rc_loss_failsafe_statustext",
    "rc_loss_failsafe_status_critical",
    "rc_loss_failsafe_mode_rtl",
    "rc_loss_failsafe_mode_stays_rtl",
    "rc_loss_failsafe_still_armed",
    "rc_loss_supervisor_no_clamp",
    "rc_loss_supervisor_no_kill",
    "rc_loss_supervisor_ticking_after_failsafe",
    "rc_loss_adapter_not_killed",
    "rc_loss_adapter_fresh",
    "rc_loss_failsafe_response_time",
    "rc_loss_response_complete",
)

GCS_FAILSAFE_REQUIRED_CHECKS = FAILSAFE_PARAM_CHECKS + (
    "failsafe_param_fs_gcs_timeout",
    "gcs_loss_supervisor_envelope_500",
    "gcs_loss_negative_failsafe_detected",
    "gcs_loss_negative_failsafe_observed",
    "gcs_loss_negative_status_critical",
    "gcs_loss_negative_arming_evaluated",
    "gcs_loss_negative_arming_rejected",
    "gcs_loss_negative_arming_not_armed",
    "gcs_loss_negative_arming_statustext",
    "gcs_loss_negative_clear_evaluated",
    "gcs_loss_negative_failsafe_cleared",
    "gcs_loss_negative_clear_status_ok",
    "gcs_loss_negative_failsafe_cleared_in_time",
    "gcs_loss_valid_arming_ack",
    "gcs_loss_valid_arming_accepted",
    "gcs_loss_rtl_mode_available",
    "gcs_loss_failsafe_statustext",
    "gcs_loss_failsafe_status_critical",
    "gcs_loss_failsafe_mode_rtl",
    "gcs_loss_failsafe_mode_stays_rtl",
    "gcs_loss_failsafe_still_armed",
    "gcs_loss_supervisor_no_clamp",
    "gcs_loss_supervisor_no_kill",
    "gcs_loss_supervisor_ticking_after_failsafe",
    "gcs_loss_adapter_not_killed",
    "gcs_loss_adapter_fresh",
    "gcs_loss_failsafe_response_time",
    "gcs_loss_response_complete",
)


def _run_failsafe_gate(scenario: str, required: tuple[str, ...]) -> None:
    proc = _start_harness(["--scenario", scenario])
    try:
        stdout, stderr = proc.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        pytest.fail(_dump(stdout, stderr, f"{scenario} harness timed out after {TIMEOUT_S} s"))

    if proc.returncode != 0:
        pytest.fail(_dump(stdout, stderr, f"{scenario} harness exited {proc.returncode}"))

    combined = stdout + "\n" + stderr
    report_path = _marker(combined, "REPORT_PATH")
    assert report_path is not None and report_path.is_file(), f"{scenario} harness did not write a report"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    print(f"live SITL {scenario} report: {report_path}")
    print(json.dumps(report.get("checks", {}), indent=2, sort_keys=True))
    print(json.dumps(report.get("metrics", {}), indent=2, sort_keys=True))
    assert report.get("profile") == _expected_profile(), report.get("profile")
    assert report.get("scenario") == scenario, report.get("scenario")
    assert report.get("pass") is True, _dump(stdout, stderr, f"{scenario} report did not pass")
    checks = report.get("checks", {})
    for name in required:
        assert checks.get(name) is True, f"{name} was not true: {checks.get(name)!r}"


def test_live_sitl_rc_failsafe_gate() -> None:
    _run_failsafe_gate("rc_loss", RC_FAILSAFE_REQUIRED_CHECKS)


def test_live_sitl_gcs_failsafe_gate() -> None:
    _run_failsafe_gate("gcs_loss", GCS_FAILSAFE_REQUIRED_CHECKS)


COMBINED_REQUIRED_CHECKS = (
    "combined_params_applied",
    "combined_param_arming_check",
    "combined_param_fence_enable",
    "combined_param_fence_type",
    "combined_param_fence_action",
    "combined_param_fs_thr_enable",
    "combined_param_fs_gcs_enable",
    "combined_param_batt_fs_low_act",
    "combined_param_batt_low_timer",
    "combined_param_batt_low_volt",
    "combined_param_batt_arm_volt",
    "combined_sim_batt_low_arm_set",
    "combined_sim_batt_nominal_restored",
    "combined_valid_arm_required",
    "combined_sim_batt_failsafe_set",
    "combined_attitude_received",
    "combined_attitude_heading_aligned",
    "combined_initial_autopilot_guided_disarmed",
    "combined_negative_arm_rejected",
    "combined_negative_arm_not_armed",
    "combined_negative_arm_prearm_text",
    "combined_valid_arm_accepted",
    "combined_follow_autopilot_guided_armed",
    "combined_follow_council_positive",
    "combined_follow_frame_sent",
    "combined_follow_motion_2m",
    "combined_follow_attitude_fresh",
    "combined_follow_no_clamp_or_kill",
    "combined_battery_failsafe_statustext",
    "combined_status_critical_seen",
    "combined_rtl_mode_gcs",
    "combined_rtl_mode_stays_rtl",
    "combined_rtl_mode_adapter",
    "combined_rtl_response_time",
    "combined_no_fence_breach",
    "combined_altitude_before_rtl_4m",
    "combined_rtl_descended_to_touchdown",
    "combined_rtl_returned_home",
    "combined_disarm_statustext",
    "combined_gcs_auto_disarmed",
    "combined_adapter_auto_disarmed",
    "combined_auto_disarm_time",
    "combined_supervisor_no_clamp",
    "combined_supervisor_no_kill",
    "combined_supervisor_ticking_during_rtl",
    "combined_adapter_not_killed",
    "combined_adapter_fresh",
    "combined_response_complete",
)


def test_live_sitl_combined_gate() -> None:
    _run_failsafe_gate("combined", COMBINED_REQUIRED_CHECKS)


POLYGON_REQUIRED_CHECKS = (
    "polygon_params_applied",
    "polygon_param_arming_check",
    "polygon_param_fence_enable",
    "polygon_param_fence_type",
    "polygon_param_fence_action",
    "polygon_param_sr1_ext_stat",
    "polygon_upload_required",
    "polygon_valid_arm_required",
    "polygon_supervisor_envelope_500",
    "polygon_initial_clear_required",
    "polygon_upload_accepted",
    "polygon_upload_vertices_4",
    "polygon_checked_arm_accepted",
    "polygon_adapter_fence_status_initial_clear",
    "polygon_adapter_sys_status_received",
    "polygon_adapter_breach_status",
    "polygon_adapter_breach_type_boundary",
    "polygon_adapter_breach_mitigation_rtl",
    "polygon_adapter_breach_count",
    "polygon_pose_crossed_boundary",
    "polygon_statustext_breach",
    "polygon_mode_rtl",
    "polygon_mode_stays_rtl",
    "polygon_adapter_mode_rtl",
    "polygon_still_armed",
    "polygon_supervisor_no_clamp",
    "polygon_supervisor_no_kill",
    "polygon_supervisor_forward_at_breach",
    "polygon_forward_frame_at_breach",
    "polygon_return_motion_2m",
    "polygon_adapter_breach_cleared",
    "polygon_statustext_cleared",
    "polygon_final_inside_polygon",
    "polygon_adapter_framing_errors_zero",
    "polygon_adapter_unknown_msgid_split",
    "polygon_adapter_fresh",
    "polygon_adapter_not_killed",
    "polygon_response_complete",
)


def test_live_sitl_polygon_fence_gate() -> None:
    _run_failsafe_gate("polygon", POLYGON_REQUIRED_CHECKS)


DYNAMIC_RTL_REQUIRED_CHECKS = (
    "dynamic_rtl_params_applied",
    "dynamic_rtl_param_arming_check",
    "dynamic_rtl_param_fence_enable",
    "dynamic_rtl_param_fence_type",
    "dynamic_rtl_param_fs_thr_enable",
    "dynamic_rtl_param_fs_gcs_enable",
    "dynamic_rtl_param_sr1_ext_stat",
    "dynamic_rtl_param_sim_wind_spd",
    "dynamic_rtl_param_sim_wind_turb",
    "dynamic_rtl_valid_arm_required",
    "dynamic_rtl_checked_arm_accepted",
    "dynamic_rtl_follow_filtered_enabled",
    "dynamic_rtl_adapter_sys_status_received",
    "dynamic_rtl_tracking_mode_seen",
    "dynamic_rtl_nonzero_yaw_rate_sent",
    "dynamic_rtl_attitude_yaw_rotated",
    "dynamic_rtl_follow_motion_2m",
    "dynamic_rtl_stop_phase_completed",
    "dynamic_rtl_follow_no_clamp_or_kill",
    "dynamic_rtl_mode_dead_reckoning_seen",
    "dynamic_rtl_mode_hold_seen",
    "dynamic_rtl_mode_return_home_seen",
    "dynamic_rtl_escalation_order_valid",
    "dynamic_rtl_command_long_sent",
    "dynamic_rtl_supervisor_rtl_latched",
    "dynamic_rtl_command_ack_accepted",
    "dynamic_rtl_command_ack_time",
    "dynamic_rtl_non_guided_suppressed",
    "dynamic_rtl_post_rtl_setpoints_zero",
    "dynamic_rtl_rtl_mode_gcs",
    "dynamic_rtl_rtl_mode_stays_rtl",
    "dynamic_rtl_rtl_mode_adapter",
    "dynamic_rtl_rtl_response_time",
    "dynamic_rtl_no_fence_breach",
    "dynamic_rtl_altitude_before_rtl_4m",
    "dynamic_rtl_descended_to_touchdown",
    "dynamic_rtl_returned_home",
    "dynamic_rtl_sim_hit_ground",
    "dynamic_rtl_disarm_statustext",
    "dynamic_rtl_gcs_auto_disarmed",
    "dynamic_rtl_adapter_auto_disarmed",
    "dynamic_rtl_auto_disarm_time",
    "dynamic_rtl_supervisor_no_kill",
    "dynamic_rtl_supervisor_ticking_during_rtl",
    "dynamic_rtl_adapter_not_killed",
    "dynamic_rtl_adapter_fresh",
    "dynamic_rtl_adapter_framing_errors_zero",
    "dynamic_rtl_adapter_unknown_msgid_split",
    "dynamic_rtl_response_complete",
)


def test_live_sitl_dynamic_rtl_gate() -> None:
    _run_failsafe_gate("dynamic_rtl", DYNAMIC_RTL_REQUIRED_CHECKS)


EXCLUSION_REQUIRED_CHECKS = (
    "exclusion_params_applied",
    "exclusion_param_arming_check",
    "exclusion_param_fence_enable",
    "exclusion_param_fence_type",
    "exclusion_param_fence_action",
    "exclusion_param_sr1_ext_stat",
    "exclusion_upload_required",
    "exclusion_valid_arm_required",
    "exclusion_supervisor_envelope_500",
    "exclusion_initial_clear_required",
    "exclusion_upload_accepted",
    "exclusion_upload_items_8",
    "exclusion_checked_arm_accepted",
    "exclusion_software_clamp_probe",
    "exclusion_adapter_fence_status_initial_clear",
    "exclusion_adapter_sys_status_received",
    "exclusion_adapter_breach_status",
    "exclusion_adapter_breach_type_boundary",
    "exclusion_adapter_breach_mitigation_rtl",
    "exclusion_adapter_breach_count",
    "exclusion_pose_entered_exclusion_zone",
    "exclusion_all_poses_inside_inclusion",
    "exclusion_statustext_breach",
    "exclusion_adapter_statustext_breach",
    "exclusion_mode_rtl",
    "exclusion_mode_stays_rtl",
    "exclusion_adapter_mode_rtl",
    "exclusion_still_armed",
    "exclusion_supervisor_no_clamp",
    "exclusion_supervisor_no_kill",
    "exclusion_supervisor_forward_at_breach",
    "exclusion_forward_frame_at_breach",
    "exclusion_return_motion_2m",
    "exclusion_adapter_breach_cleared",
    "exclusion_statustext_cleared",
    "exclusion_adapter_statustext_cleared",
    "exclusion_final_outside_exclusion_inside_inclusion",
    "exclusion_adapter_framing_errors_zero",
    "exclusion_adapter_unknown_msgid_split",
    "exclusion_adapter_fresh",
    "exclusion_adapter_not_killed",
    "exclusion_response_complete",
)


def test_live_sitl_exclusion_fence_gate() -> None:
    _run_failsafe_gate("exclusion", EXCLUSION_REQUIRED_CHECKS)


SIGNED_RTL_REQUIRED_CHECKS = (
    "signed_rtl_params_applied",
    "signed_rtl_param_arming_check",
    "signed_rtl_param_fence_enable",
    "signed_rtl_param_fence_type",
    "signed_rtl_param_fs_thr_enable",
    "signed_rtl_param_fs_gcs_enable",
    "signed_rtl_param_sr1_ext_stat",
    "signed_rtl_setup_required",
    "signed_rtl_stream_established",
    "signed_rtl_captured_frame_available",
    "signed_rtl_valid_arm_required",
    "signed_rtl_setup_signing_sent",
    "signed_rtl_inbound_signed_verified",
    "signed_rtl_outbound_signed_sent",
    "signed_rtl_unsigned_frame_rejected",
    "signed_rtl_tampered_frame_rejected_no_dos",
    "signed_rtl_replayed_frame_rejected",
    "signed_rtl_autopilot_rejected_unsigned_cmd",
    "signed_rtl_checked_arm_accepted",
    "signed_rtl_armed_setup_signing_rejected_statustext",
    "signed_rtl_adapter_sys_status_received",
    "signed_rtl_multisensor_tracking_seen",
    "signed_rtl_follow_motion_2m",
    "signed_rtl_close_approach_camera_gate_blocked",
    "signed_rtl_range_inconsistency_degraded",
    "signed_rtl_follow_no_clamp_or_kill",
    "signed_rtl_escalation_order_valid",
    "signed_rtl_command_long_signed_once",
    "signed_rtl_supervisor_rtl_latched",
    "signed_rtl_command_ack_accepted",
    "signed_rtl_command_ack_time",
    "signed_rtl_non_guided_suppressed",
    "signed_rtl_post_rtl_setpoints_zero",
    "signed_rtl_rtl_mode_gcs",
    "signed_rtl_rtl_mode_stays_rtl",
    "signed_rtl_rtl_mode_adapter",
    "signed_rtl_rtl_response_time",
    "signed_rtl_no_fence_breach",
    "signed_rtl_altitude_before_rtl_4m",
    "signed_rtl_descended_to_touchdown",
    "signed_rtl_returned_home",
    "signed_rtl_sim_hit_ground",
    "signed_rtl_disarm_statustext",
    "signed_rtl_adapter_disarm_statustext",
    "signed_rtl_gcs_auto_disarmed",
    "signed_rtl_adapter_auto_disarmed",
    "signed_rtl_auto_disarm_time",
    "signed_rtl_supervisor_no_kill",
    "signed_rtl_supervisor_ticking_during_rtl",
    "signed_rtl_adapter_not_killed",
    "signed_rtl_adapter_fresh",
    "signed_rtl_signature_errors_exact",
    "signed_rtl_adapter_framing_errors_zero",
    "signed_rtl_adapter_unknown_msgid_split",
    "signed_rtl_response_complete",
)


def test_live_sitl_signed_rtl_gate() -> None:
    _run_failsafe_gate("signed_rtl", SIGNED_RTL_REQUIRED_CHECKS)


GNSS_LAND_REQUIRED_CHECKS = (
    "gnss_land_params_applied",
    "gnss_land_param_arming_check",
    "gnss_land_param_fence_enable",
    "gnss_land_param_fs_ekf_action",
    "gnss_land_param_fs_ekf_thresh",
    "gnss_land_param_sr1_ext_stat",
    "gnss_land_guided_mode_available",
    "gnss_land_land_mode_available",
    "gnss_land_valid_arm_required",
    "gnss_land_drone_pose_available",
    "gnss_land_sim_gps_disable_required",
    "gnss_land_interval_ack_accepted",
    "gnss_land_ground_landed_state",
    "gnss_land_ground_gps_3d_fix",
    "gnss_land_ground_global_pose_aligned",
    "gnss_land_checked_arm_accepted",
    "gnss_land_in_air_landed_state",
    "gnss_land_adapter_sys_status_received",
    "gnss_land_companion_tracking_seen",
    "gnss_land_place_override_applied",
    "gnss_land_follow_motion_2m",
    "gnss_land_follow_no_clamp_or_kill",
    "gnss_land_sim_gps_disable_set",
    "gnss_land_adapter_gps_loss_detected",
    "gnss_land_drone_pose_gated_on_loss",
    "gnss_land_supervisor_clamped_before_ekf",
    "gnss_land_ekf_statustext_gcs",
    "gnss_land_ekf_statustext_adapter",
    "gnss_land_mode_gcs",
    "gnss_land_mode_stays_land",
    "gnss_land_mode_adapter",
    "gnss_land_ekf_response_time",
    "gnss_land_post_loss_setpoints_zero",
    "gnss_land_non_guided_suppressed",
    "gnss_land_local_pos_stale_failclosed",
    "gnss_land_no_fence_breach",
    "gnss_land_altitude_before_loss_4m",
    "gnss_land_descended_to_touchdown",
    "gnss_land_ext_state_landing_seen",
    "gnss_land_ext_state_on_ground_final",
    "gnss_land_sim_hit_ground",
    "gnss_land_disarm_statustext_gcs",
    "gnss_land_disarm_statustext_adapter",
    "gnss_land_gcs_auto_disarmed",
    "gnss_land_adapter_auto_disarmed",
    "gnss_land_auto_disarm_time",
    "gnss_land_supervisor_ticking_during_land",
    "gnss_land_global_and_state_fresh_final",
    "gnss_land_adapter_framing_errors_zero",
    "gnss_land_adapter_unknown_msgid_split",
    "gnss_land_response_complete",
)


def test_live_sitl_gnss_land_gate() -> None:
    _run_failsafe_gate("gnss_land", GNSS_LAND_REQUIRED_CHECKS)


LINK_RECOVERY_REQUIRED_CHECKS = (
    "link_recovery_params_applied",
    "link_recovery_param_arming_check",
    "link_recovery_param_fence_enable",
    "link_recovery_param_fence_action",
    "link_recovery_param_fence_radius",
    "link_recovery_param_batt_fs_low_act",
    "link_recovery_param_batt_low_volt",
    "link_recovery_param_batt_fs_crt_act",
    "link_recovery_param_batt_crt_volt",
    "link_recovery_param_sr1_ext_stat",
    "link_recovery_modes_available",
    "link_recovery_setup_required",
    "link_recovery_signed_stream_ready",
    "link_recovery_valid_arm_required",
    "link_recovery_sim_batt_low_required",
    "link_recovery_sim_batt_crt_required",
    "link_recovery_setup_signing_sent",
    "link_recovery_interval_ack_accepted",
    "link_recovery_ground_landed_state",
    "link_recovery_checked_arm_accepted",
    "link_recovery_in_air_landed_state",
    "link_recovery_adapter_sys_status_received",
    "link_recovery_impaired_follow_motion_2m",
    "link_recovery_impaired_drops_observed",
    "link_recovery_impaired_seq_gaps_observed",
    "link_recovery_impaired_reordered_signed_rejected",
    "link_recovery_impaired_follow_healthy",
    "link_recovery_short_blackout_no_false_stale",
    "link_recovery_brake_fence_breach_observed",
    "link_recovery_brake_statustext",
    "link_recovery_brake_mode_active",
    "link_recovery_brake_non_guided_suppressed",
    "link_recovery_mode_ack_accepted",
    "link_recovery_guided_restored",
    "link_recovery_fence_breach_cleared",
    "link_recovery_signed_land_ack_accepted",
    "link_recovery_signed_land_mode_entered",
    "link_recovery_sim_batt_low_set",
    "link_recovery_adapter_low_voltage_seen",
    "link_recovery_software_battery_gate_clamped",
    "link_recovery_batt_low_statustext",
    "link_recovery_batt_low_rtl",
    "link_recovery_sim_batt_crt_set",
    "link_recovery_batt_crt_statustext",
    "link_recovery_batt_crt_land",
    "link_recovery_altitude_before_batt_4m",
    "link_recovery_descended_to_touchdown",
    "link_recovery_ext_state_landing_seen",
    "link_recovery_ext_state_on_ground_final",
    "link_recovery_sim_hit_ground",
    "link_recovery_disarm_statustext_gcs",
    "link_recovery_disarm_statustext_adapter",
    "link_recovery_gcs_auto_disarmed",
    "link_recovery_adapter_auto_disarmed",
    "link_recovery_auto_disarm_time",
    "link_recovery_long_blackout_stale_failclosed",
    "link_recovery_long_blackout_recovered",
    "link_recovery_signed_traffic_active",
    "link_recovery_adapter_framing_errors_zero",
    "link_recovery_adapter_unknown_msgid_split",
    "link_recovery_response_complete",
)


def test_live_sitl_link_recovery_gate() -> None:
    _run_failsafe_gate("link_recovery", LINK_RECOVERY_REQUIRED_CHECKS)


AVOIDANCE_REQUIRED_CHECKS = (
    "avoidance_params_applied",
    "avoidance_param_arming_check",
    "avoidance_param_prx1_type",
    "avoidance_param_avoid_enable",
    "avoidance_param_avoid_margin",
    "avoidance_param_avoid_behave",
    "avoidance_param_rngfnd1_type",
    "avoidance_param_rngfnd1_min_cm",
    "avoidance_param_rngfnd1_max_cm",
    "avoidance_param_rngfnd1_orient",
    "avoidance_param_fence_enable",
    "avoidance_param_fence_type",
    "avoidance_param_fence_action",
    "avoidance_param_fence_radius",
    "avoidance_param_sr1_ext_stat",
    "avoidance_modes_available",
    "avoidance_valid_arm_required",
    "avoidance_pumper_error_none",
    "avoidance_home_ack_accepted",
    "avoidance_home_position_aligned",
    "avoidance_interval_acks_accepted",
    "avoidance_ground_landed_state",
    "avoidance_initial_proximity_unhealthy",
    "avoidance_negative_arm_rejected_no_prx",
    "avoidance_proximity_healthy_after_stream",
    "avoidance_checked_arm_accepted",
    "avoidance_in_air_landed_state",
    "avoidance_hover_rangefinder_aligned",
    "avoidance_3d_climb_descent_rangefinder",
    "avoidance_attitude_within_tilt_limit",
    "avoidance_ground_clearance_probe",
    "avoidance_autopilot_wall_braked",
    "avoidance_software_obstacle_probe",
    "avoidance_report_only_fence_breach_guided",
    "avoidance_software_fence_breach_suppressed",
    "avoidance_rtl_ack_accepted",
    "avoidance_rtl_mode_entered",
    "avoidance_rtl_fence_breach_cleared",
    "avoidance_altitude_before_rtl_4m",
    "avoidance_descended_to_touchdown",
    "avoidance_ext_state_landing_seen",
    "avoidance_ext_state_on_ground_final",
    "avoidance_sim_hit_ground",
    "avoidance_disarm_statustext_gcs",
    "avoidance_disarm_statustext_adapter",
    "avoidance_gcs_auto_disarmed",
    "avoidance_adapter_auto_disarmed",
    "avoidance_auto_disarm_time",
    "avoidance_adapter_framing_errors_zero",
    "avoidance_adapter_unknown_msgid_split",
    "avoidance_response_complete",
)


def test_live_sitl_avoidance_gate() -> None:
    _run_failsafe_gate("avoidance", AVOIDANCE_REQUIRED_CHECKS)


GPS_LAND_ESCALATION_REQUIRED_CHECKS = (
    "gps_land_esc_params_applied",
    "gps_land_esc_param_arming_check",
    "gps_land_esc_param_fence_enable",
    "gps_land_esc_param_fs_ekf_action",
    "gps_land_esc_param_fs_ekf_thresh",
    "gps_land_esc_param_sr1_ext_stat",
    "gps_land_esc_modes_available",
    "gps_land_esc_key_a_ready",
    "gps_land_esc_key_b_ready",
    "gps_land_esc_valid_arm_required",
    "gps_land_esc_sim_gps_disable_required",
    "gps_land_esc_key_rotation_succeeded",
    "gps_land_esc_retired_key_a_inbound_rejected",
    "gps_land_esc_retired_key_a_cmd_rejected",
    "gps_land_esc_signed_home_position",
    "gps_land_esc_interval_ack_accepted",
    "gps_land_esc_ground_landed_state",
    "gps_land_esc_checked_arm_accepted",
    "gps_land_esc_in_air_landed_state",
    "gps_land_esc_adapter_sys_status_received",
    "gps_land_esc_camera_weather_attention",
    "gps_land_esc_bystander_camera_rejected",
    "gps_land_esc_follow_motion_2m",
    "gps_land_esc_follow_no_clamp_or_kill",
    "gps_land_esc_attitude_within_tilt_limit",
    "gps_land_esc_sim_gps_disable_set",
    "gps_land_esc_gps_loss_detected",
    "gps_land_esc_supervisor_land_latched",
    "gps_land_esc_single_shot_signed_land_cmd",
    "gps_land_esc_signed_land_ack",
    "gps_land_esc_land_mode_before_ekf",
    "gps_land_esc_post_loss_setpoints_zero",
    "gps_land_esc_non_guided_suppressed",
    "gps_land_esc_no_fence_breach",
    "gps_land_esc_altitude_before_loss_4m",
    "gps_land_esc_descended_to_touchdown",
    "gps_land_esc_ext_state_landing_seen",
    "gps_land_esc_ext_state_on_ground_final",
    "gps_land_esc_sim_hit_ground",
    "gps_land_esc_disarm_statustext_gcs",
    "gps_land_esc_disarm_statustext_adapter",
    "gps_land_esc_gcs_auto_disarmed",
    "gps_land_esc_adapter_auto_disarmed",
    "gps_land_esc_auto_disarm_time",
    "gps_land_esc_rc_kill_outranks_escalation",
    "gps_land_esc_signature_errors_exact",
    "gps_land_esc_adapter_framing_errors_zero",
    "gps_land_esc_adapter_unknown_msgid_split",
    "gps_land_esc_response_complete",
)


def test_live_sitl_gps_land_escalation_gate() -> None:
    _run_failsafe_gate("gps_land_escalation", GPS_LAND_ESCALATION_REQUIRED_CHECKS)


IMPAIRED_ESCALATION_REQUIRED_CHECKS = (
    "imp_esc_params_applied",
    "imp_esc_param_arming_check",
    "imp_esc_param_fence_enable",
    "imp_esc_param_fs_ekf_action",
    "imp_esc_param_fs_ekf_thresh",
    "imp_esc_param_sr1_ext_stat",
    "imp_esc_modes_available",
    "imp_esc_signed_stream_ready",
    "imp_esc_valid_arm_required",
    "imp_esc_sim_gps_disable_required",
    "imp_esc_interval_ack_accepted",
    "imp_esc_ground_landed_state",
    "imp_esc_checked_arm_accepted",
    "imp_esc_in_air_landed_state",
    "imp_esc_adapter_sys_status_received",
    "imp_esc_follow_motion_2m",
    "imp_esc_follow_no_clamp_or_kill",
    "imp_esc_wire_seq_zero_gap_under_clean_link",
    "imp_esc_statustext_utf8_multichunk_reassembled",
    "imp_esc_dropout_escalation_order_valid",
    "imp_esc_rtl_first_two_attempts_dropped",
    "imp_esc_rtl_retry_confirmed_at_confirmation_2",
    "imp_esc_rtl_no_extra_commands_after_confirm",
    "imp_esc_rtl_mode_entered",
    "imp_esc_rtl_non_guided_and_zero_setpoints",
    "imp_esc_guided_recovery_and_reset",
    "imp_esc_sim_gps_disable_set",
    "imp_esc_gps_loss_detected",
    "imp_esc_land_ack_dropped_in_transport",
    "imp_esc_land_confirmed_via_mode_transition",
    "imp_esc_land_mode_before_ekf",
    "imp_esc_land_post_loss_setpoints_zero",
    "imp_esc_no_fence_breach",
    "imp_esc_altitude_before_land_4m",
    "imp_esc_descended_to_touchdown",
    "imp_esc_ext_state_landing_seen",
    "imp_esc_ext_state_on_ground_final",
    "imp_esc_sim_hit_ground",
    "imp_esc_disarm_statustext_gcs",
    "imp_esc_disarm_statustext_adapter_reassembled",
    "imp_esc_gcs_auto_disarmed",
    "imp_esc_adapter_auto_disarmed",
    "imp_esc_auto_disarm_time",
    "imp_esc_signed_traffic_and_errors_clean",
    "imp_esc_adapter_framing_errors_zero",
    "imp_esc_adapter_unknown_msgid_split",
    "imp_esc_response_complete",
)


def test_live_sitl_impaired_escalation_gate() -> None:
    _run_failsafe_gate("impaired_escalation", IMPAIRED_ESCALATION_REQUIRED_CHECKS)


HEALTH_GATES_REQUIRED_CHECKS = (
    "health_gates_params_applied",
    "health_gates_param_arming_check",
    "health_gates_param_batt_fs_low_act",
    "health_gates_param_batt_fs_crt_act",
    "health_gates_param_batt_low_volt",
    "health_gates_param_batt_crt_volt",
    "health_gates_param_fs_ekf_action",
    "health_gates_param_fs_ekf_thresh",
    "health_gates_param_sr1_ext_stat",
    "health_gates_modes_available",
    "health_gates_interval_acks_accepted",
    "health_gates_ground_landed_state",
    "health_gates_checked_arm_accepted",
    "health_gates_in_air_landed_state",
    "health_gates_baseline_battery_ok",
    "health_gates_baseline_ekf_healthy",
    "health_gates_baseline_vibration_seen",
    "health_gates_healthy_command_passed",
    "health_gates_vibration_gate_clamped",
    "health_gates_battery_low_state_seen",
    "health_gates_battery_ok_gate_clamped",
    "health_gates_battery_remaining_gate_clamped",
    "health_gates_battery_crt_state_seen",
    "health_gates_altitude_before_ekf_4m",
    "health_gates_sim_gps_disable_set",
    "health_gates_ekf_degraded_seen",
    "health_gates_mode_guided_before_land_cmd",
    "health_gates_ekf_supervisor_land_latched",
    "health_gates_ekf_land_cmd_sent",
    "health_gates_ekf_land_ack_accepted",
    "health_gates_ekf_escalation_confirmed",
    "health_gates_land_mode_confirmed",
    "health_gates_post_degrade_setpoints_zero",
    "health_gates_descended_to_touchdown",
    "health_gates_ext_state_landing_seen",
    "health_gates_ext_state_on_ground_final",
    "health_gates_sim_hit_ground",
    "health_gates_disarm_statustext_gcs",
    "health_gates_disarm_statustext_adapter",
    "health_gates_gcs_auto_disarmed",
    "health_gates_adapter_auto_disarmed",
    "health_gates_auto_disarm_time",
    "health_gates_no_fence_breach",
    "health_gates_adapter_framing_errors_zero",
    "health_gates_adapter_unknown_msgid_split",
    "health_gates_response_complete",
)


def test_live_sitl_health_gates() -> None:
    _run_failsafe_gate("health_gates", HEALTH_GATES_REQUIRED_CHECKS)


PARAM_AUDIT_REPLAY_REQUIRED_CHECKS = (
    "par_params_applied",
    "par_param_arming_check",
    "par_param_fence_enable",
    "par_param_fence_radius",
    "par_param_fs_thr_enable",
    "par_param_fs_gcs_enable",
    "par_param_sr1_ext_stat",
    "par_modes_available",
    "par_interval_acks_accepted",
    "par_ground_landed_state",
    "par_serial1_param_audit",
    "par_vfr_hud_live",
    "par_power_status_and_voltage_bracket",
    "par_checked_arm_accepted",
    "par_in_air_landed_state",
    "par_baseline_supervised_pass",
    "par_gps_sats_gate",
    "par_gps_h_acc_gate",
    "par_gps_hdop_bracket",
    "par_altitude_before_rtl_4m",
    "par_rtl_ack_accepted",
    "par_rtl_mode_confirmed",
    "par_descended_to_touchdown",
    "par_ext_state_landing_seen",
    "par_ext_state_on_ground_final",
    "par_sim_hit_ground",
    "par_disarm_statustext_gcs",
    "par_disarm_statustext_adapter",
    "par_gcs_auto_disarmed",
    "par_adapter_auto_disarmed",
    "par_auto_disarm_time",
    "par_no_fence_breach",
    "par_capture_json_and_privacy_strip",
    "par_replay_telemetry_parity",
    "par_replay_audit_parity_exact",
    "par_replay_framing_errors_zero",
    "par_audit_privacy_no_lat_lon",
    "par_adapter_framing_errors_zero",
    "par_adapter_unknown_msgid_split",
    "par_response_complete",
)


def test_live_sitl_param_audit_replay_gate() -> None:
    _run_failsafe_gate("param_audit_replay", PARAM_AUDIT_REPLAY_REQUIRED_CHECKS)


PILOT_TAKEOVER_ACTUATOR_REQUIRED_CHECKS = (
    "pta_params_applied",
    "pta_param_arming_check",
    "pta_param_fence_enable",
    "pta_param_fence_radius",
    "pta_param_fs_thr_enable",
    "pta_param_fs_gcs_enable",
    "pta_param_fltmode_ch",
    "pta_param_fltmode1",
    "pta_param_fltmode4",
    "pta_param_sr1_ext_stat",
    "pta_modes_available",
    "pta_autopilot_version_and_capabilities",
    "pta_interval_acks_accepted",
    "pta_nav_and_servo_streams_live",
    "pta_system_time_monotonic",
    "pta_ground_landed_state",
    "pta_checked_arm_accepted",
    "pta_in_air_landed_state",
    "pta_baseline_guided_follow_pass",
    "pta_pilot_takeover_loiter_mode",
    "pta_pilot_takeover_clamped",
    "pta_pilot_return_guided_resumed",
    "pta_motor_saturation_gate",
    "pta_motor_recovery_resumed",
    "pta_altitude_before_rtl_4m",
    "pta_rtl_ack_accepted",
    "pta_rtl_mode_confirmed",
    "pta_descended_to_touchdown",
    "pta_ext_state_landing_seen",
    "pta_ext_state_on_ground_final",
    "pta_sim_hit_ground",
    "pta_disarm_statustext_gcs",
    "pta_disarm_statustext_adapter",
    "pta_gcs_auto_disarmed",
    "pta_adapter_auto_disarmed",
    "pta_auto_disarm_time",
    "pta_no_fence_breach",
    "pta_capture_envelope_and_privacy_strip",
    "pta_replay_telemetry_parity",
    "pta_replay_audit_parity_exact",
    "pta_replay_framing_errors_zero",
    "pta_audit_privacy_clean",
    "pta_adapter_framing_errors_zero",
    "pta_adapter_unknown_msgid_split",
    "pta_response_complete",
)


def test_live_sitl_pilot_takeover_actuator_gate() -> None:
    _run_failsafe_gate("pilot_takeover_actuator", PILOT_TAKEOVER_ACTUATOR_REQUIRED_CHECKS)


SENSOR_HEALTH_STICK_OVERRIDE_REQUIRED_CHECKS = (
    "shso_params_applied",
    "shso_param_arming_check",
    "shso_param_fence_enable",
    "shso_param_fence_radius",
    "shso_param_fs_thr_enable",
    "shso_param_fs_gcs_enable",
    "shso_param_sr1_ext_stat",
    "shso_modes_available",
    "shso_interval_acks_accepted",
    "shso_new_5msg_and_rc_live",
    "shso_core_sensor_health_ground",
    "shso_ground_landed_state",
    "shso_checked_arm_accepted",
    "shso_in_air_landed_state",
    "shso_baseline_guided_follow_pass",
    "shso_pilot_stick_override_clamped_in_guided",
    "shso_pilot_stick_restored_resumed",
    "shso_baro_glitch_pressure_drop",
    "shso_baro_disable_sensor_unhealthy_clamped",
    "shso_baro_recovery_resumed",
    "shso_altitude_before_rtl_4m",
    "shso_rtl_ack_accepted",
    "shso_rtl_mode_confirmed",
    "shso_descended_to_touchdown",
    "shso_ext_state_landing_seen",
    "shso_ext_state_on_ground_final",
    "shso_sim_hit_ground",
    "shso_disarm_statustext_gcs",
    "shso_disarm_statustext_adapter",
    "shso_gcs_auto_disarmed",
    "shso_adapter_auto_disarmed",
    "shso_auto_disarm_time",
    "shso_no_fence_breach",
    "shso_capture_and_privacy_strip",
    "shso_replay_telemetry_parity",
    "shso_replay_audit_parity_exact",
    "shso_replay_framing_errors_zero",
    "shso_audit_output_geo_free",
    "shso_adapter_framing_errors_zero",
    "shso_adapter_unknown_msgid_split",
    "shso_response_complete",
)


def test_live_sitl_sensor_health_stick_override_gate() -> None:
    _run_failsafe_gate(
        "sensor_health_stick_override", SENSOR_HEALTH_STICK_OVERRIDE_REQUIRED_CHECKS
    )


WIND_AUTHORITY_ATTITUDE_GATE_REQUIRED_CHECKS = (
    "waag_params_applied",
    "waag_param_arming_check",
    "waag_param_fence_enable",
    "waag_param_fence_radius",
    "waag_param_fs_thr_enable",
    "waag_param_fs_gcs_enable",
    "waag_param_sr1_ext_stat",
    "waag_modes_available",
    "waag_interval_acks_accepted",
    "waag_streams_live_ground",
    "waag_ground_landed_state",
    "waag_checked_arm_accepted",
    "waag_in_air_landed_state",
    "waag_guided_setpoint_echo_matched",
    "waag_downdraft_thrust_clamped",
    "waag_downdraft_recovery_resumed",
    "waag_gust_tracking_error_clamped",
    "waag_imu_accel_clamped",
    "waag_post_recovery_resumed",
    "waag_altitude_before_rtl_4m",
    "waag_rtl_ack_accepted",
    "waag_rtl_mode_confirmed",
    "waag_descended_to_touchdown",
    "waag_ext_state_landing_seen",
    "waag_ext_state_on_ground_final",
    "waag_sim_hit_ground",
    "waag_disarm_statustext_gcs",
    "waag_disarm_statustext_adapter",
    "waag_gcs_auto_disarmed",
    "waag_adapter_auto_disarmed",
    "waag_auto_disarm_time",
    "waag_no_fence_breach",
    "waag_capture_and_privacy_strip",
    "waag_replay_telemetry_parity",
    "waag_replay_audit_parity_exact",
    "waag_replay_framing_errors_zero",
    "waag_audit_output_geo_free",
    "waag_adapter_framing_errors_zero",
    "waag_adapter_unknown_msgid_split",
    "waag_response_complete",
)


def test_live_sitl_wind_authority_attitude_gate() -> None:
    _run_failsafe_gate(
        "wind_authority_attitude_gate", WIND_AUTHORITY_ATTITUDE_GATE_REQUIRED_CHECKS
    )


REDUNDANCY_ESC_GATE_REQUIRED_CHECKS = (
    "reg_params_applied",
    "reg_param_arming_check",
    "reg_param_fence_enable",
    "reg_param_fence_radius",
    "reg_param_fs_thr_enable",
    "reg_param_fs_gcs_enable",
    "reg_param_sr1_ext_stat",
    "reg_modes_available",
    "reg_interval_acks_accepted",
    "reg_vib_and_noise_params_set",
    "reg_streams_live_ground",
    "reg_ground_landed_state",
    "reg_checked_arm_accepted",
    "reg_in_air_landed_state",
    "reg_quat_euler_agreement",
    "reg_baseline_redundancy_and_esc_healthy",
    "reg_imu2_disagreement_clamped",
    "reg_imu2_recovery_resumed",
    "reg_baro2_discrepancy_clamped",
    "reg_baro2_recovery_resumed",
    "reg_esc_imbalance_clamped",
    "reg_esc_recovery_and_params_restored",
    "reg_altitude_before_rtl_4m",
    "reg_rtl_ack_accepted",
    "reg_rtl_mode_confirmed",
    "reg_descended_to_touchdown",
    "reg_ext_state_landing_seen",
    "reg_ext_state_on_ground_final",
    "reg_sim_hit_ground",
    "reg_disarm_statustext_gcs",
    "reg_disarm_statustext_adapter",
    "reg_gcs_auto_disarmed",
    "reg_adapter_auto_disarmed",
    "reg_auto_disarm_time",
    "reg_no_fence_breach",
    "reg_capture_and_privacy_strip",
    "reg_replay_telemetry_parity",
    "reg_replay_audit_parity_exact",
    "reg_replay_framing_errors_zero",
    "reg_audit_output_geo_free",
    "reg_adapter_framing_errors_zero",
    "reg_adapter_unknown_msgid_split",
    "reg_response_complete",
)


def test_live_sitl_redundancy_esc_gate() -> None:
    _run_failsafe_gate("redundancy_esc_gate", REDUNDANCY_ESC_GATE_REQUIRED_CHECKS)

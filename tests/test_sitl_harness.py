"""Offline unit tests for the modular `tools/sitl_harness/` package, thin shim, and universal capture."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import sys
import types
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from follow_me import blackbox
from follow_me import sitl_bridge as bridge

REPO_ROOT = Path(__file__).resolve().parents[1]
SHIM_PATH = REPO_ROOT / "tools" / "sitl_bridge_live_harness.py"
PKG_ROOT = REPO_ROOT / "tools" / "sitl_harness"
FORBIDDEN_PRIVACY_AND_GEO_KEYS = frozenset(
    {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg", "uid", "uid2", "time_unix_usec"}
)


def _load_shim_offline() -> types.ModuleType:
    """Load `tools/sitl_bridge_live_harness.py` via `spec_from_file_location` with stubbed `pymavlink`."""
    saved_pymavlink = sys.modules.get("pymavlink")
    saved_mavutil = sys.modules.get("pymavlink.mavutil")
    saved_mod = sys.modules.get("sitl_bridge_live_harness_test_shim")
    injected_stub = False
    if "pymavlink" not in sys.modules:
        pymavlink = types.ModuleType("pymavlink")
        pymavlink.mavutil = types.ModuleType("pymavlink.mavutil")
        sys.modules["pymavlink"] = pymavlink
        sys.modules["pymavlink.mavutil"] = pymavlink.mavutil
        injected_stub = True
    try:
        spec = importlib.util.spec_from_file_location("sitl_bridge_live_harness_test_shim", SHIM_PATH)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if saved_mod is None:
            sys.modules.pop("sitl_bridge_live_harness_test_shim", None)
        else:
            sys.modules["sitl_bridge_live_harness_test_shim"] = saved_mod
        if injected_stub:
            if saved_pymavlink is None:
                sys.modules.pop("pymavlink", None)
            else:
                sys.modules["pymavlink"] = saved_pymavlink
            if saved_mavutil is None:
                sys.modules.pop("pymavlink.mavutil", None)
            else:
                sys.modules["pymavlink.mavutil"] = saved_mavutil


def _collect_all_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    stack: list[object] = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                keys.add(str(k).lower())
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return keys


def test_shim_reexports_all_130_test_sitl_bridge_symbols_and_acyclic_package() -> None:
    shim = _load_shim_offline()

    # Every symbol accessed via `harness.<attr>` in tests/test_sitl_bridge.py must exist on the shim.
    bridge_test_src = (REPO_ROOT / "tests" / "test_sitl_bridge.py").read_text(encoding="utf-8")
    bridge_tree = ast.parse(bridge_test_src)
    accessed = {
        node.attr
        for node in ast.walk(bridge_tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "harness"
    }
    assert len(accessed) >= 130
    missing = sorted(name for name in accessed if not hasattr(shim, name))
    assert missing == [], f"Shim missing symbols required by tests/test_sitl_bridge.py: {missing}"

    assert len(shim.SCENARIOS) == 21
    assert shim.AUDIT_EXPORT_SCENARIOS == (
        "param_audit_replay",
        "pilot_takeover_actuator",
        "sensor_health_stick_override",
        "wind_authority_attitude_gate",
        "redundancy_esc_gate",
    )
    assert shim.EXPORT_CAPABLE_SCENARIOS == shim.AUDIT_EXPORT_SCENARIOS
    assert hasattr(shim, "write_capture_and_audit_exports")
    assert shim.write_param_audit_replay_exports is shim.write_capture_and_audit_exports

    # Static acyclicity & zero top-level mavutil.mavlink.X check across tools/sitl_harness/
    edges: dict[str, set[str]] = {}
    for py_file in sorted(PKG_ROOT.rglob("*.py")):
        rel = py_file.relative_to(PKG_ROOT).with_suffix("")
        mod_name = ".".join(rel.parts)
        if mod_name == "__init__":
            mod_name = ""
        elif mod_name.endswith(".__init__"):
            mod_name = mod_name[:-9]
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        # Zero top-level .mavlink attribute access (must use getattr(_MAVLINK, ..., fallback))
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            for sub in ast.walk(stmt):
                assert not (
                    isinstance(sub, ast.Attribute) and sub.attr == "mavlink"
                ), f"Top-level .mavlink access in {py_file}:{sub.lineno}"

        deps: set[str] = set()

        def _walk_runtime(node: ast.AST) -> None:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                return
            if isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    parts = mod_name.split(".") if mod_name else []
                    if py_file.name != "__init__.py" and parts:
                        parts = parts[:-1]
                    up = node.level - 1
                    if up:
                        parts = parts[:-up]
                    if node.module:
                        parts.extend(node.module.split("."))
                    deps.add(".".join(parts))
                elif node.module == "sitl_harness":
                    deps.add("")
                elif node.module and node.module.startswith("sitl_harness."):
                    deps.add(node.module[len("sitl_harness.") :])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sitl_harness":
                        deps.add("")
                    elif alias.name.startswith("sitl_harness."):
                        deps.add(alias.name[len("sitl_harness.") :])
            for child in ast.iter_child_nodes(node):
                _walk_runtime(child)

        _walk_runtime(tree)
        edges[mod_name] = deps
    assert "" in edges and "__init__" not in edges

    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(u: str, chain: list[str]) -> None:
        visiting.add(u)
        for v in sorted(edges.get(u, ())):
            assert v not in visiting, f"Cycle detected: {' -> '.join(chain + [v])}"
            if v not in visited:
                _dfs(v, chain + [v])
        visiting.remove(u)
        visited.add(u)

    for m in sorted(edges):
        if m not in visited:
            _dfs(m, [m])


def test_universal_capture_out_cli_across_all_scenarios_and_audit_gating(tmp_path: Path) -> None:
    shim = _load_shim_offline()
    cap_out = tmp_path / "capture.json"
    audit_out = tmp_path / "audit.json"
    report_out = tmp_path / "report.json"

    # Every scenario accepts --capture-out and --capture-out + --capture-strip-global
    for sc in shim.SCENARIOS:
        parsed_raw = shim.parse_args(["--scenario", sc, "--capture-out", str(cap_out)])
        assert parsed_raw.scenario == sc
        assert parsed_raw.capture_out == str(cap_out)
        assert parsed_raw.capture_strip_global is False
        assert parsed_raw.audit_out is None

        parsed_strip = shim.parse_args(
            ["--scenario", sc, "--capture-out", str(cap_out), "--capture-strip-global", "--report", str(report_out)]
        )
        assert parsed_strip.scenario == sc
        assert parsed_strip.capture_out == str(cap_out)
        assert parsed_strip.capture_strip_global is True
        assert parsed_strip.report == str(report_out)

        # --capture-strip-global without --capture-out is always rejected (exit 2)
        with pytest.raises(SystemExit) as exc_info:
            shim.parse_args(["--scenario", sc, "--capture-strip-global"])
        assert exc_info.value.code == 2

    # --audit-out accepted ONLY on AUDIT_EXPORT_SCENARIOS and rejected with clear message on all other scenarios
    for sc in shim.AUDIT_EXPORT_SCENARIOS:
        parsed = shim.parse_args(
            ["--scenario", sc, "--capture-out", str(cap_out), "--audit-out", str(audit_out)]
        )
        assert parsed.audit_out == str(audit_out)

    non_audit = [sc for sc in shim.SCENARIOS if sc not in shim.AUDIT_EXPORT_SCENARIOS]
    assert len(non_audit) == len(shim.SCENARIOS) - len(shim.AUDIT_EXPORT_SCENARIOS)
    for sc in non_audit:
        err = io.StringIO()
        with redirect_stderr(err), pytest.raises(SystemExit) as exc_info:
            shim.parse_args(["--scenario", sc, "--audit-out", str(audit_out)])
        assert exc_info.value.code == 2
        for audit_sc in shim.AUDIT_EXPORT_SCENARIOS:
            assert audit_sc in err.getvalue()


def test_universal_capture_cli_rejects_report_collisions_and_unsafe_paths(tmp_path: Path) -> None:
    shim = _load_shim_offline()
    same = tmp_path / "same.json"
    real_sub = tmp_path / "sub"
    real_sub.mkdir()
    alias = f"{real_sub}/../same.json"
    hard_a = tmp_path / "hard_a.json"
    hard_b = tmp_path / "hard_b.json"
    hard_a.write_text("{}", encoding="utf-8")
    os.link(hard_a, hard_b)
    sym_target = tmp_path / "sym.json"
    sym_target.symlink_to(tmp_path / "real.json")
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_sub, target_is_directory=True)
    reg = tmp_path / "plain.txt"
    reg.write_text("hi", encoding="utf-8")

    bad_argvs = [
        # --capture-out vs --report collisions (exact, alias, hardlink) on non-audit scenario
        ["--scenario", "default", "--capture-out", str(same), "--report", str(same)],
        ["--scenario", "link_recovery", "--capture-out", str(same), "--report", alias],
        ["--scenario", "fence", "--capture-out", str(hard_a), "--report", str(hard_b)],
        # --audit-out vs --report collisions
        ["--scenario", "param_audit_replay", "--audit-out", str(same), "--report", str(same)],
        ["--scenario", "pilot_takeover_actuator", "--audit-out", str(hard_a), "--report", str(hard_b)],
        # Symlink / symlink parent / directory / traversal / empty on non-audit scenarios
        ["--scenario", "default", "--capture-out", str(sym_target)],
        ["--scenario", "signed_rtl", "--capture-out", str(sym_dir / "out.json")],
        ["--scenario", "default", "--capture-out", str(real_sub)],
        ["--scenario", "default", "--capture-out", f"{reg}/../escaped.json"],
        ["--scenario", "default", "--capture-out", ""],
        # Symlink --report paired with --capture-out AND standalone --report validation (Wave 17 R1 Minor 3)
        ["--scenario", "default", "--capture-out", str(tmp_path / "ok.json"), "--report", str(sym_target)],
        ["--scenario", "default", "--report", str(sym_target)],
        ["--scenario", "default", "--report", str(real_sub)],
        ["--scenario", "default", "--report", str(sym_dir / "rep.json")],
    ]
    for argv in bad_argvs:
        with pytest.raises(SystemExit) as exc_info:
            shim.parse_args(argv)
        assert exc_info.value.code == 2, argv


def test_help_documents_signed_setup_signing_retention_and_strip_allowlist() -> None:
    shim = _load_shim_offline()
    buf = io.StringIO()
    with redirect_stdout(buf), pytest.raises(SystemExit) as exc_info:
        shim.parse_args(["--help"])
    assert exc_info.value.code == 0
    help_text = " ".join(buf.getvalue().split())
    for phrase in (
        "unstripped captures of signed scenarios",
        "signed_rtl",
        "link_recovery",
        "gps_land_escalation",
        "impaired_escalation",
        "SETUP_SIGNING",
        "256",
        "148",
        "24/33/242",
    ):
        assert phrase in help_text, f"Missing {phrase!r} in --help output"


def test_capture_only_export_round_trip_signed_and_stripped_privacy(tmp_path: Path) -> None:
    shim = _load_shim_offline()
    secret_key = b"\xab" * 32
    signing = bridge.MavlinkSigning(secret_key=secret_key, link_id=1, initial_timestamp=100)

    # Mix unsigned pre-signing, plaintext SETUP_SIGNING (256), signed telemetry, geo/privacy, unknown, malformed
    hb_unsigned = bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)
    setup_sig = bridge.encode_setup_signing(seq=1, secret_key=secret_key, initial_timestamp=100)
    hb_signed = bridge.encode_heartbeat(seq=2, custom_mode=4, base_mode=0x89, signing=signing)
    pos_signed = bridge.encode_local_position_ned(
        seq=3, time_boot_ms=500, x=1.0, y=2.0, z=-5.0, vx=0.5, vy=0.0, vz=0.0, signing=signing
    )
    alt_signed = bridge.encode_altitude(seq=4, time_usec=500_000, altitude_relative=5.0, compid=190, signing=signing)
    servo_signed = bridge.encode_servo_output_raw(seq=5, time_usec=500_000, servos=(1500, 1510, 1505, 1495, 0, 0, 0, 0), signing=signing)
    gps_signed = bridge.encode_gps_raw_int(seq=6, fix_type=3, lat=263700000, lon=-801000000, satellites_visible=10, signing=signing)
    gpi_signed = bridge.encode_global_position_int(seq=7, time_boot_ms=500, lat=263700000, lon=-801000000, alt=5000, relative_alt=5000, signing=signing)
    home_signed = bridge.encode_home_position(seq=8, latitude=263700000, longitude=-801000000, altitude=5000, signing=signing)
    av_signed = bridge.encode_autopilot_version(seq=9, capabilities=3, flight_sw_version=(4 << 24) | (6 << 16) | (3 << 8), uid=123456, uid2=b"\x01" * 18, signing=signing)
    st_signed = bridge.encode_system_time(seq=10, time_unix_usec=1_700_000_000_000_000, time_boot_ms=500, signing=signing)
    unknown_ahrs2 = bytes((bridge.MAVLINK_V2_STX, 4, 0, 0, 11, 1, 1, 178, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    malformed = b"\x00\xff\x01"

    frames = (
        bridge.CapturedFrame(0.0, "in", hb_unsigned),
        bridge.CapturedFrame(0.1, "out", setup_sig),
        bridge.CapturedFrame(0.2, "in", hb_signed),
        bridge.CapturedFrame(0.3, "in", pos_signed),
        bridge.CapturedFrame(0.4, "in", alt_signed),
        bridge.CapturedFrame(0.5, "in", servo_signed),
        bridge.CapturedFrame(0.6, "in", gps_signed),
        bridge.CapturedFrame(0.7, "in", gpi_signed),
        bridge.CapturedFrame(0.8, "in", home_signed),
        bridge.CapturedFrame(0.9, "in", av_signed),
        bridge.CapturedFrame(1.0, "in", st_signed),
        bridge.CapturedFrame(1.1, "in", unknown_ahrs2),
        bridge.CapturedFrame(1.2, "in", malformed),
    )

    cap_raw = tmp_path / "lr_raw.json"
    cap_stripped = tmp_path / "lr_stripped.json"
    cap_re_stripped = tmp_path / "lr_re_stripped.json"

    # Capture-only call (live_audit=None, live_step_schedule=None, audit_out=None)
    shim.write_capture_and_audit_exports(
        captured_frames=frames,
        profile="copter-4.6.3",
        scenario="link_recovery",
        fw_version="4.6.3",
        capture_out=cap_raw,
        capture_strip_global=False,
    )
    shim.write_capture_and_audit_exports(
        captured_frames=frames,
        profile="copter-4.6.3",
        scenario="link_recovery",
        fw_version="4.6.3",
        capture_out=cap_stripped,
        capture_strip_global=True,
    )

    # Audit export without live_audit must fail closed
    with pytest.raises(ValueError, match="live_audit"):
        shim.write_capture_and_audit_exports(
            captured_frames=frames,
            profile="copter-4.6.3",
            scenario="param_audit_replay",
            audit_out=tmp_path / "audit.json",
        )

    # Unstripped capture metadata + blackbox strip round-trip
    raw_obj = json.loads(cap_raw.read_text(encoding="utf-8"))
    assert raw_obj["metadata"] == {
        "fw_version": "4.6.3",
        "profile": "copter-4.6.3",
        "scenario": "link_recovery",
        "strip_global_position_frames": False,
    }
    strip_res = blackbox.strip_capture(cap_raw, cap_re_stripped)
    assert strip_res["stripped_global_position_frames"] == 3
    assert strip_res["stripped_secret_frames"] == 1
    assert strip_res["stripped_unallowlisted_or_malformed_frames"] == 4
    assert strip_res["output_frames"] == 5
    assert strip_res["contains_global_position_frames"] is False
    re_inspected = blackbox.inspect_capture(
        cap_re_stripped,
        signing_key_hex=secret_key.hex(),
        signing_accept_unsigned=True,
    )
    assert re_inspected["wire_summary"]["unknown_msgids"] == {}
    assert re_inspected["adapter_diagnostics"]["unknown_msgid_count"] == 0

    # Stripped capture must NEVER leak signing secret, geo frames, ID 148/2, unknown, or malformed
    stripped_text = cap_stripped.read_text(encoding="utf-8")
    assert secret_key.hex() not in stripped_text.lower()
    stripped_obj = json.loads(stripped_text)
    assert stripped_obj["metadata"] == {
        "fw_version": "4.6.3",
        "profile": "copter-4.6.3",
        "scenario": "link_recovery",
        "strip_global_position_frames": True,
    }
    assert stripped_obj["contains_global_position_frames"] is False
    assert stripped_obj["stripped_global_position_frames"] == 3
    assert not (_collect_all_keys(stripped_obj) & FORBIDDEN_PRIVACY_AND_GEO_KEYS)

    # Pipe stripped capture directly into blackbox.inspect_capture (accepting unsigned + verifying signed)
    inspected = blackbox.inspect_capture(
        cap_stripped,
        signing_key_hex=secret_key.hex(),
        signing_accept_unsigned=True,
    )
    assert inspected["wire_summary"]["malformed_packets"] == 0
    assert inspected["wire_summary"]["unknown_msgids"] == {}
    assert inspected["wire_summary"]["signed_packets"] == 4
    known = inspected["wire_summary"]["known_msgids"]
    for forbidden_msg in (
        "SETUP_SIGNING",
        "AUTOPILOT_VERSION",
        "SYSTEM_TIME",
        "GPS_RAW_INT",
        "GLOBAL_POSITION_INT",
        "HOME_POSITION",
    ):
        assert forbidden_msg not in known, forbidden_msg
    assert inspected["adapter_diagnostics"]["framing_error_count"] == 0
    assert inspected["adapter_diagnostics"]["signature_error_count"] == 0
    assert inspected["adapter_diagnostics"]["unknown_msgid_count"] == 0
    assert inspected["privacy"]["audit_output_geo_free"] is True
    assert not (_collect_all_keys(inspected) & FORBIDDEN_PRIVACY_AND_GEO_KEYS)


def test_report_harness_path_invariance_and_sr1_extra_absent(tmp_path: Path) -> None:
    shim = _load_shim_offline()
    report = shim.Report()
    report.scenario = "default"
    report.profile = "copter-4.6.3"
    report.report_path = tmp_path / "report.json"
    report.check("synthetic_ok", True)
    report.write()

    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["harness"] == "follow-me-drone-agent/tools/sitl_bridge_live_harness.py"
    assert payload["scenario"] == "default"
    assert payload["profile"] == "copter-4.6.3"
    assert payload["pass"] is True

    for sc in shim.SCENARIOS:
        lines = shim.param_lines(sc)
        assert not any(line.startswith("SR1_EXTRA2") for line in lines), sc
        assert not any(line.startswith("SR1_EXTRA3") for line in lines), sc


def test_wave17_r1_minors_and_wave18_sensor_health_offline_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TDD coverage for all 6 Wave 17 R1 minor items + Scenario #19 offline contracts."""
    # Minor 1: _load_shim_offline() pops its injected fake pymavlink stub in `finally`
    # even when run in a mixed suite where earlier tests may have populated sys.modules.
    monkeypatch.delitem(sys.modules, "pymavlink", raising=False)
    monkeypatch.delitem(sys.modules, "pymavlink.mavutil", raising=False)
    shim = _load_shim_offline()
    assert "pymavlink" not in sys.modules
    assert "pymavlink.mavutil" not in sys.modules
    # Also verify pre-existing pymavlink entries are preserved untouched.
    sentinel_pkg = types.ModuleType("pymavlink")
    sentinel_mavutil = types.ModuleType("pymavlink.mavutil")
    sentinel_pkg.mavutil = sentinel_mavutil
    monkeypatch.setitem(sys.modules, "pymavlink", sentinel_pkg)
    monkeypatch.setitem(sys.modules, "pymavlink.mavutil", sentinel_mavutil)
    _load_shim_offline()
    assert sys.modules["pymavlink"] is sentinel_pkg
    assert sys.modules["pymavlink.mavutil"] is sentinel_mavutil

    # Minor 4: reset_stop_state() clears _CLEANING_UP and _STOP_SIGNAL cleanly
    import sitl_harness.runtime as rt

    rt.mark_cleaning_up(True)
    rt._STOP_SIGNAL = 15
    assert rt._CLEANING_UP is True and rt._STOP_SIGNAL == 15
    shim.reset_stop_state()
    assert rt._CLEANING_UP is False and rt._STOP_SIGNAL is None

    # Minor 5: scenarios/default.py uses `transport if recorder is None else recorder`
    default_src = (PKG_ROOT / "scenarios" / "default.py").read_text(encoding="utf-8")
    assert "recorder or transport" not in default_src
    assert "transport if recorder is None else recorder" in default_src

    # Wave 18 R1 Minor #5: Behavioral tests for pure export_universal_capture() helper
    import threading

    class _FakeRecorder:
        def __init__(self, frames: tuple[bridge.CapturedFrame, ...], dropped: int = 0) -> None:
            self._frames = frames
            self.frames_dropped = dropped

        def frames(self) -> tuple[bridge.CapturedFrame, ...]:
            return self._frames

    lock = threading.RLock()
    sample_frames = (
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
    )
    called: list[str] = []

    def _spy_exporter(**kwargs: object) -> None:
        called.append(str(kwargs["scenario"]))
        shim.write_capture_and_audit_exports(**kwargs)  # type: ignore[arg-type]

    # 1. Already-exported skips silently without invoking exporter
    rep_skip = shim.Report()
    assert (
        shim.export_universal_capture(
            report=rep_skip,
            scenario="default",
            capture_out_path=tmp_path / "skip.json",
            capture_strip_global=False,
            recorder=_FakeRecorder(sample_frames),
            lock=lock,
            already_exported=True,
            exporter=_spy_exporter,
        )
        is True
    )
    assert called == []
    assert not (tmp_path / "skip.json").exists()

    # 2. Empty recorder with require_nonempty=True skips cleanly
    rep_empty = shim.Report()
    assert (
        shim.export_universal_capture(
            report=rep_empty,
            scenario="default",
            capture_out_path=tmp_path / "empty.json",
            capture_strip_global=True,
            recorder=_FakeRecorder(()),
            lock=lock,
            require_nonempty=True,
            exporter=_spy_exporter,
        )
        is False
    )
    assert called == []
    assert "capture_out" not in rep_empty.paths
    assert not (tmp_path / "empty.json").exists()

    # 3. Nonempty post-mortem export writes capture and sets report.paths['capture_out']
    rep_pm = shim.Report()
    rep_pm.profile = "copter-4.6.3"
    pm_path = tmp_path / "postmortem.json"
    assert (
        shim.export_universal_capture(
            report=rep_pm,
            scenario="default",
            capture_out_path=pm_path,
            capture_strip_global=True,
            recorder=_FakeRecorder(sample_frames, dropped=0),
            lock=lock,
            require_nonempty=True,
            exporter=_spy_exporter,
        )
        is True
    )
    assert called == ["default"]
    assert pm_path.exists()
    assert rep_pm.paths["capture_out"] == str(pm_path.resolve())
    assert rep_pm.metrics["capture_frame_count"] == 1

    # 4. Exception containment records note without masking primary exception
    def _boom_exporter(**_kwargs: object) -> None:
        raise OSError("simulated disk full")

    rep_err = shim.Report()
    assert (
        shim.export_universal_capture(
            report=rep_err,
            scenario="default",
            capture_out_path=tmp_path / "err.json",
            capture_strip_global=False,
            recorder=_FakeRecorder(sample_frames),
            lock=lock,
            require_nonempty=True,
            contain_errors=True,
            exporter=_boom_exporter,
        )
        is False
    )
    assert any("post-mortem capture export failed: OSError: simulated disk full" in n for n in rep_err.notes)
    with pytest.raises(OSError, match="simulated disk full"):
        shim.export_universal_capture(
            report=shim.Report(),
            scenario="default",
            capture_out_path=tmp_path / "err2.json",
            capture_strip_global=False,
            recorder=_FakeRecorder(sample_frames),
            lock=lock,
            contain_errors=False,
            exporter=_boom_exporter,
        )

    # Scenario #19 RcSender roll/pitch/yaw PWM attributes default to 1500
    rc = shim.RcSender(0)
    try:
        assert rc.roll_pwm == 1500
        assert rc.pitch_pwm == 1500
        assert rc.yaw_pwm == 1500
    finally:
        rc.stop()

    # Scenario #19 params and mismatch check
    exp = shim.sensor_health_stick_override_expected()
    assert exp["ARMING_CHECK"] == 1.0
    assert exp["FENCE_ENABLE"] == 1.0
    assert shim.sensor_health_stick_override_param_mismatches(exp) == []
    bad_vals = dict(exp)
    bad_vals["FENCE_ENABLE"] = 0.0
    assert len(shim.sensor_health_stick_override_param_mismatches(bad_vals)) == 1

    # Scenario #19 observation & evaluator positive + negative coverage
    def _passing_obs():
        return shim.SensorHealthStickOverrideObservation(
            modes_available=True,
            guided_custom_mode=4,
            rtl_custom_mode=6,
            interval_acks_accepted=True,
            scaled_imu_received=True,
            scaled_imu_accel_norm_g=1.0,
            scaled_pressure_received=True,
            baseline_pressure_hpa=945.0,
            mission_current_received=True,
            attitude_target_received=True,
            ahrs_received=True,
            ahrs_baseline_error_rp=0.02,
            rc_channels_received=True,
            core_sensor_health_ok_ground=True,
            rc_receiver_health_observed=True,
            ground_landed_state_seen=True,
            checked_arm_accepted=True,
            in_air_landed_state_seen=True,
            baseline_guided_follow_pass=True,
            stick_override_rc_observed=1750,
            stick_override_stayed_guided=True,
            stick_override_clamped_zero=True,
            stick_override_restored_passed=True,
            sim_baro_glitch_set=True,
            baro_glitch_pressure_hpa=942.0,
            baro_glitch_pressure_drop_hpa=3.0,
            sim_baro_disable_set=True,
            baro_health_bit_cleared=True,
            baro_disable_stayed_guided=True,
            baro_disable_sensor_unhealthy_clamped=True,
            sim_baro_restored=True,
            baro_health_recovered=True,
            post_baro_recovery_follow_passed=True,
            altitude_before_rtl_m=5.0,
            rtl_ack_accepted=True,
            rtl_mode_gcs=True,
            rtl_mode_adapter=True,
            rtl_mode_stays_rtl=True,
            min_altitude_m=0.05,
            final_altitude_m=0.05,
            ext_state_landing_seen=True,
            ext_state_on_ground_final=True,
            sim_hit_ground_seen=True,
            disarm_statustext_gcs=True,
            disarm_statustext_adapter=True,
            gcs_disarmed=True,
            adapter_disarmed=True,
            disarm_s=12.0,
            no_fence_breach=True,
            captured_frame_count=500,
            captured_frames_dropped=0,
            capture_envelope_roundtrip_ok=True,
            privacy_strip_policy_ok=True,
            replay_telemetry_parity_ok=True,
            audit_decisions_match=True,
            replay_framing_errors=0,
            replay_disarmed_final=True,
            audit_output_geo_free=True,
            adapter_framing_errors_delta=0,
            adapter_unknown_msgid_count=10,
            adapter_decode_counter_consistent=True,
        )

    rep_ok = shim.Report()
    assert shim.evaluate_sensor_health_stick_override_observation(rep_ok, _passing_obs()) is True
    assert rep_ok.failures == []

    # Negative: failing stick override or baro disable or audit parity must fail evaluator
    for field_name, bad_val in (
        ("stick_override_clamped_zero", False),
        ("stick_override_stayed_guided", False),
        ("baro_glitch_pressure_drop_hpa", 0.2),
        ("baro_health_bit_cleared", False),
        ("baro_disable_sensor_unhealthy_clamped", False),
        ("baro_health_recovered", False),
        ("audit_decisions_match", False),
        ("audit_output_geo_free", False),
        ("privacy_strip_policy_ok", False),
    ):
        obs_bad = _passing_obs()
        setattr(obs_bad, field_name, bad_val)
        rep_bad = shim.Report()
        assert shim.evaluate_sensor_health_stick_override_observation(rep_bad, obs_bad) is False, field_name

    # sensor_health_stick_override_decisions_match enforces exact parity + pilot_stick_override & sensor_unhealthy
    sample_audit = {
        "total_decisions": 2,
        "clamped_decisions": 2,
        "passed_decisions": 0,
        "kill_latched_decisions": 0,
        "reason_counts": {"pilot_stick_override": 1, "sensor_unhealthy": 1},
        "decisions": [
            {"seq": 1, "clamped": True, "kill_latched": False, "reasons": ["pilot_stick_override"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
            {"seq": 2, "clamped": True, "kill_latched": False, "reasons": ["sensor_unhealthy"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
        ],
    }
    assert shim.sensor_health_stick_override_decisions_match(sample_audit, dict(sample_audit), 2) is True
    missing_reason = {**sample_audit, "reason_counts": {"pilot_stick_override": 2}}
    assert shim.sensor_health_stick_override_decisions_match(missing_reason, dict(missing_reason), 2) is False


def test_wave19_wind_authority_attitude_gate_offline_contracts() -> None:
    """TDD coverage for Scenario #20 (`wind_authority_attitude_gate`) offline contracts."""
    shim = _load_shim_offline()

    # Cross-version rule: Scenario #20 must NEVER use 4.6.3-only SIM_WIND_TC
    wa_src = (PKG_ROOT / "scenarios" / "wind_authority.py").read_text(encoding="utf-8")
    assert "SIM_WIND_TC" not in wa_src
    assert "SIM_WIND_T" in wa_src

    # Params & mismatch check (SR1_EXTRA2/SR1_EXTRA3 absent)
    lines = shim.param_lines("wind_authority_attitude_gate")
    assert not any(line.startswith("SR1_EXTRA2") for line in lines)
    assert not any(line.startswith("SR1_EXTRA3") for line in lines)
    exp = shim.wind_authority_attitude_gate_expected()
    assert exp["ARMING_CHECK"] == 1.0
    assert exp["FENCE_ENABLE"] == 1.0
    assert shim.wind_authority_attitude_gate_param_mismatches(exp) == []
    bad_vals = dict(exp)
    bad_vals["FENCE_ENABLE"] = 0.0
    assert len(shim.wind_authority_attitude_gate_param_mismatches(bad_vals)) == 1

    def _passing_obs():
        return shim.WindAuthorityAttitudeObservation(
            modes_available=True,
            guided_custom_mode=4,
            rtl_custom_mode=6,
            interval_acks_accepted=True,
            streams_live_ground=True,
            ground_landed_state_seen=True,
            checked_arm_accepted=True,
            in_air_landed_state_seen=True,
            position_target_received=True,
            baseline_guided_follow_pass=True,
            echo_vel_matched=True,
            echo_vel_error_mps=0.05,
            downdraft_params_set=True,
            downdraft_peak_thrust=0.82,
            downdraft_thrust_clamped=True,
            downdraft_recovered_passed=True,
            gust_params_set=True,
            gust_peak_tracking_error_deg=14.5,
            gust_tracking_error_clamped=True,
            imu_noise_params_set=True,
            imu_peak_accel_g=2.1,
            imu_accel_clamped=True,
            sim_wind_and_imu_restored=True,
            post_recovery_follow_passed=True,
            altitude_before_rtl_m=5.0,
            rtl_ack_accepted=True,
            rtl_mode_gcs=True,
            rtl_mode_adapter=True,
            rtl_mode_stays_rtl=True,
            min_altitude_m=0.05,
            final_altitude_m=0.05,
            ext_state_landing_seen=True,
            ext_state_on_ground_final=True,
            sim_hit_ground_seen=True,
            disarm_statustext_gcs=True,
            disarm_statustext_adapter=True,
            gcs_disarmed=True,
            adapter_disarmed=True,
            disarm_s=12.0,
            no_fence_breach=True,
            captured_frame_count=600,
            captured_frames_dropped=0,
            capture_envelope_roundtrip_ok=True,
            privacy_strip_policy_ok=True,
            replay_telemetry_parity_ok=True,
            audit_decisions_match=True,
            replay_framing_errors=0,
            replay_disarmed_final=True,
            audit_output_geo_free=True,
            adapter_framing_errors_delta=0,
            adapter_unknown_msgid_count=10,
            adapter_decode_counter_consistent=True,
        )

    rep_ok = shim.Report()
    assert shim.evaluate_wind_authority_attitude_observation(rep_ok, _passing_obs()) is True
    assert rep_ok.failures == []

    for field_name, bad_val in (
        ("echo_vel_matched", False),
        ("downdraft_thrust_clamped", False),
        ("downdraft_recovered_passed", False),
        ("gust_tracking_error_clamped", False),
        ("imu_accel_clamped", False),
        ("sim_wind_and_imu_restored", False),
        ("post_recovery_follow_passed", False),
        ("audit_decisions_match", False),
        ("audit_output_geo_free", False),
        ("privacy_strip_policy_ok", False),
        ("no_fence_breach", False),
    ):
        obs_bad = _passing_obs()
        setattr(obs_bad, field_name, bad_val)
        rep_bad = shim.Report()
        assert shim.evaluate_wind_authority_attitude_observation(rep_bad, obs_bad) is False, field_name

    # wind_authority_attitude_decisions_match requires exact parity AND all 3 new clamp reasons
    sample_audit = {
        "total_decisions": 3,
        "clamped_decisions": 3,
        "passed_decisions": 0,
        "kill_latched_decisions": 0,
        "reason_counts": {
            "attitude_target_thrust_high": 1,
            "attitude_tracking_error_high": 1,
            "imu_accel_high": 1,
        },
        "decisions": [
            {"seq": 1, "clamped": True, "kill_latched": False, "reasons": ["attitude_target_thrust_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
            {"seq": 2, "clamped": True, "kill_latched": False, "reasons": ["attitude_tracking_error_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
            {"seq": 3, "clamped": True, "kill_latched": False, "reasons": ["imu_accel_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
        ],
    }
    assert shim.wind_authority_attitude_decisions_match(sample_audit, dict(sample_audit), 3) is True
    for drop_reason in ("attitude_target_thrust_high", "attitude_tracking_error_high", "imu_accel_high"):
        bad_reasons = dict(sample_audit["reason_counts"])
        del bad_reasons[drop_reason]
        bad_audit = {**sample_audit, "reason_counts": bad_reasons}
        assert shim.wind_authority_attitude_decisions_match(bad_audit, dict(bad_audit), 3) is False


def test_wave21_redundancy_esc_gate_offline_contracts() -> None:
    """TDD coverage for Scenario #21 (`redundancy_esc_gate`) offline contracts."""
    shim = _load_shim_offline()

    # Params & mismatch check (SR1_EXTRA2/SR1_EXTRA3 absent)
    lines = shim.param_lines("redundancy_esc_gate")
    assert not any(line.startswith("SR1_EXTRA2") for line in lines)
    assert not any(line.startswith("SR1_EXTRA3") for line in lines)
    exp = shim.redundancy_esc_gate_expected()
    assert exp["ARMING_CHECK"] == 1.0
    assert exp["FENCE_ENABLE"] == 1.0
    assert shim.redundancy_esc_gate_param_mismatches(exp) == []
    bad_vals = dict(exp)
    bad_vals["FENCE_ENABLE"] = 0.0
    assert len(shim.redundancy_esc_gate_param_mismatches(bad_vals)) == 1

    def _passing_obs():
        return shim.RedundancyEscObservation(
            modes_available=True,
            guided_custom_mode=4,
            rtl_custom_mode=6,
            interval_acks_accepted=True,
            vib_and_noise_params_set=True,
            streams_live_ground=True,
            ground_landed_state_seen=True,
            checked_arm_accepted=True,
            in_air_landed_state_seen=True,
            quat_euler_agreement_deg=0.05,
            baseline_imu_disagreement_g=0.01,
            baseline_baro_discrepancy_hpa=0.05,
            baseline_esc_max_rpm=5200,
            baseline_esc_rpm_imbalance_pct=1.2,
            baseline_esc_max_temp_c=32,
            baseline_guided_follow_pass=True,
            imu2_bias_param_set=True,
            imu2_peak_disagreement_g=0.41,
            imu2_disagreement_clamped=True,
            imu2_recovery_passed=True,
            baro2_glitch_param_set=True,
            baro2_peak_discrepancy_hpa=2.8,
            baro2_discrepancy_clamped=True,
            baro2_recovery_passed=True,
            esc_fault_params_set=True,
            esc_peak_rpm=8500,
            esc_peak_rpm_imbalance_pct=28.0,
            esc_imbalance_clamped=True,
            esc_recovery_passed=True,
            sim_params_restored=True,
            altitude_before_rtl_m=5.0,
            rtl_ack_accepted=True,
            rtl_mode_gcs=True,
            rtl_mode_adapter=True,
            rtl_mode_stays_rtl=True,
            min_altitude_m=0.05,
            final_altitude_m=0.05,
            ext_state_landing_seen=True,
            ext_state_on_ground_final=True,
            sim_hit_ground_seen=True,
            disarm_statustext_gcs=True,
            disarm_statustext_adapter=True,
            gcs_disarmed=True,
            adapter_disarmed=True,
            disarm_s=12.0,
            no_fence_breach=True,
            captured_frame_count=700,
            captured_frames_dropped=0,
            capture_envelope_roundtrip_ok=True,
            privacy_strip_policy_ok=True,
            replay_telemetry_parity_ok=True,
            audit_decisions_match=True,
            replay_framing_errors=0,
            replay_disarmed_final=True,
            audit_output_geo_free=True,
            adapter_framing_errors_delta=0,
            adapter_unknown_msgid_count=10,
            adapter_decode_counter_consistent=True,
        )

    rep_ok = shim.Report()
    assert shim.evaluate_redundancy_esc_observation(rep_ok, _passing_obs()) is True
    assert rep_ok.failures == []

    for field_name, bad_val in (
        ("quat_euler_agreement_deg", 2.5),
        ("baseline_imu_disagreement_g", 0.30),
        ("baseline_baro_discrepancy_hpa", 1.2),
        ("baseline_esc_max_rpm", 0),
        ("imu2_disagreement_clamped", False),
        ("imu2_recovery_passed", False),
        ("baro2_discrepancy_clamped", False),
        ("baro2_recovery_passed", False),
        ("esc_imbalance_clamped", False),
        ("esc_recovery_passed", False),
        ("sim_params_restored", False),
        ("audit_decisions_match", False),
        ("audit_output_geo_free", False),
        ("privacy_strip_policy_ok", False),
        ("no_fence_breach", False),
    ):
        obs_bad = _passing_obs()
        setattr(obs_bad, field_name, bad_val)
        rep_bad = shim.Report()
        assert shim.evaluate_redundancy_esc_observation(rep_bad, obs_bad) is False, field_name

    # redundancy_esc_decisions_match requires exact parity AND all 3 new clamp reasons
    sample_audit = {
        "total_decisions": 3,
        "clamped_decisions": 3,
        "passed_decisions": 0,
        "kill_latched_decisions": 0,
        "reason_counts": {
            "imu_disagreement_high": 1,
            "baro_discrepancy_high": 1,
            "esc_rpm_imbalance_high": 1,
        },
        "decisions": [
            {"seq": 1, "clamped": True, "kill_latched": False, "reasons": ["imu_disagreement_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
            {"seq": 2, "clamped": True, "kill_latched": False, "reasons": ["baro_discrepancy_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
            {"seq": 3, "clamped": True, "kill_latched": False, "reasons": ["esc_rpm_imbalance_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
        ],
    }
    assert shim.redundancy_esc_decisions_match(sample_audit, dict(sample_audit), 3) is True
    for drop_reason in ("imu_disagreement_high", "baro_discrepancy_high", "esc_rpm_imbalance_high"):
        bad_reasons = dict(sample_audit["reason_counts"])
        del bad_reasons[drop_reason]
        bad_audit = {**sample_audit, "reason_counts": bad_reasons}
        assert shim.redundancy_esc_decisions_match(bad_audit, dict(bad_audit), 3) is False

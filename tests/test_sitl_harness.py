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
    if "pymavlink" not in sys.modules:
        pymavlink = types.ModuleType("pymavlink")
        pymavlink.mavutil = types.ModuleType("pymavlink.mavutil")
        sys.modules["pymavlink"] = pymavlink
        sys.modules["pymavlink.mavutil"] = pymavlink.mavutil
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
        if saved_pymavlink is None and "pymavlink" in sys.modules and not hasattr(sys.modules["pymavlink"], "__file__"):
            # Keep stub if tests/test_sitl_bridge.py already expects it or restore cleanly
            pass
        elif saved_pymavlink is not None:
            sys.modules["pymavlink"] = saved_pymavlink
        if saved_mavutil is not None:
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

    assert len(shim.SCENARIOS) == 18
    assert shim.AUDIT_EXPORT_SCENARIOS == ("param_audit_replay", "pilot_takeover_actuator")
    assert shim.EXPORT_CAPABLE_SCENARIOS == shim.AUDIT_EXPORT_SCENARIOS
    assert hasattr(shim, "write_capture_and_audit_exports")
    assert shim.write_param_audit_replay_exports is shim.write_capture_and_audit_exports

    # Static acyclicity & zero top-level mavutil.mavlink.X check across tools/sitl_harness/
    edges: dict[str, set[str]] = {}
    for py_file in sorted(PKG_ROOT.rglob("*.py")):
        rel = py_file.relative_to(PKG_ROOT).with_suffix("")
        mod_name = ".".join(rel.parts)
        if mod_name.endswith(".__init__"):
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
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                parts = mod_name.split(".") if mod_name else []
                if py_file.name != "__init__.py" and parts:
                    parts = parts[:-1]
                up = node.level - 1
                if up:
                    parts = parts[:-up]
                if node.module:
                    parts.extend(node.module.split("."))
                deps.add(".".join(parts))
            for child in ast.iter_child_nodes(node):
                _walk_runtime(child)

        _walk_runtime(tree)
        edges[mod_name] = deps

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


def test_universal_capture_out_cli_across_all_18_scenarios_and_audit_gating(tmp_path: Path) -> None:
    shim = _load_shim_offline()
    cap_out = tmp_path / "capture.json"
    audit_out = tmp_path / "audit.json"
    report_out = tmp_path / "report.json"

    # Every one of the 18 scenarios accepts --capture-out and --capture-out + --capture-strip-global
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

    # --audit-out accepted ONLY on AUDIT_EXPORT_SCENARIOS and rejected with clear message on all other 16
    for sc in shim.AUDIT_EXPORT_SCENARIOS:
        parsed = shim.parse_args(
            ["--scenario", sc, "--capture-out", str(cap_out), "--audit-out", str(audit_out)]
        )
        assert parsed.audit_out == str(audit_out)

    non_audit = [sc for sc in shim.SCENARIOS if sc not in shim.AUDIT_EXPORT_SCENARIOS]
    assert len(non_audit) == 16
    for sc in non_audit:
        err = io.StringIO()
        with redirect_stderr(err), pytest.raises(SystemExit) as exc_info:
            shim.parse_args(["--scenario", sc, "--audit-out", str(audit_out)])
        assert exc_info.value.code == 2
        assert "param_audit_replay" in err.getvalue()
        assert "pilot_takeover_actuator" in err.getvalue()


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
        # Symlink --report paired with --capture-out
        ["--scenario", "default", "--capture-out", str(tmp_path / "ok.json"), "--report", str(sym_target)],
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

"""Offline unit, adversarial, privacy, antisymmetry, and CLI tests for `follow_me.blackbox`."""

from __future__ import annotations

import ast
import errno
import json
import math
import os
import stat
import struct
import subprocess
import sys
import tracemalloc
from pathlib import Path
from typing import Any

import pytest

from follow_me import blackbox
from follow_me import safety_supervisor as sup
from follow_me import sitl_bridge as bridge
from follow_me.controller import Command


def _collect_all_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                keys.add(k)
            keys |= _collect_all_keys(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            keys |= _collect_all_keys(item)
    return keys


def _mavlink_v1_frame(
    msgid: int,
    payload: bytes,
    *,
    seq: int = 0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Minimal syntactically framed MAVLink 1 (0xFE) packet for wire-walker & strip tests."""
    return (
        bytes((0xFE, len(payload), seq & 0xFF, sysid & 0xFF, compid & 0xFF, msgid & 0xFF))
        + payload
        + b"\x00\x00"
    )


def _unknown_v2_frame(
    msgid: int = 27,
    payload: bytes = b"\x01\x02\x03\x04",
    *,
    seq: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: bridge.MavlinkSigning | None = None,
) -> bytes:
    """Structurally valid MAVLink 2 frame carrying an unsupported message ID."""
    incompat = bridge.MAVLINK_IFLAG_SIGNED if (signing is not None and signing.sign_outgoing) else 0
    header = bytes((bridge.MAVLINK_V2_STX, len(payload), incompat, 0, seq & 0xFF, sysid, compid))
    header += msgid.to_bytes(3, "little")
    frame = header + payload + b"\x00\x00"
    if incompat and signing is not None:
        return signing.sign_frame(frame)
    return frame


def _write_capture(
    path: Path,
    frames: list[bridge.CapturedFrame],
    *,
    synthetic: bool = True,
    strip_global: bool = False,
    metadata: dict[str, object] | None = None,
) -> Path:
    text = bridge.dumps_capture_json(
        frames,
        synthetic=synthetic,
        strip_global_position_frames=strip_global,
        metadata=metadata,
        indent=2,
    )
    path.write_text(text + "\n", encoding="utf-8")
    return path


def _build_rich_capture_frames(
    *,
    signing: bridge.MavlinkSigning | None = None,
    include_malformed: bool = True,
    include_v1: bool = True,
    include_unknown: bool = True,
    include_multiframe: bool = True,
    guided_mode: int = 4,
) -> list[bridge.CapturedFrame]:
    """Build a deterministic capture spanning telemetry, params, statustexts, global frames, and edges."""
    seq = 0

    def nxt_seq() -> int:
        nonlocal seq
        val = seq
        seq = (seq + 1) % 256
        return val

    frames: list[bridge.CapturedFrame] = []
    # Base GUIDED armed heartbeat (MAV_MODE_FLAG_SAFETY_ARMED=0x80 | GUIDED=0x08 | CUSTOM=0x01)
    hb_guided = bridge.encode_heartbeat(
        seq=nxt_seq(),
        custom_mode=guided_mode,
        base_mode=0x89,
        system_status=bridge.MAV_STATE_ACTIVE,
        signing=signing,
    )
    frames.append(bridge.CapturedFrame(0.0, "in", hb_guided))
    frames.append(
        bridge.CapturedFrame(
            0.05,
            "in",
            bridge.encode_local_position_ned(
                seq=nxt_seq(),
                time_boot_ms=100,
                x=0.0,
                y=0.0,
                z=-5.0,
                vx=0.5,
                vy=0.0,
                vz=0.0,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.1,
            "in",
            bridge.encode_altitude(
                seq=nxt_seq(),
                time_usec=100_000,
                altitude_relative=5.0,
                compid=190,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.15,
            "in",
            bridge.encode_attitude(
                seq=nxt_seq(),
                time_boot_ms=150,
                roll=math.radians(8.0),
                pitch=math.radians(-6.0),
                yaw=0.0,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.2,
            "in",
            bridge.encode_sys_status(
                seq=nxt_seq(),
                voltage_battery=12400,
                battery_remaining=85,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.25,
            "in",
            bridge.encode_battery_status(
                seq=nxt_seq(),
                id=0,
                voltages=(4100, 4100, 4100, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF),
                battery_remaining=80,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.3,
            "in",
            bridge.encode_power_status(
                seq=nxt_seq(),
                vcc=5010,
                vservo=5000,
                flags=bridge.MAV_POWER_STATUS_BRICK_VALID,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.35,
            "in",
            bridge.encode_vfr_hud(
                seq=nxt_seq(),
                airspeed=1.5,
                groundspeed=2.2,
                heading=90,
                throttle=42,
                alt=5.0,
                climb=0.1,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.4,
            "in",
            bridge.encode_vibration(
                seq=nxt_seq(),
                time_usec=400_000,
                vibration_x=2.5,
                vibration_y=4.0,
                vibration_z=1.5,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.45,
            "in",
            bridge.encode_ekf_status_report(
                seq=nxt_seq(),
                flags=(
                    bridge.EKF_ATTITUDE
                    | bridge.EKF_VELOCITY_HORIZ
                    | bridge.EKF_POS_HORIZ_ABS
                ),
                velocity_variance=0.12,
                pos_horiz_variance=0.25,
                pos_vert_variance=0.05,
                compass_variance=0.08,
                terrain_alt_variance=0.0,
                airspeed_variance=0.0,
                signing=signing,
            ),
        )
    )
    # Unhealthy EKF sample later
    frames.append(
        bridge.CapturedFrame(
            0.5,
            "in",
            bridge.encode_ekf_status_report(
                seq=nxt_seq(),
                flags=bridge.EKF_ATTITUDE | bridge.EKF_CONST_POS_MODE,
                velocity_variance=0.4,
                pos_horiz_variance=0.95,
                pos_vert_variance=0.1,
                compass_variance=0.1,
                terrain_alt_variance=0.0,
                airspeed_variance=0.0,
                signing=signing,
            ),
        )
    )
    # GPS_RAW_INT (global position frame - ID 24)
    frames.append(
        bridge.CapturedFrame(
            0.55,
            "in",
            bridge.encode_gps_raw_int(
                seq=nxt_seq(),
                time_usec=550_000,
                fix_type=3,
                lat=263700000,
                lon=-801000000,
                alt=10_000,
                eph=121,
                satellites_visible=10,
                h_acc=650,
                signing=signing,
            ),
        )
    )
    # Second GPS_RAW_INT with lower sats and higher h_acc/hdop
    frames.append(
        bridge.CapturedFrame(
            0.6,
            "in",
            bridge.encode_gps_raw_int(
                seq=nxt_seq(),
                time_usec=600_000,
                fix_type=3,
                lat=263700100,
                lon=-801000100,
                alt=10_500,
                eph=245,
                satellites_visible=6,
                h_acc=3200,
                signing=signing,
            ),
        )
    )
    # GLOBAL_POSITION_INT (ID 33) + HOME_POSITION (ID 242)
    frames.append(
        bridge.CapturedFrame(
            0.65,
            "in",
            bridge.encode_global_position_int(
                seq=nxt_seq(),
                time_boot_ms=650,
                lat=263700200,
                lon=-801000200,
                alt=15_000,
                relative_alt=5_000,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.7,
            "in",
            bridge.encode_home_position(
                seq=nxt_seq(),
                latitude=263700000,
                longitude=-801000000,
                altitude=10_000,
                signing=signing,
            ),
        )
    )
    # Fence breach + clear
    frames.append(
        bridge.CapturedFrame(
            0.75,
            "in",
            bridge.encode_fence_status(
                seq=nxt_seq(),
                breach_status=1,
                breach_count=1,
                breach_type=3,
                breach_mitigation=1,
                signing=signing,
            ),
        )
    )
    # PARAM_VALUE snapshots
    frames.append(
        bridge.CapturedFrame(
            0.8,
            "in",
            bridge.encode_param_value(
                seq=nxt_seq(),
                param_id="ARMING_CHECK",
                param_value=1.0,
                param_type=bridge.MAV_PARAM_TYPE_INT32,
                param_count=1388,
                param_index=12,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.85,
            "in",
            bridge.encode_param_value(
                seq=nxt_seq(),
                param_id="FENCE_RADIUS",
                param_value=30.0,
                param_type=bridge.MAV_PARAM_TYPE_REAL32,
                param_count=1388,
                param_index=99,
                signing=signing,
            ),
        )
    )
    # Multi-chunk UTF-8 boundary-split STATUSTEXT (arriving out of order: chunk 1 then chunk 0)
    full_msg = ("A" * 49 + "é" + " boundary ok").encode("utf-8")
    chunk0 = full_msg[:50]
    chunk1 = full_msg[50:] + b"\x00"
    frames.append(
        bridge.CapturedFrame(
            0.9,
            "in",
            bridge.encode_statustext(
                seq=nxt_seq(),
                severity=6,
                text=chunk1,
                id=77,
                chunk_seq=1,
                signing=signing,
            ),
        )
    )
    frames.append(
        bridge.CapturedFrame(
            0.95,
            "in",
            bridge.encode_statustext(
                seq=nxt_seq(),
                severity=6,
                text=chunk0,
                id=77,
                chunk_seq=0,
                signing=signing,
            ),
        )
    )
    # Outbound PARAM_REQUEST_READ
    frames.append(
        bridge.CapturedFrame(
            1.0,
            "out",
            bridge.encode_param_request_read(
                seq=0,
                param_id="ARMING_CHECK",
                sysid=1,
                compid=190,
                signing=signing,
            ),
        )
    )
    # Higher altitude sample
    frames.append(
        bridge.CapturedFrame(
            1.05,
            "in",
            bridge.encode_altitude(
                seq=nxt_seq(),
                time_usec=1_050_000,
                altitude_relative=12.5,
                compid=190,
                signing=signing,
            ),
        )
    )
    if include_unknown:
        frames.append(
            bridge.CapturedFrame(
                1.1,
                "in",
                _unknown_v2_frame(27, seq=nxt_seq(), signing=signing),
            )
        )
    if include_v1:
        frames.append(
            bridge.CapturedFrame(
                1.15,
                "in",
                _mavlink_v1_frame(bridge.MSG_HEARTBEAT, b"\x00" * 9, seq=0),
            )
        )
    if include_multiframe:
        p1 = bridge.encode_heartbeat(
            seq=nxt_seq(), custom_mode=guided_mode, base_mode=0x89, signing=signing
        )
        p2 = bridge.encode_power_status(seq=nxt_seq(), vcc=4950, vservo=5000, signing=signing)
        frames.append(bridge.CapturedFrame(1.2, "in", p1 + p2))
    if include_malformed:
        frames.append(bridge.CapturedFrame(1.25, "in", b"\xfd\x09\x00\x00"))
        frames.append(bridge.CapturedFrame(1.3, "in", b"\xaa\xbb\xcc"))

    return frames


def _run_live_synthetic_session(
    tmp_path: Path,
    *,
    signing: bridge.MavlinkSigning | None = None,
) -> tuple[Path, Path, dict[str, object]]:
    """Run a realistic synthetic live RecordingTransport + SafetySupervisor session and save capture + audit."""
    now = [0.0]

    class _FakeInnerTransport:
        def __init__(self) -> None:
            self.inbox: list[bytes] = []
            self.sent: list[bytes] = []

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            out = self.inbox[:max_datagrams]
            del self.inbox[:max_datagrams]
            return out

        def send(self, datagram: bytes) -> None:
            self.sent.append(datagram)

    inner = _FakeInnerTransport()
    recorder = bridge.RecordingTransport(inner, clock=lambda: now[0])
    adapter = bridge.MavlinkAdapter(
        recorder,
        hover_speed_mps=1.0,
        heartbeat_interval_s=None,
        clock=lambda: now[0],
        signing=signing.derive_link(2) if signing is not None else None,
    )
    env = sup.SafetyEnvelope(max_radius_m=200.0, min_altitude_m=0.5, max_altitude_m=60.0)
    supervisor = sup.SafetySupervisor(
        env,
        require_gps_3d_fix=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        suppress_non_guided=True,
        guided_custom_mode=4,
        record_decisions=True,
    )

    seq = [0]

    def nxt() -> int:
        v = seq[0]
        seq[0] = (v + 1) % 256
        return v

    def push_base(
        t_s: float,
        *,
        custom_mode: int = 4,
        sats: int = 10,
        eph: int = 121,
        h_acc_mm: int = 500,
        vcc_mv: int = 5000,
        alt_m: float = 5.0,
    ) -> None:
        now[0] = t_s
        inner.inbox.extend(
            [
                bridge.encode_heartbeat(
                    seq=nxt(),
                    custom_mode=custom_mode,
                    base_mode=0x89,
                    signing=signing,
                ),
                bridge.encode_local_position_ned(
                    seq=nxt(),
                    time_boot_ms=int(t_s * 1000),
                    x=0.0,
                    y=0.0,
                    z=-alt_m,
                    vx=0.0,
                    vy=0.0,
                    vz=0.0,
                    signing=signing,
                ),
                bridge.encode_altitude(
                    seq=nxt(),
                    time_usec=int(t_s * 1_000_000),
                    altitude_relative=alt_m,
                    compid=190,
                    signing=signing,
                ),
                bridge.encode_gps_raw_int(
                    seq=nxt(),
                    time_usec=int(t_s * 1_000_000),
                    fix_type=3,
                    lat=263700000,
                    lon=-801000000,
                    alt=10_000,
                    eph=eph,
                    satellites_visible=sats,
                    h_acc=h_acc_mm,
                    signing=signing,
                ),
                bridge.encode_power_status(
                    seq=nxt(),
                    vcc=vcc_mv,
                    vservo=5000,
                    flags=bridge.MAV_POWER_STATUS_BRICK_VALID,
                    signing=signing,
                ),
            ]
        )
        adapter.poll(max_datagrams=64)

    # Step 1: Healthy GUIDED pass
    push_base(0.5, sats=10, eph=121, h_acc_mm=500, vcc_mv=5000)
    now[0] = 0.6
    supervisor.step_adapter(adapter, Command(0.0, 0.4, 0.0), now=now[0])

    # Step 2: Low satellites clamp (7 < 8)
    push_base(1.0, sats=7, eph=121, h_acc_mm=500, vcc_mv=5000)
    now[0] = 1.1
    supervisor.step_adapter(adapter, Command(0.1, 0.5, 0.0), now=now[0])

    # Step 3: Restored pass
    push_base(1.5, sats=10, eph=121, h_acc_mm=500, vcc_mv=5000)
    now[0] = 1.6
    supervisor.step_adapter(adapter, Command(0.0, 0.3, 0.0), now=now[0])

    # Step 4: High h_acc clamp (3.5 m > 1.5 m)
    push_base(2.0, sats=10, eph=121, h_acc_mm=3500, vcc_mv=5000)
    now[0] = 2.1
    supervisor.step_adapter(adapter, Command(0.1, 0.5, 0.0), now=now[0])

    # Step 5: Non-GUIDED RTL suppression
    push_base(2.5, custom_mode=6, sats=10, eph=121, h_acc_mm=500, vcc_mv=5000)
    now[0] = 2.6
    supervisor.step_adapter(adapter, Command(0.0, 0.4, 0.0), now=now[0])

    capture_path = _write_capture(
        tmp_path / "capture.json",
        list(recorder.frames()),
        metadata={"scenario": "synthetic_session"},
    )
    live_audit = supervisor.audit_summary(include_decisions=True)
    audit_path = tmp_path / "live-audit.json"
    audit_path.write_text(
        json.dumps(live_audit, allow_nan=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return capture_path, audit_path, live_audit


# ---- inspect tests ----


def test_inspect_rich_capture_metrics_params_statustext_and_privacy(tmp_path: Path) -> None:
    frames = _build_rich_capture_frames()
    cap_path = _write_capture(
        tmp_path / "rich.json",
        frames,
        metadata={"scenario": "rich_test", "lat": 26.37, "nested": {"lon_deg": -80.1, "ok": 1}},
    )

    result = blackbox.inspect_capture(cap_path)
    assert result["schema"] == "follow-me-mavlink-inspect/1"
    assert result["synthetic"] is True
    assert result["flight_ready"] is False

    # Recursive privacy guard: zero forbidden geo keys anywhere in output.
    keys = {k.lower() for k in _collect_all_keys(result)}
    assert not (keys & blackbox.FORBIDDEN_GEO_KEYS)
    assert result["privacy"]["contains_global_position_frames"] is True
    assert result["privacy"]["stripped_global_position_frames"] == 0
    assert result["privacy"]["redacted_metadata_geo_keys"] == 2
    assert result["privacy"]["audit_output_geo_free"] is True
    assert result["capture_metadata"] == {"scenario": "rich_test", "nested": {"ok": 1}}

    # Wire summary checks (including multi-frame v2, v1, unknown, malformed, outbound).
    ws = result["wire_summary"]
    assert ws["frame_count"] == len(frames)
    assert ws["outbound_count"] == 1
    assert ws["inbound_count"] == len(frames) - 1
    assert ws["duration_s"] == pytest.approx(1.3)
    assert ws["mavlink_v1_packets"] == 1
    assert ws["signed_packets"] == 0
    assert ws["malformed_packets"] == 2
    assert ws["known_msgids"]["HEARTBEAT"]["msgid"] == 0
    assert ws["known_msgids"]["HEARTBEAT"]["count"] == 3  # 1 single v2 + 1 v1 + 1 in concat
    assert ws["known_msgids"]["POWER_STATUS"]["count"] == 2  # 1 single + 1 in concat
    assert ws["known_msgids"]["PARAM_REQUEST_READ"]["count"] == 1
    assert ws["unknown_msgids"] == {"27": 1}

    # Adapter diagnostics.
    diag = result["adapter_diagnostics"]
    assert diag["unknown_msgid_count"] == 1
    # v1 frame + concatenated multi-frame + 2 malformed datagrams -> 4 framing errors in strict v2 adapter
    assert diag["framing_error_count"] == 4
    assert diag["signature_error_count"] == 0
    assert diag["heartbeat_count"] == 1
    assert diag["autopilot_state"]["armed"] is True
    assert diag["autopilot_state"]["custom_mode"] == 4
    assert diag["autopilot_state"]["guided_ready"] is True

    # Parameters snapshot.
    assert set(result["parameters"].keys()) == {"ARMING_CHECK", "FENCE_RADIUS"}
    assert result["parameters"]["ARMING_CHECK"]["value"] == pytest.approx(1.0)
    assert result["parameters"]["FENCE_RADIUS"]["value"] == pytest.approx(30.0)
    assert result["parameters"]["FENCE_RADIUS"]["count"] == 1388

    # Reassembled UTF-8 multi-chunk STATUSTEXT.
    assert result["statustexts_truncated"] is False
    assert len(result["statustexts"]) == 1
    assert result["statustexts"][0]["text"] == ("A" * 49 + "é" + " boundary ok")
    assert result["statustexts"][0]["chunk_count"] == 2

    # Telemetry bounds (strictly local / health, zero lat/lon).
    tb = result["telemetry_bounds"]
    assert tb["altitude_m"] == {"min": pytest.approx(5.0), "max": pytest.approx(12.5)}
    assert tb["groundspeed_mps"] == {"min": pytest.approx(2.2), "max": pytest.approx(2.2)}
    assert tb["airspeed_mps"] == {"min": pytest.approx(1.5), "max": pytest.approx(1.5)}
    assert tb["battery_voltage_v"]["min"] == pytest.approx(12.3)
    assert tb["battery_voltage_v"]["max"] == pytest.approx(12.4)
    assert tb["battery_remaining_pct"] == {"min": 80, "max": 85}
    assert tb["board_voltage_v"] == {"min": pytest.approx(5.01), "max": pytest.approx(5.01)}
    assert tb["max_vibration_mps2"] == pytest.approx(4.0)
    assert tb["max_tilt_deg"] > 9.5
    assert tb["min_gps_satellites"] == 6
    assert tb["max_gps_hdop"] == pytest.approx(2.45)
    assert tb["max_gps_h_acc_m"] == pytest.approx(3.2)
    assert tb["max_ekf_variance"] == pytest.approx(0.95)
    assert tb["ekf_unhealthy_samples"] == 1
    assert tb["fence_breach_samples"] == 1

    # Strict allow_nan=False JSON serialization.
    serialized = json.dumps(result, allow_nan=False)
    assert str(tmp_path) not in serialized


def test_inspect_statustext_truncation_cap_at_200(tmp_path: Path) -> None:
    frames = [
        bridge.CapturedFrame(
            i * 0.01,
            "in",
            bridge.encode_statustext(seq=i % 256, severity=6, text=f"msg-{i}"),
        )
        for i in range(215)
    ]
    cap_path = _write_capture(tmp_path / "many_st.json", frames)
    result = blackbox.inspect_capture(cap_path)
    assert len(result["statustexts"]) == blackbox.MAX_STATUSTEXTS == 200
    assert result["statustexts_truncated"] is True
    assert result["statustexts"][0]["text"] == "msg-0"
    assert result["statustexts"][-1]["text"] == "msg-199"


def test_inspect_signed_capture_valid_wrong_and_mixed_unsigned(tmp_path: Path) -> None:
    key = bytes(range(1, 33))
    wrong_key = bytes(range(33, 65))
    signing = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=5000)
    frames = _build_rich_capture_frames(
        signing=signing,
        include_malformed=False,
        include_v1=False,
        include_unknown=False,
        include_multiframe=False,
    )
    # Append one unsigned frame (in-order seq=25 after ~21 frames) to verify accept-unsigned toggle.
    frames.append(
        bridge.CapturedFrame(
            2.0,
            "in",
            bridge.encode_param_value(seq=25, param_id="UNSIGNED_OK", param_value=7.0),
        )
    )
    cap_path = _write_capture(tmp_path / "signed.json", frames)

    # Correct key, strict unsigned rejection.
    res_strict = blackbox.inspect_capture(cap_path, signing_key_hex=key.hex())
    assert res_strict["wire_summary"]["signed_packets"] == len(frames) - 1
    assert res_strict["wire_summary"]["unsigned_packets"] == 1
    assert res_strict["adapter_diagnostics"]["signature_error_count"] == 1
    assert res_strict["adapter_diagnostics"]["frames_signed_verified"] > 0
    assert res_strict["telemetry_bounds"]["altitude_m"] == {
        "min": pytest.approx(5.0),
        "max": pytest.approx(12.5),
    }
    assert "UNSIGNED_OK" not in res_strict["parameters"]
    assert "ARMING_CHECK" in res_strict["parameters"]

    # Correct key via --signing-key-file matches --signing-key-hex identically.
    key_file = tmp_path / "signing.key"
    key_file.write_text(key.hex() + "\n", encoding="utf-8")
    res_key_file = blackbox.inspect_capture(cap_path, signing_key_file=key_file)
    assert res_key_file == res_strict

    # Mutually exclusive --signing-key-hex and --signing-key-file rejected.
    with pytest.raises(blackbox.BlackboxError, match="mutually exclusive"):
        blackbox.inspect_capture(cap_path, signing_key_hex=key.hex(), signing_key_file=key_file)

    # Symlink signing key file rejected fail-closed.
    sym_key = tmp_path / "sym.key"
    sym_key.symlink_to(key_file)
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox.inspect_capture(cap_path, signing_key_file=sym_key)

    # Correct key + accept unsigned.
    res_mixed = blackbox.inspect_capture(
        cap_path, signing_key_hex=key.hex(), signing_accept_unsigned=True
    )
    assert res_mixed["adapter_diagnostics"]["signature_error_count"] == 0
    assert res_mixed["telemetry_bounds"]["altitude_m"] == {
        "min": pytest.approx(5.0),
        "max": pytest.approx(12.5),
    }
    assert res_mixed["parameters"]["UNSIGNED_OK"]["value"] == pytest.approx(7.0)

    # Wrong key rejects every signed frame, leaving altitude_m unset.
    res_wrong = blackbox.inspect_capture(cap_path, signing_key_hex=wrong_key.hex())
    assert res_wrong["adapter_diagnostics"]["frames_decoded"] == 0
    assert res_wrong["adapter_diagnostics"]["signature_error_count"] == len(frames) - 1
    assert res_wrong["telemetry_bounds"]["altitude_m"] is None


def test_inspect_mixed_sources_seq_gaps_kill_and_cli_flag_surface(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Mix autopilot (sysid=1, compid=1), companion (sysid=1, compid=190), and GCS (sysid=255, compid=190),
    # include a duplicate, an older/stale seq, a sequence gap bridged by an unknown msgid,
    # an incomplete chunked STATUSTEXT evicted by a newer chunked ID, and an RC kill on ch6.
    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=10, custom_mode=4, base_mode=0x89, sysid=1, compid=1)),
        # Duplicate seq=10
        bridge.CapturedFrame(0.05, "in", bridge.encode_heartbeat(seq=10, custom_mode=4, base_mode=0x89, sysid=1, compid=1)),
        # Older/stale seq=8 (delta 254 -> dropped stale)
        bridge.CapturedFrame(0.10, "in", bridge.encode_heartbeat(seq=8, custom_mode=4, base_mode=0x89, sysid=1, compid=1)),
        # Foreign sender filtered when --accept-system-id 1 is passed
        bridge.CapturedFrame(0.15, "in", bridge.encode_heartbeat(seq=0, custom_mode=0, base_mode=0, sysid=255, compid=190)),
        # Companion ALTITUDE on compid=190
        bridge.CapturedFrame(0.20, "in", bridge.encode_altitude(seq=0, time_usec=200_000, altitude_relative=6.0, sysid=1, compid=190)),
        # Unknown msgid=27 at seq=13 creates a wire sequence gap (10 -> 13 skips 11, 12)
        bridge.CapturedFrame(0.25, "in", _unknown_v2_frame(msgid=27, seq=13, sysid=1, compid=1)),
        # Next known frame at seq=14 (gap was already observed on the wire stream!)
        bridge.CapturedFrame(0.30, "in", bridge.encode_rc_channels(seq=14, time_boot_ms=300, channels=[1500, 1500, 1500, 1500, 1500, 1800], sysid=1, compid=1)),
        # Incomplete multi-chunk STATUSTEXT (full 50-byte chunk 0 with id=77, never terminated, then evicted via 17 distinct IDs)
        *[
            bridge.CapturedFrame(
                0.35 + i * 0.01,
                "in",
                bridge.encode_statustext(
                    seq=(15 + i) % 256,
                    severity=6,
                    text="X" * 50,
                    id=77 + i,
                    chunk_seq=0,
                    sysid=1,
                    compid=1,
                ),
            )
            for i in range(18)
        ],
    ]
    cap_path = _write_capture(
        tmp_path / "mixed_sources.json",
        frames,
        metadata={"scenario": "mixed", "lat": 26.0},
    )

    rc = blackbox.main(
        [
            "inspect",
            str(cap_path),
            "--accept-system-id",
            "1",
            "--kill-channel",
            "6",
            "--guided-custom-mode",
            "4",
            "--json",
        ]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    diag = data["adapter_diagnostics"]
    assert diag["frames_filtered"] >= 1
    assert diag["frames_duplicate"] >= 1
    assert diag["frames_dropped_stale"] >= 1
    assert diag["frames_seq_restarts"] >= 0
    assert diag["wire_seq_gap_count"] >= 1
    assert diag["wire_seq_gap_frames"] >= 2
    assert diag["statustext_incomplete_dropped"] >= 1
    assert diag["manual_kill_latched"] is True
    assert diag["manual_kill_cause"] == "rc"

    # Human text mode surfaces autopilot state, bounds, manual kill, verified/filtered, and redacted meta.
    rc_txt = blackbox.main(
        [
            "inspect",
            str(cap_path),
            "--accept-system-id",
            "1",
            "--kill-channel",
            "6",
            "--guided-custom-mode",
            "4",
        ]
    )
    assert rc_txt == 0
    txt = capsys.readouterr().out
    assert "guided_ready=True" in txt
    assert "manual_kill_latched=True" in txt
    assert "filtered=" in txt
    assert "signed_verified=" in txt
    assert "redacted_meta_geo=1" in txt
    assert "alt=" in txt

    # --max-frames smaller than capture fails closed with exit 2.
    assert blackbox.main(["inspect", str(cap_path), "--max-frames", "1"]) == 2
    # Unused eval-only flags (--system-id, --component-id, --stale-after-s) are rejected on inspect.
    for removed_flag, val in (
        ("--system-id", "1"),
        ("--component-id", "190"),
        ("--stale-after-s", "2.0"),
    ):
        assert blackbox.main(["inspect", str(cap_path), removed_flag, val]) == 2
    _ = capsys.readouterr()


def test_inspect_empty_capture_and_cli_text_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cap_path = _write_capture(tmp_path / "empty.json", [])
    rc = blackbox.main(["inspect", str(cap_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "follow-me-mavlink-inspect/1" in out
    assert "flight_ready=False" in out

    rc_json = blackbox.main(["inspect", str(cap_path), "--json"])
    assert rc_json == 0
    data = json.loads(capsys.readouterr().out)
    assert data["wire_summary"]["frame_count"] == 0
    assert data["wire_summary"]["duration_s"] == 0.0
    assert data["adapter_diagnostics"]["autopilot_state"] is None
    assert data["telemetry_bounds"]["altitude_m"] is None


# ---- strip tests ----


def test_strip_removes_v1_v2_multiframe_global_and_geo_metadata(tmp_path: Path) -> None:
    hb = bridge.encode_heartbeat(seq=0)
    gps = bridge.encode_gps_raw_int(seq=1, fix_type=3, lat=374219980, lon=-1220840000)
    gpos = bridge.encode_global_position_int(seq=2, lat=374219980, lon=-1220840000)
    home = bridge.encode_home_position(seq=3, latitude=374219980, longitude=-1220840000)
    signing = bridge.MavlinkSigning(b"\x22" * 32, link_id=1, initial_timestamp=1000)
    signed_hb = bridge.encode_heartbeat(seq=4, signing=signing)
    v1_hb = _mavlink_v1_frame(bridge.MSG_HEARTBEAT, b"\x00" * 9, seq=0)
    v1_gps = _mavlink_v1_frame(bridge.MSG_GPS_RAW_INT, b"\x00" * 30, seq=1)

    frames = [
        bridge.CapturedFrame(0.0, "in", hb),
        bridge.CapturedFrame(0.1, "in", v1_hb),
        bridge.CapturedFrame(0.2, "in", gps),
        bridge.CapturedFrame(0.3, "in", gpos),
        bridge.CapturedFrame(0.4, "in", home),
        bridge.CapturedFrame(0.5, "in", signed_hb + home),
        bridge.CapturedFrame(0.6, "in", v1_hb + v1_gps),
    ]
    in_path = _write_capture(
        tmp_path / "dirty.json",
        frames,
        metadata={"scenario": "strip_test", "latitude": 37.42},
    )
    out_path = tmp_path / "clean.json"
    receipt = blackbox.strip_capture(in_path, out_path)
    assert receipt["schema"] == "follow-me-mavlink-strip/1"
    assert receipt["flight_ready"] is False
    assert receipt["input_frames"] == 7
    assert receipt["output_frames"] == 2
    assert receipt["stripped_frames"] == 5
    assert receipt["stripped_global_position_frames"] == 5
    assert receipt["stripped_secret_frames"] == 0
    assert receipt["stripped_unallowlisted_or_malformed_frames"] == 0
    assert receipt["stripped_total_including_prior"] == 5
    assert receipt["redacted_metadata_geo_keys"] == 1
    assert receipt["contains_global_position_frames"] is False
    assert str(tmp_path) not in json.dumps(receipt, allow_nan=False)

    reloaded = bridge.loads_capture_json(out_path.read_text(encoding="utf-8"))
    assert reloaded == (frames[0], frames[1])
    raw_out = json.loads(out_path.read_text(encoding="utf-8"))
    assert raw_out["contains_global_position_frames"] is False
    assert raw_out["metadata"] == {"scenario": "strip_test"}
    assert not ({k.lower() for k in _collect_all_keys(raw_out)} & blackbox.FORBIDDEN_GEO_KEYS)

    # Re-stripping in-place (output == input) succeeds atomically and preserves prior count!
    receipt2 = blackbox.strip_capture(out_path, out_path)
    assert receipt2["input_frames"] == 2
    assert receipt2["output_frames"] == 2
    assert receipt2["stripped_frames"] == 0
    assert receipt2["stripped_global_position_frames"] == 0
    assert receipt2["stripped_total_including_prior"] == 5
    assert bridge.loads_capture_json(out_path.read_text(encoding="utf-8")) == (frames[0], frames[1])
    # Cumulative stripped_global_position_frames persists inside the rewritten file and inspect().
    raw_out2 = json.loads(out_path.read_text(encoding="utf-8"))
    assert raw_out2["stripped_global_position_frames"] == 5
    insp_after_restrip = blackbox.inspect_capture(out_path)
    assert insp_after_restrip["privacy"]["stripped_global_position_frames"] == 5


def test_strip_fail_closed_allowlist_drops_dialect_geo_secrets_and_malformed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret_key = b"\xaa" * 32
    hb = bridge.encode_heartbeat(seq=0)
    pwr = bridge.encode_power_status(seq=1, vcc=5000)
    local_pos = bridge.encode_local_position_ned(seq=2, time_boot_ms=10, x=1.0, y=2.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)
    cmd_rtl_safe = bridge.encode_command_long(seq=3, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    cmd_interval_safe = bridge.encode_command_long(
        seq=4, command=bridge.MAV_CMD_SET_MESSAGE_INTERVAL, param1=147.0, param2=500000.0
    )
    cmd_set_home_geo = bridge.encode_command_long(
        seq=5, command=179, param5=26.37, param6=-80.10, param7=10.0
    )
    cmd_waypoint_geo = bridge.encode_command_long(
        seq=6, command=16, param5=26.37, param6=-80.10, param7=10.0
    )
    cmd_land_geo = bridge.encode_command_long(
        seq=7, command=bridge.MAV_CMD_NAV_LAND, param5=26.37, param6=-80.10
    )
    gps = bridge.encode_gps_raw_int(seq=8, fix_type=3, lat=263700000, lon=-801000000)
    setup_sig = bridge.encode_setup_signing(seq=9, secret_key=secret_key, initial_timestamp=1234)
    ahrs2 = _unknown_v2_frame(msgid=178, payload=b"\x01" * 24, seq=10)
    simstate = _unknown_v2_frame(msgid=164, payload=b"\x02" * 44, seq=11)
    gps_origin = _unknown_v2_frame(msgid=49, payload=b"\x03" * 12, seq=12)
    oversized_hb = bytes((bridge.MAVLINK_V2_STX, 20, 0, 0, 13, 1, 1, 0, 0, 0)) + (b"\x42" * 20) + b"\x00\x00"
    garbage_prefixed_gps = b"\x00\x01" + gps
    trailing_garbage_hb = hb + b"\x99"

    frames = [
        bridge.CapturedFrame(0.00, "in", hb),
        bridge.CapturedFrame(0.01, "in", local_pos),
        bridge.CapturedFrame(0.02, "in", hb + pwr),
        bridge.CapturedFrame(0.03, "out", cmd_rtl_safe),
        bridge.CapturedFrame(0.04, "out", cmd_interval_safe),
        # Global position (1)
        bridge.CapturedFrame(0.05, "in", gps),
        # Plaintext signing secret (1)
        bridge.CapturedFrame(0.06, "out", setup_sig),
        # Dialect geo, geo COMMAND_LONG, oversized, and malformed/garbage frames (8)
        bridge.CapturedFrame(0.07, "in", ahrs2),
        bridge.CapturedFrame(0.08, "in", simstate),
        bridge.CapturedFrame(0.09, "in", gps_origin),
        bridge.CapturedFrame(0.10, "out", cmd_set_home_geo),
        bridge.CapturedFrame(0.11, "out", cmd_waypoint_geo),
        bridge.CapturedFrame(0.12, "out", cmd_land_geo),
        bridge.CapturedFrame(0.13, "in", oversized_hb),
        bridge.CapturedFrame(0.14, "in", garbage_prefixed_gps),
        bridge.CapturedFrame(0.15, "in", trailing_garbage_hb),
    ]
    in_path = _write_capture(tmp_path / "dirty_all.json", frames, metadata={"lat": 1.0, "ok": "yes"})
    out_path = tmp_path / "clean_all.json"

    rc = blackbox.main(["strip", str(in_path), "--output", str(out_path)])
    assert rc == 0
    txt = capsys.readouterr().out
    assert "redacted_meta_geo=1" in txt
    assert "secret=1" in txt

    receipt = blackbox.strip_capture(in_path, out_path)
    assert receipt["input_frames"] == 16
    assert receipt["output_frames"] == 5
    assert receipt["stripped_global_position_frames"] == 1
    assert receipt["stripped_secret_frames"] == 1
    assert receipt["stripped_unallowlisted_or_malformed_frames"] == 9
    assert receipt["stripped_frames"] == 11
    assert receipt["stripped_total_including_prior"] == 1

    raw_text = out_path.read_text(encoding="utf-8")
    assert secret_key.hex() not in raw_text.lower()
    reloaded = bridge.loads_capture_json(raw_text)
    assert reloaded == tuple(frames[:5])


def test_output_byte_cap_compact_fallback_and_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = [
        bridge.CapturedFrame(i * 0.01, "in", bridge.encode_heartbeat(seq=i % 256))
        for i in range(15)
    ]
    cap_path = _write_capture(tmp_path / "cap_cap.json", frames)

    # Measure pretty vs compact size for strip_capture
    probe_out = tmp_path / "probe_strip.json"
    blackbox.strip_capture(cap_path, probe_out)
    pretty_text = probe_out.read_text(encoding="utf-8")
    compact_text = (
        json.dumps(json.loads(pretty_text), allow_nan=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    )
    pretty_len = len(pretty_text.encode("utf-8"))
    compact_len = len(compact_text.encode("utf-8"))
    assert compact_len < pretty_len

    # Cap strictly between compact_len and pretty_len -> falls back to compact JSON!
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", max(compact_len, len(cap_path.read_bytes())))
    # Make cap_path itself smaller than compact_len? Use a fresh tiny input with large metadata or patch cap after read.
    # Instead, test fallback when pretty_len > cap >= compact_len using a capture with extra whitespace stripped:
    compact_in = tmp_path / "compact_in.json"
    compact_in.write_text(compact_text, encoding="utf-8")
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", compact_len + 10)
    assert compact_len + 10 < pretty_len
    fallback_out = tmp_path / "fallback_strip.json"
    blackbox.strip_capture(compact_in, fallback_out)
    written = fallback_out.read_text(encoding="utf-8")
    assert "\n  " not in written
    assert len(bridge.loads_capture_json(written)) == 15

    # Even compact exceeds cap -> fail-closed BEFORE touching destination!
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", compact_len - 1)
    # Use a tiny input capture? Input read also checks MAX_CAPTURE_BYTES, so test evaluate_capture
    # where MAX_AUDIT_BYTES is independent of MAX_CAPTURE_BYTES!
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", 32 * 1024 * 1024)
    eval_probe = tmp_path / "eval_probe.json"
    blackbox.evaluate_capture(cap_path, sample_hz=5.0, include_decisions=True, output_path=eval_probe)
    eval_pretty = eval_probe.read_text(encoding="utf-8")
    eval_compact = (
        json.dumps(json.loads(eval_pretty), allow_nan=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    )
    eval_pretty_len = len(eval_pretty.encode("utf-8"))
    eval_compact_len = len(eval_compact.encode("utf-8"))
    assert eval_compact_len < eval_pretty_len

    monkeypatch.setattr(blackbox, "MAX_AUDIT_BYTES", eval_compact_len + 10)
    eval_fb = tmp_path / "eval_fallback.json"
    blackbox.evaluate_capture(cap_path, sample_hz=5.0, include_decisions=True, output_path=eval_fb)
    assert "\n  " not in eval_fb.read_text(encoding="utf-8")

    monkeypatch.setattr(blackbox, "MAX_AUDIT_BYTES", eval_compact_len - 1)
    eval_refused = tmp_path / "eval_refused.json"
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.evaluate_capture(
            cap_path, sample_hz=5.0, include_decisions=True, output_path=eval_refused
        )
    assert not eval_refused.exists()

    # Long filename (>200 bytes) succeeds via bounded temp prefix (no ENAMETOOLONG).
    long_name = tmp_path / ("a" * 210 + ".json")
    blackbox.atomic_write_text(long_name, '{"ok": true}\n', label="long-name test")
    assert long_name.read_text(encoding="utf-8") == '{"ok": true}\n'

    # atomic_write_pairs stages both before committing; invalid second target leaves first untouched.
    first_pair = tmp_path / "pair_first.json"
    bad_second_dir = tmp_path / "pair_dir"
    bad_second_dir.mkdir()
    with pytest.raises(blackbox.BlackboxError):
        blackbox.atomic_write_pairs(
            [
                (first_pair, '{"a": 1}\n', "first"),
                (bad_second_dir, '{"b": 2}\n', "second"),
            ]
        )
    assert not first_pair.exists()


# ---- evaluate & diff tests ----


def test_evaluate_exact_live_audit_parity_and_counterfactual_sweep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture_path, live_audit_path, live_audit = _run_live_synthetic_session(tmp_path)
    replay_audit_path = tmp_path / "replay-audit.json"

    rc = blackbox.main(
        [
            "evaluate",
            str(capture_path),
            "--schedule",
            str(live_audit_path),
            "--max-radius-m",
            "200",
            "--min-altitude-m",
            "0.5",
            "--max-altitude-m",
            "60",
            "--hover-speed-mps",
            "1.0",
            "--require-gps-3d-fix",
            "--min-gps-satellites",
            "8",
            "--max-gps-hdop",
            "2.0",
            "--max-gps-h-acc-m",
            "1.5",
            "--min-board-voltage-v",
            "4.5",
            "--suppress-non-guided",
            "--guided-custom-mode",
            "4",
            "--include-decisions",
            "--output",
            str(replay_audit_path),
        ]
    )
    assert rc == 0
    _ = capsys.readouterr()
    replay_audit = json.loads(replay_audit_path.read_text(encoding="utf-8"))
    assert replay_audit["schema"] == sup.SAFETY_AUDIT_SCHEMA
    assert replay_audit["flight_ready"] is False
    assert not ({k.lower() for k in _collect_all_keys(replay_audit)} & blackbox.FORBIDDEN_GEO_KEYS)
    assert replay_audit["total_decisions"] == 5
    assert replay_audit["passed_decisions"] == 2
    assert replay_audit["clamped_decisions"] == 3
    assert replay_audit["reason_counts"] == live_audit["reason_counts"]

    # Diff live vs replay under --fail-on-diff must exit 0 with identical=True!
    rc_diff = blackbox.main(
        ["diff", str(live_audit_path), str(replay_audit_path), "--fail-on-diff", "--json"]
    )
    assert rc_diff == 0
    diff_out = json.loads(capsys.readouterr().out)
    assert diff_out["schema"] == "follow-me-safety-audit-diff/1"
    assert diff_out["flight_ready"] is False
    assert diff_out["identical"] is True
    assert diff_out["decision_comparison"]["status"] == "both_present"
    assert diff_out["decision_comparison"]["matching_steps"] == 5
    assert diff_out["decision_comparison"]["divergent_steps"] == 0
    assert diff_out["decision_comparison"]["first_divergence"] is None

    # Counterfactual tighter board-voltage threshold (5.5 V > 5.0 V): flips passing steps to clamped!
    strict_audit_path = tmp_path / "strict-vcc-audit.json"
    rc_strict = blackbox.main(
        [
            "evaluate",
            str(capture_path),
            "--schedule",
            str(live_audit_path),
            "--max-radius-m",
            "200",
            "--min-altitude-m",
            "0.5",
            "--max-altitude-m",
            "60",
            "--hover-speed-mps",
            "1.0",
            "--require-gps-3d-fix",
            "--min-gps-satellites",
            "8",
            "--max-gps-hdop",
            "2.0",
            "--max-gps-h-acc-m",
            "1.5",
            "--min-board-voltage-v",
            "5.5",
            "--suppress-non-guided",
            "--guided-custom-mode",
            "4",
            "--include-decisions",
            "--output",
            str(strict_audit_path),
        ]
    )
    assert rc_strict == 0
    _ = capsys.readouterr()

    rc_fail = blackbox.main(
        ["diff", str(live_audit_path), str(strict_audit_path), "--fail-on-diff", "--json"]
    )
    assert rc_fail == 1
    diff_strict = json.loads(capsys.readouterr().out)
    assert diff_strict["identical"] is False
    assert diff_strict["totals_delta"]["clamped_decisions"] == {"before": 3, "after": 5, "delta": 2}
    assert diff_strict["totals_delta"]["passed_decisions"] == {"before": 2, "after": 0, "delta": -2}
    assert "board_voltage_low" in diff_strict["added_reasons"]
    assert diff_strict["decision_comparison"]["first_divergence"]["index"] == 0
    assert "board_voltage_low" in diff_strict["decision_comparison"]["first_divergence"]["after"]["reasons"]

    # Without --fail-on-diff, exit code is 0 even when identical is False.
    rc_nofail = blackbox.main(["diff", str(live_audit_path), str(strict_audit_path), "--json"])
    assert rc_nofail == 0
    _ = capsys.readouterr()


def test_evaluate_explicit_step_schedule_and_sample_hz_probe_and_signed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = bytes(range(10, 42))
    signing = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=20_000)
    capture_path, _, _ = _run_live_synthetic_session(tmp_path, signing=signing)

    # Explicit step-list schedule JSON
    steps_path = tmp_path / "steps.json"
    steps_path.write_text(
        json.dumps(
            [
                {"t_s": 0.55, "yaw": 0.0, "forward": 0.4, "climb": 0.0},
                {"t_s": 1.05, "yaw": -0.2, "forward": 0.5, "climb": 0.0},
                {"t_s": 2.05, "yaw": 0.0, "forward": -0.3, "climb": 0.1},
            ]
        ),
        encoding="utf-8",
    )
    rc = blackbox.main(
        [
            "evaluate",
            str(capture_path),
            "--schedule",
            str(steps_path),
            "--signing-key-hex",
            key.hex(),
            "--min-gps-satellites",
            "8",
            "--max-gps-h-acc-m",
            "1.5",
            "--include-decisions",
            "--json",
        ]
    )
    assert rc == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["total_decisions"] == 3
    assert audit["passed_decisions"] == 1
    assert audit["clamped_decisions"] == 2
    assert audit["reason_counts"] == {"gps_h_acc_high": 1, "gps_satellites_low": 1}

    # --sample-hz + negative probe command (--probe-forward -0.5)
    rc_grid = blackbox.main(
        [
            "evaluate",
            str(capture_path),
            "--signing-key-hex",
            key.hex(),
            "--sample-hz",
            "2.0",
            "--probe-yaw",
            "-0.25",
            "--probe-forward",
            "-0.5",
            "--probe-climb",
            "0.0",
            "--min-gps-satellites",
            "8",
            "--include-decisions",
            "--json",
        ]
    )
    assert rc_grid == 0
    grid_audit = json.loads(capsys.readouterr().out)
    # Inbound frames span [0.5, 2.5] -> 2.0 Hz gives 5 steps (0.5, 1.0, 1.5, 2.0, 2.5)
    assert grid_audit["total_decisions"] == 5
    assert grid_audit["decisions"][0]["raw_command"] == {"climb": 0.0, "forward": -0.5, "yaw": -0.25}
    assert grid_audit["reason_counts"]["gps_satellites_low"] >= 1


def test_evaluate_additional_health_and_escalation_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0, "in", bridge.encode_local_position_ned(seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)
        ),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_attitude(seq=3, time_boot_ms=0, roll=math.radians(35.0), pitch=0.0, yaw=0.0),
        ),
        bridge.CapturedFrame(
            0.0, "in", bridge.encode_vibration(seq=4, time_usec=0, vibration_x=45.0, vibration_y=5.0, vibration_z=5.0)
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_sys_status(seq=5, voltage_battery=10500, battery_remaining=15),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_battery_status(
                seq=6,
                id=0,
                battery_remaining=15,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_LOW,
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_ekf_status_report(
                seq=7,
                flags=bridge.EKF_ATTITUDE | bridge.EKF_CONST_POS_MODE,
                pos_horiz_variance=1.2,
            ),
        ),
        bridge.CapturedFrame(
            0.0, "in", bridge.encode_fence_status(seq=8, breach_status=1, breach_count=1, breach_type=3)
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_distance_sensor(
                seq=9,
                current_distance=80,
                min_distance=20,
                max_distance=1000,
                orientation=bridge.MAV_SENSOR_ROTATION_PITCH_270,
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_distance_sensor(
                seq=10,
                current_distance=120,
                min_distance=20,
                max_distance=1000,
                orientation=bridge.MAV_SENSOR_ROTATION_NONE,
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_gps_raw_int(seq=11, fix_type=1, lat=0, lon=0, satellites_visible=2),
        ),
        # Second sample at t=1.5s to exercise retry escalation and --max-decision-log ring truncation.
        bridge.CapturedFrame(1.5, "in", bridge.encode_heartbeat(seq=12, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            1.5, "in", bridge.encode_local_position_ned(seq=13, time_boot_ms=1500, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)
        ),
        bridge.CapturedFrame(1.5, "in", bridge.encode_altitude(seq=14, time_usec=1_500_000, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(
            1.5,
            "in",
            bridge.encode_gps_raw_int(seq=15, fix_type=1, lat=0, lon=0, satellites_visible=2),
        ),
    ]
    cap_path = _write_capture(tmp_path / "health.json", frames)

    # All non-escalating health gates hit simultaneously via CLI `evaluate` (including --min-battery-voltage-v)
    rc = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "1.0",
            "--probe-forward",
            "0.5",
            "--probe-climb",
            "-0.5",
            "--min-battery-voltage-v",
            "11.5",
            "--max-tilt-deg",
            "25.0",
            "--max-vibration-mps2",
            "30.0",
            "--require-battery-ok",
            "--min-battery-remaining-pct",
            "20",
            "--require-ekf-healthy",
            "--max-ekf-variance",
            "0.8",
            "--suppress-on-fence-breach",
            "--include-decisions",
            "--json",
        ]
    )
    assert rc == 0
    audit = json.loads(capsys.readouterr().out)
    reasons = set(audit["reason_counts"].keys())
    assert {
        "battery_low",
        "excessive_tilt",
        "excessive_vibration",
        "battery_status_unhealthy",
        "battery_remaining_low",
        "ekf_unhealthy",
        "ekf_variance_exceeded",
        "autopilot_fence_breach",
    }.issubset(reasons)

    # Escalate on GPS loss with retry interval, max attempts, --land-custom-mode, and --max-decision-log truncation via CLI!
    rc_gps_esc = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "2.0",
            "--require-gps-3d-fix",
            "--escalate-on-gps-loss",
            "--escalation-retry-interval-s",
            "0.5",
            "--escalation-max-attempts",
            "3",
            "--land-custom-mode",
            "9",
            "--max-decision-log",
            "2",
            "--include-decisions",
            "--json",
        ]
    )
    assert rc_gps_esc == 0
    gps_esc_audit = json.loads(capsys.readouterr().out)
    assert gps_esc_audit["escalation"]["land_requested"] is True
    assert gps_esc_audit["escalation"]["escalation_attempts"] >= 2
    assert "gps_loss_land_requested" in gps_esc_audit["reason_counts"]
    assert gps_esc_audit["total_decisions"] == 4
    assert gps_esc_audit["retained_decisions"] == 2
    assert gps_esc_audit["dropped_decisions"] == 2
    assert len(gps_esc_audit["decisions"]) == 2
    # Round-trip truncated audit through diff_audits() cleanly (self-diff identical, diff vs untruncated detects retained/dropped deltas!)
    assert blackbox.diff_audits(gps_esc_audit, gps_esc_audit)["identical"] is True
    rc_gps_untrunc = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "2.0",
            "--require-gps-3d-fix",
            "--escalate-on-gps-loss",
            "--escalation-retry-interval-s",
            "0.5",
            "--escalation-max-attempts",
            "3",
            "--land-custom-mode",
            "9",
            "--include-decisions",
            "--json",
        ]
    )
    assert rc_gps_untrunc == 0
    gps_untrunc_audit = json.loads(capsys.readouterr().out)
    trunc_diff = blackbox.diff_audits(gps_untrunc_audit, gps_esc_audit)
    assert trunc_diff["identical"] is False
    assert trunc_diff["totals_delta"]["retained_decisions"]["delta"] == -2
    assert trunc_diff["totals_delta"]["dropped_decisions"]["delta"] == 2
    trunc_txt = blackbox._format_diff_text(trunc_diff)
    assert "retained=-2" in trunc_txt
    assert "dropped=+2" in trunc_txt
    eval_txt = blackbox._format_evaluate_text(gps_esc_audit)
    assert "dropped=2" in eval_txt
    assert "gps_loss_land_requested=" in eval_txt

    # Escalate on EKF unhealthy latches LAND via CLI
    rc_ekf = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "1.0",
            "--require-ekf-healthy",
            "--escalate-on-ekf-unhealthy",
            "--json",
        ]
    )
    assert rc_ekf == 0
    esc_audit = json.loads(capsys.readouterr().out)
    assert esc_audit["escalation"]["land_requested"] is True
    assert esc_audit["escalation"]["escalation_attempts"] == 1
    assert "ekf_unhealthy_land_requested" in esc_audit["reason_counts"]

    # Obstacle proximity & ground clearance clamping via CLI
    rc_prox = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "1.0",
            "--probe-forward",
            "0.5",
            "--probe-climb",
            "-0.5",
            "--min-obstacle-distance-m",
            "2.0",
            "--min-ground-clearance-m",
            "1.5",
            "--json",
        ]
    )
    assert rc_prox == 0
    prox_audit = json.loads(capsys.readouterr().out)
    assert "obstacle_proximity" in prox_audit["reason_counts"]
    assert "ground_clearance_floor" in prox_audit["reason_counts"]


def test_evaluate_mission_rtl_probe_schedule_and_python_polygon_envelope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0, "in", bridge.encode_local_position_ned(seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)
        ),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(1.0, "in", bridge.encode_heartbeat(seq=3, custom_mode=6, base_mode=0x89)),
        bridge.CapturedFrame(
            1.0, "in", bridge.encode_local_position_ned(seq=4, time_boot_ms=1000, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)
        ),
        bridge.CapturedFrame(1.0, "in", bridge.encode_altitude(seq=5, time_usec=1_000_000, altitude_relative=5.0, compid=190)),
    ]
    cap_path = _write_capture(tmp_path / "rtl_cap.json", frames)

    # Probe mode with --probe-request-return-home triggers RTL escalation and confirms on mode 6!
    rc_rtl = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "1.0",
            "--probe-request-return-home",
            "--escalate-return-home",
            "--escalate-action",
            "rtl",
            "--rtl-custom-mode",
            "6",
            "--json",
        ]
    )
    assert rc_rtl == 0
    rtl_audit = json.loads(capsys.readouterr().out)
    assert rtl_audit["escalation"]["rtl_requested"] is True
    assert rtl_audit["escalation"]["escalation_attempts"] == 1
    assert rtl_audit["escalation"]["escalation_confirmed"] is True

    # Explicit 5-key step-list schedule with request_return_home=True + --escalate-action land
    sched_rtl = tmp_path / "sched_rtl.json"
    sched_rtl.write_text(
        json.dumps(
            [
                {"t_s": 0.0, "yaw": 0.0, "forward": 0.4, "climb": 0.0, "request_return_home": False},
                {"t_s": 0.5, "yaw": 0.0, "forward": 0.4, "climb": 0.0, "request_return_home": True},
            ]
        ),
        encoding="utf-8",
    )
    rc_land = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--schedule",
            str(sched_rtl),
            "--escalate-return-home",
            "--escalate-action",
            "land",
            "--json",
        ]
    )
    assert rc_land == 0
    land_audit = json.loads(capsys.readouterr().out)
    assert land_audit["escalation"]["land_requested"] is True
    assert land_audit["escalation"]["escalation_attempts"] == 1

    # Non-bool request_return_home in schedule and --probe-request-return-home with --schedule rejected (exit 2).
    bad_sched = tmp_path / "bad_rtl_sched.json"
    bad_sched.write_text(
        json.dumps([{"t_s": 0.0, "yaw": 0.0, "forward": 0.0, "climb": 0.0, "request_return_home": 1}]),
        encoding="utf-8",
    )
    assert blackbox.main(["evaluate", str(cap_path), "--schedule", str(bad_sched)]) == 2
    assert (
        blackbox.main(
            ["evaluate", str(cap_path), "--schedule", str(sched_rtl), "--probe-request-return-home"]
        )
        == 2
    )
    _ = capsys.readouterr()

    # Python API envelope=SafetyEnvelope(...) supports inclusion & exclusion polygon geofences!
    poly_env = sup.SafetyEnvelope(
        max_radius_m=100.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        polygon_en=((-40.0, -40.0), (40.0, -40.0), (40.0, 40.0), (-40.0, 40.0)),
        exclusion_polygons_en=(((-5.0, 0.2), (5.0, 0.2), (5.0, 10.0), (-5.0, 10.0)),),
    )
    poly_audit = blackbox.evaluate_capture(
        cap_path,
        sample_hz=1.0,
        probe_forward=0.5,
        envelope=poly_env,
        hover_speed_mps=2.0,
    )
    assert "geofence_exclusion" in poly_audit["reason_counts"]

    # Combining envelope= with flat radius/altitude/home kwargs fails closed.
    with pytest.raises(blackbox.BlackboxError, match="envelope"):
        blackbox.evaluate_capture(cap_path, envelope=poly_env, max_radius_m=50.0)


def test_diff_exact_identity_antisymmetry_float_tol_and_presence_mismatch() -> None:
    def _make_audit(
        decisions: list[dict[str, Any]] | None,
        *,
        clamped: int,
        passed: int,
        kill_latched_n: int = 0,
        reason_counts: dict[str, int],
        rtl: bool = False,
        land: bool = False,
        attempts: int = 0,
    ) -> dict[str, Any]:
        total = clamped + passed
        retained = len(decisions) if decisions is not None else total
        d: dict[str, Any] = {
            "schema": sup.SAFETY_AUDIT_SCHEMA,
            "synthetic": True,
            "flight_ready": False,
            "record_decisions": True,
            "max_decision_log": 10000,
            "total_decisions": total,
            "retained_decisions": retained,
            "dropped_decisions": total - retained,
            "clamped_decisions": clamped,
            "passed_decisions": passed,
            "kill_latched_decisions": kill_latched_n,
            "reason_counts": dict(reason_counts),
            "escalation": {
                "kill_latched": kill_latched_n > 0,
                "kill_cause": "telemetry_stale" if kill_latched_n > 0 else None,
                "rtl_requested": rtl,
                "land_requested": land,
                "escalation_attempts": attempts,
                "escalation_confirmed": False,
                "escalation_exhausted": attempts >= 1,
                "escalation_last_ack_result": None,
            },
        }
        if decisions is not None:
            d["decisions"] = decisions
        return d

    def _dec(
        seq: int,
        *,
        clamped: bool = False,
        kill_latched: bool = False,
        reasons: list[str] | None = None,
        fwd: float = 0.4,
    ) -> dict[str, Any]:
        return {
            "seq": seq,
            "timestamp_s": float(seq),
            "pose_en_m": {"east_m": 0.0, "north_m": 0.0, "heading_deg": 0.0},
            "altitude_m": 5.0,
            "raw_command": {"yaw": 0.0, "forward": 0.4, "climb": 0.0},
            "safe_command": {"yaw": 0.0, "forward": fwd, "climb": 0.0},
            "clamped": clamped,
            "kill_latched": kill_latched,
            "reasons": list(reasons or []),
        }

    audit_a = _make_audit(
        [
            _dec(1, clamped=False, fwd=0.4),
            _dec(2, clamped=True, reasons=["gps_satellites_low"], fwd=0.0),
        ],
        clamped=1,
        passed=1,
        reason_counts={"gps_satellites_low": 1},
        rtl=False,
        attempts=0,
    )
    audit_b = _make_audit(
        [
            _dec(1, clamped=False, fwd=0.4 + 5e-7),
            _dec(2, clamped=True, reasons=["board_voltage_low"], fwd=0.0),
            _dec(3, clamped=True, reasons=["board_voltage_low"], fwd=0.0),
        ],
        clamped=2,
        passed=1,
        reason_counts={"board_voltage_low": 2},
        rtl=True,
        attempts=1,
    )

    # Exact identity
    id_diff = blackbox.diff_audits(audit_a, audit_a)
    assert id_diff["identical"] is True
    assert all(v["delta"] == 0 for v in id_diff["totals_delta"].values())
    assert id_diff["added_reasons"] == []
    assert id_diff["removed_reasons"] == []
    assert id_diff["escalation_changes"] == {}
    assert id_diff["decision_comparison"]["divergent_steps"] == 0

    # Antisymmetry: diff(A, B) vs diff(B, A)
    ab = blackbox.diff_audits(audit_a, audit_b, float_tol=1e-6)
    ba = blackbox.diff_audits(audit_b, audit_a, float_tol=1e-6)
    assert ab["identical"] is False
    assert ba["identical"] is False
    for k in ab["totals_delta"]:
        assert ab["totals_delta"][k]["before"] == ba["totals_delta"][k]["after"]
        assert ab["totals_delta"][k]["after"] == ba["totals_delta"][k]["before"]
        assert ab["totals_delta"][k]["delta"] == -ba["totals_delta"][k]["delta"]
    assert ab["added_reasons"] == ba["removed_reasons"] == ["board_voltage_low"]
    assert ab["removed_reasons"] == ba["added_reasons"] == ["gps_satellites_low"]
    for r in ab["reason_count_deltas"]:
        assert ab["reason_count_deltas"][r]["delta"] == -ba["reason_count_deltas"][r]["delta"]
        assert ab["reason_count_deltas"][r]["before"] == ba["reason_count_deltas"][r]["after"]
    for ek in ab["escalation_changes"]:
        assert ab["escalation_changes"][ek]["before"] == ba["escalation_changes"][ek]["after"]
        assert ab["escalation_changes"][ek]["after"] == ba["escalation_changes"][ek]["before"]
    dc_ab = ab["decision_comparison"]
    dc_ba = ba["decision_comparison"]
    assert dc_ab["before_count"] == dc_ba["after_count"] == 2
    assert dc_ab["after_count"] == dc_ba["before_count"] == 3
    assert dc_ab["compared_steps"] == dc_ba["compared_steps"] == 2
    assert dc_ab["matching_steps"] == dc_ba["matching_steps"] == 1  # step 0 within 1e-6!
    assert dc_ab["divergent_steps"] == dc_ba["divergent_steps"] == 2  # step 1 mismatch + step 2 extra
    assert dc_ab["first_divergence"]["index"] == dc_ba["first_divergence"]["index"] == 1
    assert dc_ab["first_divergence"]["before"] == dc_ba["first_divergence"]["after"]
    assert dc_ab["first_divergence"]["after"] == dc_ba["first_divergence"]["before"]
    assert len(dc_ab["divergences"]) == 2
    assert dc_ab["divergences"][1]["before"] is None
    assert dc_ba["divergences"][1]["after"] is None

    # Tighter float_tol flips step 0 (5e-7 > 1e-7) into divergence!
    ab_tight = blackbox.diff_audits(audit_a, audit_b, float_tol=1e-7, max_divergences=1)
    assert ab_tight["decision_comparison"]["first_divergence"]["index"] == 0
    assert ab_tight["decision_comparison"]["divergent_steps"] == 3
    assert len(ab_tight["decision_comparison"]["divergences"]) == 1
    assert ab_tight["decision_comparison"]["divergences_truncated"] is True

    # Neither has decisions -> identical when aggregates match
    no_dec_a = _make_audit(None, clamped=1, passed=1, reason_counts={"gps_satellites_low": 1})
    no_dec_b = _make_audit(None, clamped=1, passed=1, reason_counts={"gps_satellites_low": 1})
    nd = blackbox.diff_audits(no_dec_a, no_dec_b)
    assert nd["identical"] is True
    assert nd["decision_comparison"]["status"] == "neither_present"

    # Presence mismatch (one has decisions, one doesn't) -> not identical, symmetric
    pm1 = blackbox.diff_audits(audit_a, no_dec_a)
    pm2 = blackbox.diff_audits(no_dec_a, audit_a)
    assert pm1["identical"] is False
    assert pm2["identical"] is False
    assert pm1["decision_comparison"]["status"] == "presence_mismatch"
    assert pm2["decision_comparison"]["status"] == "presence_mismatch"
    assert pm1["decision_comparison"]["before_count"] == 2
    assert pm1["decision_comparison"]["after_count"] is None
    assert pm2["decision_comparison"]["before_count"] is None
    assert pm2["decision_comparison"]["after_count"] == 2
    pm_txt = blackbox._format_diff_text(pm1)
    assert "before_count=2" in pm_txt
    assert "after_count=None" in pm_txt

    ab_txt = blackbox._format_diff_text(ab)
    assert "board_voltage_low=+2" in ab_txt
    assert "gps_satellites_low=-1" in ab_txt
    assert "first_divergence:" in ab_txt

    # Public diff_audits() normalizes -0.0 in divergence snapshots (both safe_command and timestamp_s).
    neg0_a = _make_audit(
        [
            {
                **_dec(1, clamped=False, fwd=0.4),
                "timestamp_s": -0.0,
                "safe_command": {"yaw": -0.0, "forward": 0.4, "climb": -0.0},
            }
        ],
        clamped=0,
        passed=1,
        reason_counts={},
    )
    neg0_b = _make_audit(
        [
            {
                **_dec(1, clamped=True, reasons=["gps_satellites_low"], fwd=0.0),
                "timestamp_s": 0.0,
                "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0},
            }
        ],
        clamped=1,
        passed=0,
        reason_counts={"gps_satellites_low": 1},
    )
    neg0_diff = blackbox.diff_audits(neg0_a, neg0_b)
    first_before = neg0_diff["decision_comparison"]["first_divergence"]["before"]
    assert first_before["timestamp_s"] == 0.0
    assert math.copysign(1.0, first_before["timestamp_s"]) == 1.0
    assert math.copysign(1.0, first_before["safe_command"]["yaw"]) == 1.0
    assert math.copysign(1.0, first_before["safe_command"]["climb"]) == 1.0

    # record_decisions flag mismatch breaks identity with exact swap antisymmetry.
    rec_on = _make_audit(None, clamped=0, passed=0, reason_counts={})
    rec_off = {**rec_on, "record_decisions": False}
    rd1 = blackbox.diff_audits(rec_on, rec_off)
    rd2 = blackbox.diff_audits(rec_off, rec_on)
    assert rd1["identical"] is False
    assert rd2["identical"] is False
    assert rd1["record_decisions_change"] == {"before": True, "after": False}
    assert rd2["record_decisions_change"] == {"before": False, "after": True}
    assert blackbox.diff_audits(rec_on, rec_on)["record_decisions_change"] is None


# ---- Fail-closed & adversarial security tests ----


def test_adversarial_file_io_and_json_validation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    valid_cap = _write_capture(tmp_path / "valid.json", [])

    # Symlink input rejected
    sym_in = tmp_path / "sym_in.json"
    sym_in.symlink_to(valid_cap)
    assert blackbox.main(["inspect", str(sym_in)]) == 2

    # Symlink parent directory rejected
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    _write_capture(real_dir / "cap.json", [])
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    assert blackbox.main(["inspect", str(sym_dir / "cap.json")]) == 2

    # Directory as file rejected
    assert blackbox.main(["inspect", str(real_dir)]) == 2

    # FIFO rejected without hanging!
    fifo_path = tmp_path / "pipe.json"
    os.mkfifo(fifo_path)
    assert stat.S_ISFIFO(os.lstat(fifo_path).st_mode)
    assert blackbox.main(["inspect", str(fifo_path)]) == 2

    # Symlink --output rejected
    sym_out = tmp_path / "sym_out.json"
    sym_out.symlink_to(tmp_path / "target.json")
    assert blackbox.main(["strip", str(valid_cap), "--output", str(sym_out)]) == 2
    assert not (tmp_path / "target.json").exists()

    # Symlink parent on --output rejected
    assert blackbox.main(["strip", str(valid_cap), "--output", str(sym_dir / "out.json")]) == 2

    # Invalid UTF-8 rejected
    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    assert blackbox.main(["inspect", str(bad_utf8)]) == 2

    # Duplicate JSON keys, NaN, Infinity, 1e400 overflow rejected
    for name, raw in (
        ("dup.json", '{"schema": "follow-me-mavlink-capture/1", "schema": "follow-me-mavlink-capture/1"}'),
        ("nan.json", '{"schema": "follow-me-mavlink-capture/1", "x": NaN}'),
        ("inf.json", '{"schema": "follow-me-mavlink-capture/1", "x": Infinity}'),
        ("overflow.json", '{"schema": "follow-me-mavlink-capture/1", "x": 1e400}'),
    ):
        p = tmp_path / name
        p.write_text(raw, encoding="utf-8")
        assert blackbox.main(["inspect", str(p)]) == 2

    _ = capsys.readouterr()


def test_adversarial_cli_flag_and_schedule_rejections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cap_path = _write_capture(
        tmp_path / "cap.json",
        [bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0))],
    )
    sched_ok = tmp_path / "sched_ok.json"
    sched_ok.write_text(json.dumps([{"t_s": 0.0, "yaw": 0.0, "forward": 0.0, "climb": 0.0}]), encoding="utf-8")

    # Mutually exclusive schedule + sample-hz/probe flags
    assert blackbox.main(["evaluate", str(cap_path), "--schedule", str(sched_ok), "--sample-hz", "1.0"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--schedule", str(sched_ok), "--probe-forward", "0.2"]) == 2

    # Invalid gate combinations
    assert blackbox.main(["evaluate", str(cap_path), "--suppress-non-guided"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--escalate-on-gps-loss"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--escalate-on-ekf-unhealthy"]) == 2
    assert blackbox.main(["inspect", str(cap_path), "--signing-accept-unsigned"]) == 2
    assert blackbox.main(["inspect", str(cap_path), "--signing-key-hex", "abcd"]) == 2
    assert blackbox.main(["inspect", str(cap_path), "--signing-key-hex", "00" * 32]) == 2

    # Out-of-range sample-hz and probes
    assert blackbox.main(["evaluate", str(cap_path), "--sample-hz", "0.05"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--sample-hz", "51.0"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--probe-forward", "1.5"]) == 2
    assert blackbox.main(["evaluate", str(cap_path), "--probe-yaw", "nan"]) == 2

    # Grid exceeding 100,000 steps cap
    long_cap = _write_capture(
        tmp_path / "long.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0)),
            bridge.CapturedFrame(5000.0, "in", bridge.encode_heartbeat(seq=1)),
        ],
    )
    assert blackbox.main(["evaluate", str(long_cap), "--sample-hz", "50.0"]) == 2

    # Adversarial schedules: empty, non-monotonic, null timestamp, null command, huge int, bad range
    bad_schedules = [
        [],
        [{"t_s": 1.0, "yaw": 0.0, "forward": 0.0, "climb": 0.0}, {"t_s": 0.5, "yaw": 0.0, "forward": 0.0, "climb": 0.0}],
        [{"t_s": -0.1, "yaw": 0.0, "forward": 0.0, "climb": 0.0}],
        [{"t_s": 0.0, "yaw": 0.0, "forward": 2.0, "climb": 0.0}],
        [{"t_s": 0.0, "yaw": 0.0, "forward": 10**400, "climb": 0.0}],
        [{"t_s": True, "yaw": 0.0, "forward": 0.0, "climb": 0.0}],
    ]
    for idx, payload in enumerate(bad_schedules):
        p = tmp_path / f"bad_sched_{idx}.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        assert blackbox.main(["evaluate", str(cap_path), "--schedule", str(p)]) == 2

    # Audit schedule with null timestamp_s or null raw_command component rejected
    base_audit = sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)
    bad_audit_null_t = dict(base_audit)
    bad_audit_null_t["total_decisions"] = 1
    bad_audit_null_t["retained_decisions"] = 1
    bad_audit_null_t["passed_decisions"] = 1
    bad_audit_null_t["decisions"] = [
        {
            "seq": 1,
            "timestamp_s": None,
            "pose_en_m": {"east_m": 0.0, "north_m": 0.0, "heading_deg": 0.0},
            "altitude_m": 5.0,
            "raw_command": {"yaw": 0.0, "forward": 0.2, "climb": 0.0},
            "safe_command": {"yaw": 0.0, "forward": 0.2, "climb": 0.0},
            "clamped": False,
            "kill_latched": False,
            "reasons": [],
        }
    ]
    p_null_t = tmp_path / "null_t_audit.json"
    p_null_t.write_text(json.dumps(bad_audit_null_t), encoding="utf-8")
    assert blackbox.main(["evaluate", str(cap_path), "--schedule", str(p_null_t)]) == 2

    _ = capsys.readouterr()


def test_adversarial_audit_diff_rejections(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)
    good_path = tmp_path / "good.json"
    good_path.write_text(json.dumps(good), encoding="utf-8")

    # Wrong schema, flight_ready=True, bool-as-int, inconsistent totals, forbidden geo key
    bad_variants: list[dict[str, Any]] = [
        {**good, "schema": "wrong/1"},
        {**good, "flight_ready": True},
        {**good, "total_decisions": True},
        {**good, "total_decisions": 2, "clamped_decisions": 0, "passed_decisions": 0},
        {**good, "reason_counts": {"ok": True}},
        {**good, "reason_counts": {"lat": 1}},
        {**good, "escalation": {**good["escalation"], "escalation_attempts": True}},
    ]
    for idx, bad in enumerate(bad_variants):
        p = tmp_path / f"bad_audit_{idx}.json"
        p.write_text(json.dumps(bad), encoding="utf-8")
        assert blackbox.main(["diff", str(good_path), str(p)]) == 2

    assert blackbox.main(["diff", str(good_path), str(good_path), "--float-tol", "-1e-6"]) == 2
    assert blackbox.main(["diff", str(good_path), str(good_path), "--max-divergences", "0"]) == 2
    _ = capsys.readouterr()


def test_subprocess_cli_end_to_end_exit_codes_and_help(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root / "src")

    def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "follow_me.blackbox", *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    r_help = run_cli("--help")
    assert r_help.returncode == 0
    for sub in ("inspect", "strip", "evaluate", "diff"):
        assert sub in r_help.stdout
        r_sub_help = run_cli(sub, "--help")
        assert r_sub_help.returncode == 0, f"{sub} --help failed: {r_sub_help.stderr}"
        assert "usage:" in r_sub_help.stdout.lower()
        assert "default:" in r_sub_help.stdout.lower() or sub == "strip"
    assert "GPS_RAW_INT" in run_cli("strip", "--help").stdout

    capture_path, live_audit_path, _ = _run_live_synthetic_session(tmp_path)

    r_insp = run_cli("inspect", str(capture_path), "--json")
    assert r_insp.returncode == 0, r_insp.stderr
    insp_data = json.loads(r_insp.stdout)
    assert insp_data["schema"] == "follow-me-mavlink-inspect/1"
    assert insp_data["flight_ready"] is False
    assert str(tmp_path) not in r_insp.stdout

    stripped_path = tmp_path / "stripped.json"
    r_strip = run_cli("strip", str(capture_path), "--output", str(stripped_path), "--json")
    assert r_strip.returncode == 0, r_strip.stderr
    strip_data = json.loads(r_strip.stdout)
    assert strip_data["contains_global_position_frames"] is False
    assert strip_data["stripped_frames"] > 0

    replay_path = tmp_path / "replay.json"
    r_eval = run_cli(
        "evaluate",
        str(capture_path),
        "--schedule",
        str(live_audit_path),
        "--max-radius-m",
        "200",
        "--min-altitude-m",
        "0.5",
        "--max-altitude-m",
        "60",
        "--hover-speed-mps",
        "1.0",
        "--require-gps-3d-fix",
        "--min-gps-satellites",
        "8",
        "--max-gps-hdop",
        "2.0",
        "--max-gps-h-acc-m",
        "1.5",
        "--min-board-voltage-v",
        "4.5",
        "--suppress-non-guided",
        "--guided-custom-mode",
        "4",
        "--include-decisions",
        "--output",
        str(replay_path),
    )
    assert r_eval.returncode == 0, r_eval.stderr

    r_diff_ok = run_cli("diff", str(live_audit_path), str(replay_path), "--fail-on-diff", "--json")
    assert r_diff_ok.returncode == 0, r_diff_ok.stderr
    assert json.loads(r_diff_ok.stdout)["identical"] is True

    strict_path = tmp_path / "strict.json"
    r_eval_strict = run_cli(
        "evaluate",
        str(capture_path),
        "--schedule",
        str(live_audit_path),
        "--hover-speed-mps",
        "1.0",
        "--min-board-voltage-v",
        "5.5",
        "--include-decisions",
        "--output",
        str(strict_path),
    )
    assert r_eval_strict.returncode == 0, r_eval_strict.stderr

    r_diff_fail = run_cli("diff", str(live_audit_path), str(strict_path), "--fail-on-diff", "--json")
    assert r_diff_fail.returncode == 1
    assert json.loads(r_diff_fail.stdout)["identical"] is False
    assert "Traceback" not in r_diff_fail.stderr

    r_usage = run_cli("evaluate", str(capture_path), "--suppress-non-guided")
    assert r_usage.returncode == 2
    assert "Traceback" not in r_usage.stderr


def test_inspect_all_39_known_msgids_and_guided_custom_mode(tmp_path: Path) -> None:
    """Verify wire_summary recognizes all 39 known MAVLink 2 bridge message IDs."""
    seq = 0

    def nxt() -> int:
        nonlocal seq
        v = seq
        seq = (seq + 1) % 256
        return v

    caps = (
        bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
        | bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
    )
    fsw = (4 << 24) | (6 << 16) | (3 << 8) | bridge.FIRMWARE_VERSION_TYPE_OFFICIAL
    frames = [
        bridge.CapturedFrame(0.00, "in", bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x81)),
        bridge.CapturedFrame(0.01, "in", bridge.encode_sys_status(seq=nxt(), voltage_battery=12200, battery_remaining=90)),
        bridge.CapturedFrame(0.015, "in", bridge.encode_system_time(seq=nxt(), time_unix_usec=1700000000000000, time_boot_ms=1000)),
        bridge.CapturedFrame(0.02, "out", bridge.encode_param_request_read(seq=0, param_id="ARMING_CHECK")),
        bridge.CapturedFrame(0.03, "in", bridge.encode_param_value(seq=nxt(), param_id="ARMING_CHECK", param_value=1.0)),
        bridge.CapturedFrame(0.04, "in", bridge.encode_gps_raw_int(seq=nxt(), fix_type=3, lat=1, lon=2, satellites_visible=12)),
        bridge.CapturedFrame(0.042, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=42, zacc=-1000)),
        bridge.CapturedFrame(0.043, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=43, zacc=-1100)),
        bridge.CapturedFrame(0.045, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=45, press_abs=1013.25)),
        bridge.CapturedFrame(0.046, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=46, press_abs=1012.75)),
        bridge.CapturedFrame(0.05, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=50)),
        bridge.CapturedFrame(0.055, "in", bridge.encode_attitude_quaternion(seq=nxt(), time_boot_ms=55, q1=1.0, q2=0.0, q3=0.0, q4=0.0)),
        bridge.CapturedFrame(0.06, "in", bridge.encode_local_position_ned(seq=nxt(), time_boot_ms=60, x=0.0, y=0.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.07, "in", bridge.encode_global_position_int(seq=nxt(), lat=1, lon=2)),
        bridge.CapturedFrame(0.075, "in", bridge.encode_servo_output_raw(seq=nxt(), time_usec=75000, port=0, servos=(1500, 1620, 1510, 1490))),
        bridge.CapturedFrame(0.076, "in", bridge.encode_mission_current(seq=nxt(), mission_seq=0, total=1)),
        bridge.CapturedFrame(0.078, "in", bridge.encode_nav_controller_output(seq=nxt(), xtrack_error=-1.25, wp_dist=10)),
        bridge.CapturedFrame(0.08, "in", bridge.encode_rc_channels(seq=nxt(), time_boot_ms=80, channels=[1500] * 8)),
        bridge.CapturedFrame(0.09, "in", bridge.encode_vfr_hud(seq=nxt(), airspeed=1.0, groundspeed=1.5)),
        bridge.CapturedFrame(0.10, "out", bridge.encode_command_long(seq=1, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)),
        bridge.CapturedFrame(0.11, "in", bridge.encode_command_ack(seq=nxt(), command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, result=0)),
        bridge.CapturedFrame(0.115, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=115, thrust=0.5)),
        bridge.CapturedFrame(
            0.12,
            "out",
            bridge.encode_message(
                bridge.MSG_SET_POSITION_TARGET_LOCAL_NED,
                (120, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, bridge.TYPE_MASK_VELOCITY_YAW_RATE, 1, 1, bridge.MAV_FRAME_BODY_NED),
                seq=2,
            ),
        ),
        bridge.CapturedFrame(0.125, "in", bridge.encode_position_target_local_ned(seq=nxt(), time_boot_ms=125, vx=1.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.13, "in", bridge.encode_power_status(seq=nxt(), vcc=5000)),
        bridge.CapturedFrame(0.14, "in", bridge.encode_distance_sensor(seq=nxt(), current_distance=300)),
        bridge.CapturedFrame(0.15, "in", bridge.encode_altitude(seq=nxt(), time_usec=150_000, altitude_relative=3.0, compid=190)),
        bridge.CapturedFrame(0.16, "in", bridge.encode_battery_status(seq=nxt(), id=0, battery_remaining=88)),
        bridge.CapturedFrame(0.165, "in", bridge.encode_autopilot_version(seq=nxt(), capabilities=caps, flight_sw_version=fsw, flight_custom_version=b"92b0cd78", uid=0xDEADBEEF, uid2=b"\xBB" * 18)),
        bridge.CapturedFrame(0.17, "in", bridge.encode_fence_status(seq=nxt(), breach_status=0)),
        bridge.CapturedFrame(0.175, "in", bridge.encode_ahrs(seq=nxt(), error_rp=0.02, error_yaw=0.01)),
        bridge.CapturedFrame(0.18, "in", bridge.encode_ekf_status_report(seq=nxt(), flags=bridge.EKF_ATTITUDE | bridge.EKF_VELOCITY_HORIZ | bridge.EKF_POS_HORIZ_ABS)),
        bridge.CapturedFrame(0.19, "in", bridge.encode_vibration(seq=nxt(), vibration_x=1.0)),
        bridge.CapturedFrame(0.20, "in", bridge.encode_home_position(seq=nxt(), latitude=1, longitude=2)),
        bridge.CapturedFrame(0.21, "in", bridge.encode_extended_sys_state(seq=nxt(), landed_state=2)),
        bridge.CapturedFrame(0.22, "in", bridge.encode_statustext(seq=nxt(), severity=6, text="hello")),
        bridge.CapturedFrame(0.23, "out", bridge.encode_setup_signing(seq=3, secret_key=b"\x11" * 32, initial_timestamp=100)),
        bridge.CapturedFrame(0.24, "out", bridge.encode_obstacle_distance(seq=4, distances=(500,) * 72)),
        bridge.CapturedFrame(
            0.25,
            "in",
            bridge.encode_esc_telemetry_1_to_4(
                seq=nxt(),
                temperature=(32, 33, 34, 35),
                voltage=(1680, 1680, 1680, 1680),
                current=(80, 80, 80, 80),
                totalcurrent=(1, 1, 1, 1),
                rpm=(5200, 5000, 5100, 5150),
                count=(1, 1, 1, 1),
            ),
        ),
    ]
    cap_path = _write_capture(tmp_path / "all39.json", frames)
    res_match = blackbox.inspect_capture(cap_path, guided_custom_mode=4)
    assert len(res_match["wire_summary"]["known_msgids"]) == 39
    assert set(res_match["wire_summary"]["known_msgids"].keys()) == set(bridge.MESSAGE_NAMES.values())
    assert res_match["adapter_diagnostics"]["autopilot_state"]["guided_ready"] is True
    assert res_match["autopilot_version"] == {
        "fw_version": "4.6.3",
        "fw_type": bridge.FIRMWARE_VERSION_TYPE_OFFICIAL,
        "flight_custom_version_hex": b"92b0cd78".hex(),
        "capabilities": caps,
    }
    tb = res_match["telemetry_bounds"]
    assert tb["max_servo_raw_us"] == 1620
    assert tb["nav_max_xtrack_error_m"] == pytest.approx(1.25)
    assert tb["system_time_max_rollback_ms"] == 0
    assert tb["system_time_rollback_count"] == 0
    # Privacy: zero uid/uid2/time_unix_usec/lat/lon keys anywhere in inspect report.
    report_json = json.dumps(res_match, allow_nan=False)
    for forbidden in ('"uid"', '"uid2"', '"time_unix_usec"', '"lat"', '"lon"'):
        assert forbidden not in report_json

    res_other = blackbox.inspect_capture(cap_path, guided_custom_mode=6)
    assert res_other["adapter_diagnostics"]["autopilot_state"]["guided_ready"] is False


def test_evaluate_empty_zero_duration_rc_kill_and_human_text_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Empty capture -> single fail-closed telemetry_stale decision
    empty_cap = _write_capture(tmp_path / "empty.json", [])
    audit_empty = blackbox.evaluate_capture(empty_cap, include_decisions=True)
    assert audit_empty["total_decisions"] == 1
    assert audit_empty["kill_latched_decisions"] == 1
    assert audit_empty["reason_counts"] == {"telemetry_stale": 1}

    # RC kill on channel 6 captured in wire replay
    rc_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_local_position_ned(seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_rc_channels(seq=3, time_boot_ms=0, channels=[1500, 1500, 1500, 1500, 1500, 1750])),
    ]
    rc_cap = _write_capture(tmp_path / "rc_kill.json", rc_frames)
    audit_rc = blackbox.evaluate_capture(rc_cap, kill_channel=6, include_decisions=True)
    assert audit_rc["kill_latched_decisions"] == 1
    assert audit_rc["escalation"]["kill_latched"] is True
    assert audit_rc["escalation"]["kill_cause"] == "manual_kill_latched"

    # Human text outputs for strip, evaluate, and diff + directory destination rejection
    out_strip = tmp_path / "clean_rc.json"
    assert blackbox.main(["strip", str(rc_cap), "--output", str(out_strip)]) == 0
    assert "follow-me-mavlink-strip/1" in capsys.readouterr().out

    out_eval = tmp_path / "audit_rc.json"
    assert blackbox.main(["evaluate", str(rc_cap), "--kill-channel", "6", "--output", str(out_eval)]) == 0
    assert "follow-me-safety-audit/1" in capsys.readouterr().out

    assert blackbox.main(["diff", str(out_eval), str(out_eval)]) == 0
    assert "identical=True" in capsys.readouterr().out

    # Directory destination rejected for strip & evaluate
    sub_dir = tmp_path / "a_dir"
    sub_dir.mkdir()
    assert blackbox.main(["strip", str(rc_cap), "--output", str(sub_dir)]) == 2
    assert blackbox.main(["evaluate", str(rc_cap), "--output", str(sub_dir)]) == 2
    _ = capsys.readouterr()


def test_size_caps_and_case_insensitive_geo_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cap_path = _write_capture(
        tmp_path / "cap.json",
        [bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0))],
    )
    audit = sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")
    sched_path = tmp_path / "sched.json"
    sched_path.write_text(
        json.dumps([{"t_s": 0.0, "yaw": 0.0, "forward": 0.0, "climb": 0.0}]), encoding="utf-8"
    )

    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", 32)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.inspect_capture(cap_path)

    monkeypatch.setattr(blackbox, "MAX_AUDIT_BYTES", 32)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.diff_audit_files(audit_path, audit_path)

    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(blackbox, "MAX_SCHEDULE_BYTES", 16)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.evaluate_capture(cap_path, schedule_path=sched_path)

    # Case-insensitive forbidden geo key guard
    for bad_obj in ({"LAT": 1.0}, {"nested": [{"Lon_Deg": -80.0}]}):
        with pytest.raises(blackbox.BlackboxError, match="forbidden geographic key"):
            blackbox._assert_no_forbidden_geo_keys(bad_obj)


# ---- Hardening & edge-case regression tests ----


def test_probe_schedule_overflow_guard_on_huge_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cap_path = _write_capture(
        tmp_path / "huge_t.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0)),
            bridge.CapturedFrame(1e308, "in", bridge.encode_heartbeat(seq=1)),
        ],
    )
    rc = blackbox.main(["evaluate", str(cap_path), "--sample-hz", "10.0"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "Traceback" not in captured.err


def test_deeply_nested_json_rejected_without_recursion_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deep_text = '{"a":' * 1500 + "1" + "}" * 1500
    deep_path = tmp_path / "deep.json"
    deep_path.write_text(deep_text, encoding="utf-8")
    valid_cap = _write_capture(tmp_path / "cap.json", [])
    valid_audit = tmp_path / "audit.json"
    valid_audit.write_text(
        json.dumps(sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)),
        encoding="utf-8",
    )

    for argv in (
        ["inspect", str(deep_path)],
        ["strip", str(deep_path), "--output", str(tmp_path / "out.json")],
        ["evaluate", str(valid_cap), "--schedule", str(deep_path)],
        ["diff", str(valid_audit), str(deep_path)],
    ):
        rc = blackbox.main(argv)
        captured = capsys.readouterr()
        assert rc == 2, f"expected exit 2 for {argv}"
        assert "Traceback" not in captured.err

    # Also test iterative depth guard on in-memory deep Python objects
    nested: dict[str, Any] = {"leaf": 1}
    for _ in range(400):
        nested = {"k": nested}
    with pytest.raises(blackbox.BlackboxError, match="depth"):
        blackbox.assert_no_forbidden_geo_keys(nested)
    with pytest.raises(blackbox.BlackboxError, match="depth"):
        blackbox._strip_forbidden_geo_keys(nested)


def test_output_path_traversal_trailing_slash_and_no_bogus_mkdir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cap_path = _write_capture(tmp_path / "cap.json", [])
    sym = tmp_path / "sym.json"
    sym.symlink_to(tmp_path / "real.json")

    # nonexistent_sub/../sym.json must fail BEFORE creating nonexistent_sub!
    nonexistent_sub = tmp_path / "nonexistent_sub"
    traversal_path = f"{nonexistent_sub}/../sym.json"
    assert blackbox.main(["strip", str(cap_path), "--output", traversal_path]) == 2
    assert not nonexistent_sub.exists()
    assert not (tmp_path / "real.json").exists()

    assert blackbox.main(["evaluate", str(cap_path), "--output", traversal_path]) == 2
    assert not nonexistent_sub.exists()

    # Trailing slash and dot/dotdot destinations rejected cleanly
    for bad_out in (f"{tmp_path}/trailing/", ".", "..", f"{tmp_path}/sub/.", f"{tmp_path}/sub/.."):
        assert blackbox.main(["strip", str(cap_path), "--output", bad_out]) == 2
        assert blackbox.main(["evaluate", str(cap_path), "--output", bad_out]) == 2
    _ = capsys.readouterr()


def _raw_v2_frame(msgid: int, payload: bytes, *, seq: int = 0, sysid: int = 1, compid: int = 1) -> bytes:
    """Build a wire-valid MAVLink 2 frame (with valid CRC_EXTRA) allowing raw IEEE-754 NaN fields."""
    trimmed = payload.rstrip(b"\x00") or b"\x00"
    header = bytes((bridge.MAVLINK_V2_STX, len(trimmed), 0, 0, seq & 0xFF, sysid, compid))
    header += msgid.to_bytes(3, "little")
    crc = bridge.mavlink_crc(header[1:] + trimmed, bridge.CRC_EXTRA[msgid])
    return header + trimmed + bytes((crc & 0xFF, crc >> 8))


def test_inspect_ignores_nan_altitude_and_local_pos_frames(tmp_path: Path) -> None:
    nan_alt = _raw_v2_frame(
        bridge.MSG_ALTITUDE,
        struct.pack("<Q6f", 100, 0.0, 0.0, float("nan"), float("nan"), 0.0, 0.0),
        seq=0,
        compid=190,
    )
    nan_pos = _raw_v2_frame(
        bridge.MSG_LOCAL_POSITION_NED,
        struct.pack("<I6f", 200, float("nan"), 0.0, -4.0, 0.0, 0.0, 0.0),
        seq=1,
    )
    # Only NaN altitude/position frames -> altitude_m must remain None (not fabricated 0.0!)
    only_nan_cap = _write_capture(
        tmp_path / "only_nan.json",
        [
            bridge.CapturedFrame(0.0, "in", nan_alt),
            bridge.CapturedFrame(0.1, "in", nan_pos),
        ],
    )
    res_nan = blackbox.inspect_capture(only_nan_cap)
    assert res_nan["telemetry_bounds"]["altitude_m"] is None

    # NaN ALTITUDE followed by valid 5.0 m LOCAL_POSITION_NED -> exact {min: 5.0, max: 5.0}
    valid_pos = bridge.encode_local_position_ned(
        seq=2,
        time_boot_ms=300,
        x=1.0,
        y=2.0,
        z=-5.0,
        vx=0.0,
        vy=0.0,
        vz=0.0,
    )
    mixed_cap = _write_capture(
        tmp_path / "mixed_alt.json",
        [
            bridge.CapturedFrame(0.0, "in", nan_alt),
            bridge.CapturedFrame(0.1, "in", valid_pos),
        ],
    )
    res_mixed = blackbox.inspect_capture(mixed_cap)
    assert res_mixed["telemetry_bounds"]["altitude_m"] == {
        "min": pytest.approx(5.0),
        "max": pytest.approx(5.0),
    }


def test_wire_summary_walks_v2_zero_length_payload_concat(tmp_path: Path) -> None:
    # MAVLink 2 payload_len == 0 is rejected fail-closed as malformed (aligned with decode_frame).
    v2_len0 = bytes((bridge.MAVLINK_V2_STX, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 0))
    hb = bridge.encode_heartbeat(seq=1)
    cap_path = _write_capture(
        tmp_path / "v2_len0.json",
        [bridge.CapturedFrame(0.0, "in", v2_len0 + hb)],
    )
    res = blackbox.inspect_capture(cap_path)
    ws = res["wire_summary"]
    assert ws["mavlink_v2_packets"] == 0
    assert ws["malformed_packets"] == 1

    # Valid concatenated MAVLink 2 frames (including minimal 1-byte zero-trimmed payload) walk cleanly.
    hb_min = bridge.encode_heartbeat(
        seq=0, custom_mode=0, type=0, autopilot=0, base_mode=0, system_status=0, mavlink_version=0
    )
    cap_ok = _write_capture(
        tmp_path / "v2_concat.json",
        [bridge.CapturedFrame(0.0, "in", hb_min + hb)],
    )
    res_ok = blackbox.inspect_capture(cap_ok)
    ws_ok = res_ok["wire_summary"]
    assert ws_ok["mavlink_v2_packets"] == 2
    assert ws_ok["malformed_packets"] == 0
    assert ws_ok["known_msgids"]["HEARTBEAT"]["count"] == 2


def test_audit_validation_enforces_ring_buffer_and_seq_invariants() -> None:
    base = sup.SafetySupervisor(record_decisions=True, max_decision_log=2).audit_summary(
        include_decisions=True
    )

    def _dec(seq: int, *, clamped: bool = False, kill: bool = False) -> dict[str, Any]:
        return {
            "seq": seq,
            "timestamp_s": float(seq),
            "pose_en_m": {"east_m": 0.0, "north_m": 0.0, "heading_deg": 0.0},
            "altitude_m": 5.0,
            "raw_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0},
            "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0},
            "clamped": clamped,
            "kill_latched": kill,
            "reasons": ["telemetry_stale"] if kill else [],
        }

    bad_audits: list[dict[str, Any]] = [
        # 1. retained_decisions > max_decision_log
        {
            **base,
            "max_decision_log": 1,
            "total_decisions": 2,
            "retained_decisions": 2,
            "dropped_decisions": 0,
            "passed_decisions": 2,
            "decisions": [_dec(1), _dec(2)],
        },
        # 2. dropped_decisions > 0 while retained_decisions < max_decision_log
        {
            **base,
            "max_decision_log": 5,
            "total_decisions": 3,
            "retained_decisions": 2,
            "dropped_decisions": 1,
            "passed_decisions": 3,
            "decisions": [_dec(2), _dec(3)],
        },
        # 3. kill_latched_decisions > clamped_decisions
        {
            **base,
            "total_decisions": 1,
            "retained_decisions": 1,
            "clamped_decisions": 0,
            "passed_decisions": 1,
            "kill_latched_decisions": 1,
            "decisions": [_dec(1)],
        },
        # 4. record_decisions is False with total_decisions > 0
        {
            **base,
            "record_decisions": False,
            "total_decisions": 1,
            "retained_decisions": 1,
            "passed_decisions": 1,
            "decisions": [_dec(1)],
        },
        # 5. Non-increasing decisions[i].seq (duplicate seq)
        {
            **base,
            "total_decisions": 2,
            "retained_decisions": 2,
            "passed_decisions": 2,
            "decisions": [_dec(1), _dec(1)],
        },
        # 6. decisions[i].seq > total_decisions
        {
            **base,
            "total_decisions": 1,
            "retained_decisions": 1,
            "passed_decisions": 1,
            "decisions": [_dec(2)],
        },
    ]
    for bad in bad_audits:
        with pytest.raises(blackbox.BlackboxError):
            blackbox.diff_audits(base, bad)


def test_decision_snapshot_normalizes_negative_zero() -> None:
    snap = blackbox._decision_snapshot(
        {
            "seq": 1,
            "timestamp_s": -0.0,
            "clamped": False,
            "kill_latched": False,
            "reasons": [],
            "safe_command": {"yaw": -0.0, "forward": 0, "climb": None},
        }
    )
    assert math.copysign(1.0, snap["timestamp_s"]) == 1.0
    assert math.copysign(1.0, snap["safe_command"]["yaw"]) == 1.0
    assert isinstance(snap["safe_command"]["forward"], float)
    assert snap["safe_command"]["climb"] is None


def test_forbidden_geo_guard_no_quadratic_memory_and_exact_escaped_path() -> None:
    # Nested forbidden key reports the exact formatted path; control/ANSI bytes are escaped.
    with pytest.raises(blackbox.BlackboxError, match=r"root\.a\[1\]\.lat"):
        blackbox.assert_no_forbidden_geo_keys({"a": [{"ok": 1}, {"lat": 1.0}]})
    with pytest.raises(blackbox.BlackboxError, match=r"root\.lat"):
        blackbox.assert_no_forbidden_geo_keys({"lat": 1.0})
    with pytest.raises(blackbox.BlackboxError, match=r"root\[0\]\.lon"):
        blackbox.assert_no_forbidden_geo_keys([{"lon": -80.0}])
    with pytest.raises(blackbox.BlackboxError) as exc_ansi:
        blackbox.assert_no_forbidden_geo_keys({"bad\x1b[31m\nkey": {"lat": 1.0}})
    assert "\x1b" not in str(exc_ansi.value)
    assert "\n" not in str(exc_ansi.value)
    assert "\\x1b" in str(exc_ansi.value)

    # Leaf primitive at depth MAX_JSON_DEPTH + 1 is rejected; empty container at MAX_JSON_DEPTH passes.
    at_limit_empty: dict[str, Any] = {}
    for _ in range(blackbox.MAX_JSON_DEPTH):
        at_limit_empty = {"k": at_limit_empty}
    blackbox.assert_no_forbidden_geo_keys(at_limit_empty)

    over_limit_leaf: dict[str, Any] = {"leaf": 1}
    for _ in range(blackbox.MAX_JSON_DEPTH):
        over_limit_leaf = {"k": over_limit_leaf}
    with pytest.raises(blackbox.BlackboxError, match="depth"):
        blackbox.assert_no_forbidden_geo_keys(over_limit_leaf)

    # Wide containers under a 100 KB key must use bounded O(N) memory (not O(width * key_len)).
    wide_ints: dict[str, Any] = {"x" * 100_000: [0] * 20_000}
    wide_dicts: dict[str, Any] = {"x" * 100_000: [{} for _ in range(10_000)]}

    was_tracing = tracemalloc.is_tracing()
    for label, payload in (("wide_ints", wide_ints), ("wide_dicts", wide_dicts)):
        if was_tracing:
            tracemalloc.reset_peak()
        else:
            tracemalloc.start()
        try:
            blackbox.assert_no_forbidden_geo_keys(payload)
            _cur, peak = tracemalloc.get_traced_memory()
        finally:
            if not was_tracing:
                tracemalloc.stop()
        assert peak < 10 * 1024 * 1024, f"{label} allocated {peak} bytes"


def test_reject_dotdot_after_existing_regular_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cap_path = _write_capture(tmp_path / "cap.json", [])
    reg = tmp_path / "existing.txt"
    reg.write_text("hi", encoding="utf-8")
    bad_out = f"{reg}/../out.json"

    assert blackbox.main(["strip", str(cap_path), "--output", bad_out]) == 2
    assert not (tmp_path / "out.json").exists()
    assert blackbox.main(["evaluate", str(cap_path), "--output", bad_out]) == 2
    assert not (tmp_path / "out.json").exists()
    _ = capsys.readouterr()


def test_strip_geo_preserves_order_and_neg_zero_and_depth_300_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw_meta = {
        "z_first": [-0.0, {"b": 2, "lat": 10.0, "a": -0.0}, "tail"],
        "LON": 20.0,
        "a_second": {"nested": [1, -0.0, {"latitude": 3.0, "keep": "yes"}]},
    }
    cleaned, removed = blackbox._strip_forbidden_geo_keys(raw_meta)
    assert removed == 3
    assert isinstance(cleaned, dict)
    assert list(cleaned.keys()) == ["z_first", "a_second"]
    z_first = cleaned["z_first"]
    assert isinstance(z_first, list)
    assert z_first[0] == 0.0 and math.copysign(1.0, z_first[0]) == 1.0
    assert isinstance(z_first[1], dict)
    assert list(z_first[1].keys()) == ["b", "a"]
    assert z_first[1]["b"] == 2
    assert z_first[1]["a"] == 0.0 and math.copysign(1.0, z_first[1]["a"]) == 1.0
    assert z_first[2] == "tail"
    a_second = cleaned["a_second"]
    assert isinstance(a_second, dict)
    nested = a_second["nested"]
    assert nested == [1, 0.0, {"keep": "yes"}]
    assert math.copysign(1.0, nested[1]) == 1.0

    # Depth-300 JSON sits between MAX_JSON_DEPTH (256) and Python's ~1000 recursion limit.
    depth300 = '{"a":' * 300 + "1" + "}" * 300
    depth300_path = tmp_path / "depth300.json"
    depth300_path.write_text(depth300, encoding="utf-8")

    # Capture with valid outer schema whose metadata alone has depth 300.
    cap_depth300 = tmp_path / "cap_depth300.json"
    base_cap_json = bridge.dumps_capture_json([])
    cap_depth300.write_text(
        base_cap_json.replace('"metadata": {}', f'"metadata": {depth300}'),
        encoding="utf-8",
    )

    valid_cap = _write_capture(tmp_path / "cap.json", [])
    valid_audit = tmp_path / "audit.json"
    valid_audit.write_text(
        json.dumps(sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=True)),
        encoding="utf-8",
    )

    # Audit JSON with depth-300 nested payload in an extra field.
    audit_depth300 = tmp_path / "audit_depth300.json"
    base_audit_json = valid_audit.read_text(encoding="utf-8")
    audit_depth300.write_text(
        base_audit_json[:-1] + f', "extra": {depth300}}}',
        encoding="utf-8",
    )

    for argv in (
        ["inspect", str(depth300_path)],
        ["inspect", str(cap_depth300)],
        ["strip", str(depth300_path), "--output", str(tmp_path / "out1.json")],
        ["strip", str(cap_depth300), "--output", str(tmp_path / "out2.json")],
        ["evaluate", str(cap_depth300)],
        ["evaluate", str(valid_cap), "--schedule", str(depth300_path)],
        ["diff", str(valid_audit), str(depth300_path)],
        ["diff", str(valid_audit), str(audit_depth300)],
    ):
        rc = blackbox.main(argv)
        captured = capsys.readouterr()
        assert rc == 2, f"expected exit 2 for {argv}"
        assert "Traceback" not in captured.err


def test_wave15_strip_keeps_36_62_drops_148_2_and_single_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hb = bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)
    so = bridge.encode_servo_output_raw(seq=1, port=0, servos=(1500, 1520, 1510, 1490))
    nav = bridge.encode_nav_controller_output(seq=2, xtrack_error=0.75)
    av = bridge.encode_autopilot_version(
        seq=3,
        capabilities=bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2,
        flight_sw_version=(4 << 24) | (6 << 16) | (3 << 8) | 255,
        uid=0x1122334455667788,
        uid2=b"\xCC" * 18,
    )
    st = bridge.encode_system_time(seq=4, time_unix_usec=1700000000999999, time_boot_ms=2500)
    cap_path = _write_capture(
        tmp_path / "privacy29.json",
        [
            bridge.CapturedFrame(0.0, "in", hb),
            bridge.CapturedFrame(0.1, "in", so),
            bridge.CapturedFrame(0.2, "in", nav),
            bridge.CapturedFrame(0.3, "in", av),
            bridge.CapturedFrame(0.4, "in", st),
        ],
    )
    out_path = tmp_path / "stripped29.json"
    receipt = blackbox.strip_capture(cap_path, out_path)
    assert receipt["input_frames"] == 5
    assert receipt["output_frames"] == 3
    assert receipt["stripped_global_position_frames"] == 0
    assert receipt["stripped_secret_frames"] == 0
    assert receipt["stripped_unallowlisted_or_malformed_frames"] == 2
    stripped_text = out_path.read_text(encoding="utf-8")
    assert (b"\xCC" * 18).hex() not in stripped_text.lower()
    reloaded = bridge.loads_capture_envelope(stripped_text)
    assert [f.data for f in reloaded.frames] == [hb, so, nav]

    # Single-parse verification: inspect_capture invokes json.loads exactly ONCE.
    orig_loads = json.loads
    calls = 0

    def counting_loads(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return orig_loads(*args, **kwargs)

    monkeypatch.setattr(bridge.json, "loads", counting_loads)
    monkeypatch.setattr(blackbox.json, "loads", counting_loads)
    blackbox.inspect_capture(cap_path)
    assert calls == 1


def test_wave15_evaluate_new_gate_flags_help_and_escaped_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    req_caps = (
        bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
    )
    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_local_position_ned(seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_autopilot_version(seq=3, capabilities=req_caps, flight_sw_version=(4 << 24) | (6 << 16) | (3 << 8) | 255)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_servo_output_raw(seq=4, servos=(1500, 1500, 1500, 1500))),
        bridge.CapturedFrame(0.0, "in", bridge.encode_system_time(seq=5, time_boot_ms=1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_heartbeat(seq=6, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_local_position_ned(seq=7, time_boot_ms=600, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_altitude(seq=8, time_usec=600_000, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_servo_output_raw(seq=9, servos=(1950, 1500, 1500, 1500))),
        bridge.CapturedFrame(0.5, "in", bridge.encode_system_time(seq=10, time_boot_ms=400)),
    ]
    cap_path = _write_capture(tmp_path / "gates29.json", frames)
    rc = blackbox.main(
        [
            "evaluate",
            str(cap_path),
            "--sample-hz",
            "2.0",
            "--max-servo-saturation-us",
            "1900",
            "--max-saturated-motors",
            "1",
            "--servo-motor-channels",
            "4",
            "--require-firmware-capabilities",
            str(req_caps),
            "--max-system-time-rollback-ms",
            "0",
            "--json",
        ]
    )
    assert rc == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["total_decisions"] == 2
    assert audit["passed_decisions"] == 1
    assert audit["clamped_decisions"] == 1
    assert audit["reason_counts"]["servo_output_saturated"] == 1
    assert audit["reason_counts"]["system_time_rollback"] == 1

    # Escaping of untrusted reason_counts keys in text formatters.
    evil_audit = {
        **sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=False),
        "reason_counts": {"bad\x1b[31m\nreason": 1},
    }
    eval_txt = blackbox._format_evaluate_text(evil_audit)
    assert "\x1b" not in eval_txt and "\\x1b[31m\\x0areason=1" in eval_txt
    diff_res = blackbox.diff_audits(
        sup.SafetySupervisor(record_decisions=True).audit_summary(include_decisions=False),
        evil_audit,
    )
    diff_txt = blackbox._format_diff_text(diff_res)
    assert "\x1b" not in diff_txt and "\\x1b[31m\\x0areason" in diff_txt
    assert os.replace in os.supports_dir_fd or blackbox._SUPPORTS_DIR_FD is False

    # Every CLI flag across all subcommands must carry non-empty help text.
    parser = blackbox.build_parser()
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            for sub_p in action.choices.values():
                for sub_act in sub_p._actions:
                    if sub_act.option_strings:
                        assert isinstance(sub_act.help, str) and sub_act.help.strip(), sub_act.option_strings


def test_wave15_r1_review_hardening_zero_len_multiport_privacy_and_help(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TDD coverage for Wave 15 Round 1 findings I-2, I-3, I-4, M-2, M-3."""
    # I-2: zero-length payload_len==0 MAVLink 2 frames (msgid=0 malformed, msgid=24 global-position).
    z0 = bytes([bridge.MAVLINK_V2_STX, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0])
    z24 = bytes([bridge.MAVLINK_V2_STX, 0, 0, 0, 2, 1, 1, 24, 0, 0, 0, 0])
    hb = bridge.encode_heartbeat(seq=3)
    cap_z = _write_capture(
        tmp_path / "zero_len.json",
        [
            bridge.CapturedFrame(0.0, "in", z0),
            bridge.CapturedFrame(0.1, "in", z24),
            bridge.CapturedFrame(0.2, "in", hb),
        ],
    )
    insp_z = blackbox.inspect_capture(cap_z)
    assert insp_z["wire_summary"]["malformed_packets"] == 2
    assert insp_z["wire_summary"]["mavlink_v2_packets"] == 1

    strip_z = blackbox.strip_capture(cap_z, tmp_path / "zero_len_stripped.json")
    assert strip_z["output_frames"] == 1
    assert strip_z["stripped_global_position_frames"] == 1
    assert strip_z["stripped_unallowlisted_or_malformed_frames"] == 1

    # I-3: multi-port SERVO_OUTPUT_RAW (port=0 + port=1) tracked across ALL ports in inspect_capture().
    cap_ports = _write_capture(
        tmp_path / "multiport.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=1)),
            bridge.CapturedFrame(
                0.1, "in", bridge.encode_servo_output_raw(seq=2, port=0, servos=(1600, 1550, 1540, 1530))
            ),
            bridge.CapturedFrame(
                0.2, "in", bridge.encode_servo_output_raw(seq=3, port=1, servos=(1920, 1500, 1500, 1500))
            ),
        ],
    )
    insp_ports = blackbox.inspect_capture(cap_ports)
    assert insp_ports["telemetry_bounds"]["max_servo_raw_us"] == 1920

    # I-4: untrusted metadata containing uid / UID2 / Time_Unix_Usec (nested & mixed case)
    # scrubbed by BOTH inspect and strip without inflating redacted_metadata_geo_keys.
    meta_cap = tmp_path / "privacy_meta.json"
    meta_cap.write_text(
        bridge.dumps_capture_json(
            [bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=1))],
            metadata={
                "safe": "ok",
                "uid": 99999,
                "UID2": "deadbeef",
                "Time_Unix_Usec": 1700000000000000,
                "lat": 26.37,
                "nested": [
                    {"uid": 1, "keep": True},
                    {"uid2": "cafe", "time_unix_usec": 42, "LON": -80.1},
                ],
            },
        ),
        encoding="utf-8",
    )
    insp_priv = blackbox.inspect_capture(meta_cap)
    assert insp_priv["privacy"]["redacted_metadata_geo_keys"] == 2
    assert insp_priv["capture_metadata"] == {
        "safe": "ok",
        "nested": [{"keep": True}, {}],
    }
    stripped_priv_path = tmp_path / "privacy_meta_stripped.json"
    strip_priv = blackbox.strip_capture(meta_cap, stripped_priv_path)
    assert strip_priv["redacted_metadata_geo_keys"] == 2
    stripped_obj = json.loads(stripped_priv_path.read_text(encoding="utf-8"))
    assert stripped_obj["metadata"] == {
        "safe": "ok",
        "nested": [{"keep": True}, {}],
    }

    def _all_lower_keys(obj: object) -> set[str]:
        out: set[str] = set()
        if isinstance(obj, dict):
            for k, v in obj.items():
                out.add(str(k).lower())
                out |= _all_lower_keys(v)
        elif isinstance(obj, list):
            for item in obj:
                out |= _all_lower_keys(item)
        return out

    forbidden_all = blackbox.FORBIDDEN_GEO_KEYS | {"uid", "uid2", "time_unix_usec"}
    assert not (_all_lower_keys(insp_priv) & forbidden_all)
    assert not (_all_lower_keys(stripped_obj) & forbidden_all)

    # M-2: os.fsync(dir_fd) ignores EBADF / EOPNOTSUPP / ENOTSUP cleanly on POSIX atomic writes.
    if blackbox._SUPPORTS_DIR_FD:
        real_fsync = os.fsync
        for ignored_err in (
            errno.EBADF,
            getattr(errno, "EOPNOTSUPP", errno.EINVAL),
            getattr(errno, "ENOTSUP", errno.EINVAL),
        ):
            def _dir_fsync_fail(fd: int, _err=ignored_err) -> None:
                # Fail only on directory fds; allow regular file fsync to proceed.
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise OSError(_err, "unsupported dir fsync")
                real_fsync(fd)

            monkeypatch.setattr(os, "fsync", _dir_fsync_fail)
            out_f = tmp_path / f"fsync_{ignored_err}.txt"
            blackbox.atomic_write_text(out_f, "ok\n", label="test")
            assert out_f.read_text(encoding="utf-8") == "ok\n"
        monkeypatch.setattr(os, "fsync", real_fsync)

    # M-3: strip --help warns that IDs 148 & 2 remove firmware-capability / clock-rollback telemetry.
    parser = blackbox.build_parser()
    strip_sub = next(
        a.choices["strip"]
        for a in parser._actions
        if hasattr(a, "choices") and isinstance(a.choices, dict) and "strip" in a.choices
    )
    desc = strip_sub.description or ""
    assert "--require-firmware-capabilities" in desc
    assert "--max-system-time-rollback-ms" in desc


def test_wave15_r2_privacy_guards_on_diff_serializers_and_strip_docs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TDD coverage for Wave 15 Round 2 Important #2 and Minor #2."""
    clean_audit = sup.SafetySupervisor(record_decisions=True).audit_summary(
        include_decisions=False
    )
    clean_path = tmp_path / "clean_audit.json"
    clean_path.write_text(json.dumps(clean_audit), encoding="utf-8")

    for bad_key in ("uid", "UID2", "time_unix_usec"):
        bad_audit = {
            **clean_audit,
            "reason_counts": {bad_key: 1},
        }
        with pytest.raises(blackbox.BlackboxError, match="privacy"):
            blackbox.diff_audits(clean_audit, bad_audit)
        with pytest.raises(blackbox.BlackboxError, match="privacy"):
            blackbox._dumps_strict_json({bad_key: 1})
        with pytest.raises(blackbox.BlackboxError, match="privacy"):
            blackbox._dumps_bounded_json({bad_key: 1}, max_bytes=4096, label="test")

        bad_path = tmp_path / f"bad_{bad_key}.json"
        bad_path.write_text(json.dumps(bad_audit), encoding="utf-8")
        rc = blackbox.main(["diff", str(clean_path), str(bad_path), "--json"])
        captured = capsys.readouterr()
        assert rc == 2
        assert captured.out == ""
        assert "privacy" in captured.err.lower()

    # Minor #2: strip_capture docstring & CLI strip description mention uid/uid2/time_unix_usec
    # and ID 148/2 evaluate caveats.
    doc = blackbox.strip_capture.__doc__ or ""
    for token in (
        "uid",
        "uid2",
        "time_unix_usec",
        "148 AUTOPILOT_VERSION",
        "2 SYSTEM_TIME",
        "--require-firmware-capabilities",
        "--max-system-time-rollback-ms",
    ):
        assert token in doc
    parser = blackbox.build_parser()
    strip_sub = next(
        a.choices["strip"]
        for a in parser._actions
        if hasattr(a, "choices") and isinstance(a.choices, dict) and "strip" in a.choices
    )
    desc = strip_sub.description or ""
    for token in ("uid", "uid2", "time_unix_usec"):
        assert token in desc


def test_wave15_r3_evaluate_capture_none_output_privacy_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct monkeypatch regression for evaluate_capture(..., output_path=None) privacy guard."""
    cap_path = _write_capture(
        tmp_path / "cap.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
            bridge.CapturedFrame(
                0.0,
                "in",
                bridge.encode_local_position_ned(
                    seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
                ),
            ),
        ],
    )
    orig_audit_summary = sup.SafetySupervisor.audit_summary

    for bad_key in ("uid", "UID2", "time_unix_usec"):
        def _poisoned_summary(self: sup.SafetySupervisor, *, include_decisions: bool = False, _k: str = bad_key) -> dict[str, Any]:
            base = orig_audit_summary(self, include_decisions=include_decisions)
            base["reason_counts"] = {**base["reason_counts"], _k: 1}
            return base

        monkeypatch.setattr(sup.SafetySupervisor, "audit_summary", _poisoned_summary)
        with pytest.raises(blackbox.BlackboxError, match="privacy"):
            blackbox.evaluate_capture(cap_path, output_path=None)
    monkeypatch.setattr(sup.SafetySupervisor, "audit_summary", orig_audit_summary)


def test_wave16_min_battery_remaining_pct_zero_and_help(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = blackbox.build_parser()
    eval_sub = next(
        a.choices["evaluate"]
        for a in parser._actions
        if hasattr(a, "choices") and isinstance(a.choices, dict) and "evaluate" in a.choices
    )
    batt_action = next(
        a for a in eval_sub._actions if "--min-battery-remaining-pct" in a.option_strings
    )
    assert "(0..100)" in (batt_action.help or "")
    assert "(1..100)" not in (batt_action.help or "")

    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_battery_status(
                seq=3,
                voltages=(3800, 3800, 3800, 3800, 65535, 65535, 65535, 65535, 65535, 65535),
                battery_remaining=0,
            ),
        ),
    ]
    cap_path = _write_capture(tmp_path / "batt0.json", frames)
    rc = blackbox.main(
        ["evaluate", str(cap_path), "--min-battery-remaining-pct", "0", "--json"]
    )
    assert rc == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["passed_decisions"] == 1
    assert audit["clamped_decisions"] == 0


def test_wave16_envelope_file_polygons_mutual_exclusion_and_hardening(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert blackbox.ENVELOPE_SCHEMA == "follow-me-safety-envelope/1"

    # Capture with drone at local EN (east=15, north=15, alt=5):
    # - inside 100 m radius
    # - outside small inclusion polygon [-10..10, -10..10]
    # - inside exclusion polygon [12..18, 12..18] when outer polygon is [-30..30, -30..30]
    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=15.0, y=15.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190),
        ),
    ]
    cap_path = _write_capture(tmp_path / "poly_cap.json", frames)

    # 1. Inclusion polygon clamps drone outside [-10..10]
    incl_path = tmp_path / "env_incl.json"
    incl_path.write_text(
        json.dumps(
            {
                "schema": "follow-me-safety-envelope/1",
                "max_radius_m": 100.0,
                "min_altitude_m": 1.0,
                "max_altitude_m": 30.0,
                "home_east_m": 0.0,
                "home_north_m": 0.0,
                "polygon_en": [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0]],
            }
        ),
        encoding="utf-8",
    )
    loaded_incl = blackbox.load_envelope_file(incl_path)
    assert loaded_incl.polygon_en == ((-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0))
    rc_incl = blackbox.main(
        ["evaluate", str(cap_path), "--envelope-file", str(incl_path), "--json"]
    )
    assert rc_incl == 0
    audit_incl = json.loads(capsys.readouterr().out)
    assert audit_incl["clamped_decisions"] == 1
    assert "geofence_polygon" in audit_incl["reason_counts"]

    # 2. Outer inclusion polygon + interior exclusion polygon clamps drone inside exclusion
    excl_path = tmp_path / "env_excl.json"
    excl_path.write_text(
        json.dumps(
            {
                "schema": "follow-me-safety-envelope/1",
                "polygon_en": [[-30.0, -30.0], [30.0, -30.0], [30.0, 30.0], [-30.0, 30.0]],
                "exclusion_polygons_en": [
                    [[12.0, 12.0], [18.0, 12.0], [18.0, 18.0], [12.0, 18.0]]
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_excl = blackbox.main(
        ["evaluate", str(cap_path), "--envelope-file", str(excl_path), "--json"]
    )
    assert rc_excl == 0
    audit_excl = json.loads(capsys.readouterr().out)
    assert audit_excl["clamped_decisions"] == 1
    assert "geofence_exclusion" in audit_excl["reason_counts"]

    # 3. Clean pass inside outer inclusion polygon with non-overlapping exclusion polygon
    pass_path = tmp_path / "env_pass.json"
    pass_path.write_text(
        json.dumps(
            {
                "polygon_en": [[-30.0, -30.0], [30.0, -30.0], [30.0, 30.0], [-30.0, 30.0]],
                "exclusion_polygons_en": [
                    [[-20.0, -20.0], [-12.0, -20.0], [-12.0, -12.0], [-20.0, -12.0]]
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_pass = blackbox.main(
        ["evaluate", str(cap_path), "--envelope-file", str(pass_path), "--json"]
    )
    assert rc_pass == 0
    audit_pass = json.loads(capsys.readouterr().out)
    assert audit_pass["passed_decisions"] == 1
    assert audit_pass["clamped_decisions"] == 0

    # 4. Strict CLI mutual exclusion against EVERY scalar envelope flag (even equal to default!)
    for flag, val in (
        ("--max-radius-m", "100.0"),
        ("--min-altitude-m", "1.5"),
        ("--max-altitude-m", "30.0"),
        ("--home-east-m", "0.0"),
        ("--home-north-m", "0.0"),
    ):
        rc_bad = blackbox.main(
            ["evaluate", str(cap_path), "--envelope-file", str(pass_path), flag, val]
        )
        err = capsys.readouterr().err
        assert rc_bad == 2, f"expected exit 2 for --envelope-file + {flag}"
        assert "envelope" in err.lower()

    # Python API mutual exclusion: envelope + envelope_file and envelope_file + scalar
    with pytest.raises(blackbox.BlackboxError, match="mutually exclusive"):
        blackbox.evaluate_capture(
            cap_path, envelope=loaded_incl, envelope_file=pass_path
        )
    with pytest.raises(blackbox.BlackboxError, match="envelope"):
        blackbox.evaluate_capture(cap_path, envelope_file=pass_path, max_radius_m=100.0)

    # 5. Evaluate --help documents --envelope-file (and no longer says Python-only)
    parser = blackbox.build_parser()
    eval_sub = next(
        a.choices["evaluate"]
        for a in parser._actions
        if hasattr(a, "choices") and isinstance(a.choices, dict) and "evaluate" in a.choices
    )
    assert "--envelope-file" in (eval_sub.description or "")

    # 6. Malformed / adversarial envelope files fail closed
    bad_payloads: list[tuple[str, str]] = [
        ("not_obj", "[]"),
        ("bad_schema", json.dumps({"schema": "wrong/1"})),
        ("unknown_key", json.dumps({"extra_field": 1})),
        ("bool_radius", json.dumps({"max_radius_m": True})),
        ("nan_val", '{"max_radius_m": NaN}'),
        ("inf_val", '{"max_radius_m": 1e400}'),
        ("dup_key", '{"max_radius_m": 50, "max_radius_m": 60}'),
        ("geo_key", json.dumps({"lat": 26.3})),
        ("privacy_key", json.dumps({"uid": 123})),
        ("too_few_verts", json.dumps({"polygon_en": [[0, 0], [1, 0]]})),
        (
            "too_many_verts",
            json.dumps(
                {
                    "polygon_en": [
                        [math.cos(2 * math.pi * i / 257), math.sin(2 * math.pi * i / 257)]
                        for i in range(257)
                    ]
                }
            ),
        ),
        (
            "too_many_excls",
            json.dumps(
                {
                    "exclusion_polygons_en": [
                        [[i * 10.0, 0.0], [i * 10.0 + 1.0, 0.0], [i * 10.0 + 1.0, 1.0]]
                        for i in range(33)
                    ]
                }
            ),
        ),
        ("bool_coord", json.dumps({"polygon_en": [[True, 0], [10, 0], [10, 10]]})),
        (
            "self_intersect",
            json.dumps({"polygon_en": [[0, 0], [10, 10], [10, 0], [0, 10]]}),
        ),
        ("depth_over", '{"a":' * 270 + "1" + "}" * 270),
    ]
    for name, raw in bad_payloads:
        p = tmp_path / f"bad_env_{name}.json"
        p.write_text(raw, encoding="utf-8")
        with pytest.raises(blackbox.BlackboxError):
            blackbox.load_envelope_file(p)

    # Symlink envelope rejected
    sym_env = tmp_path / "sym_env.json"
    sym_env.symlink_to(pass_path)
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox.load_envelope_file(sym_env)

    # Oversized envelope rejected
    monkeypatch.setattr(blackbox, "MAX_ENVELOPE_BYTES", 32)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.load_envelope_file(incl_path)


def test_wave16_gate_suite_pass_fail_baseline_and_security(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert blackbox.GATE_SCHEMA == "follow-me-blackbox-gate/1"
    assert blackbox.GATE_SUITE_SCHEMA == "follow-me-blackbox-gate-suite/1"

    suite_dir = tmp_path / "suite_bundle"
    suite_dir.mkdir()

    # Case 1 capture: nominal hover + pilot LOITER takeover + servo saturation spike (signed!)
    key_bytes = bytes(range(32))
    key_hex = key_bytes.hex()
    key_file = suite_dir / "signing.key"
    key_file.write_text(key_hex + "\n", encoding="utf-8")
    signer = bridge.MavlinkSigning(key_bytes, link_id=1, initial_timestamp=1_000_000)

    frames_main = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89, signing=signer)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=2.0, y=3.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0, signing=signer
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190, signing=signer),
        ),
        bridge.CapturedFrame(
            0.0, "in", bridge.encode_servo_output_raw(seq=3, servos=(1500, 1510, 1505, 1495), signing=signer)
        ),
        bridge.CapturedFrame(0.5, "in", bridge.encode_heartbeat(seq=4, custom_mode=5, base_mode=0x81, signing=signer)),
        bridge.CapturedFrame(
            0.5,
            "in",
            bridge.encode_local_position_ned(
                seq=5, time_boot_ms=600, x=2.5, y=3.5, z=-5.0, vx=0.0, vy=0.0, vz=0.0, signing=signer
            ),
        ),
        bridge.CapturedFrame(
            0.5,
            "in",
            bridge.encode_servo_output_raw(seq=6, servos=(1950, 1510, 1505, 1495), signing=signer),
        ),
    ]
    cap1_path = _write_capture(suite_dir / "cap_main.json", frames_main)

    # Envelope file inside suite dir
    env_file = suite_dir / "env.json"
    env_file.write_text(
        json.dumps(
            {
                "schema": "follow-me-safety-envelope/1",
                "polygon_en": [[-25.0, -25.0], [25.0, -25.0], [25.0, 25.0], [-25.0, 25.0]],
            }
        ),
        encoding="utf-8",
    )

    # Generate exact baseline audit for case 1 (with decisions)
    baseline_path = suite_dir / "baseline_main.json"
    blackbox.evaluate_capture(
        cap1_path,
        sample_hz=2.0,
        envelope_file=env_file,
        signing_key_file=key_file,
        suppress_non_guided=True,
        guided_custom_mode=4,
        max_servo_saturation_us=1900,
        include_decisions=True,
        output_path=baseline_path,
    )

    # Case 2 capture: RC kill switch (escalated_decisions == 2)
    frames_kill = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_rc_channels(seq=2, time_boot_ms=100, channels=[1500, 1500, 1500, 1500, 1500, 1800]),
        ),
        bridge.CapturedFrame(0.5, "in", bridge.encode_heartbeat(seq=3, custom_mode=4, base_mode=0x89)),
    ]
    cap2_path = _write_capture(suite_dir / "cap_kill.json", frames_kill)

    # 1. Passing multi-case suite (exit 0) + atomic --output + zero host path leaks
    pass_suite = suite_dir / "suite_pass.json"
    pass_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "signed_takeover_and_servo",
                        "capture": "cap_main.json",
                        "envelope_file": "env.json",
                        "signing_key_file": "signing.key",
                        "gates": {
                            "sample_hz": 2.0,
                            "suppress_non_guided": True,
                            "guided_custom_mode": 4,
                            "max_servo_saturation_us": 1900,
                        },
                        "expect": {
                            "max_framing_errors": 0,
                            "max_signature_errors": 0,
                            "max_unknown_msgids": 0,
                            "require_reasons": ["autopilot_non_guided", "servo_output_saturated"],
                            "forbid_reasons": ["manual_kill_latched", "geofence_polygon"],
                            "min_passed_decisions": 1,
                            "min_clamped_decisions": 1,
                            "max_clamped_decisions": 1,
                            "exact_escalated_decisions": 0,
                            "baseline_audit": "baseline_main.json",
                            "float_tol": 1e-6,
                        },
                    },
                    {
                        "id": "rc_kill_latch",
                        "capture": "cap_kill.json",
                        "gates": {
                            "sample_hz": 2.0,
                            "kill_channel": 6,
                        },
                        "expect": {
                            "require_reasons": ["manual_kill_latched"],
                            "exact_escalated_decisions": 2,
                        },
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    gate_out = tmp_path / "gate_report.json"
    rc_pass = blackbox.main(
        ["gate", str(pass_suite), "--output", str(gate_out), "--json"]
    )
    assert rc_pass == 0
    stdout_text = capsys.readouterr().out
    report = json.loads(stdout_text)
    assert report == json.loads(gate_out.read_text(encoding="utf-8"))
    assert report["schema"] == "follow-me-blackbox-gate/1"
    assert report["synthetic"] is True
    assert report["flight_ready"] is False
    assert report["passed"] is True
    assert report["total_cases"] == 2
    assert report["passed_cases"] == 2
    assert report["failed_cases"] == 0
    assert report["cases"][0]["id"] == "signed_takeover_and_servo"
    assert report["cases"][0]["passed"] is True
    assert report["cases"][0]["failures"] == []
    assert report["cases"][0]["baseline_identical"] is True
    assert report["cases"][0]["escalated_decisions"] == 0
    assert report["cases"][1]["id"] == "rc_kill_latch"
    assert report["cases"][1]["escalated_decisions"] == 2
    assert report["cases"][1]["baseline_identical"] is None
    # Zero host paths leaked in emitted JSON
    assert str(tmp_path) not in stdout_text
    assert "/workspace" not in stdout_text
    assert "/tmp" not in stdout_text

    # Human text mode also succeeds
    assert blackbox.main(["gate", str(pass_suite)]) == 0
    txt_out = capsys.readouterr().out
    assert "follow-me-blackbox-gate/1" in txt_out
    assert "passed=True" in txt_out

    # 2. Policy failure suite -> exit 1, --output STILL atomically written with failure details!
    fail_suite = suite_dir / "suite_fail.json"
    fail_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "policy_mismatch",
                        "capture": "cap_main.json",
                        "envelope_file": "env.json",
                        "signing_key_file": "signing.key",
                        "gates": {
                            "sample_hz": 2.0,
                            "suppress_non_guided": True,
                            "guided_custom_mode": 4,
                            # Intentionally omit max_servo_saturation_us -> baseline_audit diverges!
                        },
                        "expect": {
                            "require_reasons": ["servo_output_saturated"],
                            "forbid_reasons": ["autopilot_non_guided"],
                            "min_passed_decisions": 5,
                            "max_clamped_decisions": 0,
                            "exact_escalated_decisions": 1,
                            "baseline_audit": "baseline_main.json",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    fail_out = tmp_path / "gate_fail_report.json"
    rc_fail = blackbox.main(
        ["gate", str(fail_suite), "--output", str(fail_out), "--json"]
    )
    assert rc_fail == 1
    fail_report = json.loads(capsys.readouterr().out)
    assert fail_out.is_file()
    assert fail_report["passed"] is False
    assert fail_report["failed_cases"] == 1
    assert fail_report["cases"][0]["passed"] is False
    assert fail_report["cases"][0]["baseline_identical"] is False
    assert len(fail_report["cases"][0]["failures"]) >= 5

    # 3. Signature error & framing error caught by default max_*_errors=0 (exit 1)
    bad_wire_cap = _write_capture(
        suite_dir / "bad_wire.json",
        [
            bridge.CapturedFrame(0.0, "in", b"\xfd\x05\x00"),  # malformed truncated frame
            bridge.CapturedFrame(0.1, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        ],
    )
    wire_suite = suite_dir / "suite_wire_fail.json"
    wire_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "wire_check",
                        "capture": "bad_wire.json",
                        "signing_key_file": "signing.key",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_wire = blackbox.main(["gate", str(wire_suite), "--json"])
    assert rc_wire == 1
    wire_rep = json.loads(capsys.readouterr().out)
    assert wire_rep["cases"][0]["framing_errors"] >= 1
    assert wire_rep["cases"][0]["signature_errors"] >= 1

    # 4. Security / schema / path-escape / symlink rejections -> exit 2, NO output written
    outside_cap = _write_capture(tmp_path / "outside.json", [])
    sym_cap = suite_dir / "sym_cap.json"
    sym_cap.symlink_to(outside_cap)

    bad_suites: list[tuple[str, dict[str, Any]]] = [
        ("bad_schema", {"schema": "wrong/1", "cases": [{"id": "a", "capture": "cap_kill.json"}]}),
        ("empty_cases", {"schema": "follow-me-blackbox-gate-suite/1", "cases": []}),
        (
            "too_many_cases",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": f"c{i}", "capture": "cap_kill.json"} for i in range(33)],
            },
        ),
        (
            "dup_id",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {"id": "dup", "capture": "cap_kill.json"},
                    {"id": "dup", "capture": "cap_kill.json"},
                ],
            },
        ),
        (
            "bad_id_space",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "bad id", "capture": "cap_kill.json"}],
            },
        ),
        (
            "bad_id_dotdot",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "..", "capture": "cap_kill.json"}],
            },
        ),
        (
            "path_escape_dotdot",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "esc", "capture": "../outside.json"}],
            },
        ),
        (
            "path_abs",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "abs", "capture": str(outside_cap)}],
            },
        ),
        (
            "path_symlink",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "sym", "capture": "sym_cap.json"}],
            },
        ),
        (
            "unknown_gate",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {"id": "ug", "capture": "cap_kill.json", "gates": {"bogus_gate": 1}}
                ],
            },
        ),
        (
            "bool_as_num_gate",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {"id": "bg", "capture": "cap_kill.json", "gates": {"max_radius_m": True}}
                ],
            },
        ),
        (
            "unknown_expect",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {"id": "ue", "capture": "cap_kill.json", "expect": {"bogus_expect": 1}}
                ],
            },
        ),
        (
            "geo_key_in_suite",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "lat": 26.0,
                "cases": [{"id": "g", "capture": "cap_kill.json"}],
            },
        ),
        (
            "privacy_key_in_suite",
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "uid": 42,
                "cases": [{"id": "p", "capture": "cap_kill.json"}],
            },
        ),
    ]
    for name, body in bad_suites:
        sp = suite_dir / f"bad_{name}.json"
        sp.write_text(json.dumps(body), encoding="utf-8")
        out_not_created = tmp_path / f"should_not_exist_{name}.json"
        rc_bad = blackbox.main(["gate", str(sp), "--output", str(out_not_created)])
        err = capsys.readouterr().err
        assert rc_bad == 2, f"expected exit 2 for {name}, got {rc_bad}"
        assert "Traceback" not in err
        assert not out_not_created.exists()

    # Oversized suite file rejected (exit 2)
    monkeypatch.setattr(blackbox, "MAX_GATE_SUITE_BYTES", 32)
    assert blackbox.main(["gate", str(pass_suite)]) == 2
    _ = capsys.readouterr()

    # Additional gate edge cases: schedule + RTL escalation + summary-only baseline + unknown msgid fail + backslash/symlink-parent/dir-output rejections
    monkeypatch.setattr(blackbox, "MAX_GATE_SUITE_BYTES", 1 * 1024 * 1024)
    sched_file = suite_dir / "sched.json"
    sched_file.write_text(
        json.dumps(
            [
                {"t_s": 0.0, "yaw": 0.0, "forward": 0.3, "climb": 0.0, "request_return_home": False},
                {"t_s": 0.5, "yaw": 0.0, "forward": 0.3, "climb": 0.0, "request_return_home": True},
            ]
        ),
        encoding="utf-8",
    )
    rtl_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190),
        ),
        bridge.CapturedFrame(0.5, "in", bridge.encode_heartbeat(seq=3, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(
            0.5,
            "in",
            bridge.encode_local_position_ned(
                seq=4, time_boot_ms=600, x=0.5, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ),
    ]
    rtl_cap = _write_capture(suite_dir / "cap_rtl.json", rtl_frames)
    rtl_base = suite_dir / "base_rtl_summary.json"
    blackbox.evaluate_capture(
        rtl_cap,
        schedule_path=sched_file,
        escalate_return_home=True,
        include_decisions=False,
        output_path=rtl_base,
    )
    rtl_suite = suite_dir / "suite_rtl.json"
    rtl_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "rtl_escalation_schedule",
                        "capture": "cap_rtl.json",
                        "schedule": "sched.json",
                        "gates": {"escalate_return_home": True},
                        "expect": {
                            "require_reasons": ["mission_rtl_requested"],
                            "min_passed_decisions": 1,
                            "exact_escalated_decisions": 1,
                            "baseline_audit": "base_rtl_summary.json",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert blackbox.main(["gate", str(rtl_suite), "--json"]) == 0
    rtl_rep = json.loads(capsys.readouterr().out)
    assert rtl_rep["cases"][0]["escalated_decisions"] == 1
    assert rtl_rep["cases"][0]["baseline_identical"] is True

    # Unknown msgid exceeds max_unknown_msgids -> exit 1
    unknown_frame = bytes([bridge.MAVLINK_V2_STX, 1, 0, 0, 1, 1, 1, 178, 0, 0, 0, 0, 0])
    unk_cap = _write_capture(
        suite_dir / "cap_unk.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
            bridge.CapturedFrame(0.1, "in", unknown_frame),
        ],
    )
    unk_suite = suite_dir / "suite_unk.json"
    unk_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "unk_check",
                        "capture": "cap_unk.json",
                        "expect": {"max_unknown_msgids": 0},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert blackbox.main(["gate", str(unk_suite), "--json"]) == 1
    unk_rep = json.loads(capsys.readouterr().out)
    assert unk_rep["cases"][0]["unknown_msgid_count"] == 1

    # Backslash, Windows drive, symlink parent, and directory --output rejected with exit 2
    sub_real = tmp_path / "ext_dir"
    sub_real.mkdir()
    _write_capture(sub_real / "cap.json", [])
    sym_dir = suite_dir / "link_dir"
    sym_dir.symlink_to(sub_real)
    for bad_rel in ("a\\b.json", "C:cap.json", "link_dir/cap.json", "missing_dir/../cap_rtl.json"):
        sp_rel = suite_dir / "suite_bad_rel.json"
        sp_rel.write_text(
            json.dumps(
                {
                    "schema": "follow-me-blackbox-gate-suite/1",
                    "cases": [{"id": "badrel", "capture": bad_rel}],
                }
            ),
            encoding="utf-8",
        )
        assert blackbox.main(["gate", str(sp_rel)]) == 2
        _ = capsys.readouterr()

    out_dir = tmp_path / "gate_out_dir"
    out_dir.mkdir()
    assert blackbox.main(["gate", str(rtl_suite), "--output", str(out_dir)]) == 2
    _ = capsys.readouterr()


def test_wave16_r1_review_fixes_output_collisions_gate_pairings_and_privacy_api(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TDD coverage for Wave 16 Round 1 findings I-1, M-4, M-6."""
    # M-6: public assert_no_forbidden_privacy_keys + module docstring mentions gate & privacy keys
    assert callable(blackbox.assert_no_forbidden_privacy_keys)
    for bad in ({"uid": 1}, {"nested": [{"UID2": "ab"}]}, {"Time_Unix_Usec": 123}):
        with pytest.raises(blackbox.BlackboxError, match="privacy"):
            blackbox.assert_no_forbidden_privacy_keys(bad)
    mod_doc = blackbox.__doc__ or ""
    for token in ("gate", "uid", "uid2", "time_unix_usec"):
        assert token in mod_doc

    suite_dir = tmp_path / "r1_suite"
    suite_dir.mkdir()
    cap_path = _write_capture(
        suite_dir / "cap.json",
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
            bridge.CapturedFrame(
                0.0,
                "in",
                bridge.encode_local_position_ned(
                    seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
                ),
            ),
            bridge.CapturedFrame(
                0.0,
                "in",
                bridge.encode_altitude(seq=2, time_usec=100_000, altitude_relative=5.0, compid=190),
            ),
        ],
    )
    sched_path = suite_dir / "sched.json"
    sched_path.write_text(
        json.dumps([{"t_s": 0.0, "yaw": 0.0, "forward": 0.2, "climb": 0.0}]), encoding="utf-8"
    )
    env_path = suite_dir / "env.json"
    env_path.write_text(
        json.dumps({"schema": "follow-me-safety-envelope/1", "max_radius_m": 50.0}),
        encoding="utf-8",
    )
    key_path = suite_dir / "sign.key"
    key_path.write_text(("11" * 32) + "\n", encoding="utf-8")
    base_path = suite_dir / "base.json"
    blackbox.evaluate_capture(
        cap_path,
        schedule_path=sched_path,
        envelope_file=env_path,
        signing_key_file=key_path,
        signing_accept_unsigned=True,
        include_decisions=True,
        output_path=base_path,
    )

    # I-1: evaluate --output colliding directly or via hardlink/symlink with ANY input file fails closed
    cap_hardlink = tmp_path / "cap_hardlink.json"
    os.link(cap_path, cap_hardlink)
    sym_out = tmp_path / "sym_out.json"
    sym_out.symlink_to(tmp_path / "sym_target.json")

    for bad_out in (cap_path, cap_hardlink, sched_path, env_path, key_path, sym_out):
        rc = blackbox.main(
            [
                "evaluate",
                str(cap_path),
                "--schedule",
                str(sched_path),
                "--envelope-file",
                str(env_path),
                "--signing-key-file",
                str(key_path),
                "--signing-accept-unsigned",
                "--output",
                str(bad_out),
            ]
        )
        assert rc == 2, f"evaluate allowed --output collision with {bad_out}"
        _ = capsys.readouterr()

    # Verify original input files were NOT overwritten
    assert json.loads(cap_path.read_text(encoding="utf-8"))["schema"] == "follow-me-mavlink-capture/1"
    assert json.loads(env_path.read_text(encoding="utf-8"))["schema"] == "follow-me-safety-envelope/1"

    # I-1: gate --output colliding directly or via hardlink/symlink with suite or ANY case input fails closed
    suite_path = suite_dir / "suite.json"
    suite_path.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [
                    {
                        "id": "full_case",
                        "capture": "cap.json",
                        "schedule": "sched.json",
                        "envelope_file": "env.json",
                        "signing_key_file": "sign.key",
                        "gates": {"signing_accept_unsigned": True},
                        "expect": {"baseline_audit": "base.json"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    suite_hardlink = tmp_path / "suite_hardlink.json"
    os.link(suite_path, suite_hardlink)
    base_hardlink = tmp_path / "base_hardlink.json"
    os.link(base_path, base_hardlink)

    for bad_gate_out in (
        suite_path,
        suite_hardlink,
        cap_path,
        cap_hardlink,
        sched_path,
        env_path,
        key_path,
        base_path,
        base_hardlink,
        sym_out,
    ):
        rc = blackbox.main(["gate", str(suite_path), "--output", str(bad_gate_out)])
        assert rc == 2, f"gate allowed --output collision with {bad_gate_out}"
        _ = capsys.readouterr()
    assert json.loads(suite_path.read_text(encoding="utf-8"))["schema"] == "follow-me-blackbox-gate-suite/1"

    # M-4: non-regular directory path inside suite directory rejected upfront in _resolve_suite_relative_path
    nested_dir = suite_dir / "a_subdir"
    nested_dir.mkdir()
    dir_suite = suite_dir / "dir_case.json"
    dir_suite.write_text(
        json.dumps(
            {
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "dir_cap", "capture": "a_subdir"}],
            }
        ),
        encoding="utf-8",
    )
    assert blackbox.main(["gate", str(dir_suite)]) == 2
    _ = capsys.readouterr()

    # M-6: conflicting pairings, expect bool/negative/float_tol edge cases, and path-escape/symlink on schedule/envelope/key/baseline
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    sym_file = suite_dir / "sym_input.json"
    sym_file.symlink_to(outside)

    bad_cases: list[tuple[str, dict[str, Any]]] = [
        (
            "sched_plus_sample_hz",
            {
                "id": "c1",
                "capture": "cap.json",
                "schedule": "sched.json",
                "gates": {"sample_hz": 2.0},
            },
        ),
        (
            "env_plus_radius",
            {
                "id": "c2",
                "capture": "cap.json",
                "envelope_file": "env.json",
                "gates": {"max_radius_m": 50.0},
            },
        ),
        (
            "expect_bool_framing",
            {"id": "c3", "capture": "cap.json", "expect": {"max_framing_errors": True}},
        ),
        (
            "expect_neg_passed",
            {"id": "c4", "capture": "cap.json", "expect": {"min_passed_decisions": -1}},
        ),
        (
            "expect_bool_float_tol",
            {"id": "c5", "capture": "cap.json", "expect": {"float_tol": False}},
        ),
        (
            "expect_neg_float_tol",
            {"id": "c6", "capture": "cap.json", "expect": {"float_tol": -0.1}},
        ),
        ("escape_schedule", {"id": "c7", "capture": "cap.json", "schedule": "../outside.json"}),
        ("symlink_schedule", {"id": "c8", "capture": "cap.json", "schedule": "sym_input.json"}),
        ("escape_envelope", {"id": "c9", "capture": "cap.json", "envelope_file": "../outside.json"}),
        ("symlink_envelope", {"id": "c10", "capture": "cap.json", "envelope_file": "sym_input.json"}),
        ("escape_key", {"id": "c11", "capture": "cap.json", "signing_key_file": "../outside.json"}),
        ("symlink_key", {"id": "c12", "capture": "cap.json", "signing_key_file": "sym_input.json"}),
        (
            "escape_baseline",
            {"id": "c13", "capture": "cap.json", "expect": {"baseline_audit": "../outside.json"}},
        ),
        (
            "symlink_baseline",
            {"id": "c14", "capture": "cap.json", "expect": {"baseline_audit": "sym_input.json"}},
        ),
    ]
    for name, case_obj in bad_cases:
        sp = suite_dir / f"r1_bad_{name}.json"
        sp.write_text(
            json.dumps({"schema": "follow-me-blackbox-gate-suite/1", "cases": [case_obj]}),
            encoding="utf-8",
        )
        rc = blackbox.main(["gate", str(sp)])
        assert rc == 2, f"expected exit 2 for {name}, got {rc}"
        _ = capsys.readouterr()


def test_wave18_strip_inspect_evaluate_gate_34msg_and_new_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TDD coverage for Wave 18 34-message blackbox strip, inspect bounds, evaluate CLI, and gate suite."""
    mask = bridge.CORE_SENSOR_HEALTH_MASK
    degraded = mask & ~bridge.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE
    seq = 0

    def nxt() -> int:
        nonlocal seq
        val = seq & 0xFF
        seq += 1
        return val

    frames: list[bridge.CapturedFrame] = []

    def add(t_s: float, raw: bytes) -> None:
        frames.append(bridge.CapturedFrame(t_s, "in", raw))

    # 4 timesteps:
    # t=0.0: healthy baseline (all 5 new messages + RC neutral + SYS_STATUS healthy)
    # t=0.5: RC1 stick override (1750 us)
    # t=1.0: SYS_STATUS baro unhealthy + lower pressure + higher IMU accel + higher AHRS error
    # t=1.5: full recovery
    for step_idx, t_s in enumerate((0.0, 0.5, 1.0, 1.5)):
        boot_ms = int((t_s + 1.0) * 1000)
        rc_ch1 = 1750 if step_idx == 1 else 1500
        health = degraded if step_idx == 2 else mask
        press = 980.5 if step_idx == 2 else 1013.25
        zacc = -1500 if step_idx == 2 else -1000
        err_rp = 0.72 if step_idx == 2 else 0.04
        thrust = 0.65 if step_idx == 2 else 0.45

        add(t_s, bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x89))
        add(t_s, bridge.encode_local_position_ned(seq=nxt(), time_boot_ms=boot_ms, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0))
        add(t_s, bridge.encode_altitude(seq=nxt(), time_usec=boot_ms * 1000, altitude_relative=5.0, compid=190))
        add(t_s, bridge.encode_sys_status(
            seq=nxt(),
            onboard_control_sensors_present=mask,
            onboard_control_sensors_enabled=mask,
            onboard_control_sensors_health=health,
            voltage_battery=15800,
            battery_remaining=85,
        ))
        add(t_s, bridge.encode_rc_channels(seq=nxt(), time_boot_ms=boot_ms, channels=[rc_ch1] + [1500] * 15, chancount=16))
        add(t_s, bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=boot_ms, xacc=0, yacc=0, zacc=zacc))
        add(t_s, bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=boot_ms, press_abs=press, press_diff=0.1))
        add(t_s, bridge.encode_mission_current(seq=nxt(), mission_seq=0, total=2, mission_state=1, mission_mode=0))
        add(t_s, bridge.encode_attitude_target(seq=nxt(), time_boot_ms=boot_ms, thrust=thrust))
        add(t_s, bridge.encode_ahrs(seq=nxt(), error_rp=err_rp, error_yaw=0.02))

    cap_path = tmp_path / "cap_w18.json"
    cap_path.write_text(bridge.dumps_capture_json(frames, synthetic=True), encoding="utf-8")

    # 1. Strip keeps all 5 new message IDs {26, 29, 42, 83, 163}
    stripped_path = tmp_path / "cap_w18_stripped.json"
    receipt = blackbox.strip_capture(cap_path, stripped_path)
    assert receipt["output_frames"] == len(frames)
    assert receipt["stripped_frames"] == 0

    # 2. Inspect computes all 6 new telemetry_bounds accurately
    insp = blackbox.inspect_capture(stripped_path)
    tb = insp["telemetry_bounds"]
    assert tb["imu_max_accel_g"] == pytest.approx(1.5)
    assert tb["baro_pressure_hpa"] == {"min": pytest.approx(980.5), "max": pytest.approx(1013.25)}
    assert tb["ahrs_max_error_rp"] == pytest.approx(0.72)
    assert tb["attitude_target_max_thrust"] == pytest.approx(0.65)
    assert tb["rc_max_stick_deflection_us"] == 250
    assert tb["sys_status_unhealthy_samples"] == 1
    for mname in ("SCALED_IMU", "SCALED_PRESSURE", "MISSION_CURRENT", "ATTITUDE_TARGET", "AHRS"):
        assert mname in insp["wire_summary"]["known_msgids"]

    # 3. Evaluate CLI wires all 3 new opt-in gates (including hex mask and comma-separated channels)
    rc_eval = blackbox.main([
        "evaluate",
        str(stripped_path),
        "--sample-hz", "2.0",
        "--probe-forward", "0.5",
        "--require-sensor-health-mask", f"0x{mask:08X}",
        "--pilot-stick-deadband-us", "100",
        "--pilot-stick-channels", "1,2,4",
        "--pilot-stick-trim-us", "1500",
        "--max-ahrs-error-rp", "0.5",
        "--json",
    ])
    assert rc_eval == 0
    ev_out = json.loads(capsys.readouterr().out)
    assert ev_out["passed_decisions"] == 2
    assert ev_out["clamped_decisions"] == 2
    assert ev_out["reason_counts"]["pilot_stick_override"] == 1
    assert ev_out["reason_counts"]["sensor_unhealthy"] == 1
    assert ev_out["reason_counts"]["ahrs_error_rp_high"] == 1

    # Invalid CLI values fail cleanly with exit 2
    for bad_args in (
        ["--pilot-stick-channels", "1,1"],
        ["--pilot-stick-channels", "0,2"],
        ["--pilot-stick-channels", ""],
        ["--pilot-stick-channels", "1,abc"],
        ["--pilot-stick-deadband-us", "-5"],
        ["--pilot-stick-trim-us", "500"],
        ["--require-sensor-health-mask", "0"],
        ["--max-ahrs-error-rp", "0"],
    ):
        assert blackbox.main(["evaluate", str(stripped_path), *bad_args]) == 2
        _ = capsys.readouterr()

    # 4. Gate suite supports all 5 new keys in case.gates and rejects invalid types/channels
    suite_dir = tmp_path / "suite_w18"
    suite_dir.mkdir()
    (suite_dir / "cap.json").write_text(stripped_path.read_text(encoding="utf-8"), encoding="utf-8")
    good_suite = suite_dir / "suite.json"
    good_suite.write_text(
        json.dumps({
            "schema": "follow-me-blackbox-gate-suite/1",
            "cases": [{
                "id": "w18_sensor_stick_ahrs",
                "capture": "cap.json",
                "gates": {
                    "sample_hz": 2.0,
                    "probe_forward": 0.5,
                    "require_sensor_health_mask": mask,
                    "pilot_stick_deadband_us": 100,
                    "pilot_stick_channels": [1, 2, 4],
                    "pilot_stick_trim_us": 1500,
                    "max_ahrs_error_rp": 0.5,
                },
                "expect": {
                    "require_reasons": ["pilot_stick_override", "sensor_unhealthy", "ahrs_error_rp_high"],
                    "min_passed_decisions": 2,
                    "min_clamped_decisions": 2,
                },
            }],
        }),
        encoding="utf-8",
    )
    assert blackbox.main(["gate", str(good_suite), "--json"]) == 0
    gate_report = json.loads(capsys.readouterr().out)
    assert gate_report["passed"] is True

    for bad_gates in (
        {"pilot_stick_channels": [1, True]},
        {"pilot_stick_channels": [1, 1]},
        {"pilot_stick_channels": []},
        {"pilot_stick_channels": "1,2,4"},
        {"pilot_stick_deadband_us": True},
        {"require_sensor_health_mask": False},
        {"max_ahrs_error_rp": False},
    ):
        bad_suite = suite_dir / "bad_suite.json"
        bad_suite.write_text(
            json.dumps({
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "bad", "capture": "cap.json", "gates": bad_gates}],
            }),
            encoding="utf-8",
        )
        assert blackbox.main(["gate", str(bad_suite)]) == 2
        _ = capsys.readouterr()


def test_wave19_strip_inspect_evaluate_gate_35msg_and_control_authority_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TDD coverage for Wave 19 35-message blackbox strip, tracking error inspect bound, evaluate CLI, and gate suite."""
    seq = 0

    def nxt() -> int:
        nonlocal seq
        val = seq & 0xFF
        seq += 1
        return val

    frames: list[bridge.CapturedFrame] = []

    def add(t_s: float, raw: bytes) -> None:
        frames.append(bridge.CapturedFrame(t_s, "in", raw))

    # 5 timesteps:
    # t=0.0: nominal hover + POSITION_TARGET_LOCAL_NED echo
    # t=0.5: downdraft thrust saturation (0.86 > 0.75)
    # t=1.0: gust attitude tracking excursion (24 deg > 15 deg)
    # t=1.5: IMU accel spike (2.1g > 1.8g)
    # t=2.0: full recovery
    for step_idx, t_s in enumerate((0.0, 0.5, 1.0, 1.5, 2.0)):
        boot_ms = int((t_s + 1.0) * 1000)
        thrust = 0.86 if step_idx == 1 else 0.50
        target_roll = math.radians(24.0) if step_idx == 2 else 0.0
        zacc = -2100 if step_idx == 3 else -1000

        add(t_s, bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x89))
        add(t_s, bridge.encode_local_position_ned(seq=nxt(), time_boot_ms=boot_ms, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0))
        add(t_s, bridge.encode_altitude(seq=nxt(), time_usec=boot_ms * 1000, altitude_relative=5.0, compid=190))
        add(t_s, bridge.encode_attitude(seq=nxt(), time_boot_ms=boot_ms, roll=0.0, pitch=0.0, yaw=0.0))
        add(t_s, bridge.encode_attitude_target(seq=nxt(), time_boot_ms=boot_ms, q=bridge.euler_to_quaternion(target_roll, 0.0, 0.0), thrust=thrust))
        add(t_s, bridge.encode_position_target_local_ned(seq=nxt(), time_boot_ms=boot_ms, vx=1.0, vy=0.0, vz=0.0))
        add(t_s, bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=boot_ms, xacc=0, yacc=0, zacc=zacc))

    cap_path = tmp_path / "cap_w19.json"
    cap_path.write_text(bridge.dumps_capture_json(frames, synthetic=True), encoding="utf-8")

    # 1. Strip keeps POSITION_TARGET_LOCAL_NED (85)
    stripped_path = tmp_path / "cap_w19_stripped.json"
    receipt = blackbox.strip_capture(cap_path, stripped_path)
    assert receipt["output_frames"] == len(frames)
    assert receipt["stripped_frames"] == 0

    # 2. Inspect recognizes POSITION_TARGET_LOCAL_NED and computes max_attitude_tracking_error_deg
    insp = blackbox.inspect_capture(stripped_path)
    assert "POSITION_TARGET_LOCAL_NED" in insp["wire_summary"]["known_msgids"]
    tb = insp["telemetry_bounds"]
    assert tb["max_attitude_tracking_error_deg"] == pytest.approx(24.0, abs=1e-2)
    assert tb["attitude_target_max_thrust"] == pytest.approx(0.86)
    assert tb["imu_max_accel_g"] == pytest.approx(2.1)

    # 3. Evaluate CLI wires all 3 new opt-in gates
    rc_eval = blackbox.main([
        "evaluate",
        str(stripped_path),
        "--sample-hz", "2.0",
        "--probe-forward", "0.5",
        "--max-attitude-target-thrust", "0.75",
        "--max-attitude-tracking-error-deg", "15.0",
        "--max-imu-accel-g", "1.8",
        "--json",
    ])
    assert rc_eval == 0
    ev_out = json.loads(capsys.readouterr().out)
    assert ev_out["passed_decisions"] == 2
    assert ev_out["clamped_decisions"] == 3
    assert ev_out["reason_counts"]["attitude_target_thrust_high"] == 1
    assert ev_out["reason_counts"]["attitude_tracking_error_high"] == 1
    assert ev_out["reason_counts"]["imu_accel_high"] == 1

    # Invalid CLI values fail cleanly with exit 2
    for bad_args in (
        ["--max-attitude-target-thrust", "0"],
        ["--max-attitude-target-thrust", "1.1"],
        ["--max-attitude-target-thrust", "-0.1"],
        ["--max-attitude-target-thrust", "nan"],
        ["--max-attitude-tracking-error-deg", "0"],
        ["--max-attitude-tracking-error-deg", "181"],
        ["--max-attitude-tracking-error-deg", "inf"],
        ["--max-imu-accel-g", "0"],
        ["--max-imu-accel-g", "-1.0"],
        ["--max-imu-accel-g", "1e400"],
    ):
        assert blackbox.main(["evaluate", str(stripped_path), *bad_args]) == 2
        _ = capsys.readouterr()

    # 4. Gate suite supports all 3 new keys and rejects invalid types/ranges
    suite_dir = tmp_path / "suite_w19"
    suite_dir.mkdir()
    (suite_dir / "cap.json").write_text(stripped_path.read_text(encoding="utf-8"), encoding="utf-8")
    good_suite = suite_dir / "suite.json"
    good_suite.write_text(
        json.dumps({
            "schema": "follow-me-blackbox-gate-suite/1",
            "cases": [{
                "id": "w19_wind_authority_imu",
                "capture": "cap.json",
                "gates": {
                    "sample_hz": 2.0,
                    "probe_forward": 0.5,
                    "max_attitude_target_thrust": 0.75,
                    "max_attitude_tracking_error_deg": 15.0,
                    "max_imu_accel_g": 1.8,
                },
                "expect": {
                    "require_reasons": [
                        "attitude_target_thrust_high",
                        "attitude_tracking_error_high",
                        "imu_accel_high",
                    ],
                    "min_passed_decisions": 2,
                    "min_clamped_decisions": 3,
                },
            }],
        }),
        encoding="utf-8",
    )
    assert blackbox.main(["gate", str(good_suite), "--json"]) == 0
    gate_report = json.loads(capsys.readouterr().out)
    assert gate_report["passed"] is True

    for bad_gates in (
        {"max_attitude_target_thrust": True},
        {"max_attitude_target_thrust": 1.5},
        {"max_attitude_target_thrust": 0.0},
        {"max_attitude_tracking_error_deg": False},
        {"max_attitude_tracking_error_deg": 180.5},
        {"max_imu_accel_g": True},
        {"max_imu_accel_g": -0.2},
    ):
        bad_suite = suite_dir / "bad_suite.json"
        bad_suite.write_text(
            json.dumps({
                "schema": "follow-me-blackbox-gate-suite/1",
                "cases": [{"id": "bad", "capture": "cap.json", "gates": bad_gates}],
            }),
            encoding="utf-8",
        )
        assert blackbox.main(["gate", str(bad_suite)]) == 2
        _ = capsys.readouterr()


def test_wave19_r1_inspect_attitude_tracking_error_requires_fresh_pair(tmp_path: Path) -> None:
    """inspect_capture() delegates tracking error to adapter freshness so RF gaps cannot fabricate spikes."""
    def _roll_q(roll_deg: float) -> tuple[float, float, float, float]:
        half = math.radians(roll_deg) * 0.5
        return (math.cos(half), math.sin(half), 0.0, 0.0)

    # Case 1: ATTITUDE and ATTITUDE_TARGET separated by > DEFAULT_STALE_AFTER_S -> None
    stale_gap = bridge.DEFAULT_STALE_AFTER_S + 3.0
    sep_frames = [
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_attitude(seq=0, time_boot_ms=1000, roll=0.0, pitch=0.0, yaw=0.0),
        ),
        bridge.CapturedFrame(
            stale_gap,
            "in",
            bridge.encode_attitude_target(
                seq=1,
                time_boot_ms=int((stale_gap + 1.0) * 1000),
                q=_roll_q(90.0),
                thrust=0.5,
            ),
        ),
    ]
    sep_path = tmp_path / "separated_pair.json"
    sep_path.write_text(bridge.dumps_capture_json(sep_frames, synthetic=True), encoding="utf-8")
    sep_insp = blackbox.inspect_capture(sep_path)
    assert sep_insp["telemetry_bounds"]["max_attitude_tracking_error_deg"] is None

    # Case 2: Matched pair before RF gap, then matched 90 deg pair after gap with ATTITUDE arriving
    # first (and another gap with ATTITUDE_TARGET arriving first) -> must stay ~0 deg, not 90 deg.
    gap_frames = [
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_attitude(seq=0, time_boot_ms=1000, roll=0.0, pitch=0.0, yaw=0.0),
        ),
        bridge.CapturedFrame(
            0.0,
            "in",
            bridge.encode_attitude_target(seq=1, time_boot_ms=1000, q=_roll_q(0.0), thrust=0.5),
        ),
        # Gap > DEFAULT_STALE_AFTER_S: ATTITUDE(t=10.0) precedes ATTITUDE_TARGET(t=10.0)
        bridge.CapturedFrame(
            10.0,
            "in",
            bridge.encode_attitude(
                seq=2, time_boot_ms=11000, roll=math.radians(90.0), pitch=0.0, yaw=0.0
            ),
        ),
        bridge.CapturedFrame(
            10.0,
            "in",
            bridge.encode_attitude_target(seq=3, time_boot_ms=11000, q=_roll_q(90.0), thrust=0.5),
        ),
        # Second gap > DEFAULT_STALE_AFTER_S: ATTITUDE_TARGET(t=20.0) precedes ATTITUDE(t=20.0)
        bridge.CapturedFrame(
            20.0,
            "in",
            bridge.encode_attitude_target(seq=4, time_boot_ms=21000, q=_roll_q(45.0), thrust=0.5),
        ),
        bridge.CapturedFrame(
            20.0,
            "in",
            bridge.encode_attitude(
                seq=5, time_boot_ms=21000, roll=math.radians(45.0), pitch=0.0, yaw=0.0
            ),
        ),
    ]
    gap_path = tmp_path / "rf_gap_pair.json"
    gap_path.write_text(bridge.dumps_capture_json(gap_frames, synthetic=True), encoding="utf-8")
    gap_insp = blackbox.inspect_capture(gap_path)
    assert gap_insp["telemetry_bounds"]["max_attitude_tracking_error_deg"] == pytest.approx(
        0.0, abs=1e-3
    )


# ---- Wave 20: fail-closed `blackbox sweep DIR` campaign CLI ----


def _make_sweep_capture_frames(
    *,
    rc_ch1_step1: int = 1500,
    zacc_step1: int = -1000,
    health_step1: int | None = None,
    signing: bridge.MavlinkSigning | None = None,
) -> list[bridge.CapturedFrame]:
    mask = bridge.CORE_SENSOR_HEALTH_MASK
    seq = 0

    def nxt() -> int:
        nonlocal seq
        val = seq & 0xFF
        seq += 1
        return val

    frames: list[bridge.CapturedFrame] = []
    for step_idx, t_s in enumerate((0.0, 0.5, 1.0)):
        boot_ms = int((t_s + 1.0) * 1000)
        ch1 = rc_ch1_step1 if step_idx == 1 else 1500
        zacc = zacc_step1 if step_idx == 1 else -1000
        health = (health_step1 if health_step1 is not None else mask) if step_idx == 1 else mask
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x89, signing=signing),
            )
        )
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_local_position_ned(
                    seq=nxt(),
                    time_boot_ms=boot_ms,
                    x=0.0,
                    y=0.0,
                    z=-5.0,
                    vx=0.0,
                    vy=0.0,
                    vz=0.0,
                    signing=signing,
                ),
            )
        )
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_altitude(
                    seq=nxt(),
                    time_usec=boot_ms * 1000,
                    altitude_relative=5.0,
                    compid=190,
                    signing=signing,
                ),
            )
        )
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_sys_status(
                    seq=nxt(),
                    onboard_control_sensors_present=mask,
                    onboard_control_sensors_enabled=mask,
                    onboard_control_sensors_health=health,
                    voltage_battery=15800,
                    battery_remaining=88,
                    signing=signing,
                ),
            )
        )
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_rc_channels(
                    seq=nxt(),
                    time_boot_ms=boot_ms,
                    channels=[ch1, 1500, 1500, 1500, 1500, 1100],
                    chancount=6,
                    signing=signing,
                ),
            )
        )
        frames.append(
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_scaled_imu(
                    seq=nxt(),
                    time_boot_ms=boot_ms,
                    xacc=0,
                    yacc=0,
                    zacc=zacc,
                    signing=signing,
                ),
            )
        )
    return frames


def test_wave20_sweep_happy_path_schema_node_parity_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`blackbox sweep DIR` emits standard follow-me-blackbox-gate/1 validated by JS validateGate()."""
    cap_dir = tmp_path / "captures"
    cap_dir.mkdir()
    _write_capture(cap_dir / "03_imu_spike.json", _make_sweep_capture_frames(zacc_step1=-1900))
    _write_capture(cap_dir / "01_nominal.json", _make_sweep_capture_frames())
    _write_capture(cap_dir / "02_stick_override.json", _make_sweep_capture_frames(rc_ch1_step1=1750))

    out_report = tmp_path / "reports" / "sweep_gate.json"
    rc = blackbox.main(
        [
            "sweep",
            str(cap_dir),
            "--sample-hz",
            "2.0",
            "--probe-forward",
            "0.5",
            "--pilot-stick-deadband-us",
            "100",
            "--max-imu-accel-g",
            "1.5",
            "--forbid-reason",
            "telemetry_stale",
            "--min-passed-decisions",
            "2",
            "--require-no-escalation",
            "--output",
            str(out_report),
            "--json",
            "--fail-on-fail",
        ]
    )
    assert rc == 0
    stdout_text = capsys.readouterr().out
    report = json.loads(stdout_text)
    file_report = json.loads(out_report.read_text(encoding="utf-8"))
    assert report == file_report

    # Exact 8-key root & exact 12-key per-case schema matching follow-me-blackbox-gate/1
    assert set(report.keys()) == {
        "schema",
        "synthetic",
        "flight_ready",
        "passed",
        "total_cases",
        "passed_cases",
        "failed_cases",
        "cases",
    }
    assert report["schema"] == blackbox.GATE_SCHEMA
    assert report["synthetic"] is True
    assert report["flight_ready"] is False
    assert report["passed"] is True
    assert report["total_cases"] == 3
    assert report["passed_cases"] == 3
    assert report["failed_cases"] == 0
    # Lexicographical order by filename stem
    assert [c["id"] for c in report["cases"]] == [
        "01_nominal",
        "02_stick_override",
        "03_imu_spike",
    ]
    expected_case_keys = {
        "id",
        "passed",
        "failures",
        "framing_errors",
        "signature_errors",
        "unknown_msgid_count",
        "total_decisions",
        "passed_decisions",
        "clamped_decisions",
        "escalated_decisions",
        "reason_counts",
        "baseline_identical",
    }
    for case in report["cases"]:
        assert set(case.keys()) == expected_case_keys
        assert case["passed"] is True
        assert case["failures"] == []
        assert case["baseline_identical"] is None
    assert report["cases"][0]["clamped_decisions"] == 0
    assert report["cases"][1]["reason_counts"] == {"pilot_stick_override": 1}
    assert report["cases"][2]["reason_counts"] == {"imu_accel_high": 1}

    # Zero host-path leaks anywhere in JSON output
    for forbidden_str in (str(tmp_path), "/workspace", "/tmp", "/home/"):
        assert forbidden_str not in stdout_text

    # Human text mode formats via _format_gate_text cleanly
    rc_txt = blackbox.main(["sweep", str(cap_dir), "--sample-hz", "2.0"])
    assert rc_txt == 0
    txt_out = capsys.readouterr().out
    assert "schema=follow-me-blackbox-gate/1" in txt_out
    assert "[PASS] 01_nominal" in txt_out
    assert str(tmp_path) not in txt_out

    # Fail-on-fail contract: report-only exits 0, --fail-on-fail exits 1, both write --output
    fail_out = tmp_path / "fail_report.json"
    fail_args = [
        "sweep",
        str(cap_dir),
        "--sample-hz",
        "2.0",
        "--pilot-stick-deadband-us",
        "100",
        "--max-imu-accel-g",
        "1.5",
        "--forbid-reason",
        "imu_accel_high",
        "--output",
        str(fail_out),
        "--json",
    ]
    assert blackbox.main(fail_args) == 0
    rep_report_only = json.loads(capsys.readouterr().out)
    assert rep_report_only["passed"] is False
    assert rep_report_only["passed_cases"] == 2
    assert rep_report_only["failed_cases"] == 1
    assert rep_report_only["cases"][2]["passed"] is False
    assert any("imu_accel_high" in f for f in rep_report_only["cases"][2]["failures"])
    assert str(tmp_path) not in json.dumps(rep_report_only)

    fail_out2 = tmp_path / "fail_report2.json"
    assert blackbox.main([*fail_args[:-3], "--output", str(fail_out2), "--json", "--fail-on-fail"]) == 1
    rep_fail_mode = json.loads(capsys.readouterr().out)
    assert rep_fail_mode == rep_report_only
    assert json.loads(fail_out2.read_text(encoding="utf-8")) == rep_report_only

    # Validate emitted JSON directly against site/assets/audit-files.js validateGate()!
    repo_root = Path(__file__).resolve().parents[1]
    audit_files_js = repo_root / "site" / "assets" / "audit-files.js"
    node_script = (
        f"import {{ parseStrictAuditText, classifyAuditPayload }} from {json.dumps(audit_files_js.as_uri())};\n"
        "import { readFileSync } from 'node:fs';\n"
        "for (const p of process.argv.slice(1)) {\n"
        "  const parsed = parseStrictAuditText(readFileSync(p, 'utf8'));\n"
        "  const classified = classifyAuditPayload(parsed);\n"
        "  if (classified.kind !== 'gate') throw new Error('expected gate kind');\n"
        "}\n"
        "console.log('JS_GATE_VALID');\n"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", node_script, str(out_report), str(fail_out2)],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert "JS_GATE_VALID" in proc.stdout


def test_wave20_sweep_baseline_dir_expectations_and_policy_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`sweep` supports --baseline-dir parity, --float-tol, escalations, signing, and --envelope-file."""
    cap_dir = tmp_path / "caps"
    base_dir = tmp_path / "baselines"
    cap_dir.mkdir()
    base_dir.mkdir()

    key_hex = "ab" * 32
    key_file = tmp_path / "signing.key"
    key_file.write_text(key_hex + "\n", encoding="utf-8")
    signing = bridge.MavlinkSigning(bytes.fromhex(key_hex), link_id=1, initial_timestamp=1)

    c1 = _write_capture(cap_dir / "alpha.json", _make_sweep_capture_frames(signing=signing))
    c2 = _write_capture(
        cap_dir / "beta.json",
        _make_sweep_capture_frames(
            health_step1=bridge.CORE_SENSOR_HEALTH_MASK
            & ~bridge.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE,
            signing=signing,
        ),
    )

    env_file = tmp_path / "env.json"
    env_file.write_text(
        json.dumps(
            {
                "schema": "follow-me-safety-envelope/1",
                "max_radius_m": 40.0,
                "min_altitude_m": 1.0,
                "max_altitude_m": 25.0,
                "home_east_m": 0.0,
                "home_north_m": 0.0,
            }
        ),
        encoding="utf-8",
    )

    # Generate matching baseline audits via evaluate_capture
    for cid, cpath in (("alpha", c1), ("beta", c2)):
        audit = blackbox.evaluate_capture(
            cpath,
            sample_hz=2.0,
            probe_forward=0.5,
            envelope_file=env_file,
            require_sensor_health_mask=bridge.CORE_SENSOR_HEALTH_MASK,
            signing_key_file=key_file,
            include_decisions=True,
        )
        (base_dir / f"{cid}.json").write_text(json.dumps(audit), encoding="utf-8")

    # Matching baseline dir passes with baseline_identical=True on every case
    rc_ok = blackbox.main(
        [
            "sweep",
            str(cap_dir),
            "--sample-hz",
            "2.0",
            "--probe-forward",
            "0.5",
            "--envelope-file",
            str(env_file),
            "--require-sensor-health-mask",
            f"0x{bridge.CORE_SENSOR_HEALTH_MASK:08X}",
            "--signing-key-file",
            str(key_file),
            "--baseline-dir",
            str(base_dir),
            "--float-tol",
            "1e-6",
            "--max-clamped",
            "1",
            "--max-unknown-msgids",
            "0",
            "--json",
            "--fail-on-fail",
        ]
    )
    assert rc_ok == 0
    rep_ok = json.loads(capsys.readouterr().out)
    assert rep_ok["passed"] is True
    assert all(c["baseline_identical"] is True for c in rep_ok["cases"])

    # Changing policy so beta no longer matches baseline fails cleanly with exit 1 under --fail-on-fail
    rc_div = blackbox.main(
        [
            "sweep",
            str(cap_dir),
            "--sample-hz",
            "2.0",
            "--probe-forward",
            "0.5",
            "--envelope-file",
            str(env_file),
            "--signing-key-file",
            str(key_file),
            "--baseline-dir",
            str(base_dir),
            "--json",
            "--fail-on-fail",
        ]
    )
    assert rc_div == 1
    rep_div = json.loads(capsys.readouterr().out)
    assert rep_div["cases"][0]["baseline_identical"] is True
    assert rep_div["cases"][1]["baseline_identical"] is False
    assert rep_div["cases"][1]["passed"] is False

    # Escalation assertions: --probe-request-return-home + --escalate-return-home triggers escalations
    rc_esc_fail = blackbox.main(
        [
            "sweep",
            str(cap_dir),
            "--sample-hz",
            "2.0",
            "--probe-request-return-home",
            "--escalate-return-home",
            "--signing-key-file",
            str(key_file),
            "--require-no-escalation",
            "--json",
            "--fail-on-fail",
        ]
    )
    assert rc_esc_fail == 1
    rep_esc = json.loads(capsys.readouterr().out)
    assert rep_esc["failed_cases"] == 2
    assert all(c["escalated_decisions"] >= 1 for c in rep_esc["cases"])

    rc_esc_ok = blackbox.main(
        [
            "sweep",
            str(cap_dir),
            "--sample-hz",
            "2.0",
            "--probe-request-return-home",
            "--escalate-return-home",
            "--signing-key-file",
            str(key_file),
            "--max-escalations",
            "3",
            "--require-reason",
            "mission_rtl_requested",
            "--min-clamped",
            "1",
            "--json",
            "--fail-on-fail",
        ]
    )
    assert rc_esc_ok == 0
    _ = capsys.readouterr()

    # Mutually exclusive flags & invalid CLI bounds exit 2
    for bad_argv in (
        ["sweep", str(cap_dir), "--require-no-escalation", "--max-escalations", "0"],
        ["sweep", str(cap_dir), "--envelope-file", str(env_file), "--max-radius-m", "50"],
        ["sweep", str(cap_dir), "--max-clamped", "-1"],
        ["sweep", str(cap_dir), "--min-clamped", "-1"],
        ["sweep", str(cap_dir), "--max-escalations", "-1"],
        ["sweep", str(cap_dir), "--max-framing-errors", "-1"],
        ["sweep", str(cap_dir), "--max-signature-errors", "-1"],
        ["sweep", str(cap_dir), "--max-unknown-msgids", "-1"],
        ["sweep", str(cap_dir), "--min-passed-decisions", "-1"],
        ["sweep", str(cap_dir), "--float-tol", "-0.01"],
        ["sweep", str(cap_dir), "--float-tol", "nan"],
        ["sweep", str(cap_dir), "--require-reason", ""],
        ["sweep", str(cap_dir), "--forbid-reason", ""],
    ):
        assert blackbox.main(bad_argv) == 2, f"expected exit 2 for {bad_argv}"
        _ = capsys.readouterr()

    # Missing baseline for one case fails closed (exit 2)
    (base_dir / "beta.json").unlink()
    assert blackbox.main(["sweep", str(cap_dir), "--baseline-dir", str(base_dir)]) == 2
    _ = capsys.readouterr()

    # --baseline-dir equal to capture_dir fails closed (exit 2)
    assert blackbox.main(["sweep", str(cap_dir), "--baseline-dir", str(cap_dir)]) == 2
    _ = capsys.readouterr()


def test_wave20_sweep_fail_closed_directory_and_overlap_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject symlinks, FIFOs, subdirs, stray files, invalid stems, > 32 cap, surrogates, and output overlaps."""
    good_frames = _make_sweep_capture_frames()

    # 1. Empty / nonexistent / regular-file / NUL / surrogate capture_dir
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    reg_file = _write_capture(tmp_path / "single.json", good_frames)
    for bad_dir in ("", "bad\x00dir", "bad\udcffdir", str(tmp_path / "missing"), str(reg_file), str(empty_dir)):
        with pytest.raises(blackbox.BlackboxError):
            blackbox.sweep_capture_dir(bad_dir)

    # 2. Symlink capture_dir & symlink ancestor (including via '..')
    real_dir = tmp_path / "real_caps"
    real_dir.mkdir()
    _write_capture(real_dir / "ok.json", good_frames)
    sym_dir = tmp_path / "sym_caps"
    sym_dir.symlink_to(real_dir)
    nested_real = tmp_path / "parent_real" / "caps"
    nested_real.mkdir(parents=True)
    _write_capture(nested_real / "ok.json", good_frames)
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(tmp_path / "parent_real")

    for bad_sym in (sym_dir, sym_parent / "caps", f"{sym_parent}/../real_caps"):
        assert blackbox.main(["sweep", str(bad_sym)]) == 2
        _ = capsys.readouterr()

    # 3. Symlink entry, subdirectory, FIFO, stray non-.json, uppercase .JSON, invalid stems
    outside_cap = _write_capture(tmp_path / "outside.json", good_frames)

    def _fresh_dir(name: str) -> Path:
        d = tmp_path / name
        d.mkdir()
        _write_capture(d / "good.json", good_frames)
        return d

    d_sym_entry = _fresh_dir("d_sym_entry")
    (d_sym_entry / "linked.json").symlink_to(outside_cap)

    d_subdir = _fresh_dir("d_subdir")
    (d_subdir / "sub").mkdir()

    d_stray = _fresh_dir("d_stray")
    (d_stray / "readme.txt").write_text("stray", encoding="utf-8")

    d_upper = _fresh_dir("d_upper")
    _write_capture(d_upper / "UPPER.JSON", good_frames)

    d_bad_stem_space = _fresh_dir("d_bad_space")
    _write_capture(d_bad_stem_space / "bad name.json", good_frames)

    d_bad_stem_dot = _fresh_dir("d_bad_dot")
    _write_capture(d_bad_stem_dot / "..json", good_frames)

    d_bad_stem_empty = _fresh_dir("d_bad_empty")
    _write_capture(d_bad_stem_empty / ".json", good_frames)

    d_bad_stem_long = _fresh_dir("d_bad_long")
    _write_capture(d_bad_stem_long / ("a" * 65 + ".json"), good_frames)

    d_fifo = _fresh_dir("d_fifo")
    if hasattr(os, "mkfifo"):
        os.mkfifo(d_fifo / "pipe.json")

    for hostile_dir in (
        d_sym_entry,
        d_subdir,
        d_stray,
        d_upper,
        d_bad_stem_space,
        d_bad_stem_dot,
        d_bad_stem_empty,
        d_bad_stem_long,
        *([d_fifo] if hasattr(os, "mkfifo") else []),
    ):
        out_probe = tmp_path / f"should_not_exist_{hostile_dir.name}.json"
        rc = blackbox.main(["sweep", str(hostile_dir), "--output", str(out_probe)])
        assert rc == 2, f"expected exit 2 for {hostile_dir.name}"
        assert not out_probe.exists()
        _ = capsys.readouterr()

    # 4. > MAX_GATE_CASES (33 captures) fails closed
    d_many = tmp_path / "d_33"
    d_many.mkdir()
    for i in range(blackbox.MAX_GATE_CASES + 1):
        _write_capture(d_many / f"c{i:02d}.json", good_frames)
    assert blackbox.main(["sweep", str(d_many)]) == 2
    _ = capsys.readouterr()

    # 5. Unsafe --baseline-dir entries (symlink entry, stray file, subdir, forbidden privacy key)
    b_sym = tmp_path / "b_sym"
    b_sym.mkdir()
    (b_sym / "ok.json").symlink_to(outside_cap)
    b_stray = tmp_path / "b_stray"
    b_stray.mkdir()
    base_audit = blackbox.evaluate_capture(real_dir / "ok.json", sample_hz=2.0)
    (b_stray / "ok.json").write_text(json.dumps(base_audit), encoding="utf-8")
    (b_stray / "notes.txt").write_text("stray", encoding="utf-8")
    b_priv = tmp_path / "b_priv"
    b_priv.mkdir()
    (b_priv / "ok.json").write_text(
        json.dumps({**base_audit, "reason_counts": {"uid": 1}}), encoding="utf-8"
    )
    for bad_base in (sym_dir, b_sym, b_stray, b_priv):
        assert blackbox.main(["sweep", str(real_dir), "--baseline-dir", str(bad_base)]) == 2
        _ = capsys.readouterr()

    # 6. Non-UTF-8 surrogateescape filename inside capture_dir rejected cleanly (no UnicodeEncodeError!)
    d_surr = _fresh_dir("d_surr")
    try:
        raw_path = os.path.join(os.fsencode(str(d_surr)), b"bad\xff.json")
        with open(raw_path, "wb") as fh:
            fh.write(b"{}")
        created_surr = True
    except OSError:
        created_surr = False
    if created_surr:
        rc_surr = blackbox.main(["sweep", str(d_surr)])
        err_surr = capsys.readouterr().err
        assert rc_surr == 2
        assert "Traceback" not in err_surr

    # 7. Upfront --output overlap protection: inside capture_dir, nested subdir inside capture_dir,
    #    inside baseline_dir, hardlink to capture/baseline, colliding with envelope/signing key, symlink
    valid_base = tmp_path / "valid_base"
    valid_base.mkdir()
    (valid_base / "ok.json").write_text(json.dumps(base_audit), encoding="utf-8")

    cap_hardlink = tmp_path / "ok_hardlink.json"
    os.link(real_dir / "ok.json", cap_hardlink)
    base_hardlink = tmp_path / "base_hardlink.json"
    os.link(valid_base / "ok.json", base_hardlink)
    env_file = tmp_path / "sweep_env.json"
    env_file.write_text(json.dumps({"schema": "follow-me-safety-envelope/1"}), encoding="utf-8")
    key_file = tmp_path / "sweep_key.txt"
    key_file.write_text(("cd" * 32) + "\n", encoding="utf-8")
    sym_out = tmp_path / "sym_out.json"
    sym_out.symlink_to(tmp_path / "sym_out_target.json")

    nested_cap_out = real_dir / "new_nested" / "report.json"
    nested_base_out = valid_base / "new_nested" / "report.json"
    for bad_out in (
        real_dir / "report.json",
        real_dir / "ok.json",
        nested_cap_out,
        valid_base / "report.json",
        valid_base / "ok.json",
        nested_base_out,
        cap_hardlink,
        base_hardlink,
        env_file,
        key_file,
        sym_out,
    ):
        rc = blackbox.main(
            [
                "sweep",
                str(real_dir),
                "--baseline-dir",
                str(valid_base),
                "--envelope-file",
                str(env_file),
                "--signing-key-file",
                str(key_file),
                "--signing-accept-unsigned",
                "--output",
                str(bad_out),
            ]
        )
        assert rc == 2, f"sweep allowed --output overlap with {bad_out}"
        _ = capsys.readouterr()
    assert not (real_dir / "new_nested").exists()
    assert not (valid_base / "new_nested").exists()
    assert json.loads((real_dir / "ok.json").read_text(encoding="utf-8"))["schema"] == "follow-me-mavlink-capture/1"

    # 8. Non-POSIX fallback (_SUPPORTS_DIR_FD = False) passes valid dir and still rejects symlink/stray
    monkeypatch.setattr(blackbox, "_SUPPORTS_DIR_FD", False)
    fb_rep = blackbox.sweep_capture_dir(real_dir, sample_hz=2.0, baseline_dir=valid_base)
    assert fb_rep["passed"] is True
    assert fb_rep["cases"][0]["baseline_identical"] is True
    with pytest.raises(blackbox.BlackboxError):
        blackbox.sweep_capture_dir(d_sym_entry)
    with pytest.raises(blackbox.BlackboxError):
        blackbox.sweep_capture_dir(d_stray)

    # 9. Oversized capture rejected inside sweep_capture_dir
    monkeypatch.setattr(blackbox, "_SUPPORTS_DIR_FD", True)
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", 32)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.sweep_capture_dir(real_dir)


def test_wave20_sweep_policy_flag_parity_numeric_flags_and_dot_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`sweep` shares 100% of evaluation policy flags with `evaluate` and supports relative '.' dir."""
    parser = blackbox.build_parser()
    sub_choices = next(
        a.choices
        for a in parser._actions
        if hasattr(a, "choices") and isinstance(a.choices, dict) and "sweep" in a.choices
    )
    eval_opts = {
        opt for act in sub_choices["evaluate"]._actions for opt in act.option_strings
    }
    sweep_opts = {
        opt for act in sub_choices["sweep"]._actions for opt in act.option_strings
    }
    assert (eval_opts - {"--schedule", "--include-decisions"}) <= sweep_opts

    numeric_flags = blackbox._collect_numeric_flags(parser)
    for flag in (
        "--max-framing-errors",
        "--max-signature-errors",
        "--max-unknown-msgids",
        "--min-passed-decisions",
        "--max-clamped",
        "--min-clamped",
        "--max-escalations",
        "--float-tol",
        "--max-attitude-target-thrust",
        "--max-attitude-tracking-error-deg",
        "--max-imu-accel-g",
        "--require-sensor-health-mask",
    ):
        assert flag in numeric_flags, flag

    # Relative '.' directory sweep works when --output is outside '.' and rejects --output inside '.'
    dot_dir = tmp_path / "dot_caps"
    dot_dir.mkdir()
    _write_capture(dot_dir / "one.json", _make_sweep_capture_frames())
    outside_out = tmp_path / "dot_report.json"
    monkeypatch.chdir(dot_dir)
    assert blackbox.main(["sweep", ".", "--output", "inside.json"]) == 2
    _ = capsys.readouterr()
    assert blackbox.main(["sweep", ".", "--output", str(outside_out), "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["passed"] is True
    assert [c["id"] for c in rep["cases"]] == ["one"]


def test_wave20_r1_sweep_regex_hidden_case_collision_types_wire_thresholds_and_streaming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round 1 hardening: \\A..\\Z fullmatch, hidden/case-colliding stems, API types, wire thresholds, and 1-by-1 streaming."""
    good_frames = _make_sweep_capture_frames()

    # 1. Trailing-newline regex bypass ("ok\n.json" & 64*'a'+"\n.json") rejected in BOTH sweep & gate suite
    for bad_id in ("ok\n", ("a" * 64) + "\n"):
        d_nl = tmp_path / f"nl_{len(bad_id)}"
        d_nl.mkdir()
        _write_capture(d_nl / f"{bad_id}.json", good_frames)
        with pytest.raises(blackbox.BlackboxError, match="invalid case id stem"):
            blackbox.sweep_capture_dir(d_nl)

        suite_dir = tmp_path / f"suite_nl_{len(bad_id)}"
        suite_dir.mkdir()
        _write_capture(suite_dir / "cap.json", good_frames)
        suite_path = suite_dir / "suite.json"
        suite_path.write_text(
            json.dumps(
                {
                    "schema": blackbox.GATE_SUITE_SCHEMA,
                    "cases": [{"id": bad_id, "capture": "cap.json"}],
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(blackbox.BlackboxError, match=r"cases\[0\]\.id"):
            blackbox.run_gate_suite(suite_path)

    # 2. Hidden dotfiles, case-colliding stems, and non-str/Path dir arguments rejected fail-closed
    for bad_name in (".hidden.json", "...json", "._01.json"):
        d_hid = tmp_path / f"hid_{bad_name.replace('.', '_')}"
        d_hid.mkdir()
        _write_capture(d_hid / bad_name, good_frames)
        with pytest.raises(blackbox.BlackboxError, match="hidden|invalid"):
            blackbox.sweep_capture_dir(d_hid)

    d_case = tmp_path / "case_collide"
    d_case.mkdir()
    _write_capture(d_case / "Alpha.json", good_frames)
    _write_capture(d_case / "alpha.json", good_frames)
    if len(list(d_case.iterdir())) == 2:
        with pytest.raises(blackbox.BlackboxError, match="case-colliding|duplicate"):
            blackbox.sweep_capture_dir(d_case)

    valid_dir = tmp_path / "valid_r1"
    valid_dir.mkdir()
    _write_capture(valid_dir / "ok.json", good_frames)
    for bad_dir_arg in (None, 123, ["a"]):
        with pytest.raises(blackbox.BlackboxError, match="str or Path"):
            blackbox.sweep_capture_dir(bad_dir_arg)  # type: ignore[arg-type]
    for bad_base_arg in (123, ["a"]):
        with pytest.raises(blackbox.BlackboxError, match="str or Path"):
            blackbox.sweep_capture_dir(valid_dir, baseline_dir=bad_base_arg)  # type: ignore[arg-type]

    # POSIX leading '//' absolute directory path opens cleanly without leaking FDs
    dbl_slash = "//" + str(valid_dir).lstrip("/")
    rep_dbl = blackbox.sweep_capture_dir(dbl_slash, sample_hz=2.0)
    assert rep_dbl["passed"] is True

    # 3. Python-API bool and non-sequence type rejections on sweep_capture_dir()
    bad_kwargs_list: list[dict[str, object]] = [
        {"max_framing_errors": True},
        {"max_signature_errors": False},
        {"max_unknown_msgids": True},
        {"min_passed_decisions": True},
        {"max_clamped": False},
        {"min_clamped": True},
        {"max_escalations": True},
        {"float_tol": True},
        {"require_no_escalation": 1},
        {"require_reasons": 123},
        {"forbid_reasons": {"a"}},
        {"require_reasons": {"a": 1}},
    ]
    for bad_kwargs in bad_kwargs_list:
        with pytest.raises(blackbox.BlackboxError):
            blackbox.sweep_capture_dir(valid_dir, **bad_kwargs)  # type: ignore[arg-type]

    # 4. Framing-error and signature-error threshold failures (exit 1 with --fail-on-fail)
    d_frame_err = tmp_path / "frame_err_dir"
    d_frame_err.mkdir()
    bad_wire = good_frames + [bridge.CapturedFrame(1.2, "in", b"\xfd\x01\x00")]
    _write_capture(d_frame_err / "bad_crc.json", bad_wire)
    rc_fe = blackbox.main(
        ["sweep", str(d_frame_err), "--max-framing-errors", "0", "--fail-on-fail", "--json"]
    )
    assert rc_fe == 1
    rep_fe = json.loads(capsys.readouterr().out)
    assert rep_fe["passed"] is False
    assert rep_fe["cases"][0]["framing_errors"] >= 1
    assert any("framing_errors" in f for f in rep_fe["cases"][0]["failures"])

    d_sig_err = tmp_path / "sig_err_dir"
    d_sig_err.mkdir()
    _write_capture(d_sig_err / "unsigned_cap.json", good_frames)
    key_hex = "11" * 32
    rc_se = blackbox.main(
        [
            "sweep",
            str(d_sig_err),
            "--signing-key-hex",
            key_hex,
            "--max-signature-errors",
            "0",
            "--fail-on-fail",
            "--json",
        ]
    )
    assert rc_se == 1
    rep_se = json.loads(capsys.readouterr().out)
    assert rep_se["passed"] is False
    assert rep_se["cases"][0]["signature_errors"] >= 1
    assert any("signature_errors" in f for f in rep_se["cases"][0]["failures"])

    # 5. Upfront validation fails BEFORE reading corrupt capture bodies
    d_corrupt = tmp_path / "corrupt_upfront"
    d_corrupt.mkdir()
    (d_corrupt / "broken.json").write_text("not valid json{", encoding="utf-8")
    d_base_missing = tmp_path / "base_missing"
    d_base_missing.mkdir()
    (d_base_missing / "other.json").write_text("not valid json{", encoding="utf-8")

    # 5a. Output overlap caught upfront before reading broken.json
    with pytest.raises(blackbox.BlackboxError, match="must not be inside|must be distinct"):
        blackbox.sweep_capture_dir(d_corrupt, output_path=d_corrupt / "out.json")
    # 5b. Missing baseline coverage caught upfront before reading broken.json or other.json
    with pytest.raises(blackbox.BlackboxError, match="missing baseline audit"):
        blackbox.sweep_capture_dir(d_corrupt, baseline_dir=d_base_missing)
    # 5c. Invalid policy parameters caught upfront before reading broken.json
    with pytest.raises(blackbox.BlackboxError, match="--sample-hz"):
        blackbox.sweep_capture_dir(d_corrupt, sample_hz=0.0)
    with pytest.raises(blackbox.BlackboxError, match="max_tilt_deg"):
        blackbox.sweep_capture_dir(d_corrupt, max_tilt_deg=-1.0)

    # 6. True sequential 1-by-1 streaming (interleaved read -> eval per capture, never preloaded)
    d_stream = tmp_path / "stream_order"
    d_stream.mkdir()
    for cid in ("01_a", "02_b", "03_c"):
        _write_capture(d_stream / f"{cid}.json", good_frames)

    events: list[str] = []
    orig_read = blackbox._read_and_parse_sweep_capture
    orig_eval = blackbox._evaluate_capture_core

    def _spy_read(norm_dir, dir_fd, *, case_id, name, max_frames):  # type: ignore[no-untyped-def]
        events.append(f"read:{case_id}")
        return orig_read(norm_dir, dir_fd, case_id=case_id, name=name, max_frames=max_frames)

    def _spy_eval(*args, **kwargs):  # type: ignore[no-untyped-def]
        events.append(f"eval:{len([e for e in events if e.startswith('eval:')])}")
        return orig_eval(*args, **kwargs)

    monkeypatch.setattr(blackbox, "_read_and_parse_sweep_capture", _spy_read)
    monkeypatch.setattr(blackbox, "_evaluate_capture_core", _spy_eval)
    rep_stream = blackbox.sweep_capture_dir(d_stream, sample_hz=2.0)
    assert rep_stream["passed"] is True
    assert events == [
        "read:01_a",
        "eval:0",
        "read:02_b",
        "eval:1",
        "read:03_c",
        "eval:2",
    ]


def test_wave20_r2_minors_memoryview_filter_and_isolated_fd_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Close Wave 20 R2 minors: reject memoryview reason filters and isolate os.close in sweep_capture_dir."""
    # 1. memoryview rejected directly and via sweep_capture_dir
    with pytest.raises(blackbox.BlackboxError, match="sequence of non-empty strings"):
        blackbox._normalize_reason_filter(memoryview(b"abc"), "--require-reason")  # type: ignore[arg-type]

    cap_dir = tmp_path / "caps"
    cap_dir.mkdir()
    base_dir = tmp_path / "bases"
    base_dir.mkdir()
    frames = _make_sweep_capture_frames()
    _write_capture(cap_dir / "c1.json", frames)
    base_audit = blackbox.evaluate_capture(cap_dir / "c1.json", sample_hz=2.0)
    (base_dir / "c1.json").write_text(json.dumps(base_audit), encoding="utf-8")

    with pytest.raises(blackbox.BlackboxError, match="sequence of non-empty strings"):
        blackbox.sweep_capture_dir(cap_dir, require_reasons=memoryview(b"abc"))  # type: ignore[arg-type]
    with pytest.raises(blackbox.BlackboxError, match="sequence of non-empty strings"):
        blackbox.sweep_capture_dir(cap_dir, forbid_reasons=memoryview(b"abc"))  # type: ignore[arg-type]

    # 2. Fault-inject os.close(base_fd) raising OSError: cap_fd must still close,
    #    and any unwinding BlackboxError must NOT be masked.
    if blackbox._SUPPORTS_DIR_FD:
        opened_fds: list[int] = []
        closed_fds: list[int] = []
        orig_open = os.open
        orig_close = os.close

        def _spy_open(*args, **kwargs):  # type: ignore[no-untyped-def]
            fd = orig_open(*args, **kwargs)
            if len(args) >= 2 and (args[1] & getattr(os, "O_DIRECTORY", 0)):
                opened_fds.append(fd)
            return fd

        def _faulty_close(fd: int) -> None:
            closed_fds.append(fd)
            orig_close(fd)
            if len(opened_fds) >= 2 and fd == opened_fds[1]:
                raise OSError("injected close(base_fd) failure")

        # 2a. Normal sweep succeeds even when os.close(base_fd) raises OSError, and cap_fd is still closed
        monkeypatch.setattr(os, "open", _spy_open)
        monkeypatch.setattr(os, "close", _faulty_close)
        rep = blackbox.sweep_capture_dir(cap_dir, baseline_dir=base_dir, sample_hz=2.0)
        assert rep["passed"] is True
        assert len(opened_fds) == 2
        assert opened_fds[0] in closed_fds and opened_fds[1] in closed_fds

        # 2b. Unwinding BlackboxError is preserved (not masked by OSError from close(base_fd))
        opened_fds.clear()
        closed_fds.clear()
        (base_dir / "c1.json").write_text("{corrupt", encoding="utf-8")
        with pytest.raises(blackbox.BlackboxError, match="invalid JSON"):
            blackbox.sweep_capture_dir(cap_dir, baseline_dir=base_dir, sample_hz=2.0)
        assert len(opened_fds) == 2
        assert opened_fds[0] in closed_fds and opened_fds[1] in closed_fds


def test_wave21_strip_inspect_evaluate_gate_sweep_39msg_and_redundancy_esc_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TDD coverage for Wave 21 39-msg strip allowlist, 5 inspect bounds, and evaluate/gate/sweep CLI flags."""
    seq = 0

    def nxt() -> int:
        nonlocal seq
        val = seq
        seq = (seq + 1) % 256
        return val

    frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x81)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_local_position_ned(seq=nxt(), time_boot_ms=50, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=nxt(), time_usec=50_000, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=60)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_rc_channels(seq=nxt(), time_boot_ms=65, channels=[1500, 1500, 1500, 1500, 1500, 1000, 1000, 1000])),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_quaternion(seq=nxt(), time_boot_ms=70, q1=1.0, q2=0.0, q3=0.0, q4=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=80, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=90, zacc=-1010)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1013.25)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=110, press_abs=1013.15)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_esc_telemetry_1_to_4(seq=nxt(), temperature=(32, 33, 32, 34), rpm=(5200, 5150, 5220, 5180))),
        # Forbidden geo/privacy/secret frames that MUST be stripped
        bridge.CapturedFrame(0.13, "in", bridge.encode_gps_raw_int(seq=nxt(), fix_type=3, lat=-353632610, lon=1491652300)),
        bridge.CapturedFrame(0.14, "in", bridge.encode_system_time(seq=nxt(), time_unix_usec=1700000000000000, time_boot_ms=140)),
        bridge.CapturedFrame(0.15, "out", bridge.encode_setup_signing(seq=0, secret_key=b"\x22" * 32, initial_timestamp=100)),
        # t = 1.0: inject IMU2 disagreement (0.4 g), Baro2 glitch (2.5 hPa), ESC RPM/imbalance/temp spike
        bridge.CapturedFrame(0.95, "in", bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x81)),
        bridge.CapturedFrame(0.96, "in", bridge.encode_local_position_ned(seq=nxt(), time_boot_ms=960, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.96, "in", bridge.encode_altitude(seq=nxt(), time_usec=960_000, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.96, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=965)),
        bridge.CapturedFrame(0.96, "in", bridge.encode_rc_channels(seq=nxt(), time_boot_ms=966, channels=[1500, 1500, 1500, 1500, 1500, 1000, 1000, 1000])),
        bridge.CapturedFrame(0.97, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=970, zacc=-1000)),
        bridge.CapturedFrame(0.98, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=980, zacc=-1400)),
        bridge.CapturedFrame(0.99, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=990, press_abs=1013.25)),
        bridge.CapturedFrame(1.00, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=1000, press_abs=1010.75)),
        bridge.CapturedFrame(1.01, "in", bridge.encode_esc_telemetry_1_to_4(seq=nxt(), temperature=(85, 34, 33, 32), rpm=(9500, 6000, 6200, 6100))),
        # t = 4.0 (> 2.0s stale): only IMU1 & Baro1 refresh with huge values while IMU2/Baro2 are stale ->
        # inspect_capture must NOT record stale disagreement!
        bridge.CapturedFrame(4.00, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=4000, zacc=-9000)),
        bridge.CapturedFrame(4.01, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=4010, press_abs=900.0)),
    ]
    raw_cap = _write_capture(tmp_path / "raw39.json", frames)
    stripped_cap = tmp_path / "stripped39.json"
    strip_rep = blackbox.strip_capture(raw_cap, stripped_cap)
    assert strip_rep["stripped_global_position_frames"] == 1

    # 1. Inspect stripped capture: all 4 new msgids kept, forbidden dropped, 5 bounds populated & freshness-gated
    insp = blackbox.inspect_capture(stripped_cap)
    known = insp["wire_summary"]["known_msgids"]
    for name in ("ATTITUDE_QUATERNION", "SCALED_IMU2", "SCALED_PRESSURE2", "ESC_TELEMETRY_1_TO_4"):
        assert name in known
    for forbidden_name in ("GPS_RAW_INT", "SYSTEM_TIME", "SETUP_SIGNING"):
        assert forbidden_name not in known
    tb = insp["telemetry_bounds"]
    # Max IMU disagreement is 0.4 g (NOT 7.6 g from stale t=4.00!)
    assert tb["max_imu_disagreement_g"] == pytest.approx(0.4, abs=1e-4)
    # Max Baro discrepancy is 2.5 hPa (NOT 110.75 hPa from stale t=4.01!)
    assert tb["max_baro_discrepancy_hpa"] == pytest.approx(2.5, abs=1e-4)
    assert tb["max_esc_rpm"] == 9500
    assert tb["max_esc_rpm_imbalance_pct"] == pytest.approx((9500 - 6000) / 9500 * 100.0, abs=1e-4)
    assert tb["max_esc_temp_c"] == 85

    # Human text formatter includes all 5 new metrics
    text_out = blackbox._format_inspect_text(insp)
    for token in ("imu_dis=", "baro_dis=", "esc_rpm=9500", "esc_imb=", "esc_temp=85C"):
        assert token in text_out

    # 2. evaluate CLI wires all 5 new flags
    rc_eval = blackbox.main(
        [
            "evaluate",
            str(stripped_cap),
            "--sample-hz",
            "2.0",
            "--max-imu-disagreement-g",
            "0.25",
            "--max-baro-discrepancy-hpa",
            "1.5",
            "--max-esc-rpm",
            "9000",
            "--max-esc-rpm-imbalance-pct",
            "15.0",
            "--max-esc-temp-c",
            "80",
            "--json",
        ]
    )
    assert rc_eval == 0
    eval_audit = json.loads(capsys.readouterr().out)
    for rsn in (
        "imu_disagreement_high",
        "baro_discrepancy_high",
        "esc_rpm_high",
        "esc_rpm_imbalance_high",
        "esc_temp_high",
    ):
        assert eval_audit["reason_counts"].get(rsn, 0) >= 1, rsn

    # 3. gate suite JSON wires all 5 new keys in `gates`
    suite_path = tmp_path / "suite39.json"
    suite_path.write_text(
        json.dumps(
            {
                "schema": blackbox.GATE_SUITE_SCHEMA,
                "cases": [
                    {
                        "id": "redundancy_esc_case",
                        "capture": stripped_cap.name,
                        "gates": {
                            "sample_hz": 2.0,
                            "max_imu_disagreement_g": 0.25,
                            "max_baro_discrepancy_hpa": 1.5,
                            "max_esc_rpm": 9000,
                            "max_esc_rpm_imbalance_pct": 15.0,
                            "max_esc_temp_c": 80,
                        },
                        "expect": {
                            "require_reasons": [
                                "imu_disagreement_high",
                                "baro_discrepancy_high",
                                "esc_rpm_high",
                                "esc_rpm_imbalance_high",
                                "esc_temp_high",
                            ],
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    gate_rep = blackbox.run_gate_suite(suite_path)
    assert gate_rep["passed"] is True

    # 4. sweep CLI wires all 5 new flags
    sweep_dir = tmp_path / "sweep39"
    sweep_dir.mkdir()
    (sweep_dir / "cap01.json").write_text(stripped_cap.read_text(encoding="utf-8"), encoding="utf-8")
    rc_sw = blackbox.main(
        [
            "sweep",
            str(sweep_dir),
            "--sample-hz",
            "2.0",
            "--max-imu-disagreement-g",
            "0.25",
            "--max-baro-discrepancy-hpa",
            "1.5",
            "--max-esc-rpm",
            "9000",
            "--max-esc-rpm-imbalance-pct",
            "15.0",
            "--max-esc-temp-c",
            "80",
            "--require-reason",
            "imu_disagreement_high",
            "--require-reason",
            "baro_discrepancy_high",
            "--require-reason",
            "esc_rpm_imbalance_high",
            "--fail-on-fail",
            "--json",
        ]
    )
    assert rc_sw == 0
    sw_rep = json.loads(capsys.readouterr().out)
    assert sw_rep["passed"] is True


def test_wave24_blackbox_modular_acyclic_dag_and_reexports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify 4-module acyclic blackbox DAG, __all__ parity, isolated imports, bidirectional monkeypatch, and dir_fd read hardening."""
    from follow_me import blackbox_core, blackbox_gate, blackbox_io

    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "follow_me"

    def _follow_me_imports(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mods: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "follow_me" or alias.name.startswith("follow_me."):
                        mods.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    if node.module:
                        mods.add(f"follow_me.{node.module}")
                    else:
                        for alias in node.names:
                            mods.add(f"follow_me.{alias.name}")
                elif node.module == "follow_me":
                    for alias in node.names:
                        mods.add(f"follow_me.{alias.name}")
                elif node.module and node.module.startswith("follow_me."):
                    mods.add(node.module)
        return mods

    def _top_level_defs(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }

    def _ast_all(path: Path) -> tuple[str, ...]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "__all__":
                        val = ast.literal_eval(node.value)
                        assert isinstance(val, (tuple, list)) and val
                        assert all(isinstance(x, str) and not x.startswith("_") for x in val)
                        assert len(val) == len(set(val))
                        return tuple(val)
        raise AssertionError(f"missing literal __all__ in {path.name}")

    io_path = pkg_dir / "blackbox_io.py"
    core_path = pkg_dir / "blackbox_core.py"
    gate_path = pkg_dir / "blackbox_gate.py"
    facade_path = pkg_dir / "blackbox.py"

    io_imports = _follow_me_imports(io_path)
    core_imports = _follow_me_imports(core_path)
    gate_imports = _follow_me_imports(gate_path)
    facade_imports = _follow_me_imports(facade_path)

    # 1. Strictly acyclic downward DAG: io (pure stdlib) -> core -> gate -> facade.
    assert io_imports == set()
    assert core_imports <= {
        "follow_me.blackbox_io",
        "follow_me.controller",
        "follow_me.safety_supervisor",
        "follow_me.sitl_bridge",
        "follow_me.sitl_wire",
    }
    assert "follow_me.blackbox_io" in core_imports
    assert "follow_me.sitl_wire" in core_imports
    assert "follow_me.blackbox_gate" not in core_imports
    assert "follow_me.blackbox" not in core_imports

    assert gate_imports <= {
        "follow_me.blackbox_io",
        "follow_me.blackbox_core",
        "follow_me.safety_supervisor",
        "follow_me.sitl_bridge",
    }
    assert {"follow_me.blackbox_io", "follow_me.blackbox_core"} <= gate_imports
    assert "follow_me.blackbox" not in gate_imports

    assert {
        "follow_me.blackbox_io",
        "follow_me.blackbox_core",
        "follow_me.blackbox_gate",
    } <= facade_imports

    # Zero upward `sys.modules` / `_facade_attr` / `follow_me.blackbox` code coupling in lower layers,
    # and zero `struct` import in `blackbox_core.py` (strip allowlist deduplicated onto `sitl_wire`).
    import follow_me.sitl_wire as sitl_wire

    assert blackbox_core._STRIP_SAFE_MSGIDS is sitl_wire._STRIP_SAFE_MSGIDS
    assert blackbox_core._SAFE_COMMAND_LONG_IDS is sitl_wire._SAFE_COMMAND_LONG_IDS
    assert blackbox_core._is_safe_command_long_payload is sitl_wire._is_safe_command_long_payload
    for sub_path in (io_path, core_path, gate_path):
        sub_tree = ast.parse(sub_path.read_text(encoding="utf-8"))
        for node in ast.walk(sub_tree):
            if isinstance(node, ast.Import):
                assert all(a.name != "sys" for a in node.names), sub_path.name
                if sub_path is core_path:
                    assert all(a.name != "struct" for a in node.names), sub_path.name
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "sys", sub_path.name
                if sub_path is core_path:
                    assert node.module != "struct", sub_path.name
            elif isinstance(node, ast.Name):
                assert node.id != "_facade_attr", sub_path.name
            elif isinstance(node, ast.Attribute):
                assert node.attr != "_facade_attr", sub_path.name

    # 2. Structural AST check: facade defines zero engine functions/classes owned by submodules.
    io_defs = _top_level_defs(io_path)
    core_defs = _top_level_defs(core_path)
    gate_defs = _top_level_defs(gate_path)
    facade_defs = _top_level_defs(facade_path)
    submodule_defs = io_defs | core_defs | gate_defs
    assert facade_defs.isdisjoint(submodule_defs)
    assert facade_defs <= {
        "_BlackboxFacadeModule",
        "_CliExit",
        "_BlackboxParser",
        "_format_bounds_pair",
        "_format_inspect_text",
        "_format_strip_text",
        "_format_evaluate_text",
        "_format_diff_text",
        "_format_gate_text",
        "_parse_int_mask",
        "_parse_pilot_stick_channels_arg",
        "_collect_numeric_flags",
        "_bind_numeric_option_values",
        "_add_adapter_args",
        "_add_signing_args",
        "_add_evaluation_policy_args",
        "_extract_evaluation_policy_kwargs",
        "build_parser",
        "main",
    }
    assert blackbox.json is json

    # 3. AST-discovered __all__ ownership, disjointness, and re-export identity parity.
    io_all = _ast_all(io_path)
    core_all = _ast_all(core_path)
    gate_all = _ast_all(gate_path)
    facade_all = _ast_all(facade_path)
    assert blackbox_io.__all__ == io_all
    assert blackbox_core.__all__ == core_all
    assert blackbox_gate.__all__ == gate_all
    assert blackbox.__all__ == facade_all
    assert set(io_all).isdisjoint(core_all)
    assert set(io_all).isdisjoint(gate_all)
    assert set(core_all).isdisjoint(gate_all)
    assert set(facade_all) == set(io_all) | set(core_all) | set(gate_all) | {"build_parser", "main"}

    for owner_mod, symbols in (
        (blackbox_io, io_all),
        (blackbox_core, core_all),
        (blackbox_gate, gate_all),
    ):
        for name in symbols:
            assert getattr(blackbox, name) is getattr(owner_mod, name), name
            assert blackbox._OWNER_MODULES[name] is owner_mod, name

    # Verify private re-exports on `blackbox.py` are trimmed strictly to retained CLI/test seams.
    facade_tree = ast.parse(facade_path.read_text(encoding="utf-8"))
    private_from_submodules: set[str] = set()
    for node in facade_tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in {
            "follow_me.blackbox_io",
            "follow_me.blackbox_core",
            "follow_me.blackbox_gate",
        }:
            for alias in node.names:
                if alias.name.startswith("_"):
                    private_from_submodules.add(alias.name)
    assert private_from_submodules == {
        "_SUPPORTS_DIR_FD",
        "_UNSET",
        "_assert_no_forbidden_geo_keys",
        "_dumps_bounded_json",
        "_dumps_strict_json",
        "_escape_path_segment",
        "_strip_forbidden_geo_keys",
        "_DEFAULT_HOME_EAST_M",
        "_DEFAULT_HOME_NORTH_M",
        "_DEFAULT_MAX_ALTITUDE_M",
        "_DEFAULT_MAX_RADIUS_M",
        "_DEFAULT_MIN_ALTITUDE_M",
        "_decision_snapshot",
        "_evaluate_capture_core",
        "_normalize_reason_filter",
        "_read_and_parse_sweep_capture",
    }

    # 4. Isolated subprocess: import `blackbox_gate` standalone first, exercise engines, assert facade absent.
    env = dict(os.environ)
    src_path = str(pkg_dir.parent)
    env["PYTHONPATH"] = (
        src_path if not env.get("PYTHONPATH") else f"{src_path}{os.pathsep}{env['PYTHONPATH']}"
    )
    isolated_code = "\n".join(
        [
            "import pathlib, sys, tempfile",
            "import follow_me.blackbox_gate as gate",
            "assert 'follow_me.blackbox' not in sys.modules",
            "import follow_me.blackbox_io as io_mod, follow_me.blackbox_core as core",
            "from follow_me import sitl_bridge",
            "io_mod.assert_no_forbidden_geo_keys({'ok': 1})",
            "cap_doc = sitl_bridge.dumps_capture_json(()) + '\\n'",
            "with tempfile.TemporaryDirectory() as td:",
            "    cap_p = pathlib.Path(td) / 'empty.json'",
            "    io_mod.atomic_write_text(cap_p, cap_doc, label='isolated test')",
            "    insp = core.inspect_capture(cap_p)",
            "    assert insp['schema'] == core.INSPECT_SCHEMA and insp['flight_ready'] is False",
            "    audit = core.evaluate_capture(cap_p, sample_hz=2.0)",
            "    diff = core.diff_audits(audit, audit)",
            "    assert diff['identical'] is True",
            "    sw = gate.sweep_capture_dir(td, sample_hz=2.0)",
            "    assert sw['passed'] is True and sw['total_cases'] == 1",
            "assert 'follow_me.blackbox' not in sys.modules",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-c", isolated_code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr

    # 5. Bidirectional monkeypatching while `follow_me.blackbox` is loaded:
    #    BOTH direct submodule patches AND facade patches affect runtime engines identically.
    dir_fd_calls: list[Path] = []
    orig_open_or_create = blackbox_io._open_or_create_dir_fd

    def _spy_open_or_create(parent: Path, *, label: str) -> int:
        dir_fd_calls.append(parent)
        return orig_open_or_create(parent, label=label)

    monkeypatch.setattr(blackbox_io, "_open_or_create_dir_fd", _spy_open_or_create)

    # 5a. Direct submodule patch on `blackbox_io._SUPPORTS_DIR_FD`
    monkeypatch.setattr(blackbox_io, "_SUPPORTS_DIR_FD", True)
    assert blackbox._SUPPORTS_DIR_FD is True
    dir_fd_calls.clear()
    blackbox_io.atomic_write_pairs(((tmp_path / "sub_true.txt", "a\n", "sub-true"),))
    assert len(dir_fd_calls) == 1

    monkeypatch.setattr(blackbox_io, "_SUPPORTS_DIR_FD", False)
    assert blackbox._SUPPORTS_DIR_FD is False
    dir_fd_calls.clear()
    blackbox_io.atomic_write_pairs(((tmp_path / "sub_false.txt", "b\n", "sub-false"),))
    assert dir_fd_calls == []

    # 5b. Facade patch on `blackbox._SUPPORTS_DIR_FD`
    monkeypatch.setattr(blackbox, "_SUPPORTS_DIR_FD", True)
    assert blackbox_io._SUPPORTS_DIR_FD is True
    dir_fd_calls.clear()
    blackbox.atomic_write_pairs(((tmp_path / "fac_true.txt", "c\n", "fac-true"),))
    assert len(dir_fd_calls) == 1

    monkeypatch.setattr(blackbox, "_SUPPORTS_DIR_FD", False)
    assert blackbox_io._SUPPORTS_DIR_FD is False
    dir_fd_calls.clear()
    blackbox.atomic_write_pairs(((tmp_path / "fac_false.txt", "d\n", "fac-false"),))
    assert dir_fd_calls == []

    # 5c. Direct submodule vs facade patch on `_evaluate_capture_core` and limits
    cap_for_mp = _write_capture(tmp_path / "mp_cap.json", [])
    eval_calls: list[str] = []
    orig_eval_core = blackbox_core._evaluate_capture_core

    def _spy_eval_sub(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        eval_calls.append("sub")
        return orig_eval_core(*args, **kwargs)

    def _spy_eval_fac(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        eval_calls.append("fac")
        return orig_eval_core(*args, **kwargs)

    monkeypatch.setattr(blackbox_core, "_evaluate_capture_core", _spy_eval_sub)
    assert blackbox._evaluate_capture_core is _spy_eval_sub
    blackbox.evaluate_capture(cap_for_mp, sample_hz=2.0)
    assert eval_calls == ["sub"]

    monkeypatch.setattr(blackbox, "_evaluate_capture_core", _spy_eval_fac)
    assert blackbox_core._evaluate_capture_core is _spy_eval_fac
    blackbox_core.evaluate_capture(cap_for_mp, sample_hz=2.0)
    assert eval_calls == ["sub", "fac"]

    monkeypatch.setattr(blackbox_io, "MAX_CAPTURE_BYTES", 16)
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.inspect_capture(cap_for_mp)
    monkeypatch.setattr(blackbox, "MAX_CAPTURE_BYTES", 32 * 1024 * 1024)
    assert blackbox_io.MAX_CAPTURE_BYTES == 32 * 1024 * 1024

    # Direct vs facade patch on `MAX_SCHEDULE_STEPS`, `MAX_GATE_SUITE_BYTES`, and `_read_and_parse_sweep_capture`
    sched_2steps = tmp_path / "sched_2steps.json"
    sched_2steps.write_text(
        json.dumps(
            [
                {"t_s": 0.0, "yaw": 0.0, "forward": 0.0, "climb": 0.0},
                {"t_s": 0.5, "yaw": 0.0, "forward": 0.0, "climb": 0.0},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(blackbox_core, "MAX_SCHEDULE_STEPS", 1)
    assert blackbox.MAX_SCHEDULE_STEPS == 1
    with pytest.raises(blackbox.BlackboxError, match="exceeds cap 1"):
        blackbox.evaluate_capture(cap_for_mp, schedule_path=sched_2steps)
    monkeypatch.setattr(blackbox, "MAX_SCHEDULE_STEPS", 100_000)
    assert blackbox_core.MAX_SCHEDULE_STEPS == 100_000

    suite_mp = tmp_path / "suite_mp.json"
    suite_mp.write_text(
        json.dumps(
            {
                "schema": blackbox.GATE_SUITE_SCHEMA,
                "cases": [{"id": "c1", "capture": cap_for_mp.name}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(blackbox_gate, "MAX_GATE_SUITE_BYTES", 16)
    assert blackbox.MAX_GATE_SUITE_BYTES == 16
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox.run_gate_suite(suite_mp)
    monkeypatch.setattr(blackbox, "MAX_GATE_SUITE_BYTES", 1 * 1024 * 1024)
    assert blackbox_gate.MAX_GATE_SUITE_BYTES == 1 * 1024 * 1024

    sweep_mp_dir = tmp_path / "sweep_mp_dir"
    sweep_mp_dir.mkdir()
    _write_capture(sweep_mp_dir / "c1.json", [])
    read_calls: list[str] = []
    orig_read_sweep = blackbox_gate._read_and_parse_sweep_capture

    def _spy_read_sub(norm_dir: Path, dir_fd: int | None, *, case_id: str, name: str, max_frames: int) -> Any:
        read_calls.append(f"sub:{case_id}")
        return orig_read_sweep(norm_dir, dir_fd, case_id=case_id, name=name, max_frames=max_frames)

    def _spy_read_fac(norm_dir: Path, dir_fd: int | None, *, case_id: str, name: str, max_frames: int) -> Any:
        read_calls.append(f"fac:{case_id}")
        return orig_read_sweep(norm_dir, dir_fd, case_id=case_id, name=name, max_frames=max_frames)

    monkeypatch.setattr(blackbox_gate, "_read_and_parse_sweep_capture", _spy_read_sub)
    assert blackbox._read_and_parse_sweep_capture is _spy_read_sub
    blackbox.sweep_capture_dir(sweep_mp_dir, sample_hz=2.0)
    monkeypatch.setattr(blackbox, "_read_and_parse_sweep_capture", _spy_read_fac)
    assert blackbox_gate._read_and_parse_sweep_capture is _spy_read_fac
    blackbox_gate.sweep_capture_dir(sweep_mp_dir, sample_hz=2.0)
    assert read_calls == ["sub:c1", "fac:c1"]

    # 6. `_read_bounded_text` dir_fd hardening (parent-directory symlink TOCTOU closure).
    monkeypatch.setattr(blackbox_io, "_SUPPORTS_DIR_FD", True)
    dir_fd_reads: list[str] = []
    orig_read_in_dir_fd = blackbox_io._read_bounded_text_in_dir_fd

    def _spy_read_in_dir_fd(dir_fd: int, name: str, *, max_bytes: int, label: str) -> str:
        dir_fd_reads.append(name)
        return orig_read_in_dir_fd(dir_fd, name, max_bytes=max_bytes, label=label)

    monkeypatch.setattr(blackbox_io, "_read_bounded_text_in_dir_fd", _spy_read_in_dir_fd)

    reg_read = tmp_path / "read_ok.json"
    reg_read.write_text('{"ok": true}\n', encoding="utf-8")
    assert blackbox_io._read_bounded_text(reg_read, max_bytes=1024, label="test file") == '{"ok": true}\n'
    assert dir_fd_reads == ["read_ok.json"]

    # Relative path via CWD
    monkeypatch.chdir(tmp_path)
    dir_fd_reads.clear()
    assert blackbox_io._read_bounded_text("read_ok.json", max_bytes=1024, label="test file") == '{"ok": true}\n'
    assert dir_fd_reads == ["read_ok.json"]

    # Symlink file, symlinked parent, dir (with/without slash), missing, oversized, FIFO, and '..' after non-dir
    sym_leaf = tmp_path / "sym_leaf.json"
    sym_leaf.symlink_to(reg_read)
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox_io._read_bounded_text(sym_leaf, max_bytes=1024, label="test file")

    real_parent = tmp_path / "real_parent"
    real_parent.mkdir()
    (real_parent / "inner.json").write_text("{}", encoding="utf-8")
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox_io._read_bounded_text(sym_parent / "inner.json", max_bytes=1024, label="test file")

    # Simulated post-check TOCTOU race where parent becomes a symlink after `_check_no_symlink_components`
    orig_check_symlinks = blackbox_io._check_no_symlink_components
    monkeypatch.setattr(blackbox_io, "_check_no_symlink_components", lambda *a, **kw: None)
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox_io._read_bounded_text(sym_parent / "inner.json", max_bytes=1024, label="test file")
    with pytest.raises(blackbox.BlackboxError, match="symlink"):
        blackbox_io._read_bounded_text(sym_leaf, max_bytes=1024, label="test file")
    monkeypatch.setattr(blackbox_io, "_check_no_symlink_components", orig_check_symlinks)

    with pytest.raises(blackbox.BlackboxError, match="regular file"):
        blackbox_io._read_bounded_text(real_parent, max_bytes=1024, label="test file")
    with pytest.raises(blackbox.BlackboxError, match="regular file"):
        blackbox_io._read_bounded_text(f"{real_parent}/", max_bytes=1024, label="test file")
    with pytest.raises(blackbox.BlackboxError, match="cannot open"):
        blackbox_io._read_bounded_text(tmp_path / "no_such_file.json", max_bytes=1024, label="test file")
    with pytest.raises(blackbox.BlackboxError, match="exceeds maximum size"):
        blackbox_io._read_bounded_text(reg_read, max_bytes=4, label="test file")
    with pytest.raises(blackbox.BlackboxError, match="non-directory"):
        blackbox_io._read_bounded_text(f"{reg_read}/../read_ok.json", max_bytes=1024, label="test file")
    if hasattr(os, "mkfifo"):
        fifo_read = tmp_path / "read_pipe.json"
        os.mkfifo(fifo_read)
        with pytest.raises(blackbox.BlackboxError, match="regular file"):
            blackbox_io._read_bounded_text(fifo_read, max_bytes=1024, label="test file")


def test_wave24_inspect_co_timestamped_cross_sensor_pair_flushing(tmp_path: Path) -> None:
    """Co-timestamped cross-sensor pairs flush at `t_s` boundaries without ordering spikes."""
    seq = 0

    def nxt() -> int:
        nonlocal seq
        val = seq
        seq = (seq + 1) % 256
        return val

    def _base_step(t_s: float, boot_ms: int) -> list[bridge.CapturedFrame]:
        return [
            bridge.CapturedFrame(t_s, "in", bridge.encode_heartbeat(seq=nxt(), custom_mode=4, base_mode=0x89)),
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_local_position_ned(
                    seq=nxt(), time_boot_ms=boot_ms, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
                ),
            ),
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_altitude(seq=nxt(), time_usec=boot_ms * 1000, altitude_relative=5.0, compid=190),
            ),
            bridge.CapturedFrame(
                t_s,
                "in",
                bridge.encode_rc_channels(
                    seq=nxt(), time_boot_ms=boot_ms, channels=[1500, 1500, 1500, 1500, 1500, 1000]
                ),
            ),
        ]

    # A. Un-ramped co-timestamped step up (0.5 s) and reverse-ordered step down (1.0 s):
    # IMU (-1000 -> -1920 -> -1000 mG), Baro (1013.0 -> 1008.0 -> 1013.0 hPa), Attitude (0 -> 20 -> 0 deg).
    q_zero = bridge.euler_to_quaternion(0.0, 0.0, 0.0)
    q_roll20 = bridge.euler_to_quaternion(math.radians(20.0), 0.0, 0.0)
    stepped_frames: list[bridge.CapturedFrame] = []
    stepped_frames.extend(_base_step(0.0, 1000))
    stepped_frames.extend(
        [
            bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=1000, zacc=-1000)),
            bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=1000, zacc=-1000)),
            bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=1000, press_abs=1013.0)),
            bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=1000, press_abs=1013.0)),
            bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=1000, roll=0.0, pitch=0.0, yaw=0.0)),
            bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=1000, q=q_zero, thrust=0.5)),
        ]
    )
    stepped_frames.extend(_base_step(0.5, 1500))
    stepped_frames.extend(
        [
            bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=1500, zacc=-1920)),
            bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=1500, zacc=-1920)),
            bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=1500, press_abs=1008.0)),
            bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=1500, press_abs=1008.0)),
            bridge.CapturedFrame(0.5, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=1500, roll=math.radians(20.0), pitch=0.0, yaw=0.0)),
            bridge.CapturedFrame(0.5, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=1500, q=q_roll20, thrust=0.6)),
        ]
    )
    stepped_frames.extend(_base_step(1.0, 2000))
    # Reverse intra-timestamp order at t_s = 1.0 to prove batch flush is order-independent.
    stepped_frames.extend(
        [
            bridge.CapturedFrame(1.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=2000, zacc=-1000)),
            bridge.CapturedFrame(1.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=2000, zacc=-1000)),
            bridge.CapturedFrame(1.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=2000, press_abs=1013.0)),
            bridge.CapturedFrame(1.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=2000, press_abs=1013.0)),
            bridge.CapturedFrame(1.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=2000, q=q_zero, thrust=0.5)),
            bridge.CapturedFrame(1.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=2000, roll=0.0, pitch=0.0, yaw=0.0)),
        ]
    )

    stepped_cap = _write_capture(tmp_path / "stepped_co_ts.json", stepped_frames)
    insp_stepped = blackbox.inspect_capture(stepped_cap)
    tb = insp_stepped["telemetry_bounds"]
    assert tb["max_imu_disagreement_g"] == pytest.approx(0.0, abs=1e-9)
    assert tb["max_baro_discrepancy_hpa"] == pytest.approx(0.0, abs=1e-9)
    assert tb["max_attitude_tracking_error_deg"] == pytest.approx(0.0, abs=1e-4)
    # Single-sensor peak bounds still record the full un-ramped step amplitude.
    assert tb["imu_max_accel_g"] == pytest.approx(1.92, abs=1e-4)
    assert tb["max_tilt_deg"] == pytest.approx(20.0, abs=1e-3)
    assert tb["baro_pressure_hpa"]["min"] == pytest.approx(1008.0, abs=1e-3)
    assert tb["baro_pressure_hpa"]["max"] == pytest.approx(1013.0, abs=1e-3)

    # Matches evaluate_capture() on the exact same capture with strict cross-sensor gates.
    eval_stepped = blackbox.evaluate_capture(
        stepped_cap,
        sample_hz=2.0,
        max_imu_disagreement_g=0.05,
        max_baro_discrepancy_hpa=0.1,
        max_attitude_tracking_error_deg=1.0,
    )
    assert eval_stepped["total_decisions"] == 3
    assert eval_stepped["clamped_decisions"] == 0
    assert eval_stepped["reason_counts"] == {}

    # B. Genuine persistent bias at the final co-timestamped batch is detected on end-of-loop flush.
    q_roll16 = bridge.euler_to_quaternion(math.radians(16.0), 0.0, 0.0)
    bias_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1012.76)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=100, press_abs=1012.76)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=100, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=100, q=q_zero, thrust=0.5)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=600, zacc=-1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=600, zacc=-1380)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=600, press_abs=1008.40)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=600, press_abs=1012.76)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=600, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=600, q=q_roll16, thrust=0.5)),
    ]
    bias_cap = _write_capture(tmp_path / "persistent_bias_co_ts.json", bias_frames)
    tb_bias = blackbox.inspect_capture(bias_cap)["telemetry_bounds"]
    assert tb_bias["max_imu_disagreement_g"] == pytest.approx(0.38, abs=1e-4)
    assert tb_bias["max_baro_discrepancy_hpa"] == pytest.approx(4.36, abs=1e-3)
    assert tb_bias["max_attitude_tracking_error_deg"] == pytest.approx(16.0, abs=1e-3)

    # C. Distinct-timestamp captures still flush at every timestamp boundary (unchanged semantics).
    q_roll10 = bridge.euler_to_quaternion(math.radians(10.0), 0.0, 0.0)
    distinct_frames = [
        bridge.CapturedFrame(0.00, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.00, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.00, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.00, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.00, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=100, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.00, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=100, q=q_zero, thrust=0.5)),
        # Primary sensors step at t_s = 0.50; partners follow at distinct t_s = 0.52.
        bridge.CapturedFrame(0.50, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=600, zacc=-1500)),
        bridge.CapturedFrame(0.50, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=600, press_abs=1010.0)),
        bridge.CapturedFrame(0.50, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=600, roll=math.radians(10.0), pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.52, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=620, zacc=-1500)),
        bridge.CapturedFrame(0.52, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=620, press_abs=1010.0)),
        bridge.CapturedFrame(0.52, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=620, q=q_roll10, thrust=0.5)),
    ]
    distinct_cap = _write_capture(tmp_path / "distinct_ts.json", distinct_frames)
    tb_distinct = blackbox.inspect_capture(distinct_cap)["telemetry_bounds"]
    assert tb_distinct["max_imu_disagreement_g"] == pytest.approx(0.50, abs=1e-4)
    assert tb_distinct["max_baro_discrepancy_hpa"] == pytest.approx(3.0, abs=1e-3)
    assert tb_distinct["max_attitude_tracking_error_deg"] == pytest.approx(10.0, abs=1e-3)

    # D. Stale partners (> 2.0 s old) remain suppressed when only one sensor refreshes at t_s = 4.0.
    stale_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=100, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=100, q=q_zero, thrust=0.5)),
        bridge.CapturedFrame(4.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=4100, zacc=-2500)),
        bridge.CapturedFrame(4.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=4100, press_abs=990.0)),
        bridge.CapturedFrame(4.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=4100, roll=math.radians(35.0), pitch=0.0, yaw=0.0)),
    ]
    stale_cap = _write_capture(tmp_path / "stale_partner_co_ts.json", stale_frames)
    tb_stale = blackbox.inspect_capture(stale_cap)["telemetry_bounds"]
    assert tb_stale["max_imu_disagreement_g"] == pytest.approx(0.0, abs=1e-9)
    assert tb_stale["max_baro_discrepancy_hpa"] == pytest.approx(0.0, abs=1e-9)
    assert tb_stale["max_attitude_tracking_error_deg"] == pytest.approx(0.0, abs=1e-6)

    # E. Partner-only distinct-timestamp step (SCALED_IMU2, SCALED_PRESSURE2, ATTITUDE_TARGET alone).
    q_roll14 = bridge.euler_to_quaternion(math.radians(14.0), 0.0, 0.0)
    partner_only_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=100, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=100, q=q_zero, thrust=0.5)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=600, zacc=-1700)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=600, press_abs=1009.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=600, q=q_roll14, thrust=0.55)),
    ]
    partner_only_cap = _write_capture(tmp_path / "partner_only_step.json", partner_only_frames)
    tb_partner = blackbox.inspect_capture(partner_only_cap)["telemetry_bounds"]
    assert tb_partner["max_imu_disagreement_g"] == pytest.approx(0.70, abs=1e-4)
    assert tb_partner["max_baro_discrepancy_hpa"] == pytest.approx(4.0, abs=1e-3)
    assert tb_partner["max_attitude_tracking_error_deg"] == pytest.approx(14.0, abs=1e-3)

    # F. Multi-epoch same-t_s RecordingTransport.poll() burst: first epoch peak is flushed before
    #    a subsequent recovery epoch at the exact same t_s overwrites it.
    q_roll15 = bridge.euler_to_quaternion(math.radians(15.0), 0.0, 0.0)
    burst_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=100, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=100, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=100, q=q_zero, thrust=0.5)),
        # Epoch 1 at t_s = 0.5: genuine peaks (0.5 g, 3.5 hPa, 15.0 deg)
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=500, zacc=-1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=500, zacc=-1500)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=500, press_abs=1013.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=500, press_abs=1009.5)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=500, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=500, q=q_roll15, thrust=0.5)),
        # Epoch 2 at the exact same t_s = 0.5: recovers to 0 disagreement
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=520, zacc=-1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=520, zacc=-1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=520, press_abs=1013.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=520, press_abs=1013.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=520, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=520, q=q_zero, thrust=0.5)),
    ]
    burst_cap = _write_capture(tmp_path / "multi_epoch_same_ts_burst.json", burst_frames)
    tb_burst = blackbox.inspect_capture(burst_cap)["telemetry_bounds"]
    assert tb_burst["max_imu_disagreement_g"] == pytest.approx(0.50, abs=1e-4)
    assert tb_burst["max_baro_discrepancy_hpa"] == pytest.approx(3.5, abs=1e-3)
    assert tb_burst["max_attitude_tracking_error_deg"] == pytest.approx(15.0, abs=1e-3)

    # G. t_s == 0.0-only EOF capture flushes both paired and trailing single-sided bias at EOF.
    q_roll12_5 = bridge.euler_to_quaternion(math.radians(12.5), 0.0, 0.0)
    t0_eof_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=10, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=10, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=20, zacc=-1420)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure(seq=nxt(), time_boot_ms=10, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=10, press_abs=1013.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_pressure2(seq=nxt(), time_boot_ms=20, press_abs=1009.75)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude(seq=nxt(), time_boot_ms=10, roll=0.0, pitch=0.0, yaw=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=10, q=q_zero, thrust=0.5)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_attitude_target(seq=nxt(), time_boot_ms=20, q=q_roll12_5, thrust=0.5)),
    ]
    t0_eof_cap = _write_capture(tmp_path / "t0_only_eof.json", t0_eof_frames)
    tb_t0 = blackbox.inspect_capture(t0_eof_cap)["telemetry_bounds"]
    assert tb_t0["max_imu_disagreement_g"] == pytest.approx(0.42, abs=1e-4)
    assert tb_t0["max_baro_discrepancy_hpa"] == pytest.approx(3.25, abs=1e-3)
    assert tb_t0["max_attitude_tracking_error_deg"] == pytest.approx(12.5, abs=1e-3)

    # H. Interleaved malformed frame between SCALED_IMU and SCALED_IMU2 at the same t_s does NOT
    #    cause a spurious mid-pair flush spike.
    interleaved_frames = [
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=100, zacc=-1000)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu(seq=nxt(), time_boot_ms=600, zacc=-1920)),
        bridge.CapturedFrame(0.5, "in", b"\xfd\x05\x00\x00"),  # malformed truncated MAVLink 2 frame
        bridge.CapturedFrame(0.5, "in", bridge.encode_scaled_imu2(seq=nxt(), time_boot_ms=600, zacc=-1920)),
    ]
    interleaved_cap = _write_capture(tmp_path / "interleaved_malformed_co_ts.json", interleaved_frames)
    insp_interleaved = blackbox.inspect_capture(interleaved_cap)
    assert insp_interleaved["wire_summary"]["malformed_packets"] == 1
    assert insp_interleaved["telemetry_bounds"]["max_imu_disagreement_g"] == pytest.approx(0.0, abs=1e-9)
    assert insp_interleaved["telemetry_bounds"]["imu_max_accel_g"] == pytest.approx(1.92, abs=1e-4)


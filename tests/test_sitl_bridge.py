"""Offline MAVLink 2 bridge tests: synthetic fixtures only; the live SITL gate is separate and opt-in."""

import ast
import contextlib
import copy
import functools
import importlib.util
import io
import json
import math
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest

from follow_me import sitl_bridge as bridge
from follow_me.controller import Command
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor


class FakeTransport:
    """In-memory transport: records datagrams and serves a scripted inbox."""

    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.inbox: list[bytes] = []

    def send(self, datagram: bytes) -> None:
        self.sent.append(datagram)

    def poll(self) -> list[bytes]:
        out, self.inbox = self.inbox, []
        return out


class Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def reference_crc(body: bytes, crc_extra: int) -> int:
    """Independent CRC-16/MCRF4XX (poly 0x8408 reflected, init 0xFFFF)."""
    crc = 0xFFFF
    for byte in list(body) + [crc_extra]:
        tmp = (byte ^ crc) & 0xFF
        tmp = (tmp ^ (tmp << 4)) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def frame_with(msgid: int, payload: bytes, *, seq: int = 0, flags: int = 0, crc_extra: int = 0) -> bytes:
    header = bytes((bridge.MAVLINK_V2_STX, len(payload), flags, 0, seq, 1, 1)) + msgid.to_bytes(3, "little")
    body = header[1:] + payload
    crc = reference_crc(body, crc_extra)
    return header + payload + bytes((crc & 0xFF, crc >> 8))


def feed_fresh(adapter: bridge.MavlinkAdapter, *, now: float, kill_raw: int | None = None) -> None:
    transport = adapter._transport
    seq = getattr(adapter, "_test_seq", 0)

    def next_seq() -> int:
        nonlocal seq
        out = seq % 256
        seq += 1
        return out

    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=next_seq()),
            bridge.encode_local_position_ned(
                seq=next_seq(), time_boot_ms=0, x=1.0, y=2.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_altitude(seq=next_seq(), time_usec=0, altitude_relative=4.0),
        ]
    )
    if kill_raw is not None:
        channels = [1000] * 18
        channels[5] = kill_raw
        transport.inbox.append(
            bridge.encode_rc_channels(seq=next_seq(), time_boot_ms=0, channels=channels)
        )
    adapter._test_seq = seq
    adapter.poll(now=now)


def test_module_is_marked_synthetic_pre_sitl_and_not_flight_ready():
    assert bridge.SYNTHETIC_PRE_SITL is True
    assert bridge.FLIGHT_READY is False


def test_reference_crc_extra_table_and_independent_crc_agree():
    assert bridge.CRC_EXTRA == {
        0: 50,
        1: 124,
        2: 137,
        20: 214,
        22: 220,
        24: 24,
        26: 170,
        29: 115,
        30: 39,
        31: 246,
        32: 185,
        33: 104,
        36: 222,
        42: 28,
        62: 183,
        65: 118,
        74: 20,
        76: 152,
        77: 143,
        83: 22,
        84: 143,
        85: 140,
        116: 76,
        125: 203,
        132: 85,
        137: 195,
        141: 47,
        147: 154,
        148: 178,
        162: 189,
        163: 127,
        193: 71,
        241: 90,
        242: 104,
        245: 130,
        253: 83,
        256: 71,
        330: 23,
        11030: 144,
    }
    assert bridge.MESSAGE_NAMES == {
        0: "HEARTBEAT",
        1: "SYS_STATUS",
        2: "SYSTEM_TIME",
        20: "PARAM_REQUEST_READ",
        22: "PARAM_VALUE",
        24: "GPS_RAW_INT",
        26: "SCALED_IMU",
        29: "SCALED_PRESSURE",
        30: "ATTITUDE",
        31: "ATTITUDE_QUATERNION",
        32: "LOCAL_POSITION_NED",
        33: "GLOBAL_POSITION_INT",
        36: "SERVO_OUTPUT_RAW",
        42: "MISSION_CURRENT",
        62: "NAV_CONTROLLER_OUTPUT",
        65: "RC_CHANNELS",
        74: "VFR_HUD",
        76: "COMMAND_LONG",
        77: "COMMAND_ACK",
        83: "ATTITUDE_TARGET",
        84: "SET_POSITION_TARGET_LOCAL_NED",
        85: "POSITION_TARGET_LOCAL_NED",
        116: "SCALED_IMU2",
        125: "POWER_STATUS",
        132: "DISTANCE_SENSOR",
        137: "SCALED_PRESSURE2",
        141: "ALTITUDE",
        147: "BATTERY_STATUS",
        148: "AUTOPILOT_VERSION",
        162: "FENCE_STATUS",
        163: "AHRS",
        193: "EKF_STATUS_REPORT",
        241: "VIBRATION",
        242: "HOME_POSITION",
        245: "EXTENDED_SYS_STATE",
        253: "STATUSTEXT",
        256: "SETUP_SIGNING",
        330: "OBSTACLE_DISTANCE",
        11030: "ESC_TELEMETRY_1_TO_4",
    }
    assert bridge.MESSAGE_LENGTHS == {
        0: 9,
        1: 43,
        2: 12,
        20: 20,
        22: 25,
        24: 52,
        26: 24,
        29: 16,
        30: 28,
        31: 48,
        32: 28,
        33: 28,
        36: 37,
        42: 6,
        62: 26,
        65: 42,
        74: 20,
        76: 33,
        77: 10,
        83: 37,
        84: 53,
        85: 51,
        116: 24,
        125: 6,
        132: 39,
        137: 16,
        141: 32,
        147: 54,
        148: 78,
        162: 9,
        163: 28,
        193: 26,
        241: 32,
        242: 60,
        245: 2,
        253: 54,
        256: 42,
        330: 167,
        11030: 44,
    }
    for body, extra in (
        (b"", 50),
        (b"sys_status", 124),
        (b"system_time", 137),
        (b"param_request_read", 214),
        (b"param_value", 220),
        (b"gps_raw_int", 24),
        (b"attitude", 39),
        (bytes(range(64)), 185),
        (b"global_position_int", 104),
        (b"servo_output_raw", 222),
        (b"nav_controller_output", 183),
        (b"vfr_hud", 20),
        (b"command_long", 152),
        (b"command_ack", 143),
        (b"power_status", 203),
        (b"heartbeat", 47),
        (b"battery_status", 154),
        (b"autopilot_version", 178),
        (b"fence_status", 189),
        (b"ekf_status_report", 71),
        (b"vibration", 90),
        (b"extended_sys_state", 130),
        (b"statustext", 83),
        (b"setup_signing", 71),
    ):
        assert bridge.mavlink_crc(body, extra) == reference_crc(body, extra)


def test_attitude_golden_frame_round_trip_and_truncation():
    encoded = bridge.encode_attitude(
        seq=7,
        time_boot_ms=1234,
        roll=0.1,
        pitch=-0.2,
        yaw=math.pi / 2,
        rollspeed=0.01,
        pitchspeed=-0.02,
        yawspeed=0.03,
    )
    assert encoded.hex() == (
        "fd1c00000701011e0000d2040000cdcccc3dcdcc4cbedb0fc93f0ad7233c0ad7a3bc8fc2f53cfa52"
    )
    decoded = bridge.decode_frame(encoded)
    assert decoded.msgid == bridge.MSG_ATTITUDE
    assert decoded.seq == 7 and decoded.sysid == 1 and decoded.compid == 1
    assert decoded.fields["time_boot_ms"] == 1234
    assert decoded.fields["roll"] == pytest.approx(0.1)
    assert decoded.fields["pitch"] == pytest.approx(-0.2)
    assert decoded.fields["yaw"] == pytest.approx(math.pi / 2)
    assert decoded.fields["rollspeed"] == pytest.approx(0.01)
    assert decoded.fields["pitchspeed"] == pytest.approx(-0.02)
    assert decoded.fields["yawspeed"] == pytest.approx(0.03)

    zero_frame = bridge.encode_attitude(seq=8, time_boot_ms=0)
    assert zero_frame[1] == 1
    zero_decoded = bridge.decode_frame(zero_frame)
    assert all(value == 0.0 for value in zero_decoded.fields.values())

    oversized = frame_with(bridge.MSG_ATTITUDE, b"\x00" * 29, crc_extra=39)
    with pytest.raises(bridge.FrameError, match="exceeds expected"):
        bridge.decode_frame(oversized)


def test_attitude_yaw_updates_heading_and_overrides_cog_until_stale():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, heartbeat_interval_s=None, stale_after_s=2.0)
    assert adapter.attitude_fresh(now=100.0) is False

    # Position establishes coordinates; ATTITUDE sets true nose yaw across cardinal angles.
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=3.0, y=4.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.0) == 1
    seq = 1
    for yaw_rad, expected_deg in (
        (0.0, 0.0),
        (math.pi / 2, 90.0),
        (math.pi, 180.0),
        (-math.pi, 180.0),
        (-math.pi / 2, 270.0),
        (-1e-18, 0.0),
    ):
        transport.inbox.append(bridge.encode_attitude(seq=seq, time_boot_ms=seq * 100, yaw=yaw_rad))
        seq += 1
        assert adapter.poll(now=100.1) == 1
        assert 0.0 <= adapter.pose().heading_deg < 360.0
        assert adapter.pose().heading_deg == pytest.approx(expected_deg)
        assert adapter.pose().east == pytest.approx(4.0)
        assert adapter.pose().north == pytest.approx(3.0)
        assert adapter.attitude_fresh(now=100.1) is True

    # While ATTITUDE is fresh, backing south (COG 180 deg) must NOT overwrite true nose yaw (0 deg).
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=seq, time_boot_ms=1000, x=2.0, y=4.0, z=-5.0, vx=-2.0, vy=0.0, vz=0.0
        )
    )
    seq += 1
    assert adapter.poll(now=101.0) == 1
    assert adapter.pose().heading_deg == pytest.approx(0.0)
    assert adapter.pose().north == pytest.approx(2.0)

    # Once ATTITUDE is stale (> stale_after_s), LOCAL_POSITION_NED falls back seamlessly to COG.
    assert adapter.attitude_fresh(now=102.2) is False
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=seq, time_boot_ms=2200, x=2.0, y=6.0, z=-5.0, vx=0.0, vy=2.0, vz=0.0
        )
    )
    seq += 1
    assert adapter.poll(now=102.2) == 1
    assert adapter.pose().heading_deg == pytest.approx(90.0)

    # Slow velocity with stale ATTITUDE preserves the last heading.
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=seq, time_boot_ms=2300, x=2.0, y=6.1, z=-5.0, vx=0.1, vy=0.1, vz=0.0
        )
    )
    assert adapter.poll(now=102.3) == 1
    assert adapter.pose().heading_deg == pytest.approx(90.0)


def test_attitude_non_finite_yaw_keeps_previous_heading_and_does_not_refresh_freshness():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None, stale_after_s=2.0)
    transport.inbox.append(bridge.encode_attitude(seq=0, time_boot_ms=0, yaw=math.pi / 2))
    assert adapter.poll(now=100.0) == 1
    assert adapter.pose().heading_deg == pytest.approx(90.0)
    assert adapter._last_attitude_s == 100.0

    for seq, bad_yaw in ((1, float("nan")), (2, float("inf"))):
        payload = struct.pack("<I6f", seq * 100, 0.0, 0.0, bad_yaw, 0.0, 0.0, 0.0)
        transport.inbox.append(frame_with(bridge.MSG_ATTITUDE, payload, seq=seq, crc_extra=39))
    assert adapter.poll(now=101.5) == 2
    assert adapter.pose().heading_deg == pytest.approx(90.0)
    assert adapter._last_attitude_s == 100.0
    assert adapter.attitude_fresh(now=102.1) is False
    # Huge finite radians normalize cleanly to [0, 360) without overflowing math.degrees.
    huge_deg = bridge._normalize_heading_deg(1e308)
    assert math.isfinite(huge_deg) and 0.0 <= huge_deg < 360.0


def test_attitude_ignores_non_autopilot_components_and_honors_wildcard_targets():
    # Live SITL config: accept_system_id=1, accept_component_id=None (allows synthetic compid=190 ALTITUDE).
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=Clock(100.0),
        accept_system_id=1,
        target_system=1,
        target_component=1,
        heartbeat_interval_s=None,
    )
    transport.inbox.append(bridge.encode_attitude(seq=0, time_boot_ms=0, yaw=0.0, sysid=1, compid=1))
    assert adapter.poll(now=100.0) == 1
    assert adapter.pose().heading_deg == pytest.approx(0.0)
    assert adapter._last_attitude_s == 100.0

    # Gimbal (154) and companion (190) ATTITUDE frames must not overwrite autopilot nose yaw or freshness.
    transport.inbox.extend(
        [
            bridge.encode_attitude(seq=0, time_boot_ms=50, yaw=math.pi / 2, sysid=1, compid=154),
            bridge.encode_attitude(seq=0, time_boot_ms=60, yaw=math.pi, sysid=1, compid=190),
        ]
    )
    assert adapter.poll(now=100.5) == 2
    assert adapter.pose().heading_deg == pytest.approx(0.0)
    assert adapter._last_attitude_s == 100.0

    # Wildcard target_system=0, target_component=0 accepts autopilot frames from any sys/comp,
    # while still rejecting GCS and MAV_AUTOPILOT_INVALID heartbeats.
    wild_transport = FakeTransport()
    wild = bridge.MavlinkAdapter(
        wild_transport,
        clock=Clock(100.0),
        target_system=0,
        target_component=0,
        heartbeat_interval_s=None,
    )
    wild_transport.inbox.extend(
        [
            bridge.encode_heartbeat(
                seq=0,
                custom_mode=9,
                type=bridge.MAV_TYPE_GCS,
                autopilot=3,
                base_mode=0x80,
                system_status=4,
                sysid=255,
                compid=190,
            ),
            bridge.encode_heartbeat(
                seq=0,
                custom_mode=9,
                type=2,
                autopilot=bridge.MAV_AUTOPILOT_INVALID,
                base_mode=0x80,
                system_status=4,
                sysid=3,
                compid=154,
            ),
            bridge.encode_heartbeat(
                seq=0,
                custom_mode=4,
                type=2,
                autopilot=3,
                base_mode=0x81,
                system_status=4,
                sysid=5,
                compid=7,
            ),
            bridge.encode_attitude(seq=1, time_boot_ms=10, yaw=math.pi / 2, sysid=5, compid=7),
        ]
    )
    assert wild.poll(now=100.0) == 4
    assert wild.autopilot_state() == bridge.AutopilotState(
        armed=True, custom_mode=4, system_status=4, base_mode=0x81, updated_s=100.0
    )
    assert wild.pose().heading_deg == pytest.approx(90.0)


def test_local_position_ned_non_finite_fields_do_not_poison_pose_or_freshness():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None, stale_after_s=2.0)
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=3.0, y=4.0, z=-5.0, vx=0.0, vy=2.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.0) == 1
    pose = adapter.pose()
    assert pose is not None
    assert (pose.east, pose.north, pose.heading_deg) == (4.0, 3.0, pytest.approx(90.0))
    assert adapter.altitude_m() == pytest.approx(5.0)

    # Non-finite vx/vy (nan, inf -> hypot=inf, atan2=nan) must keep previous finite heading.
    bad_vel = struct.pack("<I6f", 100, 6.0, 7.0, -8.0, float("nan"), float("inf"), 0.0)
    transport.inbox.append(frame_with(bridge.MSG_LOCAL_POSITION_NED, bad_vel, seq=1, crc_extra=185))
    assert adapter.poll(now=100.5) == 1
    pose = adapter.pose()
    assert pose is not None
    assert (pose.east, pose.north, pose.heading_deg) == (7.0, 6.0, pytest.approx(90.0))
    assert adapter.altitude_m() == pytest.approx(8.0)
    assert adapter._last_position_s == 100.5

    # Non-finite x/y/z must keep previous pose/altitude and not refresh _last_position_s.
    for seq, coords in (
        (2, (float("nan"), 1.0, -2.0)),
        (3, (1.0, float("inf"), -2.0)),
        (4, (1.0, 2.0, float("-inf"))),
    ):
        bad_pos = struct.pack("<I6f", seq * 100, coords[0], coords[1], coords[2], 1.0, 0.0, 0.0)
        transport.inbox.append(frame_with(bridge.MSG_LOCAL_POSITION_NED, bad_pos, seq=seq, crc_extra=185))
    assert adapter.poll(now=101.5) == 3
    pose = adapter.pose()
    assert pose is not None
    assert (pose.east, pose.north, pose.heading_deg) == (7.0, 6.0, pytest.approx(90.0))
    assert adapter.altitude_m() == pytest.approx(8.0)
    assert adapter._last_position_s == 100.5


def test_autopilot_heartbeat_state_is_readonly_filtered_and_does_not_alter_kill():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, accept_system_id=1, heartbeat_interval_s=None
    )
    assert adapter.autopilot_state() is None
    assert adapter.autopilot_state_fresh(now=100.0) is False

    # Accepted autopilot component (1, 1) populates read-only AutopilotState.
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(
                seq=0, custom_mode=4, type=2, autopilot=3, base_mode=0x81, system_status=4, sysid=1, compid=1
            ),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=3.0),
        ]
    )
    assert adapter.poll(now=100.0) == 3
    state = adapter.autopilot_state()
    assert state == bridge.AutopilotState(
        armed=True, custom_mode=4, system_status=4, base_mode=0x81, updated_s=100.0
    )
    assert adapter.autopilot_state_fresh(now=102.0) is True
    assert adapter.autopilot_state_fresh(now=102.001) is False
    with pytest.raises(AttributeError):
        state.armed = False  # type: ignore[misc]

    # Non-autopilot component (1, 190) and GCS/invalid heartbeats do not overwrite autopilot state.
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(
                seq=0, custom_mode=0, type=2, autopilot=0, base_mode=0, system_status=4, sysid=1, compid=190
            ),
            bridge.encode_heartbeat(
                seq=3,
                custom_mode=99,
                type=bridge.MAV_TYPE_GCS,
                autopilot=bridge.MAV_AUTOPILOT_INVALID,
                base_mode=0,
                system_status=3,
                sysid=1,
                compid=1,
            ),
        ]
    )
    assert adapter.poll(now=100.5) == 2
    assert adapter.autopilot_state() == state

    # Autopilot entering RTL + MAV_STATE_CRITICAL updates read-only telemetry without killing/clamping.
    transport.inbox.append(
        bridge.encode_heartbeat(
            seq=4, custom_mode=6, type=2, autopilot=3, base_mode=0x81, system_status=5, sysid=1, compid=1
        )
    )
    assert adapter.poll(now=101.0) == 1
    rtl_state = adapter.autopilot_state()
    assert rtl_state == bridge.AutopilotState(
        armed=True, custom_mode=6, system_status=5, base_mode=0x81, updated_s=101.0
    )
    assert adapter.manual_kill_active(now=101.0) is False
    assert adapter.kill_reason(now=101.0) is None
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0))
    clock.t = 101.0
    safe = supervisor.step_adapter(adapter, Command(0.0, 0.5, 0.0), now=101.0)
    assert safe.kill_latched is False
    assert safe.clamped is False
    assert safe.command.forward == pytest.approx(0.5)

    # Disarmed standby update clears armed bit cleanly.
    transport.inbox.append(
        bridge.encode_heartbeat(
            seq=5, custom_mode=6, type=2, autopilot=3, base_mode=0x01, system_status=3, sysid=1, compid=1
        )
    )
    assert adapter.poll(now=101.5) == 1
    assert adapter.autopilot_state() == bridge.AutopilotState(
        armed=False, custom_mode=6, system_status=3, base_mode=0x01, updated_s=101.5
    )

    # Explicit accept_system_id / accept_component_id matches custom component IDs.
    custom = bridge.MavlinkAdapter(
        FakeTransport(),
        clock=Clock(),
        accept_system_id=7,
        accept_component_id=42,
        heartbeat_interval_s=None,
    )
    custom._transport.inbox.append(
        bridge.encode_heartbeat(
            seq=0, custom_mode=4, type=2, autopilot=3, base_mode=0x80, system_status=4, sysid=7, compid=42
        )
    )
    assert custom.poll(now=100.0) == 1
    assert custom.autopilot_state() == bridge.AutopilotState(
        armed=True, custom_mode=4, system_status=4, base_mode=0x80, updated_s=100.0
    )


def test_poll_forwards_max_datagrams_to_transport_and_keeps_zero_arg_compat():
    # Transport accepting positional max_datagrams keeps unread frames queued.
    inner = WrapperTransport()
    adapter = bridge.MavlinkAdapter(inner, clock=Clock(), heartbeat_interval_s=None)
    inner.inbox.extend(
        [
            bridge.encode_local_position_ned(
                seq=0, time_boot_ms=0, x=1.0, y=0.0, z=-2.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=2.0, y=0.0, z=-2.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_local_position_ned(
                seq=2, time_boot_ms=200, x=3.0, y=0.0, z=-2.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ]
    )
    assert adapter.poll(now=100.0, max_datagrams=1) == 1
    assert adapter.pose().north == pytest.approx(1.0)
    assert len(inner.inbox) == 2
    assert adapter.poll(now=100.1, max_datagrams=1) == 1
    assert adapter.pose().north == pytest.approx(2.0)
    assert len(inner.inbox) == 1
    assert adapter.poll(now=100.2, max_datagrams=2) == 1
    assert adapter.pose().north == pytest.approx(3.0)
    assert len(inner.inbox) == 0

    # AltitudeRefreshTransport forwards max_datagrams cleanly through MavlinkAdapter.
    wrapped_inner = WrapperTransport()
    wrapped = bridge.AltitudeRefreshTransport(wrapped_inner, clock=Clock(50.0))
    wrapped_adapter = bridge.MavlinkAdapter(wrapped, clock=Clock(50.0), heartbeat_interval_s=None)
    wrapped_inner.inbox.extend(
        [
            bridge.encode_local_position_ned(
                seq=0, time_boot_ms=0, x=5.0, y=0.0, z=-4.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=100, x=6.0, y=0.0, z=-4.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ]
    )
    assert wrapped_adapter.poll(now=50.0, max_datagrams=1) == 1
    assert wrapped_adapter.pose().north == pytest.approx(5.0)
    assert wrapped.synthetic_altitudes == 0
    assert len(wrapped_inner.inbox) == 1
    # Draining the remaining real frame and polling again delivers the due synthetic ALTITUDE.
    assert wrapped_adapter.poll(now=50.0, max_datagrams=1) == 1
    assert wrapped_adapter.pose().north == pytest.approx(6.0)
    assert wrapped.synthetic_altitudes == 0
    assert wrapped_adapter.poll(now=50.0, max_datagrams=1) == 1
    assert wrapped.synthetic_altitudes == 1
    assert wrapped_adapter.altitude_m() == pytest.approx(4.0)

    # Keyword-only max_datagrams transport is also forwarded.
    class KwOnlyTransport:
        def __init__(self) -> None:
            self.seen: list[int] = []
            self.inbox: list[bytes] = [bridge.encode_heartbeat(seq=0), bridge.encode_heartbeat(seq=1)]

        def send(self, datagram: bytes) -> None:
            pass

        def poll(self, *, max_datagrams: int = 64) -> list[bytes]:
            self.seen.append(max_datagrams)
            out, self.inbox = self.inbox[:max_datagrams], self.inbox[max_datagrams:]
            return out

    kw_transport = KwOnlyTransport()
    kw_adapter = bridge.MavlinkAdapter(kw_transport, clock=Clock(), heartbeat_interval_s=None)
    assert kw_adapter.poll(now=100.0, max_datagrams=1) == 1
    assert kw_transport.seen == [1]
    assert len(kw_transport.inbox) == 1

    # Mixed positional + keyword-only max_datagrams must pass max_datagrams by keyword, not into flag.
    class MixedTransport:
        def __init__(self) -> None:
            self.calls: list[tuple[bool, int]] = []
            self.inbox: list[bytes] = [bridge.encode_heartbeat(seq=0), bridge.encode_heartbeat(seq=1)]

        def send(self, datagram: bytes) -> None:
            pass

        def poll(self, flag: bool = False, *, max_datagrams: int = 64) -> list[bytes]:
            self.calls.append((flag, max_datagrams))
            out, self.inbox = self.inbox[:max_datagrams], self.inbox[max_datagrams:]
            return out

    mixed_transport = MixedTransport()
    mixed_adapter = bridge.MavlinkAdapter(mixed_transport, clock=Clock(), heartbeat_interval_s=None)
    assert mixed_adapter.poll(now=100.0, max_datagrams=1) == 1
    assert mixed_transport.calls == [(False, 1)]
    assert len(mixed_transport.inbox) == 1

    # Monkeypatching transport.poll post-construction invalidates the cached dispatch strategy.
    patched_calls: list[int] = []

    def patched_poll() -> list[bytes]:
        patched_calls.append(1)
        out, mixed_transport.inbox = mixed_transport.inbox, []
        return out

    mixed_transport.poll = patched_poll  # type: ignore[method-assign]
    assert mixed_adapter.poll(now=100.1, max_datagrams=1) == 1
    assert patched_calls == [1]

    # Internal TypeError inside a transport's poll() must not be swallowed.
    class BrokenTransport:
        def send(self, datagram: bytes) -> None:
            pass

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            raise TypeError("internal bug")

    broken = bridge.MavlinkAdapter(BrokenTransport(), clock=Clock(), heartbeat_interval_s=None)
    with pytest.raises(TypeError, match="internal bug"):
        broken.poll(now=100.0, max_datagrams=1)

    # Real loopback UdpTransport preserves remaining datagrams across poll(max_datagrams=1).
    with bridge.UdpTransport() as udp:
        udp_adapter = bridge.MavlinkAdapter(udp, clock=time.monotonic, heartbeat_interval_s=None)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.bind(("127.0.0.1", 0))
            sender.sendto(
                bridge.encode_local_position_ned(
                    seq=0, time_boot_ms=0, x=11.0, y=0.0, z=-2.0, vx=0.0, vy=0.0, vz=0.0
                ),
                udp.local_address,
            )
            sender.sendto(
                bridge.encode_local_position_ned(
                    seq=1, time_boot_ms=100, x=22.0, y=0.0, z=-2.0, vx=0.0, vy=0.0, vz=0.0
                ),
                udp.local_address,
            )
            deadline = time.monotonic() + 5.0
            while udp_adapter.frames_decoded < 1 and time.monotonic() < deadline:
                udp_adapter.poll(max_datagrams=1)
                if udp_adapter.frames_decoded < 1:
                    time.sleep(0.01)
            assert udp_adapter.frames_decoded == 1
            assert udp_adapter.pose().north == pytest.approx(11.0)
            while udp_adapter.frames_decoded < 2 and time.monotonic() < deadline:
                udp_adapter.poll(max_datagrams=1)
                if udp_adapter.frames_decoded < 2:
                    time.sleep(0.01)
            assert udp_adapter.frames_decoded == 2
            assert udp_adapter.pose().north == pytest.approx(22.0)


def test_golden_set_position_target_frame_is_byte_exact_and_round_trips():
    fields = (1234, 0.0, 0.0, 0.0, 2.0, 0.0, -0.5, 0.0, 0.0, 0.0, 0.0, 0.35, 0x05C7, 1, 1, 8)
    expected_header = bytes.fromhex("fd350000000101540000")
    expected_payload = struct.pack("<I11fHBBB", *fields)
    expected_crc = reference_crc(expected_header[1:] + expected_payload, 143)
    expected = expected_header + expected_payload + bytes((expected_crc & 0xFF, expected_crc >> 8))
    assert expected.hex() == (
        "fd350000000101540000d20400000000000000000000000000000000004000000000000000bf"
        "000000000000000000000000000000003333b33ec705010108ccba"
    )

    encoded = bridge.encode_message(bridge.MSG_SET_POSITION_TARGET_LOCAL_NED, fields, seq=0)
    assert encoded == expected

    decoded = bridge.decode_frame(encoded)
    assert decoded.msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED
    assert decoded.seq == 0 and decoded.sysid == 1 and decoded.compid == 1
    assert decoded.fields["time_boot_ms"] == 1234
    assert decoded.fields["vx"] == pytest.approx(2.0)
    assert decoded.fields["vz"] == pytest.approx(-0.5)
    assert decoded.fields["yaw_rate"] == pytest.approx(0.35)
    assert decoded.fields["type_mask"] == 0x05C7
    assert decoded.fields["target_system"] == 1
    assert decoded.fields["target_component"] == 1
    assert decoded.fields["coordinate_frame"] == 8


def test_heartbeat_round_trip_and_reference_0x0dc7_vector():
    frame = bridge.encode_heartbeat(
        seq=7, custom_mode=7, type=2, autopilot=12, base_mode=129, system_status=4, mavlink_version=3
    )
    decoded = bridge.decode_frame(frame)
    assert decoded.fields == {
        "custom_mode": 7,
        "type": 2,
        "autopilot": 12,
        "base_mode": 129,
        "system_status": 4,
        "mavlink_version": 3,
    }

    # Reference vector with seq 62 and an all-zero, untruncated HEARTBEAT payload.
    vector = bytes.fromhex("fd0900003e0101000000" + "00" * 9 + "c70d")
    assert len(vector) == 21
    assert reference_crc(vector[1:-2], 50) == 0x0DC7
    decoded = bridge.decode_frame(vector)
    assert decoded.seq == 62 and decoded.sysid == 1 and decoded.compid == 1
    assert decoded.msgid == bridge.MSG_HEARTBEAT
    assert all(value == 0 for value in decoded.fields.values())
    assert decoded.incompat_flags == 0 and decoded.compat_flags == 0


def test_all_zero_payload_truncates_to_one_byte_and_decodes_padded_zeros():
    frame = bridge.encode_local_position_ned(
        seq=3, time_boot_ms=0, x=0.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
    )
    assert frame[1] == 1
    assert len(frame) == bridge.HEADER_LEN + 1 + bridge.CHECKSUM_LEN
    decoded = bridge.decode_frame(frame)
    assert len(decoded.payload) == 28
    assert all(value == 0.0 for value in decoded.fields.values())


def test_decode_rejects_bad_magic_short_long_bad_crc_unknown_and_bad_flags():
    good = bridge.encode_heartbeat(seq=1)

    with pytest.raises(bridge.FrameError, match="bad magic"):
        bridge.decode_frame(b"\xfe" + good[1:])
    with pytest.raises(bridge.FrameError, match="too short"):
        bridge.decode_frame(good[:8])
    with pytest.raises(bridge.FrameError, match="too short"):
        bridge.decode_frame(b"")
    with pytest.raises(bridge.FrameError, match="expected"):
        bridge.decode_frame(good[:-1])
    with pytest.raises(bridge.FrameError, match="expected"):
        bridge.decode_frame(good + b"\x00")
    with pytest.raises(bridge.FrameError, match="bad checksum"):
        bridge.decode_frame(good[:-1] + bytes((good[-1] ^ 0x01,)))

    with pytest.raises(bridge.MavlinkError, match="unknown message id"):
        bridge.decode_frame(frame_with(250, b"\x00"))

    zero = frame_with(bridge.MSG_HEARTBEAT, b"", crc_extra=50)
    with pytest.raises(bridge.FrameError, match="zero-length"):
        bridge.decode_frame(zero)

    oversized = frame_with(bridge.MSG_HEARTBEAT, b"\x00" * 10, crc_extra=50)
    with pytest.raises(bridge.FrameError, match="exceeds expected"):
        bridge.decode_frame(oversized)

    flagged = bytearray(good)
    flagged[2] = 1
    body = bytes(flagged[1:-2])
    crc = reference_crc(body, 50)
    flagged[-2:] = bytes((crc & 0xFF, crc >> 8))
    with pytest.raises(bridge.FrameError, match="signing"):
        bridge.decode_frame(bytes(flagged))


def test_poll_updates_pose_altitude_and_heading():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=3.0, y=4.0, z=-2.0, vx=0.5, vy=math.sqrt(0.75), vz=0.0
            ),
            bridge.encode_altitude(seq=2, time_usec=0, altitude_local=2.0, altitude_relative=7.0),
        ]
    )
    assert adapter.poll(now=100.0) == 3
    assert adapter.frames_decoded == 3
    assert adapter.decode_error_count == 0
    # NED: x is north, y is east; course over ground is 60 degrees (vy/vx).
    assert adapter.pose().east == pytest.approx(4.0)
    assert adapter.pose().north == pytest.approx(3.0)
    assert adapter.pose().heading_deg == pytest.approx(60.0)
    assert adapter.altitude_m() == pytest.approx(7.0)
    assert adapter.fresh(now=100.0) is True
    assert adapter.manual_kill_active(now=100.0) is False


def test_altitude_falls_back_to_local_and_short_speed_keeps_heading():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    # Manually build ALTITUDE with a NaN relative altitude to exercise the local fallback.
    payload = struct.pack("<Q6f", 0, 0.0, 0.0, 4.2, float("nan"), 0.0, 0.0)
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=0.0, y=0.0, z=0.0, vx=0.1, vy=0.1, vz=0.0
        )
    )
    transport.inbox.append(frame_with(bridge.MSG_ALTITUDE, payload, seq=1, crc_extra=47))
    assert adapter.poll(now=100.0) == 2
    assert adapter.altitude_m() == pytest.approx(4.2)
    assert adapter.pose().heading_deg == 0.0

    # Truncated ALTITUDE (time_usec byte only): padding makes every altitude 0.0, and
    # the legitimate relative 0.0 replaces the old 4.2 instead of keeping it.
    transport.inbox.append(frame_with(bridge.MSG_ALTITUDE, b"\x00", seq=2, crc_extra=47))
    assert adapter.poll(now=100.5) == 1
    assert math.isfinite(adapter.altitude_m())
    assert adapter.altitude_m() == pytest.approx(0.0)
    assert adapter.frames_decoded == 3


def test_altitude_non_finite_frame_keeps_previous_value_and_does_not_refresh_freshness():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    transport.inbox.append(bridge.encode_altitude(seq=0, time_usec=0, altitude_relative=6.5))
    assert adapter.poll(now=100.0) == 1
    assert adapter.altitude_m() == pytest.approx(6.5)
    assert adapter._last_altitude_s == 100.0

    fields = {name: 0.0 for name in bridge._MESSAGES[bridge.MSG_ALTITUDE].field_names}
    fields["altitude_relative"] = float("nan")
    fields["altitude_local"] = float("nan")
    frame = bridge.MavlinkFrame(
        seq=1,
        sysid=1,
        compid=1,
        msgid=bridge.MSG_ALTITUDE,
        payload=b"",
        fields=fields,
        incompat_flags=0,
        compat_flags=0,
    )
    adapter._apply(frame, 200.0)
    assert adapter.altitude_m() == pytest.approx(6.5)
    assert adapter._last_altitude_s == 100.0


def test_northbound_velocity_maps_to_zero_heading():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=5.0, y=0.0, z=-2.0, vx=2.0, vy=0.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.0) == 1
    assert adapter.pose().east == pytest.approx(0.0)
    assert adapter.pose().north == pytest.approx(5.0)
    assert adapter.pose().heading_deg == pytest.approx(0.0)


def test_ned_mapping_does_not_trip_a_north_corridor_geofence():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    # Drone 10 m north, flying north; a narrow north corridor in (east, north) corners.
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=10.0, y=0.0, z=-2.0, vx=1.0, vy=0.0, vz=0.0
            ),
            bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=2.0),
        ]
    )
    adapter.poll(now=100.0)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=100.0,
            min_altitude_m=0.5,
            max_altitude_m=30.0,
            polygon_en=((-2.0, 0.0), (2.0, 0.0), (2.0, 20.0), (-2.0, 20.0)),
        )
    )
    safe = supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0))
    assert "geofence_polygon" not in safe.reasons
    assert "geofence_radius" not in safe.reasons
    assert safe.command.forward == pytest.approx(1.0)
    sent = bridge.decode_frame(adapter._transport.sent[-1])
    assert sent.fields["vx"] == pytest.approx(adapter.hover_speed_mps)


def test_accept_ids_drop_frames_from_other_systems_and_components():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=Clock(), accept_system_id=7, accept_component_id=42
    )
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0, sysid=1, compid=1),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=9.0, y=9.0, z=0.0, vx=1.0, vy=0.0, vz=0.0
            ),
            bridge.encode_heartbeat(seq=9, sysid=7, compid=42),
            bridge.encode_local_position_ned(
                seq=10, time_boot_ms=0, x=3.0, y=4.0, z=-1.0, vx=1.0, vy=0.0, vz=0.0,
                sysid=7, compid=42,
            ),
            bridge.encode_altitude(seq=11, time_usec=0, altitude_relative=5.0, sysid=7, compid=42),
            bridge.encode_heartbeat(seq=12, sysid=7, compid=1),
        ]
    )
    assert adapter.poll(now=100.0) == 3
    assert adapter.frames_decoded == 3
    assert adapter.decode_error_count == 0
    assert adapter.frames_filtered == 3
    assert adapter.pose().east == pytest.approx(4.0)
    assert adapter.pose().north == pytest.approx(3.0)
    assert adapter.altitude_m() == pytest.approx(5.0)
    assert adapter.fresh(now=100.0) is True


def test_duplicate_is_live_and_only_genuinely_older_frames_are_dropped():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=5),
            bridge.encode_local_position_ned(
                seq=10, time_boot_ms=0, x=10.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ]
    )
    assert adapter.poll(now=100.0) == 2
    assert adapter.pose().north == pytest.approx(10.0)

    transport.inbox.extend(
        [
            bridge.encode_local_position_ned(
                seq=11, time_boot_ms=0, x=20.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            ),
            # A repeat of the newest seq is still live and is applied.
            bridge.encode_local_position_ned(
                seq=11, time_boot_ms=0, x=99.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            ),
            # Genuinely older (modular delta 254) is dropped.
            bridge.encode_local_position_ned(
                seq=9, time_boot_ms=0, x=5.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ]
    )
    assert adapter.poll(now=100.1) == 2
    assert adapter.frames_duplicate == 1
    assert adapter.frames_dropped_stale == 1
    assert adapter.pose().north == pytest.approx(99.0)
    assert adapter.frames_decoded == 4


def test_constant_sequence_feed_stays_live():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.extend(
        bridge.encode_local_position_ned(
            seq=7, time_boot_ms=0, x=float(i), y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
        for i in range(5)
    )
    assert adapter.poll(now=100.0) == 5
    assert adapter.frames_decoded == 5
    assert adapter.frames_duplicate == 4
    assert adapter.frames_dropped_stale == 0
    assert adapter.pose().north == pytest.approx(4.0)


def test_sender_restart_is_tolerated_from_the_second_frame():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=5, time_boot_ms=0, x=5.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.0) == 1

    # Restart at 0 is far outside the window: the first frame is dropped ...
    for seq, north in ((0, 100.0), (1, 101.0), (2, 102.0)):
        transport.inbox.append(
            bridge.encode_local_position_ned(
                seq=seq, time_boot_ms=0, x=north, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            )
        )
    assert adapter.poll(now=100.1) == 2
    assert adapter.frames_dropped_stale == 1
    assert adapter.pose().north == pytest.approx(102.0)

    # ... and a restart that happens to land inside the window is immediate.
    other = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), heartbeat_interval_s=None)
    other._transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=200, time_boot_ms=0, x=1.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    assert other.poll(now=100.0) == 1
    other._transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=2.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    assert other.poll(now=100.1) == 1
    assert other.frames_dropped_stale == 0
    assert other.pose().north == pytest.approx(2.0)


def test_large_forward_jump_is_accepted():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.extend(
        bridge.encode_local_position_ned(
            seq=seq, time_boot_ms=0, x=float(seq), y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
        for seq in (10, 110, 111)
    )
    assert adapter.poll(now=100.0) == 3
    assert adapter.frames_dropped_stale == 0
    assert adapter.pose().north == pytest.approx(111.0)


def test_sequence_wrap_255_to_0_is_accepted_without_stale_drop():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    adapter._seq = 255
    adapter.send(Command(0.0, 0.1, 0.0))
    adapter.send(Command(0.0, 0.2, 0.0))
    assert [bridge.decode_frame(datagram).seq for datagram in transport.sent] == [255, 0]

    transport.inbox.extend(transport.sent)
    assert adapter.poll(now=100.0) == 2
    assert adapter.frames_decoded == 2
    assert adapter.frames_dropped_stale == 0
    assert adapter.frames_filtered == 0


def test_poll_heartbeat_is_rate_limited_and_can_be_disabled():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, heartbeat_interval_s=1.0)
    adapter.poll(now=100.0)
    assert len(transport.sent) == 1
    beat = bridge.decode_frame(transport.sent[0])
    assert beat.msgid == bridge.MSG_HEARTBEAT
    assert beat.fields == {
        "custom_mode": 0,
        "type": 2,
        "autopilot": 0,
        "base_mode": 0,
        "system_status": 4,
        "mavlink_version": 3,
    }

    adapter.poll(now=100.5)
    assert len(transport.sent) == 1
    adapter.poll(now=101.0)
    assert len(transport.sent) == 2
    assert bridge.decode_frame(transport.sent[1]).seq == 1

    adapter.heartbeat_interval_s = 0.0
    adapter.poll(now=102.0)
    assert len(transport.sent) == 2


def test_heartbeat_interval_none_sends_no_heartbeat():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    assert adapter.poll(now=100.0) == 0
    assert transport.sent == []
    transport.inbox.append(bridge.encode_heartbeat(seq=0))
    assert adapter.poll(now=101.0) == 1
    assert transport.sent == []


def test_send_heartbeat_is_manual_and_carries_the_adapter_ids():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), system_id=9, component_id=4)
    adapter.send_heartbeat(now=100.0)
    beat = bridge.decode_frame(transport.sent[0])
    assert beat.sysid == 9
    assert beat.compid == 4
    assert beat.seq == 0


def test_fresh_fails_closed_on_missing_or_stale_telemetry():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock)
    assert adapter.fresh() is False
    assert adapter.manual_kill_active() is True
    assert adapter.pose() == bridge.Pose(0.0, 0.0, 0.0)
    assert adapter.altitude_m() == 0.0

    feed_fresh(adapter, now=100.0)
    assert adapter.fresh(now=102.0) is True
    assert adapter.manual_kill_active(now=102.0) is False
    assert adapter.fresh(now=102.001) is False
    assert adapter.manual_kill_active(now=103.0) is True
    # Sending while stale is still allowed; the supervisor decides.
    adapter.send(Command(0.0, 0.0, 0.0))
    # One automatic poll HEARTBEAT plus the explicit command.
    assert len(adapter._transport.sent) == 2
    last = bridge.decode_frame(adapter._transport.sent[-1])
    assert last.msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED


def test_decode_errors_are_counted_and_do_not_raise():
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=Clock())
    adapter._transport.inbox.extend([b"garbage", bridge.encode_heartbeat(seq=0)])
    assert adapter.poll(now=100.0) == 1
    assert adapter.decode_error_count == 1
    assert adapter.frames_decoded == 1
    assert adapter._last_heartbeat_s == 100.0


def test_rc_kill_latches_threshold_invalid_value_and_chancount():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock, kill_channel=6, kill_threshold_us=1500)
    feed_fresh(adapter, now=100.0, kill_raw=1400)
    assert adapter.manual_kill_active(now=100.0) is False

    feed_fresh(adapter, now=100.5, kill_raw=1800)
    assert adapter.manual_kill_active(now=100.5) is True

    # Latch survives release.
    feed_fresh(adapter, now=101.0, kill_raw=1000)
    assert adapter.manual_kill_active(now=101.0) is True

    # 0xFFFF is invalid and kills even below the threshold.
    other = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), kill_channel=6)
    feed_fresh(other, now=100.0, kill_raw=0xFFFF)
    assert other.manual_kill_active(now=100.0) is True

    # A chancount below the kill channel is ignored.
    short = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), kill_channel=6)
    short._transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=0.0, y=0.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=2.0),
            bridge.encode_rc_channels(
                seq=3, time_boot_ms=0, channels=[1000, 1000, 1000, 1000, 1000, 2000], chancount=5
            ),
        ]
    )
    short.poll(now=100.0)
    assert short.manual_kill_active(now=100.0) is False


def test_send_clamps_encodes_velocity_yaw_rate_and_increments_seq():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        hover_speed_mps=2.0,
        climb_speed_mps=1.0,
        yaw_rate_dps=60.0,
    )
    clock.t = 100.25
    adapter.send(Command(2.5, -2.5, 0.5))
    first = bridge.decode_frame(transport.sent[0])
    assert first.msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED
    assert first.seq == 0
    assert first.fields["time_boot_ms"] == 250
    assert first.fields["vx"] == pytest.approx(-2.0)
    assert first.fields["vy"] == 0.0
    assert first.fields["vz"] == pytest.approx(-0.5)
    assert first.fields["yaw_rate"] == pytest.approx(math.radians(60.0))
    assert first.fields["type_mask"] == 0x05C7
    assert first.fields["target_system"] == 1
    assert first.fields["target_component"] == 1
    assert first.fields["coordinate_frame"] == bridge.MAV_FRAME_BODY_NED

    adapter.send(Command(0.0, 0.0, 0.0))
    assert bridge.decode_frame(transport.sent[1]).seq == 1

    from types import SimpleNamespace

    with pytest.raises(ValueError, match="finite"):
        Command(float("nan"), 0.0, 0.0)
    with pytest.raises(bridge.MavlinkError, match="finite"):
        adapter.send(SimpleNamespace(yaw=float("nan"), forward=0.0, climb=0.0))
    assert len(transport.sent) == 2


def test_safety_supervisor_step_adapter_latches_kill_and_reset_rules():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock, kill_channel=6)
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0))
    feed_fresh(adapter, now=100.0, kill_raw=1900)

    safe = supervisor.step_adapter(adapter, Command(0.5, 0.5, 0.5))
    assert safe.kill_latched is True
    assert safe.command == Command(0.0, 0.0, 0.0)
    sent = bridge.decode_frame(adapter._transport.sent[-1])
    assert sent.fields["vx"] == 0.0
    assert sent.fields["vz"] == 0.0
    assert sent.fields["yaw_rate"] == 0.0

    with pytest.raises(ValueError, match="while manual kill is active"):
        supervisor.reset_kill(manual_kill_active=True, confirmed_disarmed=True)
    with pytest.raises(ValueError, match="confirmed_disarmed"):
        supervisor.reset_kill(manual_kill_active=False, confirmed_disarmed=False)
    supervisor.reset_kill(manual_kill_active=False, confirmed_disarmed=True)
    resumed = supervisor.filter(Command(0.1, 0.2, 0.0), adapter.pose(), adapter.altitude_m(), False)
    assert resumed.command == Command(0.1, 0.2, 0.0)


def test_safety_supervisor_zeroes_stale_adapter_commands_fail_closed():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock)
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0))
    feed_fresh(adapter, now=100.0)
    clock.t = 105.0
    safe = supervisor.step_adapter(adapter, Command(0.5, 0.5, 0.5))
    assert safe.kill_latched is True
    assert safe.command == Command(0.0, 0.0, 0.0)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(hover_speed_mps=0.0), "hover_speed_mps"),
        (dict(hover_speed_mps=-1.0), "hover_speed_mps"),
        (dict(hover_speed_mps=float("nan")), "hover_speed_mps"),
        (dict(climb_speed_mps=0.0), "climb_speed_mps"),
        (dict(yaw_rate_dps=float("inf")), "yaw_rate_dps"),
        (dict(stale_after_s=0.0), "stale_after_s"),
        (dict(kill_channel=0), "kill_channel"),
        (dict(kill_channel=19), "kill_channel"),
        (dict(kill_threshold_us=-1), "kill_threshold_us"),
        (dict(kill_threshold_us=70000), "kill_threshold_us"),
        (dict(system_id=0), "system_id"),
        (dict(system_id=256), "system_id"),
        (dict(target_component=256), "target_component"),
        (dict(accept_system_id=0), "accept_system_id"),
        (dict(accept_system_id=256), "accept_system_id"),
        (dict(accept_component_id=-1), "accept_component_id"),
        (dict(accept_component_id=256), "accept_component_id"),
        (dict(heartbeat_interval_s=-0.5), "heartbeat_interval_s"),
        (dict(heartbeat_interval_s=float("inf")), "heartbeat_interval_s"),
    ],
)
def test_constructor_validation(kwargs, match):
    with pytest.raises(ValueError, match=match):
        bridge.MavlinkAdapter(FakeTransport(), **kwargs)


def test_poll_rejects_max_datagrams_below_one():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    with pytest.raises(ValueError, match="max_datagrams"):
        adapter.poll(now=100.0, max_datagrams=0)
    with pytest.raises(ValueError, match="max_datagrams"):
        adapter.poll(now=100.0, max_datagrams=4097)
    assert transport.sent == []

    transport.inbox.append(bridge.encode_heartbeat(seq=0))
    assert adapter.poll(now=100.0, max_datagrams=1) == 1


def test_poll_max_datagrams_processes_one_and_discards_the_rest_of_the_batch():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.extend(
        [
            bridge.encode_local_position_ned(
                seq=0, time_boot_ms=0, x=5.0, y=7.0, z=-4.0, vx=0.0, vy=0.0, vz=0.0
            ),
            bridge.encode_local_position_ned(
                seq=1, time_boot_ms=0, x=9.0, y=11.0, z=-6.0, vx=0.0, vy=0.0, vz=0.0
            ),
        ]
    )
    # The transport drains the whole batch; poll processes one and discards the second.
    assert adapter.poll(now=100.0, max_datagrams=1) == 1
    assert adapter.frames_decoded == 1
    assert adapter.pose() == bridge.Pose(7.0, 5.0, 0.0)
    assert adapter.poll(now=100.0, max_datagrams=1) == 0
    assert adapter.pose() == bridge.Pose(7.0, 5.0, 0.0)

    transport.inbox.append(frame_with(250, b"\x00", seq=2))
    assert adapter.poll(now=100.0, max_datagrams=1) == 0
    assert adapter.decode_error_count == 1
    assert adapter.frames_filtered == 0
    assert adapter.frames_decoded == 1


def test_documented_quickstart_pattern_runs_end_to_end():
    from follow_me.controller import Command
    from follow_me.safety_supervisor import SafetySupervisor
    from follow_me.sitl_bridge import MavlinkAdapter, UdpTransport

    with UdpTransport() as transport:          # bound to 127.0.0.1 on an ephemeral port
        adapter = MavlinkAdapter(transport, kill_channel=6)
        supervisor = SafetySupervisor()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.bind(("127.0.0.1", 0))
            host, port = transport.local_address
            sender.sendto(bridge.encode_heartbeat(seq=0), (host, port))
            sender.sendto(
                bridge.encode_local_position_ned(
                    seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0
                ),
                (host, port),
            )
            sender.sendto(
                bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=3.0), (host, port)
            )
            deadline = time.monotonic() + 5.0
            while adapter.frames_decoded < 3 and time.monotonic() < deadline:
                adapter.poll()
                time.sleep(0.01)
            assert adapter.frames_decoded == 3
            safe = supervisor.step_adapter(adapter, Command(0.0, 0.5, 0.0))
            assert safe.kill_latched is False
            assert safe.command.forward == pytest.approx(0.5)

            sender.settimeout(0.05)
            sent = None
            while time.monotonic() < deadline:
                try:
                    candidate, _ = sender.recvfrom(bridge.MAX_FRAME_LEN)
                except socket.timeout:
                    continue
                frame = bridge.decode_frame(candidate)
                if frame.msgid == bridge.MSG_HEARTBEAT:
                    continue
                sent = frame
                break
            assert sent is not None
            assert sent.fields["vx"] == pytest.approx(0.5 * adapter.hover_speed_mps)


def test_adapter_close_is_idempotent_and_closes_the_transport():
    transport = bridge.UdpTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock())
    assert adapter.link_state == "no_peer"
    adapter.poll(now=100.0)
    adapter.close()
    adapter.close()
    assert adapter.link_state == "closed"
    assert transport.link_state == "closed"
    assert transport.poll() == []
    transport.close()
    with pytest.raises(bridge.MavlinkError, match="closed"):
        adapter.send(Command(0.0, 0.0, 0.0))
    assert adapter.poll(now=101.0) == 0


def test_step_adapter_polls_before_reading_state():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.append(bridge.encode_heartbeat(seq=0))
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0))
    supervisor.step_adapter(adapter, Command(0.0, 0.2, 0.0))
    assert adapter.frames_decoded == 1
    assert adapter.link_state == "peer_seen"


def test_udp_transport_loopback_round_trip():
    with bridge.UdpTransport() as transport:
        host, port = transport.local_address
        assert host == "127.0.0.1"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as external:
            external.bind(("127.0.0.1", 0))
            external.settimeout(0.05)
            external.sendto(bridge.encode_heartbeat(seq=0), (host, port))

            adapter = bridge.MavlinkAdapter(transport, clock=time.monotonic)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and adapter.frames_decoded == 0:
                adapter.poll(max_datagrams=4)
                if adapter.frames_decoded == 0:
                    time.sleep(0.01)
            assert adapter.frames_decoded == 1

            adapter.send(Command(0.0, 0.5, 0.0))
            received = None
            while time.monotonic() < deadline:
                try:
                    candidate, _ = external.recvfrom(bridge.MAX_FRAME_LEN)
                except socket.timeout:
                    continue
                if bridge.decode_frame(candidate).msgid == bridge.MSG_HEARTBEAT:
                    continue
                received = candidate
                break
            assert received is not None
            frame = bridge.decode_frame(received)
            assert frame.msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED
            assert frame.fields["vx"] == pytest.approx(1.0)


def test_udp_transport_requires_a_peer_before_send():
    with bridge.UdpTransport() as transport:
        with pytest.raises(bridge.MavlinkError, match="no peer"):
            transport.send(bridge.encode_heartbeat(seq=0))


def test_udp_transport_explicit_peer_rejects_spoofed_source():
    with bridge.UdpTransport() as transport:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as good:
            good.bind(("127.0.0.1", 0))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as spoof:
                spoof.bind(("127.0.0.1", 0))
                transport._peer = good.getsockname()
                host, port = transport.local_address
                spoof.sendto(bridge.encode_heartbeat(seq=0), (host, port))
                good.sendto(bridge.encode_heartbeat(seq=1), (host, port))

                adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
                deadline = time.monotonic() + 5.0
                while adapter.frames_decoded == 0 and time.monotonic() < deadline:
                    adapter.poll()
                    time.sleep(0.01)
                assert adapter.frames_decoded == 1
                assert adapter.frames_source_rejected == 1
                assert transport.source_rejected == 1
                assert transport.peer == good.getsockname()


def test_udp_transport_exposes_last_oserror_and_does_not_raise():
    with bridge.UdpTransport() as transport:
        transport._socket.close()
        assert transport.poll() == []
        assert transport.last_error is not None
        adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
        assert adapter.poll(now=100.0) == 0


def test_transport_oserror_is_counted_and_does_not_escape_poll_or_send():
    class RaisingTransport:
        def __init__(self) -> None:
            self.sent: list[bytes] = []

        def send(self, datagram: bytes) -> None:
            raise ConnectionResetError("boom")

        def poll(self) -> list[bytes]:
            raise OSError("read failed")

    adapter = bridge.MavlinkAdapter(RaisingTransport(), clock=Clock(), heartbeat_interval_s=None)
    assert adapter.poll(now=100.0) == 0
    assert adapter.transport_error_count == 1
    assert "read failed" in adapter.last_transport_error
    adapter.send(Command(0.0, 0.1, 0.0))
    assert adapter.transport_error_count == 2
    assert "boom" in adapter.last_transport_error


def test_decode_error_text_and_link_state_transitions():
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    assert adapter.link_state == "no_peer"
    transport.inbox.append(b"garbage")
    assert adapter.poll(now=100.0) == 0
    assert adapter.link_state == "peer_seen"
    assert adapter.decode_error_count == 1
    assert "too short" in adapter.last_decode_error


def test_kill_reason_distinguishes_stale_and_rc_causes():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock, kill_channel=6)
    assert adapter.kill_reason() == "stale"
    assert adapter.manual_kill_active() is True
    assert adapter.manual_kill_latched() is False

    feed_fresh(adapter, now=100.0, kill_raw=1800)
    assert adapter.kill_reason(now=100.0) == "rc"
    assert adapter.manual_kill_latched() is True

    # The RC cause outranks later staleness; the latch itself never clears.
    clock.t = 200.0
    assert adapter.kill_reason() == "rc"
    assert adapter.manual_kill_active() is True


def test_0xffff_invalid_rc_is_pinned_as_rc_invalid():
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), kill_channel=6)
    feed_fresh(adapter, now=100.0, kill_raw=0xFFFF)
    assert adapter.manual_kill_active(now=100.0) is True
    assert adapter.kill_reason(now=100.0) == "rc_invalid"


def test_healthy_telemetry_has_no_kill_reason_and_stale_latch_is_cause_stale():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock, kill_channel=6)
    feed_fresh(adapter, now=100.0)
    assert adapter.kill_reason(now=100.0) is None
    assert adapter.telemetry_fresh(now=100.0) is True

    clock.t = 110.0
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0))
    safe = supervisor.step_adapter(adapter, Command(0.1, 0.2, 0.0))
    assert safe.kill_latched is True
    assert safe.reasons == ("telemetry_stale",)

    # Fresh again: still latched with the stale cause until an explicit reset.
    clock.t = 100.0
    again = supervisor.filter(Command(0.1, 0.2, 0.0), adapter.pose(), adapter.altitude_m(), False)
    assert again.kill_latched is True
    assert again.reasons == ("telemetry_stale",)

    # A later real RC kill upgrades the cause.
    feed_fresh(adapter, now=110.0, kill_raw=1900)
    upgraded = supervisor.step_adapter(adapter, Command(0.1, 0.2, 0.0))
    assert upgraded.reasons == ("manual_kill_latched",)

    supervisor.reset_kill(manual_kill_active=False, confirmed_disarmed=True)
    assert supervisor.filter(Command(0.1, 0.2, 0.0), adapter.pose(), adapter.altitude_m(), False).kill_latched is False


def test_supervisor_predicts_with_adapter_limits_and_elapsed_dt():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        heartbeat_interval_s=None,
        hover_speed_mps=20.0,
        climb_speed_mps=10.0,
    )
    feed_fresh(adapter, now=100.0)
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=99, time_boot_ms=0, x=9.0, y=0.0, z=-3.0, vx=1.0, vy=0.0, vz=0.0
        )
    )
    adapter.poll(now=100.0)
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=10.0, max_altitude_m=30.0))

    # First step only establishes the clock; a naive lookahead would not clip.
    baseline = supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0))
    assert "geofence_radius" not in baseline.reasons

    # 0.5 s at 20 m/s predicts 10 m for full stick; 1 m of radius remains.
    clock.t = 100.5
    safe = supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0))
    assert "geofence_radius" in safe.reasons
    assert safe.command.forward == pytest.approx(0.1)
    sent = bridge.decode_frame(transport.sent[-1])
    assert sent.fields["vx"] == pytest.approx(2.0)

    # The same adapter climb speed clips at the ceiling so the step stays inside.
    transport.inbox.append(
        bridge.encode_altitude(seq=100, time_usec=0, altitude_relative=29.5)
    )
    clock.t = 101.0
    sup_alt = SafetySupervisor(SafetyEnvelope(max_radius_m=100.0, max_altitude_m=30.0))
    sup_alt._last_step_s = 100.5
    climb = sup_alt.step_adapter(adapter, Command(0.0, 0.0, 1.0))
    assert "altitude_ceiling" in climb.reasons
    assert climb.command.climb == pytest.approx(0.1)
    sent = bridge.decode_frame(transport.sent[-1])
    assert sent.fields["vz"] == pytest.approx(-1.0)


def test_heading_gate_keeps_previous_heading_on_slow_and_updates_on_fast_frames():
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), heartbeat_interval_s=None)
    transport = adapter._transport
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=0, time_boot_ms=0, x=0.0, y=0.0, z=0.0, vx=2.0, vy=0.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.0) == 1
    assert adapter.pose().heading_deg == pytest.approx(0.0)

    # 0.1/0.1 m/s is below the 0.3 m/s gate: heading stays.
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=1, time_boot_ms=0, x=1.0, y=1.0, z=0.0, vx=0.1, vy=0.1, vz=0.0
        )
    )
    assert adapter.poll(now=100.1) == 1
    assert adapter.pose().heading_deg == pytest.approx(0.0)

    # 2 m/s east is above the gate: heading updates to 90 degrees.
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=2, time_boot_ms=0, x=1.0, y=3.0, z=0.0, vx=0.0, vy=2.0, vz=0.0
        )
    )
    assert adapter.poll(now=100.2) == 1
    assert adapter.pose().heading_deg == pytest.approx(90.0)


def test_stale_position_and_altitude_freshness_edges():
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(FakeTransport(), clock=clock)
    feed_fresh(adapter, now=100.0)
    assert adapter.fresh(now=102.0) is True
    assert adapter.fresh(now=102.001) is False

    # Position stale on its own, heartbeat and altitude fresh.
    adapter._last_position_s = 99.9
    adapter._last_heartbeat_s = 102.0
    adapter._last_altitude_s = 102.0
    assert adapter.fresh(now=102.0) is False
    adapter._last_position_s = 100.1
    assert adapter.fresh(now=102.0) is True

    # Altitude stale on its own, heartbeat and position fresh.
    adapter._last_position_s = 102.0
    adapter._last_altitude_s = 99.9
    assert adapter.fresh(now=102.0) is False


def test_explicit_peer_is_known_at_construction_and_send_works_immediately():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2.0)
        with bridge.UdpTransport(peer=receiver.getsockname()) as transport:
            adapter = bridge.MavlinkAdapter(transport, clock=Clock())
            assert transport.link_state == "peer_seen"
            assert adapter.link_state == "peer_seen"

            adapter.send(Command(0.0, 0.5, 0.0))
            first, _ = receiver.recvfrom(bridge.MAX_FRAME_LEN)
            assert bridge.decode_frame(first).msgid == bridge.MSG_SET_POSITION_TARGET_LOCAL_NED

            # The automatic heartbeat is due immediately because the peer is known.
            adapter.poll(now=100.0)
            second, _ = receiver.recvfrom(bridge.MAX_FRAME_LEN)
            assert bridge.decode_frame(second).msgid == bridge.MSG_HEARTBEAT


def test_non_finite_now_does_not_poison_the_step_baseline():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, heartbeat_interval_s=None, hover_speed_mps=20.0
    )
    feed_fresh(adapter, now=100.0)
    transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=99, time_boot_ms=0, x=9.0, y=0.0, z=-3.0, vx=1.0, vy=0.0, vz=0.0
        )
    )
    adapter.poll(now=100.0)
    supervisor = SafetySupervisor(SafetyEnvelope(max_radius_m=10.0))

    supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0), now=float("nan"))
    assert supervisor._last_step_s is None

    # The next finite readings establish and use a real step as usual.
    supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0), now=100.0)
    safe = supervisor.step_adapter(adapter, Command(0.0, 1.0, 0.0), now=100.5)
    assert safe.reasons == ("geofence_radius",)
    assert safe.command.forward == pytest.approx(0.1)


def test_transport_error_with_its_own_counter_is_not_double_counted():
    class CountingRaisingTransport:
        def __init__(self) -> None:
            self.transport_errors = 0
            self.last_error: str | None = None

        def send(self, datagram: bytes) -> None:
            pass

        def poll(self) -> list[bytes]:
            if self.transport_errors == 0:
                self.transport_errors += 1
                self.last_error = "OSError: read failed"
                raise OSError("read failed")
            return []

    adapter = bridge.MavlinkAdapter(
        CountingRaisingTransport(), clock=Clock(), heartbeat_interval_s=None
    )
    assert adapter.poll(now=100.0) == 0
    assert adapter.transport_error_count == 1
    assert "read failed" in adapter.last_transport_error
    # A later successful poll must not re-count the already-absorbed error.
    assert adapter.poll(now=100.1) == 0
    assert adapter.transport_error_count == 1


def test_transport_send_error_with_its_own_counter_is_not_double_counted():
    class CountingRaisingSendTransport:
        def __init__(self) -> None:
            self.transport_errors = 0
            self.last_error: str | None = None
            self.sent: list[bytes] = []

        def send(self, datagram: bytes) -> None:
            self.transport_errors += 1
            self.last_error = "OSError: send failed"
            raise OSError("send failed")

        def poll(self) -> list[bytes]:
            return []

    # Manual send path.
    adapter = bridge.MavlinkAdapter(
        CountingRaisingSendTransport(), clock=Clock(), heartbeat_interval_s=None
    )
    adapter.send(Command(0.0, 0.1, 0.0))
    assert adapter.transport_error_count == 1
    assert "send failed" in adapter.last_transport_error
    assert adapter.poll(now=100.0) == 0
    assert adapter.transport_error_count == 1
    adapter.send_heartbeat(now=100.0)
    assert adapter.transport_error_count == 2
    assert adapter.poll(now=100.1) == 0
    assert adapter.transport_error_count == 2

    # Automatic heartbeat path.
    auto = bridge.MavlinkAdapter(CountingRaisingSendTransport(), clock=Clock())
    auto.poll(now=100.0)
    assert auto.transport_error_count == 1
    assert auto.poll(now=100.1) == 0
    assert auto.transport_error_count == 1


class WrapperTransport:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.inbox: list[bytes] = []
        self.closed = 0
        self.source_rejected = 0
        self.transport_errors = 0
        self.last_error: str | None = None
        self.local_address = ("127.0.0.1", 1234)
        self.peer: tuple[str, int] | None = None
        self.link_state = "peer_seen"

    def send(self, datagram: bytes) -> None:
        self.sent.append(datagram)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        out, self.inbox = self.inbox[:max_datagrams], self.inbox[max_datagrams:]
        return out

    def close(self) -> None:
        self.closed += 1


def test_altitude_refresh_is_rate_limited_and_uses_component_190() -> None:
    inner = WrapperTransport()
    clock = Clock(50.0)
    transport = bridge.AltitudeRefreshTransport(inner, clock=clock)

    inner.inbox.append(
        bridge.encode_local_position_ned(
            seq=7, time_boot_ms=0, x=1.0, y=2.0, z=-4.5, vx=0.0, vy=0.0, vz=0.0, sysid=9
        )
    )
    first = transport.poll()
    assert len(first) == 2
    synthetic = bridge.decode_frame(first[1])
    assert synthetic.msgid == bridge.MSG_ALTITUDE
    assert synthetic.compid == bridge.SYNTHETIC_ALTITUDE_COMPID
    assert synthetic.sysid == 9
    assert synthetic.seq == 0
    assert synthetic.fields["altitude_relative"] == 4.5
    assert transport.last_rc_time is None

    clock.t += 0.099
    inner.inbox.append(
        bridge.encode_local_position_ned(
            seq=8, time_boot_ms=0, x=1.0, y=2.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0, sysid=9
        )
    )
    assert len(transport.poll()) == 1
    assert transport.synthetic_altitudes == 1

    clock.t += 0.002
    inner.inbox.append(
        bridge.encode_local_position_ned(
            seq=9, time_boot_ms=0, x=1.0, y=2.0, z=-5.5, vx=0.0, vy=0.0, vz=0.0, sysid=9
        )
    )
    frames = transport.poll()
    assert len(frames) == 2
    synthetic = bridge.decode_frame(frames[1])
    assert synthetic.seq == 1
    assert synthetic.fields["altitude_relative"] == 5.5
    assert transport.synthetic_altitudes == 2


def test_altitude_refresh_never_exceeds_max_datagrams() -> None:
    inner = WrapperTransport()
    clock = Clock(60.0)
    transport = bridge.AltitudeRefreshTransport(inner, clock=clock)
    inner.inbox.append(
        bridge.encode_local_position_ned(
            seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0, sysid=9
        )
    )
    first = transport.poll(max_datagrams=1)
    assert len(first) == 1
    assert bridge.decode_frame(first[0]).msgid == bridge.MSG_LOCAL_POSITION_NED
    assert transport.synthetic_altitudes == 0
    second = transport.poll(max_datagrams=1)
    assert len(second) == 1
    assert bridge.decode_frame(second[0]).msgid == bridge.MSG_ALTITUDE


def test_altitude_refresh_counts_decode_failures_and_delegates() -> None:
    inner = WrapperTransport()
    transport = bridge.AltitudeRefreshTransport(inner, clock=Clock())

    inner.inbox.append(b"\xfd\x01\x00\x00\x00\x01\x01\x00\x00\x00\x00")
    inner.inbox.append(
        bytes((bridge.MAVLINK_V2_STX, 1, 0, 0, 0, 1, 1)) + (9999).to_bytes(3, "little") + b"\x00"
    )
    assert len(transport.poll()) == 2
    assert transport.known_decode_failures == 1
    assert transport.unknown_frames == 1

    transport.send(b"junk")
    assert transport.outbound_decode_failures == 1
    good = bridge.encode_heartbeat(seq=0)
    transport.send(good)
    assert inner.sent == [b"junk", good]
    assert transport.outbound_msg_counts[bridge.MSG_HEARTBEAT] == 1

    inner.source_rejected = 3
    inner.transport_errors = 2
    inner.last_error = "boom"
    assert transport.source_rejected == 3
    assert transport.transport_errors == 2
    assert transport.last_error == "boom"
    assert transport.local_address == ("127.0.0.1", 1234)

    transport.close()
    transport.close()
    assert inner.closed == 1
    assert transport.poll() == []
    with pytest.raises(bridge.MavlinkError):
        transport.send(good)


def test_altitude_refresh_records_recent_frames_for_all_known_messages() -> None:
    inner = WrapperTransport()
    transport = bridge.AltitudeRefreshTransport(inner, clock=Clock(50.0))
    hb = bridge.encode_heartbeat(seq=10)
    att = bridge.encode_attitude(seq=11, time_boot_ms=100, yaw=0.5)
    pos = bridge.encode_local_position_ned(
        seq=12, time_boot_ms=200, x=1.0, y=2.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0
    )
    rc = bridge.encode_rc_channels(seq=13, time_boot_ms=300, channels=[1500] * 18)
    inner.inbox.extend([hb, att, pos, rc])
    frames = transport.poll()
    assert len(frames) == 5  # 4 inbound + 1 synthetic ALTITUDE
    assert [(s, c, q) for s, c, q, _ in transport.recent_frames] == [
        (1, 1, 10),
        (1, 1, 11),
        (1, 1, 12),
        (1, 1, 13),
    ]
    assert [(s, c, q) for s, c, q, _ in transport.recent_positions] == [(1, 1, 12)]
    assert transport.inbound_msg_counts[bridge.MSG_ATTITUDE] == 1


@functools.lru_cache(maxsize=1)
def load_harness():
    try:
        import pymavlink  # noqa: F401
    except ImportError:
        pymavlink = types.ModuleType("pymavlink")
        pymavlink.mavutil = types.ModuleType("pymavlink.mavutil")
        sys.modules["pymavlink"] = pymavlink
        sys.modules["pymavlink.mavutil"] = pymavlink.mavutil
    path = Path(__file__).resolve().parents[1] / "tools" / "sitl_bridge_live_harness.py"
    spec = importlib.util.spec_from_file_location("sitl_bridge_live_harness", path)
    assert spec is not None and spec.loader is not None
    harness = importlib.util.module_from_spec(spec)
    assert spec.name is not None
    sys.modules[spec.name] = harness
    spec.loader.exec_module(harness)
    return harness


def test_harness_threads_stop_safely_before_start_and_stop_twice() -> None:
    harness = load_harness()

    adapter = bridge.MavlinkAdapter(FakeTransport())
    poller = harness.Poller(adapter, threading.RLock())
    poller.stop()
    poller.stop()
    assert poller._stop_event.is_set()
    assert poller.error is None

    sender = harness.RcSender(0)
    sender.stop()
    sender.stop()
    assert sender._stop_event.is_set()
    assert sender._sock.fileno() == -1


def test_accept_component_id_one_filters_component_190_synthetic_altitude() -> None:
    transport = FakeTransport()
    clock = Clock()
    adapter = bridge.MavlinkAdapter(transport, accept_component_id=1, clock=clock)
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0),
            bridge.encode_altitude(seq=0, time_usec=0, altitude_relative=99.0, compid=190),
            bridge.encode_altitude(seq=1, time_usec=0, altitude_relative=4.5, compid=1),
        ]
    )
    assert adapter.poll(now=100.0) == 2
    assert adapter.frames_filtered == 1
    assert adapter.altitude_m() == 4.5

    only_synthetic = FakeTransport()
    other = bridge.MavlinkAdapter(only_synthetic, accept_component_id=1, clock=Clock())
    only_synthetic.inbox.append(bridge.encode_altitude(seq=0, time_usec=0, altitude_relative=99.0, compid=190))
    assert other.poll(now=100.0) == 0
    assert other.frames_filtered == 1
    assert other.altitude_m() == 0.0


def passing_fence_observation(harness):
    return harness.FenceObservation(
        initial_status_seen=True,
        breach_status_seen=True,
        breach_type=harness.FENCE_BREACH_BOUNDARY,
        breach_count=1,
        breach_distance_m=30.4,
        statustexts=["Circle fence breached"],
        mode_rtl=True,
        mode_rtl_last=True,
        armed=True,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_forward_at_breach=1.0,
        forward_frame_beyond_fence=True,
        return_decrease_m=3.0,
        breach_cleared=True,
        final_distance_m=20.0,
    )


def test_harness_scenario_parser_defaults_to_default_and_accepts_fence_and_altitude() -> None:
    harness = load_harness()
    assert harness.parse_args([]).scenario == "default"
    assert harness.parse_args(["--scenario", "fence"]).scenario == "fence"
    assert harness.parse_args(["--scenario", "altitude"]).scenario == "altitude"
    assert harness.parse_args(["--report", "/tmp/x.json", "--scenario", "fence"]).report == "/tmp/x.json"
    with pytest.raises(SystemExit):
        harness.parse_args(["--scenario", "other"])


def test_harness_new_report_sets_scenario_before_temp_creation() -> None:
    harness = load_harness()
    args = harness.parse_args(["--scenario", "altitude", "--report", "/tmp/alt-report.json"])
    report = harness.new_report(args)
    assert report.scenario == "altitude"
    assert report.report_path == Path("/tmp/alt-report.json")


def test_harness_fence_params_are_additive_and_emit_one_fence_enable() -> None:
    harness = load_harness()
    base = harness.param_lines("default")
    assert base == harness.PARAM_LINES
    assert "FENCE_ENABLE 0" in base
    for scenario, expected_type, expected_cap in (("fence", "2", "30"), ("altitude", "1", "12")):
        lines = harness.param_lines(scenario)
        assert lines.count("FENCE_ENABLE 1") == 1
        assert "FENCE_ENABLE 0" not in lines
        for name, expected in (
            ("FENCE_TYPE", expected_type),
            ("FENCE_ACTION", "1"),
            ("FENCE_RADIUS", "30"),
            ("FENCE_MARGIN", "2"),
            ("FENCE_ALT_MAX", expected_cap),
            ("FENCE_AUTOENABLE", "0"),
            ("AVOID_ENABLE", "0"),
            ("RTL_ALT", "500"),
            ("RTL_SPEED", "500"),
            ("RTL_CONE_SLOPE", "3"),
        ):
            assert f"{name} {expected}" in lines
        for line in base:
            if line != "FENCE_ENABLE 0":
                assert line in lines
    with pytest.raises(ValueError):
        harness.param_lines("other")


def test_harness_fence_param_readback_mismatches_fail_closed() -> None:
    harness = load_harness()
    for scenario in ("fence", "altitude"):
        values = dict(harness.fence_expected(scenario))
        assert harness.fence_param_mismatches(values, scenario) == []
    assert harness.fence_expected("fence")["FENCE_TYPE"] == 2.0
    assert harness.fence_expected("altitude")["FENCE_TYPE"] == 1.0
    assert harness.fence_expected("altitude")["FENCE_ALT_MAX"] == 12.0
    values = dict(harness.fence_expected("altitude"))
    values["FENCE_ENABLE"] = 0.0
    values["FENCE_ALT_MAX"] = None
    values["AVOID_ENABLE"] = 4.0
    mismatches = harness.fence_param_mismatches(values, "altitude")
    assert any(item.startswith("FENCE_ENABLE=") for item in mismatches)
    assert any(item.startswith("FENCE_ALT_MAX=") for item in mismatches)
    assert any(item.startswith("AVOID_ENABLE=") for item in mismatches)
    assert not any(item.startswith("FENCE_ACTION=") for item in mismatches)
    with pytest.raises(ValueError):
        harness.fence_expected("other")


def test_harness_fence_status_and_statustext_helpers() -> None:
    harness = load_harness()
    msg = types.SimpleNamespace(breach_status=1, breach_count=3, breach_type=3, breach_time=1234)
    assert harness.fence_status_fields(msg) == {
        "breach_status": 1,
        "breach_count": 3,
        "breach_type": 3,
        "breach_time_ms": 1234,
    }
    assert harness.is_fence_breach_text("Circle fence breached")
    assert harness.is_fence_breach_text("FENCE BREACHED")
    assert harness.is_fence_breach_text("Fence breach")
    assert not harness.is_fence_breach_text("Fence breach cleared")
    assert not harness.is_fence_breach_text("FENCE BREACH CLEARED")
    assert harness.is_fence_cleared_text("Fence breach cleared")
    assert not harness.is_fence_breach_text("Arming motors")
    assert not harness.is_fence_breach_text("fence active")
    assert harness.is_maxalt_breach_text("Max Alt fence breached")
    assert not harness.is_maxalt_breach_text("Circle fence breached")
    assert not harness.is_maxalt_breach_text("fence active")


def test_harness_fence_evaluation_passes_a_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "fence"
    report.report_path = tmp_path / "report.json"
    assert harness.evaluate_fence_observation(report, passing_fence_observation(harness), 30.0) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True
    assert payload["scenario"] == "fence"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("initial_status_seen", False, "fence_status_stream_clear_before_breach"),
        ("breach_status_seen", False, "fence_breach_status"),
        ("breach_type", 2, "fence_breach_type_boundary"),
        ("breach_count", 0, "fence_breach_count"),
        ("breach_distance_m", 29.9, "fence_breach_distance_over_radius"),
        ("statustexts", ["Arming motors"], "fence_statustext_breach"),
        ("mode_rtl", False, "fence_mode_rtl"),
        ("mode_rtl_last", False, "fence_mode_stays_rtl"),
        ("armed", False, "fence_still_armed"),
        ("supervisor_clamped", True, "fence_supervisor_no_clamp"),
        ("supervisor_kill", True, "fence_supervisor_no_kill"),
        ("supervisor_forward_at_breach", 0.0, "fence_supervisor_forward_at_breach"),
        ("forward_frame_beyond_fence", False, "fence_forward_frame_beyond_fence"),
        ("return_decrease_m", 1.99, "fence_return_motion_2m"),
        ("breach_cleared", False, "fence_breach_cleared"),
        ("final_distance_m", 30.01, "fence_final_inside_radius"),
    ],
)
def test_harness_fence_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_fence_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_fence_observation(report, obs, 30.0)
    assert report.checks[check] is False


def passing_altitude_fence_observation(harness):
    return harness.AltitudeFenceObservation(
        initial_status_seen=True,
        breach_status_seen=True,
        breach_type=harness.FENCE_BREACH_MAXALT,
        breach_count=1,
        breach_altitude_m=12.3,
        statustexts=["Max Alt fence breached"],
        mode_rtl=True,
        mode_rtl_last=True,
        armed=True,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_climb_at_breach=1.0,
        climb_frame_above_cap=True,
        altitude_decrease_m=3.0,
        breach_cleared=True,
        final_altitude_m=9.0,
    )


def test_harness_altitude_fence_evaluation_passes_a_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "altitude"
    report.report_path = tmp_path / "report.json"
    assert (
        harness.evaluate_altitude_fence_observation(
            report, passing_altitude_fence_observation(harness), 12.0
        )
        is True
    )
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True
    assert payload["scenario"] == "altitude"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("initial_status_seen", False, "altitude_fence_status_stream_clear_before_breach"),
        ("breach_status_seen", False, "altitude_fence_breach_status"),
        ("breach_type", 3, "altitude_fence_breach_type_maxalt"),
        ("breach_count", 0, "altitude_fence_breach_count"),
        ("breach_altitude_m", 11.9, "altitude_fence_breach_at_or_above_cap"),
        ("statustexts", ["Circle fence breached"], "altitude_fence_statustext_maxalt"),
        ("mode_rtl", False, "altitude_fence_mode_rtl"),
        ("mode_rtl_last", False, "altitude_fence_mode_stays_rtl"),
        ("armed", False, "altitude_fence_still_armed"),
        ("supervisor_clamped", True, "altitude_fence_supervisor_no_clamp"),
        ("supervisor_kill", True, "altitude_fence_supervisor_no_kill"),
        ("supervisor_climb_at_breach", 0.0, "altitude_fence_supervisor_climb_at_breach"),
        ("climb_frame_above_cap", False, "altitude_fence_climb_frame_above_cap"),
        ("altitude_decrease_m", 1.99, "altitude_fence_descent_2m"),
        ("breach_cleared", False, "altitude_fence_breach_cleared"),
        ("final_altitude_m", 12.01, "altitude_fence_final_below_cap"),
    ],
)
def test_harness_altitude_fence_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_altitude_fence_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_altitude_fence_observation(report, obs, 12.0)
    assert report.checks[check] is False


def test_finish_adapter_stops_poller_before_close() -> None:
    harness = load_harness()
    events: list[str] = []

    class FakePoller:
        error = None

        def stop(self) -> None:
            events.append("stop")

    class FakeAdapter:
        link_state = "closed"
        frames_decoded = 0
        decode_error_count = 0

        def close(self) -> None:
            events.append("close")

        def send(self, _command) -> None:
            raise bridge.MavlinkError("closed")

    class FakeTransport:
        transport_errors = 0
        outbound_decode_failures = 0
        known_decode_failures = 0
        source_rejected = 0
        synthetic_altitudes = 0
        unknown_frames = 0

    report = harness.Report()
    harness.finish_adapter_a(report, FakePoller(), FakeAdapter(), FakeTransport())
    assert events[:2] == ["stop", "close"]
    assert report.checks["poller_a_error_none"] is True


def test_harness_report_write_requires_a_path_and_require_raises() -> None:
    harness = load_harness()
    report = harness.Report()
    with pytest.raises(RuntimeError):
        report.write()
    with pytest.raises(harness.HarnessFailure):
        report.require("fence_missing", False, "no breach")
    assert report.checks["fence_missing"] is False


def test_harness_report_failure_path_is_serialized(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.report_path = tmp_path / "report.json"
    report.scenario = "fence"
    report.check("fence_ok", True)
    report.check("fence_bad", False, "no reaction")
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is False
    assert payload["scenario"] == "fence"
    assert any(item.startswith("fence_bad") for item in payload["failures"])


def test_harness_scenario_parser_accepts_failsafe_scenarios() -> None:
    harness = load_harness()
    assert harness.parse_args(["--scenario", "rc_loss"]).scenario == "rc_loss"
    assert harness.parse_args(["--scenario", "gcs_loss"]).scenario == "gcs_loss"
    args = harness.parse_args(["--report", "/tmp/failsafe.json", "--scenario", "rc_loss"])
    assert args.report == "/tmp/failsafe.json"
    report = harness.new_report(args)
    assert report.scenario == "rc_loss"
    assert report.report_path == Path("/tmp/failsafe.json")


def test_harness_failsafe_params_enable_arming_checks_and_one_failsafe() -> None:
    harness = load_harness()
    default = harness.param_lines("default")
    assert "ARMING_CHECK 0" in default
    assert "FS_THR_ENABLE 0" in default
    assert "FS_GCS_ENABLE 0" in default
    for scenario in harness.FAILSAFE_SCENARIOS:
        lines = harness.param_lines(scenario)
        assert lines.count("ARMING_CHECK 1") == 1
        assert "ARMING_CHECK 0" not in lines
        assert lines.count("FS_THR_ENABLE 0") + lines.count("FS_THR_ENABLE 1") == 1
        assert lines.count("FS_GCS_ENABLE 0") + lines.count("FS_GCS_ENABLE 1") == 1
        assert "SIM_RC_FAIL 0" not in lines
        assert len(lines) == len(set(lines))
    rc_lines = harness.param_lines("rc_loss")
    assert "FS_THR_ENABLE 1" in rc_lines
    assert "FS_THR_VALUE 975" in rc_lines
    assert "RC_FS_TIMEOUT 1" in rc_lines
    assert "FS_GCS_ENABLE 0" in rc_lines
    gcs_lines = harness.param_lines("gcs_loss")
    assert "FS_GCS_ENABLE 1" in gcs_lines
    assert "FS_GCS_TIMEOUT 2" in gcs_lines
    assert "FS_THR_ENABLE 0" in gcs_lines
    assert "SYSID_MYGCS 255" in gcs_lines


def test_harness_failsafe_param_readback_mismatches_fail_closed() -> None:
    harness = load_harness()
    for scenario in harness.FAILSAFE_SCENARIOS:
        assert harness.failsafe_param_mismatches(dict(harness.failsafe_expected(scenario)), scenario) == []
    assert harness.failsafe_expected("rc_loss")["ARMING_CHECK"] == 1.0
    assert harness.failsafe_expected("rc_loss")["FS_THR_ENABLE"] == 1.0
    assert harness.failsafe_expected("rc_loss")["FS_GCS_ENABLE"] == 0.0
    assert harness.failsafe_expected("gcs_loss")["FS_GCS_ENABLE"] == 1.0
    assert harness.failsafe_expected("gcs_loss")["FS_GCS_TIMEOUT"] == 2.0
    for scenario, name in (
        ("rc_loss", "FS_THR_ENABLE"),
        ("rc_loss", "RC_FS_TIMEOUT"),
        ("gcs_loss", "FS_GCS_ENABLE"),
        ("gcs_loss", "FS_GCS_TIMEOUT"),
        ("rc_loss", "ARMING_CHECK"),
    ):
        values = dict(harness.failsafe_expected(scenario))
        values[name] = None
        assert any(item.startswith(f"{name}=") for item in harness.failsafe_param_mismatches(values, scenario))
    with pytest.raises(ValueError):
        harness.failsafe_expected("other")


class FakeMaster:
    target_system = 1
    target_component = 1

    def __init__(self) -> None:
        self.inbox: list[object] = []

    def recv_msg(self) -> object | None:
        return self.inbox.pop(0) if self.inbox else None


def heartbeat_message(harness, *, compid: int = 1, armed: bool = True, status: int = 5, mode: int = 6):
    return types.SimpleNamespace(
        get_type=lambda: "HEARTBEAT",
        get_srcSystem=lambda: 1,
        get_srcComponent=lambda: compid,
        base_mode=128 if armed else 0,
        system_status=status,
        custom_mode=mode,
    )


def statustext_message(text: str, compid: int = 1):
    return types.SimpleNamespace(
        get_type=lambda: "STATUSTEXT",
        get_srcSystem=lambda: 1,
        get_srcComponent=lambda: compid,
        text=text,
    )


def bare_runner(harness, master: FakeMaster | None = None) -> object:
    runner = object.__new__(harness.Runner)
    runner.master = master or FakeMaster()
    runner.lock = threading.RLock()
    runner.adapter = types.SimpleNamespace(now=lambda: time.monotonic())
    runner.supervisor = types.SimpleNamespace(
        step_adapter=lambda adapter, command, now=None: types.SimpleNamespace(
            clamped=False, reasons=[], kill_latched=False, command=command
        )
    )
    return runner


def test_harness_failsafe_ingest_filters_to_component_one_autopilot() -> None:
    harness = load_harness()
    runner = bare_runner(harness)
    obs = harness.FailsafeObservation(marker="radio failsafe")
    runner.ingest_failsafe(
        obs,
        [
            heartbeat_message(harness, compid=190),
            heartbeat_message(harness, compid=1, armed=True, status=5, mode=6),
        ],
        phase="active",
        rtl_custom_mode=6,
    )
    assert obs.armed is True
    assert obs.status_critical_seen is True
    assert obs.last_custom_mode == 6
    assert obs.mode_response is True and obs.mode_response_last is True
    assert len(obs.statustexts) == 0

    other = harness.FailsafeObservation(marker="radio failsafe")
    runner.ingest_failsafe(other, [heartbeat_message(harness, compid=1, armed=False, status=3, mode=3)], phase="active", rtl_custom_mode=6)
    assert other.armed is False
    assert other.mode_response is False


def test_harness_failsafe_ingest_marks_statustexts_per_phase() -> None:
    harness = load_harness()
    runner = bare_runner(harness)
    obs = harness.FailsafeObservation(marker="gcs failsafe")
    runner.ingest_failsafe(
        obs,
        [
            statustext_message("GCS Failsafe"),
            statustext_message("PreArm: GCS failsafe on"),
            statustext_message("GCS Failsafe Cleared"),
        ],
        phase="negative",
    )
    assert obs.negative_failsafe_seen is True
    assert obs.prearm_statustext_seen is True
    assert obs.cleared_statustext_seen is True
    assert obs.failsafe_statustext_seen is False
    runner.ingest_failsafe(obs, [statustext_message("GCS Failsafe")], phase="active")
    assert obs.failsafe_statustext_seen is True
    runner.ingest_failsafe(obs, [heartbeat_message(harness, status=3)], phase="clear")
    assert obs.clear_status_ok is True


def test_harness_failsafe_negative_evaluation_passes_and_fails_closed() -> None:
    harness = load_harness()
    report = harness.Report()
    obs = harness.FailsafeObservation(
        marker="radio failsafe",
        negative_failsafe_seen=True,
        negative_status_critical=True,
        negative_arming_result=4,
        negative_armed=False,
        statustexts=["PreArm: Radio failsafe on"],
    )
    assert harness.evaluate_negative_arming(report, obs, "rc_loss") is True
    assert all(report.checks.values())
    for field, value, check in (
        ("negative_failsafe_seen", False, "rc_loss_negative_failsafe_observed"),
        ("negative_status_critical", False, "rc_loss_negative_status_critical"),
        ("negative_arming_result", 0, "rc_loss_negative_arming_rejected"),
        ("negative_arming_result", None, "rc_loss_negative_arming_rejected"),
        ("negative_armed", True, "rc_loss_negative_arming_not_armed"),
        ("statustexts", [], "rc_loss_negative_arming_statustext"),
    ):
        broken = copy.copy(obs)
        setattr(broken, field, value)
        fresh = harness.Report()
        harness.evaluate_negative_arming(fresh, broken, "rc_loss")
        assert fresh.checks[check] is False


def test_harness_failsafe_clear_evaluation_passes_and_fails_closed() -> None:
    harness = load_harness()
    report = harness.Report()
    obs = harness.FailsafeObservation(
        marker="gcs failsafe", cleared_statustext_seen=True, clear_status_ok=True
    )
    assert harness.evaluate_failsafe_clear(report, obs, "gcs_loss") is True
    broken = copy.copy(obs)
    broken.cleared_statustext_seen = False
    broken.clear_status_ok = False
    fresh = harness.Report()
    harness.evaluate_failsafe_clear(fresh, broken, "gcs_loss")
    assert fresh.checks["gcs_loss_negative_failsafe_cleared"] is False
    assert fresh.checks["gcs_loss_negative_clear_status_ok"] is False


def passing_failsafe_observation(harness, marker: str = "radio failsafe"):
    return harness.FailsafeObservation(
        marker=marker,
        failsafe_statustext_seen=True,
        status_critical_seen=True,
        mode_response=True,
        mode_response_last=True,
        armed=True,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_tick_count=4,
        adapter_kill_reason=None,
        adapter_fresh=True,
        response_s=1.4,
    )


def test_harness_failsafe_evaluation_passes_a_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "rc_loss"
    report.report_path = tmp_path / "report.json"
    obs = passing_failsafe_observation(harness)
    assert harness.evaluate_failsafe_observation(report, obs, "rc_loss", 6.0) is True
    assert all(report.checks.values())
    report.write()
    assert json.loads(report.report_path.read_text(encoding="utf-8"))["pass"] is True


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("failsafe_statustext_seen", False, "rc_loss_failsafe_statustext"),
        ("status_critical_seen", False, "rc_loss_failsafe_status_critical"),
        ("mode_response", False, "rc_loss_failsafe_mode_rtl"),
        ("mode_response_last", False, "rc_loss_failsafe_mode_stays_rtl"),
        ("armed", False, "rc_loss_failsafe_still_armed"),
        ("supervisor_clamped", True, "rc_loss_supervisor_no_clamp"),
        ("supervisor_kill", True, "rc_loss_supervisor_no_kill"),
        ("supervisor_tick_count", 2, "rc_loss_supervisor_ticking_after_failsafe"),
        ("adapter_kill_reason", "rc", "rc_loss_adapter_not_killed"),
        ("adapter_fresh", False, "rc_loss_adapter_fresh"),
        ("response_s", None, "rc_loss_failsafe_response_time"),
        ("response_s", 6.01, "rc_loss_failsafe_response_time"),
    ],
)
def test_harness_failsafe_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_failsafe_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_failsafe_observation(report, obs, "rc_loss", 6.0)
    assert report.checks[check] is False


def test_harness_gcs_heartbeat_pauses_and_resumes() -> None:
    harness = load_harness()
    sent: list[tuple] = []
    master = types.SimpleNamespace(
        mav=types.SimpleNamespace(heartbeat_send=lambda *args: sent.append(args))
    )
    heartbeat = harness.GcsHeartbeat(master)
    heartbeat.start()
    deadline = time.monotonic() + 2.0
    while not sent and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sent
    heartbeat.pause()
    time.sleep(0.6)
    paused_count = len(sent)
    time.sleep(0.6)
    assert len(sent) == paused_count
    heartbeat.resume()
    deadline = time.monotonic() + 2.0
    while len(sent) == paused_count and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(sent) > paused_count
    heartbeat.stop()
    assert heartbeat.error is None


def test_harness_failsafe_tick_records_supervisor_reactions() -> None:
    harness = load_harness()
    runner = bare_runner(harness)
    runner.supervisor = types.SimpleNamespace(
        step_adapter=lambda adapter, command, now=None: types.SimpleNamespace(
            clamped=True,
            reasons=["geofence_radius"],
            kill_latched=True,
            command=command,
        )
    )
    obs = harness.FailsafeObservation(marker="rc_loss")
    runner.failsafe_tick(obs, phase="active")
    assert obs.supervisor_tick_count == 1
    assert obs.supervisor_clamped is True
    assert obs.supervisor_kill is True


def test_harness_select_injection_frames_handles_attitude_last_seq_race() -> None:
    harness = load_harness()
    pos_old = bridge.encode_local_position_ned(
        seq=5, time_boot_ms=0, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
    )
    pos_new = bridge.encode_local_position_ned(
        seq=10, time_boot_ms=100, x=1.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0
    )
    att_last = bridge.encode_attitude(seq=11, time_boot_ms=150, yaw=0.25)
    synth_alt = bridge.encode_altitude(seq=11, time_usec=150000, altitude_relative=5.0, compid=190)
    recent_frames = [
        (1, 1, 5, pos_old),
        (1, 1, 10, pos_new),
        (1, 1, 11, att_last),
        (1, 190, 11, synth_alt),
    ]
    # Even though last_seq=11 is an ATTITUDE frame (absent from recent_positions),
    # select_injection_frames finds the exact (1, 1) duplicate and an older (1, 1) frame.
    dup, old, captured = harness.select_injection_frames(recent_frames, 11)
    assert dup == att_last
    assert old == pos_new
    assert len(captured) == 3

    # Wrapping across 255 -> 0 also selects an older frame (delta > 128).
    wrap_old = bridge.encode_heartbeat(seq=250)
    wrap_last = bridge.encode_attitude(seq=2, time_boot_ms=200, yaw=0.0)
    dup2, old2, _ = harness.select_injection_frames(
        [(1, 1, 250, wrap_old), (1, 1, 2, wrap_last)], 2
    )
    assert dup2 == wrap_last
    assert old2 == wrap_old


def test_harness_scenario_parser_accepts_combined_scenario() -> None:
    harness = load_harness()
    assert harness.parse_args(["--scenario", "combined"]).scenario == "combined"
    args = harness.parse_args(["--report", "/tmp/combined.json", "--scenario", "combined"])
    report = harness.new_report(args)
    assert report.scenario == "combined"
    assert report.report_path == Path("/tmp/combined.json")


def test_harness_combined_params_enable_all_safety_layers_without_duplicates() -> None:
    harness = load_harness()
    lines = harness.param_lines("combined")
    names = [line.split()[0] for line in lines]
    assert len(names) == len(set(names)), "duplicate parameter in combined scenario"
    for removed in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0"):
        assert removed not in lines
    for required in (
        "ARMING_CHECK 1",
        "FENCE_ENABLE 1",
        "FENCE_TYPE 3",
        "FENCE_ACTION 1",
        "FENCE_RADIUS 30",
        "FENCE_ALT_MAX 30",
        "RTL_ALT 500",
        "RTL_ALT_FINAL 0",
        "RTL_LOIT_TIME 0",
        "FS_THR_ENABLE 1",
        "FS_THR_VALUE 975",
        "RC_FS_TIMEOUT 1",
        "FS_GCS_ENABLE 1",
        "FS_GCS_TIMEOUT 2",
        "SYSID_MYGCS 255",
        "BATT_FS_LOW_ACT 2",
        "BATT_LOW_TIMER 1",
        "BATT_LOW_VOLT 10.5",
        "BATT_ARM_VOLT 11.2",
    ):
        assert required in lines


def test_harness_combined_param_readback_mismatches_fail_closed() -> None:
    harness = load_harness()
    expected = harness.combined_expected()
    assert harness.combined_param_mismatches(dict(expected)) == []
    assert expected["FENCE_TYPE"] == 3.0
    assert expected["BATT_FS_LOW_ACT"] == 2.0
    assert expected["BATT_LOW_TIMER"] == 1.0
    for name in (
        "ARMING_CHECK",
        "FENCE_TYPE",
        "FS_THR_ENABLE",
        "FS_GCS_ENABLE",
        "BATT_FS_LOW_ACT",
        "BATT_LOW_VOLT",
        "BATT_ARM_VOLT",
        "RTL_ALT_FINAL",
    ):
        broken = dict(expected)
        broken[name] = None
        mismatches = harness.combined_param_mismatches(broken)
        assert any(item.startswith(f"{name}=") for item in mismatches)


def test_harness_combined_text_angle_and_message_ingestion_helpers() -> None:
    harness = load_harness()
    assert harness.angular_diff_deg(355.0, 353.0) == pytest.approx(2.0)
    assert harness.angular_diff_deg(1.0, 353.0) == pytest.approx(8.0)
    assert harness.angular_diff_deg(0.0, 353.0) == pytest.approx(7.0)
    assert harness.is_battery_prearm_text("PreArm: Battery 1 below minimum arming voltage")
    assert not harness.is_battery_prearm_text("PreArm: Radio failsafe on")
    assert harness.is_battery_failsafe_text("Battery Failsafe")
    assert not harness.is_battery_failsafe_text("Radio Failsafe")
    assert harness.is_disarming_text("Disarming motors")
    assert not harness.is_disarming_text("Arming motors")

    obs = harness.CombinedSafetyObservation()
    # Non-autopilot component 190 messages are ignored.
    harness._ingest_combined_messages(
        obs,
        [
            statustext_message("Battery Failsafe", compid=190),
            heartbeat_message(harness, compid=190, armed=False, status=5, mode=6),
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 1.0,
    )
    assert obs.battery_failsafe_statustext is False
    assert obs.rtl_mode_gcs is False
    assert obs.gcs_disarmed is False

    # Component-1 RTL, critical, battery failsafe, disarm text, and disarmed heartbeat update obs.
    fence_breach = types.SimpleNamespace(
        get_type=lambda: "FENCE_STATUS",
        get_srcSystem=lambda: 1,
        get_srcComponent=lambda: 1,
        breach_status=1,
        breach_count=1,
        breach_type=3,
        breach_time=500,
    )
    harness._ingest_combined_messages(
        obs,
        [
            statustext_message("Battery Failsafe", compid=1),
            heartbeat_message(harness, compid=1, armed=True, status=5, mode=6),
            statustext_message("SIM Hit ground at 0.50 m/s", compid=1),
            statustext_message("Disarming motors", compid=1),
            heartbeat_message(harness, compid=1, armed=False, status=5, mode=6),
            fence_breach,
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 2.0,
    )
    assert obs.battery_failsafe_statustext is True
    assert obs.status_critical_seen is True
    assert obs.rtl_mode_gcs is True
    assert obs.rtl_mode_stays_rtl is True
    assert obs.disarm_statustext is True
    assert obs.sim_hit_ground_seen is True
    assert obs.gcs_disarmed is True
    assert obs.no_fence_breach is False
    assert obs.rtl_response_s is not None and obs.disarm_time_s is not None

    # Transient RTL exit (RTL -> GUIDED -> RTL) must permanently fail rtl_mode_stays_rtl.
    flicker = harness.CombinedSafetyObservation()
    harness._ingest_combined_messages(
        flicker,
        [
            heartbeat_message(harness, compid=1, armed=True, status=5, mode=6),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=4),
            heartbeat_message(harness, compid=1, armed=False, status=5, mode=6),
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 1.0,
    )
    assert flicker.rtl_mode_exited is True
    assert flicker.rtl_mode_stays_rtl is False

    # Transient cleared fence breach (breach_status=0, breach_count=1) must fail no_fence_breach,
    # while a non-autopilot FENCE_STATUS (compid=190) is ignored.
    transient_fence = harness.CombinedSafetyObservation()
    harness._ingest_combined_messages(
        transient_fence,
        [
            types.SimpleNamespace(
                get_type=lambda: "FENCE_STATUS",
                get_srcSystem=lambda: 1,
                get_srcComponent=lambda: 190,
                breach_status=1,
                breach_count=2,
                breach_type=3,
                breach_time=500,
            ),
        ],
        target_system=1,
        rtl_custom_mode=6,
    )
    assert transient_fence.no_fence_breach is True
    harness._ingest_combined_messages(
        transient_fence,
        [
            types.SimpleNamespace(
                get_type=lambda: "FENCE_STATUS",
                get_srcSystem=lambda: 1,
                get_srcComponent=lambda: 1,
                breach_status=0,
                breach_count=1,
                breach_type=3,
                breach_time=500,
            ),
        ],
        target_system=1,
        rtl_custom_mode=6,
    )
    assert transient_fence.no_fence_breach is False

    # Re-arming after disarm must permanently invalidate gcs_disarmed.
    rearm = harness.CombinedSafetyObservation()
    harness._ingest_combined_messages(
        rearm,
        [
            heartbeat_message(harness, compid=1, armed=True, status=5, mode=6),
            heartbeat_message(harness, compid=1, armed=False, status=5, mode=6),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=6),
            heartbeat_message(harness, compid=1, armed=False, status=5, mode=6),
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 1.0,
    )
    assert rearm.gcs_rearmed_after_disarm is True
    assert rearm.gcs_disarmed is False

    # HOME_HEADING_DEG stays coupled directly to HOME.
    assert harness.HOME_HEADING_DEG == pytest.approx(float(harness.HOME.split(",")[3]))


def passing_combined_observation(harness):
    return harness.CombinedSafetyObservation(
        attitude_received=True,
        attitude_heading_deg=352.8,
        initial_autopilot_guided_disarmed=True,
        negative_arm_result=4,
        negative_armed=False,
        negative_statustexts=["PreArm: Battery 1 below minimum arming voltage"],
        valid_arm_result=0,
        valid_armed=True,
        follow_autopilot_guided_armed=True,
        follow_council_positive=True,
        follow_frame_sent=True,
        follow_motion_m=2.1,
        follow_attitude_fresh=True,
        follow_no_clamp_or_kill=True,
        statustexts=["Battery Failsafe", "Disarming motors"],
        battery_failsafe_statustext=True,
        status_critical_seen=True,
        rtl_mode_gcs=True,
        rtl_mode_stays_rtl=True,
        rtl_mode_adapter=True,
        rtl_response_s=1.3,
        no_fence_breach=True,
        altitude_before_rtl_m=4.96,
        min_altitude_m=0.0,
        final_altitude_m=0.0,
        final_home_distance_m=0.02,
        disarm_statustext=True,
        gcs_disarmed=True,
        adapter_disarmed=True,
        disarm_time_s=20.1,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_tick_count=60,
        adapter_kill_reason=None,
        adapter_fresh=True,
    )


def test_harness_combined_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "combined"
    report.report_path = tmp_path / "combined-report.json"
    assert harness.evaluate_combined_observation(report, passing_combined_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True
    assert payload["scenario"] == "combined"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("attitude_received", False, "combined_attitude_received"),
        ("attitude_heading_deg", 0.0, "combined_attitude_heading_aligned"),
        ("attitude_heading_deg", 90.0, "combined_attitude_heading_aligned"),
        ("attitude_heading_deg", None, "combined_attitude_heading_aligned"),
        ("initial_autopilot_guided_disarmed", False, "combined_initial_autopilot_guided_disarmed"),
        ("negative_arm_result", 0, "combined_negative_arm_rejected"),
        ("negative_arm_result", None, "combined_negative_arm_rejected"),
        ("negative_armed", True, "combined_negative_arm_not_armed"),
        ("negative_statustexts", [], "combined_negative_arm_prearm_text"),
        ("valid_arm_result", 4, "combined_valid_arm_accepted"),
        ("valid_armed", False, "combined_valid_arm_accepted"),
        ("follow_autopilot_guided_armed", False, "combined_follow_autopilot_guided_armed"),
        ("follow_council_positive", False, "combined_follow_council_positive"),
        ("follow_frame_sent", False, "combined_follow_frame_sent"),
        ("follow_motion_m", 1.99, "combined_follow_motion_2m"),
        ("follow_motion_m", float("inf"), "combined_follow_motion_2m"),
        ("follow_attitude_fresh", False, "combined_follow_attitude_fresh"),
        ("follow_no_clamp_or_kill", False, "combined_follow_no_clamp_or_kill"),
        ("battery_failsafe_statustext", False, "combined_battery_failsafe_statustext"),
        ("status_critical_seen", False, "combined_status_critical_seen"),
        ("rtl_mode_gcs", False, "combined_rtl_mode_gcs"),
        ("rtl_mode_stays_rtl", False, "combined_rtl_mode_stays_rtl"),
        ("rtl_mode_exited", True, "combined_rtl_mode_stays_rtl"),
        ("rtl_mode_adapter", False, "combined_rtl_mode_adapter"),
        ("rtl_response_s", None, "combined_rtl_response_time"),
        ("rtl_response_s", -0.1, "combined_rtl_response_time"),
        ("rtl_response_s", 6.01, "combined_rtl_response_time"),
        ("no_fence_breach", False, "combined_no_fence_breach"),
        ("altitude_before_rtl_m", 3.9, "combined_altitude_before_rtl_4m"),
        ("altitude_before_rtl_m", float("inf"), "combined_altitude_before_rtl_4m"),
        ("min_altitude_m", 0.5, "combined_rtl_descended_to_touchdown"),
        ("min_altitude_m", -1.0, "combined_rtl_descended_to_touchdown"),
        ("final_altitude_m", 0.5, "combined_rtl_descended_to_touchdown"),
        ("final_altitude_m", float("-inf"), "combined_rtl_descended_to_touchdown"),
        ("final_home_distance_m", 1.6, "combined_rtl_returned_home"),
        ("final_home_distance_m", -0.1, "combined_rtl_returned_home"),
        ("final_home_distance_m", None, "combined_rtl_returned_home"),
        ("disarm_statustext", False, "combined_disarm_statustext"),
        ("gcs_disarmed", False, "combined_gcs_auto_disarmed"),
        ("gcs_rearmed_after_disarm", True, "combined_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "combined_adapter_auto_disarmed"),
        ("disarm_time_s", None, "combined_auto_disarm_time"),
        ("disarm_time_s", -0.5, "combined_auto_disarm_time"),
        ("disarm_time_s", 45.1, "combined_auto_disarm_time"),
        ("supervisor_clamped", True, "combined_supervisor_no_clamp"),
        ("supervisor_kill", True, "combined_supervisor_no_kill"),
        ("supervisor_tick_count", 4, "combined_supervisor_ticking_during_rtl"),
        ("adapter_kill_reason", "stale", "combined_adapter_not_killed"),
        ("adapter_fresh", False, "combined_adapter_fresh"),
    ],
)
def test_harness_combined_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_combined_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_combined_observation(report, obs)
    assert report.checks[check] is False


# ---- Wave 2 (D32): COMMAND_LONG, COMMAND_ACK, FENCE_STATUS, SYS_STATUS & counter split ----


def test_wave2_pymavlink_golden_frames_truncated_full_extension_and_oversized():
    # Golden vectors verified byte-for-byte against pymavlink==2.4.50.
    cl_rtl = bridge.encode_command_long(
        seq=7,
        command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        target_system=1,
        target_component=1,
        confirmation=0,
        sysid=1,
        compid=190,
    )
    assert cl_rtl.hex() == (
        "fd2000000701be4c00000000000000000000000000000000000000000000000000000000000014000101a9f4"
    )
    cl_decoded = bridge.decode_frame(cl_rtl)
    assert cl_decoded.msgid == bridge.MSG_COMMAND_LONG
    assert cl_decoded.fields["command"] == 20
    assert cl_decoded.fields["target_system"] == 1
    assert cl_decoded.fields["target_component"] == 1
    assert cl_decoded.fields["confirmation"] == 0

    cl_full = bridge.encode_command_long(
        seq=8,
        command=400,
        target_system=1,
        target_component=1,
        confirmation=1,
        param1=1.0,
        param2=21196.0,
        param7=5.5,
        sysid=1,
        compid=190,
    )
    assert cl_full.hex() == (
        "fd2100000801be4c00000000803f0098a546000000000000000000000000000000000000b04090010101019b27"
    )

    ack_full = bridge.encode_command_ack(
        seq=9,
        command=20,
        result=0,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        sysid=1,
        compid=1,
    )
    assert ack_full.hex() == "fd0a00000901014d0000140000000000000001be5bbf"
    ack_decoded = bridge.decode_frame(ack_full)
    assert ack_decoded.msgid == bridge.MSG_COMMAND_ACK
    assert ack_decoded.fields["command"] == 20
    assert ack_decoded.fields["result"] == 0
    assert ack_decoded.fields["target_system"] == 1
    assert ack_decoded.fields["target_component"] == 190

    ack_trunc = bridge.encode_command_ack(seq=10, command=20, result=0, sysid=1, compid=1)
    assert ack_trunc.hex() == "fd0100000a01014d000014cf2b"
    assert bridge.decode_frame(ack_trunc).fields["target_component"] == 0

    fs_full = bridge.encode_fence_status(
        seq=11,
        breach_status=1,
        breach_count=2,
        breach_type=3,
        breach_time=123456,
        breach_mitigation=1,
        sysid=1,
        compid=1,
    )
    assert fs_full.hex() == "fd0900000b0101a2000040e2010002000103017939"
    fs_decoded = bridge.decode_frame(fs_full)
    assert fs_decoded.msgid == bridge.MSG_FENCE_STATUS
    assert fs_decoded.fields == {
        "breach_time": 123456,
        "breach_count": 2,
        "breach_status": 1,
        "breach_type": 3,
        "breach_mitigation": 1,
    }

    fs_zero = bridge.encode_fence_status(seq=12, sysid=1, compid=1)
    assert fs_zero.hex() == "fd0100000c0101a20000000497"
    assert all(v == 0 for v in bridge.decode_frame(fs_zero).fields.values())

    ss_31 = bridge.encode_sys_status(
        seq=13,
        onboard_control_sensors_present=0x1234,
        onboard_control_sensors_enabled=0x1200,
        onboard_control_sensors_health=0x1200,
        load=250,
        voltage_battery=12600,
        current_battery=1500,
        battery_remaining=97,
        sysid=1,
        compid=1,
    )
    assert ss_31.hex() == (
        "fd1f00000d0101010000341200000012000000120000fa003831dc05000000000000000000000000614ef8"
    )
    assert ss_31[1] == 31
    ss_31_dec = bridge.decode_frame(ss_31)
    assert ss_31_dec.fields["voltage_battery"] == 12600
    assert ss_31_dec.fields["battery_remaining"] == 97
    assert ss_31_dec.fields["onboard_control_sensors_health_extended"] == 0

    ss_43 = bridge.encode_sys_status(
        seq=14,
        onboard_control_sensors_present=0x1234,
        onboard_control_sensors_enabled=0x1200,
        onboard_control_sensors_health=0x1200,
        load=250,
        voltage_battery=12600,
        current_battery=-1,
        battery_remaining=-1,
        onboard_control_sensors_present_extended=1,
        onboard_control_sensors_enabled_extended=2,
        onboard_control_sensors_health_extended=3,
        sysid=1,
        compid=1,
    )
    assert ss_43.hex() == (
        "fd2800000e0101010000341200000012000000120000fa003831ffff000000000000000000000000ff01000000020000000318a3"
    )
    ss_43_dec = bridge.decode_frame(ss_43)
    assert ss_43_dec.fields["onboard_control_sensors_present_extended"] == 1
    assert ss_43_dec.fields["onboard_control_sensors_enabled_extended"] == 2
    assert ss_43_dec.fields["onboard_control_sensors_health_extended"] == 3

    # Oversized payloads reject with FrameError.
    for msgid, max_len, crc_extra in (
        (bridge.MSG_SYS_STATUS, 43, 124),
        (bridge.MSG_COMMAND_LONG, 33, 152),
        (bridge.MSG_COMMAND_ACK, 10, 143),
        (bridge.MSG_FENCE_STATUS, 9, 189),
    ):
        oversized = frame_with(msgid, b"\x00" * (max_len + 1), crc_extra=crc_extra)
        with pytest.raises(bridge.FrameError, match="exceeds expected"):
            bridge.decode_frame(oversized)


def test_unknown_message_error_splits_unknown_msgid_from_framing_errors():
    unknown = frame_with(250, b"\x00", seq=0)
    with pytest.raises(bridge.UnknownMessageError, match="unknown message id 250"):
        bridge.decode_frame(unknown)
    assert issubclass(bridge.UnknownMessageError, bridge.MavlinkError)
    assert not issubclass(bridge.UnknownMessageError, bridge.FrameError)
    with pytest.raises(bridge.UnknownMessageError, match="unknown message id 999"):
        bridge.encode_message(999, (), seq=0)

    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(), heartbeat_interval_s=None)
    transport.inbox.extend(
        [
            unknown,
            frame_with(251, b"\x01\x02", seq=1),
            b"\x30\x20",  # 2-byte short startup fragment -> FrameError
            b"\xfe" + bridge.encode_heartbeat(seq=0)[1:],  # bad magic -> FrameError
            bridge.encode_heartbeat(seq=2),
        ]
    )
    assert adapter.poll(now=100.0) == 1
    assert adapter.unknown_msgid_count == 2
    assert adapter.framing_error_count == 2
    assert adapter.decode_error_count == 4
    assert adapter.decode_error_count == adapter.unknown_msgid_count + adapter.framing_error_count
    assert adapter.frames_decoded == 1


def test_adapter_request_rtl_and_readonly_command_ack_fence_and_sys_status():
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        system_id=1,
        component_id=190,
        target_system=1,
        target_component=1,
        accept_system_id=1,
        heartbeat_interval_s=None,
    )
    assert adapter.last_command_ack() is None
    assert adapter.fence_status() is None
    assert adapter.fence_status_fresh(now=100.0) is False
    assert adapter.sys_status() is None
    assert adapter.sys_status_fresh(now=100.0) is False

    # Opt-in request_return_to_launch encodes COMMAND_LONG RTL.
    adapter.request_return_to_launch()
    adapter.request_return_to_launch(confirmation=2)
    f0 = bridge.decode_frame(transport.sent[0])
    f1 = bridge.decode_frame(transport.sent[1])
    assert f0.msgid == bridge.MSG_COMMAND_LONG
    assert f0.sysid == 1 and f0.compid == 190 and f0.seq == 0
    assert f0.fields["command"] == bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH
    assert f0.fields["target_system"] == 1 and f0.fields["target_component"] == 1
    assert f0.fields["confirmation"] == 0
    assert f1.seq == 1 and f1.fields["confirmation"] == 2
    with pytest.raises(bridge.FrameError, match="confirmation"):
        adapter.request_return_to_launch(confirmation=256)

    # Non-autopilot component (1, 154) and GCS-targeted ACK (255, 190) are ignored.
    transport.inbox.extend(
        [
            bridge.encode_command_ack(
                seq=0, command=20, result=4, target_system=1, target_component=190, sysid=1, compid=154
            ),
            bridge.encode_command_ack(
                seq=0, command=400, result=0, target_system=255, target_component=190, sysid=1, compid=1
            ),
            bridge.encode_fence_status(
                seq=1, breach_status=1, breach_count=9, breach_type=3, sysid=1, compid=154
            ),
            bridge.encode_sys_status(
                seq=2, voltage_battery=9999, battery_remaining=10, sysid=1, compid=154
            ),
        ]
    )
    assert adapter.poll(now=100.0) == 4
    assert adapter.last_command_ack() is None
    assert adapter.fence_status() is None
    assert adapter.sys_status() is None

    # Accepted autopilot frames populate frozen read-only snapshots without changing kill/fresh.
    transport.inbox.extend(
        [
            bridge.encode_command_ack(
                seq=1,
                command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
                result=bridge.MAV_RESULT_ACCEPTED,
                target_system=1,
                target_component=190,
                sysid=1,
                compid=1,
            ),
            bridge.encode_fence_status(
                seq=2,
                breach_status=1,
                breach_count=1,
                breach_type=3,
                breach_time=5000,
                breach_mitigation=1,
                sysid=1,
                compid=1,
            ),
            bridge.encode_sys_status(
                seq=3,
                onboard_control_sensors_present=7,
                onboard_control_sensors_enabled=7,
                onboard_control_sensors_health=7,
                load=210,
                voltage_battery=12600,
                current_battery=1800,
                battery_remaining=96,
                sysid=1,
                compid=1,
            ),
        ]
    )
    assert adapter.poll(now=100.5) == 3
    ack = adapter.last_command_ack()
    assert ack == bridge.CommandAck(
        command=20,
        result=0,
        progress=0,
        result_param2=0,
        target_system=1,
        target_component=190,
        updated_s=100.5,
    )
    assert adapter.last_command_ack(command=20) == ack
    assert adapter.last_command_ack(command=400) is None
    with pytest.raises(bridge.FrameError, match="command"):
        adapter.last_command_ack(command=-1)
    with pytest.raises(bridge.FrameError, match="command"):
        adapter.last_command_ack(command=70000)
    fs = adapter.fence_status()
    assert fs == bridge.FenceStatus(
        breach_status=1,
        breach_count=1,
        breach_type=3,
        breach_time_ms=5000,
        breach_mitigation=1,
        updated_s=100.5,
    )
    assert adapter.fence_status_fresh(now=102.5) is True
    assert adapter.fence_status_fresh(now=102.501) is False
    ss = adapter.sys_status()
    assert ss is not None
    assert ss.voltage_battery_mv == 12600
    assert ss.voltage_battery_v == pytest.approx(12.6)
    assert ss.battery_remaining_pct == 96
    assert adapter.sys_status_fresh(now=102.5) is True
    assert adapter.sys_status_fresh(now=102.501) is False
    # Read-only telemetry alone does NOT make fresh() true (still needs HB + pos + alt).
    assert adapter.fresh(now=100.5) is False

    # Broadcast ACK (target 0/0) is accepted, and UINT16_MAX battery voltage reports None.
    transport.inbox.extend(
        [
            bridge.encode_command_ack(seq=4, command=400, result=0, target_system=0, target_component=0),
            bridge.encode_sys_status(seq=5, voltage_battery=0xFFFF, battery_remaining=-1),
        ]
    )
    assert adapter.poll(now=101.0) == 2
    assert adapter.last_command_ack().command == 400
    assert adapter.last_command_ack(command=20) == ack
    assert adapter.sys_status().voltage_battery_v is None

    # Closed adapter refuses request_return_to_launch.
    adapter.close()
    with pytest.raises(bridge.MavlinkError, match="closed"):
        adapter.request_return_to_launch()


def test_harness_polygon_and_dynamic_rtl_parser_params_and_readback() -> None:
    harness = load_harness()
    for scenario in ("polygon", "dynamic_rtl"):
        args = harness.parse_args(["--scenario", scenario, "--report", f"/tmp/{scenario}.json"])
        assert args.scenario == scenario
        report = harness.new_report(args)
        assert report.scenario == scenario

    poly_lines = harness.param_lines("polygon")
    assert len([line.split()[0] for line in poly_lines]) == len(set(line.split()[0] for line in poly_lines))
    assert "ARMING_CHECK 0" not in poly_lines and "FENCE_ENABLE 0" not in poly_lines
    for req in ("ARMING_CHECK 1", "FENCE_ENABLE 1", "FENCE_TYPE 4", "FENCE_ACTION 1", "AVOID_ENABLE 0", "SR1_EXT_STAT 2"):
        assert req in poly_lines
    assert harness.polygon_param_mismatches(dict(harness.polygon_expected())) == []
    bad_poly = dict(harness.polygon_expected())
    bad_poly["FENCE_TYPE"] = 2.0
    assert any(m.startswith("FENCE_TYPE=") for m in harness.polygon_param_mismatches(bad_poly))

    dyn_lines = harness.param_lines("dynamic_rtl")
    assert len([line.split()[0] for line in dyn_lines]) == len(set(line.split()[0] for line in dyn_lines))
    for removed in ("ARMING_CHECK 0", "FENCE_ENABLE 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0"):
        assert removed not in dyn_lines
    for req in (
        "ARMING_CHECK 1",
        "FENCE_ENABLE 1",
        "FENCE_TYPE 3",
        "FS_THR_ENABLE 1",
        "FS_GCS_ENABLE 1",
        "SR1_EXT_STAT 2",
        "SIM_WIND_SPD 3",
        "SIM_WIND_TURB 1",
    ):
        assert req in dyn_lines
    assert harness.dynamic_rtl_param_mismatches(dict(harness.dynamic_rtl_expected())) == []
    bad_dyn = dict(harness.dynamic_rtl_expected())
    bad_dyn["SIM_WIND_SPD"] = None
    assert any(m.startswith("SIM_WIND_SPD=") for m in harness.dynamic_rtl_param_mismatches(bad_dyn))


def test_harness_polygon_upload_and_helpers() -> None:
    harness = load_harness()
    lat, lon = harness.en_to_latlon(-35.363261, 149.165230, 25.0, 25.0)
    assert lat > -35.363261 and lon > 149.165230
    assert harness.is_polygon_breach_text("Polygon fence breached")
    assert not harness.is_polygon_breach_text("Circle fence breached")
    assert harness.is_fence_cleared_text("Fence breach cleared")
    assert not harness.is_fence_cleared_text("Polygon fence breached")

    # Turning then stopping rider stays at configured radius inside fence.
    e0, n0, s0 = harness.dynamic_rider_position(0.0, 0.0, 0.0, 0.0)
    e4, n4, s4 = harness.dynamic_rider_position(4.0, 0.0, 0.0, 0.0)
    e9, n9, s9 = harness.dynamic_rider_position(9.0, 0.0, 0.0, 0.0)
    e12, n12, s12 = harness.dynamic_rider_position(12.0, 0.0, 0.0, 0.0)
    assert s0 is False and s4 is False and s9 is True and s12 is True
    assert math.hypot(e0, n0) == pytest.approx(harness.DYNAMIC_RTL_RIDER_RADIUS_M)
    assert math.hypot(e4, n4) == pytest.approx(harness.DYNAMIC_RTL_RIDER_RADIUS_M)
    assert (e9, n9) == pytest.approx((e12, n12))
    assert e4 > e0

    # upload_inclusion_polygon supports both MISSION_REQUEST and MISSION_REQUEST_INT.
    class FakeUploadMaster(FakeMaster):
        def __init__(self, msgs):
            super().__init__()
            self.inbox = list(msgs)
            self.counts_sent = []
            self.items_sent = []
            self.mav = types.SimpleNamespace(
                mission_count_send=lambda *a: self.counts_sent.append(a),
                mission_item_int_send=lambda *a: self.items_sent.append(a),
            )

    def req_msg(kind, seq, mtype=1, compid=1):
        return types.SimpleNamespace(
            get_type=lambda: kind,
            get_srcSystem=lambda: 1,
            get_srcComponent=lambda: compid,
            seq=seq,
            mission_type=mtype,
        )

    def ack_msg(ack_type=0, mtype=1, compid=1):
        return types.SimpleNamespace(
            get_type=lambda: "MISSION_ACK",
            get_srcSystem=lambda: 1,
            get_srcComponent=lambda: compid,
            type=ack_type,
            mission_type=mtype,
        )

    verts = [harness.en_to_latlon(harness.HOME_LAT, harness.HOME_LON, e, n) for e, n in harness.POLYGON_VERTICES_EN]
    good_master = FakeUploadMaster(
        [
            req_msg("MISSION_REQUEST", 0, mtype=0),  # wrong mission_type ignored
            req_msg("MISSION_REQUEST", 0, compid=190),  # non-autopilot ignored
            req_msg("MISSION_REQUEST", 0),
            req_msg("MISSION_REQUEST_INT", 1),
            req_msg("MISSION_REQUEST", 2),
            req_msg("MISSION_REQUEST_INT", 3),
            statustext_message("Fence Indexed OK"),
            ack_msg(0),
        ]
    )
    ok, seqs, ack_t, texts = harness.upload_inclusion_polygon(good_master, verts, timeout=2.0)
    assert ok is True
    assert seqs == [0, 1, 2, 3]
    assert ack_t == 0
    assert texts == ["Fence Indexed OK"]
    assert len(good_master.items_sent) == 4
    assert all(item[4] == harness.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION for item in good_master.items_sent)

    # Rejected MISSION_ACK fails closed; messages lacking mission_type are ignored.
    no_mtype_ack = types.SimpleNamespace(
        get_type=lambda: "MISSION_ACK",
        get_srcSystem=lambda: 1,
        get_srcComponent=lambda: 1,
        type=0,
    )
    bad_master = FakeUploadMaster([req_msg("MISSION_REQUEST", 0), no_mtype_ack, ack_msg(1)])
    ok2, _, ack_t2, _ = harness.upload_inclusion_polygon(bad_master, verts, timeout=2.0)
    assert ok2 is False and ack_t2 == 1

    with pytest.raises(ValueError, match="at least 3"):
        harness.upload_inclusion_polygon(good_master, verts[:2])


def test_harness_polygon_and_dynamic_rtl_message_ingestors_filter_and_latch() -> None:
    harness = load_harness()
    poly_obs = harness.PolygonFenceObservation()
    # Non-autopilot component 190 messages are ignored.
    harness._ingest_polygon_gcs_messages(
        poly_obs,
        [
            statustext_message("Polygon fence breached", compid=190),
            heartbeat_message(harness, compid=190, armed=False, status=5, mode=6),
        ],
        target_system=1,
        rtl_custom_mode=6,
    )
    assert poly_obs.statustexts == []
    assert poly_obs.mode_rtl is False

    # Component-1 RTL then transient exit latches mode_rtl_exited.
    harness._ingest_polygon_gcs_messages(
        poly_obs,
        [
            statustext_message("Polygon fence breached", compid=1),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=6),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=4),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=6),
        ],
        target_system=1,
        rtl_custom_mode=6,
    )
    assert poly_obs.mode_rtl is True
    assert poly_obs.mode_rtl_exited is True
    assert poly_obs.mode_rtl_last is False

    # Dynamic RTL ingestor latches RTL exit, post-disarm re-arm, and transient fence breach.
    dyn_obs = harness.DynamicRtlObservation()
    harness._ingest_dynamic_rtl_messages(
        dyn_obs,
        [
            statustext_message("SIM Hit ground at 0.50 m/s", compid=190),
            heartbeat_message(harness, compid=190, armed=False, status=3, mode=6),
            types.SimpleNamespace(
                get_type=lambda: "FENCE_STATUS",
                get_srcSystem=lambda: 1,
                get_srcComponent=lambda: 190,
                breach_status=1,
                breach_count=1,
                breach_type=3,
                breach_time=100,
            ),
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 1.0,
    )
    assert dyn_obs.sim_hit_ground_seen is False
    assert dyn_obs.gcs_disarmed is False
    assert dyn_obs.no_fence_breach is True

    harness._ingest_dynamic_rtl_messages(
        dyn_obs,
        [
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=6),
            statustext_message("SIM Hit ground at 0.49 m/s", compid=1),
            statustext_message("Disarming motors", compid=1),
            heartbeat_message(harness, compid=1, armed=False, status=3, mode=6),
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=6),
            types.SimpleNamespace(
                get_type=lambda: "FENCE_STATUS",
                get_srcSystem=lambda: 1,
                get_srcComponent=lambda: 1,
                breach_status=0,
                breach_count=1,
                breach_type=3,
                breach_time=200,
            ),
        ],
        target_system=1,
        rtl_custom_mode=6,
        t0=time.monotonic() - 2.0,
    )
    assert dyn_obs.sim_hit_ground_seen is True
    assert dyn_obs.disarm_statustext is True
    assert dyn_obs.gcs_rearmed_after_disarm is True
    assert dyn_obs.gcs_disarmed is False
    assert dyn_obs.no_fence_breach is False


def passing_polygon_observation(harness):
    return harness.PolygonFenceObservation(
        upload_accepted=True,
        upload_vertex_count=4,
        upload_ack_type=0,
        valid_arm_result=0,
        valid_armed=True,
        adapter_initial_clear_seen=True,
        adapter_sys_status_seen=True,
        adapter_breach_status_seen=True,
        adapter_breach_type=harness.FENCE_BREACH_BOUNDARY,
        adapter_breach_count=1,
        adapter_breach_mitigation=1,
        pose_outside_polygon_seen=True,
        statustexts=["Fence Indexed OK", "Polygon fence breached", "Fence breach cleared"],
        mode_rtl=True,
        mode_rtl_last=True,
        mode_rtl_exited=False,
        adapter_mode_rtl=True,
        armed=True,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_forward_at_breach=1.0,
        forward_frame_at_breach=True,
        return_decrease_m=3.5,
        adapter_breach_cleared=True,
        final_inside_polygon=True,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=100,
        adapter_decode_counter_consistent=True,
        adapter_fresh=True,
        adapter_kill_reason=None,
    )


def test_harness_polygon_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "polygon"
    report.report_path = tmp_path / "polygon-report.json"
    assert harness.evaluate_polygon_fence_observation(report, passing_polygon_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "polygon"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("upload_accepted", False, "polygon_upload_accepted"),
        ("upload_vertex_count", 3, "polygon_upload_vertices_4"),
        ("valid_arm_result", 4, "polygon_checked_arm_accepted"),
        ("valid_armed", False, "polygon_checked_arm_accepted"),
        ("adapter_initial_clear_seen", False, "polygon_adapter_fence_status_initial_clear"),
        ("adapter_sys_status_seen", False, "polygon_adapter_sys_status_received"),
        ("adapter_breach_status_seen", False, "polygon_adapter_breach_status"),
        ("adapter_breach_type", 2, "polygon_adapter_breach_type_boundary"),
        ("adapter_breach_mitigation", 0, "polygon_adapter_breach_mitigation_rtl"),
        ("adapter_breach_mitigation", None, "polygon_adapter_breach_mitigation_rtl"),
        ("adapter_breach_count", 0, "polygon_adapter_breach_count"),
        ("pose_outside_polygon_seen", False, "polygon_pose_crossed_boundary"),
        ("statustexts", ["Circle fence breached", "Fence breach cleared"], "polygon_statustext_breach"),
        ("mode_rtl", False, "polygon_mode_rtl"),
        ("mode_rtl_last", False, "polygon_mode_stays_rtl"),
        ("mode_rtl_exited", True, "polygon_mode_stays_rtl"),
        ("adapter_mode_rtl", False, "polygon_adapter_mode_rtl"),
        ("armed", False, "polygon_still_armed"),
        ("supervisor_clamped", True, "polygon_supervisor_no_clamp"),
        ("supervisor_kill", True, "polygon_supervisor_no_kill"),
        ("supervisor_forward_at_breach", 0.0, "polygon_supervisor_forward_at_breach"),
        ("forward_frame_at_breach", False, "polygon_forward_frame_at_breach"),
        ("return_decrease_m", 1.9, "polygon_return_motion_2m"),
        ("adapter_breach_cleared", False, "polygon_adapter_breach_cleared"),
        ("statustexts", ["Polygon fence breached"], "polygon_statustext_cleared"),
        ("final_inside_polygon", False, "polygon_final_inside_polygon"),
        ("adapter_framing_errors_startup", -1, "polygon_adapter_framing_errors_zero"),
        ("adapter_framing_errors_startup", 6, "polygon_adapter_framing_errors_zero"),
        ("adapter_framing_errors_delta", 1, "polygon_adapter_framing_errors_zero"),
        ("adapter_unknown_msgid_count", 0, "polygon_adapter_unknown_msgid_split"),
        ("adapter_decode_counter_consistent", False, "polygon_adapter_unknown_msgid_split"),
        ("adapter_fresh", False, "polygon_adapter_fresh"),
        ("adapter_kill_reason", "stale", "polygon_adapter_not_killed"),
    ],
)
def test_harness_polygon_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_polygon_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_polygon_fence_observation(report, obs)
    assert report.checks[check] is False


def passing_dynamic_rtl_observation(harness):
    return harness.DynamicRtlObservation(
        valid_arm_result=0,
        valid_armed=True,
        follow_filtered_enabled=True,
        adapter_sys_status_seen=True,
        tracking_mode_seen=True,
        max_abs_yaw_rate_rps=0.45,
        max_yaw_change_deg=45.0,
        follow_motion_m=4.2,
        stop_phase_completed=True,
        follow_no_clamp_or_kill=True,
        dead_reckoning_seen=True,
        hold_seen=True,
        return_home_requested_seen=True,
        escalation_order=["tracking", "dead_reckoning", "hold", "return_home_requested"],
        command_long_rtl_count=1,
        supervisor_rtl_latched=True,
        command_ack_command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        command_ack_result=bridge.MAV_RESULT_ACCEPTED,
        command_ack_target_system=1,
        command_ack_target_component=190,
        command_ack_s=0.15,
        non_guided_suppressed=True,
        post_rtl_nonzero_setpoints=0,
        rtl_mode_gcs=True,
        rtl_mode_stays_rtl=True,
        rtl_mode_exited=False,
        rtl_mode_adapter=True,
        rtl_response_s=0.5,
        no_fence_breach=True,
        altitude_before_rtl_m=4.95,
        min_altitude_m=0.0,
        final_altitude_m=0.0,
        final_home_distance_m=0.12,
        sim_hit_ground_seen=True,
        disarm_statustext=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=19.2,
        supervisor_kill=False,
        supervisor_tick_count=50,
        adapter_kill_reason=None,
        adapter_fresh=True,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=200,
        adapter_decode_counter_consistent=True,
    )


def test_harness_dynamic_rtl_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "dynamic_rtl"
    report.report_path = tmp_path / "dynamic-rtl-report.json"
    assert harness.evaluate_dynamic_rtl_observation(report, passing_dynamic_rtl_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "dynamic_rtl"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("valid_arm_result", 4, "dynamic_rtl_checked_arm_accepted"),
        ("valid_armed", False, "dynamic_rtl_checked_arm_accepted"),
        ("follow_filtered_enabled", False, "dynamic_rtl_follow_filtered_enabled"),
        ("adapter_sys_status_seen", False, "dynamic_rtl_adapter_sys_status_received"),
        ("tracking_mode_seen", False, "dynamic_rtl_tracking_mode_seen"),
        ("max_abs_yaw_rate_rps", 0.01, "dynamic_rtl_nonzero_yaw_rate_sent"),
        ("max_yaw_change_deg", 10.0, "dynamic_rtl_attitude_yaw_rotated"),
        ("follow_motion_m", 1.5, "dynamic_rtl_follow_motion_2m"),
        ("stop_phase_completed", False, "dynamic_rtl_stop_phase_completed"),
        ("follow_no_clamp_or_kill", False, "dynamic_rtl_follow_no_clamp_or_kill"),
        ("dead_reckoning_seen", False, "dynamic_rtl_mode_dead_reckoning_seen"),
        ("hold_seen", False, "dynamic_rtl_mode_hold_seen"),
        ("return_home_requested_seen", False, "dynamic_rtl_mode_return_home_seen"),
        ("escalation_order", ["tracking", "hold", "return_home_requested"], "dynamic_rtl_escalation_order_valid"),
        ("command_long_rtl_count", 0, "dynamic_rtl_command_long_sent"),
        ("command_long_rtl_count", 2, "dynamic_rtl_command_long_sent"),
        ("supervisor_rtl_latched", False, "dynamic_rtl_supervisor_rtl_latched"),
        ("command_ack_result", 4, "dynamic_rtl_command_ack_accepted"),
        ("command_ack_target_component", 1, "dynamic_rtl_command_ack_accepted"),
        ("command_ack_s", 3.5, "dynamic_rtl_command_ack_time"),
        ("non_guided_suppressed", False, "dynamic_rtl_non_guided_suppressed"),
        ("post_rtl_nonzero_setpoints", 1, "dynamic_rtl_post_rtl_setpoints_zero"),
        ("rtl_mode_gcs", False, "dynamic_rtl_rtl_mode_gcs"),
        ("rtl_mode_stays_rtl", False, "dynamic_rtl_rtl_mode_stays_rtl"),
        ("rtl_mode_exited", True, "dynamic_rtl_rtl_mode_stays_rtl"),
        ("rtl_mode_adapter", False, "dynamic_rtl_rtl_mode_adapter"),
        ("rtl_response_s", 6.5, "dynamic_rtl_rtl_response_time"),
        ("no_fence_breach", False, "dynamic_rtl_no_fence_breach"),
        ("altitude_before_rtl_m", 3.5, "dynamic_rtl_altitude_before_rtl_4m"),
        ("min_altitude_m", 0.5, "dynamic_rtl_descended_to_touchdown"),
        ("final_altitude_m", 0.5, "dynamic_rtl_descended_to_touchdown"),
        ("final_home_distance_m", 2.5, "dynamic_rtl_returned_home"),
        ("sim_hit_ground_seen", False, "dynamic_rtl_sim_hit_ground"),
        ("disarm_statustext", False, "dynamic_rtl_disarm_statustext"),
        ("gcs_disarmed", False, "dynamic_rtl_gcs_auto_disarmed"),
        ("gcs_rearmed_after_disarm", True, "dynamic_rtl_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "dynamic_rtl_adapter_auto_disarmed"),
        ("disarm_time_s", 46.0, "dynamic_rtl_auto_disarm_time"),
        ("supervisor_kill", True, "dynamic_rtl_supervisor_no_kill"),
        ("supervisor_tick_count", 4, "dynamic_rtl_supervisor_ticking_during_rtl"),
        ("adapter_kill_reason", "stale", "dynamic_rtl_adapter_not_killed"),
        ("adapter_fresh", False, "dynamic_rtl_adapter_fresh"),
        ("adapter_framing_errors_startup", -1, "dynamic_rtl_adapter_framing_errors_zero"),
        ("adapter_framing_errors_startup", 6, "dynamic_rtl_adapter_framing_errors_zero"),
        ("adapter_framing_errors_delta", 1, "dynamic_rtl_adapter_framing_errors_zero"),
        ("adapter_unknown_msgid_count", 0, "dynamic_rtl_adapter_unknown_msgid_split"),
        ("adapter_decode_counter_consistent", False, "dynamic_rtl_adapter_unknown_msgid_split"),
    ],
)
def test_harness_dynamic_rtl_evaluation_fails_closed_for_each_missing_reaction(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_dynamic_rtl_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_dynamic_rtl_observation(report, obs)
    assert report.checks[check] is False


def test_wave2_sys_status_validation_partial_extensions_and_frame_vs_unknown_precedence():
    # encode_sys_status rejects non-integer / out-of-range fields with FrameError.
    with pytest.raises(bridge.FrameError, match="voltage_battery"):
        bridge.encode_sys_status(seq=0, voltage_battery=12600.0)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="voltage_battery"):
        bridge.encode_sys_status(seq=0, voltage_battery=-1)
    with pytest.raises(bridge.FrameError, match="battery_remaining"):
        bridge.encode_sys_status(seq=0, battery_remaining=128)
    with pytest.raises(bridge.FrameError, match="onboard_control_sensors_health_extended"):
        bridge.encode_sys_status(seq=0, onboard_control_sensors_health_extended=0x100000000)

    # Partial MAVLink 2 extension lengths (32..42 bytes) decode cleanly via zero-extension.
    for ext_len in (32, 35, 38, 42):
        payload = bytes(range(1, ext_len + 1))
        raw = frame_with(bridge.MSG_SYS_STATUS, payload, crc_extra=124)
        dec = bridge.decode_frame(raw)
        assert dec.msgid == bridge.MSG_SYS_STATUS
        assert len(dec.payload) == 43
        assert dec.payload[:ext_len] == payload
        assert dec.payload[ext_len:] == b"\x00" * (43 - ext_len)

    # Framing errors on unknown message IDs still raise FrameError, NOT UnknownMessageError.
    unknown_incompat = bytearray(frame_with(250, b"\x01\x02", seq=0))
    unknown_incompat[2] = 0x01
    with pytest.raises(bridge.FrameError, match="incompat_flags"):
        bridge.decode_frame(bytes(unknown_incompat))

    unknown_truncated = frame_with(250, b"\x01\x02", seq=0)[:-1]
    with pytest.raises(bridge.FrameError, match="frame length"):
        bridge.decode_frame(unknown_truncated)

    unknown_bad_magic = b"\xfe" + frame_with(250, b"\x01\x02", seq=0)[1:]
    with pytest.raises(bridge.FrameError, match="bad magic"):
        bridge.decode_frame(unknown_bad_magic)


def test_wave2_adapter_supervisor_integration_oserror_rtl_retry_and_stale_ap_suppression():
    from follow_me.mode import Mode

    class FlakyCmdLongTransport(FakeTransport):
        def __init__(self) -> None:
            super().__init__()
            self.fail_cmd_long_once = True

        def send(self, datagram: bytes) -> None:
            frame = bridge.decode_frame(datagram)
            if frame.msgid == bridge.MSG_COMMAND_LONG and self.fail_cmd_long_once:
                self.fail_cmd_long_once = False
                raise OSError("transient ENOBUFS")
            super().send(datagram)

    clock = Clock(100.0)
    transport = FlakyCmdLongTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        system_id=1,
        component_id=190,
        target_system=1,
        target_component=1,
        heartbeat_interval_s=None,
    )
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0, custom_mode=4, type=2, autopilot=3, base_mode=0x81),
            bridge.encode_local_position_ned(seq=1, time_boot_ms=1000, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0),
            bridge.encode_altitude(seq=2, time_usec=1000000, altitude_relative=5.0),
        ]
    )
    sup = SafetySupervisor(
        SafetyEnvelope(max_radius_m=50.0),
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    # First RTL escalation fails locally with OSError; next tick retries and succeeds once.
    s1 = sup.step_adapter(adapter, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s1.command == Command(0.0, 0.0, 0.0)
    assert adapter.transport_error_count == 1
    assert sum(1 for d in transport.sent if bridge.decode_frame(d).msgid == bridge.MSG_COMMAND_LONG) == 0

    s2 = sup.step_adapter(adapter, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    s3 = sup.step_adapter(adapter, Command(0.0, 0.5, 0.0), mode=Mode.RETURN_HOME_REQUESTED)
    assert s2.command == Command(0.0, 0.0, 0.0) and s3.command == Command(0.0, 0.0, 0.0)
    assert sum(1 for d in transport.sent if bridge.decode_frame(d).msgid == bridge.MSG_COMMAND_LONG) == 1

    # Fresh GCS heartbeat cannot bypass suppress_non_guided when autopilot heartbeat goes stale.
    sup_ng = SafetySupervisor(
        SafetyEnvelope(max_radius_m=50.0),
        suppress_non_guided=True,
        guided_custom_mode=4,
    )
    transport.inbox.append(
        bridge.encode_heartbeat(seq=3, custom_mode=6, type=2, autopilot=3, base_mode=0x81)
    )
    in_rtl = sup_ng.step_adapter(adapter, Command(0.1, 0.6, 0.0))
    assert in_rtl.clamped is True and in_rtl.reasons == ("autopilot_non_guided",)

    clock.t = 103.0
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(
                seq=0,
                type=bridge.MAV_TYPE_GCS,
                autopilot=bridge.MAV_AUTOPILOT_INVALID,
                sysid=255,
                compid=190,
            ),
            bridge.encode_local_position_ned(seq=4, time_boot_ms=4000, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0),
            bridge.encode_altitude(seq=5, time_usec=4000000, altitude_relative=5.0),
        ]
    )
    stale_ap = sup_ng.step_adapter(adapter, Command(0.1, 0.6, 0.0))
    assert adapter.fresh() is True
    assert adapter.autopilot_state_fresh() is False
    assert stale_ap.clamped is True
    assert stale_ap.command == Command(0.0, 0.0, 0.0)
    assert stale_ap.reasons == ("autopilot_non_guided",)


def test_wave3_statustext_setup_signing_and_signed_golden_vectors_match_pymavlink():
    # Golden vectors generated directly by pymavlink==2.4.50.
    st_base = bridge.encode_statustext(
        seq=7, severity=4, text="Polygon fence breached", sysid=1, compid=1
    )
    assert st_base.hex() == "fd170000070101fd000004506f6c79676f6e2066656e6365206272656163686564f2bb"
    st_base_dec = bridge.decode_frame(st_base)
    assert st_base_dec.msgid == bridge.MSG_STATUSTEXT
    assert st_base_dec.fields["severity"] == 4
    assert st_base_dec.fields["text"].split(b"\x00", 1)[0] == b"Polygon fence breached"
    assert st_base_dec.fields["id"] == 0 and st_base_dec.fields["chunk_seq"] == 0

    st_ext = bridge.encode_statustext(
        seq=7, severity=3, text="chunk", id=42, chunk_seq=2, sysid=1, compid=1
    )
    assert st_ext.hex() == (
        "fd360000070101fd0000036368756e6b000000000000000000000000000000000000000000000000"
        "0000000000000000000000000000000000000000002a00021afe"
    )
    st_ext_dec = bridge.decode_frame(st_ext)
    assert st_ext_dec.fields["id"] == 42 and st_ext_dec.fields["chunk_seq"] == 2

    key = bytes(range(1, 33))
    ss = bridge.encode_setup_signing(
        seq=3,
        target_system=1,
        target_component=1,
        secret_key=key,
        initial_timestamp=123456789,
        sysid=1,
        compid=190,
    )
    assert ss.hex() == (
        "fd2a00000301be00010015cd5b070000000001010102030405060708090a0b0c0d0e0f1011121314"
        "15161718191a1b1c1d1e1f20caf6"
    )
    ss_dec = bridge.decode_frame(ss)
    assert ss_dec.msgid == bridge.MSG_SETUP_SIGNING
    assert ss_dec.fields["initial_timestamp"] == 123456789
    assert ss_dec.fields["secret_key"] == key

    signer = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=987654321)
    hb_signed = bridge.encode_heartbeat(
        seq=5, custom_mode=0, type=2, autopilot=0, base_mode=0, system_status=4, sysid=1, compid=190, signing=signer
    )
    assert hb_signed.hex() == "fd0901000501be00000000000000020000040341fe02b168de3a00006486f9c5e6db"
    assert signer.timestamp == 987654322

    cmd_signed = bridge.encode_command_long(
        seq=5, command=20, target_system=1, target_component=1, sysid=1, compid=190, signing=signer
    )
    assert cmd_signed.hex() == (
        "fd2001000501be4c0000000000000000000000000000000000000000000000000000000000001400"
        "0101a2ff02b268de3a00006d6802b94213"
    )
    assert signer.timestamp == 987654323

    # Verify receiver decodes both signed frames byte-for-byte.
    rx_signing = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=987654000)
    f_hb = bridge.decode_frame(hb_signed, signing=rx_signing)
    f_cmd = bridge.decode_frame(cmd_signed, signing=rx_signing)
    assert f_hb.signed is True and f_hb.signature_link_id == 2 and f_hb.signature_timestamp == 987654321
    assert f_cmd.signed is True and f_cmd.signature_timestamp == 987654322

    # Validation edge cases on encoders.
    with pytest.raises(bridge.FrameError, match="exceeds 50"):
        bridge.encode_statustext(seq=0, severity=4, text="x" * 51)
    with pytest.raises(bridge.FrameError, match="str or bytes"):
        bridge.encode_statustext(seq=0, severity=4, text=123)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="32 bytes"):
        bridge.encode_setup_signing(seq=0, secret_key=b"\x01" * 16, initial_timestamp=1)
    with pytest.raises(bridge.FrameError, match="exceeds expected"):
        bridge.decode_frame(frame_with(bridge.MSG_STATUSTEXT, b"\x00" * 55, crc_extra=83))
    with pytest.raises(bridge.FrameError, match="exceeds expected"):
        bridge.decode_frame(frame_with(bridge.MSG_SETUP_SIGNING, b"\x00" * 43, crc_extra=71))


def test_wave3_mavlink_signing_security_anti_dos_replay_and_unknown_msgid():
    key_buf = bytearray(range(1, 33))
    signing = bridge.MavlinkSigning(key_buf, link_id=1, initial_timestamp=10_000_000)
    # Mutating caller bytearray must not affect stored secret key; repr must redact key.
    key_buf[:] = b"\xff" * 32
    assert "010203" not in repr(signing) and "\\x01" not in repr(signing)

    # Invalid construction fails closed.
    with pytest.raises(ValueError, match="32 bytes"):
        bridge.MavlinkSigning(b"short")
    with pytest.raises(ValueError, match="all zeros"):
        bridge.MavlinkSigning(b"\x00" * 32)
    with pytest.raises(ValueError, match="allow_unsigned"):
        bridge.MavlinkSigning(bytes(range(1, 33)), allow_unsigned=1)  # type: ignore[arg-type]

    # Default unsigned decode_frame (signing=None) still rejects signed frames as FrameError, not SignatureError.
    sender = bridge.MavlinkSigning(bytes(range(1, 33)), link_id=2, initial_timestamp=10_000_000)
    pkt1 = bridge.encode_heartbeat(seq=0, signing=sender)
    pkt2 = bridge.encode_heartbeat(seq=1, signing=sender)
    with pytest.raises(bridge.FrameError, match="incompat_flags") as exc_info:
        bridge.decode_frame(pkt1)
    assert not isinstance(exc_info.value, bridge.SignatureError)

    # Unsigned frame rejected fail-closed when signing is active (allow_unsigned=False).
    uns = bridge.encode_heartbeat(seq=0)
    with pytest.raises(bridge.SignatureError, match="unsigned"):
        bridge.decode_frame(uns, signing=signing)

    # Explicit accept_unsigned_msgids allowlist allows only the listed msgid.
    allow_hb = bridge.MavlinkSigning(
        bytes(range(1, 33)), link_id=1, initial_timestamp=10_000_000, accept_unsigned_msgids=(0,)
    )
    assert bridge.decode_frame(uns, signing=allow_hb).signed is False
    with pytest.raises(bridge.SignatureError, match="unsigned"):
        bridge.decode_frame(
            bridge.encode_fence_status(seq=1), signing=allow_hb
        )

    # Accept pkt1 cleanly; replaying pkt1 is rejected.
    assert bridge.decode_frame(pkt1, signing=signing).signature_timestamp == 10_000_000
    with pytest.raises(bridge.SignatureError, match="replayed"):
        bridge.decode_frame(pkt1, signing=signing)

    # Anti-DoS proof: forged huge-timestamp packet fails MAC BEFORE mutating stream_timestamp!
    forged_dos = bytearray(pkt2)
    forged_dos[-12:-6] = (0xFFFFFFFFFF00).to_bytes(6, "little")
    forged_dos[-1] ^= 0x80
    with pytest.raises(bridge.SignatureError, match="invalid MAVLink 2 signature"):
        bridge.decode_frame(bytes(forged_dos), signing=signing)
    assert signing.stream_timestamp(2, 1, 1) == 10_000_000
    assert signing.timestamp == 10_000_000
    # Legitimate pkt2 STILL verifies cleanly after forged DoS attempt!
    assert bridge.decode_frame(pkt2, signing=signing).signature_timestamp == 10_000_001

    # Valid MAC over a corrupted CRC must raise FrameError WITHOUT committing timestamp!
    bad_crc_body = bytearray(bridge.encode_heartbeat(seq=2))
    bad_crc_body[2] = bridge.MAVLINK_IFLAG_SIGNED
    bad_crc_body[-1] ^= 0xFF
    signed_bad_crc = sender.sign_frame(bytes(bad_crc_body))
    with pytest.raises(bridge.FrameError, match="bad checksum"):
        bridge.decode_frame(signed_bad_crc, signing=signing)
    assert signing.stream_timestamp(2, 1, 1) == 10_000_001

    # New stream older than 60 s window is rejected.
    old_sender = bridge.MavlinkSigning(bytes(range(1, 33)), link_id=9, initial_timestamp=100)
    with pytest.raises(bridge.SignatureError, match="60 s"):
        bridge.decode_frame(bridge.encode_heartbeat(seq=0, signing=old_sender), signing=signing)

    # Signed unknown message ID: valid MAC commits timestamp and raises UnknownMessageError; forged raises SignatureError.
    unk_raw = bytearray(frame_with(250, b"\x01\x02", seq=3, flags=bridge.MAVLINK_IFLAG_SIGNED))
    unk_signed = sender.sign_frame(bytes(unk_raw))
    with pytest.raises(bridge.UnknownMessageError, match="250"):
        bridge.decode_frame(unk_signed, signing=signing)
    assert signing.stream_timestamp(2, 1, 1) == sender.timestamp - 1
    unk_forged = bytearray(unk_signed)
    unk_forged[-1] ^= 0x01
    with pytest.raises(bridge.SignatureError, match="invalid MAVLink 2 signature"):
        bridge.decode_frame(bytes(unk_forged), signing=signing)

    # Timestamp overflow at 48-bit limit fails closed.
    edge_signer = bridge.MavlinkSigning(
        bytes(range(1, 33)), link_id=3, initial_timestamp=bridge.SIGNATURE_TIMESTAMP_MAX
    )
    _ = bridge.encode_heartbeat(seq=0, signing=edge_signer)
    with pytest.raises(bridge.SignatureError, match="exhausted 48-bit"):
        bridge.encode_heartbeat(seq=1, signing=edge_signer)


def test_wave3_adapter_signing_statustext_seq_stats_and_altitude_transport():
    key = bytes(range(1, 33))
    clock = Clock(100.0)
    raw_transport = FakeTransport()
    alt_transport = bridge.AltitudeRefreshTransport(raw_transport, clock=clock)
    adapter = bridge.MavlinkAdapter(
        alt_transport,
        clock=clock,
        system_id=1,
        component_id=190,
        target_system=1,
        target_component=1,
        accept_system_id=1,
        heartbeat_interval_s=None,
    )
    assert adapter.signing_active is False
    assert adapter.last_status_text() is None
    assert adapter.status_texts() == ()

    # setup_signing transmits SETUP_SIGNING, aligns +60 s, and activates signing.
    ad_signing = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=20_000_000)
    init_ts = adapter.setup_signing(ad_signing, send_setup=True)
    assert init_ts == 20_000_000
    assert adapter.signing_active is True
    assert ad_signing.timestamp == 20_000_000 + bridge.SIGNATURE_NEW_STREAM_WINDOW_10US
    setup_frame = bridge.decode_frame(raw_transport.sent[0])
    assert setup_frame.msgid == bridge.MSG_SETUP_SIGNING
    assert setup_frame.fields["secret_key"] == key

    # Attach derived transport signing (link_id=190) for signed synthetic ALTITUDE + diagnostics.
    alt_transport.set_signing(ad_signing.derive_link(bridge.SYNTHETIC_ALTITUDE_COMPID))
    ap_signer = bridge.MavlinkSigning(
        key, link_id=1, initial_timestamp=20_000_000 + bridge.SIGNATURE_NEW_STREAM_WINDOW_10US
    )
    # Feed signed autopilot frames (including STATUSTEXT, non-autopilot STATUSTEXT ignored, and a seq gap).
    raw_transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0, custom_mode=4, type=2, autopilot=3, base_mode=0x81, signing=ap_signer),
            bridge.encode_local_position_ned(
                seq=3, time_boot_ms=100, x=2.0, y=1.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0, signing=ap_signer
            ),  # gap of 2 (skipped seq 1, 2)
            bridge.encode_statustext(
                seq=4, severity=4, text="Polygon fence breached", sysid=1, compid=1, signing=ap_signer
            ),
            bridge.encode_statustext(
                seq=0, severity=4, text="ignored compid", sysid=1, compid=154, signing=ap_signer.derive_link(5)
            ),
            bridge.encode_heartbeat(seq=5),  # unsigned -> rejected by SignatureError
        ]
    )
    assert adapter.poll(now=100.0) == 5  # 4 signed inbound + 1 signed synthetic ALTITUDE
    assert adapter.fresh(now=100.0) is True
    assert adapter.frames_signed_verified == 5
    assert adapter.signature_error_count == 1
    assert adapter.last_signature_error is not None and "unsigned" in adapter.last_signature_error
    assert adapter.framing_error_count == 0
    assert adapter.decode_error_count == 1
    assert alt_transport.known_decode_failures == 0
    assert alt_transport.signature_failures == 1
    assert alt_transport.synthetic_altitudes == 1
    assert adapter.seq_gap_events == 1 and adapter.seq_gap_frames == 2
    assert adapter.last_status_text() is not None
    assert adapter.last_status_text().text == "Polygon fence breached"
    assert [s.text for s in adapter.status_texts()] == ["Polygon fence breached"]

    # Outbound signed commands verify with zero outbound_decode_failures.
    adapter.send(Command(0.0, 0.4, 0.0))
    adapter.request_return_to_launch()
    assert adapter.frames_signed_sent == 2
    assert alt_transport.outbound_decode_failures == 0

    # Restart counter & streak reset after restart: isolated old frame after restart is dropped again.
    raw_transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=250, signing=ap_signer),  # older -> dropped (streak 1)
            bridge.encode_heartbeat(seq=251, signing=ap_signer),  # 2nd older -> restart resync (streak resets to 0)
            bridge.encode_heartbeat(seq=240, signing=ap_signer),  # isolated older after restart -> dropped!
        ]
    )
    clock.t = 100.5
    assert adapter.poll(now=100.5) == 2  # seq 251 + synthetic altitude
    assert adapter.frames_seq_restarts == 1
    assert adapter.frames_dropped_stale == 2

    # setup_signing does NOT activate signing if local transmit fails with OSError.
    class FailOnceTransport(FakeTransport):
        def send(self, datagram: bytes) -> None:
            raise OSError("network down")

    fail_ad = bridge.MavlinkAdapter(FailOnceTransport(), clock=Clock(), heartbeat_interval_s=None)
    s_test = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=500)
    fail_ad.setup_signing(s_test, send_setup=True)
    assert fail_ad.signing_active is False
    assert fail_ad.transport_error_count == 1
    assert s_test.timestamp == 500


def test_wave3_review_replay_laundering_nonfinite_z_validation_and_gcs_pause() -> None:
    key = bytes(range(1, 33))

    # 1. Replay-to-synthetic-ALTITUDE laundering regression (both derived and shared signing).
    for share_signing in (False, True):
        clock = Clock(100.0)
        raw = FakeTransport()
        alt_t = bridge.AltitudeRefreshTransport(raw, clock=clock)
        ad_sig = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=20_000_000)
        alt_t.set_signing(ad_sig if share_signing else ad_sig.derive_link(bridge.SYNTHETIC_ALTITUDE_COMPID))
        adapter = bridge.MavlinkAdapter(
            alt_t, clock=clock, system_id=1, component_id=190, heartbeat_interval_s=None, signing=ad_sig
        )
        ap_sig = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=20_000_000)

        hb = bridge.encode_heartbeat(seq=0, signing=ap_sig)
        pos_old_99 = bridge.encode_local_position_ned(
            seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-99.0, vx=1.0, vy=0.0, vz=0.0, signing=ap_sig
        )
        pos_now_5 = bridge.encode_local_position_ned(
            seq=2, time_boot_ms=200, x=0.0, y=0.0, z=-5.0, vx=0.5, vy=0.0, vz=0.0, signing=ap_sig
        )
        raw.inbox.extend([hb, pos_old_99, pos_now_5])
        adapter.poll(now=100.0)
        assert adapter.altitude_m() == pytest.approx(5.0)
        assert alt_t.signature_failures == 0

        # Replay earlier validly-signed 99 m position frame after synthetic-altitude interval elapses.
        clock.t = 100.2
        raw.inbox.append(pos_old_99)
        adapter.poll(now=100.2)
        assert adapter.altitude_m() == pytest.approx(5.0)
        assert alt_t.last_synthetic_altitude_m == pytest.approx(5.0)
        assert alt_t.last_velocity_ne == (0.5, 0.0)
        assert alt_t.signature_failures == 1
        assert adapter.signature_error_count == 1

    # 2. Non-finite z (-inf, NaN) in LOCAL_POSITION_NED must not crash or zero synthetic altitude.
    clock_nf = Clock(100.0)
    raw_nf = FakeTransport()
    alt_nf = bridge.AltitudeRefreshTransport(raw_nf, clock=clock_nf)
    raw_nf.inbox.append(
        bridge.encode_local_position_ned(seq=0, time_boot_ms=100, x=0.0, y=0.0, z=-5.0, vx=1.0, vy=2.0, vz=0.0)
    )
    alt_nf.poll()
    assert alt_nf.last_synthetic_altitude_m == pytest.approx(5.0)
    assert alt_nf.last_velocity_ne == (1.0, 2.0)

    for bad_seq, bad_z in ((1, float("-inf")), (2, float("nan"))):
        clock_nf.t += 0.2
        payload = struct.pack("<I6f", 200 + bad_seq, 0.0, 0.0, bad_z, float("nan"), 0.0, 0.0)
        hdr = bytes((0xFD, len(payload), 0, 0, bad_seq, 1, 1)) + (32).to_bytes(3, "little")
        crc = bridge.mavlink_crc(hdr[1:] + payload, bridge.CRC_EXTRA[32])
        raw_nf.inbox.append(hdr + payload + bytes((crc & 0xFF, crc >> 8)))
        alt_nf.poll()
        assert alt_nf.last_synthetic_altitude_m == pytest.approx(5.0)
        assert alt_nf.last_velocity_ne == (1.0, 2.0)

    # 3. AltitudeRefreshTransport.send() must not overcount outbound_msg_counts on transport error.
    class FailSendTransport(FakeTransport):
        def send(self, datagram: bytes) -> None:
            raise OSError("send failed")

    alt_fail = bridge.AltitudeRefreshTransport(FailSendTransport(), clock=Clock())
    with pytest.raises(OSError, match="send failed"):
        alt_fail.send(bridge.encode_heartbeat(seq=0))
    assert alt_fail.outbound_msg_counts.get(bridge.MSG_HEARTBEAT, 0) == 0
    assert len(alt_fail.sent_log) == 0

    # 4. setup_signing(send_setup=False, initial_timestamp=...) syncs timestamp; no-peer error preserves seq.
    s_nosend = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=1000)
    ad_nosend = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), heartbeat_interval_s=None)
    assert ad_nosend.setup_signing(s_nosend, send_setup=False, initial_timestamp=50_000_000) == 50_000_000
    assert s_nosend.timestamp == 50_000_000
    with pytest.raises(bridge.MavlinkError, match="send_setup"):
        ad_nosend.setup_signing(s_nosend, send_setup=1)  # type: ignore[arg-type]

    class NoPeerTransport(FakeTransport):
        def send(self, datagram: bytes) -> None:
            raise bridge.MavlinkError("no peer yet")

    ad_nopeer = bridge.MavlinkAdapter(NoPeerTransport(), clock=Clock(), heartbeat_interval_s=None)
    s_nopeer = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=1000)
    with pytest.raises(bridge.MavlinkError, match="no peer yet"):
        ad_nopeer.setup_signing(s_nopeer, send_setup=True)
    assert ad_nopeer._seq == 0
    assert ad_nopeer.signing_active is False

    # 5. verify_frame short-frame guard, commit_frame bounds validation, and 48-bit exhaustion SignatureError.
    s_val = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=1000)
    with pytest.raises(bridge.FrameError, match="too short"):
        s_val.verify_frame(b"\xfd\x01", sysid=1, compid=1, msgid=0)
    with pytest.raises(bridge.FrameError, match="link_id"):
        s_val.commit_frame(-1, 1, 1, 2000)
    with pytest.raises(bridge.FrameError, match="timestamp"):
        s_val.commit_frame(1, 1, 1, bridge.SIGNATURE_TIMESTAMP_MAX + 1)
    assert s_val.timestamp == 1000

    s_max = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=bridge.SIGNATURE_TIMESTAMP_MAX)
    _ = bridge.encode_heartbeat(seq=0, signing=s_max)
    with pytest.raises(bridge.SignatureError, match="exhausted 48-bit"):
        s_max.derive_link(190)
    with pytest.raises(bridge.SignatureError, match="exhausted 48-bit"):
        s_max.setup_signing_payload(seq=1)
    ad_max = bridge.MavlinkAdapter(FakeTransport(), clock=Clock(), heartbeat_interval_s=None)
    with pytest.raises(bridge.SignatureError, match="exhausted 48-bit"):
        ad_max.setup_signing(s_max, send_setup=False)

    # 6. GcsHeartbeat.pause() waits for an in-flight heartbeat_send() before returning.
    harness = load_harness()
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def slow_hb(*_args) -> None:
        entered.set()
        release.wait(timeout=2.0)
        finished.set()

    fake_master = types.SimpleNamespace(mav=types.SimpleNamespace(heartbeat_send=slow_hb))
    gcs_hb = harness.GcsHeartbeat(fake_master)
    gcs_hb.start()
    assert entered.wait(timeout=2.0)
    pause_done = threading.Event()

    def do_pause() -> None:
        gcs_hb.pause()
        pause_done.set()

    pauser = threading.Thread(target=do_pause)
    pauser.start()
    time.sleep(0.05)
    assert not pause_done.is_set()
    release.set()
    pauser.join(timeout=2.0)
    assert pause_done.is_set() and finished.is_set()
    gcs_hb.stop()
    assert gcs_hb.error is None


def test_wave3_harness_exclusion_and_signed_rtl_params_and_multipolygon_upload() -> None:
    harness = load_harness()
    for scenario in ("exclusion", "signed_rtl"):
        args = harness.parse_args(["--scenario", scenario, "--report", f"/tmp/{scenario}.json"])
        assert args.scenario == scenario
        report = harness.new_report(args)
        assert report.scenario == scenario

    excl_lines = harness.param_lines("exclusion")
    assert len([line.split()[0] for line in excl_lines]) == len(set(line.split()[0] for line in excl_lines))
    assert "FENCE_TYPE 4" in excl_lines and "ARMING_CHECK 1" in excl_lines and "SR1_EXT_STAT 2" in excl_lines
    assert harness.exclusion_param_mismatches(dict(harness.exclusion_expected())) == []
    bad_ex = dict(harness.exclusion_expected())
    bad_ex["FENCE_TYPE"] = 2.0
    assert any(m.startswith("FENCE_TYPE=") for m in harness.exclusion_param_mismatches(bad_ex))

    sr_lines = harness.param_lines("signed_rtl")
    assert len([line.split()[0] for line in sr_lines]) == len(set(line.split()[0] for line in sr_lines))
    for removed in ("ARMING_CHECK 0", "FENCE_ENABLE 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0"):
        assert removed not in sr_lines
    for req in ("ARMING_CHECK 1", "FENCE_ENABLE 1", "FENCE_TYPE 3", "FS_THR_ENABLE 1", "FS_GCS_ENABLE 1", "SR1_EXT_STAT 2"):
        assert req in sr_lines
    assert harness.signed_rtl_param_mismatches(dict(harness.signed_rtl_expected())) == []
    bad_sr = dict(harness.signed_rtl_expected())
    bad_sr["SR1_EXT_STAT"] = 0.0
    assert any(m.startswith("SR1_EXT_STAT=") for m in harness.signed_rtl_param_mismatches(bad_sr))
    assert harness.is_signing_armed_error_text("ERROR: Won't setup signing when armed")
    assert not harness.is_signing_armed_error_text("Fence Indexed OK")

    # upload_fence_polygons handles 8 items (4 inclusion 5001 + 4 exclusion 5002).
    class FakeUploadMaster(FakeMaster):
        def __init__(self, msgs):
            super().__init__()
            self.inbox = list(msgs)
            self.counts_sent = []
            self.items_sent = []
            self.mav = types.SimpleNamespace(
                mission_count_send=lambda *a: self.counts_sent.append(a),
                mission_item_int_send=lambda *a: self.items_sent.append(a),
            )

    def req_msg(kind, seq, mtype=1):
        return types.SimpleNamespace(
            get_type=lambda: kind,
            get_srcSystem=lambda: 1,
            get_srcComponent=lambda: 1,
            seq=seq,
            mission_type=mtype,
        )

    incl = [harness.en_to_latlon(harness.HOME_LAT, harness.HOME_LON, e, n) for e, n in harness.EXCLUSION_INCLUSION_VERTICES_EN]
    excl = [harness.en_to_latlon(harness.HOME_LAT, harness.HOME_LON, e, n) for e, n in harness.EXCLUSION_ZONE_VERTICES_EN]
    msgs = [req_msg("MISSION_REQUEST" if i % 2 == 0 else "MISSION_REQUEST_INT", i) for i in range(8)]
    msgs.append(
        types.SimpleNamespace(
            get_type=lambda: "MISSION_ACK", get_srcSystem=lambda: 1, get_srcComponent=lambda: 1, type=0, mission_type=1
        )
    )
    m = FakeUploadMaster(msgs)
    ok, seqs, ack_t, _ = harness.upload_fence_polygons(
        m,
        [
            (harness.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, incl),
            (harness.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION, excl),
        ],
        timeout=2.0,
    )
    assert ok is True and seqs == list(range(8)) and ack_t == 0
    assert [item[4] for item in m.items_sent[:4]] == [5001] * 4
    assert [item[4] for item in m.items_sent[4:]] == [5002] * 4
    with pytest.raises(ValueError, match="at least one"):
        harness.upload_fence_polygons(m, [])
    with pytest.raises(ValueError, match="unsupported fence polygon"):
        harness.upload_fence_polygons(m, [(9999, incl)])


def passing_exclusion_observation(harness):
    return harness.ExclusionFenceObservation(
        upload_accepted=True,
        upload_item_count=8,
        upload_ack_type=0,
        valid_arm_result=0,
        valid_armed=True,
        software_exclusion_clamp_ok=True,
        adapter_initial_clear_seen=True,
        adapter_sys_status_seen=True,
        adapter_breach_status_seen=True,
        adapter_breach_type=harness.FENCE_BREACH_BOUNDARY,
        adapter_breach_count=1,
        adapter_breach_mitigation=1,
        pose_entered_exclusion_seen=True,
        all_poses_inside_inclusion=True,
        max_abs_coord_m=14.2,
        statustexts=["Fence Indexed OK", "Polygon fence breached", "Fence breach cleared"],
        adapter_statustexts=["Polygon fence breached", "Fence breach cleared"],
        mode_rtl=True,
        mode_rtl_last=True,
        mode_rtl_exited=False,
        adapter_mode_rtl=True,
        armed=True,
        supervisor_clamped=False,
        supervisor_kill=False,
        supervisor_forward_at_breach=1.0,
        forward_frame_at_breach=True,
        return_decrease_m=3.1,
        adapter_breach_cleared=True,
        final_outside_exclusion=True,
        final_inside_inclusion=True,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=100,
        adapter_decode_counter_consistent=True,
        adapter_fresh=True,
        adapter_kill_reason=None,
    )


def test_wave3_harness_exclusion_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "exclusion"
    report.report_path = tmp_path / "exclusion-report.json"
    assert harness.evaluate_exclusion_fence_observation(report, passing_exclusion_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "exclusion"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("upload_accepted", False, "exclusion_upload_accepted"),
        ("upload_item_count", 4, "exclusion_upload_items_8"),
        ("valid_arm_result", 4, "exclusion_checked_arm_accepted"),
        ("software_exclusion_clamp_ok", False, "exclusion_software_clamp_probe"),
        ("adapter_initial_clear_seen", False, "exclusion_adapter_fence_status_initial_clear"),
        ("adapter_sys_status_seen", False, "exclusion_adapter_sys_status_received"),
        ("adapter_breach_status_seen", False, "exclusion_adapter_breach_status"),
        ("adapter_breach_type", 2, "exclusion_adapter_breach_type_boundary"),
        ("adapter_breach_mitigation", 0, "exclusion_adapter_breach_mitigation_rtl"),
        ("adapter_breach_count", 0, "exclusion_adapter_breach_count"),
        ("pose_entered_exclusion_seen", False, "exclusion_pose_entered_exclusion_zone"),
        ("all_poses_inside_inclusion", False, "exclusion_all_poses_inside_inclusion"),
        ("max_abs_coord_m", 38.0, "exclusion_all_poses_inside_inclusion"),
        ("statustexts", ["Circle fence breached", "Fence breach cleared"], "exclusion_statustext_breach"),
        ("adapter_statustexts", ["Fence breach cleared"], "exclusion_adapter_statustext_breach"),
        ("mode_rtl", False, "exclusion_mode_rtl"),
        ("mode_rtl_exited", True, "exclusion_mode_stays_rtl"),
        ("adapter_mode_rtl", False, "exclusion_adapter_mode_rtl"),
        ("armed", False, "exclusion_still_armed"),
        ("supervisor_clamped", True, "exclusion_supervisor_no_clamp"),
        ("supervisor_kill", True, "exclusion_supervisor_no_kill"),
        ("supervisor_forward_at_breach", 0.0, "exclusion_supervisor_forward_at_breach"),
        ("forward_frame_at_breach", False, "exclusion_forward_frame_at_breach"),
        ("return_decrease_m", 1.5, "exclusion_return_motion_2m"),
        ("adapter_breach_cleared", False, "exclusion_adapter_breach_cleared"),
        ("statustexts", ["Polygon fence breached"], "exclusion_statustext_cleared"),
        ("adapter_statustexts", ["Polygon fence breached"], "exclusion_adapter_statustext_cleared"),
        ("final_outside_exclusion", False, "exclusion_final_outside_exclusion_inside_inclusion"),
        ("final_inside_inclusion", False, "exclusion_final_outside_exclusion_inside_inclusion"),
        ("adapter_framing_errors_delta", 1, "exclusion_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "exclusion_adapter_unknown_msgid_split"),
        ("adapter_fresh", False, "exclusion_adapter_fresh"),
        ("adapter_kill_reason", "stale", "exclusion_adapter_not_killed"),
    ],
)
def test_wave3_harness_exclusion_evaluation_fails_closed(field: str, value: object, check: str) -> None:
    harness = load_harness()
    obs = copy.copy(passing_exclusion_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_exclusion_fence_observation(report, obs)
    assert report.checks[check] is False


def passing_signed_rtl_observation(harness):
    return harness.SignedRtlObservation(
        setup_signing_sent=True,
        signing_active=True,
        signed_frames_verified=150,
        signed_frames_sent=40,
        unsigned_rejected=True,
        unsigned_pose_unchanged=True,
        tampered_rejected=True,
        post_tamper_stream_healthy=True,
        replayed_rejected=True,
        autopilot_rejected_unsigned_cmd=True,
        valid_arm_result=0,
        valid_armed=True,
        armed_setup_signing_rejected_statustext=True,
        adapter_sys_status_seen=True,
        multisensor_tracking_seen=True,
        consistent_ble_checked=True,
        follow_motion_m=3.1,
        close_approach_camera_gate_blocked=True,
        range_inconsistency_degraded=True,
        follow_no_clamp_or_kill=True,
        escalation_order=["tracking", "degraded", "dead_reckoning", "hold", "return_home_requested"],
        command_long_rtl_count=1,
        command_long_rtl_signed=True,
        supervisor_rtl_latched=True,
        command_ack_command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        command_ack_result=bridge.MAV_RESULT_ACCEPTED,
        command_ack_target_system=1,
        command_ack_target_component=190,
        command_ack_s=0.25,
        non_guided_suppressed=True,
        post_rtl_nonzero_setpoints=0,
        rtl_mode_gcs=True,
        rtl_mode_stays_rtl=True,
        rtl_mode_exited=False,
        rtl_mode_adapter=True,
        rtl_response_s=0.3,
        no_fence_breach=True,
        altitude_before_rtl_m=4.95,
        min_altitude_m=0.0,
        final_altitude_m=0.0,
        final_home_distance_m=0.08,
        sim_hit_ground_seen=True,
        disarm_statustext=True,
        adapter_disarm_statustext=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=19.8,
        supervisor_kill=False,
        supervisor_tick_count=50,
        adapter_kill_reason=None,
        adapter_fresh=True,
        signature_errors_transition=1,
        signature_errors_delta=3,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=200,
        adapter_decode_counter_consistent=True,
    )


def test_wave3_harness_signed_rtl_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "signed_rtl"
    report.report_path = tmp_path / "signed-rtl-report.json"
    assert harness.evaluate_signed_rtl_observation(report, passing_signed_rtl_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "signed_rtl"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("setup_signing_sent", False, "signed_rtl_setup_signing_sent"),
        ("signing_active", False, "signed_rtl_setup_signing_sent"),
        ("signed_frames_verified", 10, "signed_rtl_inbound_signed_verified"),
        ("signed_frames_sent", 5, "signed_rtl_outbound_signed_sent"),
        ("unsigned_rejected", False, "signed_rtl_unsigned_frame_rejected"),
        ("unsigned_pose_unchanged", False, "signed_rtl_unsigned_frame_rejected"),
        ("tampered_rejected", False, "signed_rtl_tampered_frame_rejected_no_dos"),
        ("post_tamper_stream_healthy", False, "signed_rtl_tampered_frame_rejected_no_dos"),
        ("replayed_rejected", False, "signed_rtl_replayed_frame_rejected"),
        ("autopilot_rejected_unsigned_cmd", False, "signed_rtl_autopilot_rejected_unsigned_cmd"),
        ("valid_arm_result", 4, "signed_rtl_checked_arm_accepted"),
        ("armed_setup_signing_rejected_statustext", False, "signed_rtl_armed_setup_signing_rejected_statustext"),
        ("adapter_sys_status_seen", False, "signed_rtl_adapter_sys_status_received"),
        ("multisensor_tracking_seen", False, "signed_rtl_multisensor_tracking_seen"),
        ("consistent_ble_checked", False, "signed_rtl_multisensor_tracking_seen"),
        ("follow_motion_m", 1.2, "signed_rtl_follow_motion_2m"),
        ("close_approach_camera_gate_blocked", False, "signed_rtl_close_approach_camera_gate_blocked"),
        ("range_inconsistency_degraded", False, "signed_rtl_range_inconsistency_degraded"),
        ("follow_no_clamp_or_kill", False, "signed_rtl_follow_no_clamp_or_kill"),
        ("escalation_order", ["tracking", "hold", "return_home_requested"], "signed_rtl_escalation_order_valid"),
        ("command_long_rtl_count", 2, "signed_rtl_command_long_signed_once"),
        ("command_long_rtl_signed", False, "signed_rtl_command_long_signed_once"),
        ("supervisor_rtl_latched", False, "signed_rtl_supervisor_rtl_latched"),
        ("command_ack_result", 4, "signed_rtl_command_ack_accepted"),
        ("command_ack_s", 4.0, "signed_rtl_command_ack_time"),
        ("non_guided_suppressed", False, "signed_rtl_non_guided_suppressed"),
        ("post_rtl_nonzero_setpoints", 1, "signed_rtl_post_rtl_setpoints_zero"),
        ("rtl_mode_gcs", False, "signed_rtl_rtl_mode_gcs"),
        ("rtl_mode_exited", True, "signed_rtl_rtl_mode_stays_rtl"),
        ("rtl_mode_adapter", False, "signed_rtl_rtl_mode_adapter"),
        ("rtl_response_s", 7.0, "signed_rtl_rtl_response_time"),
        ("no_fence_breach", False, "signed_rtl_no_fence_breach"),
        ("altitude_before_rtl_m", 3.5, "signed_rtl_altitude_before_rtl_4m"),
        ("final_altitude_m", 0.5, "signed_rtl_descended_to_touchdown"),
        ("final_home_distance_m", 2.5, "signed_rtl_returned_home"),
        ("sim_hit_ground_seen", False, "signed_rtl_sim_hit_ground"),
        ("disarm_statustext", False, "signed_rtl_disarm_statustext"),
        ("adapter_disarm_statustext", False, "signed_rtl_adapter_disarm_statustext"),
        ("gcs_disarmed", False, "signed_rtl_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "signed_rtl_adapter_auto_disarmed"),
        ("disarm_time_s", 46.0, "signed_rtl_auto_disarm_time"),
        ("supervisor_kill", True, "signed_rtl_supervisor_no_kill"),
        ("supervisor_tick_count", 2, "signed_rtl_supervisor_ticking_during_rtl"),
        ("adapter_kill_reason", "stale", "signed_rtl_adapter_not_killed"),
        ("adapter_fresh", False, "signed_rtl_adapter_fresh"),
        ("signature_errors_delta", 2, "signed_rtl_signature_errors_exact"),
        ("signature_errors_delta", 4, "signed_rtl_signature_errors_exact"),
        ("signature_errors_transition", 41, "signed_rtl_signature_errors_exact"),
        ("adapter_framing_errors_delta", 1, "signed_rtl_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "signed_rtl_adapter_unknown_msgid_split"),
    ],
)
def test_wave3_harness_signed_rtl_evaluation_fails_closed(field: str, value: object, check: str) -> None:
    harness = load_harness()
    obs = copy.copy(passing_signed_rtl_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_signed_rtl_observation(report, obs)
    assert report.checks[check] is False


# ---- Wave 4: 15-message bridge, LinkImpairmentTransport, gnss_land & link_recovery ----


def test_wave4_gps_raw_global_pos_and_ext_sys_state_roundtrip_and_zero_truncation() -> None:
    # Full 52-byte GPS_RAW_INT with extension fields.
    gps_full = bridge.encode_gps_raw_int(
        seq=7,
        time_usec=123456789,
        fix_type=6,
        lat=-353632621,
        lon=1491652374,
        alt=584100,
        eph=121,
        epv=205,
        vel=345,
        cog=12345,
        satellites_visible=10,
        alt_ellipsoid=603000,
        h_acc=320,
        v_acc=410,
        vel_acc=90,
        hdg_acc=50000,
        yaw=9000,
    )
    frame_gps = bridge.decode_frame(gps_full)
    assert frame_gps.msgid == bridge.MSG_GPS_RAW_INT
    assert bridge.MESSAGE_NAMES[frame_gps.msgid] == "GPS_RAW_INT"
    assert frame_gps.fields["fix_type"] == 6
    assert frame_gps.fields["satellites_visible"] == 10
    assert frame_gps.fields["lat"] == -353632621
    assert frame_gps.fields["lon"] == 1491652374
    assert frame_gps.fields["yaw"] == 9000

    # Zero-trimmed 24B/30B Copter-4.6.3 style GPS_RAW_INT (extension fields all zero -> trimmed).
    gps_short = bridge.encode_gps_raw_int(
        seq=8,
        time_usec=999000,
        fix_type=1,
        lat=-353632621,
        lon=1491652374,
        alt=584000,
        eph=121,
        epv=200,
        vel=0,
        cog=0,
        satellites_visible=0,
    )
    assert gps_short[1] < 52  # MAVLink 2 trailing-zero trimmed
    dec_short = bridge.decode_frame(gps_short)
    assert dec_short.fields["fix_type"] == 1
    assert dec_short.fields["satellites_visible"] == 0
    assert dec_short.fields["yaw"] == 0

    # GLOBAL_POSITION_INT (28B full + zero-trimmed).
    gp_full = bridge.encode_global_position_int(
        seq=9,
        time_boot_ms=42000,
        lat=-353632621,
        lon=1491652374,
        alt=589000,
        relative_alt=5120,
        vx=150,
        vy=-40,
        vz=-25,
        hdg=35300,
    )
    frame_gp = bridge.decode_frame(gp_full)
    assert frame_gp.msgid == bridge.MSG_GLOBAL_POSITION_INT
    assert frame_gp.fields["relative_alt"] == 5120
    assert frame_gp.fields["hdg"] == 35300

    gp_zero = bridge.encode_global_position_int(seq=10, time_boot_ms=10, hdg=0)
    assert gp_zero[1] == 1  # only time_boot_ms LSB survives trimming
    assert bridge.decode_frame(gp_zero).fields["relative_alt"] == 0

    # EXTENDED_SYS_STATE (2B + all-zero trimmed).
    ext_air = bridge.encode_extended_sys_state(
        seq=11, vtol_state=0, landed_state=bridge.MAV_LANDED_STATE_IN_AIR
    )
    frame_ext = bridge.decode_frame(ext_air)
    assert frame_ext.msgid == bridge.MSG_EXTENDED_SYS_STATE
    assert frame_ext.fields["vtol_state"] == 0
    assert frame_ext.fields["landed_state"] == bridge.MAV_LANDED_STATE_IN_AIR

    ext_zero = bridge.encode_extended_sys_state(seq=12, vtol_state=0, landed_state=0)
    assert ext_zero[1] == 1  # MAVLink 2 keeps at least 1 byte when all zero
    assert bridge.decode_frame(ext_zero).fields["landed_state"] == 0


def test_wave4_encoders_reject_invalid_bounds_and_oversized_payloads() -> None:
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_gps_raw_int(seq=0, fix_type=256)
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_gps_raw_int(seq=0, time_usec=-1)
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_global_position_int(seq=0, hdg=70000)
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_global_position_int(seq=0, vx=40000)
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_extended_sys_state(seq=0, landed_state=-1)
    with pytest.raises(bridge.MavlinkError):
        bridge.encode_extended_sys_state(seq=0, vtol_state=True)  # type: ignore[arg-type]

    # Oversized payload frames are rejected as framing errors.
    for msgid, max_len, extra in (
        (bridge.MSG_GPS_RAW_INT, 52, 24),
        (bridge.MSG_GLOBAL_POSITION_INT, 28, 104),
        (bridge.MSG_EXTENDED_SYS_STATE, 2, 130),
    ):
        oversized = frame_with(msgid, b"\x01" * (max_len + 1), crc_extra=extra)
        with pytest.raises(bridge.MavlinkError):
            bridge.decode_frame(oversized)


def test_wave4_adapter_gps_global_ext_state_source_gating_and_freshness() -> None:
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, stale_after_s=2.0)

    assert adapter.gps_raw() is None and adapter.gps_raw_fresh() is False
    assert adapter.global_position() is None and adapter.global_position_fresh() is False
    assert adapter.extended_sys_state() is None and adapter.extended_sys_state_fresh() is False
    assert adapter.drone_pose() is None

    # Wrong sysid/compid frames must be ignored by autopilot source-gating and never populate state.
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(seq=0, fix_type=6, satellites_visible=12, sysid=2, compid=1),
            bridge.encode_global_position_int(seq=1, lat=-353632621, lon=1491652374, sysid=1, compid=190),
            bridge.encode_extended_sys_state(seq=2, landed_state=2, sysid=2, compid=1),
        ]
    )
    adapter.poll()
    assert adapter.gps_raw() is None
    assert adapter.global_position() is None
    assert adapter.extended_sys_state() is None

    # With accept_system_id/accept_component_id configured, wrong-source frames also increment frames_filtered.
    strict_transport = FakeTransport()
    strict_adapter = bridge.MavlinkAdapter(
        strict_transport, clock=clock, accept_system_id=1, accept_component_id=1
    )
    strict_transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(seq=0, fix_type=6, sysid=2, compid=1),
            bridge.encode_global_position_int(seq=1, lat=0, lon=0, sysid=1, compid=190),
            bridge.encode_extended_sys_state(seq=2, landed_state=2, sysid=2, compid=1),
        ]
    )
    strict_adapter.poll()
    assert strict_adapter.frames_filtered == 3
    assert strict_adapter.gps_raw() is None

    # Valid autopilot (sysid=1, compid=1) frames populate read-only snapshots.
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(
                seq=3,
                time_usec=500000,
                fix_type=3,
                lat=-353632621,
                lon=1491652374,
                alt=584000,
                eph=125,
                epv=250,
                vel=150,
                cog=4500,
                satellites_visible=10,
            ),
            bridge.encode_global_position_int(
                seq=4,
                time_boot_ms=1000,
                lat=-353632621,
                lon=1491652374,
                alt=589000,
                relative_alt=5000,
                vx=120,
                vy=-30,
                vz=-10,
                hdg=27050,
            ),
            bridge.encode_extended_sys_state(
                seq=5, vtol_state=0, landed_state=bridge.MAV_LANDED_STATE_LANDING
            ),
        ]
    )
    adapter.poll()

    gps = adapter.gps_raw()
    assert gps is not None
    assert gps.has_3d_fix is True
    assert gps.fix_type == 3
    assert gps.satellites_visible == 10
    assert gps.eph_m == pytest.approx(1.25)
    assert gps.epv_m == pytest.approx(2.50)
    assert gps.vel_mps == pytest.approx(1.50)
    assert gps.cog_deg == pytest.approx(45.0)
    assert adapter.gps_raw_fresh() is True

    # Unknown uint16 sentinels decode to None on GpsRaw and GlobalPosition.
    transport.inbox.append(
        bridge.encode_gps_raw_int(
            seq=6,
            fix_type=1,
            eph=bridge.UINT16_UNKNOWN,
            epv=bridge.UINT16_UNKNOWN,
            vel=bridge.UINT16_UNKNOWN,
            cog=bridge.UINT16_UNKNOWN,
            satellites_visible=0,
        )
    )
    adapter.poll()
    gps2 = adapter.gps_raw()
    assert gps2 is not None and gps2.has_3d_fix is False
    assert gps2.eph_m is None and gps2.epv_m is None and gps2.vel_mps is None and gps2.cog_deg is None

    # Out-of-range centidegrees (> 36000) fail closed to None rather than wrapping modulo 360.
    transport.inbox.extend(
        [
            bridge.encode_gps_raw_int(seq=7, fix_type=3, cog=40000),
            bridge.encode_global_position_int(seq=8, lat=-353632621, lon=1491652374, hdg=50000),
        ]
    )
    adapter.poll()
    gps_oob = adapter.gps_raw()
    gp_oob = adapter.global_position()
    assert gps_oob is not None and gps_oob.cog_deg is None
    assert gp_oob is not None and gp_oob.hdg_deg is None

    # Restore valid GLOBAL_POSITION_INT for remaining assertions.
    transport.inbox.append(
        bridge.encode_global_position_int(
            seq=9,
            time_boot_ms=1000,
            lat=-353632621,
            lon=1491652374,
            alt=589000,
            relative_alt=5000,
            vx=120,
            vy=-30,
            vz=-10,
            hdg=27050,
        )
    )
    adapter.poll()

    gp = adapter.global_position()
    assert gp is not None
    assert gp.lat_deg == pytest.approx(-35.3632621, abs=1e-7)
    assert gp.lon_deg == pytest.approx(149.1652374, abs=1e-7)
    assert gp.relative_alt_m == pytest.approx(5.0)
    assert gp.hdg_deg == pytest.approx(270.5)
    assert adapter.global_position_fresh() is True

    ext = adapter.extended_sys_state()
    assert ext is not None
    assert ext.is_landing is True
    assert ext.is_on_ground is False
    assert ext.is_in_air is False
    assert ext.is_takeoff is False
    assert adapter.extended_sys_state_fresh() is True

    # Freshness expires after stale_after_s (2.0 s).
    clock.t = 102.5
    assert adapter.gps_raw_fresh() is False
    assert adapter.global_position_fresh() is False
    assert adapter.extended_sys_state_fresh() is False
    assert adapter.drone_pose() is None
    assert adapter.gps_raw_fresh(now=101.0) is True
    assert adapter.global_position_fresh(now=101.0) is True
    assert adapter.extended_sys_state_fresh(now=101.0) is True


def test_wave4_adapter_drone_pose_heading_precedence_and_bounds() -> None:
    clock = Clock(200.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, stale_after_s=2.0)

    # Validates `now` even before global_position exists.
    with pytest.raises(bridge.MavlinkError):
        adapter.drone_pose(now=float("nan"))

    # Out-of-range lat/lon fails closed to None.
    transport.inbox.append(
        bridge.encode_global_position_int(seq=0, lat=950_000_000, lon=0, hdg=1000)
    )
    adapter.poll()
    assert adapter.drone_pose() is None

    # Valid GLOBAL_POSITION_INT with hdg=90.0 deg -> uses hdg_deg when ATTITUDE absent.
    transport.inbox.append(
        bridge.encode_global_position_int(seq=1, lat=-353632621, lon=1491652374, hdg=9000)
    )
    adapter.poll()
    dp1 = adapter.drone_pose()
    assert dp1 is not None
    assert dp1.lat == pytest.approx(-35.3632621, abs=1e-7)
    assert dp1.lon == pytest.approx(149.1652374, abs=1e-7)
    assert dp1.heading_deg == pytest.approx(90.0)

    # Fresh ATTITUDE yaw overrides hdg_deg.
    transport.inbox.append(
        bridge.encode_attitude(seq=2, time_boot_ms=1000, yaw=math.radians(135.0))
    )
    adapter.poll()
    dp2 = adapter.drone_pose()
    assert dp2 is not None and dp2.heading_deg == pytest.approx(135.0, abs=1e-3)

    # When ATTITUDE goes stale and hdg is UINT16_UNKNOWN, falls back to adapter.pose().heading_deg.
    clock.t = 203.0
    transport.inbox.extend(
        [
            bridge.encode_local_position_ned(
                seq=3, time_boot_ms=2000, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=2.0, vz=0.0
            ),
            bridge.encode_global_position_int(
                seq=4, lat=-353632621, lon=1491652374, hdg=bridge.UINT16_UNKNOWN
            ),
        ]
    )
    adapter.poll()
    dp3 = adapter.drone_pose()
    assert dp3 is not None and dp3.heading_deg == pytest.approx(90.0, abs=1e-3)

    # Historical `now` when ATTITUDE was still fresh preserves ATTITUDE yaw (not later COG).
    # (Re-send global position at t=200.5 on a fresh adapter to isolate historical query.)
    hist_clock = Clock(100.0)
    hist_transport = FakeTransport()
    hist_adapter = bridge.MavlinkAdapter(hist_transport, clock=hist_clock, stale_after_s=2.0)
    hist_transport.inbox.extend(
        [
            bridge.encode_attitude(seq=0, time_boot_ms=100, yaw=math.radians(135.0)),
            bridge.encode_global_position_int(seq=1, lat=-353632621, lon=1491652374, hdg=2000),
        ]
    )
    hist_adapter.poll()
    hist_clock.t = 105.0
    hist_transport.inbox.append(
        bridge.encode_local_position_ned(
            seq=2, time_boot_ms=5000, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=2.0, vz=0.0
        )
    )
    hist_adapter.poll()
    assert hist_adapter.pose().heading_deg == pytest.approx(90.0, abs=1e-3)
    dp_hist = hist_adapter.drone_pose(now=100.5)
    assert dp_hist is not None and dp_hist.heading_deg == pytest.approx(135.0, abs=1e-3)

    # Opt-in require_gps_3d_fix fails closed on Null-Island / absent / no-3D-fix / stale GPS.
    with pytest.raises(ValueError, match="require_gps_3d_fix"):
        hist_adapter.drone_pose(require_gps_3d_fix=1)  # type: ignore[arg-type]
    gps_clock = Clock(300.0)
    gps_transport = FakeTransport()
    gps_adapter = bridge.MavlinkAdapter(gps_transport, clock=gps_clock, stale_after_s=2.0)
    gps_transport.inbox.append(bridge.encode_global_position_int(seq=0, lat=0, lon=0, hdg=0))
    gps_adapter.poll()
    assert gps_adapter.drone_pose(require_gps_3d_fix=True) is None  # GPS_RAW_INT missing
    gps_transport.inbox.append(bridge.encode_gps_raw_int(seq=1, fix_type=1, lat=0, lon=0))
    gps_adapter.poll()
    assert gps_adapter.drone_pose(require_gps_3d_fix=True) is None  # fix_type < 3 (Null Island blocked)
    gps_transport.inbox.append(
        bridge.encode_gps_raw_int(seq=2, fix_type=3, lat=-353632621, lon=1491652374)
    )
    gps_adapter.poll()
    assert gps_adapter.drone_pose(require_gps_3d_fix=True) is not None
    gps_clock.t = 303.0
    gps_transport.inbox.append(
        bridge.encode_global_position_int(seq=3, lat=-353632621, lon=1491652374, hdg=9000)
    )
    gps_adapter.poll()
    assert gps_adapter.drone_pose(require_gps_3d_fix=False) is not None
    assert gps_adapter.drone_pose(require_gps_3d_fix=True) is None  # GPS_RAW_INT stale


def test_wave4_adapter_command_long_land_mode_interval_and_seq_preservation() -> None:
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, target_system=1, target_component=1)

    adapter.request_land(confirmation=1)
    adapter.request_mode(4, base_mode=bridge.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, confirmation=2)
    adapter.request_message_interval(bridge.MSG_EXTENDED_SYS_STATE, 500_000, confirmation=0)
    assert len(transport.sent) == 3

    f_land = bridge.decode_frame(transport.sent[0])
    assert f_land.msgid == bridge.MSG_COMMAND_LONG
    assert f_land.fields["command"] == bridge.MAV_CMD_NAV_LAND
    assert f_land.fields["confirmation"] == 1
    assert f_land.seq == 0

    f_mode = bridge.decode_frame(transport.sent[1])
    assert f_mode.fields["command"] == bridge.MAV_CMD_DO_SET_MODE
    assert f_mode.fields["param1"] == 1.0
    assert f_mode.fields["param2"] == 4.0
    assert f_mode.fields["confirmation"] == 2
    assert f_mode.seq == 1

    f_int = bridge.decode_frame(transport.sent[2])
    assert f_int.fields["command"] == bridge.MAV_CMD_SET_MESSAGE_INTERVAL
    assert f_int.fields["param1"] == float(bridge.MSG_EXTENDED_SYS_STATE)
    assert f_int.fields["param2"] == 500_000.0
    assert f_int.seq == 2

    # Signed transmit increments frames_signed_sent and produces valid MAVLink 2 signatures.
    signing = bridge.MavlinkSigning(b"\x33" * 32, link_id=11, initial_timestamp=1000)
    adapter.setup_signing(signing, send_setup=False)
    adapter.request_mode(4)
    adapter.request_land()
    assert adapter.frames_signed_sent == 2
    verifier = bridge.MavlinkSigning(
        b"\x33" * 32, link_id=11, initial_timestamp=1000, allow_unsigned=False
    )
    for raw in transport.sent[3:]:
        dec = bridge.decode_frame(raw, signing=verifier)
        assert dec.signed is True and dec.msgid == bridge.MSG_COMMAND_LONG

    # Bounds validation rejects non-exact float32 integers and bad types.
    with pytest.raises(bridge.MavlinkError):
        adapter.request_mode(bridge.COMMAND_LONG_EXACT_INT_MAX + 1)
    with pytest.raises(bridge.MavlinkError):
        adapter.request_mode(-1)
    with pytest.raises(bridge.MavlinkError):
        adapter.request_mode(4, base_mode=256)
    with pytest.raises(bridge.MavlinkError):
        adapter.request_message_interval(bridge.MSG_EXTENDED_SYS_STATE, -2)
    with pytest.raises(bridge.MavlinkError):
        adapter.request_message_interval(0x1000000, 1000)

    # `_seq` must NOT increment when transport raises MavlinkError ("no peer yet").
    class NoPeerTransport(FakeTransport):
        def send(self, datagram: bytes) -> None:
            raise bridge.MavlinkError("no peer yet")

    no_peer_adapter = bridge.MavlinkAdapter(NoPeerTransport())
    for call in (
        lambda: no_peer_adapter.send(Command(0.0, 0.0, 0.0)),
        lambda: no_peer_adapter.send_heartbeat(),
        lambda: no_peer_adapter.request_land(),
        lambda: no_peer_adapter.request_mode(4),
        lambda: no_peer_adapter.request_message_interval(245, 500_000),
    ):
        with pytest.raises(bridge.MavlinkError, match="no peer yet"):
            call()
        assert no_peer_adapter._seq == 0

    adapter.close()
    for call in (
        lambda: adapter.request_land(),
        lambda: adapter.request_mode(4),
        lambda: adapter.request_message_interval(245, 500_000),
    ):
        with pytest.raises(bridge.MavlinkError, match="closed"):
            call()


def test_wave4_link_impairment_transport_drop_reorder_blackout_and_caps() -> None:
    # Deterministic drop + reorder behavior by seed.
    def run_seeded(seed: int) -> tuple[list[bytes], int, int, int]:
        inner = FakeTransport()
        wrapper = bridge.LinkImpairmentTransport(
            inner,
            inbound_drop_rate=0.25,
            outbound_drop_rate=0.25,
            inbound_reorder_rate=0.25,
            seed=seed,
        )
        frames = [bridge.encode_heartbeat(seq=i) for i in range(40)]
        delivered: list[bytes] = []
        for idx in range(0, 40, 4):
            inner.inbox.extend(frames[idx : idx + 4])
            delivered.extend(wrapper.poll())
        delivered.extend(wrapper.poll())
        for i in range(20):
            wrapper.send(bridge.encode_heartbeat(seq=i))
        return delivered, wrapper.inbound_dropped, wrapper.inbound_reordered, wrapper.outbound_dropped

    run1 = run_seeded(404)
    run2 = run_seeded(404)
    assert run1 == run2
    assert run1[1] > 0 and run1[2] > 0 and run1[3] > 0

    # Pure reordering delivers older frame AFTER newer frame, tripping signed replay rejection & unsigned stale drop.
    key = b"\x5a" * 32
    tx_sign = bridge.MavlinkSigning(key, link_id=7, initial_timestamp=5000)
    rx_sign = bridge.MavlinkSigning(key, link_id=7, initial_timestamp=5000, allow_unsigned=False)
    inner_sig = FakeTransport()
    impaired_sig = bridge.LinkImpairmentTransport(
        inner_sig, inbound_reorder_rate=1.0, seed=1, max_delayed=4
    )
    adapter_sig = bridge.MavlinkAdapter(impaired_sig, signing=rx_sign)
    # Poll 1 holds f0 in delayed queue; Poll 2 releases f0 AFTER f1 (with reorder disabled).
    f0 = bridge.encode_heartbeat(seq=0, signing=tx_sign)
    f1 = bridge.encode_heartbeat(seq=1, signing=tx_sign)
    inner_sig.inbox.append(f0)
    adapter_sig.poll()
    assert adapter_sig.frames_signed_verified == 0
    impaired_sig.set_impairment(inbound_reorder_rate=0.0)
    inner_sig.inbox.append(f1)
    adapter_sig.poll()
    assert adapter_sig.frames_signed_verified == 1
    assert adapter_sig.signature_error_count == 1

    # max_datagrams cap is strictly honored even with delayed frames queued.
    inner_cap = FakeTransport()
    impaired_cap = bridge.LinkImpairmentTransport(inner_cap, inbound_reorder_rate=1.0, seed=1)
    inner_cap.inbox.extend([b"a", b"b", b"c"])
    assert impaired_cap.poll(max_datagrams=3) == []
    impaired_cap.set_impairment(inbound_reorder_rate=0.0)
    inner_cap.inbox.extend([b"d", b"e"])
    out_cap = impaired_cap.poll(max_datagrams=3)
    assert len(out_cap) == 3 and out_cap == [b"d", b"e", b"a"]
    assert impaired_cap.poll(max_datagrams=3) == [b"b", b"c"]

    # Blackout drains inner inbox so stale frames do not burst after recovery; drop_outbound=False allows sends.
    clock = Clock(50.0)
    inner_bo = FakeTransport()
    impaired_bo = bridge.LinkImpairmentTransport(inner_bo, clock=clock, seed=1)
    until = impaired_bo.start_blackout(2.0, drop_outbound=False)
    assert until == pytest.approx(52.0)
    assert impaired_bo.blackout_active() is True
    # Pure query with explicit future `now` MUST NOT cancel an active blackout!
    assert impaired_bo.blackout_active(now=999.0) is False
    assert impaired_bo.blackout_active() is True
    inner_bo.inbox.extend([b"stale1", b"stale2"])
    assert impaired_bo.poll() == []
    assert inner_bo.inbox == []
    assert impaired_bo.inbound_blackout_dropped == 2
    impaired_bo.send(b"out_ok")
    assert inner_bo.sent == [b"out_ok"] and impaired_bo.outbound_blackout_dropped == 0
    clock.t = 52.0
    assert impaired_bo.blackout_active() is False
    inner_bo.inbox.append(b"fresh")
    assert impaired_bo.poll() == [b"fresh"]

    # Blackout with drop_outbound=True suppresses outbound silently without fabricating OSError.
    impaired_bo.start_blackout(1.0, drop_outbound=True)
    impaired_bo.send(b"dropped_out")
    assert len(inner_bo.sent) == 1 and impaired_bo.outbound_blackout_dropped == 1
    impaired_bo.clear_blackout()
    assert impaired_bo.blackout_active() is False

    # Partial set_impairment updates preserve untouched rates and reject invalid values without partial mutation.
    impaired_bo.set_impairment(inbound_drop_rate=0.2, outbound_drop_rate=0.3, inbound_reorder_rate=0.4)
    impaired_bo.set_impairment(outbound_drop_rate=0.5)
    assert impaired_bo._inbound_drop_rate == pytest.approx(0.2)
    assert impaired_bo._outbound_drop_rate == pytest.approx(0.5)
    assert impaired_bo._inbound_reorder_rate == pytest.approx(0.4)
    with pytest.raises(ValueError):
        impaired_bo.set_impairment(inbound_drop_rate=0.1, outbound_drop_rate=2.0)
    assert impaired_bo._inbound_drop_rate == pytest.approx(0.2)

    # Overflowing blackout end timestamp raises ValueError instead of latching infinity.
    overflow_imp = bridge.LinkImpairmentTransport(FakeTransport(), clock=Clock(1e308))
    with pytest.raises(ValueError, match="overflows"):
        overflow_imp.start_blackout(1e308)

    # no_peer and closed inner states delegate directly so MavlinkError is never silently dropped.
    class UnpeeredTransport(FakeTransport):
        link_state = "no_peer"

        def send(self, datagram: bytes) -> None:
            raise bridge.MavlinkError("no peer yet")

    unpeered_wrap = bridge.LinkImpairmentTransport(UnpeeredTransport(), outbound_drop_rate=1.0)
    with pytest.raises(bridge.MavlinkError, match="no peer yet"):
        unpeered_wrap.send(b"x")

    class ClosedInnerTransport(FakeTransport):
        link_state = "closed"

        def send(self, datagram: bytes) -> None:
            raise bridge.MavlinkError("transport is closed")

    closed_inner_wrap = bridge.LinkImpairmentTransport(
        ClosedInnerTransport(), outbound_drop_rate=1.0
    )
    with pytest.raises(bridge.MavlinkError, match="closed"):
        closed_inner_wrap.send(b"x")

    # Validation errors & close idempotency.
    with pytest.raises(ValueError):
        bridge.LinkImpairmentTransport(FakeTransport(), inbound_drop_rate=1.5)
    with pytest.raises(ValueError):
        bridge.LinkImpairmentTransport(FakeTransport(), seed=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.MavlinkError):
        impaired_bo.blackout_active(now=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        impaired_bo.start_blackout(0.0)
    impaired_bo.close()
    impaired_bo.close()
    assert impaired_bo.link_state == "closed"
    assert impaired_bo.poll() == []
    with pytest.raises(bridge.MavlinkError, match="closed"):
        impaired_bo.send(b"x")
    with pytest.raises(bridge.MavlinkError, match="closed"):
        impaired_bo.start_blackout(1.0)


def test_wave4_harness_params_and_text_classifiers() -> None:
    harness = load_harness()
    assert "gnss_land" in harness.SCENARIOS
    assert "link_recovery" in harness.SCENARIOS
    assert "health_gates" in harness.SCENARIOS
    assert "param_audit_replay" in harness.SCENARIOS
    assert "pilot_takeover_actuator" in harness.SCENARIOS
    assert "sensor_health_stick_override" in harness.SCENARIOS
    assert "wind_authority_attitude_gate" in harness.SCENARIOS
    assert "redundancy_esc_gate" in harness.SCENARIOS
    assert len(harness.SCENARIOS) == 21

    gnss_lines = harness.param_lines("gnss_land")
    assert "FS_EKF_ACTION 1" in gnss_lines
    assert "SR1_EXT_STAT 2" in gnss_lines
    assert "ARMING_CHECK 1" in gnss_lines
    assert harness.gnss_land_param_mismatches(harness.gnss_land_expected()) == []
    bad_gnss = dict(harness.gnss_land_expected())
    bad_gnss["FS_EKF_ACTION"] = 0.0
    assert harness.gnss_land_param_mismatches(bad_gnss)

    link_lines = harness.param_lines("link_recovery")
    assert "FENCE_ACTION 4" in link_lines
    assert "FENCE_RADIUS 15" in link_lines
    assert "BATT_FS_LOW_ACT 2" in link_lines
    assert "BATT_FS_CRT_ACT 1" in link_lines
    assert harness.link_recovery_param_mismatches(harness.link_recovery_expected()) == []
    bad_link = dict(harness.link_recovery_expected())
    bad_link["FENCE_ACTION"] = 1.0
    assert harness.link_recovery_param_mismatches(bad_link)

    assert harness.is_ekf_failsafe_text("EKF Failsafe: changed to LAND Mode") is True
    assert harness.is_ekf_failsafe_text("EKF variance") is False
    assert harness.is_ekf_failsafe_text("EKF3 IMU0 is using GPS") is False
    assert harness.is_battery_critical_text("Battery 1 is critical 9.60V used 2 mAh") is True
    assert harness.is_battery_critical_text("Battery 1 is low 10.40V used 1 mAh") is False
    assert harness.is_battery_low_text("Battery 1 is low 10.40V used 1 mAh") is True


def passing_gnss_land_observation(harness):
    return harness.GnssLandObservation(
        interval_ack_command=bridge.MAV_CMD_SET_MESSAGE_INTERVAL,
        interval_ack_result=bridge.MAV_RESULT_ACCEPTED,
        interval_ack_target_system=1,
        interval_ack_target_component=190,
        ground_landed_state_ok=True,
        ground_gps_3d_fix_ok=True,
        ground_global_pose_aligned=True,
        valid_arm_result=0,
        valid_armed=True,
        in_air_landed_state_ok=True,
        adapter_sys_status_seen=True,
        companion_tracking_seen=True,
        place_override_selective=True,
        place_camera_weight=0.14,
        follow_motion_m=3.4,
        follow_no_clamp_or_kill=True,
        sim_gps_disable_set=True,
        gps_loss_detected_s=0.5,
        gps_loss_fix_type=1,
        drone_pose_gated_on_loss=True,
        gps_supervisor_clamped_before_ekf=True,
        ekf_failsafe_statustext_gcs=True,
        ekf_failsafe_statustext_adapter=True,
        land_mode_gcs=True,
        land_mode_stays_land=True,
        land_mode_exited=False,
        land_mode_adapter=True,
        ekf_response_s=8.1,
        post_loss_nonzero_setpoints=0,
        non_guided_suppressed=True,
        local_pos_stale_failclosed=True,
        no_fence_breach=True,
        altitude_before_loss_m=4.95,
        min_global_rel_alt_m=0.0,
        final_global_rel_alt_m=0.0,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground_seen=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=25.0,
        supervisor_tick_count=120,
        global_position_fresh_final=True,
        autopilot_state_fresh_final=True,
        ext_state_fresh_final=True,
        adapter_framing_errors_startup=2,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=180,
        adapter_decode_counter_consistent=True,
    )


def test_wave4_harness_gnss_land_evaluation_passes(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "gnss_land"
    report.report_path = tmp_path / "gnss-land-report.json"
    assert harness.evaluate_gnss_land_observation(report, passing_gnss_land_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "gnss_land"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("interval_ack_result", 4, "gnss_land_interval_ack_accepted"),
        ("ground_landed_state_ok", False, "gnss_land_ground_landed_state"),
        ("ground_gps_3d_fix_ok", False, "gnss_land_ground_gps_3d_fix"),
        ("ground_global_pose_aligned", False, "gnss_land_ground_global_pose_aligned"),
        ("valid_arm_result", 4, "gnss_land_checked_arm_accepted"),
        ("in_air_landed_state_ok", False, "gnss_land_in_air_landed_state"),
        ("adapter_sys_status_seen", False, "gnss_land_adapter_sys_status_received"),
        ("companion_tracking_seen", False, "gnss_land_companion_tracking_seen"),
        ("place_override_selective", False, "gnss_land_place_override_applied"),
        ("place_camera_weight", 0.5, "gnss_land_place_override_applied"),
        ("follow_motion_m", 1.5, "gnss_land_follow_motion_2m"),
        ("follow_no_clamp_or_kill", False, "gnss_land_follow_no_clamp_or_kill"),
        ("sim_gps_disable_set", False, "gnss_land_sim_gps_disable_set"),
        ("gps_loss_fix_type", 3, "gnss_land_adapter_gps_loss_detected"),
        ("gps_loss_detected_s", 5.0, "gnss_land_adapter_gps_loss_detected"),
        ("drone_pose_gated_on_loss", False, "gnss_land_drone_pose_gated_on_loss"),
        ("gps_supervisor_clamped_before_ekf", False, "gnss_land_supervisor_clamped_before_ekf"),
        ("ekf_failsafe_statustext_gcs", False, "gnss_land_ekf_statustext_gcs"),
        ("ekf_failsafe_statustext_adapter", False, "gnss_land_ekf_statustext_adapter"),
        ("land_mode_gcs", False, "gnss_land_mode_gcs"),
        ("land_mode_exited", True, "gnss_land_mode_stays_land"),
        ("land_mode_adapter", False, "gnss_land_mode_adapter"),
        ("ekf_response_s", 20.0, "gnss_land_ekf_response_time"),
        ("post_loss_nonzero_setpoints", 1, "gnss_land_post_loss_setpoints_zero"),
        ("non_guided_suppressed", False, "gnss_land_non_guided_suppressed"),
        ("local_pos_stale_failclosed", False, "gnss_land_local_pos_stale_failclosed"),
        ("no_fence_breach", False, "gnss_land_no_fence_breach"),
        ("altitude_before_loss_m", 3.5, "gnss_land_altitude_before_loss_4m"),
        ("final_global_rel_alt_m", 0.6, "gnss_land_descended_to_touchdown"),
        ("ext_state_landing_seen", False, "gnss_land_ext_state_landing_seen"),
        ("ext_state_on_ground_final", False, "gnss_land_ext_state_on_ground_final"),
        ("sim_hit_ground_seen", False, "gnss_land_sim_hit_ground"),
        ("disarm_statustext_gcs", False, "gnss_land_disarm_statustext_gcs"),
        ("disarm_statustext_adapter", False, "gnss_land_disarm_statustext_adapter"),
        ("gcs_disarmed", False, "gnss_land_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "gnss_land_adapter_auto_disarmed"),
        ("disarm_time_s", 55.0, "gnss_land_auto_disarm_time"),
        ("supervisor_tick_count", 2, "gnss_land_supervisor_ticking_during_land"),
        ("global_position_fresh_final", False, "gnss_land_global_and_state_fresh_final"),
        ("ext_state_fresh_final", False, "gnss_land_global_and_state_fresh_final"),
        ("adapter_framing_errors_delta", 1, "gnss_land_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "gnss_land_adapter_unknown_msgid_split"),
    ],
)
def test_wave4_harness_gnss_land_evaluation_fails_closed(field: str, value: object, check: str) -> None:
    harness = load_harness()
    obs = copy.copy(passing_gnss_land_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_gnss_land_observation(report, obs)
    assert report.checks[check] is False


def passing_link_recovery_observation(harness):
    return harness.LinkRecoveryObservation(
        setup_signing_sent=True,
        signing_active=True,
        interval_ack_accepted=True,
        ground_landed_state_ok=True,
        valid_arm_result=0,
        valid_armed=True,
        in_air_landed_state_ok=True,
        adapter_sys_status_seen=True,
        impaired_follow_motion_m=3.2,
        impaired_inbound_dropped=25,
        impaired_outbound_dropped=6,
        impaired_inbound_reordered=12,
        impaired_seq_gap_events=18,
        impaired_seq_gap_frames=30,
        impaired_reordered_sig_errors=8,
        impaired_follow_no_kill=True,
        impaired_follow_fresh=True,
        short_blackout_dropped=14,
        short_blackout_no_false_stale=True,
        brake_breach_status_seen=True,
        brake_breach_type=harness.FENCE_BREACH_BOUNDARY,
        brake_statustext_gcs=True,
        brake_statustext_adapter=True,
        brake_mode_gcs=True,
        brake_mode_adapter=True,
        brake_non_guided_suppressed=True,
        recovery_mode_ack_accepted=True,
        recovery_mode_ack_s=0.15,
        recovery_guided_gcs=True,
        recovery_guided_adapter=True,
        recovery_breach_cleared=True,
        recovery_statustext_cleared=True,
        recovery_final_inside_radius=True,
        signed_land_ack_accepted=True,
        signed_land_ack_s=0.2,
        signed_land_mode_gcs=True,
        signed_land_mode_adapter=True,
        sim_batt_low_set=True,
        adapter_low_voltage_seen=True,
        software_battery_gate_clamped=True,
        batt_low_statustext_seen=True,
        batt_low_rtl_gcs=True,
        batt_low_rtl_adapter=True,
        batt_low_response_s=1.2,
        sim_batt_crt_set=True,
        batt_crt_statustext_seen=True,
        batt_crt_land_gcs=True,
        batt_crt_land_stays_land=True,
        batt_crt_land_exited=False,
        batt_crt_land_adapter=True,
        batt_crt_response_s=2.3,
        altitude_before_batt_m=4.9,
        min_altitude_m=0.0,
        final_altitude_m=0.0,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground_seen=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=19.5,
        long_blackout_stale_s=2.1,
        long_blackout_fresh_false=True,
        long_blackout_kill_reason="stale",
        long_blackout_supervisor_reason="telemetry_stale",
        long_blackout_zero_setpoints=True,
        long_blackout_recovered_fresh=True,
        long_blackout_supervisor_stays_latched=True,
        signed_frames_verified=400,
        signed_frames_sent=120,
        adapter_framing_errors_startup=2,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=200,
        adapter_decode_counter_consistent=True,
    )


def test_wave4_harness_link_recovery_evaluation_passes(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "link_recovery"
    report.report_path = tmp_path / "link-recovery-report.json"
    assert (
        harness.evaluate_link_recovery_observation(report, passing_link_recovery_observation(harness))
        is True
    )
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "link_recovery"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("setup_signing_sent", False, "link_recovery_setup_signing_sent"),
        ("interval_ack_accepted", False, "link_recovery_interval_ack_accepted"),
        ("ground_landed_state_ok", False, "link_recovery_ground_landed_state"),
        ("valid_arm_result", 4, "link_recovery_checked_arm_accepted"),
        ("in_air_landed_state_ok", False, "link_recovery_in_air_landed_state"),
        ("adapter_sys_status_seen", False, "link_recovery_adapter_sys_status_received"),
        ("impaired_follow_motion_m", 1.1, "link_recovery_impaired_follow_motion_2m"),
        ("impaired_inbound_dropped", 2, "link_recovery_impaired_drops_observed"),
        ("impaired_outbound_dropped", 0, "link_recovery_impaired_drops_observed"),
        ("impaired_inbound_reordered", 0, "link_recovery_impaired_drops_observed"),
        ("impaired_seq_gap_events", 0, "link_recovery_impaired_seq_gaps_observed"),
        ("impaired_reordered_sig_errors", 0, "link_recovery_impaired_reordered_signed_rejected"),
        ("impaired_follow_no_kill", False, "link_recovery_impaired_follow_healthy"),
        ("short_blackout_dropped", 0, "link_recovery_short_blackout_no_false_stale"),
        ("short_blackout_no_false_stale", False, "link_recovery_short_blackout_no_false_stale"),
        ("brake_breach_status_seen", False, "link_recovery_brake_fence_breach_observed"),
        ("brake_statustext_adapter", False, "link_recovery_brake_statustext"),
        ("brake_mode_adapter", False, "link_recovery_brake_mode_active"),
        ("brake_non_guided_suppressed", False, "link_recovery_brake_non_guided_suppressed"),
        ("recovery_mode_ack_accepted", False, "link_recovery_mode_ack_accepted"),
        ("recovery_mode_ack_s", 5.0, "link_recovery_mode_ack_accepted"),
        ("recovery_guided_adapter", False, "link_recovery_guided_restored"),
        ("recovery_breach_cleared", False, "link_recovery_fence_breach_cleared"),
        ("signed_land_ack_accepted", False, "link_recovery_signed_land_ack_accepted"),
        ("signed_land_ack_s", 5.0, "link_recovery_signed_land_ack_accepted"),
        ("signed_land_mode_gcs", False, "link_recovery_signed_land_mode_entered"),
        ("signed_land_mode_adapter", False, "link_recovery_signed_land_mode_entered"),
        ("sim_batt_low_set", False, "link_recovery_sim_batt_low_set"),
        ("adapter_low_voltage_seen", False, "link_recovery_adapter_low_voltage_seen"),
        ("software_battery_gate_clamped", False, "link_recovery_software_battery_gate_clamped"),
        ("batt_low_statustext_seen", False, "link_recovery_batt_low_statustext"),
        ("batt_low_rtl_adapter", False, "link_recovery_batt_low_rtl"),
        ("batt_low_response_s", 12.0, "link_recovery_batt_low_rtl"),
        ("sim_batt_crt_set", False, "link_recovery_sim_batt_crt_set"),
        ("batt_crt_statustext_seen", False, "link_recovery_batt_crt_statustext"),
        ("batt_crt_land_exited", True, "link_recovery_batt_crt_land"),
        ("batt_crt_response_s", 12.0, "link_recovery_batt_crt_land"),
        ("altitude_before_batt_m", 3.5, "link_recovery_altitude_before_batt_4m"),
        ("final_altitude_m", 0.7, "link_recovery_descended_to_touchdown"),
        ("ext_state_landing_seen", False, "link_recovery_ext_state_landing_seen"),
        ("ext_state_on_ground_final", False, "link_recovery_ext_state_on_ground_final"),
        ("sim_hit_ground_seen", False, "link_recovery_sim_hit_ground"),
        ("disarm_statustext_gcs", False, "link_recovery_disarm_statustext_gcs"),
        ("disarm_statustext_adapter", False, "link_recovery_disarm_statustext_adapter"),
        ("gcs_disarmed", False, "link_recovery_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "link_recovery_adapter_auto_disarmed"),
        ("disarm_time_s", 50.0, "link_recovery_auto_disarm_time"),
        ("long_blackout_stale_s", 1.5, "link_recovery_long_blackout_stale_failclosed"),
        ("long_blackout_kill_reason", "rc", "link_recovery_long_blackout_stale_failclosed"),
        ("long_blackout_supervisor_stays_latched", False, "link_recovery_long_blackout_recovered"),
        ("signed_frames_verified", 10, "link_recovery_signed_traffic_active"),
        ("adapter_framing_errors_delta", 1, "link_recovery_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "link_recovery_adapter_unknown_msgid_split"),
    ],
)
def test_wave4_harness_link_recovery_evaluation_fails_closed(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_link_recovery_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_link_recovery_observation(report, obs)
    assert report.checks[check] is False


def test_wave5_distance_home_obstacle_wire_roundtrip_and_validation() -> None:
    # DISTANCE_SENSOR (132) full and zero-trimmed round-trip.
    raw_ds = bridge.encode_distance_sensor(
        seq=3,
        time_boot_ms=4200,
        min_distance=20,
        max_distance=5000,
        current_distance=499,
        type=bridge.MAV_DISTANCE_SENSOR_LASER,
        id=1,
        orientation=bridge.MAV_SENSOR_ROTATION_PITCH_270,
        covariance=15,
        horizontal_fov=0.5,
        vertical_fov=0.25,
        quaternion=(1.0, 0.0, 0.0, 0.0),
        signal_quality=92,
    )
    f_ds = bridge.decode_frame(raw_ds)
    assert f_ds.msgid == bridge.MSG_DISTANCE_SENSOR
    assert f_ds.fields["current_distance"] == 499
    assert f_ds.fields["orientation"] == bridge.MAV_SENSOR_ROTATION_PITCH_270
    assert f_ds.fields["quaternion"] == pytest.approx((1.0, 0.0, 0.0, 0.0))
    assert f_ds.fields["signal_quality"] == 92

    # 13-byte zero-trimmed Copter-4.6.3 DISTANCE_SENSOR decodes cleanly via MAVLink 2 zero-extension.
    trimmed_ds = bridge.encode_distance_sensor(
        seq=4,
        time_boot_ms=100,
        min_distance=20,
        max_distance=5000,
        current_distance=510,
        type=4,
        id=0,
        orientation=25,
        covariance=0,
        horizontal_fov=0.0,
        vertical_fov=0.0,
        quaternion=(0.0, 0.0, 0.0, 0.0),
        signal_quality=0,
    )
    assert trimmed_ds[1] <= 14
    f_ds_trim = bridge.decode_frame(trimmed_ds)
    assert f_ds_trim.fields["current_distance"] == 510
    assert f_ds_trim.fields["orientation"] == 25

    # HOME_POSITION (242) round-trip.
    raw_home = bridge.encode_home_position(
        seq=5,
        latitude=-353632610,
        longitude=1491652299,
        altitude=584090,
        x=1.25,
        y=-2.5,
        z=0.5,
        q=(1.0, 0.0, 0.0, 0.0),
        approach_x=0.0,
        approach_y=0.0,
        approach_z=-1.0,
        time_usec=123456789,
    )
    f_home = bridge.decode_frame(raw_home)
    assert f_home.msgid == bridge.MSG_HOME_POSITION
    assert f_home.fields["latitude"] == -353632610
    assert f_home.fields["longitude"] == 1491652299
    assert f_home.fields["q"] == pytest.approx((1.0, 0.0, 0.0, 0.0))
    assert f_home.fields["time_usec"] == 123456789

    # OBSTACLE_DISTANCE (330) signed + unsigned round-trip.
    dists = [bridge.OBSTACLE_DISTANCE_UNKNOWN_CM] * bridge.OBSTACLE_DISTANCE_BINS
    dists[0] = 450
    dists[36] = 1200
    signing = bridge.MavlinkSigning(b"\x33" * 32, link_id=7, initial_timestamp=5000)
    raw_obs = bridge.encode_obstacle_distance(
        seq=6,
        time_usec=987654,
        distances=dists,
        min_distance=20,
        max_distance=2500,
        sensor_type=bridge.MAV_DISTANCE_SENSOR_LASER,
        increment=5,
        increment_f=5.0,
        angle_offset=0.0,
        frame=bridge.MAV_FRAME_BODY_FRD,
        signing=signing,
    )
    f_obs = bridge.decode_frame(raw_obs, signing=signing.derive_link(7, initial_timestamp=5000))
    assert f_obs.msgid == bridge.MSG_OBSTACLE_DISTANCE and f_obs.signed is True
    assert len(f_obs.fields["distances"]) == 72
    assert f_obs.fields["distances"][0] == 450
    assert f_obs.fields["distances"][36] == 1200
    assert f_obs.fields["frame"] == bridge.MAV_FRAME_BODY_FRD

    # Strict validation checks for array fields and bounds.
    with pytest.raises(bridge.FrameError, match="min_distance"):
        bridge.encode_distance_sensor(seq=0, min_distance=500, max_distance=100)
    with pytest.raises(bridge.MavlinkError, match="quaternion"):
        bridge.encode_distance_sensor(seq=0, quaternion=(1.0, 0.0))
    with pytest.raises(bridge.MavlinkError, match="q"):
        bridge.encode_home_position(seq=0, q=(1.0, float("nan"), 0.0, 0.0))
    with pytest.raises(bridge.FrameError, match="72 bins"):
        bridge.encode_obstacle_distance(seq=0, distances=[100] * 71)
    with pytest.raises(bridge.FrameError, match="distances"):
        bridge.encode_obstacle_distance(seq=0, distances="not-a-seq")  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="min_distance"):
        bridge.encode_obstacle_distance(seq=0, distances=dists, min_distance=3000, max_distance=2500)
    with pytest.raises(bridge.FrameError, match="increment_f"):
        bridge.encode_obstacle_distance(seq=0, distances=dists, increment_f=-1.0)
    with pytest.raises(bridge.FrameError, match="angle_offset"):
        bridge.encode_obstacle_distance(seq=0, distances=dists, angle_offset=float("nan"))

    # Optional byte-exact pymavlink parity when installed in the test environment.
    try:
        from pymavlink.dialects.v20 import common as m2
    except ImportError:
        return
    mav = m2.MAVLink(None, srcSystem=1, srcComponent=1)
    mav.seq = 3
    p_ds = mav.distance_sensor_encode(
        4200, 20, 5000, 499, 0, 1, 25, 15, 0.5, 0.25, [1.0, 0.0, 0.0, 0.0], 92
    ).pack(mav)
    assert p_ds == raw_ds
    mav.seq = 5
    p_home = mav.home_position_encode(
        -353632610, 1491652299, 584090, 1.25, -2.5, 0.5, [1.0, 0.0, 0.0, 0.0], 0.0, 0.0, -1.0, 123456789
    ).pack(mav)
    assert p_home == raw_home
    mav.seq = 6
    p_obs = mav.obstacle_distance_encode(
        987654, 0, dists, 5, 20, 2500, 5.0, 0.0, 12
    ).pack(mav)
    assert p_obs == bridge.encode_obstacle_distance(
        seq=6, time_usec=987654, distances=dists, min_distance=20, max_distance=2500,
        sensor_type=0, increment=5, increment_f=5.0, angle_offset=0.0, frame=12,
    )


def test_wave5_adapter_distance_home_attitude_and_sensor_health() -> None:
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, target_system=1, target_component=1)

    # Wrong-source DISTANCE_SENSOR and HOME_POSITION are ignored.
    transport.inbox.extend(
        [
            bridge.encode_distance_sensor(seq=0, current_distance=500, orientation=25, sysid=2, compid=1),
            bridge.encode_distance_sensor(seq=1, current_distance=500, orientation=25, sysid=1, compid=190),
            bridge.encode_home_position(seq=2, latitude=-353632610, longitude=1491652299, sysid=2, compid=1),
        ]
    )
    adapter.poll()
    assert adapter.distance_sensor() is None
    assert adapter.downward_range_m() is None
    assert adapter.forward_obstacle_m() is None
    assert adapter.home_position() is None

    # Out-of-range distance sensor (0 cm < min 20 cm, or 0xFFFF) fails closed to None on downward_range_m().
    transport.inbox.append(
        bridge.encode_distance_sensor(
            seq=3, min_distance=20, max_distance=5000, current_distance=0, orientation=25
        )
    )
    adapter.poll()
    ds_zero = adapter.distance_sensor(25)
    assert ds_zero is not None and ds_zero.in_range is False and ds_zero.current_distance_m is None
    assert adapter.downward_range_m() is None

    # Valid downward (25) and forward (0) distance sensors + HOME_POSITION + ATTITUDE + SYS_STATUS proximity bit.
    transport.inbox.extend(
        [
            bridge.encode_distance_sensor(
                seq=4, min_distance=20, max_distance=5000, current_distance=512, orientation=25
            ),
            bridge.encode_distance_sensor(
                seq=5, min_distance=20, max_distance=2500, current_distance=380, orientation=0
            ),
            bridge.encode_home_position(
                seq=6, latitude=-353632610, longitude=1491652299, altitude=584090,
                x=0.0, y=0.0, z=0.0, q=(1.0, 0.0, 0.0, 0.0), time_usec=1000,
            ),
            bridge.encode_attitude(
                seq=7, time_boot_ms=500, roll=math.radians(10.0), pitch=math.radians(-18.0),
                yaw=math.radians(90.0), rollspeed=0.1, pitchspeed=-0.2, yawspeed=0.3,
            ),
            bridge.encode_sys_status(
                seq=8,
                onboard_control_sensors_present=bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY,
                onboard_control_sensors_enabled=bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY,
                onboard_control_sensors_health=0,
                voltage_battery=12600,
            ),
        ]
    )
    adapter.poll()
    assert adapter.downward_range_m() == pytest.approx(5.12)
    assert adapter.forward_obstacle_m() == pytest.approx(3.80)
    assert set(adapter.distance_sensors().keys()) == {0, 25}
    home = adapter.home_position()
    assert home is not None and home.lat_deg == pytest.approx(-35.3632610, abs=1e-7)
    assert adapter.home_position_fresh() is True
    att = adapter.attitude()
    assert att is not None and adapter.attitude_state_fresh() is True
    assert att.roll_deg == pytest.approx(10.0, abs=1e-3)
    assert att.pitch_deg == pytest.approx(-18.0, abs=1e-3)
    assert att.max_tilt_deg == pytest.approx(18.0, abs=1e-3)
    ss = adapter.sys_status()
    assert ss is not None and ss.sensor_healthy(bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY) is False
    with pytest.raises(bridge.FrameError):
        ss.sensor_healthy(0)

    # Proximity bit turns healthy; invalid HOME_POSITION lat/lon does not overwrite valid home.
    transport.inbox.extend(
        [
            bridge.encode_sys_status(
                seq=9,
                onboard_control_sensors_present=bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY,
                onboard_control_sensors_enabled=bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY,
                onboard_control_sensors_health=bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY,
                voltage_battery=12600,
            ),
            bridge.encode_home_position(seq=10, latitude=950_000_000, longitude=0),
        ]
    )
    adapter.poll()
    assert adapter.sys_status().sensor_healthy(bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY) is True
    assert adapter.home_position() == home

    # Freshness expiry on distance_sensor, home_position, and attitude_state.
    clock.t = 103.0
    assert adapter.distance_sensor_fresh(25) is False
    assert adapter.downward_range_m() is None
    assert adapter.forward_obstacle_m() is None
    assert adapter.home_position_fresh() is False
    assert adapter.attitude_state_fresh() is False

    # Non-finite roll on ATTITUDE updates yaw (if yaw finite) without refreshing AttitudeState.
    bad_att_payload = struct.pack("<I6f", 900, float("nan"), 0.0, math.radians(45.0), 0.0, 0.0, 0.0)
    hdr = bytes((bridge.MAVLINK_V2_STX, len(bad_att_payload), 0, 0, 11, 1, 1)) + (30).to_bytes(3, "little")
    crc = bridge.mavlink_crc(hdr[1:] + bad_att_payload, bridge.CRC_EXTRA[30])
    transport.inbox.append(hdr + bad_att_payload + bytes((crc & 0xFF, crc >> 8)))
    adapter.poll()
    assert adapter.attitude_fresh() is True
    assert adapter.attitude_state_fresh() is False


def test_wave5_adapter_request_message_send_obstacle_distance_and_key_rotation() -> None:
    clock = Clock(50.0)
    transport = FakeTransport()
    key_a = b"\x11" * 32
    key_b = b"\x22" * 32
    sig_a = bridge.MavlinkSigning(key_a, link_id=2, initial_timestamp=10_000)
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, system_id=1, component_id=190, signing=sig_a
    )

    # request_message(HOME_POSITION) signs and sends COMMAND_LONG(512, 242).
    adapter.request_message(bridge.MSG_HOME_POSITION)
    f_req = bridge.decode_frame(transport.sent[-1], signing=sig_a.derive_link(2, initial_timestamp=10_000))
    assert f_req.msgid == bridge.MSG_COMMAND_LONG and f_req.signed is True
    assert f_req.fields["command"] == bridge.MAV_CMD_REQUEST_MESSAGE
    assert f_req.fields["param1"] == float(bridge.MSG_HOME_POSITION)

    # send_obstacle_distance signs and sends OBSTACLE_DISTANCE (330).
    dists = [bridge.OBSTACLE_DISTANCE_UNKNOWN_CM] * 72
    dists[0] = 600
    adapter.send_obstacle_distance(dists, min_distance_cm=20, max_distance_cm=2500)
    f_obs = bridge.decode_frame(transport.sent[-1], signing=sig_a.derive_link(2, initial_timestamp=10_000))
    assert f_obs.msgid == bridge.MSG_OBSTACLE_DISTANCE and f_obs.signed is True
    assert f_obs.fields["distances"][0] == 600
    assert adapter.frames_signed_sent == 2

    # Disarmed key rotation via setup_signing(sig_b) signs SETUP_SIGNING under prior key_a, then switches to key_b.
    sig_b = bridge.MavlinkSigning(key_b, link_id=2, initial_timestamp=sig_a.timestamp + 10)
    adapter.setup_signing(sig_b, send_setup=True)
    f_rot = bridge.decode_frame(transport.sent[-1], signing=sig_a.derive_link(2, initial_timestamp=10_000))
    assert f_rot.msgid == bridge.MSG_SETUP_SIGNING and f_rot.signed is True
    assert f_rot.fields["secret_key"] == key_b

    # Subsequent inbound frame signed with retired key_a is rejected; frame signed with key_b is accepted.
    old_pkt = bridge.encode_heartbeat(seq=0, signing=sig_a.derive_link(1, initial_timestamp=sig_b.timestamp + 100))
    new_pkt = bridge.encode_heartbeat(seq=1, signing=sig_b.derive_link(1, initial_timestamp=sig_b.timestamp + 100))
    transport.inbox.extend([old_pkt, new_pkt])
    decoded = adapter.poll()
    assert decoded == 1
    assert adapter.signature_error_count == 1
    assert adapter.frames_signed_verified == 1

    # Preserves _seq on no-peer MavlinkError and rejects invalid params / closed adapter.
    class NoPeerTransport:
        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            return []

        def send(self, datagram: bytes) -> None:
            raise bridge.MavlinkError("no peer yet")

    no_peer_adapter = bridge.MavlinkAdapter(NoPeerTransport(), clock=clock)
    seq_before = no_peer_adapter._seq
    with pytest.raises(bridge.MavlinkError, match="no peer"):
        no_peer_adapter.send_obstacle_distance(dists)
    assert no_peer_adapter._seq == seq_before
    with pytest.raises(bridge.MavlinkError, match="no peer"):
        no_peer_adapter.request_message(bridge.MSG_HOME_POSITION)
    assert no_peer_adapter._seq == seq_before
    with pytest.raises(bridge.FrameError, match="param2"):
        no_peer_adapter.request_message(bridge.MSG_HOME_POSITION, param2=float("nan"))
    no_peer_adapter.close()
    with pytest.raises(bridge.MavlinkError, match="closed"):
        no_peer_adapter.send_obstacle_distance(dists)


def test_wave5_home_position_nan_q_and_bytes_array_rejection() -> None:
    """ArduPilot sends q=[NaN,NaN,NaN,NaN] in HOME_POSITION; map NaN -> None, reject inf & bytes."""
    with pytest.raises(bridge.FrameError, match="quaternion"):
        bridge.encode_distance_sensor(seq=0, quaternion=b"1234")  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="quaternion"):
        bridge.encode_distance_sensor(seq=0, quaternion=1234)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="q"):
        bridge.encode_home_position(seq=0, q=b"1234")  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="q"):
        bridge.encode_home_position(seq=0, q="1234")  # type: ignore[arg-type]

    clock = Clock(10.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, target_system=1, target_component=1)

    # Raw MAVLink 2 HOME_POSITION with q=(NaN, NaN, NaN, NaN) and zero-trimmed trailing bytes.
    nan = float("nan")
    payload_nan_q = struct.pack(
        "<iiifff4ffffQ",
        -353632610,
        1491652299,
        584090,
        0.0,
        0.0,
        0.0,
        nan,
        nan,
        nan,
        nan,
        0.0,
        0.0,
        0.0,
        123456,
    ).rstrip(b"\x00")
    transport.inbox.append(
        frame_with(bridge.MSG_HOME_POSITION, payload_nan_q, crc_extra=bridge.CRC_EXTRA[bridge.MSG_HOME_POSITION])
    )
    adapter.poll()
    hp = adapter.home_position()
    assert hp is not None
    assert hp.lat_deg == pytest.approx(-35.3632610, abs=1e-7)
    assert hp.lon_deg == pytest.approx(149.1652299, abs=1e-7)
    assert hp.alt_m == pytest.approx(584.09, abs=1e-3)
    assert hp.x_m == 0.0 and hp.y_m == 0.0 and hp.z_m == 0.0
    assert hp.q is None

    # Raw HOME_POSITION with x=inf or q=(inf,...) must be rejected without overwriting hp.
    inf = float("inf")
    payload_inf = struct.pack(
        "<iiifff4ffffQ",
        -100000000,
        100000000,
        100000,
        inf,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        999999,
    )
    transport.inbox.append(
        frame_with(bridge.MSG_HOME_POSITION, payload_inf, crc_extra=bridge.CRC_EXTRA[bridge.MSG_HOME_POSITION])
    )
    adapter.poll()
    assert adapter.home_position() == hp

    # Partial-NaN HOME_POSITION (q=(1, NaN, 0, 0), x=NaN, y=2.0, z=3.0) maps only NaN fields to None.
    payload_partial = struct.pack(
        "<iiifff4ffffQ",
        -353632610,
        1491652299,
        584090,
        nan,
        2.0,
        3.0,
        1.0,
        nan,
        0.0,
        0.0,
        nan,
        1.0,
        -1.0,
        42,
    )
    transport.inbox.append(
        frame_with(
            bridge.MSG_HOME_POSITION,
            payload_partial,
            seq=2,
            crc_extra=bridge.CRC_EXTRA[bridge.MSG_HOME_POSITION],
        )
    )
    adapter.poll()
    hp_part = adapter.home_position()
    assert hp_part is not None
    assert hp_part.x_m is None and hp_part.y_m == pytest.approx(2.0) and hp_part.z_m == pytest.approx(3.0)
    assert hp_part.q is None
    assert hp_part.approach_x_m is None and hp_part.approach_y_m == pytest.approx(1.0)


def test_wave5_review_memoryview_clock_overflow_multibit_sensor_3d_tilt_and_zero_trim() -> None:
    # 1. memoryview is rejected everywhere array_fields are validated.
    with pytest.raises(bridge.FrameError, match="quaternion"):
        bridge.encode_distance_sensor(seq=0, quaternion=memoryview(b"1234"))  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="q"):
        bridge.encode_home_position(seq=0, q=memoryview(b"1234"))  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="distances"):
        bridge.encode_obstacle_distance(seq=0, distances=memoryview(b"a" * 72))  # type: ignore[arg-type]
    with pytest.raises(bridge.MavlinkError, match="quaternion"):
        bridge.encode_message(
            bridge.MSG_DISTANCE_SENSOR,
            [0, 20, 500, 100, 0, 0, 0, 0, 0.0, 0.0, memoryview(b"1234"), 0],  # type: ignore[list-item]
            seq=0,
        )

    # 2. Extreme zero-trimmed payloads (1, 5, 10, 13, 30 bytes) decode cleanly via zero-extension.
    for msgid in (bridge.MSG_DISTANCE_SENSOR, bridge.MSG_HOME_POSITION, bridge.MSG_OBSTACLE_DISTANCE):
        mdef = bridge._MESSAGES[msgid]
        for plen in (1, 5, 10, 13, 30):
            if plen > mdef.payload_len:
                continue
            payload = b"\x01" + b"\x00" * (plen - 1)
            raw = frame_with(msgid, payload, seq=0, crc_extra=mdef.crc_extra)
            dec = bridge.decode_frame(raw)
            assert dec.msgid == msgid and len(dec.payload) == mdef.payload_len

    # 3. SysStatus.sensor_healthy requires ALL bits in a multi-bit mask to be present, enabled, and healthy.
    ss_partial = bridge.SysStatus(0b11, 0b11, 0b01, 0, 12600, -1, 100, 0, 0, 1.0)
    assert ss_partial.sensor_healthy(0b01) is True
    assert ss_partial.sensor_healthy(0b10) is False
    assert ss_partial.sensor_healthy(0b11) is False
    ss_all = bridge.SysStatus(0b11, 0b11, 0b11, 0, 12600, -1, 100, 0, 0, 1.0)
    assert ss_all.sensor_healthy(0b11) is True

    # 4. AttitudeState.total_tilt_deg captures combined roll+pitch 3D tilt and guards >=180 deg wrap.
    att_diag = bridge.AttitudeState(
        time_boot_ms=100,
        roll_deg=30.0,
        pitch_deg=30.0,
        yaw_deg=0.0,
        rollspeed_rps=0.0,
        pitchspeed_rps=0.0,
        yawspeed_rps=0.0,
        updated_s=1.0,
    )
    assert att_diag.max_tilt_deg == pytest.approx(30.0)
    assert att_diag.total_tilt_deg == pytest.approx(41.409622, abs=1e-4)
    att_wrap = bridge.AttitudeState(
        time_boot_ms=100,
        roll_deg=360.0,
        pitch_deg=0.0,
        yaw_deg=0.0,
        rollspeed_rps=0.0,
        pitchspeed_rps=0.0,
        yawspeed_rps=0.0,
        updated_s=1.0,
    )
    assert att_wrap.total_tilt_deg == pytest.approx(360.0)

    # 5. send_obstacle_distance and send fail closed with MavlinkError on huge-clock overflow or bool clock.
    t_box: list[object] = [0.0]
    ad = bridge.MavlinkAdapter(FakeTransport(), clock=lambda: t_box[0], heartbeat_interval_s=None)  # type: ignore[arg-type]
    t_box[0] = 1e305
    with pytest.raises(bridge.MavlinkError, match="finite"):
        ad.send_obstacle_distance([bridge.OBSTACLE_DISTANCE_UNKNOWN_CM] * 72)
    t_box[0] = 1e307
    with pytest.raises(bridge.MavlinkError, match="finite"):
        ad.send(Command(0.0, 0.5, 0.0))
    t_box[0] = True
    with pytest.raises(bridge.MavlinkError, match="finite"):
        ad.send_obstacle_distance([bridge.OBSTACLE_DISTANCE_UNKNOWN_CM] * 72)
    with pytest.raises(bridge.MavlinkError, match="finite"):
        ad.send(Command(0.0, 0.5, 0.0))


def test_wave5_harness_args_params_and_helpers() -> None:
    harness = load_harness()
    assert harness.parse_args(["--scenario", "avoidance"]).scenario == "avoidance"
    assert harness.parse_args(["--scenario", "gps_land_escalation"]).scenario == "gps_land_escalation"

    av_lines = harness.param_lines("avoidance")
    assert "PRX1_TYPE 2" in av_lines
    assert "AVOID_ENABLE 2" in av_lines
    assert "RNGFND1_TYPE 100" in av_lines
    assert "FENCE_ACTION 0" in av_lines
    av_exp = harness.avoidance_expected()
    assert harness.avoidance_param_mismatches(av_exp) == []
    bad_av = dict(av_exp)
    bad_av["AVOID_ENABLE"] = 0.0
    assert any("AVOID_ENABLE" in m for m in harness.avoidance_param_mismatches(bad_av))

    gl_lines = harness.param_lines("gps_land_escalation")
    assert "FS_EKF_ACTION 1" in gl_lines
    assert "AVOID_ENABLE 0" in gl_lines
    gl_exp = harness.gps_land_escalation_expected()
    assert harness.gps_land_escalation_param_mismatches(gl_exp) == []
    bad_gl = dict(gl_exp)
    bad_gl["FS_EKF_ACTION"] = 0.0
    assert any("FS_EKF_ACTION" in m for m in harness.gps_land_escalation_param_mismatches(bad_gl))

    assert harness.is_proximity_prearm_text("Arm: PRX1: No Data") is True
    assert harness.is_proximity_prearm_text("PreArm: Proximity sensor unhealthy") is True
    assert harness.is_proximity_prearm_text("PreArm: Battery 1 below minimum") is False

    # Virtual wall ahead at 10 m along north (heading=0): bin 0 (dead ahead) ~ 1000 cm; bin 36 (behind) unknown.
    bins, perp = harness.virtual_wall_obstacle_bins(harness.Pose(0.0, 0.0, 0.0), 0.0, 0.0, 0.0, 10.0)
    assert len(bins) == bridge.OBSTACLE_DISTANCE_BINS
    assert perp == pytest.approx(10.0)
    assert bins[0] == 1000
    assert bins[36] == bridge.OBSTACLE_DISTANCE_UNKNOWN_CM
    # Past the wall (perp <= 0) clamps forward rays to min_distance_cm.
    bins_past, perp_past = harness.virtual_wall_obstacle_bins(harness.Pose(0.0, 11.0, 0.0), 0.0, 0.0, 0.0, 10.0)
    assert perp_past == pytest.approx(-1.0)
    assert bins_past[0] == 20

    # ClearObstaclePumper stop-before-start, live send, and double-stop safety.
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(0.0))
    lock = threading.RLock()
    pumper_unused = harness.ClearObstaclePumper(adapter, lock, interval_s=0.05)
    pumper_unused.stop()
    pumper_unused.stop()
    assert pumper_unused.error is None

    pumper = harness.ClearObstaclePumper(adapter, lock, interval_s=0.02)
    pumper.start()
    time.sleep(0.08)
    pumper.stop()
    pumper.stop()
    assert pumper.error is None
    assert pumper.sent >= 1
    assert any(bridge.decode_frame(pkt).msgid == bridge.MSG_OBSTACLE_DISTANCE for pkt in transport.sent)


def passing_avoidance_observation(harness):
    return harness.AvoidanceObservation(
        home_ack_accepted=True,
        home_position_aligned=True,
        home_distance_m=0.01,
        distance_interval_ack_accepted=True,
        ext_interval_ack_accepted=True,
        ground_landed_state_ok=True,
        initial_proximity_unhealthy=True,
        negative_arm_result=4,
        negative_armed=False,
        negative_arm_prearm_text=True,
        proximity_healthy_after_stream=True,
        valid_arm_result=0,
        valid_armed=True,
        in_air_landed_state_ok=True,
        hover_rangefinder_m=4.95,
        hover_rangefinder_aligned=True,
        peak_rangefinder_m=7.15,
        post_descent_rangefinder_m=5.05,
        vertical_supervisor_no_clamp_or_kill=True,
        attitude_state_seen=True,
        max_tilt_observed_deg=18.5,
        ground_clearance_clamp_blocked_down=True,
        ground_clearance_clamp_allowed_up=True,
        outbound_obstacle_frames=105,
        max_along_with_wall_m=7.3,
        final_along_with_wall_m=3.9,
        wall_supervisor_no_clamp_or_kill=True,
        software_obstacle_clamp_blocked_fwd=True,
        software_obstacle_clamp_allowed_back=True,
        report_only_breach_seen=True,
        report_only_breach_type=harness.FENCE_BREACH_BOUNDARY,
        report_only_breach_mitigation=harness.FENCE_MITIGATE_NONE,
        report_only_breach_count=1,
        report_only_stayed_guided=True,
        report_only_max_radius_m=15.1,
        software_fence_breach_suppressed=True,
        rtl_ack_accepted=True,
        rtl_ack_s=0.11,
        rtl_mode_gcs=True,
        rtl_mode_stays_rtl=True,
        rtl_mode_exited=False,
        rtl_mode_adapter=True,
        rtl_breach_cleared=True,
        rtl_statustext_cleared=True,
        altitude_before_rtl_m=5.0,
        min_altitude_m=0.0,
        final_altitude_m=0.0,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground_seen=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=24.0,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=2000,
        adapter_decode_counter_consistent=True,
    )


def test_wave5_harness_avoidance_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "avoidance"
    report.report_path = tmp_path / "avoidance-report.json"
    assert harness.evaluate_avoidance_observation(report, passing_avoidance_observation(harness)) is True
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "avoidance"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("home_ack_accepted", False, "avoidance_home_ack_accepted"),
        ("home_position_aligned", False, "avoidance_home_position_aligned"),
        ("home_distance_m", 3.5, "avoidance_home_position_aligned"),
        ("home_distance_m", float("nan"), "avoidance_home_position_aligned"),
        ("distance_interval_ack_accepted", False, "avoidance_interval_acks_accepted"),
        ("ext_interval_ack_accepted", False, "avoidance_interval_acks_accepted"),
        ("ground_landed_state_ok", False, "avoidance_ground_landed_state"),
        ("initial_proximity_unhealthy", False, "avoidance_initial_proximity_unhealthy"),
        ("negative_arm_result", 0, "avoidance_negative_arm_rejected_no_prx"),
        ("negative_armed", True, "avoidance_negative_arm_rejected_no_prx"),
        ("negative_arm_prearm_text", False, "avoidance_negative_arm_rejected_no_prx"),
        ("proximity_healthy_after_stream", False, "avoidance_proximity_healthy_after_stream"),
        ("valid_arm_result", 4, "avoidance_checked_arm_accepted"),
        ("in_air_landed_state_ok", False, "avoidance_in_air_landed_state"),
        ("hover_rangefinder_aligned", False, "avoidance_hover_rangefinder_aligned"),
        ("hover_rangefinder_m", float("nan"), "avoidance_hover_rangefinder_aligned"),
        ("peak_rangefinder_m", 6.0, "avoidance_3d_climb_descent_rangefinder"),
        ("post_descent_rangefinder_m", 6.2, "avoidance_3d_climb_descent_rangefinder"),
        ("vertical_supervisor_no_clamp_or_kill", False, "avoidance_3d_climb_descent_rangefinder"),
        ("attitude_state_seen", False, "avoidance_attitude_within_tilt_limit"),
        ("max_tilt_observed_deg", 50.0, "avoidance_attitude_within_tilt_limit"),
        ("max_tilt_observed_deg", float("nan"), "avoidance_attitude_within_tilt_limit"),
        ("ground_clearance_clamp_blocked_down", False, "avoidance_ground_clearance_probe"),
        ("ground_clearance_clamp_allowed_up", False, "avoidance_ground_clearance_probe"),
        ("outbound_obstacle_frames", 10, "avoidance_autopilot_wall_braked"),
        ("max_along_with_wall_m", 10.5, "avoidance_autopilot_wall_braked"),
        ("max_along_with_wall_m", 1.0, "avoidance_autopilot_wall_braked"),
        ("final_along_with_wall_m", 8.5, "avoidance_autopilot_wall_braked"),
        ("wall_supervisor_no_clamp_or_kill", False, "avoidance_autopilot_wall_braked"),
        ("software_obstacle_clamp_blocked_fwd", False, "avoidance_software_obstacle_probe"),
        ("software_obstacle_clamp_allowed_back", False, "avoidance_software_obstacle_probe"),
        ("report_only_breach_seen", False, "avoidance_report_only_fence_breach_guided"),
        ("report_only_breach_type", 2, "avoidance_report_only_fence_breach_guided"),
        ("report_only_breach_mitigation", 0, "avoidance_report_only_fence_breach_guided"),
        ("report_only_breach_mitigation", 2, "avoidance_report_only_fence_breach_guided"),
        ("report_only_stayed_guided", False, "avoidance_report_only_fence_breach_guided"),
        ("report_only_max_radius_m", 12.0, "avoidance_report_only_fence_breach_guided"),
        ("software_fence_breach_suppressed", False, "avoidance_software_fence_breach_suppressed"),
        ("rtl_ack_accepted", False, "avoidance_rtl_ack_accepted"),
        ("rtl_ack_s", 5.0, "avoidance_rtl_ack_accepted"),
        ("rtl_mode_gcs", False, "avoidance_rtl_mode_entered"),
        ("rtl_mode_stays_rtl", False, "avoidance_rtl_mode_entered"),
        ("rtl_mode_exited", True, "avoidance_rtl_mode_entered"),
        ("rtl_mode_adapter", False, "avoidance_rtl_mode_entered"),
        ("rtl_breach_cleared", False, "avoidance_rtl_fence_breach_cleared"),
        ("rtl_statustext_cleared", False, "avoidance_rtl_fence_breach_cleared"),
        ("altitude_before_rtl_m", 3.0, "avoidance_altitude_before_rtl_4m"),
        ("final_altitude_m", 0.5, "avoidance_descended_to_touchdown"),
        ("ext_state_landing_seen", False, "avoidance_ext_state_landing_seen"),
        ("ext_state_on_ground_final", False, "avoidance_ext_state_on_ground_final"),
        ("sim_hit_ground_seen", False, "avoidance_sim_hit_ground"),
        ("disarm_statustext_gcs", False, "avoidance_disarm_statustext_gcs"),
        ("disarm_statustext_adapter", False, "avoidance_disarm_statustext_adapter"),
        ("gcs_disarmed", False, "avoidance_gcs_auto_disarmed"),
        ("gcs_rearmed_after_disarm", True, "avoidance_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "avoidance_adapter_auto_disarmed"),
        ("disarm_time_s", 60.0, "avoidance_auto_disarm_time"),
        ("adapter_framing_errors_startup", -1, "avoidance_adapter_framing_errors_zero"),
        ("adapter_framing_errors_delta", 1, "avoidance_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "avoidance_adapter_unknown_msgid_split"),
    ],
)
def test_wave5_harness_avoidance_evaluation_fails_closed(field: str, value: object, check: str) -> None:
    harness = load_harness()
    obs = copy.copy(passing_avoidance_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_avoidance_observation(report, obs)
    assert report.checks[check] is False


def passing_gps_land_escalation_observation(harness):
    return harness.GpsLandEscalationObservation(
        key_a_verified_frames=7,
        key_b_rotation_sent=True,
        key_b_verified_frames=14,
        retired_key_a_inbound_rejected=True,
        retired_key_a_pose_unchanged=True,
        retired_key_a_cmd_rejected_by_autopilot=True,
        signed_home_ack_accepted=True,
        signed_home_position_aligned=True,
        signed_home_distance_m=0.01,
        interval_ack_accepted=True,
        ground_landed_state_ok=True,
        valid_arm_result=0,
        valid_armed=True,
        in_air_landed_state_ok=True,
        adapter_sys_status_seen=True,
        clear_camera_kept=True,
        clear_camera_weight=1.0,
        rain_wind_camera_weight=0.28,
        bystander_camera_rejected=True,
        bystander_gnss_kept=True,
        follow_motion_m=2.3,
        follow_no_clamp_or_kill=True,
        attitude_state_seen=True,
        max_tilt_observed_deg=6.2,
        sim_gps_disable_set=True,
        gps_loss_detected_s=0.6,
        gps_fix_type_after_loss=1,
        supervisor_land_latched=True,
        supervisor_land_reason_seen=True,
        signed_land_command_count=1,
        rtl_command_not_sent=True,
        signed_land_ack_accepted=True,
        signed_land_ack_s=0.9,
        land_mode_gcs=True,
        land_mode_stays_land=True,
        land_mode_exited=False,
        land_mode_adapter=True,
        land_mode_response_s=1.0,
        ekf_failsafe_seen=False,
        post_loss_nonzero_setpoints=0,
        non_guided_suppressed=True,
        no_fence_breach=True,
        altitude_before_loss_m=5.0,
        min_global_rel_alt_m=0.0,
        final_global_rel_alt_m=0.01,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground_seen=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=14.2,
        rc_kill_reported=True,
        rc_kill_outranked_land_escalation=True,
        rc_kill_no_extra_command_long=True,
        signed_frames_verified_final=200,
        signed_frames_sent_final=60,
        signature_errors_transition=12,
        signature_errors_delta=1,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=1500,
        adapter_decode_counter_consistent=True,
    )


def test_wave5_harness_gps_land_escalation_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "gps_land_escalation"
    report.report_path = tmp_path / "gps-land-esc-report.json"
    assert (
        harness.evaluate_gps_land_escalation_observation(
            report, passing_gps_land_escalation_observation(harness)
        )
        is True
    )
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "gps_land_escalation"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("key_a_verified_frames", 2, "gps_land_esc_key_rotation_succeeded"),
        ("key_b_rotation_sent", False, "gps_land_esc_key_rotation_succeeded"),
        ("key_b_verified_frames", 3, "gps_land_esc_key_rotation_succeeded"),
        ("retired_key_a_inbound_rejected", False, "gps_land_esc_retired_key_a_inbound_rejected"),
        ("retired_key_a_pose_unchanged", False, "gps_land_esc_retired_key_a_inbound_rejected"),
        ("retired_key_a_cmd_rejected_by_autopilot", False, "gps_land_esc_retired_key_a_cmd_rejected"),
        ("signed_home_ack_accepted", False, "gps_land_esc_signed_home_position"),
        ("signed_home_distance_m", 3.0, "gps_land_esc_signed_home_position"),
        ("signed_home_distance_m", float("nan"), "gps_land_esc_signed_home_position"),
        ("interval_ack_accepted", False, "gps_land_esc_interval_ack_accepted"),
        ("ground_landed_state_ok", False, "gps_land_esc_ground_landed_state"),
        ("valid_arm_result", 4, "gps_land_esc_checked_arm_accepted"),
        ("in_air_landed_state_ok", False, "gps_land_esc_in_air_landed_state"),
        ("adapter_sys_status_seen", False, "gps_land_esc_adapter_sys_status_received"),
        ("clear_camera_kept", False, "gps_land_esc_camera_weather_attention"),
        ("rain_wind_camera_weight", 0.9, "gps_land_esc_camera_weather_attention"),
        ("bystander_camera_rejected", False, "gps_land_esc_bystander_camera_rejected"),
        ("bystander_gnss_kept", False, "gps_land_esc_bystander_camera_rejected"),
        ("follow_motion_m", 1.1, "gps_land_esc_follow_motion_2m"),
        ("follow_no_clamp_or_kill", False, "gps_land_esc_follow_no_clamp_or_kill"),
        ("max_tilt_observed_deg", 50.0, "gps_land_esc_attitude_within_tilt_limit"),
        ("sim_gps_disable_set", False, "gps_land_esc_sim_gps_disable_set"),
        ("gps_loss_detected_s", 6.0, "gps_land_esc_gps_loss_detected"),
        ("gps_fix_type_after_loss", 3, "gps_land_esc_gps_loss_detected"),
        ("supervisor_land_latched", False, "gps_land_esc_supervisor_land_latched"),
        ("supervisor_land_reason_seen", False, "gps_land_esc_supervisor_land_latched"),
        ("signed_land_command_count", 2, "gps_land_esc_single_shot_signed_land_cmd"),
        ("rtl_command_not_sent", False, "gps_land_esc_single_shot_signed_land_cmd"),
        ("signed_land_ack_accepted", False, "gps_land_esc_signed_land_ack"),
        ("signed_land_ack_s", 5.0, "gps_land_esc_signed_land_ack"),
        ("land_mode_gcs", False, "gps_land_esc_land_mode_before_ekf"),
        ("land_mode_exited", True, "gps_land_esc_land_mode_before_ekf"),
        ("ekf_failsafe_seen", True, "gps_land_esc_land_mode_before_ekf"),
        ("land_mode_response_s", 6.0, "gps_land_esc_land_mode_before_ekf"),
        ("post_loss_nonzero_setpoints", 1, "gps_land_esc_post_loss_setpoints_zero"),
        ("non_guided_suppressed", False, "gps_land_esc_non_guided_suppressed"),
        ("no_fence_breach", False, "gps_land_esc_no_fence_breach"),
        ("altitude_before_loss_m", 3.5, "gps_land_esc_altitude_before_loss_4m"),
        ("final_global_rel_alt_m", 0.5, "gps_land_esc_descended_to_touchdown"),
        ("ext_state_landing_seen", False, "gps_land_esc_ext_state_landing_seen"),
        ("ext_state_on_ground_final", False, "gps_land_esc_ext_state_on_ground_final"),
        ("sim_hit_ground_seen", False, "gps_land_esc_sim_hit_ground"),
        ("disarm_statustext_gcs", False, "gps_land_esc_disarm_statustext_gcs"),
        ("disarm_statustext_adapter", False, "gps_land_esc_disarm_statustext_adapter"),
        ("gcs_disarmed", False, "gps_land_esc_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "gps_land_esc_adapter_auto_disarmed"),
        ("disarm_time_s", 50.0, "gps_land_esc_auto_disarm_time"),
        ("rc_kill_reported", False, "gps_land_esc_rc_kill_outranks_escalation"),
        ("rc_kill_outranked_land_escalation", False, "gps_land_esc_rc_kill_outranks_escalation"),
        ("rc_kill_no_extra_command_long", False, "gps_land_esc_rc_kill_outranks_escalation"),
        ("signature_errors_transition", 61, "gps_land_esc_signature_errors_exact"),
        ("signature_errors_delta", 2, "gps_land_esc_signature_errors_exact"),
        ("signed_frames_verified_final", 10, "gps_land_esc_signature_errors_exact"),
        ("adapter_framing_errors_startup", -1, "gps_land_esc_adapter_framing_errors_zero"),
        ("adapter_framing_errors_delta", 1, "gps_land_esc_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "gps_land_esc_adapter_unknown_msgid_split"),
    ],
)
def test_wave5_harness_gps_land_escalation_evaluation_fails_closed(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_gps_land_escalation_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_gps_land_escalation_observation(report, obs)
    assert report.checks[check] is False


def _unknown_v2_frame(
    msgid: int,
    *,
    seq: int,
    sysid: int = 1,
    compid: int = 1,
    payload: bytes = b"\x01\x02\x03\x04",
    signing: bridge.MavlinkSigning | None = None,
) -> bytes:
    incompat = bridge.MAVLINK_IFLAG_SIGNED if (signing is not None and signing.sign_outgoing) else 0
    header = bytes((bridge.MAVLINK_V2_STX, len(payload), incompat, 0, seq, sysid, compid))
    header += msgid.to_bytes(3, "little")
    crc = reference_crc(header[1:] + payload, 0)
    raw = header + payload + bytes((crc & 0xFF, crc >> 8))
    if incompat and signing is not None:
        return signing.sign_frame(raw)
    return raw


def test_now_rejects_bool_explicit_arg() -> None:
    transport = FakeTransport()
    clock = Clock(100.0)
    adapter = bridge.MavlinkAdapter(transport, clock=clock, heartbeat_interval_s=None)
    for bad_now in (True, False, "10.0", object()):
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.poll(now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.fresh(now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.send(Command(0.0, 0.0, 0.0), now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.send_heartbeat(now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.request_return_to_launch(now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.kill_reason(now=bad_now)  # type: ignore[arg-type]
        with pytest.raises(bridge.MavlinkError, match="now must be finite"):
            adapter.manual_kill_active(now=bad_now)  # type: ignore[arg-type]
    # Non-finite / bool clock reading is also rejected before float().
    bool_clock_adapter = bridge.MavlinkAdapter(
        FakeTransport(), clock=lambda: True, heartbeat_interval_s=None  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(bridge.MavlinkError, match="now must be finite"):
        bool_clock_adapter.fresh()


def test_pending_command_tracking_and_ack_correlation() -> None:
    assert bridge.MAV_RESULT_ACCEPTED == 0
    assert bridge.MAV_RESULT_TEMPORARILY_REJECTED == 1
    assert bridge.MAV_RESULT_DENIED == 2
    assert bridge.MAV_RESULT_UNSUPPORTED == 3
    assert bridge.MAV_RESULT_FAILED == 4
    assert bridge.MAV_RESULT_IN_PROGRESS == 5
    assert bridge.MAV_RESULT_CANCELLED == 6
    assert bridge.MAV_RESULT_COMMAND_LONG_ONLY == 7
    assert bridge.MAV_RESULT_COMMAND_INT_ONLY == 8
    assert bridge.MAV_RESULT_COMMAND_UNSUPPORTED_MAV_FRAME == 9

    transport = FakeTransport()
    clock = Clock(10.0)
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, heartbeat_interval_s=None, system_id=1, component_id=190
    )
    assert adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH) is None
    assert adapter.pending_commands() == {}
    for bad_cmd in (-1, 0x10000, True):
        with pytest.raises(bridge.FrameError, match="command"):
            adapter.pending_command(bad_cmd)  # type: ignore[arg-type]

    adapter.request_return_to_launch(confirmation=0, now=10.0)
    pending0 = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pending0 == bridge.PendingCommand(
        command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        confirmation=0,
        sent_s=10.0,
        attempts=1,
        ack=None,
    )
    snap = adapter.pending_commands()
    assert snap == {bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH: pending0}
    snap.clear()
    assert adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH) == pending0

    # Stale ACK older than sent_s updates legacy last_command_ack, but NOT pending.ack.
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=0,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=9.5) == 1
    assert adapter.last_command_ack(command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH) is not None
    assert adapter.last_command_ack(command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH).updated_s == 9.5
    assert adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH).ack is None

    # Fresh IN_PROGRESS ACK correlates cleanly.
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=1,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_IN_PROGRESS,
            progress=50,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=10.2) == 1
    pending_prog = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pending_prog is not None and pending_prog.ack is not None
    assert pending_prog.ack.result == bridge.MAV_RESULT_IN_PROGRESS
    assert pending_prog.ack.updated_s == 10.2

    # Retry with confirmation=1 increments attempts, updates sent_s, and clears ack.
    adapter.request_return_to_launch(confirmation=1, now=10.6)
    pending1 = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pending1 == bridge.PendingCommand(
        command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        confirmation=1,
        sent_s=10.6,
        attempts=2,
        ack=None,
    )

    # Fresh ACCEPTED ACK correlates cleanly.
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=2,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=10.8) == 1
    pending_acc = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pending_acc is not None and pending_acc.ack is not None
    assert pending_acc.ack.result == bridge.MAV_RESULT_ACCEPTED
    assert pending_acc.attempts == 2
    assert pending_acc.confirmation == 1

    # Fresh cycle with confirmation=0 resets attempts to 1 and clears ack.
    adapter.request_return_to_launch(confirmation=0, now=20.0)
    assert adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH) == bridge.PendingCommand(
        command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        confirmation=0,
        sent_s=20.0,
        attempts=1,
        ack=None,
    )

    # All other request_* helpers accept optional now= and track PendingCommand.
    adapter.request_land(confirmation=0, now=21.0)
    assert adapter.pending_command(bridge.MAV_CMD_NAV_LAND).sent_s == 21.0
    adapter.request_mode(4, confirmation=0, now=22.0)
    assert adapter.pending_command(bridge.MAV_CMD_DO_SET_MODE).sent_s == 22.0
    adapter.request_message_interval(245, 500_000, confirmation=0, now=23.0)
    assert adapter.pending_command(bridge.MAV_CMD_SET_MESSAGE_INTERVAL).sent_s == 23.0
    adapter.request_message(242, confirmation=0, now=24.0)
    assert adapter.pending_command(bridge.MAV_CMD_REQUEST_MESSAGE).sent_s == 24.0

    # No-peer MavlinkError and local OSError must NOT mutate _seq or _pending_commands.
    class FailingSendTransport:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def send(self, datagram: bytes) -> None:
            raise self.exc

        def poll(self) -> list[bytes]:
            return []

    no_peer_ad = bridge.MavlinkAdapter(
        FailingSendTransport(bridge.MavlinkError("no peer yet")),
        clock=Clock(30.0),
        heartbeat_interval_s=None,
    )
    with pytest.raises(bridge.MavlinkError, match="no peer yet"):
        no_peer_ad.request_return_to_launch(now=30.0)
    assert no_peer_ad._seq == 0
    assert no_peer_ad.pending_commands() == {}

    oserr_ad = bridge.MavlinkAdapter(
        FailingSendTransport(OSError("ENOBUFS")),
        clock=Clock(30.0),
        heartbeat_interval_s=None,
    )
    oserr_ad.request_return_to_launch(now=30.0)
    assert oserr_ad.transport_error_count == 1
    assert oserr_ad._seq == 0
    assert oserr_ad.pending_commands() == {}


def test_pending_command_ack_does_not_clobber_accepted_or_newer_ack() -> None:
    transport = FakeTransport()
    clock = Clock(10.0)
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, heartbeat_interval_s=None, system_id=1, component_id=190
    )
    adapter.request_return_to_launch(confirmation=0, now=10.0)

    # ACCEPTED arrives at t=10.5.
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=0,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_ACCEPTED,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=10.5) == 1
    pend = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pend is not None and pend.ack is not None
    assert pend.ack.result == bridge.MAV_RESULT_ACCEPTED
    assert pend.ack.updated_s == 10.5

    # Delayed/reordered IN_PROGRESS and TEMPORARILY_REJECTED must NOT downgrade ACCEPTED.
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=1,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_IN_PROGRESS,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=10.6) == 1
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=2,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_TEMPORARILY_REJECTED,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=10.7) == 1
    pend_after = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pend_after is not None and pend_after.ack is not None
    assert pend_after.ack.result == bridge.MAV_RESULT_ACCEPTED
    assert pend_after.ack.updated_s == 10.5

    # Older timestamp (clock rollback) must NOT overwrite a newer non-accepted ACK either.
    adapter.request_land(confirmation=0, now=20.0)
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=3,
            command=bridge.MAV_CMD_NAV_LAND,
            result=bridge.MAV_RESULT_IN_PROGRESS,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=20.5) == 1
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=4,
            command=bridge.MAV_CMD_NAV_LAND,
            result=bridge.MAV_RESULT_TEMPORARILY_REJECTED,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=20.3) == 1
    pend_land = adapter.pending_command(bridge.MAV_CMD_NAV_LAND)
    assert pend_land is not None and pend_land.ack is not None
    assert pend_land.ack.result == bridge.MAV_RESULT_IN_PROGRESS
    assert pend_land.ack.updated_s == 20.5

    # Transmitting a fresh COMMAND_LONG clears the previous accepted ACK cleanly.
    adapter.request_return_to_launch(confirmation=1, now=25.0)
    pend_reset = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pend_reset is not None and pend_reset.ack is None
    transport.inbox.append(
        bridge.encode_command_ack(
            seq=5,
            command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            result=bridge.MAV_RESULT_IN_PROGRESS,
            target_system=1,
            target_component=190,
        )
    )
    assert adapter.poll(now=25.2) == 1
    pend_new = adapter.pending_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    assert pend_new is not None and pend_new.ack is not None
    assert pend_new.ack.result == bridge.MAV_RESULT_IN_PROGRESS


def test_now_rejects_huge_int_overflow() -> None:
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(10.0), heartbeat_interval_s=None)
    huge = 10**400
    with pytest.raises(bridge.MavlinkError, match="now must be finite"):
        adapter.poll(now=huge)
    with pytest.raises(bridge.MavlinkError, match="now must be finite"):
        adapter.fresh(now=huge)
    with pytest.raises(bridge.MavlinkError, match="now must be finite"):
        adapter.send(Command(0.0, 0.0, 0.0), now=huge)
    with pytest.raises(bridge.MavlinkError, match="now must be finite"):
        adapter.request_return_to_launch(now=huge)


def test_statustext_pending_expiry_rollback_and_stray_duplicate_chunks() -> None:
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=Clock(10.0), heartbeat_interval_s=None)

    # 1. Slow-drip duplicate chunk_seq=0 cannot keep an incomplete assembly alive past first_s + expiry_s.
    seq = 0
    for ts in (10.0, 14.0, 18.0):
        transport.inbox.append(
            bridge.encode_statustext(seq=seq, severity=6, text=b"A" * 50, id=31, chunk_seq=0)
        )
        seq += 1
        assert adapter.poll(now=ts) == 1
    assert (1, 1, 31) in adapter._pending_statustexts
    assert adapter.statustext_incomplete_dropped == 0
    # At t=21.0 (now - first_s = 11.0 > expiry_s = 10.0), even though now - last_s == 3.0, it must expire!
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=6, text="ping", id=0, chunk_seq=0)
    )
    seq += 1
    assert adapter.poll(now=21.0) == 1
    assert (1, 1, 31) not in adapter._pending_statustexts
    assert adapter.statustext_incomplete_dropped == 1

    # 2. Clock rollback must not move state.last_s backward.
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=6, text=b"B" * 50, id=32, chunk_seq=0)
    )
    seq += 1
    assert adapter.poll(now=30.0) == 1
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=6, text=b"C" * 50, id=32, chunk_seq=1)
    )
    seq += 1
    assert adapter.poll(now=28.0) == 1
    assert adapter._pending_statustexts[(1, 1, 32)].last_s == 30.0

    # 3. Stray chunk past final_seq and duplicate chunk_seq overwriting a NUL-terminated final chunk are ignored.
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=5, text=b"TAIL", id=33, chunk_seq=1)
    )
    seq += 1
    assert adapter.poll(now=31.0) == 1
    # Stray chunk_seq=2 > final_seq=1 must be ignored.
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=5, text=b"STRAY", id=33, chunk_seq=2)
    )
    seq += 1
    # Duplicate chunk_seq=1 without NUL must NOT overwrite the terminated chunk_seq=1.
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=5, text=b"Z" * 50, id=33, chunk_seq=1)
    )
    seq += 1
    # Now deliver chunk_seq=0 -> must emit original 2-chunk message with "TAIL", NOT "Z"*50 or "STRAY".
    transport.inbox.append(
        bridge.encode_statustext(seq=seq, severity=4, text=b"H" * 50, id=33, chunk_seq=0)
    )
    seq += 1
    assert adapter.poll(now=31.1) == 3
    reass = adapter.last_reassembled_status_text()
    assert reass == bridge.ReassembledStatusText(
        severity=4, text=("H" * 50) + "TAIL", chunk_id=33, chunk_count=2, updated_s=31.1
    )


def test_statustext_utf8_boundary_split_and_bounded_eviction() -> None:
    transport = FakeTransport()
    clock = Clock(10.0)
    adapter = bridge.MavlinkAdapter(transport, clock=clock, heartbeat_interval_s=None)
    assert adapter.reassembled_status_texts() == ()
    assert adapter.last_reassembled_status_text() is None
    assert adapter.statustext_incomplete_dropped == 0

    # 4-byte UTF-8 rocket emoji split across bytes 48-49 of chunk 0 and bytes 0-1 of chunk 1.
    full_msg = ("A" * 48) + "\U0001F680" + ("B" * 52)
    raw_utf8 = full_msg.encode("utf-8")
    assert len(raw_utf8) == 104
    c0 = raw_utf8[0:50]
    c1 = raw_utf8[50:100]
    c2 = raw_utf8[100:]
    assert len(c0) == 50 and len(c1) == 50 and len(c2) == 4

    # Deliver out of order: [1, 0, 2].
    transport.inbox.append(bridge.encode_statustext(seq=0, severity=4, text=c1, id=7, chunk_seq=1))
    assert adapter.poll(now=10.0) == 1
    assert adapter.last_reassembled_status_text() is None
    transport.inbox.append(bridge.encode_statustext(seq=1, severity=4, text=c0, id=7, chunk_seq=0))
    assert adapter.poll(now=10.1) == 1
    assert adapter.last_reassembled_status_text() is None
    transport.inbox.append(bridge.encode_statustext(seq=2, severity=4, text=c2, id=7, chunk_seq=2))
    assert adapter.poll(now=10.2) == 1

    reass = adapter.last_reassembled_status_text()
    assert reass == bridge.ReassembledStatusText(
        severity=4, text=full_msg, chunk_id=7, chunk_count=3, updated_s=10.2
    )
    assert "\ufffd" not in reass.text
    # Legacy status_texts() remains 100% backward compatible (all 3 raw chunks present).
    assert len(adapter.status_texts()) == 3

    # Reverse arrival order [2, 1, 0] (final chunk arrives first) also reassembles cleanly.
    rev_msg = ("C" * 50) + ("D" * 50) + "END"
    rev_bytes = rev_msg.encode("utf-8")
    transport.inbox.extend(
        [
            bridge.encode_statustext(seq=3, severity=5, text=rev_bytes[100:], id=8, chunk_seq=2),
            bridge.encode_statustext(seq=4, severity=5, text=rev_bytes[50:100], id=8, chunk_seq=1),
            bridge.encode_statustext(seq=5, severity=3, text=rev_bytes[0:50], id=8, chunk_seq=0),
        ]
    )
    assert adapter.poll(now=10.5) == 3
    assert adapter.last_reassembled_status_text() == bridge.ReassembledStatusText(
        severity=3, text=rev_msg, chunk_id=8, chunk_count=3, updated_s=10.5
    )

    # Exact 100-byte message terminated by an empty NUL-only chunk_seq=2.
    exact_100 = "E" * 100
    transport.inbox.extend(
        [
            bridge.encode_statustext(seq=6, severity=6, text=exact_100[:50], id=9, chunk_seq=0),
            bridge.encode_statustext(seq=7, severity=6, text=exact_100[50:], id=9, chunk_seq=1),
            bridge.encode_statustext(seq=8, severity=6, text=b"", id=9, chunk_seq=2),
        ]
    )
    assert adapter.poll(now=10.6) == 3
    assert adapter.last_reassembled_status_text() == bridge.ReassembledStatusText(
        severity=6, text=exact_100, chunk_id=9, chunk_count=3, updated_s=10.6
    )

    # Single-frame chunk_id=0 emits immediately.
    transport.inbox.append(bridge.encode_statustext(seq=9, severity=6, text="Single frame", id=0, chunk_seq=0))
    assert adapter.poll(now=10.7) == 1
    assert adapter.last_reassembled_status_text() == bridge.ReassembledStatusText(
        severity=6, text="Single frame", chunk_id=0, chunk_count=1, updated_s=10.7
    )

    # Bounded pending buffer: 20 distinct unterminated chunk_ids evict oldest and stay <= 16.
    seq_cursor = 10
    for cid in range(100, 120):
        transport.inbox.append(
            bridge.encode_statustext(seq=seq_cursor, severity=6, text=b"X" * 50, id=cid, chunk_seq=0)
        )
        seq_cursor += 1
    assert adapter.poll(now=11.0) == 20
    assert len(adapter._pending_statustexts) <= 16
    assert adapter.statustext_incomplete_dropped >= 4

    # Expired partials drop on subsequent chunk arrival rather than corrupting a new chunk.
    dropped_before = adapter.statustext_incomplete_dropped
    transport.inbox.append(
        bridge.encode_statustext(seq=seq_cursor, severity=6, text=b"tail", id=119, chunk_seq=1)
    )
    assert adapter.poll(now=30.0) == 1
    assert adapter.statustext_incomplete_dropped > dropped_before
    # The old chunk 0 of id=119 expired, so chunk 1 alone did NOT emit a corrupt combined message!
    assert adapter.last_reassembled_status_text().chunk_id == 0


def test_wire_seq_gap_separates_unknown_msgids_from_rf_loss() -> None:
    unknown_raw = _unknown_v2_frame(111, seq=1, sysid=1, compid=1)
    with pytest.raises(bridge.UnknownMessageError) as exc_info:
        bridge.decode_frame(unknown_raw)
    exc = exc_info.value
    assert exc.msgid == 111
    assert exc.sysid == 1
    assert exc.compid == 1
    assert exc.seq == 1
    assert exc.signed is False
    with pytest.raises(AttributeError):
        exc.msgid = 0  # type: ignore[misc]

    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=Clock(10.0), heartbeat_interval_s=None, accept_system_id=1, accept_component_id=1
    )
    transport.inbox.extend(
        [
            bridge.encode_heartbeat(seq=0, sysid=1, compid=1),
            _unknown_v2_frame(111, seq=1, sysid=1, compid=1),
            _unknown_v2_frame(129, seq=2, sysid=1, compid=1),
            bridge.encode_heartbeat(seq=3, sysid=1, compid=1),
            _unknown_v2_frame(111, seq=4, sysid=1, compid=1),
            _unknown_v2_frame(129, seq=5, sysid=1, compid=1),
            bridge.encode_heartbeat(seq=6, sysid=1, compid=1),
            # Filtered component unknown frame must NOT affect wire-seq tracking.
            _unknown_v2_frame(111, seq=99, sysid=1, compid=2),
        ]
    )
    assert adapter.poll(now=10.0) == 3
    assert adapter.seq_gap_events == 2
    assert adapter.seq_gap_frames == 4
    assert adapter.wire_seq_gap_events == 0
    assert adapter.wire_seq_gap_frames == 0
    assert adapter.wire_frames_duplicate == 0
    assert adapter.wire_frames_dropped_stale == 0
    assert adapter.wire_frames_seq_restarts == 0

    # Real RF drop of seq=7 -> deliver seq=8.
    transport.inbox.append(bridge.encode_heartbeat(seq=8, sysid=1, compid=1))
    assert adapter.poll(now=10.5) == 1
    assert adapter.wire_seq_gap_events == 1
    assert adapter.wire_seq_gap_frames == 1

    # Duplicate unknown seq=8 and stale+restart on unknown frames.
    transport.inbox.extend(
        [
            _unknown_v2_frame(111, seq=8, sysid=1, compid=1),
            _unknown_v2_frame(111, seq=5, sysid=1, compid=1),
            _unknown_v2_frame(111, seq=6, sysid=1, compid=1),
        ]
    )
    assert adapter.poll(now=11.0) == 0
    assert adapter.wire_frames_duplicate == 1
    assert adapter.wire_frames_dropped_stale == 1
    assert adapter.wire_frames_seq_restarts == 1


def test_wire_seq_ignores_unsigned_unknown_when_signing_active() -> None:
    key = bytes(range(1, 33))
    tx_sign = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=1_000_000)
    rx_sign = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=1_000_000, allow_unsigned=True)

    unsigned_unknown = _unknown_v2_frame(111, seq=11, sysid=1, compid=1, signing=None)
    with pytest.raises(bridge.UnknownMessageError) as u_exc:
        bridge.decode_frame(unsigned_unknown, signing=rx_sign, commit_signature=False)
    assert u_exc.value.signed is False
    assert u_exc.value.seq == 11

    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=Clock(10.0), heartbeat_interval_s=None, signing=rx_sign
    )

    # Signed HB (seq=10), then UNSIGNED unknown (seq=11), then signed HB (seq=12).
    hb10 = bridge.encode_heartbeat(seq=10, sysid=1, compid=1, signing=tx_sign)
    hb12 = bridge.encode_heartbeat(seq=12, sysid=1, compid=1, signing=tx_sign)
    transport.inbox.extend([hb10, unsigned_unknown, hb12])
    assert adapter.poll(now=10.0) == 2
    assert adapter.wire_seq_gap_events == 1
    assert adapter.wire_seq_gap_frames == 1

    # Bad-MAC signed unknown (seq=13) raises SignatureError and does NOT advance wire seq.
    signed_unk13 = _unknown_v2_frame(111, seq=13, sysid=1, compid=1, signing=tx_sign)
    tampered_unk13 = signed_unk13[:-1] + bytes((signed_unk13[-1] ^ 0xFF,))
    transport.inbox.append(tampered_unk13)
    assert adapter.poll(now=10.1) == 0
    assert adapter.signature_error_count == 1

    # Validly signed unknown (seq=13) DOES advance _wire_last_seqs -> zero gap at signed HB (seq=14).
    hb14 = bridge.encode_heartbeat(seq=14, sysid=1, compid=1, signing=tx_sign)
    transport.inbox.extend([signed_unk13, hb14])
    assert adapter.poll(now=10.2) == 1
    assert adapter.wire_seq_gap_events == 1
    assert adapter.wire_seq_gap_frames == 1


def test_wave6_harness_impaired_escalation_params_selective_drop_and_ingestor() -> None:
    harness = load_harness()
    args = harness.parse_args(["--scenario", "impaired_escalation", "--report", "/tmp/imp.json"])
    assert args.scenario == "impaired_escalation"
    report = harness.new_report(args)
    assert report.scenario == "impaired_escalation"

    lines = harness.param_lines("impaired_escalation")
    assert len([ln.split()[0] for ln in lines]) == len(set(ln.split()[0] for ln in lines))
    for req in ("ARMING_CHECK 1", "FENCE_ENABLE 1", "FS_EKF_ACTION 1", "SR1_EXT_STAT 2"):
        assert req in lines
    assert harness.impaired_escalation_param_mismatches(dict(harness.impaired_escalation_expected())) == []
    bad = dict(harness.impaired_escalation_expected())
    bad["FS_EKF_ACTION"] = 0.0
    assert any(m.startswith("FS_EKF_ACTION=") for m in harness.impaired_escalation_param_mismatches(bad))

    # SelectiveDropTransport drops exactly configured signed outbound COMMAND_LONG and inbound COMMAND_ACK.
    key = bytes(range(1, 33))
    tx_sig = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=1_000_000)
    rx_sig = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=1_000_000)
    inner = FakeTransport()
    sel = harness.SelectiveDropTransport(inner)
    sel.set_signing(tx_sig.derive_link(99, initial_timestamp=0))
    sel.set_drop_outbound_command(bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, 2)
    with pytest.raises(ValueError, match="command"):
        sel.set_drop_outbound_command(-1, 1)
    with pytest.raises(ValueError, match="count"):
        sel.set_drop_outbound_command(20, -1)
    with pytest.raises(ValueError, match="command"):
        sel.set_drop_inbound_ack(70000)

    # Non-matching outbound command and heartbeat pass through; first 2 RTL attempts drop; 3rd passes.
    sel.send(bridge.encode_heartbeat(seq=0, signing=tx_sig))
    sel.send(bridge.encode_command_long(seq=1, command=bridge.MAV_CMD_NAV_LAND, confirmation=0, signing=tx_sig))
    sel.send(bridge.encode_command_long(seq=2, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, confirmation=0, signing=tx_sig))
    sel.send(bridge.encode_command_long(seq=3, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, confirmation=1, signing=tx_sig))
    sel.send(bridge.encode_command_long(seq=4, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, confirmation=2, signing=tx_sig))
    assert sel.dropped_outbound_confirmations == [0, 1]
    assert len(inner.sent) == 3

    # Inbound COMMAND_ACK(LAND) drops while other ACKs and heartbeats pass through.
    sel.set_drop_inbound_ack(bridge.MAV_CMD_NAV_LAND)
    inner.inbox.extend(
        [
            bridge.encode_heartbeat(seq=10, signing=rx_sig),
            bridge.encode_command_ack(seq=11, command=bridge.MAV_CMD_NAV_LAND, result=0, signing=rx_sig),
            bridge.encode_command_ack(seq=12, command=bridge.MAV_CMD_NAV_RETURN_TO_LAUNCH, result=0, signing=rx_sig),
        ]
    )
    polled = sel.poll()
    assert len(polled) == 2
    assert sel.dropped_inbound_acks == 1

    # Ingestor ignores non-autopilot compid=190 and latches RTL/recover/LAND/disarm transitions.
    obs = harness.ImpairedEscalationObservation()
    harness._ingest_impaired_escalation_messages(
        obs,
        [heartbeat_message(harness, compid=190, armed=True, status=4, mode=6)],
        target_system=1,
        guided_custom_mode=4,
        rtl_custom_mode=6,
        land_custom_mode=9,
        phase="rtl",
        t0=time.monotonic() - 1.0,
    )
    assert obs.rtl_mode_gcs is False
    harness._ingest_impaired_escalation_messages(
        obs,
        [heartbeat_message(harness, compid=1, armed=True, status=4, mode=6)],
        target_system=1,
        guided_custom_mode=4,
        rtl_custom_mode=6,
        land_custom_mode=9,
        phase="rtl",
        t0=time.monotonic() - 1.2,
    )
    assert obs.rtl_mode_gcs is True and obs.rtl_response_s is not None
    harness._ingest_impaired_escalation_messages(
        obs,
        [heartbeat_message(harness, compid=1, armed=True, status=4, mode=4)],
        target_system=1,
        guided_custom_mode=4,
        rtl_custom_mode=6,
        land_custom_mode=9,
        phase="recover",
    )
    assert obs.guided_restored_gcs is True
    harness._ingest_impaired_escalation_messages(
        obs,
        [
            heartbeat_message(harness, compid=1, armed=True, status=4, mode=9),
            statustext_message("SIM Hit ground at 0.50 m/s", compid=1),
            statustext_message("Disarming motors", compid=1),
            heartbeat_message(harness, compid=1, armed=False, status=3, mode=9),
        ],
        target_system=1,
        guided_custom_mode=4,
        rtl_custom_mode=6,
        land_custom_mode=9,
        phase="land",
        t0=time.monotonic() - 10.0,
    )
    assert obs.land_mode_gcs is True and obs.sim_hit_ground_seen is True
    assert obs.disarm_statustext_gcs is True and obs.gcs_disarmed is True


def passing_impaired_escalation_observation(harness):
    return harness.ImpairedEscalationObservation(
        signed_stream_verified=25,
        interval_ack_accepted=True,
        ground_landed_state_ok=True,
        valid_arm_result=0,
        valid_armed=True,
        in_air_landed_state_ok=True,
        adapter_sys_status_seen=True,
        follow_motion_m=2.5,
        follow_no_clamp_or_kill=True,
        wire_seq_gap_events_clean=0,
        wire_seq_gap_frames_clean=0,
        legacy_seq_gap_events_clean=40,
        legacy_seq_gap_frames_clean=60,
        unknown_msgid_delta_clean=60,
        statustext_utf8_reassembled_ok=True,
        statustext_utf8_chunk_count=3,
        escalation_order=["tracking", "dead_reckoning", "hold", "return_home_requested"],
        rtl_dropped_confirmations=[0, 1],
        rtl_stayed_guided_during_drops=True,
        rtl_supervisor_confirmed=True,
        rtl_supervisor_attempts=3,
        rtl_supervisor_exhausted=False,
        rtl_supervisor_last_ack_result=0,
        rtl_pending_confirmation=2,
        rtl_pending_attempts=3,
        rtl_pending_ack_accepted=True,
        rtl_command_long_count=3,
        rtl_mode_gcs=True,
        rtl_mode_adapter=True,
        rtl_response_s=1.2,
        rtl_non_guided_suppressed=True,
        rtl_post_dropout_setpoints_count=12,
        rtl_post_dropout_nonzero_setpoints=0,
        guided_recovery_ack_accepted=True,
        guided_restored_gcs=True,
        guided_restored_adapter=True,
        supervisor_reset_clean=True,
        sim_gps_disable_set=True,
        gps_loss_detected_s=0.6,
        gps_fix_type_after_loss=1,
        land_dropped_ack_count=1,
        land_adapter_ack_is_none=True,
        wire_seq_gap_events_post_ack_drop=1,
        land_supervisor_confirmed=True,
        land_supervisor_attempts=1,
        land_supervisor_exhausted=False,
        land_supervisor_last_ack_result=None,
        land_command_long_count=1,
        land_mode_gcs=True,
        land_mode_stays_land=True,
        land_mode_exited=False,
        land_mode_adapter=True,
        land_mode_response_s=1.1,
        ekf_failsafe_seen=False,
        land_post_loss_setpoints_count=25,
        land_post_loss_nonzero_setpoints=0,
        land_non_guided_suppressed=True,
        statustext_incomplete_dropped=0,
        no_fence_breach=True,
        altitude_before_land_m=4.9,
        min_global_rel_alt_m=0.0,
        final_global_rel_alt_m=0.01,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground_seen=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter_reassembled=True,
        gcs_disarmed=True,
        gcs_rearmed_after_disarm=False,
        adapter_disarmed=True,
        disarm_time_s=14.2,
        signed_frames_verified_final=300,
        signed_frames_sent_final=80,
        signature_errors_transition=5,
        signature_errors_delta=0,
        adapter_framing_errors_startup=3,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=1200,
        adapter_decode_counter_consistent=True,
    )


def test_wave6_harness_impaired_escalation_evaluation_passes_complete_observation(tmp_path: Path) -> None:
    harness = load_harness()
    report = harness.Report()
    report.scenario = "impaired_escalation"
    report.report_path = tmp_path / "impaired-esc-report.json"
    assert (
        harness.evaluate_impaired_escalation_observation(
            report, passing_impaired_escalation_observation(harness)
        )
        is True
    )
    assert all(report.checks.values())
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True and payload["scenario"] == "impaired_escalation"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("interval_ack_accepted", False, "imp_esc_interval_ack_accepted"),
        ("ground_landed_state_ok", False, "imp_esc_ground_landed_state"),
        ("valid_arm_result", 4, "imp_esc_checked_arm_accepted"),
        ("in_air_landed_state_ok", False, "imp_esc_in_air_landed_state"),
        ("adapter_sys_status_seen", False, "imp_esc_adapter_sys_status_received"),
        ("follow_motion_m", 1.2, "imp_esc_follow_motion_2m"),
        ("follow_no_clamp_or_kill", False, "imp_esc_follow_no_clamp_or_kill"),
        ("wire_seq_gap_events_clean", 1, "imp_esc_wire_seq_zero_gap_under_clean_link"),
        ("wire_seq_gap_frames_clean", 1, "imp_esc_wire_seq_zero_gap_under_clean_link"),
        ("legacy_seq_gap_events_clean", 0, "imp_esc_wire_seq_zero_gap_under_clean_link"),
        ("statustext_utf8_reassembled_ok", False, "imp_esc_statustext_utf8_multichunk_reassembled"),
        ("statustext_utf8_chunk_count", 2, "imp_esc_statustext_utf8_multichunk_reassembled"),
        ("statustext_incomplete_dropped", 1, "imp_esc_statustext_utf8_multichunk_reassembled"),
        ("escalation_order", ["tracking", "hold"], "imp_esc_dropout_escalation_order_valid"),
        ("rtl_dropped_confirmations", [0], "imp_esc_rtl_first_two_attempts_dropped"),
        ("rtl_stayed_guided_during_drops", False, "imp_esc_rtl_first_two_attempts_dropped"),
        ("rtl_supervisor_confirmed", False, "imp_esc_rtl_retry_confirmed_at_confirmation_2"),
        ("rtl_supervisor_attempts", 2, "imp_esc_rtl_retry_confirmed_at_confirmation_2"),
        ("rtl_pending_confirmation", 1, "imp_esc_rtl_retry_confirmed_at_confirmation_2"),
        ("rtl_command_long_count", 4, "imp_esc_rtl_no_extra_commands_after_confirm"),
        ("rtl_mode_gcs", False, "imp_esc_rtl_mode_entered"),
        ("rtl_response_s", 0.2, "imp_esc_rtl_mode_entered"),
        ("rtl_post_dropout_setpoints_count", 0, "imp_esc_rtl_non_guided_and_zero_setpoints"),
        ("rtl_post_dropout_nonzero_setpoints", 1, "imp_esc_rtl_non_guided_and_zero_setpoints"),
        ("guided_recovery_ack_accepted", False, "imp_esc_guided_recovery_and_reset"),
        ("supervisor_reset_clean", False, "imp_esc_guided_recovery_and_reset"),
        ("sim_gps_disable_set", False, "imp_esc_sim_gps_disable_set"),
        ("gps_fix_type_after_loss", 3, "imp_esc_gps_loss_detected"),
        ("land_dropped_ack_count", 0, "imp_esc_land_ack_dropped_in_transport"),
        ("land_adapter_ack_is_none", False, "imp_esc_land_ack_dropped_in_transport"),
        ("wire_seq_gap_events_post_ack_drop", 0, "imp_esc_land_ack_dropped_in_transport"),
        ("land_supervisor_confirmed", False, "imp_esc_land_confirmed_via_mode_transition"),
        ("land_supervisor_attempts", 4, "imp_esc_land_confirmed_via_mode_transition"),
        ("land_supervisor_last_ack_result", 0, "imp_esc_land_confirmed_via_mode_transition"),
        ("land_command_long_count", 2, "imp_esc_land_confirmed_via_mode_transition"),
        ("ekf_failsafe_seen", True, "imp_esc_land_mode_before_ekf"),
        ("land_mode_exited", True, "imp_esc_land_mode_before_ekf"),
        ("land_post_loss_setpoints_count", 0, "imp_esc_land_post_loss_setpoints_zero"),
        ("land_post_loss_nonzero_setpoints", 1, "imp_esc_land_post_loss_setpoints_zero"),
        ("no_fence_breach", False, "imp_esc_no_fence_breach"),
        ("altitude_before_land_m", 3.5, "imp_esc_altitude_before_land_4m"),
        ("final_global_rel_alt_m", 0.5, "imp_esc_descended_to_touchdown"),
        ("ext_state_landing_seen", False, "imp_esc_ext_state_landing_seen"),
        ("ext_state_on_ground_final", False, "imp_esc_ext_state_on_ground_final"),
        ("sim_hit_ground_seen", False, "imp_esc_sim_hit_ground"),
        ("disarm_statustext_gcs", False, "imp_esc_disarm_statustext_gcs"),
        ("disarm_statustext_adapter_reassembled", False, "imp_esc_disarm_statustext_adapter_reassembled"),
        ("gcs_rearmed_after_disarm", True, "imp_esc_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "imp_esc_adapter_auto_disarmed"),
        ("disarm_time_s", 50.0, "imp_esc_auto_disarm_time"),
        ("signature_errors_delta", 1, "imp_esc_signed_traffic_and_errors_clean"),
        ("adapter_framing_errors_delta", 1, "imp_esc_adapter_framing_errors_zero"),
        ("adapter_decode_counter_consistent", False, "imp_esc_adapter_unknown_msgid_split"),
    ],
)
def test_wave6_harness_impaired_escalation_evaluation_fails_closed(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_impaired_escalation_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    harness.evaluate_impaired_escalation_observation(report, obs)
    assert report.checks[check] is False


# ---------------------------------------------------------------------------
# Wave 7: Multi-Version ArduPilot SITL Parity (Copter-4.6.3 & Copter-4.5.7)
# ---------------------------------------------------------------------------


def test_wave7_sitl_profiles_registry_and_legacy_constants() -> None:
    harness = load_harness()
    assert harness.DEFAULT_PROFILE == "copter-4.6.3"
    assert set(harness.SITL_PROFILES) == {"copter-4.6.3", "copter-4.5.7"}

    p46 = harness.SITL_PROFILES["copter-4.6.3"]
    assert p46.name == "copter-4.6.3"
    assert p46.tag == "Copter-4.6.3"
    assert p46.commit == "92b0cd788ec29406f26c6f9c31d5ceedbd1cc538"
    assert p46.sha256 == "373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f"
    assert p46.default_root == "/tmp/ardupilot-sitl"

    # Legacy module-level constants remain bound to default Copter-4.6.3 pin.
    assert harness.PINNED_TAG == p46.tag
    assert harness.PINNED_COMMIT == p46.commit
    assert harness.PINNED_SHA256 == p46.sha256
    assert harness.DEFAULT_ROOT == p46.default_root

    p45 = harness.SITL_PROFILES["copter-4.5.7"]
    assert p45.name == "copter-4.5.7"
    assert p45.tag == "Copter-4.5.7"
    assert p45.commit == "2a3dc4b7bf2507120f7378a7b2fde73185e0c325"
    assert p45.sha256 == "22ebd264c5e1f565f4d7d88699be85c060e70248f21baf4c570d01ec46187b4a"
    assert p45.default_root == "/tmp/ardupilot-sitl-45"
    assert p45.sha256 != p46.sha256

    # setup_sitl_live.sh pins stay in sync with harness SITL_PROFILES.
    setup_text = (
        Path(__file__).resolve().parents[1] / "tools" / "setup_sitl_live.sh"
    ).read_text(encoding="utf-8")
    for profile in harness.SITL_PROFILES.values():
        assert f'TAG="{profile.tag}"' in setup_text
        assert f'COMMIT="{profile.commit}"' in setup_text
        assert f'SHA256="{profile.sha256}"' in setup_text
        assert f'DEFAULT_ROOT="{profile.default_root}"' in setup_text


def test_wave7_resolve_profile_and_parse_args_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = load_harness()
    monkeypatch.delenv("FOLLOW_ME_SITL_PROFILE", raising=False)

    # Default profile when neither flag nor env is set.
    assert harness.resolve_profile().name == "copter-4.6.3"
    args_default = harness.parse_args([])
    assert args_default.profile == "copter-4.6.3"

    # Env var selects copter-4.5.7 when CLI flag is omitted.
    monkeypatch.setenv("FOLLOW_ME_SITL_PROFILE", "copter-4.5.7")
    assert harness.resolve_profile().name == "copter-4.5.7"
    assert harness.parse_args([]).profile == "copter-4.5.7"

    # Explicit CLI --profile overrides FOLLOW_ME_SITL_PROFILE.
    assert harness.resolve_profile("copter-4.6.3").name == "copter-4.6.3"
    assert harness.parse_args(["--profile", "copter-4.6.3"]).profile == "copter-4.6.3"

    # Empty env var falls back to default, while explicit empty CLI arg fails closed.
    monkeypatch.setenv("FOLLOW_ME_SITL_PROFILE", "")
    assert harness.resolve_profile().name == "copter-4.6.3"
    assert harness.parse_args([]).profile == "copter-4.6.3"
    with pytest.raises(ValueError, match="unknown SITL profile"):
        harness.resolve_profile("")
    with pytest.raises(SystemExit) as exc_empty:
        harness.parse_args(["--profile", ""])
    assert exc_empty.value.code == 2

    # Invalid env var fails closed when no CLI override is provided, but CLI override wins.
    monkeypatch.setenv("FOLLOW_ME_SITL_PROFILE", "copter-9.9.9")
    with pytest.raises(ValueError, match="unknown SITL profile"):
        harness.resolve_profile()
    with pytest.raises(SystemExit) as exc_env:
        harness.parse_args([])
    assert exc_env.value.code == 2
    assert harness.parse_args(["--profile", "copter-4.5.7"]).profile == "copter-4.5.7"

    # Unknown CLI profile fails closed with exit code 2.
    monkeypatch.delenv("FOLLOW_ME_SITL_PROFILE", raising=False)
    with pytest.raises(SystemExit) as exc_cli:
        harness.parse_args(["--profile", "px4-1.15"])
    assert exc_cli.value.code == 2


def test_wave7_resolve_sitl_paths_and_report_records_profile(tmp_path: Path) -> None:
    harness = load_harness()
    p46 = harness.SITL_PROFILES["copter-4.6.3"]
    p45 = harness.SITL_PROFILES["copter-4.5.7"]

    root46, venv46, ap46, bin46 = harness.resolve_sitl_paths(p46, env={})
    assert root46 == Path("/tmp/ardupilot-sitl")
    assert venv46 == Path("/tmp/sitl-venv")
    assert ap46 == Path("/tmp/ardupilot-sitl/ardupilot")
    assert bin46 == Path("/tmp/ardupilot-sitl/ardupilot/build/sitl/bin/arducopter")

    root45, venv45, ap45, bin45 = harness.resolve_sitl_paths(p45, env={})
    assert root45 == Path("/tmp/ardupilot-sitl-45")
    assert venv45 == Path("/tmp/sitl-venv")
    assert ap45 == Path("/tmp/ardupilot-sitl-45/ardupilot")
    assert bin45 == Path("/tmp/ardupilot-sitl-45/ardupilot/build/sitl/bin/arducopter")

    # Backward-compatible overrides via FOLLOW_ME_SITL_ROOT and ARDUPILOT_ROOT.
    custom_root = str(tmp_path / "custom-root")
    custom_ap = str(tmp_path / "custom-ap")
    root_ov, _, ap_ov, bin_ov = harness.resolve_sitl_paths(
        p45,
        env={"FOLLOW_ME_SITL_ROOT": custom_root},
    )
    assert root_ov == Path(custom_root)
    assert ap_ov == Path(custom_root) / "ardupilot"
    assert bin_ov == Path(custom_root) / "ardupilot/build/sitl/bin/arducopter"

    _, _, ap_ov2, bin_ov2 = harness.resolve_sitl_paths(
        p45,
        env={"FOLLOW_ME_SITL_ROOT": custom_root, "ARDUPILOT_ROOT": custom_ap},
    )
    assert ap_ov2 == Path(custom_ap)
    assert bin_ov2 == Path(custom_ap) / "build/sitl/bin/arducopter"

    # Report payload records profile alongside scenario.
    out_report = tmp_path / "wave7-report.json"
    args = harness.parse_args(
        ["--profile", "copter-4.5.7", "--scenario", "polygon", "--report", str(out_report)]
    )
    report = harness.new_report(args)
    assert report.profile == "copter-4.5.7"
    assert report.scenario == "polygon"
    report.check("dummy", True)
    report.write()
    payload = json.loads(out_report.read_text(encoding="utf-8"))
    assert payload["profile"] == "copter-4.5.7"
    assert payload["scenario"] == "polygon"
    assert payload["pass"] is True


def test_wave7_preflight_pin_verification_fails_closed_on_profile_mismatch() -> None:
    harness = load_harness()
    p46 = harness.SITL_PROFILES["copter-4.6.3"]
    p45 = harness.SITL_PROFILES["copter-4.5.7"]

    # Matching profile pins pass cleanly with zero non_fatal warnings.
    for profile in (p46, p45):
        report = harness.Report()
        harness.verify_profile_pins(
            report,
            profile,
            head=profile.commit,
            tag=profile.tag,
            digest=profile.sha256,
            allow_other=False,
        )
        assert report.checks["preflight_source_pin"] is True
        assert report.checks["preflight_binary_hash_match"] is True
        assert report.non_fatal == set()
        assert report.preflight["profile"] == profile.name
        assert report.preflight["source_commit_expected"] == profile.commit
        assert report.preflight["source_tag_expected"] == profile.tag
        assert report.preflight["binary_sha256_expected"] == profile.sha256

    # Cross-profile source mismatch (4.6.3 checkout against 4.5.7 profile) fails closed.
    report_src_bad = harness.Report()
    with pytest.raises(harness.HarnessFailure, match="preflight_source_pin_fatal"):
        harness.verify_profile_pins(
            report_src_bad,
            p45,
            head=p46.commit,
            tag=p46.tag,
            digest=p45.sha256,
            allow_other=False,
        )
    assert report_src_bad.checks["preflight_source_pin"] is False
    assert report_src_bad.checks["preflight_source_pin_fatal"] is False

    # Commit-match + tag-mismatch fails closed (exact tag pin is required alongside commit).
    report_tag_bad = harness.Report()
    with pytest.raises(harness.HarnessFailure, match="preflight_source_pin_fatal"):
        harness.verify_profile_pins(
            report_tag_bad,
            p45,
            head=p45.commit,
            tag=p46.tag,
            digest=p45.sha256,
            allow_other=False,
        )
    assert report_tag_bad.checks["preflight_source_pin"] is False
    assert report_tag_bad.checks["preflight_source_pin_fatal"] is False

    # Cross-profile binary digest mismatch fails closed even when source matches.
    report_bin_bad = harness.Report()
    with pytest.raises(harness.HarnessFailure, match="preflight_binary_hash_fatal"):
        harness.verify_profile_pins(
            report_bin_bad,
            p45,
            head=p45.commit,
            tag=p45.tag,
            digest=p46.sha256,
            allow_other=False,
        )
    assert report_bin_bad.checks["preflight_source_pin"] is True
    assert report_bin_bad.checks["preflight_binary_hash_match"] is False
    assert report_bin_bad.checks["preflight_binary_hash_fatal"] is False

    # allow_other downgrades mismatches to non_fatal warnings without raising.
    report_allow = harness.Report()
    harness.verify_profile_pins(
        report_allow,
        p45,
        head=p46.commit,
        tag=p46.tag,
        digest=p46.sha256,
        allow_other=True,
    )
    assert report_allow.checks["preflight_source_pin"] is False
    assert report_allow.checks["preflight_binary_hash_match"] is False
    assert report_allow.non_fatal == {"preflight_source_pin", "preflight_binary_hash_match"}


def test_wave7_setup_sitl_live_sh_profile_cli_validation(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[1] / "tools" / "setup_sitl_live.sh"
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "FOLLOW_ME_SITL_ROOT": str(tmp_path / "missing-root"),
        "FOLLOW_ME_SITL_VENV": str(tmp_path / "missing-venv"),
    }

    # Unknown --profile exits 2 cleanly.
    res_unknown = subprocess.run(
        ["bash", str(script), "--check", "--profile", "copter-9.9.9"],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_unknown.returncode == 2
    assert "unknown profile" in res_unknown.stderr.lower()

    # Unknown FOLLOW_ME_SITL_PROFILE exits 2 cleanly.
    res_env_unknown = subprocess.run(
        ["bash", str(script), "--check"],
        env={**base_env, "FOLLOW_ME_SITL_PROFILE": "px4-1.15"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_env_unknown.returncode == 2
    assert "unknown profile" in res_env_unknown.stderr.lower()

    # Missing, empty, or flag-like values after --profile exit 2 cleanly
    # (never swallowing a subsequent --check flag).
    for bad_argv in (
        ["--check", "--profile"],
        ["--check", "--profile="],
        ["--profile", "--check"],
        ["--profile", "--check", "--profile", "copter-4.5.7"],
    ):
        res_bad = subprocess.run(
            ["bash", str(script), *bad_argv],
            env=base_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_bad.returncode == 2, (bad_argv, res_bad.returncode, res_bad.stderr)
        assert "non-empty profile name" in res_bad.stderr.lower()

    # Empty FOLLOW_ME_SITL_PROFILE falls back cleanly to default profile (copter-4.6.3),
    # failing at missing source clone (exit 1) rather than CLI error (exit 2).
    res_empty_env = subprocess.run(
        ["bash", str(script), "--check"],
        env={**base_env, "FOLLOW_ME_SITL_PROFILE": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_empty_env.returncode == 1
    assert "missing source clone" in res_empty_env.stderr.lower()

    # Valid --profile copter-4.5.7 and --profile=copter-4.5.7 pass CLI validation and
    # fail at missing clone (exit 1), even when env has an invalid profile (CLI overrides).
    for argv in (
        ["--check", "--profile", "copter-4.5.7"],
        ["--check", "--profile=copter-4.5.7"],
        ["--check", "--profile", "copter-4.6.3"],
    ):
        res_valid = subprocess.run(
            ["bash", str(script), *argv],
            env={**base_env, "FOLLOW_ME_SITL_PROFILE": "bogus"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_valid.returncode == 1
        assert "missing source clone" in res_valid.stderr.lower()

    # Cross-profile mismatch with a fake git clone + fake venv + fake binary:
    # strict --check fails closed (exit 1), --allow-other warns and exits 0.
    fake_root = tmp_path / "fake-sitl"
    fake_src = fake_root / "ardupilot"
    fake_bin = fake_src / "build" / "sitl" / "bin" / "arducopter"
    fake_bin.parent.mkdir(parents=True)
    fake_bin.write_bytes(b"#!/bin/sh\nexit 0\n")
    fake_bin.chmod(0o755)
    subprocess.run(["git", "init", "-q", str(fake_src)], check=True)
    subprocess.run(["git", "-C", str(fake_src), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(fake_src), "config", "user.name", "Test"], check=True)
    (fake_src / "README").write_text("fake\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(fake_src), "add", "README"], check=True)
    subprocess.run(["git", "-C", str(fake_src), "commit", "-q", "-m", "init"], check=True)

    fake_venv = tmp_path / "fake-venv"
    fake_py = fake_venv / "bin" / "python"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_py.chmod(0o755)

    mismatch_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "FOLLOW_ME_SITL_ROOT": str(fake_root),
        "FOLLOW_ME_SITL_VENV": str(fake_venv),
    }
    for prof in ("copter-4.6.3", "copter-4.5.7"):
        res_strict = subprocess.run(
            ["bash", str(script), "--check", "--profile", prof],
            env=mismatch_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_strict.returncode == 1
        assert "differs" in res_strict.stderr or "!=" in res_strict.stderr

        res_allow = subprocess.run(
            ["bash", str(script), "--check", "--allow-other", "--profile", prof],
            env=mismatch_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_allow.returncode == 0
        assert "2 warning(s)" in res_allow.stdout
        assert f"({prof})" in res_allow.stdout


def test_wave7_live_wrapper_child_env_respects_profile_default_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_path = Path(__file__).resolve().parents[1] / "tests" / "test_sitl_bridge_live.py"
    spec = importlib.util.spec_from_file_location("test_sitl_bridge_live_wave7_probe", live_path)
    assert spec is not None and spec.loader is not None
    live_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live_mod)

    monkeypatch.delenv("FOLLOW_ME_SITL_ROOT", raising=False)
    monkeypatch.delenv("FOLLOW_ME_SITL_PROFILE", raising=False)
    env_default = live_mod._child_env()
    assert env_default.get("FOLLOW_ME_SITL_ROOT") in (None, "/tmp/ardupilot-sitl")

    monkeypatch.setenv("FOLLOW_ME_SITL_PROFILE", "copter-4.5.7")
    env_45 = live_mod._child_env()
    assert env_45["FOLLOW_ME_SITL_PROFILE"] == "copter-4.5.7"
    assert env_45.get("FOLLOW_ME_SITL_ROOT") != "/tmp/ardupilot-sitl"

    monkeypatch.setenv("FOLLOW_ME_SITL_ROOT", "/tmp/custom-sitl-root")
    env_override = live_mod._child_env()
    assert env_override["FOLLOW_ME_SITL_ROOT"] == "/tmp/custom-sitl-root"


def test_wave7_profile_fence_statustext_capabilities() -> None:
    harness = load_harness()
    p46 = harness.SITL_PROFILES["copter-4.6.3"]
    p45 = harness.SITL_PROFILES["copter-4.5.7"]
    assert p46.fence_breach_type_in_statustext is True
    assert p46.fence_clear_statustext is True
    assert p45.fence_breach_type_in_statustext is False
    assert p45.fence_clear_statustext is False


def test_wave7_altitude_evaluator_46_strict_vs_45_generic_statustext() -> None:
    harness = load_harness()
    obs = copy.copy(passing_altitude_fence_observation(harness))
    obs.statustexts = ["Fence Breached"]

    # Default / Copter-4.6.3 remains strict on type-specific "max alt" wording.
    rep46 = harness.Report()
    assert harness.evaluate_altitude_fence_observation(rep46, obs, 12.0) is False
    assert rep46.checks["altitude_fence_statustext_maxalt"] is False

    # Copter-4.5.7 accepts generic "Fence Breached" only when FENCE_STATUS breach_type == MAXALT.
    rep45 = harness.Report()
    assert (
        harness.evaluate_altitude_fence_observation(
            rep45, obs, 12.0, fence_breach_type_in_statustext=False
        )
        is True
    )
    assert rep45.checks["altitude_fence_statustext_maxalt"] is True

    # Fail closed on Copter-4.5.7 if no breach STATUSTEXT or wrong FENCE_STATUS breach_type.
    obs_no_text = copy.copy(obs)
    obs_no_text.statustexts = []
    rep_no_text = harness.Report()
    assert (
        harness.evaluate_altitude_fence_observation(
            rep_no_text, obs_no_text, 12.0, fence_breach_type_in_statustext=False
        )
        is False
    )
    assert rep_no_text.checks["altitude_fence_statustext_maxalt"] is False

    obs_wrong_type = copy.copy(obs)
    obs_wrong_type.breach_type = harness.FENCE_BREACH_BOUNDARY
    rep_wrong_type = harness.Report()
    assert (
        harness.evaluate_altitude_fence_observation(
            rep_wrong_type, obs_wrong_type, 12.0, fence_breach_type_in_statustext=False
        )
        is False
    )
    assert rep_wrong_type.checks["altitude_fence_statustext_maxalt"] is False


def test_wave7_polygon_and_exclusion_evaluators_46_strict_vs_45_fence_semantics() -> None:
    harness = load_harness()

    # Polygon: Copter-4.5.7 emits "Fence Breached" without "Fence breach cleared".
    poly = copy.copy(passing_polygon_observation(harness))
    poly.statustexts = ["Arming motors", "Fence Breached"]

    rep_poly_46 = harness.Report()
    assert harness.evaluate_polygon_fence_observation(rep_poly_46, poly) is False
    assert rep_poly_46.checks["polygon_statustext_breach"] is False
    assert rep_poly_46.checks["polygon_statustext_cleared"] is False

    rep_poly_45 = harness.Report()
    assert (
        harness.evaluate_polygon_fence_observation(
            rep_poly_45,
            poly,
            fence_breach_type_in_statustext=False,
            fence_clear_statustext=False,
        )
        is True
    )
    assert rep_poly_45.checks["polygon_statustext_breach"] is True
    assert rep_poly_45.checks["polygon_statustext_cleared"] is True

    # Polygon fail-closed on 4.5.7 if structured breach clear or final geometry is false.
    poly_unclear = copy.copy(poly)
    poly_unclear.adapter_breach_cleared = False
    rep_poly_unclear = harness.Report()
    assert (
        harness.evaluate_polygon_fence_observation(
            rep_poly_unclear,
            poly_unclear,
            fence_breach_type_in_statustext=False,
            fence_clear_statustext=False,
        )
        is False
    )
    assert rep_poly_unclear.checks["polygon_statustext_cleared"] is False

    # Exclusion: Copter-4.5.7 emits "Fence Breached" on both GCS & serial1 adapter, no clear text.
    excl = copy.copy(passing_exclusion_observation(harness))
    excl.statustexts = ["Arming motors", "Fence Breached"]
    excl.adapter_statustexts = ["Arming motors", "Fence Breached"]

    rep_excl_46 = harness.Report()
    assert harness.evaluate_exclusion_fence_observation(rep_excl_46, excl) is False
    assert rep_excl_46.checks["exclusion_statustext_breach"] is False
    assert rep_excl_46.checks["exclusion_adapter_statustext_breach"] is False
    assert rep_excl_46.checks["exclusion_statustext_cleared"] is False
    assert rep_excl_46.checks["exclusion_adapter_statustext_cleared"] is False

    rep_excl_45 = harness.Report()
    assert (
        harness.evaluate_exclusion_fence_observation(
            rep_excl_45,
            excl,
            fence_breach_type_in_statustext=False,
            fence_clear_statustext=False,
        )
        is True
    )
    assert rep_excl_45.checks["exclusion_statustext_breach"] is True
    assert rep_excl_45.checks["exclusion_adapter_statustext_breach"] is True
    assert rep_excl_45.checks["exclusion_statustext_cleared"] is True
    assert rep_excl_45.checks["exclusion_adapter_statustext_cleared"] is True

    # Exclusion fail-closed on 4.5.7 if adapter never received "Fence Breached" or stays outside.
    excl_no_ad = copy.copy(excl)
    excl_no_ad.adapter_statustexts = ["Arming motors"]
    rep_excl_no_ad = harness.Report()
    assert (
        harness.evaluate_exclusion_fence_observation(
            rep_excl_no_ad,
            excl_no_ad,
            fence_breach_type_in_statustext=False,
            fence_clear_statustext=False,
        )
        is False
    )
    assert rep_excl_no_ad.checks["exclusion_adapter_statustext_breach"] is False

    excl_bad_geom = copy.copy(excl)
    excl_bad_geom.final_outside_exclusion = False
    rep_excl_bad_geom = harness.Report()
    assert (
        harness.evaluate_exclusion_fence_observation(
            rep_excl_bad_geom,
            excl_bad_geom,
            fence_breach_type_in_statustext=False,
            fence_clear_statustext=False,
        )
        is False
    )
    assert rep_excl_bad_geom.checks["exclusion_statustext_cleared"] is False
    assert rep_excl_bad_geom.checks["exclusion_adapter_statustext_cleared"] is False


def test_wave7_link_recovery_and_avoidance_evaluators_46_strict_vs_45_clear_semantics() -> None:
    harness = load_harness()

    # Link recovery: Copter-4.5.7 clears via FENCE_STATUS + inside-radius without clear STATUSTEXT.
    lr = copy.copy(passing_link_recovery_observation(harness))
    lr.recovery_statustext_cleared = False

    rep_lr_46 = harness.Report()
    assert harness.evaluate_link_recovery_observation(rep_lr_46, lr) is False
    assert rep_lr_46.checks["link_recovery_fence_breach_cleared"] is False

    rep_lr_45 = harness.Report()
    assert (
        harness.evaluate_link_recovery_observation(
            rep_lr_45, lr, fence_clear_statustext=False
        )
        is True
    )
    assert rep_lr_45.checks["link_recovery_fence_breach_cleared"] is True

    lr_bad = copy.copy(lr)
    lr_bad.recovery_breach_cleared = False
    rep_lr_bad = harness.Report()
    assert (
        harness.evaluate_link_recovery_observation(
            rep_lr_bad, lr_bad, fence_clear_statustext=False
        )
        is False
    )
    assert rep_lr_bad.checks["link_recovery_fence_breach_cleared"] is False

    # Avoidance: Copter-4.5.7 clears via FENCE_STATUS breach_status==0 without clear STATUSTEXT.
    av = copy.copy(passing_avoidance_observation(harness))
    av.rtl_statustext_cleared = False

    rep_av_46 = harness.Report()
    assert harness.evaluate_avoidance_observation(rep_av_46, av) is False
    assert rep_av_46.checks["avoidance_rtl_fence_breach_cleared"] is False

    rep_av_45 = harness.Report()
    assert (
        harness.evaluate_avoidance_observation(rep_av_45, av, fence_clear_statustext=False)
        is True
    )
    assert rep_av_45.checks["avoidance_rtl_fence_breach_cleared"] is True

    av_bad = copy.copy(av)
    av_bad.rtl_breach_cleared = False
    rep_av_bad = harness.Report()
    assert (
        harness.evaluate_avoidance_observation(rep_av_bad, av_bad, fence_clear_statustext=False)
        is False
    )
    assert rep_av_bad.checks["avoidance_rtl_fence_breach_cleared"] is False


def test_wave10_encode_decode_battery_ekf_vibration_and_pymavlink_parity() -> None:
    # BATTERY_STATUS (147, common) full payload round-trip.
    voltages = (4120, 4115, 4110, 65535, 65535, 65535, 65535, 65535, 65535, 65535)
    voltages_ext = (3900, 0, 0, 0)
    raw_batt = bridge.encode_battery_status(
        seq=11,
        id=0,
        battery_function=1,
        type=1,
        temperature=2650,
        voltages=voltages,
        current_battery=1450,
        current_consumed=320,
        energy_consumed=42,
        battery_remaining=78,
        time_remaining=900,
        charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
        voltages_ext=voltages_ext,
        mode=0,
        fault_bitmask=0x00000004,
    )
    f_batt = bridge.decode_frame(raw_batt)
    assert f_batt.msgid == bridge.MSG_BATTERY_STATUS
    assert f_batt.fields["id"] == 0
    assert f_batt.fields["temperature"] == 2650
    assert f_batt.fields["voltages"] == voltages
    assert f_batt.fields["voltages_ext"] == voltages_ext
    assert f_batt.fields["battery_remaining"] == 78
    assert f_batt.fields["time_remaining"] == 900
    assert f_batt.fields["charge_state"] == bridge.MAV_BATTERY_CHARGE_STATE_OK
    assert f_batt.fields["fault_bitmask"] == 4

    # 36-byte MAVLink 2 zero-trimmed base BATTERY_STATUS (no extension fields).
    base_batt_payload = struct.pack(
        "<iih10HhBBBb",
        250,
        18,
        32767,
        12580,
        65535,
        65535,
        65535,
        65535,
        65535,
        65535,
        65535,
        65535,
        65535,
        800,
        0,
        0,
        0,
        65,
    )
    assert len(base_batt_payload) == 36
    raw_batt_base = frame_with(
        bridge.MSG_BATTERY_STATUS,
        base_batt_payload,
        seq=12,
        crc_extra=bridge.CRC_EXTRA[bridge.MSG_BATTERY_STATUS],
    )
    f_batt_base = bridge.decode_frame(raw_batt_base)
    assert f_batt_base.fields["battery_remaining"] == 65
    assert f_batt_base.fields["time_remaining"] == 0
    assert f_batt_base.fields["charge_state"] == bridge.MAV_BATTERY_CHARGE_STATE_UNDEFINED
    assert f_batt_base.fields["voltages_ext"] == (0, 0, 0, 0)
    assert f_batt_base.fields["fault_bitmask"] == 0

    # EKF_STATUS_REPORT (193, ardupilotmega) full and 22-byte zero-trimmed base payloads.
    ekf_flags = (
        bridge.EKF_ATTITUDE
        | bridge.EKF_VELOCITY_HORIZ
        | bridge.EKF_VELOCITY_VERT
        | bridge.EKF_POS_HORIZ_REL
        | bridge.EKF_POS_HORIZ_ABS
        | bridge.EKF_POS_VERT_ABS
    )
    raw_ekf = bridge.encode_ekf_status_report(
        seq=13,
        flags=ekf_flags,
        velocity_variance=0.05,
        pos_horiz_variance=0.08,
        pos_vert_variance=0.03,
        compass_variance=0.11,
        terrain_alt_variance=0.0,
        airspeed_variance=0.02,
    )
    f_ekf = bridge.decode_frame(raw_ekf)
    assert f_ekf.msgid == bridge.MSG_EKF_STATUS_REPORT
    assert f_ekf.fields["flags"] == ekf_flags
    assert f_ekf.fields["velocity_variance"] == pytest.approx(0.05, rel=1e-6)
    assert f_ekf.fields["pos_horiz_variance"] == pytest.approx(0.08, rel=1e-6)
    assert f_ekf.fields["airspeed_variance"] == pytest.approx(0.02, rel=1e-6)

    base_ekf_payload = struct.pack("<5fH", 0.1, 0.2, 0.3, 0.4, 0.5, ekf_flags)
    assert len(base_ekf_payload) == 22
    raw_ekf_base = frame_with(
        bridge.MSG_EKF_STATUS_REPORT,
        base_ekf_payload,
        seq=14,
        crc_extra=bridge.CRC_EXTRA[bridge.MSG_EKF_STATUS_REPORT],
    )
    f_ekf_base = bridge.decode_frame(raw_ekf_base)
    assert f_ekf_base.fields["flags"] == ekf_flags
    assert f_ekf_base.fields["airspeed_variance"] == pytest.approx(0.0)

    # VIBRATION (241, common) signed + unsigned round-trip.
    signing = bridge.MavlinkSigning(b"\x44" * 32, link_id=3, initial_timestamp=8000)
    raw_vib_unsigned = bridge.encode_vibration(
        seq=15,
        time_usec=1234567890,
        vibration_x=4.25,
        vibration_y=5.5,
        vibration_z=9.75,
        clipping_0=1,
        clipping_1=2,
        clipping_2=3,
    )
    raw_vib_signed = bridge.encode_vibration(
        seq=15,
        time_usec=1234567890,
        vibration_x=4.25,
        vibration_y=5.5,
        vibration_z=9.75,
        clipping_0=1,
        clipping_1=2,
        clipping_2=3,
        signing=signing,
    )
    f_vib = bridge.decode_frame(
        raw_vib_signed, signing=signing.derive_link(3, initial_timestamp=8000)
    )
    assert f_vib.msgid == bridge.MSG_VIBRATION and f_vib.signed is True
    assert f_vib.fields["time_usec"] == 1234567890
    assert f_vib.fields["vibration_x"] == pytest.approx(4.25)
    assert f_vib.fields["vibration_y"] == pytest.approx(5.5)
    assert f_vib.fields["vibration_z"] == pytest.approx(9.75)
    assert (f_vib.fields["clipping_0"], f_vib.fields["clipping_1"], f_vib.fields["clipping_2"]) == (
        1,
        2,
        3,
    )

    # Encoder validation checks (bounds, bools, NaN/Inf/negative, array types/lengths).
    with pytest.raises(bridge.FrameError, match="voltages"):
        bridge.encode_battery_status(seq=0, voltages=(4000,) * 9)
    with pytest.raises(bridge.FrameError, match="voltages_ext"):
        bridge.encode_battery_status(seq=0, voltages_ext=(0,) * 3)
    with pytest.raises(bridge.FrameError, match="voltages"):
        bridge.encode_battery_status(seq=0, voltages=b"\x00" * 10)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="voltages_ext"):
        bridge.encode_battery_status(seq=0, voltages_ext=memoryview(b"\x00\x00\x00\x00"))  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="id"):
        bridge.encode_battery_status(seq=0, id=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="battery_remaining"):
        bridge.encode_battery_status(seq=0, battery_remaining=128)
    with pytest.raises(bridge.FrameError, match="flags"):
        bridge.encode_ekf_status_report(seq=0, flags=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="velocity_variance"):
        bridge.encode_ekf_status_report(seq=0, velocity_variance=-0.01)
    with pytest.raises(bridge.FrameError, match="pos_horiz_variance"):
        bridge.encode_ekf_status_report(seq=0, pos_horiz_variance=float("nan"))
    with pytest.raises(bridge.FrameError, match="compass_variance"):
        bridge.encode_ekf_status_report(seq=0, compass_variance=float("inf"))
    with pytest.raises(bridge.FrameError, match="airspeed_variance"):
        bridge.encode_ekf_status_report(seq=0, airspeed_variance=10**400)
    with pytest.raises(bridge.FrameError, match="vibration_x"):
        bridge.encode_vibration(seq=0, vibration_x=-1.0)
    with pytest.raises(bridge.FrameError, match="vibration_y"):
        bridge.encode_vibration(seq=0, vibration_y=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="vibration_z"):
        bridge.encode_vibration(seq=0, vibration_z=float("nan"))
    with pytest.raises(bridge.FrameError, match="clipping_0"):
        bridge.encode_vibration(seq=0, clipping_0=-1)

    # Byte-exact pymavlink parity when pymavlink is installed (e.g. /tmp/sitl-venv).
    try:
        from pymavlink.dialects.v20 import ardupilotmega as m2_apm
        from pymavlink.dialects.v20 import common as m2_common
    except ImportError:
        return

    mav_common = m2_common.MAVLink(None, srcSystem=1, srcComponent=1)
    mav_common.seq = 11
    p_batt = mav_common.battery_status_encode(
        0,
        1,
        1,
        2650,
        list(voltages),
        1450,
        320,
        42,
        78,
        900,
        bridge.MAV_BATTERY_CHARGE_STATE_OK,
        list(voltages_ext),
        0,
        0x00000004,
    ).pack(mav_common)
    assert p_batt == raw_batt

    mav_common.seq = 15
    p_vib = mav_common.vibration_encode(1234567890, 4.25, 5.5, 9.75, 1, 2, 3).pack(mav_common)
    assert p_vib == raw_vib_unsigned

    mav_apm = m2_apm.MAVLink(None, srcSystem=1, srcComponent=1)
    mav_apm.seq = 13
    p_ekf = mav_apm.ekf_status_report_encode(
        ekf_flags, 0.05, 0.08, 0.03, 0.11, 0.0, 0.02
    ).pack(mav_apm)
    assert p_ekf == raw_ekf


def test_wave10_adapter_health_snapshots_isolation_and_fail_closed() -> None:
    clock = Clock(100.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport, clock=clock, target_system=1, target_component=1, stale_after_s=2.0
    )

    # Wrong sysid / compid are ignored fail-closed.
    transport.inbox.extend(
        [
            bridge.encode_battery_status(
                seq=0,
                id=0,
                voltages=(12600,) + (65535,) * 9,
                battery_remaining=95,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
                sysid=2,
                compid=1,
            ),
            bridge.encode_battery_status(
                seq=1,
                id=0,
                voltages=(12600,) + (65535,) * 9,
                battery_remaining=95,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
                sysid=1,
                compid=190,
            ),
            bridge.encode_ekf_status_report(
                seq=2,
                flags=bridge.EKF_ATTITUDE | bridge.EKF_VELOCITY_HORIZ | bridge.EKF_POS_HORIZ_ABS,
                sysid=2,
                compid=1,
            ),
            bridge.encode_vibration(seq=3, vibration_x=1.0, sysid=1, compid=190),
        ]
    )
    adapter.poll()
    assert adapter.battery_status() is None
    assert adapter.battery_status_fresh() is False
    assert adapter.ekf_status() is None
    assert adapter.ekf_status_fresh() is False
    assert adapter.vibration() is None
    assert adapter.vibration_fresh() is False

    # Multi-battery ID isolation: id=1 must never overwrite id=0; sentinels excluded from pack_voltage_v.
    transport.inbox.extend(
        [
            bridge.encode_battery_status(
                seq=4,
                id=0,
                temperature=2500,
                voltages=(4200, 4190, 4180, 65534, 65535, 65535, 65535, 65535, 65535, 65535),
                voltages_ext=(4170, 0, 65534, 65535),
                battery_remaining=84,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
                fault_bitmask=0,
            ),
            bridge.encode_battery_status(
                seq=5,
                id=1,
                temperature=32767,
                voltages=(65535,) * 10,
                voltages_ext=(0, 0, 0, 0),
                battery_remaining=-1,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_LOW,
                fault_bitmask=0,
            ),
        ]
    )
    adapter.poll()
    b0 = adapter.battery_status(0)
    b1 = adapter.battery_status(1)
    assert b0 is not None and b1 is not None
    assert b0.battery_id == 0
    assert b0.pack_voltage_v == pytest.approx((4200 + 4190 + 4180 + 4170) / 1000.0)
    assert b0.temperature_c == pytest.approx(25.0)
    assert b0.battery_remaining_pct == 84
    assert b0.is_healthy is True
    assert b0.is_low_or_worse is False
    assert b1.battery_id == 1
    assert b1.pack_voltage_v is None
    assert b1.temperature_c is None
    assert b1.battery_remaining_pct is None
    assert b1.is_healthy is False
    assert b1.is_low_or_worse is True
    assert set(adapter.battery_statuses().keys()) == {0, 1}
    assert adapter.battery_status_fresh(battery_id=0) is True
    assert adapter.battery_status_fresh(battery_id=1) is True
    assert adapter.battery_status_fresh(battery_id=2) is False

    # Fault bitmask forces is_healthy=False and is_low_or_worse=True even when charge_state==OK.
    transport.inbox.append(
        bridge.encode_battery_status(
            seq=6,
            id=2,
            charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
            fault_bitmask=1,
        )
    )
    adapter.poll()
    b2 = adapter.battery_status(2)
    assert b2 is not None and b2.is_healthy is False and b2.is_low_or_worse is True

    # Direct construction of EkfStatusReport / VibrationState with NaN or negative in non-first slots
    # must return NaN (never silently ignoring NaN via Python max(0.1, float('nan'))).
    for field_name in (
        "velocity_variance",
        "pos_horiz_variance",
        "pos_vert_variance",
        "compass_variance",
        "terrain_alt_variance",
        "airspeed_variance",
    ):
        for bad_slot in (float("nan"), -0.05):
            kwargs = {
                "flags": bridge.EKF_ATTITUDE | bridge.EKF_VELOCITY_HORIZ | bridge.EKF_POS_HORIZ_ABS,
                "velocity_variance": 0.1,
                "pos_horiz_variance": 0.1,
                "pos_vert_variance": 0.1,
                "compass_variance": 0.1,
                "terrain_alt_variance": 0.1,
                "airspeed_variance": 0.1,
                "updated_s": 100.0,
            }
            kwargs[field_name] = bad_slot
            assert math.isnan(bridge.EkfStatusReport(**kwargs).max_variance)

    for axis in ("vibration_x", "vibration_y", "vibration_z"):
        for bad_slot in (float("nan"), -0.1):
            kwargs = {
                "time_usec": 1000,
                "vibration_x": 1.0,
                "vibration_y": 1.0,
                "vibration_z": 1.0,
                "clipping_0": 0,
                "clipping_1": 0,
                "clipping_2": 0,
                "updated_s": 100.0,
            }
            kwargs[axis] = bad_slot
            assert math.isnan(bridge.VibrationState(**kwargs).max_vibration_mps2)

    # EKF healthy vs fault flags, and NaN/Inf/negative variance fail-closed rejection on wire.
    healthy_flags = (
        bridge.EKF_ATTITUDE | bridge.EKF_VELOCITY_HORIZ | bridge.EKF_POS_HORIZ_ABS
    )
    transport.inbox.append(
        bridge.encode_ekf_status_report(
            seq=7,
            flags=healthy_flags,
            velocity_variance=0.1,
            pos_horiz_variance=0.2,
            pos_vert_variance=0.05,
            compass_variance=0.35,
            terrain_alt_variance=0.0,
            airspeed_variance=0.0,
        )
    )
    adapter.poll()
    ekf = adapter.ekf_status()
    assert ekf is not None
    assert ekf.is_healthy is True
    assert ekf.has_attitude and ekf.has_velocity_horiz and ekf.has_pos_horiz_abs
    assert not ekf.const_pos_mode and not ekf.uninitialized and not ekf.gps_glitching
    assert ekf.max_variance == pytest.approx(0.35, rel=1e-6)
    assert adapter.ekf_status_fresh() is True

    clock.t = 101.0
    # Inject raw wire frames with NaN, Inf, and negative EKF variance — none may overwrite or refresh!
    for idx, bad_val in enumerate((float("nan"), float("inf"), float("-inf"), -0.01)):
        bad_payload = struct.pack("<5fHf", bad_val, 0.1, 0.1, 0.1, 0.0, healthy_flags, 0.0)
        transport.inbox.append(
            frame_with(
                bridge.MSG_EKF_STATUS_REPORT,
                bad_payload,
                seq=8 + idx,
                crc_extra=bridge.CRC_EXTRA[bridge.MSG_EKF_STATUS_REPORT],
            )
        )
    adapter.poll()
    assert adapter.ekf_status() == ekf  # timestamp stays 100.0, not refreshed by bad frames
    assert adapter.ekf_status().updated_s == 100.0

    # Fault flags flip is_healthy to False.
    for idx, bad_flag in enumerate(
        (bridge.EKF_CONST_POS_MODE, bridge.EKF_UNINITIALIZED, bridge.EKF_GPS_GLITCHING)
    ):
        transport.inbox.append(
            bridge.encode_ekf_status_report(seq=12 + idx, flags=healthy_flags | bad_flag)
        )
        adapter.poll()
        snap = adapter.ekf_status()
        assert snap is not None and snap.is_healthy is False

    # VIBRATION valid + NaN/Inf/negative rejection on wire.
    clock.t = 102.0
    transport.inbox.append(
        bridge.encode_vibration(
            seq=15,
            time_usec=5555,
            vibration_x=2.5,
            vibration_y=12.25,
            vibration_z=8.0,
            clipping_0=1,
            clipping_1=0,
            clipping_2=4,
        )
    )
    adapter.poll()
    vib = adapter.vibration()
    assert vib is not None
    assert vib.max_vibration_mps2 == pytest.approx(12.25)
    assert vib.total_clipping == 5
    assert adapter.vibration_fresh() is True

    clock.t = 103.0
    for idx, bad_val in enumerate((float("nan"), float("inf"), -0.5)):
        bad_vib_payload = struct.pack("<Q3f3I", 6000 + idx, 1.0, bad_val, 1.0, 0, 0, 0)
        transport.inbox.append(
            frame_with(
                bridge.MSG_VIBRATION,
                bad_vib_payload,
                seq=16 + idx,
                crc_extra=bridge.CRC_EXTRA[bridge.MSG_VIBRATION],
            )
        )
    adapter.poll()
    assert adapter.vibration() == vib
    assert adapter.vibration().updated_s == 102.0

    # Out-of-range battery_remaining (101, -2 -> None) and unknown charge_state=8 (is_healthy is False).
    transport.inbox.extend(
        [
            bridge.encode_battery_status(
                seq=20,
                id=3,
                battery_remaining=101,
                charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK,
            ),
            bridge.encode_battery_status(
                seq=21,
                id=4,
                battery_remaining=-2,
                charge_state=8,
            ),
        ]
    )
    adapter.poll()
    b3 = adapter.battery_status(3)
    b4 = adapter.battery_status(4)
    assert b3 is not None and b3.battery_remaining_pct is None and b3.is_healthy is True
    assert b4 is not None and b4.battery_remaining_pct is None and b4.charge_state == 8
    assert b4.is_healthy is False

    # Freshness expiry & custom max_age_s validation.
    assert adapter.battery_status_fresh(max_age_s=2.0, battery_id=0, now=102.0) is True
    assert adapter.battery_status_fresh(max_age_s=2.0, battery_id=0, now=102.01) is False
    assert adapter.ekf_status_fresh(max_age_s=1.0, now=102.0) is True
    assert adapter.ekf_status_fresh(max_age_s=1.0, now=102.01) is False
    assert adapter.vibration_fresh(max_age_s=1.5, now=103.5) is True
    assert adapter.vibration_fresh(max_age_s=1.5, now=103.51) is False
    for bad_age in (0.0, -1.0, True, float("nan"), float("inf"), 10**400):
        with pytest.raises(ValueError):
            adapter.ekf_status_fresh(max_age_s=bad_age)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            adapter.battery_status_fresh(max_age_s=bad_age)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            adapter.vibration_fresh(max_age_s=bad_age)  # type: ignore[arg-type]

    # Unsigned frames are rejected fail-closed when MAVLink 2 signing is active.
    key = b"\x77" * 32
    ap_sign = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=20000)
    gcs_sign = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=20000)
    t_sig = FakeTransport()
    a_sig = bridge.MavlinkAdapter(t_sig, clock=Clock(200.0), signing=gcs_sign)
    t_sig.inbox.extend(
        [
            bridge.encode_battery_status(seq=0, charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK),
            bridge.encode_ekf_status_report(seq=1, flags=healthy_flags),
            bridge.encode_vibration(seq=2, vibration_x=3.0),
        ]
    )
    a_sig.poll()
    assert a_sig.battery_status() is None
    assert a_sig.ekf_status() is None
    assert a_sig.vibration() is None
    assert a_sig.signature_error_count == 3

    t_sig.inbox.extend(
        [
            bridge.encode_battery_status(
                seq=3, charge_state=bridge.MAV_BATTERY_CHARGE_STATE_OK, signing=ap_sign
            ),
            bridge.encode_ekf_status_report(seq=4, flags=healthy_flags, signing=ap_sign),
            bridge.encode_vibration(seq=5, vibration_x=3.0, signing=ap_sign),
        ]
    )
    a_sig.poll()
    assert a_sig.battery_status() is not None and a_sig.battery_status().is_healthy is True
    assert a_sig.ekf_status() is not None and a_sig.ekf_status().is_healthy is True
    assert a_sig.vibration() is not None and a_sig.vibration().max_vibration_mps2 == pytest.approx(3.0)


def passing_health_gates_observation(harness: types.ModuleType) -> object:
    return harness.HealthGatesObservation(
        modes_available=True,
        guided_custom_mode=4,
        interval_acks_accepted=True,
        ground_landed_state_seen=True,
        checked_arm_accepted=True,
        in_air_landed_state_seen=True,
        baseline_battery_ok=True,
        baseline_battery_voltage_v=12.55,
        baseline_battery_remaining_pct=96,
        baseline_ekf_healthy=True,
        baseline_ekf_max_variance=0.06,
        baseline_vibration_seen=True,
        baseline_vibration_max_mps2=0.12,
        baseline_vibration_clipping=0,
        healthy_command_passed=True,
        sim_vib_set=True,
        elevated_vibration_max_mps2=4.5,
        vibration_gate_passed_above=True,
        vibration_gate_clamped_below=True,
        sim_vib_restored=True,
        sim_batt_low_set=True,
        battery_low_state_seen=True,
        battery_low_voltage_v=10.4,
        battery_ok_gate_clamped=True,
        battery_remaining_gate_passed=True,
        battery_remaining_gate_clamped=True,
        sim_batt_crt_set=True,
        battery_crt_state_seen=True,
        battery_crt_voltage_v=9.6,
        altitude_before_ekf_m=5.0,
        sim_gps_disable_set=True,
        ekf_degraded_seen=True,
        ekf_degraded_max_variance=0.72,
        ekf_degraded_flags=0x0087,
        mode_before_land_cmd=4,
        ekf_failsafe_text_seen=False,
        ekf_supervisor_land_latched=True,
        ekf_supervisor_land_reason_seen=True,
        ekf_land_cmd_sent=True,
        ekf_land_ack_accepted=True,
        ekf_escalation_confirmed=True,
        land_mode_gcs=True,
        land_mode_adapter=True,
        land_mode_stays_land=True,
        gcs_land_mode_exited=False,
        post_degrade_setpoints_zero=True,
        min_altitude_m=0.05,
        final_altitude_m=0.05,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        armed_last=False,
        gcs_rearmed_after_disarm=False,
        gcs_disarmed=True,
        adapter_disarmed=True,
        disarm_s=14.2,
        no_fence_breach=True,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=42,
        adapter_decode_counter_consistent=True,
    )


def test_wave10_harness_health_gates_params_and_evaluator(tmp_path: Path) -> None:
    harness = load_harness()
    assert "health_gates" in harness.SCENARIOS
    assert harness.parse_args(["--scenario", "health_gates"]).scenario == "health_gates"
    # Existing 15 scenarios and default PARAM_LINES keep SR1_EXTRA3 absent/0.
    assert not any(line.startswith("SR1_EXTRA3") for line in harness.PARAM_LINES)
    hg_lines = harness.param_lines("health_gates")
    assert not any(line.startswith("SR1_EXTRA3") for line in hg_lines)
    assert any(line == "BATT_FS_LOW_ACT 0" for line in hg_lines)
    assert any(line == "BATT_FS_CRT_ACT 0" for line in hg_lines)
    assert any(line == "FS_EKF_ACTION 2" for line in hg_lines)
    expected = harness.health_gates_expected()
    assert expected["FS_EKF_ACTION"] == 2.0
    assert harness.health_gates_param_mismatches(dict(expected)) == []
    bad = dict(expected)
    bad["FS_EKF_THRESH"] = 1.5
    assert harness.health_gates_param_mismatches(bad)

    report = harness.Report()
    report.scenario = "health_gates"
    report.report_path = tmp_path / "health_gates_report.json"
    obs = passing_health_gates_observation(harness)
    assert harness.evaluate_health_gates_observation(report, obs) is True
    assert all(report.checks.values())
    assert report.non_fatal == set()
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True
    assert payload["non_fatal"] == []
    assert payload["scenario"] == "health_gates"

    # _ingest_health_gates_messages tracks FENCE_STATUS breach, LAND exit, re-arm, and EKF failsafe text.
    class _FakeMsg:
        def __init__(self, kind: str, **attrs: object) -> None:
            self._kind = kind
            for k, v in attrs.items():
                setattr(self, k, v)

        def get_type(self) -> str:
            return self._kind

        def get_srcSystem(self) -> int:
            return 1

        def get_srcComponent(self) -> int:
            return 1

    ing = harness.HealthGatesObservation()
    harness._ingest_health_gates_messages(
        ing,
        [
            _FakeMsg("FENCE_STATUS", breach_status=1, breach_count=1, breach_type=2),
            _FakeMsg("STATUSTEXT", text="EKF Failsafe: changed to AltHold Mode"),
            _FakeMsg("HEARTBEAT", custom_mode=9, base_mode=bridge.MAV_MODE_FLAG_SAFETY_ARMED),
            _FakeMsg("HEARTBEAT", custom_mode=9, base_mode=0),
            _FakeMsg("HEARTBEAT", custom_mode=4, base_mode=bridge.MAV_MODE_FLAG_SAFETY_ARMED),
        ],
        target_system=1,
        land_custom_mode=9,
        t0=0.0,
    )
    assert ing.no_fence_breach is False
    assert ing.ekf_failsafe_text_seen is True
    assert ing.gcs_land_mode_exited is True
    assert ing.gcs_rearmed_after_disarm is True
    assert ing.gcs_disarmed is False
    assert ing.armed_last is True


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("interval_acks_accepted", False, "health_gates_interval_acks_accepted"),
        ("baseline_battery_ok", False, "health_gates_baseline_battery_ok"),
        ("baseline_ekf_healthy", False, "health_gates_baseline_ekf_healthy"),
        ("baseline_vibration_seen", False, "health_gates_baseline_vibration_seen"),
        ("healthy_command_passed", False, "health_gates_healthy_command_passed"),
        ("elevated_vibration_max_mps2", 0.12, "health_gates_vibration_gate_clamped"),
        ("vibration_gate_clamped_below", False, "health_gates_vibration_gate_clamped"),
        ("battery_low_state_seen", False, "health_gates_battery_low_state_seen"),
        ("battery_low_voltage_v", float("nan"), "health_gates_battery_low_state_seen"),
        ("battery_low_voltage_v", 7.5, "health_gates_battery_low_state_seen"),
        ("battery_ok_gate_clamped", False, "health_gates_battery_ok_gate_clamped"),
        ("battery_remaining_gate_clamped", False, "health_gates_battery_remaining_gate_clamped"),
        ("battery_crt_state_seen", False, "health_gates_battery_crt_state_seen"),
        ("battery_crt_voltage_v", float("nan"), "health_gates_battery_crt_state_seen"),
        ("battery_crt_voltage_v", 7.5, "health_gates_battery_crt_state_seen"),
        ("ekf_degraded_seen", False, "health_gates_ekf_degraded_seen"),
        ("mode_before_land_cmd", 9, "health_gates_mode_guided_before_land_cmd"),
        ("mode_before_land_cmd", 2, "health_gates_mode_guided_before_land_cmd"),
        ("mode_before_land_cmd", None, "health_gates_mode_guided_before_land_cmd"),
        ("ekf_failsafe_text_seen", True, "health_gates_mode_guided_before_land_cmd"),
        ("ekf_supervisor_land_latched", False, "health_gates_ekf_supervisor_land_latched"),
        ("ekf_land_cmd_sent", False, "health_gates_ekf_land_cmd_sent"),
        ("ekf_escalation_confirmed", False, "health_gates_ekf_escalation_confirmed"),
        ("land_mode_adapter", False, "health_gates_land_mode_confirmed"),
        ("gcs_land_mode_exited", True, "health_gates_land_mode_confirmed"),
        ("post_degrade_setpoints_zero", False, "health_gates_post_degrade_setpoints_zero"),
        ("min_altitude_m", -1.0, "health_gates_descended_to_touchdown"),
        ("final_altitude_m", -1.0, "health_gates_descended_to_touchdown"),
        ("ext_state_on_ground_final", False, "health_gates_ext_state_on_ground_final"),
        ("armed_last", True, "health_gates_gcs_auto_disarmed"),
        ("gcs_rearmed_after_disarm", True, "health_gates_gcs_auto_disarmed"),
        ("adapter_disarmed", False, "health_gates_adapter_auto_disarmed"),
        ("no_fence_breach", False, "health_gates_no_fence_breach"),
        ("adapter_framing_errors_delta", 1, "health_gates_adapter_framing_errors_zero"),
        ("adapter_unknown_msgid_count", 0, "health_gates_adapter_unknown_msgid_split"),
    ],
)
def test_wave10_harness_health_gates_evaluation_fails_closed(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_health_gates_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    assert harness.evaluate_health_gates_observation(report, obs) is False
    assert report.checks[check] is False


def test_wave13_encode_decode_param_vfr_power_and_pymavlink_parity() -> None:
    assert bridge.MSG_PARAM_REQUEST_READ == 20
    assert bridge.MSG_PARAM_VALUE == 22
    assert bridge.MSG_VFR_HUD == 74
    assert bridge.MSG_POWER_STATUS == 125
    assert bridge.PARAM_ID_MAX_LEN == 16
    assert bridge.MAV_PARAM_TYPE_UINT8 == 1
    assert bridge.MAV_PARAM_TYPE_INT8 == 2
    assert bridge.MAV_PARAM_TYPE_UINT16 == 3
    assert bridge.MAV_PARAM_TYPE_INT16 == 4
    assert bridge.MAV_PARAM_TYPE_UINT32 == 5
    assert bridge.MAV_PARAM_TYPE_INT32 == 6
    assert bridge.MAV_PARAM_TYPE_UINT64 == 7
    assert bridge.MAV_PARAM_TYPE_INT64 == 8
    assert bridge.MAV_PARAM_TYPE_REAL32 == 9
    assert bridge.MAV_PARAM_TYPE_REAL64 == 10
    assert bridge.MAV_POWER_STATUS_BRICK_VALID == 1
    assert bridge.MAV_POWER_STATUS_SERVO_VALID == 2
    assert bridge.MAV_POWER_STATUS_USB_CONNECTED == 4
    assert bridge.MAV_POWER_STATUS_PERIPH_OVERCURRENT == 8
    assert bridge.MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT == 16
    assert bridge.MAV_POWER_STATUS_CHANGED == 32

    # Golden wire vectors verified against pymavlink==2.4.50 common dialect.
    raw_prr_short = bridge.encode_param_request_read(
        seq=1, target_system=1, target_component=1, param_id="ARMING_CHECK", param_index=-1
    )
    assert raw_prr_short.hex() == "fd100000010101140000ffff010141524d494e475f434845434b77db"
    f_prr_short = bridge.decode_frame(raw_prr_short)
    assert f_prr_short.msgid == bridge.MSG_PARAM_REQUEST_READ
    assert f_prr_short.fields["param_index"] == -1
    assert f_prr_short.fields["param_id"] == b"ARMING_CHECK\x00\x00\x00\x00"

    raw_prr_16 = bridge.encode_param_request_read(
        seq=2, target_system=1, target_component=1, param_id="SIM_GPS_NUMSATS1", param_index=-1
    )
    assert raw_prr_16.hex() == "fd140000020101140000ffff010153494d5f4750535f4e554d5341545331b7d0"
    f_prr_16 = bridge.decode_frame(raw_prr_16)
    assert f_prr_16.fields["param_id"] == b"SIM_GPS_NUMSATS1"

    raw_prr_idx = bridge.encode_param_request_read(
        seq=3, target_system=1, target_component=1, param_id="", param_index=42
    )
    assert raw_prr_idx.hex() == "fd0400000301011400002a00010165ab"
    f_prr_idx = bridge.decode_frame(raw_prr_idx)
    assert f_prr_idx.fields["param_index"] == 42
    assert f_prr_idx.fields["param_id"] == b"\x00" * 16

    # PARAM_VALUE (ArduPilot numeric float-cast convention, NOT PX4 C-union bit-packing).
    raw_pv = bridge.encode_param_value(
        seq=4,
        param_id="ARMING_CHECK",
        param_value=1.0,
        param_type=bridge.MAV_PARAM_TYPE_INT32,
        param_count=1200,
        param_index=17,
    )
    assert raw_pv.hex() == "fd1900000401011600000000803fb004110041524d494e475f434845434b0000000006f344"
    f_pv = bridge.decode_frame(raw_pv)
    assert f_pv.msgid == bridge.MSG_PARAM_VALUE
    assert f_pv.fields["param_value"] == pytest.approx(1.0)
    assert f_pv.fields["param_type"] == bridge.MAV_PARAM_TYPE_INT32
    assert f_pv.fields["param_count"] == 1200
    assert f_pv.fields["param_index"] == 17
    assert f_pv.fields["param_id"] == b"ARMING_CHECK\x00\x00\x00\x00"

    raw_vfr = bridge.encode_vfr_hud(
        seq=5, airspeed=1.5, groundspeed=2.25, heading=180, throttle=45, alt=5.5, climb=-0.25
    )
    assert raw_vfr.hex() == "fd1300000501014a00000000c03f000010400000b040000080beb4002d38e8"
    f_vfr = bridge.decode_frame(raw_vfr)
    assert f_vfr.msgid == bridge.MSG_VFR_HUD
    assert f_vfr.fields["airspeed"] == pytest.approx(1.5)
    assert f_vfr.fields["groundspeed"] == pytest.approx(2.25)
    assert f_vfr.fields["heading"] == 180
    assert f_vfr.fields["throttle"] == 45
    assert f_vfr.fields["alt"] == pytest.approx(5.5)
    assert f_vfr.fields["climb"] == pytest.approx(-0.25)

    raw_pwr = bridge.encode_power_status(
        seq=6, vcc=5000, vservo=0, flags=bridge.MAV_POWER_STATUS_BRICK_VALID
    )
    assert raw_pwr.hex() == "fd0500000601017d00008813000001f7d2"
    f_pwr = bridge.decode_frame(raw_pwr)
    assert f_pwr.msgid == bridge.MSG_POWER_STATUS
    assert f_pwr.fields["Vcc"] == 5000
    assert f_pwr.fields["Vservo"] == 0
    assert f_pwr.fields["flags"] == bridge.MAV_POWER_STATUS_BRICK_VALID

    # Signed round-trip for all 4 new messages.
    signing = bridge.MavlinkSigning(b"\x55" * 32, link_id=4, initial_timestamp=12000)
    verifier = signing.derive_link(4, initial_timestamp=12000)
    for raw_signed, expected_id in (
        (bridge.encode_param_request_read(seq=10, param_id="FENCE_RADIUS", signing=signing), 20),
        (
            bridge.encode_param_value(
                seq=11,
                param_id="FENCE_RADIUS",
                param_value=30.0,
                param_type=bridge.MAV_PARAM_TYPE_REAL32,
                signing=signing,
            ),
            22,
        ),
        (bridge.encode_vfr_hud(seq=12, airspeed=0.5, groundspeed=1.0, alt=4.0, signing=signing), 74),
        (
            bridge.encode_power_status(
                seq=13, vcc=5050, vservo=5100, flags=3, signing=signing
            ),
            125,
        ),
    ):
        decoded = bridge.decode_frame(raw_signed, signing=verifier)
        assert decoded.msgid == expected_id and decoded.signed is True

    # Strict encoder validation checks.
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="", param_index=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="ARMING_CHECK", param_index=0)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="A" * 17, param_index=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="BAD\nID", param_index=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="NONASCII_\u00e9", param_index=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id=b"ABC\x00DEF", param_index=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="", param_index=-2)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="", param_index=32768)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_request_read(seq=0, param_id="", param_index=True)  # type: ignore[arg-type]

    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="", param_value=1.0)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="A" * 17, param_value=1.0)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=float("inf"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=10**400)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=1.0, param_type=0)
    with pytest.raises(bridge.FrameError):
        bridge.encode_param_value(seq=0, param_id="TEST", param_value=1.0, param_type=11)

    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, airspeed=-0.1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, groundspeed=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, alt=float("inf"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, climb=10**400)
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, heading=40000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, throttle=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_vfr_hud(seq=0, throttle=True)  # type: ignore[arg-type]

    with pytest.raises(bridge.FrameError):
        bridge.encode_power_status(seq=0, vcc=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_power_status(seq=0, vcc=70000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_power_status(seq=0, vservo=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_power_status(seq=0, flags=70000)

    # Byte-exact pymavlink parity when pymavlink is installed (e.g. /tmp/sitl-venv).
    try:
        from pymavlink.dialects.v20 import common as m2_common
    except ImportError:
        return

    mav = m2_common.MAVLink(None, srcSystem=1, srcComponent=1)
    mav.seq = 1
    assert mav.param_request_read_encode(1, 1, b"ARMING_CHECK", -1).pack(mav) == raw_prr_short
    mav.seq = 2
    assert mav.param_request_read_encode(1, 1, b"SIM_GPS_NUMSATS1", -1).pack(mav) == raw_prr_16
    mav.seq = 3
    assert mav.param_request_read_encode(1, 1, b"", 42).pack(mav) == raw_prr_idx
    mav.seq = 4
    assert (
        mav.param_value_encode(
            b"ARMING_CHECK", 1.0, m2_common.MAV_PARAM_TYPE_INT32, 1200, 17
        ).pack(mav)
        == raw_pv
    )
    mav.seq = 5
    assert mav.vfr_hud_encode(1.5, 2.25, 180, 45, 5.5, -0.25).pack(mav) == raw_vfr
    mav.seq = 6
    assert (
        mav.power_status_encode(5000, 0, m2_common.MAV_POWER_STATUS_BRICK_VALID).pack(mav)
        == raw_pwr
    )


def test_wave13_adapter_param_vfr_power_snapshots_and_signing() -> None:
    clock = Clock(50.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        system_id=250,
        component_id=190,
        target_system=1,
        target_component=1,
        stale_after_s=2.0,
    )

    # Outbound request_param_read validation and wire output.
    adapter.request_param_read("ARMING_CHECK")
    adapter.request_param_read(param_index=7)
    assert len(transport.sent) == 2
    f0 = bridge.decode_frame(transport.sent[0])
    f1 = bridge.decode_frame(transport.sent[1])
    assert f0.msgid == bridge.MSG_PARAM_REQUEST_READ
    assert f0.sysid == 250 and f0.compid == 190
    assert f0.fields["target_system"] == 1 and f0.fields["target_component"] == 1
    assert f0.fields["param_index"] == -1
    assert f0.fields["param_id"].rstrip(b"\x00") == b"ARMING_CHECK"
    assert f1.fields["param_index"] == 7
    assert f1.fields["param_id"] == b"\x00" * 16

    with pytest.raises(bridge.FrameError):
        adapter.request_param_read("")
    with pytest.raises(bridge.FrameError):
        adapter.request_param_read("ARMING_CHECK", param_index=0)
    with pytest.raises(bridge.FrameError):
        adapter.request_param_read("X" * 17)
    with pytest.raises(bridge.FrameError):
        adapter.request_param_read(param_index=True)  # type: ignore[arg-type]

    # Wrong sysid/compid ignored fail-closed.
    transport.inbox.extend(
        [
            bridge.encode_param_value(seq=0, param_id="ARMING_CHECK", param_value=1.0, sysid=2, compid=1),
            bridge.encode_param_value(seq=1, param_id="ARMING_CHECK", param_value=1.0, sysid=1, compid=190),
            bridge.encode_vfr_hud(seq=2, groundspeed=2.0, alt=5.0, sysid=2, compid=1),
            bridge.encode_power_status(seq=3, vcc=5000, flags=1, sysid=1, compid=190),
        ]
    )
    adapter.poll()
    assert adapter.param_value("ARMING_CHECK") is None
    assert adapter.param_values() == {}
    assert adapter.param_value_fresh("ARMING_CHECK") is False
    assert adapter.vfr_hud() is None
    assert adapter.vfr_hud_fresh() is False
    assert adapter.power_status() is None
    assert adapter.power_status_fresh() is False

    # Valid autopilot frames (including exact 16-byte non-NUL param_id).
    transport.inbox.extend(
        [
            bridge.encode_param_value(
                seq=4,
                param_id="0123456789ABCDEF",
                param_value=30.0,
                param_type=bridge.MAV_PARAM_TYPE_REAL32,
                param_count=1000,
                param_index=12,
            ),
            bridge.encode_vfr_hud(
                seq=5, airspeed=1.2, groundspeed=2.4, heading=90, throttle=52, alt=6.5, climb=0.5
            ),
            bridge.encode_power_status(
                seq=6,
                vcc=5000,
                vservo=5150,
                flags=(
                    bridge.MAV_POWER_STATUS_BRICK_VALID
                    | bridge.MAV_POWER_STATUS_SERVO_VALID
                    | bridge.MAV_POWER_STATUS_USB_CONNECTED
                ),
            ),
        ]
    )
    adapter.poll()
    pv = adapter.param_value("0123456789ABCDEF")
    assert pv is not None
    assert pv.param_id == "0123456789ABCDEF"
    assert pv.param_value == pytest.approx(30.0)
    assert pv.param_type == bridge.MAV_PARAM_TYPE_REAL32
    assert pv.param_count == 1000 and pv.param_index == 12
    assert pv.updated_s == 50.0
    assert adapter.param_value_fresh("0123456789ABCDEF") is True

    hud = adapter.vfr_hud()
    assert hud is not None
    assert hud.airspeed_mps == pytest.approx(1.2, rel=1e-6)
    assert hud.groundspeed_mps == pytest.approx(2.4, rel=1e-6)
    assert hud.heading_deg == 90 and hud.throttle_pct == 52
    assert hud.alt_m == pytest.approx(6.5) and hud.climb_mps == pytest.approx(0.5)
    assert adapter.vfr_hud_fresh() is True

    ps = adapter.power_status()
    assert ps is not None
    assert ps.vcc_mv == 5000 and ps.vcc_v == pytest.approx(5.0)
    assert ps.vservo_mv == 5150 and ps.vservo_v == pytest.approx(5.15)
    assert ps.brick_valid is True and ps.servo_valid is True and ps.usb_connected is True
    assert ps.periph_overcurrent is False and ps.periph_hipower_overcurrent is False
    assert ps.changed is False
    assert adapter.power_status_fresh() is True

    # PowerStatus vcc_v / vservo_v return None on 0 or UINT16_UNKNOWN (65535).
    for bad_mv in (0, bridge.UINT16_UNKNOWN):
        snap = bridge.PowerStatus(vcc_mv=bad_mv, vservo_mv=bad_mv, flags=0, updated_s=50.0)
        assert snap.vcc_v is None and snap.vservo_v is None

    # Non-finite wire PARAM_VALUE / VFR_HUD and empty param_id are rejected without clobbering.
    clock.t = 51.0
    bad_pv_nan = frame_with(
        bridge.MSG_PARAM_VALUE,
        struct.pack("<fHH16sB", float("nan"), 10, 0, b"0123456789ABCDEF", 9),
        seq=7,
        crc_extra=bridge.CRC_EXTRA[bridge.MSG_PARAM_VALUE],
    )
    bad_pv_empty = frame_with(
        bridge.MSG_PARAM_VALUE,
        struct.pack("<fHH16sB", 1.0, 10, 0, b"\x00" * 16, 9),
        seq=8,
        crc_extra=bridge.CRC_EXTRA[bridge.MSG_PARAM_VALUE],
    )
    bad_vfr_inf = frame_with(
        bridge.MSG_VFR_HUD,
        struct.pack("<ffffhH", 0.0, float("inf"), 5.0, 0.0, 0, 0),
        seq=9,
        crc_extra=bridge.CRC_EXTRA[bridge.MSG_VFR_HUD],
    )
    transport.inbox.extend([bad_pv_nan, bad_pv_empty, bad_vfr_inf])
    adapter.poll()
    assert adapter.param_value("0123456789ABCDEF") == pv
    assert len(adapter.param_values()) == 1
    assert adapter.vfr_hud() == hud

    # Freshness expiration & bad max_age_s validation.
    assert adapter.param_value_fresh("0123456789ABCDEF", max_age_s=2.0, now=52.0) is True
    assert adapter.param_value_fresh("0123456789ABCDEF", max_age_s=2.0, now=52.01) is False
    assert adapter.vfr_hud_fresh(max_age_s=1.0, now=51.0) is True
    assert adapter.vfr_hud_fresh(max_age_s=1.0, now=51.01) is False
    assert adapter.power_status_fresh(max_age_s=1.0, now=51.0) is True
    assert adapter.power_status_fresh(max_age_s=1.0, now=51.01) is False
    for bad_age in (0.0, -1.0, True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            adapter.param_value_fresh("0123456789ABCDEF", max_age_s=bad_age)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            adapter.vfr_hud_fresh(max_age_s=bad_age)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            adapter.power_status_fresh(max_age_s=bad_age)  # type: ignore[arg-type]

    # Param cache is bounded (never grows past 4096).
    seq = 10
    for i in range(4110):
        transport.inbox.append(
            bridge.encode_param_value(
                seq=seq % 256,
                param_id=f"P{i:05d}",
                param_value=float(i),
                param_type=bridge.MAV_PARAM_TYPE_REAL32,
                param_count=4110,
                param_index=i,
            )
        )
        seq += 1
        if len(transport.inbox) >= 64:
            adapter.poll()
    if transport.inbox:
        adapter.poll()
    cached = adapter.param_values()
    assert len(cached) <= 4096
    assert "P04109" in cached

    # Signing: unsigned frames rejected, signed request_param_read and telemetry accepted.
    key = b"\x88" * 32
    ap_sign = bridge.MavlinkSigning(key, link_id=1, initial_timestamp=30000)
    gcs_sign = bridge.MavlinkSigning(key, link_id=2, initial_timestamp=30000)
    t_sig = FakeTransport()
    a_sig = bridge.MavlinkAdapter(t_sig, clock=Clock(10.0), signing=gcs_sign)
    a_sig.request_param_read("FENCE_ENABLE")
    assert a_sig.frames_signed_sent == 1
    f_sent = bridge.decode_frame(t_sig.sent[0], signing=gcs_sign.derive_link(2, initial_timestamp=30000))
    assert f_sent.msgid == bridge.MSG_PARAM_REQUEST_READ and f_sent.signed is True

    t_sig.inbox.extend(
        [
            bridge.encode_param_value(seq=0, param_id="FENCE_ENABLE", param_value=1.0),
            bridge.encode_vfr_hud(seq=1, alt=5.0),
            bridge.encode_power_status(seq=2, vcc=5000, flags=1),
        ]
    )
    a_sig.poll()
    assert a_sig.signature_error_count == 3
    assert a_sig.param_value("FENCE_ENABLE") is None
    assert a_sig.vfr_hud() is None
    assert a_sig.power_status() is None

    t_sig.inbox.extend(
        [
            bridge.encode_param_value(seq=3, param_id="FENCE_ENABLE", param_value=1.0, signing=ap_sign),
            bridge.encode_vfr_hud(seq=4, alt=5.0, signing=ap_sign),
            bridge.encode_power_status(seq=5, vcc=5000, flags=1, signing=ap_sign),
        ]
    )
    a_sig.poll()
    assert a_sig.param_value("FENCE_ENABLE") is not None
    assert a_sig.vfr_hud() is not None
    assert a_sig.power_status() is not None

    a_sig.close()
    with pytest.raises(bridge.MavlinkError, match="closed"):
        a_sig.request_param_read("FENCE_ENABLE")


def test_wave13_recording_capture_json_and_replay_transport() -> None:
    assert bridge.CAPTURE_SCHEMA == "follow-me-mavlink-capture/1"
    assert bridge.DEFAULT_MAX_CAPTURED_FRAMES == 50_000

    # CapturedFrame strict validation.
    valid_hb = bridge.encode_heartbeat(seq=0)
    cf = bridge.CapturedFrame(t_s=0.0, direction="in", data=valid_hb)
    assert cf.t_s == 0.0 and cf.direction == "in" and cf.data == valid_hb
    for bad_t in (-0.1, True, float("nan"), float("inf"), 10**400, "0.0"):
        with pytest.raises(ValueError):
            bridge.CapturedFrame(t_s=bad_t, direction="in", data=valid_hb)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        bridge.CapturedFrame(t_s=0.0, direction="rx", data=valid_hb)
    with pytest.raises(ValueError):
        bridge.CapturedFrame(t_s=0.0, direction="in", data=bytearray(valid_hb))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        bridge.CapturedFrame(t_s=0.0, direction="in", data=b"")
    with pytest.raises(ValueError):
        bridge.CapturedFrame(t_s=0.0, direction="in", data=b"\x00" * (bridge.MAX_FRAME_LEN + 1))

    # RecordingTransport delegation, monotonic clamping, bounded eviction, failed-send protection.
    class _DiagTransport(FakeTransport):
        def __init__(self) -> None:
            super().__init__()
            self.local_address = ("127.0.0.1", 14550)
            self.peer: tuple[str, int] | None = ("127.0.0.1", 14551)
            self.link_state = "peer_seen"
            self.source_rejected = 2
            self.transport_errors = 1
            self.last_error: str | None = "demo"
            self.closed = False
            self.fail_next_send = False

        def send(self, datagram: bytes) -> None:
            if self.fail_next_send:
                self.fail_next_send = False
                raise OSError("simulated send error")
            super().send(datagram)

        def close(self) -> None:
            self.closed = True
            self.link_state = "closed"

    clk = Clock(100.0)
    inner = _DiagTransport()
    with bridge.RecordingTransport(inner, max_frames=4, clock=clk) as rec:
        assert rec.inner is inner
        assert rec.local_address == ("127.0.0.1", 14550)
        assert rec.peer == ("127.0.0.1", 14551)
        assert rec.link_state == "peer_seen"
        assert rec.source_rejected == 2
        assert rec.transport_errors == 1
        assert rec.last_error == "demo"

        inner.inbox.append(bridge.encode_heartbeat(seq=0))
        clk.t = 100.5
        assert len(rec.poll()) == 1
        # Clock jitter backwards clamps monotonically to previous t_s (0.5).
        clk.t = 100.2
        rec.send(bridge.encode_param_request_read(seq=0, param_id="ARMING_CHECK"))
        # Failed inner send does NOT record a phantom outbound frame.
        inner.fail_next_send = True
        with pytest.raises(OSError):
            rec.send(bridge.encode_param_request_read(seq=1, param_id="FENCE_ENABLE"))
        assert rec.frame_count == 2 and rec.frames_dropped == 0
        f_list = rec.frames()
        assert [f.direction for f in f_list] == ["in", "out"]
        assert f_list[0].t_s == pytest.approx(0.5)
        assert f_list[1].t_s == pytest.approx(0.5)

        # Bounded deque evicts oldest and counts frames_dropped.
        for s in range(1, 5):
            clk.t = 100.5 + 0.1 * s
            inner.inbox.append(bridge.encode_heartbeat(seq=s))
            rec.poll()
        assert rec.frame_count == 4 and rec.frames_dropped == 2

        # Non-finite clock rejected fail-closed.
        clk.t = float("nan")
        with pytest.raises(bridge.MavlinkError, match="finite"):
            rec.send(bridge.encode_heartbeat(seq=9))
        clk.t = 101.0
        rec.clear()
        assert rec.frame_count == 0 and rec.frames_dropped == 0
    assert inner.closed is True and rec.link_state == "closed"
    assert rec.poll() == []
    with pytest.raises(bridge.MavlinkError, match="closed"):
        rec.send(valid_hb)

    # Privacy detection & stripping across GPS_RAW_INT (24), GLOBAL_POSITION_INT (33), HOME_POSITION (242).
    sample_frames = (
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0)),
        bridge.CapturedFrame(0.1, "in", bridge.encode_gps_raw_int(seq=1, fix_type=3, lat=-353632610, lon=1491652300, satellites_visible=10, eph=121, h_acc=300)),
        bridge.CapturedFrame(0.2, "in", bridge.encode_global_position_int(seq=2, lat=-353632610, lon=1491652300)),
        bridge.CapturedFrame(0.3, "in", bridge.encode_home_position(seq=3, latitude=-353632610, longitude=1491652300)),
        bridge.CapturedFrame(0.4, "in", bridge.encode_vfr_hud(seq=4, alt=5.0, groundspeed=1.5)),
        bridge.CapturedFrame(0.5, "in", bridge.encode_power_status(seq=5, vcc=5000, flags=1)),
        bridge.CapturedFrame(0.6, "out", bridge.encode_param_request_read(seq=0, param_id="ARMING_CHECK")),
        bridge.CapturedFrame(0.7, "in", bridge.encode_param_value(seq=6, param_id="ARMING_CHECK", param_value=1.0, param_type=bridge.MAV_PARAM_TYPE_INT32)),
    )
    exported = bridge.export_capture_dict(sample_frames, metadata={"scenario": "unit_test"})
    assert exported["schema"] == bridge.CAPTURE_SCHEMA
    assert exported["synthetic"] is True
    assert exported["flight_ready"] is False
    assert exported["frame_count"] == 8
    assert exported["inbound_count"] == 7
    assert exported["outbound_count"] == 1
    assert exported["contains_global_position_frames"] is True
    assert exported["stripped_global_position_frames"] == 0

    stripped = bridge.export_capture_dict(sample_frames, strip_global_position_frames=True)
    assert stripped["frame_count"] == 5
    assert stripped["contains_global_position_frames"] is False
    assert stripped["stripped_global_position_frames"] == 3

    raw_json = bridge.dumps_capture_json(sample_frames, metadata={"tag": "roundtrip"})
    reloaded = bridge.loads_capture_json(raw_json)
    assert reloaded == sample_frames

    # Strict loads_capture_json rejection cases.
    with pytest.raises(ValueError):
        bridge.loads_capture_json(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        bridge.loads_capture_json('{"schema":"follow-me-mavlink-capture/1","t":NaN}')
    bad_schema = dict(exported, schema="wrong/1")
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_schema))
    bad_flight_ready = dict(exported, flight_ready=True)
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_flight_ready))
    bad_count = dict(exported, frame_count=99)
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_count))
    bad_privacy = dict(exported, contains_global_position_frames=False)
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_privacy))
    with pytest.raises(ValueError):
        bridge.loads_capture_json(raw_json, max_frames=3)
    non_mono = copy.deepcopy(exported)
    non_mono["frames"][1]["t_s"] = 0.05
    non_mono["frames"][0]["t_s"] = 0.2
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(non_mono), strict_monotonic=True)
    loaded_non_mono = bridge.loads_capture_json(json.dumps(non_mono), strict_monotonic=False)
    assert len(loaded_non_mono) == 8
    bad_hex = copy.deepcopy(exported)
    bad_hex["frames"][0]["hex"] = "fd 09"
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_hex))
    bad_dir = copy.deepcopy(exported)
    bad_dir["frames"][0]["direction"] = "sideways"
    with pytest.raises(ValueError):
        bridge.loads_capture_json(json.dumps(bad_dir))

    # Deterministic offline ReplayTransport -> MavlinkAdapter end-to-end replay.
    with bridge.ReplayTransport(reloaded) as replay:
        assert replay.link_state == "no_peer"
        assert replay.source_rejected == 0
        assert replay.transport_errors == 0
        assert replay.last_error is None
        assert replay.remaining_inbound == 7
        assert replay.exhausted is False
        assert replay.next_inbound_t_s == pytest.approx(0.0)
        adapter_r = bridge.MavlinkAdapter(
            replay, clock=replay.now, heartbeat_interval_s=None, stale_after_s=2.0
        )
        assert adapter_r.poll() == 1  # t=0.0 heartbeat only
        assert replay.link_state == "peer_seen"
        assert replay.remaining_inbound == 6
        assert replay.next_inbound_t_s == pytest.approx(0.1)

        replay.advance_to(0.5)
        assert adapter_r.poll() == 5  # GPS, GLOBAL_POS, HOME, VFR_HUD, POWER_STATUS
        assert adapter_r.gps_raw() is not None and adapter_r.gps_raw().satellites_visible == 10
        assert adapter_r.vfr_hud() is not None and adapter_r.vfr_hud().alt_m == pytest.approx(5.0)
        assert adapter_r.power_status() is not None and adapter_r.power_status().vcc_v == pytest.approx(5.0)

        adapter_r.request_param_read("ARMING_CHECK")
        assert len(replay.sent_frames) == 1
        assert replay.sent_frames[0].direction == "out"
        assert replay.sent_frames[0].t_s == pytest.approx(0.5)

        replay.step(0.25)
        assert adapter_r.poll() == 1  # t=0.7 PARAM_VALUE
        assert replay.exhausted is True and replay.next_inbound_t_s is None
        pv_r = adapter_r.param_value("ARMING_CHECK")
        assert pv_r is not None and pv_r.param_value == pytest.approx(1.0)
        assert adapter_r.framing_error_count == 0

        with pytest.raises(ValueError):
            replay.advance_to(0.1)  # backwards
        with pytest.raises(ValueError):
            replay.step(-0.1)
    assert replay.link_state == "closed"
    assert replay.poll() == []
    with pytest.raises(bridge.MavlinkError, match="closed"):
        replay.send(valid_hb)

    # ReplayTransport with external clock forbids manual advance_to/step.
    ext_clk = Clock(0.0)
    ext_replay = bridge.ReplayTransport(reloaded, clock=ext_clk)
    with pytest.raises(bridge.MavlinkError):
        ext_replay.advance_to(1.0)
    with pytest.raises(bridge.MavlinkError):
        ext_replay.step(0.5)
    assert len(ext_replay.poll()) == 1
    ext_clk.t = 1.0
    assert len(ext_replay.poll()) == 6
    assert ext_replay.exhausted is True


def passing_param_audit_replay_observation(harness: types.ModuleType) -> object:
    return harness.ParamAuditReplayObservation(
        modes_available=True,
        guided_custom_mode=4,
        rtl_custom_mode=6,
        interval_acks_accepted=True,
        ground_landed_state_seen=True,
        audited_params_ok=True,
        audited_param_count=7,
        param_index_read_ok=True,
        vfr_hud_received=True,
        vfr_hud_airborne_throttle_ok=True,
        power_status_received=True,
        board_voltage_v=5.0,
        board_voltage_pass_ok=True,
        board_voltage_clamp_ok=True,
        checked_arm_accepted=True,
        in_air_landed_state_seen=True,
        baseline_supervised_pass=True,
        sim_gps_numsats_set=True,
        sats_low_clamped=True,
        sats_low_observed=7,
        sim_gps_numsats_restored=True,
        sats_restored_passed=True,
        sim_gps_acc_set=True,
        h_acc_high_clamped=True,
        h_acc_high_observed_m=3.5,
        sim_gps_acc_restored=True,
        h_acc_restored_passed=True,
        live_hdop_observed=1.21,
        hdop_pass_ok=True,
        hdop_clamp_ok=True,
        altitude_before_rtl_m=5.0,
        rtl_ack_accepted=True,
        rtl_mode_gcs=True,
        rtl_mode_adapter=True,
        rtl_mode_stays_rtl=True,
        gcs_rtl_mode_exited=False,
        min_altitude_m=0.05,
        final_altitude_m=0.05,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        armed_last=False,
        gcs_rearmed_after_disarm=False,
        gcs_disarmed=True,
        adapter_disarmed=True,
        disarm_s=15.0,
        no_fence_breach=True,
        captured_frame_count=1200,
        captured_frames_dropped=0,
        capture_json_roundtrip_ok=True,
        privacy_strip_ok=True,
        replay_params_matched=True,
        replay_vfr_and_power_matched=True,
        replay_degraded_gnss_observed=True,
        replay_audit_parity_exact=True,
        replay_framing_errors=0,
        replay_disarmed_final=True,
        audit_privacy_no_lat_lon=True,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=25,
        adapter_decode_counter_consistent=True,
    )


def test_wave13_harness_param_audit_replay_params_and_evaluator(tmp_path: Path) -> None:
    harness = load_harness()
    assert "param_audit_replay" in harness.SCENARIOS
    assert harness.parse_args(["--scenario", "param_audit_replay"]).scenario == "param_audit_replay"
    # SR1_EXTRA2 and SR1_EXTRA3 MUST stay absent/0 across ALL scenarios!
    for sc in harness.SCENARIOS:
        lines = harness.param_lines(sc)
        assert not any(line.startswith("SR1_EXTRA2") for line in lines), sc
        assert not any(line.startswith("SR1_EXTRA3") for line in lines), sc

    par_lines = harness.param_lines("param_audit_replay")
    assert any(line == "ARMING_CHECK 1" for line in par_lines)
    assert any(line == "FENCE_ENABLE 1" for line in par_lines)
    assert any(line == "SR1_EXT_STAT 2" for line in par_lines)
    expected = harness.param_audit_replay_expected()
    assert expected["FENCE_RADIUS"] == 30.0
    assert harness.param_audit_replay_param_mismatches(dict(expected)) == []
    bad = dict(expected)
    bad["FENCE_RADIUS"] = 10.0
    assert harness.param_audit_replay_param_mismatches(bad)

    report = harness.Report()
    report.scenario = "param_audit_replay"
    report.report_path = tmp_path / "param_audit_replay_report.json"
    obs = passing_param_audit_replay_observation(harness)
    assert harness.evaluate_param_audit_replay_observation(report, obs) is True
    assert all(report.checks.values())
    assert report.non_fatal == set()
    report.write()
    payload = json.loads(report.report_path.read_text(encoding="utf-8"))
    assert payload["pass"] is True
    assert payload["scenario"] == "param_audit_replay"


@pytest.mark.parametrize(
    ("field", "value", "check"),
    [
        ("audited_params_ok", False, "par_serial1_param_audit"),
        ("param_index_read_ok", False, "par_serial1_param_audit"),
        ("vfr_hud_received", False, "par_vfr_hud_live"),
        ("power_status_received", False, "par_power_status_and_voltage_bracket"),
        ("board_voltage_v", 4.0, "par_power_status_and_voltage_bracket"),
        ("board_voltage_clamp_ok", False, "par_power_status_and_voltage_bracket"),
        ("baseline_supervised_pass", False, "par_baseline_supervised_pass"),
        ("sats_low_clamped", False, "par_gps_sats_gate"),
        ("sats_low_observed", 10, "par_gps_sats_gate"),
        ("h_acc_high_clamped", False, "par_gps_h_acc_gate"),
        ("h_acc_high_observed_m", 0.5, "par_gps_h_acc_gate"),
        ("hdop_clamp_ok", False, "par_gps_hdop_bracket"),
        ("rtl_ack_accepted", False, "par_rtl_ack_accepted"),
        ("gcs_rtl_mode_exited", True, "par_rtl_mode_confirmed"),
        ("no_fence_breach", False, "par_no_fence_breach"),
        ("captured_frames_dropped", 1, "par_capture_json_and_privacy_strip"),
        ("privacy_strip_ok", False, "par_capture_json_and_privacy_strip"),
        ("replay_params_matched", False, "par_replay_telemetry_parity"),
        ("replay_degraded_gnss_observed", False, "par_replay_telemetry_parity"),
        ("replay_audit_parity_exact", False, "par_replay_audit_parity_exact"),
        ("replay_framing_errors", 1, "par_replay_framing_errors_zero"),
        ("audit_privacy_no_lat_lon", False, "par_audit_privacy_no_lat_lon"),
        ("adapter_framing_errors_delta", 1, "par_adapter_framing_errors_zero"),
    ],
)
def test_wave13_harness_param_audit_replay_evaluation_fails_closed(
    field: str, value: object, check: str
) -> None:
    harness = load_harness()
    obs = copy.copy(passing_param_audit_replay_observation(harness))
    setattr(obs, field, value)
    report = harness.Report()
    assert harness.evaluate_param_audit_replay_observation(report, obs) is False
    assert report.checks[check] is False


def _mavlink_v1_frame(msgid: int, payload: bytes, *, seq: int = 0, sysid: int = 1, compid: int = 1) -> bytes:
    """Minimal syntactically framed MAVLink 1 (0xFE) packet for capture/strip boundary tests."""
    return bytes([0xFE, len(payload), seq & 0xFF, sysid & 0xFF, compid & 0xFF, msgid & 0xFF]) + payload + b"\x00\x00"


def test_wave13_round1_privacy_strip_multiframe_and_mavlink_v1() -> None:
    hb = bridge.encode_heartbeat(seq=0)
    gps = bridge.encode_gps_raw_int(seq=1, fix_type=3, lat=374219980, lon=-1220840000)
    gpos = bridge.encode_global_position_int(seq=2, lat=374219980, lon=-1220840000)
    home = bridge.encode_home_position(seq=3, latitude=374219980, longitude=-1220840000)
    signing = bridge.MavlinkSigning(b"\x33" * 32, link_id=1, initial_timestamp=5000)
    signed_hb = bridge.encode_heartbeat(seq=4, signing=signing)

    # Concatenated MAVLink 2 datagrams (non-global first, global second).
    concat_v2_gps = hb + gps
    concat_v2_gpos = hb + gpos
    concat_v2_signed_home = signed_hb + home
    # Truncated MAVLink 2 global-position frame (header present, payload cut short).
    trunc_v2_gps = gps[: bridge.HEADER_LEN + 2]
    # MAVLink 1 (0xFE) global-position frames (single, concatenated, and truncated) + non-global v1.
    v1_hb = _mavlink_v1_frame(bridge.MSG_HEARTBEAT, b"\x00" * 9, seq=0)
    v1_gps = _mavlink_v1_frame(bridge.MSG_GPS_RAW_INT, b"\x00" * 30, seq=1)
    v1_gpos = _mavlink_v1_frame(bridge.MSG_GLOBAL_POSITION_INT, b"\x00" * 28, seq=2)
    v1_home = _mavlink_v1_frame(bridge.MSG_HOME_POSITION, b"\x00" * 52, seq=3)
    concat_v1 = v1_hb + v1_gps
    trunc_v1_gpos = v1_gpos[:7]

    frames = (
        bridge.CapturedFrame(0.0, "in", hb),
        bridge.CapturedFrame(0.1, "in", v1_hb),
        bridge.CapturedFrame(0.2, "in", concat_v2_gps),
        bridge.CapturedFrame(0.3, "in", concat_v2_gpos),
        bridge.CapturedFrame(0.4, "in", concat_v2_signed_home),
        bridge.CapturedFrame(0.5, "in", trunc_v2_gps),
        bridge.CapturedFrame(0.6, "in", v1_gps),
        bridge.CapturedFrame(0.7, "in", v1_gpos),
        bridge.CapturedFrame(0.8, "in", v1_home),
        bridge.CapturedFrame(0.9, "in", concat_v1),
        bridge.CapturedFrame(1.0, "in", trunc_v1_gpos),
    )

    # Without stripping, every global-position variant must set contains_global_position_frames=True.
    for risky in frames[2:]:
        d = bridge.export_capture_dict((risky,), strip_global_position_frames=False)
        assert d["contains_global_position_frames"] is True
        # Lying contains_global_position_frames=False must be rejected by loads_capture_json.
        d_lie = dict(d)
        d_lie["contains_global_position_frames"] = False
        with pytest.raises(ValueError, match="contains_global_position_frames"):
            bridge.loads_capture_json(json.dumps(d_lie))

    # Non-global MAVLink 1 + MAVLink 2 frames are NOT falsely flagged.
    clean = bridge.export_capture_dict((frames[0], frames[1]), strip_global_position_frames=False)
    assert clean["contains_global_position_frames"] is False

    # Stripping removes all 9 global-position datagrams and keeps only the 2 heartbeats.
    stripped = bridge.export_capture_dict(frames, strip_global_position_frames=True)
    assert stripped["contains_global_position_frames"] is False
    assert stripped["stripped_global_position_frames"] == 9
    assert stripped["frame_count"] == 2
    reloaded = bridge.loads_capture_json(json.dumps(stripped))
    assert reloaded == (frames[0], frames[1])


def test_wave13_round1_param_id_str_nul_and_request_param_read_edges() -> None:
    # Trailing or embedded NUL in str param_id MUST be rejected everywhere.
    with pytest.raises(bridge.FrameError, match="NUL"):
        bridge.encode_param_request_read(seq=0, param_id="ARMING_CHECK\x00")
    with pytest.raises(bridge.FrameError, match="NUL"):
        bridge.encode_param_request_read(seq=0, param_id="\x00", param_index=0)
    with pytest.raises(bridge.FrameError, match="NUL"):
        bridge.encode_param_value(seq=0, param_id="FENCE_RADIUS\x00", param_value=30.0)

    # NUL-padded wire bytes buffers remain accepted by raw encoders.
    raw_req = bridge.encode_param_request_read(seq=0, param_id=b"FENCE_RADIUS\x00\x00\x00\x00")
    assert bridge.decode_frame(raw_req).msgid == bridge.MSG_PARAM_REQUEST_READ
    raw_val = bridge.encode_param_value(seq=1, param_id=b"FENCE_RADIUS\x00\x00\x00\x00", param_value=30.0)
    assert bridge.decode_frame(raw_val).msgid == bridge.MSG_PARAM_VALUE

    # Adapter cache lookup / freshness / request_param_read reject NUL str rather than silently missing.
    t = FakeTransport()
    clk = Clock(10.0)
    ad = bridge.MavlinkAdapter(t, clock=clk, heartbeat_interval_s=None)
    t.inbox.append(raw_val)
    ad.poll()
    assert ad.param_value("FENCE_RADIUS") is not None
    with pytest.raises(bridge.FrameError, match="NUL"):
        ad.param_value("FENCE_RADIUS\x00")
    with pytest.raises(bridge.FrameError, match="NUL"):
        ad.param_value_fresh("FENCE_RADIUS\x00")
    with pytest.raises(bridge.FrameError, match="NUL"):
        ad.request_param_read("FENCE_RADIUS\x00")
    with pytest.raises(bridge.FrameError, match="NUL"):
        ad.request_param_read("\x00", param_index=0)

    # Invalid now= on request_param_read is rejected before transmitting.
    for bad_now in (True, float("nan"), float("inf"), 10**400):
        with pytest.raises(bridge.MavlinkError, match="now"):
            ad.request_param_read("FENCE_RADIUS", now=bad_now)  # type: ignore[arg-type]
    assert t.sent == []

    # _seq preserved on no-peer MavlinkError and on local OSError.
    class _FailingSendTransport:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def send(self, datagram: bytes) -> None:
            raise self.exc

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            return []

    ad_nopeer = bridge.MavlinkAdapter(
        _FailingSendTransport(bridge.MavlinkError("no peer yet")),
        clock=Clock(1.0),
        heartbeat_interval_s=None,
    )
    seq_before = ad_nopeer._seq
    with pytest.raises(bridge.MavlinkError, match="no peer"):
        ad_nopeer.request_param_read("ARMING_CHECK")
    assert ad_nopeer._seq == seq_before

    ad_oserr = bridge.MavlinkAdapter(
        _FailingSendTransport(OSError("network unreachable")),
        clock=Clock(1.0),
        heartbeat_interval_s=None,
    )
    seq_before_os = ad_oserr._seq
    ad_oserr.request_param_read("ARMING_CHECK")
    assert ad_oserr._seq == seq_before_os
    assert ad_oserr.transport_error_count == 1


def test_wave13_round1_replay_external_clock_and_send_type_validation() -> None:
    hb = bridge.encode_heartbeat(seq=0)

    # ReplayTransport with only outbound frames starts exhausted with no_peer.
    rt_out_only = bridge.ReplayTransport((bridge.CapturedFrame(0.5, "out", hb),))
    assert rt_out_only.remaining_inbound == 0
    assert rt_out_only.exhausted is True
    assert rt_out_only.next_inbound_t_s is None
    assert rt_out_only.link_state == "no_peer"
    assert rt_out_only.poll() == []

    # Non-bytes datagram rejected with FrameError on BOTH ReplayTransport and RecordingTransport.
    for bad in (5, "hello", None, [1, 2, 3]):
        with pytest.raises(bridge.FrameError, match="bytes"):
            rt_out_only.send(bad)  # type: ignore[arg-type]
    assert rt_out_only.sent_frames == ()

    inner = FakeTransport()
    rec = bridge.RecordingTransport(inner, clock=Clock(0.0))
    for bad in (5, "hello", None, [1, 2, 3]):
        with pytest.raises(bridge.FrameError, match="bytes"):
            rec.send(bad)  # type: ignore[arg-type]
    assert inner.sent == []
    assert rec.frame_count == 0

    # ReplayTransport external clock: rejects negative, backward, bool, NaN, Inf, 10**400; normalizes -0.0.
    vals = iter([-0.0, 0.5, 1.0, 0.75])
    rt_clk = bridge.ReplayTransport((bridge.CapturedFrame(0.5, "in", hb),), clock=lambda: next(vals))
    t0 = rt_clk.now()
    assert t0 == 0.0 and math.copysign(1.0, t0) == 1.0
    assert len(rt_clk.poll()) == 1  # reads 0.5
    rt_clk.send(hb)  # reads 1.0
    assert rt_clk.sent_frames[0].t_s == 1.0
    with pytest.raises(bridge.MavlinkError, match="backwards"):
        rt_clk.now()  # reads 0.75 < 1.0

    for bad_val in (-0.1, float("nan"), float("inf"), True, 10**400):
        rt_bad = bridge.ReplayTransport((), clock=lambda v=bad_val: v)  # type: ignore[misc]
        with pytest.raises(bridge.MavlinkError):
            rt_bad.now()
        with pytest.raises(bridge.MavlinkError):
            rt_bad.send(hb)
        with pytest.raises(bridge.MavlinkError):
            rt_bad.poll()


def test_wave13_round1_capture_json_strict_hardening() -> None:
    hb = bridge.encode_heartbeat(seq=0)

    # -0.0 normalization in CapturedFrame and export metadata.
    cf_neg0 = bridge.CapturedFrame(-0.0, "in", hb)
    assert cf_neg0.t_s == 0.0 and math.copysign(1.0, cf_neg0.t_s) == 1.0
    shared = {"tag": "ok", "zero": -0.0}
    d_shared = bridge.export_capture_dict((cf_neg0,), metadata={"a": shared, "b": shared})
    assert math.copysign(1.0, d_shared["metadata"]["a"]["zero"]) == 1.0  # type: ignore[index]

    # export_capture_dict rejects non-finite, non-JSON, non-str keys, and circular metadata (no RecursionError).
    for bad_meta in (
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": object()},
        {"x": {1, 2}},
        {1: "bad-key"},
    ):
        with pytest.raises(ValueError):
            bridge.export_capture_dict((cf_neg0,), metadata=bad_meta)  # type: ignore[arg-type]

    cyc_dict: dict[str, object] = {}
    cyc_dict["self"] = cyc_dict
    with pytest.raises(ValueError, match="circular"):
        bridge.export_capture_dict((cf_neg0,), metadata=cyc_dict)

    cyc_list: list[object] = []
    cyc_list.append(cyc_list)
    with pytest.raises(ValueError, match="circular"):
        bridge.export_capture_dict((cf_neg0,), metadata={"cycle": cyc_list})

    # loads_capture_json: reject 1e400 in metadata or t_s, 10**400 in t_s, bool t_s, duplicate keys,
    # odd/empty/oversized hex, and contradictory stripped_global_position_frames > 0 + contains=true.
    base_dict = bridge.export_capture_dict((cf_neg0,))
    base_json = json.dumps(base_dict)

    # 1e400 overflow float in metadata and in t_s.
    meta_overflow = base_json.replace('"metadata": {}', '"metadata": {"x": 1e400}')
    with pytest.raises(ValueError, match="non-finite"):
        bridge.loads_capture_json(meta_overflow)
    ts_overflow_f = base_json.replace('"t_s": 0.0', '"t_s": 1e400')
    with pytest.raises(ValueError, match="non-finite"):
        bridge.loads_capture_json(ts_overflow_f)
    ts_overflow_i = base_json.replace('"t_s": 0.0', f'"t_s": {"1" + "0" * 400}')
    with pytest.raises(ValueError, match="t_s"):
        bridge.loads_capture_json(ts_overflow_i)
    ts_bool = base_json.replace('"t_s": 0.0', '"t_s": true')
    with pytest.raises(ValueError, match="t_s"):
        bridge.loads_capture_json(ts_bool)

    # Duplicate JSON keys (root and nested).
    dup_root = '{"schema": "follow-me-mavlink-capture/1", ' + base_json[1:]
    with pytest.raises(ValueError, match="duplicate"):
        bridge.loads_capture_json(dup_root)
    dup_meta = base_json.replace('"metadata": {}', '"metadata": {"a": 1, "a": 2}')
    with pytest.raises(ValueError, match="duplicate"):
        bridge.loads_capture_json(dup_meta)

    # Odd-length, empty, non-hex, and oversized hex payloads.
    for bad_hex in ("", "abc", "zzzz", "aa" * (bridge.MAX_FRAME_LEN + 1)):
        d_bad = copy.deepcopy(base_dict)
        d_bad["frames"][0]["hex"] = bad_hex  # type: ignore[index]
        with pytest.raises(ValueError, match="hex"):
            bridge.loads_capture_json(json.dumps(d_bad))

    # Contradictory stripped_global_position_frames > 0 with contains_global_position_frames=True.
    gps_frame = bridge.CapturedFrame(0.0, "in", bridge.encode_gps_raw_int(seq=1))
    d_contradict = bridge.export_capture_dict((gps_frame,), strip_global_position_frames=False)
    d_contradict["stripped_global_position_frames"] = 1
    with pytest.raises(ValueError, match="contradicts"):
        bridge.loads_capture_json(json.dumps(d_contradict))


def test_wave13_round1_power_status_out_of_range_mv() -> None:
    for bad_mv in (-10, -1, 0, bridge.UINT16_UNKNOWN, bridge.UINT16_UNKNOWN + 1, 100000):
        ps = bridge.PowerStatus(vcc_mv=bad_mv, vservo_mv=bad_mv, flags=0, updated_s=1.0)
        assert ps.vcc_v is None
        assert ps.vservo_v is None
    ps_ok = bridge.PowerStatus(vcc_mv=5000, vservo_mv=4950, flags=0, updated_s=1.0)
    assert ps_ok.vcc_v == pytest.approx(5.0)
    assert ps_ok.vservo_v == pytest.approx(4.95)


def test_wave13_round1_harness_per_decision_parity_rejects_reordered_or_altered_steps() -> None:
    harness = load_harness()
    base_decisions = [
        {"seq": 1, "clamped": False, "kill_latched": False, "reasons": [], "safe_command": {"yaw": 0.0, "forward": 0.25, "climb": 0.0}},
        {"seq": 2, "clamped": True, "kill_latched": False, "reasons": ["gps_satellites_low"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
        {"seq": 3, "clamped": True, "kill_latched": False, "reasons": ["gps_h_acc_high"], "safe_command": {"yaw": 0.0, "forward": 0.0, "climb": 0.0}},
    ]
    live_audit = {
        "total_decisions": 3,
        "clamped_decisions": 2,
        "passed_decisions": 1,
        "kill_latched_decisions": 0,
        "reason_counts": {"gps_satellites_low": 1, "gps_h_acc_high": 1},
        "decisions": base_decisions,
    }
    assert harness.param_audit_replay_decisions_match(live_audit, copy.deepcopy(live_audit), 3) is True

    # Swapped clamp reasons across steps 2 and 3 (same aggregate counts, different per-step decisions!).
    swapped = copy.deepcopy(live_audit)
    swapped["decisions"][1]["reasons"] = ["gps_h_acc_high"]
    swapped["decisions"][2]["reasons"] = ["gps_satellites_low"]
    assert harness.param_audit_replay_decisions_match(live_audit, swapped, 3) is False

    # Altered safe_command on step 1 (same aggregate counts/reasons, different output command!).
    altered_cmd = copy.deepcopy(live_audit)
    altered_cmd["decisions"][0]["safe_command"]["forward"] = 0.1
    assert harness.param_audit_replay_decisions_match(live_audit, altered_cmd, 3) is False


def test_wave14_harness_export_flags_parse_args_and_fail_closed(tmp_path: Path) -> None:
    harness = load_harness()
    cap_out = tmp_path / "capture.json"
    audit_out = tmp_path / "live-audit.json"

    # Valid combinations on param_audit_replay
    args_all = harness.parse_args(
        [
            "--scenario",
            "param_audit_replay",
            "--capture-out",
            str(cap_out),
            "--capture-strip-global",
            "--audit-out",
            str(audit_out),
        ]
    )
    assert args_all.capture_out == str(cap_out)
    assert args_all.capture_strip_global is True
    assert args_all.audit_out == str(audit_out)

    args_default_flags = harness.parse_args(["--scenario", "param_audit_replay"])
    assert args_default_flags.capture_out is None
    assert args_default_flags.capture_strip_global is False
    assert args_default_flags.audit_out is None

    # --capture-out is universal across all scenarios (Wave 17), while --audit-out stays gated
    # to AUDIT_EXPORT_SCENARIOS and --capture-strip-global always requires --capture-out.
    args_default_cap = harness.parse_args(["--scenario", "default", "--capture-out", str(cap_out)])
    assert args_default_cap.capture_out == str(cap_out)
    assert args_default_cap.capture_strip_global is False
    assert args_default_cap.audit_out is None

    for bad_argv in (
        ["--scenario", "health_gates", "--audit-out", str(audit_out)],
        ["--scenario", "default", "--audit-out", str(audit_out)],
        ["--scenario", "default", "--capture-strip-global"],
        # --capture-strip-global requires --capture-out
        ["--scenario", "param_audit_replay", "--capture-strip-global"],
    ):
        with pytest.raises(SystemExit) as exc_info:
            harness.parse_args(bad_argv)
        assert exc_info.value.code == 2

    # Symlink target, symlink parent, and directory targets rejected (exit 2)
    sym_target = tmp_path / "sym.json"
    sym_target.symlink_to(tmp_path / "real.json")
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    for bad_path in (sym_target, sym_dir / "nested.json", real_dir):
        for flag in ("--capture-out", "--audit-out"):
            with pytest.raises(SystemExit) as exc_info:
                harness.parse_args(["--scenario", "param_audit_replay", flag, str(bad_path)])
            assert exc_info.value.code == 2


def test_wave14_harness_export_helpers_align_timestamps_and_write_atomically(tmp_path: Path) -> None:
    harness = load_harness()
    from follow_me import blackbox
    from follow_me import safety_supervisor as sup

    # Build a tiny live supervisor audit whose timestamps use raw monotonic offsets (e.g. 50000.0)
    # while captured frames use capture-relative t_s (0.5, 1.0).
    env = sup.SafetyEnvelope(max_radius_m=200.0, min_altitude_m=0.5, max_altitude_m=60.0)
    main_sup = sup.SafetySupervisor(env, record_decisions=True)
    pose = bridge.Pose(0.0, 0.0, 0.0)
    main_sup.filter(bridge.Command(0.0, 0.4, 0.0), pose, 5.0, False, timestamp_s=50_000.5)
    main_sup.filter(bridge.Command(0.0, 0.3, 0.0), pose, 5.0, False, timestamp_s=50_001.0)
    live_audit = main_sup.audit_summary(include_decisions=True)
    schedule = [(0.5, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))]

    exported_audit = harness.build_exportable_live_audit(live_audit, schedule)
    # Original live_audit is NOT mutated
    assert live_audit["decisions"][0]["timestamp_s"] == pytest.approx(50_000.5)
    assert exported_audit["decisions"][0]["timestamp_s"] == pytest.approx(0.5)
    assert exported_audit["decisions"][1]["timestamp_s"] == pytest.approx(1.0)
    assert exported_audit["total_decisions"] == 2
    assert exported_audit["passed_decisions"] == 2
    assert exported_audit["decisions"][0]["safe_command"] == live_audit["decisions"][0]["safe_command"]
    assert exported_audit["decisions"][1]["safe_command"] == live_audit["decisions"][1]["safe_command"]

    frames = (
        bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0, custom_mode=4, base_mode=0x89)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_local_position_ned(seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-5.0, vx=0.0, vy=0.0, vz=0.0)),
        bridge.CapturedFrame(0.0, "in", bridge.encode_altitude(seq=2, time_usec=0, altitude_relative=5.0, compid=190)),
        bridge.CapturedFrame(0.1, "in", bridge.encode_gps_raw_int(seq=3, fix_type=3, lat=263700000, lon=-801000000, satellites_visible=10)),
    )
    cap_raw = tmp_path / "cap_raw.json"
    cap_stripped = tmp_path / "cap_stripped.json"
    audit_path = tmp_path / "live_audit.json"

    harness.write_param_audit_replay_exports(
        captured_frames=frames,
        live_audit=live_audit,
        live_step_schedule=schedule,
        profile="copter-4.6.3",
        capture_out=cap_raw,
        capture_strip_global=False,
        audit_out=audit_path,
    )
    harness.write_param_audit_replay_exports(
        captured_frames=frames,
        live_audit=live_audit,
        live_step_schedule=schedule,
        profile="copter-4.6.3",
        capture_out=cap_stripped,
        capture_strip_global=True,
        audit_out=None,
    )

    # Raw capture keeps GPS frame; stripped capture removes it and reloads cleanly.
    raw_loaded = bridge.loads_capture_json(cap_raw.read_text(encoding="utf-8"))
    assert len(raw_loaded) == 4
    stripped_obj = json.loads(cap_stripped.read_text(encoding="utf-8"))
    assert stripped_obj["contains_global_position_frames"] is False
    assert stripped_obj["stripped_global_position_frames"] == 1
    assert len(bridge.loads_capture_json(cap_stripped.read_text(encoding="utf-8"))) == 3

    # Exported audit replays identically through blackbox evaluate + diff!
    replay_audit = blackbox.evaluate_capture(
        cap_raw,
        schedule_path=audit_path,
        max_radius_m=200.0,
        min_altitude_m=0.5,
        max_altitude_m=60.0,
        hover_speed_mps=1.0,
        include_decisions=True,
    )
    diff = blackbox.diff_audits(json.loads(audit_path.read_text(encoding="utf-8")), replay_audit)
    assert diff["identical"] is True

    # Symlink rejection inside write_param_audit_replay_exports itself
    sym_out = tmp_path / "sym_cap.json"
    sym_out.symlink_to(tmp_path / "other.json")
    with pytest.raises(ValueError, match="symlink"):
        harness.write_param_audit_replay_exports(
            captured_frames=frames,
            live_audit=live_audit,
            live_step_schedule=schedule,
            profile="copter-4.6.3",
            capture_out=sym_out,
        )

    # Verify SR1_EXTRA2 / SR1_EXTRA3 remain absent across all scenarios.
    for sc in harness.SCENARIOS:
        lines = harness.param_lines(sc)
        assert not any(line.startswith("SR1_EXTRA2") for line in lines), sc
        assert not any(line.startswith("SR1_EXTRA3") for line in lines), sc


def test_wave14_harness_fail_closed_export_audit_and_path_guards(tmp_path: Path) -> None:
    harness = load_harness()
    from follow_me import safety_supervisor as sup

    env = sup.SafetyEnvelope(max_radius_m=200.0, min_altitude_m=0.5, max_altitude_m=60.0)
    main_sup = sup.SafetySupervisor(env, record_decisions=True)
    pose = bridge.Pose(0.0, 0.0, 0.0)
    main_sup.filter(bridge.Command(0.0, 0.4, 0.0), pose, 5.0, False, timestamp_s=100.0)
    main_sup.filter(bridge.Command(0.0, 0.3, 0.0), pose, 5.0, False, timestamp_s=101.0)
    live_audit = main_sup.audit_summary(include_decisions=True)
    good_sched = [(0.5, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))]

    # Missing decisions, non-list decisions, dropped_decisions > 0 / bool, length mismatch
    no_dec = dict(live_audit)
    del no_dec["decisions"]
    with pytest.raises(ValueError, match="decisions"):
        harness.build_exportable_live_audit(no_dec, good_sched)

    with pytest.raises(ValueError, match="decisions"):
        harness.build_exportable_live_audit({**live_audit, "decisions": "not-a-list"}, good_sched)

    for bad_dropped in (1, True, "0"):
        with pytest.raises(ValueError, match="dropped_decisions"):
            harness.build_exportable_live_audit({**live_audit, "dropped_decisions": bad_dropped}, good_sched)

    with pytest.raises(ValueError, match="length"):
        harness.build_exportable_live_audit(live_audit, good_sched[:1])

    # Forbidden geo keys (top-level case-insensitive LAT and nested lon_deg) rejected fail-closed
    with pytest.raises(ValueError, match="forbidden geographic key"):
        harness.build_exportable_live_audit({**live_audit, "LAT": 26.37}, good_sched)
    with pytest.raises(ValueError, match="forbidden geographic key"):
        harness.build_exportable_live_audit(
            {**live_audit, "nested": {"lon_deg": -80.1}}, good_sched
        )

    # bool step_t, huge int 10**400, negative, NaN, and non-monotonic step_t
    for bad_sched in (
        [(True, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))],
        [(0.5, bridge.Command(0.0, 0.4, 0.0)), (10**400, bridge.Command(0.0, 0.3, 0.0))],
        [(-0.1, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))],
        [(float("nan"), bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))],
        [(1.5, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))],
    ):
        with pytest.raises(ValueError):
            harness.build_exportable_live_audit(live_audit, bad_sched)

    # nonexistent_sub/../sym.json must not create nonexistent_sub; trailing slash; collisions; empty string on non-par
    sym = tmp_path / "sym.json"
    sym.symlink_to(tmp_path / "real.json")
    nonexistent_sub = tmp_path / "nonexistent_sub"
    traversal = f"{nonexistent_sub}/../sym.json"
    real_sub = tmp_path / "real_sub"
    real_sub.mkdir()
    alias_a = tmp_path / "same.json"
    alias_b = f"{real_sub}/../same.json"
    hard_a = tmp_path / "hard_a.json"
    hard_b = tmp_path / "hard_b.json"
    hard_a.write_text("{}", encoding="utf-8")
    os.link(hard_a, hard_b)
    for bad_argv in (
        ["--scenario", "param_audit_replay", "--capture-out", traversal],
        ["--scenario", "param_audit_replay", "--audit-out", f"{tmp_path}/trailing/"],
        ["--scenario", "param_audit_replay", "--audit-out", f"{tmp_path}/sub/."],
        ["--scenario", "param_audit_replay", "--capture-out", str(alias_a), "--audit-out", str(alias_a)],
        ["--scenario", "param_audit_replay", "--capture-out", str(alias_a), "--audit-out", alias_b],
        ["--scenario", "param_audit_replay", "--capture-out", str(hard_a), "--audit-out", str(hard_b)],
        ["--scenario", "default", "--capture-out", ""],
        ["--scenario", "default", "--audit-out", ""],
    ):
        with pytest.raises(SystemExit) as exc_info:
            harness.parse_args(bad_argv)
        assert exc_info.value.code == 2
    assert not nonexistent_sub.exists()

    # Collisions (identical, alias, hardlink) and orphan capture_strip_global rejected directly
    same = tmp_path / "colliding.json"
    for cap_p, aud_p in ((same, same), (alias_a, Path(alias_b)), (hard_a, hard_b)):
        with pytest.raises(ValueError, match="different"):
            harness.write_param_audit_replay_exports(
                captured_frames=(),
                live_audit=live_audit,
                live_step_schedule=good_sched,
                profile="copter-4.6.3",
                capture_out=cap_p,
                audit_out=aud_p,
            )

    with pytest.raises(ValueError, match="--capture-strip-global requires --capture-out"):
        harness.write_param_audit_replay_exports(
            captured_frames=(),
            live_audit=live_audit,
            live_step_schedule=good_sched,
            profile="copter-4.6.3",
            capture_out=None,
            capture_strip_global=True,
        )


def test_wave14_harness_path_atomic_preflight_strip_allowlist_and_audit_edges(tmp_path: Path) -> None:
    harness = load_harness()
    from follow_me import safety_supervisor as sup

    env = sup.SafetyEnvelope(max_radius_m=200.0, min_altitude_m=0.5, max_altitude_m=60.0)
    main_sup = sup.SafetySupervisor(env, record_decisions=True)
    pose = bridge.Pose(0.0, 0.0, 0.0)
    main_sup.filter(bridge.Command(0.0, 0.4, 0.0), pose, 5.0, False, timestamp_s=100.0)
    main_sup.filter(bridge.Command(0.0, 0.3, 0.0), pose, 5.0, False, timestamp_s=101.0)
    live_audit = main_sup.audit_summary(include_decisions=True)
    good_sched = [(0.5, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))]

    # existing_regular_file/../out.json rejected in parse_args and write_param_audit_replay_exports
    reg = tmp_path / "existing.txt"
    reg.write_text("hi", encoding="utf-8")
    bad_path = f"{reg}/../out.json"
    for flag in ("--capture-out", "--audit-out"):
        with pytest.raises(SystemExit) as exc_info:
            harness.parse_args(["--scenario", "param_audit_replay", flag, bad_path])
        assert exc_info.value.code == 2
    with pytest.raises(ValueError, match="non-directory"):
        harness.write_param_audit_replay_exports(
            captured_frames=(),
            live_audit=live_audit,
            live_step_schedule=good_sched,
            profile="copter-4.6.3",
            capture_out=Path(bad_path),
        )
    assert not (tmp_path / "out.json").exists()

    # If audit validation fails, capture_out must NOT be written to disk
    cap_out = tmp_path / "no_partial_capture.json"
    aud_out = tmp_path / "no_partial_audit.json"
    frames = (bridge.CapturedFrame(0.0, "in", bridge.encode_heartbeat(seq=0)),)
    with pytest.raises(ValueError, match="dropped_decisions"):
        harness.write_param_audit_replay_exports(
            captured_frames=frames,
            live_audit={**live_audit, "dropped_decisions": 1},
            live_step_schedule=good_sched,
            profile="copter-4.6.3",
            capture_out=cap_out,
            audit_out=aud_out,
        )
    assert not cap_out.exists()
    assert not aud_out.exists()

    # capture_strip_global=True uses the fail-closed allowlist (drops AHRS2/SIMSTATE/GPS_GLOBAL_ORIGIN/SETUP_SIGNING/malformed)
    secret_key = b"\x55" * 32
    hb = bridge.encode_heartbeat(seq=0)
    gps = bridge.encode_gps_raw_int(seq=1, fix_type=3, lat=263700000, lon=-801000000)
    setup_sig = bridge.encode_setup_signing(seq=2, secret_key=secret_key, initial_timestamp=99)
    ahrs2 = bytes((bridge.MAVLINK_V2_STX, 4, 0, 0, 3, 1, 1, 178, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    simstate = bytes((bridge.MAVLINK_V2_STX, 4, 0, 0, 4, 1, 1, 164, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    gps_origin = bytes((bridge.MAVLINK_V2_STX, 4, 0, 0, 5, 1, 1, 49, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    garbage_gps = b"\x00\x01" + gps
    strip_cap_out = tmp_path / "harness_stripped.json"
    harness.write_param_audit_replay_exports(
        captured_frames=(
            bridge.CapturedFrame(0.0, "in", hb),
            bridge.CapturedFrame(0.1, "in", gps),
            bridge.CapturedFrame(0.2, "out", setup_sig),
            bridge.CapturedFrame(0.3, "in", ahrs2),
            bridge.CapturedFrame(0.4, "in", simstate),
            bridge.CapturedFrame(0.5, "in", gps_origin),
            bridge.CapturedFrame(0.6, "in", garbage_gps),
        ),
        live_audit=live_audit,
        live_step_schedule=good_sched,
        profile="copter-4.6.3",
        capture_out=strip_cap_out,
        capture_strip_global=True,
    )
    stripped_text = strip_cap_out.read_text(encoding="utf-8")
    assert secret_key.hex() not in stripped_text.lower()
    reloaded = bridge.loads_capture_json(stripped_text)
    assert len(reloaded) == 1
    assert reloaded[0].data == hb
    assert json.loads(stripped_text)["stripped_global_position_frames"] == 1

    # dropped_decisions=False / 0.0, step_t=inf / -inf, non-dict decisions, and step_t=-0.0 normalization
    for bad_dropped in (False, 0.0):
        with pytest.raises(ValueError, match="dropped_decisions"):
            harness.build_exportable_live_audit({**live_audit, "dropped_decisions": bad_dropped}, good_sched)

    for bad_t in (float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            harness.build_exportable_live_audit(
                live_audit,
                [(bad_t, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))],
            )

    with pytest.raises(ValueError, match="decisions\\[0\\]"):
        harness.build_exportable_live_audit(
            {**live_audit, "decisions": [123, live_audit["decisions"][1]]},
            good_sched,
        )

    neg_zero_sched = [(-0.0, bridge.Command(0.0, 0.4, 0.0)), (1.0, bridge.Command(0.0, 0.3, 0.0))]
    exported = harness.build_exportable_live_audit(live_audit, neg_zero_sched)
    assert exported["decisions"][0]["timestamp_s"] == 0.0
    assert math.copysign(1.0, exported["decisions"][0]["timestamp_s"]) == 1.0


def test_wave15_encode_decode_29msg_and_pymavlink_parity() -> None:
    assert bridge.MSG_SYSTEM_TIME == 2
    assert bridge.MSG_SERVO_OUTPUT_RAW == 36
    assert bridge.MSG_NAV_CONTROLLER_OUTPUT == 62
    assert bridge.MSG_AUTOPILOT_VERSION == 148
    assert bridge.MAV_MODE_FLAG_GUIDED_ENABLED == 0x08
    assert bridge.MAV_PROTOCOL_CAPABILITY_MISSION_INT == 4
    assert bridge.MAV_PROTOCOL_CAPABILITY_COMMAND_INT == 8
    assert bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED == 128
    assert bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2 == 8192
    assert bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE == 16384

    # Golden wire vectors verified against pymavlink==2.4.50 common dialect.
    raw_st = bridge.encode_system_time(seq=1, time_unix_usec=1700000000123456, time_boot_ms=42500)
    assert raw_st.hex() == "fd0a000001010102000040222018240a060004a6026d"
    f_st = bridge.decode_frame(raw_st)
    assert f_st.msgid == bridge.MSG_SYSTEM_TIME
    assert f_st.fields["time_unix_usec"] == 1700000000123456
    assert f_st.fields["time_boot_ms"] == 42500

    raw_so_base = bridge.encode_servo_output_raw(
        seq=2, time_usec=123456, port=0, servos=(1500, 1520, 1510, 1490)
    )
    assert raw_so_base.hex() == "fd0c000002010124000040e20100dc05f005e605d2051c35"
    f_so_base = bridge.decode_frame(raw_so_base)
    assert f_so_base.msgid == bridge.MSG_SERVO_OUTPUT_RAW
    assert f_so_base.fields["time_usec"] == 123456
    assert f_so_base.fields["port"] == 0
    assert f_so_base.fields["servo1_raw"] == 1500
    assert f_so_base.fields["servo4_raw"] == 1490
    assert f_so_base.fields["servo16_raw"] == 0

    raw_so_full = bridge.encode_servo_output_raw(
        seq=3,
        time_usec=123456,
        port=1,
        servos=(
            1500, 1520, 1510, 1490, 1100, 1200, 1300, 1400,
            1600, 1610, 1620, 1630, 1640, 1650, 1660, 1950,
        ),
    )
    assert (
        raw_so_full.hex()
        == "fd25000003010124000040e20100dc05f005e605d2054c04b004140578050140064a0654065e06680672067c069e079437"
    )
    f_so_full = bridge.decode_frame(raw_so_full)
    assert f_so_full.fields["port"] == 1
    assert f_so_full.fields["servo9_raw"] == 1600
    assert f_so_full.fields["servo16_raw"] == 1950

    raw_nav = bridge.encode_nav_controller_output(
        seq=4,
        nav_roll=1.5,
        nav_pitch=-2.25,
        nav_bearing=90,
        target_bearing=95,
        wp_dist=12,
        alt_error=0.5,
        aspd_error=-0.25,
        xtrack_error=1.75,
    )
    assert (
        raw_nav.hex()
        == "fd1900000401013e00000000c03f000010c00000003f000080be0000e03f5a005f000c4504"
    )
    f_nav = bridge.decode_frame(raw_nav)
    assert f_nav.msgid == bridge.MSG_NAV_CONTROLLER_OUTPUT
    assert f_nav.fields["nav_roll"] == pytest.approx(1.5)
    assert f_nav.fields["nav_pitch"] == pytest.approx(-2.25)
    assert f_nav.fields["alt_error"] == pytest.approx(0.5)
    assert f_nav.fields["aspd_error"] == pytest.approx(-0.25)
    assert f_nav.fields["xtrack_error"] == pytest.approx(1.75)
    assert f_nav.fields["nav_bearing"] == 90
    assert f_nav.fields["target_bearing"] == 95
    assert f_nav.fields["wp_dist"] == 12

    caps = (
        bridge.MAV_PROTOCOL_CAPABILITY_MISSION_INT
        | bridge.MAV_PROTOCOL_CAPABILITY_COMMAND_INT
        | bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
        | bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
    )
    fsw = (4 << 24) | (6 << 16) | (3 << 8) | 255
    raw_av_base = bridge.encode_autopilot_version(
        seq=5,
        capabilities=caps,
        flight_sw_version=fsw,
        flight_custom_version=b"92b0cd78",
        vendor_id=0x1234,
        product_id=0x5678,
    )
    assert (
        raw_av_base.hex()
        == "fd2c00000501019400008c600000000000000000000000000000ff0306040000000000000000000000003412785639326230636437383c4b"
    )
    f_av_base = bridge.decode_frame(raw_av_base)
    assert f_av_base.msgid == bridge.MSG_AUTOPILOT_VERSION
    assert f_av_base.fields["capabilities"] == caps
    assert f_av_base.fields["flight_sw_version"] == fsw
    assert f_av_base.fields["flight_custom_version"] == b"92b0cd78"
    assert f_av_base.fields["vendor_id"] == 0x1234
    assert f_av_base.fields["product_id"] == 0x5678
    assert f_av_base.fields["uid2"] == b"\x00" * 18

    raw_av_full = bridge.encode_autopilot_version(
        seq=6,
        capabilities=caps,
        flight_sw_version=fsw,
        middleware_sw_version=1,
        os_sw_version=2,
        board_version=3,
        flight_custom_version=b"2a3dc4b7",
        middleware_custom_version=b"mid12345",
        os_custom_version=b"os123456",
        vendor_id=0x1234,
        product_id=0x5678,
        uid=0x1122334455667788,
        uid2=bytes(range(1, 19)),
    )
    assert (
        raw_av_full.hex()
        == "fd4e00000601019400008c600000000000008877665544332211ff0306040100000002000000030000003412785632613364633462376d696431323334356f733132333435360102030405060708090a0b0c0d0e0f101112e47d"
    )
    f_av_full = bridge.decode_frame(raw_av_full)
    assert f_av_full.fields["uid"] == 0x1122334455667788
    assert f_av_full.fields["uid2"] == bytes(range(1, 19))

    # Oversized payload rejections for all 4 new messages.
    for msgid, expected_len, crc_extra in (
        (bridge.MSG_SYSTEM_TIME, 12, 137),
        (bridge.MSG_SERVO_OUTPUT_RAW, 37, 222),
        (bridge.MSG_NAV_CONTROLLER_OUTPUT, 26, 183),
        (bridge.MSG_AUTOPILOT_VERSION, 78, 178),
    ):
        with pytest.raises(bridge.FrameError, match="exceeds expected"):
            bridge.decode_frame(frame_with(msgid, b"\x00" * (expected_len + 1), crc_extra=crc_extra))

    # Signed round-trip for all 4 new messages.
    signing = bridge.MavlinkSigning(b"\x77" * 32, link_id=5, initial_timestamp=20000)
    verifier = signing.derive_link(5, initial_timestamp=20000)
    for raw_signed, expected_id in (
        (bridge.encode_system_time(seq=10, time_unix_usec=1, time_boot_ms=500, signing=signing), 2),
        (bridge.encode_servo_output_raw(seq=11, servos=(1500, 1500, 1500, 1500), signing=signing), 36),
        (bridge.encode_nav_controller_output(seq=12, xtrack_error=0.4, signing=signing), 62),
        (bridge.encode_autopilot_version(seq=13, capabilities=caps, flight_sw_version=fsw, signing=signing), 148),
    ):
        decoded = bridge.decode_frame(raw_signed, signing=verifier)
        assert decoded.msgid == expected_id and decoded.signed is True

    # Strict encoder validation checks.
    with pytest.raises(bridge.FrameError):
        bridge.encode_system_time(seq=0, time_unix_usec=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_system_time(seq=0, time_boot_ms=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_servo_output_raw(seq=0, servos=(1500,) * 17)
    with pytest.raises(bridge.FrameError):
        bridge.encode_servo_output_raw(seq=0, servos="1500")  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_servo_output_raw(seq=0, servos=(70000,))
    with pytest.raises(bridge.FrameError):
        bridge.encode_servo_output_raw(seq=0, port=256)
    with pytest.raises(bridge.FrameError):
        bridge.encode_nav_controller_output(seq=0, nav_roll=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_nav_controller_output(seq=0, wp_dist=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_nav_controller_output(seq=0, nav_bearing=40000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_autopilot_version(seq=0, flight_custom_version=b"123456789")
    with pytest.raises(bridge.FrameError):
        bridge.encode_autopilot_version(seq=0, uid2=b"\x01" * 19)
    with pytest.raises(bridge.FrameError):
        bridge.encode_autopilot_version(seq=0, capabilities=-1)

    # Byte-exact pymavlink parity when pymavlink is installed (e.g. /tmp/sitl-venv).
    try:
        from pymavlink.dialects.v20 import common as m2_common
    except ImportError:
        return

    mav = m2_common.MAVLink(None, srcSystem=1, srcComponent=1)
    mav.seq = 1
    assert mav.system_time_encode(1700000000123456, 42500).pack(mav) == raw_st
    mav.seq = 2
    assert mav.servo_output_raw_encode(123456, 0, 1500, 1520, 1510, 1490, 0, 0, 0, 0).pack(mav) == raw_so_base
    mav.seq = 3
    assert (
        mav.servo_output_raw_encode(
            123456, 1, 1500, 1520, 1510, 1490, 1100, 1200, 1300, 1400,
            1600, 1610, 1620, 1630, 1640, 1650, 1660, 1950,
        ).pack(mav)
        == raw_so_full
    )
    mav.seq = 4
    assert mav.nav_controller_output_encode(1.5, -2.25, 90, 95, 12, 0.5, -0.25, 1.75).pack(mav) == raw_nav
    mav.seq = 5
    assert (
        mav.autopilot_version_encode(
            caps, fsw, 0, 0, 0, list(b"92b0cd78"), [0] * 8, [0] * 8, 0x1234, 0x5678, 0, [0] * 18
        ).pack(mav)
        == raw_av_base
    )
    mav.seq = 6
    assert (
        mav.autopilot_version_encode(
            caps, fsw, 1, 2, 3, list(b"2a3dc4b7"), list(b"mid12345"), list(b"os123456"),
            0x1234, 0x5678, 0x1122334455667788, list(range(1, 19)),
        ).pack(mav)
        == raw_av_full
    )


def test_wave15_adapter_servo_autopilot_nav_system_time_snapshots() -> None:
    clock = Clock(10.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=clock,
        system_id=250,
        component_id=190,
        target_system=1,
        target_component=1,
        stale_after_s=2.0,
    )
    assert adapter.servo_output_raw() is None
    assert adapter.servo_output_raw_fresh() is False
    assert adapter.autopilot_version() is None
    assert adapter.nav_controller_output() is None
    assert adapter.nav_controller_output_fresh() is False
    assert adapter.system_time() is None
    assert adapter.system_time_fresh() is False

    # Wrong sysid/compid ignored fail-closed.
    transport.inbox.extend(
        [
            bridge.encode_servo_output_raw(seq=0, servos=(1600, 1600, 1600, 1600), sysid=2, compid=1),
            bridge.encode_autopilot_version(seq=1, capabilities=8192, sysid=1, compid=190),
            bridge.encode_nav_controller_output(seq=2, xtrack_error=1.2, sysid=2, compid=1),
            bridge.encode_system_time(seq=3, time_boot_ms=500, sysid=1, compid=190),
        ]
    )
    adapter.poll()
    assert adapter.servo_output_raw() is None
    assert adapter.autopilot_version() is None
    assert adapter.nav_controller_output() is None
    assert adapter.system_time() is None

    # Valid autopilot frames populate all 4 read-only snapshots.
    caps = (
        bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
        | bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
    )
    fsw = (4 << 24) | (6 << 16) | (3 << 8) | 255
    transport.inbox.extend(
        [
            bridge.encode_servo_output_raw(
                seq=10, time_usec=555000, port=0, servos=(1500, 1520, 1510, 1490)
            ),
            bridge.encode_servo_output_raw(
                seq=11, time_usec=556000, port=1, servos=(1950, 1950, 1950, 1950)
            ),
            bridge.encode_autopilot_version(
                seq=12,
                capabilities=caps,
                flight_sw_version=fsw,
                flight_custom_version=b"92b0cd78",
                vendor_id=0x1111,
                product_id=0x2222,
                uid=0xDEADBEEFCAFEBABE,
                uid2=b"\xAA" * 18,
            ),
            bridge.encode_nav_controller_output(
                seq=13,
                nav_roll=2.5,
                nav_pitch=-1.5,
                nav_bearing=120,
                target_bearing=125,
                wp_dist=14,
                alt_error=0.25,
                aspd_error=0.0,
                xtrack_error=-1.25,
            ),
            bridge.encode_system_time(seq=14, time_unix_usec=1700000000000000, time_boot_ms=1000),
        ]
    )
    adapter.poll()

    so0 = adapter.servo_output_raw()
    so1 = adapter.servo_output_raw(port=1)
    assert so0 is not None and so0.port == 0 and so0.time_usec == 555000
    assert so0.servos[:4] == (1500, 1520, 1510, 1490) and len(so0.servos) == 16
    assert so0.received_s == 10.0 and adapter.servo_output_raw_fresh() is True
    assert so1 is not None and so1.port == 1 and so1.servos[0] == 1950

    av = adapter.autopilot_version()
    assert av is not None
    assert av.capabilities == caps
    assert av.flight_sw_version == fsw
    assert (av.fw_major, av.fw_minor, av.fw_patch, av.fw_type) == (4, 6, 3, 255)
    assert av.fw_version_str == "4.6.3"
    assert av.flight_custom_version_hex == b"92b0cd78".hex()
    assert av.flight_custom_version_ascii == "92b0cd78"
    assert av.vendor_id == 0x1111 and av.product_id == 0x2222 and av.received_s == 10.0
    assert not hasattr(av, "uid") and not hasattr(av, "uid2")

    nav = adapter.nav_controller_output()
    assert nav is not None
    assert nav.nav_roll_deg == pytest.approx(2.5)
    assert nav.nav_pitch_deg == pytest.approx(-1.5)
    assert nav.nav_bearing_deg == 120 and nav.target_bearing_deg == 125 and nav.wp_dist_m == 14
    assert nav.alt_error_m == pytest.approx(0.25)
    assert nav.aspd_error_mps == pytest.approx(0.0)
    assert nav.xtrack_error_m == pytest.approx(-1.25)
    assert nav.received_s == 10.0 and adapter.nav_controller_output_fresh() is True

    # Non-finite NAV_CONTROLLER_OUTPUT float is ignored cleanly without poisoning snapshot or freshness.
    clock.t = 11.0
    nan_nav_payload = struct.pack("<5fhhH", float("nan"), 0.0, 0.0, 0.0, 0.0, 0, 0, 0)
    transport.inbox.append(frame_with(bridge.MSG_NAV_CONTROLLER_OUTPUT, nan_nav_payload, seq=15, crc_extra=183))
    adapter.poll()
    assert adapter.nav_controller_output() is nav
    assert adapter.nav_controller_output().received_s == 10.0

    # SYSTEM_TIME monotonic progression & deterministic rollback detection.
    st = adapter.system_time()
    assert st is not None
    assert st.time_boot_ms == 1000 and st.max_rollback_ms == 0 and st.rollback_count == 0
    assert adapter.system_time_fresh() is True

    clock.t = 11.5
    transport.inbox.extend(
        [
            bridge.encode_system_time(seq=16, time_boot_ms=1000),  # equal tick: not a rollback
            bridge.encode_system_time(seq=17, time_boot_ms=2000),  # forward
            bridge.encode_system_time(seq=18, time_boot_ms=1200),  # rollback of 800 ms
            bridge.encode_system_time(seq=19, time_boot_ms=1300),  # forward after reboot: still 1 rollback
        ]
    )
    adapter.poll()
    st2 = adapter.system_time()
    assert st2 is not None
    assert st2.time_boot_ms == 1300
    assert st2.rollback_count == 1
    assert st2.max_rollback_ms == 800

    # Cumulative slow rollback catches drift from high-water mark (1000 -> 950 -> 900 -> 850 => 150 ms).
    clock2 = Clock(0.0)
    t2 = FakeTransport()
    a2 = bridge.MavlinkAdapter(t2, clock=clock2, heartbeat_interval_s=None, stale_after_s=2.0)
    t2.inbox.extend(
        [
            bridge.encode_system_time(seq=0, time_boot_ms=0),
            bridge.encode_system_time(seq=1, time_boot_ms=1000),
            bridge.encode_system_time(seq=2, time_boot_ms=950),
            bridge.encode_system_time(seq=3, time_boot_ms=900),
            bridge.encode_system_time(seq=4, time_boot_ms=850),
        ]
    )
    a2.poll()
    st_slow = a2.system_time()
    assert st_slow is not None
    assert st_slow.rollback_count == 3
    assert st_slow.max_rollback_ms == 150

    # Reboot back to 0 ms after >0 ms counts as rollback.
    t2.inbox.append(bridge.encode_system_time(seq=5, time_boot_ms=0))
    a2.poll()
    st_zero = a2.system_time()
    assert st_zero is not None
    assert st_zero.rollback_count == 4
    assert st_zero.max_rollback_ms == 1000

    # Staleness timeout expires servo, nav, and system_time freshness.
    clock.t = 15.0
    assert adapter.servo_output_raw_fresh() is False
    assert adapter.nav_controller_output_fresh() is False
    assert adapter.system_time_fresh() is False


def test_wave15_upstream_contracts_capture_envelope_wire_packets_and_altitude_snapshot() -> None:
    # 1. CaptureEnvelope + loads_capture_envelope() single-parse contract
    hb = bridge.encode_heartbeat(seq=0)
    gps = bridge.encode_gps_raw_int(seq=1, fix_type=3, lat=1000, lon=2000)
    frames = (
        bridge.CapturedFrame(0.0, "in", hb),
        bridge.CapturedFrame(0.5, "in", gps),
    )
    raw_json = bridge.dumps_capture_json(
        frames, synthetic=True, metadata={"scenario": "wave15_test", "n": 2}
    )
    env = bridge.loads_capture_envelope(raw_json)
    assert isinstance(env, bridge.CaptureEnvelope)
    assert env.frames == frames
    assert env.synthetic is True
    assert env.metadata == {"scenario": "wave15_test", "n": 2}
    assert env.contains_global_position_frames is True
    assert env.stripped_global_position_frames == 0
    assert bridge.loads_capture_json(raw_json) == env.frames

    # 2. iter_wire_packets() unified MAVLink v1/v2 packet walker
    assert bridge.MAVLINK_V1_STX == 0xFE
    assert bridge.MAVLINK_V1_HEADER_LEN == 6
    assert list(bridge.iter_wire_packets(b"")) == []

    signing = bridge.MavlinkSigning(b"\x33" * 32, link_id=1, initial_timestamp=100)
    signed_hb = bridge.encode_heartbeat(seq=7, signing=signing)
    v1_pkt = bytes((0xFE, 2, 9, 1, 1, 245, 0, 2, 0xAA, 0xBB))
    concat = hb + signed_hb + v1_pkt
    pkts = list(bridge.iter_wire_packets(concat))
    assert len(pkts) == 3
    assert (pkts[0].version, pkts[0].msgid, pkts[0].signed, pkts[0].malformed, pkts[0].truncated) == (2, 0, False, False, False)
    assert (pkts[1].version, pkts[1].msgid, pkts[1].signed, pkts[1].malformed, pkts[1].truncated) == (2, 0, True, False, False)
    assert (pkts[2].version, pkts[2].msgid, pkts[2].sysid, pkts[2].compid, pkts[2].seq, pkts[2].payload) == (1, 245, 1, 1, 9, b"\x00\x02")

    # Truncated v2 payload still surfaces msgid fail-closed, marked malformed & truncated.
    trunc_gps = gps[:-3]
    t_pkts = list(bridge.iter_wire_packets(trunc_gps))
    assert len(t_pkts) == 1
    assert t_pkts[0].version == 2 and t_pkts[0].msgid == bridge.MSG_GPS_RAW_INT
    assert t_pkts[0].malformed is True and t_pkts[0].truncated is True

    # Unsupported incompat_flags still surfaces msgid, marked malformed (not truncated).
    bad_iflag = bytes((0xFD, 1, 0x02, 0, 0, 1, 1, 24, 0, 0, 0, 0, 0))
    b_pkts = list(bridge.iter_wire_packets(bad_iflag))
    assert len(b_pkts) == 1
    assert b_pkts[0].msgid == 24 and b_pkts[0].malformed is True and b_pkts[0].incompat_flags == 0x02

    # Truncated v1 payload surfaces msgid fail-closed.
    trunc_v1 = bytes((0xFE, 8, 1, 1, 1, 33, 0, 0))
    v1_t = list(bridge.iter_wire_packets(trunc_v1))
    assert len(v1_t) == 1 and v1_t[0].version == 1 and v1_t[0].msgid == 33 and v1_t[0].truncated is True

    # Garbage bytes yield a single malformed terminal packet.
    g_pkts = list(bridge.iter_wire_packets(b"\x00\x01\x02"))
    assert len(g_pkts) == 1 and g_pkts[0].version == 0 and g_pkts[0].malformed is True

    # 3. AltitudeSnapshot + adapter.altitude_snapshot()
    clock = Clock(20.0)
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=clock, heartbeat_interval_s=None)
    assert adapter.altitude_snapshot() is None

    # NaN-only ALTITUDE must NOT create or update AltitudeSnapshot.
    nan_alt = struct.pack("<Q6f", 100, float("nan"), float("nan"), float("nan"), float("nan"), float("nan"), float("nan"))
    transport.inbox.append(frame_with(bridge.MSG_ALTITUDE, nan_alt, seq=0, crc_extra=47))
    adapter.poll()
    assert adapter.altitude_snapshot() is None

    # Finite LOCAL_POSITION_NED updates AltitudeSnapshot with source="local_position_ned".
    clock.t = 21.0
    transport.inbox.append(
        bridge.encode_local_position_ned(seq=1, time_boot_ms=100, x=0.0, y=0.0, z=-6.5, vx=0.0, vy=0.0, vz=0.0)
    )
    adapter.poll()
    snap1 = adapter.altitude_snapshot()
    assert snap1 == bridge.AltitudeSnapshot(altitude_m=6.5, source="local_position_ned", updated_s=21.0)

    # NaN LOCAL_POSITION_NED leaves previous AltitudeSnapshot unchanged.
    clock.t = 22.0
    nan_lpn = struct.pack("<I6f", 200, 0.0, 0.0, float("nan"), 0.0, 0.0, 0.0)
    transport.inbox.append(frame_with(bridge.MSG_LOCAL_POSITION_NED, nan_lpn, seq=2, crc_extra=185))
    adapter.poll()
    assert adapter.altitude_snapshot() is snap1

    # Finite ALTITUDE updates AltitudeSnapshot with source="altitude".
    clock.t = 23.0
    transport.inbox.append(bridge.encode_altitude(seq=3, time_usec=300, altitude_relative=8.25))
    adapter.poll()
    snap2 = adapter.altitude_snapshot()
    assert snap2 == bridge.AltitudeSnapshot(altitude_m=8.25, source="altitude", updated_s=23.0)


def passing_pilot_takeover_observation(harness: object) -> object:
    return harness.PilotTakeoverActuatorObservation(
        modes_available=True,
        guided_custom_mode=4,
        loiter_custom_mode=5,
        rtl_custom_mode=6,
        autopilot_version_received=True,
        firmware_version_matched=True,
        firmware_custom_hash_matched=True,
        firmware_capabilities_ok=True,
        interval_acks_accepted=True,
        nav_controller_output_received=True,
        system_time_received=True,
        system_time_monotonic_ok=True,
        system_time_rollback_count=0,
        system_time_max_rollback_ms=0,
        servo_output_raw_received=True,
        ground_landed_state_seen=True,
        checked_arm_accepted=True,
        in_air_landed_state_seen=True,
        baseline_guided_follow_pass=True,
        nominal_hover_max_motor_us=1560,
        pilot_loiter_mode_adapter=True,
        pilot_loiter_mode_gcs=True,
        pilot_takeover_clamped_zero=True,
        pilot_takeover_zero_fighting=True,
        pilot_return_guided_ok=True,
        post_takeover_follow_resumed=True,
        sim_engine_fail_set=True,
        sim_engine_mul_set=True,
        saturated_motor1_peak_us=1940,
        servo_saturation_clamped=True,
        sim_engine_mul_restored=True,
        post_recovery_motor1_us=1550,
        post_recovery_follow_passed=True,
        altitude_before_rtl_m=5.1,
        rtl_ack_accepted=True,
        rtl_mode_gcs=True,
        rtl_mode_adapter=True,
        rtl_mode_stays_rtl=True,
        gcs_rtl_mode_exited=False,
        min_altitude_m=0.05,
        final_altitude_m=0.06,
        ext_state_landing_seen=True,
        ext_state_on_ground_final=True,
        sim_hit_ground=True,
        disarm_statustext_gcs=True,
        disarm_statustext_adapter=True,
        armed_last=False,
        gcs_rearmed_after_disarm=False,
        gcs_disarmed=True,
        adapter_disarmed=True,
        disarm_s=14.0,
        no_fence_breach=True,
        captured_frame_count=1200,
        captured_frames_dropped=0,
        capture_envelope_roundtrip_ok=True,
        privacy_strip_policy_ok=True,
        replay_telemetry_parity_ok=True,
        replay_audit_parity_exact=True,
        replay_framing_errors=0,
        replay_disarmed_final=True,
        audit_privacy_clean=True,
        adapter_framing_errors_delta=0,
        adapter_unknown_msgid_count=18,
        adapter_decode_counter_consistent=True,
    )


def test_wave15_harness_pilot_takeover_actuator_params_rc_and_evaluator(tmp_path: Path) -> None:
    harness = load_harness()
    assert "pilot_takeover_actuator" in harness.SCENARIOS
    assert (
        harness.parse_args(["--scenario", "pilot_takeover_actuator"]).scenario
        == "pilot_takeover_actuator"
    )
    cap_path = tmp_path / "pta_cap.json"
    aud_path = tmp_path / "pta_aud.json"
    parsed = harness.parse_args(
        [
            "--scenario",
            "pilot_takeover_actuator",
            "--capture-out",
            str(cap_path),
            "--capture-strip-global",
            "--audit-out",
            str(aud_path),
        ]
    )
    assert parsed.scenario == "pilot_takeover_actuator"
    assert parsed.capture_out == str(cap_path)
    assert parsed.capture_strip_global is True
    assert parsed.audit_out == str(aud_path)

    # RcSender defaults mode_pwm to 1500 (preserving all 17 prior scenarios).
    rc = harness.RcSender(0)
    try:
        assert rc.mode_pwm == 1500
    finally:
        rc.stop()

    # Parameter lines configure FLTMODE_CH 5 / FLTMODE1 5 / FLTMODE4 4 with zero SR1_EXTRA2/3.
    pta_lines = harness.param_lines("pilot_takeover_actuator")
    assert "FLTMODE_CH 5" in pta_lines
    assert "FLTMODE1 5" in pta_lines
    assert "FLTMODE4 4" in pta_lines
    assert "SR1_RC_CHAN 10" in pta_lines
    assert "SR1_EXT_STAT 2" in pta_lines
    assert "ARMING_CHECK 1" in pta_lines
    assert not any(line.startswith("SR1_EXTRA2") for line in pta_lines)
    assert not any(line.startswith("SR1_EXTRA3") for line in pta_lines)
    assert not any(line == "FLTMODE_CH 0" for line in pta_lines)

    expected = harness.pilot_takeover_actuator_expected()
    assert expected["FLTMODE_CH"] == 5.0
    assert expected["FLTMODE1"] == 5.0
    assert expected["FLTMODE4"] == 4.0
    assert harness.pilot_takeover_actuator_param_mismatches(dict(expected)) == []
    bad_exp = dict(expected)
    bad_exp["FLTMODE_CH"] = 0.0
    assert harness.pilot_takeover_actuator_param_mismatches(bad_exp)

    report = harness.Report()
    report.scenario = "pilot_takeover_actuator"
    report.report_path = tmp_path / "pta_report.json"
    obs = passing_pilot_takeover_observation(harness)
    assert harness.evaluate_pilot_takeover_actuator_observation(report, obs) is True
    assert all(report.checks.values())
    assert report.non_fatal == set()

    # Fail-closed checks on individual regressions.
    for field, bad_val, check_name in (
        ("firmware_version_matched", False, "pta_autopilot_version_and_capabilities"),
        ("firmware_capabilities_ok", False, "pta_autopilot_version_and_capabilities"),
        ("system_time_rollback_count", 1, "pta_system_time_monotonic"),
        ("pilot_takeover_clamped_zero", False, "pta_pilot_takeover_clamped"),
        ("pilot_return_guided_ok", False, "pta_pilot_return_guided_resumed"),
        ("servo_saturation_clamped", False, "pta_motor_saturation_gate"),
        ("post_recovery_follow_passed", False, "pta_motor_recovery_resumed"),
        ("privacy_strip_policy_ok", False, "pta_capture_envelope_and_privacy_strip"),
        ("replay_audit_parity_exact", False, "pta_replay_audit_parity_exact"),
        ("audit_privacy_clean", False, "pta_audit_privacy_clean"),
        ("adapter_framing_errors_delta", 1, "pta_adapter_framing_errors_zero"),
    ):
        mutated = copy.copy(obs)
        setattr(mutated, field, bad_val)
        rep = harness.Report()
        assert harness.evaluate_pilot_takeover_actuator_observation(rep, mutated) is False
        assert rep.checks[check_name] is False


def test_wave15_r1_review_hardening_bridge_and_harness(monkeypatch: pytest.MonkeyPatch) -> None:
    """TDD coverage for Wave 15 Round 1 findings I-1, I-2, I-3, M-4, M-5."""
    # I-1: loads_capture_envelope() & dumps_capture_json() enforce depth <= 256 without RecursionError.
    depth300 = '{"a":' * 300 + "1" + "}" * 300
    base_cap = bridge.dumps_capture_json([])
    cap_depth300 = base_cap.replace('"metadata": {}', f'"metadata": {depth300}')
    with pytest.raises(ValueError, match="depth"):
        bridge.loads_capture_envelope(cap_depth300)

    depth1500 = '{"a":' * 1500 + "1" + "}" * 1500
    with pytest.raises(ValueError, match="depth"):
        bridge.loads_capture_envelope(depth1500)

    def _boom_recursion(*_a: object, **_kw: object) -> object:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(bridge.json, "loads", _boom_recursion)
    with pytest.raises(ValueError, match="depth"):
        bridge.loads_capture_envelope("{}")
    monkeypatch.undo()

    nested: dict[str, object] = {}
    cur = nested
    for _ in range(300):
        nxt: dict[str, object] = {}
        cur["a"] = nxt
        cur = nxt
    cur["a"] = 1
    with pytest.raises(ValueError, match="depth"):
        bridge.dumps_capture_json([], metadata=nested)

    # I-2: iter_wire_packets() rejects non-bytes (FrameError), returns immutable bytes payloads,
    # and marks payload_len==0 MAVLink 2 frames as malformed=True while surfacing msgid.
    with pytest.raises(bridge.FrameError, match="bytes"):
        list(bridge.iter_wire_packets("not-bytes"))  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError, match="bytes"):
        list(bridge.iter_wire_packets(12345))  # type: ignore[arg-type]

    hb_ba = bytearray(bridge.encode_heartbeat(seq=1))
    pkts_ba = list(bridge.iter_wire_packets(hb_ba))
    assert len(pkts_ba) == 1
    assert isinstance(pkts_ba[0].payload, bytes) and not isinstance(pkts_ba[0].payload, bytearray)

    # Build zero-length MAVLink 2 frames for msgid=0 and msgid=24 (10B header + 0B payload + 2B CRC).
    z0 = bytes([bridge.MAVLINK_V2_STX, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0])
    pkts_z0 = list(bridge.iter_wire_packets(z0))
    assert len(pkts_z0) == 1
    assert pkts_z0[0].version == 2
    assert pkts_z0[0].msgid == 0
    assert pkts_z0[0].payload_len == 0
    assert pkts_z0[0].malformed is True
    assert pkts_z0[0].truncated is False

    z24 = bytes([bridge.MAVLINK_V2_STX, 0, 0, 0, 2, 1, 1, 24, 0, 0, 0, 0])
    pkts_z24 = list(bridge.iter_wire_packets(z24))
    assert len(pkts_z24) == 1
    assert pkts_z24[0].msgid == bridge.MSG_GPS_RAW_INT
    assert pkts_z24[0].malformed is True
    assert bridge._datagram_has_global_position(z24) is True

    # I-3: adapter.servo_outputs() returns a shallow copy of all ports.
    tr = FakeTransport()
    ad = bridge.MavlinkAdapter(tr, clock=lambda: 10.0, heartbeat_interval_s=None)
    tr.inbox.append(bridge.encode_servo_output_raw(seq=1, port=0, servos=(1500, 1510, 1520, 1530)))
    tr.inbox.append(bridge.encode_servo_output_raw(seq=2, port=1, servos=(1925, 1500, 1500, 1500)))
    ad.poll()
    outputs = ad.servo_outputs()
    assert set(outputs.keys()) == {0, 1}
    assert outputs[0].servos[0] == 1500
    assert outputs[1].servos[0] == 1925
    outputs.clear()
    assert set(ad.servo_outputs().keys()) == {0, 1}

    # M-4: AltitudeSnapshot normalizes -0.0 when LOCAL_POSITION_NED has z == 0.0.
    tr.inbox.append(
        bridge.encode_local_position_ned(
            seq=3, time_boot_ms=100, x=1.0, y=2.0, z=0.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    ad.poll()
    snap = ad.altitude_snapshot()
    assert snap is not None
    assert snap.altitude_m == 0.0
    assert math.copysign(1.0, snap.altitude_m) == 1.0

    # M-5: RcSender clamps out-of-range mode_pwm to [1000, 2000] without struct.error.
    harness = load_harness()
    sent_packets: list[bytes] = []

    class _FakeSock:
        def sendto(self, data: bytes, addr: tuple[str, int]) -> int:
            sent_packets.append(data)
            return len(data)

        def close(self) -> None:
            pass

    rc = harness.RcSender(port=19999)
    try:
        rc._sock.close()
        rc._sock = _FakeSock()
        for bad_pwm, want_pwm in ((-50, 1000), (99999, 2000)):
            sent_packets.clear()
            rc.mode_pwm = bad_pwm
            rc._stop_event.clear()

            def _stop_after_one(_timeout: float, _rc=rc) -> bool:
                _rc._stop_event.set()
                return True

            monkeypatch.setattr(rc._stop_event, "wait", _stop_after_one)
            rc.run()
            assert len(sent_packets) == 1
            vals = struct.unpack("<16H", sent_packets[0])
            assert vals[4] == want_pwm
    finally:
        rc.stop()

    # M-3: harness --capture-strip-global --help notes IDs 148 & 2 affect evaluate gates.
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        with pytest.raises(SystemExit):
            harness.parse_args(["--help"])
    # Collapse argparse hyphen-wrapping at terminal width boundaries.
    import re as _re

    help_text = _re.sub(r"-\s+", "-", buf.getvalue())
    assert "--require-firmware-capabilities" in help_text
    assert "--max-system-time-rollback-ms" in help_text


def test_wave15_r2_depth_boundary_and_eager_iter_wire_packets() -> None:
    """TDD coverage for Wave 15 Round 2 Important #1 (depth 256/257) and Minor #1 (eager walk)."""
    # Important #1: exact envelope depth 256 round-trips, depth 257 rejected by BOTH dumps and loads.
    def _nested_dict(levels: int, leaf: object) -> dict[str, object]:
        root: dict[str, object] = {}
        cur: dict[str, object] = root
        for _ in range(levels):
            nxt: dict[str, object] = {}
            cur["a"] = nxt
            cur = nxt
        if leaf is not None:
            cur["a"] = leaf
        return root

    def _nested_list(levels: int, leaf: object) -> dict[str, object]:
        inner: list[object] = [] if leaf is None else [leaf]
        cur: list[object] = inner
        for _ in range(levels):
            cur = [cur]
        return {"a": cur}

    # Envelope root=0, metadata=1 -> range(255) empty dict reaches depth 256; range(254)+scalar reaches 256.
    for ok_meta in (
        _nested_dict(255, None),
        _nested_dict(254, 1),
        _nested_list(254, None),
        _nested_list(253, 1),
    ):
        dumped = bridge.dumps_capture_json([], metadata=ok_meta)
        env = bridge.loads_capture_envelope(dumped)
        assert env.frames == ()

    # Envelope depth 257 must be rejected by BOTH dumps_capture_json() and loads_capture_envelope().
    base_cap = bridge.dumps_capture_json([])
    for bad_meta in (
        _nested_dict(256, None),
        _nested_dict(255, 1),
        _nested_list(255, None),
        _nested_list(254, 1),
    ):
        with pytest.raises(ValueError, match="depth"):
            bridge.dumps_capture_json([], metadata=bad_meta)
        raw_meta_json = json.dumps(bad_meta)
        cap_json = base_cap.replace('"metadata": {}', f'"metadata": {raw_meta_json}')
        with pytest.raises(ValueError, match="depth"):
            bridge.loads_capture_envelope(cap_json)

    # Minor #1: iter_wire_packets() validates eagerly before next() and snapshots mutable bytearray.
    with pytest.raises(bridge.FrameError, match="bytes"):
        bridge.iter_wire_packets("not-bytes")  # type: ignore[arg-type]

    hb_bytes = bridge.encode_heartbeat(seq=7)
    hb_ba = bytearray(hb_bytes)
    it = bridge.iter_wire_packets(hb_ba)
    hb_ba[:] = b"\x00" * len(hb_ba)
    pkt = next(it)
    assert pkt.version == 2
    assert pkt.msgid == bridge.MSG_HEARTBEAT
    assert pkt.seq == 7
    assert pkt.malformed is False
    assert isinstance(pkt.payload, bytes)


def test_wave18_encode_decode_34msg_and_pymavlink_parity() -> None:
    assert len(bridge.MESSAGE_NAMES) >= 34
    assert bridge.MSG_SCALED_IMU == 26
    assert bridge.MSG_SCALED_PRESSURE == 29
    assert bridge.MSG_MISSION_CURRENT == 42
    assert bridge.MSG_ATTITUDE_TARGET == 83
    assert bridge.MSG_AHRS == 163

    # SYS_STATUS sensor health bit constants
    assert bridge.MAV_SYS_STATUS_SENSOR_3D_GYRO == 0x00000001
    assert bridge.MAV_SYS_STATUS_SENSOR_3D_ACCEL == 0x00000002
    assert bridge.MAV_SYS_STATUS_SENSOR_3D_MAG == 0x00000004
    assert bridge.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE == 0x00000008
    assert bridge.MAV_SYS_STATUS_SENSOR_GPS == 0x00000020
    assert bridge.MAV_SYS_STATUS_SENSOR_RC_RECEIVER == 0x00010000
    assert bridge.MAV_SYS_STATUS_SENSOR_AHRS == 0x00200000
    assert bridge.MAV_SYS_STATUS_SENSOR_PROXIMITY == 0x04000000
    assert bridge.CORE_SENSOR_HEALTH_MASK == 0x0020002F

    # Golden wire vectors verified byte-for-byte against pymavlink==2.4.50 ardupilotmega v20 dialect
    raw_imu = bridge.encode_scaled_imu(
        seq=1,
        time_boot_ms=12345,
        xacc=10,
        yacc=-20,
        zacc=-1000,
        xgyro=5,
        ygyro=-6,
        zgyro=7,
        xmag=200,
        ymag=-150,
        zmag=400,
        temperature=2550,
    )
    assert raw_imu.hex() == "fd1800000101011a0000393000000a00ecff18fc0500faff0700c8006aff9001f6091525"
    f_imu = bridge.decode_frame(raw_imu)
    assert f_imu.msgid == bridge.MSG_SCALED_IMU
    assert f_imu.fields["time_boot_ms"] == 12345
    assert f_imu.fields["xacc"] == 10
    assert f_imu.fields["yacc"] == -20
    assert f_imu.fields["zacc"] == -1000
    assert f_imu.fields["temperature"] == 2550

    raw_press = bridge.encode_scaled_pressure(
        seq=2,
        time_boot_ms=23456,
        press_abs=1013.25,
        press_diff=0.5,
        temperature=2450,
        temperature_press_diff=2400,
    )
    assert raw_press.hex() == "fd1000000201011d0000a05b000000507d440000003f9209600994f6"
    f_press = bridge.decode_frame(raw_press)
    assert f_press.msgid == bridge.MSG_SCALED_PRESSURE
    assert f_press.fields["time_boot_ms"] == 23456
    assert f_press.fields["press_abs"] == pytest.approx(1013.25)
    assert f_press.fields["press_diff"] == pytest.approx(0.5)
    assert f_press.fields["temperature"] == 2450
    assert f_press.fields["temperature_press_diff"] == 2400

    # MISSION_CURRENT: both base 2B (zero-trimmed to 1B) and full 6B v2 extension
    raw_mc_base = bridge.encode_mission_current(seq=3, mission_seq=2)
    assert raw_mc_base.hex() == "fd0100000301012a000002f071"
    f_mc_base = bridge.decode_frame(raw_mc_base)
    assert f_mc_base.msgid == bridge.MSG_MISSION_CURRENT
    assert f_mc_base.fields == {"seq": 2, "total": 0, "mission_state": 0, "mission_mode": 0}

    raw_mc_full = bridge.encode_mission_current(
        seq=4, mission_seq=2, total=5, mission_state=3, mission_mode=1
    )
    assert raw_mc_full.hex() == "fd0600000401012a0000020005000301190a"
    f_mc_full = bridge.decode_frame(raw_mc_full)
    assert f_mc_full.fields == {"seq": 2, "total": 5, "mission_state": 3, "mission_mode": 1}

    raw_att = bridge.encode_attitude_target(
        seq=5,
        time_boot_ms=34567,
        type_mask=0x07,
        q=(1.0, 0.0, 0.0, 0.0),
        body_roll_rate=0.1,
        body_pitch_rate=-0.2,
        body_yaw_rate=0.3,
        thrust=0.55,
    )
    assert (
        raw_att.hex()
        == "fd250000050101530000078700000000803f000000000000000000000000cdcccc3dcdcc4cbe9a99993ecdcc0c3f07d6a9"
    )
    f_att = bridge.decode_frame(raw_att)
    assert f_att.msgid == bridge.MSG_ATTITUDE_TARGET
    assert f_att.fields["time_boot_ms"] == 34567
    assert f_att.fields["type_mask"] == 0x07
    assert isinstance(f_att.fields["q"], tuple) and len(f_att.fields["q"]) == 4
    assert f_att.fields["q"] == pytest.approx((1.0, 0.0, 0.0, 0.0))
    assert f_att.fields["body_roll_rate"] == pytest.approx(0.1)
    assert f_att.fields["body_pitch_rate"] == pytest.approx(-0.2)
    assert f_att.fields["body_yaw_rate"] == pytest.approx(0.3)
    assert f_att.fields["thrust"] == pytest.approx(0.55)

    raw_ahrs = bridge.encode_ahrs(
        seq=6,
        omega_ix=0.01,
        omega_iy=-0.02,
        omega_iz=0.03,
        accel_weight=0.5,
        renorm_val=1.0,
        error_rp=0.04,
        error_yaw=0.08,
    )
    assert (
        raw_ahrs.hex()
        == "fd1c0000060101a300000ad7233c0ad7a3bc8fc2f53c0000003f0000803f0ad7233d0ad7a33dca71"
    )
    f_ahrs = bridge.decode_frame(raw_ahrs)
    assert f_ahrs.msgid == bridge.MSG_AHRS
    assert f_ahrs.fields["omegaIx"] == pytest.approx(0.01)
    assert f_ahrs.fields["omegaIy"] == pytest.approx(-0.02)
    assert f_ahrs.fields["omegaIz"] == pytest.approx(0.03)
    assert f_ahrs.fields["accel_weight"] == pytest.approx(0.5)
    assert f_ahrs.fields["renorm_val"] == pytest.approx(1.0)
    assert f_ahrs.fields["error_rp"] == pytest.approx(0.04)
    assert f_ahrs.fields["error_yaw"] == pytest.approx(0.08)

    # Oversized payload rejections for all 5 new messages
    for msgid, expected_len, crc_extra in (
        (bridge.MSG_SCALED_IMU, 24, 170),
        (bridge.MSG_SCALED_PRESSURE, 16, 115),
        (bridge.MSG_MISSION_CURRENT, 6, 28),
        (bridge.MSG_ATTITUDE_TARGET, 37, 22),
        (bridge.MSG_AHRS, 28, 127),
    ):
        with pytest.raises(bridge.FrameError, match="exceeds expected"):
            bridge.decode_frame(frame_with(msgid, b"\x00" * (expected_len + 1), crc_extra=crc_extra))

    # Validation edge cases on encoders
    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_imu(seq=1, xacc=40000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_imu(seq=1, xacc=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_pressure(seq=1, press_abs=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_mission_current(seq=1, mission_seq=70000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_attitude_target(seq=1, q=(1.0, 0.0, 0.0))
    with pytest.raises(bridge.FrameError):
        bridge.encode_attitude_target(seq=1, thrust=float("inf"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_ahrs(seq=1, error_rp=float("nan"))

    # Dynamic byte-exact pymavlink parity across all 34 messages when pymavlink is installed
    try:
        from pymavlink.dialects.v20 import ardupilotmega as m2_apm
    except ImportError:
        m2_apm = None
    if m2_apm is not None:
        class _Sink:
            def write(self, _b: bytes) -> None:
                pass

        mav = m2_apm.MAVLink(_Sink(), srcSystem=1, srcComponent=1)
        for msgid, mdef in bridge._MESSAGES.items():
            cls = m2_apm.mavlink_map[msgid]
            assert cls.msgname == mdef.name
            assert cls.crc_extra == mdef.crc_extra
            assert tuple(cls.ordered_fieldnames) == mdef.field_names

        mav.seq = 1
        assert raw_imu == mav.scaled_imu_encode(12345, 10, -20, -1000, 5, -6, 7, 200, -150, 400, 2550).pack(mav)
        mav.seq = 2
        assert raw_press == mav.scaled_pressure_encode(23456, 1013.25, 0.5, 2450, 2400).pack(mav)
        mav.seq = 3
        assert raw_mc_base == mav.mission_current_encode(2).pack(mav)
        mav.seq = 4
        assert raw_mc_full == mav.mission_current_encode(2, 5, 3, 1).pack(mav)
        mav.seq = 5
        assert raw_att == mav.attitude_target_encode(34567, 0x07, [1.0, 0.0, 0.0, 0.0], 0.1, -0.2, 0.3, 0.55).pack(mav)
        mav.seq = 6
        assert raw_ahrs == mav.ahrs_encode(0.01, -0.02, 0.03, 0.5, 1.0, 0.04, 0.08).pack(mav)


def test_wave18_adapter_34msg_and_rc_channels_getters_freshness_and_filters() -> None:
    clock = [10.0]
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(
        transport,
        clock=lambda: clock[0],
        stale_after_s=2.0,
        kill_channel=8,
        kill_threshold_us=1500,
    )

    # Initial state: all 6 getters are None and not fresh
    assert adapter.scaled_imu() is None and not adapter.scaled_imu_fresh()
    assert adapter.scaled_pressure() is None and not adapter.scaled_pressure_fresh()
    assert adapter.mission_current() is None and not adapter.mission_current_fresh()
    assert adapter.attitude_target() is None and not adapter.attitude_target_fresh()
    assert adapter.ahrs() is None and not adapter.ahrs_fresh()
    assert adapter.rc_channels() is None and not adapter.rc_channels_fresh()

    # Non-autopilot frames (sysid=2 or compid=190) are ignored for all 6 new states
    transport.inbox.extend([
        bridge.encode_scaled_imu(seq=0, xacc=100, sysid=2, compid=1),
        bridge.encode_scaled_pressure(seq=1, press_abs=999.0, sysid=1, compid=190),
        bridge.encode_mission_current(seq=2, mission_seq=7, sysid=2, compid=1),
        bridge.encode_attitude_target(seq=3, thrust=0.9, sysid=1, compid=190),
        bridge.encode_ahrs(seq=4, error_rp=0.2, sysid=2, compid=1),
        bridge.encode_rc_channels(seq=5, time_boot_ms=100, channels=[1500] * 16, chancount=16, sysid=2, compid=1),
    ])
    adapter.poll()
    assert adapter.scaled_imu() is None
    assert adapter.scaled_pressure() is None
    assert adapter.mission_current() is None
    assert adapter.attitude_target() is None
    assert adapter.ahrs() is None
    assert adapter.rc_channels() is None
    assert not adapter.manual_kill_latched()

    # Accepted autopilot frames populate all 6 snapshots accurately
    rc_vals = [1500, 1510, 1490, 1520, 1500, 1500, 1500, 1000, 0, 65535] + [1500] * 6
    transport.inbox.extend([
        bridge.encode_scaled_imu(
            seq=10, time_boot_ms=1000, xacc=300, yacc=400, zacc=-1200,
            xgyro=1, ygyro=-2, zgyro=3, xmag=100, ymag=200, zmag=-300, temperature=2500,
        ),
        bridge.encode_scaled_pressure(
            seq=11, time_boot_ms=1000, press_abs=945.25, press_diff=-0.125,
            temperature=2400, temperature_press_diff=2350,
        ),
        bridge.encode_mission_current(seq=12, mission_seq=1, total=4, mission_state=2, mission_mode=0),
        bridge.encode_attitude_target(
            seq=13, time_boot_ms=1000, type_mask=0x07, q=(1.0, 0.0, 0.0, 0.0),
            body_roll_rate=0.05, body_pitch_rate=-0.05, body_yaw_rate=0.1, thrust=0.48,
        ),
        bridge.encode_ahrs(
            seq=14, omega_ix=0.001, omega_iy=-0.002, omega_iz=0.003,
            accel_weight=0.25, renorm_val=1.0, error_rp=0.015, error_yaw=0.025,
        ),
        bridge.encode_rc_channels(seq=15, time_boot_ms=1000, channels=rc_vals, chancount=16, rssi=200),
    ])
    adapter.poll()

    imu = adapter.scaled_imu()
    assert isinstance(imu, bridge.ScaledImu)
    assert imu.accel_norm_g == pytest.approx(math.sqrt(300**2 + 400**2 + (-1200)**2) / 1000.0)
    assert imu.updated_s == 10.0
    assert adapter.scaled_imu_fresh()

    sp = adapter.scaled_pressure()
    assert isinstance(sp, bridge.ScaledPressure)
    assert sp.press_abs == pytest.approx(945.25)
    assert sp.press_diff == pytest.approx(-0.125)
    assert sp.temperature == 2400
    assert adapter.scaled_pressure_fresh()

    mc = adapter.mission_current()
    assert isinstance(mc, bridge.MissionCurrent)
    assert mc.seq == 1 and mc.total == 4 and mc.mission_state == 2 and mc.mission_mode == 0
    assert adapter.mission_current_fresh()

    att = adapter.attitude_target()
    assert isinstance(att, bridge.AttitudeTarget)
    assert att.thrust == pytest.approx(0.48)
    assert att.q == pytest.approx((1.0, 0.0, 0.0, 0.0))
    assert adapter.attitude_target_fresh()

    ahrs = adapter.ahrs()
    assert isinstance(ahrs, bridge.AhrsStatus)
    assert ahrs.error_rp == pytest.approx(0.015)
    assert ahrs.error_yaw == pytest.approx(0.025)
    assert adapter.ahrs_fresh()

    rc = adapter.rc_channels()
    assert isinstance(rc, bridge.RcChannels)
    assert len(rc.channels) == 18
    assert rc.chancount == 16 and rc.rssi == 200
    assert rc.channel_pwm(1) == 1500
    assert rc.channel_pwm(2) == 1510
    assert rc.channel_pwm(4) == 1520
    assert rc.channel_pwm(8) == 1000
    assert rc.channel_pwm(9) is None   # sentinel 0
    assert rc.channel_pwm(10) is None  # sentinel 65535
    assert rc.channel_pwm(17) is None  # > chancount (16) and 0
    assert adapter.rc_channels_fresh()
    assert not adapter.manual_kill_latched()

    for bad_ch in (0, 19, -1, True, False, "1"):
        with pytest.raises(bridge.FrameError):
            rc.channel_pwm(bad_ch)  # type: ignore[arg-type]

    # Non-finite wire payloads are dropped fail-closed without clobbering prior valid snapshots
    nan_press = frame_with(
        bridge.MSG_SCALED_PRESSURE,
        struct.pack("<Iffhh", 2000, float("nan"), 0.0, 2400, 2400),
        crc_extra=115,
        seq=16,
    )
    nan_att = frame_with(
        bridge.MSG_ATTITUDE_TARGET,
        struct.pack("<I4fffffB", 2000, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, float("inf"), 0),
        crc_extra=22,
        seq=17,
    )
    nan_ahrs = frame_with(
        bridge.MSG_AHRS,
        struct.pack("<7f", 0.0, 0.0, 0.0, 0.0, 0.0, float("nan"), 0.0),
        crc_extra=127,
        seq=18,
    )
    clock[0] = 11.0
    transport.inbox.extend([nan_press, nan_att, nan_ahrs])
    adapter.poll()
    assert adapter.scaled_pressure() is sp
    assert adapter.attitude_target() is att
    assert adapter.ahrs() is ahrs

    # Freshness expires cleanly after stale_after_s (2.0 s)
    clock[0] = 12.1
    assert not adapter.scaled_imu_fresh()
    assert not adapter.scaled_pressure_fresh()
    assert not adapter.mission_current_fresh()
    assert not adapter.attitude_target_fresh()
    assert not adapter.ahrs_fresh()
    assert not adapter.rc_channels_fresh()
    assert adapter.rc_channels_fresh(max_age_s=5.0)

    # Existing kill-channel latch on MSG_RC_CHANNELS stays 100% intact (even with non-autopilot source)
    kill_rc = [1500] * 7 + [1900] + [1500] * 8
    transport.inbox.append(
        bridge.encode_rc_channels(seq=19, time_boot_ms=3000, channels=kill_rc, chancount=16, sysid=2, compid=1)
    )
    adapter.poll()
    assert adapter.manual_kill_latched()
    assert adapter.kill_reason() == "rc"
    # Autopilot _rc_channels snapshot was not overwritten by sysid=2
    assert adapter.rc_channels() is rc


def test_wave19_encode_decode_35msg_and_pymavlink_parity() -> None:
    assert len(bridge.MESSAGE_NAMES) >= 35
    assert bridge.MSG_POSITION_TARGET_LOCAL_NED == 85
    assert bridge.MAV_FRAME_LOCAL_NED == 1

    # Golden wire vector verified byte-for-byte against pymavlink==2.4.50 ardupilotmega v20 dialect
    raw_pt = bridge.encode_position_target_local_ned(
        seq=7,
        time_boot_ms=45678,
        coordinate_frame=bridge.MAV_FRAME_LOCAL_NED,
        type_mask=0x0DC7,
        x=1.5,
        y=-2.25,
        z=-5.0,
        vx=0.5,
        vy=-0.75,
        vz=0.25,
        afx=0.1,
        afy=-0.2,
        afz=0.3,
        yaw=1.25,
        yaw_rate=-0.5,
    )
    assert (
        raw_pt.hex()
        == "fd3300000701015500006eb200000000c03f000010c00000a0c00000003f000040bf0000803ecdcccc3dcdcc4cbe9a99993e0000a03f000000bfc70d01b506"
    )
    f_pt = bridge.decode_frame(raw_pt)
    assert f_pt.msgid == bridge.MSG_POSITION_TARGET_LOCAL_NED
    assert f_pt.fields["time_boot_ms"] == 45678
    assert f_pt.fields["coordinate_frame"] == 1
    assert f_pt.fields["type_mask"] == 0x0DC7
    assert f_pt.fields["x"] == pytest.approx(1.5)
    assert f_pt.fields["y"] == pytest.approx(-2.25)
    assert f_pt.fields["z"] == pytest.approx(-5.0)
    assert f_pt.fields["vx"] == pytest.approx(0.5)
    assert f_pt.fields["vy"] == pytest.approx(-0.75)
    assert f_pt.fields["vz"] == pytest.approx(0.25)
    assert f_pt.fields["afx"] == pytest.approx(0.1)
    assert f_pt.fields["afy"] == pytest.approx(-0.2)
    assert f_pt.fields["afz"] == pytest.approx(0.3)
    assert f_pt.fields["yaw"] == pytest.approx(1.25)
    assert f_pt.fields["yaw_rate"] == pytest.approx(-0.5)

    # Oversized payload rejection (52 > 51)
    with pytest.raises(bridge.FrameError, match="exceeds expected"):
        bridge.decode_frame(
            frame_with(bridge.MSG_POSITION_TARGET_LOCAL_NED, b"\x00" * 52, crc_extra=140)
        )

    # Encoder validation edge cases
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, time_boot_ms=-1)
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, coordinate_frame=256)
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, type_mask=0x10000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, vx=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, yaw_rate=float("inf"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, x=True)  # type: ignore[arg-type]
    with pytest.raises(bridge.FrameError):
        bridge.encode_position_target_local_ned(seq=1, z=10**400)

    # Dynamic byte-exact pymavlink parity across all 35 messages when pymavlink is installed
    try:
        from pymavlink.dialects.v20 import ardupilotmega as m2_apm
    except ImportError:
        m2_apm = None
    if m2_apm is not None:
        class _Sink:
            def write(self, _b: bytes) -> None:
                pass

        mav = m2_apm.MAVLink(_Sink(), srcSystem=1, srcComponent=1)
        assert len(bridge._MESSAGES) >= 35
        for msgid, mdef in bridge._MESSAGES.items():
            cls = m2_apm.mavlink_map[msgid]
            assert cls.msgname == mdef.name
            assert cls.crc_extra == mdef.crc_extra
            assert tuple(cls.ordered_fieldnames) == mdef.field_names

        mav.seq = 7
        assert (
            raw_pt
            == mav.position_target_local_ned_encode(
                45678,
                1,
                0x0DC7,
                1.5,
                -2.25,
                -5.0,
                0.5,
                -0.75,
                0.25,
                0.1,
                -0.2,
                0.3,
                1.25,
                -0.5,
            ).pack(mav)
        )


def test_wave19_adapter_position_target_local_ned_getters_freshness_and_filters() -> None:
    clock = [20.0]
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=lambda: clock[0], stale_after_s=2.0)

    assert adapter.position_target_local_ned() is None
    assert not adapter.position_target_local_ned_fresh()

    # Non-autopilot sources ignored
    transport.inbox.extend([
        bridge.encode_position_target_local_ned(seq=0, vx=3.0, sysid=2, compid=1),
        bridge.encode_position_target_local_ned(seq=1, vx=4.0, sysid=1, compid=190),
    ])
    adapter.poll()
    assert adapter.position_target_local_ned() is None
    assert not adapter.position_target_local_ned_fresh()

    # Accepted autopilot frame populates snapshot accurately
    transport.inbox.append(
        bridge.encode_position_target_local_ned(
            seq=2,
            time_boot_ms=5000,
            coordinate_frame=bridge.MAV_FRAME_LOCAL_NED,
            type_mask=0x05C7,
            x=1.0,
            y=2.0,
            z=-5.0,
            vx=1.25,
            vy=-0.5,
            vz=-0.25,
            afx=0.0,
            afy=0.0,
            afz=0.0,
            yaw=0.5,
            yaw_rate=0.1,
        )
    )
    adapter.poll()
    pt = adapter.position_target_local_ned()
    assert isinstance(pt, bridge.PositionTargetLocalNed)
    assert pt.time_boot_ms == 5000
    assert pt.coordinate_frame == 1
    assert pt.type_mask == 0x05C7
    assert pt.x == pytest.approx(1.0)
    assert pt.y == pytest.approx(2.0)
    assert pt.z == pytest.approx(-5.0)
    assert pt.vx == pytest.approx(1.25)
    assert pt.vy == pytest.approx(-0.5)
    assert pt.vz == pytest.approx(-0.25)
    assert pt.yaw == pytest.approx(0.5)
    assert pt.yaw_rate == pytest.approx(0.1)
    assert pt.updated_s == 20.0
    assert adapter.position_target_local_ned_fresh()

    # Non-finite wire floats dropped fail-closed without clobbering prior snapshot
    nan_pt = frame_with(
        bridge.MSG_POSITION_TARGET_LOCAL_NED,
        struct.pack(
            "<I11fHB",
            6000,
            0.0,
            0.0,
            0.0,
            float("nan"),
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0x05C7,
            1,
        ),
        crc_extra=140,
        seq=3,
    )
    inf_pt = frame_with(
        bridge.MSG_POSITION_TARGET_LOCAL_NED,
        struct.pack(
            "<I11fHB",
            6100,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            float("inf"),
            0x05C7,
            1,
        ),
        crc_extra=140,
        seq=4,
    )
    clock[0] = 21.0
    transport.inbox.extend([nan_pt, inf_pt])
    adapter.poll()
    assert adapter.position_target_local_ned() is pt

    # Freshness expires cleanly after stale_after_s (2.0 s)
    clock[0] = 22.1
    assert not adapter.position_target_local_ned_fresh()
    assert adapter.position_target_local_ned_fresh(max_age_s=5.0)
    assert adapter.position_target_local_ned_fresh(now=21.5)


def test_wave19_attitude_tracking_error_deg_and_adapter_method() -> None:
    # Direct euler_to_quaternion unit checks (components within 1e-12 & unit norm)
    s2 = math.sqrt(0.5)
    for euler, expected_q in (
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0)),
        ((math.pi / 2, 0.0, 0.0), (s2, s2, 0.0, 0.0)),
        ((0.0, math.pi / 2, 0.0), (s2, 0.0, s2, 0.0)),
        ((0.0, 0.0, -math.pi / 2), (s2, 0.0, 0.0, -s2)),
        (
            (0.25, -0.35, 1.1),
            (0.8216075241978137, 0.19495893347532361, -0.08310276295790844, 0.5291937463996195),
        ),
    ):
        q = bridge.euler_to_quaternion(*euler)
        assert len(q) == 4
        assert math.hypot(*q) == pytest.approx(1.0, abs=1e-12)
        for got, want in zip(q, expected_q):
            assert got == pytest.approx(want, abs=1e-12)

    # Zero error for identity and antipodal -q
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1.0, 0.0, 0.0, 0.0)) == pytest.approx(0.0, abs=1e-9)
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (-1.0, 0.0, 0.0, 0.0)) == pytest.approx(0.0, abs=1e-9)

    # Pure axis rotations
    assert bridge.attitude_tracking_error_deg(math.radians(30.0), 0.0, 0.0, (1.0, 0.0, 0.0, 0.0)) == pytest.approx(30.0, abs=1e-6)
    assert bridge.attitude_tracking_error_deg(0.0, math.radians(-25.0), 0.0, (1.0, 0.0, 0.0, 0.0)) == pytest.approx(25.0, abs=1e-6)
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, math.radians(90.0), (1.0, 0.0, 0.0, 0.0)) == pytest.approx(90.0, abs=1e-6)
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, math.radians(180.0), (1.0, 0.0, 0.0, 0.0)) == pytest.approx(180.0, abs=1e-6)
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, math.radians(-90.0), (1.0, 0.0, 0.0, 0.0)) == pytest.approx(90.0, abs=1e-6)

    # Combined ZYX Euler matches ArduPilot AP_Math/quaternion.cpp exactly (and scales/antipodal)
    q_ref = bridge.euler_to_quaternion(0.25, -0.35, 1.1)
    assert bridge.attitude_tracking_error_deg(0.25, -0.35, 1.1, q_ref) == pytest.approx(0.0, abs=1e-5)
    assert bridge.attitude_tracking_error_deg(0.25, -0.35, 1.1, tuple(-c for c in q_ref)) == pytest.approx(0.0, abs=1e-5)
    assert bridge.attitude_tracking_error_deg(0.25, -0.35, 1.1, tuple(3.5 * c for c in q_ref)) == pytest.approx(0.0, abs=1e-5)
    # Huge finite target_q still normalizes via math.hypot without intermediate overflow
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1e200, 0.0, 0.0, 0.0)) == pytest.approx(0.0, abs=1e-6)

    # Fail-closed None on non-finite, bool, oversized int, wrong shape/type, or degenerate norm
    assert bridge.attitude_tracking_error_deg(float("nan"), 0.0, 0.0, (1.0, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, float("inf"), 0.0, (1.0, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, -float("inf"), (1.0, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(True, 0.0, 0.0, (1.0, 0.0, 0.0, 0.0)) is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(10**400, 0.0, 0.0, (1.0, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1.0, float("nan"), 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (True, 0.0, 0.0, 0.0)) is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (10**400, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1.0, 0.0, 0.0)) is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1.0, 0.0, 0.0, 0.0, 0.0)) is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, "1000") is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, None) is None  # type: ignore[arg-type]
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (0.0, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1e-7, 0.0, 0.0, 0.0)) is None
    assert bridge.attitude_tracking_error_deg(0.0, 0.0, 0.0, (1e308, 1e308, 1e308, 1e308)) is None

    # Adapter convenience method requires both fresh ATTITUDE and fresh ATTITUDE_TARGET
    clock = [30.0]
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=lambda: clock[0], stale_after_s=2.0)
    assert adapter.attitude_tracking_error_deg() is None

    # Only ATTITUDE -> None
    transport.inbox.append(
        bridge.encode_attitude(seq=0, time_boot_ms=1000, roll=0.1, pitch=-0.2, yaw=-1.2)
    )
    adapter.poll()
    assert adapter.attitude_tracking_error_deg() is None

    # Add matching ATTITUDE_TARGET (including negative yaw normalization invariance)
    q_match = bridge.euler_to_quaternion(0.1, -0.2, -1.2)
    transport.inbox.append(
        bridge.encode_attitude_target(seq=1, time_boot_ms=1000, q=q_match, thrust=0.5)
    )
    adapter.poll()
    assert adapter.attitude_tracking_error_deg() == pytest.approx(0.0, abs=1e-4)

    # Target shifted by 15 deg in roll
    q_shifted = bridge.euler_to_quaternion(0.1 + math.radians(15.0), -0.2, -1.2)
    clock[0] = 30.5
    transport.inbox.append(
        bridge.encode_attitude_target(seq=2, time_boot_ms=1500, q=q_shifted, thrust=0.5)
    )
    adapter.poll()
    err = adapter.attitude_tracking_error_deg()
    assert err is not None and err == pytest.approx(15.0, abs=1e-3)

    # ATTITUDE becomes stale while ATTITUDE_TARGET is still fresh -> None
    clock[0] = 32.2
    assert not adapter.attitude_state_fresh()
    assert adapter.attitude_target_fresh()
    assert adapter.attitude_tracking_error_deg() is None
    assert adapter.attitude_tracking_error_deg(max_age_s=5.0) == pytest.approx(15.0, abs=1e-3)

    # Degenerate zero-norm ATTITUDE_TARGET.q -> None
    clock[0] = 32.3
    transport.inbox.extend([
        bridge.encode_attitude(seq=3, time_boot_ms=3300, roll=0.0, pitch=0.0, yaw=0.0),
        bridge.encode_attitude_target(seq=4, time_boot_ms=3300, q=(0.0, 0.0, 0.0, 0.0), thrust=0.5),
    ])
    adapter.poll()
    assert adapter.attitude_tracking_error_deg() is None


def test_wave21_encode_decode_39msg_and_pymavlink_parity() -> None:
    assert len(bridge.MESSAGE_NAMES) == 39
    assert bridge.MSG_ATTITUDE_QUATERNION == 31
    assert bridge.MSG_SCALED_IMU2 == 116
    assert bridge.MSG_SCALED_PRESSURE2 == 137
    assert bridge.MSG_ESC_TELEMETRY_1_TO_4 == 11030

    # Golden wire vectors verified byte-for-byte against pymavlink==2.4.50 ardupilotmega v20 dialect
    raw_aq = bridge.encode_attitude_quaternion(
        seq=11,
        time_boot_ms=12345,
        q1=0.70710677,
        q2=0.0,
        q3=0.70710677,
        q4=0.0,
        rollspeed=0.01,
        pitchspeed=-0.02,
        yawspeed=0.03,
        repr_offset_q=(1.0, 0.0, 0.0, 0.0),
    )
    assert (
        raw_aq.hex()
        == "fd2400000b01011f000039300000f304353f00000000f304353f000000000ad7233c0ad7a3bc8fc2f53c0000803f764e"
    )
    f_aq = bridge.decode_frame(raw_aq)
    assert f_aq.msgid == bridge.MSG_ATTITUDE_QUATERNION
    assert f_aq.fields["time_boot_ms"] == 12345
    assert f_aq.fields["q1"] == pytest.approx(0.70710677, rel=1e-6)
    assert f_aq.fields["q3"] == pytest.approx(0.70710677, rel=1e-6)
    assert f_aq.fields["repr_offset_q"] == pytest.approx((1.0, 0.0, 0.0, 0.0))

    raw_imu2 = bridge.encode_scaled_imu2(
        seq=12,
        time_boot_ms=23456,
        xacc=10,
        yacc=-20,
        zacc=-1000,
        xgyro=5,
        ygyro=-6,
        zgyro=7,
        xmag=100,
        ymag=-200,
        zmag=300,
        temperature=2650,
    )
    assert (
        raw_imu2.hex()
        == "fd1800000c0101740000a05b00000a00ecff18fc0500faff0700640038ff2c015a0a3838"
    )
    f_imu2 = bridge.decode_frame(raw_imu2)
    assert f_imu2.msgid == bridge.MSG_SCALED_IMU2
    assert f_imu2.fields["zacc"] == -1000 and f_imu2.fields["temperature"] == 2650

    raw_sp2 = bridge.encode_scaled_pressure2(
        seq=13,
        time_boot_ms=34567,
        press_abs=1013.25,
        press_diff=0.5,
        temperature=2500,
        temperature_press_diff=2450,
    )
    assert raw_sp2.hex() == "fd1000000d01018900000787000000507d440000003fc40992098d87"
    f_sp2 = bridge.decode_frame(raw_sp2)
    assert f_sp2.msgid == bridge.MSG_SCALED_PRESSURE2
    assert f_sp2.fields["press_abs"] == pytest.approx(1013.25)
    assert f_sp2.fields["temperature_press_diff"] == 2450

    raw_esc = bridge.encode_esc_telemetry_1_to_4(
        seq=14,
        temperature=(32, 33, 34, 35),
        voltage=(1680, 1675, 1670, 1665),
        current=(80, 85, 90, 95),
        totalcurrent=(10, 11, 12, 13),
        rpm=(5200, 5210, 5190, 5205),
        count=(100, 101, 102, 103),
    )
    assert (
        raw_esc.hex()
        == "fd2c00000e0101162b0090068b0686068106500055005a005f000a000b000c000d0050145a1446145514640065006600670020212223292b"
    )
    f_esc = bridge.decode_frame(raw_esc)
    assert f_esc.msgid == bridge.MSG_ESC_TELEMETRY_1_TO_4
    assert f_esc.fields["temperature"] == (32, 33, 34, 35)
    assert f_esc.fields["voltage"] == (1680, 1675, 1670, 1665)
    assert f_esc.fields["current"] == (80, 85, 90, 95)
    assert f_esc.fields["totalcurrent"] == (10, 11, 12, 13)
    assert f_esc.fields["rpm"] == (5200, 5210, 5190, 5205)
    assert f_esc.fields["count"] == (100, 101, 102, 103)

    # Zero-trimmed base payload decoding (MAVLink 2 zero extension)
    raw_aq_base = bridge.encode_attitude_quaternion(seq=15, q1=1.0, q2=0.0, q3=0.0, q4=0.0)
    assert bridge.decode_frame(raw_aq_base).fields["repr_offset_q"] == (0.0, 0.0, 0.0, 0.0)

    # Oversized payload rejections
    for msgid, over_len, crc_ex in (
        (bridge.MSG_ATTITUDE_QUATERNION, 49, 246),
        (bridge.MSG_SCALED_IMU2, 25, 76),
        (bridge.MSG_SCALED_PRESSURE2, 17, 195),
        (bridge.MSG_ESC_TELEMETRY_1_TO_4, 45, 144),
    ):
        with pytest.raises(bridge.FrameError, match="exceeds expected"):
            bridge.decode_frame(frame_with(msgid, b"\x00" * over_len, crc_extra=crc_ex))

    # Encoder fail-closed validation edge cases
    for bad_aq in (
        {"q1": 0.0, "q2": 0.0, "q3": 0.0, "q4": 0.0},
        {"q1": 1e-7, "q2": 0.0, "q3": 0.0, "q4": 0.0},
        {"q1": float("nan")},
        {"q2": float("inf")},
        {"q1": True},
        {"q1": 10**400},
        {"repr_offset_q": (1.0, 0.0, 0.0)},
        {"repr_offset_q": "1000"},
        {"repr_offset_q": memoryview(b"1234")},
        {"repr_offset_q": (float("nan"), 0.0, 0.0, 0.0)},
    ):
        with pytest.raises(bridge.FrameError):
            bridge.encode_attitude_quaternion(seq=1, **bad_aq)  # type: ignore[arg-type]

    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_imu2(seq=1, xacc=40000)
    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_pressure2(seq=1, press_abs=float("nan"))
    with pytest.raises(bridge.FrameError):
        bridge.encode_scaled_pressure2(seq=1, press_diff=True)  # type: ignore[arg-type]
    for bad_esc in (
        {"temperature": (256, 0, 0, 0)},
        {"temperature": (-1, 0, 0, 0)},
        {"temperature": (30, 30, 30)},
        {"temperature": b"\x20\x20\x20\x20"},
        {"temperature": memoryview(b"\x20\x20\x20\x20")},
        {"rpm": (70000, 0, 0, 0)},
        {"rpm": (True, 0, 0, 0)},
        {"voltage": (1000, 1000, 1000, 1000, 1000)},
    ):
        with pytest.raises(bridge.FrameError):
            bridge.encode_esc_telemetry_1_to_4(seq=1, **bad_esc)  # type: ignore[arg-type]

    # Dynamic byte-exact pymavlink parity across ALL 39 messages when pymavlink is installed
    try:
        from pymavlink.dialects.v20 import ardupilotmega as m2_apm
    except ImportError:
        m2_apm = None
    if m2_apm is not None:
        class _Sink:
            def write(self, _b: bytes) -> None:
                pass

        mav = m2_apm.MAVLink(_Sink(), srcSystem=1, srcComponent=1)
        assert len(bridge._MESSAGES) == 39
        for msgid, mdef in bridge._MESSAGES.items():
            cls = m2_apm.mavlink_map[msgid]
            assert cls.msgname == mdef.name
            assert cls.crc_extra == mdef.crc_extra
            assert tuple(cls.ordered_fieldnames) == mdef.field_names

        mav.seq = 11
        assert raw_aq == mav.attitude_quaternion_encode(
            12345, 0.70710677, 0.0, 0.70710677, 0.0, 0.01, -0.02, 0.03, [1.0, 0.0, 0.0, 0.0]
        ).pack(mav)
        mav.seq = 12
        assert raw_imu2 == mav.scaled_imu2_encode(
            23456, 10, -20, -1000, 5, -6, 7, 100, -200, 300, 2650
        ).pack(mav)
        mav.seq = 13
        assert raw_sp2 == mav.scaled_pressure2_encode(
            34567, 1013.25, 0.5, 2500, 2450
        ).pack(mav)
        mav.seq = 14
        assert raw_esc == mav.esc_telemetry_1_to_4_encode(
            [32, 33, 34, 35],
            [1680, 1675, 1670, 1665],
            [80, 85, 90, 95],
            [10, 11, 12, 13],
            [5200, 5210, 5190, 5205],
            [100, 101, 102, 103],
        ).pack(mav)


def test_wave21_adapter_redundancy_esc_getters_freshness_and_helpers() -> None:
    clock = [40.0]
    transport = FakeTransport()
    adapter = bridge.MavlinkAdapter(transport, clock=lambda: clock[0], stale_after_s=2.0)

    assert adapter.attitude_quaternion() is None
    assert not adapter.attitude_quaternion_fresh()
    assert adapter.scaled_imu2() is None
    assert not adapter.scaled_imu2_fresh()
    assert adapter.imu_disagreement_g() is None
    assert adapter.scaled_pressure2() is None
    assert not adapter.scaled_pressure2_fresh()
    assert adapter.baro_discrepancy_hpa() is None
    assert adapter.esc_telemetry_1_to_4() is None
    assert not adapter.esc_telemetry_1_to_4_fresh()

    # Non-autopilot sources ignored fail-closed across all 4 messages
    transport.inbox.extend([
        bridge.encode_attitude_quaternion(seq=0, sysid=2, compid=1),
        bridge.encode_scaled_imu2(seq=1, zacc=-1000, sysid=1, compid=190),
        bridge.encode_scaled_pressure2(seq=2, press_abs=1013.0, sysid=2, compid=1),
        bridge.encode_esc_telemetry_1_to_4(seq=3, rpm=(5000, 5000, 5000, 5000), sysid=1, compid=190),
    ])
    adapter.poll()
    assert adapter.attitude_quaternion() is None
    assert adapter.scaled_imu2() is None
    assert adapter.scaled_pressure2() is None
    assert adapter.esc_telemetry_1_to_4() is None

    # Valid autopilot frames populate all 4 snapshots + dual-sensor disagreement helpers
    transport.inbox.extend([
        bridge.encode_attitude_quaternion(
            seq=4, time_boot_ms=1000, q1=1.0, q2=0.0, q3=0.0, q4=0.0, rollspeed=0.05
        ),
        bridge.encode_scaled_imu(seq=5, time_boot_ms=1000, xacc=0, yacc=0, zacc=-1000),
        bridge.encode_scaled_imu2(seq=6, time_boot_ms=1000, xacc=300, yacc=400, zacc=-1000),
        bridge.encode_scaled_pressure(seq=7, time_boot_ms=1000, press_abs=1013.25),
        bridge.encode_scaled_pressure2(seq=8, time_boot_ms=1000, press_abs=1010.75),
        bridge.encode_esc_telemetry_1_to_4(
            seq=9,
            temperature=(32, 35, 31, 33),
            voltage=(1680, 1670, 1660, 1650),
            current=(120, 125, 118, 122),
            totalcurrent=(50, 51, 52, 53),
            rpm=(5000, 4000, 5000, 5000),
            count=(10, 11, 12, 13),
        ),
    ])
    adapter.poll()

    aq = adapter.attitude_quaternion()
    assert isinstance(aq, bridge.AttitudeQuaternion)
    assert aq.q == pytest.approx((1.0, 0.0, 0.0, 0.0))
    assert aq.rollspeed == pytest.approx(0.05)
    assert adapter.attitude_quaternion_fresh()

    imu2 = adapter.scaled_imu2()
    assert isinstance(imu2, bridge.ScaledImu) and imu2.xacc == 300 and imu2.yacc == 400
    assert adapter.scaled_imu2_fresh()
    assert adapter.imu_disagreement_g() == pytest.approx(0.5, abs=1e-6)

    sp2 = adapter.scaled_pressure2()
    assert isinstance(sp2, bridge.ScaledPressure) and sp2.press_abs == pytest.approx(1010.75)
    assert adapter.scaled_pressure2_fresh()
    assert adapter.baro_discrepancy_hpa() == pytest.approx(2.5, abs=1e-5)

    esc = adapter.esc_telemetry_1_to_4()
    assert isinstance(esc, bridge.EscTelemetry1To4)
    assert esc.voltage_v == pytest.approx((16.8, 16.7, 16.6, 16.5))
    assert esc.current_a == pytest.approx((1.2, 1.25, 1.18, 1.22))
    assert esc.max_rpm == 5000
    assert esc.max_temp_c == 35
    assert esc.rpm_imbalance_pct() == pytest.approx(20.0, abs=1e-6)
    assert adapter.esc_telemetry_1_to_4_fresh()

    # Fail-closed wire drop on zero-norm / NaN ATTITUDE_QUATERNION and NaN SCALED_PRESSURE2
    clock[0] = 40.5
    zero_aq = frame_with(
        bridge.MSG_ATTITUDE_QUATERNION,
        struct.pack("<Ifffffff4f", 1500, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        crc_extra=246,
        seq=10,
    )
    nan_aq = frame_with(
        bridge.MSG_ATTITUDE_QUATERNION,
        struct.pack("<Ifffffff4f", 1600, float("nan"), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        crc_extra=246,
        seq=11,
    )
    nan_sp2 = frame_with(
        bridge.MSG_SCALED_PRESSURE2,
        struct.pack("<Iffhh", 1700, float("nan"), 0.0, 2500, 2500),
        crc_extra=195,
        seq=12,
    )
    transport.inbox.extend([zero_aq, nan_aq, nan_sp2])
    adapter.poll()
    assert adapter.attitude_quaternion() is aq
    assert adapter.scaled_pressure2() is sp2

    # Dual-freshness requirement: refresh only IMU1 / BARO1 while IMU2 / BARO2 expire -> None!
    clock[0] = 41.5
    transport.inbox.extend([
        bridge.encode_scaled_imu(seq=13, time_boot_ms=2500, xacc=0, yacc=0, zacc=-1000),
        bridge.encode_scaled_pressure(seq=14, time_boot_ms=2500, press_abs=1013.25),
    ])
    adapter.poll()
    clock[0] = 42.2  # IMU1/BARO1 age=0.7s (fresh), IMU2/BARO2 age=2.2s (stale > 2.0s)
    assert adapter.scaled_imu_fresh() and not adapter.scaled_imu2_fresh()
    assert adapter.imu_disagreement_g() is None
    assert adapter.imu_disagreement_g(max_age_s=5.0) == pytest.approx(0.5, abs=1e-6)
    assert adapter.scaled_pressure_fresh() and not adapter.scaled_pressure2_fresh()
    assert adapter.baro_discrepancy_hpa() is None
    assert adapter.baro_discrepancy_hpa(max_age_s=5.0) == pytest.approx(2.5, abs=1e-5)
    assert not adapter.attitude_quaternion_fresh()
    assert not adapter.esc_telemetry_1_to_4_fresh()

    # Pure helper edge cases: dead-motor-in-flight vs all-idle-on-ground, invalid inputs -> None
    def _esc(rpm_vals: object) -> bridge.EscTelemetry1To4:
        return bridge.EscTelemetry1To4(
            temperature_c=(30, 30, 30, 30),
            voltage_v=(16.8, 16.8, 16.8, 16.8),
            current_a=(1.0, 1.0, 1.0, 1.0),
            totalcurrent_mah=(10, 10, 10, 10),
            rpm=rpm_vals,  # type: ignore[arg-type]
            count=(1, 1, 1, 1),
            updated_s=1.0,
        )

    assert _esc((0, 0, 0, 0)).rpm_imbalance_pct() == 0.0
    assert _esc((50, 80, 90, 99)).rpm_imbalance_pct(min_active_rpm=100) == 0.0
    assert _esc((5000, 5000, 5000, 5000)).rpm_imbalance_pct() == 0.0
    assert _esc((6000, 4800, 5400, 5400)).rpm_imbalance_pct() == pytest.approx(20.0)
    # Dead motor in flight (1 or 3 stalled while others spin) MUST report 100.0% imbalance!
    assert _esc((5000, 0, 5000, 5000)).rpm_imbalance_pct() == pytest.approx(100.0)
    assert _esc((5000, 0, 0, 0)).rpm_imbalance_pct() == pytest.approx(100.0)
    assert _esc((5000, 50, 5000, 5000)).rpm_imbalance_pct() == pytest.approx(99.0)
    # Fail-closed None on invalid min_active_rpm or malformed rpm channels
    assert _esc((5000, 5000, 5000, 5000)).rpm_imbalance_pct(min_active_rpm=0) is None
    assert _esc((5000, 5000, 5000, 5000)).rpm_imbalance_pct(min_active_rpm=-10) is None
    assert _esc((5000, 5000, 5000, 5000)).rpm_imbalance_pct(min_active_rpm=True) is None  # type: ignore[arg-type]
    assert _esc((5000, -1, 5000, 5000)).rpm_imbalance_pct() is None
    assert _esc((5000, True, 5000, 5000)).rpm_imbalance_pct() is None
    assert _esc((5000, 5000, 5000)).rpm_imbalance_pct() is None
    # Empty tuples guard max_rpm and max_temp_c (matching ServoOutputRaw.max_servo_raw_us)
    empty_esc = bridge.EscTelemetry1To4(
        temperature_c=(),  # type: ignore[arg-type]
        voltage_v=(),  # type: ignore[arg-type]
        current_a=(),  # type: ignore[arg-type]
        totalcurrent_mah=(),  # type: ignore[arg-type]
        rpm=(),  # type: ignore[arg-type]
        count=(),  # type: ignore[arg-type]
        updated_s=1.0,
    )
    assert empty_esc.max_rpm == 0
    assert empty_esc.max_temp_c == 0
    assert empty_esc.rpm_imbalance_pct() is None

    assert bridge.imu_disagreement_g(None, imu2) is None
    assert bridge.imu_disagreement_g(imu2, None) is None
    assert bridge.baro_discrepancy_hpa(None, sp2) is None
    assert bridge.baro_discrepancy_hpa(sp2, None) is None
    bad_baro = bridge.ScaledPressure(0, float("nan"), 0.0, 0, 0, 1.0)
    assert bridge.baro_discrepancy_hpa(sp2, bad_baro) is None
    bad_imu = bridge.ScaledImu(0, True, 0, -1000, 0, 0, 0, 0, 0, 0, 0, 1.0)  # type: ignore[arg-type]
    assert bridge.imu_disagreement_g(imu2, bad_imu) is None


def test_sitl_bridge_modular_acyclic_dag_and_reexports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 4-module acyclic sitl_bridge DAG, __all__ parity, isolated imports, and bidirectional monkeypatch parity."""
    from follow_me import sitl_telemetry, sitl_transports, sitl_wire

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

    wire_path = pkg_dir / "sitl_wire.py"
    telemetry_path = pkg_dir / "sitl_telemetry.py"
    transports_path = pkg_dir / "sitl_transports.py"
    facade_path = pkg_dir / "sitl_bridge.py"

    wire_imports = _follow_me_imports(wire_path)
    telemetry_imports = _follow_me_imports(telemetry_path)
    transports_imports = _follow_me_imports(transports_path)
    facade_imports = _follow_me_imports(facade_path)

    # 1. Strictly acyclic downward DAG: sitl_wire (leaf) -> sitl_telemetry / sitl_transports -> sitl_bridge.
    assert wire_imports == set()
    assert telemetry_imports == {"follow_me.sitl_wire"}
    assert transports_imports == {"follow_me.sitl_wire"}
    assert facade_imports == {
        "follow_me.sitl_wire",
        "follow_me.sitl_telemetry",
        "follow_me.sitl_transports",
        "follow_me.companion",
        "follow_me.controller",
        "follow_me.motion",
    }

    # Zero `sys` imports or upward facade coupling in lower layers; zero `struct` import in sitl_transports.
    for sub_path in (wire_path, telemetry_path, transports_path):
        sub_tree = ast.parse(sub_path.read_text(encoding="utf-8"))
        for node in ast.walk(sub_tree):
            if isinstance(node, ast.Import):
                assert all(a.name != "sys" for a in node.names), sub_path.name
                if sub_path is transports_path:
                    assert all(a.name != "struct" for a in node.names), sub_path.name
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "sys", sub_path.name
                if sub_path is transports_path:
                    assert node.module != "struct", sub_path.name
            elif isinstance(node, ast.Name):
                assert node.id != "_facade_attr", sub_path.name
            elif isinstance(node, ast.Attribute):
                assert node.attr != "_facade_attr", sub_path.name

    # 2. Disjoint top-level defs & __all__ ownership parity.
    wire_defs = _top_level_defs(wire_path)
    telemetry_defs = _top_level_defs(telemetry_path)
    transports_defs = _top_level_defs(transports_path)
    facade_defs = _top_level_defs(facade_path)
    assert wire_defs.isdisjoint(telemetry_defs)
    assert wire_defs.isdisjoint(transports_defs)
    assert telemetry_defs.isdisjoint(transports_defs)
    assert facade_defs.isdisjoint(wire_defs | telemetry_defs | transports_defs)
    assert facade_defs <= {
        "_PendingStatusText",
        "_SitlBridgeFacadeModule",
        "MavlinkAdapter",
        "StaleStateError",
    }
    assert bridge.json is json
    assert bridge._OWNER_MODULES["json"] is sitl_transports

    wire_all = _ast_all(wire_path)
    telemetry_all = _ast_all(telemetry_path)
    transports_all = _ast_all(transports_path)
    facade_all = _ast_all(facade_path)
    assert sitl_wire.__all__ == wire_all
    assert sitl_telemetry.__all__ == telemetry_all
    assert sitl_transports.__all__ == transports_all
    assert bridge.__all__ == facade_all
    assert len(wire_all) == 220
    assert len(telemetry_all) == 37
    assert len(transports_all) == 17
    assert len(facade_all) == 282
    assert set(wire_all).isdisjoint(telemetry_all)
    assert set(wire_all).isdisjoint(transports_all)
    assert set(telemetry_all).isdisjoint(transports_all)
    facade_own = {
        "DEFAULT_CLIMB_SPEED_MPS",
        "DEFAULT_HOVER_SPEED_MPS",
        "DEFAULT_STALE_AFTER_S",
        "DEFAULT_YAW_RATE_DPS",
        "KILL_THRESHOLD_US",
        "MIN_HEADING_SPEED_MPS",
        "MavlinkAdapter",
        "StaleStateError",
    }
    assert set(facade_all) == set(wire_all) | set(telemetry_all) | set(transports_all) | facade_own
    for own_name in facade_own:
        assert own_name not in bridge._OWNER_MODULES

    for owner_mod, symbols in (
        (sitl_wire, wire_all),
        (sitl_telemetry, telemetry_all),
        (sitl_transports, transports_all),
    ):
        for name in symbols:
            assert getattr(bridge, name) is getattr(owner_mod, name), name
            assert bridge._OWNER_MODULES[name] is owner_mod, name

    # Private `from follow_me.sitl_*` imports in sitl_bridge.py restricted strictly to 3 external test seams.
    facade_tree = ast.parse(facade_path.read_text(encoding="utf-8"))
    private_from_submodules: set[str] = set()
    for node in facade_tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in {
            "follow_me.sitl_wire",
            "follow_me.sitl_telemetry",
            "follow_me.sitl_transports",
        }:
            for alias in node.names:
                if alias.name.startswith("_"):
                    private_from_submodules.add(alias.name)
    assert private_from_submodules == {
        "_MESSAGES",
        "_datagram_has_global_position",
        "_normalize_heading_deg",
    }

    # 3. Isolated subprocess: import sitl_transports & sitl_telemetry directly without loading sitl_bridge.
    env = dict(os.environ)
    src_path = str(pkg_dir.parent)
    env["PYTHONPATH"] = (
        src_path if not env.get("PYTHONPATH") else f"{src_path}{os.pathsep}{env['PYTHONPATH']}"
    )
    isolated_code = "\n".join(
        [
            "import sys",
            "import follow_me.sitl_transports as transports",
            "import follow_me.sitl_telemetry as telemetry",
            "import follow_me.sitl_wire as wire",
            "assert 'follow_me.sitl_bridge' not in sys.modules",
            "hb = wire.encode_heartbeat(seq=1)",
            "frame = wire.decode_frame(hb)",
            "assert frame.msgid == wire.MSG_HEARTBEAT",
            "cap = [transports.CapturedFrame(t_s=0.1, direction='in', data=hb)]",
            "doc = transports.dumps_capture_json(cap)",
            "loaded = transports.loads_capture_json(doc)",
            "assert len(loaded) == 1 and loaded[0].data == hb",
            "replay = transports.ReplayTransport(loaded)",
            "assert replay.poll() == []",
            "replay.advance_to(0.1)",
            "assert replay.poll() == [hb]",
            "q = telemetry.euler_to_quaternion(0.0, 0.0, 0.0)",
            "assert len(q) == 4 and abs(q[0] - 1.0) < 1e-9",
            "imu1 = telemetry.ScaledImu(0, 0, 0, -1000, 0, 0, 0, 0, 0, 0, 0, 1.0)",
            "imu2 = telemetry.ScaledImu(0, 300, 400, -1000, 0, 0, 0, 0, 0, 0, 0, 1.0)",
            "assert abs(telemetry.imu_disagreement_g(imu1, imu2) - 0.5) < 1e-6",
            "assert abs(telemetry.baro_discrepancy_hpa(telemetry.ScaledPressure(0, 1013.0, 0.0, 0, 0, 1.0), telemetry.ScaledPressure(0, 1010.5, 0.0, 0, 0, 1.0)) - 2.5) < 1e-6",
            "assert 'follow_me.sitl_bridge' not in sys.modules",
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

    # 4. Bidirectional monkeypatching while `follow_me.sitl_bridge` is loaded:
    # 4a. `decode_frame` patched via sitl_wire OR sitl_bridge intercepts both MavlinkAdapter.poll & AltitudeRefreshTransport.poll.
    decode_calls: list[str] = []
    orig_decode = sitl_wire.decode_frame

    def _spy_decode_wire(datagram: bytes, *, signing: Any = None, commit_signature: bool = True) -> Any:
        decode_calls.append("wire")
        return orig_decode(datagram, signing=signing, commit_signature=commit_signature)

    def _spy_decode_facade(datagram: bytes, *, signing: Any = None, commit_signature: bool = True) -> Any:
        decode_calls.append("facade")
        return orig_decode(datagram, signing=signing, commit_signature=commit_signature)

    hb_frame = sitl_wire.encode_heartbeat(seq=0)
    clock = Clock(10.0)

    monkeypatch.setattr(sitl_wire, "decode_frame", _spy_decode_wire)
    assert bridge.decode_frame is _spy_decode_wire
    t_adapter = FakeTransport()
    t_adapter.inbox.append(hb_frame)
    adapter = bridge.MavlinkAdapter(t_adapter, clock=clock)
    adapter.poll()
    t_alt = FakeTransport()
    t_alt.inbox.append(hb_frame)
    alt_transport = sitl_transports.AltitudeRefreshTransport(t_alt, clock=clock)
    alt_transport.poll()
    assert decode_calls == ["wire", "wire"]

    decode_calls.clear()
    monkeypatch.setattr(bridge, "decode_frame", _spy_decode_facade)
    assert sitl_wire.decode_frame is _spy_decode_facade
    t_adapter.inbox.append(hb_frame)
    adapter.poll()
    t_alt.inbox.append(hb_frame)
    alt_transport.poll()
    assert decode_calls == ["facade", "facade"]

    # 4b. `DEFAULT_MAX_CAPTURED_FRAMES` patched via sitl_transports OR sitl_bridge affects RecordingTransport & loads_capture_json.
    two_frames = [
        sitl_transports.CapturedFrame(t_s=0.1, direction="in", data=hb_frame),
        sitl_transports.CapturedFrame(t_s=0.2, direction="in", data=hb_frame),
    ]
    two_frames_doc = sitl_transports.dumps_capture_json(two_frames)

    monkeypatch.setattr(sitl_transports, "DEFAULT_MAX_CAPTURED_FRAMES", 1)
    assert bridge.DEFAULT_MAX_CAPTURED_FRAMES == 1
    rec_sub = sitl_transports.RecordingTransport(FakeTransport(), clock=clock)
    assert rec_sub._frames.maxlen == 1
    with pytest.raises(ValueError, match="exceeds max_frames 1"):
        sitl_transports.loads_capture_json(two_frames_doc)

    monkeypatch.setattr(bridge, "DEFAULT_MAX_CAPTURED_FRAMES", 2)
    assert sitl_transports.DEFAULT_MAX_CAPTURED_FRAMES == 2
    rec_fac = bridge.RecordingTransport(FakeTransport(), clock=clock)
    assert rec_fac._frames.maxlen == 2
    assert len(bridge.loads_capture_json(two_frames_doc)) == 2

    # 4c. `imu_disagreement_g` patched via sitl_telemetry OR sitl_bridge intercepts MavlinkAdapter.imu_disagreement_g().
    imu_calls: list[str] = []
    orig_imu_diff = sitl_telemetry.imu_disagreement_g

    def _spy_imu_sub(imu1: Any, imu2: Any) -> float | None:
        imu_calls.append("telemetry")
        return orig_imu_diff(imu1, imu2)

    def _spy_imu_fac(imu1: Any, imu2: Any) -> float | None:
        imu_calls.append("facade")
        return orig_imu_diff(imu1, imu2)

    t_adapter.inbox.extend([
        sitl_wire.encode_scaled_imu(seq=1, xacc=0, yacc=0, zacc=-1000),
        sitl_wire.encode_scaled_imu2(seq=2, xacc=300, yacc=400, zacc=-1000),
    ])
    adapter.poll()

    monkeypatch.setattr(sitl_telemetry, "imu_disagreement_g", _spy_imu_sub)
    assert bridge.imu_disagreement_g is _spy_imu_sub
    assert adapter.imu_disagreement_g() == pytest.approx(0.5, abs=1e-6)
    assert imu_calls == ["telemetry"]

    imu_calls.clear()
    monkeypatch.setattr(bridge, "imu_disagreement_g", _spy_imu_fac)
    assert sitl_telemetry.imu_disagreement_g is _spy_imu_fac
    assert adapter.imu_disagreement_g() == pytest.approx(0.5, abs=1e-6)
    assert imu_calls == ["facade"]

    # 4d. `export_capture_dict` patched via sitl_transports OR sitl_bridge intercepts dumps_capture_json.
    export_calls: list[str] = []
    orig_export = sitl_transports.export_capture_dict

    def _spy_export_sub(*args: Any, **kwargs: Any) -> dict[str, object]:
        export_calls.append("transports")
        return orig_export(*args, **kwargs)

    def _spy_export_fac(*args: Any, **kwargs: Any) -> dict[str, object]:
        export_calls.append("facade")
        return orig_export(*args, **kwargs)

    monkeypatch.setattr(sitl_transports, "export_capture_dict", _spy_export_sub)
    assert bridge.export_capture_dict is _spy_export_sub
    assert bridge.dumps_capture_json(two_frames) == two_frames_doc
    assert export_calls == ["transports"]

    export_calls.clear()
    monkeypatch.setattr(bridge, "export_capture_dict", _spy_export_fac)
    assert sitl_transports.export_capture_dict is _spy_export_fac
    assert sitl_transports.dumps_capture_json(two_frames) == two_frames_doc
    assert export_calls == ["facade"]

    # 4e. `sitl_bridge.json` bidirectional replacement and `sitl_bridge.json.loads` parity.
    json_calls: list[int] = []
    orig_json_loads = json.loads

    def _spy_json_loads(s: str, *args: Any, **kwargs: Any) -> Any:
        json_calls.append(len(s))
        return orig_json_loads(s, *args, **kwargs)

    monkeypatch.setattr(bridge.json, "loads", _spy_json_loads)
    env_loaded = sitl_transports.loads_capture_envelope(two_frames_doc)
    assert len(env_loaded.frames) == 2
    assert len(json_calls) == 1

    fake_json_calls: list[str] = []

    class _FakeJsonModule:
        def loads(self, s: str, *args: Any, **kwargs: Any) -> Any:
            fake_json_calls.append("loads")
            return orig_json_loads(s, *args, **kwargs)

        def dumps(self, obj: Any, *args: Any, **kwargs: Any) -> str:
            fake_json_calls.append("dumps")
            return json.dumps(obj, *args, **kwargs)

    fake_json = _FakeJsonModule()
    monkeypatch.setattr(bridge, "json", fake_json)
    assert sitl_transports.json is fake_json
    assert bridge.json is fake_json
    assert len(sitl_transports.loads_capture_envelope(two_frames_doc).frames) == 2
    assert fake_json_calls == ["loads"]

    fake_json_calls.clear()
    fake_json_2 = _FakeJsonModule()
    monkeypatch.setattr(sitl_transports, "json", fake_json_2)
    assert bridge.json is fake_json_2
    assert bridge.dumps_capture_json(two_frames) == two_frames_doc
    assert fake_json_calls == ["dumps"]

    # 4f. `_SitlBridgeFacadeModule.__delattr__` is authoritative on owning submodule.
    orig_export_attr = sitl_transports.export_capture_dict
    try:
        # Delete via submodule, then delete via facade -> must raise AttributeError.
        delattr(sitl_transports, "export_capture_dict")
        with pytest.raises(AttributeError):
            delattr(bridge, "export_capture_dict")

        # Restore via submodule, delete via facade -> succeeds; restore via submodule,
        # delete via facade again (with no cached facade shadow) -> still succeeds atomically.
        setattr(sitl_transports, "export_capture_dict", orig_export_attr)
        delattr(bridge, "export_capture_dict")
        assert not hasattr(sitl_transports, "export_capture_dict")
        assert "export_capture_dict" not in object.__getattribute__(bridge, "__dict__")

        setattr(sitl_transports, "export_capture_dict", orig_export_attr)
        assert "export_capture_dict" not in object.__getattribute__(bridge, "__dict__")
        delattr(bridge, "export_capture_dict")
        assert not hasattr(sitl_transports, "export_capture_dict")
    finally:
        setattr(sitl_transports, "export_capture_dict", orig_export_attr)
        setattr(bridge, "export_capture_dict", orig_export_attr)

    # 4g. Class-bound lookups on `_SitlBridgeFacadeModule` survive module global clearing at shutdown.
    cls = bridge._SitlBridgeFacadeModule
    for attr in ("_owner_get", "_mod_getattribute", "_mod_setattr", "_mod_delattr", "_obj_getattribute"):
        assert hasattr(cls, attr), attr
    bridge_dict = object.__getattribute__(bridge, "__dict__")
    orig_owner_map = bridge_dict["_OWNER_MODULES"]
    orig_types_mod = bridge_dict["types"]
    orig_export_shutdown = sitl_transports.export_capture_dict
    sentinel_shutdown = object()
    try:
        bridge_dict["_OWNER_MODULES"] = None
        bridge_dict["types"] = None
        assert bridge.decode_frame is sitl_wire.decode_frame
        assert bridge.__name__ == "follow_me.sitl_bridge"
        # __setattr__ & __delattr__ both work on owned and non-owned attrs while globals are cleared.
        setattr(bridge, "export_capture_dict", sentinel_shutdown)
        assert sitl_transports.export_capture_dict is sentinel_shutdown
        assert bridge.export_capture_dict is sentinel_shutdown
        delattr(bridge, "export_capture_dict")
        assert not hasattr(sitl_transports, "export_capture_dict")
        setattr(bridge, "export_capture_dict", orig_export_shutdown)
        setattr(bridge, "_tmp_shutdown_attr", 123)
        assert bridge._tmp_shutdown_attr == 123
        delattr(bridge, "_tmp_shutdown_attr")
        assert not hasattr(bridge, "_tmp_shutdown_attr")
    finally:
        bridge_dict["_OWNER_MODULES"] = orig_owner_map
        bridge_dict["types"] = orig_types_mod
        setattr(sitl_transports, "export_capture_dict", orig_export_shutdown)
        setattr(bridge, "export_capture_dict", orig_export_shutdown)
        bridge_dict.pop("_tmp_shutdown_attr", None)


def test_wave25_r2_max_frames_none_header_only_samples_and_strip_fail_closed() -> None:
    import follow_me.blackbox_core as blackbox_core
    import follow_me.blackbox_io as blackbox_io
    import follow_me.sitl_transports as sitl_transports
    import follow_me.sitl_wire as sitl_wire

    # Canonical identity parity between sitl_wire and blackbox_core strip allowlists, plus denylist parity.
    assert sitl_wire._STRIP_SAFE_MSGIDS is blackbox_core._STRIP_SAFE_MSGIDS
    assert sitl_wire._SAFE_COMMAND_LONG_IDS is blackbox_core._SAFE_COMMAND_LONG_IDS
    assert sitl_wire._is_safe_command_long_payload is blackbox_core._is_safe_command_long_payload
    assert sitl_transports._FORBIDDEN_STRIP_META_KEYS == (
        blackbox_io.FORBIDDEN_GEO_KEYS | blackbox_io.FORBIDDEN_PRIVACY_KEYS
    )

    hb = sitl_wire.encode_heartbeat(seq=0)
    doc = sitl_transports.dumps_capture_json([sitl_transports.CapturedFrame(0.0, "in", hb)])

    # #7: explicit max_frames=None raises ValueError (FrameError) in all 3 capture APIs.
    with pytest.raises(ValueError, match="max_frames must be an integer"):
        sitl_transports.RecordingTransport(FakeTransport(), max_frames=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_frames must be an integer"):
        sitl_transports.loads_capture_envelope(doc, max_frames=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_frames must be an integer"):
        sitl_transports.loads_capture_json(doc, max_frames=None)  # type: ignore[arg-type]

    # #14: AltitudeRefreshTransport.known_decode_error_samples stores header-only (<= 10 bytes = 20 hex chars).
    bad_gps = bytearray(
        sitl_wire.encode_gps_raw_int(
            seq=1, fix_type=3, lat=374219980, lon=-1220840000, satellites_visible=10
        )
    )
    bad_gps[-1] ^= 0xFF  # Corrupt CRC so known_decode_failures triggers on 52B GPS_RAW_INT
    inner = FakeTransport()
    inner.inbox.append(bytes(bad_gps))
    alt = sitl_transports.AltitudeRefreshTransport(inner, clock=Clock(5.0))
    alt.poll()
    assert alt.known_decode_failures == 1
    assert len(alt.known_decode_error_samples) == 1
    _ts, _err, sample_hex = alt.known_decode_error_samples[0]
    assert len(sample_hex) == sitl_wire.HEADER_LEN * 2 == 20
    assert sample_hex == bytes(bad_gps[: sitl_wire.HEADER_LEN]).hex()

    # #15: fail-closed strip_global_position_frames=True drops malformed-prefixed geo, secret/privacy,
    # ArduPilot dialect geo (49/164/178), unsafe/disallowed COMMAND_LONG, concatenated risky frames,
    # unknown/malformed frames, and geo/privacy metadata.
    secret_key = b"\x77" * 32
    signing = sitl_wire.MavlinkSigning(secret_key, link_id=1, initial_timestamp=1000)
    signed_hb = sitl_wire.encode_heartbeat(seq=0, signing=signing)
    signed_gps = sitl_wire.encode_gps_raw_int(
        seq=1, fix_type=3, lat=263700000, lon=-801000000, signing=signing
    )
    gps = sitl_wire.encode_gps_raw_int(seq=1, fix_type=3, lat=263700000, lon=-801000000)
    gpi = sitl_wire.encode_global_position_int(seq=1, time_boot_ms=100, lat=263700000, lon=-801000000)
    home = sitl_wire.encode_home_position(seq=1, latitude=263700000, longitude=-801000000)
    malformed_prefixed_gps = b"\x00\x01" + gps
    setup_sig = sitl_wire.encode_setup_signing(seq=2, secret_key=secret_key, initial_timestamp=1234)
    av = sitl_wire.encode_autopilot_version(seq=3, uid=0x1122334455667788, uid2=b"\xBB" * 18)
    sys_time = sitl_wire.encode_system_time(seq=4, time_unix_usec=1700000000123456, time_boot_ms=500)
    ahrs2 = bytes((sitl_wire.MAVLINK_V2_STX, 4, 0, 0, 5, 1, 1, 178, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    simstate = bytes((sitl_wire.MAVLINK_V2_STX, 4, 0, 0, 6, 1, 1, 164, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    gps_origin = bytes((sitl_wire.MAVLINK_V2_STX, 4, 0, 0, 7, 1, 1, 49, 0, 0)) + b"\x01\x02\x03\x04\x00\x00"
    unknown_msg = bytes((sitl_wire.MAVLINK_V2_STX, 4, 0, 0, 8, 1, 1, 0xE7, 0x03, 0)) + b"\x01\x02\x03\x04\x00\x00"
    oversized_hb = bytes((sitl_wire.MAVLINK_V2_STX, 15, 0, 0, 9, 1, 1, 0, 0, 0)) + (b"\x00" * 15) + b"\x00\x00"
    garbage_only = b"\xde\xad\xbe\xef"
    safe_cmd = sitl_wire.encode_command_long(seq=8, command=sitl_wire.MAV_CMD_NAV_RETURN_TO_LAUNCH)
    geo_cmd = sitl_wire.encode_command_long(
        seq=9, command=sitl_wire.MAV_CMD_NAV_LAND, param5=26.37, param6=-80.10
    )
    disallowed_zero_cmd = sitl_wire.encode_command_long(
        seq=10, command=179, param5=0.0, param6=0.0  # MAV_CMD_DO_SET_HOME
    )

    # _datagram_has_global_position across signed MAVLink 2 and MAVLink 1 offsets
    assert sitl_wire._datagram_has_global_position(malformed_prefixed_gps) is True
    assert sitl_wire._datagram_has_global_position(hb + b"\x00" + gps) is True
    assert sitl_wire._datagram_has_global_position(signed_gps) is True
    assert sitl_wire._datagram_has_global_position(signed_hb + b"\x00" + gps) is True
    assert sitl_wire._datagram_has_global_position(signed_hb + signed_gps) is True
    assert sitl_wire._datagram_has_global_position(signed_hb + b"\x00\x01\x02") is False
    v1_hb = _mavlink_v1_frame(0, b"\x00" * 9)
    assert sitl_wire._datagram_has_global_position(b"\x00" + _mavlink_v1_frame(24, b"\x00" * 30)) is True
    assert sitl_wire._datagram_has_global_position(v1_hb + b"\x00" + _mavlink_v1_frame(33, b"\x00" * 28)) is True
    assert sitl_wire._datagram_has_global_position(v1_hb + _mavlink_v1_frame(242, b"\x00" * 52)) is True
    assert sitl_wire._datagram_has_global_position(v1_hb + b"\x00\x01") is False

    risky_frames = (
        sitl_transports.CapturedFrame(0.0, "in", hb),
        sitl_transports.CapturedFrame(0.1, "in", malformed_prefixed_gps),
        sitl_transports.CapturedFrame(0.2, "out", setup_sig),
        sitl_transports.CapturedFrame(0.25, "out", hb + setup_sig),
        sitl_transports.CapturedFrame(0.3, "in", av),
        sitl_transports.CapturedFrame(0.4, "in", sys_time),
        sitl_transports.CapturedFrame(0.5, "in", ahrs2),
        sitl_transports.CapturedFrame(0.6, "in", simstate),
        sitl_transports.CapturedFrame(0.7, "in", gps_origin),
        sitl_transports.CapturedFrame(0.8, "in", garbage_only),
        sitl_transports.CapturedFrame(0.9, "out", safe_cmd),
        sitl_transports.CapturedFrame(1.0, "out", geo_cmd),
        sitl_transports.CapturedFrame(1.1, "out", disallowed_zero_cmd),
    )
    stripped = sitl_transports.export_capture_dict(
        risky_frames,
        strip_global_position_frames=True,
        metadata={
            "scenario": "strip_hardening",
            "lat": 26.37,
            "LON": -80.10,
            "uid": 12345,
            "nested": [{"uid2": "cafe", "time_unix_usec": 999, "keep": "ok"}],
        },
    )
    assert stripped["contains_global_position_frames"] is False
    assert stripped["stripped_global_position_frames"] == 1
    assert stripped["frame_count"] == 2
    assert [f["hex"] for f in stripped["frames"]] == [hb.hex(), safe_cmd.hex()]  # type: ignore[index]
    assert stripped["metadata"] == {"scenario": "strip_hardening", "nested": [{"keep": "ok"}]}
    stripped_json = json.dumps(stripped)
    assert secret_key.hex() not in stripped_json.lower()
    assert (b"\xBB" * 18).hex() not in stripped_json.lower()
    reloaded = sitl_transports.loads_capture_envelope(stripped_json)
    assert len(reloaded.frames) == 2

    # loads_capture_envelope preserves "contradicts" error for IDs 24, 33, and 242 first.
    for geo_raw in (gps, gpi, home):
        raw_geo_doc = sitl_transports.export_capture_dict(
            (sitl_transports.CapturedFrame(0.0, "in", geo_raw),),
            strip_global_position_frames=False,
        )
        raw_geo_doc["stripped_global_position_frames"] = 1
        with pytest.raises(ValueError, match="contradicts"):
            sitl_transports.loads_capture_envelope(json.dumps(raw_geo_doc))

    # loads_capture_envelope rejects malformed-prefixed GPS lying contains_global_position_frames=False.
    raw_malformed_gps = sitl_transports.export_capture_dict(
        (sitl_transports.CapturedFrame(0.0, "in", malformed_prefixed_gps),),
        strip_global_position_frames=False,
    )
    assert raw_malformed_gps["contains_global_position_frames"] is True
    lied = dict(raw_malformed_gps, contains_global_position_frames=False)
    with pytest.raises(ValueError, match="contains_global_position_frames"):
        sitl_transports.loads_capture_envelope(json.dumps(lied))

    # loads_capture_envelope rejects malformed datagrams in a capture claiming stripped_global_position_frames > 0.
    bad_stripped = sitl_transports.export_capture_dict(
        (sitl_transports.CapturedFrame(0.0, "in", garbage_only),),
        strip_global_position_frames=False,
    )
    bad_stripped["stripped_global_position_frames"] = 1
    with pytest.raises(ValueError, match="malformed"):
        sitl_transports.loads_capture_envelope(json.dumps(bad_stripped))

    # loads_capture_envelope rejects unallowlisted datagrams when stripped_global_position_frames > 0.
    for unallowlisted_raw in (
        setup_sig,
        hb + setup_sig,
        av,
        sys_time,
        ahrs2,
        simstate,
        gps_origin,
        unknown_msg,
        oversized_hb,
        geo_cmd,
        disallowed_zero_cmd,
    ):
        bad_unallow = sitl_transports.export_capture_dict(
            (sitl_transports.CapturedFrame(0.0, "in", unallowlisted_raw),),
            strip_global_position_frames=False,
        )
        bad_unallow["stripped_global_position_frames"] = 1
        with pytest.raises(ValueError, match="unallowlisted"):
            sitl_transports.loads_capture_envelope(json.dumps(bad_unallow))

    # loads_capture_envelope rejects forbidden privacy metadata keys (top-level & nested, mixed-case) when stripped > 0.
    for bad_meta in (
        {"lat": 26.37},
        {"LON": -80.10},
        {"nested": [{"Uid2": "cafe"}]},
        {"deep": {"list": [{"Time_Unix_Usec": 123456}]}},
    ):
        bad_meta_doc = sitl_transports.export_capture_dict(
            (sitl_transports.CapturedFrame(0.0, "in", hb),),
            strip_global_position_frames=False,
            metadata=bad_meta,
        )
        bad_meta_doc["stripped_global_position_frames"] = 1
        with pytest.raises(ValueError, match="forbidden privacy metadata keys"):
            sitl_transports.loads_capture_envelope(json.dumps(bad_meta_doc))


def test_wave25_r2_poll_statustext_pruning_heartbeat_sig_error_and_udp_hardening() -> None:
    import follow_me.sitl_transports as sitl_transports
    import follow_me.sitl_wire as sitl_wire

    # #16a: MavlinkAdapter.poll() prunes expired pending multi-chunk STATUSTEXT even without new STATUSTEXT frames.
    t_st = FakeTransport()
    clk = Clock(10.0)
    ad_st = bridge.MavlinkAdapter(t_st, clock=clk, stale_after_s=2.0, heartbeat_interval_s=None)
    # Chunk 0 without NUL terminator -> stays pending waiting for final chunk.
    t_st.inbox.append(
        sitl_wire.encode_statustext(
            seq=0, severity=4, text="A" * sitl_wire.STATUSTEXT_MAX_LEN, id=42, chunk_seq=0
        )
    )
    ad_st.poll()
    assert ad_st.statustext_incomplete_dropped == 0
    assert len(ad_st._pending_statustexts) == 1
    # Advance past expiry_s = max(stale_after_s * 4, 10.0) = 10.0 s and poll with empty inbox.
    clk.t = 21.0
    ad_st.poll()
    assert ad_st.statustext_incomplete_dropped == 1
    assert len(ad_st._pending_statustexts) == 0

    # #16b: MavlinkAdapter.poll() automatic heartbeat records SignatureError, sets last_decode_error,
    # and paces retries by heartbeat_interval_s.
    t_sig = FakeTransport()
    exhausted_signing = sitl_wire.MavlinkSigning(
        b"\x11" * 32, link_id=1, initial_timestamp=sitl_wire.SIGNATURE_TIMESTAMP_MAX
    )
    ad_sig = bridge.MavlinkAdapter(
        t_sig, clock=Clock(10.0), heartbeat_interval_s=1.0, signing=exhausted_signing
    )
    # First poll sends heartbeat using SIGNATURE_TIMESTAMP_MAX -> succeeds; timestamp advances past max.
    ad_sig.poll(now=10.0)
    assert ad_sig.signature_error_count == 0
    # Next due heartbeat hits SignatureError (exhausted 48-bit timestamp) -> recorded, not silently ignored.
    ad_sig.poll(now=11.5)
    assert ad_sig.signature_error_count == 1
    assert ad_sig.last_signature_error is not None
    assert "SignatureError" in ad_sig.last_signature_error
    assert ad_sig.last_decode_error == ad_sig.last_signature_error
    # Follow-up poll before heartbeat_interval_s elapses does NOT re-increment signature_error_count.
    ad_sig.poll(now=12.0)
    assert ad_sig.signature_error_count == 1
    # Once heartbeat_interval_s has elapsed, automatic heartbeat retries and increments again.
    ad_sig.poll(now=12.6)
    assert ad_sig.signature_error_count == 2

    # Wrapped peerless custom transport (no link_state attr -> wrapper returns "unknown") falls back to "no_peer"
    # and suppresses MavlinkError during automatic heartbeat without raising.
    class _PeerlessCustomTransport:
        def send(self, datagram: bytes) -> None:
            raise sitl_wire.MavlinkError("no peer yet")

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            return []

    for wrapped in (
        sitl_transports.RecordingTransport(_PeerlessCustomTransport(), clock=Clock(10.0)),
        sitl_transports.AltitudeRefreshTransport(_PeerlessCustomTransport(), clock=Clock(10.0)),
        sitl_transports.LinkImpairmentTransport(_PeerlessCustomTransport(), clock=Clock(10.0)),
    ):
        assert wrapped.link_state == "unknown"
        ad_wrap = bridge.MavlinkAdapter(wrapped, clock=Clock(10.0), heartbeat_interval_s=1.0)
        assert ad_wrap.link_state == "no_peer"
        assert ad_wrap.poll(now=10.0) == 0
        # Closing the wrapped transport directly must report "closed" and propagate MavlinkError on poll().
        wrapped.close()
        assert wrapped.link_state == "closed"
        assert ad_wrap.link_state == "closed"
        with pytest.raises(sitl_wire.MavlinkError, match="closed"):
            ad_wrap.poll(now=12.0)

    # Non-no_peer MavlinkError during automatic heartbeat is NOT silently suppressed.
    class _BrokenPeerSeenTransport:
        link_state = "peer_seen"

        def send(self, datagram: bytes) -> None:
            raise sitl_wire.MavlinkError("unexpected peer_seen error")

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            return []

    ad_err = bridge.MavlinkAdapter(_BrokenPeerSeenTransport(), clock=Clock(10.0), heartbeat_interval_s=1.0)
    with pytest.raises(sitl_wire.MavlinkError, match="unexpected peer_seen error"):
        ad_err.poll(now=10.0)

    # #24a: UdpTransport rejects non-loopback peer and invalid peer tuples/ports.
    for bad_peer in (
        ("8.8.8.8", 14550),
        ("0.0.0.0", 14550),
        ("localhost", 14550),
        ("127.0.0.1", 0),
        ("127.0.0.1", 70000),
        ("127.0.0.1", True),
        ("127.0.0.1",),
        "127.0.0.1:14550",
    ):
        with pytest.raises(sitl_wire.MavlinkError):
            sitl_transports.UdpTransport(peer=bad_peer)  # type: ignore[arg-type]

    # #24b: UdpTransport.poll() rejects non-loopback source addresses and send() tracks OSError.
    class _FakeUdpSocket:
        def __init__(self) -> None:
            self._queue: list[tuple[bytes, tuple[str, int]]] = [
                (sitl_wire.encode_heartbeat(seq=0), ("192.168.1.50", 14550)),
                (sitl_wire.encode_heartbeat(seq=1), ("127.0.0.1", 14550)),
            ]

        def recvfrom(self, _bufsize: int) -> tuple[bytes, tuple[str, int]]:
            if not self._queue:
                raise BlockingIOError()
            return self._queue.pop(0)

        def sendto(self, _data: bytes, _addr: tuple[str, int]) -> int:
            raise OSError("simulated sendto failure")

        def close(self) -> None:
            pass

    with sitl_transports.UdpTransport() as udp:
        real_sock = udp._socket
        udp._socket = _FakeUdpSocket()  # type: ignore[assignment]
        try:
            polled = udp.poll()
            assert len(polled) == 1
            assert udp.source_rejected == 1
            assert udp.peer == ("127.0.0.1", 14550)
            with pytest.raises(OSError, match="simulated sendto failure"):
                udp.send(sitl_wire.encode_heartbeat(seq=2))
            assert udp.transport_errors == 1
            assert udp.last_error is not None and "simulated sendto failure" in udp.last_error
        finally:
            udp._socket = real_sock

    # #24c: AltitudeRefreshTransport does NOT count synthetic MSG_ALTITUDE in outbound_msg_counts.
    alt_inner = WrapperTransport()
    alt_t = sitl_transports.AltitudeRefreshTransport(alt_inner, clock=Clock(50.0))
    alt_inner.inbox.append(
        sitl_wire.encode_local_position_ned(
            seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-4.0, vx=0.0, vy=0.0, vz=0.0
        )
    )
    out_frames = alt_t.poll()
    assert len(out_frames) == 2
    assert alt_t.synthetic_altitudes == 1
    assert sitl_wire.MSG_ALTITUDE not in alt_t.outbound_msg_counts
    assert alt_t.outbound_msg_counts == {}

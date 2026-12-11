"""Offline MAVLink 2 bridge tests: synthetic fixtures only; the live SITL gate is separate and opt-in."""

import importlib.util
import math
import socket
import struct
import sys
import threading
import time
import types
from pathlib import Path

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
    assert bridge.CRC_EXTRA == {0: 50, 32: 185, 65: 118, 84: 143, 141: 47}
    assert bridge.MESSAGE_NAMES == {
        0: "HEARTBEAT",
        32: "LOCAL_POSITION_NED",
        65: "RC_CHANNELS",
        84: "SET_POSITION_TARGET_LOCAL_NED",
        141: "ALTITUDE",
    }
    for body, extra in ((b"", 50), (bytes(range(64)), 185), (b"heartbeat", 47)):
        assert bridge.mavlink_crc(body, extra) == reference_crc(body, extra)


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

    with pytest.raises(bridge.MavlinkError, match="finite"):
        adapter.send(Command(float("nan"), 0.0, 0.0))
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


def test_harness_threads_stop_safely_before_start_and_stop_twice() -> None:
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
    spec.loader.exec_module(harness)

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

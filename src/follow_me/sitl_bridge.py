"""MAVLink 2 byte layer and adapter for the synthetic SITL path.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
The bridge has run against one pinned ArduPilot Copter SITL build through an opt-in
harness, but every run is synthetic, no hardware or real autopilot was attached, and
nothing has flown. The module is a hand-rolled, pure-stdlib MAVLink 2 subset (no pymavlink,
no MAVSDK): a CRC-16/MCRF4XX implementation, strict encoding and decoding for ten
messages, a loopback-only UDP transport, and a `MavlinkAdapter` implementing
`safety_supervisor.AutopilotAdapter`.

The wire definitions were transcribed from the MAVLink common message set; the
CRC_EXTRA seeds come from the generated common dialect and are covered by
reference tests. MAVLink signing is not supported, so frames with a set
incompatibility flag are rejected. Sending while telemetry is stale is allowed;
`SafetySupervisor` decides what to do with the state.

Sequence contract for a telemetry sender: `seq` increments by one for every
MAVLink message sent and wraps 255 -> 0. A sender restart at any sequence value
is tolerated from its second frame. Constant or repeated `seq` is also
accepted, because some harnesses never increment it; duplicates are applied and
counted. Only genuinely older frames (modular delta above 128) are dropped.
"""

import inspect
import math
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from follow_me.controller import Command
from follow_me.motion import Pose

# Retained legacy name; the module is SITL-exercised but pre-flight only.
SYNTHETIC_PRE_SITL: Final[bool] = True
FLIGHT_READY: Final[bool] = False

MAVLINK_V2_STX: Final[int] = 0xFD
HEADER_LEN: Final[int] = 10
CHECKSUM_LEN: Final[int] = 2
MAX_FRAME_LEN: Final[int] = 280
MAX_PAYLOAD_LEN: Final[int] = 255

MSG_HEARTBEAT: Final[int] = 0
MSG_SYS_STATUS: Final[int] = 1
MSG_ATTITUDE: Final[int] = 30
MSG_LOCAL_POSITION_NED: Final[int] = 32
MSG_RC_CHANNELS: Final[int] = 65
MSG_COMMAND_LONG: Final[int] = 76
MSG_COMMAND_ACK: Final[int] = 77
MSG_SET_POSITION_TARGET_LOCAL_NED: Final[int] = 84
MSG_ALTITUDE: Final[int] = 141
MSG_FENCE_STATUS: Final[int] = 162

MAV_FRAME_BODY_NED: Final[int] = 8
MAV_TYPE_QUADROTOR: Final[int] = 2
MAV_TYPE_GCS: Final[int] = 6
MAV_AUTOPILOT_GENERIC: Final[int] = 0
MAV_AUTOPILOT_INVALID: Final[int] = 8
MAV_MODE_FLAG_SAFETY_ARMED: Final[int] = 0x80
MAV_STATE_ACTIVE: Final[int] = 4
MAV_CMD_NAV_RETURN_TO_LAUNCH: Final[int] = 20
MAV_RESULT_ACCEPTED: Final[int] = 0
SYS_STATUS_VOLTAGE_INVALID_MV: Final[int] = 0xFFFF
# Position, acceleration and yaw are ignored; velocity and yaw rate are used.
TYPE_MASK_VELOCITY_YAW_RATE: Final[int] = 0x05C7

DEFAULT_HOVER_SPEED_MPS: Final[float] = 2.0
DEFAULT_CLIMB_SPEED_MPS: Final[float] = 1.0
DEFAULT_YAW_RATE_DPS: Final[float] = 60.0
DEFAULT_STALE_AFTER_S: Final[float] = 2.0
KILL_THRESHOLD_US: Final[int] = 1500
MIN_HEADING_SPEED_MPS: Final[float] = 0.3
RC_INVALID_RAW: Final[int] = 0xFFFF


class MavlinkError(ValueError):
    """Malformed MAVLink data or an unreachable adapter request."""


class FrameError(MavlinkError):
    """A datagram is not a strictly valid MAVLink 2 frame."""


class UnknownMessageError(MavlinkError):
    """A structurally valid MAVLink 2 frame carrying an unsupported message ID."""


class StaleStateError(MavlinkError):
    """Telemetry needed by a caller is stale (sending itself stays allowed)."""


@dataclass(frozen=True)
class _MessageDef:
    msgid: int
    name: str
    struct_format: str
    field_names: tuple[str, ...]
    payload_len: int
    crc_extra: int


# Wire order is the MAVLink over-the-air order (fields sorted by size, then
# declaration order). CRC_EXTRA seeds are authoritative for these definitions;
# see https://mavlink.io/en/guide/serialization.html for the framing and CRC rules.
_MESSAGES: Final[dict[int, _MessageDef]] = {
    MSG_HEARTBEAT: _MessageDef(
        MSG_HEARTBEAT,
        "HEARTBEAT",
        "<IBBBBB",
        ("custom_mode", "type", "autopilot", "base_mode", "system_status", "mavlink_version"),
        9,
        50,
    ),
    # Full MAVLink 2 common dialect layout (43B, including the three uint32 extended
    # sensor-bitmap extension fields): Copter-4.6.3's 31B base frames decode cleanly via
    # MAVLink 2 zero-extension, and full-extension frames (pymavlink 2.4.50 / newer
    # autopilots) decode without payload-length errors. CRC_EXTRA 124 is identical.
    MSG_SYS_STATUS: _MessageDef(
        MSG_SYS_STATUS,
        "SYS_STATUS",
        "<3IHHhHHHHHHb3I",
        (
            "onboard_control_sensors_present",
            "onboard_control_sensors_enabled",
            "onboard_control_sensors_health",
            "load",
            "voltage_battery",
            "current_battery",
            "drop_rate_comm",
            "errors_comm",
            "errors_count1",
            "errors_count2",
            "errors_count3",
            "errors_count4",
            "battery_remaining",
            "onboard_control_sensors_present_extended",
            "onboard_control_sensors_enabled_extended",
            "onboard_control_sensors_health_extended",
        ),
        43,
        124,
    ),
    MSG_ATTITUDE: _MessageDef(
        MSG_ATTITUDE,
        "ATTITUDE",
        "<I6f",
        ("time_boot_ms", "roll", "pitch", "yaw", "rollspeed", "pitchspeed", "yawspeed"),
        28,
        39,
    ),
    MSG_LOCAL_POSITION_NED: _MessageDef(
        MSG_LOCAL_POSITION_NED,
        "LOCAL_POSITION_NED",
        "<I6f",
        ("time_boot_ms", "x", "y", "z", "vx", "vy", "vz"),
        28,
        185,
    ),
    MSG_RC_CHANNELS: _MessageDef(
        MSG_RC_CHANNELS,
        "RC_CHANNELS",
        "<I18HBB",
        ("time_boot_ms",) + tuple(f"chan{i}_raw" for i in range(1, 19)) + ("chancount", "rssi"),
        42,
        118,
    ),
    MSG_COMMAND_LONG: _MessageDef(
        MSG_COMMAND_LONG,
        "COMMAND_LONG",
        "<7fHBBB",
        (
            "param1",
            "param2",
            "param3",
            "param4",
            "param5",
            "param6",
            "param7",
            "command",
            "target_system",
            "target_component",
            "confirmation",
        ),
        33,
        152,
    ),
    MSG_COMMAND_ACK: _MessageDef(
        MSG_COMMAND_ACK,
        "COMMAND_ACK",
        "<HBBiBB",
        (
            "command",
            "result",
            "progress",
            "result_param2",
            "target_system",
            "target_component",
        ),
        10,
        143,
    ),
    MSG_SET_POSITION_TARGET_LOCAL_NED: _MessageDef(
        MSG_SET_POSITION_TARGET_LOCAL_NED,
        "SET_POSITION_TARGET_LOCAL_NED",
        "<I11fHBBB",
        (
            "time_boot_ms",
            "x",
            "y",
            "z",
            "vx",
            "vy",
            "vz",
            "afx",
            "afy",
            "afz",
            "yaw",
            "yaw_rate",
            "type_mask",
            "target_system",
            "target_component",
            "coordinate_frame",
        ),
        53,
        143,
    ),
    MSG_ALTITUDE: _MessageDef(
        MSG_ALTITUDE,
        "ALTITUDE",
        "<Q6f",
        (
            "time_usec",
            "altitude_monotonic",
            "altitude_amsl",
            "altitude_local",
            "altitude_relative",
            "altitude_terrain",
            "bottom_clearance",
        ),
        32,
        47,
    ),
    MSG_FENCE_STATUS: _MessageDef(
        MSG_FENCE_STATUS,
        "FENCE_STATUS",
        "<IHBBB",
        (
            "breach_time",
            "breach_count",
            "breach_status",
            "breach_type",
            "breach_mitigation",
        ),
        9,
        189,
    ),
}

MESSAGE_NAMES: Final[dict[int, str]] = {msgid: msg.name for msgid, msg in _MESSAGES.items()}
CRC_EXTRA: Final[dict[int, int]] = {msgid: msg.crc_extra for msgid, msg in _MESSAGES.items()}
MESSAGE_LENGTHS: Final[dict[int, int]] = {msgid: msg.payload_len for msgid, msg in _MESSAGES.items()}


def _crc_accumulate(crc: int, byte: int) -> int:
    tmp = (byte ^ crc) & 0xFF
    tmp = (tmp ^ (tmp << 4)) & 0xFF
    return ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF


def mavlink_crc(body: bytes, crc_extra: int) -> int:
    """CRC-16/MCRF4XX over `body` plus the message's CRC_EXTRA byte."""
    if not 0 <= crc_extra <= 0xFF:
        raise MavlinkError("crc_extra must be in 0..255")
    crc = 0xFFFF
    for byte in body:
        crc = _crc_accumulate(crc, byte)
    return _crc_accumulate(crc, crc_extra)


def _check_int(value: object, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FrameError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise FrameError(f"{name} must be in {minimum}..{maximum}")
    return value


def _coerce_fields(definition: _MessageDef, fields: Sequence[float] | Mapping[str, float]) -> list[float]:
    if isinstance(fields, Mapping):
        missing = [name for name in definition.field_names if name not in fields]
        extra = [name for name in fields if name not in definition.field_names]
        if missing:
            raise MavlinkError(f"{definition.name}: missing fields {missing}")
        if extra:
            raise MavlinkError(f"{definition.name}: unknown fields {extra}")
        values = [fields[name] for name in definition.field_names]
    else:
        values = list(fields)
        if len(values) != len(definition.field_names):
            raise MavlinkError(
                f"{definition.name}: expected {len(definition.field_names)} fields, got {len(values)}"
            )
    for name, value in zip(definition.field_names, values):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MavlinkError(f"{definition.name}.{name} must be a number")
        if not math.isfinite(value):
            raise MavlinkError(f"{definition.name}.{name} must be finite")
    return values


def encode_message(
    msgid: int,
    fields: Sequence[float] | Mapping[str, float],
    *,
    seq: int,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode one MAVLink 2 datagram, truncating trailing zero payload bytes."""
    definition = _MESSAGES.get(msgid)
    if definition is None:
        raise UnknownMessageError(f"unknown message id {msgid}")
    _check_int(seq, "seq", 0, 255)
    _check_int(sysid, "sysid", 1, 255)
    _check_int(compid, "compid", 1, 255)
    values = _coerce_fields(definition, fields)
    try:
        payload = struct.pack(definition.struct_format, *values)
    except struct.error as exc:
        raise MavlinkError(f"cannot pack {definition.name}: {exc}") from exc
    payload = payload.rstrip(b"\x00")
    if not payload:
        payload = b"\x00"
    header = bytes((MAVLINK_V2_STX, len(payload), 0, 0, seq, sysid, compid))
    header += msgid.to_bytes(3, "little")
    body = header[1:] + payload
    crc = mavlink_crc(body, definition.crc_extra)
    return header + payload + bytes((crc & 0xFF, crc >> 8))


@dataclass(frozen=True)
class MavlinkFrame:
    """One strictly decoded MAVLink 2 frame."""

    seq: int
    sysid: int
    compid: int
    msgid: int
    payload: bytes
    fields: Mapping[str, float]
    incompat_flags: int
    compat_flags: int


@dataclass(frozen=True)
class AutopilotState:
    """Read-only autopilot state snapshot decoded from accepted HEARTBEAT frames."""

    armed: bool
    custom_mode: int
    system_status: int
    base_mode: int
    updated_s: float


@dataclass(frozen=True)
class CommandAck:
    """Read-only COMMAND_ACK snapshot decoded from accepted autopilot frames."""

    command: int
    result: int
    progress: int
    result_param2: int
    target_system: int
    target_component: int
    updated_s: float


@dataclass(frozen=True)
class FenceStatus:
    """Read-only FENCE_STATUS snapshot decoded from accepted autopilot frames."""

    breach_status: int
    breach_count: int
    breach_type: int
    breach_time_ms: int
    breach_mitigation: int
    updated_s: float


@dataclass(frozen=True)
class SysStatus:
    """Read-only SYS_STATUS telemetry snapshot decoded from accepted autopilot frames."""

    onboard_control_sensors_present: int
    onboard_control_sensors_enabled: int
    onboard_control_sensors_health: int
    load: int
    voltage_battery_mv: int
    current_battery_ca: int
    battery_remaining_pct: int
    drop_rate_comm: int
    errors_comm: int
    updated_s: float

    @property
    def voltage_battery_v(self) -> float | None:
        """Battery voltage in volts, or None when UINT16_MAX (not reported)."""
        if self.voltage_battery_mv == SYS_STATUS_VOLTAGE_INVALID_MV:
            return None
        return self.voltage_battery_mv / 1000.0


def _normalize_heading_deg(rad: float) -> float:
    deg = math.degrees(rad % math.tau)
    return 0.0 if deg >= 360.0 else deg


def _resolve_poll_mode(poll_fn: object) -> str:
    try:
        params = tuple(inspect.signature(poll_fn).parameters.values())
    except (TypeError, ValueError):
        return "pos"
    if any(
        param.name == "max_datagrams"
        and param.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        for param in params
    ):
        return "kw"
    if any(
        param.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        )
        for param in params
    ):
        return "pos"
    if any(param.kind is inspect.Parameter.VAR_KEYWORD for param in params):
        return "kw"
    return "none"


def decode_frame(datagram: bytes) -> MavlinkFrame:
    """Decode exactly one strict MAVLink 2 datagram (no signing, no trailing bytes)."""
    data = bytes(datagram)
    if len(data) < HEADER_LEN + CHECKSUM_LEN:
        raise FrameError(f"frame too short: {len(data)} bytes")
    if data[0] != MAVLINK_V2_STX:
        raise FrameError(f"bad magic 0x{data[0]:02X}, expected 0x{MAVLINK_V2_STX:02X}")
    payload_len = data[1]
    if payload_len < 1:
        raise FrameError("zero-length payload (MAVLink 2 minimum is 1 byte)")
    if payload_len > MAX_PAYLOAD_LEN:
        raise FrameError(f"payload length {payload_len} exceeds {MAX_PAYLOAD_LEN}")
    expected_total = HEADER_LEN + payload_len + CHECKSUM_LEN
    if len(data) != expected_total:
        raise FrameError(f"frame length {len(data)} != expected {expected_total}")
    incompat_flags = data[2]
    if incompat_flags:
        raise FrameError(
            f"unsupported incompat_flags 0x{incompat_flags:02X} (MAVLink signing is not supported)"
        )
    compat_flags = data[3]
    msgid = int.from_bytes(data[7:10], "little")
    definition = _MESSAGES.get(msgid)
    if definition is None:
        raise UnknownMessageError(f"unknown message id {msgid}")
    if payload_len > definition.payload_len:
        raise FrameError(
            f"{definition.name} payload length {payload_len} exceeds expected {definition.payload_len}"
        )
    received_crc = data[-2] | (data[-1] << 8)
    computed_crc = mavlink_crc(data[1:-2], definition.crc_extra)
    if received_crc != computed_crc:
        raise FrameError(f"bad checksum 0x{received_crc:04X}, computed 0x{computed_crc:04X}")
    payload = data[HEADER_LEN : HEADER_LEN + payload_len].ljust(definition.payload_len, b"\x00")
    unpacked = struct.unpack(definition.struct_format, payload)
    return MavlinkFrame(
        seq=data[4],
        sysid=data[5],
        compid=data[6],
        msgid=msgid,
        payload=payload,
        fields=dict(zip(definition.field_names, unpacked)),
        incompat_flags=incompat_flags,
        compat_flags=compat_flags,
    )


class MavlinkTransport(Protocol):
    """Minimal datagram transport contract used by `MavlinkAdapter`."""

    def send(self, datagram: bytes) -> None: ...

    def poll(self, max_datagrams: int = 64) -> list[bytes]: ...


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


class UdpTransport:
    """Loopback-only non-blocking UDP transport (127.0.0.1, no external network)."""

    def __init__(self, local_port: int = 0, peer: tuple[str, int] | None = None) -> None:
        _check_int(local_port, "local_port", 0, 65535)
        self._peer = peer
        self._closed = False
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Diagnostic counters/state: rejected unexpected senders and last OSError.
        self.source_rejected = 0
        self.transport_errors = 0
        self.last_error: str | None = None
        try:
            self._socket.bind((LOCAL_HOST, local_port))
            self._socket.setblocking(False)
            self._local_address = self._socket.getsockname()
        except OSError:
            self._socket.close()
            self._closed = True
            raise

    @property
    def local_address(self) -> tuple[str, int]:
        return self._local_address

    @property
    def peer(self) -> tuple[str, int] | None:
        return self._peer

    @property
    def link_state(self) -> str:
        if self._closed:
            return "closed"
        return "no_peer" if self._peer is None else "peer_seen"

    def send(self, datagram: bytes) -> None:
        if self._closed:
            raise MavlinkError("transport is closed")
        if self._peer is None:
            raise MavlinkError("no peer yet; poll a datagram or pass peer to the constructor")
        self._socket.sendto(datagram, self._peer)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        if self._closed:
            return []
        _check_int(max_datagrams, "max_datagrams", 1, 4096)
        datagrams: list[bytes] = []
        for _ in range(max_datagrams):
            try:
                datagram, address = self._socket.recvfrom(MAX_FRAME_LEN)
            except (BlockingIOError, InterruptedError):
                break
            except OSError as exc:
                # Keep the error inspectable instead of raising out of every poll.
                self.transport_errors += 1
                self.last_error = _error_text(exc)
                break
            if self._peer is not None and address != self._peer:
                self.source_rejected += 1
                continue
            self._peer = address
            datagrams.append(datagram)
        return datagrams

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._socket.close()

    def __enter__(self) -> "UdpTransport":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


LOCAL_HOST: Final[str] = "127.0.0.1"
SYNTHETIC_ALTITUDE_COMPID: Final[int] = 190
SYNTHETIC_ALTITUDE_INTERVAL_S: Final[float] = 0.1


class AltitudeRefreshTransport:
    """Transport wrapper that synthesizes the ALTITUDE telemetry ArduPilot never sends.

    ArduPilot SITL streams ``LOCAL_POSITION_NED`` but no ``ALTITUDE`` (141), so the
    adapter's separate altitude freshness would never turn true. On ``poll()`` this
    wrapper decodes inbound datagrams for diagnostics and, whenever a last position
    exists, appends at most one synthetic ``ALTITUDE`` per 100 ms derived from
    ``altitude_relative = max(0, -z)``. The last position can persist across a peer
    restart, and the cap is respected: no synthetic frame is appended to a batch that
    already filled ``max_datagrams``. The synthetic frame uses the position frame's
    system id, a dedicated component id 190, and its own sequence, so the real sender's
    sequence tracking is untouched.

    Component 190 serves two purposes. ArduPilot drops packets whose system id and
    component id both equal its own 1/1, and a component id separate from the real
    sender's also keeps the synthetic sequence from colliding with the autopilot's.
    190 is therefore required, not cosmetic.

    It also counts synthetic altitudes, known-message decode failures, unsupported
    (unknown-id) frames, and malformed outbound datagrams. Transport state and
    ``close()`` are delegated. Purely a test/SITL aid; no autopilot behavior changes.
    """

    def __init__(
        self,
        transport: MavlinkTransport,
        *,
        min_interval_s: float = SYNTHETIC_ALTITUDE_INTERVAL_S,
        synthetic_compid: int = SYNTHETIC_ALTITUDE_COMPID,
        clock: Callable[[], float] = time.monotonic,
        lock: "threading.RLock | None" = None,
    ) -> None:
        self._transport = transport
        self._min_interval_s = _finite_positive(min_interval_s, "min_interval_s")
        self._synthetic_compid = _check_int(synthetic_compid, "synthetic_compid", 1, 255)
        self._clock = clock
        self._lock = lock if lock is not None else threading.RLock()
        self._last_z: float | None = None
        self._sysid: int | None = None
        self._peer_seen = False
        self._last_synthetic_s: float | None = None
        self._synthetic_seq = 0
        self._injected: deque[bytes] = deque()
        self.recent_frames: deque[tuple[int, int, int, bytes]] = deque(maxlen=2048)
        self.recent_positions: deque[tuple[int, int, int, bytes]] = deque(maxlen=2048)
        self._closed = False
        self.synthetic_altitudes = 0
        self.known_decode_failures = 0
        self.known_decode_error_samples: list[tuple[float, str, str]] = []
        self.unknown_frames = 0
        self.outbound_decode_failures = 0
        self.last_known_decode_error: str | None = None
        self.last_outbound_decode_error: str | None = None
        self.last_rc_channels: tuple[int, ...] | None = None
        self.last_velocity_ne: tuple[float, float] | None = None
        self.last_synthetic_altitude_m: float | None = None
        self.last_rc_time: float | None = None
        self.last_heartbeat_mavlink_version: int | None = None
        self.inbound_msg_counts: dict[int, int] = {}
        self.outbound_msg_counts: dict[int, int] = {}
        self.sent_log: deque[tuple[float, bytes]] = deque(maxlen=20000)

    @property
    def inner(self) -> MavlinkTransport:
        return self._transport

    @property
    def synthetic_compid(self) -> int:
        return self._synthetic_compid

    @property
    def local_address(self) -> tuple[str, int]:
        return getattr(self._transport, "local_address")

    @property
    def peer(self) -> tuple[str, int] | None:
        return getattr(self._transport, "peer", None)

    @property
    def link_state(self) -> str:
        state = getattr(self._transport, "link_state", None)
        return state if isinstance(state, str) else "unknown"

    @property
    def source_rejected(self) -> int:
        value = getattr(self._transport, "source_rejected", 0)
        return value if isinstance(value, int) else 0

    @property
    def transport_errors(self) -> int:
        value = getattr(self._transport, "transport_errors", 0)
        return value if isinstance(value, int) else 0

    @property
    def last_error(self) -> str | None:
        value = getattr(self._transport, "last_error", None)
        return value if isinstance(value, str) else None

    def _count(self, counts: dict[int, int], msgid: int) -> None:
        counts[msgid] = counts.get(msgid, 0) + 1

    def _classify_failure(self, datagram: bytes, exc: MavlinkError) -> None:
        msgid = None
        if len(datagram) >= HEADER_LEN and datagram[0] == MAVLINK_V2_STX:
            msgid = int.from_bytes(datagram[7:10], "little")
        if msgid is None or msgid not in _MESSAGES:
            # Short/non-MAVLink2 fragments and unsupported IDs are not known frames.
            self.unknown_frames += 1
            return
        self.known_decode_failures += 1
        self.last_known_decode_error = _error_text(exc)
        if len(self.known_decode_error_samples) < 20:
            self.known_decode_error_samples.append(
                (self._clock(), self.last_known_decode_error, bytes(datagram[:16]).hex())
            )

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._closed:
                raise MavlinkError("transport is closed")
            try:
                frame = decode_frame(datagram)
            except MavlinkError as exc:
                self.outbound_decode_failures += 1
                self.last_outbound_decode_error = _error_text(exc)
            else:
                self._count(self.outbound_msg_counts, frame.msgid)
            self._transport.send(datagram)
            self.sent_log.append((self._clock(), bytes(datagram)))

    def inject(self, datagram: bytes) -> None:
        """Queue a datagram as if it had arrived from the pinned peer."""
        with self._lock:
            self._injected.append(bytes(datagram))

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        with self._lock:
            if self._closed:
                return []
            datagrams = self._transport.poll(max_datagrams)
            while self._injected and len(datagrams) < max_datagrams:
                datagrams.append(self._injected.popleft())
            if datagrams:
                self._peer_seen = True
            out: list[bytes] = []
            for datagram in datagrams:
                try:
                    frame = decode_frame(datagram)
                except MavlinkError as exc:
                    self._classify_failure(datagram, exc)
                else:
                    self._count(self.inbound_msg_counts, frame.msgid)
                    self.recent_frames.append(
                        (frame.sysid, frame.compid, frame.seq, bytes(datagram))
                    )
                    if frame.msgid == MSG_LOCAL_POSITION_NED:
                        self._last_z = frame.fields["z"]
                        self._sysid = frame.sysid
                        self.last_velocity_ne = (frame.fields["vx"], frame.fields["vy"])
                        self.recent_positions.append(
                            (frame.sysid, frame.compid, frame.seq, bytes(datagram))
                        )
                    elif frame.msgid == MSG_RC_CHANNELS:
                        self.last_rc_channels = tuple(
                            int(frame.fields[f"chan{i}_raw"]) for i in range(1, 19)
                        )
                        self.last_rc_time = self._clock()
                    elif frame.msgid == MSG_HEARTBEAT:
                        self.last_heartbeat_mavlink_version = int(frame.fields["mavlink_version"])
                out.append(datagram)
            if len(out) < max_datagrams:
                synthetic = self._maybe_synthetic_altitude()
                if synthetic is not None:
                    out.append(synthetic)
            return out

    def _maybe_synthetic_altitude(self) -> bytes | None:
        if self._last_z is None or self._sysid is None:
            return None
        now = self._clock()
        if self._last_synthetic_s is not None and now - self._last_synthetic_s < self._min_interval_s:
            return None
        self._last_synthetic_s = now
        self.synthetic_altitudes += 1
        self.last_synthetic_altitude_m = max(0.0, -self._last_z)
        datagram = encode_altitude(
            seq=self._synthetic_seq,
            time_usec=int(now * 1_000_000) & 0xFFFFFFFFFFFFFFFF,
            altitude_relative=max(0.0, -self._last_z),
            sysid=self._sysid,
            compid=self._synthetic_compid,
        )
        self._synthetic_seq = (self._synthetic_seq + 1) % 256
        self._count(self.outbound_msg_counts, MSG_ALTITUDE)
        return datagram

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            closer = getattr(self._transport, "close", None)
            if callable(closer):
                closer()

    def __enter__(self) -> "AltitudeRefreshTransport":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def _finite_positive(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite and positive")
    out = float(value)
    if out <= 0.0:
        raise ValueError(f"{name} must be finite and positive")
    return out


class MavlinkAdapter:
    """SITL-exercised `AutopilotAdapter` over a MAVLink transport (pre-flight, never flight-ready).

    Lifecycle: construct, `poll()` to drain telemetry, `send()` commands, and
    `close()` to release the transport. `poll()` and `send()` record transport
    `OSError`s instead of raising them; only invalid arguments and a missing peer
    raise `MavlinkError`.

    Diagnostic state: `decode_error_count` (`unknown_msgid_count +
    framing_error_count`)/`last_decode_error` for unsupported or malformed
    datagrams, `transport_error_count`/`last_transport_error` for transport
    failures, `frames_decoded` for accepted frames, `frames_duplicate` for
    accepted repeats, `frames_dropped_stale` for genuinely older sequences,
    `frames_filtered` for accepted-ID mismatches, `frames_source_rejected` for
    datagrams from a spoofed source, and `link_state` (`no_peer`, `peer_seen`,
    `closed`). `kill_reason()` separates `rc`, `rc_invalid` and `stale`.
    `attitude_fresh()` tracks true nose yaw from `ATTITUDE`, and read-only
    `autopilot_state()`/`autopilot_state_fresh()`, `last_command_ack()`,
    `fence_status()`/`fence_status_fresh()`, and
    `sys_status()`/`sys_status_fresh()` expose autopilot telemetry without
    changing kill semantics. Opt-in `request_return_to_launch()` sends a
    `COMMAND_LONG` `MAV_CMD_NAV_RETURN_TO_LAUNCH`.
    """

    def __init__(
        self,
        transport: MavlinkTransport,
        *,
        system_id: int = 1,
        component_id: int = 1,
        target_system: int = 1,
        target_component: int = 1,
        accept_system_id: int | None = None,
        accept_component_id: int | None = None,
        hover_speed_mps: float = DEFAULT_HOVER_SPEED_MPS,
        climb_speed_mps: float = DEFAULT_CLIMB_SPEED_MPS,
        yaw_rate_dps: float = DEFAULT_YAW_RATE_DPS,
        stale_after_s: float = DEFAULT_STALE_AFTER_S,
        heartbeat_interval_s: float | None = 1.0,
        kill_channel: int | None = None,
        kill_threshold_us: int = KILL_THRESHOLD_US,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._system_id = _check_int(system_id, "system_id", 1, 255)
        self._component_id = _check_int(component_id, "component_id", 1, 255)
        self._target_system = _check_int(target_system, "target_system", 0, 255)
        self._target_component = _check_int(target_component, "target_component", 0, 255)
        if accept_system_id is not None:
            _check_int(accept_system_id, "accept_system_id", 1, 255)
        if accept_component_id is not None:
            _check_int(accept_component_id, "accept_component_id", 0, 255)
        self._accept_system_id = accept_system_id
        self._accept_component_id = accept_component_id
        self.hover_speed_mps = _finite_positive(hover_speed_mps, "hover_speed_mps")
        self.climb_speed_mps = _finite_positive(climb_speed_mps, "climb_speed_mps")
        self.yaw_rate_dps = _finite_positive(yaw_rate_dps, "yaw_rate_dps")
        self.stale_after_s = _finite_positive(stale_after_s, "stale_after_s")
        if heartbeat_interval_s is not None:
            if (
                isinstance(heartbeat_interval_s, bool)
                or not isinstance(heartbeat_interval_s, (int, float))
                or not math.isfinite(heartbeat_interval_s)
                or heartbeat_interval_s < 0.0
            ):
                raise ValueError("heartbeat_interval_s must be None or finite and >= 0")
        self.heartbeat_interval_s = heartbeat_interval_s
        if kill_channel is not None:
            _check_int(kill_channel, "kill_channel", 1, 18)
        self.kill_channel = kill_channel
        if isinstance(kill_threshold_us, bool) or not isinstance(kill_threshold_us, int):
            raise ValueError("kill_threshold_us must be an integer")
        if not 0 <= kill_threshold_us <= 0xFFFF:
            raise ValueError("kill_threshold_us must be in 0..65535")
        self.kill_threshold_us = kill_threshold_us
        self._clock = clock
        self._last_pose = Pose(0.0, 0.0, 0.0)
        self._altitude_m = 0.0
        self._last_heartbeat_s: float | None = None
        self._last_heartbeat_sent_s: float | None = None
        self._last_position_s: float | None = None
        self._last_altitude_s: float | None = None
        self._last_attitude_s: float | None = None
        self._autopilot_state: AutopilotState | None = None
        self._last_command_ack: CommandAck | None = None
        self._command_acks: dict[int, CommandAck] = {}
        self._fence_status: FenceStatus | None = None
        self._sys_status: SysStatus | None = None
        self._manual_kill = False
        self._kill_cause: str | None = None
        self._seq = 0
        self._boot_s = self._clock()
        self._last_seqs: dict[tuple[int, int], int] = {}
        self._stale_streak: dict[tuple[int, int], int] = {}
        self._peer_seen = False
        self._closed = False
        self._observed_transport_errors = 0
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None
        self.unknown_msgid_count = 0
        self.framing_error_count = 0
        self.last_decode_error: str | None = None
        self.transport_error_count = 0
        self.last_transport_error: str | None = None
        self.frames_decoded = 0
        self.frames_duplicate = 0
        self.frames_dropped_stale = 0
        self.frames_filtered = 0

    @property
    def decode_error_count(self) -> int:
        """Total decode errors (`unknown_msgid_count + framing_error_count`)."""
        return self.unknown_msgid_count + self.framing_error_count

    @property
    def link_state(self) -> str:
        """`closed`, `peer_seen` or `no_peer`; mirrored from the transport when known."""
        if self._closed:
            return "closed"
        state = getattr(self._transport, "link_state", None)
        if isinstance(state, str):
            return state
        return "peer_seen" if self._peer_seen else "no_peer"

    @property
    def frames_source_rejected(self) -> int:
        """Datagrams dropped by the transport because they came from an unexpected source."""
        value = getattr(self._transport, "source_rejected", 0)
        return value if isinstance(value, int) else 0

    def now(self) -> float:
        """Adapter clock reading for callers that need a consistent step time."""
        return self._clock()

    def _absorb_transport_errors(self) -> None:
        observed = getattr(self._transport, "transport_errors", None)
        if isinstance(observed, int) and observed > self._observed_transport_errors:
            self._observed_transport_errors = observed

    def _record_transport_error(self, exc: BaseException) -> None:
        self.transport_error_count += 1
        self.last_transport_error = _error_text(exc)
        # If the transport counted the same failure itself, absorb that count so
        # a later successful poll does not count it again. Applies to send,
        # automatic heartbeat and poll failures alike.
        self._absorb_transport_errors()

    def _sync_transport_error(self) -> None:
        observed = getattr(self._transport, "transport_errors", None)
        if not isinstance(observed, int) or observed <= self._observed_transport_errors:
            return
        self.transport_error_count += observed - self._observed_transport_errors
        self._observed_transport_errors = observed
        text = getattr(self._transport, "last_error", None)
        if isinstance(text, str):
            self.last_transport_error = text

    def _transmit(self, datagram: bytes) -> None:
        try:
            self._transport.send(datagram)
        except OSError as exc:
            self._record_transport_error(exc)

    def _now(self, now: float | None) -> float:
        value = self._clock() if now is None else float(now)
        if isinstance(value, bool) or not math.isfinite(value):
            raise MavlinkError("now must be finite")
        return value

    def _poll_transport(self, max_datagrams: int) -> list[bytes]:
        poll_fn = self._transport.poll
        target = getattr(poll_fn, "__func__", poll_fn)
        bound_self = getattr(poll_fn, "__self__", None)
        if (
            self._cached_poll_mode is None
            or target is not self._cached_poll_target
            or bound_self is not self._cached_poll_self
        ):
            self._cached_poll_mode = _resolve_poll_mode(poll_fn)
            self._cached_poll_target = target
            self._cached_poll_self = bound_self
        if self._cached_poll_mode == "kw":
            return poll_fn(max_datagrams=max_datagrams)
        if self._cached_poll_mode == "pos":
            return poll_fn(max_datagrams)
        return poll_fn()

    def _is_autopilot_source(self, frame: MavlinkFrame) -> bool:
        expected_sysid = (
            self._accept_system_id
            if self._accept_system_id is not None
            else (self._target_system if self._target_system != 0 else None)
        )
        expected_compid = (
            self._accept_component_id
            if self._accept_component_id is not None
            else (self._target_component if self._target_component != 0 else None)
        )
        if expected_sysid is not None and frame.sysid != expected_sysid:
            return False
        if expected_compid is not None and frame.compid != expected_compid:
            return False
        return True

    def _is_autopilot_heartbeat(self, frame: MavlinkFrame) -> bool:
        if not self._is_autopilot_source(frame):
            return False
        if int(frame.fields["type"]) == MAV_TYPE_GCS:
            return False
        if int(frame.fields["autopilot"]) == MAV_AUTOPILOT_INVALID:
            return False
        return True

    def poll(self, *, now: float | None = None, max_datagrams: int = 64) -> int:
        """Drain the transport and apply valid telemetry.

        `max_datagrams` must be at least 1, so `poll(max_datagrams=0)` is invalid.
        `max_datagrams` is forwarded to `transport.poll(...)` when the transport
        accepts it; zero-argument custom transports still have excess datagrams
        sliced off. Malformed frames increment `decode_error_count` and
        accepted-ID mismatches increment `frames_filtered`.
        """
        _check_int(max_datagrams, "max_datagrams", 1, 4096)
        if self._closed:
            return 0
        current = self._now(now)
        interval = self.heartbeat_interval_s
        if interval is not None and interval > 0.0:
            due = (
                self._last_heartbeat_sent_s is None
                or current - self._last_heartbeat_sent_s >= interval
            )
            if due:
                try:
                    self.send_heartbeat(now=current)
                except MavlinkError:
                    # No peer yet on a fresh UDP transport; retry on the next poll.
                    pass
        try:
            datagrams = self._poll_transport(max_datagrams)
        except OSError as exc:
            self._record_transport_error(exc)
            datagrams = []
        else:
            self._sync_transport_error()
        decoded = 0
        if datagrams:
            self._peer_seen = True
        for datagram in datagrams[:max_datagrams]:
            try:
                frame = decode_frame(datagram)
            except UnknownMessageError as exc:
                self.unknown_msgid_count += 1
                self.last_decode_error = _error_text(exc)
                continue
            except MavlinkError as exc:
                self.framing_error_count += 1
                self.last_decode_error = _error_text(exc)
                continue
            if (
                self._accept_system_id is not None
                and frame.sysid != self._accept_system_id
            ) or (
                self._accept_component_id is not None
                and frame.compid != self._accept_component_id
            ):
                self.frames_filtered += 1
                continue
            key = (frame.sysid, frame.compid)
            last = self._last_seqs.get(key)
            streak = self._stale_streak.get(key, 0)
            if last is not None:
                delta = (frame.seq - last) % 256
                if delta == 0:
                    # A repeat is still live: constant-seq harnesses rely on it.
                    self.frames_duplicate += 1
                elif delta > 128:
                    # Genuinely older than the last accepted frame. Two such
                    # frames in a row mean the sender restarted: accept the
                    # second and re-synchronise instead of dropping forever.
                    streak += 1
                    self._stale_streak[key] = streak
                    if streak < 2:
                        self.frames_dropped_stale += 1
                        continue
                else:
                    streak = 0
            self._stale_streak[key] = streak
            self._last_seqs[key] = frame.seq
            decoded += 1
            self.frames_decoded += 1
            self._apply(frame, current)
        return decoded

    def _apply(self, frame: MavlinkFrame, now: float) -> None:
        if frame.msgid == MSG_HEARTBEAT:
            self._last_heartbeat_s = now
            if self._is_autopilot_heartbeat(frame):
                base_mode = int(frame.fields["base_mode"])
                self._autopilot_state = AutopilotState(
                    armed=bool(base_mode & MAV_MODE_FLAG_SAFETY_ARMED),
                    custom_mode=int(frame.fields["custom_mode"]),
                    system_status=int(frame.fields["system_status"]),
                    base_mode=base_mode,
                    updated_s=now,
                )
        elif frame.msgid == MSG_ATTITUDE:
            if not self._is_autopilot_source(frame):
                return
            yaw = frame.fields["yaw"]
            if not math.isfinite(yaw):
                return
            self._last_pose = Pose(
                east=self._last_pose.east,
                north=self._last_pose.north,
                heading_deg=_normalize_heading_deg(yaw),
            )
            self._last_attitude_s = now
        elif frame.msgid == MSG_LOCAL_POSITION_NED:
            x = frame.fields["x"]
            y = frame.fields["y"]
            z = frame.fields["z"]
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                return
            vx = frame.fields["vx"]
            vy = frame.fields["vy"]
            # LOCAL_POSITION_NED: x is north, y is east; fall back to course over
            # ground only when no fresh ATTITUDE nose yaw is available.
            attitude_fresh = (
                self._last_attitude_s is not None
                and now - self._last_attitude_s <= self.stale_after_s
            )
            if attitude_fresh:
                heading_deg = self._last_pose.heading_deg
            elif (
                math.isfinite(vx)
                and math.isfinite(vy)
                and math.hypot(vx, vy) >= MIN_HEADING_SPEED_MPS
            ):
                heading_deg = _normalize_heading_deg(math.atan2(vy, vx))
            else:
                heading_deg = self._last_pose.heading_deg
            self._last_pose = Pose(
                east=y,
                north=x,
                heading_deg=heading_deg,
            )
            self._altitude_m = -z
            self._last_position_s = now
        elif frame.msgid == MSG_ALTITUDE:
            # Prefer relative, then local; if neither is finite keep the previous altitude.
            relative = frame.fields["altitude_relative"]
            local = frame.fields["altitude_local"]
            if math.isfinite(relative):
                self._altitude_m = relative
            elif math.isfinite(local):
                self._altitude_m = local
            else:
                return
            self._last_altitude_s = now
        elif frame.msgid == MSG_RC_CHANNELS:
            if self.kill_channel is None:
                return
            chancount = int(frame.fields["chancount"])
            if chancount < self.kill_channel:
                return
            raw = int(frame.fields[f"chan{self.kill_channel}_raw"])
            if raw == RC_INVALID_RAW:
                self._manual_kill = True
                self._kill_cause = "rc_invalid"
            elif raw > self.kill_threshold_us:
                self._manual_kill = True
                self._kill_cause = "rc"
        elif frame.msgid == MSG_COMMAND_ACK:
            if not self._is_autopilot_source(frame):
                return
            target_system = int(frame.fields["target_system"])
            target_component = int(frame.fields["target_component"])
            if target_system != 0 and target_system != self._system_id:
                return
            if target_component != 0 and target_component != self._component_id:
                return
            ack = CommandAck(
                command=int(frame.fields["command"]),
                result=int(frame.fields["result"]),
                progress=int(frame.fields["progress"]),
                result_param2=int(frame.fields["result_param2"]),
                target_system=target_system,
                target_component=target_component,
                updated_s=now,
            )
            self._last_command_ack = ack
            self._command_acks[ack.command] = ack
        elif frame.msgid == MSG_FENCE_STATUS:
            if not self._is_autopilot_source(frame):
                return
            self._fence_status = FenceStatus(
                breach_status=int(frame.fields["breach_status"]),
                breach_count=int(frame.fields["breach_count"]),
                breach_type=int(frame.fields["breach_type"]),
                breach_time_ms=int(frame.fields["breach_time"]),
                breach_mitigation=int(frame.fields["breach_mitigation"]),
                updated_s=now,
            )
        elif frame.msgid == MSG_SYS_STATUS:
            if not self._is_autopilot_source(frame):
                return
            self._sys_status = SysStatus(
                onboard_control_sensors_present=int(
                    frame.fields["onboard_control_sensors_present"]
                ),
                onboard_control_sensors_enabled=int(
                    frame.fields["onboard_control_sensors_enabled"]
                ),
                onboard_control_sensors_health=int(
                    frame.fields["onboard_control_sensors_health"]
                ),
                load=int(frame.fields["load"]),
                voltage_battery_mv=int(frame.fields["voltage_battery"]),
                current_battery_ca=int(frame.fields["current_battery"]),
                battery_remaining_pct=int(frame.fields["battery_remaining"]),
                drop_rate_comm=int(frame.fields["drop_rate_comm"]),
                errors_comm=int(frame.fields["errors_comm"]),
                updated_s=now,
            )

    def fresh(self, now: float | None = None) -> bool:
        """True only when heartbeat, position and altitude are all recent enough."""
        current = self._now(now)
        return all(
            stamp is not None and current - stamp <= self.stale_after_s
            for stamp in (self._last_heartbeat_s, self._last_position_s, self._last_altitude_s)
        )

    def pose(self) -> Pose:
        """Last decoded local pose; defaults to the origin with heading 0 until telemetry arrives."""
        return self._last_pose

    def altitude_m(self) -> float:
        """Last decoded altitude; defaults to 0.0 until telemetry arrives."""
        return self._altitude_m

    def attitude_fresh(self, now: float | None = None) -> bool:
        """True when a finite ATTITUDE yaw frame arrived within `stale_after_s`."""
        current = self._now(now)
        return (
            self._last_attitude_s is not None
            and current - self._last_attitude_s <= self.stale_after_s
        )

    def autopilot_state(self) -> AutopilotState | None:
        """Read-only autopilot HEARTBEAT snapshot, or None until one is accepted."""
        return self._autopilot_state

    def autopilot_state_fresh(self, now: float | None = None) -> bool:
        """True when the read-only autopilot HEARTBEAT snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._autopilot_state is not None
            and current - self._autopilot_state.updated_s <= self.stale_after_s
        )

    def last_command_ack(self, *, command: int | None = None) -> CommandAck | None:
        """Read-only latest COMMAND_ACK snapshot, optionally filtered by command ID."""
        if command is not None:
            _check_int(command, "command", 0, 0xFFFF)
            return self._command_acks.get(command)
        return self._last_command_ack

    def fence_status(self) -> FenceStatus | None:
        """Read-only FENCE_STATUS snapshot from the accepted autopilot, or None."""
        return self._fence_status

    def fence_status_fresh(self, now: float | None = None) -> bool:
        """True when the read-only FENCE_STATUS snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._fence_status is not None
            and current - self._fence_status.updated_s <= self.stale_after_s
        )

    def sys_status(self) -> SysStatus | None:
        """Read-only SYS_STATUS snapshot from the accepted autopilot, or None."""
        return self._sys_status

    def sys_status_fresh(self, now: float | None = None) -> bool:
        """True when the read-only SYS_STATUS snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._sys_status is not None
            and current - self._sys_status.updated_s <= self.stale_after_s
        )

    def manual_kill_latched(self) -> bool:
        """True once an RC kill (over threshold or 0xFFFF) has latched."""
        return self._manual_kill

    def telemetry_fresh(self, now: float | None = None) -> bool:
        """Alias of `fresh()`; kept separate so callers name the notion they mean."""
        return self.fresh(now)

    def kill_reason(self, now: float | None = None) -> str | None:
        """`rc`, `rc_invalid`, `stale`, or None when healthy.

        A latched RC cause outranks staleness so the cure is not hidden by a
        later link outage.
        """
        if self._kill_cause is not None:
            return self._kill_cause
        if not self.fresh(now):
            return "stale"
        return None

    def manual_kill_active(self, now: float | None = None) -> bool:
        """Fail-closed: a latched kill, or True whenever telemetry is not fresh."""
        return self._manual_kill or not self.fresh(now)

    def send_heartbeat(self, *, now: float | None = None) -> None:
        """Send one adapter HEARTBEAT (quadrotor, generic autopilot, active)."""
        current = self._now(now)
        datagram = encode_heartbeat(
            seq=self._seq,
            custom_mode=0,
            type=MAV_TYPE_QUADROTOR,
            autopilot=MAV_AUTOPILOT_GENERIC,
            base_mode=0,
            system_status=MAV_STATE_ACTIVE,
            mavlink_version=3,
            sysid=self._system_id,
            compid=self._component_id,
        )
        self._seq = (self._seq + 1) % 256
        self._transmit(datagram)
        self._last_heartbeat_sent_s = current

    def request_return_to_launch(self, confirmation: int = 0) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_NAV_RETURN_TO_LAUNCH to the target autopilot."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        _check_int(confirmation, "confirmation", 0, 255)
        datagram = encode_command_long(
            seq=self._seq,
            command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
            target_system=self._target_system,
            target_component=self._target_component,
            confirmation=confirmation,
            sysid=self._system_id,
            compid=self._component_id,
        )
        self._seq = (self._seq + 1) % 256
        self._transmit(datagram)

    def send(self, cmd: Command) -> None:
        """Encode a normalized command as a body-frame velocity + yaw-rate setpoint."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        values: list[float] = []
        for name, value in (("yaw", cmd.yaw), ("forward", cmd.forward), ("climb", cmd.climb)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise MavlinkError(f"{name} must be finite")
            values.append(max(-1.0, min(1.0, float(value))))
        yaw, forward, climb = values
        boot_ms = min(0xFFFFFFFF, max(0, int((self._clock() - self._boot_s) * 1000.0)))
        fields = (
            boot_ms,
            0.0,
            0.0,
            0.0,
            forward * self.hover_speed_mps,
            0.0,
            -climb * self.climb_speed_mps,
            0.0,
            0.0,
            0.0,
            0.0,
            math.radians(yaw * self.yaw_rate_dps),
            TYPE_MASK_VELOCITY_YAW_RATE,
            self._target_system,
            self._target_component,
            MAV_FRAME_BODY_NED,
        )
        datagram = encode_message(
            MSG_SET_POSITION_TARGET_LOCAL_NED,
            fields,
            seq=self._seq,
            sysid=self._system_id,
            compid=self._component_id,
        )
        self._seq = (self._seq + 1) % 256
        self._transmit(datagram)

    def close(self) -> None:
        """Close the transport; idempotent, and never raises."""
        if self._closed:
            return
        self._closed = True
        closer = getattr(self._transport, "close", None)
        if callable(closer):
            try:
                closer()
            except OSError as exc:
                self._record_transport_error(exc)


def encode_heartbeat(
    *,
    seq: int,
    custom_mode: int = 0,
    type: int = 2,
    autopilot: int = 12,
    base_mode: int = 0,
    system_status: int = 4,
    mavlink_version: int = 3,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode a HEARTBEAT (defaults: quadrotor, PX4 autopilot type, active)."""
    return encode_message(
        MSG_HEARTBEAT,
        (custom_mode, type, autopilot, base_mode, system_status, mavlink_version),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_attitude(
    *,
    seq: int,
    time_boot_ms: int,
    roll: float = 0.0,
    pitch: float = 0.0,
    yaw: float = 0.0,
    rollspeed: float = 0.0,
    pitchspeed: float = 0.0,
    yawspeed: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode ATTITUDE (radians and rad/s; yaw is NED clockwise from north)."""
    return encode_message(
        MSG_ATTITUDE,
        (time_boot_ms, roll, pitch, yaw, rollspeed, pitchspeed, yawspeed),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_local_position_ned(
    *,
    seq: int,
    time_boot_ms: int,
    x: float,
    y: float,
    z: float,
    vx: float,
    vy: float,
    vz: float,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode LOCAL_POSITION_NED (metres, NED; z down)."""
    return encode_message(
        MSG_LOCAL_POSITION_NED,
        (time_boot_ms, x, y, z, vx, vy, vz),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_altitude(
    *,
    seq: int,
    time_usec: int,
    altitude_monotonic: float = 0.0,
    altitude_amsl: float = 0.0,
    altitude_local: float = 0.0,
    altitude_relative: float = 0.0,
    altitude_terrain: float = 0.0,
    bottom_clearance: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode ALTITUDE; the adapter prefers altitude_relative and falls back to altitude_local."""
    return encode_message(
        MSG_ALTITUDE,
        (
            time_usec,
            altitude_monotonic,
            altitude_amsl,
            altitude_local,
            altitude_relative,
            altitude_terrain,
            bottom_clearance,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_rc_channels(
    *,
    seq: int,
    time_boot_ms: int,
    channels: Sequence[int],
    chancount: int = 18,
    rssi: int = 255,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode RC_CHANNELS from up to 18 raw channel values (padded with zeros)."""
    values = list(channels)
    if len(values) > 18:
        raise MavlinkError("channels must contain at most 18 values")
    for index, value in enumerate(values):
        _check_int(value, f"channels[{index}]", 0, 0xFFFF)
    values.extend([0] * (18 - len(values)))
    _check_int(chancount, "chancount", 0, 18)
    _check_int(rssi, "rssi", 0, 255)
    return encode_message(
        MSG_RC_CHANNELS,
        (time_boot_ms,) + tuple(values) + (chancount, rssi),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_sys_status(
    *,
    seq: int,
    onboard_control_sensors_present: int = 0,
    onboard_control_sensors_enabled: int = 0,
    onboard_control_sensors_health: int = 0,
    load: int = 0,
    voltage_battery: int = SYS_STATUS_VOLTAGE_INVALID_MV,
    current_battery: int = -1,
    drop_rate_comm: int = 0,
    errors_comm: int = 0,
    errors_count1: int = 0,
    errors_count2: int = 0,
    errors_count3: int = 0,
    errors_count4: int = 0,
    battery_remaining: int = -1,
    onboard_control_sensors_present_extended: int = 0,
    onboard_control_sensors_enabled_extended: int = 0,
    onboard_control_sensors_health_extended: int = 0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode SYS_STATUS (MAVLink 2 common dialect; trailing zero extension bytes strip cleanly)."""
    _check_int(onboard_control_sensors_present, "onboard_control_sensors_present", 0, 0xFFFFFFFF)
    _check_int(onboard_control_sensors_enabled, "onboard_control_sensors_enabled", 0, 0xFFFFFFFF)
    _check_int(onboard_control_sensors_health, "onboard_control_sensors_health", 0, 0xFFFFFFFF)
    _check_int(load, "load", 0, 0xFFFF)
    _check_int(voltage_battery, "voltage_battery", 0, 0xFFFF)
    _check_int(current_battery, "current_battery", -0x8000, 0x7FFF)
    _check_int(drop_rate_comm, "drop_rate_comm", 0, 0xFFFF)
    _check_int(errors_comm, "errors_comm", 0, 0xFFFF)
    _check_int(errors_count1, "errors_count1", 0, 0xFFFF)
    _check_int(errors_count2, "errors_count2", 0, 0xFFFF)
    _check_int(errors_count3, "errors_count3", 0, 0xFFFF)
    _check_int(errors_count4, "errors_count4", 0, 0xFFFF)
    _check_int(battery_remaining, "battery_remaining", -128, 127)
    _check_int(
        onboard_control_sensors_present_extended,
        "onboard_control_sensors_present_extended",
        0,
        0xFFFFFFFF,
    )
    _check_int(
        onboard_control_sensors_enabled_extended,
        "onboard_control_sensors_enabled_extended",
        0,
        0xFFFFFFFF,
    )
    _check_int(
        onboard_control_sensors_health_extended,
        "onboard_control_sensors_health_extended",
        0,
        0xFFFFFFFF,
    )
    return encode_message(
        MSG_SYS_STATUS,
        (
            onboard_control_sensors_present,
            onboard_control_sensors_enabled,
            onboard_control_sensors_health,
            load,
            voltage_battery,
            current_battery,
            drop_rate_comm,
            errors_comm,
            errors_count1,
            errors_count2,
            errors_count3,
            errors_count4,
            battery_remaining,
            onboard_control_sensors_present_extended,
            onboard_control_sensors_enabled_extended,
            onboard_control_sensors_health_extended,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_command_long(
    *,
    seq: int,
    command: int,
    target_system: int = 1,
    target_component: int = 1,
    confirmation: int = 0,
    param1: float = 0.0,
    param2: float = 0.0,
    param3: float = 0.0,
    param4: float = 0.0,
    param5: float = 0.0,
    param6: float = 0.0,
    param7: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode COMMAND_LONG (ID 76, 33-byte wire layout)."""
    _check_int(command, "command", 0, 0xFFFF)
    _check_int(target_system, "target_system", 0, 255)
    _check_int(target_component, "target_component", 0, 255)
    _check_int(confirmation, "confirmation", 0, 255)
    return encode_message(
        MSG_COMMAND_LONG,
        (
            param1,
            param2,
            param3,
            param4,
            param5,
            param6,
            param7,
            command,
            target_system,
            target_component,
            confirmation,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_command_ack(
    *,
    seq: int,
    command: int,
    result: int,
    progress: int = 0,
    result_param2: int = 0,
    target_system: int = 0,
    target_component: int = 0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode COMMAND_ACK (ID 77, 10-byte MAVLink 2 layout including target extensions)."""
    _check_int(command, "command", 0, 0xFFFF)
    _check_int(result, "result", 0, 255)
    _check_int(progress, "progress", 0, 255)
    _check_int(result_param2, "result_param2", -0x80000000, 0x7FFFFFFF)
    _check_int(target_system, "target_system", 0, 255)
    _check_int(target_component, "target_component", 0, 255)
    return encode_message(
        MSG_COMMAND_ACK,
        (command, result, progress, result_param2, target_system, target_component),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )


def encode_fence_status(
    *,
    seq: int,
    breach_status: int = 0,
    breach_count: int = 0,
    breach_type: int = 0,
    breach_time: int = 0,
    breach_mitigation: int = 0,
    sysid: int = 1,
    compid: int = 1,
) -> bytes:
    """Encode FENCE_STATUS (ID 162, 9-byte MAVLink 2 layout including breach_mitigation)."""
    _check_int(breach_status, "breach_status", 0, 255)
    _check_int(breach_count, "breach_count", 0, 0xFFFF)
    _check_int(breach_type, "breach_type", 0, 255)
    _check_int(breach_time, "breach_time", 0, 0xFFFFFFFF)
    _check_int(breach_mitigation, "breach_mitigation", 0, 255)
    return encode_message(
        MSG_FENCE_STATUS,
        (breach_time, breach_count, breach_status, breach_type, breach_mitigation),
        seq=seq,
        sysid=sysid,
        compid=compid,
    )

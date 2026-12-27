"""Pure-stdlib MAVLink transports, impairment wrappers, and JSON wire capture/replay.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Imports only Python stdlib and `follow_me.sitl_wire`.
"""

from __future__ import annotations

import inspect
import json
import math
import random
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Protocol

import follow_me.sitl_wire as sitl_wire

__all__ = (
    "AltitudeRefreshTransport",
    "CAPTURE_SCHEMA",
    "CaptureEnvelope",
    "CapturedFrame",
    "DEFAULT_MAX_CAPTURED_FRAMES",
    "LOCAL_HOST",
    "LinkImpairmentTransport",
    "MavlinkTransport",
    "RecordingTransport",
    "ReplayTransport",
    "SYNTHETIC_ALTITUDE_COMPID",
    "SYNTHETIC_ALTITUDE_INTERVAL_S",
    "UdpTransport",
    "dumps_capture_json",
    "export_capture_dict",
    "loads_capture_envelope",
    "loads_capture_json",
)

LOCAL_HOST: Final[str] = "127.0.0.1"
SYNTHETIC_ALTITUDE_COMPID: Final[int] = 190
SYNTHETIC_ALTITUDE_INTERVAL_S: Final[float] = 0.1
CAPTURE_SCHEMA: Final[str] = "follow-me-mavlink-capture/1"
DEFAULT_MAX_CAPTURED_FRAMES: Final[int] = 50_000
_UNSET: Final[object] = object()
_MAX_CAPTURE_JSON_DEPTH: Final[int] = 256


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


class MavlinkTransport(Protocol):
    """Minimal datagram transport contract used by `MavlinkAdapter`."""

    def send(self, datagram: bytes) -> None: ...

    def poll(self, max_datagrams: int = 64) -> list[bytes]: ...


class UdpTransport:
    """Loopback-only non-blocking UDP transport (127.0.0.1, no external network)."""

    def __init__(self, local_port: int = 0, peer: tuple[str, int] | None = None) -> None:
        sitl_wire._check_int(local_port, "local_port", 0, 65535)
        if peer is not None:
            if not isinstance(peer, tuple) or len(peer) != 2:
                raise sitl_wire.MavlinkError("peer must be a (host, port) tuple or None")
            peer_host, peer_port = peer
            if not isinstance(peer_host, str) or peer_host != LOCAL_HOST:
                raise sitl_wire.MavlinkError(
                    f"peer host must be loopback {LOCAL_HOST!r} (no external network)"
                )
            sitl_wire._check_int(peer_port, "peer port", 1, 65535)
            peer = (LOCAL_HOST, peer_port)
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
            raise sitl_wire.MavlinkError("transport is closed")
        if self._peer is None:
            raise sitl_wire.MavlinkError("no peer yet; poll a datagram or pass peer to the constructor")
        try:
            self._socket.sendto(datagram, self._peer)
        except OSError as exc:
            self.transport_errors += 1
            self.last_error = sitl_wire._error_text(exc)
            raise

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        if self._closed:
            return []
        sitl_wire._check_int(max_datagrams, "max_datagrams", 1, 4096)
        datagrams: list[bytes] = []
        for _ in range(max_datagrams):
            try:
                datagram, address = self._socket.recvfrom(sitl_wire.MAX_FRAME_LEN)
            except (BlockingIOError, InterruptedError):
                break
            except OSError as exc:
                # Keep the error inspectable instead of raising out of every poll.
                self.transport_errors += 1
                self.last_error = sitl_wire._error_text(exc)
                break
            if not isinstance(address, tuple) or len(address) != 2 or address[0] != LOCAL_HOST:
                self.source_rejected += 1
                continue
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
        signing: sitl_wire.MavlinkSigning | None = None,
    ) -> None:
        if signing is not None and not isinstance(signing, sitl_wire.MavlinkSigning):
            raise sitl_wire.MavlinkError("signing must be a MavlinkSigning instance or None")
        self._transport = transport
        self._min_interval_s = sitl_wire._finite_positive(min_interval_s, "min_interval_s")
        self._synthetic_compid = sitl_wire._check_int(synthetic_compid, "synthetic_compid", 1, 255)
        self._clock = clock
        self._lock = lock if lock is not None else threading.RLock()
        self._signing = signing
        self._inbound_stream_timestamps: dict[tuple[int, int, int], int] = {}
        self._last_z: float | None = None
        self._sysid: int | None = None
        self._peer_seen = False
        self._last_synthetic_s: float | None = None
        self._synthetic_seq = 0
        self._injected: deque[bytes] = deque()
        self.recent_frames: deque[tuple[int, int, int, bytes]] = deque(maxlen=2048)
        self.recent_positions: deque[tuple[int, int, int, bytes]] = deque(maxlen=2048)
        self._closed = False
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None
        self.synthetic_altitudes = 0
        self.known_decode_failures = 0
        self.known_decode_error_samples: list[tuple[float, str, str]] = []
        self.unknown_frames = 0
        self.signature_failures = 0
        self.last_signature_error: str | None = None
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

    def set_signing(self, signing: sitl_wire.MavlinkSigning | None) -> None:
        """Configure or clear optional MAVLink 2 signing for diagnostics and synthetic ALTITUDE."""
        if signing is not None and not isinstance(signing, sitl_wire.MavlinkSigning):
            raise sitl_wire.MavlinkError("signing must be a MavlinkSigning instance or None")
        with self._lock:
            self._signing = signing
            self._inbound_stream_timestamps.clear()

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

    def _classify_failure(self, datagram: bytes, exc: sitl_wire.MavlinkError) -> None:
        msgid = None
        if len(datagram) >= sitl_wire.HEADER_LEN and datagram[0] == sitl_wire.MAVLINK_V2_STX:
            msgid = int.from_bytes(datagram[7:10], "little")
        if msgid is None or msgid not in sitl_wire.MESSAGE_NAMES:
            # Short/non-MAVLink2 fragments and unsupported IDs are not known frames.
            self.unknown_frames += 1
            return
        self.known_decode_failures += 1
        self.last_known_decode_error = sitl_wire._error_text(exc)
        if len(self.known_decode_error_samples) < 20:
            self.known_decode_error_samples.append(
                (
                    self._clock(),
                    self.last_known_decode_error,
                    bytes(datagram[: sitl_wire.HEADER_LEN]).hex(),
                )
            )

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._closed:
                raise sitl_wire.MavlinkError("transport is closed")
            decoded_msgid: int | None = None
            try:
                frame = sitl_wire.decode_frame(datagram, signing=self._signing, commit_signature=False)
            except sitl_wire.MavlinkError as exc:
                self.outbound_decode_failures += 1
                self.last_outbound_decode_error = sitl_wire._error_text(exc)
            else:
                decoded_msgid = frame.msgid
            self._transport.send(datagram)
            if decoded_msgid is not None:
                self._count(self.outbound_msg_counts, decoded_msgid)
            self.sent_log.append((self._clock(), bytes(datagram)))

    def inject(self, datagram: bytes) -> None:
        """Queue a datagram as if it had arrived from the pinned peer."""
        with self._lock:
            self._injected.append(bytes(datagram))

    def _poll_inner(self, max_datagrams: int) -> list[bytes]:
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
            return list(poll_fn(max_datagrams=max_datagrams))[:max_datagrams]
        if self._cached_poll_mode == "pos":
            return list(poll_fn(max_datagrams))[:max_datagrams]
        return list(poll_fn())[:max_datagrams]

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        with self._lock:
            if self._closed:
                return []
            datagrams = self._poll_inner(max_datagrams)
            while self._injected and len(datagrams) < max_datagrams:
                datagrams.append(self._injected.popleft())
            if datagrams:
                self._peer_seen = True
            out: list[bytes] = []
            for datagram in datagrams:
                try:
                    frame = sitl_wire.decode_frame(datagram, signing=self._signing, commit_signature=False)
                except sitl_wire.SignatureError as exc:
                    self.signature_failures += 1
                    self.last_signature_error = sitl_wire._error_text(exc)
                except sitl_wire.MavlinkError as exc:
                    self._classify_failure(datagram, exc)
                else:
                    if (
                        self._signing is not None
                        and frame.signed
                        and frame.signature_link_id is not None
                        and frame.signature_timestamp is not None
                    ):
                        stream_key = (frame.signature_link_id, frame.sysid, frame.compid)
                        last_ts = self._inbound_stream_timestamps.get(stream_key)
                        if last_ts is not None and frame.signature_timestamp <= last_ts:
                            self.signature_failures += 1
                            self.last_signature_error = sitl_wire._error_text(
                                sitl_wire.SignatureError(
                                    f"replayed or out-of-order signature timestamp "
                                    f"{frame.signature_timestamp} <= {last_ts}"
                                )
                            )
                            out.append(datagram)
                            continue
                        self._inbound_stream_timestamps[stream_key] = frame.signature_timestamp
                        self._signing.sync_timestamp(frame.signature_timestamp)
                    self._count(self.inbound_msg_counts, frame.msgid)
                    self.recent_frames.append(
                        (frame.sysid, frame.compid, frame.seq, bytes(datagram))
                    )
                    if frame.msgid == sitl_wire.MSG_LOCAL_POSITION_NED:
                        z = frame.fields["z"]
                        vx = frame.fields["vx"]
                        vy = frame.fields["vy"]
                        if math.isfinite(z):
                            self._last_z = z
                            self._sysid = frame.sysid
                        if math.isfinite(vx) and math.isfinite(vy):
                            self.last_velocity_ne = (vx, vy)
                        self.recent_positions.append(
                            (frame.sysid, frame.compid, frame.seq, bytes(datagram))
                        )
                    elif frame.msgid == sitl_wire.MSG_RC_CHANNELS:
                        self.last_rc_channels = tuple(
                            int(frame.fields[f"chan{i}_raw"]) for i in range(1, 19)
                        )
                        self.last_rc_time = self._clock()
                    elif frame.msgid == sitl_wire.MSG_HEARTBEAT:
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
        datagram = sitl_wire.encode_altitude(
            seq=self._synthetic_seq,
            time_usec=int(now * 1_000_000) & 0xFFFFFFFFFFFFFFFF,
            altitude_relative=max(0.0, -self._last_z),
            sysid=self._sysid,
            compid=self._synthetic_compid,
            signing=self._signing,
        )
        self._synthetic_seq = (self._synthetic_seq + 1) % 256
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


def _check_probability(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite and in [0.0, 1.0]")
    out = float(value)
    if not 0.0 <= out <= 1.0:
        raise ValueError(f"{name} must be in [0.0, 1.0]")
    return out


class LinkImpairmentTransport:
    """Deterministic test/SITL transport wrapper injecting RF drop, reorder, and blackout.

    Purely a synthetic test/SITL aid: always drains the underlying transport during
    blackouts so loopback UDP buffers do not queue stale frames, enforces
    `max_datagrams` on every `poll()`, silently drops impaired outbound packets to
    model RF loss without fabricating local socket `OSError`s, and delegates
    transport properties and `close()`.
    """

    def __init__(
        self,
        transport: MavlinkTransport,
        *,
        inbound_drop_rate: float = 0.0,
        outbound_drop_rate: float = 0.0,
        inbound_reorder_rate: float = 0.0,
        seed: int = 0,
        max_delayed: int = 32,
        clock: Callable[[], float] = time.monotonic,
        lock: "threading.RLock | None" = None,
    ) -> None:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        self._transport = transport
        self._inbound_drop_rate = _check_probability(inbound_drop_rate, "inbound_drop_rate")
        self._outbound_drop_rate = _check_probability(outbound_drop_rate, "outbound_drop_rate")
        self._inbound_reorder_rate = _check_probability(
            inbound_reorder_rate, "inbound_reorder_rate"
        )
        self._max_delayed = sitl_wire._check_int(max_delayed, "max_delayed", 1, 1024)
        self._rng = random.Random(seed)
        self._clock = clock
        self._lock = lock if lock is not None else threading.RLock()
        self._delayed: deque[bytes] = deque()
        self._blackout_until_s: float | None = None
        self._blackout_drop_outbound = True
        self._closed = False
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None
        self.inbound_seen = 0
        self.inbound_dropped = 0
        self.inbound_reordered = 0
        self.inbound_blackout_dropped = 0
        self.outbound_seen = 0
        self.outbound_dropped = 0
        self.outbound_blackout_dropped = 0

    @property
    def inner(self) -> MavlinkTransport:
        return self._transport

    @property
    def local_address(self) -> tuple[str, int]:
        return getattr(self._transport, "local_address")

    @property
    def peer(self) -> tuple[str, int] | None:
        return getattr(self._transport, "peer", None)

    @property
    def link_state(self) -> str:
        if self._closed:
            return "closed"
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

    def set_impairment(
        self,
        *,
        inbound_drop_rate: float | None = None,
        outbound_drop_rate: float | None = None,
        inbound_reorder_rate: float | None = None,
    ) -> None:
        """Atomically update drop/reorder probabilities (all validated before mutation)."""
        in_drop = (
            None
            if inbound_drop_rate is None
            else _check_probability(inbound_drop_rate, "inbound_drop_rate")
        )
        out_drop = (
            None
            if outbound_drop_rate is None
            else _check_probability(outbound_drop_rate, "outbound_drop_rate")
        )
        reorder = (
            None
            if inbound_reorder_rate is None
            else _check_probability(inbound_reorder_rate, "inbound_reorder_rate")
        )
        with self._lock:
            if in_drop is not None:
                self._inbound_drop_rate = in_drop
            if out_drop is not None:
                self._outbound_drop_rate = out_drop
            if reorder is not None:
                self._inbound_reorder_rate = reorder

    def start_blackout(self, duration_s: float, *, drop_outbound: bool = True) -> float:
        """Drop all inbound (and optionally outbound) traffic for `duration_s` seconds."""
        dur = sitl_wire._finite_positive(duration_s, "duration_s")
        if not isinstance(drop_outbound, bool):
            raise ValueError("drop_outbound must be a bool")
        with self._lock:
            if self._closed:
                raise sitl_wire.MavlinkError("transport is closed")
            raw_now = self._clock()
            if (
                isinstance(raw_now, bool)
                or not isinstance(raw_now, (int, float))
                or not math.isfinite(raw_now)
            ):
                raise sitl_wire.MavlinkError("now must be finite")
            now = float(raw_now)
            until = now + dur
            if not math.isfinite(until):
                raise ValueError("duration_s overflows clock timestamp")
            self._blackout_until_s = until
            self._blackout_drop_outbound = drop_outbound
            if self._delayed:
                self.inbound_blackout_dropped += len(self._delayed)
                self._delayed.clear()
            return until

    def clear_blackout(self) -> None:
        with self._lock:
            self._blackout_until_s = None

    def blackout_active(self, now: float | None = None) -> bool:
        raw = self._clock() if now is None else now
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise sitl_wire.MavlinkError("now must be finite")
        current = float(raw)
        with self._lock:
            return self._blackout_until_s is not None and current < self._blackout_until_s

    def _poll_inner(self, max_datagrams: int) -> list[bytes]:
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
            return list(poll_fn(max_datagrams=max_datagrams))[:max_datagrams]
        if self._cached_poll_mode == "pos":
            return list(poll_fn(max_datagrams))[:max_datagrams]
        return list(poll_fn())[:max_datagrams]

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._closed:
                raise sitl_wire.MavlinkError("transport is closed")
            if getattr(self._transport, "link_state", None) in ("no_peer", "closed"):
                self._transport.send(datagram)
                return
            self.outbound_seen += 1
            if self.blackout_active() and self._blackout_drop_outbound:
                self.outbound_blackout_dropped += 1
                return
            if self._outbound_drop_rate > 0.0 and self._rng.random() < self._outbound_drop_rate:
                self.outbound_dropped += 1
                return
            self._transport.send(datagram)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        sitl_wire._check_int(max_datagrams, "max_datagrams", 1, 4096)
        with self._lock:
            if self._closed:
                return []
            datagrams = self._poll_inner(max_datagrams)
            self.inbound_seen += len(datagrams)
            if self.blackout_active():
                self.inbound_blackout_dropped += len(datagrams)
                if self._delayed:
                    self.inbound_blackout_dropped += len(self._delayed)
                    self._delayed.clear()
                return []
            previously_delayed = list(self._delayed)
            self._delayed.clear()
            out: list[bytes] = []
            for datagram in datagrams:
                if self._inbound_drop_rate > 0.0 and self._rng.random() < self._inbound_drop_rate:
                    self.inbound_dropped += 1
                    continue
                if (
                    self._inbound_reorder_rate > 0.0
                    and len(self._delayed) < self._max_delayed
                    and self._rng.random() < self._inbound_reorder_rate
                ):
                    self._delayed.append(datagram)
                    self.inbound_reordered += 1
                    continue
                out.append(datagram)
            # Deliver previously delayed frames AFTER newer frames so they genuinely
            # arrive out of order, without ever exceeding `max_datagrams`.
            room = max_datagrams - len(out)
            if room > 0 and previously_delayed:
                out.extend(previously_delayed[:room])
                overflow = previously_delayed[room:]
            else:
                overflow = previously_delayed
            if overflow:
                for item in reversed(overflow):
                    if len(self._delayed) < self._max_delayed:
                        self._delayed.appendleft(item)
                    else:
                        self.inbound_dropped += 1
            return out

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._delayed.clear()
            closer = getattr(self._transport, "close", None)
            if callable(closer):
                closer()

    def __enter__(self) -> "LinkImpairmentTransport":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


_CAPTURE_TOP_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema",
        "synthetic",
        "flight_ready",
        "frame_count",
        "inbound_count",
        "outbound_count",
        "contains_global_position_frames",
        "stripped_global_position_frames",
        "metadata",
        "frames",
    }
)
_CAPTURE_FRAME_KEYS: Final[frozenset[str]] = frozenset({"t_s", "direction", "hex"})
_HEX_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")


def _check_non_negative_finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite non-negative number") from exc
    if not math.isfinite(out) or out < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return 0.0 if out == 0.0 else out


def _check_capture_json_depth(
    value: object, *, max_depth: int = _MAX_CAPTURE_JSON_DEPTH
) -> None:
    """Iteratively verify JSON container nesting does not exceed `max_depth`."""
    if not isinstance(value, (Mapping, list, tuple)):
        return
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            raise ValueError("capture JSON nesting depth exceeds limit")
        if isinstance(cur, Mapping):
            child_depth = depth + 1
            for item in cur.values():
                if child_depth > max_depth:
                    raise ValueError("capture JSON nesting depth exceeds limit")
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, child_depth))
        elif isinstance(cur, (list, tuple)):
            child_depth = depth + 1
            for item in cur:
                if child_depth > max_depth:
                    raise ValueError("capture JSON nesting depth exceeds limit")
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, child_depth))


def _check_json_safe(
    value: object, name: str, _seen: set[int] | None = None, _depth: int = 0
) -> object:
    if _depth > _MAX_CAPTURE_JSON_DEPTH:
        raise ValueError("capture JSON nesting depth exceeds limit")
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must contain only finite numbers")
        return 0.0 if value == 0.0 else value
    if isinstance(value, (list, tuple)):
        seen = set() if _seen is None else _seen
        obj_id = id(value)
        if obj_id in seen:
            raise ValueError(f"{name} contains a circular reference")
        seen.add(obj_id)
        try:
            return [
                _check_json_safe(item, f"{name}[{idx}]", seen, _depth + 1)
                for idx, item in enumerate(value)
            ]
        finally:
            seen.remove(obj_id)
    if isinstance(value, Mapping):
        seen = set() if _seen is None else _seen
        obj_id = id(value)
        if obj_id in seen:
            raise ValueError(f"{name} contains a circular reference")
        seen.add(obj_id)
        try:
            out: dict[str, object] = {}
            for k, v in value.items():
                if not isinstance(k, str):
                    raise ValueError(f"{name} keys must be strings")
                out[k] = _check_json_safe(v, f"{name}.{k}", seen, _depth + 1)
            return out
        finally:
            seen.remove(obj_id)
    raise ValueError(f"{name} contains non-JSON-serializable value of type {type(value).__name__}")


def _reject_json_constant(token: str) -> object:
    raise ValueError(f"non-standard JSON constant {token!r} is not allowed")


def _parse_finite_json_float(token: str) -> float:
    val = float(token)
    if not math.isfinite(val):
        raise ValueError(f"non-finite JSON float {token!r} is not allowed")
    return 0.0 if val == 0.0 else val


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key {key!r} is not allowed")
        out[key] = value
    return out


@dataclass(frozen=True)
class CapturedFrame:
    """One timestamped inbound or outbound raw MAVLink datagram."""

    t_s: float
    direction: str
    data: bytes

    def __post_init__(self) -> None:
        t_val = _check_non_negative_finite(self.t_s, "t_s")
        object.__setattr__(self, "t_s", t_val)
        if self.direction not in ("in", "out"):
            raise ValueError("direction must be 'in' or 'out'")
        if not isinstance(self.data, bytes):
            raise ValueError("data must be bytes")
        if not 1 <= len(self.data) <= sitl_wire.MAX_FRAME_LEN:
            raise ValueError(f"data length {len(self.data)} must be in 1..{sitl_wire.MAX_FRAME_LEN}")


class RecordingTransport:
    """Thread-safe `MavlinkTransport` wrapper recording inbound and outbound wire datagrams.

    Records monotonic non-decreasing timestamps relative to construction time into a
    bounded `deque(maxlen=max_frames)` with drop accounting, delegates transport
    diagnostics and `close()`, and fails closed on non-finite clock readings.
    """

    def __init__(
        self,
        transport: MavlinkTransport,
        *,
        max_frames: int | object = _UNSET,
        clock: Callable[[], float] = time.monotonic,
        lock: "threading.RLock | None" = None,
    ) -> None:
        resolved_max_frames = (
            DEFAULT_MAX_CAPTURED_FRAMES if max_frames is _UNSET else max_frames
        )
        sitl_wire._check_int(resolved_max_frames, "max_frames", 1, 1_000_000)
        if not callable(clock):
            raise ValueError("clock must be callable")
        self._transport = transport
        self._clock = clock
        self._lock = lock if lock is not None else threading.RLock()
        self._start_s = self._read_clock()
        self._last_t_s = 0.0
        self._frames: deque[CapturedFrame] = deque(maxlen=resolved_max_frames)
        self._frames_dropped = 0
        self._closed = False
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None

    def _read_clock(self) -> float:
        raw = self._clock()
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise sitl_wire.MavlinkError("clock must return a finite number")
        try:
            val = float(raw)
        except OverflowError as exc:
            raise sitl_wire.MavlinkError("clock must return a finite number") from exc
        if not math.isfinite(val):
            raise sitl_wire.MavlinkError("clock must return a finite number")
        return val

    def _peek_t_s(self) -> float:
        now = self._read_clock()
        rel = now - self._start_s
        if not math.isfinite(rel):
            raise sitl_wire.MavlinkError("clock elapsed time must be finite")
        return max(self._last_t_s, max(0.0, rel))

    def _append_frame(self, t_s: float, direction: str, raw: bytes) -> None:
        if not 1 <= len(raw) <= sitl_wire.MAX_FRAME_LEN:
            self._frames_dropped += 1
            return
        if self._frames.maxlen is not None and len(self._frames) >= self._frames.maxlen:
            self._frames_dropped += 1
        self._frames.append(CapturedFrame(t_s=t_s, direction=direction, data=raw))

    @property
    def inner(self) -> MavlinkTransport:
        return self._transport

    @property
    def local_address(self) -> tuple[str, int]:
        return getattr(self._transport, "local_address")

    @property
    def peer(self) -> tuple[str, int] | None:
        return getattr(self._transport, "peer", None)

    @property
    def link_state(self) -> str:
        if self._closed:
            return "closed"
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

    @property
    def frames_dropped(self) -> int:
        with self._lock:
            return self._frames_dropped

    @property
    def frame_count(self) -> int:
        with self._lock:
            return len(self._frames)

    def frames(self) -> tuple[CapturedFrame, ...]:
        """Immutable snapshot of captured wire frames in recorded order."""
        with self._lock:
            return tuple(self._frames)

    def clear(self) -> None:
        """Clear captured wire frames and reset dropped count."""
        with self._lock:
            self._frames.clear()
            self._frames_dropped = 0

    def _poll_inner(self, max_datagrams: int) -> list[bytes]:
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
            return list(poll_fn(max_datagrams=max_datagrams))[:max_datagrams]
        if self._cached_poll_mode == "pos":
            return list(poll_fn(max_datagrams))[:max_datagrams]
        return list(poll_fn())[:max_datagrams]

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._closed:
                raise sitl_wire.MavlinkError("transport is closed")
            if not isinstance(datagram, (bytes, bytearray, memoryview)):
                raise sitl_wire.FrameError("datagram must be bytes")
            raw = bytes(datagram)
            t_s = self._peek_t_s()
            self._transport.send(raw)
            self._last_t_s = t_s
            self._append_frame(t_s, "out", raw)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        sitl_wire._check_int(max_datagrams, "max_datagrams", 1, 4096)
        with self._lock:
            if self._closed:
                return []
            datagrams = self._poll_inner(max_datagrams)
            if datagrams:
                t_s = self._peek_t_s()
                self._last_t_s = t_s
                for datagram in datagrams:
                    self._append_frame(t_s, "in", bytes(datagram))
            return datagrams

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            closer = getattr(self._transport, "close", None)
            if callable(closer):
                closer()

    def __enter__(self) -> "RecordingTransport":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


_STRIP_SAFE_MSGIDS: Final[frozenset[int]] = frozenset(
    {
        sitl_wire.MSG_HEARTBEAT,
        sitl_wire.MSG_SYS_STATUS,
        sitl_wire.MSG_PARAM_REQUEST_READ,
        sitl_wire.MSG_PARAM_VALUE,
        sitl_wire.MSG_SCALED_IMU,
        sitl_wire.MSG_SCALED_IMU2,
        sitl_wire.MSG_SCALED_PRESSURE,
        sitl_wire.MSG_SCALED_PRESSURE2,
        sitl_wire.MSG_ATTITUDE,
        sitl_wire.MSG_ATTITUDE_QUATERNION,
        sitl_wire.MSG_LOCAL_POSITION_NED,
        sitl_wire.MSG_SERVO_OUTPUT_RAW,
        sitl_wire.MSG_MISSION_CURRENT,
        sitl_wire.MSG_NAV_CONTROLLER_OUTPUT,
        sitl_wire.MSG_RC_CHANNELS,
        sitl_wire.MSG_VFR_HUD,
        sitl_wire.MSG_COMMAND_ACK,
        sitl_wire.MSG_ATTITUDE_TARGET,
        sitl_wire.MSG_SET_POSITION_TARGET_LOCAL_NED,
        sitl_wire.MSG_POSITION_TARGET_LOCAL_NED,
        sitl_wire.MSG_POWER_STATUS,
        sitl_wire.MSG_DISTANCE_SENSOR,
        sitl_wire.MSG_ALTITUDE,
        sitl_wire.MSG_BATTERY_STATUS,
        sitl_wire.MSG_FENCE_STATUS,
        sitl_wire.MSG_AHRS,
        sitl_wire.MSG_EKF_STATUS_REPORT,
        sitl_wire.MSG_VIBRATION,
        sitl_wire.MSG_EXTENDED_SYS_STATE,
        sitl_wire.MSG_STATUSTEXT,
        sitl_wire.MSG_OBSTACLE_DISTANCE,
        sitl_wire.MSG_ESC_TELEMETRY_1_TO_4,
    }
)
_SAFE_COMMAND_LONG_IDS: Final[frozenset[int]] = frozenset(
    {
        sitl_wire.MAV_CMD_NAV_RETURN_TO_LAUNCH,
        sitl_wire.MAV_CMD_NAV_LAND,
        sitl_wire.MAV_CMD_DO_SET_MODE,
        sitl_wire.MAV_CMD_SET_MESSAGE_INTERVAL,
        sitl_wire.MAV_CMD_REQUEST_MESSAGE,
    }
)
_FORBIDDEN_STRIP_META_KEYS: Final[frozenset[str]] = frozenset(
    {
        "lat",
        "lon",
        "latitude",
        "longitude",
        "lat_deg",
        "lon_deg",
        "uid",
        "uid2",
        "time_unix_usec",
    }
)


def _is_safe_command_long_payload(payload: bytes) -> bool:
    """Return True only for audited non-geo COMMAND_LONG commands with zeroed param5/param6."""
    max_len = sitl_wire.MESSAGE_LENGTHS[sitl_wire.MSG_COMMAND_LONG]
    if len(payload) > max_len:
        return False
    padded = payload + b"\x00" * (max_len - len(payload))
    _p1, _p2, _p3, _p4, p5, p6, _p7, command = struct.unpack_from("<7fH", padded, 0)
    if command not in _SAFE_COMMAND_LONG_IDS:
        return False
    return math.isfinite(p5) and math.isfinite(p6) and p5 == 0.0 and p6 == 0.0


def _datagram_is_strip_safe(data: bytes) -> bool:
    """Fail-closed allowlist check matching `blackbox_core.filter_capture_frames_for_strip()`."""
    packets = 0
    for pkt in sitl_wire.iter_wire_packets(data):
        if pkt.malformed:
            return False
        packets += 1
        if pkt.msgid == sitl_wire.MSG_COMMAND_LONG:
            if not _is_safe_command_long_payload(pkt.payload):
                return False
        elif pkt.msgid in _STRIP_SAFE_MSGIDS:
            assert pkt.msgid is not None
            if pkt.payload_len > sitl_wire.MESSAGE_LENGTHS[pkt.msgid]:
                return False
        else:
            return False
    return packets > 0


def _strip_forbidden_meta_keys(value: object) -> object:
    """Recursively drop forbidden geographic/privacy keys from validated JSON-safe metadata."""
    if isinstance(value, dict):
        return {
            k: _strip_forbidden_meta_keys(v)
            for k, v in value.items()
            if k.lower() not in _FORBIDDEN_STRIP_META_KEYS
        }
    if isinstance(value, list):
        return [_strip_forbidden_meta_keys(item) for item in value]
    return value


def export_capture_dict(
    frames: Iterable[CapturedFrame],
    *,
    synthetic: bool = True,
    strip_global_position_frames: bool = False,
    metadata: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Build a strict JSON-serializable black-box capture dict (`follow-me-mavlink-capture/1`).

    Detects global-position MAVLink 2 (`0xFD`) and MAVLink 1 (`0xFE`) frames
    (`GPS_RAW_INT` 24, `GLOBAL_POSITION_INT` 33, `HOME_POSITION` 242) across single,
    concatenated, or malformed-prefixed datagrams. When `strip_global_position_frames=True`,
    fails closed by retaining only audited non-geo, non-secret frames (dropping global
    position, `SETUP_SIGNING` 256, `AUTOPILOT_VERSION` 148, `SYSTEM_TIME` 2, ArduPilot
    dialect geo IDs 49/164/178, geo `COMMAND_LONG`, unknown msgids, and malformed datagrams)
    and scrubbing forbidden geographic/privacy keys from `metadata`.
    """
    if not isinstance(synthetic, bool):
        raise ValueError("synthetic must be a bool")
    if not isinstance(strip_global_position_frames, bool):
        raise ValueError("strip_global_position_frames must be a bool")
    clean_meta: dict[str, object] = {}
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise ValueError("metadata must be a mapping or None")
        clean_meta = _check_json_safe(metadata, "metadata", _depth=1)  # type: ignore[assignment]
        if strip_global_position_frames:
            clean_meta = _strip_forbidden_meta_keys(clean_meta)  # type: ignore[assignment]
    exported: list[dict[str, object]] = []
    inbound_count = 0
    outbound_count = 0
    contains_global = False
    stripped_count = 0
    prev_t_s: float | None = None
    for idx, frame in enumerate(frames):
        if not isinstance(frame, CapturedFrame):
            raise ValueError(f"frames[{idx}] must be a CapturedFrame")
        if prev_t_s is not None and frame.t_s < prev_t_s:
            raise ValueError("captured frame timestamps must be monotonic non-decreasing")
        prev_t_s = frame.t_s
        is_global = sitl_wire._datagram_has_global_position(frame.data)
        if strip_global_position_frames:
            if is_global:
                stripped_count += 1
                continue
            if not _datagram_is_strip_safe(frame.data):
                continue
        elif is_global:
            contains_global = True
        if frame.direction == "in":
            inbound_count += 1
        else:
            outbound_count += 1
        exported.append(
            {
                "t_s": frame.t_s,
                "direction": frame.direction,
                "hex": frame.data.hex(),
            }
        )
    return {
        "schema": CAPTURE_SCHEMA,
        "synthetic": synthetic,
        "flight_ready": False,
        "frame_count": len(exported),
        "inbound_count": inbound_count,
        "outbound_count": outbound_count,
        "contains_global_position_frames": contains_global,
        "stripped_global_position_frames": stripped_count,
        "metadata": clean_meta,
        "frames": exported,
    }


def dumps_capture_json(
    frames: Iterable[CapturedFrame],
    *,
    synthetic: bool = True,
    strip_global_position_frames: bool = False,
    metadata: Mapping[str, object] | None = None,
    indent: int | None = None,
) -> str:
    """Serialize captured wire frames to strict JSON (`allow_nan=False`)."""
    payload = export_capture_dict(
        frames,
        synthetic=synthetic,
        strip_global_position_frames=strip_global_position_frames,
        metadata=metadata,
    )
    return json.dumps(payload, allow_nan=False, indent=indent, sort_keys=True)


@dataclass(frozen=True)
class CaptureEnvelope:
    """Validated `follow-me-mavlink-capture/1` envelope returned by `loads_capture_envelope()`."""

    frames: tuple[CapturedFrame, ...]
    synthetic: bool
    metadata: Mapping[str, object]
    contains_global_position_frames: bool
    stripped_global_position_frames: int


def loads_capture_envelope(
    text: str,
    *,
    max_frames: int | object = _UNSET,
    strict_monotonic: bool = True,
) -> CaptureEnvelope:
    """Strictly parse and validate a `follow-me-mavlink-capture/1` JSON string in a single pass."""
    if not isinstance(text, str):
        raise ValueError("capture JSON must be a string")
    resolved_max_frames = (
        DEFAULT_MAX_CAPTURED_FRAMES if max_frames is _UNSET else max_frames
    )
    sitl_wire._check_int(resolved_max_frames, "max_frames", 1, 1_000_000)
    if not isinstance(strict_monotonic, bool):
        raise ValueError("strict_monotonic must be a bool")
    try:
        payload = json.loads(
            text,
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_json_float,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except RecursionError as exc:
        raise ValueError("capture JSON nesting depth exceeds limit") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid capture JSON: {exc}") from exc
    _check_capture_json_depth(payload)
    if not isinstance(payload, dict):
        raise ValueError("capture JSON root must be an object")
    keys = set(payload.keys())
    missing = _CAPTURE_TOP_KEYS - keys
    extra = keys - _CAPTURE_TOP_KEYS
    if missing:
        raise ValueError(f"capture JSON missing keys: {sorted(missing)}")
    if extra:
        raise ValueError(f"capture JSON has unexpected keys: {sorted(extra)}")
    if payload["schema"] != CAPTURE_SCHEMA:
        raise ValueError(f"unsupported capture schema: {payload['schema']!r}")
    if not isinstance(payload["synthetic"], bool):
        raise ValueError("capture synthetic flag must be a bool")
    if payload["flight_ready"] is not False:
        raise ValueError("capture flight_ready must be false")
    if not isinstance(payload["metadata"], dict):
        raise ValueError("capture metadata must be an object")
    for count_key in (
        "frame_count",
        "inbound_count",
        "outbound_count",
        "stripped_global_position_frames",
    ):
        val = payload[count_key]
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"capture {count_key} must be a non-negative integer")
    if not isinstance(payload["contains_global_position_frames"], bool):
        raise ValueError("capture contains_global_position_frames must be a bool")
    raw_frames = payload["frames"]
    if not isinstance(raw_frames, list):
        raise ValueError("capture frames must be a list")
    if len(raw_frames) > resolved_max_frames:
        raise ValueError(
            f"capture frame count {len(raw_frames)} exceeds max_frames {resolved_max_frames}"
        )
    if payload["frame_count"] != len(raw_frames):
        raise ValueError("capture frame_count does not match frames length")

    out: list[CapturedFrame] = []
    inbound_count = 0
    outbound_count = 0
    contains_global = False
    prev_t_s: float | None = None
    for idx, item in enumerate(raw_frames):
        if not isinstance(item, dict) or set(item.keys()) != _CAPTURE_FRAME_KEYS:
            raise ValueError(f"capture frames[{idx}] must have exact keys t_s, direction, hex")
        t_val = _check_non_negative_finite(item["t_s"], f"frames[{idx}].t_s")
        if strict_monotonic and prev_t_s is not None and t_val < prev_t_s:
            raise ValueError(
                f"capture frames[{idx}].t_s ({t_val}) is earlier than previous ({prev_t_s})"
            )
        prev_t_s = t_val
        direction = item["direction"]
        if direction not in ("in", "out"):
            raise ValueError(f"capture frames[{idx}].direction must be 'in' or 'out'")
        hex_str = item["hex"]
        if (
            not isinstance(hex_str, str)
            or not hex_str
            or len(hex_str) % 2 != 0
            or len(hex_str) > sitl_wire.MAX_FRAME_LEN * 2
            or any(ch not in _HEX_CHARS for ch in hex_str)
        ):
            raise ValueError(f"capture frames[{idx}].hex must be valid non-empty ASCII hex")
        raw = bytes.fromhex(hex_str)
        frame = CapturedFrame(t_s=t_val, direction=direction, data=raw)
        if direction == "in":
            inbound_count += 1
        else:
            outbound_count += 1
        if sitl_wire._datagram_has_global_position(raw):
            contains_global = True
        if payload["stripped_global_position_frames"] > 0 and any(
            pkt.malformed for pkt in sitl_wire.iter_wire_packets(raw)
        ):
            raise ValueError(
                "capture stripped_global_position_frames > 0 cannot contain malformed datagrams"
            )
        out.append(frame)

    if payload["inbound_count"] != inbound_count:
        raise ValueError("capture inbound_count does not match parsed inbound frames")
    if payload["outbound_count"] != outbound_count:
        raise ValueError("capture outbound_count does not match parsed outbound frames")
    if payload["contains_global_position_frames"] != contains_global:
        raise ValueError(
            "capture contains_global_position_frames does not match parsed MAVLink frames"
        )
    if (
        payload["stripped_global_position_frames"] > 0
        and payload["contains_global_position_frames"]
    ):
        raise ValueError(
            "capture stripped_global_position_frames > 0 contradicts contains_global_position_frames=true"
        )
    return CaptureEnvelope(
        frames=tuple(out),
        synthetic=payload["synthetic"],
        metadata=payload["metadata"],
        contains_global_position_frames=contains_global,
        stripped_global_position_frames=payload["stripped_global_position_frames"],
    )


def loads_capture_json(
    text: str,
    *,
    max_frames: int | object = _UNSET,
    strict_monotonic: bool = True,
) -> tuple[CapturedFrame, ...]:
    """Strictly parse and validate a `follow-me-mavlink-capture/1` JSON string."""
    return loads_capture_envelope(
        text, max_frames=max_frames, strict_monotonic=strict_monotonic
    ).frames


class ReplayTransport:
    """Deterministic offline `MavlinkTransport` replaying captured wire datagrams.

    Operates over an immutable copy of `frames` using either an external `clock` or an
    internal manual replay clock (`now()`, `advance_to(t_s)`, `step(dt_s)`). Inbound
    frames with `t_s <= now()` are popped in exact recorded order on `poll()`, while
    outbound datagrams passed to `send()` are recorded in `sent_frames`.
    """

    def __init__(
        self,
        frames: Iterable[CapturedFrame],
        *,
        clock: Callable[[], float] | None = None,
        start_t_s: float = 0.0,
        lock: "threading.RLock | None" = None,
    ) -> None:
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable or None")
        start_val = _check_non_negative_finite(start_t_s, "start_t_s")
        inbound: list[CapturedFrame] = []
        prev_in_t: float | None = None
        for idx, frame in enumerate(frames):
            if not isinstance(frame, CapturedFrame):
                raise ValueError(f"frames[{idx}] must be a CapturedFrame")
            if frame.direction == "in":
                if prev_in_t is not None and frame.t_s < prev_in_t:
                    raise ValueError(
                        "replay inbound frame timestamps must be monotonic non-decreasing"
                    )
                prev_in_t = frame.t_s
                inbound.append(frame)
        self._inbound: tuple[CapturedFrame, ...] = tuple(inbound)
        self._cursor = 0
        self._clock = clock
        self._last_clock_t_s: float | None = None
        self._manual_t_s = start_val
        self._sent_frames: list[CapturedFrame] = []
        self._lock = lock if lock is not None else threading.RLock()
        self._closed = False
        self._peer_seen = False
        self.source_rejected = 0
        self.transport_errors = 0
        self.last_error: str | None = None

    def _current_t_s(self) -> float:
        if self._clock is None:
            return self._manual_t_s
        raw = self._clock()
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise sitl_wire.MavlinkError("clock must return a finite non-negative number")
        try:
            val = float(raw)
        except OverflowError as exc:
            raise sitl_wire.MavlinkError("clock must return a finite non-negative number") from exc
        if not math.isfinite(val) or val < 0.0:
            raise sitl_wire.MavlinkError("clock must return a finite non-negative number")
        if val == 0.0:
            val = 0.0
        if self._last_clock_t_s is not None and val < self._last_clock_t_s:
            raise sitl_wire.MavlinkError(
                f"external clock moved backwards ({val} < {self._last_clock_t_s})"
            )
        self._last_clock_t_s = val
        return val

    def now(self) -> float:
        """Current replay clock reading in seconds."""
        with self._lock:
            return self._current_t_s()

    def advance_to(self, t_s: float) -> float:
        """Advance manual replay clock monotonically to `t_s`."""
        if self._clock is not None:
            raise sitl_wire.MavlinkError("cannot call advance_to() when an external clock is configured")
        target = _check_non_negative_finite(t_s, "t_s")
        with self._lock:
            if target < self._manual_t_s:
                raise ValueError(
                    f"cannot move replay clock backwards ({target} < {self._manual_t_s})"
                )
            self._manual_t_s = target
            return self._manual_t_s

    def step(self, dt_s: float) -> float:
        """Advance manual replay clock by non-negative finite `dt_s` seconds."""
        if self._clock is not None:
            raise sitl_wire.MavlinkError("cannot call step() when an external clock is configured")
        delta = _check_non_negative_finite(dt_s, "dt_s")
        with self._lock:
            new_t = self._manual_t_s + delta
            if not math.isfinite(new_t):
                raise ValueError("dt_s overflows replay clock")
            self._manual_t_s = new_t
            return self._manual_t_s

    @property
    def link_state(self) -> str:
        with self._lock:
            if self._closed:
                return "closed"
            return "peer_seen" if self._peer_seen else "no_peer"

    @property
    def remaining_inbound(self) -> int:
        with self._lock:
            return len(self._inbound) - self._cursor

    @property
    def exhausted(self) -> bool:
        with self._lock:
            return self._cursor >= len(self._inbound)

    @property
    def next_inbound_t_s(self) -> float | None:
        with self._lock:
            if self._cursor >= len(self._inbound):
                return None
            return self._inbound[self._cursor].t_s

    @property
    def sent_frames(self) -> tuple[CapturedFrame, ...]:
        with self._lock:
            return tuple(self._sent_frames)

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._closed:
                raise sitl_wire.MavlinkError("transport is closed")
            if not isinstance(datagram, (bytes, bytearray, memoryview)):
                raise sitl_wire.FrameError("datagram must be bytes")
            raw = bytes(datagram)
            t_s = self._current_t_s()
            self._sent_frames.append(CapturedFrame(t_s=t_s, direction="out", data=raw))

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        sitl_wire._check_int(max_datagrams, "max_datagrams", 1, 4096)
        with self._lock:
            if self._closed:
                return []
            current = self._current_t_s()
            out: list[bytes] = []
            while len(out) < max_datagrams and self._cursor < len(self._inbound):
                frame = self._inbound[self._cursor]
                if frame.t_s > current:
                    break
                out.append(frame.data)
                self._cursor += 1
            if out:
                self._peer_seen = True
            return out

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def __enter__(self) -> "ReplayTransport":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

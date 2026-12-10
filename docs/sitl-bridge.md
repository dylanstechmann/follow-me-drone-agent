# Offline MAVLink v2 bridge skeleton (pre-SITL)

**Status: synthetic, offline, pre-SITL only. Never flight-ready. No PX4/ArduPilot SITL run has happened yet.**

`sitl_bridge.py` is the tested byte and state layer for a future SITL run. It is a pure-standard-library MAVLink 2 subset written by an AI coding agent, with no `pymavlink`, `MAVSDK`, autopilot process, or hardware driver. It exists so a later SITL session has something testable underneath it; it is not evidence that a SITL session, arming sequence, mode switch, or flight has occurred.

## What it does

- CRC-16/MCRF4XX and strict MAVLink 2 framing for five common messages.
- Encodes `SET_POSITION_TARGET_LOCAL_NED` from normalized `Command(yaw, forward, climb)` values.
- Decodes `HEARTBEAT`, `LOCAL_POSITION_NED`, `ALTITUDE`, and `RC_CHANNELS` into adapter state.
- Implements the `safety_supervisor.AutopilotAdapter` contract (`poll`, `send`, `close`, `pose`, `altitude_m`, `manual_kill_active`, `kill_reason`).
- Provides a non-blocking, loopback-only UDP transport for tests (`127.0.0.1`; no external network).

## Message subset

| ID | Message | Direction | Fields used |
|---|---|---|---|
| 0 | `HEARTBEAT` | both ways | Incoming: link freshness only; other fields decoded but ignored. Outgoing: automatic rate-limited adapter heartbeat. |
| 32 | `LOCAL_POSITION_NED` | autopilot to adapter | `x` is north and `y` is east, `z` becomes `-altitude`, and `vx`/`vy` give the course-over-ground heading (clockwise from north) while horizontal speed is at least 0.3 m/s. |
| 65 | `RC_CHANNELS` | autopilot to adapter | `chancount` and the declared kill channel; `0xFFFF` is invalid and kills. RSSI is ignored. |
| 84 | `SET_POSITION_TARGET_LOCAL_NED` | adapter to autopilot | `vx`, `vz`, `yaw_rate`, `type_mask`, target IDs, frame 8. Positions, accelerations, and `yaw` are zero. |
| 141 | `ALTITUDE` | autopilot to adapter | `altitude_relative` preferred, `altitude_local` fallback. Other altitudes decoded but unused. |

## Receive conventions

- `LOCAL_POSITION_NED` is NED: `x` increases north, `y` increases east. `Pose` stores `(east, north)`, so `x` maps to `north` and `y` maps to `east`.
- Heading is course over ground, clockwise from north, from `atan2(vy, vx)`. It is only updated while horizontal speed is at least `MIN_HEADING_SPEED_MPS` (0.3 m/s); slower frames keep the previous heading. This is not a yaw estimate.
- `ALTITUDE` prefers `altitude_relative` when finite, falls back to `altitude_local` when finite, and otherwise keeps the previous altitude without refreshing altitude freshness. A truncated frame pads missing bytes with zeros, so a 1-byte `ALTITUDE` legitimately reports relative altitude `0.0`.
- Optional `accept_system_id` (1..255) and `accept_component_id` (0..255) drop decoded known frames from other sources before they reach adapter state. Each such drop increments `frames_filtered`; unsupported or unknown message IDs are rejected during decode and count in `decode_error_count` instead.

### Sender sequence contract

A telemetry sender must increment `seq` by one for every MAVLink message it sends, and the value wraps `255 -> 0`. Two frictions are tolerated on purpose:

- A **restart** may resume at any sequence value. Per `(sysid, compid)` the adapter tracks the last accepted sequence and computes the modular delta `(seq - last) % 256`. Deltas `1..128` are consecutive or large forward jumps and are accepted. A delta of `0` is a duplicate, still live, and is applied and counted in `frames_duplicate`, because some harnesses keep a constant `seq`. Only deltas `129..255` (genuinely older) are dropped and counted in `frames_dropped_stale`.
- The stale streak counts out-of-window frames and resets only on an accepted forward frame (a duplicate does not reset it). After **two such frames without a forward acceptance between them** the adapter treats the stream as restarted, re-synchronises on the second frame, and accepts from there. One stale frame is therefore lost at a restart, and a restart that happens to land inside the window is accepted immediately.
- A restart that lands inside the window, a constant `seq`, and a duplicate of the newest frame are indistinguishable from live traffic by design; every such frame updates state. An isolated old frame that arrives after newer traffic is the only thing dropped.

`poll()` also sends an automatic adapter `HEARTBEAT` at most once per `heartbeat_interval_s` (default 1 s; `None` or `0` disables it). `send_heartbeat()` sends one manually. The automatic heartbeat is quadrotor (`type=2`), generic autopilot (`0`), `base_mode=0`, `system_status=4` (active), MAVLink version 3.

`poll(max_datagrams=N)` processes at most `N` datagrams already drained from the transport and discards any extras in that batch; extras are not carried into the next poll. `N` must be at least 1; `poll(max_datagrams=0)` is invalid and raises `ValueError`.

### Lifecycle

- Construct `MavlinkAdapter(transport, ...)`, call `poll()` to drain telemetry, call `send()` with normalized commands, and call `close()` when done.
- `close()` is idempotent and releases the transport. After it, `poll()` returns 0 and `send()` raises `MavlinkError`.
- `SafetySupervisor.step_adapter()` calls `poll()` before reading pose/altitude/kill state, so a caller that only steps still sees freshly arrived telemetry. Fakes without `poll()` keep working.
- `link_state` is `no_peer` on a default ephemeral transport until the first datagram, `peer_seen` once that arrives, and `closed` after `close()`. With an explicit `peer=` it is `peer_seen` from construction and `send()` works immediately.

### Transport and source trust

- `UdpTransport.poll()` adopts the first sender as peer only when no explicit `peer=` was given. With an explicit peer, datagrams from any other address are ignored and counted in `source_rejected` (`frames_source_rejected` on the adapter).
- Transport `OSError`s (including `ConnectionError`) never escape `poll()`, `send()`, or the automatic heartbeat; each failure increments `transport_error_count` once and sets `last_transport_error`, even when the transport keeps its own counter. `UdpTransport.last_error` keeps the last receive error.
- Decode failures increment `decode_error_count` and set `last_decode_error`.

### Observability

| State | Meaning |
|---|---|
| `frames_decoded` | frames accepted and applied |
| `frames_duplicate` | accepted repeats of the newest `seq` |
| `frames_dropped_stale` | genuinely older frames dropped |
| `frames_filtered` | decoded known frames dropped by `accept_system_id`/`accept_component_id` |
| `frames_source_rejected` | datagrams from an unexpected source (UDP peer pinning) |
| `decode_error_count` / `last_decode_error` | undecodable datagrams and the last reason |
| `transport_error_count` / `last_transport_error` | transport `OSError`s and the last reason |
| `link_state` | `no_peer`, `peer_seen`, or `closed` |
| `kill_reason()` | `rc`, `rc_invalid`, `stale`, or `None` |

Unsupported or unknown message IDs are rejected during decode and count in `decode_error_count`, not in the source or freshness counters.

## Mapping

- Body-frame command `forward` in `[-1, 1]` becomes `vx = forward * hover_speed_mps`; `climb` becomes `vz = -climb * climb_speed_mps` because NED is down-positive. Climb up is negative `vz`.
- Body-frame `yaw` in `[-1, 1]` becomes `yaw_rate = radians(yaw * yaw_rate_dps)`. `yaw` itself is zero.
- `type_mask` is `0x05C7`: position, acceleration, and yaw are ignored; velocity and yaw rate are used.
- The frame is `MAV_FRAME_BODY_NED` (8), so velocities are interpreted in the drone body frame.

## Fail-closed behavior

- `fresh()` requires a heartbeat, a position, and an altitude, each within `stale_after_s` (default 2 s). `telemetry_fresh()` is an alias that names the notion.
- `manual_kill_active()` is fail-closed: true when an RC kill latched, or whenever telemetry is stale or missing, so an adapter with no data reports a kill.
- The RC kill channel over `KILL_THRESHOLD_US` (default 1500 us) or exactly the invalid sentinel `0xFFFF` latches `manual_kill_latched()` until the adapter object is replaced. The sentinel reports `rc_invalid`; an over-threshold value reports `rc`.
- `kill_reason()` separates the causes: `rc`/`rc_invalid` for a latched RC kill, `stale` for missing/stale telemetry, and `None` when healthy. A latched RC cause outranks later staleness, so a link outage does not hide it.
- `SafetySupervisor` latches either cause unchanged and reports `manual_kill_latched` for an RC kill or `telemetry_stale` for staleness; a later RC kill upgrades a stale reason. An explicit `reset_kill(confirmed_disarmed=True)` clears both the latch and its cause.
- Sending while stale is allowed; `SafetySupervisor` decides whether to zero the command. With a stale adapter, `step_adapter` therefore latches a kill and sends zeros.
- Malformed datagrams increment `decode_error_count` and never raise out of `poll()`. Bad magic, exact-length mismatch, zero-length payloads, bad CRC, unknown message IDs, padding overruns, and any incompatible flag are rejected.
- **Known limitation:** only five message IDs exist. Every other message an autopilot emits (for example `ATTITUDE` or `GLOBAL_POSITION_INT`) is decoded as unknown and inflates `decode_error_count`; this is not packet-loss measurement.

## Loopback usage

This runs verbatim (the test suite executes the same pattern). It binds a sender socket, sends one heartbeat, position, and altitude to the transport, drains them, and steps the supervisor:

```python
import socket
import time

from follow_me.controller import Command
from follow_me.safety_supervisor import SafetySupervisor
from follow_me.sitl_bridge import (
    MavlinkAdapter,
    UdpTransport,
    encode_altitude,
    encode_heartbeat,
    encode_local_position_ned,
)

with UdpTransport() as transport:          # bound to 127.0.0.1 on an ephemeral port
    adapter = MavlinkAdapter(transport, kill_channel=6)
    supervisor = SafetySupervisor()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.bind(("127.0.0.1", 0))
        host, port = transport.local_address
        sender.sendto(encode_heartbeat(seq=0), (host, port))
        sender.sendto(
            encode_local_position_ned(
                seq=1, time_boot_ms=0, x=0.0, y=0.0, z=-3.0, vx=0.0, vy=0.0, vz=0.0
            ),
            (host, port),
        )
        sender.sendto(
            encode_altitude(seq=2, time_usec=0, altitude_relative=3.0), (host, port)
        )
        deadline = time.monotonic() + 5.0
        while adapter.frames_decoded < 3 and time.monotonic() < deadline:
            adapter.poll()
            time.sleep(0.01)
        safe = supervisor.step_adapter(adapter, Command(0.0, 0.5, 0.0))
```

UDP delivery is asynchronous, so the loop polls until the three frames have arrived. On a default ephemeral transport the first datagram selects the peer: before it, `send()` raises `MavlinkError` and the automatic heartbeat is skipped, and afterwards replies go to that sender. An explicit `peer=("127.0.0.1", port)` is known from construction: `link_state` starts at `peer_seen`, `send()` works immediately, `poll()` sends the automatic heartbeat, and datagrams from other senders are rejected.

## Safety gate

`docs/safety.md` gate 1 (simulation in PX4 or ArduPilot SITL) is **not met**. The codec and adapter are ready to be wired to a SITL process, but an actual SITL run, mode/offboard handshake, arming sequence, and kill test against a simulator are still required.

## Explicit non-claims

- Not a SITL run, and not a PX4/ArduPilot driver.
- No MAVLink signing, so signed frames are rejected as incompatible.
- No mode switching, arming, parameter access, mission protocol, or telemetry rates.
- No hardware, radio, timing, packet-loss, or real-autopilot validation.
- No claim that the drone is safe, autonomous, or ready to fly. Human review is still required before any flight.

## Geofence prediction scale

`step_adapter` reads `hover_speed_mps`, `climb_speed_mps`, and `yaw_rate_dps` from the adapter and predicts with a real elapsed step (the adapter clock or an explicit `dt`). Clipping therefore uses the same m/s conversion that `send()` transmits, instead of a separate default and no time step. The first step establishes the clock baseline; fakes without limits or a clock keep the old fixed-lookahead path.

## Next steps

1. Start PX4 or ArduPilot SITL and point a loopback transport at its MAVLink port.
2. Add the mode/offboard handshake and stream-rate requests.
3. Verify heartbeat loss, position/altitude staleness, and RC kill against the simulator.
4. Record the actual run in `progress.md` only after it reproduces; keep this page's pre-SITL label until then.
5. Consider MAVLink signing, deeper sequence-loss statistics, and broader dialect coverage later.
6. Re-check the sender contract against real PX4/ArduPilot output, which may emit constant or restarted sequences during startup.

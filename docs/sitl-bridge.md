# Offline MAVLink v2 bridge skeleton (pre-SITL)

**Status: synthetic, offline, pre-SITL only. Never flight-ready. No PX4/ArduPilot SITL run has happened yet.**

`sitl_bridge.py` is the tested byte and state layer for a future SITL run. It is a pure-standard-library MAVLink 2 subset written by an AI coding agent, with no `pymavlink`, `MAVSDK`, autopilot process, or hardware driver. It exists so a later SITL session has something testable underneath it; it is not evidence that a SITL session, arming sequence, mode switch, or flight has occurred.

## What it does

- CRC-16/MCRF4XX and strict MAVLink 2 framing for five common messages.
- Encodes `SET_POSITION_TARGET_LOCAL_NED` from normalized `Command(yaw, forward, climb)` values.
- Decodes `HEARTBEAT`, `LOCAL_POSITION_NED`, `ALTITUDE`, and `RC_CHANNELS` into adapter state.
- Implements the `safety_supervisor.AutopilotAdapter` contract (`send`, `pose`, `altitude_m`, `manual_kill_active`).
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
- Per `(sysid, compid)`, the last accepted sequence number is tracked. Duplicate and older frames are dropped using `(last - seq) % 256 < 128` and counted in `frames_dropped_stale`; only accepted frames update state.
- `poll()` sends an automatic adapter `HEARTBEAT` at most once per `heartbeat_interval_s` (default 1 s; `None` or `0` disables it). `send_heartbeat()` sends one manually. The automatic heartbeat is quadrotor (`type=2`), generic autopilot (`0`), `base_mode=0`, `system_status=4` (active), MAVLink version 3.
- `poll(max_datagrams=N)` processes at most `N` datagrams already drained from the transport and discards any extras in that batch; extras are not carried into the next poll. `N` must be at least 1; `poll(max_datagrams=0)` is invalid and raises `ValueError`.

## Mapping

- Body-frame command `forward` in `[-1, 1]` becomes `vx = forward * hover_speed_mps`; `climb` becomes `vz = -climb * climb_speed_mps` because NED is down-positive. Climb up is negative `vz`.
- Body-frame `yaw` in `[-1, 1]` becomes `yaw_rate = radians(yaw * yaw_rate_dps)`. `yaw` itself is zero.
- `type_mask` is `0x05C7`: position, acceleration, and yaw are ignored; velocity and yaw rate are used.
- The frame is `MAV_FRAME_BODY_NED` (8), so velocities are interpreted in the drone body frame.

## Fail-closed behavior

- `fresh()` requires a heartbeat, a position, and an altitude, each within `stale_after_s` (default 2 s).
- `manual_kill_active()` is true when the RC kill channel is over `KILL_THRESHOLD_US` (default 1500 us) or exactly `0xFFFF`, and the kill latches until the adapter object is replaced.
- `manual_kill_active()` is also true whenever telemetry is stale or missing, so an adapter with no data reports a kill.
- Sending while stale is allowed; `SafetySupervisor` decides whether to zero the command. With a stale adapter, `step_adapter` therefore latches a kill and sends zeros.
- Malformed datagrams increment `decode_error_count` and never raise out of `poll()`. Bad magic, exact-length mismatch, zero-length payloads, bad CRC, unknown message IDs, padding overruns, and any incompatible flag are rejected.
- **Known limitation:** only five message IDs exist. Every other message an autopilot emits (for example `ATTITUDE` or `GLOBAL_POSITION_INT`) is decoded as unknown and inflates `decode_error_count`; this is not packet-loss measurement.

## Loopback usage

```python
from follow_me.controller import Command
from follow_me.safety_supervisor import SafetySupervisor
from follow_me.sitl_bridge import MavlinkAdapter, UdpTransport

with UdpTransport() as transport:          # bound to 127.0.0.1 on an ephemeral port
    adapter = MavlinkAdapter(transport, kill_channel=6)
    supervisor = SafetySupervisor()
    adapter.poll()
    supervisor.step_adapter(adapter, Command(0.0, 0.5, 0.0))
```

A test or future SITL harness sends encoded telemetry to `transport.local_address`; after the first datagram, `send()` and the automatic heartbeat reply to that peer. An explicit `peer=("127.0.0.1", port)` may also be passed to the constructor. The first `poll()` before any datagram has no peer yet and skips the automatic heartbeat until one arrives.

## Safety gate

`docs/safety.md` gate 1 (simulation in PX4 or ArduPilot SITL) is **not met**. The codec and adapter are ready to be wired to a SITL process, but an actual SITL run, mode/offboard handshake, arming sequence, and kill test against a simulator are still required.

## Explicit non-claims

- Not a SITL run, and not a PX4/ArduPilot driver.
- No MAVLink signing, so signed frames are rejected as incompatible.
- No mode switching, arming, parameter access, mission protocol, or telemetry rates.
- No hardware, radio, timing, packet-loss, or real-autopilot validation.
- No claim that the drone is safe, autonomous, or ready to fly. Human review is still required before any flight.

## Next steps

1. Start PX4 or ArduPilot SITL and point a loopback transport at its MAVLink port.
2. Add the mode/offboard handshake and stream-rate requests.
3. Verify heartbeat loss, position/altitude staleness, and RC kill against the simulator.
4. Record the actual run in `progress.md` only after it reproduces; keep this page's pre-SITL label until then.
5. Consider MAVLink signing, deeper sequence-loss statistics, and broader dialect coverage later.

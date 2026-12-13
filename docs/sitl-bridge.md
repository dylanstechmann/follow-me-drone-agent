# MAVLink v2 bridge and opt-in SITL gate

**Status: SITL-tested against one pinned, synthetic ArduPilot binary (repeated agent-run passes across harness revisions, recorded below), including additive autopilot-owned circle, altitude, and uploaded inclusion-polygon fence scenarios, RC-loss/GCS-loss failsafe scenarios, a unified combined-safety scenario, and a windy/turning `follow_filtered` + dropout mission-RTL scenario with arming checks enabled. Pre-flight software only: never flight-ready. No hardware, real autopilot, real receiver, bench kill, or human flight review has happened.**

`sitl_bridge.py` is the tested byte and state layer for SITL. It is a pure-standard-library MAVLink 2 subset written by an AI coding agent, with no `pymavlink`, `MAVSDK`, autopilot process, or hardware driver inside the module. The opt-in live harness module described below is the only tool/runtime Python module that requires `pymavlink`; `tests/test_sitl_bridge.py` imports it only optionally and stubs it when absent, and the setup script also imports it for a version guard. The bridge and runtime stay standard-library.

## What it does

- CRC-16/MCRF4XX and strict MAVLink 2 framing for ten common messages (`HEARTBEAT`, `SYS_STATUS`, `ATTITUDE`, `LOCAL_POSITION_NED`, `RC_CHANNELS`, `COMMAND_LONG`, `COMMAND_ACK`, `SET_POSITION_TARGET_LOCAL_NED`, `ALTITUDE`, `FENCE_STATUS`), separating `UnknownMessageError` from `FrameError`.
- Encodes `SET_POSITION_TARGET_LOCAL_NED` from normalized `Command(yaw, forward, climb)` values and provides opt-in `request_return_to_launch()` (`COMMAND_LONG` `MAV_CMD_NAV_RETURN_TO_LAUNCH = 20`).
- Decodes `HEARTBEAT`, `SYS_STATUS`, `ATTITUDE`, `LOCAL_POSITION_NED`, `ALTITUDE`, `RC_CHANNELS`, `COMMAND_ACK`, and `FENCE_STATUS` into adapter state (including true nose yaw with course-over-ground fallback and read-only autopilot, battery/sensor, command-ACK, and fence-status state).
- Implements the `safety_supervisor.AutopilotAdapter` contract (`poll`, `send`, `close`, `pose`, `altitude_m`, `manual_kill_active`, `kill_reason`).
- Provides a non-blocking, loopback-only UDP transport for tests (`127.0.0.1`; no external network).

## Message subset

| ID | Message | Direction | Fields used |
|---|---|---|---|
| 0 | `HEARTBEAT` | both ways | Incoming: link freshness plus read-only `AutopilotState` (`armed`, `custom_mode`, `system_status`, `base_mode`, `updated_s`) from the accepted autopilot component (non-autopilot components and GCS/invalid-autopilot heartbeats do not overwrite it). Outgoing: automatic rate-limited adapter heartbeat. |
| 1 | `SYS_STATUS` | autopilot to adapter | Read-only `SysStatus` (`voltage_battery_mv`, `current_battery_ca`, `battery_remaining_pct`, `sensors_present/enabled/health`, `load`, `drop_rate_comm`, `errors_comm`, `updated_s`; `voltage_battery_v` returns `None` for `0xFFFF`). Defined as the 43-byte MAVLink 2 common layout (`<3IHHhHHHHHHb3I`, `CRC_EXTRA=124`), so both `Copter-4.6.3`'s 31-byte base frames (via MAVLink 2 zero-extension) and `pymavlink==2.4.50`'s 43-byte extended frames decode cleanly. |
| 30 | `ATTITUDE` | autopilot to adapter | Finite `yaw` (NED radians, clockwise from north) normalized to `[0, 360)` degrees for true nose heading in `Pose`. Non-finite `yaw` keeps the previous heading and does not refresh attitude freshness. |
| 32 | `LOCAL_POSITION_NED` | autopilot to adapter | `x` is north and `y` is east, `z` becomes `-altitude`, and `vx`/`vy` provide the course-over-ground heading fallback (clockwise from north, speed >= 0.3 m/s) only when no fresh `ATTITUDE` frame has arrived. |
| 65 | `RC_CHANNELS` | autopilot to adapter | `chancount` and the declared kill channel; `0xFFFF` is invalid and kills. RSSI is ignored. |
| 76 | `COMMAND_LONG` | adapter to autopilot | Opt-in `request_return_to_launch(confirmation=0)` sends `MAV_CMD_NAV_RETURN_TO_LAUNCH` (20) to `(target_system, target_component)` with zero params (`<7fHBBB`, 33B, `CRC_EXTRA=152`). |
| 77 | `COMMAND_ACK` | autopilot to adapter | Read-only `CommandAck` (`command`, `result`, `progress`, `result_param2`, `target_system`, `target_component`, `updated_s`; `<HBBiBB`, 10B, `CRC_EXTRA=143`) from the accepted autopilot source addressed to `(0, 0)` or this adapter's `(system_id, component_id)`. |
| 84 | `SET_POSITION_TARGET_LOCAL_NED` | adapter to autopilot | `vx`, `vz`, `yaw_rate`, `type_mask`, target IDs, frame 8. Positions, accelerations, and `yaw` are zero. |
| 141 | `ALTITUDE` | autopilot to adapter | `altitude_relative` preferred, `altitude_local` fallback. Other altitudes decoded but unused. |
| 162 | `FENCE_STATUS` | autopilot to adapter | Read-only `FenceStatus` (`breach_status`, `breach_count`, `breach_type`, `breach_mitigation`, `breach_time_ms`, `updated_s`; `<IHBBB`, 9B, `CRC_EXTRA=189`) from the accepted autopilot source. |

## Receive conventions

- `LOCAL_POSITION_NED` is NED: `x` increases north, `y` increases east. `Pose` stores `(east, north)`, so `x` maps to `north` and `y` maps to `east`.
- Heading prefers true nose yaw from `ATTITUDE` (normalized clockwise from north on `[0, 360)`) from the accepted autopilot source whenever a finite `ATTITUDE` frame arrived within `stale_after_s` (`attitude_fresh()`); non-autopilot components do not overwrite nose yaw. While `ATTITUDE` is fresh, `LOCAL_POSITION_NED` does not overwrite `Pose.heading_deg` during hover, sideslip, or reverse motion. When `ATTITUDE` is absent or stale, `LOCAL_POSITION_NED` falls back seamlessly to course over ground (`atan2(vy, vx)`) while horizontal speed is at least `MIN_HEADING_SPEED_MPS` (0.3 m/s) with finite velocities, keeping the previous heading otherwise; non-finite `x`/`y`/`z` position frames are ignored without refreshing position freshness. `fresh()` does not require `ATTITUDE`.
- Read-only `HEARTBEAT` autopilot state (`autopilot_state()` / `autopilot_state_fresh()`) exposes a frozen `AutopilotState(armed, custom_mode, system_status, base_mode, updated_s)` from the accepted autopilot component (matching `accept_system_id`/`accept_component_id`, or `target_system`/`target_component` when unset, and ignoring `MAV_TYPE_GCS` and `MAV_AUTOPILOT_INVALID`). It is strictly observational and never alters `manual_kill_active()`, `kill_reason()`, or default `SafetySupervisor` behavior.
- Read-only `COMMAND_ACK`, `FENCE_STATUS`, and `SYS_STATUS` getters (`last_command_ack(command=...)`, `fence_status()`/`fence_status_fresh()`, `sys_status()`/`sys_status_fresh()`) are likewise gated on the accepted autopilot source (`_is_autopilot_source`); `COMMAND_ACK` additionally drops ACKs targeted to a different `(system_id, component_id)` (allowing `0` wildcards). None of these getters change `fresh()`, `manual_kill_active()`, or default `SafetySupervisor` behavior.
- Opt-in `MavlinkAdapter.request_return_to_launch(confirmation=0)` transmits one `COMMAND_LONG(MAV_CMD_NAV_RETURN_TO_LAUNCH = 20)` frame to `(target_system, target_component)` using the adapter's shared send/transport-error handling. In `SafetySupervisor`, opt-in keyword-only flags `escalate_return_home=True` (default `False`) and `suppress_non_guided=True, guided_custom_mode=<int>` (default `False`/`None`) let `step_adapter(..., mode=...)` issue a single-shot mission-RTL escalation (always outranked by manual kill, retrying on a later tick only if the local transmit failed with a transport error or raised before sending) and fail closed by suppressing non-zero velocity setpoints to zero whenever the adapter does not report a fresh `AutopilotState.custom_mode == guided_custom_mode`.
- `ALTITUDE` prefers `altitude_relative` when finite, falls back to `altitude_local` when finite, and otherwise keeps the previous altitude without refreshing altitude freshness. A truncated frame pads missing bytes with zeros, so a 1-byte `ALTITUDE` legitimately reports relative altitude `0.0`.
- Optional `accept_system_id` (1..255) and `accept_component_id` (0..255) drop decoded known frames from other sources before they reach adapter state. Each such drop increments `frames_filtered`; unsupported message IDs raise `UnknownMessageError` (counted in `unknown_msgid_count`) while malformed framing/CRC/length/flags raise `FrameError` (counted in `framing_error_count`), with `decode_error_count == unknown_msgid_count + framing_error_count`.

### Sender sequence contract

A telemetry sender must increment `seq` by one for every MAVLink message it sends, and the value wraps `255 -> 0`. Two frictions are tolerated on purpose:

- A **restart** may resume at any sequence value. Per `(sysid, compid)` the adapter tracks the last accepted sequence and computes the modular delta `(seq - last) % 256`. Deltas `1..128` are consecutive or large forward jumps and are accepted. A delta of `0` is a duplicate, still live, and is applied and counted in `frames_duplicate`, because some harnesses keep a constant `seq`. Only deltas `129..255` (genuinely older) are dropped and counted in `frames_dropped_stale`.
- The stale streak counts out-of-window frames and resets only on an accepted forward frame (a duplicate does not reset it). After **two such frames without a forward acceptance between them** the adapter treats the stream as restarted, re-synchronises on the second frame, and accepts from there. One stale frame is therefore lost at a restart, and a restart that happens to land inside the window is accepted immediately.
- A restart that lands inside the window, a constant `seq`, and a duplicate of the newest frame are indistinguishable from live traffic by design; every such frame updates state. An isolated old frame that arrives after newer traffic is the only thing dropped.

`poll()` also sends an automatic adapter `HEARTBEAT` at most once per `heartbeat_interval_s` (default 1 s; `None` or `0` disables it). `send_heartbeat()` sends one manually. The automatic heartbeat is quadrotor (`type=2`), generic autopilot (`0`), `base_mode=0`, `system_status=4` (active), MAVLink version 3.

`poll(max_datagrams=N)` forwards `N` to `transport.poll(N)` whenever the transport accepts a `max_datagrams` parameter (keeping unread UDP/transport datagrams queued for subsequent polls instead of dropping them), while preserving backward compatibility with zero-argument custom/fake transports by slicing the returned batch to `N`. `N` must be in `1..4096`; `poll(max_datagrams=0)` is invalid and raises `ValueError`.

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
| `unknown_msgid_count` | valid MAVLink 2 frames with unsupported message IDs (`UnknownMessageError`) |
| `framing_error_count` | malformed datagrams: bad magic, truncation, length overrun, CRC mismatch, incompatible flags (`FrameError`) |
| `decode_error_count` / `last_decode_error` | `unknown_msgid_count + framing_error_count` (backward-compatible total) and the last reason |
| `transport_error_count` / `last_transport_error` | transport `OSError`s and the last reason |
| `link_state` | `no_peer`, `peer_seen`, or `closed` |
| `kill_reason()` | `rc`, `rc_invalid`, `stale`, or `None` |
| `attitude_fresh()` | whether a finite `ATTITUDE` nose-yaw frame arrived within `stale_after_s` |
| `autopilot_state()` / `autopilot_state_fresh()` | read-only frozen `AutopilotState` (`armed`, `custom_mode`, `system_status`, `base_mode`, `updated_s`) from accepted autopilot heartbeats |
| `last_command_ack(command=...)` | read-only frozen `CommandAck` from accepted autopilot matching optional command ID and adapter target ID |
| `fence_status()` / `fence_status_fresh()` | read-only frozen `FenceStatus` (`breach_status`, `breach_count`, `breach_type`, `breach_mitigation`, `breach_time_ms`, `updated_s`) |
| `sys_status()` / `sys_status_fresh()` | read-only frozen `SysStatus` (`voltage_battery_mv`, `voltage_battery_v`, `current_battery_ca`, `battery_remaining_pct`, sensor bitmaps, `updated_s`) |

Unsupported or unknown message IDs are rejected during decode via `UnknownMessageError` and counted in `unknown_msgid_count` (also reflected in `decode_error_count`), keeping `framing_error_count` dedicated to real wire/CRC/framing errors rather than unsupported dialect traffic.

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
- Malformed datagrams increment `framing_error_count` (and `decode_error_count`) and never raise out of `poll()`. Bad magic, exact-length mismatch, zero-length payloads, bad CRC, padding overruns, and any incompatible flag are rejected as `FrameError`; unsupported message IDs raise `UnknownMessageError` and increment `unknown_msgid_count`.
- **Known limitation:** only ten message IDs exist. Every other message an autopilot emits (for example `GLOBAL_POSITION_INT` or `SERVO_OUTPUT_RAW`) raises `UnknownMessageError` and increments `unknown_msgid_count` (and therefore `decode_error_count`), while `framing_error_count` isolates actual framing/CRC errors; neither counter is a packet-loss measurement. Note that pinned `Copter-4.6.3` `udpclient` also emits three 2-byte startup fragments (`0x30 0x20`) at boot before EKF ready (`framing_errors_startup = 3`), after which live flight framing errors stay strictly `0`.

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

## Opt-in live SITL gate

The live gate is deliberately opt-in and stays out of the default suite. It needs POSIX, an ArduPilot Copter source checkout at tag `Copter-4.6.3`, commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538` (default root `/tmp/ardupilot-sitl`, overridable with `FOLLOW_ME_SITL_ROOT`), its built `build/sitl/bin/arducopter` (SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`), and a venv with `pymavlink==2.4.50` (default `/tmp/sitl-venv`, overridable with `FOLLOW_ME_SITL_VENV`). `tools/setup_sitl_live.sh` reproduces that setup under `/tmp`; it has no repository runtime dependency.

Run the wrapper (the harness itself is launched under the SITL venv, with `PYTHONPATH=<repo>/src`, a 480 s timeout, its own process group, and report plus both SITL logs dumped on failure; two further opt-in tests send an external `SIGTERM`, one after SITL is running to check cleanup and one as soon as the handlers are installed to require a report):

```
FOLLOW_ME_SITL=1 .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py
```

Run the harness directly (it is executable):

```
PYTHONPATH=src FOLLOW_ME_SITL=1 /tmp/sitl-venv/bin/python tools/sitl_bridge_live_harness.py --report /tmp/follow-me-sitl-report.json
```

`tests/test_sitl_bridge_live.py` skips unless `FOLLOW_ME_SITL=1` is set on POSIX, so ordinary `pytest` never needs pymavlink. The harness requires the exact source commit and tag and the exact binary SHA-256, plus `pymavlink==2.4.50`. A source or hash mismatch is fatal; `FOLLOW_ME_SITL_ALLOW_OTHER=1` downgrades both to recorded warnings and still fails the run for a pymavlink mismatch. `tools/setup_sitl_live.sh --check` enforces the same pins: it exits nonzero on any mismatch in the default mode and prints "verified" only when everything passes. Under `--allow-other` mismatches are warnings, it prints "verified with warnings" and exits 0, while the pymavlink version stays exact. A rebuild at a custom root produces a path-dependent binary hash and therefore needs `--allow-other`.

Every run creates a fresh `tempfile.mkdtemp(prefix="follow-me-sitl-")` outside the repository and leaves it in place for inspection, including both SITL logs and, unless `--report` names another path, the report. It reserves loopback ports for bridge UDP, GCS TCP, raw-RC UDP, serial2, sim in/out, the full SITL base block (`base`, `base+2/3/5/6/7/8`), and 9555 when free; 9555 is SITL's Irlock port derived for instance 55 (`9005 + 55*10`), not a generic external port, and a warning is recorded if either the TCP or the UDP occupant probe finds it in use (the UDP probe binds without `SO_REUSEADDR`, so reuse-masked occupancy still warns). The base block is reserved defensively: serial0..2 are all overridden, so only serial0 and serial2 bind in the observed run, but a future override change may need the rest. It uses instance 55, redirects SITL stdout and stderr to separate log files, and cleans up with `SIGCONT`/`SIGTERM` plus a `SIGKILL` fallback. The exact command, ports, pinned metadata, frame counts, per-check booleans, timings and metrics are written to one JSON report. A `Tools` symlink is placed in the work directory so the required relative `Tools/autotest/default_params/copter.parm` path works with `cwd` set to the temporary directory.

ArduPilot 4.6.3 parses a `tcp` serial argument as a port number and adds any value of 1000 or less to `--base-port`. Serial0 is therefore passed as the numeric `tcp:<gcs>` form with `<gcs>` above 1000, and serial2 as `tcp:<serial2>`. Only those two overrides bind in the observed run; the rest of the base block is held defensively rather than because the current serial paths need it.

The harness installs `SIGTERM`/`SIGINT` handlers that raise through the normal failure path, so the `finally` block still resumes a stopped SITL, terminates the recorded PID, waits, and falls back to `SIGKILL`. Cleanup checks the recorded spawned PID, not a global process-name intersection. SITL runs in the harness process group, so the pytest wrapper can signal the whole group on timeout.

What it does, in order:

1. Waits for a bridge peer, fresh decoded telemetry, a position, RC input, a synthetic altitude and MAVLink 2, with zero known-frame and zero outbound decode failures.
2. Connects a `pymavlink` GCS on serial0 as source 255/190, waits for `EKF_POS_HORIZ_ABS|EKF_POS_VERT_ABS`, confirms GUIDED with three heartbeats plus the mode string, arms with `MAV_CMD_COMPONENT_ARM_DISARM` parameter 2 `21196`, takes off to 5 m and waits for tool altitude at least 3 m, armed air state, stable hover, a measured hover altitude in 4.5–5.5 m and adapter altitude at least 2.5 m.
3. Drives the real pipeline: one long-lived `Council(speed_scale_mps=adapter.hover_speed_mps)`, a rider anchored 12 m ahead and moved at 1 m/s, one long-lived `SafetySupervisor`, and `step_adapter`. It requires a positive council command, one ID 84 frame with mask `0x05C7` and `vx` in a 0.4–1.4 m/s window, more than 0.5 m along track, and no kill or geofence clamp. The transmitted velocity scale is halved to 1 m/s after takeoff so the later kill stops inside the drift budget; the council's feed scale remains the required 2 m/s and the measured `vx` is about 0.52 m/s.
4. Ticks a temporary `SafetySupervisor` against the live pose and altitude: a 0.1 m radius envelope must report `geofence_radius` and reduce forward, and a temporary ceiling set 0.25 m below the sampled live altitude (to exceed hover jitter) must report `altitude_ceiling` with the full-precision ceiling recorded and zero climb asserted. The main supervisor is untouched.
5. Sends channel 6 at 1800 us and 20 Hz, requires SITL to report at least 1700 us, the adapter to latch `rc`, the supervisor to latch exactly `manual_kill_latched`, the first all-zero setpoint within 0.5 s, every later setpoint zero, and less than 0.4 m drift in 1 s. Releasing channel 6 to 1000 us leaves both latches in place; `reset_kill(confirmed_disarmed=True)` is re-latched from the adapter.
6. Creates adapter B on the same wrapped transport, freezes exactly the SITL PID with `SIGSTOP`, requires the first zero in 1.9–3.2 s, `fresh()` false, reason `stale`, supervisor reason `telemetry_stale`, and zero setpoints. `SIGCONT` must restore freshness within 15 s while the supervisor stays latched; after a reset, a recovery command must produce nonzero frames and more than 0.2 m in 2 s.
7. Stops the B poller, injects one captured older position frame and one exact duplicate to require the `frames_dropped_stale` and `frames_duplicate` counters, sends one frame from a spoofed local port to require `source_rejected == 1`, then closes B and the transport, proves `poll()` is empty and `send()` raises, closes A idempotently, and requires zero transport errors, zero known-frame decode failures, zero outbound decode failures, a clean `SIGTERM`, and no spawned arducopter process left.

### Synthetic ALTITUDE

ArduPilot streams `LOCAL_POSITION_NED` but not `ALTITUDE` (141), so the adapter's separate altitude freshness would never become true. `AltitudeRefreshTransport` decodes inbound datagrams for diagnostics and, whenever a last position exists, appends at most one synthetic `ALTITUDE` per 100 ms with `altitude_relative = max(0, -z)` (clamped at 0), the position frame's system id, a dedicated component id 190 and its own sequence. Synthesis is not strictly "after the first position frame": only the last z and system id are kept, so it resumes whenever a last position exists, including across a peer restart. Re-emitting that last z every ≤100 ms means altitude freshness cannot fail independently while `poll()` runs; only heartbeat and position freshness can go stale. The synthetic frame with component 190 is filtered by an `accept_component_id=1` adapter; the harness itself leaves the component filter unset, so the filtering is proven only by that offline regression, not by the live run. `poll()` never returns more than `max_datagrams` frames, so a due synthetic frame is skipped when the inner batch already filled the cap. The real sender's sequence is untouched. `time_usec` comes from the host monotonic clock, not vehicle boot time; the adapter does not use it. The wrapper serializes `poll()`/`send()` on one shared lock, so the synthetic sequence also increments under that lock. It counts `synthetic_altitudes`, known-message decode failures, unsupported frames and malformed outbound datagrams, and delegates transport state and `close()`.

The bridge runs as system 1, component 190 rather than component 1. Component 190 is required for two reasons: ArduPilot's `MAVLink_routing::check_and_forward` returns early for packets whose system id and component id both equal its own (1/1), so the bridge's outbound 1/1 frames are silently dropped, and the separate component id keeps the synthetic altitude sequence from colliding with the autopilot's. The harness asserts the literal 190 in the report.

### Autopilot fence scenarios (`--scenario fence`, `--scenario altitude`)

The default gate stays byte-for-byte on `FENCE_ENABLE 0`. Both additive scenarios remove that line and emit exactly one `FENCE_ENABLE 1`, plus a common block: `FENCE_ACTION 1`, `FENCE_RADIUS 30`, `FENCE_MARGIN 2`, `FENCE_AUTOENABLE 0`, `AVOID_ENABLE 0`, `RTL_ALT 500` cm, `RTL_SPEED 500` cm/s and `RTL_CONE_SLOPE 3`. `FENCE_ACTION 1` is ArduPilot's `RTL_AND_LAND`; in these runs RTL succeeds and no landing outcome is claimed. Fence avoidance is disabled so a commanded setpoint crosses the boundary instead of stopping at the margin. Each scenario reads every emitted parameter back exactly.

**Circle scenario (`--scenario fence`)** adds circle-only `FENCE_TYPE 2` and `FENCE_ALT_MAX 30`. After takeoff and a clear initial `FENCE_STATUS`, a 500 m `SafetySupervisor` envelope commands full forward and keeps commanding it through the breach, so its clamp cannot be what stops the vehicle. The run requires a `FENCE_STATUS` breach with `breach_status 1`, `breach_type 3` (boundary), count at least 1 and the maximum observed pose at least 30 m from the centre; the `Circle fence breached` STATUSTEXT; mode RTL with the vehicle armed and the last component-1 autopilot heartbeat on RTL; no supervisor clamp, kill or geofence/altitude reason; a forward frame at the breach; at least 2 m of return; breach clearing; and a final position inside. Distance uses the maximum observed value through the mode response rather than a sampling tolerance; the status, type and count remain the primary proof.

**Altitude scenario (`--scenario altitude`)** adds altitude-only `FENCE_TYPE 1` and `FENCE_ALT_MAX 12`. A 50 m supervisor ceiling sits well above the 12 m autopilot cap, and the harness commands full climb and keeps commanding it through the breach, so the supervisor cannot clamp it. The run requires `breach_status 1`, `breach_type 2` (`MAXALT`), count at least 1 and the maximum observed altitude at least 12 m; the `Max Alt fence breached` STATUSTEXT; RTL with the vehicle armed and the last component-1 heartbeat on RTL; no supervisor clamp or kill; a climb frame at the breach; at least 2 m of descent; breach clearing; and a final altitude below the cap. The observed descent is recovery evidence, not a touchdown claim.

A no-reaction autopilot fails either run; the assertions are not softened to pass. Both scenarios also check zero transport and known-frame decode failures, an idempotent close after stopping the poller, and the normal clean `SIGTERM`/no-orphan cleanup.

Bring-up exposed three harness-level issues, fixed without weakening the response checks: `FENCE_TYPE 1` was mistaken for circle (it is altitude; the circle bit is 2); the first boundary sample could sit just under the radius, now solved by maximum-observed tracking through the mode response; and an early autopilot-mode metric was polluted by the component-190 bridge heartbeat, now restricted to component 1. A test-only name mismatch between the generic parameter checks and the altitude wrapper was also corrected.

Final-hash evidence for both scenarios, on the same pinned assets above: circle `/tmp/follow-me-fence-21/report.json`, `/tmp/follow-me-fence-22/report.json` and `/tmp/follow-me-fence-23/report.json` passed **71 of 71 checks** each in 77.6 s, 77.1 s and 78.4 s external time, with breaches at 30.587 m, 31.464 m and 31.364 m; altitude `/tmp/follow-me-alt-3/report.json` and `/tmp/follow-me-alt-4/report.json` passed **71 of 71** each in 75.7 s and 76.2 s, with 12.373 m and 12.370 m breaches, 2.048 m and 2.047 m descent, final 10.325 m and 10.323 m, and `Max Alt fence breached`. Every one had `non_fatal=[]`, `supervisor_clamped=false`, the component-1 RTL response, zero transport errors, a clean `SIGTERM`, returncode 0 and no spawned arducopter. The full opt-in wrapper passed **5 of 5 in 226.91 s**: unchanged default **90 of 90** (`/tmp/follow-me-sitl-0_r91d3y/report.json`), circle **71 of 71** (`/tmp/follow-me-sitl-87xjcymb/report.json`, 31.440 m breach), altitude **71 of 71** (`/tmp/follow-me-sitl-br5g713v/report.json`, 12.289 m breach), and both SIGTERM tests. Report SHA-256 values: `0c5f95a3952810d3b9f16a6c4a43a910432a21d500bd78741d32666a51dc7a5d`, `81432f86a4195b957ce788fdbba020971697e204d44d6b870a8a5f49f9d57b4c`, `6f20fa326b1569bca594be1f48a81d9d1caa1b2c7b4607eb1299c4f268fd788d`. The external-`SIGTERM` cleanup test passed **8 of 8** final-hash repetitions with returncode -15, `sitl_terminated`/`no_spawned_sitl_remains` true and no arducopter. Harness SHA-256 `826ac5774ca5e9887d33589e54cfbf7d13bef5a76523cff2f01084a024a199ac`, setup SHA-256 `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`.

### Autopilot RC-loss and GCS-loss failsafe scenarios (`--scenario rc_loss`, `--scenario gcs_loss`)

Both additive scenarios replace the default `ARMING_CHECK 0` with `ARMING_CHECK 1` and enable exactly one autopilot failsafe. Every emitted parameter is read back. The software supervisor uses a 500 m/50 m envelope and sends only zero setpoints, so it cannot clamp or kill the vehicle; the bridge heartbeat is system 1/component 190 and is not counted as the GCS. The run fails closed if the autopilot reaction is not observed.

- **Common arming-check negative proof.** In GUIDED and disarmed, the scenario induces the configured failsafe, requires the component-1 failsafe STATUSTEXT and a critical heartbeat status, then sends a checked (non-forced) arm. The command must be rejected and the matching `PreArm` text must arrive. After the failsafe clears, the same checked arm must be accepted and the vehicle must take off normally. RC throttle sits at 1000 us only while checked arming so the throttle-neutral check passes; it returns to 1500 us afterwards.
- **RC loss (`--scenario rc_loss`).** Adds `FS_THR_ENABLE 1` (RTL), `FS_THR_VALUE 975` and `RC_FS_TIMEOUT 1`. It flips SITL's supported `SIM_RC_FAIL 1` switch, so the pinned `AP_RCProtocol_UDP` backend stops pumping RC pulses and the autopilot's own radio failsafe times out; no supervisor event is faked. The in-air phase requires `Radio Failsafe`, a critical heartbeat status, component-1 RTL, the mode staying RTL, still-armed, zero supervisor clamp/kill, the supervisor still ticking, the adapter fresh with no kill reason, and a response within 6 s.
- **GCS loss (`--scenario gcs_loss`).** Adds `FS_GCS_ENABLE 1` (RTL) and `FS_GCS_TIMEOUT 2`, with `SYSID_MYGCS 255`. A dedicated system-255 `GcsHeartbeat` thread sends real heartbeat frames from the GCS; pausing it removes only heartbeats while the GCS TCP link, RC sender, bridge, supervisor and poller keep running. The in-air phase requires `GCS Failsafe`, a critical heartbeat status, component-1 RTL, the mode staying RTL, still-armed, zero supervisor clamp/kill, the supervisor still ticking, the adapter fresh with no kill reason, and a response within 8 s.
- **Scope.** This is the autopilot failsafe path, not the adapter's channel-6 RC kill. `SIM_RC_FAIL` and the paused heartbeat are SITL mechanisms; a real receiver and a bench kill remain untested. The configured action is RTL only; other actions, FS_OPTIONS combinations, landing outcomes, and recovery to the original mode are not claimed.

Final-hash evidence (harness SHA-256 `e93edca90d116e4598c684ccd0bc665372db24d306064cd6bb53dbf42bbd293b`, same pinned binary and `pymavlink` 2.4.50). Every listed run had `non_fatal=[]`, all checks true, component-1 mode 6 (RTL), `supervisor_clamped=false`, `supervisor_kill=false`, adapter fresh with no kill reason, zero transport errors, a clean `SIGTERM`, returncode 0 and no spawned arducopter:

- RC loss: `/tmp/follow-me-sitl-u5j5i8yi/report.json` **74 of 74** in 66.3 s with a 1.0041 s response, SHA-256 `a44d5a33e0e6c4e646946a334c5f9ca8c22da57607bd909280db81e8c72a28b1`; `/tmp/fm-rc-final1.json` **74 of 74** in 66.3 s with 1.0045 s, SHA-256 `4cb0e4047e5d0b3ca240f9295086ffbbf187bfe716fdf70af588461361671c45`; `/tmp/fm-rc-final2.json` **74 of 74** in 66.31 s with 1.0048 s, SHA-256 `9e8afc1650cc24e2ceecc60d00f556232c5756ead0ebc8a04b0734396c9a611b`.
- GCS loss: `/tmp/follow-me-sitl-8agof9b5/report.json` **71 of 71** in 67.06 s with a 1.7559 s response, SHA-256 `1016736c2180050e39616172381875849d925a1ded87ffafb72416ae5e6ce800`; `/tmp/fm-gcs-final1.json` **71 of 71** in 68.06 s with 1.7569 s, SHA-256 `fc6dfcb66f56d6b63bf6347be92e027d4ac822993bb5a9c1bc8189340d49c69b`; `/tmp/fm-gcs-final2.json` **71 of 71** in 68.07 s with 1.7584 s, SHA-256 `ac89c3b5ef242c285acd5199dac555158fea85447e4b50d4304ec19cb7f22766`.

The full final opt-in wrapper passed **7 of 7 in 355.37 s** on that hash: unchanged default **90 of 90** (`/tmp/follow-me-sitl-p_asigrq/report.json`, 67.58 s), circle **71 of 71** (`/tmp/follow-me-sitl-wzwyna_a/report.json`, 74.85 s), altitude **71 of 71** (`/tmp/follow-me-sitl-8v1swdcp/report.json`, 74.72 s), both failsafe gates, the external-`SIGTERM` cleanup test (`/tmp/follow-me-sitl-gipmjyw_/report.json`, 12 of 12 cleanup checks, returncode -15) and the early-`SIGTERM` report test (`/tmp/follow-me-sitl-report-76160.json`). The external-`SIGTERM` cleanup test also passed **8 of 8** additional repetitions, each with `sitl_terminated`/`no_spawned_sitl_remains` true, returncode -15, `sigkill_used=false`, an empty spawned-PID list and no arducopter. Setup `--check` verified the pinned assets.

### Unified combined-safety scenario (`--scenario combined`, 2026-12-13)

The additive `--scenario combined` gate leaves the 5 earlier scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`) and their parameter sets and check counts untouched, and enables all configured autopilot safety layers concurrently on the same pinned `Copter-4.6.3` binary: `ARMING_CHECK 1`, circle + altitude fences (`FENCE_ENABLE 1`, `FENCE_TYPE 3`, `FENCE_ACTION 1`, `FENCE_RADIUS 30`, `FENCE_MARGIN 2`, `FENCE_ALT_MAX 30`, `FENCE_AUTOENABLE 0`, `AVOID_ENABLE 0`), `RTL_ALT 500`, `RTL_ALT_FINAL 0`, `RTL_LOIT_TIME 0`, `RTL_SPEED 500`, `RTL_CONE_SLOPE 3`, RC loss (`FS_THR_ENABLE 1`, `FS_THR_VALUE 975`, `RC_FS_TIMEOUT 1`), GCS loss (`FS_GCS_ENABLE 1`, `FS_GCS_TIMEOUT 2`, `SYSID_MYGCS 255`), and low-battery RTL (`BATT_FS_LOW_ACT 2`, `BATT_LOW_TIMER 1`, `BATT_LOW_VOLT 10.5`, `BATT_ARM_VOLT 11.2`). A dedicated system-255 `GcsHeartbeat` thread runs continuously so GCS failsafe stays quiescent while the combined scenario runs.

What `--scenario combined` checks fail-closed:

1. Exact parameter read-back for all 26 combined parameters (`combined_params_applied`).
2. Decoded `ATTITUDE` frames on serial1 (`SR1_EXTRA1 2`) aligned within 5° of the `353°` home heading (explicitly rejecting `0.0°` defaults) and read-only `HEARTBEAT` `AutopilotState` showing GUIDED disarmed before arming.
3. Ground checked-arming negative proof: setting `SIM_BATT_VOLTAGE` to `10.8 V` (above `BATT_LOW_VOLT`, below `BATT_ARM_VOLT`) rejects checked arming with `PreArm: Battery 1 below minimum arming voltage`; restoring `12.6 V` passes checked arming with all safety layers enabled concurrently, followed by takeoff to 5 m and armed GUIDED `AutopilotState`.
4. Live `Council -> SafetySupervisor -> MavlinkAdapter` follow inside the 30 m / 30 m fence envelope using decoded `ATTITUDE` nose yaw, requiring `>= 2.0 m` along-track travel, valid ID 84 velocity setpoints (`mask 0x05C7`), zero fence breaches, and zero supervisor clamps or kills.
5. Autopilot-driven low-battery RTL triggered via `SIM_BATT_VOLTAGE 9.8` (< `BATT_LOW_VOLT 10.5`): requires `Battery Failsafe` STATUSTEXT, `MAV_STATE_CRITICAL`, component-1 RTL on both GCS serial0 and bridge `AutopilotState` within 6 s, zero fence breaches, autonomous return within 1.5 m of home, descent from >= 4 m to <= 0.25 m, `Disarming motors` STATUSTEXT, and auto-disarm (`armed=False`) observed on both GCS and bridge `AutopilotState` within 45 s while the supervisor keeps ticking cleanly with zero clamps, zero false adapter kills, fresh telemetry, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, and zero surviving `arducopter` processes.

The latent `default` duplicate-injection race (`last_seq` matching an `ATTITUDE` or other non-position `(1, 1)` frame absent from `recent_positions`) was also closed by selecting `(1, 1)` injection frames from `AltitudeRefreshTransport.recent_frames` (capturing all decoded known frames while keeping `recent_positions` intact for the `recovered_position_frames` metric).

Final-hash evidence (2026-12-13, `sitl_bridge.py` SHA-256 `a91f6a35c17e0617c89acd93f80430422ee245fbc2a9496139a2aeab40f02a24`, harness SHA-256 `010fd9d096e5d666852957a864981e3b0f1fb69ec3b9b664dd95065664c796c3`, setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`, same pinned `Copter-4.6.3` binary and `pymavlink==2.4.50`):

- Standalone combined runs (2 consecutive passes):
  - `/tmp/fm-combined-review1.json`: **104 of 104 checks true** (`91.04 s`, SHA-256 `2b3333031767bcafcc953f9689f306efc7e9f723cb7c33736b45ee92f71a99f8`), takeoff heading `352.747°` (177 decoded `ATTITUDE` frames), `2.071 m` follow motion, RTL in `1.2567 s`, `SIM Hit ground`, auto-disarm in `20.5076 s` at `-0.014 m` altitude and `0.013 m` from home, `non_fatal=[]`, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, returncode 0, no surviving `arducopter`.
  - `/tmp/fm-combined-review2.json`: **104 of 104 checks true** (`90.09 s`, SHA-256 `ed036f5c639e75a7aa92eb137788c83855fef3793083487d53b85c66af4dddad`), takeoff heading `352.75°` (175 decoded `ATTITUDE` frames), `2.072 m` follow motion, RTL in `1.2555 s`, `SIM Hit ground`, auto-disarm in `19.7552 s` at `0.0 m` altitude and `0.013 m` from home.
- Full opt-in wrapper suite (`FOLLOW_ME_SITL=1`): **8 of 8 passed in 444.59 s** on the same final hashes:
  - `default` **90 of 90** (`/tmp/follow-me-sitl-x5o74o1f/report.json`, SHA-256 `008831bcc840c964731f8c2f1465e31cede3f1a0d2b2b8031c5f92af78169721`; `124` decoded `ATTITUDE` frames, `dup_len=40` confirming the `ATTITUDE` duplicate-injection race fix in live execution).
  - `fence` **71 of 71** (`/tmp/follow-me-sitl-_5d3u01q/report.json`, SHA-256 `add5f062551062dc52cb56c31f534196b40b7820b613064f0261872689436f61`, breach `31.486 m`).
  - `altitude` **71 of 71** (`/tmp/follow-me-sitl-b21rzfbv/report.json`, SHA-256 `d3958f5ed301e14c83084a36255f257e1defa6136b751a7d6762ec24de19c6b2`, breach `12.289 m`).
  - `rc_loss` **74 of 74** (`/tmp/follow-me-sitl-bjyu4aiw/report.json`, SHA-256 `9573f27b6fb648dd0c92d015606222dbd9bbdc3f543b6f5ba203f91fa8009582`, response `1.0043 s`).
  - `gcs_loss` **71 of 71** (`/tmp/follow-me-sitl-qo1ty2wy/report.json`, SHA-256 `e6d9276f01747c60356c656516350e0f7ed6e2b96eb810192b5ceef56a986aaa`, response `2.2576 s`).
  - `combined` **104 of 104** (`/tmp/follow-me-sitl-owh8lfad/report.json`, SHA-256 `521f24ec0dabf1f526e959efffa3f15d57691b8c0af407607219484111b4974c`, RTL `1.2544 s`, auto-disarm `20.5051 s`, `final_alt=0.0 m`, `home_dist=0.013 m`).
  - Both SIGTERM tests passed with zero surviving `arducopter` processes (`pgrep -a arducopter` empty).

### Polygon inclusion fence and dynamic wind/mission-RTL scenarios (`--scenario polygon`, `--scenario dynamic_rtl`, 2026-12-13)

Two further additive scenarios leave all six earlier scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`, `combined`) and their parameter sets and check counts untouched, and run on the same pinned `Copter-4.6.3` binary with `ARMING_CHECK 1` and `SR1_EXT_STAT 2` (streaming `FENCE_STATUS` and `SYS_STATUS` directly on serial1 to `MavlinkAdapter`):

- **Inclusion polygon fence (`--scenario polygon`, 82 checks):** enables `FENCE_ENABLE 1`, `FENCE_TYPE 4` (polygon only), `FENCE_ACTION 1`, `FENCE_MARGIN 2`, `FENCE_AUTOENABLE 0`, `AVOID_ENABLE 0`, `RTL_ALT 500`, `RTL_SPEED 500`, `RTL_CONE_SLOPE 3`, `ARMING_CHECK 1`, `SR1_EXT_STAT 2` (all 11 read back). Before checked arming, uploads a 4-vertex `[-25, +25] m` inclusion square around home via `MAV_MISSION_TYPE_FENCE` (`MISSION_COUNT(4, mission_type=1)` -> serving both `MISSION_REQUEST` and `MISSION_REQUEST_INT` with `MISSION_ITEM_INT(command=5001, param1=4.0, frame=MAV_FRAME_GLOBAL_INT, mission_type=1)` -> `MISSION_ACK(type=0, mission_type=1)`). After checked arming and takeoff to 5 m, a 500 m / 50 m supervisor commands forward through the north boundary and fails closed unless: `MavlinkAdapter.fence_status()` directly decodes `FENCE_STATUS` (`breach_status=1`, `breach_type=3`, `breach_mitigation=1`, `breach_count >= 1`) on serial1; `MavlinkAdapter.sys_status()` decodes fresh `SYS_STATUS` (~12.6 V) on serial1; `"Polygon fence breached"` and `"Fence breach cleared"` arrive; component-1 switches to RTL and returns `>= 2.0 m` inside the polygon; the supervisor never clamps or kills across any tick loop; `framing_errors_startup <= 5` (3 boot fragments before EKF ready) and post-fresh `framing_error_count` delta is `0` across upload, checked arming, takeoff, hover, breach, RTL, and breach clear; zero transport/known-decode/outbound-decode failures; clean `SIGTERM` and zero surviving `arducopter`.
- **Dynamic wind/turning follow & mission-RTL escalation (`--scenario dynamic_rtl`, 106 checks):** enables `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 3`, `FENCE_ACTION 1`, `FENCE_RADIUS 30`, `FENCE_ALT_MAX 30`, `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, `FS_OPTIONS 0`, `RTL_ALT 500`, `RTL_ALT_FINAL 0`, `RTL_LOIT_TIME 0`, `SR1_EXT_STAT 2`, plus synthetic wind (`SIM_WIND_SPD 3.0`, `SIM_WIND_DIR 90`, `SIM_WIND_TURB 1.0`, all 25 parameters read back) with a continuous system-255 `GcsHeartbeat`. Drives `Council(follow_filtered=True, speed_scale_mps=2.0)` with opt-in `SafetySupervisor(escalate_return_home=True, suppress_non_guided=True, guided_custom_mode=4)` tracking a turning and stopping synthetic rider under wind, requiring `>= 2.0 m` follow travel, nonzero commanded `yaw_rate` (`>= 0.05 rad/s`), and `ATTITUDE` nose yaw rotation `>= 20.0°`. Then injects a complete sensor dropout (`tracking -> dead_reckoning -> hold -> return_home_requested`) and requires: single-shot bridge `COMMAND_LONG(MAV_CMD_NAV_RETURN_TO_LAUNCH = 20)` (`count == 1`, fail-closed on both `0` and `>= 2`), `MavlinkAdapter.last_command_ack(command=20)` receiving `MAV_RESULT_ACCEPTED` (`result=0`, `target_system=1`, `target_component=190`) on serial1, component-1 RTL on both GCS and bridge `AutopilotState`, `suppress_non_guided` suppressing post-RTL velocity setpoints (`post_rtl_nonzero_setpoints == 0`, verified on both the live supervisor and an independent non-zero probe), autonomous return within `2.0 m` of home, descent to `<= 0.25 m`, `SIM Hit ground`, `Disarming motors`, persistent auto-disarm (`armed=False`, `custom_mode=6`, `system_status=3`) on both GCS and bridge `AutopilotState`, fresh `SYS_STATUS`, bounded startup framing errors (`<= 5`) with `0` post-fresh delta across arming/takeoff/follow/RTL/disarm, zero fence breaches, zero false supervisor kills, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, and zero surviving `arducopter`.

Final-hash evidence (2026-12-13, `sitl_bridge.py` SHA-256 `d37c2ae0dcdfb3d0ceda8ca75147ef04ef34351060ee6c10b6773023f277ad72`, `safety_supervisor.py` SHA-256 `591fc3a692323334bcad10b14f98e478dd69925c480d4882c7354b12d68465d8`, harness SHA-256 `d7e6883f46f9cc689913a393cc936129dad871d63fc10b5549d070a9fd568457`, setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`, same pinned `Copter-4.6.3` binary and `pymavlink==2.4.50`):

- Standalone `--scenario polygon` (2 consecutive passes):
  - `/tmp/fm-polygon-review1.json`: **82 of 82 checks true** (`69.46 s`, SHA-256 `6e39ad9adf298bf6b5681f670214549991de7a28ec7a9d6facd647da8f6ea62e`), upload ACK `0` (seqs `[0,1,2,3]`), peak `26.280 m`, return `2.786 m` (final rel `[-2.943, 23.309]`), adapter `FENCE_STATUS` (`breach_type=3`, `mitigation=1`, `134` frames), `SYS_STATUS` (`134` frames, `12.6 V`), `framing_errors_startup=3`, `framing_errors_delta=0`, `unknown_msgid=2374`, `non_fatal=[]`, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, returncode `0`, no orphan.
  - `/tmp/fm-polygon-review2.json`: **82 of 82 checks true** (`69.25 s`, SHA-256 `4fdcd7c20a9cb6282175b5b8952ee878aa588c4bcedb2cc2626b21e0c6ca8397`), upload ACK `0`, peak `26.272 m`, return `2.631 m` (final rel `[-2.964, 23.454]`), `FENCE_STATUS` (`133` frames), `SYS_STATUS` (`133` frames, `12.6 V`), `framing_errors_startup=3`, `framing_errors_delta=0`, `unknown_msgid=2363`.
- Standalone `--scenario dynamic_rtl` (2 consecutive passes):
  - `/tmp/fm-dynamic-rtl-review1.json`: **106 of 106 checks true** (`95.14 s`, SHA-256 `6dcf33321f8e0cb114cf5b81865e18cff9791c1a94443a4d3cbed3886eac84e7`), `4.375 m` follow, `max_abs_yaw_rate=0.259 rad/s`, `max_yaw_change=94.543°`, escalation `tracking -> dead_reckoning -> hold -> return_home_requested`, `COMMAND_LONG` out `1`, serial1 `COMMAND_ACK` (`command=20, result=0, target=1/190`) in `0.2495 s`, RTL in `0.0003 s`, `post_rtl_nonzero_setpoints=0`, `SIM Hit ground at 0.476963 m/s`, `Disarming motors`, auto-disarm in `19.7507 s` at `0.0 m` altitude and `0.080 m` from home, `SYS_STATUS` (`185` frames, `12.6 V`), `framing_errors_startup=3`, `framing_errors_delta=0`, `unknown_msgid=3264`, `non_fatal=[]`, zero transport/known-decode/outbound-decode failures, clean `SIGTERM`, returncode `0`, no orphan.
  - `/tmp/fm-dynamic-rtl-review2.json`: **106 of 106 checks true** (`95.13 s`, SHA-256 `ef1b230e25404501801dcbe4be572be08781fb83526d21f5e1a0b0ea8a06d471`), `4.378 m` follow, `max_abs_yaw_rate=0.2587 rad/s`, `max_yaw_change=94.583°`, `COMMAND_LONG` out `1`, `COMMAND_ACK` in `0.2501 s`, RTL in `0.2512 s`, `post_rtl_nonzero_setpoints=0`, `SIM Hit ground at 0.509173 m/s`, auto-disarm in `19.7508 s` at `-0.008 m` altitude and `0.077 m` from home, `SYS_STATUS` (`185` frames, `12.6 V`), `framing_errors_startup=3`, `framing_errors_delta=0`, `unknown_msgid=3262`.
- Full opt-in wrapper suite (`FOLLOW_ME_SITL=1`): **10 of 10 passed in 611.71 s** on the same final hashes:
  - `default` **90 of 90** (`/tmp/follow-me-sitl-9qtmwz1z/report.json`, `66.55 s`, SHA-256 `26565b9bca7dab6568af6b858c6081525714b15334d1af74debbccfa27323413`).
  - `fence` **71 of 71** (`/tmp/follow-me-sitl-1kn_f405/report.json`, `74.85 s`, SHA-256 `13de481c99a6845b492312607c1c4f49a62e84190ed8902a93b821815e52f135`).
  - `altitude` **71 of 71** (`/tmp/follow-me-sitl-b6isv5l_/report.json`, `74.91 s`, SHA-256 `35bacda5856d05bf44e747385fdbbf145beab306ec689bafdf1858867a228a73`).
  - `rc_loss` **74 of 74** (`/tmp/follow-me-sitl-ubaeq7_x/report.json`, `65.30 s`, SHA-256 `fef30721f50621b1742a53521e174578d44e55fa500b80f4ffcb5f4709e0d446`, response `1.0038 s`).
  - `gcs_loss` **71 of 71** (`/tmp/follow-me-sitl-mhgoyxku/report.json`, `68.05 s`, SHA-256 `28b0bffea2ae7cbc20450b55022183f62628331f7714b6c06519ca2e51736135`, response `1.7563 s`).
  - `combined` **104 of 104** (`/tmp/follow-me-sitl-ksywt0r_/report.json`, `91.24 s`, SHA-256 `f13a6c683fe6c8a31bd17abb67100aebfff28026266b2c68e431d4e6b88edd5e`, RTL `1.2553 s`, auto-disarm `20.5070 s`, `final_alt=-0.016 m`, `home_dist=0.013 m`).
  - `polygon` **82 of 82** (`/tmp/follow-me-sitl-jww9m43y/report.json`, `69.45 s`, SHA-256 `52224a474cab78cc9d506ceb0ad89539d87da629a7781a3b65421645e746099d`, peak `26.280 m`, return `2.728 m`, `FENCE_STATUS=134`, `SYS_STATUS=134`).
  - `dynamic_rtl` **106 of 106** (`/tmp/follow-me-sitl-xtuct8y5/report.json`, `95.14 s`, SHA-256 `f9159c267082f2af903394e3cdca4dd0d9c29385bd83fe5f089fad9a62653c96`, `follow=4.379 m`, `max_yaw_change=94.523°`, `COMMAND_ACK` `0.2500 s`, RTL `0.2505 s`, `SIM Hit ground at 0.483025 m/s`, auto-disarm `19.7513 s`, `final_alt=-0.011 m`, `home_dist=0.080 m`).
  - Both SIGTERM tests passed with zero surviving `arducopter` processes (`pgrep -a arducopter` empty).

### Measured pass (2026-12-11, agent-run)

This is **previous pre-fence historical evidence**, kept for the record. It used harness SHA-256 `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`, setup SHA-256 `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3` and the pinned assets above. The gate run is `/tmp/follow-me-sitl-final7/report.json`: 90 of 90 checks true in a 68.3 s report span (`started_at` 16:13:03.055219Z, `finished_at` 16:14:11.344380Z; 69.5 s external process time), `non_fatal=[]`, a clean `SIGTERM`, returncode 0, `sigkill_used=false`, and no spawned arducopter process left. It measured 251 synthetic altitudes, zero known-frame and zero outbound decode failures, and adapter decode errors 1,603 / 106 (unsupported message IDs and short non-frame startup fragments are counted there, so they are not a health signal). The measured hover was 4.997 m over a 0.052 m range; 1.952 m along track at mask `0x05C7` with `vx` 0.5206 m/s, `vy` 0 and `yaw_rate` 0; radius clamp forward 0.5; the temporary altitude ceiling was recorded at full precision as 4.7177 m against a sampled 4.968 m with climb 0; kill velocity 0.489 m/s, first zero 0.1031 s after the RC kill request and 0.290 m drift in 1 s; first stale zero at 2.0073 s, fresh 1.0052 s after `SIGCONT`, 1.915 m recovery motion in 2 s and 236 recovered position frames; 1,039 adapter-A and 145 adapter-B frames, zero transport errors, one injected older frame dropped, one duplicate counted and one spoofed sender rejected.

- Earlier pair: `/tmp/follow-me-sitl-final3/report.json` and `/tmp/follow-me-sitl-final4/report.json`, 90 of 90 checks true each in 66.5 s and 66.6 s respectively, with 245 synthetic altitudes on both. Both predate that harness hash and the ceiling-margin fix below. Measured on the first run: zero known-frame and zero outbound decode failures; EKF ready about 41 s; measured hover 4.996 m over a 0.059 m range on both; 1.937 m along track (1.971 m) with mask `0x05C7`, `vx` 0.5205 m/s, `vy` 0 and `yaw_rate` 0; radius clamp forward 0.5 and altitude clamp climb 0; kill velocity 0.488 m/s (0.490 m/s), first zero 0.1013 s after the kill request (0.1518 s) and 0.340 m drift in 1 s (0.325 m); first stale zero at 2.0028 s (2.0031 s); fresh again 1.0018 s after `SIGCONT` (1.0021 s); 1.781 m and 1.768 m recovery motion in 2 s; 1,033 adapter-A and 124 adapter-B frames (1,035 / 121); `non_fatal` serialized as `[]` and both poller-error checks true; one injected older frame dropped, one duplicate counted and one spoofed sender rejected; zero transport errors; clean `SIGTERM` with no spawned arducopter process left. Adapter decode errors (1,594 / 90; 1,596 / 88) are nonzero for the same reason.
- Earlier pair: before the last harness-only robustness edits, `/tmp/follow-me-sitl-audit1/report.json` and `/tmp/follow-me-sitl-audit2/report.json` also passed 90 of 90 with the same pinned assets. The corrected first-run first zero there is 0.1011 s (0.1012 s was that run's RC report time; reproduction 0.1013 s). Those reports also predate that harness hash; only harness robustness and margin paths differ.
- Environment: Linux 5.15 WSL2, Python 3.12.16 in `/tmp/sitl-venv`, `pymavlink` 2.4.50, `--speedup 1`.

The pre-margin harness produced `/tmp/follow-me-sitl-final5/report.json`, which exposed a harness race rather than a supervisor bug: the live altitude ceiling was pinned exactly to the sampled altitude, so a hover jitter drop of less than 0.06 m produced a tiny nonzero proportional climb. The harness now sets the temporary ceiling 0.25 m below the sampled live altitude and records the full-precision ceiling; final6 then passed on the previous harness hash `8c7a609e2245607477862425fcbd103b080820f9d46199807bfe51208699d969` and, after a docstring-only harness edit, final7 passed on that then-current hash `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a` on the byte-identical code. The full wrapper and the external-`SIGTERM` test were then rerun on that hash: the wrapper passed 3 of 3 in 72.63 s (79.7 s overall) with a 90 of 90 gate report (`/tmp/follow-me-sitl-jo0lix1s/report.json`), a 12 of 12 cleanup report (`/tmp/follow-me-sitl-3kxxqdf5/report.json`) and the early-report test writing a `SIGTERM` report; the external-`SIGTERM` test passed 8 of 8 repetitions. Every cleanup report recorded `sitl_terminated` and `no_spawned_sitl_remains` true, `sitl_returncode -15` (0 for the wrapper gate), `sigterm_clean` true, `sigkill_used` false, empty post-run PID lists and no surviving arducopter process.

### What the harness does and does not prove

It proves the bridge, adapter, supervisor and council can complete scripted, synthetic SITL flights on this exact binary and host — in-air phases (`default`/`fence`/`altitude`/`polygon`/`rc_loss`/`gcs_loss`, where SITL is terminated armed), a unified combined-safety flight through autonomous low-battery RTL descent, touchdown, and auto-disarm (`--scenario combined`), and a windy/turning `follow_filtered` flight escalating a complete sensor dropout through bridge `COMMAND_LONG(RTL)` / serial1 `COMMAND_ACK`, non-GUIDED setpoint suppression, touchdown, and auto-disarm (`--scenario dynamic_rtl`), including true `ATTITUDE` nose yaw, read-only `HEARTBEAT`/`FENCE_STATUS`/`SYS_STATUS`/`COMMAND_ACK` telemetry, `UnknownMessageError` vs `FrameError` separation, mode/arm/takeoff, uploaded inclusion polygon fence, RC kill echo, supervisor clamps, injected sequence/source edges, adapter staleness and recovery, autopilot-owned fence and RC/GCS/battery failsafe responses, checked arming rejection and recovery, and clean process close. It does not prove PX4, other ArduPilot versions or tags, hardware, radio timing, packet loss, real aerodynamics or real wind gusts, exclusion/multi-polygon fences, flight safety, or that a human has reviewed the flight.

## Safety gate

`docs/safety.md` gate 1 (simulation) is met only for this pinned, synthetic ArduPilot Copter SITL binary. Gate 2 (autopilot-enforced fence/geofence) is met only for the pinned synthetic circle, altitude, and 4-vertex inclusion polygon fence scenarios (and verified active concurrently without false breach in `--scenario combined` and `--scenario dynamic_rtl`); the default gate still sets `FENCE_ENABLE 0`, so its geofence clips are the software supervisor's. Gate 3 (kill path) now has software-only SITL evidence for the injected RC kill, autopilot RC-loss and GCS-loss failsafes, concurrent checked arming + low-battery RTL landing/auto-disarm, and sensor-dropout mission-RTL escalation with non-GUIDED setpoint suppression (while manual kill always outranks mission RTL). A real receiver, a bench kill, hardware-in-the-loop and human review are still missing, so gate 3 is only **partly** met from the software side. The safety gate is **not fully closed**, and none of this is hardware or flight evidence.

## Explicit non-claims

- Repeated pinned ArduPilot Copter SITL harness passes across eight scenarios (default, circle/altitude/polygon fences, RC/GCS failsafes, combined safety, and dynamic wind/mission-RTL), not a PX4 driver and not hardware.
- The fence scenarios prove one configured circle/RTL response, one altitude-cap/RTL response, and one uploaded 4-vertex inclusion-polygon/RTL response on one binary; they do not prove exclusion polygons, multi-polygon fences, other fence actions, hardware fence behavior, or a real flight.
- The failsafe, combined, and dynamic-RTL scenarios prove SITL's `SIM_RC_FAIL`, paused system-255 GCS heartbeat, `SIM_BATT_VOLTAGE`, `SIM_WIND_SPD`/`SIM_WIND_TURB`, and voluntary `COMMAND_LONG(RTL)` mechanisms with `ARMING_CHECK 1` and RTL on one binary. They do not prove a real receiver loss, a real radio link, a real battery sag curve, real wind aerodynamics, a bench kill, other failsafe actions, `FS_OPTIONS`, or recovery to the original mode.
- No MAVLink signing, so signed frames are rejected as incompatible.
- Mode switching, arming, takeoff, parameter reads, fence mission upload, and stream rates exist only in the external harness, not in the bridge (`MavlinkAdapter.request_return_to_launch()` is the bridge's sole opt-in command primitive, sending `COMMAND_LONG` `MAV_CMD_NAV_RETURN_TO_LAUNCH` only when explicitly invoked or enabled via `SafetySupervisor(escalate_return_home=True)`).
- No hardware, radio, timing, packet-loss, aerodynamic, or real-autopilot validation.
- No claim that the drone is safe, autonomous, or ready to fly. Human review is still required before any flight.

## Geofence prediction scale

`step_adapter` reads `hover_speed_mps`, `climb_speed_mps`, and `yaw_rate_dps` from the adapter and predicts with a real elapsed step (the adapter clock or an explicit `dt`). Clipping therefore uses the same m/s conversion that `send()` transmits, instead of a separate default and no time step. The first step establishes the clock baseline; fakes without limits or a clock keep the old fixed-lookahead path.

## Next steps

1. Re-run the live gate on PX4 and on a second ArduPilot version or tag.
2. Add signing, deeper sequence-loss statistics, and broader dialect coverage later.
3. Re-check the sender contract against real autopilot output, which may emit constant or restarted sequences during startup.
4. After bench hardware, repeat arming, takeoff, the RC kill and both failsafe paths with a real receiver and a bench kill, then get the human flight review.

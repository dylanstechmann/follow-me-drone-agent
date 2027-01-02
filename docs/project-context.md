# Project context for AI agents

Read [AGENTS.md](../AGENTS.md) first for the rules, then this page. It is written for any coding agent (Claude Code, Codex, Grok, Cline or another) that picks up this repo with no memory of earlier sessions. It tells you what the project is, what exists, what is only a plan, what the owner wants, and what to avoid.

Facts here are a snapshot dated 2027-01-02; price findings retain their own cutoff (2026-10-27). Where a number comes from a generated table, the table is the source of truth, not this page.

## 1. What this is

A personal hobby and learning project: a drone that follows the owner while pennyboarding and records footage. It is developed with AI coding assistants. The public repo is `dylanstechmann/follow-me-drone-agent`.

The repo holds five things today:

1. **Tested Python logic** ("the council") that combines several imperfect position sources into one estimate of where the rider is, and turns it into follow commands. It runs on recorded or synthetic data only.
2. **A data-driven cost and supply model** that prices building the drone in different ways, from retail parts to parts the owner designs and has made closer to the maker.
3. **A public group-order plan** for the owner's IEEE club.
4. **Documents**: plans, findings, decisions and this record.
5. **A website** at https://dylanstechmann.github.io/follow-me-drone-agent/, built from the repo's data and published by GitHub Actions: a replay viewer that also simulates a visitor's GPX recording in the browser (opt-in, default-off, synthetic-only options: filtered follow, a simulated camera with permissive detector profile selection including crop-enabled `YOLOX-Tiny INT8` and a gate, BLE/ToF range checks; D38, D57–D58) and displays the read-only offline 3D wind, altitude-hold, and `±30 m` surveyed-corridor Monte Carlo study (`#colab-wind-section`, `data/colab-benchmarks.json`; D58), a camera page with a person detector and a read-only offline permissive-licence detector comparison table + static QDQ follow-up footnote (`data/colab-benchmarks.json`; D57–D58), an interactive synthetic 3D scenario sandbox, a zero-upload offline safety-audit & black-box inspector (`audit.html`; D46, D50–D52, D54–D55, with filtered local JSON/formula-neutralized CSV triage export and keyboard-focusable SVG decision markers), a cost explorer (covered by dedicated offline headless Chromium E2E `tests/browser/costs-explorer.cjs`, completing 6/6 interactive page coverage; D57), and the printable parts in 3D, with WCAG 2.1 AA link/button contrast, skip links, monotonic headings, `prefers-reduced-motion` support, `role="tooltip"` hygiene, 11 static `.table-wrap` accessible regions, and live-region hygiene across all seven pages ([website.md](website.md)).

Nothing has flown. No hardware has been built or tested. No supplier has been contacted. Nothing has been ordered. Four printable parts exist as OpenSCAD models, rendered by an agent but never printed or tested. No PCB or firmware file exists. No tentacle, gripper, or waterproof hardware exists; those appear only in the synthetic scenario.

The wider direction, set by the owner on 2026-10-24, is in [vision.md](vision.md): curiosity about building many drones and the software that may power them, with the owner getting each part themselves, somewhat, instead of using off-the-shelf components.

## 2. What the owner wants

- **Hobby and learning framing.** Keep AI assistance visible in public text. No employment, resume or solo-authorship framing.
- **No asking for money.** The owner does not like asking for money. Do not draft funding, sponsorship, grant or donation requests unless asked. Mentions of possible funding in older docs are optional. Group orders are cost-sharing.
- **Own the pipeline.** Own the capability, not every process: hold the design files, be able to make a part or get it from two sources, and be able to swap a supplier quickly. Get closer to the factory, fab and lab where it pays.
- **Honesty.** Report outcomes faithfully. Say what is a guess. Date every price. Correct mistakes in the open ([decisions.md](decisions.md)).
- **Plan, do, record.** Write each plan in [progress.md](progress.md) before the work, commit and push each iteration, and keep going until the owner says stop.
- **Documents for other agents.** What was discussed lives in this repo.

## 3. Who knows what

| Fact | Source | Verified? |
|---|---|---|
| The working budget is $100 for the bench and pipeline work. | Owner | Owner's figure |
| FAU's engineering building and the IEEE club have 3D printers. | Owner | Not checked |
| The IEEE club can run group orders. | Owner | Not confirmed with the club's officers |
| The owner bought a used Pixel 8a for $250, as an example of a cheap used phone. | Owner | Owner's figure |
| The owner does not like asking for money. | Owner | Stated preference |
| FAU's architecture FabLab has laser cutters, 3D printers and a CNC. | A web search | Not visited |
| The owner can work with a drone club. | Owner (2026-10-26) | Not confirmed. A web search found no university-level FAU drone club, only the K-12 club at FAU's lab schools. |
| FAU prohibits recreational drone use on university property. Other flights need approval through FAU Risk Management. | FAU's environmental health and safety drone page, found by web search | The page is undated. Not confirmed with FAU. |
| FAU's Boca Raton campus borders Boca Raton Airport, which has Class D airspace with LAANC available. | Web search and the airport's site | Check the FAA's B4UFLY app before any flight. |
| Web prices, lead times, licence summaries and duty claims | Web search snippets and fetched pages | Mostly not verified with sellers. 47 of 51 sourced prices were seen within 12 months of the 2026-10-27 cutoff, most of them on that day. |

## 4. How the code fits together

```
sources -> readings -> attention -> fusion -> mode -> controller -> (MAVLink bridge; opt-in pinned SITL harness)
```

1. **Sense.** Each source gives a position estimate for the rider in the drone's body frame (meters, +x forward, +y left) with a variance: the camera, the phone's GNSS, the tag's GNSS.
2. **Attention.** Weather, link quality, GNSS fix quality and known places change each source's weight.
3. **Fuse.** Outliers are rejected against a reliability-weighted median, and the rest are combined by inverse variance.
4. **Mode.** A state machine falls back from tracking to degraded, dead reckoning, hold, and a return-home request, and scales the commands. Losses are timed in seconds from each tick's timestamp: dead reckoning up to 5 s, hold up to 50 s.
5. **Control.** The follow controller turns the estimate into normalized yaw, forward and climb commands.
6. **Adapter.** Commands do go to an autopilot in the opt-in harness. A pure-stdlib MAVLink 2 byte layer and adapter exist (split across the acyclic four-module stack `sitl_wire.py` -> `sitl_telemetry.py` & `sitl_transports.py` -> `sitl_bridge.py` facade/adapter, thirty-nine-message subset — thirty-six `common` plus three `ardupilotmega`-dialect messages `AHRS` 163, `EKF_STATUS_REPORT` 193, and `ESC_TELEMETRY_1_TO_4` 11030 — with `ATTITUDE_QUATERNION`, `SCALED_IMU`, `SCALED_IMU2` + pure `imu_disagreement_g()`, `SCALED_PRESSURE`, `SCALED_PRESSURE2` + pure `baro_discrepancy_hpa()`, `ESC_TELEMETRY_1_TO_4` (`EscTelemetry1To4` + `rpm_imbalance_pct()`), `MISSION_CURRENT`, `ATTITUDE_TARGET`, `POSITION_TARGET_LOCAL_NED`, pure-stdlib 3D geodesic quaternion `attitude_tracking_error_deg()`, `AHRS`, `RcChannels`, `SYSTEM_TIME`, `SERVO_OUTPUT_RAW`, `NAV_CONTROLLER_OUTPUT`, `AUTOPILOT_VERSION`, `ATTITUDE` nose yaw & full `AttitudeState`, `AltitudeSnapshot` via `altitude_snapshot()`, read-only `HEARTBEAT`/`SYS_STATUS` + `sensor_healthy()` & `CORE_SENSOR_HEALTH_MASK`/`PARAM_VALUE` bounded cache/`VFR_HUD`/`POWER_STATUS`/`BATTERY_STATUS` per-`battery_id`/`EKF_STATUS_REPORT`/`VIBRATION`/`GPS_RAW_INT`/`GLOBAL_POSITION_INT` + fail-closed `drone_pose()`/`DISTANCE_SENSOR` + `downward_range_m()`/`forward_obstacle_m()`/`HOME_POSITION`/`FENCE_STATUS`/`COMMAND_ACK` + `PendingCommand` correlation/`EXTENDED_SYS_STATE`/`STATUSTEXT` + UTF-8 boundary-safe multi-chunk `ReassembledStatusText` telemetry, opt-in MAVLink 2 SHA-256-48 signing & disarmed key rotation via `SETUP_SIGNING` with MAC-before-timestamp anti-DoS replay protection, `UnknownMessageError` metadata vs `FrameError` vs `SignatureError` separation, legacy and authenticated wire-level sequence-gap/restart stats, deterministic test/SITL `LinkImpairmentTransport`, unified MAVLink v1/v2 `iter_wire_packets()`, black-box wire recorder & deterministic offline replay (`RecordingTransport`, `ReplayTransport`, `CaptureEnvelope` / `loads_capture_envelope()`, `follow-me-mavlink-capture/1` with privacy stripping), and opt-in `request_param_read()`/`request_return_to_launch()`/`request_land()`/`request_mode()`/`request_message_interval()`/`request_message()`/`send_obstacle_distance()`), and an opt-in harness has completed repeated scripted passes across two pinned ArduPilot SITL release lines (`Copter-4.6.3` default and `Copter-4.5.7`) and twenty-one scenarios: default bridge/kill/staleness, autopilot circle/altitude/inclusion-polygon/inclusion+exclusion-polygon fence/RTL, RC-loss and GCS-loss failsafe/RTL, unified combined-safety (circle+altitude fences, RC/GCS failsafes, low-battery RTL, descent, touchdown, auto-disarm), dynamic wind/turning `follow_filtered` with sensor-dropout mission-RTL escalation, MAVLink 2 SHA-256-48 signed multi-sensor (`phone_gnss` + `tag_gnss` + BLE/ToF consistency + close-approach camera gate) follow with signed RTL, GNSS-loss EKF LAND (`GPS_RAW_INT`/`GLOBAL_POSITION_INT` -> `drone_pose()` -> `companion_estimate()` + `places`, `EXTENDED_SYS_STATE`, early `gps_no_3d_fix` clamp ahead of EKF LAND, `LOCAL_POSITION_NED` stale fail-closed layer, touchdown & auto-disarm), signed RF link-impairment/blackout + `BRAKE -> GUIDED` fence recovery + two-tier battery `LOW -> RTL` / `CRT -> LAND`, proximity virtual-wall avoidance (`PRX1_TYPE 2`, `AVOID_ENABLE 2`, `OBSTACLE_DISTANCE`) + downward rangefinder AGL (`DISTANCE_SENSOR`) + `HOME_POSITION` + `FENCE_ACTION 0` Report-Only fence suppression, disarmed key rotation (`key_a -> key_b`) + camera/weather/bystander outlier rejection + active `SafetySupervisor(escalate_on_gps_loss=True)` single-shot signed `LAND` ahead of EKF failsafe + live manual RC-kill priority over active LAND escalation, reliable ACK-/mode-confirmed bounded escalation retries under dropped outbound `COMMAND_LONG(RTL)` and dropped inbound `COMMAND_ACK(LAND)` with clean wire-level sequence-gap baseline (`wire_seq_gap_events == 0`) and signed UTF-8 multi-chunk `STATUSTEXT` reassembly, health telemetry (`BATTERY_STATUS`, `EKF_STATUS_REPORT`, `VIBRATION`) with opt-in `SafetySupervisor` battery/vibration clamping and active EKF `LAND` escalation (`--scenario health_gates`), 25-message serial1 parameter audit (`PARAM_REQUEST_READ`/`PARAM_VALUE`), `VFR_HUD`/`POWER_STATUS` telemetry, opt-in GNSS/board-voltage supervisor gates, local-only decision audit trail, and black-box wire capture + deterministic offline replay parity (`--scenario param_audit_replay`), 29-message `AUTOPILOT_VERSION`/`NAV_CONTROLLER_OUTPUT`/`SYSTEM_TIME`/`SERVO_OUTPUT_RAW` telemetry with live `FLTMODE_CH 5` pilot RC flight-mode takeover (`GUIDED -> LOITER -> GUIDED`), partial motor saturation gating (`SIM_ENGINE_FAIL 0` + `SIM_ENGINE_MUL`), recovery, RTL auto-disarm, and `loads_capture_envelope()`/`ReplayTransport` exact audit parity (`--scenario pilot_takeover_actuator`), 34-message `SCALED_IMU`/`SCALED_PRESSURE`/`MISSION_CURRENT`/`ATTITUDE_TARGET`/`AHRS`/`RcChannels` telemetry with live pilot RC1 roll-stick override clamping in `GUIDED` (`1750 us` -> `1500 us`), `SIM_BARO_GLITCH 25` pressure drop + `SIM_BARO_DISABLE 1` `ABSOLUTE_PRESSURE` fault with redundant `baro[1]` recovery and `sensor_unhealthy` clamping, RTL auto-disarm, and stripped-capture `ReplayTransport` exact audit parity (`--scenario sensor_health_stick_override`), 35-message `POSITION_TARGET_LOCAL_NED` closed-loop `GUIDED` velocity echo-back with live downdraft (`SIM_WIND_T=1`, `SIM_WIND_DIR_Z=-90`) collective-thrust saturation gating & recovery, step wind-gust 3D geodesic quaternion attitude-tracking error gating, controlled `SIM_ACC1_RND` + `SIM_VIB_FREQ_Z` IMU specific-force gating & recovery, RTL auto-disarm, and stripped-capture `ReplayTransport` exact audit parity (`--scenario wind_authority_attitude_gate`), and 39-message `ATTITUDE_QUATERNION`/`SCALED_IMU2`/`SCALED_PRESSURE2`/`ESC_TELEMETRY_1_TO_4` quaternion agreement, `SIM_ACC2_BIAS_Z=4.0` dual-IMU disagreement gating & recovery, `SIM_BAR2_GLITCH=25.0` dual-barometer discrepancy gating & recovery, `SIM_ENGINE_FAIL 0` + `SIM_ENGINE_MUL 0.50` 4-channel ESC RPM imbalance gating & recovery, RTL auto-disarm, and stripped-capture `ReplayTransport` exact audit parity (`--scenario redundancy_esc_gate`) with arming checks enabled, implemented as an acyclic modular package under `tools/sitl_harness/` behind the thin `tools/sitl_bridge_live_harness.py` shim with universal `--capture-out` and `--capture-strip-global` black-box capture across all twenty-one scenarios (Decisions D47–D51; `--audit-out` is scoped to `param_audit_replay`, `pilot_takeover_actuator`, `sensor_health_stick_override`, `wind_authority_attitude_gate`, and `redundancy_esc_gate`). The safety gate has synthetic SITL evidence for gates 1 and 2 and software-only partial evidence for gate 3; the autopilot failsafes, pilot RC takeover, stick override, motor degradation, baro fault, wind/IMU disturbance, signing, proximity/rangefinder, synthetic RF impairment, and checked arming are SITL-only, and no hardware key provisioning, real lidar/rangefinder/RF/GPS/IMU/baro/ESC/motor hardware, real receiver, or bench kill exists. No PX4 run, hardware connection, or flight has happened.

The independent `scenario.py` path is `preset/sandbox config -> deterministic z-up retrieval or synthetic follow -> frames/events/summary -> prebuilt JSON or same-origin Pyodide worker -> 3D/SVG viewer`. It does not call the council or alter the old 2D follow behavior, and it is not PX4/ArduPilot SITL.

| Module in `src/follow_me/` | Role | Tests |
|---|---|---|
| `controller.py` | Follow controller: a person's box to yaw, forward and climb commands, plus the rider's speed fed forward when it is known, with strict finite/non-bool validation, fail-closed `_clamp()`, and zero-deadband fade handling. | `test_controller.py` |
| `fusion.py` | The estimate and reading types (with finite/positive variance and non-negative reliability/age validation), the weighted-median gate, inverse-variance fusion. | `test_fusion.py` |
| `sources.py` | Camera box to body-frame estimate, and the inverse (with finite/range/FOV validation and explicit positive-range guard). | `test_fusion.py` |
| `companion.py` | Rider GNSS fix from the phone or tag to a body-frame estimate, validating coordinates, positive accuracy, finite timestamps, and rejecting stale fixes. | `test_companion.py` |
| `range_only.py` | Iteration 15 range-only consistency source: BLE RSSI log-distance path-loss model (`companion_ble`) and short-range ToF (`tof`) cross-check that inflates fused variance when range diverges without pulling 2D bearing. Offline model only; hardware unmeasured. | `test_range_only.py` |
| `context.py` | Attention weights (validating `WeatherReport`, finite non-bool qualities/overrides/weights, and fail-closed clamping). Weather provider (Open-Meteo, with injected fetch) and a TTL cache. | `test_context.py` |
| `geo.py`, `places.py` | Geodesy helpers (with finite validation and clamped haversine domain). Place profiles, strict JSON loading, and approach detection. | `test_places.py` |
| `mode.py` | The mode machine (with finite non-bool thresholds and pre-mutation timestamp validation). | `test_mode.py` |
| `council.py`, `replay.py` | One tick end to end (with strict `Council` parameter validation, opt-in range-only consistency, opt-in Kalman-filtered tracking, and opt-in close-approach camera gate). The replay tool reads JSON logs (including optional per-tick `pose`) with strict finite/schema error handling, accepts full opt-in `Council` CLI options, and writes a trace of each tick (`--json`, `allow_nan=False`) or an offline estimate-loss report (`--outages`, `outage_report(log, council=None)`). | `test_pipeline.py`, `test_replay.py`, `test_range_only.py` |
| `motion.py` | The rider's velocity over the ground: a constant-velocity Kalman filter in a local frame (with finite `Pose`/`Motion`/tracker validation and non-negative variance clamping), from the fused estimates and the drone's pose, plus read-only `predicted_estimate()` projection back to body frame. | `test_motion.py` |
| `sim.py` | A kinematic follow simulation: a point drone that turns and moves as the council commands, after a rider who moves, with immutable Apache-2.0 / BSD-3-Clause `DetectorProfile` / `DETECTOR_PROFILES` (`yolox_nano`, `yolox_tiny`, `yolox_tiny_int8` with `crop_recall` unlocked in D58, `yolox_s`, `ssdlite320`) and `Camera.for_profile()` (Decisions D57–D58), opt-in BLE/ToF range sensors, and opt-in synthetic bystander false-positive camera injection. Not a flight simulator, and not the SITL gate. | `test_sim.py`, `test_range_only.py`, `test_motion.py`, `test_colab_benchmarks.py` |
| `safety_geometry.py` | Pure-stdlib geometry and envelope leaf for `safety_supervisor` (kept outside `website.py` `PY_MODULES = 16`; zero `follow_me.*` or `sys` imports; explicit `6`-symbol `__all__`): `SafetyEnvelope` (circular radius, simple inclusion polygon, exclusion polygons, altitude bounds, strict 2-tuple `home_en`), guaranteed-simple convex surveyed-route corridor builders `corridor_polygon_en()` and `corridor_envelope()` (Decision D58), `DEFAULT_LOOKAHEAD_M`, `_EDGE_TOL`, `_EPS`, finite/positive validators, overflow-hardened ray-split `point_in_polygon`/`segment_in_polygon`/`segment_outside_polygon`, and shared horizontal/altitude/default-envelope clamping core reused by both `SafetySupervisor` and `safety_wind._DefaultWindSupervisor`. | `test_safety_supervisor.py` |
| `safety_audit.py` | Pure-stdlib audit records and schema validator for `safety_supervisor` (kept outside `website.py` `PY_MODULES = 16`; imports only stdlib, `controller.Command`, and `safety_geometry`; zero `sitl_*` or `sys` imports; explicit `7`-symbol `__all__`): `SYNTHETIC_PRE_SITL`, `FLIGHT_READY`, `SAFETY_AUDIT_SCHEMA` (`follow-me-safety-audit/1`), `DEFAULT_MAX_DECISION_LOG`, `SafeCommand`, `SafetyDecisionRecord`, and iterative-depth geo-free `validate_safety_audit()`. | `test_safety_supervisor.py` |
| `safety_wind.py` | Pure-stdlib 3D climb + constant/gust wind kinematic verification harness (kept outside `website.py` `PY_MODULES = 16`; imports only stdlib, core `companion`/`context`/`controller`/`council`/`fusion`/`motion`/`sim`, `safety_geometry`, and `safety_audit`; zero `sitl_*`, `safety_supervisor`, or `sys` imports; explicit `5`-symbol `__all__`): `WindProfile`, `Limits3D`, finite-validated `DroneState3D`, `Sim3DTick`, `_DefaultWindSupervisor` (sharing `safety_geometry`'s clamping core with `SafetySupervisor`), and `simulate_3d_wind()` with opt-in metric baro/AGL altitude-hold (`altitude_hold_gain_per_m`; Decision D57). | `test_safety_supervisor.py`, `test_colab_benchmarks.py` |
| `safety_supervisor.py` | Standalone synthetic safety supervisor, `AutopilotAdapter` `Protocol` lifecycle contract, and class-bound shutdown-safe `_SafetySupervisorFacadeModule(types.ModuleType)` facade over the strictly acyclic `safety_geometry -> (safety_audit, safety_wind) -> safety_supervisor` stack (Decisions D55, D58; kept outside `website.py` `PY_MODULES = 16`; explicit `20`-symbol `__all__` including re-exported `corridor_polygon_en`/`corridor_envelope`; imports `sitl_wire` and `sitl_telemetry` directly with zero `sitl_bridge` or `sitl_transports` imports; mechanically decomposed `filter()` and `step_adapter()` gate-family helpers preserving bit-for-bit reason ordering and clamp precedence): geofence radius/inclusion-polygon/exclusion-polygon + altitude bounds + latching manual-kill filter (stale and RC reasons kept apart, adapter-limit/dt prediction and signature-safe `now` forwarding in `step_adapter`), opt-in single-shot or ACK-/mode-confirmed bounded-retry mission-RTL/LAND escalation (`escalate_return_home`, `escalate_action="rtl"|"land"`, `escalation_retry_interval_s`, `escalation_max_attempts`, `rtl_custom_mode`, `land_custom_mode`, incrementing `confirmation=0..N-1`, `MAV_RESULT_IN_PROGRESS` deferral, stale-ACK isolation, clean `RTL -> LAND` preemption), opt-in GPS 3D-fix health gate, GNSS quality gates (`min_gps_satellites`, `max_gps_hdop`, `max_gps_h_acc_m`), and GPS-loss LAND escalation (`require_gps_3d_fix`, `escalate_on_gps_loss`, outranking RTL), opt-in board-voltage gate (`min_board_voltage_v`), opt-in EKF health/variance gates and EKF-unhealthy LAND escalation (`require_ekf_healthy`, `max_ekf_variance`, `escalate_on_ekf_unhealthy`, outranking RTL), opt-in battery voltage/status/remaining gates (`min_battery_voltage_v`, `require_battery_ok`, `min_battery_remaining_pct`), opt-in vibration envelope (`max_vibration_mps2`), opt-in actuator/servo saturation gate (`max_servo_saturation_us`, `max_saturated_motors`, `servo_motor_channels`), opt-in firmware capability mask gate (`require_firmware_capabilities`), opt-in monotonic boot-clock rollback gate (`max_system_time_rollback_ms`), opt-in `SYS_STATUS` sensor-health bitmask gate (`require_sensor_health_mask`), opt-in pilot-stick override clamp (`pilot_stick_deadband_us`, `pilot_stick_channels=(1,2,4)`, `pilot_stick_trim_us=1500`), opt-in AHRS error envelope (`max_ahrs_error_rp`), opt-in control-authority and IMU gates (`max_attitude_target_thrust`, `max_attitude_tracking_error_deg`, `max_imu_accel_g`), opt-in dual-IMU disagreement (`max_imu_disagreement_g`), dual-barometer discrepancy (`max_baro_discrepancy_hpa`), and 4-channel ESC propulsion gates (`max_esc_rpm`, `max_esc_rpm_imbalance_pct`, `max_esc_temp_c`), opt-in Report-Only autopilot fence-breach suppression (`suppress_on_fence_breach`), opt-in forward obstacle braking (`min_obstacle_distance_m`), opt-in downward rangefinder clearance floor (`min_ground_clearance_m`), opt-in attitude tilt envelope (`max_tilt_deg`), non-GUIDED setpoint suppression (`suppress_non_guided`, all default off; manual kill always outranks all escalations, retries, and health gates), and opt-in local-only bounded decision audit trail (`record_decisions`, `max_decision_log`, `SafetyDecisionRecord`, `decision_log()`, `clear_decision_log()`, `audit_summary()`, and re-exported `validate_safety_audit()` using `follow-me-safety-audit/1` with zero `lat`/`lon`), plus re-exported 3D climb + constant/gust wind kinematic harness. Exercised in the pinned SITL harness; still pre-flight, never flight-ready, and not PX4. | `test_safety_supervisor.py` |
| `sitl_wire.py` | Pure-stdlib MAVLink 2 wire leaf (kept outside `website.py` `PY_MODULES = 16`; zero `follow_me.*` or `sys` imports; explicit `223`-symbol `__all__`): framing/protocol constants, wire exceptions (`MavlinkError`, `FrameError`, `SignatureError`, `UnknownMessageError`), `_MessageDef` & 39-message `_MESSAGES` table (`MESSAGE_NAMES`, `CRC_EXTRA`, `MESSAGE_LENGTHS`), `mavlink_crc`, primitive validators (`_check_int`, `_finite_positive`, `_error_text`), `signing_timestamp_now` & opt-in SHA-256-48 `MavlinkSigning`, `encode_message`, `MavlinkFrame`, `decode_frame`, unified MAVLink v1/v2 `WirePacket` / `iter_wire_packets()`, malformed-tail-scanning `_datagram_has_global_position`, public wire strip-safe allowlists (`STRIP_SAFE_MSGIDS`, `SAFE_COMMAND_LONG_IDS`, `is_safe_command_long_payload()` plus `_`-prefixed aliases), and all 38 message-specific `encode_*` helpers. | `test_sitl_bridge.py`, `test_sitl_harness.py`, opt-in `test_sitl_bridge_live.py` |
| `sitl_telemetry.py` | Pure-stdlib MAVLink telemetry models and math helpers (kept outside `website.py` `PY_MODULES = 16`; imports only Python stdlib and `follow_me.sitl_wire`; zero `follow_me.companion`, `follow_me.motion`, `sitl_transports`, `sitl_bridge`, or `sys` imports; explicit `37`-symbol `__all__`): all 33 frozen telemetry snapshot dataclasses (`AttitudeState`..`AltitudeSnapshot`) and 4 pure math/sensor helpers (`euler_to_quaternion`, `attitude_tracking_error_deg`, `imu_disagreement_g`, `baro_discrepancy_hpa`, plus `_normalize_heading_deg`). | `test_sitl_bridge.py`, `test_sitl_harness.py`, opt-in `test_sitl_bridge_live.py` |
| `sitl_transports.py` | Pure-stdlib MAVLink transports and black-box JSON capture/replay layer (kept outside `website.py` `PY_MODULES = 16`; imports only stdlib incl. `json` and `sitl_wire`; zero `sitl_telemetry`/`sitl_bridge`/`sys` imports; explicit `17`-symbol `__all__`): `LOCAL_HOST`, `SYNTHETIC_ALTITUDE_COMPID`, `SYNTHETIC_ALTITUDE_INTERVAL_S`, `CAPTURE_SCHEMA`, `DEFAULT_MAX_CAPTURED_FRAMES`, `_UNSET` sentinel, `_resolve_poll_mode`, `MavlinkTransport`, loopback-validated `UdpTransport` with pinned-peer source trust and `sendto` error accounting, `AltitudeRefreshTransport` (header-only `known_decode_error_samples`), `LinkImpairmentTransport`, `CapturedFrame`, `CaptureEnvelope`, `RecordingTransport`, fail-closed privacy-stripping `export_capture_dict` / `dumps_capture_json`, single-parse `loads_capture_envelope()` / `loads_capture_json()`, and `ReplayTransport`. | `test_sitl_bridge.py`, `test_sitl_harness.py`, opt-in `test_sitl_bridge_live.py` |
| `sitl_bridge.py` | Pure-stdlib MAVLink 2 `MavlinkAdapter`, adapter defaults (`DEFAULT_HOVER_SPEED_MPS`, `DEFAULT_CLIMB_SPEED_MPS`, `DEFAULT_YAW_RATE_DPS`, `DEFAULT_STALE_AFTER_S`, `KILL_THRESHOLD_US`, `MIN_HEADING_SPEED_MPS`), `StaleStateError`, and `_SitlBridgeFacadeModule(types.ModuleType)` facade over the strictly acyclic `sitl_wire -> (sitl_telemetry, sitl_transports) -> sitl_bridge` stack (Decision D54; kept outside `website.py` `PY_MODULES = 16`; explicit `285`-symbol `__all__`, class-bound shutdown-safe lookups, authoritative `__delattr__`, `json` forwarded to `sitl_transports`, and strictly 3 external private test seams `_MESSAGES`, `_datagram_has_global_position`, `_normalize_heading_deg`): thirty-nine-message subset (`36` `common` + `3` `ardupilotmega`: `AHRS` 163, `EKF_STATUS_REPORT` 193, `ESC_TELEMETRY_1_TO_4` 11030) implementing `AutopilotAdapter` with strict non-bool `_now()`, `poll(max_datagrams)` forwarding with `STATUSTEXT` expiry pruning and heartbeat `SignatureError` accounting, close lifecycle, split unknown-msgid/framing/signature/transport counters, legacy and authenticated wire-level sequence-gap/restart stats, read-only autopilot/health/sensor/redundancy/ESC/ACK+`PendingCommand`/UTF-8 `ReassembledStatusText` getters (including fail-closed `drone_pose()`, `downward_range_m()`, and `forward_obstacle_m()`), opt-in `setup_signing()`, `request_param_read()`, `request_return_to_launch()`, `request_land()`, `request_mode()`, `request_message_interval()`, `request_message()`, and `send_obstacle_distance()`, and separate `rc`/`rc_invalid`/`stale` kill causes. Runtime has no pymavlink; the opt-in tools harness is the only tool/runtime module that requires it, and the offline regression test imports it only optionally. Fail-closed staleness and latching RC kill. | `test_sitl_bridge.py`, `test_sitl_harness.py`, opt-in `test_sitl_bridge_live.py` |
| `blackbox_io.py` | Pure-stdlib fail-closed I/O foundation for `blackbox` (kept outside `website.py` `PY_MODULES = 16`; zero imports from other `follow_me` modules and zero `sys.modules` / facade coupling): explicit `__all__`, generic I/O byte-cap/depth constants (`MAX_CAPTURE_BYTES`, `MAX_AUDIT_BYTES`, `MAX_SCHEDULE_BYTES`, `MAX_ENVELOPE_BYTES`, `MAX_SIGNING_KEY_FILE_BYTES`, `MAX_JSON_DEPTH`, `FORBIDDEN_GEO_KEYS`, `FORBIDDEN_PRIVACY_KEYS`, `_SUPPORTS_DIR_FD`), `BlackboxError`, POSIX `dir_fd`-pinned bounded file reads (`_read_bounded_text()` closing the parent-directory symlink TOCTOU gap), strict duplicate-key/non-finite-rejecting JSON readers & compact-fallback serializers, recursive zero-`lat`/`lon`/`uid`/`uid2`/`time_unix_usec` privacy assertions & stripping, non-symlink regular-file destination validation, generic `_scan_strict_json_entries()`, and POSIX `O_DIRECTORY | O_NOFOLLOW` + `dir_fd` staged `atomic_write_pairs()`. | `test_blackbox.py` |
| `blackbox_core.py` | Core offline black-box engines (kept outside `website.py` `PY_MODULES = 16`; imports only stdlib with zero `struct` import, `blackbox_io`, `sitl_wire` public `STRIP_SAFE_MSGIDS`/`is_safe_command_long_payload`, `sitl_bridge`, `safety_supervisor`, and `controller.Command`; explicit `__all__`): core replay/eval/diff schemas & limits (`INSPECT_SCHEMA`, `STRIP_SCHEMA`, `AUDIT_DIFF_SCHEMA`, `ENVELOPE_SCHEMA`, `MAX_SCHEDULE_STEPS`, `MAX_STATUSTEXTS`, `DEFAULT_FLOAT_TOL`, etc.), `StripFilterResult` & fail-closed allowlist `filter_capture_frames_for_strip()`, `inspect_capture()` (`follow-me-mavlink-inspect/1` with intra-batch completed-pair & timestamp-boundary flushing for dual-IMU disagreement, dual-baro discrepancy, and geodesic attitude-tracking error supporting both co-timestamped steps and multi-epoch same-`t_s` bursts), `strip_capture()` (`follow-me-mavlink-strip/1` keeping IDs `26`/`29`/`31`/`36`/`42`/`62`/`83`/`85`/`116`/`137`/`163`/`11030` while dropping `24`/`33`/`242`/`256`/`148`/`2`), `load_envelope_file()` (`follow-me-safety-envelope/1`), `evaluate_capture()` (`follow-me-safety-audit/1`), and antisymmetric `diff_audits()`/`diff_audit_files()` (`follow-me-safety-audit-diff/1`). | `test_blackbox.py` |
| `blackbox_gate.py` | Declarative policy-suite and directory-campaign runners for `blackbox` (kept outside `website.py` `PY_MODULES = 16`; imports only stdlib, `blackbox_io`, `blackbox_core`, `sitl_bridge`, and `safety_supervisor`; explicit `__all__`): gate/sweep schemas, limits, and shared case-ID naming policy (`GATE_SCHEMA`, `GATE_SUITE_SCHEMA`, `MAX_GATE_SUITE_BYTES`, `MAX_GATE_CASES`, `_validate_gate_case_id()`), `run_gate_suite()` (`follow-me-blackbox-gate-suite/1` -> `follow-me-blackbox-gate/1` with strict suite-directory relative path confinement and baseline diff parity), and `sweep_capture_dir()` (fail-closed POSIX `O_DIRECTORY | O_NOFOLLOW` + `samestat` + `dir_fd` isolated-FD-close campaign sweep over 1..32 non-hidden regular lowercase `.json` captures under one shared policy with optional `--baseline-dir` and upfront `--output` overlap protection). | `test_blackbox.py` |
| `blackbox.py` | Thin pure-stdlib offline black-box CLI (`python3 -m follow_me.blackbox`, kept outside `website.py` `PY_MODULES = 16`) and `_BlackboxFacadeModule(types.ModuleType)` facade over the strictly acyclic `blackbox_io -> blackbox_core -> blackbox_gate -> blackbox` stack (Decision D53), propagating reads/writes/deletes across `_OWNER_MODULES` for all 43 public submodule `__all__` symbols plus the 16 retained CLI/test seams, exposing six subcommands (`inspect`, `strip`, `evaluate`, `diff`, `gate`, `sweep`), text formatters, non-exiting `build_parser()` / `main()`, recursive zero-`lat`/`lon`/`uid`/`uid2`/`time_unix_usec` privacy enforcement, and `flight_ready: false`. | `test_blackbox.py` |
| `scenario.py` | Independent deterministic 3D retrieval/follow presets, sandbox settings, strict `Vec3`/`ScenarioConfig` validation, mission phases, water/capability checks, separate onboard/external camera poses, events, summaries, and pure-stdlib CLI (`python3 -m follow_me.scenario`, `--list`, `--json`, `--output PATH`). Simplified synthetic kinematics, not SITL or a hardware claim. | `test_scenario.py` |
| `handoff.py` | Offline privacy-reduced synthetic retrieval handoff reports and conversion to the version-1 aerial handoff/evidence consumer schema. Requires an explicit deadline and output path; never infers evidence receipts, prerequisites, delivery, inspection, readiness, or physical grasp. | `test_handoff.py` |
| `survey_receipt.py` | Deterministic aggregate-only survey receipts (`follow-me-synthetic-survey-receipt/2`), evidence manifests, coverage summaries, and gap-distribution checks over pinned synthetic GPX fixtures without exporting coordinates or paths. | `test_survey_example.py`, `test_survey_multidomain.py`, `test_survey_gap_distribution.py`, `test_survey_gap_distribution_farm.py` |
| `fleet_survey.py` | Aggregate-only multi-vehicle fleet coverage rollup over the three pinned synthetic survey fixtures (`bunker-corridor`, `bunker-corridor-gap`, `farm-screenhouse-yard`). | `test_fleet_survey.py` |
| `fabrication.py` | Pure-stdlib R0–R5 printable-part readiness checker, generic assumed printer profile, STL geometry/overhang checks, PrusaSlicer R2 parsing, catalog discrepancy flags, hole-gauge suggestions (never auto-applied), and `fabrication/readiness.json` verifier. | `test_fabrication.py` |
| `settlement.py` | Privacy-reduced sortie-to-settlement telemetry summary helper (GPX/replay durations, track span, and `bom/catalog.json` 4S 1500 mAh battery-charge estimate) and deterministic `settlement-001` (`settlement-contribution/1`) emitter and checker. Synthetic bookkeeping only. | `test_settlement.py` |
| `settlement_multisite.py` | Multi-site `settlement-002` (`settlement-contribution/2`) 7-site fleet scaling emitter, unprinted CAD/BOM fabrication-bay parts handoff manifest (`follow-me-drone-agent/parts-fab-handoff/1`), and deterministic checker. Synthetic bookkeeping only. | `test_settlement_multisite.py` |
| `settlement_operations.py` | Byte-exact vendored `settlement-003` (`operations-contribution/1`) contract schema, helper, and validator module from `habitat-resource-sandbox`. Pure standard-library validation only. | `test_settlement_operations.py` |
| `settlement_ops.py` | Deterministic `settlement-003` (`operations-contribution/1`) emitter (`emit-settlement-003`) and checker (`check`) for `drone-ops` weekly `R0` capabilities and tasks across atmospheric sites. Synthetic bookkeeping only. | `test_settlement_operations.py` |
| `settlement_004_contract.py` | Byte-exact vendored `settlement-004` (`operations-contribution/2`) contract schema, helper, and validator module from `habitat-resource-sandbox`. Pure standard-library validation only. | `test_settlement_004.py` |
| `settlement_004.py` | Deterministic `settlement-004` spares-fabrication and midday solar charging coupling emitter (`emit-spares-coupling`), `operations-contribution/2` emitter (`emit-settlement-004`), and checker (`check`) for `drone-ops` weekly `R0` capabilities and tasks (including recurring `additive_fabrication` airframe/mount spare printing). Synthetic bookkeeping only. | `test_settlement_004.py` |
| `settlement_005_contract.py` | Byte-exact vendored `settlement-005` (`operations-contribution/3`) contract schema, helper, and validator module from `habitat-resource-sandbox`. Pure standard-library validation only. | `test_settlement_005.py` |
| `settlement_005.py` | Deterministic `settlement-005` spares-fabrication & solar coupling v2 emitter, blank non-authorizing R3 calibration intake worksheets emitter, `operations-contribution/3` emitter, and checker. Synthetic bookkeeping only. | `test_settlement_005.py` |
| `r3_tolerance_analyzer.py` | Deterministic R3 benchtop pass-fail tolerance envelopes, offline candidate measurement dry-run validator (rejecting PII and any `R5` claim), solid-STL mass/DFM proofs, and Florida Day-2 convective storm charging/scouting coupling for `settlement-006`. Synthetic dry-run only. | `test_settlement_006.py` |
| `settlement_006_contract.py` | Byte-exact vendored `settlement-006` (`operations-contribution/4`) contract schema, helper, and validator module from `habitat-resource-sandbox`. Pure standard-library validation only. | `test_settlement_006.py` |
| `settlement_006.py` | Deterministic `settlement-006` (`operations-contribution/4`) emitter and checker for `drone-ops` weekly `R0` capabilities, tolerance analysis, and storm charging/scouting coupling. Synthetic bookkeeping only. | `test_settlement_006.py` |
| `r3_spc_batch_harness.py` | Deterministic seeded multi-print R3 SPC batch dry-run harness (`48` batches / `720` samples across `N in {5, 10, 30}`, `180/180` adversarial fail-closed rejections) and 15-row `tag_enclosure` lip-thickness × extrusion-width trade table for `settlement-007`. Synthetic dry-run only; all parts remain unprinted. | `test_settlement_007.py` |
| `settlement_007_contract.py` | Byte-exact vendored `settlement-007` (`operations-contribution/5`) contract schema, helper, and validator module from `habitat-resource-sandbox`. Pure standard-library validation only. | `test_settlement_007.py` |
| `settlement_007.py` | Deterministic `settlement-007` (`operations-contribution/5`) emitter and checker verifying `r3-spc-batch-and-lip-trade.json` and `operations-contribution.json` digests. Synthetic bookkeeping only. | `test_settlement_007.py` |
| `camera_view.py` | One camera box at a time through a council kept between frames, with strict finite/bounds/overflow validation, for the website's camera page (run in the browser by Pyodide). | `test_camera_view.py` |
| `recording.py` | Reads a GPX recording as offsets and seconds from its first fix, dropping coordinates and dates, and runs it through the simulation (with opt-in `camera_detector` / `--camera-detector` selecting permissive `DETECTOR_PROFILES`; Decision D57). Two recordings of the same walk run as phone and tag, with a check of their reported accuracy. Writes no files. | `test_recording.py` |
| `bom.py` | The cost and supply model: materials, catalog, passes, price dates, minimum orders, and the cost per drone for a number of drones. | `test_bom.py` |
| `group_order.py` | The group-order plan: lines, quotes, totals, per-member shares. | `test_group_order.py` |
| `docs_sync.py` | Rewrites generated tables in the docs from the data. | `test_docs_sync.py` |
| `parts.py` | The printable parts: print cards in `cad/parts.json` and each `.scad` file's adjustable values. | `test_parts.py` |
| `blackbox_examples.py` | Site-build-only deterministic synthetic black-box audit example generator (kept outside `website.py` `PY_MODULES = 16` and re-exported by `website.py`) emitting the 27-message inspect capture (with 6-pair monotonic IMU ramp -> `max_imu_disagreement_g == 0.38`), baseline audit, counterfactual diff, and 4-case Policy Gate suite. | `test_website.py` |
| `website.py` | Builds the website from `site/` and data written by the modules above, including six prebuilt scenario traces, four deterministic synthetic black-box audit examples (`data/audit-example-{baseline,inspect,diff,gate}.json`, 27 emitted message types populating all 12 optional telemetry-bounds cards and 4 Policy Gate cases including `redundancy_esc_gate`), the read-only `settlement-007` R3 SPC/lip-trade summary (`data/spc_summary.json`), and the read-only offline Colab detector/quantization/wind/corridor benchmark summary (`data/colab-benchmarks.json`, `follow-me-site-colab-benchmarks/1`, rendered via DOM APIs inside `#colab-benchmarks-section` on `site/camera.html` and `#colab-wind-section` on `site/replay.html`; Decisions D57–D58); keeps `PY_MODULES = 16` unchanged with `80` built files (`99` vendored); fetches its pinned browser libraries and renders parts/previews on request. The static site enforces WCAG 2.1 AA link/button contrast, skip links, monotonic headings, `prefers-reduced-motion` support, `role="tooltip"` hygiene, 11 static `.table-wrap` accessible regions, live-region hygiene, persistent pagination focus retention, keyboard-focusable SVG markers, DOM-only Inspect/Diff filtering, offline filtered JSON/formula-neutralized CSV triage export (`audit.html`; D54–D55), Replay permissive detector profile selection (`#opt-camera-detector` with crop unlocked on `yolox_tiny_int8`; D57–D58), and 6/6 interactive page browser E2E (`costs-explorer.cjs`; D57). | `test_website.py` |

Everything is standard-library Python 3.10 or later, plus pytest. Running `python3 -m pytest` also requires ESM-capable Node.js (Node 24 in CI) on `PATH`, because `tests/test_website.py` and `tests/test_blackbox.py` invoke `node` to cross-validate `site/assets/audit-files.js`. There is no package install step. Every module has tests, and the suite also checks that the generated docs are current and that this page lists every doc.

## 5. The cost and supply model

Data lives in `bom/`:

- `materials.json`: raw inputs and components with a low and high price, a status, a checked date, a source, and a minimum order.
- `catalog.json`: every item, with a path (how it is obtained), and for made or factory-assembled items, the materials it uses.
- `passes.json`: build passes, each a change from an earlier pass, with the reason and the risk it adds.
- `group_order.json`: the group-order plan.

Concepts:

- **Status** says how sure a price is: snapshot, official, estimate, placeholder, owned, purchased, unpriced.
- **Path** says how a part is obtained: buy_retail, buy_bulk, buy_used, buy_service, buy_factory, make, owned, salvage.
- **Checked** is the date the price was seen on its source. A price is fresh only with month precision and a date within 12 months of the cutoff `AS_OF` in `bom.py` (2026-10-27). Move `AS_OF` when prices are re-checked.
- **Composed items** have no price of their own. Their cost is the sum of their materials, with a waste allowance on the high end.
- **Cash at minimum orders** is separate from per-drone cost, because a cheap unit price can sit behind a large minimum order.
- **Cost per drone for a number of drones** divides the cash for that many drones by the count. Fees marked `per_order` (the PCB assembly setup and loading fees) are paid once per order. It is for exploring: the owner has not set a number of drones.

Headline results at the 2026-10-27 prices, core cost per drone in USD, low to high. The generated table in [cost-reduction.md](cost-reduction.md) is current:

| Pass | What it is | Core cost |
|---|---|---|
| 0 | Retail autopilot drone | 668.18 to 977.10 |
| 3 | Bench kit, no flying drone | 72.62 to 101.74 |
| 5 | Bench kit with a made tag | 69.13 to 99.20 (fits $100) |
| 8 | Own autopilot board, ESC, transmitter and tag battery | 301.76 to 638.79 |
| 10 | Factory-assembled own boards, factory magnets and bearings, lab-etched stators | 239.66 to 544.96, with 361.63 to 841.62 of cash at minimum orders |

Main findings:

1. The bench kit fits $100, with 80 cents to spare at the high end. A flying drone does not fit under any pass so far.
2. Owning more lowers the modelled cost. The largest savings are factory parts for the motors and an own GNSS board with a bare u-blox chip, factory-assembled, at $21.33 to $28.86 against a $54.99 to $74.90 retail board.
3. Going upstream pays for magnets, bearings and assembled boards. It does not pay for complete motors, props, cells or filament pellets.
4. An outsourced two-layer board is cheaper than etching one. Etching is for fast iteration.
5. Chips, radios and lithium cells cannot be made at home. The design, firmware, boards, structure and motors' build can be owned. Some distributors quote 45 to 53 weeks for an IMU.
6. A used autopilot ($149, one undated listing) is $40 to $104 cheaper than a new one ($189.00 to $252.97).

Read [make-own-ladder.md](make-own-ladder.md) and [supply-side.md](supply-side.md) for the part-by-part reasoning.

## 6. The group order

[group-order.md](group-order.md) is a public plan for the IEEE club. It has 14 lines in three waves, and the first wave (factory parts, ready now) totals about $159 to $540. There are no quotes yet and no orders. It uses roles only. Keep it current: update the line states, quotes, decisions and `last_updated` in `bom/group_order.json`, then run the sync.

## 7. Hard rules

- **Safety.** No flight-control, geofence or obstacle-avoidance code without a passing simulation test. No claim that the drone is safe, autonomous or ready to fly. Hardware-facing changes need human review before flight.
- **Consent.** Do not track or record a person who has not agreed.
- **Privacy.** The repo is public. No real coordinates, routes, names, emails, phone numbers, addresses, payment records or order screenshots. Real place profiles live outside the repo.
- **No unmade claims.** Do not say an order is placed, a supplier is contacted, a quote exists, a club has decided, or a design works, unless the data says so.
- **No money asks** on the owner's behalf.
- **Generated blocks.** Never edit text between `<!-- generated:... -->` markers. Change the data and run the sync.
- **CAD, PCB and firmware** are unverified until opened, rendered or run. The parts in `cad/` are rendered (OpenSCAD's WebAssembly build runs here through Node.js) but not printed, so they are unverified as parts. The sandbox has no KiCad.

## 8. Traps

- A search snippet is not a current price. See [decisions.md](decisions.md), C07.
- Check part sizes and units before modelling (C08).
- Licence claims here come from forum and index summaries. Read the LICENSE file of PX4, ArduPilot, ELRS, EdgeTX, AM32 and GNSS-SDR before reuse.
- The 2026 duty rate on factory orders is uncertain. The model carries an allowance, not a fact.
- The model leaves out labour, tooling, failures, crashes and rework.
- The Pixel 8a is an example, not a chosen drone computer.
- The pass numbers shift when prices change. Quote the generated tables, with their date.
- Do not claim the owner reviewed the code. No review is recorded.

## 9. How to continue

**For the owner** (the agent cannot do these):

1. Answer the open questions in [vision.md](vision.md) (how many is "tons", what counts as success, how the first flying drone is paid for without asking for money).
2. Ask the IEEE officers: who coordinates, what the university allows for student-organization purchases and parcels, and how many members want each line.
3. Request quotes with the template in [group-order.md](group-order.md), and report the results.
4. Ask the FabLab or the lab: is any laser a fiber laser, is there an etching setup, what tools are available.
5. Ask the drone club the questions in [lab-access.md](lab-access.md), and plan any flight off FAU property unless FAU approves one.

**For an agent:**

1. Re-check the four prices that could not be read on 2026-10-27: the used Pix32 v5, the FR4 board, magnets by weight and factory stator cores. Record the date seen. The ESC gate driver also needs a choice when the ESC is designed: the FD6288Q was out of stock at LCSC ([make-own-ladder.md](make-own-ladder.md)).
2. Price 30 V power MOSFETs on LCSC. This is the largest open placeholder.
3. Read the LICENSE files named above.
4. Update the group-order plan when the owner reports news.
5. When a KiCad install exists (the owner's laptop, or KiCad's Docker image in CI), draw the tag board (iteration 14), then set the tag case's board values from it. The case itself exists as `cad/tag_enclosure.scad`.
6. Calibrate the offline range-only consistency source (`range_only.py`, Iteration 15, implemented in Wave A on 2026-12-08) against real BLE/ToF measurements once bench hardware exists. The MAVLink 2 bridge implementing the `AutopilotAdapter` contract (the acyclic four-module stack `sitl_wire.py` -> `sitl_telemetry.py` & `sitl_transports.py` -> `sitl_bridge.py` facade/adapter, 39 messages plus `RcChannels`, pure-stdlib 3D quaternion tracking error, dual-IMU/dual-baro redundancy helpers, 4-channel ESC propulsion telemetry, black-box wire recorder/replay, and unified wire/envelope/altitude contracts) is implemented (2026-12-09) and passed an opt-in, multi-version pinned ArduPilot SITL harness across both `Copter-4.6.3` (default) and `Copter-4.5.7` and all twenty-one scenarios (2026-12-11 / 2026-12-14 / 2026-12-19 / 2026-12-21 / 2026-12-22 / 2026-12-23), including synthetic autopilot circle, altitude, uploaded inclusion-polygon, inclusion+exclusion polygon, `BRAKE -> GUIDED` recovery, and `FENCE_ACTION 0` Report-Only fence scenarios (plus software `SafetyEnvelope.exclusion_polygons_en` and `suppress_on_fence_breach=True` clamping) that close gate 2 only in SITL, autopilot RC-loss, GCS-loss, GNSS-loss EKF LAND (`FS_EKF_ACTION 1`), and single-/two-tier battery (`LOW -> RTL`, `CRT -> LAND`) failsafe scenarios, a unified combined-safety scenario (checked arming, circle+altitude fences, RC/GCS failsafes, low-battery RTL landing/auto-disarm), a windy/turning `follow_filtered` + dropout mission-RTL scenario (`COMMAND_LONG`/`COMMAND_ACK`, non-GUIDED suppression, auto-disarm), a MAVLink 2 SHA-256-48 signed multi-sensor (`phone_gnss` + `tag_gnss` + BLE/ToF consistency + close-approach camera gate) follow and signed RTL scenario (`SETUP_SIGNING`, fail-closed unsigned/tampered/replayed rejection, armed re-key rejection via signed `STATUSTEXT`, signed `COMMAND_LONG`/`COMMAND_ACK`, auto-disarm), a GNSS-loss EKF LAND scenario driving `Council` from live `GLOBAL_POSITION_INT` -> `drone_pose(require_gps_3d_fix=True)` -> `companion_estimate()` + `places` with early `gps_no_3d_fix` clamping and `EXTENDED_SYS_STATE` landing/auto-disarm, a signed RF link-impairment/blackout + `BRAKE -> GUIDED` recovery + live signed `request_land()` + two-tier battery `RTL -> LAND` scenario, a proximity virtual-wall avoidance (`PRX1_TYPE 2`, `AVOID_ENABLE 2`, `OBSTACLE_DISTANCE`) + downward `DISTANCE_SENSOR` AGL + `HOME_POSITION` + Report-Only fence suppression scenario, a disarmed key-rotation (`key_a -> key_b`) + camera/weather/bystander outlier rejection + active `SafetySupervisor(escalate_on_gps_loss=True)` single-shot signed `LAND` ahead of EKF failsafe + live manual RC-kill priority scenario, a reliable ACK-/mode-confirmed bounded escalation retry scenario (`--scenario impaired_escalation`) proving `wire_seq_gap_events == 0` under 0% loss, signed out-of-order UTF-8 multi-chunk `STATUSTEXT` reassembly, dropped outbound `COMMAND_LONG(RTL)` recovery at `confirmation=2`, `GUIDED` recovery + `reset_escalation()`, and dropped inbound `COMMAND_ACK(LAND)` mode-transition confirmation through touchdown/auto-disarm, a health-telemetry and opt-in supervisor gate scenario (`--scenario health_gates`: `BATTERY_STATUS` 147, `EKF_STATUS_REPORT` 193 `ardupilotmega`, `VIBRATION` 241, `SIM_VIB_MOT_MAX` + `SIM_ACC1_RND` vibration clamping, `SIM_BATT_VOLTAGE` `OK -> LOW -> CRITICAL` battery clamping, and `SIM_GPS_DISABLE=1` EKF degradation with `FS_EKF_ACTION 2` `AltHold` proving active `SafetySupervisor(escalate_on_ekf_unhealthy=True)` drives `GUIDED -> LAND` through touchdown and auto-disarm without fence breach), a 25-message parameter-audit and black-box replay scenario (`--scenario param_audit_replay`: serial1 `request_param_read()` readback of 7 safety parameters, live `VFR_HUD`/`POWER_STATUS` + `min_board_voltage_v` bracket, live `SIM_GPS_NUMSATS`/`SIM_GPS_ACC`/HDOP clamping with local-only `SafetySupervisor(record_decisions=True)` audit records, RTL touchdown/auto-disarm without fence breach, privacy-stripped JSON capture, and deterministic offline `ReplayTransport` telemetry and `audit_summary()` parity), a 29-message pilot RC takeover and actuator-saturation scenario (`--scenario pilot_takeover_actuator`: `AUTOPILOT_VERSION` firmware/capability proof, live `NAV_CONTROLLER_OUTPUT`/`SYSTEM_TIME`/`SERVO_OUTPUT_RAW`, live `FLTMODE_CH 5` pilot RC flight-mode takeover `GUIDED -> LOITER -> GUIDED` with `autopilot_non_guided` suppression, `SIM_ENGINE_FAIL 0` + partial `SIM_ENGINE_MUL` motor saturation gating and recovery, RTL touchdown/auto-disarm without fence breach, and `loads_capture_envelope()`/`ReplayTransport` exact audit parity), and a 34-message sensor-health and pilot-stick-override scenario (`--scenario sensor_health_stick_override`: `SCALED_IMU`/`SCALED_PRESSURE`/`MISSION_CURRENT`/`ATTITUDE_TARGET`/`AHRS`/`RcChannels`, live RC1 `1750 us` stick override clamping inside `GUIDED` and recovery at `1500 us`, `SIM_BARO_GLITCH 25` pressure drop + `SIM_BARO_DISABLE 1` `ABSOLUTE_PRESSURE` fault with redundant `baro[1]` recovery and `sensor_unhealthy` clamping, RTL touchdown/auto-disarm without fence breach, and stripped-capture `ReplayTransport` exact audit parity), a 35-message control-authority and IMU scenario (`--scenario wind_authority_attitude_gate`: `POSITION_TARGET_LOCAL_NED` closed-loop velocity echo-back, live downdraft collective-thrust saturation gating & recovery, step wind-gust 3D quaternion attitude-tracking error gating, controlled IMU specific-force gating & recovery, RTL touchdown/auto-disarm without fence breach, and stripped-capture `ReplayTransport` exact audit parity), and a 39-message sensor-redundancy and ESC-propulsion scenario (`--scenario redundancy_esc_gate`: `ATTITUDE_QUATERNION` vs `ATTITUDE` geodesic agreement `< 1.0 deg`, `SCALED_IMU2` `SIM_ACC2_BIAS_Z=4.0` dual-IMU disagreement gating & recovery, `SCALED_PRESSURE2` `SIM_BAR2_GLITCH=25.0` dual-barometer discrepancy gating & recovery, `ESC_TELEMETRY_1_TO_4` `SIM_ENGINE_FAIL 0` + `SIM_ENGINE_MUL 0.50` 4-channel ESC RPM imbalance gating & recovery, RTL touchdown/auto-disarm without fence breach, and stripped-capture `ReplayTransport` exact audit parity). PX4, other ArduPilot versions, other fence/failsafe actions, hardware key storage/provisioning security, real lidar/rangefinder/RF/GPS/IMU/baro/ESC/motor hardware, hardware-in-the-loop, a real receiver/bench kill, and the human flight review are still required.

**In the lab or the field**, when equipment exists:

1. Etch a lamination coupon.
2. Build a thrust stand and measure a motor.
3. Measure BLE and Wi-Fi range for the tag.
4. Test a clone GNSS chip against a u-blox reference.

## 10. How to work here

```
python3 -m pytest -q                                   # run the tests
PYTHONPATH=src python3 -m follow_me.bom                # cost report and dependency check
PYTHONPATH=src python3 -m follow_me.docs_sync          # rewrite generated doc tables
PYTHONPATH=src python3 -m follow_me.docs_sync --check  # fail if any table is stale
PYTHONPATH=src python3 -m follow_me.replay examples/replay.example.json
PYTHONPATH=src python3 -m follow_me.group_order        # print the group-order tables
PYTHONPATH=src python3 -m follow_me.replay --json examples/replay.example.json  # trace for the website (supports --help / council flags)
PYTHONPATH=src python3 -m follow_me.replay --outages examples/replay.example.json  # offline outage report
PYTHONPATH=src python3 -m follow_me.scenario --list  # list 3D synthetic scenario presets
PYTHONPATH=src python3 -m follow_me.scenario soccer_land --json --output _site/soccer_land.trace.json  # synthetic trace JSON
PYTHONPATH=src python3 -m follow_me.handoff report TRACE.trace.json --output REPORT.json  # offline synthetic source report
PYTHONPATH=src python3 -m follow_me.handoff convert REPORT.json --output HANDOFFS.json --due-minute 1  # explicit synthetic deadline
PYTHONPATH=src python3 -m follow_me.recording ~/walk.gpx  # simulate following a recording; keep it outside the repo
PYTHONPATH=src python3 -m follow_me.recording ~/android.gpx ~/iphone.gpx  # the same walk on two phones
PYTHONPATH=src python3 -m follow_me.recording examples/bunker-corridor-survey.gpx  # declared synthetic survey only
PYTHONPATH=src python3 -B -m follow_me.settlement telemetry  # sortie-to-settlement telemetry summary
PYTHONPATH=src python3 -B -m follow_me.settlement emit --out examples/settlement-001/contribution.json  # emit settlement-001 contribution
PYTHONPATH=src python3 -B -m follow_me.settlement check examples/settlement-001/contribution.json  # verify deterministic bytes
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite parts-handoff --out examples/settlement-002/parts-fab-handoff.json  # emit unprinted parts fabrication handoff
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite emit --out examples/settlement-002/contribution.json  # emit 7-site settlement-002 contribution
PYTHONPATH=src python3 -B -m follow_me.settlement_multisite check  # verify settlement-002 deterministic bytes
PYTHONPATH=src python3 -B -m follow_me.settlement_ops emit-settlement-003 --out examples/settlement-003/operations-contribution.json  # emit settlement-003 operations contribution
PYTHONPATH=src python3 -B -m follow_me.settlement_ops check  # verify settlement-003 deterministic bytes and pins
PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-spares-coupling --out examples/settlement-004/spares-fab-coupling.json  # emit settlement-004 spares-fab & solar charging coupling
PYTHONPATH=src python3 -B -m follow_me.settlement_004 emit-settlement-004 --out examples/settlement-004/operations-contribution.json  # emit settlement-004 operations contribution
PYTHONPATH=src python3 -B -m follow_me.settlement_004 check  # verify settlement-004 deterministic bytes and pins
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-spares-coupling-v2 --out examples/settlement-005/spares-fab-coupling-v2.json  # emit settlement-005 spares-fab & solar coupling v2
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-r3-worksheets --out examples/settlement-005/r3-calibration-worksheets.json  # emit blank non-authorizing R3 calibration worksheets
PYTHONPATH=src python3 -B -m follow_me.settlement_005 emit-settlement-005 --out examples/settlement-005/operations-contribution.json  # emit settlement-005 operations contribution
PYTHONPATH=src python3 -B -m follow_me.settlement_005 check  # verify settlement-005 deterministic bytes and pins
PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer emit --out examples/settlement-006/r3-tolerance-and-weather-analysis.json  # emit settlement-006 R3 tolerance & weather analysis
PYTHONPATH=src python3 -B -m follow_me.settlement_006 emit-settlement-006 --out examples/settlement-006/operations-contribution.json  # emit settlement-006 operations contribution v4
PYTHONPATH=src python3 -B -m follow_me.settlement_006 check  # verify settlement-006 deterministic bytes and pins
PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness emit --out examples/settlement-007/r3-spc-batch-and-lip-trade.json  # emit settlement-007 R3 SPC batch dry-run harness & tag_enclosure lip trade
PYTHONPATH=src python3 -B -m follow_me.settlement_007 emit-settlement-007 --out examples/settlement-007/operations-contribution.json  # emit settlement-007 operations contribution v5
PYTHONPATH=src python3 -B -m follow_me.settlement_007 check  # verify settlement-007 deterministic bytes and pins
PYTHONPATH=src python3 -m follow_me.blackbox inspect CAPTURE.json --json  # offline black-box wire/telemetry inspection (zero lat/lon/uid/time_unix_usec)
PYTHONPATH=src python3 -m follow_me.blackbox strip CAPTURE.json --output CLEAN.json --json  # fail-closed allowlist strip (drops geo/256/148/2, keeps 26/29/31/36/42/62/83/85/116/137/163/11030)
PYTHONPATH=src python3 -m follow_me.blackbox evaluate CAPTURE.json --schedule AUDIT.json --include-decisions --output REPLAY.json  # counterfactual policy replay
PYTHONPATH=src python3 -m follow_me.blackbox diff AUDIT_A.json AUDIT_B.json --fail-on-diff --json  # antisymmetric safety-audit diff
PYTHONPATH=src python3 -m follow_me.blackbox gate SUITE.json --output GATE.json --json  # declarative multi-capture CI policy suite
PYTHONPATH=src python3 -m follow_me.blackbox sweep CAP_DIR/ --fail-on-fail --output GATE.json --json  # fail-closed directory campaign sweep emitting follow-me-blackbox-gate/1
tools/setup_sitl_live.sh --check                                         # verify default pinned Copter-4.6.3 SITL under /tmp/ardupilot-sitl
tools/setup_sitl_live.sh --check --profile copter-4.5.7                  # verify pinned Copter-4.5.7 SITL under /tmp/ardupilot-sitl-45
FOLLOW_ME_SITL=1 .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py                       # opt-in 23-test live SITL gate (Copter-4.6.3 default)
FOLLOW_ME_SITL=1 FOLLOW_ME_SITL_PROFILE=copter-4.5.7 .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py  # opt-in 23-test live SITL gate (Copter-4.5.7)
PYTHONPATH=src /tmp/sitl-venv/bin/python tools/sitl_bridge_live_harness.py --scenario default --capture-out /tmp/default-stripped.json --capture-strip-global  # universal stripped capture (any of 21 scenarios)
node --test "tests/js/*.test.mjs"                     # JavaScript tests (detector, rider, scenario, parts, and all 5 browser workers)
node tools/detect_bench.mjs _site/assets/vendor        # time the person detector (needs a build made with --vendor)
python3 tools/detector_recall.py prepare _site/recall-check  # then open it in a browser and run analyse: how far the detector sees
.venv/bin/pytest -q tests/test_colab_benchmarks.py    # offline pure-stdlib replay of worst-50 Colab MC seeds & licence/schema checks
PYTHONPATH=src python3 -m follow_me.website            # build the website into _site/
PYTHONPATH=src python3 -m follow_me.website --render-parts  # with the 3D libraries and rendered parts (needs the network and Node.js)
PYTHONPATH=src python3 -m follow_me.parts              # list the printable parts and their values
python3 -m http.server -d _site 8000                   # preview it
```

- One agent at a time on the working copy. Commit or save before switching tools.
- Commit trailers name the assistant model that did the work.
- After changing anything under `bom/`, run the sync and commit the result. The test suite fails otherwise.
- The workspace this repo sits in has its own rules, in a workspace-level AGENTS.md outside this repo. It describes isolated per-project containers and reservations. Read it if you are working inside that workspace. This repo does not depend on it.

## 11. Glossary

- **Council:** the set of position sources and the rules for weighing them.
- **Attention:** the multiplier on each source's weight, from conditions and places.
- **Place profile:** a stored location with sensor overrides, applied when the rider is approaching it.
- **Mode:** tracking, degraded, dead reckoning, hold, or return-home requested.
- **Gate:** a stage that must pass before the next one (software, replay, simulator, bench, tethered, free flight), and also the outlier test in fusion.
- **Pass:** one version of the build in the cost model, defined as a change from an earlier pass.
- **Composed item:** an item costed from its materials. It is made in-house or assembled by a fab or factory from the owner's design.
- **MOQ:** minimum order quantity.
- **Wave:** a group of order lines in the group-order plan.
- **Fresh:** a price seen with month precision within 12 months of the cutoff.
- **Owner-designed:** a composed item, whoever builds it.
- **Tag:** the small device the rider carries, with a GNSS receiver and a radio.
- **Scenario sandbox:** `scenario.py`'s independent z-up retrieval/follow traces and the interactive 3D/SVG page. Simplified synthetic kinematics, not SITL.
- **Kinematic simulation:** `sim.py`'s point drone, which turns and moves as commanded within placeholder limits, with no physics, wind, autopilot or camera. It is a step before the SITL gate, not the gate.
- **Measurement age:** how long ago a reading's measurement was taken. A slow source repeats its last measurement with a growing age, and the motion filter uses each measurement only once.
- **Follow band:** the distances between which the controller asks neither to approach nor to back off: 3.79 to 5.05 m with the default settings, plus the safety margin.
- **Marker:** a printed ArUco square. On the camera page, only the person holding it is followed and drawn sharp.
- **Safety margin:** 2.5 times the estimate's one-sigma uncertainty. The controller is shown the rider that much closer than estimated, so the drone holds back further when it is unsure. It is only as good as the reported accuracy.
- **Print card:** a printable part's entry in `cad/parts.json`: material, settings, the test to do before relying on it, safety notes, status and, once printed, the measured grams and minutes.
- **Trace:** the replay as data, one entry per tick with the inputs, attention, gate decisions, estimate, mode and command. The website's replay viewer draws it.

## 12. Documentation map

Start here, then follow the question you have.

**What and why**

- [vision.md](vision.md): the owner's stance and ambition, the fleet question, the money stance.
- [decisions.md](decisions.md): decisions, corrections and lessons.
- [history.md](history.md): what was discussed and done, in order.
- [progress.md](progress.md): the iteration log, the plans, and open questions.
- [FRONTIER_VS_ESTABLISHED.md](FRONTIER_VS_ESTABLISHED.md): reproduced offline and pinned-SITL evidence versus hardware, flight, other simulators, real-world and privacy gaps.

**Design and safety**

- [architecture.md](architecture.md): the council design.
- [build-plan.md](build-plan.md): the gates from software to free flight.
- [simulation.md](simulation.md): the kinematic follow simulation, what it shows and what it does not.
- [scenarios.md](scenarios.md): the six 3D presets, sandbox controls, mission states, camera separation, limitations and commands.
- [camera.md](camera.md): the camera source, the person detector, its licence, speed and privacy.
- [colab-benchmarks.md](colab-benchmarks.md): offline Colab permissive-licence COCO detector bake-off (`YOLOX-Nano`/`Tiny`/`S`, `SSDLite320`, dynamic INT8, crop-zoom), `150,000`-episode wind/dropout Monte Carlo with pure-stdlib worst-50 replay verification, opt-in metric altitude-hold (`14/50 -> 0/50`), and `sim.DETECTOR_PROFILES` + static-site benchmark showcase (Decisions D56–D57).
- [safety.md](safety.md): the safety plan that must be met before flight.
- [sitl-bridge.md](sitl-bridge.md): MAVLink 2 byte layer, message subset, fail-closed adapter behavior, synthetic altitude, and the opt-in pinned SITL harness and its measured pass.
- [privacy-and-rules.md](privacy-and-rules.md): privacy, consent and the rules to verify.
- [survey-replay.md](survey-replay.md): reviewing a synthetic site-survey track offline under the privacy rules.
- [fleet-survey.md](fleet-survey.md): aggregate-only multi-vehicle fleet coverage over the three pinned survey fixtures.
- [settlement-001.md](settlement-001.md): synthetic `settlement-001` sortie telemetry summary, `drone-ops` contribution ledger, CLI commands, and pinned SHA-256 digests.
- [settlement-002.md](settlement-002.md): synthetic 7-site `settlement-002` multi-site contribution, printable-parts fabrication handoff manifest (`parts-fab-handoff.json`), CLI commands, and pinned SHA-256 digests.
- [settlement-003.md](settlement-003.md): synthetic 9-site `settlement-003` `drone-ops` operations contribution (`operations-contribution/1`), `R0` atmospheric site capabilities and tasks, CLI commands, and pinned SHA-256 digests.
- [settlement-004.md](settlement-004.md): synthetic 9-site `settlement-004` `drone-ops` operations contribution (`operations-contribution/2`), unprinted spares-fabrication (`drone_airframe_and_mount_spares`) and rural-Florida midday solar charging (`11:30–12:30`, `1 kW`, `6 kWh/wk`) coupling (`spares-fab-coupling.json`), CLI commands, and pinned SHA-256 digests.
- [settlement-005.md](settlement-005.md): synthetic 9-site, 14-repo `settlement-005` `drone-ops` operations contribution (`operations-contribution/3`), reconciled spares-fabrication & midday solar coupling v2 (`spares-fab-coupling-v2.json`), owner-ready blank non-authorizing R3 calibration intake worksheets (`r3-calibration-worksheets.json`), CLI commands, and pinned SHA-256 digests.
- [settlement-006.md](settlement-006.md): synthetic 9-site, 14-repo `settlement-006` `drone-ops` operations contribution (`operations-contribution/4`), R3 benchtop tolerance envelopes, offline dry-run measurement validator, solid-STL mass/DFM proofs, Florida Day-2 convective storm (`12:00–19:00`) charging/scouting coupling (`r3-tolerance-and-weather-analysis.json`), CLI commands, and pinned SHA-256 digests.
- [settlement-007.md](settlement-007.md): synthetic 9-site, 14-repo `settlement-007` `drone-ops` operations contribution (`operations-contribution/5`), seeded multi-print R3 SPC batch dry-run harness (`N in {5, 10, 30}`, `100%` adversarial fail-closed rejection) and quantitative 15-row `tag_enclosure` lip-thickness × extrusion-width trade table (`r3-spc-batch-and-lip-trade.json`), CLI commands, and pinned SHA-256 digests.
- [sensors-and-companion.md](sensors-and-companion.md): sensors and the companion device.
- [companion-tiers.md](companion-tiers.md): the phone and tag decision and the rule for extra devices.
- [pcb-plan.md](pcb-plan.md): the tag board plan.
- [motors-plan.md](motors-plan.md): the motor research plan.
- [3d-printing.md](3d-printing.md): materials, parts and tests for printed parts.
- [fabrication-readiness.md](fabrication-readiness.md): R0–R5 readiness ladder, pinned PrusaSlicer/Blender tooling, STL geometry checks, catalog discrepancy flags, hole-gauge suggestions, and local print measurement records.

**Cost and supply**

- [budget.md](budget.md): the $100 working budget.
- [cost-reduction.md](cost-reduction.md): the cost passes and findings (generated table).
- [pipeline.md](pipeline.md): what owning the pipeline means.
- [make-own-ladder.md](make-own-ladder.md): each part, buy or make.
- [supply-side.md](supply-side.md): factories, minimum orders, duty and the lab.
- [parts-catalog.md](parts-catalog.md): the full parts list (generated).
- [price-audit.md](price-audit.md): price dates and placeholders (generated).

**People and orders**

- [group-order.md](group-order.md): the IEEE group-order plan (generated).
- [lab-access.md](lab-access.md): what to ask FAU and the IEEE club.

**The website**

- [website.md](website.md): the GitHub Pages site, how it is built and published, and its rules.

**Sources**

- [references.md](references.md): sources and credits.

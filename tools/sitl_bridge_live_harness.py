#!/usr/bin/env python3
"""Opt-in live ArduPilot SITL gate for the pure-stdlib MAVLink bridge.

The only tool/runtime Python module that requires pymavlink; the offline regression test imports
it only optionally and stubs it when absent. It launches a pinned
ArduPilot Copter SITL binary (`--profile copter-4.6.3` default or
`--profile copter-4.5.7`, also selectable via `FOLLOW_ME_SITL_PROFILE`) in a
fresh /tmp work directory, connects a pymavlink GCS
on serial0, and drives the real council -> SafetySupervisor -> MavlinkAdapter pipeline
over serial1. It checks heartbeat/frame/EKF/GUIDED/arm/takeoff, forward motion, an RC
kill and release, adapter-B staleness via SIGSTOP/SIGCONT, recovery, and clean close,
then writes one JSON pass/fail report.

Two additive scenarios configure only an autopilot Copter fence, disable fence
avoidance, hold the software supervisor out of range and require FENCE_STATUS, a
fence STATUSTEXT, the component-1 autopilot response and recovery. `fence` breaches
a 30 m circle under a 500 m supervisor envelope and requires RTL and return motion.
`altitude` uses a 12 m maximum-altitude cap under a 50 m supervisor ceiling, climbs
through it, and requires MAXALT, RTL and descent back below the cap. FENCE_ACTION 1
is ArduPilot's RTL_AND_LAND; these runs observe RTL, not a landing. The default
scenario and its parameters are unchanged.

Two further additive scenarios exercise autopilot failsafes with ARMING_CHECK
enabled. `rc_loss` uses SITL's supported `SIM_RC_FAIL` switch (no RC pulses) to
trigger ArduPilot's radio/throttle failsafe with FS_THR_ENABLE at RTL; `gcs_loss`
stops a real GCS heartbeat with FS_GCS_ENABLE at RTL and FS_GCS_TIMEOUT 2 s. Both
first prove a checked arm is rejected while the failsafe is active, then clear it,
arm with checks, take off and require the component-1 status/STATUSTEXT/RTL
response. The supervisor stays on a 500 m/50 m envelope and only sends zero
setpoints. Failures to observe the autopilot reaction fail closed.

One further additive scenario (`combined`) enables ARMING_CHECK, circle + altitude
fences (`FENCE_TYPE 3`, `FENCE_ACTION 1`), RC-loss (`FS_THR_ENABLE 1`), GCS-loss
(`FS_GCS_ENABLE 1`), and low-battery RTL (`BATT_FS_LOW_ACT 2`, `BATT_LOW_TIMER 1`,
`BATT_LOW_VOLT`, `BATT_ARM_VOLT`) concurrently under live
`Council -> SafetySupervisor -> MavlinkAdapter` follow control. It reads back every
emitted parameter, proves checked arming rejection below `BATT_ARM_VOLT` and checked
arming above it, verifies live `ATTITUDE` nose yaw and read-only `HEARTBEAT`
autopilot state over the bridge during active follow, triggers low-battery RTL via
`SIM_BATT_VOLTAGE`, and verifies autonomous RTL return, descent, touchdown, and
auto-disarm with zero fence breaches, zero supervisor clamps/kills, and clean
teardown.

Two further additive scenarios cover polygon inclusion fences and dynamic wind/turning
mission-RTL escalation:
- `polygon`: enables `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 4`,
  `FENCE_ACTION 1`, `AVOID_ENABLE 0`, and `SR1_EXT_STAT 2`, uploads a 4-vertex
  inclusion polygon enclosing home via `MAV_MISSION_TYPE_FENCE` before checked arming,
  flies across an edge with the supervisor envelope out of range, and fail-closed
  verifies direct `MavlinkAdapter` `FENCE_STATUS` (`breach_type=3`),
  `"Polygon fence breached"`, component-1 RTL, return inside the polygon,
  `"Fence breach cleared"`, live `SYS_STATUS`, zero flight framing/transport errors,
  and clean `SIGTERM` teardown.
- `dynamic_rtl`: enables `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 3`,
  `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, `SR1_EXT_STAT 2`, and `SIM_WIND_SPD`/
  `SIM_WIND_TURB`, flies live `Council(follow_filtered=True)` tracking a turning and
  stopping rider (verifying nonzero `yaw_rate` and live `ATTITUDE` nose yaw rotation),
  then injects sensor dropout through `DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED`
  -> opt-in `SafetySupervisor` / `MavlinkAdapter.request_return_to_launch()` ->
  `COMMAND_ACK(MAV_RESULT_ACCEPTED)` on serial1 -> non-GUIDED setpoint suppression ->
  autonomous RTL return, descent, `SIM Hit ground`, and persistent auto-disarm.

Two further additive scenarios cover multi-polygon exclusion fences and
cryptographically signed MAVLink 2 links with multi-sensor follow:
- `exclusion`: enables `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 4`,
  `FENCE_ACTION 1`, `AVOID_ENABLE 0`, and `SR1_EXT_STAT 2`, uploads an 8-item
  `MAV_MISSION_TYPE_FENCE` set (4-vertex `[-40, +40] m` inclusion square +
  4-vertex interior `[-10, +10] x [+12, +24] m` exclusion polygon), probes a
  temporary software exclusion-polygon clamp (`geofence_exclusion`), then flies
  north into the interior exclusion box with the main supervisor out of range
  while staying strictly inside the outer inclusion square, verifying direct
  `MavlinkAdapter` `FENCE_STATUS`, `STATUSTEXT`, and `SYS_STATUS`, component-1
  RTL, return outside the exclusion zone, breach clear, and zero flight framing
  errors.
- `signed_rtl`: provisions pure-stdlib MAVLink 2 SHA-256-48 signing on serial1
  via `MavlinkAdapter.setup_signing()` (`allow_unsigned=False`), verifies
  bidirectional signed telemetry/commands, proves fail-closed rejection of
  injected unsigned, tampered/future-timestamp (zero replay-window poisoning),
  and replayed frames, proves the pinned Copter binary rejects unsigned
  `COMMAND_LONG(RTL)` on serial1 and rejects armed `SETUP_SIGNING` via signed
  serial1 `STATUSTEXT`, flies live multi-sensor signed follow (`phone_gnss` +
  `tag_gnss` + `range_only` BLE/ToF consistency + `close_approach_camera_gate_m`),
  and completes signed dropout escalation through `COMMAND_LONG(RTL)`, signed
  `COMMAND_ACK`, non-GUIDED suppression, `SIM Hit ground`, signed `"Disarming
  motors"` `STATUSTEXT`, and persistent auto-disarm.

Two further additive scenarios cover global GNSS/place-profile live follow with
EKF-LAND failsafe and RF link-degradation resilience with BRAKE fence recovery:
- `gnss_land`: requests `EXTENDED_SYS_STATE` (245) via serial1
  `request_message_interval()`, verifies `GPS_RAW_INT` (24) and
  `GLOBAL_POSITION_INT` (33) -> `MavlinkAdapter.drone_pose()` ->
  `companion_estimate()` + `places.active_places()` / `combined_attention()`
  live follow under `SafetySupervisor(require_gps_3d_fix=True)`, then injects
  `SIM_GPS_DISABLE 1` to prove early software `gps_no_3d_fix` clamping ahead of
  autopilot `FS_EKF_ACTION 1` (`LAND`, mode 9), `EXTENDED_SYS_STATE`
  `IN_AIR -> LANDING -> ON_GROUND`, `GLOBAL_POSITION_INT` descent to touchdown,
  and persistent auto-disarm.
- `link_recovery`: wraps serial1 UDP in deterministic `LinkImpairmentTransport`,
  provisions MAVLink 2 SHA-256-48 signing on serial1 and GCS serial0, flies live
  signed follow under packet drop, reordering, and a short 0.7 s burst fade
  (verifying `seq_gap_events`, fail-closed out-of-order `SignatureError`, and
  zero false staleness), breaches a 15 m circle fence with `FENCE_ACTION 4`
  (`BRAKE`, mode 17) and recovers to `GUIDED` (mode 4) via signed bridge
  `request_mode(4)` with breach clear, proves two-tier battery failsafe
  (`LOW -> RTL (6)`, `CRITICAL -> LAND (9)`) plus software `min_battery_voltage_v`
  gating through `EXTENDED_SYS_STATE` touchdown/auto-disarm, and finishes with a
  transport-layer 2.6 s RF blackout proving fail-closed `telemetry_stale` kill
  and recovery without `SIGSTOP`.

Two further additive scenarios cover autopilot proximity avoidance, downward
rangefinder AGL clearance, report-only fence suppression, disarmed signing key
rotation, camera-in-the-loop outlier rejection, and active GPS-loss LAND escalation:
- `avoidance`: enables `ARMING_CHECK 1`, `PRX1_TYPE 2` (MAVLink proximity),
  `AVOID_ENABLE 2` (`AVOID_MARGIN 4.0`, `AVOID_BEHAVE 1`), `RNGFND1_TYPE 100`
  (downward SITL lidar), and `FENCE_ACTION 0` (Report Only, 15 m circle). Proves
  `request_message(HOME_POSITION)` on serial1, negative checked-arm rejection
  before `OBSTACLE_DISTANCE` (ID 330) streams and positive checked-arm acceptance
  once proximity turns healthy in `SYS_STATUS`, live 3D climb/descent tracked by
  real downward `DISTANCE_SENSOR` (ID 132) + `min_ground_clearance_m` floor clamp,
  autopilot-enforced braking short of a virtual 10 m wall streamed via
  `send_obstacle_distance()` + software `min_obstacle_distance_m` clamp probe,
  wall-clear resumption through the Report-Only circle fence with live
  `SafetySupervisor(suppress_on_fence_breach=True)` fail-closed clamping while
  staying in `GUIDED`, and RTL breach-clear, touchdown, and persistent auto-disarm.
- `gps_land_escalation`: provisions MAVLink 2 signing with `key_a`, performs
  disarmed cryptographic key rotation (`key_a -> key_b` via signed `SETUP_SIGNING`)
  revoking `key_a` on both adapter and autopilot while proving signed
  `request_message(HOME_POSITION)` under `key_b`, drives live camera-in-the-loop
  (`camera_estimate`) + `WeatherReport` attention + bystander outlier rejection
  follow, injects `SIM_GPS_DISABLE 1` so live `SafetySupervisor(require_gps_3d_fix=True,
  escalate_on_gps_loss=True)` sends single-shot signed `request_land()` ahead of
  EKF failsafe through `EXTENDED_SYS_STATE` touchdown/auto-disarm, and proves live
  manual RC-kill priority overriding active LAND escalation.

One further additive scenario covers reliable ACK- and mode-confirmed bounded
escalation retries under RF loss, wire-level sequence-gap separation, and
MAVLink 2 multi-chunk `STATUSTEXT` reassembly:
- `impaired_escalation`: provisions MAVLink 2 SHA-256-48 signing (`allow_unsigned=False`)
  over `LinkImpairmentTransport` + `SelectiveDropTransport`, proves
  `wire_seq_gap_events == 0` / `wire_seq_gap_frames == 0` (while legacy
  `seq_gap_events > 0` from unsupported IDs) during clean signed follow plus
  signed out-of-order 3-chunk UTF-8 boundary-split `STATUSTEXT` reassembly, drops
  the first two outbound `COMMAND_LONG(RTL)` frames (`confirmation=0, 1`) to prove
  bounded retry acceptance at `confirmation=2` via signed `COMMAND_ACK(20, 0)`
  with zero extra post-confirm commands, recovers to `GUIDED (4)` via signed
  `request_mode(4)` and calls `supervisor.reset_escalation()`, then drops inbound
  `COMMAND_ACK(LAND)` frames under `SIM_GPS_DISABLE 1` to prove fresh
  `autopilot_state().custom_mode == 9` mode-transition confirmation, bounded stop,
  wire-seq gap detection on the dropped ACK, `EXTENDED_SYS_STATE` touchdown,
  reassembled `"Disarming motors"` `STATUSTEXT`, and persistent auto-disarm.
- `health_gates`: requests `BATTERY_STATUS` (147), `EKF_STATUS_REPORT` (193),
  `VIBRATION` (241), and `EXTENDED_SYS_STATE` (245) via `request_message_interval()`,
  tests vibration/battery gates and active `escalate_on_ekf_unhealthy=True` LAND.
- `param_audit_replay`: proves serial1 `PARAM_REQUEST_READ`/`PARAM_VALUE` readback,
  `VFR_HUD`/`POWER_STATUS` & GNSS quality gates, local-only decision audit trail,
  RTL touchdown/auto-disarm, and `RecordingTransport` -> `ReplayTransport` parity.
- `pilot_takeover_actuator`: proves 29-message `AUTOPILOT_VERSION` (148) firmware/
  capability verification, `NAV_CONTROLLER_OUTPUT` (62) + monotonic `SYSTEM_TIME` (2)
  + `SERVO_OUTPUT_RAW` (36) streams, live `FLTMODE_CH 5` pilot RC mode-switch
  takeover (`GUIDED -> LOITER -> GUIDED`) with `autopilot_non_guided` suppression,
  partial motor degradation (`SIM_ENGINE_FAIL 0` + `SIM_ENGINE_MUL`) triggering
  `servo_output_saturated` gating and recovery, RTL touchdown/auto-disarm, and
  `RecordingTransport` -> `loads_capture_envelope()` -> `ReplayTransport` parity.

Nothing here is flight evidence. The run is synthetic SITL only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

try:
    import pymavlink
    from pymavlink import mavutil
except ImportError as exc:  # pragma: no cover - only run under the SITL venv
    print(f"pymavlink import failed: {exc}", file=sys.stderr)
    raise SystemExit(2)

_MAVLINK = getattr(mavutil, "mavlink", None)
MAV_RESULT_ACCEPTED = getattr(_MAVLINK, "MAV_RESULT_ACCEPTED", 0)
MAV_STATE_ACTIVE = getattr(_MAVLINK, "MAV_STATE_ACTIVE", 4)
MAV_STATE_CRITICAL = getattr(_MAVLINK, "MAV_STATE_CRITICAL", 5)
PARAM_TYPE_INT8 = getattr(_MAVLINK, "MAV_PARAM_TYPE_INT8", 2)
PARAM_TYPE_REAL32 = getattr(_MAVLINK, "MAV_PARAM_TYPE_REAL32", 9)
MAV_MODE_FLAG_SAFETY_ARMED = getattr(_MAVLINK, "MAV_MODE_FLAG_SAFETY_ARMED", 128)
MAV_TYPE_GCS = getattr(_MAVLINK, "MAV_TYPE_GCS", 6)
MAV_AUTOPILOT_INVALID = getattr(_MAVLINK, "MAV_AUTOPILOT_INVALID", 8)
MAV_MISSION_TYPE_FENCE = getattr(_MAVLINK, "MAV_MISSION_TYPE_FENCE", 1)
MAV_MISSION_ACCEPTED = getattr(_MAVLINK, "MAV_MISSION_ACCEPTED", 0)
MAV_FRAME_GLOBAL_INT = getattr(_MAVLINK, "MAV_FRAME_GLOBAL_INT", 5)
MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION = getattr(
    _MAVLINK, "MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION", 5001
)
MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION = getattr(
    _MAVLINK, "MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION", 5002
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from follow_me.blackbox import (  # noqa: E402
    assert_no_forbidden_geo_keys,
    atomic_write_pairs,
    check_distinct_output_paths,
    filter_capture_frames_for_strip,
    validate_output_destination,
)
from follow_me.companion import CompanionFix, companion_estimate, offset_estimate  # noqa: E402
from follow_me.context import Conditions, WeatherReport  # noqa: E402
from follow_me.controller import Command, Detection  # noqa: E402
from follow_me.council import Council  # noqa: E402
from follow_me.fusion import Reading  # noqa: E402
from follow_me.geo import haversine_m  # noqa: E402
from follow_me.mode import Mode, ModeMachine  # noqa: E402
from follow_me.motion import Pose  # noqa: E402
from follow_me.places import Place, active_places, combined_attention  # noqa: E402
from follow_me.range_only import rssi_to_range, tof_range  # noqa: E402
from follow_me.safety_supervisor import SafetyEnvelope, SafetySupervisor, point_in_polygon  # noqa: E402
from follow_me.sources import camera_estimate, estimate_to_detection  # noqa: E402
from follow_me.sitl_bridge import (  # noqa: E402
    AltitudeRefreshTransport,
    LinkImpairmentTransport,
    MAVLINK_IFLAG_SIGNED,
    MAV_BATTERY_CHARGE_STATE_CRITICAL,
    MAV_BATTERY_CHARGE_STATE_LOW,
    MAV_BATTERY_CHARGE_STATE_OK,
    MAV_CMD_DO_SET_MODE,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_REQUEST_MESSAGE,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_FRAME_BODY_FRD,
    MAV_PARAM_TYPE_INT16,
    MAV_PARAM_TYPE_INT32,
    MAV_PARAM_TYPE_INT8,
    MAV_PARAM_TYPE_REAL32,
    MAV_PROTOCOL_CAPABILITY_MAVLINK2,
    MAV_PROTOCOL_CAPABILITY_MISSION_FENCE,
    MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED,
    MAV_SENSOR_ROTATION_PITCH_270,
    MAV_SYS_STATUS_SENSOR_PROXIMITY,
    MavlinkAdapter,
    MavlinkError,
    MavlinkSigning,
    MSG_ATTITUDE,
    MSG_AUTOPILOT_VERSION,
    MSG_BATTERY_STATUS,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_DISTANCE_SENSOR,
    MSG_EKF_STATUS_REPORT,
    MSG_EXTENDED_SYS_STATE,
    MSG_FENCE_STATUS,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HOME_POSITION,
    MSG_NAV_CONTROLLER_OUTPUT,
    MSG_OBSTACLE_DISTANCE,
    MSG_PARAM_REQUEST_READ,
    MSG_PARAM_VALUE,
    MSG_POWER_STATUS,
    MSG_SERVO_OUTPUT_RAW,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MSG_SETUP_SIGNING,
    MSG_STATUSTEXT,
    MSG_SYSTEM_TIME,
    MSG_SYS_STATUS,
    MSG_VFR_HUD,
    MSG_VIBRATION,
    OBSTACLE_DISTANCE_BINS,
    OBSTACLE_DISTANCE_UNKNOWN_CM,
    RecordingTransport,
    ReplayTransport,
    SYNTHETIC_ALTITUDE_COMPID,
    TYPE_MASK_VELOCITY_YAW_RATE,
    UdpTransport,
    decode_frame,
    dumps_capture_json,
    encode_command_long,
    encode_heartbeat,
    encode_local_position_ned,
    encode_setup_signing,
    encode_statustext,
    export_capture_dict,
    iter_wire_packets,
    loads_capture_envelope,
    loads_capture_json,
)

@dataclass(frozen=True)
class SitlProfile:
    name: str
    tag: str
    commit: str
    sha256: str
    default_root: str
    # ArduPilot Copter 4.6+ emits type-specific breach text ("Max alt/Circle/Polygon fence breached")
    # and a "Fence breach cleared" STATUSTEXT in ArduCopter/fence.cpp; Copter 4.5.x emits generic
    # "Fence Breached" and reports breach clearing via FENCE_STATUS.breach_status == 0 + DataFlash log.
    fence_breach_type_in_statustext: bool = True
    fence_clear_statustext: bool = True
    expected_fw_version: tuple[int, int, int] = (4, 6, 3)


DEFAULT_PROFILE = "copter-4.6.3"
SITL_PROFILES: dict[str, SitlProfile] = {
    "copter-4.6.3": SitlProfile(
        name="copter-4.6.3",
        tag="Copter-4.6.3",
        commit="92b0cd788ec29406f26c6f9c31d5ceedbd1cc538",
        sha256="373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f",
        default_root="/tmp/ardupilot-sitl",
        fence_breach_type_in_statustext=True,
        fence_clear_statustext=True,
        expected_fw_version=(4, 6, 3),
    ),
    "copter-4.5.7": SitlProfile(
        name="copter-4.5.7",
        tag="Copter-4.5.7",
        commit="2a3dc4b7bf2507120f7378a7b2fde73185e0c325",
        sha256="22ebd264c5e1f565f4d7d88699be85c060e70248f21baf4c570d01ec46187b4a",
        default_root="/tmp/ardupilot-sitl-45",
        fence_breach_type_in_statustext=False,
        fence_clear_statustext=False,
        expected_fw_version=(4, 5, 7),
    ),
}

PINNED_TAG = SITL_PROFILES[DEFAULT_PROFILE].tag
PINNED_COMMIT = SITL_PROFILES[DEFAULT_PROFILE].commit
PINNED_SHA256 = SITL_PROFILES[DEFAULT_PROFILE].sha256
PINNED_PYMAVLINK = "2.4.50"
DEFAULT_ROOT = SITL_PROFILES[DEFAULT_PROFILE].default_root
DEFAULT_VENV = "/tmp/sitl-venv"
HOME = "-35.363261,149.165230,584,353"
HOME_LAT = float(HOME.split(",")[0])
HOME_LON = float(HOME.split(",")[1])
INSTANCE = 55
TICK_S = 0.25
BOOT_TIMEOUT_S = 120.0
RC_HZ = 20.0
ALLOW_OTHER = os.environ.get("FOLLOW_ME_SITL_ALLOW_OTHER") == "1"
SCENARIOS = (
    "default",
    "fence",
    "altitude",
    "rc_loss",
    "gcs_loss",
    "combined",
    "polygon",
    "dynamic_rtl",
    "exclusion",
    "signed_rtl",
    "gnss_land",
    "link_recovery",
    "avoidance",
    "gps_land_escalation",
    "impaired_escalation",
    "health_gates",
    "param_audit_replay",
    "pilot_takeover_actuator",
)
EXPORT_CAPABLE_SCENARIOS = ("param_audit_replay", "pilot_takeover_actuator")

FENCE_RADIUS_M = 30.0
FENCE_MARGIN_M = 2.0
FENCE_ALT_MAX_M = 30.0
ALT_FENCE_ALT_MAX_M = 12.0
FENCE_ACTION_RTL_AND_LAND = 1
FENCE_TYPE_ALT_MAX = 1
FENCE_TYPE_CIRCLE = 2
FENCE_BREACH_MAXALT = 2
FENCE_BREACH_BOUNDARY = 3
FENCE_RTL_ALT_CM = 500
FENCE_RTL_SPEED_CM_S = 500
FENCE_AVOID_ENABLE = 0
FENCE_RTL_CONE_SLOPE = 3
AUTOPILOT_COMPONENT = 1
FENCE_SUPERVISOR_RADIUS_M = 500.0
ALT_FENCE_SUPERVISOR_ALT_M = 50.0

FAILSAFE_SCENARIOS = ("rc_loss", "gcs_loss")
ARMING_CHECK_ALL = 1
FS_THR_ENABLE_RTL = 1
FS_THR_VALUE = 975
RC_FS_TIMEOUT_S = 1.0
FS_GCS_ENABLE_RTL = 1
FS_GCS_TIMEOUT_S = 2.0
FAILSAFE_SUPERVISOR_RADIUS_M = 500.0
FAILSAFE_SUPERVISOR_ALT_M = 50.0
FAILSAFE_RESPONSE_LIMIT_S = {"rc_loss": 6.0, "gcs_loss": 8.0}
FAILSAFE_MARKER = {"rc_loss": "radio failsafe", "gcs_loss": "gcs failsafe"}

HOME_HEADING_DEG = float(HOME.split(",")[3])
FENCE_TYPE_ALT_AND_CIRCLE = FENCE_TYPE_ALT_MAX | FENCE_TYPE_CIRCLE
BATT_MONITOR_ANALOG_VOLT_CURR = 4
BATT_FS_LOW_ACT_RTL = 2
BATT_LOW_TIMER_S = 1.0
BATT_LOW_VOLT = 10.5
BATT_ARM_VOLT = 11.2
COMBINED_LOW_ARM_TEST_VOLT = 10.8
COMBINED_NOMINAL_VOLT = 12.6
COMBINED_FAILSAFE_VOLT = 9.8
COMBINED_RTL_ALT_FINAL_CM = 0
COMBINED_RTL_LOIT_TIME_MS = 0
COMBINED_RTL_RESPONSE_LIMIT_S = 6.0
COMBINED_DISARM_LIMIT_S = 45.0
COMBINED_HEADING_TOL_DEG = 5.0
COMBINED_TOUCHDOWN_MIN_ALT_M = -0.5
COMBINED_TOUCHDOWN_ALT_M = 0.25
COMBINED_HOME_RADIUS_M = 1.5

FENCE_TYPE_POLYGON = 4
FENCE_MITIGATE_RTL = 1
MAX_STARTUP_FRAMING_ERRORS = 5
SR1_EXT_STAT_HZ = 2
POLYGON_HALF_EXTENT_M = 25.0
POLYGON_VERTICES_EN: tuple[tuple[float, float], ...] = (
    (-POLYGON_HALF_EXTENT_M, -POLYGON_HALF_EXTENT_M),
    (POLYGON_HALF_EXTENT_M, -POLYGON_HALF_EXTENT_M),
    (POLYGON_HALF_EXTENT_M, POLYGON_HALF_EXTENT_M),
    (-POLYGON_HALF_EXTENT_M, POLYGON_HALF_EXTENT_M),
)
POLYGON_SUPERVISOR_RADIUS_M = 500.0
POLYGON_SUPERVISOR_ALT_M = 50.0

DYNAMIC_RTL_WIND_SPD_MPS = 3.0
DYNAMIC_RTL_WIND_DIR_DEG = 90.0
DYNAMIC_RTL_WIND_TURB = 1.0
DYNAMIC_RTL_DEAD_RECKON_S = 2.0
DYNAMIC_RTL_RETURN_HOME_S = 6.0
DYNAMIC_RTL_TURN_DURATION_S = 8.0
DYNAMIC_RTL_STOP_DURATION_S = 3.0
DYNAMIC_RTL_RIDER_RADIUS_M = 12.0
DYNAMIC_RTL_TURN_DEG = 80.0
DYNAMIC_RTL_MIN_YAW_RATE_RPS = 0.05
DYNAMIC_RTL_MIN_YAW_CHANGE_DEG = 20.0
DYNAMIC_RTL_MIN_MOTION_M = 2.0
DYNAMIC_RTL_ACK_LIMIT_S = 3.0
DYNAMIC_RTL_RTL_RESPONSE_LIMIT_S = 6.0
DYNAMIC_RTL_DISARM_LIMIT_S = 45.0
DYNAMIC_RTL_HOME_RADIUS_M = 2.0

EXCLUSION_INCLUSION_HALF_EXTENT_M = 40.0
EXCLUSION_INCLUSION_VERTICES_EN: tuple[tuple[float, float], ...] = (
    (-EXCLUSION_INCLUSION_HALF_EXTENT_M, -EXCLUSION_INCLUSION_HALF_EXTENT_M),
    (EXCLUSION_INCLUSION_HALF_EXTENT_M, -EXCLUSION_INCLUSION_HALF_EXTENT_M),
    (EXCLUSION_INCLUSION_HALF_EXTENT_M, EXCLUSION_INCLUSION_HALF_EXTENT_M),
    (-EXCLUSION_INCLUSION_HALF_EXTENT_M, EXCLUSION_INCLUSION_HALF_EXTENT_M),
)
EXCLUSION_ZONE_VERTICES_EN: tuple[tuple[float, float], ...] = (
    (-10.0, 12.0),
    (10.0, 12.0),
    (10.0, 24.0),
    (-10.0, 24.0),
)
EXCLUSION_OUTER_CLEARANCE_M = 35.0
EXCLUSION_SUPERVISOR_RADIUS_M = 500.0
EXCLUSION_SUPERVISOR_ALT_M = 50.0

# Synthetic non-secret test key for loopback SITL MAVLink 2 signing verification only.
SIGNED_RTL_TEST_KEY = bytes(range(1, 33))
SIGNED_RTL_ALT_TEST_KEY = bytes([9] * 32)
SIGNED_RTL_LINK_ID = 2
SIGNED_RTL_GCS_LINK_ID = 3
SIGNED_RTL_MAX_TRANSITION_SIG_ERRORS = 40
SIGNED_RTL_CLOSE_CAMERA_GATE_M = 9.0
SIGNED_RTL_DEAD_RECKON_S = 2.0
SIGNED_RTL_RETURN_HOME_S = 6.0
SIGNED_RTL_MIN_MOTION_M = 2.0
SIGNED_RTL_ACK_LIMIT_S = 3.0
SIGNED_RTL_RTL_RESPONSE_LIMIT_S = 6.0
SIGNED_RTL_DISARM_LIMIT_S = 45.0
SIGNED_RTL_HOME_RADIUS_M = 2.0

FS_EKF_ACTION_LAND = 1
FS_EKF_ACTION_ALTHOLD = 2
FS_EKF_THRESH_DEFAULT = 0.8
EXTENDED_SYS_STATE_INTERVAL_US = 500_000
GNSS_LAND_MIN_MOTION_M = 2.0
GNSS_LAND_GPS_LOSS_LIMIT_S = 3.0
GNSS_LAND_EKF_RESPONSE_LIMIT_S = 15.0
GNSS_LAND_DISARM_LIMIT_S = 45.0
GNSS_LAND_PLACE_CAMERA_FACTOR = 0.25

FENCE_ACTION_BRAKE = 4
LINK_RECOVERY_FENCE_RADIUS_M = 15.0
LINK_RECOVERY_BATT_LOW_VOLT = 10.8
LINK_RECOVERY_BATT_CRT_VOLT = 10.0
LINK_RECOVERY_BATT_FS_CRT_ACT_LAND = 1
LINK_RECOVERY_BATT_LOW_TEST_VOLT = 10.4
LINK_RECOVERY_BATT_CRT_TEST_VOLT = 9.6
LINK_RECOVERY_SOFTWARE_MIN_VOLT = 10.6
LINK_RECOVERY_SEED = 404
LINK_RECOVERY_INBOUND_DROP = 0.15
LINK_RECOVERY_OUTBOUND_DROP = 0.15
LINK_RECOVERY_INBOUND_REORDER = 0.05
# ArduPilot streams HEARTBEAT at a fixed 1 Hz (~1.005 s period), so default
# stale_after_s=2.0 s has zero margin for even one dropped/reordered HEARTBEAT.
# Phase 2 uses 4.5 s (tolerating up to 3 lost 1 Hz heartbeats under 15% drop +
# 5% signed-reorder loss), then restores 2.0 s before the short and long blackouts.
LINK_RECOVERY_IMPAIRED_STALE_AFTER_S = 4.5
LINK_RECOVERY_SHORT_BLACKOUT_S = 0.7
LINK_RECOVERY_LONG_BLACKOUT_S = 2.6
LINK_RECOVERY_MIN_MOTION_M = 2.0
LINK_RECOVERY_ACK_LIMIT_S = 4.0
LINK_RECOVERY_BATT_RESPONSE_LIMIT_S = 6.0
LINK_RECOVERY_DISARM_LIMIT_S = 45.0

FENCE_ACTION_REPORT_ONLY = 0
FENCE_MITIGATE_NONE = 1
AVOID_ENABLE_PROXIMITY = 2
AVOID_MARGIN_M = 4.0
AVOID_BEHAVE_STOP = 1
PRX1_TYPE_MAVLINK = 2
RNGFND1_TYPE_SITL = 100
RNGFND1_MIN_CM = 20
RNGFND1_MAX_CM = 5000
DISTANCE_SENSOR_INTERVAL_US = 200_000
AVOIDANCE_FENCE_RADIUS_M = 15.0
AVOIDANCE_WALL_ALONG_M = 10.0
AVOIDANCE_WALL_MIN_ADVANCE_M = 2.0
AVOIDANCE_WALL_MAX_ALONG_M = 8.5
AVOIDANCE_WALL_SETTLE_MAX_ALONG_M = 7.5
AVOIDANCE_CLIMB_TARGET_AGL_M = 7.0
AVOIDANCE_DESCENT_TARGET_AGL_M = 5.2
AVOIDANCE_MIN_CLIMB_DELTA_M = 1.5
AVOIDANCE_ACK_LIMIT_S = 4.0
AVOIDANCE_DISARM_LIMIT_S = 45.0
AVOIDANCE_MAX_TILT_DEG = 45.0

GPS_LAND_ESC_KEY_A = hashlib.sha256(b"follow-me-sitl-wave5-key-a-synthetic").digest()
GPS_LAND_ESC_KEY_B = hashlib.sha256(b"follow-me-sitl-wave5-key-b-synthetic").digest()
GPS_LAND_ESC_MIN_MOTION_M = 2.0
GPS_LAND_ESC_GPS_LOSS_LIMIT_S = 3.0
GPS_LAND_ESC_ACK_LIMIT_S = 3.0
GPS_LAND_ESC_LAND_MODE_LIMIT_S = 4.0
GPS_LAND_ESC_DISARM_LIMIT_S = 35.0
GPS_LAND_ESC_MAX_TILT_DEG = 45.0

IMPAIRED_ESC_KEY = hashlib.sha256(b"follow-me-sitl-wave6-impaired-esc-synthetic").digest()
IMPAIRED_ESC_SEED = 606
IMPAIRED_ESC_RETRY_INTERVAL_S = 0.5
IMPAIRED_ESC_MAX_ATTEMPTS = 5
IMPAIRED_ESC_MIN_MOTION_M = 2.0
IMPAIRED_ESC_RTL_RESPONSE_LIMIT_S = 5.0
IMPAIRED_ESC_GPS_LOSS_LIMIT_S = 3.0
IMPAIRED_ESC_LAND_MODE_LIMIT_S = 4.0
IMPAIRED_ESC_DISARM_LIMIT_S = 35.0

HEALTH_GATES_BATT_CAPACITY_MAH = 500
HEALTH_GATES_BATT_LOW_VOLT = 10.8
HEALTH_GATES_BATT_CRT_VOLT = 10.0
HEALTH_GATES_BATT_LOW_TEST_VOLT = 10.4
HEALTH_GATES_BATT_CRT_TEST_VOLT = 9.6
HEALTH_GATES_BATT_NOMINAL_VOLT = 12.6
HEALTH_GATES_VIB_MOT_MAX_HZ = 120.0
HEALTH_GATES_VIB_ACC_RND_MPS2 = 5.0
HEALTH_GATES_VIB_TARGET_MPS2 = 2.0
HEALTH_GATES_EKF_MAX_VAR = 0.5
HEALTH_GATES_BATT_INTERVAL_US = 500_000
HEALTH_GATES_EKF_INTERVAL_US = 200_000
HEALTH_GATES_VIB_INTERVAL_US = 200_000
HEALTH_GATES_DISARM_LIMIT_S = 45.0

PARAM_AUDIT_REPLAY_VFR_INTERVAL_US = 200_000
PARAM_AUDIT_REPLAY_PWR_INTERVAL_US = 500_000
PARAM_AUDIT_REPLAY_DISARM_LIMIT_S = 45.0
PARAM_AUDIT_REPLAY_LOW_SATS = 7
PARAM_AUDIT_REPLAY_NOMINAL_SATS = 10
PARAM_AUDIT_REPLAY_HIGH_ACC_M = 3.5
PARAM_AUDIT_REPLAY_NOMINAL_ACC_M = 0.3
PARAM_AUDIT_REPLAY_AUDIT_NAMES = (
    "ARMING_CHECK",
    "FENCE_ENABLE",
    "FENCE_RADIUS",
    "FS_THR_ENABLE",
    "FS_GCS_ENABLE",
    "SIM_GPS_NUMSATS",
    "SIM_GPS_ACC",
)
PARAM_AUDIT_REPLAY_VALID_TYPES = (
    MAV_PARAM_TYPE_INT8,
    MAV_PARAM_TYPE_INT16,
    MAV_PARAM_TYPE_INT32,
    MAV_PARAM_TYPE_REAL32,
)

PILOT_TAKEOVER_FLTMODE_CH = 5
PILOT_TAKEOVER_FLTMODE1_LOITER = 5
PILOT_TAKEOVER_FLTMODE4_GUIDED = 4
PILOT_TAKEOVER_PWM_LOITER = 1165
PILOT_TAKEOVER_PWM_GUIDED = 1500
PILOT_TAKEOVER_NAV_INTERVAL_US = 500_000
PILOT_TAKEOVER_SYSTIME_INTERVAL_US = 1_000_000
PILOT_TAKEOVER_REQUIRED_CAPS = (
    MAV_PROTOCOL_CAPABILITY_MAVLINK2
    | MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
    | MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
)
PILOT_TAKEOVER_ENGINE_FAIL_MOTOR = 0
PILOT_TAKEOVER_ENGINE_MUL = 0.50
PILOT_TAKEOVER_SATURATION_US = 1850
PILOT_TAKEOVER_DISARM_LIMIT_S = 45.0

PARAM_LINES = (
    "SERIAL0_PROTOCOL 2",
    "SERIAL1_PROTOCOL 2",
    "SERIAL2_PROTOCOL 2",
    "SR0_POSITION 5",
    "SR0_EXT_STAT 2",
    "SR0_EXTRA1 2",
    "SR0_EXTRA2 5",
    "SR0_EXTRA3 2",
    "SR1_POSITION 10",
    "SR1_RC_CHAN 10",
    "SR1_EXTRA1 2",
    "WPNAV_ACCEL 3000",
    "WPNAV_ACCEL_C 3000",
    "PSC_JERK_XY 500",
    "PSC_VELXY_P 12",
    "ARMING_CHECK 0",
    "FS_THR_ENABLE 0",
    "FS_GCS_ENABLE 0",
    "FS_OPTIONS 0",
    "FENCE_ENABLE 0",
    "FLTMODE_CH 0",
    "SYSID_MYGCS 255",
    "GUID_TIMEOUT 5",
)

# Additive fence scenarios only; PARAM_LINES (including FENCE_ENABLE 0) stays the
# default gate's exact base. FENCE_ENABLE 0 is removed, never duplicated, and one
# FENCE_ENABLE 1 plus the common block is appended. AVOID_ENABLE=0 removes
# GUIDED's fence velocity limiting so a commanded setpoint crosses the boundary
# instead of stopping at its margin. FENCE_ACTION 1 is ArduPilot's RTL_AND_LAND:
# RTL succeeds in these scenarios, so no landing outcome is implied.
FENCE_COMMON_PARAM_LINES = (
    "FENCE_ENABLE 1",
    f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
    f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
    f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
    "FENCE_AUTOENABLE 0",
    f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
    f"RTL_ALT {FENCE_RTL_ALT_CM}",
    f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
    f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
)

FENCE_SCENARIO_PARAM_LINES = {
    "fence": (f"FENCE_TYPE {FENCE_TYPE_CIRCLE}", f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}"),
    "altitude": (f"FENCE_TYPE {FENCE_TYPE_ALT_MAX}", f"FENCE_ALT_MAX {ALT_FENCE_ALT_MAX_M:.0f}"),
}

# Failsafe scenarios replace the default's ARMING_CHECK 0 and both disabled
# failsafes with an all-checks arm and exactly one enabled failsafe; the other
# failsafe stays disabled. FS_OPTIONS stays 0. RC_FS_TIMEOUT is ArduPilot's
# no-pulse timeout; SIM_RC_FAIL is switched at runtime, so its boot value stays 0.
FAILSAFE_BASE_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0")
    )
    + (f"ARMING_CHECK {ARMING_CHECK_ALL}",)
)
FAILSAFE_SCENARIO_PARAM_LINES = {
    "rc_loss": (
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        "FS_GCS_ENABLE 0",
    ),
    "gcs_loss": (
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        "FS_THR_ENABLE 0",
    ),
}

# Combined scenario enables ARMING_CHECK, circle + altitude fences, RC-loss,
# GCS-loss, and low-battery RTL concurrently on the same default base, with
# RTL_ALT_FINAL 0 and RTL_LOIT_TIME 0 so RTL proceeds directly through descent,
# touchdown, and auto-disarm.
COMBINED_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"BATT_FS_LOW_ACT {BATT_FS_LOW_ACT_RTL}",
        f"BATT_LOW_TIMER {BATT_LOW_TIMER_S:g}",
        f"BATT_LOW_VOLT {BATT_LOW_VOLT:g}",
        f"BATT_ARM_VOLT {BATT_ARM_VOLT:g}",
    )
)

# Polygon inclusion fence scenario: enables ARMING_CHECK 1, polygon-only
# FENCE_TYPE 4, FENCE_ACTION 1 (RTL_AND_LAND), AVOID_ENABLE 0, and SR1_EXT_STAT 2
# so FENCE_STATUS and SYS_STATUS stream directly to MavlinkAdapter over serial1.
POLYGON_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_POLYGON}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Dynamic wind + turning/stopping follow + dropout mission-RTL scenario: enables
# ARMING_CHECK 1, circle + altitude fences, RC/GCS failsafes, SR1_EXT_STAT 2, and
# SITL wind/turbulence, with RTL_ALT_FINAL 0 / RTL_LOIT_TIME 0 for touchdown/disarm.
DYNAMIC_RTL_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
        f"SIM_WIND_SPD {DYNAMIC_RTL_WIND_SPD_MPS:g}",
        f"SIM_WIND_DIR {DYNAMIC_RTL_WIND_DIR_DEG:g}",
        f"SIM_WIND_TURB {DYNAMIC_RTL_WIND_TURB:g}",
    )
)

# Multi-polygon exclusion fence scenario reuses the polygon-only fence base
# with ARMING_CHECK 1 and SR1_EXT_STAT 2.
EXCLUSION_PARAM_LINES = POLYGON_PARAM_LINES

# Signed MAVLink 2 + multi-sensor follow + dropout mission-RTL scenario:
# enables ARMING_CHECK 1, circle + altitude fences, RC/GCS failsafes,
# SR1_EXT_STAT 2, and RTL touchdown/auto-disarm parameters.
SIGNED_RTL_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Global GNSS + place-profile follow + GPS-loss / EKF-LAND failsafe scenario.
GNSS_LAND_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"FS_EKF_ACTION {FS_EKF_ACTION_LAND}",
        f"FS_EKF_THRESH {FS_EKF_THRESH_DEFAULT:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Signed RF impairment + FENCE_ACTION BRAKE recovery + two-tier battery RTL->LAND scenario.
LINK_RECOVERY_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_BRAKE}",
        f"FENCE_RADIUS {LINK_RECOVERY_FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"BATT_FS_LOW_ACT {BATT_FS_LOW_ACT_RTL}",
        f"BATT_LOW_TIMER {BATT_LOW_TIMER_S:g}",
        f"BATT_LOW_VOLT {LINK_RECOVERY_BATT_LOW_VOLT:g}",
        f"BATT_ARM_VOLT {BATT_ARM_VOLT:g}",
        f"BATT_FS_CRT_ACT {LINK_RECOVERY_BATT_FS_CRT_ACT_LAND}",
        f"BATT_CRT_VOLT {LINK_RECOVERY_BATT_CRT_VOLT:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Proximity obstacle avoidance + downward rangefinder AGL + Report-Only fence scenario.
AVOIDANCE_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_REPORT_ONLY}",
        f"FENCE_RADIUS {AVOIDANCE_FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {AVOID_ENABLE_PROXIMITY}",
        f"AVOID_MARGIN {AVOID_MARGIN_M:g}",
        f"AVOID_BEHAVE {AVOID_BEHAVE_STOP}",
        f"PRX1_TYPE {PRX1_TYPE_MAVLINK}",
        f"RNGFND1_TYPE {RNGFND1_TYPE_SITL}",
        f"RNGFND1_MIN_CM {RNGFND1_MIN_CM}",
        f"RNGFND1_MAX_CM {RNGFND1_MAX_CM}",
        f"RNGFND1_ORIENT {MAV_SENSOR_ROTATION_PITCH_270}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Signed key rotation + camera/weather/bystander follow + active GPS-loss LAND escalation scenario.
GPS_LAND_ESCALATION_PARAM_LINES = GNSS_LAND_PARAM_LINES

# Signed reliable ACK- & mode-confirmed bounded escalation retry scenario.
IMPAIRED_ESCALATION_PARAM_LINES = GNSS_LAND_PARAM_LINES

# Health telemetry & SafetySupervisor gates scenario: keeps SR1_EXTRA3 absent/0
# (explicitly requests IDs 147, 193, 241, 245 via MAV_CMD_SET_MESSAGE_INTERVAL),
# uses report-only battery thresholds (BATT_FS_LOW_ACT=0, BATT_FS_CRT_ACT=0) so
# BATTERY_STATUS transitions OK -> LOW -> CRITICAL in GUIDED hover, and sets
# FS_EKF_ACTION=2 (AltHold) / FS_EKF_THRESH=0.8 so pre-arm EKF checks remain active
# while ArduCopter cannot autonomously switch GUIDED -> LAND on SIM_GPS_DISABLE=1
# (note: ArduCopter FS_EKF_ACTION=0 falls through to default: LAND in ekf_check.cpp),
# giving falsifiable causal attribution that SafetySupervisor drove GUIDED -> LAND.
HEALTH_GATES_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"BATT_CAPACITY {HEALTH_GATES_BATT_CAPACITY_MAH}",
        "BATT_FS_LOW_ACT 0",
        "BATT_FS_CRT_ACT 0",
        f"BATT_LOW_TIMER {BATT_LOW_TIMER_S:g}",
        f"BATT_LOW_VOLT {HEALTH_GATES_BATT_LOW_VOLT:g}",
        f"BATT_CRT_VOLT {HEALTH_GATES_BATT_CRT_VOLT:g}",
        f"BATT_ARM_VOLT {BATT_ARM_VOLT:g}",
        f"FS_EKF_ACTION {FS_EKF_ACTION_ALTHOLD}",
        f"FS_EKF_THRESH {FS_EKF_THRESH_DEFAULT:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Param audit, GNSS/board-voltage gates, decision audit trail & black-box wire capture/replay
# scenario: keeps SR1_EXTRA2 and SR1_EXTRA3 absent/0 across ALL scenarios and requests
# VFR_HUD (74), POWER_STATUS (125), and EXTENDED_SYS_STATE (245) explicitly on serial1.
PARAM_AUDIT_REPLAY_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line not in ("ARMING_CHECK 0", "FS_THR_ENABLE 0", "FS_GCS_ENABLE 0", "FENCE_ENABLE 0")
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)

# Scenario #18 (`pilot_takeover_actuator`): enables FLTMODE_CH 5 with FLTMODE1=5 (LOITER)
# and FLTMODE4=4 (GUIDED), keeps SR1_RC_CHAN 10 (SERVO_OUTPUT_RAW streamed) and leaves
# SR1_EXTRA2/SR1_EXTRA3 absent (0); explicitly requests AUTOPILOT_VERSION (148),
# NAV_CONTROLLER_OUTPUT (62), SYSTEM_TIME (2), and EXTENDED_SYS_STATE (245) on serial1.
PILOT_TAKEOVER_ACTUATOR_PARAM_LINES = (
    tuple(
        line
        for line in PARAM_LINES
        if line
        not in (
            "ARMING_CHECK 0",
            "FS_THR_ENABLE 0",
            "FS_GCS_ENABLE 0",
            "FENCE_ENABLE 0",
            "FLTMODE_CH 0",
        )
    )
    + (
        f"ARMING_CHECK {ARMING_CHECK_ALL}",
        "FENCE_ENABLE 1",
        f"FENCE_TYPE {FENCE_TYPE_ALT_AND_CIRCLE}",
        f"FENCE_ACTION {FENCE_ACTION_RTL_AND_LAND}",
        f"FENCE_RADIUS {FENCE_RADIUS_M:.0f}",
        f"FENCE_MARGIN {FENCE_MARGIN_M:.0f}",
        f"FENCE_ALT_MAX {FENCE_ALT_MAX_M:.0f}",
        "FENCE_AUTOENABLE 0",
        f"AVOID_ENABLE {FENCE_AVOID_ENABLE}",
        f"RTL_ALT {FENCE_RTL_ALT_CM}",
        f"RTL_ALT_FINAL {COMBINED_RTL_ALT_FINAL_CM}",
        f"RTL_LOIT_TIME {COMBINED_RTL_LOIT_TIME_MS}",
        f"RTL_SPEED {FENCE_RTL_SPEED_CM_S}",
        f"RTL_CONE_SLOPE {FENCE_RTL_CONE_SLOPE}",
        f"FS_THR_ENABLE {FS_THR_ENABLE_RTL}",
        f"FS_THR_VALUE {FS_THR_VALUE}",
        f"RC_FS_TIMEOUT {RC_FS_TIMEOUT_S:g}",
        f"FS_GCS_ENABLE {FS_GCS_ENABLE_RTL}",
        f"FS_GCS_TIMEOUT {FS_GCS_TIMEOUT_S:g}",
        f"FLTMODE_CH {PILOT_TAKEOVER_FLTMODE_CH}",
        f"FLTMODE1 {PILOT_TAKEOVER_FLTMODE1_LOITER}",
        f"FLTMODE4 {PILOT_TAKEOVER_FLTMODE4_GUIDED}",
        f"SR1_EXT_STAT {SR1_EXT_STAT_HZ}",
    )
)


def fence_expected(scenario: str) -> dict[str, float]:
    expected = {
        "FENCE_ENABLE": 1.0,
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
    }
    if scenario == "fence":
        expected.update({"FENCE_TYPE": float(FENCE_TYPE_CIRCLE), "FENCE_ALT_MAX": FENCE_ALT_MAX_M})
    elif scenario == "altitude":
        expected.update({"FENCE_TYPE": float(FENCE_TYPE_ALT_MAX), "FENCE_ALT_MAX": ALT_FENCE_ALT_MAX_M})
    else:
        raise ValueError(f"unknown fence scenario: {scenario}")
    return expected


def failsafe_expected(scenario: str) -> dict[str, float]:
    if scenario not in FAILSAFE_SCENARIOS:
        raise ValueError(f"unknown failsafe scenario: {scenario}")
    expected = {"ARMING_CHECK": float(ARMING_CHECK_ALL), "SYSID_MYGCS": 255.0}
    if scenario == "rc_loss":
        expected.update(
            {
                "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
                "FS_THR_VALUE": float(FS_THR_VALUE),
                "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
                "FS_GCS_ENABLE": 0.0,
            }
        )
    else:
        expected.update(
            {
                "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
                "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
                "FS_THR_ENABLE": 0.0,
            }
        )
    return expected


def combined_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "BATT_MONITOR": float(BATT_MONITOR_ANALOG_VOLT_CURR),
        "BATT_FS_LOW_ACT": float(BATT_FS_LOW_ACT_RTL),
        "BATT_LOW_TIMER": BATT_LOW_TIMER_S,
        "BATT_LOW_VOLT": BATT_LOW_VOLT,
        "BATT_ARM_VOLT": BATT_ARM_VOLT,
    }


def polygon_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_POLYGON),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def dynamic_rtl_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
        "SIM_WIND_SPD": DYNAMIC_RTL_WIND_SPD_MPS,
        "SIM_WIND_DIR": DYNAMIC_RTL_WIND_DIR_DEG,
        "SIM_WIND_TURB": DYNAMIC_RTL_WIND_TURB,
    }


def exclusion_expected() -> dict[str, float]:
    return polygon_expected()


def signed_rtl_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def gnss_land_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "FS_EKF_ACTION": float(FS_EKF_ACTION_LAND),
        "FS_EKF_THRESH": FS_EKF_THRESH_DEFAULT,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def link_recovery_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_BRAKE),
        "FENCE_RADIUS": LINK_RECOVERY_FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "BATT_MONITOR": float(BATT_MONITOR_ANALOG_VOLT_CURR),
        "BATT_FS_LOW_ACT": float(BATT_FS_LOW_ACT_RTL),
        "BATT_LOW_TIMER": BATT_LOW_TIMER_S,
        "BATT_LOW_VOLT": LINK_RECOVERY_BATT_LOW_VOLT,
        "BATT_ARM_VOLT": BATT_ARM_VOLT,
        "BATT_FS_CRT_ACT": float(LINK_RECOVERY_BATT_FS_CRT_ACT_LAND),
        "BATT_CRT_VOLT": LINK_RECOVERY_BATT_CRT_VOLT,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def avoidance_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_REPORT_ONLY),
        "FENCE_RADIUS": AVOIDANCE_FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(AVOID_ENABLE_PROXIMITY),
        "AVOID_MARGIN": AVOID_MARGIN_M,
        "AVOID_BEHAVE": float(AVOID_BEHAVE_STOP),
        "PRX1_TYPE": float(PRX1_TYPE_MAVLINK),
        "RNGFND1_TYPE": float(RNGFND1_TYPE_SITL),
        "RNGFND1_MIN_CM": float(RNGFND1_MIN_CM),
        "RNGFND1_MAX_CM": float(RNGFND1_MAX_CM),
        "RNGFND1_ORIENT": float(MAV_SENSOR_ROTATION_PITCH_270),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SYSID_MYGCS": 255.0,
        "FS_OPTIONS": 0.0,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def gps_land_escalation_expected() -> dict[str, float]:
    return gnss_land_expected()


def impaired_escalation_expected() -> dict[str, float]:
    return gnss_land_expected()


def health_gates_expected() -> dict[str, float]:
    expected = gnss_land_expected()
    expected.update(
        {
            "BATT_CAPACITY": float(HEALTH_GATES_BATT_CAPACITY_MAH),
            "BATT_FS_LOW_ACT": 0.0,
            "BATT_FS_CRT_ACT": 0.0,
            "BATT_LOW_TIMER": BATT_LOW_TIMER_S,
            "BATT_LOW_VOLT": HEALTH_GATES_BATT_LOW_VOLT,
            "BATT_CRT_VOLT": HEALTH_GATES_BATT_CRT_VOLT,
            "BATT_ARM_VOLT": BATT_ARM_VOLT,
            "FS_EKF_ACTION": float(FS_EKF_ACTION_ALTHOLD),
        }
    )
    return expected


def param_audit_replay_expected() -> dict[str, float]:
    return {
        "ARMING_CHECK": float(ARMING_CHECK_ALL),
        "FENCE_ENABLE": 1.0,
        "FENCE_TYPE": float(FENCE_TYPE_ALT_AND_CIRCLE),
        "FENCE_ACTION": float(FENCE_ACTION_RTL_AND_LAND),
        "FENCE_RADIUS": FENCE_RADIUS_M,
        "FENCE_MARGIN": FENCE_MARGIN_M,
        "FENCE_ALT_MAX": FENCE_ALT_MAX_M,
        "FENCE_AUTOENABLE": 0.0,
        "AVOID_ENABLE": float(FENCE_AVOID_ENABLE),
        "RTL_ALT": float(FENCE_RTL_ALT_CM),
        "RTL_ALT_FINAL": float(COMBINED_RTL_ALT_FINAL_CM),
        "RTL_LOIT_TIME": float(COMBINED_RTL_LOIT_TIME_MS),
        "RTL_SPEED": float(FENCE_RTL_SPEED_CM_S),
        "RTL_CONE_SLOPE": float(FENCE_RTL_CONE_SLOPE),
        "FS_THR_ENABLE": float(FS_THR_ENABLE_RTL),
        "FS_THR_VALUE": float(FS_THR_VALUE),
        "RC_FS_TIMEOUT": RC_FS_TIMEOUT_S,
        "FS_GCS_ENABLE": float(FS_GCS_ENABLE_RTL),
        "FS_GCS_TIMEOUT": FS_GCS_TIMEOUT_S,
        "SR1_EXT_STAT": float(SR1_EXT_STAT_HZ),
    }


def pilot_takeover_actuator_expected() -> dict[str, float]:
    expected = param_audit_replay_expected()
    expected.update(
        {
            "FLTMODE_CH": float(PILOT_TAKEOVER_FLTMODE_CH),
            "FLTMODE1": float(PILOT_TAKEOVER_FLTMODE1_LOITER),
            "FLTMODE4": float(PILOT_TAKEOVER_FLTMODE4_GUIDED),
        }
    )
    return expected


def param_lines(scenario: str) -> tuple[str, ...]:
    if scenario == "default":
        return PARAM_LINES
    if scenario == "combined":
        return COMBINED_PARAM_LINES
    if scenario == "polygon":
        return POLYGON_PARAM_LINES
    if scenario == "dynamic_rtl":
        return DYNAMIC_RTL_PARAM_LINES
    if scenario == "exclusion":
        return EXCLUSION_PARAM_LINES
    if scenario == "signed_rtl":
        return SIGNED_RTL_PARAM_LINES
    if scenario == "gnss_land":
        return GNSS_LAND_PARAM_LINES
    if scenario == "link_recovery":
        return LINK_RECOVERY_PARAM_LINES
    if scenario == "avoidance":
        return AVOIDANCE_PARAM_LINES
    if scenario == "gps_land_escalation":
        return GPS_LAND_ESCALATION_PARAM_LINES
    if scenario == "impaired_escalation":
        return IMPAIRED_ESCALATION_PARAM_LINES
    if scenario == "health_gates":
        return HEALTH_GATES_PARAM_LINES
    if scenario == "param_audit_replay":
        return PARAM_AUDIT_REPLAY_PARAM_LINES
    if scenario == "pilot_takeover_actuator":
        return PILOT_TAKEOVER_ACTUATOR_PARAM_LINES
    if scenario in FAILSAFE_SCENARIO_PARAM_LINES:
        return FAILSAFE_BASE_PARAM_LINES + FAILSAFE_SCENARIO_PARAM_LINES[scenario]
    if scenario not in FENCE_SCENARIO_PARAM_LINES:
        raise ValueError(f"unknown scenario: {scenario}")
    base = tuple(line for line in PARAM_LINES if line != "FENCE_ENABLE 0")
    return base + FENCE_COMMON_PARAM_LINES + FENCE_SCENARIO_PARAM_LINES[scenario]


def resolve_profile(
    profile_name: str | None = None,
    env: Mapping[str, str] | None = None,
) -> SitlProfile:
    """Resolve a pinned SITL profile from explicit CLI override or FOLLOW_ME_SITL_PROFILE."""
    if profile_name is not None:
        chosen = profile_name
    else:
        env_map = os.environ if env is None else env
        env_val = env_map.get("FOLLOW_ME_SITL_PROFILE")
        chosen = env_val if env_val else DEFAULT_PROFILE
    profile = SITL_PROFILES.get(chosen)
    if profile is None:
        expected = ", ".join(SITL_PROFILES)
        raise ValueError(f"unknown SITL profile: {chosen!r} (expected one of: {expected})")
    return profile


def resolve_sitl_paths(
    profile: SitlProfile,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, Path, Path, Path]:
    """Resolve (root, venv, ardupilot_root, binary) for the selected profile with env overrides."""
    env_map = os.environ if env is None else env
    root = Path(env_map.get("FOLLOW_ME_SITL_ROOT") or profile.default_root)
    venv = Path(env_map.get("FOLLOW_ME_SITL_VENV") or DEFAULT_VENV)
    ardupilot_root = Path(env_map.get("ARDUPILOT_ROOT") or str(root / "ardupilot"))
    binary = ardupilot_root / "build" / "sitl" / "bin" / "arducopter"
    return root, venv, ardupilot_root, binary


def build_exportable_live_audit(
    live_audit: Mapping[str, object],
    live_step_schedule: Sequence[tuple[float, Command]],
) -> dict[str, object]:
    """Return a JSON-safe copy of `live_audit` with capture-relative decision timestamps.

    Live `MavlinkAdapter` uses host `time.monotonic()` while `RecordingTransport`
    stores capture-relative `t_s >= 0`. Aligning exported `decisions[i].timestamp_s`
    to `live_step_schedule[i][0]` avoids leaking host uptime and guarantees exact
    offline replay parity via `follow_me.blackbox evaluate --schedule live-audit.json`.
    Fails closed if decisions are missing, truncated (`dropped_decisions != 0`),
    length-mismatched, or contain non-finite/negative/non-monotonic timestamps.
    """
    exported: dict[str, object] = json.loads(json.dumps(live_audit, allow_nan=False))
    if not isinstance(exported, dict):
        raise ValueError("live_audit must be a mapping")
    dropped = exported.get("dropped_decisions")
    if isinstance(dropped, bool) or not isinstance(dropped, int) or dropped != 0:
        raise ValueError("cannot align live_audit timestamps when dropped_decisions != 0")
    decisions = exported.get("decisions")
    if not isinstance(decisions, list):
        raise ValueError("live_audit must include a 'decisions' list")
    if len(decisions) != len(live_step_schedule):
        raise ValueError(
            f"live_audit decisions length ({len(decisions)}) != "
            f"live_step_schedule length ({len(live_step_schedule)})"
        )
    prev_t: float | None = None
    for idx, (dec, entry) in enumerate(zip(decisions, live_step_schedule)):
        if not isinstance(dec, dict):
            raise ValueError(f"live_audit decisions[{idx}] must be an object")
        step_t, _cmd = entry
        if isinstance(step_t, bool) or not isinstance(step_t, (int, float)):
            raise ValueError(f"live_step_schedule[{idx}] timestamp must be a finite number")
        try:
            t_val = float(step_t)
        except OverflowError as exc:
            raise ValueError(f"live_step_schedule[{idx}] timestamp overflows float") from exc
        if not math.isfinite(t_val) or t_val < 0.0:
            raise ValueError("capture step timestamp must be finite and non-negative")
        t_val = 0.0 if t_val == 0.0 else t_val
        if prev_t is not None and t_val < prev_t:
            raise ValueError(
                f"capture step timestamp {t_val} at index {idx} is earlier than previous {prev_t}"
            )
        prev_t = t_val
        dec["timestamp_s"] = t_val
    assert_no_forbidden_geo_keys(exported, _path="live_audit")
    return exported


def write_param_audit_replay_exports(
    *,
    captured_frames: Iterable[object],
    live_audit: Mapping[str, object],
    live_step_schedule: Sequence[tuple[float, Command]],
    profile: str,
    scenario: str = "param_audit_replay",
    capture_out: Path | None = None,
    capture_strip_global: bool = False,
    audit_out: Path | None = None,
) -> None:
    """Atomically write optional capture and safety-audit JSON files for export-capable scenarios."""
    if capture_strip_global and capture_out is None:
        raise ValueError("--capture-strip-global requires --capture-out")
    validated_cap = (
        validate_output_destination(capture_out, label="--capture-out")
        if capture_out is not None
        else None
    )
    validated_aud = (
        validate_output_destination(audit_out, label="--audit-out")
        if audit_out is not None
        else None
    )
    if validated_cap is not None and validated_aud is not None:
        check_distinct_output_paths(
            validated_cap,
            validated_aud,
            label_a="--capture-out",
            label_b="--audit-out",
        )
    writes: list[tuple[Path, str, str]] = []
    if validated_cap is not None:
        frames_tuple = tuple(captured_frames)
        if capture_strip_global:
            filtered = filter_capture_frames_for_strip(frames_tuple)  # type: ignore[arg-type]
            exported_cap = export_capture_dict(
                filtered.kept_frames,
                synthetic=True,
                strip_global_position_frames=True,
                metadata={"scenario": scenario, "profile": profile},
            )
            exported_cap["stripped_global_position_frames"] = (
                filtered.stripped_global_position_frames
            )
            cap_text = json.dumps(exported_cap, allow_nan=False, indent=2, sort_keys=True) + "\n"
            loads_capture_envelope(cap_text, max_frames=max(50_000, len(filtered.kept_frames)))
        else:
            cap_text = (
                dumps_capture_json(
                    frames_tuple,  # type: ignore[arg-type]
                    synthetic=True,
                    strip_global_position_frames=False,
                    metadata={"scenario": scenario, "profile": profile},
                    indent=2,
                )
                + "\n"
            )
        writes.append((validated_cap, cap_text, "--capture-out"))
    if validated_aud is not None:
        exported_audit = build_exportable_live_audit(live_audit, live_step_schedule)
        audit_text = json.dumps(exported_audit, allow_nan=False, indent=2, sort_keys=True) + "\n"
        writes.append((validated_aud, audit_text, "--audit-out"))
    if writes:
        atomic_write_pairs(writes)


def parse_args(
    argv: list[str],
    env: Mapping[str, str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", help="report path (default: <temp>/report.json)")
    parser.add_argument("--scenario", choices=SCENARIOS, default="default")
    parser.add_argument(
        "--profile",
        default=None,
        help=(
            "pinned ArduPilot SITL profile "
            f"(choices: {', '.join(SITL_PROFILES)}; overrides FOLLOW_ME_SITL_PROFILE; "
            f"default: {DEFAULT_PROFILE})"
        ),
    )
    parser.add_argument(
        "--capture-out",
        default=None,
        help=(
            "export follow-me-mavlink-capture/1 JSON (only with --scenario "
            "param_audit_replay or pilot_takeover_actuator; "
            "must be a non-symlink regular file distinct from --audit-out)"
        ),
    )
    parser.add_argument(
        "--capture-strip-global",
        action="store_true",
        help=(
            "apply fail-closed privacy/secret allowlist when writing --capture-out "
            "(strips 24/33/242, SETUP_SIGNING 256, AUTOPILOT_VERSION 148, SYSTEM_TIME 2, "
            "unknown/dialect & malformed frames; WARNING: stripping ID 24 GPS_RAW_INT removes "
            "GNSS telemetry, and stripping ID 148 AUTOPILOT_VERSION and ID 2 SYSTEM_TIME removes "
            "telemetry required for --require-firmware-capabilities and "
            "--max-system-time-rollback-ms in blackbox evaluate)"
        ),
    )
    parser.add_argument(
        "--audit-out",
        default=None,
        help=(
            "export follow-me-safety-audit/1 JSON (only with --scenario "
            "param_audit_replay or pilot_takeover_actuator; "
            "must be a non-symlink regular file distinct from --capture-out)"
        ),
    )
    args = parser.parse_args(argv)
    try:
        profile = resolve_profile(args.profile, env=env)
    except ValueError as exc:
        parser.error(str(exc))
    args.profile = profile.name
    if (
        args.capture_out is not None
        or args.capture_strip_global
        or args.audit_out is not None
    ) and args.scenario not in EXPORT_CAPABLE_SCENARIOS:
        parser.error(
            "--capture-out, --capture-strip-global, and --audit-out are only supported "
            "with --scenario param_audit_replay or pilot_takeover_actuator"
        )
    if args.capture_strip_global and args.capture_out is None:
        parser.error("--capture-strip-global requires --capture-out")
    validated_cap: Path | None = None
    validated_aud: Path | None = None
    if args.capture_out is not None:
        try:
            validated_cap = validate_output_destination(args.capture_out, label="--capture-out")
        except ValueError as exc:
            parser.error(str(exc))
    if args.audit_out is not None:
        try:
            validated_aud = validate_output_destination(args.audit_out, label="--audit-out")
        except ValueError as exc:
            parser.error(str(exc))
    if validated_cap is not None and validated_aud is not None:
        try:
            check_distinct_output_paths(
                validated_cap,
                validated_aud,
                label_a="--capture-out",
                label_b="--audit-out",
            )
        except ValueError as exc:
            parser.error(str(exc))
    return args


def fence_status_fields(msg: object) -> dict[str, int]:
    """Normalize one FENCE_STATUS message into report-safe integers."""
    return {
        "breach_status": int(getattr(msg, "breach_status", 0)),
        "breach_count": int(getattr(msg, "breach_count", 0)),
        "breach_type": int(getattr(msg, "breach_type", 0)),
        "breach_time_ms": int(getattr(msg, "breach_time", 0)),
    }


def is_fence_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "fence" in lowered and "breach" in lowered and not is_fence_cleared_text(text)


def is_maxalt_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "max alt" in lowered and "breach" in lowered


def param_mismatches(values: dict[str, float | None], expected: dict[str, float]) -> list[str]:
    mismatches: list[str] = []
    for name, want in expected.items():
        got = values.get(name)
        if got is None or not math.isfinite(got) or abs(got - want) > 0.01:
            mismatches.append(f"{name}={got!r} expected {want:g}")
    return mismatches


def fence_param_mismatches(values: dict[str, float | None], scenario: str) -> list[str]:
    return param_mismatches(values, fence_expected(scenario))


def failsafe_param_mismatches(values: dict[str, float | None], scenario: str) -> list[str]:
    return param_mismatches(values, failsafe_expected(scenario))


def combined_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, combined_expected())


def polygon_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, polygon_expected())


def dynamic_rtl_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, dynamic_rtl_expected())


def exclusion_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, exclusion_expected())


def signed_rtl_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, signed_rtl_expected())


def gnss_land_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, gnss_land_expected())


def link_recovery_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, link_recovery_expected())


def avoidance_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, avoidance_expected())


def gps_land_escalation_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, gps_land_escalation_expected())


def impaired_escalation_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, impaired_escalation_expected())


def health_gates_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, health_gates_expected())


def param_audit_replay_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, param_audit_replay_expected())


def pilot_takeover_actuator_param_mismatches(values: dict[str, float | None]) -> list[str]:
    return param_mismatches(values, pilot_takeover_actuator_expected())


def is_proximity_prearm_text(text: str) -> bool:
    lowered = text.lower()
    return "prx1" in lowered or "proximity" in lowered


def virtual_wall_obstacle_bins(
    pose: Pose,
    home_e: float,
    home_n: float,
    wall_heading_deg: float,
    wall_along_m: float,
    *,
    min_distance_cm: int = 20,
    max_distance_cm: int = 2500,
) -> tuple[list[int], float]:
    """Build 72-bin BODY_FRD OBSTACLE_DISTANCE distances (cm) for a vertical wall at `wall_along_m`.

    Returns `(distances_cm, perpendicular_distance_m)`.
    """
    wh = math.radians(wall_heading_deg)
    hx = math.sin(wh)
    hy = math.cos(wh)
    along = (pose.east - home_e) * hx + (pose.north - home_n) * hy
    perp_dist = wall_along_m - along
    bins = [OBSTACLE_DISTANCE_UNKNOWN_CM] * OBSTACLE_DISTANCE_BINS
    for idx in range(OBSTACLE_DISTANCE_BINS):
        ray_rad = math.radians(pose.heading_deg + idx * 5.0)
        cos_rel = math.sin(ray_rad) * hx + math.cos(ray_rad) * hy
        if cos_rel <= 0.15:
            continue
        if perp_dist <= 0.0:
            bins[idx] = min_distance_cm
            continue
        d_cm = int(round((perp_dist / cos_rel) * 100.0))
        if d_cm <= max_distance_cm:
            bins[idx] = max(min_distance_cm, d_cm)
    return bins, perp_dist


def is_ekf_failsafe_text(text: str) -> bool:
    lowered = text.lower()
    return "ekf failsafe" in lowered and "land" in lowered


def is_battery_low_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "is low" in lowered


def is_battery_critical_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "is critical" in lowered


def is_signing_armed_error_text(text: str) -> bool:
    lowered = text.lower()
    return "signing" in lowered and "armed" in lowered


def en_to_latlon(
    home_lat: float, home_lon: float, east_m: float, north_m: float
) -> tuple[float, float]:
    """Convert local (east_m, north_m) offsets around (home_lat, home_lon) to (lat, lon)."""
    dlat = north_m / 111320.0
    dlon = east_m / (111320.0 * math.cos(math.radians(home_lat)))
    return home_lat + dlat, home_lon + dlon


def is_polygon_breach_text(text: str) -> bool:
    lowered = text.lower()
    return "polygon" in lowered and "breach" in lowered


def is_fence_cleared_text(text: str) -> bool:
    return "fence breach cleared" in text.lower()


def dynamic_rider_position(
    elapsed_s: float,
    home_e: float,
    home_n: float,
    base_heading_deg: float,
    *,
    radius_m: float = DYNAMIC_RTL_RIDER_RADIUS_M,
    turn_duration_s: float = DYNAMIC_RTL_TURN_DURATION_S,
    total_turn_deg: float = DYNAMIC_RTL_TURN_DEG,
) -> tuple[float, float, bool]:
    """Deterministic turning-then-stopping rider path centered inside the 30 m fence.

    Returns `(east_m, north_m, stopped)`.
    """
    t = max(0.0, float(elapsed_s))
    stopped = t >= turn_duration_s
    frac = 1.0 if stopped else t / turn_duration_s
    bearing_rad = math.radians(base_heading_deg + total_turn_deg * frac)
    east = home_e + radius_m * math.sin(bearing_rad)
    north = home_n + radius_m * math.cos(bearing_rad)
    return east, north, stopped


def upload_fence_polygons(
    master,
    polygons: list[tuple[int, list[tuple[float, float]]]],
    *,
    timeout: float = 15.0,
) -> tuple[bool, list[int], int | None, list[str]]:
    """Upload one or more MAV_MISSION_TYPE_FENCE polygons (inclusion/exclusion)."""
    if not polygons:
        raise ValueError("at least one fence polygon is required")
    items: list[tuple[int, float, float, float]] = []
    for cmd_id, vertices_latlon in polygons:
        if cmd_id not in (
            MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
            MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION,
        ):
            raise ValueError(f"unsupported fence polygon command {cmd_id}")
        if len(vertices_latlon) < 3:
            raise ValueError("each fence polygon requires at least 3 vertices")
        vcount = float(len(vertices_latlon))
        for lat, lon in vertices_latlon:
            items.append((cmd_id, vcount, lat, lon))
    count = len(items)
    master.mav.mission_count_send(
        master.target_system,
        master.target_component,
        count,
        MAV_MISSION_TYPE_FENCE,
    )
    requested: list[int] = []
    ack_type: int | None = None
    statustexts: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = master.recv_msg()
        if msg is None:
            time.sleep(0.01)
            continue
        kind = msg.get_type()
        if kind in ("MISSION_REQUEST_INT", "MISSION_REQUEST"):
            if not _is_autopilot_msg(msg, master.target_system):
                continue
            mtype = getattr(msg, "mission_type", None)
            if mtype is None or int(mtype) != MAV_MISSION_TYPE_FENCE:
                continue
            seq = int(msg.seq)
            if not 0 <= seq < count:
                continue
            requested.append(seq)
            cmd_id, vcount, lat, lon = items[seq]
            master.mav.mission_item_int_send(
                master.target_system,
                master.target_component,
                seq,
                MAV_FRAME_GLOBAL_INT,
                cmd_id,
                0,
                0,
                vcount,
                0.0,
                0.0,
                0.0,
                int(round(lat * 1e7)),
                int(round(lon * 1e7)),
                0.0,
                MAV_MISSION_TYPE_FENCE,
            )
        elif kind == "MISSION_ACK":
            if not _is_autopilot_msg(msg, master.target_system):
                continue
            mtype = getattr(msg, "mission_type", None)
            if mtype is None or int(mtype) != MAV_MISSION_TYPE_FENCE:
                continue
            ack_type = int(msg.type)
            break
        elif kind == "STATUSTEXT":
            if _is_autopilot_msg(msg, master.target_system):
                statustexts.append(str(getattr(msg, "text", "")))
    ok = ack_type == MAV_MISSION_ACCEPTED and set(requested) == set(range(count))
    return ok, requested, ack_type, statustexts


def upload_inclusion_polygon(
    master,
    vertices_latlon: list[tuple[float, float]],
    *,
    timeout: float = 15.0,
) -> tuple[bool, list[int], int | None, list[str]]:
    """Upload a MAV_MISSION_TYPE_FENCE inclusion polygon before checked arming."""
    if len(vertices_latlon) < 3:
        raise ValueError("inclusion polygon requires at least 3 vertices")
    return upload_fence_polygons(
        master,
        [(MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, vertices_latlon)],
        timeout=timeout,
    )


def angular_diff_deg(a: float, b: float) -> float:
    """Smallest absolute angular difference in degrees on [0, 180]."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def is_battery_prearm_text(text: str) -> bool:
    lowered = text.lower()
    return "battery" in lowered and "minimum arming voltage" in lowered


def is_battery_failsafe_text(text: str) -> bool:
    lowered = text.lower()
    return "battery failsafe" in lowered


def is_disarming_text(text: str) -> bool:
    return "disarming motors" in text.lower()


def select_injection_frames(
    recent_frames: Iterable[tuple[int, int, int, bytes]],
    last_seq: int | None,
) -> tuple[bytes | None, bytes | None, list[tuple[int, bytes]]]:
    """Pick a duplicate and an older (1, 1) frame matching `last_seq` from all known frames."""
    captured = [
        (seq, datagram)
        for sysid, compid, seq, datagram in recent_frames
        if (sysid, compid) == (1, AUTOPILOT_COMPONENT)
    ]
    duplicate_frame = next(
        (datagram for seq, datagram in reversed(captured) if last_seq is not None and seq == last_seq),
        None,
    )
    older_frame = next(
        (
            datagram
            for seq, datagram in reversed(captured)
            if last_seq is not None and (seq - last_seq) % 256 > 128
        ),
        None,
    )
    return duplicate_frame, older_frame, captured


@dataclass
class FenceObservation:
    initial_status_seen: bool = False
    breach_status_seen: bool = False
    breach_type: int | None = None
    breach_count: int = 0
    breach_distance_m: float | None = None
    breach_event: dict[str, int] | None = None
    clear_event: dict[str, int] | None = None
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_beyond_fence: bool = False
    return_decrease_m: float = 0.0
    breach_cleared: bool = False
    final_distance_m: float | None = None


def evaluate_fence_observation(report: Report, obs: FenceObservation, radius_m: float) -> bool:
    """Apply the fence checks; every one must hold for the scenario to pass."""
    results = [
        report.check("fence_status_stream_clear_before_breach", obs.initial_status_seen),
        report.check("fence_breach_status", obs.breach_status_seen),
        report.check("fence_breach_type_boundary", obs.breach_type == FENCE_BREACH_BOUNDARY, obs.breach_type),
        report.check("fence_breach_count", obs.breach_count >= 1, obs.breach_count),
        report.check(
            "fence_breach_distance_over_radius",
            obs.breach_distance_m is not None and obs.breach_distance_m >= radius_m,
            obs.breach_distance_m,
        ),
        report.check("fence_statustext_breach", any(is_fence_breach_text(text) for text in obs.statustexts)),
        report.check("fence_mode_rtl", obs.mode_rtl),
        report.check("fence_mode_stays_rtl", obs.mode_rtl_last),
        report.check("fence_still_armed", obs.armed),
        report.check("fence_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("fence_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "fence_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("fence_forward_frame_beyond_fence", obs.forward_frame_beyond_fence),
        report.check("fence_return_motion_2m", obs.return_decrease_m >= 2.0, round(obs.return_decrease_m, 3)),
        report.check("fence_breach_cleared", obs.breach_cleared),
        report.check(
            "fence_final_inside_radius",
            obs.final_distance_m is not None and obs.final_distance_m < radius_m,
            obs.final_distance_m,
        ),
    ]
    return all(results)


@dataclass
class AltitudeFenceObservation:
    initial_status_seen: bool = False
    breach_status_seen: bool = False
    breach_type: int | None = None
    breach_count: int = 0
    breach_altitude_m: float | None = None
    breach_event: dict[str, int] | None = None
    clear_event: dict[str, int] | None = None
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_climb_at_breach: float | None = None
    climb_frame_above_cap: bool = False
    altitude_decrease_m: float = 0.0
    breach_cleared: bool = False
    final_altitude_m: float | None = None


def evaluate_altitude_fence_observation(
    report: Report,
    obs: AltitudeFenceObservation,
    cap_m: float,
    *,
    fence_breach_type_in_statustext: bool = True,
) -> bool:
    """Apply the altitude-fence checks; every one must hold for the scenario to pass."""
    maxalt_text_ok = (
        any(is_maxalt_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.breach_type == FENCE_BREACH_MAXALT
        )
    )
    results = [
        report.check("altitude_fence_status_stream_clear_before_breach", obs.initial_status_seen),
        report.check("altitude_fence_breach_status", obs.breach_status_seen),
        report.check("altitude_fence_breach_type_maxalt", obs.breach_type == FENCE_BREACH_MAXALT, obs.breach_type),
        report.check("altitude_fence_breach_count", obs.breach_count >= 1, obs.breach_count),
        report.check(
            "altitude_fence_breach_at_or_above_cap",
            obs.breach_altitude_m is not None and obs.breach_altitude_m >= cap_m,
            obs.breach_altitude_m,
        ),
        report.check(
            "altitude_fence_statustext_maxalt",
            maxalt_text_ok,
        ),
        report.check("altitude_fence_mode_rtl", obs.mode_rtl),
        report.check("altitude_fence_mode_stays_rtl", obs.mode_rtl_last),
        report.check("altitude_fence_still_armed", obs.armed),
        report.check("altitude_fence_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("altitude_fence_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "altitude_fence_supervisor_climb_at_breach",
            obs.supervisor_climb_at_breach is not None and obs.supervisor_climb_at_breach > 0.5,
            obs.supervisor_climb_at_breach,
        ),
        report.check("altitude_fence_climb_frame_above_cap", obs.climb_frame_above_cap),
        report.check(
            "altitude_fence_descent_2m",
            obs.altitude_decrease_m >= 2.0,
            round(obs.altitude_decrease_m, 3),
        ),
        report.check("altitude_fence_breach_cleared", obs.breach_cleared),
        report.check(
            "altitude_fence_final_below_cap",
            obs.final_altitude_m is not None and obs.final_altitude_m < cap_m,
            obs.final_altitude_m,
        ),
    ]
    return all(results)


@dataclass
class FailsafeObservation:
    marker: str
    statustexts: list[str] = field(default_factory=list)
    prearm_statustext_seen: bool = False
    negative_failsafe_seen: bool = False
    negative_status_critical: bool = False
    negative_arming_result: int | None = None
    negative_armed: bool = True
    cleared_statustext_seen: bool = False
    clear_status_ok: bool = False
    failsafe_statustext_seen: bool = False
    status_critical_seen: bool = False
    mode_response: bool = False
    mode_response_last: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    response_s: float | None = None


def _is_failsafe_text(marker: str, text: str) -> bool:
    lowered = text.lower()
    return marker in lowered and "cleared" not in lowered


def _is_prearm_text(marker: str, text: str) -> bool:
    lowered = text.lower()
    return marker + " on" in lowered


def _is_cleared_text(marker: str, text: str) -> bool:
    return marker + " cleared" in text.lower()


def evaluate_negative_arming(
    report: Report, obs: FailsafeObservation, prefix: str
) -> bool:
    """The armed-with-checks path must reject the active autopilot failsafe."""
    marker = obs.marker
    results = [
        report.check(f"{prefix}_negative_failsafe_observed", obs.negative_failsafe_seen),
        report.check(f"{prefix}_negative_status_critical", obs.negative_status_critical),
        report.check(
            f"{prefix}_negative_arming_rejected",
            obs.negative_arming_result is not None
            and obs.negative_arming_result != MAV_RESULT_ACCEPTED,
            obs.negative_arming_result,
        ),
        report.check(f"{prefix}_negative_arming_not_armed", not obs.negative_armed),
        report.check(
            f"{prefix}_negative_arming_statustext",
            any(_is_prearm_text(marker, text) for text in obs.statustexts),
        ),
    ]
    return all(results)


def evaluate_failsafe_clear(report: Report, obs: FailsafeObservation, prefix: str) -> bool:
    results = [
        report.check(f"{prefix}_negative_failsafe_cleared", obs.cleared_statustext_seen),
        report.check(f"{prefix}_negative_clear_status_ok", obs.clear_status_ok),
    ]
    return all(results)


def evaluate_failsafe_observation(
    report: Report, obs: FailsafeObservation, prefix: str, response_limit_s: float
) -> bool:
    """Apply the in-air autopilot-failsafe checks; every one must hold."""
    results = [
        report.check(f"{prefix}_failsafe_statustext", obs.failsafe_statustext_seen),
        report.check(f"{prefix}_failsafe_status_critical", obs.status_critical_seen),
        report.check(f"{prefix}_failsafe_mode_rtl", obs.mode_response),
        report.check(f"{prefix}_failsafe_mode_stays_rtl", obs.mode_response_last),
        report.check(f"{prefix}_failsafe_still_armed", obs.armed),
        report.check(f"{prefix}_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check(f"{prefix}_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            f"{prefix}_supervisor_ticking_after_failsafe",
            obs.supervisor_tick_count >= 3,
            obs.supervisor_tick_count,
        ),
        report.check(
            f"{prefix}_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check(f"{prefix}_adapter_fresh", obs.adapter_fresh),
        report.check(
            f"{prefix}_failsafe_response_time",
            obs.response_s is not None and obs.response_s <= response_limit_s,
            obs.response_s,
        ),
    ]
    return all(results)


@dataclass
class CombinedSafetyObservation:
    attitude_received: bool = False
    attitude_heading_deg: float | None = None
    initial_autopilot_guided_disarmed: bool = False
    negative_arm_result: int | None = None
    negative_armed: bool = True
    negative_statustexts: list[str] = field(default_factory=list)
    valid_arm_result: int | None = None
    valid_armed: bool = False
    follow_autopilot_guided_armed: bool = False
    follow_council_positive: bool = False
    follow_frame_sent: bool = False
    follow_motion_m: float = 0.0
    follow_attitude_fresh: bool = False
    follow_no_clamp_or_kill: bool = False
    statustexts: list[str] = field(default_factory=list)
    battery_failsafe_statustext: bool = False
    status_critical_seen: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    last_custom_mode: int | None = None
    armed_last: bool = True
    sim_hit_ground_seen: bool = False


def evaluate_combined_observation(
    report: Report,
    obs: CombinedSafetyObservation,
    *,
    home_heading_deg: float = HOME_HEADING_DEG,
    heading_tol_deg: float = COMBINED_HEADING_TOL_DEG,
    rtl_limit_s: float = COMBINED_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = COMBINED_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = COMBINED_HOME_RADIUS_M,
) -> bool:
    """Apply the unified combined-safety + landing/disarm checks fail-closed."""
    heading_ok = (
        obs.attitude_heading_deg is not None
        and math.isfinite(obs.attitude_heading_deg)
        and obs.attitude_heading_deg != 0.0
        and angular_diff_deg(obs.attitude_heading_deg, home_heading_deg) <= heading_tol_deg
    )
    follow_motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= 2.0
    altitude_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    results = [
        report.check("combined_attitude_received", obs.attitude_received),
        report.check("combined_attitude_heading_aligned", heading_ok, obs.attitude_heading_deg),
        report.check("combined_initial_autopilot_guided_disarmed", obs.initial_autopilot_guided_disarmed),
        report.check(
            "combined_negative_arm_rejected",
            obs.negative_arm_result is not None and obs.negative_arm_result != MAV_RESULT_ACCEPTED,
            obs.negative_arm_result,
        ),
        report.check("combined_negative_arm_not_armed", not obs.negative_armed),
        report.check(
            "combined_negative_arm_prearm_text",
            any(is_battery_prearm_text(text) for text in obs.negative_statustexts),
        ),
        report.check(
            "combined_valid_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("combined_follow_autopilot_guided_armed", obs.follow_autopilot_guided_armed),
        report.check("combined_follow_council_positive", obs.follow_council_positive),
        report.check("combined_follow_frame_sent", obs.follow_frame_sent),
        report.check(
            "combined_follow_motion_2m",
            follow_motion_ok,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("combined_follow_attitude_fresh", obs.follow_attitude_fresh),
        report.check("combined_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("combined_battery_failsafe_statustext", obs.battery_failsafe_statustext),
        report.check("combined_status_critical_seen", obs.status_critical_seen),
        report.check("combined_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "combined_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("combined_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("combined_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("combined_no_fence_breach", obs.no_fence_breach),
        report.check(
            "combined_altitude_before_rtl_4m",
            altitude_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "combined_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("combined_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("combined_disarm_statustext", obs.disarm_statustext),
        report.check(
            "combined_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("combined_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("combined_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("combined_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("combined_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "combined_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "combined_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("combined_adapter_fresh", obs.adapter_fresh),
    ]
    return all(results)


@dataclass
class PolygonFenceObservation:
    upload_accepted: bool = False
    upload_vertex_count: int = 0
    upload_ack_type: int | None = None
    valid_arm_result: int | None = None
    valid_armed: bool = False
    adapter_initial_clear_seen: bool = False
    adapter_sys_status_seen: bool = False
    adapter_breach_status_seen: bool = False
    adapter_breach_type: int | None = None
    adapter_breach_count: int = 0
    adapter_breach_mitigation: int | None = None
    pose_outside_polygon_seen: bool = False
    statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    mode_rtl_exited: bool = False
    adapter_mode_rtl: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_at_breach: bool = False
    return_decrease_m: float = 0.0
    adapter_breach_cleared: bool = False
    final_inside_polygon: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    adapter_fresh: bool = False
    adapter_kill_reason: str | None = None


def evaluate_polygon_fence_observation(
    report: Report,
    obs: PolygonFenceObservation,
    *,
    fence_breach_type_in_statustext: bool = True,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply the polygon-inclusion-fence checks fail-closed."""
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.statustexts)
        if fence_clear_statustext
        else (obs.adapter_breach_cleared and obs.final_inside_polygon)
    )
    results = [
        report.check("polygon_upload_accepted", obs.upload_accepted, obs.upload_ack_type),
        report.check(
            "polygon_upload_vertices_4",
            obs.upload_vertex_count == 4,
            obs.upload_vertex_count,
        ),
        report.check(
            "polygon_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check(
            "polygon_adapter_fence_status_initial_clear", obs.adapter_initial_clear_seen
        ),
        report.check("polygon_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("polygon_adapter_breach_status", obs.adapter_breach_status_seen),
        report.check(
            "polygon_adapter_breach_type_boundary",
            obs.adapter_breach_type == FENCE_BREACH_BOUNDARY,
            obs.adapter_breach_type,
        ),
        report.check(
            "polygon_adapter_breach_mitigation_rtl",
            obs.adapter_breach_mitigation == FENCE_MITIGATE_RTL,
            obs.adapter_breach_mitigation,
        ),
        report.check(
            "polygon_adapter_breach_count",
            obs.adapter_breach_count >= 1,
            obs.adapter_breach_count,
        ),
        report.check("polygon_pose_crossed_boundary", obs.pose_outside_polygon_seen),
        report.check(
            "polygon_statustext_breach",
            breach_text_ok,
        ),
        report.check("polygon_mode_rtl", obs.mode_rtl),
        report.check(
            "polygon_mode_stays_rtl", obs.mode_rtl_last and not obs.mode_rtl_exited
        ),
        report.check("polygon_adapter_mode_rtl", obs.adapter_mode_rtl),
        report.check("polygon_still_armed", obs.armed),
        report.check("polygon_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("polygon_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "polygon_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None
            and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("polygon_forward_frame_at_breach", obs.forward_frame_at_breach),
        report.check(
            "polygon_return_motion_2m",
            math.isfinite(obs.return_decrease_m) and obs.return_decrease_m >= 2.0,
            round(obs.return_decrease_m, 3)
            if math.isfinite(obs.return_decrease_m)
            else obs.return_decrease_m,
        ),
        report.check("polygon_adapter_breach_cleared", obs.adapter_breach_cleared),
        report.check(
            "polygon_statustext_cleared",
            clear_text_ok,
        ),
        report.check("polygon_final_inside_polygon", obs.final_inside_polygon),
        report.check(
            "polygon_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "polygon_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
        report.check("polygon_adapter_fresh", obs.adapter_fresh),
        report.check(
            "polygon_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
    ]
    return all(results)


@dataclass
class DynamicRtlObservation:
    valid_arm_result: int | None = None
    valid_armed: bool = False
    follow_filtered_enabled: bool = False
    adapter_sys_status_seen: bool = False
    tracking_mode_seen: bool = False
    max_abs_yaw_rate_rps: float = 0.0
    max_yaw_change_deg: float = 0.0
    follow_motion_m: float = 0.0
    stop_phase_completed: bool = False
    follow_no_clamp_or_kill: bool = False
    dead_reckoning_seen: bool = False
    hold_seen: bool = False
    return_home_requested_seen: bool = False
    escalation_order: list[str] = field(default_factory=list)
    command_long_rtl_count: int = 0
    supervisor_rtl_latched: bool = False
    command_ack_command: int | None = None
    command_ack_result: int | None = None
    command_ack_target_system: int | None = None
    command_ack_target_component: int | None = None
    command_ack_s: float | None = None
    non_guided_suppressed: bool = False
    post_rtl_nonzero_setpoints: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    sim_hit_ground_seen: bool = False
    disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_dynamic_rtl_observation(
    report: Report,
    obs: DynamicRtlObservation,
    *,
    min_yaw_rate_rps: float = DYNAMIC_RTL_MIN_YAW_RATE_RPS,
    min_yaw_change_deg: float = DYNAMIC_RTL_MIN_YAW_CHANGE_DEG,
    min_motion_m: float = DYNAMIC_RTL_MIN_MOTION_M,
    ack_limit_s: float = DYNAMIC_RTL_ACK_LIMIT_S,
    rtl_limit_s: float = DYNAMIC_RTL_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = DYNAMIC_RTL_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = DYNAMIC_RTL_HOME_RADIUS_M,
) -> bool:
    """Apply the dynamic wind/turning follow + dropout mission-RTL checks fail-closed."""
    yaw_rate_ok = (
        math.isfinite(obs.max_abs_yaw_rate_rps) and obs.max_abs_yaw_rate_rps >= min_yaw_rate_rps
    )
    yaw_change_ok = (
        math.isfinite(obs.max_yaw_change_deg) and obs.max_yaw_change_deg >= min_yaw_change_deg
    )
    motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= min_motion_m
    ack_ok = (
        obs.command_ack_command == MAV_CMD_NAV_RETURN_TO_LAUNCH
        and obs.command_ack_result == MAV_RESULT_ACCEPTED
        and obs.command_ack_target_system == 1
        and obs.command_ack_target_component == 190
    )
    ack_time_ok = (
        obs.command_ack_s is not None
        and math.isfinite(obs.command_ack_s)
        and 0.0 <= obs.command_ack_s <= ack_limit_s
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "dynamic_rtl_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("dynamic_rtl_follow_filtered_enabled", obs.follow_filtered_enabled),
        report.check("dynamic_rtl_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("dynamic_rtl_tracking_mode_seen", obs.tracking_mode_seen),
        report.check(
            "dynamic_rtl_nonzero_yaw_rate_sent",
            yaw_rate_ok,
            round(obs.max_abs_yaw_rate_rps, 4)
            if math.isfinite(obs.max_abs_yaw_rate_rps)
            else obs.max_abs_yaw_rate_rps,
        ),
        report.check(
            "dynamic_rtl_attitude_yaw_rotated",
            yaw_change_ok,
            round(obs.max_yaw_change_deg, 3)
            if math.isfinite(obs.max_yaw_change_deg)
            else obs.max_yaw_change_deg,
        ),
        report.check(
            "dynamic_rtl_follow_motion_2m",
            motion_ok,
            round(obs.follow_motion_m, 3)
            if math.isfinite(obs.follow_motion_m)
            else obs.follow_motion_m,
        ),
        report.check("dynamic_rtl_stop_phase_completed", obs.stop_phase_completed),
        report.check("dynamic_rtl_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("dynamic_rtl_mode_dead_reckoning_seen", obs.dead_reckoning_seen),
        report.check("dynamic_rtl_mode_hold_seen", obs.hold_seen),
        report.check("dynamic_rtl_mode_return_home_seen", obs.return_home_requested_seen),
        report.check(
            "dynamic_rtl_escalation_order_valid",
            obs.escalation_order == ["tracking", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "dynamic_rtl_command_long_sent",
            obs.command_long_rtl_count == 1,
            obs.command_long_rtl_count,
        ),
        report.check("dynamic_rtl_supervisor_rtl_latched", obs.supervisor_rtl_latched),
        report.check(
            "dynamic_rtl_command_ack_accepted",
            ack_ok,
            (
                obs.command_ack_command,
                obs.command_ack_result,
                obs.command_ack_target_system,
                obs.command_ack_target_component,
            ),
        ),
        report.check("dynamic_rtl_command_ack_time", ack_time_ok, obs.command_ack_s),
        report.check("dynamic_rtl_non_guided_suppressed", obs.non_guided_suppressed),
        report.check(
            "dynamic_rtl_post_rtl_setpoints_zero",
            obs.post_rtl_nonzero_setpoints == 0,
            obs.post_rtl_nonzero_setpoints,
        ),
        report.check("dynamic_rtl_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "dynamic_rtl_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("dynamic_rtl_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("dynamic_rtl_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("dynamic_rtl_no_fence_breach", obs.no_fence_breach),
        report.check(
            "dynamic_rtl_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "dynamic_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("dynamic_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("dynamic_rtl_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("dynamic_rtl_disarm_statustext", obs.disarm_statustext),
        report.check(
            "dynamic_rtl_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("dynamic_rtl_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("dynamic_rtl_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("dynamic_rtl_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "dynamic_rtl_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "dynamic_rtl_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("dynamic_rtl_adapter_fresh", obs.adapter_fresh),
        report.check(
            "dynamic_rtl_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "dynamic_rtl_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class ExclusionFenceObservation:
    upload_accepted: bool = False
    upload_item_count: int = 0
    upload_ack_type: int | None = None
    valid_arm_result: int | None = None
    valid_armed: bool = False
    software_exclusion_clamp_ok: bool = False
    adapter_initial_clear_seen: bool = False
    adapter_sys_status_seen: bool = False
    adapter_breach_status_seen: bool = False
    adapter_breach_type: int | None = None
    adapter_breach_count: int = 0
    adapter_breach_mitigation: int | None = None
    pose_entered_exclusion_seen: bool = False
    all_poses_inside_inclusion: bool = True
    max_abs_coord_m: float = 0.0
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    mode_rtl: bool = False
    mode_rtl_last: bool = False
    mode_rtl_exited: bool = False
    adapter_mode_rtl: bool = False
    last_custom_mode: int | None = None
    armed: bool = True
    supervisor_clamped: bool = False
    supervisor_kill: bool = False
    supervisor_forward_at_breach: float | None = None
    forward_frame_at_breach: bool = False
    return_decrease_m: float = 0.0
    adapter_breach_cleared: bool = False
    final_outside_exclusion: bool = False
    final_inside_inclusion: bool = False
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    adapter_fresh: bool = False
    adapter_kill_reason: str | None = None


def evaluate_exclusion_fence_observation(
    report: Report,
    obs: ExclusionFenceObservation,
    *,
    fence_breach_type_in_statustext: bool = True,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply the multi-polygon inclusion + exclusion fence checks fail-closed."""
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    adapter_breach_text_ok = (
        any(is_polygon_breach_text(text) for text in obs.adapter_statustexts)
        if fence_breach_type_in_statustext
        else (
            any(is_fence_breach_text(text) for text in obs.adapter_statustexts)
            and obs.adapter_breach_type == FENCE_BREACH_BOUNDARY
        )
    )
    geom_cleared = (
        obs.adapter_breach_cleared
        and obs.final_outside_exclusion
        and obs.final_inside_inclusion
    )
    clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.statustexts)
        if fence_clear_statustext
        else geom_cleared
    )
    adapter_clear_text_ok = (
        any(is_fence_cleared_text(text) for text in obs.adapter_statustexts)
        if fence_clear_statustext
        else geom_cleared
    )
    results = [
        report.check("exclusion_upload_accepted", obs.upload_accepted, obs.upload_ack_type),
        report.check(
            "exclusion_upload_items_8",
            obs.upload_item_count == 8,
            obs.upload_item_count,
        ),
        report.check(
            "exclusion_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("exclusion_software_clamp_probe", obs.software_exclusion_clamp_ok),
        report.check(
            "exclusion_adapter_fence_status_initial_clear", obs.adapter_initial_clear_seen
        ),
        report.check("exclusion_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("exclusion_adapter_breach_status", obs.adapter_breach_status_seen),
        report.check(
            "exclusion_adapter_breach_type_boundary",
            obs.adapter_breach_type == FENCE_BREACH_BOUNDARY,
            obs.adapter_breach_type,
        ),
        report.check(
            "exclusion_adapter_breach_mitigation_rtl",
            obs.adapter_breach_mitigation == FENCE_MITIGATE_RTL,
            obs.adapter_breach_mitigation,
        ),
        report.check(
            "exclusion_adapter_breach_count",
            obs.adapter_breach_count >= 1,
            obs.adapter_breach_count,
        ),
        report.check(
            "exclusion_pose_entered_exclusion_zone", obs.pose_entered_exclusion_seen
        ),
        report.check(
            "exclusion_all_poses_inside_inclusion",
            obs.all_poses_inside_inclusion
            and math.isfinite(obs.max_abs_coord_m)
            and obs.max_abs_coord_m < EXCLUSION_OUTER_CLEARANCE_M,
            round(obs.max_abs_coord_m, 3)
            if math.isfinite(obs.max_abs_coord_m)
            else obs.max_abs_coord_m,
        ),
        report.check(
            "exclusion_statustext_breach",
            breach_text_ok,
        ),
        report.check(
            "exclusion_adapter_statustext_breach",
            adapter_breach_text_ok,
        ),
        report.check("exclusion_mode_rtl", obs.mode_rtl),
        report.check(
            "exclusion_mode_stays_rtl", obs.mode_rtl_last and not obs.mode_rtl_exited
        ),
        report.check("exclusion_adapter_mode_rtl", obs.adapter_mode_rtl),
        report.check("exclusion_still_armed", obs.armed),
        report.check("exclusion_supervisor_no_clamp", not obs.supervisor_clamped),
        report.check("exclusion_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "exclusion_supervisor_forward_at_breach",
            obs.supervisor_forward_at_breach is not None
            and obs.supervisor_forward_at_breach > 0.5,
            obs.supervisor_forward_at_breach,
        ),
        report.check("exclusion_forward_frame_at_breach", obs.forward_frame_at_breach),
        report.check(
            "exclusion_return_motion_2m",
            math.isfinite(obs.return_decrease_m) and obs.return_decrease_m >= 2.0,
            round(obs.return_decrease_m, 3)
            if math.isfinite(obs.return_decrease_m)
            else obs.return_decrease_m,
        ),
        report.check("exclusion_adapter_breach_cleared", obs.adapter_breach_cleared),
        report.check(
            "exclusion_statustext_cleared",
            clear_text_ok,
        ),
        report.check(
            "exclusion_adapter_statustext_cleared",
            adapter_clear_text_ok,
        ),
        report.check(
            "exclusion_final_outside_exclusion_inside_inclusion",
            obs.final_outside_exclusion and obs.final_inside_inclusion,
        ),
        report.check(
            "exclusion_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "exclusion_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
        report.check("exclusion_adapter_fresh", obs.adapter_fresh),
        report.check(
            "exclusion_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
    ]
    return all(results)


@dataclass
class SignedRtlObservation:
    setup_signing_sent: bool = False
    signing_active: bool = False
    signed_frames_verified: int = 0
    signed_frames_sent: int = 0
    unsigned_rejected: bool = False
    unsigned_pose_unchanged: bool = False
    tampered_rejected: bool = False
    post_tamper_stream_healthy: bool = False
    replayed_rejected: bool = False
    autopilot_rejected_unsigned_cmd: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    armed_setup_signing_rejected_statustext: bool = False
    adapter_sys_status_seen: bool = False
    multisensor_tracking_seen: bool = False
    consistent_ble_checked: bool = False
    follow_motion_m: float = 0.0
    close_approach_camera_gate_blocked: bool = False
    range_inconsistency_degraded: bool = False
    follow_no_clamp_or_kill: bool = False
    escalation_order: list[str] = field(default_factory=list)
    command_long_rtl_count: int = 0
    command_long_rtl_signed: bool = False
    supervisor_rtl_latched: bool = False
    command_ack_command: int | None = None
    command_ack_result: int | None = None
    command_ack_target_system: int | None = None
    command_ack_target_component: int | None = None
    command_ack_s: float | None = None
    non_guided_suppressed: bool = False
    post_rtl_nonzero_setpoints: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    no_fence_breach: bool = True
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = 999.0
    final_altitude_m: float = 999.0
    final_home_distance_m: float | None = None
    sim_hit_ground_seen: bool = False
    disarm_statustext: bool = False
    adapter_disarm_statustext: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_kill: bool = False
    supervisor_tick_count: int = 0
    adapter_kill_reason: str | None = None
    adapter_fresh: bool = False
    signature_errors_transition: int = -1
    signature_errors_delta: int = -1
    adapter_framing_errors_startup: int = -1
    adapter_framing_errors_delta: int = -1
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_signed_rtl_observation(
    report: Report,
    obs: SignedRtlObservation,
    *,
    min_motion_m: float = SIGNED_RTL_MIN_MOTION_M,
    ack_limit_s: float = SIGNED_RTL_ACK_LIMIT_S,
    rtl_limit_s: float = SIGNED_RTL_RTL_RESPONSE_LIMIT_S,
    disarm_limit_s: float = SIGNED_RTL_DISARM_LIMIT_S,
    touchdown_min_alt_m: float = COMBINED_TOUCHDOWN_MIN_ALT_M,
    touchdown_alt_m: float = COMBINED_TOUCHDOWN_ALT_M,
    home_radius_m: float = SIGNED_RTL_HOME_RADIUS_M,
) -> bool:
    """Apply the signed MAVLink 2 + multi-sensor follow + RTL checks fail-closed."""
    motion_ok = math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= min_motion_m
    ack_ok = (
        obs.command_ack_command == MAV_CMD_NAV_RETURN_TO_LAUNCH
        and obs.command_ack_result == MAV_RESULT_ACCEPTED
        and obs.command_ack_target_system == 1
        and obs.command_ack_target_component == 190
    )
    ack_time_ok = (
        obs.command_ack_s is not None
        and math.isfinite(obs.command_ack_s)
        and 0.0 <= obs.command_ack_s <= ack_limit_s
    )
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.0 <= obs.rtl_response_s <= rtl_limit_s
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and touchdown_min_alt_m <= obs.min_altitude_m <= touchdown_alt_m
        and touchdown_min_alt_m <= obs.final_altitude_m <= touchdown_alt_m
    )
    home_ok = (
        obs.final_home_distance_m is not None
        and math.isfinite(obs.final_home_distance_m)
        and 0.0 <= obs.final_home_distance_m <= home_radius_m
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= disarm_limit_s
    )
    sig_err_ok = (
        0 <= obs.signature_errors_transition <= SIGNED_RTL_MAX_TRANSITION_SIG_ERRORS
        and obs.signature_errors_delta == 3
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "signed_rtl_setup_signing_sent", obs.setup_signing_sent and obs.signing_active
        ),
        report.check(
            "signed_rtl_inbound_signed_verified",
            obs.signed_frames_verified >= 50,
            obs.signed_frames_verified,
        ),
        report.check(
            "signed_rtl_outbound_signed_sent",
            obs.signed_frames_sent >= 20,
            obs.signed_frames_sent,
        ),
        report.check(
            "signed_rtl_unsigned_frame_rejected",
            obs.unsigned_rejected and obs.unsigned_pose_unchanged,
        ),
        report.check(
            "signed_rtl_tampered_frame_rejected_no_dos",
            obs.tampered_rejected and obs.post_tamper_stream_healthy,
        ),
        report.check("signed_rtl_replayed_frame_rejected", obs.replayed_rejected),
        report.check(
            "signed_rtl_autopilot_rejected_unsigned_cmd",
            obs.autopilot_rejected_unsigned_cmd,
        ),
        report.check(
            "signed_rtl_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check(
            "signed_rtl_armed_setup_signing_rejected_statustext",
            obs.armed_setup_signing_rejected_statustext,
        ),
        report.check("signed_rtl_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "signed_rtl_multisensor_tracking_seen",
            obs.multisensor_tracking_seen and obs.consistent_ble_checked,
        ),
        report.check(
            "signed_rtl_follow_motion_2m",
            motion_ok,
            round(obs.follow_motion_m, 3)
            if math.isfinite(obs.follow_motion_m)
            else obs.follow_motion_m,
        ),
        report.check(
            "signed_rtl_close_approach_camera_gate_blocked",
            obs.close_approach_camera_gate_blocked,
        ),
        report.check(
            "signed_rtl_range_inconsistency_degraded", obs.range_inconsistency_degraded
        ),
        report.check("signed_rtl_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "signed_rtl_escalation_order_valid",
            obs.escalation_order
            == ["tracking", "degraded", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "signed_rtl_command_long_signed_once",
            obs.command_long_rtl_count == 1 and obs.command_long_rtl_signed,
            f"count={obs.command_long_rtl_count} signed={obs.command_long_rtl_signed}",
        ),
        report.check("signed_rtl_supervisor_rtl_latched", obs.supervisor_rtl_latched),
        report.check(
            "signed_rtl_command_ack_accepted",
            ack_ok,
            (
                obs.command_ack_command,
                obs.command_ack_result,
                obs.command_ack_target_system,
                obs.command_ack_target_component,
            ),
        ),
        report.check("signed_rtl_command_ack_time", ack_time_ok, obs.command_ack_s),
        report.check("signed_rtl_non_guided_suppressed", obs.non_guided_suppressed),
        report.check(
            "signed_rtl_post_rtl_setpoints_zero",
            obs.post_rtl_nonzero_setpoints == 0,
            obs.post_rtl_nonzero_setpoints,
        ),
        report.check("signed_rtl_rtl_mode_gcs", obs.rtl_mode_gcs),
        report.check(
            "signed_rtl_rtl_mode_stays_rtl",
            obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited,
        ),
        report.check("signed_rtl_rtl_mode_adapter", obs.rtl_mode_adapter),
        report.check("signed_rtl_rtl_response_time", rtl_time_ok, obs.rtl_response_s),
        report.check("signed_rtl_no_fence_breach", obs.no_fence_breach),
        report.check(
            "signed_rtl_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3)
            if math.isfinite(obs.altitude_before_rtl_m)
            else obs.altitude_before_rtl_m,
        ),
        report.check(
            "signed_rtl_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("signed_rtl_returned_home", home_ok, obs.final_home_distance_m),
        report.check("signed_rtl_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("signed_rtl_disarm_statustext", obs.disarm_statustext),
        report.check(
            "signed_rtl_adapter_disarm_statustext", obs.adapter_disarm_statustext
        ),
        report.check(
            "signed_rtl_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("signed_rtl_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("signed_rtl_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check("signed_rtl_supervisor_no_kill", not obs.supervisor_kill),
        report.check(
            "signed_rtl_supervisor_ticking_during_rtl",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "signed_rtl_adapter_not_killed",
            obs.adapter_kill_reason is None,
            obs.adapter_kill_reason,
        ),
        report.check("signed_rtl_adapter_fresh", obs.adapter_fresh),
        report.check(
            "signed_rtl_signature_errors_exact",
            sig_err_ok,
            f"transition={obs.signature_errors_transition} delta={obs.signature_errors_delta}",
        ),
        report.check(
            "signed_rtl_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "signed_rtl_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class GnssLandObservation:
    interval_ack_command: int | None = None
    interval_ack_result: int | None = None
    interval_ack_target_system: int | None = None
    interval_ack_target_component: int | None = None
    ground_landed_state_ok: bool = False
    ground_gps_3d_fix_ok: bool = False
    ground_global_pose_aligned: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    companion_tracking_seen: bool = False
    place_override_selective: bool = False
    place_camera_weight: float | None = None
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_loss_fix_type: int | None = None
    drone_pose_gated_on_loss: bool = False
    gps_supervisor_clamped_before_ekf: bool = False
    ekf_failsafe_statustext_gcs: bool = False
    ekf_failsafe_statustext_adapter: bool = False
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    ekf_response_s: float | None = None
    post_loss_nonzero_setpoints: int = 0
    non_guided_suppressed: bool = False
    local_pos_stale_failclosed: bool = False
    no_fence_breach: bool = True
    altitude_before_loss_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    supervisor_tick_count: int = 0
    global_position_fresh_final: bool = False
    autopilot_state_fresh_final: bool = False
    ext_state_fresh_final: bool = False
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_gnss_land_observation(report: Report, obs: GnssLandObservation) -> bool:
    """Apply fail-closed checks for `--scenario gnss_land`."""
    interval_ack_ok = (
        obs.interval_ack_command == MAV_CMD_SET_MESSAGE_INTERVAL
        and obs.interval_ack_result == MAV_RESULT_ACCEPTED
        and obs.interval_ack_target_system in (0, 1)
        and obs.interval_ack_target_component in (0, 190)
    )
    place_ok = (
        obs.place_override_selective
        and obs.place_camera_weight is not None
        and math.isfinite(obs.place_camera_weight)
        and 0.0 < obs.place_camera_weight <= 0.30
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and 0.0 <= obs.gps_loss_detected_s <= GNSS_LAND_GPS_LOSS_LIMIT_S
        and obs.gps_loss_fix_type is not None
        and obs.gps_loss_fix_type < 3
    )
    ekf_time_ok = (
        obs.ekf_response_s is not None
        and 0.0 <= obs.ekf_response_s <= GNSS_LAND_EKF_RESPONSE_LIMIT_S
    )
    alt_before_ok = math.isfinite(obs.altitude_before_loss_m) and obs.altitude_before_loss_m >= 4.0
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and 0.0 <= obs.disarm_time_s <= GNSS_LAND_DISARM_LIMIT_S
    )
    framing_ok = (
        obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "gnss_land_interval_ack_accepted",
            interval_ack_ok,
            (
                obs.interval_ack_command,
                obs.interval_ack_result,
                obs.interval_ack_target_system,
                obs.interval_ack_target_component,
            ),
        ),
        report.check("gnss_land_ground_landed_state", obs.ground_landed_state_ok),
        report.check("gnss_land_ground_gps_3d_fix", obs.ground_gps_3d_fix_ok),
        report.check("gnss_land_ground_global_pose_aligned", obs.ground_global_pose_aligned),
        report.check(
            "gnss_land_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("gnss_land_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("gnss_land_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check("gnss_land_companion_tracking_seen", obs.companion_tracking_seen),
        report.check("gnss_land_place_override_applied", place_ok, obs.place_camera_weight),
        report.check(
            "gnss_land_follow_motion_2m",
            obs.follow_motion_m >= GNSS_LAND_MIN_MOTION_M,
            round(obs.follow_motion_m, 3),
        ),
        report.check("gnss_land_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check("gnss_land_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "gnss_land_adapter_gps_loss_detected",
            gps_loss_ok,
            f"t={obs.gps_loss_detected_s} fix={obs.gps_loss_fix_type}",
        ),
        report.check(
            "gnss_land_drone_pose_gated_on_loss",
            obs.drone_pose_gated_on_loss,
        ),
        report.check(
            "gnss_land_supervisor_clamped_before_ekf",
            obs.gps_supervisor_clamped_before_ekf,
        ),
        report.check("gnss_land_ekf_statustext_gcs", obs.ekf_failsafe_statustext_gcs),
        report.check("gnss_land_ekf_statustext_adapter", obs.ekf_failsafe_statustext_adapter),
        report.check("gnss_land_mode_gcs", obs.land_mode_gcs),
        report.check(
            "gnss_land_mode_stays_land",
            obs.land_mode_stays_land and not obs.land_mode_exited,
        ),
        report.check("gnss_land_mode_adapter", obs.land_mode_adapter),
        report.check("gnss_land_ekf_response_time", ekf_time_ok, obs.ekf_response_s),
        report.check(
            "gnss_land_post_loss_setpoints_zero",
            obs.post_loss_nonzero_setpoints == 0,
            obs.post_loss_nonzero_setpoints,
        ),
        report.check("gnss_land_non_guided_suppressed", obs.non_guided_suppressed),
        report.check("gnss_land_local_pos_stale_failclosed", obs.local_pos_stale_failclosed),
        report.check("gnss_land_no_fence_breach", obs.no_fence_breach),
        report.check(
            "gnss_land_altitude_before_loss_4m",
            alt_before_ok,
            round(obs.altitude_before_loss_m, 3)
            if math.isfinite(obs.altitude_before_loss_m)
            else obs.altitude_before_loss_m,
        ),
        report.check(
            "gnss_land_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("gnss_land_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("gnss_land_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("gnss_land_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("gnss_land_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("gnss_land_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "gnss_land_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("gnss_land_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("gnss_land_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "gnss_land_supervisor_ticking_during_land",
            obs.supervisor_tick_count >= 5,
            obs.supervisor_tick_count,
        ),
        report.check(
            "gnss_land_global_and_state_fresh_final",
            obs.global_position_fresh_final
            and obs.autopilot_state_fresh_final
            and obs.ext_state_fresh_final,
        ),
        report.check(
            "gnss_land_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "gnss_land_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class LinkRecoveryObservation:
    setup_signing_sent: bool = False
    signing_active: bool = False
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    impaired_follow_motion_m: float = 0.0
    impaired_inbound_dropped: int = 0
    impaired_outbound_dropped: int = 0
    impaired_inbound_reordered: int = 0
    impaired_seq_gap_events: int = 0
    impaired_seq_gap_frames: int = 0
    impaired_reordered_sig_errors: int = 0
    impaired_follow_no_kill: bool = True
    impaired_follow_fresh: bool = False
    short_blackout_dropped: int = 0
    short_blackout_no_false_stale: bool = False
    brake_breach_status_seen: bool = False
    brake_breach_type: int | None = None
    brake_statustext_gcs: bool = False
    brake_statustext_adapter: bool = False
    brake_mode_gcs: bool = False
    brake_mode_adapter: bool = False
    brake_non_guided_suppressed: bool = False
    recovery_mode_ack_accepted: bool = False
    recovery_mode_ack_s: float | None = None
    recovery_guided_gcs: bool = False
    recovery_guided_adapter: bool = False
    recovery_breach_cleared: bool = False
    recovery_statustext_cleared: bool = False
    recovery_final_inside_radius: bool = False
    signed_land_ack_accepted: bool = False
    signed_land_ack_s: float | None = None
    signed_land_mode_gcs: bool = False
    signed_land_mode_adapter: bool = False
    sim_batt_low_set: bool = False
    adapter_low_voltage_seen: bool = False
    software_battery_gate_clamped: bool = False
    batt_low_statustext_seen: bool = False
    batt_low_rtl_gcs: bool = False
    batt_low_rtl_adapter: bool = False
    batt_low_response_s: float | None = None
    sim_batt_crt_set: bool = False
    batt_crt_statustext_seen: bool = False
    batt_crt_land_gcs: bool = False
    batt_crt_land_stays_land: bool = False
    batt_crt_land_exited: bool = False
    batt_crt_land_adapter: bool = False
    batt_crt_response_s: float | None = None
    altitude_before_batt_m: float = 0.0
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    long_blackout_stale_s: float | None = None
    long_blackout_fresh_false: bool = False
    long_blackout_kill_reason: str | None = None
    long_blackout_supervisor_reason: str | None = None
    long_blackout_zero_setpoints: bool = False
    long_blackout_recovered_fresh: bool = False
    long_blackout_supervisor_stays_latched: bool = False
    signed_frames_verified: int = 0
    signed_frames_sent: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)
    last_custom_mode: int | None = None
    armed_last: bool = True


def evaluate_link_recovery_observation(
    report: Report,
    obs: LinkRecoveryObservation,
    *,
    fence_clear_statustext: bool = True,
) -> bool:
    """Apply fail-closed checks for `--scenario link_recovery`."""
    recovery_ack_ok = (
        obs.recovery_mode_ack_accepted
        and obs.recovery_mode_ack_s is not None
        and 0.0 <= obs.recovery_mode_ack_s <= LINK_RECOVERY_ACK_LIMIT_S
    )
    signed_land_ack_ok = (
        obs.signed_land_ack_accepted
        and obs.signed_land_ack_s is not None
        and 0.0 <= obs.signed_land_ack_s <= LINK_RECOVERY_ACK_LIMIT_S
    )
    batt_low_time_ok = (
        obs.batt_low_response_s is not None
        and 0.0 <= obs.batt_low_response_s <= LINK_RECOVERY_BATT_RESPONSE_LIMIT_S
    )
    batt_crt_time_ok = (
        obs.batt_crt_response_s is not None
        and 0.0 <= obs.batt_crt_response_s <= LINK_RECOVERY_BATT_RESPONSE_LIMIT_S
    )
    alt_before_ok = math.isfinite(obs.altitude_before_batt_m) and obs.altitude_before_batt_m >= 4.0
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and 0.0 <= obs.disarm_time_s <= LINK_RECOVERY_DISARM_LIMIT_S
    )
    blackout_stale_ok = (
        obs.long_blackout_stale_s is not None
        and 1.9 <= obs.long_blackout_stale_s <= 3.2
        and obs.long_blackout_fresh_false
        and obs.long_blackout_kill_reason == "stale"
        and obs.long_blackout_supervisor_reason == "telemetry_stale"
        and obs.long_blackout_zero_setpoints
    )
    framing_ok = (
        obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "link_recovery_setup_signing_sent",
            obs.setup_signing_sent and obs.signing_active,
        ),
        report.check("link_recovery_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("link_recovery_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "link_recovery_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("link_recovery_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("link_recovery_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "link_recovery_impaired_follow_motion_2m",
            obs.impaired_follow_motion_m >= LINK_RECOVERY_MIN_MOTION_M,
            round(obs.impaired_follow_motion_m, 3),
        ),
        report.check(
            "link_recovery_impaired_drops_observed",
            obs.impaired_inbound_dropped >= 5
            and obs.impaired_outbound_dropped >= 1
            and obs.impaired_inbound_reordered >= 1,
            f"in_drop={obs.impaired_inbound_dropped} out_drop={obs.impaired_outbound_dropped} reord={obs.impaired_inbound_reordered}",
        ),
        report.check(
            "link_recovery_impaired_seq_gaps_observed",
            obs.impaired_seq_gap_events > 0 and obs.impaired_seq_gap_frames > 0,
            f"events={obs.impaired_seq_gap_events} frames={obs.impaired_seq_gap_frames}",
        ),
        report.check(
            "link_recovery_impaired_reordered_signed_rejected",
            obs.impaired_reordered_sig_errors >= 1,
            obs.impaired_reordered_sig_errors,
        ),
        report.check(
            "link_recovery_impaired_follow_healthy",
            obs.impaired_follow_no_kill and obs.impaired_follow_fresh,
        ),
        report.check(
            "link_recovery_short_blackout_no_false_stale",
            obs.short_blackout_dropped > 0 and obs.short_blackout_no_false_stale,
            obs.short_blackout_dropped,
        ),
        report.check(
            "link_recovery_brake_fence_breach_observed",
            obs.brake_breach_status_seen and obs.brake_breach_type == FENCE_BREACH_BOUNDARY,
            obs.brake_breach_type,
        ),
        report.check(
            "link_recovery_brake_statustext",
            obs.brake_statustext_gcs and obs.brake_statustext_adapter,
        ),
        report.check(
            "link_recovery_brake_mode_active",
            obs.brake_mode_gcs and obs.brake_mode_adapter,
        ),
        report.check(
            "link_recovery_brake_non_guided_suppressed",
            obs.brake_non_guided_suppressed,
        ),
        report.check(
            "link_recovery_mode_ack_accepted",
            recovery_ack_ok,
            obs.recovery_mode_ack_s,
        ),
        report.check(
            "link_recovery_guided_restored",
            obs.recovery_guided_gcs and obs.recovery_guided_adapter,
        ),
        report.check(
            "link_recovery_fence_breach_cleared",
            obs.recovery_breach_cleared
            and (obs.recovery_statustext_cleared if fence_clear_statustext else True)
            and obs.recovery_final_inside_radius,
        ),
        report.check(
            "link_recovery_signed_land_ack_accepted",
            signed_land_ack_ok,
            obs.signed_land_ack_s,
        ),
        report.check(
            "link_recovery_signed_land_mode_entered",
            obs.signed_land_mode_gcs and obs.signed_land_mode_adapter,
        ),
        report.check("link_recovery_sim_batt_low_set", obs.sim_batt_low_set),
        report.check("link_recovery_adapter_low_voltage_seen", obs.adapter_low_voltage_seen),
        report.check(
            "link_recovery_software_battery_gate_clamped",
            obs.software_battery_gate_clamped,
        ),
        report.check("link_recovery_batt_low_statustext", obs.batt_low_statustext_seen),
        report.check(
            "link_recovery_batt_low_rtl",
            obs.batt_low_rtl_gcs and obs.batt_low_rtl_adapter and batt_low_time_ok,
            obs.batt_low_response_s,
        ),
        report.check("link_recovery_sim_batt_crt_set", obs.sim_batt_crt_set),
        report.check("link_recovery_batt_crt_statustext", obs.batt_crt_statustext_seen),
        report.check(
            "link_recovery_batt_crt_land",
            obs.batt_crt_land_gcs
            and obs.batt_crt_land_stays_land
            and not obs.batt_crt_land_exited
            and obs.batt_crt_land_adapter
            and batt_crt_time_ok,
            obs.batt_crt_response_s,
        ),
        report.check(
            "link_recovery_altitude_before_batt_4m",
            alt_before_ok,
            round(obs.altitude_before_batt_m, 3)
            if math.isfinite(obs.altitude_before_batt_m)
            else obs.altitude_before_batt_m,
        ),
        report.check(
            "link_recovery_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("link_recovery_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("link_recovery_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("link_recovery_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("link_recovery_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("link_recovery_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "link_recovery_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("link_recovery_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("link_recovery_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "link_recovery_long_blackout_stale_failclosed",
            blackout_stale_ok,
            f"stale_s={obs.long_blackout_stale_s} reason={obs.long_blackout_kill_reason}/{obs.long_blackout_supervisor_reason}",
        ),
        report.check(
            "link_recovery_long_blackout_recovered",
            obs.long_blackout_recovered_fresh and obs.long_blackout_supervisor_stays_latched,
        ),
        report.check(
            "link_recovery_signed_traffic_active",
            obs.signed_frames_verified >= 50 and obs.signed_frames_sent >= 30,
            f"verified={obs.signed_frames_verified} sent={obs.signed_frames_sent}",
        ),
        report.check(
            "link_recovery_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "link_recovery_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class AvoidanceObservation:
    """Recorded observations for the additive proximity avoidance, rangefinder AGL & report-only fence gate."""

    home_ack_accepted: bool = False
    home_position_aligned: bool = False
    home_distance_m: float | None = None
    distance_interval_ack_accepted: bool = False
    ext_interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    initial_proximity_unhealthy: bool = False
    negative_arm_result: int | None = None
    negative_armed: bool = False
    negative_arm_prearm_text: bool = False
    proximity_healthy_after_stream: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    hover_rangefinder_m: float | None = None
    hover_rangefinder_aligned: bool = False
    peak_rangefinder_m: float = 0.0
    post_descent_rangefinder_m: float | None = None
    vertical_supervisor_no_clamp_or_kill: bool = True
    attitude_state_seen: bool = False
    max_tilt_observed_deg: float = 0.0
    ground_clearance_clamp_blocked_down: bool = False
    ground_clearance_clamp_allowed_up: bool = False
    outbound_obstacle_frames: int = 0
    max_along_with_wall_m: float = 0.0
    final_along_with_wall_m: float = 0.0
    wall_supervisor_no_clamp_or_kill: bool = True
    software_obstacle_clamp_blocked_fwd: bool = False
    software_obstacle_clamp_allowed_back: bool = False
    report_only_breach_seen: bool = False
    report_only_breach_type: int | None = None
    report_only_breach_mitigation: int | None = None
    report_only_breach_count: int = 0
    report_only_stayed_guided: bool = False
    report_only_max_radius_m: float = 0.0
    software_fence_breach_suppressed: bool = False
    rtl_ack_accepted: bool = False
    rtl_ack_s: float | None = None
    rtl_mode_gcs: bool = False
    rtl_mode_stays_rtl: bool = False
    rtl_mode_exited: bool = False
    rtl_mode_adapter: bool = False
    rtl_breach_cleared: bool = False
    rtl_statustext_cleared: bool = False
    altitude_before_rtl_m: float = 0.0
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    armed_last: bool = True
    last_custom_mode: int | None = None
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_avoidance_observation(
    report: Report,
    obs: AvoidanceObservation,
    *,
    fence_clear_statustext: bool = True,
) -> bool:
    """Check proximity avoidance, rangefinder AGL, report-only fence suppression, and touchdown fail-closed."""
    climb_ok = (
        math.isfinite(obs.peak_rangefinder_m)
        and obs.peak_rangefinder_m >= AVOIDANCE_CLIMB_TARGET_AGL_M
        and obs.post_descent_rangefinder_m is not None
        and math.isfinite(obs.post_descent_rangefinder_m)
        and 0.0 <= obs.post_descent_rangefinder_m <= AVOIDANCE_DESCENT_TARGET_AGL_M
        and (obs.peak_rangefinder_m - obs.post_descent_rangefinder_m) >= AVOIDANCE_MIN_CLIMB_DELTA_M
    )
    wall_ok = (
        obs.outbound_obstacle_frames >= 50
        and math.isfinite(obs.max_along_with_wall_m)
        and math.isfinite(obs.final_along_with_wall_m)
        and AVOIDANCE_WALL_MIN_ADVANCE_M <= obs.max_along_with_wall_m <= AVOIDANCE_WALL_MAX_ALONG_M
        and obs.final_along_with_wall_m <= AVOIDANCE_WALL_SETTLE_MAX_ALONG_M
    )
    rtl_ack_ok = (
        obs.rtl_ack_accepted
        and obs.rtl_ack_s is not None
        and math.isfinite(obs.rtl_ack_s)
        and 0.0 <= obs.rtl_ack_s <= AVOIDANCE_ACK_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_altitude_m)
        and math.isfinite(obs.final_altitude_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= AVOIDANCE_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check("avoidance_home_ack_accepted", obs.home_ack_accepted),
        report.check(
            "avoidance_home_position_aligned",
            obs.home_position_aligned
            and obs.home_distance_m is not None
            and math.isfinite(obs.home_distance_m)
            and 0.0 <= obs.home_distance_m <= 2.0,
            obs.home_distance_m,
        ),
        report.check(
            "avoidance_interval_acks_accepted",
            obs.distance_interval_ack_accepted and obs.ext_interval_ack_accepted,
        ),
        report.check("avoidance_ground_landed_state", obs.ground_landed_state_ok),
        report.check("avoidance_initial_proximity_unhealthy", obs.initial_proximity_unhealthy),
        report.check(
            "avoidance_negative_arm_rejected_no_prx",
            obs.negative_arm_result is not None
            and obs.negative_arm_result != MAV_RESULT_ACCEPTED
            and not obs.negative_armed
            and obs.negative_arm_prearm_text,
            obs.negative_arm_result,
        ),
        report.check("avoidance_proximity_healthy_after_stream", obs.proximity_healthy_after_stream),
        report.check(
            "avoidance_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("avoidance_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check(
            "avoidance_hover_rangefinder_aligned",
            obs.hover_rangefinder_aligned
            and obs.hover_rangefinder_m is not None
            and math.isfinite(obs.hover_rangefinder_m)
            and obs.hover_rangefinder_m > 0.0,
            obs.hover_rangefinder_m,
        ),
        report.check(
            "avoidance_3d_climb_descent_rangefinder",
            climb_ok and obs.vertical_supervisor_no_clamp_or_kill,
            f"peak={obs.peak_rangefinder_m:.2f} post={obs.post_descent_rangefinder_m}",
        ),
        report.check(
            "avoidance_attitude_within_tilt_limit",
            obs.attitude_state_seen
            and math.isfinite(obs.max_tilt_observed_deg)
            and 0.0 <= obs.max_tilt_observed_deg < AVOIDANCE_MAX_TILT_DEG,
            round(obs.max_tilt_observed_deg, 2) if math.isfinite(obs.max_tilt_observed_deg) else obs.max_tilt_observed_deg,
        ),
        report.check(
            "avoidance_ground_clearance_probe",
            obs.ground_clearance_clamp_blocked_down and obs.ground_clearance_clamp_allowed_up,
        ),
        report.check(
            "avoidance_autopilot_wall_braked",
            wall_ok and obs.wall_supervisor_no_clamp_or_kill,
            f"obs={obs.outbound_obstacle_frames} max={obs.max_along_with_wall_m:.2f} final={obs.final_along_with_wall_m:.2f}",
        ),
        report.check(
            "avoidance_software_obstacle_probe",
            obs.software_obstacle_clamp_blocked_fwd and obs.software_obstacle_clamp_allowed_back,
        ),
        report.check(
            "avoidance_report_only_fence_breach_guided",
            obs.report_only_breach_seen
            and obs.report_only_breach_type == FENCE_BREACH_BOUNDARY
            and obs.report_only_breach_mitigation == FENCE_MITIGATE_NONE
            and obs.report_only_breach_count >= 1
            and obs.report_only_stayed_guided
            and math.isfinite(obs.report_only_max_radius_m)
            and obs.report_only_max_radius_m >= AVOIDANCE_FENCE_RADIUS_M,
            f"r={obs.report_only_max_radius_m:.2f} type={obs.report_only_breach_type} mit={obs.report_only_breach_mitigation} guided={obs.report_only_stayed_guided}",
        ),
        report.check(
            "avoidance_software_fence_breach_suppressed",
            obs.software_fence_breach_suppressed,
        ),
        report.check("avoidance_rtl_ack_accepted", rtl_ack_ok, obs.rtl_ack_s),
        report.check(
            "avoidance_rtl_mode_entered",
            obs.rtl_mode_gcs
            and obs.rtl_mode_stays_rtl
            and not obs.rtl_mode_exited
            and obs.rtl_mode_adapter,
        ),
        report.check(
            "avoidance_rtl_fence_breach_cleared",
            obs.rtl_breach_cleared
            and (obs.rtl_statustext_cleared if fence_clear_statustext else True),
        ),
        report.check(
            "avoidance_altitude_before_rtl_4m",
            alt_before_ok,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else obs.altitude_before_rtl_m,
        ),
        report.check(
            "avoidance_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_altitude_m:.3f} final={obs.final_altitude_m:.3f}",
        ),
        report.check("avoidance_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("avoidance_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("avoidance_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("avoidance_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("avoidance_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "avoidance_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("avoidance_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("avoidance_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "avoidance_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "avoidance_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class GpsLandEscalationObservation:
    """Recorded observations for disarmed key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation & RC-kill priority."""

    key_a_verified_frames: int = 0
    key_b_rotation_sent: bool = False
    key_b_verified_frames: int = 0
    retired_key_a_inbound_rejected: bool = False
    retired_key_a_pose_unchanged: bool = False
    retired_key_a_cmd_rejected_by_autopilot: bool = False
    signed_home_ack_accepted: bool = False
    signed_home_position_aligned: bool = False
    signed_home_distance_m: float | None = None
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    clear_camera_kept: bool = False
    clear_camera_weight: float | None = None
    rain_wind_camera_weight: float | None = None
    bystander_camera_rejected: bool = False
    bystander_gnss_kept: bool = False
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    attitude_state_seen: bool = False
    max_tilt_observed_deg: float = 0.0
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_fix_type_after_loss: int | None = None
    supervisor_land_latched: bool = False
    supervisor_land_reason_seen: bool = False
    signed_land_command_count: int = 0
    rtl_command_not_sent: bool = True
    signed_land_ack_accepted: bool = False
    signed_land_ack_s: float | None = None
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    land_mode_response_s: float | None = None
    ekf_failsafe_seen: bool = False
    post_loss_nonzero_setpoints: int = 0
    non_guided_suppressed: bool = False
    no_fence_breach: bool = True
    altitude_before_loss_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    rc_kill_reported: bool = False
    rc_kill_outranked_land_escalation: bool = False
    rc_kill_no_extra_command_long: bool = False
    armed_last: bool = True
    last_custom_mode: int | None = None
    signed_frames_verified_final: int = 0
    signed_frames_sent_final: int = 0
    signature_errors_transition: int = 0
    signature_errors_delta: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_gps_land_escalation_observation(
    report: Report, obs: GpsLandEscalationObservation
) -> bool:
    """Check key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation, and RC-kill override fail-closed."""
    weather_ok = (
        obs.clear_camera_weight is not None
        and math.isfinite(obs.clear_camera_weight)
        and abs(obs.clear_camera_weight - 1.0) <= 0.02
        and obs.rain_wind_camera_weight is not None
        and math.isfinite(obs.rain_wind_camera_weight)
        and abs(obs.rain_wind_camera_weight - 0.28) <= 0.02
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and math.isfinite(obs.gps_loss_detected_s)
        and 0.0 <= obs.gps_loss_detected_s <= GPS_LAND_ESC_GPS_LOSS_LIMIT_S
        and obs.gps_fix_type_after_loss is not None
        and obs.gps_fix_type_after_loss < 3
    )
    ack_ok = (
        obs.signed_land_ack_accepted
        and obs.signed_land_ack_s is not None
        and math.isfinite(obs.signed_land_ack_s)
        and 0.0 <= obs.signed_land_ack_s <= GPS_LAND_ESC_ACK_LIMIT_S
    )
    land_time_ok = (
        obs.land_mode_response_s is not None
        and math.isfinite(obs.land_mode_response_s)
        and 0.0 <= obs.land_mode_response_s <= GPS_LAND_ESC_LAND_MODE_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_loss_m) and obs.altitude_before_loss_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= GPS_LAND_ESC_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check(
            "gps_land_esc_key_rotation_succeeded",
            obs.key_a_verified_frames >= 5
            and obs.key_b_rotation_sent
            and obs.key_b_verified_frames >= 10,
            f"a={obs.key_a_verified_frames} b={obs.key_b_verified_frames}",
        ),
        report.check(
            "gps_land_esc_retired_key_a_inbound_rejected",
            obs.retired_key_a_inbound_rejected and obs.retired_key_a_pose_unchanged,
        ),
        report.check(
            "gps_land_esc_retired_key_a_cmd_rejected",
            obs.retired_key_a_cmd_rejected_by_autopilot,
        ),
        report.check(
            "gps_land_esc_signed_home_position",
            obs.signed_home_ack_accepted
            and obs.signed_home_position_aligned
            and obs.signed_home_distance_m is not None
            and math.isfinite(obs.signed_home_distance_m)
            and 0.0 <= obs.signed_home_distance_m <= 2.0,
            obs.signed_home_distance_m,
        ),
        report.check("gps_land_esc_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("gps_land_esc_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "gps_land_esc_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("gps_land_esc_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("gps_land_esc_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "gps_land_esc_camera_weather_attention",
            obs.clear_camera_kept and weather_ok,
            f"clear={obs.clear_camera_weight} rain_wind={obs.rain_wind_camera_weight}",
        ),
        report.check(
            "gps_land_esc_bystander_camera_rejected",
            obs.bystander_camera_rejected and obs.bystander_gnss_kept,
        ),
        report.check(
            "gps_land_esc_follow_motion_2m",
            math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= GPS_LAND_ESC_MIN_MOTION_M,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("gps_land_esc_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "gps_land_esc_attitude_within_tilt_limit",
            obs.attitude_state_seen
            and math.isfinite(obs.max_tilt_observed_deg)
            and 0.0 <= obs.max_tilt_observed_deg < GPS_LAND_ESC_MAX_TILT_DEG,
            round(obs.max_tilt_observed_deg, 2) if math.isfinite(obs.max_tilt_observed_deg) else obs.max_tilt_observed_deg,
        ),
        report.check("gps_land_esc_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "gps_land_esc_gps_loss_detected",
            gps_loss_ok,
            f"s={obs.gps_loss_detected_s} fix={obs.gps_fix_type_after_loss}",
        ),
        report.check(
            "gps_land_esc_supervisor_land_latched",
            obs.supervisor_land_latched and obs.supervisor_land_reason_seen,
        ),
        report.check(
            "gps_land_esc_single_shot_signed_land_cmd",
            obs.signed_land_command_count == 1 and obs.rtl_command_not_sent,
            f"land_cmds={obs.signed_land_command_count} no_rtl={obs.rtl_command_not_sent}",
        ),
        report.check("gps_land_esc_signed_land_ack", ack_ok, obs.signed_land_ack_s),
        report.check(
            "gps_land_esc_land_mode_before_ekf",
            obs.land_mode_gcs
            and obs.land_mode_stays_land
            and not obs.land_mode_exited
            and obs.land_mode_adapter
            and not obs.ekf_failsafe_seen
            and land_time_ok,
            obs.land_mode_response_s,
        ),
        report.check(
            "gps_land_esc_post_loss_setpoints_zero",
            obs.post_loss_nonzero_setpoints == 0,
            obs.post_loss_nonzero_setpoints,
        ),
        report.check("gps_land_esc_non_guided_suppressed", obs.non_guided_suppressed),
        report.check("gps_land_esc_no_fence_breach", obs.no_fence_breach),
        report.check(
            "gps_land_esc_altitude_before_loss_4m",
            alt_before_ok,
            round(obs.altitude_before_loss_m, 3) if math.isfinite(obs.altitude_before_loss_m) else obs.altitude_before_loss_m,
        ),
        report.check(
            "gps_land_esc_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("gps_land_esc_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("gps_land_esc_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("gps_land_esc_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("gps_land_esc_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("gps_land_esc_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "gps_land_esc_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("gps_land_esc_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("gps_land_esc_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "gps_land_esc_rc_kill_outranks_escalation",
            obs.rc_kill_reported
            and obs.rc_kill_outranked_land_escalation
            and obs.rc_kill_no_extra_command_long,
        ),
        report.check(
            "gps_land_esc_signature_errors_exact",
            0 <= obs.signature_errors_transition <= 60
            and obs.signature_errors_delta == 1
            and obs.signed_frames_verified_final >= 50
            and obs.signed_frames_sent_final >= 30,
            f"sig_trans={obs.signature_errors_transition} sig_delta={obs.signature_errors_delta} verified={obs.signed_frames_verified_final} sent={obs.signed_frames_sent_final}",
        ),
        report.check(
            "gps_land_esc_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "gps_land_esc_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class HealthGatesObservation:
    """Observed live telemetry & SafetySupervisor health-gate outcomes."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_battery_ok: bool = False
    baseline_battery_voltage_v: float | None = None
    baseline_battery_remaining_pct: int | None = None
    baseline_ekf_healthy: bool = False
    baseline_ekf_max_variance: float | None = None
    baseline_vibration_seen: bool = False
    baseline_vibration_max_mps2: float | None = None
    baseline_vibration_clipping: int | None = None
    healthy_command_passed: bool = False
    sim_vib_set: bool = False
    elevated_vibration_max_mps2: float | None = None
    vibration_gate_passed_above: bool = False
    vibration_gate_clamped_below: bool = False
    sim_vib_restored: bool = False
    sim_batt_low_set: bool = False
    battery_low_state_seen: bool = False
    battery_low_voltage_v: float | None = None
    battery_ok_gate_clamped: bool = False
    battery_remaining_gate_passed: bool = False
    battery_remaining_gate_clamped: bool = False
    sim_batt_crt_set: bool = False
    battery_crt_state_seen: bool = False
    battery_crt_voltage_v: float | None = None
    altitude_before_ekf_m: float = 0.0
    sim_gps_disable_set: bool = False
    ekf_degraded_seen: bool = False
    ekf_degraded_max_variance: float | None = None
    ekf_degraded_flags: int | None = None
    mode_before_land_cmd: int | None = None
    ekf_failsafe_text_seen: bool = False
    ekf_supervisor_land_latched: bool = False
    ekf_supervisor_land_reason_seen: bool = False
    ekf_land_cmd_sent: bool = False
    ekf_land_ack_accepted: bool = False
    ekf_escalation_confirmed: bool = False
    land_mode_gcs: bool = False
    land_mode_adapter: bool = False
    land_mode_stays_land: bool = False
    gcs_land_mode_exited: bool = False
    post_degrade_setpoints_zero: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def evaluate_health_gates_observation(report: Report, obs: HealthGatesObservation) -> bool:
    """Record every live health_gates check fail-closed and return overall pass."""
    results = [
        report.check("health_gates_modes_available", obs.modes_available),
        report.check("health_gates_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("health_gates_ground_landed_state", obs.ground_landed_state_seen),
        report.check("health_gates_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("health_gates_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "health_gates_baseline_battery_ok",
            obs.baseline_battery_ok
            and obs.baseline_battery_voltage_v is not None
            and math.isfinite(obs.baseline_battery_voltage_v)
            and 11.0 <= obs.baseline_battery_voltage_v <= 14.0
            and obs.baseline_battery_remaining_pct is not None
            and 0 <= obs.baseline_battery_remaining_pct <= 100,
            f"v={obs.baseline_battery_voltage_v!r} rem={obs.baseline_battery_remaining_pct!r}",
        ),
        report.check(
            "health_gates_baseline_ekf_healthy",
            obs.baseline_ekf_healthy
            and obs.baseline_ekf_max_variance is not None
            and math.isfinite(obs.baseline_ekf_max_variance)
            and 0.0 <= obs.baseline_ekf_max_variance < HEALTH_GATES_EKF_MAX_VAR,
            obs.baseline_ekf_max_variance,
        ),
        report.check(
            "health_gates_baseline_vibration_seen",
            obs.baseline_vibration_seen
            and obs.baseline_vibration_max_mps2 is not None
            and math.isfinite(obs.baseline_vibration_max_mps2)
            and obs.baseline_vibration_max_mps2 >= 0.0
            and obs.baseline_vibration_clipping is not None
            and obs.baseline_vibration_clipping >= 0,
            f"max={obs.baseline_vibration_max_mps2!r} clip={obs.baseline_vibration_clipping!r}",
        ),
        report.check("health_gates_healthy_command_passed", obs.healthy_command_passed),
        report.check(
            "health_gates_vibration_gate_clamped",
            obs.sim_vib_set
            and obs.sim_vib_restored
            and obs.baseline_vibration_max_mps2 is not None
            and math.isfinite(obs.baseline_vibration_max_mps2)
            and obs.elevated_vibration_max_mps2 is not None
            and math.isfinite(obs.elevated_vibration_max_mps2)
            and obs.elevated_vibration_max_mps2 >= HEALTH_GATES_VIB_TARGET_MPS2
            and obs.elevated_vibration_max_mps2 > obs.baseline_vibration_max_mps2 * 2.0
            and obs.vibration_gate_passed_above
            and obs.vibration_gate_clamped_below,
            f"base={obs.baseline_vibration_max_mps2!r} elev={obs.elevated_vibration_max_mps2!r}",
        ),
        report.check(
            "health_gates_battery_low_state_seen",
            obs.sim_batt_low_set
            and obs.battery_low_state_seen
            and obs.battery_low_voltage_v is not None
            and math.isfinite(obs.battery_low_voltage_v)
            and 8.0 <= obs.battery_low_voltage_v <= HEALTH_GATES_BATT_LOW_TEST_VOLT + 0.25,
            obs.battery_low_voltage_v,
        ),
        report.check("health_gates_battery_ok_gate_clamped", obs.battery_ok_gate_clamped),
        report.check(
            "health_gates_battery_remaining_gate_clamped",
            obs.battery_remaining_gate_passed and obs.battery_remaining_gate_clamped,
        ),
        report.check(
            "health_gates_battery_crt_state_seen",
            obs.sim_batt_crt_set
            and obs.battery_crt_state_seen
            and obs.battery_crt_voltage_v is not None
            and math.isfinite(obs.battery_crt_voltage_v)
            and 8.0 <= obs.battery_crt_voltage_v <= HEALTH_GATES_BATT_CRT_TEST_VOLT + 0.25,
            obs.battery_crt_voltage_v,
        ),
        report.check(
            "health_gates_altitude_before_ekf_4m",
            math.isfinite(obs.altitude_before_ekf_m) and obs.altitude_before_ekf_m >= 4.0,
            round(obs.altitude_before_ekf_m, 3) if math.isfinite(obs.altitude_before_ekf_m) else None,
        ),
        report.check("health_gates_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "health_gates_ekf_degraded_seen",
            obs.ekf_degraded_seen,
            f"var={obs.ekf_degraded_max_variance!r} flags={obs.ekf_degraded_flags!r}",
        ),
        report.check(
            "health_gates_mode_guided_before_land_cmd",
            obs.guided_custom_mode is not None
            and obs.mode_before_land_cmd == obs.guided_custom_mode
            and not obs.ekf_failsafe_text_seen,
            f"mode_before={obs.mode_before_land_cmd!r} guided={obs.guided_custom_mode!r} "
            f"ekf_fs_txt={obs.ekf_failsafe_text_seen!r}",
        ),
        report.check(
            "health_gates_ekf_supervisor_land_latched",
            obs.ekf_supervisor_land_latched and obs.ekf_supervisor_land_reason_seen,
        ),
        report.check("health_gates_ekf_land_cmd_sent", obs.ekf_land_cmd_sent),
        report.check("health_gates_ekf_land_ack_accepted", obs.ekf_land_ack_accepted),
        report.check("health_gates_ekf_escalation_confirmed", obs.ekf_escalation_confirmed),
        report.check(
            "health_gates_land_mode_confirmed",
            obs.land_mode_gcs
            and obs.land_mode_adapter
            and obs.land_mode_stays_land
            and not obs.gcs_land_mode_exited,
        ),
        report.check(
            "health_gates_post_degrade_setpoints_zero",
            obs.post_degrade_setpoints_zero,
        ),
        report.check(
            "health_gates_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("health_gates_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("health_gates_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("health_gates_sim_hit_ground", obs.sim_hit_ground),
        report.check("health_gates_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("health_gates_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "health_gates_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("health_gates_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "health_gates_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= HEALTH_GATES_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("health_gates_no_fence_breach", obs.no_fence_breach),
        report.check(
            "health_gates_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "health_gates_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class ParamAuditReplayObservation:
    """Observed live param-audit, GNSS/board-voltage gating, decision audit & offline replay outcomes."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    interval_acks_accepted: bool = False
    ground_landed_state_seen: bool = False
    audited_params_ok: bool = False
    audited_param_count: int = 0
    param_index_read_ok: bool = False
    vfr_hud_received: bool = False
    vfr_hud_airborne_throttle_ok: bool = False
    power_status_received: bool = False
    board_voltage_v: float | None = None
    board_voltage_pass_ok: bool = False
    board_voltage_clamp_ok: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_supervised_pass: bool = False
    sim_gps_numsats_set: bool = False
    sats_low_clamped: bool = False
    sats_low_observed: int | None = None
    sim_gps_numsats_restored: bool = False
    sats_restored_passed: bool = False
    sim_gps_acc_set: bool = False
    h_acc_high_clamped: bool = False
    h_acc_high_observed_m: float | None = None
    sim_gps_acc_restored: bool = False
    h_acc_restored_passed: bool = False
    live_hdop_observed: float | None = None
    hdop_pass_ok: bool = False
    hdop_clamp_ok: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_json_roundtrip_ok: bool = False
    privacy_strip_ok: bool = False
    replay_params_matched: bool = False
    replay_vfr_and_power_matched: bool = False
    replay_degraded_gnss_observed: bool = False
    replay_audit_parity_exact: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_privacy_no_lat_lon: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def param_audit_replay_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_count: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity between live and replay audits."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_count or len(replay_decisions) != expected_count:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_count
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("gps_satellites_low", 0)) >= 1
        and int(live_reasons.get("gps_h_acc_high", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_param_audit_replay_observation(
    report: Report, obs: ParamAuditReplayObservation
) -> bool:
    """Record every live param_audit_replay check fail-closed and return overall pass."""
    results = [
        report.check("par_modes_available", obs.modes_available),
        report.check("par_interval_acks_accepted", obs.interval_acks_accepted),
        report.check("par_ground_landed_state", obs.ground_landed_state_seen),
        report.check(
            "par_serial1_param_audit",
            obs.audited_params_ok
            and obs.audited_param_count == len(PARAM_AUDIT_REPLAY_AUDIT_NAMES)
            and obs.param_index_read_ok,
            f"count={obs.audited_param_count} idx_ok={obs.param_index_read_ok}",
        ),
        report.check(
            "par_vfr_hud_live",
            obs.vfr_hud_received and obs.vfr_hud_airborne_throttle_ok,
        ),
        report.check(
            "par_power_status_and_voltage_bracket",
            obs.power_status_received
            and obs.board_voltage_v is not None
            and math.isfinite(obs.board_voltage_v)
            and abs(obs.board_voltage_v - 5.0) <= 0.15
            and obs.board_voltage_pass_ok
            and obs.board_voltage_clamp_ok,
            f"vcc={obs.board_voltage_v!r} pass={obs.board_voltage_pass_ok} clamp={obs.board_voltage_clamp_ok}",
        ),
        report.check("par_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("par_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check("par_baseline_supervised_pass", obs.baseline_supervised_pass),
        report.check(
            "par_gps_sats_gate",
            obs.sim_gps_numsats_set
            and obs.sats_low_clamped
            and obs.sats_low_observed is not None
            and obs.sats_low_observed <= PARAM_AUDIT_REPLAY_LOW_SATS
            and obs.sim_gps_numsats_restored
            and obs.sats_restored_passed,
            f"obs_sats={obs.sats_low_observed!r}",
        ),
        report.check(
            "par_gps_h_acc_gate",
            obs.sim_gps_acc_set
            and obs.h_acc_high_clamped
            and obs.h_acc_high_observed_m is not None
            and math.isfinite(obs.h_acc_high_observed_m)
            and obs.h_acc_high_observed_m >= 2.0
            and obs.sim_gps_acc_restored
            and obs.h_acc_restored_passed,
            f"obs_h_acc={obs.h_acc_high_observed_m!r}",
        ),
        report.check(
            "par_gps_hdop_bracket",
            obs.live_hdop_observed is not None
            and math.isfinite(obs.live_hdop_observed)
            and 1.0 < obs.live_hdop_observed < 2.0
            and obs.hdop_pass_ok
            and obs.hdop_clamp_ok,
            f"hdop={obs.live_hdop_observed!r}",
        ),
        report.check(
            "par_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else None,
        ),
        report.check("par_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "par_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "par_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("par_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("par_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("par_sim_hit_ground", obs.sim_hit_ground),
        report.check("par_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("par_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "par_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("par_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "par_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= PARAM_AUDIT_REPLAY_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("par_no_fence_breach", obs.no_fence_breach),
        report.check(
            "par_capture_json_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_json_roundtrip_ok
            and obs.privacy_strip_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check(
            "par_replay_telemetry_parity",
            obs.replay_params_matched
            and obs.replay_vfr_and_power_matched
            and obs.replay_degraded_gnss_observed
            and obs.replay_disarmed_final,
        ),
        report.check("par_replay_audit_parity_exact", obs.replay_audit_parity_exact),
        report.check(
            "par_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("par_audit_privacy_no_lat_lon", obs.audit_privacy_no_lat_lon),
        report.check(
            "par_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "par_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


@dataclass
class PilotTakeoverActuatorObservation:
    """Collected live observations for Scenario #18 (`pilot_takeover_actuator`)."""

    modes_available: bool = False
    guided_custom_mode: int | None = None
    loiter_custom_mode: int | None = None
    rtl_custom_mode: int | None = None
    autopilot_version_received: bool = False
    firmware_version_matched: bool = False
    firmware_custom_hash_matched: bool = False
    firmware_capabilities_ok: bool = False
    interval_acks_accepted: bool = False
    nav_controller_output_received: bool = False
    system_time_received: bool = False
    system_time_monotonic_ok: bool = False
    system_time_rollback_count: int = 0
    system_time_max_rollback_ms: int = 0
    servo_output_raw_received: bool = False
    ground_landed_state_seen: bool = False
    checked_arm_accepted: bool = False
    in_air_landed_state_seen: bool = False
    baseline_guided_follow_pass: bool = False
    nominal_hover_max_motor_us: int | None = None
    pilot_loiter_mode_adapter: bool = False
    pilot_loiter_mode_gcs: bool = False
    pilot_takeover_clamped_zero: bool = False
    pilot_takeover_zero_fighting: bool = False
    pilot_return_guided_ok: bool = False
    post_takeover_follow_resumed: bool = False
    sim_engine_fail_set: bool = False
    sim_engine_mul_set: bool = False
    saturated_motor1_peak_us: int | None = None
    servo_saturation_clamped: bool = False
    sim_engine_mul_restored: bool = False
    post_recovery_motor1_us: int | None = None
    post_recovery_follow_passed: bool = False
    altitude_before_rtl_m: float = 0.0
    rtl_ack_accepted: bool = False
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_mode_stays_rtl: bool = False
    gcs_rtl_mode_exited: bool = False
    min_altitude_m: float = float("inf")
    final_altitude_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter: bool = False
    armed_last: bool = True
    gcs_rearmed_after_disarm: bool = False
    gcs_disarmed: bool = False
    adapter_disarmed: bool = False
    disarm_s: float | None = None
    no_fence_breach: bool = True
    captured_frame_count: int = 0
    captured_frames_dropped: int = 0
    capture_envelope_roundtrip_ok: bool = False
    privacy_strip_policy_ok: bool = False
    replay_telemetry_parity_ok: bool = False
    replay_audit_parity_exact: bool = False
    replay_framing_errors: int = 0
    replay_disarmed_final: bool = False
    audit_privacy_clean: bool = False
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_statustexts: list[str] = field(default_factory=list)


def pilot_takeover_actuator_decisions_match(
    live_audit: dict[str, object],
    replay_audit: dict[str, object],
    expected_count: int,
) -> bool:
    """Verify aggregate AND step-by-step per-decision parity for Scenario #18."""
    live_reasons = live_audit.get("reason_counts")
    replay_reasons = replay_audit.get("reason_counts")
    if not isinstance(live_reasons, dict) or not isinstance(replay_reasons, dict):
        return False
    live_decisions = live_audit.get("decisions")
    replay_decisions = replay_audit.get("decisions")
    if not isinstance(live_decisions, list) or not isinstance(replay_decisions, list):
        return False
    if len(live_decisions) != expected_count or len(replay_decisions) != expected_count:
        return False
    return (
        live_audit.get("total_decisions") == replay_audit.get("total_decisions") == expected_count
        and live_audit.get("clamped_decisions") == replay_audit.get("clamped_decisions")
        and live_audit.get("passed_decisions") == replay_audit.get("passed_decisions")
        and live_audit.get("kill_latched_decisions") == replay_audit.get("kill_latched_decisions")
        and live_reasons == replay_reasons
        and int(live_reasons.get("autopilot_non_guided", 0)) >= 1
        and int(live_reasons.get("servo_output_saturated", 0)) >= 1
        and all(
            isinstance(ld, dict)
            and isinstance(rd, dict)
            and ld.get("seq") == rd.get("seq")
            and ld.get("clamped") == rd.get("clamped")
            and ld.get("kill_latched") == rd.get("kill_latched")
            and ld.get("reasons") == rd.get("reasons")
            and ld.get("safe_command") == rd.get("safe_command")
            for ld, rd in zip(live_decisions, replay_decisions)
        )
    )


def evaluate_pilot_takeover_actuator_observation(
    report: Report, obs: PilotTakeoverActuatorObservation
) -> bool:
    """Record every live pilot_takeover_actuator check fail-closed and return overall pass."""
    results = [
        report.check("pta_modes_available", obs.modes_available),
        report.check(
            "pta_autopilot_version_and_capabilities",
            obs.autopilot_version_received
            and obs.firmware_version_matched
            and obs.firmware_custom_hash_matched
            and obs.firmware_capabilities_ok,
        ),
        report.check("pta_interval_acks_accepted", obs.interval_acks_accepted),
        report.check(
            "pta_nav_and_servo_streams_live",
            obs.nav_controller_output_received and obs.servo_output_raw_received,
        ),
        report.check(
            "pta_system_time_monotonic",
            obs.system_time_received
            and obs.system_time_monotonic_ok
            and obs.system_time_rollback_count == 0
            and obs.system_time_max_rollback_ms == 0,
            f"rollbacks={obs.system_time_rollback_count} max_ms={obs.system_time_max_rollback_ms}",
        ),
        report.check("pta_ground_landed_state", obs.ground_landed_state_seen),
        report.check("pta_checked_arm_accepted", obs.checked_arm_accepted),
        report.check("pta_in_air_landed_state", obs.in_air_landed_state_seen),
        report.check(
            "pta_baseline_guided_follow_pass",
            obs.baseline_guided_follow_pass
            and obs.nominal_hover_max_motor_us is not None
            and 1100 <= obs.nominal_hover_max_motor_us < PILOT_TAKEOVER_SATURATION_US,
            f"hover_max_us={obs.nominal_hover_max_motor_us!r}",
        ),
        report.check(
            "pta_pilot_takeover_loiter_mode",
            obs.pilot_loiter_mode_adapter and obs.pilot_loiter_mode_gcs,
        ),
        report.check(
            "pta_pilot_takeover_clamped",
            obs.pilot_takeover_clamped_zero and obs.pilot_takeover_zero_fighting,
        ),
        report.check(
            "pta_pilot_return_guided_resumed",
            obs.pilot_return_guided_ok and obs.post_takeover_follow_resumed,
        ),
        report.check(
            "pta_motor_saturation_gate",
            obs.sim_engine_fail_set
            and obs.sim_engine_mul_set
            and obs.saturated_motor1_peak_us is not None
            and obs.saturated_motor1_peak_us >= PILOT_TAKEOVER_SATURATION_US
            and obs.servo_saturation_clamped,
            f"peak_m1_us={obs.saturated_motor1_peak_us!r}",
        ),
        report.check(
            "pta_motor_recovery_resumed",
            obs.sim_engine_mul_restored
            and obs.post_recovery_motor1_us is not None
            and obs.post_recovery_motor1_us < PILOT_TAKEOVER_SATURATION_US
            and obs.post_recovery_follow_passed,
            f"rec_m1_us={obs.post_recovery_motor1_us!r}",
        ),
        report.check(
            "pta_altitude_before_rtl_4m",
            math.isfinite(obs.altitude_before_rtl_m) and obs.altitude_before_rtl_m >= 4.0,
            round(obs.altitude_before_rtl_m, 3) if math.isfinite(obs.altitude_before_rtl_m) else None,
        ),
        report.check("pta_rtl_ack_accepted", obs.rtl_ack_accepted),
        report.check(
            "pta_rtl_mode_confirmed",
            obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_mode_stays_rtl
            and not obs.gcs_rtl_mode_exited,
        ),
        report.check(
            "pta_descended_to_touchdown",
            math.isfinite(obs.min_altitude_m)
            and math.isfinite(obs.final_altitude_m)
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_altitude_m <= 0.6
            and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_altitude_m <= 0.6,
            f"min={obs.min_altitude_m:.2f} final={obs.final_altitude_m:.2f}"
            if math.isfinite(obs.min_altitude_m) and math.isfinite(obs.final_altitude_m)
            else None,
        ),
        report.check("pta_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("pta_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("pta_sim_hit_ground", obs.sim_hit_ground),
        report.check("pta_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check("pta_disarm_statustext_adapter", obs.disarm_statustext_adapter),
        report.check(
            "pta_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and not obs.armed_last,
        ),
        report.check("pta_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check(
            "pta_auto_disarm_time",
            obs.disarm_s is not None and 0.0 < obs.disarm_s <= PILOT_TAKEOVER_DISARM_LIMIT_S,
            obs.disarm_s,
        ),
        report.check("pta_no_fence_breach", obs.no_fence_breach),
        report.check(
            "pta_capture_envelope_and_privacy_strip",
            obs.captured_frame_count > 0
            and obs.captured_frames_dropped == 0
            and obs.capture_envelope_roundtrip_ok
            and obs.privacy_strip_policy_ok,
            f"frames={obs.captured_frame_count} dropped={obs.captured_frames_dropped}",
        ),
        report.check("pta_replay_telemetry_parity", obs.replay_telemetry_parity_ok and obs.replay_disarmed_final),
        report.check("pta_replay_audit_parity_exact", obs.replay_audit_parity_exact),
        report.check(
            "pta_replay_framing_errors_zero",
            obs.replay_framing_errors == 0,
            obs.replay_framing_errors,
        ),
        report.check("pta_audit_privacy_clean", obs.audit_privacy_clean),
        report.check(
            "pta_adapter_framing_errors_zero",
            obs.adapter_framing_errors_delta == 0,
            obs.adapter_framing_errors_delta,
        ),
        report.check(
            "pta_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


class SelectiveDropTransport:
    """Test/SITL transport wrapper selectively dropping targeted COMMAND_LONG or COMMAND_ACK frames."""

    def __init__(self, inner, *, lock: threading.RLock | None = None) -> None:
        self._inner = inner
        self._lock = lock if lock is not None else threading.RLock()
        self._signing: MavlinkSigning | None = None
        self._drop_outbound_cmd: int | None = None
        self._drop_outbound_remaining: int = 0
        self._drop_inbound_ack_cmd: int | None = None
        self.dropped_outbound_confirmations: list[int] = []
        self.dropped_inbound_acks: int = 0

    @property
    def inner(self):
        return self._inner

    def set_signing(self, signing: MavlinkSigning | None) -> None:
        with self._lock:
            self._signing = signing

    def set_drop_outbound_command(self, command: int, count: int) -> None:
        if isinstance(command, bool) or not isinstance(command, int) or not 0 <= command <= 0xFFFF:
            raise ValueError("command must be an int in 0..65535")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("count must be a non-negative int")
        with self._lock:
            self._drop_outbound_cmd = command if count > 0 else None
            self._drop_outbound_remaining = count

    def set_drop_inbound_ack(self, command: int | None) -> None:
        if command is not None and (
            isinstance(command, bool) or not isinstance(command, int) or not 0 <= command <= 0xFFFF
        ):
            raise ValueError("command must be None or an int in 0..65535")
        with self._lock:
            self._drop_inbound_ack_cmd = command

    def clear_drops(self) -> None:
        with self._lock:
            self._drop_outbound_cmd = None
            self._drop_outbound_remaining = 0
            self._drop_inbound_ack_cmd = None

    def send(self, datagram: bytes) -> None:
        with self._lock:
            if self._drop_outbound_cmd is not None and self._drop_outbound_remaining > 0:
                try:
                    fr = decode_frame(datagram, signing=self._signing, commit_signature=False)
                except MavlinkError:
                    fr = None
                if (
                    fr is not None
                    and fr.msgid == MSG_COMMAND_LONG
                    and int(fr.fields["command"]) == self._drop_outbound_cmd
                ):
                    self._drop_outbound_remaining -= 1
                    self.dropped_outbound_confirmations.append(int(fr.fields["confirmation"]))
                    return
            self._inner.send(datagram)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        with self._lock:
            try:
                raw = list(self._inner.poll(max_datagrams=max_datagrams))[:max_datagrams]
            except TypeError:
                raw = list(self._inner.poll())[:max_datagrams]
            if self._drop_inbound_ack_cmd is None:
                return raw
            kept: list[bytes] = []
            for dgram in raw:
                try:
                    fr = decode_frame(dgram, signing=self._signing, commit_signature=False)
                except MavlinkError:
                    fr = None
                if (
                    fr is not None
                    and fr.msgid == MSG_COMMAND_ACK
                    and int(fr.fields["command"]) == self._drop_inbound_ack_cmd
                ):
                    self.dropped_inbound_acks += 1
                    continue
                kept.append(dgram)
            return kept

    @property
    def local_address(self):
        return getattr(self._inner, "local_address")

    @property
    def peer(self):
        return getattr(self._inner, "peer", None)

    @property
    def link_state(self) -> str:
        state = getattr(self._inner, "link_state", None)
        return state if isinstance(state, str) else "unknown"

    @property
    def source_rejected(self) -> int:
        value = getattr(self._inner, "source_rejected", 0)
        return value if isinstance(value, int) else 0

    @property
    def transport_errors(self) -> int:
        value = getattr(self._inner, "transport_errors", 0)
        return value if isinstance(value, int) else 0

    @property
    def last_error(self) -> str | None:
        value = getattr(self._inner, "last_error", None)
        return value if isinstance(value, str) else None

    def close(self) -> None:
        with self._lock:
            closer = getattr(self._inner, "close", None)
            if callable(closer):
                closer()


@dataclass
class ImpairedEscalationObservation:
    """Recorded observations for wire-seq baseline, STATUSTEXT reassembly, dropped COMMAND_LONG(RTL) retries, and dropped COMMAND_ACK(LAND) mode confirmation."""

    signed_stream_verified: int = 0
    interval_ack_accepted: bool = False
    ground_landed_state_ok: bool = False
    valid_arm_result: int | None = None
    valid_armed: bool = False
    in_air_landed_state_ok: bool = False
    adapter_sys_status_seen: bool = False
    follow_motion_m: float = 0.0
    follow_no_clamp_or_kill: bool = True
    wire_seq_gap_events_clean: int = -1
    wire_seq_gap_frames_clean: int = -1
    legacy_seq_gap_events_clean: int = 0
    legacy_seq_gap_frames_clean: int = 0
    unknown_msgid_delta_clean: int = 0
    statustext_utf8_reassembled_ok: bool = False
    statustext_utf8_chunk_count: int = 0
    statustext_incomplete_dropped: int = 0
    escalation_order: list[str] = field(default_factory=list)
    rtl_dropped_confirmations: list[int] = field(default_factory=list)
    rtl_stayed_guided_during_drops: bool = False
    rtl_supervisor_confirmed: bool = False
    rtl_supervisor_attempts: int = 0
    rtl_supervisor_exhausted: bool = False
    rtl_supervisor_last_ack_result: int | None = None
    rtl_pending_confirmation: int | None = None
    rtl_pending_attempts: int = 0
    rtl_pending_ack_accepted: bool = False
    rtl_command_long_count: int = 0
    rtl_mode_gcs: bool = False
    rtl_mode_adapter: bool = False
    rtl_response_s: float | None = None
    rtl_non_guided_suppressed: bool = False
    rtl_post_dropout_setpoints_count: int = 0
    rtl_post_dropout_nonzero_setpoints: int = 0
    guided_recovery_ack_accepted: bool = False
    guided_restored_gcs: bool = False
    guided_restored_adapter: bool = False
    supervisor_reset_clean: bool = False
    sim_gps_disable_set: bool = False
    gps_loss_detected_s: float | None = None
    gps_fix_type_after_loss: int | None = None
    land_dropped_ack_count: int = 0
    land_adapter_ack_is_none: bool = False
    wire_seq_gap_events_post_ack_drop: int = 0
    land_supervisor_confirmed: bool = False
    land_supervisor_attempts: int = 0
    land_supervisor_exhausted: bool = False
    land_supervisor_last_ack_result: int | None = None
    land_command_long_count: int = 0
    land_mode_gcs: bool = False
    land_mode_stays_land: bool = False
    land_mode_exited: bool = False
    land_mode_adapter: bool = False
    land_mode_response_s: float | None = None
    ekf_failsafe_seen: bool = False
    land_post_loss_setpoints_count: int = 0
    land_post_loss_nonzero_setpoints: int = 0
    land_non_guided_suppressed: bool = False
    no_fence_breach: bool = True
    altitude_before_land_m: float = 0.0
    min_global_rel_alt_m: float = float("inf")
    final_global_rel_alt_m: float = float("inf")
    ext_state_landing_seen: bool = False
    ext_state_on_ground_final: bool = False
    sim_hit_ground_seen: bool = False
    disarm_statustext_gcs: bool = False
    disarm_statustext_adapter_reassembled: bool = False
    gcs_disarmed: bool = False
    gcs_rearmed_after_disarm: bool = False
    adapter_disarmed: bool = False
    disarm_time_s: float | None = None
    armed_last: bool = True
    last_custom_mode: int | None = None
    signed_frames_verified_final: int = 0
    signed_frames_sent_final: int = 0
    signature_errors_transition: int = 0
    signature_errors_delta: int = 0
    adapter_framing_errors_startup: int = 0
    adapter_framing_errors_delta: int = 0
    adapter_unknown_msgid_count: int = 0
    adapter_decode_counter_consistent: bool = False
    statustexts: list[str] = field(default_factory=list)
    adapter_reassembled_statustexts: list[str] = field(default_factory=list)


def evaluate_impaired_escalation_observation(
    report: Report, obs: ImpairedEscalationObservation
) -> bool:
    """Fail-closed checks for --scenario impaired_escalation."""
    rtl_time_ok = (
        obs.rtl_response_s is not None
        and math.isfinite(obs.rtl_response_s)
        and 0.5 <= obs.rtl_response_s <= IMPAIRED_ESC_RTL_RESPONSE_LIMIT_S
    )
    gps_loss_ok = (
        obs.gps_loss_detected_s is not None
        and math.isfinite(obs.gps_loss_detected_s)
        and 0.0 <= obs.gps_loss_detected_s <= IMPAIRED_ESC_GPS_LOSS_LIMIT_S
        and obs.gps_fix_type_after_loss is not None
        and obs.gps_fix_type_after_loss < 3
    )
    land_time_ok = (
        obs.land_mode_response_s is not None
        and math.isfinite(obs.land_mode_response_s)
        and 0.0 <= obs.land_mode_response_s <= IMPAIRED_ESC_LAND_MODE_LIMIT_S
    )
    alt_before_ok = (
        math.isfinite(obs.altitude_before_land_m) and obs.altitude_before_land_m >= 4.0
    )
    touchdown_ok = (
        math.isfinite(obs.min_global_rel_alt_m)
        and math.isfinite(obs.final_global_rel_alt_m)
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.min_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
        and COMBINED_TOUCHDOWN_MIN_ALT_M <= obs.final_global_rel_alt_m <= COMBINED_TOUCHDOWN_ALT_M
    )
    disarm_time_ok = (
        obs.disarm_time_s is not None
        and math.isfinite(obs.disarm_time_s)
        and 0.0 <= obs.disarm_time_s <= IMPAIRED_ESC_DISARM_LIMIT_S
    )
    framing_ok = (
        0 <= obs.adapter_framing_errors_startup <= MAX_STARTUP_FRAMING_ERRORS
        and obs.adapter_framing_errors_delta == 0
    )
    results = [
        report.check("imp_esc_interval_ack_accepted", obs.interval_ack_accepted),
        report.check("imp_esc_ground_landed_state", obs.ground_landed_state_ok),
        report.check(
            "imp_esc_checked_arm_accepted",
            obs.valid_arm_result == MAV_RESULT_ACCEPTED and obs.valid_armed,
            obs.valid_arm_result,
        ),
        report.check("imp_esc_in_air_landed_state", obs.in_air_landed_state_ok),
        report.check("imp_esc_adapter_sys_status_received", obs.adapter_sys_status_seen),
        report.check(
            "imp_esc_follow_motion_2m",
            math.isfinite(obs.follow_motion_m) and obs.follow_motion_m >= IMPAIRED_ESC_MIN_MOTION_M,
            round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else obs.follow_motion_m,
        ),
        report.check("imp_esc_follow_no_clamp_or_kill", obs.follow_no_clamp_or_kill),
        report.check(
            "imp_esc_wire_seq_zero_gap_under_clean_link",
            obs.wire_seq_gap_events_clean == 0
            and obs.wire_seq_gap_frames_clean == 0
            and obs.legacy_seq_gap_events_clean > 0
            and obs.legacy_seq_gap_frames_clean > 0
            and obs.unknown_msgid_delta_clean > 0,
            f"wire=({obs.wire_seq_gap_events_clean},{obs.wire_seq_gap_frames_clean}) "
            f"legacy=({obs.legacy_seq_gap_events_clean},{obs.legacy_seq_gap_frames_clean}) "
            f"unk={obs.unknown_msgid_delta_clean}",
        ),
        report.check(
            "imp_esc_statustext_utf8_multichunk_reassembled",
            obs.statustext_utf8_reassembled_ok
            and obs.statustext_utf8_chunk_count == 3
            and obs.statustext_incomplete_dropped == 0,
            f"chunks={obs.statustext_utf8_chunk_count} dropped={obs.statustext_incomplete_dropped}",
        ),
        report.check(
            "imp_esc_dropout_escalation_order_valid",
            obs.escalation_order
            == ["tracking", "dead_reckoning", "hold", "return_home_requested"],
            obs.escalation_order,
        ),
        report.check(
            "imp_esc_rtl_first_two_attempts_dropped",
            obs.rtl_dropped_confirmations == [0, 1] and obs.rtl_stayed_guided_during_drops,
            obs.rtl_dropped_confirmations,
        ),
        report.check(
            "imp_esc_rtl_retry_confirmed_at_confirmation_2",
            obs.rtl_supervisor_confirmed
            and obs.rtl_supervisor_attempts == 3
            and not obs.rtl_supervisor_exhausted
            and obs.rtl_supervisor_last_ack_result == MAV_RESULT_ACCEPTED
            and obs.rtl_pending_confirmation == 2
            and obs.rtl_pending_attempts == 3
            and obs.rtl_pending_ack_accepted,
            f"att={obs.rtl_supervisor_attempts} conf={obs.rtl_pending_confirmation} ack={obs.rtl_supervisor_last_ack_result}",
        ),
        report.check(
            "imp_esc_rtl_no_extra_commands_after_confirm",
            obs.rtl_command_long_count == 3,
            obs.rtl_command_long_count,
        ),
        report.check(
            "imp_esc_rtl_mode_entered",
            obs.rtl_mode_gcs and obs.rtl_mode_adapter and rtl_time_ok,
            obs.rtl_response_s,
        ),
        report.check(
            "imp_esc_rtl_non_guided_and_zero_setpoints",
            obs.rtl_non_guided_suppressed
            and obs.rtl_post_dropout_setpoints_count > 0
            and obs.rtl_post_dropout_nonzero_setpoints == 0,
            f"total={obs.rtl_post_dropout_setpoints_count} nonzero={obs.rtl_post_dropout_nonzero_setpoints}",
        ),
        report.check(
            "imp_esc_guided_recovery_and_reset",
            obs.guided_recovery_ack_accepted
            and obs.guided_restored_gcs
            and obs.guided_restored_adapter
            and obs.supervisor_reset_clean,
        ),
        report.check("imp_esc_sim_gps_disable_set", obs.sim_gps_disable_set),
        report.check(
            "imp_esc_gps_loss_detected",
            gps_loss_ok,
            f"s={obs.gps_loss_detected_s} fix={obs.gps_fix_type_after_loss}",
        ),
        report.check(
            "imp_esc_land_ack_dropped_in_transport",
            obs.land_dropped_ack_count >= 1
            and obs.land_adapter_ack_is_none
            and obs.wire_seq_gap_events_post_ack_drop >= 1,
            f"dropped={obs.land_dropped_ack_count} wire_gaps={obs.wire_seq_gap_events_post_ack_drop}",
        ),
        report.check(
            "imp_esc_land_confirmed_via_mode_transition",
            obs.land_supervisor_confirmed
            and 1 <= obs.land_supervisor_attempts <= 3
            and not obs.land_supervisor_exhausted
            and obs.land_supervisor_last_ack_result is None
            and obs.land_command_long_count == obs.land_supervisor_attempts,
            f"att={obs.land_supervisor_attempts} cmds={obs.land_command_long_count} ack={obs.land_supervisor_last_ack_result}",
        ),
        report.check(
            "imp_esc_land_mode_before_ekf",
            obs.land_mode_gcs
            and obs.land_mode_stays_land
            and not obs.land_mode_exited
            and obs.land_mode_adapter
            and not obs.ekf_failsafe_seen
            and land_time_ok,
            obs.land_mode_response_s,
        ),
        report.check(
            "imp_esc_land_post_loss_setpoints_zero",
            obs.land_post_loss_setpoints_count > 0
            and obs.land_post_loss_nonzero_setpoints == 0
            and obs.land_non_guided_suppressed,
            f"total={obs.land_post_loss_setpoints_count} nonzero={obs.land_post_loss_nonzero_setpoints}",
        ),
        report.check("imp_esc_no_fence_breach", obs.no_fence_breach),
        report.check(
            "imp_esc_altitude_before_land_4m",
            alt_before_ok,
            round(obs.altitude_before_land_m, 3) if math.isfinite(obs.altitude_before_land_m) else obs.altitude_before_land_m,
        ),
        report.check(
            "imp_esc_descended_to_touchdown",
            touchdown_ok,
            f"min={obs.min_global_rel_alt_m:.3f} final={obs.final_global_rel_alt_m:.3f}",
        ),
        report.check("imp_esc_ext_state_landing_seen", obs.ext_state_landing_seen),
        report.check("imp_esc_ext_state_on_ground_final", obs.ext_state_on_ground_final),
        report.check("imp_esc_sim_hit_ground", obs.sim_hit_ground_seen),
        report.check("imp_esc_disarm_statustext_gcs", obs.disarm_statustext_gcs),
        report.check(
            "imp_esc_disarm_statustext_adapter_reassembled",
            obs.disarm_statustext_adapter_reassembled,
        ),
        report.check(
            "imp_esc_gcs_auto_disarmed",
            obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm,
        ),
        report.check("imp_esc_adapter_auto_disarmed", obs.adapter_disarmed),
        report.check("imp_esc_auto_disarm_time", disarm_time_ok, obs.disarm_time_s),
        report.check(
            "imp_esc_signed_traffic_and_errors_clean",
            0 <= obs.signature_errors_transition <= 60
            and obs.signature_errors_delta == 0
            and obs.signed_frames_verified_final >= 50
            and obs.signed_frames_sent_final >= 30,
            f"sig_trans={obs.signature_errors_transition} sig_delta={obs.signature_errors_delta} verified={obs.signed_frames_verified_final} sent={obs.signed_frames_sent_final}",
        ),
        report.check(
            "imp_esc_adapter_framing_errors_zero",
            framing_ok,
            f"startup={obs.adapter_framing_errors_startup} delta={obs.adapter_framing_errors_delta}",
        ),
        report.check(
            "imp_esc_adapter_unknown_msgid_split",
            obs.adapter_unknown_msgid_count > 0 and obs.adapter_decode_counter_consistent,
            obs.adapter_unknown_msgid_count,
        ),
    ]
    return all(results)


class HarnessFailure(RuntimeError):
    pass


_STOP_SIGNAL: int | None = None
_CLEANING_UP = False


def _handle_stop(signum: int, _frame: object) -> None:
    """Turn SIGTERM/SIGINT into a failure so the normal cleanup path runs."""
    global _STOP_SIGNAL
    if _STOP_SIGNAL is not None:
        return
    _STOP_SIGNAL = signum
    if not _CLEANING_UP:
        name = signal.Signals(signum).name
        raise HarnessFailure(f"interrupted by {name}")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Report:
    def __init__(self) -> None:
        self.started_at = utc_now()
        self.finished_at: str | None = None
        self.pass_ = False
        self.checks: dict[str, bool] = {}
        self.metrics: dict[str, object] = {}
        self.timings: dict[str, float] = {}
        self.failures: list[str] = []
        self.notes: list[str] = []
        self.preflight: dict[str, object] = {}
        self.ports: dict[str, int] = {}
        self.paths: dict[str, str] = {}
        self.command: list[str] = []
        self.env: dict[str, object] = {}
        self.cleanup: dict[str, object] = {}
        self.sitl_pid: int | None = None
        self.report_path: Path | None = None
        self.fatal: str | None = None
        self.non_fatal: set[str] = set()
        self.scenario = "default"
        self.profile = DEFAULT_PROFILE

    def check(self, name: str, ok: bool, detail: str | None = None) -> bool:
        self.checks[name] = bool(ok)
        if not ok:
            text = name if detail is None else f"{name}: {detail}"
            self.failures.append(text)
        return bool(ok)

    def require(self, name: str, ok: bool, detail: str | None = None) -> None:
        if not self.check(name, ok, detail):
            raise HarnessFailure(name if detail is None else f"{name}: {detail}")

    def metric(self, name: str, value: object) -> None:
        self.metrics[name] = value

    def timing(self, name: str, value: float) -> None:
        self.timings[name] = round(float(value), 4)

    def note(self, text: str) -> None:
        self.notes.append(text)

    def write(self) -> None:
        self.finished_at = utc_now()
        self.pass_ = (
            bool(self.checks)
            and all(ok for name, ok in self.checks.items() if name not in self.non_fatal)
            and not self.fatal
        )
        payload = {
            "harness": "follow-me-drone-agent/tools/sitl_bridge_live_harness.py",
            "schema": 1,
            "profile": self.profile,
            "scenario": self.scenario,
            "pass": self.pass_,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "fatal": self.fatal,
            "checks": self.checks,
            "metrics": self.metrics,
            "timings_s": self.timings,
            "failures": self.failures,
            "non_fatal": sorted(self.non_fatal),
            "notes": self.notes,
            "preflight": self.preflight,
            "ports": self.ports,
            "paths": self.paths,
            "command": self.command,
            "environment": self.env,
            "cleanup": self.cleanup,
            "sitl_pid": self.sitl_pid,
        }
        if self.report_path is None:
            raise RuntimeError("report_path was never assigned")
        self.report_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _bind_port(kind: int, port: int = 0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, kind)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    return sock


def _port_occupied(kind: int, port: int) -> bool:
    """Probe without SO_REUSEADDR, so a UDP occupant using reuse is still seen."""
    sock = socket.socket(socket.AF_INET, kind)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        return True
    finally:
        sock.close()
    return False


def _arducopter_pids() -> set[int]:
    if shutil.which("pgrep") is None:
        return set()
    result = subprocess.run(["pgrep", "-x", "arducopter"], capture_output=True, text=True, check=False)
    return set(result.stdout.split())


def _ephemeral(kind: int, held: list[socket.socket], used: set[int], *, above: int = 2000) -> int:
    while True:
        sock = _bind_port(kind)
        port = sock.getsockname()[1]
        if port <= above or port in used:
            sock.close()
            continue
        held.append(sock)
        used.add(port)
        return port


def reserve_ports() -> tuple[dict[str, int], list[socket.socket], list[str]]:
    """Reserve every port SITL or the harness may bind.

    The base block is reserved defensively: serial0..2 are all overridden, so in
    the observed run only serial0 and serial2 bind, each to its explicit port, and
    the base block stays free; a future serial override change may need it.
    Port 9555 is SITL's Irlock port derived for instance 55 (9005 + 55*10), not a
    generic external port; real occupancy of either protocol is recorded as a warning.
    """
    held: list[socket.socket] = []
    ports: dict[str, int] = {}
    used: set[int] = set()
    warnings: list[str] = []
    ports["bridge"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["rc"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["sim_in"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["sim_out"] = _ephemeral(socket.SOCK_DGRAM, held, used)
    ports["serial2"] = _ephemeral(socket.SOCK_STREAM, held, used)
    ports["gcs"] = _ephemeral(socket.SOCK_STREAM, held, used)
    while True:
        base = _ephemeral(socket.SOCK_STREAM, held, used)
        if base + 8 > 65000:
            continue
        block: list[socket.socket] = []
        try:
            for offset in (2, 3, 5, 6, 7, 8):
                block.append(_bind_port(socket.SOCK_STREAM, base + offset))
        except OSError:
            for sock in block:
                sock.close()
            continue
        held.extend(block)
        used.update(base + offset for offset in (2, 3, 5, 6, 7, 8))
        ports["base"] = base
        break
    for kind, label in ((socket.SOCK_STREAM, "tcp"), (socket.SOCK_DGRAM, "udp")):
        if _port_occupied(kind, 9555):
            warnings.append(
                f"port 9555/{label} is occupied (SITL Irlock for instance {INSTANCE}); "
                "external console/Irlock collision possible"
            )
            continue
        try:
            held.append(_bind_port(kind, 9555))
        except OSError:
            warnings.append(
                f"port 9555/{label} is occupied (SITL Irlock for instance {INSTANCE}); "
                "external console/Irlock collision possible"
            )
    return ports, held, warnings


class RcSender(threading.Thread):
    def __init__(self, port: int) -> None:
        super().__init__(name="rc-sender", daemon=True)
        self.port = port
        self.kill = False
        self.neutral = False
        self.mode_pwm = 1500
        self._stop_event = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._was_started = False
        self._closed = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        next_t = time.monotonic()
        while not self._stop_event.is_set():
            values = [1500] * 16
            values[2] = 1000 if self.neutral else 1500
            values[4] = max(1000, min(2000, int(self.mode_pwm)))
            values[5] = 1800 if self.kill else 1000
            try:
                self._sock.sendto(struct.pack("<16H", *values), ("127.0.0.1", self.port))
            except OSError:
                pass
            next_t += 1.0 / RC_HZ
            self._stop_event.wait(max(0.0, next_t - time.monotonic()))

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass
        if not self._closed:
            self._closed = True
            self._sock.close()


class GcsHeartbeat(threading.Thread):
    """Send a real GCS heartbeat from the connected master, pausable for failsafe.

    The bridge heartbeat is system 1 component 190, so only this system-255
    heartbeat updates ArduPilot's `SYSID_MYGCS` last-seen time. Pausing stops the
    sends but leaves the GCS TCP connection and every non-GCS process running.
    """

    def __init__(self, master) -> None:
        super().__init__(name="gcs-heartbeat", daemon=True)
        self.master = master
        self.error: str | None = None
        self.sent = 0
        self._paused = threading.Event()
        self._stop_event = threading.Event()
        self._send_lock = threading.RLock()
        self._was_started = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        while not self._stop_event.is_set():
            if not self._paused.is_set():
                try:
                    with self._send_lock:
                        if not self._paused.is_set() and not self._stop_event.is_set():
                            self.master.mav.heartbeat_send(
                                MAV_TYPE_GCS,
                                MAV_AUTOPILOT_INVALID,
                                0,
                                0,
                                0,
                            )
                            self.sent += 1
                except Exception as exc:  # pragma: no cover - diagnostic only
                    self.error = f"{type(exc).__name__}: {exc}"
            self._stop_event.wait(0.5)

    def pause(self) -> None:
        self._paused.set()
        with self._send_lock:
            pass

    def resume(self) -> None:
        self._paused.clear()

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass


class Poller(threading.Thread):
    def __init__(self, adapter: MavlinkAdapter, lock: "threading.RLock") -> None:
        super().__init__(name="adapter-poller", daemon=True)
        self.adapter = adapter
        self.lock = lock
        self._stop_event = threading.Event()
        self.error: str | None = None
        self._was_started = False

    def start(self) -> None:
        self._was_started = True
        super().start()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                with self.lock:
                    self.adapter.poll()
            except Exception as exc:  # pragma: no cover - diagnostic only
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop_event.wait(0.05)

    def stop(self) -> None:
        self._stop_event.set()
        if self._was_started:
            try:
                self.join(timeout=2.0)
            except RuntimeError:
                pass


def adapter_arguments() -> dict[str, object]:
    return dict(
        system_id=1,
        # ArduPilot drops packets whose sysid+compid equal its own (1/1) in
        # MAVLink_routing::check_and_forward, so the bridge uses the planner
        # component id instead of 1.
        component_id=190,
        target_system=1,
        target_component=1,
        accept_system_id=1,
        kill_channel=6,
        kill_threshold_us=1500,
        hover_speed_mps=2.0,
        climb_speed_mps=1.0,
        yaw_rate_dps=60.0,
        stale_after_s=2.0,
        heartbeat_interval_s=0.5,
    )


class Runner:
    def __init__(
        self,
        report: Report,
        temp: Path,
        proc: subprocess.Popen,
        master,
        transport,
        adapter,
        lock: "threading.RLock",
    ) -> None:
        self.report = report
        self.temp = temp
        self.proc = proc
        self.master = master
        self.transport = transport
        self.adapter = adapter
        self.lock = lock
        self.council = Council(speed_scale_mps=adapter.hover_speed_mps)
        self.supervisor: SafetySupervisor | None = None
        self.last_command: Command | None = None
        self.anchor_t = 0.0
        self.anchor_e = 0.0
        self.anchor_n = 0.0
        self.anchor_heading = 0.0
        self.start_e = 0.0
        self.start_n = 0.0
        self.forward_raw_positive = False
        self.forward_frame = False
        self.along_track_max = 0.0
        self.forward_unlatched = True
        self.forward_no_kill = True
        self.forward_no_geofence = True
        self.zero_seen = False
        self.zero_violations = 0
        self.first_zero_t: float | None = None
        self.kill_checked = False
        self.release_checked = False

    def guided(self) -> None:
        mapping = self.master.mode_mapping() or {}
        if "GUIDED" not in mapping:
            raise HarnessFailure("GUIDED missing from mode mapping")
        guided = int(mapping["GUIDED"])
        self.master.mav.set_mode_send(
            self.master.target_system,
            mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            guided,
        )
        deadline = time.monotonic() + 10.0
        confirmed = 0
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=1.0)
            if hb is None or hb.get_srcSystem() != self.master.target_system:
                continue
            if hb.custom_mode == guided:
                confirmed += 1
                if confirmed >= 3:
                    break
        self.report.check("guided_heartbeats_3", confirmed >= 3, f"got {confirmed}")
        self.report.check("guided_custom_mode", confirmed >= 1)
        self.report.check("guided_flightmode", self.master.flightmode == "GUIDED", self.master.flightmode)
        self.report.require("guided_confirmed", confirmed >= 3 and self.master.flightmode == "GUIDED")

    def param(self, name: str) -> float | None:
        self.master.mav.param_request_read_send(
            self.master.target_system, self.master.target_component, name.encode(), -1
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
            if msg is not None and msg.param_id == name:
                return float(msg.param_value)
        return None

    def set_param(self, name: str, value: float, param_type: int, timeout: float = 3.0) -> float | None:
        self.master.mav.param_set_send(
            self.master.target_system,
            self.master.target_component,
            name.encode(),
            float(value),
            param_type,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="PARAM_VALUE", blocking=True, timeout=0.5)
            if msg is not None and msg.param_id.rstrip("\x00") == name:
                return float(msg.param_value)
        return None

    def arm_checked(
        self,
        obs: FailsafeObservation | None = None,
        phase: str = "negative",
        timeout: float = 10.0,
    ) -> tuple[int | None, bool]:
        """Arm with GCS arming checks enabled (no force bit).

        STATUSTEXT pre-arm messages are fed to `obs` so the rejection reason is
        observable instead of being swallowed by `recv_match`.
        """
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            1,
            0,
            0,
            0,
            0,
            0,
            0,
        )
        deadline = time.monotonic() + timeout
        result: int | None = None
        last_send = time.monotonic()
        while time.monotonic() < deadline:
            msg = self.master.recv_msg()
            if msg is None:
                if result is not None:
                    break
                if time.monotonic() - last_send > 2.0:
                    self.master.mav.command_long_send(
                        self.master.target_system,
                        self.master.target_component,
                        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                        0,
                        1,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                    )
                    last_send = time.monotonic()
                time.sleep(0.02)
                continue
            if obs is not None:
                self.ingest_failsafe(obs, [msg], phase=phase)
            if (
                msg.get_type() == "COMMAND_ACK"
                and msg.command == mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM
            ):
                result = int(msg.result)
                if result != mavutil.mavlink.MAV_RESULT_IN_PROGRESS:
                    break
        deadline = time.monotonic() + 5.0
        armed = False
        while time.monotonic() < deadline:
            msg = self.master.recv_msg()
            if msg is None:
                time.sleep(0.02)
                continue
            if obs is not None:
                self.ingest_failsafe(obs, [msg], phase=phase)
            if msg.get_type() == "HEARTBEAT" and msg.get_srcSystem() == self.master.target_system:
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                if armed:
                    break
        return result, armed

    def wait_ekf(self) -> None:
        required = mavutil.mavlink.EKF_POS_HORIZ_ABS | mavutil.mavlink.EKF_POS_VERT_ABS
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        flags = 0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="EKF_STATUS_REPORT", blocking=True, timeout=2.0)
            if msg is None:
                continue
            flags = int(msg.flags)
            if flags & required == required:
                self.report.metric("ekf_flags", flags)
                self.report.timing("ekf_ready_s", BOOT_TIMEOUT_S - (deadline - time.monotonic()))
                return
        self.report.metric("ekf_flags", flags)
        self.report.require("ekf_position_flags", False, f"flags={flags}")

    def arm(self) -> None:
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
            0,
            1,
            21196,
            0,
            0,
            0,
            0,
            0,
        )
        deadline = time.monotonic() + 10.0
        ack = None
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="COMMAND_ACK", blocking=True, timeout=1.0)
            if msg is not None and msg.command == mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM:
                ack = msg
                break
        self.report.require("arm_ack_accepted", ack is not None and ack.result == MAV_RESULT_ACCEPTED)
        deadline = time.monotonic() + 5.0
        armed = False
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=0.5)
            if hb is not None and hb.get_srcSystem() == self.master.target_system:
                armed = bool(hb.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                if armed:
                    break
        self.report.require("armed_bit", armed)

    def takeoff(self) -> None:
        self.master.mav.command_long_send(
            self.master.target_system,
            self.master.target_component,
            mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            5.0,
        )
        deadline = time.monotonic() + 10.0
        ack = None
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="COMMAND_ACK", blocking=True, timeout=1.0)
            if msg is not None and msg.command == mavutil.mavlink.MAV_CMD_NAV_TAKEOFF:
                ack = msg
                break
        self.report.require("takeoff_ack", ack is not None and ack.result == MAV_RESULT_ACCEPTED)

        deadline = time.monotonic() + 40.0
        reached = False
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="GLOBAL_POSITION_INT", blocking=True, timeout=1.0)
            if msg is None:
                continue
            if msg.relative_alt / 1000.0 >= 3.0:
                reached = True
                break
        self.report.require("air_altitude_3m", reached)
        self.report.require("air_state_active", self.wait_air_state())

        self.wait_stable_hover()
        hover_altitude = self.report.metrics.get("hover_altitude_m")
        self.report.check(
            "hover_altitude_4_5_5_5m",
            isinstance(hover_altitude, (int, float)) and 4.5 <= hover_altitude <= 5.5,
            hover_altitude,
        )
        self.report.require("adapter_altitude_2_5m", self.adapter.altitude_m() >= 2.5, f"{self.adapter.altitude_m():.2f}")

    def wait_air_state(self) -> bool:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            hb = self.master.recv_match(type="HEARTBEAT", blocking=True, timeout=0.5)
            if hb is None or hb.get_srcSystem() != self.master.target_system:
                continue
            armed = bool(hb.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            if armed and hb.system_status == mavutil.mavlink.MAV_STATE_ACTIVE:
                return True
        return False

    def wait_stable_hover(self) -> None:
        samples: list[tuple[float, float, float]] = []
        start = time.monotonic()
        deadline = start + 20.0
        while time.monotonic() < deadline:
            msg = self.master.recv_match(type="GLOBAL_POSITION_INT", blocking=True, timeout=0.5)
            if msg is None:
                continue
            now = time.monotonic()
            alt = msg.relative_alt / 1000.0
            vz = msg.vz / 100.0
            samples.append((now, alt, vz))
            recent = [row for row in samples if now - row[0] <= 2.0]
            if len(recent) >= 3:
                span = recent[-1][0] - recent[0][0]
                lo = min(a for _, a, _ in recent)
                hi = max(a for _, a, _ in recent)
                calm = all(abs(v) <= 0.3 for _, _, v in recent)
                self.report.metric("hover_altitude_m", round(sum(a for _, a, _ in recent) / len(recent), 3))
                if span >= 1.5 and hi - lo <= 0.3 and calm:
                    self.report.timing("hover_stable_s", now - start)
                    self.report.metric("hover_altitude_range_m", hi - lo)
                    return
        recent = [row for row in samples if time.monotonic() - row[0] <= 2.0]
        if recent:
            self.report.metric("hover_altitude_m", round(sum(a for _, a, _ in recent) / len(recent), 3))
        self.report.metric("hover_sample_count", len(samples))
        self.report.metric("hover_last_span_s", round(recent[-1][0] - recent[0][0], 3) if len(recent) >= 2 else 0.0)
        self.report.metric("hover_last_range_m", round(max(a for _, a, _ in recent) - min(a for _, a, _ in recent), 3) if recent else None)
        self.report.metric("hover_last_max_vz_mps", round(max(abs(v) for _, _, v in recent), 3) if recent else None)
        self.report.require("stable_hover", False)

    def wait_fresh_adapter(self, adapter: MavlinkAdapter, timeout: float = 20.0) -> float:
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            with self.lock:
                adapter.poll()
            if adapter.fresh():
                return time.monotonic() - start
            time.sleep(0.05)
        raise HarnessFailure("adapter telemetry never became fresh")

    def setup_supervisor(
        self, *, max_radius_m: float = 30.0, max_altitude_m: float = 10.0
    ) -> SafetySupervisor:
        pose = self.adapter.pose()
        supervisor = SafetySupervisor(
            SafetyEnvelope(
                max_radius_m=max_radius_m,
                min_altitude_m=1.5,
                max_altitude_m=max_altitude_m,
                home_en=(pose.east, pose.north),
            )
        )
        supervisor.reset_kill(confirmed_disarmed=True)
        self.supervisor = supervisor
        return supervisor

    def fence_params(self, report: Report, scenario: str) -> dict[str, float | None]:
        expected = fence_expected(scenario)
        values = {name: self.param(name) for name in expected}
        report.metric("fence_params", values)
        mismatches = fence_param_mismatches(values, scenario)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"fence_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("fence_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def fence_tick(self, command: Command):
        with self.lock:
            return self.supervisor.step_adapter(self.adapter, command, now=self.adapter.now())

    def failsafe_params(self, report: Report, scenario: str) -> dict[str, float | None]:
        expected = failsafe_expected(scenario)
        values = {name: self.param(name) for name in expected}
        report.metric("failsafe_params", values)
        mismatches = failsafe_param_mismatches(values, scenario)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"failsafe_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("failsafe_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def combined_params(self, report: Report) -> dict[str, float | None]:
        expected = combined_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("combined_params", values)
        mismatches = combined_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"combined_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("combined_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def polygon_params(self, report: Report) -> dict[str, float | None]:
        expected = polygon_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("polygon_params", values)
        mismatches = polygon_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"polygon_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("polygon_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def dynamic_rtl_params(self, report: Report) -> dict[str, float | None]:
        expected = dynamic_rtl_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("dynamic_rtl_params", values)
        mismatches = dynamic_rtl_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"dynamic_rtl_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("dynamic_rtl_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def exclusion_params(self, report: Report) -> dict[str, float | None]:
        expected = exclusion_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("exclusion_params", values)
        mismatches = exclusion_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"exclusion_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("exclusion_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def signed_rtl_params(self, report: Report) -> dict[str, float | None]:
        expected = signed_rtl_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("signed_rtl_params", values)
        mismatches = signed_rtl_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"signed_rtl_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("signed_rtl_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def gnss_land_params(self, report: Report) -> dict[str, float | None]:
        expected = gnss_land_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("gnss_land_params", values)
        mismatches = gnss_land_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"gnss_land_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("gnss_land_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def link_recovery_params(self, report: Report) -> dict[str, float | None]:
        expected = link_recovery_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("link_recovery_params", values)
        mismatches = link_recovery_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"link_recovery_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("link_recovery_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def avoidance_params(self, report: Report) -> dict[str, float | None]:
        expected = avoidance_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("avoidance_params", values)
        mismatches = avoidance_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"avoidance_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("avoidance_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def gps_land_escalation_params(self, report: Report) -> dict[str, float | None]:
        expected = gps_land_escalation_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("gps_land_escalation_params", values)
        mismatches = gps_land_escalation_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"gps_land_esc_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("gps_land_esc_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def impaired_escalation_params(self, report: Report) -> dict[str, float | None]:
        expected = impaired_escalation_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("impaired_escalation_params", values)
        mismatches = impaired_escalation_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(f"imp_esc_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}")
        report.require("imp_esc_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def health_gates_params(self, report: Report) -> dict[str, float | None]:
        expected = health_gates_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("health_gates_params", values)
        mismatches = health_gates_param_mismatches(values)
        for name, want in expected.items():
            ok = values[name] is not None and math.isfinite(values[name]) and abs(values[name] - want) <= 0.01
            report.check(
                f"health_gates_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("health_gates_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def param_audit_replay_params(self, report: Report) -> dict[str, float | None]:
        expected = param_audit_replay_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("param_audit_replay_params", values)
        mismatches = param_audit_replay_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"par_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("par_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def pilot_takeover_actuator_params(self, report: Report) -> dict[str, float | None]:
        expected = pilot_takeover_actuator_expected()
        values = {name: self.param(name) for name in expected}
        report.metric("pilot_takeover_actuator_params", values)
        mismatches = pilot_takeover_actuator_param_mismatches(values)
        for name, want in expected.items():
            ok = (
                values[name] is not None
                and math.isfinite(values[name])
                and abs(values[name] - want) <= 0.01
            )
            report.check(
                f"pta_param_{name.lower()}", ok, f"{values[name]!r} expected {want:g}"
            )
        report.require("pta_params_applied", not mismatches, "; ".join(mismatches))
        return values

    def ingest_failsafe(
        self,
        obs: FailsafeObservation,
        messages: list[object],
        *,
        phase: str,
        rtl_custom_mode: int | None = None,
    ) -> None:
        for msg in messages:
            kind = msg.get_type()
            if kind == "STATUSTEXT":
                if msg.get_srcSystem() != self.master.target_system:
                    continue
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                text = str(getattr(msg, "text", ""))
                obs.statustexts.append(text)
                if _is_failsafe_text(obs.marker, text):
                    if phase == "negative":
                        obs.negative_failsafe_seen = True
                    else:
                        obs.failsafe_statustext_seen = True
                if _is_prearm_text(obs.marker, text):
                    obs.prearm_statustext_seen = True
                if _is_cleared_text(obs.marker, text):
                    obs.cleared_statustext_seen = True
            elif kind == "HEARTBEAT":
                if msg.get_srcSystem() != self.master.target_system:
                    continue
                if msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                    continue
                status = int(msg.system_status)
                if status == MAV_STATE_CRITICAL:
                    if phase == "negative":
                        obs.negative_status_critical = True
                    else:
                        obs.status_critical_seen = True
                elif phase == "clear":
                    obs.clear_status_ok = True
                obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
                obs.last_custom_mode = int(msg.custom_mode)
                if rtl_custom_mode is not None:
                    obs.mode_response_last = obs.last_custom_mode == rtl_custom_mode
                    if obs.mode_response_last:
                        obs.mode_response = True

    def failsafe_tick(
        self, obs: FailsafeObservation, *, phase: str, rtl_custom_mode: int | None = None
    ) -> None:
        if self.supervisor is not None:
            safe = self.fence_tick(Command(0.0, 0.0, 0.0))
            obs.supervisor_tick_count += 1
            if safe.clamped or any(
                reason.startswith(("geofence", "altitude")) for reason in safe.reasons
            ):
                obs.supervisor_clamped = True
            if safe.kill_latched:
                obs.supervisor_kill = True
        self.ingest_failsafe(
            obs, _drain_messages(self.master), phase=phase, rtl_custom_mode=rtl_custom_mode
        )

    def wait_failsafe_event(
        self,
        obs: FailsafeObservation,
        *,
        phase: str,
        timeout: float,
        rtl_custom_mode: int | None = None,
    ) -> float | None:
        start = time.monotonic()
        deadline = start + timeout
        while time.monotonic() < deadline:
            self.failsafe_tick(obs, phase=phase, rtl_custom_mode=rtl_custom_mode)
            if phase == "negative":
                if obs.negative_failsafe_seen and obs.negative_status_critical:
                    return time.monotonic() - start
            elif obs.failsafe_statustext_seen and obs.status_critical_seen:
                return time.monotonic() - start
            time.sleep(TICK_S)
        return None

    def wait_failsafe_clear(self, obs: FailsafeObservation, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.failsafe_tick(obs, phase="clear")
            if obs.cleared_statustext_seen and obs.clear_status_ok:
                return True
            time.sleep(TICK_S)
        return False

    def clamp_phase(self) -> None:
        """Exercise a temporary supervisor against live pose/altitude.

        The main supervisor and its state are untouched. Radius is measured from
        the current pose with a 0.1 m envelope; the temporary altitude ceiling is
        set 0.25 m below the sampled live altitude.
        """
        with self.lock:
            pose = self.adapter.pose()
            altitude = self.adapter.altitude_m()
            now = self.adapter.now()
        report = self.report
        report.metric("clamp_radius_pose_en", [round(pose.east, 3), round(pose.north, 3)])
        report.metric("clamp_altitude_before_m", round(altitude, 3))
        # The 0.25 m margin exceeds observed hover jitter, so a live re-poll
        # during step_adapter cannot cross back above the exact ceiling.
        ceiling_m = max(0.2, altitude - 0.25)
        report.metric("clamp_altitude_ceiling_m", ceiling_m)

        radius_supervisor = SafetySupervisor(
            SafetyEnvelope(max_radius_m=0.1, min_altitude_m=0.0, max_altitude_m=30.0, home_en=(pose.east, pose.north))
        )
        with self.lock:
            radius_safe = radius_supervisor.step_adapter(
                self.adapter,
                Command(0.0, 1.0, 0.0),
                now=now,
                dt=0.2,
                max_speed_mps=1.0,
                max_climb_mps=1.0,
            )
        report.metric("clamp_radius_forward", radius_safe.command.forward)
        report.check("clamp_radius_reason", "geofence_radius" in radius_safe.reasons, radius_safe.reasons)
        report.check("clamp_radius_clamped", radius_safe.clamped)
        report.check(
            "clamp_radius_forward_reduced",
            0.0 <= radius_safe.command.forward < 1.0,
            radius_safe.command.forward,
        )

        altitude_supervisor = SafetySupervisor(
            SafetyEnvelope(
                max_radius_m=50.0,
                min_altitude_m=0.0,
                max_altitude_m=ceiling_m,
                home_en=(pose.east, pose.north),
            )
        )
        with self.lock:
            altitude_safe = altitude_supervisor.step_adapter(
                self.adapter,
                Command(0.0, 0.0, 1.0),
                now=self.adapter.now(),
                dt=0.2,
                max_speed_mps=1.0,
                max_climb_mps=1.0,
            )
        report.metric("clamp_altitude_climb", altitude_safe.command.climb)
        report.check("clamp_altitude_reason", "altitude_ceiling" in altitude_safe.reasons, altitude_safe.reasons)
        report.check("clamp_altitude_clamped", altitude_safe.clamped)
        report.check("clamp_altitude_climb_zero", altitude_safe.command.climb == 0.0, altitude_safe.command.climb)

    def reading(self) -> Reading:
        pose = self.adapter.pose()
        elapsed = max(0.0, self.adapter.now() - self.anchor_t)
        east = self.anchor_e + 1.0 * elapsed * math.sin(math.radians(self.anchor_heading))
        north = self.anchor_n + 1.0 * elapsed * math.cos(math.radians(self.anchor_heading))
        estimate = offset_estimate(east - pose.east, north - pose.north, 1.0, pose.heading_deg)
        return Reading("phone_gnss", estimate, age_s=0.0)

    def tick(self) -> tuple[object, object]:
        with self.lock:
            now = self.adapter.now()
            result = self.council.tick([self.reading()], Conditions(), now=now, pose=self.adapter.pose())
            if result.hold_last_command and self.last_command is not None:
                command = self.last_command
            else:
                command = result.command
                self.last_command = command
            safe = self.supervisor.step_adapter(self.adapter, command, now=now)
            return result, safe

    def outbound_frames_since(self, mark: int) -> list[tuple[float, bytes]]:
        log = list(self.transport.sent_log)
        return log[mark:]

    def id84_since(
        self, mark: int, *, signing: MavlinkSigning | None = None
    ) -> list[tuple[float, bytes, dict[str, float]]]:
        rows = []
        for stamp, datagram in self.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram, signing=signing, commit_signature=False)
            except MavlinkError:
                continue
            if frame.msgid == MSG_SET_POSITION_TARGET_LOCAL_NED:
                rows.append((stamp, datagram, dict(frame.fields)))
        return rows

    @staticmethod
    def all_zero(fields: dict[str, float]) -> bool:
        return (
            fields["vx"] == 0.0
            and fields["vy"] == 0.0
            and fields["vz"] == 0.0
            and fields["yaw_rate"] == 0.0
        )

    def observe_setpoints(self, mark: int, phase: str) -> None:
        for _stamp, _datagram, fields in self.id84_since(mark):
            zero = self.all_zero(fields)
            if phase == "forward":
                if fields["vx"] > 0.0 and "first_forward_vx_mps" not in self.report.metrics:
                    self.report.metric("first_forward_vx_mps", fields["vx"])
                if 0.4 <= fields["vx"] <= 1.4 and fields["vy"] == 0.0 and fields["yaw_rate"] == 0.0:
                    if int(fields["type_mask"]) == TYPE_MASK_VELOCITY_YAW_RATE:
                        self.forward_frame = True
                        self.report.metric("forward_frame_vx_mps", fields["vx"])
                        self.report.metric("forward_frame_mask", int(fields["type_mask"]))
                        self.report.metric("forward_frame_vy_mps", fields["vy"])
                        self.report.metric("forward_frame_yaw_rate_rps", fields["yaw_rate"])
            elif phase in ("kill", "release", "relatch"):
                if self.zero_seen and not zero:
                    self.zero_violations += 1
                elif zero and not self.zero_seen:
                    self.zero_seen = True
                    self.first_zero_t = time.monotonic()

    def update_along(self) -> float:
        pose = self.adapter.pose()
        h = math.radians(self.anchor_heading)
        along = (pose.east - self.start_e) * math.sin(h) + (pose.north - self.start_n) * math.cos(h)
        self.along_track_max = max(self.along_track_max, along)
        return along

    def drive_for(self, seconds: float, *, phase: str = "forward", until=None) -> None:
        deadline = time.monotonic() + seconds
        next_t = time.monotonic()
        while time.monotonic() < deadline:
            mark = len(self.transport.sent_log)
            result, safe = self.tick()
            self.observe_setpoints(mark, phase)
            self.update_along()
            if phase == "forward":
                if result.command.forward > 0.0:
                    self.forward_raw_positive = True
                self.forward_no_kill = self.forward_no_kill and not safe.kill_latched and self.adapter.kill_reason() is None
                self.forward_no_geofence = self.forward_no_geofence and not any(
                    reason.startswith("geofence") for reason in safe.reasons
                )
                self.forward_unlatched = self.forward_unlatched and not safe.kill_latched
            if until is not None and until():
                return
            next_t += TICK_S
            time.sleep(max(0.0, next_t - time.monotonic()))

    def wait_report_rc(self, threshold: int, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            channels = self.transport.last_rc_channels
            if channels is not None and channels[5] >= threshold:
                return True
            time.sleep(0.05)
        return False

    def wait_zero(self, timeout: float = 0.5) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.zero_seen:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            time.sleep(0.05)
        return self.zero_seen

    def drift_for(self, seconds: float) -> float:
        start_pose = self.adapter.pose()
        start = time.monotonic()
        peak = 0.0
        samples: list[tuple[float, float, float]] = []
        while time.monotonic() - start < seconds:
            mark = len(self.transport.sent_log)
            self.tick()
            self.observe_setpoints(mark, "kill")
            self.update_along()
            pose = self.adapter.pose()
            elapsed = time.monotonic() - start
            distance = math.hypot(pose.east - start_pose.east, pose.north - start_pose.north)
            peak = max(peak, distance)
            velocity = self.transport.last_velocity_ne
            speed = math.hypot(*velocity) if velocity is not None else None
            samples.append((round(elapsed, 2), round(distance, 3), round(speed, 3) if speed is not None else -1.0))
            time.sleep(0.05)
        self.report.metric("kill_drift_samples", samples)
        return peak

    def ensure_guided_armed(self) -> None:
        if self.master.flightmode != "GUIDED":
            self.guided()
        if not self.master.motors_armed():
            self.arm()
            self.takeoff()


def _drain_messages(master) -> list[object]:
    messages: list[object] = []
    while True:
        msg = master.recv_msg()
        if msg is None:
            return messages
        messages.append(msg)


def _fence_ingest(
    obs: FenceObservation,
    events: list[dict[str, int]],
    messages: list[object],
    distance_m: float,
    radius_m: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            fields = fence_status_fields(msg)
            events.append(fields)
            if fields["breach_status"]:
                if not obs.breach_status_seen:
                    obs.breach_status_seen = True
                    obs.breach_type = fields["breach_type"]
                    obs.breach_distance_m = distance_m
                    obs.breach_event = fields
                obs.breach_count = max(obs.breach_count, fields["breach_count"])
            else:
                if not obs.initial_status_seen:
                    obs.initial_status_seen = True
                if obs.breach_status_seen and distance_m < radius_m:
                    if not obs.breach_cleared:
                        obs.clear_event = fields
                    obs.breach_cleared = True
        elif kind == "STATUSTEXT":
            obs.statustexts.append(str(getattr(msg, "text", "")))


def _track_fence_heartbeat(obs: FenceObservation, master, rtl_custom_mode: int, msg: object) -> None:
    # The bridge also sends system 1 heartbeats; unlike the autopilot its
    # component is 190 and its base/custom mode are zero. Only component 1 is
    # the vehicle state.
    if msg.get_type() != "HEARTBEAT":
        return
    if msg.get_srcSystem() != master.target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
        return
    obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
    obs.last_custom_mode = int(msg.custom_mode)
    obs.mode_rtl_last = obs.last_custom_mode == rtl_custom_mode
    if obs.mode_rtl_last:
        obs.mode_rtl = True


def run_fence_phase(runner: Runner, report: Report, adapter_a: MavlinkAdapter, transport, master) -> None:
    """Prove the autopilot's own fence response, not the software supervisor's.

    The supervisor uses a 500 m envelope and only ever commands forward, so its
    clamp cannot stop the vehicle. With avoidance disabled, the forward setpoint
    crosses the 30 m circle; only the autopilot fence can trigger RTL. The
    observation is evaluated fail-closed: every field must be present.
    """
    radius = FENCE_RADIUS_M
    with runner.lock:
        home = adapter_a.pose()
    report.metric("fence_center_en", [round(home.east, 3), round(home.north, 3)])
    report.metric("fence_radius_m", radius)
    report.metric("fence_margin_m", FENCE_MARGIN_M)
    report.metric("fence_supervisor_radius_m", FENCE_SUPERVISOR_RADIUS_M)

    def distance_m() -> float:
        with runner.lock:
            pose = adapter_a.pose()
        return math.hypot(pose.east - home.east, pose.north - home.north)

    obs = FenceObservation()
    events: list[dict[str, int]] = []
    breach_t: float | None = None
    max_distance_m = 0.0

    preflight_deadline = time.monotonic() + 5.0
    while time.monotonic() < preflight_deadline and not obs.initial_status_seen:
        runner.fence_tick(Command(0.0, 0.0, 0.0))
        _fence_ingest(obs, events, _drain_messages(master), distance_m(), radius)
        time.sleep(0.05)
    report.require("fence_initial_status_seen_required", obs.initial_status_seen)

    fly_deadline = time.monotonic() + 45.0
    while time.monotonic() < fly_deadline and not obs.breach_status_seen:
        mark = len(transport.sent_log)
        safe = runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        max_distance_m = max(max_distance_m, current)
        if safe.clamped or any(reason.startswith(("geofence", "altitude")) for reason in safe.reasons):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        _fence_ingest(obs, events, _drain_messages(master), current, radius)
        if obs.breach_status_seen:
            obs.breach_distance_m = max_distance_m
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_beyond_fence = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    report.metric("fence_status_events", events[:20])
    report.metric("fence_statustexts", obs.statustexts[:20])
    report.metric("fence_breach_count", obs.breach_count)
    report.metric("fence_breach_type", obs.breach_type)
    report.metric("fence_breach_event", obs.breach_event)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("fence_rtl_mode_available", rtl_custom_mode is not None)

    mode_start = time.monotonic()
    report.metric("fence_master_target", [master.target_system, master.target_component])
    heartbeat_components: set[tuple[int, int]] = set()
    mode_deadline = mode_start + 8.0
    while time.monotonic() < mode_deadline and not obs.mode_rtl:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        max_distance_m = max(max_distance_m, current)
        obs.breach_distance_m = max_distance_m
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            if msg.get_type() == "HEARTBEAT":
                heartbeat_components.add((msg.get_srcSystem(), msg.get_srcComponent()))
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    report.timing("fence_mode_switch_s", time.monotonic() - (breach_t or mode_start))
    obs.breach_distance_m = max_distance_m
    report.metric("fence_heartbeat_components", sorted(heartbeat_components))

    peak = obs.breach_distance_m if obs.breach_distance_m is not None else distance_m()
    return_t = time.monotonic()
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        obs.return_decrease_m = max(obs.return_decrease_m, peak - current)
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        if obs.return_decrease_m >= 2.0:
            break
        time.sleep(TICK_S)
    report.timing("fence_return_2m_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 25.0
    while time.monotonic() < clear_deadline and not obs.breach_cleared:
        runner.fence_tick(Command(0.0, 1.0, 0.0))
        current = distance_m()
        obs.final_distance_m = current
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, radius)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    obs.final_distance_m = distance_m()
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last

    report.metric("fence_breach_distance_m", None if obs.breach_distance_m is None else round(obs.breach_distance_m, 3))
    report.metric("fence_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("fence_final_distance_m", round(obs.final_distance_m, 3))
    report.metric("fence_last_custom_mode", obs.last_custom_mode)
    report.metric("fence_armed_final", obs.armed)
    report.metric("fence_clear_event", obs.clear_event)
    report.metric("fence_supervisor_clamped", obs.supervisor_clamped)
    report.metric("fence_supervisor_forward_at_breach", obs.supervisor_forward_at_breach)
    report.metric("fence_mode_last_custom", obs.last_custom_mode)
    report.require("fence_response_complete", evaluate_fence_observation(report, obs, radius))


def run_altitude_phase(runner: Runner, report: Report, adapter_a: MavlinkAdapter, master) -> None:
    """Prove the autopilot's altitude fence, not the software supervisor's.

    The supervisor ceiling is 50 m, well above the 12 m autopilot cap, and only
    ever commands climb. With avoidance disabled the climb crosses the cap; only
    the autopilot fence can trigger RTL and the descent that clears it.
    """
    cap = ALT_FENCE_ALT_MAX_M
    report.metric("altitude_fence_cap_m", cap)
    report.metric("altitude_fence_margin_m", FENCE_MARGIN_M)
    report.metric("altitude_fence_supervisor_alt_m", ALT_FENCE_SUPERVISOR_ALT_M)

    def altitude_m() -> float:
        with runner.lock:
            return adapter_a.altitude_m()

    obs = AltitudeFenceObservation()
    events: list[dict[str, int]] = []
    breach_t: float | None = None
    max_altitude_m = 0.0

    preflight_deadline = time.monotonic() + 5.0
    while time.monotonic() < preflight_deadline and not obs.initial_status_seen:
        runner.fence_tick(Command(0.0, 0.0, 0.0))
        _fence_ingest(obs, events, _drain_messages(master), altitude_m(), FENCE_RADIUS_M)
        time.sleep(0.05)
    report.require("altitude_fence_initial_status_seen_required", obs.initial_status_seen)

    climb_deadline = time.monotonic() + 45.0
    while time.monotonic() < climb_deadline and not obs.breach_status_seen:
        mark = len(transport.sent_log) if (transport := runner.transport) is not None else 0
        safe = runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        max_altitude_m = max(max_altitude_m, current)
        if safe.clamped or any(reason.startswith(("geofence", "altitude")) for reason in safe.reasons):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        _fence_ingest(obs, events, _drain_messages(master), current, FENCE_RADIUS_M)
        if obs.breach_status_seen:
            obs.breach_altitude_m = max_altitude_m
            obs.supervisor_climb_at_breach = safe.command.climb
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vz"] < 0.0:
                    obs.climb_frame_above_cap = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    report.metric("altitude_fence_status_events", events[:20])
    report.metric("altitude_fence_statustexts", obs.statustexts[:20])
    report.metric("altitude_fence_breach_count", obs.breach_count)
    report.metric("altitude_fence_breach_type", obs.breach_type)
    report.metric("altitude_fence_breach_event", obs.breach_event)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("altitude_fence_rtl_mode_available", rtl_custom_mode is not None)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    while time.monotonic() < mode_deadline and not obs.mode_rtl:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        max_altitude_m = max(max_altitude_m, current)
        obs.breach_altitude_m = max_altitude_m
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    report.timing("altitude_fence_mode_switch_s", time.monotonic() - (breach_t or mode_start))
    obs.breach_altitude_m = max_altitude_m

    peak = obs.breach_altitude_m if obs.breach_altitude_m is not None else altitude_m()
    descent_t = time.monotonic()
    descent_deadline = descent_t + 30.0
    while time.monotonic() < descent_deadline:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        obs.altitude_decrease_m = max(obs.altitude_decrease_m, peak - current)
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        if obs.altitude_decrease_m >= 2.0:
            break
        time.sleep(TICK_S)
    report.timing("altitude_fence_descent_2m_s", time.monotonic() - descent_t)

    clear_deadline = time.monotonic() + 30.0
    while time.monotonic() < clear_deadline and not obs.breach_cleared:
        runner.fence_tick(Command(0.0, 0.0, 1.0))
        current = altitude_m()
        obs.final_altitude_m = current
        messages = _drain_messages(master)
        _fence_ingest(obs, events, messages, current, FENCE_RADIUS_M)
        for msg in messages:
            _track_fence_heartbeat(obs, master, int(rtl_custom_mode), msg)
        time.sleep(0.05)
    obs.final_altitude_m = altitude_m()
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last

    report.metric(
        "altitude_fence_breach_altitude_m",
        None if obs.breach_altitude_m is None else round(obs.breach_altitude_m, 3),
    )
    report.metric("altitude_fence_descent_m", round(obs.altitude_decrease_m, 3))
    report.metric("altitude_fence_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("altitude_fence_last_custom_mode", obs.last_custom_mode)
    report.metric("altitude_fence_armed_final", obs.armed)
    report.metric("altitude_fence_clear_event", obs.clear_event)
    report.metric("altitude_fence_supervisor_clamped", obs.supervisor_clamped)
    report.metric("altitude_fence_supervisor_climb_at_breach", obs.supervisor_climb_at_breach)
    active_profile = resolve_profile(report.profile)
    report.require(
        "altitude_fence_response_complete",
        evaluate_altitude_fence_observation(
            report,
            obs,
            cap,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
        ),
    )


def run_failsafe_negative_phase(
    runner: Runner,
    report: Report,
    master,
    scenario: str,
    rc: RcSender,
    gcs_heartbeat: GcsHeartbeat | None,
) -> None:
    """Induce the configured autopilot failsafe on the ground and prove ARMING_CHECK.

    The failsafe is autopilot-owned: `SIM_RC_FAIL` removes RC pulses for the RC
    case and a paused system-255 heartbeat removes the GCS heartbeat for the GCS
    case. A checked (non-forced) arm must be rejected with the matching pre-arm
    text, then accepted after the failsafe is cleared.
    """
    marker = FAILSAFE_MARKER[scenario]
    obs = FailsafeObservation(marker=marker)
    report.metric(f"{scenario}_negative_marker", marker)
    report.metric(f"{scenario}_arming_check", runner.param("ARMING_CHECK"))

    rc.neutral = True
    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 1.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_set", value == 1.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.pause()
        report.metric("gcs_loss_heartbeats_at_pause", gcs_heartbeat.sent)
        report.metric("gcs_loss_heartbeats_before_pause", gcs_heartbeat.sent)

    detect_start = time.monotonic()
    detected = runner.wait_failsafe_event(obs, phase="negative", timeout=8.0)
    report.timing(f"{scenario}_negative_detect_s", time.monotonic() - detect_start)
    report.metric(f"{scenario}_negative_statustexts", obs.statustexts[:20])
    report.require(
        f"{scenario}_negative_failsafe_detected",
        detected is not None and obs.negative_failsafe_seen and obs.negative_status_critical,
        detected,
    )

    attempt_start = time.monotonic()
    result, armed = runner.arm_checked(obs=obs, phase="negative")
    report.timing(f"{scenario}_negative_arm_s", time.monotonic() - attempt_start)
    obs.negative_arming_result = result
    obs.negative_armed = armed
    report.metric(f"{scenario}_negative_arm_result", result)
    report.metric(f"{scenario}_negative_prearm_text", obs.prearm_statustext_seen)
    report.require(
        f"{scenario}_negative_arming_evaluated",
        evaluate_negative_arming(report, obs, scenario),
    )

    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 0.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_restored", value == 0.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.resume()

    clear_start = time.monotonic()
    cleared = runner.wait_failsafe_clear(obs, timeout=8.0)
    report.timing(f"{scenario}_negative_clear_s", time.monotonic() - clear_start)
    report.require(
        f"{scenario}_negative_clear_evaluated",
        evaluate_failsafe_clear(report, obs, scenario),
    )
    report.require(f"{scenario}_negative_failsafe_cleared_in_time", cleared)

    result, armed = runner.arm_checked(obs=obs, phase="clear")
    report.metric(f"{scenario}_valid_arm_result", result)
    report.metric(f"{scenario}_valid_arm_statustexts", obs.statustexts[-30:])
    report.check(
        f"{scenario}_valid_arming_ack",
        result == MAV_RESULT_ACCEPTED,
        result,
    )
    report.require(f"{scenario}_valid_arming_accepted", result == MAV_RESULT_ACCEPTED and armed)
    rc.neutral = False


def run_failsafe_in_air(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    master,
    scenario: str,
    rc: RcSender,
    gcs_heartbeat: GcsHeartbeat | None,
) -> None:
    """Induce the failsafe in the air and require the autopilot's own RTL response.

    The supervisor envelope is 500 m/50 m and only zero setpoints are sent, so a
    supervisor clamp or kill cannot be the cause. Only component-1 autopilot
    heartbeats and STATUSTEXT are trusted; the bridge heartbeat stays component 190.
    """
    marker = FAILSAFE_MARKER[scenario]
    response_limit = FAILSAFE_RESPONSE_LIMIT_S[scenario]
    report.metric(f"{scenario}_supervisor_radius_m", FAILSAFE_SUPERVISOR_RADIUS_M)
    report.metric(f"{scenario}_supervisor_alt_m", FAILSAFE_SUPERVISOR_ALT_M)
    report.metric(f"{scenario}_response_limit_s", response_limit)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require(f"{scenario}_rtl_mode_available", rtl_custom_mode is not None)

    obs = FailsafeObservation(marker=marker)
    report.metric(f"{scenario}_heading_before_deg", round(runner.adapter.pose().heading_deg, 3))
    if scenario == "rc_loss":
        value = runner.set_param("SIM_RC_FAIL", 1.0, PARAM_TYPE_INT8)
        report.require("rc_loss_sim_rc_fail_set_in_air", value == 1.0, value)
    else:
        assert gcs_heartbeat is not None
        gcs_heartbeat.pause()
        report.metric("gcs_loss_heartbeats_at_pause", gcs_heartbeat.sent)

    trigger = time.monotonic()
    response = runner.wait_failsafe_event(
        obs, phase="active", timeout=response_limit + 2.0, rtl_custom_mode=int(rtl_custom_mode)
    )
    obs.response_s = response
    report.timing(f"{scenario}_failsafe_response_s", time.monotonic() - trigger)

    stable_deadline = time.monotonic() + 3.0
    while time.monotonic() < stable_deadline:
        runner.failsafe_tick(
            obs, phase="active", rtl_custom_mode=int(rtl_custom_mode)
        )
        time.sleep(TICK_S)

    obs.adapter_kill_reason = adapter_a.kill_reason()
    obs.adapter_fresh = adapter_a.fresh()
    obs.mode_response = obs.mode_response and obs.mode_response_last
    report.metric(f"{scenario}_statustexts", obs.statustexts[:20])
    report.metric(f"{scenario}_last_custom_mode", obs.last_custom_mode)
    report.metric(f"{scenario}_armed_final", obs.armed)
    report.metric(f"{scenario}_supervisor_clamped", obs.supervisor_clamped)
    report.metric(f"{scenario}_supervisor_kill", obs.supervisor_kill)
    report.metric(f"{scenario}_supervisor_ticks", obs.supervisor_tick_count)
    report.metric(f"{scenario}_adapter_kill_reason", obs.adapter_kill_reason)
    report.metric(f"{scenario}_adapter_fresh", obs.adapter_fresh)
    report.require(
        f"{scenario}_response_complete",
        evaluate_failsafe_observation(report, obs, scenario, response_limit),
    )


def _is_autopilot_msg(msg: object, target_system: int) -> bool:
    src_sys = getattr(msg, "get_srcSystem", None)
    src_comp = getattr(msg, "get_srcComponent", None)
    if callable(src_sys) and src_sys() != target_system:
        return False
    if callable(src_comp) and src_comp() != AUTOPILOT_COMPONENT:
        return False
    return True


def _ingest_combined_messages(
    obs: CombinedSafetyObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if msg.get_srcSystem() != target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_battery_failsafe_text(text):
                obs.battery_failsafe_statustext = True
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if msg.get_srcSystem() != target_system or msg.get_srcComponent() != AUTOPILOT_COMPONENT:
                continue
            status = int(msg.system_status)
            if status == MAV_STATE_CRITICAL:
                obs.status_critical_seen = True
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_combined_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
) -> None:
    """Run all autopilot safety layers concurrently under live follow through RTL touchdown/disarm."""
    obs = CombinedSafetyObservation()

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("combined_guided_mode_available", guided_custom_mode is not None)
    report.require("combined_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

    # Confirm ATTITUDE and read-only HEARTBEAT state arrive over serial1.
    att_deadline = time.monotonic() + 5.0
    while time.monotonic() < att_deadline:
        with runner.lock:
            att_ready = (
                transport.inbound_msg_counts.get(MSG_ATTITUDE, 0) > 0
                and adapter_a.attitude_fresh()
                and adapter_a.autopilot_state() is not None
            )
        if att_ready:
            break
        time.sleep(0.05)

    runner.guided()
    guided_deadline = time.monotonic() + 5.0
    ap_initial = None
    while time.monotonic() < guided_deadline:
        with runner.lock:
            ap_initial = adapter_a.autopilot_state()
            ap_fresh = adapter_a.autopilot_state_fresh()
        if (
            ap_initial is not None
            and ap_fresh
            and not ap_initial.armed
            and ap_initial.custom_mode == guided_mode
        ):
            obs.initial_autopilot_guided_disarmed = True
            break
        time.sleep(0.05)
    report.metric(
        "combined_initial_autopilot_state",
        None
        if ap_initial is None
        else {
            "armed": ap_initial.armed,
            "custom_mode": ap_initial.custom_mode,
            "system_status": ap_initial.system_status,
        },
    )

    # Checked arming negative proof below BATT_ARM_VOLT, then valid checked arm at 12.6 V.
    rc.neutral = True
    low_arm_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_LOW_ARM_TEST_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_low_arm_set",
        low_arm_v is not None and abs(low_arm_v - COMBINED_LOW_ARM_TEST_VOLT) <= 0.05,
        low_arm_v,
    )
    time.sleep(1.0)
    neg_obs = FailsafeObservation(marker="battery")
    neg_res, neg_armed = runner.arm_checked(obs=neg_obs, phase="negative")
    obs.negative_arm_result = neg_res
    obs.negative_armed = neg_armed
    obs.negative_statustexts = list(neg_obs.statustexts)
    report.metric("combined_negative_arm_result", neg_res)
    report.metric("combined_negative_statustexts", obs.negative_statustexts[:20])

    nom_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_NOMINAL_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_nominal_restored",
        nom_v is not None and abs(nom_v - COMBINED_NOMINAL_VOLT) <= 0.05,
        nom_v,
    )
    time.sleep(1.0)
    pos_obs = FailsafeObservation(marker="battery")
    pos_res, pos_armed = runner.arm_checked(obs=pos_obs, phase="clear")
    obs.valid_arm_result = pos_res
    obs.valid_armed = pos_armed
    report.metric("combined_valid_arm_result", pos_res)
    report.require("combined_valid_arm_required", pos_res == MAV_RESULT_ACCEPTED and pos_armed)
    rc.neutral = False

    runner.takeoff()
    with runner.lock:
        obs.attitude_received = (
            transport.inbound_msg_counts.get(MSG_ATTITUDE, 0) > 0 and adapter_a.attitude_fresh()
        )
        takeoff_pose = adapter_a.pose()
        obs.attitude_heading_deg = takeoff_pose.heading_deg
    report.metric("combined_attitude_count_takeoff", transport.inbound_msg_counts.get(MSG_ATTITUDE, 0))
    report.metric("combined_takeoff_heading_deg", round(takeoff_pose.heading_deg, 3))

    air_ap_deadline = time.monotonic() + 3.0
    ap_air = None
    while time.monotonic() < air_ap_deadline:
        with runner.lock:
            ap_air = adapter_a.autopilot_state()
        if (
            ap_air is not None
            and ap_air.armed
            and ap_air.custom_mode == guided_mode
            and ap_air.system_status == MAV_STATE_ACTIVE
        ):
            obs.follow_autopilot_guided_armed = True
            break
        time.sleep(0.05)

    # Live Council -> SafetySupervisor -> MavlinkAdapter follow inside the enabled 30 m / 30 m fence.
    runner.setup_supervisor(max_radius_m=FENCE_RADIUS_M, max_altitude_m=FENCE_ALT_MAX_M)
    adapter_a.hover_speed_mps = 1.0
    with runner.lock:
        home_pose = adapter_a.pose()
    runner.start_e = home_pose.east
    runner.start_n = home_pose.north
    runner.anchor_t = adapter_a.now()
    runner.anchor_heading = home_pose.heading_deg
    runner.anchor_e = home_pose.east + 12.0 * math.sin(math.radians(home_pose.heading_deg))
    runner.anchor_n = home_pose.north + 12.0 * math.cos(math.radians(home_pose.heading_deg))

    _drain_messages(master)
    follow_deadline = time.monotonic() + 18.0
    next_t = time.monotonic()
    while time.monotonic() < follow_deadline:
        mark = len(transport.sent_log)
        result, safe = runner.tick()
        runner.observe_setpoints(mark, "forward")
        runner.update_along()
        if result.command.forward > 0.0:
            runner.forward_raw_positive = True
        runner.forward_no_kill = (
            runner.forward_no_kill and not safe.kill_latched and adapter_a.kill_reason() is None
        )
        runner.forward_no_geofence = runner.forward_no_geofence and not any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        )
        runner.forward_unlatched = runner.forward_unlatched and not safe.kill_latched
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        if runner.forward_raw_positive and runner.forward_frame and runner.along_track_max >= 2.0:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.follow_attitude_fresh = adapter_a.attitude_fresh()
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    obs.follow_council_positive = runner.forward_raw_positive
    obs.follow_frame_sent = runner.forward_frame
    obs.follow_motion_m = runner.along_track_max
    obs.follow_no_clamp_or_kill = (
        runner.forward_no_kill and runner.forward_no_geofence and runner.forward_unlatched
    )
    report.metric("combined_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("combined_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Trigger low-battery failsafe -> autonomous RTL return, descent, touchdown, and auto-disarm.
    _drain_messages(master)
    t_trigger = time.monotonic()
    trig_v = runner.set_param("SIM_BATT_VOLTAGE", COMBINED_FAILSAFE_VOLT, PARAM_TYPE_REAL32)
    report.require(
        "combined_sim_batt_failsafe_set",
        trig_v is not None and abs(trig_v - COMBINED_FAILSAFE_VOLT) <= 0.05,
        trig_v,
    )

    rtl_deadline = t_trigger + COMBINED_DISARM_LIMIT_S + 5.0
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    next_t = time.monotonic()
    while time.monotonic() < rtl_deadline:
        _result, safe = runner.tick()
        obs.supervisor_tick_count += 1
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True

        _ingest_combined_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_trigger,
        )
        with runner.lock:
            alt_now = adapter_a.altitude_m()
            pose_now = adapter_a.pose()
            ap_now = adapter_a.autopilot_state()
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        obs.final_home_distance_m = math.hypot(
            pose_now.east - home_pose.east, pose_now.north - home_pose.north
        )
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode and ap_now.system_status == MAV_STATE_CRITICAL:
                obs.rtl_mode_adapter = True
            elif obs.rtl_mode_adapter and ap_now.custom_mode != rtl_mode:
                adapter_rtl_exited = True
            if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        if obs.gcs_disarmed and obs.adapter_disarmed:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.adapter_kill_reason = adapter_a.kill_reason()
        obs.adapter_fresh = adapter_a.fresh()
        ap_final = adapter_a.autopilot_state()
    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    obs.rtl_mode_gcs = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl
    obs.rtl_mode_adapter = (
        obs.rtl_mode_adapter
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == rtl_mode
    )

    if obs.rtl_response_s is not None:
        report.timing("combined_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("combined_auto_disarm_s", obs.disarm_time_s)
    report.metric("combined_statustexts", obs.statustexts[:30])
    report.metric("combined_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("combined_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "combined_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("combined_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("combined_last_custom_mode", obs.last_custom_mode)
    report.metric("combined_armed_final_gcs", obs.armed_last)
    report.metric(
        "combined_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.metric("combined_supervisor_ticks", obs.supervisor_tick_count)
    report.metric("combined_adapter_kill_reason", obs.adapter_kill_reason)
    report.metric("combined_attitude_count_final", transport.inbound_msg_counts.get(MSG_ATTITUDE, 0))
    report.require("combined_response_complete", evaluate_combined_observation(report, obs))


def _ingest_polygon_gcs_messages(
    obs: PolygonFenceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.statustexts.append(str(getattr(msg, "text", "")))
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                obs.mode_rtl = True
                obs.mode_rtl_last = not obs.mode_rtl_exited
            elif obs.mode_rtl:
                obs.mode_rtl_exited = True
                obs.mode_rtl_last = False
            else:
                obs.mode_rtl_last = False


def run_polygon_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Upload a 4-vertex inclusion polygon before checked arming and prove autopilot breach/RTL."""
    obs = PolygonFenceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("polygon_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("polygon_rtl_mode_available", rtl_custom_mode is not None)
    rtl_mode = int(rtl_custom_mode)

    vertices_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in POLYGON_VERTICES_EN
    ]
    report.metric("polygon_vertices_en", [list(v) for v in POLYGON_VERTICES_EN])
    upload_ok, requested_seqs, ack_type, upload_texts = upload_inclusion_polygon(
        master, vertices_latlon
    )
    obs.upload_accepted = upload_ok
    obs.upload_vertex_count = len(set(requested_seqs))
    obs.upload_ack_type = ack_type
    obs.statustexts.extend(upload_texts)
    report.metric("polygon_upload_requested_seqs", requested_seqs)
    report.metric("polygon_upload_ack_type", ack_type)
    report.metric("polygon_upload_statustexts", upload_texts[:10])
    report.require("polygon_upload_required", upload_ok)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="fence")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    obs.statustexts.extend(arm_obs.statustexts)
    report.metric("polygon_valid_arm_result", arm_res)
    report.metric("polygon_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("polygon_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    runner.setup_supervisor(
        max_radius_m=POLYGON_SUPERVISOR_RADIUS_M,
        max_altitude_m=POLYGON_SUPERVISOR_ALT_M,
    )
    report.check(
        "polygon_supervisor_envelope_500",
        runner.supervisor.envelope.max_radius_m == POLYGON_SUPERVISOR_RADIUS_M
        and runner.supervisor.envelope.max_altitude_m == POLYGON_SUPERVISOR_ALT_M
        and runner.supervisor.envelope.polygon_en is None,
        [
            runner.supervisor.envelope.max_radius_m,
            runner.supervisor.envelope.max_altitude_m,
        ],
    )
    adapter_a.hover_speed_mps = 3.0

    with runner.lock:
        home_pose = adapter_a.pose()
    report.metric("polygon_home_en", [round(home_pose.east, 3), round(home_pose.north, 3)])

    def rel_en() -> tuple[float, float]:
        with runner.lock:
            pose = adapter_a.pose()
        return pose.east - home_pose.east, pose.north - home_pose.north

    def tick_and_record(cmd: Command):
        safe = runner.fence_tick(cmd)
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        return safe

    # Confirm clear FENCE_STATUS and SYS_STATUS directly on MavlinkAdapter over serial1.
    preflight_deadline = time.monotonic() + 8.0
    while time.monotonic() < preflight_deadline:
        tick_and_record(Command(0.0, 0.0, 0.0))
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            fs_fresh = adapter_a.fence_status_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if fs is not None and fs_fresh and fs.breach_status == 0 and fs.breach_count == 0:
            obs.adapter_initial_clear_seen = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.adapter_initial_clear_seen and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)
    report.require("polygon_initial_clear_required", obs.adapter_initial_clear_seen)

    # Fly forward across the north inclusion edge with supervisor envelope out of range.
    breach_t: float | None = None
    max_distance_m = 0.0
    fly_deadline = time.monotonic() + 45.0
    while time.monotonic() < fly_deadline and not obs.adapter_breach_status_seen:
        mark = len(transport.sent_log)
        safe = tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        current = math.hypot(de, dn)
        max_distance_m = max(max_distance_m, current)
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and fs.breach_status != 0:
            obs.adapter_breach_status_seen = True
            obs.adapter_breach_type = fs.breach_type
            obs.adapter_breach_count = max(obs.adapter_breach_count, fs.breach_count)
            obs.adapter_breach_mitigation = fs.breach_mitigation
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_at_breach = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    adapter_rtl_exited = False
    while time.monotonic() < mode_deadline and not (obs.mode_rtl and obs.adapter_mode_rtl):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.adapter_mode_rtl = True
            elif obs.adapter_mode_rtl:
                adapter_rtl_exited = True
        time.sleep(0.05)
    report.timing("polygon_mode_switch_s", time.monotonic() - (breach_t or mode_start))

    peak = max_distance_m
    return_t = time.monotonic()
    active_profile = resolve_profile(report.profile)
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        current = math.hypot(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - current)
        if not point_in_polygon(de, dn, POLYGON_VERTICES_EN):
            obs.pose_outside_polygon_seen = True
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and point_in_polygon(
            de, dn, POLYGON_VERTICES_EN
        ):
            obs.adapter_breach_cleared = True
        if obs.return_decrease_m >= 2.0 and obs.adapter_breach_cleared and (
            not active_profile.fence_clear_statustext
            or any(is_fence_cleared_text(t) for t in obs.statustexts)
        ):
            break
        time.sleep(TICK_S)
    report.timing("polygon_return_clear_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 20.0
    while time.monotonic() < clear_deadline and not (
        obs.adapter_breach_cleared
        and (
            not active_profile.fence_clear_statustext
            or any(is_fence_cleared_text(t) for t in obs.statustexts)
        )
    ):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_polygon_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and point_in_polygon(
            de, dn, POLYGON_VERTICES_EN
        ):
            obs.adapter_breach_cleared = True
        time.sleep(0.05)

    final_de, final_dn = rel_en()
    obs.final_inside_polygon = point_in_polygon(final_de, final_dn, POLYGON_VERTICES_EN)
    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count + adapter_a.framing_error_count
        )
        obs.adapter_fresh = adapter_a.fresh()
        obs.adapter_kill_reason = adapter_a.kill_reason()
        fence_status_count_s1 = transport.inbound_msg_counts.get(MSG_FENCE_STATUS, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
    obs.adapter_mode_rtl = (
        obs.adapter_mode_rtl
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last and not obs.mode_rtl_exited

    report.metric("polygon_peak_distance_m", round(peak, 3))
    report.metric("polygon_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("polygon_final_rel_en", [round(final_de, 3), round(final_dn, 3)])
    report.metric("polygon_adapter_breach_type", obs.adapter_breach_type)
    report.metric("polygon_adapter_breach_count", obs.adapter_breach_count)
    report.metric("polygon_adapter_breach_mitigation", obs.adapter_breach_mitigation)
    report.metric("polygon_fence_status_count_s1", fence_status_count_s1)
    report.metric("polygon_sys_status_count_s1", sys_status_count_s1)
    report.metric(
        "polygon_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("polygon_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("polygon_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("polygon_statustexts", obs.statustexts[:30])
    report.metric("polygon_last_custom_mode", obs.last_custom_mode)
    report.require(
        "polygon_response_complete",
        evaluate_polygon_fence_observation(
            report,
            obs,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def _ingest_dynamic_rtl_messages(
    obs: DynamicRtlObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_dynamic_rtl_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Fly live Council(follow_filtered=True) under wind/turning then sensor-dropout mission RTL."""
    obs = DynamicRtlObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("dynamic_rtl_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("dynamic_rtl_guided_mode_available", guided_custom_mode is not None)
    report.require("dynamic_rtl_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="wind")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("dynamic_rtl_valid_arm_result", arm_res)
    report.metric("dynamic_rtl_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("dynamic_rtl_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    with runner.lock:
        home_pose = adapter_a.pose()
        ss_init = adapter_a.sys_status()
        ss_init_fresh = adapter_a.sys_status_fresh()
    takeoff_heading = home_pose.heading_deg
    report.metric("dynamic_rtl_home_en", [round(home_pose.east, 3), round(home_pose.north, 3)])
    report.metric("dynamic_rtl_takeoff_heading_deg", round(takeoff_heading, 3))
    report.metric("dynamic_rtl_dead_reckon_s", DYNAMIC_RTL_DEAD_RECKON_S)
    report.metric("dynamic_rtl_return_home_s", DYNAMIC_RTL_RETURN_HOME_S)
    if (
        ss_init is not None
        and ss_init_fresh
        and ss_init.voltage_battery_v is not None
        and ss_init.voltage_battery_v > 0.0
    ):
        obs.adapter_sys_status_seen = True

    council = Council(
        machine=ModeMachine(
            dead_reckon_s=DYNAMIC_RTL_DEAD_RECKON_S,
            return_home_s=DYNAMIC_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
    )
    obs.follow_filtered_enabled = council.follow_filtered
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    def record_mode(mode_value: str) -> None:
        if not obs.escalation_order or obs.escalation_order[-1] != mode_value:
            obs.escalation_order.append(mode_value)

    def check_adapter_fence() -> None:
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and (fs.breach_status != 0 or fs.breach_count > 0):
            obs.no_fence_breach = False

    # Phase 1: Turning + stopping rider under SIM_WIND_SPD / SIM_WIND_TURB with follow_filtered=True.
    _drain_messages(master)
    last_command: Command | None = None
    follow_no_clamp = True
    follow_no_kill = True
    follow_duration = DYNAMIC_RTL_TURN_DURATION_S + DYNAMIC_RTL_STOP_DURATION_S
    follow_start = time.monotonic()
    next_t = follow_start
    while time.monotonic() - follow_start < follow_duration:
        elapsed = time.monotonic() - follow_start
        rider_e, rider_n, stopped = dynamic_rider_position(
            elapsed, home_pose.east, home_pose.north, takeoff_heading
        )
        mark = len(transport.sent_log)
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            est = offset_estimate(
                rider_e - pose.east, rider_n - pose.north, 1.0, pose.heading_deg
            )
            reading = Reading("phone_gnss", est, age_s=0.0)
            result = council.tick([reading], Conditions(), now=now, pose=pose)
            if result.hold_last_command and last_command is not None:
                command = last_command
            else:
                command = result.command
                last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            ss_now = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
            kill_reason_now = adapter_a.kill_reason()
        if (
            ss_now is not None
            and ss_fresh
            and ss_now.voltage_battery_v is not None
            and ss_now.voltage_battery_v > 0.0
        ):
            obs.adapter_sys_status_seen = True
        record_mode(result.mode.value)
        if result.mode is Mode.TRACKING:
            obs.tracking_mode_seen = True
        if stopped and elapsed >= follow_duration - 2 * TICK_S:
            obs.stop_phase_completed = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        obs.max_yaw_change_deg = max(
            obs.max_yaw_change_deg, angular_diff_deg(pose_after.heading_deg, takeoff_heading)
        )
        for _stamp, _datagram, fields in runner.id84_since(mark):
            obs.max_abs_yaw_rate_rps = max(obs.max_abs_yaw_rate_rps, abs(fields["yaw_rate"]))
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            follow_no_clamp = False
        if safe.kill_latched or kill_reason_now is not None:
            follow_no_kill = False
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        check_adapter_fence()
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    report.metric("dynamic_rtl_max_abs_yaw_rate_rps", round(obs.max_abs_yaw_rate_rps, 4))
    report.metric("dynamic_rtl_max_yaw_change_deg", round(obs.max_yaw_change_deg, 3))
    report.metric("dynamic_rtl_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("dynamic_rtl_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Phase 2: Sensor dropout -> DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED -> bridge RTL -> disarm.
    _drain_messages(master)
    t_rtl_req: float | None = None
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    phase2_rtl_cmd_long_count = 0
    live_non_guided_seen = False
    probe_non_guided_ok = False
    dropout_deadline = time.monotonic() + DYNAMIC_RTL_RETURN_HOME_S + DYNAMIC_RTL_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        mark = len(transport.sent_log)
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            result = council.tick([], Conditions(), now=now, pose=pose)
            if result.hold_last_command and last_command is not None:
                command = last_command
            else:
                command = result.command
                last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            alt_now = adapter_a.altitude_m()
            pose_now = adapter_a.pose()
            ap_now = adapter_a.autopilot_state()
            ack_now = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            rtl_latched_now = supervisor.rtl_requested

        record_mode(result.mode.value)
        if result.mode is Mode.DEAD_RECKONING:
            obs.dead_reckoning_seen = True
        elif result.mode is Mode.HOLD:
            obs.hold_seen = True
        elif result.mode is Mode.RETURN_HOME_REQUESTED:
            obs.return_home_requested_seen = True
            if t_rtl_req is None:
                t_rtl_req = time.monotonic()
            if rtl_latched_now:
                obs.supervisor_rtl_latched = True

        if safe.kill_latched:
            obs.supervisor_kill = True

        for _stamp, datagram in runner.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram)
            except MavlinkError:
                continue
            if (
                frame.msgid == MSG_COMMAND_LONG
                and int(frame.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH
            ):
                phase2_rtl_cmd_long_count += 1
            elif (
                t_rtl_req is not None
                and frame.msgid == MSG_SET_POSITION_TARGET_LOCAL_NED
                and not runner.all_zero(dict(frame.fields))
            ):
                obs.post_rtl_nonzero_setpoints += 1

        if t_rtl_req is not None:
            obs.supervisor_tick_count += 1
            if ack_now is not None and obs.command_ack_s is None:
                obs.command_ack_s = time.monotonic() - t_rtl_req
                obs.command_ack_command = ack_now.command
                obs.command_ack_result = ack_now.result
                obs.command_ack_target_system = ack_now.target_system
                obs.command_ack_target_component = ack_now.target_component

            _ingest_dynamic_rtl_messages(
                obs,
                _drain_messages(master),
                target_system=master.target_system,
                rtl_custom_mode=rtl_mode,
                t0=t_rtl_req,
            )
            obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
            obs.final_altitude_m = alt_now
            obs.final_home_distance_m = math.hypot(
                pose_now.east - home_pose.east, pose_now.north - home_pose.north
            )
            if ap_now is not None:
                if ap_now.custom_mode == rtl_mode:
                    obs.rtl_mode_adapter = True
                    if "autopilot_non_guided" in safe.reasons:
                        live_non_guided_seen = True
                    # Prove opt-in non-GUIDED suppression independently while live autopilot is in RTL.
                    if not probe_non_guided_ok:
                        probe_sup = SafetySupervisor(
                            supervisor.envelope,
                            suppress_non_guided=True,
                            guided_custom_mode=guided_mode,
                        )
                        with runner.lock:
                            probe_mark = len(transport.sent_log)
                            probe_safe = probe_sup.step_adapter(
                                adapter_a, Command(0.3, 0.8, 0.2), now=adapter_a.now()
                            )
                            probe_frames = runner.id84_since(probe_mark)
                        probe_zeros = bool(probe_frames) and all(
                            runner.all_zero(fields) for _s, _d, fields in probe_frames
                        )
                        if (
                            probe_safe.clamped
                            and probe_safe.command == Command(0.0, 0.0, 0.0)
                            and "autopilot_non_guided" in probe_safe.reasons
                            and probe_zeros
                        ):
                            probe_non_guided_ok = True
                    if live_non_guided_seen and probe_non_guided_ok:
                        obs.non_guided_suppressed = True
                elif obs.rtl_mode_adapter:
                    adapter_rtl_exited = True
                if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                    obs.adapter_disarmed = not adapter_rearmed
                elif obs.adapter_disarmed and ap_now.armed:
                    adapter_rearmed = True
                    obs.adapter_disarmed = False
            if obs.gcs_disarmed and obs.adapter_disarmed:
                if disarm_seen_t is None:
                    disarm_seen_t = time.monotonic()
                elif time.monotonic() - disarm_seen_t >= 1.5:
                    break
        else:
            for msg in _drain_messages(master):
                if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                    fields = fence_status_fields(msg)
                    if fields["breach_status"] or fields["breach_count"] > 0:
                        obs.no_fence_breach = False
        check_adapter_fence()
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.adapter_kill_reason = adapter_a.kill_reason()
        obs.adapter_fresh = adapter_a.fresh()
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count + adapter_a.framing_error_count
        )
        command_ack_count_s1 = transport.inbound_msg_counts.get(MSG_COMMAND_ACK, 0)
        command_long_count_out = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
    if phase2_rtl_cmd_long_count == 0:
        obs.command_long_rtl_count = 0
    elif command_long_count_out != phase2_rtl_cmd_long_count:
        obs.command_long_rtl_count = command_long_count_out
    else:
        obs.command_long_rtl_count = phase2_rtl_cmd_long_count
    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    obs.rtl_mode_gcs = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl
    obs.rtl_mode_adapter = (
        obs.rtl_mode_adapter
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == rtl_mode
    )

    if obs.command_ack_s is not None:
        report.timing("dynamic_rtl_command_ack_s", obs.command_ack_s)
    if obs.rtl_response_s is not None:
        report.timing("dynamic_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("dynamic_rtl_auto_disarm_s", obs.disarm_time_s)
    report.metric("dynamic_rtl_escalation_order", obs.escalation_order)
    report.metric(
        "dynamic_rtl_command_ack",
        {
            "command": obs.command_ack_command,
            "result": obs.command_ack_result,
            "target_system": obs.command_ack_target_system,
            "target_component": obs.command_ack_target_component,
        },
    )
    report.metric("dynamic_rtl_command_ack_count_s1", command_ack_count_s1)
    report.metric("dynamic_rtl_command_long_count_out", command_long_count_out)
    report.metric("dynamic_rtl_sys_status_count_s1", sys_status_count_s1)
    report.metric(
        "dynamic_rtl_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("dynamic_rtl_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("dynamic_rtl_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "dynamic_rtl_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("dynamic_rtl_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("dynamic_rtl_post_rtl_nonzero_setpoints", obs.post_rtl_nonzero_setpoints)
    report.metric("dynamic_rtl_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("dynamic_rtl_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("dynamic_rtl_statustexts", obs.statustexts[:30])
    report.metric("dynamic_rtl_last_custom_mode", obs.last_custom_mode)
    report.metric("dynamic_rtl_armed_final_gcs", obs.armed_last)
    report.metric(
        "dynamic_rtl_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.require(
        "dynamic_rtl_response_complete", evaluate_dynamic_rtl_observation(report, obs)
    )


def _ingest_exclusion_gcs_messages(
    obs: ExclusionFenceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.statustexts.append(str(getattr(msg, "text", "")))
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                obs.mode_rtl = True
                obs.mode_rtl_last = not obs.mode_rtl_exited
            elif obs.mode_rtl:
                obs.mode_rtl_exited = True
                obs.mode_rtl_last = False
            else:
                obs.mode_rtl_last = False


def run_exclusion_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Upload inclusion + interior exclusion polygons and prove autopilot exclusion breach/RTL."""
    obs = ExclusionFenceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("exclusion_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    rtl_custom_mode = mapping.get("RTL")
    report.require("exclusion_rtl_mode_available", rtl_custom_mode is not None)
    rtl_mode = int(rtl_custom_mode)

    # Capture ground origin at HOME_LAT/HOME_LON before takeoff drift.
    with runner.lock:
        origin_pose = adapter_a.pose()
    report.metric("exclusion_origin_en", [round(origin_pose.east, 3), round(origin_pose.north, 3)])

    incl_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in EXCLUSION_INCLUSION_VERTICES_EN
    ]
    excl_latlon = [
        en_to_latlon(HOME_LAT, HOME_LON, east_m, north_m)
        for east_m, north_m in EXCLUSION_ZONE_VERTICES_EN
    ]
    report.metric("exclusion_inclusion_vertices_en", [list(v) for v in EXCLUSION_INCLUSION_VERTICES_EN])
    report.metric("exclusion_zone_vertices_en", [list(v) for v in EXCLUSION_ZONE_VERTICES_EN])
    upload_ok, requested_seqs, ack_type, upload_texts = upload_fence_polygons(
        master,
        [
            (MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, incl_latlon),
            (MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION, excl_latlon),
        ],
    )
    obs.upload_accepted = upload_ok
    obs.upload_item_count = len(set(requested_seqs))
    obs.upload_ack_type = ack_type
    obs.statustexts.extend(upload_texts)
    report.metric("exclusion_upload_requested_seqs", requested_seqs)
    report.metric("exclusion_upload_ack_type", ack_type)
    report.metric("exclusion_upload_statustexts", upload_texts[:10])
    report.require("exclusion_upload_required", upload_ok)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="fence")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    obs.statustexts.extend(arm_obs.statustexts)
    report.metric("exclusion_valid_arm_result", arm_res)
    report.metric("exclusion_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("exclusion_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    runner.setup_supervisor(
        max_radius_m=EXCLUSION_SUPERVISOR_RADIUS_M,
        max_altitude_m=EXCLUSION_SUPERVISOR_ALT_M,
    )
    report.check(
        "exclusion_supervisor_envelope_500",
        runner.supervisor.envelope.max_radius_m == EXCLUSION_SUPERVISOR_RADIUS_M
        and runner.supervisor.envelope.max_altitude_m == EXCLUSION_SUPERVISOR_ALT_M
        and runner.supervisor.envelope.polygon_en is None
        and not runner.supervisor.envelope.exclusion_polygons_en,
        [
            runner.supervisor.envelope.max_radius_m,
            runner.supervisor.envelope.max_altitude_m,
        ],
    )
    adapter_a.hover_speed_mps = 3.0

    # Probe software exclusion-polygon clamping on an isolated temporary supervisor
    # without altering the out-of-range main scenario supervisor.
    shifted_incl = tuple(
        (origin_pose.east + e, origin_pose.north + n)
        for e, n in EXCLUSION_INCLUSION_VERTICES_EN
    )
    shifted_excl = tuple(
        (origin_pose.east + e, origin_pose.north + n)
        for e, n in EXCLUSION_ZONE_VERTICES_EN
    )
    temp_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=EXCLUSION_SUPERVISOR_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=EXCLUSION_SUPERVISOR_ALT_M,
            polygon_en=shifted_incl,
            exclusion_polygons_en=(shifted_excl,),
            home_en=(origin_pose.east, origin_pose.north),
        )
    )
    probe_edge = temp_sup.filter(
        Command(0.0, 1.0, 0.0),
        Pose(origin_pose.east, origin_pose.north + 11.8, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=3.0,
    )
    probe_inside = temp_sup.filter(
        Command(0.0, 0.5, 0.0),
        Pose(origin_pose.east, origin_pose.north + 15.0, 0.0),
        altitude_m=5.0,
        manual_kill=False,
        dt=0.5,
        max_speed_mps=3.0,
    )
    obs.software_exclusion_clamp_ok = (
        probe_edge.clamped
        and "geofence_exclusion" in probe_edge.reasons
        and 0.0 < probe_edge.command.forward < 0.2
        and probe_inside.clamped
        and "geofence_exclusion" in probe_inside.reasons
        and probe_inside.command.forward == 0.0
    )
    report.metric(
        "exclusion_software_clamp_probe",
        {
            "edge_forward": round(probe_edge.command.forward, 4),
            "edge_reasons": list(probe_edge.reasons),
            "inside_forward": probe_inside.command.forward,
            "inside_reasons": list(probe_inside.reasons),
        },
    )

    def rel_en() -> tuple[float, float]:
        with runner.lock:
            pose = adapter_a.pose()
        return pose.east - origin_pose.east, pose.north - origin_pose.north

    def record_pose(de: float, dn: float) -> None:
        obs.max_abs_coord_m = max(obs.max_abs_coord_m, abs(de), abs(dn))
        if not point_in_polygon(de, dn, EXCLUSION_INCLUSION_VERTICES_EN):
            obs.all_poses_inside_inclusion = False
        if point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN):
            obs.pose_entered_exclusion_seen = True

    def tick_and_record(cmd: Command):
        safe = runner.fence_tick(cmd)
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        return safe

    # Confirm clear FENCE_STATUS and fresh SYS_STATUS directly on MavlinkAdapter over serial1.
    preflight_deadline = time.monotonic() + 8.0
    while time.monotonic() < preflight_deadline:
        tick_and_record(Command(0.0, 0.0, 0.0))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            fs_fresh = adapter_a.fence_status_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if fs is not None and fs_fresh and fs.breach_status == 0 and fs.breach_count == 0:
            obs.adapter_initial_clear_seen = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.adapter_initial_clear_seen and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)
    report.require("exclusion_initial_clear_required", obs.adapter_initial_clear_seen)

    # Fly north into the interior exclusion box while staying well inside the outer inclusion square.
    breach_t: float | None = None
    max_distance_m = 0.0
    fly_deadline = time.monotonic() + 30.0
    while time.monotonic() < fly_deadline and not obs.adapter_breach_status_seen:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = runner.fence_tick(Command(0.0, 1.0, 0.0))
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            obs.supervisor_clamped = True
        if safe.kill_latched:
            obs.supervisor_kill = True
        de, dn = rel_en()
        record_pose(de, dn)
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and fs.breach_status != 0:
            obs.adapter_breach_status_seen = True
            obs.adapter_breach_type = fs.breach_type
            obs.adapter_breach_count = max(obs.adapter_breach_count, fs.breach_count)
            obs.adapter_breach_mitigation = fs.breach_mitigation
            obs.supervisor_forward_at_breach = safe.command.forward
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if fields["vx"] > 0.0:
                    obs.forward_frame_at_breach = True
            breach_t = time.monotonic()
        time.sleep(TICK_S)

    mode_start = time.monotonic()
    mode_deadline = mode_start + 8.0
    adapter_rtl_exited = False
    while time.monotonic() < mode_deadline and not (obs.mode_rtl and obs.adapter_mode_rtl):
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        max_distance_m = max(max_distance_m, math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.adapter_mode_rtl = True
            elif obs.adapter_mode_rtl:
                adapter_rtl_exited = True
        time.sleep(0.05)
    report.timing("exclusion_mode_switch_s", time.monotonic() - (breach_t or mode_start))

    peak = max_distance_m
    return_t = time.monotonic()
    active_profile = resolve_profile(report.profile)
    return_deadline = return_t + 30.0
    while time.monotonic() < return_deadline:
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if (
            fs is not None
            and fs.breach_status == 0
            and fs.breach_count >= 1
            and not point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN)
        ):
            obs.adapter_breach_cleared = True
        if (
            obs.return_decrease_m >= 2.0
            and obs.adapter_breach_cleared
            and (
                not active_profile.fence_clear_statustext
                or (
                    any(is_fence_cleared_text(t) for t in obs.statustexts)
                    and any(is_fence_cleared_text(t) for t in ad_texts)
                )
            )
        ):
            break
        time.sleep(TICK_S)
    report.timing("exclusion_return_clear_s", time.monotonic() - return_t)

    clear_deadline = time.monotonic() + 20.0
    while time.monotonic() < clear_deadline:
        with runner.lock:
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if obs.adapter_breach_cleared and (
            not active_profile.fence_clear_statustext
            or (
                any(is_fence_cleared_text(t) for t in obs.statustexts)
                and any(is_fence_cleared_text(t) for t in ad_texts)
            )
        ):
            break
        tick_and_record(Command(0.0, 1.0, 0.0))
        de, dn = rel_en()
        record_pose(de, dn)
        obs.return_decrease_m = max(obs.return_decrease_m, peak - math.hypot(de, dn))
        _ingest_exclusion_gcs_messages(
            obs, _drain_messages(master), target_system=master.target_system, rtl_custom_mode=rtl_mode
        )
        with runner.lock:
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        if ap_now is not None and obs.adapter_mode_rtl and ap_now.custom_mode != rtl_mode:
            adapter_rtl_exited = True
        if (
            fs is not None
            and fs.breach_status == 0
            and fs.breach_count >= 1
            and not point_in_polygon(de, dn, EXCLUSION_ZONE_VERTICES_EN)
        ):
            obs.adapter_breach_cleared = True
        time.sleep(0.05)

    final_de, final_dn = rel_en()
    record_pose(final_de, final_dn)
    obs.final_outside_exclusion = not point_in_polygon(final_de, final_dn, EXCLUSION_ZONE_VERTICES_EN)
    obs.final_inside_inclusion = point_in_polygon(final_de, final_dn, EXCLUSION_INCLUSION_VERTICES_EN)
    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        obs.adapter_fresh = adapter_a.fresh()
        obs.adapter_kill_reason = adapter_a.kill_reason()
        fence_status_count_s1 = transport.inbound_msg_counts.get(MSG_FENCE_STATUS, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
        statustext_count_s1 = transport.inbound_msg_counts.get(MSG_STATUSTEXT, 0)
    obs.adapter_mode_rtl = (
        obs.adapter_mode_rtl
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.mode_rtl = obs.mode_rtl and obs.mode_rtl_last and not obs.mode_rtl_exited

    report.metric("exclusion_peak_distance_m", round(peak, 3))
    report.metric("exclusion_max_abs_coord_m", round(obs.max_abs_coord_m, 3))
    report.metric("exclusion_return_decrease_m", round(obs.return_decrease_m, 3))
    report.metric("exclusion_final_rel_en", [round(final_de, 3), round(final_dn, 3)])
    report.metric("exclusion_adapter_breach_type", obs.adapter_breach_type)
    report.metric("exclusion_adapter_breach_count", obs.adapter_breach_count)
    report.metric("exclusion_adapter_breach_mitigation", obs.adapter_breach_mitigation)
    report.metric("exclusion_fence_status_count_s1", fence_status_count_s1)
    report.metric("exclusion_sys_status_count_s1", sys_status_count_s1)
    report.metric("exclusion_statustext_count_s1", statustext_count_s1)
    report.metric(
        "exclusion_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("exclusion_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("exclusion_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("exclusion_statustexts", obs.statustexts[:30])
    report.metric("exclusion_adapter_statustexts", obs.adapter_statustexts[:30])
    report.metric("exclusion_last_custom_mode", obs.last_custom_mode)
    report.require(
        "exclusion_response_complete",
        evaluate_exclusion_fence_observation(
            report,
            obs,
            fence_breach_type_in_statustext=active_profile.fence_breach_type_in_statustext,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def _ingest_signed_rtl_messages(
    obs: SignedRtlObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
                obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
            elif obs.rtl_mode_gcs:
                obs.rtl_mode_exited = True
                obs.rtl_mode_stays_rtl = False
            else:
                obs.rtl_mode_stays_rtl = False
            if obs.rtl_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_signed_rtl_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Provision MAVLink 2 signing on serial1 and GCS serial0, prove negative crypto checks, multi-sensor follow, and signed RTL."""
    obs = SignedRtlObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("signed_rtl_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    rtl_custom_mode = mapping.get("RTL")
    report.require("signed_rtl_guided_mode_available", guided_custom_mode is not None)
    report.require("signed_rtl_rtl_mode_available", rtl_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    rtl_mode = int(rtl_custom_mode)

    # Phase 1: Provision MAVLink 2 signing while disarmed (strict allow_unsigned=False on serial1,
    # and matching signed GCS link_id=3 on serial0 so routed GCS heartbeats arrive signed too).
    adapter_signing = MavlinkSigning(
        SIGNED_RTL_TEST_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    orig_master_send = master.mav.send
    try:
        with runner.lock:
            adapter_a.poll()
            init_ts = adapter_a.setup_signing(adapter_signing, send_setup=True)
            transport_signing = adapter_signing.derive_link(SYNTHETIC_ALTITUDE_COMPID)
            transport.set_signing(transport_signing)
            obs.setup_signing_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) >= 1
            )
            obs.signing_active = adapter_a.signing_active
        master_send_lock = threading.RLock()

        def _locked_master_send(*args, **kwargs):
            with master_send_lock:
                return orig_master_send(*args, **kwargs)

        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                SIGNED_RTL_TEST_KEY,
                sign_outgoing=True,
                initial_timestamp=adapter_signing.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()
    report.metric("signed_rtl_initial_timestamp", init_ts)
    report.require("signed_rtl_setup_required", obs.setup_signing_sent and obs.signing_active)

    # Wait for signed telemetry to stream steadily over serial1 and drain any pre-signing transition packets.
    sign_deadline = time.monotonic() + 8.0
    signed_ready = False
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            verified = adapter_a.frames_signed_verified
            fresh = adapter_a.fresh()
            ss_now = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if verified >= 10 and fresh and ss_now is not None and ss_fresh:
            signed_ready = True
            break
        time.sleep(0.05)
    report.require("signed_rtl_stream_established", signed_ready)
    time.sleep(0.3)
    with runner.lock:
        adapter_a.poll()
        sig_errors_base = adapter_a.signature_error_count
        framing_errors_after_setup = adapter_a.framing_error_count
    obs.signature_errors_transition = sig_errors_base
    report.metric("signed_rtl_sig_errors_transition", sig_errors_base)
    report.metric("signed_rtl_framing_errors_after_setup", framing_errors_after_setup)

    # Switch to GUIDED before negative command test so mode stays observable.
    runner.guided()

    # Phase 2: Live negative cryptographic proofs on the signed serial1 link.
    # Capture an already-processed signed (1, 1) autopilot frame from recent_frames.
    with runner.lock:
        adapter_a.poll()
        captured_signed = [
            datagram
            for sysid, compid, _seq, datagram in transport.recent_frames
            if (sysid, compid) == (1, AUTOPILOT_COMPONENT)
            and len(datagram) >= 25
            and (datagram[2] & MAVLINK_IFLAG_SIGNED) != 0
        ]
    report.require("signed_rtl_captured_frame_available", bool(captured_signed))
    sample_signed = captured_signed[0]

    # Negative proof 1: unsigned LOCAL_POSITION_NED is rejected fail-closed without moving pose.
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        unsigned_pos = encode_local_position_ned(
            seq=250,
            time_boot_ms=999999,
            x=99.0,
            y=99.0,
            z=-5.0,
            vx=0.0,
            vy=0.0,
            vz=0.0,
            sysid=1,
            compid=1,
        )
        transport.inject(unsigned_pos)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        pose_after_uns = adapter_a.pose()
    obs.unsigned_rejected = sig_after == sig_before + 1
    obs.unsigned_pose_unchanged = (
        abs(pose_after_uns.north - 99.0) > 10.0 and abs(pose_after_uns.east - 99.0) > 10.0
    )

    # Negative proof 2: tampered MAC with huge future timestamp is rejected WITHOUT poisoning replay window.
    tampered = bytearray(sample_signed)
    tampered[-12:-6] = (0xFFFFFFFFFF00).to_bytes(6, "little")
    tampered[-1] ^= 0x01
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        verified_before_tamper = adapter_a.frames_signed_verified
        transport.inject(bytes(tampered))
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
    obs.tampered_rejected = sig_after == sig_before + 1
    time.sleep(0.5)
    with runner.lock:
        adapter_a.poll()
        verified_after_tamper = adapter_a.frames_signed_verified
        sig_after_wait = adapter_a.signature_error_count
    obs.post_tamper_stream_healthy = (
        verified_after_tamper >= verified_before_tamper + 3 and sig_after_wait == sig_after
    )

    # Negative proof 3: exact replay of previously accepted signed frame is rejected fail-closed
    # on both AltitudeRefreshTransport (blocking replay-to-synthetic-ALTITUDE laundering) and MavlinkAdapter.
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        transport_sig_before = transport.signature_failures
        transport.inject(sample_signed)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        transport_sig_after = transport.signature_failures
    obs.replayed_rejected = (
        sig_after == sig_before + 1 and transport_sig_after == transport_sig_before + 1
    )

    # Negative proof 4: ArduPilot on serial1 rejects raw unsigned COMMAND_LONG(RTL).
    with runner.lock:
        unsigned_rtl = encode_command_long(
            seq=adapter_a._seq,
            command=MAV_CMD_NAV_RETURN_TO_LAUNCH,
            target_system=1,
            target_component=1,
            sysid=1,
            compid=190,
        )
        transport.inner.send(unsigned_rtl)
    uns_cmd_deadline = time.monotonic() + 1.5
    stayed_guided_no_ack = True
    while time.monotonic() < uns_cmd_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_uns = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap_uns = adapter_a.autopilot_state()
        if ack_uns is not None:
            stayed_guided_no_ack = False
        if ap_uns is not None and ap_uns.custom_mode != guided_mode:
            stayed_guided_no_ack = False
        _drain_messages(master)
        time.sleep(0.05)
    obs.autopilot_rejected_unsigned_cmd = stayed_guided_no_ack

    # Phase 3: Checked arming, takeoff, and armed SETUP_SIGNING rejection via signed STATUSTEXT.
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="signed")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("signed_rtl_valid_arm_result", arm_res)
    report.metric("signed_rtl_valid_arm_statustexts", arm_obs.statustexts[:10])
    report.require("signed_rtl_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    with runner.lock:
        home_pose = adapter_a.pose()
        ss_init = adapter_a.sys_status()
        ss_init_fresh = adapter_a.sys_status_fresh()
    if (
        ss_init is not None
        and ss_init_fresh
        and ss_init.voltage_battery_v is not None
        and ss_init.voltage_battery_v > 0.0
    ):
        obs.adapter_sys_status_seen = True

    # While armed, send signed SETUP_SIGNING with an alternate key -> Copter must reject it via signed STATUSTEXT.
    with runner.lock:
        armed_setup_pkt = encode_setup_signing(
            seq=adapter_a._seq,
            target_system=1,
            target_component=1,
            secret_key=SIGNED_RTL_ALT_TEST_KEY,
            initial_timestamp=adapter_signing.timestamp,
            sysid=1,
            compid=190,
            signing=adapter_signing,
        )
        adapter_a._seq = (adapter_a._seq + 1) % 256
        transport.send(armed_setup_pkt)
        adapter_a.frames_signed_sent += 1
    armed_rej_deadline = time.monotonic() + 4.0
    while time.monotonic() < armed_rej_deadline:
        with runner.lock:
            adapter_a.poll()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_signing_armed_error_text(text) for text in ad_texts):
            obs.armed_setup_signing_rejected_statustext = True
            break
        time.sleep(0.05)

    # Phase 4: Live multi-sensor signed follow (phone_gnss + tag_gnss + BLE/ToF range_only + close_approach_camera_gate).
    council = Council(
        machine=ModeMachine(
            dead_reckon_s=SIGNED_RTL_DEAD_RECKON_S,
            return_home_s=SIGNED_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
        close_approach_camera_gate_m=SIGNED_RTL_CLOSE_CAMERA_GATE_M,
    )
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    def record_mode(mode_value: str) -> None:
        if not obs.escalation_order or obs.escalation_order[-1] != mode_value:
            obs.escalation_order.append(mode_value)

    def check_adapter_fence() -> None:
        with runner.lock:
            fs = adapter_a.fence_status()
        if fs is not None and (fs.breach_status != 0 or fs.breach_count > 0):
            obs.no_fence_breach = False

    takeoff_heading = home_pose.heading_deg
    hx = math.sin(math.radians(takeoff_heading))
    hy = math.cos(math.radians(takeoff_heading))
    _drain_messages(master)
    last_command: Command | None = None
    follow_no_clamp = True
    follow_no_kill = True

    # Phase 4a: Nominal phone_gnss + tag_gnss + consistent BLE range reading (> 9 m gate) until >= 2 m travel.
    follow_start = time.monotonic()
    follow_deadline = follow_start + 12.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.4 * elapsed
        rider_e = home_pose.east + rider_dist * hx
        rider_n = home_pose.north + rider_dist * hy
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dx_e = rider_e - pose.east
            dx_n = rider_n - pose.north
            true_range = max(0.5, math.hypot(dx_e, dx_n))
            est_phone = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_tag = offset_estimate(dx_e + 0.1, dx_n - 0.1, 1.0, pose.heading_deg)
            ble_rssi = -59.0 - 22.0 * math.log10(true_range)
            ble_reading = rssi_to_range(ble_rssi)
            result = council.tick(
                [
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                Conditions(),
                now=now,
                pose=pose,
                range_readings=[ble_reading],
            )
            command = result.command
            last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            kill_reason_now = adapter_a.kill_reason()
        record_mode(result.mode.value)
        if result.mode is Mode.TRACKING:
            obs.multisensor_tracking_seen = True
        if (
            result.range_check is not None
            and result.range_check.consistent
            and "companion_ble" in result.range_check.checked_sources
        ):
            obs.consistent_ble_checked = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped or any(
            reason.startswith(("geofence", "altitude")) for reason in safe.reasons
        ):
            follow_no_clamp = False
        if safe.kill_latched or kill_reason_now is not None:
            follow_no_kill = False
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        check_adapter_fence()
        if obs.multisensor_tracking_seen and obs.consistent_ble_checked and obs.follow_motion_m >= SIGNED_RTL_MIN_MOTION_M:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    # Phase 4b: Paired counter-factual close-approach camera gate check on live pose
    # (8 m <= 9 m gate, no camera: ungated Council approaches forward > 0, gated Council zeros forward == 0
    # and transmits signed zero-vx setpoint through the live SafetySupervisor).
    ungated_probe = Council(
        speed_scale_mps=adapter_a.hover_speed_mps,
        close_approach_camera_gate_m=None,
    )
    gated_probe = Council(
        speed_scale_mps=adapter_a.hover_speed_mps,
        close_approach_camera_gate_m=SIGNED_RTL_CLOSE_CAMERA_GATE_M,
    )
    ungated_fwd_sample: float | None = None
    gated_fwd_sample: float | None = None
    for _ in range(2):
        with runner.lock:
            mark = len(transport.sent_log)
            now = adapter_a.now()
            pose = adapter_a.pose()
            h_now = math.radians(pose.heading_deg)
            dx_e = 8.0 * math.sin(h_now)
            dx_n = 8.0 * math.cos(h_now)
            est_p = offset_estimate(dx_e, dx_n, 0.5, pose.heading_deg)
            est_t = offset_estimate(dx_e, dx_n, 0.5, pose.heading_deg)
            pair_readings = [
                Reading("phone_gnss", est_p, age_s=0.0),
                Reading("tag_gnss", est_t, age_s=0.0),
            ]
            ungated_res = ungated_probe.tick(pair_readings, Conditions(), now=now, pose=pose)
            gated_res = gated_probe.tick(pair_readings, Conditions(), now=now, pose=pose)
            last_command = gated_res.command
            safe = supervisor.step_adapter(
                adapter_a,
                gated_res.command,
                now=now,
                mode=gated_res.mode,
                request_return_home=gated_res.request_return_home,
            )
            sent_id84 = runner.id84_since(mark, signing=adapter_signing)
        ungated_fwd_sample = ungated_res.command.forward
        gated_fwd_sample = gated_res.command.forward
        if (
            ungated_res.mode is Mode.TRACKING
            and ungated_res.command.forward > 0.0
            and gated_res.mode is Mode.TRACKING
            and gated_res.command.forward == 0.0
            and sent_id84
            and all(fields["vx"] == 0.0 for _s, _d, fields in sent_id84)
        ):
            obs.close_approach_camera_gate_blocked = True
        if safe.clamped or safe.kill_latched:
            follow_no_clamp = False
        check_adapter_fence()
        time.sleep(TICK_S)
    report.metric(
        "signed_rtl_close_gate_ungated_forward",
        None if ungated_fwd_sample is None else round(ungated_fwd_sample, 4),
    )
    report.metric(
        "signed_rtl_close_gate_gated_forward",
        None if gated_fwd_sample is None else round(gated_fwd_sample, 4),
    )

    # Phase 4c: Range-only ToF inconsistency (1.2 m ToF vs 12 m GNSS -> variance inflated -> DEGRADED).
    for _ in range(2):
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            h_now = math.radians(pose.heading_deg)
            dx_e = 12.0 * math.sin(h_now)
            dx_n = 12.0 * math.cos(h_now)
            est_p = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_t = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            bad_tof = tof_range(1.2, sigma_m=0.15)
            if bad_tof is None:
                raise HarnessFailure("tof_range(1.2) returned None")
            result = council.tick(
                [Reading("phone_gnss", est_p, age_s=0.0), Reading("tag_gnss", est_t, age_s=0.0)],
                Conditions(),
                now=now,
                pose=pose,
                range_readings=[bad_tof],
            )
            last_command = result.command
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
        record_mode(result.mode.value)
        if (
            result.mode is Mode.DEGRADED
            and result.range_check is not None
            and not result.range_check.consistent
            and result.range_check.variance_scale > 1.0
        ):
            obs.range_inconsistency_degraded = True
        if safe.clamped or safe.kill_latched:
            follow_no_clamp = False
        check_adapter_fence()
        time.sleep(TICK_S)

    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    report.metric("signed_rtl_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("signed_rtl_altitude_before_rtl_m", round(obs.altitude_before_rtl_m, 3))

    # Phase 5: Sensor dropout -> DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED -> signed RTL -> disarm.
    _drain_messages(master)
    t_rtl_req: float | None = None
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    phase5_rtl_cmd_long_count = 0
    phase5_rtl_cmd_long_all_signed = True
    live_non_guided_seen = False
    probe_non_guided_ok = False
    dropout_deadline = time.monotonic() + SIGNED_RTL_RETURN_HOME_S + SIGNED_RTL_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
            now = adapter_a.now()
            pose = adapter_a.pose()
            result = council.tick([], Conditions(), now=now, pose=pose)
            if result.hold_last_command and last_command is not None:
                command = last_command
            else:
                command = result.command
                last_command = command
            safe = supervisor.step_adapter(
                adapter_a,
                command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            alt_now = adapter_a.altitude_m()
            pose_now = adapter_a.pose()
            ap_now = adapter_a.autopilot_state()
            ack_now = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            rtl_latched_now = supervisor.rtl_requested
            ad_texts_now = [entry.text for entry in adapter_a.status_texts()]

        record_mode(result.mode.value)
        if result.mode is Mode.RETURN_HOME_REQUESTED:
            if t_rtl_req is None:
                t_rtl_req = time.monotonic()
            if rtl_latched_now:
                obs.supervisor_rtl_latched = True

        if safe.kill_latched:
            obs.supervisor_kill = True

        for _stamp, datagram in runner.outbound_frames_since(mark):
            try:
                frame = decode_frame(datagram, signing=adapter_signing, commit_signature=False)
            except MavlinkError:
                continue
            if (
                frame.msgid == MSG_COMMAND_LONG
                and int(frame.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH
            ):
                phase5_rtl_cmd_long_count += 1
                if not frame.signed:
                    phase5_rtl_cmd_long_all_signed = False
            elif (
                t_rtl_req is not None
                and frame.msgid == MSG_SET_POSITION_TARGET_LOCAL_NED
                and not runner.all_zero(dict(frame.fields))
            ):
                obs.post_rtl_nonzero_setpoints += 1

        if t_rtl_req is not None:
            obs.supervisor_tick_count += 1
            if ack_now is not None and obs.command_ack_s is None:
                obs.command_ack_s = time.monotonic() - t_rtl_req
                obs.command_ack_command = ack_now.command
                obs.command_ack_result = ack_now.result
                obs.command_ack_target_system = ack_now.target_system
                obs.command_ack_target_component = ack_now.target_component
            if any(is_disarming_text(text) for text in ad_texts_now):
                obs.adapter_disarm_statustext = True

            _ingest_signed_rtl_messages(
                obs,
                _drain_messages(master),
                target_system=master.target_system,
                rtl_custom_mode=rtl_mode,
                t0=t_rtl_req,
            )
            obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
            obs.final_altitude_m = alt_now
            obs.final_home_distance_m = math.hypot(
                pose_now.east - home_pose.east, pose_now.north - home_pose.north
            )
            if ap_now is not None:
                if ap_now.custom_mode == rtl_mode:
                    obs.rtl_mode_adapter = True
                    if "autopilot_non_guided" in safe.reasons:
                        live_non_guided_seen = True
                    if not probe_non_guided_ok:
                        probe_sup = SafetySupervisor(
                            supervisor.envelope,
                            suppress_non_guided=True,
                            guided_custom_mode=guided_mode,
                        )
                        with runner.lock:
                            probe_mark = len(transport.sent_log)
                            probe_safe = probe_sup.step_adapter(
                                adapter_a, Command(0.3, 0.8, 0.2), now=adapter_a.now()
                            )
                            probe_frames = runner.id84_since(probe_mark, signing=adapter_signing)
                        probe_zeros = bool(probe_frames) and all(
                            runner.all_zero(fields) for _s, _d, fields in probe_frames
                        )
                        if (
                            probe_safe.clamped
                            and probe_safe.command == Command(0.0, 0.0, 0.0)
                            and "autopilot_non_guided" in probe_safe.reasons
                            and probe_zeros
                        ):
                            probe_non_guided_ok = True
                    if live_non_guided_seen and probe_non_guided_ok:
                        obs.non_guided_suppressed = True
                elif obs.rtl_mode_adapter:
                    adapter_rtl_exited = True
                if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                    obs.adapter_disarmed = not adapter_rearmed
                elif obs.adapter_disarmed and ap_now.armed:
                    adapter_rearmed = True
                    obs.adapter_disarmed = False
            if obs.gcs_disarmed and obs.adapter_disarmed:
                if disarm_seen_t is None:
                    disarm_seen_t = time.monotonic()
                elif time.monotonic() - disarm_seen_t >= 1.5:
                    break
        else:
            for msg in _drain_messages(master):
                if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                    fields = fence_status_fields(msg)
                    if fields["breach_status"] or fields["breach_count"] > 0:
                        obs.no_fence_breach = False
        check_adapter_fence()
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.adapter_kill_reason = adapter_a.kill_reason()
        obs.adapter_fresh = adapter_a.fresh()
        ap_final = adapter_a.autopilot_state()
        ss_final = adapter_a.sys_status()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_disarming_text(text) for text in obs.adapter_statustexts):
            obs.adapter_disarm_statustext = True
        obs.signed_frames_verified = adapter_a.frames_signed_verified
        obs.signed_frames_sent = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_base
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_after_setup
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        command_ack_count_s1 = transport.inbound_msg_counts.get(MSG_COMMAND_ACK, 0)
        command_long_count_out = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
        sys_status_count_s1 = transport.inbound_msg_counts.get(MSG_SYS_STATUS, 0)
        statustext_count_s1 = transport.inbound_msg_counts.get(MSG_STATUSTEXT, 0)
        seq_gap_events = adapter_a.seq_gap_events
        seq_gap_frames = adapter_a.seq_gap_frames
    obs.command_long_rtl_count = (
        0
        if phase5_rtl_cmd_long_count == 0
        else (
            command_long_count_out
            if command_long_count_out != phase5_rtl_cmd_long_count
            else phase5_rtl_cmd_long_count
        )
    )
    obs.command_long_rtl_signed = (
        phase5_rtl_cmd_long_count == 1 and phase5_rtl_cmd_long_all_signed
    )
    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    obs.rtl_mode_gcs = obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl
    obs.rtl_mode_adapter = (
        obs.rtl_mode_adapter
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == rtl_mode
    )

    if obs.command_ack_s is not None:
        report.timing("signed_rtl_command_ack_s", obs.command_ack_s)
    if obs.rtl_response_s is not None:
        report.timing("signed_rtl_response_s", obs.rtl_response_s)
    if obs.disarm_time_s is not None:
        report.timing("signed_rtl_auto_disarm_s", obs.disarm_time_s)
    report.metric("signed_rtl_escalation_order", obs.escalation_order)
    report.metric("signed_rtl_frames_verified", obs.signed_frames_verified)
    report.metric("signed_rtl_frames_sent", obs.signed_frames_sent)
    report.metric("signed_rtl_signature_errors_delta", obs.signature_errors_delta)
    report.metric("signed_rtl_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("signed_rtl_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("signed_rtl_seq_gap_events", seq_gap_events)
    report.metric("signed_rtl_seq_gap_frames", seq_gap_frames)
    report.metric(
        "signed_rtl_command_ack",
        {
            "command": obs.command_ack_command,
            "result": obs.command_ack_result,
            "target_system": obs.command_ack_target_system,
            "target_component": obs.command_ack_target_component,
        },
    )
    report.metric("signed_rtl_command_ack_count_s1", command_ack_count_s1)
    report.metric("signed_rtl_command_long_count_out", command_long_count_out)
    report.metric("signed_rtl_sys_status_count_s1", sys_status_count_s1)
    report.metric("signed_rtl_statustext_count_s1", statustext_count_s1)
    report.metric(
        "signed_rtl_sys_status_voltage_v",
        None if ss_final is None else ss_final.voltage_battery_v,
    )
    report.metric("signed_rtl_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("signed_rtl_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric(
        "signed_rtl_final_home_distance_m",
        None if obs.final_home_distance_m is None else round(obs.final_home_distance_m, 3),
    )
    report.metric("signed_rtl_sim_hit_ground", obs.sim_hit_ground_seen)
    report.metric("signed_rtl_post_rtl_nonzero_setpoints", obs.post_rtl_nonzero_setpoints)
    report.metric("signed_rtl_statustexts", obs.statustexts[:30])
    report.metric("signed_rtl_adapter_statustexts", obs.adapter_statustexts[:30])
    report.metric("signed_rtl_last_custom_mode", obs.last_custom_mode)
    report.metric("signed_rtl_armed_final_gcs", obs.armed_last)
    report.metric(
        "signed_rtl_final_autopilot_state",
        None
        if ap_final is None
        else {
            "armed": ap_final.armed,
            "custom_mode": ap_final.custom_mode,
            "system_status": ap_final.system_status,
        },
    )
    report.require(
        "signed_rtl_response_complete", evaluate_signed_rtl_observation(report, obs)
    )


def _ingest_gnss_land_messages(
    obs: GnssLandObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if not _is_autopilot_msg(msg, target_system):
                continue
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_statustext_gcs = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_seen = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == land_custom_mode:
                if not obs.land_mode_gcs and t0 is not None:
                    obs.ekf_response_s = time.monotonic() - t0
                obs.land_mode_gcs = True
                obs.land_mode_stays_land = not obs.land_mode_exited
            elif obs.land_mode_gcs:
                obs.land_mode_exited = True
                obs.land_mode_stays_land = False
            else:
                obs.land_mode_stays_land = False
            if obs.land_mode_gcs and not obs.armed_last:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm and t0 is not None:
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_gnss_land_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Exercise GLOBAL_POSITION_INT/GPS_RAW_INT/EXTENDED_SYS_STATE, companion+places follow, and GPS-loss EKF LAND."""
    obs = GnssLandObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("gnss_land_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_custom_mode = mapping.get("GUIDED")
    land_custom_mode = mapping.get("LAND")
    report.require("gnss_land_guided_mode_available", guided_custom_mode is not None)
    report.require("gnss_land_land_mode_available", land_custom_mode is not None)
    guided_mode = int(guided_custom_mode)
    land_mode = int(land_custom_mode)

    # Phase 1: Request EXTENDED_SYS_STATE stream on serial1 and check ground GNSS/global/landed telemetry.
    with runner.lock:
        adapter_a.request_message_interval(
            MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US
        )
    p1_deadline = time.monotonic() + 8.0
    while time.monotonic() < p1_deadline:
        with runner.lock:
            adapter_a.poll()
            ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            gps = adapter_a.gps_raw()
            gps_fresh = adapter_a.gps_raw_fresh()
            gp = adapter_a.global_position()
            gp_fresh = adapter_a.global_position_fresh()
            dp = adapter_a.drone_pose()
            att_fresh = adapter_a.attitude_fresh()
        if ack is not None:
            obs.interval_ack_command = ack.command
            obs.interval_ack_result = ack.result
            obs.interval_ack_target_system = ack.target_system
            obs.interval_ack_target_component = ack.target_component
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if (
            gps is not None
            and gps_fresh
            and gps.has_3d_fix
            and gps.satellites_visible >= 6
            and gps.eph_m is not None
        ):
            obs.ground_gps_3d_fix_ok = True
        if (
            gp is not None
            and gp_fresh
            and dp is not None
            and att_fresh
            and haversine_m(dp.lat, dp.lon, HOME_LAT, HOME_LON) < 10.0
            and angular_diff_deg(dp.heading_deg, HOME_HEADING_DEG) <= COMBINED_HEADING_TOL_DEG
        ):
            obs.ground_global_pose_aligned = True
        if (
            ack is not None
            and obs.ground_landed_state_ok
            and obs.ground_gps_3d_fix_ok
            and obs.ground_global_pose_aligned
        ):
            break
        time.sleep(0.05)

    # Phase 2: Checked arming + takeoff + confirm IN_AIR EXTENDED_SYS_STATE.
    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="gnss_land")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("gnss_land_valid_arm_result", arm_res)
    report.require("gnss_land_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)

    # Phase 3: Live GLOBAL_POSITION_INT -> adapter.drone_pose() -> companion_estimate() + places.active_places() follow.
    with runner.lock:
        home_pose = adapter_a.pose()
        home_dp = adapter_a.drone_pose()
    report.require("gnss_land_drone_pose_available", home_dp is not None)
    assert home_dp is not None
    hx = math.sin(math.radians(home_dp.heading_deg))
    hy = math.cos(math.radians(home_dp.heading_deg))
    place_lat, place_lon = en_to_latlon(home_dp.lat, home_dp.lon, 6.0 * hx, 6.0 * hy)
    far_lat, far_lon = en_to_latlon(home_dp.lat, home_dp.lon, -300.0 * hx, -300.0 * hy)
    glare_place = Place(
        name="synthetic-glare-zone",
        lat=place_lat,
        lon=place_lon,
        radius_m=8.0,
        attention={"camera": GNSS_LAND_PLACE_CAMERA_FACTOR},
    )
    far_place = Place(
        name="synthetic-distant-zone",
        lat=far_lat,
        lon=far_lon,
        radius_m=8.0,
        attention={"phone_gnss": 0.1},
    )
    all_places = [glare_place, far_place]

    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        require_gps_3d_fix=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 15.0
    next_t = follow_start
    follow_no_clamp = True
    follow_no_kill = True
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 13.0 + 0.4 * elapsed
        rider_lat, rider_lon = en_to_latlon(
            home_dp.lat, home_dp.lon, rider_dist * hx, rider_dist * hy
        )
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            if dp is not None:
                matched_places = active_places(all_places, dp.lat, dp.lon, dp.heading_deg)
                overrides = combined_attention(matched_places)
                est = companion_estimate(
                    CompanionFix(lat=rider_lat, lon=rider_lon, accuracy_m=1.0, t=now),
                    dp,
                    now=now,
                )
            else:
                matched_places = []
                overrides = {}
                est = None
            readings = [] if est is None else [Reading("phone_gnss", est, age_s=0.0)]
            result = council.tick(
                readings,
                Conditions(),
                overrides=overrides,
                now=now,
                pose=pose,
            )
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            kill_reason_now = adapter_a.kill_reason()
            fs = adapter_a.fence_status()
        if result.mode is Mode.TRACKING and est is not None:
            obs.companion_tracking_seen = True
        if [p.name for p in matched_places] == ["synthetic-glare-zone"]:
            obs.place_override_selective = True
            obs.place_camera_weight = result.weights.get("camera")
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped:
            follow_no_clamp = False
        if safe.kill_latched or kill_reason_now is not None:
            follow_no_kill = False
        if fs is not None and (fs.breach_status != 0 or fs.breach_count > 0):
            obs.no_fence_breach = False
        for msg in _drain_messages(master):
            if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, master.target_system):
                fields = fence_status_fields(msg)
                if fields["breach_status"] or fields["breach_count"] > 0:
                    obs.no_fence_breach = False
        if (
            obs.companion_tracking_seen
            and obs.place_override_selective
            and obs.follow_motion_m >= GNSS_LAND_MIN_MOTION_M
        ):
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))
    obs.follow_no_clamp_or_kill = follow_no_clamp and follow_no_kill
    with runner.lock:
        gp_before = adapter_a.global_position()
        obs.altitude_before_loss_m = (
            gp_before.relative_alt_m if gp_before is not None else adapter_a.altitude_m()
        )
    report.metric("gnss_land_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("gnss_land_place_camera_weight", obs.place_camera_weight)
    report.metric("gnss_land_altitude_before_loss_m", round(obs.altitude_before_loss_m, 3))

    # Phase 4: Inject SIM_GPS_DISABLE=1 -> early software gps_no_3d_fix clamp -> EKF LAND -> touchdown & auto-disarm.
    _drain_messages(master)
    t_gps_disable = time.monotonic()
    set_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = set_val is not None and abs(set_val - 1.0) <= 0.01
    report.require("gnss_land_sim_gps_disable_required", obs.sim_gps_disable_set, str(set_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    probe_non_guided_ok = False
    gps_loss_mark: int | None = None
    phase4_deadline = t_gps_disable + GNSS_LAND_EKF_RESPONSE_LIMIT_S + GNSS_LAND_DISARM_LIMIT_S + 15.0
    next_t = time.monotonic()
    while time.monotonic() < phase4_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
            now = adapter_a.now()
            safe = supervisor.step_adapter(
                adapter_a,
                Command(0.0, 0.5, 0.0),
                now=now,
            )
            gps_now = adapter_a.gps_raw()
            dp_gated_now = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            gp_now = adapter_a.global_position()
            ap_now = adapter_a.autopilot_state()
            ext_now = adapter_a.extended_sys_state()
            ad_texts_now = [entry.text for entry in adapter_a.status_texts()]
            fresh_now = adapter_a.fresh()
            kill_reason_now = adapter_a.kill_reason()
            fs_now = adapter_a.fence_status()
            id84_batch = runner.id84_since(mark)

        obs.supervisor_tick_count += 1
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix:
            if obs.gps_loss_detected_s is None:
                obs.gps_loss_detected_s = time.monotonic() - t_gps_disable
                obs.gps_loss_fix_type = gps_now.fix_type
                gps_loss_mark = mark
            if dp_gated_now is None:
                obs.drone_pose_gated_on_loss = True
            if (
                "gps_no_3d_fix" in safe.reasons
                and safe.command == Command(0.0, 0.0, 0.0)
                and ap_now is not None
                and ap_now.custom_mode == guided_mode
            ):
                obs.gps_supervisor_clamped_before_ekf = True
        if gps_loss_mark is not None:
            for _s, _d, fields in id84_batch:
                if not runner.all_zero(fields):
                    obs.post_loss_nonzero_setpoints += 1
        if not fresh_now and kill_reason_now == "stale" and safe.kill_latched and "telemetry_stale" in safe.reasons:
            obs.local_pos_stale_failclosed = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts_now):
            obs.ekf_failsafe_statustext_adapter = True
        if any(is_disarming_text(t) for t in ad_texts_now):
            obs.disarm_statustext_adapter = True
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
                if not probe_non_guided_ok and fresh_now:
                    probe_sup = SafetySupervisor(
                        supervisor.envelope,
                        suppress_non_guided=True,
                        guided_custom_mode=guided_mode,
                    )
                    with runner.lock:
                        p_mark = len(transport.sent_log)
                        probe_safe = probe_sup.step_adapter(
                            adapter_a,
                            Command(0.3, 0.8, 0.2),
                            now=adapter_a.now(),
                        )
                        p_frames = runner.id84_since(p_mark)
                    if (
                        probe_safe.clamped
                        and not probe_safe.kill_latched
                        and probe_safe.command == Command(0.0, 0.0, 0.0)
                        and "autopilot_non_guided" in probe_safe.reasons
                        and "autopilot_non_guided" in safe.reasons
                        and bool(p_frames)
                        and all(runner.all_zero(fields) for _s, _d, fields in p_frames)
                    ):
                        probe_non_guided_ok = True
                        obs.non_guided_suppressed = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False

        _ingest_gnss_land_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_gps_disable,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.global_position_fresh_final = adapter_a.global_position_fresh()
        obs.autopilot_state_fresh_final = adapter_a.autopilot_state_fresh()
        obs.ext_state_fresh_final = adapter_a.extended_sys_state_fresh()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        if any(is_ekf_failsafe_text(t) for t in obs.adapter_statustexts):
            obs.ekf_failsafe_statustext_adapter = True
        if any(is_disarming_text(t) for t in obs.adapter_statustexts):
            obs.disarm_statustext_adapter = True
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        gps_raw_count_s1 = transport.inbound_msg_counts.get(MSG_GPS_RAW_INT, 0)
        global_pos_count_s1 = transport.inbound_msg_counts.get(MSG_GLOBAL_POSITION_INT, 0)
        ext_sys_count_s1 = transport.inbound_msg_counts.get(MSG_EXTENDED_SYS_STATE, 0)
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_gcs and obs.land_mode_stays_land and not obs.land_mode_exited
    )
    obs.land_mode_gcs = obs.land_mode_gcs and obs.land_mode_stays_land
    obs.land_mode_adapter = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.gps_loss_detected_s is not None:
        report.timing("gnss_land_gps_loss_detected_s", obs.gps_loss_detected_s)
    if obs.ekf_response_s is not None:
        report.timing("gnss_land_ekf_response_s", obs.ekf_response_s)
    if obs.disarm_time_s is not None:
        report.timing("gnss_land_auto_disarm_s", obs.disarm_time_s)
    report.metric("gnss_land_gps_loss_fix_type", obs.gps_loss_fix_type)
    report.metric("gnss_land_gps_raw_count_s1", gps_raw_count_s1)
    report.metric("gnss_land_global_pos_count_s1", global_pos_count_s1)
    report.metric("gnss_land_ext_sys_count_s1", ext_sys_count_s1)
    report.metric("gnss_land_min_global_rel_alt_m", round(obs.min_global_rel_alt_m, 3))
    report.metric("gnss_land_final_global_rel_alt_m", round(obs.final_global_rel_alt_m, 3))
    report.metric("gnss_land_post_loss_nonzero_setpoints", obs.post_loss_nonzero_setpoints)
    report.metric("gnss_land_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("gnss_land_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("gnss_land_statustexts", obs.statustexts[-30:])
    report.metric("gnss_land_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "gnss_land_response_complete", evaluate_gnss_land_observation(report, obs)
    )


def _ingest_link_recovery_messages(
    obs: LinkRecoveryObservation,
    messages: list[object],
    *,
    target_system: int,
    guided_custom_mode: int,
    brake_custom_mode: int,
    rtl_custom_mode: int,
    land_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "brake" and is_fence_breach_text(text):
                obs.brake_statustext_gcs = True
            if phase == "recover" and is_fence_cleared_text(text):
                obs.recovery_statustext_cleared = True
            if phase in ("batt_low", "batt_crt"):
                if is_battery_low_text(text):
                    obs.batt_low_statustext_seen = True
                if is_battery_critical_text(text):
                    obs.batt_crt_statustext_seen = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if phase == "brake" and obs.last_custom_mode == brake_custom_mode:
                obs.brake_mode_gcs = True
            elif phase == "recover" and obs.last_custom_mode == guided_custom_mode:
                obs.recovery_guided_gcs = True
            elif phase == "signed_land" and obs.last_custom_mode == land_custom_mode:
                obs.signed_land_mode_gcs = True
            elif phase == "batt_low" and obs.last_custom_mode == rtl_custom_mode:
                if not obs.batt_low_rtl_gcs and t0 is not None:
                    obs.batt_low_response_s = time.monotonic() - t0
                obs.batt_low_rtl_gcs = True
            elif phase == "batt_crt":
                if obs.last_custom_mode == land_custom_mode:
                    if not obs.batt_crt_land_gcs and t0 is not None:
                        obs.batt_crt_response_s = time.monotonic() - t0
                    obs.batt_crt_land_gcs = True
                    obs.batt_crt_land_stays_land = not obs.batt_crt_land_exited
                elif obs.batt_crt_land_gcs:
                    obs.batt_crt_land_exited = True
                    obs.batt_crt_land_stays_land = False
                if obs.batt_crt_land_gcs and not obs.armed_last:
                    if (
                        not obs.gcs_disarmed
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


def run_link_recovery_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    impaired: LinkImpairmentTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove signed RF impairment, BRAKE fence + GUIDED recovery, 2-tier battery RTL->LAND, and RF blackout staleness."""
    active_profile = resolve_profile(report.profile)
    obs = LinkRecoveryObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("link_recovery_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    brake_cm = mapping.get("BRAKE")
    rtl_cm = mapping.get("RTL")
    land_cm = mapping.get("LAND")
    report.require(
        "link_recovery_modes_available",
        all(m is not None for m in (guided_cm, brake_cm, rtl_cm, land_cm)),
    )
    guided_mode = int(guided_cm)
    brake_mode = int(brake_cm)
    rtl_mode = int(rtl_cm)
    land_mode = int(land_cm)

    # Phase 1: Provision MAVLink 2 SHA-256-48 signing on serial1 and GCS serial0, request EXTENDED_SYS_STATE, arm, takeoff.
    adapter_signing = MavlinkSigning(
        SIGNED_RTL_TEST_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    orig_master_send = master.mav.send
    try:
        with runner.lock:
            adapter_a.poll()
            init_ts = adapter_a.setup_signing(adapter_signing, send_setup=True)
            transport_signing = adapter_signing.derive_link(SYNTHETIC_ALTITUDE_COMPID)
            transport.set_signing(transport_signing)
            obs.setup_signing_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) >= 1
            )
            obs.signing_active = adapter_a.signing_active
        master_send_lock = threading.RLock()

        def _locked_master_send(*args, **kwargs):
            with master_send_lock:
                return orig_master_send(*args, **kwargs)

        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                SIGNED_RTL_TEST_KEY,
                sign_outgoing=True,
                initial_timestamp=adapter_signing.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()
    report.metric("link_recovery_initial_timestamp", init_ts)
    report.require("link_recovery_setup_required", obs.setup_signing_sent and obs.signing_active)

    sign_deadline = time.monotonic() + 8.0
    signed_ready = False
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            if (
                adapter_a.frames_signed_verified >= 10
                and adapter_a.fresh()
                and adapter_a.sys_status() is not None
                and adapter_a.sys_status_fresh()
            ):
                signed_ready = True
                break
        time.sleep(0.05)
    report.require("link_recovery_signed_stream_ready", signed_ready)

    with runner.lock:
        t_ext_cmd_adapter = adapter_a.now()
        adapter_a.request_message_interval(
            MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US
        )
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack is not None
            and ack.command == MAV_CMD_SET_MESSAGE_INTERVAL
            and ack.result == MAV_RESULT_ACCEPTED
            and ack.target_system in (0, 1)
            and ack.target_component in (0, 190)
            and ack.updated_s >= t_ext_cmd_adapter
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="link_recovery")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("link_recovery_valid_arm_result", arm_res)
    report.require("link_recovery_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)

    runner.takeoff()
    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)

    with runner.lock:
        home_pose = adapter_a.pose()
        framing_errors_after_setup = adapter_a.framing_error_count
        sig_errors_after_setup = adapter_a.signature_error_count
        seq_gap_events_before = adapter_a.seq_gap_events
        seq_gap_frames_before = adapter_a.seq_gap_frames

    def _align_heartbeat_edge() -> None:
        with runner.lock:
            ap0 = adapter_a.autopilot_state()
            prev_hb_s = None if ap0 is None else ap0.updated_s
        hb_deadline = time.monotonic() + 2.0
        while time.monotonic() < hb_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_cur = adapter_a.autopilot_state()
            if ap_cur is not None and (prev_hb_s is None or ap_cur.updated_s > prev_hb_s):
                break
            time.sleep(0.02)

    # Phase 2: Live signed follow under synthetic RF drop + reorder + short 0.7 s burst fade.
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))
    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=LINK_RECOVERY_FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    _align_heartbeat_edge()
    orig_stale_after_s = adapter_a.stale_after_s
    report.metric("link_recovery_impaired_stale_after_s", LINK_RECOVERY_IMPAIRED_STALE_AFTER_S)
    with runner.lock:
        adapter_a.stale_after_s = LINK_RECOVERY_IMPAIRED_STALE_AFTER_S
    impaired.set_impairment(
        inbound_drop_rate=LINK_RECOVERY_INBOUND_DROP,
        outbound_drop_rate=LINK_RECOVERY_OUTBOUND_DROP,
        inbound_reorder_rate=LINK_RECOVERY_INBOUND_REORDER,
    )
    try:
        p2_start = time.monotonic()
        p2_deadline = p2_start + 15.0
        next_t = p2_start
        while time.monotonic() < p2_deadline:
            rider_e = home_pose.east + 11.5 * hx
            rider_n = home_pose.north + 11.5 * hy
            with runner.lock:
                now = adapter_a.now()
                pose = adapter_a.pose()
                est = offset_estimate(
                    rider_e - pose.east, rider_n - pose.north, 0.6, pose.heading_deg
                )
                result = council.tick(
                    [Reading("phone_gnss", est, age_s=0.0)], Conditions(), now=now, pose=pose
                )
                safe = supervisor.step_adapter(adapter_a, result.command, now=now, mode=result.mode)
                pose_after = adapter_a.pose()
                kill_now = adapter_a.kill_reason()
                fresh_now = adapter_a.fresh()
                sig_delta = adapter_a.signature_error_count - sig_errors_after_setup
                in_drop = impaired.inbound_dropped
                out_drop = impaired.outbound_dropped
                in_reord = impaired.inbound_reordered
                gap_ev = adapter_a.seq_gap_events - seq_gap_events_before
                gap_fr = adapter_a.seq_gap_frames - seq_gap_frames_before
            obs.impaired_follow_motion_m = max(
                obs.impaired_follow_motion_m,
                math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
            )
            if safe.kill_latched or kill_now is not None:
                obs.impaired_follow_no_kill = False
            obs.impaired_follow_fresh = fresh_now
            _drain_messages(master)
            if (
                obs.impaired_follow_motion_m >= LINK_RECOVERY_MIN_MOTION_M
                and in_drop >= 5
                and out_drop >= 1
                and in_reord >= 1
                and gap_ev > 0
                and gap_fr > 0
                and sig_delta >= 1
            ):
                break
            next_t += TICK_S
            time.sleep(max(0.0, next_t - time.monotonic()))

        with runner.lock:
            obs.impaired_inbound_dropped = impaired.inbound_dropped
            obs.impaired_outbound_dropped = impaired.outbound_dropped
            obs.impaired_inbound_reordered = impaired.inbound_reordered
            obs.impaired_seq_gap_events = adapter_a.seq_gap_events - seq_gap_events_before
            obs.impaired_seq_gap_frames = adapter_a.seq_gap_frames - seq_gap_frames_before
            obs.impaired_reordered_sig_errors = adapter_a.signature_error_count - sig_errors_after_setup
            obs.impaired_follow_fresh = adapter_a.fresh()
    finally:
        impaired.set_impairment(
            inbound_drop_rate=0.0, outbound_drop_rate=0.0, inbound_reorder_rate=0.0
        )
        _align_heartbeat_edge()
        with runner.lock:
            adapter_a.stale_after_s = orig_stale_after_s

    # Short 0.7 s RF burst blackout (< restored stale_after_s=2.0 s) must NOT falsely latch stale kill.
    with runner.lock:
        short_bo_before = impaired.inbound_blackout_dropped
    impaired.start_blackout(LINK_RECOVERY_SHORT_BLACKOUT_S, drop_outbound=False)
    short_ok = True
    short_end = time.monotonic() + LINK_RECOVERY_SHORT_BLACKOUT_S + 0.8
    while time.monotonic() < short_end:
        with runner.lock:
            safe_s = supervisor.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
            if not adapter_a.fresh() or adapter_a.kill_reason() is not None or safe_s.kill_latched:
                short_ok = False
        _drain_messages(master)
        time.sleep(0.1)
    with runner.lock:
        obs.short_blackout_dropped = impaired.inbound_blackout_dropped - short_bo_before
        adapter_a.hover_speed_mps = 3.0
    obs.short_blackout_no_false_stale = short_ok

    # Phase 3: Circle fence breach with FENCE_ACTION=4 (BRAKE) -> non-GUIDED suppression -> signed request_mode(GUIDED) -> clear breach.
    wide_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        )
    )
    _drain_messages(master)
    brake_deadline = time.monotonic() + 25.0
    while time.monotonic() < brake_deadline:
        with runner.lock:
            wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if fs is not None and fs.breach_status != 0:
            obs.brake_breach_status_seen = True
            obs.brake_breach_type = fs.breach_type
        if ap_now is not None and ap_now.custom_mode == brake_mode:
            obs.brake_mode_adapter = True
        if any(is_fence_breach_text(t) for t in ad_texts):
            obs.brake_statustext_adapter = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="brake",
        )
        if (
            obs.brake_breach_status_seen
            and obs.brake_mode_gcs
            and obs.brake_mode_adapter
            and obs.brake_statustext_gcs
            and obs.brake_statustext_adapter
        ):
            break
        time.sleep(TICK_S)

    # Probe opt-in suppress_non_guided while autopilot is in BRAKE (17).
    probe_brake_sup = SafetySupervisor(
        wide_sup.envelope, suppress_non_guided=True, guided_custom_mode=guided_mode
    )
    with runner.lock:
        probe_mark = len(transport.sent_log)
        probe_safe = probe_brake_sup.step_adapter(
            adapter_a, Command(0.2, 0.8, 0.0), now=adapter_a.now()
        )
        probe_frames = runner.id84_since(probe_mark, signing=adapter_signing)
    obs.brake_non_guided_suppressed = (
        probe_safe.clamped
        and probe_safe.command == Command(0.0, 0.0, 0.0)
        and "autopilot_non_guided" in probe_safe.reasons
        and bool(probe_frames)
        and all(runner.all_zero(fields) for _s, _d, fields in probe_frames)
    )

    # Controlled original-mode recovery: BRAKE (17) -> GUIDED (4) via signed adapter.request_mode(4).
    t_rec_cmd = time.monotonic()
    with runner.lock:
        t_rec_cmd_adapter = adapter_a.now()
        adapter_a.request_mode(guided_mode)
    rec_deadline = time.monotonic() + 20.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_mode = adapter_a.last_command_ack(command=MAV_CMD_DO_SET_MODE)
            ap_now = adapter_a.autopilot_state()
            fs = adapter_a.fence_status()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if (
            ack_mode is not None
            and ack_mode.command == MAV_CMD_DO_SET_MODE
            and ack_mode.result == MAV_RESULT_ACCEPTED
            and ack_mode.target_system in (0, 1)
            and ack_mode.target_component in (0, 190)
            and ack_mode.updated_s >= t_rec_cmd_adapter
            and obs.recovery_mode_ack_s is None
        ):
            obs.recovery_mode_ack_accepted = True
            obs.recovery_mode_ack_s = time.monotonic() - t_rec_cmd
        if ap_now is not None and ap_now.custom_mode == guided_mode:
            obs.recovery_guided_adapter = True
        if obs.recovery_guided_adapter:
            with runner.lock:
                wide_sup.step_adapter(adapter_a, Command(0.0, -1.0, 0.0), now=adapter_a.now())
                pose_rec = adapter_a.pose()
                fs = adapter_a.fence_status()
                ad_texts = [entry.text for entry in adapter_a.status_texts()]
            dist_rec = math.hypot(pose_rec.east - home_pose.east, pose_rec.north - home_pose.north)
            if fs is not None and fs.breach_status == 0 and fs.breach_count >= 1 and dist_rec < LINK_RECOVERY_FENCE_RADIUS_M - 1.0:
                obs.recovery_breach_cleared = True
                obs.recovery_final_inside_radius = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="recover",
        )
        if any(is_fence_cleared_text(t) for t in ad_texts):
            obs.recovery_statustext_cleared = True
        if (
            obs.recovery_mode_ack_accepted
            and obs.recovery_guided_gcs
            and obs.recovery_guided_adapter
            and obs.recovery_breach_cleared
            and (
                not active_profile.fence_clear_statustext
                or obs.recovery_statustext_cleared
            )
        ):
            break
        time.sleep(TICK_S)

    # Phase 3b: Live signed MavlinkAdapter.request_land() wire acceptance (COMMAND_LONG NAV_LAND=21
    # -> signed serial1 COMMAND_ACK(21, 0, target=1/190) -> LAND mode 9 -> restore GUIDED before Phase 4).
    _drain_messages(master)
    t_land_cmd = time.monotonic()
    with runner.lock:
        t_land_cmd_adapter = adapter_a.now()
        adapter_a.request_land()
    land_probe_deadline = t_land_cmd + 6.0
    while time.monotonic() < land_probe_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
        if (
            ack_land is not None
            and ack_land.command == MAV_CMD_NAV_LAND
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_land_cmd_adapter
            and obs.signed_land_ack_s is None
        ):
            obs.signed_land_ack_accepted = True
            obs.signed_land_ack_s = time.monotonic() - t_land_cmd
        if ap_now is not None and ap_now.custom_mode == land_mode:
            obs.signed_land_mode_adapter = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="signed_land",
        )
        if (
            obs.signed_land_ack_accepted
            and obs.signed_land_mode_gcs
            and obs.signed_land_mode_adapter
        ):
            break
        time.sleep(0.05)

    # Restore GUIDED and ensure >= 4.5 m altitude before two-tier battery Phase 4.
    with runner.lock:
        adapter_a.request_mode(guided_mode)
    restore_deadline = time.monotonic() + 6.0
    while time.monotonic() < restore_deadline:
        with runner.lock:
            adapter_a.poll()
            ap_now = adapter_a.autopilot_state()
        _drain_messages(master)
        if ap_now is not None and ap_now.custom_mode == guided_mode:
            break
        time.sleep(0.05)
    climb_deadline = time.monotonic() + 4.0
    while time.monotonic() < climb_deadline:
        with runner.lock:
            alt_cur = adapter_a.altitude_m()
            if alt_cur >= 4.7:
                wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
                break
            wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.8), now=adapter_a.now())
        _drain_messages(master)
        time.sleep(TICK_S)

    with runner.lock:
        wide_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
        obs.altitude_before_batt_m = adapter_a.altitude_m()

    # Phase 4: Two-tier battery failsafe: LOW (10.4 V -> RTL 6 + software min_battery_voltage_v gate),
    # then CRITICAL (9.6 V -> LAND 9 -> EXTENDED_SYS_STATE touchdown & persistent auto-disarm).
    _drain_messages(master)
    t_batt_low = time.monotonic()
    low_val = runner.set_param("SIM_BATT_VOLTAGE", LINK_RECOVERY_BATT_LOW_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_low_set = low_val is not None and abs(low_val - LINK_RECOVERY_BATT_LOW_TEST_VOLT) <= 0.05
    report.require("link_recovery_sim_batt_low_required", obs.sim_batt_low_set, str(low_val))

    batt_low_deadline = t_batt_low + 10.0
    while time.monotonic() < batt_low_deadline:
        with runner.lock:
            adapter_a.poll()
            ss = adapter_a.sys_status()
            ap_now = adapter_a.autopilot_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        if ss is not None and ss.voltage_battery_v is not None and ss.voltage_battery_v <= LINK_RECOVERY_BATT_LOW_TEST_VOLT + 0.15:
            obs.adapter_low_voltage_seen = True
            if not obs.software_battery_gate_clamped:
                batt_probe_sup = SafetySupervisor(
                    wide_sup.envelope, min_battery_voltage_v=LINK_RECOVERY_SOFTWARE_MIN_VOLT
                )
                with runner.lock:
                    b_mark = len(transport.sent_log)
                    b_safe = batt_probe_sup.step_adapter(
                        adapter_a, Command(0.2, 0.6, 0.0), now=adapter_a.now()
                    )
                    b_frames = runner.id84_since(b_mark, signing=adapter_signing)
                if (
                    b_safe.clamped
                    and b_safe.command == Command(0.0, 0.0, 0.0)
                    and "battery_low" in b_safe.reasons
                    and bool(b_frames)
                    and all(runner.all_zero(fields) for _s, _d, fields in b_frames)
                ):
                    obs.software_battery_gate_clamped = True
        if ap_now is not None and ap_now.custom_mode == rtl_mode:
            obs.batt_low_rtl_adapter = True
        if any(is_battery_low_text(t) for t in ad_texts):
            obs.batt_low_statustext_seen = True
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="batt_low",
            t0=t_batt_low,
        )
        if (
            obs.adapter_low_voltage_seen
            and obs.software_battery_gate_clamped
            and obs.batt_low_rtl_gcs
            and obs.batt_low_rtl_adapter
            and obs.batt_low_statustext_seen
        ):
            break
        time.sleep(0.05)

    t_batt_crt = time.monotonic()
    crt_val = runner.set_param("SIM_BATT_VOLTAGE", LINK_RECOVERY_BATT_CRT_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_crt_set = crt_val is not None and abs(crt_val - LINK_RECOVERY_BATT_CRT_TEST_VOLT) <= 0.05
    report.require("link_recovery_sim_batt_crt_required", obs.sim_batt_crt_set, str(crt_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    batt_crt_deadline = t_batt_crt + LINK_RECOVERY_DISARM_LIMIT_S + 10.0
    while time.monotonic() < batt_crt_deadline:
        with runner.lock:
            adapter_a.poll()
            alt_now = adapter_a.altitude_m()
            ap_now = adapter_a.autopilot_state()
            ext_now = adapter_a.extended_sys_state()
            ad_texts = [entry.text for entry in adapter_a.status_texts()]
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_battery_critical_text(t) for t in ad_texts):
            obs.batt_crt_statustext_seen = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts):
            obs.ekf_failsafe_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.batt_crt_land_adapter = True
            elif obs.batt_crt_land_adapter:
                adapter_land_exited = True
            if obs.batt_crt_land_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_link_recovery_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            brake_custom_mode=brake_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="batt_crt",
            t0=t_batt_crt,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(0.05)

    # Phase 5: Transport-layer long RF blackout (2.6 s > stale_after_s=2.0 s) without SIGSTOP.
    blackout_sup = SafetySupervisor(wide_sup.envelope)
    _align_heartbeat_edge()
    t_long_bo = time.monotonic()
    impaired.start_blackout(LINK_RECOVERY_LONG_BLACKOUT_S, drop_outbound=False)
    stale_mark: int | None = None
    stale_deadline = t_long_bo + 4.0
    while time.monotonic() < stale_deadline:
        with runner.lock:
            mark = len(transport.sent_log)
            safe_bo = blackout_sup.step_adapter(
                adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now()
            )
            fresh_bo = adapter_a.fresh()
            reason_bo = adapter_a.kill_reason()
            sent_bo = runner.id84_since(mark, signing=adapter_signing)
        if (
            not fresh_bo
            and safe_bo.kill_latched
            and sent_bo
            and all(runner.all_zero(f) for _s, _d, f in sent_bo)
        ):
            obs.long_blackout_stale_s = time.monotonic() - t_long_bo
            obs.long_blackout_fresh_false = True
            obs.long_blackout_kill_reason = reason_bo
            obs.long_blackout_supervisor_reason = (
                safe_bo.reasons[0] if safe_bo.reasons else None
            )
            stale_mark = mark
            break
        time.sleep(TICK_S)

    rec_bo_deadline = t_long_bo + LINK_RECOVERY_LONG_BLACKOUT_S + 6.0
    while time.monotonic() < rec_bo_deadline:
        with runner.lock:
            blackout_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            if adapter_a.fresh() and adapter_a.kill_reason() is None:
                # One extra tick after recovery to prove latched supervisor still emits zero.
                blackout_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
                obs.long_blackout_recovered_fresh = True
                break
        time.sleep(TICK_S)
    with runner.lock:
        stale_frames = [] if stale_mark is None else runner.id84_since(stale_mark, signing=adapter_signing)
        obs.long_blackout_zero_setpoints = bool(stale_frames) and all(
            runner.all_zero(f) for _s, _d, f in stale_frames
        )
        obs.long_blackout_supervisor_stays_latched = blackout_sup.kill_latched
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.signed_frames_verified = adapter_a.frames_signed_verified
        obs.signed_frames_sent = adapter_a.frames_signed_sent
        obs.adapter_framing_errors_delta = (
            adapter_a.framing_error_count - framing_errors_after_setup
        )
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        total_blackout_dropped = impaired.inbound_blackout_dropped
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.batt_crt_land_stays_land = (
        obs.batt_crt_land_gcs and obs.batt_crt_land_stays_land and not obs.batt_crt_land_exited
    )
    obs.batt_crt_land_gcs = obs.batt_crt_land_gcs and obs.batt_crt_land_stays_land
    obs.batt_crt_land_adapter = (
        obs.batt_crt_land_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.recovery_mode_ack_s is not None:
        report.timing("link_recovery_mode_ack_s", obs.recovery_mode_ack_s)
    if obs.signed_land_ack_s is not None:
        report.timing("link_recovery_signed_land_ack_s", obs.signed_land_ack_s)
    if obs.batt_low_response_s is not None:
        report.timing("link_recovery_batt_low_rtl_s", obs.batt_low_response_s)
    if obs.batt_crt_response_s is not None:
        report.timing("link_recovery_batt_crt_land_s", obs.batt_crt_response_s)
    if obs.disarm_time_s is not None:
        report.timing("link_recovery_auto_disarm_s", obs.disarm_time_s)
    if obs.long_blackout_stale_s is not None:
        report.timing("link_recovery_long_blackout_stale_s", obs.long_blackout_stale_s)
    report.metric("link_recovery_impaired_follow_motion_m", round(obs.impaired_follow_motion_m, 3))
    report.metric(
        "link_recovery_impairment_stats",
        {
            "inbound_dropped": obs.impaired_inbound_dropped,
            "outbound_dropped": obs.impaired_outbound_dropped,
            "inbound_reordered": obs.impaired_inbound_reordered,
            "seq_gap_events": obs.impaired_seq_gap_events,
            "seq_gap_frames": obs.impaired_seq_gap_frames,
            "reordered_sig_errors": obs.impaired_reordered_sig_errors,
            "short_blackout_dropped": obs.short_blackout_dropped,
            "total_blackout_dropped": total_blackout_dropped,
        },
    )
    report.metric("link_recovery_frames_verified", obs.signed_frames_verified)
    report.metric("link_recovery_frames_sent", obs.signed_frames_sent)
    report.metric("link_recovery_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("link_recovery_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("link_recovery_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("link_recovery_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("link_recovery_statustexts", obs.statustexts[-30:])
    report.metric("link_recovery_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "link_recovery_response_complete",
        evaluate_link_recovery_observation(
            report,
            obs,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


class ClearObstaclePumper:
    """Short-lived thread streaming clear OBSTACLE_DISTANCE frames during checked arm/takeoff."""

    def __init__(self, adapter: MavlinkAdapter, lock: threading.RLock, interval_s: float = 0.1) -> None:
        self._adapter = adapter
        self._lock = lock
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent = 0
        self.error: str | None = None
        self._clear_bins = (OBSTACLE_DISTANCE_UNKNOWN_CM,) * OBSTACLE_DISTANCE_BINS

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="clear-obstacle-pumper", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    self._adapter.send_obstacle_distance(
                        self._clear_bins,
                        min_distance_cm=20,
                        max_distance_cm=2500,
                        increment_deg=5,
                        increment_f=5.0,
                        angle_offset_deg=0.0,
                        frame=MAV_FRAME_BODY_FRD,
                    )
                self.sent += 1
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                return
            self._stop.wait(self._interval_s)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def _ingest_avoidance_messages(
    obs: AvoidanceObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "rtl":
                if is_fence_cleared_text(text):
                    obs.rtl_statustext_cleared = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if phase == "rtl":
                if obs.last_custom_mode == rtl_custom_mode:
                    obs.rtl_mode_gcs = True
                    obs.rtl_mode_stays_rtl = not obs.rtl_mode_exited
                elif obs.rtl_mode_gcs:
                    obs.rtl_mode_exited = True
                    obs.rtl_mode_stays_rtl = False
                if obs.rtl_mode_gcs and not obs.armed_last:
                    if (
                        not obs.gcs_disarmed
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


def run_avoidance_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Prove HOME_POSITION request, PRX1_TYPE=2 proximity avoidance, downward DISTANCE_SENSOR AGL, and Report-Only fence suppression."""
    obs = AvoidanceObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("avoidance_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    rtl_cm = mapping.get("RTL")
    report.require("avoidance_modes_available", guided_cm is not None and rtl_cm is not None)
    guided_mode = int(guided_cm)
    rtl_mode = int(rtl_cm)
    clear_bins = [OBSTACLE_DISTANCE_UNKNOWN_CM] * OBSTACLE_DISTANCE_BINS

    # Phase 1: Request HOME_POSITION (512 -> 242), DISTANCE_SENSOR (511 -> 132), and EXTENDED_SYS_STATE (511 -> 245).
    with runner.lock:
        t_home_req = adapter_a.now()
        adapter_a.request_message(MSG_HOME_POSITION)
    home_deadline = time.monotonic() + 6.0
    while time.monotonic() < home_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_home = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            hp = adapter_a.home_position()
            hp_fresh = adapter_a.home_position_fresh()
        if (
            ack_home is not None
            and ack_home.command == MAV_CMD_REQUEST_MESSAGE
            and ack_home.result == MAV_RESULT_ACCEPTED
            and ack_home.target_system in (0, 1)
            and ack_home.target_component in (0, 190)
            and ack_home.updated_s >= t_home_req
        ):
            obs.home_ack_accepted = True
        if hp is not None and hp_fresh and hp.updated_s >= t_home_req:
            dist_home = haversine_m(hp.lat_deg, hp.lon_deg, HOME_LAT, HOME_LON)
            obs.home_distance_m = round(dist_home, 3)
            if dist_home <= 2.0:
                obs.home_position_aligned = True
        if obs.home_ack_accepted and obs.home_position_aligned:
            break
        time.sleep(0.05)

    with runner.lock:
        t_ds_req = adapter_a.now()
        adapter_a.request_message_interval(MSG_DISTANCE_SENSOR, DISTANCE_SENSOR_INTERVAL_US)
    ds_ack_deadline = time.monotonic() + 6.0
    while time.monotonic() < ds_ack_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ds = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
        if (
            ack_ds is not None
            and ack_ds.result == MAV_RESULT_ACCEPTED
            and ack_ds.target_system in (0, 1)
            and ack_ds.target_component in (0, 190)
            and ack_ds.updated_s >= t_ds_req
        ):
            obs.distance_interval_ack_accepted = True
            break
        time.sleep(0.05)

    with runner.lock:
        t_ext_req = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_req
        ):
            obs.ext_interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if (
            ss is not None
            and ss_fresh
            and not ss.sensor_healthy(MAV_SYS_STATUS_SENSOR_PROXIMITY)
        ):
            obs.initial_proximity_unhealthy = True
        if obs.ext_interval_ack_accepted and obs.ground_landed_state_ok and obs.initial_proximity_unhealthy:
            break
        time.sleep(0.05)

    # Phase 2: Negative checked arming without proximity data -> stream OBSTACLE_DISTANCE -> positive checked arming & takeoff.
    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    _drain_messages(master)
    neg_obs = FailsafeObservation(marker="proximity")
    neg_res, neg_armed = runner.arm_checked(obs=neg_obs, phase="negative")
    obs.negative_arm_result = neg_res
    obs.negative_armed = neg_armed
    with runner.lock:
        adapter_a.poll()
        ad_neg_texts = [entry.text for entry in adapter_a.status_texts()]
    obs.negative_arm_prearm_text = any(
        is_proximity_prearm_text(t) for t in (*neg_obs.statustexts, *ad_neg_texts)
    )
    report.metric("avoidance_negative_arm_result", neg_res)
    report.metric("avoidance_negative_arm_texts", neg_obs.statustexts[:10])

    # Stream clear OBSTACLE_DISTANCE until proximity sensor reports healthy in SYS_STATUS, then arm and take off.
    pumper = ClearObstaclePumper(adapter_a, runner.lock, interval_s=0.1)
    pumper.start()
    try:
        prx_deadline = time.monotonic() + 6.0
        while time.monotonic() < prx_deadline:
            with runner.lock:
                adapter_a.poll()
                ss = adapter_a.sys_status()
                ss_fresh = adapter_a.sys_status_fresh()
            if (
                ss is not None
                and ss_fresh
                and ss.sensor_healthy(MAV_SYS_STATUS_SENSOR_PROXIMITY)
            ):
                obs.proximity_healthy_after_stream = True
                break
            time.sleep(0.05)

        pos_obs = FailsafeObservation(marker="avoidance")
        arm_res, arm_armed = runner.arm_checked(obs=pos_obs, phase="clear")
        rc.neutral = False
        obs.valid_arm_result = arm_res
        obs.valid_armed = arm_armed
        report.metric("avoidance_valid_arm_result", arm_res)
        report.require("avoidance_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
        runner.takeoff()
    finally:
        rc.neutral = False
        pumper.stop()
    report.check("avoidance_pumper_error_none", pumper.error is None, pumper.error)

    # Confirm IN_AIR and downward DISTANCE_SENSOR alignment at ~5 m hover.
    hover_deadline = time.monotonic() + 6.0
    while time.monotonic() < hover_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            rng_m = adapter_a.downward_range_m()
            alt_m = adapter_a.altitude_m()
            att = adapter_a.attitude()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.hover_rangefinder_m = round(rng_m, 3)
            if abs(rng_m - alt_m) <= 0.6 and 4.0 <= rng_m <= 6.0:
                obs.hover_rangefinder_aligned = True
        if obs.in_air_landed_state_ok and obs.hover_rangefinder_aligned and obs.attitude_state_seen:
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.climb_speed_mps = 1.2
        adapter_a.hover_speed_mps = 2.0

    # Phase 3: Live 3D vertical climb/descent tracked by real downward DISTANCE_SENSOR + min_ground_clearance_m floor probe.
    wide_env = SafetyEnvelope(
        max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
        min_altitude_m=1.5,
        max_altitude_m=ALT_FENCE_SUPERVISOR_ALT_M,
        home_en=(home_pose.east, home_pose.north),
    )
    vert_sup = SafetySupervisor(
        wide_env,
        min_ground_clearance_m=2.0,
        max_tilt_deg=AVOIDANCE_MAX_TILT_DEG,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )

    climb_deadline = time.monotonic() + 8.0
    while time.monotonic() < climb_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            safe_v = vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, 1.0), now=adapter_a.now())
            rng_m = adapter_a.downward_range_m()
            att = adapter_a.attitude()
        if safe_v.clamped or safe_v.kill_latched:
            obs.vertical_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.peak_rangefinder_m = max(obs.peak_rangefinder_m, rng_m)
            if rng_m >= AVOIDANCE_CLIMB_TARGET_AGL_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    descent_deadline = time.monotonic() + 8.0
    while time.monotonic() < descent_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            safe_v = vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, -1.0), now=adapter_a.now())
            rng_m = adapter_a.downward_range_m()
            att = adapter_a.attitude()
        if safe_v.clamped or safe_v.kill_latched:
            obs.vertical_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if rng_m is not None:
            obs.post_descent_rangefinder_m = round(rng_m, 3)
            if rng_m <= AVOIDANCE_DESCENT_TARGET_AGL_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    # Settle vertical motion briefly and run live temporary min_ground_clearance_m floor clamp probe.
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        vert_sup.step_adapter(adapter_a, Command(0.0, 0.0, 0.0), now=adapter_a.now())
        cur_agl = adapter_a.downward_range_m()
        if cur_agl is not None:
            floor_probe = SafetySupervisor(wide_env, min_ground_clearance_m=cur_agl + 1.0)
            mark_dn = len(transport.sent_log)
            s_dn = floor_probe.step_adapter(adapter_a, Command(0.0, 0.0, -0.5), now=adapter_a.now())
            dn_frames = runner.id84_since(mark_dn)
            mark_up = len(transport.sent_log)
            s_up = floor_probe.step_adapter(adapter_a, Command(0.0, 0.0, 0.5), now=adapter_a.now())
            up_frames = runner.id84_since(mark_up)
            if (
                s_dn.clamped
                and s_dn.command.climb == 0.0
                and "ground_clearance_floor" in s_dn.reasons
                and dn_frames
                and all(f["vz"] == 0.0 for _s, _d, f in dn_frames)
            ):
                obs.ground_clearance_clamp_blocked_down = True
            if (
                not s_up.clamped
                and s_up.command.climb == 0.5
                and up_frames
                and all(f["vz"] < 0.0 for _s, _d, f in up_frames)
            ):
                obs.ground_clearance_clamp_allowed_up = True

    # Phase 4: Autopilot-enforced MAVLink proximity avoidance against a virtual wall at 10 m along heading.
    wh = math.radians(home_pose.heading_deg)
    hx = math.sin(wh)
    hy = math.cos(wh)
    wide_sup = SafetySupervisor(wide_env)
    with runner.lock:
        obs_before = transport.outbound_msg_counts.get(MSG_OBSTACLE_DISTANCE, 0)
    wall_start = time.monotonic()
    wall_deadline = wall_start + 11.0
    last_along = 0.0
    last_perp = AVOIDANCE_WALL_ALONG_M
    while time.monotonic() < wall_deadline:
        with runner.lock:
            pose = adapter_a.pose()
            wall_bins, perp_dist = virtual_wall_obstacle_bins(
                pose,
                home_pose.east,
                home_pose.north,
                home_pose.heading_deg,
                AVOIDANCE_WALL_ALONG_M,
            )
            adapter_a.send_obstacle_distance(wall_bins)
            safe_w = wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            pose_after = adapter_a.pose()
            att = adapter_a.attitude()
        if safe_w.clamped or safe_w.kill_latched:
            obs.wall_supervisor_no_clamp_or_kill = False
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        last_along = (pose_after.east - home_pose.east) * hx + (pose_after.north - home_pose.north) * hy
        last_perp = AVOIDANCE_WALL_ALONG_M - last_along
        obs.max_along_with_wall_m = max(obs.max_along_with_wall_m, last_along)
        _drain_messages(master)
        time.sleep(0.1)
    obs.final_along_with_wall_m = last_along
    with runner.lock:
        obs.outbound_obstacle_frames = (
            transport.outbound_msg_counts.get(MSG_OBSTACLE_DISTANCE, 0) - obs_before
        )

    # Software min_obstacle_distance_m probe against live perpendicular distance to the virtual wall.
    live_obs_dist = max(0.5, last_perp)
    obs_probe = SafetySupervisor(wide_env, min_obstacle_distance_m=live_obs_dist + 1.0)
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        mark_obs = len(transport.sent_log)
        s_fwd = obs_probe.step_adapter(
            adapter_a,
            Command(0.2, 0.8, 0.0),
            now=adapter_a.now(),
            forward_obstacle_m=live_obs_dist,
        )
        fwd_frames = runner.id84_since(mark_obs)
        mark_back = len(transport.sent_log)
        s_back = obs_probe.step_adapter(
            adapter_a,
            Command(0.2, -0.5, 0.0),
            now=adapter_a.now(),
            forward_obstacle_m=live_obs_dist,
        )
        back_frames = runner.id84_since(mark_back)
    if (
        s_fwd.clamped
        and s_fwd.command.forward == 0.0
        and abs(s_fwd.command.yaw - 0.2) <= 1e-6
        and "obstacle_proximity" in s_fwd.reasons
        and bool(fwd_frames)
        and all(
            f["vx"] == 0.0
            and abs(f["yaw_rate"] - math.radians(0.2 * adapter_a.yaw_rate_dps)) <= 1e-4
            for _s, _d, f in fwd_frames
        )
    ):
        obs.software_obstacle_clamp_blocked_fwd = True
    if (
        not s_back.clamped
        and abs(s_back.command.forward - (-0.5)) <= 1e-6
        and bool(back_frames)
        and all(f["vx"] < 0.0 for _s, _d, f in back_frames)
    ):
        obs.software_obstacle_clamp_allowed_back = True

    # Phase 5: Clear wall, fly across 15 m Report-Only circle fence (FENCE_ACTION=0), prove live SafetySupervisor(suppress_on_fence_breach=True), then RTL & auto-disarm.
    with runner.lock:
        adapter_a.hover_speed_mps = 3.0
    breach_deadline = time.monotonic() + 20.0
    report_only_left_guided = False
    while time.monotonic() < breach_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            wide_sup.step_adapter(adapter_a, Command(0.0, 1.0, 0.0), now=adapter_a.now())
            pose = adapter_a.pose()
            fs = adapter_a.fence_status()
            ap_now = adapter_a.autopilot_state()
        rad_now = math.hypot(pose.east - home_pose.east, pose.north - home_pose.north)
        obs.report_only_max_radius_m = max(obs.report_only_max_radius_m, rad_now)
        if ap_now is not None and ap_now.custom_mode != guided_mode:
            report_only_left_guided = True
        if fs is not None and fs.breach_status != 0:
            obs.report_only_breach_seen = True
            obs.report_only_breach_type = fs.breach_type
            obs.report_only_breach_mitigation = fs.breach_mitigation
            obs.report_only_breach_count = max(obs.report_only_breach_count, fs.breach_count)
            if ap_now is not None and ap_now.custom_mode == guided_mode and not report_only_left_guided:
                obs.report_only_stayed_guided = True
            else:
                obs.report_only_stayed_guided = False
            if obs.report_only_stayed_guided and obs.report_only_max_radius_m >= AVOIDANCE_FENCE_RADIUS_M:
                break
        _drain_messages(master)
        time.sleep(0.1)

    # Step live SafetySupervisor(suppress_on_fence_breach=True) while breached in GUIDED!
    fence_gate_sup = SafetySupervisor(
        wide_env,
        suppress_on_fence_breach=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    with runner.lock:
        adapter_a.send_obstacle_distance(clear_bins)
        mark_fg = len(transport.sent_log)
        s_fg = fence_gate_sup.step_adapter(adapter_a, Command(0.2, 0.6, 0.1), now=adapter_a.now())
        fg_frames = runner.id84_since(mark_fg)
        ap_fg = adapter_a.autopilot_state()
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
    if ap_fg is None or ap_fg.custom_mode != guided_mode:
        report_only_left_guided = True
        obs.report_only_stayed_guided = False
    if (
        s_fg.clamped
        and s_fg.command == Command(0.0, 0.0, 0.0)
        and "autopilot_fence_breach" in s_fg.reasons
        and bool(fg_frames)
        and all(runner.all_zero(f) for _s, _d, f in fg_frames)
    ):
        obs.software_fence_breach_suppressed = True

    # Request RTL via bridge, observe breach clear, descent, touchdown, and persistent auto-disarm.
    with runner.lock:
        t_rtl_cmd = adapter_a.now()
        t_rtl_wall = time.monotonic()
        adapter_a.request_return_to_launch()
    disarm_seen_t: float | None = None
    adapter_rtl_exited = False
    adapter_rearmed = False
    rtl_deadline = t_rtl_wall + AVOIDANCE_DISARM_LIMIT_S + 10.0
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.send_obstacle_distance(clear_bins)
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap_now = adapter_a.autopilot_state()
            fs_now = adapter_a.fence_status()
            pose_now = adapter_a.pose()
            ext_now = adapter_a.extended_sys_state()
            alt_now = adapter_a.altitude_m()
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_rtl_cmd
            ]
        if (
            not obs.rtl_ack_accepted
            and ack_rtl is not None
            and ack_rtl.result == MAV_RESULT_ACCEPTED
            and ack_rtl.target_system in (0, 1)
            and ack_rtl.target_component in (0, 190)
            and ack_rtl.updated_s >= t_rtl_cmd
        ):
            obs.rtl_ack_accepted = True
            obs.rtl_ack_s = time.monotonic() - t_rtl_wall
        if (
            fs_now is not None
            and fs_now.updated_s >= t_rtl_cmd
            and fs_now.breach_status == 0
            and fs_now.breach_count >= 1
            and obs.report_only_breach_seen
            and pose_now is not None
            and math.hypot(pose_now.east - home_pose.east, pose_now.north - home_pose.north)
            < AVOIDANCE_FENCE_RADIUS_M
        ):
            obs.rtl_breach_cleared = True
        if any(is_fence_cleared_text(t) for t in ad_texts):
            obs.rtl_statustext_cleared = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
        obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if ap_now is not None:
            if ap_now.custom_mode == rtl_mode:
                obs.rtl_mode_adapter = True
            elif obs.rtl_mode_adapter:
                adapter_rtl_exited = True
            if obs.rtl_mode_adapter and not ap_now.armed and ap_now.custom_mode == rtl_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_avoidance_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            phase="rtl",
            t0=t_rtl_wall,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(0.1)

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.rtl_mode_stays_rtl = (
        obs.rtl_mode_gcs and obs.rtl_mode_stays_rtl and not obs.rtl_mode_exited
    )
    obs.rtl_mode_adapter = (
        obs.rtl_mode_adapter
        and not adapter_rtl_exited
        and ap_final is not None
        and ap_final.custom_mode == rtl_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == rtl_mode
    )

    if obs.rtl_ack_s is not None:
        report.timing("avoidance_rtl_ack_s", obs.rtl_ack_s)
    if obs.disarm_time_s is not None:
        report.timing("avoidance_auto_disarm_s", obs.disarm_time_s)
    report.metric("avoidance_home_distance_m", obs.home_distance_m)
    report.metric("avoidance_hover_rangefinder_m", obs.hover_rangefinder_m)
    report.metric("avoidance_peak_rangefinder_m", round(obs.peak_rangefinder_m, 3))
    report.metric("avoidance_post_descent_rangefinder_m", obs.post_descent_rangefinder_m)
    report.metric("avoidance_max_tilt_deg", round(obs.max_tilt_observed_deg, 2))
    report.metric("avoidance_outbound_obstacle_frames", obs.outbound_obstacle_frames)
    report.metric("avoidance_max_along_with_wall_m", round(obs.max_along_with_wall_m, 3))
    report.metric("avoidance_final_along_with_wall_m", round(obs.final_along_with_wall_m, 3))
    report.metric("avoidance_report_only_max_radius_m", round(obs.report_only_max_radius_m, 3))
    report.metric("avoidance_min_altitude_m", round(obs.min_altitude_m, 3))
    report.metric("avoidance_final_altitude_m", round(obs.final_altitude_m, 3))
    report.metric("avoidance_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("avoidance_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("avoidance_statustexts", obs.statustexts[-30:])
    report.metric("avoidance_adapter_statustexts", obs.adapter_statustexts[-30:])
    active_profile = resolve_profile(report.profile)
    report.require(
        "avoidance_response_complete",
        evaluate_avoidance_observation(
            report,
            obs,
            fence_clear_statustext=active_profile.fence_clear_statustext,
        ),
    )


def _ingest_gps_land_esc_messages(
    obs: GpsLandEscalationObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
    t0: float | None = None,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if is_ekf_failsafe_text(text):
                obs.ekf_failsafe_seen = True
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            obs.armed_last = bool(msg.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.last_custom_mode = int(msg.custom_mode)
            if obs.last_custom_mode == land_custom_mode:
                if not obs.land_mode_gcs and t0 is not None:
                    obs.land_mode_response_s = time.monotonic() - t0
                obs.land_mode_gcs = True
                obs.land_mode_stays_land = not obs.land_mode_exited
            elif obs.land_mode_gcs:
                obs.land_mode_exited = True
                obs.land_mode_stays_land = False
            if obs.land_mode_gcs and not obs.armed_last:
                if (
                    not obs.gcs_disarmed
                    and not obs.gcs_rearmed_after_disarm
                    and t0 is not None
                ):
                    obs.disarm_time_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_gps_land_escalation_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove disarmed key rotation, camera/weather/bystander follow, active GPS-loss LAND escalation & RC-kill priority."""
    obs = GpsLandEscalationObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("gps_land_esc_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    land_cm = mapping.get("LAND")
    report.require("gps_land_esc_modes_available", guided_cm is not None and land_cm is not None)
    guided_mode = int(guided_cm)
    land_mode = int(land_cm)

    # Phase 1: Provision key_a, verify stream, then rotate disarmed to key_b and revoke key_a.
    sig_a = MavlinkSigning(
        GPS_LAND_ESC_KEY_A,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    master_send_lock = threading.RLock()
    orig_master_send = master.mav.send

    def _locked_master_send(*args, **kwargs):
        with master_send_lock:
            return orig_master_send(*args, **kwargs)

    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            adapter_a.setup_signing(sig_a, send_setup=True)
            transport.set_signing(sig_a.derive_link(SYNTHETIC_ALTITUDE_COMPID))
        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                GPS_LAND_ESC_KEY_A,
                sign_outgoing=True,
                initial_timestamp=sig_a.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    ka_deadline = time.monotonic() + 6.0
    while time.monotonic() < ka_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.key_a_verified_frames = adapter_a.frames_signed_verified
        if obs.key_a_verified_frames >= 5:
            break
        time.sleep(0.05)
    report.require("gps_land_esc_key_a_ready", obs.key_a_verified_frames >= 5, obs.key_a_verified_frames)

    # Rotate disarmed from key_a -> key_b (SETUP_SIGNING(key_b) is signed under prior key_a).
    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    rot_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            verified_before_rot = adapter_a.frames_signed_verified
            setup_count_before = transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0)
            sig_b = MavlinkSigning(
                GPS_LAND_ESC_KEY_B,
                link_id=SIGNED_RTL_LINK_ID,
                initial_timestamp=sig_a.timestamp + 100,
                allow_unsigned=False,
                sign_outgoing=True,
            )
            adapter_a.setup_signing(sig_b, send_setup=True)
            obs.key_b_rotation_sent = (
                transport.outbound_msg_counts.get(MSG_SETUP_SIGNING, 0) > setup_count_before
            )
            transport.set_signing(sig_b.derive_link(SYNTHETIC_ALTITUDE_COMPID))
        with master_send_lock:
            master.setup_signing(
                GPS_LAND_ESC_KEY_B,
                sign_outgoing=True,
                initial_timestamp=sig_b.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        rot_ok = True
    finally:
        if rot_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    kb_deadline = time.monotonic() + 8.0
    while time.monotonic() < kb_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.key_b_verified_frames = adapter_a.frames_signed_verified - verified_before_rot
            ready_b = obs.key_b_verified_frames >= 10 and adapter_a.fresh()
        if ready_b:
            break
        time.sleep(0.05)
    report.require("gps_land_esc_key_b_ready", obs.key_b_verified_frames >= 10, obs.key_b_verified_frames)

    with runner.lock:
        sig_errors_after_rot = adapter_a.signature_error_count
    obs.signature_errors_transition = sig_errors_after_rot

    # Negative Proof 1: Retired key_a inbound frame rejected by both transport and adapter without moving pose.
    retired_signer_in = sig_a.derive_link(1, initial_timestamp=sig_b.timestamp + 100)
    retired_pos_pkt = encode_local_position_ned(
        seq=240,
        time_boot_ms=999999,
        x=99.0,
        y=99.0,
        z=-5.0,
        vx=0.0,
        vy=0.0,
        vz=0.0,
        sysid=1,
        compid=1,
        signing=retired_signer_in,
    )
    with runner.lock:
        sig_before = adapter_a.signature_error_count
        transport_sig_before = transport.signature_failures
        transport.inject(retired_pos_pkt)
        adapter_a.poll()
        sig_after = adapter_a.signature_error_count
        transport_sig_after = transport.signature_failures
        pose_after_ret = adapter_a.pose()
    obs.retired_key_a_inbound_rejected = (
        sig_after == sig_before + 1 and transport_sig_after == transport_sig_before + 1
    )
    obs.retired_key_a_pose_unchanged = (
        abs(pose_after_ret.north - 99.0) > 10.0 and abs(pose_after_ret.east - 99.0) > 10.0
    )

    # Negative Proof 2: Retired key_a COMMAND_LONG(REQUEST_MESSAGE, HOME_POSITION) rejected by Copter.
    retired_signer_out = sig_a.derive_link(SIGNED_RTL_LINK_ID, initial_timestamp=sig_b.timestamp + 200)
    with runner.lock:
        t_ret_cmd = adapter_a.now()
        retired_req_pkt = encode_command_long(
            seq=241,
            command=MAV_CMD_REQUEST_MESSAGE,
            target_system=1,
            target_component=1,
            param1=float(MSG_HOME_POSITION),
            sysid=1,
            compid=190,
            signing=retired_signer_out,
        )
        transport.inner.send(retired_req_pkt)
    ret_cmd_deadline = time.monotonic() + 1.5
    no_ret_ack = True
    while time.monotonic() < ret_cmd_deadline:
        with runner.lock:
            adapter_a.poll()
            ret_ack = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            if ret_ack is not None and ret_ack.updated_s >= t_ret_cmd:
                no_ret_ack = False
        _drain_messages(master)
        time.sleep(0.05)
    obs.retired_key_a_cmd_rejected_by_autopilot = no_ret_ack

    # Positive Proof: Active key_b request_message(HOME_POSITION) returns signed ACK + signed HOME_POSITION.
    with runner.lock:
        t_home_cmd = adapter_a.now()
        adapter_a.request_message(MSG_HOME_POSITION)
    home_deadline = time.monotonic() + 6.0
    while time.monotonic() < home_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_h = adapter_a.last_command_ack(command=MAV_CMD_REQUEST_MESSAGE)
            hp = adapter_a.home_position()
            hp_fresh = adapter_a.home_position_fresh()
        if (
            ack_h is not None
            and ack_h.result == MAV_RESULT_ACCEPTED
            and ack_h.target_system in (0, 1)
            and ack_h.target_component in (0, 190)
            and ack_h.updated_s >= t_home_cmd
        ):
            obs.signed_home_ack_accepted = True
        if hp is not None and hp_fresh and hp.updated_s >= t_home_cmd:
            dist_h = haversine_m(hp.lat_deg, hp.lon_deg, HOME_LAT, HOME_LON)
            obs.signed_home_distance_m = round(dist_h, 3)
            if dist_h <= 2.0:
                obs.signed_home_position_aligned = True
        if obs.signed_home_ack_accepted and obs.signed_home_position_aligned:
            break
        time.sleep(0.05)

    # Request signed EXTENDED_SYS_STATE, arm with checks, and take off.
    with runner.lock:
        t_ext_cmd = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_cmd
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="gps_land_esc")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("gps_land_esc_valid_arm_result", arm_res)
    report.require("gps_land_esc_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
    runner.takeoff()

    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
            att = adapter_a.attitude()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if att is not None:
            obs.attitude_state_seen = True
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen and obs.attitude_state_seen:
            break
        time.sleep(0.05)

    # Phase 2: Camera-in-the-loop + WeatherReport attention + bystander outlier rejection live signed follow.
    with runner.lock:
        home_pose = adapter_a.pose()
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))
    council = Council(speed_scale_mps=adapter_a.hover_speed_mps, follow_filtered=True)
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        max_tilt_deg=GPS_LAND_ESC_MAX_TILT_DEG,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    clear_cond = Conditions(weather=WeatherReport(precipitation_mm=0.0, wind_mps=2.0, fog=False))
    rain_wind_cond = Conditions(weather=WeatherReport(precipitation_mm=2.5, wind_mps=9.5, fog=False))

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 14.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.4 * elapsed
        rider_lat, rider_lon = en_to_latlon(
            HOME_LAT, HOME_LON, rider_dist * hx, rider_dist * hy
        )
        with runner.lock:
            now = adapter_a.now()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            pose = adapter_a.pose()
            att = adapter_a.attitude()
            if dp is None:
                obs.follow_no_clamp_or_kill = False
                break
            est_phone = companion_estimate(CompanionFix(rider_lat, rider_lon, 1.0, now), dp, now=now)
            est_tag = companion_estimate(CompanionFix(rider_lat, rider_lon, 1.0, now), dp, now=now)
            assert est_phone is not None and est_tag is not None
            cam_det = estimate_to_detection(est_phone, council.hfov_rad, council.vfov_rad)
            est_cam = camera_estimate(cam_det, council.hfov_rad, council.vfov_rad)
            result = council.tick(
                [
                    Reading("camera", est_cam, age_s=0.0),
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                clear_cond,
                now=now,
                pose=pose,
            )
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            kill_now = adapter_a.kill_reason()
        if att is not None:
            obs.max_tilt_observed_deg = max(obs.max_tilt_observed_deg, att.total_tilt_deg)
        obs.clear_camera_weight = result.weights.get("camera")
        if (
            result.fusion is not None
            and len(result.fusion.status) == 3
            and result.fusion.status[0] == "kept"
            and result.mode is Mode.TRACKING
        ):
            obs.clear_camera_kept = True
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped or safe.kill_latched or kill_now is not None:
            obs.follow_no_clamp_or_kill = False
        _ingest_gps_land_esc_messages(
            obs, _drain_messages(master), target_system=master.target_system, land_custom_mode=land_mode
        )
        if obs.clear_camera_kept and obs.follow_motion_m >= GPS_LAND_ESC_MIN_MOTION_M:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    # Phase 2b: Rain+wind WeatherReport + bystander false-positive camera outlier rejected by Council!
    for _ in range(2):
        with runner.lock:
            now = adapter_a.now()
            dp = adapter_a.drone_pose(now=now, require_gps_3d_fix=True)
            pose = adapter_a.pose()
            if dp is not None:
                rider_lat, rider_lon = en_to_latlon(HOME_LAT, HOME_LON, 15.0 * hx, 15.0 * hy)
                est_phone = companion_estimate(CompanionFix(rider_lat, rider_lon, 0.8, now), dp, now=now)
                est_tag = companion_estimate(CompanionFix(rider_lat, rider_lon, 0.8, now), dp, now=now)
                assert est_phone is not None and est_tag is not None
                # Bystander box far to the left (~36 deg off-axis) and wrong range -> outlier gate rejects camera!
                bystander_est = camera_estimate(
                    Detection(cx=0.10, cy=0.50, height=0.12), council.hfov_rad, council.vfov_rad
                )
                b_res = council.tick(
                    [
                        Reading("camera", bystander_est, age_s=0.0),
                        Reading("phone_gnss", est_phone, age_s=0.0),
                        Reading("tag_gnss", est_tag, age_s=0.0),
                    ],
                    rain_wind_cond,
                    now=now,
                    pose=pose,
                )
                obs.rain_wind_camera_weight = b_res.weights.get("camera")
                if b_res.fusion is not None and len(b_res.fusion.status) == 3:
                    if b_res.fusion.status[0] == "rejected":
                        obs.bystander_camera_rejected = True
                    if b_res.fusion.status[1] == "kept" and b_res.fusion.status[2] == "kept":
                        obs.bystander_gnss_kept = True
                safe_b = supervisor.step_adapter(
                    adapter_a,
                    b_res.command,
                    now=now,
                    mode=b_res.mode,
                    request_return_home=b_res.request_return_home,
                )
                if safe_b.clamped or safe_b.kill_latched:
                    obs.follow_no_clamp_or_kill = False
        _drain_messages(master)
        time.sleep(TICK_S)

    # Phase 3: SIM_GPS_DISABLE=1 -> active SafetySupervisor(escalate_on_gps_loss=True) sends single-shot signed LAND ahead of EKF!
    with runner.lock:
        gp_pre = adapter_a.global_position()
        obs.altitude_before_loss_m = (
            gp_pre.relative_alt_m if gp_pre is not None else adapter_a.altitude_m()
        )
        cmd_long_mark_log = len(transport.sent_log)
        t_loss_adapter = adapter_a.now()
    t_loss = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("gps_land_esc_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    loss_deadline = t_loss + GPS_LAND_ESC_DISARM_LIMIT_S + 10.0
    post_loss_mark: int | None = None
    while time.monotonic() < loss_deadline:
        with runner.lock:
            now = adapter_a.now()
            # Once GPS loss latches LAND, also feed Mode.RETURN_HOME_REQUESTED to prove RTL never overrides LAND!
            step_mode = Mode.RETURN_HOME_REQUESTED if supervisor.land_requested else Mode.TRACKING
            mark_step = len(transport.sent_log)
            safe_l = supervisor.step_adapter(
                adapter_a, Command(0.0, 0.6, 0.0), now=now, mode=step_mode
            )
            gps_now = adapter_a.gps_raw()
            step_id84 = runner.id84_since(mark_step, signing=sig_b)
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_loss_adapter
            ]
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix and obs.gps_loss_detected_s is None:
            obs.gps_loss_detected_s = time.monotonic() - t_loss
            obs.gps_fix_type_after_loss = gps_now.fix_type
            post_loss_mark = mark_step
        if supervisor.land_requested:
            obs.supervisor_land_latched = True
        if "gps_loss_land_requested" in safe_l.reasons:
            obs.supervisor_land_reason_seen = True
        if (
            "autopilot_non_guided" in safe_l.reasons
            and safe_l.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.non_guided_suppressed = True
        if (
            not obs.signed_land_ack_accepted
            and ack_land is not None
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_loss_adapter
        ):
            obs.signed_land_ack_accepted = True
            obs.signed_land_ack_s = time.monotonic() - t_loss
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any(is_ekf_failsafe_text(t) for t in ad_texts):
            obs.ekf_failsafe_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_gps_land_esc_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_loss,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    # Count signed COMMAND_LONG frames emitted since GPS loss began (must be exactly 1 LAND, 0 RTL).
    land_cmds = 0
    rtl_cmds = 0
    with runner.lock:
        sent_since_loss = list(transport.sent_log)[cmd_long_mark_log:]
        post_loss_frames = (
            [] if post_loss_mark is None else runner.id84_since(post_loss_mark, signing=sig_b)
        )
    for _ts, dgram in sent_since_loss:
        try:
            fr = decode_frame(dgram, signing=sig_b.derive_link(sig_b.link_id, initial_timestamp=0), commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed:
            if int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
                land_cmds += 1
            elif int(fr.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH:
                rtl_cmds += 1
    obs.signed_land_command_count = land_cmds
    obs.rtl_command_not_sent = rtl_cmds == 0
    obs.post_loss_nonzero_setpoints = sum(
        1 for _s, _d, f in post_loss_frames if not runner.all_zero(f)
    )

    # Phase 4: Live Manual RC Kill Priority Over Active LAND Escalation!
    fresh_gps_sup = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
    )
    with runner.lock:
        cmd_long_before_rc = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
    rc.kill = True
    try:
        rc_latch_deadline = time.monotonic() + 3.0
        while time.monotonic() < rc_latch_deadline:
            with runner.lock:
                adapter_a.poll()
                channels = transport.last_rc_channels
                if channels is not None and channels[5] >= 1700:
                    obs.rc_kill_reported = True
                if (
                    obs.rc_kill_reported
                    and adapter_a.manual_kill_latched()
                    and adapter_a.kill_reason() == "rc"
                ):
                    break
            time.sleep(0.05)
        with runner.lock:
            mark_rc = len(transport.sent_log)
            safe_rc = supervisor.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            fresh_rc = fresh_gps_sup.step_adapter(adapter_a, Command(0.0, 0.5, 0.0), now=adapter_a.now())
            rc_frames = runner.id84_since(mark_rc, signing=sig_b)
            cmd_long_after_rc = transport.outbound_msg_counts.get(MSG_COMMAND_LONG, 0)
    finally:
        rc.kill = False
    obs.rc_kill_outranked_land_escalation = (
        supervisor.land_requested
        and safe_rc.kill_latched
        and safe_rc.reasons == ("manual_kill_latched",)
        and safe_rc.command == Command(0.0, 0.0, 0.0)
        and not fresh_gps_sup.land_requested
        and fresh_rc.kill_latched
        and fresh_rc.reasons == ("manual_kill_latched",)
        and fresh_rc.command == Command(0.0, 0.0, 0.0)
        and len(rc_frames) >= 2
        and all(runner.all_zero(f) for _s, _d, f in rc_frames)
    )
    obs.rc_kill_no_extra_command_long = cmd_long_after_rc == cmd_long_before_rc

    with runner.lock:
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.signed_frames_verified_final = adapter_a.frames_signed_verified
        obs.signed_frames_sent_final = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_after_rot
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_gcs and obs.land_mode_stays_land and not obs.land_mode_exited
    )
    obs.land_mode_gcs = obs.land_mode_gcs and obs.land_mode_stays_land
    obs.land_mode_adapter = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.gps_loss_detected_s is not None:
        report.timing("gps_land_esc_gps_loss_s", obs.gps_loss_detected_s)
    if obs.signed_land_ack_s is not None:
        report.timing("gps_land_esc_land_ack_s", obs.signed_land_ack_s)
    if obs.land_mode_response_s is not None:
        report.timing("gps_land_esc_land_mode_s", obs.land_mode_response_s)
    if obs.disarm_time_s is not None:
        report.timing("gps_land_esc_auto_disarm_s", obs.disarm_time_s)
    report.metric("gps_land_esc_key_a_verified", obs.key_a_verified_frames)
    report.metric("gps_land_esc_key_b_verified", obs.key_b_verified_frames)
    report.metric("gps_land_esc_signed_home_distance_m", obs.signed_home_distance_m)
    report.metric("gps_land_esc_clear_camera_weight", obs.clear_camera_weight)
    report.metric("gps_land_esc_rain_wind_camera_weight", obs.rain_wind_camera_weight)
    report.metric("gps_land_esc_follow_motion_m", round(obs.follow_motion_m, 3))
    report.metric("gps_land_esc_max_tilt_deg", round(obs.max_tilt_observed_deg, 2))
    report.metric("gps_land_esc_signed_land_cmds", obs.signed_land_command_count)
    report.metric("gps_land_esc_post_loss_nonzero", obs.post_loss_nonzero_setpoints)
    report.metric("gps_land_esc_min_global_rel_alt_m", round(obs.min_global_rel_alt_m, 3))
    report.metric("gps_land_esc_final_global_rel_alt_m", round(obs.final_global_rel_alt_m, 3))
    report.metric("gps_land_esc_sig_errors_transition", obs.signature_errors_transition)
    report.metric("gps_land_esc_sig_errors_delta", obs.signature_errors_delta)
    report.metric("gps_land_esc_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("gps_land_esc_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("gps_land_esc_statustexts", obs.statustexts[-30:])
    report.metric("gps_land_esc_adapter_statustexts", obs.adapter_statustexts[-30:])
    report.require(
        "gps_land_esc_response_complete", evaluate_gps_land_escalation_observation(report, obs)
    )


def _ingest_impaired_escalation_messages(
    obs: ImpairedEscalationObservation,
    messages: list[object],
    *,
    target_system: int,
    guided_custom_mode: int,
    rtl_custom_mode: int,
    land_custom_mode: int,
    phase: str,
    t0: float | None = None,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            fields = fence_status_fields(msg)
            if fields["breach_status"] != 0 or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if phase == "land":
                if "sim hit ground" in text.lower():
                    obs.sim_hit_ground_seen = True
                if is_disarming_text(text):
                    obs.disarm_statustext_gcs = True
                if is_ekf_failsafe_text(text):
                    obs.ekf_failsafe_seen = True
        elif kind == "HEARTBEAT":
            cm = int(msg.custom_mode)
            obs.last_custom_mode = cm
            obs.armed_last = bool(int(msg.base_mode) & MAV_MODE_FLAG_SAFETY_ARMED)
            if phase == "rtl" and cm == rtl_custom_mode:
                if not obs.rtl_mode_gcs and t0 is not None:
                    obs.rtl_response_s = time.monotonic() - t0
                obs.rtl_mode_gcs = True
            elif phase == "recover" and cm == guided_custom_mode:
                obs.guided_restored_gcs = True
            elif phase == "land":
                if cm == land_custom_mode:
                    if not obs.land_mode_gcs and t0 is not None:
                        obs.land_mode_response_s = time.monotonic() - t0
                    obs.land_mode_gcs = True
                    if not obs.land_mode_exited:
                        obs.land_mode_stays_land = True
                elif obs.land_mode_gcs:
                    obs.land_mode_exited = True
                    obs.land_mode_stays_land = False
                if obs.land_mode_gcs and not obs.armed_last and cm == land_custom_mode:
                    if (
                        obs.disarm_time_s is None
                        and not obs.gcs_rearmed_after_disarm
                        and t0 is not None
                    ):
                        obs.disarm_time_s = time.monotonic() - t0
                    obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
                elif obs.gcs_disarmed and obs.armed_last:
                    obs.gcs_rearmed_after_disarm = True
                    obs.gcs_disarmed = False


def run_impaired_escalation_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    selective_drop: SelectiveDropTransport,
    impaired: LinkImpairmentTransport,
    master,
    rc: RcSender,
    *,
    gcs_heartbeat: GcsHeartbeat | None = None,
    framing_errors_before: int,
) -> None:
    """Prove clean wire-seq baseline, UTF-8 multi-chunk STATUSTEXT reassembly, dropped COMMAND_LONG(RTL) retries, and dropped COMMAND_ACK(LAND) mode confirmation."""
    obs = ImpairedEscalationObservation()
    obs.adapter_framing_errors_startup = framing_errors_before
    report.metric("imp_esc_framing_errors_startup", framing_errors_before)

    mapping = master.mode_mapping() or {}
    guided_cm = mapping.get("GUIDED")
    rtl_cm = mapping.get("RTL")
    land_cm = mapping.get("LAND")
    report.require(
        "imp_esc_modes_available",
        guided_cm is not None and rtl_cm is not None and land_cm is not None,
    )
    guided_mode = int(guided_cm)
    rtl_mode = int(rtl_cm)
    land_mode = int(land_cm)

    # Ensure 0% random impairment baseline before activating signing.
    impaired.set_impairment(
        inbound_drop_rate=0.0, outbound_drop_rate=0.0, inbound_reorder_rate=0.0
    )
    selective_drop.clear_drops()

    # Phase 1a: Provision signed MAVLink 2 on serial1 + GCS serial0 (allow_unsigned=False).
    sig = MavlinkSigning(
        IMPAIRED_ESC_KEY,
        link_id=SIGNED_RTL_LINK_ID,
        allow_unsigned=False,
        sign_outgoing=True,
    )
    sig_ro = sig.derive_link(99, initial_timestamp=0)
    master_send_lock = threading.RLock()
    orig_master_send = master.mav.send

    def _locked_master_send(*args, **kwargs):
        with master_send_lock:
            return orig_master_send(*args, **kwargs)

    if gcs_heartbeat is not None:
        gcs_heartbeat.pause()
    setup_ok = False
    try:
        with runner.lock:
            adapter_a.poll()
            adapter_a.setup_signing(sig, send_setup=True)
            transport.set_signing(sig.derive_link(SYNTHETIC_ALTITUDE_COMPID))
            selective_drop.set_signing(sig_ro)
        with master_send_lock:
            master.mav.send = _locked_master_send
            master.setup_signing(
                IMPAIRED_ESC_KEY,
                sign_outgoing=True,
                initial_timestamp=sig.timestamp,
                link_id=SIGNED_RTL_GCS_LINK_ID,
            )
        setup_ok = True
    except Exception:
        master.mav.send = orig_master_send
        raise
    finally:
        if setup_ok and gcs_heartbeat is not None:
            gcs_heartbeat.resume()

    ready_signed = False
    sign_deadline = time.monotonic() + 8.0
    while time.monotonic() < sign_deadline:
        with runner.lock:
            adapter_a.poll()
            obs.signed_stream_verified = adapter_a.frames_signed_verified
            ready_signed = obs.signed_stream_verified >= 15 and adapter_a.fresh()
        if ready_signed:
            break
        time.sleep(0.05)
    report.require(
        "imp_esc_signed_stream_ready",
        ready_signed,
        obs.signed_stream_verified,
    )
    with runner.lock:
        sig_errors_after_setup = adapter_a.signature_error_count
    obs.signature_errors_transition = sig_errors_after_setup

    # Request signed EXTENDED_SYS_STATE stream, arm with checks, and take off.
    with runner.lock:
        t_ext_cmd = adapter_a.now()
        adapter_a.request_message_interval(MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US)
    ext_deadline = time.monotonic() + 6.0
    while time.monotonic() < ext_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_ext = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
        if (
            ack_ext is not None
            and ack_ext.result == MAV_RESULT_ACCEPTED
            and ack_ext.target_system in (0, 1)
            and ack_ext.target_component in (0, 190)
            and ack_ext.updated_s >= t_ext_cmd
        ):
            obs.interval_ack_accepted = True
        if ext is not None and ext_fresh and ext.is_on_ground:
            obs.ground_landed_state_ok = True
        if obs.interval_ack_accepted and obs.ground_landed_state_ok:
            break
        time.sleep(0.05)

    runner.guided()
    rc.neutral = True
    rc_deadline = time.monotonic() + 3.0
    while time.monotonic() < rc_deadline:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="imp_esc")
    arm_res, arm_armed = runner.arm_checked(obs=arm_obs, phase="clear")
    rc.neutral = False
    obs.valid_arm_result = arm_res
    obs.valid_armed = arm_armed
    report.metric("imp_esc_valid_arm_result", arm_res)
    report.require("imp_esc_valid_arm_required", arm_res == MAV_RESULT_ACCEPTED and arm_armed)
    runner.takeoff()

    air_deadline = time.monotonic() + 6.0
    while time.monotonic() < air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            ext_fresh = adapter_a.extended_sys_state_fresh()
            ss = adapter_a.sys_status()
            ss_fresh = adapter_a.sys_status_fresh()
        if ext is not None and ext_fresh and ext.is_in_air:
            obs.in_air_landed_state_ok = True
        if ss is not None and ss_fresh and ss.voltage_battery_v is not None and ss.voltage_battery_v > 0.0:
            obs.adapter_sys_status_seen = True
        if obs.in_air_landed_state_ok and obs.adapter_sys_status_seen:
            break
        time.sleep(0.05)

    # Phase 1b: Live signed follow under 0% impairment -> prove wire_seq_gap == 0 while legacy seq_gap > 0.
    with runner.lock:
        adapter_a.poll()
        home_pose = adapter_a.pose()
        wire_ev_before = adapter_a.wire_seq_gap_events
        wire_fr_before = adapter_a.wire_seq_gap_frames
        legacy_ev_before = adapter_a.seq_gap_events
        legacy_fr_before = adapter_a.seq_gap_frames
        unk_before = adapter_a.unknown_msgid_count
    hx = math.sin(math.radians(home_pose.heading_deg))
    hy = math.cos(math.radians(home_pose.heading_deg))

    council = Council(
        machine=ModeMachine(
            dead_reckon_s=SIGNED_RTL_DEAD_RECKON_S,
            return_home_s=SIGNED_RTL_RETURN_HOME_S,
        ),
        speed_scale_mps=adapter_a.hover_speed_mps,
        follow_filtered=True,
    )
    supervisor = SafetySupervisor(
        SafetyEnvelope(
            max_radius_m=FENCE_RADIUS_M,
            min_altitude_m=1.5,
            max_altitude_m=FENCE_ALT_MAX_M,
            home_en=(home_pose.east, home_pose.north),
        ),
        escalate_return_home=True,
        escalate_action="rtl",
        require_gps_3d_fix=True,
        escalate_on_gps_loss=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        escalation_retry_interval_s=IMPAIRED_ESC_RETRY_INTERVAL_S,
        escalation_max_attempts=IMPAIRED_ESC_MAX_ATTEMPTS,
        rtl_custom_mode=rtl_mode,
        land_custom_mode=land_mode,
    )
    cond = Conditions()

    _drain_messages(master)
    follow_start = time.monotonic()
    follow_deadline = follow_start + 12.0
    next_t = follow_start
    while time.monotonic() < follow_deadline:
        elapsed = time.monotonic() - follow_start
        rider_dist = 14.0 + 0.5 * elapsed
        rider_e = home_pose.east + rider_dist * hx
        rider_n = home_pose.north + rider_dist * hy
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            dx_e = rider_e - pose.east
            dx_n = rider_n - pose.north
            est_phone = offset_estimate(dx_e, dx_n, 1.0, pose.heading_deg)
            est_tag = offset_estimate(dx_e + 0.1, dx_n - 0.1, 1.0, pose.heading_deg)
            result = council.tick(
                [
                    Reading("phone_gnss", est_phone, age_s=0.0),
                    Reading("tag_gnss", est_tag, age_s=0.0),
                ],
                cond,
                now=now,
                pose=pose,
            )
            safe = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            pose_after = adapter_a.pose()
            kill_now = adapter_a.kill_reason(now=now)
        if result.mode.value not in obs.escalation_order:
            obs.escalation_order.append(result.mode.value)
        obs.follow_motion_m = max(
            obs.follow_motion_m,
            math.hypot(pose_after.east - home_pose.east, pose_after.north - home_pose.north),
        )
        if safe.clamped or safe.kill_latched or kill_now is not None:
            obs.follow_no_clamp_or_kill = False
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="follow",
        )
        if obs.follow_motion_m >= IMPAIRED_ESC_MIN_MOTION_M and elapsed >= 3.0:
            break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        adapter_a.poll()
        obs.wire_seq_gap_events_clean = adapter_a.wire_seq_gap_events - wire_ev_before
        obs.wire_seq_gap_frames_clean = adapter_a.wire_seq_gap_frames - wire_fr_before
        obs.legacy_seq_gap_events_clean = adapter_a.seq_gap_events - legacy_ev_before
        obs.legacy_seq_gap_frames_clean = adapter_a.seq_gap_frames - legacy_fr_before
        obs.unknown_msgid_delta_clean = adapter_a.unknown_msgid_count - unk_before
        st_signer = sig.derive_link(77, initial_timestamp=sig.timestamp + 100)
        st_verifier = sig.derive_link(77, initial_timestamp=0)

    # Phase 1c: Isolated signed 3-chunk out-of-order UTF-8 boundary-split STATUSTEXT reassembly self-check
    # using a derived session signer so live adapter_a wire-seq counters stay 100% unpolluted and race-free.
    class _IsolatedQueueTransport:
        def __init__(self, frames: list[bytes]) -> None:
            self._frames = list(frames)

        def poll(self, max_datagrams: int = 64) -> list[bytes]:
            out = self._frames[:max_datagrams]
            del self._frames[:max_datagrams]
            return out

        def send(self, datagram: bytes) -> None:
            pass

        def close(self) -> None:
            self._frames.clear()

    utf8_msg = ("W" * 48) + "\U0001F680" + ("6" * 52)
    utf8_raw = utf8_msg.encode("utf-8")
    chunks_ooo = [
        encode_statustext(seq=10, severity=6, text=utf8_raw[50:100], id=77, chunk_seq=1, sysid=1, compid=1, signing=st_signer),
        encode_statustext(seq=11, severity=6, text=utf8_raw[0:50], id=77, chunk_seq=0, sysid=1, compid=1, signing=st_signer),
        encode_statustext(seq=12, severity=6, text=utf8_raw[100:], id=77, chunk_seq=2, sysid=1, compid=1, signing=st_signer),
    ]
    st_probe = MavlinkAdapter(
        _IsolatedQueueTransport(chunks_ooo),
        signing=st_verifier,
        heartbeat_interval_s=None,
    )
    try:
        for _ in range(4):
            if st_probe.poll() == 0:
                break
        matched_reass = [
            entry for entry in st_probe.reassembled_status_texts() if entry.chunk_id == 77
        ]
        if matched_reass:
            reass = matched_reass[-1]
            obs.statustext_utf8_chunk_count = reass.chunk_count
            obs.statustext_utf8_reassembled_ok = (
                reass.text == utf8_msg
                and "\ufffd" not in reass.text
                and st_probe.frames_signed_verified == 3
                and st_probe.signature_error_count == 0
                and st_probe.statustext_incomplete_dropped == 0
            )
    finally:
        st_probe.close()

    # Phase 2: Drop first 2 outbound COMMAND_LONG(RTL) attempts (confirmation=0, 1); prove confirmation=2 retry acceptance.
    with runner.lock:
        selective_drop.set_drop_outbound_command(MAV_CMD_NAV_RETURN_TO_LAUNCH, 2)
        rtl_cmd_log_mark = len(transport.sent_log)
    t_rtl_trigger: float | None = None
    rtl_confirmed_t: float | None = None
    rtl_post_dropout_mark: int | None = None
    saw_guided_during_drop_0 = False
    saw_guided_during_drop_1 = False
    dropout_deadline = time.monotonic() + SIGNED_RTL_RETURN_HOME_S + 10.0
    next_t = time.monotonic()
    while time.monotonic() < dropout_deadline:
        with runner.lock:
            now = adapter_a.now()
            pose = adapter_a.pose()
            result = council.tick([], cond, now=now, pose=pose)
            if result.mode.value not in obs.escalation_order:
                obs.escalation_order.append(result.mode.value)
            mark_step = len(transport.sent_log)
            if result.mode is Mode.RETURN_HOME_REQUESTED and t_rtl_trigger is None:
                t_rtl_trigger = time.monotonic()
                rtl_post_dropout_mark = mark_step
            safe_r = supervisor.step_adapter(
                adapter_a,
                result.command,
                now=now,
                mode=result.mode,
                request_return_home=result.request_return_home,
            )
            step_id84 = runner.id84_since(mark_step, signing=sig_ro)
            ap_now = adapter_a.autopilot_state()
            dropped_now = list(selective_drop.dropped_outbound_confirmations)
        if dropped_now == [0] and ap_now is not None and ap_now.custom_mode == guided_mode:
            saw_guided_during_drop_0 = True
        if dropped_now == [0, 1] and ap_now is not None and ap_now.custom_mode == guided_mode:
            saw_guided_during_drop_1 = True
        if ap_now is not None and ap_now.custom_mode == rtl_mode:
            obs.rtl_mode_adapter = True
        if (
            "autopilot_non_guided" in safe_r.reasons
            and safe_r.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.rtl_non_guided_suppressed = True
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="rtl",
            t0=t_rtl_trigger,
        )
        if (
            supervisor.escalation_confirmed
            and obs.rtl_mode_gcs
            and obs.rtl_mode_adapter
            and obs.rtl_non_guided_suppressed
        ):
            if rtl_confirmed_t is None:
                rtl_confirmed_t = time.monotonic()
            elif time.monotonic() - rtl_confirmed_t >= 0.8:
                break
        next_t += TICK_S
        time.sleep(max(0.0, next_t - time.monotonic()))

    with runner.lock:
        obs.rtl_dropped_confirmations = list(selective_drop.dropped_outbound_confirmations)
        obs.rtl_stayed_guided_during_drops = saw_guided_during_drop_0 and saw_guided_during_drop_1
        obs.rtl_supervisor_confirmed = supervisor.escalation_confirmed
        obs.rtl_supervisor_attempts = supervisor.escalation_attempts
        obs.rtl_supervisor_exhausted = supervisor.escalation_exhausted
        obs.rtl_supervisor_last_ack_result = supervisor.escalation_last_ack_result
        pend_rtl = adapter_a.pending_command(MAV_CMD_NAV_RETURN_TO_LAUNCH)
        if pend_rtl is not None:
            obs.rtl_pending_confirmation = pend_rtl.confirmation
            obs.rtl_pending_attempts = pend_rtl.attempts
            obs.rtl_pending_ack_accepted = (
                pend_rtl.ack is not None and pend_rtl.ack.result == MAV_RESULT_ACCEPTED
            )
        rtl_sent_frames = list(transport.sent_log)[rtl_cmd_log_mark:]
        rtl_post_id84 = (
            [] if rtl_post_dropout_mark is None else runner.id84_since(rtl_post_dropout_mark, signing=sig_ro)
        )
    rtl_cmds = 0
    for _ts, dgram in rtl_sent_frames:
        try:
            fr = decode_frame(dgram, signing=sig_ro, commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed and int(fr.fields["command"]) == MAV_CMD_NAV_RETURN_TO_LAUNCH:
            rtl_cmds += 1
    obs.rtl_command_long_count = rtl_cmds
    obs.rtl_post_dropout_setpoints_count = len(rtl_post_id84)
    obs.rtl_post_dropout_nonzero_setpoints = sum(
        1 for _s, _d, f in rtl_post_id84 if not runner.all_zero(f)
    )

    # Phase 3: Recover to GUIDED (4) via signed request_mode(4), reset_escalation(), drop inbound COMMAND_ACK(LAND), SIM_GPS_DISABLE=1.
    with runner.lock:
        selective_drop.clear_drops()
        t_rec_cmd = adapter_a.now()
        adapter_a.request_mode(guided_mode, now=t_rec_cmd)
    rec_deadline = time.monotonic() + 6.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rec = adapter_a.last_command_ack(command=MAV_CMD_DO_SET_MODE)
            ap_rec = adapter_a.autopilot_state()
        if (
            ack_rec is not None
            and ack_rec.result == MAV_RESULT_ACCEPTED
            and ack_rec.target_system in (0, 1)
            and ack_rec.target_component in (0, 190)
            and ack_rec.updated_s >= t_rec_cmd
        ):
            obs.guided_recovery_ack_accepted = True
        if ap_rec is not None and ap_rec.custom_mode == guided_mode:
            obs.guided_restored_adapter = True
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="recover",
        )
        if obs.guided_recovery_ack_accepted and obs.guided_restored_gcs and obs.guided_restored_adapter:
            break
        time.sleep(0.05)

    supervisor.reset_escalation(confirmed_disarmed=True)
    obs.supervisor_reset_clean = (
        not supervisor.rtl_requested
        and not supervisor.land_requested
        and supervisor.escalation_attempts == 0
        and not supervisor.escalation_confirmed
        and not supervisor.escalation_exhausted
        and supervisor.escalation_last_ack_result is None
    )

    with runner.lock:
        gp_pre_land = adapter_a.global_position()
        obs.altitude_before_land_m = (
            gp_pre_land.relative_alt_m if gp_pre_land is not None else adapter_a.altitude_m()
        )
        wire_ev_before_ack_drop = adapter_a.wire_seq_gap_events
        selective_drop.set_drop_inbound_ack(MAV_CMD_NAV_LAND)
        land_cmd_log_mark = len(transport.sent_log)
        t_loss_adapter = adapter_a.now()

    t_loss = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("imp_esc_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    land_post_loss_mark: int | None = None
    loss_deadline = t_loss + IMPAIRED_ESC_DISARM_LIMIT_S + 10.0
    while time.monotonic() < loss_deadline:
        with runner.lock:
            now = adapter_a.now()
            mark_step = len(transport.sent_log)
            safe_l = supervisor.step_adapter(
                adapter_a, Command(0.0, 0.6, 0.0), now=now, mode=Mode.TRACKING
            )
            gps_now = adapter_a.gps_raw()
            step_id84 = runner.id84_since(mark_step, signing=sig_ro)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            reass_texts_since_loss = [
                entry.text
                for entry in adapter_a.reassembled_status_texts()
                if entry.updated_s >= t_loss_adapter
            ]
        if fs_now is not None and (fs_now.breach_status != 0 or fs_now.breach_count > 0):
            obs.no_fence_breach = False
        if gps_now is not None and not gps_now.has_3d_fix and obs.gps_loss_detected_s is None:
            obs.gps_loss_detected_s = time.monotonic() - t_loss
            obs.gps_fix_type_after_loss = gps_now.fix_type
            land_post_loss_mark = mark_step
        if (
            "autopilot_non_guided" in safe_l.reasons
            and safe_l.command == Command(0.0, 0.0, 0.0)
            and bool(step_id84)
            and all(runner.all_zero(f) for _s, _d, f in step_id84)
        ):
            obs.land_non_guided_suppressed = True
        if gp_now is not None:
            obs.min_global_rel_alt_m = min(obs.min_global_rel_alt_m, gp_now.relative_alt_m)
            obs.final_global_rel_alt_m = gp_now.relative_alt_m
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in reass_texts_since_loss):
            obs.disarm_statustext_adapter_reassembled = True
        if any(is_ekf_failsafe_text(t) for t in reass_texts_since_loss):
            obs.ekf_failsafe_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_impaired_escalation_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            guided_custom_mode=guided_mode,
            rtl_custom_mode=rtl_mode,
            land_custom_mode=land_mode,
            phase="land",
            t0=t_loss,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    with runner.lock:
        selective_drop.clear_drops()
        obs.land_dropped_ack_count = selective_drop.dropped_inbound_acks
        pend_land = adapter_a.pending_command(MAV_CMD_NAV_LAND)
        obs.land_adapter_ack_is_none = (
            adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND) is None
            and pend_land is not None
            and pend_land.ack is None
        )
        obs.wire_seq_gap_events_post_ack_drop = (
            adapter_a.wire_seq_gap_events - wire_ev_before_ack_drop
        )
        obs.land_supervisor_confirmed = supervisor.escalation_confirmed
        obs.land_supervisor_attempts = supervisor.escalation_attempts
        obs.land_supervisor_exhausted = supervisor.escalation_exhausted
        obs.land_supervisor_last_ack_result = supervisor.escalation_last_ack_result
        land_sent_frames = list(transport.sent_log)[land_cmd_log_mark:]
        land_post_id84 = (
            [] if land_post_loss_mark is None else runner.id84_since(land_post_loss_mark, signing=sig_ro)
        )
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        obs.adapter_reassembled_statustexts = [
            entry.text for entry in adapter_a.reassembled_status_texts()
        ]
        obs.statustext_incomplete_dropped = adapter_a.statustext_incomplete_dropped
        obs.signed_frames_verified_final = adapter_a.frames_signed_verified
        obs.signed_frames_sent_final = adapter_a.frames_signed_sent
        obs.signature_errors_delta = adapter_a.signature_error_count - sig_errors_after_setup
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )

    land_cmds = 0
    for _ts, dgram in land_sent_frames:
        try:
            fr = decode_frame(dgram, signing=sig_ro, commit_signature=False)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and fr.signed and int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
            land_cmds += 1
    obs.land_command_long_count = land_cmds
    obs.land_post_loss_setpoints_count = len(land_post_id84)
    obs.land_post_loss_nonzero_setpoints = sum(
        1 for _s, _d, f in land_post_id84 if not runner.all_zero(f)
    )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_gcs and obs.land_mode_stays_land and not obs.land_mode_exited
    )
    obs.land_mode_gcs = obs.land_mode_gcs and obs.land_mode_stays_land
    obs.land_mode_adapter = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.gcs_disarmed = (
        obs.gcs_disarmed and not obs.armed_last and not obs.gcs_rearmed_after_disarm
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.rtl_response_s is not None:
        report.timing("imp_esc_rtl_response_s", obs.rtl_response_s)
    if obs.gps_loss_detected_s is not None:
        report.timing("imp_esc_gps_loss_s", obs.gps_loss_detected_s)
    if obs.land_mode_response_s is not None:
        report.timing("imp_esc_land_mode_s", obs.land_mode_response_s)
    if obs.disarm_time_s is not None:
        report.timing("imp_esc_auto_disarm_s", obs.disarm_time_s)
    report.metric(
        "imp_esc_follow_motion_m",
        round(obs.follow_motion_m, 3) if math.isfinite(obs.follow_motion_m) else None,
    )
    report.metric("imp_esc_wire_seq_gap_events_clean", obs.wire_seq_gap_events_clean)
    report.metric("imp_esc_wire_seq_gap_frames_clean", obs.wire_seq_gap_frames_clean)
    report.metric("imp_esc_legacy_seq_gap_events_clean", obs.legacy_seq_gap_events_clean)
    report.metric("imp_esc_legacy_seq_gap_frames_clean", obs.legacy_seq_gap_frames_clean)
    report.metric("imp_esc_unknown_msgid_delta_clean", obs.unknown_msgid_delta_clean)
    report.metric("imp_esc_statustext_incomplete_dropped", obs.statustext_incomplete_dropped)
    report.metric("imp_esc_rtl_dropped_confirmations", obs.rtl_dropped_confirmations)
    report.metric("imp_esc_rtl_attempts", obs.rtl_supervisor_attempts)
    report.metric("imp_esc_rtl_pending_confirmation", obs.rtl_pending_confirmation)
    report.metric("imp_esc_rtl_command_long_count", obs.rtl_command_long_count)
    report.metric("imp_esc_land_dropped_acks", obs.land_dropped_ack_count)
    report.metric("imp_esc_land_attempts", obs.land_supervisor_attempts)
    report.metric("imp_esc_land_command_long_count", obs.land_command_long_count)
    report.metric("imp_esc_wire_seq_gap_events_post_ack_drop", obs.wire_seq_gap_events_post_ack_drop)
    report.metric(
        "imp_esc_min_global_rel_alt_m",
        round(obs.min_global_rel_alt_m, 3) if math.isfinite(obs.min_global_rel_alt_m) else None,
    )
    report.metric(
        "imp_esc_final_global_rel_alt_m",
        round(obs.final_global_rel_alt_m, 3) if math.isfinite(obs.final_global_rel_alt_m) else None,
    )
    report.metric("imp_esc_sig_errors_transition", obs.signature_errors_transition)
    report.metric("imp_esc_sig_errors_delta", obs.signature_errors_delta)
    report.metric("imp_esc_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("imp_esc_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("imp_esc_statustexts", obs.statustexts[-30:])
    report.metric("imp_esc_adapter_reassembled_statustexts", obs.adapter_reassembled_statustexts[-30:])
    report.require(
        "imp_esc_response_complete", evaluate_impaired_escalation_observation(report, obs)
    )


def _record_health_gates_fence_status(
    obs: HealthGatesObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    for msg in messages:
        if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
    if fence_status is not None and (
        getattr(fence_status, "breach_status", 0) != 0
        or getattr(fence_status, "breach_count", 0) > 0
    ):
        obs.no_fence_breach = False


def _ingest_health_gates_messages(
    obs: HealthGatesObservation,
    messages: list[object],
    *,
    target_system: int,
    land_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
            if "ekf failsafe" in text.lower():
                obs.ekf_failsafe_text_seen = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            custom_mode = int(getattr(msg, "custom_mode", -1))
            obs.armed_last = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            if custom_mode == land_custom_mode:
                obs.land_mode_gcs = True
            elif obs.land_mode_gcs:
                obs.gcs_land_mode_exited = True
            if obs.land_mode_gcs and not obs.armed_last and custom_mode == land_custom_mode:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm:
                    obs.disarm_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_health_gates_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
) -> None:
    """Exercise live BATTERY_STATUS (147), EKF_STATUS_REPORT (193), and VIBRATION (241) health gates."""
    obs = HealthGatesObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    land_mode = modes.get("LAND")
    obs.modes_available = guided_mode is not None and land_mode is not None
    report.require("health_gates_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and land_mode is not None
    obs.guided_custom_mode = guided_mode

    # Phase 1: Explicitly request IDs 147, 193, 241, 245 via MAV_CMD_SET_MESSAGE_INTERVAL
    # while leaving SR1_EXTRA3=0 untouched on all existing scenarios.
    all_interval_acks = True
    for msgid, interval_us in (
        (MSG_BATTERY_STATUS, HEALTH_GATES_BATT_INTERVAL_US),
        (MSG_EKF_STATUS_REPORT, HEALTH_GATES_EKF_INTERVAL_US),
        (MSG_VIBRATION, HEALTH_GATES_VIB_INTERVAL_US),
        (MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US),
    ):
        with runner.lock:
            t_req = adapter_a.now()
            adapter_a.request_message_interval(msgid, interval_us)
        acked = False
        ack_deadline = time.monotonic() + 4.0
        while time.monotonic() < ack_deadline:
            with runner.lock:
                adapter_a.poll()
                ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            if (
                ack is not None
                and ack.result == MAV_RESULT_ACCEPTED
                and ack.target_system in (0, 1)
                and ack.target_component in (0, 190)
                and ack.updated_s >= t_req
            ):
                acked = True
                break
            _record_health_gates_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_interval_acks = False
    obs.interval_acks_accepted = all_interval_acks

    # Wait for fresh baseline BATTERY_STATUS (id=0), EKF_STATUS_REPORT, VIBRATION, and ON_GROUND state.
    base_deadline = time.monotonic() + 10.0
    while time.monotonic() < base_deadline:
        with runner.lock:
            adapter_a.poll()
            bs = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            ekf = adapter_a.ekf_status()
            ekf_fresh = adapter_a.ekf_status_fresh()
            vib = adapter_a.vibration()
            vib_fresh = adapter_a.vibration_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        if bs is not None and bs_fresh and bs.is_healthy and bs.pack_voltage_v is not None:
            obs.baseline_battery_ok = True
            obs.baseline_battery_voltage_v = bs.pack_voltage_v
            obs.baseline_battery_remaining_pct = bs.battery_remaining_pct
        if ekf is not None and ekf_fresh and ekf.is_healthy:
            obs.baseline_ekf_healthy = True
            obs.baseline_ekf_max_variance = ekf.max_variance
        if vib is not None and vib_fresh:
            obs.baseline_vibration_seen = True
            obs.baseline_vibration_max_mps2 = vib.max_vibration_mps2
            obs.baseline_vibration_clipping = vib.total_clipping
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            obs.ground_landed_state_seen
            and obs.baseline_battery_ok
            and obs.baseline_ekf_healthy
            and obs.baseline_vibration_seen
        ):
            break
        time.sleep(0.1)

    # Checked arming (neutral throttle first) and takeoff to ~5 m GUIDED hover.
    runner.guided()
    rc.neutral = True
    rc_wait = time.monotonic() + 5.0
    while time.monotonic() < rc_wait:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="health_gates")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("health_gates_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.hover_speed_mps = 1.0
    wide_env = SafetyEnvelope(
        max_radius_m=500.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        home_en=(home_pose.east, home_pose.north),
    )

    # Confirm all Wave 10 health gates PASS unclamped during healthy GUIDED hover.
    healthy_sup = SafetySupervisor(
        wide_env,
        require_ekf_healthy=True,
        max_ekf_variance=HEALTH_GATES_EKF_MAX_VAR,
        require_battery_ok=True,
        min_battery_remaining_pct=50,
        max_vibration_mps2=30.0,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
    )
    with runner.lock:
        mark_ok = len(transport.sent_log)
        safe_ok = healthy_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        ok_frames = runner.id84_since(mark_ok)
    if (
        not safe_ok.clamped
        and not safe_ok.kill_latched
        and abs(safe_ok.command.forward - 0.4) <= 1e-6
        and bool(ok_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in ok_frames)
    ):
        obs.healthy_command_passed = True

    # Phase 2: Live VIBRATION (241) elevation via SIM_VIB_MOT_MAX + SIM_ACC1_RND
    # (AP_InertialSensor_SITL multiplies motor-harmonic sin(phase) by accel_noise[0])
    # and deterministic max_vibration_mps2 pass/clamp verification.
    vib_mot_val = runner.set_param(
        "SIM_VIB_MOT_MAX", HEALTH_GATES_VIB_MOT_MAX_HZ, PARAM_TYPE_REAL32
    )
    vib_acc_val = runner.set_param(
        "SIM_ACC1_RND", HEALTH_GATES_VIB_ACC_RND_MPS2, PARAM_TYPE_REAL32
    )
    obs.sim_vib_set = (
        vib_mot_val is not None
        and abs(vib_mot_val - HEALTH_GATES_VIB_MOT_MAX_HZ) <= 0.1
        and vib_acc_val is not None
        and abs(vib_acc_val - HEALTH_GATES_VIB_ACC_RND_MPS2) <= 0.1
    )
    vib_deadline = time.monotonic() + 8.0
    elevated_vib = 0.0
    while time.monotonic() < vib_deadline:
        with runner.lock:
            adapter_a.poll()
            vib = adapter_a.vibration()
            vib_fresh = adapter_a.vibration_fresh()
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if vib is not None and vib_fresh and vib.max_vibration_mps2 >= HEALTH_GATES_VIB_TARGET_MPS2:
            elevated_vib = vib.max_vibration_mps2
            break
        if vib is not None and vib_fresh:
            elevated_vib = max(elevated_vib, vib.max_vibration_mps2)
        time.sleep(0.1)
    with runner.lock:
        adapter_a.poll()
        vib_probe = adapter_a.vibration()
        vib_cur = (
            vib_probe.max_vibration_mps2
            if vib_probe is not None and adapter_a.vibration_fresh()
            else elevated_vib
        )
        obs.elevated_vibration_max_mps2 = max(elevated_vib, vib_cur)
        if vib_cur > 0.0:
            vib_pass_sup = SafetySupervisor(wide_env, max_vibration_mps2=vib_cur + 5.0)
            vib_clamp_sup = SafetySupervisor(wide_env, max_vibration_mps2=vib_cur * 0.5)
            s_vp = vib_pass_sup.step_adapter(
                adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now()
            )
            mark_vc = len(transport.sent_log)
            s_vc = vib_clamp_sup.step_adapter(
                adapter_a, Command(0.2, 0.5, 0.0), now=adapter_a.now()
            )
            vc_frames = runner.id84_since(mark_vc)
            if not s_vp.clamped and abs(s_vp.command.forward - 0.3) <= 1e-6:
                obs.vibration_gate_passed_above = True
            if (
                s_vc.clamped
                and s_vc.command == Command(0.0, 0.0, 0.0)
                and "excessive_vibration" in s_vc.reasons
                and bool(vc_frames)
                and all(runner.all_zero(f) for _s, _d, f in vc_frames)
            ):
                obs.vibration_gate_clamped_below = True
    vib_mot_reset = runner.set_param("SIM_VIB_MOT_MAX", 0.0, PARAM_TYPE_REAL32)
    vib_acc_reset = runner.set_param("SIM_ACC1_RND", 0.0, PARAM_TYPE_REAL32)
    obs.sim_vib_restored = (
        vib_mot_reset is not None
        and abs(vib_mot_reset) <= 0.1
        and vib_acc_reset is not None
        and abs(vib_acc_reset) <= 0.1
    )

    # Phase 3: Live BATTERY_STATUS (147) OK -> LOW -> CRITICAL via SIM_BATT_VOLTAGE + battery gates.
    # Brief hover until battery_remaining_pct drops strictly below 100% (BATT_CAPACITY=500 mAh).
    rem_deadline = time.monotonic() + 8.0
    while time.monotonic() < rem_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_now.battery_remaining_pct is not None
            and bs_now.battery_remaining_pct < 100
        ):
            break
        time.sleep(0.2)

    low_val = runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_LOW_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_low_set = (
        low_val is not None and abs(low_val - HEALTH_GATES_BATT_LOW_TEST_VOLT) <= 0.05
    )
    batt_low_deadline = time.monotonic() + 10.0
    while time.monotonic() < batt_low_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_fresh
            and bs_now.charge_state == MAV_BATTERY_CHARGE_STATE_LOW
            and not bs_now.is_healthy
            and bs_now.is_low_or_worse
            and bs_now.pack_voltage_v is not None
        ):
            obs.battery_low_state_seen = True
            obs.battery_low_voltage_v = bs_now.pack_voltage_v
            live_rem = bs_now.battery_remaining_pct
            batt_ok_sup = SafetySupervisor(wide_env, require_battery_ok=True)
            with runner.lock:
                mark_bo = len(transport.sent_log)
                s_bo = batt_ok_sup.step_adapter(
                    adapter_a, Command(0.2, 0.6, 0.0), now=adapter_a.now()
                )
                bo_frames = runner.id84_since(mark_bo)
            if (
                s_bo.clamped
                and s_bo.command == Command(0.0, 0.0, 0.0)
                and "battery_status_unhealthy" in s_bo.reasons
                and bool(bo_frames)
                and all(runner.all_zero(f) for _s, _d, f in bo_frames)
            ):
                obs.battery_ok_gate_clamped = True
            if live_rem is not None:
                rem_pass_sup = SafetySupervisor(
                    wide_env, min_battery_remaining_pct=max(0, live_rem - 2)
                )
                rem_clamp_thresh = min(100, live_rem + 1)
                rem_clamp_sup = SafetySupervisor(
                    wide_env, min_battery_remaining_pct=rem_clamp_thresh
                )
                with runner.lock:
                    s_rp = rem_pass_sup.step_adapter(
                        adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now()
                    )
                    mark_rc = len(transport.sent_log)
                    s_rc = rem_clamp_sup.step_adapter(
                        adapter_a, Command(0.2, 0.5, 0.0), now=adapter_a.now()
                    )
                    rc_frames = runner.id84_since(mark_rc)
                if not s_rp.clamped and abs(s_rp.command.forward - 0.3) <= 1e-6:
                    obs.battery_remaining_gate_passed = True
                if (
                    live_rem < rem_clamp_thresh
                    and s_rc.clamped
                    and s_rc.command == Command(0.0, 0.0, 0.0)
                    and "battery_remaining_low" in s_rc.reasons
                    and bool(rc_frames)
                    and all(runner.all_zero(f) for _s, _d, f in rc_frames)
                ):
                    obs.battery_remaining_gate_clamped = True
            break
        time.sleep(0.1)

    crt_val = runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_CRT_TEST_VOLT, PARAM_TYPE_REAL32)
    obs.sim_batt_crt_set = (
        crt_val is not None and abs(crt_val - HEALTH_GATES_BATT_CRT_TEST_VOLT) <= 0.05
    )
    batt_crt_deadline = time.monotonic() + 10.0
    while time.monotonic() < batt_crt_deadline:
        with runner.lock:
            adapter_a.poll()
            bs_now = adapter_a.battery_status(0)
            bs_fresh = adapter_a.battery_status_fresh(battery_id=0)
            fs = adapter_a.fence_status()
        _record_health_gates_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            bs_now is not None
            and bs_fresh
            and bs_now.charge_state == MAV_BATTERY_CHARGE_STATE_CRITICAL
            and not bs_now.is_healthy
            and bs_now.is_low_or_worse
            and bs_now.pack_voltage_v is not None
        ):
            obs.battery_crt_state_seen = True
            obs.battery_crt_voltage_v = bs_now.pack_voltage_v
            break
        time.sleep(0.1)
    runner.set_param("SIM_BATT_VOLTAGE", HEALTH_GATES_BATT_NOMINAL_VOLT, PARAM_TYPE_REAL32)

    # Phase 4: Live EKF_STATUS_REPORT (193) degradation via SIM_GPS_DISABLE=1 with
    # FS_EKF_ACTION=2 (AltHold) so ArduCopter cannot autonomously switch GUIDED -> LAND,
    # proving SafetySupervisor(require_ekf_healthy=True, max_ekf_variance=0.5,
    # escalate_on_ekf_unhealthy=True) drives GUIDED -> LAND via MAV_CMD_NAV_LAND.
    with runner.lock:
        gp_pre = adapter_a.global_position()
        obs.altitude_before_ekf_m = (
            gp_pre.relative_alt_m if gp_pre is not None else adapter_a.altitude_m()
        )
        cmd_long_mark = len(transport.sent_log)
        t_ekf_adapter = adapter_a.now()
    ekf_sup = SafetySupervisor(
        wide_env,
        require_ekf_healthy=True,
        max_ekf_variance=HEALTH_GATES_EKF_MAX_VAR,
        escalate_on_ekf_unhealthy=True,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        escalation_retry_interval_s=0.5,
        escalation_max_attempts=5,
        land_custom_mode=land_mode,
    )
    _record_health_gates_fence_status(
        obs, _drain_messages(master), target_system=master.target_system
    )
    t_ekf_wall = time.monotonic()
    gps_val = runner.set_param("SIM_GPS_DISABLE", 1.0, PARAM_TYPE_INT8)
    obs.sim_gps_disable_set = gps_val == 1.0
    report.require("health_gates_sim_gps_disable_required", obs.sim_gps_disable_set, str(gps_val))

    disarm_seen_t: float | None = None
    adapter_land_exited = False
    adapter_rearmed = False
    post_degrade_mark: int | None = None
    ekf_deadline = t_ekf_wall + HEALTH_GATES_DISARM_LIMIT_S + 25.0
    step_idx = 0
    while time.monotonic() < ekf_deadline:
        # Gentle oscillating setpoint stays near home while exciting EKF horizontal innovations.
        fwd_cmd = 0.3 if (step_idx // 6) % 2 == 0 else -0.3
        step_idx += 1
        with runner.lock:
            now = adapter_a.now()
            was_land_latched = ekf_sup.land_requested
            ap_before = adapter_a.autopilot_state()
            mark_step = len(transport.sent_log)
            safe_e = ekf_sup.step_adapter(adapter_a, Command(0.0, fwd_cmd, 0.0), now=now)
            if not was_land_latched and ekf_sup.land_requested and obs.mode_before_land_cmd is None:
                obs.mode_before_land_cmd = ap_before.custom_mode if ap_before is not None else None
            ekf_now = adapter_a.ekf_status()
            ack_land = adapter_a.last_command_ack(command=MAV_CMD_NAV_LAND)
            ap_now = adapter_a.autopilot_state()
            gp_now = adapter_a.global_position()
            ext_now = adapter_a.extended_sys_state()
            fs_now = adapter_a.fence_status()
            alt_now = (
                gp_now.relative_alt_m if gp_now is not None else adapter_a.altitude_m()
            )
            ad_texts = [
                entry.text
                for entry in adapter_a.status_texts()
                if entry.updated_s >= t_ekf_adapter
            ]
        _record_health_gates_fence_status(
            obs, [], target_system=master.target_system, fence_status=fs_now
        )
        if ekf_now is not None and (
            not ekf_now.is_healthy or ekf_now.max_variance > HEALTH_GATES_EKF_MAX_VAR
        ):
            obs.ekf_degraded_seen = True
            if obs.ekf_degraded_max_variance is None:
                obs.ekf_degraded_max_variance = ekf_now.max_variance
            else:
                obs.ekf_degraded_max_variance = max(
                    obs.ekf_degraded_max_variance, ekf_now.max_variance
                )
            obs.ekf_degraded_flags = ekf_now.flags
        if ekf_sup.land_requested:
            obs.ekf_supervisor_land_latched = True
            if post_degrade_mark is None:
                post_degrade_mark = mark_step
        if "ekf_unhealthy_land_requested" in safe_e.reasons:
            obs.ekf_supervisor_land_reason_seen = True
        if ekf_sup.escalation_confirmed:
            obs.ekf_escalation_confirmed = True
        if (
            not obs.ekf_land_ack_accepted
            and ack_land is not None
            and ack_land.result == MAV_RESULT_ACCEPTED
            and ack_land.target_system in (0, 1)
            and ack_land.target_component in (0, 190)
            and ack_land.updated_s >= t_ekf_adapter
        ):
            obs.ekf_land_ack_accepted = True
        if obs.ekf_supervisor_land_latched:
            obs.min_altitude_m = min(obs.min_altitude_m, alt_now)
            obs.final_altitude_m = alt_now
        if ext_now is not None:
            if ext_now.is_landing:
                obs.ext_state_landing_seen = True
            if obs.ext_state_landing_seen and ext_now.is_on_ground:
                obs.ext_state_on_ground_final = True
        if any(is_disarming_text(t) for t in ad_texts):
            obs.disarm_statustext_adapter = True
        if any("ekf failsafe" in t.lower() for t in ad_texts):
            obs.ekf_failsafe_text_seen = True
        if ap_now is not None:
            if ap_now.custom_mode == land_mode:
                obs.land_mode_adapter = True
            elif obs.land_mode_adapter:
                adapter_land_exited = True
            if obs.land_mode_adapter and not ap_now.armed and ap_now.custom_mode == land_mode:
                obs.adapter_disarmed = not adapter_rearmed
            elif obs.adapter_disarmed and ap_now.armed:
                adapter_rearmed = True
                obs.adapter_disarmed = False
        _ingest_health_gates_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            land_custom_mode=land_mode,
            t0=t_ekf_wall,
        )
        if obs.gcs_disarmed and obs.adapter_disarmed and obs.ext_state_on_ground_final:
            if disarm_seen_t is None:
                disarm_seen_t = time.monotonic()
            elif time.monotonic() - disarm_seen_t >= 1.5:
                break
        time.sleep(TICK_S)

    land_cmds = 0
    with runner.lock:
        sent_since_ekf = list(transport.sent_log)[cmd_long_mark:]
        post_frames = [] if post_degrade_mark is None else runner.id84_since(post_degrade_mark)
        ap_final = adapter_a.autopilot_state()
        ext_final = adapter_a.extended_sys_state()
        fs_final = adapter_a.fence_status()
        obs.adapter_statustexts = [entry.text for entry in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
    _record_health_gates_fence_status(
        obs, [], target_system=master.target_system, fence_status=fs_final
    )
    for _ts, dgram in sent_since_ekf:
        try:
            fr = decode_frame(dgram)
        except MavlinkError:
            continue
        if fr.msgid == MSG_COMMAND_LONG and int(fr.fields["command"]) == MAV_CMD_NAV_LAND:
            land_cmds += 1
    obs.ekf_land_cmd_sent = land_cmds >= 1
    obs.post_degrade_setpoints_zero = bool(post_frames) and all(
        runner.all_zero(f) for _s, _d, f in post_frames
    )
    obs.ext_state_on_ground_final = (
        obs.ext_state_on_ground_final and ext_final is not None and ext_final.is_on_ground
    )
    obs.land_mode_stays_land = (
        obs.land_mode_adapter
        and not adapter_land_exited
        and ap_final is not None
        and ap_final.custom_mode == land_mode
    )
    obs.adapter_disarmed = (
        obs.adapter_disarmed
        and not adapter_rearmed
        and ap_final is not None
        and not ap_final.armed
        and ap_final.custom_mode == land_mode
    )

    if obs.disarm_s is not None:
        report.timing("health_gates_auto_disarm_s", obs.disarm_s)
    report.metric("health_gates_baseline_battery_v", obs.baseline_battery_voltage_v)
    report.metric("health_gates_baseline_battery_rem_pct", obs.baseline_battery_remaining_pct)
    report.metric("health_gates_baseline_ekf_max_var", obs.baseline_ekf_max_variance)
    report.metric("health_gates_baseline_vib_max_mps2", obs.baseline_vibration_max_mps2)
    report.metric("health_gates_elevated_vib_max_mps2", obs.elevated_vibration_max_mps2)
    report.metric("health_gates_battery_low_v", obs.battery_low_voltage_v)
    report.metric("health_gates_battery_crt_v", obs.battery_crt_voltage_v)
    report.metric("health_gates_ekf_degraded_max_var", obs.ekf_degraded_max_variance)
    report.metric("health_gates_ekf_degraded_flags", obs.ekf_degraded_flags)
    report.metric("health_gates_mode_before_land_cmd", obs.mode_before_land_cmd)
    report.metric("health_gates_ekf_failsafe_text_seen", obs.ekf_failsafe_text_seen)
    report.metric("health_gates_no_fence_breach", obs.no_fence_breach)
    report.metric("health_gates_ekf_land_cmds_sent", land_cmds)
    report.metric("health_gates_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("health_gates_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("health_gates_statustexts", obs.statustexts[-25:])
    report.metric("health_gates_adapter_statustexts", obs.adapter_statustexts[-25:])
    report.require(
        "health_gates_response_complete", evaluate_health_gates_observation(report, obs)
    )


def _collect_dict_keys(obj: object) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_collect_dict_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.update(_collect_dict_keys(item))
    return found


def _record_par_fence_status(
    obs: ParamAuditReplayObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    for msg in messages:
        if msg.get_type() == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
    if fence_status is not None and (
        getattr(fence_status, "breach_status", 0) != 0
        or getattr(fence_status, "breach_count", 0) > 0
    ):
        obs.no_fence_breach = False


def _ingest_par_messages(
    obs: ParamAuditReplayObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        kind = msg.get_type()
        if kind == "FENCE_STATUS" and _is_autopilot_msg(msg, target_system):
            fields = fence_status_fields(msg)
            if fields["breach_status"] or fields["breach_count"] > 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            text = str(getattr(msg, "text", ""))
            obs.statustexts.append(text)
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            if not _is_autopilot_msg(msg, target_system):
                continue
            custom_mode = int(getattr(msg, "custom_mode", -1))
            obs.armed_last = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            if custom_mode == rtl_custom_mode:
                obs.rtl_mode_gcs = True
            elif obs.rtl_mode_gcs:
                obs.gcs_rtl_mode_exited = True
            if obs.rtl_mode_gcs and not obs.armed_last and custom_mode == rtl_custom_mode:
                if not obs.gcs_disarmed and not obs.gcs_rearmed_after_disarm:
                    obs.disarm_s = time.monotonic() - t0
                obs.gcs_disarmed = not obs.gcs_rearmed_after_disarm
            elif obs.gcs_disarmed and obs.armed_last:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_param_audit_replay_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    recorder: RecordingTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
    capture_out: Path | None = None,
    capture_strip_global: bool = False,
    audit_out: Path | None = None,
) -> None:
    """Exercise serial1 param readback, VFR_HUD/POWER_STATUS, GNSS/power gates, audit trail & offline replay."""
    obs = ParamAuditReplayObservation()
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    rtl_mode = modes.get("RTL")
    obs.modes_available = guided_mode is not None and rtl_mode is not None
    report.require("par_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.rtl_custom_mode = rtl_mode

    # Clear startup boot fragments from recorder so the black-box capture starts cleanly
    # after EKF ready and startup_fresh with zero framing errors.
    with runner.lock:
        recorder.clear()

    # Phase 0: Request VFR_HUD (74), POWER_STATUS (125), and EXTENDED_SYS_STATE (245) on serial1
    # while keeping SR1_EXTRA2 and SR1_EXTRA3 absent/0 across all scenarios.
    all_acks = True
    for msgid, interval_us in (
        (MSG_VFR_HUD, PARAM_AUDIT_REPLAY_VFR_INTERVAL_US),
        (MSG_POWER_STATUS, PARAM_AUDIT_REPLAY_PWR_INTERVAL_US),
        (MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US),
    ):
        with runner.lock:
            t_req = adapter_a.now()
            adapter_a.request_message_interval(msgid, interval_us)
        acked = False
        ack_deadline = time.monotonic() + 4.0
        while time.monotonic() < ack_deadline:
            with runner.lock:
                adapter_a.poll()
                ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            if (
                ack is not None
                and ack.result == MAV_RESULT_ACCEPTED
                and ack.target_system in (0, 1)
                and ack.target_component in (0, 190)
                and ack.updated_s >= t_req
            ):
                acked = True
                break
            _record_par_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Phase 1: Pure-stdlib serial1 PARAM_REQUEST_READ / PARAM_VALUE readback of safety & SIM_GPS params.
    audited_expected: dict[str, tuple[float, float]] = {
        "ARMING_CHECK": (1.0, 1.0),
        "FENCE_ENABLE": (1.0, 1.0),
        "FENCE_RADIUS": (FENCE_RADIUS_M - 0.1, FENCE_RADIUS_M + 0.1),
        "FS_THR_ENABLE": (1.0, 1.0),
        "FS_GCS_ENABLE": (1.0, 1.0),
        "SIM_GPS_NUMSATS": (8.0, 20.0),
        "SIM_GPS_ACC": (0.05, 1.0),
    }
    audited_live: dict[str, dict[str, object]] = {}
    all_params_ok = True
    for pname in PARAM_AUDIT_REPLAY_AUDIT_NAMES:
        pv = None
        for attempt in range(2):
            with runner.lock:
                adapter_a.request_param_read(pname)
            p_deadline = time.monotonic() + 2.5
            while time.monotonic() < p_deadline:
                with runner.lock:
                    adapter_a.poll()
                    cand = adapter_a.param_value(pname)
                if cand is not None:
                    pv = cand
                    break
                time.sleep(0.05)
            if pv is not None:
                break
        lo, hi = audited_expected[pname]
        ok = (
            pv is not None
            and pv.param_type in PARAM_AUDIT_REPLAY_VALID_TYPES
            and pv.param_count > 0
            and lo <= pv.param_value <= hi
        )
        if ok and pv is not None:
            audited_live[pname] = {
                "value": round(pv.param_value, 4),
                "type": pv.param_type,
                "index": pv.param_index,
                "count": pv.param_count,
            }
        else:
            all_params_ok = False
    obs.audited_param_count = len(audited_live)
    obs.audited_params_ok = all_params_ok and len(audited_live) == len(
        PARAM_AUDIT_REPLAY_AUDIT_NAMES
    )

    # Also verify index-based PARAM_REQUEST_READ(param_index=0) on serial1.
    with runner.lock:
        adapter_a.request_param_read(param_index=0)
    idx_deadline = time.monotonic() + 3.0
    while time.monotonic() < idx_deadline:
        with runner.lock:
            adapter_a.poll()
            pvals = adapter_a.param_values()
        if any(p.param_index == 0 for p in pvals.values()):
            obs.param_index_read_ok = True
            break
        time.sleep(0.05)

    # Phase 2: Wait for fresh ground VFR_HUD, POWER_STATUS, and ON_GROUND EXTENDED_SYS_STATE.
    base_deadline = time.monotonic() + 10.0
    while time.monotonic() < base_deadline:
        with runner.lock:
            adapter_a.poll()
            hud = adapter_a.vfr_hud()
            hud_fresh = adapter_a.vfr_hud_fresh()
            ps = adapter_a.power_status()
            ps_fresh = adapter_a.power_status_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        if hud is not None and hud_fresh:
            obs.vfr_hud_received = True
        if ps is not None and ps_fresh and ps.vcc_v is not None:
            obs.power_status_received = True
            obs.board_voltage_v = ps.vcc_v
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if obs.ground_landed_state_seen and obs.vfr_hud_received and obs.power_status_received:
            break
        time.sleep(0.1)

    # Phase 3: Checked arming + GUIDED takeoff to ~5 m hover.
    runner.guided()
    rc.neutral = True
    rc_wait = time.monotonic() + 5.0
    while time.monotonic() < rc_wait:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="param_audit_replay")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("par_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            hud = adapter_a.vfr_hud()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if hud is not None and hud.throttle_pct > 0 and 0 <= hud.heading_deg <= 360:
            obs.vfr_hud_airborne_throttle_ok = True
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if obs.in_air_landed_state_seen and obs.vfr_hud_airborne_throttle_ok:
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.hover_speed_mps = 1.0
    wide_env = SafetyEnvelope(
        max_radius_m=500.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        home_en=(home_pose.east, home_pose.north),
    )

    main_sup = SafetySupervisor(
        wide_env,
        require_gps_3d_fix=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )
    live_step_schedule: list[tuple[float, Command]] = []

    def _supervised_step(cmd: Command) -> tuple[object, list[tuple[float, bytes, dict[str, object]]]]:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = main_sup.step_adapter(adapter_a, cmd, now=adapter_a.now())
            frames_out = runner.id84_since(mark)
            snap = recorder.frames()
            step_t = snap[-1].t_s if snap else 0.0
            live_step_schedule.append((step_t, cmd))
            # Guarantee strictly larger capture timestamp for any later background Poller batch.
            time.sleep(0.002)
            return safe, frames_out

    # Baseline healthy pass + board-voltage bracket (4.5 V pass vs 5.2 V clamp -> board_voltage_low).
    safe_base, base_frames = _supervised_step(Command(0.0, 0.4, 0.0))
    if (
        not safe_base.clamped
        and not safe_base.kill_latched
        and abs(safe_base.command.forward - 0.4) <= 1e-6
        and bool(base_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in base_frames)
    ):
        obs.baseline_supervised_pass = True

    with runner.lock:
        pwr_pass_sup = SafetySupervisor(wide_env, min_board_voltage_v=4.5)
        pwr_clamp_sup = SafetySupervisor(wide_env, min_board_voltage_v=5.2)
        s_pp = pwr_pass_sup.step_adapter(adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now())
        mark_pc = len(transport.sent_log)
        s_pc = pwr_clamp_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        pc_frames = runner.id84_since(mark_pc)
        if not s_pp.clamped and abs(s_pp.command.forward - 0.3) <= 1e-6:
            obs.board_voltage_pass_ok = True
        if (
            s_pc.clamped
            and s_pc.command == Command(0.0, 0.0, 0.0)
            and "board_voltage_low" in s_pc.reasons
            and bool(pc_frames)
            and all(runner.all_zero(f) for _s, _d, f in pc_frames)
        ):
            obs.board_voltage_clamp_ok = True

    # Phase 4A: Live SIM_GPS_NUMSATS=7 probe (keeps EKF3 healthy >= 6 while triggering min_gps_satellites=8).
    sats_low_val = runner.set_param(
        "SIM_GPS_NUMSATS", float(PARAM_AUDIT_REPLAY_LOW_SATS), PARAM_TYPE_INT8
    )
    obs.sim_gps_numsats_set = (
        sats_low_val is not None and abs(sats_low_val - PARAM_AUDIT_REPLAY_LOW_SATS) <= 0.1
    )
    sats_deadline = time.monotonic() + 8.0
    while time.monotonic() < sats_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.satellites_visible <= PARAM_AUDIT_REPLAY_LOW_SATS:
            obs.sats_low_observed = gps_now.satellites_visible
            break
        time.sleep(0.1)
    s_sats_low, sats_low_frames = _supervised_step(Command(0.1, 0.5, 0.0))
    if (
        s_sats_low.clamped
        and s_sats_low.command == Command(0.0, 0.0, 0.0)
        and "gps_satellites_low" in s_sats_low.reasons
        and bool(sats_low_frames)
        and all(runner.all_zero(f) for _s, _d, f in sats_low_frames)
    ):
        obs.sats_low_clamped = True

    sats_rest_val = runner.set_param(
        "SIM_GPS_NUMSATS", float(PARAM_AUDIT_REPLAY_NOMINAL_SATS), PARAM_TYPE_INT8
    )
    obs.sim_gps_numsats_restored = (
        sats_rest_val is not None and abs(sats_rest_val - PARAM_AUDIT_REPLAY_NOMINAL_SATS) <= 0.1
    )
    sats_ok_deadline = time.monotonic() + 8.0
    while time.monotonic() < sats_ok_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.satellites_visible >= PARAM_AUDIT_REPLAY_NOMINAL_SATS:
            break
        time.sleep(0.1)
    s_sats_ok, _ = _supervised_step(Command(0.0, 0.3, 0.0))
    if not s_sats_ok.clamped and abs(s_sats_ok.command.forward - 0.3) <= 1e-6:
        obs.sats_restored_passed = True

    # Phase 4B: Live SIM_GPS_ACC=3.5 probe (triggers max_gps_h_acc_m=1.5 -> gps_h_acc_high).
    acc_high_val = runner.set_param(
        "SIM_GPS_ACC", PARAM_AUDIT_REPLAY_HIGH_ACC_M, PARAM_TYPE_REAL32
    )
    obs.sim_gps_acc_set = (
        acc_high_val is not None and abs(acc_high_val - PARAM_AUDIT_REPLAY_HIGH_ACC_M) <= 0.1
    )
    acc_deadline = time.monotonic() + 8.0
    while time.monotonic() < acc_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and gps_now.h_acc_m >= 2.0:
            obs.h_acc_high_observed_m = gps_now.h_acc_m
            break
        time.sleep(0.1)
    s_acc_high, acc_high_frames = _supervised_step(Command(0.1, 0.5, 0.0))
    if (
        s_acc_high.clamped
        and s_acc_high.command == Command(0.0, 0.0, 0.0)
        and "gps_h_acc_high" in s_acc_high.reasons
        and bool(acc_high_frames)
        and all(runner.all_zero(f) for _s, _d, f in acc_high_frames)
    ):
        obs.h_acc_high_clamped = True

    acc_rest_val = runner.set_param(
        "SIM_GPS_ACC", PARAM_AUDIT_REPLAY_NOMINAL_ACC_M, PARAM_TYPE_REAL32
    )
    obs.sim_gps_acc_restored = (
        acc_rest_val is not None and abs(acc_rest_val - PARAM_AUDIT_REPLAY_NOMINAL_ACC_M) <= 0.05
    )
    acc_ok_deadline = time.monotonic() + 8.0
    while time.monotonic() < acc_ok_deadline:
        with runner.lock:
            adapter_a.poll()
            gps_now = adapter_a.gps_raw()
            fs = adapter_a.fence_status()
        _record_par_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if gps_now is not None and 0.0 < gps_now.h_acc_m <= 1.0:
            break
        time.sleep(0.1)
    s_acc_ok, _ = _supervised_step(Command(0.0, 0.3, 0.0))
    if not s_acc_ok.clamped and abs(s_acc_ok.command.forward - 0.3) <= 1e-6:
        obs.h_acc_restored_passed = True

    # Phase 4C: Live HDOP threshold bracket (2.0 passes, 1.0 clamps with gps_hdop_high against live ~1.21).
    with runner.lock:
        adapter_a.poll()
        gps_hdop_snap = adapter_a.gps_raw()
        obs.live_hdop_observed = None if gps_hdop_snap is None else gps_hdop_snap.eph_m
        hdop_pass_sup = SafetySupervisor(wide_env, max_gps_hdop=2.0)
        hdop_clamp_sup = SafetySupervisor(wide_env, max_gps_hdop=1.0)
        s_hp = hdop_pass_sup.step_adapter(adapter_a, Command(0.0, 0.3, 0.0), now=adapter_a.now())
        mark_hc = len(transport.sent_log)
        s_hc = hdop_clamp_sup.step_adapter(adapter_a, Command(0.0, 0.4, 0.0), now=adapter_a.now())
        hc_frames = runner.id84_since(mark_hc)
        if not s_hp.clamped and abs(s_hp.command.forward - 0.3) <= 1e-6:
            obs.hdop_pass_ok = True
        if (
            s_hc.clamped
            and s_hc.command == Command(0.0, 0.0, 0.0)
            and "gps_hdop_high" in s_hc.reasons
            and bool(hc_frames)
            and all(runner.all_zero(f) for _s, _d, f in hc_frames)
        ):
            obs.hdop_clamp_ok = True

    # Phase 5: RTL touchdown & persistent auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + PARAM_AUDIT_REPLAY_DISARM_LIMIT_S + 15.0
    disarm_hold_until: float | None = None
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap = adapter_a.autopilot_state()
            alt = adapter_a.altitude_m()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
            ap_texts = [st.text for st in adapter_a.status_texts()]
        if (
            ack_rtl is not None
            and ack_rtl.result == MAV_RESULT_ACCEPTED
            and ack_rtl.updated_s >= t_rtl_req
        ):
            obs.rtl_ack_accepted = True
        if ap is not None and ap.custom_mode == rtl_mode:
            obs.rtl_mode_adapter = True
        if ap is not None and obs.rtl_mode_adapter and not ap.armed:
            obs.adapter_disarmed = True
        if math.isfinite(alt):
            obs.min_altitude_m = min(obs.min_altitude_m, alt)
            obs.final_altitude_m = alt
        if ext is not None and ext.is_landing:
            obs.ext_state_landing_seen = True
        if ext is not None and ext.is_on_ground and obs.gcs_disarmed:
            obs.ext_state_on_ground_final = True
        for txt in ap_texts:
            if is_disarming_text(txt):
                obs.disarm_statustext_adapter = True
        _ingest_par_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_par_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
        if obs.gcs_disarmed and obs.adapter_disarmed and disarm_hold_until is None:
            disarm_hold_until = time.monotonic() + 1.5
        if disarm_hold_until is not None and time.monotonic() >= disarm_hold_until:
            break
        time.sleep(0.1)

    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and not obs.gcs_rtl_mode_exited
    with runner.lock:
        adapter_a.poll()
        ext_final = adapter_a.extended_sys_state()
        if ext_final is not None and ext_final.is_on_ground:
            obs.ext_state_on_ground_final = True
        obs.adapter_statustexts = [st.text for st in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        live_param_snapshots = adapter_a.param_values()
        captured_frames = recorder.frames()
        obs.captured_frame_count = len(captured_frames)
        obs.captured_frames_dropped = recorder.frames_dropped

    # Phase 6: Black-box JSON capture export, privacy stripping, strict reload & deterministic
    # offline ReplayTransport -> MavlinkAdapter -> SafetySupervisor parity verification.
    capture_json = dumps_capture_json(
        captured_frames,
        synthetic=True,
        metadata={"scenario": "param_audit_replay", "profile": report.profile},
    )
    reloaded_frames = loads_capture_json(capture_json)
    obs.capture_json_roundtrip_ok = reloaded_frames == captured_frames

    stripped_dict = export_capture_dict(
        captured_frames,
        synthetic=True,
        strip_global_position_frames=True,
    )
    obs.privacy_strip_ok = (
        stripped_dict["contains_global_position_frames"] is False
        and isinstance(stripped_dict["stripped_global_position_frames"], int)
        and stripped_dict["stripped_global_position_frames"] > 0
        and isinstance(stripped_dict["frame_count"], int)
        and stripped_dict["frame_count"] < len(captured_frames)
    )

    replay_transport = ReplayTransport(reloaded_frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = 1.0
    replay_sup = SafetySupervisor(
        wide_env,
        require_gps_3d_fix=True,
        min_gps_satellites=8,
        max_gps_hdop=2.0,
        max_gps_h_acc_m=1.5,
        min_board_voltage_v=4.5,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        record_decisions=True,
    )

    replay_min_sats: int | None = None
    replay_max_h_acc: float | None = None
    replay_saw_vfr = False
    replay_saw_pwr_5v = False

    def _observe_replay_state() -> None:
        nonlocal replay_min_sats, replay_max_h_acc, replay_saw_vfr, replay_saw_pwr_5v
        g = replay_adapter.gps_raw()
        if g is not None:
            if g.satellites_visible < 255:
                replay_min_sats = (
                    g.satellites_visible
                    if replay_min_sats is None
                    else min(replay_min_sats, g.satellites_visible)
                )
            if g.h_acc_m > 0.0:
                replay_max_h_acc = (
                    g.h_acc_m
                    if replay_max_h_acc is None
                    else max(replay_max_h_acc, g.h_acc_m)
                )
        if replay_adapter.vfr_hud() is not None:
            replay_saw_vfr = True
        p = replay_adapter.power_status()
        if p is not None and p.vcc_v is not None and abs(p.vcc_v - 5.0) <= 0.15:
            replay_saw_pwr_5v = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_replay_state()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_replay_state()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_replay_state()

    replay_param_snapshots = replay_adapter.param_values()
    obs.replay_params_matched = all(
        pname in live_param_snapshots
        and pname in replay_param_snapshots
        and abs(
            replay_param_snapshots[pname].param_value - live_param_snapshots[pname].param_value
        )
        <= 1e-5
        and replay_param_snapshots[pname].param_type == live_param_snapshots[pname].param_type
        for pname in PARAM_AUDIT_REPLAY_AUDIT_NAMES
    )
    obs.replay_vfr_and_power_matched = replay_saw_vfr and replay_saw_pwr_5v
    obs.replay_degraded_gnss_observed = (
        replay_min_sats is not None
        and replay_min_sats <= PARAM_AUDIT_REPLAY_LOW_SATS
        and replay_max_h_acc is not None
        and replay_max_h_acc >= 2.0
    )
    obs.replay_framing_errors = replay_adapter.framing_error_count
    replay_ap = replay_adapter.autopilot_state()
    obs.replay_disarmed_final = replay_ap is not None and not replay_ap.armed

    live_audit = main_sup.audit_summary(include_decisions=True)
    replay_audit = replay_sup.audit_summary(include_decisions=True)
    # Strict allow_nan=False serialization and zero-lat/lon privacy invariant on both audits.
    json.dumps(live_audit, allow_nan=False)
    json.dumps(replay_audit, allow_nan=False)
    forbidden_keys = {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
    obs.audit_privacy_no_lat_lon = not (
        (_collect_dict_keys(live_audit) | _collect_dict_keys(replay_audit)) & forbidden_keys
    )
    obs.replay_audit_parity_exact = param_audit_replay_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )
    if obs.disarm_s is not None:
        report.timing("par_auto_disarm_s", obs.disarm_s)
    report.metric("par_audited_params", audited_live)
    report.metric("par_board_voltage_v", obs.board_voltage_v)
    report.metric("par_sats_low_observed", obs.sats_low_observed)
    report.metric("par_h_acc_high_observed_m", obs.h_acc_high_observed_m)
    report.metric("par_live_hdop_observed", obs.live_hdop_observed)
    report.metric("par_captured_frame_count", obs.captured_frame_count)
    report.metric("par_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("par_stripped_global_pos_frames", stripped_dict["stripped_global_position_frames"])
    report.metric("par_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("par_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("par_replay_min_sats", replay_min_sats)
    report.metric("par_replay_max_h_acc_m", replay_max_h_acc)
    report.metric("par_replay_framing_errors", obs.replay_framing_errors)
    report.metric("par_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("par_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("par_statustexts", obs.statustexts[-25:])
    report.metric("par_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        write_param_audit_replay_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            capture_out=capture_out,
            capture_strip_global=capture_strip_global,
            audit_out=audit_out,
        )
        if capture_out is not None:
            report.paths["capture_out"] = str(Path(capture_out).resolve())
        if audit_out is not None:
            report.paths["audit_out"] = str(Path(audit_out).resolve())
    report.require(
        "par_response_complete", evaluate_param_audit_replay_observation(report, obs)
    )


def _record_pta_fence_status(
    obs: PilotTakeoverActuatorObservation,
    messages: list[object],
    *,
    target_system: int,
    fence_status: object | None = None,
) -> None:
    if fence_status is not None and getattr(fence_status, "breach_status", 0) != 0:
        obs.no_fence_breach = False
    for msg in messages:
        if (
            msg.get_srcSystem() != target_system
            or msg.get_srcComponent() != AUTOPILOT_COMPONENT
        ):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False


def _ingest_pta_rtl_messages(
    obs: PilotTakeoverActuatorObservation,
    messages: list[object],
    *,
    target_system: int,
    rtl_custom_mode: int,
    t0: float,
) -> None:
    for msg in messages:
        if not _is_autopilot_msg(msg, target_system):
            continue
        kind = msg.get_type()
        if kind == "FENCE_STATUS":
            if int(getattr(msg, "breach_status", 0)) != 0:
                obs.no_fence_breach = False
        elif kind == "STATUSTEXT":
            text = str(getattr(msg, "text", ""))
            if text:
                obs.statustexts.append(text)
            if is_fence_breach_text(text):
                obs.no_fence_breach = False
            if "sim hit ground" in text.lower():
                obs.sim_hit_ground = True
            if is_disarming_text(text):
                obs.disarm_statustext_gcs = True
        elif kind == "HEARTBEAT":
            cm = int(getattr(msg, "custom_mode", -1))
            armed = bool(int(getattr(msg, "base_mode", 0)) & MAV_MODE_FLAG_SAFETY_ARMED)
            obs.armed_last = armed
            if cm == rtl_custom_mode:
                obs.rtl_mode_gcs = True
            elif obs.rtl_mode_gcs and armed:
                obs.gcs_rtl_mode_exited = True
            if obs.rtl_mode_gcs and not armed:
                if not obs.gcs_disarmed:
                    obs.disarm_s = round(time.monotonic() - t0, 3)
                obs.gcs_disarmed = True
            elif obs.gcs_disarmed and armed:
                obs.gcs_rearmed_after_disarm = True
                obs.gcs_disarmed = False


def run_pilot_takeover_actuator_phase(
    runner: Runner,
    report: Report,
    adapter_a: MavlinkAdapter,
    transport: AltitudeRefreshTransport,
    recorder: RecordingTransport,
    master,
    rc: RcSender,
    *,
    framing_errors_before: int,
    capture_out: Path | None = None,
    capture_strip_global: bool = False,
    audit_out: Path | None = None,
) -> None:
    """Scenario #18: 29-msg firmware/nav/clock/servo telemetry, live FLTMODE_CH 5 pilot takeover,
    motor saturation gating via SIM_ENGINE_FAIL/MUL, and offline ReplayTransport audit parity."""
    obs = PilotTakeoverActuatorObservation()
    profile = resolve_profile(report.profile)
    modes = master.mode_mapping()
    guided_mode = modes.get("GUIDED")
    loiter_mode = modes.get("LOITER")
    rtl_mode = modes.get("RTL")
    obs.modes_available = (
        guided_mode is not None and loiter_mode is not None and rtl_mode is not None
    )
    report.require("pta_modes_available", obs.modes_available, str(modes))
    assert guided_mode is not None and loiter_mode is not None and rtl_mode is not None
    obs.guided_custom_mode = guided_mode
    obs.loiter_custom_mode = loiter_mode
    obs.rtl_custom_mode = rtl_mode

    # Clear startup boot fragments from recorder so capture starts cleanly after startup_fresh.
    with runner.lock:
        recorder.clear()

    # Phase 1: Request AUTOPILOT_VERSION (148) via MAV_CMD_REQUEST_MESSAGE and explicit
    # intervals for NAV_CONTROLLER_OUTPUT (62), SYSTEM_TIME (2), and EXTENDED_SYS_STATE (245).
    # SR1_EXTRA2 and SR1_EXTRA3 remain absent (0); SERVO_OUTPUT_RAW (36) streams via SR1_RC_CHAN.
    for _attempt in range(2):
        with runner.lock:
            adapter_a.request_message(MSG_AUTOPILOT_VERSION)
        av_deadline = time.monotonic() + 3.0
        while time.monotonic() < av_deadline:
            with runner.lock:
                adapter_a.poll()
                av_now = adapter_a.autopilot_version()
            if av_now is not None:
                break
            time.sleep(0.05)
        if adapter_a.autopilot_version() is not None:
            break

    with runner.lock:
        av = adapter_a.autopilot_version()
    if av is not None:
        obs.autopilot_version_received = True
        obs.firmware_version_matched = (
            (av.fw_major, av.fw_minor, av.fw_patch) == profile.expected_fw_version
        )
        obs.firmware_custom_hash_matched = av.flight_custom_version_ascii == profile.commit[:8]
        obs.firmware_capabilities_ok = av.has_capabilities(PILOT_TAKEOVER_REQUIRED_CAPS)
        report.metric(
            "pta_autopilot_version",
            {
                "fw_version": av.fw_version_str,
                "fw_type": av.fw_type,
                "custom_ascii": av.flight_custom_version_ascii,
                "capabilities": av.capabilities,
            },
        )

    all_acks = True
    for msgid, interval_us in (
        (MSG_NAV_CONTROLLER_OUTPUT, PILOT_TAKEOVER_NAV_INTERVAL_US),
        (MSG_SYSTEM_TIME, PILOT_TAKEOVER_SYSTIME_INTERVAL_US),
        (MSG_EXTENDED_SYS_STATE, EXTENDED_SYS_STATE_INTERVAL_US),
    ):
        with runner.lock:
            prev_ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            t_req = adapter_a.now()
            adapter_a.request_message_interval(msgid, interval_us)
        acked = False
        ack_deadline = time.monotonic() + 4.0
        while time.monotonic() < ack_deadline:
            with runner.lock:
                adapter_a.poll()
                ack = adapter_a.last_command_ack(command=MAV_CMD_SET_MESSAGE_INTERVAL)
            if (
                ack is not None
                and ack is not prev_ack
                and ack.result == MAV_RESULT_ACCEPTED
                and ack.target_system in (0, 1)
                and ack.target_component in (0, 190)
                and ack.updated_s >= t_req
            ):
                acked = True
                break
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system
            )
            time.sleep(0.05)
        if not acked:
            all_acks = False
    obs.interval_acks_accepted = all_acks

    # Wait for live SERVO_OUTPUT_RAW (36), NAV_CONTROLLER_OUTPUT (62), monotonic SYSTEM_TIME (2)
    # advancing across >= 2 ticks, and ON_GROUND EXTENDED_SYS_STATE (245).
    first_boot_ms: int | None = None
    stream_deadline = time.monotonic() + 10.0
    while time.monotonic() < stream_deadline:
        with runner.lock:
            adapter_a.poll()
            so = adapter_a.servo_output_raw()
            so_fresh = adapter_a.servo_output_raw_fresh()
            nav = adapter_a.nav_controller_output()
            nav_fresh = adapter_a.nav_controller_output_fresh()
            st = adapter_a.system_time()
            st_fresh = adapter_a.system_time_fresh()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
        if so is not None and so_fresh:
            obs.servo_output_raw_received = True
        if nav is not None and nav_fresh:
            obs.nav_controller_output_received = True
        if st is not None and st_fresh:
            obs.system_time_received = True
            if first_boot_ms is None:
                first_boot_ms = st.time_boot_ms
            elif st.time_boot_ms > first_boot_ms:
                obs.system_time_monotonic_ok = True
            obs.system_time_rollback_count = st.rollback_count
            obs.system_time_max_rollback_ms = st.max_rollback_ms
        if ext is not None and ext.is_on_ground:
            obs.ground_landed_state_seen = True
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if (
            obs.servo_output_raw_received
            and obs.nav_controller_output_received
            and obs.system_time_monotonic_ok
            and obs.ground_landed_state_seen
        ):
            break
        time.sleep(0.1)

    # Phase 2: Checked arming + GUIDED takeoff with FLTMODE_CH 5 held at GUIDED (1500 us).
    rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
    runner.guided()
    rc.neutral = True
    rc_wait = time.monotonic() + 5.0
    while time.monotonic() < rc_wait:
        with runner.lock:
            channels = transport.last_rc_channels
        if channels is not None and channels[2] <= 1050:
            break
        time.sleep(0.05)
    time.sleep(0.5)
    arm_obs = FailsafeObservation(marker="pilot_takeover_actuator")
    arm_ack, armed_ok = runner.arm_checked(obs=arm_obs, phase="clear", timeout=15.0)
    rc.neutral = False
    obs.checked_arm_accepted = arm_ack == MAV_RESULT_ACCEPTED and armed_ok
    report.require("pta_checked_arm_required", obs.checked_arm_accepted, f"ack={arm_ack}")
    runner.takeoff()

    # Wait for IN_AIR hover and stabilized nominal motor PWM below saturation threshold.
    in_air_deadline = time.monotonic() + 10.0
    while time.monotonic() < in_air_deadline:
        with runner.lock:
            adapter_a.poll()
            ext = adapter_a.extended_sys_state()
            so = adapter_a.servo_output_raw()
            fs = adapter_a.fence_status()
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if ext is not None and ext.is_in_air:
            obs.in_air_landed_state_seen = True
        if (
            so is not None
            and max(so.servos[:4]) < PILOT_TAKEOVER_SATURATION_US
            and min(so.servos[:4]) >= 1100
        ):
            obs.nominal_hover_max_motor_us = max(so.servos[:4])
        if obs.in_air_landed_state_seen and obs.nominal_hover_max_motor_us is not None:
            break
        time.sleep(0.1)

    with runner.lock:
        home_pose = adapter_a.pose()
        adapter_a.hover_speed_mps = 1.0
    wide_env = SafetyEnvelope(
        max_radius_m=500.0,
        min_altitude_m=0.5,
        max_altitude_m=50.0,
        home_en=(home_pose.east, home_pose.north),
    )

    main_sup = SafetySupervisor(
        wide_env,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        max_servo_saturation_us=PILOT_TAKEOVER_SATURATION_US,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=PILOT_TAKEOVER_REQUIRED_CAPS,
        max_system_time_rollback_ms=0,
        record_decisions=True,
    )
    live_step_schedule: list[tuple[float, Command]] = []

    def _supervised_step(
        cmd: Command,
    ) -> tuple[object, list[tuple[float, bytes, dict[str, object]]]]:
        with runner.lock:
            mark = len(transport.sent_log)
            safe = main_sup.step_adapter(adapter_a, cmd, now=adapter_a.now())
            frames_out = runner.id84_since(mark)
            snap = recorder.frames()
            step_t = snap[-1].t_s if snap else 0.0
            live_step_schedule.append((step_t, cmd))
            time.sleep(0.002)
            return safe, frames_out

    try:
        # Phase 2A: Baseline GUIDED active follow passes cleanly.
        safe_base, base_frames = _supervised_step(Command(0.0, 0.4, 0.0))
        if (
            not safe_base.clamped
            and not safe_base.kill_latched
            and abs(safe_base.command.forward - 0.4) <= 1e-6
            and bool(base_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in base_frames)
        ):
            obs.baseline_guided_follow_pass = True

        # Phase 2B: Pilot flips RC ch 5 switch (FLTMODE1=LOITER, 1165 us) -> takeover!
        rc.mode_pwm = PILOT_TAKEOVER_PWM_LOITER
        loiter_deadline = time.monotonic() + 8.0
        while time.monotonic() < loiter_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            if ap_now is not None and ap_now.custom_mode == loiter_mode:
                obs.pilot_loiter_mode_adapter = True
            other_msgs: list[object] = []
            for msg in _drain_messages(master):
                if (
                    msg.get_type() == "HEARTBEAT"
                    and _is_autopilot_msg(msg, master.target_system)
                    and int(getattr(msg, "custom_mode", -1)) == loiter_mode
                ):
                    obs.pilot_loiter_mode_gcs = True
                else:
                    other_msgs.append(msg)
            _record_pta_fence_status(
                obs, other_msgs, target_system=master.target_system, fence_status=fs
            )
            if obs.pilot_loiter_mode_adapter and obs.pilot_loiter_mode_gcs:
                break
            time.sleep(0.05)

        # Drive companion follow commands while in pilot LOITER -> supervisor clamps to zero, zero fighting!
        takeover_clamps = 0
        fighting_seen = False
        for _ in range(3):
            s_loit, loit_frames = _supervised_step(Command(0.1, 0.5, 0.0))
            if (
                s_loit.clamped
                and s_loit.command == Command(0.0, 0.0, 0.0)
                and "autopilot_non_guided" in s_loit.reasons
            ):
                takeover_clamps += 1
            if not loit_frames or any(not runner.all_zero(f) for _s, _d, f in loit_frames):
                fighting_seen = True
            time.sleep(0.15)
        obs.pilot_takeover_clamped_zero = takeover_clamps == 3
        obs.pilot_takeover_zero_fighting = not fighting_seen

        # Phase 2C: Pilot flips RC ch 5 switch back to GUIDED (1500 us) -> clean resumption!
        rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
        guided_deadline = time.monotonic() + 8.0
        while time.monotonic() < guided_deadline:
            with runner.lock:
                adapter_a.poll()
                ap_now = adapter_a.autopilot_state()
                fs = adapter_a.fence_status()
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if ap_now is not None and ap_now.custom_mode == guided_mode:
                obs.pilot_return_guided_ok = True
                break
            time.sleep(0.05)

        s_resumed, resumed_frames = _supervised_step(Command(0.0, 0.35, 0.0))
        if (
            not s_resumed.clamped
            and not s_resumed.kill_latched
            and abs(s_resumed.command.forward - 0.35) <= 1e-6
            and bool(resumed_frames)
            and any(f["vx"] > 0.1 for _s, _d, f in resumed_frames)
        ):
            obs.post_takeover_follow_resumed = True

        # Phase 3: Motor degradation / actuator saturation via SIM_ENGINE_FAIL 0 + partial SIM_ENGINE_MUL.
        ef_val = runner.set_param(
            "SIM_ENGINE_FAIL", float(PILOT_TAKEOVER_ENGINE_FAIL_MOTOR), PARAM_TYPE_INT8
        )
        obs.sim_engine_fail_set = (
            ef_val is not None and abs(ef_val - PILOT_TAKEOVER_ENGINE_FAIL_MOTOR) <= 0.1
        )
        em_val = runner.set_param(
            "SIM_ENGINE_MUL", PILOT_TAKEOVER_ENGINE_MUL, PARAM_TYPE_REAL32
        )
        obs.sim_engine_mul_set = (
            em_val is not None and abs(em_val - PILOT_TAKEOVER_ENGINE_MUL) <= 0.05
        )
        sat_deadline = time.monotonic() + 10.0
        while time.monotonic() < sat_deadline:
            with runner.lock:
                adapter_a.poll()
                so_now = adapter_a.servo_output_raw()
                fs = adapter_a.fence_status()
            _record_pta_fence_status(
                obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
            )
            if so_now is not None:
                m1 = so_now.servos[0]
                if obs.saturated_motor1_peak_us is None or m1 > obs.saturated_motor1_peak_us:
                    obs.saturated_motor1_peak_us = m1
                if m1 >= PILOT_TAKEOVER_SATURATION_US:
                    break
            time.sleep(0.05)

        s_sat, sat_frames = _supervised_step(Command(0.1, 0.5, 0.0))
        if (
            s_sat.clamped
            and s_sat.command == Command(0.0, 0.0, 0.0)
            and "servo_output_saturated" in s_sat.reasons
            and bool(sat_frames)
            and all(runner.all_zero(f) for _s, _d, f in sat_frames)
        ):
            obs.servo_saturation_clamped = True
    finally:
        rc.mode_pwm = PILOT_TAKEOVER_PWM_GUIDED
        em_rest = runner.set_param("SIM_ENGINE_MUL", 1.0, PARAM_TYPE_REAL32)
        obs.sim_engine_mul_restored = em_rest is not None and abs(em_rest - 1.0) <= 0.05

    # Wait for motor 1 PWM to settle back below saturation threshold, then resume follow cleanly.
    rec_deadline = time.monotonic() + 10.0
    while time.monotonic() < rec_deadline:
        with runner.lock:
            adapter_a.poll()
            so_now = adapter_a.servo_output_raw()
            fs = adapter_a.fence_status()
        _record_pta_fence_status(
            obs, _drain_messages(master), target_system=master.target_system, fence_status=fs
        )
        if so_now is not None and max(so_now.servos[:4]) < PILOT_TAKEOVER_SATURATION_US:
            obs.post_recovery_motor1_us = so_now.servos[0]
            break
        time.sleep(0.05)

    s_rec, rec_frames = _supervised_step(Command(0.0, 0.3, 0.0))
    if (
        not s_rec.clamped
        and not s_rec.kill_latched
        and abs(s_rec.command.forward - 0.3) <= 1e-6
        and bool(rec_frames)
        and any(f["vx"] > 0.1 for _s, _d, f in rec_frames)
    ):
        obs.post_recovery_follow_passed = True

    # Phase 3B: RTL touchdown & persistent auto-disarm with zero fence breach.
    with runner.lock:
        obs.altitude_before_rtl_m = adapter_a.altitude_m()
        t_rtl_req = adapter_a.now()
        adapter_a.request_return_to_launch()
    t_rtl_wall = time.monotonic()
    rtl_deadline = t_rtl_wall + PILOT_TAKEOVER_DISARM_LIMIT_S + 15.0
    disarm_hold_until: float | None = None
    while time.monotonic() < rtl_deadline:
        with runner.lock:
            adapter_a.poll()
            ack_rtl = adapter_a.last_command_ack(command=MAV_CMD_NAV_RETURN_TO_LAUNCH)
            ap = adapter_a.autopilot_state()
            alt = adapter_a.altitude_m()
            ext = adapter_a.extended_sys_state()
            fs = adapter_a.fence_status()
            st = adapter_a.system_time()
            ap_texts = [s.text for s in adapter_a.status_texts()]
        if st is not None:
            obs.system_time_rollback_count = st.rollback_count
            obs.system_time_max_rollback_ms = st.max_rollback_ms
        if (
            ack_rtl is not None
            and ack_rtl.result == MAV_RESULT_ACCEPTED
            and ack_rtl.updated_s >= t_rtl_req
        ):
            obs.rtl_ack_accepted = True
        if ap is not None and ap.custom_mode == rtl_mode:
            obs.rtl_mode_adapter = True
        if ap is not None and obs.rtl_mode_adapter and not ap.armed:
            obs.adapter_disarmed = True
        if math.isfinite(alt):
            obs.min_altitude_m = min(obs.min_altitude_m, alt)
            obs.final_altitude_m = alt
        if ext is not None and ext.is_landing:
            obs.ext_state_landing_seen = True
        if ext is not None and ext.is_on_ground and obs.gcs_disarmed:
            obs.ext_state_on_ground_final = True
        for txt in ap_texts:
            if is_disarming_text(txt):
                obs.disarm_statustext_adapter = True
        _ingest_pta_rtl_messages(
            obs,
            _drain_messages(master),
            target_system=master.target_system,
            rtl_custom_mode=rtl_mode,
            t0=t_rtl_wall,
        )
        _record_pta_fence_status(obs, [], target_system=master.target_system, fence_status=fs)
        if obs.gcs_disarmed and obs.adapter_disarmed and disarm_hold_until is None:
            disarm_hold_until = time.monotonic() + 1.5
        if disarm_hold_until is not None and time.monotonic() >= disarm_hold_until:
            break
        time.sleep(0.1)

    obs.rtl_mode_stays_rtl = obs.rtl_mode_gcs and not obs.gcs_rtl_mode_exited
    with runner.lock:
        adapter_a.poll()
        ext_final = adapter_a.extended_sys_state()
        if ext_final is not None and ext_final.is_on_ground:
            obs.ext_state_on_ground_final = True
        st_final = adapter_a.system_time()
        if st_final is not None:
            obs.system_time_rollback_count = st_final.rollback_count
            obs.system_time_max_rollback_ms = st_final.max_rollback_ms
        obs.adapter_statustexts = [s.text for s in adapter_a.status_texts()]
        obs.adapter_framing_errors_delta = adapter_a.framing_error_count - framing_errors_before
        obs.adapter_unknown_msgid_count = adapter_a.unknown_msgid_count
        obs.adapter_decode_counter_consistent = (
            adapter_a.decode_error_count
            == adapter_a.unknown_msgid_count
            + adapter_a.framing_error_count
            + adapter_a.signature_error_count
        )
        captured_frames = recorder.frames()
        obs.captured_frame_count = len(captured_frames)
        obs.captured_frames_dropped = recorder.frames_dropped

    # Phase 4: Black-box RecordingTransport -> dumps_capture_json -> loads_capture_envelope ->
    # privacy strip check (keep 36 & 62, drop 148 & 2 & geo) -> exact ReplayTransport audit parity.
    capture_json = dumps_capture_json(
        captured_frames,
        synthetic=True,
        metadata={"scenario": "pilot_takeover_actuator", "profile": report.profile},
    )
    envelope = loads_capture_envelope(capture_json)
    obs.capture_envelope_roundtrip_ok = (
        envelope.frames == captured_frames
        and envelope.synthetic is True
        and envelope.metadata.get("scenario") == "pilot_takeover_actuator"
    )

    filtered = filter_capture_frames_for_strip(captured_frames)
    kept_msgids: set[int] = set()
    for kf in filtered.kept_frames:
        for pkt in iter_wire_packets(kf.data):
            if pkt.msgid is not None:
                kept_msgids.add(pkt.msgid)
    obs.privacy_strip_policy_ok = (
        MSG_SERVO_OUTPUT_RAW in kept_msgids
        and MSG_NAV_CONTROLLER_OUTPUT in kept_msgids
        and MSG_AUTOPILOT_VERSION not in kept_msgids
        and MSG_SYSTEM_TIME not in kept_msgids
        and filtered.stripped_global_position_frames > 0
        and filtered.stripped_unallowlisted_or_malformed_frames > 0
    )

    replay_transport = ReplayTransport(envelope.frames)
    replay_args = dict(adapter_arguments())
    replay_args["clock"] = replay_transport.now
    replay_args["heartbeat_interval_s"] = None
    replay_adapter = MavlinkAdapter(replay_transport, **replay_args)
    replay_adapter.hover_speed_mps = 1.0
    replay_sup = SafetySupervisor(
        wide_env,
        suppress_non_guided=True,
        guided_custom_mode=guided_mode,
        max_servo_saturation_us=PILOT_TAKEOVER_SATURATION_US,
        max_saturated_motors=1,
        servo_motor_channels=4,
        require_firmware_capabilities=PILOT_TAKEOVER_REQUIRED_CAPS,
        max_system_time_rollback_ms=0,
        record_decisions=True,
    )

    replay_peak_m1 = 0
    replay_saw_nav = False
    replay_saw_loiter = False

    def _observe_pta_replay() -> None:
        nonlocal replay_peak_m1, replay_saw_nav, replay_saw_loiter
        so_r = replay_adapter.servo_output_raw()
        if so_r is not None and so_r.servos[0] > replay_peak_m1:
            replay_peak_m1 = so_r.servos[0]
        if replay_adapter.nav_controller_output() is not None:
            replay_saw_nav = True
        ap_r = replay_adapter.autopilot_state()
        if ap_r is not None and ap_r.custom_mode == loiter_mode:
            replay_saw_loiter = True

    for step_t, cmd in live_step_schedule:
        while (
            replay_transport.next_inbound_t_s is not None
            and replay_transport.next_inbound_t_s <= step_t
        ):
            replay_transport.advance_to(replay_transport.next_inbound_t_s)
            replay_adapter.poll(max_datagrams=4096)
            _observe_pta_replay()
        if step_t > replay_transport.now():
            replay_transport.advance_to(step_t)
        replay_sup.step_adapter(replay_adapter, cmd, now=replay_transport.now())
        _observe_pta_replay()

    while not replay_transport.exhausted:
        nxt = replay_transport.next_inbound_t_s
        assert nxt is not None
        if nxt > replay_transport.now():
            replay_transport.advance_to(nxt)
        replay_adapter.poll(max_datagrams=4096)
        _observe_pta_replay()

    replay_av = replay_adapter.autopilot_version()
    replay_st = replay_adapter.system_time()
    obs.replay_telemetry_parity_ok = (
        replay_av is not None
        and (replay_av.fw_major, replay_av.fw_minor, replay_av.fw_patch)
        == profile.expected_fw_version
        and replay_av.has_capabilities(PILOT_TAKEOVER_REQUIRED_CAPS)
        and replay_st is not None
        and replay_st.rollback_count == 0
        and replay_saw_nav
        and replay_saw_loiter
        and replay_peak_m1 >= PILOT_TAKEOVER_SATURATION_US
    )
    obs.replay_framing_errors = replay_adapter.framing_error_count
    replay_ap = replay_adapter.autopilot_state()
    obs.replay_disarmed_final = replay_ap is not None and not replay_ap.armed

    live_audit = main_sup.audit_summary(include_decisions=True)
    replay_audit = replay_sup.audit_summary(include_decisions=True)
    json.dumps(live_audit, allow_nan=False)
    json.dumps(replay_audit, allow_nan=False)
    forbidden_keys = {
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
    obs.audit_privacy_clean = not (
        (_collect_dict_keys(live_audit) | _collect_dict_keys(replay_audit)) & forbidden_keys
    )
    obs.replay_audit_parity_exact = pilot_takeover_actuator_decisions_match(
        live_audit, replay_audit, len(live_step_schedule)
    )

    if obs.disarm_s is not None:
        report.timing("pta_auto_disarm_s", obs.disarm_s)
    report.metric("pta_nominal_hover_max_motor_us", obs.nominal_hover_max_motor_us)
    report.metric("pta_saturated_motor1_peak_us", obs.saturated_motor1_peak_us)
    report.metric("pta_post_recovery_motor1_us", obs.post_recovery_motor1_us)
    report.metric("pta_replay_peak_m1_us", replay_peak_m1)
    report.metric("pta_captured_frame_count", obs.captured_frame_count)
    report.metric("pta_captured_frames_dropped", obs.captured_frames_dropped)
    report.metric("pta_stripped_global_pos_frames", filtered.stripped_global_position_frames)
    report.metric("pta_live_audit_summary", main_sup.audit_summary(include_decisions=False))
    report.metric("pta_replay_audit_summary", replay_sup.audit_summary(include_decisions=False))
    report.metric("pta_framing_errors_delta", obs.adapter_framing_errors_delta)
    report.metric("pta_unknown_msgid_count", obs.adapter_unknown_msgid_count)
    report.metric("pta_statustexts", obs.statustexts[-25:])
    report.metric("pta_adapter_statustexts", obs.adapter_statustexts[-25:])
    if capture_out is not None or audit_out is not None:
        write_param_audit_replay_exports(
            captured_frames=captured_frames,
            live_audit=live_audit,
            live_step_schedule=live_step_schedule,
            profile=report.profile,
            scenario="pilot_takeover_actuator",
            capture_out=capture_out,
            capture_strip_global=capture_strip_global,
            audit_out=audit_out,
        )
        if capture_out is not None:
            report.paths["capture_out"] = str(Path(capture_out).resolve())
        if audit_out is not None:
            report.paths["audit_out"] = str(Path(audit_out).resolve())
    report.require(
        "pta_response_complete", evaluate_pilot_takeover_actuator_observation(report, obs)
    )


def finish_adapter_a(
    report: Report, poller: Poller, adapter: MavlinkAdapter, transport: AltitudeRefreshTransport
) -> None:
    """Stop the poller before closing so transport error checks cannot race close."""
    poller.stop()
    report.check("poller_a_error_none", poller.error is None, poller.error)
    adapter.close()
    adapter.close()
    report.check("a_close_idempotent", adapter.link_state == "closed")
    report.check("a_closed_send_raises", _send_raises(adapter))
    report.check("transport_errors_zero", transport.transport_errors == 0, transport.transport_errors)
    report.check(
        "outbound_decode_failures_zero",
        transport.outbound_decode_failures == 0,
        transport.outbound_decode_failures,
    )
    report.check(
        "known_decode_failures_final_zero",
        transport.known_decode_failures == 0,
        transport.known_decode_failures,
    )
    report.metric("transport_errors", transport.transport_errors)
    report.metric("source_rejected", transport.source_rejected)
    report.metric("adapter_a_frames", adapter.frames_decoded)
    report.metric("adapter_a_decode_errors_final", adapter.decode_error_count)
    report.metric("synthetic_altitudes", transport.synthetic_altitudes)
    report.metric("known_decode_failures", transport.known_decode_failures)
    report.metric("unknown_frames_final", transport.unknown_frames)
    report.metric("outbound_decode_failures", transport.outbound_decode_failures)


def verify_profile_pins(
    report: Report,
    profile: SitlProfile,
    *,
    head: str,
    tag: str,
    digest: str,
    allow_other: bool,
) -> None:
    """Verify source commit/tag and binary SHA-256 against the active SITL profile."""
    report.preflight["profile"] = profile.name
    report.preflight["source_commit"] = head
    report.preflight["source_tag"] = tag
    report.preflight["source_commit_expected"] = profile.commit
    report.preflight["source_tag_expected"] = profile.tag
    report.preflight["fence_breach_type_in_statustext"] = profile.fence_breach_type_in_statustext
    report.preflight["fence_clear_statustext"] = profile.fence_clear_statustext
    source_ok = head == profile.commit and tag == profile.tag
    report.check(
        "preflight_source_pin",
        source_ok,
        f"{head or 'none'} / {tag or 'none'} != {profile.commit} / {profile.tag}",
    )
    if not source_ok:
        if allow_other:
            report.non_fatal.add("preflight_source_pin")
            report.note("source pin mismatch allowed by FOLLOW_ME_SITL_ALLOW_OTHER=1")
        else:
            report.require("preflight_source_pin_fatal", False, "source commit/tag mismatch")

    report.preflight["binary_sha256"] = digest
    report.preflight["binary_sha256_expected"] = profile.sha256
    hash_ok = digest == profile.sha256
    report.check("preflight_binary_hash_match", hash_ok, digest or "missing")
    if not hash_ok:
        if allow_other:
            report.non_fatal.add("preflight_binary_hash_match")
            report.note("binary hash mismatch allowed by FOLLOW_ME_SITL_ALLOW_OTHER=1")
        else:
            report.require("preflight_binary_hash_fatal", False, "binary SHA-256 mismatch")


def run(report: Report, args: argparse.Namespace, temp: Path) -> None:
    profile = resolve_profile(getattr(args, "profile", None))
    report.profile = profile.name
    report.scenario = args.scenario
    report.report_path.parent.mkdir(parents=True, exist_ok=True)
    report.paths["report"] = str(report.report_path)
    report.paths["sitl_stdout"] = str(temp / "sitl.stdout.log")
    report.paths["sitl_stderr"] = str(temp / "sitl.stderr.log")
    report.paths["sitl_log"] = str(temp / "sitl.stderr.log")
    print(f"TEMP_DIR={temp}", flush=True)
    print(f"REPORT_PATH={report.report_path}", flush=True)
    print(f"SITL_LOG={report.paths['sitl_log']}", flush=True)
    print(f"SITL_STDOUT={report.paths['sitl_stdout']}", flush=True)
    print(f"SITL_STDERR={report.paths['sitl_stderr']}", flush=True)

    allow_other = ALLOW_OTHER or os.environ.get("FOLLOW_ME_SITL_ALLOW_OTHER") == "1"
    _root, venv, ardupilot_root, binary = resolve_sitl_paths(profile)
    report.preflight.update(
        {
            "profile": profile.name,
            "ardupilot_root": str(ardupilot_root),
            "binary": str(binary),
            "venv": str(venv),
            "python": sys.executable,
            "pymavlink": getattr(pymavlink, "__version__", "unknown"),
            "pymavlink_expected": PINNED_PYMAVLINK,
            "source_commit_expected": profile.commit,
            "source_tag_expected": profile.tag,
            "binary_sha256_expected": profile.sha256,
            "fence_breach_type_in_statustext": profile.fence_breach_type_in_statustext,
            "fence_clear_statustext": profile.fence_clear_statustext,
            "adapter_component_id": adapter_arguments()["component_id"],
            "synthetic_compid": SYNTHETIC_ALTITUDE_COMPID,
            "platform": platform.platform(),
            "allow_other_source": allow_other,
            "pgrep": shutil.which("pgrep") or "",
        }
    )
    report.env = {
        "FOLLOW_ME_SITL": os.environ.get("FOLLOW_ME_SITL"),
        "FOLLOW_ME_SITL_PROFILE": os.environ.get("FOLLOW_ME_SITL_PROFILE"),
        "FOLLOW_ME_SITL_ROOT": os.environ.get("FOLLOW_ME_SITL_ROOT"),
        "FOLLOW_ME_SITL_VENV": os.environ.get("FOLLOW_ME_SITL_VENV"),
        "ARDUPILOT_ROOT": os.environ.get("ARDUPILOT_ROOT"),
        "PYTHONPATH": os.environ.get("PYTHONPATH"),
        "python": sys.version,
    }

    report.require("posix", os.name == "posix")
    if not report.preflight["pgrep"]:
        report.note("pgrep missing; process-name cleanup checks are best-effort")
    installed_pymavlink = getattr(pymavlink, "__version__", "unknown")
    report.require("pymavlink_exact_version", installed_pymavlink == PINNED_PYMAVLINK, installed_pymavlink)
    report.require("ardupilot_root_exists", ardupilot_root.is_dir(), str(ardupilot_root))
    report.require("binary_exists", binary.is_file() and os.access(binary, os.X_OK), str(binary))
    report.require("sitl_venv_python", (venv / "bin" / "python").is_file())

    if (ardupilot_root / ".git").exists():
        head = subprocess.run(
            ["git", "-C", str(ardupilot_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        tag = subprocess.run(
            ["git", "-C", str(ardupilot_root), "describe", "--tags", "--exact-match"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    else:
        head, tag = "", ""
    digest = hashlib.sha256(binary.read_bytes()).hexdigest() if binary.is_file() else ""
    verify_profile_pins(
        report,
        profile,
        head=head,
        tag=tag,
        digest=digest,
        allow_other=allow_other,
    )
    report.preflight["binary_size"] = binary.stat().st_size if binary.is_file() else 0

    (temp / "harness.parm").write_text("\n".join(param_lines(args.scenario)) + "\n", encoding="utf-8")
    tools_link = temp / "Tools"
    if not tools_link.exists():
        tools_link.symlink_to(ardupilot_root / "Tools", target_is_directory=True)

    ports, held, port_warnings = reserve_ports()
    report.ports.update(ports)
    for sock in held:
        sock.close()
    for warning in port_warnings:
        report.note(warning)

    rc: RcSender | None = None
    proc: subprocess.Popen | None = None
    transport: AltitudeRefreshTransport | None = None
    adapter_a: MavlinkAdapter | None = None
    adapter_b: MavlinkAdapter | None = None
    poller_a: Poller | None = None
    poller_b: Poller | None = None
    gcs_heartbeat: GcsHeartbeat | None = None
    master = None
    sitl_sigterm_clean = False
    sitl_sigkill_used = False
    sitl_stopped = False
    lock = threading.RLock()
    spawned_pids: set[int] = set()
    pids_before = _arducopter_pids()
    report.cleanup["arducopter_pids_preexisting"] = sorted(pids_before)

    try:
        rc = RcSender(ports["rc"])
        rc.start()
        stdout = open(report.paths["sitl_stdout"], "wb")
        stderr = open(report.paths["sitl_stderr"], "wb")
        command = [
            str(binary),
            "--wipe",
            "--model",
            "quad",
            "--speedup",
            "1",
            "--instance",
            str(INSTANCE),
            "--home",
            HOME,
            "--defaults",
            f"Tools/autotest/default_params/copter.parm,{temp / 'harness.parm'}",
            "--serial0",
            f"tcp:{ports['gcs']}",
            "--serial1",
            f"udpclient:127.0.0.1:{ports['bridge']}",
            "--serial2",
            f"tcp:{ports['serial2']}",
            "--base-port",
            str(ports["base"]),
            "--rc-in-port",
            str(ports["rc"]),
            "--sim-port-in",
            str(ports["sim_in"]),
            "--sim-port-out",
            str(ports["sim_out"]),
        ]
        report.command = command
        proc = subprocess.Popen(command, cwd=temp, stdout=stdout, stderr=stderr)
        report.sitl_pid = proc.pid
        spawned_pids.add(proc.pid)
        report.cleanup["spawned_pids"] = sorted(spawned_pids)
        print(f"SITL_PID={proc.pid}", flush=True)
        stdout.close()
        stderr.close()

        impaired: LinkImpairmentTransport | None = None
        selective_drop: SelectiveDropTransport | None = None
        recorder: RecordingTransport | None = None
        udp_transport = UdpTransport(local_port=ports["bridge"])
        if args.scenario == "link_recovery":
            impaired = LinkImpairmentTransport(
                udp_transport, seed=LINK_RECOVERY_SEED, lock=lock
            )
            transport = AltitudeRefreshTransport(impaired, lock=lock)
            adapter_a = MavlinkAdapter(transport, **adapter_arguments())
        elif args.scenario == "impaired_escalation":
            impaired = LinkImpairmentTransport(
                udp_transport, seed=IMPAIRED_ESC_SEED, lock=lock
            )
            selective_drop = SelectiveDropTransport(impaired, lock=lock)
            transport = AltitudeRefreshTransport(selective_drop, lock=lock)
            adapter_a = MavlinkAdapter(transport, **adapter_arguments())
        elif args.scenario in EXPORT_CAPABLE_SCENARIOS:
            transport = AltitudeRefreshTransport(udp_transport, lock=lock)
            recorder = RecordingTransport(transport, lock=lock)
            adapter_a = MavlinkAdapter(recorder, **adapter_arguments())
        else:
            transport = AltitudeRefreshTransport(udp_transport, lock=lock)
            adapter_a = MavlinkAdapter(transport, **adapter_arguments())
        poller_a = Poller(adapter_a, lock)
        poller_a.start()

        master = None
        connect_deadline = time.monotonic() + 30.0
        last_connect_error: str | None = None
        while time.monotonic() < connect_deadline:
            try:
                master = mavutil.mavlink_connection(
                    f"tcp:127.0.0.1:{ports['gcs']}",
                    timeout=10,
                    source_system=255,
                    source_component=190,
                    autoreconnect=False,
                )
                break
            except OSError as exc:
                last_connect_error = f"{type(exc).__name__}: {exc}"
                time.sleep(0.2)
        report.require("gcs_connected", master is not None, last_connect_error)
        heartbeat = master.wait_heartbeat(timeout=40)
        report.require("gcs_heartbeat", heartbeat is not None)
        report.metric("gcs_heartbeat_sysid", heartbeat.get_srcSystem())
        report.metric("gcs_heartbeat_compid", heartbeat.get_srcComponent())
        if args.scenario in (
            "gcs_loss",
            "combined",
            "dynamic_rtl",
            "signed_rtl",
            "gnss_land",
            "link_recovery",
            "avoidance",
            "gps_land_escalation",
            "impaired_escalation",
            "health_gates",
            "param_audit_replay",
            "pilot_takeover_actuator",
        ):
            gcs_heartbeat = GcsHeartbeat(master)
            gcs_heartbeat.start()
            report.metric("gcs_heartbeat_started", True)
            report.metric(
                "gcs_heartbeat_source",
                [master.source_system, master.source_component],
            )

        runner = Runner(report, temp, proc, master, transport, adapter_a, lock)
        runner.master = master
        runner.wait_ekf()
        for name in ("WPNAV_ACCEL", "PSC_JERK_XY", "PSC_VELXY_P"):
            report.metric(f"param_{name}", runner.param(name))
        fresh_wait = runner.wait_fresh_adapter(adapter_a)
        report.timing("startup_fresh_s", fresh_wait)

        report.check("startup_heartbeat", adapter_a.link_state == "peer_seen", adapter_a.link_state)
        report.check("startup_frames_decoded", adapter_a.frames_decoded > 0, adapter_a.frames_decoded)
        report.check("startup_position_observed", transport.inbound_msg_counts.get(32, 0) > 0, transport.inbound_msg_counts.get(32, 0))
        report.check("startup_rc_observed", transport.last_rc_channels is not None)
        report.check("startup_known_decode_failures_zero", transport.known_decode_failures == 0, transport.known_decode_failures)
        if transport.known_decode_failures:
            report.metric("known_decode_error_samples", transport.known_decode_error_samples)
        report.check("startup_outbound_decode_failures_zero", transport.outbound_decode_failures == 0, transport.outbound_decode_failures)
        report.check(
            "startup_synthetic_altitude",
            transport.synthetic_altitudes > 0 and transport.last_synthetic_altitude_m is not None,
            transport.last_synthetic_altitude_m,
        )
        report.check("startup_mavlink2", transport.last_heartbeat_mavlink_version == 3, transport.last_heartbeat_mavlink_version)
        report.check("synthetic_compid_literal_190", transport.synthetic_compid == 190, transport.synthetic_compid)
        report.metric("adapter_a_decode_errors", adapter_a.decode_error_count)
        report.metric("unknown_frames", transport.unknown_frames)
        with lock:
            framing_errors_at_fresh = adapter_a.framing_error_count

        if args.scenario in FENCE_SCENARIO_PARAM_LINES:
            runner.fence_params(report, args.scenario)
        elif args.scenario in FAILSAFE_SCENARIOS:
            runner.failsafe_params(report, args.scenario)
        elif args.scenario == "combined":
            runner.combined_params(report)
        elif args.scenario == "polygon":
            runner.polygon_params(report)
        elif args.scenario == "dynamic_rtl":
            runner.dynamic_rtl_params(report)
        elif args.scenario == "exclusion":
            runner.exclusion_params(report)
        elif args.scenario == "signed_rtl":
            runner.signed_rtl_params(report)
        elif args.scenario == "gnss_land":
            runner.gnss_land_params(report)
        elif args.scenario == "link_recovery":
            runner.link_recovery_params(report)
        elif args.scenario == "avoidance":
            runner.avoidance_params(report)
        elif args.scenario == "gps_land_escalation":
            runner.gps_land_escalation_params(report)
        elif args.scenario == "impaired_escalation":
            runner.impaired_escalation_params(report)
        elif args.scenario == "health_gates":
            runner.health_gates_params(report)
        elif args.scenario == "param_audit_replay":
            runner.param_audit_replay_params(report)
        elif args.scenario == "pilot_takeover_actuator":
            runner.pilot_takeover_actuator_params(report)
        if args.scenario == "combined":
            run_combined_phase(runner, report, adapter_a, transport, master, rc)
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "polygon":
            run_polygon_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "dynamic_rtl":
            run_dynamic_rtl_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "exclusion":
            run_exclusion_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "signed_rtl":
            run_signed_rtl_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "gnss_land":
            run_gnss_land_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "link_recovery":
            assert impaired is not None
            run_link_recovery_phase(
                runner,
                report,
                adapter_a,
                transport,
                impaired,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "avoidance":
            run_avoidance_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "gps_land_escalation":
            run_gps_land_escalation_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "impaired_escalation":
            assert impaired is not None and selective_drop is not None
            run_impaired_escalation_phase(
                runner,
                report,
                adapter_a,
                transport,
                selective_drop,
                impaired,
                master,
                rc,
                gcs_heartbeat=gcs_heartbeat,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "health_gates":
            run_health_gates_phase(
                runner,
                report,
                adapter_a,
                transport,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "param_audit_replay":
            assert recorder is not None
            run_param_audit_replay_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=(
                    Path(args.capture_out)
                    if getattr(args, "capture_out", None) is not None
                    else None
                ),
                capture_strip_global=bool(getattr(args, "capture_strip_global", False)),
                audit_out=(
                    Path(args.audit_out)
                    if getattr(args, "audit_out", None) is not None
                    else None
                ),
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "pilot_takeover_actuator":
            assert recorder is not None
            run_pilot_takeover_actuator_phase(
                runner,
                report,
                adapter_a,
                transport,
                recorder,
                master,
                rc,
                framing_errors_before=framing_errors_at_fresh,
                capture_out=(
                    Path(args.capture_out)
                    if getattr(args, "capture_out", None) is not None
                    else None
                ),
                capture_strip_global=bool(getattr(args, "capture_strip_global", False)),
                audit_out=(
                    Path(args.audit_out)
                    if getattr(args, "audit_out", None) is not None
                    else None
                ),
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario in FAILSAFE_SCENARIOS:
            runner.setup_supervisor(
                max_radius_m=FAILSAFE_SUPERVISOR_RADIUS_M,
                max_altitude_m=FAILSAFE_SUPERVISOR_ALT_M,
            )
            report.check(
                f"{args.scenario}_supervisor_envelope_500",
                runner.supervisor.envelope.max_radius_m == FAILSAFE_SUPERVISOR_RADIUS_M
                and runner.supervisor.envelope.max_altitude_m == FAILSAFE_SUPERVISOR_ALT_M,
                [
                    runner.supervisor.envelope.max_radius_m,
                    runner.supervisor.envelope.max_altitude_m,
                ],
            )
            runner.guided()
            run_failsafe_negative_phase(runner, report, master, args.scenario, rc, gcs_heartbeat)
            runner.takeoff()
            run_failsafe_in_air(
                runner, report, adapter_a, master, args.scenario, rc, gcs_heartbeat
            )
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        runner.guided()
        runner.arm()
        runner.takeoff()
        if args.scenario == "fence":
            runner.setup_supervisor(
                max_radius_m=FENCE_SUPERVISOR_RADIUS_M, max_altitude_m=FENCE_ALT_MAX_M
            )
            report.check(
                "fence_supervisor_envelope_500",
                runner.supervisor.envelope.max_radius_m == FENCE_SUPERVISOR_RADIUS_M,
                runner.supervisor.envelope.max_radius_m,
            )
            run_fence_phase(runner, report, adapter_a, transport, master)
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        if args.scenario == "altitude":
            runner.setup_supervisor(
                max_radius_m=FENCE_SUPERVISOR_RADIUS_M,
                max_altitude_m=ALT_FENCE_SUPERVISOR_ALT_M,
            )
            report.check(
                "altitude_fence_supervisor_envelope",
                runner.supervisor.envelope.max_radius_m == FENCE_SUPERVISOR_RADIUS_M
                and runner.supervisor.envelope.max_altitude_m == ALT_FENCE_SUPERVISOR_ALT_M,
                [
                    runner.supervisor.envelope.max_radius_m,
                    runner.supervisor.envelope.max_altitude_m,
                ],
            )
            run_altitude_phase(runner, report, adapter_a, master)
            finish_adapter_a(report, poller_a, adapter_a, transport)
            return
        runner.setup_supervisor()
        supervisor = runner.supervisor

        # The council keeps its required 2 m/s feed scale. The transmitted setpoint
        # scale is halved so a kill stops inside the 0.4 m drift budget; the
        # supervisor predicts with the same changed scale.
        adapter_a.hover_speed_mps = 1.0
        pose = adapter_a.pose()
        runner.start_e = pose.east
        runner.start_n = pose.north
        runner.anchor_t = adapter_a.now()
        runner.anchor_heading = pose.heading_deg
        runner.anchor_e = pose.east + 12.0 * math.sin(math.radians(pose.heading_deg))
        runner.anchor_n = pose.north + 12.0 * math.cos(math.radians(pose.heading_deg))

        runner.drive_for(
            20.0,
            until=lambda: runner.forward_raw_positive and runner.forward_frame and runner.along_track_max > 1.5,
        )
        report.check("council_forward_positive", runner.forward_raw_positive)
        report.check("outbound_id84_forward", runner.forward_frame)
        report.check("outbound_mask_0x05c7", report.metrics.get("forward_frame_mask") == TYPE_MASK_VELOCITY_YAW_RATE)
        report.check("outbound_vy_zero", report.metrics.get("forward_frame_vy_mps") == 0.0)
        report.check("outbound_yawrate_zero", report.metrics.get("forward_frame_yaw_rate_rps") == 0.0)
        report.check("forward_no_kill", runner.forward_no_kill)
        report.check("forward_no_geofence", runner.forward_no_geofence)
        report.check("forward_unlatched", runner.forward_unlatched and not supervisor.kill_latched)
        if not (runner.forward_raw_positive and runner.forward_frame and runner.along_track_max > 1.5):
            report.require("forward_phase", False)

        runner.clamp_phase()

        rc.kill = True
        rc_request = time.monotonic()
        reported = runner.wait_report_rc(1700)
        t_reported = time.monotonic()
        report.timing("rc_report_s", t_reported - rc_request)
        report.require("sitl_rc_reported_1700", reported, rc.kill)
        latch_deadline = time.monotonic() + 1.0
        while time.monotonic() < latch_deadline and not adapter_a.manual_kill_latched():
            with lock:
                adapter_a.poll()
            time.sleep(0.02)
        report.check("adapter_latch_rc", adapter_a.manual_kill_latched() and adapter_a.kill_reason() == "rc", adapter_a.kill_reason())
        zero = runner.wait_zero(0.5)
        report.require("first_zero_seen", zero)
        first_zero = runner.first_zero_t
        zero_after_rc = None if first_zero is None else first_zero - rc_request
        zero_minus_report = None if first_zero is None else first_zero - t_reported
        if zero_after_rc is not None:
            report.timing("first_zero_after_rc_s", zero_after_rc)
            report.timing("first_zero_minus_rc_report_s", zero_minus_report)
        velocity = transport.last_velocity_ne
        if velocity is not None:
            report.metric("kill_velocity_mps", round(math.hypot(*velocity), 3))
        report.require("first_zero_within_0_5s", zero_after_rc is not None and 0.0 <= zero_after_rc <= 0.5)
        report.check("first_zero_not_before_rc", zero_after_rc is not None and zero_after_rc >= 0.0, zero_after_rc)
        drift = runner.drift_for(1.0)
        report.metric("kill_drift_m", round(drift, 3))
        report.check("kill_drift_under_0_4m", drift < 0.4, f"{drift:.3f}")
        runner.update_along()
        report.metric("along_track_m", round(runner.along_track_max, 3))
        report.check("along_track_half_metre", runner.along_track_max > 0.5, f"{runner.along_track_max:.3f}")
        report.check("supervisor_latch_manual_kill", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
        report.check("all_subsequent_zero_kill", runner.zero_violations == 0, runner.zero_violations)

        rc.kill = False
        runner.drive_for(1.0, phase="release")
        report.check("release_adapter_latch_stays", adapter_a.manual_kill_latched() and adapter_a.kill_reason() == "rc")
        report.check("release_supervisor_latch_stays", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
        report.check("release_zero_violations", runner.zero_violations == 0, runner.zero_violations)
        supervisor.reset_kill(confirmed_disarmed=True)
        report.check("reset_cleared", not supervisor.kill_latched)
        runner.drive_for(0.5, phase="relatch")
        report.check("reset_relatches_from_adapter", supervisor.kill_latched and supervisor._kill_cause == "manual_kill_latched")
        report.check("all_subsequent_zero_relatch", runner.zero_violations == 0, runner.zero_violations)

        poller_a.stop()
        report.check("poller_a_error_none", poller_a.error is None, poller_a.error)
        adapter_b = MavlinkAdapter(transport, **adapter_arguments())
        poller_b = Poller(adapter_b, lock)
        poller_b.start()
        b_wait = runner.wait_fresh_adapter(adapter_b)
        report.timing("adapter_b_fresh_s", b_wait)
        b_supervisor = SafetySupervisor(
            SafetyEnvelope(max_radius_m=30.0, min_altitude_m=1.5, max_altitude_m=10.0, home_en=(pose.east, pose.north))
        )
        b_supervisor.reset_kill(confirmed_disarmed=True)
        report.check("adapter_b_healthy", adapter_b.fresh() and adapter_b.kill_reason() is None, adapter_b.kill_reason())

        def b_tick(command: Command | None = None) -> object:
            if command is None:
                command = Command(0.0, 0.0, 0.0)
            with lock:
                return b_supervisor.step_adapter(adapter_b, command, now=adapter_b.now())

        def b_zero_since(mark: int) -> bool:
            for _stamp, _datagram, fields in runner.id84_since(mark):
                if runner.all_zero(fields):
                    return True
            return False

        t_stop = time.monotonic()
        sitl_stopped = True
        os.kill(proc.pid, signal.SIGSTOP)
        zero_at: float | None = None
        legit_mark: int | None = None
        deadline = t_stop + 4.0
        while time.monotonic() < deadline:
            mark = len(transport.sent_log)
            b_tick(Command(0.0, 0.4, 0.0))
            if not adapter_b.fresh() and b_zero_since(mark):
                zero_at = time.monotonic()
                legit_mark = mark
                break
            time.sleep(TICK_S)
        report.require("stale_zero_seen", zero_at is not None)
        t_first_zero = zero_at - t_stop
        report.timing("stale_first_zero_s", t_first_zero)
        report.check("stale_first_zero_1_9_3_2s", 1.9 <= t_first_zero <= 3.2, f"{t_first_zero:.3f}")
        report.check("stale_fresh_false", not adapter_b.fresh())
        report.check("stale_kill_reason", adapter_b.kill_reason() == "stale", adapter_b.kill_reason())
        report.check("stale_supervisor_reason", b_supervisor.kill_latched and b_supervisor._kill_cause == "telemetry_stale")
        stale_zero_ok = legit_mark is not None and all(
            runner.all_zero(fields) for _s, _d, fields in runner.id84_since(legit_mark)
        )
        report.check("stale_zero_setpoints", stale_zero_ok)

        time.sleep(0.2)
        os.kill(proc.pid, signal.SIGCONT)
        sitl_stopped = False
        t_cont = time.monotonic()
        recovered = False
        deadline = t_cont + 15.0
        while time.monotonic() < deadline:
            b_tick(Command(0.0, 0.0, 0.0))
            if adapter_b.fresh() and adapter_b.kill_reason() is None:
                recovered = True
                break
            time.sleep(TICK_S)
        fresh_after = time.monotonic() - t_cont
        report.timing("sigcont_fresh_s", fresh_after)
        report.check("sigcont_fresh_15s", recovered and fresh_after <= 15.0, f"{fresh_after:.3f}")
        report.check("sigcont_reason_none", adapter_b.kill_reason() is None, adapter_b.kill_reason())
        b_zero_before_reset = legit_mark is not None and all(
            runner.all_zero(fields) for _s, _d, fields in runner.id84_since(legit_mark)
        )
        report.check("sigcont_supervisor_stays_latched_zero", b_supervisor.kill_latched and b_zero_before_reset)
        report.require("sigcont_recovered", recovered)

        runner.ensure_guided_armed()
        b_supervisor.reset_kill(confirmed_disarmed=True)
        recovery_mark = len(transport.sent_log)
        recovery_pose = adapter_b.pose()
        recovery_start = time.monotonic()
        nonzero = False
        while time.monotonic() - recovery_start < 2.0:
            b_tick(Command(0.0, 0.8, 0.0))
            if not nonzero:
                for _stamp, _datagram, fields in runner.id84_since(recovery_mark):
                    if fields["vx"] != 0.0:
                        nonzero = True
                        break
            time.sleep(TICK_S)
        end_pose = adapter_b.pose()
        moved = math.hypot(end_pose.east - recovery_pose.east, end_pose.north - recovery_pose.north)
        report.check("recovery_nonzero_frames", nonzero)
        report.metric("recovery_motion_m", round(moved, 3))
        report.check("recovery_motion_0_2m_2s", moved > 0.2, f"{moved:.3f}")

        poller_b.stop()
        report.check("poller_b_error_none", poller_b.error is None, poller_b.error)
        sitl_stopped = True
        os.kill(proc.pid, signal.SIGSTOP)
        with lock:
            while adapter_b.poll():
                pass
        last_seq = adapter_b._last_seqs.get((1, 1))
        captured_positions = [
            (seq, datagram)
            for sysid, compid, seq, datagram in transport.recent_positions
            if (sysid, compid) == (1, 1)
        ]
        duplicate_frame, older_frame, captured = select_injection_frames(
            transport.recent_frames, last_seq
        )
        report.check(
            "injection_frames_available",
            duplicate_frame is not None and older_frame is not None,
            f"captured={len(captured)}",
        )
        report.metric("recovered_position_frames", len(captured_positions))
        dup_seq = next((seq for seq, datagram in reversed(captured) if datagram == duplicate_frame), None)
        old_seq = next((seq for seq, datagram in reversed(captured) if datagram == older_frame), None)
        report.metric("injection_last_decode_error", adapter_b.last_decode_error)
        report.metric("injection_filtered", adapter_b.frames_filtered)
        report.metric("injection_debug", {
            "last_seq": last_seq,
            "dup_seq": dup_seq,
            "old_seq": old_seq,
            "dup_len": len(duplicate_frame) if duplicate_frame is not None else None,
            "old_len": len(older_frame) if older_frame is not None else None,
            "dup_decodes": _decode_ok(duplicate_frame),
            "old_decodes": _decode_ok(older_frame),
        })
        duplicate_before = adapter_b.frames_duplicate
        if duplicate_frame is not None:
            transport.inject(duplicate_frame)
            with lock:
                report.metric("injection_dup_decoded", adapter_b.poll())
        report.metric("injected_duplicate_counted", adapter_b.frames_duplicate - duplicate_before)
        report.check("injected_duplicate_counted", adapter_b.frames_duplicate == duplicate_before + 1)
        stale_before = adapter_b.frames_dropped_stale
        if older_frame is not None:
            transport.inject(older_frame)
            with lock:
                report.metric("injection_old_decoded", adapter_b.poll())
        report.metric("injected_older_dropped", adapter_b.frames_dropped_stale - stale_before)
        report.check("injected_older_frame_dropped", adapter_b.frames_dropped_stale == stale_before + 1)
        if duplicate_frame is not None:
            rejectable = duplicate_frame
        elif older_frame is not None:
            rejectable = older_frame
        else:
            rejectable = encode_heartbeat(seq=0)
        rejected_before = transport.source_rejected
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as spoof:
            spoof.bind(("127.0.0.1", 0))
            spoof.sendto(rejectable, transport.local_address)
        time.sleep(0.05)
        with lock:
            transport.poll()
        report.metric("source_spoof_delta", transport.source_rejected - rejected_before)
        report.check("source_spoof_rejected", transport.source_rejected == rejected_before + 1, transport.source_rejected)
        os.kill(proc.pid, signal.SIGCONT)
        sitl_stopped = False
        adapter_b.close()
        report.check("closed_transport_poll_zero", len(transport.poll()) == 0)
        report.check("closed_adapter_poll_zero", adapter_b.poll() == 0)
        raised = False
        try:
            adapter_b.send(Command(0.0, 0.0, 0.0))
        except MavlinkError:
            raised = True
        report.check("closed_send_raises", raised)
        adapter_a.close()
        adapter_a.close()
        report.check("a_close_idempotent", adapter_a.link_state == "closed")
        report.check("a_closed_send_raises", _send_raises(adapter_a))
        report.check("transport_errors_zero", transport.transport_errors == 0, transport.transport_errors)
        report.check("source_rejected_exactly_one_spoof", transport.source_rejected == 1, transport.source_rejected)
        report.metric("transport_errors", transport.transport_errors)
        report.metric("source_rejected", transport.source_rejected)
        report.metric("adapter_a_transport_errors", adapter_a.transport_error_count)
        report.metric("adapter_b_transport_errors", adapter_b.transport_error_count)
        report.metric("adapter_a_frames", adapter_a.frames_decoded)
        report.metric("adapter_b_frames", adapter_b.frames_decoded)
        report.metric("adapter_a_decode_errors_final", adapter_a.decode_error_count)
        report.metric("adapter_b_decode_errors_final", adapter_b.decode_error_count)
        report.metric("synthetic_altitudes", transport.synthetic_altitudes)
        report.metric("known_decode_failures", transport.known_decode_failures)
        report.metric("unknown_frames_final", transport.unknown_frames)
        report.metric("outbound_decode_failures", transport.outbound_decode_failures)
        report.metric("inbound_message_counts", {str(k): v for k, v in sorted(transport.inbound_msg_counts.items())})
        report.metric("outbound_message_counts", {str(k): v for k, v in sorted(transport.outbound_msg_counts.items())})
        report.check("outbound_decode_failures_zero", transport.outbound_decode_failures == 0, transport.outbound_decode_failures)
        report.check(
            "known_decode_failures_final_zero",
            transport.known_decode_failures == 0,
            transport.known_decode_failures,
        )
    finally:
        global _CLEANING_UP
        _CLEANING_UP = True
        if sitl_stopped and proc is not None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except OSError:
                pass
        if poller_b is not None:
            poller_b.stop()
            if "poller_b_error_none" not in report.checks:
                report.check("poller_b_error_none", poller_b.error is None, poller_b.error)
        if poller_a is not None:
            poller_a.stop()
            if "poller_a_error_none" not in report.checks:
                report.check("poller_a_error_none", poller_a.error is None, poller_a.error)
        for adapter in (adapter_b, adapter_a):
            if adapter is not None:
                try:
                    adapter.close()
                except Exception:
                    pass
        if gcs_heartbeat is not None:
            gcs_heartbeat.stop()
            if "gcs_heartbeat_error_none" not in report.checks:
                report.check(
                    "gcs_heartbeat_error_none",
                    gcs_heartbeat.error is None,
                    gcs_heartbeat.error,
                )
            report.metric("gcs_heartbeats_sent", gcs_heartbeat.sent)
        if rc is not None:
            rc.stop()
        if master is not None:
            try:
                master.close()
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=10)
                sitl_sigterm_clean = True
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                proc.wait(timeout=10)
                sitl_sigkill_used = True
        if proc is not None:
            report.cleanup["sitl_returncode"] = proc.returncode
        report.cleanup["sigterm_clean"] = sitl_sigterm_clean
        report.cleanup["sigkill_used"] = sitl_sigkill_used
        time.sleep(0.2)
        alive = [pid for pid in spawned_pids if _pid_alive(pid)]
        pids_after = _arducopter_pids()
        report.cleanup["arducopter_pids_after"] = sorted(pids_after)
        report.cleanup["spawned_pids_alive"] = alive
        report.check("sitl_terminated", proc is not None and proc.poll() is not None)
        report.check("no_spawned_sitl_remains", not alive, ",".join(str(pid) for pid in alive))
        if proc is not None:
            report.check("sitl_sigterm_clean", sitl_sigterm_clean)
        report.check("sitl_sigkill_not_used", not sitl_sigkill_used)


def _decode_ok(datagram: bytes | None) -> bool:
    if datagram is None:
        return False
    try:
        decode_frame(datagram)
    except MavlinkError:
        return False
    return True


def _send_raises(adapter: MavlinkAdapter) -> bool:
    try:
        adapter.send(Command(0.0, 0.0, 0.0))
    except MavlinkError:
        return True
    return False


def new_report(args: argparse.Namespace) -> Report:
    """Build the report before any temp directory exists so early failures keep their scenario."""
    report = Report()
    report.profile = getattr(args, "profile", DEFAULT_PROFILE)
    report.scenario = args.scenario
    report.report_path = (
        Path(args.report).resolve()
        if args.report
        else Path(tempfile.gettempdir()) / f"follow-me-sitl-report-{os.getpid()}.json"
    )
    return report


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    report = new_report(args)
    report.report_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        for signum in (signal.SIGTERM, signal.SIGINT):
            signal.signal(signum, _handle_stop)
        print("HANDLERS_READY=1", flush=True)
        temp = Path(tempfile.mkdtemp(prefix="follow-me-sitl-"))
        if args.report is None:
            report.report_path = temp / "report.json"
        report.paths["temp_dir"] = str(temp)
        run(report, args, temp)
    except HarnessFailure as exc:
        report.fatal = str(exc)
    except Exception:
        report.fatal = traceback.format_exc()
    finally:
        try:
            report.write()
        except Exception:
            traceback.print_exc()
    print(f"REPORT={report.report_path}", flush=True)
    print(f"PASS={report.pass_}", flush=True)
    for failure in report.failures:
        check_name = failure.split(":", 1)[0]
        label = "WARN" if check_name in report.non_fatal else "FAIL"
        print(f"{label} {failure}", flush=True)
    if report.fatal:
        print(report.fatal, flush=True)
    return 0 if report.pass_ else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

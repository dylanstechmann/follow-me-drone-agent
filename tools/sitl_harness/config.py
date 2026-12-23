"""Shared configuration, pinned ArduPilot profiles, constants, and safe pymavlink guards.

Part of the modular `tools/sitl_harness` package backing `tools/sitl_bridge_live_harness.py`.
All `pymavlink` MAVLink enum lookups use `getattr(_MAVLINK, ..., fallback)` so offline unit
tests can stub `pymavlink` without importing `mavutil.mavlink`.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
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

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from follow_me.sitl_bridge import (  # noqa: E402
    MAV_PARAM_TYPE_INT16,
    MAV_PARAM_TYPE_INT32,
    MAV_PARAM_TYPE_INT8,
    MAV_PARAM_TYPE_REAL32,
    MAV_PROTOCOL_CAPABILITY_MAVLINK2,
    MAV_PROTOCOL_CAPABILITY_MISSION_FENCE,
    MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED,
)

HARNESS_DESCRIPTION = """Opt-in live ArduPilot SITL gate for the pure-stdlib MAVLink 2 bridge.

Launches a pinned ArduPilot Copter SITL binary (`--profile copter-4.6.3` default or
`--profile copter-4.5.7`, also selectable via `FOLLOW_ME_SITL_PROFILE`) in a fresh `/tmp`
work directory, connects a pymavlink GCS on serial0, and exercises the real
`Council -> SafetySupervisor -> MavlinkAdapter` pipeline across 20 additive scenarios over
serial1, writing a JSON pass/fail report (and optional black-box capture / safety-audit JSON).

Nothing here is flight evidence. All runs are synthetic SITL only."""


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
    "sensor_health_stick_override",
    "wind_authority_attitude_gate",
)

AUDIT_EXPORT_SCENARIOS = (
    "param_audit_replay",
    "pilot_takeover_actuator",
    "sensor_health_stick_override",
    "wind_authority_attitude_gate",
)
EXPORT_CAPABLE_SCENARIOS = AUDIT_EXPORT_SCENARIOS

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

SENSOR_HEALTH_IMU_INTERVAL_US = 200_000

SENSOR_HEALTH_PRESSURE_INTERVAL_US = 200_000

SENSOR_HEALTH_MISSION_INTERVAL_US = 500_000

SENSOR_HEALTH_ATT_TARGET_INTERVAL_US = 200_000

SENSOR_HEALTH_AHRS_INTERVAL_US = 200_000

SENSOR_HEALTH_STICK_DEADBAND_US = 100

SENSOR_HEALTH_STICK_DEFLECT_PWM = 1750

SENSOR_HEALTH_STICK_TRIM_PWM = 1500

SENSOR_HEALTH_MAX_AHRS_ERROR_RP = 0.5

SENSOR_HEALTH_BARO_GLITCH_M = 25.0

SENSOR_HEALTH_BARO_MIN_DROP_HPA = 1.5

SENSOR_HEALTH_DISARM_LIMIT_S = 45.0

WIND_AUTHORITY_POS_TARGET_INTERVAL_US = 100_000

WIND_AUTHORITY_ATT_TARGET_INTERVAL_US = 100_000

WIND_AUTHORITY_ATTITUDE_INTERVAL_US = 100_000

WIND_AUTHORITY_IMU_INTERVAL_US = 100_000

WIND_AUTHORITY_PRESSURE_INTERVAL_US = 200_000

WIND_AUTHORITY_MISSION_INTERVAL_US = 500_000

WIND_AUTHORITY_AHRS_INTERVAL_US = 200_000

WIND_AUTHORITY_HOVER_SPEED_MPS = 1.5

WIND_AUTHORITY_ECHO_CMD_FORWARD = 0.6

WIND_AUTHORITY_ECHO_CMD_CLIMB = 0.25

WIND_AUTHORITY_ECHO_VEL_TOL_MPS = 0.30

WIND_AUTHORITY_MAX_THRUST = 0.55

WIND_AUTHORITY_DOWNDRAFT_SPD_MPS = 10.5

WIND_AUTHORITY_DOWNDRAFT_DIR_Z_DEG = -90.0

WIND_AUTHORITY_MAX_TRACKING_ERROR_DEG = 3.0

WIND_AUTHORITY_GUST_SPD_MPS = 13.0

WIND_AUTHORITY_GUST_TURB = 3.0

WIND_AUTHORITY_MAX_IMU_ACCEL_G = 1.50

WIND_AUTHORITY_ACC_RND_MPS2 = 12.0

WIND_AUTHORITY_VIB_FREQ_Z_HZ = 4.0

WIND_AUTHORITY_DISARM_LIMIT_S = 45.0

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

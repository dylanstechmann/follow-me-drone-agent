"""MAVLink 2 byte layer and adapter for the synthetic SITL path.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
The bridge has run against two pinned ArduPilot Copter SITL builds through an opt-in
harness, but every run is synthetic, no hardware or real autopilot was attached, and
nothing has flown. The module is a hand-rolled, pure-stdlib MAVLink 2 subset (no pymavlink,
no MAVSDK): a CRC-16/MCRF4XX implementation, strict encoding and decoding for thirty-nine
messages (thirty-six `common`-dialect messages plus three `ardupilotmega`-dialect messages,
`AHRS` 163, `EKF_STATUS_REPORT` 193, and `ESC_TELEMETRY_1_TO_4` 11030, added because
ArduCopter 4.5.7 and 4.6.3 emit IDs 163, 193, and 11030 and do not emit PX4-only
`ESTIMATOR_STATUS` 230), opt-in MAVLink 2 SHA-256-48 packet signing,
a loopback-only UDP transport, deterministic test/SITL transport wrappers
(`AltitudeRefreshTransport`, `LinkImpairmentTransport`, `RecordingTransport`,
`ReplayTransport`) with black-box JSON wire capture/replay, and a `MavlinkAdapter`
implementing `safety_supervisor.AutopilotAdapter`.

The wire definitions were transcribed from the MAVLink common and ardupilotmega message
sets; the CRC_EXTRA seeds come from the generated dialects and are covered by reference
tests. MAVLink 2 signing is opt-in via `MavlinkSigning` (off by default,
in which case frames with any set incompatibility flag are rejected). When signing
is enabled, SHA-256-48 authentication is verified before timestamp replay state is
updated, and unsigned frames are rejected fail-closed unless explicitly allowed.
Sending while telemetry is stale is allowed; `SafetySupervisor` decides what to do
with the state.

Sequence contract for a telemetry sender: `seq` increments by one for every
MAVLink message sent and wraps 255 -> 0. A sender restart at any sequence value
is tolerated from its second frame. Constant or repeated `seq` is also
accepted, because some harnesses never increment it; duplicates are applied and
counted. Only genuinely older frames (modular delta above 128) are dropped.
"""

import hashlib
import hmac
import inspect
import json
import math
import random
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from follow_me.companion import DronePose
from follow_me.controller import Command
from follow_me.motion import Pose

# Retained legacy name; the module is SITL-exercised but pre-flight only.
SYNTHETIC_PRE_SITL: Final[bool] = True
FLIGHT_READY: Final[bool] = False

MAVLINK_V2_STX: Final[int] = 0xFD
MAVLINK_V1_STX: Final[int] = 0xFE
MAVLINK_V1_HEADER_LEN: Final[int] = 6
HEADER_LEN: Final[int] = 10
CHECKSUM_LEN: Final[int] = 2
MAX_FRAME_LEN: Final[int] = 280
MAX_PAYLOAD_LEN: Final[int] = 255

MSG_HEARTBEAT: Final[int] = 0
MSG_SYS_STATUS: Final[int] = 1
MSG_SYSTEM_TIME: Final[int] = 2
MSG_PARAM_REQUEST_READ: Final[int] = 20
MSG_PARAM_VALUE: Final[int] = 22
MSG_GPS_RAW_INT: Final[int] = 24
MSG_SCALED_IMU: Final[int] = 26
MSG_SCALED_PRESSURE: Final[int] = 29
MSG_ATTITUDE: Final[int] = 30
MSG_ATTITUDE_QUATERNION: Final[int] = 31
MSG_LOCAL_POSITION_NED: Final[int] = 32
MSG_GLOBAL_POSITION_INT: Final[int] = 33
MSG_SERVO_OUTPUT_RAW: Final[int] = 36
MSG_MISSION_CURRENT: Final[int] = 42
MSG_NAV_CONTROLLER_OUTPUT: Final[int] = 62
MSG_RC_CHANNELS: Final[int] = 65
MSG_VFR_HUD: Final[int] = 74
MSG_COMMAND_LONG: Final[int] = 76
MSG_COMMAND_ACK: Final[int] = 77
MSG_ATTITUDE_TARGET: Final[int] = 83
MSG_SET_POSITION_TARGET_LOCAL_NED: Final[int] = 84
MSG_POSITION_TARGET_LOCAL_NED: Final[int] = 85
MSG_SCALED_IMU2: Final[int] = 116
MSG_POWER_STATUS: Final[int] = 125
MSG_DISTANCE_SENSOR: Final[int] = 132
MSG_SCALED_PRESSURE2: Final[int] = 137
MSG_ALTITUDE: Final[int] = 141
MSG_BATTERY_STATUS: Final[int] = 147
MSG_AUTOPILOT_VERSION: Final[int] = 148
MSG_FENCE_STATUS: Final[int] = 162
MSG_AHRS: Final[int] = 163
MSG_EKF_STATUS_REPORT: Final[int] = 193
MSG_VIBRATION: Final[int] = 241
MSG_HOME_POSITION: Final[int] = 242
MSG_EXTENDED_SYS_STATE: Final[int] = 245
MSG_STATUSTEXT: Final[int] = 253
MSG_SETUP_SIGNING: Final[int] = 256
MSG_OBSTACLE_DISTANCE: Final[int] = 330
MSG_ESC_TELEMETRY_1_TO_4: Final[int] = 11030

SERVO_OUTPUT_CHANNELS: Final[int] = 16
ESC_TELEMETRY_CHANNELS: Final[int] = 4
AUTOPILOT_CUSTOM_VERSION_LEN: Final[int] = 8
AUTOPILOT_UID2_LEN: Final[int] = 18

FIRMWARE_VERSION_TYPE_DEV: Final[int] = 0
FIRMWARE_VERSION_TYPE_ALPHA: Final[int] = 64
FIRMWARE_VERSION_TYPE_BETA: Final[int] = 128
FIRMWARE_VERSION_TYPE_RC: Final[int] = 192
FIRMWARE_VERSION_TYPE_OFFICIAL: Final[int] = 255

MAV_PROTOCOL_CAPABILITY_MISSION_INT: Final[int] = 4
MAV_PROTOCOL_CAPABILITY_COMMAND_INT: Final[int] = 8
MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED: Final[int] = 128
MAV_PROTOCOL_CAPABILITY_MAVLINK2: Final[int] = 8192
MAV_PROTOCOL_CAPABILITY_MISSION_FENCE: Final[int] = 16384

MAVLINK_IFLAG_SIGNED: Final[int] = 0x01
SIGNATURE_LEN: Final[int] = 13
SIGNATURE_SECRET_KEY_LEN: Final[int] = 32
SIGNATURE_TIMESTAMP_MAX: Final[int] = (1 << 48) - 1
SIGNATURE_EPOCH_OFFSET_S: Final[int] = 1420070400  # 2015-01-01T00:00:00Z
SIGNATURE_NEW_STREAM_WINDOW_10US: Final[int] = 6_000_000  # 60 seconds in 10 us ticks
STATUSTEXT_MAX_LEN: Final[int] = 50
PARAM_ID_MAX_LEN: Final[int] = 16
_MAX_PARAM_VALUES: Final[int] = 4096

MAV_PARAM_TYPE_UINT8: Final[int] = 1
MAV_PARAM_TYPE_INT8: Final[int] = 2
MAV_PARAM_TYPE_UINT16: Final[int] = 3
MAV_PARAM_TYPE_INT16: Final[int] = 4
MAV_PARAM_TYPE_UINT32: Final[int] = 5
MAV_PARAM_TYPE_INT32: Final[int] = 6
MAV_PARAM_TYPE_UINT64: Final[int] = 7
MAV_PARAM_TYPE_INT64: Final[int] = 8
MAV_PARAM_TYPE_REAL32: Final[int] = 9
MAV_PARAM_TYPE_REAL64: Final[int] = 10

MAV_POWER_STATUS_BRICK_VALID: Final[int] = 1
MAV_POWER_STATUS_SERVO_VALID: Final[int] = 2
MAV_POWER_STATUS_USB_CONNECTED: Final[int] = 4
MAV_POWER_STATUS_PERIPH_OVERCURRENT: Final[int] = 8
MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT: Final[int] = 16
MAV_POWER_STATUS_CHANGED: Final[int] = 32

CAPTURE_SCHEMA: Final[str] = "follow-me-mavlink-capture/1"
DEFAULT_MAX_CAPTURED_FRAMES: Final[int] = 50_000
_MAX_CAPTURE_JSON_DEPTH: Final[int] = 256
_GLOBAL_POSITION_MSGIDS: Final[frozenset[int]] = frozenset(
    {MSG_GPS_RAW_INT, MSG_GLOBAL_POSITION_INT, MSG_HOME_POSITION}
)

MAV_FRAME_GLOBAL: Final[int] = 0
MAV_FRAME_LOCAL_NED: Final[int] = 1
MAV_FRAME_BODY_NED: Final[int] = 8
MAV_FRAME_BODY_FRD: Final[int] = 12
MAV_TYPE_QUADROTOR: Final[int] = 2
MAV_TYPE_GCS: Final[int] = 6
MAV_AUTOPILOT_GENERIC: Final[int] = 0
MAV_AUTOPILOT_INVALID: Final[int] = 8
MAV_MODE_FLAG_CUSTOM_MODE_ENABLED: Final[int] = 0x01
MAV_MODE_FLAG_GUIDED_ENABLED: Final[int] = 0x08
MAV_MODE_FLAG_SAFETY_ARMED: Final[int] = 0x80
MAV_STATE_ACTIVE: Final[int] = 4
MAV_CMD_NAV_RETURN_TO_LAUNCH: Final[int] = 20
MAV_CMD_NAV_LAND: Final[int] = 21
MAV_CMD_DO_SET_MODE: Final[int] = 176
MAV_CMD_SET_MESSAGE_INTERVAL: Final[int] = 511
MAV_CMD_REQUEST_MESSAGE: Final[int] = 512
MAV_RESULT_ACCEPTED: Final[int] = 0
MAV_RESULT_TEMPORARILY_REJECTED: Final[int] = 1
MAV_RESULT_DENIED: Final[int] = 2
MAV_RESULT_UNSUPPORTED: Final[int] = 3
MAV_RESULT_FAILED: Final[int] = 4
MAV_RESULT_IN_PROGRESS: Final[int] = 5
MAV_RESULT_CANCELLED: Final[int] = 6
MAV_RESULT_COMMAND_LONG_ONLY: Final[int] = 7
MAV_RESULT_COMMAND_INT_ONLY: Final[int] = 8
MAV_RESULT_COMMAND_UNSUPPORTED_MAV_FRAME: Final[int] = 9
_MAX_PENDING_STATUSTEXT: Final[int] = 16
_MAX_STATUSTEXT_CHUNKS: Final[int] = 16
MAV_LANDED_STATE_UNDEFINED: Final[int] = 0
MAV_LANDED_STATE_ON_GROUND: Final[int] = 1
MAV_LANDED_STATE_IN_AIR: Final[int] = 2
MAV_LANDED_STATE_TAKEOFF: Final[int] = 3
MAV_LANDED_STATE_LANDING: Final[int] = 4
MAV_DISTANCE_SENSOR_LASER: Final[int] = 0
MAV_DISTANCE_SENSOR_UNKNOWN: Final[int] = 4
MAV_SENSOR_ROTATION_NONE: Final[int] = 0
MAV_SENSOR_ROTATION_PITCH_270: Final[int] = 25
OBSTACLE_DISTANCE_BINS: Final[int] = 72
OBSTACLE_DISTANCE_UNKNOWN_CM: Final[int] = 0xFFFF
MAV_SYS_STATUS_SENSOR_3D_GYRO: Final[int] = 0x00000001
MAV_SYS_STATUS_SENSOR_3D_ACCEL: Final[int] = 0x00000002
MAV_SYS_STATUS_SENSOR_3D_MAG: Final[int] = 0x00000004
MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE: Final[int] = 0x00000008
MAV_SYS_STATUS_SENSOR_GPS: Final[int] = 0x00000020
MAV_SYS_STATUS_SENSOR_RC_RECEIVER: Final[int] = 0x00010000
MAV_SYS_STATUS_SENSOR_AHRS: Final[int] = 0x00200000
MAV_SYS_STATUS_SENSOR_PROXIMITY: Final[int] = 0x04000000
CORE_SENSOR_HEALTH_MASK: Final[int] = (
    MAV_SYS_STATUS_SENSOR_3D_GYRO
    | MAV_SYS_STATUS_SENSOR_3D_ACCEL
    | MAV_SYS_STATUS_SENSOR_3D_MAG
    | MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE
    | MAV_SYS_STATUS_SENSOR_GPS
    | MAV_SYS_STATUS_SENSOR_AHRS
)
GPS_FIX_TYPE_NO_GPS: Final[int] = 0
GPS_FIX_TYPE_NO_FIX: Final[int] = 1
GPS_FIX_TYPE_2D: Final[int] = 2
GPS_FIX_TYPE_3D: Final[int] = 3
UINT16_UNKNOWN: Final[int] = 0xFFFF
SYS_STATUS_VOLTAGE_INVALID_MV: Final[int] = 0xFFFF
BATTERY_TEMP_INVALID_CDEG: Final[int] = 0x7FFF
BATTERY_CELL_VOLTAGE_OVERFLOW_MV: Final[int] = 0xFFFE
BATTERY_CELL_VOLTAGE_INVALID_MV: Final[int] = 0xFFFF
BATTERY_VOLTAGES_LEN: Final[int] = 10
BATTERY_VOLTAGES_EXT_LEN: Final[int] = 4
MAV_BATTERY_CHARGE_STATE_UNDEFINED: Final[int] = 0
MAV_BATTERY_CHARGE_STATE_OK: Final[int] = 1
MAV_BATTERY_CHARGE_STATE_LOW: Final[int] = 2
MAV_BATTERY_CHARGE_STATE_CRITICAL: Final[int] = 3
MAV_BATTERY_CHARGE_STATE_EMERGENCY: Final[int] = 4
MAV_BATTERY_CHARGE_STATE_FAILED: Final[int] = 5
MAV_BATTERY_CHARGE_STATE_UNHEALTHY: Final[int] = 6
MAV_BATTERY_CHARGE_STATE_CHARGING: Final[int] = 7
EKF_ATTITUDE: Final[int] = 1
EKF_VELOCITY_HORIZ: Final[int] = 2
EKF_VELOCITY_VERT: Final[int] = 4
EKF_POS_HORIZ_REL: Final[int] = 8
EKF_POS_HORIZ_ABS: Final[int] = 16
EKF_POS_VERT_ABS: Final[int] = 32
EKF_POS_VERT_AGL: Final[int] = 64
EKF_CONST_POS_MODE: Final[int] = 128
EKF_PRED_POS_HORIZ_REL: Final[int] = 256
EKF_PRED_POS_HORIZ_ABS: Final[int] = 512
EKF_UNINITIALIZED: Final[int] = 1024
EKF_GPS_GLITCHING: Final[int] = 32768
# Exact float32 integer ceiling for COMMAND_LONG float parameters (2^24).
COMMAND_LONG_EXACT_INT_MAX: Final[int] = 1 << 24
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


class SignatureError(FrameError):
    """A MAVLink 2 signing check failed (unsigned, bad MAC, replay, or invalid timestamp)."""


class UnknownMessageError(MavlinkError):
    """A structurally valid MAVLink 2 frame carrying an unsupported message ID."""

    def __init__(
        self,
        message: str,
        *,
        msgid: int | None = None,
        sysid: int | None = None,
        compid: int | None = None,
        seq: int | None = None,
        signed: bool = False,
    ) -> None:
        super().__init__(message)
        self._msgid = msgid
        self._sysid = sysid
        self._compid = compid
        self._seq = seq
        self._signed = signed

    @property
    def msgid(self) -> int | None:
        return self._msgid

    @property
    def sysid(self) -> int | None:
        return self._sysid

    @property
    def compid(self) -> int | None:
        return self._compid

    @property
    def seq(self) -> int | None:
        return self._seq

    @property
    def signed(self) -> bool:
        return self._signed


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
    bytes_fields: tuple[tuple[str, int], ...] = ()
    array_fields: tuple[tuple[str, int], ...] = ()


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
    MSG_SYSTEM_TIME: _MessageDef(
        MSG_SYSTEM_TIME,
        "SYSTEM_TIME",
        "<QI",
        ("time_unix_usec", "time_boot_ms"),
        12,
        137,
    ),
    MSG_PARAM_REQUEST_READ: _MessageDef(
        MSG_PARAM_REQUEST_READ,
        "PARAM_REQUEST_READ",
        "<hBB16s",
        ("param_index", "target_system", "target_component", "param_id"),
        20,
        214,
        bytes_fields=(("param_id", PARAM_ID_MAX_LEN),),
    ),
    # ArduPilot (`AP_ParamT::cast_to_float`) encodes `PARAM_VALUE.param_value` as a C
    # numeric float-cast (NOT PX4 C-union bit-packing) while emitting
    # `MAV_PARAM_TYPE_{INT8,INT16,INT32,REAL32}` in `param_type`.
    MSG_PARAM_VALUE: _MessageDef(
        MSG_PARAM_VALUE,
        "PARAM_VALUE",
        "<fHH16sB",
        ("param_value", "param_count", "param_index", "param_id", "param_type"),
        25,
        220,
        bytes_fields=(("param_id", PARAM_ID_MAX_LEN),),
    ),
    # Full MAVLink 2 common dialect layout (52B, including alt_ellipsoid/accuracy/yaw
    # extension fields): Copter-4.6.3's 24B/40B zero-trimmed frames and full 52B
    # pymavlink 2.4.50 frames both decode cleanly via MAVLink 2 zero-extension.
    MSG_GPS_RAW_INT: _MessageDef(
        MSG_GPS_RAW_INT,
        "GPS_RAW_INT",
        "<QiiiHHHHBBiIIIIH",
        (
            "time_usec",
            "lat",
            "lon",
            "alt",
            "eph",
            "epv",
            "vel",
            "cog",
            "fix_type",
            "satellites_visible",
            "alt_ellipsoid",
            "h_acc",
            "v_acc",
            "vel_acc",
            "hdg_acc",
            "yaw",
        ),
        52,
        24,
    ),
    MSG_SCALED_IMU: _MessageDef(
        MSG_SCALED_IMU,
        "SCALED_IMU",
        "<Ihhhhhhhhhh",
        (
            "time_boot_ms",
            "xacc",
            "yacc",
            "zacc",
            "xgyro",
            "ygyro",
            "zgyro",
            "xmag",
            "ymag",
            "zmag",
            "temperature",
        ),
        24,
        170,
    ),
    MSG_SCALED_PRESSURE: _MessageDef(
        MSG_SCALED_PRESSURE,
        "SCALED_PRESSURE",
        "<Iffhh",
        (
            "time_boot_ms",
            "press_abs",
            "press_diff",
            "temperature",
            "temperature_press_diff",
        ),
        16,
        115,
    ),
    MSG_ATTITUDE: _MessageDef(
        MSG_ATTITUDE,
        "ATTITUDE",
        "<I6f",
        ("time_boot_ms", "roll", "pitch", "yaw", "rollspeed", "pitchspeed", "yawspeed"),
        28,
        39,
    ),
    # Full MAVLink 2 common dialect layout (48B, including float[4] repr_offset_q extension;
    # 32B base frames decode cleanly via MAVLink 2 zero-extension).
    MSG_ATTITUDE_QUATERNION: _MessageDef(
        MSG_ATTITUDE_QUATERNION,
        "ATTITUDE_QUATERNION",
        "<Ifffffff4f",
        (
            "time_boot_ms",
            "q1",
            "q2",
            "q3",
            "q4",
            "rollspeed",
            "pitchspeed",
            "yawspeed",
            "repr_offset_q",
        ),
        48,
        246,
        array_fields=(("repr_offset_q", 4),),
    ),
    MSG_LOCAL_POSITION_NED: _MessageDef(
        MSG_LOCAL_POSITION_NED,
        "LOCAL_POSITION_NED",
        "<I6f",
        ("time_boot_ms", "x", "y", "z", "vx", "vy", "vz"),
        28,
        185,
    ),
    MSG_GLOBAL_POSITION_INT: _MessageDef(
        MSG_GLOBAL_POSITION_INT,
        "GLOBAL_POSITION_INT",
        "<IiiiihhhH",
        ("time_boot_ms", "lat", "lon", "alt", "relative_alt", "vx", "vy", "vz", "hdg"),
        28,
        104,
    ),
    # Full MAVLink 2 common dialect layout (37B, including servo9_raw..servo16_raw
    # extension fields; 21B base payloads decode cleanly via MAVLink 2 zero-extension).
    MSG_SERVO_OUTPUT_RAW: _MessageDef(
        MSG_SERVO_OUTPUT_RAW,
        "SERVO_OUTPUT_RAW",
        "<I8HB8H",
        (
            "time_usec",
            "servo1_raw",
            "servo2_raw",
            "servo3_raw",
            "servo4_raw",
            "servo5_raw",
            "servo6_raw",
            "servo7_raw",
            "servo8_raw",
            "port",
            "servo9_raw",
            "servo10_raw",
            "servo11_raw",
            "servo12_raw",
            "servo13_raw",
            "servo14_raw",
            "servo15_raw",
            "servo16_raw",
        ),
        37,
        222,
    ),
    # MAVLink 2 common dialect layout (6B, including total/mission_state/mission_mode
    # extensions; 2B base payloads decode cleanly via MAVLink 2 zero-extension).
    MSG_MISSION_CURRENT: _MessageDef(
        MSG_MISSION_CURRENT,
        "MISSION_CURRENT",
        "<HHBB",
        ("seq", "total", "mission_state", "mission_mode"),
        6,
        28,
    ),
    MSG_NAV_CONTROLLER_OUTPUT: _MessageDef(
        MSG_NAV_CONTROLLER_OUTPUT,
        "NAV_CONTROLLER_OUTPUT",
        "<5fhhH",
        (
            "nav_roll",
            "nav_pitch",
            "alt_error",
            "aspd_error",
            "xtrack_error",
            "nav_bearing",
            "target_bearing",
            "wp_dist",
        ),
        26,
        183,
    ),
    MSG_RC_CHANNELS: _MessageDef(
        MSG_RC_CHANNELS,
        "RC_CHANNELS",
        "<I18HBB",
        ("time_boot_ms",) + tuple(f"chan{i}_raw" for i in range(1, 19)) + ("chancount", "rssi"),
        42,
        118,
    ),
    MSG_VFR_HUD: _MessageDef(
        MSG_VFR_HUD,
        "VFR_HUD",
        "<ffffhH",
        ("airspeed", "groundspeed", "alt", "climb", "heading", "throttle"),
        20,
        20,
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
    MSG_ATTITUDE_TARGET: _MessageDef(
        MSG_ATTITUDE_TARGET,
        "ATTITUDE_TARGET",
        "<I4fffffB",
        (
            "time_boot_ms",
            "q",
            "body_roll_rate",
            "body_pitch_rate",
            "body_yaw_rate",
            "thrust",
            "type_mask",
        ),
        37,
        22,
        array_fields=(("q", 4),),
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
    MSG_POSITION_TARGET_LOCAL_NED: _MessageDef(
        MSG_POSITION_TARGET_LOCAL_NED,
        "POSITION_TARGET_LOCAL_NED",
        "<I11fHB",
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
            "coordinate_frame",
        ),
        51,
        140,
    ),
    MSG_SCALED_IMU2: _MessageDef(
        MSG_SCALED_IMU2,
        "SCALED_IMU2",
        "<Ihhhhhhhhhh",
        (
            "time_boot_ms",
            "xacc",
            "yacc",
            "zacc",
            "xgyro",
            "ygyro",
            "zgyro",
            "xmag",
            "ymag",
            "zmag",
            "temperature",
        ),
        24,
        76,
    ),
    MSG_POWER_STATUS: _MessageDef(
        MSG_POWER_STATUS,
        "POWER_STATUS",
        "<HHH",
        ("Vcc", "Vservo", "flags"),
        6,
        203,
    ),
    MSG_DISTANCE_SENSOR: _MessageDef(
        MSG_DISTANCE_SENSOR,
        "DISTANCE_SENSOR",
        "<IHHHBBBBff4fB",
        (
            "time_boot_ms",
            "min_distance",
            "max_distance",
            "current_distance",
            "type",
            "id",
            "orientation",
            "covariance",
            "horizontal_fov",
            "vertical_fov",
            "quaternion",
            "signal_quality",
        ),
        39,
        85,
        array_fields=(("quaternion", 4),),
    ),
    MSG_SCALED_PRESSURE2: _MessageDef(
        MSG_SCALED_PRESSURE2,
        "SCALED_PRESSURE2",
        "<Iffhh",
        (
            "time_boot_ms",
            "press_abs",
            "press_diff",
            "temperature",
            "temperature_press_diff",
        ),
        16,
        195,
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
    # Full MAVLink 2 common dialect layout (54B, including time_remaining, charge_state,
    # voltages_ext[4], mode, and fault_bitmask extensions): 36B base payloads decode
    # cleanly via MAVLink 2 zero-extension.
    MSG_BATTERY_STATUS: _MessageDef(
        MSG_BATTERY_STATUS,
        "BATTERY_STATUS",
        "<iih10HhBBBbiB4HBI",
        (
            "current_consumed",
            "energy_consumed",
            "temperature",
            "voltages",
            "current_battery",
            "id",
            "battery_function",
            "type",
            "battery_remaining",
            "time_remaining",
            "charge_state",
            "voltages_ext",
            "mode",
            "fault_bitmask",
        ),
        54,
        154,
        array_fields=(
            ("voltages", BATTERY_VOLTAGES_LEN),
            ("voltages_ext", BATTERY_VOLTAGES_EXT_LEN),
        ),
    ),
    # Full MAVLink 2 common dialect layout (78B, including uid2[18] extension;
    # 60B base payloads decode cleanly via MAVLink 2 zero-extension).
    MSG_AUTOPILOT_VERSION: _MessageDef(
        MSG_AUTOPILOT_VERSION,
        "AUTOPILOT_VERSION",
        "<QQIIIIHH8s8s8s18s",
        (
            "capabilities",
            "uid",
            "flight_sw_version",
            "middleware_sw_version",
            "os_sw_version",
            "board_version",
            "vendor_id",
            "product_id",
            "flight_custom_version",
            "middleware_custom_version",
            "os_custom_version",
            "uid2",
        ),
        78,
        178,
        bytes_fields=(
            ("flight_custom_version", AUTOPILOT_CUSTOM_VERSION_LEN),
            ("middleware_custom_version", AUTOPILOT_CUSTOM_VERSION_LEN),
            ("os_custom_version", AUTOPILOT_CUSTOM_VERSION_LEN),
            ("uid2", AUTOPILOT_UID2_LEN),
        ),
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
    # Second ardupilotmega-dialect message in the bridge (28B, zero lat/lon).
    MSG_AHRS: _MessageDef(
        MSG_AHRS,
        "AHRS",
        "<7f",
        (
            "omegaIx",
            "omegaIy",
            "omegaIz",
            "accel_weight",
            "renorm_val",
            "error_rp",
            "error_yaw",
        ),
        28,
        127,
    ),
    # First ardupilotmega-dialect message in the bridge (26B, including the float32
    # airspeed_variance extension; 22B base payloads decode cleanly via MAVLink 2
    # zero-extension). ArduCopter 4.5.7 and 4.6.3 emit EKF_STATUS_REPORT (193) and
    # do not emit PX4-only ESTIMATOR_STATUS (230).
    MSG_EKF_STATUS_REPORT: _MessageDef(
        MSG_EKF_STATUS_REPORT,
        "EKF_STATUS_REPORT",
        "<5fHf",
        (
            "velocity_variance",
            "pos_horiz_variance",
            "pos_vert_variance",
            "compass_variance",
            "terrain_alt_variance",
            "flags",
            "airspeed_variance",
        ),
        26,
        71,
    ),
    MSG_VIBRATION: _MessageDef(
        MSG_VIBRATION,
        "VIBRATION",
        "<Q3f3I",
        (
            "time_usec",
            "vibration_x",
            "vibration_y",
            "vibration_z",
            "clipping_0",
            "clipping_1",
            "clipping_2",
        ),
        32,
        90,
    ),
    MSG_HOME_POSITION: _MessageDef(
        MSG_HOME_POSITION,
        "HOME_POSITION",
        "<iiifff4ffffQ",
        (
            "latitude",
            "longitude",
            "altitude",
            "x",
            "y",
            "z",
            "q",
            "approach_x",
            "approach_y",
            "approach_z",
            "time_usec",
        ),
        60,
        104,
        array_fields=(("q", 4),),
    ),
    MSG_EXTENDED_SYS_STATE: _MessageDef(
        MSG_EXTENDED_SYS_STATE,
        "EXTENDED_SYS_STATE",
        "<BB",
        ("vtol_state", "landed_state"),
        2,
        130,
    ),
    MSG_STATUSTEXT: _MessageDef(
        MSG_STATUSTEXT,
        "STATUSTEXT",
        "<B50sHB",
        ("severity", "text", "id", "chunk_seq"),
        54,
        83,
        bytes_fields=(("text", STATUSTEXT_MAX_LEN),),
    ),
    MSG_SETUP_SIGNING: _MessageDef(
        MSG_SETUP_SIGNING,
        "SETUP_SIGNING",
        "<QBB32s",
        ("initial_timestamp", "target_system", "target_component", "secret_key"),
        42,
        71,
        bytes_fields=(("secret_key", SIGNATURE_SECRET_KEY_LEN),),
    ),
    MSG_OBSTACLE_DISTANCE: _MessageDef(
        MSG_OBSTACLE_DISTANCE,
        "OBSTACLE_DISTANCE",
        "<Q72HHHBBffB",
        (
            "time_usec",
            "distances",
            "min_distance",
            "max_distance",
            "sensor_type",
            "increment",
            "increment_f",
            "angle_offset",
            "frame",
        ),
        167,
        23,
        array_fields=(("distances", OBSTACLE_DISTANCE_BINS),),
    ),
    # Third ardupilotmega-dialect message in the bridge (44B, zero geo/UID/epoch).
    # Wire order puts the five uint16[4] arrays first in declaration order, then uint8[4] temperature.
    MSG_ESC_TELEMETRY_1_TO_4: _MessageDef(
        MSG_ESC_TELEMETRY_1_TO_4,
        "ESC_TELEMETRY_1_TO_4",
        "<4H4H4H4H4H4B",
        (
            "voltage",
            "current",
            "totalcurrent",
            "rpm",
            "count",
            "temperature",
        ),
        44,
        144,
        array_fields=(
            ("voltage", ESC_TELEMETRY_CHANNELS),
            ("current", ESC_TELEMETRY_CHANNELS),
            ("totalcurrent", ESC_TELEMETRY_CHANNELS),
            ("rpm", ESC_TELEMETRY_CHANNELS),
            ("count", ESC_TELEMETRY_CHANNELS),
            ("temperature", ESC_TELEMETRY_CHANNELS),
        ),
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


def _check_finite_float32(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FrameError(f"{name} must be a finite number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise FrameError(f"{name} must be a finite number") from exc
    if not math.isfinite(out):
        raise FrameError(f"{name} must be a finite number")
    try:
        packed = struct.pack("<f", out)
    except OverflowError as exc:
        raise FrameError(f"{name} overflows float32") from exc
    if not math.isfinite(struct.unpack("<f", packed)[0]):
        raise FrameError(f"{name} overflows float32")
    return out


def _check_non_negative_float32(value: object, name: str) -> float:
    out = _check_finite_float32(value, name)
    if out < 0.0:
        raise FrameError(f"{name} must be a finite non-negative number")
    return out


def _encode_param_id(param_id: str | bytes | bytearray, *, allow_empty: bool) -> bytes:
    """Validate and normalize a MAVLink 16-byte printable ASCII parameter name."""
    if isinstance(param_id, str):
        if "\x00" in param_id:
            raise FrameError("param_id must not contain NUL characters")
        try:
            raw = param_id.encode("ascii")
        except UnicodeEncodeError as exc:
            raise FrameError("param_id must be printable ASCII") from exc
    elif isinstance(param_id, (bytes, bytearray)):
        raw = bytes(param_id)
    else:
        raise FrameError("param_id must be str or bytes")
    if len(raw) > PARAM_ID_MAX_LEN:
        raise FrameError(f"param_id length {len(raw)} exceeds {PARAM_ID_MAX_LEN}")
    if b"\x00" in raw:
        prefix, tail = raw.split(b"\x00", 1)
        if any(byte != 0 for byte in tail):
            raise FrameError("param_id must not contain non-NUL bytes after NUL terminator")
    else:
        prefix = raw
    if not allow_empty and not prefix:
        raise FrameError("param_id must be non-empty")
    if any(byte < 0x20 or byte > 0x7E for byte in prefix):
        raise FrameError("param_id must contain only printable ASCII characters")
    return prefix


def signing_timestamp_now(wall_clock_s: float | None = None) -> int:
    """Current MAVLink 2 signing timestamp in 10 us ticks since 2015-01-01T00:00:00Z."""
    now_s = time.time() if wall_clock_s is None else wall_clock_s
    if isinstance(now_s, bool) or not isinstance(now_s, (int, float)) or not math.isfinite(now_s):
        raise ValueError("wall_clock_s must be finite")
    ticks = int(max(0.0, float(now_s) - SIGNATURE_EPOCH_OFFSET_S) * 100_000)
    return min(SIGNATURE_TIMESTAMP_MAX, ticks)


class MavlinkSigning:
    """Opt-in pure-stdlib MAVLink 2 SHA-256-48 packet signing and replay protection.

    Follows the MAVLink 2 signing specification (13-byte tail: 1-byte link_id,
    6-byte little-endian 48-bit timestamp in 10 us units since 2015-01-01 UTC,
    and 6-byte truncated SHA-256 over secret_key + wire frame before signature).
    Cryptographic verification always runs before mutating per-stream timestamp
    state so unauthenticated forged packets cannot poison replay windows.
    """

    def __init__(
        self,
        secret_key: bytes | bytearray,
        *,
        link_id: int = 1,
        initial_timestamp: int | None = None,
        allow_unsigned: bool = False,
        sign_outgoing: bool = True,
        accept_unsigned_msgids: Iterable[int] = (),
    ) -> None:
        if not isinstance(secret_key, (bytes, bytearray)):
            raise ValueError("secret_key must be 32 bytes")
        key_bytes = bytes(secret_key)
        if len(key_bytes) != SIGNATURE_SECRET_KEY_LEN:
            raise ValueError(f"secret_key must be exactly {SIGNATURE_SECRET_KEY_LEN} bytes")
        if not any(key_bytes):
            raise ValueError("secret_key must not be all zeros")
        _check_int(link_id, "link_id", 0, 255)
        if not isinstance(allow_unsigned, bool):
            raise ValueError("allow_unsigned must be a bool")
        if not isinstance(sign_outgoing, bool):
            raise ValueError("sign_outgoing must be a bool")
        ts = signing_timestamp_now() if initial_timestamp is None else initial_timestamp
        _check_int(ts, "initial_timestamp", 0, SIGNATURE_TIMESTAMP_MAX)
        allowed_ids: set[int] = set()
        for msgid in accept_unsigned_msgids:
            allowed_ids.add(_check_int(msgid, "accept_unsigned_msgids", 0, 0xFFFFFF))
        self._secret_key = key_bytes
        self._link_id = link_id
        self._timestamp = ts
        self._allow_unsigned = allow_unsigned
        self._sign_outgoing = sign_outgoing
        self._accept_unsigned_msgids = frozenset(allowed_ids)
        self._stream_timestamps: dict[tuple[int, int, int], int] = {}
        self._lock = threading.RLock()

    def __repr__(self) -> str:
        return (
            f"MavlinkSigning(link_id={self._link_id}, "
            f"allow_unsigned={self._allow_unsigned}, sign_outgoing={self._sign_outgoing})"
        )

    @property
    def link_id(self) -> int:
        return self._link_id

    @property
    def allow_unsigned(self) -> bool:
        return self._allow_unsigned

    @property
    def sign_outgoing(self) -> bool:
        return self._sign_outgoing

    @property
    def timestamp(self) -> int:
        with self._lock:
            return self._timestamp

    def sync_timestamp(self, timestamp: int) -> int:
        """Monotonically advance outgoing signing timestamp to at least `timestamp`."""
        _check_int(timestamp, "timestamp", 0, SIGNATURE_TIMESTAMP_MAX)
        with self._lock:
            if timestamp > self._timestamp:
                self._timestamp = timestamp
            return self._timestamp

    def stream_timestamp(self, link_id: int, sysid: int, compid: int) -> int | None:
        """Last accepted timestamp for `(link_id, sysid, compid)`, or None."""
        with self._lock:
            return self._stream_timestamps.get((link_id, sysid, compid))

    def derive_link(
        self,
        link_id: int,
        *,
        initial_timestamp: int | None = None,
        allow_unsigned: bool | None = None,
        sign_outgoing: bool | None = None,
        accept_unsigned_msgids: Iterable[int] | None = None,
    ) -> "MavlinkSigning":
        """Create an independent signing state sharing the same secret key on another link_id."""
        with self._lock:
            if initial_timestamp is None:
                if self._timestamp > SIGNATURE_TIMESTAMP_MAX:
                    raise SignatureError("signing timestamp exhausted 48-bit range")
                ts = self._timestamp
            else:
                ts = initial_timestamp
            key_bytes = self._secret_key
            allow_u = self._allow_unsigned if allow_unsigned is None else allow_unsigned
            sign_o = self._sign_outgoing if sign_outgoing is None else sign_outgoing
            accept_u = (
                self._accept_unsigned_msgids
                if accept_unsigned_msgids is None
                else accept_unsigned_msgids
            )
        return MavlinkSigning(
            key_bytes,
            link_id=link_id,
            initial_timestamp=ts,
            allow_unsigned=allow_u,
            sign_outgoing=sign_o,
            accept_unsigned_msgids=accept_u,
        )

    def setup_signing_payload(
        self,
        *,
        seq: int,
        target_system: int = 1,
        target_component: int = 1,
        initial_timestamp: int | None = None,
        sysid: int = 1,
        compid: int = 1,
        signing: "MavlinkSigning | None" = None,
    ) -> tuple[int, bytes]:
        """Encode a SETUP_SIGNING frame for this key without exposing the raw key attribute."""
        with self._lock:
            if initial_timestamp is None:
                if self._timestamp > SIGNATURE_TIMESTAMP_MAX:
                    raise SignatureError("signing timestamp exhausted 48-bit range")
                ts = self._timestamp
            else:
                ts = initial_timestamp
            key_bytes = self._secret_key
        _check_int(ts, "initial_timestamp", 0, SIGNATURE_TIMESTAMP_MAX)
        frame = encode_setup_signing(
            seq=seq,
            target_system=target_system,
            target_component=target_component,
            secret_key=key_bytes,
            initial_timestamp=ts,
            sysid=sysid,
            compid=compid,
            signing=signing,
        )
        return ts, frame

    def sign_frame(self, frame_without_sig: bytes) -> bytes:
        """Append MAVLink 2 link_id, 48-bit timestamp, and 6-byte SHA-256 signature."""
        with self._lock:
            if self._timestamp > SIGNATURE_TIMESTAMP_MAX:
                raise SignatureError("signing timestamp exhausted 48-bit range")
            ts = self._timestamp
            tail_prefix = bytes((self._link_id,)) + ts.to_bytes(6, "little")
            digest = hashlib.sha256(self._secret_key + frame_without_sig + tail_prefix).digest()[:6]
            self._timestamp = ts + 1
            return frame_without_sig + tail_prefix + digest

    def verify_frame(
        self,
        datagram: bytes,
        *,
        sysid: int,
        compid: int,
        msgid: int,
        commit: bool = True,
    ) -> tuple[int, int] | None:
        """Verify MAVLink 2 signature and replay window on a structurally valid datagram.

        Returns `(link_id, timestamp)` for a signed frame, or `None` for an allowed
        unsigned frame. Raises `SignatureError` on unsigned rejection, MAC mismatch,
        replay, or out-of-window timestamps without mutating state.
        """
        _check_int(sysid, "sysid", 0, 255)
        _check_int(compid, "compid", 0, 255)
        _check_int(msgid, "msgid", 0, 0xFFFFFF)
        if len(datagram) < HEADER_LEN + CHECKSUM_LEN:
            raise FrameError(f"frame too short: {len(datagram)} bytes")
        incompat_flags = datagram[2]
        if not (incompat_flags & MAVLINK_IFLAG_SIGNED):
            if self._allow_unsigned or msgid in self._accept_unsigned_msgids:
                return None
            raise SignatureError("unsigned frame rejected while signing is active")
        if len(datagram) < HEADER_LEN + 1 + CHECKSUM_LEN + SIGNATURE_LEN:
            raise SignatureError("signed frame missing 13-byte signature block")
        sig_block = datagram[-SIGNATURE_LEN:]
        link_id = sig_block[0]
        timestamp = int.from_bytes(sig_block[1:7], "little")
        received_sig = sig_block[7:13]
        expected_sig = hashlib.sha256(self._secret_key + datagram[:-6]).digest()[:6]
        if not hmac.compare_digest(expected_sig, received_sig):
            raise SignatureError("invalid MAVLink 2 signature")
        stream_key = (link_id, sysid, compid)
        with self._lock:
            last_ts = self._stream_timestamps.get(stream_key)
            if last_ts is not None:
                if timestamp <= last_ts:
                    raise SignatureError(
                        f"replayed or out-of-order signature timestamp {timestamp} <= {last_ts}"
                    )
            elif timestamp + SIGNATURE_NEW_STREAM_WINDOW_10US < self._timestamp:
                raise SignatureError("new signing stream timestamp more than 60 s behind")
            if commit:
                self._stream_timestamps[stream_key] = timestamp
                if timestamp > self._timestamp:
                    self._timestamp = timestamp
        return (link_id, timestamp)

    def commit_frame(self, link_id: int, sysid: int, compid: int, timestamp: int) -> None:
        """Atomically commit a previously verified signature timestamp after CRC checks pass."""
        _check_int(link_id, "link_id", 0, 255)
        _check_int(sysid, "sysid", 0, 255)
        _check_int(compid, "compid", 0, 255)
        _check_int(timestamp, "timestamp", 0, SIGNATURE_TIMESTAMP_MAX)
        stream_key = (link_id, sysid, compid)
        with self._lock:
            last_ts = self._stream_timestamps.get(stream_key)
            if last_ts is not None:
                if timestamp <= last_ts:
                    raise SignatureError(
                        f"replayed or out-of-order signature timestamp {timestamp} <= {last_ts}"
                    )
            elif timestamp + SIGNATURE_NEW_STREAM_WINDOW_10US < self._timestamp:
                raise SignatureError("new signing stream timestamp more than 60 s behind")
            self._stream_timestamps[stream_key] = timestamp
            if timestamp > self._timestamp:
                self._timestamp = timestamp


def _coerce_fields(
    definition: _MessageDef,
    fields: Sequence[float | bytes | Sequence[float]] | Mapping[str, float | bytes | Sequence[float]],
) -> list[float | bytes]:
    if isinstance(fields, Mapping):
        missing = [name for name in definition.field_names if name not in fields]
        extra = [name for name in fields if name not in definition.field_names]
        if missing:
            raise MavlinkError(f"{definition.name}: missing fields {missing}")
        if extra:
            raise MavlinkError(f"{definition.name}: unknown fields {extra}")
        values: list[float | bytes | Sequence[float]] = [
            fields[name] for name in definition.field_names
        ]
    else:
        values = list(fields)
        if len(values) != len(definition.field_names):
            raise MavlinkError(
                f"{definition.name}: expected {len(definition.field_names)} fields, got {len(values)}"
            )
    bytes_limits = dict(definition.bytes_fields)
    array_lengths = dict(definition.array_fields)
    out: list[float | bytes] = []
    for name, value in zip(definition.field_names, values):
        max_bytes = bytes_limits.get(name)
        arr_len = array_lengths.get(name)
        if max_bytes is not None:
            if not isinstance(value, (bytes, bytearray)):
                raise MavlinkError(f"{definition.name}.{name} must be bytes")
            raw = bytes(value)
            if len(raw) > max_bytes:
                raise MavlinkError(
                    f"{definition.name}.{name} length {len(raw)} exceeds {max_bytes}"
                )
            out.append(raw)
        elif arr_len is not None:
            if not isinstance(value, Sequence) or isinstance(
                value, (str, bytes, bytearray, memoryview)
            ):
                raise MavlinkError(
                    f"{definition.name}.{name} must be a sequence of {arr_len} numbers"
                )
            if len(value) != arr_len:
                raise MavlinkError(
                    f"{definition.name}.{name} expected {arr_len} elements, got {len(value)}"
                )
            for idx, elem in enumerate(value):
                if isinstance(elem, bool) or not isinstance(elem, (int, float)):
                    raise MavlinkError(f"{definition.name}.{name}[{idx}] must be a number")
                if not math.isfinite(elem):
                    raise MavlinkError(f"{definition.name}.{name}[{idx}] must be finite")
                out.append(elem)
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise MavlinkError(f"{definition.name}.{name} must be a number")
            if not math.isfinite(value):
                raise MavlinkError(f"{definition.name}.{name} must be finite")
            out.append(value)
    return out


def encode_message(
    msgid: int,
    fields: Sequence[float | bytes | Sequence[float]] | Mapping[str, float | bytes | Sequence[float]],
    *,
    seq: int,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode one MAVLink 2 datagram, truncating trailing zero payload bytes."""
    definition = _MESSAGES.get(msgid)
    if definition is None:
        raise UnknownMessageError(f"unknown message id {msgid}", msgid=msgid)
    if signing is not None and not isinstance(signing, MavlinkSigning):
        raise MavlinkError("signing must be a MavlinkSigning instance or None")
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
    incompat = MAVLINK_IFLAG_SIGNED if (signing is not None and signing.sign_outgoing) else 0
    header = bytes((MAVLINK_V2_STX, len(payload), incompat, 0, seq, sysid, compid))
    header += msgid.to_bytes(3, "little")
    body = header[1:] + payload
    crc = mavlink_crc(body, definition.crc_extra)
    frame = header + payload + bytes((crc & 0xFF, crc >> 8))
    if incompat and signing is not None:
        return signing.sign_frame(frame)
    return frame


@dataclass(frozen=True)
class MavlinkFrame:
    """One strictly decoded MAVLink 2 frame."""

    seq: int
    sysid: int
    compid: int
    msgid: int
    payload: bytes
    fields: Mapping[str, float | bytes | tuple[float, ...]]
    incompat_flags: int
    compat_flags: int
    signed: bool = False
    signature_link_id: int | None = None
    signature_timestamp: int | None = None


@dataclass(frozen=True)
class AttitudeState:
    """Read-only ATTITUDE snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    rollspeed_rps: float
    pitchspeed_rps: float
    yawspeed_rps: float
    updated_s: float

    @property
    def max_tilt_deg(self) -> float:
        """Maximum absolute roll or pitch tilt angle in degrees."""
        return max(abs(self.roll_deg), abs(self.pitch_deg))

    @property
    def total_tilt_deg(self) -> float:
        """True 3D body tilt angle from vertical in degrees (guarded against >180 deg wrap)."""
        axis_max = self.max_tilt_deg
        if axis_max >= 180.0:
            return axis_max
        cos_tilt = max(
            -1.0,
            min(
                1.0,
                math.cos(math.radians(self.roll_deg)) * math.cos(math.radians(self.pitch_deg)),
            ),
        )
        return max(axis_max, math.degrees(math.acos(cos_tilt)))


@dataclass(frozen=True)
class StatusText:
    """Read-only STATUSTEXT snapshot decoded from accepted autopilot frames."""

    severity: int
    text: str
    chunk_id: int
    chunk_seq: int
    updated_s: float


@dataclass(frozen=True)
class ReassembledStatusText:
    """Read-only MAVLink 2 STATUSTEXT message reassembled from raw byte chunks."""

    severity: int
    text: str
    chunk_id: int
    chunk_count: int
    updated_s: float


@dataclass
class _PendingStatusText:
    severity: int
    chunks: dict[int, bytes]
    final_seq: int | None
    first_s: float
    last_s: float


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
class PendingCommand:
    """Read-only record of an outbound COMMAND_LONG and its latest correlated ACK."""

    command: int
    confirmation: int
    sent_s: float
    attempts: int
    ack: CommandAck | None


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

    def sensor_healthy(self, sensor_bit: int) -> bool:
        """True when all bits in `sensor_bit` are present, enabled, and healthy in SYS_STATUS."""
        _check_int(sensor_bit, "sensor_bit", 1, 0xFFFFFFFF)
        return (
            (self.onboard_control_sensors_present & sensor_bit) == sensor_bit
            and (self.onboard_control_sensors_enabled & sensor_bit) == sensor_bit
            and (self.onboard_control_sensors_health & sensor_bit) == sensor_bit
        )


@dataclass(frozen=True)
class BatteryStatus:
    """Read-only BATTERY_STATUS (ID 147) snapshot decoded from accepted autopilot frames."""

    battery_id: int
    battery_function: int
    battery_type: int
    temperature_cdeg: int
    voltages_mv: tuple[int, ...]
    voltages_ext_mv: tuple[int, ...]
    current_battery_ca: int
    current_consumed_mah: int
    energy_consumed_hj: int
    battery_remaining_pct: int | None
    time_remaining_s: int
    charge_state: int
    mode: int
    fault_bitmask: int
    updated_s: float

    @property
    def pack_voltage_v(self) -> float | None:
        """Pack voltage in volts across valid cell slots, or None if no valid cell reported."""
        valid_main = [v for v in self.voltages_mv if 0 <= v < BATTERY_CELL_VOLTAGE_OVERFLOW_MV]
        valid_ext = [v for v in self.voltages_ext_mv if 0 < v < BATTERY_CELL_VOLTAGE_OVERFLOW_MV]
        if not valid_main and not valid_ext:
            return None
        return (sum(valid_main) + sum(valid_ext)) / 1000.0

    @property
    def temperature_c(self) -> float | None:
        """Battery temperature in degrees Celsius, or None when INT16_MAX (32767)."""
        if self.temperature_cdeg == BATTERY_TEMP_INVALID_CDEG:
            return None
        return self.temperature_cdeg / 100.0

    @property
    def is_healthy(self) -> bool:
        """True only when charge_state is OK and fault_bitmask is zero."""
        return self.charge_state == MAV_BATTERY_CHARGE_STATE_OK and self.fault_bitmask == 0

    @property
    def is_low_or_worse(self) -> bool:
        """True when charge_state is LOW/CRITICAL/EMERGENCY/FAILED/UNHEALTHY or fault_bitmask != 0."""
        return (
            self.charge_state
            in (
                MAV_BATTERY_CHARGE_STATE_LOW,
                MAV_BATTERY_CHARGE_STATE_CRITICAL,
                MAV_BATTERY_CHARGE_STATE_EMERGENCY,
                MAV_BATTERY_CHARGE_STATE_FAILED,
                MAV_BATTERY_CHARGE_STATE_UNHEALTHY,
            )
            or self.fault_bitmask != 0
        )


@dataclass(frozen=True)
class EkfStatusReport:
    """Read-only EKF_STATUS_REPORT (ID 193, ardupilotmega) snapshot from accepted autopilot frames."""

    flags: int
    velocity_variance: float
    pos_horiz_variance: float
    pos_vert_variance: float
    compass_variance: float
    terrain_alt_variance: float
    airspeed_variance: float
    updated_s: float

    @property
    def has_attitude(self) -> bool:
        return bool(self.flags & EKF_ATTITUDE)

    @property
    def has_velocity_horiz(self) -> bool:
        return bool(self.flags & EKF_VELOCITY_HORIZ)

    @property
    def has_pos_horiz_abs(self) -> bool:
        return bool(self.flags & EKF_POS_HORIZ_ABS)

    @property
    def const_pos_mode(self) -> bool:
        return bool(self.flags & EKF_CONST_POS_MODE)

    @property
    def uninitialized(self) -> bool:
        return bool(self.flags & EKF_UNINITIALIZED)

    @property
    def gps_glitching(self) -> bool:
        return bool(self.flags & EKF_GPS_GLITCHING)

    @property
    def is_healthy(self) -> bool:
        """True when attitude, horizontal velocity, and absolute horizontal position are valid without fault flags."""
        return (
            self.has_attitude
            and self.has_velocity_horiz
            and self.has_pos_horiz_abs
            and not (self.const_pos_mode or self.uninitialized or self.gps_glitching)
        )

    @property
    def max_variance(self) -> float:
        """Maximum variance ratio across all six EKF innovation variance fields."""
        vals = (
            self.velocity_variance,
            self.pos_horiz_variance,
            self.pos_vert_variance,
            self.compass_variance,
            self.terrain_alt_variance,
            self.airspeed_variance,
        )
        if any(math.isnan(v) or v < 0.0 for v in vals):
            return float("nan")
        return max(vals)


@dataclass(frozen=True)
class VibrationState:
    """Read-only VIBRATION (ID 241) snapshot decoded from accepted autopilot frames."""

    time_usec: int
    vibration_x: float
    vibration_y: float
    vibration_z: float
    clipping_0: int
    clipping_1: int
    clipping_2: int
    updated_s: float

    @property
    def max_vibration_mps2(self) -> float:
        """Maximum single-axis vibration level in m/s^2."""
        vals = (self.vibration_x, self.vibration_y, self.vibration_z)
        if any(math.isnan(v) or v < 0.0 for v in vals):
            return float("nan")
        return max(vals)

    @property
    def total_clipping(self) -> int:
        """Total accelerometer clipping count across all three IMU instances."""
        return self.clipping_0 + self.clipping_1 + self.clipping_2


@dataclass(frozen=True)
class DistanceSensor:
    """Read-only DISTANCE_SENSOR snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    min_distance_cm: int
    max_distance_cm: int
    current_distance_cm: int
    sensor_type: int
    sensor_id: int
    orientation: int
    covariance: int
    signal_quality: int
    updated_s: float

    @property
    def min_distance_m(self) -> float:
        return self.min_distance_cm / 100.0

    @property
    def max_distance_m(self) -> float:
        return self.max_distance_cm / 100.0

    @property
    def in_range(self) -> bool:
        """True when current_distance_cm is valid (not 0xFFFF) and within min..max bounds."""
        return (
            self.current_distance_cm != UINT16_UNKNOWN
            and self.max_distance_cm > 0
            and self.min_distance_cm <= self.current_distance_cm <= self.max_distance_cm
        )

    @property
    def current_distance_m(self) -> float | None:
        """Distance in meters when in_range, else None (fail-closed)."""
        if not self.in_range:
            return None
        return self.current_distance_cm / 100.0


@dataclass(frozen=True)
class HomePosition:
    """Read-only HOME_POSITION snapshot decoded from accepted autopilot frames.

    Per MAVLink common `HOME_POSITION` (and ArduPilot `GCS_MAVLINK::send_home_position`),
    unused orientation quaternions `q` and unavailable local NED coordinates `x/y/z`
    arrive as IEEE-754 `NaN` on the wire; those map to `None` here while infinities
    are rejected fail-closed.
    """

    lat_deg: float
    lon_deg: float
    alt_m: float
    x_m: float | None
    y_m: float | None
    z_m: float | None
    q: tuple[float, float, float, float] | None
    approach_x_m: float | None
    approach_y_m: float | None
    approach_z_m: float | None
    time_usec: int
    updated_s: float


@dataclass(frozen=True)
class GpsRaw:
    """Read-only GPS_RAW_INT snapshot decoded from accepted autopilot frames."""

    time_usec: int
    lat_deg: float
    lon_deg: float
    alt_m: float
    eph_raw: int
    epv_raw: int
    vel_raw: int
    cog_raw: int
    fix_type: int
    satellites_visible: int
    h_acc_m: float
    v_acc_m: float
    updated_s: float

    @property
    def has_3d_fix(self) -> bool:
        """True when fix_type reports at least a 3D GNSS fix (`fix_type >= 3`)."""
        return self.fix_type >= GPS_FIX_TYPE_3D

    @property
    def eph_m(self) -> float | None:
        """Horizontal DOP / accuracy proxy scaled by 1/100, or None when UINT16_MAX."""
        return None if self.eph_raw == UINT16_UNKNOWN else self.eph_raw / 100.0

    @property
    def epv_m(self) -> float | None:
        """Vertical DOP / accuracy proxy scaled by 1/100, or None when UINT16_MAX."""
        return None if self.epv_raw == UINT16_UNKNOWN else self.epv_raw / 100.0

    @property
    def vel_mps(self) -> float | None:
        """Ground speed in m/s, or None when UINT16_MAX."""
        return None if self.vel_raw == UINT16_UNKNOWN else self.vel_raw / 100.0

    @property
    def cog_deg(self) -> float | None:
        """Course over ground in degrees [0, 360), or None when unknown/out-of-range."""
        return None if self.cog_raw > 36000 else (self.cog_raw / 100.0) % 360.0


@dataclass(frozen=True)
class GlobalPosition:
    """Read-only GLOBAL_POSITION_INT snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    lat_deg: float
    lon_deg: float
    alt_m: float
    relative_alt_m: float
    vx_mps: float
    vy_mps: float
    vz_mps: float
    hdg_raw: int
    updated_s: float

    @property
    def hdg_deg(self) -> float | None:
        """Vehicle heading in degrees [0, 360), or None when unknown/out-of-range."""
        return None if self.hdg_raw > 36000 else (self.hdg_raw / 100.0) % 360.0


@dataclass(frozen=True)
class ExtendedSysState:
    """Read-only EXTENDED_SYS_STATE snapshot decoded from accepted autopilot frames."""

    vtol_state: int
    landed_state: int
    updated_s: float

    @property
    def is_on_ground(self) -> bool:
        return self.landed_state == MAV_LANDED_STATE_ON_GROUND

    @property
    def is_in_air(self) -> bool:
        return self.landed_state == MAV_LANDED_STATE_IN_AIR

    @property
    def is_takeoff(self) -> bool:
        return self.landed_state == MAV_LANDED_STATE_TAKEOFF

    @property
    def is_landing(self) -> bool:
        return self.landed_state == MAV_LANDED_STATE_LANDING


@dataclass(frozen=True)
class ParamValue:
    """Read-only PARAM_VALUE (ID 22) snapshot decoded from accepted autopilot frames.

    ArduPilot (`AP_ParamT::cast_to_float`) encodes `param_value` as a C numeric
    float-cast (NOT PX4 C-union bit-packing) while emitting
    `MAV_PARAM_TYPE_{INT8,INT16,INT32,REAL32}` in `param_type`.
    """

    param_id: str
    param_value: float
    param_type: int
    param_count: int
    param_index: int
    updated_s: float


@dataclass(frozen=True)
class VfrHud:
    """Read-only VFR_HUD (ID 74) snapshot decoded from accepted autopilot frames."""

    airspeed_mps: float
    groundspeed_mps: float
    heading_deg: int
    throttle_pct: int
    alt_m: float
    climb_mps: float
    updated_s: float


@dataclass(frozen=True)
class PowerStatus:
    """Read-only POWER_STATUS (ID 125) snapshot decoded from accepted autopilot frames."""

    vcc_mv: int
    vservo_mv: int
    flags: int
    updated_s: float

    @property
    def vcc_v(self) -> float | None:
        """5 V autopilot rail voltage in volts, or None when <= 0 or >= UINT16_MAX (unavailable)."""
        if self.vcc_mv <= 0 or self.vcc_mv >= UINT16_UNKNOWN:
            return None
        return self.vcc_mv / 1000.0

    @property
    def vservo_v(self) -> float | None:
        """Servo rail voltage in volts, or None when <= 0 or >= UINT16_MAX (unavailable)."""
        if self.vservo_mv <= 0 or self.vservo_mv >= UINT16_UNKNOWN:
            return None
        return self.vservo_mv / 1000.0

    @property
    def brick_valid(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_BRICK_VALID)

    @property
    def servo_valid(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_SERVO_VALID)

    @property
    def usb_connected(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_USB_CONNECTED)

    @property
    def periph_overcurrent(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_PERIPH_OVERCURRENT)

    @property
    def periph_hipower_overcurrent(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT)

    @property
    def changed(self) -> bool:
        return bool(self.flags & MAV_POWER_STATUS_CHANGED)


@dataclass(frozen=True)
class ServoOutputRaw:
    """Read-only SERVO_OUTPUT_RAW (ID 36) snapshot decoded from accepted autopilot frames."""

    time_usec: int
    port: int
    servos: tuple[int, ...]
    received_s: float

    @property
    def updated_s(self) -> float:
        return self.received_s

    @property
    def max_servo_raw_us(self) -> int:
        return max(self.servos) if self.servos else 0


@dataclass(frozen=True)
class AutopilotVersion:
    """Read-only AUTOPILOT_VERSION (ID 148) snapshot (hardware uid/uid2 intentionally omitted)."""

    capabilities: int
    flight_sw_version: int
    fw_major: int
    fw_minor: int
    fw_patch: int
    fw_type: int
    flight_custom_version_hex: str
    vendor_id: int
    product_id: int
    received_s: float

    @property
    def updated_s(self) -> float:
        return self.received_s

    @property
    def fw_version_str(self) -> str:
        return f"{self.fw_major}.{self.fw_minor}.{self.fw_patch}"

    @property
    def flight_custom_version_ascii(self) -> str | None:
        raw = bytes.fromhex(self.flight_custom_version_hex).split(b"\x00", 1)[0]
        if not raw or any(byte < 0x20 or byte > 0x7E for byte in raw):
            return None
        return raw.decode("ascii")

    def has_capabilities(self, required_mask: int) -> bool:
        _check_int(required_mask, "required_mask", 1, 0xFFFFFFFFFFFFFFFF)
        return (self.capabilities & required_mask) == required_mask


@dataclass(frozen=True)
class NavControllerOutput:
    """Read-only NAV_CONTROLLER_OUTPUT (ID 62) snapshot decoded from accepted autopilot frames."""

    nav_roll_deg: float
    nav_pitch_deg: float
    nav_bearing_deg: int
    target_bearing_deg: int
    wp_dist_m: int
    alt_error_m: float
    aspd_error_mps: float
    xtrack_error_m: float
    received_s: float

    @property
    def updated_s(self) -> float:
        return self.received_s


@dataclass(frozen=True)
class SystemTime:
    """Read-only SYSTEM_TIME (ID 2) snapshot tracking monotonic boot-clock rollbacks."""

    time_unix_usec: int
    time_boot_ms: int
    max_rollback_ms: int
    rollback_count: int
    received_s: float

    @property
    def updated_s(self) -> float:
        return self.received_s


@dataclass(frozen=True)
class ScaledImu:
    """Read-only SCALED_IMU (ID 26) / SCALED_IMU2 (ID 116) snapshot decoded from autopilot frames."""

    time_boot_ms: int
    xacc: int
    yacc: int
    zacc: int
    xgyro: int
    ygyro: int
    zgyro: int
    xmag: int
    ymag: int
    zmag: int
    temperature: int
    updated_s: float

    @property
    def accel_norm_g(self) -> float:
        """Euclidean specific-force norm in g (xacc/yacc/zacc are in mG)."""
        return math.sqrt(self.xacc**2 + self.yacc**2 + self.zacc**2) / 1000.0


@dataclass(frozen=True)
class ScaledPressure:
    """Read-only SCALED_PRESSURE (ID 29) / SCALED_PRESSURE2 (ID 137) snapshot decoded from autopilot frames."""

    time_boot_ms: int
    press_abs: float
    press_diff: float
    temperature: int
    temperature_press_diff: int
    updated_s: float


@dataclass(frozen=True)
class AttitudeQuaternion:
    """Read-only ATTITUDE_QUATERNION (ID 31) snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    q1: float
    q2: float
    q3: float
    q4: float
    rollspeed: float
    pitchspeed: float
    yawspeed: float
    repr_offset_q: tuple[float, float, float, float]
    updated_s: float

    @property
    def q(self) -> tuple[float, float, float, float]:
        """Attitude unit quaternion `(q1, q2, q3, q4)` = `(w, x, y, z)`."""
        return (self.q1, self.q2, self.q3, self.q4)


@dataclass(frozen=True)
class EscTelemetry1To4:
    """Read-only ESC_TELEMETRY_1_TO_4 (ID 11030, ardupilotmega) snapshot decoded from autopilot frames."""

    temperature_c: tuple[int, int, int, int]
    voltage_v: tuple[float, float, float, float]
    current_a: tuple[float, float, float, float]
    totalcurrent_mah: tuple[int, int, int, int]
    rpm: tuple[int, int, int, int]
    count: tuple[int, int, int, int]
    updated_s: float

    @property
    def max_rpm(self) -> int:
        return max(self.rpm) if self.rpm else 0

    @property
    def max_temp_c(self) -> int:
        return max(self.temperature_c) if self.temperature_c else 0

    def rpm_imbalance_pct(self, min_active_rpm: int = 100) -> float | None:
        """Percent spread `(max(rpm) - min(rpm)) / max(rpm) * 100` across all 4 channels when spinning.

        Returns `0.0` when all channels are idle/below `min_active_rpm`, `100.0` when at least
        one motor is active (`>= min_active_rpm`) while another is stalled at `0`, and `None`
        fail-closed on invalid `min_active_rpm` or malformed `rpm` channels.
        """
        if (
            isinstance(min_active_rpm, bool)
            or not isinstance(min_active_rpm, int)
            or min_active_rpm <= 0
        ):
            return None
        if (
            not isinstance(self.rpm, Sequence)
            or isinstance(self.rpm, (str, bytes, bytearray, memoryview))
            or len(self.rpm) != ESC_TELEMETRY_CHANNELS
        ):
            return None
        checked: list[int] = []
        for val in self.rpm:
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return None
            checked.append(val)
        hi = max(checked)
        if hi < min_active_rpm:
            return 0.0
        lo = min(checked)
        pct = ((hi - lo) / hi) * 100.0
        return pct if math.isfinite(pct) else None


@dataclass(frozen=True)
class MissionCurrent:
    """Read-only MISSION_CURRENT (ID 42) snapshot decoded from accepted autopilot frames."""

    seq: int
    total: int
    mission_state: int
    mission_mode: int
    updated_s: float


@dataclass(frozen=True)
class AttitudeTarget:
    """Read-only ATTITUDE_TARGET (ID 83) snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    q: tuple[float, float, float, float]
    body_roll_rate: float
    body_pitch_rate: float
    body_yaw_rate: float
    thrust: float
    type_mask: int
    updated_s: float


@dataclass(frozen=True)
class PositionTargetLocalNed:
    """Read-only POSITION_TARGET_LOCAL_NED (ID 85) snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    coordinate_frame: int
    type_mask: int
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    afx: float
    afy: float
    afz: float
    yaw: float
    yaw_rate: float
    updated_s: float


def _finite_real(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def euler_to_quaternion(
    roll_rad: float,
    pitch_rad: float,
    yaw_rad: float,
) -> tuple[float, float, float, float]:
    """Convert intrinsic ZYX Euler angles (radians) to unit quaternion `(w, x, y, z)`."""
    cr = math.cos(0.5 * roll_rad)
    sr = math.sin(0.5 * roll_rad)
    cp = math.cos(0.5 * pitch_rad)
    sp = math.sin(0.5 * pitch_rad)
    cy = math.cos(0.5 * yaw_rad)
    sy = math.sin(0.5 * yaw_rad)
    return (
        cr * cp * cy + sr * sp * sy,
        sr * cp * cy - cr * sp * sy,
        cr * sp * cy + sr * cp * sy,
        cr * cp * sy - sr * sp * cy,
    )


def attitude_tracking_error_deg(
    roll_rad: float,
    pitch_rad: float,
    yaw_rad: float,
    target_q: tuple[float, float, float, float],
) -> float | None:
    """Geodesic 3D attitude tracking error in degrees between ZYX Euler and target_q.

    Converts aerospace intrinsic ZYX Euler `(roll_rad, pitch_rad, yaw_rad)` to unit
    quaternion `q_cur` matching `AP_Math/quaternion.cpp:421-434`, normalizes
    `target_q = (w, x, y, z)`, and returns `degrees(2 * acos(min(1, |dot(q_cur, q_tgt)|)))`
    in `[0.0, 180.0]`. Returns `None` fail-closed on non-finite/bool/degenerate inputs.
    """
    roll = _finite_real(roll_rad)
    pitch = _finite_real(pitch_rad)
    yaw = _finite_real(yaw_rad)
    if roll is None or pitch is None or yaw is None:
        return None
    if (
        not isinstance(target_q, Sequence)
        or isinstance(target_q, (str, bytes, bytearray, memoryview))
        or len(target_q) != 4
    ):
        return None
    qw = _finite_real(target_q[0])
    qx = _finite_real(target_q[1])
    qy = _finite_real(target_q[2])
    qz = _finite_real(target_q[3])
    if qw is None or qx is None or qy is None or qz is None:
        return None
    norm = math.hypot(qw, qx, qy, qz)
    if not math.isfinite(norm) or norm < 1e-6:
        return None
    qw /= norm
    qx /= norm
    qy /= norm
    qz /= norm

    cw, cx, cy_q, cz = euler_to_quaternion(roll, pitch, yaw)

    dot = abs(cw * qw + cx * qx + cy_q * qy + cz * qz)
    if not math.isfinite(dot):
        return None
    return math.degrees(2.0 * math.acos(min(1.0, dot)))


def imu_disagreement_g(
    imu1: ScaledImu | None,
    imu2: ScaledImu | None,
) -> float | None:
    """3D Euclidean accelerometer disagreement norm `||a1 - a2||_2` in g, or `None` fail-closed."""
    if imu1 is None or imu2 is None:
        return None
    x1 = _finite_real(getattr(imu1, "xacc", None))
    y1 = _finite_real(getattr(imu1, "yacc", None))
    z1 = _finite_real(getattr(imu1, "zacc", None))
    x2 = _finite_real(getattr(imu2, "xacc", None))
    y2 = _finite_real(getattr(imu2, "yacc", None))
    z2 = _finite_real(getattr(imu2, "zacc", None))
    if (
        x1 is None
        or y1 is None
        or z1 is None
        or x2 is None
        or y2 is None
        or z2 is None
    ):
        return None
    dx = x1 - x2
    dy = y1 - y2
    dz = z1 - z2
    if not (math.isfinite(dx) and math.isfinite(dy) and math.isfinite(dz)):
        return None
    diff_g = math.hypot(dx, dy, dz) / 1000.0
    return diff_g if math.isfinite(diff_g) else None


def baro_discrepancy_hpa(
    baro1: ScaledPressure | None,
    baro2: ScaledPressure | None,
) -> float | None:
    """Absolute barometric pressure discrepancy `|p1 - p2|` in hPa, or `None` fail-closed."""
    if baro1 is None or baro2 is None:
        return None
    p1 = _finite_real(getattr(baro1, "press_abs", None))
    p2 = _finite_real(getattr(baro2, "press_abs", None))
    if p1 is None or p2 is None:
        return None
    diff = abs(p1 - p2)
    return diff if math.isfinite(diff) else None


@dataclass(frozen=True)
class AhrsStatus:
    """Read-only AHRS (ID 163, ardupilotmega) snapshot decoded from accepted autopilot frames."""

    omega_ix: float
    omega_iy: float
    omega_iz: float
    accel_weight: float
    renorm_val: float
    error_rp: float
    error_yaw: float
    updated_s: float


@dataclass(frozen=True)
class RcChannels:
    """Read-only RC_CHANNELS (ID 65) snapshot decoded from accepted autopilot frames."""

    time_boot_ms: int
    channels: tuple[int, ...]
    chancount: int
    rssi: int
    updated_s: float

    def channel_pwm(self, ch: int) -> int | None:
        """Return 1-indexed RC channel PWM in microseconds, or None for sentinel 0 / 65535."""
        _check_int(ch, "ch", 1, 18)
        if ch > self.chancount or ch > len(self.channels):
            return None
        raw = self.channels[ch - 1]
        if raw == 0 or raw == RC_INVALID_RAW:
            return None
        return raw


@dataclass(frozen=True)
class AltitudeSnapshot:
    """Read-only altitude snapshot updated only on valid finite LOCAL_POSITION_NED or ALTITUDE."""

    altitude_m: float
    source: str
    updated_s: float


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


def decode_frame(
    datagram: bytes,
    *,
    signing: MavlinkSigning | None = None,
    commit_signature: bool = True,
) -> MavlinkFrame:
    """Decode exactly one strict MAVLink 2 datagram (optional signing, no trailing bytes)."""
    if signing is not None and not isinstance(signing, MavlinkSigning):
        raise MavlinkError("signing must be a MavlinkSigning instance or None")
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
    incompat_flags = data[2]
    is_signed = False
    if signing is None:
        if incompat_flags:
            raise FrameError(
                f"unsupported incompat_flags 0x{incompat_flags:02X} (MAVLink signing is not enabled)"
            )
        expected_total = HEADER_LEN + payload_len + CHECKSUM_LEN
        if len(data) != expected_total:
            raise FrameError(f"frame length {len(data)} != expected {expected_total}")
    else:
        if incompat_flags & ~MAVLINK_IFLAG_SIGNED:
            raise FrameError(f"unsupported incompat_flags 0x{incompat_flags:02X}")
        is_signed = bool(incompat_flags & MAVLINK_IFLAG_SIGNED)
        expected_total = HEADER_LEN + payload_len + CHECKSUM_LEN + (SIGNATURE_LEN if is_signed else 0)
        if len(data) != expected_total:
            raise FrameError(f"frame length {len(data)} != expected {expected_total}")
    compat_flags = data[3]
    seq = data[4]
    sysid = data[5]
    compid = data[6]
    msgid = int.from_bytes(data[7:10], "little")
    sig_info: tuple[int, int] | None = None
    if signing is not None:
        sig_info = signing.verify_frame(
            data, sysid=sysid, compid=compid, msgid=msgid, commit=False
        )
    definition = _MESSAGES.get(msgid)
    if definition is None:
        if signing is not None and sig_info is not None and commit_signature:
            signing.commit_frame(sig_info[0], sysid, compid, sig_info[1])
        raise UnknownMessageError(
            f"unknown message id {msgid}",
            msgid=msgid,
            sysid=sysid,
            compid=compid,
            seq=seq,
            signed=is_signed and sig_info is not None,
        )
    if payload_len > definition.payload_len:
        raise FrameError(
            f"{definition.name} payload length {payload_len} exceeds expected {definition.payload_len}"
        )
    crc_offset = HEADER_LEN + payload_len
    received_crc = data[crc_offset] | (data[crc_offset + 1] << 8)
    computed_crc = mavlink_crc(data[1:crc_offset], definition.crc_extra)
    if received_crc != computed_crc:
        raise FrameError(f"bad checksum 0x{received_crc:04X}, computed 0x{computed_crc:04X}")
    payload = data[HEADER_LEN:crc_offset].ljust(definition.payload_len, b"\x00")
    unpacked = struct.unpack(definition.struct_format, payload)
    if definition.array_fields:
        array_lengths = dict(definition.array_fields)
        fields_dict: dict[str, float | bytes | tuple[float, ...]] = {}
        pos = 0
        for name in definition.field_names:
            arr_len = array_lengths.get(name)
            if arr_len is not None:
                fields_dict[name] = tuple(unpacked[pos : pos + arr_len])
                pos += arr_len
            else:
                fields_dict[name] = unpacked[pos]
                pos += 1
    else:
        fields_dict = dict(zip(definition.field_names, unpacked))
    if signing is not None and sig_info is not None and commit_signature:
        signing.commit_frame(sig_info[0], sysid, compid, sig_info[1])
    return MavlinkFrame(
        seq=seq,
        sysid=sysid,
        compid=compid,
        msgid=msgid,
        payload=payload,
        fields=fields_dict,
        incompat_flags=incompat_flags,
        compat_flags=compat_flags,
        signed=is_signed,
        signature_link_id=None if sig_info is None else sig_info[0],
        signature_timestamp=None if sig_info is None else sig_info[1],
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
        signing: MavlinkSigning | None = None,
    ) -> None:
        if signing is not None and not isinstance(signing, MavlinkSigning):
            raise MavlinkError("signing must be a MavlinkSigning instance or None")
        self._transport = transport
        self._min_interval_s = _finite_positive(min_interval_s, "min_interval_s")
        self._synthetic_compid = _check_int(synthetic_compid, "synthetic_compid", 1, 255)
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

    def set_signing(self, signing: MavlinkSigning | None) -> None:
        """Configure or clear optional MAVLink 2 signing for diagnostics and synthetic ALTITUDE."""
        if signing is not None and not isinstance(signing, MavlinkSigning):
            raise MavlinkError("signing must be a MavlinkSigning instance or None")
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
            decoded_msgid: int | None = None
            try:
                frame = decode_frame(datagram, signing=self._signing, commit_signature=False)
            except MavlinkError as exc:
                self.outbound_decode_failures += 1
                self.last_outbound_decode_error = _error_text(exc)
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
                    frame = decode_frame(datagram, signing=self._signing, commit_signature=False)
                except SignatureError as exc:
                    self.signature_failures += 1
                    self.last_signature_error = _error_text(exc)
                except MavlinkError as exc:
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
                            self.last_signature_error = _error_text(
                                SignatureError(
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
                    if frame.msgid == MSG_LOCAL_POSITION_NED:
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
            signing=self._signing,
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
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be finite and positive")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be finite and positive") from exc
    if not math.isfinite(out) or out <= 0.0:
        raise ValueError(f"{name} must be finite and positive")
    return out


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
        self._max_delayed = _check_int(max_delayed, "max_delayed", 1, 1024)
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
        dur = _finite_positive(duration_s, "duration_s")
        if not isinstance(drop_outbound, bool):
            raise ValueError("drop_outbound must be a bool")
        with self._lock:
            if self._closed:
                raise MavlinkError("transport is closed")
            raw_now = self._clock()
            if (
                isinstance(raw_now, bool)
                or not isinstance(raw_now, (int, float))
                or not math.isfinite(raw_now)
            ):
                raise MavlinkError("now must be finite")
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
            raise MavlinkError("now must be finite")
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
                raise MavlinkError("transport is closed")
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
        _check_int(max_datagrams, "max_datagrams", 1, 4096)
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


_MAVLINK_V1_STX: Final[int] = MAVLINK_V1_STX
_MAVLINK_V1_HEADER_LEN: Final[int] = MAVLINK_V1_HEADER_LEN


@dataclass(frozen=True)
class WirePacket:
    """One framing-level MAVLink v1/v2 packet yielded by `iter_wire_packets()`."""

    version: int
    msgid: int | None
    sysid: int | None
    compid: int | None
    seq: int | None
    payload_len: int
    payload: bytes
    signed: bool
    incompat_flags: int
    malformed: bool
    truncated: bool


def iter_wire_packets(data: bytes) -> Iterator[WirePacket]:
    """Walk single or concatenated MAVLink 2 (0xFD) and MAVLink 1 (0xFE) packets fail-closed.

    Validates `data` eagerly (raising `FrameError` before iteration on invalid types) and
    snapshots immutable `bytes(data)` before iterating so later caller mutation of a
    `bytearray` cannot alter yielded packets. Surfaces header `msgid` even on truncated frames,
    zero-length MAVLink 2 payloads, or frames with unsupported `incompat_flags` (marking
    `malformed=True`) before halting iteration, so privacy/security scanners classify malformed
    geo or secret frames fail-closed.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise FrameError("data must be bytes")
    return _iter_wire_packets(bytes(data))


def _iter_wire_packets(raw: bytes) -> Iterator[WirePacket]:
    offset = 0
    n = len(raw)
    while offset < n:
        stx = raw[offset]
        if stx == MAVLINK_V2_STX:
            if offset + HEADER_LEN > n:
                yield WirePacket(
                    version=2,
                    msgid=None,
                    sysid=None,
                    compid=None,
                    seq=None,
                    payload_len=0,
                    payload=b"",
                    signed=False,
                    incompat_flags=0,
                    malformed=True,
                    truncated=True,
                )
                return
            payload_len = raw[offset + 1]
            incompat_flags = raw[offset + 2]
            seq = raw[offset + 4]
            sysid = raw[offset + 5]
            compid = raw[offset + 6]
            msgid = int.from_bytes(raw[offset + 7 : offset + 10], "little")
            is_signed = bool(incompat_flags & MAVLINK_IFLAG_SIGNED)
            sig_len = SIGNATURE_LEN if is_signed else 0
            frame_len = HEADER_LEN + payload_len + CHECKSUM_LEN + sig_len
            is_truncated = offset + frame_len > n
            if payload_len < 1 or (incompat_flags & ~MAVLINK_IFLAG_SIGNED) or is_truncated:
                yield WirePacket(
                    version=2,
                    msgid=msgid,
                    sysid=sysid,
                    compid=compid,
                    seq=seq,
                    payload_len=payload_len,
                    payload=b"",
                    signed=is_signed,
                    incompat_flags=incompat_flags,
                    malformed=True,
                    truncated=is_truncated,
                )
                return
            payload = raw[offset + HEADER_LEN : offset + HEADER_LEN + payload_len]
            yield WirePacket(
                version=2,
                msgid=msgid,
                sysid=sysid,
                compid=compid,
                seq=seq,
                payload_len=payload_len,
                payload=payload,
                signed=is_signed,
                incompat_flags=incompat_flags,
                malformed=False,
                truncated=False,
            )
            offset += frame_len
        elif stx == MAVLINK_V1_STX:
            if offset + MAVLINK_V1_HEADER_LEN > n:
                yield WirePacket(
                    version=1,
                    msgid=None,
                    sysid=None,
                    compid=None,
                    seq=None,
                    payload_len=0,
                    payload=b"",
                    signed=False,
                    incompat_flags=0,
                    malformed=True,
                    truncated=True,
                )
                return
            payload_len = raw[offset + 1]
            seq = raw[offset + 2]
            sysid = raw[offset + 3]
            compid = raw[offset + 4]
            msgid = raw[offset + 5]
            frame_len = MAVLINK_V1_HEADER_LEN + payload_len + CHECKSUM_LEN
            if offset + frame_len > n:
                yield WirePacket(
                    version=1,
                    msgid=msgid,
                    sysid=sysid,
                    compid=compid,
                    seq=seq,
                    payload_len=payload_len,
                    payload=b"",
                    signed=False,
                    incompat_flags=0,
                    malformed=True,
                    truncated=True,
                )
                return
            payload = raw[
                offset + MAVLINK_V1_HEADER_LEN : offset + MAVLINK_V1_HEADER_LEN + payload_len
            ]
            yield WirePacket(
                version=1,
                msgid=msgid,
                sysid=sysid,
                compid=compid,
                seq=seq,
                payload_len=payload_len,
                payload=payload,
                signed=False,
                incompat_flags=0,
                malformed=False,
                truncated=False,
            )
            offset += frame_len
        else:
            yield WirePacket(
                version=0,
                msgid=None,
                sysid=None,
                compid=None,
                seq=None,
                payload_len=0,
                payload=b"",
                signed=False,
                incompat_flags=0,
                malformed=True,
                truncated=False,
            )
            return


def _datagram_has_global_position(data: bytes) -> bool:
    """Return True if any MAVLink 2 (0xFD) or MAVLink 1 (0xFE) frame in `data` is global-position.

    Walks all concatenated frames in a datagram (including signed MAVLink 2 frames) via
    `iter_wire_packets()` so even truncated global-position frames are detected fail-closed.
    """
    return any(pkt.msgid in _GLOBAL_POSITION_MSGIDS for pkt in iter_wire_packets(data))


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
        if not 1 <= len(self.data) <= MAX_FRAME_LEN:
            raise ValueError(f"data length {len(self.data)} must be in 1..{MAX_FRAME_LEN}")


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
        max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
        clock: Callable[[], float] = time.monotonic,
        lock: "threading.RLock | None" = None,
    ) -> None:
        _check_int(max_frames, "max_frames", 1, 1_000_000)
        if not callable(clock):
            raise ValueError("clock must be callable")
        self._transport = transport
        self._clock = clock
        self._lock = lock if lock is not None else threading.RLock()
        self._start_s = self._read_clock()
        self._last_t_s = 0.0
        self._frames: deque[CapturedFrame] = deque(maxlen=max_frames)
        self._frames_dropped = 0
        self._closed = False
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None

    def _read_clock(self) -> float:
        raw = self._clock()
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise MavlinkError("clock must return a finite number")
        try:
            val = float(raw)
        except OverflowError as exc:
            raise MavlinkError("clock must return a finite number") from exc
        if not math.isfinite(val):
            raise MavlinkError("clock must return a finite number")
        return val

    def _peek_t_s(self) -> float:
        now = self._read_clock()
        rel = now - self._start_s
        if not math.isfinite(rel):
            raise MavlinkError("clock elapsed time must be finite")
        return max(self._last_t_s, max(0.0, rel))

    def _append_frame(self, t_s: float, direction: str, raw: bytes) -> None:
        if not 1 <= len(raw) <= MAX_FRAME_LEN:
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
                raise MavlinkError("transport is closed")
            if not isinstance(datagram, (bytes, bytearray, memoryview)):
                raise FrameError("datagram must be bytes")
            raw = bytes(datagram)
            t_s = self._peek_t_s()
            self._transport.send(raw)
            self._last_t_s = t_s
            self._append_frame(t_s, "out", raw)

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        _check_int(max_datagrams, "max_datagrams", 1, 4096)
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


def export_capture_dict(
    frames: Iterable[CapturedFrame],
    *,
    synthetic: bool = True,
    strip_global_position_frames: bool = False,
    metadata: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Build a strict JSON-serializable black-box capture dict (`follow-me-mavlink-capture/1`).

    Detects global-position MAVLink 2 (`0xFD`) and MAVLink 1 (`0xFE`) frames
    (`GPS_RAW_INT` 24, `GLOBAL_POSITION_INT` 33, `HOME_POSITION` 242) across single or
    concatenated datagrams, and optionally strips them for privacy before export.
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
        is_global = _datagram_has_global_position(frame.data)
        if is_global and strip_global_position_frames:
            stripped_count += 1
            continue
        if is_global:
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
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
    strict_monotonic: bool = True,
) -> CaptureEnvelope:
    """Strictly parse and validate a `follow-me-mavlink-capture/1` JSON string in a single pass."""
    if not isinstance(text, str):
        raise ValueError("capture JSON must be a string")
    _check_int(max_frames, "max_frames", 1, 1_000_000)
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
    if len(raw_frames) > max_frames:
        raise ValueError(f"capture frame count {len(raw_frames)} exceeds max_frames {max_frames}")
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
            or len(hex_str) > MAX_FRAME_LEN * 2
            or any(ch not in _HEX_CHARS for ch in hex_str)
        ):
            raise ValueError(f"capture frames[{idx}].hex must be valid non-empty ASCII hex")
        raw = bytes.fromhex(hex_str)
        frame = CapturedFrame(t_s=t_val, direction=direction, data=raw)
        if direction == "in":
            inbound_count += 1
        else:
            outbound_count += 1
        if _datagram_has_global_position(raw):
            contains_global = True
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
    max_frames: int = DEFAULT_MAX_CAPTURED_FRAMES,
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
            raise MavlinkError("clock must return a finite non-negative number")
        try:
            val = float(raw)
        except OverflowError as exc:
            raise MavlinkError("clock must return a finite non-negative number") from exc
        if not math.isfinite(val) or val < 0.0:
            raise MavlinkError("clock must return a finite non-negative number")
        if val == 0.0:
            val = 0.0
        if self._last_clock_t_s is not None and val < self._last_clock_t_s:
            raise MavlinkError(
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
            raise MavlinkError("cannot call advance_to() when an external clock is configured")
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
            raise MavlinkError("cannot call step() when an external clock is configured")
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
                raise MavlinkError("transport is closed")
            if not isinstance(datagram, (bytes, bytearray, memoryview)):
                raise FrameError("datagram must be bytes")
            raw = bytes(datagram)
            t_s = self._current_t_s()
            self._sent_frames.append(CapturedFrame(t_s=t_s, direction="out", data=raw))

    def poll(self, max_datagrams: int = 64) -> list[bytes]:
        _check_int(max_datagrams, "max_datagrams", 1, 4096)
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


class MavlinkAdapter:
    """SITL-exercised `AutopilotAdapter` over a MAVLink transport (pre-flight, never flight-ready).

    Lifecycle: construct, `poll()` to drain telemetry, `send()` commands, and
    `close()` to release the transport. `poll()` and `send()` record transport
    `OSError`s instead of raising them; only invalid arguments and a missing peer
    raise `MavlinkError`.

    Diagnostic state: `decode_error_count` (`unknown_msgid_count +
    framing_error_count + signature_error_count`)/`last_decode_error` for
    unsupported, malformed, or signing-rejected datagrams,
    `signature_error_count`/`last_signature_error`, `frames_signed_verified`,
    `frames_signed_sent`, `transport_error_count`/`last_transport_error` for
    transport failures, `frames_decoded` for accepted frames, `frames_duplicate`
    for accepted repeats, `frames_dropped_stale` for genuinely older sequences,
    `frames_seq_restarts`, `seq_gap_events`, `seq_gap_frames`,
    `frames_filtered` for accepted-ID mismatches, `frames_source_rejected` for
    datagrams from a spoofed source, and `link_state` (`no_peer`, `peer_seen`,
    `closed`). `kill_reason()` separates `rc`, `rc_invalid` and `stale`.
    `attitude_fresh()` tracks true nose yaw from `ATTITUDE`, and read-only
    `attitude()`/`attitude_state_fresh()`, `autopilot_state()`/`autopilot_state_fresh()`,
    `last_command_ack()`, `fence_status()`/`fence_status_fresh()`,
    `sys_status()`/`sys_status_fresh()`, `gps_raw()`/`gps_raw_fresh()`,
    `global_position()`/`global_position_fresh()`, `drone_pose()`,
    `extended_sys_state()`/`extended_sys_state_fresh()`,
    `distance_sensor()`/`distance_sensor_fresh()`/`downward_range_m()`/`forward_obstacle_m()`,
    `home_position()`/`home_position_fresh()`,
    `battery_status()`/`battery_statuses()`/`battery_status_fresh()`,
    `ekf_status()`/`ekf_status_fresh()`, `vibration()`/`vibration_fresh()`,
    `param_value()`/`param_values()`/`param_value_fresh()`,
    `vfr_hud()`/`vfr_hud_fresh()`, `power_status()`/`power_status_fresh()`,
    `servo_output_raw()`/`servo_output_raw_fresh()`, `autopilot_version()`,
    `nav_controller_output()`/`nav_controller_output_fresh()`,
    `system_time()`/`system_time_fresh()`, `altitude_snapshot()`, and
    `last_status_text()`/`status_texts()`
    expose autopilot telemetry without changing kill semantics. Opt-in
    `request_return_to_launch()`, `request_land()`, `request_mode()`,
    `request_message_interval()`, and `request_message()` send `COMMAND_LONG` frames,
    opt-in `request_param_read()` sends `PARAM_REQUEST_READ` frames, opt-in
    `send_obstacle_distance()` transmits `OBSTACLE_DISTANCE` frames, and opt-in
    `setup_signing()` provisions and activates MAVLink 2 SHA-256-48 signing.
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
        signing: MavlinkSigning | None = None,
    ) -> None:
        if signing is not None and not isinstance(signing, MavlinkSigning):
            raise MavlinkError("signing must be a MavlinkSigning instance or None")
        self._transport = transport
        self._signing: MavlinkSigning | None = signing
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
        self._altitude_snapshot: AltitudeSnapshot | None = None
        self._last_heartbeat_s: float | None = None
        self._last_heartbeat_sent_s: float | None = None
        self._last_position_s: float | None = None
        self._last_altitude_s: float | None = None
        self._last_attitude_s: float | None = None
        self._attitude_yaw_deg: float | None = None
        self._attitude: AttitudeState | None = None
        self._autopilot_state: AutopilotState | None = None
        self._last_command_ack: CommandAck | None = None
        self._command_acks: dict[int, CommandAck] = {}
        self._pending_commands: dict[int, PendingCommand] = {}
        self._fence_status: FenceStatus | None = None
        self._sys_status: SysStatus | None = None
        self._lock = threading.RLock()
        self._battery_statuses: dict[int, BatteryStatus] = {}
        self._ekf_status: EkfStatusReport | None = None
        self._vibration: VibrationState | None = None
        self._param_values: dict[str, ParamValue] = {}
        self._vfr_hud: VfrHud | None = None
        self._power_status: PowerStatus | None = None
        self._servo_outputs: dict[int, ServoOutputRaw] = {}
        self._autopilot_version: AutopilotVersion | None = None
        self._nav_controller_output: NavControllerOutput | None = None
        self._system_time: SystemTime | None = None
        self._system_time_last_boot_ms: int | None = None
        self._system_time_high_water_boot_ms: int | None = None
        self._system_time_max_rollback_ms: int = 0
        self._system_time_rollback_count: int = 0
        self._scaled_imu: ScaledImu | None = None
        self._scaled_imu2: ScaledImu | None = None
        self._scaled_pressure: ScaledPressure | None = None
        self._scaled_pressure2: ScaledPressure | None = None
        self._attitude_quaternion: AttitudeQuaternion | None = None
        self._esc_telemetry_1_to_4: EscTelemetry1To4 | None = None
        self._mission_current: MissionCurrent | None = None
        self._attitude_target: AttitudeTarget | None = None
        self._position_target_local_ned: PositionTargetLocalNed | None = None
        self._ahrs: AhrsStatus | None = None
        self._rc_channels: RcChannels | None = None
        self._gps_raw: GpsRaw | None = None
        self._global_position: GlobalPosition | None = None
        self._extended_sys_state: ExtendedSysState | None = None
        self._distance_sensors: dict[int, DistanceSensor] = {}
        self._home_position: HomePosition | None = None
        self._last_status_text: StatusText | None = None
        self._status_texts: deque[StatusText] = deque(maxlen=64)
        self._last_reassembled_status_text: ReassembledStatusText | None = None
        self._reassembled_status_texts: deque[ReassembledStatusText] = deque(maxlen=64)
        self._pending_statustexts: dict[tuple[int, int, int], _PendingStatusText] = {}
        self.statustext_incomplete_dropped = 0
        self._manual_kill = False
        self._kill_cause: str | None = None
        self._seq = 0
        self._boot_s = self._clock()
        self._last_seqs: dict[tuple[int, int], int] = {}
        self._stale_streak: dict[tuple[int, int], int] = {}
        self._wire_last_seqs: dict[tuple[int, int], int] = {}
        self._wire_stale_streak: dict[tuple[int, int], int] = {}
        self._peer_seen = False
        self._closed = False
        self._observed_transport_errors = 0
        self._cached_poll_target: object = None
        self._cached_poll_self: object = None
        self._cached_poll_mode: str | None = None
        self.unknown_msgid_count = 0
        self.framing_error_count = 0
        self.signature_error_count = 0
        self.last_signature_error: str | None = None
        self.last_decode_error: str | None = None
        self.transport_error_count = 0
        self.last_transport_error: str | None = None
        self.frames_decoded = 0
        self.frames_signed_verified = 0
        self.frames_signed_sent = 0
        self.frames_duplicate = 0
        self.frames_dropped_stale = 0
        self.frames_seq_restarts = 0
        self.seq_gap_events = 0
        self.seq_gap_frames = 0
        self.wire_frames_duplicate = 0
        self.wire_frames_dropped_stale = 0
        self.wire_frames_seq_restarts = 0
        self.wire_seq_gap_events = 0
        self.wire_seq_gap_frames = 0
        self.frames_filtered = 0

    @property
    def signing_active(self) -> bool:
        """True when opt-in MAVLink 2 signing is configured on this adapter."""
        return self._signing is not None

    @property
    def decode_error_count(self) -> int:
        """Total decode errors (`unknown_msgid_count + framing_error_count + signature_error_count`)."""
        return self.unknown_msgid_count + self.framing_error_count + self.signature_error_count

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

    def _transmit(self, datagram: bytes) -> bool:
        try:
            self._transport.send(datagram)
        except OSError as exc:
            self._record_transport_error(exc)
            return False
        return True

    def _now(self, now: float | None) -> float:
        raw = self._clock() if now is None else now
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise MavlinkError("now must be finite")
        try:
            value = float(raw)
        except OverflowError as exc:
            raise MavlinkError("now must be finite") from exc
        if not math.isfinite(value):
            raise MavlinkError("now must be finite")
        return value

    def _update_seq_tracker(
        self,
        key: tuple[int, int],
        seq: int,
        last_seqs: dict[tuple[int, int], int],
        stale_streaks: dict[tuple[int, int], int],
        *,
        wire: bool,
    ) -> bool:
        """Advance per-source sequence tracker; returns False iff frame is stale-dropped."""
        last = last_seqs.get(key)
        streak = stale_streaks.get(key, 0)
        if last is not None:
            delta = (seq - last) % 256
            if delta == 0:
                # A repeat is still live: constant-seq harnesses rely on it.
                if wire:
                    self.wire_frames_duplicate += 1
                else:
                    self.frames_duplicate += 1
            elif delta > 128:
                # Genuinely older than the last accepted frame. Two such
                # frames in a row mean the sender restarted: accept the
                # second and re-synchronise instead of dropping forever.
                streak += 1
                stale_streaks[key] = streak
                if streak < 2:
                    if wire:
                        self.wire_frames_dropped_stale += 1
                    else:
                        self.frames_dropped_stale += 1
                    return False
                if wire:
                    self.wire_frames_seq_restarts += 1
                else:
                    self.frames_seq_restarts += 1
                streak = 0
            else:
                if delta > 1:
                    if wire:
                        self.wire_seq_gap_events += 1
                        self.wire_seq_gap_frames += delta - 1
                    else:
                        self.seq_gap_events += 1
                        self.seq_gap_frames += delta - 1
                streak = 0
        stale_streaks[key] = streak
        last_seqs[key] = seq
        return True

    def _prune_pending_statustexts(self, now: float) -> None:
        if not self._pending_statustexts:
            return
        expiry_s = max(self.stale_after_s * 4.0, 10.0)
        expired = [
            key
            for key, state in self._pending_statustexts.items()
            if now - state.last_s > expiry_s or now - state.first_s > expiry_s
        ]
        for key in expired:
            del self._pending_statustexts[key]
            self.statustext_incomplete_dropped += 1

    def _ingest_statustext_chunk(
        self,
        sysid: int,
        compid: int,
        severity: int,
        raw_text: bytes,
        chunk_id: int,
        chunk_seq: int,
        now: float,
    ) -> None:
        self._prune_pending_statustexts(now)
        if chunk_id == 0:
            decoded = raw_text.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            reass = ReassembledStatusText(
                severity=severity,
                text=decoded,
                chunk_id=0,
                chunk_count=1,
                updated_s=now,
            )
            self._last_reassembled_status_text = reass
            self._reassembled_status_texts.append(reass)
            return
        key = (sysid, compid, chunk_id)
        if chunk_seq >= _MAX_STATUSTEXT_CHUNKS:
            self._pending_statustexts.pop(key, None)
            self.statustext_incomplete_dropped += 1
            return
        has_nul = b"\x00" in raw_text
        chunk_bytes = raw_text.split(b"\x00", 1)[0] if has_nul else raw_text
        state = self._pending_statustexts.get(key)
        if state is None:
            while len(self._pending_statustexts) >= _MAX_PENDING_STATUSTEXT:
                oldest_key = min(
                    self._pending_statustexts.items(), key=lambda kv: kv[1].last_s
                )[0]
                del self._pending_statustexts[oldest_key]
                self.statustext_incomplete_dropped += 1
            state = _PendingStatusText(
                severity=severity,
                chunks={},
                final_seq=None,
                first_s=now,
                last_s=now,
            )
            self._pending_statustexts[key] = state
        if state.final_seq is not None and chunk_seq > state.final_seq:
            return
        if chunk_seq in state.chunks:
            return
        state.last_s = max(state.last_s, now)
        if chunk_seq == 0:
            state.severity = severity
        state.chunks[chunk_seq] = chunk_bytes
        if has_nul and (state.final_seq is None or chunk_seq < state.final_seq):
            state.final_seq = chunk_seq
        if state.final_seq is not None and all(
            idx in state.chunks for idx in range(state.final_seq + 1)
        ):
            del self._pending_statustexts[key]
            combined = b"".join(state.chunks[idx] for idx in range(state.final_seq + 1))
            decoded = combined.decode("utf-8", errors="replace")
            reass = ReassembledStatusText(
                severity=state.severity,
                text=decoded,
                chunk_id=chunk_id,
                chunk_count=state.final_seq + 1,
                updated_s=now,
            )
            self._last_reassembled_status_text = reass
            self._reassembled_status_texts.append(reass)
        elif state.final_seq is None and len(state.chunks) >= _MAX_STATUSTEXT_CHUNKS:
            del self._pending_statustexts[key]
            self.statustext_incomplete_dropped += 1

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
                frame = decode_frame(datagram, signing=self._signing)
            except UnknownMessageError as exc:
                self.unknown_msgid_count += 1
                self.last_decode_error = _error_text(exc)
                if (
                    exc.sysid is not None
                    and exc.compid is not None
                    and exc.seq is not None
                    and (self._accept_system_id is None or exc.sysid == self._accept_system_id)
                    and (
                        self._accept_component_id is None
                        or exc.compid == self._accept_component_id
                    )
                    and (self._signing is None or exc.signed)
                ):
                    self._update_seq_tracker(
                        (exc.sysid, exc.compid),
                        exc.seq,
                        self._wire_last_seqs,
                        self._wire_stale_streak,
                        wire=True,
                    )
                continue
            except SignatureError as exc:
                self.signature_error_count += 1
                self.last_signature_error = _error_text(exc)
                self.last_decode_error = self.last_signature_error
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
            self._update_seq_tracker(
                key, frame.seq, self._wire_last_seqs, self._wire_stale_streak, wire=True
            )
            if not self._update_seq_tracker(
                key, frame.seq, self._last_seqs, self._stale_streak, wire=False
            ):
                continue
            decoded += 1
            self.frames_decoded += 1
            if frame.signed:
                self.frames_signed_verified += 1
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
            yaw_deg = _normalize_heading_deg(yaw)
            self._last_pose = Pose(
                east=self._last_pose.east,
                north=self._last_pose.north,
                heading_deg=yaw_deg,
            )
            self._attitude_yaw_deg = yaw_deg
            self._last_attitude_s = now
            roll = frame.fields["roll"]
            pitch = frame.fields["pitch"]
            rollspeed = frame.fields["rollspeed"]
            pitchspeed = frame.fields["pitchspeed"]
            yawspeed = frame.fields["yawspeed"]
            if all(
                isinstance(v, (int, float)) and math.isfinite(v)
                for v in (roll, pitch, rollspeed, pitchspeed, yawspeed)
            ):
                att_state = AttitudeState(
                    time_boot_ms=int(frame.fields["time_boot_ms"]),
                    roll_deg=math.degrees(float(roll)),
                    pitch_deg=math.degrees(float(pitch)),
                    yaw_deg=yaw_deg,
                    rollspeed_rps=float(rollspeed),
                    pitchspeed_rps=float(pitchspeed),
                    yawspeed_rps=float(yawspeed),
                    updated_s=now,
                )
                with self._lock:
                    self._attitude = att_state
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
            alt_val = 0.0 if z == 0.0 else float(-z)
            self._altitude_m = alt_val
            self._last_position_s = now
            with self._lock:
                self._altitude_snapshot = AltitudeSnapshot(
                    altitude_m=alt_val,
                    source="local_position_ned",
                    updated_s=now,
                )
        elif frame.msgid == MSG_ALTITUDE:
            # Prefer relative, then local; if neither is finite keep the previous altitude.
            relative = frame.fields["altitude_relative"]
            local = frame.fields["altitude_local"]
            if math.isfinite(relative):
                alt_val = 0.0 if relative == 0.0 else float(relative)
            elif math.isfinite(local):
                alt_val = 0.0 if local == 0.0 else float(local)
            else:
                return
            self._altitude_m = alt_val
            self._last_altitude_s = now
            with self._lock:
                self._altitude_snapshot = AltitudeSnapshot(
                    altitude_m=alt_val,
                    source="altitude",
                    updated_s=now,
                )
        elif frame.msgid == MSG_RC_CHANNELS:
            chancount = int(frame.fields["chancount"])
            if self._is_autopilot_source(frame):
                channels = tuple(int(frame.fields[f"chan{i}_raw"]) for i in range(1, 19))
                rc_snap = RcChannels(
                    time_boot_ms=int(frame.fields["time_boot_ms"]),
                    channels=channels,
                    chancount=chancount,
                    rssi=int(frame.fields["rssi"]),
                    updated_s=now,
                )
                with self._lock:
                    self._rc_channels = rc_snap
            if self.kill_channel is None:
                return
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
            pending = self._pending_commands.get(ack.command)
            if pending is not None and now >= pending.sent_s:
                prev = pending.ack
                should_update = prev is None or (
                    now >= prev.updated_s
                    and not (
                        prev.result == MAV_RESULT_ACCEPTED
                        and ack.result != MAV_RESULT_ACCEPTED
                    )
                )
                if should_update:
                    self._pending_commands[ack.command] = PendingCommand(
                        command=pending.command,
                        confirmation=pending.confirmation,
                        sent_s=pending.sent_s,
                        attempts=pending.attempts,
                        ack=ack,
                    )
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
        elif frame.msgid == MSG_BATTERY_STATUS:
            if not self._is_autopilot_source(frame):
                return
            voltages_raw = frame.fields["voltages"]
            voltages_ext_raw = frame.fields["voltages_ext"]
            if (
                not isinstance(voltages_raw, tuple)
                or len(voltages_raw) != BATTERY_VOLTAGES_LEN
                or not isinstance(voltages_ext_raw, tuple)
                or len(voltages_ext_raw) != BATTERY_VOLTAGES_EXT_LEN
            ):
                return
            raw_remaining = int(frame.fields["battery_remaining"])
            remaining_pct = raw_remaining if 0 <= raw_remaining <= 100 else None
            battery_id = int(frame.fields["id"])
            snapshot = BatteryStatus(
                battery_id=battery_id,
                battery_function=int(frame.fields["battery_function"]),
                battery_type=int(frame.fields["type"]),
                temperature_cdeg=int(frame.fields["temperature"]),
                voltages_mv=tuple(int(v) for v in voltages_raw),
                voltages_ext_mv=tuple(int(v) for v in voltages_ext_raw),
                current_battery_ca=int(frame.fields["current_battery"]),
                current_consumed_mah=int(frame.fields["current_consumed"]),
                energy_consumed_hj=int(frame.fields["energy_consumed"]),
                battery_remaining_pct=remaining_pct,
                time_remaining_s=int(frame.fields["time_remaining"]),
                charge_state=int(frame.fields["charge_state"]),
                mode=int(frame.fields["mode"]),
                fault_bitmask=int(frame.fields["fault_bitmask"]),
                updated_s=now,
            )
            with self._lock:
                self._battery_statuses[battery_id] = snapshot
        elif frame.msgid == MSG_EKF_STATUS_REPORT:
            if not self._is_autopilot_source(frame):
                return
            variances = (
                frame.fields["velocity_variance"],
                frame.fields["pos_horiz_variance"],
                frame.fields["pos_vert_variance"],
                frame.fields["compass_variance"],
                frame.fields["terrain_alt_variance"],
                frame.fields["airspeed_variance"],
            )
            if not all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                and float(v) >= 0.0
                for v in variances
            ):
                return
            ekf_snap = EkfStatusReport(
                flags=int(frame.fields["flags"]),
                velocity_variance=float(variances[0]),
                pos_horiz_variance=float(variances[1]),
                pos_vert_variance=float(variances[2]),
                compass_variance=float(variances[3]),
                terrain_alt_variance=float(variances[4]),
                airspeed_variance=float(variances[5]),
                updated_s=now,
            )
            with self._lock:
                self._ekf_status = ekf_snap
        elif frame.msgid == MSG_VIBRATION:
            if not self._is_autopilot_source(frame):
                return
            vibs = (
                frame.fields["vibration_x"],
                frame.fields["vibration_y"],
                frame.fields["vibration_z"],
            )
            if not all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                and float(v) >= 0.0
                for v in vibs
            ):
                return
            vib_snap = VibrationState(
                time_usec=int(frame.fields["time_usec"]),
                vibration_x=float(vibs[0]),
                vibration_y=float(vibs[1]),
                vibration_z=float(vibs[2]),
                clipping_0=int(frame.fields["clipping_0"]),
                clipping_1=int(frame.fields["clipping_1"]),
                clipping_2=int(frame.fields["clipping_2"]),
                updated_s=now,
            )
            with self._lock:
                self._vibration = vib_snap
        elif frame.msgid == MSG_PARAM_VALUE:
            if not self._is_autopilot_source(frame):
                return
            raw_id = frame.fields["param_id"]
            if not isinstance(raw_id, bytes):
                return
            param_id = raw_id.split(b"\x00", 1)[0].decode("ascii", errors="replace")
            if not param_id:
                return
            raw_val = frame.fields["param_value"]
            if (
                isinstance(raw_val, bool)
                or not isinstance(raw_val, (int, float))
                or not math.isfinite(raw_val)
            ):
                return
            pv_snap = ParamValue(
                param_id=param_id,
                param_value=float(raw_val),
                param_type=int(frame.fields["param_type"]),
                param_count=int(frame.fields["param_count"]),
                param_index=int(frame.fields["param_index"]),
                updated_s=now,
            )
            with self._lock:
                if param_id in self._param_values:
                    del self._param_values[param_id]
                elif len(self._param_values) >= _MAX_PARAM_VALUES:
                    del self._param_values[next(iter(self._param_values))]
                self._param_values[param_id] = pv_snap
        elif frame.msgid == MSG_VFR_HUD:
            if not self._is_autopilot_source(frame):
                return
            airspeed = frame.fields["airspeed"]
            groundspeed = frame.fields["groundspeed"]
            alt = frame.fields["alt"]
            climb = frame.fields["climb"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (airspeed, groundspeed, alt, climb)
            ):
                return
            hud_snap = VfrHud(
                airspeed_mps=float(airspeed),
                groundspeed_mps=float(groundspeed),
                heading_deg=int(frame.fields["heading"]),
                throttle_pct=int(frame.fields["throttle"]),
                alt_m=float(alt),
                climb_mps=float(climb),
                updated_s=now,
            )
            with self._lock:
                self._vfr_hud = hud_snap
        elif frame.msgid == MSG_POWER_STATUS:
            if not self._is_autopilot_source(frame):
                return
            ps_snap = PowerStatus(
                vcc_mv=int(frame.fields["Vcc"]),
                vservo_mv=int(frame.fields["Vservo"]),
                flags=int(frame.fields["flags"]),
                updated_s=now,
            )
            with self._lock:
                self._power_status = ps_snap
        elif frame.msgid == MSG_SERVO_OUTPUT_RAW:
            if not self._is_autopilot_source(frame):
                return
            port = int(frame.fields["port"])
            servos = tuple(
                int(frame.fields[f"servo{i}_raw"]) for i in range(1, SERVO_OUTPUT_CHANNELS + 1)
            )
            so_snap = ServoOutputRaw(
                time_usec=int(frame.fields["time_usec"]),
                port=port,
                servos=servos,
                received_s=now,
            )
            with self._lock:
                self._servo_outputs[port] = so_snap
        elif frame.msgid == MSG_AUTOPILOT_VERSION:
            if not self._is_autopilot_source(frame):
                return
            raw_custom = frame.fields["flight_custom_version"]
            if not isinstance(raw_custom, bytes):
                return
            fsw = int(frame.fields["flight_sw_version"])
            av_snap = AutopilotVersion(
                capabilities=int(frame.fields["capabilities"]),
                flight_sw_version=fsw,
                fw_major=(fsw >> 24) & 0xFF,
                fw_minor=(fsw >> 16) & 0xFF,
                fw_patch=(fsw >> 8) & 0xFF,
                fw_type=fsw & 0xFF,
                flight_custom_version_hex=raw_custom.hex(),
                vendor_id=int(frame.fields["vendor_id"]),
                product_id=int(frame.fields["product_id"]),
                received_s=now,
            )
            with self._lock:
                self._autopilot_version = av_snap
        elif frame.msgid == MSG_NAV_CONTROLLER_OUTPUT:
            if not self._is_autopilot_source(frame):
                return
            nav_roll = frame.fields["nav_roll"]
            nav_pitch = frame.fields["nav_pitch"]
            alt_error = frame.fields["alt_error"]
            aspd_error = frame.fields["aspd_error"]
            xtrack_error = frame.fields["xtrack_error"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (nav_roll, nav_pitch, alt_error, aspd_error, xtrack_error)
            ):
                return
            nav_snap = NavControllerOutput(
                nav_roll_deg=float(nav_roll),
                nav_pitch_deg=float(nav_pitch),
                nav_bearing_deg=int(frame.fields["nav_bearing"]),
                target_bearing_deg=int(frame.fields["target_bearing"]),
                wp_dist_m=int(frame.fields["wp_dist"]),
                alt_error_m=float(alt_error),
                aspd_error_mps=float(aspd_error),
                xtrack_error_m=float(xtrack_error),
                received_s=now,
            )
            with self._lock:
                self._nav_controller_output = nav_snap
        elif frame.msgid == MSG_SYSTEM_TIME:
            if not self._is_autopilot_source(frame):
                return
            time_unix_usec = int(frame.fields["time_unix_usec"])
            time_boot_ms = int(frame.fields["time_boot_ms"])
            with self._lock:
                if self._system_time_last_boot_ms is None:
                    self._system_time_last_boot_ms = time_boot_ms
                    self._system_time_high_water_boot_ms = time_boot_ms
                else:
                    assert self._system_time_high_water_boot_ms is not None
                    if time_boot_ms < self._system_time_last_boot_ms:
                        rollback_ms = self._system_time_high_water_boot_ms - time_boot_ms
                        self._system_time_rollback_count += 1
                        if rollback_ms > self._system_time_max_rollback_ms:
                            self._system_time_max_rollback_ms = rollback_ms
                    elif time_boot_ms > self._system_time_high_water_boot_ms:
                        self._system_time_high_water_boot_ms = time_boot_ms
                    self._system_time_last_boot_ms = time_boot_ms
                self._system_time = SystemTime(
                    time_unix_usec=time_unix_usec,
                    time_boot_ms=time_boot_ms,
                    max_rollback_ms=self._system_time_max_rollback_ms,
                    rollback_count=self._system_time_rollback_count,
                    received_s=now,
                )
        elif frame.msgid == MSG_SCALED_IMU:
            if not self._is_autopilot_source(frame):
                return
            imu_snap = ScaledImu(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                xacc=int(frame.fields["xacc"]),
                yacc=int(frame.fields["yacc"]),
                zacc=int(frame.fields["zacc"]),
                xgyro=int(frame.fields["xgyro"]),
                ygyro=int(frame.fields["ygyro"]),
                zgyro=int(frame.fields["zgyro"]),
                xmag=int(frame.fields["xmag"]),
                ymag=int(frame.fields["ymag"]),
                zmag=int(frame.fields["zmag"]),
                temperature=int(frame.fields["temperature"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_imu = imu_snap
        elif frame.msgid == MSG_SCALED_IMU2:
            if not self._is_autopilot_source(frame):
                return
            imu2_snap = ScaledImu(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                xacc=int(frame.fields["xacc"]),
                yacc=int(frame.fields["yacc"]),
                zacc=int(frame.fields["zacc"]),
                xgyro=int(frame.fields["xgyro"]),
                ygyro=int(frame.fields["ygyro"]),
                zgyro=int(frame.fields["zgyro"]),
                xmag=int(frame.fields["xmag"]),
                ymag=int(frame.fields["ymag"]),
                zmag=int(frame.fields["zmag"]),
                temperature=int(frame.fields["temperature"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_imu2 = imu2_snap
        elif frame.msgid == MSG_SCALED_PRESSURE:
            if not self._is_autopilot_source(frame):
                return
            press_abs = frame.fields["press_abs"]
            press_diff = frame.fields["press_diff"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (press_abs, press_diff)
            ):
                return
            sp_snap = ScaledPressure(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                press_abs=float(press_abs),
                press_diff=float(press_diff),
                temperature=int(frame.fields["temperature"]),
                temperature_press_diff=int(frame.fields["temperature_press_diff"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_pressure = sp_snap
        elif frame.msgid == MSG_SCALED_PRESSURE2:
            if not self._is_autopilot_source(frame):
                return
            press_abs = frame.fields["press_abs"]
            press_diff = frame.fields["press_diff"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (press_abs, press_diff)
            ):
                return
            sp2_snap = ScaledPressure(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                press_abs=float(press_abs),
                press_diff=float(press_diff),
                temperature=int(frame.fields["temperature"]),
                temperature_press_diff=int(frame.fields["temperature_press_diff"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_pressure2 = sp2_snap
        elif frame.msgid == MSG_ATTITUDE_QUATERNION:
            if not self._is_autopilot_source(frame):
                return
            repr_raw = frame.fields["repr_offset_q"]
            if not isinstance(repr_raw, tuple) or len(repr_raw) != 4:
                return
            quat_and_rates = (
                frame.fields["q1"],
                frame.fields["q2"],
                frame.fields["q3"],
                frame.fields["q4"],
                frame.fields["rollspeed"],
                frame.fields["pitchspeed"],
                frame.fields["yawspeed"],
            )
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (*quat_and_rates, *repr_raw)
            ):
                return
            q1_f = float(quat_and_rates[0])
            q2_f = float(quat_and_rates[1])
            q3_f = float(quat_and_rates[2])
            q4_f = float(quat_and_rates[3])
            q_norm = math.hypot(q1_f, q2_f, q3_f, q4_f)
            if not math.isfinite(q_norm) or q_norm < 1e-6:
                return
            aq_snap = AttitudeQuaternion(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                q1=q1_f,
                q2=q2_f,
                q3=q3_f,
                q4=q4_f,
                rollspeed=float(quat_and_rates[4]),
                pitchspeed=float(quat_and_rates[5]),
                yawspeed=float(quat_and_rates[6]),
                repr_offset_q=(
                    float(repr_raw[0]),
                    float(repr_raw[1]),
                    float(repr_raw[2]),
                    float(repr_raw[3]),
                ),
                updated_s=now,
            )
            with self._lock:
                self._attitude_quaternion = aq_snap
        elif frame.msgid == MSG_ESC_TELEMETRY_1_TO_4:
            if not self._is_autopilot_source(frame):
                return
            raw_v = frame.fields["voltage"]
            raw_c = frame.fields["current"]
            raw_tc = frame.fields["totalcurrent"]
            raw_rpm = frame.fields["rpm"]
            raw_cnt = frame.fields["count"]
            raw_temp = frame.fields["temperature"]
            if not all(
                isinstance(arr, tuple) and len(arr) == ESC_TELEMETRY_CHANNELS
                for arr in (raw_v, raw_c, raw_tc, raw_rpm, raw_cnt, raw_temp)
            ):
                return
            esc_snap = EscTelemetry1To4(
                temperature_c=(
                    int(raw_temp[0]),
                    int(raw_temp[1]),
                    int(raw_temp[2]),
                    int(raw_temp[3]),
                ),
                voltage_v=(
                    int(raw_v[0]) / 100.0,
                    int(raw_v[1]) / 100.0,
                    int(raw_v[2]) / 100.0,
                    int(raw_v[3]) / 100.0,
                ),
                current_a=(
                    int(raw_c[0]) / 100.0,
                    int(raw_c[1]) / 100.0,
                    int(raw_c[2]) / 100.0,
                    int(raw_c[3]) / 100.0,
                ),
                totalcurrent_mah=(
                    int(raw_tc[0]),
                    int(raw_tc[1]),
                    int(raw_tc[2]),
                    int(raw_tc[3]),
                ),
                rpm=(
                    int(raw_rpm[0]),
                    int(raw_rpm[1]),
                    int(raw_rpm[2]),
                    int(raw_rpm[3]),
                ),
                count=(
                    int(raw_cnt[0]),
                    int(raw_cnt[1]),
                    int(raw_cnt[2]),
                    int(raw_cnt[3]),
                ),
                updated_s=now,
            )
            with self._lock:
                self._esc_telemetry_1_to_4 = esc_snap
        elif frame.msgid == MSG_MISSION_CURRENT:
            if not self._is_autopilot_source(frame):
                return
            mc_snap = MissionCurrent(
                seq=int(frame.fields["seq"]),
                total=int(frame.fields["total"]),
                mission_state=int(frame.fields["mission_state"]),
                mission_mode=int(frame.fields["mission_mode"]),
                updated_s=now,
            )
            with self._lock:
                self._mission_current = mc_snap
        elif frame.msgid == MSG_ATTITUDE_TARGET:
            if not self._is_autopilot_source(frame):
                return
            q_raw = frame.fields["q"]
            if not isinstance(q_raw, tuple) or len(q_raw) != 4:
                return
            rates_and_thrust = (
                frame.fields["body_roll_rate"],
                frame.fields["body_pitch_rate"],
                frame.fields["body_yaw_rate"],
                frame.fields["thrust"],
            )
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (*q_raw, *rates_and_thrust)
            ):
                return
            att_snap = AttitudeTarget(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                q=(float(q_raw[0]), float(q_raw[1]), float(q_raw[2]), float(q_raw[3])),
                body_roll_rate=float(rates_and_thrust[0]),
                body_pitch_rate=float(rates_and_thrust[1]),
                body_yaw_rate=float(rates_and_thrust[2]),
                thrust=float(rates_and_thrust[3]),
                type_mask=int(frame.fields["type_mask"]),
                updated_s=now,
            )
            with self._lock:
                self._attitude_target = att_snap
        elif frame.msgid == MSG_POSITION_TARGET_LOCAL_NED:
            if not self._is_autopilot_source(frame):
                return
            float_vals = (
                frame.fields["x"],
                frame.fields["y"],
                frame.fields["z"],
                frame.fields["vx"],
                frame.fields["vy"],
                frame.fields["vz"],
                frame.fields["afx"],
                frame.fields["afy"],
                frame.fields["afz"],
                frame.fields["yaw"],
                frame.fields["yaw_rate"],
            )
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in float_vals
            ):
                return
            pt_snap = PositionTargetLocalNed(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                coordinate_frame=int(frame.fields["coordinate_frame"]),
                type_mask=int(frame.fields["type_mask"]),
                x=float(float_vals[0]),
                y=float(float_vals[1]),
                z=float(float_vals[2]),
                vx=float(float_vals[3]),
                vy=float(float_vals[4]),
                vz=float(float_vals[5]),
                afx=float(float_vals[6]),
                afy=float(float_vals[7]),
                afz=float(float_vals[8]),
                yaw=float(float_vals[9]),
                yaw_rate=float(float_vals[10]),
                updated_s=now,
            )
            with self._lock:
                self._position_target_local_ned = pt_snap
        elif frame.msgid == MSG_AHRS:
            if not self._is_autopilot_source(frame):
                return
            ahrs_vals = (
                frame.fields["omegaIx"],
                frame.fields["omegaIy"],
                frame.fields["omegaIz"],
                frame.fields["accel_weight"],
                frame.fields["renorm_val"],
                frame.fields["error_rp"],
                frame.fields["error_yaw"],
            )
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in ahrs_vals
            ):
                return
            ahrs_snap = AhrsStatus(
                omega_ix=float(ahrs_vals[0]),
                omega_iy=float(ahrs_vals[1]),
                omega_iz=float(ahrs_vals[2]),
                accel_weight=float(ahrs_vals[3]),
                renorm_val=float(ahrs_vals[4]),
                error_rp=float(ahrs_vals[5]),
                error_yaw=float(ahrs_vals[6]),
                updated_s=now,
            )
            with self._lock:
                self._ahrs = ahrs_snap
        elif frame.msgid == MSG_STATUSTEXT:
            if not self._is_autopilot_source(frame):
                return
            raw_text = frame.fields["text"]
            if not isinstance(raw_text, bytes):
                return
            severity = int(frame.fields["severity"])
            chunk_id = int(frame.fields["id"])
            chunk_seq = int(frame.fields["chunk_seq"])
            text = raw_text.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            entry = StatusText(
                severity=severity,
                text=text,
                chunk_id=chunk_id,
                chunk_seq=chunk_seq,
                updated_s=now,
            )
            self._last_status_text = entry
            self._status_texts.append(entry)
            self._ingest_statustext_chunk(
                frame.sysid, frame.compid, severity, raw_text, chunk_id, chunk_seq, now
            )
        elif frame.msgid == MSG_GPS_RAW_INT:
            if not self._is_autopilot_source(frame):
                return
            self._gps_raw = GpsRaw(
                time_usec=int(frame.fields["time_usec"]),
                lat_deg=int(frame.fields["lat"]) / 1e7,
                lon_deg=int(frame.fields["lon"]) / 1e7,
                alt_m=int(frame.fields["alt"]) / 1000.0,
                eph_raw=int(frame.fields["eph"]),
                epv_raw=int(frame.fields["epv"]),
                vel_raw=int(frame.fields["vel"]),
                cog_raw=int(frame.fields["cog"]),
                fix_type=int(frame.fields["fix_type"]),
                satellites_visible=int(frame.fields["satellites_visible"]),
                h_acc_m=int(frame.fields["h_acc"]) / 1000.0,
                v_acc_m=int(frame.fields["v_acc"]) / 1000.0,
                updated_s=now,
            )
        elif frame.msgid == MSG_GLOBAL_POSITION_INT:
            if not self._is_autopilot_source(frame):
                return
            self._global_position = GlobalPosition(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                lat_deg=int(frame.fields["lat"]) / 1e7,
                lon_deg=int(frame.fields["lon"]) / 1e7,
                alt_m=int(frame.fields["alt"]) / 1000.0,
                relative_alt_m=int(frame.fields["relative_alt"]) / 1000.0,
                vx_mps=int(frame.fields["vx"]) / 100.0,
                vy_mps=int(frame.fields["vy"]) / 100.0,
                vz_mps=int(frame.fields["vz"]) / 100.0,
                hdg_raw=int(frame.fields["hdg"]),
                updated_s=now,
            )
        elif frame.msgid == MSG_EXTENDED_SYS_STATE:
            if not self._is_autopilot_source(frame):
                return
            self._extended_sys_state = ExtendedSysState(
                vtol_state=int(frame.fields["vtol_state"]),
                landed_state=int(frame.fields["landed_state"]),
                updated_s=now,
            )
        elif frame.msgid == MSG_DISTANCE_SENSOR:
            if not self._is_autopilot_source(frame):
                return
            orientation = int(frame.fields["orientation"])
            self._distance_sensors[orientation] = DistanceSensor(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                min_distance_cm=int(frame.fields["min_distance"]),
                max_distance_cm=int(frame.fields["max_distance"]),
                current_distance_cm=int(frame.fields["current_distance"]),
                sensor_type=int(frame.fields["type"]),
                sensor_id=int(frame.fields["id"]),
                orientation=orientation,
                covariance=int(frame.fields["covariance"]),
                signal_quality=int(frame.fields["signal_quality"]),
                updated_s=now,
            )
        elif frame.msgid == MSG_HOME_POSITION:
            if not self._is_autopilot_source(frame):
                return
            lat_deg = int(frame.fields["latitude"]) / 1e7
            lon_deg = int(frame.fields["longitude"]) / 1e7
            if not (-90.0 <= lat_deg <= 90.0 and -180.0 <= lon_deg <= 180.0):
                return
            q_raw = frame.fields["q"]
            if not isinstance(q_raw, tuple) or len(q_raw) != 4:
                return
            scalars_raw = (
                frame.fields["x"],
                frame.fields["y"],
                frame.fields["z"],
                frame.fields["approach_x"],
                frame.fields["approach_y"],
                frame.fields["approach_z"],
            )
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (*scalars_raw, *q_raw)):
                return
            if any(math.isinf(v) for v in (*scalars_raw, *q_raw)):
                return
            x_m, y_m, z_m, approach_x, approach_y, approach_z = (
                None if math.isnan(v) else float(v) for v in scalars_raw
            )
            q_val = (
                None
                if any(math.isnan(v) for v in q_raw)
                else (float(q_raw[0]), float(q_raw[1]), float(q_raw[2]), float(q_raw[3]))
            )
            self._home_position = HomePosition(
                lat_deg=lat_deg,
                lon_deg=lon_deg,
                alt_m=int(frame.fields["altitude"]) / 1000.0,
                x_m=x_m,
                y_m=y_m,
                z_m=z_m,
                q=q_val,
                approach_x_m=approach_x,
                approach_y_m=approach_y,
                approach_z_m=approach_z,
                time_usec=int(frame.fields["time_usec"]),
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

    def altitude_snapshot(self) -> AltitudeSnapshot | None:
        """Read-only altitude snapshot updated only on finite LOCAL_POSITION_NED or ALTITUDE."""
        with self._lock:
            return self._altitude_snapshot

    def attitude_fresh(self, now: float | None = None) -> bool:
        """True when a finite ATTITUDE yaw frame arrived within `stale_after_s`."""
        current = self._now(now)
        return (
            self._last_attitude_s is not None
            and current - self._last_attitude_s <= self.stale_after_s
        )

    def attitude(self) -> AttitudeState | None:
        """Read-only full ATTITUDE snapshot (roll/pitch/yaw/rates) from accepted autopilot, or None."""
        with self._lock:
            return self._attitude

    def attitude_state_fresh(self, now: float | None = None) -> bool:
        """True when a complete finite ATTITUDE snapshot arrived within `stale_after_s`."""
        current = self._now(now)
        with self._lock:
            att = self._attitude
        return att is not None and current - att.updated_s <= self.stale_after_s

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

    def pending_command(self, command: int) -> PendingCommand | None:
        """Read-only latest outbound COMMAND_LONG record for `command`, or None."""
        _check_int(command, "command", 0, 0xFFFF)
        return self._pending_commands.get(command)

    def pending_commands(self) -> dict[int, PendingCommand]:
        """Read-only shallow copy of tracked outbound COMMAND_LONG records."""
        return dict(self._pending_commands)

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

    def battery_status(self, battery_id: int = 0) -> BatteryStatus | None:
        """Read-only BATTERY_STATUS snapshot for `battery_id` from accepted autopilot, or None."""
        _check_int(battery_id, "battery_id", 0, 255)
        with self._lock:
            return self._battery_statuses.get(battery_id)

    def battery_statuses(self) -> dict[int, BatteryStatus]:
        """Read-only shallow copy of latest accepted BATTERY_STATUS snapshots keyed by battery_id."""
        with self._lock:
            return dict(self._battery_statuses)

    def battery_status_fresh(
        self,
        max_age_s: float | None = None,
        *,
        battery_id: int = 0,
        now: float | None = None,
    ) -> bool:
        """True when a BATTERY_STATUS snapshot for `battery_id` arrived within `max_age_s`."""
        _check_int(battery_id, "battery_id", 0, 255)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            bs = self._battery_statuses.get(battery_id)
        return bs is not None and current - bs.updated_s <= limit

    def ekf_status(self) -> EkfStatusReport | None:
        """Read-only EKF_STATUS_REPORT snapshot from the accepted autopilot, or None."""
        with self._lock:
            return self._ekf_status

    def ekf_status_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when the read-only EKF_STATUS_REPORT snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            ekf = self._ekf_status
        return ekf is not None and current - ekf.updated_s <= limit

    def vibration(self) -> VibrationState | None:
        """Read-only VIBRATION snapshot from the accepted autopilot, or None."""
        with self._lock:
            return self._vibration

    def vibration_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when the read-only VIBRATION snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            vib = self._vibration
        return vib is not None and current - vib.updated_s <= limit

    def param_value(self, param_id: str) -> ParamValue | None:
        """Read-only latest PARAM_VALUE snapshot for `param_id` from accepted autopilot, or None."""
        if not isinstance(param_id, str):
            raise FrameError("param_id must be a str")
        _encode_param_id(param_id, allow_empty=False)
        with self._lock:
            return self._param_values.get(param_id)

    def param_values(self) -> dict[str, ParamValue]:
        """Read-only shallow copy of cached PARAM_VALUE snapshots keyed by param_id."""
        with self._lock:
            return dict(self._param_values)

    def param_value_fresh(
        self,
        param_id: str,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a PARAM_VALUE snapshot for `param_id` arrived within `max_age_s`."""
        if not isinstance(param_id, str):
            raise FrameError("param_id must be a str")
        _encode_param_id(param_id, allow_empty=False)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            pv = self._param_values.get(param_id)
        return pv is not None and current - pv.updated_s <= limit

    def vfr_hud(self) -> VfrHud | None:
        """Read-only VFR_HUD snapshot from the accepted autopilot, or None."""
        with self._lock:
            return self._vfr_hud

    def vfr_hud_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when the read-only VFR_HUD snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            hud = self._vfr_hud
        return hud is not None and current - hud.updated_s <= limit

    def power_status(self) -> PowerStatus | None:
        """Read-only POWER_STATUS snapshot from the accepted autopilot, or None."""
        with self._lock:
            return self._power_status

    def power_status_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when the read-only POWER_STATUS snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            ps = self._power_status
        return ps is not None and current - ps.updated_s <= limit

    def servo_output_raw(self, port: int = 0) -> ServoOutputRaw | None:
        """Read-only SERVO_OUTPUT_RAW snapshot for `port` from accepted autopilot, or None."""
        _check_int(port, "port", 0, 255)
        with self._lock:
            return self._servo_outputs.get(port)

    def servo_outputs(self) -> dict[int, ServoOutputRaw]:
        """Shallow copy of all per-port SERVO_OUTPUT_RAW snapshots from accepted autopilot."""
        with self._lock:
            return dict(self._servo_outputs)

    def servo_output_raw_fresh(
        self,
        max_age_s: float | None = None,
        *,
        port: int = 0,
        now: float | None = None,
    ) -> bool:
        """True when a SERVO_OUTPUT_RAW snapshot for `port` arrived within `max_age_s`."""
        _check_int(port, "port", 0, 255)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            so = self._servo_outputs.get(port)
        return so is not None and current - so.received_s <= limit

    def autopilot_version(self) -> AutopilotVersion | None:
        """Read-only AUTOPILOT_VERSION snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._autopilot_version

    def nav_controller_output(self) -> NavControllerOutput | None:
        """Read-only NAV_CONTROLLER_OUTPUT snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._nav_controller_output

    def nav_controller_output_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a finite NAV_CONTROLLER_OUTPUT snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            nav = self._nav_controller_output
        return nav is not None and current - nav.received_s <= limit

    def system_time(self) -> SystemTime | None:
        """Read-only SYSTEM_TIME snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._system_time

    def system_time_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a SYSTEM_TIME snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            st = self._system_time
        return st is not None and current - st.received_s <= limit

    def scaled_imu(self) -> ScaledImu | None:
        """Read-only SCALED_IMU snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._scaled_imu

    def scaled_imu_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a SCALED_IMU snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            imu = self._scaled_imu
        return imu is not None and current - imu.updated_s <= limit

    def scaled_imu2(self) -> ScaledImu | None:
        """Read-only SCALED_IMU2 snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._scaled_imu2

    def scaled_imu2_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a SCALED_IMU2 snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            imu2 = self._scaled_imu2
        return imu2 is not None and current - imu2.updated_s <= limit

    def imu_disagreement_g(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> float | None:
        """3D accelerometer disagreement norm (g) when BOTH SCALED_IMU and SCALED_IMU2 are fresh."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            imu1 = self._scaled_imu
            imu2 = self._scaled_imu2
        if imu1 is None or imu2 is None:
            return None
        if current - imu1.updated_s > limit or current - imu2.updated_s > limit:
            return None
        return imu_disagreement_g(imu1, imu2)

    def scaled_pressure(self) -> ScaledPressure | None:
        """Read-only SCALED_PRESSURE snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._scaled_pressure

    def scaled_pressure_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a SCALED_PRESSURE snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            sp = self._scaled_pressure
        return sp is not None and current - sp.updated_s <= limit

    def scaled_pressure2(self) -> ScaledPressure | None:
        """Read-only SCALED_PRESSURE2 snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._scaled_pressure2

    def scaled_pressure2_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a SCALED_PRESSURE2 snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            sp2 = self._scaled_pressure2
        return sp2 is not None and current - sp2.updated_s <= limit

    def baro_discrepancy_hpa(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> float | None:
        """Absolute pressure discrepancy (hPa) when BOTH SCALED_PRESSURE and SCALED_PRESSURE2 are fresh."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            sp1 = self._scaled_pressure
            sp2 = self._scaled_pressure2
        if sp1 is None or sp2 is None:
            return None
        if current - sp1.updated_s > limit or current - sp2.updated_s > limit:
            return None
        return baro_discrepancy_hpa(sp1, sp2)

    def attitude_quaternion(self) -> AttitudeQuaternion | None:
        """Read-only ATTITUDE_QUATERNION snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._attitude_quaternion

    def attitude_quaternion_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when an ATTITUDE_QUATERNION snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            aq = self._attitude_quaternion
        return aq is not None and current - aq.updated_s <= limit

    def esc_telemetry_1_to_4(self) -> EscTelemetry1To4 | None:
        """Read-only ESC_TELEMETRY_1_TO_4 snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._esc_telemetry_1_to_4

    def esc_telemetry_1_to_4_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when an ESC_TELEMETRY_1_TO_4 snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            esc = self._esc_telemetry_1_to_4
        return esc is not None and current - esc.updated_s <= limit

    def mission_current(self) -> MissionCurrent | None:
        """Read-only MISSION_CURRENT snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._mission_current

    def mission_current_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a MISSION_CURRENT snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            mc = self._mission_current
        return mc is not None and current - mc.updated_s <= limit

    def attitude_target(self) -> AttitudeTarget | None:
        """Read-only ATTITUDE_TARGET snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._attitude_target

    def attitude_target_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when an ATTITUDE_TARGET snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            att = self._attitude_target
        return att is not None and current - att.updated_s <= limit

    def position_target_local_ned(self) -> PositionTargetLocalNed | None:
        """Read-only POSITION_TARGET_LOCAL_NED snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._position_target_local_ned

    def position_target_local_ned_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when a POSITION_TARGET_LOCAL_NED snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            pt = self._position_target_local_ned
        return pt is not None and current - pt.updated_s <= limit

    def attitude_tracking_error_deg(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> float | None:
        """Geodesic 3D attitude tracking error (deg) between fresh ATTITUDE and ATTITUDE_TARGET."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            att = self._attitude
            tgt = self._attitude_target
        if att is None or tgt is None:
            return None
        if current - att.updated_s > limit or current - tgt.updated_s > limit:
            return None
        return attitude_tracking_error_deg(
            math.radians(att.roll_deg),
            math.radians(att.pitch_deg),
            math.radians(att.yaw_deg),
            tgt.q,
        )

    def ahrs(self) -> AhrsStatus | None:
        """Read-only AHRS snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._ahrs

    def ahrs_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when an AHRS snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            ahrs = self._ahrs
        return ahrs is not None and current - ahrs.updated_s <= limit

    def rc_channels(self) -> RcChannels | None:
        """Read-only RC_CHANNELS snapshot from accepted autopilot, or None."""
        with self._lock:
            return self._rc_channels

    def rc_channels_fresh(
        self,
        max_age_s: float | None = None,
        *,
        now: float | None = None,
    ) -> bool:
        """True when an RC_CHANNELS snapshot arrived within `max_age_s`."""
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            rc = self._rc_channels
        return rc is not None and current - rc.updated_s <= limit

    def last_status_text(self) -> StatusText | None:
        """Read-only latest STATUSTEXT snapshot from the accepted autopilot, or None."""
        return self._last_status_text

    def status_texts(self) -> tuple[StatusText, ...]:
        """Read-only bounded history (latest 64) of accepted autopilot STATUSTEXT frames."""
        return tuple(self._status_texts)

    def last_reassembled_status_text(self) -> ReassembledStatusText | None:
        """Read-only latest reassembled MAVLink 2 STATUSTEXT message, or None."""
        return self._last_reassembled_status_text

    def reassembled_status_texts(self) -> tuple[ReassembledStatusText, ...]:
        """Read-only bounded history (latest 64) of reassembled MAVLink 2 STATUSTEXT messages."""
        return tuple(self._reassembled_status_texts)

    def gps_raw(self) -> GpsRaw | None:
        """Read-only GPS_RAW_INT snapshot from the accepted autopilot, or None."""
        return self._gps_raw

    def gps_raw_fresh(self, now: float | None = None) -> bool:
        """True when the read-only GPS_RAW_INT snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._gps_raw is not None
            and current - self._gps_raw.updated_s <= self.stale_after_s
        )

    def global_position(self) -> GlobalPosition | None:
        """Read-only GLOBAL_POSITION_INT snapshot from the accepted autopilot, or None."""
        return self._global_position

    def global_position_fresh(self, now: float | None = None) -> bool:
        """True when the read-only GLOBAL_POSITION_INT snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._global_position is not None
            and current - self._global_position.updated_s <= self.stale_after_s
        )

    def drone_pose(
        self, now: float | None = None, *, require_gps_3d_fix: bool = False
    ) -> DronePose | None:
        """Build a `companion.DronePose` from fresh GLOBAL_POSITION_INT + nose heading, or None.

        Prefers fresh `ATTITUDE` nose yaw when available, falls back to
        `GLOBAL_POSITION_INT.hdg_deg` when valid, and finally `pose().heading_deg`.
        Fails closed to None when `GLOBAL_POSITION_INT` is absent, stale, or out of range,
        or (when opt-in `require_gps_3d_fix=True`) when fresh `GPS_RAW_INT` does not report
        a 3D fix (`fix_type >= 3`).
        """
        if not isinstance(require_gps_3d_fix, bool):
            raise ValueError("require_gps_3d_fix must be a bool")
        current = self._now(now)
        gp = self._global_position
        if gp is None or not self.global_position_fresh(current):
            return None
        if require_gps_3d_fix and (
            not self.gps_raw_fresh(current)
            or self._gps_raw is None
            or not self._gps_raw.has_3d_fix
        ):
            return None
        if not (-90.0 <= gp.lat_deg <= 90.0 and -180.0 <= gp.lon_deg <= 180.0):
            return None
        if self.attitude_fresh(current) and self._attitude_yaw_deg is not None:
            heading_deg = self._attitude_yaw_deg
        elif gp.hdg_deg is not None:
            heading_deg = gp.hdg_deg
        else:
            heading_deg = self._last_pose.heading_deg
        return DronePose(lat=gp.lat_deg, lon=gp.lon_deg, heading_deg=heading_deg)

    def extended_sys_state(self) -> ExtendedSysState | None:
        """Read-only EXTENDED_SYS_STATE snapshot from the accepted autopilot, or None."""
        return self._extended_sys_state

    def extended_sys_state_fresh(self, now: float | None = None) -> bool:
        """True when the read-only EXTENDED_SYS_STATE snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._extended_sys_state is not None
            and current - self._extended_sys_state.updated_s <= self.stale_after_s
        )

    def distance_sensor(
        self, orientation: int = MAV_SENSOR_ROTATION_PITCH_270
    ) -> DistanceSensor | None:
        """Read-only DISTANCE_SENSOR snapshot for `orientation`, or None."""
        _check_int(orientation, "orientation", 0, 255)
        return self._distance_sensors.get(orientation)

    def distance_sensor_fresh(
        self, orientation: int = MAV_SENSOR_ROTATION_PITCH_270, now: float | None = None
    ) -> bool:
        """True when a DISTANCE_SENSOR snapshot for `orientation` arrived within `stale_after_s`."""
        _check_int(orientation, "orientation", 0, 255)
        current = self._now(now)
        ds = self._distance_sensors.get(orientation)
        return ds is not None and current - ds.updated_s <= self.stale_after_s

    def distance_sensors(self) -> dict[int, DistanceSensor]:
        """Read-only shallow copy of latest accepted DISTANCE_SENSOR snapshots keyed by orientation."""
        return dict(self._distance_sensors)

    def downward_range_m(self, now: float | None = None) -> float | None:
        """Fresh in-range downward (PITCH_270) DISTANCE_SENSOR reading in meters, or None."""
        current = self._now(now)
        if not self.distance_sensor_fresh(MAV_SENSOR_ROTATION_PITCH_270, current):
            return None
        ds = self._distance_sensors.get(MAV_SENSOR_ROTATION_PITCH_270)
        return None if ds is None else ds.current_distance_m

    def forward_obstacle_m(self, now: float | None = None) -> float | None:
        """Fresh in-range forward (ROTATION_NONE) DISTANCE_SENSOR reading in meters, or None."""
        current = self._now(now)
        if not self.distance_sensor_fresh(MAV_SENSOR_ROTATION_NONE, current):
            return None
        ds = self._distance_sensors.get(MAV_SENSOR_ROTATION_NONE)
        return None if ds is None else ds.current_distance_m

    def home_position(self) -> HomePosition | None:
        """Read-only HOME_POSITION snapshot from the accepted autopilot, or None."""
        return self._home_position

    def home_position_fresh(self, now: float | None = None) -> bool:
        """True when the read-only HOME_POSITION snapshot is within `stale_after_s`."""
        current = self._now(now)
        return (
            self._home_position is not None
            and current - self._home_position.updated_s <= self.stale_after_s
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
        signing = self._signing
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
            signing=signing,
        )
        sent = self._transmit(datagram)
        self._seq = (self._seq + 1) % 256
        if sent and signing is not None and signing.sign_outgoing:
            self.frames_signed_sent += 1
        self._last_heartbeat_sent_s = current

    def setup_signing(
        self,
        signing: MavlinkSigning,
        *,
        send_setup: bool = True,
        initial_timestamp: int | None = None,
    ) -> int:
        """Opt-in: send SETUP_SIGNING (when requested) and activate MAVLink 2 signing."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        if not isinstance(signing, MavlinkSigning):
            raise MavlinkError("signing must be a MavlinkSigning instance")
        if not isinstance(send_setup, bool):
            raise MavlinkError("send_setup must be a bool")
        ts = signing.timestamp if initial_timestamp is None else initial_timestamp
        if initial_timestamp is None and ts > SIGNATURE_TIMESTAMP_MAX:
            raise SignatureError("signing timestamp exhausted 48-bit range")
        _check_int(ts, "initial_timestamp", 0, SIGNATURE_TIMESTAMP_MAX)
        if send_setup:
            prior = self._signing
            init_ts, datagram = signing.setup_signing_payload(
                seq=self._seq,
                target_system=self._target_system,
                target_component=self._target_component,
                initial_timestamp=ts,
                sysid=self._system_id,
                compid=self._component_id,
                signing=prior,
            )
            sent = self._transmit(datagram)
            self._seq = (self._seq + 1) % 256
            if not sent:
                return init_ts
            if prior is not None and prior.sign_outgoing:
                self.frames_signed_sent += 1
            aligned = min(SIGNATURE_TIMESTAMP_MAX, init_ts + SIGNATURE_NEW_STREAM_WINDOW_10US)
            signing.sync_timestamp(aligned)
        else:
            init_ts = ts
            signing.sync_timestamp(init_ts)
        self._signing = signing
        return init_ts

    def _send_command_long(
        self,
        command: int,
        *,
        confirmation: int = 0,
        param1: float = 0.0,
        param2: float = 0.0,
        param3: float = 0.0,
        param4: float = 0.0,
        param5: float = 0.0,
        param6: float = 0.0,
        param7: float = 0.0,
        now: float | None = None,
    ) -> None:
        if self._closed:
            raise MavlinkError("adapter is closed")
        _check_int(command, "command", 0, 0xFFFF)
        _check_int(confirmation, "confirmation", 0, 255)
        current = self._now(now)
        signing = self._signing
        datagram = encode_command_long(
            seq=self._seq,
            command=command,
            target_system=self._target_system,
            target_component=self._target_component,
            confirmation=confirmation,
            param1=param1,
            param2=param2,
            param3=param3,
            param4=param4,
            param5=param5,
            param6=param6,
            param7=param7,
            sysid=self._system_id,
            compid=self._component_id,
            signing=signing,
        )
        sent = self._transmit(datagram)
        if not sent:
            return
        self._seq = (self._seq + 1) % 256
        if signing is not None and signing.sign_outgoing:
            self.frames_signed_sent += 1
        prior = self._pending_commands.get(command)
        attempts = (prior.attempts + 1) if (prior is not None and confirmation > 0) else 1
        self._pending_commands[command] = PendingCommand(
            command=command,
            confirmation=confirmation,
            sent_s=current,
            attempts=attempts,
            ack=None,
        )

    def request_return_to_launch(
        self, confirmation: int = 0, *, now: float | None = None
    ) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_NAV_RETURN_TO_LAUNCH to the target autopilot."""
        self._send_command_long(
            MAV_CMD_NAV_RETURN_TO_LAUNCH, confirmation=confirmation, now=now
        )

    def request_land(self, confirmation: int = 0, *, now: float | None = None) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_NAV_LAND (21) to the target autopilot."""
        self._send_command_long(MAV_CMD_NAV_LAND, confirmation=confirmation, now=now)

    def request_mode(
        self,
        custom_mode: int,
        *,
        base_mode: int = MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
        confirmation: int = 0,
        now: float | None = None,
    ) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_DO_SET_MODE (176) to the target autopilot."""
        _check_int(custom_mode, "custom_mode", 0, COMMAND_LONG_EXACT_INT_MAX)
        _check_int(base_mode, "base_mode", 0, 255)
        self._send_command_long(
            MAV_CMD_DO_SET_MODE,
            confirmation=confirmation,
            param1=float(base_mode),
            param2=float(custom_mode),
            now=now,
        )

    def request_message_interval(
        self,
        msgid: int,
        interval_us: int,
        *,
        confirmation: int = 0,
        now: float | None = None,
    ) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_SET_MESSAGE_INTERVAL (511) to the target autopilot."""
        _check_int(msgid, "msgid", 0, 0xFFFFFF)
        _check_int(interval_us, "interval_us", -1, COMMAND_LONG_EXACT_INT_MAX)
        self._send_command_long(
            MAV_CMD_SET_MESSAGE_INTERVAL,
            confirmation=confirmation,
            param1=float(msgid),
            param2=float(interval_us),
            now=now,
        )

    def request_message(
        self,
        msgid: int,
        *,
        param2: float = 0.0,
        confirmation: int = 0,
        now: float | None = None,
    ) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_REQUEST_MESSAGE (512) to the target autopilot."""
        _check_int(msgid, "msgid", 0, 0xFFFFFF)
        if isinstance(param2, bool) or not isinstance(param2, (int, float)) or not math.isfinite(param2):
            raise FrameError("param2 must be finite")
        self._send_command_long(
            MAV_CMD_REQUEST_MESSAGE,
            confirmation=confirmation,
            param1=float(msgid),
            param2=float(param2),
            now=now,
        )

    def request_param_read(
        self,
        param_id: str = "",
        *,
        param_index: int = -1,
        now: float | None = None,
    ) -> None:
        """Opt-in: send PARAM_REQUEST_READ (ID 20) by name (`param_index=-1`) or index."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        if not isinstance(param_id, str):
            raise FrameError("param_id must be a str")
        _check_int(param_index, "param_index", -1, 0x7FFF)
        self._now(now)
        signing = self._signing
        datagram = encode_param_request_read(
            seq=self._seq,
            target_system=self._target_system,
            target_component=self._target_component,
            param_id=param_id,
            param_index=param_index,
            sysid=self._system_id,
            compid=self._component_id,
            signing=signing,
        )
        sent = self._transmit(datagram)
        if not sent:
            return
        self._seq = (self._seq + 1) % 256
        if signing is not None and signing.sign_outgoing:
            self.frames_signed_sent += 1

    def send_obstacle_distance(
        self,
        distances_cm: Sequence[int],
        *,
        min_distance_cm: int = 20,
        max_distance_cm: int = 2500,
        increment_deg: int = 5,
        increment_f: float = 5.0,
        angle_offset_deg: float = 0.0,
        sensor_type: int = MAV_DISTANCE_SENSOR_LASER,
        frame: int = MAV_FRAME_BODY_FRD,
        time_usec: int | None = None,
    ) -> None:
        """Opt-in: send one OBSTACLE_DISTANCE (ID 330) proximity scan frame to the autopilot."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        if time_usec is None:
            now_s = self._now(None)
            elapsed = now_s - self._boot_s
            scaled = max(0.0, elapsed) * 1_000_000.0
            if not math.isfinite(elapsed) or not math.isfinite(scaled):
                raise MavlinkError("clock elapsed time must be finite")
            stamp_us = int(scaled) & 0xFFFFFFFFFFFFFFFF
        else:
            stamp_us = time_usec
        signing = self._signing
        datagram = encode_obstacle_distance(
            seq=self._seq,
            time_usec=stamp_us,
            distances=distances_cm,
            min_distance=min_distance_cm,
            max_distance=max_distance_cm,
            sensor_type=sensor_type,
            increment=increment_deg,
            increment_f=increment_f,
            angle_offset=angle_offset_deg,
            frame=frame,
            sysid=self._system_id,
            compid=self._component_id,
            signing=signing,
        )
        sent = self._transmit(datagram)
        self._seq = (self._seq + 1) % 256
        if sent and signing is not None and signing.sign_outgoing:
            self.frames_signed_sent += 1

    def send(self, cmd: Command, *, now: float | None = None) -> None:
        """Encode a normalized command as a body-frame velocity + yaw-rate setpoint."""
        if self._closed:
            raise MavlinkError("adapter is closed")
        values: list[float] = []
        for name, value in (("yaw", cmd.yaw), ("forward", cmd.forward), ("climb", cmd.climb)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise MavlinkError(f"{name} must be finite")
            values.append(max(-1.0, min(1.0, float(value))))
        yaw, forward, climb = values
        now_s = self._now(now)
        elapsed_ms = max(0.0, now_s - self._boot_s) * 1000.0
        if not math.isfinite(elapsed_ms):
            raise MavlinkError("clock elapsed time must be finite")
        boot_ms = min(0xFFFFFFFF, max(0, int(elapsed_ms)))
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
        signing = self._signing
        datagram = encode_message(
            MSG_SET_POSITION_TARGET_LOCAL_NED,
            fields,
            seq=self._seq,
            sysid=self._system_id,
            compid=self._component_id,
            signing=signing,
        )
        sent = self._transmit(datagram)
        self._seq = (self._seq + 1) % 256
        if sent and signing is not None and signing.sign_outgoing:
            self.frames_signed_sent += 1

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
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode a HEARTBEAT (defaults: quadrotor, PX4 autopilot type, active)."""
    return encode_message(
        MSG_HEARTBEAT,
        (custom_mode, type, autopilot, base_mode, system_status, mavlink_version),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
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
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode ATTITUDE (radians and rad/s; yaw is NED clockwise from north)."""
    return encode_message(
        MSG_ATTITUDE,
        (time_boot_ms, roll, pitch, yaw, rollspeed, pitchspeed, yawspeed),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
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
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode LOCAL_POSITION_NED (metres, NED; z down)."""
    return encode_message(
        MSG_LOCAL_POSITION_NED,
        (time_boot_ms, x, y, z, vx, vy, vz),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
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
    signing: MavlinkSigning | None = None,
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
        signing=signing,
    )


def encode_statustext(
    *,
    seq: int,
    severity: int,
    text: str | bytes | bytearray,
    id: int = 0,
    chunk_seq: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode STATUSTEXT (ID 253, 54-byte MAVLink 2 layout with chunking extensions)."""
    _check_int(severity, "severity", 0, 255)
    _check_int(id, "id", 0, 0xFFFF)
    _check_int(chunk_seq, "chunk_seq", 0, 255)
    if isinstance(text, str):
        raw = text.encode("utf-8")
    elif isinstance(text, (bytes, bytearray)):
        raw = bytes(text)
    else:
        raise FrameError("text must be str or bytes")
    if len(raw) > STATUSTEXT_MAX_LEN:
        raise FrameError(f"text length {len(raw)} exceeds {STATUSTEXT_MAX_LEN}")
    return encode_message(
        MSG_STATUSTEXT,
        (severity, raw, id, chunk_seq),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_setup_signing(
    *,
    seq: int,
    target_system: int = 1,
    target_component: int = 1,
    secret_key: bytes | bytearray,
    initial_timestamp: int,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SETUP_SIGNING (ID 256, 42-byte wire layout)."""
    _check_int(target_system, "target_system", 0, 255)
    _check_int(target_component, "target_component", 0, 255)
    _check_int(initial_timestamp, "initial_timestamp", 0, 0xFFFFFFFFFFFFFFFF)
    if not isinstance(secret_key, (bytes, bytearray)) or len(secret_key) != SIGNATURE_SECRET_KEY_LEN:
        raise FrameError(f"secret_key must be exactly {SIGNATURE_SECRET_KEY_LEN} bytes")
    return encode_message(
        MSG_SETUP_SIGNING,
        (initial_timestamp, target_system, target_component, bytes(secret_key)),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_gps_raw_int(
    *,
    seq: int,
    time_usec: int = 0,
    fix_type: int = 0,
    lat: int = 0,
    lon: int = 0,
    alt: int = 0,
    eph: int = UINT16_UNKNOWN,
    epv: int = UINT16_UNKNOWN,
    vel: int = UINT16_UNKNOWN,
    cog: int = UINT16_UNKNOWN,
    satellites_visible: int = 255,
    alt_ellipsoid: int = 0,
    h_acc: int = 0,
    v_acc: int = 0,
    vel_acc: int = 0,
    hdg_acc: int = 0,
    yaw: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode GPS_RAW_INT (ID 24, 52-byte full MAVLink 2 common dialect layout)."""
    _check_int(time_usec, "time_usec", 0, 0xFFFFFFFFFFFFFFFF)
    _check_int(lat, "lat", -0x80000000, 0x7FFFFFFF)
    _check_int(lon, "lon", -0x80000000, 0x7FFFFFFF)
    _check_int(alt, "alt", -0x80000000, 0x7FFFFFFF)
    _check_int(eph, "eph", 0, 0xFFFF)
    _check_int(epv, "epv", 0, 0xFFFF)
    _check_int(vel, "vel", 0, 0xFFFF)
    _check_int(cog, "cog", 0, 0xFFFF)
    _check_int(fix_type, "fix_type", 0, 255)
    _check_int(satellites_visible, "satellites_visible", 0, 255)
    _check_int(alt_ellipsoid, "alt_ellipsoid", -0x80000000, 0x7FFFFFFF)
    _check_int(h_acc, "h_acc", 0, 0xFFFFFFFF)
    _check_int(v_acc, "v_acc", 0, 0xFFFFFFFF)
    _check_int(vel_acc, "vel_acc", 0, 0xFFFFFFFF)
    _check_int(hdg_acc, "hdg_acc", 0, 0xFFFFFFFF)
    _check_int(yaw, "yaw", 0, 0xFFFF)
    return encode_message(
        MSG_GPS_RAW_INT,
        (
            time_usec,
            lat,
            lon,
            alt,
            eph,
            epv,
            vel,
            cog,
            fix_type,
            satellites_visible,
            alt_ellipsoid,
            h_acc,
            v_acc,
            vel_acc,
            hdg_acc,
            yaw,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_global_position_int(
    *,
    seq: int,
    time_boot_ms: int = 0,
    lat: int = 0,
    lon: int = 0,
    alt: int = 0,
    relative_alt: int = 0,
    vx: int = 0,
    vy: int = 0,
    vz: int = 0,
    hdg: int = UINT16_UNKNOWN,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode GLOBAL_POSITION_INT (ID 33, 28-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    _check_int(lat, "lat", -0x80000000, 0x7FFFFFFF)
    _check_int(lon, "lon", -0x80000000, 0x7FFFFFFF)
    _check_int(alt, "alt", -0x80000000, 0x7FFFFFFF)
    _check_int(relative_alt, "relative_alt", -0x80000000, 0x7FFFFFFF)
    _check_int(vx, "vx", -0x8000, 0x7FFF)
    _check_int(vy, "vy", -0x8000, 0x7FFF)
    _check_int(vz, "vz", -0x8000, 0x7FFF)
    _check_int(hdg, "hdg", 0, 0xFFFF)
    return encode_message(
        MSG_GLOBAL_POSITION_INT,
        (time_boot_ms, lat, lon, alt, relative_alt, vx, vy, vz, hdg),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_extended_sys_state(
    *,
    seq: int,
    vtol_state: int = 0,
    landed_state: int = MAV_LANDED_STATE_UNDEFINED,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode EXTENDED_SYS_STATE (ID 245, 2-byte MAVLink 2 common dialect layout)."""
    _check_int(vtol_state, "vtol_state", 0, 255)
    _check_int(landed_state, "landed_state", 0, 255)
    return encode_message(
        MSG_EXTENDED_SYS_STATE,
        (vtol_state, landed_state),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_distance_sensor(
    *,
    seq: int,
    time_boot_ms: int = 0,
    min_distance: int = 20,
    max_distance: int = 5000,
    current_distance: int = 0,
    type: int = MAV_DISTANCE_SENSOR_LASER,
    id: int = 0,
    orientation: int = MAV_SENSOR_ROTATION_PITCH_270,
    covariance: int = 255,
    horizontal_fov: float = 0.0,
    vertical_fov: float = 0.0,
    quaternion: Sequence[float] = (0.0, 0.0, 0.0, 0.0),
    signal_quality: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode DISTANCE_SENSOR (ID 132, 39-byte full MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    _check_int(min_distance, "min_distance", 0, 0xFFFF)
    _check_int(max_distance, "max_distance", 0, 0xFFFF)
    if min_distance > max_distance:
        raise FrameError("min_distance must be <= max_distance")
    _check_int(current_distance, "current_distance", 0, 0xFFFF)
    _check_int(type, "type", 0, 255)
    _check_int(id, "id", 0, 255)
    _check_int(orientation, "orientation", 0, 255)
    _check_int(covariance, "covariance", 0, 255)
    _check_int(signal_quality, "signal_quality", 0, 255)
    if not isinstance(quaternion, Sequence) or isinstance(
        quaternion, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError("quaternion must be a sequence of 4 finite numbers")
    return encode_message(
        MSG_DISTANCE_SENSOR,
        (
            time_boot_ms,
            min_distance,
            max_distance,
            current_distance,
            type,
            id,
            orientation,
            covariance,
            horizontal_fov,
            vertical_fov,
            quaternion,
            signal_quality,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_home_position(
    *,
    seq: int,
    latitude: int = 0,
    longitude: int = 0,
    altitude: int = 0,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
    q: Sequence[float] = (1.0, 0.0, 0.0, 0.0),
    approach_x: float = 0.0,
    approach_y: float = 0.0,
    approach_z: float = 0.0,
    time_usec: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode HOME_POSITION (ID 242, 60-byte full MAVLink 2 common dialect layout)."""
    _check_int(latitude, "latitude", -0x80000000, 0x7FFFFFFF)
    _check_int(longitude, "longitude", -0x80000000, 0x7FFFFFFF)
    _check_int(altitude, "altitude", -0x80000000, 0x7FFFFFFF)
    _check_int(time_usec, "time_usec", 0, 0xFFFFFFFFFFFFFFFF)
    if not isinstance(q, Sequence) or isinstance(q, (str, bytes, bytearray, memoryview)):
        raise FrameError("q must be a sequence of 4 finite numbers")
    return encode_message(
        MSG_HOME_POSITION,
        (
            latitude,
            longitude,
            altitude,
            x,
            y,
            z,
            q,
            approach_x,
            approach_y,
            approach_z,
            time_usec,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_obstacle_distance(
    *,
    seq: int,
    time_usec: int = 0,
    distances: Sequence[int],
    min_distance: int = 20,
    max_distance: int = 2500,
    sensor_type: int = MAV_DISTANCE_SENSOR_LASER,
    increment: int = 5,
    increment_f: float = 5.0,
    angle_offset: float = 0.0,
    frame: int = MAV_FRAME_BODY_FRD,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode OBSTACLE_DISTANCE (ID 330, 167-byte full MAVLink 2 common dialect layout)."""
    _check_int(time_usec, "time_usec", 0, 0xFFFFFFFFFFFFFFFF)
    if not isinstance(distances, Sequence) or isinstance(
        distances, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError(f"distances must be a sequence of {OBSTACLE_DISTANCE_BINS} integers")
    if len(distances) != OBSTACLE_DISTANCE_BINS:
        raise FrameError(
            f"distances must contain exactly {OBSTACLE_DISTANCE_BINS} bins, got {len(distances)}"
        )
    checked_distances = tuple(
        _check_int(val, f"distances[{idx}]", 0, 0xFFFF) for idx, val in enumerate(distances)
    )
    _check_int(min_distance, "min_distance", 0, 0xFFFF)
    _check_int(max_distance, "max_distance", 0, 0xFFFF)
    if min_distance > max_distance:
        raise FrameError("min_distance must be <= max_distance")
    _check_int(sensor_type, "sensor_type", 0, 255)
    _check_int(increment, "increment", 0, 255)
    if (
        isinstance(increment_f, bool)
        or not isinstance(increment_f, (int, float))
        or not math.isfinite(increment_f)
        or increment_f < 0.0
    ):
        raise FrameError("increment_f must be finite and >= 0")
    if (
        isinstance(angle_offset, bool)
        or not isinstance(angle_offset, (int, float))
        or not math.isfinite(angle_offset)
    ):
        raise FrameError("angle_offset must be finite")
    _check_int(frame, "frame", 0, 255)
    return encode_message(
        MSG_OBSTACLE_DISTANCE,
        (
            time_usec,
            checked_distances,
            min_distance,
            max_distance,
            sensor_type,
            increment,
            float(increment_f),
            float(angle_offset),
            frame,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_battery_status(
    *,
    seq: int,
    id: int = 0,
    battery_function: int = 0,
    type: int = 0,
    temperature: int = BATTERY_TEMP_INVALID_CDEG,
    voltages: Sequence[int] = (BATTERY_CELL_VOLTAGE_INVALID_MV,) * BATTERY_VOLTAGES_LEN,
    current_battery: int = -1,
    current_consumed: int = -1,
    energy_consumed: int = -1,
    battery_remaining: int = -1,
    time_remaining: int = 0,
    charge_state: int = MAV_BATTERY_CHARGE_STATE_UNDEFINED,
    voltages_ext: Sequence[int] = (0,) * BATTERY_VOLTAGES_EXT_LEN,
    mode: int = 0,
    fault_bitmask: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode BATTERY_STATUS (ID 147, 54-byte full MAVLink 2 common dialect layout)."""
    _check_int(current_consumed, "current_consumed", -0x80000000, 0x7FFFFFFF)
    _check_int(energy_consumed, "energy_consumed", -0x80000000, 0x7FFFFFFF)
    _check_int(temperature, "temperature", -0x8000, 0x7FFF)
    if not isinstance(voltages, Sequence) or isinstance(
        voltages, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError(f"voltages must be a sequence of {BATTERY_VOLTAGES_LEN} integers")
    if len(voltages) != BATTERY_VOLTAGES_LEN:
        raise FrameError(
            f"voltages must contain exactly {BATTERY_VOLTAGES_LEN} slots, got {len(voltages)}"
        )
    checked_voltages = tuple(
        _check_int(val, f"voltages[{idx}]", 0, 0xFFFF) for idx, val in enumerate(voltages)
    )
    _check_int(current_battery, "current_battery", -0x8000, 0x7FFF)
    _check_int(id, "id", 0, 255)
    _check_int(battery_function, "battery_function", 0, 255)
    _check_int(type, "type", 0, 255)
    _check_int(battery_remaining, "battery_remaining", -128, 127)
    _check_int(time_remaining, "time_remaining", -0x80000000, 0x7FFFFFFF)
    _check_int(charge_state, "charge_state", 0, 255)
    if not isinstance(voltages_ext, Sequence) or isinstance(
        voltages_ext, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError(f"voltages_ext must be a sequence of {BATTERY_VOLTAGES_EXT_LEN} integers")
    if len(voltages_ext) != BATTERY_VOLTAGES_EXT_LEN:
        raise FrameError(
            f"voltages_ext must contain exactly {BATTERY_VOLTAGES_EXT_LEN} slots, got {len(voltages_ext)}"
        )
    checked_voltages_ext = tuple(
        _check_int(val, f"voltages_ext[{idx}]", 0, 0xFFFF)
        for idx, val in enumerate(voltages_ext)
    )
    _check_int(mode, "mode", 0, 255)
    _check_int(fault_bitmask, "fault_bitmask", 0, 0xFFFFFFFF)
    return encode_message(
        MSG_BATTERY_STATUS,
        (
            current_consumed,
            energy_consumed,
            temperature,
            checked_voltages,
            current_battery,
            id,
            battery_function,
            type,
            battery_remaining,
            time_remaining,
            charge_state,
            checked_voltages_ext,
            mode,
            fault_bitmask,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_ekf_status_report(
    *,
    seq: int,
    flags: int = 0,
    velocity_variance: float = 0.0,
    pos_horiz_variance: float = 0.0,
    pos_vert_variance: float = 0.0,
    compass_variance: float = 0.0,
    terrain_alt_variance: float = 0.0,
    airspeed_variance: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode EKF_STATUS_REPORT (ID 193, 26-byte MAVLink 2 ardupilotmega dialect layout)."""
    _check_int(flags, "flags", 0, 0xFFFF)
    vel_v = _check_non_negative_float32(velocity_variance, "velocity_variance")
    pos_h_v = _check_non_negative_float32(pos_horiz_variance, "pos_horiz_variance")
    pos_v_v = _check_non_negative_float32(pos_vert_variance, "pos_vert_variance")
    comp_v = _check_non_negative_float32(compass_variance, "compass_variance")
    terr_v = _check_non_negative_float32(terrain_alt_variance, "terrain_alt_variance")
    air_v = _check_non_negative_float32(airspeed_variance, "airspeed_variance")
    return encode_message(
        MSG_EKF_STATUS_REPORT,
        (vel_v, pos_h_v, pos_v_v, comp_v, terr_v, flags, air_v),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_vibration(
    *,
    seq: int,
    time_usec: int = 0,
    vibration_x: float = 0.0,
    vibration_y: float = 0.0,
    vibration_z: float = 0.0,
    clipping_0: int = 0,
    clipping_1: int = 0,
    clipping_2: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode VIBRATION (ID 241, 32-byte MAVLink 2 common dialect layout)."""
    _check_int(time_usec, "time_usec", 0, 0xFFFFFFFFFFFFFFFF)
    vx = _check_non_negative_float32(vibration_x, "vibration_x")
    vy = _check_non_negative_float32(vibration_y, "vibration_y")
    vz = _check_non_negative_float32(vibration_z, "vibration_z")
    _check_int(clipping_0, "clipping_0", 0, 0xFFFFFFFF)
    _check_int(clipping_1, "clipping_1", 0, 0xFFFFFFFF)
    _check_int(clipping_2, "clipping_2", 0, 0xFFFFFFFF)
    return encode_message(
        MSG_VIBRATION,
        (time_usec, vx, vy, vz, clipping_0, clipping_1, clipping_2),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_param_request_read(
    *,
    seq: int,
    target_system: int = 1,
    target_component: int = 1,
    param_id: str | bytes | bytearray = "",
    param_index: int = -1,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode PARAM_REQUEST_READ (ID 20, 20-byte MAVLink 2 common dialect layout)."""
    _check_int(target_system, "target_system", 0, 255)
    _check_int(target_component, "target_component", 0, 255)
    _check_int(param_index, "param_index", -1, 0x7FFF)
    if param_index == -1:
        raw_id = _encode_param_id(param_id, allow_empty=False)
    else:
        raw_id = _encode_param_id(param_id, allow_empty=True)
        if raw_id:
            raise FrameError("param_id must be empty when param_index >= 0")
    return encode_message(
        MSG_PARAM_REQUEST_READ,
        (param_index, target_system, target_component, raw_id),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_param_value(
    *,
    seq: int,
    param_id: str | bytes | bytearray,
    param_value: float,
    param_type: int = MAV_PARAM_TYPE_REAL32,
    param_count: int = 1,
    param_index: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode PARAM_VALUE (ID 22, 25-byte MAVLink 2 common dialect layout).

    Follows ArduPilot's `AP_ParamT::cast_to_float` numeric float-cast convention
    (NOT PX4 C-union bit-packing).
    """
    raw_id = _encode_param_id(param_id, allow_empty=False)
    val_f = _check_finite_float32(param_value, "param_value")
    _check_int(param_type, "param_type", MAV_PARAM_TYPE_UINT8, MAV_PARAM_TYPE_REAL64)
    _check_int(param_count, "param_count", 0, 0xFFFF)
    _check_int(param_index, "param_index", 0, 0xFFFF)
    return encode_message(
        MSG_PARAM_VALUE,
        (val_f, param_count, param_index, raw_id, param_type),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_vfr_hud(
    *,
    seq: int,
    airspeed: float = 0.0,
    groundspeed: float = 0.0,
    heading: int = 0,
    throttle: int = 0,
    alt: float = 0.0,
    climb: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode VFR_HUD (ID 74, 20-byte MAVLink 2 common dialect layout)."""
    air_f = _check_non_negative_float32(airspeed, "airspeed")
    gnd_f = _check_non_negative_float32(groundspeed, "groundspeed")
    alt_f = _check_finite_float32(alt, "alt")
    climb_f = _check_finite_float32(climb, "climb")
    _check_int(heading, "heading", -0x8000, 0x7FFF)
    _check_int(throttle, "throttle", 0, 0xFFFF)
    return encode_message(
        MSG_VFR_HUD,
        (air_f, gnd_f, alt_f, climb_f, heading, throttle),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_power_status(
    *,
    seq: int,
    vcc: int = 0,
    vservo: int = 0,
    flags: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode POWER_STATUS (ID 125, 6-byte MAVLink 2 common dialect layout)."""
    _check_int(vcc, "vcc", 0, 0xFFFF)
    _check_int(vservo, "vservo", 0, 0xFFFF)
    _check_int(flags, "flags", 0, 0xFFFF)
    return encode_message(
        MSG_POWER_STATUS,
        (vcc, vservo, flags),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_system_time(
    *,
    seq: int,
    time_unix_usec: int = 0,
    time_boot_ms: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SYSTEM_TIME (ID 2, 12-byte MAVLink 2 common dialect layout)."""
    _check_int(time_unix_usec, "time_unix_usec", 0, 0xFFFFFFFFFFFFFFFF)
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    return encode_message(
        MSG_SYSTEM_TIME,
        (time_unix_usec, time_boot_ms),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_servo_output_raw(
    *,
    seq: int,
    time_usec: int = 0,
    port: int = 0,
    servos: Sequence[int] = (),
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SERVO_OUTPUT_RAW (ID 36, 37-byte full / 21-byte base MAVLink 2 common layout)."""
    _check_int(time_usec, "time_usec", 0, 0xFFFFFFFF)
    _check_int(port, "port", 0, 255)
    if not isinstance(servos, Sequence) or isinstance(
        servos, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError(f"servos must be a sequence of up to {SERVO_OUTPUT_CHANNELS} integers")
    if len(servos) > SERVO_OUTPUT_CHANNELS:
        raise FrameError(f"servos must contain at most {SERVO_OUTPUT_CHANNELS} values")
    values = [
        _check_int(val, f"servos[{idx}]", 0, 0xFFFF) for idx, val in enumerate(servos)
    ]
    values.extend([0] * (SERVO_OUTPUT_CHANNELS - len(values)))
    return encode_message(
        MSG_SERVO_OUTPUT_RAW,
        (time_usec, *values[:8], port, *values[8:]),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_nav_controller_output(
    *,
    seq: int,
    nav_roll: float = 0.0,
    nav_pitch: float = 0.0,
    nav_bearing: int = 0,
    target_bearing: int = 0,
    wp_dist: int = 0,
    alt_error: float = 0.0,
    aspd_error: float = 0.0,
    xtrack_error: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode NAV_CONTROLLER_OUTPUT (ID 62, 26-byte MAVLink 2 common dialect layout)."""
    roll_f = _check_finite_float32(nav_roll, "nav_roll")
    pitch_f = _check_finite_float32(nav_pitch, "nav_pitch")
    alt_f = _check_finite_float32(alt_error, "alt_error")
    aspd_f = _check_finite_float32(aspd_error, "aspd_error")
    xtrack_f = _check_finite_float32(xtrack_error, "xtrack_error")
    _check_int(nav_bearing, "nav_bearing", -0x8000, 0x7FFF)
    _check_int(target_bearing, "target_bearing", -0x8000, 0x7FFF)
    _check_int(wp_dist, "wp_dist", 0, 0xFFFF)
    return encode_message(
        MSG_NAV_CONTROLLER_OUTPUT,
        (roll_f, pitch_f, alt_f, aspd_f, xtrack_f, nav_bearing, target_bearing, wp_dist),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_autopilot_version(
    *,
    seq: int,
    capabilities: int = 0,
    flight_sw_version: int = 0,
    middleware_sw_version: int = 0,
    os_sw_version: int = 0,
    board_version: int = 0,
    flight_custom_version: bytes | bytearray = b"",
    middleware_custom_version: bytes | bytearray = b"",
    os_custom_version: bytes | bytearray = b"",
    vendor_id: int = 0,
    product_id: int = 0,
    uid: int = 0,
    uid2: bytes | bytearray = b"",
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode AUTOPILOT_VERSION (ID 148, 78-byte full / 60-byte base MAVLink 2 common layout)."""
    _check_int(capabilities, "capabilities", 0, 0xFFFFFFFFFFFFFFFF)
    _check_int(uid, "uid", 0, 0xFFFFFFFFFFFFFFFF)
    _check_int(flight_sw_version, "flight_sw_version", 0, 0xFFFFFFFF)
    _check_int(middleware_sw_version, "middleware_sw_version", 0, 0xFFFFFFFF)
    _check_int(os_sw_version, "os_sw_version", 0, 0xFFFFFFFF)
    _check_int(board_version, "board_version", 0, 0xFFFFFFFF)
    _check_int(vendor_id, "vendor_id", 0, 0xFFFF)
    _check_int(product_id, "product_id", 0, 0xFFFF)
    raw_fields: list[bytes] = []
    for name, val, limit in (
        ("flight_custom_version", flight_custom_version, AUTOPILOT_CUSTOM_VERSION_LEN),
        ("middleware_custom_version", middleware_custom_version, AUTOPILOT_CUSTOM_VERSION_LEN),
        ("os_custom_version", os_custom_version, AUTOPILOT_CUSTOM_VERSION_LEN),
        ("uid2", uid2, AUTOPILOT_UID2_LEN),
    ):
        if not isinstance(val, (bytes, bytearray)):
            raise FrameError(f"{name} must be bytes")
        bval = bytes(val)
        if len(bval) > limit:
            raise FrameError(f"{name} length {len(bval)} exceeds {limit}")
        raw_fields.append(bval)
    return encode_message(
        MSG_AUTOPILOT_VERSION,
        (
            capabilities,
            uid,
            flight_sw_version,
            middleware_sw_version,
            os_sw_version,
            board_version,
            vendor_id,
            product_id,
            raw_fields[0],
            raw_fields[1],
            raw_fields[2],
            raw_fields[3],
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_scaled_imu(
    *,
    seq: int,
    time_boot_ms: int = 0,
    xacc: int = 0,
    yacc: int = 0,
    zacc: int = 0,
    xgyro: int = 0,
    ygyro: int = 0,
    zgyro: int = 0,
    xmag: int = 0,
    ymag: int = 0,
    zmag: int = 0,
    temperature: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SCALED_IMU (ID 26, 24-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    for name, val in (
        ("xacc", xacc),
        ("yacc", yacc),
        ("zacc", zacc),
        ("xgyro", xgyro),
        ("ygyro", ygyro),
        ("zgyro", zgyro),
        ("xmag", xmag),
        ("ymag", ymag),
        ("zmag", zmag),
        ("temperature", temperature),
    ):
        _check_int(val, name, -0x8000, 0x7FFF)
    return encode_message(
        MSG_SCALED_IMU,
        (
            time_boot_ms,
            xacc,
            yacc,
            zacc,
            xgyro,
            ygyro,
            zgyro,
            xmag,
            ymag,
            zmag,
            temperature,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_scaled_pressure(
    *,
    seq: int,
    time_boot_ms: int = 0,
    press_abs: float = 0.0,
    press_diff: float = 0.0,
    temperature: int = 0,
    temperature_press_diff: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SCALED_PRESSURE (ID 29, 16-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    p_abs = _check_finite_float32(press_abs, "press_abs")
    p_diff = _check_finite_float32(press_diff, "press_diff")
    _check_int(temperature, "temperature", -0x8000, 0x7FFF)
    _check_int(temperature_press_diff, "temperature_press_diff", -0x8000, 0x7FFF)
    return encode_message(
        MSG_SCALED_PRESSURE,
        (time_boot_ms, p_abs, p_diff, temperature, temperature_press_diff),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_mission_current(
    *,
    seq: int,
    mission_seq: int = 0,
    total: int = 0,
    mission_state: int = 0,
    mission_mode: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode MISSION_CURRENT (ID 42, 6-byte full / 2-byte base MAVLink 2 common layout)."""
    _check_int(mission_seq, "mission_seq", 0, 0xFFFF)
    _check_int(total, "total", 0, 0xFFFF)
    _check_int(mission_state, "mission_state", 0, 255)
    _check_int(mission_mode, "mission_mode", 0, 255)
    return encode_message(
        MSG_MISSION_CURRENT,
        (mission_seq, total, mission_state, mission_mode),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_attitude_target(
    *,
    seq: int,
    time_boot_ms: int = 0,
    type_mask: int = 0,
    q: Sequence[float] = (1.0, 0.0, 0.0, 0.0),
    body_roll_rate: float = 0.0,
    body_pitch_rate: float = 0.0,
    body_yaw_rate: float = 0.0,
    thrust: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode ATTITUDE_TARGET (ID 83, 37-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    _check_int(type_mask, "type_mask", 0, 255)
    if not isinstance(q, Sequence) or isinstance(q, (str, bytes, bytearray, memoryview)):
        raise FrameError("q must be a sequence of 4 finite numbers")
    if len(q) != 4:
        raise FrameError(f"q must have length 4, got {len(q)}")
    checked_q = tuple(_check_finite_float32(val, f"q[{idx}]") for idx, val in enumerate(q))
    roll_r = _check_finite_float32(body_roll_rate, "body_roll_rate")
    pitch_r = _check_finite_float32(body_pitch_rate, "body_pitch_rate")
    yaw_r = _check_finite_float32(body_yaw_rate, "body_yaw_rate")
    thrust_f = _check_finite_float32(thrust, "thrust")
    return encode_message(
        MSG_ATTITUDE_TARGET,
        (time_boot_ms, checked_q, roll_r, pitch_r, yaw_r, thrust_f, type_mask),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_position_target_local_ned(
    *,
    seq: int,
    time_boot_ms: int = 0,
    coordinate_frame: int = MAV_FRAME_LOCAL_NED,
    type_mask: int = 0,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
    vx: float = 0.0,
    vy: float = 0.0,
    vz: float = 0.0,
    afx: float = 0.0,
    afy: float = 0.0,
    afz: float = 0.0,
    yaw: float = 0.0,
    yaw_rate: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode POSITION_TARGET_LOCAL_NED (ID 85, 51-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    _check_int(coordinate_frame, "coordinate_frame", 0, 255)
    _check_int(type_mask, "type_mask", 0, 0xFFFF)
    vals = (
        _check_finite_float32(x, "x"),
        _check_finite_float32(y, "y"),
        _check_finite_float32(z, "z"),
        _check_finite_float32(vx, "vx"),
        _check_finite_float32(vy, "vy"),
        _check_finite_float32(vz, "vz"),
        _check_finite_float32(afx, "afx"),
        _check_finite_float32(afy, "afy"),
        _check_finite_float32(afz, "afz"),
        _check_finite_float32(yaw, "yaw"),
        _check_finite_float32(yaw_rate, "yaw_rate"),
    )
    return encode_message(
        MSG_POSITION_TARGET_LOCAL_NED,
        (time_boot_ms, *vals, type_mask, coordinate_frame),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_ahrs(
    *,
    seq: int,
    omega_ix: float = 0.0,
    omega_iy: float = 0.0,
    omega_iz: float = 0.0,
    accel_weight: float = 0.0,
    renorm_val: float = 0.0,
    error_rp: float = 0.0,
    error_yaw: float = 0.0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode AHRS (ID 163, 28-byte MAVLink 2 ardupilotmega dialect layout; zero lat/lon)."""
    vals = (
        _check_finite_float32(omega_ix, "omega_ix"),
        _check_finite_float32(omega_iy, "omega_iy"),
        _check_finite_float32(omega_iz, "omega_iz"),
        _check_finite_float32(accel_weight, "accel_weight"),
        _check_finite_float32(renorm_val, "renorm_val"),
        _check_finite_float32(error_rp, "error_rp"),
        _check_finite_float32(error_yaw, "error_yaw"),
    )
    return encode_message(
        MSG_AHRS,
        vals,
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_attitude_quaternion(
    *,
    seq: int,
    time_boot_ms: int = 0,
    q1: float = 1.0,
    q2: float = 0.0,
    q3: float = 0.0,
    q4: float = 0.0,
    rollspeed: float = 0.0,
    pitchspeed: float = 0.0,
    yawspeed: float = 0.0,
    repr_offset_q: Sequence[float] = (0.0, 0.0, 0.0, 0.0),
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode ATTITUDE_QUATERNION (ID 31, 48-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    q1_f = _check_finite_float32(q1, "q1")
    q2_f = _check_finite_float32(q2, "q2")
    q3_f = _check_finite_float32(q3, "q3")
    q4_f = _check_finite_float32(q4, "q4")
    q_norm = math.hypot(q1_f, q2_f, q3_f, q4_f)
    if not math.isfinite(q_norm) or q_norm < 1e-6:
        raise FrameError("attitude quaternion norm must be finite and non-zero")
    rs = _check_finite_float32(rollspeed, "rollspeed")
    ps = _check_finite_float32(pitchspeed, "pitchspeed")
    ys = _check_finite_float32(yawspeed, "yawspeed")
    if not isinstance(repr_offset_q, Sequence) or isinstance(
        repr_offset_q, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError("repr_offset_q must be a sequence of 4 finite numbers")
    if len(repr_offset_q) != 4:
        raise FrameError(f"repr_offset_q must have length 4, got {len(repr_offset_q)}")
    checked_repr = tuple(
        _check_finite_float32(val, f"repr_offset_q[{idx}]")
        for idx, val in enumerate(repr_offset_q)
    )
    return encode_message(
        MSG_ATTITUDE_QUATERNION,
        (time_boot_ms, q1_f, q2_f, q3_f, q4_f, rs, ps, ys, checked_repr),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_scaled_imu2(
    *,
    seq: int,
    time_boot_ms: int = 0,
    xacc: int = 0,
    yacc: int = 0,
    zacc: int = 0,
    xgyro: int = 0,
    ygyro: int = 0,
    zgyro: int = 0,
    xmag: int = 0,
    ymag: int = 0,
    zmag: int = 0,
    temperature: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SCALED_IMU2 (ID 116, 24-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    for name, val in (
        ("xacc", xacc),
        ("yacc", yacc),
        ("zacc", zacc),
        ("xgyro", xgyro),
        ("ygyro", ygyro),
        ("zgyro", zgyro),
        ("xmag", xmag),
        ("ymag", ymag),
        ("zmag", zmag),
        ("temperature", temperature),
    ):
        _check_int(val, name, -0x8000, 0x7FFF)
    return encode_message(
        MSG_SCALED_IMU2,
        (
            time_boot_ms,
            xacc,
            yacc,
            zacc,
            xgyro,
            ygyro,
            zgyro,
            xmag,
            ymag,
            zmag,
            temperature,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def encode_scaled_pressure2(
    *,
    seq: int,
    time_boot_ms: int = 0,
    press_abs: float = 0.0,
    press_diff: float = 0.0,
    temperature: int = 0,
    temperature_press_diff: int = 0,
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode SCALED_PRESSURE2 (ID 137, 16-byte MAVLink 2 common dialect layout)."""
    _check_int(time_boot_ms, "time_boot_ms", 0, 0xFFFFFFFF)
    p_abs = _check_finite_float32(press_abs, "press_abs")
    p_diff = _check_finite_float32(press_diff, "press_diff")
    _check_int(temperature, "temperature", -0x8000, 0x7FFF)
    _check_int(temperature_press_diff, "temperature_press_diff", -0x8000, 0x7FFF)
    return encode_message(
        MSG_SCALED_PRESSURE2,
        (time_boot_ms, p_abs, p_diff, temperature, temperature_press_diff),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )


def _check_esc_int_array(
    values: Sequence[int], name: str, minimum: int, maximum: int
) -> tuple[int, int, int, int]:
    if not isinstance(values, Sequence) or isinstance(
        values, (str, bytes, bytearray, memoryview)
    ):
        raise FrameError(f"{name} must be a sequence of {ESC_TELEMETRY_CHANNELS} integers")
    if len(values) != ESC_TELEMETRY_CHANNELS:
        raise FrameError(
            f"{name} must contain exactly {ESC_TELEMETRY_CHANNELS} slots, got {len(values)}"
        )
    checked = tuple(_check_int(v, f"{name}[{idx}]", minimum, maximum) for idx, v in enumerate(values))
    return (checked[0], checked[1], checked[2], checked[3])


def encode_esc_telemetry_1_to_4(
    *,
    seq: int,
    temperature: Sequence[int] = (0, 0, 0, 0),
    voltage: Sequence[int] = (0, 0, 0, 0),
    current: Sequence[int] = (0, 0, 0, 0),
    totalcurrent: Sequence[int] = (0, 0, 0, 0),
    rpm: Sequence[int] = (0, 0, 0, 0),
    count: Sequence[int] = (0, 0, 0, 0),
    sysid: int = 1,
    compid: int = 1,
    signing: MavlinkSigning | None = None,
) -> bytes:
    """Encode ESC_TELEMETRY_1_TO_4 (ID 11030, 44-byte MAVLink 2 ardupilotmega dialect layout).

    Wire units match MAVLink `ardupilotmega`: `temperature` in degC (`uint8[4]`),
    `voltage` in cV (`V * 100`, `uint16[4]`), `current` in cA (`A * 100`, `uint16[4]`),
    `totalcurrent` in mAh (`uint16[4]`), `rpm` in RPM (`uint16[4]`), and `count` (`uint16[4]`).
    """
    checked_voltage = _check_esc_int_array(voltage, "voltage", 0, 0xFFFF)
    checked_current = _check_esc_int_array(current, "current", 0, 0xFFFF)
    checked_totalcurrent = _check_esc_int_array(totalcurrent, "totalcurrent", 0, 0xFFFF)
    checked_rpm = _check_esc_int_array(rpm, "rpm", 0, 0xFFFF)
    checked_count = _check_esc_int_array(count, "count", 0, 0xFFFF)
    checked_temp = _check_esc_int_array(temperature, "temperature", 0, 255)
    return encode_message(
        MSG_ESC_TELEMETRY_1_TO_4,
        (
            checked_voltage,
            checked_current,
            checked_totalcurrent,
            checked_rpm,
            checked_count,
            checked_temp,
        ),
        seq=seq,
        sysid=sysid,
        compid=compid,
        signing=signing,
    )

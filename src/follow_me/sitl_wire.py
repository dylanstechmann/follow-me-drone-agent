"""Pure-stdlib MAVLink 2 wire framing, CRC, packet signing, and message codecs.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Leaf module for `follow_me.sitl_bridge`: imports only Python stdlib with zero
`follow_me.*` or `sys` dependencies.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import struct
import threading
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

__all__ = (
    "AUTOPILOT_CUSTOM_VERSION_LEN",
    "AUTOPILOT_UID2_LEN",
    "BATTERY_CELL_VOLTAGE_INVALID_MV",
    "BATTERY_CELL_VOLTAGE_OVERFLOW_MV",
    "BATTERY_TEMP_INVALID_CDEG",
    "BATTERY_VOLTAGES_EXT_LEN",
    "BATTERY_VOLTAGES_LEN",
    "CHECKSUM_LEN",
    "COMMAND_LONG_EXACT_INT_MAX",
    "CORE_SENSOR_HEALTH_MASK",
    "CRC_EXTRA",
    "EKF_ATTITUDE",
    "EKF_CONST_POS_MODE",
    "EKF_GPS_GLITCHING",
    "EKF_POS_HORIZ_ABS",
    "EKF_POS_HORIZ_REL",
    "EKF_POS_VERT_ABS",
    "EKF_POS_VERT_AGL",
    "EKF_PRED_POS_HORIZ_ABS",
    "EKF_PRED_POS_HORIZ_REL",
    "EKF_UNINITIALIZED",
    "EKF_VELOCITY_HORIZ",
    "EKF_VELOCITY_VERT",
    "ESC_TELEMETRY_CHANNELS",
    "FIRMWARE_VERSION_TYPE_ALPHA",
    "FIRMWARE_VERSION_TYPE_BETA",
    "FIRMWARE_VERSION_TYPE_DEV",
    "FIRMWARE_VERSION_TYPE_OFFICIAL",
    "FIRMWARE_VERSION_TYPE_RC",
    "FLIGHT_READY",
    "FrameError",
    "GPS_FIX_TYPE_2D",
    "GPS_FIX_TYPE_3D",
    "GPS_FIX_TYPE_NO_FIX",
    "GPS_FIX_TYPE_NO_GPS",
    "HEADER_LEN",
    "MAVLINK_IFLAG_SIGNED",
    "MAVLINK_V1_HEADER_LEN",
    "MAVLINK_V1_STX",
    "MAVLINK_V2_STX",
    "MAV_AUTOPILOT_GENERIC",
    "MAV_AUTOPILOT_INVALID",
    "MAV_BATTERY_CHARGE_STATE_CHARGING",
    "MAV_BATTERY_CHARGE_STATE_CRITICAL",
    "MAV_BATTERY_CHARGE_STATE_EMERGENCY",
    "MAV_BATTERY_CHARGE_STATE_FAILED",
    "MAV_BATTERY_CHARGE_STATE_LOW",
    "MAV_BATTERY_CHARGE_STATE_OK",
    "MAV_BATTERY_CHARGE_STATE_UNDEFINED",
    "MAV_BATTERY_CHARGE_STATE_UNHEALTHY",
    "MAV_CMD_DO_SET_MODE",
    "MAV_CMD_NAV_LAND",
    "MAV_CMD_NAV_RETURN_TO_LAUNCH",
    "MAV_CMD_REQUEST_MESSAGE",
    "MAV_CMD_SET_MESSAGE_INTERVAL",
    "MAV_DISTANCE_SENSOR_LASER",
    "MAV_DISTANCE_SENSOR_UNKNOWN",
    "MAV_FRAME_BODY_FRD",
    "MAV_FRAME_BODY_NED",
    "MAV_FRAME_GLOBAL",
    "MAV_FRAME_LOCAL_NED",
    "MAV_LANDED_STATE_IN_AIR",
    "MAV_LANDED_STATE_LANDING",
    "MAV_LANDED_STATE_ON_GROUND",
    "MAV_LANDED_STATE_TAKEOFF",
    "MAV_LANDED_STATE_UNDEFINED",
    "MAV_MODE_FLAG_CUSTOM_MODE_ENABLED",
    "MAV_MODE_FLAG_GUIDED_ENABLED",
    "MAV_MODE_FLAG_SAFETY_ARMED",
    "MAV_PARAM_TYPE_INT16",
    "MAV_PARAM_TYPE_INT32",
    "MAV_PARAM_TYPE_INT64",
    "MAV_PARAM_TYPE_INT8",
    "MAV_PARAM_TYPE_REAL32",
    "MAV_PARAM_TYPE_REAL64",
    "MAV_PARAM_TYPE_UINT16",
    "MAV_PARAM_TYPE_UINT32",
    "MAV_PARAM_TYPE_UINT64",
    "MAV_PARAM_TYPE_UINT8",
    "MAV_POWER_STATUS_BRICK_VALID",
    "MAV_POWER_STATUS_CHANGED",
    "MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT",
    "MAV_POWER_STATUS_PERIPH_OVERCURRENT",
    "MAV_POWER_STATUS_SERVO_VALID",
    "MAV_POWER_STATUS_USB_CONNECTED",
    "MAV_PROTOCOL_CAPABILITY_COMMAND_INT",
    "MAV_PROTOCOL_CAPABILITY_MAVLINK2",
    "MAV_PROTOCOL_CAPABILITY_MISSION_FENCE",
    "MAV_PROTOCOL_CAPABILITY_MISSION_INT",
    "MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED",
    "MAV_RESULT_ACCEPTED",
    "MAV_RESULT_CANCELLED",
    "MAV_RESULT_COMMAND_INT_ONLY",
    "MAV_RESULT_COMMAND_LONG_ONLY",
    "MAV_RESULT_COMMAND_UNSUPPORTED_MAV_FRAME",
    "MAV_RESULT_DENIED",
    "MAV_RESULT_FAILED",
    "MAV_RESULT_IN_PROGRESS",
    "MAV_RESULT_TEMPORARILY_REJECTED",
    "MAV_RESULT_UNSUPPORTED",
    "MAV_SENSOR_ROTATION_NONE",
    "MAV_SENSOR_ROTATION_PITCH_270",
    "MAV_STATE_ACTIVE",
    "MAV_SYS_STATUS_SENSOR_3D_ACCEL",
    "MAV_SYS_STATUS_SENSOR_3D_GYRO",
    "MAV_SYS_STATUS_SENSOR_3D_MAG",
    "MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE",
    "MAV_SYS_STATUS_SENSOR_AHRS",
    "MAV_SYS_STATUS_SENSOR_GPS",
    "MAV_SYS_STATUS_SENSOR_PROXIMITY",
    "MAV_SYS_STATUS_SENSOR_RC_RECEIVER",
    "MAV_TYPE_GCS",
    "MAV_TYPE_QUADROTOR",
    "MAX_FRAME_LEN",
    "MAX_PAYLOAD_LEN",
    "MESSAGE_LENGTHS",
    "MESSAGE_NAMES",
    "MSG_AHRS",
    "MSG_ALTITUDE",
    "MSG_ATTITUDE",
    "MSG_ATTITUDE_QUATERNION",
    "MSG_ATTITUDE_TARGET",
    "MSG_AUTOPILOT_VERSION",
    "MSG_BATTERY_STATUS",
    "MSG_COMMAND_ACK",
    "MSG_COMMAND_LONG",
    "MSG_DISTANCE_SENSOR",
    "MSG_EKF_STATUS_REPORT",
    "MSG_ESC_TELEMETRY_1_TO_4",
    "MSG_EXTENDED_SYS_STATE",
    "MSG_FENCE_STATUS",
    "MSG_GLOBAL_POSITION_INT",
    "MSG_GPS_RAW_INT",
    "MSG_HEARTBEAT",
    "MSG_HOME_POSITION",
    "MSG_LOCAL_POSITION_NED",
    "MSG_MISSION_CURRENT",
    "MSG_NAV_CONTROLLER_OUTPUT",
    "MSG_OBSTACLE_DISTANCE",
    "MSG_PARAM_REQUEST_READ",
    "MSG_PARAM_VALUE",
    "MSG_POSITION_TARGET_LOCAL_NED",
    "MSG_POWER_STATUS",
    "MSG_RC_CHANNELS",
    "MSG_SCALED_IMU",
    "MSG_SCALED_IMU2",
    "MSG_SCALED_PRESSURE",
    "MSG_SCALED_PRESSURE2",
    "MSG_SERVO_OUTPUT_RAW",
    "MSG_SETUP_SIGNING",
    "MSG_SET_POSITION_TARGET_LOCAL_NED",
    "MSG_STATUSTEXT",
    "MSG_SYSTEM_TIME",
    "MSG_SYS_STATUS",
    "MSG_VFR_HUD",
    "MSG_VIBRATION",
    "MavlinkError",
    "MavlinkFrame",
    "MavlinkSigning",
    "OBSTACLE_DISTANCE_BINS",
    "OBSTACLE_DISTANCE_UNKNOWN_CM",
    "PARAM_ID_MAX_LEN",
    "RC_INVALID_RAW",
    "SAFE_COMMAND_LONG_IDS",
    "SERVO_OUTPUT_CHANNELS",
    "SIGNATURE_EPOCH_OFFSET_S",
    "SIGNATURE_LEN",
    "SIGNATURE_NEW_STREAM_WINDOW_10US",
    "SIGNATURE_SECRET_KEY_LEN",
    "SIGNATURE_TIMESTAMP_MAX",
    "STATUSTEXT_MAX_LEN",
    "STRIP_SAFE_MSGIDS",
    "SYNTHETIC_PRE_SITL",
    "SYS_STATUS_VOLTAGE_INVALID_MV",
    "SignatureError",
    "TYPE_MASK_VELOCITY_YAW_RATE",
    "UINT16_UNKNOWN",
    "UnknownMessageError",
    "WirePacket",
    "decode_frame",
    "encode_ahrs",
    "encode_altitude",
    "encode_attitude",
    "encode_attitude_quaternion",
    "encode_attitude_target",
    "encode_autopilot_version",
    "encode_battery_status",
    "encode_command_ack",
    "encode_command_long",
    "encode_distance_sensor",
    "encode_ekf_status_report",
    "encode_esc_telemetry_1_to_4",
    "encode_extended_sys_state",
    "encode_fence_status",
    "encode_global_position_int",
    "encode_gps_raw_int",
    "encode_heartbeat",
    "encode_home_position",
    "encode_local_position_ned",
    "encode_message",
    "encode_mission_current",
    "encode_nav_controller_output",
    "encode_obstacle_distance",
    "encode_param_request_read",
    "encode_param_value",
    "encode_position_target_local_ned",
    "encode_power_status",
    "encode_rc_channels",
    "encode_scaled_imu",
    "encode_scaled_imu2",
    "encode_scaled_pressure",
    "encode_scaled_pressure2",
    "encode_servo_output_raw",
    "encode_setup_signing",
    "encode_statustext",
    "encode_sys_status",
    "encode_system_time",
    "encode_vfr_hud",
    "encode_vibration",
    "is_safe_command_long_payload",
    "iter_wire_packets",
    "mavlink_crc",
    "signing_timestamp_now",
)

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


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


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
    If malformed bytes are encountered, scans the malformed tail for embedded MAVLink 1/2
    global-position headers so garbage-prefixed global-position packets cannot slip through.
    """
    offset = 0
    for pkt in iter_wire_packets(data):
        if pkt.msgid in _GLOBAL_POSITION_MSGIDS:
            return True
        if pkt.malformed:
            raw = bytes(data)
            n = len(raw)
            for pos in range(offset, n):
                stx = raw[pos]
                if stx == MAVLINK_V2_STX and pos + HEADER_LEN <= n:
                    if int.from_bytes(raw[pos + 7 : pos + 10], "little") in _GLOBAL_POSITION_MSGIDS:
                        return True
                elif stx == MAVLINK_V1_STX and pos + MAVLINK_V1_HEADER_LEN <= n:
                    if raw[pos + 5] in _GLOBAL_POSITION_MSGIDS:
                        return True
            return False
        if pkt.version == 2:
            offset += HEADER_LEN + pkt.payload_len + CHECKSUM_LEN + (
                SIGNATURE_LEN if pkt.signed else 0
            )
        elif pkt.version == 1:
            offset += MAVLINK_V1_HEADER_LEN + pkt.payload_len + CHECKSUM_LEN
    return False


STRIP_SAFE_MSGIDS: Final[frozenset[int]] = frozenset(
    {
        MSG_HEARTBEAT,
        MSG_SYS_STATUS,
        MSG_PARAM_REQUEST_READ,
        MSG_PARAM_VALUE,
        MSG_SCALED_IMU,
        MSG_SCALED_IMU2,
        MSG_SCALED_PRESSURE,
        MSG_SCALED_PRESSURE2,
        MSG_ATTITUDE,
        MSG_ATTITUDE_QUATERNION,
        MSG_LOCAL_POSITION_NED,
        MSG_SERVO_OUTPUT_RAW,
        MSG_MISSION_CURRENT,
        MSG_NAV_CONTROLLER_OUTPUT,
        MSG_RC_CHANNELS,
        MSG_VFR_HUD,
        MSG_COMMAND_ACK,
        MSG_ATTITUDE_TARGET,
        MSG_SET_POSITION_TARGET_LOCAL_NED,
        MSG_POSITION_TARGET_LOCAL_NED,
        MSG_POWER_STATUS,
        MSG_DISTANCE_SENSOR,
        MSG_ALTITUDE,
        MSG_BATTERY_STATUS,
        MSG_FENCE_STATUS,
        MSG_AHRS,
        MSG_EKF_STATUS_REPORT,
        MSG_VIBRATION,
        MSG_EXTENDED_SYS_STATE,
        MSG_STATUSTEXT,
        MSG_OBSTACLE_DISTANCE,
        MSG_ESC_TELEMETRY_1_TO_4,
    }
)
SAFE_COMMAND_LONG_IDS: Final[frozenset[int]] = frozenset(
    {
        MAV_CMD_NAV_RETURN_TO_LAUNCH,
        MAV_CMD_NAV_LAND,
        MAV_CMD_DO_SET_MODE,
        MAV_CMD_SET_MESSAGE_INTERVAL,
        MAV_CMD_REQUEST_MESSAGE,
    }
)


def is_safe_command_long_payload(payload: bytes) -> bool:
    """Return True only for audited non-geo COMMAND_LONG commands with zeroed param5/param6."""
    max_len = MESSAGE_LENGTHS[MSG_COMMAND_LONG]
    if len(payload) > max_len:
        return False
    padded = payload + b"\x00" * (max_len - len(payload))
    _p1, _p2, _p3, _p4, p5, p6, _p7, command = struct.unpack_from("<7fH", padded, 0)
    if command not in SAFE_COMMAND_LONG_IDS:
        return False
    return math.isfinite(p5) and math.isfinite(p6) and p5 == 0.0 and p6 == 0.0


# Backward-compatible private aliases for existing callers/tests.
_STRIP_SAFE_MSGIDS: Final[frozenset[int]] = STRIP_SAFE_MSGIDS
_SAFE_COMMAND_LONG_IDS: Final[frozenset[int]] = SAFE_COMMAND_LONG_IDS
_is_safe_command_long_payload = is_safe_command_long_payload


def _datagram_is_strip_safe(data: bytes) -> bool:
    """Fail-closed wire allowlist check matching `blackbox_core.filter_capture_frames_for_strip()`."""
    packets = 0
    for pkt in iter_wire_packets(data):
        if pkt.malformed:
            return False
        packets += 1
        if pkt.msgid == MSG_COMMAND_LONG:
            if not is_safe_command_long_payload(pkt.payload):
                return False
        elif pkt.msgid in STRIP_SAFE_MSGIDS:
            assert pkt.msgid is not None
            if pkt.payload_len > MESSAGE_LENGTHS[pkt.msgid]:
                return False
        else:
            return False
    return packets > 0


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

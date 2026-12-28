"""MAVLink 2 byte layer and adapter facade for the synthetic SITL path.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
The bridge has run against two pinned ArduPilot Copter SITL builds through an opt-in
harness, but every run is synthetic, no hardware or real autopilot was attached, and
nothing has flown. The implementation is split into an acyclic 4-module pure-stdlib
stack (`sitl_wire` -> `sitl_telemetry` & `sitl_transports` -> `sitl_bridge`):

- `follow_me.sitl_wire` (leaf): CRC-16/MCRF4XX, strict encoding and decoding for
  thirty-nine messages (thirty-six `common`-dialect messages plus three
  `ardupilotmega`-dialect messages, `AHRS` 163, `EKF_STATUS_REPORT` 193, and
  `ESC_TELEMETRY_1_TO_4` 11030, added because ArduCopter 4.5.7 and 4.6.3 emit IDs
  163, 193, and 11030 and do not emit PX4-only `ESTIMATOR_STATUS` 230), and opt-in
  MAVLink 2 SHA-256-48 packet signing.
- `follow_me.sitl_telemetry`: immutable telemetry dataclasses and quaternion/IMU/baro
  math helpers.
- `follow_me.sitl_transports`: loopback-only `UdpTransport`, deterministic test/SITL
  transport wrappers (`AltitudeRefreshTransport`, `LinkImpairmentTransport`,
  `RecordingTransport`, `ReplayTransport`), and strict black-box JSON wire
  capture/replay helpers.
- `follow_me.sitl_bridge` (this facade): `MavlinkAdapter` implementing
  `safety_supervisor.AutopilotAdapter`, adapter defaults/`StaleStateError`, and the
  285-symbol `__all__` re-export surface. `_SitlBridgeFacadeModule` propagates
  attribute reads, writes, and deletes bidirectionally to each symbol's owning module
  via `_OWNER_MODULES` (including `json` on `sitl_transports` and the 3 retained
  private test seams `_MESSAGES`, `_datagram_has_global_position`, and
  `_normalize_heading_deg`).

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

from __future__ import annotations

import json  # Forwarded to `_sitl_transports` via `_OWNER_MODULES` for bidirectional patching.
import math
import sys
import threading
import time
import types
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from follow_me.companion import DronePose
from follow_me.controller import Command
from follow_me.motion import Pose

import follow_me.sitl_telemetry as _sitl_telemetry
import follow_me.sitl_transports as _sitl_transports
import follow_me.sitl_wire as _sitl_wire
from follow_me.sitl_wire import (
    AUTOPILOT_CUSTOM_VERSION_LEN,
    AUTOPILOT_UID2_LEN,
    BATTERY_CELL_VOLTAGE_INVALID_MV,
    BATTERY_CELL_VOLTAGE_OVERFLOW_MV,
    BATTERY_TEMP_INVALID_CDEG,
    BATTERY_VOLTAGES_EXT_LEN,
    BATTERY_VOLTAGES_LEN,
    CHECKSUM_LEN,
    COMMAND_LONG_EXACT_INT_MAX,
    CORE_SENSOR_HEALTH_MASK,
    CRC_EXTRA,
    EKF_ATTITUDE,
    EKF_CONST_POS_MODE,
    EKF_GPS_GLITCHING,
    EKF_POS_HORIZ_ABS,
    EKF_POS_HORIZ_REL,
    EKF_POS_VERT_ABS,
    EKF_POS_VERT_AGL,
    EKF_PRED_POS_HORIZ_ABS,
    EKF_PRED_POS_HORIZ_REL,
    EKF_UNINITIALIZED,
    EKF_VELOCITY_HORIZ,
    EKF_VELOCITY_VERT,
    ESC_TELEMETRY_CHANNELS,
    FIRMWARE_VERSION_TYPE_ALPHA,
    FIRMWARE_VERSION_TYPE_BETA,
    FIRMWARE_VERSION_TYPE_DEV,
    FIRMWARE_VERSION_TYPE_OFFICIAL,
    FIRMWARE_VERSION_TYPE_RC,
    FLIGHT_READY,
    FrameError,
    GPS_FIX_TYPE_2D,
    GPS_FIX_TYPE_3D,
    GPS_FIX_TYPE_NO_FIX,
    GPS_FIX_TYPE_NO_GPS,
    HEADER_LEN,
    MAVLINK_IFLAG_SIGNED,
    MAVLINK_V1_HEADER_LEN,
    MAVLINK_V1_STX,
    MAVLINK_V2_STX,
    MAV_AUTOPILOT_GENERIC,
    MAV_AUTOPILOT_INVALID,
    MAV_BATTERY_CHARGE_STATE_CHARGING,
    MAV_BATTERY_CHARGE_STATE_CRITICAL,
    MAV_BATTERY_CHARGE_STATE_EMERGENCY,
    MAV_BATTERY_CHARGE_STATE_FAILED,
    MAV_BATTERY_CHARGE_STATE_LOW,
    MAV_BATTERY_CHARGE_STATE_OK,
    MAV_BATTERY_CHARGE_STATE_UNDEFINED,
    MAV_BATTERY_CHARGE_STATE_UNHEALTHY,
    MAV_CMD_DO_SET_MODE,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_REQUEST_MESSAGE,
    MAV_CMD_SET_MESSAGE_INTERVAL,
    MAV_DISTANCE_SENSOR_LASER,
    MAV_DISTANCE_SENSOR_UNKNOWN,
    MAV_FRAME_BODY_FRD,
    MAV_FRAME_BODY_NED,
    MAV_FRAME_GLOBAL,
    MAV_FRAME_LOCAL_NED,
    MAV_LANDED_STATE_IN_AIR,
    MAV_LANDED_STATE_LANDING,
    MAV_LANDED_STATE_ON_GROUND,
    MAV_LANDED_STATE_TAKEOFF,
    MAV_LANDED_STATE_UNDEFINED,
    MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
    MAV_MODE_FLAG_GUIDED_ENABLED,
    MAV_MODE_FLAG_SAFETY_ARMED,
    MAV_PARAM_TYPE_INT16,
    MAV_PARAM_TYPE_INT32,
    MAV_PARAM_TYPE_INT64,
    MAV_PARAM_TYPE_INT8,
    MAV_PARAM_TYPE_REAL32,
    MAV_PARAM_TYPE_REAL64,
    MAV_PARAM_TYPE_UINT16,
    MAV_PARAM_TYPE_UINT32,
    MAV_PARAM_TYPE_UINT64,
    MAV_PARAM_TYPE_UINT8,
    MAV_POWER_STATUS_BRICK_VALID,
    MAV_POWER_STATUS_CHANGED,
    MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT,
    MAV_POWER_STATUS_PERIPH_OVERCURRENT,
    MAV_POWER_STATUS_SERVO_VALID,
    MAV_POWER_STATUS_USB_CONNECTED,
    MAV_PROTOCOL_CAPABILITY_COMMAND_INT,
    MAV_PROTOCOL_CAPABILITY_MAVLINK2,
    MAV_PROTOCOL_CAPABILITY_MISSION_FENCE,
    MAV_PROTOCOL_CAPABILITY_MISSION_INT,
    MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED,
    MAV_RESULT_ACCEPTED,
    MAV_RESULT_CANCELLED,
    MAV_RESULT_COMMAND_INT_ONLY,
    MAV_RESULT_COMMAND_LONG_ONLY,
    MAV_RESULT_COMMAND_UNSUPPORTED_MAV_FRAME,
    MAV_RESULT_DENIED,
    MAV_RESULT_FAILED,
    MAV_RESULT_IN_PROGRESS,
    MAV_RESULT_TEMPORARILY_REJECTED,
    MAV_RESULT_UNSUPPORTED,
    MAV_SENSOR_ROTATION_NONE,
    MAV_SENSOR_ROTATION_PITCH_270,
    MAV_STATE_ACTIVE,
    MAV_SYS_STATUS_SENSOR_3D_ACCEL,
    MAV_SYS_STATUS_SENSOR_3D_GYRO,
    MAV_SYS_STATUS_SENSOR_3D_MAG,
    MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE,
    MAV_SYS_STATUS_SENSOR_AHRS,
    MAV_SYS_STATUS_SENSOR_GPS,
    MAV_SYS_STATUS_SENSOR_PROXIMITY,
    MAV_SYS_STATUS_SENSOR_RC_RECEIVER,
    MAV_TYPE_GCS,
    MAV_TYPE_QUADROTOR,
    MAX_FRAME_LEN,
    MAX_PAYLOAD_LEN,
    MESSAGE_LENGTHS,
    MESSAGE_NAMES,
    MSG_AHRS,
    MSG_ALTITUDE,
    MSG_ATTITUDE,
    MSG_ATTITUDE_QUATERNION,
    MSG_ATTITUDE_TARGET,
    MSG_AUTOPILOT_VERSION,
    MSG_BATTERY_STATUS,
    MSG_COMMAND_ACK,
    MSG_COMMAND_LONG,
    MSG_DISTANCE_SENSOR,
    MSG_EKF_STATUS_REPORT,
    MSG_ESC_TELEMETRY_1_TO_4,
    MSG_EXTENDED_SYS_STATE,
    MSG_FENCE_STATUS,
    MSG_GLOBAL_POSITION_INT,
    MSG_GPS_RAW_INT,
    MSG_HEARTBEAT,
    MSG_HOME_POSITION,
    MSG_LOCAL_POSITION_NED,
    MSG_MISSION_CURRENT,
    MSG_NAV_CONTROLLER_OUTPUT,
    MSG_OBSTACLE_DISTANCE,
    MSG_PARAM_REQUEST_READ,
    MSG_PARAM_VALUE,
    MSG_POSITION_TARGET_LOCAL_NED,
    MSG_POWER_STATUS,
    MSG_RC_CHANNELS,
    MSG_SCALED_IMU,
    MSG_SCALED_IMU2,
    MSG_SCALED_PRESSURE,
    MSG_SCALED_PRESSURE2,
    MSG_SERVO_OUTPUT_RAW,
    MSG_SETUP_SIGNING,
    MSG_SET_POSITION_TARGET_LOCAL_NED,
    MSG_STATUSTEXT,
    MSG_SYSTEM_TIME,
    MSG_SYS_STATUS,
    MSG_VFR_HUD,
    MSG_VIBRATION,
    MavlinkError,
    MavlinkFrame,
    MavlinkSigning,
    OBSTACLE_DISTANCE_BINS,
    OBSTACLE_DISTANCE_UNKNOWN_CM,
    PARAM_ID_MAX_LEN,
    RC_INVALID_RAW,
    SAFE_COMMAND_LONG_IDS,
    SERVO_OUTPUT_CHANNELS,
    SIGNATURE_EPOCH_OFFSET_S,
    SIGNATURE_LEN,
    SIGNATURE_NEW_STREAM_WINDOW_10US,
    SIGNATURE_SECRET_KEY_LEN,
    SIGNATURE_TIMESTAMP_MAX,
    STATUSTEXT_MAX_LEN,
    STRIP_SAFE_MSGIDS,
    SYNTHETIC_PRE_SITL,
    SYS_STATUS_VOLTAGE_INVALID_MV,
    SignatureError,
    TYPE_MASK_VELOCITY_YAW_RATE,
    UINT16_UNKNOWN,
    UnknownMessageError,
    WirePacket,
    _MESSAGES,
    _datagram_has_global_position,
    decode_frame,
    encode_ahrs,
    encode_altitude,
    encode_attitude,
    encode_attitude_quaternion,
    encode_attitude_target,
    encode_autopilot_version,
    encode_battery_status,
    encode_command_ack,
    encode_command_long,
    encode_distance_sensor,
    encode_ekf_status_report,
    encode_esc_telemetry_1_to_4,
    encode_extended_sys_state,
    encode_fence_status,
    encode_global_position_int,
    encode_gps_raw_int,
    encode_heartbeat,
    encode_home_position,
    encode_local_position_ned,
    encode_message,
    encode_mission_current,
    encode_nav_controller_output,
    encode_obstacle_distance,
    encode_param_request_read,
    encode_param_value,
    encode_position_target_local_ned,
    encode_power_status,
    encode_rc_channels,
    encode_scaled_imu,
    encode_scaled_imu2,
    encode_scaled_pressure,
    encode_scaled_pressure2,
    encode_servo_output_raw,
    encode_setup_signing,
    encode_statustext,
    encode_sys_status,
    encode_system_time,
    encode_vfr_hud,
    encode_vibration,
    is_safe_command_long_payload,
    iter_wire_packets,
    mavlink_crc,
    signing_timestamp_now,
)

from follow_me.sitl_telemetry import (
    AhrsStatus,
    AltitudeSnapshot,
    AttitudeQuaternion,
    AttitudeState,
    AttitudeTarget,
    AutopilotState,
    AutopilotVersion,
    BatteryStatus,
    CommandAck,
    DistanceSensor,
    EkfStatusReport,
    EscTelemetry1To4,
    ExtendedSysState,
    FenceStatus,
    GlobalPosition,
    GpsRaw,
    HomePosition,
    MissionCurrent,
    NavControllerOutput,
    ParamValue,
    PendingCommand,
    PositionTargetLocalNed,
    PowerStatus,
    RcChannels,
    ReassembledStatusText,
    ScaledImu,
    ScaledPressure,
    ServoOutputRaw,
    StatusText,
    SysStatus,
    SystemTime,
    VfrHud,
    VibrationState,
    _normalize_heading_deg,
    attitude_tracking_error_deg,
    baro_discrepancy_hpa,
    euler_to_quaternion,
    imu_disagreement_g,
)

from follow_me.sitl_transports import (
    AltitudeRefreshTransport,
    CAPTURE_SCHEMA,
    CaptureEnvelope,
    CapturedFrame,
    DEFAULT_MAX_CAPTURED_FRAMES,
    LOCAL_HOST,
    LinkImpairmentTransport,
    MavlinkTransport,
    RecordingTransport,
    ReplayTransport,
    SYNTHETIC_ALTITUDE_COMPID,
    SYNTHETIC_ALTITUDE_INTERVAL_S,
    UdpTransport,
    dumps_capture_json,
    export_capture_dict,
    loads_capture_envelope,
    loads_capture_json,
)

DEFAULT_HOVER_SPEED_MPS: Final[float] = 2.0
DEFAULT_CLIMB_SPEED_MPS: Final[float] = 1.0
DEFAULT_YAW_RATE_DPS: Final[float] = 60.0
DEFAULT_STALE_AFTER_S: Final[float] = 2.0
KILL_THRESHOLD_US: Final[int] = 1500
MIN_HEADING_SPEED_MPS: Final[float] = 0.3


class StaleStateError(MavlinkError):
    """Telemetry needed by a caller is stale (sending itself stays allowed)."""


__all__ = (
    "AUTOPILOT_CUSTOM_VERSION_LEN",
    "AUTOPILOT_UID2_LEN",
    "AhrsStatus",
    "AltitudeRefreshTransport",
    "AltitudeSnapshot",
    "AttitudeQuaternion",
    "AttitudeState",
    "AttitudeTarget",
    "AutopilotState",
    "AutopilotVersion",
    "BATTERY_CELL_VOLTAGE_INVALID_MV",
    "BATTERY_CELL_VOLTAGE_OVERFLOW_MV",
    "BATTERY_TEMP_INVALID_CDEG",
    "BATTERY_VOLTAGES_EXT_LEN",
    "BATTERY_VOLTAGES_LEN",
    "BatteryStatus",
    "CAPTURE_SCHEMA",
    "CHECKSUM_LEN",
    "COMMAND_LONG_EXACT_INT_MAX",
    "CORE_SENSOR_HEALTH_MASK",
    "CRC_EXTRA",
    "CaptureEnvelope",
    "CapturedFrame",
    "CommandAck",
    "DEFAULT_CLIMB_SPEED_MPS",
    "DEFAULT_HOVER_SPEED_MPS",
    "DEFAULT_MAX_CAPTURED_FRAMES",
    "DEFAULT_STALE_AFTER_S",
    "DEFAULT_YAW_RATE_DPS",
    "DistanceSensor",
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
    "EkfStatusReport",
    "EscTelemetry1To4",
    "ExtendedSysState",
    "FIRMWARE_VERSION_TYPE_ALPHA",
    "FIRMWARE_VERSION_TYPE_BETA",
    "FIRMWARE_VERSION_TYPE_DEV",
    "FIRMWARE_VERSION_TYPE_OFFICIAL",
    "FIRMWARE_VERSION_TYPE_RC",
    "FLIGHT_READY",
    "FenceStatus",
    "FrameError",
    "GPS_FIX_TYPE_2D",
    "GPS_FIX_TYPE_3D",
    "GPS_FIX_TYPE_NO_FIX",
    "GPS_FIX_TYPE_NO_GPS",
    "GlobalPosition",
    "GpsRaw",
    "HEADER_LEN",
    "HomePosition",
    "KILL_THRESHOLD_US",
    "LOCAL_HOST",
    "LinkImpairmentTransport",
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
    "MIN_HEADING_SPEED_MPS",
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
    "MavlinkAdapter",
    "MavlinkError",
    "MavlinkFrame",
    "MavlinkSigning",
    "MavlinkTransport",
    "MissionCurrent",
    "NavControllerOutput",
    "OBSTACLE_DISTANCE_BINS",
    "OBSTACLE_DISTANCE_UNKNOWN_CM",
    "PARAM_ID_MAX_LEN",
    "ParamValue",
    "PendingCommand",
    "PositionTargetLocalNed",
    "PowerStatus",
    "RC_INVALID_RAW",
    "RcChannels",
    "ReassembledStatusText",
    "RecordingTransport",
    "ReplayTransport",
    "SAFE_COMMAND_LONG_IDS",
    "SERVO_OUTPUT_CHANNELS",
    "SIGNATURE_EPOCH_OFFSET_S",
    "SIGNATURE_LEN",
    "SIGNATURE_NEW_STREAM_WINDOW_10US",
    "SIGNATURE_SECRET_KEY_LEN",
    "SIGNATURE_TIMESTAMP_MAX",
    "STATUSTEXT_MAX_LEN",
    "STRIP_SAFE_MSGIDS",
    "SYNTHETIC_ALTITUDE_COMPID",
    "SYNTHETIC_ALTITUDE_INTERVAL_S",
    "SYNTHETIC_PRE_SITL",
    "SYS_STATUS_VOLTAGE_INVALID_MV",
    "ScaledImu",
    "ScaledPressure",
    "ServoOutputRaw",
    "SignatureError",
    "StaleStateError",
    "StatusText",
    "SysStatus",
    "SystemTime",
    "TYPE_MASK_VELOCITY_YAW_RATE",
    "UINT16_UNKNOWN",
    "UdpTransport",
    "UnknownMessageError",
    "VfrHud",
    "VibrationState",
    "WirePacket",
    "attitude_tracking_error_deg",
    "baro_discrepancy_hpa",
    "decode_frame",
    "dumps_capture_json",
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
    "euler_to_quaternion",
    "export_capture_dict",
    "imu_disagreement_g",
    "is_safe_command_long_payload",
    "iter_wire_packets",
    "loads_capture_envelope",
    "loads_capture_json",
    "mavlink_crc",
    "signing_timestamp_now",
)

_OWNER_MODULES: dict[str, types.ModuleType] = {
    **{name: _sitl_wire for name in (*_sitl_wire.__all__, "_MESSAGES", "_datagram_has_global_position")},
    **{name: _sitl_telemetry for name in (*_sitl_telemetry.__all__, "_normalize_heading_deg")},
    **{name: _sitl_transports for name in (*_sitl_transports.__all__, "json")},
}


class _SitlBridgeFacadeModule(types.ModuleType):
    """Module subclass propagating re-exported attribute reads, writes, and deletes to owners."""

    _owner_get = _OWNER_MODULES.get
    _mod_getattribute = types.ModuleType.__getattribute__
    _mod_setattr = types.ModuleType.__setattr__
    _mod_delattr = types.ModuleType.__delattr__
    _obj_getattribute = object.__getattribute__

    def __getattribute__(
        self,
        name: str,
        *,
        _owner_get: Any = _owner_get,
        _mod_getattribute: Any = _mod_getattribute,
    ) -> Any:
        owner = _owner_get(name)
        if owner is not None:
            return getattr(owner, name)
        return _mod_getattribute(self, name)

    def __setattr__(
        self,
        name: str,
        value: Any,
        *,
        _owner_get: Any = _owner_get,
        _mod_setattr: Any = _mod_setattr,
    ) -> None:
        owner = _owner_get(name)
        if owner is not None:
            setattr(owner, name, value)
        _mod_setattr(self, name, value)

    def __delattr__(
        self,
        name: str,
        *,
        _owner_get: Any = _owner_get,
        _mod_delattr: Any = _mod_delattr,
        _obj_getattribute: Any = _obj_getattribute,
    ) -> None:
        owner = _owner_get(name)
        if owner is not None:
            delattr(owner, name)
            _obj_getattribute(self, "__dict__").pop(name, None)
            return
        _mod_delattr(self, name)


_MAX_PARAM_VALUES: Final[int] = 4096
_MAX_PENDING_STATUSTEXT: Final[int] = 16
_MAX_STATUSTEXT_CHUNKS: Final[int] = 16


@dataclass
class _PendingStatusText:
    severity: int
    chunks: dict[int, bytes]
    final_seq: int | None
    first_s: float
    last_s: float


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
        if signing is not None and not isinstance(signing, _sitl_wire.MavlinkSigning):
            raise _sitl_wire.MavlinkError("signing must be a MavlinkSigning instance or None")
        self._transport = transport
        self._signing: _sitl_wire.MavlinkSigning | None = signing
        self._system_id = _sitl_wire._check_int(system_id, "system_id", 1, 255)
        self._component_id = _sitl_wire._check_int(component_id, "component_id", 1, 255)
        self._target_system = _sitl_wire._check_int(target_system, "target_system", 0, 255)
        self._target_component = _sitl_wire._check_int(target_component, "target_component", 0, 255)
        if accept_system_id is not None:
            _sitl_wire._check_int(accept_system_id, "accept_system_id", 1, 255)
        if accept_component_id is not None:
            _sitl_wire._check_int(accept_component_id, "accept_component_id", 0, 255)
        self._accept_system_id = accept_system_id
        self._accept_component_id = accept_component_id
        self.hover_speed_mps = _sitl_wire._finite_positive(hover_speed_mps, "hover_speed_mps")
        self.climb_speed_mps = _sitl_wire._finite_positive(climb_speed_mps, "climb_speed_mps")
        self.yaw_rate_dps = _sitl_wire._finite_positive(yaw_rate_dps, "yaw_rate_dps")
        self.stale_after_s = _sitl_wire._finite_positive(stale_after_s, "stale_after_s")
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
            _sitl_wire._check_int(kill_channel, "kill_channel", 1, 18)
        self.kill_channel = kill_channel
        if isinstance(kill_threshold_us, bool) or not isinstance(kill_threshold_us, int):
            raise ValueError("kill_threshold_us must be an integer")
        if not 0 <= kill_threshold_us <= 0xFFFF:
            raise ValueError("kill_threshold_us must be in 0..65535")
        self.kill_threshold_us = kill_threshold_us
        self._clock = clock
        self._last_pose = Pose(0.0, 0.0, 0.0)
        self._altitude_m = 0.0
        self._altitude_snapshot: _sitl_telemetry.AltitudeSnapshot | None = None
        self._last_heartbeat_s: float | None = None
        self._last_heartbeat_sent_s: float | None = None
        self._last_position_s: float | None = None
        self._last_altitude_s: float | None = None
        self._last_attitude_s: float | None = None
        self._attitude_yaw_deg: float | None = None
        self._attitude: _sitl_telemetry.AttitudeState | None = None
        self._autopilot_state: _sitl_telemetry.AutopilotState | None = None
        self._last_command_ack: _sitl_telemetry.CommandAck | None = None
        self._command_acks: dict[int, _sitl_telemetry.CommandAck] = {}
        self._pending_commands: dict[int, _sitl_telemetry.PendingCommand] = {}
        self._fence_status: _sitl_telemetry.FenceStatus | None = None
        self._sys_status: _sitl_telemetry.SysStatus | None = None
        self._lock = threading.RLock()
        self._battery_statuses: dict[int, _sitl_telemetry.BatteryStatus] = {}
        self._ekf_status: _sitl_telemetry.EkfStatusReport | None = None
        self._vibration: _sitl_telemetry.VibrationState | None = None
        self._param_values: dict[str, _sitl_telemetry.ParamValue] = {}
        self._vfr_hud: _sitl_telemetry.VfrHud | None = None
        self._power_status: _sitl_telemetry.PowerStatus | None = None
        self._servo_outputs: dict[int, _sitl_telemetry.ServoOutputRaw] = {}
        self._autopilot_version: _sitl_telemetry.AutopilotVersion | None = None
        self._nav_controller_output: _sitl_telemetry.NavControllerOutput | None = None
        self._system_time: _sitl_telemetry.SystemTime | None = None
        self._system_time_last_boot_ms: int | None = None
        self._system_time_high_water_boot_ms: int | None = None
        self._system_time_max_rollback_ms: int = 0
        self._system_time_rollback_count: int = 0
        self._scaled_imu: _sitl_telemetry.ScaledImu | None = None
        self._scaled_imu2: _sitl_telemetry.ScaledImu | None = None
        self._scaled_pressure: _sitl_telemetry.ScaledPressure | None = None
        self._scaled_pressure2: _sitl_telemetry.ScaledPressure | None = None
        self._attitude_quaternion: _sitl_telemetry.AttitudeQuaternion | None = None
        self._esc_telemetry_1_to_4: _sitl_telemetry.EscTelemetry1To4 | None = None
        self._mission_current: _sitl_telemetry.MissionCurrent | None = None
        self._attitude_target: _sitl_telemetry.AttitudeTarget | None = None
        self._position_target_local_ned: _sitl_telemetry.PositionTargetLocalNed | None = None
        self._ahrs: _sitl_telemetry.AhrsStatus | None = None
        self._rc_channels: _sitl_telemetry.RcChannels | None = None
        self._gps_raw: _sitl_telemetry.GpsRaw | None = None
        self._global_position: _sitl_telemetry.GlobalPosition | None = None
        self._extended_sys_state: _sitl_telemetry.ExtendedSysState | None = None
        self._distance_sensors: dict[int, _sitl_telemetry.DistanceSensor] = {}
        self._home_position: _sitl_telemetry.HomePosition | None = None
        self._last_status_text: _sitl_telemetry.StatusText | None = None
        self._status_texts: deque[_sitl_telemetry.StatusText] = deque(maxlen=64)
        self._last_reassembled_status_text: _sitl_telemetry.ReassembledStatusText | None = None
        self._reassembled_status_texts: deque[_sitl_telemetry.ReassembledStatusText] = deque(maxlen=64)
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
        if isinstance(state, str) and state != "unknown":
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
        self.last_transport_error = _sitl_wire._error_text(exc)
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
            raise _sitl_wire.MavlinkError("now must be finite")
        try:
            value = float(raw)
        except OverflowError as exc:
            raise _sitl_wire.MavlinkError("now must be finite") from exc
        if not math.isfinite(value):
            raise _sitl_wire.MavlinkError("now must be finite")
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
            reass = _sitl_telemetry.ReassembledStatusText(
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
            reass = _sitl_telemetry.ReassembledStatusText(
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
            self._cached_poll_mode = _sitl_transports._resolve_poll_mode(poll_fn)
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
        if int(frame.fields["type"]) == _sitl_wire.MAV_TYPE_GCS:
            return False
        if int(frame.fields["autopilot"]) == _sitl_wire.MAV_AUTOPILOT_INVALID:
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
        _sitl_wire._check_int(max_datagrams, "max_datagrams", 1, 4096)
        if self._closed:
            return 0
        current = self._now(now)
        self._prune_pending_statustexts(current)
        interval = self.heartbeat_interval_s
        if interval is not None and interval > 0.0:
            due = (
                self._last_heartbeat_sent_s is None
                or current - self._last_heartbeat_sent_s >= interval
            )
            if due:
                try:
                    self.send_heartbeat(now=current)
                except _sitl_wire.SignatureError as exc:
                    self._last_heartbeat_sent_s = current
                    self.signature_error_count += 1
                    self.last_signature_error = _sitl_wire._error_text(exc)
                    self.last_decode_error = self.last_signature_error
                except _sitl_wire.MavlinkError:
                    # No peer yet on a fresh UDP transport; retry on the next poll.
                    if self.link_state != "no_peer":
                        raise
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
                frame = _sitl_wire.decode_frame(datagram, signing=self._signing)
            except _sitl_wire.UnknownMessageError as exc:
                self.unknown_msgid_count += 1
                self.last_decode_error = _sitl_wire._error_text(exc)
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
            except _sitl_wire.SignatureError as exc:
                self.signature_error_count += 1
                self.last_signature_error = _sitl_wire._error_text(exc)
                self.last_decode_error = self.last_signature_error
                continue
            except _sitl_wire.MavlinkError as exc:
                self.framing_error_count += 1
                self.last_decode_error = _sitl_wire._error_text(exc)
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
        if frame.msgid == _sitl_wire.MSG_HEARTBEAT:
            self._last_heartbeat_s = now
            if self._is_autopilot_heartbeat(frame):
                base_mode = int(frame.fields["base_mode"])
                self._autopilot_state = _sitl_telemetry.AutopilotState(
                    armed=bool(base_mode & _sitl_wire.MAV_MODE_FLAG_SAFETY_ARMED),
                    custom_mode=int(frame.fields["custom_mode"]),
                    system_status=int(frame.fields["system_status"]),
                    base_mode=base_mode,
                    updated_s=now,
                )
        elif frame.msgid == _sitl_wire.MSG_ATTITUDE:
            if not self._is_autopilot_source(frame):
                return
            yaw = frame.fields["yaw"]
            if not math.isfinite(yaw):
                return
            yaw_deg = _sitl_telemetry._normalize_heading_deg(yaw)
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
                att_state = _sitl_telemetry.AttitudeState(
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
        elif frame.msgid == _sitl_wire.MSG_LOCAL_POSITION_NED:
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
                heading_deg = _sitl_telemetry._normalize_heading_deg(math.atan2(vy, vx))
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
                self._altitude_snapshot = _sitl_telemetry.AltitudeSnapshot(
                    altitude_m=alt_val,
                    source="local_position_ned",
                    updated_s=now,
                )
        elif frame.msgid == _sitl_wire.MSG_ALTITUDE:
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
                self._altitude_snapshot = _sitl_telemetry.AltitudeSnapshot(
                    altitude_m=alt_val,
                    source="altitude",
                    updated_s=now,
                )
        elif frame.msgid == _sitl_wire.MSG_RC_CHANNELS:
            chancount = int(frame.fields["chancount"])
            if self._is_autopilot_source(frame):
                channels = tuple(int(frame.fields[f"chan{i}_raw"]) for i in range(1, 19))
                rc_snap = _sitl_telemetry.RcChannels(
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
            if raw == _sitl_wire.RC_INVALID_RAW:
                self._manual_kill = True
                self._kill_cause = "rc_invalid"
            elif raw > self.kill_threshold_us:
                self._manual_kill = True
                self._kill_cause = "rc"
        elif frame.msgid == _sitl_wire.MSG_COMMAND_ACK:
            if not self._is_autopilot_source(frame):
                return
            target_system = int(frame.fields["target_system"])
            target_component = int(frame.fields["target_component"])
            if target_system != 0 and target_system != self._system_id:
                return
            if target_component != 0 and target_component != self._component_id:
                return
            ack = _sitl_telemetry.CommandAck(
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
                        prev.result == _sitl_wire.MAV_RESULT_ACCEPTED
                        and ack.result != _sitl_wire.MAV_RESULT_ACCEPTED
                    )
                )
                if should_update:
                    self._pending_commands[ack.command] = _sitl_telemetry.PendingCommand(
                        command=pending.command,
                        confirmation=pending.confirmation,
                        sent_s=pending.sent_s,
                        attempts=pending.attempts,
                        ack=ack,
                    )
        elif frame.msgid == _sitl_wire.MSG_FENCE_STATUS:
            if not self._is_autopilot_source(frame):
                return
            self._fence_status = _sitl_telemetry.FenceStatus(
                breach_status=int(frame.fields["breach_status"]),
                breach_count=int(frame.fields["breach_count"]),
                breach_type=int(frame.fields["breach_type"]),
                breach_time_ms=int(frame.fields["breach_time"]),
                breach_mitigation=int(frame.fields["breach_mitigation"]),
                updated_s=now,
            )
        elif frame.msgid == _sitl_wire.MSG_SYS_STATUS:
            if not self._is_autopilot_source(frame):
                return
            self._sys_status = _sitl_telemetry.SysStatus(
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
        elif frame.msgid == _sitl_wire.MSG_BATTERY_STATUS:
            if not self._is_autopilot_source(frame):
                return
            voltages_raw = frame.fields["voltages"]
            voltages_ext_raw = frame.fields["voltages_ext"]
            if (
                not isinstance(voltages_raw, tuple)
                or len(voltages_raw) != _sitl_wire.BATTERY_VOLTAGES_LEN
                or not isinstance(voltages_ext_raw, tuple)
                or len(voltages_ext_raw) != _sitl_wire.BATTERY_VOLTAGES_EXT_LEN
            ):
                return
            raw_remaining = int(frame.fields["battery_remaining"])
            remaining_pct = raw_remaining if 0 <= raw_remaining <= 100 else None
            battery_id = int(frame.fields["id"])
            snapshot = _sitl_telemetry.BatteryStatus(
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
        elif frame.msgid == _sitl_wire.MSG_EKF_STATUS_REPORT:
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
            ekf_snap = _sitl_telemetry.EkfStatusReport(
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
        elif frame.msgid == _sitl_wire.MSG_VIBRATION:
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
            vib_snap = _sitl_telemetry.VibrationState(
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
        elif frame.msgid == _sitl_wire.MSG_PARAM_VALUE:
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
            pv_snap = _sitl_telemetry.ParamValue(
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
        elif frame.msgid == _sitl_wire.MSG_VFR_HUD:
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
            hud_snap = _sitl_telemetry.VfrHud(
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
        elif frame.msgid == _sitl_wire.MSG_POWER_STATUS:
            if not self._is_autopilot_source(frame):
                return
            ps_snap = _sitl_telemetry.PowerStatus(
                vcc_mv=int(frame.fields["Vcc"]),
                vservo_mv=int(frame.fields["Vservo"]),
                flags=int(frame.fields["flags"]),
                updated_s=now,
            )
            with self._lock:
                self._power_status = ps_snap
        elif frame.msgid == _sitl_wire.MSG_SERVO_OUTPUT_RAW:
            if not self._is_autopilot_source(frame):
                return
            port = int(frame.fields["port"])
            servos = tuple(
                int(frame.fields[f"servo{i}_raw"]) for i in range(1, _sitl_wire.SERVO_OUTPUT_CHANNELS + 1)
            )
            so_snap = _sitl_telemetry.ServoOutputRaw(
                time_usec=int(frame.fields["time_usec"]),
                port=port,
                servos=servos,
                received_s=now,
            )
            with self._lock:
                self._servo_outputs[port] = so_snap
        elif frame.msgid == _sitl_wire.MSG_AUTOPILOT_VERSION:
            if not self._is_autopilot_source(frame):
                return
            raw_custom = frame.fields["flight_custom_version"]
            if not isinstance(raw_custom, bytes):
                return
            fsw = int(frame.fields["flight_sw_version"])
            av_snap = _sitl_telemetry.AutopilotVersion(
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
        elif frame.msgid == _sitl_wire.MSG_NAV_CONTROLLER_OUTPUT:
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
            nav_snap = _sitl_telemetry.NavControllerOutput(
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
        elif frame.msgid == _sitl_wire.MSG_SYSTEM_TIME:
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
                self._system_time = _sitl_telemetry.SystemTime(
                    time_unix_usec=time_unix_usec,
                    time_boot_ms=time_boot_ms,
                    max_rollback_ms=self._system_time_max_rollback_ms,
                    rollback_count=self._system_time_rollback_count,
                    received_s=now,
                )
        elif frame.msgid == _sitl_wire.MSG_SCALED_IMU:
            if not self._is_autopilot_source(frame):
                return
            imu_snap = _sitl_telemetry.ScaledImu(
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
        elif frame.msgid == _sitl_wire.MSG_SCALED_IMU2:
            if not self._is_autopilot_source(frame):
                return
            imu2_snap = _sitl_telemetry.ScaledImu(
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
        elif frame.msgid == _sitl_wire.MSG_SCALED_PRESSURE:
            if not self._is_autopilot_source(frame):
                return
            press_abs = frame.fields["press_abs"]
            press_diff = frame.fields["press_diff"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (press_abs, press_diff)
            ):
                return
            sp_snap = _sitl_telemetry.ScaledPressure(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                press_abs=float(press_abs),
                press_diff=float(press_diff),
                temperature=int(frame.fields["temperature"]),
                temperature_press_diff=int(frame.fields["temperature_press_diff"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_pressure = sp_snap
        elif frame.msgid == _sitl_wire.MSG_SCALED_PRESSURE2:
            if not self._is_autopilot_source(frame):
                return
            press_abs = frame.fields["press_abs"]
            press_diff = frame.fields["press_diff"]
            if not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in (press_abs, press_diff)
            ):
                return
            sp2_snap = _sitl_telemetry.ScaledPressure(
                time_boot_ms=int(frame.fields["time_boot_ms"]),
                press_abs=float(press_abs),
                press_diff=float(press_diff),
                temperature=int(frame.fields["temperature"]),
                temperature_press_diff=int(frame.fields["temperature_press_diff"]),
                updated_s=now,
            )
            with self._lock:
                self._scaled_pressure2 = sp2_snap
        elif frame.msgid == _sitl_wire.MSG_ATTITUDE_QUATERNION:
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
            aq_snap = _sitl_telemetry.AttitudeQuaternion(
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
        elif frame.msgid == _sitl_wire.MSG_ESC_TELEMETRY_1_TO_4:
            if not self._is_autopilot_source(frame):
                return
            raw_v = frame.fields["voltage"]
            raw_c = frame.fields["current"]
            raw_tc = frame.fields["totalcurrent"]
            raw_rpm = frame.fields["rpm"]
            raw_cnt = frame.fields["count"]
            raw_temp = frame.fields["temperature"]
            if not all(
                isinstance(arr, tuple) and len(arr) == _sitl_wire.ESC_TELEMETRY_CHANNELS
                for arr in (raw_v, raw_c, raw_tc, raw_rpm, raw_cnt, raw_temp)
            ):
                return
            esc_snap = _sitl_telemetry.EscTelemetry1To4(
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
        elif frame.msgid == _sitl_wire.MSG_MISSION_CURRENT:
            if not self._is_autopilot_source(frame):
                return
            mc_snap = _sitl_telemetry.MissionCurrent(
                seq=int(frame.fields["seq"]),
                total=int(frame.fields["total"]),
                mission_state=int(frame.fields["mission_state"]),
                mission_mode=int(frame.fields["mission_mode"]),
                updated_s=now,
            )
            with self._lock:
                self._mission_current = mc_snap
        elif frame.msgid == _sitl_wire.MSG_ATTITUDE_TARGET:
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
            att_snap = _sitl_telemetry.AttitudeTarget(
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
        elif frame.msgid == _sitl_wire.MSG_POSITION_TARGET_LOCAL_NED:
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
            pt_snap = _sitl_telemetry.PositionTargetLocalNed(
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
        elif frame.msgid == _sitl_wire.MSG_AHRS:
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
            ahrs_snap = _sitl_telemetry.AhrsStatus(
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
        elif frame.msgid == _sitl_wire.MSG_STATUSTEXT:
            if not self._is_autopilot_source(frame):
                return
            raw_text = frame.fields["text"]
            if not isinstance(raw_text, bytes):
                return
            severity = int(frame.fields["severity"])
            chunk_id = int(frame.fields["id"])
            chunk_seq = int(frame.fields["chunk_seq"])
            text = raw_text.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            entry = _sitl_telemetry.StatusText(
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
        elif frame.msgid == _sitl_wire.MSG_GPS_RAW_INT:
            if not self._is_autopilot_source(frame):
                return
            self._gps_raw = _sitl_telemetry.GpsRaw(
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
        elif frame.msgid == _sitl_wire.MSG_GLOBAL_POSITION_INT:
            if not self._is_autopilot_source(frame):
                return
            self._global_position = _sitl_telemetry.GlobalPosition(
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
        elif frame.msgid == _sitl_wire.MSG_EXTENDED_SYS_STATE:
            if not self._is_autopilot_source(frame):
                return
            self._extended_sys_state = _sitl_telemetry.ExtendedSysState(
                vtol_state=int(frame.fields["vtol_state"]),
                landed_state=int(frame.fields["landed_state"]),
                updated_s=now,
            )
        elif frame.msgid == _sitl_wire.MSG_DISTANCE_SENSOR:
            if not self._is_autopilot_source(frame):
                return
            orientation = int(frame.fields["orientation"])
            self._distance_sensors[orientation] = _sitl_telemetry.DistanceSensor(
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
        elif frame.msgid == _sitl_wire.MSG_HOME_POSITION:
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
            self._home_position = _sitl_telemetry.HomePosition(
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
            _sitl_wire._check_int(command, "command", 0, 0xFFFF)
            return self._command_acks.get(command)
        return self._last_command_ack

    def pending_command(self, command: int) -> PendingCommand | None:
        """Read-only latest outbound COMMAND_LONG record for `command`, or None."""
        _sitl_wire._check_int(command, "command", 0, 0xFFFF)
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
        _sitl_wire._check_int(battery_id, "battery_id", 0, 255)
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
        _sitl_wire._check_int(battery_id, "battery_id", 0, 255)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            vib = self._vibration
        return vib is not None and current - vib.updated_s <= limit

    def param_value(self, param_id: str) -> ParamValue | None:
        """Read-only latest PARAM_VALUE snapshot for `param_id` from accepted autopilot, or None."""
        if not isinstance(param_id, str):
            raise _sitl_wire.FrameError("param_id must be a str")
        _sitl_wire._encode_param_id(param_id, allow_empty=False)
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
            raise _sitl_wire.FrameError("param_id must be a str")
        _sitl_wire._encode_param_id(param_id, allow_empty=False)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            ps = self._power_status
        return ps is not None and current - ps.updated_s <= limit

    def servo_output_raw(self, port: int = 0) -> ServoOutputRaw | None:
        """Read-only SERVO_OUTPUT_RAW snapshot for `port` from accepted autopilot, or None."""
        _sitl_wire._check_int(port, "port", 0, 255)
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
        _sitl_wire._check_int(port, "port", 0, 255)
        limit = (
            self.stale_after_s
            if max_age_s is None
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            imu1 = self._scaled_imu
            imu2 = self._scaled_imu2
        if imu1 is None or imu2 is None:
            return None
        if current - imu1.updated_s > limit or current - imu2.updated_s > limit:
            return None
        return _sitl_telemetry.imu_disagreement_g(imu1, imu2)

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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            sp1 = self._scaled_pressure
            sp2 = self._scaled_pressure2
        if sp1 is None or sp2 is None:
            return None
        if current - sp1.updated_s > limit or current - sp2.updated_s > limit:
            return None
        return _sitl_telemetry.baro_discrepancy_hpa(sp1, sp2)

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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
        )
        current = self._now(now)
        with self._lock:
            att = self._attitude
            tgt = self._attitude_target
        if att is None or tgt is None:
            return None
        if current - att.updated_s > limit or current - tgt.updated_s > limit:
            return None
        return _sitl_telemetry.attitude_tracking_error_deg(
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
            else _sitl_wire._finite_positive(max_age_s, "max_age_s")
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
        _sitl_wire._check_int(orientation, "orientation", 0, 255)
        return self._distance_sensors.get(orientation)

    def distance_sensor_fresh(
        self, orientation: int = MAV_SENSOR_ROTATION_PITCH_270, now: float | None = None
    ) -> bool:
        """True when a DISTANCE_SENSOR snapshot for `orientation` arrived within `stale_after_s`."""
        _sitl_wire._check_int(orientation, "orientation", 0, 255)
        current = self._now(now)
        ds = self._distance_sensors.get(orientation)
        return ds is not None and current - ds.updated_s <= self.stale_after_s

    def distance_sensors(self) -> dict[int, DistanceSensor]:
        """Read-only shallow copy of latest accepted DISTANCE_SENSOR snapshots keyed by orientation."""
        return dict(self._distance_sensors)

    def downward_range_m(self, now: float | None = None) -> float | None:
        """Fresh in-range downward (PITCH_270) DISTANCE_SENSOR reading in meters, or None."""
        current = self._now(now)
        if not self.distance_sensor_fresh(_sitl_wire.MAV_SENSOR_ROTATION_PITCH_270, current):
            return None
        ds = self._distance_sensors.get(_sitl_wire.MAV_SENSOR_ROTATION_PITCH_270)
        return None if ds is None else ds.current_distance_m

    def forward_obstacle_m(self, now: float | None = None) -> float | None:
        """Fresh in-range forward (ROTATION_NONE) DISTANCE_SENSOR reading in meters, or None."""
        current = self._now(now)
        if not self.distance_sensor_fresh(_sitl_wire.MAV_SENSOR_ROTATION_NONE, current):
            return None
        ds = self._distance_sensors.get(_sitl_wire.MAV_SENSOR_ROTATION_NONE)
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
        datagram = _sitl_wire.encode_heartbeat(
            seq=self._seq,
            custom_mode=0,
            type=_sitl_wire.MAV_TYPE_QUADROTOR,
            autopilot=_sitl_wire.MAV_AUTOPILOT_GENERIC,
            base_mode=0,
            system_status=_sitl_wire.MAV_STATE_ACTIVE,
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
            raise _sitl_wire.MavlinkError("adapter is closed")
        if not isinstance(signing, _sitl_wire.MavlinkSigning):
            raise _sitl_wire.MavlinkError("signing must be a MavlinkSigning instance")
        if not isinstance(send_setup, bool):
            raise _sitl_wire.MavlinkError("send_setup must be a bool")
        ts = signing.timestamp if initial_timestamp is None else initial_timestamp
        if initial_timestamp is None and ts > _sitl_wire.SIGNATURE_TIMESTAMP_MAX:
            raise _sitl_wire.SignatureError("signing timestamp exhausted 48-bit range")
        _sitl_wire._check_int(ts, "initial_timestamp", 0, _sitl_wire.SIGNATURE_TIMESTAMP_MAX)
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
            aligned = min(_sitl_wire.SIGNATURE_TIMESTAMP_MAX, init_ts + _sitl_wire.SIGNATURE_NEW_STREAM_WINDOW_10US)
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
            raise _sitl_wire.MavlinkError("adapter is closed")
        _sitl_wire._check_int(command, "command", 0, 0xFFFF)
        _sitl_wire._check_int(confirmation, "confirmation", 0, 255)
        current = self._now(now)
        signing = self._signing
        datagram = _sitl_wire.encode_command_long(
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
        self._pending_commands[command] = _sitl_telemetry.PendingCommand(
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
            _sitl_wire.MAV_CMD_NAV_RETURN_TO_LAUNCH, confirmation=confirmation, now=now
        )

    def request_land(self, confirmation: int = 0, *, now: float | None = None) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_NAV_LAND (21) to the target autopilot."""
        self._send_command_long(_sitl_wire.MAV_CMD_NAV_LAND, confirmation=confirmation, now=now)

    def request_mode(
        self,
        custom_mode: int,
        *,
        base_mode: int = MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
        confirmation: int = 0,
        now: float | None = None,
    ) -> None:
        """Opt-in: send COMMAND_LONG MAV_CMD_DO_SET_MODE (176) to the target autopilot."""
        _sitl_wire._check_int(custom_mode, "custom_mode", 0, _sitl_wire.COMMAND_LONG_EXACT_INT_MAX)
        _sitl_wire._check_int(base_mode, "base_mode", 0, 255)
        self._send_command_long(
            _sitl_wire.MAV_CMD_DO_SET_MODE,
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
        _sitl_wire._check_int(msgid, "msgid", 0, 0xFFFFFF)
        _sitl_wire._check_int(interval_us, "interval_us", -1, _sitl_wire.COMMAND_LONG_EXACT_INT_MAX)
        self._send_command_long(
            _sitl_wire.MAV_CMD_SET_MESSAGE_INTERVAL,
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
        _sitl_wire._check_int(msgid, "msgid", 0, 0xFFFFFF)
        if isinstance(param2, bool) or not isinstance(param2, (int, float)) or not math.isfinite(param2):
            raise _sitl_wire.FrameError("param2 must be finite")
        self._send_command_long(
            _sitl_wire.MAV_CMD_REQUEST_MESSAGE,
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
            raise _sitl_wire.MavlinkError("adapter is closed")
        if not isinstance(param_id, str):
            raise _sitl_wire.FrameError("param_id must be a str")
        _sitl_wire._check_int(param_index, "param_index", -1, 0x7FFF)
        self._now(now)
        signing = self._signing
        datagram = _sitl_wire.encode_param_request_read(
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
            raise _sitl_wire.MavlinkError("adapter is closed")
        if time_usec is None:
            now_s = self._now(None)
            elapsed = now_s - self._boot_s
            scaled = max(0.0, elapsed) * 1_000_000.0
            if not math.isfinite(elapsed) or not math.isfinite(scaled):
                raise _sitl_wire.MavlinkError("clock elapsed time must be finite")
            stamp_us = int(scaled) & 0xFFFFFFFFFFFFFFFF
        else:
            stamp_us = time_usec
        signing = self._signing
        datagram = _sitl_wire.encode_obstacle_distance(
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
            raise _sitl_wire.MavlinkError("adapter is closed")
        values: list[float] = []
        for name, value in (("yaw", cmd.yaw), ("forward", cmd.forward), ("climb", cmd.climb)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise _sitl_wire.MavlinkError(f"{name} must be finite")
            values.append(max(-1.0, min(1.0, float(value))))
        yaw, forward, climb = values
        now_s = self._now(now)
        elapsed_ms = max(0.0, now_s - self._boot_s) * 1000.0
        if not math.isfinite(elapsed_ms):
            raise _sitl_wire.MavlinkError("clock elapsed time must be finite")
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
            _sitl_wire.TYPE_MASK_VELOCITY_YAW_RATE,
            self._target_system,
            self._target_component,
            _sitl_wire.MAV_FRAME_BODY_NED,
        )
        signing = self._signing
        datagram = _sitl_wire.encode_message(
            _sitl_wire.MSG_SET_POSITION_TARGET_LOCAL_NED,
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


_facade_module = sys.modules.get(__name__)
if _facade_module is not None:
    _facade_module.__class__ = _SitlBridgeFacadeModule

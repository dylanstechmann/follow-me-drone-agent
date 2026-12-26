"""Pure-stdlib frozen telemetry snapshots and attitude/IMU/baro math helpers.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Imports only Python stdlib and `follow_me.sitl_wire`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import follow_me.sitl_wire as sitl_wire

__all__ = (
    "AhrsStatus",
    "AltitudeSnapshot",
    "AttitudeQuaternion",
    "AttitudeState",
    "AttitudeTarget",
    "AutopilotState",
    "AutopilotVersion",
    "BatteryStatus",
    "CommandAck",
    "DistanceSensor",
    "EkfStatusReport",
    "EscTelemetry1To4",
    "ExtendedSysState",
    "FenceStatus",
    "GlobalPosition",
    "GpsRaw",
    "HomePosition",
    "MissionCurrent",
    "NavControllerOutput",
    "ParamValue",
    "PendingCommand",
    "PositionTargetLocalNed",
    "PowerStatus",
    "RcChannels",
    "ReassembledStatusText",
    "ScaledImu",
    "ScaledPressure",
    "ServoOutputRaw",
    "StatusText",
    "SysStatus",
    "SystemTime",
    "VfrHud",
    "VibrationState",
    "attitude_tracking_error_deg",
    "baro_discrepancy_hpa",
    "euler_to_quaternion",
    "imu_disagreement_g",
)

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
        if self.voltage_battery_mv == sitl_wire.SYS_STATUS_VOLTAGE_INVALID_MV:
            return None
        return self.voltage_battery_mv / 1000.0

    def sensor_healthy(self, sensor_bit: int) -> bool:
        """True when all bits in `sensor_bit` are present, enabled, and healthy in SYS_STATUS."""
        sitl_wire._check_int(sensor_bit, "sensor_bit", 1, 0xFFFFFFFF)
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
        valid_main = [v for v in self.voltages_mv if 0 <= v < sitl_wire.BATTERY_CELL_VOLTAGE_OVERFLOW_MV]
        valid_ext = [v for v in self.voltages_ext_mv if 0 < v < sitl_wire.BATTERY_CELL_VOLTAGE_OVERFLOW_MV]
        if not valid_main and not valid_ext:
            return None
        return (sum(valid_main) + sum(valid_ext)) / 1000.0

    @property
    def temperature_c(self) -> float | None:
        """Battery temperature in degrees Celsius, or None when INT16_MAX (32767)."""
        if self.temperature_cdeg == sitl_wire.BATTERY_TEMP_INVALID_CDEG:
            return None
        return self.temperature_cdeg / 100.0

    @property
    def is_healthy(self) -> bool:
        """True only when charge_state is OK and fault_bitmask is zero."""
        return self.charge_state == sitl_wire.MAV_BATTERY_CHARGE_STATE_OK and self.fault_bitmask == 0

    @property
    def is_low_or_worse(self) -> bool:
        """True when charge_state is LOW/CRITICAL/EMERGENCY/FAILED/UNHEALTHY or fault_bitmask != 0."""
        return (
            self.charge_state
            in (
                sitl_wire.MAV_BATTERY_CHARGE_STATE_LOW,
                sitl_wire.MAV_BATTERY_CHARGE_STATE_CRITICAL,
                sitl_wire.MAV_BATTERY_CHARGE_STATE_EMERGENCY,
                sitl_wire.MAV_BATTERY_CHARGE_STATE_FAILED,
                sitl_wire.MAV_BATTERY_CHARGE_STATE_UNHEALTHY,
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
        return bool(self.flags & sitl_wire.EKF_ATTITUDE)

    @property
    def has_velocity_horiz(self) -> bool:
        return bool(self.flags & sitl_wire.EKF_VELOCITY_HORIZ)

    @property
    def has_pos_horiz_abs(self) -> bool:
        return bool(self.flags & sitl_wire.EKF_POS_HORIZ_ABS)

    @property
    def const_pos_mode(self) -> bool:
        return bool(self.flags & sitl_wire.EKF_CONST_POS_MODE)

    @property
    def uninitialized(self) -> bool:
        return bool(self.flags & sitl_wire.EKF_UNINITIALIZED)

    @property
    def gps_glitching(self) -> bool:
        return bool(self.flags & sitl_wire.EKF_GPS_GLITCHING)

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
            self.current_distance_cm != sitl_wire.UINT16_UNKNOWN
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
        return self.fix_type >= sitl_wire.GPS_FIX_TYPE_3D

    @property
    def eph_m(self) -> float | None:
        """Horizontal DOP / accuracy proxy scaled by 1/100, or None when UINT16_MAX."""
        return None if self.eph_raw == sitl_wire.UINT16_UNKNOWN else self.eph_raw / 100.0

    @property
    def epv_m(self) -> float | None:
        """Vertical DOP / accuracy proxy scaled by 1/100, or None when UINT16_MAX."""
        return None if self.epv_raw == sitl_wire.UINT16_UNKNOWN else self.epv_raw / 100.0

    @property
    def vel_mps(self) -> float | None:
        """Ground speed in m/s, or None when UINT16_MAX."""
        return None if self.vel_raw == sitl_wire.UINT16_UNKNOWN else self.vel_raw / 100.0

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
        return self.landed_state == sitl_wire.MAV_LANDED_STATE_ON_GROUND

    @property
    def is_in_air(self) -> bool:
        return self.landed_state == sitl_wire.MAV_LANDED_STATE_IN_AIR

    @property
    def is_takeoff(self) -> bool:
        return self.landed_state == sitl_wire.MAV_LANDED_STATE_TAKEOFF

    @property
    def is_landing(self) -> bool:
        return self.landed_state == sitl_wire.MAV_LANDED_STATE_LANDING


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
        if self.vcc_mv <= 0 or self.vcc_mv >= sitl_wire.UINT16_UNKNOWN:
            return None
        return self.vcc_mv / 1000.0

    @property
    def vservo_v(self) -> float | None:
        """Servo rail voltage in volts, or None when <= 0 or >= UINT16_MAX (unavailable)."""
        if self.vservo_mv <= 0 or self.vservo_mv >= sitl_wire.UINT16_UNKNOWN:
            return None
        return self.vservo_mv / 1000.0

    @property
    def brick_valid(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_BRICK_VALID)

    @property
    def servo_valid(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_SERVO_VALID)

    @property
    def usb_connected(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_USB_CONNECTED)

    @property
    def periph_overcurrent(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_PERIPH_OVERCURRENT)

    @property
    def periph_hipower_overcurrent(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_PERIPH_HIPOWER_OVERCURRENT)

    @property
    def changed(self) -> bool:
        return bool(self.flags & sitl_wire.MAV_POWER_STATUS_CHANGED)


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
        sitl_wire._check_int(required_mask, "required_mask", 1, 0xFFFFFFFFFFFFFFFF)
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
            or len(self.rpm) != sitl_wire.ESC_TELEMETRY_CHANNELS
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
        sitl_wire._check_int(ch, "ch", 1, 18)
        if ch > self.chancount or ch > len(self.channels):
            return None
        raw = self.channels[ch - 1]
        if raw == 0 or raw == sitl_wire.RC_INVALID_RAW:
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

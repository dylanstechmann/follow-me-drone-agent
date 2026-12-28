"""Safety Supervisor, Autopilot Adapter contract, and compatibility facade.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Nothing here talks to real hardware or flies. The module is exercised in the pinned
ArduPilot SITL harness, but not on a vehicle. The implementation is split into an
acyclic 4-module pure-stdlib stack (`safety_geometry` -> `safety_audit` & `safety_wind`
-> `safety_supervisor`):

- `follow_me.safety_geometry` (leaf): `SafetyEnvelope`, 2D polygon/circle ray-split
  geofence math, altitude bounds clamping, and finite-number helpers.
- `follow_me.safety_audit`: `follow-me-safety-audit/1` constants, `SafeCommand`,
  `SafetyDecisionRecord`, and iterative-depth `validate_safety_audit()`.
- `follow_me.safety_wind`: isolated 3D climb + constant/gust wind kinematic harness
  (`WindProfile`, `Limits3D`, `DroneState3D`, `Sim3DTick`, `simulate_3d_wind()`),
  leaving `sim.py`'s 2D defaults untouched.
- `follow_me.safety_supervisor` (this facade): `AutopilotAdapter` protocol,
  `SafetySupervisor` command filter & adapter stepper (importing directly from
  `sitl_wire` and `sitl_telemetry` with zero `sitl_bridge`/`sitl_transports` coupling),
  and the 18-symbol `__all__` re-export surface backed by `_SafetySupervisorFacadeModule`.
"""

from __future__ import annotations

import inspect
import math
import sys
import types
from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from follow_me.controller import Command
from follow_me.mode import Mode
from follow_me.motion import Pose
import follow_me.safety_audit as _safety_audit
import follow_me.safety_geometry as _safety_geometry
import follow_me.safety_wind as _safety_wind
from follow_me.safety_audit import (
    DEFAULT_MAX_DECISION_LOG,
    FLIGHT_READY,
    SAFETY_AUDIT_SCHEMA,
    SYNTHETIC_PRE_SITL,
    SafeCommand,
    SafetyDecisionRecord,
    validate_safety_audit,
)
from follow_me.safety_geometry import (
    SafetyEnvelope,
    point_in_polygon,
    segment_in_polygon,
    segment_outside_polygon,
)
from follow_me.safety_wind import (
    DroneState3D,
    Limits3D,
    Sim3DTick,
    WindProfile,
    simulate_3d_wind,
)
from follow_me.sitl_telemetry import (
    attitude_tracking_error_deg as _bridge_attitude_tracking_error_deg,
    baro_discrepancy_hpa as _bridge_baro_discrepancy_hpa,
    imu_disagreement_g as _bridge_imu_disagreement_g,
)
from follow_me.sitl_wire import (
    ESC_TELEMETRY_CHANNELS,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_RESULT_ACCEPTED,
    MAV_RESULT_IN_PROGRESS,
)

__all__ = (
    "AutopilotAdapter",
    "DEFAULT_MAX_DECISION_LOG",
    "DroneState3D",
    "FLIGHT_READY",
    "Limits3D",
    "SAFETY_AUDIT_SCHEMA",
    "SYNTHETIC_PRE_SITL",
    "SafeCommand",
    "SafetyDecisionRecord",
    "SafetyEnvelope",
    "SafetySupervisor",
    "Sim3DTick",
    "WindProfile",
    "point_in_polygon",
    "segment_in_polygon",
    "segment_outside_polygon",
    "simulate_3d_wind",
    "validate_safety_audit",
)

_OWNER_MODULES: dict[str, types.ModuleType] = {
    **{name: _safety_geometry for name in _safety_geometry.__all__},
    **{name: _safety_audit for name in _safety_audit.__all__},
    **{name: _safety_wind for name in _safety_wind.__all__},
}


class _SafetySupervisorFacadeModule(types.ModuleType):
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


def _accepts_kwarg(fn: object, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    for param in params:
        if param.name == name and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _accepts_positional_arg(fn: object) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    for param in params:
        if param.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        ):
            return True
    return False


def _call_with_optional_now(fn: object, current: float | None) -> object:
    if current is not None:
        if _accepts_kwarg(fn, "now"):
            return fn(now=current)
        if _accepts_positional_arg(fn):
            return fn(current)
    return fn()


def _call_health_fresh(
    fn: object, current: float | None, *, fallback_pos_arg: int | None = None
) -> bool:
    """Invoke a Wave 10 health freshness helper without misbinding `now` as a positional arg."""
    pass_now = current is not None and _accepts_kwarg(fn, "now")
    try:
        result = fn(now=current) if pass_now else fn()
    except TypeError:
        if fallback_pos_arg is None:
            return False
        try:
            result = fn(fallback_pos_arg, now=current) if pass_now else fn(fallback_pos_arg)
        except TypeError:
            return False
    return result is True


def _read_last_command_ack(adapter: object, cmd_id: int) -> object | None:
    ack_getter = getattr(adapter, "last_command_ack", None)
    if not callable(ack_getter):
        return None
    try:
        ack = ack_getter(command=cmd_id)
    except TypeError:
        ack = ack_getter()
    if ack is not None and getattr(ack, "command", None) == cmd_id:
        return ack
    return None


def _esc_channel_max(esc_val: object, seq_attr: str, max_attr: str) -> float | None:
    # Empty/malformed EscTelemetry1To4 tuples must fail closed as stale (None)
    # while preserving duck-typed adapters lacking .rpm/.temperature_c.
    if hasattr(esc_val, seq_attr):
        raw_seq = getattr(esc_val, seq_attr)
        if (
            not isinstance(raw_seq, Sequence)
            or isinstance(raw_seq, (str, bytes, bytearray, memoryview))
            or len(raw_seq) != ESC_TELEMETRY_CHANNELS
            or not all(_safety_geometry._is_finite_number(v) for v in raw_seq)
        ):
            return None
    raw_max = getattr(esc_val, max_attr, None)
    return float(raw_max) if _safety_geometry._is_finite_number(raw_max) else None


class AutopilotAdapter(Protocol):
    """Contract for the existing SITL-exercised bridge. No hardware driver exists.

    `step_adapter` drains `poll()` before reading state and uses `kill_reason()`
    when present. `hover_speed_mps`, `climb_speed_mps`, `yaw_rate_dps` and `now()`
    are read when present so geofence prediction uses the transmitted scale and a
    real elapsed step. Older fakes without these members still work.
    """

    def send(self, cmd: Command) -> None: ...

    def poll(self) -> None: ...

    def close(self) -> None: ...

    def pose(self) -> Pose: ...

    def altitude_m(self) -> float: ...

    def manual_kill_active(self) -> bool: ...

    def kill_reason(self) -> str | None: ...


class SafetySupervisor:
    """SITL-exercised command filter enforcing geofence, altitude bounds, and latching manual kill."""

    def __init__(
        self,
        envelope: SafetyEnvelope | None = None,
        lookahead_m: float = 0.5,
        *,
        escalate_return_home: bool = False,
        escalate_action: str = "rtl",
        suppress_non_guided: bool = False,
        guided_custom_mode: int | None = None,
        require_gps_3d_fix: bool = False,
        escalate_on_gps_loss: bool = False,
        min_battery_voltage_v: float | None = None,
        suppress_on_fence_breach: bool = False,
        min_obstacle_distance_m: float | None = None,
        min_ground_clearance_m: float | None = None,
        max_tilt_deg: float | None = None,
        escalation_retry_interval_s: float | None = None,
        escalation_max_attempts: int = 1,
        rtl_custom_mode: int | None = None,
        land_custom_mode: int | None = None,
        require_ekf_healthy: bool = False,
        max_ekf_variance: float | None = None,
        escalate_on_ekf_unhealthy: bool = False,
        require_battery_ok: bool = False,
        min_battery_remaining_pct: int | None = None,
        max_vibration_mps2: float | None = None,
        min_gps_satellites: int | None = None,
        max_gps_hdop: float | None = None,
        max_gps_h_acc_m: float | None = None,
        min_board_voltage_v: float | None = None,
        max_servo_saturation_us: int | None = None,
        max_saturated_motors: int = 1,
        servo_motor_channels: int = 4,
        require_firmware_capabilities: int | None = None,
        max_system_time_rollback_ms: int | None = None,
        require_sensor_health_mask: int | None = None,
        pilot_stick_deadband_us: int | None = None,
        pilot_stick_channels: Sequence[int] = (1, 2, 4),
        pilot_stick_trim_us: int = 1500,
        max_ahrs_error_rp: float | None = None,
        max_attitude_target_thrust: float | None = None,
        max_attitude_tracking_error_deg: float | None = None,
        max_imu_accel_g: float | None = None,
        max_imu_disagreement_g: float | None = None,
        max_baro_discrepancy_hpa: float | None = None,
        max_esc_rpm: int | float | None = None,
        max_esc_rpm_imbalance_pct: float | None = None,
        max_esc_temp_c: int | float | None = None,
        record_decisions: bool = False,
        max_decision_log: int = DEFAULT_MAX_DECISION_LOG,
    ) -> None:
        check_pos = _safety_geometry._check_finite_positive
        self.envelope = envelope or _safety_geometry.SafetyEnvelope()
        self.lookahead_m = check_pos(lookahead_m, "lookahead_m")
        if not isinstance(escalate_return_home, bool):
            raise ValueError("escalate_return_home must be a bool")
        if escalate_action not in ("rtl", "land"):
            raise ValueError("escalate_action must be 'rtl' or 'land'")
        if not isinstance(suppress_non_guided, bool):
            raise ValueError("suppress_non_guided must be a bool")
        if guided_custom_mode is not None and (
            isinstance(guided_custom_mode, bool)
            or not isinstance(guided_custom_mode, int)
            or guided_custom_mode < 0
        ):
            raise ValueError("guided_custom_mode must be a non-negative integer")
        if suppress_non_guided and guided_custom_mode is None:
            raise ValueError("guided_custom_mode is required when suppress_non_guided=True")
        if not isinstance(require_gps_3d_fix, bool):
            raise ValueError("require_gps_3d_fix must be a bool")
        if not isinstance(escalate_on_gps_loss, bool):
            raise ValueError("escalate_on_gps_loss must be a bool")
        if escalate_on_gps_loss and not require_gps_3d_fix:
            raise ValueError("require_gps_3d_fix=True is required when escalate_on_gps_loss=True")
        if min_battery_voltage_v is not None:
            min_battery_voltage_v = check_pos(min_battery_voltage_v, "min_battery_voltage_v")
        if not isinstance(suppress_on_fence_breach, bool):
            raise ValueError("suppress_on_fence_breach must be a bool")
        if min_obstacle_distance_m is not None:
            min_obstacle_distance_m = check_pos(min_obstacle_distance_m, "min_obstacle_distance_m")
        if min_ground_clearance_m is not None:
            min_ground_clearance_m = check_pos(min_ground_clearance_m, "min_ground_clearance_m")
        if max_tilt_deg is not None:
            max_tilt_deg = check_pos(max_tilt_deg, "max_tilt_deg")
            if max_tilt_deg > 90.0:
                raise ValueError("max_tilt_deg must be in (0, 90]")
        if escalation_retry_interval_s is not None:
            escalation_retry_interval_s = check_pos(
                escalation_retry_interval_s, "escalation_retry_interval_s"
            )
        if (
            isinstance(escalation_max_attempts, bool)
            or not isinstance(escalation_max_attempts, int)
            or not 1 <= escalation_max_attempts <= 20
        ):
            raise ValueError("escalation_max_attempts must be an integer in 1..20")
        if escalation_retry_interval_s is not None and escalation_max_attempts < 2:
            raise ValueError(
                "escalation_max_attempts must be >= 2 when escalation_retry_interval_s is set"
            )
        if escalation_max_attempts > 1 and escalation_retry_interval_s is None:
            raise ValueError(
                "escalation_retry_interval_s is required when escalation_max_attempts > 1"
            )
        if rtl_custom_mode is not None and (
            isinstance(rtl_custom_mode, bool)
            or not isinstance(rtl_custom_mode, int)
            or rtl_custom_mode < 0
        ):
            raise ValueError("rtl_custom_mode must be a non-negative integer")
        if land_custom_mode is not None and (
            isinstance(land_custom_mode, bool)
            or not isinstance(land_custom_mode, int)
            or land_custom_mode < 0
        ):
            raise ValueError("land_custom_mode must be a non-negative integer")
        if not isinstance(require_ekf_healthy, bool):
            raise ValueError("require_ekf_healthy must be a bool")
        if max_ekf_variance is not None:
            max_ekf_variance = check_pos(max_ekf_variance, "max_ekf_variance")
        if not isinstance(escalate_on_ekf_unhealthy, bool):
            raise ValueError("escalate_on_ekf_unhealthy must be a bool")
        if escalate_on_ekf_unhealthy and not (
            require_ekf_healthy or max_ekf_variance is not None
        ):
            raise ValueError(
                "require_ekf_healthy=True or max_ekf_variance is required when escalate_on_ekf_unhealthy=True"
            )
        if not isinstance(require_battery_ok, bool):
            raise ValueError("require_battery_ok must be a bool")
        if min_battery_remaining_pct is not None and (
            isinstance(min_battery_remaining_pct, bool)
            or not isinstance(min_battery_remaining_pct, int)
            or not 0 <= min_battery_remaining_pct <= 100
        ):
            raise ValueError("min_battery_remaining_pct must be an integer in 0..100")
        if max_vibration_mps2 is not None:
            max_vibration_mps2 = check_pos(max_vibration_mps2, "max_vibration_mps2")
        if min_gps_satellites is not None and (
            isinstance(min_gps_satellites, bool)
            or not isinstance(min_gps_satellites, int)
            or not 1 <= min_gps_satellites <= 254
        ):
            raise ValueError("min_gps_satellites must be an integer in 1..254")
        if max_gps_hdop is not None:
            max_gps_hdop = check_pos(max_gps_hdop, "max_gps_hdop")
        if max_gps_h_acc_m is not None:
            max_gps_h_acc_m = check_pos(max_gps_h_acc_m, "max_gps_h_acc_m")
        if min_board_voltage_v is not None:
            min_board_voltage_v = check_pos(min_board_voltage_v, "min_board_voltage_v")
        if max_servo_saturation_us is not None and (
            isinstance(max_servo_saturation_us, bool)
            or not isinstance(max_servo_saturation_us, int)
            or not 1000 <= max_servo_saturation_us <= 2500
        ):
            raise ValueError("max_servo_saturation_us must be an integer in 1000..2500")
        if (
            isinstance(max_saturated_motors, bool)
            or not isinstance(max_saturated_motors, int)
            or not 1 <= max_saturated_motors <= 16
        ):
            raise ValueError("max_saturated_motors must be an integer in 1..16")
        if (
            isinstance(servo_motor_channels, bool)
            or not isinstance(servo_motor_channels, int)
            or not 1 <= servo_motor_channels <= 16
        ):
            raise ValueError("servo_motor_channels must be an integer in 1..16")
        if max_saturated_motors > servo_motor_channels:
            raise ValueError("max_saturated_motors must be <= servo_motor_channels")
        if require_firmware_capabilities is not None and (
            isinstance(require_firmware_capabilities, bool)
            or not isinstance(require_firmware_capabilities, int)
            or not 1 <= require_firmware_capabilities <= 0xFFFFFFFFFFFFFFFF
        ):
            raise ValueError(
                "require_firmware_capabilities must be an integer in 1..0xFFFFFFFFFFFFFFFF"
            )
        if max_system_time_rollback_ms is not None and (
            isinstance(max_system_time_rollback_ms, bool)
            or not isinstance(max_system_time_rollback_ms, int)
            or max_system_time_rollback_ms < 0
        ):
            raise ValueError("max_system_time_rollback_ms must be a non-negative integer")
        if require_sensor_health_mask is not None and (
            isinstance(require_sensor_health_mask, bool)
            or not isinstance(require_sensor_health_mask, int)
            or not 1 <= require_sensor_health_mask <= 0xFFFFFFFF
        ):
            raise ValueError(
                "require_sensor_health_mask must be an integer in 1..0xFFFFFFFF"
            )
        if pilot_stick_deadband_us is not None and (
            isinstance(pilot_stick_deadband_us, bool)
            or not isinstance(pilot_stick_deadband_us, int)
            or pilot_stick_deadband_us < 0
        ):
            raise ValueError("pilot_stick_deadband_us must be a non-negative integer")
        if (
            isinstance(pilot_stick_trim_us, bool)
            or not isinstance(pilot_stick_trim_us, int)
            or not 800 <= pilot_stick_trim_us <= 2200
        ):
            raise ValueError("pilot_stick_trim_us must be an integer in 800..2200")
        if (
            not isinstance(pilot_stick_channels, Sequence)
            or isinstance(pilot_stick_channels, (str, bytes, bytearray, memoryview))
            or len(pilot_stick_channels) == 0
        ):
            raise ValueError(
                "pilot_stick_channels must be a non-empty sequence of distinct integers in 1..18"
            )
        checked_stick_channels: list[int] = []
        seen_stick_channels: set[int] = set()
        for ch in pilot_stick_channels:
            if isinstance(ch, bool) or not isinstance(ch, int) or not 1 <= ch <= 18:
                raise ValueError(
                    "pilot_stick_channels must be a non-empty sequence of distinct integers in 1..18"
                )
            if ch in seen_stick_channels:
                raise ValueError("pilot_stick_channels must not contain duplicates")
            seen_stick_channels.add(ch)
            checked_stick_channels.append(ch)
        if max_ahrs_error_rp is not None:
            max_ahrs_error_rp = check_pos(max_ahrs_error_rp, "max_ahrs_error_rp")
        if max_attitude_target_thrust is not None:
            max_attitude_target_thrust = check_pos(
                max_attitude_target_thrust, "max_attitude_target_thrust"
            )
            if max_attitude_target_thrust > 1.0:
                raise ValueError("max_attitude_target_thrust must be in (0, 1]")
        if max_attitude_tracking_error_deg is not None:
            max_attitude_tracking_error_deg = check_pos(
                max_attitude_tracking_error_deg, "max_attitude_tracking_error_deg"
            )
            if max_attitude_tracking_error_deg > 180.0:
                raise ValueError("max_attitude_tracking_error_deg must be in (0, 180]")
        if max_imu_accel_g is not None:
            max_imu_accel_g = check_pos(max_imu_accel_g, "max_imu_accel_g")
        if max_imu_disagreement_g is not None:
            max_imu_disagreement_g = check_pos(max_imu_disagreement_g, "max_imu_disagreement_g")
        if max_baro_discrepancy_hpa is not None:
            max_baro_discrepancy_hpa = check_pos(
                max_baro_discrepancy_hpa, "max_baro_discrepancy_hpa"
            )
        if max_esc_rpm is not None:
            max_esc_rpm = check_pos(max_esc_rpm, "max_esc_rpm")
        if max_esc_rpm_imbalance_pct is not None:
            max_esc_rpm_imbalance_pct = check_pos(
                max_esc_rpm_imbalance_pct, "max_esc_rpm_imbalance_pct"
            )
            if max_esc_rpm_imbalance_pct > 100.0:
                raise ValueError("max_esc_rpm_imbalance_pct must be in (0, 100]")
        if max_esc_temp_c is not None:
            max_esc_temp_c = check_pos(max_esc_temp_c, "max_esc_temp_c")
        if not isinstance(record_decisions, bool):
            raise ValueError("record_decisions must be a bool")
        if (
            isinstance(max_decision_log, bool)
            or not isinstance(max_decision_log, int)
            or not 1 <= max_decision_log <= 1_000_000
        ):
            raise ValueError("max_decision_log must be an integer in 1..1000000")
        self.escalate_return_home = escalate_return_home
        self.escalate_action = escalate_action
        self.suppress_non_guided = suppress_non_guided
        self.guided_custom_mode = guided_custom_mode
        self.require_gps_3d_fix = require_gps_3d_fix
        self.escalate_on_gps_loss = escalate_on_gps_loss
        self.min_battery_voltage_v = min_battery_voltage_v
        self.suppress_on_fence_breach = suppress_on_fence_breach
        self.min_obstacle_distance_m = min_obstacle_distance_m
        self.min_ground_clearance_m = min_ground_clearance_m
        self.max_tilt_deg = max_tilt_deg
        self.escalation_retry_interval_s = escalation_retry_interval_s
        self.escalation_max_attempts = escalation_max_attempts
        self.rtl_custom_mode = rtl_custom_mode
        self.land_custom_mode = land_custom_mode
        self.require_ekf_healthy = require_ekf_healthy
        self.max_ekf_variance = max_ekf_variance
        self.escalate_on_ekf_unhealthy = escalate_on_ekf_unhealthy
        self.require_battery_ok = require_battery_ok
        self.min_battery_remaining_pct = min_battery_remaining_pct
        self.max_vibration_mps2 = max_vibration_mps2
        self.min_gps_satellites = min_gps_satellites
        self.max_gps_hdop = max_gps_hdop
        self.max_gps_h_acc_m = max_gps_h_acc_m
        self.min_board_voltage_v = min_board_voltage_v
        self.max_servo_saturation_us = max_servo_saturation_us
        self.max_saturated_motors = max_saturated_motors
        self.servo_motor_channels = servo_motor_channels
        self.require_firmware_capabilities = require_firmware_capabilities
        self.max_system_time_rollback_ms = max_system_time_rollback_ms
        self.require_sensor_health_mask = require_sensor_health_mask
        self.pilot_stick_deadband_us = pilot_stick_deadband_us
        self.pilot_stick_channels = tuple(checked_stick_channels)
        self.pilot_stick_trim_us = pilot_stick_trim_us
        self.max_ahrs_error_rp = max_ahrs_error_rp
        self.max_attitude_target_thrust = max_attitude_target_thrust
        self.max_attitude_tracking_error_deg = max_attitude_tracking_error_deg
        self.max_imu_accel_g = max_imu_accel_g
        self.max_imu_disagreement_g = max_imu_disagreement_g
        self.max_baro_discrepancy_hpa = max_baro_discrepancy_hpa
        self.max_esc_rpm = max_esc_rpm
        self.max_esc_rpm_imbalance_pct = max_esc_rpm_imbalance_pct
        self.max_esc_temp_c = max_esc_temp_c
        self.record_decisions = record_decisions
        self.max_decision_log = max_decision_log
        self._decision_log: deque[SafetyDecisionRecord] = deque(maxlen=max_decision_log)
        self._decision_seq: int = 0
        self._decisions_dropped: int = 0
        self._decisions_clamped_total: int = 0
        self._decisions_kill_latched_total: int = 0
        self._reason_counts: dict[str, int] = {}
        self._kill_latched = False
        self._kill_cause: str | None = None
        self._rtl_requested = False
        self._rtl_command_sent = False
        self._gps_land_requested = False
        self._ekf_land_requested = False
        self._land_requested = False
        self._land_command_sent = False
        self._escalation_active_cmd: int | None = None
        self._escalation_attempts: int = 0
        self._escalation_first_attempt_s: float | None = None
        self._escalation_last_attempt_s: float | None = None
        self._escalation_elapsed_s: float = 0.0
        self._escalation_baseline_ack: object | None = None
        self._escalation_confirmed: bool = False
        self._escalation_last_ack_result: int | None = None
        self._last_step_s: float | None = None

    @property
    def kill_latched(self) -> bool:
        return self._kill_latched

    @property
    def rtl_requested(self) -> bool:
        return self._rtl_requested

    @property
    def land_requested(self) -> bool:
        return self._land_requested or (
            self._rtl_requested and self.escalate_action == "land"
        )

    @property
    def escalation_attempts(self) -> int:
        return self._escalation_attempts

    @property
    def escalation_confirmed(self) -> bool:
        return self._escalation_confirmed

    @property
    def escalation_exhausted(self) -> bool:
        return (
            not self._escalation_confirmed
            and self._escalation_attempts >= self.escalation_max_attempts
        )

    @property
    def escalation_last_ack_result(self) -> int | None:
        return self._escalation_last_ack_result

    def reset_rtl(self, *, confirmed_disarmed: bool = False) -> None:
        """Clear latched mission RTL/LAND escalations only after explicit disarm confirmation."""
        if confirmed_disarmed is not True:
            raise ValueError("explicit confirmed_disarmed=True is required to reset mission RTL")
        self._rtl_requested = False
        self._rtl_command_sent = False
        self._gps_land_requested = False
        self._ekf_land_requested = False
        self._land_requested = False
        self._land_command_sent = False
        self._escalation_active_cmd = None
        self._escalation_attempts = 0
        self._escalation_first_attempt_s = None
        self._escalation_last_attempt_s = None
        self._escalation_elapsed_s = 0.0
        self._escalation_baseline_ack = None
        self._escalation_confirmed = False
        self._escalation_last_ack_result = None

    def reset_escalation(self, *, confirmed_disarmed: bool = False) -> None:
        """Alias for `reset_rtl(confirmed_disarmed=True)` clearing RTL and LAND latches."""
        self.reset_rtl(confirmed_disarmed=confirmed_disarmed)

    def reset_kill(
        self, *, manual_kill_active: bool = False, confirmed_disarmed: bool = False
    ) -> None:
        """Clear the latched manual-kill state only after explicit disarm confirmation."""
        if manual_kill_active:
            raise ValueError("cannot reset kill latch while manual kill is active")
        if not confirmed_disarmed:
            raise ValueError("explicit confirmed_disarmed=True is required to reset kill latch")
        self._kill_latched = False
        self._kill_cause = None

    def _latch_kill(self, reason: str | None) -> None:
        cause = "telemetry_stale" if reason == "stale" else "manual_kill_latched"
        if not self._kill_latched:
            self._kill_latched = True
            self._kill_cause = cause
        elif cause == "manual_kill_latched":
            # A real RC kill outranks an earlier stale-telemetry latch.
            self._kill_cause = cause

    def _record_decision(
        self,
        safe: SafeCommand,
        *,
        command: Command,
        pose: Pose,
        altitude_m: float,
        timestamp_s: float | None,
    ) -> SafeCommand:
        if not self.record_decisions:
            return safe
        sanitize = _safety_geometry._sanitize_finite
        self._decision_seq += 1
        if safe.clamped:
            self._decisions_clamped_total += 1
        if safe.kill_latched:
            self._decisions_kill_latched_total += 1
        for reason in safe.reasons:
            self._reason_counts[reason] = self._reason_counts.get(reason, 0) + 1
        if (
            self._decision_log.maxlen is not None
            and len(self._decision_log) >= self._decision_log.maxlen
        ):
            self._decisions_dropped += 1
        self._decision_log.append(
            _safety_audit.SafetyDecisionRecord(
                seq=self._decision_seq,
                timestamp_s=sanitize(timestamp_s),
                pose_east_m=sanitize(pose.east),
                pose_north_m=sanitize(pose.north),
                heading_deg=sanitize(pose.heading_deg),
                altitude_m=sanitize(altitude_m),
                raw_yaw=sanitize(command.yaw),
                raw_forward=sanitize(command.forward),
                raw_climb=sanitize(command.climb),
                safe_yaw=safe.command.yaw,
                safe_forward=safe.command.forward,
                safe_climb=safe.command.climb,
                clamped=safe.clamped,
                kill_latched=safe.kill_latched,
                reasons=safe.reasons,
            )
        )
        return safe

    def decision_log(self) -> tuple[SafetyDecisionRecord, ...]:
        """Immutable snapshot of bounded recorded SafetySupervisor.filter() decisions."""
        return tuple(self._decision_log)

    def clear_decision_log(self) -> None:
        """Clear bounded decision log and reset decision audit counters."""
        self._decision_log.clear()
        self._decision_seq = 0
        self._decisions_dropped = 0
        self._decisions_clamped_total = 0
        self._decisions_kill_latched_total = 0
        self._reason_counts.clear()

    def audit_summary(self, *, include_decisions: bool = False) -> dict[str, object]:
        """Structured local-only safety audit summary (`follow-me-safety-audit/1`, zero lat/lon)."""
        if not isinstance(include_decisions, bool):
            raise ValueError("include_decisions must be a bool")
        summary: dict[str, object] = {
            "schema": _safety_audit.SAFETY_AUDIT_SCHEMA,
            "synthetic": True,
            "flight_ready": False,
            "record_decisions": self.record_decisions,
            "max_decision_log": self.max_decision_log,
            "total_decisions": self._decision_seq,
            "retained_decisions": len(self._decision_log),
            "dropped_decisions": self._decisions_dropped,
            "clamped_decisions": self._decisions_clamped_total,
            "passed_decisions": self._decision_seq - self._decisions_clamped_total,
            "kill_latched_decisions": self._decisions_kill_latched_total,
            "reason_counts": dict(sorted(self._reason_counts.items())),
            "escalation": {
                "kill_latched": self._kill_latched,
                "kill_cause": self._kill_cause,
                "rtl_requested": self._rtl_requested,
                "land_requested": self.land_requested,
                "escalation_attempts": self._escalation_attempts,
                "escalation_confirmed": self._escalation_confirmed,
                "escalation_exhausted": self.escalation_exhausted,
                "escalation_last_ack_result": self._escalation_last_ack_result,
            },
        }
        if include_decisions:
            summary["decisions"] = [rec.to_dict() for rec in self._decision_log]
        return summary

    # ---- filter() decomposed private gate-family helpers ----

    @staticmethod
    def _validate_filter_inputs(
        *,
        mode: Mode | None,
        bool_flags: tuple[tuple[str, object], ...],
        servo_outputs_us: Sequence[int] | None,
        firmware_capabilities: int | None,
        sensor_health_mask: int | None,
        rc_channels_us: Mapping[int, int | None] | Sequence[int | None] | None,
        optional_numbers: tuple[tuple[str, object], ...],
        system_time_rollback_ms: int | None,
        system_time_rollback_count: int,
        battery_remaining_pct: int | None,
        gps_satellites: int | None,
    ) -> None:
        if mode is not None and not isinstance(mode, Mode):
            raise ValueError("mode must be a Mode or None")
        for flag_name, flag_val in bool_flags:
            if not isinstance(flag_val, bool):
                raise ValueError(f"{flag_name} must be a bool")
        if servo_outputs_us is not None:
            if not isinstance(servo_outputs_us, Sequence) or isinstance(
                servo_outputs_us, (str, bytes, bytearray, memoryview)
            ):
                raise ValueError("servo_outputs_us must be a sequence of integers or None")
            for idx, val in enumerate(servo_outputs_us):
                if isinstance(val, bool) or not isinstance(val, int):
                    raise ValueError(f"servo_outputs_us[{idx}] must be an integer")
        if firmware_capabilities is not None and (
            isinstance(firmware_capabilities, bool)
            or not isinstance(firmware_capabilities, int)
            or firmware_capabilities < 0
        ):
            raise ValueError("firmware_capabilities must be a non-negative integer or None")
        if sensor_health_mask is not None and (
            isinstance(sensor_health_mask, bool)
            or not isinstance(sensor_health_mask, int)
            or sensor_health_mask < 0
        ):
            raise ValueError("sensor_health_mask must be a non-negative integer or None")
        if rc_channels_us is not None:
            if isinstance(rc_channels_us, Mapping):
                for ch_k, ch_v in rc_channels_us.items():
                    if isinstance(ch_k, bool) or not isinstance(ch_k, int) or not 1 <= ch_k <= 18:
                        raise ValueError("rc_channels_us keys must be integers in 1..18")
                    if ch_v is not None and (isinstance(ch_v, bool) or not isinstance(ch_v, int)):
                        raise ValueError(f"rc_channels_us[{ch_k}] must be an integer or None")
            elif isinstance(rc_channels_us, Sequence) and not isinstance(
                rc_channels_us, (str, bytes, bytearray, memoryview)
            ):
                for idx, ch_v in enumerate(rc_channels_us):
                    if ch_v is not None and (isinstance(ch_v, bool) or not isinstance(ch_v, int)):
                        raise ValueError(f"rc_channels_us[{idx}] must be an integer or None")
            else:
                raise ValueError("rc_channels_us must be a mapping, sequence, or None")
        if system_time_rollback_ms is not None and (
            isinstance(system_time_rollback_ms, bool)
            or not isinstance(system_time_rollback_ms, int)
        ):
            raise ValueError("system_time_rollback_ms must be an integer or None")
        if (
            isinstance(system_time_rollback_count, bool)
            or not isinstance(system_time_rollback_count, int)
            or system_time_rollback_count < 0
        ):
            raise ValueError("system_time_rollback_count must be a non-negative integer")
        if battery_remaining_pct is not None and (
            isinstance(battery_remaining_pct, bool)
            or not isinstance(battery_remaining_pct, int)
        ):
            raise ValueError("battery_remaining_pct must be an integer or None")
        if gps_satellites is not None and (
            isinstance(gps_satellites, bool) or not isinstance(gps_satellites, int)
        ):
            raise ValueError("gps_satellites must be an integer or None")
        for opt_name, opt_val in optional_numbers:
            if opt_val is not None and (
                isinstance(opt_val, bool) or not isinstance(opt_val, (int, float))
            ):
                raise ValueError(f"{opt_name} must be a number or None")

    def _evaluate_escalation_latch(
        self,
        *,
        request_return_home: bool,
        mode: Mode | None,
        gps_unhealthy: bool,
        ekf_unhealthy: bool,
        ekf_telemetry_stale: bool,
        ekf_variance: float | None,
        autopilot_non_guided: bool,
    ) -> tuple[bool, bool, bool, bool, SafeCommand | None]:
        is_finite = _safety_geometry._is_finite_number
        edge_tol = _safety_geometry._EDGE_TOL
        if self.escalate_return_home and (
            request_return_home or mode is Mode.RETURN_HOME_REQUESTED
        ):
            self._rtl_requested = True
        if self.require_gps_3d_fix and self.escalate_on_gps_loss and gps_unhealthy:
            self._gps_land_requested = True
            self._land_requested = True
        ekf_gate_enabled = self.require_ekf_healthy or self.max_ekf_variance is not None
        ekf_var_finite = ekf_variance is not None and is_finite(ekf_variance)
        ekf_stale_hit = ekf_gate_enabled and (
            ekf_telemetry_stale
            or (
                self.max_ekf_variance is not None
                and (ekf_variance is None or not ekf_var_finite or float(ekf_variance) < 0.0)
            )
        )
        ekf_unhealthy_hit = (
            self.require_ekf_healthy and not ekf_telemetry_stale and ekf_unhealthy
        )
        ekf_var_hit = (
            self.max_ekf_variance is not None
            and not ekf_stale_hit
            and ekf_var_finite
            and float(ekf_variance) > self.max_ekf_variance + edge_tol
        )
        if self.escalate_on_ekf_unhealthy and (
            ekf_stale_hit or ekf_unhealthy_hit or ekf_var_hit
        ):
            self._ekf_land_requested = True
            self._land_requested = True
        if self._rtl_requested or self._land_requested:
            esc_reasons: list[str] = []
            if self._rtl_requested:
                esc_reasons.append(
                    "mission_land_requested"
                    if self.escalate_action == "land"
                    else "mission_rtl_requested"
                )
            if self._gps_land_requested or (
                self._land_requested and not self._ekf_land_requested
            ):
                esc_reasons.append("gps_loss_land_requested")
            if self._ekf_land_requested:
                esc_reasons.append("ekf_unhealthy_land_requested")
            if self.suppress_non_guided and autopilot_non_guided:
                esc_reasons.append("autopilot_non_guided")
            return (
                ekf_gate_enabled,
                ekf_stale_hit,
                ekf_unhealthy_hit,
                ekf_var_hit,
                _safety_audit.SafeCommand(
                    command=Command(0.0, 0.0, 0.0),
                    clamped=True,
                    kill_latched=False,
                    reasons=tuple(esc_reasons),
                ),
            )
        return ekf_gate_enabled, ekf_stale_hit, ekf_unhealthy_hit, ekf_var_hit, None

    def _has_non_finite_filter_inputs(
        self,
        *,
        command: Command,
        pose: Pose,
        altitude_m: float,
        optional_limits: tuple[object, ...],
        gated_telemetry_checks: tuple[tuple[object, object], ...],
    ) -> bool:
        is_finite = _safety_geometry._is_finite_number
        numeric_values = (
            command.yaw,
            command.forward,
            command.climb,
            pose.east,
            pose.north,
            pose.heading_deg,
            altitude_m,
        )
        if any(not is_finite(v) for v in numeric_values):
            return True
        if any(v is not None and not is_finite(v) for v in optional_limits):
            return True
        for limit_cfg, sample_val in gated_telemetry_checks:
            if limit_cfg is None and sample_val is not None and not is_finite(sample_val):
                return True
        return False

    def _collect_core_health_reasons(
        self,
        health_reasons: list[str],
        *,
        gps_unhealthy: bool,
        battery_low: bool,
        battery_telemetry_stale: bool,
        tilt_deg: float | None,
        attitude_telemetry_stale: bool,
        autopilot_fence_breached: bool,
        fence_status_stale: bool,
        ekf_gate_enabled: bool,
        ekf_stale_hit: bool,
        ekf_unhealthy_hit: bool,
        ekf_var_hit: bool,
    ) -> None:
        edge_tol = _safety_geometry._EDGE_TOL
        if self.require_gps_3d_fix and gps_unhealthy:
            health_reasons.append("gps_no_3d_fix")
        if self.min_battery_voltage_v is not None:
            if battery_telemetry_stale:
                health_reasons.append("battery_telemetry_stale")
            elif battery_low:
                health_reasons.append("battery_low")
        if self.max_tilt_deg is not None:
            if attitude_telemetry_stale or tilt_deg is None or tilt_deg < 0.0:
                health_reasons.append("attitude_telemetry_stale")
            elif tilt_deg > self.max_tilt_deg + edge_tol:
                health_reasons.append("excessive_tilt")
        if self.suppress_on_fence_breach:
            if autopilot_fence_breached:
                health_reasons.append("autopilot_fence_breach")
            elif fence_status_stale:
                health_reasons.append("fence_status_stale")
        if ekf_gate_enabled:
            if ekf_stale_hit:
                health_reasons.append("ekf_telemetry_stale")
            else:
                if ekf_unhealthy_hit:
                    health_reasons.append("ekf_unhealthy")
                if ekf_var_hit:
                    health_reasons.append("ekf_variance_exceeded")

    def _collect_power_gps_system_reasons(
        self,
        health_reasons: list[str],
        *,
        battery_status_unhealthy: bool,
        battery_status_stale: bool,
        battery_remaining_pct: int | None,
        vibration_mps2: float | None,
        vibration_telemetry_stale: bool,
        gps_telemetry_stale: bool,
        gps_satellites: int | None,
        gps_hdop: float | None,
        gps_h_acc_m: float | None,
        board_voltage_v: float | None,
        power_status_stale: bool,
        servo_outputs_us: Sequence[int] | None,
        servo_output_stale: bool,
        firmware_capabilities: int | None,
        system_time_rollback_ms: int | None,
        system_time_rollback_count: int,
        system_time_stale: bool,
        sensor_health_mask: int | None,
        sys_status_stale: bool,
        rc_channels_us: Mapping[int, int | None] | Sequence[int | None] | None,
        rc_channels_stale: bool,
    ) -> None:
        edge_tol = _safety_geometry._EDGE_TOL
        if self.require_battery_ok:
            if battery_status_stale:
                health_reasons.append("battery_status_stale")
            elif battery_status_unhealthy:
                health_reasons.append("battery_status_unhealthy")
        if self.min_battery_remaining_pct is not None:
            if battery_status_stale:
                if "battery_status_stale" not in health_reasons:
                    health_reasons.append("battery_status_stale")
            elif (
                battery_remaining_pct is None
                or battery_remaining_pct < 0
                or battery_remaining_pct > 100
            ):
                health_reasons.append("battery_remaining_unavailable")
            elif battery_remaining_pct < self.min_battery_remaining_pct:
                health_reasons.append("battery_remaining_low")
        if self.max_vibration_mps2 is not None:
            if vibration_telemetry_stale or vibration_mps2 is None or vibration_mps2 < 0.0:
                health_reasons.append("vibration_telemetry_stale")
            elif float(vibration_mps2) > self.max_vibration_mps2 + edge_tol:
                health_reasons.append("excessive_vibration")
        gps_quality_gate = (
            self.min_gps_satellites is not None
            or self.max_gps_hdop is not None
            or self.max_gps_h_acc_m is not None
        )
        if gps_quality_gate:
            if gps_telemetry_stale:
                health_reasons.append("gps_telemetry_stale")
            else:
                if self.min_gps_satellites is not None:
                    if gps_satellites is None or gps_satellites < 0 or gps_satellites >= 255:
                        health_reasons.append("gps_satellites_unavailable")
                    elif gps_satellites < self.min_gps_satellites:
                        health_reasons.append("gps_satellites_low")
                if self.max_gps_hdop is not None:
                    if gps_hdop is None or float(gps_hdop) <= 0.0:
                        health_reasons.append("gps_hdop_unavailable")
                    elif float(gps_hdop) > self.max_gps_hdop + edge_tol:
                        health_reasons.append("gps_hdop_high")
                if self.max_gps_h_acc_m is not None:
                    if gps_h_acc_m is None or float(gps_h_acc_m) <= 0.0:
                        health_reasons.append("gps_h_acc_unavailable")
                    elif float(gps_h_acc_m) > self.max_gps_h_acc_m + edge_tol:
                        health_reasons.append("gps_h_acc_high")
        if self.min_board_voltage_v is not None:
            if power_status_stale or board_voltage_v is None or float(board_voltage_v) <= 0.0:
                health_reasons.append("power_status_stale")
            elif float(board_voltage_v) < self.min_board_voltage_v - edge_tol:
                health_reasons.append("board_voltage_low")
        if self.max_servo_saturation_us is not None:
            if (
                servo_output_stale
                or servo_outputs_us is None
                or len(servo_outputs_us) < self.servo_motor_channels
            ):
                health_reasons.append("servo_output_stale")
            else:
                motor_vals = servo_outputs_us[: self.servo_motor_channels]
                if any(v < 0 or v > 0xFFFF for v in motor_vals):
                    health_reasons.append("servo_output_stale")
                elif (
                    sum(1 for v in motor_vals if v >= self.max_servo_saturation_us)
                    >= self.max_saturated_motors
                ):
                    health_reasons.append("servo_output_saturated")
        if self.require_firmware_capabilities is not None:
            if firmware_capabilities is None:
                health_reasons.append("autopilot_version_missing")
            elif (
                firmware_capabilities & self.require_firmware_capabilities
            ) != self.require_firmware_capabilities:
                health_reasons.append("autopilot_capabilities_missing")
        if self.max_system_time_rollback_ms is not None:
            if (
                system_time_stale
                or system_time_rollback_ms is None
                or system_time_rollback_ms < 0
            ):
                health_reasons.append("system_time_stale")
            elif system_time_rollback_ms > self.max_system_time_rollback_ms or (
                self.max_system_time_rollback_ms == 0 and system_time_rollback_count > 0
            ):
                health_reasons.append("system_time_rollback")
        if self.require_sensor_health_mask is not None:
            if sys_status_stale or sensor_health_mask is None:
                health_reasons.append("sys_status_stale")
            elif (
                sensor_health_mask & self.require_sensor_health_mask
            ) != self.require_sensor_health_mask:
                health_reasons.append("sensor_unhealthy")
        if self.pilot_stick_deadband_us is not None:
            if rc_channels_stale or rc_channels_us is None:
                health_reasons.append("rc_channels_stale")
            else:
                stick_stale = False
                stick_override = False
                for ch in self.pilot_stick_channels:
                    if isinstance(rc_channels_us, Mapping):
                        pwm = rc_channels_us.get(ch)
                    else:
                        pwm = rc_channels_us[ch - 1] if ch <= len(rc_channels_us) else None
                    if pwm is None or pwm <= 0 or pwm >= 0xFFFF:
                        stick_stale = True
                        break
                    if abs(pwm - self.pilot_stick_trim_us) > self.pilot_stick_deadband_us:
                        stick_override = True
                if stick_stale:
                    health_reasons.append("rc_channels_stale")
                elif stick_override:
                    health_reasons.append("pilot_stick_override")

    def _collect_attitude_imu_esc_reasons(
        self,
        health_reasons: list[str],
        *,
        ahrs_error_rp: float | None,
        ahrs_stale: bool,
        attitude_target_thrust: float | None,
        attitude_target_stale: bool,
        attitude_tracking_error_deg: float | None,
        attitude_tracking_stale: bool,
        imu_accel_g: float | None,
        scaled_imu_stale: bool,
        imu_disagreement_g: float | None,
        imu_redundancy_stale: bool,
        baro_discrepancy_hpa: float | None,
        baro_redundancy_stale: bool,
        esc_max_rpm: int | float | None,
        esc_rpm_imbalance_pct: float | None,
        esc_max_temp_c: int | float | None,
        esc_telemetry_stale: bool,
    ) -> None:
        is_finite = _safety_geometry._is_finite_number
        edge_tol = _safety_geometry._EDGE_TOL
        if self.max_ahrs_error_rp is not None:
            if ahrs_stale or ahrs_error_rp is None:
                health_reasons.append("ahrs_stale")
            elif (
                not is_finite(ahrs_error_rp)
                or abs(float(ahrs_error_rp)) > self.max_ahrs_error_rp + edge_tol
            ):
                health_reasons.append("ahrs_error_rp_high")
        if self.max_attitude_target_thrust is not None:
            if attitude_target_stale or attitude_target_thrust is None:
                health_reasons.append("attitude_target_stale")
            elif (
                not is_finite(attitude_target_thrust)
                or float(attitude_target_thrust) < 0.0
                or float(attitude_target_thrust) > self.max_attitude_target_thrust + edge_tol
            ):
                health_reasons.append("attitude_target_thrust_high")
        if self.max_attitude_tracking_error_deg is not None:
            if attitude_tracking_stale or attitude_tracking_error_deg is None:
                health_reasons.append("attitude_tracking_stale")
            elif (
                not is_finite(attitude_tracking_error_deg)
                or float(attitude_tracking_error_deg) < 0.0
                or float(attitude_tracking_error_deg)
                > self.max_attitude_tracking_error_deg + edge_tol
            ):
                health_reasons.append("attitude_tracking_error_high")
        if self.max_imu_accel_g is not None:
            if scaled_imu_stale or imu_accel_g is None:
                health_reasons.append("scaled_imu_stale")
            elif (
                not is_finite(imu_accel_g)
                or float(imu_accel_g) < 0.0
                or float(imu_accel_g) > self.max_imu_accel_g + edge_tol
            ):
                health_reasons.append("imu_accel_high")
        if self.max_imu_disagreement_g is not None:
            if imu_redundancy_stale or imu_disagreement_g is None:
                health_reasons.append("imu_redundancy_stale")
            elif (
                not is_finite(imu_disagreement_g)
                or float(imu_disagreement_g) < 0.0
                or float(imu_disagreement_g) > self.max_imu_disagreement_g + edge_tol
            ):
                health_reasons.append("imu_disagreement_high")
        if self.max_baro_discrepancy_hpa is not None:
            if baro_redundancy_stale or baro_discrepancy_hpa is None:
                health_reasons.append("baro_redundancy_stale")
            elif (
                not is_finite(baro_discrepancy_hpa)
                or float(baro_discrepancy_hpa) < 0.0
                or float(baro_discrepancy_hpa) > self.max_baro_discrepancy_hpa + edge_tol
            ):
                health_reasons.append("baro_discrepancy_high")
        esc_gate_enabled = (
            self.max_esc_rpm is not None
            or self.max_esc_rpm_imbalance_pct is not None
            or self.max_esc_temp_c is not None
        )
        if esc_gate_enabled:
            if esc_telemetry_stale:
                health_reasons.append("esc_telemetry_stale")
            else:
                esc_stale_added = False
                if self.max_esc_rpm is not None:
                    if esc_max_rpm is None:
                        health_reasons.append("esc_telemetry_stale")
                        esc_stale_added = True
                    elif (
                        not is_finite(esc_max_rpm)
                        or float(esc_max_rpm) < 0.0
                        or float(esc_max_rpm) > self.max_esc_rpm + edge_tol
                    ):
                        health_reasons.append("esc_rpm_high")
                if self.max_esc_rpm_imbalance_pct is not None:
                    if esc_rpm_imbalance_pct is None:
                        if not esc_stale_added:
                            health_reasons.append("esc_telemetry_stale")
                            esc_stale_added = True
                    elif (
                        not is_finite(esc_rpm_imbalance_pct)
                        or float(esc_rpm_imbalance_pct) < 0.0
                        or float(esc_rpm_imbalance_pct)
                        > self.max_esc_rpm_imbalance_pct + edge_tol
                    ):
                        health_reasons.append("esc_rpm_imbalance_high")
                if self.max_esc_temp_c is not None:
                    if esc_max_temp_c is None:
                        if not esc_stale_added:
                            health_reasons.append("esc_telemetry_stale")
                            esc_stale_added = True
                    elif (
                        not is_finite(esc_max_temp_c)
                        or float(esc_max_temp_c) < 0.0
                        or float(esc_max_temp_c) > self.max_esc_temp_c + edge_tol
                    ):
                        health_reasons.append("esc_temp_high")

    def _apply_envelope_and_proximity_clamps(
        self,
        command: Command,
        pose: Pose,
        altitude_m: float,
        *,
        dt: float | None,
        max_speed_mps: float | None,
        max_climb_mps: float | None,
        max_yaw_rate_dps: float | None,
        forward_obstacle_m: float | None,
        obstacle_telemetry_stale: bool,
        ground_clearance_m: float | None,
        ground_clearance_stale: bool,
    ) -> tuple[Command, tuple[str, ...]]:
        edge_tol = _safety_geometry._EDGE_TOL
        reasons: list[str] = []
        yaw = max(-1.0, min(1.0, float(command.yaw)))
        forward = max(-1.0, min(1.0, float(command.forward)))
        climb = max(-1.0, min(1.0, float(command.climb)))
        if yaw != command.yaw or forward != command.forward or climb != command.climb:
            reasons.append("command_out_of_range")

        env = self.envelope
        move_heading_deg = (
            pose.heading_deg + yaw * max_yaw_rate_dps * dt
            if dt is not None and max_yaw_rate_dps is not None
            else pose.heading_deg
        )
        h = math.radians(move_heading_deg)
        sign = 1.0 if forward > 0.0 else (-1.0 if forward < 0.0 else 0.0)
        ux = sign * math.sin(h)
        uy = sign * math.cos(h)

        step_aware_horiz = dt is not None and max_speed_mps is not None
        forward, horiz_reasons = _safety_geometry._clamp_horizontal_geofence(
            env,
            pose.east,
            pose.north,
            ux,
            uy,
            forward,
            lookahead_m=self.lookahead_m,
            dt=dt,
            max_speed_mps=max_speed_mps,
        )
        reasons.extend(horiz_reasons)

        # Forward obstacle proximity braking (blocks approach only; permits backing away & turning)
        if self.min_obstacle_distance_m is not None and forward > 0.0:
            if obstacle_telemetry_stale:
                forward = 0.0
                reasons.append("obstacle_telemetry_stale")
            elif forward_obstacle_m is not None:
                if forward_obstacle_m <= self.min_obstacle_distance_m + edge_tol:
                    forward = 0.0
                    reasons.append("obstacle_proximity")
                elif step_aware_horiz:
                    assert max_speed_mps is not None and dt is not None
                    step_scale = max_speed_mps * dt
                    clearance = forward_obstacle_m - self.min_obstacle_distance_m
                    if forward * step_scale > clearance + edge_tol:
                        forward = (
                            0.0 if clearance <= edge_tol else min(forward, clearance / step_scale)
                        )
                        reasons.append("obstacle_proximity")
                else:
                    min_probe = min(0.25, self.lookahead_m)
                    probe_dist = max(min_probe, forward * self.lookahead_m)
                    if forward_obstacle_m - probe_dist < self.min_obstacle_distance_m - edge_tol:
                        forward = 0.0
                        reasons.append("obstacle_proximity")

        # Altitude ceiling and floor (still permit recovery climb/descent back inside bounds)
        climb, alt_reasons = _safety_geometry._clamp_altitude_bounds(
            env,
            altitude_m,
            climb,
            dt=dt,
            max_climb_mps=max_climb_mps,
        )
        reasons.extend(alt_reasons)

        # Downward rangefinder AGL clearance floor (blocks descent only; permits climb)
        if self.min_ground_clearance_m is not None and climb < 0.0:
            if ground_clearance_stale or ground_clearance_m is None or ground_clearance_m < 0.0:
                climb = 0.0
                reasons.append("ground_clearance_stale")
            elif dt is not None and max_climb_mps is not None:
                climb_scale = max_climb_mps * dt
                if ground_clearance_m <= self.min_ground_clearance_m + edge_tol:
                    climb = 0.0
                    reasons.append("ground_clearance_floor")
                elif (
                    ground_clearance_m + climb * climb_scale
                    < self.min_ground_clearance_m - edge_tol
                ):
                    climb = -max(
                        0.0, (ground_clearance_m - self.min_ground_clearance_m) / climb_scale
                    )
                    reasons.append("ground_clearance_floor")
            elif ground_clearance_m <= self.min_ground_clearance_m + edge_tol:
                climb = 0.0
                reasons.append("ground_clearance_floor")

        return Command(yaw=yaw, forward=forward, climb=climb), tuple(reasons)

    def filter(
        self,
        command: Command,
        pose: Pose,
        altitude_m: float,
        manual_kill: bool,
        *,
        kill_reason: str | None = None,
        dt: float | None = None,
        max_speed_mps: float | None = None,
        max_climb_mps: float | None = None,
        max_yaw_rate_dps: float | None = None,
        request_return_home: bool = False,
        mode: Mode | None = None,
        autopilot_non_guided: bool = False,
        gps_unhealthy: bool = False,
        battery_low: bool = False,
        battery_telemetry_stale: bool = False,
        autopilot_fence_breached: bool = False,
        fence_status_stale: bool = False,
        forward_obstacle_m: float | None = None,
        obstacle_telemetry_stale: bool = False,
        ground_clearance_m: float | None = None,
        ground_clearance_stale: bool = False,
        tilt_deg: float | None = None,
        attitude_telemetry_stale: bool = False,
        ekf_unhealthy: bool = False,
        ekf_telemetry_stale: bool = False,
        ekf_variance: float | None = None,
        battery_status_unhealthy: bool = False,
        battery_status_stale: bool = False,
        battery_remaining_pct: int | None = None,
        vibration_mps2: float | None = None,
        vibration_telemetry_stale: bool = False,
        gps_telemetry_stale: bool = False,
        gps_satellites: int | None = None,
        gps_hdop: float | None = None,
        gps_h_acc_m: float | None = None,
        board_voltage_v: float | None = None,
        power_status_stale: bool = False,
        servo_outputs_us: Sequence[int] | None = None,
        servo_output_stale: bool = False,
        firmware_capabilities: int | None = None,
        system_time_rollback_ms: int | None = None,
        system_time_rollback_count: int = 0,
        system_time_stale: bool = False,
        sensor_health_mask: int | None = None,
        sys_status_stale: bool = False,
        rc_channels_us: Mapping[int, int | None] | Sequence[int | None] | None = None,
        rc_channels_stale: bool = False,
        ahrs_error_rp: float | None = None,
        ahrs_stale: bool = False,
        attitude_target_thrust: float | None = None,
        attitude_target_stale: bool = False,
        attitude_tracking_error_deg: float | None = None,
        attitude_tracking_stale: bool = False,
        imu_accel_g: float | None = None,
        scaled_imu_stale: bool = False,
        imu_disagreement_g: float | None = None,
        imu_redundancy_stale: bool = False,
        baro_discrepancy_hpa: float | None = None,
        baro_redundancy_stale: bool = False,
        esc_max_rpm: int | float | None = None,
        esc_rpm_imbalance_pct: float | None = None,
        esc_max_temp_c: int | float | None = None,
        esc_telemetry_stale: bool = False,
        timestamp_s: float | None = None,
    ) -> SafeCommand:
        """Filter one normalized command against manual kill, geofence, and altitude bounds.

        `kill_reason` (`rc`, `rc_invalid`, `stale`) selects the latch reason; a
        missing reason is reported as `manual_kill_latched`, the existing default.
        When optional step limits (`dt`, `max_speed_mps`, `max_climb_mps`, and optionally
        `max_yaw_rate_dps`) are supplied, `forward` and `climb` are clamped proportionally
        so the next kinematic step stays within the geofence and altitude bounds.
        When opt-in `escalate_return_home=True` is configured, `request_return_home=True`
        or `mode=Mode.RETURN_HOME_REQUESTED` latches mission escalation (RTL or LAND per
        `escalate_action`) and zeroes commands. Opt-in `require_gps_3d_fix=True` (with
        optional `escalate_on_gps_loss=True` latching LAND), `require_ekf_healthy=True` /
        `max_ekf_variance` (with optional `escalate_on_ekf_unhealthy=True` latching LAND),
        `min_battery_voltage_v`, `require_battery_ok=True`, `min_battery_remaining_pct`,
        `max_vibration_mps2`, `max_tilt_deg`, and `suppress_on_fence_breach=True` fail
        closed to zero commands on unhealthy or stale telemetry or active autopilot fence
        breach. Opt-in `min_obstacle_distance_m` clamps forward approach while permitting
        backing away and turning, and `min_ground_clearance_m` clamps downward descent
        while permitting climb. When opt-in `suppress_non_guided=True` is configured,
        `autopilot_non_guided=True` suppresses non-zero commands to zero. Manual kill
        always takes highest priority, followed by LAND escalation, then RTL escalation.
        """
        self._validate_filter_inputs(
            mode=mode,
            bool_flags=(
                ("request_return_home", request_return_home),
                ("autopilot_non_guided", autopilot_non_guided),
                ("gps_unhealthy", gps_unhealthy),
                ("battery_low", battery_low),
                ("battery_telemetry_stale", battery_telemetry_stale),
                ("autopilot_fence_breached", autopilot_fence_breached),
                ("fence_status_stale", fence_status_stale),
                ("obstacle_telemetry_stale", obstacle_telemetry_stale),
                ("ground_clearance_stale", ground_clearance_stale),
                ("attitude_telemetry_stale", attitude_telemetry_stale),
                ("ekf_unhealthy", ekf_unhealthy),
                ("ekf_telemetry_stale", ekf_telemetry_stale),
                ("battery_status_unhealthy", battery_status_unhealthy),
                ("battery_status_stale", battery_status_stale),
                ("vibration_telemetry_stale", vibration_telemetry_stale),
                ("gps_telemetry_stale", gps_telemetry_stale),
                ("power_status_stale", power_status_stale),
                ("servo_output_stale", servo_output_stale),
                ("system_time_stale", system_time_stale),
                ("sys_status_stale", sys_status_stale),
                ("rc_channels_stale", rc_channels_stale),
                ("ahrs_stale", ahrs_stale),
                ("attitude_target_stale", attitude_target_stale),
                ("attitude_tracking_stale", attitude_tracking_stale),
                ("scaled_imu_stale", scaled_imu_stale),
                ("imu_redundancy_stale", imu_redundancy_stale),
                ("baro_redundancy_stale", baro_redundancy_stale),
                ("esc_telemetry_stale", esc_telemetry_stale),
            ),
            servo_outputs_us=servo_outputs_us,
            firmware_capabilities=firmware_capabilities,
            sensor_health_mask=sensor_health_mask,
            rc_channels_us=rc_channels_us,
            optional_numbers=(
                ("ahrs_error_rp", ahrs_error_rp),
                ("attitude_target_thrust", attitude_target_thrust),
                ("attitude_tracking_error_deg", attitude_tracking_error_deg),
                ("imu_accel_g", imu_accel_g),
                ("imu_disagreement_g", imu_disagreement_g),
                ("baro_discrepancy_hpa", baro_discrepancy_hpa),
                ("esc_max_rpm", esc_max_rpm),
                ("esc_rpm_imbalance_pct", esc_rpm_imbalance_pct),
                ("esc_max_temp_c", esc_max_temp_c),
                ("forward_obstacle_m", forward_obstacle_m),
                ("ground_clearance_m", ground_clearance_m),
                ("tilt_deg", tilt_deg),
                ("ekf_variance", ekf_variance),
                ("vibration_mps2", vibration_mps2),
                ("gps_hdop", gps_hdop),
                ("gps_h_acc_m", gps_h_acc_m),
                ("board_voltage_v", board_voltage_v),
                ("timestamp_s", timestamp_s),
            ),
            system_time_rollback_ms=system_time_rollback_ms,
            system_time_rollback_count=system_time_rollback_count,
            battery_remaining_pct=battery_remaining_pct,
            gps_satellites=gps_satellites,
        )

        if manual_kill:
            self._latch_kill(kill_reason)
        if self._kill_latched:
            return self._record_decision(
                _safety_audit.SafeCommand(
                    command=Command(0.0, 0.0, 0.0),
                    clamped=True,
                    kill_latched=True,
                    reasons=(self._kill_cause or "manual_kill_latched",),
                ),
                command=command,
                pose=pose,
                altitude_m=altitude_m,
                timestamp_s=timestamp_s,
            )

        (
            ekf_gate_enabled,
            ekf_stale_hit,
            ekf_unhealthy_hit,
            ekf_var_hit,
            escalated_safe,
        ) = self._evaluate_escalation_latch(
            request_return_home=request_return_home,
            mode=mode,
            gps_unhealthy=gps_unhealthy,
            ekf_unhealthy=ekf_unhealthy,
            ekf_telemetry_stale=ekf_telemetry_stale,
            ekf_variance=ekf_variance,
            autopilot_non_guided=autopilot_non_guided,
        )
        if escalated_safe is not None:
            return self._record_decision(
                escalated_safe,
                command=command,
                pose=pose,
                altitude_m=altitude_m,
                timestamp_s=timestamp_s,
            )

        if self._has_non_finite_filter_inputs(
            command=command,
            pose=pose,
            altitude_m=altitude_m,
            optional_limits=(
                dt,
                max_speed_mps,
                max_climb_mps,
                max_yaw_rate_dps,
                forward_obstacle_m,
                ground_clearance_m,
                tilt_deg,
                ekf_variance,
                vibration_mps2,
                gps_hdop,
                gps_h_acc_m,
                board_voltage_v,
                timestamp_s,
            ),
            gated_telemetry_checks=(
                (self.max_ahrs_error_rp, ahrs_error_rp),
                (self.max_attitude_target_thrust, attitude_target_thrust),
                (self.max_attitude_tracking_error_deg, attitude_tracking_error_deg),
                (self.max_imu_accel_g, imu_accel_g),
                (self.max_imu_disagreement_g, imu_disagreement_g),
                (self.max_baro_discrepancy_hpa, baro_discrepancy_hpa),
                (self.max_esc_rpm, esc_max_rpm),
                (self.max_esc_rpm_imbalance_pct, esc_rpm_imbalance_pct),
                (self.max_esc_temp_c, esc_max_temp_c),
            ),
        ):
            return self._record_decision(
                _safety_audit.SafeCommand(
                    command=Command(0.0, 0.0, 0.0),
                    clamped=True,
                    kill_latched=False,
                    reasons=("non_finite_input",),
                ),
                command=command,
                pose=pose,
                altitude_m=altitude_m,
                timestamp_s=timestamp_s,
            )
        for name, val in (
            ("dt", dt),
            ("max_speed_mps", max_speed_mps),
            ("max_climb_mps", max_climb_mps),
            ("max_yaw_rate_dps", max_yaw_rate_dps),
        ):
            if val is not None and val <= 0.0:
                raise ValueError(f"{name} must be finite and positive")

        health_reasons: list[str] = []
        self._collect_core_health_reasons(
            health_reasons,
            gps_unhealthy=gps_unhealthy,
            battery_low=battery_low,
            battery_telemetry_stale=battery_telemetry_stale,
            tilt_deg=tilt_deg,
            attitude_telemetry_stale=attitude_telemetry_stale,
            autopilot_fence_breached=autopilot_fence_breached,
            fence_status_stale=fence_status_stale,
            ekf_gate_enabled=ekf_gate_enabled,
            ekf_stale_hit=ekf_stale_hit,
            ekf_unhealthy_hit=ekf_unhealthy_hit,
            ekf_var_hit=ekf_var_hit,
        )
        self._collect_power_gps_system_reasons(
            health_reasons,
            battery_status_unhealthy=battery_status_unhealthy,
            battery_status_stale=battery_status_stale,
            battery_remaining_pct=battery_remaining_pct,
            vibration_mps2=vibration_mps2,
            vibration_telemetry_stale=vibration_telemetry_stale,
            gps_telemetry_stale=gps_telemetry_stale,
            gps_satellites=gps_satellites,
            gps_hdop=gps_hdop,
            gps_h_acc_m=gps_h_acc_m,
            board_voltage_v=board_voltage_v,
            power_status_stale=power_status_stale,
            servo_outputs_us=servo_outputs_us,
            servo_output_stale=servo_output_stale,
            firmware_capabilities=firmware_capabilities,
            system_time_rollback_ms=system_time_rollback_ms,
            system_time_rollback_count=system_time_rollback_count,
            system_time_stale=system_time_stale,
            sensor_health_mask=sensor_health_mask,
            sys_status_stale=sys_status_stale,
            rc_channels_us=rc_channels_us,
            rc_channels_stale=rc_channels_stale,
        )
        self._collect_attitude_imu_esc_reasons(
            health_reasons,
            ahrs_error_rp=ahrs_error_rp,
            ahrs_stale=ahrs_stale,
            attitude_target_thrust=attitude_target_thrust,
            attitude_target_stale=attitude_target_stale,
            attitude_tracking_error_deg=attitude_tracking_error_deg,
            attitude_tracking_stale=attitude_tracking_stale,
            imu_accel_g=imu_accel_g,
            scaled_imu_stale=scaled_imu_stale,
            imu_disagreement_g=imu_disagreement_g,
            imu_redundancy_stale=imu_redundancy_stale,
            baro_discrepancy_hpa=baro_discrepancy_hpa,
            baro_redundancy_stale=baro_redundancy_stale,
            esc_max_rpm=esc_max_rpm,
            esc_rpm_imbalance_pct=esc_rpm_imbalance_pct,
            esc_max_temp_c=esc_max_temp_c,
            esc_telemetry_stale=esc_telemetry_stale,
        )
        if health_reasons:
            if self.suppress_non_guided and autopilot_non_guided:
                health_reasons.append("autopilot_non_guided")
            return self._record_decision(
                _safety_audit.SafeCommand(
                    command=Command(0.0, 0.0, 0.0),
                    clamped=True,
                    kill_latched=False,
                    reasons=tuple(health_reasons),
                ),
                command=command,
                pose=pose,
                altitude_m=altitude_m,
                timestamp_s=timestamp_s,
            )

        if self.suppress_non_guided and autopilot_non_guided:
            if command.yaw != 0.0 or command.forward != 0.0 or command.climb != 0.0:
                return self._record_decision(
                    _safety_audit.SafeCommand(
                        command=Command(0.0, 0.0, 0.0),
                        clamped=True,
                        kill_latched=False,
                        reasons=("autopilot_non_guided",),
                    ),
                    command=command,
                    pose=pose,
                    altitude_m=altitude_m,
                    timestamp_s=timestamp_s,
                )
            return self._record_decision(
                _safety_audit.SafeCommand(
                    command=Command(0.0, 0.0, 0.0),
                    clamped=False,
                    kill_latched=False,
                    reasons=(),
                ),
                command=command,
                pose=pose,
                altitude_m=altitude_m,
                timestamp_s=timestamp_s,
            )

        safe_cmd, reasons = self._apply_envelope_and_proximity_clamps(
            command,
            pose,
            altitude_m,
            dt=dt,
            max_speed_mps=max_speed_mps,
            max_climb_mps=max_climb_mps,
            max_yaw_rate_dps=max_yaw_rate_dps,
            forward_obstacle_m=forward_obstacle_m,
            obstacle_telemetry_stale=obstacle_telemetry_stale,
            ground_clearance_m=ground_clearance_m,
            ground_clearance_stale=ground_clearance_stale,
        )
        return self._record_decision(
            _safety_audit.SafeCommand(
                command=safe_cmd,
                clamped=bool(reasons),
                kill_latched=False,
                reasons=reasons,
            ),
            command=command,
            pose=pose,
            altitude_m=altitude_m,
            timestamp_s=timestamp_s,
        )

    # ---- step_adapter() decomposed private telemetry-polling helpers ----

    def _poll_and_step_clock(
        self,
        adapter: AutopilotAdapter,
        *,
        now: float | None,
        dt: float | None,
        max_speed_mps: float | None,
        max_climb_mps: float | None,
        max_yaw_rate_dps: float | None,
    ) -> tuple[float | None, str | None, float | None, float | None, float | None, float | None]:
        is_finite = _safety_geometry._is_finite_number
        if now is not None:
            if isinstance(now, bool) or not isinstance(now, (int, float)):
                raise ValueError("now must be finite")
            try:
                now_f = float(now)
            except OverflowError as exc:
                raise ValueError("now must be finite") from exc
            # Preserve the pre-existing non-finite float fallback contract
            # (do not poison _last_step_s on NaN/inf readings).
            current: float | None = now_f if math.isfinite(now_f) else None
        else:
            current = None
            clock = getattr(adapter, "now", None)
            if callable(clock):
                raw_clock = clock()
                if is_finite(raw_clock):
                    current = float(raw_clock)
        poll = getattr(adapter, "poll", None)
        if callable(poll):
            if current is not None and _accepts_kwarg(poll, "now"):
                poll(now=current)
            else:
                poll()
        reason_getter = getattr(adapter, "kill_reason", None)
        if callable(reason_getter):
            kill_reason = (
                reason_getter(now=current)
                if current is not None and _accepts_kwarg(reason_getter, "now")
                else reason_getter()
            )
        else:
            kill_reason = None
        step = dt
        if step is None and current is not None and self._last_step_s is not None:
            delta = current - self._last_step_s
            if delta > 0.0:
                step = delta
        if current is not None:
            self._last_step_s = current

        speed = max_speed_mps if max_speed_mps is not None else getattr(adapter, "hover_speed_mps", None)
        climb = max_climb_mps if max_climb_mps is not None else getattr(adapter, "climb_speed_mps", None)
        yaw_rate = (
            max_yaw_rate_dps if max_yaw_rate_dps is not None else getattr(adapter, "yaw_rate_dps", None)
        )
        return current, kill_reason, step, speed, climb, yaw_rate

    def _read_nav_proximity_telemetry(
        self,
        adapter: AutopilotAdapter,
        current: float | None,
        forward_obstacle_m: float | None,
    ) -> dict[str, Any]:
        is_finite = _safety_geometry._is_finite_number

        autopilot_non_guided = False
        if self.suppress_non_guided:
            ap_getter = getattr(adapter, "autopilot_state", None)
            ap_state = ap_getter() if callable(ap_getter) else None
            if ap_state is None:
                autopilot_non_guided = True
            else:
                fresh_getter = getattr(adapter, "autopilot_state_fresh", None)
                ap_fresh = _call_with_optional_now(fresh_getter, current) if callable(fresh_getter) else True
                if not ap_fresh or ap_state.custom_mode != self.guided_custom_mode:
                    autopilot_non_guided = True

        gps_unhealthy = False
        if self.require_gps_3d_fix:
            gps_getter = getattr(adapter, "gps_raw", None)
            gps = gps_getter() if callable(gps_getter) else None
            if gps is None:
                gps_unhealthy = True
            else:
                gps_fresh_getter = getattr(adapter, "gps_raw_fresh", None)
                if callable(gps_fresh_getter):
                    gps_fresh = (
                        gps_fresh_getter(current) if current is not None else gps_fresh_getter()
                    )
                else:
                    gps_fresh = True
                if not gps_fresh or getattr(gps, "has_3d_fix", False) is not True:
                    gps_unhealthy = True

        autopilot_fence_breached = False
        fence_status_stale = False
        if self.suppress_on_fence_breach:
            fs_getter = getattr(adapter, "fence_status", None)
            fs = fs_getter() if callable(fs_getter) else None
            if fs is None:
                fence_status_stale = True
            else:
                breach_val = getattr(fs, "breach_status", None)
                fs_fresh_getter = getattr(adapter, "fence_status_fresh", None)
                if callable(fs_fresh_getter):
                    fs_fresh = (
                        fs_fresh_getter(current) if current is not None else fs_fresh_getter()
                    )
                else:
                    fs_fresh = True
                if isinstance(breach_val, bool) or not isinstance(breach_val, int):
                    fence_status_stale = True
                elif breach_val != 0:
                    autopilot_fence_breached = True
                elif fs_fresh is not True:
                    fence_status_stale = True

        obs_dist = forward_obstacle_m
        obstacle_telemetry_stale = False
        if self.min_obstacle_distance_m is not None and obs_dist is None:
            ds_getter = getattr(adapter, "distance_sensor", None)
            ds = None
            if callable(ds_getter):
                try:
                    ds = ds_getter(0)
                except TypeError:
                    ds = None
            if ds is not None:
                ds_fresh_getter = getattr(adapter, "distance_sensor_fresh", None)
                if callable(ds_fresh_getter):
                    ds_fresh = (
                        ds_fresh_getter(0, current)
                        if current is not None
                        else ds_fresh_getter(0)
                    )
                else:
                    ds_fresh = True
                min_cm = getattr(ds, "min_distance_cm", None)
                max_cm = getattr(ds, "max_distance_cm", None)
                cur_cm = getattr(ds, "current_distance_cm", None)
                if (
                    ds_fresh is not True
                    or isinstance(min_cm, bool)
                    or isinstance(max_cm, bool)
                    or isinstance(cur_cm, bool)
                    or not isinstance(min_cm, int)
                    or not isinstance(max_cm, int)
                    or not isinstance(cur_cm, int)
                    or max_cm <= 0
                    or min_cm < 0
                    or min_cm > max_cm
                    or cur_cm < 0
                    or cur_cm == 0xFFFF
                ):
                    obstacle_telemetry_stale = True
                elif cur_cm < min_cm:
                    # Obstacle inside the sensor's minimum range dead zone: fail closed.
                    obs_dist = 0.0
                elif cur_cm <= max_cm:
                    obs_dist = cur_cm / 100.0
                else:
                    # Fresh out-of-range-high reading (< 0xFFFF): nearest unseen obstacle
                    # is at least max_distance_cm away; passes when sensor range exceeds
                    # min_obstacle_distance_m + step, and fails closed if range is too short.
                    obs_dist = max_cm / 100.0
            else:
                obs_getter = getattr(adapter, "forward_obstacle_m", None)
                raw_obs = None
                if callable(obs_getter):
                    raw_obs = obs_getter(current) if current is not None else obs_getter()
                if raw_obs is None:
                    obstacle_telemetry_stale = True
                elif (
                    isinstance(raw_obs, bool)
                    or not isinstance(raw_obs, (int, float))
                    or not math.isfinite(raw_obs)
                    or raw_obs < 0.0
                ):
                    obs_dist = 0.0
                else:
                    obs_dist = float(raw_obs)

        ground_clearance_m: float | None = None
        ground_clearance_stale = False
        if self.min_ground_clearance_m is not None:
            rng_getter = getattr(adapter, "downward_range_m", None)
            raw_rng = None
            if callable(rng_getter):
                raw_rng = rng_getter(current) if current is not None else rng_getter()
            if (
                raw_rng is None
                or isinstance(raw_rng, bool)
                or not isinstance(raw_rng, (int, float))
                or not math.isfinite(raw_rng)
                or raw_rng < 0.0
            ):
                ground_clearance_stale = True
            else:
                ground_clearance_m = float(raw_rng)

        ekf_unhealthy = False
        ekf_telemetry_stale = False
        ekf_variance: float | None = None
        if self.require_ekf_healthy or self.max_ekf_variance is not None:
            ekf_getter = getattr(adapter, "ekf_status", None)
            ekf = ekf_getter() if callable(ekf_getter) else None
            if ekf is None:
                ekf_telemetry_stale = True
            else:
                ekf_fresh_getter = getattr(adapter, "ekf_status_fresh", None)
                ekf_fresh = (
                    _call_health_fresh(ekf_fresh_getter, current)
                    if callable(ekf_fresh_getter)
                    else True
                )
                if ekf_fresh is not True:
                    ekf_telemetry_stale = True
                else:
                    if self.require_ekf_healthy and getattr(ekf, "is_healthy", False) is not True:
                        ekf_unhealthy = True
                    if self.max_ekf_variance is not None:
                        raw_var = getattr(ekf, "max_variance", None)
                        if not is_finite(raw_var) or float(raw_var) < 0.0:
                            ekf_telemetry_stale = True
                        else:
                            ekf_variance = float(raw_var)

        gps_telemetry_stale = False
        gps_satellites: int | None = None
        gps_hdop: float | None = None
        gps_h_acc_m: float | None = None
        if (
            self.min_gps_satellites is not None
            or self.max_gps_hdop is not None
            or self.max_gps_h_acc_m is not None
        ):
            gps_getter = getattr(adapter, "gps_raw", None)
            gps = gps_getter() if callable(gps_getter) else None
            if gps is None:
                gps_telemetry_stale = True
            else:
                gps_fresh_getter = getattr(adapter, "gps_raw_fresh", None)
                gps_fresh = (
                    _call_health_fresh(gps_fresh_getter, current)
                    if callable(gps_fresh_getter)
                    else True
                )
                if gps_fresh is not True:
                    gps_telemetry_stale = True
                else:
                    if self.min_gps_satellites is not None:
                        raw_sats = getattr(gps, "satellites_visible", None)
                        if not isinstance(raw_sats, bool) and isinstance(raw_sats, int):
                            gps_satellites = raw_sats
                    if self.max_gps_hdop is not None:
                        raw_hdop = getattr(gps, "eph_m", None)
                        if is_finite(raw_hdop):
                            gps_hdop = float(raw_hdop)
                    if self.max_gps_h_acc_m is not None:
                        raw_hacc = getattr(gps, "h_acc_m", None)
                        if is_finite(raw_hacc) and float(raw_hacc) > 0.0:
                            gps_h_acc_m = float(raw_hacc)

        return {
            "autopilot_non_guided": autopilot_non_guided,
            "gps_unhealthy": gps_unhealthy,
            "autopilot_fence_breached": autopilot_fence_breached,
            "fence_status_stale": fence_status_stale,
            "forward_obstacle_m": obs_dist,
            "obstacle_telemetry_stale": obstacle_telemetry_stale,
            "ground_clearance_m": ground_clearance_m,
            "ground_clearance_stale": ground_clearance_stale,
            "ekf_unhealthy": ekf_unhealthy,
            "ekf_telemetry_stale": ekf_telemetry_stale,
            "ekf_variance": ekf_variance,
            "gps_telemetry_stale": gps_telemetry_stale,
            "gps_satellites": gps_satellites,
            "gps_hdop": gps_hdop,
            "gps_h_acc_m": gps_h_acc_m,
        }

    def _read_power_system_esc_telemetry(
        self,
        adapter: AutopilotAdapter,
        current: float | None,
    ) -> dict[str, Any]:
        is_finite = _safety_geometry._is_finite_number

        battery_low = False
        battery_telemetry_stale = False
        if self.min_battery_voltage_v is not None:
            ss_getter = getattr(adapter, "sys_status", None)
            ss = ss_getter() if callable(ss_getter) else None
            if ss is None:
                battery_telemetry_stale = True
            else:
                ss_fresh_getter = getattr(adapter, "sys_status_fresh", None)
                if callable(ss_fresh_getter):
                    ss_fresh = (
                        ss_fresh_getter(current) if current is not None else ss_fresh_getter()
                    )
                else:
                    ss_fresh = True
                volts = getattr(ss, "voltage_battery_v", None)
                if (
                    not ss_fresh
                    or volts is None
                    or isinstance(volts, bool)
                    or not isinstance(volts, (int, float))
                    or not math.isfinite(volts)
                ):
                    battery_telemetry_stale = True
                elif volts < self.min_battery_voltage_v:
                    battery_low = True

        battery_status_unhealthy = False
        battery_status_stale = False
        battery_remaining_pct: int | None = None
        if self.require_battery_ok or self.min_battery_remaining_pct is not None:
            bs_getter = getattr(adapter, "battery_status", None)
            bs = None
            if callable(bs_getter):
                try:
                    bs = bs_getter()
                except TypeError:
                    try:
                        bs = bs_getter(0)
                    except TypeError:
                        bs = None
            if bs is None:
                battery_status_stale = True
            else:
                bs_fresh_getter = getattr(adapter, "battery_status_fresh", None)
                bs_fresh = (
                    _call_health_fresh(bs_fresh_getter, current, fallback_pos_arg=0)
                    if callable(bs_fresh_getter)
                    else True
                )
                if bs_fresh is not True:
                    battery_status_stale = True
                else:
                    if self.require_battery_ok and getattr(bs, "is_healthy", False) is not True:
                        battery_status_unhealthy = True
                    if self.min_battery_remaining_pct is not None:
                        raw_rem = getattr(bs, "battery_remaining_pct", None)
                        if (
                            not isinstance(raw_rem, bool)
                            and isinstance(raw_rem, int)
                            and 0 <= raw_rem <= 100
                        ):
                            battery_remaining_pct = raw_rem

        vibration_mps2: float | None = None
        vibration_telemetry_stale = False
        if self.max_vibration_mps2 is not None:
            vib_getter = getattr(adapter, "vibration", None)
            vib = vib_getter() if callable(vib_getter) else None
            if vib is None:
                vibration_telemetry_stale = True
            else:
                vib_fresh_getter = getattr(adapter, "vibration_fresh", None)
                vib_fresh = (
                    _call_health_fresh(vib_fresh_getter, current)
                    if callable(vib_fresh_getter)
                    else True
                )
                raw_vib = getattr(vib, "max_vibration_mps2", None)
                if vib_fresh is not True or not is_finite(raw_vib) or float(raw_vib) < 0.0:
                    vibration_telemetry_stale = True
                else:
                    vibration_mps2 = float(raw_vib)

        board_voltage_v: float | None = None
        power_status_stale = False
        if self.min_board_voltage_v is not None:
            ps_getter = getattr(adapter, "power_status", None)
            ps = ps_getter() if callable(ps_getter) else None
            if ps is None:
                power_status_stale = True
            else:
                ps_fresh_getter = getattr(adapter, "power_status_fresh", None)
                ps_fresh = (
                    _call_health_fresh(ps_fresh_getter, current)
                    if callable(ps_fresh_getter)
                    else True
                )
                if ps_fresh is not True:
                    power_status_stale = True
                else:
                    raw_vcc = getattr(ps, "vcc_v", None)
                    if is_finite(raw_vcc) and float(raw_vcc) > 0.0:
                        board_voltage_v = float(raw_vcc)
                    else:
                        power_status_stale = True

        servo_outputs_us: tuple[int, ...] | None = None
        servo_output_stale = False
        if self.max_servo_saturation_us is not None:
            so_getter = getattr(adapter, "servo_output_raw", None)
            so = None
            if callable(so_getter):
                try:
                    so = so_getter()
                except TypeError:
                    try:
                        so = so_getter(0)
                    except TypeError:
                        so = None
            if so is None:
                servo_output_stale = True
            else:
                so_fresh_getter = getattr(adapter, "servo_output_raw_fresh", None)
                so_fresh = (
                    _call_health_fresh(so_fresh_getter, current, fallback_pos_arg=0)
                    if callable(so_fresh_getter)
                    else True
                )
                if so_fresh is not True:
                    servo_output_stale = True
                else:
                    raw_servos = getattr(so, "servos", None)
                    if (
                        isinstance(raw_servos, Sequence)
                        and not isinstance(raw_servos, (str, bytes, bytearray, memoryview))
                        and len(raw_servos) >= self.servo_motor_channels
                        and all(
                            not isinstance(v, bool) and isinstance(v, int)
                            for v in raw_servos[: self.servo_motor_channels]
                        )
                    ):
                        servo_outputs_us = tuple(raw_servos[: self.servo_motor_channels])
                    else:
                        servo_output_stale = True

        firmware_capabilities: int | None = None
        if self.require_firmware_capabilities is not None:
            av_getter = getattr(adapter, "autopilot_version", None)
            av = av_getter() if callable(av_getter) else None
            if av is not None:
                raw_caps = getattr(av, "capabilities", None)
                if not isinstance(raw_caps, bool) and isinstance(raw_caps, int) and raw_caps >= 0:
                    firmware_capabilities = raw_caps

        system_time_rollback_ms: int | None = None
        system_time_rollback_count = 0
        system_time_stale = False
        if self.max_system_time_rollback_ms is not None:
            st_getter = getattr(adapter, "system_time", None)
            st = st_getter() if callable(st_getter) else None
            if st is None:
                system_time_stale = True
            else:
                st_fresh_getter = getattr(adapter, "system_time_fresh", None)
                st_fresh = (
                    _call_health_fresh(st_fresh_getter, current)
                    if callable(st_fresh_getter)
                    else True
                )
                if st_fresh is not True:
                    system_time_stale = True
                else:
                    raw_rb = getattr(st, "max_rollback_ms", None)
                    raw_cnt = getattr(st, "rollback_count", None)
                    if (
                        not isinstance(raw_rb, bool)
                        and isinstance(raw_rb, int)
                        and raw_rb >= 0
                        and not isinstance(raw_cnt, bool)
                        and isinstance(raw_cnt, int)
                        and raw_cnt >= 0
                    ):
                        system_time_rollback_ms = raw_rb
                        system_time_rollback_count = raw_cnt
                    else:
                        system_time_stale = True

        sensor_health_mask: int | None = None
        sys_status_stale = False
        if self.require_sensor_health_mask is not None:
            ss_getter = getattr(adapter, "sys_status", None)
            ss = ss_getter() if callable(ss_getter) else None
            if ss is None:
                sys_status_stale = True
            else:
                ss_fresh_getter = getattr(adapter, "sys_status_fresh", None)
                ss_fresh = (
                    _call_with_optional_now(ss_fresh_getter, current) is True
                    if callable(ss_fresh_getter)
                    else True
                )
                if not ss_fresh:
                    sys_status_stale = True
                else:
                    sh_fn = getattr(ss, "sensor_healthy", None)
                    if callable(sh_fn):
                        all_bits_healthy = True
                        bit = 1
                        while bit <= self.require_sensor_health_mask:
                            if self.require_sensor_health_mask & bit:
                                if sh_fn(bit) is not True:
                                    all_bits_healthy = False
                                    break
                            bit <<= 1
                        sensor_health_mask = (
                            self.require_sensor_health_mask if all_bits_healthy else 0
                        )
                    else:
                        pres = getattr(ss, "onboard_control_sensors_present", None)
                        enab = getattr(ss, "onboard_control_sensors_enabled", None)
                        hlth = getattr(ss, "onboard_control_sensors_health", None)
                        if all(
                            not isinstance(v, bool) and isinstance(v, int) and 0 <= v <= 0xFFFFFFFF
                            for v in (pres, enab, hlth)
                        ):
                            sensor_health_mask = pres & enab & hlth
                        else:
                            sys_status_stale = True

        rc_channels_us: dict[int, int | None] | None = None
        rc_channels_stale = False
        if self.pilot_stick_deadband_us is not None:
            rc_getter = getattr(adapter, "rc_channels", None)
            rc_val = rc_getter() if callable(rc_getter) else None
            if rc_val is None:
                rc_channels_stale = True
            else:
                rc_fresh_getter = getattr(adapter, "rc_channels_fresh", None)
                rc_fresh = (
                    _call_health_fresh(rc_fresh_getter, current)
                    if callable(rc_fresh_getter)
                    else True
                )
                if rc_fresh is not True:
                    rc_channels_stale = True
                else:
                    pwm_fn = getattr(rc_val, "channel_pwm", None)
                    pwms: dict[int, int | None] = {}
                    if callable(pwm_fn):
                        for ch in self.pilot_stick_channels:
                            try:
                                raw_pwm = pwm_fn(ch)
                            except (ValueError, TypeError):
                                rc_channels_stale = True
                                break
                            if raw_pwm is not None and (
                                isinstance(raw_pwm, bool) or not isinstance(raw_pwm, int)
                            ):
                                rc_channels_stale = True
                                break
                            pwms[ch] = raw_pwm
                    else:
                        raw_chs = getattr(rc_val, "channels", None)
                        raw_cnt = getattr(rc_val, "chancount", 18)
                        if (
                            isinstance(raw_chs, Sequence)
                            and not isinstance(raw_chs, (str, bytes, bytearray, memoryview))
                            and not isinstance(raw_cnt, bool)
                            and isinstance(raw_cnt, int)
                        ):
                            for ch in self.pilot_stick_channels:
                                if ch > raw_cnt or ch > len(raw_chs):
                                    pwms[ch] = None
                                else:
                                    v = raw_chs[ch - 1]
                                    if isinstance(v, bool) or not isinstance(v, int):
                                        rc_channels_stale = True
                                        break
                                    pwms[ch] = None if v in (0, 0xFFFF) else v
                        else:
                            rc_channels_stale = True
                    if not rc_channels_stale:
                        rc_channels_us = pwms

        esc_max_rpm: float | None = None
        esc_rpm_imbalance_pct: float | None = None
        esc_max_temp_c: float | None = None
        esc_telemetry_stale = False
        if (
            self.max_esc_rpm is not None
            or self.max_esc_rpm_imbalance_pct is not None
            or self.max_esc_temp_c is not None
        ):
            esc_getter = getattr(adapter, "esc_telemetry_1_to_4", None)
            esc_val = esc_getter() if callable(esc_getter) else None
            if esc_val is None:
                esc_telemetry_stale = True
            else:
                esc_fresh_getter = getattr(adapter, "esc_telemetry_1_to_4_fresh", None)
                esc_fresh = (
                    _call_health_fresh(esc_fresh_getter, current)
                    if callable(esc_fresh_getter)
                    else True
                )
                if esc_fresh is not True:
                    esc_telemetry_stale = True
                else:
                    if self.max_esc_rpm is not None:
                        esc_max_rpm = _esc_channel_max(esc_val, "rpm", "max_rpm")
                    if self.max_esc_rpm_imbalance_pct is not None:
                        imb_fn = getattr(esc_val, "rpm_imbalance_pct", None)
                        if callable(imb_fn):
                            try:
                                raw_imb = imb_fn()
                            except TypeError:
                                raw_imb = None
                        else:
                            raw_imb = imb_fn
                        if is_finite(raw_imb):
                            esc_rpm_imbalance_pct = float(raw_imb)
                    if self.max_esc_temp_c is not None:
                        esc_max_temp_c = _esc_channel_max(esc_val, "temperature_c", "max_temp_c")

        return {
            "battery_low": battery_low,
            "battery_telemetry_stale": battery_telemetry_stale,
            "battery_status_unhealthy": battery_status_unhealthy,
            "battery_status_stale": battery_status_stale,
            "battery_remaining_pct": battery_remaining_pct,
            "vibration_mps2": vibration_mps2,
            "vibration_telemetry_stale": vibration_telemetry_stale,
            "board_voltage_v": board_voltage_v,
            "power_status_stale": power_status_stale,
            "servo_outputs_us": servo_outputs_us,
            "servo_output_stale": servo_output_stale,
            "firmware_capabilities": firmware_capabilities,
            "system_time_rollback_ms": system_time_rollback_ms,
            "system_time_rollback_count": system_time_rollback_count,
            "system_time_stale": system_time_stale,
            "sensor_health_mask": sensor_health_mask,
            "sys_status_stale": sys_status_stale,
            "rc_channels_us": rc_channels_us,
            "rc_channels_stale": rc_channels_stale,
            "esc_max_rpm": esc_max_rpm,
            "esc_rpm_imbalance_pct": esc_rpm_imbalance_pct,
            "esc_max_temp_c": esc_max_temp_c,
            "esc_telemetry_stale": esc_telemetry_stale,
        }

    def _read_attitude_imu_baro_telemetry(
        self,
        adapter: AutopilotAdapter,
        current: float | None,
    ) -> dict[str, Any]:
        is_finite = _safety_geometry._is_finite_number

        tilt_deg: float | None = None
        attitude_telemetry_stale = False
        if self.max_tilt_deg is not None:
            att_getter = getattr(adapter, "attitude", None)
            att = att_getter() if callable(att_getter) else None
            if att is None:
                attitude_telemetry_stale = True
            else:
                att_fresh_getter = getattr(adapter, "attitude_state_fresh", None)
                if not callable(att_fresh_getter):
                    att_fresh_getter = getattr(adapter, "attitude_fresh", None)
                if callable(att_fresh_getter):
                    att_fresh = (
                        att_fresh_getter(current) if current is not None else att_fresh_getter()
                    )
                else:
                    att_fresh = True
                raw_tilt = getattr(att, "total_tilt_deg", None)
                if raw_tilt is None:
                    raw_tilt = getattr(att, "max_tilt_deg", None)
                if (
                    att_fresh is not True
                    or raw_tilt is None
                    or isinstance(raw_tilt, bool)
                    or not isinstance(raw_tilt, (int, float))
                    or not math.isfinite(raw_tilt)
                    or raw_tilt < 0.0
                ):
                    attitude_telemetry_stale = True
                else:
                    tilt_deg = float(raw_tilt)

        ahrs_error_rp: float | None = None
        ahrs_stale = False
        if self.max_ahrs_error_rp is not None:
            ahrs_getter = getattr(adapter, "ahrs", None)
            ahrs_val = ahrs_getter() if callable(ahrs_getter) else None
            if ahrs_val is None:
                ahrs_stale = True
            else:
                ahrs_fresh_getter = getattr(adapter, "ahrs_fresh", None)
                ahrs_fresh = (
                    _call_health_fresh(ahrs_fresh_getter, current)
                    if callable(ahrs_fresh_getter)
                    else True
                )
                if ahrs_fresh is not True:
                    ahrs_stale = True
                else:
                    raw_err = getattr(ahrs_val, "error_rp", None)
                    if is_finite(raw_err):
                        ahrs_error_rp = float(raw_err)
                    else:
                        ahrs_stale = True

        attitude_target_thrust: float | None = None
        attitude_target_stale = False
        if self.max_attitude_target_thrust is not None:
            at_getter = getattr(adapter, "attitude_target", None)
            at_val = at_getter() if callable(at_getter) else None
            if at_val is None:
                attitude_target_stale = True
            else:
                at_fresh_getter = getattr(adapter, "attitude_target_fresh", None)
                at_fresh = (
                    _call_health_fresh(at_fresh_getter, current)
                    if callable(at_fresh_getter)
                    else True
                )
                if at_fresh is not True:
                    attitude_target_stale = True
                else:
                    raw_thrust = getattr(at_val, "thrust", None)
                    if is_finite(raw_thrust):
                        attitude_target_thrust = float(raw_thrust)
                    else:
                        attitude_target_stale = True

        attitude_tracking_error_deg: float | None = None
        attitude_tracking_stale = False
        if self.max_attitude_tracking_error_deg is not None:
            err_getter = getattr(adapter, "attitude_tracking_error_deg", None)
            if callable(err_getter):
                try:
                    raw_trk = (
                        err_getter(now=current)
                        if current is not None and _accepts_kwarg(err_getter, "now")
                        else err_getter()
                    )
                except TypeError:
                    raw_trk = None
                if is_finite(raw_trk):
                    attitude_tracking_error_deg = float(raw_trk)
                else:
                    attitude_tracking_stale = True
            else:
                att_getter = getattr(adapter, "attitude", None)
                at_getter = getattr(adapter, "attitude_target", None)
                att_val = att_getter() if callable(att_getter) else None
                at_val = at_getter() if callable(at_getter) else None
                if att_val is None or at_val is None:
                    attitude_tracking_stale = True
                else:
                    att_f_getter = getattr(adapter, "attitude_state_fresh", None) or getattr(
                        adapter, "attitude_fresh", None
                    )
                    at_f_getter = getattr(adapter, "attitude_target_fresh", None)
                    att_ok = (
                        _call_with_optional_now(att_f_getter, current) is True
                        if callable(att_f_getter)
                        else True
                    )
                    at_ok = (
                        _call_health_fresh(at_f_getter, current)
                        if callable(at_f_getter)
                        else True
                    )
                    if not (att_ok and at_ok):
                        attitude_tracking_stale = True
                    else:
                        r_deg = getattr(att_val, "roll_deg", None)
                        p_deg = getattr(att_val, "pitch_deg", None)
                        y_deg = getattr(att_val, "yaw_deg", None)
                        tgt_q = getattr(at_val, "q", None)
                        if (
                            is_finite(r_deg)
                            and is_finite(p_deg)
                            and is_finite(y_deg)
                            and tgt_q is not None
                        ):
                            computed_err = _bridge_attitude_tracking_error_deg(
                                math.radians(float(r_deg)),
                                math.radians(float(p_deg)),
                                math.radians(float(y_deg)),
                                tgt_q,
                            )
                            if computed_err is None:
                                attitude_tracking_stale = True
                            else:
                                attitude_tracking_error_deg = computed_err
                        else:
                            attitude_tracking_stale = True

        imu_accel_g: float | None = None
        scaled_imu_stale = False
        if self.max_imu_accel_g is not None:
            imu_getter = getattr(adapter, "scaled_imu", None)
            imu_val = imu_getter() if callable(imu_getter) else None
            if imu_val is None:
                scaled_imu_stale = True
            else:
                imu_fresh_getter = getattr(adapter, "scaled_imu_fresh", None)
                imu_fresh = (
                    _call_health_fresh(imu_fresh_getter, current)
                    if callable(imu_fresh_getter)
                    else True
                )
                if imu_fresh is not True:
                    scaled_imu_stale = True
                else:
                    raw_accel = getattr(imu_val, "accel_norm_g", None)
                    if is_finite(raw_accel):
                        imu_accel_g = float(raw_accel)
                    else:
                        scaled_imu_stale = True

        imu_disagreement_g: float | None = None
        imu_redundancy_stale = False
        if self.max_imu_disagreement_g is not None:
            dis_getter = getattr(adapter, "imu_disagreement_g", None)
            if callable(dis_getter):
                try:
                    raw_dis = (
                        dis_getter(now=current)
                        if current is not None and _accepts_kwarg(dis_getter, "now")
                        else dis_getter()
                    )
                except TypeError:
                    raw_dis = None
                if is_finite(raw_dis):
                    imu_disagreement_g = float(raw_dis)
                else:
                    imu_redundancy_stale = True
            else:
                imu1_g = getattr(adapter, "scaled_imu", None)
                imu2_g = getattr(adapter, "scaled_imu2", None)
                imu1_v = imu1_g() if callable(imu1_g) else None
                imu2_v = imu2_g() if callable(imu2_g) else None
                if imu1_v is None or imu2_v is None:
                    imu_redundancy_stale = True
                else:
                    imu1_f = getattr(adapter, "scaled_imu_fresh", None)
                    imu2_f = getattr(adapter, "scaled_imu2_fresh", None)
                    ok1 = _call_health_fresh(imu1_f, current) if callable(imu1_f) else True
                    ok2 = _call_health_fresh(imu2_f, current) if callable(imu2_f) else True
                    if not (ok1 and ok2):
                        imu_redundancy_stale = True
                    else:
                        comp = _bridge_imu_disagreement_g(imu1_v, imu2_v)
                        if comp is None:
                            imu_redundancy_stale = True
                        else:
                            imu_disagreement_g = comp

        baro_discrepancy_hpa: float | None = None
        baro_redundancy_stale = False
        if self.max_baro_discrepancy_hpa is not None:
            bdis_getter = getattr(adapter, "baro_discrepancy_hpa", None)
            if callable(bdis_getter):
                try:
                    raw_bdis = (
                        bdis_getter(now=current)
                        if current is not None and _accepts_kwarg(bdis_getter, "now")
                        else bdis_getter()
                    )
                except TypeError:
                    raw_bdis = None
                if is_finite(raw_bdis):
                    baro_discrepancy_hpa = float(raw_bdis)
                else:
                    baro_redundancy_stale = True
            else:
                sp1_g = getattr(adapter, "scaled_pressure", None)
                sp2_g = getattr(adapter, "scaled_pressure2", None)
                sp1_v = sp1_g() if callable(sp1_g) else None
                sp2_v = sp2_g() if callable(sp2_g) else None
                if sp1_v is None or sp2_v is None:
                    baro_redundancy_stale = True
                else:
                    sp1_f = getattr(adapter, "scaled_pressure_fresh", None)
                    sp2_f = getattr(adapter, "scaled_pressure2_fresh", None)
                    ok1 = _call_health_fresh(sp1_f, current) if callable(sp1_f) else True
                    ok2 = _call_health_fresh(sp2_f, current) if callable(sp2_f) else True
                    if not (ok1 and ok2):
                        baro_redundancy_stale = True
                    else:
                        comp_b = _bridge_baro_discrepancy_hpa(sp1_v, sp2_v)
                        if comp_b is None:
                            baro_redundancy_stale = True
                        else:
                            baro_discrepancy_hpa = comp_b

        return {
            "tilt_deg": tilt_deg,
            "attitude_telemetry_stale": attitude_telemetry_stale,
            "ahrs_error_rp": ahrs_error_rp,
            "ahrs_stale": ahrs_stale,
            "attitude_target_thrust": attitude_target_thrust,
            "attitude_target_stale": attitude_target_stale,
            "attitude_tracking_error_deg": attitude_tracking_error_deg,
            "attitude_tracking_stale": attitude_tracking_stale,
            "imu_accel_g": imu_accel_g,
            "scaled_imu_stale": scaled_imu_stale,
            "imu_disagreement_g": imu_disagreement_g,
            "imu_redundancy_stale": imu_redundancy_stale,
            "baro_discrepancy_hpa": baro_discrepancy_hpa,
            "baro_redundancy_stale": baro_redundancy_stale,
        }

    def step_adapter(
        self,
        adapter: AutopilotAdapter,
        command: Command,
        *,
        now: float | None = None,
        dt: float | None = None,
        max_speed_mps: float | None = None,
        max_climb_mps: float | None = None,
        max_yaw_rate_dps: float | None = None,
        request_return_home: bool = False,
        mode: Mode | None = None,
        forward_obstacle_m: float | None = None,
    ) -> SafeCommand:
        """Drain, read state, filter `command`, and forward the safe command.

        Uses the adapter's `hover_speed_mps`/`climb_speed_mps`/`yaw_rate_dps` and
        a real elapsed step (adapter `now()` or an explicit `dt`) so geofence and
        altitude clipping predict with the same m/s scale that `send()` transmits.
        Fakes without polling or limits keep the old lookahead behavior.
        When opt-in `escalate_return_home=True` is enabled, triggers
        `adapter.request_return_to_launch()` (or `adapter.request_land()` when
        `escalate_action="land"`) once on `Mode.RETURN_HOME_REQUESTED` /
        `request_return_home=True` unless a kill or GPS-loss LAND is latched
        (retrying on a subsequent tick only if the local transmit failed with a
        transport error or raised before sending). When opt-in
        `require_gps_3d_fix=True` is enabled, fails closed to zero commands
        whenever `gps_raw()` is missing, stale, or lacks a 3D fix, and with
        `escalate_on_gps_loss=True` latches single-shot `adapter.request_land()`
        (outranking mission RTL). When opt-in `min_battery_voltage_v`,
        `max_tilt_deg`, or `suppress_on_fence_breach=True` is set, fails closed
        whenever the corresponding telemetry is missing/stale/invalid or violates
        its limit. When opt-in `min_obstacle_distance_m` or
        `min_ground_clearance_m` is set, clamps forward approach or downward
        descent respectively. When opt-in `suppress_non_guided=True` is enabled,
        fails closed by suppressing non-zero commands whenever the adapter does
        not report a fresh autopilot `custom_mode == guided_custom_mode`. When
        opt-in `require_ekf_healthy=True` or `max_ekf_variance` is set, fails
        closed on missing/stale/unhealthy `ekf_status()` or excess variance, and
        with `escalate_on_ekf_unhealthy=True` latches `adapter.request_land()`
        (outranking mission RTL and always outranked by `manual_kill`). When
        opt-in `require_battery_ok=True`, `min_battery_remaining_pct`, or
        `max_vibration_mps2` is set, fails closed whenever `battery_status()` or
        `vibration()` telemetry is missing, stale, unhealthy, below remaining %,
        or above the vibration limit.
        """
        current, kill_reason, step, speed, climb, yaw_rate = self._poll_and_step_clock(
            adapter,
            now=now,
            dt=dt,
            max_speed_mps=max_speed_mps,
            max_climb_mps=max_climb_mps,
            max_yaw_rate_dps=max_yaw_rate_dps,
        )
        telemetry_kwargs: dict[str, Any] = {}
        telemetry_kwargs.update(
            self._read_nav_proximity_telemetry(adapter, current, forward_obstacle_m)
        )
        telemetry_kwargs.update(self._read_power_system_esc_telemetry(adapter, current))
        telemetry_kwargs.update(self._read_attitude_imu_baro_telemetry(adapter, current))

        kill_getter = adapter.manual_kill_active
        manual_kill = (
            kill_getter(now=current)
            if current is not None and _accepts_kwarg(kill_getter, "now")
            else kill_getter()
        )
        safe = self.filter(
            command=command,
            pose=adapter.pose(),
            altitude_m=adapter.altitude_m(),
            manual_kill=manual_kill,
            kill_reason=kill_reason,
            dt=step,
            max_speed_mps=speed,
            max_climb_mps=climb,
            max_yaw_rate_dps=yaw_rate,
            request_return_home=request_return_home,
            mode=mode,
            timestamp_s=current,
            **telemetry_kwargs,
        )
        if self._land_requested and not safe.kill_latched:
            self._dispatch_escalation(
                adapter,
                cmd_id=MAV_CMD_NAV_LAND,
                sender_name="request_land",
                target_mode=self.land_custom_mode,
                current=current,
                step=step,
                is_land=True,
            )
        elif (
            self.escalate_return_home
            and self._rtl_requested
            and not self._land_requested
            and not safe.kill_latched
        ):
            is_land = self.escalate_action == "land"
            self._dispatch_escalation(
                adapter,
                cmd_id=MAV_CMD_NAV_LAND if is_land else MAV_CMD_NAV_RETURN_TO_LAUNCH,
                sender_name="request_land" if is_land else "request_return_to_launch",
                target_mode=self.land_custom_mode if is_land else self.rtl_custom_mode,
                current=current,
                step=step,
                is_land=is_land,
            )
        if current is not None and _accepts_kwarg(adapter.send, "now"):
            adapter.send(safe.command, now=current)
        else:
            adapter.send(safe.command)
        return safe

    def _check_escalation_confirmation(
        self,
        adapter: AutopilotAdapter,
        *,
        cmd_id: int,
        target_mode: int | None,
        current: float | None,
    ) -> tuple[bool, bool]:
        """Return `(confirmed, in_progress_fresh)` for the active escalation cycle."""
        is_finite = _safety_geometry._is_finite_number
        eps = _safety_geometry._EPS
        first_s = self._escalation_first_attempt_s
        baseline = self._escalation_baseline_ack
        in_progress_fresh = False

        ack = None
        used_pending = False
        pending_getter = getattr(adapter, "pending_command", None)
        if callable(pending_getter):
            pending = pending_getter(cmd_id)
            if pending is not None:
                sent_s = getattr(pending, "sent_s", None)
                if first_s is None or (is_finite(sent_s) and float(sent_s) >= first_s):
                    used_pending = True
                    ack = getattr(pending, "ack", None)
        if not used_pending:
            ack = _read_last_command_ack(adapter, cmd_id)
        if ack is not None:
            ack_cmd = getattr(ack, "command", None)
            ack_result = getattr(ack, "result", None)
            ack_time = getattr(ack, "updated_s", None)
            ack_time_valid = is_finite(ack_time)
            if first_s is not None:
                fresh_for_cycle = ack_time_valid and float(ack_time) >= first_s
            elif baseline is not None:
                base_time = getattr(baseline, "updated_s", None)
                base_time_valid = is_finite(base_time)
                is_same_or_older = (
                    ack is baseline
                    or ack == baseline
                    or (
                        ack_time_valid
                        and base_time_valid
                        and float(ack_time) <= float(base_time)
                    )
                )
                fresh_for_cycle = not is_same_or_older
            else:
                fresh_for_cycle = True
            if (
                ack_cmd == cmd_id
                and not isinstance(ack_result, bool)
                and isinstance(ack_result, int)
                and fresh_for_cycle
            ):
                self._escalation_last_ack_result = ack_result
                if ack_result == MAV_RESULT_ACCEPTED:
                    return (True, False)
                if (
                    ack_result == MAV_RESULT_IN_PROGRESS
                    and self.escalation_retry_interval_s is not None
                    and current is not None
                    and ack_time_valid
                    and current - float(ack_time) + eps < self.escalation_retry_interval_s
                ):
                    in_progress_fresh = True

        if target_mode is not None:
            ap_getter = getattr(adapter, "autopilot_state", None)
            ap_state = ap_getter() if callable(ap_getter) else None
            if ap_state is not None:
                fresh_getter = getattr(adapter, "autopilot_state_fresh", None)
                ap_fresh = (
                    _call_with_optional_now(fresh_getter, current)
                    if callable(fresh_getter)
                    else True
                )
                ap_updated_s = getattr(ap_state, "updated_s", None)
                ap_after_attempt = first_s is None or ap_updated_s is None or (
                    is_finite(ap_updated_s) and float(ap_updated_s) >= first_s
                )
                cm = getattr(ap_state, "custom_mode", None)
                if (
                    ap_fresh is True
                    and ap_after_attempt
                    and not isinstance(cm, bool)
                    and isinstance(cm, int)
                    and cm == target_mode
                ):
                    return (True, False)

        return (False, in_progress_fresh)

    def _dispatch_escalation(
        self,
        adapter: AutopilotAdapter,
        *,
        cmd_id: int,
        sender_name: str,
        target_mode: int | None,
        current: float | None,
        step: float | None,
        is_land: bool,
    ) -> None:
        is_finite = _safety_geometry._is_finite_number
        eps = _safety_geometry._EPS
        if self._escalation_active_cmd is not None and self._escalation_active_cmd != cmd_id:
            self._escalation_active_cmd = cmd_id
            self._escalation_attempts = 0
            self._escalation_first_attempt_s = None
            self._escalation_last_attempt_s = None
            self._escalation_elapsed_s = 0.0
            self._escalation_baseline_ack = None
            self._escalation_confirmed = False
            self._escalation_last_ack_result = None
        elif self._escalation_active_cmd is None:
            self._escalation_active_cmd = cmd_id

        if self._escalation_confirmed:
            return

        in_progress_fresh = False
        if self._escalation_attempts > 0:
            confirmed, in_progress_fresh = self._check_escalation_confirmation(
                adapter,
                cmd_id=cmd_id,
                target_mode=target_mode,
                current=current,
            )
            if confirmed:
                self._escalation_confirmed = True
                return

        if self.escalation_retry_interval_s is None:
            already_sent = (
                self._land_command_sent
                or (self.escalate_action == "land" and self._rtl_command_sent)
                if is_land
                else self._rtl_command_sent
            )
            if already_sent:
                return
            sender = getattr(adapter, sender_name, None)
            if not callable(sender):
                return
            pending_getter = getattr(adapter, "pending_command", None)
            pre_pending = pending_getter(cmd_id) if callable(pending_getter) else None
            pre_ack = _read_last_command_ack(adapter, cmd_id)
            if pre_ack is None and pre_pending is not None:
                cand = getattr(pre_pending, "ack", None)
                if cand is not None and getattr(cand, "command", None) == cmd_id:
                    pre_ack = cand
            kwargs: dict[str, object] = {}
            if current is not None and _accepts_kwarg(sender, "now"):
                kwargs["now"] = current
            err_before = getattr(adapter, "transport_error_count", None)
            sender(**kwargs)
            err_after = getattr(adapter, "transport_error_count", None)
            transport_failed = (
                not isinstance(err_before, bool)
                and not isinstance(err_after, bool)
                and isinstance(err_before, int)
                and isinstance(err_after, int)
                and err_after > err_before
            )
            if not transport_failed:
                attempt_s = current
                if attempt_s is None and callable(pending_getter):
                    post_pending = pending_getter(cmd_id)
                    if post_pending is not None and post_pending != pre_pending:
                        cand_s = getattr(post_pending, "sent_s", None)
                        if is_finite(cand_s):
                            attempt_s = float(cand_s)
                self._escalation_attempts = 1
                self._escalation_first_attempt_s = attempt_s
                self._escalation_last_attempt_s = attempt_s
                self._escalation_elapsed_s = 0.0
                self._escalation_baseline_ack = pre_ack if attempt_s is None else None
                if is_land:
                    self._land_command_sent = True
                    if self._rtl_requested and self.escalate_action == "land":
                        self._rtl_command_sent = True
                else:
                    self._rtl_command_sent = True
            return

        if self._escalation_attempts >= self.escalation_max_attempts:
            return
        if in_progress_fresh:
            return
        if self._escalation_attempts > 0:
            if current is not None:
                if self._escalation_last_attempt_s is None:
                    self._escalation_last_attempt_s = current - self._escalation_elapsed_s
                elapsed_since_attempt = current - self._escalation_last_attempt_s
                if elapsed_since_attempt > self._escalation_elapsed_s:
                    self._escalation_elapsed_s = elapsed_since_attempt
                if elapsed_since_attempt + eps < self.escalation_retry_interval_s:
                    return
            else:
                if step is not None and step > 0.0:
                    self._escalation_elapsed_s += step
                if self._escalation_elapsed_s + eps < self.escalation_retry_interval_s:
                    return

        sender = getattr(adapter, sender_name, None)
        if not callable(sender):
            return
        pending_getter = getattr(adapter, "pending_command", None)
        pre_pending = (
            pending_getter(cmd_id)
            if self._escalation_attempts == 0 and callable(pending_getter)
            else None
        )
        pre_ack = _read_last_command_ack(adapter, cmd_id) if self._escalation_attempts == 0 else None
        if self._escalation_attempts == 0 and pre_ack is None and pre_pending is not None:
            cand = getattr(pre_pending, "ack", None)
            if cand is not None and getattr(cand, "command", None) == cmd_id:
                pre_ack = cand
        attempt_index = self._escalation_attempts
        kwargs = {}
        if _accepts_kwarg(sender, "confirmation"):
            kwargs["confirmation"] = attempt_index
        if current is not None and _accepts_kwarg(sender, "now"):
            kwargs["now"] = current
        err_before = getattr(adapter, "transport_error_count", None)
        sender(**kwargs)
        err_after = getattr(adapter, "transport_error_count", None)
        transport_failed = (
            not isinstance(err_before, bool)
            and not isinstance(err_after, bool)
            and isinstance(err_before, int)
            and isinstance(err_after, int)
            and err_after > err_before
        )
        if not transport_failed:
            attempt_s = current
            if attempt_s is None and callable(pending_getter):
                post_pending = pending_getter(cmd_id)
                if post_pending is not None and (
                    self._escalation_attempts > 0 or post_pending != pre_pending
                ):
                    cand_s = getattr(post_pending, "sent_s", None)
                    if is_finite(cand_s):
                        attempt_s = float(cand_s)
            if self._escalation_attempts == 0:
                self._escalation_first_attempt_s = attempt_s
                self._escalation_baseline_ack = pre_ack if attempt_s is None else None
            self._escalation_attempts += 1
            self._escalation_last_attempt_s = attempt_s
            self._escalation_elapsed_s = 0.0
            if is_land:
                self._land_command_sent = True
                if self._rtl_requested and self.escalate_action == "land":
                    self._rtl_command_sent = True
            else:
                self._rtl_command_sent = True


_facade_module = sys.modules.get(__name__)
if _facade_module is not None:
    _facade_module.__class__ = _SafetySupervisorFacadeModule

"""Live SITL scenario phase runners grouped by functional family."""

from __future__ import annotations

from .audit_takeover import (
    run_param_audit_replay_phase,
    run_pilot_takeover_actuator_phase,
)
from .avoidance_health import (
    run_avoidance_phase,
    run_health_gates_phase,
)
from .default import run_default_phase
from .failsafes import (
    run_combined_phase,
    run_failsafe_in_air,
    run_failsafe_negative_phase,
)
from .fences import (
    run_altitude_phase,
    run_exclusion_phase,
    run_fence_phase,
    run_polygon_phase,
)
from .navigation import (
    run_dynamic_rtl_phase,
    run_gnss_land_phase,
)
from .redundancy_esc import run_redundancy_esc_phase
from .security_resilience import (
    run_gps_land_escalation_phase,
    run_impaired_escalation_phase,
    run_link_recovery_phase,
    run_signed_rtl_phase,
)
from .sensor_health import run_sensor_health_stick_override_phase
from .wind_authority import run_wind_authority_attitude_phase

__all__ = [
    "run_altitude_phase",
    "run_avoidance_phase",
    "run_combined_phase",
    "run_default_phase",
    "run_dynamic_rtl_phase",
    "run_exclusion_phase",
    "run_failsafe_in_air",
    "run_failsafe_negative_phase",
    "run_fence_phase",
    "run_gnss_land_phase",
    "run_gps_land_escalation_phase",
    "run_health_gates_phase",
    "run_impaired_escalation_phase",
    "run_link_recovery_phase",
    "run_param_audit_replay_phase",
    "run_pilot_takeover_actuator_phase",
    "run_polygon_phase",
    "run_redundancy_esc_phase",
    "run_sensor_health_stick_override_phase",
    "run_signed_rtl_phase",
    "run_wind_authority_attitude_phase",
]

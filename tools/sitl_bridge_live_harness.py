#!/usr/bin/env python3
"""Opt-in live ArduPilot SITL gate CLI & backward-compatible shim for `tools/sitl_harness/`.

All harness implementation now lives in the modular acyclic package `tools/sitl_harness/`.
This thin executable entrypoint bootstraps `tools/` and `src/` onto `sys.path`, re-exports
100% of the symbols accessed by `tests/test_sitl_bridge.py` and `tests/test_sitl_harness.py`,
and delegates CLI execution to `sitl_harness.main()`.

Nothing here is flight evidence. All runs are synthetic SITL only.
"""

from __future__ import annotations

import sys
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TOOLS_DIR.parent
_SRC_DIR = _REPO_ROOT / "src"
for _entry in (str(_TOOLS_DIR), str(_SRC_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from sitl_harness import (  # noqa: E402
    AUDIT_EXPORT_SCENARIOS,
    AltitudeFenceObservation,
    AvoidanceObservation,
    ClearObstaclePumper,
    CombinedSafetyObservation,
    DEFAULT_PROFILE,
    DEFAULT_ROOT,
    DYNAMIC_RTL_RIDER_RADIUS_M,
    DynamicRtlObservation,
    EXCLUSION_INCLUSION_VERTICES_EN,
    EXCLUSION_ZONE_VERTICES_EN,
    EXPORT_CAPABLE_SCENARIOS,
    ExclusionFenceObservation,
    FAILSAFE_SCENARIOS,
    FENCE_BREACH_BOUNDARY,
    FENCE_BREACH_MAXALT,
    FENCE_MITIGATE_NONE,
    FailsafeObservation,
    FenceObservation,
    GcsHeartbeat,
    GnssLandObservation,
    GpsLandEscalationObservation,
    HOME,
    HOME_HEADING_DEG,
    HOME_LAT,
    HOME_LON,
    HarnessFailure,
    HealthGatesObservation,
    ImpairedEscalationObservation,
    LinkRecoveryObservation,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION,
    MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION,
    PARAM_LINES,
    PINNED_COMMIT,
    PINNED_PYMAVLINK,
    PINNED_SHA256,
    PINNED_TAG,
    POLYGON_VERTICES_EN,
    ParamAuditReplayObservation,
    PilotTakeoverActuatorObservation,
    Poller,
    PolygonFenceObservation,
    Pose,
    RcSender,
    Report,
    Runner,
    SCENARIOS,
    SITL_PROFILES,
    SelectiveDropTransport,
    SignedRtlObservation,
    SitlProfile,
    _ingest_combined_messages,
    _ingest_dynamic_rtl_messages,
    _ingest_health_gates_messages,
    _ingest_impaired_escalation_messages,
    _ingest_polygon_gcs_messages,
    angular_diff_deg,
    avoidance_expected,
    avoidance_param_mismatches,
    build_exportable_live_audit,
    combined_expected,
    combined_param_mismatches,
    dynamic_rider_position,
    dynamic_rtl_expected,
    dynamic_rtl_param_mismatches,
    en_to_latlon,
    evaluate_altitude_fence_observation,
    evaluate_avoidance_observation,
    evaluate_combined_observation,
    evaluate_dynamic_rtl_observation,
    evaluate_exclusion_fence_observation,
    evaluate_failsafe_clear,
    evaluate_failsafe_observation,
    evaluate_fence_observation,
    evaluate_gnss_land_observation,
    evaluate_gps_land_escalation_observation,
    evaluate_health_gates_observation,
    evaluate_impaired_escalation_observation,
    evaluate_link_recovery_observation,
    evaluate_negative_arming,
    evaluate_param_audit_replay_observation,
    evaluate_pilot_takeover_actuator_observation,
    evaluate_polygon_fence_observation,
    evaluate_signed_rtl_observation,
    exclusion_expected,
    exclusion_param_mismatches,
    failsafe_expected,
    failsafe_param_mismatches,
    fence_expected,
    fence_param_mismatches,
    fence_status_fields,
    finish_adapter_a,
    gnss_land_expected,
    gnss_land_param_mismatches,
    gps_land_escalation_expected,
    gps_land_escalation_param_mismatches,
    health_gates_expected,
    health_gates_param_mismatches,
    impaired_escalation_expected,
    impaired_escalation_param_mismatches,
    is_battery_critical_text,
    is_battery_failsafe_text,
    is_battery_low_text,
    is_battery_prearm_text,
    is_disarming_text,
    is_ekf_failsafe_text,
    is_fence_breach_text,
    is_fence_cleared_text,
    is_maxalt_breach_text,
    is_polygon_breach_text,
    is_proximity_prearm_text,
    is_signing_armed_error_text,
    link_recovery_expected,
    link_recovery_param_mismatches,
    main,
    new_report,
    param_audit_replay_decisions_match,
    param_audit_replay_expected,
    param_audit_replay_param_mismatches,
    param_lines,
    param_mismatches,
    parse_args,
    pilot_takeover_actuator_decisions_match,
    pilot_takeover_actuator_expected,
    pilot_takeover_actuator_param_mismatches,
    polygon_expected,
    polygon_param_mismatches,
    resolve_profile,
    resolve_sitl_paths,
    run,
    select_injection_frames,
    signed_rtl_expected,
    signed_rtl_param_mismatches,
    upload_fence_polygons,
    upload_inclusion_polygon,
    verify_profile_pins,
    virtual_wall_obstacle_bins,
    write_capture_and_audit_exports,
    write_param_audit_replay_exports,
)

__all__ = sorted(
    name
    for name in globals()
    if not name.startswith("__")
    and name not in {"_TOOLS_DIR", "_REPO_ROOT", "_SRC_DIR", "_entry", "Path", "annotations", "sys"}
)

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

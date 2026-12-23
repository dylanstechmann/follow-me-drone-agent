"""ArduPilot SITL parameter tables, expected dicts, and mismatch validators."""

from __future__ import annotations

import math

from follow_me.sitl_bridge import MAV_SENSOR_ROTATION_PITCH_270

from .config import (
    ALT_FENCE_ALT_MAX_M,
    ARMING_CHECK_ALL,
    AVOIDANCE_FENCE_RADIUS_M,
    AVOID_BEHAVE_STOP,
    AVOID_ENABLE_PROXIMITY,
    AVOID_MARGIN_M,
    BATT_ARM_VOLT,
    BATT_FS_LOW_ACT_RTL,
    BATT_LOW_TIMER_S,
    BATT_LOW_VOLT,
    BATT_MONITOR_ANALOG_VOLT_CURR,
    COMBINED_RTL_ALT_FINAL_CM,
    COMBINED_RTL_LOIT_TIME_MS,
    DYNAMIC_RTL_WIND_DIR_DEG,
    DYNAMIC_RTL_WIND_SPD_MPS,
    DYNAMIC_RTL_WIND_TURB,
    FAILSAFE_SCENARIOS,
    FENCE_ACTION_BRAKE,
    FENCE_ACTION_REPORT_ONLY,
    FENCE_ACTION_RTL_AND_LAND,
    FENCE_ALT_MAX_M,
    FENCE_AVOID_ENABLE,
    FENCE_MARGIN_M,
    FENCE_RADIUS_M,
    FENCE_RTL_ALT_CM,
    FENCE_RTL_CONE_SLOPE,
    FENCE_RTL_SPEED_CM_S,
    FENCE_TYPE_ALT_AND_CIRCLE,
    FENCE_TYPE_ALT_MAX,
    FENCE_TYPE_CIRCLE,
    FENCE_TYPE_POLYGON,
    FS_EKF_ACTION_ALTHOLD,
    FS_EKF_ACTION_LAND,
    FS_EKF_THRESH_DEFAULT,
    FS_GCS_ENABLE_RTL,
    FS_GCS_TIMEOUT_S,
    FS_THR_ENABLE_RTL,
    FS_THR_VALUE,
    HEALTH_GATES_BATT_CAPACITY_MAH,
    HEALTH_GATES_BATT_CRT_VOLT,
    HEALTH_GATES_BATT_LOW_VOLT,
    LINK_RECOVERY_BATT_CRT_VOLT,
    LINK_RECOVERY_BATT_FS_CRT_ACT_LAND,
    LINK_RECOVERY_BATT_LOW_VOLT,
    LINK_RECOVERY_FENCE_RADIUS_M,
    PILOT_TAKEOVER_FLTMODE1_LOITER,
    PILOT_TAKEOVER_FLTMODE4_GUIDED,
    PILOT_TAKEOVER_FLTMODE_CH,
    PRX1_TYPE_MAVLINK,
    RC_FS_TIMEOUT_S,
    RNGFND1_MAX_CM,
    RNGFND1_MIN_CM,
    RNGFND1_TYPE_SITL,
    SR1_EXT_STAT_HZ,
)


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


# Scenario #19 (`sensor_health_stick_override`): safety-checked baseline with dual SITL baros
# (default SIM_BARO_COUNT=2), leaving SR1_EXTRA2/SR1_EXTRA3 absent (0); explicitly requests
# SCALED_IMU (26), SCALED_PRESSURE (29), MISSION_CURRENT (42), ATTITUDE_TARGET (83),
# AHRS (163), and EXTENDED_SYS_STATE (245) via MAV_CMD_SET_MESSAGE_INTERVAL on serial1.
SENSOR_HEALTH_STICK_OVERRIDE_PARAM_LINES = PARAM_AUDIT_REPLAY_PARAM_LINES


# Scenario #20 (`wind_authority_attitude_gate`): safety-checked baseline leaving
# SR1_EXTRA2/SR1_EXTRA3 absent (0); explicitly requests POSITION_TARGET_LOCAL_NED (85),
# ATTITUDE_TARGET (83), ATTITUDE (30), SCALED_IMU (26), SCALED_PRESSURE (29),
# MISSION_CURRENT (42), AHRS (163), and EXTENDED_SYS_STATE (245) via
# MAV_CMD_SET_MESSAGE_INTERVAL on serial1. Never sets 4.6.3-only SIM_WIND_TC.
WIND_AUTHORITY_ATTITUDE_GATE_PARAM_LINES = PARAM_AUDIT_REPLAY_PARAM_LINES


# Scenario #21 (`redundancy_esc_gate`): safety-checked baseline leaving
# SR1_EXTRA2/SR1_EXTRA3 absent (0); explicitly requests ATTITUDE_QUATERNION (31),
# ATTITUDE (30), SCALED_IMU (26), SCALED_IMU2 (116), SCALED_PRESSURE (29),
# SCALED_PRESSURE2 (137), ESC_TELEMETRY_1_TO_4 (11030), and EXTENDED_SYS_STATE (245)
# via MAV_CMD_SET_MESSAGE_INTERVAL on serial1.
REDUNDANCY_ESC_GATE_PARAM_LINES = PARAM_AUDIT_REPLAY_PARAM_LINES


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


def sensor_health_stick_override_expected() -> dict[str, float]:
    return param_audit_replay_expected()


def wind_authority_attitude_gate_expected() -> dict[str, float]:
    return param_audit_replay_expected()


def redundancy_esc_gate_expected() -> dict[str, float]:
    return param_audit_replay_expected()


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
    if scenario == "sensor_health_stick_override":
        return SENSOR_HEALTH_STICK_OVERRIDE_PARAM_LINES
    if scenario == "wind_authority_attitude_gate":
        return WIND_AUTHORITY_ATTITUDE_GATE_PARAM_LINES
    if scenario == "redundancy_esc_gate":
        return REDUNDANCY_ESC_GATE_PARAM_LINES
    if scenario in FAILSAFE_SCENARIO_PARAM_LINES:
        return FAILSAFE_BASE_PARAM_LINES + FAILSAFE_SCENARIO_PARAM_LINES[scenario]
    if scenario not in FENCE_SCENARIO_PARAM_LINES:
        raise ValueError(f"unknown scenario: {scenario}")
    base = tuple(line for line in PARAM_LINES if line != "FENCE_ENABLE 0")
    return base + FENCE_COMMON_PARAM_LINES + FENCE_SCENARIO_PARAM_LINES[scenario]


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


def sensor_health_stick_override_param_mismatches(
    values: dict[str, float | None],
) -> list[str]:
    return param_mismatches(values, sensor_health_stick_override_expected())


def wind_authority_attitude_gate_param_mismatches(
    values: dict[str, float | None],
) -> list[str]:
    return param_mismatches(values, wind_authority_attitude_gate_expected())


def redundancy_esc_gate_param_mismatches(
    values: dict[str, float | None],
) -> list[str]:
    return param_mismatches(values, redundancy_esc_gate_expected())

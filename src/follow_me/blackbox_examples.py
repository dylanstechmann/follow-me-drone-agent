"""Deterministic synthetic black-box audit example generator for site builds.

Site-build-only helper (not included in `website.PY_MODULES` / browser Pyodide bundle).
Exercises `follow_me.sitl_bridge`, `follow_me.safety_supervisor`, and `follow_me.blackbox`
to generate `audit-example-{inspect,baseline,diff,gate}.json` with `synthetic: True`,
`flight_ready: False`, and zero geo or privacy keys.
"""

import json
import math
import tempfile
from pathlib import Path

from follow_me import blackbox, sitl_bridge


def audit_examples_data() -> dict[str, dict]:
    """Build four deterministic synthetic black-box audit example JSONs at site-build time.

    Exercises the real pure-stdlib `sitl_bridge` + `safety_supervisor` + `blackbox` pipeline
    over a synthetic 39-message-capable capture emitting 27 zero-geo message types (nominal
    GUIDED hover -> brief pilot RC1 stick deflection -> pilot LOITER takeover -> moderate
    motor/rail dip + transient barometer health & dual-IMU/baro redundancy fault ->
    motor/thrust/tracking/IMU gust & asymmetric ESC load spike -> recovery), emitting
    strictly local EN / health data with `synthetic: True`, `flight_ready: False`, and
    zero geo/privacy keys.
    """
    seq = 0

    def next_seq() -> int:
        nonlocal seq
        out_seq = seq & 0xFF
        seq += 1
        return out_seq

    frames: list[sitl_bridge.CapturedFrame] = []

    def add(t_s: float, raw: bytes) -> None:
        frames.append(sitl_bridge.CapturedFrame(t_s, "in", raw))

    req_caps = (
        sitl_bridge.MAV_PROTOCOL_CAPABILITY_MAVLINK2
        | sitl_bridge.MAV_PROTOCOL_CAPABILITY_SET_POSITION_TARGET_LOCAL_NED
        | sitl_bridge.MAV_PROTOCOL_CAPABILITY_COMMAND_INT
        | sitl_bridge.MAV_PROTOCOL_CAPABILITY_MISSION_FENCE
    )
    add(
        0.0,
        sitl_bridge.encode_autopilot_version(
            seq=next_seq(),
            capabilities=req_caps,
            flight_sw_version=(4 << 24) | (6 << 16) | (3 << 8) | 255,
            flight_custom_version=b"sitl-syn",
            uid=0,
            uid2=b"\x00" * 18,
        ),
    )
    params = (
        ("FENCE_ENABLE", 1.0),
        ("FENCE_RADIUS", 30.0),
        ("FLTMODE_CH", 5.0),
        ("BATT_LOW_VOLT", 14.4),
        ("EK3_ENABLE", 1.0),
    )
    for idx, (pname, pval) in enumerate(params):
        add(
            0.0,
            sitl_bridge.encode_param_value(
                seq=next_seq(),
                param_id=pname,
                param_value=pval,
                param_count=len(params),
                param_index=idx,
            ),
        )
    add(0.0, sitl_bridge.encode_statustext(seq=next_seq(), severity=6, text="Synthetic 39-msg hover started (GUIDED)"))

    ekf_healthy_flags = (
        sitl_bridge.EKF_ATTITUDE
        | sitl_bridge.EKF_VELOCITY_HORIZ
        | sitl_bridge.EKF_VELOCITY_VERT
        | sitl_bridge.EKF_POS_HORIZ_REL
        | sitl_bridge.EKF_POS_HORIZ_ABS
        | sitl_bridge.EKF_POS_VERT_ABS
    )
    sensor_mask = sitl_bridge.CORE_SENSOR_HEALTH_MASK
    # 21 deterministic steps (0.0 s .. 10.0 s at 2 Hz):
    # - Steps 0..3, 6: nominal GUIDED follow along a smooth local EN arc
    # - Steps 4..5: brief pilot RC1 stick deflection (1750 us in GUIDED -> pilot_stick_override)
    # - Steps 7..11: pilot RC LOITER takeover (autopilot_non_guided clamp)
    # - Steps 12..14: GUIDED resumed with moderate motor load (1790 us) & slight rail dip (4.93 V);
    #                 steps 13..14 also inject a transient barometer health bit drop (sensor_unhealthy)
    #                 and synthetic IMU2 z-bias (-380 mG -> 0.38 g) + dual-baro discrepancy (~4.36 hPa)
    # - Steps 15..17: synthetic motor-1 saturation spike (1940 us -> servo_output_saturated clamp) and
    #                 asymmetric ESC load (6800..5050 RPM, ~25.7% imbalance, 56 C max);
    #                 steps 15..16 also inject a downdraft/gust pulse (thrust 0.78, 16 deg roll error, 1.92 g IMU)
    #                 with a 3-pair monotonic IMU ramp at k=15 and k=17 (<= 0.23 g inter-frame step)
    # - Steps 18..20: clean recovery to nominal GUIDED hover
    for k in range(21):
        t_s = k * 0.5
        boot_ms = 1000 + k * 500
        east_m = round(0.8 * k if k <= 14 else 11.2 - 0.3 * (k - 14), 2)
        north_m = round(0.45 * k + (0.6 if k >= 7 else 0.0), 2)
        alt_m = round(5.0 + 0.35 * min(k, 10) - 0.18 * max(0, k - 12), 2)
        in_loiter = 7 <= k <= 11
        custom_mode = 5 if in_loiter else 4
        base_mode = 0x81 if in_loiter else 0x89
        stick_override = 4 <= k <= 5
        baro_fault = 13 <= k <= 14
        gust_spike = 15 <= k <= 16

        if 15 <= k <= 17:
            servos = (1940, 1885, 1560, 1545)
            vcc_mv = 4910
            vib_z = 6.2
            esc_rpm = (6800, 6450, 5100, 5050)
            esc_temp = (56, 52, 46, 45)
            esc_curr = (1820, 1680, 1210, 1190)
        elif 12 <= k <= 14:
            servos = (1790, 1740, 1550, 1530)
            vcc_mv = 4930
            vib_z = 4.1
            esc_rpm = (5850, 5780, 5420, 5390)
            esc_temp = (44, 43, 41, 41)
            esc_curr = (1420, 1390, 1260, 1250)
        else:
            servos = (1525 + (k % 3) * 10, 1520, 1515, 1510)
            vcc_mv = 5020 - (k % 2) * 10
            vib_z = 2.4
            esc_rpm = (5200 + (k % 3) * 5, 5205, 5200, 5210)
            esc_temp = (34 + (k % 2), 34, 34, 35)
            esc_curr = (1120, 1120, 1110, 1115)

        batt_mv = 16020 - k * 14
        batt_pct = max(80, 92 - k // 2)
        cell_mv = batt_mv // 4
        cells = (cell_mv, cell_mv, cell_mv, cell_mv, 65535, 65535, 65535, 65535, 65535, 65535)
        esc_volt_cv = round(batt_mv / 10)
        roll_rad = 0.05 if not in_loiter else 0.01
        pitch_rad = -0.06 if not in_loiter else 0.0
        yaw_rad = 0.52
        att_q = sitl_bridge.euler_to_quaternion(roll_rad, pitch_rad, yaw_rad)
        sensor_health = (
            (sensor_mask & ~sitl_bridge.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE)
            if baro_fault
            else sensor_mask
        )
        rc_ch1 = 1750 if stick_override else 1500
        zacc_mg = -1920 if gust_spike else -1000
        imu2_zacc_mg = (zacc_mg - 380) if baro_fault else zacc_mg
        nominal_press_hpa = round(1013.25 - 0.06 * alt_m, 2)
        press_hpa = 1008.4 if baro_fault else nominal_press_hpa
        ahrs_err_rp = 0.08 if gust_spike else 0.02
        target_thrust = 0.78 if gust_spike else (0.48 if not in_loiter else 0.44)
        target_q = sitl_bridge.euler_to_quaternion(
            roll_rad + (math.radians(16.0) if gust_spike else 0.0),
            pitch_rad,
            yaw_rad,
        )

        ramp_points: tuple[tuple[float, int], ...] = ()
        if k == 15:
            ramp_points = ((-0.15, -1230), (-0.10, -1460), (-0.05, -1690))
        elif k == 17:
            ramp_points = ((-0.15, -1690), (-0.10, -1460), (-0.05, -1230))
        for offset_s, ramp_zacc in ramp_points:
            ramp_t_s = t_s + offset_s
            ramp_boot_ms = boot_ms + round(offset_s * 1000)
            add(
                ramp_t_s,
                sitl_bridge.encode_scaled_imu(
                    seq=next_seq(),
                    time_boot_ms=ramp_boot_ms,
                    xacc=0,
                    yacc=0,
                    zacc=ramp_zacc,
                ),
            )
            add(
                ramp_t_s,
                sitl_bridge.encode_scaled_imu2(
                    seq=next_seq(),
                    time_boot_ms=ramp_boot_ms,
                    xacc=0,
                    yacc=0,
                    zacc=ramp_zacc,
                ),
            )

        add(t_s, sitl_bridge.encode_heartbeat(seq=next_seq(), custom_mode=custom_mode, base_mode=base_mode))
        add(
            t_s,
            sitl_bridge.encode_local_position_ned(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                x=north_m,
                y=east_m,
                z=-alt_m,
                vx=0.9 if not in_loiter else 0.0,
                vy=1.2 if not in_loiter else 0.0,
                vz=0.0,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_altitude(
                seq=next_seq(),
                time_usec=boot_ms * 1000,
                altitude_relative=alt_m,
                altitude_local=alt_m,
                compid=190,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_attitude(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                roll=roll_rad,
                pitch=pitch_rad,
                yaw=yaw_rad,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_attitude_quaternion(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                q1=att_q[0],
                q2=att_q[1],
                q3=att_q[2],
                q4=att_q[3],
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_sys_status(
                seq=next_seq(),
                onboard_control_sensors_present=sensor_mask,
                onboard_control_sensors_enabled=sensor_mask,
                onboard_control_sensors_health=sensor_health,
                voltage_battery=batt_mv,
                battery_remaining=batt_pct,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_battery_status(
                seq=next_seq(),
                voltages=cells,
                battery_remaining=batt_pct,
                charge_state=sitl_bridge.MAV_BATTERY_CHARGE_STATE_OK,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_ekf_status_report(
                seq=next_seq(),
                flags=ekf_healthy_flags,
                velocity_variance=0.07,
                pos_horiz_variance=0.11,
                pos_vert_variance=0.09,
                compass_variance=0.05,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_vibration(
                seq=next_seq(),
                time_usec=boot_ms * 1000,
                vibration_x=1.4,
                vibration_y=1.6,
                vibration_z=vib_z,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_vfr_hud(
                seq=next_seq(),
                airspeed=1.5 if not in_loiter else 0.1,
                groundspeed=1.5 if not in_loiter else 0.0,
                heading=30,
                throttle=48 if k < 15 else 78,
                alt=alt_m,
                climb=0.2 if k < 10 else 0.0,
            ),
        )
        add(t_s, sitl_bridge.encode_power_status(seq=next_seq(), vcc=vcc_mv, vservo=5000, flags=1))
        add(t_s, sitl_bridge.encode_servo_output_raw(seq=next_seq(), time_usec=boot_ms * 1000, servos=servos))
        add(
            t_s,
            sitl_bridge.encode_nav_controller_output(
                seq=next_seq(),
                nav_bearing=30,
                target_bearing=32,
                wp_dist=6,
                alt_error=0.15,
                xtrack_error=0.35 if k < 15 else 0.85,
            ),
        )
        add(t_s, sitl_bridge.encode_system_time(seq=next_seq(), time_unix_usec=0, time_boot_ms=boot_ms))
        add(
            t_s,
            sitl_bridge.encode_scaled_imu(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                xacc=0,
                yacc=0,
                zacc=zacc_mg,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_scaled_imu2(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                xacc=0,
                yacc=0,
                zacc=imu2_zacc_mg,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_scaled_pressure(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                press_abs=press_hpa,
                press_diff=0.05,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_scaled_pressure2(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                press_abs=nominal_press_hpa,
                press_diff=0.05,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_esc_telemetry_1_to_4(
                seq=next_seq(),
                temperature=esc_temp,
                voltage=(esc_volt_cv, esc_volt_cv, esc_volt_cv, esc_volt_cv),
                current=esc_curr,
                totalcurrent=(25 + k * 4, 25 + k * 4, 24 + k * 4, 24 + k * 4),
                rpm=esc_rpm,
                count=(k + 1, k + 1, k + 1, k + 1),
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_mission_current(
                seq=next_seq(),
                mission_seq=0,
                total=3,
                mission_state=1,
                mission_mode=0,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_rc_channels(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                channels=[rc_ch1, 1500, 1500, 1500, 1500, 1100],
                chancount=6,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_attitude_target(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                q=target_q,
                thrust=target_thrust,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_position_target_local_ned(
                seq=next_seq(),
                time_boot_ms=boot_ms,
                x=north_m,
                y=east_m,
                z=-alt_m,
                vx=0.9 if not in_loiter else 0.0,
                vy=1.2 if not in_loiter else 0.0,
                vz=0.0,
            ),
        )
        add(
            t_s,
            sitl_bridge.encode_ahrs(
                seq=next_seq(),
                error_rp=ahrs_err_rp,
                error_yaw=0.015,
            ),
        )

        if k == 4:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=5, text="Pilot RC1 stick deflection (1750 us in GUIDED)"))
        elif k == 7:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=5, text="Pilot RC mode switch: GUIDED -> LOITER"))
        elif k == 12:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=6, text="Pilot RC mode switch: LOITER -> GUIDED"))
        elif k == 13:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=4, text="Synthetic baro health drop (redundant active)"))
        elif k == 15:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=4, text="Motor-1 saturation & gust (1940 us, 1.92 g)"))
        elif k == 18:
            add(t_s, sitl_bridge.encode_statustext(seq=next_seq(), severity=6, text="Synthetic motor load recovered; nominal hover"))

    capture_json = sitl_bridge.dumps_capture_json(
        frames,
        synthetic=True,
        metadata={
            "scenario": "synthetic_audit_example",
            "note": "Deterministic synthetic 39-message pre-flight example (27 emitted message types); nothing has flown.",
        },
    )
    with tempfile.TemporaryDirectory(prefix="follow-me-audit-ex-") as tmpdir:
        tmp_root = Path(tmpdir).resolve()
        cap_path = tmp_root / "example_capture.json"
        cap_path.write_text(capture_json, encoding="utf-8")
        inspect_report = blackbox.inspect_capture(cap_path, guided_custom_mode=4)
        baseline_audit = blackbox.evaluate_capture(
            cap_path,
            sample_hz=2.0,
            probe_forward=0.5,
            suppress_non_guided=True,
            guided_custom_mode=4,
            max_servo_saturation_us=1900,
            min_board_voltage_v=4.85,
            require_ekf_healthy=True,
            require_battery_ok=True,
            require_firmware_capabilities=req_caps,
            max_system_time_rollback_ms=0,
            include_decisions=True,
        )
        tighter_audit = blackbox.evaluate_capture(
            cap_path,
            sample_hz=2.0,
            probe_forward=0.5,
            suppress_non_guided=True,
            guided_custom_mode=4,
            max_servo_saturation_us=1750,
            min_board_voltage_v=4.95,
            require_ekf_healthy=True,
            require_battery_ok=True,
            require_firmware_capabilities=req_caps,
            max_system_time_rollback_ms=0,
            include_decisions=True,
        )
        diff_report = blackbox.diff_audits(baseline_audit, tighter_audit)

        baseline_path = tmp_root / "baseline_audit.json"
        baseline_path.write_text(
            json.dumps(baseline_audit, allow_nan=False), encoding="utf-8"
        )
        suite_path = tmp_root / "example_suite.json"
        suite_payload = {
            "schema": blackbox.GATE_SUITE_SCHEMA,
            "description": "Deterministic synthetic 4-case pre-flight policy gate exercising baseline parity plus sensor, stick, thrust, tracking, IMU, redundancy, and ESC gates.",
            "cases": [
                {
                    "id": "baseline_parity_takeover_servo",
                    "capture": "example_capture.json",
                    "gates": {
                        "sample_hz": 2.0,
                        "probe_forward": 0.5,
                        "suppress_non_guided": True,
                        "guided_custom_mode": 4,
                        "max_servo_saturation_us": 1900,
                        "min_board_voltage_v": 4.85,
                        "require_ekf_healthy": True,
                        "require_battery_ok": True,
                        "require_firmware_capabilities": req_caps,
                        "max_system_time_rollback_ms": 0,
                    },
                    "expect": {
                        "baseline_audit": "baseline_audit.json",
                        "require_reasons": ["autopilot_non_guided", "servo_output_saturated"],
                        "forbid_reasons": ["telemetry_stale", "manual_kill_latched"],
                        "min_passed_decisions": 10,
                        "exact_escalated_decisions": 0,
                    },
                },
                {
                    "id": "sensor_health_stick_override",
                    "capture": "example_capture.json",
                    "gates": {
                        "sample_hz": 2.0,
                        "probe_forward": 0.5,
                        "suppress_non_guided": True,
                        "guided_custom_mode": 4,
                        "require_sensor_health_mask": sensor_mask,
                        "pilot_stick_deadband_us": 100,
                        "pilot_stick_channels": [1, 2, 4],
                        "pilot_stick_trim_us": 1500,
                        "max_ahrs_error_rp": 0.25,
                    },
                    "expect": {
                        "require_reasons": ["pilot_stick_override", "sensor_unhealthy"],
                        "forbid_reasons": ["telemetry_stale", "manual_kill_latched", "ahrs_error_rp_high"],
                        "min_passed_decisions": 10,
                        "exact_escalated_decisions": 0,
                    },
                },
                {
                    "id": "wind_authority_attitude_imu",
                    "capture": "example_capture.json",
                    "gates": {
                        "sample_hz": 2.0,
                        "probe_forward": 0.5,
                        "suppress_non_guided": True,
                        "guided_custom_mode": 4,
                        "max_attitude_target_thrust": 0.70,
                        "max_attitude_tracking_error_deg": 12.0,
                        "max_imu_accel_g": 1.60,
                    },
                    "expect": {
                        "require_reasons": [
                            "attitude_target_thrust_high",
                            "attitude_tracking_error_high",
                            "imu_accel_high",
                        ],
                        "forbid_reasons": ["telemetry_stale", "manual_kill_latched"],
                        "min_passed_decisions": 10,
                        "exact_escalated_decisions": 0,
                    },
                },
                {
                    "id": "redundancy_esc_gate",
                    "capture": "example_capture.json",
                    "gates": {
                        "sample_hz": 2.0,
                        "probe_forward": 0.5,
                        "suppress_non_guided": True,
                        "guided_custom_mode": 4,
                        "max_imu_disagreement_g": 0.25,
                        "max_baro_discrepancy_hpa": 2.0,
                        "max_esc_rpm": 8000,
                        "max_esc_rpm_imbalance_pct": 15.0,
                        "max_esc_temp_c": 75,
                    },
                    "expect": {
                        "require_reasons": [
                            "imu_disagreement_high",
                            "baro_discrepancy_high",
                            "esc_rpm_imbalance_high",
                        ],
                        "forbid_reasons": [
                            "telemetry_stale",
                            "manual_kill_latched",
                            "esc_rpm_high",
                            "esc_temp_high",
                        ],
                        "min_passed_decisions": 10,
                        "exact_escalated_decisions": 0,
                    },
                },
            ],
        }
        suite_path.write_text(
            json.dumps(suite_payload, allow_nan=False), encoding="utf-8"
        )
        gate_report = blackbox.run_gate_suite(suite_path)

    for payload in (inspect_report, baseline_audit, diff_report, gate_report):
        blackbox.assert_no_forbidden_geo_keys(payload)
        blackbox.assert_no_forbidden_privacy_keys(payload)

    return {
        "inspect": inspect_report,
        "baseline": baseline_audit,
        "diff": diff_report,
        "gate": gate_report,
    }

"""Build the project website: the pages in site/ plus data generated from the repo.

  PYTHONPATH=src python3 -m follow_me.website          # build into _site/
  PYTHONPATH=src python3 -m follow_me.website OUT_DIR  # build somewhere else
  PYTHONPATH=src python3 -m follow_me.website --vendor --render-parts   # what CI runs
  python3 -m http.server -d _site 8000                 # preview at http://localhost:8000

The data under data/ is written from the cost model, the replay tool, the
scenario core and the parts list at each build, and a GitHub Actions workflow builds and publishes the
site on every push to main, so the published site cannot fall behind the repo.
Standard library only. The pages have no backend, analytics or cookies, and a
file a visitor opens in the replay viewer stays in their browser.

--vendor downloads the browser libraries from the npm registry, pinned to exact
versions and checked against the registry's published hashes, so no library code is
kept in git and the site makes no requests to other servers: three.js and OpenSCAD's
WebAssembly build for the parts page and the scenario view, and Pyodide, which runs
the repo's own Python in the replay and scenario pages so recordings and custom
settings never leave the visitor's browser.
--render-parts then renders each part's default STL with Node.js and that same
OpenSCAD build.
"""

import base64
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from follow_me import blackbox, bom, parts, sitl_bridge
from follow_me.council import Council
from follow_me.replay import trace
from follow_me.sim import EXAMPLE_NOTE, Camera, example_track, trace_track
from follow_me.scenario import PRESET_IDS, preset_catalog, trace_scenario

ROOT = Path(__file__).resolve().parents[2]
REPO_URL = "https://github.com/dylanstechmann/follow-me-drone-agent"
MARKER = ".follow-me-site"  # marks a directory this builder made, so a rebuild may replace it

# Placeholders in site/index.html, filled from README sections so the two cannot disagree.
README_BLOCKS = {
    "<!-- build:readme-status -->": "Status",
    "<!-- build:readme-built -->": "How this was built",
}

# Browser libraries and the detector's model, pinned by version and by a sha512 hash:
# the registry's for npm tarballs, of which only the listed files are copied, and our
# own for a single file from a GitHub release. Everything lands under assets/vendor/.
VENDOR = {
    "three": {
        "version": "0.186.1",
        "license": "MIT",
        "url": "https://registry.npmjs.org/three/-/three-0.186.1.tgz",
        "integrity": "sha512-blFeqb49wRCSGUGj7gtpfnSGHy2lwDk94RhUmS1c/hTby70kvChbWpkJ4Pm1390LqzzvTmzgXKHPEafJwCb8jA==",
        "files": {
            "package/build/three.module.js": "three/three.module.js",
            "package/build/three.core.js": "three/three.core.js",
            "package/examples/jsm/controls/OrbitControls.js": "three/addons/controls/OrbitControls.js",
            "package/examples/jsm/loaders/STLLoader.js": "three/addons/loaders/STLLoader.js",
            "package/LICENSE": "three/LICENSE",
        },
    },
    "openscad": {
        "version": "openscad-wasm-prebuilt 1.2.0 (OpenSCAD 2025.01.19)",
        "license": "GPL-2.0-or-later",
        "url": "https://registry.npmjs.org/openscad-wasm-prebuilt/-/openscad-wasm-prebuilt-1.2.0.tgz",
        "integrity": "sha512-JfXJlopHVHvsYiVYUKYDXkg8yOkABm8zclo8zPrSRBeeICR+fitesO6NRwBdAzSdbtOYh6Scmuz/XLyhllbzYA==",
        "source": "https://github.com/lorenzowritescode/openscad-wasm",
        "files": {
            "package/dist/openscad.js": "openscad/openscad.js",
            "package/COPYING": "openscad/COPYING",
        },
    },
    "pyodide": {
        "version": "314.0.7 (Python 3.14)",
        "license": "MPL-2.0; the Python standard library inside it is under the PSF licence",
        "url": "https://registry.npmjs.org/pyodide/-/pyodide-314.0.7.tgz",
        "integrity": "sha512-0YvXxEhfEdpLfb/XkM2BFAeMROq0iMUX2bzzH9pOttyMcWkwq+HbE5uyuGD82LN7y2q+SNvi/6V5JEsOlD2R1A==",
        "source": "https://github.com/pyodide/pyodide",
        "files": {
            "package/pyodide.mjs": "pyodide/pyodide.mjs",
            "package/pyodide.asm.mjs": "pyodide/pyodide.asm.mjs",
            "package/pyodide.asm.wasm": "pyodide/pyodide.asm.wasm",
            "package/python_stdlib.zip": "pyodide/python_stdlib.zip",
            "package/pyodide-lock.json": "pyodide/pyodide-lock.json",
        },
    },
    "onnxruntime-web": {
        "version": "1.30.0",
        "license": "MIT",
        "url": "https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-1.30.0.tgz",
        "integrity": "sha512-q0y+JrrtukXSzsBWEMccVfqX25LRmosXHF+CaRJmg8pZClzcV7svNc4rKY3jL02Vb7QmRMDs1SigqR4CXAfKYQ==",
        "source": "https://github.com/microsoft/onnxruntime",
        "files": {
            "package/dist/ort.wasm.min.mjs": "onnxruntime/ort.wasm.min.mjs",
            "package/dist/ort-wasm-simd-threaded.mjs": "onnxruntime/ort-wasm-simd-threaded.mjs",
            "package/dist/ort-wasm-simd-threaded.wasm": "onnxruntime/ort-wasm-simd-threaded.wasm",
        },
    },
    "js-aruco2": {
        "version": "2.0.0",
        "license": "MIT",
        "url": "https://registry.npmjs.org/js-aruco2/-/js-aruco2-2.0.0.tgz",
        "integrity": "sha512-2R9P7INqIkg1fsGBazSDLChmfwJpbaYN26gO6wFr1TLIOrvwQf0YzuhwVZAPF8frQ4cjdppAN0dRmExEd/6wqw==",
        "source": "https://github.com/damianofalcioni/js-aruco2",
        "files": {
            "package/src/cv.js": "aruco/cv.js",
            "package/src/aruco.js": "aruco/aruco.js",
            "package/LICENSE.txt": "aruco/LICENSE.txt",
        },
    },
    "yolox-nano": {
        "version": "YOLOX release 0.1.1rc0, yolox_nano.onnx (trained on COCO)",
        "license": "Apache-2.0",
        # GitHub publishes no hash for release files; this one was computed when the
        # file was first downloaded, on 2026-10-26.
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx",
        "integrity": "sha512-9p7CLs2vOmfVyQ6OY1mdigX52NusRiEUopIWL7sUJm4xurLQIl3UGU9dyJ8rSrCe1mIj+ZOVEAbPK9ZTT4mKxg==",
        "source": "https://github.com/Megvii-BaseDetection/YOLOX",
        "file": "yolox/yolox_nano.onnx",
    },
}
OPENSCAD_JS = "assets/vendor/openscad/openscad.js"
PYODIDE_JS = "assets/vendor/pyodide/pyodide.mjs"  # SECRETS-GUARD-IGNORE: public asset path
CAMERA_FILES = (  # what the camera page needs besides Python
    "assets/vendor/onnxruntime/ort.wasm.min.mjs",
    "assets/vendor/yolox/yolox_nano.onnx",
    "assets/vendor/aruco/aruco.js",
)

# The modules the replay page runs in the browser to simulate a recording. A test
# checks that they import nothing else from the package.
PY_MODULES = (
    "__init__", "camera_view", "companion", "context", "controller", "council", "fusion",
    "geo", "mode", "motion", "range_only", "recording", "replay", "scenario", "sim", "sources",
)


def costs_data(root: Path = ROOT) -> dict:
    """Every pass with its totals, shares, minimum-order cash and drone-count costs, plus the price audit."""
    materials = bom.load_materials(root / "bom" / "materials.json")
    catalog = bom.load_catalog(root / "bom" / "catalog.json", materials)
    budget, raw = bom.load_passes(root / "bom" / "passes.json")
    passes = bom.resolve(catalog, raw)
    out = []
    for p in passes:
        t = bom.totals(catalog, p.items, materials)
        fresh, sourced, _ = bom.date_summary(bom.price_rows(catalog, materials, p.items))
        out.append({
            "id": p.id,
            "title": p.title,
            "note": p.note,
            "based_on": p.based_on,
            "items": list(p.items),
            "added": list(p.added),
            "removed": list(p.removed),
            "core": [t.core_low, t.core_high],
            "optional": [t.optional_low, t.optional_high],
            "cash_min_orders": list(bom.cash_outlay(catalog, p.items, materials)),
            "made_share": round(bom.made_share(t), 4),
            "designed_share": round(bom.designed_share(catalog, p.items, materials), 4),
            "budget_status": bom.budget_status(t, budget),
            "placeholders": t.placeholders,
            "unpriced": t.unpriced,
            "fresh": fresh,
            "sourced": sourced,
            # A pass with motors or props is a flying drone; the bench kits have none.
            "flying": any(catalog[i].category == "propulsion" for i in p.items),
            "per_drone": [list(bom.per_drone_cost(catalog, p.items, materials, n)) for n in bom.DRONE_COUNTS],
            "cash": [list(bom.cash_outlay(catalog, p.items, materials, n)) for n in bom.DRONE_COUNTS],
        })
    items = {}
    for item in catalog.values():
        items[item.id] = {
            "name": item.name,
            "category": item.category,
            "path": item.path,
            "qty": item.qty,
            "unit": list(bom.unit_cost(item, materials)),
            "status": item.status,
            "optional": item.optional,
            "checked": item.checked or ("from materials" if item.make else ""),
        }
    rows = bom.price_rows(catalog, materials)
    fresh, sourced, placeholders = bom.date_summary(rows)
    single, none = bom.dependency(catalog, passes[-1].items)
    return {
        "as_of": bom.AS_OF.isoformat(),
        "budget_usd": budget,
        "drone_counts": list(bom.DRONE_COUNTS),
        "passes": out,
        "items": items,
        "prices": [asdict(r) for r in rows],
        "price_summary": {"fresh": fresh, "sourced": sourced, "placeholders": placeholders, "inputs": len(rows)},
        "dependency": {"pass": passes[-1].id, "single": single, "none": none},
    }


def replay_data(root: Path = ROOT) -> dict:
    log = json.loads((root / "examples" / "replay.example.json").read_text(encoding="utf-8"))
    return trace(log)


def sim_example_data(variant: str = "now") -> dict:
    """The made-up ride, followed by the simulated drone: with the controller as it is
    ("now"), with a simulated camera as well ("camera"), or with the controller as it
    was before feed-forward and the safety margin ("before")."""
    if variant == "now":
        return trace_track(example_track(), note=EXAMPLE_NOTE)
    if variant == "camera":
        note = EXAMPLE_NOTE + (" A simulated camera also sees the rider, when in view, as often as the person"
                               " detector found people of that size in COCO photos; there are no other people.")
        return trace_track(example_track(), note=note, camera=Camera())
    if variant == "before":
        note = EXAMPLE_NOTE + " Followed by the controller as it was before feed-forward and the safety margin, for comparison."
        return trace_track(example_track(), council=Council(feed_forward=False, margin_sigmas=0.0), note=note)
    raise ValueError(f"unknown example {variant!r}")


SCENARIO_LABELS = {
    "follow_ride": "Follow-me pennyboard footage",
    "soccer_land": "Outdoor soccer pickup on land",
    "soccer_water": "Waterproof soccer retrieval in shallow water",
    "indoor_soda": "Indoor soda pickup across a living room",
    "pennyboard_land": "Pennyboard pickup on land",
    "object_sandbox": "Generic object sandbox on land or water",
}


def scenario_data(preset_id: str = "object_sandbox") -> dict:
    """One deterministic, JSON-compatible trace for the interactive scenario page."""
    # Normalize tuples (for example camera UVs) to the arrays in the emitted JSON.
    return json.loads(json.dumps(trace_scenario(preset_id), allow_nan=False))


def scenario_catalog() -> list[dict]:
    """Compact preset metadata; full traces are separate so only the selected one loads."""
    return [
        {
            "id": preset_id,
            "label": SCENARIO_LABELS[preset_id],
            "file": f"data/scenario-{preset_id}.json",
            "mode": config.mode,
            "target_kind": config.target_kind,
            "setting": config.setting,
            "surface": config.surface,
            "waterproof": config.waterproof,
        }
        for preset_id, config in preset_catalog().items()
    ]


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

    def euler_to_q(roll: float, pitch: float, yaw: float) -> tuple[float, float, float, float]:
        cr, sr = math.cos(roll * 0.5), math.sin(roll * 0.5)
        cp, sp = math.cos(pitch * 0.5), math.sin(pitch * 0.5)
        cy, sy = math.cos(yaw * 0.5), math.sin(yaw * 0.5)
        return (
            cr * cp * cy + sr * sp * sy,
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
        )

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
    #                 and synthetic IMU2 z-bias (-380 mG -> 0.38 g) + dual-baro discrepancy (~4.35 hPa)
    # - Steps 15..17: synthetic motor-1 saturation spike (1940 us -> servo_output_saturated clamp) and
    #                 asymmetric ESC load (6800..5050 RPM, ~25.7% imbalance, 56 C max);
    #                 steps 15..16 also inject a downdraft/gust pulse (thrust 0.78, 16 deg roll error, 1.92 g IMU)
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
        att_q = euler_to_q(roll_rad, pitch_rad, yaw_rad)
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
        target_q = euler_to_q(
            roll_rad + (math.radians(16.0) if gust_spike else 0.0),
            pitch_rad,
            yaw_rad,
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


def _catalog_grams(item: bom.Item | None) -> dict | None:
    """Grams of filament a printed catalog item is costed with, from its make inputs."""
    if item is None or not item.make:
        return None
    for key, kg in item.make["inputs"].items():
        if key in ("pla_per_kg", "petg_per_kg"):
            return {"id": item.id, "name": item.name, "grams": round(kg * 1000, 1), "material": key.split("_")[0].upper()}
    return None


def _load_readiness(root: Path) -> dict | None:
    path = root / "fabrication" / "readiness.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def spc_summary_data(root: Path = ROOT) -> dict | None:
    """Compact read-only summary of the committed settlement-007 R3 SPC dry-run and lip trade."""
    path = root / "examples" / "settlement-007" / "r3-spc-batch-and-lip-trade.json"
    if not path.is_file():
        return None
    raw_bytes = path.read_bytes()
    raw = json.loads(raw_bytes.decode("utf-8"))
    spc = raw["spc_batch_harness"]
    lip = raw["tag_enclosure_lip_trade_table"]
    base_geom = lip["baseline_geometry"]
    regime_order = ("nominal_centered", "calibration_drift", "extrusion_jitter", "adversarial")
    regimes = []
    for regime_id in regime_order:
        if regime_id not in spc["regime_summary"]:
            continue
        item = spc["regime_summary"][regime_id]
        regimes.append({
            "id": regime_id,
            "batch_count": item["batch_count"],
            "total_samples_evaluated": item["total_samples_evaluated"],
            "overall_any_char_oos_count": item["overall_any_char_oos_count"],
            "overall_any_char_oos_defect_rate_pct": item["overall_any_char_oos_defect_rate_pct"],
            "overall_validator_accepted_count": item["overall_validator_accepted_count"],
            "overall_validator_rejected_count": item["overall_validator_rejected_count"],
            "overall_validator_rejection_rate_pct": item["overall_validator_rejection_rate_pct"],
            "n30_min_dimensional_cp": item["n30_min_dimensional_cp"],
            "n30_min_dimensional_cpk": item["n30_min_dimensional_cpk"],
            "n30_max_min_dimensional_cpk": item["n30_max_min_dimensional_cpk"],
            "all_samples_fail_closed_flags": item["all_samples_fail_closed_flags"],
        })
    lip_rows = [
        {
            "lid_lip_thickness_mm": row["lid_lip_thickness_mm"],
            "extrusion_width_mm": row["extrusion_width_mm"],
            "full_perimeter_count": row["full_perimeter_count"],
            "gap_fill_width_mm": row["gap_fill_width_mm"],
            "clears_3_perimeter_advisory": row["clears_3_perimeter_advisory"],
            "estimated_pla_mass_delta_grams": row["estimated_pla_mass_delta_grams"],
            "projected_r2_slicer_pla_mass_grams": row["projected_r2_slicer_pla_mass_grams"],
            "inner_cavity_mm": list(row["inner_cavity_mm"]),
            "requires_scad_edit": row["requires_scad_edit"],
            "projected_r2_within_baseline_solid_ceiling": row["projected_r2_within_baseline_solid_ceiling"],
        }
        for row in lip["rows"]
    ]
    return {
        "schema": "follow-me-drone-r3-spc-site-summary/1",
        "source_schema": raw["schema"],
        "source_file": "examples/settlement-007/r3-spc-batch-and-lip-trade.json",
        "source_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "scenario_id": raw["scenario_id"],
        "synthetic": bool(raw["synthetic"]),
        "all_cad_parts_unprinted": bool(raw["all_cad_parts_unprinted"]),
        "r3_printed": bool(raw["r3_printed"]),
        "r4_tested": bool(raw["r4_tested"]),
        "r5_released": bool(raw["r5_released"]),
        "r5_manual_only": bool(raw["r5_manual_only"]),
        "cad_file_modified": bool(raw["cad_file_modified"]),
        "owner_measurement_pending": bool(raw["owner_measurement_pending"]),
        "physical_flight_ready": bool(raw["physical_flight_ready"]),
        "nothing_has_flown": bool(raw["nothing_has_flown"]),
        "disclaimer": (
            "Synthetic unprinted dry-run summary generated from settlement-007 "
            "(agent-run; no owner review is recorded). All four OpenSCAD parts remain "
            "unprinted and untested (r3_printed=false, r4_tested=false, r5_released=false, "
            "cad_file_modified=false); R5 (Released) is owner-manual only and nothing has flown."
        ),
        "assumed_printer_profile": raw["assumed_printer_profile"],
        "spc": {
            "batch_sizes": list(spc["batch_sizes"]),
            "evaluated_parts": list(spc["evaluated_parts"]),
            "adversarial_attack_classes": list(spc["adversarial_attack_classes"]),
            "summary": spc["summary"],
            "regimes": regimes,
        },
        "lip_trade": {
            "part_id": lip["part_id"],
            "scad_source_ref": lip["scad_source_ref"],
            "auto_applied": bool(lip["auto_applied"]),
            "cad_file_modified": bool(lip["cad_file_modified"]),
            "row_count": lip["row_count"],
            "clearing_row_count": lip["clearing_row_count"],
            "non_clearing_row_count": lip["non_clearing_row_count"],
            "current_lid_lip_thickness_mm": base_geom["current_lid_lip_thickness_mm"],
            "baseline_r2_slicer_pla_grams": base_geom["baseline_r2_slicer_pla_grams"],
            "baseline_solid_stl_pla_ceiling_grams": base_geom["baseline_solid_stl_pla_ceiling_grams"],
            "board_dimensions_mm": [base_geom["board_l_mm"], base_geom["board_w_mm"]],
            "vertical_z_clearance_above_board_mm": base_geom["vertical_z_clearance_above_board_mm"],
            "board_clearance_note": lip["board_clearance_note"],
            "min_clearing_by_extrusion_width_mm": lip["min_clearing_option_by_extrusion_width_mm"],
            "rows": lip_rows,
        },
    }


def parts_data(root: Path = ROOT, out: Path | None = None) -> dict:
    """The print cards, readiness metadata, parameters, and rendered STL/GLB/preview files."""
    materials = bom.load_materials(root / "bom" / "materials.json")
    catalog = bom.load_catalog(root / "bom" / "catalog.json", materials)
    readiness = _load_readiness(root)
    readiness_by_id = {row["id"]: row for row in readiness.get("parts", [])} if readiness else {}
    rows = []
    for part in parts.load_parts(root / "cad", catalog):
        row = {k: v for k, v in asdict(part).items() if k != "params"}
        row["params"] = [asdict(p) for p in part.params]
        row["scad"] = f"parts/{part.file}"
        row["stl"] = f"parts/{part.id}.stl" if out and (out / "parts" / f"{part.id}.stl").is_file() else None
        row["glb"] = f"parts/{part.id}.glb" if out and (out / "parts" / f"{part.id}.glb").is_file() else None
        row["preview_png"] = (
            f"parts/{part.id}-turntable.png"
            if out and (out / "parts" / f"{part.id}-turntable.png").is_file()
            else None
        )
        row["catalog"] = _catalog_grams(catalog.get(part.catalog_item)) if part.catalog_item else None
        row["readiness"] = readiness_by_id.get(part.id)
        rows.append(row)
    readiness_meta = None
    if readiness is not None:
        readiness_meta = {
            "schema": readiness.get("schema"),
            "disclaimer": readiness.get("disclaimer"),
            "level_definitions": readiness.get("level_definitions", []),
            "max_automated_level": readiness.get("max_automated_level"),
            "r5_manual_only": readiness.get("r5_manual_only", True),
            "printer_profile": readiness.get("printer_profile"),
            "hole_suggestions": readiness.get("hole_suggestions"),
            "summary": readiness.get("summary"),
        }
    return {
        "parts": rows,
        "density": parts.DENSITY,
        "viewer": bool(out and (out / "assets/vendor/three/three.module.js").is_file()),
        "openscad": bool(out and (out / OPENSCAD_JS).is_file()),
        "previews": any(bool(row["preview_png"]) for row in rows),
        "readiness_meta": readiness_meta,
    }


_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")


def _inline(text: str) -> str:
    """Escape text, then turn markdown code, bold and links into HTML. Repo paths link to GitHub."""
    out = html.escape(text, quote=False)
    out = _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _BOLD.sub(r"<strong>\1</strong>", out)

    def link(m: re.Match) -> str:
        url = html.unescape(m.group(2))
        if not re.match(r"https?://", url):
            url = f"{REPO_URL}/blob/main/{url}"
        return f'<a href="{html.escape(url)}">{m.group(1)}</a>'

    return _LINK.sub(link, out)


def markdown_section(markdown: str, heading: str) -> str:
    """One '## heading' section of a markdown file as HTML: paragraphs and bullet lists only."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", markdown, re.S | re.M)
    if match is None:
        raise ValueError(f"no '## {heading}' section")
    parts = []
    for block in re.split(r"\n\s*\n", match.group(1).strip()):
        lines = block.splitlines()
        if all(line.startswith("- ") for line in lines):
            parts.append("<ul>" + "".join(f"<li>{_inline(line[2:])}</li>" for line in lines) + "</ul>")
        else:
            parts.append(f"<p>{_inline(' '.join(lines))}</p>")
    return "\n".join(parts)


def _commit(root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def check_integrity(data: bytes, integrity: str) -> None:
    algorithm, _, expected = integrity.partition("-")
    if algorithm != "sha512":
        raise ValueError(f"unsupported integrity {integrity!r}")
    actual = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    if actual != expected:
        raise ValueError("downloaded package does not match its pinned sha512 hash")


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def default_cache() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "follow-me-site"


def fetch_vendor(dest: Path, cache: Path, vendor: dict = VENDOR, download=_download) -> list[str]:
    """Copy the pinned library files into dest. Tarballs are cached and checked on every use."""
    written = []
    for spec in vendor.values():
        cached = cache / Path(urlparse(spec["url"]).path).name
        data = cached.read_bytes() if cached.is_file() else download(spec["url"])
        check_integrity(data, spec["integrity"])
        if not cached.is_file():
            cache.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
        if "file" in spec:  # a single file, copied as it is
            path = dest / spec["file"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            written.append(spec["file"])
            continue
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member, target in spec["files"].items():
                handle = tar.extractfile(member)  # read named members only; nothing is unpacked
                if handle is None:
                    raise ValueError(f"{member} is not a file in {spec['url']}")
                path = dest / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(handle.read())
                written.append(target)
    return written


def render_parts(out: Path, root: Path = ROOT) -> str:
    """Render every part's default STL into out/parts with Node.js and the fetched OpenSCAD."""
    node = shutil.which("node")
    openscad = out / OPENSCAD_JS
    if node is None or not openscad.is_file():
        raise RuntimeError("rendering parts needs Node.js on the PATH and a build made with --vendor")
    result = subprocess.run(
        [node, str(root / "tools" / "render_parts.mjs"), str(openscad), str(root / "cad"), str(out / "parts")],
        capture_output=True, text=True, timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"rendering parts failed:\n{result.stdout}{result.stderr}")
    return result.stdout


def render_previews(out: Path, root: Path = ROOT) -> str:
    """Render build-time Blender turntable PNG previews and GLB models from out/parts/*.stl."""
    blender = shutil.which("blender")
    if blender is None:
        raise RuntimeError(
            "rendering previews needs blender on the PATH; install pinned tools with `bash tools/install_fab_tools.sh`"
        )
    env = os.environ.copy()
    # Keep system /usr/bin ahead of user Python shims so distro Blender resolves its matching libpython stdlib.
    env["PATH"] = f"/usr/bin:/bin:{env.get('PATH', '')}"
    result = subprocess.run(
        [
            blender,
            "--background",
            "--python",
            str(root / "tools" / "render_blender_previews.py"),
            "--",
            str(root / "cad"),
            str(out / "parts"),
            str(out / "parts"),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"rendering Blender previews failed:\n{result.stdout}{result.stderr}")
    json_lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    return ("\n".join(json_lines) + "\n") if json_lines else ""


def _prepare(out: Path) -> None:
    if out.exists():
        if (out / MARKER).exists():
            shutil.rmtree(out)
        elif any(out.iterdir()):
            raise ValueError(f"{out} is not empty and was not made by this builder; not replacing it")
    out.mkdir(parents=True, exist_ok=True)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


def build(
    out: Path,
    root: Path = ROOT,
    vendor: bool = False,
    render: bool = False,
    previews: bool = False,
    cache: Path | None = None,
) -> list[str]:
    """Write the site into out and return the files written, relative to out."""
    out = Path(out)
    _prepare(out)
    shutil.copytree(root / "site", out, dirs_exist_ok=True)
    (out / "parts").mkdir(exist_ok=True)
    for source in sorted((root / "cad").glob("*.scad")):
        shutil.copy2(source, out / "parts" / source.name)
    if vendor or render or previews:
        fetch_vendor(out / "assets" / "vendor", cache or default_cache())
    if render or previews:
        print(render_parts(out, root), end="")
    if previews:
        print(render_previews(out, root), end="")
    parts_payload = parts_data(root, out)
    _write_json(out / "data" / "parts.json", parts_payload)
    spc_payload = spc_summary_data(root)
    if spc_payload is not None:
        _write_json(out / "data" / "spc_summary.json", spc_payload)
    _write_json(out / "data" / "costs.json", costs_data(root))
    _write_json(out / "data" / "replay-example.json", replay_data(root))
    _write_json(out / "data" / "sim-example.json", sim_example_data())
    _write_json(out / "data" / "sim-example-camera.json", sim_example_data("camera"))
    _write_json(out / "data" / "sim-example-before.json", sim_example_data("before"))
    for preset_id in PRESET_IDS:
        _write_json(out / "data" / f"scenario-{preset_id}.json", scenario_data(preset_id))
    _write_json(out / "data" / "scenario-catalog.json", {"presets": scenario_catalog()})
    audit_examples = audit_examples_data()
    _write_json(out / "data" / "audit-example-inspect.json", audit_examples["inspect"])
    _write_json(out / "data" / "audit-example-baseline.json", audit_examples["baseline"])
    _write_json(out / "data" / "audit-example-diff.json", audit_examples["diff"])
    _write_json(out / "data" / "audit-example-gate.json", audit_examples["gate"])
    shutil.copy2(root / "examples" / "replay.example.json", out / "data" / "replay.example.json")
    package = out / "py" / "follow_me"
    package.mkdir(parents=True)
    for name in PY_MODULES:
        shutil.copy2(root / "src" / "follow_me" / f"{name}.py", package / f"{name}.py")
    _write_json(out / "py" / "manifest.json", {"files": [f"{name}.py" for name in PY_MODULES]})
    commit = _commit(root)
    built = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _write_json(out / "data" / "build.json", {
        "commit": commit, "built": built, "python": (out / PYODIDE_JS).is_file(),
        "camera": (out / PYODIDE_JS).is_file() and all((out / f).is_file() for f in CAMERA_FILES),
        "scenario3d": (out / "assets/vendor/three/three.module.js").is_file(),
        "previews": parts_payload["previews"],
    })

    index = out / "index.html"
    text = index.read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    for placeholder, heading in README_BLOCKS.items():
        if placeholder not in text:
            raise ValueError(f"site/index.html is missing {placeholder}")
        text = text.replace(placeholder, markdown_section(readme, heading))
    index.write_text(text, encoding="utf-8")

    (out / ".nojekyll").write_text("", encoding="utf-8")  # serve files as they are
    (out / MARKER).write_text("built by follow_me.website\n", encoding="utf-8")
    return sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())


def main(argv: list[str]) -> int:
    flags = {a for a in argv[1:] if a.startswith("--")}
    unknown = flags - {"--vendor", "--render-parts", "--render-previews"}
    paths = [a for a in argv[1:] if not a.startswith("--")]
    if unknown or len(paths) > 1:
        print(
            "usage: python -m follow_me.website [OUT_DIR] [--vendor] [--render-parts] [--render-previews]",
            file=sys.stderr,
        )
        return 2
    out = Path(paths[0]) if paths else ROOT / "_site"
    previews = "--render-previews" in flags
    render = "--render-parts" in flags or previews
    files = build(out, vendor="--vendor" in flags or render, render=render, previews=previews)
    print(f"built {len(files)} files into {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

"""Tests for fabrication-001 readiness levels (R0-R5), STL geometry checks, PrusaSlicer
parsing, owner measurement validation, hole-gauge suggestions, and tool lockfile."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from follow_me import fabrication as fab

REPO = Path(__file__).resolve().parents[1]
READINESS_PATH = REPO / "fabrication" / "readiness.json"
PROFILE_PATH = REPO / "fabrication" / "printer-profile.json"
TEMPLATE_PATH = REPO / "fabrication" / "measurement-template.json"
LOCK_PATH = REPO / "fabrication" / "tools.lock.json"
INSTALL_SCRIPT = REPO / "tools" / "install_fab_tools.sh"

PINNED_READINESS_BYTES = 17884
PINNED_READINESS_SHA256 = "a2236f6a29098979b5ff26821ad4c0e4786116e09ecec57a19e41122d44460de"


def _make_box_stl(
    x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, *, omit_face: str | None = None
) -> bytes:
    """Build a valid binary STL for an axis-aligned box with outward-facing triangles."""
    v = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = {
        "bottom": ((0, 2, 1), (0, 3, 2)),
        "top": ((4, 5, 6), (4, 6, 7)),
        "front": ((0, 1, 5), (0, 5, 4)),
        "back": ((2, 3, 7), (2, 7, 6)),
        "left": ((0, 4, 7), (0, 7, 3)),
        "right": ((1, 2, 6), (1, 6, 5)),
    }
    tris = []
    for name, pair in faces.items():
        if name == omit_face:
            continue
        tris.extend(pair)
    out = bytearray(b"synthetic test box".ljust(80, b" "))
    out += struct.pack("<I", len(tris))
    for i, j, k in tris:
        a, b, c = v[i], v[j], v[k]
        out += struct.pack("<12fH", 0.0, 0.0, 0.0, *a, *b, *c, 0)
    return bytes(out)


def _merge_stls(*stls: bytes) -> bytes:
    bodies = [s[84:] for s in stls]
    total = sum(struct.unpack_from("<I", s, 80)[0] for s in stls)
    return b"merged test stl".ljust(80, b" ") + struct.pack("<I", total) + b"".join(bodies)


def test_committed_readiness_json_is_pinned_and_honest():
    raw = READINESS_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_READINESS_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_READINESS_SHA256

    data = json.loads(raw.decode("utf-8"))
    assert fab.canonical_json_bytes(data) == raw
    assert data["schema"] == fab.READINESS_SCHEMA
    assert data["max_automated_level"] == "R2"
    assert data["r5_manual_only"] is True
    assert data["printer_profile"]["assumed"] is True
    assert data["printer_profile"]["bed_mm"] == [220, 220, 250]
    assert data["printer_profile"]["nozzle_mm"] == 0.4

    parts_by_id = {p["id"]: p for p in data["parts"]}
    assert list(parts_by_id) == ["flex_test_bars", "fit_gauge", "thrust_stand", "tag_enclosure"]
    for part in parts_by_id.values():
        assert part["level"] == "R2"
        assert part["r0_designed"]["passed"] is True
        assert part["r1_geometry"]["passed"] is True
        assert part["r2_slicer"]["kind"] == "slicer_estimate"
        assert part["r2_slicer"]["measured"] is False
        assert part["r2_slicer"]["estimated_grams"] > 0
        assert part["r2_slicer"]["estimated_minutes"] > 0
        assert part["r3_printed"] is False
        assert part["r4_tested"] is False
        assert part["r5_released"] is False

    # Geometry findings: real overhangs on thrust_stand counterbores & tag_enclosure USB slot
    assert parts_by_id["flex_test_bars"]["geometry"]["overhang_flagged"] is False
    assert parts_by_id["fit_gauge"]["geometry"]["overhang_flagged"] is False
    assert parts_by_id["thrust_stand"]["geometry"]["overhang_flagged"] is True
    assert parts_by_id["tag_enclosure"]["geometry"]["overhang_flagged"] is True
    assert parts_by_id["tag_enclosure"]["thin_walls"]["flagged"] is True

    # Catalog discrepancy flags kept alongside original catalog estimates
    tag_cat = parts_by_id["tag_enclosure"]["catalog_comparison"]
    assert tag_cat["flagged"] is True
    assert tag_cat["catalog_estimate_kept"] is True
    assert tag_cat["catalog_grams"] == 25.0
    assert tag_cat["solid_max_grams_in_catalog_material"] < 15.0
    assert tag_cat["slicer_grams"] < 15.0

    stand_cat = parts_by_id["thrust_stand"]["catalog_comparison"]
    assert stand_cat["flagged"] is True
    assert stand_cat["catalog_estimate_kept"] is True
    assert stand_cat["catalog_grams"] == 80.0
    assert stand_cat["catalog_material"] == "PLA"
    assert stand_cat["slicer_material"] == "PETG"

    assert data["hole_suggestions"]["status"] == "waiting_for_fit_gauge_measurement"
    assert data["hole_suggestions"]["auto_applied"] is False
    assert data["summary"]["printed_count"] == 0
    assert data["summary"]["tested_count"] == 0
    assert data["summary"]["released_count"] == 0


def test_shipped_measurements_dir_has_no_unprinted_fake_records():
    assert list((REPO / "fabrication" / "measurements").glob("*.json")) == []
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    assert template["schema"] == fab.MEASUREMENT_SCHEMA
    assert template["printed"]["measured_grams"] is None
    assert template["test"]["completed"] is False


def test_stl_analyzer_checks_manifold_bed_fit_and_overhangs():
    profile = fab.load_printer_profile(PROFILE_PATH)
    cube = _make_box_stl(0, 0, 0, 10, 10, 10)
    stats = fab.analyze_stl(cube, profile)
    assert stats["closed_manifold"] is True
    assert stats["open_edges"] == 0
    assert stats["non_manifold_edges"] == 0
    assert stats["fits_bed"] is True
    assert stats["size_mm"] == [10.0, 10.0, 10.0]
    assert stats["volume_cm3"] == 1.0
    assert stats["overhang_flagged"] is False
    assert stats["overhang_area_mm2"] == 0.0

    # Open mesh missing top face fails closed_manifold
    open_box = _make_box_stl(0, 0, 0, 10, 10, 10, omit_face="top")
    open_stats = fab.analyze_stl(open_box, profile)
    assert open_stats["closed_manifold"] is False
    assert open_stats["open_edges"] == 4

    # Oversized box exceeds 220 mm bed
    wide_box = _make_box_stl(0, 0, 0, 230, 20, 10)
    wide_stats = fab.analyze_stl(wide_box, profile)
    assert wide_stats["closed_manifold"] is True
    assert wide_stats["fits_bed"] is False

    # Elevated ledge (2 disjoint boxes: one on bed z=0..5, one floating z=5..10) exposes 100 mm² overhang
    ledge = _merge_stls(_make_box_stl(0, 0, 0, 10, 10, 5), _make_box_stl(20, 0, 5, 30, 10, 10))
    ledge_stats = fab.analyze_stl(ledge, profile)
    assert ledge_stats["closed_manifold"] is True
    assert ledge_stats["overhang_flagged"] is True
    assert ledge_stats["overhang_area_mm2"] == 100.0
    assert ledge_stats["max_overhang_angle_deg"] == 90.0

    with pytest.raises(fab.FabricationError, match="header|binary STL"):
        fab.analyze_stl(b"too short", profile)


def test_parse_gcode_estimates_and_errors():
    sample = """
; generated by PrusaSlicer 2.7.2 on 2026-12-01 at 20:00:00 UTC
; filament used [mm] = 4673.50
; filament used [cm3] = 11.24
; filament used [g] = 13.94
; estimated printing time (normal mode) = 1h 17m 9s
"""
    parsed = fab.parse_gcode_estimates(sample)
    assert parsed["slicer_version"] == "2.7.2"
    assert parsed["estimated_grams"] == 13.94
    assert parsed["estimated_seconds"] == 3600 + 17 * 60 + 9
    assert parsed["estimated_minutes"] == 77.2
    assert parsed["filament_cm3"] == 11.24

    with pytest.raises(fab.FabricationError, match="missing filament"):
        fab.parse_gcode_estimates("; empty gcode\n")


def _sample_measurement(**overrides):
    base = {
        "schema": fab.MEASUREMENT_SCHEMA,
        "part_id": "fit_gauge",
        "recorded_by_role": "owner",
        "printed": {
            "date": "2026-12-02",
            "printer": "FAU Lab Prusa MK4",
            "material": "PLA",
            "layer_mm": 0.2,
            "walls": 3,
            "infill_pct": 20,
            "nozzle_mm": 0.4,
            "measured_grams": 4.9,
            "measured_minutes": 41,
            "parameter_overrides": {},
        },
        "test": {"completed": False, "passed": None, "date": None, "notes": ""},
        "hole_gauge_results": {"M2": 0.25, "M2.5": 0.3, "M3": 0.35, "M4": 0.45},
        "notes": "First print check",
    }
    base.update(overrides)
    return base


def test_measurements_promote_to_r3_and_r4_never_r5_and_emit_hole_suggestions(tmp_path):
    meas_dir = tmp_path / "measurements"
    meas_dir.mkdir()
    stl_dir = tmp_path / "stls"
    stl_dir.mkdir()
    # Provide simple closed STLs so R1 runs deterministically without external tools.
    for pid in ("flex_test_bars", "fit_gauge", "thrust_stand", "tag_enclosure"):
        (stl_dir / f"{pid}.stl").write_bytes(_make_box_stl(0, 0, 0, 40, 30, 10))

    # Printed but not yet tested -> R3
    (meas_dir / "fit_gauge.json").write_text(json.dumps(_sample_measurement()), encoding="utf-8")
    # Printed and test passed -> R4
    tested = _sample_measurement(
        part_id="flex_test_bars",
        hole_gauge_results=None,
        test={"completed": True, "passed": True, "date": "2026-12-02", "notes": "3 bars broke at 42 N across layers"},
    )
    (meas_dir / "flex_test_bars.json").write_text(json.dumps(tested), encoding="utf-8")
    # Printed and test FAILED -> remains R3, never R4
    failed_test = _sample_measurement(
        part_id="tag_enclosure",
        hole_gauge_results=None,
        test={"completed": True, "passed": False, "date": "2026-12-02", "notes": "Lid too tight on first print"},
    )
    (meas_dir / "tag_enclosure.json").write_text(json.dumps(failed_test), encoding="utf-8")

    scad_before = {p.name: p.read_bytes() for p in (REPO / "cad").glob("*.scad")}
    report = fab.build_readiness_report(
        stl_dir=stl_dir,
        measurements_dir=meas_dir,
        run_slicer=False,
    )
    by_id = {p["id"]: p for p in report["parts"]}
    assert by_id["fit_gauge"]["level"] == "R3"
    assert by_id["flex_test_bars"]["level"] == "R4"
    assert by_id["tag_enclosure"]["level"] == "R3"
    assert by_id["thrust_stand"]["level"] == "R1"
    assert all(p["r5_released"] is False for p in by_id.values())
    assert report["summary"]["released_count"] == 0

    # Hole-gauge suggestions appear for thrust_stand and tag_enclosure without editing .scad files
    hs = report["hole_suggestions"]
    assert hs["status"] == "suggestions_available"
    assert hs["auto_applied"] is False
    sug_map = {(s["part_id"], s["parameter"]): s for s in hs["suggestions"]}
    assert sug_map[("thrust_stand", "bolt_d")]["suggested_mm"] == 4.5
    assert sug_map[("thrust_stand", "motor_screw_d")]["suggested_mm"] == 3.4
    assert sug_map[("tag_enclosure", "fit")]["suggested_mm"] == 0.35
    assert sug_map[("tag_enclosure", "screw_pilot")]["suggested_mm"] == 1.65
    assert all(s["auto_applied"] is False and s["status"] == "suggestion_only" for s in sug_map.values())
    assert {p.name: p.read_bytes() for p in (REPO / "cad").glob("*.scad")} == scad_before


@pytest.mark.parametrize(
    "bad_patch, expected",
    [
        ({"level": "R5"}, "R5"),
        ({"released": True}, "R5"),
        ({"notes": "contact test@example.com"}, "email"),
        ({"notes": "call 561-555-1234"}, "phone"),
        ({"part_id": "nonexistent"}, "unknown part_id"),
        ({"recorded_by_role": ""}, "recorded_by_role"),
        ({"printed": {**_sample_measurement()["printed"], "date": "Dec 2"}}, "YYYY-MM-DD"),
        ({"printed": {**_sample_measurement()["printed"], "measured_grams": 0}}, "measured_grams"),
        ({"hole_gauge_results": {"M8": 0.2}}, "unknown hole_gauge_results"),
    ],
)
def test_measurement_validation_rejects_r5_pii_and_bad_values(bad_patch, expected):
    parts_by_id = {p.id: p for p in fab.parts_mod.load_parts()}
    payload = _sample_measurement(**bad_patch)
    with pytest.raises(fab.FabricationError, match=expected):
        fab.validate_measurement(payload, parts_by_id)


def test_tools_lock_and_install_script_dry_run():
    lock = fab.load_tools_lock(LOCK_PATH)
    ubuntu_pkgs = lock["profiles"]["ubuntu-24.04"]["apt_packages"]
    assert ubuntu_pkgs["prusa-slicer"] == "2.7.2+dfsg-1build2"
    assert ubuntu_pkgs["blender"] == "4.0.2+dfsg-1ubuntu8"
    assert ubuntu_pkgs["python3-numpy"] == "1:1.26.4+ds-6ubuntu1"

    res = subprocess.run(
        ["bash", str(INSTALL_SCRIPT), "--profile", "ubuntu-24.04", "--dry-run"],
        capture_output=True, text=True, check=True,
    )
    assert "prusa-slicer=2.7.2+dfsg-1build2" in res.stdout
    assert "blender=4.0.2+dfsg-1ubuntu8" in res.stdout
    assert "python3-numpy=1:1.26.4+ds-6ubuntu1" in res.stdout

    slicer_only = subprocess.run(
        ["bash", str(INSTALL_SCRIPT), "--profile", "ubuntu-24.04", "--slicer-only", "--dry-run"],
        capture_output=True, text=True, check=True,
    )
    assert "prusa-slicer=2.7.2+dfsg-1build2" in slicer_only.stdout
    assert "blender" not in slicer_only.stdout


@pytest.mark.skipif(shutil.which("prusa-slicer") is None, reason="prusa-slicer not installed")
def test_live_prusaslicer_slices_synthetic_stl(tmp_path):
    profile = fab.load_printer_profile(PROFILE_PATH)
    part = next(p for p in fab.parts_mod.load_parts() if p.id == "flex_test_bars")
    stl_path = tmp_path / "box.stl"
    stl_path.write_bytes(_make_box_stl(0, 0, 0, 40, 20, 4))
    est = fab.slice_part(part, stl_path, profile)
    assert est["kind"] == "slicer_estimate"
    assert est["measured"] is False
    assert est["estimated_grams"] > 0
    assert est["estimated_minutes"] > 0
    assert est["material"] == "PLA"

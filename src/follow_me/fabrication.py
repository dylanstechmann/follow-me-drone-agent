"""Fabrication readiness checker (R0-R5), geometry checks, PrusaSlicer R2 estimates,
owner measurement validation (R3-R4), hole-gauge suggestions, and catalog comparisons.

Standard library only, matching the rest of ``follow_me``.

Readiness levels:
  R0  Designed          .scad exists and Customizer parameters validate      (tool)
  R1  Geometry checked  Closed manifold STL, fits bed, walls/overhangs       (tool)
  R2  Slicer estimate   PrusaSlicer grams and minutes, labelled estimate     (tool)
  R3  Printed           Owner measurement file (date, printer, g, min)       (owner)
  R4  Tested            Owner measurement file with print-card test pass     (owner)
  R5  Released          Manual owner release only (NEVER set by tools)       (owner)

CLI:
  PYTHONPATH=src python3 -m follow_me.fabrication check  [--stl-dir DIR] [--out PATH]
  PYTHONPATH=src python3 -m follow_me.fabrication slice  [--stl-dir DIR] [--gcode-dir DIR]
  PYTHONPATH=src python3 -m follow_me.fabrication report [--stl-dir DIR] [--slice] [--out PATH]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from follow_me import bom, parts as parts_mod

ROOT = Path(__file__).resolve().parents[2]
FABRICATION_DIR = ROOT / "fabrication"
DEFAULT_PROFILE_PATH = FABRICATION_DIR / "printer-profile.json"
DEFAULT_LOCK_PATH = FABRICATION_DIR / "tools.lock.json"
DEFAULT_MEASUREMENTS_DIR = FABRICATION_DIR / "measurements"
DEFAULT_READINESS_PATH = FABRICATION_DIR / "readiness.json"

READINESS_SCHEMA = "follow-me-drone-agent/fabrication-readiness/1"
PROFILE_SCHEMA = "follow-me-drone-agent/printer-profile/1"
MEASUREMENT_SCHEMA = "follow-me-drone-agent/print-measurement/1"
LOCK_SCHEMA = "follow-me-drone-agent/fab-tools-lock/1"

LEVEL_ORDER = ("R0", "R1", "R2", "R3", "R4", "R5")
MAX_TOOL_LEVEL = "R2"
MAX_MEASUREMENT_LEVEL = "R4"

LEVEL_DEFINITIONS: tuple[dict[str, str], ...] = (
    {
        "level": "R0",
        "name": "Designed",
        "meaning": "The OpenSCAD file exists and its Customizer parameters validate.",
        "set_by": "tool",
    },
    {
        "level": "R1",
        "name": "Geometry checked",
        "meaning": "The STL mesh is closed/manifold, fits the printer bed, and thin walls and overhangs are flagged.",
        "set_by": "tool",
    },
    {
        "level": "R2",
        "name": "Slicer estimate",
        "meaning": "Grams and print minutes come from PrusaSlicer using a labelled assumed profile (estimates, not measurements).",
        "set_by": "tool",
    },
    {
        "level": "R3",
        "name": "Printed",
        "meaning": "An owner-created measurement file records date, printer, material, measured grams, and measured minutes.",
        "set_by": "owner",
    },
    {
        "level": "R4",
        "name": "Tested",
        "meaning": "An owner-created measurement file records a passing result for the test on the part's print card.",
        "set_by": "owner",
    },
    {
        "level": "R5",
        "name": "Released",
        "meaning": "Released by the owner by hand only. No tool, agent, or measurement file can ever set R5.",
        "set_by": "owner_manual_only",
    },
)

# Privacy checks matching tests/test_website.py and AGENTS.md group-order/public rules.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\b", re.IGNORECASE)
_TIME_PART_RE = re.compile(r"(\d+)\s*([dhms])")

# Wall/thickness Customizer parameter names inspected for DFM thin-wall checks.
_THICKNESS_PARAM_NAMES = frozenset({"wall", "floor_t", "lid_t", "thickness", "plate_t", "base_h"})
# Explicit hidden structural wall annotations in shipped .scad sources that are not Customizer sliders.
_SCAD_HIDDEN_WALL_PATTERNS: dict[str, tuple[tuple[str, float, str], ...]] = {
    "tag_enclosure": (
        ("lid_lip_thickness", 1.2, "Lid alignment lip ring (1.2 mm radial width in tag_enclosure.scad)"),
        ("strap_ear_thickness", 3.5, "Strap ear thickness (ear_t = 3.5 mm in tag_enclosure.scad)"),
    ),
    "thrust_stand": (
        ("motor_plate_ribs", 3.0, "Motor plate stiffening ribs (rib_w = 3.0 mm in thrust_stand.scad)"),
        ("clamp_tab_thickness", 6.0, "Base clamping tab thickness (tab_t = 6.0 mm in thrust_stand.scad)"),
    ),
}
_HOLE_GAUGE_SCREWS = ("M2", "M2.5", "M3", "M4")
_SCREW_NOMINAL_MM = {"M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M4": 4.0}


class FabricationError(ValueError):
    """Raised when fabrication inputs, STL files, or measurement files fail validation."""


def canonical_json_bytes(obj: Any) -> bytes:
    """Deterministic UTF-8 LF canonical JSON bytes."""
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_finite_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def load_printer_profile(path: Path = DEFAULT_PROFILE_PATH) -> dict[str, Any]:
    """Load and validate a printer profile JSON."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != PROFILE_SCHEMA:
        raise FabricationError(f"{path}: expected schema {PROFILE_SCHEMA!r}, got {data.get('schema')!r}")
    bed = data.get("bed_mm")
    if not isinstance(bed, list) or len(bed) != 3 or not all(_is_finite_number(x) and x > 0 for x in bed):
        raise FabricationError(f"{path}: bed_mm must be 3 positive numbers")
    for key in ("nozzle_mm", "extrusion_width_mm", "min_wall_mm", "default_layer_mm", "overhang_flag_area_mm2"):
        if not _is_finite_number(data.get(key)) or data[key] <= 0:
            raise FabricationError(f"{path}: {key} must be a positive number")
    threshold = data.get("overhang_threshold_deg")
    if not _is_finite_number(threshold) or not (0 < threshold < 90):
        raise FabricationError(f"{path}: overhang_threshold_deg must be between 0 and 90")
    materials = data.get("materials")
    if not isinstance(materials, dict) or not materials:
        raise FabricationError(f"{path}: materials must be a non-empty mapping")
    for mat_name, mat in materials.items():
        if not isinstance(mat, dict):
            raise FabricationError(f"{path}: material {mat_name!r} must be an object")
        for req in ("density_g_cm3", "filament_diameter_mm", "nozzle_temp_c", "bed_temp_c"):
            if not _is_finite_number(mat.get(req)) or mat[req] <= 0:
                raise FabricationError(f"{path}: material {mat_name!r} needs positive {req}")
    if not isinstance(data.get("assumed"), bool):
        raise FabricationError(f"{path}: assumed must be a boolean")
    return data


def load_tools_lock(path: Path = DEFAULT_LOCK_PATH) -> dict[str, Any]:
    """Load and validate fabrication/tools.lock.json."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != LOCK_SCHEMA:
        raise FabricationError(f"{path}: expected schema {LOCK_SCHEMA!r}")
    if "ubuntu-24.04" not in data.get("profiles", {}):
        raise FabricationError(f"{path}: missing ubuntu-24.04 profile")
    return data


def analyze_stl(stl_bytes: bytes, profile: dict[str, Any]) -> dict[str, Any]:
    """Pure-stdlib geometry check on a binary STL mesh.

    Checks closed manifoldness (each undirected edge shared by two oppositely
    oriented half-edges), positive volume, printer-bed fit, and unsupported
    overhangs beyond ``profile['overhang_threshold_deg']`` from vertical.
    """
    if len(stl_bytes) < 84:
        raise FabricationError("STL is shorter than the 84-byte binary header")
    triangles = struct.unpack_from("<I", stl_bytes, 80)[0]
    expected_len = 84 + triangles * 50
    if len(stl_bytes) != expected_len or triangles == 0:
        raise FabricationError(
            f"expected binary STL with {triangles} triangles ({expected_len} bytes), got {len(stl_bytes)} bytes"
        )

    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf
    signed_volume_6 = 0.0
    degenerate_triangles = 0

    # Directed edge counts keyed by sorted vertex pair -> [forward_count, reverse_count].
    edge_counts: dict[tuple[tuple[int, int, int], tuple[int, int, int]], list[int]] = defaultdict(lambda: [0, 0])
    # Collect triangle face geometry for overhang calculation once bbox_min_z is known.
    faces: list[tuple[float, float, float]] = []  # (area_mm2, unit_nz, max_tri_z)

    scale = 10000.0  # 0.0001 mm quantization for vertex welding
    for rec in struct.iter_unpack("<12fH", stl_bytes[84:]):
        ax, ay, az, bx, by, bz, cx, cy, cz = rec[3:12]
        if ax < min_x:
            min_x = ax
        if bx < min_x:
            min_x = bx
        if cx < min_x:
            min_x = cx
        if ay < min_y:
            min_y = ay
        if by < min_y:
            min_y = by
        if cy < min_y:
            min_y = cy
        if az < min_z:
            min_z = az
        if bz < min_z:
            min_z = bz
        if cz < min_z:
            min_z = cz
        if ax > max_x:
            max_x = ax
        if bx > max_x:
            max_x = bx
        if cx > max_x:
            max_x = cx
        if ay > max_y:
            max_y = ay
        if by > max_y:
            max_y = by
        if cy > max_y:
            max_y = cy
        if az > max_z:
            max_z = az
        if bz > max_z:
            max_z = bz
        if cz > max_z:
            max_z = cz

        signed_volume_6 += (
            ax * (by * cz - bz * cy)
            - ay * (bx * cz - bz * cx)
            + az * (bx * cy - by * cx)
        )

        # Face normal from vertex winding (b - a) x (c - a)
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if norm <= 1e-12:
            degenerate_triangles += 1
        else:
            area = 0.5 * norm
            faces.append((area, nz / norm, max(az, bz, cz)))

        va = (round(ax * scale), round(ay * scale), round(az * scale))
        vb = (round(bx * scale), round(by * scale), round(bz * scale))
        vc = (round(cx * scale), round(cy * scale), round(cz * scale))
        for p, q in ((va, vb), (vb, vc), (vc, va)):
            if p == q:
                continue
            if p < q:
                edge_counts[(p, q)][0] += 1
            else:
                edge_counts[(q, p)][1] += 1

    open_edges = 0
    non_manifold_edges = 0
    for fwd, rev in edge_counts.values():
        total = fwd + rev
        if total == 1:
            open_edges += 1
        elif total != 2 or fwd != 1 or rev != 1:
            non_manifold_edges += 1

    signed_volume_mm3 = signed_volume_6 / 6.0
    volume_cm3 = abs(signed_volume_mm3) / 1000.0
    size_mm = [round(max_x - min_x, 2), round(max_y - min_y, 2), round(max_z - min_z, 2)]
    bed_mm = profile["bed_mm"]
    fits_bed = all(size_mm[i] <= bed_mm[i] + 1e-6 for i in range(3))
    bed_margin_mm = [round(bed_mm[i] - size_mm[i], 2) for i in range(3)]

    threshold_deg = float(profile["overhang_threshold_deg"])
    flag_area_mm2 = float(profile["overhang_flag_area_mm2"])
    overhang_triangles = 0
    overhang_area_mm2 = 0.0
    non_bed_area_mm2 = 0.0
    max_overhang_angle_deg = 0.0
    bed_z_tol = min_z + 0.05

    for area, unit_nz, tri_max_z in faces:
        if tri_max_z <= bed_z_tol and unit_nz < -0.99:
            continue  # bottom face resting on the build plate
        non_bed_area_mm2 += area
        if unit_nz < 0.0:
            angle_deg = math.degrees(math.asin(min(1.0, max(0.0, -unit_nz))))
            if angle_deg > max_overhang_angle_deg:
                max_overhang_angle_deg = angle_deg
            if angle_deg > threshold_deg + 0.1:
                overhang_triangles += 1
                overhang_area_mm2 += area

    overhang_share_pct = round((100.0 * overhang_area_mm2 / non_bed_area_mm2) if non_bed_area_mm2 > 0 else 0.0, 2)
    overhang_flagged = overhang_area_mm2 >= flag_area_mm2
    closed_manifold = open_edges == 0 and non_manifold_edges == 0 and signed_volume_mm3 > 0

    solid_mass_g = {
        mat_name: round(volume_cm3 * float(mat["density_g_cm3"]), 2)
        for mat_name, mat in sorted(profile["materials"].items())
    }

    return {
        "bed_margin_mm": bed_margin_mm,
        "closed_manifold": closed_manifold,
        "degenerate_triangles": degenerate_triangles,
        "fits_bed": fits_bed,
        "max_overhang_angle_deg": round(max_overhang_angle_deg, 1),
        "min_z_mm": round(min_z, 3),
        "non_manifold_edges": non_manifold_edges,
        "open_edges": open_edges,
        "overhang_area_mm2": round(overhang_area_mm2, 2),
        "overhang_flagged": overhang_flagged,
        "overhang_share_pct": overhang_share_pct,
        "overhang_threshold_deg": threshold_deg,
        "overhang_triangles": overhang_triangles,
        "signed_volume_positive": signed_volume_mm3 > 0,
        "size_mm": size_mm,
        "solid_mass_g": solid_mass_g,
        "stl_sha256": sha256_bytes(stl_bytes),
        "triangles": triangles,
        "volume_cm3": round(volume_cm3, 3),
    }


def check_thin_walls(part: parts_mod.Part, stl_stats: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Flag structural dimensions thinner than 2x nozzle or below the card's perimeter width."""
    min_wall_mm = float(profile["min_wall_mm"])
    perimeter_width_mm = round(part.walls * float(profile["extrusion_width_mm"]), 2)
    checked_features: list[dict[str, Any]] = []
    errors: list[str] = []
    advisories: list[str] = []

    def _record(name: str, thickness_mm: float, source: str) -> None:
        status = "ok"
        if thickness_mm < min_wall_mm:
            status = "error_below_min_wall"
            errors.append(
                f"{name} ({thickness_mm:g} mm) is below minimum printable wall {min_wall_mm:g} mm (2x nozzle)"
            )
        elif thickness_mm < perimeter_width_mm:
            status = "advisory_below_card_perimeters"
            advisories.append(
                f"{name} ({thickness_mm:g} mm) is below {part.walls} walls x "
                f"{profile['extrusion_width_mm']:g} mm ({perimeter_width_mm:g} mm); prints with fewer perimeters"
            )
        checked_features.append(
            {
                "feature": name,
                "source": source,
                "status": status,
                "thickness_mm": round(float(thickness_mm), 3),
            }
        )

    for p in part.params:
        if p.name in _THICKNESS_PARAM_NAMES and _is_finite_number(p.default):
            _record(p.name, float(p.default), f"cad/{part.file}:param")

    for name, val, desc in _SCAD_HIDDEN_WALL_PATTERNS.get(part.id, ()):
        _record(name, val, desc)

    min_axis = min(stl_stats["size_mm"])
    if min_axis < min_wall_mm:
        errors.append(f"overall mesh minimum dimension ({min_axis:g} mm) is below {min_wall_mm:g} mm")

    return {
        "advisories": advisories,
        "checked_features": checked_features,
        "errors": errors,
        "flagged": bool(errors or advisories),
        "min_wall_mm": min_wall_mm,
        "recommended_perimeter_width_mm": perimeter_width_mm,
    }


def choose_slicer_material(part: parts_mod.Part, profile: dict[str, Any]) -> tuple[str, str]:
    """Select the primary filament material from a print card for assumed R2 slicing."""
    text = part.material.upper()
    available = set(profile["materials"])
    # Check earliest explicit mention in the print card's material field.
    matches: list[tuple[int, str]] = []
    for mat in sorted(available):
        idx = text.find(mat)
        if idx >= 0:
            matches.append((idx, mat))
    if matches:
        matches.sort(key=lambda pair: (pair[0], pair[1]))
        chosen = matches[0][1]
        return chosen, f"primary material named on print card ({part.material})"
    fallback = "PLA" if "PLA" in available else sorted(available)[0]
    return fallback, f"assumed default material ({fallback}); print card leaves material open ({part.material})"


def parse_infill_pct(infill_text: str) -> int:
    match = _PERCENT_RE.search(infill_text)
    if not match:
        raise FabricationError(f"could not parse infill percentage from {infill_text!r}")
    pct = round(float(match.group(1)))
    if not (0 <= pct <= 100):
        raise FabricationError(f"infill percentage {pct} out of range 0..100")
    return pct


def parse_gcode_estimates(gcode_text: str) -> dict[str, Any]:
    """Extract PrusaSlicer filament and print-time estimates from exported G-code comments."""
    version_match = re.search(r"^;\s*generated by PrusaSlicer\s+([^\s]+)", gcode_text, re.M)
    grams_match = re.search(r"^;\s*filament used \[g\]\s*=\s*([0-9.]+)", gcode_text, re.M)
    cm3_match = re.search(r"^;\s*filament used \[cm3\]\s*=\s*([0-9.]+)", gcode_text, re.M)
    mm_match = re.search(r"^;\s*filament used \[mm\]\s*=\s*([0-9.]+)", gcode_text, re.M)
    time_match = re.search(r"^;\s*estimated printing time \(normal mode\)\s*=\s*(.+)$", gcode_text, re.M)

    if not grams_match or not time_match:
        raise FabricationError("PrusaSlicer G-code is missing filament [g] or estimated printing time comments")

    time_label = time_match.group(1).strip()
    total_seconds = 0
    for amount, unit in _TIME_PART_RE.findall(time_label):
        val = int(amount)
        if unit == "d":
            total_seconds += val * 86400
        elif unit == "h":
            total_seconds += val * 3600
        elif unit == "m":
            total_seconds += val * 60
        elif unit == "s":
            total_seconds += val
    if total_seconds <= 0:
        raise FabricationError(f"could not parse positive print time from {time_label!r}")

    grams = round(float(grams_match.group(1)), 2)
    cm3 = round(float(cm3_match.group(1)), 2) if cm3_match else None
    mm = round(float(mm_match.group(1)), 1) if mm_match else None
    if grams <= 0:
        raise FabricationError(f"parsed non-positive filament mass {grams}")

    return {
        "estimated_grams": grams,
        "estimated_minutes": round(total_seconds / 60.0, 1),
        "estimated_seconds": total_seconds,
        "estimated_time_label": time_label,
        "filament_cm3": cm3,
        "filament_mm": mm,
        "slicer_version": version_match.group(1) if version_match else "unknown",
    }


def slice_part(
    part: parts_mod.Part,
    stl_path: Path,
    profile: dict[str, Any],
    *,
    slicer_bin: str | None = None,
    gcode_dir: Path | None = None,
) -> dict[str, Any]:
    """Run headless PrusaSlicer CLI on one part STL and return a labelled R2 estimate."""
    exe = slicer_bin or shutil.which("prusa-slicer")
    if not exe:
        raise FabricationError(
            "prusa-slicer not found on PATH; install pinned tools with `bash tools/install_fab_tools.sh --slicer-only`"
        )
    if not stl_path.is_file():
        raise FabricationError(f"missing STL file {stl_path}")

    material_name, material_basis = choose_slicer_material(part, profile)
    mat_spec = profile["materials"][material_name]
    infill_pct = parse_infill_pct(part.infill)
    bed_x, bed_y, _ = profile["bed_mm"]
    supports_enabled = part.supports.strip().lower() not in ("none", "no", "false", "0")

    def _run(out_path: Path) -> dict[str, Any]:
        cmd = [
            exe,
            "--export-gcode",
            f"--layer-height={part.layer_mm}",
            f"--first-layer-height={part.layer_mm}",
            f"--perimeters={part.walls}",
            f"--fill-density={infill_pct}%",
            f"--nozzle-diameter={profile['nozzle_mm']}",
            f"--filament-density={mat_spec['density_g_cm3']}",
            f"--filament-diameter={mat_spec['filament_diameter_mm']}",
            f"--temperature={mat_spec['nozzle_temp_c']}",
            f"--bed-temperature={mat_spec['bed_temp_c']}",
            f"--bed-shape=0x0,{bed_x}x0,{bed_x}x{bed_y},0x{bed_y}",
            f"--center={bed_x / 2:g},{bed_y / 2:g}",
            "--support-material" if supports_enabled else "--no-support-material",
            "--loglevel=1",
            "-o",
            str(out_path),
            str(stl_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if result.returncode != 0 or not out_path.is_file():
            raise FabricationError(
                f"prusa-slicer failed for {part.id} (exit {result.returncode}): {result.stderr or result.stdout}"
            )
        parsed = parse_gcode_estimates(out_path.read_text(encoding="utf-8", errors="replace"))
        return {
            **parsed,
            "assumed_profile_id": profile["profile_id"],
            "disclaimer": (
                "Slicer estimate from the labelled generic printer profile; "
                "not weighed or timed on physical hardware."
            ),
            "infill_pct": infill_pct,
            "kind": "slicer_estimate",
            "layer_mm": part.layer_mm,
            "material": material_name,
            "material_basis": material_basis,
            "measured": False,
            "nozzle_mm": profile["nozzle_mm"],
            "supports_enabled": supports_enabled,
            "walls": part.walls,
        }

    if gcode_dir is not None:
        gcode_dir.mkdir(parents=True, exist_ok=True)
        return _run(gcode_dir / f"{part.id}.gcode")
    with tempfile.TemporaryDirectory(prefix="follow-me-slice-") as tmp:
        return _run(Path(tmp) / f"{part.id}.gcode")


def _catalog_entry(part: parts_mod.Part, catalog: dict[str, bom.Item]) -> dict[str, Any] | None:
    if not part.catalog_item:
        return None
    item = catalog.get(part.catalog_item)
    if item is None or not item.make:
        return None
    for key, kg in item.make["inputs"].items():
        if key in ("pla_per_kg", "petg_per_kg"):
            return {
                "catalog_grams": round(kg * 1000.0, 1),
                "catalog_item": item.id,
                "catalog_material": key.split("_")[0].upper(),
                "catalog_name": item.name,
            }
    return None


def compare_catalog(
    part: parts_mod.Part,
    stl_stats: dict[str, Any],
    slicer_estimate: dict[str, Any] | None,
    catalog: dict[str, bom.Item],
) -> dict[str, Any] | None:
    """Compare catalog placeholder mass against solid STL max mass and R2 slicer estimate.

    Never edits bom/catalog.json: keeps catalog estimates alongside slicer estimates
    and flags discrepancies for review until real printed weights exist.
    """
    entry = _catalog_entry(part, catalog)
    if entry is None:
        return None
    cat_g = float(entry["catalog_grams"])
    cat_mat = entry["catalog_material"]
    solid_g = stl_stats["solid_mass_g"].get(cat_mat)
    reasons: list[str] = []

    if solid_g is not None and solid_g < cat_g:
        reasons.append(
            f"Catalog estimate ({cat_g:g} g {cat_mat}) exceeds 100% solid STL mass (~{solid_g:g} g {cat_mat})."
        )

    delta_g = None
    delta_pct = None
    slicer_g = None
    slicer_mat = None
    if slicer_estimate is not None:
        slicer_g = float(slicer_estimate["estimated_grams"])
        slicer_mat = str(slicer_estimate["material"])
        delta_g = round(slicer_g - cat_g, 2)
        delta_pct = round(100.0 * delta_g / cat_g, 1) if cat_g > 0 else 0.0
        if abs(delta_pct) >= 20.0:
            direction = "below" if delta_g < 0 else "above"
            reasons.append(
                f"Slicer estimate ({slicer_g:g} g {slicer_mat}) is {abs(delta_pct):g}% {direction} "
                f"the parts catalog estimate ({cat_g:g} g {cat_mat})."
            )
        if slicer_mat != cat_mat:
            reasons.append(
                f"Print card specifies {slicer_mat}, while bom/catalog.json costs {entry['catalog_item']} in {cat_mat}."
            )

    return {
        **entry,
        "catalog_estimate_kept": True,
        "delta_grams": delta_g,
        "delta_pct": delta_pct,
        "flag_reasons": reasons,
        "flagged": bool(reasons),
        "policy": "Keep bom/catalog.json estimate alongside slicer estimate until a real printed weight is recorded.",
        "slicer_grams": slicer_g,
        "slicer_material": slicer_mat,
        "solid_max_grams_in_catalog_material": solid_g,
    }


def _scan_privacy(obj: Any, source: str) -> None:
    if isinstance(obj, str):
        if _EMAIL_RE.search(obj):
            raise FabricationError(f"{source}: contains email-like text (public records must use roles only)")
        if _PHONE_RE.search(obj):
            raise FabricationError(f"{source}: contains phone-like text (public records must use roles only)")
    elif isinstance(obj, dict):
        for v in obj.values():
            _scan_privacy(v, source)
    elif isinstance(obj, list):
        for item in obj:
            _scan_privacy(item, source)


def validate_measurement(
    data: dict[str, Any],
    parts_by_id: dict[str, parts_mod.Part],
    source: str = "measurement",
) -> dict[str, Any]:
    """Validate an owner-created print/test measurement record (R3 / R4).

    Enforces privacy (no emails/phones), rejects any automated R5 release claim,
    and checks all required print and optional test / hole-gauge fields.
    """
    if not isinstance(data, dict):
        raise FabricationError(f"{source}: measurement must be a JSON object")
    if data.get("schema") != MEASUREMENT_SCHEMA:
        raise FabricationError(f"{source}: expected schema {MEASUREMENT_SCHEMA!r}, got {data.get('schema')!r}")
    if data.get("level") == "R5" or data.get("released") is True:
        raise FabricationError(
            f"{source}: R5 (Released) cannot be set by tools, agents, or measurement files; manual owner release only"
        )
    _scan_privacy(data, source)

    part_id = data.get("part_id")
    if part_id not in parts_by_id:
        raise FabricationError(f"{source}: unknown part_id {part_id!r}")
    role = data.get("recorded_by_role")
    if not isinstance(role, str) or not role.strip():
        raise FabricationError(f"{source}: recorded_by_role must be a non-empty role string (no personal names)")

    printed = data.get("printed")
    if not isinstance(printed, dict):
        raise FabricationError(f"{source}: printed must be an object")
    if not _DATE_RE.match(str(printed.get("date", ""))):
        raise FabricationError(f"{source}: printed.date must be YYYY-MM-DD")
    for req_str in ("printer", "material"):
        if not isinstance(printed.get(req_str), str) or not printed[req_str].strip():
            raise FabricationError(f"{source}: printed.{req_str} must be a non-empty string")
    for req_num in ("measured_grams", "measured_minutes"):
        val = printed.get(req_num)
        if not _is_finite_number(val) or val <= 0:
            raise FabricationError(f"{source}: printed.{req_num} must be a positive number")

    test_block = data.get("test") or {}
    if not isinstance(test_block, dict):
        raise FabricationError(f"{source}: test must be an object")
    completed = bool(test_block.get("completed", False))
    passed = test_block.get("passed")
    if completed:
        if not isinstance(passed, bool):
            raise FabricationError(f"{source}: test.passed must be true or false when test.completed is true")
        if not _DATE_RE.match(str(test_block.get("date", ""))):
            raise FabricationError(f"{source}: test.date must be YYYY-MM-DD when test.completed is true")
        if not isinstance(test_block.get("notes"), str) or not test_block["notes"].strip():
            raise FabricationError(f"{source}: test.notes must describe the print-card test outcome")

    hole_results = data.get("hole_gauge_results")
    normalized_holes: dict[str, float | None] = {}
    if hole_results is not None:
        if not isinstance(hole_results, dict):
            raise FabricationError(f"{source}: hole_gauge_results must be an object")
        unknown_screws = set(hole_results) - set(_HOLE_GAUGE_SCREWS)
        if unknown_screws:
            raise FabricationError(f"{source}: unknown hole_gauge_results keys {sorted(unknown_screws)}")
        for screw in _HOLE_GAUGE_SCREWS:
            raw_val = hole_results.get(screw)
            if raw_val is None:
                normalized_holes[screw] = None
                continue
            if isinstance(raw_val, dict):
                raw_val = raw_val.get("clearance_mm")
            if not _is_finite_number(raw_val) or not (0.0 <= float(raw_val) <= 1.5):
                raise FabricationError(f"{source}: hole_gauge_results.{screw} must be between 0.0 and 1.5 mm")
            normalized_holes[screw] = round(float(raw_val), 3)

    return {
        "hole_gauge_results": normalized_holes if hole_results is not None else None,
        "notes": str(data.get("notes", "")).strip(),
        "part_id": part_id,
        "printed": {
            "date": str(printed["date"]),
            "infill_pct": printed.get("infill_pct"),
            "layer_mm": printed.get("layer_mm"),
            "material": printed["material"].strip(),
            "measured_grams": round(float(printed["measured_grams"]), 2),
            "measured_minutes": round(float(printed["measured_minutes"]), 1),
            "nozzle_mm": printed.get("nozzle_mm"),
            "parameter_overrides": printed.get("parameter_overrides") or {},
            "printer": printed["printer"].strip(),
            "walls": printed.get("walls"),
        },
        "recorded_by_role": role.strip(),
        "schema": MEASUREMENT_SCHEMA,
        "source_file": source,
        "test": {
            "completed": completed,
            "date": str(test_block["date"]) if completed else None,
            "notes": str(test_block.get("notes", "")).strip(),
            "passed": passed if completed else None,
        },
    }


def load_measurements(
    measurements_dir: Path,
    parts_by_id: dict[str, parts_mod.Part],
) -> dict[str, dict[str, Any]]:
    """Load and validate all owner measurement JSON files from ``measurements_dir``."""
    loaded: dict[str, dict[str, Any]] = {}
    if not measurements_dir.is_dir():
        return loaded
    for path in sorted(measurements_dir.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        rec = validate_measurement(raw, parts_by_id, source=path.name)
        part_id = rec["part_id"]
        if part_id in loaded:
            raise FabricationError(f"duplicate measurement file for part {part_id!r} ({path.name})")
        loaded[part_id] = rec
    return loaded


def _snap_to_slider(value: float, p: parts_mod.Param) -> float:
    assert p.min is not None and p.max is not None and p.step is not None
    clamped = min(p.max, max(p.min, value))
    steps = round((clamped - p.min) / p.step)
    snapped = p.min + steps * p.step
    digits = len(str(p.step).split(".")[1]) if "." in str(p.step) else 0
    return round(min(p.max, max(p.min, snapped)), digits)


def suggest_hole_sizes(
    measurements_by_part: dict[str, dict[str, Any]],
    parts_by_id: dict[str, parts_mod.Part],
) -> dict[str, Any]:
    """Derive non-automatic parameter suggestions for thrust_stand and tag_enclosure
    from owner-recorded fit_gauge clearance results. Never modifies any .scad file.
    """
    fit_rec = measurements_by_part.get("fit_gauge")
    holes = (fit_rec or {}).get("hole_gauge_results") or {}
    measured_screws = {k: v for k, v in holes.items() if v is not None}
    if not measured_screws:
        return {
            "auto_applied": False,
            "note": (
                "Print fit_gauge.scad first and record the sliding-fit clearances in "
                "fabrication/measurements/fit_gauge.json to unlock suggested hole sizes for "
                "thrust_stand (bolt_d, motor_screw_d) and tag_enclosure (fit, M2 screw_pilot). "
                "Suggestions are never applied automatically."
            ),
            "status": "waiting_for_fit_gauge_measurement",
            "suggestions": [],
        }

    suggestions: list[dict[str, Any]] = []

    def _param_lookup(part_id: str, param_name: str) -> parts_mod.Param | None:
        part = parts_by_id.get(part_id)
        if not part:
            return None
        return next((p for p in part.params if p.name == param_name), None)

    if "M4" in measured_screws:
        p = _param_lookup("thrust_stand", "bolt_d")
        if p is not None:
            raw_mm = _SCREW_NOMINAL_MM["M4"] + measured_screws["M4"]
            suggested = _snap_to_slider(raw_mm, p)
            suggestions.append(
                {
                    "auto_applied": False,
                    "basis": f"M4 nominal 4.0 mm + measured fit_gauge M4 clearance {measured_screws['M4']:g} mm = {raw_mm:.2f} mm (snapped to {p.step:g} mm slider step).",
                    "current_default_mm": p.default,
                    "parameter": "bolt_d",
                    "parameter_kind": "customizer_slider",
                    "part_id": "thrust_stand",
                    "slider_step_mm": p.step,
                    "source_screw": "M4",
                    "status": "suggestion_only",
                    "suggested_mm": suggested,
                }
            )

    if "M3" in measured_screws:
        p = _param_lookup("thrust_stand", "motor_screw_d")
        if p is not None:
            raw_mm = _SCREW_NOMINAL_MM["M3"] + measured_screws["M3"]
            suggested = _snap_to_slider(raw_mm, p)
            suggestions.append(
                {
                    "auto_applied": False,
                    "basis": f"M3 nominal 3.0 mm + measured fit_gauge M3 clearance {measured_screws['M3']:g} mm = {raw_mm:.2f} mm (snapped to {p.step:g} mm slider step).",
                    "current_default_mm": p.default,
                    "parameter": "motor_screw_d",
                    "parameter_kind": "customizer_slider",
                    "part_id": "thrust_stand",
                    "slider_step_mm": p.step,
                    "source_screw": "M3",
                    "status": "suggestion_only",
                    "suggested_mm": suggested,
                }
            )

    fit_source = "M3" if "M3" in measured_screws else ("M2" if "M2" in measured_screws else None)
    if fit_source is not None:
        p = _param_lookup("tag_enclosure", "fit")
        if p is not None:
            raw_mm = measured_screws[fit_source]
            suggested = _snap_to_slider(raw_mm, p)
            suggestions.append(
                {
                    "auto_applied": False,
                    "basis": (
                        f"Starting lid push-fit clearance derived from measured {fit_source} clearance "
                        f"({raw_mm:g} mm, snapped to {p.step:g} mm slider step); verify lid retention on a test print."
                    ),
                    "current_default_mm": p.default,
                    "parameter": "fit",
                    "parameter_kind": "customizer_slider",
                    "part_id": "tag_enclosure",
                    "slider_step_mm": p.step,
                    "source_screw": fit_source,
                    "status": "suggestion_only",
                    "suggested_mm": suggested,
                }
            )

    if "M2" in measured_screws and "tag_enclosure" in parts_by_id:
        # tag_enclosure.scad uses hidden `screw_pilot = 1.7` for M2 self-tapping posts (baseline assumes 0.3 mm clearance).
        m2_clr = measured_screws["M2"]
        shifted = round(min(2.0, max(1.4, 1.7 + (m2_clr - 0.3))), 2)
        suggestions.append(
            {
                "auto_applied": False,
                "basis": (
                    f"Hidden variable screw_pilot (default 1.7 mm for M2 self-tapping posts) adjusted by "
                    f"measured M2 clearance shift ({m2_clr:g} - 0.30 mm) -> {shifted:g} mm; requires manual review in cad/tag_enclosure.scad."
                ),
                "current_default_mm": 1.7,
                "parameter": "screw_pilot",
                "parameter_kind": "hidden_scad_variable",
                "part_id": "tag_enclosure",
                "slider_step_mm": None,
                "source_screw": "M2",
                "status": "suggestion_only",
                "suggested_mm": shifted,
            }
        )

    return {
        "auto_applied": False,
        "measured_clearances_mm": measured_screws,
        "note": (
            "Derived from owner-recorded fit_gauge measurements. Suggestions are NEVER applied automatically; "
            "review and test before changing cad/*.scad defaults."
        ),
        "source_measurement": fit_rec["source_file"],
        "status": "suggestions_available",
        "suggestions": suggestions,
    }


def compute_readiness_level(
    *,
    r0_passed: bool,
    r1_passed: bool,
    r2_passed: bool,
    measurement: dict[str, Any] | None,
) -> tuple[str, str]:
    """Compute highest attained readiness level (R0-R4; NEVER R5)."""
    if not r0_passed:
        raise FabricationError("part failed R0 (Designed) validation")
    if measurement is not None:
        if measurement["test"]["completed"] and measurement["test"]["passed"] is True:
            return "R4", "Tested"
        return "R3", "Printed"
    if r1_passed and r2_passed:
        return "R2", "Slicer estimate"
    if r1_passed:
        return "R1", "Geometry checked"
    return "R0", "Designed"


def build_readiness_report(
    *,
    root: Path = ROOT,
    stl_dir: Path | None = None,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    lock_path: Path = DEFAULT_LOCK_PATH,
    measurements_dir: Path = DEFAULT_MEASUREMENTS_DIR,
    run_slicer: bool = False,
    slicer_bin: str | None = None,
    gcode_dir: Path | None = None,
    slicer_results_override: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the complete deterministic fabrication readiness report (R0-R4; never R5)."""
    profile = load_printer_profile(profile_path)
    tools_lock = load_tools_lock(lock_path)
    materials = bom.load_materials(root / "bom" / "materials.json")
    catalog = bom.load_catalog(root / "bom" / "catalog.json", materials)
    loaded_parts = parts_mod.load_parts(root / "cad", catalog)
    parts_by_id = {p.id: p for p in loaded_parts}
    measurements = load_measurements(measurements_dir, parts_by_id)

    resolved_stl_dir = stl_dir
    if resolved_stl_dir is None:
        candidate = root / "_site" / "parts"
        if candidate.is_dir():
            resolved_stl_dir = candidate

    part_rows: list[dict[str, Any]] = []
    for part in loaded_parts:
        scad_path = root / "cad" / part.file
        scad_sha = sha256_bytes(scad_path.read_bytes())
        stl_path = (resolved_stl_dir / f"{part.id}.stl") if resolved_stl_dir else None
        stl_stats = None
        thin_walls = None
        r1_passed = False
        r1_flags: list[str] = []

        if stl_path is not None and stl_path.is_file():
            stl_stats = analyze_stl(stl_path.read_bytes(), profile)
            thin_walls = check_thin_walls(part, stl_stats, profile)
            r1_passed = bool(
                stl_stats["closed_manifold"]
                and stl_stats["fits_bed"]
                and not thin_walls["errors"]
            )
            if not stl_stats["closed_manifold"]:
                r1_flags.append(
                    f"Mesh is not closed/manifold (open_edges={stl_stats['open_edges']}, "
                    f"non_manifold_edges={stl_stats['non_manifold_edges']})."
                )
            if not stl_stats["fits_bed"]:
                r1_flags.append(
                    f"Part size {stl_stats['size_mm']} mm exceeds assumed bed {profile['bed_mm']} mm."
                )
            if stl_stats["overhang_flagged"]:
                r1_flags.append(
                    f"Unsupported overhang area {stl_stats['overhang_area_mm2']} mm² "
                    f"({stl_stats['overhang_triangles']} triangles, max {stl_stats['max_overhang_angle_deg']}° "
                    f"from vertical, threshold {stl_stats['overhang_threshold_deg']}°)."
                )
            r1_flags.extend(thin_walls["errors"])
            r1_flags.extend(thin_walls["advisories"])

        slicer_est = None
        if slicer_results_override is not None and part.id in slicer_results_override:
            slicer_est = slicer_results_override[part.id]
        elif run_slicer and stl_path is not None and stl_path.is_file():
            slicer_est = slice_part(
                part,
                stl_path,
                profile,
                slicer_bin=slicer_bin,
                gcode_dir=gcode_dir,
            )

        r2_passed = slicer_est is not None and slicer_est.get("estimated_grams", 0) > 0
        measurement = measurements.get(part.id)
        level, level_name = compute_readiness_level(
            r0_passed=True,
            r1_passed=r1_passed,
            r2_passed=r2_passed,
            measurement=measurement,
        )

        cat_cmp = (
            compare_catalog(part, stl_stats, slicer_est, catalog)
            if stl_stats is not None
            else None
        )

        part_rows.append(
            {
                "card_status": part.status,
                "catalog_comparison": cat_cmp,
                "file": f"cad/{part.file}",
                "gate": part.gate,
                "geometry": stl_stats,
                "id": part.id,
                "level": level,
                "level_name": level_name,
                "measurement": measurement,
                "param_count": len(part.params),
                "r0_designed": {
                    "param_count": len(part.params),
                    "passed": True,
                    "scad_sha256": scad_sha,
                },
                "r1_geometry": {
                    "checked": stl_stats is not None,
                    "flags": r1_flags,
                    "passed": r1_passed,
                },
                "r2_slicer": slicer_est,
                "r3_printed": measurement is not None,
                "r4_tested": bool(measurement and measurement["test"]["completed"] and measurement["test"]["passed"]),
                "r5_released": False,
                "thin_walls": thin_walls,
                "title": part.title,
            }
        )

    hole_suggestions = suggest_hole_sizes(measurements, parts_by_id)
    flagged_catalog = [
        row["id"]
        for row in part_rows
        if row["catalog_comparison"] and row["catalog_comparison"]["flagged"]
    ]
    flagged_overhangs = [
        row["id"]
        for row in part_rows
        if row["geometry"] and row["geometry"]["overhang_flagged"]
    ]
    level_counts = {lvl: sum(1 for row in part_rows if row["level"] == lvl) for lvl in LEVEL_ORDER}

    return {
        "disclaimer": (
            "AI-assisted personal hobby and learning fabrication readiness report. "
            "Tools can set only R0-R2; R2 slicer grams and minutes are estimates from an assumed "
            "generic printer profile. R3-R4 require owner-recorded physical measurement files, "
            "and R5 (Released) can never be set by any tool or agent. None of these parts is a flight part."
        ),
        "hole_suggestions": hole_suggestions,
        "level_definitions": list(LEVEL_DEFINITIONS),
        "max_automated_level": MAX_TOOL_LEVEL,
        "parts": part_rows,
        "printer_profile": {
            "assumed": profile["assumed"],
            "assumption_note": profile["assumption_note"],
            "bed_mm": profile["bed_mm"],
            "min_wall_mm": profile["min_wall_mm"],
            "name": profile["name"],
            "nozzle_mm": profile["nozzle_mm"],
            "overhang_threshold_deg": profile["overhang_threshold_deg"],
            "profile_id": profile["profile_id"],
        },
        "r5_manual_only": True,
        "schema": READINESS_SCHEMA,
        "summary": {
            "catalog_discrepancies": flagged_catalog,
            "level_counts": level_counts,
            "overhang_flagged_parts": flagged_overhangs,
            "part_count": len(part_rows),
            "printed_count": sum(1 for r in part_rows if r["r3_printed"]),
            "released_count": 0,
            "tested_count": sum(1 for r in part_rows if r["r4_tested"]),
        },
        "toolchain_lock": {
            "openscad_wasm": tools_lock["openscad_wasm"]["version"],
            "ubuntu_24_04_apt": tools_lock["profiles"]["ubuntu-24.04"]["apt_packages"],
        },
    }


def format_summary_text(report: dict[str, Any]) -> str:
    """Human-readable terminal table of part readiness, geometry flags, and slicer estimates."""
    lines = [
        f"Fabrication readiness ({report['schema']}) — profile: {report['printer_profile']['name']}",
        f"Levels: R0-R2 tool-checked, R3-R4 owner measurements, R5 manual owner release only.",
        "",
    ]
    for p in report["parts"]:
        geo = p["geometry"]
        slc = p["r2_slicer"]
        size_s = "x".join(f"{x:g}" for x in geo["size_mm"]) + " mm" if geo else "no STL"
        slc_s = (
            f"{slc['estimated_grams']} g {slc['material']}, {slc['estimated_minutes']} min ({slc['estimated_time_label']}) [ESTIMATE]"
            if slc
            else "not sliced"
        )
        lines.append(f"- {p['id']:16s}  [{p['level']} {p['level_name']}]  {size_s:22s}  {slc_s}")
        for flag in p["r1_geometry"]["flags"]:
            lines.append(f"    geometry flag: {flag}")
        cat = p["catalog_comparison"]
        if cat and cat["flagged"]:
            for reason in cat["flag_reasons"]:
                lines.append(f"    catalog flag:  {reason}")
    hs = report["hole_suggestions"]
    lines.append("")
    lines.append(f"Hole-gauge suggestions: {hs['status']} (auto_applied={hs['auto_applied']})")
    for s in hs["suggestions"]:
        lines.append(
            f"  - {s['part_id']}.{s['parameter']}: default {s['current_default_mm']} mm -> "
            f"suggested {s['suggested_mm']} mm ({s['source_screw']}, {s['status']})"
        )
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m follow_me.fabrication",
        description="Fabrication readiness checker (R0-R4; R5 manual only), STL geometry audit, and PrusaSlicer R2 estimates.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--stl-dir", type=Path, default=None, help="Directory with rendered <part_id>.stl files (default: _site/parts)")
        p.add_argument("--profile", type=Path, default=DEFAULT_PROFILE_PATH, help="Printer profile JSON")
        p.add_argument("--measurements-dir", type=Path, default=DEFAULT_MEASUREMENTS_DIR, help="Owner measurement JSON directory")

    p_check = sub.add_parser("check", help="Run R0/R1 geometry & measurement checks")
    _add_common(p_check)
    p_check.add_argument("--json", action="store_true", help="Print canonical JSON instead of text summary")

    p_slice = sub.add_parser("slice", help="Run headless PrusaSlicer for R2 estimates")
    _add_common(p_slice)
    p_slice.add_argument("--slicer-bin", default=None, help="Path to prusa-slicer binary")
    p_slice.add_argument("--gcode-dir", type=Path, default=None, help="Optional directory to keep exported G-code files")

    p_report = sub.add_parser("report", help="Generate or verify fabrication/readiness.json")
    _add_common(p_report)
    p_report.add_argument("--slice", action="store_true", help="Invoke PrusaSlicer headless for R2 estimates")
    p_report.add_argument("--slicer-bin", default=None, help="Path to prusa-slicer binary")
    p_report.add_argument("--gcode-dir", type=Path, default=None, help="Optional directory to keep exported G-code files")
    p_report.add_argument("--out", type=Path, default=DEFAULT_READINESS_PATH, help="Output readiness JSON path")
    p_report.add_argument("--check", action="store_true", help="Check that --out matches freshly built canonical JSON bytes")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "check":
            report = build_readiness_report(
                stl_dir=args.stl_dir,
                profile_path=args.profile,
                measurements_dir=args.measurements_dir,
                run_slicer=False,
            )
            if args.json:
                sys.stdout.write(canonical_json_bytes(report).decode("utf-8"))
            else:
                sys.stdout.write(format_summary_text(report))
            bad = [p["id"] for p in report["parts"] if p["r1_geometry"]["checked"] and not p["r1_geometry"]["passed"]]
            return 1 if bad else 0

        if args.command == "slice":
            report = build_readiness_report(
                stl_dir=args.stl_dir,
                profile_path=args.profile,
                measurements_dir=args.measurements_dir,
                run_slicer=True,
                slicer_bin=args.slicer_bin,
                gcode_dir=args.gcode_dir,
            )
            estimates = {p["id"]: p["r2_slicer"] for p in report["parts"]}
            if any(v is None for v in estimates.values()):
                raise FabricationError("missing STL files; render parts first with follow_me.website --render-parts")
            sys.stdout.write(canonical_json_bytes(estimates).decode("utf-8"))
            return 0

        if args.command == "report":
            report = build_readiness_report(
                stl_dir=args.stl_dir,
                profile_path=args.profile,
                measurements_dir=args.measurements_dir,
                run_slicer=args.slice,
                slicer_bin=args.slicer_bin,
                gcode_dir=args.gcode_dir,
            )
            payload = canonical_json_bytes(report)
            if args.check:
                if not args.out.is_file():
                    print(f"MISSING: {args.out}", file=sys.stderr)
                    return 1
                existing = args.out.read_bytes()
                if existing != payload:
                    print(
                        f"DRIFT: {args.out} (committed={sha256_bytes(existing)[:12]}, fresh={sha256_bytes(payload)[:12]})",
                        file=sys.stderr,
                    )
                    return 1
                print(f"OK: {args.out} ({len(payload)} bytes, sha256={sha256_bytes(payload)})")
                return 0
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(payload)
            print(f"Wrote {args.out} ({len(payload)} bytes, sha256={sha256_bytes(payload)})")
            sys.stdout.write(format_summary_text(report))
            return 0
    except FabricationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

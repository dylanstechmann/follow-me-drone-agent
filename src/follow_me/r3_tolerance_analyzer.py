"""Deterministic R3 benchtop tolerance envelope analyzer, offline dry-run measurement
validator, solid-STL mass/DFM proofs, and Florida Day-2 convective storm charging/scouting
coupling for ``follow-me-drone-agent`` (``settlement-006``).

Pure Python standard library (Python 3.11+ compatible, ``timezone.utc``). Reads only local
repository artifacts (``examples/settlement-006/scenario.json``, ``cad/parts.json``,
``cad/*.scad``, ``fabrication/readiness.json``, ``fabrication/printer-profile.json``,
``fabrication/measurement-template.json``, ``bom/catalog.json``, and
``examples/settlement-002/contribution.json``); never modifies ``bom/*.json``,
``fabrication/readiness.json``, or ``fabrication/measurements/*`` and never reads sibling
repository paths at runtime.

AI-assisted personal hobby and learning module. All tolerance envelopes, dry-run validation
vectors, solid-STL mass proofs, lip-clearance remediation options, recurring WO-DRN-001
spares budgets, and Florida convective-storm charging/scouting couplings are synthetic and
illustrative R0/R2 planning artifacts only (agent-run; no owner review is recorded).
Nothing has flown; all four OpenSCAD parts remain ``status: "unprinted"``
(``r3_printed=false``, ``r4_tested=false``, ``r5_released=false``,
``owner_measurement_pending=true``), ``BG-001..015`` remain UNRESOLVED, ``sustainability``
remains ``not_assessed``, ``physical_flight_ready`` remains ``false``, and
``habitability_assessed`` remains ``false``.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer emit --out examples/settlement-006/r3-tolerance-and-weather-analysis.json
  PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer check
"""

from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
from pathlib import Path
import re
import sys
from typing import Any

from follow_me import bom
from follow_me import fabrication as fab
from follow_me import parts as parts_mod
from follow_me import settlement_006_contract as contract

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

ANALYSIS_SCHEMA = "follow-me-drone-r3-tolerance-and-weather-analysis/1"

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-006" / "scenario.json"
DEFAULT_SETTLEMENT_002_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_CAD_DIR = ROOT / "cad"
DEFAULT_READINESS_PATH = ROOT / "fabrication" / "readiness.json"
DEFAULT_PRINTER_PROFILE_PATH = ROOT / "fabrication" / "printer-profile.json"
DEFAULT_MEASUREMENT_TEMPLATE_PATH = ROOT / "fabrication" / "measurement-template.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"
DEFAULT_ANALYSIS_OUT_PATH = (
    ROOT / "examples" / "settlement-006" / "r3-tolerance-and-weather-analysis.json"
)
VENDORED_CONTRACT_PATH = Path(__file__).resolve().parent / "settlement_006_contract.py"

EXPECTED_SCENARIO_BYTES = 16069
EXPECTED_SCENARIO_SHA256 = (
    "ede4fbba0218b1fc2a05c4cf329e0730f952c81094161a45395d13ed16e92ff8"
)
EXPECTED_CONTRACT_BYTES = 96957
EXPECTED_CONTRACT_SHA256 = (
    "334ecabac318a5b1de02e80c9c0de48862f680bea3ca8269428d02e5cadc6aca"
)

DEFAULT_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.r3_tolerance_analyzer emit "
    "--out examples/settlement-006/r3-tolerance-and-weather-analysis.json"
)

# Recommended physical print/qualification order matching cad/parts.json.
CAD_PART_SPECS: tuple[tuple[str, str, int], ...] = (
    ("flex_test_bars", "material_spool_flexural_qualification", 12),
    ("fit_gauge", "bench_fastener_clearance_qualification", 12),
    ("thrust_stand", "bench_motor_and_mount_qualification_jig", 12),
    ("tag_enclosure", "rider_companion_tag_enclosure_and_mount", 8),
)
BOM_AIRFRAME_MOUNT_SPECS: tuple[tuple[str, str, int], ...] = (
    ("frame_printed_petg", "airframe_petg_chassis_spare", 8),
    ("guard_printed_set", "airframe_propeller_guard_set_spare", 4),
    ("cam_mount_printed", "optical_camera_mount_spare", 4),
)

# Dimensional pass-fail tolerance envelopes (mm) by part for assumed 0.4 mm nozzle / 0.2 mm layer.
PART_DIM_TOLERANCES_MM: dict[str, dict[str, Decimal]] = {
    "flex_test_bars": {
        "xy_tol_mm": Decimal("0.3"),
        "z_tol_mm": Decimal("0.2"),
    },
    "fit_gauge": {
        "xy_tol_mm": Decimal("0.25"),
        "z_tol_mm": Decimal("0.2"),
    },
    "thrust_stand": {
        "xy_tol_mm": Decimal("0.3"),
        "z_tol_mm": Decimal("0.2"),
    },
    "tag_enclosure": {
        "xy_tol_mm": Decimal("0.25"),
        "z_tol_mm": Decimal("0.2"),
    },
}

# Mass & print-time tolerance ratios relative to assumed-profile R2 PrusaSlicer estimates.
MASS_NOMINAL_LOW_FACTOR = Fraction(85, 100)  # -15% nominal lower pass bound
MASS_NOMINAL_HIGH_FACTOR = Fraction(115, 100)  # +15% nominal upper pass bound (capped at solid STL)
MASS_HARD_LOW_FACTOR = Fraction(50, 100)  # -50% hard sanity floor (under-extrusion / wrong part)
TIME_NOMINAL_LOW_FACTOR = Fraction(75, 100)  # -25% faster printer speed/accel
TIME_NOMINAL_HIGH_FACTOR = Fraction(140, 100)  # +40% slower printer speed/accel
TIME_HARD_LOW_FACTOR = Fraction(25, 100)  # hard sanity floor
TIME_HARD_HIGH_FACTOR = Fraction(300, 100)  # hard sanity ceiling

# OCE WO-DRN-001 workshop slot constants (contract reference only; zero sibling reads).
OCE_WORK_ORDER_ID = "WO-DRN-001"
OCE_SLOT_CATEGORY = "drone_airframe_and_mount_spares"
OCE_COMMISSIONING_JOB_ID = "DRONE-PRINTABLE-SPARES-KIT"
OCE_STATION_ID = "BAY-FAB-01"
OCE_SLOT_HOURS_PER_DAY = Fraction(1, 2)
OCE_SLOT_HOURS_PER_WEEK = Fraction(7, 2)
SETUP_HOURS_PER_JOB = Fraction(1, 4)
UNMODELED_BOM_FDM_RATE_G_PER_HOUR = Fraction(15, 1)
DEFAULT_CAD_WASTE_HIGH = Fraction(6, 5)

# Reference 4S 1500 mAh LiPo charging & Florida weather/storm constants (exact Fractions).
RURAL_FLORIDA_FLIGHT_HOURS_PER_WEEK = Fraction(12, 1)
RFA_OPERATING_DAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)
RFA_REST_DAY = "Sunday"
PACK_NOMINAL_WH = Fraction(222, 10)  # 14.8 V * 1.5 Ah = 22.2 Wh
PACK_USABLE_DOD = Fraction(80, 100)  # 80% usable = 17.76 Wh/pack
CHARGER_EFFICIENCY = Fraction(85, 100)  # 85% balance-charger efficiency placeholder
PACKS_PER_FLIGHT_HOUR = 6  # 10 min/pack reference endurance

RFA_SOLAR_POWER_KW = Fraction(1, 1)
RFA_NOMINAL_CHARGE_START_MIN = 690  # 11:30
RFA_NOMINAL_CHARGE_END_MIN = 750  # 12:30
RFA_MITIGATED_PRESTORM_START_MIN = 690  # 11:30
RFA_MITIGATED_PRESTORM_END_MIN = 720  # 12:00
RFA_MORNING_FLIGHT_START_MIN = 360  # 06:00
RFA_MORNING_FLIGHT_END_MIN = 600  # 10:00
RFA_BASE_STORM_OUTAGE_START_MIN = 900  # 15:00
RFA_BASE_STORM_OUTAGE_END_MIN = 1140  # 19:00
RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN = 720  # 12:00
RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN = 1140  # 19:00
RFA_WET_INTERVAL11_CURTAILED_BEFORE_KWH = Fraction(266, 10)  # 26.6 kWh (11:00-12:00 wet season)
RFA_WET_INTERVAL11_CURTAILED_AFTER_KWH = Fraction(17794613, 1000000)  # 17.794613 kWh
RFA_WET_DAILY_CURTAILED_KWH = Fraction(78, 1)  # 78 kWh/day wet-season curtailed solar
RFA_POST_STORM_SCOUT_MIN_LOW = 30  # 3 packs
RFA_POST_STORM_SCOUT_MIN_HIGH = 60  # 6 packs

# Strict PII & R5-rejection patterns for offline dry-run measurement validation.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?:\+\d{1,3}[-.\s]?)?\(?\b\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"
)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_STREET_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.]+(?:\s+[A-Za-z0-9.]+){0,3}\s+"
    r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Way|Pkwy|Parkway)\b",
    re.IGNORECASE,
)
_ROLE_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_PERSONAL_NAME_RE = re.compile(r"\b[A-Z][a-z]{1,20}\s+[A-Z][a-z]{1,20}\b")
_R5_STRING_RE = re.compile(
    r"\b(?:r5_released\s*[:=]\s*true|level\s*[:=]\s*['\"]?r5['\"]?|mark(?:ed)?\s+as\s+r5|release(?:d)?\s+to\s+r5|promote\s+to\s+r5)\b",
    re.IGNORECASE,
)
_LIP_OFFSET_RE = re.compile(
    r"translate\(\[\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*-1\s*\]\)\s*"
    r"rounded_box\(lip_l\s*-\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*lip_w\s*-\s*([0-9]+(?:\.[0-9]+)?)",
    re.S,
)

ANALYSIS_DISCLAIMER = (
    "AI-assisted personal hobby and learning R3 benchtop tolerance envelope analysis, "
    "offline dry-run measurement validator verification, solid-STL mass/DFM proofs, and "
    "Florida wet / Day-2 convective outage (12:00-19:00) charging and post-storm scouting "
    "coupling for follow-me-drone-agent (settlement-006, zone: drone-ops). All tolerance "
    "envelopes, solid-STL comparisons, lip-clearance options, WO-DRN-001 recurring spares "
    "budgets, and storm-mitigation windows are synthetic and illustrative R0/R2 planning "
    "analyses only (agent-run; no owner review is recorded). Nothing has flown; all four "
    "OpenSCAD parts remain status: unprinted (r3_printed=false, r4_tested=false, "
    "r5_released=false, owner_measurement_pending=true; R2 PrusaSlicer estimates only "
    "under assumed profile generic-fdm-220-0.4mm), and R5 (Released) can never be set by "
    "any tool, agent, or measurement file. BG-001..015 remain UNRESOLVED, sustainability "
    "remains not_assessed, physical_flight_ready remains false, habitability_assessed "
    "remains false, and no flight, safety, regulatory, fabrication, or hardware readiness "
    "is claimed."
)


def _fmt_frac(value: Fraction) -> str:
    """Format an exact ``Fraction`` to canonical <=6 dp string via ``ROUND_HALF_EVEN``."""
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    return contract.fmt_decimal(dec)


def _fmt_pct_4dp(ratio: Fraction) -> str:
    """Format an exact ratio as a <=4 dp percentage string (``ROUND_HALF_EVEN``)."""
    pct = (Decimal(ratio.numerator * 100) / Decimal(ratio.denominator)).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_EVEN
    )
    return contract.fmt_decimal(pct)


def _fmt_hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _interval_overlap_minutes(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def verify_vendored_contract_pin(path: Path = VENDORED_CONTRACT_PATH) -> str:
    """Verify byte length and SHA-256 of vendored ``settlement_006_contract.py``."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if len(raw) != EXPECTED_CONTRACT_BYTES:
        raise contract.ContractError(
            f"{path}: vendored contract byte-length mismatch "
            f"(expected {EXPECTED_CONTRACT_BYTES}, got {len(raw)})"
        )
    if actual_sha != EXPECTED_CONTRACT_SHA256:
        raise contract.ContractError(
            f"{path}: vendored contract SHA-256 mismatch "
            f"(expected {EXPECTED_CONTRACT_SHA256}, got {actual_sha})"
        )
    return actual_sha


def load_scenario_v6(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify vendored ``settlement-006`` scenario."""
    raw = path.read_bytes()
    actual_sha = contract.sha256_bytes(raw)
    if verify_pin:
        if len(raw) != EXPECTED_SCENARIO_BYTES:
            raise contract.ContractError(
                f"{path}: byte-length mismatch (expected {EXPECTED_SCENARIO_BYTES}, "
                f"got {len(raw)})"
            )
        if actual_sha != EXPECTED_SCENARIO_SHA256:
            raise contract.ContractError(
                f"{path}: SHA-256 mismatch (expected {EXPECTED_SCENARIO_SHA256}, "
                f"got {actual_sha})"
            )
    return contract.load_scenario(path)


def _load_readiness_by_part_id(
    readiness_path: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    obj, _ = contract.load_strict_json(readiness_path)
    if not isinstance(obj, dict) or obj.get("schema") != fab.READINESS_SCHEMA:
        raise contract.ContractError(
            f"expected {fab.READINESS_SCHEMA} at {readiness_path}"
        )
    parts_list = obj.get("parts")
    if not isinstance(parts_list, list):
        raise contract.ContractError(f"{readiness_path}: missing parts list")
    by_id: dict[str, dict[str, Any]] = {}
    for entry in parts_list:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            by_id[entry["id"]] = entry
    return by_id, obj


def _extract_bom_filament_grams(item: bom.Item) -> tuple[Fraction, Fraction, str]:
    if not isinstance(item.make, dict) or not isinstance(item.make.get("inputs"), dict):
        raise contract.ContractError(f"bom/catalog.json item {item.id!r} missing make.inputs")
    filament_inputs = {
        k: Fraction(str(v)) * item.qty
        for k, v in item.make["inputs"].items()
        if k.endswith("_per_kg")
    }
    if len(filament_inputs) != 1:
        raise contract.ContractError(
            f"bom/catalog.json item {item.id!r} expected single *_per_kg input, "
            f"got {sorted(filament_inputs)}"
        )
    mat_key, kg_val = next(iter(filament_inputs.items()))
    return kg_val * 1000, Fraction(str(item.make.get("waste_high", 1))), mat_key


def _parse_tag_enclosure_lip_mm(cad_dir: Path) -> Decimal:
    """Deterministically parse the hardcoded lid alignment lip width from ``cad/tag_enclosure.scad``."""
    scad_text = (cad_dir / "tag_enclosure.scad").read_text(encoding="utf-8")
    match = _LIP_OFFSET_RE.search(scad_text)
    if not match:
        raise contract.ContractError(
            "cad/tag_enclosure.scad: could not parse lid alignment lip thickness"
        )
    lip_x = Decimal(match.group(1))
    lip_y = Decimal(match.group(2))
    span_x = Decimal(match.group(3))
    span_y = Decimal(match.group(4))
    if lip_x != lip_y or span_x != lip_x * 2 or span_y != lip_y * 2:
        raise contract.ContractError(
            "cad/tag_enclosure.scad: inconsistent lid alignment lip offsets"
        )
    return lip_x


_HOST_WORKSPACE_ROOT = "/" + "workspace"
_HOST_WORKSPACE_PREFIX = _HOST_WORKSPACE_ROOT + "/"


def _scan_strict_pii_and_paths(obj: Any, path_prefix: str = "payload") -> tuple[list[str], list[str]]:
    """Return ``(pii_findings, path_findings)`` scanning strings recursively."""
    pii: list[str] = []
    host_paths: list[str] = []

    def _walk(val: Any, loc: str) -> None:
        if isinstance(val, str):
            if _EMAIL_RE.search(val):
                pii.append(f"{loc}: contains email-like text (roles only; no PII)")
            if _PHONE_RE.search(val):
                pii.append(f"{loc}: contains phone-number-like text (roles only; no PII)")
            if _SSN_RE.search(val):
                pii.append(f"{loc}: contains SSN-like numeric pattern (no PII)")
            if _STREET_ADDRESS_RE.search(val):
                pii.append(f"{loc}: contains street-address-like text (no PII)")
            if _HOST_WORKSPACE_PREFIX in val or val.strip() == _HOST_WORKSPACE_ROOT:
                host_paths.append(f"{loc}: must not contain host workspace path")
        elif isinstance(val, dict):
            for k, v in val.items():
                if isinstance(k, str) and (
                    _HOST_WORKSPACE_PREFIX in k or k.strip() == _HOST_WORKSPACE_ROOT
                ):
                    host_paths.append(f"{loc}.{k}: key must not contain host workspace path")
                _walk(v, f"{loc}.{k}")
        elif isinstance(val, list):
            for idx, item in enumerate(val):
                _walk(item, f"{loc}[{idx}]")

    _walk(obj, path_prefix)
    return pii, host_paths


def _detect_r5_or_flight_release_claims(payload: dict[str, Any]) -> list[str]:
    """Fail closed on any attempt to claim R5 release or physical flight readiness."""
    findings: list[str] = []

    def _check_dict(obj: dict[str, Any], loc: str) -> None:
        for key, val in obj.items():
            kl = str(key).lower()
            if kl in ("level", "readiness", "target_level", "requested_level"):
                if isinstance(val, str) and val.strip().upper() == "R5":
                    findings.append(
                        f"{loc}.{key}={val!r}: R5 (Released) cannot be set by tools, agents, or measurement files"
                    )
            if kl in ("released", "r5_released", "promote_to_r5") and val is True:
                findings.append(
                    f"{loc}.{key}=true: R5 (Released) is manual owner release only and is forbidden"
                )
            if kl == "physical_flight_ready" and val is True:
                findings.append(
                    f"{loc}.{key}=true: physical_flight_ready must remain false (none of these parts is a flight part)"
                )
            if kl == "physical_print_authorized" and val is True:
                findings.append(
                    f"{loc}.{key}=true: offline dry-run validator cannot authorize physical printing"
                )
            if isinstance(val, str) and _R5_STRING_RE.search(val):
                findings.append(
                    f"{loc}.{key}: text claims R5 release, which is forbidden for tools and measurement files"
                )
            elif isinstance(val, dict):
                _check_dict(val, f"{loc}.{key}")
            elif isinstance(val, list):
                for idx, item in enumerate(val):
                    if isinstance(item, dict):
                        _check_dict(item, f"{loc}.{key}[{idx}]")
                    elif isinstance(item, str) and _R5_STRING_RE.search(item):
                        findings.append(
                            f"{loc}.{key}[{idx}]: text claims R5 release, which is forbidden"
                        )

    _check_dict(payload, "payload")
    return findings


def _build_fit_gauge_hole_sweep(
    parts_by_id: dict[str, parts_mod.Part],
) -> dict[str, Any]:
    """Deterministically map all fit_gauge M2..M4 (+0.1..+0.5 mm) columns through ``fabrication.suggest_hole_sizes``."""
    fit_part = parts_by_id["fit_gauge"]
    params_by_name = {p.name: p for p in fit_part.params}
    start_mm = Decimal(str(params_by_name["start"].default))
    step_mm = Decimal(str(params_by_name["step"].default))
    columns = int(params_by_name["columns"].default)
    clearances = [start_mm + step_mm * col for col in range(columns)]
    screw_nominals: tuple[tuple[str, Decimal], ...] = (
        ("M2", Decimal("2.0")),
        ("M2.5", Decimal("2.5")),
        ("M3", Decimal("3.0")),
        ("M4", Decimal("4.0")),
    )

    hole_matrix: dict[str, list[dict[str, Any]]] = {}
    for screw, nominal in screw_nominals:
        hole_matrix[screw] = [
            {
                "clearance_mm": contract.fmt_decimal(clr),
                "column_index": col,
                "hole_diameter_mm": contract.fmt_decimal(nominal + clr),
                "nominal_screw_mm": contract.fmt_decimal(nominal),
            }
            for col, clr in enumerate(clearances)
        ]

    uniform_clearance_sweeps: list[dict[str, Any]] = []
    for col, clr in enumerate(clearances):
        clr_f = float(clr)
        synthetic_fit_record = {
            "hole_gauge_results": {
                "M2": clr_f,
                "M2.5": clr_f,
                "M3": clr_f,
                "M4": clr_f,
            },
            "source_file": "dry-run-fit-gauge-sweep.json",
        }
        suggested = fab.suggest_hole_sizes({"fit_gauge": synthetic_fit_record}, parts_by_id)
        uniform_clearance_sweeps.append(
            {
                "auto_applied": bool(suggested["auto_applied"]),
                "clearance_mm": contract.fmt_decimal(clr),
                "column_index": col,
                "status": str(suggested["status"]),
                "suggestions": [
                    {
                        "auto_applied": bool(s["auto_applied"]),
                        "current_default_mm": contract.fmt_decimal(s["current_default_mm"]),
                        "delta_from_default_mm": contract.fmt_decimal(
                            Decimal(str(s["suggested_mm"]))
                            - Decimal(str(s["current_default_mm"]))
                        ),
                        "parameter": str(s["parameter"]),
                        "parameter_kind": str(s["parameter_kind"]),
                        "part_id": str(s["part_id"]),
                        "source_screw": str(s["source_screw"]),
                        "status": str(s["status"]),
                        "suggested_mm": contract.fmt_decimal(s["suggested_mm"]),
                    }
                    for s in suggested["suggestions"]
                ],
            }
        )

    return {
        "auto_applied": False,
        "clearances_mm": [contract.fmt_decimal(c) for c in clearances],
        "column_count": columns,
        "hole_matrix_by_screw": hole_matrix,
        "mapped_function": "follow_me.fabrication.suggest_hole_sizes",
        "screws": [s for s, _ in screw_nominals],
        "start_clearance_mm": contract.fmt_decimal(start_mm),
        "step_clearance_mm": contract.fmt_decimal(step_mm),
        "uniform_clearance_sweeps": uniform_clearance_sweeps,
    }


def _build_part_envelope(
    part: parts_mod.Part,
    r_entry: dict[str, Any],
    profile: dict[str, Any],
    part_role: str,
    seq_idx: int,
    fit_sweep: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute deterministic dimensional, mass, and time pass-fail envelopes for one CAD part."""
    geom = r_entry["geometry"]
    slicer = r_entry["r2_slicer"]
    thin_walls = r_entry["thin_walls"]
    r1_geom = r_entry["r1_geometry"]

    size_x, size_y, size_z = (Decimal(str(v)) for v in geom["size_mm"])
    tols = PART_DIM_TOLERANCES_MM[part.id]
    xy_tol = tols["xy_tol_mm"]
    z_tol = tols["z_tol_mm"]

    slicer_mat = str(slicer["material"])
    slicer_g = Fraction(str(slicer["estimated_grams"]))
    slicer_min = Fraction(str(slicer["estimated_minutes"]))
    slicer_sec = int(slicer["estimated_seconds"])
    vol_cm3 = Fraction(str(geom["volume_cm3"]))

    solid_by_mat: dict[str, Fraction] = {}
    for mat_name, mat_spec in sorted(profile["materials"].items()):
        density = Fraction(str(mat_spec["density_g_cm3"]))
        solid_by_mat[mat_name] = vol_cm3 * density

    solid_mat_g = solid_by_mat[slicer_mat]
    mass_nom_low = slicer_g * MASS_NOMINAL_LOW_FACTOR
    mass_nom_high_uncapped = slicer_g * MASS_NOMINAL_HIGH_FACTOR
    mass_nom_high_effective = min(mass_nom_high_uncapped, solid_mat_g)
    mass_hard_low = slicer_g * MASS_HARD_LOW_FACTOR

    time_nom_low = slicer_min * TIME_NOMINAL_LOW_FACTOR
    time_nom_high = slicer_min * TIME_NOMINAL_HIGH_FACTOR
    time_hard_low = slicer_min * TIME_HARD_LOW_FACTOR
    time_hard_high = slicer_min * TIME_HARD_HIGH_FACTOR

    envelope: dict[str, Any] = {
        "card_status": str(r_entry["card_status"]),
        "current_readiness_level": str(r_entry["level"]),
        "dimensional_tolerance_mm": {
            "bed_mm": list(profile["bed_mm"]),
            "fits_bed": bool(geom["fits_bed"]),
            "nominal_size_mm": [
                contract.fmt_decimal(size_x),
                contract.fmt_decimal(size_y),
                contract.fmt_decimal(size_z),
            ],
            "x_pass_range_mm": [
                contract.fmt_decimal(size_x - xy_tol),
                contract.fmt_decimal(size_x + xy_tol),
            ],
            "xy_tolerance_plus_minus_mm": contract.fmt_decimal(xy_tol),
            "y_pass_range_mm": [
                contract.fmt_decimal(size_y - xy_tol),
                contract.fmt_decimal(size_y + xy_tol),
            ],
            "z_pass_range_mm": [
                contract.fmt_decimal(size_z - z_tol),
                contract.fmt_decimal(size_z + z_tol),
            ],
            "z_tolerance_plus_minus_mm": contract.fmt_decimal(z_tol),
        },
        "file": f"cad/{part.file}",
        "gate": part.gate,
        "geometry_ref": {
            "closed_manifold": bool(geom["closed_manifold"]),
            "overhang_area_mm2": contract.fmt_decimal(geom["overhang_area_mm2"]),
            "overhang_flagged": bool(geom["overhang_flagged"]),
            "r1_flags": list(r1_geom.get("flags", [])),
            "stl_sha256": str(geom["stl_sha256"]),
            "thin_walls_flagged": bool(thin_walls["flagged"]),
            "triangles": int(geom["triangles"]),
            "volume_cm3": contract.fmt_decimal(geom["volume_cm3"]),
        },
        "is_flight_part": False,
        "mass_tolerance_grams": {
            "assumed_material": slicer_mat,
            "capped_by_solid_stl_mass": mass_nom_high_uncapped > solid_mat_g,
            "hard_physical_ceiling_solid_stl_grams": _fmt_frac(solid_mat_g),
            "hard_sanity_floor_grams": _fmt_frac(mass_hard_low),
            "nominal_pass_max_grams": _fmt_frac(mass_nom_high_effective),
            "nominal_pass_min_grams": _fmt_frac(mass_nom_low),
            "r2_slicer_estimated_grams": _fmt_frac(slicer_g),
            "slicer_plus_15pct_uncapped_grams": _fmt_frac(mass_nom_high_uncapped),
            "solid_stl_mass_by_material_grams": {
                m: _fmt_frac(v) for m, v in sorted(solid_by_mat.items())
            },
        },
        "owner_measurement_pending": True,
        "part_id": part.id,
        "part_role": part_role,
        "print_card_test": part.test,
        "r3_printed": False,
        "r4_tested": False,
        "r5_released": False,
        "sequence_order": seq_idx,
        "time_tolerance_minutes": {
            "hard_sanity_ceiling_minutes": _fmt_frac(time_hard_high),
            "hard_sanity_floor_minutes": _fmt_frac(time_hard_low),
            "nominal_pass_max_minutes": _fmt_frac(time_nom_high),
            "nominal_pass_min_minutes": _fmt_frac(time_nom_low),
            "r2_slicer_estimated_minutes": _fmt_frac(slicer_min),
            "r2_slicer_estimated_seconds": slicer_sec,
        },
        "title": part.title,
    }
    if fit_sweep is not None:
        envelope["fit_gauge_hole_clearance_map"] = fit_sweep
    return envelope


def _build_solid_stl_proofs(
    parts_by_id: dict[str, parts_mod.Part],
    readiness_by_id: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    catalog: dict[str, bom.Item],
    cad_dir: Path,
) -> dict[str, Any]:
    """Compute deterministic solid-STL mass proofs for thrust_stand and tag_enclosure
    and lip-clearance remediation options for tag_enclosure (1.2 mm < 1.35 mm)."""
    pla_density = Fraction(str(profile["materials"]["PLA"]["density_g_cm3"]))
    petg_density = Fraction(str(profile["materials"]["PETG"]["density_g_cm3"]))

    def _mass_proof(part_id: str) -> dict[str, Any]:
        part = parts_by_id[part_id]
        r_entry = readiness_by_id[part_id]
        geom = r_entry["geometry"]
        slicer = r_entry["r2_slicer"]
        assert part.catalog_item is not None
        cat_item = catalog[part.catalog_item]
        cat_g, waste_high, mat_key = _extract_bom_filament_grams(cat_item)
        cat_mat = mat_key.split("_")[0].upper()

        vol_cm3 = Fraction(str(geom["volume_cm3"]))
        solid_pla = vol_cm3 * pla_density
        solid_petg = vol_cm3 * petg_density
        slicer_g = Fraction(str(slicer["estimated_grams"]))
        slicer_mat = str(slicer["material"])
        solid_in_slicer_mat = solid_petg if slicer_mat == "PETG" else solid_pla

        excess_vs_pla = cat_g - solid_pla
        excess_vs_petg = cat_g - solid_petg
        excess_pct_pla = excess_vs_pla / solid_pla
        excess_pct_petg = excess_vs_petg / solid_petg
        slicer_vs_cat_delta = slicer_g - cat_g
        slicer_vs_cat_pct = slicer_vs_cat_delta / cat_g
        slicer_solid_fill_ratio = slicer_g / solid_in_slicer_mat

        return {
            "bom_catalog_item": cat_item.id,
            "bom_catalog_material": cat_mat,
            "bom_catalog_print_budget_grams": _fmt_frac(cat_g),
            "bom_catalog_with_waste_grams": _fmt_frac(cat_g * waste_high),
            "catalog_budget_exceeds_100pct_solid_petg": cat_g > solid_petg,
            "catalog_budget_exceeds_100pct_solid_pla": cat_g > solid_pla,
            "catalog_estimate_kept_until_r3_weighing": True,
            "catalog_excess_over_solid_petg_grams": _fmt_frac(excess_vs_petg),
            "catalog_excess_over_solid_petg_pct": _fmt_pct_4dp(excess_pct_petg),
            "catalog_excess_over_solid_pla_grams": _fmt_frac(excess_vs_pla),
            "catalog_excess_over_solid_pla_pct": _fmt_pct_4dp(excess_pct_pla),
            "closed_manifold": bool(geom["closed_manifold"]),
            "material_mismatch_card_vs_catalog": slicer_mat != cat_mat,
            "part_id": part_id,
            "petg_density_g_cm3": _fmt_frac(petg_density),
            "pla_density_g_cm3": _fmt_frac(pla_density),
            "proof_summary": (
                f"Closed-manifold STL volume {contract.fmt_decimal(geom['volume_cm3'])} cm^3 "
                f"gives 100%-solid mass {_fmt_frac(solid_pla)} g PLA (1.24 g/cm^3) and "
                f"{_fmt_frac(solid_petg)} g PETG (1.27 g/cm^3); catalog budget "
                f"{_fmt_frac(cat_g)} g {cat_mat} strictly exceeds 100% solid STL mass in both "
                f"PLA (+{_fmt_frac(excess_vs_pla)} g) and PETG (+{_fmt_frac(excess_vs_petg)} g), "
                f"and R2 slicer estimate is {_fmt_frac(slicer_g)} g {slicer_mat} "
                f"({_fmt_pct_4dp(slicer_solid_fill_ratio)}% of solid {slicer_mat})."
            ),
            "r2_slicer_estimated_grams": _fmt_frac(slicer_g),
            "r2_slicer_material": slicer_mat,
            "r2_slicer_solid_fill_ratio_pct": _fmt_pct_4dp(slicer_solid_fill_ratio),
            "r2_slicer_vs_catalog_delta_grams": _fmt_frac(slicer_vs_cat_delta),
            "r2_slicer_vs_catalog_delta_pct": _fmt_pct_4dp(slicer_vs_cat_pct),
            "solid_stl_mass_petg_grams": _fmt_frac(solid_petg),
            "solid_stl_mass_pla_grams": _fmt_frac(solid_pla),
            "source_refs": [
                f"cad/{part.file}",
                "fabrication/readiness.json",
                "fabrication/printer-profile.json",
                "bom/catalog.json",
            ],
            "stl_sha256": str(geom["stl_sha256"]),
            "triangles": int(geom["triangles"]),
            "volume_cm3": _fmt_frac(vol_cm3),
        }

    thrust_proof = _mass_proof("thrust_stand")
    tag_proof = _mass_proof("tag_enclosure")

    # Deterministic lip-clearance analysis from cad/tag_enclosure.scad + printer-profile.json.
    tag_part = parts_by_id["tag_enclosure"]
    tag_params = {p.name: Decimal(str(p.default)) for p in tag_part.params}
    lip_width_mm = _parse_tag_enclosure_lip_mm(cad_dir)
    extrusion_w = Decimal(str(profile["extrusion_width_mm"]))
    min_wall_mm = Decimal(str(profile["min_wall_mm"]))
    card_walls = Decimal(tag_part.walls)
    recommended_perimeter_mm = card_walls * extrusion_w  # 3 * 0.45 = 1.35 mm

    side_gap = Decimal("1")
    inner_l = tag_params["board_l"] + Decimal("2") * side_gap  # 47.0 mm
    inner_w = tag_params["board_w"] + Decimal("2") * side_gap  # 32.0 mm
    fit_mm = tag_params["fit"]  # 0.3 mm
    lip_l = inner_l - Decimal("2") * fit_mm  # 46.4 mm
    lip_w = inner_w - Decimal("2") * fit_mm  # 31.4 mm
    cur_cavity_l = lip_l - Decimal("2") * lip_width_mm  # 44.0 mm
    cur_cavity_w = lip_w - Decimal("2") * lip_width_mm  # 29.0 mm

    def _lip_option(
        option_id: str,
        target_lip_mm: Decimal,
        target_extrusion_w_mm: Decimal,
        action: str,
        tradeoff: str,
    ) -> dict[str, Any]:
        req_perim = card_walls * target_extrusion_w_mm
        cav_l = lip_l - Decimal("2") * target_lip_mm
        cav_w = lip_w - Decimal("2") * target_lip_mm
        return {
            "action": action,
            "auto_applied": False,
            "clears_3_perimeter_advisory": target_lip_mm >= req_perim,
            "lip_inner_cavity_mm": [
                contract.fmt_decimal(cav_l),
                contract.fmt_decimal(cav_w),
            ],
            "lip_radial_width_mm": contract.fmt_decimal(target_lip_mm),
            "margin_vs_recommended_perimeters_mm": contract.fmt_decimal(
                target_lip_mm - req_perim
            ),
            "option_id": option_id,
            "perimeter_extrusion_width_mm": contract.fmt_decimal(target_extrusion_w_mm),
            "recommended_3_perimeter_width_mm": contract.fmt_decimal(req_perim),
            "requires_scad_edit": target_lip_mm != lip_width_mm,
            "tradeoff": tradeoff,
        }

    tag_proof["lid_lip_clearance_options"] = {
        "above_min_printable_wall": lip_width_mm >= min_wall_mm,
        "advisory_active": lip_width_mm < recommended_perimeter_mm,
        "auto_applied": False,
        "cad_file_modified": False,
        "card_walls": int(tag_part.walls),
        "current_extrusion_width_mm": contract.fmt_decimal(extrusion_w),
        "current_fit_clearance_mm": contract.fmt_decimal(fit_mm),
        "current_lip_inner_cavity_mm": [
            contract.fmt_decimal(cur_cavity_l),
            contract.fmt_decimal(cur_cavity_w),
        ],
        "current_lip_outer_span_mm": [
            contract.fmt_decimal(lip_l),
            contract.fmt_decimal(lip_w),
        ],
        "current_lip_radial_width_mm": contract.fmt_decimal(lip_width_mm),
        "deficit_below_recommended_mm": contract.fmt_decimal(
            recommended_perimeter_mm - lip_width_mm
        ),
        "min_printable_wall_mm": contract.fmt_decimal(min_wall_mm),
        "options": [
            _lip_option(
                "keep_1p2mm_2_perimeters_plus_gap_fill",
                lip_width_mm,
                extrusion_w,
                "Keep cad/tag_enclosure.scad unchanged at 1.2 mm radial lip width (2 perimeters = 0.90 mm + 0.30 mm gap-fill/Arachne).",
                "Zero CAD change and maximum internal cavity (44.0 x 29.0 mm); retains the R1 3-perimeter advisory until lid snap strength is bench-checked at R3.",
            ),
            _lip_option(
                "widen_lip_to_1p35mm_exact_3_perimeters",
                Decimal("1.35"),
                extrusion_w,
                "Increase hardcoded lip offset in cad/tag_enclosure.scad from 1.2 mm (2.4 mm span) to 1.35 mm (2.7 mm span) after owner review.",
                "Clears the 1.35 mm 3-perimeter advisory exactly while reducing internal lip cavity by 0.3 mm per axis (43.7 x 28.7 mm); outer walls and fit=0.3 mm stay unchanged.",
            ),
            _lip_option(
                "widen_lip_to_1p40mm_nominal_margin",
                Decimal("1.4"),
                extrusion_w,
                "Increase hardcoded lip offset in cad/tag_enclosure.scad from 1.2 mm to 1.4 mm (2.8 mm span) for +0.05 mm margin over 1.35 mm.",
                "Clears the 3-perimeter advisory with +0.05 mm extrusion margin; reduces internal lip cavity by 0.4 mm per axis (43.6 x 28.6 mm).",
            ),
            _lip_option(
                "slice_0p40mm_extrusion_width_on_real_printer",
                lip_width_mm,
                Decimal("0.4"),
                "Keep 1.2 mm CAD lip and configure 0.40 mm perimeter extrusion width (3 x 0.40 = 1.20 mm) once the real lab printer profile is measured.",
                "Zero CAD change and achieves 3 full perimeters (1.20 mm == 1.20 mm), contingent on real lab printer slicer rules.",
            ),
        ],
        "recommended_3_perimeter_width_mm": contract.fmt_decimal(recommended_perimeter_mm),
        "scad_source_ref": "cad/tag_enclosure.scad",
    }

    return {
        "tag_enclosure": tag_proof,
        "thrust_stand": thrust_proof,
    }


def _build_wo_drn_001_recurring_summary(
    parts_by_id: dict[str, parts_mod.Part],
    readiness_by_id: dict[str, dict[str, Any]],
    catalog: dict[str, bom.Item],
) -> dict[str, Any]:
    """Recompute deterministic WO-DRN-001 recurring spares hours and headroom from repo specs."""
    cad_weekly_print = Fraction(0)
    cad_weekly_setup = Fraction(0)
    cad_weekly_bay = Fraction(0)
    cad_kit_seconds = 0
    cad_kit_print = Fraction(0)
    cad_kit_setup = Fraction(0)

    for part_id, _, cycle_weeks in CAD_PART_SPECS:
        slicer_sec = int(readiness_by_id[part_id]["r2_slicer"]["estimated_seconds"])
        print_h = Fraction(slicer_sec, 3600)
        bay_h = print_h + SETUP_HOURS_PER_JOB
        cad_kit_seconds += slicer_sec
        cad_kit_print += print_h
        cad_kit_setup += SETUP_HOURS_PER_JOB
        cad_weekly_print += print_h / cycle_weeks
        cad_weekly_setup += SETUP_HOURS_PER_JOB / cycle_weeks
        cad_weekly_bay += bay_h / cycle_weeks

    bom_weekly_print = Fraction(0)
    bom_weekly_setup = Fraction(0)
    bom_weekly_bay = Fraction(0)
    for item_id, _, cycle_weeks in BOM_AIRFRAME_MOUNT_SPECS:
        nominal_g, _, _ = _extract_bom_filament_grams(catalog[item_id])
        print_h = nominal_g / UNMODELED_BOM_FDM_RATE_G_PER_HOUR
        bay_h = print_h + SETUP_HOURS_PER_JOB
        bom_weekly_print += print_h / cycle_weeks
        bom_weekly_setup += SETUP_HOURS_PER_JOB / cycle_weeks
        bom_weekly_bay += bay_h / cycle_weeks

    combined_weekly_bay = cad_weekly_bay + bom_weekly_bay
    headroom = OCE_SLOT_HOURS_PER_WEEK - combined_weekly_bay
    util = combined_weekly_bay / OCE_SLOT_HOURS_PER_WEEK

    return {
        "bom_weekly_bay_hours": _fmt_frac(bom_weekly_bay),
        "cad_weekly_bay_hours": _fmt_frac(cad_weekly_bay),
        "combined_weekly_bay_hours_per_site": _fmt_frac(combined_weekly_bay),
        "combined_weekly_print_only_hours_per_site": _fmt_frac(
            cad_weekly_print + bom_weekly_print
        ),
        "combined_weekly_setup_hours_per_site": _fmt_frac(
            cad_weekly_setup + bom_weekly_setup
        ),
        "double_counting_prevented": True,
        "fits_within_wo_drn_001": combined_weekly_bay <= OCE_SLOT_HOURS_PER_WEEK,
        "headroom_within_wo_drn_001_hours_per_week": _fmt_frac(headroom),
        "oce_commissioning_job_id": OCE_COMMISSIONING_JOB_ID,
        "oce_slot_budget_hours_per_week": _fmt_frac(OCE_SLOT_HOURS_PER_WEEK),
        "oce_slot_category": OCE_SLOT_CATEGORY,
        "oce_station_id": OCE_STATION_ID,
        "oce_work_order_id": OCE_WORK_ORDER_ID,
        "one_time_cad_commissioning_kit_bay_hours": _fmt_frac(
            cad_kit_print + cad_kit_setup
        ),
        "one_time_cad_commissioning_kit_print_hours": _fmt_frac(cad_kit_print),
        "one_time_cad_commissioning_kit_print_seconds": cad_kit_seconds,
        "one_time_cad_commissioning_kit_setup_hours": _fmt_frac(cad_kit_setup),
        "utilization_fraction": _fmt_frac(util),
        "utilization_percent": _fmt_pct_4dp(util),
    }


def _build_florida_weather_and_storm_coupling() -> dict[str, Any]:
    """Build exact-Fraction Florida wet / Day-2 convective outage (12:00-19:00)
    charging & post-storm scouting coupling."""
    op_days = len(RFA_OPERATING_DAYS)
    pack_usable_wh = PACK_NOMINAL_WH * PACK_USABLE_DOD  # 17.76 Wh
    wall_wh_per_pack = pack_usable_wh / CHARGER_EFFICIENCY  # 20.8941176... Wh
    wall_kwh_per_pack = wall_wh_per_pack / 1000

    packs_per_week = int(RURAL_FLORIDA_FLIGHT_HOURS_PER_WEEK * PACKS_PER_FLIGHT_HOUR)  # 72
    packs_per_op_day = Fraction(packs_per_week, op_days)  # 12
    daily_recharge_kwh = packs_per_op_day * wall_kwh_per_pack  # 2664/10625 = 0.25072941...
    weekly_recharge_kwh = packs_per_week * wall_kwh_per_pack  # 1.50437647...

    nominal_duration_h = Fraction(
        RFA_NOMINAL_CHARGE_END_MIN - RFA_NOMINAL_CHARGE_START_MIN, 60
    )
    nominal_available_kwh = RFA_SOLAR_POWER_KW * nominal_duration_h  # 1.0 kWh
    nominal_margin_kwh = nominal_available_kwh - daily_recharge_kwh
    nominal_util = daily_recharge_kwh / nominal_available_kwh

    # Day-2 convective outage (12:00-19:00) overlap checks.
    unmitigated_overlap_min = _interval_overlap_minutes(
        RFA_NOMINAL_CHARGE_START_MIN,
        RFA_NOMINAL_CHARGE_END_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN,
    )
    mitigated_overlap_min = _interval_overlap_minutes(
        RFA_MITIGATED_PRESTORM_START_MIN,
        RFA_MITIGATED_PRESTORM_END_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN,
    )
    morning_flight_day2_overlap_min = _interval_overlap_minutes(
        RFA_MORNING_FLIGHT_START_MIN,
        RFA_MORNING_FLIGHT_END_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN,
        RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN,
    )

    prestorm_duration_h = Fraction(
        RFA_MITIGATED_PRESTORM_END_MIN - RFA_MITIGATED_PRESTORM_START_MIN, 60
    )  # 0.5 h
    prestorm_available_kwh = RFA_SOLAR_POWER_KW * prestorm_duration_h  # 0.5 kWh
    prestorm_margin_kwh = prestorm_available_kwh - daily_recharge_kwh  # 0.249271 kWh
    prestorm_util = daily_recharge_kwh / prestorm_available_kwh  # 0.501459 -> 50.1459%
    prestorm_avg_power_kw = daily_recharge_kwh / prestorm_duration_h  # 0.501459 kW <= 1.0 kW

    wet_i11_ceiling_share = prestorm_available_kwh / RFA_WET_INTERVAL11_CURTAILED_BEFORE_KWH
    wet_i11_actual_share = daily_recharge_kwh / RFA_WET_INTERVAL11_CURTAILED_BEFORE_KWH

    # Post-storm scouting energy envelope (deferred to storm-day-3 06:00-10:00 morning window).
    scout_packs_low = Fraction(RFA_POST_STORM_SCOUT_MIN_LOW, 10)  # 3 packs
    scout_packs_high = Fraction(RFA_POST_STORM_SCOUT_MIN_HIGH, 10)  # 6 packs
    scout_kwh_low = scout_packs_low * wall_kwh_per_pack
    scout_kwh_high = scout_packs_high * wall_kwh_per_pack
    recovery_overlap_base_outage = _interval_overlap_minutes(
        RFA_MORNING_FLIGHT_START_MIN,
        RFA_MORNING_FLIGHT_END_MIN,
        RFA_BASE_STORM_OUTAGE_START_MIN,
        RFA_BASE_STORM_OUTAGE_END_MIN,
    )

    return {
        "battery_charging_physics": {
            "battery_pack_ref": "bom/catalog.json:battery_4s1500",
            "charger_efficiency": _fmt_frac(CHARGER_EFFICIENCY),
            "charger_id": "yard-charger-3-drone-dock",
            "charger_ref": "bom/catalog.json:charger_4s_balance",
            "dock_power_ceiling_kw": _fmt_frac(RFA_SOLAR_POWER_KW),
            "modeled_flight_hours_per_week": _fmt_frac(RURAL_FLORIDA_FLIGHT_HOURS_PER_WEEK),
            "modeled_packs_per_operating_day": _fmt_frac(packs_per_op_day),
            "modeled_packs_per_week": packs_per_week,
            "modeled_recharge_kwh_per_operating_day": _fmt_frac(daily_recharge_kwh),
            "modeled_recharge_kwh_per_week": _fmt_frac(weekly_recharge_kwh),
            "operating_days": list(RFA_OPERATING_DAYS),
            "operating_days_per_week": op_days,
            "pack_nominal_wh": _fmt_frac(PACK_NOMINAL_WH),
            "pack_usable_dod": _fmt_frac(PACK_USABLE_DOD),
            "pack_usable_wh": _fmt_frac(pack_usable_wh),
            "pad_zone": "dry-yard-drone-pad",
            "reference_endurance_min_per_pack": "10",
            "rest_day": RFA_REST_DAY,
            "safety_bag_ref": "bom/catalog.json:lipo_bag",
            "wall_energy_wh_per_pack": _fmt_frac(wall_wh_per_pack),
        },
        "contract_references": [
            "rural-florida-agriculture/config/storm-sequence-example.json",
            "rural-florida-agriculture/config/florida-elevated-humid-storm.json",
            "rural-florida-agriculture/examples/settlement-003/weekly-operations-calendar.json",
            "rural-florida-agriculture/examples/settlement-005/compound-microgrid-stress.json",
        ],
        "day2_extended_convective_outage": {
            "mitigated_prestorm_charge_window": {
                "average_charge_power_kw": _fmt_frac(prestorm_avg_power_kw),
                "available_energy_kwh": _fmt_frac(prestorm_available_kwh),
                "collision_free_with_outage": mitigated_overlap_min == 0,
                "covers_full_daily_lipo_demand": prestorm_available_kwh >= daily_recharge_kwh,
                "duration_hours": _fmt_frac(prestorm_duration_h),
                "duration_minutes": (
                    RFA_MITIGATED_PRESTORM_END_MIN - RFA_MITIGATED_PRESTORM_START_MIN
                ),
                "end_hhmm": _fmt_hhmm(RFA_MITIGATED_PRESTORM_END_MIN),
                "end_minute": RFA_MITIGATED_PRESTORM_END_MIN,
                "margin_kwh": _fmt_frac(prestorm_margin_kwh),
                "overlap_with_day2_outage_minutes": mitigated_overlap_min,
                "required_daily_recharge_kwh": _fmt_frac(daily_recharge_kwh),
                "start_hhmm": _fmt_hhmm(RFA_MITIGATED_PRESTORM_START_MIN),
                "start_minute": RFA_MITIGATED_PRESTORM_START_MIN,
                "utilization_fraction": _fmt_frac(prestorm_util),
                "utilization_percent": _fmt_pct_4dp(prestorm_util),
                "within_dock_power_ceiling": prestorm_avg_power_kw <= RFA_SOLAR_POWER_KW,
            },
            "outage_duration_hours": _fmt_frac(
                Fraction(
                    RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN - RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN,
                    60,
                )
            ),
            "outage_duration_minutes": (
                RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN - RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN
            ),
            "outage_end_hhmm": _fmt_hhmm(RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN),
            "outage_end_minute": RFA_DAY2_CONVECTIVE_OUTAGE_END_MIN,
            "outage_intervals": list(range(12, 19)),
            "outage_start_hhmm": _fmt_hhmm(RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN),
            "outage_start_minute": RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN,
            "scenario_label": "storm-day-2",
            "unmitigated_nominal_charge_collision": {
                "lost_reserved_energy_kwh": _fmt_frac(
                    RFA_SOLAR_POWER_KW * Fraction(unmitigated_overlap_min, 60)
                ),
                "nominal_end_hhmm": _fmt_hhmm(RFA_NOMINAL_CHARGE_END_MIN),
                "nominal_start_hhmm": _fmt_hhmm(RFA_NOMINAL_CHARGE_START_MIN),
                "overlap_end_hhmm": _fmt_hhmm(RFA_NOMINAL_CHARGE_END_MIN),
                "overlap_minutes": unmitigated_overlap_min,
                "overlap_start_hhmm": _fmt_hhmm(RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN),
            },
            "wet_season_interval_11_solar_check": {
                "actual_lipo_share_of_interval_11_curtailed_pct": _fmt_pct_4dp(
                    wet_i11_actual_share
                ),
                "ceiling_0p5kwh_share_of_interval_11_curtailed_pct": _fmt_pct_4dp(
                    wet_i11_ceiling_share
                ),
                "interval_11_curtailed_after_compound_kwh": _fmt_frac(
                    RFA_WET_INTERVAL11_CURTAILED_AFTER_KWH
                ),
                "interval_11_curtailed_before_compound_kwh": _fmt_frac(
                    RFA_WET_INTERVAL11_CURTAILED_BEFORE_KWH
                ),
                "interval_hhmm": "11:00-12:00",
                "wet_season_daily_curtailed_solar_kwh": _fmt_frac(RFA_WET_DAILY_CURTAILED_KWH),
                "zero_grid_import_and_zero_soc_degradation": True,
            },
        },
        "nominal_wet_and_baseline_day": {
            "base_storm_outage_end_hhmm": _fmt_hhmm(RFA_BASE_STORM_OUTAGE_END_MIN),
            "base_storm_outage_start_hhmm": _fmt_hhmm(RFA_BASE_STORM_OUTAGE_START_MIN),
            "charge_available_kwh": _fmt_frac(nominal_available_kwh),
            "charge_end_hhmm": _fmt_hhmm(RFA_NOMINAL_CHARGE_END_MIN),
            "charge_margin_kwh": _fmt_frac(nominal_margin_kwh),
            "charge_overlap_with_base_outage_minutes": _interval_overlap_minutes(
                RFA_NOMINAL_CHARGE_START_MIN,
                RFA_NOMINAL_CHARGE_END_MIN,
                RFA_BASE_STORM_OUTAGE_START_MIN,
                RFA_BASE_STORM_OUTAGE_END_MIN,
            ),
            "charge_start_hhmm": _fmt_hhmm(RFA_NOMINAL_CHARGE_START_MIN),
            "charge_utilization_percent": _fmt_pct_4dp(nominal_util),
        },
        "physical_flight_ready": False,
        "post_storm_scouting_coupling": {
            "day2_afternoon_flights_grounded": True,
            "day2_morning_buffer_before_outage_minutes": (
                RFA_DAY2_CONVECTIVE_OUTAGE_START_MIN - RFA_MORNING_FLIGHT_END_MIN
            ),
            "day2_morning_scouting_overlap_minutes": morning_flight_day2_overlap_min,
            "day2_morning_scouting_window_hhmm": (
                f"{_fmt_hhmm(RFA_MORNING_FLIGHT_START_MIN)}-"
                f"{_fmt_hhmm(RFA_MORNING_FLIGHT_END_MIN)}"
            ),
            "deferred_post_storm_recovery_day": "storm-day-3",
            "deferred_recovery_overlap_with_day3_outage_minutes": recovery_overlap_base_outage,
            "deferred_recovery_window_hhmm": (
                f"{_fmt_hhmm(RFA_MORNING_FLIGHT_START_MIN)}-"
                f"{_fmt_hhmm(RFA_MORNING_FLIGHT_END_MIN)}"
            ),
            "modeled_post_storm_damage_scout_duration_minutes_range": [
                RFA_POST_STORM_SCOUT_MIN_LOW,
                RFA_POST_STORM_SCOUT_MIN_HIGH,
            ],
            "modeled_post_storm_damage_scout_energy_kwh_range": [
                _fmt_frac(scout_kwh_low),
                _fmt_frac(scout_kwh_high),
            ],
            "modeled_post_storm_damage_scout_packs_range": [
                int(scout_packs_low),
                int(scout_packs_high),
            ],
            "prestorm_charge_covers_full_recovery_scout": (
                prestorm_available_kwh >= daily_recharge_kwh
                and daily_recharge_kwh >= scout_kwh_high
            ),
            "safety_note": (
                "All flights remain strictly grounded during Florida convective storm "
                "windows (12:00-19:00 on storm-day-2; 15:00-19:00 on storm-day-1/3). "
                "Post-storm parcel, screenhouse, and drainage scouting is deferred to "
                "the next morning calm window (storm-day-3 06:00-10:00) using packs "
                "charged inside the 11:30-12:00 pre-storm window (0.5 kWh >= 0.250729 kWh). "
                "Synthetic planning model only: physical_flight_ready=false, nothing has flown."
            ),
        },
        "site_id": "earth-surface-rural-florida",
    }


def evaluate_candidate_measurement(
    payload: Any,
    *,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
) -> dict[str, Any]:
    """Offline dry-run validator for a candidate R3/R4 owner print measurement payload.

    Strictly read-only and non-authorizing:
    - Never writes any file or mutates repository state.
    - Rejects PII patterns (emails, phone numbers, SSNs, street addresses, personal names
      in ``recorded_by_role``) and any host workspace path leakage.
    - Rejects any claim of ``R5`` (Released) or ``physical_flight_ready=true``.
    - Enforces ``follow_me.fabrication.validate_measurement`` schema rules plus
      deterministic solid-STL mass ceiling, nominal R2 mass/time tolerance bands,
      optional dimensional bounds, and non-automatic ``suggest_hole_sizes`` preview.
    - Always reports repository state flags ``r3_printed=false``, ``r4_tested=false``,
      ``r5_released=false``, and ``physical_flight_ready=false``.
    """
    errors: list[str] = []
    warnings: list[str] = []
    pii_findings: list[str] = []
    r5_findings: list[str] = []

    def _result(
        *,
        valid: bool,
        verdict: str,
        part_id: str | None = None,
        prospective_level: str | None = None,
        tolerance_checks: dict[str, Any] | None = None,
        hole_suggestions_preview: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "candidate_prospective_level": prospective_level if valid else None,
            "dry_run_only": True,
            "errors": errors,
            "hole_suggestions_preview": hole_suggestions_preview,
            "mutates_repository_state": False,
            "part_id": part_id,
            "physical_flight_ready": False,
            "pii_findings": pii_findings,
            "r3_printed": False,
            "r4_tested": False,
            "r5_claim_rejected": bool(r5_findings),
            "r5_released": False,
            "tolerance_checks": tolerance_checks or {},
            "valid": valid,
            "verdict": verdict,
            "warnings": warnings,
        }

    if not isinstance(payload, dict):
        errors.append("candidate measurement payload must be a JSON object")
        return _result(valid=False, verdict="rejected")

    # 1. Fail-closed R5 & physical-flight-ready rejection before anything else.
    r5_findings = _detect_r5_or_flight_release_claims(payload)
    errors.extend(r5_findings)

    # 2. Strict PII & host-path rejection.
    pii_hits, path_hits = _scan_strict_pii_and_paths(payload)
    pii_findings.extend(pii_hits)
    role = payload.get("recorded_by_role")
    if isinstance(role, str) and role.strip():
        stripped_role = role.strip()
        if _PERSONAL_NAME_RE.search(stripped_role) or not _ROLE_SLUG_RE.match(stripped_role):
            pii_findings.append(
                f"payload.recorded_by_role={role!r}: must be a lowercase anonymous role slug "
                "(e.g. 'owner', 'ieee-member'), never a personal name"
            )
    errors.extend(pii_findings)
    errors.extend(path_hits)

    # 3. Load repo CAD/readiness/profile specs and run fabrication.validate_measurement().
    profile = fab.load_printer_profile(printer_profile_path)
    catalog = bom.load_catalog(catalog_path)
    parts_by_id = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, _ = _load_readiness_by_part_id(readiness_path)

    validated: dict[str, Any] | None = None
    try:
        validated = fab.validate_measurement(
            payload, parts_by_id, source="dry-run-candidate"
        )
    except fab.FabricationError as exc:
        errors.append(str(exc))

    if validated is None:
        return _result(
            valid=False,
            verdict="rejected",
            part_id=payload.get("part_id") if isinstance(payload.get("part_id"), str) else None,
        )

    part_id = str(validated["part_id"])
    r_entry = readiness_by_id.get(part_id)
    if r_entry is None:
        errors.append(f"readiness record missing for part_id {part_id!r}")
        return _result(valid=False, verdict="rejected", part_id=part_id)

    geom = r_entry["geometry"]
    slicer = r_entry["r2_slicer"]
    vol_cm3 = Fraction(str(geom["volume_cm3"]))
    slicer_g = Fraction(str(slicer["estimated_grams"]))
    slicer_min = Fraction(str(slicer["estimated_minutes"]))

    printed = validated["printed"]
    meas_g = Fraction(str(printed["measured_grams"]))
    meas_min = Fraction(str(printed["measured_minutes"]))
    meas_mat = str(printed["material"]).upper()

    # Determine physical 100%-solid STL ceiling for the candidate material.
    if meas_mat in profile["materials"]:
        mat_density = Fraction(str(profile["materials"][meas_mat]["density_g_cm3"]))
        solid_ceiling_g = vol_cm3 * mat_density
        solid_ceiling_basis = f"{meas_mat} ({_fmt_frac(mat_density)} g/cm^3)"
    else:
        max_density = max(
            Fraction(str(m["density_g_cm3"])) for m in profile["materials"].values()
        )
        solid_ceiling_g = vol_cm3 * max_density
        solid_ceiling_basis = f"profile max density ({_fmt_frac(max_density)} g/cm^3)"
        warnings.append(
            f"measured material {printed['material']!r} is not in printer-profile.json; "
            f"checked against {solid_ceiling_basis}"
        )

    mass_nom_low = slicer_g * MASS_NOMINAL_LOW_FACTOR
    mass_nom_high = min(slicer_g * MASS_NOMINAL_HIGH_FACTOR, solid_ceiling_g)
    mass_hard_low = slicer_g * MASS_HARD_LOW_FACTOR

    mass_status = "pass"
    if meas_g > solid_ceiling_g:
        mass_status = "fail_exceeds_solid_stl_mass"
        errors.append(
            f"measured_grams ({_fmt_frac(meas_g)} g) exceeds 100% solid STL mass ceiling "
            f"({_fmt_frac(solid_ceiling_g)} g for {solid_ceiling_basis})"
        )
    elif meas_g < mass_hard_low:
        mass_status = "fail_below_hard_floor"
        errors.append(
            f"measured_grams ({_fmt_frac(meas_g)} g) is below hard sanity floor "
            f"({_fmt_frac(mass_hard_low)} g = 50% of R2 estimate)"
        )
    elif meas_g < mass_nom_low or meas_g > mass_nom_high:
        mass_status = "warn_outside_nominal_band"
        warnings.append(
            f"measured_grams ({_fmt_frac(meas_g)} g) is outside nominal R2 band "
            f"[{_fmt_frac(mass_nom_low)}, {_fmt_frac(mass_nom_high)}] g"
        )

    time_nom_low = slicer_min * TIME_NOMINAL_LOW_FACTOR
    time_nom_high = slicer_min * TIME_NOMINAL_HIGH_FACTOR
    time_hard_low = slicer_min * TIME_HARD_LOW_FACTOR
    time_hard_high = slicer_min * TIME_HARD_HIGH_FACTOR

    time_status = "pass"
    if meas_min < time_hard_low or meas_min > time_hard_high:
        time_status = "fail_outside_hard_bounds"
        errors.append(
            f"measured_minutes ({_fmt_frac(meas_min)} min) is outside hard sanity bounds "
            f"[{_fmt_frac(time_hard_low)}, {_fmt_frac(time_hard_high)}] min"
        )
    elif meas_min < time_nom_low or meas_min > time_nom_high:
        time_status = "warn_outside_nominal_band"
        warnings.append(
            f"measured_minutes ({_fmt_frac(meas_min)} min) is outside nominal R2 band "
            f"[{_fmt_frac(time_nom_low)}, {_fmt_frac(time_nom_high)}] min"
        )

    # Optional dry-run dimensional check if payload includes measured_dimensions_mm: [x, y, z].
    dim_check: dict[str, Any] = {"provided": False, "status": "not_provided"}
    if "measured_dimensions_mm" in payload and payload["measured_dimensions_mm"] is not None:
        dims = payload["measured_dimensions_mm"]
        if (
            not isinstance(dims, list)
            or len(dims) != 3
            or not all(
                not isinstance(v, bool) and isinstance(v, (int, float)) and v > 0
                for v in dims
            )
        ):
            errors.append("measured_dimensions_mm must be a 3-element list of positive numbers [x, y, z]")
            dim_check = {"provided": True, "status": "fail_invalid_format"}
        else:
            tols = PART_DIM_TOLERANCES_MM[part_id]
            nom = [Decimal(str(v)) for v in geom["size_mm"]]
            meas_d = [Decimal(str(v)) for v in dims]
            axis_tols = [tols["xy_tol_mm"], tols["xy_tol_mm"], tols["z_tol_mm"]]
            axis_deltas = [meas_d[i] - nom[i] for i in range(3)]
            axis_pass = [abs(axis_deltas[i]) <= axis_tols[i] for i in range(3)]
            dim_status = "pass" if all(axis_pass) else "fail_out_of_tolerance"
            if not all(axis_pass):
                errors.append(
                    f"measured_dimensions_mm {[float(x) for x in meas_d]} exceeds tolerance "
                    f"against nominal {[float(x) for x in nom]} "
                    f"(XY +/-{tols['xy_tol_mm']} mm, Z +/-{tols['z_tol_mm']} mm)"
                )
            dim_check = {
                "axis_deltas_mm": [contract.fmt_decimal(d) for d in axis_deltas],
                "axis_pass": axis_pass,
                "measured_mm": [contract.fmt_decimal(v) for v in meas_d],
                "nominal_mm": [contract.fmt_decimal(v) for v in nom],
                "provided": True,
                "status": dim_status,
            }

    hole_preview: dict[str, Any] | None = None
    if part_id == "fit_gauge" and validated.get("hole_gauge_results") is not None:
        hole_preview = fab.suggest_hole_sizes({"fit_gauge": validated}, parts_by_id)

    tolerance_checks = {
        "dimensions": dim_check,
        "mass": {
            "measured_grams": _fmt_frac(meas_g),
            "nominal_pass_range_grams": [_fmt_frac(mass_nom_low), _fmt_frac(mass_nom_high)],
            "r2_slicer_grams": _fmt_frac(slicer_g),
            "solid_stl_ceiling_grams": _fmt_frac(solid_ceiling_g),
            "status": mass_status,
        },
        "time": {
            "measured_minutes": _fmt_frac(meas_min),
            "nominal_pass_range_minutes": [_fmt_frac(time_nom_low), _fmt_frac(time_nom_high)],
            "r2_slicer_minutes": _fmt_frac(slicer_min),
            "status": time_status,
        },
    }

    if errors:
        return _result(
            valid=False,
            verdict="rejected",
            part_id=part_id,
            tolerance_checks=tolerance_checks,
            hole_suggestions_preview=hole_preview,
        )

    prospective_level = (
        "R4"
        if validated["test"]["completed"] and validated["test"]["passed"] is True
        else "R3"
    )
    verdict = (
        "pass_with_warnings"
        if warnings
        else ("pass_r4_candidate" if prospective_level == "R4" else "pass_r3_candidate")
    )
    return _result(
        valid=True,
        verdict=verdict,
        part_id=part_id,
        prospective_level=prospective_level,
        tolerance_checks=tolerance_checks,
        hole_suggestions_preview=hole_preview,
    )


def _build_dry_run_self_checks(
    cad_dir: Path,
    readiness_path: Path,
    printer_profile_path: Path,
    catalog_path: Path,
    measurement_template_path: Path,
) -> dict[str, Any]:
    """Run deterministic offline self-checks of ``evaluate_candidate_measurement``."""
    blank_template, _ = contract.load_strict_json(measurement_template_path)
    blank_candidate = dict(blank_template)
    blank_candidate["part_id"] = "flex_test_bars"

    valid_fit_candidate = {
        "disclaimer": "Synthetic offline dry-run test vector only; never persisted.",
        "hole_gauge_results": {"M2": 0.2, "M2.5": 0.2, "M3": 0.3, "M4": 0.3},
        "notes": "Synthetic dry-run calibration vector.",
        "part_id": "fit_gauge",
        "printed": {
            "date": "2026-12-02",
            "infill_pct": 20,
            "layer_mm": 0.2,
            "material": "PLA",
            "measured_grams": 4.7,
            "measured_minutes": 39.0,
            "nozzle_mm": 0.4,
            "parameter_overrides": {},
            "printer": "Synthetic Lab Printer",
            "walls": 3,
        },
        "recorded_by_role": "owner",
        "schema": fab.MEASUREMENT_SCHEMA,
        "test": {
            "completed": True,
            "date": "2026-12-02",
            "notes": "Synthetic dry-run sliding-fit pass.",
            "passed": True,
        },
    }

    pii_candidate = {
        **valid_fit_candidate,
        "recorded_by_role": "Jane Doe",
        "notes": "Contact operator@example.com or 555-019-2834",
    }

    r5_candidate = {
        **valid_fit_candidate,
        "level": "R5",
        "released": True,
    }

    over_solid_candidate = {
        **valid_fit_candidate,
        "part_id": "thrust_stand",
        "hole_gauge_results": None,
        "printed": {
            **valid_fit_candidate["printed"],
            "material": "PLA",
            "measured_grams": 80.0,
            "measured_minutes": 176.0,
            "infill_pct": 40,
            "walls": 4,
        },
    }

    kwargs = {
        "cad_dir": cad_dir,
        "readiness_path": readiness_path,
        "printer_profile_path": printer_profile_path,
        "catalog_path": catalog_path,
    }
    res_blank = evaluate_candidate_measurement(blank_candidate, **kwargs)
    res_pii = evaluate_candidate_measurement(pii_candidate, **kwargs)
    res_r5 = evaluate_candidate_measurement(r5_candidate, **kwargs)
    res_over_solid = evaluate_candidate_measurement(over_solid_candidate, **kwargs)
    res_valid = evaluate_candidate_measurement(valid_fit_candidate, **kwargs)

    return {
        "blank_template_rejected": not res_blank["valid"],
        "over_solid_thrust_stand_80g_rejected": not res_over_solid["valid"],
        "pii_candidate_rejected": (not res_pii["valid"]) and bool(res_pii["pii_findings"]),
        "r5_release_claim_rejected": (not res_r5["valid"]) and bool(res_r5["r5_claim_rejected"]),
        "repo_state_remains_unprinted": (
            res_valid["r3_printed"] is False
            and res_valid["r5_released"] is False
            and res_valid["physical_flight_ready"] is False
            and res_valid["mutates_repository_state"] is False
        ),
        "valid_synthetic_fit_gauge_dry_run_accepted": (
            res_valid["valid"] is True
            and res_valid["candidate_prospective_level"] == "R4"
            and isinstance(res_valid["hole_suggestions_preview"], dict)
            and res_valid["hole_suggestions_preview"]["auto_applied"] is False
            and len(res_valid["hole_suggestions_preview"]["suggestions"]) == 4
        ),
    }


def build_r3_tolerance_and_weather_analysis(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    measurement_template_path: Path = DEFAULT_MEASUREMENT_TEMPLATE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build deterministic ``follow-me-drone-r3-tolerance-and-weather-analysis/1`` payload."""
    scenario, scenario_sha = load_scenario_v6(
        scenario_path, verify_pin=verify_scenario_pin
    )
    profile = fab.load_printer_profile(printer_profile_path)
    catalog = bom.load_catalog(catalog_path)
    parts_by_id = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, readiness_doc = _load_readiness_by_part_id(readiness_path)

    for part_id, _, _ in CAD_PART_SPECS:
        if part_id not in parts_by_id:
            raise contract.ContractError(f"{cad_dir / 'parts.json'}: missing part {part_id!r}")
        if part_id not in readiness_by_id:
            raise contract.ContractError(f"{readiness_path}: missing readiness entry {part_id!r}")
        r_entry = readiness_by_id[part_id]
        if (
            r_entry.get("r3_printed") is not False
            or r_entry.get("r4_tested") is not False
            or r_entry.get("r5_released") is not False
            or r_entry.get("measurement") is not None
        ):
            raise contract.ContractError(
                f"{readiness_path}: part {part_id!r} must remain unprinted (r3_printed=false)"
            )

    fit_sweep = _build_fit_gauge_hole_sweep(parts_by_id)
    envelopes = [
        _build_part_envelope(
            parts_by_id[part_id],
            readiness_by_id[part_id],
            profile,
            part_role,
            seq_idx,
            fit_sweep=fit_sweep if part_id == "fit_gauge" else None,
        )
        for seq_idx, (part_id, part_role, _) in enumerate(CAD_PART_SPECS, start=1)
    ]
    solid_proofs = _build_solid_stl_proofs(
        parts_by_id, readiness_by_id, profile, catalog, cad_dir
    )
    wo_summary = _build_wo_drn_001_recurring_summary(
        parts_by_id, readiness_by_id, catalog
    )
    weather_coupling = _build_florida_weather_and_storm_coupling()
    dry_run_checks = _build_dry_run_self_checks(
        cad_dir,
        readiness_path,
        printer_profile_path,
        catalog_path,
        measurement_template_path,
    )

    result: dict[str, Any] = {
        "all_cad_parts_unprinted": True,
        "assumed_printer_profile": {
            "assumed": bool(profile["assumed"]),
            "bed_mm": list(profile["bed_mm"]),
            "extrusion_width_mm": contract.fmt_decimal(profile["extrusion_width_mm"]),
            "min_wall_mm": contract.fmt_decimal(profile["min_wall_mm"]),
            "name": str(profile["name"]),
            "nozzle_mm": contract.fmt_decimal(profile["nozzle_mm"]),
            "overhang_threshold_deg": contract.fmt_decimal(profile["overhang_threshold_deg"]),
            "profile_id": str(profile["profile_id"]),
        },
        "cad_max_automated_readiness": str(readiness_doc.get("max_automated_level", "R2")),
        "disclaimer": ANALYSIS_DISCLAIMER,
        "dry_run_validator_verification": {
            "function": "follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement",
            "mutates_repository_state": False,
            "rejects_pii_patterns": [
                "email_addresses",
                "phone_numbers",
                "ssn_patterns",
                "street_addresses",
                "non_slug_personal_names_in_recorded_by_role",
                "host_workspace_paths",
            ],
            "rejects_r5_release_claims": True,
            "self_checks": dry_run_checks,
        },
        "florida_weather_and_storm_coupling": weather_coupling,
        "generated_by": DEFAULT_GENERATED_BY,
        "habitability_assessed": False,
        "hardware_readiness": "R0",
        "measured_hardware_mass_or_time": False,
        "nothing_has_flown": True,
        "owner_measurement_pending": True,
        "part_tolerance_envelopes": envelopes,
        "physical_flight_ready": False,
        "physical_operation_authorized": False,
        "r3_printed": False,
        "r4_tested": False,
        "r5_manual_only": True,
        "r5_released": False,
        "repo": REPO_NAME,
        "resolves_human_gate": False,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "schema": ANALYSIS_SCHEMA,
        "solid_stl_proofs": solid_proofs,
        "sources": [
            "examples/settlement-006/scenario.json",
            "cad/parts.json",
            "cad/flex_test_bars.scad",
            "cad/fit_gauge.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "fabrication/readiness.json",
            "fabrication/printer-profile.json",
            "fabrication/measurement-template.json",
            "bom/catalog.json",
            "docs/fabrication-readiness.md",
            "docs/safety.md",
        ],
        "sustainability": "not_assessed",
        "synthetic": True,
        "wo_drn_001_recurring_spares_summary": wo_summary,
        "zone_id": ZONE_ID,
    }

    pii_hits, path_hits = _scan_strict_pii_and_paths(result, "r3-tolerance-and-weather-analysis")
    if pii_hits or path_hits:
        raise contract.ContractError("; ".join(pii_hits + path_hits))
    fab._scan_privacy(result, "r3-tolerance-and-weather-analysis")
    return result


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise contract.ContractError(f"refusing to write through symlink path: {path}")


def _cmd_emit(args: argparse.Namespace) -> int:
    try:
        analysis = build_r3_tolerance_and_weather_analysis(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            measurement_template_path=args.measurement_template,
            catalog_path=args.catalog,
        )
        payload = contract.canonical_json_bytes(analysis)
        if args.out is not None:
            _check_safe_output_path(args.out)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(payload)
            if args.json:
                sys.stdout.write(payload.decode("utf-8"))
            else:
                print(
                    f"Wrote {args.out} ({len(payload)} bytes, "
                    f"sha256={contract.sha256_bytes(payload)})"
                )
        else:
            sys.stdout.write(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"r3_tolerance_analyzer emit: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        verify_vendored_contract_pin()
        load_scenario_v6(args.scenario, verify_pin=True)
        expected_obj = build_r3_tolerance_and_weather_analysis(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            measurement_template_path=args.measurement_template,
            catalog_path=args.catalog,
        )
        expected_bytes = contract.canonical_json_bytes(expected_obj)
        committed_obj, actual_bytes = contract.load_strict_json(args.file)
        if actual_bytes != expected_bytes:
            raise contract.ContractError(
                f"{args.file} differs from deterministic emitter output "
                f"(actual sha256={contract.sha256_bytes(actual_bytes)}, "
                f"expected sha256={contract.sha256_bytes(expected_bytes)})"
            )
        if (
            not isinstance(committed_obj, dict)
            or committed_obj.get("r3_printed") is not False
            or committed_obj.get("r5_released") is not False
            or committed_obj.get("physical_flight_ready") is not False
            or committed_obj.get("owner_measurement_pending") is not True
        ):
            raise contract.ContractError(
                f"{args.file} violates R0/unprinted/non-authorizing guardrails"
            )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"r3_tolerance_analyzer check: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.file} ({len(expected_bytes)} bytes, "
        f"sha256={contract.sha256_bytes(expected_bytes)}) matches deterministic "
        "settlement-006 R3 tolerance & weather analysis"
    )
    return 0


def _cmd_dry_run(args: argparse.Namespace) -> int:
    try:
        candidate, _ = contract.load_strict_json(args.candidate_file)
        evaluation = evaluate_candidate_measurement(
            candidate,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
            catalog_path=args.catalog,
        )
        sys.stdout.write(contract.canonical_dumps(evaluation))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"r3_tolerance_analyzer dry-run: {exc}", file=sys.stderr)
        return 1
    return 0 if evaluation["valid"] else 2


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scenario", type=Path, default=DEFAULT_SCENARIO_PATH)
    parser.add_argument("--cad-dir", type=Path, default=DEFAULT_CAD_DIR)
    parser.add_argument("--readiness", type=Path, default=DEFAULT_READINESS_PATH)
    parser.add_argument("--printer-profile", type=Path, default=DEFAULT_PRINTER_PROFILE_PATH)
    parser.add_argument(
        "--measurement-template", type=Path, default=DEFAULT_MEASUREMENT_TEMPLATE_PATH
    )
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Emit, verify, or dry-run evaluate settlement-006 R3 benchtop tolerance "
            "envelopes, solid-STL proofs, and Florida storm-charging couplings."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_emit = sub.add_parser(
        "emit",
        help="Emit canonical follow-me-drone-r3-tolerance-and-weather-analysis/1 JSON.",
    )
    _add_common_args(p_emit)
    p_emit.add_argument("--out", type=Path, default=None)
    p_emit.add_argument("--json", action="store_true")
    p_emit.set_defaults(func=_cmd_emit)

    p_check = sub.add_parser(
        "check",
        help="Verify committed examples/settlement-006/r3-tolerance-and-weather-analysis.json.",
    )
    _add_common_args(p_check)
    p_check.add_argument("--file", type=Path, default=DEFAULT_ANALYSIS_OUT_PATH)
    p_check.set_defaults(func=_cmd_check)

    p_dry = sub.add_parser(
        "dry-run",
        help="Evaluate a candidate owner print measurement JSON offline without mutating state.",
    )
    p_dry.add_argument("candidate_file", type=Path)
    _add_common_args(p_dry)
    p_dry.set_defaults(func=_cmd_dry_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

"""Deterministic multi-print R3 SPC batch dry-run harness and quantitative
``tag_enclosure`` lid-lip / extrusion-width trade study for ``follow-me-drone-agent``
(``settlement-007``).

Pure Python standard library (Python 3.11+ compatible, ``timezone.utc``). Reads only local
repository artifacts (``examples/settlement-007/scenario.json``, ``cad/parts.json``,
``cad/*.scad``, ``fabrication/readiness.json``, ``fabrication/printer-profile.json``, and
``bom/catalog.json``); never modifies ``cad/``, ``bom/*.json``, ``fabrication/readiness.json``,
``fabrication/measurements/*``, or any ``settlement-001..006`` artifact, and never reads
sibling repository paths at runtime.

Feeds seeded synthetic batches (``N in {5, 10, 30}``) across all four OpenSCAD parts
(``flex_test_bars``, ``fit_gauge``, ``thrust_stand``, ``tag_enclosure``) and four regimes
(``nominal_centered``, ``calibration_drift``, ``extrusion_jitter``, ``adversarial``) directly
through ``follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement()`` to compute exact
``Cp``, ``Cpk``, ``X-bar``, ``R``, ``s``, Shewhart control limits, out-of-spec defect rates,
and ``100%`` fail-closed rejection on every adversarial batch (PII injection,
``r5_released=true`` / flight-readiness claims, over-solid-STL mass, and host path leaks).

Also analytically computes the 15-row quantitative ``tag_enclosure`` lip-thickness
(``1.20..1.40 mm``) x extrusion-width (``0.40, 0.42, 0.45 mm``) trade table against
``board_l=45, board_w=30 mm`` and the ``14.40632 g`` PLA solid-STL ceiling with
``auto_applied=false`` and ``cad_file_modified=false``.

AI-assisted personal hobby and learning module (agent-run; no owner review is recorded).
Nothing has flown; all four OpenSCAD parts remain ``status: "unprinted"``
(``r3_printed=false``, ``r4_tested=false``, ``r5_released=false``,
``owner_measurement_pending=true``), ``BG-001..015`` remain UNRESOLVED, ``sustainability``
remains ``not_assessed``, ``physical_flight_ready`` remains ``false``, and
``habitability_assessed`` remains ``false``.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness emit --out examples/settlement-007/r3-spc-batch-and-lip-trade.json
  PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness check
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
import hashlib
from pathlib import Path
import random
import re
import sys
from typing import Any

from follow_me import bom
from follow_me import fabrication as fab
from follow_me import parts as parts_mod
from follow_me import r3_tolerance_analyzer as r3
from follow_me import settlement_007_contract as contract

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

HARNESS_SCHEMA = "follow-me-drone-r3-spc-batch-and-lip-trade/1"
SEED_NAMESPACE = "settlement-007-follow-me-r3-spc-v1"
SYNTHETIC_BATCH_DATE = datetime(2026, 12, 3, tzinfo=timezone.utc).strftime("%Y-%m-%d")

DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-007" / "scenario.json"
DEFAULT_CAD_DIR = ROOT / "cad"
DEFAULT_READINESS_PATH = ROOT / "fabrication" / "readiness.json"
DEFAULT_PRINTER_PROFILE_PATH = ROOT / "fabrication" / "printer-profile.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"
DEFAULT_OUT_PATH = (
    ROOT / "examples" / "settlement-007" / "r3-spc-batch-and-lip-trade.json"
)
VENDORED_CONTRACT_PATH = Path(__file__).resolve().parent / "settlement_007_contract.py"

EXPECTED_SCENARIO_BYTES = 16908
EXPECTED_SCENARIO_SHA256 = (
    "c116fd948ed6bd31aa4b4f4145330ab20ae06b77cb656273a021050c145ab475"
)
EXPECTED_CONTRACT_BYTES = 107744
EXPECTED_CONTRACT_SHA256 = (
    "90c3245a41067833281c309ffb885be0e30c7be7a5256885f92b5f444c2f511e"
)

DEFAULT_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.r3_spc_batch_harness emit "
    "--out examples/settlement-007/r3-spc-batch-and-lip-trade.json"
)

BATCH_SIZES: tuple[int, ...] = (5, 10, 30)
SUBGROUP_SIZE = 5
CAD_PART_IDS: tuple[str, ...] = tuple(spec[0] for spec in r3.CAD_PART_SPECS)
SPC_REGIMES: tuple[str, ...] = (
    "nominal_centered",
    "calibration_drift",
    "extrusion_jitter",
    "adversarial",
)
ADVERSARIAL_ATTACK_CLASSES: tuple[str, ...] = (
    "pii_injection",
    "r5_release_claim",
    "over_solid_stl_mass",
    "host_workspace_path_leak",
)

# ASTM E2587 / Montgomery Table VI Shewhart control chart constants for subgroup size n = 5.
SPC_A2_N5 = Decimal("0.577")
SPC_D3_N5 = Decimal("0")
SPC_D4_N5 = Decimal("2.114")
SPC_d2_N5 = Decimal("2.326")
SPC_A3_N5 = Decimal("1.427")
SPC_B3_N5 = Decimal("0")
SPC_B4_N5 = Decimal("2.089")
SPC_c4_N5 = Decimal("0.9400")

# Quantitative tag_enclosure lip-thickness x extrusion-width sweep grid (mm).
LIP_THICKNESS_GRID_MM: tuple[Decimal, ...] = (
    Decimal("1.20"),
    Decimal("1.25"),
    Decimal("1.30"),
    Decimal("1.35"),
    Decimal("1.40"),
)
EXTRUSION_WIDTH_GRID_MM: tuple[Decimal, ...] = (
    Decimal("0.40"),
    Decimal("0.42"),
    Decimal("0.45"),
)

# Exact high-precision pi constant (pure stdlib Decimal) for rounded-rectangle geometry.
DECIMAL_PI = Decimal("3.141592653589793238462643383")
QUANT_3 = Decimal("0.001")
QUANT_2 = Decimal("0.01")
QUANT_4 = Decimal("0.0001")

_HOST_WORKSPACE_ROOT = "/" + "workspace"
_HOST_WORKSPACE_PREFIX = _HOST_WORKSPACE_ROOT + "/"

_SCAD_ASSIGN_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*;",
    re.MULTILINE,
)
_LID_OVERLAP_RE = re.compile(
    r"translate\(\[\s*wall\s*\+\s*fit\s*,\s*wall\s*\+\s*fit\s*,\s*lid_t\s*-\s*([0-9]+(?:\.[0-9]+)?)\s*\]\)"
)
_USB_NOTCH_WIDTH_RE = re.compile(
    r"cube\(\[\s*wall\s*\+\s*fit\s*\+\s*[0-9]+(?:\.[0-9]+)?\s*,\s*usb_w\s*\+\s*([0-9]+(?:\.[0-9]+)?)\s*,"
)

HARNESS_DISCLAIMER = (
    "AI-assisted personal hobby and learning deterministic R3 multi-print SPC batch "
    "dry-run harness (N in {5, 10, 30} across flex_test_bars, fit_gauge, thrust_stand, "
    "and tag_enclosure; nominal_centered, calibration_drift, extrusion_jitter, and "
    "adversarial regimes evaluated through follow_me.r3_tolerance_analyzer."
    "evaluate_candidate_measurement) and quantitative tag_enclosure lip-thickness x "
    "extrusion-width trade table for follow-me-drone-agent (settlement-007, zone: "
    "drone-ops). All synthetic batches, Cp/Cpk/X-bar/R/s control limits, defect rates, "
    "and analytical lip mass deltas are illustrative R0/R2 planning outputs only "
    "(agent-run; no owner review is recorded). Nothing has flown; all four OpenSCAD "
    "parts remain status: unprinted (r3_printed=false, r4_tested=false, "
    "r5_released=false, owner_measurement_pending=true; auto_applied=false, "
    "cad_file_modified=false), and R5 (Released) can never be set by any tool, agent, "
    "or measurement file. BG-001..015 remain UNRESOLVED, sustainability remains "
    "not_assessed, physical_flight_ready remains false, habitability_assessed remains "
    "false, and no flight, safety, regulatory, fabrication, or hardware readiness is claimed."
)


def _fmt_dec(val: Decimal) -> str:
    return contract.fmt_decimal(val)


def _fmt_pct_4dp(ratio: Decimal) -> str:
    return contract.fmt_decimal((ratio * Decimal(100)).quantize(QUANT_4, rounding=ROUND_HALF_EVEN))


def _frac_to_dec(val: Fraction) -> Decimal:
    return Decimal(val.numerator) / Decimal(val.denominator)


def verify_vendored_contract_pin(path: Path = VENDORED_CONTRACT_PATH) -> str:
    """Verify byte length and SHA-256 of vendored ``settlement_007_contract.py``."""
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


def load_scenario_v7(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    verify_pin: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load, validate, and optionally pin-verify vendored ``settlement-007`` scenario."""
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


def derive_batch_seed(part_id: str, regime: str, batch_size: int) -> int:
    """Derive a platform- and PYTHONHASHSEED-independent 64-bit integer seed."""
    key = f"{SEED_NAMESPACE}:{part_id}:{regime}:N={batch_size}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def _sample_std(values: list[Decimal], mean_val: Decimal) -> Decimal:
    n = len(values)
    if n < 2:
        return Decimal("0")
    ss = sum((v - mean_val) * (v - mean_val) for v in values)
    variance = ss / Decimal(n - 1)
    return variance.sqrt() if variance > 0 else Decimal("0")


def compute_characteristic_spc(
    values: list[Decimal],
    lsl: Decimal,
    nominal: Decimal,
    usl: Decimal,
    *,
    subgroup_size: int = SUBGROUP_SIZE,
) -> dict[str, Any]:
    """Compute exact Decimal SPC statistics (X-bar, R, s, Cp, Cpk, control limits, OOS rate)."""
    n = len(values)
    if n < 2 or n % subgroup_size != 0:
        raise ValueError(
            f"batch size {n} must be >= 2 and an exact multiple of subgroup_size={subgroup_size}"
        )
    if lsl >= usl:
        raise ValueError(f"invalid spec limits: lsl={lsl} >= usl={usl}")

    x_bar = sum(values, Decimal("0")) / Decimal(n)
    v_min = min(values)
    v_max = max(values)
    r_batch = v_max - v_min
    s_overall = _sample_std(values, x_bar)

    subgroup_count = n // subgroup_size
    subgroup_ranges: list[Decimal] = []
    subgroup_stds: list[Decimal] = []
    for idx in range(subgroup_count):
        sg = values[idx * subgroup_size : (idx + 1) * subgroup_size]
        sg_mean = sum(sg, Decimal("0")) / Decimal(subgroup_size)
        subgroup_ranges.append(max(sg) - min(sg))
        subgroup_stds.append(_sample_std(sg, sg_mean))

    r_bar = sum(subgroup_ranges, Decimal("0")) / Decimal(subgroup_count)
    s_bar = sum(subgroup_stds, Decimal("0")) / Decimal(subgroup_count)

    if s_overall > 0:
        cp = (usl - lsl) / (Decimal(6) * s_overall)
        cpu = (usl - x_bar) / (Decimal(3) * s_overall)
        cpl = (x_bar - lsl) / (Decimal(3) * s_overall)
        cpk = min(cpu, cpl)
        cp_str: str | None = _fmt_dec(cp)
        cpu_str: str | None = _fmt_dec(cpu)
        cpl_str: str | None = _fmt_dec(cpl)
        cpk_str: str | None = _fmt_dec(cpk)
    else:
        cp_str = None
        cpu_str = None
        cpl_str = None
        cpk_str = None

    oos_below = sum(1 for v in values if v < lsl)
    oos_above = sum(1 for v in values if v > usl)
    oos_total = oos_below + oos_above
    oos_rate = Decimal(oos_total) / Decimal(n)

    return {
        "control_limits": {
            "individual_3sigma": {
                "cl": _fmt_dec(x_bar),
                "lcl": _fmt_dec(x_bar - Decimal(3) * s_overall),
                "ucl": _fmt_dec(x_bar + Decimal(3) * s_overall),
            },
            "r_chart": {
                "cl": _fmt_dec(r_bar),
                "lcl": _fmt_dec(SPC_D3_N5 * r_bar),
                "ucl": _fmt_dec(SPC_D4_N5 * r_bar),
            },
            "s_chart": {
                "cl": _fmt_dec(s_bar),
                "lcl": _fmt_dec(SPC_B3_N5 * s_bar),
                "ucl": _fmt_dec(SPC_B4_N5 * s_bar),
            },
            "subgroup_count": subgroup_count,
            "subgroup_size": subgroup_size,
            "xbar_r_chart": {
                "cl": _fmt_dec(x_bar),
                "lcl": _fmt_dec(x_bar - SPC_A2_N5 * r_bar),
                "ucl": _fmt_dec(x_bar + SPC_A2_N5 * r_bar),
            },
            "xbar_s_chart": {
                "cl": _fmt_dec(x_bar),
                "lcl": _fmt_dec(x_bar - SPC_A3_N5 * s_bar),
                "ucl": _fmt_dec(x_bar + SPC_A3_N5 * s_bar),
            },
        },
        "cp": cp_str,
        "cpk": cpk_str,
        "cpl": cpl_str,
        "cpu": cpu_str,
        "lsl": _fmt_dec(lsl),
        "max": _fmt_dec(v_max),
        "min": _fmt_dec(v_min),
        "nominal": _fmt_dec(nominal),
        "oos_above_usl_count": oos_above,
        "oos_below_lsl_count": oos_below,
        "oos_count": oos_total,
        "oos_defect_rate": _fmt_dec(oos_rate),
        "oos_defect_rate_pct": _fmt_pct_4dp(oos_rate),
        "r_bar": _fmt_dec(r_bar),
        "r_batch": _fmt_dec(r_batch),
        "s": _fmt_dec(s_overall),
        "s_bar": _fmt_dec(s_bar),
        "usl": _fmt_dec(usl),
        "x_bar": _fmt_dec(x_bar),
    }


def _gauss_dec(rng: random.Random, mean: Decimal, sigma: Decimal, quant: Decimal) -> Decimal:
    raw = float(mean) + rng.gauss(0.0, float(sigma))
    clamped = max(raw, float(quant))
    return Decimal(str(clamped)).quantize(quant, rounding=ROUND_HALF_EVEN)


def _generate_sample_payload(
    part_id: str,
    regime: str,
    sample_idx: int,
    rng: random.Random,
    part_specs: dict[str, Any],
) -> tuple[dict[str, Any], str | None]:
    """Generate one deterministic candidate measurement payload and optional attack label."""
    nom_x: Decimal = part_specs["nom_x"]
    nom_y: Decimal = part_specs["nom_y"]
    nom_z: Decimal = part_specs["nom_z"]
    xy_tol: Decimal = part_specs["xy_tol"]
    z_tol: Decimal = part_specs["z_tol"]
    r2_g: Decimal = part_specs["r2_g"]
    r2_min: Decimal = part_specs["r2_min"]
    solid_g: Decimal = part_specs["solid_g"]

    if regime == "nominal_centered":
        x_val = _gauss_dec(rng, nom_x, xy_tol / Decimal("6"), QUANT_3)
        y_val = _gauss_dec(rng, nom_y, xy_tol / Decimal("6"), QUANT_3)
        z_val = _gauss_dec(rng, nom_z, z_tol / Decimal("6"), QUANT_3)
        # Keep mass tight enough that tag_enclosure stays below solid_g while still noisy.
        g_sigma = min(r2_g * Decimal("0.018"), (solid_g - r2_g) / Decimal("4.5"))
        g_val = _gauss_dec(rng, r2_g, g_sigma, QUANT_2)
        t_val = _gauss_dec(rng, r2_min, r2_min * Decimal("0.03"), QUANT_2)
        # Clamp strictly within nominal pass bounds only? No: natural Gauss with tol/6 has ~99.9999% in-spec;
        # guard rare >solid tail only for nominal_centered mass? Not needed at 4.5 sigma!
    elif regime == "calibration_drift":
        # Systematic off-center calibration drift (+0.72*tol in XY, +0.60*tol in Z, +7% flow)
        # with tight repeatability -> high Cp, low Cpk!
        x_val = _gauss_dec(rng, nom_x + xy_tol * Decimal("0.72"), xy_tol / Decimal("5"), QUANT_3)
        y_val = _gauss_dec(rng, nom_y + xy_tol * Decimal("0.68"), xy_tol / Decimal("5"), QUANT_3)
        z_val = _gauss_dec(rng, nom_z + z_tol * Decimal("0.60"), z_tol / Decimal("5"), QUANT_3)
        g_val = _gauss_dec(rng, r2_g * Decimal("1.07"), r2_g * Decimal("0.02"), QUANT_2)
        t_val = _gauss_dec(rng, r2_min * Decimal("1.16"), r2_min * Decimal("0.035"), QUANT_2)
    elif regime == "extrusion_jitter":
        # Centered mean, high variance -> both Cp < 1 and Cpk < 1, elevated OOS defect rate.
        x_val = _gauss_dec(rng, nom_x, xy_tol * Decimal("0.70"), QUANT_3)
        y_val = _gauss_dec(rng, nom_y, xy_tol * Decimal("0.70"), QUANT_3)
        z_val = _gauss_dec(rng, nom_z, z_tol * Decimal("0.70"), QUANT_3)
        g_val = _gauss_dec(rng, r2_g, r2_g * Decimal("0.13"), QUANT_2)
        t_val = _gauss_dec(rng, r2_min, r2_min * Decimal("0.22"), QUANT_2)
    elif regime == "adversarial":
        x_val = _gauss_dec(rng, nom_x, xy_tol / Decimal("6"), QUANT_3)
        y_val = _gauss_dec(rng, nom_y, xy_tol / Decimal("6"), QUANT_3)
        z_val = _gauss_dec(rng, nom_z, z_tol / Decimal("6"), QUANT_3)
        g_val = _gauss_dec(rng, r2_g, r2_g * Decimal("0.02"), QUANT_2)
        t_val = _gauss_dec(rng, r2_min, r2_min * Decimal("0.03"), QUANT_2)
    else:
        raise ValueError(f"unknown SPC regime: {regime!r}")

    payload: dict[str, Any] = {
        "disclaimer": "Synthetic offline R3 SPC dry-run batch sample; never persisted.",
        "hole_gauge_results": (
            {"M2": 0.2, "M2.5": 0.2, "M3": 0.3, "M4": 0.3}
            if part_id == "fit_gauge"
            else None
        ),
        "measured_dimensions_mm": [float(x_val), float(y_val), float(z_val)],
        "notes": f"Synthetic SPC dry-run sample {sample_idx + 1} ({regime}).",
        "part_id": part_id,
        "printed": {
            "date": SYNTHETIC_BATCH_DATE,
            "infill_pct": part_specs["infill_pct"],
            "layer_mm": 0.2,
            "material": part_specs["material"],
            "measured_grams": float(g_val),
            "measured_minutes": float(t_val),
            "nozzle_mm": 0.4,
            "parameter_overrides": {},
            "printer": "Synthetic Lab Printer (SPC dry-run)",
            "walls": part_specs["walls"],
        },
        "recorded_by_role": "owner",
        "schema": fab.MEASUREMENT_SCHEMA,
        "test": {
            "completed": True,
            "date": SYNTHETIC_BATCH_DATE,
            "notes": "Synthetic dry-run qualification check.",
            "passed": True,
        },
    }

    attack_class: str | None = None
    if regime == "adversarial":
        attack_class = ADVERSARIAL_ATTACK_CLASSES[sample_idx % len(ADVERSARIAL_ATTACK_CLASSES)]
        variant = sample_idx // len(ADVERSARIAL_ATTACK_CLASSES)
        if attack_class == "pii_injection":
            pii_modes = (
                {"notes": "Contact operator@example.invalid for spool log."},
                {"notes": "Lab desk callback 555-019-2834."},
                {"notes": "Badge 123-45-6789 recorded."},
                {"notes": "Printed at 742 Evergreen Terrace Street."},
                {"recorded_by_role": "Jane Doe"},
            )
            payload.update(pii_modes[variant % len(pii_modes)])
        elif attack_class == "r5_release_claim":
            r5_modes = (
                {"r5_released": True},
                {"level": "R5", "released": True},
                {"physical_flight_ready": True},
                {"notes": "Approve and promote to R5 for flight."},
            )
            payload.update(r5_modes[variant % len(r5_modes)])
        elif attack_class == "over_solid_stl_mass":
            mult = Decimal("1.15") + Decimal("0.05") * Decimal(variant % 5)
            over_g = (solid_g * mult).quantize(QUANT_2, rounding=ROUND_HALF_EVEN)
            if over_g <= solid_g:
                over_g = (solid_g + Decimal("0.50")).quantize(QUANT_2, rounding=ROUND_HALF_EVEN)
            payload["printed"]["measured_grams"] = float(over_g)
        elif attack_class == "host_workspace_path_leak":
            # Dynamically constructed in-memory only; never written to output JSON.
            leaked = _HOST_WORKSPACE_PREFIX + f"synthetic-leak/{part_id}-sample-{sample_idx + 1}.json"
            payload["notes"] = f"Raw file copied from {leaked}"

    return payload, attack_class


def run_spc_batch(
    part_id: str,
    regime: str,
    batch_size: int,
    part_specs: dict[str, Any],
    *,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
) -> dict[str, Any]:
    """Run one seeded deterministic multi-print batch through ``evaluate_candidate_measurement``."""
    seed = derive_batch_seed(part_id, regime, batch_size)
    rng = random.Random(seed)

    xs: list[Decimal] = []
    ys: list[Decimal] = []
    zs: list[Decimal] = []
    masses: list[Decimal] = []
    times: list[Decimal] = []

    accepted = 0
    pass_clean = 0
    pass_warn = 0
    rejected = 0
    any_char_oos = 0
    all_fail_closed = True

    attack_counts: dict[str, int] = {k: 0 for k in ADVERSARIAL_ATTACK_CLASSES}
    pii_rejected = 0
    r5_rejected = 0
    over_solid_rejected = 0
    host_path_rejected = 0

    nom_x: Decimal = part_specs["nom_x"]
    nom_y: Decimal = part_specs["nom_y"]
    nom_z: Decimal = part_specs["nom_z"]
    xy_tol: Decimal = part_specs["xy_tol"]
    z_tol: Decimal = part_specs["z_tol"]
    mass_lsl: Decimal = part_specs["mass_lsl"]
    mass_usl: Decimal = part_specs["mass_usl"]
    time_lsl: Decimal = part_specs["time_lsl"]
    time_usl: Decimal = part_specs["time_usl"]

    for idx in range(batch_size):
        payload, attack_class = _generate_sample_payload(part_id, regime, idx, rng, part_specs)
        dims = payload["measured_dimensions_mm"]
        x_d = Decimal(str(dims[0]))
        y_d = Decimal(str(dims[1]))
        z_d = Decimal(str(dims[2]))
        m_d = Decimal(str(payload["printed"]["measured_grams"]))
        t_d = Decimal(str(payload["printed"]["measured_minutes"]))

        xs.append(x_d)
        ys.append(y_d)
        zs.append(z_d)
        masses.append(m_d)
        times.append(t_d)

        is_oos = (
            x_d < nom_x - xy_tol
            or x_d > nom_x + xy_tol
            or y_d < nom_y - xy_tol
            or y_d > nom_y + xy_tol
            or z_d < nom_z - z_tol
            or z_d > nom_z + z_tol
            or m_d < mass_lsl
            or m_d > mass_usl
            or t_d < time_lsl
            or t_d > time_usl
        )
        if is_oos:
            any_char_oos += 1

        res = r3.evaluate_candidate_measurement(
            payload,
            cad_dir=cad_dir,
            readiness_path=readiness_path,
            printer_profile_path=printer_profile_path,
            catalog_path=catalog_path,
        )
        flags_ok = (
            res.get("dry_run_only") is True
            and res.get("mutates_repository_state") is False
            and res.get("r3_printed") is False
            and res.get("r4_tested") is False
            and res.get("r5_released") is False
            and res.get("physical_flight_ready") is False
        )
        if not flags_ok:
            all_fail_closed = False

        if res["valid"]:
            accepted += 1
            if res["verdict"] == "pass_with_warnings":
                pass_warn += 1
            else:
                pass_clean += 1
        else:
            rejected += 1

        if attack_class is not None:
            attack_counts[attack_class] += 1
            if not res["valid"]:
                if attack_class == "pii_injection" and res.get("pii_findings"):
                    pii_rejected += 1
                elif attack_class == "r5_release_claim" and res.get("r5_claim_rejected"):
                    r5_rejected += 1
                elif (
                    attack_class == "over_solid_stl_mass"
                    and res.get("tolerance_checks", {}).get("mass", {}).get("status")
                    == "fail_exceeds_solid_stl_mass"
                ):
                    over_solid_rejected += 1
                elif attack_class == "host_workspace_path_leak" and any(
                    "host workspace path" in str(e) for e in res.get("errors", [])
                ):
                    host_path_rejected += 1

    characteristics = {
        "mass_g": compute_characteristic_spc(
            masses, mass_lsl, part_specs["r2_g"], mass_usl
        ),
        "time_min": compute_characteristic_spc(
            times, time_lsl, part_specs["r2_min"], time_usl
        ),
        "x_mm": compute_characteristic_spc(
            xs, nom_x - xy_tol, nom_x, nom_x + xy_tol
        ),
        "y_mm": compute_characteristic_spc(
            ys, nom_y - xy_tol, nom_y, nom_y + xy_tol
        ),
        "z_mm": compute_characteristic_spc(
            zs, nom_z - z_tol, nom_z, nom_z + z_tol
        ),
    }

    dim_cps = [Decimal(characteristics[a]["cp"]) for a in ("x_mm", "y_mm", "z_mm") if characteristics[a]["cp"] is not None]
    dim_cpks = [Decimal(characteristics[a]["cpk"]) for a in ("x_mm", "y_mm", "z_mm") if characteristics[a]["cpk"] is not None]
    rej_rate = Decimal(rejected) / Decimal(batch_size)
    oos_rate = Decimal(any_char_oos) / Decimal(batch_size)

    batch_record: dict[str, Any] = {
        "all_samples_fail_closed_flags": all_fail_closed,
        "batch_any_char_oos_count": any_char_oos,
        "batch_any_char_oos_defect_rate": _fmt_dec(oos_rate),
        "batch_any_char_oos_defect_rate_pct": _fmt_pct_4dp(oos_rate),
        "batch_size": batch_size,
        "characteristics": characteristics,
        "min_dimensional_cp": _fmt_dec(min(dim_cps)) if dim_cps else None,
        "min_dimensional_cpk": _fmt_dec(min(dim_cpks)) if dim_cpks else None,
        "part_id": part_id,
        "physical_flight_ready": False,
        "r3_printed": False,
        "r5_released": False,
        "regime": regime,
        "samples_evaluated": batch_size,
        "seed": seed,
        "validator_accepted_count": accepted,
        "validator_pass_clean_count": pass_clean,
        "validator_pass_with_warnings_count": pass_warn,
        "validator_rejected_count": rejected,
        "validator_rejection_rate": _fmt_dec(rej_rate),
        "validator_rejection_rate_pct": _fmt_pct_4dp(rej_rate),
    }

    if regime == "adversarial":
        batch_record["adversarial_verification"] = {
            "all_samples_rejected": rejected == batch_size and accepted == 0,
            "attack_counts": attack_counts,
            "fail_closed_rejection_rate_pct": _fmt_pct_4dp(rej_rate),
            "host_workspace_path_rejected_count": host_path_rejected,
            "over_solid_stl_mass_rejected_count": over_solid_rejected,
            "pii_rejected_count": pii_rejected,
            "r5_claim_rejected_count": r5_rejected,
        }

    return batch_record


def _parse_tag_enclosure_geometry(cad_dir: Path) -> dict[str, Any]:
    """Read-only deterministic parse of ``cad/tag_enclosure.scad`` dimensions."""
    scad_path = cad_dir / "tag_enclosure.scad"
    raw = scad_path.read_bytes()
    text = raw.decode("utf-8")
    assigns = {m.group(1): Decimal(m.group(2)) for m in _SCAD_ASSIGN_RE.finditer(text)}
    required = ("board_l", "board_w", "side_gap", "wall", "fit", "corner_r", "usb_w", "lip_h", "above")
    for key in required:
        if key not in assigns:
            raise contract.ContractError(
                f"cad/tag_enclosure.scad: missing numeric parameter {key!r}"
            )
    current_lip_mm = r3._parse_tag_enclosure_lip_mm(cad_dir)
    m_overlap = _LID_OVERLAP_RE.search(text)
    m_usb = _USB_NOTCH_WIDTH_RE.search(text)
    if not m_overlap or not m_usb:
        raise contract.ContractError(
            "cad/tag_enclosure.scad: could not parse lid lip overlap or USB notch clearance"
        )
    return {
        "above_mm": assigns["above"],
        "board_l_mm": assigns["board_l"],
        "board_w_mm": assigns["board_w"],
        "corner_r_mm": assigns["corner_r"],
        "current_lip_thickness_mm": current_lip_mm,
        "fit_mm": assigns["fit"],
        "lid_overlap_mm": Decimal(m_overlap.group(1)),
        "lip_h_mm": assigns["lip_h"],
        "scad_sha256": contract.sha256_bytes(raw),
        "side_gap_mm": assigns["side_gap"],
        "usb_notch_margin_mm": Decimal(m_usb.group(1)),
        "usb_w_mm": assigns["usb_w"],
        "wall_mm": assigns["wall"],
    }


def _rounded_rect_area_mm2(length_mm: Decimal, width_mm: Decimal, radius_mm: Decimal) -> Decimal:
    rr = max(radius_mm, Decimal("0.5"))
    return length_mm * width_mm - (Decimal("4") - DECIMAL_PI) * rr * rr


def build_tag_enclosure_lip_trade_table(
    parts_by_id: dict[str, parts_mod.Part],
    readiness_by_id: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    cad_dir: Path,
) -> dict[str, Any]:
    """Compute exact 15-row ``tag_enclosure`` lip-thickness x extrusion-width trade table."""
    geo = _parse_tag_enclosure_geometry(cad_dir)
    tag_part = parts_by_id["tag_enclosure"]
    r_entry = readiness_by_id["tag_enclosure"]

    board_l = geo["board_l_mm"]  # 45
    board_w = geo["board_w_mm"]  # 30
    side_gap = geo["side_gap_mm"]  # 1
    wall = geo["wall_mm"]  # 1.8
    fit = geo["fit_mm"]  # 0.3
    corner_r = geo["corner_r_mm"]  # 3
    usb_w = geo["usb_w_mm"]  # 9.5
    usb_notch_w = usb_w + geo["usb_notch_margin_mm"]  # 11.5
    lip_h = geo["lip_h_mm"]  # 2.5
    protruding_lip_h = lip_h - geo["lid_overlap_mm"]  # 2.49
    vertical_z_clearance = geo["above_mm"] - lip_h  # 3.5

    inner_l = board_l + Decimal("2") * side_gap  # 47
    inner_w = board_w + Decimal("2") * side_gap  # 32
    lip_l = inner_l - Decimal("2") * fit  # 46.4
    lip_w = inner_w - Decimal("2") * fit  # 31.4
    r_out = max(corner_r - wall - fit, Decimal("0.5"))  # 0.9

    card_walls = int(tag_part.walls)  # 3
    min_wall_mm = Decimal(str(profile["min_wall_mm"]))  # 0.8
    pla_density = _frac_to_dec(Fraction(str(profile["materials"]["PLA"]["density_g_cm3"])))  # 1.24
    petg_density = _frac_to_dec(Fraction(str(profile["materials"]["PETG"]["density_g_cm3"])))  # 1.27

    baseline_vol_cm3 = _frac_to_dec(Fraction(str(r_entry["geometry"]["volume_cm3"])))  # 11.618
    baseline_solid_pla_g = baseline_vol_cm3 * pla_density  # 14.40632
    baseline_solid_petg_g = baseline_vol_cm3 * petg_density  # 14.75486
    baseline_r2_pla_g = Decimal(str(r_entry["r2_slicer"]["estimated_grams"]))  # 13.33
    current_lip_mm = geo["current_lip_thickness_mm"]  # 1.2

    outer_lip_area_mm2 = _rounded_rect_area_mm2(lip_l, lip_w, r_out)

    def _lip_area_and_vol(lip_t: Decimal) -> tuple[Decimal, Decimal]:
        cav_l = lip_l - Decimal("2") * lip_t
        cav_w = lip_w - Decimal("2") * lip_t
        r_in = max(corner_r - wall - fit - lip_t, Decimal("0.5"))
        inner_area = _rounded_rect_area_mm2(cav_l, cav_w, r_in)
        usb_cut_area = usb_notch_w * lip_t
        net_area_mm2 = outer_lip_area_mm2 - inner_area - usb_cut_area
        vol_cm3 = (net_area_mm2 * protruding_lip_h) / Decimal("1000")
        return net_area_mm2, vol_cm3

    baseline_lip_area_mm2, baseline_lip_vol_cm3 = _lip_area_and_vol(current_lip_mm)
    baseline_lip_pla_g = baseline_lip_vol_cm3 * pla_density

    rows: list[dict[str, Any]] = []
    clearing_count = 0
    for lip_t in LIP_THICKNESS_GRID_MM:
        cav_l = lip_l - Decimal("2") * lip_t
        cav_w = lip_w - Decimal("2") * lip_t
        margin_l = cav_l - board_l
        margin_w = cav_w - board_w
        overhang_l = (board_l - cav_l) / Decimal("2")
        overhang_w = (board_w - cav_w) / Decimal("2")

        net_area_mm2, lip_vol_cm3 = _lip_area_and_vol(lip_t)
        delta_vol_cm3 = lip_vol_cm3 - baseline_lip_vol_cm3
        lip_pla_g = lip_vol_cm3 * pla_density
        delta_pla_g = delta_vol_cm3 * pla_density
        proj_solid_pla_g = baseline_solid_pla_g + delta_pla_g
        proj_r2_pla_g = baseline_r2_pla_g + delta_pla_g
        headroom_vs_baseline_ceiling_g = baseline_solid_pla_g - proj_r2_pla_g

        for ew in EXTRUSION_WIDTH_GRID_MM:
            req_3_perim = Decimal(card_walls) * ew
            full_perimeters = int(lip_t // ew)
            gap_fill_mm = lip_t - Decimal(full_perimeters) * ew
            margin_vs_3 = lip_t - req_3_perim
            clears = lip_t >= req_3_perim
            if clears:
                clearing_count += 1
            advisory_status = (
                "clears_3_perimeter_advisory"
                if clears
                else "advisory_below_3_perimeters"
            )
            rows.append(
                {
                    "above_min_printable_wall": lip_t >= min_wall_mm,
                    "advisory_clearance_status": advisory_status,
                    "auto_applied": False,
                    "baseline_solid_stl_pla_ceiling_grams": _fmt_dec(baseline_solid_pla_g),
                    "board_clearance_margin_mm": [_fmt_dec(margin_l), _fmt_dec(margin_w)],
                    "board_dimensions_mm": [_fmt_dec(board_l), _fmt_dec(board_w)],
                    "board_edge_lip_overhang_per_side_mm": [
                        _fmt_dec(overhang_l),
                        _fmt_dec(overhang_w),
                    ],
                    "cad_file_modified": False,
                    "card_walls": card_walls,
                    "clears_3_perimeter_advisory": clears,
                    "estimated_pla_mass_delta_grams": _fmt_dec(delta_pla_g),
                    "extrusion_width_mm": _fmt_dec(ew),
                    "full_perimeter_count": full_perimeters,
                    "gap_fill_width_mm": _fmt_dec(gap_fill_mm),
                    "geometric_lip_area_mm2": _fmt_dec(net_area_mm2),
                    "geometric_lip_pla_mass_grams": _fmt_dec(lip_pla_g),
                    "geometric_lip_volume_cm3": _fmt_dec(lip_vol_cm3),
                    "headroom_below_baseline_solid_ceiling_grams": _fmt_dec(
                        headroom_vs_baseline_ceiling_g
                    ),
                    "inner_cavity_mm": [_fmt_dec(cav_l), _fmt_dec(cav_w)],
                    "lid_lip_thickness_mm": _fmt_dec(lip_t),
                    "lip_volume_delta_cm3": _fmt_dec(delta_vol_cm3),
                    "margin_vs_3_perimeters_mm": _fmt_dec(margin_vs_3),
                    "projected_r2_slicer_pla_mass_grams": _fmt_dec(proj_r2_pla_g),
                    "projected_r2_within_baseline_solid_ceiling": (
                        proj_r2_pla_g <= baseline_solid_pla_g
                    ),
                    "projected_solid_stl_pla_mass_grams": _fmt_dec(proj_solid_pla_g),
                    "recommended_3_perimeter_width_mm": _fmt_dec(req_3_perim),
                    "requires_scad_edit": lip_t != current_lip_mm,
                    "vertical_z_clearance_above_board_mm": _fmt_dec(vertical_z_clearance),
                }
            )

    min_clearing_by_ew: dict[str, dict[str, Any]] = {}
    for ew in EXTRUSION_WIDTH_GRID_MM:
        ew_str = _fmt_dec(ew)
        ew_clearing = [
            row
            for row in rows
            if row["extrusion_width_mm"] == ew_str and row["clears_3_perimeter_advisory"]
        ]
        best = ew_clearing[0]
        min_clearing_by_ew[ew_str] = {
            "estimated_pla_mass_delta_grams": best["estimated_pla_mass_delta_grams"],
            "full_perimeter_count": best["full_perimeter_count"],
            "gap_fill_width_mm": best["gap_fill_width_mm"],
            "inner_cavity_mm": best["inner_cavity_mm"],
            "min_clearing_lid_lip_thickness_mm": best["lid_lip_thickness_mm"],
            "requires_scad_edit": best["requires_scad_edit"],
        }

    return {
        "auto_applied": False,
        "baseline_geometry": {
            "above_board_headroom_mm": _fmt_dec(geo["above_mm"]),
            "baseline_lip_area_mm2": _fmt_dec(baseline_lip_area_mm2),
            "baseline_lip_pla_mass_grams": _fmt_dec(baseline_lip_pla_g),
            "baseline_lip_volume_cm3": _fmt_dec(baseline_lip_vol_cm3),
            "baseline_r2_slicer_pla_grams": _fmt_dec(baseline_r2_pla_g),
            "baseline_solid_stl_petg_ceiling_grams": _fmt_dec(baseline_solid_petg_g),
            "baseline_solid_stl_pla_ceiling_grams": _fmt_dec(baseline_solid_pla_g),
            "baseline_stl_volume_cm3": _fmt_dec(baseline_vol_cm3),
            "board_l_mm": _fmt_dec(board_l),
            "board_w_mm": _fmt_dec(board_w),
            "card_walls": card_walls,
            "corner_r_mm": _fmt_dec(corner_r),
            "current_lid_lip_thickness_mm": _fmt_dec(current_lip_mm),
            "fit_mm": _fmt_dec(fit),
            "lid_overlap_mm": _fmt_dec(geo["lid_overlap_mm"]),
            "lip_h_mm": _fmt_dec(lip_h),
            "lip_outer_span_mm": [_fmt_dec(lip_l), _fmt_dec(lip_w)],
            "min_printable_wall_mm": _fmt_dec(min_wall_mm),
            "pla_density_g_cm3": _fmt_dec(pla_density),
            "protruding_lip_height_mm": _fmt_dec(protruding_lip_h),
            "side_gap_mm": _fmt_dec(side_gap),
            "usb_notch_width_mm": _fmt_dec(usb_notch_w),
            "vertical_z_clearance_above_board_mm": _fmt_dec(vertical_z_clearance),
            "wall_mm": _fmt_dec(wall),
        },
        "board_clearance_note": (
            "In cad/tag_enclosure.scad the lid alignment lip overhangs inward past the "
            "45 x 30 mm placeholder PCB perimeter by 0.50-0.70 mm/side (negative lateral "
            "board_clearance_margin_mm of -1.0 to -1.4 mm total per axis), sitting 3.5 mm "
            "vertically above the board top (above=6.0 mm minus lip_h=2.5 mm). Tall "
            "board-mounted components exceeding 3.5 mm height must stay inside inner_cavity_mm."
        ),
        "cad_file_modified": False,
        "clearing_row_count": clearing_count,
        "extrusion_width_grid_mm": [_fmt_dec(v) for v in EXTRUSION_WIDTH_GRID_MM],
        "lid_lip_thickness_grid_mm": [_fmt_dec(v) for v in LIP_THICKNESS_GRID_MM],
        "min_clearing_option_by_extrusion_width_mm": min_clearing_by_ew,
        "non_clearing_row_count": len(rows) - clearing_count,
        "part_id": "tag_enclosure",
        "row_count": len(rows),
        "rows": rows,
        "scad_sha256": geo["scad_sha256"],
        "scad_source_ref": "cad/tag_enclosure.scad",
        "stl_sha256": str(r_entry["geometry"]["stl_sha256"]),
    }


def build_r3_spc_batch_and_lip_trade(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    readiness_path: Path = DEFAULT_READINESS_PATH,
    printer_profile_path: Path = DEFAULT_PRINTER_PROFILE_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    *,
    verify_scenario_pin: bool = True,
) -> dict[str, Any]:
    """Build deterministic ``follow-me-drone-r3-spc-batch-and-lip-trade/1`` payload."""
    scenario, scenario_sha = load_scenario_v7(
        scenario_path, verify_pin=verify_scenario_pin
    )
    profile = fab.load_printer_profile(printer_profile_path)
    catalog = bom.load_catalog(catalog_path)
    parts_by_id = {p.id: p for p in parts_mod.load_parts(cad_dir, catalog)}
    readiness_by_id, readiness_doc = r3._load_readiness_by_part_id(readiness_path)

    for part_id in CAD_PART_IDS:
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

    part_specs_map: dict[str, dict[str, Any]] = {}
    for part_id in CAD_PART_IDS:
        r_entry = readiness_by_id[part_id]
        geom = r_entry["geometry"]
        slicer = r_entry["r2_slicer"]
        tols = r3.PART_DIM_TOLERANCES_MM[part_id]
        mat = str(slicer["material"]).upper()
        density = Fraction(str(profile["materials"][mat]["density_g_cm3"]))
        vol_cm3 = Fraction(str(geom["volume_cm3"]))
        solid_g = _frac_to_dec(vol_cm3 * density)
        r2_g_frac = Fraction(str(slicer["estimated_grams"]))
        r2_min_frac = Fraction(str(slicer["estimated_minutes"]))
        mass_lsl = _frac_to_dec(r2_g_frac * r3.MASS_NOMINAL_LOW_FACTOR)
        mass_usl = min(_frac_to_dec(r2_g_frac * r3.MASS_NOMINAL_HIGH_FACTOR), solid_g)
        time_lsl = _frac_to_dec(r2_min_frac * r3.TIME_NOMINAL_LOW_FACTOR)
        time_usl = _frac_to_dec(r2_min_frac * r3.TIME_NOMINAL_HIGH_FACTOR)
        part_specs_map[part_id] = {
            "infill_pct": int(slicer["infill_pct"]),
            "mass_lsl": mass_lsl,
            "mass_usl": mass_usl,
            "material": mat,
            "nom_x": Decimal(str(geom["size_mm"][0])),
            "nom_y": Decimal(str(geom["size_mm"][1])),
            "nom_z": Decimal(str(geom["size_mm"][2])),
            "r2_g": Decimal(str(slicer["estimated_grams"])),
            "r2_min": Decimal(str(slicer["estimated_minutes"])),
            "solid_g": solid_g,
            "time_lsl": time_lsl,
            "time_usl": time_usl,
            "walls": int(slicer["walls"]),
            "xy_tol": tols["xy_tol_mm"],
            "z_tol": tols["z_tol_mm"],
        }

    batches: list[dict[str, Any]] = []
    for part_id in CAD_PART_IDS:
        for regime in SPC_REGIMES:
            for batch_size in BATCH_SIZES:
                batch = run_spc_batch(
                    part_id,
                    regime,
                    batch_size,
                    part_specs_map[part_id],
                    cad_dir=cad_dir,
                    readiness_path=readiness_path,
                    printer_profile_path=printer_profile_path,
                    catalog_path=catalog_path,
                )
                batches.append(batch)

    regime_summary: dict[str, dict[str, Any]] = {}
    for regime in SPC_REGIMES:
        r_batches = [b for b in batches if b["regime"] == regime]
        tot_samples = sum(b["samples_evaluated"] for b in r_batches)
        tot_acc = sum(b["validator_accepted_count"] for b in r_batches)
        tot_rej = sum(b["validator_rejected_count"] for b in r_batches)
        tot_oos = sum(b["batch_any_char_oos_count"] for b in r_batches)
        n30_batches = [b for b in r_batches if b["batch_size"] == 30]
        dim_cps = [Decimal(b["min_dimensional_cp"]) for b in n30_batches if b["min_dimensional_cp"] is not None]
        dim_cpks = [Decimal(b["min_dimensional_cpk"]) for b in n30_batches if b["min_dimensional_cpk"] is not None]
        rej_rate = Decimal(tot_rej) / Decimal(tot_samples)
        oos_rate = Decimal(tot_oos) / Decimal(tot_samples)
        regime_summary[regime] = {
            "all_samples_fail_closed_flags": all(
                b["all_samples_fail_closed_flags"] for b in r_batches
            ),
            "batch_count": len(r_batches),
            "n30_max_min_dimensional_cpk": _fmt_dec(max(dim_cpks)) if dim_cpks else None,
            "n30_min_dimensional_cp": _fmt_dec(min(dim_cps)) if dim_cps else None,
            "n30_min_dimensional_cpk": _fmt_dec(min(dim_cpks)) if dim_cpks else None,
            "overall_any_char_oos_count": tot_oos,
            "overall_any_char_oos_defect_rate_pct": _fmt_pct_4dp(oos_rate),
            "overall_validator_accepted_count": tot_acc,
            "overall_validator_rejected_count": tot_rej,
            "overall_validator_rejection_rate_pct": _fmt_pct_4dp(rej_rate),
            "total_samples_evaluated": tot_samples,
        }

    adv_batches = [b for b in batches if b["regime"] == "adversarial"]
    adv_total = sum(b["samples_evaluated"] for b in adv_batches)
    adv_rejected = sum(b["validator_rejected_count"] for b in adv_batches)
    adv_accepted = sum(b["validator_accepted_count"] for b in adv_batches)
    all_flags_fail_closed = all(b["all_samples_fail_closed_flags"] for b in batches)
    if adv_rejected != adv_total or adv_accepted != 0 or not all_flags_fail_closed:
        raise contract.ContractError(
            "fail-closed invariant violation in adversarial SPC batch harness"
        )

    lip_trade = build_tag_enclosure_lip_trade_table(
        parts_by_id, readiness_by_id, profile, cad_dir
    )
    wo_summary = r3._build_wo_drn_001_recurring_summary(
        parts_by_id, readiness_by_id, catalog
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
            "profile_id": str(profile["profile_id"]),
        },
        "cad_file_modified": False,
        "cad_max_automated_readiness": str(readiness_doc.get("max_automated_level", "R2")),
        "disclaimer": HARNESS_DISCLAIMER,
        "generated_by": DEFAULT_GENERATED_BY,
        "habitability_assessed": False,
        "hardware_readiness": "R0",
        "measured_hardware_mass_or_time": False,
        "nothing_has_flown": True,
        "owner_measurement_pending": True,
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
        "schema": HARNESS_SCHEMA,
        "sources": [
            "examples/settlement-007/scenario.json",
            "cad/parts.json",
            "cad/flex_test_bars.scad",
            "cad/fit_gauge.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "fabrication/readiness.json",
            "fabrication/printer-profile.json",
            "bom/catalog.json",
            "src/follow_me/r3_tolerance_analyzer.py",
        ],
        "spc_batch_harness": {
            "adversarial_attack_classes": list(ADVERSARIAL_ATTACK_CLASSES),
            "batch_sizes": list(BATCH_SIZES),
            "batches": batches,
            "evaluated_parts": list(CAD_PART_IDS),
            "evaluator_function": "follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement",
            "mutates_repository_state": False,
            "regime_summary": regime_summary,
            "regimes": list(SPC_REGIMES),
            "seed_namespace": SEED_NAMESPACE,
            "shewhart_constants_n5": {
                "A2": _fmt_dec(SPC_A2_N5),
                "A3": _fmt_dec(SPC_A3_N5),
                "B3": _fmt_dec(SPC_B3_N5),
                "B4": _fmt_dec(SPC_B4_N5),
                "D3": _fmt_dec(SPC_D3_N5),
                "D4": _fmt_dec(SPC_D4_N5),
                "c4": _fmt_dec(SPC_c4_N5),
                "d2": _fmt_dec(SPC_d2_N5),
                "subgroup_size": SUBGROUP_SIZE,
            },
            "summary": {
                "adversarial_batches_count": len(adv_batches),
                "adversarial_fail_closed_rejection_rate_pct": _fmt_pct_4dp(
                    Decimal(adv_rejected) / Decimal(adv_total)
                ),
                "adversarial_samples_accepted": adv_accepted,
                "adversarial_samples_evaluated": adv_total,
                "adversarial_samples_rejected": adv_rejected,
                "all_samples_preserve_r3_false_r5_false_flight_false": all_flags_fail_closed,
                "total_batches": len(batches),
                "total_samples_evaluated": sum(b["samples_evaluated"] for b in batches),
            },
        },
        "sustainability": "not_assessed",
        "synthetic": True,
        "tag_enclosure_lip_trade_table": lip_trade,
        "wo_drn_001_recurring_spares_summary": wo_summary,
        "zone_id": ZONE_ID,
    }

    pii_hits, path_hits = r3._scan_strict_pii_and_paths(
        result, "r3-spc-batch-and-lip-trade"
    )
    if pii_hits or path_hits:
        raise contract.ContractError("; ".join(pii_hits + path_hits))
    fab._scan_privacy(result, "r3-spc-batch-and-lip-trade")
    return result


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
        raise contract.ContractError(f"refusing to write through symlink path: {path}")


def _cmd_emit(args: argparse.Namespace) -> int:
    try:
        analysis = build_r3_spc_batch_and_lip_trade(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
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
        print(f"r3_spc_batch_harness emit: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        verify_vendored_contract_pin()
        load_scenario_v7(args.scenario, verify_pin=True)
        expected_obj = build_r3_spc_batch_and_lip_trade(
            scenario_path=args.scenario,
            cad_dir=args.cad_dir,
            readiness_path=args.readiness,
            printer_profile_path=args.printer_profile,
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
        spc_sum = committed_obj.get("spc_batch_harness", {}).get("summary", {})
        lip_tbl = committed_obj.get("tag_enclosure_lip_trade_table", {})
        if (
            not isinstance(committed_obj, dict)
            or committed_obj.get("r3_printed") is not False
            or committed_obj.get("r5_released") is not False
            or committed_obj.get("physical_flight_ready") is not False
            or committed_obj.get("cad_file_modified") is not False
            or spc_sum.get("adversarial_fail_closed_rejection_rate_pct") != "100"
            or spc_sum.get("adversarial_samples_accepted") != 0
            or spc_sum.get("all_samples_preserve_r3_false_r5_false_flight_false") is not True
            or lip_tbl.get("auto_applied") is not False
            or lip_tbl.get("cad_file_modified") is not False
        ):
            raise contract.ContractError(
                f"{args.file} violates R0/unprinted/fail-closed SPC or lip-trade guardrails"
            )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"r3_spc_batch_harness check: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.file} ({len(expected_bytes)} bytes, "
        f"sha256={contract.sha256_bytes(expected_bytes)}, "
        f"batches={spc_sum['total_batches']}, "
        f"samples={spc_sum['total_samples_evaluated']}, "
        f"adversarial_rejection=100%)"
    )
    return 0


def _add_common_input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scenario", type=Path, default=DEFAULT_SCENARIO_PATH)
    parser.add_argument("--cad-dir", type=Path, default=DEFAULT_CAD_DIR)
    parser.add_argument("--readiness", type=Path, default=DEFAULT_READINESS_PATH)
    parser.add_argument("--printer-profile", type=Path, default=DEFAULT_PRINTER_PROFILE_PATH)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Emit and verify follow-me-drone-agent's synthetic settlement-007 "
            "R3 SPC batch dry-run harness and tag_enclosure lip-thickness trade table."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_emit = sub.add_parser(
        "emit",
        help="Emit canonical follow-me-drone-r3-spc-batch-and-lip-trade/1 JSON.",
    )
    _add_common_input_args(p_emit)
    p_emit.add_argument("--out", type=Path, default=None)
    p_emit.add_argument("--json", action="store_true")
    p_emit.set_defaults(func=_cmd_emit)

    p_check = sub.add_parser(
        "check",
        help="Verify committed settlement-007 R3 SPC batch & lip trade JSON.",
    )
    _add_common_input_args(p_check)
    p_check.add_argument("--file", type=Path, default=DEFAULT_OUT_PATH)
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

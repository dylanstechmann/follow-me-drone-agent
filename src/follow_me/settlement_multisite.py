"""Multi-site settlement-002 contribution and printable-parts fabrication handoff CLI.

AI-assisted personal hobby and learning module. All quantities, multi-sortie
site scaling assumptions, filament/print-hour estimates, and cross-zone service
links are synthetic and illustrative: all four OpenSCAD parts in ``cad/`` remain
``status: "unprinted"``, no hardware has been built, no flight has occurred, and
no flight safety, regulatory approval, or hardware readiness is claimed.
``BG-001..015`` remain UNRESOLVED and ``sustainability`` remains ``not_assessed``.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement_multisite parts-handoff --out examples/settlement-002/parts-fab-handoff.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_multisite emit --out examples/settlement-002/contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement_multisite check
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path
import sys
from typing import Any

from follow_me import bom, parts as parts_mod, settlement as v1
from follow_me.settlement import (
    DEFAULT_CATALOG_PATH,
    DEFAULT_PREFLIGHT_MIN_PER_SORTIE,
    DEFAULT_REPLAY_PATH,
    REPO_NAME,
    ROOT,
    SettlementError,
    ZONE_ID,
    canonical_json_bytes,
    load_strict_json,
    sha256_bytes,
)

SCENARIO_V2_SCHEMA = "settlement-scenario/2"
CONTRIBUTION_V2_SCHEMA = "settlement-contribution/2"
PARTS_FAB_HANDOFF_SCHEMA = "follow-me-drone-agent/parts-fab-handoff/1"

EXPECTED_SCENARIO_ID = "settlement-002"
EXPECTED_SCENARIO_BYTES = 9129
EXPECTED_SCENARIO_SHA256 = (
    "6ea84242c01b3dfdb44ce62723e6de99651c0ccab531f7f120cfd0ea1b35e9ea"
)

DEFAULT_SCENARIO_V2_PATH = ROOT / "examples" / "settlement-002" / "scenario.json"
DEFAULT_CONTRIBUTION_V2_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"
DEFAULT_PARTS_HANDOFF_PATH = (
    ROOT / "examples" / "settlement-002" / "parts-fab-handoff.json"
)
DEFAULT_CAD_DIR = ROOT / "cad"

DEFAULT_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_multisite emit "
    "--out examples/settlement-002/contribution.json"
)
DEFAULT_PARTS_HANDOFF_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement_multisite parts-handoff "
    "--out examples/settlement-002/parts-fab-handoff.json"
)

VALID_SITE_TIERS = frozenset({"priority_integrated", "comparative_exploration"})
VALID_APPLICABILITIES = frozenset({"applicable", "limited_envelope", "not_applicable"})

REQUIRED_SCENARIO_V2_KEYS = frozenset(
    {
        "schema",
        "scenario_id",
        "synthetic",
        "disclaimer",
        "horizon_days",
        "population",
        "resources",
        "sites",
        "deferred_sites",
        "zones",
        "services",
    }
)
REQUIRED_SITE_META_KEYS = frozenset(
    {
        "site_id",
        "title",
        "tier",
        "gravity_g",
        "atmosphere_mode",
        "resupply_mode",
        "source_fixture",
    }
)
REQUIRED_CONTRIBUTION_V2_KEYS = frozenset(
    {
        "schema",
        "scenario_id",
        "scenario_sha256",
        "repo",
        "zone_id",
        "synthetic",
        "site_profiles",
        "services",
        "dependencies",
        "gates",
        "generated_by",
    }
)
REQUIRED_SITE_PROFILE_KEYS = frozenset(
    {"site_id", "applicability", "applicability_note", "resources"}
)

EXPECTED_CAD_PART_IDS: tuple[str, ...] = (
    "flex_test_bars",
    "fit_gauge",
    "thrust_stand",
    "tag_enclosure",
)
# Print order recommended in docs/3d-printing.md: gauge -> test bars -> bench/tag parts.
CAD_PRINT_ORDER: dict[str, int] = {
    "fit_gauge": 1,
    "flex_test_bars": 2,
    "thrust_stand": 3,
    "tag_enclosure": 4,
}
# Solid volumes at default OpenSCAD parameters reported in docs/3d-printing.md (cm^3).
DOCS_3D_PRINTING_SOLID_VOLUME_CM3: dict[str, Decimal] = {
    "flex_test_bars": Decimal("9.6"),
    "fit_gauge": Decimal("5.1"),
    "thrust_stand": Decimal("44.4"),
    "tag_enclosure": Decimal("11.6"),
}
# Additional unprinted airframe/mount items in bom/catalog.json (category == "printing")
# that do not yet have OpenSCAD files in cad/.
BOM_AIRFRAME_PRINTED_IDS: tuple[str, ...] = (
    "frame_printed_petg",
    "guard_printed_set",
    "cam_mount_printed",
)

# Explicit unmeasured FDM printing & workshop handling placeholders (declared assumptions).
DEFAULT_FDM_PRINT_RATE_G_PER_HOUR = Decimal("15.0")
DEFAULT_SETUP_HOURS_PER_JOB = Decimal("0.25")
DEFAULT_UNCATALOGED_WASTE_HIGH = Decimal("1.2")
DEFAULT_FILAMENT_DENSITY_G_CM3 = Decimal(str(parts_mod.DENSITY["PETG"]))

# Illustrative synthetic multi-sortie comparative scenario defaults (NOT an owner fleet plan).
EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY = 12
SKY_ISLAND_FLEET_SORTIES_PER_DAY = 6

_FILAMENT_MATERIAL_KEYS = frozenset({"pla_per_kg", "petg_per_kg"})


def load_scenario_v2(
    path: Path = DEFAULT_SCENARIO_V2_PATH,
    *,
    require_pinned: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load and validate a vendored ``settlement-scenario/2`` JSON file."""
    obj, raw = load_strict_json(path)
    if not isinstance(obj, dict):
        raise SettlementError(f"{path}: scenario root must be a JSON object")

    missing = sorted(REQUIRED_SCENARIO_V2_KEYS - set(obj.keys()))
    extra = sorted(set(obj.keys()) - REQUIRED_SCENARIO_V2_KEYS)
    if missing:
        raise SettlementError(f"{path}: scenario missing required keys: {', '.join(missing)}")
    if extra:
        raise SettlementError(f"{path}: scenario unexpected keys: {', '.join(extra)}")
    if obj.get("schema") != SCENARIO_V2_SCHEMA:
        raise SettlementError(
            f"{path}: scenario.schema must be {SCENARIO_V2_SCHEMA!r}, got {obj.get('schema')!r}"
        )
    if obj.get("synthetic") is not True:
        raise SettlementError(f"{path}: scenario.synthetic must be true")
    horizon = obj.get("horizon_days")
    if not isinstance(horizon, int) or isinstance(horizon, bool) or horizon <= 0:
        raise SettlementError(f"{path}: scenario.horizon_days must be a positive integer")
    sites = obj.get("sites")
    if not isinstance(sites, list) or not sites:
        raise SettlementError(f"{path}: scenario.sites must be a non-empty list")
    for idx, site in enumerate(sites):
        if not isinstance(site, dict) or set(site.keys()) != REQUIRED_SITE_META_KEYS:
            raise SettlementError(
                f"{path}: scenario.sites[{idx}] must have exact keys "
                f"{sorted(REQUIRED_SITE_META_KEYS)}"
            )
        if site.get("tier") not in VALID_SITE_TIERS:
            raise SettlementError(
                f"{path}: scenario.sites[{idx}].tier must be one of {sorted(VALID_SITE_TIERS)}"
            )

    sha = sha256_bytes(raw)
    if require_pinned:
        if obj.get("scenario_id") != EXPECTED_SCENARIO_ID:
            raise SettlementError(
                f"{path}: scenario_id mismatch: expected {EXPECTED_SCENARIO_ID!r}, "
                f"got {obj.get('scenario_id')!r}"
            )
        if len(raw) != EXPECTED_SCENARIO_BYTES:
            raise SettlementError(
                f"{path}: scenario byte-length mismatch: expected {EXPECTED_SCENARIO_BYTES}, "
                f"got {len(raw)}"
            )
        if sha != EXPECTED_SCENARIO_SHA256:
            raise SettlementError(
                f"{path}: scenario SHA-256 mismatch: expected {EXPECTED_SCENARIO_SHA256}, "
                f"got {sha}"
            )
    return obj, sha


def _extract_catalog_filament_mass(
    item: bom.Item,
) -> tuple[Decimal, Decimal, dict[str, float]]:
    """Extract ``(nominal_mass_kg, waste_high, filament_inputs_kg)`` from a made BOM item."""
    if not item.make or not isinstance(item.make.get("inputs"), dict):
        raise SettlementError(f"catalog item {item.id!r} has no make.inputs")
    filament_inputs: dict[str, float] = {}
    nominal_kg = Decimal(0)
    for mat_key, qty in sorted(item.make["inputs"].items()):
        if mat_key in _FILAMENT_MATERIAL_KEYS:
            qty_dec = v1._to_decimal(qty) * Decimal(item.qty)
            nominal_kg += qty_dec
            filament_inputs[mat_key] = v1._round_dec(qty_dec, 6)
    if nominal_kg <= 0:
        raise SettlementError(
            f"catalog item {item.id!r} has no positive PLA/PETG filament inputs"
        )
    waste_high = v1._to_decimal(item.make.get("waste_high", 1.0))
    return nominal_kg, waste_high, filament_inputs


def _estimate_uncataloged_cad_volume_cm3(part: parts_mod.Part) -> tuple[Decimal, str]:
    """Return conservative solid volume (cm^3) and derivation note for an uncataloged CAD part."""
    param_map = {p.name: p.default for p in part.params}
    if part.id == "flex_test_bars":
        required = ("length", "width", "thickness", "count")
        if all(k in param_map for k in required):
            vol_mm3 = (
                v1._to_decimal(param_map["length"])
                * v1._to_decimal(param_map["width"])
                * v1._to_decimal(param_map["thickness"])
                * v1._to_decimal(param_map["count"])
            )
            return (
                vol_mm3 / Decimal(1000),
                "computed_from_openscad_defaults_solid_envelope",
            )
    if part.id in DOCS_3D_PRINTING_SOLID_VOLUME_CM3:
        return (
            DOCS_3D_PRINTING_SOLID_VOLUME_CM3[part.id],
            "docs_3d_printing_default_stl_solid_volume_upper_bound",
        )
    raise SettlementError(
        f"cannot estimate filament mass for uncataloged CAD part {part.id!r}"
    )


def _estimate_bay_hours(
    nominal_mass_kg: Decimal,
    *,
    print_rate_g_per_hour: Decimal = DEFAULT_FDM_PRINT_RATE_G_PER_HOUR,
    setup_hours_per_job: Decimal = DEFAULT_SETUP_HOURS_PER_JOB,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(print_hours, setup_hours, total_bay_hours)`` for one unprinted part job."""
    if print_rate_g_per_hour <= 0:
        raise SettlementError("print_rate_g_per_hour must be positive")
    if setup_hours_per_job < 0:
        raise SettlementError("setup_hours_per_job must be non-negative")
    mass_g = nominal_mass_kg * Decimal(1000)
    print_hours = mass_g / print_rate_g_per_hour
    total_hours = print_hours + setup_hours_per_job
    return print_hours, setup_hours_per_job, total_hours


def build_parts_fab_handoff(
    *,
    scenario_path: Path = DEFAULT_SCENARIO_V2_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    print_rate_g_per_hour: Decimal = DEFAULT_FDM_PRINT_RATE_G_PER_HOUR,
    setup_hours_per_job: Decimal = DEFAULT_SETUP_HOURS_PER_JOB,
    require_pinned_scenario: bool = True,
) -> dict[str, Any]:
    """Build deterministic fabrication-bay handoff manifest from ``cad/parts.json`` and ``bom/catalog.json``."""
    scenario, scenario_sha = load_scenario_v2(
        scenario_path, require_pinned=require_pinned_scenario
    )
    horizon_days = int(scenario["horizon_days"])
    catalog = bom.load_catalog(catalog_path)
    loaded_parts = parts_mod.load_parts(cad_dir, catalog)

    loaded_ids = {p.id for p in loaded_parts}
    missing_cad = [pid for pid in EXPECTED_CAD_PART_IDS if pid not in loaded_ids]
    if missing_cad:
        raise SettlementError(
            f"{cad_dir / 'parts.json'} missing expected CAD parts: {', '.join(missing_cad)}"
        )

    cad_entries: list[dict[str, Any]] = []
    cad_nominal_kg = Decimal(0)
    cad_with_waste_kg = Decimal(0)
    cad_print_hours = Decimal(0)
    cad_setup_hours = Decimal(0)
    cad_total_bay_hours = Decimal(0)

    for part in loaded_parts:
        if part.catalog_item is not None:
            cat_item = catalog[part.catalog_item]
            nominal_kg, waste_high, filament_inputs = _extract_catalog_filament_mass(
                cat_item
            )
            mass_source = f"bom/catalog.json:{part.catalog_item}"
            solid_vol_cm3 = DOCS_3D_PRINTING_SOLID_VOLUME_CM3.get(part.id)
        else:
            solid_vol_cm3, vol_note = _estimate_uncataloged_cad_volume_cm3(part)
            nominal_kg = (
                solid_vol_cm3 * DEFAULT_FILAMENT_DENSITY_G_CM3
            ) / Decimal(1000)
            waste_high = DEFAULT_UNCATALOGED_WASTE_HIGH
            filament_inputs = {
                "petg_per_kg_upper_bound_assumption": v1._round_dec(nominal_kg, 6)
            }
            mass_source = (
                f"{vol_note} * {DEFAULT_FILAMENT_DENSITY_G_CM3} g/cm3 "
                "(follow_me.parts.DENSITY['PETG'])"
            )

        with_waste_kg = nominal_kg * waste_high
        p_hours, s_hours, t_hours = _estimate_bay_hours(
            nominal_kg,
            print_rate_g_per_hour=print_rate_g_per_hour,
            setup_hours_per_job=setup_hours_per_job,
        )

        cad_nominal_kg += nominal_kg
        cad_with_waste_kg += with_waste_kg
        cad_print_hours += p_hours
        cad_setup_hours += s_hours
        cad_total_bay_hours += t_hours

        cad_entries.append(
            {
                "id": part.id,
                "file": f"cad/{part.file}",
                "title": part.title,
                "status": part.status,
                "measured": part.measured is not None,
                "gate": part.gate,
                "print_order": CAD_PRINT_ORDER.get(part.id, 99),
                "material": part.material,
                "layer_mm": part.layer_mm,
                "walls": part.walls,
                "infill": part.infill,
                "supports": part.supports,
                "catalog_item": part.catalog_item,
                "customizer_parameter_count": len(part.params),
                "docs_solid_volume_cm3": (
                    v1._round_dec(solid_vol_cm3, 3) if solid_vol_cm3 is not None else None
                ),
                "filament_inputs_kg": filament_inputs,
                "mass_source": mass_source,
                "nominal_mass_kg": v1._round_dec(nominal_kg, 6),
                "waste_high_factor": v1._round_dec(waste_high, 3),
                "with_waste_mass_kg": v1._round_dec(with_waste_kg, 6),
                "estimated_print_hours": v1._round_dec(p_hours, 6),
                "estimated_setup_hours": v1._round_dec(s_hours, 6),
                "estimated_total_bay_hours": v1._round_dec(t_hours, 6),
            }
        )

    bom_entries: list[dict[str, Any]] = []
    bom_nominal_kg = Decimal(0)
    bom_with_waste_kg = Decimal(0)
    bom_print_hours = Decimal(0)
    bom_setup_hours = Decimal(0)
    bom_total_bay_hours = Decimal(0)

    for item_id in BOM_AIRFRAME_PRINTED_IDS:
        if item_id not in catalog:
            raise SettlementError(
                f"{catalog_path}: missing expected printed airframe item {item_id!r}"
            )
        item = catalog[item_id]
        nominal_kg, waste_high, filament_inputs = _extract_catalog_filament_mass(item)
        with_waste_kg = nominal_kg * waste_high
        p_hours, s_hours, t_hours = _estimate_bay_hours(
            nominal_kg,
            print_rate_g_per_hour=print_rate_g_per_hour,
            setup_hours_per_job=setup_hours_per_job,
        )

        bom_nominal_kg += nominal_kg
        bom_with_waste_kg += with_waste_kg
        bom_print_hours += p_hours
        bom_setup_hours += s_hours
        bom_total_bay_hours += t_hours

        bom_entries.append(
            {
                "id": item.id,
                "name": item.name,
                "category": item.category,
                "status": "unprinted",
                "cad_modeled": False,
                "measured": False,
                "catalog_status": item.status,
                "filament_inputs_kg": filament_inputs,
                "nominal_mass_kg": v1._round_dec(nominal_kg, 6),
                "waste_high_factor": v1._round_dec(waste_high, 3),
                "with_waste_mass_kg": v1._round_dec(with_waste_kg, 6),
                "estimated_print_hours": v1._round_dec(p_hours, 6),
                "estimated_setup_hours": v1._round_dec(s_hours, 6),
                "estimated_total_bay_hours": v1._round_dec(t_hours, 6),
                "source_ref": f"bom/catalog.json:{item.id}",
            }
        )

    combined_nominal_kg = cad_nominal_kg + bom_nominal_kg
    combined_with_waste_kg = cad_with_waste_kg + bom_with_waste_kg
    combined_print_hours = cad_print_hours + bom_print_hours
    combined_setup_hours = cad_setup_hours + bom_setup_hours
    combined_bay_hours = cad_total_bay_hours + bom_total_bay_hours

    horizon_dec = Decimal(horizon_days)
    amortized_nominal_kg_day = combined_nominal_kg / horizon_dec
    amortized_with_waste_kg_day = combined_with_waste_kg / horizon_dec
    amortized_bay_hours_day = combined_bay_hours / horizon_dec
    amortized_setup_hours_day = combined_setup_hours / horizon_dec

    unprinted_cad_count = sum(1 for p in loaded_parts if p.status == "unprinted")
    printed_cad_count = len(loaded_parts) - unprinted_cad_count

    return {
        "schema": PARTS_FAB_HANDOFF_SCHEMA,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "repo": REPO_NAME,
        "zone_id": ZONE_ID,
        "horizon_days": horizon_days,
        "synthetic": True,
        "all_cad_parts_unprinted": unprinted_cad_count == len(loaded_parts),
        "measured_hardware_mass_or_time": False,
        "controls_robot_or_flight": False,
        "resolves_human_gate": False,
        "physical_operation_authorized": False,
        "sustainability": "not_assessed",
        "target_service": {
            "provider_repo": "open-construction-equipment",
            "provider_zone": "fabrication-yard",
            "service_id": "fabrication_bay_time",
            "status": "declared_assumption",
        },
        "sources": [
            "cad/parts.json",
            "cad/flex_test_bars.scad",
            "cad/fit_gauge.scad",
            "cad/thrust_stand.scad",
            "cad/tag_enclosure.scad",
            "bom/catalog.json",
            "docs/3d-printing.md",
        ],
        "assumptions": {
            "fdm_print_rate_g_per_hour": v1._round_dec(print_rate_g_per_hour, 3),
            "setup_and_inspection_hours_per_job": v1._round_dec(setup_hours_per_job, 3),
            "uncataloged_part_density_g_per_cm3": v1._round_dec(
                DEFAULT_FILAMENT_DENSITY_G_CM3, 3
            ),
            "uncataloged_part_waste_high_factor": v1._round_dec(
                DEFAULT_UNCATALOGED_WASTE_HIGH, 3
            ),
            "kits_per_30_day_horizon": 1,
            "basis": (
                "Illustrative single-kit 30-day qualification + printed airframe spare request "
                "(4 unprinted OpenSCAD parts from cad/parts.json plus 3 unprinted category=printing "
                "airframe items from bom/catalog.json). Catalog waste_high (1.2x) accounts for "
                "purge/test/rework; FDM throughput (15 g/h) and setup/inspection (0.25 h/job) are "
                "unmeasured placeholders until parts are sliced and printed."
            ),
        },
        "cad_parts": cad_entries,
        "bom_airframe_printed_parts": bom_entries,
        "totals": {
            "cad_part_count": len(cad_entries),
            "cad_unprinted_count": unprinted_cad_count,
            "cad_printed_count": printed_cad_count,
            "bom_airframe_part_count": len(bom_entries),
            "total_job_count": len(cad_entries) + len(bom_entries),
            "cad_nominal_mass_kg": v1._round_dec(cad_nominal_kg, 6),
            "cad_with_waste_mass_kg": v1._round_dec(cad_with_waste_kg, 6),
            "cad_bay_hours_30d": v1._round_dec(cad_total_bay_hours, 6),
            "bom_airframe_nominal_mass_kg": v1._round_dec(bom_nominal_kg, 6),
            "bom_airframe_with_waste_mass_kg": v1._round_dec(bom_with_waste_kg, 6),
            "bom_airframe_bay_hours_30d": v1._round_dec(bom_total_bay_hours, 6),
            "combined_nominal_mass_kg": v1._round_dec(combined_nominal_kg, 6),
            "combined_with_waste_mass_kg": v1._round_dec(combined_with_waste_kg, 6),
            "amortized_consumables_kg_per_day_nominal": v1._round_dec(
                amortized_nominal_kg_day, 6
            ),
            "amortized_consumables_kg_per_day_with_waste": v1._round_dec(
                amortized_with_waste_kg_day, 6
            ),
            "total_print_hours_30d": v1._round_dec(combined_print_hours, 6),
            "total_setup_hours_30d": v1._round_dec(combined_setup_hours, 6),
            "total_fabrication_bay_hours_30d": v1._round_dec(combined_bay_hours, 6),
            "amortized_fabrication_bay_hours_per_day": v1._round_dec(
                amortized_bay_hours_day, 6
            ),
            "amortized_setup_hours_per_day": v1._round_dec(
                amortized_setup_hours_day, 6
            ),
        },
        "gates": [
            "All four OpenSCAD parts in cad/parts.json remain status: unprinted and untested; no slicer run or hardware weighing has occurred.",
            "BG-001..015 remain UNRESOLVED (human authority required) and sustainability remains not_assessed.",
            "Print order and destructive/fit qualification gates in docs/3d-printing.md (fit_gauge -> flex_test_bars -> thrust_stand -> tag_enclosure) remain open.",
            "Owner review of fabrication handoff quantities and workshop-hour placeholders pending (no owner review recorded).",
        ],
        "generated_by": DEFAULT_PARTS_HANDOFF_GENERATED_BY,
    }


def _validate_resource_list(
    resources: Any,
    canonical_resources: list[str],
    prefix: str,
) -> list[str]:
    errors: list[str] = []
    canonical_set = set(canonical_resources)
    seen_resources: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    if not isinstance(resources, list):
        return [f"{prefix} must be a list"]

    for idx, entry in enumerate(resources):
        ep = f"{prefix}[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{ep} must be an object")
            continue
        ekeys = set(entry.keys())
        emissing = sorted(v1.REQUIRED_RESOURCE_KEYS - ekeys)
        eextra = sorted(ekeys - v1.REQUIRED_RESOURCE_KEYS)
        if emissing:
            errors.append(f"{ep} missing keys: {', '.join(emissing)}")
        if eextra:
            errors.append(f"{ep} unexpected keys: {', '.join(eextra)}")

        res = entry.get("resource")
        if res not in canonical_set:
            errors.append(f"{ep}.resource {res!r} is not in scenario.resources")
        else:
            seen_resources.add(res)

        direction = entry.get("direction")
        if direction not in v1.VALID_DIRECTIONS:
            errors.append(f"{ep}.direction must be 'demand' or 'supply'")
        elif res in canonical_set:
            pair = (res, direction)
            if pair in seen_pairs:
                errors.append(f"{ep} duplicates resource+direction {pair}")
            seen_pairs.add(pair)

        status = entry.get("status")
        value = entry.get("value")
        if status not in v1.VALID_RESOURCE_STATUSES:
            errors.append(
                f"{ep}.status must be one of {sorted(v1.VALID_RESOURCE_STATUSES)}"
            )
        elif status == "not_assessed":
            if value is not None:
                errors.append(f"{ep}.value must be null when status is 'not_assessed'")
        else:
            if value is None:
                errors.append(f"{ep}.value must be a number when status is {status!r}")
            elif not v1._is_valid_number(value):
                errors.append(
                    f"{ep}.value must be a finite non-negative number, got {value!r}"
                )

        if not v1._is_non_empty_str(entry.get("basis")):
            errors.append(f"{ep}.basis must be a non-empty string")
        if not v1._is_non_empty_str(entry.get("source_ref")):
            errors.append(f"{ep}.source_ref must be a non-empty string")

    missing = [r for r in canonical_resources if r not in seen_resources]
    if missing:
        errors.append(
            f"{prefix} must cover all {len(canonical_resources)} canonical resources; "
            f"missing: {', '.join(missing)}"
        )
    return errors


def validate_contribution_v2(
    obj: Any,
    scenario: dict[str, Any],
    expected_scenario_sha256: str,
) -> list[str]:
    """Validate a ``settlement-contribution/2`` object against a loaded v2 scenario."""
    errors: list[str] = []
    if not isinstance(obj, dict):
        return ["contribution root must be a JSON object"]

    keys = set(obj.keys())
    missing = sorted(REQUIRED_CONTRIBUTION_V2_KEYS - keys)
    extra = sorted(keys - REQUIRED_CONTRIBUTION_V2_KEYS)
    if missing:
        errors.append(f"missing required top-level keys: {', '.join(missing)}")
    if extra:
        errors.append(f"unexpected top-level keys: {', '.join(extra)}")

    if obj.get("schema") != CONTRIBUTION_V2_SCHEMA:
        errors.append(
            f"schema must be {CONTRIBUTION_V2_SCHEMA!r}, got {obj.get('schema')!r}"
        )
    if obj.get("scenario_id") != scenario["scenario_id"]:
        errors.append(
            f"scenario_id must be {scenario['scenario_id']!r}, got {obj.get('scenario_id')!r}"
        )
    sha = obj.get("scenario_sha256")
    if not isinstance(sha, str) or not v1.SHA256_RE.match(sha):
        errors.append("scenario_sha256 must be a 64-character lowercase hex string")
    elif sha != expected_scenario_sha256:
        errors.append(
            f"scenario_sha256 mismatch: expected {expected_scenario_sha256}, got {sha}"
        )
    if obj.get("synthetic") is not True:
        errors.append("synthetic must be boolean true")

    zone_map = {z["zone_id"]: set(z["repos"]) for z in scenario["zones"]}
    zone_id = obj.get("zone_id")
    repo = obj.get("repo")
    if not v1._is_non_empty_str(zone_id) or zone_id not in zone_map:
        errors.append(f"zone_id {zone_id!r} is not declared in scenario.zones")
    if not v1._is_non_empty_str(repo):
        errors.append("repo must be a non-empty string")
    elif zone_id in zone_map and repo not in zone_map[zone_id]:
        errors.append(
            f"repo {repo!r} is not listed under zone {zone_id!r} "
            f"(expected one of {sorted(zone_map[zone_id])})"
        )
    if not v1._is_non_empty_str(obj.get("generated_by")):
        errors.append("generated_by must be a non-empty string")

    expected_site_ids = [s["site_id"] for s in scenario["sites"]]
    expected_site_set = set(expected_site_ids)
    canonical_resources = list(scenario["resources"])
    site_profiles = obj.get("site_profiles")
    seen_sites: set[str] = set()
    observed_order: list[str] = []
    if not isinstance(site_profiles, list):
        errors.append("site_profiles must be a list")
    else:
        for idx, sp in enumerate(site_profiles):
            sp_prefix = f"site_profiles[{idx}]"
            if not isinstance(sp, dict):
                errors.append(f"{sp_prefix} must be an object")
                continue
            sp_keys = set(sp.keys())
            smissing = sorted(REQUIRED_SITE_PROFILE_KEYS - sp_keys)
            sextra = sorted(sp_keys - REQUIRED_SITE_PROFILE_KEYS)
            if smissing:
                errors.append(f"{sp_prefix} missing keys: {', '.join(smissing)}")
            if sextra:
                errors.append(f"{sp_prefix} unexpected keys: {', '.join(sextra)}")

            sid = sp.get("site_id")
            if sid not in expected_site_set:
                errors.append(
                    f"{sp_prefix}.site_id {sid!r} is not declared in scenario.sites"
                )
            elif sid in seen_sites:
                errors.append(f"{sp_prefix} duplicates site_id {sid!r}")
            else:
                seen_sites.add(sid)
                observed_order.append(sid)

            if sp.get("applicability") not in VALID_APPLICABILITIES:
                errors.append(
                    f"{sp_prefix}.applicability must be one of {sorted(VALID_APPLICABILITIES)}"
                )
            if not v1._is_non_empty_str(sp.get("applicability_note")):
                errors.append(f"{sp_prefix}.applicability_note must be a non-empty string")

            errors.extend(
                _validate_resource_list(
                    sp.get("resources"),
                    canonical_resources,
                    f"{sp_prefix}.resources",
                )
            )

        missing_sites = [s for s in expected_site_ids if s not in seen_sites]
        if missing_sites:
            errors.append(
                f"site_profiles must cover all {len(expected_site_ids)} scenario sites; "
                f"missing: {', '.join(missing_sites)}"
            )
        if observed_order != sorted(observed_order):
            errors.append("site_profiles must be sorted alphabetically by site_id")

    canonical_service_ids = {s["service_id"] for s in scenario["services"]}
    services = obj.get("services")
    seen_svc: set[tuple[str, str, str | None]] = set()
    if not isinstance(services, list):
        errors.append("services must be a list")
    else:
        for idx, entry in enumerate(services):
            prefix = f"services[{idx}]"
            if not isinstance(entry, dict):
                errors.append(f"{prefix} must be an object")
                continue
            ekeys = set(entry.keys())
            if ekeys != v1.REQUIRED_SERVICE_KEYS:
                errors.append(
                    f"{prefix} must have exact keys {sorted(v1.REQUIRED_SERVICE_KEYS)}"
                )
                continue
            sid = entry["service_id"]
            direction = entry["direction"]
            czone = entry["counterpart_zone"]
            status = entry["status"]
            if not isinstance(sid, str) or (
                sid not in canonical_service_ids and not v1.EXTENSION_SERVICE_RE.match(sid)
            ):
                errors.append(f"{prefix}.service_id {sid!r} invalid")
            if direction not in v1.VALID_SERVICE_DIRECTIONS:
                errors.append(f"{prefix}.direction {direction!r} invalid")
            if czone is not None and czone not in zone_map:
                errors.append(f"{prefix}.counterpart_zone {czone!r} invalid")
            if status not in v1.VALID_SERVICE_STATUSES:
                errors.append(f"{prefix}.status {status!r} invalid")
            if not v1._is_non_empty_str(entry["description"]):
                errors.append(f"{prefix}.description must be non-empty")
            key = (str(sid), str(direction), czone if isinstance(czone, str) else None)
            if key in seen_svc:
                errors.append(f"{prefix} duplicates service entry {key}")
            seen_svc.add(key)

    dependencies = obj.get("dependencies")
    seen_deps: set[tuple[str, str]] = set()
    if not isinstance(dependencies, list):
        errors.append("dependencies must be a list")
    else:
        for idx, entry in enumerate(dependencies):
            prefix = f"dependencies[{idx}]"
            if not isinstance(entry, dict) or set(entry.keys()) != v1.REQUIRED_DEPENDENCY_KEYS:
                errors.append(
                    f"{prefix} must have exact keys {sorted(v1.REQUIRED_DEPENDENCY_KEYS)}"
                )
                continue
            on_repo = entry["on_repo"]
            reason = entry["reason"]
            if not v1._is_non_empty_str(on_repo) or not v1._is_non_empty_str(reason):
                errors.append(f"{prefix} on_repo and reason must be non-empty strings")
            elif (on_repo, reason) in seen_deps:
                errors.append(f"{prefix} duplicates dependency")
            else:
                seen_deps.add((on_repo, reason))

    gates = obj.get("gates")
    if not isinstance(gates, list) or not all(v1._is_non_empty_str(g) for g in gates):
        errors.append("gates must be a list of non-empty strings")
    elif len(set(gates)) != len(gates):
        errors.append("gates must not contain duplicates")

    return errors


def _unmodeled_five_resources() -> dict[str, dict[str, Any]]:
    """Return canonical non-imputed entries for the 5 resources this repo never models."""
    return {
        "water_l_per_day": {
            "resource": "water_l_per_day",
            "direction": "demand",
            "value": None,
            "status": "not_assessed",
            "basis": (
                "follow-me-drone-agent models electric quadcopter software, CAD prints, "
                "and BOM parts only; operational water consumption is not modeled or imputed."
            ),
            "source_ref": "docs/project-context.md",
        },
        "floor_area_m2": {
            "resource": "floor_area_m2",
            "direction": "demand",
            "value": None,
            "status": "not_assessed",
            "basis": (
                "Repository models bench components and synthetic local-offset tracks without "
                "a landing-pad, hangar, or charging-bay floor-area sizing fixture; not imputed."
            ),
            "source_ref": "docs/project-context.md",
        },
        "robot_hours_per_day": {
            "resource": "robot_hours_per_day",
            "direction": "demand",
            "value": None,
            "status": "not_assessed",
            "basis": (
                "examples/farm-screenhouse-yard-survey.gpx notes shared-yard replay awareness "
                "with humanoid-robotics, but follow-me-drone-agent does not allocate robot "
                "labor hours; not imputed."
            ),
            "source_ref": "examples/farm-screenhouse-yard-survey.gpx",
        },
        "oxygen_kg_per_day": {
            "resource": "oxygen_kg_per_day",
            "direction": "demand",
            "value": None,
            "status": "not_assessed",
            "basis": (
                "Electric quadcopter model uses LiPo packs (battery_4s1500) and does not model "
                "oxygen consumption or crew metabolic O2; not imputed."
            ),
            "source_ref": "bom/catalog.json",
        },
        "food_kcal_per_day": {
            "resource": "food_kcal_per_day",
            "direction": "demand",
            "value": None,
            "status": "not_assessed",
            "basis": (
                "follow-me-drone-agent does not model crew food calories or agricultural yield; "
                "not imputed."
            ),
            "source_ref": "docs/project-context.md",
        },
    }


def _ordered_site_resources(
    canonical_resources: list[str],
    entries_by_resource: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    return [entries_by_resource[res] for res in canonical_resources]


def _make_consumables_entry(
    parts_handoff: dict[str, Any],
    *,
    site_context: str,
) -> dict[str, Any]:
    ptot = parts_handoff["totals"]
    horizon_days = parts_handoff["horizon_days"]
    return {
        "resource": "consumables_kg_per_day",
        "direction": "demand",
        "value": ptot["amortized_consumables_kg_per_day_with_waste"],
        "status": "declared_assumption",
        "basis": (
            f"30-day amortized filament demand for {site_context} from "
            "examples/settlement-002/parts-fab-handoff.json: "
            f"{ptot['cad_nominal_mass_kg']:g} kg across all {ptot['cad_part_count']} unprinted "
            f"OpenSCAD cad/ parts + {ptot['bom_airframe_nominal_mass_kg']:g} kg across "
            f"{ptot['bom_airframe_part_count']} unprinted bom/catalog.json airframe items = "
            f"{ptot['combined_nominal_mass_kg']:g} kg nominal "
            f"({ptot['combined_with_waste_mass_kg']:g} kg with 1.2x catalog waste_high) / "
            f"{horizon_days} days = {ptot['amortized_consumables_kg_per_day_with_waste']:.6f} "
            "kg/day; unprinted and unmeasured placeholder."
        ),
        "source_ref": "examples/settlement-002/parts-fab-handoff.json; cad/parts.json; bom/catalog.json",
    }


def _fleet_site_profile(
    *,
    site_id: str,
    applicability: str,
    applicability_note: str,
    sorties_per_day: int,
    battery: v1.BatteryChargeModel,
    baseline_telemetry: dict[str, Any],
    parts_handoff: dict[str, Any],
    canonical_resources: list[str],
    preflight_min_per_sortie: Decimal,
    flight_context: str,
    consumables_context: str,
) -> dict[str, Any]:
    if isinstance(sorties_per_day, bool) or not isinstance(sorties_per_day, int) or sorties_per_day < 1:
        raise SettlementError(f"{site_id}: sorties_per_day must be a positive integer")

    pack_min = battery.reference_flight_min_per_pack
    daily_flight_min = Decimal(sorties_per_day) * pack_min
    daily_duration_s = daily_flight_min * Decimal(60)
    _, _, daily_charge_wh = battery.estimate_for_duration_s(daily_duration_s)
    daily_charge_kwh = daily_charge_wh / Decimal(1000)

    preflight_min = Decimal(sorties_per_day) * preflight_min_per_sortie
    daily_crew_hours = (preflight_min + daily_flight_min) / Decimal(60)

    base_totals = baseline_telemetry["totals"]
    bmodel = battery.to_dict()
    gpx_and_replay_refs = (
        "examples/farm-screenhouse-yard-survey.gpx; "
        "examples/bunker-corridor-survey.gpx; "
        "examples/bunker-corridor-gap-survey.gpx; "
        "examples/replay.example.json"
    )

    entries = _unmodeled_five_resources()
    entries["drone_flight_minutes_per_day"] = {
        "resource": "drone_flight_minutes_per_day",
        "direction": "supply",
        "value": v1._round_dec(daily_flight_min, 6),
        "status": "declared_assumption",
        "basis": (
            f"Illustrative settlement-002 multi-sortie comparative scenario assumption for "
            f"{flight_context}: {sorties_per_day} synthetic sorties/day * "
            f"{bmodel['reference_flight_min_per_pack']:g} min/pack ({bmodel['item_id']} "
            f"reference endurance) = {v1._round_dec(daily_flight_min, 6):g} min/day "
            f"(anchored alongside the {base_totals['daily_flight_minutes']:g} min/day "
            f"[{base_totals['daily_duration_s']:g} s] pinned GPX/replay baseline across "
            "farm-screenhouse-yard, bunker-corridor, bunker-corridor-gap, and replay.example). "
            "Synthetic comparative scenario parameter only, not a real owner fleet-size plan."
        ),
        "source_ref": f"bom/catalog.json; {gpx_and_replay_refs}",
    }
    entries["electricity_kwh_per_day"] = {
        "resource": "electricity_kwh_per_day",
        "direction": "demand",
        "value": v1._round_dec(daily_charge_kwh, 6),
        "status": "declared_assumption",
        "basis": (
            f"Battery recharge demand for {v1._round_dec(daily_flight_min, 6):g} flight min/day "
            f"({sorties_per_day} synthetic full packs) using {bmodel['item_id']} "
            f"({bmodel['cells_series']}S {bmodel['capacity_mah']} mAh LiPo = "
            f"{bmodel['nominal_energy_wh']:g} Wh at {bmodel['nominal_voltage_v']:g} V nominal; "
            f"{int(round(bmodel['usable_discharge_fraction'] * 100))}% usable = "
            f"{bmodel['usable_energy_wh']:g} Wh/pack) and "
            f"{int(round(bmodel['charger_efficiency'] * 100))}% {bmodel['charger_item_id']} "
            f"efficiency = {v1._round_dec(daily_charge_wh, 6):.6f} Wh/day "
            f"({v1._round_dec(daily_charge_kwh, 6):.6f} kWh/day); unmeasured placeholder "
            f"(vs {base_totals['daily_charge_energy_kwh']:.6f} kWh/day for the "
            f"{base_totals['daily_flight_minutes']:g} min/day pinned fixture baseline)."
        ),
        "source_ref": "bom/catalog.json; examples/settlement-002/scenario.json",
    }
    entries["crew_hours_per_day"] = {
        "resource": "crew_hours_per_day",
        "direction": "demand",
        "value": v1._round_dec(daily_crew_hours, 6),
        "status": "declared_assumption",
        "basis": (
            f"Illustrative operator oversight for {sorties_per_day} synthetic sorties/day: "
            f"{v1._round_dec(preflight_min_per_sortie, 3):g} min/sortie preflight safety check, "
            f"attended LiPo charge check, and offline replay review "
            f"({v1._round_dec(preflight_min, 3):g} min) plus 1:1 flight supervision "
            f"({v1._round_dec(daily_flight_min, 3):g} min) = "
            f"{v1._round_dec(daily_crew_hours, 6):g} h/day; no field flights have occurred."
        ),
        "source_ref": "docs/safety.md; docs/sensors-and-companion.md; docs/survey-replay.md",
    }
    entries["consumables_kg_per_day"] = _make_consumables_entry(
        parts_handoff,
        site_context=consumables_context,
    )

    return {
        "site_id": site_id,
        "applicability": applicability,
        "applicability_note": applicability_note,
        "resources": _ordered_site_resources(canonical_resources, entries),
    }


def _mars_subsurface_profile(
    *,
    baseline_telemetry: dict[str, Any],
    parts_handoff: dict[str, Any],
    canonical_resources: list[str],
) -> dict[str, Any]:
    totals = baseline_telemetry["totals"]
    bmodel = baseline_telemetry["battery_model"]
    sorties_by_id = {entry["sortie_id"]: entry for entry in baseline_telemetry["sorties"]}
    farm_sortie = sorties_by_id["farm-screenhouse-yard-survey"]
    bunker_sortie = sorties_by_id["bunker-corridor-survey"]
    bunker_gap_sortie = sorties_by_id["bunker-corridor-gap-survey"]
    replay_sortie = sorties_by_id["replay-example"]

    gpx_and_replay_refs = (
        "examples/farm-screenhouse-yard-survey.gpx; "
        "examples/bunker-corridor-survey.gpx; "
        "examples/bunker-corridor-gap-survey.gpx; "
        "examples/replay.example.json"
    )

    entries = _unmodeled_five_resources()
    entries["drone_flight_minutes_per_day"] = {
        "resource": "drone_flight_minutes_per_day",
        "direction": "supply",
        "value": totals["daily_flight_minutes"],
        "status": "derived",
        "basis": (
            "Indoor pressurized habitat corridor envelope only (exterior Martian ~6 mbar thin "
            "CO2 atmosphere is physically out of scope for a 5-inch 4S multirotor): pinned "
            "synthetic fixture baseline at 1 sortie/day per fixture = "
            f"farm-screenhouse-yard ({farm_sortie['duration_s']:g} s) + "
            f"bunker-corridor ({bunker_sortie['duration_s']:g} s) + "
            f"bunker-corridor-gap ({bunker_gap_sortie['duration_s']:g} s, "
            f"{bunker_gap_sortie['skipped_points']} unlocated skips) + "
            f"replay.example ({replay_sortie['duration_s']:g} s) = "
            f"{totals['daily_duration_s']:g} s/day ({totals['daily_flight_minutes']:g} min/day)."
        ),
        "source_ref": gpx_and_replay_refs,
    }
    entries["electricity_kwh_per_day"] = {
        "resource": "electricity_kwh_per_day",
        "direction": "demand",
        "value": totals["daily_charge_energy_kwh"],
        "status": "declared_assumption",
        "basis": (
            f"Battery recharge demand for {totals['daily_flight_minutes']:g} indoor pressurized "
            f"corridor min/day ({totals['daily_sortie_count']} synthetic sorties) using "
            f"{bmodel['item_id']} ({bmodel['usable_energy_wh']:g} Wh usable/pack, "
            f"{bmodel['reference_flight_min_per_pack']:g} min/pack terrestrial reference, "
            f"{int(round(bmodel['charger_efficiency'] * 100))}% {bmodel['charger_item_id']} "
            f"efficiency) = {totals['daily_charge_energy_wh']:.6f} Wh/day "
            f"({totals['daily_charge_energy_kwh']:.6f} kWh/day); 0.38 g hover-power reduction "
            "is unmeasured and conservatively not credited."
        ),
        "source_ref": f"bom/catalog.json; {gpx_and_replay_refs}",
    }
    entries["crew_hours_per_day"] = {
        "resource": "crew_hours_per_day",
        "direction": "demand",
        "value": totals["daily_crew_hours"],
        "status": "declared_assumption",
        "basis": (
            f"Illustrative indoor corridor operator oversight for {totals['daily_sortie_count']} "
            f"synthetic sorties/day: "
            f"{baseline_telemetry['operator_oversight_model']['preflight_and_review_min_per_sortie']:g} "
            "min/sortie preflight/charge/review plus 1:1 flight supervision "
            f"({totals['daily_flight_minutes']:g} min) = {totals['daily_crew_hours']:g} h/day; "
            "no field or pressurized-corridor flights have occurred."
        ),
        "source_ref": "docs/safety.md; docs/sensors-and-companion.md; docs/survey-replay.md",
    }
    entries["consumables_kg_per_day"] = _make_consumables_entry(
        parts_handoff,
        site_context="Mars indoor pressurized corridor bench/airframe spares",
    )

    return {
        "site_id": "mars-subsurface",
        "applicability": "limited_envelope",
        "applicability_note": (
            "Indoor pressurized habitat corridors only: pinned synthetic corridor/replay baseline "
            "(1.5 min/day derived from GPX/replay fixtures). Exterior Martian thin CO2 atmosphere "
            "(~6 mbar) is explicitly out of scope for a 5-inch 4S open-air multirotor without a "
            "low-density coaxial rotorcraft redesign; 0.38 g hover-power scaling is unmeasured."
        ),
        "resources": _ordered_site_resources(canonical_resources, entries),
    }


def _orbital_station_profile(
    *,
    canonical_resources: list[str],
) -> dict[str, Any]:
    entries = _unmodeled_five_resources()
    entries["drone_flight_minutes_per_day"] = {
        "resource": "drone_flight_minutes_per_day",
        "direction": "supply",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            "Open-prop 4S multirotor (motor_2207 + props_5in) is incompatible with pressurized "
            "microgravity cabins due to prop-wash translation/attitude divergence and crew safety "
            "hazards; contributes 0.0 min/day unless redesigned into a ducted Astrobee-style "
            "6-DOF free-flyer not modeled in this repository."
        ),
        "source_ref": "bom/catalog.json; examples/settlement-002/scenario.json",
    }
    entries["electricity_kwh_per_day"] = {
        "resource": "electricity_kwh_per_day",
        "direction": "demand",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            "0.0 kWh/day charging demand for the current 4S multirotor baseline in pressurized "
            "microgravity (0.0 min/day active multirotor sorties without ducted free-flyer redesign)."
        ),
        "source_ref": "bom/catalog.json; examples/settlement-002/scenario.json",
    }
    entries["crew_hours_per_day"] = {
        "resource": "crew_hours_per_day",
        "direction": "demand",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            "0.0 h/day multirotor flight oversight on orbital-station while open-prop 4S sorties "
            "remain disabled pending ducted Astrobee-style 6-DOF free-flyer redesign."
        ),
        "source_ref": "docs/safety.md; examples/settlement-002/scenario.json",
    }
    entries["consumables_kg_per_day"] = {
        "resource": "consumables_kg_per_day",
        "direction": "demand",
        "value": None,
        "status": "not_assessed",
        "basis": (
            "A microgravity ducted impeller free-flyer chassis, shroud, and nozzle BOM is not "
            "designed in cad/ or bom/; orbital-station consumables are not imputed."
        ),
        "source_ref": "cad/parts.json; bom/catalog.json",
    }

    return {
        "site_id": "orbital-station",
        "applicability": "limited_envelope",
        "applicability_note": (
            "Internal pressurized microgravity free-flyer boundary: open-prop 4S multirotor "
            "prop-wash and exposed 5-inch blades are physically incompatible with zero-g cabin "
            "flight without a ducted Astrobee-style 6-DOF impeller redesign (0.0 min/day current "
            "multirotor supply; follow/fusion software concepts only)."
        ),
        "resources": _ordered_site_resources(canonical_resources, entries),
    }


def _not_applicable_site_profile(
    *,
    site_id: str,
    applicability_note: str,
    physical_reason: str,
    canonical_resources: list[str],
    source_ref: str,
) -> dict[str, Any]:
    entries = _unmodeled_five_resources()
    entries["drone_flight_minutes_per_day"] = {
        "resource": "drone_flight_minutes_per_day",
        "direction": "supply",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            f"0.0 min/day aerial multirotor supply at {site_id}: {physical_reason}."
        ),
        "source_ref": source_ref,
    }
    entries["electricity_kwh_per_day"] = {
        "resource": "electricity_kwh_per_day",
        "direction": "demand",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            f"0.0 kWh/day LiPo charging demand at {site_id}: open-air 4S multirotor operations "
            "are not applicable."
        ),
        "source_ref": source_ref,
    }
    entries["crew_hours_per_day"] = {
        "resource": "crew_hours_per_day",
        "direction": "demand",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            f"0.0 h/day multirotor flight supervision at {site_id}: no open-air multirotor "
            "sorties are scheduled."
        ),
        "source_ref": source_ref,
    }
    entries["consumables_kg_per_day"] = {
        "resource": "consumables_kg_per_day",
        "direction": "demand",
        "value": 0.0,
        "status": "declared_assumption",
        "basis": (
            f"0.0 kg/day multirotor filament consumables at {site_id}: parts-fab-handoff.json "
            "applies only to sites where atmospheric multirotor flight is applicable or "
            "pressurized-corridor limited."
        ),
        "source_ref": "examples/settlement-002/parts-fab-handoff.json; examples/settlement-002/scenario.json",
    }

    return {
        "site_id": site_id,
        "applicability": "not_applicable",
        "applicability_note": applicability_note,
        "resources": _ordered_site_resources(canonical_resources, entries),
    }


def build_multisite_contribution(
    *,
    scenario_path: Path = DEFAULT_SCENARIO_V2_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    cad_dir: Path = DEFAULT_CAD_DIR,
    replay_path: Path = DEFAULT_REPLAY_PATH,
    earth_sorties_per_day: int = EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY,
    sky_island_sorties_per_day: int = SKY_ISLAND_FLEET_SORTIES_PER_DAY,
    preflight_min_per_sortie: Decimal = DEFAULT_PREFLIGHT_MIN_PER_SORTIE,
    require_pinned_scenario: bool = True,
) -> dict[str, Any]:
    """Build and validate ``follow-me-drone-agent``'s 7-site ``settlement-002`` contribution."""
    scenario, scenario_sha = load_scenario_v2(
        scenario_path, require_pinned=require_pinned_scenario
    )
    canonical_resources = list(scenario["resources"])

    battery = v1.load_battery_model(catalog_path=catalog_path)
    baseline_telemetry = v1.default_settlement_telemetry(
        catalog_path=catalog_path,
        replay_path=replay_path,
        sorties_per_day=1,
        preflight_min_per_sortie=preflight_min_per_sortie,
    )
    parts_handoff = build_parts_fab_handoff(
        scenario_path=scenario_path,
        catalog_path=catalog_path,
        cad_dir=cad_dir,
        require_pinned_scenario=require_pinned_scenario,
    )

    site_profiles = [
        _fleet_site_profile(
            site_id="earth-subsurface",
            applicability="applicable",
            applicability_note=(
                "Terrestrial 1.0 g subsurface/surface-adjacent enclosed atmosphere: full 5-inch 4S "
                "multirotor envelope modeled at an illustrative 12 sorties/day * 10 min/pack = "
                "120.0 min/day declared assumption (anchored alongside the 1.5 min/day pinned GPX "
                "fixture baseline, narrowing the 180 min/day aerial-workload-study gap)."
            ),
            sorties_per_day=earth_sorties_per_day,
            battery=battery,
            baseline_telemetry=baseline_telemetry,
            parts_handoff=parts_handoff,
            canonical_resources=canonical_resources,
            preflight_min_per_sortie=preflight_min_per_sortie,
            flight_context="earth-subsurface (narrowing the 180 min/day aerial-workload-study gap)",
            consumables_context="Earth subsurface/yard qualification and airframe spares",
        ),
        _not_applicable_site_profile(
            site_id="earth-underwater",
            applicability_note=(
                "External subsea water column is incompatible with an open-air 4S multirotor "
                "(no waterproof hull, subsea thrusters, or ROV hardware exists; scenario.py "
                "explicitly stops non-waterproof vehicles at water), and pressurized seabed "
                "chambers are unsuitable for open-prop quadcopter flight (0.0 min/day)."
            ),
            physical_reason=(
                "underwater subsea environment is physically incompatible with an open-air "
                "non-waterproof 4S multirotor"
            ),
            canonical_resources=canonical_resources,
            source_ref="docs/scenarios.md; bom/catalog.json; examples/settlement-002/scenario.json",
        ),
        _mars_subsurface_profile(
            baseline_telemetry=baseline_telemetry,
            parts_handoff=parts_handoff,
            canonical_resources=canonical_resources,
        ),
        _not_applicable_site_profile(
            site_id="moon-subsurface",
            applicability_note=(
                "External lunar surface is hard vacuum with no aerodynamic lift for rotorcraft, "
                "and the miniature 9 m2 pressurized lunar subsurface fixture is unsuitable for "
                "open-prop 5-inch 4S multirotor flights (0.0 min/day)."
            ),
            physical_reason=(
                "external lunar vacuum provides zero aerodynamic lift for an open-air 4S multirotor"
            ),
            canonical_resources=canonical_resources,
            source_ref="bom/catalog.json; examples/settlement-002/scenario.json",
        ),
        _orbital_station_profile(canonical_resources=canonical_resources),
        _not_applicable_site_profile(
            site_id="satellite-platform",
            applicability_note=(
                "Uncrewed or periodically tended orbital satellite platform operates in external "
                "vacuum and microgravity with no aerodynamic flight volume or onsite operator for "
                "an open-air 4S multirotor (0.0 min/day)."
            ),
            physical_reason=(
                "uncrewed vacuum and microgravity satellite platform cannot support an aerodynamic "
                "4S multirotor"
            ),
            canonical_resources=canonical_resources,
            source_ref="bom/catalog.json; examples/settlement-002/scenario.json",
        ),
        _fleet_site_profile(
            site_id="sky-island",
            applicability="applicable",
            applicability_note=(
                "High-altitude 1.0 g atmospheric wind-and-condensation envelope: wind-constrained "
                "aerodynamic sorties modeled at 6 synthetic sorties/day * 10 min/pack = 60.0 "
                "min/day declared assumption (50% duty-cycle derating vs earth-subsurface for "
                "gust windows and altitude margin; no wind-tunnel or altitude bench curves exist)."
            ),
            sorties_per_day=sky_island_sorties_per_day,
            battery=battery,
            baseline_telemetry=baseline_telemetry,
            parts_handoff=parts_handoff,
            canonical_resources=canonical_resources,
            preflight_min_per_sortie=preflight_min_per_sortie,
            flight_context="sky-island wind-constrained high-altitude aerodynamic windows",
            consumables_context="high-altitude sky-island qualification and airframe spares",
        ),
    ]
    site_profiles.sort(key=lambda sp: sp["site_id"])

    ptot = parts_handoff["totals"]
    generated_by = DEFAULT_GENERATED_BY
    if earth_sorties_per_day != EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY:
        generated_by += f" --earth-sorties-per-day {earth_sorties_per_day}"
    if sky_island_sorties_per_day != SKY_ISLAND_FLEET_SORTIES_PER_DAY:
        generated_by += f" --sky-island-sorties-per-day {sky_island_sorties_per_day}"

    contribution: dict[str, Any] = {
        "schema": CONTRIBUTION_V2_SCHEMA,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "repo": REPO_NAME,
        "zone_id": ZONE_ID,
        "synthetic": True,
        "site_profiles": site_profiles,
        "services": [
            {
                "service_id": "aerial_inspection",
                "direction": "provides",
                "counterpart_zone": "farm",
                "status": "derived",
                "description": (
                    "Synthetic offline replay of farm screenhouse-yard perimeter and subsurface "
                    "bunker-corridor aerial optical/telemetry inspection sorties "
                    "(farm-screenhouse-yard-survey.gpx, bunker-corridor-survey.gpx, and "
                    "fleet_survey.py), scaled across applicable atmospheric sites in settlement-002; "
                    "software-fixture bookkeeping only, no real flight."
                ),
            },
            {
                "service_id": "aerial_task_scheduling",
                "direction": "needs",
                "counterpart_zone": "drone-ops",
                "status": "derived",
                "description": (
                    "Needs aerial workload auditing, multi-site sortie dispatch scheduling, and "
                    "coverage-gap evidence review from aerial-workload-study over exported "
                    "synthetic-aerial-handoffs/1 and survey evidence manifests."
                ),
            },
            {
                "service_id": "fabrication_bay_time",
                "direction": "needs",
                "counterpart_zone": "fabrication-yard",
                "status": "declared_assumption",
                "description": (
                    "Needs shared workshop 3D-printing and fabrication bay capacity from "
                    "open-construction-equipment as itemized in "
                    "examples/settlement-002/parts-fab-handoff.json "
                    f"({ptot['total_fabrication_bay_hours_30d']:g} h over 30 days = "
                    f"{ptot['amortized_fabrication_bay_hours_per_day']:g} h/day, "
                    f"{ptot['combined_with_waste_mass_kg']:g} kg filament with 1.2x waste across "
                    "all 4 unprinted OpenSCAD cad/ parts plus 3 unprinted BOM airframe parts)."
                ),
            },
            {
                "service_id": "equipment_maintenance",
                "direction": "needs",
                "counterpart_zone": "fabrication-yard",
                "status": "planned",
                "description": (
                    "Needs mechanical, motor/bearing, ESC, and airframe bench inspection and "
                    "repair support once prototype hardware exists (synthetic planning only)."
                ),
            },
            {
                "service_id": "power_and_water_utilities",
                "direction": "needs",
                "counterpart_zone": "life-support",
                "status": "declared_assumption",
                "description": (
                    "Needs daily electrical utility bus power for 4S 1500 mAh LiPo balance "
                    "charging across applicable/limited atmospheric sites (battery_4s1500 and "
                    "charger_4s_balance in bom/catalog.json); water demand is not_assessed."
                ),
            },
        ],
        "dependencies": [
            {
                "on_repo": "aerial-workload-study",
                "reason": (
                    "Consumes synthetic-aerial-handoffs/1 and follow-me-synthetic-survey-evidence/1 "
                    "manifests for multi-site aerial task scheduling and coverage-gap auditing."
                ),
            },
            {
                "on_repo": "habitat-resource-sandbox",
                "reason": (
                    "Provides the 7-site electrical utility bus ledger for battery charging and "
                    "hosts the settlement-002 contract validator and multi-site balance aggregator."
                ),
            },
            {
                "on_repo": "open-construction-equipment",
                "reason": (
                    "Provides shared fabrication-yard workshop capacity (fabrication_bay_time "
                    "consuming examples/settlement-002/parts-fab-handoff.json) and future "
                    "equipment_maintenance for unprinted airframe/CAD spares (BG-001..015 unresolved)."
                ),
            },
            {
                "on_repo": "rural-florida-agriculture",
                "reason": (
                    "Target domain for synthetic farm-screenhouse-yard-survey.gpx perimeter "
                    "inspection replay across applicable atmospheric sites."
                ),
            },
            {
                "on_repo": "humanoid-robotics",
                "reason": (
                    "Downstream consumer of fleet_survey.py 3-vehicle aggregate coverage and "
                    "shared-yard awareness declared in farm-screenhouse-yard-survey.gpx."
                ),
            },
        ],
        "gates": [
            (
                "Owner review and approval of synthetic settlement-002 multi-site contribution, "
                "fleet sortie scaling assumptions, battery-charge placeholders, and "
                "parts-fab-handoff.json estimates pending (no owner review recorded)."
            ),
            (
                "BG-001..015 remain UNRESOLVED (human authority required) and sustainability "
                "remains not_assessed across all 7 modeled sites."
            ),
            (
                "All 4 OpenSCAD printable parts in cad/parts.json (flex_test_bars, fit_gauge, "
                "thrust_stand, tag_enclosure) remain status: unprinted and untested; no filament "
                "mass or print duration has been measured on hardware."
            ),
            (
                "No flight code, autopilot adapter, PX4/ArduPilot SITL validation, bench "
                "thrust-stand power measurement, or hardware build exists; nothing has flown "
                "and no real-flight safety, regulatory approval, or hardware readiness is claimed."
            ),
            (
                "Safety plan gates in docs/safety.md (SITL, autopilot-enforced geofence, "
                "bench-tested manual kill path, bystander clearance, rider consent, and human "
                "review of hardware changes) remain open."
            ),
            (
                "Physical environment boundaries remain enforced: moon-subsurface, "
                "earth-underwater, and satellite-platform are not_applicable for open-air 4S "
                "multirotors; mars-subsurface is restricted to indoor pressurized corridors only; "
                "orbital-station requires a ducted Astrobee-style 6-DOF free-flyer redesign; "
                "deep-space-ship remains deferred."
            ),
            (
                "Unlocated telemetry skips in gap survey fixtures remain unconfirmed; aggregate "
                "counts never localize missing coverage or authorize physical operation."
            ),
        ],
        "generated_by": generated_by,
    }

    errors = validate_contribution_v2(contribution, scenario, scenario_sha)
    if errors:
        raise SettlementError(
            "built follow-me-drone-agent settlement-002 contribution failed validation: "
            + "; ".join(errors)
        )
    return contribution


def _write_or_print(payload: bytes, *, out: Path | None, print_json: bool) -> None:
    if out is not None:
        v1._check_safe_output_path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(payload)
        if print_json:
            sys.stdout.write(payload.decode("utf-8"))
        else:
            print(f"Wrote {out} ({len(payload)} bytes, sha256={sha256_bytes(payload)})")
    else:
        sys.stdout.write(payload.decode("utf-8"))


def _cmd_parts_handoff(args: argparse.Namespace) -> int:
    try:
        manifest = build_parts_fab_handoff(
            scenario_path=args.scenario,
            catalog_path=args.catalog,
            cad_dir=args.cad,
        )
        payload = canonical_json_bytes(manifest)
        _write_or_print(payload, out=args.out, print_json=args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_multisite parts-handoff: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit(args: argparse.Namespace) -> int:
    try:
        contribution = build_multisite_contribution(
            scenario_path=args.scenario,
            catalog_path=args.catalog,
            cad_dir=args.cad,
            replay_path=args.replay,
            earth_sorties_per_day=args.earth_sorties_per_day,
            sky_island_sorties_per_day=args.sky_island_sorties_per_day,
        )
        payload = canonical_json_bytes(contribution)
        _write_or_print(payload, out=args.out, print_json=args.json)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_multisite emit: {exc}", file=sys.stderr)
        return 1
    return 0


def _check_one(path: Path, expected: bytes, label: str) -> None:
    actual = path.read_bytes()
    if actual != expected:
        raise SettlementError(
            f"{path} differs from deterministic {label} output "
            f"(actual sha256={sha256_bytes(actual)}, expected sha256={sha256_bytes(expected)})"
        )
    print(
        f"OK: {path} matches deterministic {label} "
        f"({len(expected)} bytes, sha256={sha256_bytes(expected)})"
    )


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        if args.kind == "parts-handoff":
            target = args.file or args.parts_handoff
            expected = canonical_json_bytes(
                build_parts_fab_handoff(
                    scenario_path=args.scenario,
                    catalog_path=args.catalog,
                    cad_dir=args.cad,
                )
            )
            _check_one(target, expected, "settlement-002 parts-fab-handoff")
            return 0

        if args.kind == "contribution" or args.file is not None:
            target = args.file or DEFAULT_CONTRIBUTION_V2_PATH
            expected = canonical_json_bytes(
                build_multisite_contribution(
                    scenario_path=args.scenario,
                    catalog_path=args.catalog,
                    cad_dir=args.cad,
                    replay_path=args.replay,
                    earth_sorties_per_day=args.earth_sorties_per_day,
                    sky_island_sorties_per_day=args.sky_island_sorties_per_day,
                )
            )
            _check_one(target, expected, "settlement-002 contribution")
            return 0

        # Default (no positional file and --kind both): verify both committed artifacts.
        expected_parts = canonical_json_bytes(
            build_parts_fab_handoff(
                scenario_path=args.scenario,
                catalog_path=args.catalog,
                cad_dir=args.cad,
            )
        )
        _check_one(args.parts_handoff, expected_parts, "settlement-002 parts-fab-handoff")

        expected_contrib = canonical_json_bytes(
            build_multisite_contribution(
                scenario_path=args.scenario,
                catalog_path=args.catalog,
                cad_dir=args.cad,
                replay_path=args.replay,
                earth_sorties_per_day=args.earth_sorties_per_day,
                sky_island_sorties_per_day=args.sky_island_sorties_per_day,
            )
        )
        _check_one(
            DEFAULT_CONTRIBUTION_V2_PATH,
            expected_contrib,
            "settlement-002 contribution",
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement_multisite check: {exc}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Emit and check follow-me-drone-agent's settlement-002 7-site contribution "
            "and printable-parts fabrication handoff manifest."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_parts = sub.add_parser(
        "parts-handoff",
        help="Emit deterministic follow-me-drone-agent/parts-fab-handoff/1 JSON.",
    )
    p_parts.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_V2_PATH,
        help="Path to vendored settlement-002 scenario.json.",
    )
    p_parts.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_parts.add_argument(
        "--cad",
        type=Path,
        default=DEFAULT_CAD_DIR,
        help="Path to cad/ directory containing parts.json and .scad sources.",
    )
    p_parts.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JSON path (omit to print to stdout).",
    )
    p_parts.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_parts.set_defaults(func=_cmd_parts_handoff)

    p_emit = sub.add_parser(
        "emit",
        help="Emit canonical settlement-contribution/2 JSON.",
    )
    p_emit.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_V2_PATH,
        help="Path to vendored settlement-002 scenario.json.",
    )
    p_emit.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_emit.add_argument(
        "--cad",
        type=Path,
        default=DEFAULT_CAD_DIR,
        help="Path to cad/ directory containing parts.json and .scad sources.",
    )
    p_emit.add_argument(
        "--replay",
        type=Path,
        default=DEFAULT_REPLAY_PATH,
        help="Path to examples/replay.example.json.",
    )
    p_emit.add_argument(
        "--earth-sorties-per-day",
        type=int,
        default=EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY,
        help=f"Earth-subsurface fleet sorties/day assumption (default: {EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY}).",
    )
    p_emit.add_argument(
        "--sky-island-sorties-per-day",
        type=int,
        default=SKY_ISLAND_FLEET_SORTIES_PER_DAY,
        help=f"Sky-island wind-constrained sorties/day assumption (default: {SKY_ISLAND_FLEET_SORTIES_PER_DAY}).",
    )
    p_emit.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output contribution JSON path (omit to print JSON to stdout).",
    )
    p_emit.add_argument(
        "--json",
        action="store_true",
        help="Print canonical JSON to stdout even when --out is given.",
    )
    p_emit.set_defaults(func=_cmd_emit)

    p_check = sub.add_parser(
        "check",
        help="Verify emitted settlement-002 JSON files match deterministic emitter output.",
    )
    p_check.add_argument(
        "file",
        type=Path,
        nargs="?",
        default=None,
        help="Optional single JSON path to check (omit to check both contribution and parts-fab-handoff).",
    )
    p_check.add_argument(
        "--kind",
        choices=("both", "contribution", "parts-handoff"),
        default="both",
        help="Artifact kind to verify (default: both when no positional file is given).",
    )
    p_check.add_argument(
        "--parts-handoff",
        type=Path,
        default=DEFAULT_PARTS_HANDOFF_PATH,
        help="Path to parts-fab-handoff.json (default: examples/settlement-002/parts-fab-handoff.json).",
    )
    p_check.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_V2_PATH,
        help="Path to vendored settlement-002 scenario.json.",
    )
    p_check.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_check.add_argument(
        "--cad",
        type=Path,
        default=DEFAULT_CAD_DIR,
        help="Path to cad/ directory.",
    )
    p_check.add_argument(
        "--replay",
        type=Path,
        default=DEFAULT_REPLAY_PATH,
        help="Path to examples/replay.example.json.",
    )
    p_check.add_argument(
        "--earth-sorties-per-day",
        type=int,
        default=EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY,
        help=f"Earth-subsurface fleet sorties/day assumption (default: {EARTH_SUBSURFACE_FLEET_SORTIES_PER_DAY}).",
    )
    p_check.add_argument(
        "--sky-island-sorties-per-day",
        type=int,
        default=SKY_ISLAND_FLEET_SORTIES_PER_DAY,
        help=f"Sky-island wind-constrained sorties/day assumption (default: {SKY_ISLAND_FLEET_SORTIES_PER_DAY}).",
    )
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

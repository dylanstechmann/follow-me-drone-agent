#!/usr/bin/env python3
"""Synthetic settlement-005 Operations & Longevity contract, validator, and hub emitter.

Single-file, pure-stdlib, vendorable module for the ``settlement-005`` wave
(14 active repositories across 10 zones, 6 retired ``settlement-004``
repositories pinned read-only in ``retired_repos``, 9 sites including
comparative 5/5 ledger ``deep-space-ship``, structured ``evidence_depth``
grading, strict non-overclaiming checks, live-dependency enforcement, and
required ``owner_review_status`` on every ``longevity_link``).

The Phase 3 hub allocation engine lives in a separate sibling
``settlement_005_allocator.py`` so this contract module stays byte-frozen
across all 14 active repositories. Works on Python 3.11 and 3.12 with zero
external dependencies.

AI-assisted personal hobby and learning prototype. All quantities, task hours,
performer capacities, deep-space ledgers, and longevity links are synthetic and
illustrative. ``BG-001..015`` remain UNRESOLVED, ``sustainability`` remains
``not_assessed``, ``physical_flight_ready`` remains ``false``, and
``habitability_assessed`` remains ``false``. No flight, habitation, clinical,
wet-lab protocol, therapeutic, life-support, agronomic, fabrication, or
construction readiness is claimed.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Iterator

SCENARIO_SCHEMA = "settlement-operations-scenario/3"
CONTRIBUTION_SCHEMA = "operations-contribution/3"
ALLOCATION_SCHEMA = "settlement-operations-allocation/3"
SCENARIO_ID = "settlement-005"
EXPECTED_HORIZON = "week"

QUANT_6 = Decimal("0.000001")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NONNEG_DECIMAL_RE = re.compile(r"^[0-9]+(?:\.[0-9]{1,6})?$")

VALID_SITE_TIERS = frozenset({
    "priority_integrated",
    "comparative_exploration",
    "terrestrial_field_site",
    "comparative_transit_ledger",
    "exploratory_deferred",
})
REQUIRED_SCENARIO_KEYS = frozenset({
    "schema",
    "scenario_id",
    "horizon",
    "base_scenario",
    "disclaimer",
    "hallmarks_citation",
    "sites",
    "zones",
    "contributing_repos",
    "retired_repos",
    "performer_classes",
    "skills",
    "safety_classes",
    "readiness",
    "statuses",
    "hallmarks",
    "approaches",
    "evidence_levels",
    "evidence_depth_grades",
    "owner_review_statuses",
})
REQUIRED_SITE_KEYS = frozenset({
    "site_id",
    "title",
    "tier",
    "gravity_g",
    "atmosphere_mode",
    "resupply_mode",
    "source_fixture",
})
OPTIONAL_SITE_KEYS = frozenset({"boundary_ref"})
REQUIRED_ZONE_KEYS = frozenset({"zone_id", "title", "repos"})
REQUIRED_SKILL_KEYS = frozenset({"skill_id", "description"})
REQUIRED_BASE_SCENARIO_KEYS = frozenset({
    "scenario_id",
    "scenario_path",
    "scenario_bytes",
    "sha256",
    "allocation_path",
    "allocation_bytes",
    "allocation_sha256",
    "deep_space_ledgers_path",
    "deep_space_ledgers_bytes",
    "deep_space_ledgers_sha256",
})
REQUIRED_RETIRED_REPO_KEYS = frozenset({
    "repo",
    "zone_id",
    "retirement_reason",
    "frozen_settlement_004_contribution_path",
    "frozen_settlement_004_bytes",
    "frozen_settlement_004_sha256",
})
REQUIRED_CONTRIBUTION_KEYS = frozenset({
    "schema",
    "scenario_id",
    "scenario_sha256",
    "repo",
    "zone_id",
    "generated_by",
    "disclaimer",
    "tasks",
    "capabilities",
    "longevity_links",
    "longevity_note",
    "gates",
    "dependencies",
})
REQUIRED_TASK_KEYS = frozenset({
    "task_id",
    "title",
    "zone_id",
    "site_ids",
    "required_skills",
    "safety_class",
    "hours_per_week",
    "status",
    "source_ref",
    "longevity_hallmarks",
})
REQUIRED_CAPABILITY_KEYS = frozenset({
    "capability_id",
    "performer_class",
    "skills",
    "site_ids",
    "max_safety_class",
    "hours_per_week",
    "readiness",
    "status",
    "source_ref",
})
REQUIRED_LONGEVITY_LINK_KEYS = frozenset({
    "link_id",
    "hallmarks",
    "approach",
    "evidence_level",
    "evidence_depth",
    "owner_review_status",
    "description",
    "source_ref",
})
REQUIRED_DEPENDENCY_KEYS = frozenset({"on_repo", "reason"})

HALLMARKS_CITATION = (
    "López-Otín et al. (2023), Hallmarks of aging: An expanding universe, "
    "Cell 186(2):243-278, doi:10.1016/j.cell.2022.11.001"
)
RETIREMENT_REASON = (
    "Pruned locally and on GitHub between settlement-004 and settlement-005; "
    "frozen settlement-004 contribution retained read-only for audit lineage."
)
SCENARIO_DISCLAIMER = (
    "AI-assisted personal hobby and learning operations and longevity scenario "
    "(settlement-005) extending settlement-004 across 9 sites (retaining "
    "deep-space-ship as comparative_transit_ledger via 5/5 synthetic physical "
    "ledgers in examples/settlement-004/deep-space-ship-ledgers-v2.json) and "
    "14 active repositories across 10 zones, with 6 pruned settlement-004 "
    "repositories recorded read-only in retired_repos, strict live-dependency "
    "enforcement, non-overclaiming evidence_depth checks, and required "
    "owner_review_status on every longevity link. All quantities, task hours, "
    "performer capacities, physical ledgers, and longevity links are synthetic "
    "and illustrative. BG-001..015 remain UNRESOLVED, sustainability remains "
    "not_assessed, physical_flight_ready remains false, and "
    "habitability_assessed remains false. No flight, clinical, wet-lab "
    "protocol, therapeutic, habitation, life-support, agronomic, fabrication, "
    "or construction readiness is claimed."
)

CONTRIBUTING_REPOS: tuple[str, ...] = (
    "aerial-workload-study",
    "anagen",
    "artificial-womb-models",
    "base-editing-evidence",
    "bioprinting-workbench",
    "follow-me-drone-agent",
    "geroscience-compound-atlas",
    "habitat-resource-sandbox",
    "humanoid-robotics",
    "iris-color-without-contacts",
    "open-construction-equipment",
    "regen-workbench",
    "rural-florida-agriculture",
    "uniStemCourseSimulators",
)
RETIRED_REPO_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "open-perfusion-rig",
        "bio-lab",
        "examples/settlement-004/contributions/open-perfusion-rig.json",
    ),
    (
        "organoid-oxygen-lab",
        "bio-lab",
        "examples/settlement-004/contributions/organoid-oxygen-lab.json",
    ),
    (
        "organoid-phenotyping",
        "bio-lab",
        "examples/settlement-004/contributions/organoid-phenotyping.json",
    ),
    (
        "regen-benchmark-kit",
        "medical-research",
        "examples/settlement-004/contributions/regen-benchmark-kit.json",
    ),
    (
        "senescence-module-score",
        "medical-research",
        "examples/settlement-004/contributions/senescence-module-score.json",
    ),
    (
        "senolytic-likeness-screen",
        "medical-research",
        "examples/settlement-004/contributions/senolytic-likeness-screen.json",
    ),
)
RETIRED_REPOS: tuple[str, ...] = tuple(repo for repo, _, _ in RETIRED_REPO_SPECS)

BIO_LAB_REPOS: tuple[str, ...] = ("bioprinting-workbench",)
MEDICAL_RESEARCH_REPOS: tuple[str, ...] = (
    "anagen",
    "geroscience-compound-atlas",
    "iris-color-without-contacts",
    "regen-workbench",
)

PERFORMER_CLASSES: tuple[str, ...] = (
    "crew",
    "humanoid",
    "drone",
    "construction_equipment",
    "fabrication_bay",
    "software_agent",
)
SKILLS_VOCAB: tuple[tuple[str, str], ...] = (
    ("earthmoving_bulk", "Bulk excavation, haulage, spoil handling, and heavy earthworks."),
    ("grading", "Surface leveling, pad preparation, slope shaping, and subgrade finishing."),
    ("trenching", "Utility trench excavation, backfilling, and conduit corridor preparation."),
    ("lifting_heavy", "Heavy rigging, hoisting, loader/crane lifts, and structural placement."),
    ("material_transport", "Site-to-site and intra-zone transfer of bulk materials, pallets, spares, and inert cargo."),
    ("manipulation_general", "General mechanical handling, panel access, valve or latch actuation, and filter swaps."),
    ("fine_manipulation_bench", "Precision benchtop assembly, fixture positioning, and delicate cassette or sample handling."),
    ("liquid_handling", "Pipetting, media transfer, reagent preparation, perfusion-loop priming, and metered fluid servicing."),
    ("sterile_technique", "Aseptic hood workflows, sterile transfer, contamination control, and bio-lab hygiene procedures."),
    ("instrument_operation", "Operating diagnostic analyzers, microscopes, leak detectors, environmental monitors, and test benches."),
    ("aerial_survey", "Planned autonomous or supervised wide-area aerial mapping, photogrammetry, and corridor survey flights."),
    ("aerial_spot_inspection", "Targeted close-range aerial visual and telemetry inspection of roofs, perimeters, screenhouses, and yards."),
    ("crop_scouting", "Visual and sensor-assisted crop canopy inspection, stress detection, and greenhouse or field scouting."),
    ("planting_harvesting", "Seeding, transplanting, pruning, harvesting, and post-harvest packhouse handling."),
    ("irrigation_maintenance", "Inspection, flushing, emitter/valve servicing, and maintenance of farm and habitat water-delivery lines."),
    ("machine_maintenance", "Preventive and corrective mechanical, electrical, hydraulic, scrubber, and thermal-loop maintenance."),
    ("additive_fabrication", "3D printing, additive part fabrication, post-processing, and dimensional verification."),
    ("machining_welding", "Subtractive machining, metal cutting, welding, and structural fabrication-bay work."),
    ("eva_microgravity_servicing", "External suited EVA or microgravity-tethered servicing of orbital and satellite structures and utilities."),
    ("data_review_evidence", "Evidence-catalog curation, telemetry/QC auditing, SHA-256 provenance verification, and human-gate review."),
    ("scheduling_planning", "Multi-zone dispatch scheduling, maintenance interval planning, and workload coordination."),
    ("teaching_training", "Interactive STEM course delivery, simulator exercises, and operator safety or procedure training."),
)
SAFETY_CLASSES: tuple[str, ...] = (
    "S0_software_only",
    "S1_supervised_low_risk",
    "S2_human_in_loop",
    "S3_crew_judgement_only",
)
READINESS_LEVELS: tuple[str, ...] = ("R0", "R1", "R2", "R3", "R4", "R5", "software")
STATUS_VALUES: tuple[str, ...] = ("declared_assumption", "derived", "evidence_only")
HALLMARKS_VOCAB: tuple[str, ...] = (
    "genomic_instability",
    "telomere_attrition",
    "epigenetic_alterations",
    "loss_of_proteostasis",
    "disabled_macroautophagy",
    "deregulated_nutrient_sensing",
    "mitochondrial_dysfunction",
    "cellular_senescence",
    "stem_cell_exhaustion",
    "altered_intercellular_communication",
    "chronic_inflammation",
    "dysbiosis",
)
APPROACHES_VOCAB: tuple[str, ...] = (
    "gene_editing",
    "cell_replacement",
    "tissue_engineering",
    "organ_replacement_or_perfusion",
    "in_vitro_models",
    "pharmacological",
    "education_training",
)
EVIDENCE_LEVELS: tuple[str, ...] = (
    "literature_evidence_only",
    "in_silico_model",
    "synthetic_fixture",
)
EVIDENCE_DEPTH_GRADES: tuple[str, ...] = (
    "E4_human_or_lifespan",
    "E3_in_vivo_model",
    "E2_target_engagement",
    "E1_in_vitro_or_correlative",
    "E0_hypothesis_or_slogan",
    "in_silico_or_synthetic_only",
    "curriculum_only",
)
EVIDENCE_DEPTH_LEVELS: tuple[str, ...] = EVIDENCE_DEPTH_GRADES

EMPIRICAL_EVIDENCE_DEPTHS: frozenset[str] = frozenset({
    "E4_human_or_lifespan",
    "E3_in_vivo_model",
    "E2_target_engagement",
    "E1_in_vitro_or_correlative",
    "E0_hypothesis_or_slogan",
})
HIGH_EMPIRICAL_EVIDENCE_DEPTHS: frozenset[str] = frozenset({
    "E4_human_or_lifespan",
    "E3_in_vivo_model",
    "E2_target_engagement",
})
OWNER_REVIEW_STATUSES: tuple[str, ...] = (
    "reviewed_with_claim_limits",
    "pending",
    "not_applicable_synthetic_or_curriculum",
)

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_BASE_SCENARIO_PATH = REPO_ROOT / "examples" / "settlement-004" / "scenario.json"
DEFAULT_BASE_ALLOCATION_PATH = REPO_ROOT / "examples" / "settlement-004" / "allocation" / "allocation.json"
DEFAULT_BASE_LEDGERS_PATH = REPO_ROOT / "examples" / "settlement-004" / "deep-space-ship-ledgers-v2.json"
DEFAULT_BASE_CONTRIBUTIONS_DIR = REPO_ROOT / "examples" / "settlement-004" / "contributions"
DEFAULT_BASE_BALANCE_PATH = REPO_ROOT / "examples" / "settlement-002" / "balance" / "multisite-balance.json"
DEFAULT_SCENARIO_PATH = REPO_ROOT / "examples" / "settlement-005" / "scenario.json"
DEFAULT_HABITAT_OUT_PATH = (
    REPO_ROOT / "examples" / "settlement-005" / "contributions" / "habitat-resource-sandbox.json"
)


class ContractError(ValueError):
    """Raised when a settlement-005 scenario, contribution, or path fails strict validation."""

    def __init__(self, message: str, *, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors: list[str] = list(errors) if errors is not None else [message]


OperationsError = ContractError


def fmt_decimal(value: int | float | str | Decimal) -> str:
    """Format a finite value to <=6 dp with ROUND_HALF_EVEN and no scientific notation."""
    if isinstance(value, bool):
        raise ValueError("boolean value is not a valid decimal")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"non-finite float not allowed: {value!r}")
        dec = Decimal(str(value))
    elif isinstance(value, str):
        if not value.strip():
            raise ValueError("empty string is not a valid decimal")
        try:
            dec = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError(f"invalid decimal string: {value!r}") from exc
    else:
        raise TypeError(f"unsupported decimal input type: {type(value).__name__}")
    if not dec.is_finite():
        raise ValueError(f"non-finite decimal not allowed: {value!r}")
    try:
        quantized = dec.quantize(QUANT_6, rounding=ROUND_HALF_EVEN)
    except InvalidOperation as exc:
        raise ValueError(f"decimal out of range for 6-dp quantization: {value!r}") from exc
    if quantized == 0:
        return "0"
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def parse_nonneg_decimal_str(val: Any) -> Decimal:
    """Validate and parse a non-negative fixed-point decimal string (<=6 dp, no exponent)."""
    if not isinstance(val, str) or not NONNEG_DECIMAL_RE.match(val):
        raise ValueError(
            "must be a non-negative decimal string with <=6 fractional digits "
            f"and no exponent or surrounding whitespace, got {val!r}"
        )
    dec = Decimal(val)
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"decimal string must be finite and non-negative, got {val!r}")
    return dec


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return fmt_decimal(value)
    raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")


def canonical_dumps(obj: Any) -> str:
    """Return canonical LF-terminated JSON text with sorted keys, 2-space indent, and Decimal support."""
    return (
        json.dumps(
            obj,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            default=_json_default,
        )
        + "\n"
    )


canonical_json = canonical_dumps


def canonical_json_bytes(obj: Any) -> bytes:
    """Return canonical UTF-8 LF JSON bytes."""
    return canonical_dumps(obj).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return lowercase hex SHA-256 digest of the bytes at ``path``."""
    return sha256_bytes(path.read_bytes())


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise ContractError(f"non-finite JSON constant not allowed: {token}")


def load_strict_json(path: Path) -> tuple[Any, bytes]:
    """Read UTF-8 JSON strictly, rejecting duplicate object keys and NaN/Infinity."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError(f"{path}: invalid UTF-8: {exc}") from exc
    try:
        parsed = json.loads(
            text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant
        )
    except json.JSONDecodeError as exc:
        raise ContractError(f"{path}: invalid JSON: {exc}") from exc
    return parsed, raw


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ContractError(f"refusing to write through symlink path: {path}")


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_pos_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_nonneg_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _is_safe_repo_relpath(ref: Any) -> bool:
    if not isinstance(ref, str) or not ref or ref != ref.strip():
        return False
    if ref.startswith("/") or "\\" in ref or "\x00" in ref:
        return False
    return not any(part in ("", ".", "..") for part in ref.split("/"))


def _check_exact_keys(
    obj: dict[str, Any],
    required: frozenset[str],
    prefix: str,
    errors: list[str],
    optional: frozenset[str] = frozenset(),
) -> None:
    keys = set(obj.keys())
    if missing := sorted(required - keys):
        errors.append(f"{prefix} missing required keys: {', '.join(missing)}")
    if extra := sorted(keys - (required | optional)):
        errors.append(f"{prefix} unexpected keys: {', '.join(extra)}")


def _check_non_empty_fields(
    obj: dict[str, Any], fields: tuple[str, ...], prefix: str, errors: list[str]
) -> None:
    for field in fields:
        if not _is_non_empty_str(obj.get(field)):
            errors.append(f"{prefix}.{field} must be a non-empty string")


def _check_in_vocab(value: Any, allowed: set[str], field: str, errors: list[str]) -> None:
    if value not in allowed:
        errors.append(f"{field} {value!r} is not declared in scenario")


def _check_hours(value: Any, field: str, errors: list[str]) -> None:
    try:
        parse_nonneg_decimal_str(value)
    except ValueError as exc:
        errors.append(f"{field}: {exc}")


def _iter_obj_list(
    value: Any,
    name: str,
    required: frozenset[str],
    errors: list[str],
    *,
    allow_empty: bool = True,
    optional: frozenset[str] = frozenset(),
) -> Iterator[tuple[str, dict[str, Any]]]:
    if not isinstance(value, list) or (not allow_empty and not value):
        errors.append(f"{name} must be a {'list' if allow_empty else 'non-empty list'}")
        return
    for idx, item in enumerate(value):
        prefix = f"{name}[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        _check_exact_keys(item, required, prefix, errors, optional=optional)
        yield prefix, item


def _validate_vocab_list(
    value: Any, field: str, errors: list[str], *, require_sorted: bool = False
) -> set[str]:
    if not isinstance(value, list) or not value or not all(_is_non_empty_str(v) for v in value):
        errors.append(f"{field} must be a non-empty list of non-empty strings")
        return set()
    if len(set(value)) != len(value):
        errors.append(f"{field} must not contain duplicates")
    if require_sorted and value != sorted(value):
        errors.append(f"{field} must be sorted")
    return set(value)


def _validate_declared_id_list(
    value: Any, allowed: set[str], field: str, errors: list[str], *, allow_empty: bool = False
) -> None:
    if not isinstance(value, list) or (not allow_empty and not value):
        errors.append(f"{field} must be a {'list' if allow_empty else 'non-empty list'}")
        return
    seen: set[str] = set()
    for idx, item in enumerate(value):
        if not _is_non_empty_str(item):
            errors.append(f"{field}[{idx}] must be a non-empty string")
            continue
        if item not in allowed:
            errors.append(f"{field}[{idx}] {item!r} is not declared in scenario")
        if item in seen:
            errors.append(f"{field} contains duplicate value {item!r}")
        seen.add(item)


def _validate_unique_id(
    value: Any, field: str, seen: set[str], errors: list[str], id_prefix: str | None = None
) -> None:
    if not _is_non_empty_str(value) or value != value.strip():
        errors.append(f"{field} must be a trimmed non-empty string")
        return
    if id_prefix and (not value.startswith(id_prefix) or len(value) <= len(id_prefix)):
        errors.append(f"{field} must start with {id_prefix!r} followed by an id")
    if value in seen:
        errors.append(f"duplicate {field.rsplit('.', 1)[-1]}: {value!r}")
    seen.add(value)


def _validate_source_ref(ref: Any, field: str, repo_root: Path | None, errors: list[str]) -> None:
    if not _is_safe_repo_relpath(ref):
        errors.append(f"{field} must be a non-empty repo-relative POSIX path without '..' or leading '/'")
        return
    if repo_root is not None:
        root_resolved = repo_root.resolve()
        candidate = root_resolved / ref
        if not candidate.exists():
            errors.append(f"{field} path does not exist under repo_root: {ref!r}")
            return
        try:
            candidate.resolve().relative_to(root_resolved)
        except ValueError:
            errors.append(f"{field} escapes repo_root via symlink: {ref!r}")


def _sort_records(records: Any, sort_key: str, list_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    out = [
        {**item, **{k: sorted(item[k]) for k in list_fields if isinstance(item.get(k), list)}}
        for item in (records or [])
    ]
    out.sort(key=lambda r: str(r.get(sort_key, "")))
    return out


def canonicalize_contribution(obj: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-sorted canonical copy of an operations-contribution/3 object."""
    deps = sorted(
        (dict(dep) for dep in obj.get("dependencies", [])),
        key=lambda d: (str(d.get("on_repo", "")), str(d.get("reason", ""))),
    )
    return {
        **obj,
        "tasks": _sort_records(
            obj.get("tasks"), "task_id", ("site_ids", "required_skills", "longevity_hallmarks")
        ),
        "capabilities": _sort_records(obj.get("capabilities"), "capability_id", ("skills", "site_ids")),
        "longevity_links": _sort_records(obj.get("longevity_links"), "link_id", ("hallmarks",)),
        "gates": list(obj.get("gates", [])),
        "dependencies": deps,
    }


def validate_scenario(obj: Any, *, raise_on_error: bool = True) -> list[str]:
    """Validate a settlement-operations-scenario/3 object.

    Returns an empty list on success. On failure, raises ``ContractError`` when
    ``raise_on_error=True`` (the default), or returns the list of error strings
    when ``raise_on_error=False``.
    """
    errors: list[str] = []
    if not isinstance(obj, dict):
        errors.append("scenario root must be a JSON object")
        if raise_on_error:
            raise ContractError("; ".join(errors), errors=errors)
        return errors

    _check_exact_keys(obj, REQUIRED_SCENARIO_KEYS, "scenario", errors)
    if obj.get("schema") != SCENARIO_SCHEMA:
        errors.append(f"scenario.schema must be {SCENARIO_SCHEMA!r}")
    if obj.get("scenario_id") != SCENARIO_ID:
        errors.append(f"scenario.scenario_id must be {SCENARIO_ID!r}")
    if obj.get("horizon") != EXPECTED_HORIZON:
        errors.append(f"scenario.horizon must be {EXPECTED_HORIZON!r}")

    base = obj.get("base_scenario")
    if not isinstance(base, dict):
        errors.append("scenario.base_scenario must be an object")
    else:
        _check_exact_keys(base, REQUIRED_BASE_SCENARIO_KEYS, "scenario.base_scenario", errors)
        _check_non_empty_fields(base, ("scenario_id",), "scenario.base_scenario", errors)
        for path_key in ("scenario_path", "allocation_path", "deep_space_ledgers_path"):
            if not _is_safe_repo_relpath(base.get(path_key)):
                errors.append(
                    f"scenario.base_scenario.{path_key} must be a non-empty repo-relative POSIX path"
                )
        for bytes_key in ("scenario_bytes", "allocation_bytes", "deep_space_ledgers_bytes"):
            if not _is_pos_int(base.get(bytes_key)):
                errors.append(f"scenario.base_scenario.{bytes_key} must be a positive integer")
        for digest_key in ("sha256", "allocation_sha256", "deep_space_ledgers_sha256"):
            if not isinstance(base.get(digest_key), str) or not SHA256_RE.match(base[digest_key]):
                errors.append(
                    f"scenario.base_scenario.{digest_key} must be a 64-char lowercase hex digest"
                )

    _check_non_empty_fields(obj, ("disclaimer", "hallmarks_citation"), "scenario", errors)

    seen_sites: set[str] = set()
    for sp, site in _iter_obj_list(
        obj.get("sites"),
        "scenario.sites",
        REQUIRED_SITE_KEYS,
        errors,
        allow_empty=False,
        optional=OPTIONAL_SITE_KEYS,
    ):
        _validate_unique_id(site.get("site_id"), f"{sp}.site_id", seen_sites, errors)
        tier = site.get("tier")
        if tier not in VALID_SITE_TIERS:
            errors.append(f"{sp}.tier must be one of {sorted(VALID_SITE_TIERS)}")
        if not _is_nonneg_number(site.get("gravity_g")):
            errors.append(f"{sp}.gravity_g must be a finite non-negative number")
        _check_non_empty_fields(
            site, ("title", "atmosphere_mode", "resupply_mode", "source_fixture"), sp, errors
        )
        if "boundary_ref" in site and not _is_non_empty_str(site.get("boundary_ref")):
            errors.append(f"{sp}.boundary_ref must be a non-empty string")
        if tier in ("exploratory_deferred", "comparative_transit_ledger") and not _is_non_empty_str(
            site.get("boundary_ref")
        ):
            errors.append(f"{sp}.boundary_ref is required for {tier} sites")

    seen_zones: set[str] = set()
    zone_repos: set[str] = set()
    for zp, zone in _iter_obj_list(
        obj.get("zones"), "scenario.zones", REQUIRED_ZONE_KEYS, errors, allow_empty=False
    ):
        _validate_unique_id(zone.get("zone_id"), f"{zp}.zone_id", seen_zones, errors)
        _check_non_empty_fields(zone, ("title",), zp, errors)
        repos = zone.get("repos")
        if not isinstance(repos, list) or not repos or not all(_is_non_empty_str(r) for r in repos):
            errors.append(f"{zp}.repos must be a non-empty list of repo names")
        else:
            for repo in repos:
                if repo in zone_repos:
                    errors.append(f"repo {repo!r} assigned to multiple zones or duplicated")
                zone_repos.add(repo)

    contributing = _validate_vocab_list(
        obj.get("contributing_repos"), "scenario.contributing_repos", errors, require_sorted=True
    )
    if contributing and zone_repos and contributing != zone_repos:
        errors.append("scenario.contributing_repos must match the union of repos across scenario.zones")

    seen_retired: set[str] = set()
    retired_order: list[str] = []
    for rp, item in _iter_obj_list(
        obj.get("retired_repos"),
        "scenario.retired_repos",
        REQUIRED_RETIRED_REPO_KEYS,
        errors,
        allow_empty=False,
    ):
        repo_name = item.get("repo")
        _validate_unique_id(repo_name, f"{rp}.repo", seen_retired, errors)
        if isinstance(repo_name, str):
            retired_order.append(repo_name)
        zone_id = item.get("zone_id")
        if not _is_non_empty_str(zone_id) or (seen_zones and zone_id not in seen_zones):
            errors.append(f"{rp}.zone_id {zone_id!r} is not declared in scenario.zones")
        _check_non_empty_fields(item, ("retirement_reason",), rp, errors)
        if not _is_safe_repo_relpath(item.get("frozen_settlement_004_contribution_path")):
            errors.append(
                f"{rp}.frozen_settlement_004_contribution_path must be a non-empty repo-relative POSIX path"
            )
        if not _is_pos_int(item.get("frozen_settlement_004_bytes")):
            errors.append(f"{rp}.frozen_settlement_004_bytes must be a positive integer")
        digest = item.get("frozen_settlement_004_sha256")
        if not isinstance(digest, str) or not SHA256_RE.match(digest):
            errors.append(f"{rp}.frozen_settlement_004_sha256 must be a 64-char lowercase hex digest")

    if retired_order and retired_order != sorted(retired_order):
        errors.append("scenario.retired_repos must be sorted by repo")
    if overlap := sorted(seen_retired & contributing):
        errors.append(
            f"scenario.retired_repos must not overlap scenario.contributing_repos: {', '.join(overlap)}"
        )
    if zone_overlap := sorted(seen_retired & zone_repos):
        errors.append(
            f"scenario.retired_repos must not appear in scenario.zones: {', '.join(zone_overlap)}"
        )

    seen_skills: set[str] = set()
    for kp, item in _iter_obj_list(
        obj.get("skills"), "scenario.skills", REQUIRED_SKILL_KEYS, errors, allow_empty=False
    ):
        _validate_unique_id(item.get("skill_id"), f"{kp}.skill_id", seen_skills, errors)
        _check_non_empty_fields(item, ("description",), kp, errors)

    for field in (
        "performer_classes",
        "safety_classes",
        "readiness",
        "statuses",
        "hallmarks",
        "approaches",
        "evidence_levels",
        "evidence_depth_grades",
        "owner_review_statuses",
    ):
        vals = _validate_vocab_list(obj.get(field), f"scenario.{field}", errors)
        if field == "evidence_depth_grades" and vals and vals != set(EVIDENCE_DEPTH_GRADES):
            errors.append(
                "scenario.evidence_depth_grades must match the canonical 7-tier evidence_depth vocabulary"
            )
        if field == "owner_review_statuses" and vals and vals != set(OWNER_REVIEW_STATUSES):
            errors.append(
                "scenario.owner_review_statuses must match the canonical owner_review_status vocabulary"
            )

    if errors and raise_on_error:
        raise ContractError("; ".join(errors), errors=errors)
    return errors


def load_scenario(path: Path) -> tuple[dict[str, Any], str]:
    """Load, strictly validate, and digest a settlement-operations-scenario/3 file."""
    obj, raw = load_strict_json(path)
    errors = validate_scenario(obj, raise_on_error=False)
    if errors:
        raise ContractError(f"invalid scenario {path}: " + "; ".join(errors), errors=errors)
    return obj, sha256_bytes(raw)


def validate_contribution(
    obj: Any,
    scenario: dict[str, Any],
    scenario_sha256: str,
    repo_root: Path | None = None,
    *,
    raise_on_error: bool = True,
) -> list[str]:
    """Validate an operations-contribution/3 object against a scenario.

    Enforces exact schema v3 keys, pinned ``scenario_sha256``, required
    ``evidence_depth`` and ``owner_review_status`` on every ``longevity_link``,
    strict non-overclaiming invariants, and strict live-dependency validation
    (rejecting any ``dependencies[].on_repo`` that is retired, unknown,
    self-referential, or duplicated).

    Returns an empty list on success. On failure, raises ``ContractError`` when
    ``raise_on_error=True`` (the default), or returns the list of error strings
    when ``raise_on_error=False``.
    """
    errors: list[str] = []
    if not isinstance(obj, dict):
        errors.append("contribution root must be a JSON object")
        if raise_on_error:
            raise ContractError("; ".join(errors), errors=errors)
        return errors

    _check_exact_keys(obj, REQUIRED_CONTRIBUTION_KEYS, "contribution", errors)
    if obj.get("schema") != CONTRIBUTION_SCHEMA:
        errors.append(f"schema must be {CONTRIBUTION_SCHEMA!r}")
    if obj.get("scenario_id") != scenario["scenario_id"]:
        errors.append(
            f"scenario_id must match scenario ({scenario['scenario_id']!r}), got {obj.get('scenario_id')!r}"
        )
    if obj.get("scenario_sha256") != scenario_sha256:
        errors.append(
            f"scenario_sha256 mismatch: expected {scenario_sha256}, got {obj.get('scenario_sha256')!r}"
        )

    zone_to_repos = {z["zone_id"]: set(z["repos"]) for z in scenario["zones"]}
    retired_repo_names = {
        r["repo"]
        for r in scenario.get("retired_repos", [])
        if isinstance(r, dict) and isinstance(r.get("repo"), str)
    }
    declared = {
        "repos": set(scenario["contributing_repos"]),
        "zones": set(zone_to_repos.keys()),
        "sites": {s["site_id"] for s in scenario["sites"]},
        "skills": {s["skill_id"] for s in scenario["skills"]},
        "performers": set(scenario["performer_classes"]),
        "safety": set(scenario["safety_classes"]),
        "readiness": set(scenario["readiness"]),
        "statuses": set(scenario["statuses"]),
        "hallmarks": set(scenario["hallmarks"]),
        "approaches": set(scenario["approaches"]),
        "evidence": set(scenario["evidence_levels"]),
        "evidence_depth": set(scenario["evidence_depth_grades"]),
        "owner_review_statuses": set(scenario.get("owner_review_statuses", OWNER_REVIEW_STATUSES)),
    }

    repo, zone_id = obj.get("repo"), obj.get("zone_id")
    if not _is_non_empty_str(repo) or repo not in declared["repos"]:
        if isinstance(repo, str) and repo in retired_repo_names:
            errors.append(f"repo {repo!r} is a retired settlement-004 repo and cannot contribute to {SCENARIO_ID}")
        else:
            errors.append(f"repo {repo!r} is not in scenario.contributing_repos")
    if not _is_non_empty_str(zone_id) or zone_id not in declared["zones"]:
        errors.append(f"zone_id {zone_id!r} is not declared in scenario.zones")
    elif isinstance(repo, str) and repo in declared["repos"] and repo not in zone_to_repos[zone_id]:
        errors.append(f"repo {repo!r} is not listed under scenario zone {zone_id!r}")

    _check_non_empty_fields(obj, ("generated_by", "disclaimer"), "contribution", errors)
    id_prefix = f"{repo}:" if _is_non_empty_str(repo) else None

    seen_tids: set[str] = set()
    for tp, task in _iter_obj_list(obj.get("tasks"), "tasks", REQUIRED_TASK_KEYS, errors):
        _validate_unique_id(task.get("task_id"), f"{tp}.task_id", seen_tids, errors, id_prefix)
        _check_non_empty_fields(task, ("title",), tp, errors)
        _check_in_vocab(task.get("zone_id"), declared["zones"], f"{tp}.zone_id", errors)
        _validate_declared_id_list(task.get("site_ids"), declared["sites"], f"{tp}.site_ids", errors)
        _validate_declared_id_list(
            task.get("required_skills"), declared["skills"], f"{tp}.required_skills", errors
        )
        _check_in_vocab(task.get("safety_class"), declared["safety"], f"{tp}.safety_class", errors)
        _check_hours(task.get("hours_per_week"), f"{tp}.hours_per_week", errors)
        _check_in_vocab(task.get("status"), declared["statuses"], f"{tp}.status", errors)
        _validate_source_ref(task.get("source_ref"), f"{tp}.source_ref", repo_root, errors)
        _validate_declared_id_list(
            task.get("longevity_hallmarks"),
            declared["hallmarks"],
            f"{tp}.longevity_hallmarks",
            errors,
            allow_empty=True,
        )

    seen_cids: set[str] = set()
    for cp, cap in _iter_obj_list(obj.get("capabilities"), "capabilities", REQUIRED_CAPABILITY_KEYS, errors):
        _validate_unique_id(cap.get("capability_id"), f"{cp}.capability_id", seen_cids, errors, id_prefix)
        _check_in_vocab(cap.get("performer_class"), declared["performers"], f"{cp}.performer_class", errors)
        _validate_declared_id_list(cap.get("skills"), declared["skills"], f"{cp}.skills", errors)
        _validate_declared_id_list(cap.get("site_ids"), declared["sites"], f"{cp}.site_ids", errors)
        _check_in_vocab(cap.get("max_safety_class"), declared["safety"], f"{cp}.max_safety_class", errors)
        _check_hours(cap.get("hours_per_week"), f"{cp}.hours_per_week", errors)
        _check_in_vocab(cap.get("readiness"), declared["readiness"], f"{cp}.readiness", errors)
        _check_in_vocab(cap.get("status"), declared["statuses"], f"{cp}.status", errors)
        _validate_source_ref(cap.get("source_ref"), f"{cp}.source_ref", repo_root, errors)

    links = obj.get("longevity_links")
    seen_lids: set[str] = set()
    for lp, link in _iter_obj_list(links, "longevity_links", REQUIRED_LONGEVITY_LINK_KEYS, errors):
        _validate_unique_id(link.get("link_id"), f"{lp}.link_id", seen_lids, errors, id_prefix)
        _validate_declared_id_list(link.get("hallmarks"), declared["hallmarks"], f"{lp}.hallmarks", errors)
        approach = link.get("approach")
        evidence_level = link.get("evidence_level")
        evidence_depth = link.get("evidence_depth")
        owner_review_status = link.get("owner_review_status")
        _check_in_vocab(approach, declared["approaches"], f"{lp}.approach", errors)
        _check_in_vocab(evidence_level, declared["evidence"], f"{lp}.evidence_level", errors)
        _check_in_vocab(evidence_depth, declared["evidence_depth"], f"{lp}.evidence_depth", errors)
        _check_in_vocab(
            owner_review_status,
            declared["owner_review_statuses"],
            f"{lp}.owner_review_status",
            errors,
        )
        _check_non_empty_fields(link, ("description",), lp, errors)
        _validate_source_ref(link.get("source_ref"), f"{lp}.source_ref", repo_root, errors)

        # Strict non-overclaiming invariants
        if evidence_depth == "curriculum_only" and approach != "education_training":
            errors.append(
                f"{lp}: evidence_depth 'curriculum_only' is only allowed when approach is 'education_training'"
            )
        if (
            approach == "education_training"
            and evidence_depth in declared["evidence_depth"]
            and evidence_depth != "curriculum_only"
        ):
            errors.append(
                f"{lp}: approach 'education_training' must use evidence_depth 'curriculum_only', "
                f"got {evidence_depth!r}"
            )
        if evidence_depth == "in_silico_or_synthetic_only" and evidence_level not in (
            "in_silico_model",
            "synthetic_fixture",
        ):
            errors.append(
                f"{lp}: evidence_depth 'in_silico_or_synthetic_only' requires evidence_level "
                f"'in_silico_model' or 'synthetic_fixture', got {evidence_level!r}"
            )
        if evidence_level == "synthetic_fixture" and evidence_depth in EMPIRICAL_EVIDENCE_DEPTHS:
            errors.append(
                f"{lp}: evidence_level 'synthetic_fixture' cannot claim empirical evidence_depth "
                f"{evidence_depth!r}"
            )
        if evidence_level == "in_silico_model" and evidence_depth in HIGH_EMPIRICAL_EVIDENCE_DEPTHS:
            errors.append(
                f"{lp}: evidence_level 'in_silico_model' cannot claim empirical evidence_depth "
                f"{evidence_depth!r}"
            )
        if evidence_depth == "E4_human_or_lifespan" and evidence_level != "literature_evidence_only":
            errors.append(
                f"{lp}: evidence_depth 'E4_human_or_lifespan' requires evidence_level "
                f"'literature_evidence_only', got {evidence_level!r}"
            )
        if (
            evidence_depth in EMPIRICAL_EVIDENCE_DEPTHS
            and owner_review_status == "not_applicable_synthetic_or_curriculum"
        ):
            errors.append(
                f"{lp}: empirical evidence_depth {evidence_depth!r} cannot use owner_review_status "
                "'not_applicable_synthetic_or_curriculum'"
            )

    longevity_note = obj.get("longevity_note")
    if isinstance(links, list) and len(links) == 0:
        if not _is_non_empty_str(longevity_note):
            errors.append("longevity_note must be a non-empty string when longevity_links is empty")
    elif longevity_note is not None and not _is_non_empty_str(longevity_note):
        errors.append("longevity_note must be null or a non-empty string")

    gates = obj.get("gates")
    if not isinstance(gates, list) or not all(_is_non_empty_str(g) for g in gates):
        errors.append("gates must be a list of non-empty strings")

    seen_dep_repos: set[str] = set()
    for dp, dep in _iter_obj_list(obj.get("dependencies"), "dependencies", REQUIRED_DEPENDENCY_KEYS, errors):
        _check_non_empty_fields(dep, ("on_repo", "reason"), dp, errors)
        on_repo = dep.get("on_repo")
        if _is_non_empty_str(on_repo):
            if on_repo in retired_repo_names:
                errors.append(
                    f"{dp}.on_repo {on_repo!r} refers to a retired settlement-004 repo "
                    "and is not in scenario.contributing_repos"
                )
            elif on_repo not in declared["repos"]:
                errors.append(f"{dp}.on_repo {on_repo!r} is not in scenario.contributing_repos")
            if isinstance(repo, str) and on_repo == repo:
                errors.append(f"{dp}.on_repo {on_repo!r} must not reference self")
            if on_repo in seen_dep_repos:
                errors.append(f"dependencies contains duplicate on_repo {on_repo!r}")
            seen_dep_repos.add(on_repo)

    if errors and raise_on_error:
        raise ContractError("; ".join(errors), errors=errors)
    return errors


def load_contribution(
    path: Path,
    scenario: dict[str, Any],
    scenario_sha256: str,
    repo_root: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Load, strictly validate, and digest an operations-contribution/3 file."""
    obj, raw = load_strict_json(path)
    errors = validate_contribution(
        obj, scenario, scenario_sha256, repo_root=repo_root, raise_on_error=False
    )
    if errors:
        raise ContractError(f"invalid contribution {path}: " + "; ".join(errors), errors=errors)
    return obj, sha256_bytes(raw)


def build_scenario(
    base_scenario_path: Path = DEFAULT_BASE_SCENARIO_PATH,
    base_allocation_path: Path = DEFAULT_BASE_ALLOCATION_PATH,
    base_ledgers_path: Path = DEFAULT_BASE_LEDGERS_PATH,
    base_contributions_dir: Path = DEFAULT_BASE_CONTRIBUTIONS_DIR,
) -> dict[str, Any]:
    """Build the canonical settlement-005 scenario object from frozen settlement-004 inputs."""
    base_obj, base_raw = load_strict_json(base_scenario_path)
    if not isinstance(base_obj, dict) or base_obj.get("scenario_id") != "settlement-004":
        raise ContractError(f"expected settlement-004 base scenario at {base_scenario_path}")
    alloc_obj, alloc_raw = load_strict_json(base_allocation_path)
    if not isinstance(alloc_obj, dict) or alloc_obj.get("scenario_id") != "settlement-004":
        raise ContractError(f"expected settlement-004 allocation at {base_allocation_path}")
    ledgers_obj, ledgers_raw = load_strict_json(base_ledgers_path)
    if not isinstance(ledgers_obj, dict):
        raise ContractError(f"expected JSON object for deep-space ledgers at {base_ledgers_path}")

    base_zone_by_repo = {
        repo_name: zone["zone_id"]
        for zone in base_obj["zones"]
        for repo_name in zone["repos"]
    }
    retired_set = set(RETIRED_REPOS)
    expected_active = set(base_obj["contributing_repos"]) - retired_set
    if expected_active != set(CONTRIBUTING_REPOS):
        raise ContractError(
            "CONTRIBUTING_REPOS does not match settlement-004 contributing_repos minus RETIRED_REPOS"
        )

    retired_entries: list[dict[str, Any]] = []
    for repo_name, expected_zone, rel_path in RETIRED_REPO_SPECS:
        if base_zone_by_repo.get(repo_name) != expected_zone:
            raise ContractError(
                f"retired repo {repo_name!r} expected in settlement-004 zone {expected_zone!r}, "
                f"found {base_zone_by_repo.get(repo_name)!r}"
            )
        frozen_path = base_contributions_dir / f"{repo_name}.json"
        if not frozen_path.is_file():
            raise ContractError(f"missing frozen settlement-004 contribution: {frozen_path}")
        frozen_obj, frozen_raw = load_strict_json(frozen_path)
        if not isinstance(frozen_obj, dict) or frozen_obj.get("repo") != repo_name:
            raise ContractError(f"frozen contribution repo mismatch in {frozen_path}")
        retired_entries.append({
            "repo": repo_name,
            "zone_id": expected_zone,
            "retirement_reason": RETIREMENT_REASON,
            "frozen_settlement_004_contribution_path": rel_path,
            "frozen_settlement_004_bytes": len(frozen_raw),
            "frozen_settlement_004_sha256": sha256_bytes(frozen_raw),
        })

    sites = [dict(site) for site in base_obj["sites"]]
    zones: list[dict[str, Any]] = []
    for zone in base_obj["zones"]:
        active_repos = [r for r in zone["repos"] if r not in retired_set]
        if not active_repos:
            raise ContractError(f"zone {zone['zone_id']!r} has zero active repos after pruning")
        zones.append({"zone_id": zone["zone_id"], "title": zone["title"], "repos": active_repos})

    scenario: dict[str, Any] = {
        "schema": SCENARIO_SCHEMA,
        "scenario_id": SCENARIO_ID,
        "horizon": EXPECTED_HORIZON,
        "base_scenario": {
            "scenario_id": base_obj["scenario_id"],
            "scenario_path": "examples/settlement-004/scenario.json",
            "scenario_bytes": len(base_raw),
            "sha256": sha256_bytes(base_raw),
            "allocation_path": "examples/settlement-004/allocation/allocation.json",
            "allocation_bytes": len(alloc_raw),
            "allocation_sha256": sha256_bytes(alloc_raw),
            "deep_space_ledgers_path": "examples/settlement-004/deep-space-ship-ledgers-v2.json",
            "deep_space_ledgers_bytes": len(ledgers_raw),
            "deep_space_ledgers_sha256": sha256_bytes(ledgers_raw),
        },
        "disclaimer": SCENARIO_DISCLAIMER,
        "hallmarks_citation": HALLMARKS_CITATION,
        "sites": sites,
        "zones": zones,
        "contributing_repos": list(CONTRIBUTING_REPOS),
        "retired_repos": retired_entries,
        "performer_classes": list(PERFORMER_CLASSES),
        "skills": [{"skill_id": sid, "description": desc} for sid, desc in SKILLS_VOCAB],
        "safety_classes": list(SAFETY_CLASSES),
        "readiness": list(READINESS_LEVELS),
        "statuses": list(STATUS_VALUES),
        "hallmarks": list(HALLMARKS_VOCAB),
        "approaches": list(APPROACHES_VOCAB),
        "evidence_levels": list(EVIDENCE_LEVELS),
        "evidence_depth_grades": list(EVIDENCE_DEPTH_GRADES),
        "owner_review_statuses": list(OWNER_REVIEW_STATUSES),
    }
    validate_scenario(scenario, raise_on_error=True)
    return scenario


def build_habitat_contribution(
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    base_balance_path: Path = DEFAULT_BASE_BALANCE_PATH,
) -> dict[str, Any]:
    """Build habitat-resource-sandbox's operations-contribution/3 object."""
    scenario, scenario_sha = load_scenario(scenario_path)
    balance, _ = load_strict_json(base_balance_path)
    if not isinstance(balance, dict) or not isinstance(balance.get("sites"), dict):
        raise ContractError(f"invalid settlement-002 balance ledger: {base_balance_path}")

    all_skills = sorted(s["skill_id"] for s in scenario["skills"])
    crewed_s2 = (
        "earth-subsurface",
        "moon-subsurface",
        "mars-subsurface",
        "earth-underwater",
        "orbital-station",
        "sky-island",
    )

    def _crew_cap(site_id: str, hours: str, src: str) -> dict[str, Any]:
        return {
            "capability_id": f"habitat-resource-sandbox:crew-{site_id}",
            "performer_class": "crew",
            "skills": list(all_skills),
            "site_ids": [site_id],
            "max_safety_class": "S3_crew_judgement_only",
            "hours_per_week": hours,
            "readiness": "R0",
            "status": "declared_assumption",
            "source_ref": src,
        }

    s2_bal_ref = "examples/settlement-002/balance/multisite-balance.json"
    v2_ship_ref = "examples/settlement-004/deep-space-ship-ledgers-v2.json"
    s5_scen_ref = "examples/settlement-005/scenario.json"
    capabilities = []
    for site_id in crewed_s2:
        try:
            net_day = balance["sites"][site_id]["resources"]["crew_hours_per_day"]["net"]
        except (KeyError, TypeError) as exc:
            raise ContractError(f"missing crew_hours_per_day.net for {site_id!r}") from exc
        capabilities.append(
            _crew_cap(site_id, fmt_decimal(Decimal(str(net_day)) * Decimal(7)), s2_bal_ref)
        )
    capabilities.extend([
        _crew_cap("satellite-platform", "0", s2_bal_ref),
        _crew_cap("earth-surface-rural-florida", "80", s5_scen_ref),
        _crew_cap("deep-space-ship", "144", v2_ship_ref),
    ])

    crewed = sorted(crewed_s2)
    task_specs = (
        (
            "scrubber-filter-swap",
            "CO2 scrubber canister and air-loop filter swap",
            crewed,
            ["machine_maintenance", "manipulation_general"],
            "S1_supervised_low_risk",
            "6",
            "air.py",
        ),
        (
            "atmosphere-leak-inspection",
            "Pressurized cabin seal and atmosphere leak inspection",
            crewed,
            ["instrument_operation"],
            "S2_human_in_loop",
            "4",
            "air.py",
        ),
        (
            "water-loop-maintenance",
            "Wastewater recovery and potable water-loop maintenance",
            crewed,
            ["liquid_handling", "machine_maintenance"],
            "S2_human_in_loop",
            "6",
            "recycling.py",
        ),
        (
            "thermal-loop-servicing",
            "Heat-rejection loop pump and exchanger servicing",
            crewed,
            ["instrument_operation", "machine_maintenance"],
            "S2_human_in_loop",
            "4",
            "thermal.py",
        ),
        (
            "orbital-eva-utility-inspection",
            "Microgravity external utility and radiator EVA servicing inspection",
            ["orbital-station", "satellite-platform"],
            ["eva_microgravity_servicing"],
            "S2_human_in_loop",
            "3",
            "maintenance.py",
        ),
        (
            "deep-space-radiator-and-phase-separator-inspection",
            "Deep-space radiator thermal-sink and two-phase separator inspection",
            ["deep-space-ship"],
            ["instrument_operation"],
            "S2_human_in_loop",
            "4",
            v2_ship_ref,
        ),
        (
            "deep-space-ventilation-and-water-loop-servicing",
            "Deep-space forced cabin ventilation and closed water-loop servicing",
            ["deep-space-ship"],
            ["liquid_handling", "machine_maintenance"],
            "S2_human_in_loop",
            "6",
            v2_ship_ref,
        ),
        (
            "deep-space-hull-radiator-eva-check",
            "Deep-space external hull, shielding, and radiator EVA inspection",
            ["deep-space-ship"],
            ["eva_microgravity_servicing"],
            "S2_human_in_loop",
            "3",
            v2_ship_ref,
        ),
    )
    tasks = [
        {
            "task_id": f"habitat-resource-sandbox:{slug}",
            "title": title,
            "zone_id": "life-support",
            "site_ids": list(sites),
            "required_skills": list(skills),
            "safety_class": safety,
            "hours_per_week": hours,
            "status": "declared_assumption",
            "source_ref": src,
            "longevity_hallmarks": [],
        }
        for slug, title, sites, skills, safety, hours, src in task_specs
    ]

    contribution = canonicalize_contribution({
        "schema": CONTRIBUTION_SCHEMA,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "repo": "habitat-resource-sandbox",
        "zone_id": "life-support",
        "generated_by": (
            "python3 -B settlement_005_contract.py emit-hub-contribution "
            "--out examples/settlement-005/contributions/habitat-resource-sandbox.json"
        ),
        "disclaimer": (
            "AI-assisted personal hobby and learning operations contribution for "
            "habitat-resource-sandbox (settlement-005, 14-repo active portfolio). "
            "All crew capacities and life-support task hours—including comparative "
            "5/5 ledger deep-space-ship transit tasks—are synthetic and illustrative "
            "(R0 declared assumptions). BG-001..015 remain UNRESOLVED, sustainability "
            "remains not_assessed, physical_flight_ready remains false, and "
            "habitability_assessed remains false. No flight, physical, life-support, "
            "habitation, clinical, wet-lab, fabrication, or construction readiness "
            "is claimed."
        ),
        "tasks": tasks,
        "capabilities": capabilities,
        "longevity_links": [],
        "longevity_note": (
            "habitat-resource-sandbox models synthetic life-support, power, water, "
            "atmosphere, thermal, maintenance, and comparative deep-space physical "
            "ledgers rather than biological aging hallmarks directly; longevity "
            "evidence links with evidence_depth grades and owner_review_status "
            "annotations are authored in the active bio-lab, gene-editing-evidence, "
            "medical-research, neonatal-support-research, and training-center "
            "repositories."
        ),
        "gates": [
            "BG-001..015 remain UNRESOLVED (human authority required; constructionBlocked=true, nonHabitable=true).",
            "Sustainability remains not_assessed across all 9 settlement-005 sites.",
            "deep-space-ship remains in comparative_transit_ledger operations bookkeeping via frozen 5/5 synthetic ledgers in examples/settlement-004/deep-space-ship-ledgers-v2.json, with physical_flight_ready=false and habitability_assessed=false.",
            "All 6 pruned settlement-004 repositories are recorded read-only in scenario.retired_repos; live dependencies are restricted strictly to the 14 active contributing_repos.",
            "All crew capacities and life-support task hours are synthetic illustrative R0 assumptions; no flight, physical, habitation, clinical, wet-lab, fabrication, or construction readiness is claimed.",
            "Owner review and approval of synthetic settlement-005 operations scenario and habitat contribution pending (AI-assisted personal hobby and learning prototype).",
        ],
        "dependencies": [
            {
                "on_repo": "humanoid-robotics",
                "reason": "Supervised robotic assistance for routine S1/S2 life-support filter swaps and maintenance tasks.",
            },
            {
                "on_repo": "open-construction-equipment",
                "reason": "Fabrication-bay spares machining, welding, and heavy equipment maintenance support.",
            },
            {
                "on_repo": "rural-florida-agriculture",
                "reason": "Rural Florida surface farm field-site water-loop, irrigation, and food-supply alignment.",
            },
            {
                "on_repo": "uniStemCourseSimulators",
                "reason": "Operator life-support, maintenance, and safety training simulations across habitat sites.",
            },
        ],
    })
    validate_contribution(contribution, scenario, scenario_sha, raise_on_error=True)
    return contribution


build_hub_contribution = build_habitat_contribution


def _write_json_out(out_path: Path, obj: Any) -> int:
    try:
        _check_safe_output_path(out_path)
        payload = canonical_json_bytes(obj)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Wrote {out_path} ({len(payload)} bytes, sha256={sha256_bytes(payload)})")
    return 0


def _cmd_validate_scenario(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        obj, raw = load_strict_json(path)
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    errors = validate_scenario(obj, raise_on_error=False)
    if errors:
        print(f"INVALID: {path}", file=sys.stderr)
        for err in errors:
            print(f"- {err}", file=sys.stderr)
        return 2
    print(
        f"OK: {path} (scenario_id={obj['scenario_id']}, schema={obj['schema']}, "
        f"sites={len(obj['sites'])}, zones={len(obj['zones'])}, "
        f"repos={len(obj['contributing_repos'])}, retired={len(obj['retired_repos'])}, "
        f"bytes={len(raw)}, sha256={sha256_bytes(raw)})"
    )
    return 0


def _cmd_validate_contribution(args: argparse.Namespace) -> int:
    try:
        scenario, scenario_sha = load_scenario(Path(args.scenario))
        obj, _ = load_strict_json(Path(args.file))
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    repo_root = Path(args.repo_root) if args.repo_root else None
    errors = validate_contribution(
        obj, scenario, scenario_sha, repo_root=repo_root, raise_on_error=False
    )
    if errors:
        print(f"INVALID: {args.file}", file=sys.stderr)
        for err in errors:
            print(f"- {err}", file=sys.stderr)
        return 2
    print(
        f"OK: {args.file} (repo={obj['repo']}, zone={obj['zone_id']}, "
        f"tasks={len(obj['tasks'])}, capabilities={len(obj['capabilities'])}, "
        f"longevity_links={len(obj['longevity_links'])}, dependencies={len(obj['dependencies'])})"
    )
    return 0


def _cmd_emit_scenario(args: argparse.Namespace) -> int:
    try:
        return _write_json_out(
            Path(args.out),
            build_scenario(
                Path(args.base_scenario),
                Path(args.base_allocation),
                Path(args.base_ledgers),
                Path(args.base_contributions_dir),
            ),
        )
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _cmd_emit_hub_contribution(args: argparse.Namespace) -> int:
    try:
        return _write_json_out(
            Path(args.out),
            build_habitat_contribution(Path(args.scenario), Path(args.base_balance)),
        )
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _verify_pinned_file(
    repo_root: Path, rel_path: str, expected_bytes: int, expected_sha: str, label: str
) -> str | None:
    target = repo_root / rel_path
    if not target.is_file():
        return f"missing pinned {label}: {rel_path}"
    raw = target.read_bytes()
    if len(raw) != expected_bytes:
        return f"pinned {label} byte mismatch for {rel_path}: expected {expected_bytes}, got {len(raw)}"
    actual_sha = sha256_bytes(raw)
    if actual_sha != expected_sha:
        return f"pinned {label} sha256 mismatch for {rel_path}: expected {expected_sha}, got {actual_sha}"
    return None


def _cmd_check(args: argparse.Namespace) -> int:
    scenario_path, habitat_path = Path(args.scenario), Path(args.habitat_out)
    base_scen = Path(args.base_scenario)
    base_alloc = Path(args.base_allocation)
    base_ledgers = Path(args.base_ledgers)
    base_contrib_dir = Path(args.base_contributions_dir)
    base_bal, repo_root = Path(args.base_balance), Path(args.repo_root)
    try:
        rebuilt_scenario_bytes = canonical_json_bytes(
            build_scenario(base_scen, base_alloc, base_ledgers, base_contrib_dir)
        )
        scenario, scenario_sha = load_scenario(scenario_path)
        committed_scenario_bytes = scenario_path.read_bytes()
        rebuilt_habitat_bytes = canonical_json_bytes(
            build_habitat_contribution(scenario_path, base_bal)
        )
        committed_obj, committed_habitat_bytes = load_strict_json(habitat_path)
    except (OSError, ContractError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if rebuilt_scenario_bytes != committed_scenario_bytes:
        print(
            f"DRIFT: {scenario_path} differs from re-emitted bytes "
            f"(committed={scenario_sha}, rebuilt={sha256_bytes(rebuilt_scenario_bytes)})",
            file=sys.stderr,
        )
        return 2
    if rebuilt_habitat_bytes != committed_habitat_bytes:
        print(
            f"DRIFT: {habitat_path} differs from re-emitted bytes "
            f"(committed={sha256_bytes(committed_habitat_bytes)}, "
            f"rebuilt={sha256_bytes(rebuilt_habitat_bytes)})",
            file=sys.stderr,
        )
        return 2

    pin_errors: list[str] = []
    base = scenario["base_scenario"]
    for label, pkey, bkey, skey in (
        ("base_scenario.scenario", "scenario_path", "scenario_bytes", "sha256"),
        ("base_scenario.allocation", "allocation_path", "allocation_bytes", "allocation_sha256"),
        (
            "base_scenario.deep_space_ledgers",
            "deep_space_ledgers_path",
            "deep_space_ledgers_bytes",
            "deep_space_ledgers_sha256",
        ),
    ):
        if err := _verify_pinned_file(repo_root, base[pkey], base[bkey], base[skey], label):
            pin_errors.append(err)
    for retired in scenario["retired_repos"]:
        if err := _verify_pinned_file(
            repo_root,
            retired["frozen_settlement_004_contribution_path"],
            retired["frozen_settlement_004_bytes"],
            retired["frozen_settlement_004_sha256"],
            f"retired_repos[{retired['repo']}]",
        ):
            pin_errors.append(err)
    if pin_errors:
        print("PIN ERROR:", file=sys.stderr)
        for err in pin_errors:
            print(f"- {err}", file=sys.stderr)
        return 2

    errors = validate_contribution(
        committed_obj, scenario, scenario_sha, repo_root=repo_root, raise_on_error=False
    )
    if errors:
        print(f"INVALID: {habitat_path}", file=sys.stderr)
        for err in errors:
            print(f"- {err}", file=sys.stderr)
        return 2
    print(
        f"OK: scenario={scenario_sha[:12]} ({len(scenario['sites'])} sites, "
        f"{len(scenario['contributing_repos'])} repos, {len(scenario['retired_repos'])} retired, "
        f"{len(committed_scenario_bytes)} bytes), "
        f"habitat={sha256_bytes(committed_habitat_bytes)[:12]} ({len(committed_habitat_bytes)} bytes)"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the settlement-005 CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Validate settlement-005 operations & longevity scenarios/contributions and emit hub fixtures."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_vscen = sub.add_parser(
        "validate-scenario", help="Validate one settlement-operations-scenario/3 file."
    )
    p_vscen.add_argument("file", nargs="?", default=str(DEFAULT_SCENARIO_PATH))
    p_vscen.set_defaults(func=_cmd_validate_scenario)

    p_val = sub.add_parser(
        "validate-contribution", help="Validate one operations-contribution/3 file."
    )
    p_val.add_argument("file")
    p_val.add_argument("--scenario", default=str(DEFAULT_SCENARIO_PATH))
    p_val.add_argument("--repo-root", default=None)
    p_val.set_defaults(func=_cmd_validate_contribution)

    p_scen = sub.add_parser("emit-scenario", help="Emit canonical settlement-005 scenario JSON.")
    p_scen.add_argument("--out", default=str(DEFAULT_SCENARIO_PATH))
    p_scen.add_argument("--base-scenario", default=str(DEFAULT_BASE_SCENARIO_PATH))
    p_scen.add_argument("--base-allocation", default=str(DEFAULT_BASE_ALLOCATION_PATH))
    p_scen.add_argument("--base-ledgers", default=str(DEFAULT_BASE_LEDGERS_PATH))
    p_scen.add_argument("--base-contributions-dir", default=str(DEFAULT_BASE_CONTRIBUTIONS_DIR))
    p_scen.set_defaults(func=_cmd_emit_scenario)

    p_emit = sub.add_parser(
        "emit-hub-contribution",
        aliases=["emit-habitat"],
        help="Emit habitat-resource-sandbox operations-contribution/3 JSON.",
    )
    p_emit.add_argument("--out", default=str(DEFAULT_HABITAT_OUT_PATH))
    p_emit.add_argument("--scenario", default=str(DEFAULT_SCENARIO_PATH))
    p_emit.add_argument("--base-balance", default=str(DEFAULT_BASE_BALANCE_PATH))
    p_emit.set_defaults(func=_cmd_emit_hub_contribution)

    p_chk = sub.add_parser(
        "check",
        help="Verify byte-exact scenario & hub contribution, pinned base/retired files, and source_refs.",
    )
    p_chk.add_argument("--scenario", default=str(DEFAULT_SCENARIO_PATH))
    p_chk.add_argument("--base-scenario", default=str(DEFAULT_BASE_SCENARIO_PATH))
    p_chk.add_argument("--base-allocation", default=str(DEFAULT_BASE_ALLOCATION_PATH))
    p_chk.add_argument("--base-ledgers", default=str(DEFAULT_BASE_LEDGERS_PATH))
    p_chk.add_argument("--base-contributions-dir", default=str(DEFAULT_BASE_CONTRIBUTIONS_DIR))
    p_chk.add_argument("--base-balance", default=str(DEFAULT_BASE_BALANCE_PATH))
    p_chk.add_argument("--habitat-out", default=str(DEFAULT_HABITAT_OUT_PATH))
    p_chk.add_argument("--repo-root", default=str(REPO_ROOT))
    p_chk.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

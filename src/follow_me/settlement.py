"""Sortie-to-settlement telemetry summary and settlement-001 contribution emitter.

AI-assisted personal hobby and learning module. All quantities are synthetic
and illustrative: no hardware has been built, no flight has occurred, and no
flight safety, regulatory approval, or hardware readiness is claimed.
``BG-001..015`` remain UNRESOLVED and ``sustainability`` remains ``not_assessed``.

Usage:
  PYTHONPATH=src python3 -B -m follow_me.settlement telemetry
  PYTHONPATH=src python3 -B -m follow_me.settlement telemetry --gpx examples/farm-screenhouse-yard-survey.gpx
  PYTHONPATH=src python3 -B -m follow_me.settlement emit --out examples/settlement-001/contribution.json
  PYTHONPATH=src python3 -B -m follow_me.settlement check examples/settlement-001/contribution.json
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Sequence

from follow_me import bom, recording, replay as replay_mod, survey_receipt


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCENARIO_PATH = ROOT / "examples" / "settlement-001" / "scenario.json"
DEFAULT_CONTRIBUTION_PATH = ROOT / "examples" / "settlement-001" / "contribution.json"
DEFAULT_REPLAY_PATH = ROOT / "examples" / "replay.example.json"
DEFAULT_CATALOG_PATH = ROOT / "bom" / "catalog.json"

SCENARIO_SCHEMA = "settlement-scenario/1"
CONTRIBUTION_SCHEMA = "settlement-contribution/1"
TELEMETRY_SCHEMA = "follow-me-sortie-settlement-telemetry/1"

EXPECTED_SCENARIO_ID = "settlement-001"
EXPECTED_SCENARIO_SHA256 = (
    "7f0afd3e4553a3ba2560fba8256aba6ba68c4c8fb0c75b495e51cb2317f73e00"
)
REPO_NAME = "follow-me-drone-agent"
ZONE_ID = "drone-ops"

DEFAULT_FLEET_FIXTURES: tuple[str, ...] = tuple(survey_receipt.FIXTURES.keys())
DEFAULT_GENERATED_BY = (
    "PYTHONPATH=src python3 -B -m follow_me.settlement emit "
    "--out examples/settlement-001/contribution.json"
)

BATTERY_ITEM_ID = "battery_4s1500"
CHARGER_ITEM_ID = "charger_4s_balance"
_BATTERY_SPEC_RE = re.compile(r"\b(\d+)S\s+(\d+)\s*mAh\b", re.IGNORECASE)

DEFAULT_NOMINAL_CELL_V = Decimal("3.7")
DEFAULT_USABLE_DISCHARGE_FRACTION = Decimal("0.80")
DEFAULT_REFERENCE_FLIGHT_MIN_PER_PACK = Decimal("10.0")
DEFAULT_CHARGER_EFFICIENCY = Decimal("0.85")
DEFAULT_PREFLIGHT_MIN_PER_SORTIE = Decimal("6.0")

REQUIRED_CONTRIBUTION_KEYS = frozenset(
    {
        "schema",
        "scenario_id",
        "scenario_sha256",
        "repo",
        "zone_id",
        "site",
        "synthetic",
        "resources",
        "services",
        "dependencies",
        "gates",
        "generated_by",
    }
)
REQUIRED_RESOURCE_KEYS = frozenset(
    {"resource", "direction", "value", "status", "basis", "source_ref"}
)
REQUIRED_SERVICE_KEYS = frozenset(
    {"service_id", "direction", "counterpart_zone", "status", "description"}
)
REQUIRED_DEPENDENCY_KEYS = frozenset({"on_repo", "reason"})

VALID_DIRECTIONS = frozenset({"demand", "supply"})
VALID_RESOURCE_STATUSES = frozenset({"derived", "declared_assumption", "not_assessed"})
VALID_SERVICE_DIRECTIONS = frozenset({"provides", "needs"})
VALID_SERVICE_STATUSES = frozenset(
    {"derived", "declared_assumption", "not_assessed", "evidence_only", "planned"}
)
EXTENSION_SERVICE_RE = re.compile(r"^x_[a-z0-9]+(?:_[a-z0-9]+)*$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SettlementError(ValueError):
    """Raised when settlement inputs, telemetry, or contributions fail validation."""


def canonical_json_bytes(obj: Any) -> bytes:
    """Return canonical UTF-8 LF JSON bytes with sorted keys and 2-space indent."""
    text = (
        json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        + "\n"
    )
    return text.encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SettlementError(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise SettlementError(f"non-finite JSON constant not allowed: {token}")


def load_strict_json(path: Path) -> tuple[Any, bytes]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SettlementError(f"{path}: invalid UTF-8: {exc}") from exc
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise SettlementError(f"{path}: invalid JSON: {exc}") from exc
    return parsed, raw


def _check_safe_output_path(path: Path) -> None:
    if path.is_symlink():
        raise SettlementError(f"refusing to write through symlink: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise SettlementError(f"refusing to write under symlink parent: {parent}")


def _to_decimal(value: int | float | str | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise SettlementError(f"non-finite Decimal value: {value}")
        return value
    if isinstance(value, bool):
        raise SettlementError("boolean is not a valid numeric quantity")
    if isinstance(value, float) and not math.isfinite(value):
        raise SettlementError(f"non-finite float value: {value}")
    return Decimal(str(value))


def _round_dec(value: Decimal, places: int = 6) -> float:
    quant = Decimal(1).scaleb(-places)
    return float(value.quantize(quant, rounding=ROUND_HALF_UP))


def _is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_valid_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def load_scenario(
    path: Path = DEFAULT_SCENARIO_PATH,
    *,
    require_pinned: bool = True,
) -> tuple[dict[str, Any], str]:
    """Load and validate a vendored settlement-scenario/1 JSON file."""
    obj, raw = load_strict_json(path)
    if not isinstance(obj, dict):
        raise SettlementError(f"{path}: scenario root must be a JSON object")
    if obj.get("schema") != SCENARIO_SCHEMA:
        raise SettlementError(
            f"{path}: scenario.schema must be {SCENARIO_SCHEMA!r}, got {obj.get('schema')!r}"
        )
    if obj.get("synthetic") is not True:
        raise SettlementError(f"{path}: scenario.synthetic must be true")
    for key in ("scenario_id", "default_site", "sites", "resources", "zones", "services"):
        if key not in obj:
            raise SettlementError(f"{path}: scenario missing required key {key!r}")
    sha = sha256_bytes(raw)
    if require_pinned:
        if obj.get("scenario_id") != EXPECTED_SCENARIO_ID:
            raise SettlementError(
                f"{path}: scenario_id mismatch: expected {EXPECTED_SCENARIO_ID!r}, "
                f"got {obj.get('scenario_id')!r}"
            )
        if sha != EXPECTED_SCENARIO_SHA256:
            raise SettlementError(
                f"{path}: scenario SHA-256 mismatch: expected {EXPECTED_SCENARIO_SHA256}, "
                f"got {sha}"
            )
    return obj, sha


@dataclass(frozen=True)
class BatteryChargeModel:
    """Battery pack rating parsed from bom/catalog.json plus explicit charging assumptions.

    Only ``cells_series`` and ``capacity_mah`` come from ``bom/catalog.json``
    (item ``battery_4s1500``). Discharge reserve, reference flight endurance per
    pack, and balance-charger efficiency are illustrative placeholders because
    no bench thrust-stand or flight power measurements exist yet.
    """

    item_id: str
    item_name: str
    charger_item_id: str
    cells_series: int
    capacity_mah: int
    nominal_cell_v: Decimal = DEFAULT_NOMINAL_CELL_V
    usable_discharge_fraction: Decimal = DEFAULT_USABLE_DISCHARGE_FRACTION
    reference_flight_min_per_pack: Decimal = DEFAULT_REFERENCE_FLIGHT_MIN_PER_PACK
    charger_efficiency: Decimal = DEFAULT_CHARGER_EFFICIENCY
    source_ref: str = "bom/catalog.json"

    def __post_init__(self) -> None:
        if self.cells_series <= 0 or self.capacity_mah <= 0:
            raise SettlementError("battery cells_series and capacity_mah must be positive")
        if self.nominal_cell_v <= 0:
            raise SettlementError("nominal_cell_v must be positive")
        if not (Decimal(0) < self.usable_discharge_fraction <= Decimal(1)):
            raise SettlementError("usable_discharge_fraction must be in (0, 1]")
        if self.reference_flight_min_per_pack <= 0:
            raise SettlementError("reference_flight_min_per_pack must be positive")
        if not (Decimal(0) < self.charger_efficiency <= Decimal(1)):
            raise SettlementError("charger_efficiency must be in (0, 1]")

    @property
    def nominal_voltage_v(self) -> Decimal:
        return Decimal(self.cells_series) * self.nominal_cell_v

    @property
    def nominal_energy_wh(self) -> Decimal:
        return self.nominal_voltage_v * (Decimal(self.capacity_mah) / Decimal(1000))

    @property
    def usable_energy_wh(self) -> Decimal:
        return self.nominal_energy_wh * self.usable_discharge_fraction

    @property
    def mean_flight_power_w(self) -> Decimal:
        return self.usable_energy_wh / (self.reference_flight_min_per_pack / Decimal(60))

    def estimate_for_duration_s(
        self, duration_s: Decimal
    ) -> tuple[Decimal, Decimal, Decimal]:
        """Return ``(pack_fraction, flight_energy_wh, charge_energy_wh)`` for ``duration_s``."""
        if duration_s < 0:
            raise SettlementError("sortie duration_s must be non-negative")
        duration_min = duration_s / Decimal(60)
        pack_fraction = duration_min / self.reference_flight_min_per_pack
        flight_energy_wh = self.usable_energy_wh * pack_fraction
        charge_energy_wh = flight_energy_wh / self.charger_efficiency
        return pack_fraction, flight_energy_wh, charge_energy_wh

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "item_name": self.item_name,
            "charger_item_id": self.charger_item_id,
            "source_ref": self.source_ref,
            "cells_series": self.cells_series,
            "capacity_mah": self.capacity_mah,
            "nominal_cell_v": _round_dec(self.nominal_cell_v, 3),
            "nominal_voltage_v": _round_dec(self.nominal_voltage_v, 3),
            "nominal_energy_wh": _round_dec(self.nominal_energy_wh, 4),
            "usable_discharge_fraction": _round_dec(self.usable_discharge_fraction, 4),
            "usable_energy_wh": _round_dec(self.usable_energy_wh, 4),
            "reference_flight_min_per_pack": _round_dec(
                self.reference_flight_min_per_pack, 3
            ),
            "mean_flight_power_w": _round_dec(self.mean_flight_power_w, 3),
            "charger_efficiency": _round_dec(self.charger_efficiency, 4),
            "measured_hardware_power": False,
        }


def load_battery_model(
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    *,
    battery_item_id: str = BATTERY_ITEM_ID,
    charger_item_id: str = CHARGER_ITEM_ID,
    nominal_cell_v: Decimal = DEFAULT_NOMINAL_CELL_V,
    usable_discharge_fraction: Decimal = DEFAULT_USABLE_DISCHARGE_FRACTION,
    reference_flight_min_per_pack: Decimal = DEFAULT_REFERENCE_FLIGHT_MIN_PER_PACK,
    charger_efficiency: Decimal = DEFAULT_CHARGER_EFFICIENCY,
) -> BatteryChargeModel:
    """Load battery pack parameters from ``bom/catalog.json``."""
    catalog = bom.load_catalog(catalog_path)
    if battery_item_id not in catalog:
        raise SettlementError(f"{catalog_path}: missing battery item {battery_item_id!r}")
    if charger_item_id not in catalog:
        raise SettlementError(f"{catalog_path}: missing charger item {charger_item_id!r}")
    item = catalog[battery_item_id]
    match = _BATTERY_SPEC_RE.search(item.name)
    if not match:
        raise SettlementError(
            f"{catalog_path}: cannot parse cells/capacity from {battery_item_id!r}: {item.name!r}"
        )
    cells_series = int(match.group(1))
    capacity_mah = int(match.group(2))
    return BatteryChargeModel(
        item_id=item.id,
        item_name=item.name,
        charger_item_id=charger_item_id,
        cells_series=cells_series,
        capacity_mah=capacity_mah,
        nominal_cell_v=nominal_cell_v,
        usable_discharge_fraction=usable_discharge_fraction,
        reference_flight_min_per_pack=reference_flight_min_per_pack,
        charger_efficiency=charger_efficiency,
        source_ref="bom/catalog.json",
    )


@dataclass(frozen=True)
class SortieTelemetry:
    """Privacy-reduced, aggregate telemetry summary for one GPX or replay sortie."""

    sortie_id: str
    source_kind: str
    source_ref: str
    domain_target: str
    waypoints: int
    skipped_points: int
    duration_s: Decimal
    track_length_m: Decimal
    east_span_m: Decimal
    north_span_m: Decimal
    track_span_m: Decimal
    max_radius_m: Decimal
    mean_ground_speed_mps: Decimal
    max_inter_fix_gap_s: Decimal
    has_unlocated_skips: bool
    outage_count: int
    missing_estimate_ticks: int
    pack_fraction_per_sortie: Decimal
    flight_energy_wh_per_sortie: Decimal
    charge_energy_wh_per_sortie: Decimal
    sorties_per_day: int

    @property
    def duration_min(self) -> Decimal:
        return self.duration_s / Decimal(60)

    @property
    def charge_energy_kwh_per_sortie(self) -> Decimal:
        return self.charge_energy_wh_per_sortie / Decimal(1000)

    @property
    def daily_duration_s(self) -> Decimal:
        return self.duration_s * Decimal(self.sorties_per_day)

    @property
    def daily_flight_minutes(self) -> Decimal:
        return self.daily_duration_s / Decimal(60)

    @property
    def daily_pack_fraction(self) -> Decimal:
        return self.pack_fraction_per_sortie * Decimal(self.sorties_per_day)

    @property
    def daily_flight_energy_wh(self) -> Decimal:
        return self.flight_energy_wh_per_sortie * Decimal(self.sorties_per_day)

    @property
    def daily_charge_energy_wh(self) -> Decimal:
        return self.charge_energy_wh_per_sortie * Decimal(self.sorties_per_day)

    @property
    def daily_charge_energy_kwh(self) -> Decimal:
        return self.daily_charge_energy_wh / Decimal(1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sortie_id": self.sortie_id,
            "source_kind": self.source_kind,
            "source_ref": self.source_ref,
            "domain_target": self.domain_target,
            "waypoints": self.waypoints,
            "skipped_points": self.skipped_points,
            "duration_s": _round_dec(self.duration_s, 3),
            "duration_min": _round_dec(self.duration_min, 6),
            "track_length_m": _round_dec(self.track_length_m, 3),
            "east_span_m": _round_dec(self.east_span_m, 3),
            "north_span_m": _round_dec(self.north_span_m, 3),
            "track_span_m": _round_dec(self.track_span_m, 3),
            "max_radius_m": _round_dec(self.max_radius_m, 3),
            "mean_ground_speed_mps": _round_dec(self.mean_ground_speed_mps, 3),
            "max_inter_fix_gap_s": _round_dec(self.max_inter_fix_gap_s, 3),
            "has_unlocated_skips": self.has_unlocated_skips,
            "outage_count": self.outage_count,
            "missing_estimate_ticks": self.missing_estimate_ticks,
            "pack_fraction_per_sortie": _round_dec(self.pack_fraction_per_sortie, 6),
            "flight_energy_wh_per_sortie": _round_dec(self.flight_energy_wh_per_sortie, 6),
            "charge_energy_wh_per_sortie": _round_dec(self.charge_energy_wh_per_sortie, 6),
            "charge_energy_kwh_per_sortie": _round_dec(self.charge_energy_kwh_per_sortie, 6),
            "sorties_per_day": self.sorties_per_day,
            "daily_flight_minutes": _round_dec(self.daily_flight_minutes, 6),
            "daily_charge_energy_kwh": _round_dec(self.daily_charge_energy_kwh, 6),
        }


def _validate_sorties_per_day(sorties_per_day: int) -> int:
    if isinstance(sorties_per_day, bool) or not isinstance(sorties_per_day, int) or sorties_per_day < 1:
        raise SettlementError("sorties_per_day must be a positive integer")
    return sorties_per_day


def summarize_gpx_sortie(
    gpx_text: str,
    *,
    sortie_id: str,
    battery: BatteryChargeModel | None = None,
    sorties_per_day: int = 1,
    source_ref: str = "",
    domain_target: str = "custom",
) -> SortieTelemetry:
    """Compute privacy-reduced flight duration, track span, and charge energy from GPX text.

    Raw coordinates and absolute timestamps are discarded immediately by
    ``follow_me.recording.read_gpx``.
    """
    if not _is_non_empty_str(sortie_id):
        raise SettlementError("sortie_id must be a non-empty string")
    daily_count = _validate_sorties_per_day(sorties_per_day)
    model = battery or load_battery_model()
    rec = recording.read_gpx(gpx_text)
    fixes = rec.fixes

    duration_s = _to_decimal(round(fixes[-1].t - fixes[0].t, 3))
    path_m_float = sum(
        math.hypot(b.east - a.east, b.north - a.north)
        for a, b in zip(fixes, fixes[1:])
    )
    track_length_m = _to_decimal(round(path_m_float, 3))
    easts = [f.east for f in fixes]
    norths = [f.north for f in fixes]
    east_span_float = max(easts) - min(easts)
    north_span_float = max(norths) - min(norths)
    track_span_float = math.hypot(east_span_float, north_span_float)
    max_radius_float = max(math.hypot(f.east, f.north) for f in fixes)
    gaps = [round(b.t - a.t, 3) for a, b in zip(fixes, fixes[1:])]
    max_gap_s = _to_decimal(max(gaps) if gaps else 0.0)
    mean_speed = (
        track_length_m / duration_s if duration_s > 0 else Decimal(0)
    )
    pack_fraction, flight_wh, charge_wh = model.estimate_for_duration_s(duration_s)

    return SortieTelemetry(
        sortie_id=sortie_id,
        source_kind="gpx",
        source_ref=source_ref,
        domain_target=domain_target,
        waypoints=len(fixes),
        skipped_points=rec.skipped,
        duration_s=duration_s,
        track_length_m=track_length_m,
        east_span_m=_to_decimal(round(east_span_float, 3)),
        north_span_m=_to_decimal(round(north_span_float, 3)),
        track_span_m=_to_decimal(round(track_span_float, 3)),
        max_radius_m=_to_decimal(round(max_radius_float, 3)),
        mean_ground_speed_mps=mean_speed,
        max_inter_fix_gap_s=max_gap_s,
        has_unlocated_skips=rec.skipped > 0,
        outage_count=0,
        missing_estimate_ticks=0,
        pack_fraction_per_sortie=pack_fraction,
        flight_energy_wh_per_sortie=flight_wh,
        charge_energy_wh_per_sortie=charge_wh,
        sorties_per_day=daily_count,
    )


def summarize_pinned_fixture_sortie(
    fixture_name: str,
    *,
    battery: BatteryChargeModel | None = None,
    sorties_per_day: int = 1,
) -> SortieTelemetry:
    """Summarize one pinned synthetic GPX fixture after enforcing its SHA-256 pin."""
    spec, canonical = survey_receipt._read_pinned_fixture(fixture_name)
    return summarize_gpx_sortie(
        canonical.decode("utf-8"),
        sortie_id=spec.fixture_id,
        battery=battery,
        sorties_per_day=sorties_per_day,
        source_ref=f"examples/{spec.filename}",
        domain_target=spec.domain_target,
    )


def summarize_replay_sortie(
    log: dict[str, Any],
    *,
    sortie_id: str = "replay-example",
    battery: BatteryChargeModel | None = None,
    sorties_per_day: int = 1,
    source_ref: str = "examples/replay.example.json",
    domain_target: str = "follow-council-replay",
) -> SortieTelemetry:
    """Compute flight duration, outage counts, and charge energy from a council replay log."""
    if not _is_non_empty_str(sortie_id):
        raise SettlementError("sortie_id must be a non-empty string")
    daily_count = _validate_sorties_per_day(sorties_per_day)
    if not isinstance(log, dict) or not isinstance(log.get("ticks"), list) or len(log["ticks"]) < 2:
        raise SettlementError("replay log must contain at least two ticks")

    model = battery or load_battery_model()
    outages = replay_mod.outage_report(log)["outages"]
    times = [float(tick["t"]) for tick in log["ticks"]]
    duration_s = _to_decimal(round(times[-1] - times[0], 3))
    gaps = [round(b - a, 3) for a, b in zip(times, times[1:])]
    max_gap_s = _to_decimal(max(gaps) if gaps else 0.0)
    missing_ticks = sum(int(item["missing_ticks"]) for item in outages)
    pack_fraction, flight_wh, charge_wh = model.estimate_for_duration_s(duration_s)

    return SortieTelemetry(
        sortie_id=sortie_id,
        source_kind="replay",
        source_ref=source_ref,
        domain_target=domain_target,
        waypoints=len(times),
        skipped_points=0,
        duration_s=duration_s,
        track_length_m=Decimal(0),
        east_span_m=Decimal(0),
        north_span_m=Decimal(0),
        track_span_m=Decimal(0),
        max_radius_m=Decimal(0),
        mean_ground_speed_mps=Decimal(0),
        max_inter_fix_gap_s=max_gap_s,
        has_unlocated_skips=False,
        outage_count=len(outages),
        missing_estimate_ticks=missing_ticks,
        pack_fraction_per_sortie=pack_fraction,
        flight_energy_wh_per_sortie=flight_wh,
        charge_energy_wh_per_sortie=charge_wh,
        sorties_per_day=daily_count,
    )


def summarize_settlement_sorties(
    sorties: Sequence[SortieTelemetry],
    *,
    battery: BatteryChargeModel,
    preflight_min_per_sortie: Decimal = DEFAULT_PREFLIGHT_MIN_PER_SORTIE,
) -> dict[str, Any]:
    """Aggregate sortie telemetry into a deterministic settlement-ready summary."""
    if not sorties:
        raise SettlementError("at least one sortie is required for settlement telemetry")
    if preflight_min_per_sortie < 0:
        raise SettlementError("preflight_min_per_sortie must be non-negative")

    daily_sortie_count = sum(s.sorties_per_day for s in sorties)
    gpx_count = sum(1 for s in sorties if s.source_kind == "gpx")
    replay_count = sum(1 for s in sorties if s.source_kind == "replay")
    total_waypoints = sum(s.waypoints for s in sorties)
    total_skipped = sum(s.skipped_points for s in sorties)
    sorties_with_skips = sum(1 for s in sorties if s.has_unlocated_skips)
    total_track_length_m = sum((s.track_length_m for s in sorties), Decimal(0))
    max_track_span_m = max((s.track_span_m for s in sorties), default=Decimal(0))
    daily_duration_s = sum((s.daily_duration_s for s in sorties), Decimal(0))
    daily_flight_minutes = daily_duration_s / Decimal(60)
    daily_pack_equivalents = sum((s.daily_pack_fraction for s in sorties), Decimal(0))
    daily_flight_energy_wh = sum((s.daily_flight_energy_wh for s in sorties), Decimal(0))
    daily_charge_energy_wh = sum((s.daily_charge_energy_wh for s in sorties), Decimal(0))
    daily_charge_energy_kwh = daily_charge_energy_wh / Decimal(1000)

    preflight_minutes = Decimal(daily_sortie_count) * preflight_min_per_sortie
    daily_crew_minutes = preflight_minutes + daily_flight_minutes
    daily_crew_hours = daily_crew_minutes / Decimal(60)

    return {
        "schema": TELEMETRY_SCHEMA,
        "synthetic": True,
        "controls_robot_or_flight": False,
        "resolves_human_gate": False,
        "physical_operation_authorized": False,
        "battery_model": battery.to_dict(),
        "operator_oversight_model": {
            "preflight_and_review_min_per_sortie": _round_dec(preflight_min_per_sortie, 3),
            "active_flight_oversight_ratio": 1.0,
            "basis": (
                "Illustrative operator oversight: manual kill-path/preflight check "
                "(docs/safety.md), attended LiPo charge check (docs/sensors-and-companion.md), "
                "and offline survey replay review (docs/survey-replay.md) plus 1:1 flight supervision."
            ),
            "measured_field_ops": False,
        },
        "sorties": [s.to_dict() for s in sorties],
        "totals": {
            "sortie_fixture_count": len(sorties),
            "daily_sortie_count": daily_sortie_count,
            "gpx_sortie_count": gpx_count,
            "replay_sortie_count": replay_count,
            "total_waypoints": total_waypoints,
            "total_skipped_points": total_skipped,
            "sorties_with_unlocated_skips": sorties_with_skips,
            "total_track_length_m": _round_dec(total_track_length_m, 3),
            "max_track_span_m": _round_dec(max_track_span_m, 3),
            "daily_duration_s": _round_dec(daily_duration_s, 3),
            "daily_flight_minutes": _round_dec(daily_flight_minutes, 6),
            "daily_pack_equivalents": _round_dec(daily_pack_equivalents, 6),
            "daily_flight_energy_wh": _round_dec(daily_flight_energy_wh, 6),
            "daily_charge_energy_wh": _round_dec(daily_charge_energy_wh, 6),
            "daily_charge_energy_kwh": _round_dec(daily_charge_energy_kwh, 6),
            "daily_crew_hours": _round_dec(daily_crew_hours, 6),
        },
    }


def default_settlement_telemetry(
    *,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    replay_path: Path = DEFAULT_REPLAY_PATH,
    fleet_fixtures: Sequence[str] = DEFAULT_FLEET_FIXTURES,
    sorties_per_day: int = 1,
    preflight_min_per_sortie: Decimal = DEFAULT_PREFLIGHT_MIN_PER_SORTIE,
) -> dict[str, Any]:
    """Compute the default settlement-001 sortie telemetry summary from pinned repo fixtures."""
    daily_count = _validate_sorties_per_day(sorties_per_day)
    battery = load_battery_model(catalog_path=catalog_path)
    sorties: list[SortieTelemetry] = [
        summarize_pinned_fixture_sortie(
            fixture_name, battery=battery, sorties_per_day=daily_count
        )
        for fixture_name in fleet_fixtures
    ]
    replay_log, _ = load_strict_json(replay_path)
    sorties.append(
        summarize_replay_sortie(
            replay_log,
            sortie_id="replay-example",
            battery=battery,
            sorties_per_day=daily_count,
            source_ref="examples/replay.example.json",
        )
    )
    return summarize_settlement_sorties(
        sorties,
        battery=battery,
        preflight_min_per_sortie=preflight_min_per_sortie,
    )


def validate_contribution(
    obj: Any,
    scenario: dict[str, Any],
    expected_scenario_sha256: str,
) -> list[str]:
    """Validate a settlement-contribution/1 object against a loaded scenario."""
    errors: list[str] = []
    if not isinstance(obj, dict):
        return ["contribution root must be a JSON object"]

    keys = set(obj.keys())
    missing = sorted(REQUIRED_CONTRIBUTION_KEYS - keys)
    extra = sorted(keys - REQUIRED_CONTRIBUTION_KEYS)
    if missing:
        errors.append(f"missing required top-level keys: {', '.join(missing)}")
    if extra:
        errors.append(f"unexpected top-level keys: {', '.join(extra)}")

    if obj.get("schema") != CONTRIBUTION_SCHEMA:
        errors.append(f"schema must be {CONTRIBUTION_SCHEMA!r}")
    if obj.get("scenario_id") != scenario["scenario_id"]:
        errors.append(f"scenario_id must be {scenario['scenario_id']!r}")
    sha = obj.get("scenario_sha256")
    if not isinstance(sha, str) or not SHA256_RE.match(sha) or sha != expected_scenario_sha256:
        errors.append("scenario_sha256 does not match loaded scenario")
    if obj.get("synthetic") is not True:
        errors.append("synthetic must be boolean true")

    zone_map = {z["zone_id"]: set(z["repos"]) for z in scenario["zones"]}
    zone_id = obj.get("zone_id")
    repo = obj.get("repo")
    if zone_id not in zone_map:
        errors.append(f"zone_id {zone_id!r} not in scenario.zones")
    elif repo not in zone_map[zone_id]:
        errors.append(f"repo {repo!r} not listed under zone {zone_id!r}")
    if obj.get("site") not in scenario["sites"]:
        errors.append(f"site {obj.get('site')!r} not in scenario.sites")
    if not _is_non_empty_str(obj.get("generated_by")):
        errors.append("generated_by must be a non-empty string")

    canonical_resources = list(scenario["resources"])
    canonical_resource_set = set(canonical_resources)
    resources = obj.get("resources")
    seen_resources: set[str] = set()
    seen_res_dir: set[tuple[str, str]] = set()
    if not isinstance(resources, list):
        errors.append("resources must be a list")
    else:
        for idx, entry in enumerate(resources):
            prefix = f"resources[{idx}]"
            if not isinstance(entry, dict) or set(entry.keys()) != REQUIRED_RESOURCE_KEYS:
                errors.append(f"{prefix} must have exact keys {sorted(REQUIRED_RESOURCE_KEYS)}")
                continue
            res = entry["resource"]
            direction = entry["direction"]
            status = entry["status"]
            value = entry["value"]
            if res not in canonical_resource_set:
                errors.append(f"{prefix}.resource {res!r} is not canonical")
            else:
                seen_resources.add(res)
            if direction not in VALID_DIRECTIONS:
                errors.append(f"{prefix}.direction {direction!r} invalid")
            elif res in canonical_resource_set:
                pair = (res, direction)
                if pair in seen_res_dir:
                    errors.append(f"{prefix} duplicates {(res, direction)}")
                seen_res_dir.add(pair)
            if status not in VALID_RESOURCE_STATUSES:
                errors.append(f"{prefix}.status {status!r} invalid")
            elif status == "not_assessed":
                if value is not None:
                    errors.append(f"{prefix}.value must be null when status is not_assessed")
            else:
                if not _is_valid_number(value):
                    errors.append(f"{prefix}.value must be a finite non-negative number")
            if not _is_non_empty_str(entry["basis"]):
                errors.append(f"{prefix}.basis must be non-empty")
            if not _is_non_empty_str(entry["source_ref"]):
                errors.append(f"{prefix}.source_ref must be non-empty")
        missing_res = [r for r in canonical_resources if r not in seen_resources]
        if missing_res:
            errors.append(f"resources missing canonical entries: {', '.join(missing_res)}")

    canonical_service_ids = {s["service_id"] for s in scenario["services"]}
    services = obj.get("services")
    seen_svc: set[tuple[str, str, str | None]] = set()
    if not isinstance(services, list):
        errors.append("services must be a list")
    else:
        for idx, entry in enumerate(services):
            prefix = f"services[{idx}]"
            if not isinstance(entry, dict) or set(entry.keys()) != REQUIRED_SERVICE_KEYS:
                errors.append(f"{prefix} must have exact keys {sorted(REQUIRED_SERVICE_KEYS)}")
                continue
            sid = entry["service_id"]
            direction = entry["direction"]
            czone = entry["counterpart_zone"]
            status = entry["status"]
            if not isinstance(sid, str) or (
                sid not in canonical_service_ids and not EXTENSION_SERVICE_RE.match(sid)
            ):
                errors.append(f"{prefix}.service_id {sid!r} invalid")
            if direction not in VALID_SERVICE_DIRECTIONS:
                errors.append(f"{prefix}.direction {direction!r} invalid")
            if czone is not None and czone not in zone_map:
                errors.append(f"{prefix}.counterpart_zone {czone!r} invalid")
            if status not in VALID_SERVICE_STATUSES:
                errors.append(f"{prefix}.status {status!r} invalid")
            if not _is_non_empty_str(entry["description"]):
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
            if not isinstance(entry, dict) or set(entry.keys()) != REQUIRED_DEPENDENCY_KEYS:
                errors.append(f"{prefix} must have exact keys {sorted(REQUIRED_DEPENDENCY_KEYS)}")
                continue
            on_repo = entry["on_repo"]
            reason = entry["reason"]
            if not _is_non_empty_str(on_repo) or not _is_non_empty_str(reason):
                errors.append(f"{prefix} on_repo and reason must be non-empty strings")
            elif (on_repo, reason) in seen_deps:
                errors.append(f"{prefix} duplicates dependency")
            else:
                seen_deps.add((on_repo, reason))

    gates = obj.get("gates")
    if not isinstance(gates, list) or not all(_is_non_empty_str(g) for g in gates):
        errors.append("gates must be a list of non-empty strings")
    elif len(set(gates)) != len(gates):
        errors.append("gates must not contain duplicates")

    return errors


def build_settlement_contribution(
    *,
    scenario_path: Path = DEFAULT_SCENARIO_PATH,
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    replay_path: Path = DEFAULT_REPLAY_PATH,
    sorties_per_day: int = 1,
    preflight_min_per_sortie: Decimal = DEFAULT_PREFLIGHT_MIN_PER_SORTIE,
    require_pinned_scenario: bool = True,
) -> dict[str, Any]:
    """Build and validate follow-me-drone-agent's settlement-001 contribution."""
    scenario, scenario_sha = load_scenario(
        scenario_path, require_pinned=require_pinned_scenario
    )
    telemetry = default_settlement_telemetry(
        catalog_path=catalog_path,
        replay_path=replay_path,
        sorties_per_day=sorties_per_day,
        preflight_min_per_sortie=preflight_min_per_sortie,
    )
    totals = telemetry["totals"]
    bmodel = telemetry["battery_model"]
    sorties_by_id = {entry["sortie_id"]: entry for entry in telemetry["sorties"]}
    farm_sortie = sorties_by_id["farm-screenhouse-yard-survey"]
    bunker_sortie = sorties_by_id["bunker-corridor-survey"]
    bunker_gap_sortie = sorties_by_id["bunker-corridor-gap-survey"]
    replay_sortie = sorties_by_id["replay-example"]

    flight_status = "derived" if sorties_per_day == 1 else "declared_assumption"
    cadence_note = (
        "1 sortie/day per pinned fixture (single synthetic fixture cycle, not scaled to a fleet)"
        if sorties_per_day == 1
        else f"{sorties_per_day} sorties/day per pinned fixture (declared synthetic cadence)"
    )
    generated_by = (
        DEFAULT_GENERATED_BY
        if sorties_per_day == 1
        else f"{DEFAULT_GENERATED_BY} --sorties-per-day {sorties_per_day}"
    )

    gpx_and_replay_refs = (
        "examples/farm-screenhouse-yard-survey.gpx; "
        "examples/bunker-corridor-survey.gpx; "
        "examples/bunker-corridor-gap-survey.gpx; "
        "examples/replay.example.json"
    )

    contribution: dict[str, Any] = {
        "schema": CONTRIBUTION_SCHEMA,
        "scenario_id": scenario["scenario_id"],
        "scenario_sha256": scenario_sha,
        "repo": REPO_NAME,
        "zone_id": ZONE_ID,
        "site": scenario["default_site"],
        "synthetic": True,
        "resources": [
            {
                "resource": "electricity_kwh_per_day",
                "direction": "demand",
                "value": totals["daily_charge_energy_kwh"],
                "status": "declared_assumption",
                "basis": (
                    f"Battery recharge demand for {totals['daily_flight_minutes']:g} flight min/day "
                    f"({totals['daily_sortie_count']} synthetic sorties) using {bmodel['item_id']} "
                    f"({bmodel['cells_series']}S {bmodel['capacity_mah']} mAh LiPo = "
                    f"{bmodel['nominal_energy_wh']:g} Wh at {bmodel['nominal_voltage_v']:g} V nominal; "
                    f"{int(round(bmodel['usable_discharge_fraction'] * 100))}% usable = "
                    f"{bmodel['usable_energy_wh']:g} Wh/pack), illustrative "
                    f"{bmodel['reference_flight_min_per_pack']:g} min/pack endurance "
                    f"({bmodel['mean_flight_power_w']:g} W avg draw), and "
                    f"{int(round(bmodel['charger_efficiency'] * 100))}% {bmodel['charger_item_id']} "
                    f"efficiency = {totals['daily_charge_energy_wh']:.6f} Wh/day "
                    f"({totals['daily_charge_energy_kwh']:.6f} kWh/day); unmeasured placeholder."
                ),
                "source_ref": f"bom/catalog.json; {gpx_and_replay_refs}",
            },
            {
                "resource": "water_l_per_day",
                "direction": "demand",
                "value": None,
                "status": "not_assessed",
                "basis": (
                    "follow-me-drone-agent models electric quadcopter software and BOM parts only; "
                    "operational water consumption is not modeled or imputed."
                ),
                "source_ref": "docs/project-context.md",
            },
            {
                "resource": "floor_area_m2",
                "direction": "demand",
                "value": None,
                "status": "not_assessed",
                "basis": (
                    "Repository models bench components and synthetic local-offset tracks without a "
                    "landing-pad, hangar, or charging-bay floor-area sizing fixture; not imputed."
                ),
                "source_ref": "docs/project-context.md",
            },
            {
                "resource": "crew_hours_per_day",
                "direction": "demand",
                "value": totals["daily_crew_hours"],
                "status": "declared_assumption",
                "basis": (
                    f"Illustrative operator oversight for {totals['daily_sortie_count']} synthetic "
                    f"sorties/day: {telemetry['operator_oversight_model']['preflight_and_review_min_per_sortie']:g} "
                    f"min/sortie preflight safety check, attended LiPo charge check, and offline "
                    f"replay review plus 1:1 flight supervision ({totals['daily_flight_minutes']:g} min) "
                    f"= {totals['daily_crew_hours']:g} h/day; no field flights have occurred."
                ),
                "source_ref": "docs/safety.md; docs/sensors-and-companion.md; docs/survey-replay.md",
            },
            {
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
            {
                "resource": "drone_flight_minutes_per_day",
                "direction": "supply",
                "value": totals["daily_flight_minutes"],
                "status": flight_status,
                "basis": (
                    f"Synthetic daily aerial flight duration summed from pinned repo fixtures via "
                    f"follow_me.settlement telemetry helper at {cadence_note}: "
                    f"farm-screenhouse-yard ({farm_sortie['duration_s']:g} s, {farm_sortie['track_length_m']:g} m, "
                    f"span {farm_sortie['track_span_m']:g} m) + "
                    f"bunker-corridor ({bunker_sortie['duration_s']:g} s, {bunker_sortie['track_length_m']:g} m) + "
                    f"bunker-corridor-gap ({bunker_gap_sortie['duration_s']:g} s, {bunker_gap_sortie['track_length_m']:g} m, "
                    f"{bunker_gap_sortie['skipped_points']} unlocated skips) + "
                    f"replay.example ({replay_sortie['duration_s']:g} s, {replay_sortie['waypoints']} ticks) "
                    f"= {totals['daily_duration_s']:g} s/day ({totals['daily_flight_minutes']:g} min/day)."
                ),
                "source_ref": gpx_and_replay_refs,
            },
            {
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
            {
                "resource": "consumables_kg_per_day",
                "direction": "demand",
                "value": None,
                "status": "not_assessed",
                "basis": (
                    "bom/catalog.json lists one-time printed part masses (150 g PETG frame, 30 g "
                    "PETG prop guards, 30 g PLA camera mount, 25 g PLA tag case) and 5-inch props "
                    "without crash, wear, or daily replacement-rate data (docs/project-context.md "
                    "notes failures and crashes are omitted); daily consumable mass is not imputed."
                ),
                "source_ref": "bom/catalog.json; docs/project-context.md",
            },
            {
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
        ],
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
                    "fleet_survey.py); software-fixture bookkeeping only, no real flight."
                ),
            },
            {
                "service_id": "aerial_task_scheduling",
                "direction": "needs",
                "counterpart_zone": "drone-ops",
                "status": "derived",
                "description": (
                    "Needs aerial workload auditing, sortie dispatch scheduling, and coverage-gap "
                    "evidence review from aerial-workload-study over exported "
                    "synthetic-aerial-handoffs/1 and survey evidence manifests."
                ),
            },
            {
                "service_id": "fabrication_bay_time",
                "direction": "needs",
                "counterpart_zone": "fabrication-yard",
                "status": "planned",
                "description": (
                    "Needs shared workshop 3D-printing and fabrication capacity for PETG/PLA "
                    "airframe, propeller-guard, camera-mount, and tag-enclosure spares plus "
                    "DIY motor tooling (cad/ and bom/ designs are unprinted and untested)."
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
                    "charging (battery_4s1500 and charger_4s_balance in bom/catalog.json); "
                    "water demand is not_assessed."
                ),
            },
        ],
        "dependencies": [
            {
                "on_repo": "aerial-workload-study",
                "reason": (
                    "Consumes synthetic-aerial-handoffs/1 and follow-me-synthetic-survey-evidence/1 "
                    "manifests for aerial task scheduling and coverage-gap auditing."
                ),
            },
            {
                "on_repo": "habitat-resource-sandbox",
                "reason": (
                    "Provides the shared electrical utility bus ledger for battery charging and "
                    "hosts the settlement-001 contract validator and balance aggregator."
                ),
            },
            {
                "on_repo": "open-construction-equipment",
                "reason": (
                    "Provides shared fabrication-yard workshop capacity and maintenance support "
                    "for airframe, guard, mount, and motor spares (BG-001..015 unresolved)."
                ),
            },
            {
                "on_repo": "rural-florida-agriculture",
                "reason": (
                    "Target domain for synthetic farm-screenhouse-yard-survey.gpx perimeter "
                    "inspection replay."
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
                "Owner review and approval of synthetic settlement-001 contribution, sortie "
                "cadence, and battery-charge assumptions pending (no owner review recorded)."
            ),
            (
                "BG-001..015 remain UNRESOLVED (human authority required) and sustainability "
                "remains not_assessed."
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
                "Unlocated telemetry skips in gap survey fixtures remain unconfirmed; aggregate "
                "counts never localize missing coverage or authorize physical operation."
            ),
        ],
        "generated_by": generated_by,
    }

    errors = validate_contribution(contribution, scenario, scenario_sha)
    if errors:
        raise SettlementError(
            "built follow-me-drone-agent contribution failed validation: " + "; ".join(errors)
        )
    return contribution


def _cmd_telemetry(args: argparse.Namespace) -> int:
    try:
        battery = load_battery_model(catalog_path=args.catalog)
        if args.gpx or args.replay:
            sorties: list[SortieTelemetry] = []
            for gpx_path in args.gpx:
                raw = gpx_path.read_text(encoding="utf-8")
                sorties.append(
                    summarize_gpx_sortie(
                        raw,
                        sortie_id=gpx_path.stem,
                        battery=battery,
                        sorties_per_day=args.sorties_per_day,
                        source_ref=gpx_path.name,
                    )
                )
            for replay_path in args.replay:
                log, _ = load_strict_json(replay_path)
                sorties.append(
                    summarize_replay_sortie(
                        log,
                        sortie_id=replay_path.stem,
                        battery=battery,
                        sorties_per_day=args.sorties_per_day,
                        source_ref=replay_path.name,
                    )
                )
            summary = summarize_settlement_sorties(sorties, battery=battery)
        else:
            summary = default_settlement_telemetry(
                catalog_path=args.catalog,
                sorties_per_day=args.sorties_per_day,
            )
        payload = canonical_json_bytes(summary)
        if args.out is not None:
            _check_safe_output_path(args.out)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(payload)
        else:
            sys.stdout.write(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement telemetry: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_emit(args: argparse.Namespace) -> int:
    try:
        contribution = build_settlement_contribution(
            scenario_path=args.scenario,
            catalog_path=args.catalog,
            sorties_per_day=args.sorties_per_day,
        )
        payload = canonical_json_bytes(contribution)
        if args.out is not None:
            _check_safe_output_path(args.out)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(payload)
            if args.json:
                sys.stdout.write(payload.decode("utf-8"))
            else:
                print(
                    f"Wrote {args.out} ({len(payload)} bytes, sha256={sha256_bytes(payload)})"
                )
        else:
            sys.stdout.write(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement emit: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        expected = canonical_json_bytes(
            build_settlement_contribution(
                scenario_path=args.scenario,
                catalog_path=args.catalog,
                sorties_per_day=args.sorties_per_day,
            )
        )
        actual = args.file.read_bytes()
        if actual != expected:
            raise SettlementError(
                f"{args.file} differs from deterministic emitter output "
                f"(actual sha256={sha256_bytes(actual)}, expected sha256={sha256_bytes(expected)})"
            )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"settlement check: {exc}", file=sys.stderr)
        return 1
    print(
        f"OK: {args.file} matches deterministic settlement-001 contribution "
        f"({len(expected)} bytes, sha256={sha256_bytes(expected)})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compute synthetic sortie-to-settlement telemetry summaries and emit "
            "the follow-me-drone-agent settlement-001 contribution."
        )
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_tel = sub.add_parser(
        "telemetry",
        help="Summarize flight duration, track span, and battery charge energy from GPX/replay inputs.",
    )
    p_tel.add_argument(
        "--gpx",
        type=Path,
        action="append",
        default=[],
        help="GPX track file to summarize (repeatable; defaults to pinned settlement fixtures).",
    )
    p_tel.add_argument(
        "--replay",
        type=Path,
        action="append",
        default=[],
        help="Council replay JSON file to summarize (repeatable).",
    )
    p_tel.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_tel.add_argument(
        "--sorties-per-day",
        type=int,
        default=1,
        help="Daily sortie count per input fixture (default: 1).",
    )
    p_tel.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path for canonical telemetry JSON (defaults to stdout).",
    )
    p_tel.set_defaults(func=_cmd_telemetry)

    p_emit = sub.add_parser(
        "emit",
        help="Emit canonical settlement-contribution/1 JSON.",
    )
    p_emit.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-001 scenario.json.",
    )
    p_emit.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_emit.add_argument(
        "--sorties-per-day",
        type=int,
        default=1,
        help="Daily sortie count per pinned fixture (default: 1).",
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
        help="Verify an emitted contribution JSON matches deterministic emitter output.",
    )
    p_check.add_argument(
        "file",
        type=Path,
        nargs="?",
        default=DEFAULT_CONTRIBUTION_PATH,
        help="Contribution JSON path to check (default: examples/settlement-001/contribution.json).",
    )
    p_check.add_argument(
        "--scenario",
        type=Path,
        default=DEFAULT_SCENARIO_PATH,
        help="Path to vendored settlement-001 scenario.json.",
    )
    p_check.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help="Path to bom/catalog.json.",
    )
    p_check.add_argument(
        "--sorties-per-day",
        type=int,
        default=1,
        help="Daily sortie count per pinned fixture (default: 1).",
    )
    p_check.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

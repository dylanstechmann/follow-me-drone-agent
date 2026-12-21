"""Place profiles: known locations with sensor trouble or a predictable pattern.

Real profiles hold personal coordinates and live outside the repo. Load them
from a path (default ~/.config/follow-me/places.json or the FOLLOW_ME_PLACES
environment variable). Only fake examples belong in examples/.
"""

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from follow_me.geo import angle_diff_deg, bearing_deg, haversine_m


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_lat_lon(lat: object, lon: object, prefix: str = "place") -> None:
    if not _is_finite_number(lat) or not -90.0 <= lat <= 90.0:
        raise ValueError(f"{prefix} latitude must be finite and in [-90, 90]")
    if not _is_finite_number(lon) or not -180.0 <= lon <= 180.0:
        raise ValueError(f"{prefix} longitude must be finite and in [-180, 180]")


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    radius_m: float = 50.0
    attention: dict[str, float] = field(default_factory=dict)  # source -> multiplier
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("place name must be a non-empty string")
        _validate_lat_lon(self.lat, self.lon, prefix="place")
        if not _is_finite_number(self.radius_m) or self.radius_m < 0.0:
            raise ValueError("place radius_m must be finite and non-negative")
        if not isinstance(self.attention, dict):
            raise ValueError("place attention must be a dict")
        for source, factor in self.attention.items():
            if not isinstance(source, str) or not _is_finite_number(factor):
                raise ValueError("place attention entries must map strings to finite numbers")
        if not isinstance(self.note, str):
            raise ValueError("place note must be a string")


def default_places_path() -> Path:
    env = os.environ.get("FOLLOW_ME_PLACES")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".config" / "follow-me" / "places.json"


def _as_finite_float(value: object, name: str) -> float:
    if not _is_finite_number(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def load_places(path: Path | str | None = None) -> list[Place]:
    p = Path(path).expanduser() if path else default_places_path()
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("places file must be a JSON object")
    raw_places = data.get("places", [])
    if not isinstance(raw_places, list):
        raise ValueError("'places' must be a list")
    out: list[Place] = []
    for item in raw_places:
        if not isinstance(item, dict):
            raise ValueError("each place entry must be a JSON object")
        for key in ("name", "lat", "lon"):
            if key not in item:
                raise ValueError(f"place entry is missing required key {key!r}")
        raw_attention = item.get("attention", {})
        if not isinstance(raw_attention, dict):
            raise ValueError("place attention must be a JSON object")
        attention_map: dict[str, float] = {}
        for k, v in raw_attention.items():
            if not isinstance(k, str):
                raise ValueError("place attention keys must be strings")
            attention_map[k] = _as_finite_float(v, f"attention[{k!r}]")
        out.append(
            Place(
                name=item["name"],
                lat=_as_finite_float(item["lat"], "lat"),
                lon=_as_finite_float(item["lon"], "lon"),
                radius_m=_as_finite_float(item.get("radius_m", 50.0), "radius_m"),
                attention=attention_map,
                note=item.get("note", ""),
            )
        )
    return out


def is_approaching(
    place: Place,
    lat: float,
    lon: float,
    heading_deg: float,
    lookahead_m: float = 150.0,
    cone_deg: float = 45.0,
) -> bool:
    """True when the rider is inside the place, or close and heading toward it."""
    _validate_lat_lon(lat, lon, prefix="rider")
    if not _is_finite_number(heading_deg):
        raise ValueError("heading_deg must be finite")
    if not _is_finite_number(lookahead_m) or lookahead_m < 0.0:
        raise ValueError("lookahead_m must be finite and non-negative")
    if not _is_finite_number(cone_deg) or not 0.0 <= cone_deg <= 180.0:
        raise ValueError("cone_deg must be finite and in [0, 180]")
    dist = haversine_m(lat, lon, place.lat, place.lon)
    if dist <= place.radius_m:
        return True
    if dist > place.radius_m + lookahead_m:
        return False
    to_place = bearing_deg(lat, lon, place.lat, place.lon)
    return angle_diff_deg(heading_deg, to_place) <= cone_deg


def active_places(
    places: list[Place],
    lat: float,
    lon: float,
    heading_deg: float,
    **kwargs,
) -> list[Place]:
    return [p for p in places if is_approaching(p, lat, lon, heading_deg, **kwargs)]


def combined_attention(places: list[Place]) -> dict[str, float]:
    """Multiply the overrides of all active places together."""
    out: dict[str, float] = {}
    for p in places:
        for source, factor in p.attention.items():
            product = out.get(source, 1.0) * float(factor)
            if not math.isfinite(product):
                raise ValueError(f"combined attention multiplier for {source!r} must be finite")
            out[source] = product
    return out

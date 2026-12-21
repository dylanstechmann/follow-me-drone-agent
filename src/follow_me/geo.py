"""Small geodesy helpers for short distances (tens of kilometers or less)."""

import math

EARTH_RADIUS_M = 6371008.8


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _require_finite(*values: object, label: str = "coordinates") -> None:
    if not all(_is_finite_number(v) for v in values):
        raise ValueError(f"{label} must be finite numbers")


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters."""
    _require_finite(lat1, lon1, lat2, lon2)
    lat1, lon1, lat2, lon2 = float(lat1), float(lon1), float(lat2), float(lon2)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    a = max(0.0, min(1.0, a))
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def enu_offset_m(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """East and north offset in meters from (lat0, lon0) to (lat, lon).

    Equirectangular approximation, accurate enough for a few kilometers.
    """
    _require_finite(lat0, lon0, lat, lon)
    lat0, lon0, lat, lon = float(lat0), float(lon0), float(lat), float(lon)
    east = math.radians(lon - lon0) * EARTH_RADIUS_M * math.cos(math.radians(lat0))
    north = math.radians(lat - lat0) * EARTH_RADIUS_M
    if not (math.isfinite(east) and math.isfinite(north)):
        raise ValueError("ENU offset must be finite")
    return east, north


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing in degrees clockwise from north, in [0, 360)."""
    _require_finite(lat1, lon1, lat2, lon2)
    lat1, lon1, lat2, lon2 = float(lat1), float(lon1), float(lat2), float(lon2)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def angle_diff_deg(a: float, b: float) -> float:
    """Smallest absolute difference between two bearings, in [0, 180]."""
    _require_finite(a, b, label="angles")
    a, b = float(a), float(b)
    diff = abs(a - b)
    if math.isfinite(diff):
        d = diff % 360.0
    else:
        d = abs((a % 360.0) - (b % 360.0)) % 360.0
    return min(d, 360.0 - d)

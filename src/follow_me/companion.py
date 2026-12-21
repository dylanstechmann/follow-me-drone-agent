"""Companion GNSS: a rider-carried receiver (phone or tag) as a body-frame estimate.

Each companion is its own source (phone_gnss, tag_gnss). Two receivers have
independent errors, so when they agree the council gets more confidence, and
when they disagree the gate can tell which one to trust.
"""

import math
from dataclasses import dataclass

from follow_me.fusion import Estimate
from follow_me.geo import enu_offset_m


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class DronePose:
    lat: float
    lon: float
    heading_deg: float  # clockwise from north, the direction the drone's nose points

    def __post_init__(self) -> None:
        if not _is_finite_number(self.lat) or not -90.0 <= self.lat <= 90.0:
            raise ValueError("drone latitude must be finite and in [-90, 90]")
        if not _is_finite_number(self.lon) or not -180.0 <= self.lon <= 180.0:
            raise ValueError("drone longitude must be finite and in [-180, 180]")
        if not _is_finite_number(self.heading_deg):
            raise ValueError("drone heading_deg must be finite")


@dataclass(frozen=True)
class CompanionFix:
    lat: float
    lon: float
    accuracy_m: float  # reported 1-sigma horizontal accuracy, meters
    t: float  # timestamp in seconds, same clock as `now`

    def __post_init__(self) -> None:
        if not _is_finite_number(self.lat) or not -90.0 <= self.lat <= 90.0:
            raise ValueError("fix latitude must be finite and in [-90, 90]")
        if not _is_finite_number(self.lon) or not -180.0 <= self.lon <= 180.0:
            raise ValueError("fix longitude must be finite and in [-180, 180]")
        if not _is_finite_number(self.accuracy_m) or self.accuracy_m <= 0.0:
            raise ValueError("accuracy_m must be finite and positive")
        if not _is_finite_number(self.t):
            raise ValueError("fix timestamp must be finite")


HEADING_SIGMA_RAD = math.radians(3.0)


def offset_estimate(
    east: float,
    north: float,
    accuracy_m: float,
    heading_deg: float,
    heading_sigma_rad: float = HEADING_SIGMA_RAD,
) -> Estimate:
    """A rider east and north of the drone, in meters, as a body-frame estimate (+x forward, +y left).

    The heading error adds variance in proportion to range. The variance is
    isotropic, a simplification.
    """
    if not (_is_finite_number(east) and _is_finite_number(north)):
        raise ValueError("east and north offsets must be finite")
    if not _is_finite_number(accuracy_m) or accuracy_m <= 0.0:
        raise ValueError("accuracy_m must be positive")
    if not _is_finite_number(heading_deg):
        raise ValueError("heading_deg must be finite")
    if not _is_finite_number(heading_sigma_rad) or heading_sigma_rad < 0.0:
        raise ValueError("heading_sigma_rad must be finite and non-negative")
    h = math.radians(heading_deg)
    # Rotate the east/north offset into the drone's frame (nose = +x, left = +y).
    x = east * math.sin(h) + north * math.cos(h)
    y = -east * math.cos(h) + north * math.sin(h)
    rng = math.hypot(x, y)
    try:
        variance = float(accuracy_m) ** 2 + (rng * float(heading_sigma_rad)) ** 2
    except OverflowError as exc:
        raise ValueError("estimate variance must be finite") from exc
    if not math.isfinite(variance) or variance <= 0.0:
        raise ValueError("estimate variance must be finite and positive")
    return Estimate(x, y, variance)


def companion_estimate(
    fix: CompanionFix,
    drone: DronePose,
    now: float,
    max_age_s: float = 2.0,
    heading_sigma_rad: float = HEADING_SIGMA_RAD,
) -> Estimate | None:
    """Rider position relative to the drone, in the body frame (+x forward, +y left).

    Returns None for a stale or future fix, so old radio or cellular data is never
    fused as if it were current.
    """
    if not _is_finite_number(now):
        raise ValueError("now must be finite")
    if not _is_finite_number(max_age_s) or max_age_s < 0.0:
        raise ValueError("max_age_s must be finite and non-negative")
    if not _is_finite_number(heading_sigma_rad) or heading_sigma_rad < 0.0:
        raise ValueError("heading_sigma_rad must be finite and non-negative")
    if not _is_finite_number(fix.accuracy_m) or fix.accuracy_m <= 0.0:
        raise ValueError("accuracy_m must be positive")
    age = now - fix.t
    if age < 0 or age > max_age_s:
        return None

    east, north = enu_offset_m(drone.lat, drone.lon, fix.lat, fix.lon)
    return offset_estimate(east, north, fix.accuracy_m, drone.heading_deg, heading_sigma_rad)

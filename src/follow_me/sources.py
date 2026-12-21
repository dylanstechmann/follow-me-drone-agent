"""Convert raw sensor observations into body-frame estimates for fusion."""

import math

from follow_me.controller import Detection
from follow_me.fusion import Estimate


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_camera_params(hfov_rad: float, vfov_rad: float, person_height_m: float) -> float:
    if not _is_finite_number(hfov_rad) or not 0.0 < hfov_rad < math.pi:
        raise ValueError("hfov_rad must be finite and in (0, pi)")
    if not _is_finite_number(vfov_rad) or not 0.0 < vfov_rad < math.pi:
        raise ValueError("vfov_rad must be finite and in (0, pi)")
    if not _is_finite_number(person_height_m) or person_height_m <= 0.0:
        raise ValueError("person_height_m must be finite and positive")
    half_tan = math.tan(vfov_rad / 2.0)
    if not math.isfinite(half_tan) or half_tan <= 0.0:
        raise ValueError("vfov_rad produced an invalid tangent")
    return half_tan


def camera_estimate(
    det: Detection,
    hfov_rad: float,
    vfov_rad: float,
    person_height_m: float = 1.75,
    bearing_sigma_rad: float = 0.05,
    range_sigma_frac: float = 0.15,
) -> Estimate:
    """Estimate the person's position from one camera box.

    Uses the pinhole relation h = H / (2 * d * tan(vfov / 2)) for range and a
    linear angle-per-pixel bearing, which is a small-angle approximation. Assumes
    a level camera, an upright person and no lens distortion.
    """
    half_tan = _validate_camera_params(hfov_rad, vfov_rad, person_height_m)
    if not _is_finite_number(bearing_sigma_rad) or bearing_sigma_rad < 0.0:
        raise ValueError("bearing_sigma_rad must be finite and non-negative")
    if not _is_finite_number(range_sigma_frac) or range_sigma_frac < 0.0:
        raise ValueError("range_sigma_frac must be finite and non-negative")
    if det.height <= 0:
        raise ValueError("box height must be positive")
    bearing = (0.5 - det.cx) * hfov_rad  # right of center -> negative (right side)
    if not math.isfinite(bearing):
        raise ValueError("detection cx produced a non-finite bearing")
    denom = 2.0 * det.height * half_tan
    if not math.isfinite(denom) or denom <= 0.0:
        raise ValueError("box height produced a non-finite range")
    rng = person_height_m / denom
    if not math.isfinite(rng) or rng <= 0.0:
        raise ValueError("box height produced a non-finite range")
    x = rng * math.cos(bearing)
    y = rng * math.sin(bearing)
    sigma = max(rng * range_sigma_frac, rng * bearing_sigma_rad)
    try:
        variance = sigma**2
    except OverflowError as exc:
        raise ValueError("camera estimate variance must be finite") from exc
    if not math.isfinite(variance) or variance <= 0.0:
        raise ValueError("camera estimate variance must be finite and positive")
    return Estimate(x, y, variance)


def estimate_to_detection(
    est: Estimate,
    hfov_rad: float,
    vfov_rad: float,
    person_height_m: float = 1.75,
) -> Detection:
    """Inverse of camera_estimate: express a body-frame estimate as a box.

    Lets the controller, which works in image terms, consume fused estimates.
    Vertical position is unknown from a 2D estimate, so the box is centered.
    """
    half_tan = _validate_camera_params(hfov_rad, vfov_rad, person_height_m)
    rng = est.range
    if not math.isfinite(rng) or rng <= 0.0:
        raise ValueError("estimate range must be positive")
    cx = 0.5 - est.bearing / hfov_rad
    denom = 2.0 * rng * half_tan
    if not math.isfinite(denom) or denom <= 0.0:
        raise ValueError("estimate range produced an invalid box height")
    height = person_height_m / denom
    if not math.isfinite(height):
        raise ValueError("estimate range produced a non-finite box height")
    return Detection(cx=cx, cy=0.5, height=height)

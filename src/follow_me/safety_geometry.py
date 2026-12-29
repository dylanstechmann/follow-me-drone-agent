"""Pure-stdlib 2D geofence geometry, safety envelope, and finite-value helpers.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Pure-stdlib leaf module of the acyclic 4-module `safety_supervisor` stack
(`safety_geometry` -> `safety_audit` & `safety_wind` -> `safety_supervisor`).
Zero imports from `follow_me.*`, `sitl_*`, `council`, or `sim`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

__all__ = (
    "SafetyEnvelope",
    "point_in_polygon",
    "segment_in_polygon",
    "segment_outside_polygon",
)

_EDGE_TOL: Final[float] = 1e-9
_EPS: Final[float] = 1e-9
DEFAULT_LOOKAHEAD_M: Final[float] = 0.5


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _sanitize_finite(value: object) -> float | None:
    """Return finite float(value) or None so audit records serialize cleanly with allow_nan=False."""
    if not _is_finite_number(value):
        return None
    out = float(value)
    return 0.0 if out == 0.0 else out


def _check_finite(value: float, name: str) -> float:
    if not _is_finite_number(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


def _check_finite_positive(value: float, name: str) -> float:
    out = _check_finite(value, name)
    if out <= 0.0:
        raise ValueError(f"{name} must be finite and positive")
    return out


def _point_on_segment_checked(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    tol: float = _EDGE_TOL,
) -> bool | None:
    """Return True if (px, py) lies within `tol` of closed segment AB, False if outside, or None on overflow/non-finite."""
    if not all(_is_finite_number(v) for v in (px, py, ax, ay, bx, by, tol)):
        return None
    px, py = float(px), float(py)
    ax, ay = float(ax), float(ay)
    bx, by = float(bx), float(by)
    eps = float(tol)
    if eps < 0.0:
        return None

    # Fast overflow-safe axis-aligned bounding-box reject.
    min_x, max_x = (ax, bx) if ax <= bx else (bx, ax)
    min_y, max_y = (ay, by) if ay <= by else (by, ay)
    if (
        (px < min_x and (min_x - px) > eps)
        or (px > max_x and (px - max_x) > eps)
        or (py < min_y and (min_y - py) > eps)
        or (py > max_y and (py - max_y) > eps)
    ):
        return False

    dx = bx - ax
    dy = by - ay
    px_a = px - ax
    py_a = py - ay
    eps_s = eps
    if not (
        math.isfinite(dx)
        and math.isfinite(dy)
        and math.isfinite(px_a)
        and math.isfinite(py_a)
    ):
        dx = 0.5 * bx - 0.5 * ax
        dy = 0.5 * by - 0.5 * ay
        px_a = 0.5 * px - 0.5 * ax
        py_a = 0.5 * py - 0.5 * ay
        eps_s = 0.5 * eps
        if not (
            math.isfinite(dx)
            and math.isfinite(dy)
            and math.isfinite(px_a)
            and math.isfinite(py_a)
        ):
            return None
    seg_len = math.hypot(dx, dy)
    if not math.isfinite(seg_len):
        dx *= 0.5
        dy *= 0.5
        px_a *= 0.5
        py_a *= 0.5
        eps_s *= 0.5
        seg_len = math.hypot(dx, dy)
        if not math.isfinite(seg_len):
            return None
    if seg_len <= eps_s:
        d = math.hypot(px_a, py_a)
        return None if not math.isfinite(d) else d <= eps_s
    tx = dx / seg_len
    ty = dy / seg_len
    perp = abs(px_a * ty - py_a * tx)
    proj = px_a * tx + py_a * ty
    if not (math.isfinite(perp) and math.isfinite(proj)):
        return None
    return perp <= eps_s and -eps_s <= proj <= seg_len + eps_s


def _point_on_segment(
    px: float, py: float, ax: float, ay: float, bx: float, by: float, tol: float = _EDGE_TOL
) -> bool:
    return _point_on_segment_checked(px, py, ax, ay, bx, by, tol=tol) is True


def _polygon_area(polygon: tuple[tuple[float, float], ...]) -> float:
    area2 = 0.0
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
    return 0.5 * abs(area2)


def _segments_intersect(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> bool:
    """Return True if closed segments AB and CD intersect or touch."""
    ab_len = math.hypot(bx - ax, by - ay)
    cd_len = math.hypot(dx - cx, dy - cy)
    d1 = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    d2 = (bx - ax) * (dy - ay) - (by - ay) * (dx - ax)
    d3 = (dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)
    d4 = (dx - cx) * (by - cy) - (dy - cy) * (bx - cx)
    tol_ab = _EDGE_TOL * max(1.0, ab_len)
    tol_cd = _EDGE_TOL * max(1.0, cd_len)
    if (
        ((d1 > tol_ab and d2 < -tol_ab) or (d1 < -tol_ab and d2 > tol_ab))
        and ((d3 > tol_cd and d4 < -tol_cd) or (d3 < -tol_cd and d4 > tol_cd))
    ):
        return True
    return (
        _point_on_segment(cx, cy, ax, ay, bx, by)
        or _point_on_segment(dx, dy, ax, ay, bx, by)
        or _point_on_segment(ax, ay, cx, cy, dx, dy)
        or _point_on_segment(bx, by, cx, cy, dx, dy)
    )


def _is_simple_polygon(polygon: tuple[tuple[float, float], ...]) -> bool:
    """Return True if polygon has non-zero edges, no 180-deg foldbacks, and no self-intersections."""
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if math.hypot(x2 - x1, y2 - y1) <= _EDGE_TOL:
            return False
    for i in range(n):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % n]
        cx, cy = polygon[(i + 2) % n]
        # Adjacent edges folding back onto each other (180-degree spike)
        if _point_on_segment(cx, cy, ax, ay, bx, by) or _point_on_segment(ax, ay, bx, by, cx, cy):
            return False
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            ex1, ey1 = polygon[j]
            ex2, ey2 = polygon[(j + 1) % n]
            if _segments_intersect(ax, ay, bx, by, ex1, ey1, ex2, ey2):
                return False
    return True


def _ray_polygon_splits(
    ax: float,
    ay: float,
    ux: float,
    uy: float,
    max_dist: float,
    polygon: tuple[tuple[float, float], ...],
) -> list[float] | None:
    if not all(_is_finite_number(v) for v in (ax, ay, ux, uy, max_dist)):
        return None
    ax, ay, ux, uy, max_dist = float(ax), float(ay), float(ux), float(uy), float(max_dist)
    splits = [0.0, max_dist]
    n = len(polygon)
    for i in range(n):
        rx1, ry1 = polygon[i]
        rx2, ry2 = polygon[(i + 1) % n]
        if not (
            _is_finite_number(rx1)
            and _is_finite_number(ry1)
            and _is_finite_number(rx2)
            and _is_finite_number(ry2)
        ):
            return None
        x1, y1, x2, y2 = float(rx1), float(ry1), float(rx2), float(ry2)
        ex, ey = x2 - x1, y2 - y1
        qx, qy = x1 - ax, y1 - ay
        edge_len = math.hypot(ex, ey)
        denom = ux * ey - uy * ex
        if not (
            math.isfinite(ex)
            and math.isfinite(ey)
            and math.isfinite(qx)
            and math.isfinite(qy)
            and math.isfinite(edge_len)
            and math.isfinite(denom)
        ):
            return None
        if abs(denom) > _EDGE_TOL * max(1.0, edge_len):
            s = (qx * ey - qy * ex) / denom
            t = (qx * uy - qy * ux) / denom
            if not (math.isfinite(s) and math.isfinite(t)):
                return None
            if -_EDGE_TOL <= t <= 1.0 + _EDGE_TOL and -_EDGE_TOL <= s <= max_dist + _EDGE_TOL:
                splits.append(min(max_dist, max(0.0, s)))
        else:
            # Ray is parallel to edge: include endpoint projections if collinear with ray.
            perp = abs(qx * uy - qy * ux)
            if not math.isfinite(perp):
                return None
            if perp <= _EDGE_TOL * max(1.0, edge_len):
                for px, py in ((x1, y1), (x2, y2)):
                    proj = (px - ax) * ux + (py - ay) * uy
                    if not math.isfinite(proj):
                        return None
                    if -_EDGE_TOL <= proj <= max_dist + _EDGE_TOL:
                        splits.append(min(max_dist, max(0.0, proj)))
    splits.sort()
    unique = [splits[0]]
    for s in splits[1:]:
        if s - unique[-1] > _EDGE_TOL:
            unique.append(s)
    return unique


def _edge_x_intersect(
    north: float, x1: float, y1: float, x2: float, y2: float
) -> float | None:
    """Compute horizontal ray-crossing x-coordinate symmetrically without cancellation or overflow."""
    if not all(_is_finite_number(v) for v in (north, x1, y1, x2, y2)):
        return None
    north, x1, y1, x2, y2 = float(north), float(x1), float(y1), float(x2), float(y2)
    d1 = abs(north - y1)
    d2 = abs(north - y2)
    if not (math.isfinite(d1) and math.isfinite(d2)):
        d1 = abs(0.5 * north - 0.5 * y1)
        d2 = abs(0.5 * north - 0.5 * y2)
        if not (math.isfinite(d1) and math.isfinite(d2)):
            return None
    if d2 < d1 or (d2 == d1 and (y2, x2) < (y1, x1)):
        x1, y1, x2, y2 = x2, y2, x1, y1
    dy = y2 - y1
    num = north - y1
    if math.isfinite(dy) and math.isfinite(num):
        if dy == 0.0:
            return None
        t = num / dy
    else:
        half_dy = 0.5 * y2 - 0.5 * y1
        half_num = 0.5 * north - 0.5 * y1
        if not (math.isfinite(half_dy) and math.isfinite(half_num)) or half_dy == 0.0:
            return None
        t = half_num / half_dy
    if not math.isfinite(t):
        return None
    if x1 == x2 or t == 0.0:
        return x1
    if t == 1.0:
        return x2
    dx = x2 - x1
    if math.isfinite(dx):
        x_intersect = x1 + t * dx
        if math.isfinite(x_intersect):
            return x_intersect
    x_intersect = (1.0 - t) * x1 + t * x2
    return x_intersect if math.isfinite(x_intersect) else None


def _point_in_polygon_impl(
    east: float,
    north: float,
    polygon: tuple[tuple[float, float], ...],
    *,
    on_boundary: bool,
    on_error: bool,
) -> bool:
    """Shared ray-casting membership helper with configurable boundary and error polarity."""
    if not (_is_finite_number(east) and _is_finite_number(north)):
        return on_error
    east_f = float(east)
    north_f = float(north)
    verts_list: list[tuple[float, float]] = []
    for vertex in polygon:
        vx, vy = vertex
        if not (_is_finite_number(vx) and _is_finite_number(vy)):
            return on_error
        verts_list.append((float(vx), float(vy)))
    verts = tuple(verts_list)
    inside = False
    n = len(verts)
    for i in range(n):
        x1, y1 = verts[i]
        x2, y2 = verts[(i + 1) % n]
        on_seg = _point_on_segment_checked(east_f, north_f, x1, y1, x2, y2)
        if on_seg is None:
            return on_error
        if on_seg:
            return on_boundary
        if (y1 > north_f) != (y2 > north_f):
            x_intersect = _edge_x_intersect(north_f, x1, y1, x2, y2)
            if x_intersect is None:
                return on_error
            if east_f < x_intersect:
                inside = not inside
    return inside


def _max_safe_polygon_distance(
    ax: float,
    ay: float,
    ux: float,
    uy: float,
    max_dist: float,
    polygon: tuple[tuple[float, float], ...],
) -> float:
    """Maximum distance s in [0, max_dist] along ray A + s*u staying entirely inside polygon."""
    if not all(_is_finite_number(v) for v in (ax, ay, ux, uy, max_dist)):
        return 0.0
    ax, ay, ux, uy, max_dist = float(ax), float(ay), float(ux), float(uy), float(max_dist)
    if max_dist < 0.0:
        return 0.0
    if max_dist <= _EDGE_TOL:
        ex, ey = ax + max_dist * ux, ay + max_dist * uy
        if not (math.isfinite(ex) and math.isfinite(ey)):
            return 0.0
        return max_dist if point_in_polygon(ex, ey, polygon) else 0.0
    unique = _ray_polygon_splits(ax, ay, ux, uy, max_dist, polygon)
    if unique is None:
        return 0.0
    safe = 0.0
    for s0, s1 in zip(unique, unique[1:]):
        s0_f, s1_f = float(s0), float(s1)
        mid = s0_f + 0.5 * (s1_f - s0_f)
        if not math.isfinite(mid):
            return 0.0
        mx, my = ax + mid * ux, ay + mid * uy
        ex, ey = ax + s1_f * ux, ay + s1_f * uy
        if not (
            math.isfinite(mx)
            and math.isfinite(my)
            and math.isfinite(ex)
            and math.isfinite(ey)
        ):
            return 0.0
        if point_in_polygon(mx, my, polygon):
            safe = s1_f
        else:
            break
    return safe


def _point_strictly_in_polygon(
    east: float, north: float, polygon: tuple[tuple[float, float], ...]
) -> bool:
    """Return True iff (east, north) lies strictly inside polygon (excluding edges/vertices).

    Fails closed as excluded (`True`) when inputs or crossing intermediates are non-finite.
    """
    return _point_in_polygon_impl(east, north, polygon, on_boundary=False, on_error=True)


def _max_safe_exclusion_distance(
    ax: float,
    ay: float,
    ux: float,
    uy: float,
    max_dist: float,
    polygon: tuple[tuple[float, float], ...],
) -> float:
    """Maximum distance s in [0, max_dist] along ray A + s*u staying outside exclusion polygon."""
    if not all(_is_finite_number(v) for v in (ax, ay, ux, uy, max_dist)):
        return 0.0
    ax, ay, ux, uy, max_dist = float(ax), float(ay), float(ux), float(uy), float(max_dist)
    if max_dist < 0.0:
        return 0.0
    if _point_strictly_in_polygon(ax, ay, polygon):
        return 0.0
    if max_dist <= _EDGE_TOL:
        ex, ey = ax + max_dist * ux, ay + max_dist * uy
        if not (math.isfinite(ex) and math.isfinite(ey)):
            return 0.0
        return 0.0 if _point_strictly_in_polygon(ex, ey, polygon) else max_dist
    unique = _ray_polygon_splits(ax, ay, ux, uy, max_dist, polygon)
    if unique is None:
        return 0.0
    safe = 0.0
    for s0, s1 in zip(unique, unique[1:]):
        s0_f, s1_f = float(s0), float(s1)
        mid = s0_f + 0.5 * (s1_f - s0_f)
        if not math.isfinite(mid):
            return 0.0
        mx, my = ax + mid * ux, ay + mid * uy
        ex, ey = ax + s1_f * ux, ay + s1_f * uy
        if not (
            math.isfinite(mx)
            and math.isfinite(my)
            and math.isfinite(ex)
            and math.isfinite(ey)
        ):
            return 0.0
        if not _point_in_polygon_impl(mx, my, polygon, on_boundary=True, on_error=True):
            safe = s1_f
        else:
            break
    return safe


def segment_outside_polygon(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    polygon: tuple[tuple[float, float], ...],
) -> bool:
    """Return True if segment AB never enters the interior or grazes along an edge of polygon."""
    if not all(_is_finite_number(v) for v in (ax, ay, bx, by)):
        return False
    ax, ay, bx, by = float(ax), float(ay), float(bx), float(by)
    if _point_strictly_in_polygon(ax, ay, polygon) or _point_strictly_in_polygon(bx, by, polygon):
        return False
    dist = math.hypot(bx - ax, by - ay)
    if not math.isfinite(dist):
        return False
    if dist <= _EDGE_TOL:
        return True
    safe = _max_safe_exclusion_distance(ax, ay, (bx - ax) / dist, (by - ay) / dist, dist, polygon)
    return safe >= dist - _EDGE_TOL


def segment_in_polygon(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    polygon: tuple[tuple[float, float], ...],
) -> bool:
    """Return True if the entire closed segment AB lies inside or on the boundary of polygon."""
    if not all(_is_finite_number(v) for v in (ax, ay, bx, by)):
        return False
    ax, ay, bx, by = float(ax), float(ay), float(bx), float(by)
    if not (point_in_polygon(ax, ay, polygon) and point_in_polygon(bx, by, polygon)):
        return False
    dist = math.hypot(bx - ax, by - ay)
    if not math.isfinite(dist):
        return False
    if dist <= _EDGE_TOL:
        return True
    safe = _max_safe_polygon_distance(ax, ay, (bx - ax) / dist, (by - ay) / dist, dist, polygon)
    return safe >= dist - _EDGE_TOL


def _max_safe_circle_distance(
    east: float,
    north: float,
    ux: float,
    uy: float,
    home_en: tuple[float, float],
    max_radius_m: float,
) -> float:
    """Maximum distance s >= 0 along ray (east, north) + s*(ux, uy) within max_radius_m of home_en."""
    if not all(_is_finite_number(v) for v in (east, north, ux, uy, max_radius_m)) or max_radius_m <= 0.0:
        return 0.0
    de = east - home_en[0]
    dn = north - home_en[1]
    if not (math.isfinite(de) and math.isfinite(dn)):
        return 0.0
    de_s = de / max_radius_m
    dn_s = dn / max_radius_m
    b_s = de_s * ux + dn_s * uy
    c_s = de_s * de_s + dn_s * dn_s - 1.0
    tol_s = _EDGE_TOL * (max(1.0 / max_radius_m, 1.0) / max_radius_m)
    if not (
        math.isfinite(de_s)
        and math.isfinite(dn_s)
        and math.isfinite(b_s)
        and math.isfinite(c_s)
        and math.isfinite(tol_s)
    ):
        return 0.0
    if c_s >= -tol_s:
        if b_s >= 0.0:
            return 0.0
        c_s = min(0.0, c_s)
    disc_s = max(0.0, b_s * b_s - c_s)
    if not math.isfinite(disc_s):
        return 0.0
    out = max(0.0, (-b_s + math.sqrt(disc_s)) * max_radius_m)
    return out if math.isfinite(out) else 0.0


def point_in_polygon(
    east: float, north: float, polygon: tuple[tuple[float, float], ...]
) -> bool:
    """Return True if (east, north) lies inside or on the boundary of a simple polygon."""
    return _point_in_polygon_impl(east, north, polygon, on_boundary=True, on_error=False)


def _validate_polygon(polygon: tuple[tuple[float, float], ...], name: str) -> None:
    if not isinstance(polygon, tuple):
        raise ValueError(f"{name} must be a tuple of at least 3 vertices")
    if len(polygon) < 3:
        raise ValueError(f"{name} must have at least 3 vertices")
    for idx, vertex in enumerate(polygon):
        if not isinstance(vertex, tuple) or len(vertex) != 2:
            raise ValueError(f"{name}[{idx}] must be a 2-tuple (east, north)")
        _check_finite(vertex[0], f"{name}[{idx}][0]")
        _check_finite(vertex[1], f"{name}[{idx}][1]")
    if _polygon_area(polygon) <= _EDGE_TOL:
        raise ValueError(f"{name} must have positive area")
    if not _is_simple_polygon(polygon):
        raise ValueError(f"{name} must be a simple (non-self-intersecting) polygon")


@dataclass(frozen=True)
class SafetyEnvelope:
    """Horizontal geofence (radius, optional inclusion polygon, optional exclusion polygons) and altitude bounds.

    `home_en` must be an exact 2-tuple `(east, north)` of finite numbers (lists and other
    non-tuple sequences are rejected to preserve immutable hashable envelope invariants).
    """

    max_radius_m: float = 100.0
    min_altitude_m: float = 1.5
    max_altitude_m: float = 30.0
    polygon_en: tuple[tuple[float, float], ...] | None = None
    home_en: tuple[float, float] = (0.0, 0.0)
    exclusion_polygons_en: tuple[tuple[tuple[float, float], ...], ...] = ()

    def __post_init__(self) -> None:
        _check_finite_positive(self.max_radius_m, "max_radius_m")
        min_alt = _check_finite(self.min_altitude_m, "min_altitude_m")
        max_alt = _check_finite(self.max_altitude_m, "max_altitude_m")
        if min_alt < 0.0 or min_alt >= max_alt:
            raise ValueError("need 0 <= min_altitude_m < max_altitude_m")
        if not isinstance(self.home_en, tuple) or len(self.home_en) != 2:
            raise ValueError("home_en must be a 2-tuple (east, north)")
        _check_finite(self.home_en[0], "home_en[0]")
        _check_finite(self.home_en[1], "home_en[1]")
        if self.polygon_en is not None:
            _validate_polygon(self.polygon_en, "polygon_en")
        if not isinstance(self.exclusion_polygons_en, tuple):
            raise ValueError("exclusion_polygons_en must be a tuple of polygons")
        for idx, excl in enumerate(self.exclusion_polygons_en):
            _validate_polygon(excl, f"exclusion_polygons_en[{idx}]")

    def distance_from_home(self, east: float, north: float) -> float:
        return math.hypot(east - self.home_en[0], north - self.home_en[1])

    def inside_radius(self, east: float, north: float) -> bool:
        if not (_is_finite_number(east) and _is_finite_number(north)):
            return False
        dist = self.distance_from_home(east, north)
        return math.isfinite(dist) and dist <= self.max_radius_m + _EDGE_TOL

    def inside_geofence(self, east: float, north: float) -> bool:
        if not (_is_finite_number(east) and _is_finite_number(north)):
            return False
        if not self.inside_radius(east, north):
            return False
        if self.polygon_en is not None and not point_in_polygon(east, north, self.polygon_en):
            return False
        for excl in self.exclusion_polygons_en:
            if _point_strictly_in_polygon(east, north, excl):
                return False
        return True


def _clamp_horizontal_geofence(
    env: SafetyEnvelope,
    east: float,
    north: float,
    ux: float,
    uy: float,
    forward: float,
    *,
    lookahead_m: float,
    dt: float | None,
    max_speed_mps: float | None,
) -> tuple[float, list[str]]:
    """Clamp normalized forward command against radius, inclusion polygon, and exclusion polygons."""
    reasons: list[str] = []
    dist = env.distance_from_home(east, north)
    step_aware_horiz = dt is not None and max_speed_mps is not None
    if step_aware_horiz:
        assert dt is not None and max_speed_mps is not None
        step_scale = max_speed_mps * dt
        if dist > env.max_radius_m + _EDGE_TOL:
            forward = 0.0
            reasons.append("geofence_radius")
        elif forward != 0.0:
            req_dist = abs(forward) * step_scale
            safe_r = _max_safe_circle_distance(east, north, ux, uy, env.home_en, env.max_radius_m)
            if req_dist > safe_r + _EDGE_TOL:
                forward = (
                    0.0
                    if safe_r <= _EDGE_TOL
                    else math.copysign(min(abs(forward), safe_r / step_scale), forward)
                )
                reasons.append("geofence_radius")

        if env.polygon_en is not None:
            if not point_in_polygon(east, north, env.polygon_en):
                forward = 0.0
                reasons.append("geofence_polygon")
            elif forward != 0.0:
                req_dist = abs(forward) * step_scale
                safe_p = _max_safe_polygon_distance(east, north, ux, uy, req_dist, env.polygon_en)
                if safe_p < req_dist - _EDGE_TOL:
                    forward = (
                        0.0
                        if safe_p <= _EDGE_TOL
                        else math.copysign(min(abs(forward), safe_p / step_scale), forward)
                    )
                    reasons.append("geofence_polygon")

        if env.exclusion_polygons_en:
            if any(
                _point_strictly_in_polygon(east, north, excl)
                for excl in env.exclusion_polygons_en
            ):
                forward = 0.0
                reasons.append("geofence_exclusion")
            elif forward != 0.0:
                req_dist = abs(forward) * step_scale
                safe_e = min(
                    _max_safe_exclusion_distance(east, north, ux, uy, req_dist, excl)
                    for excl in env.exclusion_polygons_en
                )
                if safe_e < req_dist - _EDGE_TOL:
                    forward = (
                        0.0
                        if safe_e <= _EDGE_TOL
                        else math.copysign(min(abs(forward), safe_e / step_scale), forward)
                    )
                    reasons.append("geofence_exclusion")
    else:
        min_probe = min(0.25, lookahead_m)
        probe_dist = max(min_probe, abs(forward) * lookahead_m) if forward != 0.0 else 0.0
        next_e = east + probe_dist * ux
        next_n = north + probe_dist * uy

        if dist > env.max_radius_m + _EDGE_TOL:
            forward = 0.0
            reasons.append("geofence_radius")
        elif forward != 0.0:
            next_dist = env.distance_from_home(next_e, next_n)
            if next_dist > env.max_radius_m + _EDGE_TOL and next_dist > dist:
                forward = 0.0
                reasons.append("geofence_radius")

        if env.polygon_en is not None:
            if not point_in_polygon(east, north, env.polygon_en):
                forward = 0.0
                reasons.append("geofence_polygon")
            elif forward != 0.0 and not segment_in_polygon(
                east, north, next_e, next_n, env.polygon_en
            ):
                forward = 0.0
                reasons.append("geofence_polygon")

        if env.exclusion_polygons_en:
            if any(
                _point_strictly_in_polygon(east, north, excl)
                for excl in env.exclusion_polygons_en
            ):
                forward = 0.0
                reasons.append("geofence_exclusion")
            elif forward != 0.0 and any(
                not segment_outside_polygon(east, north, next_e, next_n, excl)
                for excl in env.exclusion_polygons_en
            ):
                forward = 0.0
                reasons.append("geofence_exclusion")

    return forward, reasons


def _clamp_altitude_bounds(
    env: SafetyEnvelope,
    altitude_m: float,
    climb: float,
    *,
    dt: float | None,
    max_climb_mps: float | None,
) -> tuple[float, list[str]]:
    """Clamp normalized climb command against envelope altitude ceiling and floor."""
    reasons: list[str] = []
    if dt is not None and max_climb_mps is not None:
        climb_scale = max_climb_mps * dt
        if climb > 0.0:
            if altitude_m >= env.max_altitude_m - _EDGE_TOL:
                climb = 0.0
                reasons.append("altitude_ceiling")
            elif altitude_m + climb * climb_scale > env.max_altitude_m + _EDGE_TOL:
                climb = max(0.0, (env.max_altitude_m - altitude_m) / climb_scale)
                reasons.append("altitude_ceiling")
        if climb < 0.0:
            if altitude_m <= env.min_altitude_m + _EDGE_TOL:
                climb = 0.0
                reasons.append("altitude_floor")
            elif altitude_m + climb * climb_scale < env.min_altitude_m - _EDGE_TOL:
                climb = -max(0.0, (altitude_m - env.min_altitude_m) / climb_scale)
                reasons.append("altitude_floor")
    else:
        if altitude_m >= env.max_altitude_m - _EDGE_TOL and climb > 0.0:
            climb = 0.0
            reasons.append("altitude_ceiling")
        if altitude_m <= env.min_altitude_m + _EDGE_TOL and climb < 0.0:
            climb = 0.0
            reasons.append("altitude_floor")
    return climb, reasons


def _validate_step_limits(
    dt: float | None,
    max_speed_mps: float | None,
    max_climb_mps: float | None,
    max_yaw_rate_dps: float | None,
) -> None:
    """Ensure any supplied step-limit parameter is strictly positive."""
    for name, val in (
        ("dt", dt),
        ("max_speed_mps", max_speed_mps),
        ("max_climb_mps", max_climb_mps),
        ("max_yaw_rate_dps", max_yaw_rate_dps),
    ):
        if val is not None and val <= 0.0:
            raise ValueError(f"{name} must be finite and positive")


def _prepare_clamped_command(
    yaw: float,
    forward: float,
    climb: float,
    heading_deg: float,
    *,
    dt: float | None,
    max_yaw_rate_dps: float | None,
) -> tuple[float, float, float, float, float, list[str]] | None:
    """Clamp normalized axes to [-1, 1] and project the signed horizontal unit ray (ux, uy).

    Returns `None` if heading projection overflows to a non-finite angle.
    """
    reasons: list[str] = []
    yaw_c = max(-1.0, min(1.0, float(yaw)))
    forward_c = max(-1.0, min(1.0, float(forward)))
    climb_c = max(-1.0, min(1.0, float(climb)))
    if yaw_c != yaw or forward_c != forward or climb_c != climb:
        reasons.append("command_out_of_range")
    move_heading_deg = (
        heading_deg + yaw_c * max_yaw_rate_dps * dt
        if dt is not None and max_yaw_rate_dps is not None
        else heading_deg
    )
    if not math.isfinite(move_heading_deg):
        return None
    h = math.radians(move_heading_deg)
    if not math.isfinite(h):
        return None
    sign = 1.0 if forward_c > 0.0 else (-1.0 if forward_c < 0.0 else 0.0)
    ux = sign * math.sin(h)
    uy = sign * math.cos(h)
    return yaw_c, forward_c, climb_c, ux, uy, reasons


def _clamp_default_envelope(
    env: SafetyEnvelope,
    *,
    yaw: float,
    forward: float,
    climb: float,
    east: float,
    north: float,
    heading_deg: float,
    altitude_m: float,
    lookahead_m: float = DEFAULT_LOOKAHEAD_M,
    dt: float | None = None,
    max_speed_mps: float | None = None,
    max_climb_mps: float | None = None,
    max_yaw_rate_dps: float | None = None,
) -> tuple[float, float, float, tuple[str, ...]] | None:
    """Validate finite inputs & step limits and clamp (yaw, forward, climb) against `env`.

    Returns `None` when any numeric input, optional limit, or projected heading is non-finite
    (caller emits `non_finite_input`); raises `ValueError` if any supplied step limit is non-positive.
    """
    numeric_values = (yaw, forward, climb, east, north, heading_deg, altitude_m)
    optional_limits = (dt, max_speed_mps, max_climb_mps, max_yaw_rate_dps)
    if any(not _is_finite_number(v) for v in numeric_values) or any(
        v is not None and not _is_finite_number(v) for v in optional_limits
    ):
        return None
    _validate_step_limits(dt, max_speed_mps, max_climb_mps, max_yaw_rate_dps)
    prepared = _prepare_clamped_command(
        yaw, forward, climb, heading_deg, dt=dt, max_yaw_rate_dps=max_yaw_rate_dps
    )
    if prepared is None:
        return None
    yaw_c, forward_c, climb_c, ux, uy, reasons = prepared
    forward_c, horiz_reasons = _clamp_horizontal_geofence(
        env,
        east,
        north,
        ux,
        uy,
        forward_c,
        lookahead_m=lookahead_m,
        dt=dt,
        max_speed_mps=max_speed_mps,
    )
    reasons.extend(horiz_reasons)
    climb_c, alt_reasons = _clamp_altitude_bounds(
        env,
        altitude_m,
        climb_c,
        dt=dt,
        max_climb_mps=max_climb_mps,
    )
    reasons.extend(alt_reasons)
    return yaw_c, forward_c, climb_c, tuple(reasons)

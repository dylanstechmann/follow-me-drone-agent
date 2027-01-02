"""Pure-stdlib 2D geofence geometry, safety envelope, and finite-value helpers.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Pure-stdlib leaf module of the acyclic 4-module `safety_supervisor` stack
(`safety_geometry` -> `safety_audit` & `safety_wind` -> `safety_supervisor`).
Zero imports from `follow_me.*`, `sitl_*`, `council`, or `sim`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

__all__ = (
    "SafetyEnvelope",
    "corridor_envelope",
    "corridor_polygon_en",
    "point_in_polygon",
    "segment_in_polygon",
    "segment_outside_polygon",
)

_EDGE_TOL: Final[float] = 1e-9
_EPS: Final[float] = 1e-9
DEFAULT_LOOKAHEAD_M: Final[float] = 0.5
_CORRIDOR_MAX_COORD: Final[float] = 1e100
_CORRIDOR_MIN_CAP_SEGMENTS: Final[int] = 4
_CORRIDOR_MAX_CAP_SEGMENTS: Final[int] = 32
_CORRIDOR_MAX_VERTICES: Final[int] = 256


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


def _should_swap_closer(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> bool:
    """Return True if endpoint (x2, y2) is closer to (px, py) than (x1, y1), with canonical tie-break."""
    d1_x, d1_y = abs(px - x1), abs(py - y1)
    d2_x, d2_y = abs(px - x2), abs(py - y2)
    dist1 = math.hypot(d1_x, d1_y) if (math.isfinite(d1_x) and math.isfinite(d1_y)) else math.inf
    dist2 = math.hypot(d2_x, d2_y) if (math.isfinite(d2_x) and math.isfinite(d2_y)) else math.inf
    if not (math.isfinite(dist1) and math.isfinite(dist2)):
        d1_x, d1_y = abs(0.5 * px - 0.5 * x1), abs(0.5 * py - 0.5 * y1)
        d2_x, d2_y = abs(0.5 * px - 0.5 * x2), abs(0.5 * py - 0.5 * y2)
        dist1 = math.hypot(d1_x, d1_y) if (math.isfinite(d1_x) and math.isfinite(d1_y)) else math.inf
        dist2 = math.hypot(d2_x, d2_y) if (math.isfinite(d2_x) and math.isfinite(d2_y)) else math.inf
        if not (math.isfinite(dist1) and math.isfinite(dist2)):
            dist1 = math.hypot(0.5 * d1_x, 0.5 * d1_y)
            dist2 = math.hypot(0.5 * d2_x, 0.5 * d2_y)
    return dist2 < dist1 or (dist2 == dist1 and (x2, y2) < (x1, y1))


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

    # Anchor at the closer endpoint to avoid catastrophic cancellation on long edges.
    if _should_swap_closer(px, py, ax, ay, bx, by):
        ax, ay, bx, by = bx, by, ax, ay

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
    dist_a = math.hypot(px_a, py_a)
    if math.isfinite(dist_a) and dist_a <= eps_s:
        return True
    if seg_len <= eps_s:
        return None if not math.isfinite(dist_a) else dist_a <= eps_s
    # Exact power-of-2 scaling avoids mantissa rounding loss in dx / seg_len.
    _, exp = math.frexp(seg_len)
    dx_s = math.ldexp(dx, -exp)
    dy_s = math.ldexp(dy, -exp)
    sl_s = math.ldexp(seg_len, -exp)
    perp = abs(px_a * dy_s - py_a * dx_s) / sl_s
    proj = (px_a * dx_s + py_a * dy_s) / sl_s
    if not (math.isfinite(perp) and math.isfinite(proj)):
        return None
    return perp <= eps_s and -eps_s <= proj <= seg_len + eps_s


def _point_on_segment(
    px: float, py: float, ax: float, ay: float, bx: float, by: float, tol: float = _EDGE_TOL
) -> bool:
    return _point_on_segment_checked(px, py, ax, ay, bx, by, tol=tol) is True


def _polygon_area(polygon: tuple[tuple[float, float], ...]) -> float:
    n = len(polygon)
    if n < 3:
        return 0.0
    verts: list[tuple[float, float]] = []
    for vx, vy in polygon:
        if not (_is_finite_number(vx) and _is_finite_number(vy)):
            return math.nan
        verts.append((float(vx), float(vy)))
    ox, oy = verts[0]
    shifted: list[tuple[float, float]] = []
    shift_ok = True
    for vx, vy in verts:
        sx, sy = vx - ox, vy - oy
        if not (math.isfinite(sx) and math.isfinite(sy)):
            shift_ok = False
            break
        shifted.append((sx, sy))
    pts = shifted if shift_ok else verts
    max_x = max(abs(x) for x, _ in pts)
    max_y = max(abs(y) for _, y in pts)
    if max_x == 0.0 or max_y == 0.0:
        return 0.0
    _, exp_x = math.frexp(max_x)
    _, exp_y = math.frexp(max_y)
    area2 = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        x1_s = math.ldexp(x1, -exp_x)
        y1_s = math.ldexp(y1, -exp_y)
        x2_s = math.ldexp(x2, -exp_x)
        y2_s = math.ldexp(y2, -exp_y)
        area2 += x1_s * y2_s - x2_s * y1_s
    scaled_area = 0.5 * abs(area2)
    if scaled_area == 0.0:
        return 0.0
    try:
        return math.ldexp(scaled_area, exp_x + exp_y)
    except OverflowError:
        return math.inf


def _segments_intersect(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> bool:
    """Return True if closed segments AB and CD intersect or touch."""
    if not all(_is_finite_number(v) for v in (ax, ay, bx, by, cx, cy, dx, dy)):
        return False
    ax, ay = float(ax), float(ay)
    bx, by = float(bx), float(by)
    cx, cy = float(cx), float(cy)
    dx, dy = float(dx), float(dy)
    ab_min_x, ab_max_x = (ax, bx) if ax <= bx else (bx, ax)
    ab_min_y, ab_max_y = (ay, by) if ay <= by else (by, ay)
    cd_min_x, cd_max_x = (cx, dx) if cx <= dx else (dx, cx)
    cd_min_y, cd_max_y = (cy, dy) if cy <= dy else (dy, cy)
    if (
        (ab_max_x < cd_min_x and (cd_min_x - ab_max_x) > _EDGE_TOL)
        or (cd_max_x < ab_min_x and (ab_min_x - cd_max_x) > _EDGE_TOL)
        or (ab_max_y < cd_min_y and (cd_min_y - ab_max_y) > _EDGE_TOL)
        or (cd_max_y < ab_min_y and (ab_min_y - cd_max_y) > _EDGE_TOL)
    ):
        return False
    if (
        _point_on_segment(cx, cy, ax, ay, bx, by)
        or _point_on_segment(dx, dy, ax, ay, bx, by)
        or _point_on_segment(ax, ay, cx, cy, dx, dy)
        or _point_on_segment(bx, by, cx, cy, dx, dy)
    ):
        return True
    s_bx, s_by = bx - ax, by - ay
    s_cx, s_cy = cx - ax, cy - ay
    s_dx, s_dy = dx - ax, dy - ay
    if (
        math.isfinite(s_bx)
        and math.isfinite(s_by)
        and math.isfinite(s_cx)
        and math.isfinite(s_cy)
        and math.isfinite(s_dx)
        and math.isfinite(s_dy)
    ):
        p_ax, p_ay = 0.0, 0.0
        p_bx, p_by = s_bx, s_by
        p_cx, p_cy = s_cx, s_cy
        p_dx, p_dy = s_dx, s_dy
    else:
        p_ax, p_ay = ax, ay
        p_bx, p_by = bx, by
        p_cx, p_cy = cx, cy
        p_dx, p_dy = dx, dy
    max_x = max(abs(p_ax), abs(p_bx), abs(p_cx), abs(p_dx))
    max_y = max(abs(p_ay), abs(p_by), abs(p_cy), abs(p_dy))
    if max_x == 0.0 or max_y == 0.0:
        return False
    _, exp_x = math.frexp(max_x)
    _, exp_y = math.frexp(max_y)
    ax_s = math.ldexp(p_ax, -exp_x - 1)
    bx_s = math.ldexp(p_bx, -exp_x - 1)
    cx_s = math.ldexp(p_cx, -exp_x - 1)
    dx_s = math.ldexp(p_dx, -exp_x - 1)
    ay_s = math.ldexp(p_ay, -exp_y - 1)
    by_s = math.ldexp(p_by, -exp_y - 1)
    cy_s = math.ldexp(p_cy, -exp_y - 1)
    dy_s = math.ldexp(p_dy, -exp_y - 1)
    abx, aby = bx_s - ax_s, by_s - ay_s
    cdx, cdy = dx_s - cx_s, dy_s - cy_s
    d1 = abx * (cy_s - ay_s) - aby * (cx_s - ax_s)
    d2 = abx * (dy_s - ay_s) - aby * (dx_s - ax_s)
    d3 = cdx * (ay_s - cy_s) - cdy * (ax_s - cx_s)
    d4 = cdx * (by_s - cy_s) - cdy * (bx_s - cx_s)
    return (
        ((d1 > 0.0 and d2 < 0.0) or (d1 < 0.0 and d2 > 0.0))
        and ((d3 > 0.0 and d4 < 0.0) or (d3 < 0.0 and d4 > 0.0))
    )


def _is_strictly_convex_simple(verts: tuple[tuple[float, float], ...]) -> bool:
    """Fast O(V) certificate for strictly convex, non-self-intersecting polygons (winding ±1)."""
    n = len(verts)
    if n < 3:
        return False
    sign = 0
    total_turn = 0.0
    for i in range(n):
        ax, ay = verts[i]
        bx, by = verts[(i + 1) % n]
        cx, cy = verts[(i + 2) % n]
        ux, uy = bx - ax, by - ay
        vx, vy = cx - bx, cy - by
        lu = math.hypot(ux, uy)
        lv = math.hypot(vx, vy)
        if not (math.isfinite(lu) and math.isfinite(lv)) or lu <= _EDGE_TOL or lv <= _EDGE_TOL:
            return False
        cross = ux * vy - uy * vx
        dot = ux * vx + uy * vy
        if not (math.isfinite(cross) and math.isfinite(dot)):
            return False
        scale = lu * lv
        if not math.isfinite(scale) or abs(cross) <= _EDGE_TOL * scale:
            return False
        cur = 1 if cross > 0.0 else -1
        if sign == 0:
            sign = cur
        elif cur != sign:
            return False
        total_turn += math.atan2(cross, dot)
    return abs(abs(total_turn) - 2.0 * math.pi) < 1e-3


def _is_simple_polygon(polygon: tuple[tuple[float, float], ...]) -> bool:
    """Return True if polygon has non-zero edges, no 180-deg foldbacks, and no self-intersections."""
    n = len(polygon)
    verts = tuple((float(vx), float(vy)) for vx, vy in polygon)
    for i in range(n):
        x1, y1 = verts[i]
        x2, y2 = verts[(i + 1) % n]
        if math.hypot(x2 - x1, y2 - y1) <= _EDGE_TOL:
            return False
    if _is_strictly_convex_simple(verts):
        return True
    for i in range(n):
        ax, ay = verts[i]
        bx, by = verts[(i + 1) % n]
        cx, cy = verts[(i + 2) % n]
        # Adjacent edges folding back onto each other (180-degree spike)
        if _point_on_segment(cx, cy, ax, ay, bx, by) or _point_on_segment(ax, ay, bx, by, cx, cy):
            return False
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            ex1, ey1 = verts[j]
            ex2, ey2 = verts[(j + 1) % n]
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
        if _should_swap_closer(ax, ay, x1, y1, x2, y2):
            x1, y1, x2, y2 = x2, y2, x1, y1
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
        if point_in_polygon(mx, my, polygon) and point_in_polygon(ex, ey, polygon):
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
        if not _point_in_polygon_impl(
            mx, my, polygon, on_boundary=True, on_error=True
        ) and not _point_strictly_in_polygon(ex, ey, polygon):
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
    if not isinstance(home_en, (tuple, list)) or len(home_en) != 2:
        return 0.0
    hx, hy = home_en[0], home_en[1]
    if not all(_is_finite_number(v) for v in (east, north, ux, uy, hx, hy, max_radius_m)):
        return 0.0
    east, north = float(east), float(north)
    ux, uy = float(ux), float(uy)
    hx, hy = float(hx), float(hy)
    max_radius_m = float(max_radius_m)
    if max_radius_m <= 0.0:
        return 0.0
    de = east - hx
    dn = north - hy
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


def _validate_polygon(
    polygon: tuple[tuple[float, float], ...], name: str
) -> tuple[tuple[float, float], ...]:
    if not isinstance(polygon, tuple):
        raise ValueError(f"{name} must be a tuple of at least 3 vertices")
    if len(polygon) < 3:
        raise ValueError(f"{name} must have at least 3 vertices")
    verts_list: list[tuple[float, float]] = []
    for idx, vertex in enumerate(polygon):
        if not isinstance(vertex, tuple) or len(vertex) != 2:
            raise ValueError(f"{name}[{idx}] must be a 2-tuple (east, north)")
        vx = _check_finite(vertex[0], f"{name}[{idx}][0]")
        vy = _check_finite(vertex[1], f"{name}[{idx}][1]")
        verts_list.append((vx, vy))
    verts = tuple(verts_list)
    area = _polygon_area(verts)
    if not (area > _EDGE_TOL):
        raise ValueError(f"{name} must have positive area")
    if not _is_simple_polygon(verts):
        raise ValueError(f"{name} must be a simple (non-self-intersecting) polygon")
    return verts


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
        max_r = _check_finite_positive(self.max_radius_m, "max_radius_m")
        min_alt = _check_finite(self.min_altitude_m, "min_altitude_m")
        max_alt = _check_finite(self.max_altitude_m, "max_altitude_m")
        if min_alt < 0.0 or min_alt >= max_alt:
            raise ValueError("need 0 <= min_altitude_m < max_altitude_m")
        if not isinstance(self.home_en, tuple) or len(self.home_en) != 2:
            raise ValueError("home_en must be a 2-tuple (east, north)")
        home_e = _check_finite(self.home_en[0], "home_en[0]")
        home_n = _check_finite(self.home_en[1], "home_en[1]")
        poly_f = (
            _validate_polygon(self.polygon_en, "polygon_en")
            if self.polygon_en is not None
            else None
        )
        if not isinstance(self.exclusion_polygons_en, tuple):
            raise ValueError("exclusion_polygons_en must be a tuple of polygons")
        excls_f = tuple(
            _validate_polygon(excl, f"exclusion_polygons_en[{idx}]")
            for idx, excl in enumerate(self.exclusion_polygons_en)
        )
        object.__setattr__(self, "max_radius_m", max_r)
        object.__setattr__(self, "min_altitude_m", min_alt)
        object.__setattr__(self, "max_altitude_m", max_alt)
        object.__setattr__(self, "home_en", (home_e, home_n))
        object.__setattr__(self, "polygon_en", poly_f)
        object.__setattr__(self, "exclusion_polygons_en", excls_f)

    def distance_from_home(self, east: float, north: float) -> float:
        try:
            east_f = float(east)
            north_f = float(north)
        except OverflowError:
            return math.inf
        return math.hypot(east_f - self.home_en[0], north_f - self.home_en[1])

    def inside_radius(self, east: float, north: float) -> bool:
        if not (_is_finite_number(east) and _is_finite_number(north)):
            return False
        dist = self.distance_from_home(float(east), float(north))
        return math.isfinite(dist) and dist <= self.max_radius_m + _EDGE_TOL

    def inside_geofence(self, east: float, north: float) -> bool:
        if not (_is_finite_number(east) and _is_finite_number(north)):
            return False
        east_f, north_f = float(east), float(north)
        if not self.inside_radius(east_f, north_f):
            return False
        if self.polygon_en is not None and not point_in_polygon(east_f, north_f, self.polygon_en):
            return False
        for excl in self.exclusion_polygons_en:
            if _point_strictly_in_polygon(east_f, north_f, excl):
                return False
        return True


def _cross2d(
    o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _convex_hull_ccw(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Andrew's monotone-chain strictly convex CCW hull over finite 2D points."""
    pts = sorted(set(points))
    if len(pts) <= 1:
        return list(pts)
    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and _cross2d(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and _cross2d(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _prune_near_collinear_ccw(
    hull: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], ...]:
    """Remove near-duplicate or collinear vertices from a CCW convex polygon without shrinking it."""
    verts = list(hull)
    changed = True
    while changed and len(verts) > 3:
        changed = False
        n = len(verts)
        for i in range(n):
            a = verts[(i - 1) % n]
            b = verts[i]
            c = verts[(i + 1) % n]
            if math.hypot(b[0] - a[0], b[1] - a[1]) <= _EDGE_TOL or (
                _point_on_segment(b[0], b[1], a[0], a[1], c[0], c[1], tol=_EDGE_TOL)
            ):
                verts.pop(i)
                changed = True
                break
    return tuple(verts)


def _outer_tangent_corridor_ccw(
    base_hull: Sequence[tuple[float, float]],
    half_width_m: float,
    num_directions: int,
) -> tuple[tuple[float, float], ...]:
    """Intersect `num_directions` outer tangent half-planes {x : u_j · x <= max_p(u_j · p) + half_width_m}.

    Strictly encloses the Euclidean `half_width_m`-buffer of `base_hull` with at most `num_directions` vertices.
    """
    angles = [2.0 * math.pi * j / num_directions for j in range(num_directions)]
    normals = [(math.cos(a), math.sin(a)) for a in angles]
    m_hull = len(base_hull)
    if m_hull <= 2:
        offsets = [
            max(nx * px + ny * py for px, py in base_hull) + half_width_m
            for nx, ny in normals
        ]
    else:
        # Rotating-calipers O(K + M) support computation over CCW convex base_hull.
        # Advance using translation-invariant edge projections so far-from-origin hulls
        # never stall prematurely on float64 cancellation of absolute dot products.
        offsets = []
        nx0, ny0 = normals[0]
        idx = max(range(m_hull), key=lambda k: nx0 * base_hull[k][0] + ny0 * base_hull[k][1])
        for nx, ny in normals:
            steps = 0
            while steps < m_hull:
                nxt = (idx + 1) % m_hull
                edge_proj = (
                    nx * (base_hull[nxt][0] - base_hull[idx][0])
                    + ny * (base_hull[nxt][1] - base_hull[idx][1])
                )
                if edge_proj >= 0.0:
                    idx = nxt
                    steps += 1
                else:
                    break
            offsets.append(nx * base_hull[idx][0] + ny * base_hull[idx][1] + half_width_m)
    # Exact intersection of cyclic adjacent outward-normal half-planes (guaranteed bounded and CCW).
    # For general convex support functions, clip a bounding box by every half-plane via Sutherland-Hodgman.
    bound = max(abs(d) for d in offsets) * 2.0 + half_width_m * 4.0 + 10.0
    poly: list[tuple[float, float]] = [
        (-bound, -bound),
        (bound, -bound),
        (bound, bound),
        (-bound, bound),
    ]
    for (nx, ny), d in zip(normals, offsets):
        if not poly:
            break
        out: list[tuple[float, float]] = []
        n = len(poly)
        for i in range(n):
            a = poly[i]
            b = poly[(i + 1) % n]
            da = nx * a[0] + ny * a[1] - d
            db = nx * b[0] + ny * b[1] - d
            in_a = da <= 1e-12
            in_b = db <= 1e-12
            if in_a and in_b:
                out.append(b)
            elif in_a and not in_b:
                denom = da - db
                if denom != 0.0:
                    t = da / denom
                    out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            elif not in_a and in_b:
                denom = da - db
                if denom != 0.0:
                    t = da / denom
                    out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
                out.append(b)
        poly = out
    return _prune_near_collinear_ccw(_convex_hull_ccw(poly))


_CORRIDOR_MAX_WAYPOINTS = 10_000


def _corridor_polygon_en_raw(
    waypoints: Sequence[tuple[float, float]],
    half_width_m: float,
    *,
    cap_segments: int = 8,
    max_vertices: int = _CORRIDOR_MAX_VERTICES,
) -> tuple[tuple[float, float], ...]:
    if isinstance(waypoints, (str, bytes, bytearray, memoryview)) or not isinstance(
        waypoints, Sequence
    ):
        raise ValueError("waypoints must be a non-empty sequence of (east, north) 2-tuples")
    if len(waypoints) < 1:
        raise ValueError("waypoints must contain at least 1 (east, north) 2-tuple")
    if len(waypoints) > _CORRIDOR_MAX_WAYPOINTS:
        raise ValueError(f"waypoints must contain at most {_CORRIDOR_MAX_WAYPOINTS} items")
    hw = _check_finite_positive(half_width_m, "half_width_m")
    if hw > _CORRIDOR_MAX_COORD:
        raise ValueError(f"half_width_m must be <= {_CORRIDOR_MAX_COORD:g}")
    if isinstance(cap_segments, bool) or not isinstance(cap_segments, int):
        raise ValueError("cap_segments must be an integer")
    if not (_CORRIDOR_MIN_CAP_SEGMENTS <= cap_segments <= _CORRIDOR_MAX_CAP_SEGMENTS):
        raise ValueError(
            f"cap_segments must be in [{_CORRIDOR_MIN_CAP_SEGMENTS}, {_CORRIDOR_MAX_CAP_SEGMENTS}]"
        )
    if isinstance(max_vertices, bool) or not isinstance(max_vertices, int):
        raise ValueError("max_vertices must be an integer")
    if not (cap_segments <= max_vertices <= _CORRIDOR_MAX_VERTICES):
        raise ValueError(
            f"max_vertices must be in [{cap_segments}, {_CORRIDOR_MAX_VERTICES}]"
        )

    pts: list[tuple[float, float]] = []
    for idx, wp in enumerate(waypoints):
        if not isinstance(wp, tuple) or len(wp) != 2:
            raise ValueError(f"waypoints[{idx}] must be a 2-tuple (east, north)")
        e = _check_finite(wp[0], f"waypoints[{idx}][0]")
        n = _check_finite(wp[1], f"waypoints[{idx}][1]")
        if abs(e) > _CORRIDOR_MAX_COORD or abs(n) > _CORRIDOR_MAX_COORD:
            raise ValueError(
                f"waypoints[{idx}] coordinates must have magnitude <= {_CORRIDOR_MAX_COORD:g}"
            )
        pts.append((e, n))

    base_hull = _convex_hull_ccw(pts)
    if not base_hull:
        raise ValueError("waypoints produced empty convex hull")

    # Exact Minkowski sum of base_hull with the circumscribed regular cap_segments-gon of
    # radius hw / cos(pi / cap_segments). Its convex hull has at most len(base_hull) + cap_segments vertices.
    if len(base_hull) + cap_segments <= max_vertices:
        r_outer = hw / math.cos(math.pi / cap_segments)
        cap_offsets = [
            (
                r_outer * math.cos(2.0 * math.pi * j / cap_segments),
                r_outer * math.sin(2.0 * math.pi * j / cap_segments),
            )
            for j in range(cap_segments)
        ]
        stamped = [
            (vx + ox, vy + oy) for vx, vy in base_hull for ox, oy in cap_offsets
        ]
        poly = _prune_near_collinear_ccw(_convex_hull_ccw(stamped))
        if len(poly) > max_vertices:
            poly = _outer_tangent_corridor_ccw(base_hull, hw, max_vertices)
    else:
        poly = _outer_tangent_corridor_ccw(base_hull, hw, max_vertices)
    return poly


def corridor_polygon_en(
    waypoints: Sequence[tuple[float, float]],
    half_width_m: float,
    *,
    cap_segments: int = 8,
    max_vertices: int = _CORRIDOR_MAX_VERTICES,
) -> tuple[tuple[float, float], ...]:
    """Build a guaranteed-simple convex surveyed-route corridor polygon around ``waypoints``.

    Returns a CCW tuple of ``(east, north)`` vertices whose convex interior strictly contains
    every point within Euclidean distance ``half_width_m`` of every segment of ``waypoints``
    (including sharp hairpins, back-and-forth loops, and stationary single-waypoint inputs),
    capped at ``max_vertices`` (default 256, compatible with ``blackbox --envelope-file`` and
    ArduPilot ``MAV_MISSION_TYPE_FENCE``). To carve out interior no-fly zones inside a curved
    corridor, pass ``exclusion_polygons_en`` to :func:`corridor_envelope` or :class:`SafetyEnvelope`.
    """
    poly = _corridor_polygon_en_raw(
        waypoints,
        half_width_m,
        cap_segments=cap_segments,
        max_vertices=max_vertices,
    )
    return _validate_polygon(poly, "corridor_polygon_en")


def corridor_envelope(
    waypoints: Sequence[tuple[float, float]],
    half_width_m: float,
    *,
    min_altitude_m: float = 1.5,
    max_altitude_m: float = 30.0,
    home_en: tuple[float, float] | None = None,
    exclusion_polygons_en: tuple[tuple[tuple[float, float], ...], ...] = (),
    cap_segments: int = 8,
    max_vertices: int = _CORRIDOR_MAX_VERTICES,
) -> SafetyEnvelope:
    """Build a fail-closed :class:`SafetyEnvelope` whose inclusion polygon encloses ``waypoints`` by ``half_width_m``.

    Sets ``max_radius_m`` to enclose every corridor vertex relative to ``home_en`` (defaulting to
    ``waypoints[0]``) plus a 1.0 m margin so the circular fence never clips the surveyed corridor.
    """
    poly = _corridor_polygon_en_raw(
        waypoints,
        half_width_m,
        cap_segments=cap_segments,
        max_vertices=max_vertices,
    )
    if home_en is None:
        hx, hy = float(waypoints[0][0]), float(waypoints[0][1])
    else:
        if not isinstance(home_en, tuple) or len(home_en) != 2:
            raise ValueError("home_en must be a 2-tuple (east, north)")
        hx = _check_finite(home_en[0], "home_en[0]")
        hy = _check_finite(home_en[1], "home_en[1]")
        if abs(hx) > _CORRIDOR_MAX_COORD or abs(hy) > _CORRIDOR_MAX_COORD:
            raise ValueError(
                f"home_en coordinates must have magnitude <= {_CORRIDOR_MAX_COORD:g}"
            )
    max_r = max(math.hypot(vx - hx, vy - hy) for vx, vy in poly) + 1.0
    if not math.isfinite(max_r) or max_r <= 0.0:
        raise ValueError("corridor_envelope max_radius_m must be finite and positive")
    return SafetyEnvelope(
        max_radius_m=max_r,
        min_altitude_m=min_altitude_m,
        max_altitude_m=max_altitude_m,
        polygon_en=poly,
        home_en=(hx, hy),
        exclusion_polygons_en=exclusion_polygons_en,
    )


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
    east, north = float(east), float(north)
    ux, uy = float(ux), float(uy)
    forward = float(forward)
    lookahead_m = float(lookahead_m)
    dt_f = float(dt) if dt is not None else None
    max_speed_f = float(max_speed_mps) if max_speed_mps is not None else None
    reasons: list[str] = []
    dist = env.distance_from_home(east, north)
    step_aware_horiz = dt_f is not None and max_speed_f is not None
    if step_aware_horiz:
        assert dt_f is not None and max_speed_f is not None
        step_scale = max_speed_f * dt_f
        if not math.isfinite(dist) or dist > env.max_radius_m + _EDGE_TOL:
            forward = 0.0
            reasons.append("geofence_radius")
        elif forward != 0.0:
            req_dist = abs(forward) * step_scale
            safe_r = _max_safe_circle_distance(east, north, ux, uy, env.home_en, env.max_radius_m)
            if not math.isfinite(req_dist) or req_dist > safe_r + _EDGE_TOL:
                forward = (
                    0.0
                    if safe_r <= _EDGE_TOL or not math.isfinite(step_scale)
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
                if not math.isfinite(req_dist) or safe_p < req_dist - _EDGE_TOL:
                    forward = (
                        0.0
                        if safe_p <= _EDGE_TOL or not math.isfinite(step_scale)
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
                if not math.isfinite(req_dist) or safe_e < req_dist - _EDGE_TOL:
                    forward = (
                        0.0
                        if safe_e <= _EDGE_TOL or not math.isfinite(step_scale)
                        else math.copysign(min(abs(forward), safe_e / step_scale), forward)
                    )
                    reasons.append("geofence_exclusion")
    else:
        min_probe = min(0.25, lookahead_m)
        probe_dist = max(min_probe, abs(forward) * lookahead_m) if forward != 0.0 else 0.0
        next_e = east + probe_dist * ux
        next_n = north + probe_dist * uy

        if not math.isfinite(dist) or dist > env.max_radius_m + _EDGE_TOL:
            forward = 0.0
            reasons.append("geofence_radius")
        elif forward != 0.0:
            next_dist = (
                env.distance_from_home(next_e, next_n)
                if (math.isfinite(next_e) and math.isfinite(next_n))
                else math.inf
            )
            if (not math.isfinite(next_dist)) or (
                next_dist > env.max_radius_m + _EDGE_TOL and next_dist > dist
            ):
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
    altitude_m = float(altitude_m)
    climb = float(climb)
    dt_f = float(dt) if dt is not None else None
    max_climb_f = float(max_climb_mps) if max_climb_mps is not None else None
    reasons: list[str] = []
    if dt_f is not None and max_climb_f is not None:
        climb_scale = max_climb_f * dt_f
        if climb > 0.0:
            if altitude_m >= env.max_altitude_m - _EDGE_TOL:
                climb = 0.0
                reasons.append("altitude_ceiling")
            elif (
                not math.isfinite(climb_scale)
                or altitude_m + climb * climb_scale > env.max_altitude_m + _EDGE_TOL
            ):
                ratio = (
                    (env.max_altitude_m - altitude_m) / climb_scale
                    if math.isfinite(climb_scale)
                    else 0.0
                )
                climb = max(0.0, ratio) if math.isfinite(ratio) else 0.0
                reasons.append("altitude_ceiling")
        if climb < 0.0:
            if altitude_m <= env.min_altitude_m + _EDGE_TOL:
                climb = 0.0
                reasons.append("altitude_floor")
            elif (
                not math.isfinite(climb_scale)
                or altitude_m + climb * climb_scale < env.min_altitude_m - _EDGE_TOL
            ):
                ratio = (
                    (altitude_m - env.min_altitude_m) / climb_scale
                    if math.isfinite(climb_scale)
                    else 0.0
                )
                climb = -max(0.0, ratio) if math.isfinite(ratio) else 0.0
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
        if val is not None and float(val) <= 0.0:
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
    yaw_f, forward_f, climb_f = float(yaw), float(forward), float(climb)
    heading_f = float(heading_deg)
    dt_f = float(dt) if dt is not None else None
    max_yaw_f = float(max_yaw_rate_dps) if max_yaw_rate_dps is not None else None
    reasons: list[str] = []
    yaw_c = max(-1.0, min(1.0, yaw_f))
    forward_c = max(-1.0, min(1.0, forward_f))
    climb_c = max(-1.0, min(1.0, climb_f))
    if yaw_c != yaw_f or forward_c != forward_f or climb_c != climb_f:
        reasons.append("command_out_of_range")
    move_heading_deg = (
        heading_f + yaw_c * max_yaw_f * dt_f
        if dt_f is not None and max_yaw_f is not None
        else heading_f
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
    numeric_values = (yaw, forward, climb, east, north, heading_deg, altitude_m, lookahead_m)
    optional_limits = (dt, max_speed_mps, max_climb_mps, max_yaw_rate_dps)
    if any(not _is_finite_number(v) for v in numeric_values) or any(
        v is not None and not _is_finite_number(v) for v in optional_limits
    ):
        return None
    yaw_f, forward_f, climb_f = float(yaw), float(forward), float(climb)
    east_f, north_f = float(east), float(north)
    heading_f, altitude_f = float(heading_deg), float(altitude_m)
    lookahead_f = float(lookahead_m)
    dt_f = float(dt) if dt is not None else None
    max_speed_f = float(max_speed_mps) if max_speed_mps is not None else None
    max_climb_f = float(max_climb_mps) if max_climb_mps is not None else None
    max_yaw_f = float(max_yaw_rate_dps) if max_yaw_rate_dps is not None else None
    _validate_step_limits(dt_f, max_speed_f, max_climb_f, max_yaw_f)
    prepared = _prepare_clamped_command(
        yaw_f, forward_f, climb_f, heading_f, dt=dt_f, max_yaw_rate_dps=max_yaw_f
    )
    if prepared is None:
        return None
    yaw_c, forward_c, climb_c, ux, uy, reasons = prepared
    forward_c, horiz_reasons = _clamp_horizontal_geofence(
        env,
        east_f,
        north_f,
        ux,
        uy,
        forward_c,
        lookahead_m=lookahead_f,
        dt=dt_f,
        max_speed_mps=max_speed_f,
    )
    reasons.extend(horiz_reasons)
    climb_c, alt_reasons = _clamp_altitude_bounds(
        env,
        altitude_f,
        climb_c,
        dt=dt_f,
        max_climb_mps=max_climb_f,
    )
    reasons.extend(alt_reasons)
    return yaw_c, forward_c, climb_c, tuple(reasons)

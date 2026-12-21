"""The rider's motion: a constant-velocity Kalman filter over the fused estimates.

The council's estimates are relative to the drone, which moves, so the rider's own
velocity cannot be read from them alone. Given the drone's pose in a local frame
(meters east and north, and heading), which an autopilot reports and the simulation
knows, each estimate is placed in that frame and filtered there. The velocity is
then expressed in the drone's frame for the controller.

The local frame may drift slowly, as autopilot odometry does. The filter only needs
it to be consistent over a few seconds. East and north are filtered separately,
which is exact here because the estimates' variance is isotropic.
"""

import math
from dataclasses import dataclass

from follow_me.fusion import Estimate


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Pose:
    """The drone in a local frame: meters east and north, heading clockwise from north."""

    east: float
    north: float
    heading_deg: float

    def __post_init__(self) -> None:
        if not (
            _is_finite_number(self.east)
            and _is_finite_number(self.north)
            and _is_finite_number(self.heading_deg)
        ):
            raise ValueError("pose coordinates and heading must be finite")


@dataclass(frozen=True)
class Motion:
    """The rider's estimated velocity over the ground, in the drone's frame (+x forward, +y left)."""

    forward_mps: float
    left_mps: float
    sigma_mps: float  # one-sigma uncertainty of each component

    def __post_init__(self) -> None:
        if not (_is_finite_number(self.forward_mps) and _is_finite_number(self.left_mps)):
            raise ValueError("motion velocity components must be finite")
        if not _is_finite_number(self.sigma_mps) or self.sigma_mps < 0.0:
            raise ValueError("motion sigma_mps must be finite and non-negative")

    @property
    def speed_mps(self) -> float:
        return math.hypot(self.forward_mps, self.left_mps)


def to_local(pose: Pose, est: Estimate) -> tuple[float, float]:
    """A body-frame estimate as meters east and north in the pose's local frame."""
    h = math.radians(pose.heading_deg)
    # The nose points (sin h, cos h) in east and north, and the left side (-cos h, sin h).
    east = float(pose.east) + float(est.x) * math.sin(h) - float(est.y) * math.cos(h)
    north = float(pose.north) + float(est.x) * math.cos(h) + float(est.y) * math.sin(h)
    if not (math.isfinite(east) and math.isfinite(north)):
        raise ValueError("local position must be finite")
    return east, north


def to_body(pose: Pose, east: float, north: float) -> tuple[float, float]:
    """An east and north vector, such as a velocity, as forward and left of the pose's nose."""
    if not (_is_finite_number(east) and _is_finite_number(north)):
        raise ValueError("east and north components must be finite")
    east_f = float(east)
    north_f = float(north)
    h = math.radians(pose.heading_deg)
    fwd = east_f * math.sin(h) + north_f * math.cos(h)
    left = -east_f * math.cos(h) + north_f * math.sin(h)
    if not (math.isfinite(fwd) and math.isfinite(left)):
        raise ValueError("body vector must be finite")
    return fwd, left


class _Axis:
    """Position and velocity along one axis, with their 2x2 covariance."""

    def __init__(self, pos: float, pos_var: float, vel_var: float) -> None:
        self.pos, self.vel = float(pos), 0.0
        self.p00, self.p01, self.p11 = float(pos_var), 0.0, float(vel_var)

    def clone(self) -> "_Axis":
        copy = _Axis(self.pos, self.p00, self.p11)
        copy.vel = self.vel
        copy.p01 = self.p01
        return copy

    def predict(self, dt: float, q: float) -> None:
        dt_f = float(dt)
        try:
            dt2 = dt_f**2
            dt3 = dt_f**3
        except OverflowError as exc:
            raise ValueError("tracker prediction step overflowed") from exc
        pos = self.pos + self.vel * dt_f
        p00 = self.p00 + dt_f * (2.0 * self.p01 + dt_f * self.p11) + q * dt3 / 3.0
        p01 = self.p01 + dt_f * self.p11 + q * dt2 / 2.0
        p11 = self.p11 + q * dt_f
        if not (
            math.isfinite(pos)
            and math.isfinite(p00)
            and math.isfinite(p01)
            and math.isfinite(p11)
        ):
            raise ValueError("tracker prediction state must be finite")
        self.pos, self.p00, self.p01, self.p11 = pos, p00, p01, p11

    def update(self, z: float, r: float) -> None:
        r_f = float(r)
        s = self.p00 + r_f
        if not math.isfinite(s) or s <= 0.0:
            raise ValueError("tracker innovation variance must be finite and positive")
        k0, k1 = self.p00 / s, self.p01 / s
        innovation = float(z) - self.pos
        pos = self.pos + k0 * innovation
        vel = self.vel + k1 * innovation
        p00, p01, p11 = self.p00, self.p01, self.p11
        p00_new = (1.0 - k0) * p00
        if p00_new <= 0.0:
            p00_new = (r_f / s) * p00
            if p00_new <= 0.0:
                p00_new = min(p00, r_f)
        p01_new = (1.0 - k0) * p01
        p11_new = p11 - k1 * p01
        if not (
            math.isfinite(pos)
            and math.isfinite(vel)
            and math.isfinite(p00_new)
            and math.isfinite(p01_new)
            and math.isfinite(p11_new)
        ):
            raise ValueError("tracker update state must be finite")
        if p11_new < 0.0:
            p11_new = 0.0
        max_p01 = math.sqrt(p00_new) * math.sqrt(p11_new)
        if abs(p01_new) > max_p01:
            p01_new = math.copysign(max_p01, p01_new)
        self.pos, self.vel = pos, vel
        self.p00, self.p01, self.p11 = p00_new, p01_new, p11_new


class RiderTracker:
    def __init__(
        self,
        # How hard the rider may speed up, slow down or turn, as one sigma of a
        # white-noise acceleration. A guess for a skater; tune on real logs.
        accel_sigma_mps2: float = 1.5,
        # After this long without an estimate the velocity is stale: report none,
        # and start afresh at the next estimate.
        max_gap_s: float = 5.0,
        initial_speed_sigma_mps: float = 5.0,
    ) -> None:
        if (
            not _is_finite_number(accel_sigma_mps2)
            or not _is_finite_number(max_gap_s)
            or not _is_finite_number(initial_speed_sigma_mps)
            or accel_sigma_mps2 <= 0
            or max_gap_s <= 0
            or initial_speed_sigma_mps <= 0
        ):
            raise ValueError("tracker settings must be positive")
        try:
            q = float(accel_sigma_mps2) ** 2
            initial_vel_var = float(initial_speed_sigma_mps) ** 2
        except OverflowError as exc:
            raise ValueError("tracker settings must have finite squared variances") from exc
        if not (math.isfinite(q) and math.isfinite(initial_vel_var)):
            raise ValueError("tracker settings must have finite squared variances")
        self.q = q
        self.max_gap_s = float(max_gap_s)
        self.initial_vel_var = initial_vel_var
        self._axes: tuple[_Axis, _Axis] | None = None
        self._now: float | None = None
        self._measured: float | None = None  # when the last measurement used was taken

    def step(
        self, now: float, pose: Pose, estimate: Estimate | None, measured_at: float | None = None,
    ) -> Motion | None:
        """Take the estimate, if it is a new measurement, and return the rider's velocity
        in the drone's frame at `now`: None before the first estimate or after a gap.

        `measured_at` is when the estimate's measurement was taken (`now` if not given).
        The same measurement seen again, such as a 1 Hz phone fix on a 2 Hz loop, adds
        nothing. The estimate must be relative to the drone at `pose`, as the council's are.
        """
        if not _is_finite_number(now):
            raise ValueError("tick time must be finite")
        if measured_at is not None and not _is_finite_number(measured_at):
            raise ValueError("measured_at must be finite")
        now_f = float(now)
        if self._now is not None and now_f < self._now:
            raise ValueError("tick times must not go backwards")
        next_axes = self._axes
        next_measured = self._measured
        if estimate is not None:
            at = now_f if measured_at is None else float(measured_at)
            if next_measured is None or at > next_measured + 1e-9:
                east, north = to_local(pose, estimate)
                if next_axes is None or at - next_measured > self.max_gap_s:
                    next_axes = (
                        _Axis(east, estimate.variance, self.initial_vel_var),
                        _Axis(north, estimate.variance, self.initial_vel_var),
                    )
                else:
                    staged = (next_axes[0].clone(), next_axes[1].clone())
                    for axis, z in zip(staged, (east, north)):
                        axis.predict(at - next_measured, self.q)
                        axis.update(z, estimate.variance)
                    next_axes = staged
                next_measured = at
        if next_axes is None or now_f - next_measured > self.max_gap_s:
            self._now = now_f
            self._axes = next_axes
            self._measured = next_measured
            return None
        e, n = next_axes
        forward, left = to_body(pose, e.vel, n.vel)
        # The velocity is carried forward unchanged; its uncertainty grows until the next measurement.
        dt_since = max(0.0, now_f - next_measured)
        vel_var = max(0.0, max(e.p11, n.p11)) + self.q * dt_since
        if not math.isfinite(vel_var):
            raise ValueError("velocity variance must be finite")
        motion = Motion(forward, left, math.sqrt(vel_var))
        self._now = now_f
        self._axes = next_axes
        self._measured = next_measured
        return motion

    def predicted_estimate(self, now: float, pose: Pose) -> Estimate | None:
        """Read-only Kalman-predicted body-frame position estimate at `now`.

        Propagates (pos, vel, p00, p01, p11) from self._measured to `now` without
        mutating internal filter state, then projects back to the drone's body frame
        via to_body. Returns None before the first measurement or after max_gap_s.
        """
        if not _is_finite_number(now):
            raise ValueError("prediction time must be finite")
        if self._axes is None or self._measured is None:
            return None
        now_f = float(now)
        dt = now_f - self._measured
        if dt < -1e-9:
            raise ValueError("prediction time must not precede last measurement")
        dt = max(0.0, dt)
        if dt > self.max_gap_s:
            return None
        e, n = self._axes
        try:
            dt3 = dt**3
        except OverflowError as exc:
            raise ValueError("prediction step overflowed") from exc
        pos_e = e.pos + e.vel * dt
        pos_n = n.pos + n.vel * dt
        var_e = e.p00 + dt * (2.0 * e.p01 + dt * e.p11) + self.q * dt3 / 3.0
        var_n = n.p00 + dt * (2.0 * n.p01 + dt * n.p11) + self.q * dt3 / 3.0
        if not (
            math.isfinite(pos_e)
            and math.isfinite(pos_n)
            and math.isfinite(var_e)
            and math.isfinite(var_n)
        ):
            raise ValueError("predicted estimate must be finite")
        de = pos_e - float(pose.east)
        dn = pos_n - float(pose.north)
        if not (math.isfinite(de) and math.isfinite(dn)):
            raise ValueError("predicted relative position must be finite")
        x, y = to_body(pose, de, dn)
        return Estimate(x, y, max(var_e, var_n))

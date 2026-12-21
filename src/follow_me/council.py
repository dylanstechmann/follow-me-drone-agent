"""The council: one tick of sense -> context -> fusion -> mode -> control."""

import math
from dataclasses import dataclass, field

from follow_me.context import Conditions, apply_attention, attention
from follow_me.controller import Command, FollowController
from follow_me.fusion import Estimate, FuseReport, Reading, fuse_report
from follow_me.mode import Mode, ModeMachine
from follow_me.motion import Motion, Pose, RiderTracker
from follow_me.range_only import RangeCheckResult, RangeReading, check_range_consistency
from follow_me.sources import estimate_to_detection

DEFAULT_HFOV = 1.5708  # 90 degrees, a placeholder camera
DEFAULT_VFOV = 1.0472  # 60 degrees, a placeholder camera
# The speed an adapter would give a forward command of 1.0. A placeholder, the same
# as the simulation's limit; a real autopilot sets it.
DEFAULT_SPEED_SCALE_MPS = 10.0
# The controller sees the rider this many sigmas of the estimate's uncertainty closer
# than estimated, so the drone holds back further when it is less sure where the rider
# is. If the reported accuracy is honest, 2.5 one-sided sigmas keep the real rider
# outside the band's near edge about 99% of the time. An overconfident receiver
# defeats it, so the accuracy needs checking against real data.
DEFAULT_MARGIN_SIGMAS = 2.5
MIN_RANGE_M = 0.25  # the closest the controller is ever told the rider is


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def closer(est: Estimate, margin_m: float) -> Estimate:
    """The estimate moved margin_m toward the drone along its bearing, but not past MIN_RANGE_M."""
    if not _is_finite_number(margin_m) or margin_m < 0.0:
        raise ValueError("margin_m must be finite and non-negative")
    r = est.range
    if r == 0.0:
        return Estimate(MIN_RANGE_M, 0.0, est.variance)
    if not math.isfinite(r):
        raise ValueError("estimate range must be finite")
    target = max(r - float(margin_m), MIN_RANGE_M)
    s = target / r
    if not math.isfinite(s):
        return Estimate((est.x / r) * target, (est.y / r) * target, est.variance)
    return Estimate(est.x * s, est.y * s, est.variance)


def forward_feed(motion: Motion | None, speed_scale_mps: float) -> float:
    """The rider's speed along the drone's nose as a share of full-scale speed.

    It shrinks toward zero when the speed estimate is uncertain compared with the
    speed itself, so a standing rider seen through noisy fixes does not pull the drone.
    """
    if not _is_finite_number(speed_scale_mps) or speed_scale_mps <= 0.0:
        raise ValueError("speed_scale_mps must be finite and positive")
    if motion is None:
        return 0.0
    speed = motion.speed_mps
    if not math.isfinite(speed) or speed == 0.0:
        return 0.0
    scale_mps = float(speed_scale_mps)
    fwd = float(motion.forward_mps)
    sigma = float(motion.sigma_mps)
    scale = max(speed, sigma)
    if 1e-100 <= scale <= 1e100:
        v2 = speed**2
        feed = fwd * v2 / (v2 + sigma**2) / scale_mps
    else:
        sv = speed / scale
        ss = sigma / scale
        weight = (sv * sv) / (sv * sv + ss * ss)
        feed = (fwd / scale_mps) * weight
        if not math.isfinite(feed):
            feed = (fwd * weight) / scale_mps
    return feed if math.isfinite(feed) else 0.0


@dataclass(frozen=True)
class TickResult:
    estimate: Estimate | None
    mode: Mode
    gain_scale: float
    request_return_home: bool
    command: Command
    # How the tick was decided, for logs and the replay viewer. Not used for control.
    weights: dict[str, float] = field(default_factory=dict)  # attention multiplier per source
    fusion: FuseReport | None = None
    # The mode machine allows the caller to keep its previous command (dead reckoning).
    hold_last_command: bool = False
    # The rider's estimated velocity, when the caller gave the drone's pose.
    motion: Motion | None = None
    feed: float = 0.0  # the share of the forward command that came from the rider's speed
    margin: float = 0.0  # meters the controller was told the rider might be closer than estimated
    # Optional range-only consistency check outcome (BLE RSSI / ToF); None when unused.
    range_check: RangeCheckResult | None = None


class Council:
    def __init__(
        self,
        controller: FollowController | None = None,
        machine: ModeMachine | None = None,
        hfov_rad: float = DEFAULT_HFOV,
        vfov_rad: float = DEFAULT_VFOV,
        tracker: RiderTracker | None = None,
        speed_scale_mps: float = DEFAULT_SPEED_SCALE_MPS,
        feed_forward: bool = True,  # False gives the controller as it was before, for comparison
        margin_sigmas: float = DEFAULT_MARGIN_SIGMAS,  # 0 gives the controller before the margin
        follow_filtered: bool = False,  # opt-in: steer from Kalman-predicted position when pose is known
        close_approach_camera_gate_m: float | None = None,  # opt-in: block forward approach inside range without kept camera
    ) -> None:
        self.controller = controller or FollowController()
        self.machine = machine or ModeMachine()
        if not _is_finite_number(hfov_rad) or not 0.0 < hfov_rad < math.pi:
            raise ValueError("hfov_rad must be finite and in (0, pi)")
        if not _is_finite_number(vfov_rad) or not 0.0 < vfov_rad < math.pi:
            raise ValueError("vfov_rad must be finite and in (0, pi)")
        self.hfov_rad = hfov_rad
        self.vfov_rad = vfov_rad
        self.tracker = tracker or RiderTracker()
        if not _is_finite_number(speed_scale_mps) or speed_scale_mps <= 0.0:
            raise ValueError("speed_scale_mps must be positive")
        self.speed_scale_mps = speed_scale_mps
        self.feed_forward = feed_forward
        if not _is_finite_number(margin_sigmas) or margin_sigmas < 0.0:
            raise ValueError("margin_sigmas must not be negative")
        self.margin_sigmas = margin_sigmas
        self.follow_filtered = bool(follow_filtered)
        if close_approach_camera_gate_m is not None:
            if not _is_finite_number(close_approach_camera_gate_m) or close_approach_camera_gate_m <= 0.0:
                raise ValueError("close_approach_camera_gate_m must be finite and positive")
        self.close_approach_camera_gate_m = close_approach_camera_gate_m

    def tick(
        self,
        readings: list[Reading],
        conditions: Conditions,
        overrides: dict[str, float] | None = None,
        *,
        now: float,
        pose: Pose | None = None,
        range_readings: list[RangeReading] | None = None,
    ) -> TickResult:
        """One tick at time `now`, in seconds. The mode machine times losses with it.

        `pose` is the drone's pose in a local frame, from the autopilot or a simulation.
        With it, the council also estimates the rider's velocity.
        `range_readings` optionally checks the fused range against range-only sources
        (such as BLE RSSI or ToF), inflating uncertainty rather than pulling bearing.
        """
        weights = attention(conditions, overrides)
        report = fuse_report(apply_attention(readings, weights))
        fused = report.estimate
        range_check = None
        if fused is not None and range_readings:
            range_check = check_range_consistency(fused, range_readings, weights)
            if not range_check.consistent:
                inflated_var = fused.variance * range_check.variance_scale
                if not math.isfinite(inflated_var):
                    inflated_var = max(fused.variance, 1e300)
                fused = Estimate(fused.x, fused.y, inflated_var)
        status = self.machine.step(fused, now)
        motion = None
        if pose is not None:
            measured_at = now - report.age_s if fused is not None else None
            motion = self.tracker.step(now, pose, fused, measured_at)
        control_est = fused
        if self.follow_filtered and pose is not None and fused is not None:
            filtered = self.tracker.predicted_estimate(now, pose)
            if filtered is not None:
                if range_check is not None and not range_check.consistent:
                    control_est = Estimate(filtered.x, filtered.y, max(filtered.variance, fused.variance))
                else:
                    control_est = filtered
        detection = None
        feed = 0.0
        margin = 0.0
        if control_est is not None:
            margin = self.margin_sigmas * math.sqrt(control_est.variance)
            detection = estimate_to_detection(closer(control_est, margin), self.hfov_rad, self.vfov_rad)
            if self.feed_forward:
                feed = forward_feed(motion, self.speed_scale_mps)
        raw = self.controller.update(detection, feed)
        command = Command(
            yaw=raw.yaw * status.gain_scale,
            forward=raw.forward * status.gain_scale,
            climb=raw.climb * status.gain_scale,
        )
        if (
            self.close_approach_camera_gate_m is not None
            and control_est is not None
            and fused is not None
            and command.forward > 0.0
            and min(control_est.range, fused.range) <= self.close_approach_camera_gate_m
        ):
            camera_kept = any(
                reading.source == "camera" and state == "kept"
                for reading, state in zip(readings, report.status)
            )
            if not camera_kept:
                command = Command(yaw=command.yaw, forward=0.0, climb=command.climb)
        return TickResult(
            estimate=fused,
            mode=status.mode,
            gain_scale=status.gain_scale,
            request_return_home=status.request_return_home,
            command=command,
            weights=weights,
            fusion=report,
            hold_last_command=status.hold_last_command,
            motion=motion,
            feed=feed,
            margin=margin,
            range_check=range_check,
        )

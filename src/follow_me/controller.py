"""Follow controller: turns a tracked person's box into normalized flight commands.

Pure logic with no hardware, camera, or autopilot dependency. Outputs are
normalized to [-1, 1] so a later adapter can map them to real units (m/s, deg/s)
with limits set by the autopilot, not by this code alone.
"""

import math
from dataclasses import dataclass


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Detection:
    """A person box in normalized image coordinates (0..1, origin top-left)."""

    cx: float  # box center x
    cy: float  # box center y
    height: float  # box height as a fraction of frame height (distance proxy)

    def __post_init__(self) -> None:
        if not (_is_finite_number(self.cx) and _is_finite_number(self.cy)):
            raise ValueError("detection coordinates must be finite")
        if not _is_finite_number(self.height) or self.height < 0.0:
            raise ValueError("detection height must be finite and non-negative")
        object.__setattr__(self, "cx", float(self.cx))
        object.__setattr__(self, "cy", float(self.cy))
        object.__setattr__(self, "height", float(self.height))


@dataclass(frozen=True)
class Command:
    yaw: float  # turn toward (+) / away (-) from target
    forward: float  # approach (+) / back off (-)
    climb: float  # climb (+) / descend (-) to keep target framed

    def __post_init__(self) -> None:
        if not (
            _is_finite_number(self.yaw)
            and _is_finite_number(self.forward)
            and _is_finite_number(self.climb)
        ):
            raise ValueError("command components must be finite")
        object.__setattr__(self, "yaw", float(self.yaw))
        object.__setattr__(self, "forward", float(self.forward))
        object.__setattr__(self, "climb", float(self.climb))


def _clamp(value: float, limit: float) -> float:
    if not _is_finite_number(value) or not _is_finite_number(limit) or limit <= 0.0:
        return 0.0
    lim = float(limit)
    return max(-lim, min(lim, float(value)))


def altitude_hold_climb(
    desired_altitude_m: float,
    current_altitude_m: float,
    gain_per_m: float,
    *,
    max_command: float = 1.0,
) -> tuple[float, bool]:
    """Compute a clamped metric altitude-hold climb command and an overflow flag.

    Returns ``(climb_cmd, overflowed)``. Non-finite error or product overflow
    fails closed to ``(0.0, True)`` instead of raising or emitting NaN/Inf.
    """
    if not _is_finite_number(desired_altitude_m):
        raise ValueError("desired_altitude_m must be finite")
    if not _is_finite_number(current_altitude_m):
        raise ValueError("current_altitude_m must be finite")
    if not _is_finite_number(gain_per_m) or gain_per_m <= 0.0:
        raise ValueError("gain_per_m must be finite and positive")
    if not _is_finite_number(max_command) or max_command <= 0.0:
        raise ValueError("max_command must be finite and positive")
    err = float(desired_altitude_m) - float(current_altitude_m)
    if not math.isfinite(err):
        return 0.0, True
    raw = float(gain_per_m) * err
    if not math.isfinite(raw):
        return 0.0, True
    return _clamp(raw, float(max_command)), False


class FollowController:
    def __init__(
        self,
        target_height: float = 0.35,
        target_cy: float = 0.5,
        deadband: float = 0.05,
        gain: float = 2.0,
        max_command: float = 1.0,
        lost_frames_before_stop: int = 15,
    ) -> None:
        if not _is_finite_number(target_height) or target_height <= 0.0:
            raise ValueError("target_height must be finite and positive")
        if not _is_finite_number(target_cy):
            raise ValueError("target_cy must be finite")
        if not _is_finite_number(deadband) or deadband < 0.0:
            raise ValueError("deadband must be finite and non-negative")
        if not _is_finite_number(gain) or gain < 0.0:
            raise ValueError("gain must be finite and non-negative")
        if not _is_finite_number(max_command) or max_command <= 0.0:
            raise ValueError("max_command must be finite and positive")
        if (
            isinstance(lost_frames_before_stop, bool)
            or not isinstance(lost_frames_before_stop, int)
            or lost_frames_before_stop < 0
        ):
            raise ValueError("lost_frames_before_stop must be a non-negative integer")
        self.target_height = float(target_height)
        self.target_cy = float(target_cy)
        self.deadband = float(deadband)
        self.gain = float(gain)
        self.max_command = float(max_command)
        self.lost_frames_before_stop = lost_frames_before_stop
        self._lost_frames = 0

    def _apply_deadband(self, error: float) -> float:
        if abs(error) <= self.deadband:
            return 0.0
        # Subtract the deadband so the command ramps up from zero, not from a jump.
        return error - self.deadband if error > 0 else error + self.deadband

    def update(self, detection: Detection | None, forward_feed: float = 0.0) -> Command:
        """Return one command. Pass None when the person is not detected this frame.

        `forward_feed` is the rider's speed along the drone's nose as a share of the
        speed a forward command of 1.0 gives. It is added to the forward command, so
        the drone keeps pace with a moving rider instead of trailing until the box is
        small enough to ask for that speed.
        """
        if not _is_finite_number(forward_feed):
            raise ValueError("forward_feed must be finite")
        forward_feed = float(forward_feed)
        if detection is None:
            # Never chase a stale box: hold still on any loss. The counter is kept
            # so a later layer can escalate (e.g. return-to-home) after a long loss.
            self._lost_frames += 1
            return Command(0.0, 0.0, 0.0)

        self._lost_frames = 0

        # Image x error: person right of center (cx > 0.5) means yaw right.
        yaw_err = self._apply_deadband(detection.cx - 0.5)
        # Image y error: person below the setpoint means the drone is too high relative
        # to them, so it must descend to re-center (assumes a level, fixed camera).
        climb_err = self._apply_deadband(detection.cy - self.target_cy)
        # Box too small means too far: approach. Box too big means too close: back off.
        dist_err = self._apply_deadband(self.target_height - detection.height)
        if forward_feed > 0:
            # Fade the approaching part out across the deadband, so a rider who stops is
            # not run into while the speed estimate catches up. Backing away from a rider
            # who comes toward the drone keeps its full strength.
            far_edge = self.target_height - self.deadband
            near_edge = self.target_height + self.deadband
            band = near_edge - far_edge
            if not math.isfinite(band) or band <= 0.0:
                fade = 1.0 if detection.height < self.target_height else 0.0
            else:
                ratio = (near_edge - detection.height) / band
                fade = min(1.0, max(0.0, ratio)) if math.isfinite(ratio) else 0.0
            forward_feed *= fade

        return Command(
            yaw=_clamp(self.gain * yaw_err, self.max_command),
            forward=_clamp(self.gain * dist_err + forward_feed, self.max_command),
            climb=_clamp(-self.gain * climb_err, self.max_command),
        )

"""Isolated 3D climb + constant/gust wind kinematic verification harness.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Pure-stdlib module of the acyclic 4-module `safety_supervisor` stack
(`safety_geometry` -> `safety_audit` & `safety_wind` -> `safety_supervisor`).
Leaves `sim.py`'s 2D defaults untouched. Simplified point-mass kinematics only;
not PX4/ArduPilot SITL and not aerodynamics validation. Zero `sitl_*` or
upward `safety_supervisor` imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

import follow_me.safety_audit as _safety_audit
import follow_me.safety_geometry as _safety_geometry
from follow_me.companion import offset_estimate
from follow_me.context import Conditions
from follow_me.controller import Command, Detection
from follow_me.council import Council
from follow_me.fusion import Reading
from follow_me.motion import Pose
from follow_me.sim import RiderFix

__all__ = (
    "DroneState3D",
    "Limits3D",
    "Sim3DTick",
    "WindProfile",
    "simulate_3d_wind",
)


class _WindSupervisor(Protocol):
    """Minimal supervisor contract used by `simulate_3d_wind()`."""

    envelope: _safety_geometry.SafetyEnvelope

    def filter(
        self,
        command: Command,
        pose: Pose,
        altitude_m: float,
        manual_kill: bool,
        *,
        dt: float | None = None,
        max_speed_mps: float | None = None,
        max_climb_mps: float | None = None,
        max_yaw_rate_dps: float | None = None,
    ) -> _safety_audit.SafeCommand: ...


class _DefaultWindSupervisor:
    """Default envelope + latching-kill supervisor matching default `SafetySupervisor()`."""

    def __init__(self) -> None:
        self.envelope = _safety_geometry.SafetyEnvelope()
        self.lookahead_m = 0.5
        self._kill_latched = False

    def filter(
        self,
        command: Command,
        pose: Pose,
        altitude_m: float,
        manual_kill: bool,
        *,
        dt: float | None = None,
        max_speed_mps: float | None = None,
        max_climb_mps: float | None = None,
        max_yaw_rate_dps: float | None = None,
    ) -> _safety_audit.SafeCommand:
        if manual_kill:
            self._kill_latched = True
        if self._kill_latched:
            return _safety_audit.SafeCommand(
                command=Command(0.0, 0.0, 0.0),
                clamped=True,
                kill_latched=True,
                reasons=("manual_kill_latched",),
            )
        numeric_values = (
            command.yaw,
            command.forward,
            command.climb,
            pose.east,
            pose.north,
            pose.heading_deg,
            altitude_m,
        )
        optional_limits = (dt, max_speed_mps, max_climb_mps, max_yaw_rate_dps)
        if any(not _safety_geometry._is_finite_number(v) for v in numeric_values) or any(
            v is not None and not _safety_geometry._is_finite_number(v) for v in optional_limits
        ):
            return _safety_audit.SafeCommand(
                command=Command(0.0, 0.0, 0.0),
                clamped=True,
                kill_latched=False,
                reasons=("non_finite_input",),
            )
        for name, val in (
            ("dt", dt),
            ("max_speed_mps", max_speed_mps),
            ("max_climb_mps", max_climb_mps),
            ("max_yaw_rate_dps", max_yaw_rate_dps),
        ):
            if val is not None and val <= 0.0:
                raise ValueError(f"{name} must be finite and positive")

        reasons: list[str] = []
        yaw = max(-1.0, min(1.0, float(command.yaw)))
        forward = max(-1.0, min(1.0, float(command.forward)))
        climb = max(-1.0, min(1.0, float(command.climb)))
        if yaw != command.yaw or forward != command.forward or climb != command.climb:
            reasons.append("command_out_of_range")

        move_heading_deg = (
            pose.heading_deg + yaw * max_yaw_rate_dps * dt
            if dt is not None and max_yaw_rate_dps is not None
            else pose.heading_deg
        )
        h = math.radians(move_heading_deg)
        sign = 1.0 if forward > 0.0 else (-1.0 if forward < 0.0 else 0.0)
        ux = sign * math.sin(h)
        uy = sign * math.cos(h)

        forward, horiz_reasons = _safety_geometry._clamp_horizontal_geofence(
            self.envelope,
            pose.east,
            pose.north,
            ux,
            uy,
            forward,
            lookahead_m=self.lookahead_m,
            dt=dt,
            max_speed_mps=max_speed_mps,
        )
        reasons.extend(horiz_reasons)
        climb, alt_reasons = _safety_geometry._clamp_altitude_bounds(
            self.envelope,
            altitude_m,
            climb,
            dt=dt,
            max_climb_mps=max_climb_mps,
        )
        reasons.extend(alt_reasons)
        return _safety_audit.SafeCommand(
            command=Command(yaw=yaw, forward=forward, climb=climb),
            clamped=bool(reasons),
            kill_latched=False,
            reasons=tuple(reasons),
        )


@dataclass(frozen=True)
class WindProfile:
    """Synthetic 3D wind disturbance: constant vector plus optional timed gust."""

    east_mps: float = 0.0
    north_mps: float = 0.0
    up_mps: float = 0.0
    gust_east_mps: float = 0.0
    gust_north_mps: float = 0.0
    gust_up_mps: float = 0.0
    gust_start_s: float = 0.0
    gust_end_s: float = 0.0

    def __post_init__(self) -> None:
        for field_name in (
            "east_mps",
            "north_mps",
            "up_mps",
            "gust_east_mps",
            "gust_north_mps",
            "gust_up_mps",
            "gust_start_s",
            "gust_end_s",
        ):
            _safety_geometry._check_finite(getattr(self, field_name), field_name)
        if self.gust_end_s < self.gust_start_s:
            raise ValueError("gust_end_s must be >= gust_start_s")

    def at(self, t: float) -> tuple[float, float, float]:
        if self.gust_end_s > self.gust_start_s and self.gust_start_s <= t <= self.gust_end_s:
            return (
                self.east_mps + self.gust_east_mps,
                self.north_mps + self.gust_north_mps,
                self.up_mps + self.gust_up_mps,
            )
        return (self.east_mps, self.north_mps, self.up_mps)


@dataclass(frozen=True)
class Limits3D:
    """Placeholder 3D point-mass speed limits (not an aerodynamic model)."""

    max_speed_mps: float = 10.0
    max_yaw_rate_dps: float = 90.0
    max_climb_mps: float = 3.0

    def __post_init__(self) -> None:
        _safety_geometry._check_finite_positive(self.max_speed_mps, "max_speed_mps")
        _safety_geometry._check_finite_positive(self.max_yaw_rate_dps, "max_yaw_rate_dps")
        _safety_geometry._check_finite_positive(self.max_climb_mps, "max_climb_mps")


@dataclass(frozen=True)
class DroneState3D:
    east: float
    north: float
    altitude_m: float
    heading_deg: float

    def __post_init__(self) -> None:
        _safety_geometry._check_finite(self.east, "east")
        _safety_geometry._check_finite(self.north, "north")
        _safety_geometry._check_finite(self.altitude_m, "altitude_m")
        _safety_geometry._check_finite(self.heading_deg, "heading_deg")

    @property
    def pose(self) -> Pose:
        return Pose(self.east, self.north, self.heading_deg)


@dataclass(frozen=True)
class Sim3DTick:
    t: float
    drone: DroneState3D
    rider_en: tuple[float, float]
    rider_altitude_m: float
    raw_command: Command
    safe: _safety_audit.SafeCommand
    wind_enu: tuple[float, float, float]
    horizontal_distance_m: float
    altitude_error_m: float


def _rider_en_at(fixes: list[RiderFix], i: int, t: float) -> tuple[float, float]:
    a = fixes[i]
    if i + 1 == len(fixes):
        return a.east, a.north
    b = fixes[i + 1]
    s = min(1.0, max(0.0, (t - a.t) / (b.t - a.t)))
    return a.east + s * (b.east - a.east), a.north + s * (b.north - a.north)


def simulate_3d_wind(
    fixes: list[RiderFix],
    *,
    council: Council | None = None,
    supervisor: _WindSupervisor | None = None,
    wind: WindProfile = WindProfile(),
    limits: Limits3D = Limits3D(),
    dt: float = 0.5,
    start: DroneState3D | None = None,
    rider_altitude_m: float = 0.0,
    target_altitude_offset_m: float = 3.0,
    kill_at_s: float | None = None,
) -> list[Sim3DTick]:
    """Run an isolated 3D climb + constant/gust wind kinematic verification rollout.

    Combines the council's horizontal follow command with FollowController's vertical
    framing climb loop, filters every command through SafetySupervisor, and advances
    a 3D point-mass drone under synthetic constant/gust wind disturbances.
    """
    _safety_geometry._check_finite_positive(dt, "dt")
    _safety_geometry._check_finite(rider_altitude_m, "rider_altitude_m")
    _safety_geometry._check_finite_positive(target_altitude_offset_m, "target_altitude_offset_m")
    if len(fixes) < 2:
        raise ValueError("need at least two fixes")
    for fix in fixes:
        _safety_geometry._check_finite(fix.t, "fix.t")
        _safety_geometry._check_finite(fix.east, "fix.east")
        _safety_geometry._check_finite(fix.north, "fix.north")
        _safety_geometry._check_finite_positive(fix.accuracy_m, "accuracy_m")
    for a, b in zip(fixes, fixes[1:]):
        if b.t <= a.t:
            raise ValueError("fix times must increase")
    if kill_at_s is not None:
        _safety_geometry._check_finite(kill_at_s, "kill_at_s")

    council = council or Council()
    active_supervisor: _WindSupervisor = (
        supervisor if supervisor is not None else _DefaultWindSupervisor()
    )
    desired_alt = rider_altitude_m + target_altitude_offset_m
    drone = start or DroneState3D(
        east=fixes[0].east,
        north=fixes[0].north - 5.0,
        altitude_m=max(active_supervisor.envelope.min_altitude_m, desired_alt),
        heading_deg=0.0,
    )

    ticks: list[Sim3DTick] = []
    t0 = fixes[0].t
    i = 0
    eps = _safety_geometry._EPS
    for k in range(int((fixes[-1].t - t0) / dt + eps) + 1):
        t = t0 + k * dt
        while i + 1 < len(fixes) and fixes[i + 1].t <= t + eps:
            i += 1
        fix = fixes[i]
        rider_e, rider_n = _rider_en_at(fixes, i, t)
        readings: list[Reading] = []
        if t - fix.t <= 2.0 + eps:
            est = offset_estimate(
                fix.east - drone.east, fix.north - drone.north, fix.accuracy_m, drone.heading_deg
            )
            readings.append(Reading("phone_gnss", est, age_s=max(0.0, t - fix.t)))

        result = council.tick(readings, Conditions(), now=t, pose=drone.pose)

        # Compute climb command through FollowController's vertical framing law when tracking.
        climb_cmd = result.command.climb
        if result.estimate is not None and result.gain_scale > 0.0:
            horiz_range = max(result.estimate.range, 1.0)
            # Drone above desired altitude -> target sits below center (cy > 0.5) -> descend (climb < 0).
            cy = 0.5 + math.atan2(drone.altitude_m - desired_alt, horiz_range) / council.vfov_rad
            cy = max(0.0, min(1.0, cy))
            vert_cmd = council.controller.update(
                Detection(cx=0.5, cy=cy, height=council.controller.target_height)
            )
            climb_cmd = vert_cmd.climb * result.gain_scale

        raw_cmd = Command(yaw=result.command.yaw, forward=result.command.forward, climb=climb_cmd)
        manual_kill = kill_at_s is not None and t >= kill_at_s - eps
        safe = active_supervisor.filter(
            raw_cmd,
            drone.pose,
            drone.altitude_m,
            manual_kill=manual_kill,
            dt=dt,
            max_speed_mps=limits.max_speed_mps,
            max_climb_mps=limits.max_climb_mps,
            max_yaw_rate_dps=limits.max_yaw_rate_dps,
        )
        wind_enu = wind.at(t)
        horiz_dist = math.hypot(rider_e - drone.east, rider_n - drone.north)
        alt_err = drone.altitude_m - desired_alt

        ticks.append(
            Sim3DTick(
                t=t,
                drone=drone,
                rider_en=(rider_e, rider_n),
                rider_altitude_m=rider_altitude_m,
                raw_command=raw_cmd,
                safe=safe,
                wind_enu=wind_enu,
                horizontal_distance_m=horiz_dist,
                altitude_error_m=alt_err,
            )
        )

        # Advance 3D point-mass drone under filtered command + wind disturbance.
        heading = (drone.heading_deg + safe.command.yaw * limits.max_yaw_rate_dps * dt) % 360.0
        h = math.radians(heading)
        v_fwd = safe.command.forward * limits.max_speed_mps
        v_up = safe.command.climb * limits.max_climb_mps
        we, wn, wu = wind_enu
        drone = DroneState3D(
            east=drone.east + (v_fwd * math.sin(h) + we) * dt,
            north=drone.north + (v_fwd * math.cos(h) + wn) * dt,
            altitude_m=max(0.0, drone.altitude_m + (v_up + wu) * dt),
            heading_deg=heading,
        )

    return ticks

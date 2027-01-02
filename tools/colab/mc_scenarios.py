"""Pure-stdlib deterministic Monte Carlo scenario generator and stdlib replay oracle.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Zero third-party dependencies (standard library only). Generates deterministic
wind-gust, GNSS-dropout, latency-jitter, and pennyboard hairpin-turn scenarios
from integer seeds and replays any seed verbatim through unmodified
``follow_me.safety_wind.simulate_3d_wind()`` + ``follow_me.safety_supervisor.SafetySupervisor``.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass

from follow_me.controller import FollowController
from follow_me.council import Council
from follow_me.safety_geometry import SafetyEnvelope, corridor_envelope, point_in_polygon
from follow_me.safety_supervisor import SafetySupervisor
from follow_me.safety_wind import DroneState3D, Limits3D, WindProfile, simulate_3d_wind
from follow_me.sim import RiderFix

MC_SCHEMA = "follow-me-colab-wind-dropout-mc/1"
ALTITUDE_CORRIDOR_SCHEMA = "follow-me-colab-altitude-corridor-mc/1"
DEFAULT_CORRIDOR_HALF_WIDTH_M = 30.0
DURATION_S = 30.0
DT_S = 0.5
NUM_TICKS = int(DURATION_S / DT_S) + 1  # 61 ticks (0.0..30.0 s)
DEFAULT_MAX_RADIUS_M = 60.0
DEFAULT_MIN_ALT_M = 2.0
DEFAULT_MAX_ALT_M = 20.0
DEFAULT_TARGET_ALT_M = 3.0
DEFAULT_MAX_SPEED_MPS = 10.0
DEFAULT_MAX_YAW_RATE_DPS = 90.0
DEFAULT_MAX_CLIMB_MPS = 3.0
DEFAULT_GAIN = 2.0
DEFAULT_MARGIN_SIGMAS = 2.5
DEFAULT_FIX_MAX_AGE_S = 2.0


@dataclass(frozen=True)
class EpisodeSpec:
    """Deterministic synthetic stress-episode parameters derived solely from ``seed``."""

    seed: int
    rider_speed_mps: float
    initial_heading_deg: float
    turn_time_s: float
    turn_angle_deg: float
    accuracy_m: float
    drop_start_s: float
    drop_duration_s: float
    latency_s: float
    steady_east_mps: float
    steady_north_mps: float
    steady_up_mps: float
    gust_east_mps: float
    gust_north_mps: float
    gust_up_mps: float
    gust_start_s: float
    gust_end_s: float

    @property
    def peak_wind_mps(self) -> float:
        base = math.hypot(self.steady_east_mps, self.steady_north_mps)
        gust = math.hypot(
            self.steady_east_mps + self.gust_east_mps,
            self.steady_north_mps + self.gust_north_mps,
        )
        return max(base, gust)

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["peak_wind_mps"] = round(self.peak_wind_mps, 4)
        return data


def sample_episode_spec(seed: int) -> EpisodeSpec:
    """Deterministically sample one wind/dropout/hairpin stress episode from ``seed``."""
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    rng = random.Random(seed ^ 0x5F3759DF)
    rider_speed = rng.uniform(2.0, 6.5)
    initial_heading = rng.uniform(-35.0, 35.0)
    turn_time = rng.uniform(8.0, 18.0)
    turn_sign = -1.0 if rng.random() < 0.5 else 1.0
    turn_angle = turn_sign * rng.uniform(45.0, 175.0)
    accuracy_m = rng.uniform(1.0, 6.0)
    drop_start = rng.uniform(6.0, 18.0)
    # 70% of episodes include a genuine 2.5..10.0 s GNSS dropout; 30% have 0..2.0 s jitter.
    drop_duration = rng.uniform(2.5, 10.0) if rng.random() < 0.70 else rng.uniform(0.0, 2.0)
    latency_s = rng.uniform(0.0, 0.8)

    steady_mag = rng.uniform(0.0, 5.0)
    steady_ang = rng.uniform(0.0, 2.0 * math.pi)
    steady_e = steady_mag * math.sin(steady_ang)
    steady_n = steady_mag * math.cos(steady_ang)
    steady_u = rng.uniform(-0.4, 0.4)

    gust_mag = rng.uniform(0.0, 15.0)
    gust_ang = rng.uniform(0.0, 2.0 * math.pi)
    gust_e = gust_mag * math.sin(gust_ang)
    gust_n = gust_mag * math.cos(gust_ang)
    gust_u = rng.uniform(-1.5, 1.5)
    gust_start = rng.uniform(4.0, 20.0)
    gust_end = min(DURATION_S, gust_start + rng.uniform(2.0, 8.0))

    return EpisodeSpec(
        seed=seed,
        rider_speed_mps=round(rider_speed, 4),
        initial_heading_deg=round(initial_heading, 4),
        turn_time_s=round(turn_time, 4),
        turn_angle_deg=round(turn_angle, 4),
        accuracy_m=round(accuracy_m, 4),
        drop_start_s=round(drop_start, 4),
        drop_duration_s=round(drop_duration, 4),
        latency_s=round(latency_s, 4),
        steady_east_mps=round(steady_e, 4),
        steady_north_mps=round(steady_n, 4),
        steady_up_mps=round(steady_u, 4),
        gust_east_mps=round(gust_e, 4),
        gust_north_mps=round(gust_n, 4),
        gust_up_mps=round(gust_u, 4),
        gust_start_s=round(gust_start, 4),
        gust_end_s=round(gust_end, 4),
    )


def true_rider_en(spec: EpisodeSpec, t: float) -> tuple[float, float]:
    """Piecewise-constant-velocity rider trajectory with a sharp hairpin turn at ``turn_time_s``."""
    h0 = math.radians(spec.initial_heading_deg)
    h1 = math.radians(spec.initial_heading_deg + spec.turn_angle_deg)
    t_before = min(t, spec.turn_time_s)
    t_after = max(0.0, t - spec.turn_time_s)
    east = spec.rider_speed_mps * (t_before * math.sin(h0) + t_after * math.sin(h1))
    north = spec.rider_speed_mps * (t_before * math.cos(h0) + t_after * math.cos(h1))
    return east, north


def planned_route_waypoints(spec: EpisodeSpec) -> tuple[tuple[float, float], ...]:
    """Exact 3-vertex planned polyline ``[(0, 0), turn_pt, end_pt]`` for ``spec``."""
    return (
        true_rider_en(spec, 0.0),
        true_rider_en(spec, spec.turn_time_s),
        true_rider_en(spec, DURATION_S),
    )


def build_fixes(spec: EpisodeSpec) -> list[RiderFix]:
    """Build deterministic 1 Hz GNSS ``RiderFix`` stream with noise, latency, and dropout gap."""
    rng = random.Random((spec.seed * 2654435761 + 17) & 0xFFFFFFFF)
    drop_end = spec.drop_start_s + spec.drop_duration_s
    fixes: list[RiderFix] = []
    # Always include t=0.0 and t=DURATION_S anchor fixes so simulate_3d_wind spans full 0..30s.
    for sec in range(0, int(DURATION_S) + 1):
        t_true = float(sec)
        in_drop = 0 < sec < int(DURATION_S) and (spec.drop_start_s <= t_true < drop_end)
        # Draw noise unconditionally so sequence stays locked to sec.
        ne = rng.gauss(0.0, spec.accuracy_m * 0.5)
        nn = rng.gauss(0.0, spec.accuracy_m * 0.5)
        if in_drop:
            continue
        t_obs = max(0.0, t_true - spec.latency_s)
        re, rn = true_rider_en(spec, t_obs)
        # Keep the starting fix clean so initial spawn is well-defined.
        if sec == 0:
            fixes.append(RiderFix(t=0.0, east=0.0, north=0.0, accuracy_m=spec.accuracy_m))
        else:
            fixes.append(
                RiderFix(
                    t=t_true,
                    east=re + ne,
                    north=rn + nn,
                    accuracy_m=spec.accuracy_m,
                )
            )
    return fixes


def replay_seed_stdlib(
    seed: int,
    *,
    gain: float = DEFAULT_GAIN,
    margin_sigmas: float = DEFAULT_MARGIN_SIGMAS,
    max_radius_m: float = DEFAULT_MAX_RADIUS_M,
    min_altitude_m: float = DEFAULT_MIN_ALT_M,
    max_altitude_m: float = DEFAULT_MAX_ALT_M,
    altitude_hold_gain_per_m: float | None = None,
    corridor_half_width_m: float | None = None,
) -> dict[str, object]:
    """Replay ``seed`` deterministically through pure-stdlib ``simulate_3d_wind`` + ``SafetySupervisor``."""
    spec = sample_episode_spec(seed)
    fixes = build_fixes(spec)
    if corridor_half_width_m is not None:
        envelope = corridor_envelope(
            planned_route_waypoints(spec),
            corridor_half_width_m,
            min_altitude_m=min_altitude_m,
            max_altitude_m=max_altitude_m,
            home_en=(0.0, 0.0),
        )
    else:
        envelope = SafetyEnvelope(
            max_radius_m=max_radius_m,
            min_altitude_m=min_altitude_m,
            max_altitude_m=max_altitude_m,
            home_en=(0.0, 0.0),
        )
    supervisor = SafetySupervisor(envelope=envelope)
    council = Council(
        controller=FollowController(gain=gain),
        margin_sigmas=margin_sigmas,
    )
    wind = WindProfile(
        east_mps=spec.steady_east_mps,
        north_mps=spec.steady_north_mps,
        up_mps=spec.steady_up_mps,
        gust_east_mps=spec.gust_east_mps,
        gust_north_mps=spec.gust_north_mps,
        gust_up_mps=spec.gust_up_mps,
        gust_start_s=spec.gust_start_s,
        gust_end_s=spec.gust_end_s,
    )
    limits = Limits3D(
        max_speed_mps=DEFAULT_MAX_SPEED_MPS,
        max_yaw_rate_dps=DEFAULT_MAX_YAW_RATE_DPS,
        max_climb_mps=DEFAULT_MAX_CLIMB_MPS,
    )
    start = DroneState3D(east=0.0, north=-5.0, altitude_m=DEFAULT_TARGET_ALT_M, heading_deg=0.0)
    ticks = simulate_3d_wind(
        fixes,
        council=council,
        supervisor=supervisor,
        wind=wind,
        limits=limits,
        dt=DT_S,
        start=start,
        rider_altitude_m=0.0,
        target_altitude_offset_m=DEFAULT_TARGET_ALT_M,
        altitude_hold_gain_per_m=altitude_hold_gain_per_m,
    )

    horiz_dists: list[float] = []
    alt_errs: list[float] = []
    alts: list[float] = []
    home_dists: list[float] = []
    clamped_ticks = 0
    clamp_reason_counts: dict[str, int] = {}
    envelope_breach_ticks = 0
    alt_breach_ticks = 0
    ground_hit_ticks = 0
    ceiling_breach_ticks = 0
    horiz_breach_ticks = 0
    alt_hold_overflow_ticks = 0
    env_max_radius = envelope.max_radius_m
    env_poly = envelope.polygon_en
    for tk in ticks:
        re, rn = true_rider_en(spec, tk.t)
        hd = math.hypot(re - tk.drone.east, rn - tk.drone.north)
        horiz_dists.append(hd)
        alt_errs.append(abs(tk.altitude_error_m))
        alts.append(tk.drone.altitude_m)
        home_d = math.hypot(tk.drone.east, tk.drone.north)
        home_dists.append(home_d)
        if tk.altitude_hold_overflow:
            alt_hold_overflow_ticks += 1
        if tk.safe.clamped:
            clamped_ticks += 1
            for r in tk.safe.reasons:
                clamp_reason_counts[r] = clamp_reason_counts.get(r, 0) + 1
        alt_floor_b = tk.drone.altitude_m < min_altitude_m - 1e-6
        alt_ceil_b = tk.drone.altitude_m > max_altitude_m + 1e-6
        if alt_floor_b or alt_ceil_b:
            alt_breach_ticks += 1
        if tk.drone.altitude_m <= 0.05:
            ground_hit_ticks += 1
        if alt_ceil_b:
            ceiling_breach_ticks += 1
        poly_outside = env_poly is not None and not point_in_polygon(
            tk.drone.east, tk.drone.north, env_poly
        )
        horiz_b = home_d > env_max_radius + 1e-6 or poly_outside
        if horiz_b:
            horiz_breach_ticks += 1
        if horiz_b or alt_floor_b or alt_ceil_b:
            envelope_breach_ticks += 1

    # Count ticks where GNSS fix age exceeded simulate_3d_wind's 2.0 s freshness gate.
    dropout_ticks = 0
    fix_idx = 0
    for k in range(len(ticks)):
        t = k * DT_S
        while fix_idx + 1 < len(fixes) and fixes[fix_idx + 1].t <= t + 1e-9:
            fix_idx += 1
        if t - fixes[fix_idx].t > DEFAULT_FIX_MAX_AGE_S + 1e-9:
            dropout_ticks += 1

    summary: dict[str, object] = {
        "seed": seed,
        "peak_wind_mps": round(spec.peak_wind_mps, 4),
        "drop_duration_s": spec.drop_duration_s,
        "accuracy_m": spec.accuracy_m,
        "rider_speed_mps": spec.rider_speed_mps,
        "turn_angle_deg": spec.turn_angle_deg,
        "max_horiz_dist_m": round(max(horiz_dists), 4),
        "mean_horiz_dist_m": round(sum(horiz_dists) / len(horiz_dists), 4),
        "min_horiz_dist_m": round(min(horiz_dists), 4),
        "final_horiz_dist_m": round(horiz_dists[-1], 4),
        "max_alt_err_m": round(max(alt_errs), 4),
        "min_altitude_m": round(min(alts), 4),
        "max_altitude_m": round(max(alts), 4),
        "max_home_dist_m": round(max(home_dists), 4),
        "clamped_ticks": clamped_ticks,
        "envelope_breach_ticks": envelope_breach_ticks,
        "dropout_ticks": dropout_ticks,
        "total_ticks": len(ticks),
        "clamp_reasons": dict(sorted(clamp_reason_counts.items())),
    }
    if altitude_hold_gain_per_m is not None:
        summary["altitude_hold_gain_per_m"] = float(altitude_hold_gain_per_m)
        summary["altitude_hold_overflow_ticks"] = alt_hold_overflow_ticks
    if corridor_half_width_m is not None:
        summary["corridor_half_width_m"] = float(corridor_half_width_m)
        summary["corridor_vertex_count"] = len(env_poly) if env_poly is not None else 0
        summary["corridor_max_radius_m"] = round(env_max_radius, 4)
        summary["horizontal_breach_ticks"] = horiz_breach_ticks
        summary["altitude_breach_ticks"] = alt_breach_ticks
        summary["ground_hit_ticks"] = ground_hit_ticks
        summary["ceiling_breach_ticks"] = ceiling_breach_ticks
    return summary

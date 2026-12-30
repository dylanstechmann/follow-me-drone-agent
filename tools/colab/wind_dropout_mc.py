"""Colab 150,000-episode wind-gust, dropout & hairpin Monte Carlo runner.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Standalone offline research script (NOT imported by ``src/follow_me/``; keeps
``pyproject.toml`` core ``dependencies = []``). Vectorizes the EXACT closed-loop
3D follow controller (including ``RiderTracker`` constant-velocity Kalman filter,
``forward_feed`` fade, range-dependent heading variance in ``offset_estimate``,
``ModeMachine`` degraded gain scaling, step-aware ``SafetyEnvelope`` radius &
altitude clamping, and ``WindProfile`` gust kinematics) in float64 PyTorch on
CUDA GPU or multi-core CPU, verifies machine-precision parity across a 25-seed
audit sample, and replays ALL worst-K stress seeds verbatim through unmodified
pure-stdlib ``follow_me.safety_wind.simulate_3d_wind`` + ``SafetySupervisor``.

Usage (on Colab GPU or CPU High-RAM with repo src/ + tools/colab/ available):
    python3 wind_dropout_mc.py --episodes 50000 --grid-episodes 5000 --out colab-wind-dropout-mc.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import platform
import sys
import time
from pathlib import Path

import numpy as np
import torch

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import mc_scenarios as mcs  # noqa: E402

HEADING_SIGMA_RAD = math.radians(3.0)
EDGE_TOL = 1e-9
BREACH_TOL = 1e-6


def _describe_compute_device(device: torch.device) -> str:
    if device.type == "cuda" and torch.cuda.is_available():
        return torch.cuda.get_device_name(0)
    cpus = os.cpu_count() or 1
    if os.environ.get("COLAB_RELEASE_TAG") or Path("/content").is_dir():
        return f"none (Colab CPU High-RAM, {cpus} vCPU)"
    return f"none (CPU, {cpus} vCPU)"


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    if path.exists() and path.is_dir():
        raise IsADirectoryError(f"--out points to a directory: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _build_batch_arrays(start_seed: int, count: int) -> dict[str, np.ndarray]:
    """Build deterministic float64 numpy tensors for ``count`` episodes matching ``mc_scenarios``."""
    specs = [mcs.sample_episode_spec(start_seed + i) for i in range(count)]
    n = count
    T = mcs.NUM_TICKS
    rider_e = np.zeros((n, T), dtype=np.float64)
    rider_n = np.zeros((n, T), dtype=np.float64)
    obs_e = np.zeros((n, T), dtype=np.float64)
    obs_n = np.zeros((n, T), dtype=np.float64)
    obs_fix_t = np.zeros((n, T), dtype=np.float64)
    obs_valid = np.zeros((n, T), dtype=np.bool_)
    obs_acc = np.zeros(n, dtype=np.float64)
    wind_e = np.zeros((n, T), dtype=np.float64)
    wind_n = np.zeros((n, T), dtype=np.float64)
    wind_u = np.zeros((n, T), dtype=np.float64)
    peak_wind = np.zeros(n, dtype=np.float64)

    times = np.arange(T, dtype=np.float64) * mcs.DT_S
    for i, sp in enumerate(specs):
        fixes = mcs.build_fixes(sp)
        obs_acc[i] = sp.accuracy_m
        peak_wind[i] = sp.peak_wind_mps
        fi = 0
        for k in range(T):
            t = float(times[k])
            re, rn = mcs.true_rider_en(sp, t)
            rider_e[i, k] = re
            rider_n[i, k] = rn
            while fi + 1 < len(fixes) and fixes[fi + 1].t <= t + EDGE_TOL:
                fi += 1
            fx = fixes[fi]
            if t - fx.t <= mcs.DEFAULT_FIX_MAX_AGE_S + EDGE_TOL:
                obs_valid[i, k] = True
                obs_e[i, k] = fx.east
                obs_n[i, k] = fx.north
                obs_fix_t[i, k] = fx.t
            in_gust = sp.gust_end_s > sp.gust_start_s and sp.gust_start_s <= t <= sp.gust_end_s
            wind_e[i, k] = sp.steady_east_mps + (sp.gust_east_mps if in_gust else 0.0)
            wind_n[i, k] = sp.steady_north_mps + (sp.gust_north_mps if in_gust else 0.0)
            wind_u[i, k] = sp.steady_up_mps + (sp.gust_up_mps if in_gust else 0.0)

    return {
        "seeds": np.arange(start_seed, start_seed + count, dtype=np.int64),
        "rider_e": rider_e,
        "rider_n": rider_n,
        "obs_e": obs_e,
        "obs_n": obs_n,
        "obs_fix_t": obs_fix_t,
        "obs_valid": obs_valid,
        "obs_acc": obs_acc,
        "wind_e": wind_e,
        "wind_n": wind_n,
        "wind_u": wind_u,
        "peak_wind": peak_wind,
    }


def _apply_deadband(err: torch.Tensor, deadband: float) -> torch.Tensor:
    abs_e = torch.abs(err)
    return torch.where(
        abs_e <= deadband,
        torch.zeros_like(err),
        torch.where(err > 0.0, err - deadband, err + deadband),
    )


@torch.no_grad()
def run_vectorized_batch(
    arrays: dict[str, np.ndarray],
    device: torch.device,
    *,
    gain: float = mcs.DEFAULT_GAIN,
    margin_sigmas: float = mcs.DEFAULT_MARGIN_SIGMAS,
    max_radius_m: float = mcs.DEFAULT_MAX_RADIUS_M,
    min_alt_m: float = mcs.DEFAULT_MIN_ALT_M,
    max_alt_m: float = mcs.DEFAULT_MAX_ALT_M,
    feed_forward: bool = True,
    altitude_hold_gain_per_m: float | None = None,
) -> dict[str, np.ndarray]:
    """Run exact float64 vectorized 3D wind/dropout rollouts matching ``simulate_3d_wind``."""
    alt_hold_gain: float | None = None
    if altitude_hold_gain_per_m is not None:
        if isinstance(altitude_hold_gain_per_m, bool) or not isinstance(
            altitude_hold_gain_per_m, (int, float)
        ):
            raise ValueError("altitude_hold_gain_per_m must be finite and positive")
        try:
            alt_hold_gain = float(altitude_hold_gain_per_m)
        except OverflowError as exc:
            raise ValueError("altitude_hold_gain_per_m must be finite and positive") from exc
        if not math.isfinite(alt_hold_gain) or alt_hold_gain <= 0.0:
            raise ValueError("altitude_hold_gain_per_m must be finite and positive")
    rider_e = torch.from_numpy(arrays["rider_e"]).to(device=device, dtype=torch.float64)
    rider_n = torch.from_numpy(arrays["rider_n"]).to(device=device, dtype=torch.float64)
    obs_e = torch.from_numpy(arrays["obs_e"]).to(device=device, dtype=torch.float64)
    obs_n = torch.from_numpy(arrays["obs_n"]).to(device=device, dtype=torch.float64)
    obs_fix_t = torch.from_numpy(arrays["obs_fix_t"]).to(device=device, dtype=torch.float64)
    obs_valid = torch.from_numpy(arrays["obs_valid"]).to(device=device, dtype=torch.bool)
    obs_acc = torch.from_numpy(arrays["obs_acc"]).to(device=device, dtype=torch.float64)
    wind_e = torch.from_numpy(arrays["wind_e"]).to(device=device, dtype=torch.float64)
    wind_n = torch.from_numpy(arrays["wind_n"]).to(device=device, dtype=torch.float64)
    wind_u = torch.from_numpy(arrays["wind_u"]).to(device=device, dtype=torch.float64)

    n, T = rider_e.shape
    dt_s = mcs.DT_S
    max_speed = mcs.DEFAULT_MAX_SPEED_MPS
    max_yaw = mcs.DEFAULT_MAX_YAW_RATE_DPS
    max_climb = mcs.DEFAULT_MAX_CLIMB_MPS
    step_scale = max_speed * dt_s
    climb_scale = max_climb * dt_s
    desired_alt = mcs.DEFAULT_TARGET_ALT_M
    hfov = 1.5708
    vfov = 1.0472
    half_tan_vfov = math.tan(vfov / 2.0)
    person_h = 1.75
    target_h = 0.35
    deadband = 0.05
    near_edge = target_h + deadband
    band_width = 2.0 * deadband
    degraded_var = 9.0
    speed_scale_mps = 10.0

    # RiderTracker constants (follow_me.motion.RiderTracker defaults)
    tracker_q = 1.5 * 1.5
    tracker_max_gap_s = 5.0
    tracker_init_vel_var = 5.0 * 5.0

    # Drone state (float64)
    de = torch.zeros(n, dtype=torch.float64, device=device)
    dn = torch.full((n,), -5.0, dtype=torch.float64, device=device)
    alt = torch.full((n,), desired_alt, dtype=torch.float64, device=device)
    hdg = torch.zeros(n, dtype=torch.float64, device=device)  # deg clockwise from North

    # RiderTracker state (isotropic covariance -> shared p00/p01/p11 across east & north)
    trk_init = torch.zeros(n, dtype=torch.bool, device=device)
    trk_measured = torch.full((n,), -1e9, dtype=torch.float64, device=device)
    trk_pe = torch.zeros(n, dtype=torch.float64, device=device)
    trk_ve = torch.zeros(n, dtype=torch.float64, device=device)
    trk_pn = torch.zeros(n, dtype=torch.float64, device=device)
    trk_vn = torch.zeros(n, dtype=torch.float64, device=device)
    trk_p00 = torch.zeros(n, dtype=torch.float64, device=device)
    trk_p01 = torch.zeros(n, dtype=torch.float64, device=device)
    trk_p11 = torch.zeros(n, dtype=torch.float64, device=device)

    # Accumulators
    max_hd = torch.zeros(n, dtype=torch.float64, device=device)
    sum_hd = torch.zeros(n, dtype=torch.float64, device=device)
    min_hd = torch.full((n,), 1e9, dtype=torch.float64, device=device)
    max_alt_err = torch.zeros(n, dtype=torch.float64, device=device)
    min_alt_obs = torch.full((n,), 1e9, dtype=torch.float64, device=device)
    max_alt_obs = torch.full((n,), -1e9, dtype=torch.float64, device=device)
    max_home = torch.zeros(n, dtype=torch.float64, device=device)
    clamped_ticks = torch.zeros(n, dtype=torch.int32, device=device)
    breach_ticks = torch.zeros(n, dtype=torch.int32, device=device)
    dropout_ticks = torch.zeros(n, dtype=torch.int32, device=device)
    alt_hold_overflow_ticks = (
        torch.zeros(n, dtype=torch.int32, device=device) if alt_hold_gain is not None else None
    )

    acc2 = obs_acc * obs_acc
    zeros = torch.zeros(n, dtype=torch.float64, device=device)
    ones = torch.ones(n, dtype=torch.float64, device=device)
    deg2rad = math.pi / 180.0

    for k in range(T):
        t = k * dt_s
        valid_k = obs_valid[:, k]
        dropout_ticks += (~valid_k).to(torch.int32)

        # Body-frame estimate matching follow_me.companion.offset_estimate exactly
        rad = hdg * deg2rad
        sin_h = torch.sin(rad)
        cos_h = torch.cos(rad)
        rel_e = obs_e[:, k] - de
        rel_n = obs_n[:, k] - dn
        bx = rel_e * sin_h + rel_n * cos_h
        by = -rel_e * cos_h + rel_n * sin_h
        rng_r = torch.hypot(bx, by)
        var = acc2 + (rng_r * HEADING_SIGMA_RAD) ** 2

        # ModeMachine.step(fused, t): TRACKING (1.0) vs DEGRADED (0.5) vs lost (0.0)
        gain_scale = torch.where(
            valid_k,
            torch.where(var <= degraded_var, ones, torch.full_like(var, 0.5)),
            zeros,
        )

        # RiderTracker.step(now=t, pose, fused, measured_at)
        at = obs_fix_t[:, k]
        is_new = valid_k & ((~trk_init) | (at > trk_measured + EDGE_TOL))
        is_reset = (~trk_init) | ((at - trk_measured) > tracker_max_gap_s)

        # to_local(pose, fused) matches motion.to_local exactly
        loc_e = de + bx * sin_h - by * cos_h
        loc_n = dn + bx * cos_h + by * sin_h

        # Predict + update for continuing tracks
        dt_m = torch.clamp(at - trk_measured, min=0.0)
        dt2 = dt_m * dt_m
        dt3 = dt2 * dt_m
        pe_p = trk_pe + trk_ve * dt_m
        pn_p = trk_pn + trk_vn * dt_m
        p00_p = trk_p00 + dt_m * (2.0 * trk_p01 + dt_m * trk_p11) + tracker_q * dt3 / 3.0
        p01_p = trk_p01 + dt_m * trk_p11 + tracker_q * dt2 / 2.0
        p11_p = trk_p11 + tracker_q * dt_m

        s_innov = p00_p + var
        k0 = p00_p / s_innov
        k1 = p01_p / s_innov
        pe_u = pe_p + k0 * (loc_e - pe_p)
        ve_u = trk_ve + k1 * (loc_e - pe_p)
        pn_u = pn_p + k0 * (loc_n - pn_p)
        vn_u = trk_vn + k1 * (loc_n - pn_p)
        p00_u = (1.0 - k0) * p00_p
        p00_u = torch.where(p00_u <= 0.0, (var / s_innov) * p00_p, p00_u)
        p00_u = torch.where(p00_u <= 0.0, torch.minimum(p00_p, var), p00_u)
        p01_u = (1.0 - k0) * p01_p
        p11_u = torch.clamp(p11_p - k1 * p01_p, min=0.0)
        max_p01 = torch.sqrt(p00_u) * torch.sqrt(p11_u)
        p01_u = torch.clamp(p01_u, -max_p01, max_p01)

        # Commit reset vs update on is_new
        upd_pe = torch.where(is_reset, loc_e, pe_u)
        upd_ve = torch.where(is_reset, zeros, ve_u)
        upd_pn = torch.where(is_reset, loc_n, pn_u)
        upd_vn = torch.where(is_reset, zeros, vn_u)
        upd_p00 = torch.where(is_reset, var, p00_u)
        upd_p01 = torch.where(is_reset, zeros, p01_u)
        upd_p11 = torch.where(is_reset, torch.full_like(var, tracker_init_vel_var), p11_u)

        trk_pe = torch.where(is_new, upd_pe, trk_pe)
        trk_ve = torch.where(is_new, upd_ve, trk_ve)
        trk_pn = torch.where(is_new, upd_pn, trk_pn)
        trk_vn = torch.where(is_new, upd_vn, trk_vn)
        trk_p00 = torch.where(is_new, upd_p00, trk_p00)
        trk_p01 = torch.where(is_new, upd_p01, trk_p01)
        trk_p11 = torch.where(is_new, upd_p11, trk_p11)
        trk_measured = torch.where(is_new, at, trk_measured)
        trk_init = trk_init | is_new

        # Motion & forward_feed matching follow_me.council.forward_feed
        if feed_forward:
            motion_ok = trk_init & ((t - trk_measured) <= tracker_max_gap_s)
            m_fwd = trk_ve * sin_h + trk_vn * cos_h
            m_left = -trk_ve * cos_h + trk_vn * sin_h
            dt_since = torch.clamp(t - trk_measured, min=0.0)
            vel_var = torch.clamp(trk_p11, min=0.0) + tracker_q * dt_since
            m_speed = torch.hypot(m_fwd, m_left)
            v2 = m_speed * m_speed
            raw_feed = torch.where(
                motion_ok & (m_speed > 0.0),
                m_fwd * v2 / torch.clamp(v2 + vel_var, min=1e-30) / speed_scale_mps,
                zeros,
            )
        else:
            raw_feed = zeros

        # closer(est, margin_m) where margin_m = margin_sigmas * sqrt(var)
        margin_m = margin_sigmas * torch.sqrt(var)
        safe_r_nz = torch.clamp(rng_r, min=1e-30)
        target_r = torch.clamp(rng_r - margin_m, min=0.25)
        scale_r = torch.where(rng_r == 0.0, zeros, target_r / safe_r_nz)
        cx_body = torch.where(rng_r == 0.0, torch.full_like(bx, 0.25), bx * scale_r)
        cy_body = torch.where(rng_r == 0.0, zeros, by * scale_r)

        # estimate_to_detection(est, hfov, vfov) (no height cap; matches sources.py)
        bearing = torch.atan2(cy_body, cx_body)
        det_cx = 0.5 - bearing / hfov
        est_dist = torch.hypot(cx_body, cy_body)
        det_h = person_h / (2.0 * torch.clamp(est_dist, min=1e-30) * half_tan_vfov)

        # FollowController.update(detection, feed) with approaching feed fade
        yaw_err = _apply_deadband(det_cx - 0.5, deadband)
        dist_err = _apply_deadband(target_h - det_h, deadband)
        fade = torch.clamp((near_edge - det_h) / band_width, 0.0, 1.0)
        eff_feed = torch.where(raw_feed > 0.0, raw_feed * fade, raw_feed)

        raw_yaw = torch.where(valid_k, torch.clamp(gain * yaw_err, -1.0, 1.0) * gain_scale, zeros)
        raw_fwd = torch.where(valid_k, torch.clamp(gain * dist_err + eff_feed, -1.0, 1.0) * gain_scale, zeros)

        # Vertical loop matching safety_wind.simulate_3d_wind exactly (angular framing by default,
        # or opt-in metric baro/AGL altitude hold when altitude_hold_gain_per_m is set).
        if alt_hold_gain is not None:
            alt_err_cmd = alt_hold_gain * (desired_alt - alt)
            finite_alt_cmd = torch.isfinite(alt_err_cmd)
            if alt_hold_overflow_ticks is not None:
                alt_hold_overflow_ticks += (~finite_alt_cmd).to(torch.int32)
            raw_clb = torch.where(
                finite_alt_cmd,
                torch.clamp(alt_err_cmd, -1.0, 1.0),
                zeros,
            )
        else:
            horiz_rng = torch.clamp(rng_r, min=1.0)
            det_cy = torch.clamp(0.5 + torch.atan2(alt - desired_alt, horiz_rng) / vfov, 0.0, 1.0)
            clb_err = _apply_deadband(det_cy - 0.5, deadband)
            raw_clb = torch.where(valid_k, torch.clamp(-gain * clb_err, -1.0, 1.0) * gain_scale, zeros)

        # Exact step-aware SafetyEnvelope horizontal circle clamp (safety_geometry._clamp_horizontal_geofence)
        dist_home = torch.hypot(de, dn)
        outside_r = dist_home > max_radius_m + EDGE_TOL

        next_hdg = (hdg + raw_yaw * max_yaw * dt_s) % 360.0
        next_rad = next_hdg * deg2rad
        move_sign = torch.where(raw_fwd >= 0.0, ones, -ones)
        ux = move_sign * torch.sin(next_rad)
        uy = move_sign * torch.cos(next_rad)

        # _max_safe_circle_distance (normalized by max_radius_m matching safety_geometry.py)
        dx_s = de / max_radius_m
        dy_s = dn / max_radius_m
        b_s = dx_s * ux + dy_s * uy
        c_s = dx_s * dx_s + dy_s * dy_s - 1.0
        disc_s = torch.clamp(b_s * b_s - c_s, min=0.0)
        safe_r = torch.clamp((-b_s + torch.sqrt(disc_s)) * max_radius_m, min=0.0)

        abs_fwd = torch.abs(raw_fwd)
        req_dist = abs_fwd * step_scale
        inside_exceeds = (~outside_r) & (raw_fwd != 0.0) & (req_dist > safe_r + EDGE_TOL)
        clamped_mag = torch.where(safe_r <= EDGE_TOL, zeros, torch.minimum(abs_fwd, safe_r / step_scale))
        safe_fwd = torch.where(
            outside_r,
            zeros,
            torch.where(inside_exceeds, torch.copysign(clamped_mag, raw_fwd), raw_fwd),
        )
        horiz_clamped = outside_r | inside_exceeds

        # Exact step-aware SafetyEnvelope altitude bounds clamp (safety_geometry._clamp_altitude_bounds)
        ceil_at = (raw_clb > 0.0) & (alt >= max_alt_m - EDGE_TOL)
        ceil_proj = (raw_clb > 0.0) & (~ceil_at) & (alt + raw_clb * climb_scale > max_alt_m + EDGE_TOL)
        floor_at = (raw_clb < 0.0) & (alt <= min_alt_m + EDGE_TOL)
        floor_proj = (raw_clb < 0.0) & (~floor_at) & (alt + raw_clb * climb_scale < min_alt_m - EDGE_TOL)

        safe_clb = raw_clb
        safe_clb = torch.where(ceil_at, zeros, safe_clb)
        safe_clb = torch.where(ceil_proj, torch.clamp((max_alt_m - alt) / climb_scale, min=0.0), safe_clb)
        safe_clb = torch.where(floor_at, zeros, safe_clb)
        safe_clb = torch.where(floor_proj, -torch.clamp((alt - min_alt_m) / climb_scale, min=0.0), safe_clb)
        alt_clamped = ceil_at | ceil_proj | floor_at | floor_proj

        clamped_ticks += (horiz_clamped | alt_clamped).to(torch.int32)

        # Record metrics before stepping (matches simulate_3d_wind & mc_scenarios.replay_seed_stdlib)
        hd_k = torch.hypot(rider_e[:, k] - de, rider_n[:, k] - dn)
        max_hd = torch.maximum(max_hd, hd_k)
        sum_hd += hd_k
        min_hd = torch.minimum(min_hd, hd_k)
        max_alt_err = torch.maximum(max_alt_err, torch.abs(alt - desired_alt))
        min_alt_obs = torch.minimum(min_alt_obs, alt)
        max_alt_obs = torch.maximum(max_alt_obs, alt)
        max_home = torch.maximum(max_home, dist_home)
        breach_k = (dist_home > max_radius_m + BREACH_TOL) | (alt < min_alt_m - BREACH_TOL) | (alt > max_alt_m + BREACH_TOL)
        breach_ticks += breach_k.to(torch.int32)

        # Advance 3D point-mass drone under filtered command + wind disturbance
        hdg = (hdg + raw_yaw * max_yaw * dt_s) % 360.0
        step_rad = hdg * deg2rad
        de = de + (safe_fwd * max_speed * torch.sin(step_rad) + wind_e[:, k]) * dt_s
        dn = dn + (safe_fwd * max_speed * torch.cos(step_rad) + wind_n[:, k]) * dt_s
        alt = torch.clamp(alt + (safe_clb * max_climb + wind_u[:, k]) * dt_s, min=0.0)

    result = {
        "max_horiz_dist_m": max_hd.cpu().numpy(),
        "mean_horiz_dist_m": (sum_hd / T).cpu().numpy(),
        "min_horiz_dist_m": min_hd.cpu().numpy(),
        "final_horiz_dist_m": hd_k.cpu().numpy(),
        "max_alt_err_m": max_alt_err.cpu().numpy(),
        "min_altitude_m": min_alt_obs.cpu().numpy(),
        "max_altitude_m": max_alt_obs.cpu().numpy(),
        "max_home_dist_m": max_home.cpu().numpy(),
        "clamped_ticks": clamped_ticks.cpu().numpy(),
        "envelope_breach_ticks": breach_ticks.cpu().numpy(),
        "dropout_ticks": dropout_ticks.cpu().numpy(),
    }
    if alt_hold_overflow_ticks is not None:
        result["altitude_hold_overflow_ticks"] = alt_hold_overflow_ticks.cpu().numpy()
    return result


def _pct(arr: np.ndarray, q: float) -> float:
    return round(float(np.percentile(arr, q)), 4)


def main() -> int:
    parser = argparse.ArgumentParser(description="Colab 150,000-episode wind/dropout Monte Carlo sweep.")
    parser.add_argument("--episodes", type=int, default=50_000)
    parser.add_argument("--grid-episodes", type=int, default=5_000)
    parser.add_argument("--worst-k", type=int, default=50)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.episodes < 1:
        parser.error("--episodes must be >= 1")
    if args.grid_episodes < 1 or args.grid_episodes > args.episodes:
        parser.error("--grid-episodes must be in [1, --episodes]")
    if args.worst_k < 1 or args.worst_k > args.episodes:
        parser.error("--worst-k must be in [1, --episodes]")
    if args.out.exists() and args.out.is_dir():
        parser.error(f"--out points to an existing directory: {args.out}")

    t0 = time.perf_counter()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cpu":
        torch.set_num_threads(os.cpu_count() or 4)
    compute_label = _describe_compute_device(device)
    print(f"[mc] device={device} ({compute_label}), episodes={args.episodes}, grid_episodes={args.grid_episodes}")

    t_build = time.perf_counter()
    arrays = _build_batch_arrays(0, args.episodes)
    build_s = time.perf_counter() - t_build
    print(f"[mc] built {args.episodes} deterministic float64 episode tensors in {build_s:.2f}s")

    # Timed baseline rollout
    if device.type == "cuda":
        torch.cuda.synchronize()
    t_base = time.perf_counter()
    res = run_vectorized_batch(arrays, device)
    if device.type == "cuda":
        torch.cuda.synchronize()
    base_s = time.perf_counter() - t_base
    print(f"[mc] ran {args.episodes} baseline episodes ({args.episodes * mcs.NUM_TICKS:,} ticks) in {base_s:.3f}s")

    # 25-seed parity audit: vectorized float64 runner vs unmodified pure-stdlib simulate_3d_wind
    n_parity = min(25, args.episodes)
    step = max(1, args.episodes // n_parity)
    parity_seeds = [i * step for i in range(n_parity)]
    parity_rows = []
    max_hd_diff = 0.0
    max_clamp_diff = 0
    for s in parity_seeds:
        std = mcs.replay_seed_stdlib(s)
        hd_diff = abs(float(res["max_horiz_dist_m"][s]) - float(std["max_horiz_dist_m"]))
        clamp_diff = abs(int(res["clamped_ticks"][s]) - int(std["clamped_ticks"]))
        max_hd_diff = max(max_hd_diff, hd_diff)
        max_clamp_diff = max(max_clamp_diff, clamp_diff)
        parity_rows.append({
            "seed": s,
            "vectorized_max_horiz_dist_m": round(float(res["max_horiz_dist_m"][s]), 4),
            "stdlib_max_horiz_dist_m": std["max_horiz_dist_m"],
            "abs_diff_max_hd_m": round(hd_diff, 6),
            "vectorized_max_home_dist_m": round(float(res["max_home_dist_m"][s]), 4),
            "stdlib_max_home_dist_m": std["max_home_dist_m"],
            "vectorized_clamped_ticks": int(res["clamped_ticks"][s]),
            "stdlib_clamped_ticks": int(std["clamped_ticks"]),
        })
    print(f"[mc] {n_parity}-seed parity check: max_abs_diff_max_hd_m={max_hd_diff:.6f}, max_clamp_diff={max_clamp_diff}")
    if max_hd_diff > 1e-3 or max_clamp_diff != 0:
        raise RuntimeError(
            f"Vectorized-vs-stdlib parity failure: max_hd_diff={max_hd_diff}, max_clamp_diff={max_clamp_diff}"
        )

    # Rank worst-K seeds by max horizontal distance + breach penalty + altitude error (deterministic tie-break)
    stress_score = (
        res["max_horiz_dist_m"]
        + 25.0 * (res["envelope_breach_ticks"] > 0).astype(np.float64)
        + 5.0 * res["max_alt_err_m"]
    )
    worst_indices = np.argsort(-stress_score, kind="mergesort")[: args.worst_k].tolist()
    worst_replays = []
    for rank, idx in enumerate(worst_indices, start=1):
        std = mcs.replay_seed_stdlib(int(idx))
        std["rank"] = rank
        std["vectorized_stress_score"] = round(float(stress_score[idx]), 4)
        std["vectorized_max_horiz_dist_m"] = round(float(res["max_horiz_dist_m"][idx]), 4)
        worst_replays.append(std)

    # 20-config controller (gain, margin_sigmas) Pareto grid sweep on shared first grid_episodes seeds
    grid_arrays = {k: v[: args.grid_episodes] for k, v in arrays.items()}
    gains = (1.0, 1.5, 2.0, 2.5, 3.0)
    margins = (1.5, 2.0, 2.5, 3.0)
    grid_rows = []
    t_grid = time.perf_counter()
    for g in gains:
        for m in margins:
            gr = run_vectorized_batch(grid_arrays, device, gain=g, margin_sigmas=m)
            grid_rows.append({
                "gain": g,
                "margin_sigmas": m,
                "mean_horiz_dist_m": round(float(np.mean(gr["mean_horiz_dist_m"])), 4),
                "p95_max_horiz_dist_m": _pct(gr["max_horiz_dist_m"], 95),
                "p05_min_horiz_dist_m": _pct(gr["min_horiz_dist_m"], 5),
                "close_approach_lt_2m_pct": round(float(np.mean(gr["min_horiz_dist_m"] < 2.0) * 100.0), 3),
                "mean_clamped_ticks": round(float(np.mean(gr["clamped_ticks"])), 3),
                "any_breach_pct": round(float(np.mean(gr["envelope_breach_ticks"] > 0) * 100.0), 3),
            })
    if device.type == "cuda":
        torch.cuda.synchronize()
    grid_s = time.perf_counter() - t_grid
    print(f"[mc] ran {len(grid_rows)}x{args.grid_episodes} = {len(grid_rows)*args.grid_episodes:,} grid episodes in {grid_s:.3f}s")

    # Wind regime breakdown across all episodes (peak_wind_mps in [0, 20])
    pw = arrays["peak_wind"]
    wind_bins = [(0.0, 5.0, "0-5"), (5.0, 10.0, "5-10"), (10.0, 15.0, "10-15"), (15.0, 20.0001, "15-20")]
    wind_breakdown = []
    for lo, hi, label in wind_bins:
        mask = (pw >= lo) & (pw < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        wind_breakdown.append({
            "peak_wind_bin_mps": label,
            "episodes": cnt,
            "median_max_horiz_dist_m": _pct(res["max_horiz_dist_m"][mask], 50),
            "p95_max_horiz_dist_m": _pct(res["max_horiz_dist_m"][mask], 95),
            "mean_clamped_ticks": round(float(np.mean(res["clamped_ticks"][mask])), 3),
            "any_envelope_breach_pct": round(float(np.mean(res["envelope_breach_ticks"][mask] > 0) * 100.0), 3),
        })

    payload = {
        "schema": mcs.MC_SCHEMA,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "synthetic_research_only": True,
        "flight_ready": False,
        "owner_review_performed": False,
        "disclaimer": (
            "Synthetic 3D point-mass wind-gust/dropout Monte Carlo run offline "
            "(agent-run; owner review pending). Not PX4/ArduPilot aerodynamics and never authorizes flight."
        ),
        "environment": {
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "torch": torch.__version__,
            "numpy": np.__version__,
            "device": str(device),
            "compute_hardware": compute_label,
        },
        "config": {
            "episodes": args.episodes,
            "seed_range": [0, args.episodes - 1],
            "duration_s": mcs.DURATION_S,
            "dt_s": mcs.DT_S,
            "ticks_per_episode": mcs.NUM_TICKS,
            "total_baseline_ticks": args.episodes * mcs.NUM_TICKS,
            "grid_configs": len(grid_rows),
            "grid_episodes_per_config": args.grid_episodes,
            "total_episodes": args.episodes + len(grid_rows) * args.grid_episodes,
            "worst_k": args.worst_k,
            "envelope": {
                "max_radius_m": mcs.DEFAULT_MAX_RADIUS_M,
                "min_altitude_m": mcs.DEFAULT_MIN_ALT_M,
                "max_altitude_m": mcs.DEFAULT_MAX_ALT_M,
            },
            "baseline_controller": {
                "gain": mcs.DEFAULT_GAIN,
                "margin_sigmas": mcs.DEFAULT_MARGIN_SIGMAS,
                "feed_forward": True,
            },
        },
        "timings_s": {
            "tensor_build_s": round(build_s, 3),
            "baseline_compute_s": round(base_s, 3),
            "grid_compute_s": round(grid_s, 3),
            "total_wall_s": round(time.perf_counter() - t0, 3),
        },
        "baseline_summary": {
            "max_horiz_dist_m": {
                "p50": _pct(res["max_horiz_dist_m"], 50),
                "p90": _pct(res["max_horiz_dist_m"], 90),
                "p95": _pct(res["max_horiz_dist_m"], 95),
                "p99": _pct(res["max_horiz_dist_m"], 99),
                "max": round(float(np.max(res["max_horiz_dist_m"])), 4),
            },
            "min_horiz_dist_m": {
                "min": round(float(np.min(res["min_horiz_dist_m"])), 4),
                "p01": _pct(res["min_horiz_dist_m"], 1),
                "p05": _pct(res["min_horiz_dist_m"], 5),
                "p50": _pct(res["min_horiz_dist_m"], 50),
            },
            "max_alt_err_m": {
                "p50": _pct(res["max_alt_err_m"], 50),
                "p95": _pct(res["max_alt_err_m"], 95),
                "p99": _pct(res["max_alt_err_m"], 99),
                "max": round(float(np.max(res["max_alt_err_m"])), 4),
            },
            "any_clamp_pct": round(float(np.mean(res["clamped_ticks"] > 0) * 100.0), 3),
            "mean_clamped_ticks": round(float(np.mean(res["clamped_ticks"])), 3),
            "any_envelope_breach_pct": round(float(np.mean(res["envelope_breach_ticks"] > 0) * 100.0), 3),
            "close_approach_lt_2m_pct": round(float(np.mean(res["min_horiz_dist_m"] < 2.0) * 100.0), 3),
        },
        "wind_regime_breakdown": wind_breakdown,
        "controller_pareto_grid": grid_rows,
        "stdlib_parity_audit": {
            "sample_count": len(parity_rows),
            "note": (
                "Exact float64 vectorized RiderTracker + Council(feed_forward=True) + SafetySupervisor "
                "cross-checked against unmodified pure-stdlib follow_me.safety_wind.simulate_3d_wind()."
            ),
            "median_abs_diff_max_hd_m": round(float(np.median([r["abs_diff_max_hd_m"] for r in parity_rows])), 6),
            "max_abs_diff_max_hd_m": round(max_hd_diff, 6),
            "max_abs_diff_clamped_ticks": max_clamp_diff,
            "rows": parity_rows,
        },
        "worst_stdlib_replays": worst_replays,
    }

    encoded = json.dumps(payload, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    _atomic_write_bytes(args.out, encoded)
    digest = hashlib.sha256(encoded).hexdigest()
    print(f"[mc] wrote {args.out} ({len(encoded)} bytes, sha256={digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

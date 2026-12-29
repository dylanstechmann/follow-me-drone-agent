"""Colab GPU 50,000-episode wind-gust, dropout & hairpin Monte Carlo runner.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Standalone offline GPU research script (NOT imported by ``src/follow_me/``; keeps
``pyproject.toml`` core ``dependencies = []``). Vectorizes the closed-loop 3D
follow controller, GNSS freshness dropout / ModeMachine dead-reckoning & hold
ladder, SafetyEnvelope radius/altitude clamping, and WindProfile gust kinematics
on PyTorch CUDA, then cross-checks a 25-seed parity sample and replays ALL
worst-50 stress seeds verbatim through pure-stdlib ``follow_me.safety_wind.simulate_3d_wind``.

Usage (on Colab T4/L4 with repo src/ + tools/colab/ available):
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


def _build_batch_arrays(start_seed: int, count: int) -> dict[str, np.ndarray]:
    """Build deterministic numpy tensors for ``count`` episodes matching ``mc_scenarios``."""
    specs = [mcs.sample_episode_spec(start_seed + i) for i in range(count)]
    n = count
    T = mcs.NUM_TICKS
    rider_e = np.zeros((n, T), dtype=np.float32)
    rider_n = np.zeros((n, T), dtype=np.float32)
    obs_e = np.zeros((n, T), dtype=np.float32)
    obs_n = np.zeros((n, T), dtype=np.float32)
    obs_valid = np.zeros((n, T), dtype=np.bool_)
    obs_acc = np.zeros(n, dtype=np.float32)
    wind_e = np.zeros((n, T), dtype=np.float32)
    wind_n = np.zeros((n, T), dtype=np.float32)
    wind_u = np.zeros((n, T), dtype=np.float32)
    peak_wind = np.zeros(n, dtype=np.float32)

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
            while fi + 1 < len(fixes) and fixes[fi + 1].t <= t + 1e-9:
                fi += 1
            fx = fixes[fi]
            if t - fx.t <= mcs.DEFAULT_FIX_MAX_AGE_S + 1e-9:
                obs_valid[i, k] = True
                obs_e[i, k] = fx.east
                obs_n[i, k] = fx.north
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
def run_gpu_batch(
    arrays: dict[str, np.ndarray],
    device: torch.device,
    *,
    gain: float = mcs.DEFAULT_GAIN,
    margin_sigmas: float = mcs.DEFAULT_MARGIN_SIGMAS,
    max_radius_m: float = mcs.DEFAULT_MAX_RADIUS_M,
    min_alt_m: float = mcs.DEFAULT_MIN_ALT_M,
    max_alt_m: float = mcs.DEFAULT_MAX_ALT_M,
) -> dict[str, np.ndarray]:
    """Run vectorized 3D wind/dropout closed-loop rollouts on ``device``."""
    rider_e = torch.from_numpy(arrays["rider_e"]).to(device)
    rider_n = torch.from_numpy(arrays["rider_n"]).to(device)
    obs_e = torch.from_numpy(arrays["obs_e"]).to(device)
    obs_n = torch.from_numpy(arrays["obs_n"]).to(device)
    obs_valid = torch.from_numpy(arrays["obs_valid"]).to(device)
    obs_acc = torch.from_numpy(arrays["obs_acc"]).to(device)
    wind_e = torch.from_numpy(arrays["wind_e"]).to(device)
    wind_n = torch.from_numpy(arrays["wind_n"]).to(device)
    wind_u = torch.from_numpy(arrays["wind_u"]).to(device)

    n, T = rider_e.shape
    dt_s = mcs.DT_S
    max_speed = mcs.DEFAULT_MAX_SPEED_MPS
    max_yaw = mcs.DEFAULT_MAX_YAW_RATE_DPS
    max_climb = mcs.DEFAULT_MAX_CLIMB_MPS
    desired_alt = mcs.DEFAULT_TARGET_ALT_M
    hfov = 1.5708
    vfov = 1.0472
    person_h = 1.75
    target_h = 0.35
    deadband = 0.05
    degraded_var = 9.0
    dead_reckon_s = 5.0
    lookahead_m = 5.0

    # Drone state
    de = torch.zeros(n, device=device)
    dn = torch.full((n,), -5.0, device=device)
    alt = torch.full((n,), desired_alt, device=device)
    hdg = torch.zeros(n, device=device)  # deg clockwise from North

    # ModeMachine + last command state
    last_seen = torch.zeros(n, device=device)
    last_yaw = torch.zeros(n, device=device)
    last_fwd = torch.zeros(n, device=device)
    last_clb = torch.zeros(n, device=device)

    # Accumulators
    max_hd = torch.zeros(n, device=device)
    sum_hd = torch.zeros(n, device=device)
    min_hd = torch.full((n,), 1e9, device=device)
    max_alt_err = torch.zeros(n, device=device)
    min_alt_obs = torch.full((n,), 1e9, device=device)
    max_alt_obs = torch.full((n,), -1e9, device=device)
    max_home = torch.zeros(n, device=device)
    clamped_ticks = torch.zeros(n, dtype=torch.int32, device=device)
    breach_ticks = torch.zeros(n, dtype=torch.int32, device=device)
    dropout_ticks = torch.zeros(n, dtype=torch.int32, device=device)

    # Variance from phone_gnss accuracy_m: offset_estimate uses variance = accuracy_m**2
    var = obs_acc * obs_acc
    margin_m = margin_sigmas * obs_acc
    in_degraded = var > degraded_var

    for k in range(T):
        t = k * dt_s
        valid_k = obs_valid[:, k]
        dropout_ticks += (~valid_k).to(torch.int32)
        last_seen = torch.where(valid_k, torch.full_like(last_seen, t), last_seen)
        lost_s = t - last_seen

        # ModeMachine gain_scale & hold_last_command
        gain_scale = torch.where(
            valid_k,
            torch.where(in_degraded, torch.full_like(var, 0.5), torch.ones_like(var)),
            torch.zeros_like(var),
        )
        hold_last = (~valid_k) & (lost_s <= dead_reckon_s + 1e-6)

        # Body-frame estimate: +x forward, +y left (matches follow_me.motion.to_body)
        rad = torch.deg2rad(hdg)
        sin_h = torch.sin(rad)
        cos_h = torch.cos(rad)
        rel_e = obs_e[:, k] - de
        rel_n = obs_n[:, k] - dn
        bx = rel_e * sin_h + rel_n * cos_h
        by = -rel_e * cos_h + rel_n * sin_h

        # closer(est, margin_m)
        rng_r = torch.hypot(bx, by)
        safe_r = torch.clamp(rng_r, min=1e-6)
        target_r = torch.clamp(rng_r - margin_m, min=0.25)
        scale_r = torch.where(rng_r == 0.0, torch.zeros_like(rng_r), target_r / safe_r)
        cx_body = torch.where(rng_r == 0.0, torch.full_like(bx, 0.25), bx * scale_r)
        cy_body = torch.where(rng_r == 0.0, torch.zeros_like(by), by * scale_r)

        # estimate_to_detection(est, hfov, vfov)
        bearing = torch.atan2(cy_body, cx_body)
        det_cx = 0.5 - bearing / hfov
        est_dist = torch.hypot(cx_body, cy_body)
        det_h = person_h / (2.0 * torch.clamp(est_dist, min=0.25) * math.tan(vfov / 2.0))
        det_h = torch.clamp(det_h, max=2.0)

        # FollowController horizontal update (valid_k & in-front/tracked)
        yaw_err = _apply_deadband(det_cx - 0.5, deadband)
        dist_err = _apply_deadband(target_h - det_h, deadband)
        cmd_yaw = torch.clamp(gain * yaw_err, -1.0, 1.0) * gain_scale
        cmd_fwd = torch.clamp(gain * dist_err, -1.0, 1.0) * gain_scale

        # Vertical framing loop matching safety_wind.simulate_3d_wind
        horiz_rng = torch.clamp(rng_r, min=1.0)
        det_cy = torch.clamp(0.5 + torch.atan2(alt - desired_alt, horiz_rng) / vfov, 0.0, 1.0)
        clb_err = _apply_deadband(det_cy - 0.5, deadband)
        cmd_clb = torch.clamp(-gain * clb_err, -1.0, 1.0) * gain_scale

        # Apply dead-reckoning hold or zero on HOLD
        raw_yaw = torch.where(valid_k, cmd_yaw, torch.where(hold_last, last_yaw, torch.zeros_like(cmd_yaw)))
        raw_fwd = torch.where(valid_k, cmd_fwd, torch.where(hold_last, last_fwd, torch.zeros_like(cmd_fwd)))
        raw_clb = torch.where(valid_k, cmd_clb, torch.where(hold_last, last_clb, torch.zeros_like(cmd_clb)))
        last_yaw = torch.where(valid_k, cmd_yaw, last_yaw)
        last_fwd = torch.where(valid_k, cmd_fwd, last_fwd)
        last_clb = torch.where(valid_k, cmd_clb, last_clb)

        # SafetyEnvelope circle radius + altitude ceiling/floor step-aware clamping
        next_hdg = (hdg + raw_yaw * max_yaw * dt_s) % 360.0
        next_rad = torch.deg2rad(next_hdg)
        step_dist = torch.abs(raw_fwd) * max_speed * dt_s
        move_sign = torch.where(raw_fwd >= 0.0, torch.ones_like(raw_fwd), -torch.ones_like(raw_fwd))
        ux = move_sign * torch.sin(next_rad)
        uy = move_sign * torch.cos(next_rad)

        # Circle ray intersection from (de, dn) along (ux, uy) for radius max_radius_m
        r2 = de * de + dn * dn
        b_dot = de * ux + dn * uy
        c_val = r2 - max_radius_m * max_radius_m
        disc = b_dot * b_dot - c_val
        inside_r = r2 <= max_radius_m * max_radius_m
        s_exit = torch.where(inside_r & (disc >= 0.0), -b_dot + torch.sqrt(torch.clamp(disc, min=0.0)), torch.zeros_like(r2))
        s_exit = torch.clamp(s_exit, min=0.0)
        # If outside circle, allow moving only inward (b_dot < 0); else clamp to s_exit
        proj_step_e = de + ux * torch.maximum(step_dist, torch.full_like(step_dist, lookahead_m))
        proj_step_n = dn + uy * torch.maximum(step_dist, torch.full_like(step_dist, lookahead_m))
        exceeds_r = (proj_step_e * proj_step_e + proj_step_n * proj_step_n) > max_radius_m * max_radius_m

        safe_fwd = raw_fwd.clone()
        # Inside circle & exceeding radius: clamp forward to s_exit / (max_speed * dt)
        scale_r_cap = torch.clamp(s_exit / (max_speed * dt_s), 0.0, 1.0)
        safe_fwd = torch.where(
            inside_r & exceeds_r & (step_dist > 1e-9),
            torch.clamp(raw_fwd, min=-scale_r_cap, max=scale_r_cap),
            safe_fwd,
        )
        # Outside circle & moving outward (b_dot >= 0): stop
        safe_fwd = torch.where((~inside_r) & (b_dot >= 0.0), torch.zeros_like(safe_fwd), safe_fwd)

        # Altitude floor/ceiling clamp
        proj_alt = alt + raw_clb * max_climb * dt_s
        safe_clb = raw_clb.clone()
        too_high = proj_alt > max_alt_m
        too_low = proj_alt < min_alt_m
        safe_clb = torch.where(
            too_high & (raw_clb > 0.0),
            torch.clamp((max_alt_m - alt) / (max_climb * dt_s), 0.0, 1.0),
            safe_clb,
        )
        safe_clb = torch.where(
            too_low & (raw_clb < 0.0),
            torch.clamp((min_alt_m - alt) / (max_climb * dt_s), -1.0, 0.0),
            safe_clb,
        )

        clamped_k = (torch.abs(safe_fwd - raw_fwd) > 1e-5) | (torch.abs(safe_clb - raw_clb) > 1e-5)
        clamped_ticks += clamped_k.to(torch.int32)

        # Record metrics before stepping (matches simulate_3d_wind)
        hd_k = torch.hypot(rider_e[:, k] - de, rider_n[:, k] - dn)
        max_hd = torch.maximum(max_hd, hd_k)
        sum_hd += hd_k
        min_hd = torch.minimum(min_hd, hd_k)
        max_alt_err = torch.maximum(max_alt_err, torch.abs(alt - desired_alt))
        min_alt_obs = torch.minimum(min_alt_obs, alt)
        max_alt_obs = torch.maximum(max_alt_obs, alt)
        home_k = torch.hypot(de, dn)
        max_home = torch.maximum(max_home, home_k)
        breach_k = (home_k > max_radius_m + 1e-4) | (alt < min_alt_m - 1e-4) | (alt > max_alt_m + 1e-4)
        breach_ticks += breach_k.to(torch.int32)

        # Step 3D point-mass kinematics with wind
        hdg = (hdg + raw_yaw * max_yaw * dt_s) % 360.0
        step_rad = torch.deg2rad(hdg)
        de = de + (safe_fwd * max_speed * torch.sin(step_rad) + wind_e[:, k]) * dt_s
        dn = dn + (safe_fwd * max_speed * torch.cos(step_rad) + wind_n[:, k]) * dt_s
        alt = torch.clamp(alt + (safe_clb * max_climb + wind_u[:, k]) * dt_s, min=0.0)

    return {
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


def _pct(arr: np.ndarray, q: float) -> float:
    return round(float(np.percentile(arr, q)), 4)


def main() -> int:
    parser = argparse.ArgumentParser(description="Colab GPU 50,000-episode wind/dropout Monte Carlo sweep.")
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

    t0 = time.perf_counter()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cpu":
        torch.set_num_threads(os.cpu_count() or 4)
    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else f"none (Colab CPU High-RAM, {os.cpu_count() or 1} vCPU)"
    print(f"[mc] device={device} ({gpu_name}), episodes={args.episodes}, grid_episodes={args.grid_episodes}")

    t_build = time.perf_counter()
    arrays = _build_batch_arrays(0, args.episodes)
    build_s = time.perf_counter() - t_build
    print(f"[mc] built {args.episodes} deterministic episode tensors in {build_s:.2f}s")

    # Warmup + timed 50k baseline rollout
    if device.type == "cuda":
        torch.cuda.synchronize()
    t_gpu = time.perf_counter()
    res = run_gpu_batch(arrays, device)
    if device.type == "cuda":
        torch.cuda.synchronize()
    gpu_s = time.perf_counter() - t_gpu
    print(f"[mc] ran {args.episodes} baseline GPU episodes ({args.episodes * mcs.NUM_TICKS:,} ticks) in {gpu_s:.3f}s")

    # 25-seed parity audit: GPU vs pure-stdlib simulate_3d_wind
    n_parity = min(25, args.episodes)
    step = max(1, args.episodes // n_parity)
    parity_seeds = [i * step for i in range(n_parity)]
    parity_rows = []
    for s in parity_seeds:
        std = mcs.replay_seed_stdlib(s)
        parity_rows.append({
            "seed": s,
            "gpu_max_horiz_dist_m": round(float(res["max_horiz_dist_m"][s]), 4),
            "stdlib_max_horiz_dist_m": std["max_horiz_dist_m"],
            "abs_diff_max_hd_m": round(abs(float(res["max_horiz_dist_m"][s]) - float(std["max_horiz_dist_m"])), 4),
            "gpu_max_home_dist_m": round(float(res["max_home_dist_m"][s]), 4),
            "stdlib_max_home_dist_m": std["max_home_dist_m"],
            "gpu_clamped_ticks": int(res["clamped_ticks"][s]),
            "stdlib_clamped_ticks": int(std["clamped_ticks"]),
        })

    # Rank worst-K seeds by max horizontal distance + breach penalty (tie-break by seed)
    stress_score = res["max_horiz_dist_m"] + 25.0 * (res["envelope_breach_ticks"] > 0).astype(np.float32) + 5.0 * res["max_alt_err_m"]
    worst_indices = np.argsort(-stress_score, kind="mergesort")[: args.worst_k].tolist()
    worst_replays = []
    for rank, idx in enumerate(worst_indices, start=1):
        std = mcs.replay_seed_stdlib(int(idx))
        std["rank"] = rank
        std["gpu_stress_score"] = round(float(stress_score[idx]), 4)
        std["gpu_max_horiz_dist_m"] = round(float(res["max_horiz_dist_m"][idx]), 4)
        worst_replays.append(std)

    # 20-config controller (gain, margin_sigmas) Pareto grid sweep on shared first grid_episodes seeds
    grid_arrays = {k: v[: args.grid_episodes] for k, v in arrays.items()}
    gains = (1.0, 1.5, 2.0, 2.5, 3.0)
    margins = (1.5, 2.0, 2.5, 3.0)
    grid_rows = []
    t_grid = time.perf_counter()
    for g in gains:
        for m in margins:
            gr = run_gpu_batch(grid_arrays, device, gain=g, margin_sigmas=m)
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

    # Wind regime breakdown across 50k episodes
    pw = arrays["peak_wind"]
    wind_bins = [(0.0, 5.0), (5.0, 10.0), (10.0, 15.0), (15.0, 25.0)]
    wind_breakdown = []
    for lo, hi in wind_bins:
        mask = (pw >= lo) & (pw < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        wind_breakdown.append({
            "peak_wind_bin_mps": f"{lo:.0f}-{hi:.0f}",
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
            "Synthetic 3D point-mass wind-gust/dropout Monte Carlo run on Colab "
            "(agent-run; owner review pending). Not PX4/ArduPilot aerodynamics and never authorizes flight."
        ),
        "environment": {
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "torch": torch.__version__,
            "numpy": np.__version__,
            "device": str(device),
            "gpu_name": gpu_name,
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
            "total_gpu_episodes": args.episodes + len(grid_rows) * args.grid_episodes,
            "envelope": {
                "max_radius_m": mcs.DEFAULT_MAX_RADIUS_M,
                "min_altitude_m": mcs.DEFAULT_MIN_ALT_M,
                "max_altitude_m": mcs.DEFAULT_MAX_ALT_M,
            },
            "baseline_controller": {
                "gain": mcs.DEFAULT_GAIN,
                "margin_sigmas": mcs.DEFAULT_MARGIN_SIGMAS,
            },
        },
        "timings_s": {
            "tensor_build_s": round(build_s, 3),
            "baseline_gpu_s": round(gpu_s, 3),
            "grid_gpu_s": round(grid_s, 3),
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
        "stdlib_parity_audit_25": {
            "sample_count": len(parity_rows),
            "note": (
                "GPU screens without RiderTracker velocity feed-forward while stdlib simulate_3d_wind "
                "uses Council(feed_forward=True); worst-50 table below is 100% replayed through exact pure-stdlib simulate_3d_wind."
            ),
            "median_abs_diff_max_hd_m": round(float(np.median([r["abs_diff_max_hd_m"] for r in parity_rows])), 4),
            "rows": parity_rows,
        },
        "worst_50_stdlib_replays": worst_replays,
    }

    encoded = json.dumps(payload, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(encoded)
    digest = hashlib.sha256(encoded).hexdigest()
    print(f"[mc] wrote {args.out} ({len(encoded)} bytes, sha256={digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Colab Offline Benchmarks: Edge Detector Bake-Off & 150,000-Episode Wind/Dropout Monte Carlo

> **Framing & Safety Boundary:** Personal hobby and learning project developed with AI assistance (`agent-run; owner review pending`). Every run below is strictly offline pre-flight simulation or public-dataset evaluation (`synthetic_research_only: true`, `flight_ready: false`, `owner_review_performed: false`). Nothing has flown, no real rides have been filmed, and `src/follow_me/` (`pyproject.toml` `dependencies = []`) stays 100% pure Python standard library. Public COCO `val2017` photos and downloaded ONNX weights stayed strictly on ephemeral Colab disk (deleted on session teardown) and are never committed to git. Do not follow, track, or record anyone who has not agreed to it; see [privacy-and-rules.md](privacy-and-rules.md) and [safety.md](safety.md).

---

## 1. Track FM-1 — Permissive-Licence `COCO val2017` Person-Detector Bake-Off

### Protocol & Licence Filter
Per [camera.md](camera.md), AGPL-3.0 / GPL-3.0 Ultralytics models (`YOLOv5`/`YOLOv8`/`YOLO11`, `YOLOv7`/`YOLOv9`) are excluded. All six evaluated configurations use strictly permissive open licences (**Apache-2.0** or **BSD-3-Clause**) on the **exact seeded 500-photo `COCO val2017` person sample (`seed=2026`, `1,950` non-crowd people, `755` clearly visible with `>= 10` keypoints, manifest SHA-256 `7448ca2ad1d110022e17baa53f77c0f8328caa8053a3c571e3ce1f6b4badb98f`)** matching [tools/detector_recall.py](../tools/detector_recall.py) (`IoU >= 0.5`, crowd regions excluded, `416`-equivalent height bins for a `1.75 m` person on a `70°` `4:3` camera).

- **Runner:** [tools/colab/detector_bakeoff.py](../tools/colab/detector_bakeoff.py) (`561` LOC, SHA-256 `496edb9c2184d8d067230a394b034f7a3174138f46de16efebcd686439df031d`; outside `src/follow_me/`). All three official Megvii YOLOX `0.1.1rc0` ONNX URLs are cryptographically pinned by SHA-256 (plus `src/follow_me/website.py`'s SHA-512 on `yolox_nano.onnx`).
- **Artifact:** [docs/benchmarks/colab-detector-bakeoff.json](benchmarks/colab-detector-bakeoff.json) (`69,082` bytes, SHA-256 `94505936aa39a6aaa9ba22974082a0c96b6a1d0259e4b6f6c3924e55a3117376`).
- **Environment:** Ephemeral Colab CPU High-RAM (`8` vCPU, Python `3.13.18`, `onnxruntime 1.32.0`, `torch 2.14.1+cpu`, `torchvision 0.29.1+cpu`, total wall-clock `591.81 s`).

### Scorecard at Camera-Page Threshold `0.35`

| Configuration | Licence | Input | Size (MB) | Median 1-Thread CPU (ms) | Whole Recall @ 0.35 | Wrong / Photo | Max Dist `>= 50%` Recall (`70°`) | Crop-Zoom Recall @ 0.35 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `yolox_nano_fp32` (current baseline) | Apache-2.0 | `416` | `3.66` | `24.9` | `53.79%` | `0.322` | `10.83 m` | `71.08%` |
| `yolox_nano_int8_dyn` (naive dynamic QUInt8) | Apache-2.0 | `416` | `1.05` | `33.3` | `0.15%` | `0.000` | `0.00 m` | — |
| `yolox_tiny_fp32` | Apache-2.0 | `416` | `20.22` | `84.8` | `60.92%` | `0.292` | `16.25 m` | `75.95%` |
| **`yolox_tiny_int8_dyn`** (dynamic QUInt8) | Apache-2.0 | `416` | **`5.16`** | **`74.2`** | **`60.10%`** | `0.312` | **`16.25 m`** | — |
| `yolox_s_fp32` (SBC / phone ceiling ref) | Apache-2.0 | `640` | `35.86` | `314.4` | `70.41%` | `0.356` | `21.66 m` | `76.36%` |
| `ssdlite320_mobilenet_v3_large_fp32` | BSD-3-Clause | `320` | `13.76` | `58.6` | `39.85%` | `0.254` | `8.12 m` | — |

### Whole-Frame & Crop-Zoom Recall by `416`-Equivalent Person Height (`score >= 0.35`)

| Height Bin (`px`) | `70°` Dist (`m`) | People (`n`) | Nano Whole | Tiny Whole | Tiny INT8 Whole | S-640 Whole | SSDLite320 Whole | Nano Crop | Tiny Crop | S-640 Crop |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `< 8` | `> 65.0` | `105` | `0.0%` | `0.9%` | `0.9%` | `1.9%` | `0.0%` | `19.1%` | `22.9%` | `25.7%` |
| `8–12` | `43.3–65.0` | `87` | `1.1%` | `3.5%` | `2.3%` | `21.8%` | `0.0%` | `52.9%` | `54.0%` | `48.3%` |
| `12–16` | `32.5–43.3` | `118` | `5.1%` | `11.9%` | `11.0%` | `28.0%` | `0.9%` | `46.6%` | `50.8%` | `49.1%` |
| `16–24` | `21.7–32.5` | `183` | `12.0%` | `21.9%` | `18.6%` | `47.0%` | `1.1%` | `59.0%` | `62.8%` | `63.9%` |
| `24–32` | `16.2–21.7` | `131` | `30.5%` | `43.5%` | `40.5%` | `67.2%` | `0.0%` | `65.6%` | `71.0%` | `74.1%` |
| `32–48` | `10.8–16.2` | `231` | `45.9%` | `58.0%` | `55.4%` | `74.0%` | `6.1%` | `70.1%` | `75.3%` | `76.2%` |
| `48–64` | `8.1–10.8` | `163` | `65.6%` | `71.2%` | `71.2%` | `81.0%` | `17.8%` | `74.2%` | `79.1%` | `81.6%` |
| `64–96` | `5.4–8.1` | `270` | `67.8%` | `77.8%` | `77.8%` | `85.2%` | `54.1%` | `78.5%` | `85.6%` | `86.7%` |
| `96–128` | `4.1–5.4` | `165` | `83.0%` | `88.5%` | `89.7%` | `90.3%` | `77.6%` | `84.2%` | `90.3%` | `92.7%` |
| `128+` | `< 4.1` | `497` | `89.9%` | `94.0%` | `94.0%` | `93.2%` | `92.0%` | `87.9%` | `92.3%` | `91.0%` |

### Key Empirical Findings (Track FM-1)
1. **Exact baseline replication:** `yolox_nano_fp32` reproduces [camera.md](camera.md)'s browser-measured `YOLOX-Nano` curve within `±1%` across all height bins (`89.9%` at `128+ px`, `45.9%` at `32–48 px`, `12.0%` at `16–24 px`, `0.322` wrong/photo vs `0.33`).
2. **Crop-zoom beats raw model scaling on small people:** `YOLOX-Nano` (`3.66 MB`, `24.9 ms` 1-thread CPU) with `3×` crop-zoom achieves **`59.0%`** recall in the `16–24 px` (`21.7–32.5 m`) bin and **`52.9%`** at `8–12 px` (`43.3–65.0 m`) — outperforming whole-frame `YOLOX-S 640` (`47.0%` / `21.8%`) at **1/10th the model size and 1/12th the CPU latency**.
3. **Quantization asymmetry between depthwise-separable Nano and standard-conv Tiny:** Naive ONNX dynamic QUInt8 **destroys `YOLOX-Nano`** (`53.79% → 0.15%` recall) and slows it down (`24.9 → 33.3 ms`), whereas **`YOLOX-Tiny` dynamic INT8** compresses **3.9× (`20.22 → 5.16 MB`)**, speeds up 1-thread CPU inference (`84.8 → 74.2 ms`), retains **`60.10%`** recall (vs `60.92%` FP32), and extends `>= 50%` whole-frame recall range from `10.83 m → 16.25 m`.
4. **`SSDLite320-MobileNetV3-Large` underperforms at follow range:** At `320×320` input it drops to `0.0%–6.1%` recall across `16–48 px` (`10.8–32.5 m`), confirming `YOLOX-Nano` (browser/Pi Zero 2 W) and `YOLOX-Tiny` (INT8 or FP32 on stronger companion SBCs) remain the strongest Apache-2.0 candidates.
5. **Limits:** COCO photos are ground-level Flickr images, not oblique aerial footage of a consenting pennyboarder; latency is Colab x86 CPU, not Raspberry Pi / Pixel 8a bench timing.

---

## 2. Track FM-2 — `150,000`-Episode Vectorized Wind-Gust, Dropout & Hairpin Monte Carlo + Pure-Stdlib Worst-50 Replay Gate

### Protocol & Pure-Stdlib Verification
- **Deterministic scenario oracle:** [tools/colab/mc_scenarios.py](../tools/colab/mc_scenarios.py) (`276` LOC, pure Python stdlib, SHA-256 `800adfbb2587bb247f083a54859c573686bf3815f2a83b977294768592b093e6`) maps each integer `seed` deterministically to a `30 s` (`61` ticks, `dt = 0.5 s`) stress episode sweeping rider speed `2.0–6.5 m/s`, hairpin turn `±45°..±175°`, GNSS accuracy `1.0–6.0 m`, arrival latency `0.0–0.8 s`, GNSS dropout (`70%` chance of `2.5–10.0 s` outage crossing `ModeMachine`'s dead-reckoning/hold ladder), steady wind `0–5 m/s`, and timed gusts up to `15 m/s` (`±1.5 m/s` vertical) inside `SafetyEnvelope(max_radius_m=60.0, min_altitude_m=2.0, max_altitude_m=20.0)` and `Limits3D(max_speed_mps=10.0, max_yaw_rate_dps=90.0, max_climb_mps=3.0)`.
- **Vectorized runner:** [tools/colab/wind_dropout_mc.py](../tools/colab/wind_dropout_mc.py) (`515` LOC, SHA-256 `1935b9ec4a10527e44ac6dd5354c5e459fc005f81efd2aac93b84c3de31c2e4f`; outside `src/follow_me/`) screened **`50,000` baseline episodes (`3,050,000` ticks)** plus a **`20`-configuration controller `(gain, margin_sigmas)` × `5,000`-episode Pareto grid (`100,000` episodes)** = **`150,000` total episodes (`9,150,000` ticks)** in `13.271 s` total (`0.689 s` baseline + `2.618 s` Pareto grid on 8-vCPU Colab CPU High-RAM, `torch 2.14.1+cpu`). Because the PyTorch runner targets CUDA when available and fell back to CPU here, the raw JSON preserves its schema field names (`baseline_gpu_s`, `grid_gpu_s`, `total_gpu_episodes`) while explicitly recording `environment.device: "cpu"` and `environment.gpu_name: "none (Colab CPU High-RAM, 8 vCPU)"`.
- **Exact pure-stdlib worst-50 replay gate:** [tests/test_colab_benchmarks.py](../tests/test_colab_benchmarks.py) replays **all 50 worst stress seeds** verbatim through unmodified pure-stdlib `follow_me.safety_wind.simulate_3d_wind()` + `SafetySupervisor` inside default offline `pytest`, verifying bit-for-bit equality against [docs/benchmarks/colab-wind-dropout-mc.json](benchmarks/colab-wind-dropout-mc.json) (`52,918` bytes, SHA-256 `e1a2ed85c17a2a8d34ef0e3a987caca6e966beee14bd0bcac5b09e8af12c8305`).

### `50,000`-Episode Baseline Wind-Regime Breakdown (`gain=2.0`, `margin_sigmas=2.5`)

| Peak Wind Bin (`m/s`) | Episodes | Median Max Horiz Dist (`m`) | `p95` Max Horiz Dist (`m`) | Mean Clamped Ticks | Episodes with Envelope Breach (`%`) |
| --- | --- | --- | --- | --- | --- |
| `0–5` | `15,236` | `57.68` | `129.14` | `3.288` | `71.482%` |
| `5–10` | `17,513` | `64.44` | `141.31` | `3.101` | `76.218%` |
| `10–15` | `14,360` | `76.44` | `159.14` | `2.523` | `84.039%` |
| `15–25` | `2,891` | `105.86` | `204.95` | `1.190` | `94.569%` |
| **All `50,000`** | **`50,000`** | **`67.37` (`p95 = 150.56`, `p99 = 196.62`)** | — | **`2.881` (`27.072%` any clamp)** | **`78.082%` (`1.312%` `< 2 m` close approach)** |

### Key Empirical Findings (Track FM-2)
1. **Open-loop command clamping cannot arrest gusts exceeding `max_speed_mps` (`10 m/s`) or vertical wind drift during `HOLD`:** Even when `SafetySupervisor` clamps outward `geofence_radius` commands to `0.0` (e.g., worst-3 pure-stdlib replays `seed=28136` at `16.66 m/s`, `seed=37984` at `15.76 m/s`, `seed=19844` at `18.26 m/s` with `24`–`37` `geofence_radius` clamp ticks), sustained horizontal gusts push the point-mass drone past the `60 m` home circle (`max_home_dist_m = 161.36–224.59 m`). Across the worst-50 pure-stdlib replays, `9/50` episodes hit `0.0 m` ground altitude under sustained downdrafts (e.g., `seed=41724`, `25081`, `35483`) and `7/50` rose above the `20.0 m` ceiling (up to `22.85 m` in `seed=4194`, `22.38 m` in `seed=28136`) with `0/50` `altitude_*` clamps because vertical wind carried the drone while climb commands were already zero (`HOLD`) or pointing back toward the `3.0 m` target. This quantifies why pre-flight weather limits and hardware autopilot altitude-hold/RTL/brake loops remain mandatory in [safety.md](safety.md).
2. **Fixed-home radius vs long straight rides:** Even in `0–5 m/s` wind, `71.482%` of `30 s` episodes cross the fixed `60 m` home-centered envelope as a `2.0–6.5 m/s` rider travels up to `195 m` away, showing why moving/corridor envelopes or larger surveyed home radii are needed for long follow runs.
3. **Controller `(gain, margin_sigmas)` Pareto frontier (`20` configs × `5,000` episodes):**
   - Holding `margin_sigmas = 3.0` fixed while raising `gain` from `1.0 → 3.0` tightens mean horizontal separation from `54.90 m → 36.82 m` (`p95 max`: `185.90 m → 126.82 m`) at the cost of higher supervisor clamp frequency (`1.489 → 4.601` clamped ticks/episode) and `< 2 m` close approaches rising from `0.76% → 1.38%`.
   - Holding `gain = 3.0` fixed while raising `margin_sigmas` from `1.5 → 3.0` cuts `< 2 m` close approaches by **40.5% relative (`2.32% → 1.38%`)** at the cost of only `+3.18 m` mean horizontal distance (`33.64 m → 36.82 m`), confirming the safety-margin trade-off in [decisions.md](decisions.md) (D23).
4. **Screen-vs-stdlib parity honesty:** The vectorized PyTorch screener omits `RiderTracker` velocity feed-forward (`median_abs_diff_max_hd_m = 16.8823 m` across the 25-seed parity sample) while every entry in `worst_50_stdlib_replays` is executed through unmodified pure-stdlib `simulate_3d_wind()` (`Council(feed_forward=True)`) and re-verified bit-for-bit in `tests/test_colab_benchmarks.py`.
5. **Limits:** Simplified 3D point-mass kinematics only — not PX4/ArduPilot aerodynamics, propulsion thrust margin, or real wind turbulence; never authorizes flight.

# Colab Offline Benchmarks: Edge Detector Bake-Off & 150,000-Episode Wind/Dropout Monte Carlo

> **Framing & Safety Boundary:** Personal hobby and learning project developed with AI assistance (`agent-run; owner review pending`). Every run below is strictly offline pre-flight simulation or public-dataset evaluation (`synthetic_research_only: true`, `flight_ready: false`, `owner_review_performed: false`). Nothing has flown, no real rides have been filmed, and `src/follow_me/` (`pyproject.toml` `dependencies = []`) stays 100% pure Python standard library. Public COCO `val2017` photos and downloaded ONNX weights stayed strictly on ephemeral Colab disk (deleted on session teardown) and are never committed to git. Do not follow, track, or record anyone who has not agreed to it; see [privacy-and-rules.md](privacy-and-rules.md) and [safety.md](safety.md).

---

## 1. Permissive-Licence `COCO val2017` Person-Detector Bake-Off

### Protocol & Licence Filter
Per [camera.md](camera.md), AGPL-3.0 / GPL-3.0 Ultralytics models (`YOLOv5`/`YOLOv8`/`YOLO11`, `YOLOv7`/`YOLOv9`) are excluded. All six evaluated configurations use strictly permissive open licences (**Apache-2.0** or **BSD-3-Clause**) on the **exact seeded 500-photo `COCO val2017` person sample (`seed=2026`, `1,950` non-crowd people, `755` clearly visible with `>= 10` keypoints, manifest SHA-256 `7448ca2ad1d110022e17baa53f77c0f8328caa8053a3c571e3ce1f6b4badb98f`)** matching [tools/detector_recall.py](../tools/detector_recall.py) (`IoU >= 0.5`, crowd regions excluded, `416`-equivalent height bins for a `1.75 m` person on a `70°` `4:3` camera).

- **Runner:** [tools/colab/detector_bakeoff.py](../tools/colab/detector_bakeoff.py) (`611` LOC, SHA-256 `920333a223f18880805f3b445708d1c3c3c443778b5bdd3bb72c881017647378`; outside `src/follow_me/`). All three official Megvii YOLOX `0.1.1rc0` ONNX URLs require `https://`, write atomically via `.part` temp files, and are cryptographically pinned by SHA-256 (plus `src/follow_me/website.py`'s SHA-512 on `yolox_nano.onnx`).
- **Artifact:** [docs/benchmarks/colab-detector-bakeoff.json](benchmarks/colab-detector-bakeoff.json) (`69,082` bytes, SHA-256 `94505936aa39a6aaa9ba22974082a0c96b6a1d0259e4b6f6c3924e55a3117376`).
- **Environment:** Ephemeral Colab CPU High-RAM (`8` vCPU, Python `3.13.18`, `onnxruntime 1.32.0`, `torch 2.14.1+cpu`, `torchvision 0.29.1+cpu`, total wall-clock `591.81 s`).

### Scorecard at Camera-Page Threshold `0.35`

| Configuration | Licence | Input | Size (MB)\* | Median 1-Thread CPU (ms) | Whole Recall @ 0.35 | Wrong / Photo | Max Dist `>= 50%` Recall (`70°`) | Crop-Zoom Recall @ 0.35 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `yolox_nano_fp32` (current baseline) | Apache-2.0 | `416` | `3.66` | `24.9` | `53.79%` | `0.322` | `10.83 m` | `71.08%` |
| `yolox_nano_int8_dyn` (naive dynamic QUInt8) | Apache-2.0 | `416` | `1.05` | `33.3` | `0.15%` | `0.000` | `0.00 m` | — |
| `yolox_tiny_fp32` | Apache-2.0 | `416` | `20.22` | `84.8` | `60.92%` | `0.292` | `16.25 m` | `75.95%` |
| **`yolox_tiny_int8_dyn`** (dynamic QUInt8) | Apache-2.0 | `416` | **`5.16`** | **`74.2`** | **`60.10%`** | `0.312` | **`16.25 m`** | — |
| `yolox_s_fp32` (SBC / phone ceiling ref) | Apache-2.0 | `640` | `35.86` | `314.4` | `70.41%` | `0.356` | `21.66 m` | `76.36%` |
| `ssdlite320_mobilenet_v3_large_fp32` | BSD-3-Clause | `320` | `13.76`\* | `58.6` | `39.85%` | `0.254` | `8.12 m` | — |

\* *Size basis:* YOLOX rows report on-disk `.onnx` file size (`model_bytes`); `ssdlite320_mobilenet_v3_large_fp32` reports raw FP32 parameter memory (`model_bytes_fp32_params`, omitting BatchNorm buffers and serialized archive overhead).

### Whole-Frame & Crop-Zoom Recall by `416`-Equivalent Person Height (`score >= 0.35`)

Percentages below are computed directly from exact `found / total` counts in [colab-detector-bakeoff.json](benchmarks/colab-detector-bakeoff.json):

| Height Bin (`px`) | `70°` Dist (`m`) | People (`n`) | Nano Whole | Tiny Whole | Tiny INT8 Whole | S-640 Whole | SSDLite320 Whole | Nano Crop | Tiny Crop | S-640 Crop |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `< 8` | `> 65.0` | `105` | `0.0%` | `1.0%` | `1.0%` | `1.9%` | `0.0%` | `19.0%` | `22.9%` | `25.7%` |
| `8–12` | `43.3–65.0` | `87` | `1.1%` | `3.4%` | `2.3%` | `21.8%` | `0.0%` | `52.9%` | `54.0%` | `48.3%` |
| `12–16` | `32.5–43.3` | `118` | `5.1%` | `11.9%` | `11.0%` | `28.0%` | `0.8%` | `46.6%` | `50.8%` | `49.2%` |
| `16–24` | `21.7–32.5` | `183` | `12.0%` | `21.9%` | `18.6%` | `47.0%` | `1.1%` | `59.0%` | `62.8%` | `63.9%` |
| `24–32` | `16.2–21.7` | `131` | `30.5%` | `43.5%` | `40.5%` | `67.2%` | `0.0%` | `65.6%` | `71.0%` | `74.0%` |
| `32–48` | `10.8–16.2` | `231` | `45.9%` | `58.0%` | `55.4%` | `74.0%` | `6.1%` | `70.1%` | `75.3%` | `76.2%` |
| `48–64` | `8.1–10.8` | `163` | `65.6%` | `71.2%` | `71.2%` | `81.0%` | `17.8%` | `74.2%` | `79.1%` | `81.6%` |
| `64–96` | `5.4–8.1` | `270` | `67.8%` | `77.8%` | `77.8%` | `85.2%` | `54.1%` | `78.5%` | `85.6%` | `86.7%` |
| `96–128` | `4.1–5.4` | `165` | `83.0%` | `88.5%` | `89.7%` | `90.3%` | `77.6%` | `84.2%` | `90.3%` | `92.7%` |
| `128+` | `< 4.1` | `497` | `89.9%` | `94.0%` | `94.0%` | `93.2%` | `92.0%` | `87.9%` | `92.4%` | `90.9%` |

### Key Empirical Findings (Detector Bake-Off)
1. **Baseline agreement with browser measurements:** `yolox_nano_fp32` reproduces [camera.md](camera.md)'s browser-measured `YOLOX-Nano` whole-frame bins within `~1.6` percentage points (`±2%`, e.g., `89.9%` at `128+ px`, `45.9%` at `32–48 px`, `12.0%` at `16–24 px`, `0.322` wrong/photo vs `0.33`) and crop bins within `~3` percentage points (`19.0%` vs `22%` at `< 8 px`, `59.0%` vs `57%` at `16–24 px`), reflecting Pillow `BILINEAR` + integer-rounded crop resizing versus HTML Canvas interpolation.
2. **Crop-zoom beats raw model scaling on small people:** `YOLOX-Nano` (`3.66 MB`, `24.9 ms` 1-thread CPU) with `3×` crop-zoom achieves **`59.0%`** recall in the `16–24 px` (`21.7–32.5 m`) bin and **`52.9%`** at `8–12 px` (`43.3–65.0 m`) — outperforming whole-frame `YOLOX-S 640` (`47.0%` / `21.8%`) at **1/10th the model size and 1/12th the CPU latency**.
3. **Quantization asymmetry between depthwise-separable Nano and standard-conv Tiny:** Naive ONNX dynamic QUInt8 **destroys `YOLOX-Nano`** (`53.79% → 0.15%` recall) and slows it down (`24.9 → 33.3 ms`), whereas **`YOLOX-Tiny` dynamic INT8** compresses **3.9× (`20.22 → 5.16 MB`)**, speeds up 1-thread CPU inference (`84.8 → 74.2 ms`), retains **`60.10%`** recall (vs `60.92%` FP32), and extends `>= 50%` whole-frame recall range from `10.83 m → 16.25 m`.
4. **`SSDLite320-MobileNetV3-Large` underperforms at follow range:** At `320×320` input it drops to `0.0%–6.1%` recall across `16–48 px` (`10.8–32.5 m`), confirming `YOLOX-Nano` (browser/Pi Zero 2 W) and `YOLOX-Tiny` (INT8 or FP32 on stronger companion SBCs) remain the strongest Apache-2.0 candidates.
5. **Limits:** COCO photos are ground-level Flickr images, not oblique aerial footage of a consenting pennyboarder; latency is Colab x86 CPU, not Raspberry Pi / Pixel 8a bench timing.
6. **Runtime & static-site integration (Decision D57):** The five operational curves (`yolox_nano`, `yolox_tiny`, `yolox_tiny_int8`, `yolox_s`, `ssdlite320`) are exposed as immutable `sim.DETECTOR_PROFILES` (`Camera.for_profile()`, `--camera-detector`, Replay `#opt-camera-detector`), verified bin-for-bin against [colab-detector-bakeoff.json](benchmarks/colab-detector-bakeoff.json) in `tests/test_colab_benchmarks.py`, and all six configurations are rendered read-only on `site/camera.html` from build-generated `data/colab-benchmarks.json`.

---

## 2. `150,000`-Episode Vectorized Wind-Gust, Dropout & Hairpin Monte Carlo + Pure-Stdlib Worst-50 Replay Gate

### Protocol & Machine-Precision Stdlib Parity
- **Deterministic scenario oracle:** [tools/colab/mc_scenarios.py](../tools/colab/mc_scenarios.py) (`285` LOC, pure Python stdlib, SHA-256 `a6b914c8f6e5a24aef411e17a8279d955614070a8d3de987aeb4e2316995305c`) maps each integer `seed` deterministically to a `30 s` (`61` ticks, `dt = 0.5 s`) stress episode sweeping rider speed `2.0–6.5 m/s`, hairpin turn `±45°..±175°`, GNSS accuracy `1.0–6.0 m`, arrival latency `0.0–0.8 s`, GNSS dropout (`70%` chance of `2.5–10.0 s` outage), steady wind `0–5 m/s`, and timed gusts up to `15 m/s` (`peak_wind_mps` in `[0, 20]` m/s; `±1.5 m/s` vertical gust) inside `SafetyEnvelope(max_radius_m=60.0, min_altitude_m=2.0, max_altitude_m=20.0)` and `Limits3D(max_speed_mps=10.0, max_yaw_rate_dps=90.0, max_climb_mps=3.0)`, with optional keyword-only `altitude_hold_gain_per_m` passthrough (default `None` preserves exact baseline replay; when set, appends `altitude_hold_gain_per_m` and `altitude_hold_overflow_ticks`).
- **Exact float64 vectorized runner:** [tools/colab/wind_dropout_mc.py](../tools/colab/wind_dropout_mc.py) (`672` LOC, SHA-256 `d78f1813222e4538c4bd7889c582396f6064bd5aa74cdc661c77e64955341cb9`; outside `src/follow_me/`) vectorizes the full closed-loop pipeline in `torch.float64` — including `companion.offset_estimate`'s range-dependent heading variance `(r * radians(3°))²`, `RiderTracker`'s 2D constant-velocity Kalman filter, `Council(feed_forward=True)`'s approaching feed fade, `FollowController`'s vertical framing loop (plus opt-in `altitude_hold_gain_per_m` matching `controller.altitude_hold_climb()` and conditional `altitude_hold_overflow_ticks`), and `safety_geometry`'s step-aware horizontal circle and altitude bounds clamps. It screened **`50,000` baseline episodes (`3,050,000` ticks, `1.135 s`)** plus a **`20`-configuration `(gain, margin_sigmas)` × `5,000`-episode Pareto grid (`100,000` episodes, `5.402 s`)** = **`150,000` total episodes (`9,150,000` ticks)** in `17.193 s` wall-clock on 8-vCPU Colab CPU High-RAM (`torch 2.14.1+cpu`, `numpy 2.4.6`).
- **25-seed parity audit, pure-stdlib worst-50 replay gate & opt-in metric altitude-hold closure (D57):** Across the 25 evenly spaced parity seeds (`0, 2000, ..., 48000`), the vectorized float64 runner matches unmodified `follow_me.safety_wind.simulate_3d_wind()` + `SafetySupervisor` to **`max_abs_diff_max_hd_m = 0.000049 m`** (`median = 0.000021 m`, pure 4-decimal rounding) and **`0` clamp-tick differences**. [tests/test_colab_benchmarks.py](../tests/test_colab_benchmarks.py) (`386` LOC, SHA-256 `7402cda50b2926973243168dc0aa91c03bea42818591b458d24a23de34cb9631`) enforces those parity bounds, replays **all 50 worst stress seeds** verbatim through default `simulate_3d_wind()` (`altitude_hold_gain_per_m=None`) against [docs/benchmarks/colab-wind-dropout-mc.json](benchmarks/colab-wind-dropout-mc.json) (`54,432` bytes, SHA-256 `a218689fbb73352397e121ad149ce9374bbafca5a1ea6f448358c718b5c18028`), verifies exact bin-by-bin parity of `sim.DETECTOR_PROFILES`, and proves that enabling opt-in `altitude_hold_gain_per_m=0.60` in `safety_wind.simulate_3d_wind()` (via `controller.altitude_hold_climb(..., max_command=council.controller.max_command)`) eliminates all **`14/50` altitude breaches (`14/50 → 0/50`)** across all 50 worst stress seeds while supervisor clamps and `manual_kill` keep priority.

### `50,000`-Episode Baseline Wind-Regime Breakdown (`gain=2.0`, `margin_sigmas=2.5`, `feed_forward=True`)

| Peak Wind Bin (`m/s`) | Episodes | Median Max Horiz Dist (`m`) | `p95` Max Horiz Dist (`m`) | Mean Clamped Ticks | Episodes with Envelope Breach (`%`) |
| --- | --- | --- | --- | --- | --- |
| `0–5` | `15,236` | `55.78` | `133.00` | `8.353` | `73.057%` |
| `5–10` | `17,513` | `67.74` | `157.57` | `11.535` | `77.993%` |
| `10–15` | `14,360` | `87.72` | `189.38` | `17.793` | `85.306%` |
| `15–20` | `2,891` | `139.94` | `246.67` | `27.513` | `95.296%` |
| **All `50,000`** | **`50,000`** | **`71.99` (`p95 = 176.00`, `p99 = 225.09`, `max = 391.44`)** | — | **`13.286` (`58.908%` any clamp)** | **`79.590%` (`1.468%` `< 2 m` close approach)** |

### Key Empirical Findings (Wind/Dropout Monte Carlo)
1. **Supervisor clamping rises monotonically with wind (`3.3×` from calm to `15–20 m/s`), yet command clamping alone cannot stop super-authority gusts or uncompensated vertical drift:** As peak wind increases from `0–5 m/s` to `15–20 m/s`, mean `SafetySupervisor` clamped ticks rise monotonically from `8.353 → 11.535 → 17.793 → 27.513` ticks/episode (`58.908%` any clamp overall) while median max horizontal separation climbs from `55.78 m → 139.94 m`. Even with `24`–`37` `geofence_radius` clamps zeroing horizontal commands in the worst-3 pure-stdlib replays (`seed=37984` at `15.76 m/s`, `seed=19844` at `18.26 m/s`, `seed=28136` at `16.66 m/s`), sustained gusts above `max_speed_mps = 10 m/s` push the point-mass drone to `max_home_dist_m = 161.36–224.59 m`. Across the worst-50 replays, **`6/50`** breach the `2.0 m` altitude floor and reach `0.0 m` ground altitude under sustained downdrafts and **`8/50`** exceed the `20.0 m` ceiling (up to `22.85 m` in `seed=4194` and `22.38 m` in `seed=28136`), with **`0/50`** `altitude_*` supervisor clamps — including **`2/50`** altitude breaches (`seed=28136`, `seed=8640`) with **`dropout_ticks == 0`** (active `DEGRADED` tracking, `gain_scale = 0.5`), because at long horizontal range `atan2(alt - 3.0, horiz_range) / vfov` falls inside `FollowController`'s `±0.05` `cy` deadband or produces halved tiny climb commands overpowered by vertical wind (while dropout-containing breaches occur across `DEAD_RECKONING`/`HOLD` as well as `DEGRADED` ticks). This quantifies why pre-flight weather limits and hardware autopilot altitude-hold/RTL/brake loops remain mandatory in [safety.md](safety.md).
2. **Fixed-home radius vs long straight rides:** Even in `0–5 m/s` wind, `73.057%` of `30 s` episodes cross the fixed `60 m` home-centered envelope as a `2.0–6.5 m/s` rider travels up to `195 m` away, showing why moving/corridor envelopes or larger surveyed home radii are needed for long follow runs.
3. **Controller `(gain, margin_sigmas)` Pareto frontier (`20` configs × `5,000` episodes, exact `feed_forward=True`):**
   - Holding `margin_sigmas = 3.0` fixed while raising `gain` from `1.0 → 3.0` tightens mean horizontal separation from `49.88 m → 39.19 m` (`p95 max`: `192.10 m → 165.41 m`) and reduces mean clamped ticks slightly (`14.471 → 12.751`, keeping the drone inside the `60 m` circle longer), while `< 2 m` close approaches rise modestly (`1.12% → 1.56%`).
   - Holding `gain = 2.0` fixed while raising `margin_sigmas` from `1.5 → 3.0` cuts `< 2 m` close approaches by **43.2% relative (`2.22% → 1.26%`)** and lifts `p05` minimum distance from `3.54 m → 5.00 m` for only `+3.15 m` mean separation (`39.95 m → 43.10 m`), confirming the safety-margin trade-off in [decisions.md](decisions.md) (D23).
4. **Limits:** Simplified 3D point-mass kinematics only — not PX4/ArduPilot aerodynamics, propulsion thrust margin, or real wind turbulence; never authorizes flight.

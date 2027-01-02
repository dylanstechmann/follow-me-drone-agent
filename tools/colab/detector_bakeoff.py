"""Colab GPU permissive-licence COCO val2017 person-detector recall bake-off.

SYNTHETIC / OFFLINE RESEARCH ONLY — NEVER FLIGHT-READY.
Standalone Colab benchmark runner (NOT imported by ``src/follow_me/``; keeps
``pyproject.toml`` core ``dependencies = []``). Benchmarks strictly permissive
open-licence detectors (Apache-2.0 / BSD-3-Clause; zero AGPL/GPL models per
``docs/camera.md``) on the EXACT seeded 500-photo COCO ``val2017`` person sample
(``seed=2026``, 1,950 non-crowd people) defined by ``tools/detector_recall.py``.

Photos and ONNX weights stay strictly on ephemeral Colab ``/content`` disk and
are NEVER committed to git. Only the compact JSON recall-by-pixel-height
scorecards are downloaded into ``docs/benchmarks/``.

Usage:
    python3 detector_bakeoff.py --data-dir /content/coco500 --weights-dir /content/weights --out colab-detector-bakeoff.json
    python3 detector_bakeoff.py --data-dir /content/coco500 --calib-dir /content/calib100 --weights-dir /content/weights --quant-followup-out colab-quant-followup.json

Note: ``--quant-followup-out`` requires the ``onnx`` Python package for selective
depthwise/head node inspection and a disjoint ``--calib-dir`` containing
``manifest.json`` (list of ``{"file": "images/<name>.jpg"}`` entries) and ``images/``.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import math
import os
import platform
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

try:
    import numpy as np
    import onnxruntime as ort
    from onnxruntime.quantization import (
        CalibrationDataReader,
        CalibrationMethod,
        QuantFormat,
        QuantType,
        quantize_dynamic,
        quantize_static,
    )
    from PIL import Image
    import torch
    import torchvision
except ImportError:  # Allow offline unit testing of pure-stdlib I/O and manifest guards without ML wheels.
    np = None  # type: ignore[assignment]
    ort = None  # type: ignore[assignment]
    CalibrationDataReader = object  # type: ignore[assignment,misc]
    CalibrationMethod = QuantFormat = QuantType = None  # type: ignore[assignment]
    quantize_dynamic = quantize_static = None  # type: ignore[assignment]
    Image = torch = torchvision = None  # type: ignore[assignment]

BAKEOFF_SCHEMA = "follow-me-colab-detector-bakeoff/1"
QUANT_FOLLOWUP_SCHEMA = "follow-me-colab-quant-followup/1"
PAD = 114
CROP_TIMES = 3.0
CROP_MIN = 160.0
EVAL_INPUT_REF = 416  # 416-equivalent height bins matching tools/detector_recall.py
HFOV_DEG = 70.0
BINS = [0, 8, 12, 16, 24, 32, 48, 64, 96, 128, 10_000]
CLEAR = 10
THRESHOLDS = (0.25, 0.35, 0.5)
STRIDES = (8, 16, 32)
PERSON_CLS = 0
NMS_IOU = 0.45
MIN_KEEP_SCORE = 0.05

# Official Megvii YOLOX 0.1.1rc0 Apache-2.0 ONNX exports.
# yolox_nano.onnx SHA-512 matches src/follow_me/website.py VENDOR["yolox-nano"]["integrity"].
YOLOX_MODELS = {
    "yolox_nano": {
        "display_name": "YOLOX-Nano (Apache-2.0, 0.91M)",
        "license": "Apache-2.0",
        "params_m": 0.91,
        "input_size": 416,
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx",
        "expected_sha512_b64": "9p7CLs2vOmfVyQ6OY1mdigX52NusRiEUopIWL7sUJm4xurLQIl3UGU9dyJ8rSrCe1mIj+ZOVEAbPK9ZTT4mKxg==",
        "expected_sha256": "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d",
        "run_crop": True,
        "run_int8": True,
    },
    "yolox_tiny": {
        "display_name": "YOLOX-Tiny (Apache-2.0, 5.06M)",
        "license": "Apache-2.0",
        "params_m": 5.06,
        "input_size": 416,
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx",
        "expected_sha512_b64": None,
        "expected_sha256": "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7",
        "run_crop": True,
        "run_int8": True,
    },
    "yolox_s": {
        "display_name": "YOLOX-S (Apache-2.0, 9.0M)",
        "license": "Apache-2.0",
        "params_m": 9.0,
        "input_size": 640,
        "url": "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
        "expected_sha512_b64": None,
        "expected_sha256": "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
        "run_crop": True,
        "run_int8": False,
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha512_b64_file(path: Path) -> str:
    h = hashlib.sha512()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode("ascii")


MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not isinstance(newurl, str) or not newurl.startswith("https://"):
            raise ValueError(f"Refusing non-HTTPS redirect target: {newurl!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_manifest_file(base_dir: Path, rel_path: object) -> Path:
    """Resolve a manifest-relative image path strictly inside ``base_dir`` without symlinks or traversal."""
    if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
        raise ValueError(f"Invalid manifest file path: {rel_path!r}")
    p = Path(rel_path)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"Manifest file path must be relative without '..': {rel_path!r}")
    base_res = base_dir.resolve(strict=True)
    cur = base_res
    for part in p.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Manifest file path traverses a symlink: {rel_path!r}")
    resolved = cur.resolve(strict=True)
    if not resolved.is_relative_to(base_res) or not resolved.is_file():
        raise ValueError(f"Manifest file path escapes base_dir or is not a regular file: {rel_path!r}")
    return resolved


def download_file(
    url: str,
    dst: Path,
    *,
    expected_sha256: str | None = None,
    expected_sha512_b64: str | None = None,
) -> Path:
    if not url.startswith("https://"):
        raise ValueError(f"Only https:// URLs are permitted, got: {url!r}")
    if dst.is_symlink():
        raise ValueError(f"Refusing symlink destination: {dst}")
    if not dst.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
        tmp: Path | None = None
        try:
            total = 0
            with opener.open(url, timeout=300) as r:
                fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".part", dir=str(dst.parent))
                tmp = Path(tmp_name)
                with os.fdopen(fd, "wb") as f:
                    while True:
                        buf = r.read(1 << 20)
                        if not buf:
                            break
                        total += len(buf)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError(f"Download exceeded {MAX_DOWNLOAD_BYTES} bytes for {url}")
                        f.write(buf)
            if expected_sha512_b64 is not None and sha512_b64_file(tmp) != expected_sha512_b64:
                raise RuntimeError(f"SHA-512 mismatch for downloaded {dst.name}")
            if expected_sha256 is not None and sha256_file(tmp) != expected_sha256:
                raise RuntimeError(f"SHA-256 mismatch for downloaded {dst.name}")
            os.replace(tmp, dst)
        except BaseException:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
    else:
        if expected_sha512_b64 is not None and sha512_b64_file(dst) != expected_sha512_b64:
            raise RuntimeError(f"SHA-512 mismatch for cached {dst.name}")
        if expected_sha256 is not None and sha256_file(dst) != expected_sha256:
            raise RuntimeError(f"SHA-256 mismatch for cached {dst.name}")
    return dst


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    if path.exists() and path.is_dir():
        raise IsADirectoryError(f"Output path points to a directory: {path}")
    if path.is_symlink():
        raise ValueError(f"Refusing symlink output path: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".part", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _describe_host_device() -> str:
    if torch.cuda.is_available():
        return torch.cuda.get_device_name(0)
    cpus = os.cpu_count() or 1
    if os.environ.get("COLAB_RELEASE_TAG") or Path("/content").is_dir():
        return f"none (Colab CPU High-RAM, {cpus} vCPU)"
    return f"none (CPU, {cpus} vCPU)"


def iou(a: list[float], b: list[float]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    denom = a[2] * a[3] + b[2] * b[3] - inter
    return inter / denom if inter > 0.0 and denom > 0.0 else 0.0


def inside_share(a: list[float], b: list[float]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    area = a[2] * a[3]
    return max(0.0, x2 - x1) * max(0.0, y2 - y1) / area if area > 0.0 else 0.0


def make_yolox_grids(size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    xs, ys, ss = [], [], []
    for stride in STRIDES:
        n = size // stride
        gx, gy = np.meshgrid(np.arange(n, dtype=np.float32), np.arange(n, dtype=np.float32))
        xs.append(gx.reshape(-1))
        ys.append(gy.reshape(-1))
        ss.append(np.full(n * n, stride, dtype=np.float32))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(ss)


def decode_yolox_person(
    rows: np.ndarray,
    gx: np.ndarray,
    gy: np.ndarray,
    strides: np.ndarray,
    scale: float,
    x0: float = 0.0,
    y0: float = 0.0,
    threshold: float = MIN_KEEP_SCORE,
) -> list[list[float]]:
    """Vectorized YOLOX decode + NMS matching site/assets/detector.js exactly."""
    arr = rows.reshape(-1, rows.shape[-1])
    scores = arr[:, 4] * arr[:, 5 + PERSON_CLS]
    mask = scores >= threshold
    if not np.any(mask):
        return []
    sub = arr[mask]
    sc = scores[mask]
    gxm, gym, sm = gx[mask], gy[mask], strides[mask]
    cx = (sub[:, 0] + gxm) * sm
    cy = (sub[:, 1] + gym) * sm
    w = np.exp(np.clip(sub[:, 2], -20.0, 20.0)) * sm
    h = np.exp(np.clip(sub[:, 3], -20.0, 20.0)) * sm
    x = cx - 0.5 * w
    y = cy - 0.5 * h

    order = np.argsort(-sc)
    kept: list[list[float]] = []
    for idx in order:
        cand = [float(x[idx]), float(y[idx]), float(w[idx]), float(h[idx]), float(sc[idx])]
        if all(iou(k, cand) < NMS_IOU for k in kept):
            kept.append(cand)
    return [[b[0] / scale + x0, b[1] / scale + y0, b[2] / scale, b[3] / scale, b[4]] for b in kept]


def letterbox_bgr(img: Image.Image, size: int, x0: float = 0.0, y0: float = 0.0, side: float | None = None) -> tuple[np.ndarray, float]:
    """Top-left letterbox crop/frame onto PAD=114 square, returning (1, 3, size, size) float32 BGR."""
    w, h = img.size
    if side is None:
        side = float(max(w, h))
        scale = size / side
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        resized = img.resize((nw, nh), Image.BILINEAR)
        canvas = np.full((size, size, 3), PAD, dtype=np.uint8)
        arr = np.asarray(resized, dtype=np.uint8)
        canvas[:nh, :nw, :] = arr[:size, :size, :]
    else:
        ix0 = max(0, int(round(x0)))
        iy0 = max(0, int(round(y0)))
        iside = max(1, int(round(side)))
        crop = img.crop((ix0, iy0, min(w, ix0 + iside), min(h, iy0 + iside)))
        scale = size / side
        cw, ch = crop.size
        nw = max(1, min(size, int(round(cw * scale))))
        nh = max(1, min(size, int(round(ch * scale))))
        resized = crop.resize((nw, nh), Image.BILINEAR)
        canvas = np.full((size, size, 3), PAD, dtype=np.uint8)
        arr = np.asarray(resized, dtype=np.uint8)
        canvas[:nh, :nw, :] = arr[:nh, :nw, :]
    # RGB -> BGR planes, raw 0..255 float32
    bgr = canvas[:, :, ::-1].astype(np.float32)
    chw = np.transpose(bgr, (2, 0, 1))[None, :, :, :]
    return np.ascontiguousarray(chw), scale


def score_whole_predictions(manifest: list[dict], predictions: dict[str, list[list[float]]]) -> dict[str, object]:
    """Exact replica of tools/detector_recall.py recall_by_height across THRESHOLDS."""
    vfov = 2.0 * math.atan(math.tan(math.radians(HFOV_DEG) / 2.0) * 3.0 / 4.0)
    k_px_m = EVAL_INPUT_REF * 3.0 / 4.0 * 1.75 / (2.0 * math.tan(vfov / 2.0))
    out: dict[str, object] = {}
    for threshold in THRESHOLDS:
        cells: dict[tuple[str, int], list[int]] = {}
        wrong = 0
        for item in manifest:
            scale = EVAL_INPUT_REF / max(item["width"], item["height"])
            people = item["people"]
            matched = [False] * len(people)
            preds = sorted(
                (b for b in predictions[item["file"]] if b[4] >= threshold),
                key=lambda b: -b[4],
            )
            for p in preds:
                best, best_iou = None, 0.5
                for i, g in enumerate(people):
                    if not matched[i]:
                        ov = iou(p, g)
                        if ov >= best_iou:
                            best, best_iou = i, ov
                if best is not None:
                    matched[best] = True
                elif not any(inside_share(p, c) >= 0.5 for c in item["crowd"]):
                    wrong += 1
            for g, m in zip(people, matched):
                h_px = g[3] * scale
                b = next(i for i in range(len(BINS) - 1) if BINS[i] <= h_px < BINS[i + 1])
                for group in ("all", "clear") if g[4] >= CLEAR else ("all",):
                    cell = cells.setdefault((group, b), [0, 0])
                    cell[0] += int(m)
                    cell[1] += 1

        bins_summary = []
        total_found = 0
        total_people = 0
        max_dist_50_m = 0.0
        for b in range(len(BINS) - 1):
            lo, hi = BINS[b], BINS[b + 1]
            all_c = cells.get(("all", b), [0, 0])
            clr_c = cells.get(("clear", b), [0, 0])
            total_found += all_c[0]
            total_people += all_c[1]
            all_r = all_c[0] / all_c[1] if all_c[1] else None
            clr_r = clr_c[0] / clr_c[1] if clr_c[1] else None
            if all_r is not None and all_r >= 0.5 and lo > 0:
                max_dist_50_m = max(max_dist_50_m, k_px_m / lo)
            bins_summary.append({
                "height_px_bin": f"{lo}-{hi if hi < 1000 else 'inf'}",
                "distance_m_70deg": (
                    f"under {k_px_m / lo:.1f}" if hi > 1000
                    else (f"over {k_px_m / hi:.1f}" if lo == 0 else f"{k_px_m / hi:.1f}-{k_px_m / lo:.1f}")
                ),
                "all_found": all_c[0],
                "all_total": all_c[1],
                "all_recall": round(all_r, 4) if all_r is not None else None,
                "clear_found": clr_c[0],
                "clear_total": clr_c[1],
                "clear_recall": round(clr_r, 4) if clr_r is not None else None,
            })
        out[f"{threshold:.2f}"] = {
            "wrong_per_photo": round(wrong / len(manifest), 4),
            "overall_all_recall": round(total_found / total_people, 4) if total_people else 0.0,
            "max_distance_50pct_recall_m": round(max_dist_50_m, 2),
            "bins": bins_summary,
        }
    return out


def score_crop_predictions(manifest: list[dict], crop_preds: list[dict], threshold: float = 0.35) -> dict[str, object]:
    """Exact replica of tools/detector_recall.py crop_gain."""
    by_file = {m["file"]: m for m in manifest}
    found: dict[int, list[int]] = {}
    for entry in crop_preds:
        item = by_file[entry["file"]]
        person = item["people"][entry["person"]]
        hit = any(iou(b, person) >= 0.5 for b in entry["boxes"] if b[4] >= threshold)
        h_px = person[3] * EVAL_INPUT_REF / max(item["width"], item["height"])
        b = next(i for i in range(len(BINS) - 1) if BINS[i] <= h_px < BINS[i + 1])
        cell = found.setdefault(b, [0, 0])
        cell[0] += int(hit)
        cell[1] += 1
    bins_out = []
    tot_f, tot_n = 0, 0
    for b in range(len(BINS) - 1):
        lo, hi = BINS[b], BINS[b + 1]
        c = found.get(b, [0, 0])
        tot_f += c[0]
        tot_n += c[1]
        bins_out.append({
            "height_px_bin": f"{lo}-{hi if hi < 1000 else 'inf'}",
            "crop_found": c[0],
            "crop_total": c[1],
            "crop_recall": round(c[0] / c[1], 4) if c[1] else None,
        })
    return {
        "threshold": threshold,
        "overall_crop_recall": round(tot_f / tot_n, 4) if tot_n else 0.0,
        "bins": bins_out,
    }


def make_ort_session(model_path: Path, use_cuda: bool, *, threads: int | None = None) -> tuple[ort.InferenceSession, str]:
    opts = ort.SessionOptions()
    if not use_cuda and threads is not None:
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
    avail = ort.get_available_providers()
    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if (use_cuda and "CUDAExecutionProvider" in avail) else ["CPUExecutionProvider"]
    sess = ort.InferenceSession(str(model_path), sess_options=opts, providers=providers)
    return sess, sess.get_providers()[0]


def benchmark_yolox(
    model_path: Path,
    size: int,
    manifest: list[dict],
    data_dir: Path,
    *,
    run_crop: bool,
    use_cuda: bool,
    latency_samples: int = 40,
) -> dict[str, object]:
    gx, gy, strides = make_yolox_grids(size)
    eval_threads = min(8, os.cpu_count() or 4)
    sess, active_ep = make_ort_session(model_path, use_cuda=use_cuda, threads=eval_threads)
    inp_name = sess.get_inputs()[0].name
    out_name = sess.get_outputs()[0].name

    # Whole-photo pass
    whole_preds: dict[str, list[list[float]]] = {}
    times_ms: list[float] = []
    for item in manifest:
        with Image.open(_safe_manifest_file(data_dir, item["file"])) as im:
            rgb = im.convert("RGB")
            tensor, scale = letterbox_bgr(rgb, size)
        t0 = time.perf_counter()
        out = sess.run([out_name], {inp_name: tensor})[0]
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        whole_preds[item["file"]] = decode_yolox_person(out[0], gx, gy, strides, scale)

    # Also measure 1-thread CPU median latency on a 40-image sample for edge budgeting
    cpu_sess, _ = make_ort_session(model_path, use_cuda=False, threads=1)
    cpu_times_ms: list[float] = []
    for item in manifest[:latency_samples]:
        with Image.open(_safe_manifest_file(data_dir, item["file"])) as im:
            tensor, _ = letterbox_bgr(im.convert("RGB"), size)
        t0 = time.perf_counter()
        cpu_sess.run([out_name], {inp_name: tensor})
        cpu_times_ms.append((time.perf_counter() - t0) * 1000.0)

    result: dict[str, object] = {
        "input_size": size,
        "model_bytes": model_path.stat().st_size,
        "model_sha256": sha256_file(model_path),
        "inference_provider": active_ep,
        "median_inference_ms": round(statistics.median(times_ms), 3),
        "median_cpu_1t_ms": round(statistics.median(cpu_times_ms), 3),
        "whole_frame": score_whole_predictions(manifest, whole_preds),
    }

    if run_crop:
        result["crop_zoom_035"] = _eval_yolox_crop_zoom(
            sess, inp_name, out_name, size, gx, gy, strides, manifest, data_dir
        )

    return result


def _eval_yolox_crop_zoom(
    sess: ort.InferenceSession,
    inp_name: str,
    out_name: str,
    size: int,
    gx: np.ndarray,
    gy: np.ndarray,
    strides: np.ndarray,
    manifest: list[dict],
    data_dir: Path,
) -> dict[str, object]:
    crop_preds: list[dict] = []
    for item in manifest:
        with Image.open(_safe_manifest_file(data_dir, item["file"])) as im:
            rgb = im.convert("RGB")
            iw, ih = rgb.size
            for k, (x, y, w, h, _kp) in enumerate(item["people"]):
                side = min(max(CROP_TIMES * h, CROP_MIN), iw, ih)
                x0 = min(max(x + w / 2.0 - side / 2.0, 0.0), iw - side)
                y0 = min(max(y + h / 2.0 - side / 2.0, 0.0), ih - side)
                tensor, scale = letterbox_bgr(rgb, size, x0=x0, y0=y0, side=side)
                out = sess.run([out_name], {inp_name: tensor})[0]
                boxes = decode_yolox_person(out[0], gx, gy, strides, scale, x0=x0, y0=y0)
                crop_preds.append({"file": item["file"], "person": k, "boxes": boxes})
    return score_crop_predictions(manifest, crop_preds, threshold=0.35)


def benchmark_ssdlite(manifest: list[dict], data_dir: Path, latency_samples: int = 40) -> dict[str, object]:
    """Benchmark torchvision ssdlite320_mobilenet_v3_large (BSD-3-Clause) on CUDA/CPU."""
    with torch.no_grad():
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        weights = torchvision.models.detection.SSDLite320_MobileNet_V3_Large_Weights.DEFAULT
        model = torchvision.models.detection.ssdlite320_mobilenet_v3_large(
            weights=weights, box_score_thresh=MIN_KEEP_SCORE
        ).to(device).eval()

        # Warmup
        dummy = [torch.zeros(3, 320, 320, device=device)]
        model(dummy)
        if device.type == "cuda":
            torch.cuda.synchronize()

        whole_preds: dict[str, list[list[float]]] = {}
        times_ms: list[float] = []
        for item in manifest:
            with Image.open(_safe_manifest_file(data_dir, item["file"])) as im:
                rgb = im.convert("RGB")
                arr = np.asarray(rgb, dtype=np.float32) / 255.0
                t_in = torch.from_numpy(np.transpose(arr, (2, 0, 1))).to(device)
            if device.type == "cuda":
                torch.cuda.synchronize()
            t0 = time.perf_counter()
            out = model([t_in])[0]
            if device.type == "cuda":
                torch.cuda.synchronize()
            times_ms.append((time.perf_counter() - t0) * 1000.0)
            labels = out["labels"].cpu().numpy()
            scores = out["scores"].cpu().numpy()
            boxes = out["boxes"].cpu().numpy()
            # COCO person label in torchvision detection is 1
            mask = (labels == 1) & (scores >= MIN_KEEP_SCORE)
            pboxes = []
            for b, s in zip(boxes[mask], scores[mask]):
                x1, y1, x2, y2 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
                pboxes.append([x1, y1, x2 - x1, y2 - y1, float(s)])
            whole_preds[item["file"]] = pboxes

        # 1-thread CPU latency sample
        prev_threads = torch.get_num_threads()
        cpu_times_ms: list[float] = []
        try:
            torch.set_num_threads(1)
            model_cpu = model.to("cpu").eval()
            for item in manifest[:latency_samples]:
                with Image.open(_safe_manifest_file(data_dir, item["file"])) as im:
                    arr = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
                    t_in = torch.from_numpy(np.transpose(arr, (2, 0, 1)))
                t0 = time.perf_counter()
                model_cpu([t_in])
                cpu_times_ms.append((time.perf_counter() - t0) * 1000.0)
        finally:
            torch.set_num_threads(prev_threads)

        param_bytes = sum(p.numel() * p.element_size() for p in model_cpu.parameters())
        return {
            "display_name": "SSDLite320-MobileNetV3-Large (BSD-3-Clause, 3.4M)",
            "license": "BSD-3-Clause",
            "params_m": round(sum(p.numel() for p in model_cpu.parameters()) / 1e6, 2),
            "input_size": 320,
            "model_bytes_fp32_params": param_bytes,
            "inference_provider": f"torch-{device}",
            "median_inference_ms": round(statistics.median(times_ms), 3),
            "median_cpu_1t_ms": round(statistics.median(cpu_times_ms), 3),
            "whole_frame": score_whole_predictions(manifest, whole_preds),
        }


class _YoloxCalibrationReader(CalibrationDataReader):
    """Deterministic calibration reader over a disjoint COCO image list."""

    def __init__(self, input_name: str, image_paths: list[Path], size: int) -> None:
        self._input_name = input_name
        self._image_paths = list(image_paths)
        self._size = size
        self._iter = iter(self._image_paths)

    def get_next(self) -> dict[str, np.ndarray] | None:
        try:
            path = next(self._iter)
        except StopIteration:
            return None
        with Image.open(path) as im:
            tensor, _ = letterbox_bgr(im.convert("RGB"), self._size)
        return {self._input_name: tensor}

    def rewind(self) -> None:
        self._iter = iter(self._image_paths)


def _yolox_head_and_depthwise_nodes(onnx_path: Path) -> list[str]:
    """Return sorted depthwise + final 9 decode-head Conv node names for selective QDQ exclusion."""
    import onnx  # lazy: only needed for --quant-followup-out selective node exclusion

    model = onnx.load(str(onnx_path))
    conv_nodes = [n for n in model.graph.node if n.op_type == "Conv"]
    # Final 9 Conv nodes in Megvii YOLOX ONNX are the 3-scale (reg, obj, cls) output heads.
    head_convs = [n.name for n in conv_nodes[-9:] if n.name]
    dw_convs = []
    for n in conv_nodes:
        for attr in n.attribute:
            if attr.name == "group" and attr.i > 1 and n.name:
                dw_convs.append(n.name)
                break
    return sorted(set(head_convs + dw_convs))


def _atomic_quantize_to(dst: Path, fn) -> Path:
    if dst.is_symlink():
        raise ValueError(f"Refusing symlink quantized model path: {dst}")
    if dst.is_file():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".part", dir=str(dst.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        fn(tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dst


def _resolve_disjoint_manifest_paths(
    data_dir: Path,
    calib_dir: Path,
    manifest: list[dict],
    calib_manifest: list[dict],
) -> tuple[list[Path], list[Path]]:
    test_paths = [_safe_manifest_file(data_dir, m["file"]) for m in manifest]
    calib_paths = [_safe_manifest_file(calib_dir, m["file"]) for m in calib_manifest]
    test_names = {p.name for p in test_paths}
    calib_names = {p.name for p in calib_paths}
    test_inodes = {(p.stat().st_dev, p.stat().st_ino) for p in test_paths}
    calib_inodes = {(p.stat().st_dev, p.stat().st_ino) for p in calib_paths}
    if (test_names & calib_names) or (test_inodes & calib_inodes):
        raise RuntimeError(
            "Calibration set must be disjoint from test set (overlapping filenames or file identities)"
        )
    return test_paths, calib_paths


def run_quant_followup(
    *,
    data_dir: Path,
    calib_dir: Path,
    weights_dir: Path,
    out_path: Path,
) -> int:
    """Measure YOLOX-Tiny dynamic INT8 crop-zoom and disjoint-calibrated YOLOX-Nano static QDQ INT8."""
    if ort is None or np is None or Image is None:
        raise RuntimeError("run_quant_followup requires numpy, onnxruntime, and Pillow")
    t0 = time.perf_counter()
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, list) or not manifest:
        raise ValueError(f"Expected non-empty manifest list in {manifest_path}")
    total_people = sum(len(m["people"]) for m in manifest)
    clear_people = sum(sum(1 for p in m["people"] if p[4] >= CLEAR) for m in manifest)
    manifest_sha256 = sha256_file(manifest_path)

    calib_manifest_path = calib_dir / "manifest.json"
    calib_manifest = json.loads(calib_manifest_path.read_text(encoding="utf-8"))
    if not isinstance(calib_manifest, list) or not calib_manifest:
        raise ValueError(f"Expected non-empty calibration manifest in {calib_manifest_path}")
    _test_paths, calib_paths = _resolve_disjoint_manifest_paths(
        data_dir, calib_dir, manifest, calib_manifest
    )
    calib_manifest_sha256 = sha256_file(calib_manifest_path)
    print(
        f"[quant-followup] test={len(manifest)} photos ({total_people} people), "
        f"disjoint calib={len(calib_paths)} photos"
    )

    models_out: dict[str, object] = {}

    # 1. YOLOX-Tiny dynamic INT8 with 3x crop-zoom evaluation (closing Wave 27's missing crop column)
    tiny_spec = YOLOX_MODELS["yolox_tiny"]
    tiny_onnx = download_file(
        tiny_spec["url"],
        weights_dir / "yolox_tiny.onnx",
        expected_sha256=tiny_spec["expected_sha256"],
    )
    tiny_tag = hashlib.sha256(f"{tiny_spec['expected_sha256']}:{ort.__version__}:QUInt8".encode()).hexdigest()[:12]
    tiny_int8 = _atomic_quantize_to(
        weights_dir / f"yolox_tiny_int8_dyn_{tiny_tag}.onnx",
        lambda tmp: quantize_dynamic(str(tiny_onnx), str(tmp), weight_type=QuantType.QUInt8),
    )
    print("[quant-followup] evaluating yolox_tiny_int8_dyn (whole + 3x crop-zoom)...")
    tiny_res = benchmark_yolox(
        tiny_int8, tiny_spec["input_size"], manifest, data_dir, run_crop=True, use_cuda=False
    )
    tiny_res["display_name"] = f"{tiny_spec['display_name']} [ONNX Dynamic INT8]"
    tiny_res["license"] = tiny_spec["license"]
    tiny_res["params_m"] = tiny_spec["params_m"]
    tiny_res["precision"] = "INT8_dynamic"
    models_out["yolox_tiny_int8_dyn"] = tiny_res

    # 2. YOLOX-Nano static calibrated QDQ INT8 (full + selective excluding depthwise & decode heads)
    nano_spec = YOLOX_MODELS["yolox_nano"]
    nano_onnx = download_file(
        nano_spec["url"],
        weights_dir / "yolox_nano.onnx",
        expected_sha256=nano_spec["expected_sha256"],
        expected_sha512_b64=nano_spec["expected_sha512_b64"],
    )

    sess_probe, _ = make_ort_session(nano_onnx, use_cuda=False, threads=1)
    nano_inp_name = sess_probe.get_inputs()[0].name
    dw_plus_head_convs = _yolox_head_and_depthwise_nodes(nano_onnx)

    qdq_variants = (
        (
            "yolox_nano_int8_qdq_full",
            "YOLOX-Nano (Apache-2.0, 0.91M) [Static QDQ INT8 Full]",
            [],
        ),
        (
            "yolox_nano_int8_qdq_selective",
            "YOLOX-Nano (Apache-2.0, 0.91M) [Static QDQ INT8, FP32 DW+Head]",
            dw_plus_head_convs,
        ),
    )
    for var_key, var_label, exclude_nodes in qdq_variants:
        cache_key = hashlib.sha256(
            json.dumps(
                [nano_spec["expected_sha256"], calib_manifest_sha256, exclude_nodes, ort.__version__]
            ).encode("utf-8")
        ).hexdigest()[:12]
        qdq_path = _atomic_quantize_to(
            weights_dir / f"{var_key}_{cache_key}.onnx",
            lambda tmp, exc=exclude_nodes: quantize_static(
                model_input=str(nano_onnx),
                model_output=str(tmp),
                calibration_data_reader=_YoloxCalibrationReader(
                    nano_inp_name, calib_paths, nano_spec["input_size"]
                ),
                quant_format=QuantFormat.QDQ,
                activation_type=QuantType.QUInt8,
                weight_type=QuantType.QInt8,
                calibrate_method=CalibrationMethod.MinMax,
                nodes_to_exclude=exc,
            ),
        )
        print(f"[quant-followup] evaluating {var_key} (excluded={len(exclude_nodes)} nodes)...")
        # Run whole-frame first; also run 3x crop-zoom (reusing open session) if whole-frame recall @ 0.35 >= 0.40
        probe_res = benchmark_yolox(
            qdq_path, nano_spec["input_size"], manifest, data_dir, run_crop=False, use_cuda=False
        )
        wf_rec = probe_res["whole_frame"]["0.35"]["overall_all_recall"]
        if wf_rec >= 0.40:
            print(f"[quant-followup] {var_key} whole_recall@0.35={wf_rec:.4f} >= 0.40 -> running 3x crop-zoom...")
            gx, gy, strides = make_yolox_grids(nano_spec["input_size"])
            crop_sess, _ = make_ort_session(qdq_path, use_cuda=False, threads=min(8, os.cpu_count() or 4))
            probe_res["crop_zoom_035"] = _eval_yolox_crop_zoom(
                crop_sess,
                crop_sess.get_inputs()[0].name,
                crop_sess.get_outputs()[0].name,
                nano_spec["input_size"],
                gx,
                gy,
                strides,
                manifest,
                data_dir,
            )
        else:
            probe_res["crop_zoom_skipped_reason"] = f"whole_frame recall@0.35 ({wf_rec:.4f}) < 0.40 threshold"
        probe_res["display_name"] = var_label
        probe_res["license"] = nano_spec["license"]
        probe_res["params_m"] = nano_spec["params_m"]
        probe_res["precision"] = "INT8_static_QDQ"
        probe_res["excluded_node_count"] = len(exclude_nodes)
        probe_res["calibration_photo_count"] = len(calib_paths)
        probe_res["quantization_config"] = {
            "quant_format": "QDQ",
            "activation_type": "QUInt8",
            "weight_type": "QInt8",
            "calibrate_method": "MinMax",
        }
        models_out[var_key] = probe_res

    payload = {
        "schema": QUANT_FOLLOWUP_SCHEMA,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "synthetic_research_only": True,
        "flight_ready": False,
        "owner_review_performed": False,
        "privacy_and_licence_note": (
            "Evaluated offline on public COCO val2017 photos (CC BY 4.0 annotations; Flickr images stayed on "
            "ephemeral Colab disk and are never committed). Strictly Apache-2.0 YOLOX models "
            f"(zero AGPL/GPL models per docs/camera.md). Static QDQ calibration uses a {len(calib_paths)}-photo "
            "disjoint COCO val2017 subset (zero test-set leakage). Never authorizes flight."
        ),
        "dataset": {
            "source": "COCO val2017 person_keypoints_val2017.json (seed=2026 via tools/detector_recall.py)",
            "photo_count": len(manifest),
            "person_count_all": total_people,
            "person_count_clear_ge10kp": clear_people,
            "manifest_sha256": manifest_sha256,
            "calibration_photo_count": len(calib_paths),
            "calibration_manifest_sha256": calib_manifest_sha256,
            "calibration_disjoint_verified": True,
            "eval_reference_input_px": EVAL_INPUT_REF,
            "eval_hfov_deg": HFOV_DEG,
        },
        "environment": {
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
            "onnxruntime": ort.__version__,
            "ort_providers": ort.get_available_providers(),
            "gpu_name": _describe_host_device(),
        },
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "models": models_out,
    }
    encoded = json.dumps(payload, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    _atomic_write_bytes(out_path, encoded)
    print(f"[quant-followup] wrote {out_path} ({len(encoded)} bytes, sha256={hashlib.sha256(encoded).hexdigest()})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Colab COCO val2017 permissive-licence detector bake-off.")
    parser.add_argument("--data-dir", type=Path, required=True, help="Prepared detector_recall folder (manifest.json + images/)")
    parser.add_argument("--calib-dir", type=Path, default=None, help="Disjoint calibration folder (manifest.json + images/, disjoint from --data-dir) for --quant-followup-out")
    parser.add_argument("--weights-dir", type=Path, required=True, help="Ephemeral weights cache dir")
    parser.add_argument("--out", type=Path, default=None, help="Compact JSON scorecard output path")
    parser.add_argument("--quant-followup-out", type=Path, default=None, help="Compact JSON quantization & crop-zoom follow-up path (requires --calib-dir and the 'onnx' package)")
    args = parser.parse_args()
    if args.out is None and args.quant_followup_out is None:
        parser.error("at least one of --out or --quant-followup-out is required")
    if ort is None or torch is None or torchvision is None or np is None or Image is None:
        raise RuntimeError("detector_bakeoff.py requires numpy, onnxruntime, Pillow, torch, and torchvision")
    if args.out is not None and args.out.exists() and args.out.is_dir():
        parser.error(f"--out points to an existing directory: {args.out}")
    if args.quant_followup_out is not None:
        if args.quant_followup_out.exists() and args.quant_followup_out.is_dir():
            parser.error(f"--quant-followup-out points to an existing directory: {args.quant_followup_out}")
        if args.calib_dir is None:
            parser.error("--calib-dir is required when --quant-followup-out is specified")
        rc = run_quant_followup(
            data_dir=args.data_dir,
            calib_dir=args.calib_dir,
            weights_dir=args.weights_dir,
            out_path=args.quant_followup_out,
        )
        if args.out is None or rc != 0:
            return rc

    t0 = time.perf_counter()
    manifest_path = args.data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, list) or not manifest:
        raise ValueError(f"Expected non-empty manifest list in {manifest_path}")
    total_people = sum(len(m["people"]) for m in manifest)
    clear_people = sum(sum(1 for p in m["people"] if p[4] >= CLEAR) for m in manifest)
    manifest_sha256 = sha256_file(manifest_path)
    print(f"[bakeoff] loaded {len(manifest)} COCO val2017 photos ({total_people} people, {clear_people} clear)")

    use_cuda_ort = "CUDAExecutionProvider" in ort.get_available_providers()
    models_out: dict[str, object] = {}

    for key, spec in YOLOX_MODELS.items():
        onnx_path = download_file(
            spec["url"],
            args.weights_dir / f"{key}.onnx",
            expected_sha256=spec.get("expected_sha256"),
            expected_sha512_b64=spec.get("expected_sha512_b64"),
        )
        print(f"[bakeoff] running {key} FP32 (size={spec['input_size']}, crop={spec['run_crop']})...")
        fp32_res = benchmark_yolox(
            onnx_path, spec["input_size"], manifest, args.data_dir,
            run_crop=spec["run_crop"], use_cuda=use_cuda_ort,
        )
        fp32_res["display_name"] = spec["display_name"]
        fp32_res["license"] = spec["license"]
        fp32_res["params_m"] = spec["params_m"]
        fp32_res["precision"] = "FP32"
        models_out[f"{key}_fp32"] = fp32_res

        if spec["run_int8"]:
            tag = hashlib.sha256(f"{spec['expected_sha256']}:{ort.__version__}:QUInt8".encode()).hexdigest()[:12]
            int8_path = _atomic_quantize_to(
                args.weights_dir / f"{key}_int8_dyn_{tag}.onnx",
                lambda tmp, src=onnx_path: quantize_dynamic(str(src), str(tmp), weight_type=QuantType.QUInt8),
            )
            print(f"[bakeoff] running {key} dynamic INT8 (CPU)...")
            int8_res = benchmark_yolox(
                int8_path, spec["input_size"], manifest, args.data_dir,
                run_crop=False, use_cuda=False,
            )
            int8_res["display_name"] = f"{spec['display_name']} [ONNX Dynamic INT8]"
            int8_res["license"] = spec["license"]
            int8_res["params_m"] = spec["params_m"]
            int8_res["precision"] = "INT8_dynamic"
            models_out[f"{key}_int8_dyn"] = int8_res

    print("[bakeoff] running torchvision ssdlite320_mobilenet_v3_large (BSD-3-Clause)...")
    ssd_res = benchmark_ssdlite(manifest, args.data_dir)
    ssd_res["precision"] = "FP32"
    models_out["ssdlite320_mobilenet_v3_large_fp32"] = ssd_res

    payload = {
        "schema": BAKEOFF_SCHEMA,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "synthetic_research_only": True,
        "flight_ready": False,
        "owner_review_performed": False,
        "privacy_and_licence_note": (
            "Evaluated offline on public COCO val2017 photos (CC BY 4.0 annotations; Flickr images stayed on "
            "ephemeral Colab disk and are never committed). Strictly Apache-2.0 / BSD-3-Clause models "
            "(zero AGPL/GPL models per docs/camera.md). Never tracks non-consenting people or authorizes flight."
        ),
        "dataset": {
            "source": "COCO val2017 person_keypoints_val2017.json (seed=2026 via tools/detector_recall.py)",
            "photo_count": len(manifest),
            "person_count_all": total_people,
            "person_count_clear_ge10kp": clear_people,
            "manifest_sha256": manifest_sha256,
            "eval_reference_input_px": EVAL_INPUT_REF,
            "eval_hfov_deg": HFOV_DEG,
        },
        "environment": {
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
            "onnxruntime": ort.__version__,
            "ort_providers": ort.get_available_providers(),
            "gpu_name": _describe_host_device(),
        },
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "models": models_out,
    }

    encoded = json.dumps(payload, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    _atomic_write_bytes(args.out, encoded)
    print(f"[bakeoff] wrote {args.out} ({len(encoded)} bytes, sha256={hashlib.sha256(encoded).hexdigest()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

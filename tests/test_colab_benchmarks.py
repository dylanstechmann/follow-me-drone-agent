"""Pure-stdlib verification tests for Colab benchmark artifacts and replay oracle.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Zero third-party dependencies (runs in default offline pytest). Verifies:
1. ``tools/colab/mc_scenarios.py`` imports only stdlib + ``follow_me.*`` and
   replays episodes deterministically through unmodified pure-stdlib
   ``simulate_3d_wind`` + ``SafetySupervisor``.
2. ``tools/colab/wind_dropout_mc.py`` and ``tools/colab/detector_bakeoff.py``
   parse cleanly and are never imported by ``src/follow_me/``.
3. Schema, non-authorization flags, licence hygiene (Apache-2.0 / BSD-3-Clause
   only), pinned YOLOX ONNX SHA-256 digests, privacy/path hygiene, and exact
   pure-stdlib worst-50 replay fidelity of
   ``docs/benchmarks/colab-wind-dropout-mc.json`` and
   ``docs/benchmarks/colab-detector-bakeoff.json``.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import math
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
COLAB_DIR = ROOT / "tools" / "colab"
MC_SCENARIOS_PATH = COLAB_DIR / "mc_scenarios.py"
WIND_MC_PATH = COLAB_DIR / "wind_dropout_mc.py"
BAKEOFF_PATH = COLAB_DIR / "detector_bakeoff.py"
MC_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-wind-dropout-mc.json"
BAKEOFF_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-detector-bakeoff.json"
PERMISSIVE_LICENSES = frozenset({"Apache-2.0", "BSD-3-Clause", "MIT"})


def _load_mc_scenarios():
    spec = importlib.util.spec_from_file_location("follow_me_colab_mc_scenarios", MC_SCENARIOS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_colab_scripts_isolation_and_stdlib_oracle() -> None:
    """Ensure ``mc_scenarios.py`` is pure stdlib and ``src/follow_me/`` never imports ``tools/colab``."""
    tree = ast.parse(MC_SCENARIOS_PATH.read_text(encoding="utf-8"), filename=str(MC_SCENARIOS_PATH))
    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in stdlib or top == "follow_me", f"Unexpected non-stdlib import in mc_scenarios.py: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            assert top in stdlib or top == "follow_me", f"Unexpected non-stdlib import in mc_scenarios.py: {node.module}"

    # Verify both Colab runner scripts parse cleanly without importing third-party deps here
    for script in (WIND_MC_PATH, BAKEOFF_PATH):
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))

    # Ensure core package never imports tools/colab or third-party ML libraries
    for py_path in sorted((ROOT / "src" / "follow_me").glob("*.py")):
        src_tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(src_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in {"torch", "torchvision", "onnxruntime", "numpy", "PIL", "tools"}, (
                        f"{py_path.name} unexpectedly imports {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top not in {"torch", "torchvision", "onnxruntime", "numpy", "PIL", "tools"}, (
                    f"{py_path.name} unexpectedly imports from {node.module}"
                )


def test_mc_scenarios_deterministic_stdlib_replay() -> None:
    mcs = _load_mc_scenarios()
    sp0 = mcs.sample_episode_spec(0)
    assert sp0 == mcs.sample_episode_spec(0)
    assert 2.0 <= sp0.rider_speed_mps <= 6.5
    assert 0.0 <= sp0.peak_wind_mps <= 25.0

    fixes = mcs.build_fixes(sp0)
    assert fixes[0].t == 0.0
    assert fixes[-1].t == mcs.DURATION_S
    assert all(b.t > a.t for a, b in zip(fixes, fixes[1:]))

    r1 = mcs.replay_seed_stdlib(0)
    r2 = mcs.replay_seed_stdlib(0)
    assert r1 == r2
    assert r1["total_ticks"] == mcs.NUM_TICKS
    assert r1["max_horiz_dist_m"] >= r1["min_horiz_dist_m"] >= 0.0

    with pytest.raises(ValueError):
        mcs.sample_episode_spec(-1)
    with pytest.raises(ValueError):
        mcs.sample_episode_spec(True)


def test_colab_wind_dropout_mc_scorecard_and_exact_worst50_replay() -> None:
    assert MC_JSON_PATH.is_file(), f"Missing {MC_JSON_PATH}"
    raw = MC_JSON_PATH.read_text(encoding="utf-8")
    assert "/workspace/" not in raw
    assert "@" not in raw
    data = json.loads(raw)

    assert data["schema"] == "follow-me-colab-wind-dropout-mc/1"
    assert data["synthetic_research_only"] is True
    assert data["flight_ready"] is False
    assert data["owner_review_performed"] is False
    assert data["config"]["episodes"] == 50_000
    assert data["config"]["total_gpu_episodes"] == 150_000
    assert sum(row["episodes"] for row in data["wind_regime_breakdown"]) == 50_000

    grid = data["controller_pareto_grid"]
    assert len(grid) == 20
    pairs = {(row["gain"], row["margin_sigmas"]) for row in grid}
    assert len(pairs) == 20
    for row in grid:
        for k in ("mean_horiz_dist_m", "p95_max_horiz_dist_m", "p05_min_horiz_dist_m", "close_approach_lt_2m_pct", "mean_clamped_ticks", "any_breach_pct"):
            assert math.isfinite(row[k]) and row[k] >= 0.0

    worst = data["worst_50_stdlib_replays"]
    assert len(worst) == 50
    assert len({row["seed"] for row in worst}) == 50
    mcs = _load_mc_scenarios()
    # Replay ALL 50 worst stress seeds verbatim through pure-stdlib simulate_3d_wind
    for row in worst:
        replayed = mcs.replay_seed_stdlib(int(row["seed"]))
        for key in (
            "peak_wind_mps",
            "drop_duration_s",
            "max_horiz_dist_m",
            "mean_horiz_dist_m",
            "min_horiz_dist_m",
            "final_horiz_dist_m",
            "max_alt_err_m",
            "min_altitude_m",
            "max_altitude_m",
            "max_home_dist_m",
            "clamped_ticks",
            "envelope_breach_ticks",
            "dropout_ticks",
            "total_ticks",
            "clamp_reasons",
        ):
            assert replayed[key] == row[key], (
                f"seed={row['seed']} mismatch on {key}: expected {row[key]!r}, got {replayed[key]!r}"
            )


def test_colab_detector_bakeoff_scorecard_schema_and_permissive_licences() -> None:
    assert BAKEOFF_JSON_PATH.is_file(), f"Missing {BAKEOFF_JSON_PATH}"
    raw = BAKEOFF_JSON_PATH.read_text(encoding="utf-8")
    assert "/workspace/" not in raw
    assert "@" not in raw
    data = json.loads(raw)

    assert data["schema"] == "follow-me-colab-detector-bakeoff/1"
    assert data["synthetic_research_only"] is True
    assert data["flight_ready"] is False
    assert data["owner_review_performed"] is False

    ds = data["dataset"]
    assert ds["photo_count"] == 500
    assert ds["person_count_all"] == 1950
    assert ds["person_count_clear_ge10kp"] == 755
    assert len(ds["manifest_sha256"]) == 64

    models = data["models"]
    expected_keys = {
        "yolox_nano_fp32",
        "yolox_nano_int8_dyn",
        "yolox_tiny_fp32",
        "yolox_tiny_int8_dyn",
        "yolox_s_fp32",
        "ssdlite320_mobilenet_v3_large_fp32",
    }
    assert expected_keys == set(models.keys())

    # Verify pinned ONNX SHA-256 digests in detector_bakeoff.py match the recorded artifact
    bakeoff_src = BAKEOFF_PATH.read_text(encoding="utf-8")
    for key in ("yolox_nano_fp32", "yolox_tiny_fp32", "yolox_s_fp32"):
        sha = models[key]["model_sha256"]
        assert len(sha) == 64
        assert sha in bakeoff_src, f"Pinned SHA-256 for {key} missing from tools/colab/detector_bakeoff.py"

    for name, entry in models.items():
        assert entry["license"] in PERMISSIVE_LICENSES, f"{name} has non-permissive license {entry['license']}"
        assert "gpl" not in entry["license"].lower()
        assert "ultralytics" not in str(entry.get("display_name", "")).lower()
        wf = entry["whole_frame"]
        for th in ("0.25", "0.35", "0.50"):
            assert th in wf
            assert len(wf[th]["bins"]) == 10
            assert sum(b["all_total"] for b in wf[th]["bins"]) == 1950
            assert 0.0 <= wf[th]["overall_all_recall"] <= 1.0
            assert wf[th]["wrong_per_photo"] >= 0.0

    # Verify crop-zoom recall is measured for all 3 YOLOX FP32 models and beats whole-frame
    for key in ("yolox_nano_fp32", "yolox_tiny_fp32", "yolox_s_fp32"):
        assert "crop_zoom_035" in models[key]
        assert len(models[key]["crop_zoom_035"]["bins"]) == 10
        assert sum(b["crop_total"] for b in models[key]["crop_zoom_035"]["bins"]) == 1950
        assert models[key]["crop_zoom_035"]["overall_crop_recall"] > models[key]["whole_frame"]["0.35"]["overall_all_recall"]

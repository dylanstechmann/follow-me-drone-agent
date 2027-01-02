"""Pure-stdlib verification tests for Colab benchmark artifacts and replay oracle.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Zero third-party dependencies (runs in default offline pytest). Verifies:
1. ``tools/colab/mc_scenarios.py`` and every module under ``src/follow_me/``
   import only Python stdlib + ``follow_me.*`` (AST allowlist check).
2. ``tools/colab/wind_dropout_mc.py`` and ``tools/colab/detector_bakeoff.py``
   parse cleanly without requiring third-party ML libraries at test time.
3. Schema, non-authorization flags, licence hygiene (Apache-2.0 / BSD-3-Clause
   only), per-model pinned YOLOX ONNX SHA-256 & ``website.py`` SHA-512 parity,
   privacy/path hygiene, machine-precision vectorized-vs-stdlib parity audit,
   and exact pure-stdlib worst-50 replay fidelity of
   ``docs/benchmarks/colab-wind-dropout-mc.json`` and
   ``docs/benchmarks/colab-detector-bakeoff.json``.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import urllib.request

import pytest

from follow_me import sim, website

ROOT = Path(__file__).resolve().parents[1]
COLAB_DIR = ROOT / "tools" / "colab"
MC_SCENARIOS_PATH = COLAB_DIR / "mc_scenarios.py"
WIND_MC_PATH = COLAB_DIR / "wind_dropout_mc.py"
BAKEOFF_PATH = COLAB_DIR / "detector_bakeoff.py"
MC_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-wind-dropout-mc.json"
ABLATION_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-altitude-corridor-mc.json"
BAKEOFF_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-detector-bakeoff.json"
QUANT_JSON_PATH = ROOT / "docs" / "benchmarks" / "colab-quant-followup.json"
PERMISSIVE_LICENSES = frozenset({"Apache-2.0", "BSD-3-Clause", "MIT"})


@pytest.fixture(scope="module")
def mcs():
    """Load ``tools/colab/mc_scenarios.py`` once and clean ``sys.modules`` on teardown."""
    mod_name = "_follow_me_test_colab_mc_scenarios"
    prev = sys.modules.get(mod_name)
    spec = importlib.util.spec_from_file_location(mod_name, MC_SCENARIOS_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        if prev is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = prev


def _assert_stdlib_only_imports(py_path: Path) -> None:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in stdlib or top == "follow_me", (
                    f"{py_path.relative_to(ROOT)} imports non-stdlib module {alias.name!r}"
                )
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top = node.module.split(".", 1)[0]
            assert top in stdlib or top == "follow_me", (
                f"{py_path.relative_to(ROOT)} imports from non-stdlib module {node.module!r}"
            )


def _extract_yolox_models_literal() -> dict[str, dict[str, object]]:
    tree = ast.parse(BAKEOFF_PATH.read_text(encoding="utf-8"), filename=str(BAKEOFF_PATH))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "YOLOX_MODELS":
                    val = ast.literal_eval(node.value)
                    assert isinstance(val, dict)
                    return val
    raise AssertionError("YOLOX_MODELS dict not found in tools/colab/detector_bakeoff.py")


def test_colab_scripts_isolation_and_stdlib_allowlist() -> None:
    """Verify ``mc_scenarios.py`` and all ``src/follow_me/**/*.py`` stay pure stdlib."""
    _assert_stdlib_only_imports(MC_SCENARIOS_PATH)
    for script in (WIND_MC_PATH, BAKEOFF_PATH):
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))

    src_files = sorted((ROOT / "src" / "follow_me").rglob("*.py"))
    assert src_files, "Expected Python modules under src/follow_me/"
    for py_path in src_files:
        _assert_stdlib_only_imports(py_path)


def test_mc_scenarios_deterministic_stdlib_replay(mcs) -> None:
    sp0 = mcs.sample_episode_spec(0)
    assert sp0 == mcs.sample_episode_spec(0)
    assert 2.0 <= sp0.rider_speed_mps <= 6.5
    assert 0.0 <= sp0.peak_wind_mps <= 20.0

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


def test_colab_wind_dropout_mc_scorecard_and_exact_worst50_replay(mcs) -> None:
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
    assert data["config"]["total_episodes"] == 150_000
    assert data["config"]["baseline_controller"]["feed_forward"] is True

    wind_bins = data["wind_regime_breakdown"]
    assert [row["peak_wind_bin_mps"] for row in wind_bins] == ["0-5", "5-10", "10-15", "15-20"]
    assert sum(row["episodes"] for row in wind_bins) == 50_000

    grid = data["controller_pareto_grid"]
    assert len(grid) == 20
    assert len({(row["gain"], row["margin_sigmas"]) for row in grid}) == 20
    for row in grid:
        for k in (
            "mean_horiz_dist_m",
            "p95_max_horiz_dist_m",
            "p05_min_horiz_dist_m",
            "close_approach_lt_2m_pct",
            "mean_clamped_ticks",
            "any_breach_pct",
        ):
            assert math.isfinite(row[k]) and row[k] >= 0.0

    # Verify exact float64 vectorized-vs-stdlib 25-seed parity audit
    parity = data["stdlib_parity_audit"]
    assert parity["sample_count"] == 25
    assert len(parity["rows"]) == 25
    assert parity["max_abs_diff_max_hd_m"] <= 1e-3
    assert parity["max_abs_diff_clamped_ticks"] == 0
    for row in parity["rows"]:
        assert row["abs_diff_max_hd_m"] <= 1e-3
        assert row["vectorized_clamped_ticks"] == row["stdlib_clamped_ticks"]
        assert abs(row["vectorized_max_horiz_dist_m"] - row["stdlib_max_horiz_dist_m"]) <= 1e-3
        assert abs(row["vectorized_max_home_dist_m"] - row["stdlib_max_home_dist_m"]) <= 1e-3

    worst = data["worst_stdlib_replays"]
    assert len(worst) == 50
    assert [row["rank"] for row in worst] == list(range(1, 51))
    assert len({row["seed"] for row in worst}) == 50
    scores = [row["vectorized_stress_score"] for row in worst]
    assert scores == sorted(scores, reverse=True)

    # Replay ALL 50 worst stress seeds verbatim through pure-stdlib simulate_3d_wind
    for row in worst:
        replayed = mcs.replay_seed_stdlib(int(row["seed"]))
        assert abs(row["vectorized_max_horiz_dist_m"] - row["max_horiz_dist_m"]) <= 1e-3
        for key in (
            "peak_wind_mps",
            "drop_duration_s",
            "accuracy_m",
            "rider_speed_mps",
            "turn_angle_deg",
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

    # AST-extract YOLOX_MODELS and verify per-key SHA-256 and website.py SHA-512 parity
    yolox_specs = _extract_yolox_models_literal()
    expected_nano_sha512 = website.VENDOR["yolox-nano"]["integrity"].removeprefix("sha512-")
    assert yolox_specs["yolox_nano"]["expected_sha512_b64"] == expected_nano_sha512
    for base_key in ("yolox_nano", "yolox_tiny", "yolox_s"):
        pinned_sha = yolox_specs[base_key]["expected_sha256"]
        assert isinstance(pinned_sha, str) and len(pinned_sha) == 64
        assert models[f"{base_key}_fp32"]["model_sha256"] == pinned_sha

    for name, entry in models.items():
        assert entry["license"] in PERMISSIVE_LICENSES, f"{name} has non-permissive license {entry['license']}"
        assert "gpl" not in entry["license"].lower()
        assert "ultralytics" not in str(entry.get("display_name", "")).lower()
        wf = entry["whole_frame"]
        for th in ("0.25", "0.35", "0.50"):
            assert th in wf
            bins = wf[th]["bins"]
            assert len(bins) == 10
            assert sum(b["all_total"] for b in bins) == 1950
            assert sum(b["clear_total"] for b in bins) == 755
            for b in bins:
                assert b["all_recall"] == round(b["all_found"] / b["all_total"], 4)
                if b["clear_total"] > 0:
                    assert b["clear_recall"] == round(b["clear_found"] / b["clear_total"], 4)
            assert 0.0 <= wf[th]["overall_all_recall"] <= 1.0
            assert wf[th]["wrong_per_photo"] >= 0.0

    # Verify crop-zoom recall is measured for all 3 YOLOX FP32 models and beats whole-frame
    for key in ("yolox_nano_fp32", "yolox_tiny_fp32", "yolox_s_fp32"):
        assert "crop_zoom_035" in models[key]
        cbins = models[key]["crop_zoom_035"]["bins"]
        assert len(cbins) == 10
        assert sum(b["crop_total"] for b in cbins) == 1950
        for b in cbins:
            assert b["crop_recall"] == round(b["crop_found"] / b["crop_total"], 4)
        assert models[key]["crop_zoom_035"]["overall_crop_recall"] > models[key]["whole_frame"]["0.35"]["overall_all_recall"]


def test_sim_detector_profiles_exact_bin_parity_with_colab_bakeoff() -> None:
    """Verify every profile in ``sim.DETECTOR_PROFILES`` matches the Colab JSON bin-for-bin."""
    data = json.loads(BAKEOFF_JSON_PATH.read_text(encoding="utf-8"))
    quant_models = json.loads(QUANT_JSON_PATH.read_text(encoding="utf-8"))["models"]
    models = data["models"]
    expected_midpoints = (4.0, 10.0, 14.0, 20.0, 28.0, 40.0, 56.0, 80.0, 112.0, 160.0)
    profile_to_json = {
        "yolox_nano": "yolox_nano_fp32",
        "yolox_tiny": "yolox_tiny_fp32",
        "yolox_tiny_int8": "yolox_tiny_int8_dyn",
        "yolox_s": "yolox_s_fp32",
        "ssdlite320": "ssdlite320_mobilenet_v3_large_fp32",
    }
    assert set(sim.DETECTOR_PROFILES.keys()) == set(profile_to_json.keys())

    # Mapping must be immutable at runtime.
    with pytest.raises(TypeError):
        sim.DETECTOR_PROFILES["bogus"] = None  # type: ignore[index]

    for profile_id, json_key in profile_to_json.items():
        prof = sim.DETECTOR_PROFILES[profile_id]
        entry = models[json_key]
        assert prof.name == profile_id
        assert prof.license == entry["license"]
        assert prof.license in PERMISSIVE_LICENSES
        assert prof.input_px == entry["input_size"]
        expected_recall = tuple(
            (mid, b["all_recall"])
            for mid, b in zip(expected_midpoints, entry["whole_frame"]["0.35"]["bins"])
        )
        assert prof.recall == expected_recall, f"{profile_id} whole-frame recall curve mismatch"
        crop_entry = entry.get("crop_zoom_035")
        if crop_entry is None and json_key in quant_models:
            crop_entry = quant_models[json_key].get("crop_zoom_035")
        if crop_entry is not None:
            expected_crop = tuple(
                (mid, b["crop_recall"])
                for mid, b in zip(expected_midpoints, crop_entry["bins"])
            )
            assert prof.crop_recall == expected_crop, f"{profile_id} crop_recall curve mismatch"
        else:
            assert prof.crop_recall is None


def test_colab_quant_followup_scorecard_and_disjoint_calibration() -> None:
    """Verify YOLOX-Tiny INT8 3x crop-zoom + disjoint 100-photo static QDQ YOLOX-Nano scorecard."""
    assert QUANT_JSON_PATH.is_file(), f"Missing {QUANT_JSON_PATH}"
    raw = QUANT_JSON_PATH.read_text(encoding="utf-8")
    assert "/workspace/" not in raw and "/home/" not in raw
    assert "@" not in raw
    data = json.loads(raw)
    bakeoff = json.loads(BAKEOFF_JSON_PATH.read_text(encoding="utf-8"))

    assert data["schema"] == "follow-me-colab-quant-followup/1"
    assert data["synthetic_research_only"] is True
    assert data["flight_ready"] is False
    assert data["owner_review_performed"] is False

    ds = data["dataset"]
    assert ds["photo_count"] == 500
    assert ds["person_count_all"] == 1950
    assert ds["person_count_clear_ge10kp"] == 755
    assert ds["manifest_sha256"] == bakeoff["dataset"]["manifest_sha256"]
    assert ds["calibration_photo_count"] == 100
    assert ds["calibration_disjoint_verified"] is True
    assert len(ds["calibration_manifest_sha256"]) == 64
    assert ds["calibration_manifest_sha256"] != ds["manifest_sha256"]

    models = data["models"]
    assert set(models.keys()) == {
        "yolox_tiny_int8_dyn",
        "yolox_nano_int8_qdq_full",
        "yolox_nano_int8_qdq_selective",
    }
    for name, entry in models.items():
        assert entry["license"] in PERMISSIVE_LICENSES
        assert "gpl" not in entry["license"].lower()
        wf = entry["whole_frame"]
        for th in ("0.25", "0.35", "0.50"):
            bins = wf[th]["bins"]
            assert len(bins) == 10
            assert sum(b["all_total"] for b in bins) == 1950
            for b in bins:
                assert b["all_recall"] == round(b["all_found"] / b["all_total"], 4)

    tiny_int8 = models["yolox_tiny_int8_dyn"]
    # Exact reproducibility vs Wave 27 whole-frame YOLOX-Tiny INT8 curve:
    assert tiny_int8["whole_frame"]["0.35"]["bins"] == bakeoff["models"]["yolox_tiny_int8_dyn"]["whole_frame"]["0.35"]["bins"]
    assert "crop_zoom_035" in tiny_int8
    cbins = tiny_int8["crop_zoom_035"]["bins"]
    assert len(cbins) == 10 and sum(b["crop_total"] for b in cbins) == 1950
    assert tiny_int8["crop_zoom_035"]["overall_crop_recall"] > tiny_int8["whole_frame"]["0.35"]["overall_all_recall"]
    # 16-24 px bin exceeds 50% recall unlock threshold:
    bin_16_24 = next(b for b in cbins if b["height_px_bin"] == "16-24")
    assert bin_16_24["crop_recall"] >= 0.50

    # Selective QDQ excluded depthwise + head nodes cleanly on disjoint calibration set:
    assert models["yolox_nano_int8_qdq_full"]["excluded_node_count"] == 0
    assert models["yolox_nano_int8_qdq_selective"]["excluded_node_count"] >= 9
    assert models["yolox_nano_int8_qdq_selective"]["calibration_photo_count"] == 100


def test_opt_in_metric_altitude_hold_eliminates_all_worst50_altitude_breaches(mcs) -> None:
    """Prove ``altitude_hold_gain_per_m=0.60`` reduces worst-50 altitude breaches from 14/50 to 0/50."""
    data = json.loads(MC_JSON_PATH.read_text(encoding="utf-8"))
    worst = data["worst_stdlib_replays"]
    min_alt = data["config"]["envelope"]["min_altitude_m"]
    max_alt = data["config"]["envelope"]["max_altitude_m"]

    baseline_breaches = 0
    held_breaches = 0
    for row in worst:
        seed = int(row["seed"])
        if row["min_altitude_m"] < min_alt - 1e-6 or row["max_altitude_m"] > max_alt + 1e-6:
            baseline_breaches += 1
        held = mcs.replay_seed_stdlib(seed, altitude_hold_gain_per_m=0.60)
        assert held["altitude_hold_gain_per_m"] == 0.60
        assert held["altitude_hold_overflow_ticks"] == 0
        if held["min_altitude_m"] < min_alt - 1e-6 or held["max_altitude_m"] > max_alt + 1e-6:
            held_breaches += 1
        assert held["min_altitude_m"] >= min_alt - 1e-6, f"seed={seed} min_alt={held['min_altitude_m']}"
        assert held["max_altitude_m"] <= max_alt + 1e-6, f"seed={seed} max_alt={held['max_altitude_m']}"

    baseline_one = mcs.replay_seed_stdlib(int(worst[0]["seed"]))
    assert "altitude_hold_gain_per_m" not in baseline_one
    assert "altitude_hold_overflow_ticks" not in baseline_one
    overflow_one = mcs.replay_seed_stdlib(int(worst[0]["seed"]), altitude_hold_gain_per_m=1e308)
    assert overflow_one["altitude_hold_overflow_ticks"] > 0
    assert baseline_breaches == 14
    assert held_breaches == 0


def test_wind_dropout_mc_vectorized_altitude_hold_parity_and_validation(mcs, tmp_path: Path) -> None:
    """When torch is available, verify vectorized altitude-hold validation, overflow telemetry, and stdlib parity."""
    torch = pytest.importorskip("torch")
    mod_name = "_follow_me_test_colab_wind_dropout_mc"
    spec = importlib.util.spec_from_file_location(mod_name, WIND_MC_PATH)
    assert spec is not None and spec.loader is not None
    wmc = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = wmc
    try:
        spec.loader.exec_module(wmc)
        arrays = wmc._build_batch_arrays(0, 4)
        dev = torch.device("cpu")

        for bad_gain in (0.0, -0.5, float("nan"), float("inf"), float("-inf"), True, False, 10**400, "0.6"):
            with pytest.raises(ValueError, match="altitude_hold_gain_per_m"):
                wmc.run_vectorized_batch(arrays, dev, altitude_hold_gain_per_m=bad_gain)

        base_vec = wmc.run_vectorized_batch(arrays, dev)
        assert "altitude_hold_overflow_ticks" not in base_vec

        held_vec = wmc.run_vectorized_batch(arrays, dev, altitude_hold_gain_per_m=0.60)
        assert "altitude_hold_overflow_ticks" in held_vec
        for i in range(4):
            ref = mcs.replay_seed_stdlib(i, altitude_hold_gain_per_m=0.60)
            assert int(held_vec["altitude_hold_overflow_ticks"][i]) == ref["altitude_hold_overflow_ticks"]
            assert abs(float(held_vec["max_horiz_dist_m"][i]) - ref["max_horiz_dist_m"]) <= 1e-3
            assert abs(float(held_vec["max_alt_err_m"][i]) - ref["max_alt_err_m"]) <= 1e-3
            assert abs(float(held_vec["min_altitude_m"][i]) - ref["min_altitude_m"]) <= 1e-3
            assert abs(float(held_vec["max_altitude_m"][i]) - ref["max_altitude_m"]) <= 1e-3
            assert int(held_vec["clamped_ticks"][i]) == ref["clamped_ticks"]
            assert int(held_vec["envelope_breach_ticks"][i]) == ref["envelope_breach_ticks"]

        ov_vec = wmc.run_vectorized_batch(arrays, dev, altitude_hold_gain_per_m=1e308)
        assert int(ov_vec["altitude_hold_overflow_ticks"].sum()) > 0
        for i in range(4):
            ref_ov = mcs.replay_seed_stdlib(i, altitude_hold_gain_per_m=1e308)
            assert int(ov_vec["altitude_hold_overflow_ticks"][i]) == ref_ov["altitude_hold_overflow_ticks"]
            assert math.isfinite(float(ov_vec["max_alt_err_m"][i]))
            assert math.isfinite(float(ov_vec["min_altitude_m"][i]))
            assert math.isfinite(float(ov_vec["max_altitude_m"][i]))
            assert abs(float(ov_vec["max_alt_err_m"][i]) - ref_ov["max_alt_err_m"]) <= 1e-3
            assert abs(float(ov_vec["min_altitude_m"][i]) - ref_ov["min_altitude_m"]) <= 1e-3
            assert abs(float(ov_vec["max_altitude_m"][i]) - ref_ov["max_altitude_m"]) <= 1e-3
            assert int(ov_vec["clamped_ticks"][i]) == ref_ov["clamped_ticks"]

        # Vectorized convex corridor half-plane clamping + breach-subtype parity vs stdlib
        hp = wmc._build_corridor_halfplanes(0, 4, 30.0)
        for ah_gain in (None, 0.60):
            corr_vec = wmc.run_vectorized_batch(
                arrays, dev, altitude_hold_gain_per_m=ah_gain, corridor_halfplanes=hp
            )
            for i in range(4):
                ref_c = mcs.replay_seed_stdlib(i, altitude_hold_gain_per_m=ah_gain, corridor_half_width_m=30.0)
                assert abs(float(corr_vec["max_horiz_dist_m"][i]) - ref_c["max_horiz_dist_m"]) <= 1e-3
                assert abs(float(corr_vec["max_alt_err_m"][i]) - ref_c["max_alt_err_m"]) <= 1e-3
                for tk in (
                    "clamped_ticks",
                    "envelope_breach_ticks",
                    "horizontal_breach_ticks",
                    "altitude_breach_ticks",
                    "ground_hit_ticks",
                    "ceiling_breach_ticks",
                ):
                    assert int(corr_vec[tk][i]) == int(ref_c[tk]), (ah_gain, i, tk)

        # Dynamic corridor width ablation runner & hardened _atomic_write_bytes
        abl_out = tmp_path / "abl20.json"
        wmc.run_altitude_corridor_ablation(
            episodes=4, corridor_half_width_m=20.0, worst_k=2, out_path=abl_out
        )
        abl_doc = json.loads(abl_out.read_text(encoding="utf-8"))
        assert any(r["id"] == "corridor_20m_alt_hold_060" for r in abl_doc["regimes"])
        assert abl_doc["stdlib_parity_audit"]["max_abs_diff_breach_ticks"] == 0
        sym_out = tmp_path / "sym.json"
        sym_out.symlink_to(abl_out)
        with pytest.raises(ValueError, match="symlink"):
            wmc._atomic_write_bytes(sym_out, b"{}")
    finally:
        sys.modules.pop(mod_name, None)


def test_colab_altitude_corridor_mc_scorecard_and_exact_worst25_replay(mcs) -> None:
    """Verify paired 50k×6 altitude-hold + ±30 m corridor ablation and verbatim worst-25 stdlib replays."""
    assert ABLATION_JSON_PATH.is_file(), f"Missing {ABLATION_JSON_PATH}"
    raw = ABLATION_JSON_PATH.read_text(encoding="utf-8")
    assert "/workspace/" not in raw and "/home/" not in raw
    assert "@" not in raw
    data = json.loads(raw)

    assert data["schema"] == "follow-me-colab-altitude-corridor-mc/1"
    assert data["synthetic_research_only"] is True
    assert data["flight_ready"] is False
    assert data["owner_review_performed"] is False
    assert data["config"]["episodes_per_regime"] == 50_000
    assert data["config"]["total_episodes"] == 300_000
    assert data["config"]["corridor_half_width_m"] == 30.0

    regimes = data["regimes"]
    expected_ids = [
        "baseline_fixed_60m",
        "fixed_60m_alt_hold_030",
        "fixed_60m_alt_hold_060",
        "fixed_60m_alt_hold_100",
        "corridor_30m_no_alt_hold",
        "corridor_30m_alt_hold_060",
    ]
    assert [r["id"] for r in regimes] == expected_ids
    by_id = {r["id"]: r for r in regimes}
    for r in regimes:
        assert r["altitude_hold_overflow_episodes"] == 0
        assert sum(b["episodes"] for b in r["wind_regime_breakdown"]) == 50_000
        for k in (
            "median_max_horiz_dist_m",
            "p95_max_horiz_dist_m",
            "max_alt_err_p95_m",
            "any_envelope_breach_pct",
            "horizontal_breach_pct",
            "altitude_breach_pct",
            "ground_hit_pct",
            "ceiling_breach_pct",
        ):
            assert math.isfinite(r[k]) and r[k] >= 0.0

    # Empirical monotonicity & physical gains across paired regimes:
    assert by_id["baseline_fixed_60m"]["ground_hit_pct"] > 20.0
    assert by_id["fixed_60m_alt_hold_030"]["ground_hit_pct"] == 0.0
    assert by_id["fixed_60m_alt_hold_060"]["ground_hit_pct"] == 0.0
    assert by_id["fixed_60m_alt_hold_100"]["altitude_breach_pct"] == 0.0
    assert by_id["corridor_30m_alt_hold_060"]["horizontal_breach_pct"] < by_id["baseline_fixed_60m"]["horizontal_breach_pct"]
    assert by_id["corridor_30m_alt_hold_060"]["any_envelope_breach_pct"] < by_id["baseline_fixed_60m"]["any_envelope_breach_pct"]
    assert by_id["corridor_30m_alt_hold_060"]["ground_hit_pct"] == 0.0

    parity = data["stdlib_parity_audit"]
    assert parity["regime_id"] == "corridor_30m_alt_hold_060"
    assert parity["sample_count"] == 25
    assert len(parity["rows"]) == 25
    assert parity["max_abs_diff_max_hd_m"] <= 1e-3
    assert parity["max_abs_diff_clamped_ticks"] == 0
    assert parity["max_abs_diff_breach_ticks"] == 0
    for row in parity["rows"]:
        assert row["abs_diff_max_hd_m"] <= 1e-3
        assert row["vectorized_clamped_ticks"] == row["stdlib_clamped_ticks"]
        assert row["vectorized_envelope_breach_ticks"] == row["stdlib_envelope_breach_ticks"]

    worst = data["worst_corridor_alt_hold_replays"]
    assert len(worst) == 25
    assert [row["rank"] for row in worst] == list(range(1, 26))
    assert len({row["seed"] for row in worst}) == 25
    scores = [row["vectorized_stress_score"] for row in worst]
    assert scores == sorted(scores, reverse=True)

    # Replay ALL 25 worst corridor + alt-hold seeds verbatim through pure-stdlib simulate_3d_wind
    for row in worst:
        replayed = mcs.replay_seed_stdlib(
            int(row["seed"]),
            altitude_hold_gain_per_m=0.60,
            corridor_half_width_m=30.0,
        )
        assert abs(row["vectorized_max_horiz_dist_m"] - row["max_horiz_dist_m"]) <= 1e-3
        for key in (
            "peak_wind_mps",
            "drop_duration_s",
            "accuracy_m",
            "rider_speed_mps",
            "turn_angle_deg",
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
            "horizontal_breach_ticks",
            "altitude_breach_ticks",
            "ground_hit_ticks",
            "ceiling_breach_ticks",
            "corridor_vertex_count",
            "corridor_max_radius_m",
            "dropout_ticks",
            "total_ticks",
            "clamp_reasons",
        ):
            assert replayed[key] == row[key], (
                f"seed={row['seed']} mismatch on {key}: expected {row[key]!r}, got {replayed[key]!r}"
            )

    # Pure-stdlib corridor replay with altitude_hold_gain_per_m=None also runs cleanly
    corr_no_ah = mcs.replay_seed_stdlib(0, altitude_hold_gain_per_m=None, corridor_half_width_m=30.0)
    assert corr_no_ah["corridor_vertex_count"] >= 4
    assert "altitude_hold_gain_per_m" not in corr_no_ah


def test_detector_bakeoff_security_and_disjoint_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline unit tests for detector_bakeoff pure-stdlib path, download, and disjointness guards."""
    mod_name = "_detector_bakeoff_test"
    spec = importlib.util.spec_from_file_location(mod_name, BAKEOFF_PATH)
    assert spec is not None and spec.loader is not None
    db = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = db
    try:
        spec.loader.exec_module(db)

        data_dir = tmp_path / "data"
        calib_dir = tmp_path / "calib"
        (data_dir / "images").mkdir(parents=True)
        (calib_dir / "images").mkdir(parents=True)
        img_a = data_dir / "images" / "a.jpg"
        img_b = calib_dir / "images" / "b.jpg"
        img_a.write_bytes(b"img-a")
        img_b.write_bytes(b"img-b")
        outside = tmp_path / "outside.jpg"
        outside.write_bytes(b"secret")

        # _safe_manifest_file allows clean relative regular files and rejects traversal/abs/NUL/symlinks
        assert db._safe_manifest_file(data_dir, "images/a.jpg") == img_a.resolve()
        for bad_rel in ("../outside.jpg", "/etc/passwd", "images/a\x00.jpg", ""):
            with pytest.raises(ValueError):
                db._safe_manifest_file(data_dir, bad_rel)
        sym_file = data_dir / "images" / "sym.jpg"
        sym_file.symlink_to(img_a)
        with pytest.raises(ValueError, match="symlink"):
            db._safe_manifest_file(data_dir, "images/sym.jpg")
        sym_dir = data_dir / "symdir"
        sym_dir.symlink_to(data_dir / "images")
        with pytest.raises(ValueError, match="symlink"):
            db._safe_manifest_file(data_dir, "symdir/a.jpg")

        # _resolve_disjoint_manifest_paths passes disjoint dirs and rejects basename & hardlink inode overlap
        t_paths, c_paths = db._resolve_disjoint_manifest_paths(
            data_dir, calib_dir, [{"file": "images/a.jpg"}], [{"file": "images/b.jpg"}]
        )
        assert len(t_paths) == 1 and len(c_paths) == 1
        same_name = calib_dir / "images" / "a.jpg"
        same_name.write_bytes(b"other")
        with pytest.raises(RuntimeError, match="disjoint"):
            db._resolve_disjoint_manifest_paths(
                data_dir, calib_dir, [{"file": "images/a.jpg"}], [{"file": "images/a.jpg"}]
            )
        same_name.unlink()
        hardlink = calib_dir / "images" / "alias.jpg"
        os.link(img_a, hardlink)
        with pytest.raises(RuntimeError, match="disjoint"):
            db._resolve_disjoint_manifest_paths(
                data_dir, calib_dir, [{"file": "images/a.jpg"}], [{"file": "images/alias.jpg"}]
            )

        # _HttpsOnlyRedirectHandler blocks non-HTTPS redirects
        handler = db._HttpsOnlyRedirectHandler()
        req = urllib.request.Request("https://example.com/a")
        with pytest.raises(ValueError, match="non-HTTPS"):
            handler.redirect_request(req, None, 302, "Found", {}, "http://example.com/b")

        # download_file: rejects non-HTTPS, symlink target, size overflow, hash mismatch, and leaks 0 .part files on open() error
        dst = tmp_path / "weights" / "m.onnx"
        with pytest.raises(ValueError, match="https://"):
            db.download_file("http://example.com/m.onnx", dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        sym_dst = dst.parent / "sym.onnx"
        sym_dst.symlink_to(outside)
        with pytest.raises(ValueError, match="symlink"):
            db.download_file("https://example.com/m.onnx", sym_dst)

        class _BoomOpener:
            def open(self, url, timeout=300):
                raise OSError("network down")

        monkeypatch.setattr(db.urllib.request, "build_opener", lambda *a, **kw: _BoomOpener())
        with pytest.raises(OSError, match="network down"):
            db.download_file("https://example.com/m.onnx", dst)
        assert list(dst.parent.glob("*.part")) == []

        payload = b"hello-onnx-bytes"
        good_sha256 = hashlib.sha256(payload).hexdigest()
        good_sha512 = base64.b64encode(hashlib.sha512(payload).digest()).decode("ascii")

        class _FakeResp:
            def __init__(self, data: bytes):
                self._chunks = [data[:8], data[8:], b""]
            def read(self, _n: int) -> bytes:
                return self._chunks.pop(0)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _OkOpener:
            def open(self, url, timeout=300):
                return _FakeResp(payload)

        monkeypatch.setattr(db.urllib.request, "build_opener", lambda *a, **kw: _OkOpener())
        monkeypatch.setattr(db, "MAX_DOWNLOAD_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeded"):
            db.download_file("https://example.com/m.onnx", dst)
        assert not dst.exists() and list(dst.parent.glob("*.part")) == []

        monkeypatch.setattr(db, "MAX_DOWNLOAD_BYTES", 1024)
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            db.download_file("https://example.com/m.onnx", dst, expected_sha256="0" * 64)
        assert not dst.exists() and list(dst.parent.glob("*.part")) == []

        assert db.download_file(
            "https://example.com/m.onnx", dst, expected_sha256=good_sha256, expected_sha512_b64=good_sha512
        ) == dst
        assert dst.read_bytes() == payload
        with pytest.raises(RuntimeError, match="SHA-512 mismatch"):
            db.download_file("https://example.com/m.onnx", dst, expected_sha512_b64="bad")

        # _atomic_write_bytes rejects directories and symlinks
        with pytest.raises(IsADirectoryError):
            db._atomic_write_bytes(dst.parent, b"{}")
        with pytest.raises(ValueError, match="symlink"):
            db._atomic_write_bytes(sym_dst, b"{}")
    finally:
        sys.modules.pop(mod_name, None)

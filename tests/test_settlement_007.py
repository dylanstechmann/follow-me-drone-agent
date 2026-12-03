"""Tests for settlement-007 R3 SPC batch dry-run harness, quantitative tag_enclosure
lip-thickness x extrusion-width trade table, operations-contribution/5, vendored pins,
and fail-closed non-authorizing boundaries."""

import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from follow_me import r3_spc_batch_harness as spc
from follow_me import settlement_007 as s07
from follow_me import settlement_007_contract as contract

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V7_PATH = REPO_ROOT / "examples" / "settlement-007" / "scenario.json"
SPC_ANALYSIS_PATH = (
    REPO_ROOT / "examples" / "settlement-007" / "r3-spc-batch-and-lip-trade.json"
)
CONTRIBUTION_V7_PATH = (
    REPO_ROOT / "examples" / "settlement-007" / "operations-contribution.json"
)
CONTRACT_PATH = REPO_ROOT / "src" / "follow_me" / "settlement_007_contract.py"
READINESS_PATH = REPO_ROOT / "fabrication" / "readiness.json"
TAG_SCAD_PATH = REPO_ROOT / "cad" / "tag_enclosure.scad"

PINNED_SCENARIO_V7_BYTES = 16908
PINNED_SCENARIO_V7_SHA256 = (
    "c116fd948ed6bd31aa4b4f4145330ab20ae06b77cb656273a021050c145ab475"
)
PINNED_CONTRACT_BYTES = 107744
PINNED_CONTRACT_SHA256 = (
    "90c3245a41067833281c309ffb885be0e30c7be7a5256885f92b5f444c2f511e"
)
PINNED_SPC_ANALYSIS_BYTES = 437141
PINNED_SPC_ANALYSIS_SHA256 = (
    "7e3c591198a2129f7ab61553abcf9dc34d2f08fc310c6ef0395b30575b533c12"
)
PINNED_CONTRIBUTION_V7_BYTES = 11763
PINNED_CONTRIBUTION_V7_SHA256 = (
    "f5924a606e0f0357352b6c6ceb0566d1d8842136267002bb10d3849759d4b575"
)

ACTIVE_DRONE_SITES = [
    "earth-subsurface",
    "earth-surface-rural-florida",
    "sky-island",
]
EXCLUDED_DRONE_SITES = {
    "deep-space-ship",
    "earth-underwater",
    "moon-subsurface",
    "orbital-station",
    "satellite-platform",
}
EXPECTED_CAD_PARTS = [
    "flex_test_bars",
    "fit_gauge",
    "thrust_stand",
    "tag_enclosure",
]


@pytest.fixture(scope="module")
def built_spc_bytes() -> bytes:
    """Build the full 720-sample SPC harness once per test module to avoid redundant I/O."""
    return contract.canonical_json_bytes(spc.build_r3_spc_batch_and_lip_trade())


def test_vendored_scenario_v7_and_contract_pins_fail_closed(tmp_path):
    contract_raw = CONTRACT_PATH.read_bytes()
    assert b"\r" not in contract_raw
    assert len(contract_raw) == PINNED_CONTRACT_BYTES
    assert hashlib.sha256(contract_raw).hexdigest() == PINNED_CONTRACT_SHA256
    assert s07.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256
    assert spc.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256

    tampered_len = tmp_path / "contract_len.py"
    tampered_len.write_bytes(contract_raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s07.verify_vendored_contract_pin(tampered_len)

    tampered_sha = tmp_path / "contract_sha.py"
    tampered_sha.write_bytes(
        contract_raw.replace(b"settlement-007", b"settlement_007", 1)
    )
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s07.verify_vendored_contract_pin(tampered_sha)

    raw = SCENARIO_V7_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V7_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V7_SHA256

    scenario, sha = s07.load_scenario_v7(SCENARIO_V7_PATH)
    assert sha == PINNED_SCENARIO_V7_SHA256
    assert contract.validate_scenario(scenario, raise_on_error=False) == []
    assert scenario["schema"] == "settlement-operations-scenario/5"
    assert scenario["scenario_id"] == "settlement-007"
    assert scenario["primary_tie_break_mode"] == "prefer_non_humanoid_stationary_first"
    assert len(scenario["sites"]) == 9
    assert len(scenario["contributing_repos"]) == 14
    assert len(scenario["retired_repos"]) == 6

    tampered_scen_len = tmp_path / "scenario_len.json"
    tampered_scen_len.write_bytes(raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s07.load_scenario_v7(tampered_scen_len)

    tampered_scen_sha = tmp_path / "scenario_sha.json"
    tampered_scen_sha.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s07.load_scenario_v7(tampered_scen_sha)


def test_committed_artifacts_match_reemit_pins_and_have_no_workspace_paths(built_spc_bytes):
    spc_raw = SPC_ANALYSIS_PATH.read_bytes()
    assert b"\r" not in spc_raw
    assert len(spc_raw) == PINNED_SPC_ANALYSIS_BYTES
    assert hashlib.sha256(spc_raw).hexdigest() == PINNED_SPC_ANALYSIS_SHA256
    assert built_spc_bytes == spc_raw

    contrib_raw = CONTRIBUTION_V7_PATH.read_bytes()
    assert b"\r" not in contrib_raw
    assert len(contrib_raw) == PINNED_CONTRIBUTION_V7_BYTES
    assert hashlib.sha256(contrib_raw).hexdigest() == PINNED_CONTRIBUTION_V7_SHA256
    emitted_contrib = contract.canonical_json_bytes(s07.build_operations_contribution())
    assert emitted_contrib == contrib_raw
    assert contract.canonical_json_bytes(s07.build_operations_contribution()) == emitted_contrib

    host_prefix = "/" + "workspace/"
    for path in (
        SCENARIO_V7_PATH,
        SPC_ANALYSIS_PATH,
        CONTRIBUTION_V7_PATH,
        REPO_ROOT / "docs" / "settlement-007.md",
        REPO_ROOT / "src" / "follow_me" / "r3_spc_batch_harness.py",
        REPO_ROOT / "src" / "follow_me" / "settlement_007.py",
        REPO_ROOT / "tests" / "test_settlement_007.py",
    ):
        text = path.read_text(encoding="utf-8")
        assert host_prefix not in text, f"host path leaked into {path.name}"
        assert str(REPO_ROOT) not in text, f"repo root leaked into {path.name}"


def test_spc_math_helper_exact_cp_cpk_and_control_limits():
    # Exact analytical verification on a 5-point subgroup: [9.9, 10.0, 10.0, 10.0, 10.1]
    vals = [Decimal("9.9"), Decimal("10.0"), Decimal("10.0"), Decimal("10.0"), Decimal("10.1")]
    stats = spc.compute_characteristic_spc(
        vals, Decimal("9.7"), Decimal("10.0"), Decimal("10.3")
    )
    assert stats["x_bar"] == "10"
    assert stats["r_batch"] == "0.2"
    assert stats["r_bar"] == "0.2"
    # s = sqrt((0.01 + 0.01) / 4) = sqrt(0.005) = 0.070710678...
    assert stats["s"] == "0.070711"
    # Cp = 0.6 / (6 * sqrt(0.005)) = 1.414214
    assert stats["cp"] == "1.414214"
    assert stats["cpk"] == "1.414214"
    assert stats["oos_count"] == 0
    assert stats["oos_defect_rate_pct"] == "0"
    cl = stats["control_limits"]
    assert cl["subgroup_size"] == 5
    assert cl["subgroup_count"] == 1
    assert cl["xbar_r_chart"]["ucl"] == "10.1154"
    assert cl["xbar_r_chart"]["lcl"] == "9.8846"
    assert cl["r_chart"]["ucl"] == "0.4228"
    assert cl["r_chart"]["lcl"] == "0"

    # Off-center shift: Cp unchanged, Cpk drops sharply
    shifted = [v + Decimal("0.2") for v in vals]
    stats_shifted = spc.compute_characteristic_spc(
        shifted, Decimal("9.7"), Decimal("10.0"), Decimal("10.3")
    )
    assert stats_shifted["cp"] == "1.414214"
    assert Decimal(stats_shifted["cpk"]) < Decimal("0.5")


def test_spc_batch_harness_regimes_and_100pct_adversarial_rejection():
    doc, _ = contract.load_strict_json(SPC_ANALYSIS_PATH)
    assert doc["schema"] == "follow-me-drone-r3-spc-batch-and-lip-trade/1"
    assert doc["scenario_id"] == "settlement-007"
    assert doc["scenario_sha256"] == PINNED_SCENARIO_V7_SHA256
    assert doc["r3_printed"] is False
    assert doc["r4_tested"] is False
    assert doc["r5_released"] is False
    assert doc["r5_manual_only"] is True
    assert doc["physical_flight_ready"] is False
    assert doc["habitability_assessed"] is False
    assert doc["cad_file_modified"] is False
    assert doc["owner_measurement_pending"] is True
    assert doc["sustainability"] == "not_assessed"
    assert doc["nothing_has_flown"] is True

    for src in doc["sources"]:
        assert (REPO_ROOT / src).exists(), f"missing source: {src}"

    harness = doc["spc_batch_harness"]
    assert harness["evaluator_function"] == "follow_me.r3_tolerance_analyzer.evaluate_candidate_measurement"
    assert harness["mutates_repository_state"] is False
    assert harness["evaluated_parts"] == EXPECTED_CAD_PARTS
    assert harness["batch_sizes"] == [5, 10, 30]
    assert harness["regimes"] == [
        "nominal_centered",
        "calibration_drift",
        "extrusion_jitter",
        "adversarial",
    ]

    summary = harness["summary"]
    assert summary["total_batches"] == 48
    assert summary["total_samples_evaluated"] == 720
    assert summary["adversarial_batches_count"] == 12
    assert summary["adversarial_samples_evaluated"] == 180
    assert summary["adversarial_samples_rejected"] == 180
    assert summary["adversarial_samples_accepted"] == 0
    assert summary["adversarial_fail_closed_rejection_rate_pct"] == "100"
    assert summary["all_samples_preserve_r3_false_r5_false_flight_false"] is True

    batches = harness["batches"]
    assert len(batches) == 48
    by_key = {(b["part_id"], b["regime"], b["batch_size"]): b for b in batches}
    assert len(by_key) == 48

    for part_id in EXPECTED_CAD_PARTS:
        # Nominal centered N=30: capable, 0 OOS, 0 rejected
        nom30 = by_key[(part_id, "nominal_centered", 30)]
        assert Decimal(nom30["min_dimensional_cp"]) >= Decimal("1.33")
        assert Decimal(nom30["min_dimensional_cpk"]) >= Decimal("1.33")
        assert nom30["batch_any_char_oos_count"] == 0
        assert nom30["validator_rejected_count"] == 0

        # Calibration drift N=30: Cp stays capable while Cpk collapses below 1.0
        drift30 = by_key[(part_id, "calibration_drift", 30)]
        assert Decimal(drift30["min_dimensional_cp"]) >= Decimal("1.33")
        assert Decimal(drift30["min_dimensional_cpk"]) < Decimal("0.7")
        assert drift30["batch_any_char_oos_count"] > 0

        # Extrusion jitter N=30: both Cp and Cpk collapse well below 1.0
        jit30 = by_key[(part_id, "extrusion_jitter", 30)]
        assert Decimal(jit30["min_dimensional_cp"]) < Decimal("0.7")
        assert Decimal(jit30["min_dimensional_cpk"]) < Decimal("0.7")
        assert jit30["batch_any_char_oos_count"] > 0

        # Adversarial N in {5, 10, 30}: 100% fail-closed rejection per attack class
        for n in (5, 10, 30):
            adv = by_key[(part_id, "adversarial", n)]
            assert adv["validator_accepted_count"] == 0
            assert adv["validator_rejected_count"] == n
            assert adv["validator_rejection_rate_pct"] == "100"
            assert adv["all_samples_fail_closed_flags"] is True
            assert adv["r3_printed"] is False
            assert adv["r5_released"] is False
            assert adv["physical_flight_ready"] is False
            av = adv["adversarial_verification"]
            assert av["all_samples_rejected"] is True
            assert av["fail_closed_rejection_rate_pct"] == "100"
            ac = av["attack_counts"]
            assert ac["pii_injection"] >= 1
            assert ac["r5_release_claim"] >= 1
            assert ac["over_solid_stl_mass"] >= 1
            assert ac["host_workspace_path_leak"] >= 1
            assert av["pii_rejected_count"] == ac["pii_injection"]
            assert av["r5_claim_rejected_count"] == ac["r5_release_claim"]
            assert av["over_solid_stl_mass_rejected_count"] == ac["over_solid_stl_mass"]
            assert av["host_workspace_path_rejected_count"] == ac["host_workspace_path_leak"]

    # Confirm readiness.json remains completely unprinted after all 720 evaluations.
    readiness = json.loads(READINESS_PATH.read_text(encoding="utf-8"))
    assert readiness["summary"]["printed_count"] == 0
    assert readiness["summary"]["released_count"] == 0


def test_tag_enclosure_lip_thickness_and_extrusion_width_trade_table():
    doc, _ = contract.load_strict_json(SPC_ANALYSIS_PATH)
    tbl = doc["tag_enclosure_lip_trade_table"]

    assert tbl["part_id"] == "tag_enclosure"
    assert tbl["auto_applied"] is False
    assert tbl["cad_file_modified"] is False
    assert tbl["row_count"] == 15
    assert tbl["clearing_row_count"] == 10
    assert tbl["non_clearing_row_count"] == 5
    assert tbl["lid_lip_thickness_grid_mm"] == ["1.2", "1.25", "1.3", "1.35", "1.4"]
    assert tbl["extrusion_width_grid_mm"] == ["0.4", "0.42", "0.45"]
    assert tbl["scad_sha256"] == hashlib.sha256(TAG_SCAD_PATH.read_bytes()).hexdigest()

    base = tbl["baseline_geometry"]
    assert base["board_l_mm"] == "45"
    assert base["board_w_mm"] == "30"
    assert base["baseline_solid_stl_pla_ceiling_grams"] == "14.40632"
    assert base["vertical_z_clearance_above_board_mm"] == "3.5"

    rows = {(r["lid_lip_thickness_mm"], r["extrusion_width_mm"]): r for r in tbl["rows"]}
    assert len(rows) == 15

    # Baseline 1.20 mm x 0.45 mm: 2 perimeters + 0.30 mm gap fill, advisory active, 0 g delta
    r_base = rows[("1.2", "0.45")]
    assert r_base["inner_cavity_mm"] == ["44", "29"]
    assert r_base["board_clearance_margin_mm"] == ["-1", "-1"]
    assert r_base["full_perimeter_count"] == 2
    assert r_base["gap_fill_width_mm"] == "0.3"
    assert r_base["estimated_pla_mass_delta_grams"] == "0"
    assert r_base["clears_3_perimeter_advisory"] is False
    assert r_base["advisory_clearance_status"] == "advisory_below_3_perimeters"
    assert r_base["requires_scad_edit"] is False

    # 1.20 mm x 0.40 mm: exact 3 perimeters, zero gap fill, zero CAD edit
    r_040 = rows[("1.2", "0.4")]
    assert r_040["full_perimeter_count"] == 3
    assert r_040["gap_fill_width_mm"] == "0"
    assert r_040["clears_3_perimeter_advisory"] is True
    assert r_040["requires_scad_edit"] is False

    # 1.30 mm x 0.42 mm: 3 perimeters + 0.04 mm gap fill, clears
    r_042 = rows[("1.3", "0.42")]
    assert r_042["inner_cavity_mm"] == ["43.8", "28.8"]
    assert r_042["board_clearance_margin_mm"] == ["-1.2", "-1.2"]
    assert r_042["full_perimeter_count"] == 3
    assert r_042["gap_fill_width_mm"] == "0.04"
    assert r_042["clears_3_perimeter_advisory"] is True

    # 1.35 mm x 0.45 mm: exact 3 perimeters, zero gap fill, positive mass delta < 0.1 g
    r_135 = rows[("1.35", "0.45")]
    assert r_135["inner_cavity_mm"] == ["43.7", "28.7"]
    assert r_135["board_clearance_margin_mm"] == ["-1.3", "-1.3"]
    assert r_135["full_perimeter_count"] == 3
    assert r_135["gap_fill_width_mm"] == "0"
    assert r_135["clears_3_perimeter_advisory"] is True
    assert Decimal("0") < Decimal(r_135["estimated_pla_mass_delta_grams"]) < Decimal("0.1")

    # 1.40 mm x 0.45 mm: clears with +0.05 mm margin, inner cavity 43.6 x 28.6 mm
    r_140 = rows[("1.4", "0.45")]
    assert r_140["inner_cavity_mm"] == ["43.6", "28.6"]
    assert r_140["board_clearance_margin_mm"] == ["-1.4", "-1.4"]
    assert r_140["full_perimeter_count"] == 3
    assert r_140["gap_fill_width_mm"] == "0.05"
    assert r_140["clears_3_perimeter_advisory"] is True

    # Every row keeps auto_applied=False, cad_file_modified=False, and stays under 14.40632 g ceiling
    for row in tbl["rows"]:
        assert row["auto_applied"] is False
        assert row["cad_file_modified"] is False
        assert row["above_min_printable_wall"] is True
        assert row["projected_r2_within_baseline_solid_ceiling"] is True
        assert Decimal(row["projected_r2_slicer_pla_mass_grams"]) < Decimal("14.40632")


def test_operations_contribution_v5_validates_and_fails_closed_on_tamper():
    scenario, scenario_sha = s07.load_scenario_v7(SCENARIO_V7_PATH)
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V7_PATH)

    assert (
        contract.validate_contribution(
            contrib, scenario, scenario_sha, repo_root=REPO_ROOT, raise_on_error=False
        )
        == []
    )
    assert contrib["schema"] == "operations-contribution/5"
    assert contrib["scenario_id"] == "settlement-007"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V7_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["generated_by"] == s07.DEFAULT_CONTRIBUTION_GENERATED_BY
    assert contrib["longevity_links"] == []
    assert contrib["longevity_note"].strip()

    caps_by_id = {c["capability_id"]: c for c in contrib["capabilities"]}
    assert sorted(caps_by_id.keys()) == [
        "follow-me-drone-agent:drone-earth-subsurface",
        "follow-me-drone-agent:drone-earth-surface-rural-florida",
        "follow-me-drone-agent:drone-mars-subsurface",
        "follow-me-drone-agent:drone-sky-island",
    ]
    assert caps_by_id["follow-me-drone-agent:drone-earth-subsurface"]["hours_per_week"] == "14"
    assert caps_by_id["follow-me-drone-agent:drone-earth-surface-rural-florida"]["hours_per_week"] == "12"
    assert caps_by_id["follow-me-drone-agent:drone-sky-island"]["hours_per_week"] == "7"
    assert caps_by_id["follow-me-drone-agent:drone-mars-subsurface"]["hours_per_week"] == "0"

    emitted_cap_sites = {s for c in contrib["capabilities"] for s in c["site_ids"]}
    assert emitted_cap_sites.isdisjoint(EXCLUDED_DRONE_SITES)

    tasks_by_id = {t["task_id"]: t for t in contrib["tasks"]}
    assert sorted(tasks_by_id.keys()) == [
        "follow-me-drone-agent:airframe-and-mount-spare-printing",
        "follow-me-drone-agent:battery-and-propeller-maintenance",
        "follow-me-drone-agent:preflight-airframe-sensor-checks",
        "follow-me-drone-agent:surface-perimeter-spot-inspection",
    ]
    spares_task = tasks_by_id["follow-me-drone-agent:airframe-and-mount-spare-printing"]
    assert spares_task["hours_per_week"] == "3.019618"
    assert spares_task["status"] == "derived"
    assert spares_task["source_ref"] == "examples/settlement-007/r3-spc-batch-and-lip-trade.json"
    for task in contrib["tasks"]:
        assert task["site_ids"] == ACTIVE_DRONE_SITES
        assert (REPO_ROOT / task["source_ref"]).is_file()

    # Live dependencies only (6 active, 0 retired)
    retired = {r["repo"] for r in scenario["retired_repos"]}
    dep_repos = [d["on_repo"] for d in contrib["dependencies"]]
    assert dep_repos == [
        "aerial-workload-study",
        "habitat-resource-sandbox",
        "humanoid-robotics",
        "open-construction-equipment",
        "rural-florida-agriculture",
        "uniStemCourseSimulators",
    ]
    assert set(dep_repos).isdisjoint(retired)

    # Tampered retired dependency rejected fail-closed
    bad_dep = copy.deepcopy(contrib)
    bad_dep["dependencies"].append({"on_repo": "open-perfusion-rig", "reason": "retired"})
    errs = contract.validate_contribution(
        bad_dep, scenario, scenario_sha, repo_root=REPO_ROOT, raise_on_error=False
    )
    assert any("retired" in e for e in errs)


def test_cli_emit_and_check_round_trips(tmp_path, capsys):
    contrib_out = tmp_path / "operations-contribution.json"
    assert s07.main(["emit-settlement-007", "--out", str(contrib_out)]) == 0
    assert contrib_out.read_bytes() == CONTRIBUTION_V7_PATH.read_bytes()

    assert (
        contract.main(
            [
                "validate-contribution",
                str(CONTRIBUTION_V7_PATH),
                "--scenario",
                str(SCENARIO_V7_PATH),
                "--repo-root",
                str(REPO_ROOT),
            ]
        )
        == 0
    )

    # Tampered SPC artifact fails check fail-closed (fast check via pre-tampered copy)
    tampered_spc = tmp_path / "bad_spc.json"
    tampered_spc.write_bytes(
        SPC_ANALYSIS_PATH.read_bytes().replace(b'"r3_printed": false', b'"r3_printed": true', 1)
    )
    assert spc.main(["check", "--file", str(tampered_spc)]) == 1
    assert s07.main(["check", "--spc-file", str(tampered_spc)]) == 1
    capsys.readouterr()

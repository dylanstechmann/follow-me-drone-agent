"""Tests for settlement-006 R3 benchtop tolerance analyzer, offline dry-run measurement
validator, solid-STL mass/DFM proofs, Florida Day-2 convective storm charging/scouting
coupling, operations-contribution/4, vendored pins, and non-authorizing boundaries."""

import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from follow_me import fabrication as fab
from follow_me import r3_tolerance_analyzer as r3
from follow_me import settlement_006 as s06
from follow_me import settlement_006_contract as contract

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V6_PATH = REPO_ROOT / "examples" / "settlement-006" / "scenario.json"
ANALYSIS_PATH = (
    REPO_ROOT / "examples" / "settlement-006" / "r3-tolerance-and-weather-analysis.json"
)
CONTRIBUTION_V6_PATH = (
    REPO_ROOT / "examples" / "settlement-006" / "operations-contribution.json"
)
CONTRACT_PATH = REPO_ROOT / "src" / "follow_me" / "settlement_006_contract.py"
MEASUREMENT_TEMPLATE_PATH = REPO_ROOT / "fabrication" / "measurement-template.json"
READINESS_PATH = REPO_ROOT / "fabrication" / "readiness.json"

PINNED_SCENARIO_V6_BYTES = 16069
PINNED_SCENARIO_V6_SHA256 = (
    "ede4fbba0218b1fc2a05c4cf329e0730f952c81094161a45395d13ed16e92ff8"
)
PINNED_CONTRACT_BYTES = 96957
PINNED_CONTRACT_SHA256 = (
    "334ecabac318a5b1de02e80c9c0de48862f680bea3ca8269428d02e5cadc6aca"
)
PINNED_ANALYSIS_BYTES = 41086
PINNED_ANALYSIS_SHA256 = (
    "6e6a7afe1dd702661967e112b941445c6385ce82d5ee168d0253dadacf2e1076"
)
PINNED_CONTRIBUTION_V6_BYTES = 11710
PINNED_CONTRIBUTION_V6_SHA256 = (
    "02e3ed4a9493ce56256d91d14f4cded2ccb19ee616502d092e7c7acf13614595"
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
EXPECTED_CAD_ORDER = [
    "flex_test_bars",
    "fit_gauge",
    "thrust_stand",
    "tag_enclosure",
]


def _make_valid_candidate(part_id: str = "fit_gauge") -> dict:
    base = {
        "disclaimer": "Synthetic offline dry-run measurement payload.",
        "hole_gauge_results": (
            {"M2": 0.2, "M2.5": 0.2, "M3": 0.3, "M4": 0.3}
            if part_id == "fit_gauge"
            else None
        ),
        "notes": "Synthetic dry-run calibration test.",
        "part_id": part_id,
        "printed": {
            "date": "2026-12-02",
            "infill_pct": 40 if part_id == "thrust_stand" else 20,
            "layer_mm": 0.2,
            "material": "PETG" if part_id == "thrust_stand" else "PLA",
            "measured_grams": {
                "flex_test_bars": 7.5,
                "fit_gauge": 4.7,
                "thrust_stand": 36.2,
                "tag_enclosure": 13.3,
            }[part_id],
            "measured_minutes": {
                "flex_test_bars": 40.0,
                "fit_gauge": 38.2,
                "thrust_stand": 176.1,
                "tag_enclosure": 79.9,
            }[part_id],
            "nozzle_mm": 0.4,
            "parameter_overrides": {},
            "printer": "Lab FDM Printer",
            "walls": 4 if part_id == "thrust_stand" else 3,
        },
        "recorded_by_role": "owner",
        "schema": fab.MEASUREMENT_SCHEMA,
        "test": {
            "completed": False,
            "date": None,
            "notes": "",
            "passed": None,
        },
    }
    return base


def test_vendored_scenario_v6_and_contract_pins_fail_closed(tmp_path):
    contract_raw = CONTRACT_PATH.read_bytes()
    assert b"\r" not in contract_raw
    assert len(contract_raw) == PINNED_CONTRACT_BYTES
    assert hashlib.sha256(contract_raw).hexdigest() == PINNED_CONTRACT_SHA256
    assert s06.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256
    assert r3.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256

    tampered_len = tmp_path / "contract_len.py"
    tampered_len.write_bytes(contract_raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s06.verify_vendored_contract_pin(tampered_len)

    tampered_sha = tmp_path / "contract_sha.py"
    tampered_sha.write_bytes(
        contract_raw.replace(b"settlement-006", b"settlement_006", 1)
    )
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s06.verify_vendored_contract_pin(tampered_sha)

    raw = SCENARIO_V6_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V6_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V6_SHA256

    scenario, sha = s06.load_scenario_v6(SCENARIO_V6_PATH)
    assert sha == PINNED_SCENARIO_V6_SHA256
    assert contract.validate_scenario(scenario, raise_on_error=False) == []
    assert scenario["schema"] == "settlement-operations-scenario/4"
    assert scenario["scenario_id"] == "settlement-006"
    assert scenario["primary_tie_break_mode"] == "prefer_non_humanoid_stationary_first"
    assert len(scenario["sites"]) == 9
    assert len(scenario["contributing_repos"]) == 14
    assert len(scenario["retired_repos"]) == 6

    tampered_scen_len = tmp_path / "scenario_len.json"
    tampered_scen_len.write_bytes(raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s06.load_scenario_v6(tampered_scen_len)

    tampered_scen_sha = tmp_path / "scenario_sha.json"
    tampered_scen_sha.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s06.load_scenario_v6(tampered_scen_sha)


def test_committed_artifacts_match_reemit_pins_and_have_no_workspace_paths():
    for path, expected_bytes, expected_sha, builder in (
        (
            ANALYSIS_PATH,
            PINNED_ANALYSIS_BYTES,
            PINNED_ANALYSIS_SHA256,
            r3.build_r3_tolerance_and_weather_analysis,
        ),
        (
            CONTRIBUTION_V6_PATH,
            PINNED_CONTRIBUTION_V6_BYTES,
            PINNED_CONTRIBUTION_V6_SHA256,
            s06.build_operations_contribution,
        ),
    ):
        committed_raw = path.read_bytes()
        assert b"\r" not in committed_raw
        assert len(committed_raw) == expected_bytes
        assert hashlib.sha256(committed_raw).hexdigest() == expected_sha
        emitted_raw = contract.canonical_json_bytes(builder())
        assert emitted_raw == committed_raw
        assert contract.canonical_json_bytes(builder()) == emitted_raw

    host_prefix = "/" + "workspace/"
    for path in (
        SCENARIO_V6_PATH,
        ANALYSIS_PATH,
        CONTRIBUTION_V6_PATH,
        REPO_ROOT / "docs" / "settlement-006.md",
        REPO_ROOT / "src" / "follow_me" / "r3_tolerance_analyzer.py",
        REPO_ROOT / "src" / "follow_me" / "settlement_006.py",
        REPO_ROOT / "tests" / "test_settlement_006.py",
    ):
        text = path.read_text(encoding="utf-8")
        assert host_prefix not in text, f"host path leaked into {path.name}"
        assert str(REPO_ROOT) not in text, f"repo root leaked into {path.name}"


def test_part_tolerance_envelopes_and_fit_gauge_hole_mapping():
    doc, _ = contract.load_strict_json(ANALYSIS_PATH)
    assert doc["schema"] == "follow-me-drone-r3-tolerance-and-weather-analysis/1"
    assert doc["scenario_id"] == "settlement-006"
    assert doc["scenario_sha256"] == PINNED_SCENARIO_V6_SHA256
    assert doc["r3_printed"] is False
    assert doc["r4_tested"] is False
    assert doc["r5_released"] is False
    assert doc["r5_manual_only"] is True
    assert doc["owner_measurement_pending"] is True
    assert doc["physical_flight_ready"] is False
    assert doc["habitability_assessed"] is False
    assert doc["sustainability"] == "not_assessed"
    assert doc["nothing_has_flown"] is True

    for src in doc["sources"]:
        assert (REPO_ROOT / src).exists(), f"missing source: {src}"

    envelopes = doc["part_tolerance_envelopes"]
    assert [e["part_id"] for e in envelopes] == EXPECTED_CAD_ORDER
    by_id = {e["part_id"]: e for e in envelopes}

    for part_id in EXPECTED_CAD_ORDER:
        env = by_id[part_id]
        assert env["card_status"] == "unprinted"
        assert env["r3_printed"] is False
        assert env["r5_released"] is False
        assert env["is_flight_part"] is False
        assert env["dimensional_tolerance_mm"]["fits_bed"] is True
        mass = env["mass_tolerance_grams"]
        assert Decimal(mass["nominal_pass_min_grams"]) < Decimal(mass["r2_slicer_estimated_grams"])
        assert Decimal(mass["nominal_pass_max_grams"]) <= Decimal(
            mass["hard_physical_ceiling_solid_stl_grams"]
        )

    # tag_enclosure +15% uncapped exceeds 100% solid PLA STL mass -> capped cleanly at solid STL.
    te_mass = by_id["tag_enclosure"]["mass_tolerance_grams"]
    assert te_mass["capped_by_solid_stl_mass"] is True
    assert te_mass["nominal_pass_max_grams"] == te_mass["hard_physical_ceiling_solid_stl_grams"]

    # Verify fit_gauge M2..M4 (+0.1..+0.5 mm) sweep mapped via fabrication.suggest_hole_sizes.
    fg_map = by_id["fit_gauge"]["fit_gauge_hole_clearance_map"]
    assert fg_map["mapped_function"] == "follow_me.fabrication.suggest_hole_sizes"
    assert fg_map["auto_applied"] is False
    assert fg_map["screws"] == ["M2", "M2.5", "M3", "M4"]
    assert fg_map["clearances_mm"] == ["0.1", "0.2", "0.3", "0.4", "0.5"]
    assert len(fg_map["uniform_clearance_sweeps"]) == 5

    sweep_01 = fg_map["uniform_clearance_sweeps"][0]
    sweep_05 = fg_map["uniform_clearance_sweeps"][4]
    s01 = {(s["part_id"], s["parameter"]): s["suggested_mm"] for s in sweep_01["suggestions"]}
    s05 = {(s["part_id"], s["parameter"]): s["suggested_mm"] for s in sweep_05["suggestions"]}
    assert s01 == {
        ("thrust_stand", "bolt_d"): "4.1",
        ("thrust_stand", "motor_screw_d"): "3.1",
        ("tag_enclosure", "fit"): "0.1",
        ("tag_enclosure", "screw_pilot"): "1.5",
    }
    assert s05 == {
        ("thrust_stand", "bolt_d"): "4.5",
        ("thrust_stand", "motor_screw_d"): "3.5",
        ("tag_enclosure", "fit"): "0.5",
        ("tag_enclosure", "screw_pilot"): "1.9",
    }


def test_solid_stl_proofs_and_tag_enclosure_lip_options():
    doc, _ = contract.load_strict_json(ANALYSIS_PATH)
    proofs = doc["solid_stl_proofs"]

    ts = proofs["thrust_stand"]
    assert ts["bom_catalog_print_budget_grams"] == "80"
    assert ts["volume_cm3"] == "44.388"
    assert ts["solid_stl_mass_pla_grams"] == "55.04112"
    assert ts["solid_stl_mass_petg_grams"] == "56.37276"
    assert ts["catalog_budget_exceeds_100pct_solid_pla"] is True
    assert ts["catalog_budget_exceeds_100pct_solid_petg"] is True
    assert Decimal(ts["bom_catalog_print_budget_grams"]) > Decimal(ts["solid_stl_mass_pla_grams"])
    assert Decimal(ts["bom_catalog_print_budget_grams"]) > Decimal(ts["solid_stl_mass_petg_grams"])
    assert ts["catalog_estimate_kept_until_r3_weighing"] is True

    te = proofs["tag_enclosure"]
    assert te["bom_catalog_print_budget_grams"] == "25"
    assert te["volume_cm3"] == "11.618"
    assert te["solid_stl_mass_pla_grams"] == "14.40632"
    assert te["solid_stl_mass_petg_grams"] == "14.75486"
    assert te["catalog_budget_exceeds_100pct_solid_pla"] is True
    assert te["catalog_budget_exceeds_100pct_solid_petg"] is True
    assert Decimal(te["bom_catalog_print_budget_grams"]) > Decimal(te["solid_stl_mass_pla_grams"])

    lip = te["lid_lip_clearance_options"]
    assert lip["current_lip_radial_width_mm"] == "1.2"
    assert lip["recommended_3_perimeter_width_mm"] == "1.35"
    assert lip["deficit_below_recommended_mm"] == "0.15"
    assert lip["advisory_active"] is True
    assert lip["above_min_printable_wall"] is True
    assert lip["auto_applied"] is False
    assert lip["cad_file_modified"] is False
    opts = {o["option_id"]: o for o in lip["options"]}
    assert opts["keep_1p2mm_2_perimeters_plus_gap_fill"]["clears_3_perimeter_advisory"] is False
    assert opts["widen_lip_to_1p35mm_exact_3_perimeters"]["clears_3_perimeter_advisory"] is True
    assert opts["widen_lip_to_1p40mm_nominal_margin"]["clears_3_perimeter_advisory"] is True
    assert opts["slice_0p40mm_extrusion_width_on_real_printer"]["clears_3_perimeter_advisory"] is True
    assert all(o["auto_applied"] is False for o in lip["options"])

    # If local rendered STLs exist under _site/parts, verify readiness volume matches live STL mesh.
    stl_dir = REPO_ROOT / "_site" / "parts"
    profile = fab.load_printer_profile()
    for part_id in ("thrust_stand", "tag_enclosure"):
        stl_path = stl_dir / f"{part_id}.stl"
        if stl_path.is_file():
            stats = fab.analyze_stl(stl_path.read_bytes(), profile)
            assert str(stats["volume_cm3"]) == proofs[part_id]["volume_cm3"]
            assert stats["stl_sha256"] == proofs[part_id]["stl_sha256"]


def test_florida_day2_convective_outage_charging_and_wo_drn_001():
    doc, _ = contract.load_strict_json(ANALYSIS_PATH)
    fl = doc["florida_weather_and_storm_coupling"]
    assert fl["site_id"] == "earth-surface-rural-florida"
    assert fl["physical_flight_ready"] is False
    assert fl["battery_charging_physics"]["modeled_recharge_kwh_per_operating_day"] == "0.250729"
    assert fl["battery_charging_physics"]["modeled_recharge_kwh_per_week"] == "1.504376"

    day2 = fl["day2_extended_convective_outage"]
    assert day2["outage_start_hhmm"] == "12:00"
    assert day2["outage_end_hhmm"] == "19:00"
    assert day2["outage_duration_minutes"] == 420
    assert day2["unmitigated_nominal_charge_collision"]["overlap_minutes"] == 30

    pre = day2["mitigated_prestorm_charge_window"]
    assert pre["start_hhmm"] == "11:30"
    assert pre["end_hhmm"] == "12:00"
    assert pre["duration_minutes"] == 30
    assert pre["available_energy_kwh"] == "0.5"
    assert pre["required_daily_recharge_kwh"] == "0.250729"
    assert pre["margin_kwh"] == "0.249271"
    assert Decimal(pre["available_energy_kwh"]) >= Decimal(pre["required_daily_recharge_kwh"])
    assert (
        Decimal(pre["required_daily_recharge_kwh"]) + Decimal(pre["margin_kwh"])
        == Decimal(pre["available_energy_kwh"])
    )
    assert pre["overlap_with_day2_outage_minutes"] == 0
    assert pre["collision_free_with_outage"] is True
    assert pre["covers_full_daily_lipo_demand"] is True
    assert pre["within_dock_power_ceiling"] is True

    scout = fl["post_storm_scouting_coupling"]
    assert scout["day2_afternoon_flights_grounded"] is True
    assert scout["day2_morning_scouting_overlap_minutes"] == 0
    assert scout["deferred_recovery_overlap_with_day3_outage_minutes"] == 0
    assert scout["prestorm_charge_covers_full_recovery_scout"] is True

    wo = doc["wo_drn_001_recurring_spares_summary"]
    assert wo["oce_work_order_id"] == "WO-DRN-001"
    assert wo["oce_slot_budget_hours_per_week"] == "3.5"
    assert wo["combined_weekly_bay_hours_per_site"] == "3.019618"
    assert wo["headroom_within_wo_drn_001_hours_per_week"] == "0.480382"
    assert wo["fits_within_wo_drn_001"] is True


def test_offline_evaluate_candidate_measurement_rejects_pii_r5_and_over_solid():
    # Valid R3 candidate
    valid_r3 = _make_valid_candidate("fit_gauge")
    res_r3 = r3.evaluate_candidate_measurement(valid_r3)
    assert res_r3["valid"] is True
    assert res_r3["verdict"] == "pass_r3_candidate"
    assert res_r3["candidate_prospective_level"] == "R3"
    assert res_r3["dry_run_only"] is True
    assert res_r3["mutates_repository_state"] is False
    assert res_r3["r3_printed"] is False
    assert res_r3["r5_released"] is False
    assert res_r3["physical_flight_ready"] is False
    assert res_r3["hole_suggestions_preview"]["auto_applied"] is False
    assert len(res_r3["hole_suggestions_preview"]["suggestions"]) == 4

    # Valid R4 candidate with passing dimensions
    valid_r4 = _make_valid_candidate("thrust_stand")
    valid_r4["test"] = {
        "completed": True,
        "date": "2026-12-02",
        "notes": "Bolts fit cleanly; clamped dry spin pass.",
        "passed": True,
    }
    valid_r4["measured_dimensions_mm"] = [103.1, 79.9, 20.1]
    res_r4 = r3.evaluate_candidate_measurement(valid_r4)
    assert res_r4["valid"] is True
    assert res_r4["verdict"] == "pass_r4_candidate"
    assert res_r4["candidate_prospective_level"] == "R4"
    assert res_r4["tolerance_checks"]["dimensions"]["status"] == "pass"
    assert res_r4["r3_printed"] is False
    assert res_r4["r5_released"] is False

    # Blank measurement template rejected
    blank = json.loads(MEASUREMENT_TEMPLATE_PATH.read_text(encoding="utf-8"))
    blank["part_id"] = "flex_test_bars"
    assert r3.evaluate_candidate_measurement(blank)["valid"] is False

    # PII rejections: email, phone, SSN, street address, personal name in recorded_by_role, host path
    pii_cases = [
        ("email", {"notes": "Reach me at pilot@example.org"}),
        ("phone", {"notes": "Call 555-867-5309"}),
        ("ssn", {"notes": "ID 123-45-6789"}),
        ("address", {"notes": "Printed at 742 Evergreen Terrace Street"}),
        ("personal-name-role", {"recorded_by_role": "Jane Doe"}),
        ("host-path", {"notes": "Saved under /" + "workspace/secret.json"}),
    ]
    for label, patch in pii_cases:
        bad = copy.deepcopy(valid_r3)
        bad.update(patch)
        res = r3.evaluate_candidate_measurement(bad)
        assert res["valid"] is False, f"expected PII/path rejection for {label}"
        assert res["r3_printed"] is False
        assert res["r5_released"] is False

    # R5 & flight-readiness release rejections
    r5_cases = [
        ("level-R5", {"level": "R5"}),
        ("released-true", {"released": True}),
        ("r5-released-true", {"r5_released": True}),
        ("physical-flight-ready", {"physical_flight_ready": True}),
        ("r5-text-claim", {"notes": "Approve and promote to R5 now"}),
    ]
    for label, patch in r5_cases:
        bad = copy.deepcopy(valid_r3)
        bad.update(patch)
        res = r3.evaluate_candidate_measurement(bad)
        assert res["valid"] is False, f"expected R5/flight rejection for {label}"
        assert res["r5_claim_rejected"] is True
        assert res["r5_released"] is False
        assert res["physical_flight_ready"] is False

    # Over-solid-STL mass rejection (80 g PLA > 55.04112 g solid STL on thrust_stand)
    over_solid = _make_valid_candidate("thrust_stand")
    over_solid["printed"]["material"] = "PLA"
    over_solid["printed"]["measured_grams"] = 80.0
    res_solid = r3.evaluate_candidate_measurement(over_solid)
    assert res_solid["valid"] is False
    assert res_solid["tolerance_checks"]["mass"]["status"] == "fail_exceeds_solid_stl_mass"

    # Out-of-tolerance dimensions rejection
    bad_dim = _make_valid_candidate("tag_enclosure")
    bad_dim["measured_dimensions_mm"] = [52.0, 91.2, 15.7]
    res_dim = r3.evaluate_candidate_measurement(bad_dim)
    assert res_dim["valid"] is False
    assert res_dim["tolerance_checks"]["dimensions"]["status"] == "fail_out_of_tolerance"

    # Warning band (outside +/-15% nominal R2 band, inside physical solid ceiling)
    warn_case = _make_valid_candidate("thrust_stand")
    warn_case["printed"]["measured_grams"] = 45.0
    res_warn = r3.evaluate_candidate_measurement(warn_case)
    assert res_warn["valid"] is True
    assert res_warn["verdict"] == "pass_with_warnings"
    assert res_warn["tolerance_checks"]["mass"]["status"] == "warn_outside_nominal_band"

    # Confirm fabrication/readiness.json still reports 0 printed / 0 released after all dry-runs
    readiness = json.loads(READINESS_PATH.read_text(encoding="utf-8"))
    assert readiness["summary"]["printed_count"] == 0
    assert readiness["summary"]["released_count"] == 0


def test_operations_contribution_v4_validates_and_fails_closed_on_tamper():
    scenario, scenario_sha = s06.load_scenario_v6(SCENARIO_V6_PATH)
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V6_PATH)

    assert (
        contract.validate_contribution(
            contrib, scenario, scenario_sha, repo_root=REPO_ROOT, raise_on_error=False
        )
        == []
    )
    assert contrib["schema"] == "operations-contribution/4"
    assert contrib["scenario_id"] == "settlement-006"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V6_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["generated_by"] == s06.DEFAULT_CONTRIBUTION_GENERATED_BY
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
    assert spares_task["source_ref"] == "examples/settlement-006/r3-tolerance-and-weather-analysis.json"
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


def test_cli_emit_check_and_dry_run_commands(tmp_path, capsys):
    analysis_out = tmp_path / "r3-analysis.json"
    contrib_out = tmp_path / "operations-contribution.json"
    assert r3.main(["emit", "--out", str(analysis_out)]) == 0
    assert analysis_out.read_bytes() == ANALYSIS_PATH.read_bytes()
    assert r3.main(["check", "--file", str(analysis_out)]) == 0

    assert s06.main(["emit-settlement-006", "--out", str(contrib_out)]) == 0
    assert contrib_out.read_bytes() == CONTRIBUTION_V6_PATH.read_bytes()
    assert s06.main(["check"]) == 0

    assert (
        contract.main(
            [
                "validate-contribution",
                str(CONTRIBUTION_V6_PATH),
                "--scenario",
                str(SCENARIO_V6_PATH),
                "--repo-root",
                str(REPO_ROOT),
            ]
        )
        == 0
    )

    cand_ok = tmp_path / "cand_ok.json"
    cand_ok.write_text(json.dumps(_make_valid_candidate("fit_gauge")), encoding="utf-8")
    assert r3.main(["dry-run", str(cand_ok)]) == 0

    cand_r5 = tmp_path / "cand_r5.json"
    bad_r5 = _make_valid_candidate("fit_gauge")
    bad_r5["level"] = "R5"
    cand_r5.write_text(json.dumps(bad_r5), encoding="utf-8")
    assert r3.main(["dry-run", str(cand_r5)]) == 2

    # Tampered analysis fails check
    tampered = tmp_path / "bad_analysis.json"
    tampered.write_bytes(ANALYSIS_PATH.read_bytes().replace(b'"r3_printed": false', b'"r3_printed": true', 1))
    assert r3.main(["check", "--file", str(tampered)]) == 1
    assert s06.main(["check", "--analysis-file", str(tampered)]) == 1
    capsys.readouterr()

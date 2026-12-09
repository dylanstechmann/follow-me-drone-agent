"""Tests for settlement-005 spares/solar coupling v2, blank R3 calibration worksheets,
operations-contribution/3, vendored pins, and non-authorizing boundaries."""

import copy
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from follow_me import fabrication as fab
from follow_me import parts as parts_mod
from follow_me import settlement_005 as s05
from follow_me import settlement_005_contract as contract

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V5_PATH = REPO_ROOT / "examples" / "settlement-005" / "scenario.json"
SPARES_COUPLING_V2_PATH = (
    REPO_ROOT / "examples" / "settlement-005" / "spares-fab-coupling-v2.json"
)
R3_WORKSHEETS_PATH = (
    REPO_ROOT / "examples" / "settlement-005" / "r3-calibration-worksheets.json"
)
CONTRIBUTION_V5_PATH = (
    REPO_ROOT / "examples" / "settlement-005" / "operations-contribution.json"
)
CONTRACT_PATH = REPO_ROOT / "src" / "follow_me" / "settlement_005_contract.py"
MEASUREMENT_TEMPLATE_PATH = REPO_ROOT / "fabrication" / "measurement-template.json"

PINNED_SCENARIO_V5_BYTES = 15581
PINNED_SCENARIO_V5_SHA256 = (
    "0be359efe13d7fd471f9e825d8a384507638dda0080895e984ff94ad61611217"
)
PINNED_CONTRACT_BYTES = 66976
PINNED_CONTRACT_SHA256 = (
    "e7835fac2ac0c7d4af753f0c92c229546ca0ee2c5e6a015a1b4ac8db3dfd5607"
)
PINNED_SPARES_COUPLING_V2_BYTES = 39723
PINNED_SPARES_COUPLING_V2_SHA256 = (
    "86b1d10caa1b3d91f9a72b886e94db34b03c4b8bec3fc3ad296bf32bd3f6a18e"
)
PINNED_R3_WORKSHEETS_BYTES = 32918
PINNED_R3_WORKSHEETS_SHA256 = (
    "073cde6b74d3de555b985ed1c683baeef46121fe8b9b36093604a409359497b4"
)
PINNED_CONTRIBUTION_V5_BYTES = 10437
PINNED_CONTRIBUTION_V5_SHA256 = (
    "7028b13fdc5eb8720e99c700207837d011a25d05d3a5d9561f17c8d9d05c2555"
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


def test_vendored_scenario_v5_and_contract_pins_fail_closed(tmp_path):
    contract_raw = CONTRACT_PATH.read_bytes()
    assert b"\r" not in contract_raw
    assert len(contract_raw) == PINNED_CONTRACT_BYTES
    assert hashlib.sha256(contract_raw).hexdigest() == PINNED_CONTRACT_SHA256
    assert s05.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256

    tampered_contract_len = tmp_path / "contract_len.py"
    tampered_contract_len.write_bytes(contract_raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s05.verify_vendored_contract_pin(tampered_contract_len)

    tampered_contract_sha = tmp_path / "contract_sha.py"
    tampered_contract_sha.write_bytes(
        contract_raw.replace(b"settlement-005", b"settlement_005", 1)
    )
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s05.verify_vendored_contract_pin(tampered_contract_sha)

    raw = SCENARIO_V5_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V5_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V5_SHA256

    scenario, sha = s05.load_scenario_v5(SCENARIO_V5_PATH)
    assert sha == PINNED_SCENARIO_V5_SHA256
    assert contract.validate_scenario(scenario, raise_on_error=False) == []
    assert scenario["schema"] == "settlement-operations-scenario/3"
    assert scenario["scenario_id"] == "settlement-005"
    assert scenario["horizon"] == "week"
    assert len(scenario["sites"]) == 9
    assert len(scenario["contributing_repos"]) == 14
    assert len(scenario["retired_repos"]) == 6
    assert "follow-me-drone-agent" in scenario["contributing_repos"]
    ship = next(s for s in scenario["sites"] if s["site_id"] == "deep-space-ship")
    assert ship["tier"] == "comparative_transit_ledger"

    tampered_len = tmp_path / "scenario_len.json"
    tampered_len.write_bytes(raw + b"\n")
    with pytest.raises(contract.ContractError, match="byte-length mismatch"):
        s05.load_scenario_v5(tampered_len)

    tampered_same_len = tmp_path / "scenario_sha.json"
    tampered_same_len.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(contract.ContractError, match="SHA-256 mismatch"):
        s05.load_scenario_v5(tampered_same_len)


def test_committed_artifacts_match_reemit_and_pins():
    for path, expected_bytes, expected_sha, builder in (
        (
            SPARES_COUPLING_V2_PATH,
            PINNED_SPARES_COUPLING_V2_BYTES,
            PINNED_SPARES_COUPLING_V2_SHA256,
            s05.build_spares_fab_coupling_v2,
        ),
        (
            R3_WORKSHEETS_PATH,
            PINNED_R3_WORKSHEETS_BYTES,
            PINNED_R3_WORKSHEETS_SHA256,
            s05.build_r3_calibration_worksheets,
        ),
        (
            CONTRIBUTION_V5_PATH,
            PINNED_CONTRIBUTION_V5_BYTES,
            PINNED_CONTRIBUTION_V5_SHA256,
            s05.build_operations_contribution,
        ),
    ):
        committed_raw = path.read_bytes()
        assert b"\r" not in committed_raw
        assert len(committed_raw) == expected_bytes
        assert hashlib.sha256(committed_raw).hexdigest() == expected_sha
        emitted_raw = contract.canonical_json_bytes(builder())
        assert emitted_raw == committed_raw
        assert contract.canonical_json_bytes(builder()) == emitted_raw


def test_spares_fab_coupling_v2_reconciles_recurring_commissioning_and_florida_solar():
    spares, _ = contract.load_strict_json(SPARES_COUPLING_V2_PATH)

    assert spares["schema"] == "follow-me-drone-spares-fab-coupling/2"
    assert spares["scenario_id"] == "settlement-005"
    assert spares["scenario_sha256"] == PINNED_SCENARIO_V5_SHA256
    assert spares["repo"] == "follow-me-drone-agent"
    assert spares["zone_id"] == "drone-ops"
    assert spares["horizon"] == "week"
    assert spares["generated_by"] == s05.DEFAULT_SPARES_V2_GENERATED_BY

    # Honest R0 / unprinted / no-flight / non-habitable boundary flags
    assert spares["synthetic"] is True
    assert spares["nothing_has_flown"] is True
    assert spares["physical_flight_ready"] is False
    assert spares["habitability_assessed"] is False
    assert spares["all_cad_parts_unprinted"] is True
    assert spares["r3_printed"] is False
    assert spares["r4_tested"] is False
    assert spares["r5_released"] is False
    assert spares["owner_measurement_pending"] is True
    assert spares["hardware_readiness"] == "R0"
    assert spares["cad_max_automated_readiness"] == "R2"
    assert spares["measured_hardware_mass_or_time"] is False
    assert spares["physical_operation_authorized"] is False
    assert spares["resolves_human_gate"] is False
    assert spares["sustainability"] == "not_assessed"
    assert spares["r3_worksheets_ref"] == "examples/settlement-005/r3-calibration-worksheets.json"

    for src in spares["sources"]:
        assert (REPO_ROOT / src).exists(), f"missing spares source: {src}"

    # Explicit WO-DRN-001 reconciliation separating recurring vs one-time CAD commissioning kit
    rec = spares["wo_drn_001_reconciliation"]
    assert rec["oce_work_order_id"] == "WO-DRN-001"
    assert rec["oce_slot_category"] == "drone_airframe_and_mount_spares"
    assert rec["oce_weekly_slot_budget_hours"] == "3.5"
    assert rec["streams_are_mutually_exclusive_phases"] is True
    assert rec["double_counting_prevented"] is True

    recurring = rec["recurring_steady_state_schedule"]
    assert recurring["cad_weekly_print_only_hours_baseline"] == "0.519618"
    assert recurring["cad_weekly_setup_hours_baseline"] == "0.09375"
    assert recurring["cad_weekly_bay_hours_baseline"] == "0.613368"
    assert recurring["bom_weekly_print_only_hours_baseline"] == "2.25"
    assert recurring["bom_weekly_setup_hours_baseline"] == "0.15625"
    assert recurring["bom_weekly_bay_hours_baseline"] == "2.40625"
    assert recurring["combined_weekly_print_only_hours_baseline"] == "2.769618"
    assert recurring["combined_weekly_setup_hours_baseline"] == "0.25"
    assert recurring["envelope_hours_per_week_per_site"] == "3.019618"
    assert recurring["envelope_headroom_within_wo_drn_001_hours_per_week"] == "0.480382"
    assert (
        Decimal(recurring["envelope_hours_per_week_per_site"])
        + Decimal(recurring["envelope_headroom_within_wo_drn_001_hours_per_week"])
        == Decimal("3.5")
    )
    assert recurring["envelope_fits_within_wo_drn_001"] is True
    assert recurring["operations_contribution_hours_per_week"] == "3.019618"

    rec_by_site = {entry["site_id"]: entry for entry in recurring["per_site_breakdown"]}
    assert list(rec_by_site.keys()) == ACTIVE_DRONE_SITES
    assert rec_by_site["earth-subsurface"]["duty_scaled_hours_per_week"] == "3.019618"
    assert rec_by_site["earth-subsurface"]["duty_scaled_headroom_hours_per_week"] == "0.480382"
    assert (
        rec_by_site["earth-surface-rural-florida"]["duty_scaled_hours_per_week"]
        == "2.588244"
    )
    assert (
        rec_by_site["earth-surface-rural-florida"]["duty_scaled_headroom_hours_per_week"]
        == "0.911756"
    )
    assert rec_by_site["sky-island"]["duty_scaled_hours_per_week"] == "1.509809"
    assert rec_by_site["sky-island"]["duty_scaled_headroom_hours_per_week"] == "1.990191"
    for entry in rec_by_site.values():
        assert entry["fits_within_wo_drn_001_slot"] is True
        assert (
            Decimal(entry["duty_scaled_hours_per_week"])
            + Decimal(entry["duty_scaled_headroom_hours_per_week"])
            == Decimal("3.5")
        )

    assert recurring["three_site_comparative_sums"]["envelope_hours_per_week"] == "9.058854"
    assert (
        recurring["three_site_comparative_sums"]["duty_scaled_hours_per_week"]
        == "7.117671"
    )

    # Separate one-time 4-part CAD commissioning kit (5.569722 print + 4x0.25=1.0 setup = 6.569722 h/kit)
    kit = rec["one_time_cad_commissioning_kit"]
    assert kit["oce_job_id"] == "DRONE-PRINTABLE-SPARES-KIT"
    assert kit["included_part_ids"] == EXPECTED_CAD_ORDER
    assert kit["part_count"] == 4
    assert kit["all_parts_unprinted"] is True
    assert kit["r3_printed"] is False
    assert kit["owner_measurement_pending"] is True
    assert kit["print_only_seconds_per_kit"] == 20051
    assert kit["print_only_hours_per_kit"] == "5.569722"
    assert kit["setup_jobs_per_kit"] == 4
    assert kit["setup_hours_per_job"] == "0.25"
    assert kit["setup_hours_per_kit"] == "1"
    assert kit["setup_inclusive_bay_hours_per_kit"] == "6.569722"
    assert kit["oce_settlement_004_delta_hours_per_kit"] == "1"
    assert (
        Decimal(kit["print_only_hours_per_kit"]) + Decimal(kit["setup_hours_per_kit"])
        == Decimal(kit["setup_inclusive_bay_hours_per_kit"])
    )
    assert kit["r2_slicer_grams_per_kit"] == "61.64"
    assert kit["dedicated_wo_drn_001_weeks_print_only"] == "1.591349"
    assert kit["dedicated_wo_drn_001_weeks_setup_inclusive"] == "1.877063"
    assert kit["three_site_comparative_study_sums"]["print_only_hours"] == "16.709167"
    assert kit["three_site_comparative_study_sums"]["setup_hours"] == "3"
    assert (
        kit["three_site_comparative_study_sums"]["setup_inclusive_bay_hours"]
        == "19.709167"
    )

    # Florida midday solar dock load (1.504376 kWh/wk = 0.250729 kWh/op-day = 25.0729% of 6 kWh/wk)
    solar = spares["rural_florida_solar_charging_coupling"]
    assert solar["site_id"] == "earth-surface-rural-florida"
    assert solar["charger_id"] == "yard-charger-3-drone-dock"
    assert solar["pad_zone"] == "dry-yard-drone-pad"
    assert solar["window_start_hhmm"] == "11:30"
    assert solar["window_end_hhmm"] == "12:30"
    assert solar["power_kw"] == "1"
    assert solar["weekly_energy_kwh"] == "6"
    assert solar["operating_days_per_week"] == 6
    assert solar["modeled_recharge_kwh_per_week"] == "1.504376"
    assert solar["modeled_recharge_kwh_per_operating_day"] == "0.250729"
    assert solar["modeled_average_charge_power_kw"] == "0.250729"
    assert solar["solar_block_utilization_fraction"] == "0.250729"
    assert solar["solar_block_utilization_percent"] == "25.0729"
    assert solar["solar_block_headroom_kwh_per_week"] == "4.495624"
    assert (
        Decimal(solar["modeled_recharge_kwh_per_week"])
        + Decimal(solar["solar_block_headroom_kwh_per_week"])
        == Decimal(solar["weekly_energy_kwh"])
    )
    assert solar["fits_within_midday_solar_block"] is True

    # Excluded & exploratory sites (6) including deep-space-ship explicitly excluded
    excluded = {s["site_id"]: s for s in spares["excluded_and_exploratory_sites"]}
    assert set(excluded.keys()) == EXCLUDED_DRONE_SITES | {"mars-subsurface"}
    ship = excluded["deep-space-ship"]
    assert ship["site_tier"] == "comparative_transit_ledger"
    assert ship["handling"] == "excluded_out_of_scope"
    assert ship["drone_capability_emitted"] is False
    assert ship["drone_flight_hours_per_week"] == "0"
    assert ship["spare_print_hours_per_week"] == "0"
    assert ship["one_time_cad_commissioning_kit_bay_hours"] == "0"


def test_r3_calibration_worksheets_blank_non_authorizing_and_surfaces_discrepancies():
    ws_doc, _ = contract.load_strict_json(R3_WORKSHEETS_PATH)
    ref_template = json.loads(MEASUREMENT_TEMPLATE_PATH.read_text(encoding="utf-8"))
    parts_by_id = {p.id: p for p in parts_mod.load_parts()}

    assert ws_doc["schema"] == "follow-me-drone-r3-calibration-worksheets/1"
    assert ws_doc["measurement_template_schema"] == "follow-me-drone-agent/print-measurement/1"
    assert ws_doc["measurement_template_ref"] == "fabrication/measurement-template.json"
    assert ws_doc["scenario_id"] == "settlement-005"
    assert ws_doc["scenario_sha256"] == PINNED_SCENARIO_V5_SHA256
    assert ws_doc["generated_by"] == s05.DEFAULT_R3_WORKSHEETS_GENERATED_BY

    # Strict R0/unprinted/non-authorizing flags
    assert ws_doc["synthetic"] is True
    assert ws_doc["all_cad_parts_unprinted"] is True
    assert ws_doc["r3_printed"] is False
    assert ws_doc["r4_tested"] is False
    assert ws_doc["r5_released"] is False
    assert ws_doc["r5_manual_only"] is True
    assert ws_doc["owner_measurement_pending"] is True
    assert ws_doc["physical_flight_ready"] is False
    assert ws_doc["physical_operation_authorized"] is False
    assert ws_doc["resolves_human_gate"] is False
    assert ws_doc["nothing_has_flown"] is True
    assert ws_doc["measured_hardware_mass_or_time"] is False
    assert ws_doc["sustainability"] == "not_assessed"

    for src in ws_doc["sources"]:
        assert (REPO_ROOT / src).exists(), f"missing worksheet source: {src}"

    # Verify all 4 CAD worksheets in canonical order
    worksheets = ws_doc["worksheets"]
    assert [w["part_id"] for w in worksheets] == EXPECTED_CAD_ORDER
    ws_by_id = {w["part_id"]: w for w in worksheets}

    for idx, part_id in enumerate(EXPECTED_CAD_ORDER, start=1):
        ws = ws_by_id[part_id]
        assert ws["sequence_order"] == idx
        assert ws["card_status"] == "unprinted"
        assert ws["current_readiness_level"] == "R2"
        assert ws["r3_printed"] is False
        assert ws["r4_tested"] is False
        assert ws["r5_released"] is False
        assert ws["owner_measurement_pending"] is True
        assert ws["physical_print_authorized"] is False
        assert ws["is_flight_part"] is False
        assert ws["target_measurement_path"] == f"fabrication/measurements/{part_id}.json"

        tmpl = ws["blank_measurement_template"]
        assert tmpl["schema"] == "follow-me-drone-agent/print-measurement/1"
        assert tmpl["part_id"] == part_id
        assert tmpl["recorded_by_role"] == "owner"
        assert set(tmpl.keys()) == set(ref_template.keys())
        assert set(tmpl["printed"].keys()) == set(ref_template["printed"].keys())
        assert set(tmpl["test"].keys()) == set(ref_template["test"].keys())
        assert set(tmpl["hole_gauge_results"].keys()) == set(
            ref_template["hole_gauge_results"].keys()
        )
        assert "level" not in tmpl and "released" not in tmpl
        assert tmpl["printed"]["date"] == "YYYY-MM-DD"
        assert tmpl["printed"]["printer"] == ""
        assert tmpl["printed"]["measured_grams"] is None
        assert tmpl["printed"]["measured_minutes"] is None
        assert tmpl["test"] == {"completed": False, "date": None, "notes": "", "passed": None}
        assert all(v is None for v in tmpl["hole_gauge_results"].values())

        # Blank template MUST be rejected by validate_measurement (non-authorizing!)
        with pytest.raises(fab.FabricationError):
            fab.validate_measurement(tmpl, parts_by_id, source=f"{part_id}.json")

        # Filling ONLY owner benchtop measurement fields produces a valid R3 record
        filled = copy.deepcopy(tmpl)
        filled["printed"]["date"] = "2026-12-02"
        filled["printed"]["printer"] = "Lab FDM Printer"
        filled["printed"]["measured_grams"] = ws["r2_slicer_reference"]["estimated_grams"]
        filled["printed"]["measured_minutes"] = ws["r2_slicer_reference"]["estimated_minutes"]
        validated = fab.validate_measurement(filled, parts_by_id, source=f"{part_id}.json")
        assert validated["part_id"] == part_id
        assert validated["test"]["completed"] is False

    # Verify the 2 catalog mass discrepancies are explicitly surfaced
    discrepancies = {d["part_id"]: d for d in ws_doc["catalog_mass_discrepancies"]}
    assert set(discrepancies.keys()) == {"thrust_stand", "tag_enclosure"}
    ts_disc = discrepancies["thrust_stand"]
    assert ts_disc["catalog_item"] == "thrust_stand_make"
    assert ts_disc["slicer_grams"] == 36.16
    assert ts_disc["slicer_material"] == "PETG"
    assert ts_disc["catalog_grams"] == 80.0
    assert ts_disc["catalog_material"] == "PLA"
    assert ts_disc["delta_grams"] == -43.84
    assert ts_disc["delta_pct"] == -54.8

    te_disc = discrepancies["tag_enclosure"]
    assert te_disc["catalog_item"] == "tag_enclosure_printed"
    assert te_disc["slicer_grams"] == 13.33
    assert te_disc["slicer_material"] == "PLA"
    assert te_disc["catalog_grams"] == 25.0
    assert te_disc["catalog_material"] == "PLA"
    assert te_disc["delta_grams"] == -11.67
    assert te_disc["delta_pct"] == -46.7

    # Verify tag_enclosure lid_lip_thickness 1.2 mm < 1.35 mm advisory is surfaced
    thin_adv = ws_doc["dfm_advisories"]["thin_wall_advisories"]
    assert len(thin_adv) == 1
    lip = thin_adv[0]
    assert lip["part_id"] == "tag_enclosure"
    assert lip["feature"] == "lid_lip_thickness"
    assert lip["thickness_mm"] == 1.2
    assert lip["recommended_perimeter_width_mm"] == 1.35
    assert lip["thickness_mm"] < lip["recommended_perimeter_width_mm"]
    assert lip["status"] == "advisory_below_card_perimeters"

    # Verify summary counts
    summary = ws_doc["summary"]
    assert summary == {
        "catalog_discrepancy_count": 2,
        "overhang_flagged_count": 2,
        "pending_owner_measurement_count": 4,
        "printed_count": 0,
        "released_count": 0,
        "tested_count": 0,
        "thin_wall_advisory_count": 1,
        "worksheet_count": 4,
    }


def test_operations_contribution_v3_validates_zero_retired_deps_and_excludes_deep_space_ship():
    scenario, scenario_sha = contract.load_scenario(SCENARIO_V5_PATH)
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V5_PATH)

    assert (
        contract.validate_contribution(
            contrib, scenario, scenario_sha, repo_root=REPO_ROOT, raise_on_error=False
        )
        == []
    )
    assert contrib["schema"] == "operations-contribution/3"
    assert contrib["scenario_id"] == "settlement-005"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V5_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["generated_by"] == s05.DEFAULT_CONTRIBUTION_GENERATED_BY

    # 0 retired dependencies; all dependencies strictly inside scenario.contributing_repos
    active_repos = set(scenario["contributing_repos"])
    retired_repos = {r["repo"] for r in scenario["retired_repos"]}
    dep_repos = {d["on_repo"] for d in contrib["dependencies"]}
    assert len(dep_repos) == 6
    assert dep_repos <= active_repos
    assert dep_repos.isdisjoint(retired_repos)

    # All source_refs exist under REPO_ROOT
    for record in [*contrib["capabilities"], *contrib["tasks"], *contrib["longevity_links"]]:
        assert (REPO_ROOT / record["source_ref"]).exists()

    # Empty longevity_links with explanatory longevity_note
    assert contrib["longevity_links"] == []
    assert "evidence_depth" in contrib["longevity_note"]
    assert "owner_review_status" in contrib["longevity_note"]

    # Capabilities exclude deep-space-ship and all other non-atmospheric sites
    cap_by_site = {c["site_ids"][0]: c for c in contrib["capabilities"]}
    assert len(contrib["capabilities"]) == 4
    assert set(cap_by_site.keys()) == {
        "earth-subsurface",
        "earth-surface-rural-florida",
        "sky-island",
        "mars-subsurface",
    }
    assert set(cap_by_site.keys()).isdisjoint(EXCLUDED_DRONE_SITES)
    assert cap_by_site["earth-subsurface"]["hours_per_week"] == "14"
    assert cap_by_site["earth-surface-rural-florida"]["hours_per_week"] == "12"
    assert cap_by_site["sky-island"]["hours_per_week"] == "7"
    assert cap_by_site["mars-subsurface"]["hours_per_week"] == "0"
    for cap in cap_by_site.values():
        assert cap["readiness"] == "R0"
        assert cap["performer_class"] == "drone"
        assert cap["max_safety_class"] == "S1_supervised_low_risk"

    # Tasks bind spares-fab-coupling-v2.json cleanly
    tasks_by_id = {t["task_id"]: t for t in contrib["tasks"]}
    assert set(tasks_by_id.keys()) == {
        "follow-me-drone-agent:airframe-and-mount-spare-printing",
        "follow-me-drone-agent:battery-and-propeller-maintenance",
        "follow-me-drone-agent:preflight-airframe-sensor-checks",
        "follow-me-drone-agent:surface-perimeter-spot-inspection",
    }
    for task in tasks_by_id.values():
        assert task["zone_id"] == "drone-ops"
        assert task["site_ids"] == ACTIVE_DRONE_SITES
        assert set(task["site_ids"]).isdisjoint(EXCLUDED_DRONE_SITES)
        assert task["longevity_hallmarks"] == []

    spares_task = tasks_by_id["follow-me-drone-agent:airframe-and-mount-spare-printing"]
    assert spares_task["source_ref"] == "examples/settlement-005/spares-fab-coupling-v2.json"
    assert spares_task["hours_per_week"] == "3.019618"
    assert spares_task["status"] == "derived"

    # Disclaimer honesty
    disc = contrib["disclaimer"].lower()
    for token in (
        "hobby and learning",
        "nothing has flown",
        "r3_printed=false",
        "bg-001..015",
        "not_assessed",
        "physical_flight_ready",
        "habitability_assessed",
        "deep-space-ship",
    ):
        assert token in disc


def test_no_host_workspace_paths_or_pii_in_settlement_005_files():
    targets = [
        REPO_ROOT / "src" / "follow_me" / "settlement_005.py",
        REPO_ROOT / "docs" / "settlement-005.md",
        SPARES_COUPLING_V2_PATH,
        R3_WORKSHEETS_PATH,
        CONTRIBUTION_V5_PATH,
    ]
    host_prefix = "/" + "workspace/"
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert host_prefix not in text, f"host path found in {path}"
        fab._scan_privacy(text, str(path.relative_to(REPO_ROOT)))


def test_cli_emit_check_and_symlink_safety(tmp_path, capsys):
    spares_out = tmp_path / "spares-fab-coupling-v2.json"
    assert s05.main(["emit-spares-coupling-v2", "--out", str(spares_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_SPARES_COUPLING_V2_SHA256 in captured.out
    assert spares_out.read_bytes() == SPARES_COUPLING_V2_PATH.read_bytes()

    ws_out = tmp_path / "r3-calibration-worksheets.json"
    assert s05.main(["emit-r3-worksheets", "--out", str(ws_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_R3_WORKSHEETS_SHA256 in captured.out
    assert ws_out.read_bytes() == R3_WORKSHEETS_PATH.read_bytes()

    contrib_out = tmp_path / "operations-contribution.json"
    assert s05.main(["emit-settlement-005", "--out", str(contrib_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_CONTRIBUTION_V5_SHA256 in captured.out
    assert contrib_out.read_bytes() == CONTRIBUTION_V5_PATH.read_bytes()

    # Default check passes
    assert s05.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "OK:" in out
    assert PINNED_SPARES_COUPLING_V2_SHA256 in out
    assert PINNED_R3_WORKSHEETS_SHA256 in out
    assert PINNED_CONTRIBUTION_V5_SHA256 in out

    # Tampered files fail check
    altered_spares = tmp_path / "altered-spares.json"
    altered_spares.write_bytes(spares_out.read_bytes() + b"\n")
    assert s05.main(["check", "--spares-file", str(altered_spares)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    altered_ws = tmp_path / "altered-ws.json"
    altered_ws.write_bytes(ws_out.read_bytes() + b"\n")
    assert s05.main(["check", "--worksheets-file", str(altered_ws)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    altered_contrib = tmp_path / "altered-contrib.json"
    altered_contrib.write_bytes(contrib_out.read_bytes() + b"\n")
    assert s05.main(["check", "--contribution-file", str(altered_contrib)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    # Symlink destinations are refused for all three emit commands
    real_target = tmp_path / "real.json"
    real_target.write_text("do not touch", encoding="utf-8")
    link_path = tmp_path / "link.json"
    link_path.symlink_to(real_target)
    for cmd in ("emit-spares-coupling-v2", "emit-r3-worksheets", "emit-settlement-005"):
        assert s05.main([cmd, "--out", str(link_path)]) == 1
        assert "symlink" in capsys.readouterr().err
    assert real_target.read_text(encoding="utf-8") == "do not touch"

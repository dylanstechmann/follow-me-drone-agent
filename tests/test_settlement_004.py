"""Tests for settlement-004 spares/solar coupling, operations contribution, pins, and boundaries."""

from decimal import Decimal
import hashlib
from pathlib import Path

import pytest

from follow_me import settlement_004 as s04
from follow_me import settlement_004_contract as contract

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V4_PATH = REPO_ROOT / "examples" / "settlement-004" / "scenario.json"
SPARES_COUPLING_PATH = (
    REPO_ROOT / "examples" / "settlement-004" / "spares-fab-coupling.json"
)
CONTRIBUTION_V4_PATH = (
    REPO_ROOT / "examples" / "settlement-004" / "operations-contribution.json"
)
CONTRACT_PATH = REPO_ROOT / "src" / "follow_me" / "settlement_004_contract.py"

PINNED_SCENARIO_V4_BYTES = 12094
PINNED_SCENARIO_V4_SHA256 = (
    "a6294aebab8d506ac3039c3cfb3256060952581cf8ce54d9908264246b12846b"
)
PINNED_CONTRACT_BYTES = 47100
PINNED_CONTRACT_SHA256 = (
    "79caca0e4e5c874382bf08ba822a8ce6b73cd934e2cd99ef1244705afa416a47"
)
PINNED_SPARES_COUPLING_BYTES = 25341
PINNED_SPARES_COUPLING_SHA256 = (
    "e97301c5714ea6894cabeb38ca97b281e6718517d7aa561b98d18cdcc81894a8"
)
PINNED_CONTRIBUTION_V4_BYTES = 9672
PINNED_CONTRIBUTION_V4_SHA256 = (
    "18ecdceb6123abafb6983dd011bffd5d9489493cf415aa69a64494c7804e9990"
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


def test_vendored_scenario_v4_and_contract_pins_fail_closed(tmp_path):
    contract_raw = CONTRACT_PATH.read_bytes()
    assert b"\r" not in contract_raw
    assert len(contract_raw) == PINNED_CONTRACT_BYTES
    assert hashlib.sha256(contract_raw).hexdigest() == PINNED_CONTRACT_SHA256
    assert s04.verify_vendored_contract_pin(CONTRACT_PATH) == PINNED_CONTRACT_SHA256

    tampered_contract_len = tmp_path / "contract_len.py"
    tampered_contract_len.write_bytes(contract_raw + b"\n")
    with pytest.raises(contract.OperationsError, match="byte-length mismatch"):
        s04.verify_vendored_contract_pin(tampered_contract_len)

    tampered_contract_sha = tmp_path / "contract_sha.py"
    tampered_contract_sha.write_bytes(contract_raw.replace(b"settlement-004", b"settlement_004", 1))
    with pytest.raises(contract.OperationsError, match="SHA-256 mismatch"):
        s04.verify_vendored_contract_pin(tampered_contract_sha)

    raw = SCENARIO_V4_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V4_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V4_SHA256

    scenario, sha = s04.load_scenario_v4(SCENARIO_V4_PATH)
    assert sha == PINNED_SCENARIO_V4_SHA256
    assert contract.validate_scenario(scenario) == []
    assert scenario["schema"] == "settlement-operations-scenario/2"
    assert scenario["scenario_id"] == "settlement-004"
    assert scenario["horizon"] == "week"
    assert len(scenario["sites"]) == 9
    assert len(scenario["contributing_repos"]) == 20
    assert "follow-me-drone-agent" in scenario["contributing_repos"]
    ship = next(s for s in scenario["sites"] if s["site_id"] == "deep-space-ship")
    assert ship["tier"] == "comparative_transit_ledger"

    tampered_len = tmp_path / "scenario_len.json"
    tampered_len.write_bytes(raw + b"\n")
    with pytest.raises(contract.OperationsError, match="byte-length mismatch"):
        s04.load_scenario_v4(tampered_len)

    tampered_same_len = tmp_path / "scenario_sha.json"
    tampered_same_len.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(contract.OperationsError, match="SHA-256 mismatch"):
        s04.load_scenario_v4(tampered_same_len)


def test_committed_spares_coupling_matches_reemit_and_pin():
    committed_raw = SPARES_COUPLING_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_SPARES_COUPLING_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_SPARES_COUPLING_SHA256

    built = s04.build_spares_fab_coupling()
    emitted_raw = contract.canonical_json_bytes(built)
    assert emitted_raw == committed_raw
    assert contract.canonical_json_bytes(s04.build_spares_fab_coupling()) == emitted_raw


def test_committed_operations_contribution_matches_reemit_and_pin():
    committed_raw = CONTRIBUTION_V4_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_CONTRIBUTION_V4_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_CONTRIBUTION_V4_SHA256

    built = s04.build_operations_contribution()
    emitted_raw = contract.canonical_json_bytes(built)
    assert emitted_raw == committed_raw
    assert (
        contract.canonical_json_bytes(s04.build_operations_contribution())
        == emitted_raw
    )


def test_spares_fab_coupling_parts_oce_slot_solar_charging_and_boundaries():
    spares, _ = contract.load_strict_json(SPARES_COUPLING_PATH)

    assert spares["schema"] == "follow-me-drone-spares-fab-coupling/1"
    assert spares["scenario_id"] == "settlement-004"
    assert spares["scenario_sha256"] == PINNED_SCENARIO_V4_SHA256
    assert spares["repo"] == "follow-me-drone-agent"
    assert spares["zone_id"] == "drone-ops"
    assert spares["horizon"] == "week"
    assert spares["generated_by"] == s04.DEFAULT_SPARES_GENERATED_BY

    # Honest R0 / unprinted / no-flight / non-habitable boundary flags
    assert spares["synthetic"] is True
    assert spares["nothing_has_flown"] is True
    assert spares["physical_flight_ready"] is False
    assert spares["habitability_assessed"] is False
    assert spares["all_cad_parts_unprinted"] is True
    assert spares["hardware_readiness"] == "R0"
    assert spares["cad_max_automated_readiness"] == "R2"
    assert spares["measured_hardware_mass_or_time"] is False
    assert spares["physical_operation_authorized"] is False
    assert spares["resolves_human_gate"] is False
    assert spares["sustainability"] == "not_assessed"
    assert "nothing has flown" in spares["disclaimer"].lower()
    assert "unprinted" in spares["disclaimer"].lower()
    assert "deep-space-ship" in spares["disclaimer"].lower()

    # Every local source path must exist under REPO_ROOT
    for src in spares["sources"]:
        assert (REPO_ROOT / src).exists(), f"missing spares source: {src}"

    # OCE fabrication_bay slot category target
    oce = spares["oce_fabrication_bay_target"]
    assert oce["provider_repo"] == "open-construction-equipment"
    assert oce["performer_class"] == "fabrication_bay"
    assert oce["required_skill"] == "additive_fabrication"
    assert oce["slot_category"] == "drone_airframe_and_mount_spares"
    assert oce["work_order_id"] == "WO-DRN-001"
    assert oce["nominal_oce_slot_hours_per_week"] == "3.5"

    # All 4 cad/parts.json parts linked and unprinted
    cad_by_id = {p["id"]: p for p in spares["cad_parts"]}
    assert set(cad_by_id.keys()) == {
        "fit_gauge",
        "flex_test_bars",
        "thrust_stand",
        "tag_enclosure",
    }
    for part in cad_by_id.values():
        assert part["status"] == "unprinted"
        assert part["readiness_level"] == "R2"
        assert part["r3_printed"] is False
        assert part["r4_tested"] is False
        assert part["r5_released"] is False
        assert part["measured"] is False
        assert part["oce_slot_category"] == "drone_airframe_and_mount_spares"
        assert (REPO_ROOT / part["file"]).exists()

    # All 3 BOM airframe/mount printed items linked and unprinted
    bom_by_id = {p["id"]: p for p in spares["bom_airframe_mount_parts"]}
    assert set(bom_by_id.keys()) == {
        "frame_printed_petg",
        "guard_printed_set",
        "cam_mount_printed",
    }
    for part in bom_by_id.values():
        assert part["status"] == "unprinted"
        assert part["cad_modeled"] is False
        assert part["readiness_level"] == "R0"
        assert part["measured"] is False
        assert part["oce_slot_category"] == "drone_airframe_and_mount_spares"

    # Deterministic weekly spare-print totals reconcile cleanly
    totals = spares["totals"]
    assert totals["cad_weekly_bay_hours_baseline"] == "0.613368"
    assert totals["bom_airframe_mount_weekly_bay_hours_baseline"] == "2.40625"
    assert totals["combined_weekly_bay_hours_baseline_per_site"] == "3.019618"
    assert totals["combined_weekly_bay_hours_3_sites_envelope"] == "9.058854"
    assert totals["combined_weekly_bay_hours_3_sites_duty_scaled"] == "7.117671"
    assert (
        Decimal(totals["cad_weekly_bay_hours_baseline"])
        + Decimal(totals["bom_airframe_mount_weekly_bay_hours_baseline"])
        == Decimal(totals["combined_weekly_bay_hours_baseline_per_site"])
    )

    # Active atmospheric sites (3)
    active = {s["site_id"]: s for s in spares["active_atmospheric_sites"]}
    assert list(active.keys()) == ACTIVE_DRONE_SITES
    assert active["earth-subsurface"]["duty_scaled_spare_print_hours_per_week"] == "3.019618"
    assert (
        active["earth-surface-rural-florida"]["duty_scaled_spare_print_hours_per_week"]
        == "2.588244"
    )
    assert active["sky-island"]["duty_scaled_spare_print_hours_per_week"] == "1.509809"
    for entry in active.values():
        assert entry["oce_slot_category"] == "drone_airframe_and_mount_spares"
        assert entry["within_oce_wo_drn_001_slot"] is True
        assert entry["baseline_envelope_spare_print_hours_per_week"] == "3.019618"

    # Excluded & exploratory sites (6) including deep-space-ship explicitly excluded
    excluded = {s["site_id"]: s for s in spares["excluded_and_exploratory_sites"]}
    assert set(excluded.keys()) == EXCLUDED_DRONE_SITES | {"mars-subsurface"}
    ship = excluded["deep-space-ship"]
    assert ship["site_tier"] == "comparative_transit_ledger"
    assert ship["handling"] == "excluded_out_of_scope"
    assert ship["drone_capability_emitted"] is False
    assert ship["drone_flight_hours_per_week"] == "0"
    assert ship["spare_print_hours_per_week"] == "0"
    assert "vacuum" in ship["reason"].lower()
    assert "pressurized" in ship["reason"].lower()

    # Rural Florida midday drone-pad solar charging coupling (11:30-12:30, 1 kW, 6 kWh/wk)
    solar = spares["rural_florida_solar_charging_coupling"]
    assert solar["site_id"] == "earth-surface-rural-florida"
    assert solar["counterpart_repo"] == "rural-florida-agriculture"
    assert solar["charger_id"] == "yard-charger-3-drone-dock"
    assert solar["pad_zone"] == "dry-yard-drone-pad"
    assert solar["window_start_hhmm"] == "11:30"
    assert solar["window_end_hhmm"] == "12:30"
    assert solar["power_kw"] == "1"
    assert solar["weekly_energy_kwh"] == "6"
    assert solar["operating_days_per_week"] == 6
    assert solar["modeled_recharge_kwh_per_week"] == "1.504376"
    assert solar["solar_block_headroom_kwh_per_week"] == "4.495624"
    assert (
        Decimal(solar["modeled_recharge_kwh_per_week"])
        + Decimal(solar["solar_block_headroom_kwh_per_week"])
        == Decimal(solar["weekly_energy_kwh"])
    )
    assert solar["fits_within_midday_solar_block"] is True
    assert solar["within_curtailed_solar_window"] is True
    assert solar["outside_storm_outage_window"] is True


def test_validate_contribution_with_repo_root_and_top_level_contract():
    scenario, scenario_sha = contract.load_scenario(SCENARIO_V4_PATH)
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V4_PATH)

    assert (
        contract.validate_contribution(
            contrib, scenario, scenario_sha, repo_root=REPO_ROOT
        )
        == []
    )
    assert contrib["schema"] == "operations-contribution/2"
    assert contrib["scenario_id"] == "settlement-004"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V4_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["generated_by"] == s04.DEFAULT_CONTRIBUTION_GENERATED_BY

    for record in [*contrib["capabilities"], *contrib["tasks"], *contrib["longevity_links"]]:
        ref_path = REPO_ROOT / record["source_ref"]
        assert ref_path.exists(), f"missing source_ref: {record['source_ref']}"

    assert contrib["longevity_links"] == []
    assert isinstance(contrib["longevity_note"], str) and contrib["longevity_note"].strip()
    assert "biological aging hallmarks" in contrib["longevity_note"]
    assert "evidence_depth" in contrib["longevity_note"]

    disclaimer_lower = contrib["disclaimer"].lower()
    assert "hobby and learning" in disclaimer_lower
    assert "synthetic" in disclaimer_lower
    assert "nothing has flown" in disclaimer_lower
    assert "unprinted" in disclaimer_lower
    assert "bg-001..015" in disclaimer_lower
    assert "not_assessed" in disclaimer_lower
    assert "physical_flight_ready" in disclaimer_lower
    assert "habitability_assessed" in disclaimer_lower
    assert "deep-space-ship" in disclaimer_lower


def test_drone_capabilities_match_settlement_003_and_exclude_deep_space_ship():
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V4_PATH)
    caps = contrib["capabilities"]
    assert len(caps) == 4

    cap_by_site: dict[str, dict] = {}
    for cap in caps:
        assert cap["capability_id"].startswith("follow-me-drone-agent:")
        assert cap["performer_class"] == "drone"
        assert cap["skills"] == [
            "aerial_spot_inspection",
            "aerial_survey",
            "crop_scouting",
        ]
        assert cap["max_safety_class"] == "S1_supervised_low_risk"
        assert cap["readiness"] == "R0"
        assert len(cap["site_ids"]) == 1
        site_id = cap["site_ids"][0]
        assert site_id not in cap_by_site
        cap_by_site[site_id] = cap

    assert cap_by_site["earth-subsurface"]["hours_per_week"] == "14"
    assert cap_by_site["earth-subsurface"]["status"] == "derived"
    assert cap_by_site["earth-surface-rural-florida"]["hours_per_week"] == "12"
    assert cap_by_site["earth-surface-rural-florida"]["status"] == "declared_assumption"
    assert cap_by_site["sky-island"]["hours_per_week"] == "7"
    assert cap_by_site["sky-island"]["status"] == "derived"
    assert cap_by_site["mars-subsurface"]["hours_per_week"] == "0"
    assert cap_by_site["mars-subsurface"]["status"] == "declared_assumption"

    emitted_sites = set(cap_by_site.keys())
    assert emitted_sites == {
        "earth-subsurface",
        "earth-surface-rural-florida",
        "sky-island",
        "mars-subsurface",
    }
    assert emitted_sites.isdisjoint(EXCLUDED_DRONE_SITES)


def test_tasks_include_derived_additive_fabrication_and_three_existing_tasks():
    contrib, _ = contract.load_strict_json(CONTRIBUTION_V4_PATH)
    spares, _ = contract.load_strict_json(SPARES_COUPLING_PATH)
    tasks_by_id = {task["task_id"]: task for task in contrib["tasks"]}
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
        assert "mars-subsurface" not in task["site_ids"]
        assert task["longevity_hallmarks"] == []

    spares_task = tasks_by_id["follow-me-drone-agent:airframe-and-mount-spare-printing"]
    binding = spares["operations_task_binding"]
    assert spares_task["required_skills"] == ["additive_fabrication"]
    assert spares_task["safety_class"] == "S1_supervised_low_risk"
    assert spares_task["status"] == "derived"
    assert spares_task["source_ref"] == "examples/settlement-004/spares-fab-coupling.json"
    assert spares_task["hours_per_week"] == binding["hours_per_week"] == "3.019618"

    maint = tasks_by_id["follow-me-drone-agent:battery-and-propeller-maintenance"]
    assert maint["required_skills"] == ["machine_maintenance"]
    assert maint["safety_class"] == "S2_human_in_loop"
    assert maint["hours_per_week"] == "3"

    preflight = tasks_by_id["follow-me-drone-agent:preflight-airframe-sensor-checks"]
    assert preflight["required_skills"] == ["instrument_operation"]
    assert preflight["safety_class"] == "S1_supervised_low_risk"
    assert preflight["hours_per_week"] == "3.5"

    spot = tasks_by_id["follow-me-drone-agent:surface-perimeter-spot-inspection"]
    assert spot["required_skills"] == ["aerial_spot_inspection"]
    assert spot["safety_class"] == "S1_supervised_low_risk"
    assert spot["hours_per_week"] == "3"


def test_cli_emit_check_and_symlink_safety(tmp_path, capsys):
    spares_out = tmp_path / "spares-fab-coupling.json"
    assert s04.main(["emit-spares-coupling", "--out", str(spares_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_SPARES_COUPLING_SHA256 in captured.out
    assert spares_out.read_bytes() == SPARES_COUPLING_PATH.read_bytes()

    contrib_out = tmp_path / "operations-contribution.json"
    assert s04.main(["emit-settlement-004", "--out", str(contrib_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_CONTRIBUTION_V4_SHA256 in captured.out
    assert contrib_out.read_bytes() == CONTRIBUTION_V4_PATH.read_bytes()

    # Default check passes
    assert s04.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "OK:" in out
    assert PINNED_SPARES_COUPLING_SHA256 in out
    assert PINNED_CONTRIBUTION_V4_SHA256 in out

    # Altered spares file fails check
    altered_spares = tmp_path / "altered-spares.json"
    altered_spares.write_bytes(spares_out.read_bytes() + b"\n")
    assert s04.main(["check", "--spares-file", str(altered_spares)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    # Altered contribution file fails check
    altered_contrib = tmp_path / "altered-contrib.json"
    altered_contrib.write_bytes(contrib_out.read_bytes() + b"\n")
    assert s04.main(["check", "--contribution-file", str(altered_contrib)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    # Symlink destinations are refused for both emit commands
    real_target = tmp_path / "real.json"
    real_target.write_text("do not touch", encoding="utf-8")
    link_path = tmp_path / "link.json"
    link_path.symlink_to(real_target)
    assert s04.main(["emit-spares-coupling", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert s04.main(["emit-settlement-004", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert real_target.read_text(encoding="utf-8") == "do not touch"

"""Tests for settlement-002 multi-site contribution and printable-parts fabrication handoff."""

import hashlib
import json
from pathlib import Path

import pytest

from follow_me import settlement, settlement_multisite as sm

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V2_PATH = ROOT / "examples" / "settlement-002" / "scenario.json"
PARTS_HANDOFF_PATH = ROOT / "examples" / "settlement-002" / "parts-fab-handoff.json"
CONTRIBUTION_V2_PATH = ROOT / "examples" / "settlement-002" / "contribution.json"

SCENARIO_V1_PATH = ROOT / "examples" / "settlement-001" / "scenario.json"
CONTRIBUTION_V1_PATH = ROOT / "examples" / "settlement-001" / "contribution.json"
SURVEY_DOC_PATH = ROOT / "docs" / "survey-replay.md"

PINNED_SCENARIO_V2_BYTES = 9129
PINNED_SCENARIO_V2_SHA256 = (
    "6ea84242c01b3dfdb44ce62723e6de99651c0ccab531f7f120cfd0ea1b35e9ea"
)
PINNED_PARTS_HANDOFF_BYTES = 8639
PINNED_PARTS_HANDOFF_SHA256 = (
    "c7ee26d6622294a4257d77ef2bd9dd529324052c928c5b3d06b1b12e144536ad"
)
PINNED_CONTRIBUTION_V2_BYTES = 36330
PINNED_CONTRIBUTION_V2_SHA256 = (
    "701d939feafaa274924011662c7e326d4c5cbb4087e60ecf91479fa973f87f65"
)

PINNED_SCENARIO_V1_SHA256 = (
    "7f0afd3e4553a3ba2560fba8256aba6ba68c4c8fb0c75b495e51cb2317f73e00"
)
PINNED_CONTRIBUTION_V1_SHA256 = (
    "f4084af57268009d4eb9cc74be972e99b291c9b9a6c780da657b5e4225f45f2b"
)
PINNED_SURVEY_DOC_SHA256 = (
    "baf10b5c9c3078f51e2c8ab5baed652235e93c3e617e35c85604a7ccb91d225f"
)

EXPECTED_SORTED_SITES = [
    "earth-subsurface",
    "earth-underwater",
    "mars-subsurface",
    "moon-subsurface",
    "orbital-station",
    "satellite-platform",
    "sky-island",
]

UNMODELED_FIVE = (
    "water_l_per_day",
    "floor_area_m2",
    "robot_hours_per_day",
    "oxygen_kg_per_day",
    "food_kcal_per_day",
)


def test_vendored_scenario_v2_pin_and_fail_closed(tmp_path):
    raw = SCENARIO_V2_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V2_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V2_SHA256

    scenario, sha = sm.load_scenario_v2(SCENARIO_V2_PATH)
    assert sha == PINNED_SCENARIO_V2_SHA256
    assert scenario["schema"] == "settlement-scenario/2"
    assert scenario["scenario_id"] == "settlement-002"
    assert scenario["horizon_days"] == 30
    assert scenario["synthetic"] is True
    assert len(scenario["sites"]) == 7
    assert len(scenario["resources"]) == 9

    tampered_len = tmp_path / "scenario.json"
    tampered_len.write_bytes(raw + b"\n")
    with pytest.raises(settlement.SettlementError, match="byte-length mismatch"):
        sm.load_scenario_v2(tampered_len)

    tampered_same_len = tmp_path / "scenario_same_len.json"
    tampered_same_len.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(settlement.SettlementError, match="SHA-256 mismatch"):
        sm.load_scenario_v2(tampered_same_len)


def test_parts_fab_handoff_committed_pin_and_unprinted_invariants():
    committed_raw = PARTS_HANDOFF_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_PARTS_HANDOFF_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_PARTS_HANDOFF_SHA256

    manifest = sm.build_parts_fab_handoff()
    emitted_raw = sm.canonical_json_bytes(manifest)
    assert emitted_raw == committed_raw
    assert sm.canonical_json_bytes(sm.build_parts_fab_handoff()) == emitted_raw

    assert manifest["schema"] == "follow-me-drone-agent/parts-fab-handoff/1"
    assert manifest["scenario_id"] == "settlement-002"
    assert manifest["scenario_sha256"] == PINNED_SCENARIO_V2_SHA256
    assert manifest["horizon_days"] == 30
    assert manifest["synthetic"] is True
    assert manifest["all_cad_parts_unprinted"] is True
    assert manifest["measured_hardware_mass_or_time"] is False
    assert manifest["controls_robot_or_flight"] is False
    assert manifest["resolves_human_gate"] is False
    assert manifest["physical_operation_authorized"] is False
    assert manifest["sustainability"] == "not_assessed"
    assert manifest["target_service"] == {
        "provider_repo": "open-construction-equipment",
        "provider_zone": "fabrication-yard",
        "service_id": "fabrication_bay_time",
        "status": "declared_assumption",
    }

    cad_by_id = {entry["id"]: entry for entry in manifest["cad_parts"]}
    assert list(cad_by_id.keys()) == [
        "flex_test_bars",
        "fit_gauge",
        "thrust_stand",
        "tag_enclosure",
    ]
    for part_id, entry in cad_by_id.items():
        assert entry["status"] == "unprinted", part_id
        assert entry["measured"] is False, part_id
        assert entry["nominal_mass_kg"] > 0
        assert entry["with_waste_mass_kg"] > entry["nominal_mass_kg"]
        assert entry["estimated_total_bay_hours"] > entry["estimated_print_hours"]

    assert cad_by_id["flex_test_bars"]["nominal_mass_kg"] == 0.012192
    assert cad_by_id["fit_gauge"]["nominal_mass_kg"] == 0.006477
    assert cad_by_id["thrust_stand"]["nominal_mass_kg"] == 0.08
    assert cad_by_id["thrust_stand"]["catalog_item"] == "thrust_stand_make"
    assert cad_by_id["tag_enclosure"]["nominal_mass_kg"] == 0.025
    assert cad_by_id["tag_enclosure"]["catalog_item"] == "tag_enclosure_printed"

    bom_ids = [entry["id"] for entry in manifest["bom_airframe_printed_parts"]]
    assert bom_ids == ["frame_printed_petg", "guard_printed_set", "cam_mount_printed"]
    assert all(e["status"] == "unprinted" and e["cad_modeled"] is False for e in manifest["bom_airframe_printed_parts"])

    totals = manifest["totals"]
    assert totals["cad_part_count"] == 4
    assert totals["cad_unprinted_count"] == 4
    assert totals["cad_printed_count"] == 0
    assert totals["bom_airframe_part_count"] == 3
    assert totals["total_job_count"] == 7
    assert totals["cad_nominal_mass_kg"] == 0.123669
    assert totals["cad_with_waste_mass_kg"] == 0.148403
    assert totals["bom_airframe_nominal_mass_kg"] == 0.21
    assert totals["bom_airframe_with_waste_mass_kg"] == 0.252
    assert totals["combined_nominal_mass_kg"] == 0.333669
    assert totals["combined_with_waste_mass_kg"] == 0.400403
    assert totals["amortized_consumables_kg_per_day_nominal"] == 0.011122
    assert totals["amortized_consumables_kg_per_day_with_waste"] == 0.013347
    assert totals["total_print_hours_30d"] == 22.2446
    assert totals["total_setup_hours_30d"] == 1.75
    assert totals["total_fabrication_bay_hours_30d"] == 23.9946
    assert totals["amortized_fabrication_bay_hours_per_day"] == 0.79982

    gates_text = " ".join(manifest["gates"])
    assert "BG-001..015" in gates_text
    assert "unprinted" in gates_text
    assert "not_assessed" in gates_text


def test_committed_contribution_v2_matches_deterministic_emitter_and_pins():
    committed_raw = CONTRIBUTION_V2_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_CONTRIBUTION_V2_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_CONTRIBUTION_V2_SHA256

    built = sm.build_multisite_contribution()
    emitted_raw = sm.canonical_json_bytes(built)
    assert emitted_raw == committed_raw
    assert sm.canonical_json_bytes(sm.build_multisite_contribution()) == emitted_raw


def test_contribution_v2_seven_site_invariants_services_dependencies_and_gates():
    scenario, scenario_sha = sm.load_scenario_v2(SCENARIO_V2_PATH)
    contrib, _ = sm.load_strict_json(CONTRIBUTION_V2_PATH)

    assert sm.validate_contribution_v2(contrib, scenario, scenario_sha) == []
    assert set(contrib.keys()) == sm.REQUIRED_CONTRIBUTION_V2_KEYS
    assert contrib["schema"] == "settlement-contribution/2"
    assert contrib["scenario_id"] == "settlement-002"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V2_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["synthetic"] is True
    assert contrib["generated_by"] == sm.DEFAULT_GENERATED_BY

    profiles = contrib["site_profiles"]
    assert [sp["site_id"] for sp in profiles] == EXPECTED_SORTED_SITES

    by_site = {sp["site_id"]: sp for sp in profiles}
    for sid, sp in by_site.items():
        assert set(sp.keys()) == sm.REQUIRED_SITE_PROFILE_KEYS
        assert len(sp["resources"]) == 9
        res_map = {r["resource"]: r for r in sp["resources"]}
        assert set(res_map.keys()) == set(scenario["resources"])
        # Non-imputation invariant: value is null iff status == not_assessed
        for r in sp["resources"]:
            if r["status"] == "not_assessed":
                assert r["value"] is None, f"{sid}.{r['resource']}"
            else:
                assert r["value"] is not None, f"{sid}.{r['resource']}"
        for unmodeled in UNMODELED_FIVE:
            assert res_map[unmodeled]["status"] == "not_assessed", f"{sid}.{unmodeled}"
            assert res_map[unmodeled]["value"] is None, f"{sid}.{unmodeled}"

    # earth-subsurface: applicable, 12 x 10 min = 120.0 min/day
    earth = by_site["earth-subsurface"]
    earth_r = {r["resource"]: r for r in earth["resources"]}
    assert earth["applicability"] == "applicable"
    assert earth_r["drone_flight_minutes_per_day"]["direction"] == "supply"
    assert earth_r["drone_flight_minutes_per_day"]["status"] == "declared_assumption"
    assert earth_r["drone_flight_minutes_per_day"]["value"] == 120.0
    assert "1.5 min/day" in earth_r["drone_flight_minutes_per_day"]["basis"]
    assert earth_r["electricity_kwh_per_day"]["value"] == 0.250729
    assert earth_r["electricity_kwh_per_day"]["status"] == "declared_assumption"
    assert earth_r["crew_hours_per_day"]["value"] == 3.2
    assert earth_r["consumables_kg_per_day"]["value"] == 0.013347
    assert earth_r["consumables_kg_per_day"]["status"] == "declared_assumption"

    # sky-island: applicable, wind-constrained 6 x 10 min = 60.0 min/day
    sky = by_site["sky-island"]
    sky_r = {r["resource"]: r for r in sky["resources"]}
    assert sky["applicability"] == "applicable"
    assert sky_r["drone_flight_minutes_per_day"]["value"] == 60.0
    assert sky_r["drone_flight_minutes_per_day"]["status"] == "declared_assumption"
    assert sky_r["electricity_kwh_per_day"]["value"] == 0.125365
    assert sky_r["crew_hours_per_day"]["value"] == 1.6
    assert sky_r["consumables_kg_per_day"]["value"] == 0.013347

    # mars-subsurface: limited_envelope, indoor corridor only (1.5 min/day derived)
    mars = by_site["mars-subsurface"]
    mars_r = {r["resource"]: r for r in mars["resources"]}
    assert mars["applicability"] == "limited_envelope"
    assert "thin CO2" in mars["applicability_note"]
    assert mars_r["drone_flight_minutes_per_day"]["value"] == 1.5
    assert mars_r["drone_flight_minutes_per_day"]["status"] == "derived"
    assert mars_r["electricity_kwh_per_day"]["value"] == 0.003134
    assert mars_r["crew_hours_per_day"]["value"] == 0.425
    assert mars_r["consumables_kg_per_day"]["value"] == 0.013347

    # orbital-station: limited_envelope, microgravity prop-wash / Astrobee boundary
    orb = by_site["orbital-station"]
    orb_r = {r["resource"]: r for r in orb["resources"]}
    assert orb["applicability"] == "limited_envelope"
    assert "Astrobee" in orb["applicability_note"]
    assert orb_r["drone_flight_minutes_per_day"]["value"] == 0.0
    assert orb_r["drone_flight_minutes_per_day"]["status"] == "declared_assumption"
    assert orb_r["electricity_kwh_per_day"]["value"] == 0.0
    assert orb_r["crew_hours_per_day"]["value"] == 0.0
    assert orb_r["consumables_kg_per_day"]["status"] == "not_assessed"
    assert orb_r["consumables_kg_per_day"]["value"] is None

    # not_applicable sites: vacuum or underwater -> 0.0 declared_assumption
    for na_site in ("moon-subsurface", "earth-underwater", "satellite-platform"):
        sp = by_site[na_site]
        rm = {r["resource"]: r for r in sp["resources"]}
        assert sp["applicability"] == "not_applicable", na_site
        for zero_res in (
            "drone_flight_minutes_per_day",
            "electricity_kwh_per_day",
            "crew_hours_per_day",
            "consumables_kg_per_day",
        ):
            assert rm[zero_res]["status"] == "declared_assumption", f"{na_site}.{zero_res}"
            assert rm[zero_res]["value"] == 0.0, f"{na_site}.{zero_res}"

    # Services check
    svc_by_id = {
        (s["service_id"], s["direction"], s["counterpart_zone"]): s
        for s in contrib["services"]
    }
    assert svc_by_id[("aerial_inspection", "provides", "farm")]["status"] == "derived"
    assert svc_by_id[("aerial_task_scheduling", "needs", "drone-ops")]["status"] == "derived"
    fab_svc = svc_by_id[("fabrication_bay_time", "needs", "fabrication-yard")]
    assert fab_svc["status"] == "declared_assumption"
    assert "parts-fab-handoff.json" in fab_svc["description"]
    assert svc_by_id[("equipment_maintenance", "needs", "fabrication-yard")]["status"] == "planned"
    assert svc_by_id[("power_and_water_utilities", "needs", "life-support")]["status"] == "declared_assumption"

    # Dependencies and gates check
    dep_repos = {d["on_repo"] for d in contrib["dependencies"]}
    assert {
        "aerial-workload-study",
        "habitat-resource-sandbox",
        "open-construction-equipment",
        "rural-florida-agriculture",
        "humanoid-robotics",
    } <= dep_repos

    gates_text = " ".join(contrib["gates"])
    assert "BG-001..015" in gates_text
    assert "not_assessed" in gates_text
    assert "unprinted" in gates_text
    assert "nothing has flown" in gates_text.lower()
    assert "deep-space-ship" in gates_text
    assert len(set(contrib["gates"])) == len(contrib["gates"])


def test_validate_contribution_v2_rejects_schema_and_non_imputation_violations():
    scenario, scenario_sha = sm.load_scenario_v2(SCENARIO_V2_PATH)
    base = sm.build_multisite_contribution()

    # Imputed numeric value on not_assessed resource
    bad_imputed = json.loads(json.dumps(base))
    for r in bad_imputed["site_profiles"][0]["resources"]:
        if r["resource"] == "water_l_per_day":
            r["value"] = 0.0
    assert any("must be null" in err for err in sm.validate_contribution_v2(bad_imputed, scenario, scenario_sha))

    # Missing site profile
    bad_missing_site = json.loads(json.dumps(base))
    bad_missing_site["site_profiles"] = [
        sp for sp in bad_missing_site["site_profiles"] if sp["site_id"] != "sky-island"
    ]
    assert any("sky-island" in err for err in sm.validate_contribution_v2(bad_missing_site, scenario, scenario_sha))

    # Unsorted site profiles
    bad_unsorted = json.loads(json.dumps(base))
    bad_unsorted["site_profiles"].reverse()
    assert any("sorted alphabetically" in err for err in sm.validate_contribution_v2(bad_unsorted, scenario, scenario_sha))

    # Invalid applicability
    bad_app = json.loads(json.dumps(base))
    bad_app["site_profiles"][0]["applicability"] = "maybe"
    assert any("applicability" in err for err in sm.validate_contribution_v2(bad_app, scenario, scenario_sha))

    # Extra top-level key
    bad_extra = json.loads(json.dumps(base))
    bad_extra["extra"] = 1
    assert any("unexpected top-level keys" in err for err in sm.validate_contribution_v2(bad_extra, scenario, scenario_sha))


def test_fleet_sortie_override_scaling_and_validation():
    scaled = sm.build_multisite_contribution(
        earth_sorties_per_day=18,
        sky_island_sorties_per_day=4,
    )
    by_site = {sp["site_id"]: {r["resource"]: r for r in sp["resources"]} for sp in scaled["site_profiles"]}
    assert by_site["earth-subsurface"]["drone_flight_minutes_per_day"]["value"] == 180.0
    assert by_site["earth-subsurface"]["electricity_kwh_per_day"]["value"] == 0.376094
    assert by_site["earth-subsurface"]["crew_hours_per_day"]["value"] == 4.8
    assert by_site["sky-island"]["drone_flight_minutes_per_day"]["value"] == 40.0
    assert "--earth-sorties-per-day 18" in scaled["generated_by"]
    assert "--sky-island-sorties-per-day 4" in scaled["generated_by"]

    with pytest.raises(settlement.SettlementError, match="positive integer"):
        sm.build_multisite_contribution(earth_sorties_per_day=0)
    with pytest.raises(settlement.SettlementError, match="positive integer"):
        sm.build_multisite_contribution(sky_island_sorties_per_day=True)  # type: ignore[arg-type]


def test_cli_emit_parts_handoff_check_and_symlink_safety(tmp_path, capsys):
    # parts-handoff CLI
    parts_out = tmp_path / "parts-fab-handoff.json"
    assert sm.main(["parts-handoff", "--out", str(parts_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_PARTS_HANDOFF_SHA256 in captured.out
    assert parts_out.read_bytes() == PARTS_HANDOFF_PATH.read_bytes()

    # emit CLI
    contrib_out = tmp_path / "contribution.json"
    assert sm.main(["emit", "--out", str(contrib_out)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_CONTRIBUTION_V2_SHA256 in captured.out
    assert contrib_out.read_bytes() == CONTRIBUTION_V2_PATH.read_bytes()

    # check default (verifies both committed artifacts)
    assert sm.main(["check"]) == 0
    out = capsys.readouterr().out
    assert PINNED_PARTS_HANDOFF_SHA256 in out
    assert PINNED_CONTRIBUTION_V2_SHA256 in out

    # check single contribution & single parts-handoff
    assert sm.main(["check", str(contrib_out)]) == 0
    assert "OK:" in capsys.readouterr().out
    assert sm.main(["check", "--kind", "parts-handoff", str(parts_out)]) == 0
    assert "OK:" in capsys.readouterr().out

    # check detects altered file
    altered = tmp_path / "altered.json"
    altered.write_bytes(contrib_out.read_bytes() + b"\n")
    assert sm.main(["check", str(altered)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    # Refuse symlink output destination for both emit and parts-handoff
    real_target = tmp_path / "real.json"
    real_target.write_text("do not touch", encoding="utf-8")
    link_path = tmp_path / "link.json"
    link_path.symlink_to(real_target)
    assert sm.main(["emit", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert sm.main(["parts-handoff", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert real_target.read_text(encoding="utf-8") == "do not touch"


def test_settlement_001_and_survey_replay_doc_remain_untouched():
    assert hashlib.sha256(SCENARIO_V1_PATH.read_bytes()).hexdigest() == PINNED_SCENARIO_V1_SHA256
    assert hashlib.sha256(CONTRIBUTION_V1_PATH.read_bytes()).hexdigest() == PINNED_CONTRIBUTION_V1_SHA256
    assert hashlib.sha256(SURVEY_DOC_PATH.read_bytes()).hexdigest() == PINNED_SURVEY_DOC_SHA256

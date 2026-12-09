"""Tests for sortie-to-settlement telemetry and the settlement-001 contribution."""

from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from follow_me import fleet_survey, settlement, survey_receipt


ROOT = Path(__file__).resolve().parents[1]
SCENARIO_PATH = ROOT / "examples" / "settlement-001" / "scenario.json"
CONTRIBUTION_PATH = ROOT / "examples" / "settlement-001" / "contribution.json"
SURVEY_DOC = ROOT / "docs" / "survey-replay.md"

PINNED_SCENARIO_BYTES = 6432
PINNED_SCENARIO_SHA256 = (
    "7f0afd3e4553a3ba2560fba8256aba6ba68c4c8fb0c75b495e51cb2317f73e00"
)
PINNED_CONTRIBUTION_BYTES = 8404
PINNED_CONTRIBUTION_SHA256 = (
    "f4084af57268009d4eb9cc74be972e99b291c9b9a6c780da657b5e4225f45f2b"
)
PINNED_SURVEY_DOC_SHA256 = (
    "baf10b5c9c3078f51e2c8ab5baed652235e93c3e617e35c85604a7ccb91d225f"
)
PINNED_DEFAULT_RECEIPT_SHA256 = (
    "6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272"
)
PINNED_DEFAULT_EVIDENCE_SHA256 = (
    "e75cb33acd935201ad55d92549a81b07e7c70f14111c198fe1cb1ad7e2efe973"
)

CUSTOM_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="unit-test-synthetic" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="26.37000" lon="-80.10000"><time>2026-12-01T12:00:00Z</time><extensions><accuracy>2.0</accuracy></extensions></trkpt>
    <trkpt lat="26.37000" lon="-80.09900"><time>2026-12-01T12:00:10Z</time><extensions><accuracy>2.0</accuracy></extensions></trkpt>
    <trkpt lat="26.37100" lon="-80.09900"><time>2026-12-01T12:00:20Z</time><extensions><accuracy>2.0</accuracy></extensions></trkpt>
    <trkpt lat="99.00000" lon="-80.09900"><time>2026-12-01T12:00:25Z</time></trkpt>
    <trkpt lat="26.37100" lon="-80.10000"><time>2026-12-01T12:00:30Z</time><extensions><accuracy>2.0</accuracy></extensions></trkpt>
  </trkseg></trk>
</gpx>
"""


def test_vendored_scenario_pin_bytes_and_fail_closed_on_tamper(tmp_path):
    raw = SCENARIO_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_SHA256

    scenario, sha = settlement.load_scenario(SCENARIO_PATH)
    assert sha == PINNED_SCENARIO_SHA256
    assert scenario["schema"] == "settlement-scenario/1"
    assert scenario["scenario_id"] == "settlement-001"
    assert scenario["synthetic"] is True

    tampered = tmp_path / "scenario.json"
    tampered.write_bytes(raw + b"\n")
    with pytest.raises(settlement.SettlementError, match="SHA-256 mismatch"):
        settlement.load_scenario(tampered)

    dup_keys = tmp_path / "dup.json"
    dup_keys.write_text('{"a": 1, "a": 2}\n', encoding="utf-8")
    with pytest.raises(settlement.SettlementError, match="duplicate JSON object key"):
        settlement.load_strict_json(dup_keys)

    nan_file = tmp_path / "nan.json"
    nan_file.write_text('{"x": NaN}\n', encoding="utf-8")
    with pytest.raises(settlement.SettlementError, match="non-finite JSON constant"):
        settlement.load_strict_json(nan_file)


def test_battery_charge_model_parsed_from_bom_catalog_and_validates_bounds(tmp_path):
    model = settlement.load_battery_model()
    assert model.item_id == "battery_4s1500"
    assert model.charger_item_id == "charger_4s_balance"
    assert model.cells_series == 4
    assert model.capacity_mah == 1500
    assert model.nominal_voltage_v == Decimal("14.8")
    assert model.nominal_energy_wh == Decimal("22.2")
    assert model.usable_energy_wh == Decimal("17.76")
    assert model.mean_flight_power_w == Decimal("106.56")

    pack_frac, flight_wh, charge_wh = model.estimate_for_duration_s(Decimal("600"))
    assert pack_frac == Decimal("1")
    assert flight_wh == Decimal("17.76")
    assert round(float(charge_wh), 6) == pytest.approx(20.894118, abs=1e-6)

    assert model.to_dict()["measured_hardware_power"] is False

    with pytest.raises(settlement.SettlementError, match="usable_discharge_fraction"):
        settlement.BatteryChargeModel("b", "4S 1500 mAh", "c", 4, 1500, usable_discharge_fraction=Decimal("1.5"))
    with pytest.raises(settlement.SettlementError, match="charger_efficiency"):
        settlement.BatteryChargeModel("b", "4S 1500 mAh", "c", 4, 1500, charger_efficiency=Decimal("0"))

    bad_catalog = tmp_path / "catalog.json"
    bad_catalog.write_text(
        json.dumps({"items": [{"id": "battery_4s1500", "name": "Mystery pack", "category": "power", "qty": 1, "low": 10, "high": 20, "status": "estimate", "path": "buy_retail"}, {"id": "charger_4s_balance", "name": "Charger", "category": "charging", "qty": 1, "low": 10, "high": 20, "status": "estimate", "path": "buy_retail"}]}),
        encoding="utf-8",
    )
    with pytest.raises(settlement.SettlementError, match="cannot parse cells/capacity"):
        settlement.load_battery_model(bad_catalog)


def test_sortie_telemetry_helper_summarizes_custom_gpx_and_strips_coordinates():
    model = settlement.load_battery_model()
    sortie = settlement.summarize_gpx_sortie(
        CUSTOM_GPX,
        sortie_id="custom-box-test",
        battery=model,
        sorties_per_day=2,
        source_ref="custom-test",
        domain_target="test-yard",
    )
    data = sortie.to_dict()
    serialized = json.dumps(data)

    # Privacy reduction: no raw coordinates or absolute timestamps survive
    assert "26.37" not in serialized
    assert "-80.10" not in serialized
    assert "2026-12-01" not in serialized

    assert data["sortie_id"] == "custom-box-test"
    assert data["source_kind"] == "gpx"
    assert data["waypoints"] == 4
    assert data["skipped_points"] == 1
    assert data["has_unlocated_skips"] is True
    assert data["duration_s"] == 30.0
    assert data["duration_min"] == 0.5
    assert data["max_inter_fix_gap_s"] == 10.0
    assert data["east_span_m"] > 90.0
    assert data["north_span_m"] > 100.0
    assert data["track_span_m"] > data["east_span_m"]
    assert data["track_length_m"] > 290.0
    assert data["mean_ground_speed_mps"] == pytest.approx(data["track_length_m"] / 30.0, abs=0.01)
    assert data["pack_fraction_per_sortie"] == pytest.approx(0.05, abs=1e-6)
    assert data["flight_energy_wh_per_sortie"] == pytest.approx(0.888, abs=1e-6)
    assert data["charge_energy_wh_per_sortie"] == pytest.approx(0.888 / 0.85, abs=1e-6)
    assert data["sorties_per_day"] == 2
    assert data["daily_flight_minutes"] == 1.0
    assert data["daily_charge_energy_kwh"] == pytest.approx((2 * 0.888 / 0.85) / 1000.0, abs=1e-6)


def test_sortie_telemetry_helper_summarizes_pinned_fixtures_and_replay_log():
    telemetry = settlement.default_settlement_telemetry()
    assert telemetry["schema"] == settlement.TELEMETRY_SCHEMA
    assert telemetry["synthetic"] is True
    assert telemetry["controls_robot_or_flight"] is False
    assert telemetry["resolves_human_gate"] is False
    assert telemetry["physical_operation_authorized"] is False

    by_id = {entry["sortie_id"]: entry for entry in telemetry["sorties"]}
    assert list(by_id) == [
        "bunker-corridor-survey",
        "bunker-corridor-gap-survey",
        "farm-screenhouse-yard-survey",
        "replay-example",
    ]

    farm = by_id["farm-screenhouse-yard-survey"]
    assert farm["waypoints"] == 9
    assert farm["skipped_points"] == 0
    assert farm["duration_s"] == 16.0
    assert farm["track_length_m"] == pytest.approx(160.121, abs=0.01)
    assert farm["track_span_m"] == pytest.approx(56.611, abs=0.01)
    assert farm["has_unlocated_skips"] is False

    gap = by_id["bunker-corridor-gap-survey"]
    assert gap["skipped_points"] == 3
    assert gap["has_unlocated_skips"] is True

    rep = by_id["replay-example"]
    assert rep["source_kind"] == "replay"
    assert rep["waypoints"] == 113
    assert rep["duration_s"] == 56.0
    assert rep["outage_count"] == 1
    assert rep["missing_estimate_ticks"] == 104

    totals = telemetry["totals"]
    assert totals["sortie_fixture_count"] == 4
    assert totals["daily_sortie_count"] == 4
    assert totals["gpx_sortie_count"] == 3
    assert totals["replay_sortie_count"] == 1
    assert totals["total_waypoints"] == 139
    assert totals["total_skipped_points"] == 3
    assert totals["sorties_with_unlocated_skips"] == 1
    assert totals["daily_duration_s"] == 90.0
    assert totals["daily_flight_minutes"] == 1.5
    assert totals["daily_pack_equivalents"] == 0.15
    assert totals["daily_flight_energy_wh"] == 2.664
    assert totals["daily_charge_energy_wh"] == pytest.approx(2.664 / 0.85, abs=1e-6)
    assert totals["daily_charge_energy_kwh"] == 0.003134
    assert totals["daily_crew_hours"] == 0.425

    # Match fleet_survey total duration across the three pinned GPX fixtures
    fleet_duration = fleet_survey.fleet_coverage()["fleet_totals"]["duration_s"]
    gpx_duration = sum(
        entry["duration_s"] for entry in telemetry["sorties"] if entry["source_kind"] == "gpx"
    )
    assert gpx_duration == fleet_duration == 34.0


def test_committed_contribution_matches_deterministic_emitter_and_pins():
    committed_raw = CONTRIBUTION_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_CONTRIBUTION_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_CONTRIBUTION_SHA256

    built = settlement.build_settlement_contribution()
    emitted_raw = settlement.canonical_json_bytes(built)
    assert emitted_raw == committed_raw
    assert settlement.canonical_json_bytes(settlement.build_settlement_contribution()) == emitted_raw


def test_contribution_schema_resources_services_dependencies_and_gates():
    scenario, scenario_sha = settlement.load_scenario(SCENARIO_PATH)
    contrib, _ = settlement.load_strict_json(CONTRIBUTION_PATH)

    assert settlement.validate_contribution(contrib, scenario, scenario_sha) == []
    assert set(contrib.keys()) == settlement.REQUIRED_CONTRIBUTION_KEYS
    assert contrib["schema"] == "settlement-contribution/1"
    assert contrib["scenario_id"] == "settlement-001"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["site"] == "earth-subsurface"
    assert contrib["synthetic"] is True
    assert contrib["generated_by"] == settlement.DEFAULT_GENERATED_BY

    # Resources cover all 9 canonical resources with no imputation
    res_map = {entry["resource"]: entry for entry in contrib["resources"]}
    assert set(res_map.keys()) == set(scenario["resources"])
    assert len(contrib["resources"]) == 9

    assert res_map["drone_flight_minutes_per_day"]["direction"] == "supply"
    assert res_map["drone_flight_minutes_per_day"]["status"] == "derived"
    assert res_map["drone_flight_minutes_per_day"]["value"] == 1.5

    assert res_map["electricity_kwh_per_day"]["direction"] == "demand"
    assert res_map["electricity_kwh_per_day"]["status"] == "declared_assumption"
    assert res_map["electricity_kwh_per_day"]["value"] == 0.003134

    assert res_map["crew_hours_per_day"]["direction"] == "demand"
    assert res_map["crew_hours_per_day"]["status"] == "declared_assumption"
    assert res_map["crew_hours_per_day"]["value"] == 0.425

    for unmodeled in (
        "water_l_per_day",
        "floor_area_m2",
        "robot_hours_per_day",
        "oxygen_kg_per_day",
        "consumables_kg_per_day",
        "food_kcal_per_day",
    ):
        assert res_map[unmodeled]["status"] == "not_assessed"
        assert res_map[unmodeled]["value"] is None

    # Services check
    svc_tuples = {
        (s["service_id"], s["direction"], s["counterpart_zone"])
        for s in contrib["services"]
    }
    assert ("aerial_inspection", "provides", "farm") in svc_tuples
    assert ("aerial_task_scheduling", "needs", "drone-ops") in svc_tuples
    assert ("fabrication_bay_time", "needs", "fabrication-yard") in svc_tuples
    assert ("equipment_maintenance", "needs", "fabrication-yard") in svc_tuples
    assert ("power_and_water_utilities", "needs", "life-support") in svc_tuples

    # Dependencies and gates check
    dep_repos = {d["on_repo"] for d in contrib["dependencies"]}
    assert {"aerial-workload-study", "habitat-resource-sandbox", "open-construction-equipment", "rural-florida-agriculture", "humanoid-robotics"} <= dep_repos

    gates_text = " ".join(contrib["gates"])
    assert "BG-001..015" in gates_text
    assert "not_assessed" in gates_text
    assert "nothing has flown" in gates_text.lower()
    assert len(set(contrib["gates"])) == len(contrib["gates"])


def test_validate_contribution_rejects_schema_violations():
    scenario, scenario_sha = settlement.load_scenario(SCENARIO_PATH)
    base = settlement.build_settlement_contribution()

    # Imputed value on not_assessed resource
    bad_imputed = json.loads(json.dumps(base))
    for r in bad_imputed["resources"]:
        if r["resource"] == "water_l_per_day":
            r["value"] = 0.0
    assert any("must be null" in err for err in settlement.validate_contribution(bad_imputed, scenario, scenario_sha))

    # Missing canonical resource
    bad_missing = json.loads(json.dumps(base))
    bad_missing["resources"] = [r for r in bad_missing["resources"] if r["resource"] != "food_kcal_per_day"]
    assert any("food_kcal_per_day" in err for err in settlement.validate_contribution(bad_missing, scenario, scenario_sha))

    # Extra top-level key
    bad_extra = json.loads(json.dumps(base))
    bad_extra["extra_field"] = 1
    assert any("unexpected top-level keys" in err for err in settlement.validate_contribution(bad_extra, scenario, scenario_sha))

    # Bad scenario sha
    bad_sha = json.loads(json.dumps(base))
    bad_sha["scenario_sha256"] = "0" * 64
    assert any("scenario_sha256" in err for err in settlement.validate_contribution(bad_sha, scenario, scenario_sha))


def test_multi_sortie_cadence_scales_totals_and_marks_flight_as_declared_assumption():
    scaled = settlement.build_settlement_contribution(sorties_per_day=3)
    res_map = {r["resource"]: r for r in scaled["resources"]}
    assert res_map["drone_flight_minutes_per_day"]["value"] == 4.5
    assert res_map["drone_flight_minutes_per_day"]["status"] == "declared_assumption"
    assert res_map["electricity_kwh_per_day"]["value"] == 0.009402
    assert res_map["crew_hours_per_day"]["value"] == 1.275
    assert "--sorties-per-day 3" in scaled["generated_by"]


def test_cli_emit_check_telemetry_and_symlink_safety(tmp_path, capsys):
    # emit to temp file produces byte-identical output
    out_path = tmp_path / "contribution.json"
    assert settlement.main(["emit", "--out", str(out_path)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_CONTRIBUTION_SHA256 in captured.out
    assert out_path.read_bytes() == CONTRIBUTION_PATH.read_bytes()

    # check passes on matching file and fails on altered file
    assert settlement.main(["check", str(out_path)]) == 0
    assert "OK:" in capsys.readouterr().out

    altered = tmp_path / "altered.json"
    altered.write_bytes(out_path.read_bytes() + b"\n")
    assert settlement.main(["check", str(altered)]) == 1
    assert "differs from deterministic emitter output" in capsys.readouterr().err

    # telemetry CLI supports custom GPX + replay inputs
    custom_gpx_path = tmp_path / "custom.gpx"
    custom_gpx_path.write_text(CUSTOM_GPX, encoding="utf-8")
    tel_out = tmp_path / "telemetry.json"
    assert settlement.main([
        "telemetry",
        "--gpx", str(custom_gpx_path),
        "--replay", str(ROOT / "examples" / "replay.example.json"),
        "--out", str(tel_out),
    ]) == 0
    tel_doc = json.loads(tel_out.read_text(encoding="utf-8"))
    assert tel_doc["totals"]["sortie_fixture_count"] == 2
    assert tel_doc["totals"]["daily_duration_s"] == 86.0

    # Refuse symlink output destination
    real_target = tmp_path / "real.json"
    real_target.write_text("do not touch", encoding="utf-8")
    link_path = tmp_path / "link.json"
    link_path.symlink_to(real_target)
    assert settlement.main(["emit", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert real_target.read_text(encoding="utf-8") == "do not touch"


def test_existing_pinned_survey_doc_and_fleet_fixtures_remain_intact():
    assert hashlib.sha256(SURVEY_DOC.read_bytes()).hexdigest() == PINNED_SURVEY_DOC_SHA256
    assert list(survey_receipt.FIXTURES.keys()) == [
        "bunker-corridor",
        "bunker-corridor-gap",
        "farm-screenhouse-yard",
    ]
    receipt = survey_receipt.survey_receipt()
    evidence = survey_receipt.survey_evidence(receipt)
    assert hashlib.sha256(survey_receipt._receipt_text(receipt).encode("utf-8")).hexdigest() == PINNED_DEFAULT_RECEIPT_SHA256
    assert hashlib.sha256(survey_receipt._evidence_text(evidence)).hexdigest() == PINNED_DEFAULT_EVIDENCE_SHA256

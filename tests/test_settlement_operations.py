"""Tests for settlement-003 operations contribution, vendored pins, and physical site boundaries."""

import hashlib
from pathlib import Path

import pytest

from follow_me import settlement_operations as ops
from follow_me import settlement_ops as sops

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_V3_PATH = REPO_ROOT / "examples" / "settlement-003" / "scenario.json"
CONTRIBUTION_V3_PATH = (
    REPO_ROOT / "examples" / "settlement-003" / "operations-contribution.json"
)
VALIDATOR_PATH = REPO_ROOT / "src" / "follow_me" / "settlement_operations.py"

PINNED_SCENARIO_V3_BYTES = 11221
PINNED_SCENARIO_V3_SHA256 = (
    "c5ec0463af9f6ed752ff8cb39713ca837bd8c80b98f7d0114fa46f3c4c8219c6"
)
PINNED_VALIDATOR_BYTES = 43666
PINNED_VALIDATOR_SHA256 = (
    "fb45a5010c0db2917913efa9fc7dfab8d63b81b9a0612ff7718751b9122ec402"
)
PINNED_CONTRIBUTION_V3_BYTES = 7969
PINNED_CONTRIBUTION_V3_SHA256 = (
    "4a818ded9f6db438950284a670d7244085ab219e02f6138bdf63dc17ebf00d7b"
)

ACTIVE_DRONE_SITES = [
    "earth-subsurface",
    "earth-surface-rural-florida",
    "sky-island",
]
EXCLUDED_DRONE_SITES = {
    "moon-subsurface",
    "satellite-platform",
    "deep-space-ship",
    "earth-underwater",
    "orbital-station",
}


def test_vendored_scenario_v3_and_validator_pins_fail_closed(tmp_path):
    validator_raw = VALIDATOR_PATH.read_bytes()
    assert b"\r" not in validator_raw
    assert len(validator_raw) == PINNED_VALIDATOR_BYTES
    assert hashlib.sha256(validator_raw).hexdigest() == PINNED_VALIDATOR_SHA256

    raw = SCENARIO_V3_PATH.read_bytes()
    assert b"\r" not in raw
    assert len(raw) == PINNED_SCENARIO_V3_BYTES
    assert hashlib.sha256(raw).hexdigest() == PINNED_SCENARIO_V3_SHA256

    scenario, sha = sops.load_scenario_v3(SCENARIO_V3_PATH)
    assert sha == PINNED_SCENARIO_V3_SHA256
    assert ops.validate_scenario(scenario) == []
    assert scenario["schema"] == "settlement-operations-scenario/1"
    assert scenario["scenario_id"] == "settlement-003"
    assert scenario["horizon"] == "week"
    assert len(scenario["sites"]) == 9
    assert "follow-me-drone-agent" in scenario["contributing_repos"]

    tampered_len = tmp_path / "scenario_len.json"
    tampered_len.write_bytes(raw + b"\n")
    with pytest.raises(ops.OperationsError, match="byte-length mismatch"):
        sops.load_scenario_v3(tampered_len)

    tampered_same_len = tmp_path / "scenario_sha.json"
    tampered_same_len.write_bytes(raw.replace(b"High-Altitude", b"High_Altitude", 1))
    with pytest.raises(ops.OperationsError, match="SHA-256 mismatch"):
        sops.load_scenario_v3(tampered_same_len)


def test_committed_operations_contribution_matches_reemit_and_pin():
    committed_raw = CONTRIBUTION_V3_PATH.read_bytes()
    assert b"\r" not in committed_raw
    assert len(committed_raw) == PINNED_CONTRIBUTION_V3_BYTES
    assert hashlib.sha256(committed_raw).hexdigest() == PINNED_CONTRIBUTION_V3_SHA256

    built = sops.build_operations_contribution()
    emitted_raw = ops.canonical_json_bytes(built)
    assert emitted_raw == committed_raw
    assert ops.canonical_json_bytes(sops.build_operations_contribution()) == emitted_raw


def test_validate_contribution_with_repo_root_and_top_level_contract():
    scenario, scenario_sha = ops.load_scenario(SCENARIO_V3_PATH)
    contrib, _ = ops.load_strict_json(CONTRIBUTION_V3_PATH)

    assert (
        ops.validate_contribution(
            contrib, scenario, scenario_sha, repo_root=REPO_ROOT
        )
        == []
    )
    assert contrib["schema"] == "operations-contribution/1"
    assert contrib["scenario_id"] == "settlement-003"
    assert contrib["scenario_sha256"] == PINNED_SCENARIO_V3_SHA256
    assert contrib["repo"] == "follow-me-drone-agent"
    assert contrib["zone_id"] == "drone-ops"
    assert contrib["generated_by"] == sops.DEFAULT_GENERATED_BY

    # Every source_ref must exist inside this repo
    for record in [*contrib["capabilities"], *contrib["tasks"], *contrib["longevity_links"]]:
        ref_path = REPO_ROOT / record["source_ref"]
        assert ref_path.exists(), f"missing source_ref: {record['source_ref']}"

    # Longevity links must be empty with an honest explanatory longevity_note
    assert contrib["longevity_links"] == []
    assert isinstance(contrib["longevity_note"], str) and contrib["longevity_note"].strip()
    assert "biological aging hallmarks" in contrib["longevity_note"]

    # Honest R0 / hobby / no-flight framing
    disclaimer_lower = contrib["disclaimer"].lower()
    assert "hobby and learning" in disclaimer_lower
    assert "synthetic" in disclaimer_lower
    assert "no autonomous outdoor flight" in disclaimer_lower
    assert "bg-001..015" in disclaimer_lower
    assert "not_assessed" in disclaimer_lower
    assert "exploratory_deferred" in disclaimer_lower


def test_drone_capabilities_active_sites_mars_zero_and_no_vacuum_subsea():
    contrib, _ = ops.load_strict_json(CONTRIBUTION_V3_PATH)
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

    # Active atmospheric sites
    assert cap_by_site["earth-subsurface"]["hours_per_week"] == "14"
    assert cap_by_site["earth-subsurface"]["status"] == "derived"
    assert (
        cap_by_site["earth-subsurface"]["source_ref"]
        == "examples/settlement-002/contribution.json"
    )

    assert cap_by_site["earth-surface-rural-florida"]["hours_per_week"] == "12"
    assert cap_by_site["earth-surface-rural-florida"]["status"] == "declared_assumption"

    assert cap_by_site["sky-island"]["hours_per_week"] == "7"
    assert cap_by_site["sky-island"]["status"] == "derived"
    assert (
        cap_by_site["sky-island"]["source_ref"]
        == "examples/settlement-002/contribution.json"
    )

    # Mars explicit R0 exploratory entry with 0 hours/week
    mars = cap_by_site["mars-subsurface"]
    assert mars["readiness"] == "R0"
    assert mars["hours_per_week"] == "0"
    assert mars["status"] == "declared_assumption"

    # Vacuum, subsea, and microgravity orbital-station sites have NO drone capabilities
    emitted_sites = set(cap_by_site.keys())
    assert emitted_sites == {
        "earth-subsurface",
        "earth-surface-rural-florida",
        "sky-island",
        "mars-subsurface",
    }
    assert emitted_sites.isdisjoint(EXCLUDED_DRONE_SITES)


def test_tasks_cover_active_drone_sites_only():
    contrib, _ = ops.load_strict_json(CONTRIBUTION_V3_PATH)
    tasks_by_id = {task["task_id"]: task for task in contrib["tasks"]}
    assert set(tasks_by_id.keys()) == {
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
    out_path = tmp_path / "operations-contribution.json"
    assert sops.main(["emit-settlement-003", "--out", str(out_path)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert PINNED_CONTRIBUTION_V3_SHA256 in captured.out
    assert out_path.read_bytes() == CONTRIBUTION_V3_PATH.read_bytes()

    # Default check passes
    assert sops.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "OK:" in out
    assert PINNED_CONTRIBUTION_V3_SHA256 in out

    # Altered file fails check
    altered = tmp_path / "altered.json"
    altered.write_bytes(out_path.read_bytes() + b"\n")
    assert sops.main(["check", str(altered)]) == 1
    assert "differs from deterministic" in capsys.readouterr().err

    # Symlink destination is refused
    real_target = tmp_path / "real.json"
    real_target.write_text("do not touch", encoding="utf-8")
    link_path = tmp_path / "link.json"
    link_path.symlink_to(real_target)
    assert sops.main(["emit-settlement-003", "--out", str(link_path)]) == 1
    assert "symlink" in capsys.readouterr().err
    assert real_target.read_text(encoding="utf-8") == "do not touch"

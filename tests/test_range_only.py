"""Range-only consistency sources (Iteration 15): BLE RSSI, ToF, council, replay, and sim."""

import json
import math
import statistics
from pathlib import Path

import pytest

from follow_me.context import BASE_RELIABILITY, Conditions, attention
from follow_me.council import Council
from follow_me.fusion import Estimate, Reading
from follow_me.mode import Mode
from follow_me.range_only import (
    RangeCheckResult,
    RangeReading,
    check_range_consistency,
    rssi_to_range,
    tof_range,
)
from follow_me.replay import replay, trace
from follow_me.sim import DroneState, RangeSensor, RiderFix, example_track, simulate, trace_track

REPO = Path(__file__).resolve().parents[1]


def test_base_reliability_keys_are_reused_unchanged():
    assert set(BASE_RELIABILITY) == {"camera", "phone_gnss", "tag_gnss", "companion_ble", "tof"}
    assert BASE_RELIABILITY["companion_ble"] == pytest.approx(0.5)
    assert BASE_RELIABILITY["tof"] == pytest.approx(0.8)


@pytest.mark.parametrize("kwargs, match", [
    (dict(source="", range_m=5.0, variance=1.0), "source"),
    (dict(source="companion_ble", range_m=0.0, variance=1.0), "range_m"),
    (dict(source="companion_ble", range_m=-2.0, variance=1.0), "range_m"),
    (dict(source="companion_ble", range_m=float("nan"), variance=1.0), "range_m"),
    (dict(source="companion_ble", range_m=5.0, variance=0.0), "variance"),
    (dict(source="companion_ble", range_m=5.0, variance=-1.0), "variance"),
    (dict(source="companion_ble", range_m=5.0, variance=float("inf")), "variance"),
    (dict(source="companion_ble", range_m=5.0, variance=1.0, age_s=-0.1), "age_s"),
    (dict(source="companion_ble", range_m=5.0, variance=1.0, reliability=-0.5), "reliability"),
    (dict(source="companion_ble", range_m=True, variance=1.0), "range_m"),
])
def test_range_reading_rejects_invalid_inputs(kwargs, match):
    with pytest.raises(ValueError, match=match):
        RangeReading(**kwargs)


def test_rssi_to_range_is_monotonic_and_propagates_variance():
    at_1m = rssi_to_range(-59.0, tx_power_dbm=-59.0, path_loss_n=2.2, rssi_sigma_db=4.0)
    assert at_1m.source == "companion_ble"
    assert at_1m.range_m == pytest.approx(1.0)
    expected_sigma_1m = 1.0 * (math.log(10.0) / (10.0 * 2.2)) * 4.0
    assert at_1m.variance == pytest.approx(expected_sigma_1m**2)

    rssis = [-50.0, -59.0, -70.0, -81.0, -92.0]
    readings = [rssi_to_range(r) for r in rssis]
    ranges = [r.range_m for r in readings]
    variances = [r.variance for r in readings]
    assert all(a < b for a, b in zip(ranges, ranges[1:]))
    assert all(a < b for a, b in zip(variances, variances[1:]))

    # Tenfold distance drop is 10 * path_loss_n dB.
    at_10m = rssi_to_range(-59.0 - 22.0, tx_power_dbm=-59.0, path_loss_n=2.2, rssi_sigma_db=4.0)
    assert at_10m.range_m == pytest.approx(10.0)
    assert at_10m.variance == pytest.approx(100.0 * at_1m.variance)


@pytest.mark.parametrize("kwargs", [
    dict(rssi_dbm=float("nan")),
    dict(rssi_dbm=-70.0, path_loss_n=0.0),
    dict(rssi_dbm=-70.0, path_loss_n=-2.0),
    dict(rssi_dbm=-70.0, rssi_sigma_db=0.0),
    dict(rssi_dbm=-5000.0),  # exponent overflow guard
])
def test_rssi_to_range_rejects_bad_parameters(kwargs):
    with pytest.raises(ValueError):
        rssi_to_range(**kwargs)


def test_tof_range_enforces_max_range_cutoff_and_validation():
    near = tof_range(2.5, sigma_m=0.15, max_range_m=4.0, age_s=0.1)
    assert near is not None
    assert near.source == "tof"
    assert near.range_m == pytest.approx(2.5)
    assert near.variance == pytest.approx(0.15**2)
    assert near.age_s == pytest.approx(0.1)
    assert near.reliability == pytest.approx(1.0)
    assert tof_range(4.0, max_range_m=4.0) is not None
    assert tof_range(4.01, max_range_m=4.0) is None

    for bad in (0.0, -0.5, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            tof_range(bad)
    with pytest.raises(ValueError):
        tof_range(2.0, sigma_m=0.0)
    with pytest.raises(ValueError):
        tof_range(2.0, max_range_m=-1.0)


def test_check_range_consistency_agrees_diverges_and_honors_attention():
    weights = attention(Conditions())
    fused = Estimate(10.0, 0.0, 1.0)

    # Consistent BLE reading (~10 m)
    ble_ok = rssi_to_range(-59.0 - 22.0)  # 10 m
    ok = check_range_consistency(fused, [ble_ok], weights)
    assert ok.consistent is True
    assert ok.variance_scale == 1.0
    assert ok.z_score == pytest.approx(0.0, abs=1e-9)
    assert ok.checked_sources == ("companion_ble",)

    # Strongly inconsistent ToF reading (2.0 m vs fused 10.0 m)
    tof_close = tof_range(2.0)
    assert tof_close is not None
    bad = check_range_consistency(fused, [tof_close], weights)
    assert bad.consistent is False
    assert bad.z_score is not None and bad.z_score > 7.0
    assert bad.variance_scale > 40.0
    assert bad.checked_sources == ("tof",)

    # Place override turning off ToF disables the check cleanly.
    muted = check_range_consistency(fused, [tof_close], attention(Conditions(), {"tof": 0.0}))
    assert muted == RangeCheckResult(True, None, 1.0, ())

    # Lower attention weight on BLE increases effective BLE variance and lowers z-score.
    ble_close = rssi_to_range(-62.0)  # ~1.37 m
    strong_ble = check_range_consistency(fused, [ble_close], {"companion_ble": 1.0})
    weak_ble = check_range_consistency(fused, [ble_close], {"companion_ble": 0.2})
    assert strong_ble.z_score > weak_ble.z_score > 0.0


def test_council_inflates_uncertainty_without_pulling_bearing_when_range_diverges():
    # Overconfident GNSS places rider at (12, 4) (~12.65 m, bearing ~18.4 deg, var=1.0).
    gnss = [Reading("phone_gnss", Estimate(12.0, 4.0, 1.0))]
    base = Council().tick(gnss, Conditions(), now=0.0)
    assert base.mode is Mode.TRACKING
    assert base.range_check is None

    # Short-range ToF measures rider only 2.0 m away -> strong discrepancy.
    tof = [tof_range(2.0)]
    checked = Council().tick(gnss, Conditions(), now=0.0, range_readings=tof)
    assert checked.range_check is not None
    assert checked.range_check.consistent is False
    assert checked.estimate is not None
    # Bearing and position must NEVER be pulled by range-only measurements.
    assert checked.estimate.x == pytest.approx(base.estimate.x)
    assert checked.estimate.y == pytest.approx(base.estimate.y)
    assert checked.estimate.bearing == pytest.approx(base.estimate.bearing)
    # Uncertainty inflates, widening the safety margin and dropping to DEGRADED.
    assert checked.estimate.variance > base.estimate.variance * 10.0
    assert checked.margin > base.margin * 3.0
    assert checked.mode is Mode.DEGRADED
    assert checked.gain_scale == 0.5


def test_closed_loop_sim_holds_back_under_overconfident_biased_gnss():
    # Standing rider at (0, 12); overconfident phone GNSS reports 1.0 m accuracy with
    # an +8 m north bias (claiming rider is at (0, 20)).
    fixes = [RiderFix(float(t), 0.0, 12.0, 1.0) for t in range(41)]
    start = DroneState(0.0, 0.0, 0.0)

    without_range = simulate(fixes, start=start, gnss_bias_en=(0.0, 8.0))
    with_ble_tof = simulate(
        fixes,
        start=start,
        gnss_bias_en=(0.0, 8.0),
        range_sensor=RangeSensor(ble=True, tof=True),
    )

    min_without = min(s.distance for s in without_range)
    min_with = min(s.distance for s in with_ble_tof)
    late_med_without = statistics.median(s.distance for s in without_range if s.t >= 10.0)
    late_med_with = statistics.median(s.distance for s in with_ble_tof if s.t >= 10.0)
    # Without range consistency, the drone flies right on top of the true rider (~0.07-0.25 m).
    assert min_without < 0.5
    assert late_med_without < 0.5
    # With BLE + ToF range consistency, inconsistency inflates margin, drops to DEGRADED,
    # and holds back clear near the 4 m ToF cutoff instead of closing onto the rider.
    assert min_with > 2.5
    assert late_med_with > 3.5
    assert any(s.result.range_check is not None and not s.result.range_check.consistent for s in with_ble_tof)
    assert any(s.result.mode is Mode.DEGRADED for s in with_ble_tof)


def test_closed_loop_ble_only_holds_back_on_large_overconfident_bias():
    # Large +15 m north bias on an overconfident 1 m GNSS fix triggers BLE-only inconsistency
    # well before short-range ToF would even see the rider.
    fixes = [RiderFix(float(t), 0.0, 10.0, 1.0) for t in range(41)]
    start = DroneState(0.0, 0.0, 0.0)

    without_range = simulate(fixes, start=start, gnss_bias_en=(0.0, 15.0))
    with_ble = simulate(
        fixes,
        start=start,
        gnss_bias_en=(0.0, 15.0),
        range_sensor=RangeSensor(ble=True, tof=False),
    )

    assert min(s.distance for s in without_range) < 1.5
    assert min(s.distance for s in with_ble) > 3.5
    assert any(
        s.result.range_check is not None
        and not s.result.range_check.consistent
        and s.result.range_check.checked_sources == ("companion_ble",)
        for s in with_ble
    )


def test_replay_and_default_traces_remain_unchanged_without_range_readings():
    example = json.loads((REPO / "examples" / "replay.example.json").read_text(encoding="utf-8"))
    default_trace = trace(example)
    assert all("range_check" not in tick for tick in default_trace["ticks"])

    sim_trace = trace_track(example_track())
    assert all("range_check" not in tick for tick in sim_trace["ticks"])

    # When range_readings are supplied in a replay log, range_check appears cleanly.
    log_with_range = {
        "ticks": [
            {
                "t": 0.0,
                "readings": [{"source": "phone_gnss", "x": 12.0, "y": 0.0, "variance": 1.0}],
                "range_readings": [{"source": "tof", "range_m": 2.0, "variance": 0.0225}],
            },
            {
                "t": 0.5,
                "readings": [{"source": "phone_gnss", "x": 10.0, "y": 0.0, "variance": 1.0}],
                "range_readings": [{"rssi_dbm": -81.0}],
            },
        ]
    }
    traced = trace(log_with_range)
    assert traced["ticks"][0]["range_check"]["consistent"] is False
    assert traced["ticks"][0]["range_check"]["checked_sources"] == ["tof"]
    assert traced["ticks"][0]["mode"] == "degraded"
    assert traced["ticks"][1]["range_check"]["consistent"] is True
    assert traced["ticks"][1]["range_check"]["checked_sources"] == ["companion_ble"]

    # Replay function also executes range_readings cleanly.
    res = replay(log_with_range)
    assert res[0][1].range_check.consistent is False
    assert res[1][1].range_check.consistent is True


def test_range_only_and_council_handle_extreme_magnitudes_without_overflow():
    from follow_me.range_only import MAX_VARIANCE_SCALE

    # Huge z-score caps cleanly at MAX_VARIANCE_SCALE instead of raising OverflowError on z**2.
    huge_z = check_range_consistency(
        Estimate(1e200, 0.0, 1.0),
        [RangeReading("tof", range_m=2.0, variance=0.0225)],
        {"tof": 0.8},
    )
    assert huge_z.consistent is False
    assert math.isfinite(huge_z.z_score)
    assert huge_z.variance_scale == MAX_VARIANCE_SCALE

    # Large range with tiny variance normalizes weights first so consensus_range & z_score stay finite.
    normalized = check_range_consistency(
        Estimate(10.0, 0.0, 1.0),
        [RangeReading("companion_ble", range_m=1e160, variance=1e-160)],
        {"companion_ble": 0.5},
    )
    assert normalized.consistent is False
    assert math.isfinite(normalized.z_score)
    assert normalized.variance_scale == MAX_VARIANCE_SCALE

    # Extreme sigmas raise ValueError (not OverflowError).
    with pytest.raises(ValueError, match="variance"):
        rssi_to_range(-3359.0, tx_power_dbm=-59.0, path_loss_n=2.2, rssi_sigma_db=1e10)
    with pytest.raises(ValueError, match="variance"):
        tof_range(2.0, sigma_m=1e200, max_range_m=4.0)

    # Council caps range-inflated variance instead of overflowing Estimate.__post_init__.
    tick = Council().tick(
        [Reading("phone_gnss", Estimate(1e160, 0.0, 1e305))],
        Conditions(),
        now=0.0,
        range_readings=[tof_range(2.0)],
    )
    assert tick.range_check is not None and not tick.range_check.consistent
    assert tick.estimate is not None and math.isfinite(tick.estimate.variance)
    assert tick.mode is Mode.DEGRADED

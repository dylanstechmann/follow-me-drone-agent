"""The kinematic follow simulation: a point drone flown by the council's commands."""

import itertools
import json
import math
import statistics

import pytest

from follow_me.controller import Command
from follow_me.council import Council
from follow_me.mode import Mode
from follow_me.sim import (
    PERSON_HEIGHT_M,
    DroneState,
    Limits,
    RiderFix,
    default_start,
    follow_band,
    simulate,
    summarize,
    trace_track,
)


# The controller as it was before iteration 27: no feed-forward and no safety margin.
# These tests keep the findings of iteration 21 as a record and for the website's comparison.
P_ONLY = dict(feed_forward=False, margin_sigmas=0.0)
# Feed-forward without the safety margin: the controller of iteration 27.
FEED_ONLY = dict(margin_sigmas=0.0)


def standing(east, north, seconds=60.0, accuracy=1.0, every=0.5):
    return [RiderFix(k * every, east, north, accuracy) for k in range(int(seconds / every) + 1)]


def legs(*parts, every=1.0, accuracy=1.0):
    """A track from (seconds, speed, heading) legs, one fix every `every` seconds."""
    fixes, east, north, t = [RiderFix(0.0, 0.0, 0.0, accuracy)], 0.0, 0.0, 0.0
    for seconds, speed, heading in parts:
        for _ in range(int(round(seconds / every))):
            t += every
            east += speed * every * math.sin(math.radians(heading))
            north += speed * every * math.cos(math.radians(heading))
            fixes.append(RiderFix(round(t, 3), east, north, accuracy))
    return fixes


def path_length(ticks):
    return sum(math.hypot(b.drone.east - a.drone.east, b.drone.north - a.drone.north) for a, b in zip(ticks, ticks[1:]))


def moving(speed, heading_deg=0.0, seconds=120.0, accuracy=1.0, every=0.5):
    h = math.radians(heading_deg)
    return [
        RiderFix(k * every, speed * k * every * math.sin(h), speed * k * every * math.cos(h), accuracy)
        for k in range(int(seconds / every) + 1)
    ]


def runs(ticks):
    return [(mode, len(list(group))) for mode, group in itertools.groupby(s.result.mode for s in ticks)]


def test_follow_band_comes_from_the_controller_deadband():
    near, far = follow_band(Council())
    # Box heights of 0.40 and 0.30 of the frame, for a 1.75 m person and a 60 degree camera.
    assert near == pytest.approx(3.79, abs=0.01)
    assert far == pytest.approx(5.05, abs=0.01)


def test_without_the_margin_a_standing_rider_is_held_at_the_band_edge():
    ticks = simulate(standing(0.0, 20.0), council=Council(**P_ONLY), start=DroneState(0.0, 0.0, 0.0))
    near, far = follow_band(Council())
    assert ticks[0].distance == pytest.approx(20.0)
    settled = [s.distance for s in ticks if s.t >= 20.0]
    # The command ramps to zero at the band edge, so the drone stops just outside it.
    assert all(far <= d <= far + 0.05 for d in settled)
    assert all(s.result.mode is Mode.TRACKING for s in ticks)


def test_rider_to_one_side_is_turned_toward():
    ticks = simulate(standing(20.0, 0.0), start=DroneState(0.0, 0.0, 0.0))
    assert ticks[0].flown.yaw > 0  # the rider is due east, on the right: turn right
    # At the end the rider sits at the edge of the yaw deadband, 0.05 of a 90 degree
    # frame, where the turn command ramps down to zero.
    assert abs(math.degrees(ticks[-1].result.estimate.bearing)) == pytest.approx(4.5, abs=0.01)




@pytest.mark.parametrize("speed", [2.0, 3.0, 4.0])
def test_without_feed_forward_a_moving_rider_is_trailed_at_the_distance_the_gain_predicts(speed):
    # The controller acts on distance alone, so the drone settles where the forward
    # command times the top speed equals the rider's speed: 7.6 m behind at 2 m/s,
    # 10.1 m at 3 m/s, 15.2 m at 4 m/s.
    council, limits = Council(**P_ONLY), Limits()
    ctrl = council.controller
    ticks = simulate(moving(speed, seconds=180.0), council=council, limits=limits)
    h = ctrl.target_height - ctrl.deadband - speed / (limits.max_speed_mps * ctrl.gain)
    expected = PERSON_HEIGHT_M / (2 * h * math.tan(council.vfov_rad / 2))
    late = [s.distance for s in ticks if s.t >= 120.0]
    assert min(late) == pytest.approx(expected, rel=0.01)
    assert max(late) == pytest.approx(expected, rel=0.01)


def test_without_feed_forward_a_rider_faster_than_the_command_ceiling_pulls_away():
    # The forward command tops out at gain * (target_height - deadband) = 0.6, so the
    # point drone never passes 6 m/s with the 10 m/s placeholder limit.
    ticks = simulate(moving(7.0, seconds=60.0), council=Council(**P_ONLY))
    d = [s.distance for s in ticks]
    assert d[-1] > d[len(d) // 2] > d[20]
    assert max(abs(s.flown.forward) for s in ticks) <= 0.6 + 1e-9


def test_without_feed_forward_a_phone_alone_is_degraded_and_halves_the_speed():
    # A 4 m fix has a 16 m^2 variance, above the 9 m^2 threshold, so every tick is
    # degraded at half gain: a 2 m/s rider is trailed as far as a 4 m/s one at full gain.
    phone = simulate(moving(2.0, accuracy=4.0, seconds=180.0), council=Council(**P_ONLY))
    assert {s.result.mode for s in phone} == {Mode.DEGRADED}
    clean = simulate(moving(4.0, accuracy=1.0, seconds=180.0), council=Council(**P_ONLY))
    assert phone[-1].distance == pytest.approx(clean[-1].distance, rel=0.01)


def test_stale_fixes_give_no_reading():
    fixes = [RiderFix(0.0, 0.0, 10.0, 1.0), RiderFix(10.0, 0.0, 10.0, 1.0)]
    ticks = simulate(fixes, start=DroneState(0.0, 0.0, 0.0))
    # A fix is used for up to 2 s, as in companion.py.
    assert [s.t for s in ticks if s.readings] == [0.0, 0.5, 1.0, 1.5, 2.0, 10.0]


def test_dead_reckoning_keeps_the_last_command_and_hold_stops():
    fixes = [f for f in moving(3.0, seconds=90.0) if not 10.0 < f.t < 70.0]
    ticks = simulate(fixes)
    assert runs(ticks)[:4] == [
        (Mode.TRACKING, 25),  # 0 to 12 s: the last fix stays fresh for 2 s
        (Mode.DEAD_RECKONING, 10),
        (Mode.HOLD, 90),
        (Mode.RETURN_HOME_REQUESTED, 15),
    ]
    last_tracked = ticks[24].flown
    assert last_tracked != Command(0.0, 0.0, 0.0)
    assert all(s.flown == last_tracked for s in ticks[25:35])
    assert all(s.flown.forward == 0 and s.flown.yaw == 0 for s in ticks[35:140])


def test_default_start_is_behind_the_rider_facing_the_way_they_go():
    council = Council()
    near, far = follow_band(council)
    start = default_start(moving(3.0, heading_deg=90.0), council)
    assert start.heading_deg == pytest.approx(90.0)
    assert start.east == pytest.approx(-(near + far) / 2)
    assert start.north == pytest.approx(0.0, abs=1e-9)


def test_same_track_gives_the_same_trace():
    fixes = moving(3.0, heading_deg=30.0, seconds=20.0)
    assert trace_track(fixes) == trace_track(fixes)


def test_trace_carries_the_world_and_a_summary():
    trace = trace_track(moving(3.0, seconds=30.0), note="made up")
    assert trace["kind"] == "simulation"
    assert trace["note"] == "made up"
    assert trace["settings"]["dt_s"] == 0.5
    assert trace["settings"]["max_speed_mps"] == 10.0
    first = trace["ticks"][0]
    assert set(first["world"]) == {"drone", "rider", "distance", "flown"}
    assert first["readings"][0]["source"] == "phone_gnss"
    summary = trace["summary"]
    assert summary["band_m"] == [3.79, 5.05]
    assert summary["seconds_in_mode"] == {"tracking": 30.5}
    assert summary["return_home_requested"] is False
    text = json.dumps(trace)
    assert '"lat' not in text and '"lon' not in text


def test_summary_counts_seconds_and_the_share_in_the_band():
    council = Council(**P_ONLY)  # no margin, so a rider 4.4 m away stays in the band
    ticks = simulate(standing(0.0, 4.4, seconds=10.0), council=council, start=DroneState(0.0, 0.0, 0.0))
    summary = summarize(ticks, council, 0.5)
    assert summary["duration_s"] == 10.0
    assert summary["in_band_share"] == 1.0
    assert summary["median_distance_m"] == pytest.approx(4.4)


@pytest.mark.parametrize("fixes, dt, message", [
    ([RiderFix(0.0, 0.0, 0.0, 1.0)], 0.5, "two fixes"),
    ([RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(0.0, 1.0, 0.0, 1.0)], 0.5, "increase"),
    ([RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(1.0, 1.0, 0.0, 0.0)], 0.5, "accuracy"),
    ([RiderFix(0.0, 0.0, 0.0, 1.0), RiderFix(1.0, 1.0, 0.0, 1.0)], 0.0, "dt"),
])
def test_bad_tracks_are_refused(fixes, dt, message):
    with pytest.raises(ValueError, match=message):
        simulate(fixes, dt=dt)


def test_fallback_timing_is_the_same_at_two_loop_rates():
    # The mode machine times losses in seconds, so a 10 Hz loop and a 2 Hz loop reach
    # hold and return-home at the same time, within one tick, after the fixes stop at 10 s.
    fixes = [f for f in moving(3.0, seconds=90.0) if not 10.0 < f.t < 70.0]

    def first(ticks, mode):
        return next(s.t for s in ticks if s.result.mode is mode)

    slow, fast = simulate(fixes, dt=0.5), simulate(fixes, dt=0.1)
    for mode, expected in [(Mode.DEAD_RECKONING, 12.0), (Mode.HOLD, 17.0), (Mode.RETURN_HOME_REQUESTED, 62.0)]:
        for ticks, dt in [(slow, 0.5), (fast, 0.1)]:
            assert expected < first(ticks, mode) <= expected + dt + 1e-9


# With feed-forward (iteration 27). Fixes once a second, like a phone.

@pytest.mark.parametrize("speed", [2.0, 3.0, 4.0, 5.0])
def test_feed_forward_keeps_a_moving_rider_near_the_band(speed):
    near, far = follow_band(Council())
    late = [s.distance for s in simulate(legs((150, speed, 0)), council=Council(**FEED_ONLY)) if s.t >= 100]
    assert far <= min(late) and max(late) <= 8.5  # was 8 to 31 m behind without it
    old = [s.distance for s in simulate(legs((150, speed, 0)), council=Council(**P_ONLY)) if s.t >= 100]
    assert max(late) < min(old)


def test_feed_forward_keeps_up_past_the_old_ceiling():
    late = [s.distance for s in simulate(legs((120, 7.0, 0)), council=Council(**FEED_ONLY)) if s.t >= 60]
    assert max(late) < 12.0  # without it the drone falls behind without limit


def test_a_rider_who_stops_suddenly_is_not_run_into():
    # The speed estimate takes a moment to fall after a stop. The approaching part of
    # the feed-forward fades across the band, so the drone stays clear of the rider.
    near, far = follow_band(Council())
    ticks = simulate(legs((40, 4.0, 0), (30, 0.0, 0)), council=Council(**FEED_ONLY))
    after = [s for s in ticks if s.t >= 40]
    assert min(s.distance for s in after) >= 3.0
    assert near - 0.1 <= after[20].distance <= far + 0.1  # settled 10 s after the stop


def test_a_turning_rider_is_followed_without_a_large_overshoot():
    ticks = simulate(legs((40, 4.0, 0), (60, 4.0, 90)), council=Council(**FEED_ONLY))
    after = [s.distance for s in ticks if s.t >= 40]
    assert max(after) < 9.0 and min(after) > 3.5


def test_feed_forward_does_not_make_noisy_fixes_much_worse():
    # A standing rider, with made-up 3 m errors on each fix. The drone chases the noise
    # with or without feed-forward (see simulation.md); feed-forward may add a little.
    fixes = [RiderFix(float(k), 0.0, 20.0, 3.0) for k in range(121)]
    for seed in range(3):
        new = path_length(simulate(fixes, council=Council(**FEED_ONLY), noise_m=3.0, seed=seed))
        old = path_length(simulate(fixes, council=Council(**P_ONLY), noise_m=3.0, seed=seed))
        assert new <= 1.25 * old


def test_degraded_still_halves_the_whole_command():
    # A phone-like 4 m fix keeps every tick degraded; the gain scales the feed-forward too.
    ticks = simulate(legs((150, 2.0, 0), accuracy=4.0))
    assert {s.result.mode for s in ticks} == {Mode.DEGRADED}
    assert all(abs(s.result.command.forward) <= 0.5 + 1e-9 for s in ticks)


def test_noise_is_drawn_once_per_fix_and_repeatable():
    fixes = [RiderFix(float(k), 0.0, 20.0, 3.0) for k in range(11)]
    a = simulate(fixes, noise_m=3.0, seed=4)
    b = simulate(fixes, noise_m=3.0, seed=4)
    assert [s.drone for s in a] == [s.drone for s in b]
    assert a[0].rider == (0.0, 20.0)  # the track stays the truth
    with pytest.raises(ValueError):
        simulate(fixes, noise_m=-1.0)


def test_summary_reports_the_closest_approach():
    council = Council()
    ticks = simulate(standing(0.0, 20.0), council=council, start=DroneState(0.0, 0.0, 0.0))
    assert summarize(ticks, council, 0.5)["min_distance_m"] == pytest.approx(min(s.distance for s in ticks), abs=0.01)


# With the safety margin (iteration 29), the default.

def noisy_standing(reported, seed, noise=3.0):
    fixes = [RiderFix(float(k), 0.0, 20.0, reported) for k in range(121)]
    return [s.distance for s in simulate(fixes, noise_m=noise, seed=seed) if s.t >= 10]


def test_the_margin_keeps_noisy_fixes_from_bringing_the_drone_close():
    # Made-up 3 m errors, honestly reported: without the margin the drone came within
    # 0.2 to 1.8 m of the standing rider.
    for seed in range(5):
        assert min(noisy_standing(reported=3.0, seed=seed)) >= 4.5


def test_the_margin_is_only_as_good_as_the_reported_accuracy():
    # The same 3 m errors reported as 2 m: the margin shrinks, and so does the clearance.
    for seed in range(5):
        honest, overconfident = noisy_standing(3.0, seed), noisy_standing(2.0, seed)
        assert min(overconfident) >= 2.5
        assert min(overconfident) < min(honest)


@pytest.mark.parametrize("speed", [2.0, 4.0, 5.0])
def test_with_the_margin_a_moving_rider_is_still_followed(speed):
    near, far = follow_band(Council())
    late = [s.distance for s in simulate(legs((150, speed, 0))) if s.t >= 100]
    assert far <= min(late) and max(late) <= 11.5  # about 2.5 m further back than without it


def test_with_the_margin_a_sudden_stop_stays_well_clear():
    after = [s.distance for s in simulate(legs((40, 4.0, 0), (30, 0.0, 0))) if s.t >= 40]
    assert min(after) >= 5.0


def test_the_margin_is_the_estimates_sigma_times_the_setting():
    from follow_me.context import Conditions
    from follow_me.fusion import Estimate, Reading

    reading = [Reading("tag_gnss", Estimate(12.0, 0.0, 4.0))]
    assert Council().tick(reading, Conditions(), now=0.0).margin == pytest.approx(2.5 * 2.0)
    assert Council(margin_sigmas=0.0).tick(reading, Conditions(), now=0.0).margin == 0.0
    with pytest.raises(ValueError):
        Council(margin_sigmas=-1.0)


def test_closer_moves_the_estimate_toward_the_drone_but_not_past_the_minimum():
    from follow_me.council import MIN_RANGE_M, closer
    from follow_me.fusion import Estimate

    moved = closer(Estimate(6.0, 8.0, 1.0), 5.0)  # 10 m away, at the same bearing
    assert moved.range == pytest.approx(5.0) and moved.bearing == pytest.approx(math.atan2(8.0, 6.0))
    assert closer(Estimate(3.0, 0.0, 1.0), 5.0).range == pytest.approx(MIN_RANGE_M)
    assert closer(Estimate(0.0, 0.0, 1.0), 5.0).range == pytest.approx(MIN_RANGE_M)


# The simulated camera (iteration 31), with the detector's measured recall (iteration 35).

ALWAYS = ((0.0, 1.0), (1e9, 1.0))  # a camera that sees the rider whenever they are in view


def test_the_camera_sees_the_rider_only_in_view_and_in_range():
    from follow_me.sim import Camera

    def seen(fixes):
        ticks = simulate(fixes, start=DroneState(0.0, 0.0, 0.0), camera=Camera(recall=ALWAYS, max_range_m=30.0),
                         council=Council(**P_ONLY))
        return any(r.source == "camera" for r in ticks[0].readings)

    assert seen(standing(0.0, 10.0, seconds=2.0))  # ahead
    assert not seen(standing(0.0, -10.0, seconds=2.0))  # behind
    assert not seen(standing(0.0, 40.0, seconds=2.0))  # beyond the range limit


def test_camera_readings_carry_camera_estimates_error_model():
    from follow_me.sim import Camera

    ticks = simulate(standing(0.0, 12.0, seconds=1.0), start=DroneState(0.0, 0.0, 0.0),
                     camera=Camera(recall=ALWAYS), council=Council(**P_ONLY))
    camera = next(r for r in ticks[0].readings if r.source == "camera")
    assert camera.estimate.variance == pytest.approx((0.15 * camera.estimate.range) ** 2)  # range error dominates


def test_recall_follows_the_measured_curve():
    from follow_me.sim import MEASURED_RECALL, recall_at

    assert recall_at(2.0) == MEASURED_RECALL[0][1]
    assert recall_at(48.0) == pytest.approx(0.46 + (0.64 - 0.46) * 0.5)
    assert recall_at(500.0) == MEASURED_RECALL[-1][1]
    assert all(r0 <= r1 for (_, r0), (_, r1) in zip(MEASURED_RECALL, MEASURED_RECALL[1:]))  # never falls with size


def test_the_camera_sees_as_often_as_its_recall_and_repeats_with_its_seed():
    from follow_me.sim import Camera

    fixes = standing(0.0, 10.0, seconds=150.0)
    start = DroneState(0.0, 0.0, 0.0)
    blind = simulate(fixes, start=start, camera=Camera(recall=((0.0, 0.0), (1e9, 0.0))))
    assert not any(r.source == "camera" for s in blind for r in s.readings)
    council = Council()
    half = summarize(simulate(fixes, council=council, start=start, camera=Camera(recall=((0.0, 0.5), (1e9, 0.5)))),
                     council, 0.5)["camera_share"]
    assert half == pytest.approx(0.5, abs=0.08)
    a = simulate(fixes, start=start, camera=Camera(seed=3))
    b = simulate(fixes, start=start, camera=Camera(seed=3))
    assert [s.drone for s in a] == [s.drone for s in b]


def test_a_camera_that_always_sees_bridges_a_gap_in_the_fixes():
    from follow_me.sim import Camera, example_track

    modes = {s.result.mode for s in simulate(example_track(), camera=Camera(recall=ALWAYS))}
    assert Mode.HOLD not in modes and Mode.RETURN_HOME_REQUESTED not in modes


def test_with_the_measured_recall_a_camera_helps_a_degraded_phone_follow_only_a_little():
    # At phone accuracy the margin keeps the drone 15 to 40 m back, where a person is
    # small on screen and seldom found, so the estimate stays uncertain.
    from follow_me.sim import Camera

    fixes = legs((150, 2.0, 0), accuracy=4.0)
    phone, both = simulate(fixes), simulate(fixes, camera=Camera())
    late = lambda ticks: statistics.median(s.distance for s in ticks if s.t >= 100)
    tracking = sum(s.result.mode is Mode.TRACKING for s in both) / len(both)
    assert 0.1 < tracking < 0.5
    assert late(both) < late(phone)


def test_cropping_around_the_estimate_breaks_the_trap():
    # Running the detector on a crop around where the council last placed the rider,
    # enlarged, with the recall measured on such crops (iteration 37). At 4 m/s with a
    # phone, that turns a lost follow into tracking. A camera with spare pixels to zoom
    # 2x into does about as well.
    from follow_me.sim import INPUT_FRAME_PX, Camera

    fixes = legs((150, 4.0, 0), accuracy=4.0)
    share = lambda ticks: sum(s.result.mode is Mode.TRACKING for s in ticks) / len(ticks)
    plain = simulate(fixes, camera=Camera())
    cropped = simulate(fixes, camera=Camera(crop=True))
    zoomed = simulate(fixes, camera=Camera(frame_px=2 * INPUT_FRAME_PX))
    assert share(plain) < 0.15 < 0.5 < min(share(cropped), share(zoomed))
    assert statistics.median(s.distance for s in cropped if s.t >= 100) < 25.0


def test_a_crop_holds_the_rider_only_if_centred_near_them_and_they_fit():
    from follow_me.sim import crop_holds

    council = Council()
    drone = DroneState(0.0, 0.0, 0.0)  # facing north
    assert crop_holds(council, drone, (0.0, 30.0), 30.0, 0.0)  # expected where they are
    assert crop_holds(council, drone, (2.0, 30.0), 30.0, 0.0)  # a little off
    assert not crop_holds(council, drone, (20.0, 30.0), 30.0, 0.0)  # far off to the side
    assert not crop_holds(council, drone, (0.0, 3.0), 3.0, 0.0)  # close: the crop would be the whole frame
    assert crop_holds(council, drone, (0.0, 30.0), 6.0, 0.0)  # really at 6 m: a quarter of the frame, fits
    assert not crop_holds(council, drone, (0.0, 30.0), 3.5, 0.0)  # really at 3.5 m: 43% of the frame, does not fit


def test_with_a_camera_noisy_fixes_still_never_bring_the_drone_too_close():
    from follow_me.sim import Camera

    near, _ = follow_band(Council())
    fixes = [RiderFix(float(k), 0.0, 20.0, 3.0) for k in range(121)]
    for seed in range(3):
        ticks = simulate(fixes, noise_m=3.0, seed=seed, camera=Camera(seed=seed))
        assert min(s.distance for s in ticks if s.t >= 10) > near


def test_trace_track_emits_range_sensor_and_camera_settings_only_when_set():
    from follow_me.sim import Camera, RangeSensor

    fixes = moving(3.0, seconds=20.0)
    plain = trace_track(fixes)
    assert "camera" not in plain["settings"] and "range_sensor" not in plain["settings"]
    cam = trace_track(fixes, camera=Camera())
    assert cam["settings"]["camera"] == {"simulated": True}
    assert "range_sensor" not in cam["settings"]
    rs = trace_track(fixes, range_sensor=RangeSensor(ble=True, tof=False, ble_noise_db=1.23456, seed=7))
    assert "camera" not in rs["settings"]
    assert rs["settings"]["range_sensor"] == {
        "ble": True, "tof": False, "ble_noise_db": 1.235, "tof_noise_m": 0.0, "seed": 7, "synthetic": True,
    }


def test_trace_track_defaults_and_plain_camera_keep_exact_settings_keys():
    from follow_me.sim import Camera

    fixes = moving(3.0, seconds=20.0)
    plain = trace_track(fixes)
    for key in ("camera", "range_sensor", "gnss_noise", "gnss_bias_en"):
        assert key not in plain["settings"]
    assert trace_track(fixes, gnss_bias_en=(-0.0, 0.0), noise_m=0.0, seed=0) == plain
    cam = trace_track(fixes, camera=Camera())
    assert cam["settings"]["camera"] == {"simulated": True}
    assert "crop" not in cam["settings"]["camera"]


def test_trace_track_forwards_crop_noise_seed_and_bias_settings():
    from follow_me.sim import Camera, RangeSensor

    fixes = moving(3.0, seconds=20.0)
    cropped = trace_track(fixes, camera=Camera(crop=True))
    assert cropped["settings"]["camera"] == {"simulated": True, "crop": True}

    noisy_a = trace_track(fixes, noise_m=2.5, seed=7)
    noisy_b = trace_track(fixes, noise_m=2.5, seed=7)
    noisy_c = trace_track(fixes, noise_m=2.5, seed=8)
    assert noisy_a["settings"]["gnss_noise"] == {"sigma_m": 2.5, "seed": 7, "synthetic": True}
    assert noisy_a == noisy_b
    assert noisy_a["ticks"] != noisy_c["ticks"]
    assert noisy_c["settings"]["gnss_noise"] == {"sigma_m": 2.5, "seed": 8, "synthetic": True}

    biased = trace_track(fixes, gnss_bias_en=(-4.0, 2.5))
    assert biased["settings"]["gnss_bias_en"] == [-4.0, 2.5]
    assert biased["ticks"][0]["readings"] != trace_track(fixes)["ticks"][0]["readings"]
    neg_zero = trace_track(fixes, gnss_bias_en=(-4.0, -0.0))
    assert neg_zero["settings"]["gnss_bias_en"] == [-4.0, 0.0]
    assert "-0.0" not in json.dumps(neg_zero["settings"]["gnss_bias_en"])

    standing_fixes = standing(0.0, 10.0, seconds=20.0, accuracy=1.0)
    biased_ble = trace_track(
        standing_fixes,
        gnss_bias_en=(-15.0, 0.0),
        range_sensor=RangeSensor(ble=True, tof=False),
    )
    assert biased_ble["settings"]["gnss_bias_en"] == [-15.0, 0.0]
    inconsistent = [
        t["range_check"]
        for t in biased_ble["ticks"]
        if "range_check" in t and t["range_check"]["consistent"] is False
    ]
    assert inconsistent
    assert any(rc["variance_scale"] > 1.0 for rc in inconsistent)


@pytest.mark.parametrize("kwargs, match", [
    ({"dt": True}, "dt"),
    ({"dt": float("nan")}, "dt"),
    ({"dt": float("inf")}, "dt"),
    ({"dt": float("-inf")}, "dt"),
    ({"dt": 10**400}, "dt"),
    ({"noise_m": float("nan")}, "noise_m"),
    ({"noise_m": float("inf")}, "noise_m"),
    ({"noise_m": float("-inf")}, "noise_m"),
    ({"noise_m": True}, "noise_m"),
    ({"noise_m": -0.1}, "noise_m"),
    ({"noise_m": 10**400}, "noise_m"),
    ({"noise_m": "1.0"}, "noise_m"),
    ({"seed": True}, "seed"),
    ({"seed": False}, "seed"),
    ({"seed": 1.5}, "seed"),
    ({"seed": "7"}, "seed"),
    ({"gnss_bias_en": (True, 0.0)}, "gnss_bias_en"),
    ({"gnss_bias_en": (0.0, False)}, "gnss_bias_en"),
    ({"gnss_bias_en": (float("nan"), 0.0)}, "gnss_bias_en"),
    ({"gnss_bias_en": (0.0, float("inf"))}, "gnss_bias_en"),
    ({"gnss_bias_en": (10**400, 0.0)}, "gnss_bias_en"),
    ({"gnss_bias_en": (1.0,)}, "gnss_bias_en"),
    ({"gnss_bias_en": "12"}, "gnss_bias_en"),
])
def test_simulate_rejects_nonfinite_or_bool_noise_seed_and_bias(kwargs, match):
    fixes = moving(3.0, seconds=5.0)
    with pytest.raises(ValueError, match=match):
        simulate(fixes, **kwargs)


def test_trace_track_preserves_submillimeter_nonzero_disturbance():
    fixes = moving(3.0, seconds=5.0)
    tr = trace_track(fixes, noise_m=0.0001, seed=3, gnss_bias_en=(0.0001, -0.0002))
    assert tr["settings"]["gnss_noise"] == {"sigma_m": 0.0001, "seed": 3, "synthetic": True}
    assert tr["settings"]["gnss_bias_en"] == [0.0001, -0.0002]


def test_detector_profiles_and_camera_for_profile_behavior():
    from follow_me.sim import DETECTOR_PROFILES, Camera, DetectorProfile

    assert set(DETECTOR_PROFILES) == {
        "yolox_nano", "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320",
    }
    for name, prof in DETECTOR_PROFILES.items():
        assert isinstance(prof, DetectorProfile)
        assert prof.name == name
        assert len(prof.recall) == 10
        assert prof.license in ("Apache-2.0", "BSD-3-Clause")

    # Default Camera() omits detector_profile and preserves exact settings keys.
    fixes = moving(3.0, seconds=10.0)
    default_cam = trace_track(fixes, camera=Camera())
    assert default_cam["settings"]["camera"] == {"simulated": True}
    assert "detector" not in default_cam["settings"]["camera"]

    # Named profiles emit settings.camera.detector and support kwargs like seed.
    tiny_crop = Camera.for_profile("yolox_tiny", crop=True, seed=9)
    assert tiny_crop.detector_profile == "yolox_tiny"
    assert tiny_crop.crop is True
    assert tiny_crop.seed == 9
    tr_tiny = trace_track(fixes, camera=tiny_crop)
    assert tr_tiny["settings"]["camera"] == {"simulated": True, "crop": True, "detector": "yolox_tiny"}

    int8_crop = Camera.for_profile("yolox_tiny_int8", crop=True)
    assert int8_crop.detector_profile == "yolox_tiny_int8"
    assert int8_crop.crop is True
    tr_int8 = trace_track(fixes, camera=int8_crop)
    assert tr_int8["settings"]["camera"] == {"simulated": True, "crop": True, "detector": "yolox_tiny_int8"}

    # At 25 m standing separation (frozen drone), YOLOX-S 640 sees the rider far more often than SSDLite320.
    far_fixes = standing(0.0, 25.0, seconds=120.0)
    start = DroneState(0.0, 0.0, 0.0)
    frozen = Limits(max_speed_mps=0.0)
    c_s = Council(**P_ONLY)
    c_ssd = Council(**P_ONLY)
    s_share = summarize(
        simulate(far_fixes, council=c_s, limits=frozen, start=start, camera=Camera.for_profile("yolox_s", seed=1)),
        c_s, 0.5,
    )["camera_share"]
    ssd_share = summarize(
        simulate(far_fixes, council=c_ssd, limits=frozen, start=start, camera=Camera.for_profile("ssdlite320", seed=1)),
        c_ssd, 0.5,
    )["camera_share"]
    assert s_share > ssd_share + 0.35


def test_camera_for_profile_and_post_init_reject_invalid_profiles_and_unsupported_crop():
    from follow_me.sim import Camera

    class _StrSub(str):
        pass

    for bad_name in ("", "unknown", "yolov8n", 123, True, _StrSub("yolox_nano")):
        with pytest.raises(ValueError, match="unknown detector profile"):
            Camera.for_profile(bad_name)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="unknown detector_profile"):
            Camera(detector_profile=bad_name)  # type: ignore[arg-type]

    for bad_crop in (1, "yes", None):
        with pytest.raises(ValueError, match="crop must be a boolean"):
            Camera.for_profile("yolox_nano", crop=bad_crop)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="crop must be a boolean"):
            Camera(crop=bad_crop)  # type: ignore[arg-type]

    for whole_only in ("ssdlite320",):
        with pytest.raises(ValueError, match="no measured crop_recall"):
            Camera.for_profile(whole_only, crop=True)
        with pytest.raises(ValueError, match="no measured crop_recall"):
            Camera(crop=True, detector_profile=whole_only)

    # Direct Camera(detector_profile=...) with mismatched default recall curves must fail loudly,
    # while dataclasses.replace on Camera.for_profile(...) with matching curves remains valid.
    import dataclasses
    for profile_name in ("yolox_nano", "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320"):
        with pytest.raises(ValueError, match="requires matching recall/crop_recall curves"):
            Camera(detector_profile=profile_name)
    replaced = dataclasses.replace(Camera.for_profile("yolox_s"), crop=True, seed=5)
    assert replaced.detector_profile == "yolox_s"
    assert replaced.crop is True
    assert replaced.seed == 5

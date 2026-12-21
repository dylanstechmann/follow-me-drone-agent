"""The rider's motion estimate: a constant-velocity Kalman filter in the drone's local frame."""

import math
import random

import pytest

from follow_me.companion import offset_estimate
from follow_me.context import Conditions
from follow_me.council import Council
from follow_me.fusion import Estimate, Reading
from follow_me.motion import Pose, RiderTracker, to_body, to_local


def seen_from(pose, east, north, variance=1.0):
    """The rider at a local east, north position, as the drone at `pose` would estimate it."""
    est = offset_estimate(east - pose.east, north - pose.north, math.sqrt(variance), pose.heading_deg, heading_sigma_rad=1e-9)
    return Estimate(est.x, est.y, variance)


def test_frames_turn_the_right_way():
    facing_east = Pose(10.0, 5.0, 90.0)
    assert to_local(facing_east, Estimate(3.0, 0.0, 1.0)) == pytest.approx((13.0, 5.0))
    assert to_local(facing_east, Estimate(0.0, 2.0, 1.0)) == pytest.approx((10.0, 7.0))  # left of east is north
    assert to_body(facing_east, 3.0, 0.0) == pytest.approx((3.0, 0.0))
    assert to_body(Pose(0.0, 0.0, 0.0), 3.0, 0.0) == pytest.approx((0.0, -3.0))  # east is on the right facing north


def test_rider_speed_converges_from_a_still_drone():
    tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
    for t in range(21):
        motion = tracker.step(float(t), drone, seen_from(drone, 0.0, 10.0 + 3.0 * t))
    assert motion.forward_mps == pytest.approx(3.0, abs=0.1)
    assert motion.left_mps == pytest.approx(0.0, abs=0.1)
    assert motion.sigma_mps < 0.5 * 5.0  # well below the 5 m/s it starts with


def test_the_drones_own_motion_is_taken_out():
    # The drone flies 5 m behind the rider at the rider's speed, so every estimate says
    # "5 m ahead"; the rider is still moving at 3 m/s over the ground.
    tracker = RiderTracker()
    for t in range(21):
        drone = Pose(0.0, 3.0 * t - 5.0, 0.0)
        motion = tracker.step(float(t), drone, seen_from(drone, 0.0, 3.0 * t))
    assert motion.forward_mps == pytest.approx(3.0, abs=0.1)


def test_a_spinning_drone_does_not_make_a_still_rider_move():
    tracker = RiderTracker()
    for k in range(41):
        drone = Pose(0.0, 0.0, 12.0 * k)  # 24 degrees a second, at 2 ticks a second
        motion = tracker.step(k * 0.5, drone, seen_from(drone, 4.0, 6.0))
    assert motion.speed_mps == pytest.approx(0.0, abs=0.05)


def test_noisier_estimates_leave_a_less_certain_speed():
    rng = random.Random(1)

    def final_sigma(noise):
        tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
        for t in range(30):
            motion = tracker.step(float(t), drone, seen_from(
                drone, rng.gauss(0.0, noise), 10.0 + rng.gauss(0.0, noise), variance=noise**2))
        return motion.sigma_mps

    assert final_sigma(4.0) > 1.5 * final_sigma(0.5)


def test_the_same_measurement_seen_again_adds_nothing():
    tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
    for t in range(10):
        first = tracker.step(float(t), drone, seen_from(drone, 0.0, 3.0 * t))
    again = tracker.step(9.5, drone, seen_from(drone, 0.0, 27.0), measured_at=9.0)
    assert (again.forward_mps, again.left_mps) == (first.forward_mps, first.left_mps)
    assert again.sigma_mps > first.sigma_mps  # half a second older


def test_a_one_hertz_fix_on_a_two_hertz_loop_gives_a_steady_speed():
    # Without ages, every repeated fix would look like the rider stopping.
    tracker, speeds = RiderTracker(), []
    for k in range(60):
        t = k * 0.5
        fix_t = math.floor(t)
        drone = Pose(0.0, 0.0, 0.0)
        motion = tracker.step(t, drone, seen_from(drone, 0.0, 3.0 * fix_t), measured_at=float(fix_t))
        speeds.append(motion.forward_mps)
    assert max(speeds[-20:]) - min(speeds[-20:]) < 0.05
    assert speeds[-1] == pytest.approx(3.0, abs=0.1)


def test_nothing_before_the_first_estimate_and_nothing_after_a_long_gap():
    tracker, drone = RiderTracker(max_gap_s=5.0), Pose(0.0, 0.0, 0.0)
    assert tracker.step(0.0, drone, None) is None
    for t in range(1, 11):
        motion = tracker.step(float(t), drone, seen_from(drone, 0.0, 3.0 * t))
    assert tracker.step(13.0, drone, None) is not None  # 3 s without an estimate: still predicting
    assert tracker.step(16.0, drone, None) is None  # 6 s: stale
    fresh = tracker.step(17.0, drone, seen_from(drone, 0.0, 50.0))
    assert fresh.speed_mps == 0.0 and fresh.sigma_mps == pytest.approx(5.0)  # started afresh


def test_tick_times_must_not_go_backwards():
    tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
    tracker.step(5.0, drone, None)
    with pytest.raises(ValueError, match="backwards"):
        tracker.step(4.0, drone, None)


def test_bad_settings_are_refused():
    with pytest.raises(ValueError):
        RiderTracker(accel_sigma_mps2=0.0)


def test_council_estimates_motion_only_when_given_the_drones_pose():
    reading = [Reading("tag_gnss", Estimate(10.0, 0.0, 1.0))]
    assert Council().tick(reading, Conditions(), now=0.0).motion is None
    council = Council()
    council.tick(reading, Conditions(), now=0.0, pose=Pose(0.0, 0.0, 0.0))
    assert council.tick(reading, Conditions(), now=0.5, pose=Pose(0.0, 0.0, 0.0)).motion is not None


def test_forward_feed_is_the_speed_along_the_nose_shrunk_by_its_uncertainty():
    from follow_me.council import forward_feed
    from follow_me.motion import Motion

    assert forward_feed(None, 10.0) == 0.0
    assert forward_feed(Motion(0.0, 0.0, 1.0), 10.0) == 0.0
    assert forward_feed(Motion(4.0, 0.0, 0.0), 10.0) == pytest.approx(0.4)
    assert forward_feed(Motion(4.0, 0.0, 4.0), 10.0) == pytest.approx(0.2)  # as uncertain as it is fast: half
    assert forward_feed(Motion(0.3, 0.0, 3.0), 10.0) < 0.001  # noise around standing still


def test_without_a_pose_the_commands_are_as_before():
    readings = [Reading("tag_gnss", Estimate(15.0, 2.0, 1.0))]
    for t in (0.0, 0.5, 1.0):
        new = Council().tick(readings, Conditions(), now=t)
        old = Council(feed_forward=False).tick(readings, Conditions(), now=t)
        assert new.command == old.command and new.feed == 0.0


def test_predicted_estimate_is_accurate_and_read_only():
    tracker = RiderTracker(max_gap_s=5.0)
    drone = Pose(0.0, 0.0, 0.0)
    assert tracker.predicted_estimate(0.0, drone) is None

    for t in range(15):
        tracker.step(float(t), drone, seen_from(drone, 2.0 * t, 10.0 + 3.0 * t, variance=1.0))

    # Snapshot internal filter state before read-only predictions.
    before_axes = [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in tracker._axes]
    before_meta = (tracker._now, tracker._measured)

    # Predict 1.0 s ahead at a rotated drone pose facing east (90 deg).
    rotated_drone = Pose(10.0, 20.0, 90.0)
    pred_now = tracker.predicted_estimate(14.0, rotated_drone)
    pred_later = tracker.predicted_estimate(15.0, rotated_drone)
    assert pred_now is not None and pred_later is not None

    # Expected rider at t=15: east=30, north=55 -> relative to drone(10, 20): de=20, dn=35.
    # Facing east: forward=de=20, left=dn=35.
    assert pred_later.x == pytest.approx(20.0, abs=0.4)
    assert pred_later.y == pytest.approx(35.0, abs=0.4)
    assert pred_later.variance > pred_now.variance

    # Internal state must be completely untouched.
    after_axes = [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in tracker._axes]
    assert after_axes == before_axes
    assert (tracker._now, tracker._measured) == before_meta

    # Beyond max_gap_s returns None; non-finite or earlier timestamps raise ValueError.
    assert tracker.predicted_estimate(20.0, drone) is None
    with pytest.raises(ValueError, match="finite"):
        tracker.predicted_estimate(float("nan"), drone)
    with pytest.raises(ValueError, match="precede"):
        tracker.predicted_estimate(13.0, drone)


def test_follow_filtered_reduces_noisy_gnss_path_jitter():
    from follow_me.replay import trace_settings
    from follow_me.sim import RiderFix, simulate

    fixes = [RiderFix(float(k), 0.0, 20.0, 3.0) for k in range(121)]

    def path_len(ticks):
        return sum(
            math.hypot(b.drone.east - a.drone.east, b.drone.north - a.drone.north)
            for a, b in zip(ticks, ticks[1:])
        )

    raw_council = Council()
    filt_council = Council(follow_filtered=True)
    assert "follow_filtered" not in trace_settings(raw_council)
    assert trace_settings(filt_council)["follow_filtered"] is True

    raw_ticks = simulate(fixes, council=Council(), noise_m=3.0, seed=1)
    filt_ticks = simulate(fixes, council=Council(follow_filtered=True), noise_m=3.0, seed=1)
    assert path_len(filt_ticks) < path_len(raw_ticks)
    assert min(s.distance for s in filt_ticks if s.t >= 10.0) >= 4.0


def test_close_approach_camera_gate_blocks_forward_without_camera_and_allows_backoff():
    from follow_me.replay import trace_settings

    with pytest.raises(ValueError, match="close_approach_camera_gate_m"):
        Council(close_approach_camera_gate_m=0.0)
    with pytest.raises(ValueError, match="close_approach_camera_gate_m"):
        Council(close_approach_camera_gate_m=-2.0)

    gated = Council(margin_sigmas=0.0, close_approach_camera_gate_m=8.0)
    assert trace_settings(gated)["close_approach_camera_gate_m"] == 8.0
    assert "close_approach_camera_gate_m" not in trace_settings(Council())

    # Inside gate (7 m, outside follow band far edge 5.05 m so controller wants forward > 0)
    # with GNSS only: forward approach is blocked, yaw still works to point camera at rider.
    gnss_only = [Reading("phone_gnss", Estimate(7.0, 1.5, 1.0))]
    blocked = gated.tick(gnss_only, Conditions(), now=0.0)
    assert blocked.command.forward == 0.0
    assert blocked.command.yaw != 0.0

    # With a kept camera reading agreeing at (7.0, 1.5): gate opens and forward approach works.
    with_cam = [
        Reading("phone_gnss", Estimate(7.0, 1.5, 1.0)),
        Reading("camera", Estimate(7.0, 1.5, 1.0)),
    ]
    opened = gated.tick(with_cam, Conditions(), now=0.5)
    assert opened.command.forward > 0.0

    # If too close (2.0 m) without camera, backing away (forward < 0) is NEVER blocked.
    too_close = [Reading("phone_gnss", Estimate(2.0, 0.0, 1.0))]
    backoff = gated.tick(too_close, Conditions(), now=1.0)
    assert backoff.command.forward < 0.0

    # With follow_filtered=True, Kalman overshoot above gate must NOT bypass close-approach gate
    # when the raw fused estimate is already inside close_approach_camera_gate_m.
    filt_gated = Council(
        margin_sigmas=0.0,
        feed_forward=False,
        follow_filtered=True,
        close_approach_camera_gate_m=8.0,
    )
    p0 = Pose(0.0, 0.0, 0.0)
    for t in range(5):
        filt_gated.tick([Reading("phone_gnss", Estimate(8.0 + 1.5 * t, 0.0, 1.0))], Conditions(), now=float(t), pose=p0)
    bypass_attempt = filt_gated.tick(
        [Reading("phone_gnss", Estimate(7.5, 0.0, 1.0))],
        Conditions(),
        now=5.0,
        pose=p0,
    )
    assert filt_gated.tracker.predicted_estimate(5.0, p0).range > 8.0
    assert bypass_attempt.estimate.range == pytest.approx(7.5)
    assert bypass_attempt.command.forward == 0.0


def test_follow_filtered_recovers_after_sudden_stop_and_u_turn():
    from follow_me.sim import DroneState, RiderFix, simulate

    # Rider runs north at 5 m/s then stops abruptly at t=20; filtered controller must back off cleanly.
    stop_fixes = []
    y = 10.0
    for t in range(41):
        stop_fixes.append(RiderFix(float(t), 0.0, y, 1.0))
        if t < 20:
            y += 5.0
    stop_ticks = simulate(stop_fixes, council=Council(follow_filtered=True), start=DroneState(0.0, 0.0, 0.0))
    assert min(s.distance for s in stop_ticks) > 3.5
    assert stop_ticks[-1].distance > 6.0

    # Rider runs north at 5 m/s then reverses 180 deg south at t=20; drone backs away without collision.
    uturn_fixes = []
    y = 10.0
    for t in range(41):
        uturn_fixes.append(RiderFix(float(t), 0.0, y, 1.0))
        y += 5.0 if t < 20 else -5.0
    raw_u = simulate(uturn_fixes, council=Council(), start=DroneState(0.0, 0.0, 0.0))
    flt_u = simulate(uturn_fixes, council=Council(follow_filtered=True), start=DroneState(0.0, 0.0, 0.0))
    assert min(s.distance for s in flt_u) >= min(s.distance for s in raw_u) - 0.1


def test_camera_false_positive_bystander_injection_is_opt_in_and_rejected_by_fusion():
    from follow_me.sim import Camera, DroneState, RiderFix, simulate

    with pytest.raises(ValueError, match="false_positive_rate"):
        Camera(false_positive_rate=1.5)
    with pytest.raises(ValueError, match="false_positive_offset_m"):
        Camera(false_positive_offset_m=(float("nan"), 0.0))

    # Two consenting companion tracks agree on rider at (0, 12); injected synthetic bystander
    # camera false-positive laterally offset by (4, 9) must be rejected by the fusion gate.
    fixes = [RiderFix(float(t), 0.0, 12.0, 1.0) for t in range(21)]
    start = DroneState(0.0, 0.0, 0.0)
    cam = Camera(false_positive_rate=1.0, false_positive_offset_m=(4.0, 9.0), seed=7)
    ticks = simulate(fixes, second=fixes, start=start, camera=cam)

    cam_statuses = [
        state
        for tick in ticks
        for r, state in zip(tick.readings, tick.result.fusion.status)
        if r.source == "camera"
    ]
    assert len(cam_statuses) == len(ticks)  # bystander false positives were injected every tick
    assert all(s == "rejected" for s in cam_statuses)
    # Drone stays aligned with the consenting rider along east ~= 0 (does not chase bystander at +y).
    assert abs(ticks[-1].drone.east) < 1.0


@pytest.mark.parametrize("east, north, heading", [
    (float("nan"), 0.0, 0.0),
    (0.0, float("inf"), 0.0),
    (0.0, 0.0, float("-inf")),
    (True, 0.0, 0.0),
    (0.0, False, 0.0),
    (0.0, 0.0, True),
])
def test_pose_rejects_invalid_values(east, north, heading):
    with pytest.raises(ValueError):
        Pose(east, north, heading)


@pytest.mark.parametrize("fwd, left, sigma", [
    (float("nan"), 0.0, 1.0),
    (0.0, float("inf"), 1.0),
    (0.0, 0.0, -0.1),
    (0.0, 0.0, float("nan")),
    (0.0, 0.0, float("inf")),
    (True, 0.0, 1.0),
    (0.0, 0.0, True),
])
def test_motion_rejects_invalid_values(fwd, left, sigma):
    from follow_me.motion import Motion

    with pytest.raises(ValueError):
        Motion(fwd, left, sigma)


@pytest.mark.parametrize("kwargs", [
    {"accel_sigma_mps2": float("nan")},
    {"accel_sigma_mps2": float("inf")},
    {"accel_sigma_mps2": True},
    {"accel_sigma_mps2": 1e200},
    {"max_gap_s": 0.0},
    {"max_gap_s": float("nan")},
    {"max_gap_s": float("inf")},
    {"max_gap_s": True},
    {"initial_speed_sigma_mps": 0.0},
    {"initial_speed_sigma_mps": float("nan")},
    {"initial_speed_sigma_mps": True},
    {"initial_speed_sigma_mps": 1e200},
])
def test_rider_tracker_rejects_nonfinite_bool_or_overflowing_settings(kwargs):
    with pytest.raises(ValueError):
        RiderTracker(**kwargs)


@pytest.mark.parametrize("bad_t", [float("nan"), float("inf"), float("-inf"), True, False, 10**400])
def test_rider_tracker_step_rejects_invalid_now_and_measured_at_without_mutating_state(bad_t):
    tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
    est = seen_from(drone, 0.0, 10.0)
    tracker.step(10.0, drone, est)
    before_now = tracker._now
    before_measured = tracker._measured
    with pytest.raises(ValueError):
        tracker.step(bad_t, drone, est)
    assert tracker._now == before_now and tracker._measured == before_measured
    with pytest.raises(ValueError):
        tracker.step(11.0, drone, est, measured_at=bad_t)
    assert tracker._now == before_now and tracker._measured == before_measured
    # Also reject invalid measured_at even when estimate is None without mutating _now.
    with pytest.raises(ValueError):
        tracker.step(11.0, drone, None, measured_at=bad_t)
    assert tracker._now == before_now and tracker._measured == before_measured


def test_rider_tracker_clamps_nonnegative_variance_before_sqrt():
    tracker, drone = RiderTracker(), Pose(0.0, 0.0, 0.0)
    tracker.step(1.0, drone, seen_from(drone, 0.0, 10.0))
    # Simulate tiny negative numerical drift in p11 and future measured_at > now.
    tracker._axes[0].p11 = -1e-18
    tracker._axes[1].p11 = -1e-18
    motion = tracker.step(1.0, drone, None)
    assert motion is not None
    assert motion.sigma_mps >= 0.0 and math.isfinite(motion.sigma_mps)


@pytest.mark.parametrize("kwargs", [
    {"hfov_rad": 0.0},
    {"hfov_rad": math.pi},
    {"hfov_rad": float("nan")},
    {"hfov_rad": True},
    {"vfov_rad": 0.0},
    {"vfov_rad": math.pi},
    {"vfov_rad": float("inf")},
    {"vfov_rad": False},
    {"speed_scale_mps": 0.0},
    {"speed_scale_mps": float("nan")},
    {"speed_scale_mps": float("inf")},
    {"speed_scale_mps": True},
    {"margin_sigmas": -0.5},
    {"margin_sigmas": float("nan")},
    {"margin_sigmas": float("inf")},
    {"margin_sigmas": True},
])
def test_council_rejects_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        Council(**kwargs)


def test_council_closer_and_forward_feed_reject_invalid_inputs():
    from follow_me.council import closer, forward_feed
    from follow_me.motion import Motion

    for bad_margin in (-0.1, float("nan"), float("inf"), True, False):
        with pytest.raises(ValueError):
            closer(Estimate(10.0, 0.0, 1.0), bad_margin)
    for bad_scale in (0.0, -5.0, float("nan"), float("inf"), True, False):
        with pytest.raises(ValueError):
            forward_feed(Motion(2.0, 0.0, 0.5), bad_scale)
        with pytest.raises(ValueError):
            forward_feed(None, bad_scale)


def test_to_local_and_to_body_reject_overflowing_outputs():
    with pytest.raises(ValueError, match="finite"):
        to_local(Pose(1e308, 0.0, 90.0), Estimate(1e308, 0.0, 1.0))
    with pytest.raises(ValueError, match="finite"):
        to_body(Pose(0.0, 0.0, 45.0), 1.5e308, 1.5e308)


def test_rider_tracker_step_and_predicted_estimate_reject_overflow_atomically():
    # Huge max_gap_s + huge dt triggers dt**3 OverflowError unless guarded; state must stay untouched.
    tracker = RiderTracker(max_gap_s=1e200)
    drone = Pose(0.0, 0.0, 0.0)
    tracker.step(0.0, drone, Estimate(10.0, 0.0, 1.0))
    before_axes = [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in tracker._axes]
    before_meta = (tracker._now, tracker._measured)

    with pytest.raises(ValueError):
        tracker.step(1e150, drone, Estimate(10.0, 0.0, 1.0))
    assert [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in tracker._axes] == before_axes
    assert (tracker._now, tracker._measured) == before_meta

    with pytest.raises(ValueError):
        tracker.predicted_estimate(1e150, drone)
    assert [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in tracker._axes] == before_axes
    assert (tracker._now, tracker._measured) == before_meta

    # Innovation variance overflow (p00 + r -> inf) must raise ValueError without mutating state.
    t2 = RiderTracker(max_gap_s=10.0)
    t2.step(0.0, drone, Estimate(10.0, 0.0, 1e308))
    b2_axes = [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in t2._axes]
    b2_meta = (t2._now, t2._measured)
    with pytest.raises(ValueError):
        t2.step(1.0, drone, Estimate(10.0, 0.0, 1e308))
    assert [(a.pos, a.vel, a.p00, a.p01, a.p11) for a in t2._axes] == b2_axes
    assert (t2._now, t2._measured) == b2_meta


def test_rider_tracker_tiny_measurement_variance_avoids_zero_p00_cancellation():
    tracker = RiderTracker()
    drone = Pose(0.0, 0.0, 0.0)
    tracker.step(0.0, drone, Estimate(10.0, 0.0, 1.0))
    tracker.step(1.0, drone, Estimate(10.0, 0.0, 1e-20))
    pred = tracker.predicted_estimate(1.0, drone)
    assert pred is not None
    assert pred.variance > 0.0 and math.isfinite(pred.variance)


def test_rider_tracker_update_enforces_psd_covariance_under_ill_conditioned_cancellation():
    tracker = RiderTracker(accel_sigma_mps2=1e-10, max_gap_s=5.0, initial_speed_sigma_mps=1.0)
    drone = Pose(0.0, 0.0, 0.0)
    dt = 1.0 + 21 * 2.0**-31
    tracker.step(0.0, drone, Estimate(10.0, 0.0, 1e-20))
    tracker.step(dt, drone, Estimate(10.0, 0.0, 1e-20))
    for axis in tracker._axes:
        assert axis.p11 >= 0.0
        assert abs(axis.p01) <= math.sqrt(axis.p00) * math.sqrt(axis.p11) + 1e-18
    pred1 = tracker.predicted_estimate(dt + 1.0, drone)
    assert pred1 is not None and pred1.variance > 0.0 and math.isfinite(pred1.variance)
    tracker.step(dt + 1.0, drone, Estimate(10.0, 0.0, 1.0))
    pred2 = tracker.predicted_estimate(dt + 1.0, drone)
    assert pred2 is not None and pred2.variance > 0.0 and math.isfinite(pred2.variance)


def test_council_forward_feed_and_closer_handle_subnormal_and_tiny_values():
    from follow_me.council import MIN_RANGE_M, closer, forward_feed
    from follow_me.motion import Motion

    tiny_feed = forward_feed(Motion(1e-200, 0.0, 0.0), 10.0)
    assert math.isfinite(tiny_feed) and tiny_feed == pytest.approx(1e-201)
    assert forward_feed(Motion(1e120, 0.0, 1e120), 1e120) == pytest.approx(0.5)
    assert forward_feed(Motion(1e-120, 0.0, 1e-120), 1e-120) == pytest.approx(0.5)
    assert forward_feed(Motion(1e200, 0.0, 1e250), 1e-200) == pytest.approx(1e300)
    assert forward_feed(Motion(1.0, 0.0, 0.0), 1e-309) == 0.0

    subnormal_closer = closer(Estimate(1e-310, 0.0, 1.0), 0.0)
    assert subnormal_closer.x == pytest.approx(MIN_RANGE_M)
    assert subnormal_closer.y == pytest.approx(0.0)
    assert subnormal_closer.variance == 1.0

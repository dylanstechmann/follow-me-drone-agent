import math

import pytest

from follow_me.controller import Command, Detection, FollowController, _clamp, altitude_hold_climb


def test_centered_and_at_distance_gives_no_command():
    ctrl = FollowController()
    cmd = ctrl.update(Detection(cx=0.5, cy=0.5, height=0.35))
    assert cmd == Command(0.0, 0.0, 0.0)


def test_person_right_of_center_yaws_right():
    cmd = FollowController().update(Detection(cx=0.8, cy=0.5, height=0.35))
    assert cmd.yaw > 0
    assert cmd.forward == 0.0


def test_person_left_of_center_yaws_left():
    cmd = FollowController().update(Detection(cx=0.2, cy=0.5, height=0.35))
    assert cmd.yaw < 0


def test_small_box_means_too_far_so_approach():
    cmd = FollowController().update(Detection(cx=0.5, cy=0.5, height=0.1))
    assert cmd.forward > 0


def test_large_box_means_too_close_so_back_off():
    cmd = FollowController().update(Detection(cx=0.5, cy=0.5, height=0.8))
    assert cmd.forward < 0


def test_person_low_in_frame_descends_to_recenter():
    # Person low in frame means the drone is too high relative to them: descend.
    cmd = FollowController().update(Detection(cx=0.5, cy=0.9, height=0.35))
    assert cmd.climb < 0


def test_person_high_in_frame_climbs_to_recenter():
    cmd = FollowController().update(Detection(cx=0.5, cy=0.1, height=0.35))
    assert cmd.climb > 0


def test_deadband_suppresses_jitter():
    ctrl = FollowController(deadband=0.05)
    cmd = ctrl.update(Detection(cx=0.52, cy=0.52, height=0.36))
    assert cmd == Command(0.0, 0.0, 0.0)


def test_commands_are_clamped():
    cmd = FollowController(gain=100.0).update(Detection(cx=1.0, cy=0.0, height=0.0))
    assert -1.0 <= cmd.yaw <= 1.0
    assert -1.0 <= cmd.forward <= 1.0
    assert -1.0 <= cmd.climb <= 1.0


def test_brief_loss_stops_the_drone():
    ctrl = FollowController(lost_frames_before_stop=3)
    assert ctrl.update(None) == Command(0.0, 0.0, 0.0)
    assert ctrl.update(None) == Command(0.0, 0.0, 0.0)


def test_detection_resets_loss_counter():
    ctrl = FollowController(lost_frames_before_stop=2)
    ctrl.update(None)
    ctrl.update(Detection(cx=0.5, cy=0.5, height=0.35))
    assert ctrl._lost_frames == 0


@pytest.mark.parametrize("cx", [0.0, 0.25, 0.75, 1.0])
def test_yaw_sign_is_antisymmetric_about_center(cx):
    left = FollowController().update(Detection(cx=cx, cy=0.5, height=0.35)).yaw
    mirror = FollowController().update(Detection(cx=1 - cx, cy=0.5, height=0.35)).yaw
    assert left == pytest.approx(-mirror)


def test_feed_forward_adds_to_the_forward_command_beyond_the_band():
    ctrl = FollowController()
    far = Detection(cx=0.5, cy=0.5, height=0.2)  # well beyond the band
    assert ctrl.update(far, forward_feed=0.3).forward == pytest.approx(ctrl.update(far).forward + 0.3)


def test_approaching_feed_fades_out_across_the_band_but_backing_off_does_not():
    ctrl = FollowController()
    edge_far = Detection(cx=0.5, cy=0.5, height=0.30)  # the band's far edge: full feed
    middle = Detection(cx=0.5, cy=0.5, height=0.35)
    edge_near = Detection(cx=0.5, cy=0.5, height=0.40)  # the near edge: none
    assert ctrl.update(edge_far, forward_feed=0.4).forward == pytest.approx(0.4)
    assert ctrl.update(middle, forward_feed=0.4).forward == pytest.approx(0.2)
    assert ctrl.update(edge_near, forward_feed=0.4).forward == pytest.approx(0.0)
    assert ctrl.update(edge_near, forward_feed=-0.4).forward == pytest.approx(-0.4)


def test_feed_forward_never_acts_without_a_detection():
    assert FollowController().update(None, forward_feed=0.5) == Command(0.0, 0.0, 0.0)


@pytest.mark.parametrize("cx, cy, height", [
    (float("nan"), 0.5, 0.35),
    (0.5, float("inf"), 0.35),
    (0.5, 0.5, float("nan")),
    (0.5, 0.5, float("inf")),
    (0.5, 0.5, -0.01),
    (True, 0.5, 0.35),
    (0.5, False, 0.35),
    (0.5, 0.5, True),
    (10**400, 0.5, 0.35),
])
def test_detection_rejects_invalid_values(cx, cy, height):
    with pytest.raises(ValueError):
        Detection(cx=cx, cy=cy, height=height)


def test_detection_allows_zero_height_and_off_frame_finite_coordinates():
    det = Detection(cx=-1.5, cy=2.5, height=0.0)
    assert det.cx == -1.5 and det.cy == 2.5 and det.height == 0.0


@pytest.mark.parametrize("yaw, forward, climb", [
    (float("nan"), 0.0, 0.0),
    (0.0, float("inf"), 0.0),
    (0.0, 0.0, float("-inf")),
    (True, 0.0, 0.0),
    (0.0, False, 0.0),
    (0.0, 0.0, True),
])
def test_command_rejects_nonfinite_or_bool_values(yaw, forward, climb):
    with pytest.raises(ValueError):
        Command(yaw=yaw, forward=forward, climb=climb)


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf"), True, False])
def test_clamp_fails_closed_to_zero_on_nonfinite_or_bool(bad_value):
    assert _clamp(bad_value, 1.0) == 0.0


@pytest.mark.parametrize("kwargs", [
    {"target_height": 0.0},
    {"target_height": -0.2},
    {"target_height": float("nan")},
    {"target_height": True},
    {"target_cy": float("nan")},
    {"target_cy": False},
    {"deadband": -0.01},
    {"deadband": float("inf")},
    {"deadband": True},
    {"gain": -1.0},
    {"gain": float("nan")},
    {"gain": True},
    {"max_command": 0.0},
    {"max_command": -1.0},
    {"max_command": float("inf")},
    {"max_command": True},
    {"lost_frames_before_stop": -1},
    {"lost_frames_before_stop": True},
    {"lost_frames_before_stop": 1.5},
])
def test_follow_controller_rejects_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        FollowController(**kwargs)


@pytest.mark.parametrize("bad_feed", [float("nan"), float("inf"), float("-inf"), True, False, 10**400])
def test_follow_controller_rejects_invalid_forward_feed_even_without_detection(bad_feed):
    ctrl = FollowController()
    with pytest.raises(ValueError, match="forward_feed"):
        ctrl.update(None, forward_feed=bad_feed)
    assert ctrl._lost_frames == 0
    with pytest.raises(ValueError, match="forward_feed"):
        ctrl.update(Detection(cx=0.5, cy=0.5, height=0.2), forward_feed=bad_feed)


def test_follow_controller_zero_deadband_handles_positive_feed_without_zero_division():
    ctrl = FollowController(target_height=0.35, deadband=0.0, gain=0.0)
    far = ctrl.update(Detection(cx=0.5, cy=0.5, height=0.2), forward_feed=0.4)
    at_target = ctrl.update(Detection(cx=0.5, cy=0.5, height=0.35), forward_feed=0.4)
    near = ctrl.update(Detection(cx=0.5, cy=0.5, height=0.5), forward_feed=0.4)
    assert far.forward == pytest.approx(0.4)
    assert at_target.forward == pytest.approx(0.0)
    assert near.forward == pytest.approx(0.0)
    assert all(math.isfinite(v) for v in (far.yaw, far.forward, far.climb))


def test_follow_controller_handles_huge_finite_python_int_inputs_without_overflow():
    ctrl = FollowController(target_height=10**308, deadband=10**308, gain=10**200)
    cmd = ctrl.update(Detection(10**308, 0.5, 0.35), forward_feed=10**308)
    assert all(math.isfinite(v) for v in (cmd.yaw, cmd.forward, cmd.climb))
    cmd2 = FollowController(gain=10**308).update(Detection(10**200, 0.5, 0.35), forward_feed=10**308)
    assert all(math.isfinite(v) for v in (cmd2.yaw, cmd2.forward, cmd2.climb))


def test_altitude_hold_climb_linear_clamped_overflow_and_validation():
    # Unsaturated linear scaling and zero error.
    climb, overflow = altitude_hold_climb(5.2, 5.0, 0.5, max_command=1.0)
    assert climb == pytest.approx(0.1) and overflow is False
    climb_down, overflow_down = altitude_hold_climb(4.6, 5.0, 0.5, max_command=1.0)
    assert climb_down == pytest.approx(-0.2) and overflow_down is False
    assert altitude_hold_climb(5.0, 5.0, 0.6, max_command=1.0) == (0.0, False)

    # Symmetric saturation against custom max_command.
    assert altitude_hold_climb(10.0, 5.0, 1.0, max_command=0.4) == (0.4, False)
    assert altitude_hold_climb(2.0, 10.0, 1.0, max_command=0.4) == (-0.4, False)

    # Product overflow and subtraction overflow both fail closed to (0.0, True).
    assert altitude_hold_climb(10.0, 5.0, 1e308, max_command=0.4) == (0.0, True)
    assert altitude_hold_climb(1e308, -1e308, 0.5, max_command=1.0) == (0.0, True)

    # Reject non-finite, bool, string, or non-positive inputs across all parameters.
    for bad in (float("nan"), float("inf"), float("-inf"), True, False, 10**400, "1.0"):
        with pytest.raises(ValueError, match="desired_altitude_m"):
            altitude_hold_climb(bad, 5.0, 0.6)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="current_altitude_m"):
            altitude_hold_climb(5.0, bad, 0.6)  # type: ignore[arg-type]
    for bad_pos in (0.0, -0.1, float("nan"), float("inf"), float("-inf"), True, False, 10**400, "0.6"):
        with pytest.raises(ValueError, match="gain_per_m"):
            altitude_hold_climb(5.0, 3.0, bad_pos)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="max_command"):
            altitude_hold_climb(5.0, 3.0, 0.6, max_command=bad_pos)  # type: ignore[arg-type]

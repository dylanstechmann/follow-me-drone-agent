"""The camera page's Python: one rider box at a time through the council."""

import math

import pytest

from follow_me.camera_view import CameraView, vertical_fov_deg
from follow_me.sources import camera_estimate


def test_vertical_field_of_view_follows_the_frame_shape():
    assert vertical_fov_deg(90.0, 1.0) == pytest.approx(90.0)
    assert vertical_fov_deg(70.0, 4.0 / 3.0) == pytest.approx(55.0, abs=0.5)


def test_a_centred_box_gives_a_rider_straight_ahead():
    tick = CameraView().step(0.0, {"cx": 0.5, "cy": 0.5, "height": 0.35})
    assert tick["mode"] == "tracking"
    assert tick["readings"][0]["source"] == "camera"
    assert tick["estimate"]["y"] == pytest.approx(0.0, abs=1e-9)
    assert tick["command"]["yaw"] == 0.0
    # The safety margin shows the controller the rider closer than the box says, so it backs off.
    assert tick["margin"] > 0 and tick["command"]["forward"] < 0


def test_the_estimate_is_camera_estimates():
    view = CameraView(hfov_deg=60.0, aspect=16 / 9)
    tick = view.step(0.0, {"cx": 0.7, "cy": 0.5, "height": 0.2})
    from follow_me.controller import Detection

    est = camera_estimate(Detection(0.7, 0.5, 0.2), view.hfov_rad, view.vfov_rad)
    assert tick["readings"][0]["x"] == pytest.approx(est.x, abs=1e-3)
    assert tick["readings"][0]["y"] == pytest.approx(est.y, abs=1e-3)
    assert tick["command"]["yaw"] > 0  # the rider is right of centre: turn right


def test_losing_the_rider_walks_down_the_fallback_ladder_in_seconds():
    view = CameraView()
    view.step(0.0, {"cx": 0.5, "cy": 0.5, "height": 0.3})
    modes = {t: view.step(t, None)["mode"] for t in (1.0, 5.0, 6.0, 50.0, 51.0)}
    assert modes == {1.0: "dead_reckoning", 5.0: "dead_reckoning", 6.0: "hold", 50.0: "hold", 51.0: "return_home_requested"}
    assert view.step(52.0, {"cx": 0.5, "cy": 0.5, "height": 0.3})["mode"] == "tracking"


def test_bad_settings_and_empty_boxes():
    with pytest.raises(ValueError):
        CameraView(hfov_deg=5.0)
    assert CameraView().step(0.0, {"cx": 0.5, "cy": 0.5, "height": 0.0})["readings"] == []
    assert math.isclose(CameraView(aspect=1.0).vfov_rad, CameraView(aspect=1.0).hfov_rad)


@pytest.mark.parametrize(("hfov", "aspect"), [
    (True, 4 / 3),
    (70.0, True),
    (float("nan"), 4 / 3),
    (70.0, float("nan")),
    (float("inf"), 4 / 3),
    (70.0, float("inf")),
    (10**400, 4 / 3),
    (70.0, 10**400),
    (0.0, 4 / 3),
    (180.0, 4 / 3),
    (70.0, 0.0),
    (70.0, -1.0),
    (70.0, 1e-20),   # saturates vfov_deg to 180.0
    (70.0, 1e-309),  # overflows half_tan to inf
    (1e-20, 1e308),  # underflows vfov_deg to 0.0
    ("70", 4 / 3),
])
def test_vertical_fov_deg_and_camera_view_reject_invalid_inputs(hfov, aspect):
    with pytest.raises(ValueError):
        vertical_fov_deg(hfov, aspect)
    with pytest.raises(ValueError):
        CameraView(hfov_deg=hfov, aspect=aspect)


def test_camera_view_rejects_extreme_aspect_overflow():
    with pytest.raises(ValueError):
        CameraView(hfov_deg=70.0, aspect=1e308)


@pytest.mark.parametrize("bad_now", [True, False, float("nan"), float("inf"), -float("inf"), 10**400, "0.0"])
def test_camera_view_step_rejects_invalid_now(bad_now):
    with pytest.raises(ValueError):
        CameraView().step(bad_now, None)


@pytest.mark.parametrize("bad_box", [
    "box",
    [0.5, 0.5, 0.3],
    {"cx": 0.5, "cy": 0.5},
    {"cx": 0.5, "height": 0.3},
    {"cy": 0.5, "height": 0.3},
    {"cx": True, "cy": 0.5, "height": 0.3},
    {"cx": 0.5, "cy": False, "height": 0.3},
    {"cx": 0.5, "cy": 0.5, "height": True},
    {"cx": float("nan"), "cy": 0.5, "height": 0.0},
    {"cx": 0.5, "cy": float("inf"), "height": 0.3},
    {"cx": 0.5, "cy": 0.5, "height": float("nan")},
    {"cx": 0.5, "cy": 0.5, "height": float("inf")},
    {"cx": 0.5, "cy": 0.5, "height": -0.1},
    {"cx": 10**400, "cy": 0.5, "height": 0.3},
    {"cx": 0.5, "cy": 0.5, "height": 10**400},
    {"cx": 0.5, "cy": 0.5, "height": 1e-308},
    {"cx": 0.5, "cy": 0.5, "height": 1e-160},
    {"cx": "0.5", "cy": 0.5, "height": 0.3},
])
def test_camera_view_step_rejects_malformed_and_overflowing_boxes(bad_box):
    with pytest.raises(ValueError):
        CameraView().step(0.0, bad_box)

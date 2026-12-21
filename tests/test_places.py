import json
import math

import pytest

from follow_me.geo import angle_diff_deg, bearing_deg, enu_offset_m, haversine_m
from follow_me.places import (
    Place,
    active_places,
    combined_attention,
    is_approaching,
    load_places,
)


def test_one_degree_of_latitude_is_about_111_km():
    d = haversine_m(0.0, 0.0, 1.0, 0.0)
    assert d == pytest.approx(111195, rel=0.01)


def test_enu_offset_east_and_north():
    east, north = enu_offset_m(0.0, 0.0, 0.0, 0.001)
    assert east == pytest.approx(111.3, rel=0.01)
    assert north == pytest.approx(0.0, abs=1e-6)
    east, north = enu_offset_m(0.0, 0.0, 0.001, 0.0)
    assert north == pytest.approx(111.2, rel=0.01)


def test_bearing_cardinal_directions():
    assert bearing_deg(0, 0, 1, 0) == pytest.approx(0.0, abs=1e-6)  # north
    assert bearing_deg(0, 0, 0, 1) == pytest.approx(90.0, abs=1e-6)  # east


def test_angle_diff_wraps_around():
    assert angle_diff_deg(350, 10) == pytest.approx(20)
    assert angle_diff_deg(0, 180) == pytest.approx(180)


def north_of_origin(meters):
    return meters / 111195.0, 0.0  # lat, lon


def test_inside_radius_is_always_active():
    place = Place("shed", 0.0, 0.0, radius_m=40)
    assert is_approaching(place, 0.0, 0.0, heading_deg=180)


def test_ahead_within_lookahead_is_approaching():
    lat, lon = north_of_origin(100)  # 100 m north of the place
    place = Place("shed", 0.0, 0.0, radius_m=40)
    # Rider is north of the place, heading south toward it.
    assert is_approaching(place, lat, lon, heading_deg=180)


def test_heading_away_is_not_approaching():
    lat, lon = north_of_origin(100)
    place = Place("shed", 0.0, 0.0, radius_m=40)
    assert not is_approaching(place, lat, lon, heading_deg=0)


def test_beyond_lookahead_is_not_approaching():
    lat, lon = north_of_origin(500)
    place = Place("shed", 0.0, 0.0, radius_m=40)
    assert not is_approaching(place, lat, lon, heading_deg=180)


def test_combined_attention_multiplies_overrides():
    a = Place("a", 0, 0, attention={"camera": 0.5})
    b = Place("b", 0, 0, attention={"camera": 0.5, "tof": 2.0})
    assert combined_attention([a, b]) == {"camera": 0.25, "tof": 2.0}


def test_active_places_filters_by_approach():
    lat, lon = north_of_origin(100)
    near = Place("near", 0.0, 0.0, radius_m=40)
    far = Place("far", 0.5, 0.5, radius_m=40)
    assert [p.name for p in active_places([near, far], lat, lon, heading_deg=180)] == ["near"]


def test_load_places_from_json(tmp_path):
    path = tmp_path / "places.json"
    path.write_text(
        json.dumps(
            {
                "places": [
                    {"name": "shed", "lat": 1.0, "lon": 2.0, "attention": {"camera": 0.3}},
                    {"name": "dip", "lat": 3.0, "lon": 4.0, "radius_m": 25, "note": "n"},
                ]
            }
        ),
        encoding="utf-8",
    )
    places = load_places(path)
    assert places[0].radius_m == 50.0 and places[0].attention == {"camera": 0.3}
    assert places[1].radius_m == 25.0 and places[1].note == "n"


def test_missing_places_file_gives_empty_list(tmp_path):
    assert load_places(tmp_path / "nope.json") == []


def test_example_file_loads_with_fake_coordinates():
    from pathlib import Path

    example = Path(__file__).resolve().parents[1] / "examples" / "places.example.json"
    places = load_places(example)
    assert len(places) == 2
    assert all(abs(p.lat) < 1 and abs(p.lon) < 1 for p in places)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), True, False, 10**400])
def test_geo_helpers_reject_nonfinite_or_bool_inputs(bad):
    with pytest.raises(ValueError):
        haversine_m(bad, 0.0, 0.0, 0.0)
    with pytest.raises(ValueError):
        enu_offset_m(0.0, bad, 0.0, 0.0)
    with pytest.raises(ValueError):
        bearing_deg(0.0, 0.0, bad, 0.0)
    with pytest.raises(ValueError):
        angle_diff_deg(bad, 0.0)
    with pytest.raises(ValueError):
        angle_diff_deg(0.0, bad)


def test_haversine_handles_antipodal_points_without_domain_error():
    d = haversine_m(0.0, 0.0, 0.0, 180.0)
    assert math.isfinite(d)
    assert d == pytest.approx(math.pi * 6371008.8, rel=1e-9)
    # Near-antipodal pair that can trigger a = 1.0 + 1e-16 without clamping.
    d2 = haversine_m(12.3456789, -98.7654321, -12.3456789, 81.2345679)
    assert math.isfinite(d2)
    assert d2 == pytest.approx(math.pi * 6371008.8, rel=1e-9)


@pytest.mark.parametrize("kwargs", [
    {"name": "", "lat": 0.0, "lon": 0.0},
    {"name": "   ", "lat": 0.0, "lon": 0.0},
    {"name": 123, "lat": 0.0, "lon": 0.0},
    {"name": "a", "lat": 91.0, "lon": 0.0},
    {"name": "a", "lat": float("nan"), "lon": 0.0},
    {"name": "a", "lat": True, "lon": 0.0},
    {"name": "a", "lat": 0.0, "lon": -181.0},
    {"name": "a", "lat": 0.0, "lon": float("inf")},
    {"name": "a", "lat": 0.0, "lon": False},
    {"name": "a", "lat": 0.0, "lon": 0.0, "radius_m": -1.0},
    {"name": "a", "lat": 0.0, "lon": 0.0, "radius_m": float("nan")},
    {"name": "a", "lat": 0.0, "lon": 0.0, "radius_m": True},
    {"name": "a", "lat": 0.0, "lon": 0.0, "attention": {"camera": float("nan")}},
    {"name": "a", "lat": 0.0, "lon": 0.0, "attention": {"camera": True}},
    {"name": "a", "lat": 0.0, "lon": 0.0, "attention": ["bad"]},
    {"name": "a", "lat": 0.0, "lon": 0.0, "note": 42},
])
def test_place_rejects_invalid_fields(kwargs):
    with pytest.raises(ValueError):
        Place(**kwargs)


@pytest.mark.parametrize("payload", [
    [],
    {"places": "not-a-list"},
    {"places": ["not-a-dict"]},
    {"places": [{"name": "a", "lat": True, "lon": 0.0}]},
    {"places": [{"name": "a", "lat": 0.0, "lon": False}]},
    {"places": [{"name": "a", "lat": 0.0, "lon": 0.0, "radius_m": True}]},
    {"places": [{"name": "a", "lat": 0.0, "lon": 0.0, "attention": {"camera": True}}]},
    {"places": [{"name": "a", "lat": 0.0, "lon": 0.0, "attention": "bad"}]},
    {"places": [{"name": "a", "lat": 0.0, "lon": 0.0, "note": None}]},
    {"places": [{"name": "a", "lat": 95.0, "lon": 0.0}]},
])
def test_load_places_rejects_malformed_json_structures_and_booleans(tmp_path, payload):
    path = tmp_path / "bad_places.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        load_places(path)


@pytest.mark.parametrize("kwargs", [
    {"lat": 91.0, "lon": 0.0, "heading_deg": 0.0},
    {"lat": 0.0, "lon": 181.0, "heading_deg": 0.0},
    {"lat": float("nan"), "lon": 0.0, "heading_deg": 0.0},
    {"lat": 0.0, "lon": 0.0, "heading_deg": float("nan")},
    {"lat": 0.0, "lon": 0.0, "heading_deg": True},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "lookahead_m": -1.0},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "lookahead_m": float("inf")},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "lookahead_m": True},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "cone_deg": -1.0},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "cone_deg": 181.0},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "cone_deg": float("nan")},
    {"lat": 0.0, "lon": 0.0, "heading_deg": 0.0, "cone_deg": True},
])
def test_is_approaching_rejects_invalid_inputs(kwargs):
    place = Place("shed", 0.0, 0.0, radius_m=40.0)
    with pytest.raises(ValueError):
        is_approaching(place, **kwargs)


def test_geo_handles_huge_finite_python_ints_without_overflow_error():
    diff = angle_diff_deg(10**308, -10**308)
    assert math.isfinite(diff) and 0.0 <= diff <= 180.0
    with pytest.raises(ValueError, match="finite"):
        enu_offset_m(0, -10**308, 0, 10**308)


def test_combined_attention_rejects_overflowing_product():
    a = Place("a", 0.0, 0.0, attention={"camera": 1e200})
    b = Place("b", 0.0, 0.0, attention={"camera": 1e200})
    with pytest.raises(ValueError, match="finite"):
        combined_attention([a, b])

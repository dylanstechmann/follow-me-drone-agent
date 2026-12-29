"""Reading a recorded GPX track as offsets. Every track here is made up in the test,
placed near 0 degrees north, 0 degrees east, in the open ocean."""

import json
from pathlib import Path

import pytest

from follow_me import recording
from follow_me.geo import EARTH_RADIUS_M
from follow_me.recording import read_gpx, run_gpx, summary_lines

DEG_M = EARTH_RADIUS_M * 3.141592653589793 / 180  # meters per degree of latitude
GPX11 = "http://www.topografix.com/GPX/1/1"
ROOT = Path(__file__).resolve().parents[1]


def point(north_m=0.0, east_m=0.0, time="2026-10-26T12:00:00Z", inner=""):
    return (f'<trkpt lat="{north_m / DEG_M:.9f}" lon="{east_m / DEG_M:.9f}">'
            f"<time>{time}</time>{inner}</trkpt>")


def gpx(points, creator="test", ns=GPX11):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="{creator}" xmlns="{ns}">'
            f"<trk><name>made up</name><trkseg>{''.join(points)}</trkseg></trk></gpx>")


def walk(seconds=60, speed=3.0, inner=""):
    """Northward at a steady speed, one fix a second."""
    return gpx([point(north_m=speed * s, time=f"2026-10-26T12:{s // 60:02d}:{s % 60:02d}Z", inner=inner)
                for s in range(seconds + 1)])


def test_offsets_start_at_zero_and_follow_the_track():
    rec = read_gpx(walk())
    first, tenth = rec.fixes[0], rec.fixes[10]
    assert (first.t, first.east, first.north) == (0.0, 0.0, 0.0)
    assert tenth.t == 10.0
    assert tenth.north == pytest.approx(30.0, abs=0.01)
    assert tenth.east == pytest.approx(0.0, abs=0.01)
    assert rec.skipped == 0


def test_coordinates_names_and_dates_are_dropped():
    trace = run_gpx(walk())
    text = json.dumps(trace)
    assert '"lat' not in text and '"lon' not in text
    assert "2026" not in text and "made up" not in text
    assert set(vars(read_gpx(walk()).fixes[0])) == {"t", "east", "north", "accuracy_m"}


@pytest.mark.parametrize("creator, inner, accuracy, source", [
    ("test", "<extensions><accuracy>3.5</accuracy></extensions>", 3.5, "recorded"),
    ("test", '<extensions><x:hAcc xmlns:x="urn:x">2.0</x:hAcc></extensions>', 2.0, "recorded"),
    ("OsmAnd Maps 5.1", "<hdop>6.0</hdop>", 6.0, "recorded"),
    ("GPSLogger 131 - http://gpslogger.mendhak.com/", "<hdop>1.5</hdop>", 6.0, "hdop"),
    ("test", "", 5.0, "default"),
    ("test", "<hdop>junk</hdop>", 5.0, "default"),
])
def test_accuracy_comes_from_the_best_field_there_is(creator, inner, accuracy, source):
    text = gpx([point(0, time="2026-10-26T12:00:00Z", inner=inner),
                point(3, time="2026-10-26T12:00:01Z", inner=inner)], creator=creator)
    rec = read_gpx(text)
    assert rec.fixes[0].accuracy_m == pytest.approx(accuracy)
    assert rec.accuracy_from == {source: 2}


def test_times_with_zones_and_fractions_are_read():
    text = gpx([
        point(0, time="2026-10-26T14:00:00.250+02:00"),
        point(1, time="2026-10-26T12:00:01.750Z"),
        point(2, time="2026-10-26T07:00:03-0500"),
        point(3, time="2026-10-26T12:00:04"),  # no zone: read as UTC
    ])
    assert [f.t for f in read_gpx(text).fixes] == [0.0, 1.5, 2.75, 3.75]


def test_points_are_sorted_and_bad_or_repeated_ones_skipped():
    text = gpx([
        point(6, time="2026-10-26T12:00:02Z"),
        point(0, time="2026-10-26T12:00:00Z"),
        point(9, time="2026-10-26T12:00:02Z"),  # repeats a time
        point(1, time="not a time"),
        '<trkpt lat="91" lon="0"><time>2026-10-26T12:00:05Z</time></trkpt>',
        '<trkpt lon="0"><time>2026-10-26T12:00:06Z</time></trkpt>',
        point(3, time="2026-10-26T12:00:01Z"),
    ])
    rec = read_gpx(text)
    assert [f.t for f in rec.fixes] == [0.0, 1.0, 2.0]
    assert rec.skipped == 4


def test_gpx_1_0_files_are_read():
    text = gpx([point(0, time="2026-10-26T12:00:00Z"), point(3, time="2026-10-26T12:00:01Z")],
               ns="http://www.topografix.com/GPX/1/0")
    assert len(read_gpx(text).fixes) == 2


@pytest.mark.parametrize("text, message", [
    ('<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]><gpx>&a;</gpx>', "document type"),
    ("<kml></kml>", "not a GPX file"),
    ("<gpx><trk>", "not a readable"),
    (gpx([point(0)]), "at least two"),
    (gpx([point(0, time="2026-10-26T12:00:00Z"), point(3e5, time="2026-10-26T12:00:01Z")]), "200 km"),
])
def test_bad_files_are_refused(text, message):
    with pytest.raises(ValueError, match=message):
        read_gpx(text)


def test_run_simulates_the_track_and_describes_the_recording():
    trace = run_gpx(walk(seconds=120))
    assert trace["kind"] == "simulation"
    assert trace["recording"] == {
        "fixes": 121, "skipped": 0, "accuracy_from": {"default": 121},
        "duration_s": 120.0, "path_m": pytest.approx(360.0, abs=0.1),
    }
    # The 5 m default is above the 3 m threshold, so a phone-like track is degraded.
    assert set(trace["summary"]["seconds_in_mode"]) == {"degraded"}
    assert len(trace["ticks"]) == 241


def test_recordings_longer_than_two_hours_are_refused(monkeypatch):
    monkeypatch.setattr(recording, "MAX_DURATION_S", 30.0)
    with pytest.raises(ValueError, match="longer than 2 hours"):
        run_gpx(walk(seconds=60))


def test_main_prints_a_summary_or_a_trace(tmp_path, capsys):
    path = tmp_path / "walk.gpx"
    path.write_text(walk(), encoding="utf-8")
    assert recording.main(["recording", str(path)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines() == summary_lines(run_gpx(walk()))
    assert "accuracy from: default 61" in out
    assert recording.main(["recording", "--json", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["kind"] == "simulation"


def test_main_refuses_other_files_and_reports_bad_ones(tmp_path, capsys):
    assert recording.main(["recording", "walk.json"]) == 2
    bad = tmp_path / "bad.gpx"
    bad.write_text("<kml></kml>", encoding="utf-8")
    assert recording.main(["recording", str(bad)]) == 1
    assert "not a GPX file" in capsys.readouterr().err


def test_git_ignores_recordings_and_their_traces():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.gpx" in ignored and "*.trace.json" in ignored


# Two phones on the same walk (iteration 36).

import random as _random

from follow_me.recording import apart, read_gpx_pair


def noisy_walk(seconds=300, speed=1.5, start=0, sigma=0.0, reported=None, seed=0, east_bias=0.0):
    """A made-up walk north, one fix a second, with made-up per-axis error and an accuracy extension."""
    rng = _random.Random(seed)
    pts = []
    for s in range(start, start + seconds + 1):
        e = east_bias + (rng.gauss(0.0, sigma) if sigma else 0.0)
        n = speed * s + (rng.gauss(0.0, sigma) if sigma else 0.0)
        inner = f"<extensions><accuracy>{reported}</accuracy></extensions>" if reported else ""
        pts.append(point(north_m=n, east_m=e, time=f"2026-10-27T12:{s // 60:02d}:{s % 60:02d}Z", inner=inner))
    return gpx(pts)


def test_two_recordings_share_one_origin_and_clock():
    a, b = read_gpx_pair(noisy_walk(seconds=60), noisy_walk(seconds=60, start=10, east_bias=1.0))
    assert (a.fixes[0].t, a.fixes[0].north) == (0.0, 0.0)
    assert b.fixes[0].t == 10.0  # the second phone started 10 s later
    assert b.fixes[0].north == pytest.approx(15.0, abs=0.01)  # where the walk was at 10 s
    assert b.fixes[0].east == pytest.approx(1.0, abs=0.01)


def test_recordings_that_do_not_overlap_are_refused():
    with pytest.raises(ValueError, match="overlap"):
        read_gpx_pair(noisy_walk(seconds=30), noisy_walk(seconds=30, start=100))


def test_honest_phones_are_apart_about_as_their_accuracy_predicts():
    # 2 m of error per axis on each phone, reported as a 68% radius of 3.02 m, as Android does.
    a, b = read_gpx_pair(noisy_walk(sigma=2.0, reported=3.02, seed=1), noisy_walk(sigma=2.0, reported=3.02, seed=2))
    gap = apart(a, b)
    assert gap["verdict"] == "about right"
    assert gap["median_m"] == pytest.approx(gap["predicted_median_m"], rel=0.25)


def test_phones_that_understate_their_error_are_called_optimistic():
    a, b = read_gpx_pair(noisy_walk(sigma=2.0, reported=1.0, seed=1), noisy_walk(sigma=2.0, reported=1.0, seed=2))
    gap = apart(a, b)
    assert gap["verdict"] == "optimistic" and gap["ratio"] > 2.0


def test_two_phones_run_as_phone_and_tag():
    trace = run_gpx(noisy_walk(sigma=1.0, reported=2.0, seed=1), second=noisy_walk(sigma=1.0, reported=2.0, seed=2))
    sources = {r["source"] for t in trace["ticks"] for r in t["readings"]}
    assert sources == {"phone_gnss", "tag_gnss"}
    assert "second" in trace["ticks"][10]["world"]
    assert set(trace["recording"]["apart"]) >= {"median_m", "predicted_median_m", "verdict"}
    assert trace["recording"]["second"]["fixes"] == 301


def test_the_gate_rejects_a_phone_that_disagrees_badly():
    # The second phone is 15 m east of the first throughout: the council cannot trust both.
    trace = run_gpx(noisy_walk(reported=2.0), second=noisy_walk(reported=2.0, east_bias=15.0))
    statuses = [r["status"] for t in trace["ticks"] for r in t["readings"]]
    assert "rejected" in statuses


def test_main_compares_two_phones(tmp_path, capsys):
    first, second = tmp_path / "android.gpx", tmp_path / "iphone.gpx"
    first.write_text(noisy_walk(sigma=1.0, reported=2.0, seed=1), encoding="utf-8")
    second.write_text(noisy_walk(sigma=1.0, reported=2.0, seed=2), encoding="utf-8")
    assert recording.main(["recording", str(first), str(second)]) == 0
    out = capsys.readouterr().out
    assert "second phone, as the tag" in out and "the phones were apart by a median" in out
    assert recording.main(["recording", str(first), str(second), str(first)]) == 2


# --- opt-in simulation options (Wave 8) ---------------------------------------------

import math as _math

from follow_me.sim import trace_track


@pytest.mark.parametrize("two_phones", [False, True])
def test_run_gpx_defaults_match_plain_trace_track(two_phones):
    text = noisy_walk(seconds=60, sigma=1.0, reported=2.0, seed=1) if two_phones else walk(seconds=60)
    second = noisy_walk(seconds=60, sigma=1.0, reported=2.0, seed=2) if two_phones else None
    if two_phones:
        rec, other = read_gpx_pair(text, second)
        expected = trace_track(rec.fixes, dt=0.5, note=recording.NOTE, second=other.fixes)
        expected["recording"] = recording._recording_info(rec)
        expected["recording"]["second"] = recording._recording_info(other)
        expected["recording"]["apart"] = apart(rec, other)
    else:
        rec = read_gpx(text)
        expected = trace_track(rec.fixes, dt=0.5, note=recording.NOTE)
        expected["recording"] = recording._recording_info(rec)
    got = run_gpx(text, second=second)
    assert got == expected
    assert json.dumps(got) == json.dumps(expected)
    assert "camera" not in got["settings"] and "range_sensor" not in got["settings"]
    assert "follow_filtered" not in got["settings"]
    assert "close_approach_camera_gate_m" not in got["settings"]
    expected_rec_keys = {"fixes", "skipped", "accuracy_from", "duration_s", "path_m"}
    if two_phones:
        expected_rec_keys |= {"second", "apart"}
    assert set(got["recording"]) == expected_rec_keys
    # explicit "off" values are the same as no options at all
    assert run_gpx(
        text, second=second, follow_filtered=False, close_approach_camera_gate_m=None,
        camera=False, range_sensor=None,
    ) == got


def _range_checks(trace):
    return [t["range_check"] for t in trace["ticks"] if "range_check" in t]


@pytest.mark.parametrize("two_phones", [False, True])
def test_run_gpx_opt_ins_emit_settings_and_range_check(two_phones):
    kwargs = {"second": noisy_walk(sigma=1.0, reported=2.0, seed=2)} if two_phones else {}
    text = noisy_walk(sigma=1.0, reported=2.0, seed=1)
    trace = run_gpx(
        text, follow_filtered=True, close_approach_camera_gate_m=6.0, camera=True,
        range_sensor={"ble": True, "tof": True, "seed": 5}, **kwargs,
    )
    s = trace["settings"]
    assert s["follow_filtered"] is True
    assert s["close_approach_camera_gate_m"] == 6.0
    assert s["camera"] == {"simulated": True}
    assert s["range_sensor"]["ble"] is True and s["range_sensor"]["tof"] is True
    assert s["range_sensor"]["seed"] == 5 and s["range_sensor"]["synthetic"] is True
    checks = _range_checks(trace)
    assert checks and set(checks[0]) == {"consistent", "z_score", "variance_scale", "checked_sources"}
    assert ("second" in trace["recording"]) is two_phones
    assert set(trace["recording"]) - {"second", "apart"} == {
        "fixes", "skipped", "accuracy_from", "duration_s", "path_m"}


def test_run_gpx_single_option_changes_only_what_it_names():
    text = noisy_walk(sigma=1.0, reported=2.0, seed=1)
    ble = run_gpx(text, range_sensor={"ble": True})
    assert ble["settings"]["range_sensor"]["tof"] is False and _range_checks(ble)
    assert "follow_filtered" not in ble["settings"]
    cam = run_gpx(text, camera=True)
    assert cam["settings"]["camera"] == {"simulated": True} and not _range_checks(cam)
    filt = run_gpx(text, follow_filtered=True)
    assert filt["settings"]["follow_filtered"] is True and "camera" not in filt["settings"]


def test_run_gpx_camera_gate_without_camera_zeroes_forward_motion_inside_gate():
    text = noisy_walk(seconds=30, speed=3.0, sigma=0.0, reported=1.0, seed=1)
    gate_m = 100.0
    plain = run_gpx(text, camera=False)
    gated_no_cam = run_gpx(text, camera=False, close_approach_camera_gate_m=gate_m)
    gated_with_cam = run_gpx(text, camera=True, close_approach_camera_gate_m=gate_m)

    assert any(t["command"]["forward"] > 0.0 for t in plain["ticks"])
    inside_gate = [
        t for t in gated_no_cam["ticks"]
        if t["estimate"] is not None and _math.hypot(t["estimate"]["x"], t["estimate"]["y"]) <= gate_m
    ]
    assert inside_gate
    assert all(t["command"]["forward"] <= 0.0 for t in inside_gate)
    assert any(t["command"]["forward"] == 0.0 for t in inside_gate)
    assert any(t["command"]["forward"] > 0.0 for t in gated_with_cam["ticks"])


def test_run_gpx_accepts_max_range_noise_boundary():
    text = walk(seconds=10)
    trace = run_gpx(text, range_sensor={"ble": True, "tof": True, "ble_noise_db": 100.0, "tof_noise_m": 100.0, "seed": 1})
    assert trace["settings"]["range_sensor"]["ble_noise_db"] == 100.0
    assert trace["settings"]["range_sensor"]["tof_noise_m"] == 100.0


class _DictSubclass(dict):
    pass


@pytest.mark.parametrize("kwargs, match", [
    ({"follow_filtered": "yes"}, "follow_filtered and camera must be booleans"),
    ({"follow_filtered": 1}, "follow_filtered and camera must be booleans"),
    ({"camera": 1}, "follow_filtered and camera must be booleans"),
    ({"camera": "true"}, "follow_filtered and camera must be booleans"),
    ({"close_approach_camera_gate_m": True}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": 0}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": -2.0}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": float("nan")}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": float("inf")}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": "5"}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"close_approach_camera_gate_m": 10**400}, "close_approach_camera_gate_m must be a finite number above zero"),
    ({"range_sensor": []}, "range_sensor options must be an object"),
    ({"range_sensor": "ble"}, "range_sensor options must be an object"),
    ({"range_sensor": _DictSubclass(ble=True)}, "range_sensor options must be an object"),
    ({"range_sensor": {}}, "range_sensor must enable ble, tof, or both"),
    ({"range_sensor": {"ble": False, "tof": False}}, "range_sensor must enable ble, tof, or both"),
    ({"range_sensor": {"ble": 1}}, "range_sensor ble and tof must be booleans"),
    ({"range_sensor": {"tof": "yes"}}, "range_sensor ble and tof must be booleans"),
    ({"range_sensor": {"ble": True, "bogus": 1}}, "unknown range_sensor option"),
    ({"range_sensor": {1: True}}, "range_sensor option keys must be strings"),
    ({"range_sensor": {"ble": True, 2: 3}}, "range_sensor option keys must be strings"),
    ({"range_sensor": {"ble": True, "ble_noise_db": True}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": float("nan")}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": -1.0}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": "1"}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": 10**400}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": 101}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "ble_noise_db": 1e4}}, "range_sensor ble_noise_db must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": float("inf")}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": True}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": -0.1}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": 10**400}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": 101}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"tof": True, "tof_noise_m": 1e4}}, "range_sensor tof_noise_m must be a finite number between 0 and 100"),
    ({"range_sensor": {"ble": True, "seed": True}}, "range_sensor seed must be an integer"),
    ({"range_sensor": {"ble": True, "seed": 1.5}}, "range_sensor seed must be an integer"),
    ({"range_sensor": {"ble": True, "seed": "1"}}, "range_sensor seed must be an integer"),
])
def test_run_gpx_rejects_untrusted_and_bool_options(kwargs, match):
    with pytest.raises(ValueError, match=match):
        run_gpx(walk(seconds=10), **kwargs)


def test_replay_and_default_traces_remain_unchanged_without_range_readings():
    trace = run_gpx(walk(seconds=30))
    assert not _range_checks(trace)
    assert not {"range_sensor", "camera", "follow_filtered", "close_approach_camera_gate_m"} & set(trace["settings"])
    assert all("range_check" not in t for t in trace["ticks"])
    assert all(_math.isfinite(t["t"]) for t in trace["ticks"])


# --- Wave 9: CLI parity, camera_crop, and synthetic GNSS disturbance ---------------

def test_run_gpx_accepts_camera_crop_and_synthetic_disturbance():
    text = noisy_walk(seconds=60, speed=1.5, sigma=0.0, reported=1.0, seed=1)
    trace = run_gpx(
        text,
        camera=True,
        camera_crop=True,
        noise_m=2.0,
        seed=5,
        gnss_bias_en=(-12.0, 0.0),
        range_sensor={"ble": True},
    )
    s = trace["settings"]
    assert s["camera"] == {"simulated": True, "crop": True}
    assert s["gnss_noise"] == {"sigma_m": 2.0, "seed": 5, "synthetic": True}
    assert s["gnss_bias_en"] == [-12.0, 0.0]
    checks = _range_checks(trace)
    assert checks
    assert any(rc["consistent"] is False and rc["variance_scale"] > 1.0 for rc in checks)
    # Explicit zero/off disturbance stays byte-identical to default run_gpx(text).
    assert run_gpx(
        text, camera_crop=False, noise_m=0.0, seed=0, gnss_bias_en=[0.0, -0.0],
    ) == run_gpx(text)


class _ListSubclass(list):
    pass


@pytest.mark.parametrize("kwargs, match", [
    ({"camera_crop": True}, "camera_crop requires camera=True"),
    ({"camera_crop": "yes"}, "camera_crop must be a boolean"),
    ({"camera_crop": 1}, "camera_crop must be a boolean"),
    ({"dt": 0.01}, "dt must be a finite number between 0.1 and 10"),
    ({"dt": 11.0}, "dt must be a finite number between 0.1 and 10"),
    ({"dt": float("nan")}, "dt must be a finite number between 0.1 and 10"),
    ({"dt": float("inf")}, "dt must be a finite number between 0.1 and 10"),
    ({"dt": True}, "dt must be a finite number between 0.1 and 10"),
    ({"dt": 10**400}, "dt must be a finite number between 0.1 and 10"),
    ({"noise_m": -1}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": 101}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": float("inf")}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": float("nan")}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": True}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": 10**400}, "noise_m must be a finite number between 0 and 100"),
    ({"noise_m": "2.0"}, "noise_m must be a finite number between 0 and 100"),
    ({"seed": True}, "seed must be an integer"),
    ({"seed": False}, "seed must be an integer"),
    ({"seed": 1.5}, "seed must be an integer"),
    ({"seed": "3"}, "seed must be an integer"),
    ({"gnss_bias_en": [1]}, "gnss_bias_en must be a pair"),
    ({"gnss_bias_en": [1, 2, 3]}, "gnss_bias_en must be a pair"),
    ({"gnss_bias_en": "12"}, "gnss_bias_en must be a pair"),
    ({"gnss_bias_en": _ListSubclass([1.0, 2.0])}, "gnss_bias_en must be a pair"),
    ({"gnss_bias_en": (501, 0)}, "between -500 and 500"),
    ({"gnss_bias_en": (0, -501)}, "between -500 and 500"),
    ({"gnss_bias_en": (float("nan"), 0)}, "between -500 and 500"),
    ({"gnss_bias_en": (0, float("inf"))}, "between -500 and 500"),
    ({"gnss_bias_en": (10**400, 0)}, "between -500 and 500"),
    ({"gnss_bias_en": (True, 0)}, "between -500 and 500"),
    ({"gnss_bias_en": (0, False)}, "between -500 and 500"),
])
def test_run_gpx_rejects_bad_crop_dt_noise_seed_and_bias(kwargs, match):
    with pytest.raises(ValueError, match=match):
        run_gpx(walk(seconds=10), **kwargs)


def test_summary_lines_unchanged_for_default_and_describes_opt_in_options():
    default_lines = summary_lines(run_gpx(walk()))
    assert len(default_lines) == 6
    assert not any(line.startswith("options:") or line.startswith("range check:") for line in default_lines)

    opt_trace = run_gpx(
        noisy_walk(seconds=40, sigma=0.0, reported=1.0),
        follow_filtered=True,
        camera=True,
        camera_crop=True,
        close_approach_camera_gate_m=5.0,
        range_sensor={"ble": True, "tof": True},
        noise_m=1.5,
        seed=4,
        gnss_bias_en=(-10.0, 2.5),
    )
    opt_lines = summary_lines(opt_trace)
    options_line = next(line for line in opt_lines if line.startswith("options:"))
    range_line = next(line for line in opt_lines if line.startswith("range check:"))
    assert "follow_filtered" in options_line
    assert "camera (crop)" in options_line
    assert "camera_gate=5 m" in options_line
    assert "ble+tof" in options_line
    assert "gnss_noise=1.5 m" in options_line
    assert "gnss_bias_en=(-10, +2.5) m" in options_line
    assert "ticks inconsistent" in range_line


def test_main_cli_parity_matches_run_gpx_for_all_options(tmp_path, capsys):
    text = noisy_walk(seconds=40, sigma=0.0, reported=1.5)
    path = tmp_path / "ride.gpx"
    path.write_text(text, encoding="utf-8")

    rc = recording.main([
        "recording",
        "--json",
        "--dt", "1.0",
        "--follow-filtered",
        "--camera",
        "--camera-crop",
        "--camera-gate", "5.5",
        "--ble",
        "--tof",
        "--ble-noise-db", "1.5",
        "--tof-noise-m", "0.05",
        "--range-seed", "9",
        "--noise-m", "1.5",
        "--seed", "4",
        "--gnss-bias-east", "-10.0",
        "--gnss-bias-north", "2.5",
        str(path),
    ])
    assert rc == 0
    cli_trace = json.loads(capsys.readouterr().out)
    expected = run_gpx(
        text,
        dt=1.0,
        follow_filtered=True,
        camera=True,
        camera_crop=True,
        close_approach_camera_gate_m=5.5,
        range_sensor={"ble": True, "tof": True, "ble_noise_db": 1.5, "tof_noise_m": 0.05, "seed": 9},
        noise_m=1.5,
        seed=4,
        gnss_bias_en=(-10.0, 2.5),
    )
    assert cli_trace == expected

    # Both negative bias flags without '=' parse cleanly.
    rc_neg = recording.main([
        "recording", "--json", "--gnss-bias-east", "-8.5", "--gnss-bias-north", "-2", str(path),
    ])
    assert rc_neg == 0
    assert json.loads(capsys.readouterr().out)["settings"]["gnss_bias_en"] == [-8.5, -2.0]


@pytest.mark.parametrize("extra_args, expected_rc, err_match", [
    (["--camera-crop"], 2, "--camera-crop requires --camera"),
    (["--ble-noise-db", "1.0"], 2, "--ble-noise-db requires --ble"),
    (["--tof-noise-m", "0.1"], 2, "--tof-noise-m requires --tof"),
    (["--range-seed", "3"], 2, "--range-seed requires --ble or --tof"),
    (["--seed", "5"], 2, "--seed requires --noise-m > 0"),
    (["--noise-m", "0", "--seed", "5"], 2, "--seed requires --noise-m > 0"),
    (["--unknown-flag"], 2, "unrecognized arguments"),
    (["--dt", "not-a-number"], 2, "invalid float"),
    (["--noise-m", "-1", "--seed", "5"], 1, "noise_m"),
    (["--noise-m", "101"], 1, "noise_m"),
    (["--gnss-bias-east", "-600"], 1, "gnss_bias_en"),
    (["--dt", "0.01"], 1, "dt"),
])
def test_main_cli_rejects_orphan_or_bad_flags_and_returns_int(tmp_path, capsys, extra_args, expected_rc, err_match):
    path = tmp_path / "walk.gpx"
    path.write_text(walk(seconds=10), encoding="utf-8")
    rc = recording.main(["recording", *extra_args, str(path)])
    assert type(rc) is int and rc == expected_rc
    assert err_match in capsys.readouterr().err


def test_main_cli_handles_nonfinite_apart_ratio_and_accuracy_overflow_cleanly(tmp_path, capsys):
    # Two-phone extreme tiny accuracy with non-zero separation yields apart()["ratio"] == inf;
    # json.dumps(..., allow_nan=False) raises ValueError and main() must return 1 cleanly.
    a, b = tmp_path / "a.gpx", tmp_path / "b.gpx"
    a.write_text(noisy_walk(seconds=10, reported=1e-308, east_bias=0.0), encoding="utf-8")
    b.write_text(noisy_walk(seconds=10, reported=1e-308, east_bias=5.0), encoding="utf-8")
    rc_inf = recording.main(["recording", "--json", str(a), str(b)])
    assert type(rc_inf) is int and rc_inf == 1
    assert "could not use the recording:" in capsys.readouterr().err

    # Huge accuracy triggers OverflowError when squaring into variance; main() must return 1 cleanly.
    huge = "<extensions><accuracy>1e200</accuracy></extensions>"
    c = tmp_path / "c.gpx"
    c.write_text(walk(seconds=10, inner=huge), encoding="utf-8")
    rc_ovf = recording.main(["recording", str(c)])
    assert type(rc_ovf) is int and rc_ovf == 1
    assert "could not use the recording:" in capsys.readouterr().err


def test_main_cli_bad_paths_and_help_never_raise_system_exit(tmp_path, capsys):
    a, b, c = tmp_path / "a.gpx", tmp_path / "b.gpx", tmp_path / "c.gpx"
    for p in (a, b, c):
        p.write_text(walk(seconds=10), encoding="utf-8")
    rc_non_gpx = recording.main(["recording", "walk.txt"])
    assert type(rc_non_gpx) is int and rc_non_gpx == 2
    assert capsys.readouterr().err

    rc_three = recording.main(["recording", str(a), str(b), str(c)])
    assert type(rc_three) is int and rc_three == 2
    assert capsys.readouterr().err

    rc_help = recording.main(["recording", "--help"])
    assert type(rc_help) is int and rc_help == 0
    assert "follow_me.recording" in capsys.readouterr().out


# --- Wave 28: Permissive detector profiles (--camera-detector) ---------------------

def test_run_gpx_and_cli_support_camera_detector_profiles(tmp_path, capsys):
    text = noisy_walk(seconds=40, sigma=0.0, reported=1.5)
    path = tmp_path / "ride.gpx"
    path.write_text(text, encoding="utf-8")

    # Default camera=True without camera_detector stays byte-identical (no "detector" key).
    plain_cam = run_gpx(text, camera=True)
    assert plain_cam["settings"]["camera"] == {"simulated": True}
    assert "options: camera" in summary_lines(plain_cam)

    # Named detector with crop.
    tr_tiny = run_gpx(text, camera=True, camera_detector="yolox_tiny", camera_crop=True)
    assert tr_tiny["settings"]["camera"] == {"simulated": True, "crop": True, "detector": "yolox_tiny"}
    assert "camera (yolox_tiny, crop)" in "\n".join(summary_lines(tr_tiny))

    # Named whole-frame detector without crop.
    tr_int8 = run_gpx(text, camera=True, camera_detector="yolox_tiny_int8")
    assert tr_int8["settings"]["camera"] == {"simulated": True, "detector": "yolox_tiny_int8"}
    assert "camera (yolox_tiny_int8)" in "\n".join(summary_lines(tr_int8))

    # CLI parity for --camera-detector + --camera-crop.
    rc = recording.main([
        "recording", "--json", "--camera", "--camera-detector", "yolox_tiny", "--camera-crop", str(path),
    ])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == tr_tiny

    rc_sum = recording.main([
        "recording", "--camera", "--camera-detector", "yolox_tiny_int8", str(path),
    ])
    assert rc_sum == 0
    assert "camera (yolox_tiny_int8)" in capsys.readouterr().out


class _StrSub(str):
    pass


@pytest.mark.parametrize("kwargs, match", [
    ({"camera": True, "camera_detector": ""}, "camera_detector must be one of"),
    ({"camera": True, "camera_detector": "yolov8n"}, "camera_detector must be one of"),
    ({"camera": True, "camera_detector": 123}, "camera_detector must be one of"),
    ({"camera": True, "camera_detector": True}, "camera_detector must be one of"),
    ({"camera": True, "camera_detector": _StrSub("yolox_nano")}, "camera_detector must be one of"),
    ({"camera": False, "camera_detector": "yolox_tiny"}, "camera_detector requires camera=True"),
    ({"camera": True, "camera_detector": "yolox_tiny_int8", "camera_crop": True}, "camera_crop is not supported"),
    ({"camera": True, "camera_detector": "ssdlite320", "camera_crop": True}, "camera_crop is not supported"),
])
def test_run_gpx_rejects_invalid_camera_detector_combinations(kwargs, match):
    with pytest.raises(ValueError, match=match):
        run_gpx(walk(seconds=10), **kwargs)


@pytest.mark.parametrize("extra_args, err_match", [
    (["--camera-detector", "yolox_tiny"], "--camera-detector requires --camera"),
    (["--camera", "--camera-detector", "yolox_tiny_int8", "--camera-crop"], "--camera-crop is not supported"),
    (["--camera", "--camera-detector", "ssdlite320", "--camera-crop"], "--camera-crop is not supported"),
    (["--camera", "--camera-detector", "unknown_model"], "invalid choice"),
])
def test_main_cli_rejects_bad_camera_detector_flags_with_exit_2(tmp_path, capsys, extra_args, err_match):
    path = tmp_path / "walk.gpx"
    path.write_text(walk(seconds=10), encoding="utf-8")
    rc = recording.main(["recording", *extra_args, str(path)])
    assert type(rc) is int and rc == 2
    assert err_match in capsys.readouterr().err

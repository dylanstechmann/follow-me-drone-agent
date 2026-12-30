"""Read a rider's recorded track (GPX) as offsets, and run it through the simulation.

A recording from a phone's GPS-logging app says where the rider went. This module
keeps only what the simulation needs: for each fix, the seconds since the first fix,
the meters east and north of the first fix, and the fix's accuracy. Coordinates,
dates, names and everything else in the file are dropped as each point is read, so
nothing downstream holds a real position or time. Nothing is written to disk.

GPX has no standard field for accuracy, so each fix's accuracy comes from the first
of these that applies, and the summary says how many fixes used each:
  - "recorded": an `accuracy` or `hacc` element in the point's extensions, in meters;
    or, in files from OsmAnd, `hdop`, where OsmAnd stores the phone's accuracy in
    meters (its SavingTrackHelper saves Location.getAccuracy() in that field);
  - "hdop": in other files `hdop` is the unitless dilution of precision (GPSLogger
    writes it from NMEA), so the accuracy is taken as hdop times 4 m, a guess for a
    phone's single-frequency receiver;
  - "default": 5 m, also a guess.

Usage:
  python -m follow_me.recording walk.gpx                    # a summary of the simulated follow
  python -m follow_me.recording --json walk.gpx > walk.trace.json   # a trace for the replay viewer
  python -m follow_me.recording android.gpx iphone.gpx      # the same walk on two phones
Keep recordings and their traces out of the repo: they hold a real route.
"""

import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from follow_me.council import Council
from follow_me.geo import enu_offset_m
from follow_me.sim import DETECTOR_PROFILES, Camera, RangeSensor, RiderFix, trace_track

MAX_CHARS = 50_000_000
MAX_SPAN_M = 200_000.0  # beyond this the flat-earth offsets are not trusted
MAX_DURATION_S = 7200.0  # longer tracks make traces too large for a browser tab
DEFAULT_ACCURACY_M = 5.0
HDOP_TO_M = 4.0
ACCURACY_NAMES = {"accuracy", "hacc", "horizontalaccuracy", "horizontal_accuracy"}
NOTE = (
    "A recorded track run through the kinematic follow simulation. Positions are meters "
    "from the first fix and times are seconds from it. The drone is simulated, with "
    "placeholder limits; it is not a flight simulator."
)

_TIME = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$"
)


@dataclass(frozen=True)
class Recording:
    fixes: list[RiderFix]
    skipped: int  # points with no usable time or position, or a repeated time
    accuracy_from: dict[str, int]  # how many fixes took their accuracy from each source


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _seconds(text: str | None) -> float:
    """An ISO 8601 time as POSIX seconds. A time with no zone is read as UTC."""
    m = _TIME.match((text or "").strip())
    if not m:
        raise ValueError("unreadable time")
    year, month, day, hour, minute, second, frac, zone = m.groups()
    t = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second),
                 tzinfo=timezone.utc).timestamp()
    if frac:
        t += float(frac)
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        t -= sign * (int(zone[1:3]) * 3600 + int(zone[-2:]) * 60)
    return t


def _positive(text: str | None) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def _accuracy(point: ET.Element, osmand: bool, default_m: float) -> tuple[float, str]:
    hdop = None
    for el in point.iter():
        name = _local(el.tag)
        if name in ACCURACY_NAMES and _positive(el.text):
            return _positive(el.text), "recorded"
        if name == "hdop":
            hdop = _positive(el.text)
    if hdop:
        return (hdop, "recorded") if osmand else (hdop * HDOP_TO_M, "hdop")
    return default_m, "default"


def _parse(text: str, default_accuracy_m: float) -> tuple[list[tuple], int]:
    """A GPX file's track points as (POSIX time, lat, lon, accuracy, source), in time
    order, and how many points were skipped. Callers turn them into offsets at once."""
    if len(text) > MAX_CHARS:
        raise ValueError("the file is too large")
    # GPX needs no document type, and refusing one rules out entity expansion tricks.
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("the file declares a document type, which GPX does not need")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError("not a readable GPX file") from None
    if _local(root.tag) != "gpx":
        raise ValueError("not a GPX file")
    osmand = "osmand" in (root.get("creator") or "").lower()

    raw = []
    skipped = 0
    for point in root.iter():
        if _local(point.tag) != "trkpt":
            continue
        try:
            lat, lon = float(point.get("lat")), float(point.get("lon"))
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                raise ValueError("position out of range")
            time = next((c.text for c in point if _local(c.tag) == "time"), None)
            t = _seconds(time)
        except (TypeError, ValueError):
            skipped += 1
            continue
        raw.append((t, lat, lon, *_accuracy(point, osmand, default_accuracy_m)))
    if len(raw) < 2:
        raise ValueError("the file needs at least two track points with times")
    raw.sort(key=lambda p: p[0])
    return raw, skipped


def _offsets(raw: list[tuple], skipped: int, t0: float, lat0: float, lon0: float) -> Recording:
    """Raw points as seconds and meters from an origin. The coordinates and times go no further."""
    fixes: list[RiderFix] = []
    counts: dict[str, int] = {}
    for t, lat, lon, accuracy, source in raw:
        rel = round(t - t0, 3)
        if fixes and rel <= fixes[-1].t:
            skipped += 1
            continue
        east, north = enu_offset_m(lat0, lon0, lat, lon)
        if math.hypot(east, north) > MAX_SPAN_M:
            raise ValueError("the track spans more than 200 km")
        fixes.append(RiderFix(rel, east, north, accuracy))
        counts[source] = counts.get(source, 0) + 1
    if len(fixes) < 2:
        raise ValueError("the file needs at least two track points with different times")
    return Recording(fixes, skipped, counts)


def read_gpx(text: str, default_accuracy_m: float = DEFAULT_ACCURACY_M) -> Recording:
    """The track points of a GPX file as offsets from its first fix, in time order."""
    raw, skipped = _parse(text, default_accuracy_m)
    return _offsets(raw, skipped, raw[0][0], raw[0][1], raw[0][2])


def read_gpx_pair(
    first: str, second: str, default_accuracy_m: float = DEFAULT_ACCURACY_M,
) -> tuple[Recording, Recording]:
    """Two recordings of the same walk or ride, on two phones, as offsets from one shared
    origin: the first recording's first fix, and the earlier of the two start times.
    GPX times are UTC, so the two line up; they must overlap."""
    raw_a, skipped_a = _parse(first, default_accuracy_m)
    raw_b, skipped_b = _parse(second, default_accuracy_m)
    t0 = min(raw_a[0][0], raw_b[0][0])
    lat0, lon0 = raw_a[0][1], raw_a[0][2]
    a = _offsets(raw_a, skipped_a, t0, lat0, lon0)
    b = _offsets(raw_b, skipped_b, t0, lat0, lon0)
    if min(a.fixes[-1].t, b.fixes[-1].t) <= max(a.fixes[0].t, b.fixes[0].t):
        raise ValueError("the two recordings do not overlap in time")
    return a, b


def _position_at(fixes: list[RiderFix], t: float) -> tuple[float, float, float]:
    """East, north and accuracy between the fixes around t."""
    lo, hi = 0, len(fixes) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if fixes[mid].t <= t:
            lo = mid
        else:
            hi = mid
    a, b = fixes[lo], fixes[hi]
    s = min(1.0, max(0.0, (t - a.t) / (b.t - a.t))) if b.t > a.t else 0.0
    return (a.east + s * (b.east - a.east), a.north + s * (b.north - a.north),
            a.accuracy_m + s * (b.accuracy_m - a.accuracy_m))


# A 2D normal error's radius holding 68% (how Android reports accuracy) is 1.51 times
# its one-axis sigma; the distance between two such errors has median 1.18 times its sigma.
R68 = math.sqrt(-2.0 * math.log(0.32))
RAYLEIGH_MEDIAN = math.sqrt(2.0 * math.log(2.0))


def apart(a: Recording, b: Recording, step_s: float = 1.0) -> dict:
    """How far apart two phones put the rider over their shared time, against the median
    their reported accuracies predict if both are honest (read as 68% radii). Errors the
    phones share, from the sky and nearby buildings, cancel, so the true error of each is
    at least this large."""
    start, end = max(a.fixes[0].t, b.fixes[0].t), min(a.fixes[-1].t, b.fixes[-1].t)
    seps, predicted = [], []
    k = 0
    while start + k * step_s <= end + 1e-9:
        t = start + k * step_s
        ea, na, acc_a = _position_at(a.fixes, t)
        eb, nb, acc_b = _position_at(b.fixes, t)
        seps.append(math.hypot(ea - eb, na - nb))
        predicted.append(RAYLEIGH_MEDIAN * math.hypot(acc_a, acc_b) / R68)
        k += 1
    seps.sort()
    median = seps[len(seps) // 2]
    expected = sorted(predicted)[len(predicted) // 2]
    ratio = median / expected if expected > 0 else math.inf
    return {
        "shared_s": round(end - start, 1),
        "median_m": round(median, 2),
        "p95_m": round(seps[min(len(seps) - 1, int(0.95 * len(seps)))], 2),
        "predicted_median_m": round(expected, 2),
        "ratio": round(ratio, 2),
        "verdict": "optimistic" if ratio > 1.5 else ("cautious" if ratio < 0.67 else "about right"),
    }


def _recording_info(rec: Recording) -> dict:
    path = sum(math.hypot(b.east - a.east, b.north - a.north) for a, b in zip(rec.fixes, rec.fixes[1:]))
    return {
        "fixes": len(rec.fixes),
        "skipped": rec.skipped,
        "accuracy_from": rec.accuracy_from,
        "duration_s": round(rec.fixes[-1].t - rec.fixes[0].t, 3),
        "path_m": round(path, 1),
    }


_RANGE_SENSOR_KEYS = frozenset({"ble", "tof", "ble_noise_db", "tof_noise_m", "seed"})
MIN_DT_S = 0.1
MAX_DT_S = 10.0
MAX_RANGE_NOISE = 100.0
MAX_GNSS_NOISE_M = 100.0
MAX_GNSS_BIAS_M = 500.0


def _plain_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _parse_gnss_bias_en(raw: object) -> tuple[float, float]:
    """Turn an untrusted (east, north) GNSS bias pair into a bounded float tuple, or refuse it."""
    if raw is None:
        return (0.0, 0.0)
    if type(raw) not in (tuple, list) or len(raw) != 2:
        raise ValueError("gnss_bias_en must be a pair of finite numbers")
    e, n = raw
    if not (
        _plain_number(e) and -MAX_GNSS_BIAS_M <= e <= MAX_GNSS_BIAS_M
        and _plain_number(n) and -MAX_GNSS_BIAS_M <= n <= MAX_GNSS_BIAS_M
    ):
        raise ValueError(
            f"gnss_bias_en values must be finite numbers between -{MAX_GNSS_BIAS_M:g} and {MAX_GNSS_BIAS_M:g}"
        )
    return (float(e) + 0.0, float(n) + 0.0)


def _parse_range_sensor_options(raw: object) -> RangeSensor:
    """Turn an untrusted options object (from the browser) into a RangeSensor, or refuse it."""
    if type(raw) is not dict:
        raise ValueError("range_sensor options must be an object")
    if any(type(k) is not str for k in raw):
        raise ValueError("range_sensor option keys must be strings")
    unknown = sorted(set(raw) - _RANGE_SENSOR_KEYS)
    if unknown:
        raise ValueError(f"unknown range_sensor option(s): {', '.join(unknown)}")
    ble, tof = raw.get("ble", False), raw.get("tof", False)
    if not isinstance(ble, bool) or not isinstance(tof, bool):
        raise ValueError("range_sensor ble and tof must be booleans")
    if not (ble or tof):
        raise ValueError("range_sensor must enable ble, tof, or both")
    noise = {}
    for key in ("ble_noise_db", "tof_noise_m"):
        if key in raw:
            if not _plain_number(raw[key]) or raw[key] < 0 or raw[key] > MAX_RANGE_NOISE:
                raise ValueError(
                    f"range_sensor {key} must be a finite number between 0 and {MAX_RANGE_NOISE:g}"
                )
            noise[key] = float(raw[key])
    if "seed" in raw:
        if not isinstance(raw["seed"], int) or isinstance(raw["seed"], bool):
            raise ValueError("range_sensor seed must be an integer")
        noise["seed"] = raw["seed"]
    return RangeSensor(ble=ble, tof=tof, **noise)


def run_gpx(
    text: str,
    dt: float = 0.5,
    second: str | None = None,
    *,
    follow_filtered: bool = False,
    close_approach_camera_gate_m: float | None = None,
    camera: bool = False,
    camera_crop: bool = False,
    camera_detector: str | None = None,
    range_sensor: dict | None = None,
    noise_m: float = 0.0,
    seed: int = 0,
    gnss_bias_en: tuple[float, float] | list[float] | None = None,
) -> dict:
    """Read a GPX file and simulate a drone following it. Returns a trace with a summary.

    With `second`, a recording of the same ride on another phone, the first phone is
    the phone_gnss source and the second stands in for the tag (tag_gnss), and the
    summary says how far apart the two phones were.

    The keyword options are opt-in and off by default, and the default trace is the
    same as without them. `follow_filtered` and `close_approach_camera_gate_m` are the
    council's options. `camera=True` adds the simulated camera (and `camera_crop=True`
    turns on cropping around the council's expected rider position; optional
    `camera_detector` selects a measured permissive-licence recall profile from
    `sim.DETECTOR_PROFILES`; without `camera`, a gate holds the drone back whenever it
    is inside the gate distance). `range_sensor` is an object like
    {"ble": true, "tof": false}: synthetic range readings made from the true distance,
    which only inflate the estimate's uncertainty; optional `ble_noise_db` and
    `tof_noise_m` must be finite numbers in [0, 100]. `noise_m` (in [0, 100], drawn
    with `seed`) and `gnss_bias_en` (each in [-500, 500] m) add synthetic phone-GNSS
    disturbance relative to the true track. All options are checked as untrusted input.
    """
    if not _plain_number(dt) or not (MIN_DT_S <= dt <= MAX_DT_S):
        raise ValueError(f"dt must be a finite number between {MIN_DT_S:g} and {MAX_DT_S:g}")
    if not isinstance(follow_filtered, bool) or not isinstance(camera, bool):
        raise ValueError("follow_filtered and camera must be booleans")
    if not isinstance(camera_crop, bool):
        raise ValueError("camera_crop must be a boolean")
    if camera_crop and not camera:
        raise ValueError("camera_crop requires camera=True")
    if camera_detector is not None:
        if type(camera_detector) is not str or camera_detector not in DETECTOR_PROFILES:
            raise ValueError(
                f"camera_detector must be one of {', '.join(sorted(DETECTOR_PROFILES))}"
            )
        if not camera:
            raise ValueError("camera_detector requires camera=True")
        if camera_crop and DETECTOR_PROFILES[camera_detector].crop_recall is None:
            raise ValueError(
                f"camera_crop is not supported for detector profile {camera_detector!r}"
            )
    gate = close_approach_camera_gate_m
    if gate is not None and not (_plain_number(gate) and gate > 0):
        raise ValueError("close_approach_camera_gate_m must be a finite number above zero")
    if not _plain_number(noise_m) or not (0.0 <= noise_m <= MAX_GNSS_NOISE_M):
        raise ValueError(f"noise_m must be a finite number between 0 and {MAX_GNSS_NOISE_M:g}")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    bias = _parse_gnss_bias_en(gnss_bias_en)
    sensor = None if range_sensor is None else _parse_range_sensor_options(range_sensor)
    council = None
    if follow_filtered or gate is not None:
        council = Council(follow_filtered=follow_filtered, close_approach_camera_gate_m=gate)
    if second is None:
        rec, other = read_gpx(text), None
    else:
        rec, other = read_gpx_pair(text, second)
    if rec.fixes[-1].t - rec.fixes[0].t > MAX_DURATION_S:
        raise ValueError("the recording is longer than 2 hours: trim it or split it")
    cam_obj = None
    if camera:
        cam_obj = (
            Camera.for_profile(camera_detector, crop=camera_crop)
            if camera_detector is not None
            else Camera(crop=camera_crop)
        )
    trace = trace_track(
        rec.fixes, council, dt=float(dt), note=NOTE, second=other.fixes if other else None,
        camera=cam_obj, range_sensor=sensor,
        gnss_bias_en=bias, noise_m=float(noise_m), seed=seed,
    )
    trace["recording"] = _recording_info(rec)
    if other is not None:
        trace["recording"]["second"] = _recording_info(other)
        trace["recording"]["apart"] = apart(rec, other)
    return trace


def summary_lines(trace: dict) -> list[str]:
    rec, s = trace["recording"], trace["summary"]
    sources = ", ".join(f"{k} {v}" for k, v in sorted(rec["accuracy_from"].items()))
    modes = ", ".join(f"{k} {v:g} s" for k, v in s["seconds_in_mode"].items())
    near, _ = s["band_m"]
    lines = [
        f"fixes: {rec['fixes']} (skipped {rec['skipped']}); accuracy from: {sources}",
        f"recording: {rec['duration_s']:g} s, {rec['path_m']:g} m of track; "
        f"simulated every {trace['settings']['dt_s']:g} s",
    ]
    if "second" in rec:
        second, gap = rec["second"], rec["apart"]
        lines += [
            f"second phone, as the tag: {second['fixes']} fixes (skipped {second['skipped']})",
            f"the phones were apart by a median {gap['median_m']:g} m (95% within {gap['p95_m']:g} m) over "
            f"{gap['shared_s']:g} s; their reported accuracy predicts {gap['predicted_median_m']:g} m: "
            f"{gap['verdict']} (ratio {gap['ratio']:g})",
        ]
    lines += [
        f"time in each mode: {modes}",
        f"closer than the band's near edge ({near:g} m): {s.get('too_close_share', 0):.0%} of the time",
        f"distance to the rider: median {s['median_distance_m']:g} m, max {s['max_distance_m']:g} m",
        f"return-home requested: {'yes' if s['return_home_requested'] else 'no'}",
    ]
    settings = trace.get("settings") or {}
    opt_parts: list[str] = []
    if settings.get("follow_filtered") is True:
        opt_parts.append("follow_filtered")
    gate = settings.get("close_approach_camera_gate_m")
    if gate is not None:
        opt_parts.append(f"camera_gate={gate:g} m")
    cam = settings.get("camera")
    if isinstance(cam, dict) and cam.get("simulated") is True:
        detector = cam.get("detector")
        cam_details: list[str] = []
        if isinstance(detector, str) and detector:
            cam_details.append(detector)
        if cam.get("crop") is True:
            cam_details.append("crop")
        opt_parts.append(f"camera ({', '.join(cam_details)})" if cam_details else "camera")
    rs = settings.get("range_sensor")
    if isinstance(rs, dict) and (rs.get("ble") or rs.get("tof")):
        sensors = "+".join(name for name in ("ble", "tof") if rs.get(name))
        opt_parts.append(f"range_sensor={sensors}")
    gn = settings.get("gnss_noise")
    if isinstance(gn, dict) and gn.get("sigma_m"):
        opt_parts.append(f"gnss_noise={gn['sigma_m']:g} m (seed {gn.get('seed', 0)})")
    gb = settings.get("gnss_bias_en")
    if isinstance(gb, (list, tuple)) and len(gb) == 2:
        opt_parts.append(f"gnss_bias_en=({gb[0]:+g}, {gb[1]:+g}) m")
    if opt_parts:
        lines.append("options: " + ", ".join(opt_parts))
    checked = [t["range_check"] for t in trace.get("ticks", ()) if t.get("range_check") is not None]
    if checked:
        bad = sum(not rc["consistent"] for rc in checked)
        max_scale = max(rc["variance_scale"] for rc in checked)
        lines.append(f"range check: {bad} of {len(checked)} ticks inconsistent (max variance scale x{max_scale:g})")
    return lines


_NUMERIC_FLAGS = frozenset({
    "--dt", "--camera-gate", "--ble-noise-db", "--tof-noise-m",
    "--range-seed", "--noise-m", "--seed", "--gnss-bias-east", "--gnss-bias-north",
})


class _CliExit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _RecordingParser(argparse.ArgumentParser):
    def exit(self, status: int = 0, message: str | None = None) -> None:
        if message:
            self._print_message(message, sys.stderr)
        raise _CliExit(int(status))


def _bind_numeric_option_values(args: list[str]) -> list[str]:
    """Bind negative values to known numeric options so argparse does not treat them as flags."""
    out: list[str] = []
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--":
            out.extend(args[i:])
            break
        if token in _NUMERIC_FLAGS and i + 1 < len(args):
            nxt = args[i + 1]
            if nxt.startswith("-") and not nxt.startswith("--") and nxt not in ("-h", "-"):
                out.append(f"{token}={nxt}")
                i += 2
                continue
        out.append(token)
        i += 1
    return out


def _build_parser() -> _RecordingParser:
    parser = _RecordingParser(
        prog="python -m follow_me.recording",
        description="Simulate a point drone following one or two recorded GPX tracks.",
        allow_abbrev=False,
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit a replay trace as JSON")
    parser.add_argument("--dt", type=float, default=0.5, help="simulation tick length in seconds (0.1 to 10)")
    parser.add_argument("--follow-filtered", action="store_true", help="steer from the Kalman-filtered position")
    parser.add_argument("--camera", action="store_true", help="enable the simulated camera")
    parser.add_argument(
        "--camera-detector",
        choices=sorted(DETECTOR_PROFILES),
        default=None,
        help="measured permissive-licence detector recall profile (requires --camera)",
    )
    parser.add_argument("--camera-crop", action="store_true", help="crop around the expected rider (requires --camera)")
    parser.add_argument("--camera-gate", type=float, default=None, help="require camera confirmation inside this distance (m)")
    parser.add_argument("--ble", action="store_true", help="enable synthetic BLE range consistency check")
    parser.add_argument("--tof", action="store_true", help="enable synthetic ToF range consistency check")
    parser.add_argument("--ble-noise-db", type=float, default=None, help="synthetic BLE RSSI noise sigma in dB (requires --ble)")
    parser.add_argument("--tof-noise-m", type=float, default=None, help="synthetic ToF range noise sigma in m (requires --tof)")
    parser.add_argument("--range-seed", type=int, default=None, help="RNG seed for synthetic range sensors (requires --ble or --tof)")
    parser.add_argument("--noise-m", type=float, default=0.0, help="synthetic per-fix phone GNSS noise sigma in m (0 to 100)")
    parser.add_argument("--seed", type=int, default=None, help="RNG seed for synthetic phone GNSS noise (requires --noise-m > 0)")
    parser.add_argument("--gnss-bias-east", type=float, default=None, help="synthetic phone GNSS east bias in m (-500 to 500)")
    parser.add_argument("--gnss-bias-north", type=float, default=None, help="synthetic phone GNSS north bias in m (-500 to 500)")
    parser.add_argument("files", nargs="*", metavar="RECORDING.gpx", help="one or two .gpx recordings")
    return parser


def main(argv: list[str]) -> int:
    parser = _build_parser()
    try:
        ns = parser.parse_args(_bind_numeric_option_values(list(argv[1:])))
        if ns.camera_crop and not ns.camera:
            parser.error("--camera-crop requires --camera")
        if ns.camera_detector is not None and not ns.camera:
            parser.error("--camera-detector requires --camera")
        if (
            ns.camera_crop
            and ns.camera_detector is not None
            and DETECTOR_PROFILES[ns.camera_detector].crop_recall is None
        ):
            parser.error(
                f"--camera-crop is not supported with --camera-detector {ns.camera_detector}"
            )
        if ns.ble_noise_db is not None and not ns.ble:
            parser.error("--ble-noise-db requires --ble")
        if ns.tof_noise_m is not None and not ns.tof:
            parser.error("--tof-noise-m requires --tof")
        if ns.range_seed is not None and not (ns.ble or ns.tof):
            parser.error("--range-seed requires --ble or --tof")
        if ns.seed is not None and ns.noise_m == 0:
            parser.error("--seed requires --noise-m > 0")
        if len(ns.files) not in (1, 2) or not all(f.lower().endswith(".gpx") for f in ns.files):
            parser.error("provide one or two .gpx files")
    except _CliExit as exc:
        return exc.status

    range_sensor: dict[str, object] | None = None
    if ns.ble or ns.tof:
        range_sensor = {"ble": ns.ble, "tof": ns.tof}
        if ns.ble_noise_db is not None:
            range_sensor["ble_noise_db"] = ns.ble_noise_db
        if ns.tof_noise_m is not None:
            range_sensor["tof_noise_m"] = ns.tof_noise_m
        if ns.range_seed is not None:
            range_sensor["seed"] = ns.range_seed

    gnss_bias_en: tuple[float, float] | None = None
    if ns.gnss_bias_east is not None or ns.gnss_bias_north is not None:
        gnss_bias_en = (
            0.0 if ns.gnss_bias_east is None else ns.gnss_bias_east,
            0.0 if ns.gnss_bias_north is None else ns.gnss_bias_north,
        )

    try:
        texts = [Path(f).read_text(encoding="utf-8") for f in ns.files]
        trace = run_gpx(
            texts[0],
            dt=ns.dt,
            second=texts[1] if len(texts) == 2 else None,
            follow_filtered=ns.follow_filtered,
            close_approach_camera_gate_m=ns.camera_gate,
            camera=ns.camera,
            camera_crop=ns.camera_crop,
            camera_detector=ns.camera_detector,
            range_sensor=range_sensor,
            noise_m=ns.noise_m,
            seed=0 if ns.seed is None else ns.seed,
            gnss_bias_en=gnss_bias_en,
        )
        if ns.as_json:
            output = json.dumps(trace, separators=(",", ":"), allow_nan=False)
        else:
            output = "\n".join(summary_lines(trace))
    except (OSError, UnicodeDecodeError, ValueError, OverflowError) as e:
        print(f"could not use the recording: {e}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

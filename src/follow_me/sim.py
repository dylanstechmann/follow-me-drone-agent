"""Kinematic follow simulation: a point drone that turns and moves as the council commands.

This is not a flight simulator. There is no physics, wind, autopilot, battery or
camera. The drone is a point in a flat local frame, in meters east and north of the
track's first fix. Each tick it turns at a limited rate and moves along its nose at a
limited speed, scaled by the council's normalized commands. Climb is ignored, and a
return-home request is recorded, not flown. The limits are placeholders.

It closes the loop: where the drone goes changes what the next reading says. That
lets the follow logic be tested against a rider who moves, and lets a recorded track
be replayed. It does not stand in for the SITL gate in docs/build-plan.md.
"""

import math
import random
import statistics
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from follow_me.companion import offset_estimate
from follow_me.context import Conditions
from follow_me.controller import Command, Detection
from follow_me.council import Council, TickResult
from follow_me.fusion import Reading
from follow_me.motion import Pose, to_body, to_local
from follow_me.range_only import (
    DEFAULT_PATH_LOSS_N,
    DEFAULT_RSSI_SIGMA_DB,
    DEFAULT_TOF_MAX_RANGE_M,
    DEFAULT_TOF_SIGMA_M,
    DEFAULT_TX_POWER_DBM,
    RangeReading,
    rssi_to_range,
    tof_range,
)
from follow_me.replay import TRACE_FORMAT, trace_settings, trace_tick
from follow_me.sources import camera_estimate

PERSON_HEIGHT_M = 1.75  # the default in sources.estimate_to_detection
EPS = 1e-9
EXAMPLE_NOTE = (
    "A made-up ride, not a recording: invented positions and accuracies, one fix a "
    "second, chosen to show each mode. The drone is simulated, with placeholder limits; "
    "it is not a flight simulator."
)


@dataclass(frozen=True)
class Limits:
    """Map normalized commands to motion. Placeholders: an autopilot would set these."""

    max_speed_mps: float = 10.0
    max_yaw_rate_dps: float = 90.0


# How often the person detector (YOLOX-Nano at a 0.35 score) found people in 500 COCO
# validation photos, by the person's height in its 416-pixel input: (height px, share
# found). All people, partly hidden ones included, so a rider in clear view is found
# somewhat more often. Measured with tools/detector_recall.py on 2026-10-27; see
# docs/camera.md. Heights are bin middles; beyond the last point the share stays level.
MEASURED_RECALL = (
    (4.0, 0.01), (10.0, 0.01), (14.0, 0.05), (20.0, 0.12), (28.0, 0.31),
    (40.0, 0.46), (56.0, 0.64), (80.0, 0.68), (112.0, 0.84), (160.0, 0.89),
)
# The same photos, run once per drawn person on a square crop around them (three times
# their height, at least 160 pixels, inside the photo), enlarged to the input: what a
# crop gives a camera with no spare pixels. Indexed like MEASURED_RECALL, by height in
# the whole-photo input. Neighbouring values that fell were pooled (8 to 16 px: 53% of
# 87 and 47% of 118), and the crops were centred on the drawn box, so it is an upper bound.
MEASURED_RECALL_CROP = (
    (4.0, 0.22), (10.0, 0.50), (14.0, 0.50), (20.0, 0.57), (28.0, 0.66),
    (40.0, 0.70), (56.0, 0.73), (80.0, 0.79), (112.0, 0.84), (160.0, 0.89),
)
INPUT_FRAME_PX = 312.0  # a 4:3 frame's height in the detector's 416-pixel input
CROP_TIMES = 3.0  # a crop's side, in the expected rider's heights
CROP_MIN = 160.0 / 480.0  # and at least 160 pixels of a 480-pixel frame, as a share of its height


@dataclass(frozen=True)
class DetectorProfile:
    """Measured permissive-licence person-detector recall profile (COCO val2017, score >= 0.35).

    Height-bin midpoints are in 416-equivalent pixels so all models share one distance scale
    (`INPUT_FRAME_PX = 312.0` for a 4:3 frame). Verified bin-by-bin against
    `docs/benchmarks/colab-detector-bakeoff.json` in `tests/test_colab_benchmarks.py`.
    """

    name: str
    label: str
    license: str
    input_px: int
    recall: tuple[tuple[float, float], ...]
    crop_recall: tuple[tuple[float, float], ...] | None


# Exact recall curves from docs/benchmarks/colab-detector-bakeoff.json (COCO val2017,
# seed=2026, 500 photos, 1,950 people, score >= 0.35). Excludes yolox_nano_int8_dyn
# (collapsed to 0.15% recall under naive dynamic QUInt8 quantization).
DETECTOR_PROFILES: Mapping[str, DetectorProfile] = MappingProxyType({
    "yolox_nano": DetectorProfile(
        name="yolox_nano",
        label="YOLOX-Nano (Apache-2.0, Colab)",
        license="Apache-2.0",
        input_px=416,
        recall=(
            (4.0, 0.0), (10.0, 0.0115), (14.0, 0.0508), (20.0, 0.1202), (28.0, 0.3053),
            (40.0, 0.4589), (56.0, 0.6564), (80.0, 0.6778), (112.0, 0.8303), (160.0, 0.8994),
        ),
        crop_recall=(
            (4.0, 0.1905), (10.0, 0.5287), (14.0, 0.4661), (20.0, 0.5902), (28.0, 0.6565),
            (40.0, 0.7013), (56.0, 0.7423), (80.0, 0.7852), (112.0, 0.8424), (160.0, 0.8793),
        ),
    ),
    "yolox_tiny": DetectorProfile(
        name="yolox_tiny",
        label="YOLOX-Tiny FP32 (Apache-2.0)",
        license="Apache-2.0",
        input_px=416,
        recall=(
            (4.0, 0.0095), (10.0, 0.0345), (14.0, 0.1186), (20.0, 0.2186), (28.0, 0.4351),
            (40.0, 0.5801), (56.0, 0.7117), (80.0, 0.7778), (112.0, 0.8848), (160.0, 0.9396),
        ),
        crop_recall=(
            (4.0, 0.2286), (10.0, 0.5402), (14.0, 0.5085), (20.0, 0.6284), (28.0, 0.7099),
            (40.0, 0.7532), (56.0, 0.7914), (80.0, 0.8556), (112.0, 0.903), (160.0, 0.9235),
        ),
    ),
    "yolox_tiny_int8": DetectorProfile(
        name="yolox_tiny_int8",
        label="YOLOX-Tiny INT8 (Apache-2.0)",
        license="Apache-2.0",
        input_px=416,
        recall=(
            (4.0, 0.0095), (10.0, 0.023), (14.0, 0.1102), (20.0, 0.1858), (28.0, 0.4046),
            (40.0, 0.5541), (56.0, 0.7117), (80.0, 0.7778), (112.0, 0.897), (160.0, 0.9396),
        ),
        crop_recall=(
            (4.0, 0.181), (10.0, 0.5057), (14.0, 0.5), (20.0, 0.6448), (28.0, 0.7405),
            (40.0, 0.7576), (56.0, 0.7975), (80.0, 0.8556), (112.0, 0.9212), (160.0, 0.9215),
        ),
    ),
    "yolox_s": DetectorProfile(
        name="yolox_s",
        label="YOLOX-S 640 (Apache-2.0)",
        license="Apache-2.0",
        input_px=640,
        recall=(
            (4.0, 0.019), (10.0, 0.2184), (14.0, 0.2797), (20.0, 0.4699), (28.0, 0.6718),
            (40.0, 0.7403), (56.0, 0.8098), (80.0, 0.8519), (112.0, 0.903), (160.0, 0.9316),
        ),
        crop_recall=(
            (4.0, 0.2571), (10.0, 0.4828), (14.0, 0.4915), (20.0, 0.6393), (28.0, 0.7405),
            (40.0, 0.7619), (56.0, 0.816), (80.0, 0.8667), (112.0, 0.9273), (160.0, 0.9095),
        ),
    ),
    "ssdlite320": DetectorProfile(
        name="ssdlite320",
        label="SSDLite320 (BSD-3-Clause, whole-frame)",
        license="BSD-3-Clause",
        input_px=320,
        recall=(
            (4.0, 0.0), (10.0, 0.0), (14.0, 0.0085), (20.0, 0.0109), (28.0, 0.0),
            (40.0, 0.0606), (56.0, 0.1779), (80.0, 0.5407), (112.0, 0.7758), (160.0, 0.9195),
        ),
        crop_recall=None,
    ),
})


def recall_at(height_px: float, curve: tuple = MEASURED_RECALL) -> float:
    """The share of people found at a height on screen, between the curve's points."""
    if height_px <= curve[0][0]:
        return curve[0][1]
    for (h0, r0), (h1, r1) in zip(curve, curve[1:]):
        if height_px <= h1:
            return r0 + (r1 - r0) * (height_px - h0) / (h1 - h0)
    return curve[-1][1]


@dataclass(frozen=True)
class Camera:
    """A simulated camera on the drone's nose, standing in for the person detector.

    Each tick it sees the rider only inside the council's field of view and its range
    limit, and only as often as the detector found people of the rider's height on
    screen (`recall`, measured on COCO photos). It makes the box a detector would, with
    the error sources.camera_estimate assumes, and passes the box through that function.

    Opt-in synthetic bystander/false-positive injection (`false_positive_rate > 0`):
    disabled by default. Exists strictly to test in simulation that the council's
    outlier gate rejects an accidental false-positive camera detection (for example a
    non-consenting bystander passing through view). Privacy boundary (per AGENTS.md):
    uses synthetic coordinate offsets only; never tracks, identifies, or records any
    real bystander.
    """

    max_range_m: float = 60.0
    bearing_sigma_rad: float = 0.05  # placeholders, as in sources.camera_estimate
    range_sigma_frac: float = 0.15
    recall: tuple = MEASURED_RECALL
    frame_px: float = INPUT_FRAME_PX  # more models a camera with spare pixels to zoom into
    # Crop around where the council last placed the rider, enlarged to the input, as the
    # page does around the rider's last box. Without spare pixels: crop_recall applies.
    crop: bool = False
    crop_recall: tuple = MEASURED_RECALL_CROP
    seed: int = 1
    false_positive_rate: float = 0.0
    false_positive_offset_m: tuple[float, float] = (6.0, 6.0)
    detector_profile: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.crop, bool):
            raise ValueError("crop must be a boolean")
        if (
            isinstance(self.false_positive_rate, bool)
            or not math.isfinite(self.false_positive_rate)
            or not (0.0 <= self.false_positive_rate <= 1.0)
        ):
            raise ValueError("false_positive_rate must be finite and in [0, 1]")
        ox, oy = self.false_positive_offset_m
        if not (math.isfinite(ox) and math.isfinite(oy)):
            raise ValueError("false_positive_offset_m must be finite")
        if self.detector_profile is not None:
            if type(self.detector_profile) is not str or self.detector_profile not in DETECTOR_PROFILES:
                raise ValueError(
                    f"unknown detector_profile {self.detector_profile!r}; "
                    f"expected one of {', '.join(sorted(DETECTOR_PROFILES))}"
                )
            profile = DETECTOR_PROFILES[self.detector_profile]
            if self.crop and profile.crop_recall is None:
                raise ValueError(
                    f"detector profile {self.detector_profile!r} has no measured crop_recall curve"
                )
            expected_crop = profile.crop_recall if profile.crop_recall is not None else profile.recall
            if self.recall != profile.recall or self.crop_recall != expected_crop:
                raise ValueError(
                    f"detector_profile {self.detector_profile!r} requires matching recall/crop_recall curves; "
                    f"use Camera.for_profile({self.detector_profile!r})"
                )

    @classmethod
    def for_profile(cls, name: str, *, crop: bool = False, **kwargs) -> "Camera":
        """Construct a Camera using one of the measured permissive-licence DETECTOR_PROFILES."""
        if type(name) is not str or name not in DETECTOR_PROFILES:
            raise ValueError(
                f"unknown detector profile {name!r}; "
                f"expected one of {', '.join(sorted(DETECTOR_PROFILES))}"
            )
        if not isinstance(crop, bool):
            raise ValueError("crop must be a boolean")
        profile = DETECTOR_PROFILES[name]
        if crop and profile.crop_recall is None:
            raise ValueError(f"detector profile {name!r} has no measured crop_recall curve")
        return cls(
            recall=profile.recall,
            crop_recall=profile.crop_recall if profile.crop_recall is not None else profile.recall,
            crop=crop,
            detector_profile=name,
            **kwargs,
        )


@dataclass(frozen=True)
class RangeSensor:
    """Opt-in simulated range-only sensors (BLE RSSI and/or short-range ToF).

    Computes scalar distance readings from the true rider-to-drone separation and
    passes them into council.tick(range_readings=...) as a consistency check.
    Off by default; never casts a 2D bearing vote.
    """

    ble: bool = True
    tx_power_dbm: float = DEFAULT_TX_POWER_DBM
    path_loss_n: float = DEFAULT_PATH_LOSS_N
    rssi_sigma_db: float = DEFAULT_RSSI_SIGMA_DB
    ble_noise_db: float = 0.0
    tof: bool = False
    tof_sigma_m: float = DEFAULT_TOF_SIGMA_M
    tof_max_range_m: float = DEFAULT_TOF_MAX_RANGE_M
    tof_noise_m: float = 0.0
    seed: int = 2

    def __post_init__(self) -> None:
        if not (math.isfinite(self.tx_power_dbm) and math.isfinite(self.path_loss_n) and self.path_loss_n > 0):
            raise ValueError("invalid BLE path-loss settings")
        if not (math.isfinite(self.rssi_sigma_db) and self.rssi_sigma_db > 0):
            raise ValueError("rssi_sigma_db must be finite and positive")
        if not (math.isfinite(self.ble_noise_db) and self.ble_noise_db >= 0):
            raise ValueError("ble_noise_db must be finite and non-negative")
        if not (math.isfinite(self.tof_sigma_m) and self.tof_sigma_m > 0):
            raise ValueError("tof_sigma_m must be finite and positive")
        if not (math.isfinite(self.tof_max_range_m) and self.tof_max_range_m > 0):
            raise ValueError("tof_max_range_m must be finite and positive")
        if not (math.isfinite(self.tof_noise_m) and self.tof_noise_m >= 0):
            raise ValueError("tof_noise_m must be finite and non-negative")


@dataclass(frozen=True)
class RiderFix:
    """One fix from the rider's phone, as an offset from the track's first fix."""

    t: float  # seconds since the first fix
    east: float  # meters east of the first fix
    north: float  # meters north of the first fix
    accuracy_m: float  # reported 1-sigma horizontal accuracy


# The simulated drone's state is its pose: meters east and north, heading clockwise from north.
DroneState = Pose


@dataclass(frozen=True)
class SimTick:
    t: float
    drone: DroneState  # where the drone was when the tick was decided
    rider: tuple[float, float]  # where the track puts the rider at t, east and north
    readings: list[Reading]
    result: TickResult
    flown: Command  # what the drone did: the council's command, or the one it held
    second: tuple[float, float] | None = None  # where a second phone's track was, if one was given

    @property
    def distance(self) -> float:
        return math.hypot(self.rider[0] - self.drone.east, self.rider[1] - self.drone.north)


def follow_band(council: Council, person_height_m: float = PERSON_HEIGHT_M) -> tuple[float, float]:
    """The distances between which the controller asks neither to approach nor to back off."""
    ctrl = council.controller
    k = person_height_m / (2.0 * math.tan(council.vfov_rad / 2.0))
    near = k / (ctrl.target_height + ctrl.deadband)
    low = ctrl.target_height - ctrl.deadband
    return near, (k / low if low > 0 else math.inf)


def default_start(fixes: list[RiderFix], council: Council) -> DroneState:
    """Mid-band behind the rider's first fix, facing the rider.

    Behind means against the direction to the first fix 10 m away, so GNSS jitter
    while standing does not set it. A rider who never moves 10 m faces the drone north.
    """
    near, far = follow_band(council)
    d = (near + far) / 2.0
    first = fixes[0]
    heading = 0.0
    for f in fixes[1:]:
        de, dn = f.east - first.east, f.north - first.north
        if math.hypot(de, dn) >= 10.0:
            heading = math.degrees(math.atan2(de, dn)) % 360.0
            break
    h = math.radians(heading)
    return DroneState(first.east - d * math.sin(h), first.north - d * math.cos(h), heading)


def example_track() -> list[RiderFix]:
    """A made-up 145 s ride for the website: standing, riding with turns, a stretch with
    weak fixes, a 15 s gap with no fixes, then a stop. One fix a second."""
    # (last second of the leg, speed in m/s, heading in degrees, accuracy in m or None for no fix)
    legs = [
        (10, 0.0, 0.0, 2.0),
        (50, 3.0, 0.0, 2.0),
        (80, 3.0, 90.0, 4.0),
        (95, 3.0, 90.0, None),
        (130, 2.5, 135.0, 2.0),
        (145, 0.0, 135.0, 2.0),
    ]
    fixes = []
    east = north = heading = 0.0
    leg = 0
    for t in range(legs[-1][0] + 1):
        while t > legs[leg][0]:
            leg += 1
        _, speed, target, accuracy = legs[leg]
        heading += max(-22.5, min(22.5, (target - heading + 540.0) % 360.0 - 180.0))  # turn over a few seconds
        east += speed * math.sin(math.radians(heading))
        north += speed * math.cos(math.radians(heading))
        if accuracy is not None:
            fixes.append(RiderFix(float(t), round(east, 2), round(north, 2), accuracy))
    return fixes


def _is_finite_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _check(fixes: list[RiderFix], dt: float) -> None:
    if not _is_finite_number(dt) or dt <= 0:
        raise ValueError("dt must be positive")
    if len(fixes) < 2:
        raise ValueError("need at least two fixes")
    for a, b in zip(fixes, fixes[1:]):
        if b.t <= a.t:
            raise ValueError("fix times must increase")
    if any(f.accuracy_m <= 0 for f in fixes):
        raise ValueError("accuracy_m must be positive")


def _rider_at(fixes: list[RiderFix], i: int, t: float) -> tuple[float, float]:
    """The track between fix i and the next, at time t."""
    a = fixes[i]
    if i + 1 == len(fixes):
        return a.east, a.north
    b = fixes[i + 1]
    s = min(1.0, max(0.0, (t - a.t) / (b.t - a.t)))
    return a.east + s * (b.east - a.east), a.north + s * (b.north - a.north)


def crop_holds(council: Council, drone: DroneState, expected: tuple[float, float], x: float, y: float) -> bool:
    """Whether a square crop around where the council expects the rider (east, north)
    holds the rider, who is at x, y in the drone's frame. Positions and the crop's side
    are in frame heights; the crop is centred on the expected rider."""
    ex, ey = to_body(drone, expected[0] - drone.east, expected[1] - drone.north)
    if ex <= 0.5 or x <= 0.5:
        return False
    per_m = PERSON_HEIGHT_M / (2.0 * math.tan(council.vfov_rad / 2.0))  # frame heights x meters
    side = max(CROP_TIMES * per_m / math.hypot(ex, ey), CROP_MIN)
    if side >= 1.0:  # the rider is close: the crop would be the whole frame
        return False
    aspect = math.tan(council.hfov_rad / 2.0) / math.tan(council.vfov_rad / 2.0)
    across = lambda bx, by: (0.5 - math.atan2(by, bx) / council.hfov_rad) * aspect
    return abs(across(x, y) - across(ex, ey)) <= side / 2.0 and per_m / math.hypot(x, y) <= side


def _camera_box_reading(
    camera: Camera, rng: random.Random, council: Council, distance: float, bearing: float
) -> Reading:
    seen_range = distance * max(0.2, 1.0 + rng.gauss(0.0, camera.range_sigma_frac))
    seen_bearing = bearing + rng.gauss(0.0, camera.bearing_sigma_rad)
    box = Detection(
        cx=0.5 - seen_bearing / council.hfov_rad,
        cy=0.5,
        height=PERSON_HEIGHT_M / (2.0 * seen_range * math.tan(council.vfov_rad / 2.0)),
    )
    est = camera_estimate(
        box, council.hfov_rad, council.vfov_rad,
        bearing_sigma_rad=camera.bearing_sigma_rad, range_sigma_frac=camera.range_sigma_frac,
    )
    return Reading("camera", est)


def _camera_reading(
    camera: Camera, rng: random.Random, council: Council, drone: DroneState, rider: tuple[float, float],
    expected: tuple[float, float] | None = None,
) -> Reading | None:
    x, y = to_body(drone, rider[0] - drone.east, rider[1] - drone.north)
    if camera.false_positive_rate > 0.0 and rng.random() < camera.false_positive_rate:
        ox, oy = camera.false_positive_offset_m
        bx, by = x + ox, y + oy
        b_dist, b_bearing = math.hypot(bx, by), math.atan2(by, bx)
        if 0.5 <= b_dist <= camera.max_range_m and abs(b_bearing) <= council.hfov_rad / 2.0:
            return _camera_box_reading(camera, rng, council, b_dist, b_bearing)
        return None
    distance, bearing = math.hypot(x, y), math.atan2(y, x)
    if distance < 0.5 or distance > camera.max_range_m or abs(bearing) > council.hfov_rad / 2.0:
        return None
    height_px = camera.frame_px * PERSON_HEIGHT_M / (2.0 * distance * math.tan(council.vfov_rad / 2.0))
    curve = camera.recall
    if camera.crop and expected is not None and crop_holds(council, drone, expected, x, y):
        curve = camera.crop_recall
    if rng.random() >= recall_at(height_px, curve):
        return None
    return _camera_box_reading(camera, rng, council, distance, bearing)


def _range_readings(
    sensor: RangeSensor,
    rng: random.Random,
    drone: DroneState,
    rider: tuple[float, float],
) -> list[RangeReading]:
    true_dist = max(0.1, math.hypot(rider[0] - drone.east, rider[1] - drone.north))
    out: list[RangeReading] = []
    if sensor.ble:
        rssi = sensor.tx_power_dbm - 10.0 * sensor.path_loss_n * math.log10(true_dist)
        if sensor.ble_noise_db > 0.0:
            rssi += rng.gauss(0.0, sensor.ble_noise_db)
        out.append(
            rssi_to_range(
                rssi,
                tx_power_dbm=sensor.tx_power_dbm,
                path_loss_n=sensor.path_loss_n,
                rssi_sigma_db=sensor.rssi_sigma_db,
            )
        )
    if sensor.tof:
        measured = true_dist + (rng.gauss(0.0, sensor.tof_noise_m) if sensor.tof_noise_m > 0.0 else 0.0)
        if measured > 0.0:
            reading = tof_range(measured, sigma_m=sensor.tof_sigma_m, max_range_m=sensor.tof_max_range_m)
            if reading is not None:
                out.append(reading)
    return out


def _clamp1(v: float) -> float:
    return max(-1.0, min(1.0, v))


def _move(drone: DroneState, cmd: Command, limits: Limits, dt: float) -> DroneState:
    # Yaw + turns right, which is clockwise, so the heading grows.
    heading = (drone.heading_deg + _clamp1(cmd.yaw) * limits.max_yaw_rate_dps * dt) % 360.0
    speed = _clamp1(cmd.forward) * limits.max_speed_mps
    h = math.radians(heading)
    return DroneState(
        drone.east + speed * math.sin(h) * dt,
        drone.north + speed * math.cos(h) * dt,
        heading,
    )


def simulate(
    fixes: list[RiderFix],
    council: Council | None = None,
    dt: float = 0.5,
    limits: Limits = Limits(),
    start: DroneState | None = None,
    max_age_s: float = 2.0,
    noise_m: float = 0.0,
    seed: int = 0,
    camera: Camera | None = None,
    second: list[RiderFix] | None = None,
    range_sensor: RangeSensor | None = None,
    gnss_bias_en: tuple[float, float] = (0.0, 0.0),
) -> list[SimTick]:
    """Fly the point drone after the rider, one council tick every dt seconds.

    Each tick uses the latest fix no older than max_age_s, seen from where the drone
    is, as a phone_gnss reading carrying the fix's age. An older fix gives no reading,
    as in companion.py. While the mode machine allows it (dead reckoning), the drone
    keeps flying the last command from a tick that had an estimate.

    noise_m adds made-up Gaussian error to each fix, drawn once per fix from `seed`,
    to test how the follow logic copes with a noisy receiver. The track stays the truth.
    gnss_bias_en optionally shifts phone_gnss fixes relative to the true rider track to
    simulate an overconfident/drifting receiver. A `camera` adds a camera reading on
    each tick the rider is in view. A `second` track, the same ride recorded on another
    phone, stands in for the tag: its fixes become tag_gnss readings, and the rider is
    taken to be midway between the two tracks wherever both have fixes. `range_sensor`
    optionally supplies BLE/ToF range-only consistency readings.
    """
    _check(fixes, dt)
    if not _is_finite_number(noise_m) or noise_m < 0:
        raise ValueError("noise_m must be finite and not negative")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    if (
        not isinstance(gnss_bias_en, (tuple, list))
        or len(gnss_bias_en) != 2
        or not (_is_finite_number(gnss_bias_en[0]) and _is_finite_number(gnss_bias_en[1]))
    ):
        raise ValueError("gnss_bias_en must be a pair of finite numbers")
    noise_m = float(noise_m)
    bias_e, bias_n = float(gnss_bias_en[0]), float(gnss_bias_en[1])
    council = council or Council()
    drone = start or default_start(fixes, council)
    rng = random.Random(seed)
    errors = [(rng.gauss(0.0, noise_m), rng.gauss(0.0, noise_m)) if noise_m else (0.0, 0.0) for _ in fixes]
    camera_rng = random.Random(camera.seed) if camera else None
    range_rng = random.Random(range_sensor.seed) if range_sensor else None
    if second is not None:
        _check(second, dt)
    j = 0
    held = Command(0.0, 0.0, 0.0)
    expected = None  # where the council last placed the rider, east and north, for a crop
    ticks = []
    t0 = fixes[0].t
    i = 0
    for k in range(int((fixes[-1].t - t0) / dt + EPS) + 1):
        t = t0 + k * dt
        while i + 1 < len(fixes) and fixes[i + 1].t <= t + EPS:
            i += 1
        fix = fixes[i]
        readings = []
        if t - fix.t <= max_age_s + EPS:
            de, dn = errors[i]
            obs_e = fix.east + de + bias_e if (bias_e or bias_n) else fix.east + de
            obs_n = fix.north + dn + bias_n if (bias_e or bias_n) else fix.north + dn
            est = offset_estimate(
                obs_e - drone.east, obs_n - drone.north, fix.accuracy_m, drone.heading_deg
            )
            readings.append(Reading("phone_gnss", est, age_s=max(0.0, t - fix.t)))
        rider = _rider_at(fixes, i, t)
        other = None
        if second is not None:
            while j + 1 < len(second) and second[j + 1].t <= t + EPS:
                j += 1
            tag = second[j]
            if 0.0 <= t - tag.t <= max_age_s + EPS:
                est = offset_estimate(
                    tag.east - drone.east, tag.north - drone.north, tag.accuracy_m, drone.heading_deg
                )
                readings.append(Reading("tag_gnss", est, age_s=t - tag.t))
            if second[0].t <= t <= second[-1].t:
                other = _rider_at(second, j, t)
                rider = ((rider[0] + other[0]) / 2.0, (rider[1] + other[1]) / 2.0)
        if camera is not None:
            seen = _camera_reading(camera, camera_rng, council, drone, rider, expected)
            if seen is not None:
                readings.append(seen)
        range_readings = (
            _range_readings(range_sensor, range_rng, drone, rider) if range_sensor is not None else None
        )
        result = council.tick(
            readings, Conditions(), now=t, pose=drone, range_readings=range_readings or None
        )
        if result.estimate is not None:
            expected = to_local(drone, result.estimate)
        if result.estimate is not None:
            held = result.command
        flown = held if result.hold_last_command else result.command
        ticks.append(SimTick(t, drone, rider, readings, result, flown, other))
        drone = _move(drone, flown, limits, dt)
    return ticks


def summarize(ticks: list[SimTick], council: Council, dt: float) -> dict:
    """Time in each mode, and how far the drone stayed from the rider's track."""
    near, far = follow_band(council)
    distances = [s.distance for s in ticks]
    seconds: dict[str, float] = {}
    for s in ticks:
        seconds[s.result.mode.value] = seconds.get(s.result.mode.value, 0.0) + dt
    return {
        "duration_s": round(ticks[-1].t - ticks[0].t, 3),
        "seconds_in_mode": {mode: round(v, 3) for mode, v in seconds.items()},
        "band_m": [round(near, 2), round(far, 2)],
        "in_band_share": round(sum(near <= d <= far for d in distances) / len(distances), 4),
        "too_close_share": round(sum(d < near for d in distances) / len(distances), 4),
        "camera_share": round(sum(any(r.source == "camera" for r in s.readings) for s in ticks) / len(ticks), 4),
        "median_distance_m": round(statistics.median(distances), 2),
        "min_distance_m": round(min(distances), 2),
        "max_distance_m": round(max(distances), 2),
        "return_home_requested": any(s.result.request_return_home for s in ticks),
    }


def _round(value: float, digits: int = 2) -> float:
    return round(value, digits)


def _round_nonzero(value: float, digits: int = 3) -> float:
    rounded = _round(value, digits)
    if value != 0.0 and rounded == 0.0:
        return float(value)
    return rounded + 0.0


def trace_track(
    fixes: list[RiderFix],
    council: Council | None = None,
    dt: float = 0.5,
    limits: Limits = Limits(),
    note: str = "",
    camera: Camera | None = None,
    second: list[RiderFix] | None = None,
    range_sensor: RangeSensor | None = None,
    gnss_bias_en: tuple[float, float] = (0.0, 0.0),
    noise_m: float = 0.0,
    seed: int = 0,
) -> dict:
    """Simulate a track and return a trace the replay viewer reads, with the drone's world."""
    council = council or Council()
    ticks = simulate(
        fixes, council, dt, limits, noise_m=noise_m, seed=seed, camera=camera, second=second,
        range_sensor=range_sensor, gnss_bias_en=gnss_bias_en,
    )
    out = []
    for s in ticks:
        log_tick = {
            "t": s.t,
            "readings": [
                {"source": r.source, "x": r.estimate.x, "y": r.estimate.y,
                 "variance": r.estimate.variance, "reliability": r.reliability}
                for r in s.readings
            ],
        }
        entry = trace_tick(log_tick, s.t, s.result)
        entry["world"] = {
            "drone": [_round(s.drone.east), _round(s.drone.north), _round(s.drone.heading_deg, 1)],
            "rider": [_round(s.rider[0]), _round(s.rider[1])],
            "distance": _round(s.distance),
            "flown": {
                "yaw": _round(s.flown.yaw, 4),
                "forward": _round(s.flown.forward, 4),
            },
        }
        if s.second is not None:
            entry["world"]["second"] = [_round(s.second[0]), _round(s.second[1])]
        out.append(entry)
    settings = trace_settings(council)
    settings.update({
        "dt_s": dt,
        "max_speed_mps": limits.max_speed_mps,
        "max_yaw_rate_dps": limits.max_yaw_rate_dps,
    })
    if camera is not None:  # opt-in only, so default traces keep their exact keys
        cam_settings: dict[str, bool | str] = {"simulated": True}
        if camera.crop:
            cam_settings["crop"] = True
        if camera.detector_profile is not None:
            cam_settings["detector"] = camera.detector_profile
        settings["camera"] = cam_settings
    if range_sensor is not None:
        settings["range_sensor"] = {
            "ble": bool(range_sensor.ble),
            "tof": bool(range_sensor.tof),
            "ble_noise_db": _round(range_sensor.ble_noise_db, 3),
            "tof_noise_m": _round(range_sensor.tof_noise_m, 3),
            "seed": int(range_sensor.seed),
            "synthetic": True,
        }
    bias_e, bias_n = float(gnss_bias_en[0]), float(gnss_bias_en[1])
    if bias_e != 0.0 or bias_n != 0.0:
        settings["gnss_bias_en"] = [_round_nonzero(bias_e, 3), _round_nonzero(bias_n, 3)]
    if noise_m > 0.0:
        settings["gnss_noise"] = {
            "sigma_m": _round_nonzero(float(noise_m), 3),
            "seed": int(seed),
            "synthetic": True,
        }
    return {
        "format": TRACE_FORMAT,
        "kind": "simulation",
        "note": note,
        "settings": settings,
        "summary": summarize(ticks, council, dt),
        "ticks": out,
    }

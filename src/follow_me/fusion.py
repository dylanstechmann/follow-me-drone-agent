"""Council fusion: combine per-source estimates of the rider's position.

Coordinates are meters in the drone body frame: +x forward, +y left.
Each source reports an isotropic variance (m^2). A reliability multiplier
(from context, see context.py) scales how much information a source contributes.
"""

import math
from dataclasses import dataclass

# Squared distance in units of variance, roughly a chi-square bound for 2 degrees of freedom.
DEFAULT_GATE = 9.0


@dataclass(frozen=True)
class Estimate:
    x: float  # meters forward of the drone
    y: float  # meters left of the drone
    variance: float  # m^2, isotropic

    def __post_init__(self) -> None:
        if (
            isinstance(self.x, bool)
            or isinstance(self.y, bool)
            or not (math.isfinite(self.x) and math.isfinite(self.y))
        ):
            raise ValueError("estimate coordinates must be finite")
        if isinstance(self.variance, bool) or not math.isfinite(self.variance) or self.variance <= 0:
            raise ValueError("estimate variance must be finite and positive")

    @property
    def range(self) -> float:
        return math.hypot(self.x, self.y)

    @property
    def bearing(self) -> float:
        """Radians, positive = left of the drone's nose."""
        return math.atan2(self.y, self.x)


@dataclass(frozen=True)
class Reading:
    source: str
    estimate: Estimate
    reliability: float = 1.0  # 0 disables the source; context scales this
    # Seconds since the measurement was taken. A source slower than the loop, such as
    # a phone's 1 Hz fix, repeats its last measurement with a growing age.
    age_s: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.reliability, bool) or not math.isfinite(self.reliability) or self.reliability < 0:
            raise ValueError("reading reliability must be finite and non-negative")
        if isinstance(self.age_s, bool) or not math.isfinite(self.age_s) or self.age_s < 0:
            raise ValueError("reading age_s must be finite and non-negative")


@dataclass(frozen=True)
class FuseReport:
    """What fusion did with each reading, for logs and the replay viewer."""

    estimate: Estimate | None
    reference: tuple[float, float] | None  # the gate centre; None when no reading was active
    status: tuple[str, ...]  # one per input reading, in order: "kept", "rejected" or "off"
    age_s: float | None = None  # the kept readings' ages, weighted as in the fused estimate


def fuse(readings: list[Reading], gate: float = DEFAULT_GATE) -> Estimate | None:
    """Return one fused estimate, or None when no consensus exists.

    Readings far from a reliability-weighted median reference are rejected. The
    gate is a squared distance in units of variance, roughly a chi-square bound
    for 2 degrees of freedom. The rest are combined by inverse-variance weighting.
    """
    return fuse_report(readings, gate).estimate


def fuse_report(readings: list[Reading], gate: float = DEFAULT_GATE) -> FuseReport:
    """Fuse, and say which readings were kept, rejected by the gate, or off (zero reliability)."""
    if isinstance(gate, bool) or not math.isfinite(gate) or gate < 0:
        raise ValueError("fusion gate must be finite and non-negative")
    status = ["off"] * len(readings)
    active = [i for i, r in enumerate(readings) if r.reliability > 0]
    if not active:
        return FuseReport(None, None, tuple(status))
    ref = _reference([readings[i] for i in active])
    kept = []
    for i in active:
        if _inside_gate(readings[i], ref, gate):
            status[i] = "kept"
            kept.append(readings[i])
        else:
            status[i] = "rejected"
    if not kept:
        return FuseReport(None, ref, tuple(status))
    return FuseReport(_combine(kept), ref, tuple(status), _age(kept))


def _info(r: Reading) -> float:
    return r.reliability / r.estimate.variance


def _combine(readings: list[Reading]) -> Estimate:
    info = [_info(r) for r in readings]
    total = sum(info)
    if not math.isfinite(total) or total <= 0:
        raise ValueError("combined information must be finite and positive")
    x = sum(w * r.estimate.x for w, r in zip(info, readings)) / total
    y = sum(w * r.estimate.y for w, r in zip(info, readings)) / total
    if not (math.isfinite(x) and math.isfinite(y)):
        x = sum((w / total) * r.estimate.x for w, r in zip(info, readings))
        y = sum((w / total) * r.estimate.y for w, r in zip(info, readings))
    return Estimate(x, y, 1.0 / total)


def _age(readings: list[Reading]) -> float:
    info = [_info(r) for r in readings]
    total = sum(info)
    age = sum(w * r.age_s for w, r in zip(info, readings)) / total
    if not math.isfinite(age):
        age = sum((w / total) * r.age_s for w, r in zip(info, readings))
    return age


def _reference(readings: list[Reading]) -> tuple[float, float]:
    # Reliability-weighted median, not mean: a wild outlier cannot drag the
    # reference toward itself, and a trusted source beats an unreliable one even
    # when there are only two sources.
    ref_x = _weighted_median([(r.estimate.x, r.reliability) for r in readings])
    ref_y = _weighted_median([(r.estimate.y, r.reliability) for r in readings])
    return ref_x, ref_y


def _inside_gate(r: Reading, ref: tuple[float, float], gate: float) -> bool:
    dx = r.estimate.x - ref[0]
    dy = r.estimate.y - ref[1]
    if max(abs(dx), abs(dy)) <= 1e150:
        return (dx * dx + dy * dy) / r.estimate.variance <= gate
    dist = math.hypot(dx, dy)
    if not math.isfinite(dist):
        return False
    return (dist / math.sqrt(r.estimate.variance)) <= math.sqrt(gate)


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    """Median of values with weights. An exact weight tie returns the midpoint."""
    ordered = sorted(pairs)
    half = sum(w for _, w in ordered) / 2.0
    cum = 0.0
    for i, (value, weight) in enumerate(ordered):
        cum += weight
        if math.isclose(cum, half, rel_tol=1e-12) and i + 1 < len(ordered):
            return (value + ordered[i + 1][0]) / 2.0
        if cum > half:
            return value
    return ordered[-1][0]

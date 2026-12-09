"""Range-only consistency sources (Iteration 15): BLE RSSI and short-range ToF.

A range-only sensor reports scalar distance without bearing, so it cannot cast a
2D position vote in fusion.py. Instead, it cross-checks the fused 2D estimate's
range against attention-weighted range-only measurements (reusing the existing
BASE_RELIABILITY keys "companion_ble" and "tof" in context.py). When inconsistent,
it inflates the fused estimate's variance — widening the council's safety margin
and allowing degraded fallback — without pulling the fused bearing.

Synthetic/modelled offline logic only; no BLE/ToF hardware has been measured.
"""

import math
from dataclasses import dataclass

from follow_me.fusion import Estimate

DEFAULT_TX_POWER_DBM = -59.0
DEFAULT_PATH_LOSS_N = 2.2
DEFAULT_RSSI_SIGMA_DB = 4.0
DEFAULT_TOF_SIGMA_M = 0.15
DEFAULT_TOF_MAX_RANGE_M = 4.0
DEFAULT_RANGE_GATE_SIGMA = 3.0
MAX_VARIANCE_SCALE = 1e12


def _check_finite_positive(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


def _check_finite_nonnegative(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


def _check_finite(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True)
class RangeReading:
    """One scalar distance reading from a range-only source."""

    source: str
    range_m: float
    variance: float  # m^2
    age_s: float = 0.0
    reliability: float = 1.0  # 0 disables the source; context attention scales this

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or not self.source:
            raise ValueError("range reading source must be a non-empty string")
        _check_finite_positive(self.range_m, "range_m")
        _check_finite_positive(self.variance, "range variance")
        _check_finite_nonnegative(self.age_s, "age_s")
        _check_finite_nonnegative(self.reliability, "reliability")


@dataclass(frozen=True)
class RangeCheckResult:
    """Outcome of checking a fused 2D estimate against range-only readings."""

    consistent: bool
    z_score: float | None
    variance_scale: float
    checked_sources: tuple[str, ...]


def rssi_to_range(
    rssi_dbm: float,
    tx_power_dbm: float = DEFAULT_TX_POWER_DBM,
    path_loss_n: float = DEFAULT_PATH_LOSS_N,
    rssi_sigma_db: float = DEFAULT_RSSI_SIGMA_DB,
    *,
    age_s: float = 0.0,
    reliability: float = 1.0,
) -> RangeReading:
    """Convert a BLE RSSI reading (dBm) to a RangeReading via log-distance path loss.

    Model:
        d = 10 ** ((tx_power_dbm - rssi_dbm) / (10 * path_loss_n))
        sigma_d = d * (ln(10) / (10 * path_loss_n)) * rssi_sigma_db

    First-order uncertainty propagation scales linearly with distance and RSSI
    shadowing sigma. Uses existing BASE_RELIABILITY key "companion_ble".
    """
    _check_finite(rssi_dbm, "rssi_dbm")
    _check_finite(tx_power_dbm, "tx_power_dbm")
    _check_finite_positive(path_loss_n, "path_loss_n")
    _check_finite_positive(rssi_sigma_db, "rssi_sigma_db")
    exponent = (tx_power_dbm - rssi_dbm) / (10.0 * path_loss_n)
    if exponent > 150.0 or exponent < -150.0:
        raise ValueError("RSSI path-loss exponent out of representable range")
    distance_m = 10.0**exponent
    sigma_m = distance_m * (math.log(10.0) / (10.0 * path_loss_n)) * rssi_sigma_db
    variance = sigma_m * sigma_m
    if not (math.isfinite(distance_m) and math.isfinite(variance) and variance > 0):
        raise ValueError("propagated BLE range variance must be finite and positive")
    return RangeReading(
        source="companion_ble",
        range_m=distance_m,
        variance=variance,
        age_s=age_s,
        reliability=reliability,
    )


def tof_range(
    range_m: float,
    sigma_m: float = DEFAULT_TOF_SIGMA_M,
    max_range_m: float = DEFAULT_TOF_MAX_RANGE_M,
    age_s: float = 0.0,
    *,
    reliability: float = 1.0,
) -> RangeReading | None:
    """Build a short-range ToF RangeReading, or None if beyond max_range_m.

    Uses existing BASE_RELIABILITY key "tof".
    """
    _check_finite_positive(range_m, "range_m")
    _check_finite_positive(sigma_m, "sigma_m")
    _check_finite_positive(max_range_m, "max_range_m")
    _check_finite_nonnegative(age_s, "age_s")
    _check_finite_nonnegative(reliability, "reliability")
    if range_m > max_range_m:
        return None
    variance = sigma_m * sigma_m
    if not (math.isfinite(variance) and variance > 0):
        raise ValueError("ToF range variance must be finite and positive")
    return RangeReading(
        source="tof",
        range_m=range_m,
        variance=variance,
        age_s=age_s,
        reliability=reliability,
    )


def check_range_consistency(
    fused: Estimate,
    range_readings: list[RangeReading],
    weights: dict[str, float],
    gate_sigma: float = DEFAULT_RANGE_GATE_SIGMA,
) -> RangeCheckResult:
    """Compare fused 2D range against attention-weighted range-only readings.

    Never modifies bearing or position. When active range-only readings disagree
    with fused.range beyond `gate_sigma` combined standard deviations, returns
    consistent=False with variance_scale > 1.0 so the council widens its safety
    margin and can fall back to DEGRADED instead of trusting overconfident fixes.
    """
    _check_finite_positive(gate_sigma, "gate_sigma")

    active: list[tuple[RangeReading, float]] = []
    for reading in range_readings:
        att = weights.get(reading.source, 1.0)
        _check_finite_nonnegative(att, f"attention[{reading.source!r}]")
        eff_rel = reading.reliability * att
        if eff_rel > 0.0:
            active.append((reading, eff_rel))

    if not active:
        return RangeCheckResult(
            consistent=True,
            z_score=None,
            variance_scale=1.0,
            checked_sources=(),
        )

    infos = [eff_rel / r.variance for r, eff_rel in active]
    total_info = sum(infos)
    if not math.isfinite(total_info) or total_info <= 0.0:
        raise ValueError("combined range information must be finite and positive")

    consensus_range = sum((info / total_info) * r.range_m for info, (r, _) in zip(infos, active))
    consensus_var = 1.0 / total_info
    combined_var = fused.variance + consensus_var
    if not math.isfinite(consensus_range):
        raise ValueError("combined consensus range must be finite")
    if not math.isfinite(combined_var) or combined_var <= 0.0:
        raise ValueError("combined range innovation variance must be finite and positive")

    fused_range = fused.range
    if not math.isfinite(fused_range):
        raise ValueError("fused estimate range must be finite")
    z_score = abs(fused_range - consensus_range) / math.sqrt(combined_var)
    if not math.isfinite(z_score):
        raise ValueError("range consistency z-score must be finite")
    sources = tuple(dict.fromkeys(r.source for r, _ in active))

    if z_score <= gate_sigma:
        return RangeCheckResult(
            consistent=True,
            z_score=z_score,
            variance_scale=1.0,
            checked_sources=sources,
        )

    # Scale quadratically with z_score (and always > 1.0 when gate is exceeded)
    # so inflated sigma covers the detected discrepancy without pulling bearing.
    # Use multiplication (not **) so huge finite z_scores yield inf and cap cleanly.
    ratio = z_score / gate_sigma
    raw_scale = max(z_score * z_score, ratio * ratio)
    variance_scale = min(MAX_VARIANCE_SCALE, raw_scale) if math.isfinite(raw_scale) else MAX_VARIANCE_SCALE
    return RangeCheckResult(
        consistent=False,
        z_score=z_score,
        variance_scale=variance_scale,
        checked_sources=sources,
    )

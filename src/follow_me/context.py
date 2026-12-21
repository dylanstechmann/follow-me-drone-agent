"""Context ("attention"): per-source reliability from weather, links, GNSS and places.

Multipliers scale each source's information weight in fusion.py. They are
clamped to [0, 2] so a bad rule can never make a source negative or dominant.
"""

import json
import math
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Callable, Protocol

from follow_me.fusion import Reading

BASE_RELIABILITY = {
    "camera": 1.0,
    "phone_gnss": 1.0,
    "tag_gnss": 1.0,
    "companion_ble": 0.5,
    "tof": 0.8,
}

COMPANION_GNSS_SOURCES = ("phone_gnss", "tag_gnss")

UNKNOWN_WEATHER_CAMERA_FACTOR = 0.8
MAX_MULTIPLIER = 2.0


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class WeatherReport:
    precipitation_mm: float
    wind_mps: float
    fog: bool

    def __post_init__(self) -> None:
        if not _is_finite_number(self.precipitation_mm) or self.precipitation_mm < 0.0:
            raise ValueError("precipitation_mm must be finite and non-negative")
        if not _is_finite_number(self.wind_mps) or self.wind_mps < 0.0:
            raise ValueError("wind_mps must be finite and non-negative")
        if not isinstance(self.fog, bool):
            raise ValueError("fog must be a bool")


@dataclass(frozen=True)
class Conditions:
    weather: WeatherReport | None = None  # None means unknown
    # Per companion source, 0..1. A missing source counts as 1.0.
    link_quality: dict[str, float] = field(default_factory=dict)  # radio or cellular link
    gnss_quality: dict[str, float] = field(default_factory=dict)  # the device's own fix


def _clamp01(v: float) -> float:
    if not _is_finite_number(v):
        raise ValueError("quality value must be finite")
    clamped = max(0.0, min(1.0, v))
    return clamped if math.isfinite(clamped) else 0.0


def attention(
    conditions: Conditions,
    overrides: dict[str, float] | None = None,
) -> dict[str, float]:
    """Return the reliability multiplier for each source, given current conditions."""
    w = dict(BASE_RELIABILITY)

    if conditions.weather is None:
        w["camera"] *= UNKNOWN_WEATHER_CAMERA_FACTOR
    else:
        wx = conditions.weather
        if wx.precipitation_mm > 0.2 or wx.fog:
            w["camera"] *= 0.4
        if wx.wind_mps > 8.0:
            w["camera"] *= 0.7  # gimbal and frame vibration

    for name, mapping in (
        ("link_quality", conditions.link_quality),
        ("gnss_quality", conditions.gnss_quality),
    ):
        for source, value in mapping.items():
            if not _is_finite_number(value):
                raise ValueError(f"{name}[{source!r}] must be finite")

    for src in COMPANION_GNSS_SOURCES:
        w[src] *= _clamp01(conditions.link_quality.get(src, 1.0))
        w[src] *= _clamp01(conditions.gnss_quality.get(src, 1.0))

    for source, factor in (overrides or {}).items():
        if not _is_finite_number(factor):
            raise ValueError(f"override[{source!r}] must be finite")
        if source in w:
            w[source] *= factor

    return {
        k: max(0.0, min(MAX_MULTIPLIER, v)) if _is_finite_number(v) else 0.0
        for k, v in w.items()
    }


def apply_attention(readings: list[Reading], weights: dict[str, float]) -> list[Reading]:
    """Scale each reading's reliability by its source's attention weight."""
    for source, weight in weights.items():
        if not _is_finite_number(weight) or weight < 0.0:
            raise ValueError(f"attention weight for {source!r} must be finite and non-negative")
    out = []
    for r in readings:
        scaled = r.reliability * weights.get(r.source, 1.0)
        if not _is_finite_number(scaled):
            raise ValueError(f"scaled reliability for {r.source!r} must be finite")
        out.append(replace(r, reliability=scaled))
    return out


class WeatherProvider(Protocol):
    def current(self, lat: float, lon: float) -> WeatherReport: ...


Fetch = Callable[[str], dict]


def _http_get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OpenMeteoProvider:
    """Current weather from Open-Meteo. Field names should be re-checked against
    its docs before relying on them in the field. The fetch function is injected,
    so tests never touch the network.
    """

    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, fetch: Fetch | None = None) -> None:
        self._fetch = fetch or _http_get_json

    def current(self, lat: float, lon: float) -> WeatherReport:
        query = urllib.parse.urlencode(
            {
                "latitude": lat,
                "longitude": lon,
                "current": "precipitation,wind_speed_10m,weather_code",
                "wind_speed_unit": "ms",
            }
        )
        data = self._fetch(f"{self.BASE_URL}?{query}")
        if not isinstance(data, dict) or not isinstance(data.get("current"), dict):
            raise ValueError("weather payload is missing 'current' object")
        cur = data["current"]
        raw_code = cur.get("weather_code", 0)
        raw_precip = cur["precipitation"]
        raw_wind = cur["wind_speed_10m"]
        if isinstance(raw_code, bool) or isinstance(raw_precip, bool) or isinstance(raw_wind, bool):
            raise ValueError("weather fields must not be booleans")
        try:
            code = int(raw_code)
            precip = float(raw_precip)
            wind = float(raw_wind)
        except (TypeError, OverflowError) as exc:
            raise ValueError("weather fields must be numeric") from exc
        return WeatherReport(
            precipitation_mm=precip,
            wind_mps=wind,
            fog=code in (45, 48),  # WMO codes for fog and rime fog
        )


class WeatherCache:
    """Queries the provider at most once per ttl_s. Keeps the last good report
    if a refresh fails, and returns None only when nothing has ever worked.
    """

    def __init__(
        self,
        provider: WeatherProvider,
        ttl_s: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not _is_finite_number(ttl_s) or ttl_s < 0.0:
            raise ValueError("ttl_s must be finite and non-negative")
        self._provider = provider
        self._ttl = ttl_s
        self._clock = clock
        self._report: WeatherReport | None = None
        self._fetched_at: float | None = None

    def get(self, lat: float, lon: float) -> WeatherReport | None:
        now = self._clock()
        fresh = self._fetched_at is not None and now - self._fetched_at < self._ttl
        if fresh:
            return self._report
        try:
            self._report = self._provider.current(lat, lon)
            self._fetched_at = now
        except (OSError, ValueError, KeyError):
            # Network or parse failure: keep the old report, do not retry every tick.
            self._fetched_at = now
        return self._report

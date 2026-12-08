"""Replay a sensor log through the council (gate 2: no hardware needed).

Log format (JSON): {"ticks": [ ... ]}, each tick:
  {
    "t": 0.0,                              # seconds; the mode machine times losses with it
    "weather": null | {"precipitation_mm": 0.0, "wind_mps": 2.0, "fog": false},
    "link_quality": 1.0 | {"phone_gnss": 0.1},   # a number applies to all companions
    "gnss_quality": 1.0 | {"tag_gnss": 0.5},
    "overrides": {"camera": 0.3},          # already-combined place attention
    "readings": [{"source": "camera", "x": 10.0, "y": 0.0, "variance": 1.0,
                  "reliability": 1.0, "age_s": 0.0}, ...]   # age_s: seconds since measured
  }
Missing optional fields take the defaults shown in the code.

Usage:
  python -m follow_me.replay path/to/log.json          # one line per tick
  python -m follow_me.replay --json path/to/log.json   # a trace for the website's replay viewer
  python -m follow_me.replay --outages path/to/log.json  # fused-estimate loss and recovery
"""

import json
import math
import sys
from pathlib import Path
from typing import Final

from follow_me.context import COMPANION_GNSS_SOURCES, Conditions, WeatherReport
from follow_me.council import Council, TickResult
from follow_me.fusion import DEFAULT_GATE, Estimate, Reading
from follow_me.range_only import RangeReading, rssi_to_range

TRACE_FORMAT: Final[str] = "follow-me-trace/1"
OUTAGE_FORMAT: Final[str] = "follow-me-outages/1"


def _finite_float(value, field: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{field} must be a number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{field} must be finite")
    return out


def _per_source(value) -> dict[str, float]:
    """A number applies to every companion source. A dict names each source."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return {src: _finite_float(q, f"quality[{src!r}]") for src, q in value.items()}
    scalar = _finite_float(value, "quality")
    return {src: scalar for src in COMPANION_GNSS_SOURCES}


def _parse_conditions(tick: dict) -> Conditions:
    wx = tick.get("weather")
    weather = None
    if wx is not None:
        if not isinstance(wx, dict):
            raise TypeError("weather must be a JSON object")
        weather = WeatherReport(
            precipitation_mm=_finite_float(wx.get("precipitation_mm", 0.0), "weather.precipitation_mm"),
            wind_mps=_finite_float(wx.get("wind_mps", 0.0), "weather.wind_mps"),
            fog=bool(wx.get("fog", False)),
        )
    return Conditions(
        weather=weather,
        link_quality=_per_source(tick.get("link_quality")),
        gnss_quality=_per_source(tick.get("gnss_quality")),
    )


def _parse_readings(tick: dict) -> list[Reading]:
    raw_readings = tick.get("readings", [])
    if not isinstance(raw_readings, list):
        raise TypeError("readings must be a list")
    out = []
    for r in raw_readings:
        if not isinstance(r, dict):
            raise TypeError("each reading must be a JSON object")
        source = r["source"]
        if not isinstance(source, str):
            raise TypeError("reading source must be a string")
        out.append(
            Reading(
                source=source,
                estimate=Estimate(
                    _finite_float(r["x"], "reading.x"),
                    _finite_float(r["y"], "reading.y"),
                    _finite_float(r["variance"], "reading.variance"),
                ),
                reliability=_finite_float(r.get("reliability", 1.0), "reading.reliability"),
                age_s=_finite_float(r.get("age_s", 0.0), "reading.age_s"),
            )
        )
    return out


def _parse_range_readings(tick: dict) -> list[RangeReading] | None:
    raw = tick.get("range_readings")
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise TypeError("range_readings must be a list")
    out: list[RangeReading] = []
    for item in raw:
        if not isinstance(item, dict):
            raise TypeError("each range reading must be a JSON object")
        age_s = _finite_float(item.get("age_s", 0.0), "range_reading.age_s")
        reliability = _finite_float(item.get("reliability", 1.0), "range_reading.reliability")
        if "rssi_dbm" in item:
            out.append(
                rssi_to_range(
                    _finite_float(item["rssi_dbm"], "range_reading.rssi_dbm"),
                    tx_power_dbm=_finite_float(item.get("tx_power_dbm", -59.0), "range_reading.tx_power_dbm"),
                    path_loss_n=_finite_float(item.get("path_loss_n", 2.2), "range_reading.path_loss_n"),
                    rssi_sigma_db=_finite_float(item.get("rssi_sigma_db", 4.0), "range_reading.rssi_sigma_db"),
                    age_s=age_s,
                    reliability=reliability,
                )
            )
            continue
        source = item["source"]
        if not isinstance(source, str):
            raise TypeError("range reading source must be a string")
        out.append(
            RangeReading(
                source=source,
                range_m=_finite_float(item["range_m"], "range_reading.range_m"),
                variance=_finite_float(item["variance"], "range_reading.variance"),
                age_s=age_s,
                reliability=reliability,
            )
        )
    return out


def _parse_overrides(tick: dict) -> dict[str, float] | None:
    overrides = tick.get("overrides")
    if overrides is None:
        return None
    if not isinstance(overrides, dict):
        raise TypeError("overrides must be a JSON object")
    return {src: _finite_float(factor, f"overrides[{src!r}]") for src, factor in overrides.items()}


def _log_ticks(log: dict) -> list[dict]:
    if not isinstance(log, dict):
        raise TypeError("replay log must be a JSON object")
    ticks = log["ticks"]
    if not isinstance(ticks, list):
        raise TypeError("replay log 'ticks' must be a list")
    for tick in ticks:
        if not isinstance(tick, dict):
            raise TypeError("each replay tick must be a JSON object")
    return ticks


def replay(log: dict, council: Council | None = None) -> list[tuple[float, TickResult]]:
    council = council or Council()
    results = []
    for tick in _log_ticks(log):
        t = _finite_float(tick["t"], "tick time")
        result = council.tick(
            _parse_readings(tick),
            _parse_conditions(tick),
            overrides=_parse_overrides(tick),
            now=t,
            range_readings=_parse_range_readings(tick),
        )
        results.append((t, result))
    return results


def _round(value: float) -> float:
    return round(value, 4)


def trace_tick(tick: dict, t: float, r: TickResult) -> dict:
    """One tick of a trace: a log tick and what the council decided from it."""
    readings = []
    status = r.fusion.status if r.fusion else ()
    for reading, state in zip(_parse_readings(tick), status):
        trust = reading.reliability * r.weights.get(reading.source, 1.0)
        readings.append({
            "source": reading.source,
            "x": _round(reading.estimate.x),
            "y": _round(reading.estimate.y),
            "variance": _round(reading.estimate.variance),
            "trust": _round(trust),
            "status": state,
        })
    ref = r.fusion.reference if r.fusion else None
    est = r.estimate
    out = {
        "t": t,
        "weather": tick.get("weather"),
        "link_quality": tick.get("link_quality"),
        "gnss_quality": tick.get("gnss_quality"),
        "overrides": tick.get("overrides"),
        "attention": {src: _round(w) for src, w in r.weights.items()},
        "readings": readings,
        "reference": None if ref is None else [_round(ref[0]), _round(ref[1])],
        "estimate": None if est is None else {
            "x": _round(est.x), "y": _round(est.y), "variance": _round(est.variance),
        },
        "mode": r.mode.value,
        "gain": r.gain_scale,
        "return_home": r.request_return_home,
        "command": {
            "yaw": _round(r.command.yaw),
            "forward": _round(r.command.forward),
            "climb": _round(r.command.climb),
        },
    }
    if r.margin:
        out["margin"] = _round(r.margin)
    if r.motion is not None:  # only when the drone's pose was known
        out["motion"] = {
            "forward": _round(r.motion.forward_mps),
            "left": _round(r.motion.left_mps),
            "sigma": _round(r.motion.sigma_mps),
            "feed": _round(r.feed),
        }
    if r.range_check is not None:  # only when range-only readings were supplied
        out["range_check"] = {
            "consistent": r.range_check.consistent,
            "z_score": None if r.range_check.z_score is None else _round(r.range_check.z_score),
            "variance_scale": _round(r.range_check.variance_scale),
            "checked_sources": list(r.range_check.checked_sources),
        }
    return out


def trace_settings(council: Council) -> dict:
    """The council settings a trace was made with."""
    machine = council.machine
    settings = {
        "gate": DEFAULT_GATE,
        "degraded_variance": machine.degraded_variance,
        "dead_reckon_s": machine.dead_reckon_s,
        "return_home_s": machine.return_home_s,
        "margin_sigmas": council.margin_sigmas,
        "hfov_deg": _round(math.degrees(council.hfov_rad)),
        "vfov_deg": _round(math.degrees(council.vfov_rad)),
    }
    if council.follow_filtered:
        settings["follow_filtered"] = True
    if council.close_approach_camera_gate_m is not None:
        settings["close_approach_camera_gate_m"] = _round(council.close_approach_camera_gate_m)
    return settings


def trace(log: dict, council: Council | None = None) -> dict:
    """The replay as data: per tick, the inputs, attention, gate decisions, estimate, mode and command."""
    council = council or Council()
    raw_ticks = _log_ticks(log)
    ticks = [
        trace_tick(tick, t, result)
        for tick, (t, result) in zip(raw_ticks, replay(log, council))
    ]
    return {
        "format": TRACE_FORMAT,
        "note": log.get("_note", ""),
        "settings": trace_settings(council),
        "ticks": ticks,
    }


def outage_report(log: dict) -> dict:
    """Group consecutive replay ticks without a fused estimate."""
    previous_s = -math.inf
    for tick in _log_ticks(log):
        if isinstance(tick["t"], bool):
            raise TypeError("tick time must be a number")
        time_s = float(tick["t"])
        if not math.isfinite(time_s) or time_s < previous_s:
            raise ValueError("outage reports require finite tick times in nondecreasing order")
        previous_s = time_s

    outages = []
    current = None
    last_estimate_s = None
    for time_s, result in replay(log):
        if result.estimate is not None:
            if current is not None:
                current["recovered_s"] = time_s
                current["recovered_mode"] = result.mode.value
                current = None
            last_estimate_s = time_s
            continue

        if current is None:
            current = {
                "last_estimate_s": last_estimate_s,
                "first_missing_s": time_s,
                "last_missing_s": time_s,
                "recovered_s": None,
                "recovered_mode": None,
                "missing_ticks": 0,
                "mode_transitions": [],
            }
            outages.append(current)

        current["last_missing_s"] = time_s
        current["missing_ticks"] += 1
        transitions = current["mode_transitions"]
        mode = result.mode.value
        if not transitions or transitions[-1]["mode"] != mode:
            transitions.append({"time_s": time_s, "mode": mode})

    return {"format": OUTAGE_FORMAT, "outages": outages}


def _format(t: float, r: TickResult) -> str:
    est = "none" if r.estimate is None else f"x={r.estimate.x:6.2f} y={r.estimate.y:6.2f}"
    cmd = r.command
    return (
        f"t={t:6.2f}  {r.mode.value:<20} gain={r.gain_scale:.1f}  {est}  "
        f"cmd yaw={cmd.yaw:+.2f} fwd={cmd.forward:+.2f} climb={cmd.climb:+.2f}"
    )


def _reject_json_constant(token: str):
    raise ValueError(f"non-finite JSON constant: {token}")


def _parse_finite_json_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number: {token}")
    return value


def main(argv: list[str]) -> int:
    args = argv[1:]
    formats = {"--json", "--outages"}
    selected = formats.intersection(args)
    files = [arg for arg in args if arg not in formats]
    if len(files) != 1 or len(selected) > 1:
        print("usage: python -m follow_me.replay [--json | --outages] LOG.json", file=sys.stderr)
        return 2
    try:
        log = json.loads(
            Path(files[0]).read_text(encoding="utf-8"),
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_json_float,
        )
    except (OSError, ValueError) as error:
        print(f"could not load replay log {files[0]!r}: {error}", file=sys.stderr)
        return 2
    if "--outages" in selected:
        try:
            report = outage_report(log)
            payload = json.dumps(report, indent=1, allow_nan=False)
        except (KeyError, OverflowError, TypeError, ValueError) as error:
            print(f"outage report: {error}", file=sys.stderr)
            return 2
        print(payload)
        return 0
    if "--json" in selected:
        try:
            payload = json.dumps(trace(log), indent=1, allow_nan=False)
        except (KeyError, OverflowError, TypeError, ValueError) as error:
            print(f"replay trace: {error}", file=sys.stderr)
            return 2
        print(payload)
        return 0
    try:
        results = replay(log)
    except (KeyError, OverflowError, TypeError, ValueError) as error:
        print(f"replay: {error}", file=sys.stderr)
        return 2
    for t, result in results:
        print(_format(t, result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

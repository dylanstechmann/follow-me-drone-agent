"""One camera box at a time through the council, for the website's camera page.

The page finds the rider's box in the visitor's camera and sends it here, run in the
browser by Pyodide. A council is kept between frames, so the mode machine times a
lost rider as it would on the drone, and each step comes back in the replay trace's
format. The drone does not move, so there is no motion estimate or feed-forward.
"""

import math

from follow_me.context import Conditions
from follow_me.controller import Detection
from follow_me.council import Council
from follow_me.fusion import Reading
from follow_me.replay import trace_tick
from follow_me.sources import camera_estimate

# Laptop and phone cameras are usually 60 to 80 degrees across. A guess the page can change.
DEFAULT_HFOV_DEG = 70.0


def _finite_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be a finite number")
    return out


def vertical_fov_deg(hfov_deg: float, aspect: float) -> float:
    """The vertical field of view of a frame `aspect` times wider than tall."""
    hfov = _finite_number(hfov_deg, "hfov_deg")
    ratio = _finite_number(aspect, "aspect")
    if not 0.0 < hfov < 180.0:
        raise ValueError("hfov_deg must be between 0 and 180 degrees")
    if ratio <= 0.0:
        raise ValueError("aspect must be positive")
    half_tan = math.tan(math.radians(hfov) / 2.0) / ratio
    if not math.isfinite(half_tan) or half_tan <= 0.0:
        raise ValueError("vertical field of view must be between 0 and 180 degrees")
    vfov = math.degrees(2.0 * math.atan(half_tan))
    if not math.isfinite(vfov) or not 0.0 < vfov < 180.0:
        raise ValueError("vertical field of view must be between 0 and 180 degrees")
    return vfov


class CameraView:
    def __init__(self, hfov_deg: float = DEFAULT_HFOV_DEG, aspect: float = 4.0 / 3.0) -> None:
        hfov = _finite_number(hfov_deg, "hfov_deg")
        ratio = _finite_number(aspect, "aspect")
        if not 10.0 <= hfov <= 170.0 or ratio <= 0.0:
            raise ValueError("need a field of view between 10 and 170 degrees and a positive aspect")
        vfov_deg = vertical_fov_deg(hfov, ratio)
        self.hfov_rad = math.radians(hfov)
        self.vfov_rad = math.radians(vfov_deg)
        half_tan = math.tan(self.vfov_rad / 2.0)
        if not math.isfinite(half_tan) or half_tan <= 0.0 or not math.isfinite((1.0 / half_tan) * (1.0 / half_tan)):
            raise ValueError("vertical field of view must be positive and finite")
        self.council = Council(hfov_rad=self.hfov_rad, vfov_rad=self.vfov_rad)

    def step(self, now: float, box: dict | None) -> dict:
        """One frame at time `now` (seconds). `box` is the rider's box as shares of the
        frame, {"cx", "cy", "height"}, or None when no rider is followed."""
        now_s = _finite_number(now, "now")
        readings = []
        if box is not None:
            if not isinstance(box, dict):
                raise ValueError("box must be a dict or None")
            for key in ("cx", "cy", "height"):
                if key not in box:
                    raise ValueError(f"box is missing {key!r}")
            cx = _finite_number(box["cx"], "box.cx")
            cy = _finite_number(box["cy"], "box.cy")
            height = _finite_number(box["height"], "box.height")
            if height < 0.0:
                raise ValueError("box.height must be non-negative")
            if height > 0.0:
                det = Detection(cx=cx, cy=cy, height=height)
                try:
                    est = camera_estimate(det, self.hfov_rad, self.vfov_rad)
                except (OverflowError, ZeroDivisionError) as exc:
                    raise ValueError("box.height produced a non-finite camera estimate") from exc
                if not (
                    math.isfinite(est.x)
                    and math.isfinite(est.y)
                    and math.isfinite(est.variance)
                    and est.variance > 0.0
                ):
                    raise ValueError("box.height produced a non-finite camera estimate")
                readings.append(Reading("camera", est))
        result = self.council.tick(readings, Conditions(), now=now_s)
        log_tick = {
            "t": now_s,
            "readings": [
                {"source": r.source, "x": r.estimate.x, "y": r.estimate.y, "variance": r.estimate.variance}
                for r in readings
            ],
        }
        return trace_tick(log_tick, now_s, result)

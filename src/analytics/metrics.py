"""Pure-Python statistical reliability metrics for Dublin bus corridors.

No heavy third-party dependencies required so these functions work identically
inside unit tests, the DuckDB pipeline, and FastAPI endpoints.
"""

from __future__ import annotations

import math
from typing import Sequence


def ghost_bus_rate(scheduled_trips: int, observed_trips: int) -> float:
    """Return the Ghost Bus Rate as a percentage (0.0 to 100.0).

    A "ghost bus" is a scheduled trip with zero valid GPS observations
    in the reconciled telemetry window.
    """
    if scheduled_trips <= 0:
        return 0.0
    missing = max(0, scheduled_trips - max(0, observed_trips))
    return round((missing / scheduled_trips) * 100.0, 2)


def excess_wait_time(headways_minutes: Sequence[float]) -> float:
    """Calculate Excess Wait Time (EWT) in minutes.

    Formula:
        EWT = Var(h) / (2 * Mean(h))

    where h is the sequence of positive inter-bus headways in minutes.
    Using population variance over the observed headway distribution.
    Returns 0.0 when fewer than 2 valid headways exist or Mean(h) == 0.
    """
    valid = [float(h) for h in headways_minutes if h is not None and h > 0]
    if len(valid) < 2:
        return 0.0
    mean_h = sum(valid) / len(valid)
    if mean_h <= 0.0:
        return 0.0
    var_h = sum((h - mean_h) ** 2 for h in valid) / len(valid)
    return round(var_h / (2.0 * mean_h), 3)


def bunching_index(
    headways_minutes: Sequence[float],
    scheduled_headway_minutes: float | None = None,
    threshold_ratio: float = 0.5,
) -> float:
    """Return the proportion (0.0 to 1.0) of headways considered bunched.

    A headway is bunched when it is strictly less than ``threshold_ratio``
    times the scheduled headway (or the mean observed headway when no
    scheduled headway is provided).
    """
    valid = [float(h) for h in headways_minutes if h is not None and h > 0]
    if not valid:
        return 0.0
    ref = (
        float(scheduled_headway_minutes)
        if scheduled_headway_minutes is not None and scheduled_headway_minutes > 0
        else sum(valid) / len(valid)
    )
    if ref <= 0.0:
        return 0.0
    cutoff = ref * threshold_ratio
    bunched = sum(1 for h in valid if h < cutoff)
    return round(bunched / len(valid), 4)


def rain_delay_elasticity(
    rainfall_mm_hr: Sequence[float],
    avg_delay_minutes: Sequence[float],
) -> dict[str, float]:
    """Fit simple OLS regression: delay = intercept + slope * rainfall.

    Returns a dictionary containing:
        - slope_min_per_mm_hr: delay minutes added per 1 mm/hr of rain
        - intercept_min: baseline delay at 0 mm/hr rain
        - r_squared: coefficient of determination (0.0 to 1.0)
        - n_observations: number of paired observations used
    """
    pairs = [
        (float(r), float(d))
        for r, d in zip(rainfall_mm_hr, avg_delay_minutes)
        if r is not None and d is not None and not (math.isnan(r) or math.isnan(d))
    ]
    n = len(pairs)
    if n < 2:
        return {
            "slope_min_per_mm_hr": 0.0,
            "intercept_min": round(pairs[0][1], 4) if n == 1 else 0.0,
            "r_squared": 0.0,
            "n_observations": float(n),
        }

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n

    ss_xx = sum((x - mean_x) ** 2 for x in xs)
    ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    ss_yy = sum((y - mean_y) ** 2 for y in ys)

    if ss_xx == 0.0:
        return {
            "slope_min_per_mm_hr": 0.0,
            "intercept_min": round(mean_y, 4),
            "r_squared": 0.0,
            "n_observations": float(n),
        }

    slope = ss_xy / ss_xx
    intercept = mean_y - slope * mean_x
    r_squared = (ss_xy ** 2) / (ss_xx * ss_yy) if ss_yy > 0.0 else 0.0

    return {
        "slope_min_per_mm_hr": round(slope, 4),
        "intercept_min": round(intercept, 4),
        "r_squared": round(max(0.0, min(1.0, r_squared)), 4),
        "n_observations": float(n),
    }

"""Unit tests for Dublin transit statistical reliability metrics."""

from __future__ import annotations

import unittest

from src.analytics.metrics import (
    bunching_index,
    excess_wait_time,
    ghost_bus_rate,
    rain_delay_elasticity,
)


class TestMetrics(unittest.TestCase):
    def test_ghost_bus_rate(self) -> None:
        self.assertEqual(ghost_bus_rate(100, 92), 8.0)
        self.assertEqual(ghost_bus_rate(0, 0), 0.0)
        self.assertEqual(ghost_bus_rate(50, 60), 0.0)

    def test_excess_wait_time_formula(self) -> None:
        # Perfectly even headways -> 0 EWT
        self.assertEqual(excess_wait_time([10.0, 10.0, 10.0]), 0.0)
        # h = [5, 15] -> mean = 10, population var = 25, EWT = 25 / 20 = 1.25
        self.assertAlmostEqual(excess_wait_time([5.0, 15.0]), 1.25, places=3)
        # Insufficient data
        self.assertEqual(excess_wait_time([10.0]), 0.0)
        self.assertEqual(excess_wait_time([]), 0.0)

    def test_bunching_index(self) -> None:
        # With scheduled headway 10 min and threshold 0.5, cutoff = 5 min
        self.assertAlmostEqual(bunching_index([2.0, 4.0, 10.0, 12.0], scheduled_headway_minutes=10.0), 0.5)
        self.assertEqual(bunching_index([]), 0.0)

    def test_rain_delay_elasticity_exact_linear(self) -> None:
        rain = [0.0, 1.0, 2.0, 3.0]
        delay = [2.0, 3.5, 5.0, 6.5]
        fit = rain_delay_elasticity(rain, delay)
        self.assertAlmostEqual(fit["slope_min_per_mm_hr"], 1.5, places=4)
        self.assertAlmostEqual(fit["intercept_min"], 2.0, places=4)
        self.assertAlmostEqual(fit["r_squared"], 1.0, places=4)
        self.assertEqual(fit["n_observations"], 4.0)

    def test_rain_delay_elasticity_constant_x(self) -> None:
        fit = rain_delay_elasticity([0.0, 0.0, 0.0], [1.0, 2.0, 3.0])
        self.assertEqual(fit["slope_min_per_mm_hr"], 0.0)
        self.assertEqual(fit["r_squared"], 0.0)


if __name__ == "__main__":
    unittest.main()

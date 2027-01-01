"""Unit tests for Dublin GTFS-RT data contracts and quarantine validator."""

from __future__ import annotations

import unittest

from src.contracts.schemas import DUBLIN_BBOX, parse_gtfs_time
from src.contracts.validator import is_in_dublin_bbox, validate_vehicle_positions


def _make_ping(**overrides):
    base = {
        "ping_id": "p1",
        "trip_id": "T100",
        "route_id": "39A",
        "vehicle_id": "V1",
        "service_date": "2026-01-15",
        "timestamp_utc": "2026-01-15T08:00:00Z",
        "gtfs_time_str": "08:00:00",
        "latitude": 53.3498,
        "longitude": -6.2603,
        "trip_progress_pct": 25.0,
        "delay_seconds": 120,
        "speed_kmh": 24.5,
    }
    base.update(overrides)
    return base


class TestContracts(unittest.TestCase):
    def test_dublin_bbox_validation(self) -> None:
        lat_min, lat_max, lon_min, lon_max = DUBLIN_BBOX
        self.assertTrue(is_in_dublin_bbox(53.3498, -6.2603))  # O'Connell Street
        self.assertTrue(is_in_dublin_bbox(lat_min, lon_min))
        self.assertTrue(is_in_dublin_bbox(lat_max, lon_max))
        self.assertFalse(is_in_dublin_bbox(0.0, 0.0))  # Null Island
        self.assertFalse(is_in_dublin_bbox(51.8985, -8.4756))  # Cork

    def test_midnight_rollover_parsing(self) -> None:
        parsed = parse_gtfs_time("25:10:00", service_date="2026-01-15")
        self.assertEqual(parsed["seconds_since_midnight"], 25 * 3600 + 10 * 60)
        self.assertEqual(parsed["day_offset"], 1)
        self.assertEqual(parsed["normalized_time"], "01:10:00")
        self.assertEqual(parsed["utc_iso"], "2026-01-16T01:10:00Z")

    def test_midnight_rollover_invalid_format(self) -> None:
        with self.assertRaises(ValueError):
            parse_gtfs_time("25:99:00")
        with self.assertRaises(ValueError):
            parse_gtfs_time("bad-time")

    def test_duplicate_ping_deduplication(self) -> None:
        records = [
            _make_ping(ping_id="p1", vehicle_id="V1", timestamp_utc="2026-01-15T08:00:00Z"),
            _make_ping(ping_id="p2", vehicle_id="V1", timestamp_utc="2026-01-15T08:00:00Z"),
        ]
        result = validate_vehicle_positions(records, valid_trip_ids={"T100"})
        self.assertEqual(len(result.valid_records), 1)
        self.assertEqual(len(result.quarantine_records), 1)
        self.assertEqual(result.reason_counts.get("duplicate_vehicle_ping"), 1)

    def test_missing_and_unknown_trip_id_quarantine(self) -> None:
        records = [
            _make_ping(ping_id="p1", trip_id="", timestamp_utc="2026-01-15T08:00:00Z"),
            _make_ping(ping_id="p2", trip_id="UNKNOWN", timestamp_utc="2026-01-15T08:01:00Z"),
        ]
        result = validate_vehicle_positions(records, valid_trip_ids={"T100"})
        self.assertEqual(len(result.valid_records), 0)
        self.assertEqual(result.reason_counts.get("invalid_trip_id_fk"), 2)

    def test_out_of_bbox_and_non_monotonic_progress(self) -> None:
        records = [
            _make_ping(ping_id="p1", latitude=0.0, longitude=0.0, timestamp_utc="2026-01-15T08:00:00Z"),
            _make_ping(ping_id="p2", trip_progress_pct=50.0, timestamp_utc="2026-01-15T08:01:00Z"),
            _make_ping(ping_id="p3", trip_progress_pct=20.0, timestamp_utc="2026-01-15T08:02:00Z"),
        ]
        result = validate_vehicle_positions(records, valid_trip_ids={"T100"})
        self.assertEqual(len(result.valid_records), 1)
        self.assertEqual(result.reason_counts.get("out_of_dublin_bbox"), 1)
        self.assertEqual(result.reason_counts.get("non_monotonic_trip_progress"), 1)


if __name__ == "__main__":
    unittest.main()

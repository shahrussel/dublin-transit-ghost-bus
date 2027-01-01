"""Quarantine validator for Dublin GTFS-RT vehicle position feeds.

Checks enforced on every incoming vehicle ping:
  1. Valid GTFS timestamp (handles midnight rollover like '25:10:00')
  2. Dublin bounding box [53.15..53.55, -6.60..-5.95]
  3. Valid `trip_id` foreign key against static GTFS schedule
  4. Duplicate vehicle ping deduplication (same vehicle_id + timestamp_utc)
  5. Monotonic trip progress per trip_id (flags backward GPS jumps)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Set, Tuple

from .schemas import DUBLIN_BBOX, parse_gtfs_time


@dataclass
class ValidationResult:
    valid_records: List[Dict[str, Any]] = field(default_factory=list)
    quarantine_records: List[Dict[str, Any]] = field(default_factory=list)
    reason_counts: Dict[str, int] = field(default_factory=dict)

    @property
    def total_records(self) -> int:
        return len(self.valid_records) + len(self.quarantine_records)

    @property
    def drop_rate_pct(self) -> float:
        if self.total_records == 0:
            return 0.0
        return round((len(self.quarantine_records) / self.total_records) * 100.0, 2)


def is_in_dublin_bbox(lat: float, lon: float) -> bool:
    lat_min, lat_max, lon_min, lon_max = DUBLIN_BBOX
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def validate_vehicle_positions(
    records: Iterable[Dict[str, Any]],
    valid_trip_ids: Set[str],
    progress_tolerance_pct: float = 0.5,
) -> ValidationResult:
    """Validate raw vehicle position dicts and isolate anomalies into quarantine."""
    valid: List[Dict[str, Any]] = []
    quarantine: List[Dict[str, Any]] = []
    reasons: Counter[str] = Counter()

    seen_vehicle_pings: Set[Tuple[str, str]] = set()
    max_progress_by_trip: Dict[str, float] = {}

    for raw in records:
        ping_id = str(raw.get("ping_id", ""))
        trip_id = str(raw.get("trip_id", "") or "").strip()
        route_id = str(raw.get("route_id", "") or "").strip().upper()
        vehicle_id = str(raw.get("vehicle_id", "") or "").strip()
        timestamp_utc = str(raw.get("timestamp_utc", "") or "").strip()
        gtfs_time_str = str(raw.get("gtfs_time_str", "") or "").strip()

        def _reject(reason: str) -> None:
            reasons[reason] += 1
            quarantine.append(
                {
                    "ping_id": ping_id,
                    "trip_id": trip_id or None,
                    "route_id": route_id or None,
                    "vehicle_id": vehicle_id or None,
                    "timestamp_utc": timestamp_utc or None,
                    "failure_reason": reason,
                    "raw_payload": dict(raw),
                }
            )

        # 1. Duplicate ping check
        dedup_key = (vehicle_id, timestamp_utc)
        if vehicle_id and timestamp_utc and dedup_key in seen_vehicle_pings:
            _reject("duplicate_vehicle_ping")
            continue
        if vehicle_id and timestamp_utc:
            seen_vehicle_pings.add(dedup_key)

        # 2. Missing or invalid trip_id FK against static GTFS
        if not trip_id or trip_id not in valid_trip_ids:
            _reject("invalid_trip_id_fk")
            continue

        # 3. GTFS timestamp parsing (including midnight rollover)
        try:
            parsed_ts = parse_gtfs_time(gtfs_time_str, service_date=raw.get("service_date"))
        except (ValueError, TypeError):
            _reject("invalid_gtfs_timestamp")
            continue

        # 4. Dublin bounding box check
        try:
            lat = float(raw["latitude"])
            lon = float(raw["longitude"])
        except (KeyError, ValueError, TypeError):
            _reject("missing_coordinates")
            continue

        if not is_in_dublin_bbox(lat, lon):
            _reject("out_of_dublin_bbox")
            continue

        # 5. Monotonic trip progress check
        try:
            progress = float(raw["trip_progress_pct"])
        except (KeyError, ValueError, TypeError):
            _reject("invalid_trip_progress")
            continue

        if not (0.0 <= progress <= 100.0):
            _reject("invalid_trip_progress")
            continue

        prev_max = max_progress_by_trip.get(trip_id, -1.0)
        if progress + progress_tolerance_pct < prev_max:
            _reject("non_monotonic_trip_progress")
            continue
        max_progress_by_trip[trip_id] = max(prev_max, progress)

        clean = dict(raw)
        clean["trip_id"] = trip_id
        clean["route_id"] = route_id
        clean["vehicle_id"] = vehicle_id
        clean["latitude"] = round(lat, 6)
        clean["longitude"] = round(lon, 6)
        clean["trip_progress_pct"] = round(progress, 2)
        clean["seconds_since_service_midnight"] = parsed_ts["seconds_since_midnight"]
        clean["is_midnight_rollover"] = parsed_ts["day_offset"] > 0
        clean["delay_seconds"] = int(raw.get("delay_seconds", 0))
        clean["speed_kmh"] = float(raw.get("speed_kmh", 0.0))
        valid.append(clean)

    return ValidationResult(
        valid_records=valid,
        quarantine_records=quarantine,
        reason_counts=dict(reasons),
    )

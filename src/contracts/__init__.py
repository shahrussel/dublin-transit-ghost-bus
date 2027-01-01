"""Data contracts and quarantine validation for Dublin GTFS-RT telemetry."""

from .schemas import (
    DUBLIN_BBOX,
    TARGET_CORRIDORS,
    QuarantineRecord,
    StaticTrip,
    VehiclePosition,
    WeatherObservation,
    parse_gtfs_time,
)
from .validator import ValidationResult, validate_vehicle_positions

__all__ = [
    "DUBLIN_BBOX",
    "TARGET_CORRIDORS",
    "QuarantineRecord",
    "StaticTrip",
    "ValidationResult",
    "VehiclePosition",
    "WeatherObservation",
    "parse_gtfs_time",
    "validate_vehicle_positions",
]

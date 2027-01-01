"""Pydantic v2 data contracts for TFI GTFS-RT and Met Éireann telemetry.

Includes a stdlib dataclass fallback when Pydantic is not installed so offline
contract checks and sample generation run cleanly in minimal environments.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

try:
    from pydantic import BaseModel, ConfigDict, Field, field_validator

    PYDANTIC_AVAILABLE = True
except ImportError:  # pragma: no cover - stdlib fallback for minimal Python envs
    PYDANTIC_AVAILABLE = False

# Dublin metropolitan bounding box: (lat_min, lat_max, lon_min, lon_max)
DUBLIN_BBOX: Tuple[float, float, float, float] = (53.15, 53.55, -6.60, -5.95)

# 10 high-frequency Dublin Bus / BusConnects corridors
TARGET_CORRIDORS: Tuple[str, ...] = (
    "39A",
    "E2",
    "C1",
    "C2",
    "15",
    "16",
    "46A",
    "140",
    "145",
    "155",
)


def parse_gtfs_time(time_str: str, service_date: Optional[str] = None) -> Dict[str, Any]:
    """Parse GTFS HH:MM:SS timestamps including midnight rollovers (e.g. '25:10:00').

    Returns a dictionary containing:
      - seconds_since_midnight: int (e.g. 90600 for '25:10:00')
      - day_offset: int (e.g. 1 for '25:10:00')
      - normalized_time: str (e.g. '01:10:00')
      - utc_iso: Optional[str] if service_date (YYYY-MM-DD) is provided
    """
    parts = time_str.strip().split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid GTFS time format: {time_str!r} (expected HH:MM:SS)")
    hours, minutes, seconds = (int(p) for p in parts)
    if minutes < 0 or minutes >= 60 or seconds < 0 or seconds >= 60 or hours < 0:
        raise ValueError(f"Out-of-range GTFS time components: {time_str!r}")

    total_seconds = hours * 3600 + minutes * 60 + seconds
    day_offset = hours // 24
    norm_hour = hours % 24
    normalized_time = f"{norm_hour:02d}:{minutes:02d}:{seconds:02d}"

    utc_iso: Optional[str] = None
    if service_date:
        base_dt = datetime.strptime(service_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        utc_iso = (base_dt + timedelta(seconds=total_seconds)).isoformat().replace("+00:00", "Z")

    return {
        "seconds_since_midnight": total_seconds,
        "day_offset": day_offset,
        "normalized_time": normalized_time,
        "utc_iso": utc_iso,
    }


if PYDANTIC_AVAILABLE:

    class StaticTrip(BaseModel):
        model_config = ConfigDict(extra="ignore")

        trip_id: str
        route_id: str
        service_date: str
        direction_id: int = Field(ge=0, le=1)
        scheduled_departure_time: str
        scheduled_arrival_time: str
        scheduled_departure_sec: int = Field(ge=0)
        scheduled_arrival_sec: int = Field(ge=0)
        headway_target_min: float = Field(gt=0)
        is_midnight_rollover: bool = False

        @field_validator("route_id")
        @classmethod
        def _validate_route(cls, v: str) -> str:
            return v.strip().upper()

    class VehiclePosition(BaseModel):
        model_config = ConfigDict(extra="ignore")

        ping_id: str
        trip_id: str
        route_id: str
        vehicle_id: str
        service_date: str
        timestamp_utc: str
        gtfs_time_str: str
        seconds_since_service_midnight: int = Field(ge=0)
        latitude: float = Field(ge=DUBLIN_BBOX[0], le=DUBLIN_BBOX[1])
        longitude: float = Field(ge=DUBLIN_BBOX[2], le=DUBLIN_BBOX[3])
        trip_progress_pct: float = Field(ge=0.0, le=100.0)
        delay_seconds: int = 0
        speed_kmh: float = Field(ge=0.0, le=120.0)

    class WeatherObservation(BaseModel):
        model_config = ConfigDict(extra="ignore")

        station_id: str = "DUBLIN_AIRPORT_532"
        observation_hour_utc: str
        service_date: str
        hour_of_day: int = Field(ge=0, le=23)
        rainfall_mm_hr: float = Field(ge=0.0)
        temperature_c: float
        wind_speed_kmh: float = Field(ge=0.0)
        is_rain_event: bool = False

    class QuarantineRecord(BaseModel):
        model_config = ConfigDict(extra="ignore")

        ping_id: str
        trip_id: Optional[str] = None
        route_id: Optional[str] = None
        vehicle_id: Optional[str] = None
        timestamp_utc: Optional[str] = None
        failure_reason: str
        raw_payload: Dict[str, Any]

else:

    @dataclass
    class StaticTrip:  # type: ignore[no-redef]
        trip_id: str
        route_id: str
        service_date: str
        direction_id: int
        scheduled_departure_time: str
        scheduled_arrival_time: str
        scheduled_departure_sec: int
        scheduled_arrival_sec: int
        headway_target_min: float
        is_midnight_rollover: bool = False

        def model_dump(self) -> Dict[str, Any]:
            return asdict(self)

    @dataclass
    class VehiclePosition:  # type: ignore[no-redef]
        ping_id: str
        trip_id: str
        route_id: str
        vehicle_id: str
        service_date: str
        timestamp_utc: str
        gtfs_time_str: str
        seconds_since_service_midnight: int
        latitude: float
        longitude: float
        trip_progress_pct: float
        delay_seconds: int = 0
        speed_kmh: float = 0.0

        def model_dump(self) -> Dict[str, Any]:
            return asdict(self)

    @dataclass
    class WeatherObservation:  # type: ignore[no-redef]
        station_id: str
        observation_hour_utc: str
        service_date: str
        hour_of_day: int
        rainfall_mm_hr: float
        temperature_c: float
        wind_speed_kmh: float
        is_rain_event: bool = False

        def model_dump(self) -> Dict[str, Any]:
            return asdict(self)

    @dataclass
    class QuarantineRecord:  # type: ignore[no-redef]
        ping_id: str
        trip_id: Optional[str]
        route_id: Optional[str]
        vehicle_id: Optional[str]
        timestamp_utc: Optional[str]
        failure_reason: str
        raw_payload: Dict[str, Any]

        def model_dump(self) -> Dict[str, Any]:
            return asdict(self)

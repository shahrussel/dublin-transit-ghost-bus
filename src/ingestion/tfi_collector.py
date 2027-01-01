"""Async TFI GTFS-RT Protobuf collector for Dublin Bus / BusConnects corridors."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from src.contracts.schemas import TARGET_CORRIDORS


async def collect_tfi_vehicle_positions(
    api_key: Optional[str] = None,
    feed_url: Optional[str] = None,
    corridors: Iterable[str] = TARGET_CORRIDORS,
    timeout_seconds: float = 15.0,
) -> List[Dict[str, Any]]:
    """Fetch and decode TFI GTFS-RT VehiclePositions Protobuf feed.

    Requires `httpx`, `gtfs-realtime-bindings`, and a valid `TFI_API_KEY`.
    Returns normalized dicts matching `src.contracts.schemas.VehiclePosition`.
    """
    import httpx
    from google.transit import gtfs_realtime_pb2

    key = api_key or os.getenv("TFI_API_KEY")
    if not key:
        raise ValueError("Missing TFI_API_KEY environment variable for live GTFS-RT collection.")

    url = feed_url or os.getenv(
        "TFI_GTFS_RT_VEHICLE_URL",
        "https://api.nationaltransport.ie/gtfsr/v2/Vehicles?format=protobuf",
    )
    allowed = {c.upper() for c in corridors}

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        response = await client.get(url, headers={"x-api-key": key})
        response.raise_for_status()

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(response.content)

    records: List[Dict[str, Any]] = []
    for entity in feed.entity:
        if not entity.HasField("vehicle"):
            continue
        vp = entity.vehicle
        route_id = (vp.trip.route_id or "").strip().upper()
        if allowed and route_id not in allowed:
            continue

        ts_epoch = int(vp.timestamp or feed.header.timestamp)
        ts_dt = datetime.fromtimestamp(ts_epoch, tz=timezone.utc)
        gtfs_time_str = vp.trip.start_time or ts_dt.strftime("%H:%M:%S")
        service_date = vp.trip.start_date or ts_dt.strftime("%Y-%m-%d")
        if len(service_date) == 8 and service_date.isdigit():
            service_date = f"{service_date[:4]}-{service_date[4:6]}-{service_date[6:]}"

        records.append(
            {
                "ping_id": entity.id,
                "trip_id": vp.trip.trip_id,
                "route_id": route_id,
                "vehicle_id": vp.vehicle.id or vp.vehicle.label,
                "service_date": service_date,
                "timestamp_utc": ts_dt.isoformat().replace("+00:00", "Z"),
                "gtfs_time_str": gtfs_time_str,
                "latitude": float(vp.position.latitude),
                "longitude": float(vp.position.longitude),
                "trip_progress_pct": float(vp.current_stop_sequence or 0),
                "delay_seconds": 0,
                "speed_kmh": round(float(vp.position.speed) * 3.6, 2) if vp.position.speed else 0.0,
            }
        )

    return records

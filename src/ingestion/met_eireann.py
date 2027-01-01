"""Async Met Éireann Dublin Airport (Station 532) hourly rainfall fetcher."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


async def fetch_dublin_airport_weather(
    url: Optional[str] = None,
    timeout_seconds: float = 15.0,
) -> List[Dict[str, Any]]:
    """Fetch today's hourly weather observations for Dublin Airport from Met Éireann."""
    import httpx

    endpoint = url or os.getenv(
        "MET_EIREANN_DUBLIN_AIRPORT_URL",
        "https://prodapi.metweb.ie/observations/dublin/today",
    )

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        response = await client.get(endpoint)
        response.raise_for_status()
        payload = response.json()

    observations: List[Dict[str, Any]] = []
    for row in payload:
        rainfall = float(row.get("rainfall") or 0.0)
        temp = float(row.get("temperature") or 0.0)
        wind = float(row.get("windSpeed") or 0.0)
        report_time = str(row.get("reportTime", "00:00")).strip()
        hour = int(report_time.split(":")[0]) if ":" in report_time else 0
        obs_date = str(row.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        obs_dt = f"{obs_date}T{hour:02d}:00:00Z"

        observations.append(
            {
                "station_id": "DUBLIN_AIRPORT_532",
                "observation_hour_utc": obs_dt,
                "service_date": obs_date,
                "hour_of_day": hour,
                "rainfall_mm_hr": round(rainfall, 2),
                "temperature_c": round(temp, 1),
                "wind_speed_kmh": round(wind, 1),
                "is_rain_event": rainfall >= 0.5,
            }
        )

    return observations

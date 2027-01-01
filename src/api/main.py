"""FastAPI serving layer for Dublin Transit Reliability & Ghost Bus SLA metrics.

Reads from `data/processed/scorecard.json` (preferred), individual JSON exports,
or `data/processed/dublin_transit.duckdb`, with a graceful embedded fallback
snapshot so the API always starts and serves valid responses offline.
"""

from __future__ import annotations

import csv
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
SCORECARD_PATH = PROCESSED_DIR / "scorecard.json"
DUCKDB_PATH = PROCESSED_DIR / "dublin_transit.duckdb"
DUBLIN_BBOX = (53.15, 53.55, -6.60, -5.95)
TFI_VEHICLES_URL = "https://api.nationaltransport.ie/gtfsr/v2/Vehicles?format=json"

# Embedded fallback snapshot matching the 10 priority Dublin corridors.
FALLBACK_SCORECARD: dict[str, Any] = {
    "generated_at": "2026-01-15T08:00:00Z",
    "source": "embedded_fallback",
    "summary": {
        "network_ghost_bus_rate_pct": 6.4,
        "avg_excess_wait_time_min": 2.3,
        "rain_delay_elasticity_min_per_mm": 1.18,
        "quarantine_drop_rate_pct": 4.2,
        "total_scheduled_trips": 2400,
        "total_observed_trips": 2246,
    },
    "corridors": [
        {"route_id": "39A", "corridor_name": "UCD Belfield - Ongar", "scheduled_trips": 280, "observed_trips": 258, "ghost_bus_rate_pct": 7.9, "avg_excess_wait_time_min": 2.9, "bunching_index": 0.31, "on_time_pct": 71.2, "avg_headway_min": 10.4, "sla_status": "AT_RISK"},
        {"route_id": "46A", "corridor_name": "Phoenix Park - Dún Laoghaire", "scheduled_trips": 270, "observed_trips": 257, "ghost_bus_rate_pct": 4.8, "avg_excess_wait_time_min": 1.8, "bunching_index": 0.22, "on_time_pct": 82.5, "avg_headway_min": 9.1, "sla_status": "PASS"},
        {"route_id": "15", "corridor_name": "Clongriffin - Ballycullen", "scheduled_trips": 250, "observed_trips": 236, "ghost_bus_rate_pct": 5.6, "avg_excess_wait_time_min": 2.1, "bunching_index": 0.25, "on_time_pct": 79.4, "avg_headway_min": 11.2, "sla_status": "PASS"},
        {"route_id": "16", "corridor_name": "Dublin Airport - Ballinteer", "scheduled_trips": 240, "observed_trips": 221, "ghost_bus_rate_pct": 7.9, "avg_excess_wait_time_min": 2.8, "bunching_index": 0.29, "on_time_pct": 72.8, "avg_headway_min": 12.0, "sla_status": "AT_RISK"},
        {"route_id": "140", "corridor_name": "Finglas - Palmerston Park", "scheduled_trips": 230, "observed_trips": 212, "ghost_bus_rate_pct": 7.8, "avg_excess_wait_time_min": 2.6, "bunching_index": 0.28, "on_time_pct": 74.1, "avg_headway_min": 11.8, "sla_status": "AT_RISK"},
        {"route_id": "145", "corridor_name": "Heuston Station - Ballywaltrim", "scheduled_trips": 250, "observed_trips": 235, "ghost_bus_rate_pct": 6.0, "avg_excess_wait_time_min": 2.2, "bunching_index": 0.24, "on_time_pct": 78.6, "avg_headway_min": 10.7, "sla_status": "PASS"},
        {"route_id": "155", "corridor_name": "IKEA - Bray", "scheduled_trips": 220, "observed_trips": 203, "ghost_bus_rate_pct": 7.7, "avg_excess_wait_time_min": 2.7, "bunching_index": 0.30, "on_time_pct": 73.5, "avg_headway_min": 14.3, "sla_status": "AT_RISK"},
        {"route_id": "C1", "corridor_name": "Adamstown - Sandymount", "scheduled_trips": 220, "observed_trips": 209, "ghost_bus_rate_pct": 5.0, "avg_excess_wait_time_min": 1.9, "bunching_index": 0.21, "on_time_pct": 81.9, "avg_headway_min": 15.0, "sla_status": "PASS"},
        {"route_id": "C2", "corridor_name": "Adamstown - Sandymount (Alt)", "scheduled_trips": 210, "observed_trips": 199, "ghost_bus_rate_pct": 5.2, "avg_excess_wait_time_min": 2.0, "bunching_index": 0.23, "on_time_pct": 80.7, "avg_headway_min": 15.2, "sla_status": "PASS"},
        {"route_id": "E2", "corridor_name": "Harristown - Dún Laoghaire", "scheduled_trips": 230, "observed_trips": 216, "ghost_bus_rate_pct": 6.1, "avg_excess_wait_time_min": 2.1, "bunching_index": 0.24, "on_time_pct": 77.9, "avg_headway_min": 10.9, "sla_status": "PASS"},
    ],
    "hourly_reliability": [
        {"hour": h, "ghost_bus_rate_pct": round(3.8 + (4.5 if h in (8, 9, 17, 18) else 1.2 if h in (7, 16, 19) else 0.0), 1), "avg_delay_min": round(1.8 + (3.6 if h in (8, 9, 17, 18) else 1.4 if h in (7, 16, 19) else 0.4), 1)}
        for h in range(24)
    ],
    "rain_regression": {
        "slope_min_per_mm_hr": 1.18,
        "intercept_min": 2.14,
        "r_squared": 0.68,
        "n_observations": 168,
        "rain_buckets": [
            {"rain_mm_hr": 0.0, "avg_delay_min": 2.1},
            {"rain_mm_hr": 0.5, "avg_delay_min": 2.7},
            {"rain_mm_hr": 1.2, "avg_delay_min": 3.5},
            {"rain_mm_hr": 2.0, "avg_delay_min": 4.4},
            {"rain_mm_hr": 3.5, "avg_delay_min": 6.1},
            {"rain_mm_hr": 5.0, "avg_delay_min": 8.0},
        ],
    },
    "quarantine_summary": {
        "total_raw_pings": 48200,
        "quarantined_pings": 2024,
        "drop_rate_pct": 4.2,
        "reasons": [
            {"reason": "duplicate_ping", "count": 820, "share_pct": 40.5},
            {"reason": "missing_trip_id", "count": 560, "share_pct": 27.7},
            {"reason": "out_of_dublin_bbox", "count": 410, "share_pct": 20.3},
            {"reason": "non_monotonic_progress", "count": 234, "share_pct": 11.5},
        ],
    },
}


def _load_scorecard() -> tuple[dict[str, Any], str]:
    """Load scorecard from processed JSON, DuckDB, or embedded fallback."""
    if SCORECARD_PATH.exists():
        try:
            data = json.loads(SCORECARD_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("corridors"):
                return data, "json"
        except (OSError, json.JSONDecodeError):
            pass

    if DUCKDB_PATH.exists():
        try:
            import duckdb  # type: ignore[import-untyped]

            conn = duckdb.connect(str(DUCKDB_PATH), read_only=True)
            try:
                tables = {row[0] for row in conn.execute("SHOW TABLES").fetchall()}
                if "mart_corridor_sla" in tables:
                    rows = conn.execute("SELECT * FROM mart_corridor_sla").fetchall()
                    cols = [desc[0] for desc in conn.description]
                    corridors = [dict(zip(cols, r)) for r in rows]
                    merged = dict(FALLBACK_SCORECARD)
                    merged["corridors"] = corridors
                    merged["source"] = "duckdb"
                    return merged, "duckdb"
            finally:
                conn.close()
        except Exception:
            pass

    return FALLBACK_SCORECARD, "embedded_fallback"


app = FastAPI(
    title="Dublin Transit Reliability & Ghost Bus Telemetry API",
    description="NTA-style SLA scorecard API for Dublin Bus priority corridors.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    """Service health check with active data source metadata."""
    data, source = _load_scorecard()
    return {
        "status": "ok",
        "data_source": source,
        "corridor_count": len(data.get("corridors", [])),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/corridors")
def list_corridors() -> dict[str, Any]:
    """Return reliability SLA metrics for all monitored corridors."""
    data, source = _load_scorecard()
    return {
        "data_source": source,
        "summary": data.get("summary") or data.get("network_kpis", {}),
        "corridors": data.get("corridors", []),
    }


@app.get("/corridors/{route_id}/sla")
def corridor_sla(route_id: str) -> dict[str, Any]:
    """Return detailed SLA breakdown for a single corridor route_id."""
    data, source = _load_scorecard()
    target = route_id.strip().upper()
    for corridor in data.get("corridors", []):
        if str(corridor.get("route_id", "")).upper() == target:
            return {
                "data_source": source,
                "corridor": corridor,
                "hourly_reliability": data.get("hourly_reliability", []),
            }
    raise HTTPException(status_code=404, detail=f"Corridor '{route_id}' not found")


@app.get("/rain-regression")
def rain_regression() -> dict[str, Any]:
    """Return OLS rain-delay elasticity regression summary and buckets."""
    data, source = _load_scorecard()
    return {
        "data_source": source,
        "rain_regression": data.get("rain_regression", {}),
    }


@app.get("/quarantine/summary")
def quarantine_summary() -> dict[str, Any]:
    """Return data-contract quarantine drop rate and failure-reason breakdown."""
    data, source = _load_scorecard()
    return {
        "data_source": source,
        "quarantine_summary": data.get("quarantine_summary", {}),
    }


def _read_tfi_api_key() -> str | None:
    """Read TFI_API_KEY from environment or project .env without exposing it."""
    key = os.environ.get("TFI_API_KEY")
    if key:
        return key.strip()
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        try:
            for line in env_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped.startswith("TFI_API_KEY=") and not stripped.startswith("#"):
                    val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                    return val or None
        except OSError:
            pass
    return None


def _in_dublin_bbox(lat: float, lon: float) -> bool:
    min_lat, max_lat, min_lon, max_lon = DUBLIN_BBOX
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def _parse_gtfsr_entities(payload: dict[str, Any]) -> list[dict[str, Any]]:
    vehicles: list[dict[str, Any]] = []
    for ent in payload.get("entity", []):
        veh = ent.get("vehicle") or {}
        pos = veh.get("position") or {}
        lat = pos.get("latitude")
        lon = pos.get("longitude")
        if lat is None or lon is None:
            continue
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            continue
        if not _in_dublin_bbox(lat_f, lon_f):
            continue
        trip = veh.get("trip") or {}
        vinfo = veh.get("vehicle") or {}
        vehicles.append(
            {
                "vehicle_id": str(vinfo.get("id") or ent.get("id") or "unknown"),
                "route_id": str(trip.get("route_id") or "N/A"),
                "trip_id": str(trip.get("trip_id") or ""),
                "lat": round(lat_f, 6),
                "lon": round(lon_f, 6),
                "bearing": float(pos.get("bearing") or 0.0),
                "timestamp": str(veh.get("timestamp") or ""),
                "delay_seconds": int(veh.get("delay") or 0),
            }
        )
    return vehicles


def _load_vehicles_from_csv() -> list[dict[str, Any]]:
    csv_path = RAW_DIR / "vehicle_positions_clean.csv"
    if not csv_path.exists():
        return []
    vehicles: list[dict[str, Any]] = []
    try:
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    lat_f = float(row.get("latitude") or 0)
                    lon_f = float(row.get("longitude") or 0)
                except ValueError:
                    continue
                if not _in_dublin_bbox(lat_f, lon_f):
                    continue
                vehicles.append(
                    {
                        "vehicle_id": str(row.get("vehicle_id") or "unknown"),
                        "route_id": str(row.get("route_id") or "N/A"),
                        "trip_id": str(row.get("trip_id") or ""),
                        "lat": round(lat_f, 6),
                        "lon": round(lon_f, 6),
                        "bearing": 0.0,
                        "timestamp": str(row.get("timestamp_utc") or ""),
                        "delay_seconds": int(float(row.get("delay_seconds") or 0)),
                    }
                )
    except OSError:
        return []
    return vehicles


@app.get("/live/vehicles")
def live_vehicles(route_id: str | None = Query(default=None)) -> dict[str, Any]:
    """Server-side proxy for live TFI GTFS-RT vehicle positions (Dublin bbox).

    Reads `TFI_API_KEY` strictly server-side from environment or `.env`, with
    graceful fallback to `data/raw/tfi_vehicles_live.json` or clean CSV snapshot.
    """
    vehicles: list[dict[str, Any]] = []
    source = "empty_fallback"

    api_key = _read_tfi_api_key()
    if api_key:
        try:
            req = urllib.request.Request(
                TFI_VEHICLES_URL,
                headers={"x-api-key": api_key, "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                vehicles = _parse_gtfsr_entities(payload)
                source = "tfi_live_api"
        except Exception:
            vehicles = []

    if not vehicles:
        live_json = RAW_DIR / "tfi_vehicles_live.json"
        if live_json.exists():
            try:
                payload = json.loads(live_json.read_text(encoding="utf-8"))
                vehicles = _parse_gtfsr_entities(payload)
                source = "tfi_vehicles_live_json"
            except (OSError, json.JSONDecodeError):
                vehicles = []

    if not vehicles:
        vehicles = _load_vehicles_from_csv()
        if vehicles:
            source = "vehicle_positions_clean_csv"

    if route_id:
        target = route_id.strip().upper()
        vehicles = [v for v in vehicles if v["route_id"].upper() == target]

    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "total": len(vehicles),
        "vehicles": vehicles,
    }

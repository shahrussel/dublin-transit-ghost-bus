"""Build normalized CSV snapshots in `data/raw/` from live TFI & Met Éireann JSON payloads.

Uses only the Python standard library and `src/contracts/`.
Never reads `GTFS_Realtime/stop_times.txt` (478 MB).
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from src.contracts.schemas import TARGET_CORRIDORS, parse_gtfs_time
from src.contracts.validator import validate_vehicle_positions

DEFAULT_HEADWAY_MIN = 12.0


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _norm_service_date(raw: Optional[str], fallback: str) -> str:
    if not raw:
        return fallback
    s = raw.strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    if len(s) == 10 and s[2] == "-" and s[5] == "-":
        # DD-MM-YYYY (Met Éireann)
        return f"{s[6:10]}-{s[3:5]}-{s[0:2]}"
    return s


def _load_route_map(routes_path: Path) -> Dict[str, str]:
    route_map: Dict[str, str] = {}
    with routes_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rid = (row.get("route_id") or "").strip()
            short = (row.get("route_short_name") or "").strip().upper()
            if rid:
                route_map[rid] = short or rid.upper()
    return route_map


def _latest_delay_seconds(stop_time_updates: List[Dict[str, Any]]) -> int:
    for stu in reversed(stop_time_updates):
        arr = stu.get("arrival") or {}
        if "delay" in arr and arr["delay"] is not None:
            return int(arr["delay"])
        dep = stu.get("departure") or {}
        if "delay" in dep and dep["delay"] is not None:
            return int(dep["delay"])
    return 0


def build_live_snapshot(project_root: Path) -> Dict[str, Any]:
    raw_dir = project_root / "data" / "raw"
    gtfs_dir = project_root / "GTFS_Realtime"

    vehicles_json = json.loads((raw_dir / "tfi_vehicles_live.json").read_text(encoding="utf-8"))
    updates_json = json.loads((raw_dir / "tfi_trip_updates_live.json").read_text(encoding="utf-8"))
    weather_json = json.loads((raw_dir / "met_eireann_dublin_live.json").read_text(encoding="utf-8"))

    route_map = _load_route_map(gtfs_dir / "routes.txt")
    target_set: Set[str] = {c.upper() for c in TARGET_CORRIDORS}

    # 1. Index live trip updates by trip_id for delay lookup and observed trip metadata
    delay_by_trip: Dict[str, int] = {}
    live_trip_meta: Dict[str, Dict[str, Any]] = {}
    for entity in updates_json.get("entity", []):
        tu = entity.get("trip_update") or {}
        trip = tu.get("trip") or {}
        trip_id = (trip.get("trip_id") or "").strip()
        if not trip_id:
            continue
        delay_by_trip[trip_id] = _latest_delay_seconds(tu.get("stop_time_update") or [])
        live_trip_meta[trip_id] = {
            "route_id_raw": (trip.get("route_id") or "").strip(),
            "start_time": (trip.get("start_time") or "").strip(),
            "start_date": (trip.get("start_date") or "").strip(),
            "direction_id": int(trip.get("direction_id") or 0),
        }

    # 2. Extract live vehicle pings (joined with trip update delays)
    default_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    raw_pings: List[Dict[str, Any]] = []
    live_trip_ids: Set[str] = set()
    matched_target_trips = 0

    for idx, entity in enumerate(vehicles_json.get("entity", []), start=1):
        vp = entity.get("vehicle") or {}
        trip = vp.get("trip") or {}
        pos = vp.get("position") or {}
        veh = vp.get("vehicle") or {}

        trip_id = (trip.get("trip_id") or "").strip()
        route_raw = (trip.get("route_id") or "").strip()
        short_route = route_map.get(route_raw, route_raw.upper())
        if short_route in target_set:
            matched_target_trips += 1

        ts_raw = vp.get("timestamp") or vehicles_json.get("header", {}).get("timestamp")
        try:
            ts_dt = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
        except (TypeError, ValueError):
            ts_dt = datetime.now(timezone.utc)

        service_date = _norm_service_date(trip.get("start_date"), ts_dt.strftime("%Y-%m-%d") or default_date)
        gtfs_time_str = (trip.get("start_time") or ts_dt.strftime("%H:%M:%S")).strip()
        if trip_id:
            live_trip_ids.add(trip_id)
            live_trip_meta.setdefault(
                trip_id,
                {
                    "route_id_raw": route_raw,
                    "start_time": gtfs_time_str,
                    "start_date": service_date,
                    "direction_id": int(trip.get("direction_id") or 0),
                },
            )

        lat = pos.get("latitude")
        lon = pos.get("longitude")
        raw_pings.append(
            {
                "ping_id": entity.get("id") or f"V{idx}",
                "trip_id": trip_id,
                "route_id": short_route,
                "route_id_raw": route_raw,
                "bearing": int(pos["bearing"]) if pos.get("bearing") is not None else 0,
                "vehicle_id": str(veh.get("id") or veh.get("label") or f"VEH_{idx}"),
                "service_date": service_date,
                "timestamp_utc": ts_dt.isoformat().replace("+00:00", "Z"),
                "gtfs_time_str": gtfs_time_str,
                "latitude": lat if lat is not None else "",
                "longitude": lon if lon is not None else "",
                "trip_progress_pct": float(vp.get("current_stop_sequence") or 50.0),
                "delay_seconds": delay_by_trip.get(trip_id, 0),
                "speed_kmh": round(float(pos["speed"]) * 3.6, 1) if pos.get("speed") is not None else 0.0,
            }
        )

    # 3. Read ALL static GTFS trips.txt matching routes.txt or any live trip_id (never stop_times.txt)
    static_trips: List[Dict[str, Any]] = []
    seen_trips: Set[str] = set()
    corridor_counts: Counter[str] = Counter()

    with (gtfs_dir / "trips.txt").open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            trip_id = (row.get("trip_id") or "").strip()
            if not trip_id or trip_id in seen_trips:
                continue
            route_raw = (row.get("route_id") or "").strip()
            if route_raw not in route_map and trip_id not in live_trip_meta:
                continue
            short_route = route_map.get(route_raw, route_raw.upper())

            meta = live_trip_meta.get(trip_id, {})
            service_date = _norm_service_date(meta.get("start_date"), default_date)
            dep_time_str = meta.get("start_time") or "08:00:00"
            try:
                parsed = parse_gtfs_time(dep_time_str, service_date=service_date)
            except ValueError:
                parsed = parse_gtfs_time("08:00:00", service_date=service_date)
                dep_time_str = "08:00:00"

            arr_sec = parsed["seconds_since_midnight"] + 35 * 60
            arr_h = arr_sec // 3600
            arr_m = (arr_sec % 3600) // 60
            arr_s = arr_sec % 60
            arr_time_str = f"{arr_h:02d}:{arr_m:02d}:{arr_s:02d}"

            seen_trips.add(trip_id)
            corridor_counts[short_route] += 1
            static_trips.append(
                {
                    "trip_id": trip_id,
                    "route_id": short_route,
                    "service_date": service_date,
                    "direction_id": int(row.get("direction_id") or meta.get("direction_id") or 0),
                    "scheduled_departure_time": dep_time_str,
                    "scheduled_arrival_time": arr_time_str,
                    "scheduled_departure_sec": parsed["seconds_since_midnight"],
                    "scheduled_arrival_sec": arr_sec,
                    "headway_target_min": DEFAULT_HEADWAY_MIN,
                    "is_midnight_rollover": parsed["day_offset"] > 0 or arr_h >= 24,
                }
            )

    # 4. Validate raw pings through the quarantine contract
    valid_trip_ids = {t["trip_id"] for t in static_trips}
    validation = validate_vehicle_positions(raw_pings, valid_trip_ids=valid_trip_ids)

    # 5. Convert Met Éireann Dublin Airport observations to weather_hourly.csv
    weather_rows: List[Dict[str, Any]] = []
    for row in weather_json:
        obs_date = _norm_service_date(row.get("date"), default_date)
        report_time = str(row.get("reportTime") or "00:00").strip()
        hour = int(report_time.split(":")[0]) if ":" in report_time else 0
        rainfall = float(str(row.get("rainfall") or "0").strip() or 0.0)
        temp = float(str(row.get("temperature") or "0").strip() or 0.0)
        wind = float(str(row.get("windSpeed") or "0").strip() or 0.0)
        weather_rows.append(
            {
                "station_id": "DUBLIN_AIRPORT_532",
                "observation_hour_utc": f"{obs_date}T{hour:02d}:00:00Z",
                "service_date": obs_date,
                "hour_of_day": hour,
                "rainfall_mm_hr": round(rainfall, 2),
                "temperature_c": round(temp, 1),
                "wind_speed_kmh": round(wind, 1),
                "is_rain_event": rainfall >= 0.5,
            }
        )

    # 6. Write data/processed/live_vehicles.json (all valid Dublin bbox live vehicles)
    processed_dir = project_root / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    live_vehicles_payload = [
        {
            "vehicle_id": r["vehicle_id"],
            "route_id": r.get("route_id_raw") or r["route_id"],
            "route_short_name": r["route_id"],
            "trip_id": r["trip_id"],
            "lat": r["latitude"],
            "lon": r["longitude"],
            "bearing": int(r.get("bearing") or 0),
            "delay_seconds": int(r.get("delay_seconds") or 0),
            "timestamp": r["timestamp_utc"],
        }
        for r in validation.valid_records
    ]
    (processed_dir / "live_vehicles.json").write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "source": "live_tfi_snapshot",
                "total": len(live_vehicles_payload),
                "vehicles": live_vehicles_payload,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # 7. Write CSV outputs + manifest
    _write_csv(raw_dir / "static_gtfs_trips.csv", static_trips)
    _write_csv(raw_dir / "weather_hourly.csv", weather_rows)
    _write_csv(raw_dir / "vehicle_positions_raw.csv", raw_pings)
    _write_csv(raw_dir / "vehicle_positions_clean.csv", validation.valid_records)
    _write_csv(
        raw_dir / "vehicle_positions_quarantine.csv",
        [
            {
                "ping_id": r["ping_id"],
                "trip_id": r["trip_id"],
                "route_id": r["route_id"],
                "vehicle_id": r["vehicle_id"],
                "timestamp_utc": r["timestamp_utc"],
                "failure_reason": r["failure_reason"],
            }
            for r in validation.quarantine_records
        ],
    )

    manifest = {
        "mode": "live_tfi_snapshot_all_routes",
        "use_target_corridor_filter": False,
        "matched_target_vehicle_pings": matched_target_trips,
        "static_gtfs_trips": len(static_trips),
        "live_vehicle_entities": len(raw_pings),
        "live_trip_update_entities": len(delay_by_trip),
        "vehicle_positions_clean": len(validation.valid_records),
        "vehicle_positions_quarantine": len(validation.quarantine_records),
        "quarantine_drop_rate_pct": validation.drop_rate_pct,
        "quarantine_reason_counts": validation.reason_counts,
        "weather_observations": len(weather_rows),
        "top_corridors": corridor_counts.most_common(15),
    }
    (raw_dir / "sample_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    manifest = build_live_snapshot(project_root)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()

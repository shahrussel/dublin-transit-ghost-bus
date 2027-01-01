"""Build the Dublin Transit analytics warehouse and export JSON marts.

Reads CSV snapshots from ``data/raw/``, optionally materializes all staging
and mart tables into ``data/processed/dublin_transit.duckdb`` when ``duckdb``
is installed, and always writes API/dashboard JSON exports to ``data/processed/``.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.analytics.metrics import (
    bunching_index,
    excess_wait_time,
    ghost_bus_rate,
    rain_delay_elasticity,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
DUCKDB_PATH = PROCESSED_DIR / "dublin_transit.duckdb"


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _to_bool(val: str) -> bool:
    return str(val).strip().lower() in {"true", "1", "yes"}


def _build_duckdb_warehouse(raw_dir: Path, db_path: Path) -> bool:
    """Materialize warehouse tables into DuckDB if duckdb is installed."""
    try:
        import duckdb  # type: ignore
    except ImportError:
        return False

    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        static_csv = (raw_dir / "static_gtfs_trips.csv").as_posix()
        clean_csv = (raw_dir / "vehicle_positions_clean.csv").as_posix()
        weather_csv = (raw_dir / "weather_hourly.csv").as_posix()
        quarantine_csv = (raw_dir / "vehicle_positions_quarantine.csv").as_posix()
        raw_csv = (raw_dir / "vehicle_positions_raw.csv").as_posix()

        con.execute(f"""
            create or replace view stg_static_gtfs as
            select
                cast(trip_id as varchar) as trip_id,
                cast(route_id as varchar) as route_id,
                cast(service_date as date) as service_date,
                cast(direction_id as integer) as direction_id,
                cast(scheduled_departure_time as varchar) as scheduled_departure_time,
                cast(scheduled_arrival_time as varchar) as scheduled_arrival_time,
                cast(scheduled_departure_sec as integer) as scheduled_departure_sec,
                cast(scheduled_arrival_sec as integer) as scheduled_arrival_sec,
                cast(floor(scheduled_departure_sec / 3600) % 24 as integer) as hour_of_day,
                cast(headway_target_min as double) as headway_target_min,
                cast(is_midnight_rollover as boolean) as is_midnight_rollover
            from read_csv_auto('{static_csv}', header=true)
            where trip_id is not null and route_id is not null;
        """)

        con.execute(f"""
            create or replace view stg_vehicle_positions as
            select
                cast(ping_id as varchar) as ping_id,
                cast(trip_id as varchar) as trip_id,
                cast(route_id as varchar) as route_id,
                cast(vehicle_id as varchar) as vehicle_id,
                cast(service_date as date) as service_date,
                cast(timestamp_utc as timestamp) as timestamp_utc,
                cast(gtfs_time_str as varchar) as gtfs_time_str,
                cast(seconds_since_service_midnight as integer) as seconds_since_service_midnight,
                cast(latitude as double) as latitude,
                cast(longitude as double) as longitude,
                cast(trip_progress_pct as double) as trip_progress_pct,
                cast(delay_seconds as double) as delay_seconds,
                cast(delay_seconds as double) / 60.0 as delay_minutes,
                cast(speed_kmh as double) as speed_kmh,
                cast(is_midnight_rollover as boolean) as is_midnight_rollover
            from read_csv_auto('{clean_csv}', header=true)
            where ping_id is not null
              and trip_id is not null
              and latitude between 53.15 and 53.55
              and longitude between -6.60 and -5.95;
        """)

        con.execute(f"""
            create or replace view stg_weather_hourly as
            select
                cast(station_id as varchar) as station_id,
                cast(observation_hour_utc as timestamp) as observation_hour_utc,
                cast(service_date as date) as service_date,
                cast(hour_of_day as integer) as hour_of_day,
                cast(rainfall_mm_hr as double) as rainfall_mm_hr,
                cast(temperature_c as double) as temperature_c,
                cast(wind_speed_kmh as double) as wind_speed_kmh,
                cast(is_rain_event as boolean) as is_rain_event
            from read_csv_auto('{weather_csv}', header=true)
            where service_date is not null and hour_of_day between 0 and 23;
        """)

        con.execute("""
            create or replace table fct_trip_reconciliation as
            with pings_agg as (
                select
                    trip_id,
                    count(*) as ping_count,
                    min(seconds_since_service_midnight) as first_ping_sec,
                    max(seconds_since_service_midnight) as last_ping_sec,
                    avg(delay_seconds) as avg_delay_seconds,
                    avg(delay_minutes) as avg_delay_minutes,
                    max(trip_progress_pct) as max_progress_pct,
                    avg(speed_kmh) as avg_speed_kmh
                from stg_vehicle_positions
                group by trip_id
            )
            select
                t.trip_id, t.route_id, t.service_date, t.direction_id, t.hour_of_day,
                t.scheduled_departure_time, t.scheduled_arrival_time,
                t.scheduled_departure_sec, t.headway_target_min, t.is_midnight_rollover,
                coalesce(p.ping_count, 0) as ping_count,
                coalesce(p.ping_count, 0) = 0 as is_ghost_bus,
                p.first_ping_sec, p.last_ping_sec,
                coalesce(p.avg_delay_seconds, 0.0) as avg_delay_seconds,
                coalesce(p.avg_delay_minutes, 0.0) as avg_delay_minutes,
                coalesce(p.max_progress_pct, 0.0) as max_progress_pct,
                coalesce(p.avg_speed_kmh, 0.0) as avg_speed_kmh,
                coalesce(w.rainfall_mm_hr, 0.0) as rainfall_mm_hr,
                coalesce(w.is_rain_event, false) as is_rain_event
            from stg_static_gtfs t
            left join pings_agg p on t.trip_id = p.trip_id
            left join stg_weather_hourly w
                on t.service_date = w.service_date and t.hour_of_day = w.hour_of_day;
        """)

        con.execute("""
            create or replace table mart_corridor_sla as
            with observed_headways as (
                select
                    route_id, service_date, direction_id, first_ping_sec, headway_target_min,
                    (first_ping_sec - lag(first_ping_sec) over (
                        partition by route_id, service_date, direction_id
                        order by first_ping_sec
                    )) / 60.0 as observed_headway_min
                from fct_trip_reconciliation
                where not is_ghost_bus and first_ping_sec is not null
            ),
            headway_stats as (
                select
                    route_id,
                    avg(observed_headway_min) as mean_headway_min,
                    var_pop(observed_headway_min) as var_headway_min,
                    avg(case when observed_headway_min < headway_target_min * 0.5 then 1.0 else 0.0 end) as bunching_index
                from observed_headways
                where observed_headway_min is not null and observed_headway_min > 0 and observed_headway_min <= 120
                group by route_id
            )
            select
                r.route_id,
                count(*) as scheduled_trips,
                sum(case when not r.is_ghost_bus then 1 else 0 end) as observed_trips,
                sum(case when r.is_ghost_bus then 1 else 0 end) as ghost_trips,
                round(100.0 * sum(case when r.is_ghost_bus then 1 else 0 end) / nullif(count(*), 0), 2) as ghost_bus_rate_pct,
                round(avg(case when not r.is_ghost_bus then r.avg_delay_minutes end), 2) as avg_delay_min,
                round(coalesce(h.mean_headway_min, 0.0), 2) as mean_headway_min,
                round(case when coalesce(h.mean_headway_min, 0.0) > 0 then coalesce(h.var_headway_min, 0.0) / (2.0 * h.mean_headway_min) else 0.0 end, 3) as excess_wait_time_min,
                round(coalesce(h.bunching_index, 0.0), 4) as bunching_index,
                round(100.0 * sum(case when not r.is_ghost_bus and r.avg_delay_seconds <= 300 then 1 else 0 end) / nullif(count(*), 0), 2) as on_time_performance_pct
            from fct_trip_reconciliation r
            left join headway_stats h on r.route_id = h.route_id
            group by r.route_id, h.mean_headway_min, h.var_headway_min, h.bunching_index
            order by ghost_bus_rate_pct desc, excess_wait_time_min desc;
        """)

        con.execute("""
            create or replace table mart_hourly_reliability as
            select
                service_date, hour_of_day,
                count(*) as scheduled_trips,
                sum(case when not is_ghost_bus then 1 else 0 end) as observed_trips,
                sum(case when is_ghost_bus then 1 else 0 end) as ghost_trips,
                round(100.0 * sum(case when is_ghost_bus then 1 else 0 end) / nullif(count(*), 0), 2) as ghost_bus_rate_pct,
                round(avg(case when not is_ghost_bus then avg_delay_minutes end), 2) as avg_delay_min,
                round(avg(rainfall_mm_hr), 2) as rainfall_mm_hr,
                max(case when is_rain_event then 1 else 0 end) = 1 as is_rain_event
            from fct_trip_reconciliation
            group by service_date, hour_of_day
            order by service_date, hour_of_day;
        """)

        con.execute(f"""
            create or replace table mart_quarantine_summary as
            with q as (select * from read_csv_auto('{quarantine_csv}', header=true)),
                 r as (select count(*) as total_raw from read_csv_auto('{raw_csv}', header=true))
            select
                q.failure_reason,
                count(*) as quarantined_count,
                round(100.0 * count(*) / nullif(sum(count(*)) over (), 0), 2) as share_of_quarantine_pct,
                round(100.0 * count(*) / nullif(max(r.total_raw), 0), 2) as drop_rate_pct
            from q cross join r
            group by q.failure_reason
            order by quarantined_count desc;
        """)
    finally:
        con.close()
    return True


def run_pipeline(
    raw_dir: Path = RAW_DIR,
    processed_dir: Path = PROCESSED_DIR,
    db_path: Path = DUCKDB_PATH,
) -> dict[str, Any]:
    """Run the analytics pipeline and write JSON exports to ``processed_dir``."""
    processed_dir.mkdir(parents=True, exist_ok=True)
    duckdb_built = _build_duckdb_warehouse(raw_dir, db_path)

    static_rows = _load_csv(raw_dir / "static_gtfs_trips.csv")
    clean_rows = _load_csv(raw_dir / "vehicle_positions_clean.csv")
    weather_rows = _load_csv(raw_dir / "weather_hourly.csv")
    quarantine_rows = _load_csv(raw_dir / "vehicle_positions_quarantine.csv")
    raw_rows = _load_csv(raw_dir / "vehicle_positions_raw.csv")

    weather_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    for w in weather_rows:
        key = (w["service_date"], int(w["hour_of_day"]))
        weather_by_key[key] = {
            "rainfall_mm_hr": float(w["rainfall_mm_hr"]),
            "is_rain_event": _to_bool(w["is_rain_event"]),
        }

    pings_by_trip: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in clean_rows:
        pings_by_trip[p["trip_id"]].append(
            {
                "sec": int(p["seconds_since_service_midnight"]),
                "delay_sec": float(p["delay_seconds"]),
                "speed_kmh": float(p["speed_kmh"]),
            }
        )

    reconciled: list[dict[str, Any]] = []
    for t in static_rows:
        trip_id = t["trip_id"]
        dep_sec = int(t["scheduled_departure_sec"])
        hour_of_day = (dep_sec // 3600) % 24
        service_date = t["service_date"]
        trip_pings = pings_by_trip.get(trip_id, [])
        w = weather_by_key.get((service_date, hour_of_day), {"rainfall_mm_hr": 0.0, "is_rain_event": False})

        if trip_pings:
            first_ping_sec = min(x["sec"] for x in trip_pings)
            avg_delay_sec = sum(x["delay_sec"] for x in trip_pings) / len(trip_pings)
        else:
            first_ping_sec = None
            avg_delay_sec = 0.0

        reconciled.append(
            {
                "trip_id": trip_id,
                "route_id": t["route_id"],
                "service_date": service_date,
                "direction_id": int(t["direction_id"]),
                "hour_of_day": hour_of_day,
                "headway_target_min": float(t["headway_target_min"]),
                "is_ghost_bus": len(trip_pings) == 0,
                "first_ping_sec": first_ping_sec,
                "avg_delay_seconds": avg_delay_sec,
                "avg_delay_minutes": avg_delay_sec / 60.0,
                "rainfall_mm_hr": w["rainfall_mm_hr"],
                "is_rain_event": w["is_rain_event"],
            }
        )

    # Group observed headways per route, service_date, direction
    trips_by_rdd: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for r in reconciled:
        if not r["is_ghost_bus"] and r["first_ping_sec"] is not None:
            trips_by_rdd[(r["route_id"], r["service_date"], r["direction_id"])].append(r)

    headways_by_route: dict[str, list[float]] = defaultdict(list)
    target_hw_by_route: dict[str, float] = {}
    for (route_id, _sdate, _dir), items in trips_by_rdd.items():
        items.sort(key=lambda x: x["first_ping_sec"])
        for prev, curr in zip(items, items[1:]):
            hw_min = (curr["first_ping_sec"] - prev["first_ping_sec"]) / 60.0
            if 0 < hw_min <= 120:
                headways_by_route[route_id].append(hw_min)
                target_hw_by_route[route_id] = curr["headway_target_min"]

    trips_by_route: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in reconciled:
        trips_by_route[r["route_id"]].append(r)

    corridors: list[dict[str, Any]] = []
    for route_id, items in trips_by_route.items():
        scheduled = len(items)
        observed_items = [x for x in items if not x["is_ghost_bus"]]
        observed = len(observed_items)
        ghosts = scheduled - observed
        avg_delay_min = (
            round(sum(x["avg_delay_minutes"] for x in observed_items) / observed, 2)
            if observed
            else 0.0
        )
        hws = headways_by_route.get(route_id, [])
        mean_hw = round(sum(hws) / len(hws), 2) if hws else 0.0
        ewt = excess_wait_time(hws)
        bunch = bunching_index(hws, target_hw_by_route.get(route_id))
        on_time = sum(1 for x in observed_items if x["avg_delay_seconds"] <= 300)
        otp_pct = round((on_time / scheduled) * 100.0, 2) if scheduled else 0.0

        corridors.append(
            {
                "route_id": route_id,
                "scheduled_trips": scheduled,
                "observed_trips": observed,
                "ghost_trips": ghosts,
                "ghost_bus_rate_pct": ghost_bus_rate(scheduled, observed),
                "avg_delay_min": avg_delay_min,
                "mean_headway_min": mean_hw,
                "excess_wait_time_min": ewt,
                "bunching_index": bunch,
                "on_time_performance_pct": otp_pct,
            }
        )

    corridors.sort(key=lambda c: (-c["ghost_bus_rate_pct"], -c["excess_wait_time_min"], c["route_id"]))

    # Hourly reliability & rain regression
    by_hour: dict[int, list[dict[str, Any]]] = defaultdict(list)
    by_date_hour: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for r in reconciled:
        by_hour[r["hour_of_day"]].append(r)
        by_date_hour[(r["service_date"], r["hour_of_day"])].append(r)

    hourly_reliability: list[dict[str, Any]] = []
    for hour in sorted(by_hour.keys()):
        items = by_hour[hour]
        obs = [x for x in items if not x["is_ghost_bus"]]
        hourly_reliability.append(
            {
                "hour_of_day": hour,
                "scheduled_trips": len(items),
                "observed_trips": len(obs),
                "ghost_trips": len(items) - len(obs),
                "ghost_bus_rate_pct": ghost_bus_rate(len(items), len(obs)),
                "avg_delay_min": round(sum(x["avg_delay_minutes"] for x in obs) / len(obs), 2) if obs else 0.0,
                "rainfall_mm_hr": round(sum(x["rainfall_mm_hr"] for x in items) / len(items), 2),
            }
        )

    rain_points: list[dict[str, float]] = []
    for (_d, _h), items in sorted(by_date_hour.items()):
        obs = [x for x in items if not x["is_ghost_bus"]]
        if not obs:
            continue
        rain_points.append(
            {
                "rainfall_mm_hr": round(sum(x["rainfall_mm_hr"] for x in items) / len(items), 2),
                "avg_delay_min": round(sum(x["avg_delay_minutes"] for x in obs) / len(obs), 2),
            }
        )

    regression = rain_delay_elasticity(
        [p["rainfall_mm_hr"] for p in rain_points],
        [p["avg_delay_min"] for p in rain_points],
    )
    rain_regression_payload = {**regression, "points": rain_points}

    # Quarantine summary
    total_raw = len(raw_rows)
    total_quarantined = len(quarantine_rows)
    reason_counts: dict[str, int] = defaultdict(int)
    for q in quarantine_rows:
        reason_counts[q["failure_reason"]] += 1

    breakdown = [
        {
            "failure_reason": reason,
            "quarantined_count": count,
            "share_of_quarantine_pct": round((count / total_quarantined) * 100.0, 2) if total_quarantined else 0.0,
            "drop_rate_pct": round((count / total_raw) * 100.0, 2) if total_raw else 0.0,
        }
        for reason, count in sorted(reason_counts.items(), key=lambda kv: -kv[1])
    ]
    quarantine_summary = {
        "total_raw_pings": total_raw,
        "total_clean_pings": len(clean_rows),
        "total_quarantined": total_quarantined,
        "drop_rate_pct": round((total_quarantined / total_raw) * 100.0, 2) if total_raw else 0.0,
        "breakdown": breakdown,
    }

    total_scheduled = len(reconciled)
    total_observed = sum(1 for r in reconciled if not r["is_ghost_bus"])
    avg_ewt = (
        round(sum(c["excess_wait_time_min"] for c in corridors) / len(corridors), 3)
        if corridors
        else 0.0
    )

    scorecard = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "warehouse_engine": "duckdb" if duckdb_built else "python_stdlib_fallback",
        "duckdb_path": str(db_path) if duckdb_built else None,
        "network_kpis": {
            "scheduled_trips": total_scheduled,
            "observed_trips": total_observed,
            "ghost_trips": total_scheduled - total_observed,
            "network_ghost_bus_rate_pct": ghost_bus_rate(total_scheduled, total_observed),
            "avg_excess_wait_time_min": avg_ewt,
            "rain_delay_elasticity_min_per_mm_hr": regression["slope_min_per_mm_hr"],
            "rain_r_squared": regression["r_squared"],
            "quarantine_drop_rate_pct": quarantine_summary["drop_rate_pct"],
        },
        "corridors": corridors,
        "hourly_reliability": hourly_reliability,
        "rain_regression": rain_regression_payload,
        "quarantine_summary": quarantine_summary,
    }

    (processed_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2), encoding="utf-8")
    (processed_dir / "corridors.json").write_text(json.dumps(corridors, indent=2), encoding="utf-8")
    (processed_dir / "hourly_reliability.json").write_text(json.dumps(hourly_reliability, indent=2), encoding="utf-8")
    (processed_dir / "rain_regression.json").write_text(json.dumps(rain_regression_payload, indent=2), encoding="utf-8")
    (processed_dir / "quarantine_summary.json").write_text(json.dumps(quarantine_summary, indent=2), encoding="utf-8")

    return scorecard


if __name__ == "__main__":
    result = run_pipeline()
    kpis = result["network_kpis"]
    print(f"Pipeline engine: {result['warehouse_engine']}")
    print(
        f"Network Ghost Bus Rate: {kpis['network_ghost_bus_rate_pct']}% | "
        f"Avg EWT: {kpis['avg_excess_wait_time_min']} min | "
        f"Rain Elasticity: {kpis['rain_delay_elasticity_min_per_mm_hr']} min/(mm/hr) | "
        f"Quarantine Drop Rate: {kpis['quarantine_drop_rate_pct']}%"
    )

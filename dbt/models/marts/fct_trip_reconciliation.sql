{{ config(materialized='table') }}

with trips as (
    select * from {{ ref('stg_static_gtfs') }}
),

pings_agg as (
    select
        trip_id,
        count(*) as ping_count,
        min(seconds_since_service_midnight) as first_ping_sec,
        max(seconds_since_service_midnight) as last_ping_sec,
        avg(delay_seconds) as avg_delay_seconds,
        avg(delay_minutes) as avg_delay_minutes,
        max(trip_progress_pct) as max_progress_pct,
        avg(speed_kmh) as avg_speed_kmh
    from {{ ref('stg_vehicle_positions') }}
    group by trip_id
),

weather as (
    select * from {{ ref('stg_weather_hourly') }}
)

select
    t.trip_id,
    t.route_id,
    t.service_date,
    t.direction_id,
    t.hour_of_day,
    t.scheduled_departure_time,
    t.scheduled_arrival_time,
    t.scheduled_departure_sec,
    t.headway_target_min,
    t.is_midnight_rollover,
    coalesce(p.ping_count, 0) as ping_count,
    case when coalesce(p.ping_count, 0) = {{ var('ghost_bus_ping_threshold', 0) }} then true else false end as is_ghost_bus,
    p.first_ping_sec,
    p.last_ping_sec,
    coalesce(p.avg_delay_seconds, 0.0) as avg_delay_seconds,
    coalesce(p.avg_delay_minutes, 0.0) as avg_delay_minutes,
    coalesce(p.max_progress_pct, 0.0) as max_progress_pct,
    coalesce(p.avg_speed_kmh, 0.0) as avg_speed_kmh,
    coalesce(w.rainfall_mm_hr, 0.0) as rainfall_mm_hr,
    coalesce(w.is_rain_event, false) as is_rain_event
from trips t
left join pings_agg p
    on t.trip_id = p.trip_id
left join weather w
    on t.service_date = w.service_date
   and t.hour_of_day = w.hour_of_day

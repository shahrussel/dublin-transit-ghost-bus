{{ config(materialized='view') }}

with source as (
    select * from read_csv_auto('../data/raw/vehicle_positions_clean.csv', header=true)
)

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
from source
where ping_id is not null
  and trip_id is not null
  and latitude between 53.15 and 53.55
  and longitude between -6.60 and -5.95

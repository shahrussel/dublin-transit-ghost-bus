{{ config(materialized='view') }}

with source as (
    select * from read_csv_auto('../data/raw/static_gtfs_trips.csv', header=true)
)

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
from source
where trip_id is not null
  and route_id is not null

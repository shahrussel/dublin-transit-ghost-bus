{{ config(materialized='view') }}

with source as (
    select * from read_csv_auto('../data/raw/weather_hourly.csv', header=true)
)

select
    cast(station_id as varchar) as station_id,
    cast(observation_hour_utc as timestamp) as observation_hour_utc,
    cast(service_date as date) as service_date,
    cast(hour_of_day as integer) as hour_of_day,
    cast(rainfall_mm_hr as double) as rainfall_mm_hr,
    cast(temperature_c as double) as temperature_c,
    cast(wind_speed_kmh as double) as wind_speed_kmh,
    cast(is_rain_event as boolean) as is_rain_event
from source
where service_date is not null
  and hour_of_day between 0 and 23

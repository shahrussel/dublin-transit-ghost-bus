{{ config(materialized='table') }}

with reconciled as (
    select * from {{ ref('fct_trip_reconciliation') }}
)

select
    service_date,
    hour_of_day,
    count(*) as scheduled_trips,
    sum(case when not is_ghost_bus then 1 else 0 end) as observed_trips,
    sum(case when is_ghost_bus then 1 else 0 end) as ghost_trips,
    round(100.0 * sum(case when is_ghost_bus then 1 else 0 end) / nullif(count(*), 0), 2) as ghost_bus_rate_pct,
    round(avg(case when not is_ghost_bus then avg_delay_minutes end), 2) as avg_delay_min,
    round(avg(rainfall_mm_hr), 2) as rainfall_mm_hr,
    max(case when is_rain_event then 1 else 0 end) = 1 as is_rain_event
from reconciled
group by service_date, hour_of_day
order by service_date, hour_of_day

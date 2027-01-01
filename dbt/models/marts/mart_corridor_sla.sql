{{ config(materialized='table') }}

with reconciled as (
    select * from {{ ref('fct_trip_reconciliation') }}
),

observed_headways as (
    select
        route_id,
        service_date,
        direction_id,
        first_ping_sec,
        (first_ping_sec - lag(first_ping_sec) over (
            partition by route_id, service_date, direction_id
            order by first_ping_sec
        )) / 60.0 as observed_headway_min,
        headway_target_min
    from reconciled
    where is_ghost_bus = false
      and first_ping_sec is not null
),

headway_stats as (
    select
        route_id,
        avg(observed_headway_min) as mean_headway_min,
        var_pop(observed_headway_min) as var_headway_min,
        avg(case
            when observed_headway_min < headway_target_min * {{ var('bunching_ratio_threshold', 0.5) }}
            then 1.0 else 0.0
        end) as bunching_index
    from observed_headways
    where observed_headway_min is not null
      and observed_headway_min > 0
      and observed_headway_min <= 120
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
    round(case
        when coalesce(h.mean_headway_min, 0.0) > 0
        then coalesce(h.var_headway_min, 0.0) / (2.0 * h.mean_headway_min)
        else 0.0
    end, 3) as excess_wait_time_min,
    round(coalesce(h.bunching_index, 0.0), 4) as bunching_index,
    round(100.0 * sum(case when not r.is_ghost_bus and r.avg_delay_seconds <= {{ var('late_arrival_seconds', 300) }} then 1 else 0 end) / nullif(count(*), 0), 2) as on_time_performance_pct
from reconciled r
left join headway_stats h
    on r.route_id = h.route_id
group by r.route_id, h.mean_headway_min, h.var_headway_min, h.bunching_index
order by ghost_bus_rate_pct desc, excess_wait_time_min desc

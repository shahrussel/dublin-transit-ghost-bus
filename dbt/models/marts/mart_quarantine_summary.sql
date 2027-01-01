{{ config(materialized='table') }}

with quarantine as (
    select * from read_csv_auto('../data/raw/vehicle_positions_quarantine.csv', header=true)
),

raw_count as (
    select count(*) as total_raw_pings
    from read_csv_auto('../data/raw/vehicle_positions_raw.csv', header=true)
)

select
    q.failure_reason,
    count(*) as quarantined_count,
    round(100.0 * count(*) / nullif(sum(count(*)) over (), 0), 2) as share_of_quarantine_pct,
    round(100.0 * count(*) / nullif(max(r.total_raw_pings), 0), 2) as drop_rate_pct
from quarantine q
cross join raw_count r
group by q.failure_reason
order by quarantined_count desc

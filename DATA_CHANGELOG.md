# Data Changelog — "What Broke & How I Fixed It"

Real-world GTFS-RT (TFI Dublin Bus) and weather telemetry feeds contain subtle data quality issues that silently corrupt reliability metrics if not caught at the contract boundary. This log documents each edge case encountered, why it breaks naive pipelines, and the fix implemented.

---

## 1. GTFS Midnight Rollover Timestamps (`25:10:00`)

- **What broke:** Static GTFS schedules represent trips running past midnight on the same service day using hours `>= 24` (e.g., `24:05:00`, `25:10:00` for 01:10 AM). Standard `datetime.strptime("%H:%M:%S")` raises a `ValueError` and drops late-night trips (notably on 24-hour corridors like `39A`, `E2`, `C1`, `C2`, `15`).
- **Fix:** Implemented a dedicated GTFS rollover parser in `src/contracts/` that parses `HH:MM:SS` into normalized seconds since service-day midnight (`hours * 3600 + minutes * 60 + seconds`) and computes day offset (`hours // 24`) for UTC alignment without losing late-night trips.

## 2. Out-of-Bounds GPS Jumps (Dublin Bounding Box)

- **What broke:** Occasional GTFS-RT vehicle position pings report coordinates at `(0.0, 0.0)` ("Null Island") or malformed lat/lon outside Greater Dublin, skewing route progress and distance calculations.
- **Fix:** Enforced a strict Dublin bounding-box contract (`lat` in `[53.15, 53.55]`, `lon` in `[-6.60, -5.95]`). Invalid pings are routed to the quarantine layer with failure reason `out_of_dublin_bbox` rather than silently dropped or allowed into marts.

## 3. Duplicate Vehicle Pings

- **What broke:** TFI GTFS-RT polling can emit identical `(vehicle_id, trip_id, timestamp)` records across consecutive fetches or retries. Counting duplicates inflates observed trip coverage and artificially reduces measured Excess Wait Time (EWT).
- **Fix:** Added deduplication keyed on vehicle/trip/timestamp before reconciliation, retaining one canonical ping per observation and recording duplicates in quarantine telemetry with failure reason `duplicate_vehicle_ping`.

## 4. Missing or Orphan `trip_id` Foreign Keys

- **What broke:** Real-time feeds intermittently emit empty `trip_id` values or IDs that do not exist in the loaded static GTFS schedule (e.g., unscheduled short-turns or schedule rollover mismatches). Naive inner joins silently hide these drops; naive left joins inflate "ghost bus" false positives.
- **Fix:** Validated every incoming `trip_id` against the static GTFS `trip_id` set at the contract boundary. Missing/unknown IDs are quarantined (`invalid_trip_id_fk`) and surfaced in `mart_quarantine_summary` so operators can separate data-feed defects from true operational cancellations.

## 5. Non-Monotonic Trip Progress

- **What broke:** GPS multipath interference or stale cached payloads occasionally cause a vehicle's reported progress/stop sequence to jump backward in time, breaking headway and bunching calculations.
- **Fix:** Added a monotonic trip progress check in the validation contract and quarantined regressions with failure reason `non_monotonic_trip_progress` during telemetry reconciliation.

## 6. Weather API Alignment & Offline Reproducibility

- **What broke:** Met Éireann Dublin Airport hourly rainfall data is keyed by hour and can be temporarily unavailable or rate-limited during local development and CI runs.
- **Fix:** Built a deterministic offline sample generator (`src/ingestion/generate_sample_data.py`) that produces realistic multi-day telemetry with injected ghost buses, GPS jumps, midnight rollovers, duplicate pings, missing `trip_id`s, and rain events so the entire pipeline, DuckDB warehouse, API, and tests run end-to-end with zero external API keys.

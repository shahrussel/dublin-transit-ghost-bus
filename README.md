# Dublin Transit Reliability & "Ghost Bus" Telemetry Engine

An end-to-end data engineering and analytics platform that tracks real-time reliability across **10 high-frequency Dublin Bus corridors** (`39A`, `E2`, `C1`, `C2`, `15`, `16`, `46A`, `140`, `145`, `155`), isolates **"Ghost Buses"** (scheduled trips that never appear in real-time telemetry), quantifies passenger **Excess Wait Time (EWT)** and **bunching**, and estimates **rain-delay elasticity** using Met Éireann Dublin Airport hourly rainfall data.

Built to run **100% offline** with a realistic reproducible telemetry snapshot, or **live** against the Transport for Ireland (TFI) GTFS-RT API.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Data Sources"]
        TFI["TFI GTFS-RT Protobuf API\n(or Offline Sample Generator)"]
        GTFS["Static GTFS Schedule"]
        MET["Met Éireann\nDublin Airport Rainfall"]
    end

    subgraph Contracts["Data Contracts & Quarantine"]
        VAL["Pydantic v2 Validators\n• Dublin BBox [53.15..53.55, -6.60..-5.95]\n• Midnight Rollover (25:10:00)\n• Duplicate Ping Dedup\n• trip_id FK Check"]
        QUAR["Quarantine Layer\n(Failure Reasons)"]
    end

    subgraph Warehouse["Analytics Warehouse"]
        DUCK["DuckDB\n(dublin_transit.duckdb)"]
        DBT["dbt Staging & Marts\n(fct_trip_reconciliation,\nmart_corridor_sla,\nmart_hourly_reliability,\nmart_quarantine_summary)"]
        JSON["JSON Exports\n(data/processed/)"]
    end

    subgraph Serving["Serving & Executive UI"]
        API["FastAPI Service\n(/health, /corridors,\n/corridors/{route_id}/sla,\n/rain-regression,\n/quarantine/summary)"]
        UI["NTA-Style Executive\nSLA Scorecard\n(dashboard/index.html)"]
    end

    TFI --> VAL
    GTFS --> VAL
    MET --> DUCK
    VAL -->|Valid Telemetry| DUCK
    VAL -->|Rejected Pings| QUAR
    QUAR --> DUCK
    DUCK --> DBT
    DBT --> JSON
    JSON --> API
    DUCK --> API
    JSON --> UI
```

---

## Business & Decision Outputs

- **Ghost Bus Rate (%)** — Percentage of scheduled trips with no matching valid real-time vehicle observation. Pinpoints corridors where passengers wait for buses that never materialize.
- **Excess Wait Time (EWT)** — Industry-standard headway irregularity metric:
  $$\text{EWT} = \frac{\text{Var}(h)}{2 \cdot \overline{h}}$$
  Measures how many extra minutes passengers wait beyond the ideal evenly spaced headway $\overline{h}$.
- **Bunching Index** — Captures the frequency of back-to-back arrivals causing service gaps downstream.
- **Rain-Delay Elasticity ($\text{min} / (\text{mm/hr})$)** — Ordinary Least Squares (OLS) slope linking hourly Dublin Airport rainfall intensity to corridor delay, enabling weather-adjusted SLA reporting.
- **Quarantine Drop Rate (%)** — Separates real-world data-feed anomalies (GPS jumps, duplicate pings, missing `trip_id`s) from true operational service failures.

---

## Quickstart

### 1. Offline Mode (No API Key Required)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1. Generate realistic multi-day Dublin telemetry with injected edge cases
python -m src.ingestion.generate_sample_data

# 2. Build DuckDB warehouse and JSON exports
python -m src.analytics.run_pipeline

# 3. Run unit and API tests
pytest -v tests/

# 4. Serve the FastAPI backend
uvicorn src.api.main:app --reload
```

Open `dashboard/index.html` directly in your browser to view the executive NTA-style SLA scorecard (it loads `data/processed/scorecard.json` automatically with an embedded fallback snapshot).

### 2. Live TFI API Mode

```bash
cp .env.example .env
# Add your TFI_API_KEY to .env
python -m src.ingestion.tfi_collector
```

### 3. Docker

```bash
docker build -t dublin-transit-ghost-bus .
docker run -p 8000:8000 dublin-transit-ghost-bus
```

---

## API Endpoints

| Endpoint | Description |
| --- | --- |
| `GET /health` | Service health check |
| `GET /corridors` | Corridor reliability leaderboard across all 10 routes |
| `GET /corridors/{route_id}/sla` | Detailed SLA metrics for a specific route (e.g., `39A`, `E2`, `46A`) |
| `GET /rain-regression` | OLS rain-delay elasticity statistics |
| `GET /quarantine/summary` | Breakdown of quarantined pings by failure reason |

---

## Data Quality & Edge Cases

See [DATA_CHANGELOG.md](DATA_CHANGELOG.md) for the **"What Broke & How I Fixed It"** log covering midnight rollover timestamps (`25:10:00`), Dublin bounding-box validation, duplicate ping deduplication, missing `trip_id` quarantine, and non-monotonic trip progress.

---

## Project Structure

```text
dublin-transit-ghost-bus/
├── .github/workflows/ci.yml    # Pytest, offline pipeline, optional dbt parse
├── dashboard/index.html        # Self-contained NTA-style executive SLA scorecard
├── data/                       # Raw sample snapshots & processed DuckDB/JSON
├── dbt/                        # dbt staging, marts, and schema tests
├── src/
│   ├── analytics/              # Metrics & DuckDB warehouse runner
│   ├── api/                    # FastAPI serving layer
│   ├── contracts/              # Pydantic v2 schemas & quarantine validator
│   └── ingestion/              # TFI GTFS-RT collector, Met Éireann & sample generator
├── tests/                      # Unit & API tests (contracts, metrics, API)
├── DATA_CHANGELOG.md           # Real-world GTFS-RT edge-case log
└── Dockerfile                  # Container image for FastAPI service
```

# Food Delivery & Q-Commerce: Real-Time Kitchen Prep & Rider Dispatch Estimator

A reproducible Bangalore dark-store deliverable: five quantile boosting models,
rider-GPS ETA features, live POS event ingestion, per-kitchen packing-buffer
validation, nightly retraining with drift monitoring, a SQL live-queue window,
and a Power BI export.

## What was built

| Layer | Deliverable |
|---|---|
| Real data | `data/raw/Banglore_traffic_Dataset.csv` — Kaggle Bangalore traffic (8,936 real road rows, 2022-01-01 → 2024-08-09, 8 areas) |
| Simulated workflow | `data/processed/orders.csv` — 52,884 deterministic orders derived from those real traffic rows (seed 42) |
| Rider telemetry | `data/processed/rider_gps_pings.csv` — 370,198 deterministic pre-dispatch courier pings; `training_orders.csv` adds dispatch-time GPS features |
| ML | 5 fitted `HistGradientBoostingRegressor(loss="quantile")` models: prep p50/p90, area-traffic ETA p50, **GPS ETA p50**, dispatch p50 |
| Live POS | `src/pos_ingest.py` + `data/pos_inbox/` — CSV/JSON event adapter that maps real POS events to the unchanged `src/features.py` contract |
| Calibration | `models/packing_buffer_calibration.csv` — 0–6 min hand-off buffer validated separately for each kitchen |
| SQL | `data/db/kitchen_dispatch.sqlite` with `COUNT(*) OVER (PARTITION BY store_id ... RANGE BETWEEN 1800 PRECEDING ...)` and POS event/order views |
| Ops | `scripts/nightly_retrain.py`, drift report/history, optional Windows Task Scheduler installer |
| Streamlit | `streamlit_app.py` + 11 pages (overview, live board, order simulator, kitchen operations, rider dispatch, business analytics, ML insights, SQL queue, Power BI, POS ingest, monitoring) |
| Power BI | `data/powerbi/` with fact/dimension CSVs, DAX measures, and an import guide |

## Quickstart

```bash
cd C:\Users\DEll\OneDrive\Desktop\kitchen
pip install -r requirements.txt

# 1. Rebuild everything (traffic -> GPS -> models -> calibration -> SQLite -> BI)
python scripts/build_all.py

# 2. Validate artifacts and run headless page tests
python scripts/validate.py
python scripts/smoke_app.py

# 3. Launch the app
streamlit run streamlit_app.py --server.port 8502
```

The full rebuild takes about 8 minutes; most of that is training five boosting
models and permutation importance. The app reads the generated artifacts and
starts in a few seconds.

## Model results (held-out Feb–Aug 2024)

| Model | Quantile | MAE (min) | Pinball loss | Coverage |
|---|---:|---:|---:|---:|
| Prep time | p50 | 3.27 | 1.64 | 0.499 |
| Prep time | p90 | 5.78 | 0.83 | 0.891 |
| Rider ETA (area traffic) | p50 | 2.60 | 1.30 | 0.502 |
| Rider ETA (**GPS trail**) | p50 | 2.90 | 1.45 | 0.498 |
| Dispatch delay | p50 | 2.23 | 1.12 | 0.631 |

The GPS model is selected automatically whenever its seven features are present
(recent speed, speed-derived ETA, speed variability, distance to store, ping
density, heading change, dwell share). Otherwise inference falls back to the
area-level traffic ETA model. The fallback keeps the original order feature
contract working unchanged.

> Traffic predictors are real. Historical order outcomes and rider GPS trails
> are simulated because the source dataset has no food orders or courier traces.
> The POS adapter is the production seam for real events.

## Live POS ingestion

Drop CSV/JSON event files into `data/pos_inbox/`, then press **Ingest POS inbox**
in the Streamlit app (or call `src.pos_ingest.ingest_pos_inbox()`). Ingestion:

1. validates, normalises and deduplicates `event_id`;
2. joins the real area-day traffic snapshot;
3. computes the exact 30-minute live queue per kitchen;
4. rolls events up to actual prep, rider ETA, waits, delivery and cancellation;
5. scores the order with the trained models and calibrated buffer;
6. writes `pos_events`, `pos_orders`, `pos_ingest_log`, and archives the file.

See `POS_EVENT_SCHEMA.md` for the full contract. A labelled example is at
`data/pos_inbox/sample_pos_events.csv` (demonstration data, not real customers).

## Packing buffer validation

The original 1.5-minute buffer was treated as a starting assumption.
`src/calibration.py` sweeps 0–6 minutes in 0.25-minute steps per kitchen on the
held-out window and minimises a weighted wait cost (rider idle time weighted
1.2× food waiting). Current recommendation: **0.25–0.50 min**, mean 0.41 min —
the default 1.5 min was conservative. `src/inference.py` applies the calibrated
buffer at scoring time.

## SQL live queue (the requested window function)

```sql
COUNT(*) OVER (PARTITION BY e.store_id) AS total_orders_at_store,
COUNT(*) OVER (
    PARTITION BY e.store_id
    ORDER BY e.event_epoch
    RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW
) AS active_orders_last_30m
```

`event_epoch` is integer seconds, so the 30-minute frame is evaluated at the
exact second a new order arrives. Full view: `sql/02_active_orders_window.sql`.

## Nightly retraining and drift

```bash
# Monitor only
python scripts/nightly_retrain.py --dry-run

# Always rebuild models nightly (default)
python scripts/nightly_retrain.py

# Only rebuild if drift is detected
python scripts/nightly_retrain.py --skip-if-stable

# Windows Task Scheduler (installs a 02:00 daily job; does not run it now)
powershell -ExecutionPolicy Bypass -File scripts\install_nightly_task.ps1
```

`src/monitoring.py` compares feature distributions (PSI, alert > 0.20) and
p50/p90/rider-ETA coverage against targets (alerts at 0.05/0.05/0.08). Results
are written to `results/drift_report.csv` and appended to
`results/drift_history.csv`. Live POS orders are used once at least 100 rows
exist; otherwise the latest 30 historical days are used.

## KPIs

- **Food wait for rider** = `max(0, prep_ready - rider_arrival)` minutes
- **Rider wait for food** = `max(0, rider_arrival - prep_ready)` minutes
- **On-time delivery %** = delivered within the promised window
- **Cancellation rate %** = cancelled orders / all orders
- **Live active orders** = SQL 30-minute partition window on arrival events

## Project structure

```
kitchen/
├── streamlit_app.py            # 11-page FoodFlow navigation entrypoint
├── app_pages/                  # overview, board, simulator, kitchen, dispatch,
│                               # analytics, insights, SQL, BI, POS, monitoring
├── src/                        # config, data_gen, gps, features, train, inference,
│                               # calibration, pos_ingest, monitoring, database, ...
├── sql/                        # schema, live-window, KPI views, POS views
├── scripts/                    # build_all, validate, smoke_app, nightly_retrain
├── data/
│   ├── raw/                    # real Kaggle CSV copy
│   ├── processed/              # orders, training_orders, predictions, GPS pings
│   ├── pos_inbox/              # POS event input files
│   ├── pos_archive/            # ingested source files
│   ├── db/                     # kitchen_dispatch.sqlite
│   └── powerbi/                # CSV sheets, DAX, import guide
├── models/                     # 5 joblib models, metadata, buffer calibration
└── results/                    # metrics, importance, drift, nightly log
```

## Documentation

- `DATASET_REPORT.md` — source, provenance, simulation rules, schema
- `MODEL_TRAINING_REPORT.md` — five-model training setup, metrics, limitations
- `SQL_AND_POWERBI.md` — SQL views, POS tables, KPI definitions, Power BI setup
- `POS_EVENT_SCHEMA.md` — live POS feed contract
- `OPS_AND_MONITORING.md` — drift and nightly retraining runbook

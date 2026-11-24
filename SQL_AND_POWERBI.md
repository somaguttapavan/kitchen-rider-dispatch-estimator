# SQL and Power BI companion guide

## 1. SQLite database

`data/db/kitchen_dispatch.sqlite` is rebuilt from `orders.csv`,
`training_orders.csv` (GPS features) and `predictions.csv` by `src/database.py`.

| Object | Grain | Purpose |
|---|---|---|
| `stores` | one per kitchen | 8 Bangalore stores, real OSM coordinates, kitchen capacity |
| `orders` | one per order | features, outcomes, model predictions, ETA source and calibrated buffer |
| `order_events` | 5 per order | arrived, dispatched, prep_complete, rider_arrived, delivered |
| `pos_events` | one POS event | immutable live feed, deduplicated by `event_id` |
| `pos_orders` | one live order | rolled-up POS features, outcomes and scored predictions |
| `pos_ingest_log` | one ingest run | audit: files read, events seen/inserted, orders upserted, errors |
| `v_live_order_queue` | one arrival event | exact live active-order count per kitchen |
| `v_order_kpis` | one per order | clean BI join (includes ETA source + buffer) |
| `v_daily_kpis` | store × day | service-level KPIs |
| `v_ml_impact` | store × day | baseline vs ML dispatch lift |
| `v_pos_event_stream` | one POS event | enriched live event feed for BI/ops |
| `v_pos_orders` | one live order | live outcomes + waits + predictions |
| `v_pos_ingest_log` | one ingest run | newest-first audit view |

Source SQL lives in `sql/01_schema.sql`, `sql/02_active_orders_window.sql`,
`sql/03_kpi_views.sql`, and `sql/04_pos_views.sql`.

## 2. Live active orders at the exact arrival second

```sql
CREATE VIEW v_live_order_queue AS
WITH arrivals AS (
    SELECT
        e.event_id, e.order_id, e.store_id, e.event_ts, e.event_epoch,
        COUNT(*) OVER (PARTITION BY e.store_id) AS total_orders_at_store,
        COUNT(*) OVER (
            PARTITION BY e.store_id ORDER BY e.event_epoch
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_arrivals,
        COUNT(*) OVER (
            PARTITION BY e.store_id ORDER BY e.event_epoch
            RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW
        ) AS active_orders_last_30m
    FROM order_events AS e
    WHERE e.event_type = 'order_arrived'
)
SELECT a.*, s.store_name, s.area_name, s.city, s.kitchen_capacity,
       ROUND(100.0 * a.active_orders_last_30m / s.kitchen_capacity, 1)
           AS capacity_used_pct
FROM arrivals AS a
JOIN stores AS s ON s.store_id = a.store_id;
```

Why this works:

- `PARTITION BY store_id` isolates each kitchen.
- `ORDER BY event_epoch` uses integer **seconds**, so the frame boundary is
  exact to the second — no minute bucketing.
- `RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW` counts arrivals within the
  trailing 30-minute prep window, i.e. kitchen queue depth at that instant.
- `COUNT(*) OVER (PARTITION BY store_id)` (no frame) gives lifetime orders for
  the kitchen, useful as a volume denominator.

The Streamlit live board and the `SQL live queue` page call this view with a
parameterised lookup:

```sql
SELECT * FROM v_live_order_queue
WHERE store_id = :store_id AND event_epoch = :event_epoch;
```

`src/pos_ingest.py::compute_queue_depths()` applies the same exact-second,
30-minute logic to incoming POS `order_created` events so live and historical
queue depths are defined identically.

## 3. KPI definitions

| KPI | SQL / formula |
|---|---|
| Food wait for rider | `AVG(food_wait_for_rider_min)` where value = `max(0, prep_ready − rider_arrival)` |
| Rider wait for food | `AVG(rider_wait_for_food_min)` where value = `max(0, rider_arrival − prep_ready)` |
| Expected food wait (scored) | `AVG(expected_food_wait_min)` from prediction vs chosen prep |
| Expected rider wait (scored) | `AVG(expected_rider_wait_min)` from prediction vs chosen prep |
| On-time delivery % | `100 × SUM(on_time) / COUNT(*)`; `on_time = delivery_minutes ≤ promised_minutes` |
| Cancellation rate % | `100 × SUM(cancelled) / COUNT(*)` |
| Live active orders | `active_orders_last_30m` from `v_live_order_queue` |
| ML on-time lift | `ml_on_time_pct − on_time_pct` in `v_ml_impact` |
| Validated packing buffer | `AVG(packing_buffer_min)`; per-kitchen value from calibration |
| GPS-scored share | share of rows where `rider_eta_source = 'gps'` |

`rider_eta_source` is `gps` when the seven courier-telemetry features are
present (GPS ETA model used) and `area_traffic` when inference falls back to the
traffic-only ETA model. `packing_buffer_min` is the calibrated 0–6 min hand-off
buffer applied at scoring time (0.25 min default across the current kitchens;
the historical 1.5 min remains the model's training default).

## 4. Power BI export

`python scripts/build_all.py` writes these files into `data/powerbi/`:

| File | Grain | Use |
|---|---|---|
| `fact_orders.csv` | one order | waits, on-time %, cancellations, prep/ETA/dispatch, ETA source, calibrated buffer |
| `fact_live_queue.csv` | one arrival | live active orders and capacity used |
| `v_daily_kpis.csv` | store × day | daily trends and store comparison |
| `v_ml_impact.csv` | store × day | ML dispatch lift |
| `dim_store.csv` | one store | area, city, real latitude/longitude |
| `dim_date.csv` | one day | calendar slicers |
| `measures.dax` | n/a | pre-written DAX measures |
| `powerbi_import_guide.md` | n/a | step-by-step import instructions |

`fact_orders.csv` exposes `rider_eta_pred`, `rider_eta_source`,
`packing_buffer_min`, `recommended_dispatch_min`, `prep_p50_pred` and
`prep_p90_pred` alongside the actual outcome columns. `v_pos_orders` in SQLite
carries the same fields for live POS orders; point Power BI at it when live
volume is available.

### Setup

1. **Get data → Text/CSV** and load every `*.csv` in `data/powerbi/`.
2. Set types: `date` → Date, `order_ts`/`event_ts` → DateTime, `on_time`,
   `cancelled`, `ml_on_time` → Whole Number, all `*_min`/`*_pct` → Decimal,
   `rider_eta_source` → Text.
3. Create relationships:
   - `fact_orders[store_id]` → `dim_store[store_id]` (1:*)
   - `fact_orders[date]` → `dim_date[date]` (1:*)
   - `fact_live_queue[store_id]` → `dim_store[store_id]` (1:*)
4. Paste `measures.dax` into a measure table named `_Measures`.
5. Build a report page with:
   - Cards: `On-time delivery %`, `Order cancellation rate %`,
     `Average validated packing buffer (min)`, `GPS-scored orders`
   - Clustered bar by area: `Food wait for rider (min)` vs `Rider wait for food (min)`
   - Line by date: `On-time delivery %`, `ML on-time delivery %`
   - Line by date: `Live active orders (30m)` by store
   - Matrix by store: `Average validated packing buffer (min)` and
     `GPS-scored orders`

### DAX measures

The generated `measures.dax` includes the original wait/on-time/cancellation
measures plus new operational ones:

```dax
Average validated packing buffer (min) = AVERAGE ( fact_orders[packing_buffer_min] )

GPS-scored orders =
CALCULATE ( COUNTROWS ( fact_orders ), fact_orders[rider_eta_source] = "gps" )
```

The full file also contains `Total orders`, `Food wait for rider (min)`,
`Rider wait for food (min)`, `On-time delivery %`, `Order cancellation rate %`,
`Average prep time (min)`, `Average dispatch delay (min)`, `ML on-time
delivery %`, `ML food wait for rider (min)`, `ML rider wait for food (min)`,
`On-time lift with ML (pp)`, `Live active orders (30m)` and
`Kitchen capacity used %`.

The `Power BI export` page in Streamlit has download buttons for every file
and shows the same DAX and KPI previews, so both tools stay in sync. The `POS
ingest` page exposes the live `v_pos_orders`/`v_pos_event_stream` views, and the
`Monitoring` page shows drift and calibration tables that can be exported for a
dedicated ops report.

"""Export flat sheets and DAX measures for the Power BI companion model."""

from __future__ import annotations

import pandas as pd

from . import database
from .config import POWERBI_DIR, STORE_COORDS

DAX_MEASURES = """// Paste into a Power BI measure table named "_Measures".
// Relationships: fact_orders[store_id] -> dim_store[store_id] (1:*)
//                fact_orders[date]     -> dim_date[date]       (1:*)

Total orders = COUNTROWS ( fact_orders )

Food wait for rider (min) = AVERAGE ( fact_orders[food_wait_for_rider_min] )

Rider wait for food (min) = AVERAGE ( fact_orders[rider_wait_for_food_min] )

On-time delivery % =
DIVIDE (
    CALCULATE ( COUNTROWS ( fact_orders ), fact_orders[on_time] = 1 ),
    COUNTROWS ( fact_orders )
)

Order cancellation rate % =
DIVIDE (
    CALCULATE ( COUNTROWS ( fact_orders ), fact_orders[cancelled] = 1 ),
    COUNTROWS ( fact_orders )
)

Average prep time (min) = AVERAGE ( fact_orders[prep_time_minutes] )

Average dispatch delay (min) = AVERAGE ( fact_orders[dispatch_delay_actual_min] )

Average validated packing buffer (min) = AVERAGE ( fact_orders[packing_buffer_min] )

GPS-scored orders = CALCULATE ( COUNTROWS ( fact_orders ), fact_orders[rider_eta_source] = "gps" )

ML on-time delivery % =
DIVIDE (
    CALCULATE ( COUNTROWS ( fact_orders ), fact_orders[ml_on_time] = 1 ),
    COUNTROWS ( fact_orders )
)

ML food wait for rider (min) = AVERAGE ( fact_orders[ml_food_wait_min] )

ML rider wait for food (min) = AVERAGE ( fact_orders[ml_rider_wait_min] )

On-time lift with ML (pp) = [ML on-time delivery %] - [On-time delivery %]

Live active orders (30m) = AVERAGE ( fact_live_queue[active_orders_last_30m] )

Kitchen capacity used % = AVERAGE ( fact_live_queue[capacity_used_pct] )
"""

IMPORT_GUIDE = """# Power BI companion model

The export folder contains ready-to-import flat tables generated from the same
configured database used by Streamlit (PostgreSQL or SQLite):

| File | Grain | Use |
|---|---|---|
| `fact_orders.csv` | one order | wait-time, on-time %, cancellation KPIs, ETA source, calibrated buffer |
| `fact_live_queue.csv` | one order arrival | live active orders per kitchen (`COUNT(*) OVER (PARTITION BY store_id)`) |
| `v_daily_kpis.csv` | store x day | trend charts and store comparisons |
| `v_ml_impact.csv` | store x day | baseline vs ML dispatch lift |
| `dim_store.csv` | one store | store/area attributes and real OSM coordinates |
| `dim_date.csv` | one day | calendar slicers |
| `measures.dax` | n/a | paste into a measure table |

## Steps

1. Power BI Desktop → **Get data → Text/CSV** → load all `*.csv` files.
2. In **Transform data**, set types: `date` to Date, `event_ts`/`order_ts` to
   DateTime, `on_time`, `cancelled`, `ml_on_time` to Whole Number, all
   `*_min` and `*_pct` columns to Decimal Number, and `rider_eta_source`
   (`gps` / `area_traffic`) to Text.
3. Create relationships:
   - `fact_orders[store_id]` → `dim_store[store_id]` (one-to-many)
   - `fact_orders[date]` → `dim_date[date]` (one-to-many)
   - `fact_live_queue[store_id]` → `dim_store[store_id]` (one-to-many)
4. Paste `measures.dax` into a new table called `_Measures`.
5. Build visuals:
   - Card + trend: `On-time delivery %`, `Order cancellation rate %`,
     `Average validated packing buffer (min)`, `GPS-scored orders`
   - Clustered bar by `dim_store[area_name]`: `Food wait for rider (min)` vs
     `Rider wait for food (min)` — this is the alignment diagnostic.
   - Line chart by `dim_date[date]`: `Live active orders (30m)` by store.
   - Matrix by store: `Average validated packing buffer (min)` and
     `GPS-scored orders`.
   - Matrix by area: `On-time lift with ML (pp)`.

## KPI definitions

- **Food wait for rider**: `max(0, prep_ready - rider_arrival)` minutes.
- **Rider wait for food**: `max(0, rider_arrival - prep_ready)` minutes.
- **Expected food / rider wait**: model-scored equivalents in
  `expected_food_wait_min` / `expected_rider_wait_min`.
- **On-time delivery %**: delivered within the promised window, minutes basis.
- **Cancellation rate %**: orders cancelled / all orders.
- **Live active orders**: SQL `COUNT(*) OVER (PARTITION BY store_id ORDER BY
  event_epoch RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW)` on arrival events.
- **Validated packing buffer**: per-kitchen 0-6 min hand-off buffer applied at
  scoring time (`packing_buffer_min`; 1.5 min remains the training default).
- **ETA source**: `gps` when courier telemetry fed the rider ETA model,
  otherwise `area_traffic` (fallback).
"""


def export_powerbi() -> list[str]:
    """Write all Power BI CSV sheets, DAX measures and the import guide."""
    POWERBI_DIR.mkdir(parents=True, exist_ok=True)

    frames = {
        "fact_orders.csv": database.query("SELECT * FROM v_order_kpis"),
        "fact_live_queue.csv": database.query("SELECT * FROM v_live_order_queue"),
        "v_daily_kpis.csv": database.query("SELECT * FROM v_daily_kpis"),
        "v_ml_impact.csv": database.query("SELECT * FROM v_ml_impact"),
    }

    store_rows = []
    for i, (area, (lat, lon)) in enumerate(sorted(STORE_COORDS.items()), start=1):
        store_rows.append(
            {
                "store_id": f"BLR-{i:02d}",
                "store_name": f"{area} dark store",
                "area_name": area,
                "city": "Bangalore",
                "latitude": lat,
                "longitude": lon,
                "kitchen_capacity": 8 + (i % 3) * 2,
            }
        )
    frames["dim_store.csv"] = pd.DataFrame(store_rows)

    dates = pd.to_datetime(sorted(frames["fact_orders.csv"]["date"].unique()))
    frames["dim_date.csv"] = pd.DataFrame(
        {
            "date": dates.strftime("%Y-%m-%d"),
            "year": dates.year,
            "month": dates.month,
            "month_name": dates.month_name(),
            "quarter": dates.quarter,
            "day_of_week": dates.dayofweek,
            "day_name": dates.day_name(),
            "is_weekend": (dates.dayofweek >= 5).astype(int),
        }
    )

    for filename, frame in frames.items():
        frame.to_csv(POWERBI_DIR / filename, index=False)

    (POWERBI_DIR / "measures.dax").write_text(DAX_MEASURES, encoding="utf-8")
    (POWERBI_DIR / "powerbi_import_guide.md").write_text(IMPORT_GUIDE, encoding="utf-8")
    print(f"  power bi: wrote {len(frames) + 2} files -> {POWERBI_DIR}")
    return list(frames) + ["measures.dax", "powerbi_import_guide.md"]

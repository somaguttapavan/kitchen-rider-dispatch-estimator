"""SQLite/PostgreSQL storage, live queue SQL, and KPI views."""

from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache

import numpy as np
import pandas as pd

from .config import DB_DIR, DB_PATH, POSTGRES_URL, SQL_DIR, STORE_COORDS

ORDER_COLUMNS = [
    "order_id", "order_ts", "event_epoch", "date", "store_id", "area_name",
    "item_count", "queue_depth_at_arrival", "traffic_volume",
    "average_speed_kmh", "travel_time_index", "congestion_level",
    "road_capacity_utilization", "incident_reports", "parking_usage",
    "weather_conditions", "roadwork", "road_count", "hour", "day_of_week",
    "is_peak", "prep_time_minutes", "rider_distance_km", "rider_eta_minutes",
    "dispatch_delay_actual_min", "dispatch_delay_optimal_min",
    "dispatch_delay_ml_min", "food_wait_for_rider_min",
    "rider_wait_for_food_min", "promised_minutes", "delivery_minutes",
    "on_time", "cancelled", "ml_food_wait_min", "ml_rider_wait_min",
    "ml_delivery_minutes", "ml_on_time", "prep_p50_pred", "prep_p90_pred",
    "rider_eta_pred", "rider_eta_source", "dispatch_model_pred",
    "dispatch_policy_p50_min", "dispatch_policy_p90_min",
    "packing_buffer_min", "recommended_dispatch_min",
    "expected_food_wait_min", "expected_rider_wait_min",
]


def _py(value):
    """Convert numpy/pandas scalars and small containers to database types."""
    if isinstance(value, (list, tuple, dict, set)):
        return json.dumps(value, default=str)
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return int(value)
    return value


def _sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")



def is_postgres_backend() -> bool:
    return bool(POSTGRES_URL)


@lru_cache(maxsize=1)
def _postgres_engine():
    if not POSTGRES_URL:
        raise RuntimeError("Set POSTGRES_URL in the project .env file to use PostgreSQL.")
    from sqlalchemy import create_engine

    return create_engine(POSTGRES_URL, pool_pre_ping=True, future=True)


def is_ready() -> bool:
    """Return whether the configured database has the project schema."""
    if not is_postgres_backend():
        return DB_PATH.exists()
    try:
        from sqlalchemy import text

        with _postgres_engine().connect() as conn:
            conn.execute(text("SELECT 1 FROM v_live_order_queue LIMIT 0"))
        return True
    except Exception:
        return False


def _postgres_script(conn, filename: str) -> None:
    """Execute the project's SQL scripts on PostgreSQL."""
    from sqlalchemy import text

    script = re.sub(r"(?m)^\s*--.*$", "", _sql(filename))
    if filename == "01_schema.sql":
        script = re.sub(r"INTEGER\s+PRIMARY KEY\s+AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", script, flags=re.I)
    for statement in script.split(";"):
        statement = statement.strip()
        if statement:
            conn.execute(text(statement))


def initialize_postgres() -> None:
    """Create the PostgreSQL tables and views in the selected database."""
    with _postgres_engine().begin() as conn:
        _postgres_script(conn, "01_schema.sql")
        for filename in ("02_active_orders_window.sql", "03_kpi_views.sql", "04_pos_views.sql"):
            _postgres_script(conn, filename)


def _postgres_rows(frame: pd.DataFrame, columns: list[str]) -> list[dict]:
    return [
        {column: _py(value) for column, value in row.items()}
        for row in frame.reindex(columns=columns).to_dict(orient="records")
    ]


def _postgres_insert(conn, table: str, columns: list[str], rows: list[dict], *, mode: str = "insert") -> None:
    if not rows:
        return
    from sqlalchemy import text

    names = ", ".join(f'"{column}"' for column in columns)
    values = ", ".join(f":{column}" for column in columns)
    sql = f'INSERT INTO "{table}" ({names}) VALUES ({values})'
    if mode == "ignore":
        sql += " ON CONFLICT DO NOTHING"
    elif mode == "replace":
        updates = ", ".join(f'"{column}" = EXCLUDED."{column}"' for column in columns if column != "order_id")
        sql += f' ON CONFLICT ("order_id") DO UPDATE SET {updates}'
    conn.execute(text(sql), rows)


def _build_postgres_database(orders: pd.DataFrame, predictions: pd.DataFrame) -> int:
    """Rebuild the configured PostgreSQL database from generated data and predictions."""
    from sqlalchemy import text

    with _postgres_engine().begin() as conn:
        _postgres_script(conn, "01_schema.sql")
        stores = []
        for i, (area, (lat, lon)) in enumerate(sorted(STORE_COORDS.items()), start=1):
            stores.append({"store_id": f"BLR-{i:02d}", "store_name": f"{area} dark store", "area_name": area,
                           "city": "Bangalore", "latitude": lat, "longitude": lon, "kitchen_capacity": 8 + (i % 3) * 2})
        _postgres_insert(conn, "stores", ["store_id", "store_name", "area_name", "city", "latitude", "longitude", "kitchen_capacity"], stores)

        merged = orders.merge(predictions, on="order_id", how="left", validate="one_to_one")
        merged["event_epoch"] = pd.to_datetime(merged["order_ts"]).astype("int64") // 1_000_000_000
        _postgres_insert(conn, "orders", ORDER_COLUMNS, _postgres_rows(merged, ORDER_COLUMNS))

        events = []
        for row in merged.to_dict("records"):
            base = int(row["event_epoch"])
            schedule = (("order_arrived", 0.0), ("order_dispatched", float(row["dispatch_delay_actual_min"])),
                        ("prep_complete", float(row["prep_time_minutes"])),
                        ("rider_arrived", float(row["dispatch_delay_actual_min"] + row["rider_eta_minutes"])),
                        ("delivered", float(row["delivery_minutes"])))
            for event_type, minute_offset in schedule:
                epoch = base + int(round(minute_offset * 60))
                events.append({"event_type": event_type, "order_id": row["order_id"], "store_id": row["store_id"],
                               "event_ts": pd.Timestamp(epoch, unit="s").strftime("%Y-%m-%d %H:%M:%S"),
                               "event_epoch": epoch, "item_count": int(row["item_count"]),
                               "queue_depth_at_arrival": int(row["queue_depth_at_arrival"])})
        events.sort(key=lambda item: (item["event_epoch"], item["event_type"]))
        _postgres_insert(conn, "order_events", ["event_type", "order_id", "store_id", "event_ts", "event_epoch", "item_count", "queue_depth_at_arrival"], events)
        for filename in ("02_active_orders_window.sql", "03_kpi_views.sql", "04_pos_views.sql"):
            _postgres_script(conn, filename)
        count = conn.execute(text("SELECT COUNT(*) FROM orders")).scalar_one()
    print(f"  database: {count:,} orders, {len(events):,} events -> PostgreSQL")
    return int(count)

def build_database(orders: pd.DataFrame, predictions: pd.DataFrame) -> int:
    """Rebuild the selected database from the order and prediction CSVs."""
    if is_postgres_backend():
        return _build_postgres_database(orders, predictions)
    DB_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(_sql("01_schema.sql"))
        conn.commit()

        stores = []
        for i, (area, (lat, lon)) in enumerate(sorted(STORE_COORDS.items()), start=1):
            stores.append(
                (
                    f"BLR-{i:02d}",
                    f"{area} dark store",
                    area,
                    "Bangalore",
                    lat,
                    lon,
                    8 + (i % 3) * 2,
                )
            )
        conn.executemany(
            "INSERT INTO stores VALUES (?, ?, ?, ?, ?, ?, ?)", stores
        )

        merged = orders.merge(predictions, on="order_id", how="left", validate="one_to_one")
        merged["event_epoch"] = (
            pd.to_datetime(merged["order_ts"]).astype("int64") // 1_000_000_000
        )
        order_rows = [
            tuple(_py(value) for value in record)
            for record in merged[ORDER_COLUMNS].itertuples(index=False, name=None)
        ]
        placeholders = ", ".join("?" for _ in ORDER_COLUMNS)
        conn.executemany(
            f"INSERT INTO orders ({', '.join(ORDER_COLUMNS)}) VALUES ({placeholders})",
            order_rows,
        )

        # One event per state transition. The arrival events drive the live
        # COUNT(*) OVER (PARTITION BY store_id ...) queue window.
        events: list[tuple] = []
        for row in merged.to_dict("records"):
            base = int(row["event_epoch"])
            order_id = row["order_id"]
            store_id = row["store_id"]
            item_count = int(row["item_count"])
            queue_depth = int(row["queue_depth_at_arrival"])
            schedule = (
                ("order_arrived", 0.0),
                ("order_dispatched", float(row["dispatch_delay_actual_min"])),
                ("prep_complete", float(row["prep_time_minutes"])),
                (
                    "rider_arrived",
                    float(row["dispatch_delay_actual_min"] + row["rider_eta_minutes"]),
                ),
                ("delivered", float(row["delivery_minutes"])),
            )
            for event_type, minute_offset in schedule:
                epoch = base + int(round(minute_offset * 60))
                events.append(
                    (
                        event_type,
                        order_id,
                        store_id,
                        pd.Timestamp(epoch, unit="s").strftime("%Y-%m-%d %H:%M:%S"),
                        epoch,
                        item_count,
                        queue_depth,
                    )
                )
        events.sort(key=lambda item: (item[4], item[0]))
        conn.executemany(
            "INSERT INTO order_events "
            "(event_type, order_id, store_id, event_ts, event_epoch, item_count, "
            "queue_depth_at_arrival) VALUES (?, ?, ?, ?, ?, ?, ?)",
            events,
        )

        conn.executescript(_sql("02_active_orders_window.sql"))
        conn.executescript(_sql("03_kpi_views.sql"))
        conn.executescript(_sql("04_pos_views.sql"))
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        print(f"  database: {count:,} orders, {len(events):,} events -> {DB_PATH}")
        return int(count)
    finally:
        conn.close()


def query(sql: str, params: dict | tuple | None = None) -> pd.DataFrame:
    """Run a read-only query and return a DataFrame."""
    if is_postgres_backend():
        from sqlalchemy import text

        with _postgres_engine().connect() as conn:
            return pd.read_sql_query(text(sql), conn, params=params)
    if not DB_PATH.exists():
        raise FileNotFoundError("Database missing. Run: python scripts/build_all.py")
    uri = f"file:{DB_PATH.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()


def active_orders_at(store_id: str, epoch_seconds: int) -> dict | None:
    """Live queue at an exact arrival second, using the SQL window view."""
    result = query(
        """
        SELECT * FROM v_live_order_queue
        WHERE store_id = :store_id AND event_epoch = :epoch
        LIMIT 1
        """,
        {"store_id": store_id, "epoch": int(epoch_seconds)},
    )
    if result.empty:
        return None
    return result.iloc[0].to_dict()


def recent_queue(store_id: str, limit: int = 200) -> pd.DataFrame:
    return query(
        """
        SELECT q.event_ts, q.order_id,
               e.item_count, e.queue_depth_at_arrival,
               q.total_orders_at_store, q.cumulative_arrivals,
               q.active_orders_last_30m, q.capacity_used_pct
        FROM v_live_order_queue AS q
        JOIN order_events AS e ON e.event_id = q.event_id
        WHERE q.store_id = :store_id
        ORDER BY q.event_epoch DESC
        LIMIT :limit
        """,
        {"store_id": store_id, "limit": int(limit)},
    )


def daily_kpis(store_id: str | None = None) -> pd.DataFrame:
    if store_id:
        return query(
            "SELECT * FROM v_daily_kpis WHERE store_id = :store_id ORDER BY date",
            {"store_id": store_id},
        )
    return query("SELECT * FROM v_daily_kpis ORDER BY date")


POS_EVENT_COLUMNS = [
    "event_id", "event_ts", "event_epoch", "store_id", "order_id", "event_type",
    "item_count", "rider_distance_km", "rider_lat", "rider_lon",
    "promised_minutes", "cancellation_reason", "source_system", "source_file",
    "queue_depth_at_arrival", "traffic_volume", "average_speed_kmh",
    "travel_time_index", "congestion_level", "weather_conditions",
    "ingested_at_utc",
]

POS_ORDER_COLUMNS = [
    "order_id", "store_id", "area_name", "order_ts", "event_epoch", "date",
    "item_count", "queue_depth_at_arrival", "traffic_volume",
    "average_speed_kmh", "travel_time_index", "congestion_level",
    "road_capacity_utilization", "incident_reports", "parking_usage",
    "weather_conditions", "roadwork", "rider_distance_km",
    "prep_time_minutes", "rider_eta_minutes", "dispatch_delay_actual_min",
    "food_wait_for_rider_min", "rider_wait_for_food_min", "promised_minutes",
    "delivery_minutes", "on_time", "cancelled", "gps_recent_speed_kmh",
    "gps_eta_from_speed_min", "gps_speed_std_kmh", "gps_distance_to_store_km",
    "gps_pings_last_5m",
    "gps_heading_change_deg", "gps_dwell_ratio", "prep_p50_pred",
    "prep_p90_pred", "rider_eta_pred", "rider_eta_source",
    "dispatch_model_pred", "recommended_dispatch_min", "packing_buffer_min",
    "expected_food_wait_min", "expected_rider_wait_min", "source_system",
    "source_file", "ingested_at_utc", "last_event_ts",
]

POS_LOG_COLUMNS = [
    "run_id", "started_at_utc", "source_files", "files_read", "events_seen",
    "events_inserted", "orders_upserted", "errors",
]


def insert_pos_data(
    events: pd.DataFrame, orders: pd.DataFrame, log: dict
) -> dict:
    """Upsert POS events/orders and record an ingest audit row."""
    if is_postgres_backend():
        from sqlalchemy import text

        with _postgres_engine().begin() as conn:
            before = conn.execute(text("SELECT COUNT(*) FROM pos_events")).scalar_one()
            _postgres_insert(conn, "pos_events", POS_EVENT_COLUMNS, _postgres_rows(events, POS_EVENT_COLUMNS), mode="ignore")
            _postgres_insert(conn, "pos_orders", POS_ORDER_COLUMNS, _postgres_rows(orders, POS_ORDER_COLUMNS), mode="replace")
            _postgres_insert(conn, "pos_ingest_log", POS_LOG_COLUMNS, [{column: _py(log.get(column)) for column in POS_LOG_COLUMNS}])
            after = conn.execute(text("SELECT COUNT(*) FROM pos_events")).scalar_one()
        return {"events_inserted": int(after-before), "events_seen": int(len(events)), "orders_upserted": int(len(orders))}
    if not DB_PATH.exists():
        raise FileNotFoundError("Database missing. Run: python scripts/build_all.py")

    conn = sqlite3.connect(DB_PATH)
    try:
        before = conn.execute("SELECT COUNT(*) FROM pos_events").fetchone()[0]
        event_rows = [
            tuple(_py(value) for value in row)
            for row in events.reindex(columns=POS_EVENT_COLUMNS).itertuples(index=False, name=None)
        ]
        conn.executemany(
            f"INSERT OR IGNORE INTO pos_events ({', '.join(POS_EVENT_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in POS_EVENT_COLUMNS)})",
            event_rows,
        )
        order_rows = [
            tuple(_py(value) for value in row)
            for row in orders.reindex(columns=POS_ORDER_COLUMNS).itertuples(index=False, name=None)
        ]
        conn.executemany(
            f"INSERT OR REPLACE INTO pos_orders ({', '.join(POS_ORDER_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in POS_ORDER_COLUMNS)})",
            order_rows,
        )
        log_row = tuple(_py(log.get(column)) for column in POS_LOG_COLUMNS)
        conn.execute(
            f"INSERT INTO pos_ingest_log ({', '.join(POS_LOG_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in POS_LOG_COLUMNS)})",
            log_row,
        )
        after = conn.execute("SELECT COUNT(*) FROM pos_events").fetchone()[0]
        conn.commit()
        return {
            "events_inserted": int(after - before),
            "events_seen": int(len(events)),
            "orders_upserted": int(len(order_rows)),
        }
    finally:
        conn.close()


def pos_orders(limit: int = 500) -> pd.DataFrame:
    return query("SELECT * FROM v_pos_orders ORDER BY order_ts DESC LIMIT :limit", {"limit": int(limit)})


def pos_events(limit: int = 1000) -> pd.DataFrame:
    return query("SELECT * FROM v_pos_event_stream ORDER BY event_epoch DESC LIMIT :limit", {"limit": int(limit)})


def pos_ingest_logs(limit: int = 20) -> pd.DataFrame:
    return query("SELECT * FROM v_pos_ingest_log LIMIT :limit", {"limit": int(limit)})


def pos_live_queue(epoch_seconds: int | None = None) -> pd.DataFrame:
    """Count distinct open POS orders per store in the trailing 30 minutes."""
    if epoch_seconds is None:
        epoch_seconds = int(pd.Timestamp.now().timestamp())
    capacity_floor = "GREATEST(COALESCE(s.kitchen_capacity, 1), 1)" if is_postgres_backend() else "MAX(COALESCE(s.kitchen_capacity, 1), 1)"
    sql = f"""
        WITH created AS (
            SELECT
                e.store_id,
                e.order_id,
                MIN(e.event_epoch) AS created_epoch,
                MAX(e.item_count) AS item_count
            FROM pos_events AS e
            WHERE e.event_type IN ('order_created', 'order_arrived')
              AND e.event_epoch BETWEEN :start_epoch AND :end_epoch
            GROUP BY e.store_id, e.order_id
        ), open_orders AS (
            SELECT c.*
            FROM created AS c
            WHERE NOT EXISTS (
                SELECT 1
                FROM pos_events AS done
                WHERE done.store_id = c.store_id
                  AND done.order_id = c.order_id
                  AND done.event_type IN ('delivered', 'cancelled')
                  AND done.event_epoch >= c.created_epoch
                  AND done.event_epoch <= :end_epoch
            )
        )
        SELECT
            s.store_id,
            s.area_name,
            COALESCE(COUNT(o.order_id), 0) AS active_orders,
            COALESCE(SUM(o.item_count), 0) AS active_items,
            COALESCE(MAX(s.kitchen_capacity), 1) AS kitchen_capacity,
            ROUND(
                100.0 * COALESCE(COUNT(o.order_id), 0)
                / {capacity_floor},
                1
            ) AS utilization_pct
        FROM stores AS s
        LEFT JOIN open_orders AS o ON o.store_id = s.store_id
        GROUP BY s.store_id, s.area_name
        ORDER BY active_orders DESC, s.area_name
        """
    return query(
        sql,
        {
            "start_epoch": int(epoch_seconds) - 1800,
            "end_epoch": int(epoch_seconds),
        },
    )


def insert_simulated_order(event: dict, order: dict) -> None:
    """Persist an interactive demo order through the same POS event tables."""
    if is_postgres_backend():
        with _postgres_engine().begin() as conn:
            _postgres_insert(conn, "pos_events", POS_EVENT_COLUMNS, [{column: _py(event.get(column)) for column in POS_EVENT_COLUMNS}], mode="ignore")
            _postgres_insert(conn, "pos_orders", POS_ORDER_COLUMNS, [{column: _py(order.get(column)) for column in POS_ORDER_COLUMNS}], mode="replace")
        return
    if not DB_PATH.exists():
        raise FileNotFoundError("Database missing. Run: python scripts/build_all.py")
    event_row = tuple(_py(event.get(column)) for column in POS_EVENT_COLUMNS)
    order_row = tuple(_py(order.get(column)) for column in POS_ORDER_COLUMNS)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            f"INSERT OR IGNORE INTO pos_events ({', '.join(POS_EVENT_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in POS_EVENT_COLUMNS)})",
            event_row,
        )
        conn.execute(
            f"INSERT OR REPLACE INTO pos_orders ({', '.join(POS_ORDER_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in POS_ORDER_COLUMNS)})",
            order_row,
        )


def backup_pos_tables() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Preserve live POS rows before build_database recreates the file."""
    if is_postgres_backend():
        if not is_ready():
            return pd.DataFrame(), pd.DataFrame()
    elif not DB_PATH.exists():
        return pd.DataFrame(), pd.DataFrame()
    try:
        events = query("SELECT * FROM pos_events")
        orders = query("SELECT * FROM pos_orders")
    except Exception:  # noqa: BLE001 - older DB without POS tables
        return pd.DataFrame(), pd.DataFrame()
    return events, orders


def restore_pos_tables(events: pd.DataFrame, orders: pd.DataFrame) -> int:
    """Restore POS rows into a freshly rebuilt database."""
    if events.empty and orders.empty:
        return 0
    if is_postgres_backend():
        with _postgres_engine().begin() as conn:
            _postgres_insert(conn, "pos_events", POS_EVENT_COLUMNS, _postgres_rows(events, POS_EVENT_COLUMNS), mode="ignore")
            _postgres_insert(conn, "pos_orders", POS_ORDER_COLUMNS, _postgres_rows(orders, POS_ORDER_COLUMNS), mode="replace")
        return int(len(orders))
    conn = sqlite3.connect(DB_PATH)
    try:
        if not events.empty:
            rows = [
                tuple(_py(value) for value in row)
                for row in events.reindex(columns=POS_EVENT_COLUMNS).itertuples(index=False, name=None)
            ]
            conn.executemany(
                f"INSERT OR IGNORE INTO pos_events ({', '.join(POS_EVENT_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in POS_EVENT_COLUMNS)})",
                rows,
            )
        if not orders.empty:
            rows = [
                tuple(_py(value) for value in row)
                for row in orders.reindex(columns=POS_ORDER_COLUMNS).itertuples(index=False, name=None)
            ]
            conn.executemany(
                f"INSERT OR REPLACE INTO pos_orders ({', '.join(POS_ORDER_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in POS_ORDER_COLUMNS)})",
                rows,
            )
        conn.commit()
        return int(len(orders))
    finally:
        conn.close()

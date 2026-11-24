-- Kitchen dispatch schema source (SQLite syntax adapted for PostgreSQL by src/database.py).
DROP VIEW IF EXISTS v_pos_orders;
DROP VIEW IF EXISTS v_pos_event_stream;
DROP VIEW IF EXISTS v_pos_ingest_log;
DROP VIEW IF EXISTS v_live_order_queue;
DROP VIEW IF EXISTS v_ml_impact;
DROP VIEW IF EXISTS v_daily_kpis;
DROP VIEW IF EXISTS v_order_kpis;
DROP TABLE IF EXISTS pos_ingest_log;
DROP TABLE IF EXISTS pos_orders;
DROP TABLE IF EXISTS pos_events;
DROP TABLE IF EXISTS order_events;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS stores;

CREATE TABLE stores (
    store_id        TEXT PRIMARY KEY,
    store_name      TEXT NOT NULL,
    area_name       TEXT NOT NULL,
    city            TEXT NOT NULL,
    latitude        REAL,
    longitude       REAL,
    kitchen_capacity INTEGER
);

CREATE TABLE orders (
    order_id                 TEXT PRIMARY KEY,
    order_ts                 TEXT NOT NULL,
    event_epoch              INTEGER NOT NULL,
    date                     TEXT NOT NULL,
    store_id                 TEXT NOT NULL REFERENCES stores(store_id),
    area_name                TEXT,
    item_count               INTEGER,
    queue_depth_at_arrival   INTEGER,
    traffic_volume           REAL,
    average_speed_kmh        REAL,
    travel_time_index        REAL,
    congestion_level         REAL,
    road_capacity_utilization REAL,
    incident_reports         REAL,
    parking_usage            REAL,
    weather_conditions       TEXT,
    roadwork                 INTEGER,
    road_count               INTEGER,
    hour                     INTEGER,
    day_of_week              INTEGER,
    is_peak                  INTEGER,
    prep_time_minutes        REAL,
    rider_distance_km        REAL,
    rider_eta_minutes        REAL,
    dispatch_delay_actual_min REAL,
    dispatch_delay_optimal_min REAL,
    dispatch_delay_ml_min    REAL,
    food_wait_for_rider_min  REAL,
    rider_wait_for_food_min  REAL,
    promised_minutes         REAL,
    delivery_minutes         REAL,
    on_time                  INTEGER,
    cancelled                INTEGER,
    ml_food_wait_min         REAL,
    ml_rider_wait_min        REAL,
    ml_delivery_minutes      REAL,
    ml_on_time               INTEGER,
    prep_p50_pred            REAL,
    prep_p90_pred            REAL,
    rider_eta_pred           REAL,
    rider_eta_source         TEXT,
    dispatch_model_pred      REAL,
    dispatch_policy_p50_min  REAL,
    dispatch_policy_p90_min  REAL,
    packing_buffer_min       REAL,
    recommended_dispatch_min REAL,
    expected_food_wait_min   REAL,
    expected_rider_wait_min  REAL
);

CREATE TABLE order_events (
    event_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type   TEXT NOT NULL,
    order_id     TEXT NOT NULL,
    store_id     TEXT NOT NULL,
    event_ts     TEXT NOT NULL,
    event_epoch  INTEGER NOT NULL,
    item_count   INTEGER,
    queue_depth_at_arrival INTEGER
);

-- Live POS event ingest. Events are immutable and deduplicated by event_id;
-- pos_orders is the order-level roll-up used by the app and monitoring.
CREATE TABLE pos_events (
    event_id                TEXT PRIMARY KEY,
    event_ts                TEXT NOT NULL,
    event_epoch             INTEGER NOT NULL,
    store_id                TEXT NOT NULL REFERENCES stores(store_id),
    order_id                TEXT NOT NULL,
    event_type              TEXT NOT NULL,
    item_count              INTEGER,
    rider_distance_km       REAL,
    rider_lat               REAL,
    rider_lon               REAL,
    promised_minutes        REAL,
    cancellation_reason     TEXT,
    source_system           TEXT,
    source_file             TEXT,
    queue_depth_at_arrival  INTEGER,
    traffic_volume          REAL,
    average_speed_kmh       REAL,
    travel_time_index       REAL,
    congestion_level        REAL,
    weather_conditions      TEXT,
    ingested_at_utc         TEXT NOT NULL
);

CREATE TABLE pos_orders (
    order_id                 TEXT PRIMARY KEY,
    store_id                 TEXT NOT NULL REFERENCES stores(store_id),
    area_name                TEXT,
    order_ts                 TEXT NOT NULL,
    event_epoch              INTEGER NOT NULL,
    date                     TEXT NOT NULL,
    item_count               INTEGER,
    queue_depth_at_arrival   INTEGER,
    traffic_volume           REAL,
    average_speed_kmh        REAL,
    travel_time_index        REAL,
    congestion_level         REAL,
    road_capacity_utilization REAL,
    incident_reports         REAL,
    parking_usage            REAL,
    weather_conditions       TEXT,
    roadwork                 INTEGER,
    rider_distance_km        REAL,
    prep_time_minutes        REAL,
    rider_eta_minutes        REAL,
    dispatch_delay_actual_min REAL,
    food_wait_for_rider_min  REAL,
    rider_wait_for_food_min  REAL,
    promised_minutes         REAL,
    delivery_minutes         REAL,
    on_time                  INTEGER,
    cancelled                INTEGER,
    gps_recent_speed_kmh     REAL,
    gps_eta_from_speed_min   REAL,
    gps_speed_std_kmh        REAL,
    gps_distance_to_store_km REAL,
    gps_pings_last_5m        INTEGER,
    gps_heading_change_deg   REAL,
    gps_dwell_ratio          REAL,
    prep_p50_pred            REAL,
    prep_p90_pred            REAL,
    rider_eta_pred           REAL,
    rider_eta_source         TEXT,
    dispatch_model_pred      REAL,
    recommended_dispatch_min REAL,
    packing_buffer_min       REAL,
    expected_food_wait_min   REAL,
    expected_rider_wait_min  REAL,
    source_system            TEXT,
    source_file              TEXT,
    ingested_at_utc          TEXT NOT NULL,
    last_event_ts            TEXT NOT NULL
);

CREATE TABLE pos_ingest_log (
    log_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            TEXT NOT NULL,
    started_at_utc    TEXT NOT NULL,
    source_files      TEXT NOT NULL,
    files_read        INTEGER NOT NULL,
    events_seen       INTEGER NOT NULL,
    events_inserted   INTEGER NOT NULL,
    orders_upserted   INTEGER NOT NULL,
    errors            TEXT
);

CREATE INDEX idx_events_store_epoch ON order_events(store_id, event_type, event_epoch);
CREATE INDEX idx_orders_store_ts ON orders(store_id, order_ts);
CREATE INDEX idx_orders_date ON orders(date);
CREATE INDEX idx_pos_events_store_epoch ON pos_events(store_id, event_type, event_epoch);
CREATE INDEX idx_pos_orders_store_ts ON pos_orders(store_id, order_ts);

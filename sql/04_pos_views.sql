-- Views over the live POS feed. These mirror the historical KPI views so the
-- same food-wait / rider-wait / on-time definitions apply to real events.
DROP VIEW IF EXISTS v_pos_orders;
DROP VIEW IF EXISTS v_pos_event_stream;
DROP VIEW IF EXISTS v_pos_ingest_log;

CREATE VIEW v_pos_event_stream AS
SELECT
    e.event_id,
    e.event_ts,
    e.event_epoch,
    e.store_id,
    s.store_name,
    s.area_name,
    e.order_id,
    e.event_type,
    e.item_count,
    e.rider_distance_km,
    e.rider_lat,
    e.rider_lon,
    e.queue_depth_at_arrival,
    e.traffic_volume,
    e.average_speed_kmh,
    e.travel_time_index,
    e.congestion_level,
    e.weather_conditions,
    e.source_system,
    e.source_file,
    e.ingested_at_utc
FROM pos_events AS e
JOIN stores AS s ON s.store_id = e.store_id;

CREATE VIEW v_pos_orders AS
SELECT
    o.order_id,
    o.order_ts,
    o.date,
    o.store_id,
    s.store_name,
    o.area_name,
    s.city,
    o.item_count,
    o.queue_depth_at_arrival,
    o.weather_conditions,
    o.roadwork,
    o.congestion_level,
    o.traffic_volume,
    o.travel_time_index,
    o.rider_distance_km,
    o.gps_recent_speed_kmh,
    o.gps_eta_from_speed_min,
    o.gps_pings_last_5m,
    o.prep_time_minutes,
    o.prep_p50_pred,
    o.prep_p90_pred,
    o.rider_eta_minutes,
    o.rider_eta_pred,
    o.rider_eta_source,
    o.recommended_dispatch_min,
    o.packing_buffer_min,
    o.dispatch_delay_actual_min,
    o.food_wait_for_rider_min,
    o.rider_wait_for_food_min,
    o.expected_food_wait_min,
    o.expected_rider_wait_min,
    o.promised_minutes,
    o.delivery_minutes,
    o.on_time,
    o.cancelled,
    o.source_system,
    o.source_file,
    o.ingested_at_utc
FROM pos_orders AS o
JOIN stores AS s ON s.store_id = o.store_id;

CREATE VIEW v_pos_ingest_log AS
SELECT * FROM pos_ingest_log ORDER BY log_id DESC;

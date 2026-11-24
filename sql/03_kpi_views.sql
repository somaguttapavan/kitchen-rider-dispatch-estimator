-- Power BI / Streamlit KPI views.
DROP VIEW IF EXISTS v_ml_impact;
DROP VIEW IF EXISTS v_daily_kpis;
DROP VIEW IF EXISTS v_order_kpis;

CREATE VIEW v_order_kpis AS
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
    o.congestion_level,
    o.traffic_volume,
    o.travel_time_index,
    o.prep_time_minutes,
    o.prep_p50_pred,
    o.prep_p90_pred,
    o.rider_distance_km,
    o.rider_eta_minutes,
    o.rider_eta_pred,
    o.rider_eta_source,
    o.packing_buffer_min,
    o.dispatch_delay_actual_min,
    o.dispatch_delay_optimal_min,
    o.dispatch_model_pred,
    o.recommended_dispatch_min,
    o.food_wait_for_rider_min,
    o.rider_wait_for_food_min,
    o.ml_food_wait_min,
    o.ml_rider_wait_min,
    o.delivery_minutes,
    o.promised_minutes,
    o.on_time,
    o.ml_on_time,
    o.cancelled
FROM orders AS o
JOIN stores AS s ON s.store_id = o.store_id;

CREATE VIEW v_daily_kpis AS
SELECT
    date,
    store_id,
    MAX(store_name) AS store_name,
    MAX(area_name) AS area_name,
    COUNT(*) AS orders,
    ROUND(CAST(AVG(food_wait_for_rider_min) AS NUMERIC), 2) AS avg_food_wait_for_rider_min,
    ROUND(CAST(AVG(rider_wait_for_food_min) AS NUMERIC), 2) AS avg_rider_wait_for_food_min,
    ROUND(100.0 * SUM(on_time) / COUNT(*), 2) AS on_time_pct,
    ROUND(100.0 * SUM(cancelled) / COUNT(*), 2) AS cancellation_pct,
    ROUND(CAST(AVG(prep_time_minutes) AS NUMERIC), 2) AS avg_prep_min,
    ROUND(CAST(AVG(dispatch_delay_actual_min) AS NUMERIC), 2) AS avg_dispatch_delay_min,
    ROUND(CAST(AVG(ml_food_wait_min) AS NUMERIC), 2) AS ml_food_wait_min,
    ROUND(CAST(AVG(ml_rider_wait_min) AS NUMERIC), 2) AS ml_rider_wait_min,
    ROUND(100.0 * SUM(ml_on_time) / COUNT(*), 2) AS ml_on_time_pct
FROM v_order_kpis
GROUP BY date, store_id;

CREATE VIEW v_ml_impact AS
SELECT
    date,
    store_id,
    MAX(area_name) AS area_name,
    COUNT(*) AS orders,
    ROUND(CAST(AVG(food_wait_for_rider_min - ml_food_wait_min) AS NUMERIC), 2) AS food_wait_saved_min,
    ROUND(CAST(AVG(rider_wait_for_food_min - ml_rider_wait_min) AS NUMERIC), 2) AS rider_wait_saved_min,
    ROUND(100.0 * (AVG(ml_on_time) - AVG(on_time)), 2) AS on_time_lift_pp
FROM v_order_kpis
GROUP BY date, store_id;

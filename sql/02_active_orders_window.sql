-- =============================================================================
-- LIVE ACTIVE ORDERS PER KITCHEN, AT THE EXACT SECOND A NEW ORDER ARRIVES
-- =============================================================================
-- COUNT(*) OVER (PARTITION BY store_id) gives the lifetime order count per
-- kitchen. Adding ORDER BY event_epoch + a 1800-second RANGE frame turns it
-- into the number of orders still active in the kitchen right now (a 30-minute
-- prep window). RANGE works on the integer epoch here, so "exact second"
-- really is exact -- no minute bucketing or approximation.
-- =============================================================================

CREATE VIEW v_live_order_queue AS
WITH arrivals AS (
    SELECT
        e.event_id,
        e.order_id,
        e.store_id,
        e.event_ts,
        e.event_epoch,
        e.item_count,
        e.queue_depth_at_arrival,
        COUNT(*) OVER (PARTITION BY e.store_id) AS total_orders_at_store,
        COUNT(*) OVER (
            PARTITION BY e.store_id
            ORDER BY e.event_epoch
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_arrivals,
        COUNT(*) OVER (
            PARTITION BY e.store_id
            ORDER BY e.event_epoch
            RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW
        ) AS active_orders_last_30m
    FROM order_events AS e
    WHERE e.event_type = 'order_arrived'
)
SELECT
    a.*,
    s.store_name,
    s.area_name,
    s.city,
    s.kitchen_capacity,
    ROUND(100.0 * a.active_orders_last_30m / s.kitchen_capacity, 1) AS capacity_used_pct
FROM arrivals AS a
JOIN stores AS s ON s.store_id = a.store_id;

-- Parameterised lookup used by the Streamlit live board:
-- SELECT * FROM v_live_order_queue
-- WHERE store_id = :store_id AND event_epoch = :event_epoch;

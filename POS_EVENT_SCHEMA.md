# POS event feed contract

`src/pos_ingest.py` accepts newline-delimited CSV or JSON files dropped into
`data/pos_inbox/`. The core ingestion, feature mapping, model scoring and
SQLite audit are source-agnostic: replace `read_pos_files()` with an API poll
and leave `src/features.py` unchanged.

## Required columns

| Column | Type | Notes |
|---|---|---|
| `event_id` | string | Globally unique; duplicate IDs are ignored on re-ingest. |
| `event_ts` | ISO datetime | `YYYY-MM-DD HH:MM:SS` or ISO 8601. |
| `store_id` | string | One of `BLR-01` … `BLR-08`. |
| `order_id` | string | POS order identifier. |
| `event_type` | string | See allowed values below. |

## Optional columns

| Column | Type | Notes |
|---|---|---|
| `item_count` | integer | Taken from `order_created` when present. |
| `rider_distance_km` | float | Dispatch distance; defaults to 3 km. |
| `rider_lat`, `rider_lon` | float | Courier GPS fix. Two or more fixes per order enable the GPS ETA model. |
| `promised_minutes` | float | Customer promise; derived from items/congestion when absent. |
| `cancellation_reason` | string | Stored with the `cancelled` event. |
| `source_system` | string | Defaults to `POS_FILE`. |

Allowed `event_type` values: `order_created`, `prep_started`, `prep_complete`,
`rider_assigned`, `rider_arrived`, `handed_over`, `delivered`, `cancelled`.

## What ingestion does

1. Validates the schema, normalises timestamps/IDs and deduplicates `event_id`.
2. Joins the real Bangalore area-day traffic table on store area and date.
3. Computes the exact live queue with the same 30-minute window used by SQL.
4. Rolls events up to one order row and derives actual prep, rider ETA,
   dispatch, food wait, rider wait, delivery and cancellation outcomes.
5. Scores the order with `prep_p50`, `prep_p90`, the GPS ETA model (when rider
   coordinates exist) or the traffic ETA fallback, and the calibrated
   per-kitchen packing buffer.
6. Writes `pos_events`, `pos_orders` and `pos_ingest_log`, then archives the
   source files under `data/pos_archive/`.

A labelled schema example is in `data/pos_inbox/sample_pos_events.csv`. It is
**not** real customer data and exists only to demonstrate the feed shape.

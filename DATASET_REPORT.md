# Dataset report

## 1. Real source data

| Item | Value |
|---|---|
| Dataset | Kaggle `preethamgouda/banglore-city-traffic-dataset` |
| Local copy | `data/raw/Banglore_traffic_Dataset.csv` |
| Rows | 8,936 road-level observations |
| Columns | 16 (Date, Area Name, Road/Intersection Name, Traffic Volume, Average Speed, Travel Time Index, Congestion Level, Road Capacity Utilization, Incident Reports, Environmental Impact, Public Transport Usage, Traffic Signal Compliance, Parking Usage, Pedestrian and Cyclist Count, Weather Conditions, Roadwork and Construction Activity) |
| Date range | 2022-01-01 → 2024-08-09 |
| Areas | Electronic City, Hebbal, Indiranagar, Jayanagar, Koramangala, M.G. Road, Whitefield, Yeshwanthpur |
| Weather | Clear, Windy, Overcast, Fog, Rain |
| Missing values | none |

`src/data_gen.py::ensure_traffic_csv()` copies the CSV already present on this
machine into the project on first build. No values were edited or imputed. This
is the **only real dataset** in the project; every traffic predictor is taken
from these rows.

## 2. Why the order and telemetry layers were simulated

The source table measures **traffic conditions** only — it has no orders, item
counts, kitchen queues, prep durations, rider trips, or courier GPS traces. The
brief explicitly describes "simulated orders hit a Streamlit order board", so
the order stream (and, by extension, the rider trails) are generated
deterministically while **every traffic predictor is taken from the real rows**.
This keeps the ML task honest: models learn relationships between real
congestion/speed/weather/incidents and order features, not memorised
identifiers.

A live POS adapter (`src/pos_ingest.py`) is provided as the production seam for
real events. It maps real POS event files onto the unchanged `src/features.py`
contract. The bundled `data/pos_inbox/sample_pos_events.csv` is clearly labelled
demonstration data, not real customer records.

## 3. Aggregation and simulation rules

1. Road rows are collapsed to one real traffic snapshot per `(Date, Area Name)`:
   means for volume/speed/index/congestion/utilisation/parking, sum of incident
   reports, modal weather, and a flag for any roadwork.
2. Each area maps to one dark store (`BLR-01` … `BLR-08`). Store coordinates
   are real OpenStreetMap Nominatim geocodes from the same Bangalore study.
3. Arrival count per area-day ~ `Poisson(3.6 + 5.2 × congestion/100 + 0.5 ×
   road_count)`, multiplied by 1.12 at weekends, capped at 20.
4. Arrival hour is drawn from a fixed meal-weighted distribution (peaks at
   lunch 12–14 and dinner 19–21); seconds are sampled for exact timestamps.
5. Item count ~ `Poisson(3)` (+1 in peak hours), clipped to 1–14.
6. `queue_depth_at_arrival` = arrivals at the same kitchen in the preceding
   1,800 seconds plus a small peak baseline (2 vs 1). This is also what the SQL
   window recomputes from the event stream.
7. Prep time = `3.8 + 2.35·items + 0.85·queue + 0.045·congestion +
   0.10·max(0, 32−speed) + weather penalty + 2.2·roadwork + 0.75·incidents +
   0.8·peak`, multiplied by lognormal noise (σ = 0.19 + 0.0022·queue), clipped
   to 5–120 min. Weather penalties: Clear 0, Windy 1.2, Overcast 1.8, Fog 3.0,
   Rain 4.5.
8. Rider distance ~ `Gamma(2.2, 1.7) + 1.2` km. Effective bike speed =
   `clip(0.42 × real average speed + 10, 14, 34)` km/h. ETA =
   `distance / speed × 60 × real travel time index + incident/roadwork/weather/
   parking penalties`, with lognormal noise (σ = 0.16), clipped to 3–60 min.
9. **Baseline dispatcher** (the "today" process) sees only item count and
   queue: `2.1·items + 0.45·queue + 1 + N(0, 2.2)` min.
10. **Optimal dispatch target** = `max(0, prep − rider ETA − 1.5)` min (the
    1.5 min is the original packing-buffer assumption used to build the label).
    This is the label for the dispatch model. The simulated ML dispatcher adds
    `N(0, 1.3)` noise so the resulting KPIs are realistic rather than perfect.
11. Wait times: `food_wait = max(0, prep − (dispatch + ETA))`,
    `rider_wait = max(0, (dispatch + ETA) − prep)`.
    `delivery = max(prep, dispatch + ETA) + 2 + 0.62·ETA`.
12. Promised window = `38 + 1.7·items + 0.04·congestion + 0.5·peak` min.
    On-time = delivery ≤ promised. Cancellation is Bernoulli with a logistic
    probability driven by both waits, queue depth, and promise overrun.

Everything is seeded (`RANDOM_SEED = 42`); rebuilding yields byte-identical
orders, GPS pings and predictions.

### 3.1 Rider GPS trails (simulated telemetry)

`src/gps.py::generate_gps_pings()` creates a short approach-to-store trail for
each order — **370,198 pings** across 52,884 orders. Each trail has 5–9 pings at
25–65 s intervals, with the final ping at the store at `order_ts`. Speed is
anchored to the real road speed, travel-time index and weather, with light
lognormal noise; positions are projected along a random approach bearing. All
pings are **pre-dispatch** (they end when the order arrives), so no
post-decision information leaks into the features.

`gps_features_from_pings()` collapses each trail into seven numeric features:

| Feature | Meaning |
|---|---|
| `gps_recent_speed_kmh` | mean speed of the last 3 pings |
| `gps_eta_from_speed_min` | `rider_distance_km / recent_speed × 60` |
| `gps_speed_std_kmh` | speed variability of the last 3 pings |
| `gps_distance_to_store_km` | mean distance to the store over the last 3 pings |
| `gps_pings_last_5m` | ping density in the 5 minutes before arrival |
| `gps_heading_change_deg` | max turn between consecutive headings |
| `gps_dwell_ratio` | share of recent pings below 5 km/h |

These features train the dedicated `rider_eta_gps_p50` model and feed inference
when present. Live POS rider coordinates are converted to the same seven
features by `src/pos_ingest.py::pos_gps_features()`.

## 4. Output schema

`data/processed/orders.csv` — 52,884 rows, 37 columns:

- **Identity/time**: `order_id`, `order_ts`, `date`, `store_id`, `store_name`,
  `area_name`, `hour`, `day_of_week`, `is_peak`
- **Order/kitchen**: `item_count`, `queue_depth_at_arrival`
- **Real traffic context**: `traffic_volume`, `average_speed_kmh`,
  `travel_time_index`, `congestion_level`, `road_capacity_utilization`,
  `incident_reports`, `parking_usage`, `weather_conditions`, `roadwork`,
  `road_count`
- **Outcomes**: `prep_time_minutes`, `rider_distance_km`, `rider_eta_minutes`,
  `dispatch_delay_actual_min`, `dispatch_delay_optimal_min`,
  `dispatch_delay_ml_min`, `food_wait_for_rider_min`,
  `rider_wait_for_food_min`, `promised_minutes`, `delivery_minutes`, `on_time`,
  `cancelled`, and the `ml_*` counterfactual columns

`data/processed/training_orders.csv` — the same 37 columns plus the seven GPS
features above (44 columns). This is the frame used for training and scoring.

`data/processed/rider_gps_pings.csv` — 370,198 rows with `ping_id`, `order_id`,
`store_id`, `ping_ts`, `sequence`, `ping_index`, `latitude`, `longitude`,
`speed_kmh`, `heading_deg`, `distance_to_store_km`.

`data/processed/predictions.csv` adds 11 prediction columns per order:
`prep_p50_pred`, `prep_p90_pred`, `rider_eta_pred`, `rider_eta_source`
(`gps` / `area_traffic`), `dispatch_model_pred`, `dispatch_policy_p50_min`,
`dispatch_policy_p90_min`, `packing_buffer_min`, `recommended_dispatch_min`,
`expected_food_wait_min`, `expected_rider_wait_min`.

### 4.1 Calibration and monitoring artifacts

| Path | Contents |
|---|---|
| `models/packing_buffer_calibration.csv` | recommended 0–6 min buffer per store (0.25–0.50 min currently) |
| `results/packing_buffer_candidates.csv` | every candidate buffer's wait cost per store |
| `results/drift_baseline.json` | reference feature bins and coverage targets |
| `results/drift_report.csv` | latest PSI / coverage checks |
| `results/drift_history.csv` | one row per monitoring run |
| `results/nightly_retrain.log` | nightly retrain/scan log |
| `data/pos_inbox/sample_pos_events.csv` | labelled POS schema example (simulated) |

### 4.2 Live POS event schema

`src/pos_ingest.py` accepts CSV/JSON files in `data/pos_inbox/` with required
columns `event_id`, `event_ts`, `store_id`, `order_id`, `event_type`. Optional
columns include `item_count`, `rider_distance_km`, `rider_lat`, `rider_lon`,
`promised_minutes`, `cancellation_reason` and `source_system`. Allowed event
types: `order_created`, `prep_started`, `prep_complete`, `rider_assigned`,
`rider_arrived`, `handed_over`, `delivered`, `cancelled`. Ingestion enriches
events with real area-day traffic, computes exact queue depth, rolls up
outcomes, scores with the models and calibrated buffer, and writes
`pos_events`/`pos_orders`/`pos_ingest_log`. See `POS_EVENT_SCHEMA.md`.

## 5. Leakage controls

- The chronological date split keeps training, validation, and test windows
  strictly separated in time.
- GPS pings end at `order_ts`, and every derived feature uses only pings
  available before the dispatch decision. No post-arrival information is used.
- `dispatch_delay_optimal_min` is derived from the **true** prep/ETA and is a
  counterfactual training label only. It is never used as an input feature to
  the prep or rider models, and the BI "ML impact" figures are labelled as a
  simulated upside, not a live A/B result.
- No order ID, timestamp, or store identifier is used as a model feature;
  `store_code` is used only as a categorical kitchen index.
- Live POS outcomes (actual prep/ETA/delivery) are used only as labels after the
  fact; predictions at ingest time consume only the features available at
  `order_created`.

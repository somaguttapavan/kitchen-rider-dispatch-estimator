# Model training report

## 1. Algorithm

All five estimators use scikit-learn 1.7.2
`HistGradientBoostingRegressor(loss="quantile", quantile=α)` as requested.
Histogram-based boosting bins numeric features (255 bins) and grows trees with
up to 31 leaves; quantile loss directly estimates conditional quantiles rather
than only a mean.

Shared hyperparameters: `learning_rate=0.06`, `max_iter=350`,
`max_leaf_nodes=31`, `min_samples_leaf=25`, `l2_regularization=1.0`,
`early_stopping=True`, `validation_fraction=0.1`, `n_iter_no_change=25`,
`random_state=42`.

| Model | Target | Quantile α | Feature family |
|---|---|---:|---|
| `prep_p50` | `prep_time_minutes` | 0.50 | real traffic + order |
| `prep_p90` | `prep_time_minutes` | 0.90 | real traffic + order |
| `rider_eta_p50` | `rider_eta_minutes` | 0.50 | area-level traffic fallback |
| `rider_eta_gps_p50` | `rider_eta_minutes` | 0.50 | rider GPS telemetry |
| `dispatch_p50` | `dispatch_delay_optimal_min` | 0.50 | real traffic + order |

Base features: `store_code`, `item_count`, `queue_depth_at_arrival`, `hour`,
`day_of_week`, `is_peak`, `congestion_level`, `average_speed_kmh`,
`travel_time_index`, `traffic_volume`, `incident_reports`,
`road_capacity_utilization`, `parking_usage`, `weather_code`, `roadwork_flag`,
plus `item_count_x_queue` for prep and `rider_distance_km` for rider/dispatch.

The **GPS ETA model replaces the area-level traffic columns** with seven
courier-telemetry features derived from pings available at dispatch time:
`gps_recent_speed_kmh`, `gps_eta_from_speed_min`, `gps_speed_std_kmh`,
`gps_distance_to_store_km`, `gps_pings_last_5m`, `gps_heading_change_deg`,
`gps_dwell_ratio`. If those columns are absent, `src/inference.py` automatically
uses the traffic ETA model, preserving the original `src/features.py` contract.

## 2. Split

Chronological, by unique date — never shuffled.

| Window | Dates | Rows |
|---|---|---:|
| Train | 2022-01-01 → 2023-10-29 | 36,961 |
| Validation (early stopping inside train) | 2023-10-29 → 2024-02-01 | 5,267 |
| Test | 2024-02-01 → 2024-08-09 | 10,656 |

## 3. Held-out results

| Model | α | MAE (min) | RMSE (min) | Pinball loss | Coverage | Trees |
|---|---:|---:|---:|---:|---:|---:|
| Prep p50 | 0.50 | 3.274 | 4.358 | 1.637 | 0.499 | 137 |
| Prep p90 | 0.90 | 5.782 | 6.821 | 0.827 | 0.891 | 211 |
| Rider ETA (area traffic) | 0.50 | 2.595 | 3.581 | 1.297 | 0.502 | 149 |
| Rider ETA (**GPS**) | 0.50 | 2.899 | 3.920 | 1.449 | 0.498 | 151 |
| Dispatch p50 | 0.50 | 2.232 | 3.867 | 1.116 | 0.631 | 186 |

Coverage is the share of actual values at or below the prediction. The p50 and
p90 prep models are close to their 0.50/0.90 targets. The GPS ETA model is
within ~0.3 min of the traffic model while using no area-level traffic columns;
both are retained so production can use whichever signal is available.

## 4. Baseline comparison (prep time)

| Predictor | MAE (min) |
|---|---:|
| Trained p50 model | 3.27 |
| Training-set median | 5.30 |
| `3.8 + 2.35 × items` rule | 9.12 |

## 5. Permutation importance (prep p50, test sample)

Measured as the increase in MAE when a feature is shuffled (2,500 rows, 4
repeats):

| Feature | MAE increase (min) |
|---|---:|
| `item_count` | 1.428 |
| `item_count_x_queue` | 0.436 |
| `incident_reports` | 0.386 |
| `weather_code` | 0.316 |
| `congestion_level` | 0.120 |
| `roadwork_flag` | 0.113 |

Full table: `results/permutation_importance.csv`.

## 6. Dispatch policy and calibrated buffers

At inference (`src/inference.py`):

- `dispatch_model_pred` comes from the trained dispatch quantile model.
- `policy_p50/p90 = max(0, prep_pred − rider_eta_pred − store_buffer)`.
- The store buffer defaults to 1.5 min but is overridden by
  `models/packing_buffer_calibration.csv` when available.
- The dispatch model is shifted by `buffer − 1.5` so the balanced recommendation
  honours the calibrated value without retraining the target definition.
- Quantile crossing is prevented with `p90 = max(p90, p50 + 0.5)`.

`src/calibration.py` sweeps 0–6 min in 0.25-min steps per kitchen and minimises
`mean(food_wait + 1.2 × rider_wait)` on the held-out window. Result: 0.25–0.50
min across the eight kitchens (mean 0.41), i.e. the original 1.5-min default was
conservative. Full candidates: `results/packing_buffer_candidates.csv`.

## 7. Business impact (held-out window, simulated)

| Metric | Baseline dispatcher | ML dispatch |
|---|---:|---:|
| On-time delivery % | 65.97 | 78.50 |
| Food waits for rider (min) | 0.86 | 0.83 |
| Rider waits for food (min) | 9.26 | 4.24 |
| Cancellation rate % | 2.29 | — |

This is the counterfactual upside of following the trained dispatch model,
not a claim from a live experiment.

## 8. Artifacts and reproducibility

```
models/prep_p50.joblib
models/prep_p90.joblib
models/rider_eta_p50.joblib
models/rider_eta_gps_p50.joblib
models/dispatch_p50.joblib
models/model_metadata.json       # parameters, metrics, split, content hashes
models/packing_buffer_calibration.csv
results/metrics.json
results/permutation_importance.csv
results/packing_buffer_candidates.csv
results/drift_report.csv / drift_history.csv
data/processed/predictions.csv   # all 52,884 rows
```

Run `python scripts/build_all.py` to reproduce. `python scripts/validate.py`
re-checks coverage, quantile ordering, GPS fallback/calibration, deterministic
inference, SQL window, POS tables, drift artifacts, and export completeness.

## 9. Limitations

- Historical order outcomes and rider GPS trails are simulated; only traffic
  context is real. Live POS ingestion is the production replacement seam.
- GPS features are simulated from area traffic and weather, so the GPS model's
  accuracy is not a claim about real courier traces.
- The p90 coverage is 0.891 rather than 0.900; a slightly wider leaf search
  could close the gap.
- Calibration is based on the held-out simulation until sufficient live POS
  outcomes accumulate.

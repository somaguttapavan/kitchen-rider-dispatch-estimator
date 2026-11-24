"""Per-kitchen validation of the food-to-rider hand-off buffer.

A fixed 1.5-minute buffer is a reasonable starting point, but kitchens with
slower packing benches or tighter courier lanes need their own value. This
module sweeps 0-6 minutes in 0.25-minute steps on the held-out window and picks
the buffer that minimises a weighted wait cost for the default balanced (p50)
dispatch policy. Results are consumed by ``src.inference.predict_frame``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import (
    CALIBRATION_CANDIDATES_CSV,
    CALIBRATION_CSV,
    PACKING_BUFFER_CANDIDATES,
    PACKING_BUFFER_MIN,
)
from .features import build_features
from .inference import predict_frame, refresh_calibration_cache

# Rider idle time is weighted slightly higher than food waiting for a rider:
# it is the more expensive failure for store throughput.
RIDER_WAIT_WEIGHT = 1.2


def calibrate_packing_buffers(
    orders: pd.DataFrame, models: dict, metadata: dict | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Write and return ``(per_store_calibration, all_candidate_scores)``."""
    features = build_features(orders)
    if metadata is not None and metadata.get("split", {}).get("test_dates"):
        test_start = str(metadata["split"]["test_dates"][0])
        test = features[features["date"].astype(str) >= test_start].copy()
    else:
        dates = pd.Index(sorted(features["date"].astype(str).unique()))
        cutoff = dates[int(len(dates) * 0.8)]
        test = features[features["date"].astype(str) >= cutoff].copy()
    if test.empty:
        raise ValueError("Calibration needs a non-empty held-out window.")

    prediction = predict_frame(test, models, use_calibration=False)
    actual = test["prep_time_minutes"].to_numpy(dtype=float)
    p50 = prediction["prep_p50_pred"].to_numpy(dtype=float)
    # dispatch = predicted_prep - eta - buffer, so rider_arrival = predicted_prep - buffer.
    base_arrival = p50  # rider arrival time (minutes from order) at zero buffer

    work = pd.DataFrame(
        {
            "store_id": test["store_id"].astype(str).to_numpy(),
            "date": test["date"].astype(str).to_numpy(),
            "actual": actual,
            "base_arrival": base_arrival,
        }
    )

    candidate_rows: list[dict] = []
    calibration_rows: list[dict] = []
    for store_id, group in work.groupby("store_id", sort=True):
        for buffer in PACKING_BUFFER_CANDIDATES:
            arrival = group["base_arrival"].to_numpy() - buffer
            food_wait = np.maximum(0.0, group["actual"].to_numpy() - arrival)
            rider_wait = np.maximum(0.0, arrival - group["actual"].to_numpy())
            score = float(np.mean(food_wait + RIDER_WAIT_WEIGHT * rider_wait))
            candidate_rows.append(
                {
                    "store_id": store_id,
                    "candidate_buffer_min": buffer,
                    "avg_food_wait_min": round(float(food_wait.mean()), 3),
                    "avg_rider_wait_min": round(float(rider_wait.mean()), 3),
                    "weighted_wait_cost": round(score, 3),
                    "aligned_within_3min_pct": round(
                        100.0 * float(np.mean(np.abs(arrival - group["actual"].to_numpy()) <= 3.0)),
                        2,
                    ),
                    "n_orders": int(len(group)),
                }
            )

        store_candidates = pd.DataFrame(
            [row for row in candidate_rows if row["store_id"] == store_id]
        )
        # Prefer the lowest cost; break tiny ties in favour of the project default.
        store_candidates = store_candidates.sort_values(
            ["weighted_wait_cost", "candidate_buffer_min"],
            key=lambda series: (
                series
                if series.name == "weighted_wait_cost"
                else (series - PACKING_BUFFER_MIN).abs()
            ),
        )
        best = store_candidates.iloc[0]
        default = store_candidates.loc[
            store_candidates["candidate_buffer_min"] == PACKING_BUFFER_MIN
        ].iloc[0]
        calibration_rows.append(
            {
                "store_id": store_id,
                "n_test_orders": int(best["n_orders"]),
                "default_buffer_min": PACKING_BUFFER_MIN,
                "recommended_buffer_min": float(best["candidate_buffer_min"]),
                "default_weighted_wait_cost": float(default["weighted_wait_cost"]),
                "calibrated_weighted_wait_cost": float(best["weighted_wait_cost"]),
                "improvement_pct": round(
                    100.0
                    * (float(default["weighted_wait_cost"]) - float(best["weighted_wait_cost"]))
                    / max(float(default["weighted_wait_cost"]), 1e-9),
                    2,
                ),
                "avg_food_wait_min": float(best["avg_food_wait_min"]),
                "avg_rider_wait_min": float(best["avg_rider_wait_min"]),
                "aligned_within_3min_pct": float(best["aligned_within_3min_pct"]),
            }
        )

    candidates = pd.DataFrame(candidate_rows)
    calibration = pd.DataFrame(calibration_rows)

    CALIBRATION_CSV.parent.mkdir(parents=True, exist_ok=True)
    calibration.to_csv(CALIBRATION_CSV, index=False)
    candidates.to_csv(CALIBRATION_CANDIDATES_CSV, index=False)
    refresh_calibration_cache()

    print(
        f"  packing buffers: {len(calibration)} stores, "
        f"mean {calibration['recommended_buffer_min'].mean():.2f} min "
        f"(default {PACKING_BUFFER_MIN})"
    )
    return calibration, candidates

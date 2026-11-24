"""Train and evaluate the four HistGradientBoosting quantile models."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import sklearn
import joblib
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance

from .config import (
    DISPATCH_FEATURES,
    GPS_FEATURES,
    IMPORTANCE_CSV,
    METADATA_JSON,
    MODEL_FILES,
    MODEL_PARAMS,
    MODELS_DIR,
    ORDERS_CSV,
    PREDICTIONS_CSV,
    PREP_FEATURES,
    RANDOM_SEED,
    RESULTS_DIR,
    RIDER_FEATURES,
    RIDER_GPS_FEATURES,
)
from .features import build_features
from .inference import predict_frame


def pinball_loss(y_true: np.ndarray, y_pred: np.ndarray, alpha: float) -> float:
    """Quantile (check) loss used to score the p50/p90 models."""
    residual = np.asarray(y_true) - np.asarray(y_pred)
    return float(np.mean(np.maximum(alpha * residual, (alpha - 1.0) * residual)))


def _metrics(y_true: np.ndarray, y_pred: np.ndarray, alpha: float) -> dict:
    residual = np.asarray(y_true) - np.asarray(y_pred)
    return {
        "alpha": alpha,
        "mae": round(float(np.mean(np.abs(residual))), 4),
        "rmse": round(float(np.sqrt(np.mean(residual**2))), 4),
        "pinball_loss": round(pinball_loss(y_true, y_pred, alpha), 4),
        "coverage": round(float(np.mean(np.asarray(y_true) <= np.asarray(y_pred))), 4),
    }


def _fit(
    X: pd.DataFrame, y: pd.Series, alpha: float
) -> HistGradientBoostingRegressor:
    model = HistGradientBoostingRegressor(loss="quantile", quantile=alpha, **MODEL_PARAMS)
    model.fit(X, y)
    return model


def train_all(orders: pd.DataFrame) -> dict:
    """Fit every model on a chronological 70/10/20 date split and write artifacts."""
    for directory in (MODELS_DIR, RESULTS_DIR, PREDICTIONS_CSV.parent):
        directory.mkdir(parents=True, exist_ok=True)

    features = build_features(orders)
    dates = np.sort(features["order_ts"].str[:10].unique())
    train_end = dates[int(len(dates) * 0.70)]
    val_end = dates[int(len(dates) * 0.80)]

    train_mask = features["order_ts"].str[:10] < train_end
    val_mask = (features["order_ts"].str[:10] >= train_end) & (
        features["order_ts"].str[:10] < val_end
    )
    test_mask = features["order_ts"].str[:10] >= val_end
    train = features[train_mask]
    val = features[val_mask]
    test = features[test_mask]

    specs = {
        "prep_p50": (PREP_FEATURES, "prep_time_minutes", 0.5),
        "prep_p90": (PREP_FEATURES, "prep_time_minutes", 0.9),
        "rider_eta_p50": (RIDER_FEATURES, "rider_eta_minutes", 0.5),
        "dispatch_p50": (DISPATCH_FEATURES, "dispatch_delay_optimal_min", 0.5),
    }
    gps_ready = all(column in features.columns for column in GPS_FEATURES)
    if gps_ready:
        specs["rider_eta_gps_p50"] = (
            RIDER_GPS_FEATURES,
            "rider_eta_minutes",
            0.5,
        )

    models: dict[str, HistGradientBoostingRegressor] = {}
    model_metrics: dict[str, dict] = {}
    test_predictions: dict[str, np.ndarray] = {}
    for name, (cols, target, alpha) in specs.items():
        model = _fit(train[cols], train[target], alpha)
        models[name] = model
        pred = model.predict(test[cols])
        test_predictions[name] = pred
        model_metrics[name] = _metrics(test[target].to_numpy(), pred, alpha)
        model_metrics[name]["n_iter_"] = int(model.n_iter_)
        model_metrics[name]["target"] = target
        model_metrics[name]["features"] = cols
        joblib.dump(model, MODELS_DIR / MODEL_FILES[name])
        print(f"  {name:16s} MAE={model_metrics[name]['mae']:.3f} "
              f"pinball={model_metrics[name]['pinball_loss']:.3f} "
              f"coverage={model_metrics[name]['coverage']:.3f}")

    # Enforce monotone quantiles at prediction time (no crossing).
    p50 = test_predictions["prep_p50"]
    p90 = np.maximum(test_predictions["prep_p90"], p50 + 0.5)

    # naive baselines for context
    median_baseline = np.full(len(test), float(train["prep_time_minutes"].median()))
    rule_baseline = 3.8 + 2.35 * test["item_count"].to_numpy(dtype=float)
    baselines = {
        "train_median_prep_mae": _metrics(
            test["prep_time_minutes"].to_numpy(), median_baseline, 0.5
        )["mae"],
        "item_count_rule_prep_mae": _metrics(
            test["prep_time_minutes"].to_numpy(), rule_baseline, 0.5
        )["mae"],
    }

    # Which features actually drive prep time?
    sample = test.sample(n=min(2500, len(test)), random_state=RANDOM_SEED)
    permutation = permutation_importance(
        models["prep_p50"],
        sample[PREP_FEATURES],
        sample["prep_time_minutes"],
        scoring="neg_mean_absolute_error",
        n_repeats=4,
        random_state=RANDOM_SEED,
        n_jobs=1,
    )
    importance = (
        pd.DataFrame(
            {
                "feature": PREP_FEATURES,
                "mae_increase": permutation.importances_mean,
                "std": permutation.importances_std,
            }
        )
        .sort_values("mae_increase", ascending=False)
        .reset_index(drop=True)
    )
    importance.to_csv(IMPORTANCE_CSV, index=False)

    # Full-sample predictions power the BI export and app charts. build_all.py
    # rewrites this file after per-store packing buffers are calibrated.
    write_predictions(orders, models)

    business = {
        "baseline_on_time_pct": round(100 * test["on_time"].mean(), 2),
        "ml_on_time_pct": round(100 * test["ml_on_time"].mean(), 2),
        "baseline_food_wait_min": round(test["food_wait_for_rider_min"].mean(), 2),
        "ml_food_wait_min": round(test["ml_food_wait_min"].mean(), 2),
        "baseline_rider_wait_min": round(test["rider_wait_for_food_min"].mean(), 2),
        "ml_rider_wait_min": round(test["ml_rider_wait_min"].mean(), 2),
        "baseline_cancellation_pct": round(100 * test["cancelled"].mean(), 2),
    }

    frame_hash = hashlib.sha256(
        pd.util.hash_pandas_object(orders, index=False).values.tobytes()
    ).hexdigest()
    csv_hash = (
        hashlib.sha256(ORDERS_CSV.read_bytes()).hexdigest()
        if ORDERS_CSV.exists()
        else None
    )

    metadata = {
        "algorithm": "HistGradientBoostingRegressor (loss='quantile')",
        "models": model_metrics,
        "baselines": baselines,
        "business_impact_test_window": business,
        "split": {
            "strategy": "chronological by date, no shuffling",
            "train_dates": [str(dates[0]), str(train_end)],
            "validation_dates": [str(train_end), str(val_end)],
            "test_dates": [str(val_end), str(dates[-1])],
            "rows_train": int(train_mask.sum()),
            "rows_validation": int(val_mask.sum()),
            "rows_test": int(test_mask.sum()),
        },
        "dataset": {
            "source": "Kaggle preethamgouda/banglore-city-traffic-dataset",
            "local_copy": str(ORDERS_CSV),
            "rows": int(len(orders)),
            "sha256": frame_hash,
            "orders_csv_sha256": csv_hash,
            "date_min": str(orders["date"].min()),
            "date_max": str(orders["date"].max()),
            "stores": int(orders["store_id"].nunique()),
            "gps_features": GPS_FEATURES if gps_ready else [],
            "gps_model_trained": gps_ready,
        },
        "versions": {
            "python": __import__("sys").version.split()[0],
            "scikit_learn": sklearn.__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
        },
        "seed": RANDOM_SEED,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    METADATA_JSON.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    (RESULTS_DIR / "metrics.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(f"  wrote {len(models)} models, predictions and metadata")
    return metadata


def write_predictions(orders: pd.DataFrame, models: dict) -> pd.DataFrame:
    """Regenerate predictions.csv with the latest models and buffer calibration."""
    features = build_features(orders)
    batch = predict_frame(features, models)
    batch.insert(0, "order_id", features["order_id"].to_numpy())
    batch.to_csv(PREDICTIONS_CSV, index=False)
    return batch

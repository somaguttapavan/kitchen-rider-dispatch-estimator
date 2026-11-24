"""Load trained models and turn order features into prep/dispatch decisions."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd
import joblib

from .config import (
    CALIBRATION_CSV,
    DISPATCH_FEATURES,
    GPS_FEATURES,
    MODEL_FILES,
    MODELS_DIR,
    PACKING_BUFFER_MIN,
    PREP_FEATURES,
    RIDER_FEATURES,
    RIDER_GPS_FEATURES,
)
from .features import build_features


@lru_cache(maxsize=1)
def load_packing_buffer_calibration() -> dict[str, float]:
    """Return store -> validated hand-off buffer minutes."""
    if not CALIBRATION_CSV.exists():
        return {}
    frame = pd.read_csv(CALIBRATION_CSV)
    return {
        str(row.store_id): float(row.recommended_buffer_min)
        for row in frame.itertuples(index=False)
    }


def refresh_calibration_cache() -> None:
    """Call after rewriting the calibration CSV in the same process."""
    load_packing_buffer_calibration.cache_clear()


def _matrix_for_model(
    features: pd.DataFrame, model, fallback_columns: list[str]
) -> pd.DataFrame:
    """Align inference columns with the exact feature contract used at fit time.

    This also lets a newer feature builder serve an older persisted model: extra
    columns are dropped, while expected-but-missing columns receive zero.
    """
    fitted_columns = getattr(model, "feature_names_in_", None)
    columns = list(fitted_columns) if fitted_columns is not None else fallback_columns
    return features.reindex(columns=columns, fill_value=0.0)


def load_models(models_dir=MODELS_DIR) -> dict:
    """Load available joblib models; the GPS ETA model is optional at runtime."""
    models: dict = {}
    for name, filename in MODEL_FILES.items():
        path = models_dir / filename
        if not path.exists():
            if name == "rider_eta_gps_p50":
                continue
            raise FileNotFoundError(f"Required model is missing: {path}")
        models[name] = joblib.load(path)
    return models


def _eta_prediction(features: pd.DataFrame, models: dict) -> tuple[np.ndarray, str]:
    """Prefer rider GPS telemetry; fall back to area-level traffic ETA."""
    gps_available = (
        "rider_eta_gps_p50" in models
        and all(column in features.columns for column in GPS_FEATURES)
    )
    if gps_available:
        model = models["rider_eta_gps_p50"]
        matrix = _matrix_for_model(features, model, RIDER_GPS_FEATURES)
        eta = model.predict(matrix)
        return np.maximum(eta, 1.0), "gps"

    model = models["rider_eta_p50"]
    matrix = _matrix_for_model(features, model, RIDER_FEATURES)
    eta = model.predict(matrix)
    return np.maximum(eta, 1.0), "area_traffic"


def predict_frame(
    frame: pd.DataFrame,
    models: dict,
    risk: str = "p50",
    use_calibration: bool = True,
) -> pd.DataFrame:
    """Return prediction columns for every row of an order-level frame.

    ``use_calibration=False`` is used by the calibration step itself so it can
    evaluate candidate buffers without depending on an existing calibration.
    """
    features = build_features(frame)
    p50 = models["prep_p50"].predict(features[PREP_FEATURES])
    p90 = np.maximum(models["prep_p90"].predict(features[PREP_FEATURES]), p50 + 0.5)
    eta, eta_source = _eta_prediction(features, models)
    dispatch_model = np.maximum(
        models["dispatch_p50"].predict(features[DISPATCH_FEATURES]), 0.0
    )

    if use_calibration:
        buffer_map = load_packing_buffer_calibration()
        buffers = features["store_id"].astype(str).map(buffer_map)
        buffers = buffers.fillna(PACKING_BUFFER_MIN).astype(float).to_numpy()
    else:
        buffers = np.full(len(features), PACKING_BUFFER_MIN, dtype=float)

    # The dispatch model was trained with the global default buffer. Shifting
    # by the store-specific delta makes its recommendation respect calibration
    # without retraining the target definition.
    buffer_delta = buffers - PACKING_BUFFER_MIN
    dispatch_adjusted = np.maximum(dispatch_model - buffer_delta, 0.0)
    policy_p50 = np.maximum(0.0, p50 - eta - buffers)
    policy_p90 = np.maximum(0.0, p90 - eta - buffers)
    recommended = policy_p90 if risk == "p90" else dispatch_adjusted
    chosen_prep = p90 if risk == "p90" else p50
    rider_arrival = recommended + eta

    return pd.DataFrame(
        {
            "prep_p50_pred": np.round(p50, 2),
            "prep_p90_pred": np.round(p90, 2),
            "rider_eta_pred": np.round(eta, 2),
            "rider_eta_source": eta_source,
            "dispatch_model_pred": np.round(dispatch_model, 2),
            "dispatch_policy_p50_min": np.round(policy_p50, 2),
            "dispatch_policy_p90_min": np.round(policy_p90, 2),
            "packing_buffer_min": np.round(buffers, 2),
            "recommended_dispatch_min": np.round(recommended, 2),
            "expected_food_wait_min": np.round(
                np.maximum(0.0, chosen_prep - rider_arrival), 2
            ),
            "expected_rider_wait_min": np.round(
                np.maximum(0.0, rider_arrival - chosen_prep), 2
            ),
        }
    )


def predict_one(row: dict | pd.Series, models: dict, risk: str = "p50") -> dict:
    """Predict a single order; useful for the live order board."""
    frame = pd.DataFrame([dict(row)])
    return predict_frame(frame, models, risk).iloc[0].to_dict()

"""Feature and quantile-coverage drift monitoring for scheduled retraining."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import database
from .config import (
    BASE_FEATURES,
    DRIFT_BASELINE_JSON,
    DRIFT_HISTORY_CSV,
    DRIFT_REPORT_CSV,
    GPS_FEATURES,
    ORDERS_CSV,
    PREDICTIONS_CSV,
    RESULTS_DIR,
    TRAINING_ORDERS_CSV,
)
from .features import build_features

FEATURE_DRIFT_THRESHOLD = 0.20
MIN_LIVE_POS_ROWS = 100
COVERAGE_TOLERANCE = {
    "prep_p50_coverage": 0.05,
    "prep_p90_coverage": 0.05,
    "rider_eta_coverage": 0.08,
}
COVERAGE_TARGET = {
    "prep_p50_coverage": 0.50,
    "prep_p90_coverage": 0.90,
    "rider_eta_coverage": 0.50,
}
_PROBABILITIES = np.linspace(0.0, 1.0, 11)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _feature_columns(frame: pd.DataFrame) -> list[str]:
    candidates = BASE_FEATURES + GPS_FEATURES + [
        "queue_depth_at_arrival",
        "prep_time_minutes",
        "rider_eta_minutes",
    ]
    return [column for column in candidates if column in frame.columns]


def build_drift_baseline(
    orders: pd.DataFrame | None = None, model_metadata: dict | None = None
) -> dict:
    """Save reference feature distributions and coverage targets."""
    if orders is None:
        source = TRAINING_ORDERS_CSV if TRAINING_ORDERS_CSV.exists() else ORDERS_CSV
        orders = pd.read_csv(source)
    features = build_features(orders)
    if model_metadata is not None and model_metadata.get("split", {}).get("train_dates"):
        end = str(model_metadata["split"]["train_dates"][1])
        features = features[features["date"].astype(str) < end].copy()

    columns = _feature_columns(features)
    distributions: dict[str, dict] = {}
    for column in columns:
        values = pd.to_numeric(features[column], errors="coerce").dropna().to_numpy(dtype=float)
        if len(values) == 0:
            continue
        quantiles = np.quantile(values, _PROBABILITIES)
        if quantiles[0] == quantiles[-1]:
            quantiles = quantiles + np.linspace(-0.5, 0.5, len(quantiles))
        quantiles[0] -= 1e-6
        quantiles[-1] += 1e-6
        counts, _ = np.histogram(values, bins=quantiles)
        distributions[column] = {
            "edges": [float(value) for value in quantiles],
            "counts": [int(value) for value in counts],
            "mean": float(values.mean()),
            "std": float(values.std()),
        }

    baseline = {
        "built_at_utc": _utc_now(),
        "rows": int(len(features)),
        "features": distributions,
        "coverage_target": COVERAGE_TARGET,
        "coverage_tolerance": COVERAGE_TOLERANCE,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    DRIFT_BASELINE_JSON.write_text(json.dumps(baseline, indent=2), encoding="utf-8")
    return baseline


def _psi(reference_counts: np.ndarray, current_values: np.ndarray, edges: np.ndarray) -> float:
    ref_counts = np.asarray(reference_counts, dtype=float)
    cur_counts, _ = np.histogram(current_values, bins=edges)
    cur_counts = cur_counts.astype(float)
    ref_pct = (ref_counts + 0.5) / (ref_counts.sum() + 0.5 * len(ref_counts))
    cur_pct = (cur_counts + 0.5) / (cur_counts.sum() + 0.5 * len(cur_counts))
    return float(np.sum((cur_pct - ref_pct) * np.log(cur_pct / ref_pct)))


def _coverage(frame: pd.DataFrame) -> dict[str, float | None]:
    result: dict[str, float | None] = {
        "prep_p50_coverage": None,
        "prep_p90_coverage": None,
        "rider_eta_coverage": None,
    }
    if "prep_time_minutes" in frame.columns and frame["prep_time_minutes"].notna().any():
        actual = pd.to_numeric(frame["prep_time_minutes"], errors="coerce")
        if frame["prep_p50_pred"].notna().any():
            mask = actual.notna() & frame["prep_p50_pred"].notna()
            result["prep_p50_coverage"] = float(
                (actual[mask] <= frame.loc[mask, "prep_p50_pred"]).mean()
            )
        if frame["prep_p90_pred"].notna().any():
            mask = actual.notna() & frame["prep_p90_pred"].notna()
            result["prep_p90_coverage"] = float(
                (actual[mask] <= frame.loc[mask, "prep_p90_pred"]).mean()
            )
    if "rider_eta_minutes" in frame.columns and frame["rider_eta_minutes"].notna().any():
        actual_eta = pd.to_numeric(frame["rider_eta_minutes"], errors="coerce")
        if "rider_eta_pred" in frame.columns and frame["rider_eta_pred"].notna().any():
            mask = actual_eta.notna() & frame["rider_eta_pred"].notna()
            if mask.any():
                result["rider_eta_coverage"] = float(
                    (actual_eta[mask] <= frame.loc[mask, "rider_eta_pred"]).mean()
                )
    return result


def _recent_historical(orders: pd.DataFrame, days: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    predictions = pd.read_csv(PREDICTIONS_CSV)
    merged = orders.merge(predictions, on="order_id", how="left", validate="one_to_one")
    dates = pd.to_datetime(merged["date"])
    cutoff = dates.max() - pd.Timedelta(days=days - 1)
    current = merged[dates >= cutoff].copy()
    return current, current


def _live_pos_current() -> tuple[pd.DataFrame, pd.DataFrame] | None:
    if not database.is_ready():
        return None
    try:
        current = database.pos_orders(limit=5000)
    except Exception:  # noqa: BLE001 - schema may predate POS tables
        return None
    if len(current) < MIN_LIVE_POS_ROWS:
        return None
    return current, current


def compute_drift(
    current_orders: pd.DataFrame | None = None,
    current_predictions: pd.DataFrame | None = None,
    window_days: int = 30,
    run_reason: str = "scheduled",
) -> dict:
    """Write a drift report/history row and return the retraining decision."""
    if not DRIFT_BASELINE_JSON.exists():
        build_drift_baseline()
    baseline = json.loads(DRIFT_BASELINE_JSON.read_text(encoding="utf-8"))

    if current_orders is not None:
        if current_predictions is not None:
            current = current_orders.merge(
                current_predictions, on="order_id", how="left", validate="one_to_one"
            )
        else:
            current = current_orders.copy()
        source = "explicit_frame"
    else:
        live = _live_pos_current()
        if live is not None:
            current, _ = live
            source = "live_pos_orders"
        else:
            source = TRAINING_ORDERS_CSV if TRAINING_ORDERS_CSV.exists() else ORDERS_CSV
            historical = pd.read_csv(source)
            current, _ = _recent_historical(historical, window_days)
            source = "recent_historical"

    features = build_features(current)
    report_rows: list[dict] = []
    psi_values: dict[str, float] = {}
    for column, info in baseline["features"].items():
        if column not in features.columns:
            continue
        values = pd.to_numeric(features[column], errors="coerce").dropna().to_numpy(dtype=float)
        if len(values) == 0:
            continue
        psi = _psi(np.array(info["counts"], dtype=float), values, np.array(info["edges"]))
        psi_values[column] = psi
        report_rows.append(
            {
                "metric": f"psi::{column}",
                "value": round(psi, 4),
                "reference": 0.0,
                "threshold": FEATURE_DRIFT_THRESHOLD,
                "status": "PASS" if psi <= FEATURE_DRIFT_THRESHOLD else "DRIFT",
                "source": source,
            }
        )

    coverage = _coverage(features if "prep_p50_pred" in features.columns else current)
    coverage_drift: dict[str, float | None] = {}
    for name, target in COVERAGE_TARGET.items():
        value = coverage.get(name)
        drift = None if value is None else abs(value - float(target))
        coverage_drift[name] = drift
        tolerance = float(COVERAGE_TOLERANCE[name])
        if value is None:
            status = "NO_DATA"
        elif drift is not None and drift <= tolerance:
            status = "PASS"
        else:
            status = "DRIFT"
        report_rows.append(
            {
                "metric": name,
                "value": None if value is None else round(value, 4),
                "reference": float(target),
                "threshold": tolerance,
                "status": status,
                "source": source,
            }
        )

    max_feature = max(psi_values, key=psi_values.get) if psi_values else ""
    max_psi = max(psi_values.values()) if psi_values else 0.0
    retrain = bool(
        max_psi > FEATURE_DRIFT_THRESHOLD
        or any(
            drift is not None and drift > float(COVERAGE_TOLERANCE[name])
            for name, drift in coverage_drift.items()
        )
    )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(report_rows).to_csv(DRIFT_REPORT_CSV, index=False)
    history_row = {
        "run_ts_utc": _utc_now(),
        "run_reason": run_reason,
        "source": source,
        "rows": int(len(current)),
        "window": f"last_{window_days}_days" if source == "recent_historical" else source,
        "max_psi": round(max_psi, 4),
        "max_psi_feature": max_feature,
        "prep_p50_coverage": coverage["prep_p50_coverage"],
        "prep_p50_drift": coverage_drift["prep_p50_coverage"],
        "prep_p90_coverage": coverage["prep_p90_coverage"],
        "prep_p90_drift": coverage_drift["prep_p90_coverage"],
        "rider_eta_coverage": coverage["rider_eta_coverage"],
        "rider_eta_drift": coverage_drift["rider_eta_coverage"],
        "retrain_recommended": int(retrain),
    }
    history = (
        pd.read_csv(DRIFT_HISTORY_CSV)
        if DRIFT_HISTORY_CSV.exists()
        else pd.DataFrame(columns=list(history_row))
    )
    pd.concat([history, pd.DataFrame([history_row])], ignore_index=True).to_csv(
        DRIFT_HISTORY_CSV, index=False
    )

    print(
        f"  drift: source={source}, max_psi={max_psi:.3f}, "
        f"retrain={'yes' if retrain else 'no'}"
    )
    return {**history_row, "report": report_rows}

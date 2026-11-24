"""One-command rebuild: data -> GPS -> models -> calibration -> SQL -> BI."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src import database, monitoring  # noqa: E402
from src.calibration import calibrate_packing_buffers  # noqa: E402
from src.config import (  # noqa: E402
    CALIBRATION_CSV,
    METADATA_JSON,
    ORDERS_CSV,
    PREDICTIONS_CSV,
    RESULTS_DIR,
    SAMPLE_POS_CSV,
)
from src.data_gen import generate_orders  # noqa: E402
from src.gps import write_gps_artifacts  # noqa: E402
from src.powerbi_export import export_powerbi  # noqa: E402
from src.pos_ingest import write_sample_events  # noqa: E402
from src.train import train_all, write_predictions  # noqa: E402


def run_pipeline() -> dict:
    """Run the full deterministic rebuild and return its metadata."""
    started = time.perf_counter()

    print("[1/7] Building order dataset from the real Bangalore traffic CSV ...")
    orders, raw = generate_orders()
    ORDERS_CSV.parent.mkdir(parents=True, exist_ok=True)
    orders.to_csv(ORDERS_CSV, index=False)
    print(f"  orders: {len(orders):,} rows, {orders['store_id'].nunique()} stores, "
          f"{orders['date'].min()} -> {orders['date'].max()}")
    print(f"  source traffic rows: {len(raw):,}")

    print("[2/7] Generating rider GPS trails and dispatch-time features ...")
    training_orders, _ = write_gps_artifacts(orders)

    print("[3/7] Training HistGradientBoosting quantile models ...")
    metadata = train_all(training_orders)

    print("[4/7] Validating the packing buffer for each kitchen ...")
    from src.inference import load_models  # noqa: PLC0415

    models = load_models()
    calibration, _ = calibrate_packing_buffers(training_orders, models, metadata)
    predictions = write_predictions(training_orders, models)
    assert len(predictions) == len(orders), "prediction/order row mismatch"

    print("[5/7] Rebuilding configured database with live-queue and POS views ...")
    pos_events_backup, pos_orders_backup = database.backup_pos_tables()
    build_count = database.build_database(orders, predictions)
    restored = database.restore_pos_tables(pos_events_backup, pos_orders_backup)
    if restored:
        print(f"  preserved {restored:,} live POS orders across the rebuild")
    assert build_count == len(orders)

    print("[6/7] Exporting Power BI sheets and DAX measures ...")
    export_powerbi()

    if not SAMPLE_POS_CSV.exists():
        write_sample_events()
        print(f"  wrote POS schema example -> {SAMPLE_POS_CSV.relative_to(ROOT)}")

    print("[7/7] Writing drift baseline and initial monitoring report ...")
    monitoring.build_drift_baseline(training_orders, metadata)
    drift = monitoring.compute_drift(run_reason="baseline_build")

    metadata["packing_buffer_calibration"] = {
        "default_min": 1.5,
        "source": str(CALIBRATION_CSV.relative_to(ROOT)),
        "stores": int(len(calibration)),
        "mean_recommended_min": round(float(calibration["recommended_buffer_min"].mean()), 2),
        "min_recommended_min": round(float(calibration["recommended_buffer_min"].min()), 2),
        "max_recommended_min": round(float(calibration["recommended_buffer_min"].max()), 2),
    }
    metadata["monitoring"] = {
        "latest_source": drift["source"],
        "latest_rows": int(drift["rows"]),
        "max_psi": drift["max_psi"],
        "retrain_recommended": bool(drift["retrain_recommended"]),
    }
    payload = json.dumps(metadata, indent=2)
    METADATA_JSON.write_text(payload, encoding="utf-8")
    (RESULTS_DIR / "metrics.json").write_text(payload, encoding="utf-8")

    business = metadata["business_impact_test_window"]
    print("\nDone in {:.1f}s".format(time.perf_counter() - started))
    print(f"  on-time: {business['baseline_on_time_pct']}% baseline -> "
          f"{business['ml_on_time_pct']}% with ML dispatch")
    print(f"  food wait: {business['baseline_food_wait_min']} -> "
          f"{business['ml_food_wait_min']} min; rider wait: "
          f"{business['baseline_rider_wait_min']} -> "
          f"{business['ml_rider_wait_min']} min")
    return {
        "metadata": metadata,
        "calibration": calibration,
        "predictions": predictions,
        "drift": drift,
    }


def main() -> None:
    run_pipeline()


if __name__ == "__main__":
    main()

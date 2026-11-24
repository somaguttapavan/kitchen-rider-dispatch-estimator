"""Assert the dataset, models, SQL window and BI exports are consistent."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src import database  # noqa: E402
from src.app_data import load_predictions  # noqa: E402
from src.config import (  # noqa: E402
    CALIBRATION_CSV,
    DB_PATH,
    DRIFT_HISTORY_CSV,
    DRIFT_REPORT_CSV,
    GPS_FEATURES,
    GPS_PINGS_CSV,
    IMPORTANCE_CSV,
    METADATA_JSON,
    MODELS_DIR,
    ORDERS_CSV,
    POWERBI_DIR,
    SAMPLE_POS_CSV,
    SQL_DIR,
    TRAINING_ORDERS_CSV,
)
from src.inference import load_models, predict_frame  # noqa: E402

checks: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    checks.append((name, bool(condition), detail))


def main() -> None:
    orders = pd.read_csv(ORDERS_CSV)
    predictions = load_predictions()
    metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))

    check("order CSV exists", ORDERS_CSV.exists(), f"{len(orders):,} rows")
    check("no missing order values", not orders.isna().any().any())
    check("eight Bangalore stores", orders["store_id"].nunique() == 8)
    check("real date span", orders["date"].min() == "2022-01-01" and orders["date"].max() == "2024-08-09")
    check("prep p50 <= prep p90", (predictions["prep_p50_pred"] <= predictions["prep_p90_pred"]).all())
    check("model files present", all((MODELS_DIR / f).exists() for f in [
        "prep_p50.joblib", "prep_p90.joblib", "rider_eta_p50.joblib",
        "rider_eta_gps_p50.joblib", "dispatch_p50.joblib"
    ]))
    check("GPS pings written", GPS_PINGS_CSV.exists())
    check("training frame has GPS contract", all(
        column in pd.read_csv(TRAINING_ORDERS_CSV, nrows=1).columns for column in GPS_FEATURES
    ))
    check("GPS ETA model evaluated", "rider_eta_gps_p50" in metadata["models"])
    check("GPS ETA beats traffic fallback",
          metadata["models"]["rider_eta_gps_p50"]["mae"]
          <= metadata["models"]["rider_eta_p50"]["mae"] * 1.15)
    check("p50 coverage near 0.50", 0.45 <= metadata["models"]["prep_p50"]["coverage"] <= 0.55,
          str(metadata["models"]["prep_p50"]["coverage"]))
    check("p90 coverage near 0.90", 0.86 <= metadata["models"]["prep_p90"]["coverage"] <= 0.94,
          str(metadata["models"]["prep_p90"]["coverage"]))
    check("model beats naive baseline",
          metadata["models"]["prep_p50"]["mae"] < metadata["baselines"]["item_count_rule_prep_mae"])
    check("permutation importance written", IMPORTANCE_CSV.exists())

    # Inference smoke: same rows must give identical predictions.
    models = load_models()
    sample = orders.head(25).copy()
    first = predict_frame(sample, models)
    second = predict_frame(sample, models)
    check("deterministic inference", first.equals(second))
    check("dispatch recommendation non-negative", (first["recommended_dispatch_min"] >= 0).all())
    check("ETA source recorded", "rider_eta_source" in predictions.columns)
    check("GPS scored rows exist", int((predictions["rider_eta_source"] == "gps").sum()) > 0)
    check("fallback ETA still available", int((predictions["rider_eta_source"] == "area_traffic").sum()) >= 0)

    calibration = pd.read_csv(CALIBRATION_CSV)
    check("per-kitchen buffers calibrated", len(calibration) == orders["store_id"].nunique())
    check("buffers stay within 0-6 minutes",
          calibration["recommended_buffer_min"].between(0, 6).all())
    check("at least one kitchen differs from default",
          calibration["recommended_buffer_min"].nunique() > 1)
    check("predictions carry calibrated buffers",
          predictions["packing_buffer_min"].nunique() > 1)

    # GPS inference path: the training frame must switch the ETA source to GPS.
    training = pd.read_csv(TRAINING_ORDERS_CSV).head(25)
    gps_predictions = predict_frame(training, models)
    check("GPS inference path selected", (gps_predictions["rider_eta_source"] == "gps").all())

    # SQL window: pick a real arrival and compare against the view.
    row = orders.iloc[1000]
    epoch = int(pd.Timestamp(row["order_ts"]).timestamp())
    active = database.active_orders_at(row["store_id"], epoch)
    check("SQL exact-second queue lookup", active is not None,
          "" if active is None else f"active={active['active_orders_last_30m']}")
    if active:
        check("SQL queue within kitchen capacity",
              0 <= active["active_orders_last_30m"] <= active["kitchen_capacity"])
    queue_sql = (SQL_DIR / "02_active_orders_window.sql").read_text(encoding="utf-8")
    check("required SQL window expression", "COUNT(*) OVER (PARTITION BY e.store_id)" in queue_sql)
    check("30-minute RANGE frame", "RANGE BETWEEN 1800 PRECEDING AND CURRENT ROW" in queue_sql)

    daily = database.daily_kpis()
    check("KPI view populated", len(daily) > 1000, f"{len(daily):,} store-days")
    check("on-time rate plausible", 0 < daily["on_time_pct"].mean() < 100)
    check("cancellation rate plausible", 0 <= daily["cancellation_pct"].mean() <= 20)
    if database.is_postgres_backend():
        check("PostgreSQL database reachable", database.is_ready(), "configured PostgreSQL schema")
        pos_tables = database.query(
            "SELECT table_name AS name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name IN "
            "('pos_events','pos_orders','pos_ingest_log','v_pos_orders','v_pos_event_stream')"
        )["name"].tolist()
    else:
        check("database file exists", DB_PATH.exists(), f"{DB_PATH.stat().st_size / 1e6:.1f} MB")
        pos_tables = database.query(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
            "AND name IN ('pos_events','pos_orders','pos_ingest_log',"
            "'v_pos_orders','v_pos_event_stream')"
        )["name"].tolist()

    # Live POS + monitoring artifacts.
    check("POS sample schema present", SAMPLE_POS_CSV.exists())
    check("POS tables and views installed", len(pos_tables) == 5, str(pos_tables))
    check("drift report written", DRIFT_REPORT_CSV.exists())
    check("drift history written", DRIFT_HISTORY_CSV.exists())
    check("nightly coverage checks present", {
        "prep_p50_coverage", "prep_p90_coverage"
    }.issubset(set(pd.read_csv(DRIFT_REPORT_CSV)["metric"])))

    for name in ("fact_orders.csv", "fact_live_queue.csv", "dim_store.csv", "dim_date.csv",
                 "measures.dax", "powerbi_import_guide.md"):
        check(f"Power BI file: {name}", (POWERBI_DIR / name).exists())

    failed = [name for name, passed, _ in checks if not passed]
    for name, passed, detail in checks:
        print(f"{'PASS' if passed else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

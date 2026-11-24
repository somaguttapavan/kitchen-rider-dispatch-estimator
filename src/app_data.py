"""Cached loaders shared by the Streamlit pages."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from . import database
from .config import (
    CALIBRATION_CSV,
    DRIFT_HISTORY_CSV,
    DRIFT_REPORT_CSV,
    GPS_PINGS_CSV,
    IMPORTANCE_CSV,
    METADATA_JSON,
    ORDERS_CSV,
    PREDICTIONS_CSV,
    SAMPLE_POS_CSV,
    TRAINING_ORDERS_CSV,
)


def require_artifacts() -> None:
    """Stop the page with a helpful message if the pipeline has not been run."""
    missing = [
        str(path)
        for path in (
            ORDERS_CSV,
            PREDICTIONS_CSV,
            TRAINING_ORDERS_CSV,
            GPS_PINGS_CSV,
            CALIBRATION_CSV,
            DRIFT_REPORT_CSV,
            METADATA_JSON,
        )
        if not path.exists()
    ]
    if not database.is_ready():
        setup = "python scripts/init_postgres.py" if database.is_postgres_backend() else "python scripts/build_all.py"
        missing.append(f"configured database schema (run {setup})")
    if missing:
        st.error(
            "Pipeline artifacts are missing. Run `python scripts/build_all.py` first.",
            title="Setup needed",
        )
        st.code("python scripts/build_all.py", language="bash")
        st.markdown("Missing: " + ", ".join(f"`{p}`" for p in missing))
        st.stop()


@st.cache_data(show_spinner=False, ttl="1h")
def load_orders() -> pd.DataFrame:
    return pd.read_csv(ORDERS_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_predictions() -> pd.DataFrame:
    return pd.read_csv(PREDICTIONS_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_metadata() -> dict:
    return json.loads(METADATA_JSON.read_text(encoding="utf-8"))


@st.cache_data(show_spinner=False, ttl="1h")
def load_training_orders() -> pd.DataFrame:
    """Order rows with the optional courier GPS features used by dispatch planning."""
    return pd.read_csv(TRAINING_ORDERS_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_importance() -> pd.DataFrame:
    return pd.read_csv(IMPORTANCE_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_board() -> pd.DataFrame:
    """Order features joined to model predictions, sorted by arrival time."""
    orders = load_orders()
    predictions = load_predictions()
    merged = orders.merge(predictions, on="order_id", how="left", validate="one_to_one")
    return merged.sort_values("order_ts").reset_index(drop=True)


@st.cache_data(show_spinner=False, ttl="1h")
def load_daily(store_id: str | None = None) -> pd.DataFrame:
    return database.daily_kpis(store_id)


@st.cache_data(show_spinner=False, ttl="1h")
def load_ml_impact() -> pd.DataFrame:
    return database.query("SELECT * FROM v_ml_impact ORDER BY date")


@st.cache_data(show_spinner=False, ttl="1h")
def load_queue(store_id: str, limit: int = 300) -> pd.DataFrame:
    return database.recent_queue(store_id, limit)


@st.cache_resource(show_spinner=False)
def get_models() -> dict:
    from .inference import load_models

    return load_models()


@st.cache_data(show_spinner=False, ttl="1h")
def load_calibration() -> pd.DataFrame:
    return pd.read_csv(CALIBRATION_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_drift_report() -> pd.DataFrame:
    return pd.read_csv(DRIFT_REPORT_CSV)


@st.cache_data(show_spinner=False, ttl="1h")
def load_drift_history() -> pd.DataFrame:
    return pd.read_csv(DRIFT_HISTORY_CSV) if DRIFT_HISTORY_CSV.exists() else pd.DataFrame()


@st.cache_data(show_spinner=False, ttl="5m")
def load_pos_orders() -> pd.DataFrame:
    return database.pos_orders(limit=1000)


@st.cache_data(show_spinner=False, ttl="5m")
def load_pos_events() -> pd.DataFrame:
    return database.pos_events(limit=2000)


@st.cache_data(show_spinner=False, ttl="5m")
def load_pos_logs() -> pd.DataFrame:
    return database.pos_ingest_logs(limit=20)


def sample_pos_csv_path() -> Path:
    return SAMPLE_POS_CSV

"""Feature engineering shared by training and inference."""

from __future__ import annotations

import pandas as pd

from .config import WEATHER_CODE


def build_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Add the derived, numeric-only columns used by every model."""
    out = frame.copy()

    ts = pd.to_datetime(out["order_ts"])
    out["hour"] = ts.dt.hour.astype(int)
    out["day_of_week"] = ts.dt.dayofweek.astype(int)
    out["is_peak"] = out["hour"].isin([12, 13, 14, 19, 20, 21]).astype(int)

    out["store_code"] = (
        out["store_id"].astype(str).str.extract(r"(\d+)$")[0].astype(int) - 1
    )
    out["weather_code"] = (
        out["weather_conditions"].astype(str).map(WEATHER_CODE).fillna(0).astype(int)
    )
    out["roadwork_flag"] = pd.to_numeric(out["roadwork"], errors="coerce").fillna(0).astype(int)
    out["item_count_x_queue"] = (
        pd.to_numeric(out["item_count"], errors="coerce").fillna(0)
        * pd.to_numeric(out["queue_depth_at_arrival"], errors="coerce").fillna(0)
    )
    if "rider_distance_km" not in out.columns:
        out["rider_distance_km"] = 0.0
    return out

"""Deterministic rider GPS trails and dispatch-time telemetry features.

The historical dataset has no courier traces, so this module simulates them
from the same real traffic context used to create each order. Pings form a
short approach trail that ends at the dark store at ``order_ts``; every
derived feature is therefore observable *before* a dispatch decision is made.
Replace ``generate_gps_pings`` with a real feed adapter when one is available;
``gps_features_from_pings`` and the feature contract stay the same.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .config import (
    GPS_FEATURES,
    GPS_PINGS_CSV,
    RANDOM_SEED,
    STORE_COORDS,
    STORE_ID_TO_AREA,
    TRAINING_ORDERS_CSV,
)

_WEATHER_SLOWDOWN = {
    "Clear": 1.00,
    "Windy": 0.96,
    "Overcast": 0.93,
    "Fog": 0.86,
    "Rain": 0.78,
}


def _store_coords(row: dict) -> tuple[float, float]:
    area = row.get("area_name") or STORE_ID_TO_AREA.get(str(row.get("store_id")), "")
    return STORE_COORDS[area]


def generate_gps_pings(orders: pd.DataFrame, seed: int = RANDOM_SEED) -> pd.DataFrame:
    """Create one short, approach-to-store GPS trail per order.

    Each order gets 5-9 pings at 25-65 second intervals. Speeds are anchored to
    the real measured road speed, travel-time index and weather so the derived
    telemetry carries the same congestion signal as the trip label, but no
    information from after ``order_ts`` is used.
    """
    rng = np.random.default_rng(seed)
    rows: list[dict] = []

    for sequence, record in enumerate(orders.to_dict("records")):
        lat0, lon0 = _store_coords(record)
        n_pings = int(rng.integers(5, 10))
        gaps = rng.integers(25, 66, size=n_pings).astype(int)
        base_speed = np.clip(0.42 * float(record["average_speed_kmh"]) + 10.0, 14.0, 34.0)
        tti = max(float(record["travel_time_index"]), 1.0)
        weather_factor = _WEATHER_SLOWDOWN.get(str(record["weather_conditions"]), 0.95)
        expected_speed = np.clip(base_speed / max(tti, 1.05) * weather_factor, 6.0, 34.0)
        speeds = np.clip(expected_speed * rng.lognormal(0.0, 0.025, n_pings), 3.0, 42.0)

        # The final ping is at the store. Earlier pings are progressively
        # farther away along a fixed approach bearing.
        leg_km = speeds * gaps / 3600.0
        distance_to_store = np.cumsum(leg_km[::-1])[::-1]
        bearing = float(rng.uniform(0.0, 360.0))
        bearing_rad = math.radians(bearing)
        headings = (bearing + 180.0 + rng.normal(0.0, 12.0, n_pings)) % 360.0
        end_ts = pd.Timestamp(record["order_ts"])
        order_id = str(record["order_id"])

        for i in range(n_pings):
            seconds_back = int(gaps[i + 1 :].sum())
            ping_ts = end_ts - pd.Timedelta(seconds=seconds_back)
            distance = float(distance_to_store[i])
            lat = lat0 + distance * math.cos(bearing_rad) / 111.0
            lon = lon0 + distance * math.sin(bearing_rad) / (
                111.0 * max(math.cos(math.radians(lat0)), 0.2)
            )
            rows.append(
                {
                    "ping_id": f"{order_id}-P{i + 1:02d}",
                    "order_id": order_id,
                    "store_id": str(record["store_id"]),
                    "ping_ts": ping_ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "sequence": sequence,
                    "ping_index": i + 1,
                    "latitude": round(float(lat), 6),
                    "longitude": round(float(lon), 6),
                    "speed_kmh": round(float(speeds[i]), 2),
                    "heading_deg": round(float(headings[i]), 1),
                    "distance_to_store_km": round(distance, 4),
                }
            )

    pings = pd.DataFrame(rows)
    return pings.sort_values(["order_id", "ping_ts"]).reset_index(drop=True)


def gps_features_from_pings(
    pings: pd.DataFrame, orders: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Collapse raw pings into the numeric features consumed by the ETA model."""
    if pings.empty:
        base = orders[["order_id"]].copy() if orders is not None else pd.DataFrame({"order_id": []})
        return base.assign(**{column: 0.0 for column in GPS_FEATURES})

    work = pings.copy()
    work["ping_ts"] = pd.to_datetime(work["ping_ts"])
    distance_map: dict[str, float] = {}
    if orders is not None:
        work = work.merge(orders[["order_id", "order_ts"]], on="order_id", how="left")
        work["order_ts"] = pd.to_datetime(work["order_ts"]).ffill()
        distance_map = {
            str(order_id): float(distance)
            for order_id, distance in zip(orders["order_id"], orders["rider_distance_km"])
        }

    records: list[dict] = []
    for order_id, group in work.groupby("order_id", sort=False):
        recent = group.sort_values("ping_ts").tail(4)
        speeds = recent["speed_kmh"].to_numpy(dtype=float)
        distances = recent["distance_to_store_km"].to_numpy(dtype=float)
        headings = recent["heading_deg"].to_numpy(dtype=float)
        recent_speed = float(np.mean(speeds[-3:]))
        trip_distance = distance_map.get(str(order_id), 3.0)

        if len(headings) > 1:
            turns = np.abs(np.diff(headings))
            turns = np.minimum(turns, 360.0 - turns)
            heading_change = float(turns.max())
        else:
            heading_change = 0.0

        if "order_ts" in recent.columns and recent["order_ts"].notna().any():
            cutoff = pd.Timestamp(recent["order_ts"].iloc[-1]) - pd.Timedelta(minutes=5)
            pings_5m = int((recent["ping_ts"] >= cutoff).sum())
        else:
            pings_5m = len(recent)

        records.append(
            {
                "order_id": order_id,
                "gps_recent_speed_kmh": round(recent_speed, 3),
                "gps_eta_from_speed_min": round(trip_distance / max(recent_speed, 3.0) * 60.0, 3),
                "gps_speed_std_kmh": round(float(np.std(speeds[-3:])), 3),
                "gps_distance_to_store_km": round(float(np.mean(distances[-3:])), 3),
                "gps_pings_last_5m": pings_5m,
                "gps_heading_change_deg": round(heading_change, 2),
                "gps_dwell_ratio": round(float(np.mean(speeds < 5.0)), 3),
            }
        )

    features = pd.DataFrame(records)
    if orders is not None:
        features = orders[["order_id"]].merge(features, on="order_id", how="left")
    for column in GPS_FEATURES:
        features[column] = pd.to_numeric(features.get(column), errors="coerce").fillna(0.0)
    return features


def attach_gps_features(orders: pd.DataFrame, pings: pd.DataFrame) -> pd.DataFrame:
    """Return the training frame with all GPS columns present and numeric."""
    features = gps_features_from_pings(pings, orders)
    training = orders.merge(features, on="order_id", how="left", validate="one_to_one")
    for column in GPS_FEATURES:
        training[column] = pd.to_numeric(training[column], errors="coerce").fillna(0.0)
    return training


def write_gps_artifacts(orders: pd.DataFrame, seed: int = RANDOM_SEED) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Generate, persist and return ``(training_orders, pings)``."""
    GPS_PINGS_CSV.parent.mkdir(parents=True, exist_ok=True)
    pings = generate_gps_pings(orders, seed=seed)
    pings.to_csv(GPS_PINGS_CSV, index=False)
    training = attach_gps_features(orders, pings)
    training.to_csv(TRAINING_ORDERS_CSV, index=False)
    print(f"  rider GPS: {len(pings):,} pings, {len(training):,} orders -> {GPS_PINGS_CSV.name}")
    return training, pings

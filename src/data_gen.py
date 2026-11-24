"""Build an order-level dataset anchored to the real Bangalore traffic CSV.

The source Kaggle table contains *traffic conditions*, not food orders. Every
order below is therefore simulated, but all traffic predictors come from real
2022-2024 rows for eight Bangalore areas. The simulation is deterministic
(seed 42) and is described in DATASET_REPORT.md.
"""

from __future__ import annotations

import shutil
from collections import deque

import numpy as np
import pandas as pd

from .config import (
    ACTIVE_WINDOW_SEC,
    PACKING_BUFFER_MIN,
    RANDOM_SEED,
    SOURCE_TRAFFIC_CANDIDATES,
    STORE_COORDS,
    TRAFFIC_CSV,
    WEATHER_PREP_PENALTY,
    WEATHER_RIDER_PENALTY,
)

_REQUIRED_SOURCE_COLUMNS = (
    "Date",
    "Area Name",
    "Road/Intersection Name",
    "Traffic Volume",
    "Average Speed",
    "Travel Time Index",
    "Congestion Level",
    "Road Capacity Utilization",
    "Incident Reports",
    "Parking Usage",
    "Weather Conditions",
    "Roadwork and Construction Activity",
)

_HOUR_WEIGHTS = np.array(
    [
        0.3, 0.2, 0.2, 0.2, 0.3, 0.7,  # 00-05
        1.4, 2.4, 2.0, 1.0, 0.8, 1.6,  # 06-11
        4.2, 4.5, 2.6, 1.2, 1.0, 1.8,  # 12-17
        3.2, 4.4, 4.6, 3.0, 1.6, 0.7,  # 18-23
    ],
    dtype=float,
)
_HOURS = np.arange(24)


def ensure_traffic_csv() -> pd.DataFrame:
    """Return the raw traffic frame, copying the Kaggle CSV into the project."""
    source = next((p for p in SOURCE_TRAFFIC_CANDIDATES if p.exists()), None)
    if source is None:
        raise FileNotFoundError(
            "Banglore_traffic_Dataset.csv not found. Expected one of: "
            + ", ".join(str(p) for p in SOURCE_TRAFFIC_CANDIDATES)
        )
    if source != TRAFFIC_CSV:
        TRAFFIC_CSV.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, TRAFFIC_CSV)

    raw = pd.read_csv(TRAFFIC_CSV, parse_dates=["Date"])
    missing = [c for c in _REQUIRED_SOURCE_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"Traffic CSV is missing columns: {missing}")
    return raw


def aggregate_traffic(raw: pd.DataFrame) -> pd.DataFrame:
    """Collapse road-level rows to one real traffic snapshot per area-day."""
    grouped = raw.groupby(["Date", "Area Name"], as_index=False).agg(
        traffic_volume=("Traffic Volume", "mean"),
        average_speed_kmh=("Average Speed", "mean"),
        travel_time_index=("Travel Time Index", "mean"),
        congestion_level=("Congestion Level", "mean"),
        road_capacity_utilization=("Road Capacity Utilization", "mean"),
        incident_reports=("Incident Reports", "sum"),
        parking_usage=("Parking Usage", "mean"),
        weather_conditions=("Weather Conditions", lambda s: s.mode().iat[0]),
        roadwork=(
            "Roadwork and Construction Activity",
            lambda s: int((s.astype(str).str.lower() == "yes").any()),
        ),
        road_count=("Road/Intersection Name", "nunique"),
    )
    return grouped.sort_values(["Date", "Area Name"]).reset_index(drop=True)


def _outcomes(
    prep: np.ndarray, eta: np.ndarray, dispatch: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return food wait, rider wait and total delivery minutes."""
    rider_arrival = dispatch + eta
    food_wait = np.maximum(0.0, prep - rider_arrival)
    rider_wait = np.maximum(0.0, rider_arrival - prep)
    delivery = np.maximum(prep, rider_arrival) + 2.0 + 0.62 * eta
    return food_wait, rider_wait, delivery


def generate_orders(
    seed: int = RANDOM_SEED, max_days: int | None = None
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Create the deterministic order table and return (orders, raw_traffic)."""
    rng = np.random.default_rng(seed)
    raw = ensure_traffic_csv()
    traffic = aggregate_traffic(raw)
    if max_days is not None:
        cutoff = traffic["Date"].max() - pd.Timedelta(days=max_days - 1)
        traffic = traffic[traffic["Date"] >= cutoff].copy()

    store_ids = {
        area: f"BLR-{i:02d}" for i, area in enumerate(sorted(STORE_COORDS), start=1)
    }
    records: list[dict] = []

    for snap in traffic.to_dict("records"):
        date = pd.Timestamp(snap["Date"])
        area = str(snap["Area Name"])
        congestion = float(snap["congestion_level"])
        arrival_rate = 3.6 + 5.2 * (congestion / 100.0) + 0.5 * snap["road_count"]
        if date.dayofweek >= 5:
            arrival_rate *= 1.12
        n_orders = int(rng.poisson(min(arrival_rate, 20.0)))

        for _ in range(n_orders):
            hour = int(rng.choice(_HOURS, p=_HOUR_WEIGHTS / _HOUR_WEIGHTS.sum()))
            ts = date + pd.Timedelta(
                hours=hour,
                minutes=int(rng.integers(0, 60)),
                seconds=int(rng.integers(0, 60)),
            )
            is_peak = int(hour in (12, 13, 14, 19, 20, 21))
            item_count = int(
                np.clip(rng.poisson(3.0) + (1 if is_peak else 0), 1, 14)
            )
            records.append(
                {
                    "order_ts": ts,
                    "date": date,
                    "store_id": store_ids[area],
                    "store_name": f"{area} dark store",
                    "area_name": area,
                    "item_count": item_count,
                    "hour": hour,
                    "day_of_week": int(date.dayofweek),
                    "is_peak": is_peak,
                    "traffic_volume": float(snap["traffic_volume"]),
                    "average_speed_kmh": float(snap["average_speed_kmh"]),
                    "travel_time_index": float(snap["travel_time_index"]),
                    "congestion_level": congestion,
                    "road_capacity_utilization": float(snap["road_capacity_utilization"]),
                    "incident_reports": float(snap["incident_reports"]),
                    "parking_usage": float(snap["parking_usage"]),
                    "weather_conditions": str(snap["weather_conditions"]),
                    "roadwork": int(snap["roadwork"]),
                    "road_count": int(snap["road_count"]),
                }
            )

    orders = pd.DataFrame(records).sort_values(["store_id", "order_ts"]).reset_index(drop=True)
    if orders.empty:
        raise RuntimeError("Order generation produced no rows.")

    # Queue depth is the number of arrivals at this kitchen in the previous
    # 30 minutes plus a small baseline that is higher during meal peaks.
    queue = np.zeros(len(orders), dtype=np.int16)
    for _, group in orders.groupby(["store_id", "date"], sort=False):
        recent: deque[pd.Timestamp] = deque()
        for idx, ts in zip(group.index, group["order_ts"]):
            while recent and (ts - recent[0]).total_seconds() > ACTIVE_WINDOW_SEC:
                recent.popleft()
            baseline = 2 if orders.at[idx, "is_peak"] else 1
            queue[idx] = len(recent) + baseline
            recent.append(ts)
    orders["queue_depth_at_arrival"] = queue.astype(int)

    n = len(orders)
    item_count = orders["item_count"].to_numpy(dtype=float)
    queue_arr = orders["queue_depth_at_arrival"].to_numpy(dtype=float)
    congestion = orders["congestion_level"].to_numpy(dtype=float)
    avg_speed = orders["average_speed_kmh"].to_numpy(dtype=float)
    tti = orders["travel_time_index"].to_numpy(dtype=float)
    incidents = orders["incident_reports"].to_numpy(dtype=float)
    parking = orders["parking_usage"].to_numpy(dtype=float)
    peak = orders["is_peak"].to_numpy(dtype=float)
    weather = orders["weather_conditions"].astype(str)
    weather_prep = weather.map(WEATHER_PREP_PENALTY).fillna(2.0).to_numpy(dtype=float)
    weather_rider = weather.map(WEATHER_RIDER_PENALTY).fillna(1.5).to_numpy(dtype=float)
    roadwork = orders["roadwork"].to_numpy(dtype=float)

    # Prep-time data-generating process. All drivers are observable features,
    # so a tree ensemble can learn them; the lognormal term is irreducible noise.
    prep_mean = (
        3.8
        + 2.35 * item_count
        + 0.85 * queue_arr
        + 0.045 * congestion
        + np.maximum(0.0, 32.0 - avg_speed) * 0.10
        + weather_prep
        + 2.2 * roadwork
        + 0.75 * incidents
        + 0.8 * peak
    )
    prep_sigma = 0.19 + 0.0022 * queue_arr
    prep = np.clip(prep_mean * rng.lognormal(0.0, prep_sigma, n), 5.0, 120.0)

    # Rider travel time uses the *real* measured average speed and congestion.
    bike_speed = np.clip(0.42 * avg_speed + 10.0, 14.0, 34.0)
    rider_distance = np.clip(rng.gamma(2.2, 1.7, n) + 1.2, 1.0, 14.0)
    eta_mean = (
        rider_distance / bike_speed * 60.0 * tti
        + 0.9 * incidents
        + 0.7 * roadwork
        + weather_rider
        + 0.018 * parking
    )
    rider_eta = np.clip(eta_mean * rng.lognormal(0.0, 0.16, n), 3.0, 60.0)

    # Baseline dispatcher only looks at item count and queue (no live traffic).
    dispatch_actual = np.clip(
        2.1 * item_count + 0.45 * queue_arr + 1.0 + rng.normal(0.0, 2.2, n),
        0.0,
        45.0,
    )
    # Counterfactual optimum the ML dispatch model is trained to reproduce.
    dispatch_optimal = np.clip(prep - rider_eta - PACKING_BUFFER_MIN, 0.0, 60.0)
    # Simulated ML dispatch has a small residual error, giving realistic KPIs.
    dispatch_ml = np.clip(dispatch_optimal + rng.normal(0.0, 1.3, n), 0.0, 60.0)

    food_wait, rider_wait, delivery = _outcomes(prep, rider_eta, dispatch_actual)
    ml_food_wait, ml_rider_wait, ml_delivery = _outcomes(prep, rider_eta, dispatch_ml)
    promised = 38.0 + 1.7 * item_count + 0.04 * congestion + 0.5 * peak

    overrun = np.maximum(0.0, delivery - promised)
    cancel_logit = (
        -5.0
        + 0.09 * food_wait
        + 0.05 * rider_wait
        + 0.025 * queue_arr
        + 0.035 * overrun
    )
    cancel_prob = 1.0 / (1.0 + np.exp(-cancel_logit))
    cancelled = (rng.random(n) < cancel_prob).astype(int)

    orders["prep_time_minutes"] = np.round(prep, 2)
    orders["rider_distance_km"] = np.round(rider_distance, 2)
    orders["rider_eta_minutes"] = np.round(rider_eta, 2)
    orders["dispatch_delay_actual_min"] = np.round(dispatch_actual, 2)
    orders["dispatch_delay_optimal_min"] = np.round(dispatch_optimal, 2)
    orders["dispatch_delay_ml_min"] = np.round(dispatch_ml, 2)
    orders["food_wait_for_rider_min"] = np.round(food_wait, 2)
    orders["rider_wait_for_food_min"] = np.round(rider_wait, 2)
    orders["promised_minutes"] = np.round(promised, 2)
    orders["delivery_minutes"] = np.round(delivery, 2)
    orders["on_time"] = (delivery <= promised).astype(int)
    orders["cancelled"] = cancelled
    orders["ml_food_wait_min"] = np.round(ml_food_wait, 2)
    orders["ml_rider_wait_min"] = np.round(ml_rider_wait, 2)
    orders["ml_delivery_minutes"] = np.round(ml_delivery, 2)
    orders["ml_on_time"] = (ml_delivery <= promised).astype(int)
    orders["order_id"] = [f"ORD-{i:06d}" for i in range(1, n + 1)]

    orders["order_ts"] = orders["order_ts"].dt.strftime("%Y-%m-%d %H:%M:%S")
    orders["date"] = orders["date"].dt.strftime("%Y-%m-%d")
    column_order = [
        "order_id", "order_ts", "date", "store_id", "store_name", "area_name",
        "item_count", "queue_depth_at_arrival", "traffic_volume",
        "average_speed_kmh", "travel_time_index", "congestion_level",
        "road_capacity_utilization", "incident_reports", "parking_usage",
        "weather_conditions", "roadwork", "road_count", "hour", "day_of_week",
        "is_peak", "prep_time_minutes", "rider_distance_km", "rider_eta_minutes",
        "dispatch_delay_actual_min", "dispatch_delay_optimal_min",
        "dispatch_delay_ml_min", "food_wait_for_rider_min",
        "rider_wait_for_food_min", "promised_minutes", "delivery_minutes",
        "on_time", "cancelled", "ml_food_wait_min", "ml_rider_wait_min",
        "ml_delivery_minutes", "ml_on_time",
    ]
    return orders[column_order], raw

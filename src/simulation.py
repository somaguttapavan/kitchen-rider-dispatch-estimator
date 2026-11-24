"""Interactive new-order scoring and persistence for the Streamlit demo."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pandas as pd

from . import database
from .inference import predict_one

TRAFFIC_QUANTILES = {"Light": 0.20, "Moderate": 0.55, "Heavy": 0.90}


def place_simulated_order(
    board: pd.DataFrame,
    models: dict,
    *,
    store_id: str,
    item_count: int,
    traffic_condition: str,
    weather: str,
    rider_distance_km: float,
    risk: str,
) -> tuple[dict, dict]:
    """Score a new order using a real traffic profile and save it to POS SQL."""
    now = pd.Timestamp.now().floor("s")
    epoch = int(now.timestamp())
    queue_by_store = database.pos_live_queue(epoch)
    queue_row = queue_by_store.loc[queue_by_store["store_id"] == store_id]
    active_before = int(queue_row.iloc[0]["active_orders"]) if not queue_row.empty else 0

    profile = board[board["store_id"].astype(str) == str(store_id)]
    weather_profile = profile[profile["weather_conditions"].astype(str) == weather]
    if not weather_profile.empty:
        profile = weather_profile
    if profile.empty:
        raise ValueError(f"No traffic profile is available for {store_id}.")

    quantile = TRAFFIC_QUANTILES.get(traffic_condition, TRAFFIC_QUANTILES["Moderate"])
    target_congestion = float(profile["congestion_level"].quantile(quantile))
    reference_index = (profile["congestion_level"] - target_congestion).abs().idxmin()
    order = profile.loc[reference_index].to_dict()
    order_id = f"SIM-{now:%y%m%d%H%M%S}-{uuid4().hex[:6].upper()}"
    order_ts = now.strftime("%Y-%m-%d %H:%M:%S")
    queue_depth = min(8, max(1, active_before + 1))
    order.update(
        {
            "order_id": order_id,
            "order_ts": order_ts,
            "date": now.strftime("%Y-%m-%d"),
            "store_id": str(store_id),
            "item_count": int(item_count),
            "queue_depth_at_arrival": queue_depth,
            "weather_conditions": weather,
            "rider_distance_km": float(rider_distance_km),
        }
    )
    prediction = predict_one(order, models, risk)

    ingested_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    order_payload = {
        "order_id": order_id,
        "store_id": str(store_id),
        "area_name": str(order.get("area_name", "")),
        "order_ts": order_ts,
        "event_epoch": epoch,
        "date": now.strftime("%Y-%m-%d"),
        "item_count": int(item_count),
        "queue_depth_at_arrival": queue_depth,
        "traffic_volume": order.get("traffic_volume"),
        "average_speed_kmh": order.get("average_speed_kmh"),
        "travel_time_index": order.get("travel_time_index"),
        "congestion_level": order.get("congestion_level"),
        "road_capacity_utilization": order.get("road_capacity_utilization"),
        "incident_reports": order.get("incident_reports"),
        "parking_usage": order.get("parking_usage"),
        "weather_conditions": weather,
        "roadwork": order.get("roadwork"),
        "rider_distance_km": float(rider_distance_km),
        "promised_minutes": 45.0,
        "source_system": "streamlit_simulator",
        "source_file": "interactive_order_form",
        "ingested_at_utc": ingested_at,
        "last_event_ts": order_ts,
        **prediction,
    }
    event = {
        "event_id": f"{order_id}:created",
        "event_ts": order_ts,
        "event_epoch": epoch,
        "store_id": str(store_id),
        "order_id": order_id,
        "event_type": "order_created",
        "item_count": int(item_count),
        "rider_distance_km": float(rider_distance_km),
        "promised_minutes": 45.0,
        "source_system": "streamlit_simulator",
        "source_file": "interactive_order_form",
        "queue_depth_at_arrival": queue_depth,
        "traffic_volume": order.get("traffic_volume"),
        "average_speed_kmh": order.get("average_speed_kmh"),
        "travel_time_index": order.get("travel_time_index"),
        "congestion_level": order.get("congestion_level"),
        "weather_conditions": weather,
        "ingested_at_utc": ingested_at,
    }
    database.insert_simulated_order(event, order_payload)
    return order_payload, prediction

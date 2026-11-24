"""Live POS order-event ingestion (CSV/JSON files, API-ready core).

The source dataset has no food orders, so the historical training layer is
still simulated. This module is the production seam: real POS event streams are
mapped onto the exact same feature contract used by training/inference, scored
by the trained models, and stored in SQLite with a full audit trail. Point
``read_pos_files`` at an API client to switch sources without touching
``src/features.py`` or the models.
"""

from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import database
from .config import (
    ACTIVE_WINDOW_SEC,
    GPS_FEATURES,
    POS_ARCHIVE_DIR,
    POS_INBOX_DIR,
    SAMPLE_POS_CSV,
    STORE_COORDS,
    STORE_ID_TO_AREA,
)
from .data_gen import aggregate_traffic, ensure_traffic_csv
from .inference import load_models, predict_frame

REQUIRED_COLUMNS = ["event_id", "event_ts", "store_id", "order_id", "event_type"]
ALLOWED_EVENTS = {
    "order_created",
    "prep_started",
    "prep_complete",
    "rider_assigned",
    "rider_arrived",
    "handed_over",
    "delivered",
    "cancelled",
}
OPTIONAL_COLUMNS = [
    "item_count",
    "rider_distance_km",
    "rider_lat",
    "rider_lon",
    "promised_minutes",
    "cancellation_reason",
    "source_system",
]

TRAFFIC_COLUMNS = [
    "traffic_volume",
    "average_speed_kmh",
    "travel_time_index",
    "congestion_level",
    "road_capacity_utilization",
    "incident_reports",
    "parking_usage",
    "weather_conditions",
    "roadwork",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    y = math.sin(dlon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def read_pos_files(directory: Path = POS_INBOX_DIR) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Read and validate POS event files. Returns (events, sources, errors)."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in {".csv", ".json"}
    )
    frames: list[pd.DataFrame] = []
    sources = [path.name for path in paths]
    errors: list[str] = []

    for path in paths:
        try:
            if path.suffix.lower() == ".csv":
                frame = pd.read_csv(path, dtype=str)
            else:
                payload = json.loads(path.read_text(encoding="utf-8"))
                records = payload if isinstance(payload, list) else payload.get("events", [])
                frame = pd.DataFrame(records, dtype=str)
        except Exception as exc:  # noqa: BLE001 - surface feed errors in the UI
            errors.append(f"{path.name}: could not parse ({exc})")
            continue

        missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
        if missing:
            errors.append(f"{path.name}: missing columns {missing}")
            continue
        frame = frame.copy()
        frame["_source_file"] = path.name
        frames.append(frame)

    if not frames:
        return pd.DataFrame(), sources, errors

    events = pd.concat(frames, ignore_index=True)
    for column in OPTIONAL_COLUMNS:
        if column not in events.columns:
            events[column] = np.nan

    events["event_type"] = events["event_type"].astype(str).str.strip().str.lower()
    events["store_id"] = events["store_id"].astype(str).str.strip().str.upper()
    events["order_id"] = events["order_id"].astype(str).str.strip()

    invalid_type = ~events["event_type"].isin(ALLOWED_EVENTS)
    if invalid_type.any():
        errors.append(
            f"dropped {int(invalid_type.sum())} rows with unknown event_type: "
            + ", ".join(sorted(events.loc[invalid_type, "event_type"].unique())[:5])
        )
        events = events[~invalid_type].copy()

    invalid_store = ~events["store_id"].isin(STORE_ID_TO_AREA)
    if invalid_store.any():
        errors.append(f"dropped {int(invalid_store.sum())} rows with unknown store_id")
        events = events[~invalid_store].copy()

    parsed = pd.to_datetime(events["event_ts"], errors="coerce")
    invalid_ts = parsed.isna()
    if invalid_ts.any():
        errors.append(f"dropped {int(invalid_ts.sum())} rows with invalid event_ts")
        events = events[~invalid_ts].copy()
        parsed = parsed[~invalid_ts]
    events["event_ts"] = parsed.dt.strftime("%Y-%m-%d %H:%M:%S")
    events["event_epoch"] = parsed.astype("int64") // 1_000_000_000

    numeric = ["item_count", "rider_distance_km", "rider_lat", "rider_lon", "promised_minutes"]
    for column in numeric:
        events[column] = pd.to_numeric(events[column], errors="coerce")

    before = len(events)
    events = events.drop_duplicates(subset="event_id", keep="first").reset_index(drop=True)
    if len(events) < before:
        errors.append(f"deduplicated {before - len(events)} repeated event_id rows")

    events["source_system"] = events["source_system"].fillna("POS_FILE")
    return events, sources, errors


def enrich_traffic(events: pd.DataFrame) -> pd.DataFrame:
    """Attach the real Bangalore area-day traffic snapshot to every event."""
    if events.empty:
        return events
    traffic = aggregate_traffic(ensure_traffic_csv())
    lookup = traffic.assign(
        date=traffic["Date"].dt.strftime("%Y-%m-%d"),
        area_name=traffic["Area Name"],
    )[
        ["date", "area_name"] + TRAFFIC_COLUMNS
    ].drop_duplicates(["date", "area_name"])

    out = events.copy()
    out["date"] = pd.to_datetime(out["event_ts"]).dt.strftime("%Y-%m-%d")
    out["area_name"] = out["store_id"].map(STORE_ID_TO_AREA)
    out = out.merge(lookup, on=["date", "area_name"], how="left")

    for column in TRAFFIC_COLUMNS:
        if column == "weather_conditions":
            out[column] = out[column].fillna("Clear")
        else:
            out[column] = pd.to_numeric(out[column], errors="coerce")
            fallback = float(out[column].median()) if out[column].notna().any() else 0.0
            out[column] = out[column].fillna(fallback)
    return out


def compute_queue_depths(events: pd.DataFrame) -> pd.DataFrame:
    """Count active POS orders per kitchen at the exact arrival second."""
    if events.empty:
        return events
    out = events.copy()
    out["queue_depth_at_arrival"] = np.nan
    arrivals = out[out["event_type"] == "order_created"]
    if arrivals.empty:
        out["queue_depth_at_arrival"] = out["queue_depth_at_arrival"].fillna(1)
        return out

    new_arrivals = arrivals[["store_id", "event_epoch"]].copy()
    for index, row in arrivals.iterrows():
        store = str(row["store_id"])
        epoch = int(row["event_epoch"])
        historical = database.query(
            """
            SELECT COUNT(*) AS n FROM order_events
            WHERE store_id = :store AND event_type = 'order_arrived'
              AND event_epoch > :start AND event_epoch <= :epoch
            """,
            {"store": store, "start": epoch - ACTIVE_WINDOW_SEC, "epoch": epoch},
        )["n"].iat[0]
        recent_new = new_arrivals[
            (new_arrivals["store_id"] == store)
            & (new_arrivals["event_epoch"] > epoch - ACTIVE_WINDOW_SEC)
            & (new_arrivals["event_epoch"] <= epoch)
        ]
        hour = int(pd.Timestamp(row["event_ts"]).hour)
        baseline = 2 if hour in (12, 13, 14, 19, 20, 21) else 1
        out.at[index, "queue_depth_at_arrival"] = int(historical + len(recent_new) + baseline)

    out["queue_depth_at_arrival"] = (
        pd.to_numeric(out["queue_depth_at_arrival"], errors="coerce").fillna(1).astype(int)
    )
    return out


def pos_gps_features(events: pd.DataFrame) -> pd.DataFrame:
    """Derive GPS features from rider coordinates in the POS stream.

    If too few orders carry coordinates, an empty frame is returned so
    inference uses the area-level traffic ETA fallback instead.
    """
    if events.empty or "rider_lat" not in events.columns:
        return pd.DataFrame()
    geo_events = events[events["rider_lat"].notna() & events["rider_lon"].notna()].copy()
    if geo_events.empty:
        return pd.DataFrame()

    records: list[dict] = []
    for order_id, group in geo_events.groupby("order_id", sort=False):
        group = group.sort_values("event_epoch")
        latitudes = group["rider_lat"].to_numpy(dtype=float)
        longitudes = group["rider_lon"].to_numpy(dtype=float)
        epochs = group["event_epoch"].to_numpy(dtype=float)
        store = str(group["store_id"].iat[0])
        lat0, lon0 = STORE_COORDS[STORE_ID_TO_AREA[store]]

        distances = np.array(
            [
                _haversine_km(latitudes[i - 1], longitudes[i - 1], latitudes[i], longitudes[i])
                for i in range(1, len(group))
            ]
        )
        durations = np.diff(epochs) / 60.0
        speeds = np.divide(
            distances, np.maximum(durations, 1 / 60.0), out=np.zeros_like(distances), where=durations > 0
        ) * 60.0
        recent_speed = float(np.mean(speeds[-3:])) if len(speeds) else 0.0
        distance_values = pd.to_numeric(group["rider_distance_km"], errors="coerce").dropna()
        trip_distance = float(distance_values.iloc[0]) if len(distance_values) else 3.0
        if len(group) > 1:
            bearings = np.array(
                [
                    _bearing_deg(latitudes[i - 1], longitudes[i - 1], latitudes[i], longitudes[i])
                    for i in range(1, len(group))
                ]
            )
            turns = np.abs(np.diff(bearings))
            heading_change = float(np.minimum(turns, 360.0 - turns).max()) if len(turns) else 0.0
        else:
            heading_change = 0.0

        records.append(
            {
                "order_id": order_id,
                "gps_recent_speed_kmh": round(recent_speed, 3),
                "gps_eta_from_speed_min": round(trip_distance / max(recent_speed, 3.0) * 60.0, 3),
                "gps_speed_std_kmh": round(float(np.std(speeds[-3:])) if len(speeds) else 0.0, 3),
                "gps_distance_to_store_km": round(
                    float(_haversine_km(latitudes[0], longitudes[0], lat0, lon0)), 3
                ),
                "gps_pings_last_5m": int(len(group)),
                "gps_heading_change_deg": round(heading_change, 2),
                "gps_dwell_ratio": round(float(np.mean(speeds < 5.0)) if len(speeds) else 0.0, 3),
            }
        )

    features = pd.DataFrame(records)
    orders_with_geo = events["order_id"].nunique()
    if orders_with_geo == 0 or len(features) / orders_with_geo < 0.5:
        return pd.DataFrame()
    return features


def _event_time(events: pd.DataFrame, order_ids: pd.Series, types: set[str]) -> pd.Series:
    """Return one timestamp per order for the first matching event type."""
    subset = events[events["event_type"].isin(types)]
    if subset.empty:
        return pd.Series(pd.NaT, index=order_ids.index)
    first = subset.groupby("order_id")["event_ts"].min()
    return order_ids.map(first)


def aggregate_orders(events: pd.DataFrame, gps_features: pd.DataFrame) -> pd.DataFrame:
    """Roll POS events up to one order-level feature/outcome row."""
    created = events[events["event_type"] == "order_created"]
    if created.empty:
        created = events.sort_values("event_epoch").groupby("order_id", as_index=False).head(1)
    base = created.drop_duplicates("order_id", keep="first").copy().reset_index(drop=True)

    def first_value(event_types: set[str], column: str) -> pd.Series:
        subset = events[events["event_type"].isin(event_types)]
        if subset.empty or column not in subset.columns:
            return pd.Series(np.nan, index=base.index)
        values = subset.sort_values("event_epoch").groupby("order_id")[column].first()
        return base["order_id"].map(values)

    ready_ts = _event_time(events, base["order_id"], {"prep_complete", "handed_over"})
    assigned_ts = _event_time(events, base["order_id"], {"rider_assigned"})
    arrived_ts = _event_time(events, base["order_id"], {"rider_arrived"})
    delivered_ts = _event_time(events, base["order_id"], {"delivered"})
    cancelled_ids = set(events.loc[events["event_type"] == "cancelled", "order_id"])

    def minutes(later: pd.Series, earlier: pd.Series) -> pd.Series:
        delta = pd.to_datetime(later) - pd.to_datetime(earlier)
        return delta.dt.total_seconds() / 60.0

    order_ts = pd.to_datetime(base["event_ts"])
    item_count = pd.to_numeric(first_value({"order_created"}, "item_count"), errors="coerce")
    item_count = item_count.fillna(first_value({"prep_started", "prep_complete"}, "item_count"))
    item_count = item_count.fillna(1).astype(int)
    distance = pd.to_numeric(first_value({"order_created", "rider_assigned"}, "rider_distance_km"), errors="coerce")
    distance = distance.fillna(3.0).clip(lower=0.5, upper=20.0)
    promised = pd.to_numeric(base.get("promised_minutes"), errors="coerce")
    if promised is None:
        promised = pd.Series(np.nan, index=base.index)
    hour = order_ts.dt.hour
    peak = hour.isin([12, 13, 14, 19, 20, 21]).astype(int)
    promised = promised.fillna(38.0 + 1.7 * item_count + 0.04 * base["congestion_level"] + 0.5 * peak)

    prep = minutes(ready_ts, order_ts).clip(lower=0.0)
    dispatch = minutes(assigned_ts, order_ts).clip(lower=0.0)
    rider_eta = minutes(arrived_ts, assigned_ts)
    rider_eta = rider_eta.fillna(minutes(arrived_ts, order_ts)).clip(lower=0.0)
    delivery = minutes(delivered_ts, order_ts).clip(lower=0.0)
    food_wait = np.maximum(0.0, minutes(ready_ts, arrived_ts))
    rider_wait = np.maximum(0.0, minutes(arrived_ts, ready_ts))
    cancelled = base["order_id"].isin(cancelled_ids).astype(int)

    frame = pd.DataFrame(
        {
            "order_id": base["order_id"].astype(str),
            "store_id": base["store_id"].astype(str),
            "area_name": base["store_id"].map(STORE_ID_TO_AREA),
            "order_ts": order_ts.dt.strftime("%Y-%m-%d %H:%M:%S"),
            "event_epoch": base["event_epoch"].astype(int),
            "date": order_ts.dt.strftime("%Y-%m-%d"),
            "item_count": item_count,
            "queue_depth_at_arrival": pd.to_numeric(base["queue_depth_at_arrival"], errors="coerce").fillna(1).astype(int),
            "traffic_volume": base["traffic_volume"],
            "average_speed_kmh": base["average_speed_kmh"],
            "travel_time_index": base["travel_time_index"],
            "congestion_level": base["congestion_level"],
            "road_capacity_utilization": base["road_capacity_utilization"],
            "incident_reports": base["incident_reports"],
            "parking_usage": base["parking_usage"],
            "weather_conditions": base["weather_conditions"],
            "roadwork": base["roadwork"],
            "rider_distance_km": distance,
            "prep_time_minutes": prep.round(2),
            "rider_eta_minutes": rider_eta.round(2),
            "dispatch_delay_actual_min": dispatch.round(2),
            "food_wait_for_rider_min": food_wait.round(2),
            "rider_wait_for_food_min": rider_wait.round(2),
            "promised_minutes": promised.round(2),
            "delivery_minutes": delivery.round(2),
            "on_time": (delivery <= promised).where(delivery.notna()).astype("Int64"),
            "cancelled": cancelled,
            "source_system": base["source_system"],
            "source_file": base["_source_file"],
            "last_event_ts": events.groupby("order_id")["event_ts"].max().reindex(base["order_id"]).to_numpy(),
        }
    )
    if not gps_features.empty:
        frame = frame.merge(gps_features, on="order_id", how="left", validate="one_to_one")
        for column in GPS_FEATURES:
            frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0.0)
    return frame


def ingest_pos_inbox(directory: Path = POS_INBOX_DIR, archive: bool = True) -> dict:
    """Validate, enrich, score and persist all POS files in the inbox."""
    started = _utc_now()
    events, sources, errors = read_pos_files(directory)
    summary = {
        "run_id": "POS-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S"),
        "started_at_utc": started,
        "source_files": ", ".join(sources),
        "files_read": len(sources),
        "events_seen": len(events),
        "events_inserted": 0,
        "orders_upserted": 0,
        "errors": errors,
        "orders": pd.DataFrame(),
    }
    if events.empty:
        database.insert_pos_data(
            pd.DataFrame(columns=database.POS_EVENT_COLUMNS),
            pd.DataFrame(columns=database.POS_ORDER_COLUMNS),
            {key: summary[key] for key in database.POS_LOG_COLUMNS},
        )
        return summary

    events = enrich_traffic(events)
    events = compute_queue_depths(events)
    gps_features = pos_gps_features(events)
    orders = aggregate_orders(events, gps_features)

    models = load_models()
    prediction = predict_frame(orders, models)
    # GPS telemetry cannot be trusted for a pending order with no coordinates;
    # keep the trained fallback ETA visible in the audit table.
    orders = pd.concat([orders.reset_index(drop=True), prediction.reset_index(drop=True)], axis=1)
    orders["ingested_at_utc"] = started
    events["ingested_at_utc"] = started

    result = database.insert_pos_data(
        events,
        orders,
        {key: summary[key] for key in database.POS_LOG_COLUMNS},
    )
    summary.update(result)
    summary["orders"] = orders

    if archive:
        POS_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        for source in sources:
            source_path = directory / source
            if source_path.exists():
                shutil.move(str(source_path), str(POS_ARCHIVE_DIR / f"{stamp}_{source}"))
    return summary


def write_sample_events(path: Path = SAMPLE_POS_CSV) -> Path:
    """Write a clearly labelled POS schema example (not real customer data)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        ("POS-EVT-0001", "2024-08-10 12:01:00", "BLR-03", "POS-1001", "order_created", 4, 3.4, "", "", 45, "", "DEMO_POS"),
        ("POS-EVT-0002", "2024-08-10 12:13:30", "BLR-03", "POS-1001", "prep_complete", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0003", "2024-08-10 12:14:00", "BLR-03", "POS-1001", "rider_assigned", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0004", "2024-08-10 12:20:30", "BLR-03", "POS-1001", "rider_arrived", "", "", 12.9800, 77.6440, "", "", "DEMO_POS"),
        ("POS-EVT-0005", "2024-08-10 12:28:00", "BLR-03", "POS-1001", "delivered", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0006", "2024-08-10 12:05:00", "BLR-06", "POS-1002", "order_created", 7, 2.1, "", "", 48, "", "DEMO_POS"),
        ("POS-EVT-0007", "2024-08-10 12:19:00", "BLR-06", "POS-1002", "prep_complete", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0008", "2024-08-10 12:19:20", "BLR-06", "POS-1002", "rider_assigned", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0009", "2024-08-10 12:24:00", "BLR-06", "POS-1002", "rider_arrived", "", "", 12.9755, 77.6210, "", "", "DEMO_POS"),
        ("POS-EVT-0010", "2024-08-10 12:33:00", "BLR-06", "POS-1002", "delivered", "", "", "", "", "", "", "DEMO_POS"),
        ("POS-EVT-0011", "2024-08-10 12:11:00", "BLR-01", "POS-1003", "order_created", 3, 5.2, "", "", 52, "", "DEMO_POS"),
        ("POS-EVT-0012", "2024-08-10 12:16:00", "BLR-01", "POS-1003", "cancelled", "", "", "", "", "", "customer_cancelled", "DEMO_POS"),
        ("POS-EVT-0013", "2024-08-10 12:20:00", "BLR-08", "POS-1004", "order_created", 2, 4.0, "", "", 40, "", "DEMO_POS"),
        ("POS-EVT-0014", "2024-08-10 12:24:00", "BLR-08", "POS-1004", "rider_assigned", "", "", 13.0200, 77.5600, "", "", "DEMO_POS"),
        ("POS-EVT-0015", "2024-08-10 12:29:00", "BLR-08", "POS-1004", "rider_arrived", "", "", 13.0190, 77.5580, "", "", "DEMO_POS"),
    ]
    columns = [
        "event_id", "event_ts", "store_id", "order_id", "event_type", "item_count",
        "rider_distance_km", "rider_lat", "rider_lon", "promised_minutes",
        "cancellation_reason", "source_system",
    ]
    pd.DataFrame(rows, columns=columns).to_csv(path, index=False)
    return path

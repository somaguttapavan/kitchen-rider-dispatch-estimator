"""Reusable order simulator controls and model response panel."""

from __future__ import annotations

import streamlit as st

from .app_data import load_pos_orders
from .simulation import place_simulated_order


def render_order_simulator(board, models, *, form_key: str, compact: bool = False) -> None:
    """Render an interactive form that predicts and stores a demo order."""
    stores = (
        board[["store_id", "area_name"]]
        .drop_duplicates()
        .sort_values("area_name")
    )
    store_labels = {
        str(row.store_id): f"{row.area_name} · {row.store_id}"
        for row in stores.itertuples(index=False)
    }
    store_ids = list(store_labels)

    with st.form(form_key, border=False):
        if compact:
            store_col, item_col = st.columns(2)
            with store_col:
                store_id = st.selectbox(
                    "Store", store_ids, format_func=store_labels.get, key=f"{form_key}_store"
                )
            with item_col:
                item_count = st.selectbox(
                    "Items in order", [1, 2, 3, 4, 5, 6, 8, 10], index=2, key=f"{form_key}_items"
                )
            traffic_col, weather_col = st.columns(2)
            with traffic_col:
                traffic_condition = st.selectbox(
                    "Traffic level", ["Light", "Moderate", "Heavy"], index=1,
                    key=f"{form_key}_traffic",
                )
            with weather_col:
                weather = st.selectbox(
                    "Weather", ["Clear", "Windy", "Overcast", "Fog", "Rain"],
                    key=f"{form_key}_weather",
                )
            rider_distance = 4.0
            risk = "p50"
        else:
            first, second = st.columns(2)
            with first:
                store_id = st.selectbox(
                    "Store", store_ids, format_func=store_labels.get, key=f"{form_key}_store"
                )
                item_count = st.slider(
                    "Items in order", 1, 14, 3, key=f"{form_key}_items"
                )
                rider_distance = st.slider(
                    "Rider distance to store (km)", 1.0, 14.0, 4.0, 0.5,
                    key=f"{form_key}_distance",
                )
            with second:
                traffic_condition = st.selectbox(
                    "Traffic condition", ["Light", "Moderate", "Heavy"], index=1,
                    key=f"{form_key}_traffic",
                )
                weather = st.selectbox(
                    "Weather", ["Clear", "Windy", "Overcast", "Fog", "Rain"],
                    key=f"{form_key}_weather",
                )
                risk_label = st.segmented_control(
                    "Prep estimate", ["Typical", "Allow extra time"],
                    default="Typical", key=f"{form_key}_risk",
                )
                risk = "p90" if risk_label == "Allow extra time" else "p50"

        submitted = st.form_submit_button(
            "Place order", type="primary", icon=":material/add_shopping_cart:", width="stretch"
        )

    if submitted:
        try:
            with st.spinner("Checking prep and rider timing…"):
                order, prediction = place_simulated_order(
                    board,
                    models,
                    store_id=store_id,
                    item_count=item_count,
                    traffic_condition=traffic_condition,
                    weather=weather,
                    rider_distance_km=rider_distance,
                    risk=risk,
                )
                load_pos_orders.clear()
                st.session_state["last_simulation"] = {
                    "order": order,
                    "prediction": prediction,
                    "risk": risk,
                }
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not place the simulated order: {exc}", title="Order not placed")

    result = st.session_state.get("last_simulation")
    if result:
        order = result["order"]
        prediction = result["prediction"]
        st.success(f"Order {order['order_id']} added to the kitchen queue.")
        with st.container(horizontal=True):
            st.metric("Typical prep time", f"{prediction['prep_p50_pred']:.1f} min", border=True)
            st.metric("Extra-time estimate", f"{prediction['prep_p90_pred']:.1f} min", border=True)
            st.metric(
                "Call rider in",
                f"{prediction['recommended_dispatch_min']:.1f} min",
                border=True,
            )
            st.metric("Rider travel time", f"{prediction['rider_eta_pred']:.1f} min", border=True)
        st.caption(
            f"Packing time reserved: {prediction['packing_buffer_min']:.1f} min · "
            f"food wait: {prediction['expected_food_wait_min']:.1f} min · "
            f"rider wait: {prediction['expected_rider_wait_min']:.1f} min"
        )

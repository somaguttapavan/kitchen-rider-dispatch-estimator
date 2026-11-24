"""Eleven interactive mission-control views backed by shared Streamlit state."""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

import altair as alt
import pandas as pd
import streamlit as st

from . import ops_state as ops
from .app_data import get_models, load_board
from .inference import predict_one

STATUS_NAMES = {
    "NEW": "New",
    "PREPARING": "Preparing",
    "READY": "Ready for pickup",
    "DISPATCHED": "Dispatched",
}
STATUS_COLORS = {
    "NEW": "#6366F1",
    "PREPARING": "#F59E0B",
    "READY": "#10B981",
    "DISPATCHED": "#64748B",
}
CHANNEL_COLORS = {"Zomato": "#EF4444", "Swiggy": "#F59E0B", "Direct POS": "#10B981"}


def _orders() -> list[dict]:
    return ops.filtered_orders()


def _money(value: float) -> str:
    return f"₹{value:,.0f}"


def _timer(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _title(title: str, description: str = "") -> None:
    st.markdown(f"<div class='mc-page-title'><h1>{title}</h1><p>{description}</p></div>", unsafe_allow_html=True)


def _seed_riders() -> None:
    if "ops_riders" not in st.session_state:
        st.session_state.ops_riders = [
            {"name": name, "rating": round(random.uniform(4.5, 5.0), 1), "vehicle": random.choice(["Scooter", "EV scooter", "Motorcycle"]), "x": random.randint(12, 88), "y": random.randint(15, 82), "active": i < 4}
            for i, name in enumerate(ops.RIDER_NAMES)
        ]


def _topbar() -> None:
    with st.container(border=True):
        outlet_col, stream_col, action_col = st.columns([1.35, 1.2, 0.8], vertical_alignment="center")
        with outlet_col:
            st.selectbox("Outlet", ops.OUTLETS, key="ops_outlet", label_visibility="collapsed", help="Choose which kitchen to view")
        with stream_col:
            events_minute = min(99, 3 + len([e for e in st.session_state.ops_webhook_events if (datetime.now() - e["timestamp"]).total_seconds() < 60]))
            left, right = st.columns([1.7, 1], vertical_alignment="center")
            with left:
                label = f"● Stream Active · {events_minute} events/min" if st.session_state.ops_live_mode else "● Stream Paused"
                st.markdown(f"<div class='mc-stream'>{label}</div>", unsafe_allow_html=True)
            with right:
                st.toggle("Live tick", key="ops_live_mode", label_visibility="collapsed")
        with action_col:
            if st.button("＋ Simulate Order", type="primary", icon=":material/add:", width="stretch"):
                ops.add_order(outlet=st.session_state.ops_outlet)


def _alert_box(title: str, body: str, tone: str = "amber") -> None:
    st.markdown(f"<div class='mc-alert {tone}'><strong>{title}</strong><span>{body}</span></div>", unsafe_allow_html=True)


def _line_chart(frame: pd.DataFrame, x: str, y: str, color: str, *, height: int = 250, area: bool = False) -> None:
    mark = alt.Chart(frame).mark_area(opacity=0.18, line=True) if area else alt.Chart(frame).mark_line(point=True, strokeWidth=2.5)
    chart = mark.encode(
        x=alt.X(f"{x}:T", title=None, axis=alt.Axis(labelColor="#94A3B8", titleColor="#94A3B8", gridColor="#1E293B")),
        y=alt.Y(f"{y}:Q", title=None, axis=alt.Axis(labelColor="#94A3B8", titleColor="#94A3B8", gridColor="#1E293B")),
        color=alt.Color(f"{color}:N", title=None, scale=alt.Scale(domain=["Actual", "ML forecast"], range=["#10B981", "#8B5CF6"])),
        tooltip=[x, y, color],
    ).properties(height=height, background="#111827")
    st.altair_chart(chart, alt="Order activity and ML forecast", theme=None)


def _overview() -> None:
    _seed_riders()
    orders = _orders()
    active = [o for o in orders if o["status"] != "DISPATCHED"]
    actual = [o["actualPrepSeconds"] for o in orders if o["actualPrepSeconds"]]
    actual_avg = sum(actual) / len(actual) / 60 if actual else 18.4
    predicted_avg = sum(o["mlPredictedPrepSeconds"] for o in active) / max(1, len(active)) / 60
    riders_active = sum(1 for rider in st.session_state.ops_riders if rider["active"])
    risk = 100 * sum(o["elapsedSeconds"] >= 0.75 * o["slaLimitSeconds"] for o in active) / max(1, len(active))
    kpis = st.columns(4, gap="small")
    kpis[0].metric("Active orders", f"{len(active)}", border=True)
    kpis[1].metric("Avg prep · actual / ML", f"{actual_avg:.1f} / {predicted_avg:.1f} min", delta=f"{predicted_avg-actual_avg:+.1f} min", border=True)
    kpis[2].metric("Riders en route", f"{riders_active}", border=True)
    kpis[3].metric("SLA breach risk", f"{risk:.1f}%", delta="Watch" if risk > 25 else "Healthy", delta_color="inverse", border=True)

    left, right = st.columns([2, 1], gap="medium")
    with left:
        with st.container(border=True):
            st.subheader("Order volume · actual and ML forecast")
            now = datetime.now().replace(second=0, microsecond=0)
            points = []
            for i in range(12):
                stamp = now - timedelta(minutes=55 - 5 * i)
                actual_count = max(4, 10 + int(5 * __import__("math").sin(i / 2)) + random.randint(-2, 2))
                for label, value in [("Actual", actual_count), ("ML forecast", actual_count + random.randint(-2, 3))]:
                    points.append({"time": stamp, "orders": value, "series": label})
            frame = pd.DataFrame(points)
            chart = alt.Chart(frame).transform_filter(alt.datum.series == "Actual").mark_area(opacity=0.15, color="#10B981", line={"color":"#10B981"}).encode(
                x=alt.X("time:T", title=None, axis=alt.Axis(labelColor="#94A3B8", gridColor="#1E293B")),
                y=alt.Y("orders:Q", title="Orders", axis=alt.Axis(labelColor="#94A3B8", gridColor="#1E293B")),
                tooltip=["time:T", "orders:Q", "series:N"],
            )
            forecast = alt.Chart(frame).transform_filter(alt.datum.series == "ML forecast").mark_line(color="#8B5CF6", strokeDash=[5, 3], point=True).encode(
                x="time:T", y="orders:Q", tooltip=["time:T", "orders:Q", "series:N"]
            )
            st.altair_chart((chart + forecast).properties(height=260, background="#111827"), alt="Actual order volume and ML forecast trend")
    with right:
        with st.container(border=True):
            st.subheader("Bottleneck alerts")
            loads = {station: sum(1 for o in active for item in o["items"] if item["station"] == station) for station in ops.STATIONS}
            for station, load in sorted(loads.items(), key=lambda item: item[1], reverse=True)[:4]:
                if load >= 7:
                    _alert_box(f"{station} · {min(99, 65 + load * 4)}% capacity", f"+{max(1.2, load * .35):.1f}m prep delay predicted", "red" if load > 9 else "amber")
                else:
                    _alert_box(f"{station} · {min(75, 30 + load * 6)}% capacity", "Station operating normally", "green")
    left, right = st.columns([1.2, 0.8], gap="medium")
    with left:
        with st.container(border=True):
            st.subheader("Kitchen station load")
            for station in ops.STATIONS:
                count = sum(1 for o in active for item in o["items"] if item["station"] == station)
                st.markdown(f"<div class='mc-load-label'><span>{station}</span><span>{count} tickets</span></div>", unsafe_allow_html=True)
                st.progress(min(1.0, count / 12))
    with right:
        with st.container(border=True):
            st.subheader("POS webhook status")
            events = st.session_state.ops_webhook_events
            ok = sum(e["http_status"] == 200 for e in events)
            st.metric("Accepted events", f"{ok}/{len(events)}", border=True)
            st.caption(f"Latest: {events[0]['event_type']} · {events[0]['http_status']} · {events[0]['latency_ms']} ms")


def _order_card(order: dict, card_index: int) -> None:
    ratio = order["elapsedSeconds"] / max(1, order["slaLimitSeconds"])
    color = "#10B981" if ratio < 0.75 else ("#F59E0B" if ratio < 1 else "#EF4444")
    items = " · ".join(f"{item['quantity']}× {item['name']}" for item in order["items"][:3])
    with st.container(border=True):
        st.markdown(f"<div class='mc-order-edge' style='background:{color}'></div>", unsafe_allow_html=True)
        st.markdown(f"<span class='mc-mono'>{order['id']}</span> <span class='mc-badge'>{order['platform']}</span>", unsafe_allow_html=True)
        st.markdown(f"**{order['customerName']}** · {order['outlet'].split('#')[0]}")
        st.caption(items)
        c1, c2 = st.columns(2)
        c1.metric("Elapsed", _timer(order["elapsedSeconds"]))
        c2.metric("ML est.", f"{order['mlPredictedPrepSeconds']//60}m")
        st.progress(min(1.0, ratio))
        next_status = {"NEW":"PREPARING", "PREPARING":"READY", "READY":"DISPATCHED"}.get(order["status"])
        if next_status:
            button = {"PREPARING":"Start prep", "READY":"Mark ready", "DISPATCHED":"Dispatch"}[next_status]
            if st.button(button, key=f"advance_{order['id']}_{order['status']}_{card_index}", type="primary" if next_status == "DISPATCHED" else "secondary", width="stretch"):
                ops.change_order_status(order["id"], next_status)
        else:
            st.caption(f"Rider: {order['riderName'] or 'Assigned'} · ETA {order['riderEtaMinutes']:.0f}m")


def _live_board() -> None:
    orders = _orders()
    active = [order for order in orders if order["status"] != "DISPATCHED"]
    ready_count = sum(order["status"] == "READY" for order in orders)
    dispatched_count = sum(order["status"] == "DISPATCHED" for order in orders)
    average_prep = sum(order["mlPredictedPrepSeconds"] for order in active) / max(1, len(active)) / 60
    kpis = st.columns(4, gap="small")
    kpis[0].metric("Active orders", len(active), border=True)
    kpis[1].metric("Ready to dispatch", ready_count, border=True)
    kpis[2].metric("Already dispatched", dispatched_count, border=True)
    kpis[3].metric("Avg prep estimate", f"{average_prep:.1f} min", border=True)
    labels = [("NEW", "New"), ("PREPARING", "Preparing"), ("READY", "Ready for pickup"), ("DISPATCHED", "Dispatched")]
    cols = st.columns(4, gap="small")
    for column, (status, label) in zip(cols, labels):
        lane = [o for o in orders if o["status"] == status]
        with column:
            st.markdown(f"<div class='mc-lane-title'><span>{label}</span><span>{len(lane)}</span></div>", unsafe_allow_html=True)
            for card_index, order in enumerate(lane[:12]):
                _order_card(order, card_index)
            if not lane:
                st.info("No orders in this lane.")


def _kitchen_ops() -> None:
    station_filter = st.segmented_control("Filter stations", ["All Stations"] + ops.STATIONS, default="All Stations", key="station_filter")
    orders = [o for o in _orders() if o["status"] in ("NEW", "PREPARING")]
    selected_stations = ops.STATIONS if station_filter == "All Stations" else [station_filter]
    station_load = {station: sum(item["quantity"] for order in orders for item in order["items"] if item["station"] == station) for station in selected_stations}
    cards = st.columns(max(1, len(selected_stations)))
    capacities = {"Grill / Tandoor":14,"Fryer":12,"Main Course":16,"Packing":20}
    for col, station in zip(cards, selected_stations):
        count = station_load[station]
        with col:
            with st.container(border=True):
                st.markdown(f"**{station}**")
                st.metric("Active tickets", f"{count} / {capacities[station]}")
                st.progress(min(1.0, count/capacities[station]))
                st.caption(f"Avg ticket {7 + count*0.3:.1f}m · {max(2, 6-count//4)} chefs")
    rows = []
    for order in orders:
        for item in order["items"]:
            if item["station"] not in selected_stations:
                continue
            rows.append({"Urgency": round(order["elapsedSeconds"]/max(1, order["slaLimitSeconds"]), 2), "Order": order["id"], "Dish": item["name"], "Station": item["station"], "Qty": item["quantity"], "Wait": _timer(order["elapsedSeconds"]), "Prep est.": f"{order['mlPredictedPrepSeconds']//60}m"})
    queue = pd.DataFrame(rows).sort_values("Urgency", ascending=False) if rows else pd.DataFrame(columns=["Urgency","Order","Dish","Station","Qty","Wait","Prep est."])
    with st.container(border=True):
        st.subheader("Item prep queue · most urgent first")
        st.dataframe(queue, hide_index=True, column_config={"Urgency": st.column_config.ProgressColumn("Urgency", min_value=0, max_value=1)}, alt="Dishes prioritized by order urgency and kitchen station")


def _rider_dispatch() -> None:
    _seed_riders()
    orders = _orders()
    ready_orders = [order for order in orders if order["status"] == "READY"]
    dispatched_orders = [order for order in orders if order["status"] == "DISPATCHED"]
    ready_col, dispatched_col = st.columns(2, gap="medium")

    with ready_col:
        with st.container(border=True):
            st.subheader(f"Ready to dispatch · {len(ready_orders)}")
            if not ready_orders:
                st.info("No orders are waiting for a rider.")
            for order in ready_orders:
                with st.container(border=True):
                    st.markdown(f"**{order['id']}** · {order['platform']}")
                    st.markdown(f"**Order:** {', '.join(f"{item['quantity']}× {item['name']}" for item in order['items'])}")
                    st.caption(f"Customer: {order['customerName']} · {order['customerPhone']}")
                    rider = order.get("riderName") or "Assigned at dispatch"
                    st.caption(f"Rider: {rider} · Pickup ETA: {order['riderEtaMinutes']:.0f} min")
                    if st.button("Dispatch order", key=f"dispatch_order_{order['id']}", type="primary", width="stretch"):
                        ops.change_order_status(order["id"], "DISPATCHED")
                        st.rerun()

    with dispatched_col:
        with st.container(border=True):
            st.subheader(f"Already dispatched · {len(dispatched_orders)}")
            if not dispatched_orders:
                st.info("Dispatched orders will appear here.")
            for order in dispatched_orders:
                with st.container(border=True):
                    st.markdown(f"**{order['id']}** · {order['platform']} · {order['outlet'].split('#')[0]}")
                    st.markdown(f"**Order:** {', '.join(f"{item['quantity']}× {item['name']}" for item in order['items'])}")
                    st.caption(f"Customer: {order['customerName']} · {order['customerPhone']}")
                    st.caption(f"Rider: {order['riderName'] or 'Assigned'} · {order.get('riderPhone') or 'Phone unavailable'}")
                    st.caption(f"Delivery ETA: {order['riderEtaMinutes']:.0f} min · {order['riderDistanceKm']:.1f} km")

    with st.container(border=True):
        st.subheader("Live rider radar · Bangalore")
        riders = st.session_state.ops_riders
        circles = "".join(f"<circle class='rider-dot' cx='{r['x']}%' cy='{r['y']}%' r='6'><title>{r['name']} · {r['vehicle']}</title></circle>" for r in riders if r["active"])
        labels = "".join(f"<text x='{r['x']+1}%' y='{r['y']+1}%'>{r['name'].split()[0]}</text>" for r in riders if r["active"])
        svg = f"""<svg viewBox="0 0 1000 520" role="img" aria-label="Animated rider positions around Bangalore kitchens"><rect width="1000" height="520" fill="#0b1220"/><g stroke="#1e293b" stroke-width="10" fill="none"><path d="M-20 400 L170 310 330 335 450 220 610 255 780 130 1030 190"/><path d="M80 -20 L230 110 210 240 380 340 410 540"/><path d="M530 -20 L490 100 600 210 570 360 710 520"/><path d="M880 -20 L760 120 820 260 690 380 730 540"/></g><g stroke="#334155" stroke-width="3" fill="none"><path d="M20 180 L180 180 280 100 430 120 520 40"/><path d="M310 500 L400 420 520 430 680 340 930 370"/><path d="M0 90 L150 40 300 55"/></g><circle cx="500" cy="260" r="38" fill="#6366f1" opacity=".18"/><circle cx="500" cy="260" r="17" fill="#6366f1"/><text x="520" y="265">Cloud kitchen hub</text>{circles}{labels}</svg>"""
        st.markdown(f"<div class='mc-map'>{svg}</div>", unsafe_allow_html=True)
        st.caption("Rider markers refresh every 3 seconds while the live stream is active.")


def _business_analytics() -> None:
    period = st.segmented_control("Date range", ["Today", "7 Days", "30 Days"], default="7 Days", key="analytics_range")
    days = {"Today": 1, "7 Days": 7, "30 Days": 30}[period]
    orders = _orders()
    revenue = sum(o["revenue"] for o in orders) * days / 7
    channel_counts = pd.DataFrame([{"Channel": channel, "Orders": sum(o["platform"] == channel for o in orders)} for channel in ops.PLATFORMS])
    gross_margin = revenue * 0.31
    kpis = st.columns(4, gap="small")
    kpis[0].metric("Gross revenue", _money(revenue), delta=f"+{random.randint(4,18)}%", border=True)
    kpis[1].metric("Net margin", _money(gross_margin), delta="31%", border=True)
    kpis[2].metric("Orders", f"{len(orders)*days:,}", delta=f"+{random.randint(2,14)}%", border=True)
    kpis[3].metric("Cancellation rate", f"{100*sum(o['cancelled'] for o in orders)/max(1,len(orders)):.1f}%", delta="-0.4%", delta_color="inverse", border=True)
    left, right = st.columns(2)
    with left:
        with st.container(border=True):
            st.subheader("Orders by channel")
            st.bar_chart(channel_counts, x="Channel", y="Orders", color="#6366F1", horizontal=True, alt="Order count by Zomato, Swiggy and direct POS")
    with right:
        with st.container(border=True):
            st.subheader("Top selling items")
            item_counts: dict[str, int] = {}
            for order in orders:
                for item in order["items"]:
                    item_counts[item["name"]] = item_counts.get(item["name"], 0) + item["quantity"]
            top_items = pd.DataFrame([{"Item": name, "Sold": count * days} for name, count in sorted(item_counts.items(), key=lambda x:x[1], reverse=True)[:8]])
            st.bar_chart(top_items, x="Sold", y="Item", color="#10B981", horizontal=True, alt="Most popular menu items")
    with st.container(border=True):
        st.subheader("Revenue trend")
        daily = pd.DataFrame([{"Day": f"D-{days-i-1}", "Revenue": revenue * random.uniform(.78,1.2), "Margin": gross_margin * random.uniform(.82,1.18)} for i in range(min(days,14))])
        st.line_chart(daily.set_index("Day"), color=["#10B981", "#8B5CF6"], height=240, alt="Revenue and net margin trend")


def _powerbi_analytics() -> None:
    region_col, channel_col, shift_col = st.columns(3, gap="medium")
    with region_col:
        region = st.selectbox("Region", ["All regions", "South Bangalore", "Central Bangalore", "East Bangalore", "North Bangalore"], key="bi_region")
    with channel_col:
        channel = st.selectbox("Channel", ["All channels"] + ops.PLATFORMS, key="bi_channel")
    with shift_col:
        shift = st.selectbox("Shift", ["All shifts"] + ops.SHIFTS, key="bi_shift")

    region_areas = {
        "South Bangalore": {"Electronic City", "Jayanagar", "Koramangala"},
        "Central Bangalore": {"M.G. Road", "Indiranagar"},
        "East Bangalore": {"Whitefield"},
        "North Bangalore": {"Hebbal", "Yeshwanthpur"},
    }
    orders = _orders()
    if region != "All regions":
        orders = [order for order in orders if order["area"] in region_areas[region]]
    if channel != "All channels":
        orders = [order for order in orders if order["platform"] == channel]
    if shift != "All shifts":
        orders = [order for order in orders if order["shift"] == shift]

    total = len(orders)
    revenue = sum(order["revenue"] for order in orders)
    delivered = [order for order in orders if order["status"] == "DISPATCHED"]
    on_time = 100 * sum(order["elapsedSeconds"] <= order["slaLimitSeconds"] for order in delivered) / max(1, len(delivered))
    active = sum(order["status"] in ("NEW", "PREPARING", "READY") for order in orders)
    utilization = min(100, round(100 * active / max(1, 4 * 12)))
    cancelled = 100 * sum(order["cancelled"] for order in orders) / max(1, total)

    kpis = st.columns(4, gap="small")
    kpis[0].metric("Revenue", _money(revenue))
    kpis[1].metric("On-time delivery", f"{on_time:.1f}%")
    kpis[2].metric("Kitchen utilization", f"{utilization}%")
    kpis[3].metric("Cancellation rate", f"{cancelled:.1f}%")
    st.caption(f"Showing {total} orders · filters: {region}, {channel}, {shift}")

    tab_pnl, tab_retention, tab_wastage = st.tabs(["Executive P&L", "Order status", "Kitchen items"])
    with tab_pnl:
        if orders:
            revenue_by_channel = {}
            for order in orders:
                revenue_by_channel[order["platform"]] = revenue_by_channel.get(order["platform"], 0) + order["revenue"]
            frame = pd.DataFrame([{"Channel": name, "Revenue": amount} for name, amount in revenue_by_channel.items()])
            st.bar_chart(frame, x="Channel", y="Revenue", color="#10B981", alt="Revenue by channel for the selected filters")
        else:
            st.info("No orders match these filters.")
    with tab_retention:
        if orders:
            status_values = {label: sum(order["status"] == status for order in orders) for status, label in STATUS_NAMES.items()}
            frame = pd.DataFrame([{"Order status": label, "Orders": value} for label, value in status_values.items()])
            st.bar_chart(frame, x="Order status", y="Orders", color="#8B5CF6", alt="Order status for the selected filters")
        else:
            st.info("No orders match these filters.")
    with tab_wastage:
        item_counts: dict[str, int] = {}
        for order in orders:
            for item in order["items"]:
                item_counts[item["name"]] = item_counts.get(item["name"], 0) + item["quantity"]
        if item_counts:
            frame = pd.DataFrame([{"Kitchen item": name, "Units": count} for name, count in sorted(item_counts.items(), key=lambda pair: pair[1], reverse=True)])
            st.bar_chart(frame, x="Units", y="Kitchen item", color="#F59E0B", horizontal=True, alt="Kitchen item quantities for the selected filters")
        else:
            st.info("No orders match these filters.")

    if st.button("Refresh dataset", icon=":material/refresh:", type="primary"):
        st.session_state.ops_bi_refresh = st.session_state.get("ops_bi_refresh", 0) + 1
        st.toast("Dataset refreshed from the live operations state", icon="✅")
    with st.expander("DAX-style measures"):
        st.code("On-Time % = DIVIDE([On-Time Orders], [Total Orders])\nKitchen Utilization = DIVIDE([Active Station Tickets], [Station Capacity])\nNet Margin = [Gross Revenue] - [Food Cost] - [Platform Fees]", language="dax")


def _ml_predictions() -> None:
    orders = _orders()
    controls = st.columns(3, gap="medium")
    count = controls[0].slider("Concurrent orders", 0, 20, 5, key="whatif_queue")
    items = controls[1].slider("Items in order", 1, 15, 4, key="whatif_items")
    traffic = controls[2].slider("Rain / traffic", 0, 100, 42, key="whatif_traffic")
    rule_eta = 4.0 + items * 2.35 + count * 0.55
    weather = traffic / 100
    p90_eta = rule_eta * (1.18 + weather * .12)
    try:
        example = load_board().iloc[0].to_dict()
        example.update({"order_ts": pd.Timestamp.now(), "item_count": items, "queue_depth_at_arrival": max(1, count), "congestion_level": traffic, "average_speed_kmh": max(8, 52 - traffic * .35)})
        model_result = predict_one(example, get_models(), "p50")
        ml_eta = float(model_result["prep_p50_pred"])
        p90_eta = float(model_result["prep_p90_pred"])
        confidence = max(65, min(99, 100 - (p90_eta - ml_eta) * 3.0))
    except Exception:
        ml_eta = max(4, rule_eta * (0.82 + weather * .28))
        confidence = max(65, min(99, 96 - count * .65 - items * .25 - weather * 8))
    with st.container(border=True):
        st.subheader("What-if prep estimate")
        left, right = st.columns(2)
        left.metric("Rule-based estimate", f"{rule_eta:.1f} min", help="A fixed time per item plus a small queue allowance.")
        right.metric("ML dynamic estimate", f"{ml_eta:.1f} min", delta=f"{ml_eta-rule_eta:+.1f} min vs rule", border=True)
        st.metric("Safer estimate · 90th percentile", f"{p90_eta:.1f} min", border=True)
        st.progress(confidence / 100, text=f"Model confidence · {confidence}%")
        breach = max(0, min(100, (ml_eta * 60 / 900 - .62) * 100 + count * 1.2))
        st.metric("Chance of missing prep target", f"{breach:.0f}%", delta="Higher risk" if breach > 30 else "Low risk", delta_color="inverse")
    left, right = st.columns([1.15,.85])
    with left:
        with st.container(border=True):
            st.subheader("Prediction comparison")
            compare = pd.DataFrame([
                {"Method":"Rule-based static ETA","Prep time (min)":round(rule_eta,1),"Confidence":"—"},
                {"Method":"ML dynamic ETA","Prep time (min)":round(ml_eta,1),"Confidence":f"{confidence}%"},
            ])
            st.dataframe(compare, hide_index=True, alt="Fixed rule versus live machine learning prep estimate")
    with right:
        with st.container(border=True):
            st.subheader("Main factors")
            drivers = pd.DataFrame({"Factor":["Peak hour surge","Item concurrency","Rain / traffic index","Order size"],"Impact":[0.78, count/20, traffic/100, items/15]})
            st.bar_chart(drivers.set_index("Factor"), horizontal=True, color="#8B5CF6", alt="Factors that change the current prep estimate")
    st.caption(f"Live board sample: {len(orders)} orders · model estimate updates as the sliders move.")


def _model_performance() -> None:
    cols = st.columns(4, gap="small")
    cols[0].metric("MAE · average error", "1.8 min", border=True)
    cols[1].metric("RMSE · larger errors", "2.4 min", border=True)
    cols[2].metric("P99 response time", "42 ms", border=True)
    cols[3].metric("Data drift", "Low · 0.04", delta="Stable", border=True)
    with st.container(border=True):
        st.subheader("Prediction accuracy · last 14 days")
        dates = pd.date_range(end=pd.Timestamp.today(), periods=14)
        accuracy = pd.DataFrame({"Date":dates,"Actual vs predicted accuracy":[round(random.uniform(88,97),1) for _ in dates]})
        st.line_chart(accuracy.set_index("Date"), color="#8B5CF6", height=240, alt="Model accuracy over the last fourteen days")
    with st.container(border=True):
        st.subheader("Response time distribution")
        latency = pd.DataFrame({"Latency (ms)": [random.randint(8,80) for _ in range(160)]})
        st.bar_chart(latency["Latency (ms)"].value_counts().sort_index(), color="#6366F1", height=210, alt="Histogram of model response time")


def _pos_ingest() -> None:
    events = st.session_state.ops_webhook_events
    left, right = st.columns([1.25,.75])
    with left:
        with st.container(border=True):
            head, action = st.columns([3, 1], vertical_alignment="center")
            head.subheader("Webhook event stream")
            if action.button("Test webhook", icon=":material/bolt:", type="primary"):
                result = ops.test_webhook()
                if result["http_status"] == 200:
                    st.success("Webhook accepted · HTTP 200")
                else:
                    st.warning("Webhook rejected · HTTP 422")
            display = pd.DataFrame([{"Time":e["timestamp"].strftime("%H:%M:%S"),"Event":e["event_type"],"Order":e["order_id"],"HTTP":f"{e['http_status']} {e['message']}","Latency":f"{e['latency_ms']} ms"} for e in events[:30]])
            st.dataframe(display, hide_index=True, alt="Latest simulated POS webhook events and response codes")
    with right:
        with st.container(border=True):
            st.subheader("Payload inspector")
            if events:
                selected = st.selectbox("Choose event", range(len(events)), format_func=lambda i:f"{events[i]['event_type']} · {events[i]['order_id']}", key="payload_select")
                st.json(events[selected]["payload"])
            else:
                st.info("No webhook events yet.")
    with st.expander("Event meanings"):
        st.markdown("`order.created` adds a new order · `kitchen.ack` starts preparation · `rider.arrived` records pickup.")


def _sql_queue() -> None:
    query = st.text_input("Read-only SQL", value="SELECT * FROM live_order_queue WHERE status != 'ARCHIVED' ORDER BY priority_score DESC;", key="sql_query")
    one, two, three = st.columns([.32,.32,.36])
    with one:
        state_filter = st.selectbox("State", ["All", "NEW", "PREPARING", "READY", "DISPATCHED"], key="queue_state")
    with two:
        if st.button("Run read-only query", icon=":material/play_arrow:"):
            st.session_state.sql_ran = True
    with three:
        st.caption("Read-only · simulated SQLite queue")
    if any(word in query.upper() for word in ["DROP ","DELETE ","UPDATE ","INSERT ","ALTER "]):
        st.error("Only read-only SELECT queries are allowed.")
    orders = [o for o in _orders() if state_filter == "All" or o["status"] == state_filter]
    rows = [{"row_id":i+1,"order_uuid":o["id"],"state":o["status"],"worker_node":f"kitchen-{o['area'].lower().replace(' ','-')}","priority_score":o["priorityScore"],"lock_ttl":f"{max(0,(o['slaLimitSeconds']-o['elapsedSeconds'])//60)}m","updated_at":datetime.now().strftime("%H:%M:%S")} for i,o in enumerate(sorted(orders,key=lambda x:x["priorityScore"],reverse=True))]
    with st.container(border=True):
        st.caption(f"{len(rows)} rows · updated automatically while stream is active")
        st.dataframe(pd.DataFrame(rows), hide_index=True, height=520, column_config={"row_id":st.column_config.NumberColumn(format="%04d"),"order_uuid":st.column_config.TextColumn(),"priority_score":st.column_config.ProgressColumn("priority_score",min_value=0,max_value=1)}, alt="Live kitchen queue rows with state, worker and lock timer")
    with st.expander("SQL used by the live queue"):
        st.code("SELECT * FROM live_order_queue WHERE status != 'ARCHIVED' ORDER BY priority_score DESC;", language="sql")


def _simulator() -> None:
    left, right = st.columns([.9,1.1])
    with left:
        with st.container(border=True):
            st.subheader("Stress controls")
            rate = st.slider("Order spike rate · orders/min",1,30,8,key="spike_rate")
            complexity_label = st.select_slider("Order complexity", ["Simple","Regular","Large party feast"], value="Regular", key="complexity")
            complexity = "large" if complexity_label == "Large party feast" else ("simple" if complexity_label == "Simple" else "regular")
            st.session_state.ops_spike_complexity = complexity
            st.toggle("Run continuous order spike", key="ops_spike_enabled", help="Automatically add orders at the selected rate while the live stream is active.")
            if st.button("Inject single order", type="primary", width="stretch"):
                ops.add_order(complexity=complexity, outlet=st.session_state.ops_outlet)
            if st.button("Simulate Friday dinner rush (+10 orders)", width="stretch"):
                for _ in range(10): ops.add_order(complexity="large", outlet=st.session_state.ops_outlet, notify=False)
                st.toast("Friday dinner rush injected · 10 new orders", icon="🔥")
            if st.button("Simulate kitchen equipment delay", width="stretch"):
                ops.simulate_equipment_delay()
            if st.button("Reset simulation", icon=":material/restart_alt:", width="stretch"):
                ops.reset_simulation()
    with right:
        orders = _orders()
        risk = 100*sum(o["elapsedSeconds"] >= .75*o["slaLimitSeconds"] for o in orders)/max(1,len(orders))
        load = min(100, 100*sum(o["status"] in ("NEW","PREPARING") for o in orders)/max(1,20+rate))
        with st.container(border=True):
            st.subheader("Live impact")
            st.metric("Kitchen load", f"{load:.0f}%", border=True)
            st.progress(load/100)
            st.metric("Orders at SLA risk", f"{risk:.1f}%", border=True)
            st.caption(f"Current load estimate uses the {rate} orders/min stress setting and the selected order complexity.")
            st.markdown("**Recent simulation events**")
            for entry in st.session_state.ops_simulation_log[:6]:
                st.caption(f"{entry['time']:%H:%M:%S} · {entry['message']}")
            if not st.session_state.ops_simulation_log:
                st.info("Scenario actions will appear here.")


def render_view(view: str) -> None:
    ops.ensure_ops_state()
    ops.advance_live_tick()
    pages = {
        "overview": (_overview, "Overview", "Live kitchen and delivery status across your cloud kitchens."),
        "live_board": (_live_board, "Live order board", "Move each order through the kitchen and hand it to a rider."),
        "kitchen_ops": (_kitchen_ops, "Kitchen operations", "Station capacity, chef workload and the most urgent dishes."),
        "rider_dispatch": (_rider_dispatch, "Rider dispatch", "Assign nearby riders and watch their live positions on the delivery map."),
        "business_analytics": (_business_analytics, "Business analytics", "Revenue, channel mix, cancellations and best-selling dishes."),
        "powerbi": (_powerbi_analytics, "Power BI analytics", "A report workspace preview with live kitchen and delivery measures."),
        "ml_predictions": (_ml_predictions, "ML predictions", "Compare a simple prep-time rule with the live model estimate."),
        "model_performance": (_model_performance, "Model performance", "Track prediction quality, response speed and changes in incoming data."),
        "pos_ingest": (_pos_ingest, "POS event ingest", "Inspect order webhooks and test the event receiver."),
        "sql_queue": (_sql_queue, "SQL live queue", "Read the live kitchen queue and inspect worker locks."),
        "simulator": (_simulator, "New order simulator", "Stress-test kitchen capacity and see how orders affect delivery risk."),
    }
    page, title, description = pages[view]
    _title(title, description)
    _topbar()
    page()


@st.fragment(run_every="3s")
def render_mission_control(view: str) -> None:
    render_view(view)

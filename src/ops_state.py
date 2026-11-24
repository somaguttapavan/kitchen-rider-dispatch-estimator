"""Shared real-time operations state for the Streamlit mission-control UI."""

from __future__ import annotations

from datetime import datetime, timedelta
import random
import time
from uuid import uuid4

import streamlit as st

OUTLETS = [
    "All Cloud Kitchens",
    "Electronic City Hub #01",
    "Indiranagar Express #02",
    "Koramangala Central #03",
    "Hebbal Kitchen #04",
    "Jayanagar Kitchen #05",
    "M.G. Road Kitchen #06",
    "Whitefield Kitchen #07",
    "Yeshwanthpur Kitchen #08",
]
OUTLET_TO_AREA = {
    "Electronic City Hub #01": "Electronic City",
    "Hebbal Kitchen #04": "Hebbal",
    "Indiranagar Express #02": "Indiranagar",
    "Jayanagar Kitchen #05": "Jayanagar",
    "Koramangala Central #03": "Koramangala",
    "M.G. Road Kitchen #06": "M.G. Road",
    "Whitefield Kitchen #07": "Whitefield",
    "Yeshwanthpur Kitchen #08": "Yeshwanthpur",
}
AREAS = list(OUTLET_TO_AREA.values())
PLATFORMS = ["Zomato", "Swiggy", "Direct POS"]
STATIONS = ["Grill / Tandoor", "Fryer", "Main Course", "Packing"]
RIDER_NAMES = ["Aarav N.", "Meera S.", "Kabir R.", "Isha K.", "Dev M.", "Anaya P."]
RIDER_PHONES = {
    "Aarav N.": "+91 90000 10001",
    "Meera S.": "+91 90000 10002",
    "Kabir R.": "+91 90000 10003",
    "Isha K.": "+91 90000 10004",
    "Dev M.": "+91 90000 10005",
    "Anaya P.": "+91 90000 10006",
}
SHIFTS = ["Lunch", "Dinner", "Late night"]
ITEMS = [
    ("Paneer tikka", "Grill / Tandoor", 230),
    ("Chicken biryani", "Main Course", 310),
    ("Masala dosa", "Grill / Tandoor", 170),
    ("Crispy fries", "Fryer", 120),
    ("Butter naan", "Grill / Tandoor", 55),
    ("Dal makhani", "Main Course", 220),
    ("Veg burger", "Fryer", 185),
    ("Gulab jamun", "Packing", 90),
    ("Chicken wings", "Fryer", 260),
    ("Packaging & cutlery", "Packing", 15),
]


def _new_order(index: int, *, status: str | None = None, complexity: str = "regular") -> dict:
    rng = random.Random(time.time_ns() + index * 97)
    count = rng.randint(2, 5) if complexity != "large" else rng.randint(5, 9)
    choices = rng.sample(ITEMS, min(count, len(ITEMS)))
    order_id = f"KP-{datetime.now():%H%M}-{uuid4().hex[:8].upper()}"
    area = rng.choice(AREAS)
    outlet = next((name for name, value in OUTLET_TO_AREA.items() if value == area), OUTLETS[1])
    elapsed = rng.randint(25, 360)
    prep = rng.randint(360, 1050) + count * 38
    selected_status = status or rng.choices(
        ["NEW", "PREPARING", "READY", "DISPATCHED"], [0.18, 0.55, 0.17, 0.10]
    )[0]
    rider = rng.choice(RIDER_NAMES) if selected_status in ("READY", "DISPATCHED") else ""
    if selected_status == "READY" and rng.random() < 0.45:
        rider = ""
    items = [
        {"name": name, "station": station, "quantity": rng.randint(1, 2), "price": price}
        for name, station, price in choices
    ]
    return {
        "id": order_id,
        "customerName": rng.choice(["Priya S.", "Rahul M.", "Sana K.", "Arjun R.", "Neha P.", "Vikram D.", "Kavya N."]),
        "customerPhone": f"+91 98800 {rng.randint(10000, 99999)}",
        "outlet": outlet,
        "shift": rng.choice(SHIFTS),
        "area": area,
        "platform": rng.choice(PLATFORMS),
        "items": items,
        "status": selected_status,
        "elapsedSeconds": elapsed,
        "actualPrepSeconds": None,
        "mlPredictedPrepSeconds": prep,
        "slaLimitSeconds": rng.randint(780, 1260),
        "riderName": rider,
        "riderPhone": RIDER_PHONES.get(rider, "") if rider else "",
        "riderEtaMinutes": round(rng.uniform(3.5, 18), 1),
        "riderDistanceKm": round(rng.uniform(0.8, 7.5), 1),
        "riderRating": round(rng.uniform(4.2, 5.0), 1),
        "vehicle": rng.choice(["Scooter", "Motorcycle", "EV scooter"]),
        "confidence": rng.randint(82, 98),
        "priorityScore": round(rng.uniform(0.35, 0.98), 2),
        "createdAt": datetime.now() - timedelta(seconds=elapsed),
        "complexity": complexity,
        "revenue": sum(item["price"] * item["quantity"] for item in items),
        "cancelled": rng.random() < 0.025,
    }


def _webhook(event_type: str, order: dict, *, code: int = 200, message: str = "accepted") -> dict:
    now = datetime.now()
    payload = {
        "event_id": f"evt_{uuid4().hex[:12]}",
        "event": event_type,
        "occurred_at": now.isoformat(timespec="seconds"),
        "order_id": order["id"],
        "outlet": order["outlet"],
        "platform": order["platform"],
        "items": order["items"],
        "status": order["status"],
    }
    return {
        "event_id": payload["event_id"],
        "event_type": event_type,
        "order_id": order["id"],
        "timestamp": now,
        "http_status": code,
        "message": message,
        "latency_ms": random.randint(8, 64),
        "payload": payload,
    }


def ensure_ops_state() -> None:
    if "ops_orders" not in st.session_state:
        orders = []
        for idx, status in enumerate(
            ["NEW", "PREPARING", "PREPARING", "PREPARING", "READY", "DISPATCHED"]
            + [None] * 12
        ):
            orders.append(_new_order(idx, status=status))
        st.session_state.ops_orders = orders

    # Repair duplicate IDs already present in an active Streamlit session.
    # IDs are also used to target status changes, so each order must be unique.
    seen_ids = set()
    for order in st.session_state.ops_orders:
        order_id = str(order.get("id", ""))
        if not order_id or order_id in seen_ids:
            order_id = f"KP-{datetime.now():%H%M}-{uuid4().hex[:8].upper()}"
            while order_id in seen_ids:
                order_id = f"KP-{datetime.now():%H%M}-{uuid4().hex[:8].upper()}"
            order["id"] = order_id
        seen_ids.add(order_id)
        order.setdefault("customerPhone", f"+91 98800 {sum(ord(ch) for ch in order_id) % 90000 + 10000}")
        order.setdefault("shift", SHIFTS[sum(ord(ch) for ch in order_id) % len(SHIFTS)])
        rider_name = order.get("riderName", "")
        order.setdefault("riderPhone", RIDER_PHONES.get(rider_name, "") if rider_name else "")

    st.session_state.setdefault("ops_live_mode", True)
    st.session_state.setdefault("ops_outlet", OUTLETS[0])
    st.session_state.setdefault("ops_tick_no", 0)
    st.session_state.setdefault("ops_last_tick", 0.0)
    st.session_state.setdefault("ops_next_id", len(st.session_state.ops_orders) + 1)
    st.session_state.setdefault("ops_simulation_log", [])
    st.session_state.setdefault("ops_webhook_events", [
        _webhook("order.created", st.session_state.ops_orders[0]),
        _webhook("kitchen.ack", st.session_state.ops_orders[1]),
        _webhook("rider.arrived", st.session_state.ops_orders[4]),
    ])
    st.session_state.setdefault("ops_toast", None)


def filtered_orders() -> list[dict]:
    ensure_ops_state()
    selected = st.session_state.ops_outlet
    if selected == "All Cloud Kitchens":
        return list(st.session_state.ops_orders)
    area = OUTLET_TO_AREA.get(selected)
    return [order for order in st.session_state.ops_orders if order["area"] == area]


def log_webhook(event_type: str, order: dict, *, code: int = 200, message: str = "accepted") -> None:
    ensure_ops_state()
    events = [_webhook(event_type, order, code=code, message=message)] + list(st.session_state.ops_webhook_events)
    st.session_state.ops_webhook_events = events[:100]


def advance_live_tick() -> None:
    """Advance timers and simulate one state transition every three seconds."""
    ensure_ops_state()
    now = time.time()
    if not st.session_state.ops_live_mode or now - float(st.session_state.ops_last_tick) < 2.7:
        return
    st.session_state.ops_last_tick = now
    st.session_state.ops_tick_no += 1
    if st.session_state.get("ops_spike_enabled", False):
        rate = max(1, int(st.session_state.get("spike_rate", 8)))
        expected_orders = rate / 20.0
        count = int(expected_orders) + int(random.random() < expected_orders % 1)
        for _ in range(count):
            add_order(
                complexity=st.session_state.get("ops_spike_complexity", "regular"),
                outlet=st.session_state.ops_outlet,
                notify=False,
            )
    orders = list(st.session_state.ops_orders)
    for order in orders:
        if order["status"] != "DISPATCHED":
            order["elapsedSeconds"] += 3
    changed = None
    candidates = [o for o in orders if o["status"] in ("NEW", "PREPARING", "READY")]
    if candidates:
        order = random.choice(candidates)
        roll = random.random()
        if order["status"] == "NEW" and roll < 0.28:
            order["status"] = "PREPARING"
            changed = (order, "kitchen.ack")
        elif order["status"] == "PREPARING" and (
            order["elapsedSeconds"] >= order["mlPredictedPrepSeconds"] or roll < 0.12
        ):
            order["status"] = "READY"
            order["actualPrepSeconds"] = order["elapsedSeconds"]
            changed = (order, "kitchen.ready")
    st.session_state.ops_orders = orders
    if changed:
        log_webhook(changed[1], changed[0])
    elif st.session_state.ops_tick_no % 3 == 0 and orders:
        log_webhook("order.updated", random.choice(orders))
    riders = list(st.session_state.get("ops_riders", []))
    for rider in riders:
        rider["x"] = min(94, max(6, rider["x"] + random.uniform(-2.5, 2.5)))
        rider["y"] = min(88, max(10, rider["y"] + random.uniform(-2.5, 2.5)))
    st.session_state.ops_riders = riders


def add_order(*, complexity: str = "regular", outlet: str | None = None, notify: bool = True) -> dict:
    ensure_ops_state()
    index = int(st.session_state.ops_next_id)
    st.session_state.ops_next_id = index + 1
    order = _new_order(index, status="NEW", complexity=complexity)
    if outlet and outlet != "All Cloud Kitchens":
        order["outlet"] = outlet
        order["area"] = OUTLET_TO_AREA.get(outlet, order["area"])
    st.session_state.ops_orders = [order] + list(st.session_state.ops_orders)
    log_webhook("order.created", order)
    st.session_state.ops_toast = f"{order['id']} added to the live board"
    if notify:
        st.toast(st.session_state.ops_toast, icon="✅")
    return order


def change_order_status(order_id: str, new_status: str) -> None:
    ensure_ops_state()
    for order in st.session_state.ops_orders:
        if order["id"] == order_id:
            order["status"] = new_status
            if new_status in ("READY", "DISPATCHED") and not order["riderName"]:
                order["riderName"] = random.choice(RIDER_NAMES)
            if new_status == "DISPATCHED":
                order["riderPhone"] = RIDER_PHONES.get(order["riderName"], "")
                order["riderEtaMinutes"] = round(random.uniform(2.0, 7.5), 1)
            event_type = {
                "PREPARING": "kitchen.ack",
                "READY": "kitchen.ready",
                "DISPATCHED": "rider.assigned",
            }.get(new_status, "order.updated")
            log_webhook(event_type, order)
            st.toast(f"{order_id} moved to {new_status.title()}", icon="✅")
            return


def assign_nearest_rider(order_id: str) -> None:
    ensure_ops_state()
    for order in st.session_state.ops_orders:
        if order["id"] == order_id:
            order["riderName"] = random.choice(RIDER_NAMES)
            order["riderPhone"] = RIDER_PHONES.get(order["riderName"], "")
            order["riderEtaMinutes"] = round(random.uniform(2.0, 7.5), 1)
            log_webhook("rider.assigned", order)
            st.toast(f"{order['riderName']} assigned to {order_id}", icon="🛵")
            return


def test_webhook() -> dict:
    order = add_order(complexity="regular")
    if random.random() < 0.16:
        event = _webhook("order.created", order, code=422, message="invalid item payload")
    else:
        event = _webhook("order.created", order, code=200, message="accepted")
    st.session_state.ops_webhook_events = [event] + list(st.session_state.ops_webhook_events[1:99])
    return event


def simulate_equipment_delay(station: str = "Grill / Tandoor") -> None:
    ensure_ops_state()
    impacted = [o for o in st.session_state.ops_orders if o["status"] in ("NEW", "PREPARING")]
    for order in impacted:
        if any(item["station"] == station for item in order["items"]):
            order["mlPredictedPrepSeconds"] += random.randint(120, 270)
    record = {
        "time": datetime.now(),
        "message": f"{station} equipment delay simulated; {len(impacted)} active tickets rechecked.",
    }
    st.session_state.ops_simulation_log = [record] + list(st.session_state.ops_simulation_log)[:19]
    st.toast("Station delay added to prep estimates", icon="⚠️")


def reset_simulation() -> None:
    for key in list(st.session_state.keys()):
        if key.startswith("ops_"):
            del st.session_state[key]
    ensure_ops_state()
    st.toast("Simulation reset", icon="🔄")

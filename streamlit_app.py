"""KitchenPulse OS Streamlit mission-control entrypoint."""

from __future__ import annotations

import streamlit as st

st.set_page_config(
    page_title="KitchenPulse OS · Mission Control",
    page_icon=":material/monitor_heart:",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      [data-testid="stAppViewContainer"] { background:#090D16; }
      [data-testid="stMainBlockContainer"] { max-width:1800px; padding:4.25rem 1.4rem 2rem !important; }
      [data-testid="stHeader"] { background:rgba(9,13,22,.92); }
      [data-testid="stSidebar"] { background:#0d1422; border-right:1px solid #1e293b; }
      [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] { color:#cbd5e1; }
      [data-testid="stSidebarNav"] a { border-radius:9px; margin:2px 7px; }
      [data-testid="stSidebarNav"] a[aria-current="page"] { background:#1e293b; color:#fff; border-left:3px solid #6366f1; }
      .kp-brand { padding:.3rem .2rem 1rem; border-bottom:1px solid #1e293b; margin-bottom:.8rem; }
      .kp-brand strong { display:block;color:#f8fafc;font-size:1.15rem;letter-spacing:-.03em; }
      .kp-brand span { color:#64748b;font-size:.72rem;letter-spacing:.12em;text-transform:uppercase; }
      .mc-page-title { margin:.15rem 0 1rem; }
      .mc-page-title h1 { color:#f8fafc;font-size:1.65rem;margin:0 0 .15rem;letter-spacing:-.03em; }
      .mc-page-title p { color:#94a3b8;margin:0;font-size:.88rem; }
      .mc-stream { color:#10b981;background:#052e24;border:1px solid #065f46;padding:.45rem .7rem;border-radius:999px;font-size:.78rem;font-weight:700;white-space:nowrap; }
      .mc-alert { border:1px solid #334155;border-left:3px solid #f59e0b;border-radius:9px;background:#0b1220;padding:.65rem .75rem;margin:.5rem 0;display:flex;flex-direction:column;gap:.18rem; }
      .mc-alert span { color:#94a3b8;font-size:.78rem; }
      .mc-alert.red { border-left-color:#ef4444; }
      .mc-alert.green { border-left-color:#10b981; }
      .mc-lane-title { display:flex;justify-content:space-between;color:#cbd5e1;background:#0b1220;border:1px solid #1e293b;padding:.6rem .7rem;border-radius:9px;margin-bottom:.7rem;font-weight:700; }
      .mc-mono, code, pre { font-family:'JetBrains Mono','Cascadia Code',monospace !important; }
      .mc-badge { display:inline-block;color:#c4b5fd;background:#2e1065;border:1px solid #5b21b6;border-radius:99px;padding:.13rem .45rem;font-size:.67rem; }
      .mc-load-label {display:flex;justify-content:space-between;color:#cbd5e1;font-size:.8rem;margin:.55rem 0 .25rem;}
      .mc-map { height:380px;overflow:hidden;border:1px solid #1e293b;border-radius:12px;background:#0b1220; }
      .mc-map svg { width:100%;height:100%; }
      .mc-map text { fill:#94a3b8;font:16px sans-serif; }
      .mc-map .rider-dot { fill:#10b981;stroke:#d1fae5;stroke-width:3;filter:drop-shadow(0 0 8px #10b981);animation:riderPulse 1.8s ease-in-out infinite; }
      @keyframes riderPulse { 50% { opacity:.5; r:9; } }
      div[data-testid="stVerticalBlockBorderWrapper"] { background:#111827;border-color:#1e293b;border-radius:12px; }
      div[data-testid="stMetric"] { background:#0b1220;border:1px solid #1e293b;border-radius:10px;padding:.6rem .75rem; }
      div[data-testid="stMetricLabel"] { color:#94a3b8; }
      div[data-testid="stMetricValue"] { color:#f8fafc; }
      [data-testid="stDataFrame"] { border:1px solid #1e293b;border-radius:9px; }
      button[kind="primary"] { background:#4f46e5;border-color:#4f46e5; }
      button[kind="primary"]:hover { background:#6366f1;border-color:#6366f1; }
      hr { border-color:#1e293b; }
      @media(max-width:750px) { [data-testid="stMainBlockContainer"] {padding:3.7rem .6rem 1.5rem !important;} }
    </style>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown("<div class='kp-brand'><strong>◈ KitchenPulse OS</strong><span>Mission control</span></div>", unsafe_allow_html=True)

nav = st.navigation(
    {
        "LIVE OPERATIONS": [
            st.Page("app_pages/01_home.py", title="Overview", icon=":material/dashboard:"),
            st.Page("app_pages/02_live_board.py", title="Live Order Board", icon=":material/view_kanban:"),
            st.Page("app_pages/09_kitchen_operations.py", title="Kitchen Operations", icon=":material/soup_kitchen:"),
            st.Page("app_pages/10_rider_dispatch.py", title="Rider Dispatch", icon=":material/moped:"),
        ],
        "INTELLIGENCE & ML": [
            st.Page("app_pages/11_business_analytics.py", title="Business Analytics", icon=":material/analytics:"),
            st.Page("app_pages/05_powerbi_export.py", title="Power BI Analytics", icon=":material/bar_chart:"),
            st.Page("app_pages/03_model_insights.py", title="ML Predictions", icon=":material/model_training:"),
            st.Page("app_pages/07_monitoring.py", title="Model Performance", icon=":material/monitoring:"),
        ],
        "DATA & DEVELOPER": [
            st.Page("app_pages/06_pos_ingest.py", title="POS Event Ingest", icon=":material/receipt_long:"),
            st.Page("app_pages/04_sql_queue.py", title="SQL Live Queue", icon=":material/database:"),
            st.Page("app_pages/08_order_simulator.py", title="New Order Simulator", icon=":material/add_shopping_cart:"),
        ],
    },
    position="sidebar",
)
nav.run()

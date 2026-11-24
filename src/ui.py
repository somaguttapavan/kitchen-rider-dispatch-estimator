"""Shared visual language for the FoodFlow Streamlit pages."""

from __future__ import annotations

from html import escape

import streamlit as st


def render_page_header(title: str, subtitle: str, eyebrow: str = "FOOD DELIVERY INTELLIGENCE") -> None:
    """Render the navy title band used across the operational dashboard."""
    st.markdown(
        f"""
        <section class="fd-hero">
          <div class="fd-hero-copy">
            <div class="fd-eyebrow">{escape(eyebrow)}</div>
            <h1>{escape(title)}</h1>
            <p>{escape(subtitle)}</p>
          </div>
          <div class="fd-hero-status"><span></span> Bangalore operations</div>
        </section>
        """,
        unsafe_allow_html=True,
    )

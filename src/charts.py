"""Reusable Altair time-series charts with readable date axes."""

from __future__ import annotations

import altair as alt
import pandas as pd


def time_series_chart(
    frame: pd.DataFrame,
    columns: list[str],
    height: int = 280,
    area: bool = False,
) -> alt.Chart:
    """Melt the given columns into a long-form time-series chart."""
    long = frame.melt(
        id_vars="date", value_vars=columns, var_name="metric", value_name="value"
    )
    long["date"] = pd.to_datetime(long["date"])
    base = alt.Chart(long).encode(
        x=alt.X("date:T", title="Date"),
        y=alt.Y("value:Q", title="Value"),
        color=alt.Color("metric:N", title=None),
        tooltip=[
            alt.Tooltip("date:T", title="Date", format="%Y-%m-%d"),
            "metric:N",
            alt.Tooltip("value:Q", title="Value", format=".2f"),
        ],
    )
    mark = base.mark_area(opacity=0.35, line=True) if area else base.mark_line()
    return mark.properties(height=height)

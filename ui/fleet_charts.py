"""Fleet trend charts: one line per battery, colour fixed by the battery's position
in the fleet (colour follows the entity, never its rank)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional

import plotly.graph_objects as go

from core.battery_store import Fleet, FlightRecord
from ui.charts import apply_layout
from ui.theme import TEXT_MUTED

# Dark-mode categorical slots, fixed order. Past 8 batteries the rest share a neutral grey.
FLEET_COLORS = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263")
OVERFLOW_COLOR = TEXT_MUTED


def battery_color(fleet: Fleet, name: str) -> str:
    index = fleet.names.index(name) if name in fleet.names else len(FLEET_COLORS)
    return FLEET_COLORS[index] if index < len(FLEET_COLORS) else OVERFLOW_COLOR


def _trend(fleet: Fleet, title: str, y_title: str, value: Callable[[FlightRecord], Optional[float]],
           fmt: str) -> Optional[go.Figure]:
    fig = go.Figure()
    for name in fleet.names:
        points = [(f.date, value(f)) for f in fleet.flights_of(name)]
        points = [(d, v) for d, v in points if v is not None]
        if not points:
            continue
        dates, values = zip(*points)
        fig.add_trace(go.Scatter(
            x=list(dates), y=list(values), name=name, mode="lines+markers",
            line=dict(color=battery_color(fleet, name), width=2), marker=dict(size=8),
            hovertemplate=f"{name}<br>%{{x|%d/%m/%Y %H:%M}}<br>%{{y:{fmt}}}<extra></extra>",
        ))
    if not fig.data:
        return None
    fig.update_xaxes(title_text="Date du vol", tickformat="%d/%m/%y")
    dates = sorted({d[:10] for trace in fig.data for d in trace.x})
    if len(dates) == 1:  # single day: give the axis a readable span instead of millisecond ticks
        day = datetime.fromisoformat(dates[0])
        fig.update_xaxes(range=[day - timedelta(days=3), day + timedelta(days=4)])
    fig.update_yaxes(title_text=y_title)
    fig = apply_layout(fig, title, height=360)
    fig.update_layout(hovermode="closest")
    return fig


def rint_trend(fleet: Fleet) -> Optional[go.Figure]:
    return _trend(fleet, "Résistance interne par vol", "mΩ par cellule", lambda f: f.rint_mohm_cell, ".1f")


def sag_trend(fleet: Fleet) -> Optional[go.Figure]:
    return _trend(fleet, "Indice de sag par vol (chute sur les coups de gaz)", "Chute de tension (%)",
                  lambda f: f.sag_pct, ".1f")


def min_voltage_trend(fleet: Fleet) -> Optional[go.Figure]:
    return _trend(fleet, "Tension minimale sous charge par vol", "V par cellule",
                  lambda f: f.v_min_load / f.cells if f.cells else None, ".2f")

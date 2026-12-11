"""Overlay charts for the two-flight comparison: flight A in blue, flight B in
orange (fixed categorical slots), one y-axis per panel."""

from __future__ import annotations

from typing import Optional

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.signal_proc import to_db
from pipeline import AnalysisResult
from ui.charts import MAX_FREQ_HZ, apply_layout
from ui.theme import SERIES, TEXT_MUTED

A_COLOR, B_COLOR = SERIES[0], SERIES[1]
AXES = (("roll", "Roll"), ("pitch", "Pitch"))


def _spectrum_trace(result: AnalysisResult, key: str, name: str, color: str, show: bool) -> Optional[go.Scatter]:
    spectrum = result.signals.spectrum
    if spectrum is None or key not in spectrum.psd:
        return None
    sel = spectrum.freqs <= MAX_FREQ_HZ
    return go.Scatter(x=spectrum.freqs[sel], y=to_db(spectrum.psd[key][sel]), name=name, legendgroup=name,
                      showlegend=show, line=dict(color=color, width=1.6), hovertemplate="%{y:.1f} dB")


def spectrum_overlay(a: AnalysisResult, b: AnalysisResult, prefix: str, title: str) -> Optional[go.Figure]:
    fig = make_subplots(rows=1, cols=2, subplot_titles=[label for _, label in AXES], shared_yaxes=True,
                        horizontal_spacing=0.05)
    for col, (axis, _) in enumerate(AXES, start=1):
        for result, name, color in ((a, "Vol A", A_COLOR), (b, "Vol B", B_COLOR)):
            trace = _spectrum_trace(result, f"{prefix}_{axis}", name, color, col == 1)
            if trace is not None:
                fig.add_trace(trace, row=1, col=col)
    if not fig.data:
        return None
    fig.update_xaxes(title_text="Fréquence (Hz)")
    fig.update_yaxes(title_text="Densité spectrale (dB)", row=1, col=1)
    return apply_layout(fig, title, height=400)


def step_overlay(a: AnalysisResult, b: AnalysisResult) -> Optional[go.Figure]:
    fig = make_subplots(rows=1, cols=2, subplot_titles=[label for _, label in AXES], shared_yaxes=True,
                        horizontal_spacing=0.05)
    for col, (axis, _) in enumerate(AXES, start=1):
        fig.add_hline(y=1.0, line=dict(color=TEXT_MUTED, dash="dot", width=1), row=1, col=col)
        for result, name, color in ((a, "Vol A", A_COLOR), (b, "Vol B", B_COLOR)):
            step = result.signals.steps.get(axis)
            if step is not None:
                fig.add_trace(go.Scatter(x=step.time_ms, y=step.response, name=name, legendgroup=name,
                                         showlegend=col == 1, line=dict(color=color, width=2),
                                         hovertemplate=f"{name} %{{y:.2f}}<extra></extra>"), row=1, col=col)
    if not fig.data:
        return None
    fig.update_xaxes(title_text="Temps (ms)", range=[0, 250])
    fig.update_yaxes(title_text="Réponse (1 = consigne)", row=1, col=1)
    return apply_layout(fig, "Step Response : vol A vs vol B", height=380)


def voltage_overlay(a: AnalysisResult, b: AnalysisResult) -> Optional[go.Figure]:
    fig = go.Figure()
    for result, name, color in ((a, "Vol A", A_COLOR), (b, "Vol B", B_COLOR)):
        bat = result.signals.battery
        if bat is not None and bat.cells:
            fig.add_trace(go.Scatter(x=bat.time_s, y=np.asarray(bat.voltage) / bat.cells, name=name,
                                     line=dict(color=color, width=1.5),
                                     hovertemplate=f"{name} %{{x:.1f}} s • %{{y:.2f}} V/cell<extra></extra>"))
    if not fig.data:
        return None
    fig.update_xaxes(title_text="Temps (s)")
    fig.update_yaxes(title_text="V par cellule")
    return apply_layout(fig, "Tension par cellule : vol A vs vol B", height=360)

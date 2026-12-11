"""Charts for the complementary analyses: flight phases, motors, stick-snap
oscillations, RC link and safety. One y-axis per panel; phase colours are fixed
per phase everywhere (ribbon, bars)."""

from __future__ import annotations

from typing import Optional

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.anomalies import CELL_CRIT_V, CELL_WARN_V, AnomalyReport
from core.link import LinkReport
from core.motor_health import CurrentVoltage, MotorHealth
from core.oscillations import BOUNCE_WARN_PCT, OscillationReport
from core.phases import CRUISE, DESCENT, GROUND, HOVER, MANEUVER, PHASE_LABELS, PUNCH, PhaseReport, PhaseStats
from ui.charts import apply_layout
from ui.theme import SERIES, STATUS_CRITICAL, STATUS_WARNING, TEXT, TEXT_MUTED

PHASE_COLORS = {HOVER: "#00a888", CRUISE: "#338ced", PUNCH: "#e76624", DESCENT: "#e24d8b",
                MANEUVER: "#9887ef", GROUND: "#5b6675"}
AXIS_COLORS = {"roll": SERIES[0], "pitch": SERIES[1]}
AXIS_FR = {"roll": "Roll", "pitch": "Pitch"}


def _phase_colorscale() -> list:
    scale = []
    for code in range(len(PHASE_LABELS)):
        color = PHASE_COLORS[code]
        scale += [[code / len(PHASE_LABELS), color], [(code + 1) / len(PHASE_LABELS), color]]
    return scale


# --------------------------------------------------------------------------- phases

def phase_timeline(report: PhaseReport) -> go.Figure:
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.14, 0.43, 0.43])
    names = np.array(PHASE_LABELS)[report.labels_ds.astype(int)]
    fig.add_trace(go.Heatmap(
        x=report.time_s, y=[""], z=[report.labels_ds], zmin=-0.5, zmax=len(PHASE_LABELS) - 0.5,  # code k -> middle of band k
        colorscale=_phase_colorscale(), showscale=False, customdata=[names],
        hovertemplate="%{x:.1f} s • %{customdata}<extra></extra>"), row=1, col=1)
    present = sorted(set(int(x) for x in report.labels_ds), key=lambda c: (c == GROUND, c))
    for code in present:  # legend entries for the ribbon colours
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=PHASE_LABELS[code],
                                 marker=dict(size=10, symbol="square", color=PHASE_COLORS[code])), row=1, col=1)
    fig.add_trace(go.Scatter(x=report.time_s, y=report.throttle_ds, name="Gaz (%)", showlegend=False,
                             line=dict(color=TEXT_MUTED, width=1.3), hovertemplate="Gaz %{y:.0f} %<extra></extra>"),
                  row=2, col=1)
    fig.add_trace(go.Scatter(x=report.time_s, y=report.rate_ds, name="Rotation (°/s)", showlegend=False,
                             line=dict(color=SERIES[0], width=1.1), hovertemplate="%{y:.0f} °/s<extra></extra>"),
                  row=3, col=1)
    fig.update_yaxes(title_text="Phase", row=1, col=1, showticklabels=False)
    fig.update_yaxes(title_text="Gaz (%)", row=2, col=1)
    fig.update_yaxes(title_text="Rotation (°/s)", row=3, col=1)
    fig.update_xaxes(title_text="Temps (s)", row=3, col=1)
    fig = apply_layout(fig, "Cartographie des zones de vol", height=520)
    fig.update_layout(hovermode="closest")
    return fig


def phase_bars(stats: tuple[PhaseStats, ...], attr: str, title: str, y_title: str, fmt: str = ".2f") -> Optional[go.Figure]:
    rows = [(s, getattr(s, attr)) for s in stats if s.phase != GROUND and getattr(s, attr) is not None]
    if not rows:
        return None
    fig = go.Figure(go.Bar(
        x=[s.label for s, _ in rows], y=[v for _, v in rows],
        marker=dict(color=[PHASE_COLORS[s.phase] for s, _ in rows], cornerradius=4),
        text=[f"{v:{fmt}}" for _, v in rows], textposition="outside", textfont=dict(color=TEXT),
        hovertemplate="%{x}<br>%{y:" + fmt + "}<extra></extra>"))
    fig.update_yaxes(title_text=y_title)
    fig = apply_layout(fig, title, height=340)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig


# --------------------------------------------------------------------------- motors

def motor_distribution(health: MotorHealth) -> go.Figure:
    fig = go.Figure()
    for m, values in enumerate(health.distribution):
        flagged = m in health.recovery_saturating
        fig.add_trace(go.Box(y=values, name=f"Moteur {m + 1}", boxpoints=False,
                             marker_color=STATUS_CRITICAL if flagged else SERIES[0], line=dict(width=1.4)))
    fig.add_hline(y=98, line=dict(color=TEXT_MUTED, dash="dot", width=1), annotation_text="saturation (98 %)",
                  annotation_font=dict(size=10, color=TEXT_MUTED))
    fig.update_yaxes(title_text="Commande moteur (%)", range=[0, 105])
    fig = apply_layout(fig, "Répartition des commandes moteurs en vol", height=360)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig


def current_voltage(cv: CurrentVoltage) -> go.Figure:
    fig = go.Figure(go.Scattergl(
        x=cv.current_ds, y=cv.voltage_ds, mode="markers", marker=dict(size=4, color=SERIES[0], opacity=0.45),
        hovertemplate="%{x:.1f} A • %{y:.2f} V<extra></extra>", name="Échantillons"))
    xs = np.linspace(float(np.min(cv.current_ds)), float(np.max(cv.current_ds)), 20)
    intercept = float(np.median(cv.voltage_ds + cv.current_ds * cv.rint_mohm / 1000.0))
    fig.add_trace(go.Scatter(x=xs, y=intercept - xs * cv.rint_mohm / 1000.0, mode="lines", name="Pente = R interne",
                             line=dict(color=SERIES[1], width=2), hoverinfo="skip"))
    fig.update_xaxes(title_text="Courant (A)")
    fig.update_yaxes(title_text="Tension (V)")
    fig = apply_layout(fig, f"Courant vs tension (r = {cv.correlation:.2f}, R ≈ {cv.rint_mohm:.0f} mΩ)", height=360)
    fig.update_layout(hovermode="closest")
    return fig


# --------------------------------------------------------------------------- oscillations

def snap_bounces(osc: OscillationReport) -> Optional[go.Figure]:
    fig = go.Figure()
    for axis in ("roll", "pitch"):
        events = [e for e in osc.events if e.axis == axis and e.kind == "arret" and e.bounce_pct is not None]
        if events:
            fig.add_trace(go.Scatter(
                x=[e.time_s for e in events], y=[e.bounce_pct for e in events], mode="markers", name=AXIS_FR[axis],
                marker=dict(size=9, color=AXIS_COLORS[axis], line=dict(width=1.5, color="#0b0f14")),
                customdata=[e.peak_dps for e in events],
                hovertemplate=AXIS_FR[axis] + " %{x:.1f} s<br>rebond %{y:.0f} % après %{customdata:.0f} °/s<extra></extra>"))
    if not fig.data:
        return None
    fig.add_hline(y=BOUNCE_WARN_PCT, line=dict(color=STATUS_WARNING, dash="dot", width=1),
                  annotation_text=f"seuil {BOUNCE_WARN_PCT:.0f} %", annotation_font=dict(size=10, color=TEXT_MUTED))
    fig.update_xaxes(title_text="Temps (s)")
    fig.update_yaxes(title_text="Rebond (% de la vitesse du mouvement)", rangemode="tozero")
    fig = apply_layout(fig, "Rebond après chaque coup de stick relâché", height=360)
    fig.update_layout(hovermode="closest")
    return fig


def propwash_events(osc: OscillationReport) -> Optional[go.Figure]:
    if not osc.propwash:
        return None
    fig = go.Figure(go.Bar(
        x=[f"{p.time_s:.0f} s" for p in osc.propwash], y=[p.rms for p in osc.propwash],
        marker=dict(color=PHASE_COLORS[DESCENT], cornerradius=4),
        text=[f"{p.freq_hz:.0f} Hz" for p in osc.propwash], textposition="outside", textfont=dict(color=TEXT),
        hovertemplate="Remise de gaz à %{x}<br>%{y:.1f} °/s RMS • %{text}<extra></extra>"))
    fig.update_xaxes(title_text="Remise de gaz après coupure")
    fig.update_yaxes(title_text="Oscillation 20-75 Hz (°/s RMS)")
    fig = apply_layout(fig, "Propwash : intensité et fréquence à chaque remise de gaz", height=340)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig


# --------------------------------------------------------------------------- link & safety

def link_timeline(link: LinkReport) -> go.Figure:
    rows = list(link.series) + (["distance"] if link.distance_m is not None else [])
    fig = make_subplots(rows=len(rows), cols=1, shared_xaxes=True, vertical_spacing=0.06)
    for r, item in enumerate(rows, start=1):
        if item == "distance":
            fig.add_trace(go.Scatter(x=link.time_s, y=link.distance_m, name="Distance (m)", showlegend=False,
                                     line=dict(color=SERIES[2], width=1.4), hovertemplate="%{y:.0f} m<extra></extra>"),
                          row=r, col=1)
            fig.update_yaxes(title_text="Distance (m)", row=r, col=1)
            continue
        fig.add_trace(go.Scatter(x=link.time_s, y=item.values, name=item.label, showlegend=False,
                                 line=dict(color=SERIES[0] if r == 1 else SERIES[1], width=1.4),
                                 hovertemplate=f"{item.label} %{{y:.0f}} {item.unit}<extra></extra>"), row=r, col=1)
        if item.warn is not None:
            fig.add_hline(y=item.warn, line=dict(color=STATUS_WARNING, dash="dot", width=1), row=r, col=1)
        fig.update_yaxes(title_text=f"{item.label} ({item.unit})", row=r, col=1)
    for drop in link.drops:
        fig.add_vrect(x0=drop.start_s, x1=drop.start_s + max(drop.duration_s, 0.15), fillcolor=STATUS_CRITICAL,
                      opacity=0.18, line_width=0)
    fig.update_xaxes(title_text="Temps (s)", row=len(rows), col=1)
    fig = apply_layout(fig, f"Santé du lien radio ({link.source})", height=200 * max(len(rows), 1) + 100)
    fig.update_layout(showlegend=False)
    return fig


def link_vs_distance(link: LinkReport) -> Optional[go.Figure]:
    primary = link.primary()
    if primary is None or link.distance_m is None:
        return None
    fig = go.Figure(go.Scattergl(x=link.distance_m, y=primary.values, mode="markers",
                                 marker=dict(size=4, color=SERIES[0], opacity=0.5),
                                 hovertemplate="%{x:.0f} m • %{y:.0f} " + primary.unit + "<extra></extra>"))
    fig.update_xaxes(title_text="Distance du point de décollage (m)")
    fig.update_yaxes(title_text=f"{primary.label} ({primary.unit})")
    fig = apply_layout(fig, "Qualité du lien selon la distance", height=340)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig


def cell_voltage(time_s: np.ndarray, voltage: np.ndarray, cells: int, anomalies: AnomalyReport) -> go.Figure:
    fig = go.Figure(go.Scatter(x=time_s, y=voltage / cells, name="Tension par cellule", line=dict(color=SERIES[0], width=1.4),
                               hovertemplate="%{x:.1f} s • %{y:.2f} V/cell<extra></extra>"))
    fig.add_hline(y=CELL_WARN_V, line=dict(color=STATUS_WARNING, dash="dot", width=1),
                  annotation_text=f"{CELL_WARN_V} V (alerte)", annotation_font=dict(size=10, color=TEXT_MUTED))
    fig.add_hline(y=CELL_CRIT_V, line=dict(color=STATUS_CRITICAL, dash="dot", width=1),
                  annotation_text=f"{CELL_CRIT_V} V (critique)", annotation_font=dict(size=10, color=TEXT_MUTED))
    timed = [a for a in anomalies.anomalies if a.time_s is not None]
    if timed:
        fig.add_trace(go.Scatter(
            x=[a.time_s for a in timed], y=[float(np.interp(a.time_s, time_s, voltage / cells)) for a in timed],
            mode="markers", name="Anomalies", text=[a.title for a in timed],
            marker=dict(size=12, symbol="x", color=[STATUS_CRITICAL if a.severity == "critique" else STATUS_WARNING
                                                    for a in timed]),
            hovertemplate="%{x:.1f} s • %{text}<extra></extra>"))
    fig.update_xaxes(title_text="Temps (s)")
    fig.update_yaxes(title_text="V par cellule")
    fig = apply_layout(fig, "Tension par cellule et anomalies détectées", height=360)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig

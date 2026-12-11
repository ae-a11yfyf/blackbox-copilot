"""Plotly figures. One y-axis per chart; fixed colour roles: blue = raw (before
filters), orange = what the drone does today, dashed green = predicted after the
correction; thin lines; hover enabled everywhere."""

from __future__ import annotations

from typing import Mapping, Optional

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.models import (
    BatteryReport,
    DroneProfile,
    FilterPrediction,
    MotorReport,
    Resonance,
    Spectrum,
    StepAxis,
    StepPrediction,
    ThrottleSpectrogram,
)
from core.signal_proc import to_db
from core.simulation import ideal_model, model_step
from ui.theme import (
    AFTER_COLOR,
    BORDER,
    CURRENT_COLOR,
    FONT_SANS,
    RAW_COLOR,
    SERIES,
    STATUS_CRITICAL,
    SURFACE_DEEP,
    TEXT,
    TEXT_MUTED,
)

MAX_FREQ_HZ = 600.0
AXIS_LABEL = {"roll": "Roll", "pitch": "Pitch", "yaw": "Yaw"}
SEQUENTIAL = [[0.0, "#0f141b"], [0.35, "#123b6e"], [0.7, "#338ced"], [1.0, "#d6e9ff"]]
IDEAL_AXES = ("roll", "pitch")


def apply_layout(fig: go.Figure, title: str, height: int = 380) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color=TEXT), x=0, xanchor="left"),
        height=height, template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor=SURFACE_DEEP,
        font=dict(color=TEXT_MUTED, size=12, family=FONT_SANS),
        margin=dict(l=55, r=20, t=70, b=45),
        legend=dict(orientation="h", y=1.08, yanchor="bottom", x=1, xanchor="right", font=dict(color=TEXT)),
        hovermode="x unified",
    )
    fig.update_xaxes(gridcolor=BORDER, zeroline=False, linecolor=BORDER)
    fig.update_yaxes(gridcolor=BORDER, zeroline=False, linecolor=BORDER)
    fig.update_annotations(font=dict(color=TEXT, size=12))  # subplot titles
    return fig


def _shade_band(fig: go.Figure, band: tuple[float, float], label: str, col: int, position: str) -> None:
    fig.add_vrect(x0=band[0], x1=band[1], fillcolor="#9aa7b4", opacity=0.07, line_width=0,
                  annotation_text=label, annotation_position=position,
                  annotation_font=dict(size=10, color=TEXT_MUTED), row=1, col=col)


def _line(x, y, name: str, color: str, group: str, show: bool, width: float = 1.6, dash: Optional[str] = None,
          fmt: str = "%{y:.1f} dB") -> go.Scatter:
    return go.Scatter(x=x, y=y, name=name, legendgroup=group, showlegend=show,
                      line=dict(color=color, width=width, dash=dash), hovertemplate=fmt)


# --------------------------------------------------------------------------- spectra

def gyro_spectrum(spectrum: Spectrum, profile: DroneProfile, resonance: Optional[Resonance],
                  filters: Optional[FilterPrediction]) -> go.Figure:
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Roll", "Pitch"), shared_yaxes=True, horizontal_spacing=0.05)
    sel = spectrum.freqs <= MAX_FREQ_HZ
    freqs = spectrum.freqs[sel]
    for col, axis in enumerate(("roll", "pitch"), start=1):
        raw, filt = spectrum.psd.get(f"gyro_brut_{axis}"), spectrum.psd.get(f"gyro_filtre_{axis}")
        if raw is not None:
            fig.add_trace(_line(freqs, to_db(raw[sel]), "Gyro brut (avant filtres)", RAW_COLOR, "raw", col == 1, 1.2), 1, col)
        if filt is not None:
            fig.add_trace(_line(freqs, to_db(filt[sel]), "Gyro filtré (actuel)", CURRENT_COLOR, "now", col == 1), 1, col)
        after = filters.gyro_after.get(axis) if filters else None
        if after is not None:
            fig.add_trace(_line(freqs, to_db(after[sel]), "Après correction (simulé)", AFTER_COLOR, "after",
                                col == 1, 2.2, "dash"), 1, col)
        _shade_band(fig, profile.resonance_range_hz, "châssis", col, "bottom left")
        _shade_band(fig, profile.motor_noise_range_hz, "zone bruit moteurs", col, "top right")
        if resonance is not None:
            fig.add_vline(x=resonance.freq_hz, line=dict(color=TEXT_MUTED, dash="dot", width=1), row=1, col=col)
    fig.update_xaxes(title_text="Fréquence (Hz)")
    fig.update_yaxes(title_text="Densité spectrale (dB)", row=1, col=1)
    return apply_layout(fig, "Spectre FFT du gyro : brut, filtré et après correction", height=430)


def dterm_spectrum(spectrum: Spectrum, filters: Optional[FilterPrediction]) -> go.Figure:
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Roll", "Pitch"), shared_yaxes=True, horizontal_spacing=0.05)
    sel = spectrum.freqs <= MAX_FREQ_HZ
    freqs = spectrum.freqs[sel]
    for col, axis in enumerate(("roll", "pitch"), start=1):
        psd = spectrum.psd.get(f"terme_d_{axis}")
        if psd is not None:
            fig.add_trace(_line(freqs, to_db(psd[sel]), "Terme D (actuel)", CURRENT_COLOR, "now", col == 1), 1, col)
        after = filters.dterm_after.get(axis) if filters else None
        if after is not None:
            fig.add_trace(_line(freqs, to_db(after[sel]), "Après correction (simulé)", AFTER_COLOR, "after",
                                col == 1, 2.2, "dash"), 1, col)
        fig.add_vrect(x0=150, x1=MAX_FREQ_HZ, fillcolor="#9aa7b4", opacity=0.07, line_width=0,
                      annotation_text="zone de chauffe moteurs (> 150 Hz)", annotation_position="top left",
                      annotation_font=dict(size=10, color=TEXT_MUTED), row=1, col=col)
    fig.update_xaxes(title_text="Fréquence (Hz)")
    fig.update_yaxes(title_text="Densité spectrale (dB)", row=1, col=1)
    return apply_layout(fig, "Spectre du terme D : bruit envoyé aux moteurs", height=400)


# --------------------------------------------------------------------------- step response

def _step_label(step: StepAxis, pred: Optional[StepPrediction]) -> str:
    now = f"{step.overshoot_pct:.0f} %"
    if pred is None:
        return f"dépassement {now}"
    return f"dépassement {now} → {pred.overshoot_after_pct:.0f} %" if pred.is_model else f"dépassement {now}"


def step_response(steps: Mapping[str, StepAxis], profile: DroneProfile,
                  predictions: Mapping[str, StepPrediction]) -> go.Figure:
    axes = [a for a in ("roll", "pitch", "yaw") if a in steps]
    titles = [f"{AXIS_LABEL[a]} — {_step_label(steps[a], predictions.get(a))}" for a in axes]
    fig = make_subplots(rows=1, cols=len(axes), subplot_titles=titles, shared_yaxes=True, horizontal_spacing=0.04)
    lo, hi = profile.rise_time_target_ms
    shown_ideal = shown_after = False
    for col, axis in enumerate(axes, start=1):
        step = steps[axis]
        fig.add_vrect(x0=lo, x1=hi, fillcolor=SERIES[2], opacity=0.08, line_width=0, row=1, col=col)
        fig.add_hline(y=1.0, line=dict(color=TEXT_MUTED, dash="dot", width=1), row=1, col=col)
        fig.add_trace(_line(step.time_ms, step.response, "Actuel (mesuré)", CURRENT_COLOR, "now", col == 1, 2.0,
                            fmt="%{y:.2f}"), 1, col)
        pred = predictions.get(axis)
        if axis in IDEAL_AXES and (pred is None or pred.is_model):
            ideal = model_step(step.time_ms / 1000.0, ideal_model(float(np.mean(profile.rise_time_target_ms))))
            fig.add_trace(_line(step.time_ms, ideal, "Cible idéale (référence)", SERIES[2], "ideal_ref",
                                col == 1, 1.4, "dot", fmt="%{y:.2f}"), 1, col)
        if pred is not None:
            name = "Après correction (simulé)" if pred.is_model else "Cible idéale (modèle peu fiable)"
            show = (not shown_after) if pred.is_model else (not shown_ideal)
            shown_after |= pred.is_model
            shown_ideal |= not pred.is_model
            fig.add_trace(_line(pred.time_ms, pred.response_after, name, AFTER_COLOR, name, show, 2.2,
                                "dash" if pred.is_model else "dot", fmt="%{y:.2f}"), 1, col)
    fig.update_xaxes(title_text="Temps (ms)", range=[0, 250])
    fig.update_yaxes(title_text="Réponse (1 = consigne)", row=1, col=1)
    return apply_layout(fig, "Step Response PID par axe : actuel vs après correction (bande turquoise = montée cible)",
                        height=420)


# --------------------------------------------------------------------------- other charts

def throttle_spectrogram(spec: ThrottleSpectrogram) -> go.Figure:
    fig = go.Figure(go.Heatmap(
        x=spec.freqs, y=spec.throttle_pct, z=spec.power_db, colorscale=SEQUENTIAL,
        colorbar=dict(title=dict(text="dB", font=dict(color=TEXT_MUTED)), thickness=12),
        hovertemplate="%{x:.0f} Hz • gaz %{y:.0f} %<br>%{z:.1f} dB<extra></extra>",
    ))
    fig.update_xaxes(title_text="Fréquence (Hz)")
    fig.update_yaxes(title_text="Gaz (%)")
    fig = apply_layout(fig, f"Spectrogramme Gaz / Fréquence ({spec.source}, Roll)", height=420)
    fig.update_layout(hovermode="closest")
    return fig


def voltage_sag(bat: BatteryReport) -> go.Figure:
    rows = [("Tension (V)", bat.voltage, SERIES[0]), ("Gaz (%)", bat.throttle_pct, SERIES[2])]
    if bat.current is not None:
        rows.insert(1, ("Courant (A)", bat.current, SERIES[1]))
    fig = make_subplots(rows=len(rows), cols=1, shared_xaxes=True, vertical_spacing=0.06)
    for r, (label, values, color) in enumerate(rows, start=1):
        fig.add_trace(go.Scatter(x=bat.time_s, y=values, name=label, line=dict(color=color, width=1.4),
                                 hovertemplate=f"{label} %{{y:.2f}}<extra></extra>"), row=r, col=1)
        fig.update_yaxes(title_text=label, row=r, col=1)
    fig.update_xaxes(title_text="Temps (s)", row=len(rows), col=1)
    fig = apply_layout(fig, "Courbe de Voltage Sag : tension, courant et gaz", height=170 * len(rows) + 80)
    fig.update_layout(showlegend=False)
    return fig


def motor_noise(motors: MotorReport) -> go.Figure:
    labels = [f"Moteur {i + 1}" for i in range(len(motors.band_power_db))]
    colors = [STATUS_CRITICAL if i in motors.noisy_motors else SERIES[0] for i in range(len(labels))]
    text = [f"⚠ {e:+.1f} dB" if i in motors.noisy_motors else f"{e:+.1f} dB" for i, e in enumerate(motors.excess_db)]
    fig = go.Figure(go.Bar(
        x=labels, y=np.array(motors.excess_db), marker=dict(color=colors, cornerradius=4),
        text=text, textposition="outside", textfont=dict(color=TEXT),
        hovertemplate="%{x}<br>%{y:+.1f} dB vs autres moteurs<extra></extra>",
    ))
    fig.add_hline(y=6.0, line=dict(color=TEXT_MUTED, dash="dot", width=1),
                  annotation_text="seuil d'alerte +6 dB", annotation_font=dict(size=10, color=TEXT_MUTED))
    fig.update_yaxes(title_text="Vibration 100-400 Hz vs médiane (dB)")
    fig = apply_layout(fig, "Secondaire — vibrations par moteur", height=340)
    fig.update_layout(hovermode="closest", showlegend=False)
    return fig

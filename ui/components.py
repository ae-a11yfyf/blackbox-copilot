"""Reusable HTML building blocks. Every string that can come from a log file or a
user (craft name, firmware, battery name...) is HTML-escaped before rendering."""

from __future__ import annotations

from html import escape
from typing import Optional

import streamlit as st

from core.models import Finding
from pipeline import AnalysisResult
from ui.pedagogy import Explainer
from ui.theme import SEVERITY_STYLE, score_color


def section(title: str, subtitle: str = "") -> None:
    sub = f"<span>{escape(subtitle)}</span>" if subtitle else ""
    st.markdown(f'<div class="bc-section"><div class="bc-section-title">{escape(title)}</div>{sub}</div>',
                unsafe_allow_html=True)


def banner(result: AnalysisResult) -> None:
    log, profile, diag = result.log, result.profile, result.diagnosis
    detected = f"{profile.headline} détecté" if profile.voltage_detected else "Gabarit non détecté (tension absente)"
    parts = [f"Log de {log.duration_s:.0f} s"]
    if log.firmware:
        parts.append(log.firmware.split("(")[0].strip())
    if log.craft_name:
        parts.append(log.craft_name)
    parts.append(log.source_name)
    coverage = result.insights.coverage
    if coverage is not None:
        parts.append(f"log exploitable à {coverage.score_pct} %")
    color = score_color(diag.health_score)
    st.markdown(f"""
<div class="bc-banner">
  <div>
    <div class="bc-eyebrow">Diagnostic Tuning &amp; Stabilité</div>
    <div class="bc-title">🛸 {escape(detected)} • Échantillonnage {log.fs:.0f} Hz • Note de santé : {diag.health_score}/100</div>
    <div class="bc-sub">{escape(" • ".join(parts))}</div>
  </div>
  <div class="bc-score">
    <div class="bc-eyebrow">Santé tuning</div>
    <div class="bc-num" style="color:{color}">{diag.health_score}<small>/100</small></div>
    <div class="bc-bar"><div style="width:{diag.health_score}%;background:{color}"></div></div>
  </div>
</div>""", unsafe_allow_html=True)


def data_warnings(result: AnalysisResult) -> None:
    for message in result.log.warnings:
        st.warning(message, icon="⚠️")
    for note in (*result.signals.notes, *result.insights.notes):
        st.info(note, icon="ℹ️")


def finding_card(finding: Finding) -> str:
    style = SEVERITY_STYLE[finding.severity]
    metric = f'<div class="bc-metric">{escape(finding.metric)}</div>' if finding.metric else ""
    advice = f'<div class="bc-advice">👉 {escape(finding.advice)}</div>' if finding.advice else ""
    return f"""
<div class="bc-card" style="border-left-color:{style['color']}">
  <span class="bc-tag" style="color:{style['color']}">{style['icon']} {style['label']}</span>
  <h5>{escape(finding.title)}</h5>
  <p>{escape(finding.explanation)}</p>
  {metric}{advice}
</div>"""


def explainer(ex: Explainer) -> None:
    st.markdown(f"""
<div class="bc-explain">
  <div><b>📈 Ce que montre cette courbe</b><span>{escape(ex.what)}</span></div>
  <div><b>🔎 Comment lire le problème</b><span>{escape(ex.read)}</span></div>
  <div><b>🛠️ Ce que notre correction va changer</b><span class="bc-fix">{escape(ex.change)}</span></div>
</div>""", unsafe_allow_html=True)


TILE_TONES = {"good": "bc-after", "bad": "bc-after-bad", "neutral": "bc-after-neutral"}


def before_after_tiles(tiles: list[tuple]) -> None:
    """tiles: (label, before, after) or (label, before, after, tone) with tone in good / bad / neutral
    (default good: a predicted improvement)."""
    if not tiles:
        return
    html = "".join(
        f'<div class="bc-ba"><div class="bc-ba-label">{escape(tile[0])}</div>'
        f'<div class="bc-ba-values"><span class="bc-before">{escape(tile[1])}</span>'
        f'<span class="bc-arrow">→</span>'
        f'<span class="{TILE_TONES[tile[3] if len(tile) > 3 else "good"]}">{escape(tile[2])}</span></div></div>'
        for tile in tiles)
    st.markdown(f'<div class="bc-ba-grid">{html}</div>', unsafe_allow_html=True)


def chart(fig, key: str, ex: Optional[Explainer] = None) -> None:
    st.plotly_chart(fig, config={"displaylogo": False}, key=key)
    if ex is not None:
        explainer(ex)

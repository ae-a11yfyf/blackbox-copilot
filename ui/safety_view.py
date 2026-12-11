"""Sub-tab « Lien radio & sécurité »: RC link health, failsafe / brownout and
hardware anomalies."""

from __future__ import annotations

from html import escape

import numpy as np
import streamlit as st

from core.models import CRITICAL
from pipeline import AnalysisResult
from ui import insight_charts as charts
from ui import pedagogy_insights as ped
from ui.components import chart, section
from ui.theme import STATUS_CRITICAL, STATUS_GOOD, STATUS_WARNING


def anomaly_banner(result: AnalysisResult) -> None:
    """Shown above the results when a critical safety issue exists."""
    report = result.insights.anomalies
    if report and report.critical:
        titles = " • ".join(a.title for a in report.critical[:3])
        st.error(f"Sécurité : {titles} — voir l'onglet « Lien radio & sécurité ».", icon="⛔")


def _anomaly_cards(result: AnalysisResult) -> None:
    report = result.insights.anomalies
    if report is None:
        return
    if not report.anomalies:
        st.markdown(f'<div class="bc-card" style="border-left-color:{STATUS_GOOD}"><h5>✅ Aucune anomalie matérielle</h5>'
                    "<p>Tension, gyro, courant, enregistrement et lien radio sans incident détecté.</p></div>",
                    unsafe_allow_html=True)
        return
    html = ""
    for a in report.anomalies:
        color = STATUS_CRITICAL if a.severity == CRITICAL else STATUS_WARNING
        when = f" • à {a.time_s:.1f} s" if a.time_s is not None else ""
        html += (f'<div class="bc-card" style="border-left-color:{color}">'
                 f'<span class="bc-tag" style="color:{color}">{"⛔ Critique" if a.severity == CRITICAL else "⚠️ À surveiller"}'
                 f"{escape(when)}</span><h5>{escape(a.title)}</h5><p>{escape(a.detail)}</p></div>")
    st.markdown(html, unsafe_allow_html=True)


def _link(result: AnalysisResult) -> None:
    link = result.insights.link
    section("📡 Santé du lien radio", "LQ / RSSI / SNR, micro-coupures, failsafe")
    if link is None:
        st.info("Aucune donnée de lien dans ce log. Activez une source RSSI (onglet Récepteur de Betaflight) pour "
                "qu'elle soit enregistrée ; avec un récepteur CRSF/ELRS, le RSSI et le LQ peuvent être transmis "
                "dans le canal RSSI.", icon="ℹ️")
        return
    cols = st.columns(4)
    primary = link.primary()
    unit = primary.unit if primary else ""
    cols[0].metric("Minimum en vol", f"{link.primary_min:.0f} {unit}" if link.primary_min is not None else "n/d")
    cols[1].metric("5e percentile", f"{link.primary_p5:.0f} {unit}" if link.primary_p5 is not None else "n/d")
    cols[2].metric("Baisses / micro-coupures", f"{len(link.drops)}")
    cols[3].metric("Failsafe", f"{len(link.failsafe)}", help="Phases de failsafe enregistrées par le contrôleur")
    if link.series:
        chart(charts.link_timeline(link), "link_timeline", ped.link_timeline(result))
    distance = charts.link_vs_distance(link)
    if distance is not None:
        chart(distance, "link_distance", ped.link_vs_distance(result))


def _safety(result: AnalysisResult) -> None:
    section("🛡️ Anomalies matérielles, failsafe & brownout", "tension critique, gyro, courant, enregistrement")
    _anomaly_cards(result)
    bat, report = result.signals.battery, result.insights.anomalies
    voltage = result.log.get("vbat_v")
    if bat is not None and report is not None and voltage is not None and bat.cells:
        time_s = (result.log.fields["time_us"] - result.log.fields["time_us"][0]) / 1e6
        step = max(1, len(time_s) // 4000)
        chart(charts.cell_voltage(time_s[::step], np.nan_to_num(voltage)[::step], bat.cells, report), "safety_cells",
              ped.cell_voltage(result))
    if report is not None and report.esc_temp_max_c is None:
        st.caption("Température ESC non enregistrée (debug_mode ESC_SENSOR_TMP requis, incompatible avec GYRO_SCALED "
                   "sur le même vol).")


def render(result: AnalysisResult) -> None:
    _link(result)
    _safety(result)

"""Sub-tab « Phases, moteurs & oscillations »: flight-zone map, per-phase metrics,
detailed motors and stick-snap oscillation events."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from core.phases import GROUND
from pipeline import AnalysisResult
from ui import insight_charts as charts
from ui import pedagogy_insights as ped
from ui.components import chart, section


def _fmt(value, spec: str, suffix: str = "") -> str:
    return "—" if value is None else f"{value:{spec}}{suffix}"


def _phases(result: AnalysisResult) -> None:
    ph = result.insights.phases
    section("🗺️ Zones de vol", "stationnaire, croisière, punch, descente/propwash, manœuvre")
    if ph is None:
        st.info("Zones de vol indisponibles pour ce log (gaz absents ou analyse impossible : voir les notes en "
                "haut de page).", icon="ℹ️")
        return
    chart(charts.phase_timeline(ph), "ph_timeline", ped.phase_timeline(result))
    rows = [{"Zone": s.label, "Durée": f"{s.duration_s:.1f} s ({s.share_pct:.0f} %)",
             "Gaz moyen": f"{s.throttle_mean_pct:.0f} %", "Chauffe (bruit D)": _fmt(s.dterm_noise_rms, ".2f"),
             "Bruit gyro": _fmt(s.gyro_noise_rms, ".2f"), "Tremblements 20-75 Hz": _fmt(s.osc_rms, ".2f"),
             "Moteurs": _fmt(s.motor_mean_pct, ".0f", " %"), "Saturation": _fmt(s.saturation_pct, ".1f", " %"),
             "Tension": _fmt(s.voltage_mean_v, ".2f", " V")} for s in ph.stats if s.phase != GROUND]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    heat = charts.phase_bars(ph.stats, "dterm_noise_rms", "Chauffe moteur par zone (bruit D > 150 Hz)", "Bruit D (RMS)")
    if heat is not None:
        chart(heat, "ph_heat", ped.phase_heat(result))
    osc = charts.phase_bars(ph.stats, "osc_rms", "Tremblements 20-75 Hz par zone", "Oscillation (°/s RMS)")
    if osc is not None:
        chart(osc, "ph_osc", ped.phase_osc(result))


def _motors(result: AnalysisResult) -> None:
    mh = result.insights.motor_health
    section("⚙️ Moteurs en détail", "répartition, dispersion, saturation pendant les rattrapages")
    if mh is None:
        st.info("Analyse moteurs indisponible (sorties moteurs absentes ou vol trop court).", icon="ℹ️")
        return
    rows = [{"Moteur": m.index + 1, "Moyenne": f"{m.mean_pct:.0f} %", "P95": f"{m.p95_pct:.0f} %",
             "À 100 % en vol": f"{m.sat_flight_pct:.1f} %",
             "À 100 % pendant rattrapages": _fmt(m.sat_recovery_pct, ".1f", " %"),
             "Au ralenti mini": f"{m.idle_pct:.1f} %"} for m in mh.motors]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    if mh.hover_spread_alert:
        st.warning(f"Écart de {mh.hover_spread_pct:.0f} % entre moteurs en stationnaire (seuil 8 %) : centrage, "
                   "moteur ou hélice à vérifier.", icon="⚠️")
    chart(charts.motor_distribution(mh), "mh_box", ped.motor_distribution(result))
    if mh.current_voltage is not None:
        chart(charts.current_voltage(mh.current_voltage), "mh_cv", ped.current_voltage(result))
    else:
        st.caption("Corrélation courant / tension indisponible : capteur de courant absent ou non calibré.")


def _oscillations(result: AnalysisResult) -> None:
    osc = result.insights.oscillations
    section("〰️ Rebonds & micro-oscillations", "détectés sur chaque coup de stick, même sans step response")
    if osc is None:
        st.info("Analyse des coups de stick indisponible (commandes absentes ou analyse impossible).", icon="ℹ️")
        return
    rows = [{"Axe": a.axis.capitalize(), "Arrêts analysés": a.releases, "Rebond médian": _fmt(a.bounce_median_pct, ".0f", " %"),
             "Rebond P90": _fmt(a.bounce_p90_pct, ".0f", " %"), "Micro-oscillation": _fmt(a.osc_median_pct, ".1f", " %"),
             "Dépassement au départ": _fmt(a.overshoot_median_pct, ".0f", " %")} for a in osc.axes]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    bounces = charts.snap_bounces(osc)
    if bounces is not None:
        chart(bounces, "osc_snaps", ped.snap_bounces(result))
    else:
        st.caption("Aucun coup de stick sec relâché au centre dans ce vol (voir la Checklist).")
    propwash = charts.propwash_events(osc)
    if propwash is not None:
        chart(propwash, "osc_propwash", ped.propwash_events(result))


def render(result: AnalysisResult) -> None:
    _phases(result)
    _motors(result)
    _oscillations(result)

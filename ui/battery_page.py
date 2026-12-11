"""Tab 2: battery & voltage manager (current flight detail + persistent fleet)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Optional

import pandas as pd
import streamlit as st

from core.battery_store import Fleet, FleetError, add_battery, add_rest_reading, save_fleet
from core.fleet import STATUS_FATIGUE, STATUS_OK, BatteryHealth, fleet_health
from core.models import BatteryReport
from pipeline import AnalysisResult
from ui import charts, fleet_charts, pedagogy
from ui.battery_widgets import current_fleet, show_message
from ui.components import chart, section
from ui.theme import STATUS_WARNING

STATUS_LABEL = {STATUS_FATIGUE: "⚠️ Fatigue", STATUS_OK: "✅ En forme"}
UNKNOWN_LABEL = "❓ Pas de données"
FLEET_CHARTS = (
    (fleet_charts.rint_trend, pedagogy.fleet_rint),
    (fleet_charts.sag_trend, pedagogy.fleet_sag),
    (fleet_charts.min_voltage_trend, pedagogy.fleet_min_voltage),
)


def _volts(value: Optional[float], cells: int) -> str:
    if value is None:
        return "n/d"
    return f"{value:.2f} V" + (f" ({value / cells:.2f} V/cell)" if cells > 1 else "")


# --------------------------------------------------------------------------- current flight

def _voltage_metrics(bat: BatteryReport) -> None:
    cols = st.columns(5)
    cols[0].metric("Tension de départ", _volts(bat.v_rest_start, bat.cells),
                   help="Au repos, avant le décollage. n/d si le log démarre en vol.")
    cols[1].metric("Min. sous charge", _volts(bat.v_min_load, bat.cells),
                   help="Tension la plus basse en vol (coups de gaz).")
    cols[2].metric("Repos fin de vol", _volts(bat.v_rest_end, bat.cells),
                   help="Au sol après l'atterrissage. Notez une mesure au voltmètre plus bas pour plus de précision.")
    cols[3].metric("Résistance interne", f"{bat.rint_mohm:.0f} mΩ" if bat.rint_mohm is not None else "n/d",
                   help="R = ΔV / ΔI sur les pics de courant (capteur de courant requis).")
    cols[4].metric("Indice de sag", f"{bat.sag_pct:.1f} %", help="Chute de tension médiane sur les gros coups de gaz.")


def _sag_compensation(result: AnalysisResult) -> None:
    bat = result.signals.battery
    current = result.log.config.get("vbat_sag_compensation")
    applied = next((c.after for c in result.cli.changes if c.param == "vbat_sag_compensation"), None)
    drop = (bat.v_load_start - bat.v_load_end) / bat.v_load_start * 100 if bat.v_load_start else 0.0
    rows = [
        ("Tension à pleine puissance, début de vol", f"{bat.v_load_start:.2f} V"),
        ("Tension à pleine puissance, fin de vol", f"{bat.v_load_end:.2f} V"),
        ("Perte de tension sous charge", f"{drop:.1f} % (≈ {100 - (1 - drop / 100) ** 2 * 100:.0f} % de poussée en moins)"),
        ("Valeur idéale estimée", f"{bat.recommended_sag_comp}" if bat.recommended_sag_comp is not None else "n/d"),
        ("Valeur actuelle (log)", f"{current:.0f}" if current is not None else "absente du log"),
        ("Valeur du correctif (±20 pts max/itération)", f"{applied}" if applied is not None else "inchangée"),
    ]
    st.markdown("**Calcul du `vbat_sag_compensation`**")
    st.dataframe(pd.DataFrame(rows, columns=["Étape", "Valeur"]), hide_index=True)
    st.caption("La poussée varie avec le carré de la tension : en fin de pack, le drone perd du punch. "
               "vbat_sag_compensation (0-100) fait compenser cette baisse par Betaflight. 12 % de perte "
               "sous charge ou plus justifient 100.")


def _current_flight(result: Optional[AnalysisResult]) -> None:
    section("⚡ Voltage du vol analysé", "tensions clés, courbe et calcul de vbat_sag_compensation")
    if result is None:
        st.info("Analysez un log dans l'onglet « Analyse Blackbox » pour voir le détail du voltage.", icon="ℹ️")
        return
    bat = result.signals.battery
    if bat is None:
        st.warning("Ce log ne contient pas de tension batterie exploitable (vbatLatest absent ou nul).", icon="⚠️")
        return
    st.caption(f"{escape(result.log.source_name)} • {result.profile.headline} • {bat.cells}S")
    _voltage_metrics(bat)
    chart(charts.voltage_sag(bat), "battery_tab_voltage", pedagogy.voltage_sag(bat, result.cli))
    _sag_compensation(result)


# --------------------------------------------------------------------------- fleet

def _fmt(value: Optional[float], spec: str, suffix: str = "") -> str:
    return "—" if value is None else f"{value:{spec}}{suffix}"


def _health_table(health: tuple[BatteryHealth, ...]) -> None:
    rows = [{
        "État": STATUS_LABEL.get(h.status, UNKNOWN_LABEL), "Batterie": h.name,
        "Cellules": f"{h.cells}S" if h.cells else "—", "Vols": h.flights,
        "Dernier vol": h.last_date[:16].replace("T", " ") if h.last_date else "—",
        "R int (mΩ/cell)": _fmt(h.rint_cell, ".0f"), "Tendance R": _fmt(h.rint_trend_pct, "+.0f", " %"),
        "Sag (%)": _fmt(h.sag_pct, ".1f"), "V max/cell": _fmt(h.v_max_cell, ".2f"),
        "V min charge/cell": _fmt(h.v_min_cell, ".2f"), "V repos/cell": _fmt(h.rest_cell, ".2f"),
    } for h in health]
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def _fatigue_cards(health: tuple[BatteryHealth, ...]) -> None:
    for h in (h for h in health if h.status == STATUS_FATIGUE):
        items = "".join(f"<p>• {escape(r)}</p>" for r in h.reasons)
        st.markdown(f"""
<div class="bc-card" style="border-left-color:{STATUS_WARNING}">
  <span class="bc-tag" style="color:{STATUS_WARNING}">⚠️ Batterie qui fatigue</span>
  <h5>{escape(h.name)}</h5>{items}
</div>""", unsafe_allow_html=True)


def _save(fleet: Fleet, message: str) -> None:
    try:
        save_fleet(fleet)
        st.session_state["battery_message"] = ("success", message)
        st.rerun()
    except OSError as exc:
        st.error(f"Impossible d'écrire data/batteries.json ({exc.strerror}).", icon="🚫")


def _add_battery_form(fleet: Fleet) -> None:
    with st.form("add_battery", clear_on_submit=True):
        st.markdown("**➕ Ajouter une batterie**")
        name = st.text_input("Nom", placeholder="ex : LiPo #3", max_chars=40)
        c1, c2 = st.columns(2)
        cells = c1.number_input("Cellules (S)", min_value=0, max_value=8, value=0, help="0 = inconnu")
        capacity = c2.number_input("Capacité (mAh)", min_value=0, max_value=30000, value=0, step=50, help="0 = inconnue")
        notes = st.text_input("Notes", placeholder="marque, date d'achat…", max_chars=200)
        if st.form_submit_button("Ajouter", type="primary"):
            try:
                _save(add_battery(fleet, name, cells=cells, capacity_mah=capacity, notes=notes),
                      f"Batterie « {name.strip()} » ajoutée.")
            except FleetError as exc:
                st.error(str(exc), icon="🚫")


def _rest_reading_form(fleet: Fleet) -> None:
    with st.form("rest_reading", clear_on_submit=True):
        st.markdown("**📝 Noter une tension de repos après vol**")
        if not fleet.names:
            st.caption("Ajoutez d'abord une batterie.")
        battery = st.selectbox("Batterie", fleet.names, disabled=not fleet.names)
        c1, c2 = st.columns(2)
        volts = c1.number_input("Tension totale du pack (V)", min_value=0.0, max_value=36.0, value=0.0, step=0.01,
                                format="%.2f", help="Mesurée au voltmètre / testeur, 5 min après l'atterrissage.")
        day = c2.date_input("Date", value=datetime.now().date(), format="DD/MM/YYYY")
        note = st.text_input("Note", placeholder="ex : après 3 min de freestyle", max_chars=200)
        if st.form_submit_button("Enregistrer", type="primary", disabled=not fleet.names):
            try:
                when = datetime.combine(day, datetime.now().time()).replace(microsecond=0).isoformat()
                _save(add_rest_reading(fleet, battery, volts, date=when, note=note),
                      f"Tension de repos enregistrée pour « {battery} ».")
            except FleetError as exc:
                st.error(str(exc), icon="🚫")


def _history(fleet: Fleet) -> None:
    rows = [{"Date": f.date[:16].replace("T", " "), "Batterie": f.battery, "Log": f.log_name, "Drone": f.drone,
             "Durée (s)": f"{f.duration_s:.0f}", "V max": f"{f.v_max:.2f}", "V min charge": f"{f.v_min_load:.2f}",
             "V repos fin": _fmt(f.v_rest_end, ".2f"), "R int (mΩ)": _fmt(f.rint_mohm, ".0f"),
             "Sag (%)": f"{f.sag_pct:.1f}"} for f in sorted(fleet.flights, key=lambda f: f.date, reverse=True)]
    rows += [{"Date": r.date[:16].replace("T", " "), "Batterie": r.battery, "Log": "mesure manuelle",
              "V repos fin": f"{r.voltage_v:.2f}", "Drone": r.note} for r in fleet.rest_readings]
    with st.expander(f"📜 Historique ({len(fleet.flights)} vols, {len(fleet.rest_readings)} mesures manuelles)"):
        st.dataframe(pd.DataFrame(rows), hide_index=True) if rows else st.caption("Aucun vol enregistré.")


def _fleet_section() -> None:
    section("🔋 Ma flotte de batteries", "suivi persistant : quelles batteries fatiguent ?")
    show_message()
    fleet = current_fleet()
    if fleet.names:
        health = fleet_health(fleet)
        st.caption(pedagogy.fleet_summary(health))
        _health_table(health)
        _fatigue_cards(health)
        for build, explain in FLEET_CHARTS:
            fig = build(fleet)
            if fig is not None:
                chart(fig, f"fleet_{build.__name__}", explain())
    else:
        st.info("Aucune batterie enregistrée. Ajoutez-en une ci-dessous, ou choisissez « Nouvelle batterie » "
                "avant d'analyser un log : chaque vol sera alors suivi automatiquement.", icon="ℹ️")
    left, right = st.columns(2, gap="medium")
    with left:
        _add_battery_form(fleet)
    with right:
        _rest_reading_form(fleet)
    _history(fleet)
    st.caption("Données stockées localement dans data/batteries.json.")


def render(result: Optional[AnalysisResult]) -> None:
    _current_flight(result)
    _fleet_section()

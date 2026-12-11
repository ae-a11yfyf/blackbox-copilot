"""Blackbox Co-Pilot - Streamlit entry point.

Run with:  streamlit run app.py
"""

from __future__ import annotations

import streamlit as st

from ui import analysis_page, battery_page, checklist_page, compare_page
from ui.theme import CSS

st.set_page_config(page_title="Blackbox Co-Pilot", page_icon="🛸", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)


def main() -> None:
    analysis_tab, compare_tab, battery_tab, checklist_tab = st.tabs([
        "🛸 Analyse Blackbox — Filtres, PID & Moteurs",
        "⚖️ Comparer deux vols",
        "🔋 Gestionnaire Batteries & Voltage",
        "✅ Checklist vol",
    ])
    with analysis_tab:
        analysis_page.render()
    result, _ = analysis_page.current_result()
    with compare_tab:
        compare_page.render()
    with battery_tab:
        battery_page.render(result)
    with checklist_tab:
        checklist_page.render(result)


main()

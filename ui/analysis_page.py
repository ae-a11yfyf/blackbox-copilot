"""Tab 1: Blackbox analysis (filters, PID & motors)."""

from __future__ import annotations

import hashlib
import logging

import streamlit as st

from core.demo_log import generate_demo_log
from core.parser import LogParseError, load_log
from pipeline import AnalysisResult, analyze
from ui import cli_view, components, diagnosis_view, expert_view, export_view, phases_view, safety_view
from ui.battery_widgets import assignment_block, battery_picker, current_fleet, picked_battery, try_assign

ACCEPTED_TYPES = ["bfl", "bbl", "txt", "csv"]
RESULT_KEY = "analysis"
DIGEST_KEY = "analysis_digest"
DEMO_DIGEST = "demo-tiny-whoop-1s"
logger = logging.getLogger("blackbox_copilot")


@st.cache_data(show_spinner=False, max_entries=8)
def analyze_upload(digest: str, data: bytes, name: str) -> AnalysisResult:  # digest keys the cache
    return analyze(load_log(data, name))


@st.cache_data(show_spinner=False)
def _analyze_demo() -> AnalysisResult:
    return analyze(generate_demo_log())


def current_result() -> tuple[AnalysisResult | None, str | None]:
    return st.session_state.get(RESULT_KEY), st.session_state.get(DIGEST_KEY)


def _store(result: AnalysisResult, digest: str) -> None:
    st.session_state[RESULT_KEY] = result
    st.session_state[DIGEST_KEY] = digest
    try_assign(result, digest, picked_battery("pre"))


def _load_demo() -> None:
    _store(_analyze_demo(), DEMO_DIGEST)


def _process_upload(data: bytes, name: str) -> None:
    digest = hashlib.sha256(data).hexdigest()
    try:
        with st.spinner("Décodage du log et analyse du vol… (jusqu'à une minute pour les gros fichiers)"):
            result = analyze_upload(digest, data, name)
        _store(result, digest)
        st.rerun()
    except LogParseError as exc:
        detail = str(exc).replace("`", "'")  # shown as a code span: no markdown from file content
        st.error(f"Impossible de lire ce fichier : `{detail}`", icon="🚫")
    except Exception:  # never show a stack trace to the pilot
        logger.exception("Unexpected analysis failure for %s", name)
        st.error("Erreur inattendue pendant l'analyse. Vérifiez que le fichier est un log Blackbox Betaflight "
                 "complet, ou réessayez avec un autre vol.", icon="🚫")


def _reset() -> None:
    st.session_state.pop(RESULT_KEY, None)
    st.session_state.pop(DIGEST_KEY, None)


def _landing() -> None:
    st.markdown("""
<div class="bc-hero">
  <h1>Blackbox <span>Co-Pilot</span></h1>
  <p>Des réglages Betaflight de niveau ingénieur, sans lire une seule courbe.</p>
</div>
<div class="bc-steps">
  <div class="bc-step"><b>1</b>Déposez votre log</div>
  <div class="bc-step"><b>2</b>Lisez le diagnostic</div>
  <div class="bc-step"><b>3</b>Collez le correctif CLI</div>
</div>""", unsafe_allow_html=True)

    _, center, _ = st.columns([1, 2, 1])
    with center:
        battery_picker(current_fleet(), "pre")
        upload = st.file_uploader("Log Blackbox (.BFL, .BBL, .TXT ou export .CSV)", type=ACCEPTED_TYPES)
        st.button("✨ Charger un vol de démonstration (Tiny Whoop 1S)", on_click=_load_demo,
                  width="stretch", type="secondary")
        st.caption("Astuce : avant le vol, tapez `set debug_mode = GYRO_SCALED` dans le CLI pour une analyse "
                   "complète des filtres. Rien ne quitte votre ordinateur : l'analyse est 100 % locale.")
    if upload is not None:
        _process_upload(upload.getvalue(), upload.name)


def _results(result: AnalysisResult, digest: str) -> None:
    top_left, top_right = st.columns([5, 1])
    top_left.markdown("### Analyse Blackbox **— Filtres, PID & Moteurs**")
    top_right.button("↩ Nouveau log", on_click=_reset, width="stretch")
    components.banner(result)
    safety_view.anomaly_banner(result)
    assignment_block(result, digest)
    components.data_warnings(result)
    tabs = st.tabs(["🩺 Diagnostic & correctif", "🗺️ Phases, moteurs & oscillations", "📡 Lien radio & sécurité",
                    "🔬 Analyse Approfondie (Expert)", "📤 Export"])
    with tabs[0]:
        diagnosis_view.render(result)
        cli_view.render(result)
    with tabs[1]:
        phases_view.render(result)
    with tabs[2]:
        safety_view.render(result)
    with tabs[3]:
        expert_view.render(result)
    with tabs[4]:
        export_view.render(result)


def render() -> None:
    result, digest = current_result()
    if result is None:
        _landing()
    else:
        _results(result, digest or "")

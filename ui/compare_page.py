"""Top-level tab « Comparer deux vols »: load flight A (before) and flight B (after
a prop, PID or filter change), then read the deltas, the settings that changed
and the overlaid curves."""

from __future__ import annotations

import hashlib
import logging
from typing import Optional

import pandas as pd
import streamlit as st

from core.cli_names import cli_name
from core.compare import BETTER, STABLE, WORSE, Comparison, compare
from core.demo_log import generate_demo_log
from core.parser import LogParseError
from pipeline import AnalysisResult, analyze
from ui import compare_charts as charts
from ui import pedagogy_insights as ped
from ui.analysis_page import ACCEPTED_TYPES, analyze_upload, current_result
from ui.components import before_after_tiles, chart, section

KEYS = {"A": "cmp_a", "B": "cmp_b"}
VERDICT_ICON = {BETTER: "✅ mieux", WORSE: "⚠️ moins bien", STABLE: "➖ stable"}
TONE = {BETTER: "good", WORSE: "bad"}
UPLOADER_NONCE = "cmp_uploader_nonce"
logger = logging.getLogger("blackbox_copilot")


@st.cache_data(show_spinner=False)
def _demo(variant: str) -> AnalysisResult:
    return analyze(generate_demo_log(variant))


def _load_demo_pair() -> None:
    st.session_state[KEYS["A"]] = _demo("avant")
    st.session_state[KEYS["B"]] = _demo("apres")


def _use_current_as_a() -> None:
    result, _ = current_result()
    if result is not None:
        st.session_state[KEYS["A"]] = result


def _reset() -> None:
    """Empty both slots *and* both uploaders (a new widget key gives a fresh, empty uploader)."""
    for slot, key in KEYS.items():
        st.session_state.pop(key, None)
        st.session_state.pop(f"cmp_digest_{slot}", None)
    st.session_state[UPLOADER_NONCE] = st.session_state.get(UPLOADER_NONCE, 0) + 1


def _slot(slot: str, title: str) -> None:
    current: Optional[AnalysisResult] = st.session_state.get(KEYS[slot])
    st.markdown(f"**{title}**")
    if current is not None:
        name = current.log.source_name.replace("`", "'")
        st.success(f"`{name}` • {current.profile.headline} • note {current.diagnosis.health_score}/100", icon="📄")
    nonce = st.session_state.get(UPLOADER_NONCE, 0)
    upload = st.file_uploader(f"Log du vol {slot}", type=ACCEPTED_TYPES, key=f"cmp_upload_{slot}_{nonce}",
                              label_visibility="collapsed")
    if upload is None:
        return
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    if st.session_state.get(f"cmp_digest_{slot}") == digest:
        return
    try:
        with st.spinner(f"Analyse du vol {slot}…"):
            st.session_state[KEYS[slot]] = analyze_upload(digest, data, upload.name)
        st.session_state[f"cmp_digest_{slot}"] = digest
        st.rerun()
    except LogParseError as exc:
        st.error("Impossible de lire ce fichier : `" + str(exc).replace("`", "'") + "`", icon="🚫")
    except Exception:  # never show a stack trace to the pilot
        logger.exception("Comparison upload failed for %s", upload.name)
        st.error("Erreur inattendue pendant l'analyse de ce log.", icon="🚫")


def _fmt(value: Optional[float], decimals: int) -> str:
    return "—" if value is None else f"{value:.{decimals}f}"


def _metrics_table(comparison: Comparison) -> None:
    rows = [{"Pilier": m.group, "Métrique": m.label + (f" ({m.unit})" if m.unit else ""),
             "Vol A": _fmt(m.a, m.decimals), "Vol B": _fmt(m.b, m.decimals),
             "Écart": "—" if m.delta is None else f"{m.delta:+.{m.decimals}f}"
             + (f" ({m.delta_pct:+.0f} %)" if m.delta_pct is not None else ""),
             "Verdict": VERDICT_ICON.get(m.verdict, "—")} for m in comparison.metrics]
    st.dataframe(pd.DataFrame(rows), hide_index=True, height=38 + 35 * len(rows))  # no inner scrollbar


def _config_table(comparison: Comparison, firmware: str) -> None:
    if not comparison.config_changes:
        st.caption("Aucun réglage Betaflight différent entre les deux logs (même configuration).")
        return
    rows = [{"Réglage": cli_name(c.param, firmware), "Vol A": _fmt(c.a, 0) if c.a is not None else "absent",
             "Vol B": _fmt(c.b, 0) if c.b is not None else "absent"} for c in comparison.config_changes]
    st.markdown("**Réglages Betaflight qui ont changé entre A et B**")
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def _results(a: AnalysisResult, b: AnalysisResult) -> None:
    comparison = compare(a, b)
    for warning in comparison.warnings:
        st.warning(warning, icon="⚠️")
    section("Résultat de la comparaison", f"{comparison.better} amélioration(s) • {comparison.worse} dégradation(s)")
    key_labels = ("Note de santé tuning", "Retard gyro mesuré", "Bruit terme D > 150 Hz (chauffe)", "Dépassement Roll",
                  "Propwash (oscillations)", "Chute de tension sur les pics")
    tiles = [(m.label, _fmt(m.a, m.decimals) + (f" {m.unit}" if m.unit and m.unit != "/100" else ""),
              _fmt(m.b, m.decimals) + (f" {m.unit}" if m.unit and m.unit != "/100" else ""),
              TONE.get(m.verdict, "neutral"))
             for m in comparison.metrics if m.label in key_labels and m.a is not None and m.b is not None]
    before_after_tiles(tiles)
    _metrics_table(comparison)
    _config_table(comparison, b.log.firmware)

    section("Courbes superposées", "vol A en bleu, vol B en orange")
    gyro = charts.spectrum_overlay(a, b, "gyro_filtre", "Spectre du gyro filtré : vol A vs vol B")
    if gyro is not None:
        chart(gyro, "cmp_gyro", ped.compare_spectrum(comparison, "spectre du gyro filtré", "Bruit gyro filtré > 100 Hz"))
    dterm = charts.spectrum_overlay(a, b, "terme_d", "Spectre du terme D : vol A vs vol B")
    if dterm is not None:
        chart(dterm, "cmp_dterm", ped.compare_spectrum(comparison, "spectre du terme D", "Bruit terme D > 150 Hz (chauffe)"))
    steps = charts.step_overlay(a, b)
    if steps is not None:
        chart(steps, "cmp_steps", ped.compare_steps(comparison))
    voltage = charts.voltage_overlay(a, b)
    if voltage is not None:
        chart(voltage, "cmp_voltage", ped.compare_voltage(comparison))


def render() -> None:
    section("⚖️ Comparer deux vols", "avant / après un changement d'hélices, de PID ou de filtres")
    buttons = st.columns(3)
    buttons[0].button("Utiliser le vol analysé comme A", on_click=_use_current_as_a, width="stretch",
                      disabled=current_result()[0] is None)
    buttons[1].button("✨ Charger la démo avant / après", on_click=_load_demo_pair, width="stretch")
    buttons[2].button("↩ Réinitialiser", on_click=_reset, width="stretch")
    left, right = st.columns(2, gap="large")
    with left:
        _slot("A", "Vol A — avant")
    with right:
        _slot("B", "Vol B — après")
    a, b = st.session_state.get(KEYS["A"]), st.session_state.get(KEYS["B"])
    if a is None or b is None:
        st.info("Chargez deux logs (idéalement même drone, même type de batterie, même style de vol) pour voir les "
                "écarts chiffrés et les courbes superposées.", icon="ℹ️")
        return
    _results(a, b)

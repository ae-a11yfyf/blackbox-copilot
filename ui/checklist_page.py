"""Top-level tab « Checklist vol »: a guided pre-flight / flight protocol /
post-flight routine, and the coverage check of the analysed log (which parts of
the protocol were found, what each one unlocks)."""

from __future__ import annotations

from html import escape
from typing import Optional

import streamlit as st

from pipeline import AnalysisResult
from ui.components import section
from ui.theme import STATUS_CRITICAL, STATUS_GOOD, STATUS_WARNING, score_color

PRE_FLIGHT = (
    ("pre_debug", "GYRO_SCALED activé", "CLI : set debug_mode = GYRO_SCALED puis save — gyro brut pour l'analyse des filtres"),
    ("pre_rate", "Blackbox ≥ 1 kHz", "Onglet Blackbox : 1 kHz minimum, 2 kHz conseillé — spectres sans aliasing"),
    ("pre_storage", "Carte SD / flash vidée", "Le log complet est enregistré"),
    ("pre_battery", "Batterie chargée et choisie", "Tension notée, batterie sélectionnée dans l'app — suivi de la flotte"),
    ("pre_props", "Hélices vérifiées", "Pas d'ébréchure, bien serrées — bruit moteur représentatif"),
)
PROTOCOL = (
    ("10 s", "Décollage puis stationnaire calme", "bruit de référence, dispersion moteurs"),
    ("10 s", "Ligne droite à gaz constant", "chauffe moteur en croisière"),
    ("3-4×", "Coupez les gaz 0,5 s puis plein gaz 1 s", "propwash, Dynamic Idle, chute de tension"),
    ("5+ par axe", "Rolls et flips secs, stick relâché au centre", "step response, rebond, simulation PID"),
    ("20 s", "Quelques virages appuyés et accélérations", "saturation moteurs, punch"),
    ("2 s", "Atterrissage, ralenti 2 s avant de désarmer", "tension de repos en fin de vol"),
)
POST_FLIGHT = (
    ("post_motors", "Moteurs touchés", "Tièdes = OK, brûlants = filtres / D à revoir — protection thermique"),
    ("post_rest", "Tension de repos notée", "5 min après l'atterrissage, dans l'onglet Batteries — vieillissement des packs"),
    ("post_log", "Log analysé ici", "Diagnostic et correctif du vol"),
)


def _checklist(title: str, items: tuple[tuple[str, str, str], ...]) -> None:
    st.markdown(f"**{title}**")
    done = 0
    for key, label, why in items:
        done += st.checkbox(label, key=f"chk_{key}", help=why)
    st.progress(done / len(items), text=f"{done}/{len(items)}")


def _protocol() -> None:
    st.markdown("**Pendant le vol (≈ 2 minutes)**")
    rows = "".join(
        f'<div class="bc-adv-item"><h5>{i}. {escape(step)} <span class="bc-mono" style="color:#93a1b0;font-size:.8rem;white-space:nowrap">'
        f"— {escape(duration)}</span></h5><p style=\"color:#93a1b0\">Débloque : {escape(unlocks)}</p></div>"
        for i, (duration, step, unlocks) in enumerate(PROTOCOL, start=1))
    st.markdown(rows, unsafe_allow_html=True)


def _coverage(result: Optional[AnalysisResult]) -> None:
    section("Ce log est-il exploitable à 100 % ?", "vérification automatique du protocole sur le vol analysé")
    coverage = result.insights.coverage if result is not None else None
    if coverage is None:
        st.info("Analysez un log (onglet Analyse Blackbox) pour vérifier automatiquement ce qui a été couvert.", icon="ℹ️")
        return
    color = score_color(coverage.score_pct)
    st.markdown(f'<div class="bc-banner"><div><div class="bc-eyebrow">Couverture du protocole</div>'
                f'<div class="bc-title">{escape(result.log.source_name)}</div>'
                f'<div class="bc-sub">{len(coverage.missing)} point(s) manquant(s) pour une analyse complète</div></div>'
                f'<div class="bc-score"><div class="bc-num" style="color:{color}">{coverage.score_pct}<small> %</small></div>'
                f'<div class="bc-bar"><div style="width:{coverage.score_pct}%;background:{color}"></div></div></div></div>',
                unsafe_allow_html=True)
    html = ""
    for item in coverage.items:
        tone = STATUS_GOOD if item.ok else (STATUS_CRITICAL if item.required else STATUS_WARNING)
        icon = "✅" if item.ok else ("❌" if item.required else "➖")
        fix = "" if item.ok else f'<div class="bc-advice">👉 {escape(item.fix)}</div>'
        optional = "" if item.required else " (optionnel)"
        html += (f'<div class="bc-card" style="border-left-color:{tone}"><h5>{icon} {escape(item.label)}{optional}</h5>'
                 f'<div class="bc-metric">{escape(item.detail)} • débloque : {escape(item.unlocks)}</div>{fix}</div>')
    st.markdown(html, unsafe_allow_html=True)


def render(result: Optional[AnalysisResult]) -> None:
    section("✅ Checklist vol", "un protocole court pour que chaque log soit exploitable à 100 %")
    pre, during, post = st.columns([1, 1.3, 1], gap="large")
    with pre:
        _checklist("Avant le vol", PRE_FLIGHT)
    with during:
        _protocol()
    with post:
        _checklist("Après le vol", POST_FLIGHT)
    _coverage(result)

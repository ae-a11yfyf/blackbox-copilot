"""Main diagnosis: before/after summary, the three priority-1 pillars, the Rates
reminder and the discreet secondary mechanical alert (CLAUDE.md §6)."""

from __future__ import annotations

from html import escape

import streamlit as st

from core.diagnostics import needs_rates_note
from core.models import (
    CRITICAL,
    OPTIMAL,
    PILLAR_ADVANCED,
    PILLAR_FILTERS,
    PILLAR_MECHANICAL,
    PILLAR_PID,
    PILLAR_POWER,
    WARNING,
    Finding,
)
from pipeline import AnalysisResult
from ui.components import before_after_tiles, finding_card, section
from ui.theme import SEVERITY_STYLE

PILLARS = (
    (PILLAR_FILTERS, "01 · Filtres", "🎛️ Bruit, latence & propwash",
     "Gyro & D-Term Lowpass, Dynamic Notch, filtre RPM : ils nettoient le bruit haute fréquence des hélices et "
     "moteurs pour que les moteurs ne chauffent pas, tout en ajoutant le moins de retard possible — "
     "car ce retard (déphasage) crée le propwash."),
    (PILLAR_PID, "02 · Boucle PID & FeedForward", "🎯 Tremblements, rebonds & réactivité",
     "P, I, D, D_min et FeedForward : ils suppriment les tremblements basse fréquence et le rebond en fin de flip "
     "(bounceback), et verrouillent la trajectoire. Le P pousse, le D freine, le FeedForward anticipe vos sticks."),
    (PILLAR_POWER, "03 · Puissance utile & dynamique", "⚡ Punch, ralenti & tension",
     "Dynamic Idle, Thrust Linear, Vbat Sag : ils maximisent le punch et la tenue en virage sans saturer les moteurs."),
)
AXIS_FR = {"roll": "Roll", "pitch": "Pitch"}


def _status_chip(findings: tuple[Finding, ...]) -> str:
    severity = next((s for s in (CRITICAL, WARNING) if any(f.severity == s for f in findings)), OPTIMAL)
    style = SEVERITY_STYLE[severity]
    count = sum(1 for f in findings if f.severity != OPTIMAL)
    label = f"{count} point(s) à corriger" if count else "Optimal"
    return (f'<span class="bc-chip" style="color:{style["color"]};border-color:{style["color"]}">'
            f'{style["icon"]} {label}</span>')


def _pillar(result: AnalysisResult, pillar: str, eyebrow: str, title: str, role: str) -> None:
    findings = result.diagnosis.of_pillar(pillar)
    cards = "".join(finding_card(f) for f in findings) or (
        '<p style="color:#93a1b0;font-size:.88rem">Pas assez de données dans ce log pour ce pilier.</p>')
    st.markdown(f"""
<div class="bc-pillar">
  <div class="bc-pillar-head">
    <div><div class="bc-eyebrow">{escape(eyebrow)}</div><h4>{escape(title)}</h4><p>{escape(role)}</p></div>
    {_status_chip(findings)}
  </div>
  {cards}
</div>""", unsafe_allow_html=True)


def _before_after(result: AnalysisResult) -> list[tuple[str, str, str]]:
    tiles = []
    pred, steps = result.prediction, result.signals.steps
    for axis, sp in pred.steps.items():
        if sp.is_model:
            now = steps[axis]
            rise_now = f" · {now.rise_time_ms:.0f} ms" if now.rise_time_ms is not None else ""
            rise_after = f" · {sp.rise_after_ms:.0f} ms" if sp.rise_after_ms is not None else ""
            tiles.append((f"{AXIS_FR[axis]} — dépassement · montée (simulé)",
                          f"{now.overshoot_pct:.0f} %{rise_now}", f"{sp.overshoot_after_pct:.0f} %{rise_after}"))
    filters = pred.filters
    if filters is not None:
        lag = result.signals.phase_lag
        for change in filters.changes:
            if change.kind == "gyro" and lag is not None and filters.lag_after_ms is not None:
                tiles.append(("Retard gyro mesuré (brut → filtré)", f"{lag.lag_ms:.2f} ms", f"{filters.lag_after_ms:.2f} ms"))
            else:
                label = "Retard lowpass gyro (modèle PT1)" if change.kind == "gyro" else "Retard lowpass D (modèle PT1)"
                tiles.append((label, f"{change.delay_before_ms:.2f} ms", f"{change.delay_after_ms:.2f} ms"))
        if filters.dterm_noise_change_pct is not None and result.signals.dterm_noise:
            noise = result.signals.dterm_noise.rms
            tiles.append(("Bruit D vers moteurs", f"{noise:.1f}", f"{noise * (1 + filters.dterm_noise_change_pct / 100):.1f}"))
    comp = result.cli.change("vbat_sag_compensation")
    if comp is not None:
        tiles.append(("vbat_sag_compensation", str(comp.before), str(comp.after)))
    return tiles


def _rates_note() -> None:
    st.markdown(
        '<div class="bc-note">💡 <b>Rates ou PID ?</b> Les Rates ne règlent que la <i>sensibilité des sticks</i> '
        "(combien de degrés par seconde pour un mouvement de stick). Ils ne corrigent ni tremblements, ni bruit, "
        "ni propwash : ce sont les <b>Filtres</b> et les <b>PID</b> qui corrigent le comportement physique du drone.</div>",
        unsafe_allow_html=True)


def _mechanical(result: AnalysisResult) -> None:
    findings = result.diagnosis.of_pillar(PILLAR_MECHANICAL)
    if not findings:
        st.markdown('<div class="bc-secondary">⚙️ <b>Secondaire — mécanique moteurs :</b> aucun écart notable '
                    "entre les moteurs.</div>", unsafe_allow_html=True)
        return
    items = " ".join(f"<b>{escape(f.title)}</b> — {escape(f.explanation)} {escape(f.advice)}" for f in findings)
    st.markdown(f'<div class="bc-secondary">⚙️ <b>Secondaire — mécanique moteurs :</b> {items} '
                "<i>N'empêche aucune correction Filtres / PID.</i></div>", unsafe_allow_html=True)


def _advanced_item(finding: Finding) -> str:
    command = (f'<div class="bc-adv-cmd"><span>Commande manuelle (après vérification)</span>'
               f"<code>{escape(finding.manual_command)}</code></div>") if finding.manual_command else ""
    metric = f'<div class="bc-metric">{escape(finding.metric)}</div>' if finding.metric else ""
    return (f'<div class="bc-adv-item"><h5>{escape(finding.title)}</h5><p>{escape(finding.explanation)}</p>'
            f'{metric}<div class="bc-advice">👉 {escape(finding.advice)}</div>{command}</div>')


def _advanced(result: AnalysisResult) -> None:
    items = result.diagnosis.of_pillar(PILLAR_ADVANCED)
    body = "".join(_advanced_item(f) for f in items) or (
        '<p class="bc-adv-empty">Aucun conseil avancé pour ce vol : filtre RPM, Dynamic Idle et Thrust Linear '
        "sont cohérents avec ce que montre le log.</p>")
    st.markdown(f"""
<div class="bc-pillar bc-adv">
  <div class="bc-pillar-head">
    <div><div class="bc-eyebrow">Conseils avancés · réglages manuels</div>
      <h4>🧪 Filtre RPM, Dynamic Idle & Thrust Linear</h4>
      <p>Ces réglages dépendent de votre matériel (firmware des ESC, moteurs). Ils ne sont <b>jamais</b> ajoutés au
      bloc CLI automatique : vérifiez les prérequis, puis appliquez-les vous-même, un à la fois.</p></div>
    <span class="bc-chip" style="color:#93a1b0;border-color:#93a1b0">{len(items)} conseil(s)</span>
  </div>
  {body}
</div>""", unsafe_allow_html=True)


def render(result: AnalysisResult) -> None:
    tiles = _before_after(result)
    if tiles:
        section("Avant / après en un coup d'œil", "valeurs mesurées sur ce vol → prédites après le correctif")
        before_after_tiles(tiles)
    section("Diagnostic Tuning & Stabilité", "priorité 1 : tremblements, bruit, propwash, réactivité, moteurs")
    if needs_rates_note(result.diagnosis):
        _rates_note()
    for pillar, eyebrow, title, role in PILLARS:
        _pillar(result, pillar, eyebrow, title, role)
    _advanced(result)
    _mechanical(result)

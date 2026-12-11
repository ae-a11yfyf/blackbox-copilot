"""Ready-to-paste CLI block + the commented table (current -> new | expected gain | risk)."""

from __future__ import annotations

import json
from html import escape

import streamlit as st

from core.models import CliChange
from pipeline import AnalysisResult
from ui.components import section


def _copy_button(text: str) -> None:
    # JSON-encoded with every "<" escaped: the text cannot alter the <script> block.
    payload = json.dumps(text).replace("<", "\\u003c")
    st.iframe(f"""
<button id="copy" style="width:100%;padding:.75rem 1rem;border-radius:10px;border:none;cursor:pointer;
  background:#22d3a6;color:#06231c;font-weight:700;font-size:1rem;font-family:Segoe UI,system-ui,sans-serif">
  📋 Copier le bloc CLI</button>
<script>
const text = {payload};
const btn = document.getElementById("copy");
function done(ok) {{
  btn.textContent = ok ? "✅ Copié ! Collez-le dans l'onglet CLI puis Entrée" : "Sélectionnez le bloc ci-dessous et copiez-le (Ctrl+C)";
  setTimeout(() => btn.textContent = "📋 Copier le bloc CLI", 3500);
}}
function fallback() {{
  const area = document.createElement("textarea");
  area.value = text; document.body.appendChild(area); area.select();
  let ok = false; try {{ ok = document.execCommand("copy"); }} catch (e) {{ ok = false; }}
  area.remove(); done(ok);
}}
btn.addEventListener("click", () => {{
  if (navigator.clipboard && window.isSecureContext) {{
    navigator.clipboard.writeText(text).then(() => done(true), fallback);
  }} else {{ fallback(); }}
}});
</script>""", height=58)


def _row(change: CliChange, effect: str) -> str:
    effect_html = f'<span class="bc-effect">{escape(effect)}</span>' if effect else ""
    return (f'<tr><td class="bc-cmd">set {escape(change.command_name)}</td>'
            f'<td class="bc-val">{escape(str(change.before))} → <b>{escape(str(change.after))}</b></td>'
            f"<td>{escape(change.gain)}{effect_html}</td>"
            f'<td class="bc-risk">{escape(change.risk)}</td></tr>')


def _commented_table(result: AnalysisResult) -> None:
    effects = result.prediction.effects
    rows = "".join(_row(c, effects.get(c.param, "")) for c in result.cli.changes)
    st.markdown(f"""
<table class="bc-table">
  <thead><tr><th>Commande</th><th>Actuel → Nouveau</th><th>Gain attendu en vol</th><th>Risque éventuel</th></tr></thead>
  <tbody>{rows}</tbody>
</table>""", unsafe_allow_html=True)


def render(result: AnalysisResult) -> None:
    plan = result.cli
    section("Correctif Betaflight prêt à coller", "chaque ligne part de votre config actuelle, ±20 % max par vol")
    _copy_button(plan.text)
    st.code(plan.text, language="bash")
    st.download_button("⬇️ Télécharger (.txt)", plan.text, file_name="blackbox_copilot_cli.txt", mime="text/plain")
    if plan.changes:
        st.markdown('<div class="bc-eyebrow" style="margin-top:1rem">Tableau CLI commenté</div>',
                    unsafe_allow_html=True)
        _commented_table(result)
        with st.expander("Pourquoi chaque changement ? (règle déclenchée)"):
            for change in plan.changes:
                st.markdown(f"- `{change.command_name}` — {change.reason}")
    else:
        st.success("Aucun paramètre à modifier : la configuration est déjà cohérente avec ce vol.", icon="✅")
    st.caption("Après avoir collé le bloc : faites un vol de test, touchez les moteurs après 30 s, puis analysez le "
               "nouveau log pour l'itération suivante. Filtre RPM, Dynamic Idle et Thrust Linear ne sont jamais "
               "dans ce bloc : voir la carte « Conseils avancés ».")

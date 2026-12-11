"""Sub-tab « Export »: compact tuning report as JSON or Markdown (for a tuning
history, or to ask a targeted diagnosis). The preview is shown as code, never
rendered as markdown, because it contains text read from the log file."""

from __future__ import annotations

import re

import streamlit as st

from core.report import build_report, report_json, report_markdown
from pipeline import AnalysisResult
from ui.components import section


def _file_stem(result: AnalysisResult) -> str:
    stem = result.log.source_name.rsplit(".", 1)[0]
    return re.sub(r"[^A-Za-z0-9_-]+", "_", stem)[:60] or "vol"


def render(result: AnalysisResult) -> None:
    section("📤 Rapport de tuning", "métriques clés, pics fréquentiels, réglages du log et correctif")
    report = build_report(result)
    markdown, json_text = report_markdown(report), report_json(report)
    stem = _file_stem(result)
    cols = st.columns(2)
    cols[0].download_button("⬇️ Rapport Markdown (.md)", markdown, file_name=f"rapport_{stem}.md",
                            mime="text/markdown", width="stretch", type="primary")
    cols[1].download_button("⬇️ Données JSON (.json)", json_text, file_name=f"rapport_{stem}.json",
                            mime="application/json", width="stretch")
    st.caption("Le Markdown se lit tel quel ou se colle dans une conversation avec une IA (une demande type est incluse "
               "à la fin). Le JSON garde toutes les valeurs pour votre historique ou un outil externe.")
    with st.expander("Aperçu du rapport Markdown", expanded=True):
        st.code(markdown, language="markdown")
    with st.expander("Aperçu JSON"):
        st.code(json_text, language="json")

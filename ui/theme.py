"""Design tokens and global CSS ("engineering studio": dark, structured cards,
careful typography, monospace numbers). System fonts only: nothing is fetched
from the internet."""

from __future__ import annotations

SURFACE = "#121821"
SURFACE_RAISED = "#17202b"
SURFACE_DEEP = "#0b0f14"
BORDER = "#243041"
TEXT = "#e6edf3"
TEXT_MUTED = "#93a1b0"
ACCENT = "#22d3a6"

# Chart roles (dark-mode categorical slots, fixed order).
SERIES = ("#338ced", "#e76624", "#00a888", "#d28e05")
RAW_COLOR = SERIES[0]  # before the filters
CURRENT_COLOR = SERIES[1]  # what the drone does today
AFTER_COLOR = "#3fd17a"  # predicted after the correction (always dashed)

STATUS_GOOD = "#0aac23"
STATUS_WARNING = "#fbb315"
STATUS_CRITICAL = "#dc3c3d"

SEVERITY_STYLE = {
    "critique": {"color": STATUS_CRITICAL, "icon": "⛔", "label": "Critique"},
    "ameliorer": {"color": STATUS_WARNING, "icon": "⚠️", "label": "À améliorer"},
    "optimal": {"color": STATUS_GOOD, "icon": "✅", "label": "Optimal"},
}

FONT_SANS = "Inter, 'Segoe UI Variable Text', 'Segoe UI', system-ui, -apple-system, sans-serif"
FONT_MONO = "'JetBrains Mono', 'Cascadia Mono', 'SF Mono', Consolas, monospace"


def score_color(score: int) -> str:
    if score >= 80:
        return STATUS_GOOD
    if score >= 55:
        return STATUS_WARNING
    return STATUS_CRITICAL


CSS = f"""
<style>
html, body, [class*="css"], .stMarkdown, .stTabs, button, input, textarea {{ font-family: {FONT_SANS}; }}
.block-container {{ padding-top: 3.4rem; max-width: 1240px; }}
#MainMenu, footer {{ visibility: hidden; }}
code, .bc-mono {{ font-family: {FONT_MONO}; }}
div[data-testid="stTabs"] > div[role="tablist"] button p {{ font-size: 1.0rem; font-weight: 600; letter-spacing: -.005em; }}

/* hero */
.bc-hero {{ text-align: center; padding: 1.2rem 0 .4rem; }}
.bc-hero h1 {{ font-size: 2.5rem; font-weight: 760; letter-spacing: -0.03em; margin-bottom: .25rem; }}
.bc-hero h1 span {{ color: {ACCENT}; }}
.bc-hero p {{ color: {TEXT_MUTED}; font-size: 1.05rem; margin: 0; }}
.bc-steps {{ display: flex; justify-content: center; gap: 2rem; margin: 1.4rem 0 1.2rem; flex-wrap: wrap; }}
.bc-step {{ color: {TEXT_MUTED}; font-size: .93rem; }}
.bc-step b {{ display: inline-flex; width: 1.55rem; height: 1.55rem; border-radius: 50%; align-items: center;
  justify-content: center; background: {SURFACE}; border: 1px solid {BORDER}; color: {TEXT}; margin-right: .45rem;
  font-size: .82rem; }}

/* eyebrow + section titles */
.bc-eyebrow {{ font-size: .7rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: {TEXT_MUTED}; }}
.bc-section {{ display: flex; align-items: baseline; gap: .7rem; margin: 1.8rem 0 .9rem; padding-bottom: .45rem;
  border-bottom: 1px solid {BORDER}; }}
.bc-section .bc-section-title {{ font-size: 1.25rem; font-weight: 700; letter-spacing: -.01em; color: {TEXT}; }}
.bc-section span {{ color: {TEXT_MUTED}; font-size: .88rem; }}

/* banner */
.bc-banner {{ display: grid; grid-template-columns: 1fr auto; gap: 1.5rem; align-items: center;
  background: linear-gradient(135deg, {SURFACE} 0%, #0f1a1f 100%); border: 1px solid {BORDER};
  border-radius: 14px; padding: 1.15rem 1.4rem; margin-bottom: 1rem; }}
.bc-banner .bc-title {{ font-size: 1.3rem; font-weight: 700; letter-spacing: -.01em; margin-top: .2rem; }}
.bc-banner .bc-sub {{ color: {TEXT_MUTED}; font-size: .88rem; margin-top: .25rem; }}
.bc-score {{ text-align: center; min-width: 150px; }}
.bc-score .bc-num {{ font-family: {FONT_MONO}; font-size: 2.5rem; font-weight: 700; line-height: 1; }}
.bc-score .bc-num small {{ font-size: .95rem; color: {TEXT_MUTED}; font-weight: 500; }}
.bc-bar {{ height: 5px; background: {BORDER}; border-radius: 3px; margin-top: .55rem; overflow: hidden; }}
.bc-bar div {{ height: 100%; border-radius: 3px; }}

/* before / after tiles */
.bc-ba-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(255px, 1fr)); gap: .7rem; }}
.bc-ba {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; padding: .75rem .9rem; }}
.bc-ba .bc-ba-label {{ color: {TEXT_MUTED}; font-size: .78rem; }}
.bc-ba .bc-ba-values {{ font-family: {FONT_MONO}; font-size: .94rem; margin-top: .25rem; white-space: nowrap; }}
.bc-ba .bc-before {{ color: {CURRENT_COLOR}; }}
.bc-ba .bc-after {{ color: {AFTER_COLOR}; font-weight: 700; }}
.bc-ba .bc-after-bad {{ color: {STATUS_WARNING}; font-weight: 700; }}
.bc-ba .bc-after-neutral {{ color: {TEXT}; font-weight: 700; }}
.bc-ba .bc-arrow {{ color: {TEXT_MUTED}; margin: 0 .35rem; }}

/* pillars */
.bc-pillar {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; padding: .9rem 1.1rem .4rem;
  margin-bottom: 1rem; }}
.bc-pillar-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: .6rem; }}
.bc-pillar-head h4 {{ margin: .1rem 0 .15rem; font-size: 1.08rem; font-weight: 700; padding: 0; }}
.bc-pillar-head p {{ margin: 0; color: {TEXT_MUTED}; font-size: .86rem; line-height: 1.4; max-width: 760px; }}
.bc-chip {{ white-space: nowrap; font-size: .75rem; font-weight: 700; padding: .2rem .6rem; border-radius: 999px;
  border: 1px solid; }}

/* finding cards */
.bc-card {{ background: {SURFACE_RAISED}; border: 1px solid {BORDER}; border-left: 3px solid; border-radius: 9px;
  padding: .75rem 1rem; margin-bottom: .65rem; }}
.bc-card .bc-tag {{ font-size: .68rem; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; }}
.bc-card h5 {{ margin: .2rem 0 .3rem; font-size: 1rem; font-weight: 650; padding: 0; }}
.bc-card p {{ margin: 0 0 .3rem; color: {TEXT}; font-size: .9rem; line-height: 1.45; }}
.bc-card .bc-metric, .bc-adv-item .bc-metric {{ color: {TEXT_MUTED}; font-size: .78rem; font-family: {FONT_MONO}; }}
.bc-card .bc-advice, .bc-adv-item .bc-advice {{ color: {TEXT_MUTED}; font-size: .86rem; margin-top: .3rem; }}

/* pedagogy under charts */
.bc-explain {{ border: 1px solid {BORDER}; border-radius: 10px; background: {SURFACE}; margin: -.2rem 0 1.6rem;
  padding: .2rem 0; }}
.bc-explain div {{ display: grid; grid-template-columns: 230px 1fr; gap: .8rem; padding: .5rem 1rem;
  font-size: .9rem; line-height: 1.45; }}
.bc-explain div + div {{ border-top: 1px solid {BORDER}; }}
.bc-explain b {{ color: {TEXT_MUTED}; font-weight: 600; font-size: .82rem; }}
.bc-explain .bc-fix {{ color: {AFTER_COLOR}; }}

/* advanced advice (manual only) */
.bc-adv {{ border-style: dashed; }}
.bc-adv-item {{ background: {SURFACE_RAISED}; border: 1px solid {BORDER}; border-radius: 9px; padding: .75rem 1rem;
  margin-bottom: .65rem; }}
.bc-adv-item h5 {{ margin: 0 0 .3rem; font-size: 1rem; font-weight: 650; padding: 0; }}
.bc-adv-item p {{ margin: 0 0 .3rem; font-size: .9rem; line-height: 1.45; }}
.bc-adv-cmd {{ display: flex; gap: .7rem; align-items: center; margin-top: .45rem; flex-wrap: wrap; }}
.bc-adv-cmd span {{ color: {TEXT_MUTED}; font-size: .78rem; }}
.bc-adv-cmd code {{ font-family: {FONT_MONO}; font-size: .84rem; background: {SURFACE_DEEP}; color: {TEXT};
  border: 1px solid {BORDER}; border-radius: 6px; padding: .15rem .5rem; }}
.bc-adv-empty {{ color: {TEXT_MUTED}; font-size: .88rem; }}

/* notes */
.bc-note {{ background: rgba(51,140,237,.08); border: 1px solid rgba(51,140,237,.35); border-radius: 10px;
  padding: .7rem 1rem; font-size: .9rem; margin: .4rem 0 1rem; }}
.bc-secondary {{ border: 1px dashed {BORDER}; border-radius: 10px; padding: .55rem .9rem; color: {TEXT_MUTED};
  font-size: .85rem; margin: .4rem 0 1rem; }}
.bc-secondary b {{ color: {TEXT}; font-weight: 600; }}

/* commented CLI table */
.bc-table {{ width: 100%; border-collapse: separate; border-spacing: 0; border: 1px solid {BORDER};
  border-radius: 10px; overflow: hidden; font-size: .87rem; margin: .6rem 0 1rem; }}
.bc-table th {{ text-align: left; background: {SURFACE_RAISED}; color: {TEXT_MUTED}; font-weight: 600;
  font-size: .74rem; text-transform: uppercase; letter-spacing: .07em; padding: .55rem .8rem; }}
.bc-table td {{ padding: .6rem .8rem; border-top: 1px solid {BORDER}; vertical-align: top; line-height: 1.4; }}
.bc-table td.bc-cmd {{ font-family: {FONT_MONO}; font-size: .82rem; white-space: nowrap; }}
.bc-table td.bc-val {{ font-family: {FONT_MONO}; white-space: nowrap; }}
.bc-table .bc-effect {{ display: block; color: {AFTER_COLOR}; font-family: {FONT_MONO}; font-size: .78rem; margin-top: .2rem; }}
.bc-table .bc-risk {{ color: {STATUS_WARNING}; }}
</style>
"""

"""Compact tuning report (JSON or Markdown): key metrics, detected spectral peaks,
flight phases, findings, anomalies, the log's Betaflight settings as `set` lines
and the proposed patch. Meant to keep a tuning history or to ask a targeted
diagnosis (human or AI)."""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

import numpy as np
from scipy.signal import find_peaks

from core.cli_names import cli_name
from core.fleet import log_date
from core.signal_proc import to_db

if TYPE_CHECKING:
    from pipeline import AnalysisResult

REPORT_FORMAT = "blackbox-copilot-report"
REPORT_VERSION = 1
PEAK_MIN_HZ = 20.0
PEAK_MIN_PROMINENCE_DB = 6.0
MAX_PEAKS = 5
PEAK_SERIES = ("gyro_brut_roll", "gyro_filtre_roll", "terme_d_roll")
NOT_A_CLI_SETTING = frozenset({"looptime"})
ON_OFF_SETTINGS = frozenset({"dshot_bidir"})
AI_PROMPT = ("Voici le rapport Blackbox de mon drone FPV (Betaflight). Analyse les métriques, les pics fréquentiels "
             "et les réglages, puis propose des ajustements prudents (±20 % maximum par itération) en expliquant "
             "l'effet attendu en vol.")


def _r(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    value = float(value)
    return None if not math.isfinite(value) else round(value, digits)


def _attr(obj: Any, name: str, digits: int = 2) -> Optional[float]:
    return _r(getattr(obj, name, None), digits) if obj is not None else None


# --------------------------------------------------------------------------- building blocks

def spectral_peaks(freqs: np.ndarray, psd: np.ndarray) -> list[dict]:
    """Most prominent peaks (>= 6 dB above their surroundings) above 20 Hz."""
    sel = freqs >= PEAK_MIN_HZ
    level = to_db(psd[sel])
    idx, props = find_peaks(level, prominence=PEAK_MIN_PROMINENCE_DB)
    order = np.argsort(props["prominences"])[::-1][:MAX_PEAKS]
    return sorted(({"freq_hz": _r(freqs[sel][idx[k]], 1), "level_db": _r(level[idx[k]], 1),
                    "prominence_db": _r(props["prominences"][k], 1)} for k in order), key=lambda p: p["freq_hz"])


def config_set_lines(config: dict, firmware: str) -> list[str]:
    lines = []
    for key in sorted(config):
        if key in NOT_A_CLI_SETTING:
            continue
        value = config[key]
        text = ("ON" if value else "OFF") if key in ON_OFF_SETTINGS else (
            str(int(value)) if float(value).is_integer() else f"{value:g}")
        lines.append(f"set {cli_name(key, firmware)} = {text}")
    return lines


def _metrics(result: "AnalysisResult") -> dict:
    s, ins = result.signals, result.insights
    bat, link, mh = s.battery, ins.link, ins.motor_health
    return {
        "phase_lag_ms": _attr(s.phase_lag, "lag_ms"),
        "dterm_noise_rms": _r(s.dterm_noise.rms) if s.dterm_noise else None,
        "resonance": {"freq_hz": _attr(s.resonance, "freq_hz", 1), "prominence_db": _attr(s.resonance, "prominence_db", 1),
                      "fixed": s.resonance.is_fixed} if s.resonance else None,
        "step_response": {axis: {"rise_ms": _r(st.rise_time_ms, 1), "overshoot_pct": _r(st.overshoot_pct, 1),
                                 "bounceback_pct": _r(st.bounceback_pct, 1), "segments": st.segments}
                          for axis, st in s.steps.items()},
        "stick_snaps": {a.axis: {"releases": a.releases, "bounce_median_pct": _r(a.bounce_median_pct, 1),
                                 "micro_osc_pct": _r(a.osc_median_pct, 1), "overshoot_median_pct": _r(a.overshoot_median_pct, 1)}
                        for a in ins.oscillations.axes} if ins.oscillations else None,
        "propwash": {"events": len(s.propwash.events), "ratio": _r(s.propwash.ratio),
                     "freq_hz": [_r(p.freq_hz, 0) for p in ins.oscillations.propwash] if ins.oscillations else []}
        if s.propwash else None,
        "battery": {"cells": bat.cells, "rint_mohm": _attr(bat, "rint_mohm", 1), "rint_mohm_cell": _attr(bat, "rint_mohm_cell", 1),
                    "sag_pct": _r(bat.sag_pct, 1), "v_rest_start": _attr(bat, "v_rest_start"), "v_min_load": _r(bat.v_min_load),
                    "v_rest_end": _attr(bat, "v_rest_end"), "recommended_sag_comp": bat.recommended_sag_comp} if bat else None,
        "motors": {"vibration_excess_db": [_r(x, 1) for x in s.motors.excess_db],
                   "mean_output_pct": [_r(x, 1) for x in s.motors.mean_output_pct],
                   "spread_mean_pct": _attr(mh, "spread_mean_pct", 1),
                   "saturation_pct": _r(s.power.saturation_pct, 2) if s.power else None,
                   "current_voltage_r": _r(mh.current_voltage.correlation, 3) if mh and mh.current_voltage else None}
        if s.motors else None,
        "link": {"source": link.source, "min": _r(link.primary_min, 1), "p5": _r(link.primary_p5, 1),
                 "time_below_threshold_pct": _r(link.time_below_warn_pct, 2),
                 "drops": [{"start_s": _r(d.start_s, 2), "duration_s": _r(d.duration_s, 2), "worst": _r(d.worst, 1),
                            "kind": d.kind} for d in link.drops]} if link else None,
    }


def build_report(result: "AnalysisResult") -> dict:
    log, ins = result.log, result.insights
    spectrum = result.signals.spectrum
    peaks = {k: spectral_peaks(spectrum.freqs, spectrum.psd[k]) for k in PEAK_SERIES
             if spectrum is not None and k in spectrum.psd}
    return {
        "format": REPORT_FORMAT, "version": REPORT_VERSION,
        "generated_at": datetime.now().replace(microsecond=0).isoformat(),
        "log": {"file": log.source_name, "firmware": log.firmware, "craft": log.craft_name, "date": log_date(log.headers),
                "duration_s": _r(log.duration_s, 1), "sample_rate_hz": _r(log.fs, 0), "debug_mode": log.debug_mode},
        "drone": {"profile": result.profile.label, "cells": result.profile.cells},
        "health_score": result.diagnosis.health_score,
        "coverage_pct": ins.coverage.score_pct if ins.coverage else None,
        "metrics": _metrics(result),
        "phases": [{"phase": st.key, "label": st.label, "duration_s": _r(st.duration_s, 1), "share_pct": _r(st.share_pct, 1),
                    "dterm_noise_rms": _r(st.dterm_noise_rms), "gyro_noise_rms": _r(st.gyro_noise_rms),
                    "osc_rms": _r(st.osc_rms), "motor_mean_pct": _r(st.motor_mean_pct, 1),
                    "saturation_pct": _r(st.saturation_pct, 2), "voltage_mean_v": _r(st.voltage_mean_v)}
                   for st in ins.phases.stats] if ins.phases else [],
        "spectral_peaks": peaks,
        "findings": [{"pillar": f.pillar, "severity": f.severity, "title": f.title, "metric": f.metric}
                     for f in result.diagnosis.findings],
        "anomalies": [{"severity": a.severity, "title": a.title, "detail": a.detail, "time_s": _r(a.time_s, 2)}
                      for a in ins.anomalies.anomalies] if ins.anomalies else [],
        "config_cli": config_set_lines(dict(log.config), log.firmware),
        "proposed_patch": [{"param": c.command_name, "before": c.before, "after": c.after, "gain": c.gain, "risk": c.risk}
                           for c in result.cli.changes],
        "cli_block": result.cli.text,
    }


def report_json(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- markdown

def _fmt(value: Any, unit: str = "") -> str:
    return "—" if value is None else f"{value}{unit}"


def _metric_rows(m: dict) -> list[str]:
    rows = [("Retard gyro (brut → filtré)", _fmt(m["phase_lag_ms"], " ms")),
            ("Bruit terme D > 150 Hz", _fmt(m["dterm_noise_rms"]))]
    if m["resonance"]:
        rows.append(("Résonance châssis", f"{m['resonance']['freq_hz']} Hz (+{m['resonance']['prominence_db']} dB)"))
    for axis, st in m["step_response"].items():
        rows.append((f"Step response {axis}", f"montée {_fmt(st['rise_ms'], ' ms')}, dépassement {_fmt(st['overshoot_pct'], ' %')}"))
    for axis, sn in (m["stick_snaps"] or {}).items():
        rows.append((f"Rebond coups de stick {axis}", f"{_fmt(sn['bounce_median_pct'], ' %')} ({sn['releases']} arrêts)"))
    if m["propwash"]:
        rows.append(("Propwash", f"×{m['propwash']['ratio']} sur {m['propwash']['events']} remises de gaz"))
    if m["battery"]:
        b = m["battery"]
        rows.append(("Batterie", f"{b['cells']}S, R int {_fmt(b['rint_mohm'], ' mΩ')}, sag {_fmt(b['sag_pct'], ' %')}, "
                                 f"min {_fmt(b['v_min_load'], ' V')}"))
    if m["motors"]:
        rows.append(("Vibration moteurs (dB vs autres)", ", ".join(str(x) for x in m["motors"]["vibration_excess_db"])))
    if m["link"]:
        rows.append(("Lien radio", f"min {_fmt(m['link']['min'], ' %')}, {len(m['link']['drops'])} baisse(s)"))
    return ["| Métrique | Valeur |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows]]


def report_markdown(report: dict) -> str:
    log, m = report["log"], report["metrics"]
    lines = [
        "# Blackbox Co-Pilot — rapport de vol", "",
        f"- **Fichier** : {log['file']} — {log['date']}",
        f"- **Drone** : {report['drone']['profile']} {report['drone']['cells']}S • {log['firmware']}",
        f"- **Log** : {log['duration_s']} s à {log['sample_rate_hz']} Hz • debug_mode {log['debug_mode']}",
        f"- **Note de santé tuning** : {report['health_score']}/100 • log exploitable à {_fmt(report['coverage_pct'], ' %')}",
        "", "## Métriques clés", "", *_metric_rows(m),
    ]
    if report["phases"]:
        lines += ["", "## Phases de vol", "", "| Phase | Durée | Bruit D | Oscill. 20-75 Hz | Moteurs | Saturation | Tension |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {p['label']} | {p['duration_s']} s ({p['share_pct']} %) | {_fmt(p['dterm_noise_rms'])} | "
                  f"{_fmt(p['osc_rms'])} | {_fmt(p['motor_mean_pct'], ' %')} | {_fmt(p['saturation_pct'], ' %')} | "
                  f"{_fmt(p['voltage_mean_v'], ' V')} |" for p in report["phases"]]
    lines += ["", "## Pics fréquentiels détectés", ""]
    for series, peaks in report["spectral_peaks"].items():
        text = ", ".join(f"{p['freq_hz']} Hz (+{p['prominence_db']} dB)" for p in peaks) or "aucun pic marqué"
        lines.append(f"- **{series}** : {text}")
    lines += ["", "## Diagnostic", ""]
    lines += [f"- [{f['pillar']}/{f['severity']}] {f['title']}" + (f" — {f['metric']}" if f["metric"] else "")
              for f in report["findings"]]
    if report["anomalies"]:
        lines += ["", "## Anomalies & sécurité", ""]
        lines += [f"- [{a['severity']}] {a['title']} ({_fmt(a['time_s'], ' s')}) — {a['detail']}" for a in report["anomalies"]]
    lines += ["", "## Réglages Betaflight du log", "", "```", *report["config_cli"], "```",
              "", "## Correctif proposé", "", "```", report["cli_block"], "```",
              "", "## Demande suggérée pour une IA", "", f"> {AI_PROMPT}", ""]
    return "\n".join(lines)

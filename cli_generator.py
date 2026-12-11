"""Betaflight CLI patch generation.

Rules (CLAUDE.md §5): start from header values only, bound every change to
±20 % per iteration, always end with `save`; RPM filter, Dynamic Idle and Thrust Linear are never
emitted (advice only). The secondary mechanical alert
never blocks a change (CLAUDE.md §4.B): it is only added to the change's risk.
Comment lines stay ASCII so any CLI terminal accepts them.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Mapping

from core.cli_notes import PID_INCREASE_FAMILIES, family, note_for
from core.models import GYRO_SCALED, CliChange, CliPlan, Diagnosis, DroneProfile, FlightLog, SignalReport
from core.cli_names import cli_name
from core.thresholds import OVERSHOOT_LOW_PCT, OVERSHOOT_MAX_PCT

MAX_STEP_RATIO = 0.20
MAX_STEP_PERCENT_POINTS = 20  # for 0-100 % parameters such as vbat_sag_compensation
FILTER_STEP_HZ = 15
P_CUT = 0.10
D_BOOST = 0.10
FF_BOOST = 0.12
P_BOOST = 0.08
SAG_COMP_MIN_GAP = 10


@dataclass(frozen=True)
class _Proposal:
    param: str
    target: float
    reason: str


def bounded(current: float, target: float) -> int:
    """Round `target` to an integer CLI value that stays within ±20 % of `current`
    (rounding can never push it past the bound)."""
    lo, hi = current * (1 - MAX_STEP_RATIO), current * (1 + MAX_STEP_RATIO)
    return int(min(max(round(target), math.ceil(lo)), math.floor(hi)))


# --------------------------------------------------------------------------- rules

def _filter_proposals(config: Mapping[str, float], signals: SignalReport, profile: DroneProfile) -> list[_Proposal]:
    noise = signals.dterm_noise.rms if signals.dterm_noise else None
    lag = signals.phase_lag.lag_ms if signals.phase_lag else None
    if noise is None:
        return []
    if noise >= profile.dterm_noise_high:
        return [_Proposal("dterm_lpf1_dyn_min_hz", config["dterm_lpf1_dyn_min_hz"] - FILTER_STEP_HZ,
                          f"Bruit D élevé ({noise:.1f}) : filtre D abaissé pour protéger les moteurs")] \
            if config.get("dterm_lpf1_dyn_min_hz") else []
    if lag is not None and noise <= profile.dterm_noise_low and lag > profile.latency_target_ms:
        reason = f"Bruit D bas ({noise:.1f}) et retard {lag:.1f} ms > {profile.latency_target_ms} ms : filtres allégés"
        return [
            _Proposal(param, config[param] + FILTER_STEP_HZ, reason)
            for param in ("dterm_lpf1_dyn_min_hz", "gyro_lpf1_dyn_min_hz")
            if config.get(param)  # 0 = dynamic filter disabled: left untouched
        ]
    return []


def _axis_proposals(axis: str, config: Mapping[str, float], signals: SignalReport,
                    profile: DroneProfile, prefer_p_cut: bool) -> list[_Proposal]:
    step = signals.steps.get(axis)
    if step is None:
        return []
    p, d, f = f"p_{axis}", f"d_{axis}", f"f_{axis}"
    if step.overshoot_pct > OVERSHOOT_MAX_PCT:
        why = f"Dépassement {step.overshoot_pct:.0f} % > {OVERSHOOT_MAX_PCT:.0f} %"
        if prefer_p_cut or not config.get(d):
            return [_Proposal(p, config[p] * (1 - P_CUT), f"{why} : P -10 %")] if config.get(p) else []
        proposals = [_Proposal(d, config[d] * (1 + D_BOOST), f"{why} : D +10 %")]
        for linked in (f"d_min_{axis}", f"d_max_{axis}"):  # keep the dynamic-D ratio
            if config.get(linked):
                proposals.append(_Proposal(linked, config[linked] * (1 + D_BOOST), f"{why} : {linked} suit le D (+10 %)"))
        return proposals
    rise = step.rise_time_ms
    if rise is not None and rise > profile.rise_time_target_ms[1] and step.overshoot_pct < OVERSHOOT_LOW_PCT:
        why = f"Montée {rise:.0f} ms > {profile.rise_time_target_ms[1]:.0f} ms sans dépassement"
        return [
            _Proposal(param, config[param] * (1 + boost), f"{why} : {label}")
            for param, boost, label in ((f, FF_BOOST, "FeedForward +12 %"), (p, P_BOOST, "P +8 %"))
            if config.get(param)
        ]
    return []


def _sag_proposal(config: Mapping[str, float], signals: SignalReport) -> list[_Proposal]:
    """Only power-related automatic change. Dynamic Idle, RPM filter and Thrust Linear are
    hardware-dependent: they live in the « Conseils avancés » card, never in this block."""
    proposals = []
    bat = signals.battery
    current = config.get("vbat_sag_compensation")
    if bat is not None and current is not None and bat.recommended_sag_comp is not None \
            and bat.recommended_sag_comp - current >= SAG_COMP_MIN_GAP:
        proposals.append(_Proposal(
            "vbat_sag_compensation", bat.recommended_sag_comp,
            f"Tension à pleine charge {bat.v_load_start:.2f} V → {bat.v_load_end:.2f} V au fil du vol"))
    return proposals


# --------------------------------------------------------------------------- assembly

def _apply_bounds(proposal: _Proposal, before: float) -> int:
    if proposal.param == "vbat_sag_compensation":
        step = max(-MAX_STEP_PERCENT_POINTS, min(MAX_STEP_PERCENT_POINTS, proposal.target - before))
        return int(round(min(100, max(0, before + step))))
    return bounded(before, proposal.target)


def _keep_filter_order(param: str, value: int, config: Mapping[str, float]) -> int:
    """A dynamic lowpass min cutoff must stay at or below its max cutoff."""
    if param.endswith("_dyn_min_hz"):
        max_value = config.get(param.replace("_min_hz", "_max_hz"))
        if max_value:
            return min(value, int(max_value))
    return value


def _mechanical_warning(diagnosis: Diagnosis, signals: SignalReport) -> str:
    if not diagnosis.mechanical_alert or signals.motors is None:
        return ""
    motors = sorted({*signals.motors.noisy_motors, *signals.motors.overworked_motors})
    names = ", ".join(str(i + 1) for i in motors)
    return f"Moteur {names} à vérifier (alerte mécanique) : changez l'hélice avant de voler fort"


def _change(proposal: _Proposal, before: float, after: int, mech_warning: str, firmware: str) -> CliChange:
    note = note_for(proposal.param, before, after)
    risk = note.risk
    if mech_warning and after > before and family(proposal.param) in PID_INCREASE_FAMILIES:
        risk = f"{risk} • {mech_warning}"
    return CliChange(param=proposal.param, before=int(round(before)), after=after, reason=proposal.reason,
                     gain=note.gain, risk=risk, comment=note.comment,
                     cli_param=cli_name(proposal.param, firmware))


def _resolve(proposals: list[_Proposal], config: Mapping[str, float], mech_warning: str,
             firmware: str) -> list[CliChange]:
    changes = []
    for proposal in proposals:
        before = config[proposal.param]
        after = _keep_filter_order(proposal.param, _apply_bounds(proposal, before), config)
        if after != int(round(before)):
            changes.append(_change(proposal, before, after, mech_warning, firmware))
    return changes


def _ascii(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("→", "->")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^ -~]", " ", text)  # printable only: no line can be injected


def _render(changes: list[CliChange], log: FlightLog, profile: DroneProfile) -> str:
    lines = [
        "# Blackbox Co-Pilot - correctif genere automatiquement",
        f"# Drone : {_ascii(profile.headline)}" + (f" - {_ascii(log.firmware)}" if log.firmware else ""),
        "# A coller dans l'onglet CLI de Betaflight Configurator (profil PID actif).",
    ]
    if not changes:
        lines.append("# Aucun changement necessaire : reglages deja coherents.")
    for change in changes:
        lines.append(f"# {_ascii(change.comment)} ({_ascii(str(change.before))} -> {_ascii(str(change.after))})")
        lines.append(f"set {change.command_name} = {change.after}")
    lines.append("save")
    return "\n".join(lines)


def generate_cli(log: FlightLog, profile: DroneProfile, signals: SignalReport, diagnosis: Diagnosis) -> CliPlan:
    config = log.config
    # §5: raise D only when the D-term is clean; medium, high or unknown noise -> cut P instead.
    clean_d = bool(signals.dterm_noise and signals.dterm_noise.rms <= profile.dterm_noise_low)
    proposals = [
        *_filter_proposals(config, signals, profile),
        *_axis_proposals("roll", config, signals, profile, prefer_p_cut=not clean_d),
        *_axis_proposals("pitch", config, signals, profile, prefer_p_cut=not clean_d),
        *_sag_proposal(config, signals),
    ]
    changes = _resolve([p for p in proposals if p.param in config], config, _mechanical_warning(diagnosis, signals),
                       log.firmware)
    if log.debug_mode != GYRO_SCALED:
        note = note_for("debug_mode", None, None)
        changes.append(CliChange(param="debug_mode", before=log.debug_mode, after=GYRO_SCALED,
                                 reason="Gyro brut absent de ce log", gain=note.gain, risk=note.risk,
                                 comment=note.comment))
    return CliPlan(changes=tuple(changes), text=_render(changes, log, profile))

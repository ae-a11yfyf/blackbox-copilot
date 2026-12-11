"""Before / after prediction for every Filter or PID recommendation (CLAUDE.md §7).

Filters: the predicted spectrum is the measured one re-shaped by the ratio of the
new and old PT1 lowpass responses, taken at the cutoff the dynamic filter uses at
the median flight throttle.

PID: a 2nd-order + FeedForward-zero + pure-delay model is least-squares fitted on
the measured step response; the new gains are applied with simple loop-physics
scaling laws (wn ~ sqrt(P), damping ~ D / sqrt(P), FF zero ~ F / P). A poor fit
falls back to an explicitly labelled ideal target curve.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

import numpy as np
from scipy.optimize import least_squares

from core.models import (
    CliPlan,
    DroneProfile,
    FilterChange,
    FilterPrediction,
    FlightLog,
    Prediction,
    SignalReport,
    StepAxis,
    StepPrediction,
)
from core.signal_proc import flight_mask, throttle_pct
from core.step_response import overshoot_pct, rise_time_ms

BETA_D_DAMPING = 0.6  # share of the loop damping attributed to the D term
FIT_WINDOW_S = 0.3
FIT_MIN_R2 = 0.9
IDEAL_ZETA = 0.7
MIN_FF_ZERO_S = 1e-4
NEGLIGIBLE_ZERO_S = 1e-6  # below this the FF zero is numerically 0 (avoids ill-conditioned numerators)
GYRO_NOISE_FROM_HZ = 100.0
DTERM_NOISE_FROM_HZ = 150.0
PID_AXES = ("roll", "pitch")
AXIS_FR = {"roll": "Roll", "pitch": "Pitch"}
# Fit bounds: wn (rad/s), zeta, FF zero time constant (s), delay (s)
_LOWER = (10.0, 0.05, 0.0, 0.0)
_UPPER = (600.0, 2.0, 0.03, 0.03)


@dataclass(frozen=True)
class StepModel:
    wn: float
    zeta: float
    tz: float
    td: float


# --------------------------------------------------------------------------- filters

def effective_cutoff(config: Mapping[str, float], prefix: str, min_hz: float, throttle_frac: float) -> float:
    """Dynamic lowpass cutoff at a given throttle (linear min -> max ramp)."""
    max_hz = config.get(f"{prefix}_dyn_max_hz") or min_hz
    return float(min_hz + max(0.0, max_hz - min_hz) * throttle_frac)


def pt1_power_ratio(freqs: np.ndarray, fc_before: float, fc_after: float) -> np.ndarray:
    """|H_after|^2 / |H_before|^2 for two PT1 lowpass filters."""
    return (1.0 + (freqs / fc_before) ** 2) / (1.0 + (freqs / fc_after) ** 2)


def _band_rms(freqs: np.ndarray, psd: np.ndarray, from_hz: float) -> float:
    df = freqs[1] - freqs[0] if len(freqs) > 1 else 1.0
    return float(np.sqrt(np.sum(psd[freqs >= from_hz]) * df))


def _noise_change_pct(freqs: np.ndarray, before: list[np.ndarray], after: list[np.ndarray],
                      from_hz: float) -> Optional[float]:
    pairs = [(_band_rms(freqs, b, from_hz), _band_rms(freqs, a, from_hz)) for b, a in zip(before, after)]
    pairs = [(b, a) for b, a in pairs if b > 0]
    return float(np.mean([(a / b - 1.0) * 100.0 for b, a in pairs])) if pairs else None


def _median_throttle_frac(log: FlightLog) -> float:
    thr = throttle_pct(log)
    return float(np.median(thr[flight_mask(log)]) / 100.0) if thr is not None else 0.5


def predict_filters(log: FlightLog, signals: SignalReport, cli: CliPlan) -> Optional[FilterPrediction]:
    spectrum = signals.spectrum
    if spectrum is None or len(spectrum.freqs) < 2:
        return None
    thr = _median_throttle_frac(log)
    changes = []
    for kind, prefix in (("gyro", "gyro_lpf1"), ("dterm", "dterm_lpf1")):
        change = cli.change(f"{prefix}_dyn_min_hz")
        if change is not None:
            changes.append(FilterChange(kind=kind,
                                        cutoff_before_hz=effective_cutoff(log.config, prefix, change.before, thr),
                                        cutoff_after_hz=effective_cutoff(log.config, prefix, change.after, thr)))
    d_power = {a: _ratio(cli, f"d_{a}") ** 2 for a in PID_AXES}  # axisD power scales with D^2
    if not changes and all(r == 1.0 for r in d_power.values()):
        return None
    freqs = spectrum.freqs
    ratios = {c.kind: pt1_power_ratio(freqs, c.cutoff_before_hz, c.cutoff_after_hz) for c in changes}
    gyro_ratio = ratios.get("gyro", np.ones_like(freqs))
    dterm_ratio = gyro_ratio * ratios.get("dterm", np.ones_like(freqs))  # D is computed from the filtered gyro
    gyro_before = {a: spectrum.psd[f"gyro_filtre_{a}"] for a in PID_AXES if f"gyro_filtre_{a}" in spectrum.psd}
    dterm_before = {a: spectrum.psd[f"terme_d_{a}"] for a in PID_AXES if f"terme_d_{a}" in spectrum.psd}
    gyro_after = {a: psd * gyro_ratio for a, psd in gyro_before.items()} if "gyro" in ratios else {}
    dterm_after = {a: psd * dterm_ratio * d_power[a] for a, psd in dterm_before.items()}
    gyro_change = next((c for c in changes if c.kind == "gyro"), None)
    lag = signals.phase_lag.lag_ms if signals.phase_lag else None
    return FilterPrediction(
        freqs=freqs, gyro_after=gyro_after, dterm_after=dterm_after, changes=tuple(changes),
        gyro_noise_change_pct=_noise_change_pct(freqs, list(gyro_before.values()), list(gyro_after.values()),
                                                GYRO_NOISE_FROM_HZ) if gyro_after else None,
        dterm_noise_change_pct=_noise_change_pct(freqs, list(dterm_before.values()), list(dterm_after.values()),
                                                 DTERM_NOISE_FROM_HZ),
        lag_after_ms=lag - gyro_change.latency_gain_ms if lag is not None and gyro_change else None,
    )


# --------------------------------------------------------------------------- step response

def _second_order(t: np.ndarray, wn: float, zeta: float) -> tuple[np.ndarray, np.ndarray]:
    """Exact (step, impulse) responses of wn^2 / (s^2 + 2 zeta wn s + wn^2)."""
    if abs(zeta - 1.0) < 1e-6:  # critically damped
        decay = np.exp(-wn * t)
        return 1.0 - decay * (1.0 + wn * t), wn ** 2 * t * decay
    if zeta < 1.0:  # underdamped
        root = np.sqrt(1.0 - zeta ** 2)
        wd = wn * root
        decay = np.exp(-zeta * wn * t)
        step = 1.0 - decay * (np.cos(wd * t) + zeta / root * np.sin(wd * t))
        return step, wn / root * decay * np.sin(wd * t)
    root = np.sqrt(zeta ** 2 - 1.0)  # overdamped: two real poles
    r1, r2 = -wn * (zeta - root), -wn * (zeta + root)
    e1, e2 = np.exp(r1 * t), np.exp(r2 * t)
    return 1.0 + (r2 * e1 - r1 * e2) / (r1 - r2), wn ** 2 * (e1 - e2) / (r1 - r2)


def model_step(t: np.ndarray, model: StepModel) -> np.ndarray:
    """Step response of wn^2 (1 + tz s) / (s^2 + 2 zeta wn s + wn^2), delayed by td.
    Closed form: y(t) = step(t) + tz * impulse(t) (fast enough for least-squares fitting)."""
    step, impulse = _second_order(t, model.wn, model.zeta)
    y = step + model.tz * impulse if model.tz > NEGLIGIBLE_ZERO_S else step
    return np.interp(t - model.td, t, y, left=0.0)


def _initial_guess(t: np.ndarray, y: np.ndarray, tz: float) -> np.ndarray:
    os_frac = max(float(np.max(y)) - 1.0, 0.0)
    zeta = -np.log(os_frac) / np.sqrt(np.pi ** 2 + np.log(os_frac) ** 2) if os_frac > 0.005 else 0.9
    above = np.flatnonzero(y >= 0.9)
    rise = t[above[0]] if above.size else 0.05
    wn = np.clip(2.5 / max(rise, 0.005), _LOWER[0] + 1, _UPPER[0] - 1)
    return np.array([wn, np.clip(zeta, 0.1, 1.9), tz, 0.003])


def fit_step(time_ms: np.ndarray, response: np.ndarray) -> tuple[Optional[StepModel], float]:
    """Return (model, R^2) fitted on the first FIT_WINDOW_S seconds."""
    t = time_ms / 1000.0
    sel = t <= FIT_WINDOW_S
    t, y = t[sel], response[sel]
    sst = float(np.sum((y - y.mean()) ** 2))
    if len(t) < 20 or sst <= 0:
        return None, 0.0
    best = None
    for tz0 in (0.0, 0.005):  # two starts: FF zero and damping can trade off
        try:
            fit = least_squares(lambda x: model_step(t, StepModel(*x)) - y, _initial_guess(t, y, tz0),
                                bounds=(_LOWER, _UPPER), max_nfev=400)
        except (ValueError, np.linalg.LinAlgError):
            continue
        if best is None or fit.cost < best.cost:
            best = fit
    if best is None:
        return None, 0.0
    return StepModel(*best.x), 1.0 - float(np.sum(best.fun ** 2)) / sst


def apply_gains(model: StepModel, rp: float, rd: float, rf: float, delay_gain_s: float) -> StepModel:
    return StepModel(
        wn=model.wn * np.sqrt(rp),
        zeta=model.zeta * (1.0 - BETA_D_DAMPING + BETA_D_DAMPING * rd) / np.sqrt(rp),
        tz=model.tz * rf / rp,
        td=max(0.0, model.td - delay_gain_s),
    )


def ideal_model(rise_target_ms: float) -> StepModel:
    """Critically-tuned reference (zeta = 0.7) reaching 90 % at the target rise time."""
    t = np.linspace(0, 0.2, 2001)
    unit = model_step(t, StepModel(wn=100.0, zeta=IDEAL_ZETA, tz=0.0, td=0.0))
    t90 = t[np.flatnonzero(unit >= 0.9)[0]]
    return StepModel(wn=100.0 * t90 / (rise_target_ms / 1000.0), zeta=IDEAL_ZETA, tz=0.0, td=0.0)


def _ratio(cli: CliPlan, param: str) -> float:
    change = cli.change(param)
    if change is None or not change.before:
        return 1.0
    return float(change.after) / float(change.before)


def predict_step(step: StepAxis, cli: CliPlan, profile: DroneProfile,
                 gyro_delay_gain_ms: float) -> Optional[StepPrediction]:
    axis = step.axis
    rp, rd, rf = (_ratio(cli, f"{k}_{axis}") for k in ("p", "d", "f"))
    if (rp, rd, rf) == (1.0, 1.0, 1.0):
        return None
    t = step.time_ms / 1000.0
    model, r2 = fit_step(step.time_ms, step.response)
    ff_modelled = True
    if model is not None and r2 >= FIT_MIN_R2:
        after = model_step(t, apply_gains(model, rp, rd, rf, gyro_delay_gain_ms / 1000.0))
        is_model = True
        ff_modelled = bool(rf == 1.0 or model.tz >= MIN_FF_ZERO_S)  # a ~0 zero cannot carry an FF change
    else:
        after = model_step(t, ideal_model(float(np.mean(profile.rise_time_target_ms))))
        is_model = False
    return StepPrediction(axis=axis, time_ms=step.time_ms, response_after=after, is_model=is_model, fit_r2=r2,
                          overshoot_after_pct=overshoot_pct(after), rise_after_ms=rise_time_ms(after, step.time_ms),
                          ff_modelled=ff_modelled)


# --------------------------------------------------------------------------- effects for the CLI table

def _filter_effects(filters: Optional[FilterPrediction]) -> dict[str, str]:
    if filters is None:
        return {}
    effects = {}
    for change in filters.changes:
        noise = filters.gyro_noise_change_pct if change.kind == "gyro" else filters.dterm_noise_change_pct
        label = "gyro" if change.kind == "gyro" else "D"
        text = f"Latence {label} {-change.latency_gain_ms:+.2f} ms"
        if noise is not None:
            text += f" • bruit {label} {noise:+.0f} %"
        effects[f"{change.kind}_lpf1_dyn_min_hz"] = text
    return effects


def _step_effects(steps: Mapping[str, StepPrediction], measured: Mapping[str, StepAxis], cli: CliPlan) -> dict[str, str]:
    effects = {}
    for axis, pred in steps.items():
        before = measured[axis]
        if pred.is_model:
            text = f"{AXIS_FR[axis]} : dépassement {before.overshoot_pct:.0f} % → {pred.overshoot_after_pct:.0f} %"
            if before.rise_time_ms is not None and pred.rise_after_ms is not None:
                text += f", montée {before.rise_time_ms:.0f} → {pred.rise_after_ms:.0f} ms"
            if not pred.ff_modelled:
                text += " (effet FeedForward non modélisé sur ce vol)"
        else:
            text = f"{AXIS_FR[axis]} : modèle peu fiable sur ce vol, cible idéale affichée"
        for prefix in ("p", "d", "f", "d_min", "d_max"):
            if cli.change(f"{prefix}_{axis}") is not None:
                effects[f"{prefix}_{axis}"] = text
    return effects


def predict(log: FlightLog, signals: SignalReport, cli: CliPlan, profile: DroneProfile) -> Prediction:
    filters = predict_filters(log, signals, cli)
    gyro_change = filters.change("gyro") if filters else None
    delay_gain = gyro_change.latency_gain_ms if gyro_change else 0.0
    steps = {}
    for axis in PID_AXES:
        if axis in signals.steps:
            pred = predict_step(signals.steps[axis], cli, profile, delay_gain)
            if pred is not None:
                steps[axis] = pred
    effects = {**_filter_effects(filters), **_step_effects(steps, signals.steps, cli)}
    return Prediction(filters=filters, steps=steps, effects=effects)

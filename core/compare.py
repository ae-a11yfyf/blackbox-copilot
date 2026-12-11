"""Flight A vs flight B comparison (e.g. before / after a prop, PID or filter
change): numeric deltas per pillar with a better / worse verdict, and the
Betaflight settings that differ between the two logs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

import numpy as np

if TYPE_CHECKING:
    from pipeline import AnalysisResult

STABLE_PCT = 3.0  # |change| below this is "stable"
GYRO_NOISE_FROM_HZ = 100.0
DTERM_NOISE_FROM_HZ = 150.0
BETTER, WORSE, STABLE, INFO = "mieux", "moins bien", "stable", "—"
# Smallest meaningful change per unit (below: measurement noise).
ABS_TOLERANCE = {"/100": 2.0, "ms": 0.1, "%": 0.5, "×": 0.1, "dB": 1.0, "mΩ/cell": 2.0, "V/cell": 0.02,
                 "": 0.02}


@dataclass(frozen=True)
class MetricDelta:
    group: str
    label: str
    unit: str
    a: Optional[float]
    b: Optional[float]
    lower_is_better: Optional[bool]  # None: informational only
    decimals: int = 1
    abs_tol: float = 0.0  # |delta| at or below this is "stable" whatever the relative change

    @property
    def delta(self) -> Optional[float]:
        return None if self.a is None or self.b is None else self.b - self.a

    @property
    def delta_pct(self) -> Optional[float]:
        if self.delta is None or not self.a:
            return None
        return self.delta / abs(self.a) * 100.0

    @property
    def verdict(self) -> str:
        if self.delta is None or self.lower_is_better is None:
            return INFO
        pct = self.delta_pct
        if abs(self.delta) <= self.abs_tol or (pct is not None and abs(pct) < STABLE_PCT):
            return STABLE
        improved = self.delta < 0 if self.lower_is_better else self.delta > 0
        return BETTER if improved else WORSE


@dataclass(frozen=True)
class ConfigChange:
    param: str
    a: Optional[float]
    b: Optional[float]


@dataclass(frozen=True)
class Comparison:
    metrics: tuple[MetricDelta, ...]
    config_changes: tuple[ConfigChange, ...]
    warnings: tuple[str, ...]

    @property
    def better(self) -> int:
        return sum(m.verdict == BETTER for m in self.metrics)

    @property
    def worse(self) -> int:
        return sum(m.verdict == WORSE for m in self.metrics)


# --------------------------------------------------------------------------- metric extraction

def band_rms(result: "AnalysisResult", key: str, from_hz: float) -> Optional[float]:
    """Mean RMS (roll & pitch) of a spectrum series above `from_hz`."""
    spectrum = result.signals.spectrum
    if spectrum is None or len(spectrum.freqs) < 2:
        return None
    df = spectrum.freqs[1] - spectrum.freqs[0]
    sel = spectrum.freqs >= from_hz
    values = [float(np.sqrt(np.sum(spectrum.psd[f"{key}_{axis}"][sel]) * df))
              for axis in ("roll", "pitch") if f"{key}_{axis}" in spectrum.psd]
    return float(np.mean(values)) if values else None


def _get(fn: Callable[[], Optional[float]]) -> Optional[float]:
    try:
        value = fn()
    except (AttributeError, KeyError, TypeError, IndexError):
        return None
    return None if value is None or not np.isfinite(value) else float(value)


def _step(result: "AnalysisResult", axis: str, attr: str) -> Optional[float]:
    step = result.signals.steps.get(axis)
    return getattr(step, attr) if step is not None else None


def _snap(result: "AnalysisResult", axis: str) -> Optional[float]:
    osc = result.insights.oscillations
    summary = osc.axis(axis) if osc else None
    return summary.bounce_median_pct if summary else None


def _cell_min(result: "AnalysisResult") -> Optional[float]:
    anomalies = result.insights.anomalies
    return anomalies.min_cell_v if anomalies else None


# (group, label, unit, getter, lower_is_better, decimals)
_METRICS: tuple[tuple[str, str, str, Callable[["AnalysisResult"], Optional[float]], Optional[bool], int], ...] = (
    ("Global", "Note de santé tuning", "/100", lambda r: r.diagnosis.health_score, False, 0),
    ("Global", "Log exploitable", "%", lambda r: r.insights.coverage.score_pct, None, 0),
    ("Filtres", "Retard gyro mesuré", "ms", lambda r: r.signals.phase_lag.lag_ms, True, 2),
    ("Filtres", "Bruit gyro filtré > 100 Hz", "", lambda r: band_rms(r, "gyro_filtre", GYRO_NOISE_FROM_HZ), True, 2),
    ("Filtres", "Bruit terme D > 150 Hz (chauffe)", "", lambda r: r.signals.dterm_noise.rms, True, 2),
    ("Filtres", "Propwash (oscillations)", "×", lambda r: r.signals.propwash.ratio, True, 1),
    ("Filtres", "Résonance châssis (hauteur du pic)", "dB", lambda r: r.signals.resonance.prominence_db, True, 1),
    ("PID", "Dépassement Roll", "%", lambda r: _step(r, "roll", "overshoot_pct"), True, 1),
    ("PID", "Dépassement Pitch", "%", lambda r: _step(r, "pitch", "overshoot_pct"), True, 1),
    ("PID", "Montée Roll", "ms", lambda r: _step(r, "roll", "rise_time_ms"), None, 0),
    ("PID", "Montée Pitch", "ms", lambda r: _step(r, "pitch", "rise_time_ms"), None, 0),
    ("PID", "Rebond après coup de stick Roll", "%", lambda r: _snap(r, "roll"), True, 1),
    ("PID", "Rebond après coup de stick Pitch", "%", lambda r: _snap(r, "pitch"), True, 1),
    ("Puissance", "Chute de tension sur les pics", "%", lambda r: r.signals.battery.sag_pct, True, 1),
    ("Puissance", "Résistance interne", "mΩ/cell", lambda r: r.signals.battery.rint_mohm_cell, True, 0),
    ("Puissance", "Tension minimale", "V/cell", _cell_min, False, 2),
    ("Puissance", "Saturation moteurs", "%", lambda r: r.signals.power.saturation_pct, True, 1),
    ("Moteurs", "Vibration du pire moteur (vs autres)", "dB", lambda r: max(r.signals.motors.excess_db), True, 1),
    ("Moteurs", "Dispersion des 4 moteurs", "%", lambda r: r.insights.motor_health.spread_mean_pct, True, 1),
    ("Lien radio", "Qualité de lien minimale", "%", lambda r: r.insights.link.primary_min, False, 0),
)


def _config_changes(a: "AnalysisResult", b: "AnalysisResult") -> tuple[ConfigChange, ...]:
    keys = sorted(set(a.log.config) | set(b.log.config))
    return tuple(ConfigChange(k, a.log.config.get(k), b.log.config.get(k)) for k in keys
                 if a.log.config.get(k) != b.log.config.get(k))


def _warnings(a: "AnalysisResult", b: "AnalysisResult") -> tuple[str, ...]:
    out = []
    if a.profile.cells != b.profile.cells:
        out.append(f"Batteries différentes ({a.profile.cells}S vs {b.profile.cells}S) : comparez des vols "
                   "faits avec le même type de pack.")
    if a.profile.key != b.profile.key:
        out.append("Gabarits de drone différents : la comparaison n'a de sens que sur le même drone.")
    if abs(a.log.fs - b.log.fs) > 0.05 * max(a.log.fs, b.log.fs):
        out.append(f"Fréquences Blackbox différentes ({a.log.fs:.0f} vs {b.log.fs:.0f} Hz) : les niveaux de "
                   "bruit ne sont pas strictement comparables.")
    if a.log.debug_mode != b.log.debug_mode:
        out.append(f"debug_mode différent ({a.log.debug_mode} vs {b.log.debug_mode}).")
    return tuple(out)


def compare(a: "AnalysisResult", b: "AnalysisResult") -> Comparison:
    metrics = tuple(
        MetricDelta(group, label, unit, _get(lambda: getter(a)), _get(lambda: getter(b)), lower, decimals,
                    ABS_TOLERANCE.get(unit, 0.0))
        for group, label, unit, getter, lower, decimals in _METRICS
    )
    return Comparison(
        metrics=tuple(m for m in metrics if m.a is not None or m.b is not None),
        config_changes=_config_changes(a, b),
        warnings=_warnings(a, b),
    )

"""Detailed motor analysis: per-motor output statistics, spread between the four
motor commands, saturation during recoveries (manoeuvres and propwash
recoveries), and the current-peak / voltage-drop correlation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy import signal

from core.models import FlightLog
from core.motors import MOTOR_COUNT, output_range
from core.phases import DESCENT, DISPLAY_ORDER, GROUND, HOVER, MANEUVER
from core.signal_proc import flight_span

SATURATION_PCT = 98.0
IDLE_FLOOR_PCT = 2.0
RECOVERY_PHASES = (MANEUVER, DESCENT)
RECOVERY_SAT_WARN_PCT = 5.0
HOVER_SPREAD_WARN_PCT = 8.0
CURRENT_MIN_STD_A = 0.2
MAX_LAG_S = 0.2
DETREND_S = 2.0  # removes the slow discharge so only load-induced sag is correlated
SCATTER_POINTS = 2500


@dataclass(frozen=True)
class MotorStats:
    index: int
    mean_pct: float
    p95_pct: float
    sat_flight_pct: float
    sat_recovery_pct: Optional[float]
    idle_pct: float  # time at the idle floor while flying (desync / low-throttle authority)


@dataclass(frozen=True)
class CurrentVoltage:
    correlation: float  # Pearson r between current and voltage (healthy: close to -1)
    rint_mohm: float  # -slope of V = a + b*I
    lag_ms: float  # voltage dip delay after a current peak (sensor filtering, wiring)
    current_ds: np.ndarray
    voltage_ds: np.ndarray


@dataclass(frozen=True)
class MotorHealth:
    motors: tuple[MotorStats, ...]
    spread_mean_pct: float  # std of the 4 commands, averaged over the flight
    spread_p95_pct: float
    spread_by_phase: tuple[tuple[int, float], ...]  # (phase, mean spread %)
    recovery_saturating: tuple[int, ...]  # 0-based motors pinned at 100 % during recoveries
    current_voltage: Optional[CurrentVoltage]
    distribution: tuple[np.ndarray, ...]  # downsampled per-motor outputs (%) in flight, for box plots

    @property
    def hover_spread_pct(self) -> Optional[float]:
        return next((v for p, v in self.spread_by_phase if p == HOVER), None)

    @property
    def hover_spread_alert(self) -> bool:
        return self.hover_spread_pct is not None and self.hover_spread_pct > HOVER_SPREAD_WARN_PCT


def _motor_pct(log: FlightLog) -> Optional[np.ndarray]:
    motors = [log.get(f"motor[{i}]") for i in range(MOTOR_COUNT)]
    if any(m is None for m in motors):
        return None
    lo, hi = output_range(log)
    return (np.stack([np.nan_to_num(m) for m in motors]) - lo) / (hi - lo) * 100.0


def current_voltage(log: FlightLog, mask: np.ndarray) -> Optional[CurrentVoltage]:
    current, voltage = log.get("current_a"), log.get("vbat_v")
    if current is None or voltage is None or mask.sum() < log.fs:
        return None
    i, v = np.nan_to_num(current[mask]), np.nan_to_num(voltage[mask])
    if np.std(i) < CURRENT_MIN_STD_A or np.std(v) == 0:
        return None
    window = max(1, min(int(DETREND_S * log.fs), len(i) // 2))
    di = i - np.convolve(i, np.ones(window) / window, mode="same")
    dv_raw = v - np.convolve(v, np.ones(window) / window, mode="same")
    edge = min(window // 2, len(i) // 4)  # moving-average edges are biased
    di, dv_raw = di[edge:len(di) - edge], dv_raw[edge:len(dv_raw) - edge]
    if np.std(di) == 0 or np.std(dv_raw) == 0:
        return None
    slope = np.polyfit(di, dv_raw, 1)[0]
    dv = -dv_raw
    corr = signal.correlate(dv, di, mode="full", method="fft")
    lags = signal.correlation_lags(len(dv), len(di), mode="full")
    sel = np.abs(lags) <= int(MAX_LAG_S * log.fs)
    lag = lags[sel][int(np.argmax(corr[sel]))] / log.fs * 1000.0
    step = max(1, len(i) // SCATTER_POINTS)
    return CurrentVoltage(correlation=float(np.corrcoef(di, dv_raw)[0, 1]), rint_mohm=float(-slope * 1000.0),
                          lag_ms=float(lag), current_ds=i[::step], voltage_ds=v[::step])


def analyze_motor_health(log: FlightLog, phase_labels: Optional[np.ndarray]) -> Optional[MotorHealth]:
    pct = _motor_pct(log)
    if pct is None:
        return None
    mask = (phase_labels != GROUND) if phase_labels is not None else flight_span(log)
    if not mask.any():
        return None
    recovery = np.isin(phase_labels, RECOVERY_PHASES) & mask if phase_labels is not None else None
    flying = pct[:, mask]
    stats = tuple(
        MotorStats(
            index=m, mean_pct=float(np.mean(flying[m])), p95_pct=float(np.percentile(flying[m], 95)),
            sat_flight_pct=float(np.mean(flying[m] >= SATURATION_PCT) * 100),
            sat_recovery_pct=float(np.mean(pct[m, recovery] >= SATURATION_PCT) * 100)
            if recovery is not None and recovery.any() else None,
            idle_pct=float(np.mean(flying[m] <= IDLE_FLOOR_PCT) * 100),
        )
        for m in range(MOTOR_COUNT)
    )
    spread = np.std(pct, axis=0)
    by_phase = tuple((p, float(np.mean(spread[(phase_labels == p) & mask])))
                     for p in DISPLAY_ORDER if phase_labels is not None and p != GROUND
                     and ((phase_labels == p) & mask).any())
    step = max(1, flying.shape[1] // SCATTER_POINTS)
    return MotorHealth(
        motors=stats, spread_mean_pct=float(np.mean(spread[mask])),
        spread_p95_pct=float(np.percentile(spread[mask], 95)), spread_by_phase=by_phase,
        recovery_saturating=tuple(s.index for s in stats
                                  if s.sat_recovery_pct is not None and s.sat_recovery_pct >= RECOVERY_SAT_WARN_PCT),
        current_voltage=current_voltage(log, mask),
        distribution=tuple(flying[m, ::step] for m in range(MOTOR_COUNT)),
    )

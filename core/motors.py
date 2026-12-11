"""Mechanical health: compare each motor's 100-400 Hz spectral power and mean output."""

from __future__ import annotations

from typing import Optional

import numpy as np
from scipy import signal

from core.models import FlightLog, MotorReport

BAND_HZ = (100.0, 400.0)
EXCESS_DB_ALERT = 6.0  # x2 amplitude
OUTPUT_EXCESS_ALERT_PCT = 15.0  # secondary alert threshold (CLAUDE.md §4.B)
MIN_REFERENCE_OUTPUT_PCT = 10.0  # below this the motors idle: relative excess is meaningless
STEADY_RATE_DPS = 30.0  # "hover / straight line" = low stick rates on every axis
MIN_STEADY_SECONDS = 1.0
MOTOR_COUNT = 4


def output_range(log: FlightLog) -> tuple[float, float]:
    """Motor output range from the `motorOutput` header (DShot 48-2047), else PWM 1000-2000."""
    raw = log.headers.get("motorOutput")
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",")]
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            lo, hi = float(raw[0]), float(raw[1])
            if hi > lo:
                return lo, hi
        except (TypeError, ValueError):
            pass
    return 1000.0, 2000.0


def _band_power_db(x: np.ndarray, fs: float) -> float:
    freqs, psd = signal.welch(np.nan_to_num(x), fs=fs, nperseg=int(min(fs, len(x))))
    sel = (freqs >= BAND_HZ[0]) & (freqs <= min(BAND_HZ[1], fs / 2))
    return float(10 * np.log10(max(np.sum(psd[sel]), 1e-12)))


def _excess_vs_others(values: list[float]) -> list[float]:
    return [v - float(np.median(values[:i] + values[i + 1:])) for i, v in enumerate(values)]


def _steady_mask(log: FlightLog, mask: np.ndarray) -> np.ndarray:
    steady = mask.copy()
    for i in range(3):
        sp = log.get(f"setpoint[{i}]")
        if sp is not None:
            steady &= np.abs(sp) < STEADY_RATE_DPS
    return steady if steady.sum() >= MIN_STEADY_SECONDS * log.fs else mask


def analyze_motors(log: FlightLog, mask: np.ndarray) -> Optional[MotorReport]:
    motors = [log.get(f"motor[{i}]") for i in range(MOTOR_COUNT)]
    if any(m is None for m in motors):
        return None
    band_db = [_band_power_db(m[mask], log.fs) for m in motors]
    excess_db = _excess_vs_others(band_db)

    lo, hi = output_range(log)
    steady = _steady_mask(log, mask)
    mean_pct = [float(np.mean((m[steady] - lo) / (hi - lo)) * 100.0) for m in motors]
    output_excess = [
        (v / ref - 1.0) * 100.0 if ref >= MIN_REFERENCE_OUTPUT_PCT else 0.0
        for v, ref in zip(mean_pct, [float(np.median(mean_pct[:i] + mean_pct[i + 1:])) for i in range(MOTOR_COUNT)])
    ]
    return MotorReport(
        band_power_db=tuple(band_db),
        excess_db=tuple(excess_db),
        mean_output_pct=tuple(mean_pct),
        output_excess_pct=tuple(output_excess),
        noisy_motors=tuple(i for i, e in enumerate(excess_db) if e > EXCESS_DB_ALERT),
        overworked_motors=tuple(i for i, e in enumerate(output_excess) if e > OUTPUT_EXCESS_ALERT_PCT),
    )

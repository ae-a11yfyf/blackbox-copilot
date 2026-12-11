"""PID step response by regularised Wiener deconvolution.

H(f) = Sxy(f) / (Sxx(f) + lambda), x = setpoint, y = gyroADC.
The impulse response irfft(H) is integrated (cumsum) into a step response.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
from scipy.signal.windows import tukey

from core.models import FlightLog, StepAxis

SEGMENT_S = 1.5
ACTIVE_SETPOINT_DPS = 100.0
RESPONSE_S = 0.5
STEADY_WINDOW_S = (0.2, 0.45)
REGULARIZATION = 0.01  # lambda relative to mean input power
MIN_FLIGHT_FRACTION = 0.9
MAX_SEGMENTS = 80
STEADY_STATE_RANGE = (0.5, 1.5)
RISE_LEVEL = 0.9
BOUNCEBACK_HORIZON_S = 0.3
AXES = ("roll", "pitch", "yaw")


def active_segments(setpoint: np.ndarray, mask: np.ndarray, fs: float) -> list[int]:
    """Start indexes of 1.5 s windows (50 % overlap) with |setpoint| > 100 deg/s."""
    length = int(SEGMENT_S * fs)
    starts = np.arange(0, len(setpoint) - length, length // 2)
    chosen = [
        int(s) for s in starts
        if np.max(np.abs(setpoint[s:s + length])) > ACTIVE_SETPOINT_DPS
        and mask[s:s + length].mean() >= MIN_FLIGHT_FRACTION
    ]
    if len(chosen) > MAX_SEGMENTS:
        chosen = [chosen[i] for i in np.linspace(0, len(chosen) - 1, MAX_SEGMENTS).astype(int)]
    return chosen


def wiener_step(x: np.ndarray, y: np.ndarray, fs: float) -> np.ndarray:
    """Step response (RESPONSE_S long) of the system mapping x -> y."""
    n = len(x)
    window = tukey(n, 0.5)
    nfft = 2 * n  # zero padding avoids circular wrap-around
    X = np.fft.rfft(x * window, nfft)
    Y = np.fft.rfft(y * window, nfft)
    sxx = np.abs(X) ** 2
    lam = REGULARIZATION * np.mean(sxx)
    H = (Y * np.conj(X)) / (sxx + lam)
    impulse = np.fft.irfft(H, nfft)
    return np.cumsum(impulse[: int(RESPONSE_S * fs)])


def rise_time_ms(step: np.ndarray, time_ms: np.ndarray) -> Optional[float]:
    above = np.flatnonzero(step >= RISE_LEVEL)
    return float(time_ms[above[0]]) if above.size else None


def overshoot_pct(step: np.ndarray) -> float:
    return float(max(np.max(step) - 1.0, 0.0) * 100.0)


def bounceback_pct(step: np.ndarray, fs: float) -> float:
    """Largest deviation from 1.0 after the response has crossed back through 1.0."""
    horizon = min(len(step), int(BOUNCEBACK_HORIZON_S * fs))
    head = step[:horizon]
    reached = np.flatnonzero(head >= 1.0)
    if not reached.size:
        return 0.0
    peak = reached[0] + int(np.argmax(head[reached[0]:]))
    back = np.flatnonzero(head[peak:] <= 1.0)
    if not back.size:
        return 0.0
    tail = head[peak + back[0]:]
    return float(np.max(np.abs(tail - 1.0)) * 100.0) if tail.size else 0.0


def _axis_response(log: FlightLog, mask: np.ndarray, index: int) -> Optional[StepAxis]:
    sp, gyro = log.get(f"setpoint[{index}]"), log.get(f"gyroADC[{index}]")
    if sp is None or gyro is None:
        return None
    sp, gyro = np.nan_to_num(sp), np.nan_to_num(gyro)
    length = int(SEGMENT_S * log.fs)
    steady = slice(int(STEADY_WINDOW_S[0] * log.fs), int(STEADY_WINDOW_S[1] * log.fs))
    steps = []
    for start in active_segments(sp, mask, log.fs):
        step = wiener_step(sp[start:start + length], gyro[start:start + length], log.fs)
        level = float(np.mean(step[steady]))
        if STEADY_STATE_RANGE[0] <= level <= STEADY_STATE_RANGE[1]:
            steps.append(step / level)
    if not steps:
        return None
    response = np.mean(steps, axis=0)
    response = response / float(np.mean(response[steady]))
    time_ms = np.arange(len(response)) / log.fs * 1000.0
    return StepAxis(
        axis=AXES[index],
        time_ms=time_ms,
        response=response,
        segments=len(steps),
        rise_time_ms=rise_time_ms(response, time_ms),
        overshoot_pct=overshoot_pct(response),
        bounceback_pct=bounceback_pct(response, log.fs),
    )


def analyze_step_response(log: FlightLog, mask: np.ndarray) -> dict[str, StepAxis]:
    results = {}
    for index, axis in enumerate(AXES):
        result = _axis_response(log, mask, index)
        if result is not None:
            results[axis] = result
    return results

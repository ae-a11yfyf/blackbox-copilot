"""Flight-zone map: every sample is labelled (ground, hover, cruise, punch,
descent/propwash, manoeuvre) from throttle, angular rate and vertical
acceleration, then metrics are computed per phase instead of over the whole
mixed flight (e.g. motor heat in cruise vs in punches)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy import signal

from core.models import FlightLog
from core.motors import MOTOR_COUNT, output_range
from core.signal_proc import find_propwash_events, flight_span, throttle_pct

GROUND, HOVER, CRUISE, PUNCH, DESCENT, MANEUVER = range(6)
PHASE_KEYS = ("sol", "stationnaire", "croisiere", "punch", "descente", "manoeuvre")
PHASE_LABELS = ("Au sol", "Stationnaire", "Croisière", "Punch", "Descente / propwash", "Manœuvre (flips, rolls)")
DISPLAY_ORDER = (HOVER, CRUISE, PUNCH, DESCENT, MANEUVER, GROUND)

PUNCH_THROTTLE_PCT = 70.0
PUNCH_RISE_PCT_S = 150.0  # throttle rising faster than this (%/s) above PUNCH_RISE_MIN_PCT
PUNCH_RISE_MIN_PCT = 40.0
PUNCH_ACCEL_G = 1.6
DESCENT_THROTTLE_PCT = 25.0
RECOVERY_S = 0.4  # after a chop -> punch, still the propwash zone
MANEUVER_RATE_DPS = 250.0
HOVER_RATE_DPS = 60.0
HOVER_THROTTLE_RATE_PCT_S = 40.0
HOVER_ACCEL_TOL_G = 0.2
LANDED_THROTTLE_PCT = 1.0
LANDED_MIN_S = 2.0
SMOOTH_S = 0.05
MIN_SEGMENT_S = 0.25
SATURATION_PCT = 98.0
CHART_POINTS = 4000

GYRO_NOISE_FROM_HZ = 80.0
DTERM_NOISE_FROM_HZ = 150.0
OSC_BAND_HZ = (20.0, 75.0)


@dataclass(frozen=True)
class PhaseStats:
    phase: int
    duration_s: float
    share_pct: float
    throttle_mean_pct: float
    gyro_noise_rms: Optional[float]  # filtered gyro > 80 Hz
    dterm_noise_rms: Optional[float]  # D-term > 150 Hz: motor heat proxy
    osc_rms: Optional[float]  # gyro 20-75 Hz: propwash-type oscillation
    motor_mean_pct: Optional[float]
    saturation_pct: Optional[float]
    voltage_mean_v: Optional[float]

    @property
    def key(self) -> str:
        return PHASE_KEYS[self.phase]

    @property
    def label(self) -> str:
        return PHASE_LABELS[self.phase]


@dataclass(frozen=True)
class PhaseReport:
    labels: np.ndarray  # full resolution, int8 phase codes
    time_s: np.ndarray  # downsampled for charts
    labels_ds: np.ndarray
    throttle_ds: np.ndarray
    rate_ds: np.ndarray
    segments: tuple[tuple[int, float, float], ...]  # (phase, start s, end s)
    stats: tuple[PhaseStats, ...]
    has_accel: bool

    def stat(self, phase: int) -> Optional[PhaseStats]:
        return next((s for s in self.stats if s.phase == phase), None)


# --------------------------------------------------------------------------- helpers

def _moving_average(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return x
    return np.convolve(x, np.ones(n) / n, mode="same")


def _runs(labels: np.ndarray) -> list[tuple[int, int, int]]:
    """(label, start, end_exclusive) for each run of identical labels."""
    edges = np.flatnonzero(np.diff(labels)) + 1
    starts = np.concatenate(([0], edges))
    ends = np.concatenate((edges, [len(labels)]))
    return [(int(labels[s]), int(s), int(e)) for s, e in zip(starts, ends)]


def merge_short_runs(labels: np.ndarray, min_len: int) -> np.ndarray:
    """Absorb runs shorter than `min_len` into the previous run (the next one at the start)."""
    out = labels.copy()
    runs = _runs(out)
    for i, (label, start, end) in enumerate(runs):
        if end - start >= min_len or len(runs) == 1:
            continue
        neighbour = out[start - 1] if start > 0 else out[end] if end < len(out) else label
        out[start:end] = neighbour
    return out


def vertical_accel_g(log: FlightLog) -> Optional[np.ndarray]:
    az = log.get("accSmooth[2]")
    if az is None:
        return None
    one_g = log.headers.get("acc_1G")
    try:
        one_g = float(one_g)
    except (TypeError, ValueError):
        axes = [log.get(f"accSmooth[{i}]") for i in range(3)]
        norm = np.sqrt(sum(np.nan_to_num(a) ** 2 for a in axes if a is not None))
        one_g = float(np.median(norm)) if np.median(norm) > 0 else None
    if not one_g:
        return None
    return np.nan_to_num(az) / one_g


def angular_rate(log: FlightLog) -> np.ndarray:
    axes = [np.abs(np.nan_to_num(log.fields[f"gyroADC[{i}]"])) for i in range(3) if log.has(f"gyroADC[{i}]")]
    return np.max(np.stack(axes), axis=0)


# --------------------------------------------------------------------------- labelling

def label_phases(log: FlightLog) -> Optional[np.ndarray]:
    thr = throttle_pct(log)
    if thr is None:
        return None
    fs, n = log.fs, len(thr)
    smooth = max(1, int(SMOOTH_S * fs))
    thr_s = _moving_average(thr, smooth)
    thr_rate = np.gradient(thr_s) * fs
    rate = _moving_average(angular_rate(log), smooth)
    accel = vertical_accel_g(log)
    accel = _moving_average(accel, smooth) if accel is not None else None

    span = flight_span(log)
    labels = np.full(n, CRUISE, dtype=np.int8)
    if not span.any():  # never above flight throttle: bench test or armed at idle
        return np.full(n, GROUND, dtype=np.int8)

    hover = (rate < HOVER_RATE_DPS) & (np.abs(thr_rate) < HOVER_THROTTLE_RATE_PCT_S) & (thr_s < PUNCH_THROTTLE_PCT)
    if accel is not None:
        hover &= np.abs(accel - 1.0) < HOVER_ACCEL_TOL_G
    punch = (thr_s > PUNCH_THROTTLE_PCT) | ((thr_rate > PUNCH_RISE_PCT_S) & (thr_s > PUNCH_RISE_MIN_PCT))
    if accel is not None:
        punch |= accel > PUNCH_ACCEL_G
    recovery = np.zeros(n, dtype=bool)
    for i in find_propwash_events(thr, fs):
        recovery[i:i + int(RECOVERY_S * fs)] = True

    # Lowest priority first: later assignments win. High throttle beats a flip so that
    # "punch" metrics (motor heat, sag) are not diluted by manoeuvres done while punching.
    labels[hover] = HOVER
    labels[thr_s < DESCENT_THROTTLE_PCT] = DESCENT
    labels[rate > MANEUVER_RATE_DPS] = MANEUVER
    labels[punch] = PUNCH
    labels[recovery] = DESCENT
    labels[~span] = GROUND
    for start, end in _landed_runs(thr_s, span, fs):
        labels[start:end] = GROUND
    return merge_short_runs(labels, max(1, int(MIN_SEGMENT_S * fs)))


def _landed_runs(thr_s: np.ndarray, span: np.ndarray, fs: float) -> list[tuple[int, int]]:
    landed = (thr_s <= LANDED_THROTTLE_PCT) & span
    return [(s, e) for lab, s, e in _runs(landed.astype(np.int8)) if lab == 1 and e - s >= LANDED_MIN_S * fs]


# --------------------------------------------------------------------------- per-phase metrics

def _filtered_energy(log: FlightLog, prefix: str, band: tuple[float, Optional[float]]) -> Optional[np.ndarray]:
    lo, hi = band
    nyq = log.fs / 2
    if lo >= nyq * 0.95:
        return None
    signals = [np.nan_to_num(log.fields[f"{prefix}[{i}]"]) for i in range(2) if log.has(f"{prefix}[{i}]")]
    if not signals:
        return None
    if hi is None or hi >= nyq * 0.95:
        sos = signal.butter(4, lo, btype="highpass", fs=log.fs, output="sos")
    else:
        sos = signal.butter(4, (lo, hi), btype="bandpass", fs=log.fs, output="sos")
    return np.mean([signal.sosfiltfilt(sos, s) ** 2 for s in signals], axis=0)


def _motor_pct(log: FlightLog) -> Optional[np.ndarray]:
    motors = [log.get(f"motor[{i}]") for i in range(MOTOR_COUNT)]
    if any(m is None for m in motors):
        return None
    lo, hi = output_range(log)
    return (np.stack([np.nan_to_num(m) for m in motors]) - lo) / (hi - lo) * 100.0


def _rms(energy: Optional[np.ndarray], sel: np.ndarray) -> Optional[float]:
    return float(np.sqrt(np.mean(energy[sel]))) if energy is not None and sel.any() else None


def phase_stats(log: FlightLog, labels: np.ndarray) -> tuple[PhaseStats, ...]:
    thr = throttle_pct(log)
    gyro_e = _filtered_energy(log, "gyroADC", (GYRO_NOISE_FROM_HZ, None))
    dterm_e = _filtered_energy(log, "axisD", (DTERM_NOISE_FROM_HZ, None))
    osc_e = _filtered_energy(log, "gyroADC", OSC_BAND_HZ)
    motors = _motor_pct(log)
    voltage = log.get("vbat_v")
    total = len(labels)
    stats = []
    for phase in DISPLAY_ORDER:
        sel = labels == phase
        if not sel.any():
            continue
        stats.append(PhaseStats(
            phase=phase, duration_s=float(sel.sum() / log.fs), share_pct=float(sel.sum() / total * 100),
            throttle_mean_pct=float(np.mean(thr[sel])),
            gyro_noise_rms=_rms(gyro_e, sel), dterm_noise_rms=_rms(dterm_e, sel), osc_rms=_rms(osc_e, sel),
            motor_mean_pct=float(np.mean(motors[:, sel])) if motors is not None else None,
            saturation_pct=float(np.mean(np.max(motors[:, sel], axis=0) >= SATURATION_PCT) * 100)
            if motors is not None else None,
            voltage_mean_v=float(np.nanmean(voltage[sel])) if voltage is not None else None,
        ))
    return tuple(stats)


def analyze_phases(log: FlightLog) -> Optional[PhaseReport]:
    labels = label_phases(log)
    if labels is None:
        return None
    time_s = (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6
    step = max(1, len(labels) // CHART_POINTS)
    segments = tuple((lab, float(time_s[s]), float(time_s[e - 1])) for lab, s, e in _runs(labels))
    return PhaseReport(
        labels=labels, time_s=time_s[::step], labels_ds=labels[::step], throttle_ds=throttle_pct(log)[::step],
        rate_ds=angular_rate(log)[::step], segments=segments, stats=phase_stats(log, labels),
        has_accel=vertical_accel_g(log) is not None,
    )

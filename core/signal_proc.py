"""Signal processing: spectra, frame resonance, filter phase lag, D-term noise,
propwash and throttle spectrogram. `run_signal_analysis` orchestrates every
stage (including step response, motors and battery) and isolates failures so a
problem in one stage never hides the results of the others.
"""

from __future__ import annotations

from typing import Callable, Optional, TypeVar

import numpy as np
from scipy import signal

from core.battery import analyze_battery
from core.models import (
    DroneProfile,
    DTermNoise,
    FlightLog,
    PhaseLag,
    PropwashEvent,
    PropwashReport,
    Resonance,
    SignalReport,
    Spectrum,
    ThrottleSpectrogram,
)
from core.motors import analyze_motors
from core.power import analyze_power
from core.step_response import analyze_step_response

FLIGHT_THROTTLE_MIN = 1150.0
MIN_FLIGHT_SECONDS = 2.0
AXES = ("roll", "pitch")

RESONANCE_BAND_HZ = (40.0, 180.0)
RESONANCE_MIN_PROMINENCE_DB = 6.0
RESONANCE_FIXED_TOLERANCE_HZ = 10.0
RESONANCE_THROTTLE_BINS = 4

PHASE_WINDOW_S = 0.5
PHASE_MAX_LAG_MS = 25.0
PHASE_MIN_STD = 3.0
PHASE_MAX_WINDOWS = 240

DTERM_NOISE_FROM_HZ = 150.0

PROPWASH_LOW_PCT = 25.0
PROPWASH_LOW_MIN_S = 0.3
PROPWASH_HIGH_PCT = 60.0
PROPWASH_RISE_MAX_S = 0.2
PROPWASH_WINDOW_S = 0.4
PROPWASH_BAND_HZ = (20.0, 75.0)

SPECTRO_SEGMENT = 256
SPECTRO_THROTTLE_BINS = 25
SPECTRO_MAX_HZ = 600.0

T = TypeVar("T")


# --------------------------------------------------------------------------- helpers

def throttle_pct(log: FlightLog) -> Optional[np.ndarray]:
    rc = log.get("rcCommand[3]")
    if rc is None:
        return None
    return np.clip((rc - 1000.0) / 10.0, 0.0, 100.0)


def flight_mask(log: FlightLog) -> np.ndarray:
    """Samples where the craft is actively flying (throttle > 1150)."""
    n = len(log.fields["time_us"])
    rc = log.get("rcCommand[3]")
    if rc is None:
        return np.ones(n, dtype=bool)
    mask = rc > FLIGHT_THROTTLE_MIN
    return mask if mask.sum() >= MIN_FLIGHT_SECONDS * log.fs else np.ones(n, dtype=bool)


def flight_span(log: FlightLog) -> np.ndarray:
    """Takeoff -> landing, including throttle chops (the craft is still airborne). Strict: a log
    that never exceeds the flight throttle (bench, armed at idle) has an empty span."""
    rc = log.get("rcCommand[3]")
    mask = (rc > FLIGHT_THROTTLE_MIN) if rc is not None else flight_mask(log)
    span = np.zeros_like(mask)
    idx = np.flatnonzero(mask)
    if idx.size:
        span[idx[0]:idx[-1] + 1] = True
    return span


def _clean(x: np.ndarray) -> np.ndarray:
    return np.nan_to_num(x.astype(float), nan=0.0, posinf=0.0, neginf=0.0)


def welch_psd(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    nperseg = int(min(fs, len(x)))  # 1 Hz resolution when enough data
    return signal.welch(_clean(x), fs=fs, nperseg=nperseg, detrend="constant")


def to_db(psd: np.ndarray) -> np.ndarray:
    return 10.0 * np.log10(np.maximum(psd, 1e-12))


def _band(freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return (freqs >= lo) & (freqs <= hi)


# --------------------------------------------------------------------------- spectrum

def compute_spectrum(log: FlightLog, mask: np.ndarray) -> Spectrum:
    series: dict[str, np.ndarray] = {}
    freqs = np.array([])
    sources = {"gyro_filtre": "gyroADC", "terme_d": "axisD"}
    if log.has_raw_gyro:
        sources = {"gyro_brut": "debug", **sources}
    for label, prefix in sources.items():
        for i, axis in enumerate(AXES):
            data = log.get(f"{prefix}[{i}]")
            if data is None:
                continue
            freqs, psd = welch_psd(data[mask], log.fs)
            series[f"{label}_{axis}"] = psd
    return Spectrum(freqs=freqs, psd=series)


def _peak_in_band(freqs: np.ndarray, psd: np.ndarray, band: tuple[float, float]) -> tuple[float, float]:
    """Return (peak frequency, prominence dB versus the band median)."""
    sel = _band(freqs, *band)
    if not sel.any():
        return 0.0, 0.0
    band_psd = psd[sel]
    idx = int(np.argmax(band_psd))
    prominence = float(to_db(band_psd[idx]) - to_db(np.median(band_psd)))
    return float(freqs[sel][idx]), prominence


def detect_resonance(log: FlightLog, mask: np.ndarray, profile: DroneProfile) -> Optional[Resonance]:
    prefix = "debug" if log.has_raw_gyro else "gyroADC"
    data = [log.get(f"{prefix}[{i}]") for i in range(2)]
    data = [d for d in data if d is not None]
    if not data:
        return None
    combined = None
    freqs = np.array([])
    for d in data:
        freqs, psd = welch_psd(d[mask], log.fs)
        combined = psd if combined is None else combined + psd
    peak_hz, prominence = _peak_in_band(freqs, combined, RESONANCE_BAND_HZ)
    if prominence < RESONANCE_MIN_PROMINENCE_DB:
        return None
    return Resonance(
        freq_hz=peak_hz,
        prominence_db=prominence,
        is_fixed=_peak_is_throttle_independent(log, mask, data, peak_hz),
        in_expected_range=profile.resonance_range_hz[0] <= peak_hz <= profile.resonance_range_hz[1],
    )


def _peak_is_throttle_independent(log: FlightLog, mask: np.ndarray, data: list[np.ndarray], peak_hz: float) -> bool:
    thr = throttle_pct(log)
    if thr is None:
        return True
    flying_thr = thr[mask]
    edges = np.percentile(flying_thr, np.linspace(0, 100, RESONANCE_THROTTLE_BINS + 1))
    peaks: list[float] = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (flying_thr >= lo) & (flying_thr <= hi)
        if sel.sum() < log.fs:  # need >= 1 s per throttle bin
            continue
        combined = sum(welch_psd(d[mask][sel], log.fs)[1] for d in data)
        freqs = welch_psd(data[0][mask][sel], log.fs)[0]
        local_band = (max(RESONANCE_BAND_HZ[0], peak_hz - 30), min(RESONANCE_BAND_HZ[1], peak_hz + 30))
        peaks.append(_peak_in_band(freqs, combined, local_band)[0])
    if len(peaks) < 2:
        return True
    return float(np.max(peaks) - np.min(peaks)) <= RESONANCE_FIXED_TOLERANCE_HZ


# --------------------------------------------------------------------------- phase lag

def _window_lag_samples(raw: np.ndarray, filt: np.ndarray, max_lag: int) -> Optional[float]:
    """Delay (samples) of `filt` behind `raw`, using a constant-overlap ('valid')
    cross-correlation so short lags are not favoured by a shrinking overlap."""
    overlap = len(raw) - max_lag
    if overlap <= max_lag:
        return None
    ref = raw[:overlap] - raw[:overlap].mean()
    if ref.std() < PHASE_MIN_STD:
        return None
    window_corr = signal.correlate(filt - filt.mean(), ref, mode="valid", method="fft")  # index == lag
    k = int(np.argmax(window_corr))
    lag = float(k)
    if 0 < k < len(window_corr) - 1:  # parabolic sub-sample refinement
        y0, y1, y2 = window_corr[k - 1], window_corr[k], window_corr[k + 1]
        denom = y0 - 2 * y1 + y2
        if denom != 0:
            lag += 0.5 * (y0 - y2) / denom
    return lag


def compute_phase_lag(log: FlightLog, mask: np.ndarray) -> Optional[PhaseLag]:
    if not log.has_raw_gyro:
        return None
    win = int(PHASE_WINDOW_S * log.fs)
    max_lag = int(PHASE_MAX_LAG_MS / 1000.0 * log.fs)
    per_axis: dict[str, float] = {}
    used = 0
    for i, axis in enumerate(AXES):
        raw, filt = log.get(f"debug[{i}]"), log.get(f"gyroADC[{i}]")
        if raw is None or filt is None:
            continue
        raw, filt = _clean(raw[mask]), _clean(filt[mask])
        starts = np.arange(0, len(raw) - win, win)
        if len(starts) > PHASE_MAX_WINDOWS:
            starts = starts[np.linspace(0, len(starts) - 1, PHASE_MAX_WINDOWS).astype(int)]
        lags = [_window_lag_samples(raw[s:s + win], filt[s:s + win], max_lag) for s in starts]
        lags = [lag for lag in lags if lag is not None]
        if lags:
            per_axis[axis] = float(np.median(lags)) / log.fs * 1000.0
            used += len(lags)
    if not per_axis:
        return None
    return PhaseLag(lag_ms=float(np.mean(list(per_axis.values()))), per_axis_ms=per_axis, windows_used=used)


# --------------------------------------------------------------------------- D-term noise

def compute_dterm_noise(log: FlightLog, mask: np.ndarray) -> Optional[DTermNoise]:
    rms: dict[str, float] = {}
    for i, axis in enumerate(AXES):
        d = log.get(f"axisD[{i}]")
        if d is None:
            continue
        freqs, psd = welch_psd(d[mask], log.fs)
        sel = freqs >= DTERM_NOISE_FROM_HZ
        df = freqs[1] - freqs[0] if len(freqs) > 1 else 1.0
        rms[axis] = float(np.sqrt(np.sum(psd[sel]) * df))
    return DTermNoise(rms_per_axis=rms) if rms else None


# --------------------------------------------------------------------------- propwash

def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous True runs as (start, end_exclusive)."""
    padded = np.concatenate(([False], mask, [False]))
    diff = np.diff(padded.astype(int))
    return list(zip(np.flatnonzero(diff == 1), np.flatnonzero(diff == -1)))


def find_propwash_events(thr: np.ndarray, fs: float) -> list[int]:
    """Indexes of throttle punches: <25 % for >0.3 s then >60 % within 0.2 s."""
    events: list[int] = []
    rise_max = int(PROPWASH_RISE_MAX_S * fs)
    for start, end in _runs(thr < PROPWASH_LOW_PCT):
        if (end - start) < PROPWASH_LOW_MIN_S * fs or start == 0:
            continue
        after = thr[end:end + rise_max]
        above = np.flatnonzero(after > PROPWASH_HIGH_PCT)
        if above.size:
            events.append(int(end + above[0]))
    return events


def analyze_propwash(log: FlightLog, mask: np.ndarray) -> Optional[PropwashReport]:
    thr = throttle_pct(log)
    if thr is None:
        return None
    sos = signal.butter(4, PROPWASH_BAND_HZ, btype="bandpass", fs=log.fs, output="sos")
    band = [signal.sosfiltfilt(sos, _clean(log.fields[f"gyroADC[{i}]"]))
            for i in range(2) if log.has(f"gyroADC[{i}]")]
    if not band:
        return None
    energy = np.sqrt(np.mean(np.square(band), axis=0))
    baseline = float(np.sqrt(np.median(np.square(energy[mask])))) if mask.any() else 0.0
    window = int(PROPWASH_WINDOW_S * log.fs)
    time_s = (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6
    events = tuple(
        PropwashEvent(time_s=float(time_s[i]), rms=float(np.sqrt(np.mean(np.square(energy[i:i + window])))))
        for i in find_propwash_events(thr, log.fs)
        if i + window <= len(energy)
    )
    return PropwashReport(events=events, baseline_rms=baseline)


# --------------------------------------------------------------------------- spectrogram

def throttle_spectrogram(log: FlightLog, mask: np.ndarray) -> Optional[ThrottleSpectrogram]:
    thr = throttle_pct(log)
    prefix, source = ("debug", "gyro brut") if log.has_raw_gyro else ("gyroADC", "gyro filtré")
    if thr is None or not log.has(f"{prefix}[0]"):
        return None
    x = _clean(log.fields[f"{prefix}[0]"])[mask]
    t = thr[mask]
    step = SPECTRO_SEGMENT // 2
    starts = np.arange(0, len(x) - SPECTRO_SEGMENT, step)
    if starts.size == 0:
        return None
    window = np.hanning(SPECTRO_SEGMENT)
    segments = np.stack([x[s:s + SPECTRO_SEGMENT] for s in starts])
    segments = (segments - segments.mean(axis=1, keepdims=True)) * window
    power = np.abs(np.fft.rfft(segments, axis=1)) ** 2
    freqs = np.fft.rfftfreq(SPECTRO_SEGMENT, 1.0 / log.fs)
    seg_thr = np.array([t[s:s + SPECTRO_SEGMENT].mean() for s in starts])

    edges = np.linspace(0, 100, SPECTRO_THROTTLE_BINS + 1)
    bin_idx = np.clip(np.digitize(seg_thr, edges) - 1, 0, SPECTRO_THROTTLE_BINS - 1)
    keep_f = freqs <= min(SPECTRO_MAX_HZ, log.fs / 2)
    grid = np.full((SPECTRO_THROTTLE_BINS, keep_f.sum()), np.nan)
    for b in range(SPECTRO_THROTTLE_BINS):
        rows = power[bin_idx == b]
        if len(rows):
            grid[b] = to_db(rows.mean(axis=0)[keep_f])
    centers = (edges[:-1] + edges[1:]) / 2
    return ThrottleSpectrogram(throttle_pct=centers, freqs=freqs[keep_f], power_db=grid, source=source)


# --------------------------------------------------------------------------- orchestration

def _safe(label: str, fn: Callable[..., T], notes: list[str], *args) -> Optional[T]:
    try:
        return fn(*args)
    except Exception as exc:  # each stage is optional: report and keep going
        detail = str(exc).replace("`", "'")[:200]  # shown as a code span: never interpreted as markdown
        notes.append(f"Analyse « {label} » impossible sur ce log : `{detail}`")
        return None


def run_signal_analysis(log: FlightLog, profile: DroneProfile) -> SignalReport:
    notes: list[str] = []
    mask = flight_mask(log)
    if log.has("rcCommand[3]") and mask.all() and (log.fields["rcCommand[3]"] <= FLIGHT_THROTTLE_MIN).any():
        notes.append("Moins de 2 s de vol actif détecté (gaz > 1150) : analyse sur l'ensemble du log.")
    thr = throttle_pct(log)

    return SignalReport(
        flight_samples=int(mask.sum()),
        spectrum=_safe("spectre", compute_spectrum, notes, log, mask),
        resonance=_safe("résonance châssis", detect_resonance, notes, log, mask, profile),
        phase_lag=_safe("retard de phase", compute_phase_lag, notes, log, mask),
        dterm_noise=_safe("bruit terme D", compute_dterm_noise, notes, log, mask),
        motors=_safe("moteurs", analyze_motors, notes, log, mask),
        steps=_safe("step response", analyze_step_response, notes, log, mask) or {},
        propwash=_safe("propwash", analyze_propwash, notes, log, mask),
        battery=_safe("batterie", analyze_battery, notes, log, mask, thr),
        spectrogram=_safe("spectrogramme", throttle_spectrogram, notes, log, mask),
        power=_safe("puissance moteurs", analyze_power, notes, log, mask, thr),
        notes=tuple(notes),
    )

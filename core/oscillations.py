"""Event-based oscillation detection, usable even without a full step response.

- Stick release ("arrêt"): the stick snaps back to centre after a fast move. We
  measure the bounce-back (gyro rebound in the opposite direction, relative to the
  move's peak rate) and the residual micro-oscillation (amplitude and frequency).
  Works with `setpoint` (deg/s) or, on old firmware, with `rcCommand` (timing only).
- Stick snap start ("départ", needs `setpoint`): overshoot of the gyro above the
  commanded plateau.
- Propwash zones: dominant oscillation frequency and RMS in the 20-75 Hz band after
  each chop -> punch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy import signal

from core.models import FlightLog
from core.signal_proc import find_propwash_events, throttle_pct

AXES = ("roll", "pitch")
SNAP_MIN_SETPOINT_DPS = 200.0
SNAP_MIN_RC = 200.0  # rcCommand units (~ +-500 full stick)
CENTER_FRACTION = 0.15
RELEASE_MAX_S = 0.12
QUIET_AFTER_S = 0.2
MOVE_WINDOW_S = 0.3
BOUNCE_WINDOW_S = 0.25
OSC_WINDOW_S = (0.1, 0.35)  # after the rebound: only a persistent oscillation remains
OSC_HYSTERESIS = 0.02
OSC_MIN_CROSSINGS = 3  # at least 1.5 cycles to call it an oscillation
OSC_HIGHPASS_HZ = 8.0  # removes the slow rebound: what remains is the fast P/D oscillation
PLATEAU_TOLERANCE = 0.10
PLATEAU_MIN_S = 0.15
OVERSHOOT_WINDOW_S = 0.15
MIN_EVENT_GAP_S = 0.3
MAX_EVENTS_PER_AXIS = 150
PROPWASH_WINDOW_S = 0.4
PROPWASH_BAND_HZ = (20.0, 75.0)

BOUNCE_WARN_PCT = 10.0
OSC_WARN_PCT = 5.0


@dataclass(frozen=True)
class StickEvent:
    time_s: float
    axis: str
    kind: str  # "arret" (release) | "depart" (snap start)
    peak_dps: float
    bounce_pct: Optional[float] = None
    osc_pct: Optional[float] = None
    osc_hz: Optional[float] = None
    overshoot_pct: Optional[float] = None


@dataclass(frozen=True)
class AxisSummary:
    axis: str
    releases: int
    starts: int
    bounce_median_pct: Optional[float]
    bounce_p90_pct: Optional[float]
    osc_median_pct: Optional[float]
    osc_median_hz: Optional[float]
    overshoot_median_pct: Optional[float]


@dataclass(frozen=True)
class PropwashOscillation:
    time_s: float
    freq_hz: float
    rms: float


@dataclass(frozen=True)
class OscillationReport:
    source: str  # "setpoint" | "rcCommand"
    events: tuple[StickEvent, ...]
    axes: tuple[AxisSummary, ...]
    propwash: tuple[PropwashOscillation, ...]

    def axis(self, name: str) -> Optional[AxisSummary]:
        return next((a for a in self.axes if a.axis == name), None)



# --------------------------------------------------------------------------- releases

def _zero_crossings(x: np.ndarray, hysteresis: float) -> int:
    """Sign changes ignoring wiggles smaller than `hysteresis`."""
    state, count = 0, 0
    for value in x:
        if value > hysteresis and state <= 0:
            count += state != 0
            state = 1
        elif value < -hysteresis and state >= 0:
            count += state != 0
            state = -1
    return count


def find_releases(stick: np.ndarray, threshold: float, fs: float) -> list[int]:
    """Indexes where the stick returns to centre quickly after a move above `threshold`."""
    releases = []
    max_release = int(RELEASE_MAX_S * fs)
    quiet = int(QUIET_AFTER_S * fs)
    gap = int(MIN_EVENT_GAP_S * fs)
    above = np.flatnonzero(np.abs(stick) > threshold)
    i = 0
    while i < len(above):
        start = above[i]
        j = i
        while j + 1 < len(above) and above[j + 1] == above[j] + 1:
            j += 1
        end = above[j]  # last sample of this excursion above threshold
        peak = float(np.max(np.abs(stick[start:end + 1])))
        window = np.abs(stick[end:end + max_release])
        centred = np.flatnonzero(window <= CENTER_FRACTION * peak)
        if centred.size:
            release = int(end + centred[0])
            after = np.abs(stick[release:release + quiet])
            if len(after) == quiet and np.all(after <= CENTER_FRACTION * peak) and \
                    (not releases or release - releases[-1] >= gap):
                releases.append(release)
        i = j + 1
    return releases


def release_event(gyro: np.ndarray, gyro_hf: np.ndarray, stick: np.ndarray, idx: int, axis: str,
                  fs: float) -> Optional[StickEvent]:
    move = slice(max(0, idx - int(MOVE_WINDOW_S * fs)), idx)
    sign = np.sign(np.mean(stick[move]))
    if sign == 0:
        return None
    peak = float(np.max(sign * gyro[move]))
    if peak <= 0:
        return None
    after = gyro[idx:idx + int(BOUNCE_WINDOW_S * fs)]
    bounce = max(float(np.max(-sign * after)), 0.0) / peak * 100.0
    osc = gyro_hf[idx + int(OSC_WINDOW_S[0] * fs):idx + int(OSC_WINDOW_S[1] * fs)]
    duration = OSC_WINDOW_S[1] - OSC_WINDOW_S[0]
    osc_pct = float((np.max(osc) - np.min(osc)) / 2 / peak * 100.0) if osc.size else None
    crossings = _zero_crossings(osc, OSC_HYSTERESIS * peak) if osc.size else 0
    return StickEvent(time_s=idx / fs, axis=axis, kind="arret", peak_dps=peak, bounce_pct=bounce,
                      osc_pct=osc_pct, osc_hz=crossings / 2 / duration if crossings >= OSC_MIN_CROSSINGS else None)


# --------------------------------------------------------------------------- snap starts (setpoint only)

def start_events(gyro: np.ndarray, setpoint: np.ndarray, axis: str, fs: float) -> list[StickEvent]:
    events = []
    min_len = int(PLATEAU_MIN_S * fs)
    window = int(OVERSHOOT_WINDOW_S * fs)
    above = np.abs(setpoint) > SNAP_MIN_SETPOINT_DPS
    edges = np.flatnonzero(np.diff(above.astype(np.int8)) == 1) + 1
    for start in edges:
        seg = setpoint[start:start + min_len * 3]
        if len(seg) < min_len:
            continue
        plateau = float(np.median(seg[min_len // 2:min_len * 2]))
        if abs(plateau) < SNAP_MIN_SETPOINT_DPS:  # quick flick, no real plateau
            continue
        stable = np.abs(seg[:min_len * 2] - plateau) <= PLATEAU_TOLERANCE * abs(plateau)
        reached = np.flatnonzero(stable)
        if not reached.size or stable[reached[0]:reached[0] + min_len].mean() < 0.9:
            continue
        hold = start + int(reached[0])
        sign = np.sign(plateau)
        peak = float(np.max(sign * gyro[hold:hold + window]))
        events.append(StickEvent(time_s=hold / fs, axis=axis, kind="depart", peak_dps=abs(plateau),
                                 overshoot_pct=max(peak - abs(plateau), 0.0) / abs(plateau) * 100.0))
    return events[:MAX_EVENTS_PER_AXIS]


# --------------------------------------------------------------------------- propwash zones

def propwash_oscillations(log: FlightLog) -> tuple[PropwashOscillation, ...]:
    """Band-pass first (20-75 Hz) so that large, slow stick motions cannot leak into the
    spectrum, then take the dominant frequency and the RMS of each post-punch window."""
    thr = throttle_pct(log)
    if thr is None or PROPWASH_BAND_HZ[1] >= log.fs / 2:
        return ()
    sos = signal.butter(4, PROPWASH_BAND_HZ, btype="bandpass", fs=log.fs, output="sos")
    bands = [signal.sosfiltfilt(sos, np.nan_to_num(log.fields[f"gyroADC[{i}]"]))
             for i in range(2) if log.has(f"gyroADC[{i}]")]
    if not bands:
        return ()
    win = int(PROPWASH_WINDOW_S * log.fs)
    nfft = 4 * win
    freqs = np.fft.rfftfreq(nfft, 1 / log.fs)
    in_band = (freqs >= PROPWASH_BAND_HZ[0]) & (freqs <= PROPWASH_BAND_HZ[1])
    out = []
    for idx in find_propwash_events(thr, log.fs):
        segs = [b[idx:idx + win] for b in bands]
        if len(segs[0]) < win:
            continue
        power = sum(np.abs(np.fft.rfft(seg * np.hanning(win), nfft)) ** 2 for seg in segs)
        rms = float(np.sqrt(np.mean([np.mean(seg ** 2) for seg in segs])))
        out.append(PropwashOscillation(time_s=idx / log.fs, freq_hz=float(freqs[in_band][np.argmax(power[in_band])]),
                                       rms=rms))
    return tuple(out)


# --------------------------------------------------------------------------- public

def _median(values: list[float]) -> Optional[float]:
    return float(np.median(values)) if values else None


def _summary(axis: str, events: list[StickEvent]) -> AxisSummary:
    rel = [e for e in events if e.kind == "arret"]
    starts = [e for e in events if e.kind == "depart"]
    bounces = [e.bounce_pct for e in rel if e.bounce_pct is not None]
    return AxisSummary(
        axis=axis, releases=len(rel), starts=len(starts),
        bounce_median_pct=_median(bounces),
        bounce_p90_pct=float(np.percentile(bounces, 90)) if bounces else None,
        osc_median_pct=_median([e.osc_pct for e in rel if e.osc_pct is not None]),
        osc_median_hz=_median([e.osc_hz for e in rel if e.osc_hz is not None]),
        overshoot_median_pct=_median([e.overshoot_pct for e in starts if e.overshoot_pct is not None]),
    )


def analyze_oscillations(log: FlightLog) -> Optional[OscillationReport]:
    use_setpoint = log.has("setpoint[0]")
    prefix, threshold = ("setpoint", SNAP_MIN_SETPOINT_DPS) if use_setpoint else ("rcCommand", SNAP_MIN_RC)
    if not log.has(f"{prefix}[0]"):
        return None
    events: list[StickEvent] = []
    summaries = []
    for i, axis in enumerate(AXES):
        stick, gyro = log.get(f"{prefix}[{i}]"), log.get(f"gyroADC[{i}]")
        if stick is None or gyro is None:
            continue
        stick, gyro = np.nan_to_num(stick), np.nan_to_num(gyro)
        gyro_hf = signal.sosfiltfilt(signal.butter(2, OSC_HIGHPASS_HZ, btype="highpass", fs=log.fs, output="sos"), gyro)
        axis_events = [ev for idx in find_releases(stick, threshold, log.fs)[:MAX_EVENTS_PER_AXIS]
                       if (ev := release_event(gyro, gyro_hf, stick, idx, axis, log.fs)) is not None]
        if use_setpoint:
            axis_events += start_events(gyro, stick, axis, log.fs)
        events += axis_events
        summaries.append(_summary(axis, axis_events))
    return OscillationReport(source=prefix, events=tuple(sorted(events, key=lambda e: e.time_s)),
                             axes=tuple(summaries), propwash=propwash_oscillations(log))

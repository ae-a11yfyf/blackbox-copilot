"""Battery analysis: internal resistance (R = dV/dI on current peaks), voltage sag
and the vbat_sag_compensation estimate from start-vs-end of flight."""

from __future__ import annotations

from typing import Optional

import numpy as np
from scipy.signal import find_peaks

from core.models import BatteryReport, FlightLog
from core.motors import MOTOR_COUNT, output_range
from core.profiler import detect_cells

MIN_CURRENT_A = 0.2
PEAK_SPACING_S = 1.0
PEAK_PERCENTILE = 85
BASELINE_WINDOW_S = 1.5  # look-back before each load peak
BASELINE_LOW_PERCENTILE = 20
PEAK_VOLTAGE_HALF_WINDOW_S = 0.05
MIN_DELTA_I_FRACTION = 0.2
PUNCH_THROTTLE_PCT = 70.0
EDGE_FRACTION = 0.15
SAG_FULL_SCALE = 0.12  # 12 % under-load voltage drop over the flight -> 100 % compensation
CHART_POINTS = 3000
TOP_MOTOR_PERCENTILE = 95
REST_MIN_S = 0.5
MIN_LOAD_PERCENTILE = 0.5  # robust minimum: ignores single-sample glitches


def _load_peaks(load: np.ndarray, fs: float, threshold: float) -> np.ndarray:
    peaks, _ = find_peaks(load, height=threshold, distance=max(1, int(PEAK_SPACING_S * fs)))
    return peaks


def _peak_deltas(voltage: np.ndarray, load: np.ndarray, peaks: np.ndarray, fs: float):
    """Yield (V_base, dV, dLoad) for each load peak. The baseline is the
    low-load part (lowest 20 %) of the BASELINE_WINDOW_S seconds before the peak,
    so a long load plateau still gets a meaningful reference."""
    lookback = int(BASELINE_WINDOW_S * fs)
    half = int(PEAK_VOLTAGE_HALF_WINDOW_S * fs)
    for p in peaks:
        if p - lookback < 0 or p + half >= len(voltage):
            continue
        before_load, before_v = load[p - lookback:p], voltage[p - lookback:p]
        low = before_load <= np.percentile(before_load, BASELINE_LOW_PERCENTILE)
        v_base = float(np.median(before_v[low]))
        l_base = float(np.median(before_load[low]))
        v_peak = float(np.min(voltage[p - half:p + half + 1]))
        yield v_base, v_base - v_peak, float(load[p]) - l_base


def _qualified_deltas(voltage: np.ndarray, load: np.ndarray, threshold: float, fs: float):
    """Load peaks whose load step is large enough (>= 20 % of max load) to measure sag."""
    peaks = _load_peaks(load, fs, threshold)
    min_step = MIN_DELTA_I_FRACTION * float(np.max(load))
    return [(vb, dv, dl) for vb, dv, dl in _peak_deltas(voltage, load, peaks, fs) if dl > min_step and dv > 0 and vb > 0]


def _internal_resistance(voltage: np.ndarray, current: np.ndarray, fs: float) -> Optional[float]:
    """R_int = dV / dI on current peaks, in milliohms."""
    deltas = _qualified_deltas(voltage, current, float(np.percentile(current, PEAK_PERCENTILE)), fs)
    return float(np.median([dv / di for _, dv, di in deltas])) * 1000.0 if deltas else None


def _sag_percent(voltage: np.ndarray, load: np.ndarray, threshold: float, fs: float) -> float:
    deltas = _qualified_deltas(voltage, load, threshold, fs)
    return float(np.median([dv / vb * 100.0 for vb, dv, _ in deltas])) if deltas else 0.0


def _max_motor_pct(log: FlightLog) -> Optional[np.ndarray]:
    motors = [log.get(f"motor[{i}]") for i in range(MOTOR_COUNT)]
    if any(m is None for m in motors):
        return None
    lo, hi = output_range(log)
    return (np.max(np.stack(motors), axis=0) - lo) / (hi - lo) * 100.0


def _edge_slices(n: int) -> tuple[slice, slice]:
    k = max(1, int(n * EDGE_FRACTION))
    return slice(0, k), slice(n - k, n)


def _voltage_at_max_motor(voltage: np.ndarray, motor_pct: np.ndarray) -> float:
    """Median voltage over the samples where the motors are pushed hardest."""
    top = motor_pct >= np.percentile(motor_pct, TOP_MOTOR_PERCENTILE)
    return float(np.median(voltage[top]))


def _recommended_compensation(v_load_start: float, v_load_end: float) -> int:
    """Thrust scales with voltage: the drop of the under-load voltage between the start
    and the end of the flight sets how much sag compensation is worth applying."""
    drop = (v_load_start - v_load_end) / v_load_start if v_load_start > 0 else 0.0
    value = min(100.0, max(0.0, drop) / SAG_FULL_SCALE * 100.0)
    return int(round(value / 5.0) * 5)


def _rest_voltages(voltage: np.ndarray, mask: np.ndarray, fs: float) -> tuple[Optional[float], Optional[float]]:
    """(rest voltage before takeoff, rest voltage after landing) from the ground
    phases of the log; None when the log has no ground phase long enough."""
    flying = np.flatnonzero(mask)
    if flying.size == 0 or mask.all():
        return None, None
    min_samples = int(REST_MIN_S * fs)
    before, after = voltage[:flying[0]], voltage[flying[-1] + 1:]
    start = float(np.median(before)) if before.size >= min_samples else None
    # The pack recovers after landing: the last samples are the closest to true rest.
    end = float(np.median(after[-min_samples:])) if after.size >= min_samples else None
    return start, end


def _downsample(*arrays: Optional[np.ndarray]) -> list[Optional[np.ndarray]]:
    n = len(arrays[0])
    step = max(1, n // CHART_POINTS)
    return [a[::step] if a is not None else None for a in arrays]


def analyze_battery(log: FlightLog, mask: np.ndarray, throttle: Optional[np.ndarray]) -> Optional[BatteryReport]:
    voltage = log.get("vbat_v")
    if voltage is None or detect_cells(voltage)[0] == 0:
        return None
    voltage = np.nan_to_num(voltage)
    current = log.get("current_a")
    has_current = current is not None and float(np.nanpercentile(current, 95)) > MIN_CURRENT_A
    current = np.nan_to_num(current) if has_current else None
    thr = throttle if throttle is not None else np.zeros_like(voltage)

    rint = _internal_resistance(voltage[mask], current[mask], log.fs) if has_current else None
    cells = detect_cells(voltage)[0]
    load, threshold = (current, float(np.percentile(current[mask], PEAK_PERCENTILE))) if has_current \
        else (thr, PUNCH_THROTTLE_PCT)
    sag = _sag_percent(voltage[mask], load[mask], threshold, log.fs)

    flying_v = voltage[mask]
    head, tail = _edge_slices(len(flying_v))
    v_start, v_end = float(np.median(flying_v[head])), float(np.median(flying_v[tail]))
    motor_pct = _max_motor_pct(log)
    if motor_pct is not None:
        flying_m = motor_pct[mask]
        m_start, m_end = float(np.max(flying_m[head])), float(np.max(flying_m[tail]))
        vl_start = _voltage_at_max_motor(flying_v[head], flying_m[head])
        vl_end = _voltage_at_max_motor(flying_v[tail], flying_m[tail])
    else:
        m_start = m_end = 0.0
        vl_start, vl_end = v_start, v_end

    rest_start, rest_end = _rest_voltages(voltage, mask, log.fs)
    time_s = (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6
    t_ds, v_ds, c_ds, thr_ds = _downsample(time_s, voltage, current, thr)
    return BatteryReport(
        time_s=t_ds, voltage=v_ds, current=c_ds, throttle_pct=thr_ds,
        rint_mohm=rint,
        rint_mohm_cell=rint / cells if rint is not None and cells else None,
        sag_pct=sag,
        v_start=v_start, v_end=v_end,
        motor_max_start_pct=m_start, motor_max_end_pct=m_end,
        v_load_start=vl_start, v_load_end=vl_end,
        cells=cells,
        v_rest_start=rest_start, v_rest_end=rest_end,
        v_min_load=float(np.percentile(flying_v, MIN_LOAD_PERCENTILE)),
        recommended_sag_comp=_recommended_compensation(vl_start, vl_end),
    )

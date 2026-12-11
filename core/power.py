"""Useful power: motor saturation (authority headroom) during flight."""

from __future__ import annotations

from typing import Optional

import numpy as np

from core.models import FlightLog, PowerReport
from core.motors import MOTOR_COUNT, output_range

SATURATION_LEVEL_PCT = 98.0
SATURATION_THROTTLE_MAX_PCT = 90.0  # full-throttle punches saturate by design: ignored


def analyze_power(log: FlightLog, mask: np.ndarray, throttle: Optional[np.ndarray]) -> Optional[PowerReport]:
    motors = [log.get(f"motor[{i}]") for i in range(MOTOR_COUNT)]
    if any(m is None for m in motors) or throttle is None or not mask.any():
        return None
    lo, hi = output_range(log)
    peak = (np.nanmax(np.stack(motors), axis=0) - lo) / (hi - lo) * 100.0
    sel = mask & (throttle < SATURATION_THROTTLE_MAX_PCT)
    saturation = float(np.mean(peak[sel] >= SATURATION_LEVEL_PCT) * 100.0) if sel.any() else 0.0
    return PowerReport(
        saturation_pct=saturation,
        throttle_median_pct=float(np.median(throttle[mask])),
        motor_peak_pct=float(np.percentile(peak[mask], 99)),
    )

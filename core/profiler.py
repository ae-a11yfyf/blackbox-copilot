"""Automatic drone profiling: cell count from battery voltage -> size class targets."""

from __future__ import annotations

import numpy as np

from core.models import DroneProfile, FlightLog

VOLTS_PER_CELL_REF = 4.25
MIN_VALID_VOLTAGE = 2.5

_TINY_WHOOP = dict(
    key="whoop",
    label="Tiny Whoop / Micro",
    resonance_range_hz=(45.0, 95.0),
    motor_noise_range_hz=(220.0, 550.0),
    latency_target_ms=3.5,
    rise_time_target_ms=(25.0, 40.0),
    dterm_noise_low=4.0,
    dterm_noise_high=10.0,
    rint_warn_mohm_cell=50.0,
    rint_crit_mohm_cell=90.0,
)

# 3S sits between the two classes defined in the spec: interpolated targets.
_MID_SIZE = dict(
    key="mid",
    label="Micro 3 pouces",
    resonance_range_hz=(70.0, 150.0),
    motor_noise_range_hz=(150.0, 400.0),
    latency_target_ms=4.0,
    rise_time_target_ms=(28.0, 45.0),
    dterm_noise_low=4.0,
    dterm_noise_high=10.0,
    rint_warn_mohm_cell=20.0,
    rint_crit_mohm_cell=35.0,
)

_FIVE_INCH = dict(
    key="5inch",
    label="5 pouces Freestyle/Race",
    resonance_range_hz=(100.0, 170.0),
    motor_noise_range_hz=(100.0, 260.0),
    latency_target_ms=4.5,
    rise_time_target_ms=(30.0, 50.0),
    dterm_noise_low=4.0,
    dterm_noise_high=10.0,
    rint_warn_mohm_cell=8.0,
    rint_crit_mohm_cell=15.0,
)


def detect_cells(voltage_v: np.ndarray | None) -> tuple[int, float]:
    """Return (cell count, 95th percentile voltage). 0 cells when no usable voltage."""
    if voltage_v is None or voltage_v.size == 0:
        return 0, 0.0
    valid = voltage_v[np.isfinite(voltage_v) & (voltage_v > MIN_VALID_VOLTAGE)]
    if valid.size == 0:
        return 0, 0.0
    p95 = float(np.percentile(valid, 95))
    cells = int(round(p95 / VOLTS_PER_CELL_REF))
    return max(cells, 1), p95


def _template_for(cells: int) -> dict:
    if cells in (1, 2):
        return _TINY_WHOOP
    if cells == 3:
        return _MID_SIZE
    return _FIVE_INCH


def profile_drone(log: FlightLog) -> DroneProfile:
    cells, p95 = detect_cells(log.get("vbat_v"))
    template = _template_for(cells)
    return DroneProfile(cells=cells, voltage_p95=p95, voltage_detected=cells > 0, **template)

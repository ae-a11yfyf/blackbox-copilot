"""CLI parameter names per firmware (the dynamic lowpass names changed in Betaflight 4.3)."""

from __future__ import annotations

from core.parser import firmware_version

MODERN_FILTER_NAMES_FROM = (4, 3)
# Betaflight <= 4.2 CLI names of settings renamed in 4.3.
LEGACY_CLI_NAMES = {
    "gyro_lpf1_dyn_min_hz": "dyn_lpf_gyro_min_hz",
    "gyro_lpf1_dyn_max_hz": "dyn_lpf_gyro_max_hz",
    "dterm_lpf1_dyn_min_hz": "dyn_lpf_dterm_min_hz",
    "dterm_lpf1_dyn_max_hz": "dyn_lpf_dterm_max_hz",
    "gyro_lpf2_static_hz": "gyro_lowpass2_hz",
    "dterm_lpf2_static_hz": "dterm_lowpass2_hz",
    "rpm_filter_harmonics": "gyro_rpm_notch_harmonics",
    "feedforward_smooth_factor": "ff_smooth_factor",
}


def cli_name(param: str, firmware: str) -> str:
    """CLI parameter name for this firmware."""
    version = firmware_version(firmware)
    if version is not None and version < MODERN_FILTER_NAMES_FROM:
        return LEGACY_CLI_NAMES.get(param, param)
    return param

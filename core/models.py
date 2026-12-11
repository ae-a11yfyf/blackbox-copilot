"""Immutable data structures shared by every analysis stage."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional

import numpy as np

GYRO_SCALED = "GYRO_SCALED"


@dataclass(frozen=True)
class FlightLog:
    """Decoded flight: normalised config, raw headers and per-field sample arrays."""

    source_name: str
    headers: Mapping[str, object]
    config: Mapping[str, float]
    fields: Mapping[str, np.ndarray]
    fs: float
    debug_mode: str
    firmware: str = ""
    craft_name: str = ""
    warnings: tuple[str, ...] = ()

    @property
    def has_raw_gyro(self) -> bool:
        return self.debug_mode == GYRO_SCALED and "debug[0]" in self.fields

    @property
    def duration_s(self) -> float:
        time_us = self.fields.get("time_us")
        if time_us is None or len(time_us) < 2:
            return 0.0
        return float(time_us[-1] - time_us[0]) / 1e6

    def has(self, name: str) -> bool:
        return name in self.fields

    def get(self, name: str) -> Optional[np.ndarray]:
        return self.fields.get(name)


@dataclass(frozen=True)
class DroneProfile:
    key: str
    label: str
    cells: int
    voltage_p95: float
    resonance_range_hz: tuple[float, float]
    motor_noise_range_hz: tuple[float, float]
    latency_target_ms: float
    rise_time_target_ms: tuple[float, float]
    dterm_noise_low: float
    dterm_noise_high: float
    rint_warn_mohm_cell: float
    rint_crit_mohm_cell: float
    voltage_detected: bool = True

    @property
    def headline(self) -> str:
        cells = f" {self.cells}S" if self.cells > 0 else ""
        return f"{self.label}{cells}"


@dataclass(frozen=True)
class Spectrum:
    freqs: np.ndarray
    psd: Mapping[str, np.ndarray]  # series name -> PSD


@dataclass(frozen=True)
class Resonance:
    freq_hz: float
    prominence_db: float
    is_fixed: bool
    in_expected_range: bool


@dataclass(frozen=True)
class PhaseLag:
    lag_ms: float
    per_axis_ms: Mapping[str, float]
    windows_used: int


@dataclass(frozen=True)
class DTermNoise:
    rms_per_axis: Mapping[str, float]

    @property
    def rms(self) -> float:
        values = list(self.rms_per_axis.values())
        return float(np.mean(values)) if values else 0.0


@dataclass(frozen=True)
class StepAxis:
    axis: str
    time_ms: np.ndarray
    response: np.ndarray
    segments: int
    rise_time_ms: Optional[float]
    overshoot_pct: float
    bounceback_pct: float


@dataclass(frozen=True)
class MotorReport:
    band_power_db: tuple[float, ...]
    excess_db: tuple[float, ...]
    mean_output_pct: tuple[float, ...]
    output_excess_pct: tuple[float, ...]
    noisy_motors: tuple[int, ...]  # 0-based indexes
    overworked_motors: tuple[int, ...]

    @property
    def has_alert(self) -> bool:
        return bool(self.noisy_motors or self.overworked_motors)


@dataclass(frozen=True)
class PropwashEvent:
    time_s: float
    rms: float


@dataclass(frozen=True)
class PropwashReport:
    events: tuple[PropwashEvent, ...]
    baseline_rms: float

    @property
    def mean_rms(self) -> float:
        return float(np.mean([e.rms for e in self.events])) if self.events else 0.0

    @property
    def ratio(self) -> float:
        if not self.events or self.baseline_rms <= 0:
            return 0.0
        return self.mean_rms / self.baseline_rms


@dataclass(frozen=True)
class BatteryReport:
    time_s: np.ndarray
    voltage: np.ndarray
    current: Optional[np.ndarray]
    throttle_pct: np.ndarray
    rint_mohm: Optional[float]
    rint_mohm_cell: Optional[float]
    sag_pct: float
    v_start: float
    v_end: float
    motor_max_start_pct: float
    motor_max_end_pct: float
    v_load_start: float
    v_load_end: float
    recommended_sag_comp: Optional[int]
    cells: int = 0
    v_rest_start: Optional[float] = None  # on the ground before takeoff
    v_rest_end: Optional[float] = None  # on the ground after landing
    v_min_load: float = 0.0  # lowest voltage while flying

    @property
    def v_max(self) -> float:
        return self.v_rest_start if self.v_rest_start is not None else float(np.max(self.voltage))


@dataclass(frozen=True)
class ThrottleSpectrogram:
    throttle_pct: np.ndarray
    freqs: np.ndarray
    power_db: np.ndarray  # shape (len(throttle_pct), len(freqs))
    source: str


@dataclass(frozen=True)
class SignalReport:
    flight_samples: int
    spectrum: Optional[Spectrum] = None
    resonance: Optional[Resonance] = None
    phase_lag: Optional[PhaseLag] = None
    dterm_noise: Optional[DTermNoise] = None
    motors: Optional[MotorReport] = None
    steps: Mapping[str, StepAxis] = field(default_factory=dict)
    propwash: Optional[PropwashReport] = None
    battery: Optional[BatteryReport] = None
    spectrogram: Optional[ThrottleSpectrogram] = None
    power: Optional["PowerReport"] = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PowerReport:
    saturation_pct: float  # % of flight (throttle < 90 %) with a motor >= 98 %
    throttle_median_pct: float
    motor_peak_pct: float


CRITICAL = "critique"
WARNING = "ameliorer"
OPTIMAL = "optimal"
SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, OPTIMAL: 2}

# Priority-1 pillars (CLAUDE.md §6) + the secondary mechanical check.
PILLAR_FILTERS = "filtres"
PILLAR_PID = "pid"
PILLAR_POWER = "puissance"
PILLAR_MECHANICAL = "mecanique"
PILLAR_ADVANCED = "conseils"  # manual-only advice, never in the CLI block
PRIMARY_PILLARS = (PILLAR_FILTERS, PILLAR_PID, PILLAR_POWER)


@dataclass(frozen=True)
class Finding:
    key: str
    severity: str
    title: str
    explanation: str
    metric: str = ""
    advice: str = ""
    penalty: int = 0
    pillar: str = PILLAR_FILTERS
    manual_command: str = ""  # suggested manual command (advanced advice only)


@dataclass(frozen=True)
class Diagnosis:
    findings: tuple[Finding, ...]
    health_score: int
    mechanical_alert: bool

    def has(self, key: str) -> bool:
        return any(f.key == key for f in self.findings)

    def of_pillar(self, pillar: str) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.pillar == pillar)


@dataclass(frozen=True)
class CliChange:
    param: str
    before: object
    after: object
    reason: str
    gain: str = ""  # expected in-flight benefit
    risk: str = ""  # what to watch after the change
    comment: str = ""  # short ASCII comment written above the `set` line
    cli_param: str = ""  # name used by this firmware's CLI when it differs from `param`

    @property
    def command_name(self) -> str:
        return self.cli_param or self.param


@dataclass(frozen=True)
class CliPlan:
    changes: tuple[CliChange, ...]
    text: str

    def change(self, param: str) -> Optional[CliChange]:
        return next((c for c in self.changes if c.param == param), None)


# --------------------------------------------------------------------------- before / after simulation

@dataclass(frozen=True)
class FilterChange:
    kind: str  # "gyro" | "dterm"
    cutoff_before_hz: float  # effective PT1 cutoff at the median flight throttle
    cutoff_after_hz: float

    @property
    def delay_before_ms(self) -> float:
        return 1000.0 / (2 * np.pi * self.cutoff_before_hz)

    @property
    def delay_after_ms(self) -> float:
        return 1000.0 / (2 * np.pi * self.cutoff_after_hz)

    @property
    def latency_gain_ms(self) -> float:
        return self.delay_before_ms - self.delay_after_ms


@dataclass(frozen=True)
class FilterPrediction:
    freqs: np.ndarray
    gyro_after: Mapping[str, np.ndarray]  # axis -> predicted filtered gyro PSD
    dterm_after: Mapping[str, np.ndarray]  # axis -> predicted D-term PSD
    changes: tuple[FilterChange, ...]
    gyro_noise_change_pct: Optional[float]
    dterm_noise_change_pct: Optional[float]
    lag_after_ms: Optional[float]

    def change(self, kind: str) -> Optional[FilterChange]:
        return next((c for c in self.changes if c.kind == kind), None)


@dataclass(frozen=True)
class StepPrediction:
    axis: str
    time_ms: np.ndarray
    response_after: np.ndarray
    is_model: bool  # True: fitted-model prediction; False: ideal target curve
    fit_r2: float
    overshoot_after_pct: float
    rise_after_ms: Optional[float]
    ff_modelled: bool = True  # False: a FeedForward change could not be represented by the fit


@dataclass(frozen=True)
class Prediction:
    filters: Optional[FilterPrediction] = None
    steps: Mapping[str, StepPrediction] = field(default_factory=dict)
    effects: Mapping[str, str] = field(default_factory=dict)  # CLI param -> quantified effect

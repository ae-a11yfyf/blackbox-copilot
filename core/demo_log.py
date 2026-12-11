"""Synthetic, physically plausible Tiny Whoop 1S flights for the demo buttons.

Variant "avant" (the default demo) simulates defects so every diagnostic has
something to find:
- fixed 72 Hz frame resonance,
- unbalanced propeller on motor 3 (extra 100-400 Hz vibration),
- heavy gyro filtering (~5 ms delay) with a clean D-term,
- underdamped rate response (~15 % overshoot, visible bounce-back),
- propwash bursts after throttle punches,
- a tired 1S cell (~75 mOhm internal resistance),
- two radio-link drops (LQ dip at 30 s, micro-cut at 45 s).

Variant "apres" is the same craft after applying the suggested patch and a new
propeller: lighter filters, more D, better damping, clean link. It is used by the
two-flight comparison demo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import numpy as np
from scipy import signal

from core.models import FlightLog
from core.parser import build_flight_log

FS = 2000.0
DURATION_S = 60.0
PUNCH_TIMES_S = (12.0, 22.0, 32.0, 42.0, 52.0)
RESONANCE_HZ = 72.0
PROPWASH_HZ = 38.0
BATTERY_RINT_OHM = 0.075
MOTOR_MIN, MOTOR_MAX = 48.0, 2047.0
DTERM_SCALE = 0.000529  # Betaflight D-term scaling
ACC_1G = 2048
HOVER_THROTTLE = 0.42
LINK_DIPS = ((30.0, 1.5, 0.60), (45.2, 0.15, 0.15))  # (start s, duration s, LQ fraction)

DEMO_HEADERS = {
    "Product": "Blackbox flight data recorder by Nicholas Sherlock",
    "Firmware revision": "Betaflight 4.4.2 (024f8e13d) STM32F411",
    "Craft name": "Whoop démo",
    "Log start datetime": "2026-11-28T15:42:10.000+00:00",
    "looptime": 125,
    "rollPID": [55, 90, 45],
    "pitchPID": [58, 95, 48],
    "yawPID": [55, 90, 0],
    "d_min": [32, 35, 0],
    "ff_weight": [110, 115, 90],
    "dterm_lpf1_dyn_hz": [75, 150],
    "gyro_lpf1_dyn_hz": [200, 400],
    "dyn_notch_count": 3,
    "dyn_notch_min_hz": 100,
    "dyn_notch_max_hz": 600,
    "vbat_sag_compensation": 0,
    "feedforward_smooth_factor": 25,
    "iterm_relax_cutoff": 15,
    "debug_mode": 6,
    "motorOutput": [48, 2047],
    "gyro_lpf2_static_hz": 500,
    "dterm_lpf2_static_hz": 150,
    "dshot_bidir": 1,
    "rpm_filter_harmonics": 3,
    "motor_poles": 12,
    "dyn_idle_min_rpm": 40,
    "thrust_linear": 0,
    "acc_1G": ACC_1G,
}


@dataclass(frozen=True)
class DemoVariant:
    source_name: str
    seed: int
    zeta: float
    filter_cutoff_hz: float
    filter_delay_samples: int
    motor3_vibration: float
    propwash_amp: float
    link_dips: tuple = LINK_DIPS
    header_overrides: Mapping[str, object] = field(default_factory=dict)


VARIANTS = {
    "avant": DemoVariant("vol_demo_tiny_whoop_1S.bbl", seed=7, zeta=0.5, filter_cutoff_hz=70.0,
                         filter_delay_samples=4, motor3_vibration=25.0, propwash_amp=14.0),
    "apres": DemoVariant(
        "vol_demo_apres_correctif.bbl", seed=8, zeta=0.58, filter_cutoff_hz=78.0, filter_delay_samples=3,
        motor3_vibration=5.0, propwash_amp=9.0, link_dips=(),
        header_overrides={"Log start datetime": "2026-11-29T10:05:44.000+00:00", "rollPID": [55, 90, 50],
                          "pitchPID": [58, 95, 53], "d_min": [35, 38, 0], "dterm_lpf1_dyn_hz": [90, 150],
                          "gyro_lpf1_dyn_hz": [215, 400], "vbat_sag_compensation": 20}),
}


def _smooth(x: np.ndarray, cutoff_hz: float, order: int = 1) -> np.ndarray:
    b, a = signal.butter(order, cutoff_hz, fs=FS)
    return signal.lfilter(b, a, x)


def _throttle_profile(t: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """rcCommand[3] (1000-2000): takeoff, cruising, 5 chop/punch events, landing."""
    wander = _smooth(rng.normal(0, 1, t.size), 0.3) * 60
    thr = 1420 + wander * 4
    for punch in PUNCH_TIMES_S:
        thr = np.where((t >= punch - 0.6) & (t < punch), 1080, thr)
        thr = np.where((t >= punch) & (t < punch + 0.7), 1800, thr)
    thr = _smooth(thr, 25)
    ramp_up = np.clip((t - 2.0) / 1.0, 0, 1)
    ramp_down = np.clip((DURATION_S - 2.0 - t) / 1.0, 0, 1)
    return 1000 + (thr - 1000) * ramp_up * ramp_down


def _stick_moves(t: np.ndarray, rng: np.random.Generator, amplitude: float) -> np.ndarray:
    """Rate setpoint: held stick deflections with RC smoothing."""
    target = np.zeros(t.size)
    i = int(3.5 * FS)
    while i < t.size - int(3 * FS):
        hold = int(rng.uniform(0.15, 0.5) * FS)
        pause = int(rng.uniform(0.3, 1.0) * FS)
        target[i:i + hold] = rng.choice([-1, 1]) * rng.uniform(0.3, 1.0) * amplitude
        i += hold + pause
    return _smooth(target, 25, order=2)


def _craft_response(setpoint: np.ndarray, zeta: float, wn: float = 88.0) -> np.ndarray:
    system = signal.cont2discrete(([wn ** 2], [1, 2 * zeta * wn, wn ** 2]), 1 / FS, method="bilinear")
    return signal.lfilter(system[0].ravel(), system[1], setpoint)


def _propwash(t: np.ndarray, rng: np.random.Generator, amplitude: float) -> np.ndarray:
    out = np.zeros(t.size)
    for punch in PUNCH_TIMES_S:
        dt = t - punch
        active = (dt >= 0) & (dt < 0.5)
        envelope = amplitude * np.exp(-dt[active] / 0.18)
        out[active] += envelope * np.sin(2 * np.pi * PROPWASH_HZ * dt[active] + rng.uniform(0, 2 * np.pi))
    return out


def _raw_gyro(true_rate, t, thr_frac, motor_phase, rng, variant: DemoVariant):
    resonance = (3.5 + _smooth(rng.normal(0, 1, t.size), 0.5) * 8) * np.sin(2 * np.pi * RESONANCE_HZ * t + rng.uniform(0, 6))
    motor_noise = (2.0 + 6 * thr_frac) * np.sin(motor_phase) + 3.0 * thr_frac * np.sin(2 * motor_phase)
    return (true_rate + resonance + motor_noise + _propwash(t, rng, variant.propwash_amp)
            + rng.normal(0, 1.2, t.size))


def _filtered(raw: np.ndarray, variant: DemoVariant) -> np.ndarray:
    b, a = signal.butter(2, variant.filter_cutoff_hz, fs=FS)
    lag = variant.filter_delay_samples
    delayed = np.concatenate((np.full(lag, raw[0]), raw[:-lag]))
    return signal.lfilter(b, a, delayed)


def _d_term(gyro: np.ndarray, d_gain: float) -> np.ndarray:
    b, a = signal.butter(1, 100, fs=FS)
    derivative = np.diff(signal.lfilter(b, a, gyro), prepend=gyro[0]) * FS
    return -d_gain * DTERM_SCALE * derivative


def _motors(thr_frac, roll_pid, pitch_pid, yaw_pid, motor_phase, rng, variant: DemoVariant):
    base = MOTOR_MIN + thr_frac * (MOTOR_MAX - MOTOR_MIN) * 0.95
    mix = ((-1, 1, -1), (-1, -1, 1), (1, 1, 1), (1, -1, -1))  # quad-X (roll, pitch, yaw)
    motors = []
    for i, (r, p, y) in enumerate(mix):
        amplitude = variant.motor3_vibration if i == 2 else 5.0
        vibration = amplitude * (0.4 + thr_frac) * np.sin(motor_phase * (1 + 0.01 * i))
        out = base + 1.5 * (r * roll_pid + p * pitch_pid + y * yaw_pid) + vibration + rng.normal(0, 3, thr_frac.size)
        motors.append(np.clip(out, MOTOR_MIN, MOTOR_MAX))
    return motors


def _battery(t, thr_frac, rng):
    current = 0.3 + 9.0 * thr_frac ** 1.5
    ocv = 4.18 - 0.5 * (t / DURATION_S) ** 1.2
    voltage = ocv - current * BATTERY_RINT_OHM + rng.normal(0, 0.004, t.size)
    return np.round(voltage * 100), np.round(current * 100)


def _accelerometer(thr_frac, flying, rng) -> dict[str, np.ndarray]:
    """Body-frame accelerometer: 1 g on the ground, thrust/weight in flight (+ vibration)."""
    vertical = np.where(flying > 0, thr_frac / HOVER_THROTTLE, 1.0)
    vertical = _smooth(vertical, 8)
    n = thr_frac.size
    return {
        "accSmooth[0]": np.round(rng.normal(0, 0.03, n) * ACC_1G),
        "accSmooth[1]": np.round(rng.normal(0, 0.03, n) * ACC_1G),
        "accSmooth[2]": np.round((vertical + rng.normal(0, 0.04, n)) * ACC_1G),
    }


def _link(t, rng, variant: DemoVariant) -> dict[str, np.ndarray]:
    """`rssi` channel carrying the link quality (0-1023)."""
    lq = np.clip(0.98 + rng.normal(0, 0.01, t.size), 0, 1)
    for start, duration, level in variant.link_dips:
        lq = np.where((t >= start) & (t < start + duration), level + rng.normal(0, 0.02, t.size), lq)
    n = t.size
    return {"rssi": np.round(np.clip(lq, 0, 1) * 1023), "rxSignalReceived": np.ones(n),
            "failsafePhase": np.zeros(n)}


def generate_demo_log(variant: str = "avant") -> FlightLog:
    spec = VARIANTS[variant]
    rng = np.random.default_rng(spec.seed)
    n = int(FS * DURATION_S)
    t = np.arange(n) / FS
    rc_throttle = _throttle_profile(t, rng)
    thr_frac = np.clip((rc_throttle - 1000) / 1000, 0, 1)
    flying = (thr_frac > 0.01).astype(float)
    motor_phase = 2 * np.pi * np.cumsum(220 + 330 * thr_frac) / FS
    headers = {**DEMO_HEADERS, **spec.header_overrides}
    d_gains = (headers["rollPID"][2], headers["pitchPID"][2], 0)

    columns: dict[str, np.ndarray] = {"time": np.round(t * 1e6), "rcCommand[3]": rc_throttle}
    pid_out = []
    for axis, amp in enumerate((420, 380, 150)):
        setpoint = _stick_moves(t, rng, amp) * flying
        true_rate = _craft_response(setpoint, spec.zeta)
        raw = _raw_gyro(true_rate, t, thr_frac, motor_phase, rng, spec) if axis < 2 else true_rate + rng.normal(0, 1, n)
        gyro = _filtered(raw, spec)
        d_term = _d_term(gyro, d_gains[axis])
        columns |= {f"setpoint[{axis}]": setpoint, f"rcCommand[{axis}]": setpoint / 1.5,
                    f"debug[{axis}]": np.round(raw), f"gyroADC[{axis}]": gyro, f"axisD[{axis}]": d_term}
        pid_out.append(0.05 * (setpoint - gyro) + d_term)
    columns["setpoint[3]"] = (rc_throttle - 1000)
    for i, motor in enumerate(_motors(thr_frac, *pid_out, motor_phase, rng, spec)):
        columns[f"motor[{i}]"] = np.round(motor)
    columns["vbatLatest"], columns["amperageLatest"] = _battery(t, thr_frac, rng)
    columns |= _accelerometer(thr_frac, flying, rng) | _link(t, rng, spec)
    return build_flight_log(spec.source_name, headers, columns)

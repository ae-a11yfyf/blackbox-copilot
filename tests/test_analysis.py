import numpy as np
import pytest

from core.profiler import detect_cells, profile_drone
from core.signal_proc import find_propwash_events
from core.step_response import bounceback_pct, overshoot_pct, rise_time_ms
from pipeline import analyze
from tests.conftest import make_log


@pytest.mark.parametrize("volts,cells", [(4.2, 1), (8.4, 2), (12.6, 3), (16.8, 4), (25.2, 6), (15.2, 4)])
def test_detect_cells(volts, cells):
    assert detect_cells(np.full(100, volts))[0] == cells


def test_profiles_by_cell_count():
    assert profile_drone(make_log(vbatLatest=np.full(20000, 420.0))).key == "whoop"
    assert profile_drone(make_log(vbatLatest=np.full(20000, 2500.0))).key == "5inch"
    no_voltage = profile_drone(make_log(vbatLatest=np.zeros(20000)))
    assert not no_voltage.voltage_detected


def test_step_metrics_on_known_curve():
    time_ms = np.arange(1000) * 0.5
    step = np.minimum(time_ms / 30.0, 1.0)
    assert rise_time_ms(step, time_ms) == pytest.approx(27.0, abs=0.5)
    assert overshoot_pct(step) == 0.0
    ringing = 1 + np.exp(-time_ms / 40) * np.sin(time_ms / 10) * 0.2
    assert overshoot_pct(ringing) > 10
    assert bounceback_pct(ringing, 2000.0) > 5


def test_propwash_event_detection():
    fs = 1000.0
    thr = np.full(5000, 50.0)
    thr[1000:1500] = 10.0          # 0.5 s chop
    thr[1500:2000] = 80.0          # instant punch
    thr[3000:3100] = 10.0          # too short a chop: ignored
    thr[3100:3500] = 80.0
    assert find_propwash_events(thr, fs) == [1500]


def test_demo_detects_every_simulated_defect(demo_result):
    s, d = demo_result.signals, demo_result.diagnosis
    assert demo_result.profile.key == "whoop" and demo_result.profile.cells == 1
    assert s.resonance is not None and abs(s.resonance.freq_hz - 72) <= 2 and s.resonance.is_fixed
    assert s.motors.noisy_motors == (2,)
    assert 4.5 <= s.phase_lag.lag_ms <= 6.5
    assert s.dterm_noise.rms < demo_result.profile.dterm_noise_low
    assert s.steps["roll"].overshoot_pct > 10 and s.steps["pitch"].overshoot_pct > 10
    assert len(s.propwash.events) == 5 and s.propwash.ratio > 2.5
    assert 60 <= s.battery.rint_mohm <= 100
    keys = {f.key for f in d.findings}
    assert {"motor_noise_2", "filters_heavy", "overshoot", "propwash", "frame_resonance", "battery_sag"} <= keys
    assert d.mechanical_alert
    assert 0 < d.health_score < 80


def test_degraded_mode_still_analyzes(demo_log):
    from dataclasses import replace
    fields = {k: v for k, v in demo_log.fields.items() if not k.startswith("debug[")}
    degraded = replace(demo_log, fields=fields, debug_mode="NONE")
    result = analyze(degraded)
    assert result.signals.phase_lag is None
    assert result.signals.steps and result.signals.motors is not None
    assert "set debug_mode = GYRO_SCALED" in result.cli.text
    assert result.cli.text.strip().endswith("save")


def test_minimal_log_does_not_crash():
    result = analyze(make_log(seconds=1.0))
    assert result.cli.text.strip().endswith("save")
    assert 0 <= result.diagnosis.health_score <= 100

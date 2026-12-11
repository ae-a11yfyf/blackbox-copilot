"""Regression tests for the second code review (one test per finding)."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from tests.conftest import make_log

FS = 2000.0


def test_slow_and_gps_fields_before_their_first_frame():
    from core.parser import _collect_frames, forward_fill
    frames = [SimpleNamespace(data=(0, 10.0, "")), SimpleNamespace(data=(500, 11.0, "")),
              SimpleNamespace(data=(1000, 12.0, 512)), SimpleNamespace(data=(1500, 13.0, None))]
    parser = SimpleNamespace(field_names=["time", "gyroADC[0]", "rssi"], frames=lambda: iter(frames))
    matrix, truncated = _collect_frames(parser, [(0, "time"), (1, "gyroADC[0]"), (2, "rssi")])
    assert not truncated
    assert np.isnan(matrix[0, 2]) and matrix[2, 2] == 512
    filled = forward_fill(matrix[:, 2])
    assert np.isnan(filled[0]) and np.isnan(filled[1]) and filled[3] == 512


def test_quick_flick_does_not_break_oscillations():
    from core.oscillations import start_events
    t = np.arange(0, 1, 1 / FS)
    setpoint = np.where((t > 0.2) & (t < 0.3), 400.0, 0.0)  # 0.1 s flick, back to exactly 0
    assert start_events(np.zeros_like(t), setpoint, "roll", FS) == []


def test_bench_log_is_all_ground():
    from core.phases import GROUND, label_phases
    from core.signal_proc import flight_span
    log = make_log(seconds=30, **{"rcCommand[3]": np.full(int(30 * FS), 1030.0)})
    assert set(label_phases(log)) == {GROUND}
    assert not flight_span(log).any()


def test_single_gyro_glitch_is_not_three_spikes():
    from core.anomalies import gyro_anomalies
    gyro = np.zeros(int(4 * FS))
    gyro[3000] = 900.0
    log = make_log(seconds=4, **{"gyroADC[0]": gyro})
    assert not any(a.kind == "gyro_spikes" for a in gyro_anomalies(log, np.ones(len(gyro), dtype=bool)))


def test_short_flight_current_voltage_does_not_crash():
    from core.motor_health import current_voltage
    n = int(1.5 * FS)
    rng = np.random.default_rng(1)
    current = 5 + rng.normal(0, 2, n)
    log = make_log(seconds=1.5, amperageLatest=current * 100, vbatLatest=(16.0 - current * 0.02) * 100)
    result = current_voltage(log, np.ones(n, dtype=bool))
    assert result is not None and result.correlation < -0.9


def test_link_flag_times_follow_the_log_clock():
    from core.link import analyze_link
    n = int(4 * FS)
    times = np.arange(n) / FS * 1e6
    times[4000:] += 500_000  # frames lost before the failsafe
    log = make_log(seconds=4, time=times, failsafePhase=np.where(np.arange(n) >= 6000, 2.0, 0.0))
    start, _ = analyze_link(log).failsafe[0]
    assert start == pytest.approx(3.5, abs=0.01)  # 3.0 s of samples + 0.5 s of missing frames


def test_stage_failures_are_reported_as_code_spans(demo_log, monkeypatch):
    import core.insights as ins
    monkeypatch.setattr(ins, "analyze_link", lambda log: (_ for _ in ()).throw(ValueError("bad `[x](y)` value")))
    from core.signal_proc import run_signal_analysis
    from core.profiler import profile_drone
    signals = run_signal_analysis(demo_log, profile_drone(demo_log))
    notes = ins.run_insights(demo_log, signals).notes
    assert len(notes) == 1 and notes[0].endswith("`bad '[x](y)' value`")


def test_hover_spread_alert_is_secondary(demo_result):
    from core.diagnostics_insights import hover_spread_findings
    from core.models import PILLAR_MECHANICAL
    mh = demo_result.insights.motor_health
    assert not hover_spread_findings(mh)
    spread = replace(mh, spread_by_phase=((1, 12.0),))  # 1 = HOVER
    finding = hover_spread_findings(spread)[0]
    assert finding.pillar == PILLAR_MECHANICAL and finding.penalty == 0


def test_legacy_names_cover_all_renamed_settings():
    from core.report import config_set_lines
    lines = config_set_lines({"gyro_lpf2_static_hz": 500.0, "rpm_filter_harmonics": 3.0,
                              "feedforward_smooth_factor": 25.0}, "Betaflight 4.2.9")
    assert lines == ["set ff_smooth_factor = 25", "set gyro_lowpass2_hz = 500", "set gyro_rpm_notch_harmonics = 3"]


def test_coverage_counts_airborne_time_only(demo_result):
    from core.coverage import build_coverage
    from core.phases import GROUND
    phases = demo_result.insights.phases
    grounded = replace(phases, stats=tuple(replace(s, duration_s=s.duration_s / 3) if s.phase != GROUND else s
                                           for s in phases.stats))
    coverage = build_coverage(demo_result.log, demo_result.signals, grounded, demo_result.insights.oscillations)
    assert "duration" in {i.key for i in coverage.missing}


def test_bounce_finding_is_per_axis(demo_result):
    from core.diagnostics_insights import snap_findings
    osc = demo_result.insights.oscillations
    assert not snap_findings(osc, frozenset({"roll", "pitch"}))
    only_roll = snap_findings(osc, frozenset({"roll"}))
    assert only_roll and "Pitch" in only_roll[0].metric and "Roll" not in only_roll[0].metric


def test_compare_absolute_tolerance():
    from core.compare import STABLE, WORSE, MetricDelta
    assert MetricDelta("g", "Saturation", "%", 0.0, 0.01, True, 1, 0.5).verdict == STABLE
    assert MetricDelta("g", "Saturation", "%", 0.0, 3.0, True, 1, 0.5).verdict == WORSE


def test_garbage_head_frames_are_trimmed():
    from core.parser import build_flight_log, valid_start
    n = int(5 * FS)
    good = 204_000_000 + np.arange(n) * 500.0
    times = np.concatenate(([1000.0, 984.0, 972.0], good))  # decoder garbage, then a 204 s jump
    assert valid_start(times) == 3
    columns = {"time": times, "gyroADC[0]": np.zeros(n + 3), "rcCommand[3]": np.full(n + 3, 1500.0)}
    log = build_flight_log("x.bbl", {"Firmware revision": "Betaflight 4.4.0"}, columns)
    assert log.duration_s == pytest.approx(5.0, abs=0.01) and len(log.fields["gyroADC[0]"]) == n
    mid_reset = np.concatenate((good[:5000], good[:5000]))  # a real reset later in the log is kept
    assert valid_start(mid_reset) == 0

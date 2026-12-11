import json
from dataclasses import replace

import numpy as np
import pytest

from core.compare import BETTER, INFO, STABLE, WORSE, MetricDelta, compare
from core.coverage import build_coverage
from core.report import build_report, config_set_lines, report_json, report_markdown, spectral_peaks


# --------------------------------------------------------------------------- comparison

def test_metric_verdicts():
    assert MetricDelta("g", "x", "", 10.0, 8.0, True).verdict == BETTER
    assert MetricDelta("g", "x", "", 10.0, 12.0, True).verdict == WORSE
    assert MetricDelta("g", "x", "", 10.0, 10.2, True).verdict == STABLE
    assert MetricDelta("g", "x", "", 50.0, 60.0, False).verdict == BETTER
    assert MetricDelta("g", "x", "", 10.0, 12.0, None).verdict == INFO
    assert MetricDelta("g", "x", "", None, 12.0, True).verdict == INFO


def test_demo_before_after(demo_result, demo_after_result):
    c = compare(demo_result, demo_after_result)
    by_label = {m.label: m for m in c.metrics}
    assert by_label["Dépassement Roll"].verdict == BETTER
    assert by_label["Retard gyro mesuré"].verdict == BETTER
    assert by_label["Vibration du pire moteur (vs autres)"].verdict == BETTER
    assert by_label["Bruit terme D > 150 Hz (chauffe)"].verdict == WORSE   # lighter filters: honest trade-off
    changed = {ch.param: (ch.a, ch.b) for ch in c.config_changes}
    assert changed["d_roll"] == (45.0, 50.0) and changed["dterm_lpf1_dyn_min_hz"] == (75.0, 90.0)
    assert not c.warnings
    assert c.better > c.worse


def test_compare_warns_on_different_setups(demo_result):
    other = replace(demo_result, profile=replace(demo_result.profile, cells=4, key="5inch"))
    warnings = " ".join(compare(demo_result, other).warnings)
    assert "Batteries différentes" in warnings and "Gabarits" in warnings


def test_compare_same_flight_is_stable(demo_result):
    c = compare(demo_result, demo_result)
    assert c.better == 0 and c.worse == 0 and not c.config_changes


# --------------------------------------------------------------------------- report

def test_spectral_peaks_find_a_tone():
    freqs = np.arange(0, 1000, 1.0)
    psd = np.full_like(freqs, 1e-3)
    psd[150] = 1.0
    peaks = spectral_peaks(freqs, psd)
    assert peaks[0]["freq_hz"] == 150.0 and peaks[0]["prominence_db"] > 20


def test_config_set_lines_use_firmware_names():
    config = {"p_roll": 45.0, "dterm_lpf1_dyn_min_hz": 75.0, "dshot_bidir": 1.0, "looptime": 125.0}
    modern = config_set_lines(config, "Betaflight 4.4.2")
    assert "set p_roll = 45" in modern and "set dshot_bidir = ON" in modern
    assert not any("looptime" in line for line in modern)
    assert "set dyn_lpf_dterm_min_hz = 75" in config_set_lines(config, "Betaflight 4.2.0")


def test_demo_report(demo_result):
    report = build_report(demo_result)
    parsed = json.loads(report_json(report))
    assert parsed["format"] == "blackbox-copilot-report" and parsed["health_score"] == demo_result.diagnosis.health_score
    assert any(p["freq_hz"] == pytest.approx(72, abs=1) for p in parsed["spectral_peaks"]["gyro_brut_roll"])
    assert "set d_roll = 45" in parsed["config_cli"]
    assert parsed["proposed_patch"][0]["param"] == "dterm_lpf1_dyn_min_hz"
    assert {p["phase"] for p in parsed["phases"]} >= {"stationnaire", "punch", "descente"}
    md = report_markdown(report)
    assert md.startswith("# Blackbox Co-Pilot") and "set dterm_lpf1_dyn_min_hz = 90" in md
    assert "Demande suggérée pour une IA" in md


def test_report_survives_a_minimal_log():
    from pipeline import analyze
    from tests.conftest import make_log
    report = build_report(analyze(make_log(seconds=2.0)))
    assert json.loads(report_json(report))["metrics"]["step_response"] == {}
    assert report_markdown(report)


# --------------------------------------------------------------------------- coverage

def test_demo_coverage_is_complete(demo_result):
    assert demo_result.insights.coverage.score_pct == 100


def test_coverage_lists_what_is_missing(demo_result):
    log = replace(demo_result.log, debug_mode="NONE", fs=500.0)
    coverage = build_coverage(log, demo_result.signals, demo_result.insights.phases, None)
    missing = {i.key for i in coverage.missing}
    assert {"gyro_scaled", "sample_rate", "snaps"} <= missing
    assert coverage.score_pct < 70

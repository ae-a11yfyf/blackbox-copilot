from dataclasses import replace

import numpy as np
import pytest
from scipy import signal

from core.anomalies import analyze_anomalies, log_gaps
from core.link import analyze_link
from core.models import CRITICAL, WARNING
from core.oscillations import analyze_oscillations, find_releases, release_event
from tests.conftest import make_log

FS = 2000.0


# --------------------------------------------------------------------------- oscillations

def _hf(gyro):
    return signal.sosfiltfilt(signal.butter(2, 8, btype="highpass", fs=FS, output="sos"), gyro)


def test_release_detection_requires_a_quiet_centre():
    t = np.arange(0, 2, 1 / FS)
    stick = np.where((t > 0.2) & (t < 0.6), 400.0, 0.0)
    stick[(t > 1.0) & (t < 1.3)] = 400.0
    stick[(t >= 1.3) & (t < 1.35)] = 0.0
    stick[t >= 1.35] = -400.0                       # reversed immediately: not a clean release
    releases = find_releases(stick, 200, FS)
    assert len(releases) == 1 and abs(releases[0] / FS - 0.6) < 0.01


def test_bounce_and_persistent_oscillation_are_measured():
    t = np.arange(0, 1, 1 / FS)
    stick = np.where(t < 0.4, 400.0, 0.0)
    after = t - 0.4
    gyro = np.where(t < 0.4, 400.0, -60 * np.exp(-after / 0.03) * np.sin(2 * np.pi * 8 * after)
                    + 30 * np.sin(2 * np.pi * 25 * after) * np.exp(-after / 0.5))
    event = release_event(gyro, _hf(gyro), stick, int(0.4 * FS), "roll", FS)
    assert event.bounce_pct > 8
    assert event.osc_hz == pytest.approx(25, abs=3) and event.osc_pct > 3


def test_demo_oscillations(demo_result, demo_after_result):
    before, after = demo_result.insights.oscillations, demo_after_result.insights.oscillations
    assert before.source == "setpoint"
    assert before.axis("roll").bounce_median_pct == pytest.approx(16, abs=3)   # zeta 0.5 -> ~16 %
    assert after.axis("roll").bounce_median_pct < before.axis("roll").bounce_median_pct
    assert all(a.osc_median_pct < 5 for a in before.axes)                       # no persistent shake
    assert {round(p.freq_hz / 5) * 5 for p in before.propwash} <= {35, 40}       # simulated 38 Hz


def test_oscillations_without_setpoint_use_sticks(demo_log):
    log = replace(demo_log, fields={k: v for k, v in demo_log.fields.items() if not k.startswith("setpoint")})
    report = analyze_oscillations(log)
    assert report.source == "rcCommand" and report.axis("roll").releases > 5
    assert all(e.kind == "arret" for e in report.events)


# --------------------------------------------------------------------------- link

def test_demo_link_drops(demo_result, demo_after_result):
    link = demo_result.insights.link
    kinds = sorted((round(d.start_s, 1), d.kind) for d in link.drops)
    assert kinds == [(30.0, "baisse prolongée"), (45.2, "micro-coupure")]
    assert link.primary_min < 20
    assert not demo_after_result.insights.link.drops


def test_link_flags_and_crsf_range_check():
    n = int(4 * FS)
    flags = {"rxSignalReceived": np.where((np.arange(n) > 2000) & (np.arange(n) < 2400), 0.0, 1.0),
             "failsafePhase": np.zeros(n)}
    report = analyze_link(make_log(seconds=4, **flags))
    assert report.signal_loss == ((pytest.approx(1.0005, abs=1e-3), pytest.approx(0.1995, abs=1e-3)),)
    crsf = make_log(seconds=4, headers={"debug_mode": 52},
                    **{"debug[0]": np.full(n, 70.0), "debug[2]": np.full(n, 500.0), "debug[3]": np.full(n, 5.0)})
    series = {s.key for s in analyze_link(crsf).series}
    assert "lq" not in series and "rssi_dbm" in series  # LQ of 500 % is rejected


def test_no_link_data():
    assert analyze_link(make_log()) is None


# --------------------------------------------------------------------------- anomalies

def test_demo_anomalies(demo_result):
    report = demo_result.insights.anomalies
    kinds = {a.kind for a in report.anomalies}
    assert "cell_low" in kinds and "link_critical" in kinds
    assert report.min_cell_v == pytest.approx(3.24, abs=0.03)
    assert not report.critical


def test_brownout_gyro_and_gap_detection():
    n = int(6 * FS)
    t = np.arange(n) / FS
    vbat = np.where(t < 5, 1600.0, 900.0)              # 4S collapsing to 2.25 V/cell
    gyro = np.sin(2 * np.pi * 3 * t) * 100
    gyro[[3000, 3100, 3200]] += 900                    # isolated spikes
    gyro[4000:4006] = 1999.0                           # saturation
    log = make_log(seconds=6, **{"vbatLatest": vbat, "gyroADC[0]": gyro})
    kinds = {a.kind: a.severity for a in analyze_anomalies(log, None).anomalies}
    assert kinds["brownout"] == CRITICAL and kinds["voltage_collapse"] == CRITICAL
    assert kinds["gyro_spikes"] == WARNING and kinds["gyro_saturation"] == WARNING
    times = np.arange(n) / FS * 1e6
    times[3000:] += 80_000                             # 80 ms hole
    gaps, max_gap = log_gaps(make_log(seconds=6, time=times))
    assert gaps and max_gap == pytest.approx(80.5, abs=0.5)


def test_failsafe_is_critical():
    n = int(4 * FS)
    log = make_log(seconds=4, failsafePhase=np.where(np.arange(n) > 6000, 2.0, 0.0))
    report = analyze_anomalies(log, analyze_link(log))
    assert any(a.kind == "failsafe" and a.severity == CRITICAL for a in report.anomalies)

import numpy as np
import pytest

from core.motor_health import analyze_motor_health
from core.phases import (
    CRUISE,
    DESCENT,
    GROUND,
    HOVER,
    MANEUVER,
    PUNCH,
    analyze_phases,
    label_phases,
    merge_short_runs,
)
from tests.conftest import make_log

FS = 1000.0


def _scenario():
    """10 s: ground, hover, punch, chop -> punch (propwash), flip, ground."""
    n = int(10 * FS)
    t = np.arange(n) / FS
    thr = np.full(n, 1450.0)
    thr[t < 1.0] = 1000.0
    thr[(t >= 3.0) & (t < 4.0)] = 1850.0            # punch
    thr[(t >= 5.0) & (t < 5.6)] = 1050.0            # chop ...
    thr[(t >= 5.6) & (t < 6.3)] = 1800.0            # ... then punch: propwash recovery
    thr[t >= 9.0] = 1000.0
    gyro = np.zeros(n)
    gyro[(t >= 7.0) & (t < 7.5)] = 600.0             # flip
    az = np.where(thr > 1000, (thr - 1000) / 450.0, 1.0) * 2048
    return make_log(fs=FS, seconds=10, headers={"acc_1G": 2048}, **{
        "rcCommand[3]": thr, "gyroADC[0]": gyro, "gyroADC[1]": np.zeros(n), "gyroADC[2]": np.zeros(n),
        "accSmooth[2]": az})


def _label_at(labels, seconds):
    return int(labels[int(seconds * FS)])


def test_phase_labels_follow_the_flight():
    labels = label_phases(_scenario())
    assert _label_at(labels, 0.5) == GROUND
    assert _label_at(labels, 2.0) == HOVER
    assert _label_at(labels, 3.5) == PUNCH
    assert _label_at(labels, 5.3) == DESCENT        # chop
    assert _label_at(labels, 5.8) == DESCENT        # recovery window after the punch
    assert _label_at(labels, 7.2) == MANEUVER
    assert _label_at(labels, 9.5) == GROUND


def test_short_runs_are_merged():
    labels = np.array([CRUISE] * 10 + [PUNCH] * 2 + [CRUISE] * 10, dtype=np.int8)
    assert set(merge_short_runs(labels, 5)) == {CRUISE}


def test_phase_stats_on_demo(demo_log):
    report = analyze_phases(demo_log)
    keys = {s.phase for s in report.stats}
    assert {HOVER, CRUISE, PUNCH, DESCENT, MANEUVER, GROUND} <= keys
    assert sum(s.share_pct for s in report.stats) == pytest.approx(100, abs=0.5)
    punch, hover = report.stat(PUNCH), report.stat(HOVER)
    assert punch.motor_mean_pct > hover.motor_mean_pct + 15        # punch works the motors harder
    assert punch.voltage_mean_v < hover.voltage_mean_v              # and sags the battery
    assert report.stat(DESCENT).osc_rms > report.stat(HOVER).osc_rms  # propwash shakes
    assert report.has_accel and len(report.time_s) == len(report.labels_ds)


def test_no_throttle_means_no_phases(demo_log):
    from dataclasses import replace
    log = replace(demo_log, fields={k: v for k, v in demo_log.fields.items() if k != "rcCommand[3]"})
    assert analyze_phases(log) is None


def test_motor_health_on_demo(demo_log):
    report = analyze_motor_health(demo_log, analyze_phases(demo_log).labels)
    assert len(report.motors) == 4
    assert all(0 < m.mean_pct < 100 for m in report.motors)
    cv = report.current_voltage
    assert cv.correlation < -0.95                                   # sag tracks current
    assert cv.rint_mohm == pytest.approx(75, abs=8)                 # simulated 75 mOhm
    assert report.hover_spread_pct is not None and report.hover_spread_pct < report.spread_p95_pct


def test_recovery_saturation_is_flagged():
    n = int(10 * FS)
    t = np.arange(n) / FS
    log = _scenario()
    motors = {f"motor[{i}]": np.full(n, 1000.0) for i in range(4)}
    motors["motor[1]"] = np.where((t >= 7.0) & (t < 7.5), 2047.0, 1000.0)   # pinned during the flip
    fields = {**log.fields, **motors}
    from dataclasses import replace
    log = replace(log, fields=fields, headers={**log.headers, "motorOutput": [48, 2047]})
    report = analyze_motor_health(log, label_phases(log))
    assert report.recovery_saturating == (1,)
    assert report.motors[1].sat_recovery_pct > 5

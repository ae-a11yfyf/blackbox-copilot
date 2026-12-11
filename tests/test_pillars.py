from dataclasses import replace

import numpy as np

from core.diagnostics import build_diagnosis, needs_rates_note
from core.models import (
    PILLAR_ADVANCED,
    PILLAR_FILTERS,
    PILLAR_MECHANICAL,
    PILLAR_PID,
    PILLAR_POWER,
    PRIMARY_PILLARS,
    PowerReport,
)
from core.power import analyze_power
from tests.conftest import make_log


def test_findings_are_grouped_in_pillars(demo_result):
    diag = demo_result.diagnosis
    assert {f.key for f in diag.of_pillar(PILLAR_FILTERS)} >= {"filters_heavy", "propwash", "frame_resonance"}
    assert {f.key for f in diag.of_pillar(PILLAR_PID)} == {"overshoot"}
    assert {"battery_sag", "sag_comp"} <= {f.key for f in diag.of_pillar(PILLAR_POWER)}
    assert {f.key for f in diag.of_pillar(PILLAR_ADVANCED)} == {"dyn_idle_bump", "thrust_linear_off"}
    assert all(f.pillar in (*PRIMARY_PILLARS, PILLAR_MECHANICAL, PILLAR_ADVANCED) for f in diag.findings)


def test_mechanical_is_secondary(demo_result):
    mech = demo_result.diagnosis.of_pillar(PILLAR_MECHANICAL)
    assert [f.key for f in mech] == ["motor_noise_2"]
    assert all(f.penalty == 0 and f.severity != "critique" for f in mech)
    expected = 100 - sum(f.penalty for f in demo_result.diagnosis.findings if f.pillar in PRIMARY_PILLARS)
    assert demo_result.diagnosis.health_score == expected


def test_output_excess_threshold_is_15_percent():
    from core.motors import analyze_motors
    n = 20000
    common = {"rcCommand[3]": np.full(n, 1500.0), "motor[0]": np.full(n, 1000.0),
              "motor[1]": np.full(n, 1000.0), "motor[2]": np.full(n, 1000.0)}
    mild = make_log(**common, **{"motor[3]": np.full(n, 1140.0)}, headers={"motorOutput": [48, 2047]})
    strong = make_log(**common, **{"motor[3]": np.full(n, 1180.0)}, headers={"motorOutput": [48, 2047]})
    mask = np.ones(n, dtype=bool)
    assert analyze_motors(mild, mask).overworked_motors == ()  # ~ +15 % of a 952-pt range: below
    assert analyze_motors(strong, mask).overworked_motors == (3,)


def test_saturation_ignores_full_throttle():
    n = 20000
    thr = np.full(n, 1500.0)
    thr[:5000] = 1950.0  # punch: saturation expected, ignored
    motors = {f"motor[{i}]": np.full(n, 1000.0) for i in range(4)}
    motors["motor[0]"] = np.where(np.arange(n) < 5000, 2047.0, 1000.0)
    log = make_log(**{"rcCommand[3]": thr, **motors}, headers={"motorOutput": [48, 2047]})
    report = analyze_power(log, np.ones(n, dtype=bool), np.clip((thr - 1000) / 10, 0, 100))
    assert report.saturation_pct == 0.0
    pinned = make_log(**{"rcCommand[3]": np.full(n, 1500.0), **{f"motor[{i}]": np.full(n, 2047.0) for i in range(4)}},
                      headers={"motorOutput": [48, 2047]})
    assert analyze_power(pinned, np.ones(n, dtype=bool), np.full(n, 50.0)).saturation_pct == 100.0


def test_saturation_and_rpm_findings(demo_result):
    signals = replace(demo_result.signals, power=PowerReport(saturation_pct=8.0, throttle_median_pct=40, motor_peak_pct=99))
    config = {**demo_result.log.config, "dshot_bidir": 0.0}
    diag = build_diagnosis(signals, demo_result.profile, config)
    assert diag.has("saturation") and diag.has("rpm_filter_off")


def test_rates_note_only_when_shaking(demo_result):
    assert needs_rates_note(demo_result.diagnosis)
    calm = replace(demo_result.diagnosis, findings=tuple(f for f in demo_result.diagnosis.findings
                                                         if f.pillar == PILLAR_POWER))
    assert not needs_rates_note(calm)


def test_pedagogy_mentions_real_numbers(demo_result):
    from ui import pedagogy
    gyro = pedagogy.gyro_spectrum(demo_result)
    assert "72 Hz" in gyro.read and "ms" in gyro.change
    step = pedagogy.step_response(demo_result)
    assert "1.0" in step.read and "→" in step.change
    dterm = pedagogy.dterm_spectrum(demo_result)
    assert "150 Hz" in dterm.read
    volt = pedagogy.voltage_sag(demo_result.signals.battery, demo_result.cli)
    assert "vbat_sag_compensation 0 → 20" in volt.change
    for ex in (gyro, step, dterm, volt, pedagogy.spectrogram(demo_result), pedagogy.motor_noise(demo_result.signals.motors)):
        assert ex.what and ex.read and ex.change

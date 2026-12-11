from dataclasses import replace

import numpy as np
import pytest

from cli_generator import bounded, generate_cli
from core.models import DTermNoise, PhaseLag, StepAxis


def _step(axis, overshoot, rise):
    return StepAxis(axis=axis, time_ms=np.arange(10.0), response=np.ones(10), segments=5,
                    rise_time_ms=rise, overshoot_pct=overshoot, bounceback_pct=0.0)


def test_bounded_clamps_to_twenty_percent():
    assert bounded(100, 150) == 120
    assert bounded(100, 50) == 80
    assert bounded(75, 90) == 90


def test_demo_cli_follows_rules(demo_result):
    plan = demo_result.cli
    changes = {c.param: c for c in plan.changes}
    cfg = demo_result.log.config
    assert plan.text.splitlines()[-1] == "save"
    assert changes["dterm_lpf1_dyn_min_hz"].after == cfg["dterm_lpf1_dyn_min_hz"] + 15
    assert changes["gyro_lpf1_dyn_min_hz"].after == cfg["gyro_lpf1_dyn_min_hz"] + 15
    # Clean D-term -> overshoot handled by more D (and D min), the mechanical alert does not block it.
    assert changes["d_roll"].after == round(cfg["d_roll"] * 1.1) and "p_roll" not in changes
    assert changes["d_min_roll"].after == round(cfg["d_min_roll"] * 1.1)
    assert "dyn_idle_min_rpm" not in changes  # advice only (« Conseils avancés »)
    for c in plan.changes:
        if isinstance(c.before, int) and c.before and c.param != "vbat_sag_compensation":
            assert abs(c.after - c.before) <= 0.2 * c.before + 0.5
    assert plan.text.isascii()


def test_every_set_line_is_commented_with_gain_and_risk(demo_result):
    lines = demo_result.cli.text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("set "):
            assert lines[i - 1].startswith("# ")
    for change in demo_result.cli.changes:
        assert change.gain and change.risk and change.comment


def test_mechanical_alert_never_blocks_but_is_a_risk(demo_result):
    assert demo_result.diagnosis.mechanical_alert
    slow = replace(demo_result.signals, steps={"roll": _step("roll", 1.0, 60.0), "pitch": _step("pitch", 1.0, 60.0)})
    plan = generate_cli(demo_result.log, demo_result.profile, slow, demo_result.diagnosis)
    changes = {c.param: c for c in plan.changes}
    assert {"p_roll", "f_roll", "p_pitch", "f_pitch"} <= set(changes)
    assert "Moteur 3" in changes["p_roll"].risk
    assert "Moteur 3" not in changes["vbat_sag_compensation"].risk


def test_dynamic_idle_is_never_enabled_from_zero(demo_result):
    config = {**demo_result.log.config, "dyn_idle_min_rpm": 0.0}
    log = replace(demo_result.log, config=config)
    plan = generate_cli(log, demo_result.profile, demo_result.signals, demo_result.diagnosis)
    assert plan.change("dyn_idle_min_rpm") is None


def test_slow_response_raises_ff_and_p_without_alert(demo_result):
    slow = replace(demo_result.signals, steps={"roll": _step("roll", 1.0, 60.0)})
    no_alert = replace(demo_result.diagnosis, mechanical_alert=False)
    changes = {c.param: c for c in generate_cli(demo_result.log, demo_result.profile, slow, no_alert).changes}
    assert changes["f_roll"].after == round(110 * 1.12)
    assert changes["p_roll"].after == round(55 * 1.08)


def test_overshoot_without_alert_raises_d_and_d_min(demo_result):
    signals = replace(demo_result.signals, steps={"roll": _step("roll", 15.0, 30.0)})
    no_alert = replace(demo_result.diagnosis, mechanical_alert=False)
    changes = {c.param: c for c in generate_cli(demo_result.log, demo_result.profile, signals, no_alert).changes}
    assert changes["d_roll"].after == round(45 * 1.1)
    assert changes["d_min_roll"].after == round(32 * 1.1)


def test_high_dterm_noise_lowers_dterm_filter(demo_result):
    noisy = replace(demo_result.signals, dterm_noise=DTermNoise({"roll": 20.0, "pitch": 20.0}),
                    phase_lag=PhaseLag(2.0, {}, 10), steps={})
    changes = {c.param: c for c in generate_cli(demo_result.log, demo_result.profile, noisy, demo_result.diagnosis).changes}
    assert changes["dterm_lpf1_dyn_min_hz"].after == 60
    assert "gyro_lpf1_dyn_min_hz" not in changes


@pytest.mark.parametrize("missing", ["dterm_lpf1_dyn_min_hz", "p_roll"])
def test_never_invents_values_for_missing_headers(demo_result, missing):
    config = {k: v for k, v in demo_result.log.config.items() if k != missing}
    log = replace(demo_result.log, config=config)
    plan = generate_cli(log, demo_result.profile, demo_result.signals, demo_result.diagnosis)
    assert missing not in {c.param for c in plan.changes}


def test_crafted_header_cannot_inject_cli_lines():
    from core.parser import load_log
    from pipeline import analyze
    lines = ['"Firmware revision","Betaflight 4.5.1\rset motor_poles = 2\nset p_roll = 250\nsave"',
             '"debug_mode","![x](https://evil.example/p.png)"',
             "loopIteration,time (us),gyroADC[0],gyroADC[1],rcCommand[3]"]
    lines += [f"{i},{i * 500},{i % 7},{i % 5},1500" for i in range(4000)]
    result = analyze(load_log("\n".join(lines).encode(), "evil.csv"))
    sets = [line for line in result.cli.text.splitlines() if not line.startswith("#")]
    assert sets == ["set debug_mode = GYRO_SCALED", "save"]
    assert result.log.debug_mode == "INCONNU"


def test_idle_motors_do_not_raise_mechanical_alert():
    from tests.conftest import make_log
    from core.motors import analyze_motors
    n = 20000
    log = make_log(**{"rcCommand[3]": np.full(n, 1000.0), "motor[0]": np.full(n, 60.0), "motor[1]": np.full(n, 60.0),
                      "motor[2]": np.full(n, 60.0), "motor[3]": np.full(n, 62.0)},
                   headers={"motorOutput": [48, 2047]})
    assert not analyze_motors(log, np.ones(n, dtype=bool)).overworked_motors


def test_d_max_header_keeps_its_own_name():
    from core.parser import normalize_headers
    config = normalize_headers({"d_max": [40, 46, 0]})
    assert config["d_max_roll"] == 40 and "d_min_roll" not in config


def test_rounding_never_exceeds_twenty_percent():
    assert bounded(63, 78) == 75      # 75.6 would round to 76 (+20.6 %)
    assert bounded(63, 48) == 51      # 50.4 would round to 50 (-20.6 %)
    for current in range(20, 300):
        for target in (current * 0.5, current * 1.5):
            assert abs(bounded(current, target) - current) <= 0.2 * current


def test_medium_d_noise_cuts_p_instead_of_raising_d(demo_result):
    medium = replace(demo_result.signals, dterm_noise=DTermNoise({"roll": 6.0, "pitch": 6.0}))
    plan = generate_cli(demo_result.log, demo_result.profile, medium, demo_result.diagnosis)
    assert plan.change("p_roll") is not None and plan.change("d_roll") is None
    unknown = replace(demo_result.signals, dterm_noise=None)
    plan = generate_cli(demo_result.log, demo_result.profile, unknown, demo_result.diagnosis)
    assert plan.change("p_roll") is not None and plan.change("d_roll") is None


def test_legacy_firmware_uses_old_filter_cli_names(demo_result):
    old = replace(demo_result.log, firmware="Betaflight 4.2.11 (948ba6339) STM32F405")
    plan = generate_cli(old, demo_result.profile, demo_result.signals, demo_result.diagnosis)
    assert "set dyn_lpf_dterm_min_hz = 90" in plan.text and "set dyn_lpf_gyro_min_hz = 215" in plan.text
    assert "lpf1" not in plan.text
    modern = replace(demo_result.log, firmware="Betaflight 2025.12.1")
    assert "set dterm_lpf1_dyn_min_hz" in generate_cli(modern, demo_result.profile, demo_result.signals,
                                                       demo_result.diagnosis).text

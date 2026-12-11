from dataclasses import replace

import pytest

from cli_generator import generate_cli
from core.advanced_advice import advanced_advice
from core.diagnostics import build_diagnosis
from core.models import PILLAR_ADVANCED, PRIMARY_PILLARS

ADVICE_ONLY_PARAMS = ("dyn_idle_min_rpm", "dshot_bidir", "rpm_filter_harmonics", "thrust_linear", "motor_poles")


def test_demo_advanced_card(demo_result):
    items = {f.key: f for f in demo_result.diagnosis.of_pillar(PILLAR_ADVANCED)}
    assert items["dyn_idle_bump"].manual_command == "set dyn_idle_min_rpm = 44"  # 40 +10 %, from the log
    assert items["thrust_linear_off"].manual_command == "set thrust_linear = 20"
    assert all(f.penalty == 0 for f in items.values())


def test_advice_branches(demo_result):
    profile, propwash = demo_result.profile, demo_result.signals.propwash
    keys = lambda cfg: {f.key for f in advanced_advice(cfg, propwash, profile)}  # noqa: E731
    base = dict(demo_result.log.config)
    assert "rpm_filter_off" in keys({**base, "dshot_bidir": 0.0})
    off = [f for f in advanced_advice({**base, "dyn_idle_min_rpm": 0.0}, propwash, profile) if f.key == "dyn_idle_off"]
    assert off and off[0].manual_command == ""  # never invents a value from 0
    assert not keys({k: v for k, v in base.items() if k not in ("dyn_idle_min_rpm", "thrust_linear", "dshot_bidir")})
    calm = replace(propwash, events=())
    assert "dyn_idle_bump" not in {f.key for f in advanced_advice(base, calm, profile)}


@pytest.mark.parametrize("dyn_idle", [0.0, 40.0, 150.0])
@pytest.mark.parametrize("bidir", [0.0, 1.0])
def test_advice_params_never_reach_the_cli(demo_result, dyn_idle, bidir):
    config = {**demo_result.log.config, "dyn_idle_min_rpm": dyn_idle, "dshot_bidir": bidir, "thrust_linear": 0.0}
    log = replace(demo_result.log, config=config)
    diagnosis = build_diagnosis(demo_result.signals, demo_result.profile, config)
    plan = generate_cli(log, demo_result.profile, demo_result.signals, diagnosis)
    assert not {c.param for c in plan.changes} & set(ADVICE_ONLY_PARAMS)
    assert not any(p in plan.text for p in ADVICE_ONLY_PARAMS)
    # advice never changes the health score
    primary = sum(f.penalty for f in diagnosis.findings if f.pillar in PRIMARY_PILLARS)
    assert diagnosis.health_score == 100 - primary

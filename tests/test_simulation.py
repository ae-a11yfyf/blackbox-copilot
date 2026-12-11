import numpy as np
import pytest

from core.models import CliChange, CliPlan, StepAxis
from core.simulation import (
    StepModel,
    apply_gains,
    effective_cutoff,
    fit_step,
    ideal_model,
    model_step,
    predict_step,
    pt1_power_ratio,
)
from core.step_response import overshoot_pct, rise_time_ms


def test_pt1_ratio_and_effective_cutoff():
    freqs = np.array([0.0, 100.0, 1000.0])
    ratio = pt1_power_ratio(freqs, 100.0, 200.0)
    assert ratio[0] == pytest.approx(1.0)
    assert ratio[1] == pytest.approx(2.0 / 1.25)  # lighter filter lets more through
    assert ratio[2] > ratio[1]
    assert effective_cutoff({"x_dyn_max_hz": 150}, "x", 75, 0.5) == pytest.approx(112.5)
    assert effective_cutoff({}, "x", 75, 0.5) == pytest.approx(75)


def test_fit_recovers_a_known_model():
    time_ms = np.arange(0, 500, 0.5)
    truth = StepModel(wn=90.0, zeta=0.45, tz=0.0, td=0.004)
    model, r2 = fit_step(time_ms, model_step(time_ms / 1000, truth))
    assert r2 > 0.999
    predicted = model_step(time_ms / 1000, model)
    assert overshoot_pct(predicted) == pytest.approx(overshoot_pct(model_step(time_ms / 1000, truth)), abs=0.5)


def test_gain_scaling_directions():
    base = StepModel(wn=90.0, zeta=0.45, tz=0.002, td=0.004)
    more_d = apply_gains(base, rp=1.0, rd=1.1, rf=1.0, delay_gain_s=0.0)
    less_p = apply_gains(base, rp=0.9, rd=1.0, rf=1.0, delay_gain_s=0.0)
    more_ff = apply_gains(base, rp=1.0, rd=1.0, rf=1.12, delay_gain_s=0.0)
    assert more_d.zeta > base.zeta and more_d.wn == base.wn
    assert less_p.wn < base.wn and less_p.zeta > base.zeta
    assert more_ff.tz > base.tz
    assert apply_gains(base, 1, 1, 1, 0.01).td == 0.0  # never negative


def test_ideal_model_hits_the_target_rise_time():
    t = np.arange(0, 0.3, 0.0005)
    curve = model_step(t, ideal_model(32.0))
    assert rise_time_ms(curve, t * 1000) == pytest.approx(32.0, abs=1.0)
    assert overshoot_pct(curve) < 6


def _plan(*changes):
    return CliPlan(changes=tuple(CliChange(p, b, a, "test") for p, b, a in changes), text="save")


def test_predict_step_more_d_reduces_overshoot():
    time_ms = np.arange(0, 500, 0.5)
    response = model_step(time_ms / 1000, StepModel(wn=90.0, zeta=0.45, tz=0.0, td=0.004))
    step = StepAxis("roll", time_ms, response, 10, rise_time_ms(response, time_ms), overshoot_pct(response), 0.0)
    from core.profiler import _TINY_WHOOP
    from core.models import DroneProfile
    profile = DroneProfile(cells=1, voltage_p95=4.1, **_TINY_WHOOP)
    pred = predict_step(step, _plan(("d_roll", 45, 50)), profile, 0.0)
    assert pred.is_model and pred.overshoot_after_pct < step.overshoot_pct
    assert predict_step(step, _plan(("d_pitch", 45, 50)), profile, 0.0) is None  # other axis: no change


def test_predict_step_falls_back_to_ideal_on_noise():
    rng = np.random.default_rng(1)
    time_ms = np.arange(0, 500, 0.5)
    noisy = rng.normal(1.0, 0.5, time_ms.size)
    step = StepAxis("roll", time_ms, noisy, 3, None, overshoot_pct(noisy), 0.0)
    from core.profiler import _TINY_WHOOP
    from core.models import DroneProfile
    profile = DroneProfile(cells=1, voltage_p95=4.1, **_TINY_WHOOP)
    pred = predict_step(step, _plan(("p_roll", 50, 45)), profile, 0.0)
    assert not pred.is_model and pred.rise_after_ms == pytest.approx(32.5, abs=1.5)


def test_demo_prediction(demo_result):
    pred = demo_result.prediction
    kinds = {c.kind for c in pred.filters.changes}
    assert kinds == {"gyro", "dterm"}
    assert all(c.latency_gain_ms > 0 for c in pred.filters.changes)
    assert pred.filters.dterm_noise_change_pct > 0  # lighter filters: honest noise increase
    assert pred.filters.lag_after_ms < demo_result.signals.phase_lag.lag_ms
    for axis in ("roll", "pitch"):
        assert pred.steps[axis].is_model
        assert pred.steps[axis].overshoot_after_pct < demo_result.signals.steps[axis].overshoot_pct
    assert {"d_roll", "d_min_roll", "gyro_lpf1_dyn_min_hz", "dterm_lpf1_dyn_min_hz"} <= set(pred.effects)


def test_dterm_prediction_includes_d_gain(demo_result):
    from core.simulation import predict_filters
    filters_only = CliPlan(changes=tuple(c for c in demo_result.cli.changes if "lpf" in c.param), text="save")
    with_d = predict_filters(demo_result.log, demo_result.signals, demo_result.cli)
    without_d = predict_filters(demo_result.log, demo_result.signals, filters_only)
    assert with_d.dterm_noise_change_pct > without_d.dterm_noise_change_pct + 5  # (50/45)^2 ~ +23 % power
    d_only = CliPlan(changes=(CliChange("d_roll", 45, 50, "t"),), text="save")
    pred = predict_filters(demo_result.log, demo_result.signals, d_only)
    assert pred is not None and pred.changes == () and pred.dterm_noise_change_pct > 0


def test_ff_change_flagged_when_fit_has_no_ff_zero(monkeypatch):
    import core.simulation as sim
    from core.models import DroneProfile
    from core.profiler import _TINY_WHOOP
    time_ms = np.arange(0, 500, 0.5)
    response = model_step(time_ms / 1000, StepModel(wn=60.0, zeta=0.9, tz=0.0, td=0.004))
    step = StepAxis("roll", time_ms, response, 10, rise_time_ms(response, time_ms), overshoot_pct(response), 0.0)
    profile = DroneProfile(cells=1, voltage_p95=4.1, **_TINY_WHOOP)
    monkeypatch.setattr(sim, "fit_step", lambda t, y: (StepModel(60.0, 0.9, 0.0, 0.004), 0.999))
    pred = predict_step(step, _plan(("f_roll", 100, 112), ("p_roll", 50, 54)), profile, 0.0)
    assert pred.is_model and pred.ff_modelled is False
    effects = sim._step_effects({"roll": pred}, {"roll": step}, _plan(("f_roll", 100, 112)))
    assert "non modélisé" in effects["f_roll"]


@pytest.mark.parametrize("zeta", [0.2, 0.5, 0.99, 1.0, 1.7])
@pytest.mark.parametrize("tz", [0.0, 0.004])
def test_closed_form_matches_scipy(zeta, tz):
    from scipy import signal
    t = np.arange(0, 0.3, 0.0005)
    model = StepModel(wn=90.0, zeta=zeta, tz=tz, td=0.0)
    num = [tz * 90.0 ** 2, 90.0 ** 2] if tz else [90.0 ** 2]
    _, reference = signal.step((num, [1.0, 2 * zeta * 90.0, 90.0 ** 2]), T=t)
    assert np.max(np.abs(model_step(t, model) - reference)) < 1e-6

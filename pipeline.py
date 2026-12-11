"""End-to-end analysis: FlightLog -> profile -> signals -> insights -> diagnosis -> CLI patch -> prediction."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from cli_generator import generate_cli
from core.diagnostics import build_diagnosis
from core.insights import Insights, run_insights
from core.models import CliPlan, Diagnosis, DroneProfile, FlightLog, Prediction, SignalReport
from core.profiler import profile_drone
from core.signal_proc import run_signal_analysis
from core.simulation import predict

logger = logging.getLogger("blackbox_copilot")


@dataclass(frozen=True)
class AnalysisResult:
    log: FlightLog
    profile: DroneProfile
    signals: SignalReport
    diagnosis: Diagnosis
    cli: CliPlan
    prediction: Prediction = field(default_factory=Prediction)
    insights: Insights = field(default_factory=Insights)


def _safe_prediction(log: FlightLog, signals: SignalReport, cli: CliPlan, profile: DroneProfile) -> Prediction:
    """The before/after simulation is a visual aid: it must never break the analysis."""
    try:
        return predict(log, signals, cli, profile)
    except Exception:  # noqa: BLE001 - logged, and the UI simply shows no predicted curve
        logger.exception("Before/after simulation failed")
        return Prediction()


def analyze(log: FlightLog) -> AnalysisResult:
    profile = profile_drone(log)
    signals = run_signal_analysis(log, profile)
    insights = run_insights(log, signals)
    diagnosis = build_diagnosis(signals, profile, log.config, has_setpoint=log.has("setpoint[0]"), insights=insights)
    cli = generate_cli(log, profile, signals, diagnosis)
    prediction = _safe_prediction(log, signals, cli, profile)
    return AnalysisResult(log=log, profile=profile, signals=signals, diagnosis=diagnosis, cli=cli,
                          prediction=prediction, insights=insights)

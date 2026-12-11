"""Complementary analyses (flight phases, motor health, oscillation events, RC link,
hardware anomalies, log coverage). Each stage is isolated: a failure is reported
as a note and never breaks the main diagnosis."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional, TypeVar

from core.anomalies import AnomalyReport, analyze_anomalies
from core.coverage import CoverageReport, build_coverage
from core.link import LinkReport, analyze_link
from core.models import FlightLog, SignalReport
from core.motor_health import MotorHealth, analyze_motor_health
from core.oscillations import OscillationReport, analyze_oscillations
from core.phases import PhaseReport, analyze_phases

logger = logging.getLogger("blackbox_copilot")
T = TypeVar("T")


@dataclass(frozen=True)
class Insights:
    phases: Optional[PhaseReport] = None
    motor_health: Optional[MotorHealth] = None
    oscillations: Optional[OscillationReport] = None
    link: Optional[LinkReport] = None
    anomalies: Optional[AnomalyReport] = None
    coverage: Optional[CoverageReport] = None
    notes: tuple[str, ...] = ()


def _safe(label: str, fn: Callable[..., T], notes: list[str], *args) -> Optional[T]:
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 - optional stage: logged and reported, never fatal
        logger.exception("Insight stage %s failed", label)
        detail = str(exc).replace("`", "'")[:200]  # shown as a code span: never interpreted as markdown
        notes.append(f"Analyse « {label} » impossible sur ce log : `{detail}`")
        return None


def run_insights(log: FlightLog, signals: SignalReport) -> Insights:
    notes: list[str] = []
    phases = _safe("phases de vol", analyze_phases, notes, log)
    oscillations = _safe("oscillations", analyze_oscillations, notes, log)
    link = _safe("lien radio", analyze_link, notes, log)
    return Insights(
        phases=phases,
        motor_health=_safe("moteurs détaillés", analyze_motor_health, notes, log, phases.labels if phases else None),
        oscillations=oscillations,
        link=link,
        anomalies=_safe("anomalies", analyze_anomalies, notes, log, link),
        coverage=_safe("couverture du log", build_coverage, notes, log, signals, phases, oscillations),
        notes=tuple(notes),
    )

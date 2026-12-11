"""Findings derived from the complementary analyses (stick-snap oscillations and
motor saturation during recoveries). They feed the PID and Power pillars."""

from __future__ import annotations

from typing import Optional

from core.models import PILLAR_MECHANICAL, PILLAR_PID, PILLAR_POWER, WARNING, Finding
from core.motor_health import HOVER_SPREAD_WARN_PCT, RECOVERY_SAT_WARN_PCT, MotorHealth
from core.oscillations import BOUNCE_WARN_PCT, OSC_WARN_PCT, OscillationReport
from core.thresholds import PENALTY_MINOR, PENALTY_WARNING

AXIS_FR = {"roll": "Roll", "pitch": "Pitch"}


def snap_findings(osc: Optional[OscillationReport], step_axes: frozenset[str]) -> list[Finding]:
    """Bounce-back from stick releases is only scored on axes without a step response (no double
    counting); persistent micro-oscillations are a distinct symptom and are always reported."""
    if osc is None:
        return []
    findings = []
    bouncy = [a for a in osc.axes if a.axis not in step_axes
              and a.bounce_median_pct is not None and a.bounce_median_pct > BOUNCE_WARN_PCT]
    if bouncy:
        detail = " • ".join(f"{AXIS_FR[a.axis]} {a.bounce_median_pct:.0f} % ({a.releases} arrêts)" for a in bouncy)
        findings.append(Finding(
            key="snap_bounceback", severity=WARNING, penalty=PENALTY_WARNING, pillar=PILLAR_PID,
            title="Rebond détecté après les coups de stick",
            explanation=("Quand vous relâchez le stick après un mouvement sec, le drone repart légèrement dans "
                         "l'autre sens avant de s'arrêter : signe d'un D trop faible ou d'un P/I trop fort."),
            metric=f"Rebond médian : {detail}",
            advice="Ajoutez un peu de D (ou baissez légèrement le P) puis refaites un log avec quelques flips secs.",
        ))
    shaky = [a for a in osc.axes if a.osc_median_pct is not None and a.osc_median_pct > OSC_WARN_PCT]
    if shaky:
        detail = " • ".join(f"{AXIS_FR[a.axis]} {a.osc_median_pct:.0f} %"
                            + (f" à ~{a.osc_median_hz:.0f} Hz" if a.osc_median_hz else "") for a in shaky)
        findings.append(Finding(
            key="micro_oscillations", severity=WARNING, penalty=PENALTY_MINOR, pillar=PILLAR_PID,
            title="Micro-oscillations après les arrêts",
            explanation=("Après le rebond, le drone continue de trembler au lieu de se figer : la boucle PID "
                         "manque d'amortissement (D) ou le P est trop élevé pour ce châssis."),
            metric=detail,
            advice="Vers 10-30 Hz : P trop fort ou D trop faible. Au-delà de 40 Hz : bruit/filtrage (pilier Filtres).",
        ))
    return findings


def hover_spread_findings(health: Optional[MotorHealth]) -> list[Finding]:
    """Secondary mechanical check (never scored, never blocking): motors far apart in hover."""
    if health is None or not health.hover_spread_alert:
        return []
    return [Finding(
        key="hover_spread", severity=WARNING, pillar=PILLAR_MECHANICAL,
        title=f"Moteurs déséquilibrés en stationnaire ({health.hover_spread_pct:.0f} % d'écart)",
        explanation="En vol stable les 4 moteurs devraient travailler pareil : centre de gravité décalé, "
                    "moteur faible ou hélice différente.",
        metric=f"Seuil {HOVER_SPREAD_WARN_PCT:.0f} %",
        advice="Recentrez la batterie, vérifiez hélices et moteurs (onglet Phases & moteurs).",
    )]


def recovery_saturation_findings(health: Optional[MotorHealth]) -> list[Finding]:
    if health is None or not health.recovery_saturating:
        return []
    names = ", ".join(str(i + 1) for i in health.recovery_saturating)
    worst = max(health.motors[i].sat_recovery_pct or 0.0 for i in health.recovery_saturating)
    return [Finding(
        key="recovery_saturation", severity=WARNING, penalty=PENALTY_MINOR, pillar=PILLAR_POWER,
        title=f"Moteur {names} à 100 % pendant les rattrapages",
        explanation=("Pendant les flips et les sorties de propwash, ce moteur est déjà à fond : le contrôleur ne "
                     "peut plus corriger de ce côté, le drone dérive ou tremble en sortie de figure."),
        metric=f"Saturé {worst:.0f} % du temps de rattrapage (seuil {RECOVERY_SAT_WARN_PCT:.0f} %)",
        advice="Moteur ou hélice plus faible que les autres, ou gains trop élevés : vérifiez l'onglet Phases & moteurs.",
    )]

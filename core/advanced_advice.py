"""« Conseils avancés » (CLAUDE.md §5): hardware-dependent settings — RPM filter,
Dynamic Idle, Thrust Linear. They are explained with their prerequisites and a
suggested manual command, but NEVER injected into the automatic CLI block and
never counted in the health score."""

from __future__ import annotations

import math
from typing import Mapping, Optional

from core.models import PILLAR_ADVANCED, WARNING, DroneProfile, Finding, PropwashReport
from core.thresholds import PROPWASH_WARN_RATIO

DYN_IDLE_STEP = 0.10  # suggested manual bump, bounded like every other change (±20 % max)
MAX_STEP_RATIO = 0.20
THRUST_LINEAR_START = 20


def _advice(**kwargs) -> Finding:
    return Finding(pillar=PILLAR_ADVANCED, severity=WARNING, penalty=0, **kwargs)


def _bounded_bump(value: float, ratio: float) -> int:
    return int(min(round(value * (1 + ratio)), math.floor(value * (1 + MAX_STEP_RATIO))))


def rpm_filter(config: Mapping[str, float]) -> list[Finding]:
    if config.get("dshot_bidir") != 0:
        return []
    return [_advice(
        key="rpm_filter_off", title="Activer le filtre RPM",
        explanation=("Le filtre RPM lit la vitesse réelle de chaque moteur et retire son bruit avec précision et très "
                     "peu de latence. Sans lui, les lowpass doivent filtrer plus fort, ce qui ajoute du propwash."),
        metric="dshot_bidir = OFF",
        advice=("Prérequis : ESC sous Bluejay, BLHeli_32 ou AM32 (télémétrie RPM). Avec un ESC incompatible, le drone "
                "refuse d'armer. Vérifiez aussi motor_poles (nombre d'aimants de la cloche), puis refaites un log."),
        manual_command="set dshot_bidir = ON",
    )]


def dynamic_idle(config: Mapping[str, float], propwash: Optional[PropwashReport]) -> list[Finding]:
    dyn_idle = config.get("dyn_idle_min_rpm")
    propwash_high = bool(propwash and propwash.events and propwash.ratio >= PROPWASH_WARN_RATIO)
    if dyn_idle is None or not propwash_high:
        return []
    metric = f"dyn_idle_min_rpm = {dyn_idle:.0f} • propwash ×{propwash.ratio:.1f}"
    if dyn_idle == 0:
        needs = "" if config.get("dshot_bidir") == 1 else " Il exige d'abord le DShot bidirectionnel (filtre RPM)."
        return [_advice(
            key="dyn_idle_off", title="Activer le Dynamic Idle",
            explanation=("Gaz coupés, les moteurs ralentissent trop : à la remise de gaz ils mettent du temps à "
                         "reprendre de l'autorité, ce qui aggrave le propwash." + needs),
            metric=metric,
            advice=("Activez-le dans l'onglet PID de Betaflight avec la valeur de départ du guide Betaflight pour "
                    "votre gabarit (souvent plus élevée sur petites hélices)."),
        )]
    suggested = _bounded_bump(dyn_idle, DYN_IDLE_STEP)
    return [_advice(
        key="dyn_idle_bump", title="Monter légèrement le Dynamic Idle",
        explanation=("Le propwash reste marqué : un ralenti dynamique un peu plus haut garde les moteurs plus réactifs "
                     "quand vous remettez les gaz après une descente."),
        metric=metric,
        advice=("Effet secondaire : descentes gaz coupés un peu moins rapides. Vérifiez que la télémétrie RPM reste "
                "sans erreur (onglet Moteurs) avant de voler."),
        manual_command=f"set dyn_idle_min_rpm = {suggested}",
    )]


def thrust_linear(config: Mapping[str, float], profile: DroneProfile) -> list[Finding]:
    if profile.key != "whoop" or config.get("thrust_linear") != 0:
        return []
    return [_advice(
        key="thrust_linear_off", title="Essayer le Thrust Linear (whoop)",
        explanation=("Les petits moteurs répondent mollement en bas des gaz. thrust_linear compense cette "
                     "non-linéarité : le drone devient plus précis au ralenti et en descente."),
        metric="thrust_linear = 0",
        advice=f"Commencez à {THRUST_LINEAR_START}, puis 30-40 si besoin ; refaites un log à chaque palier.",
        manual_command=f"set thrust_linear = {THRUST_LINEAR_START}",
    )]


def advanced_advice(config: Mapping[str, float], propwash: Optional[PropwashReport],
                    profile: DroneProfile) -> list[Finding]:
    return [*rpm_filter(config), *dynamic_idle(config, propwash), *thrust_linear(config, profile)]

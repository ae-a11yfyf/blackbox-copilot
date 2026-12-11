"""Pillar 3 (useful power & dynamics) and the secondary mechanical check."""

from __future__ import annotations

from typing import Mapping, Optional

from core.models import (
    CRITICAL,
    OPTIMAL,
    PILLAR_MECHANICAL,
    PILLAR_POWER,
    WARNING,
    BatteryReport,
    DroneProfile,
    Finding,
    MotorReport,
    PowerReport,
)
from core.thresholds import (
    PENALTY_CRITICAL,
    PENALTY_MINOR,
    PENALTY_WARNING,
    SATURATION_WARN_PCT,
)

SAG_WARN_PCT = 10.0
SAG_CRIT_PCT = 15.0
SAG_COMP_GAP = 10


def _power(**kwargs) -> Finding:
    return Finding(pillar=PILLAR_POWER, **kwargs)


# --------------------------------------------------------------------------- headroom & idle

def saturation_findings(power: Optional[PowerReport]) -> list[Finding]:
    if power is None:
        return []
    metric = f"Moteur à fond {power.saturation_pct:.1f} % du temps hors plein gaz • gaz médian {power.throttle_median_pct:.0f} %"
    if power.saturation_pct < SATURATION_WARN_PCT:
        return [_power(key="headroom_ok", severity=OPTIMAL, title="Marge moteur suffisante",
                       explanation="Les moteurs gardent de la réserve pour corriger, même en virage.", metric=metric)]
    return [_power(
        key="saturation", severity=WARNING, penalty=PENALTY_WARNING,
        title="Moteurs saturés : le drone manque de marge",
        explanation=("Régulièrement, au moins un moteur est déjà à fond alors que vous n'êtes pas plein gaz. "
                     "Le contrôleur n'a plus de réserve pour corriger : le drone sort de sa trajectoire en virage serré."),
        metric=metric,
        advice=("Hélices plus mordantes ou moteurs plus puissants ; si le drone oscille aussi, baissez légèrement "
                "les gains (master multiplier) plutôt que les filtres."),
    )]


# --------------------------------------------------------------------------- battery & sag

def battery_findings(bat: Optional[BatteryReport], profile: DroneProfile, config: Mapping[str, float]) -> list[Finding]:
    if bat is None:
        return []
    findings = []
    if bat.rint_mohm_cell is not None:
        r = bat.rint_mohm_cell
        metric = f"Résistance interne ≈ {r:.0f} mΩ/cellule • chute {bat.sag_pct:.0f} % sur les pics"
        severity = CRITICAL if r >= profile.rint_crit_mohm_cell else WARNING if r >= profile.rint_warn_mohm_cell else OPTIMAL
    else:
        metric = f"Chute de tension {bat.sag_pct:.0f} % sur les coups de gaz (capteur de courant absent)"
        severity = CRITICAL if bat.sag_pct >= SAG_CRIT_PCT else WARNING if bat.sag_pct >= SAG_WARN_PCT else OPTIMAL
    if severity == OPTIMAL:
        findings.append(_power(key="battery_ok", severity=OPTIMAL, title="Batterie en bonne santé",
                               explanation="La tension tient bien lors des accélérations.", metric=metric))
    else:
        findings.append(_power(
            key="battery_sag", severity=severity,
            penalty=PENALTY_CRITICAL if severity == CRITICAL else PENALTY_WARNING,
            title="Chute de tension batterie forte",
            explanation=("La tension s'effondre à chaque accélération : batterie fatiguée, trop petite, "
                         "ou connecteur/câbles qui chauffent. Le drone perd du punch en fin de pack."),
            metric=metric,
            advice="Comparez vos packs dans l'onglet Batteries ; évitez de descendre sous 3,3 V/cellule.",
        ))
    current = config.get("vbat_sag_compensation")
    if bat.recommended_sag_comp is not None and current is not None and bat.recommended_sag_comp - current >= SAG_COMP_GAP:
        findings.append(_power(
            key="sag_comp", severity=WARNING, penalty=PENALTY_MINOR,
            title="Compensation de chute de tension à activer",
            explanation=(f"À pleine puissance, la tension passe de {bat.v_load_start:.2f} V en début de vol à "
                         f"{bat.v_load_end:.2f} V en fin de vol : le drone perd du punch et réagit différemment."),
            metric=f"vbat_sag_compensation actuel {current:.0f} → conseillé {bat.recommended_sag_comp}",
            advice="Le correctif augmente progressivement vbat_sag_compensation pour un ressenti constant.",
        ))
    return findings


# --------------------------------------------------------------------------- secondary: mechanics

def mechanical_findings(motors: Optional[MotorReport]) -> list[Finding]:
    """Discreet secondary alert (CLAUDE.md §4.B): never penalises the score, never blocks."""
    if motors is None:
        return []
    findings = []
    for i in motors.noisy_motors:
        excess = motors.excess_db[i]
        findings.append(Finding(
            key=f"motor_noise_{i}", severity=WARNING, pillar=PILLAR_MECHANICAL,
            title=f"Moteur {i + 1} : vibration anormale",
            explanation=(f"Il vibre ×{10 ** (excess / 20):.1f} plus que les autres entre 100 et 400 Hz "
                         "(hélice tordue ou ébréchée, cloche voilée, roulement)."),
            metric=f"+{excess:.1f} dB vs médiane des autres moteurs",
            advice=f"Changez l'hélice du moteur {i + 1} et vérifiez que la cloche tourne rond.",
        ))
    for i in motors.overworked_motors:
        excess = motors.output_excess_pct[i]
        findings.append(Finding(
            key=f"motor_output_{i}", severity=WARNING, pillar=PILLAR_MECHANICAL,
            title=f"Moteur {i + 1} : {excess:+.0f} % de régime vs les autres",
            explanation="Il compense un défaut : moteur faible, hélice abîmée ou centre de gravité décalé.",
            metric=f"Régime moyen {motors.mean_output_pct[i]:.0f} %",
            advice="Recentrez la batterie, échangez l'hélice puis le moteur pour isoler la cause.",
        ))
    return findings

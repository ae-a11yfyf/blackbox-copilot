"""Turn signal metrics into plain-French findings grouped by pillar (CLAUDE.md §6)
and a 0-100 health score that only counts the priority-1 pillars."""

from __future__ import annotations

from typing import TYPE_CHECKING, Mapping, Optional

from core.advanced_advice import advanced_advice
from core.diagnostics_insights import hover_spread_findings, recovery_saturation_findings, snap_findings
from core.diagnostics_power import (
    battery_findings,
    mechanical_findings,
    saturation_findings,
)
from core.models import (
    CRITICAL,
    OPTIMAL,
    PILLAR_FILTERS,
    PILLAR_PID,
    PRIMARY_PILLARS,
    SEVERITY_ORDER,
    WARNING,
    Diagnosis,
    DroneProfile,
    DTermNoise,
    Finding,
    PhaseLag,
    PropwashReport,
    Resonance,
    SignalReport,
    StepAxis,
)
from core.thresholds import (
    BOUNCEBACK_MAX_PCT,
    OVERSHOOT_LOW_PCT,
    OVERSHOOT_MAX_PCT,
    PENALTY_CRITICAL,
    PENALTY_MINOR,
    PENALTY_WARNING,
    PROPWASH_CRIT_MIN_EVENTS,
    PROPWASH_CRIT_RATIO,
    PROPWASH_WARN_RATIO,
)

if TYPE_CHECKING:
    from core.insights import Insights

RESONANCE_STRONG_DB = 10.0
DTERM_CRIT_FACTOR = 1.5
AXIS_FR = {"roll": "Roll", "pitch": "Pitch", "yaw": "Yaw"}
# Findings for which the "Rates vs PID/filters" reminder is relevant.
SHAKE_KEYS = frozenset({"filters_heavy", "filters_lag", "dterm_noise_high", "frame_resonance", "propwash",
                        "overshoot", "bounceback", "slow_response", "snap_bounceback", "micro_oscillations"})


def _filters(**kwargs) -> Finding:
    return Finding(pillar=PILLAR_FILTERS, **kwargs)


def _pid(**kwargs) -> Finding:
    return Finding(pillar=PILLAR_PID, **kwargs)


def _join_axes(axes: list[str]) -> str:
    return " et ".join(AXIS_FR[a] for a in axes)


# --------------------------------------------------------------------------- pillar 1: filters

def _filter_stack_label(config: Mapping[str, float]) -> str:
    parts = []
    if config.get("dshot_bidir") == 1 and config.get("rpm_filter_harmonics"):
        parts.append(f"filtre RPM actif ({config['rpm_filter_harmonics']:.0f} harm.)")
    if config.get("dyn_notch_count"):
        parts.append(f"{config['dyn_notch_count']:.0f} notch dynamique(s)")
    return " • ".join(parts)


def _filter_balance(lag: Optional[PhaseLag], dnoise: Optional[DTermNoise], profile: DroneProfile,
                    config: Mapping[str, float]) -> list[Finding]:
    if dnoise is None and lag is None:
        return []
    noise = dnoise.rms if dnoise else None
    lag_txt = f"retard filtres {lag.lag_ms:.1f} ms (cible < {profile.latency_target_ms} ms)" if lag else \
        "retard filtres non mesurable (gyro brut absent)"
    metric = " • ".join(p for p in (f"Bruit D {noise:.1f}" if noise is not None else "", lag_txt,
                                    _filter_stack_label(config)) if p)

    if noise is not None and noise >= profile.dterm_noise_high:
        crit = noise >= profile.dterm_noise_high * DTERM_CRIT_FACTOR
        return [_filters(
            key="dterm_noise_high", severity=CRITICAL if crit else WARNING,
            penalty=PENALTY_CRITICAL if crit else PENALTY_WARNING,
            title="Trop de bruit vers les moteurs : risque de chauffe",
            explanation=("Le terme D (le « frein » des PID) amplifie les vibrations haute fréquence (> 150 Hz) et "
                         "les envoie aux moteurs. Ils chauffent, consomment plus et s'usent."),
            metric=metric,
            advice=("Touchez les moteurs après 30 s de vol : ils doivent rester tièdes. Si le filtre D dynamique est "
                    "actif, le correctif l'abaisse ; sinon baissez dterm_lpf1_static_hz à la main."),
        )]
    lag_high = lag is not None and lag.lag_ms > profile.latency_target_ms
    if lag_high and noise is not None and noise <= profile.dterm_noise_low:
        return [_filters(
            key="filters_heavy", severity=WARNING, penalty=PENALTY_WARNING,
            title="Filtres trop lourds : ils créent du propwash",
            explanation=("Votre drone est propre (peu de bruit) mais les filtres retardent le signal du gyro. "
                         "Les corrections arrivent trop tard : c'est la source principale du propwash."),
            metric=metric,
            advice="Si les filtres dynamiques sont actifs, le correctif relève leurs fréquences minimales (gyro et D).",
        )]
    if lag_high:
        return [_filters(
            key="filters_lag", severity=WARNING, penalty=PENALTY_MINOR,
            title="Retard de filtrage élevé",
            explanation="Les filtres retardent le gyro, mais le bruit reste trop présent pour les alléger sans risque.",
            metric=metric,
            advice="Réduisez d'abord les vibrations (hélices neuves, vis serrées, filtre RPM) puis refaites un log.",
        )]
    return [_filters(key="filters_ok", severity=OPTIMAL, title="Filtrage bien équilibré",
                     explanation="Bon compromis entre bruit envoyé aux moteurs et retard du gyro.", metric=metric)]


def _resonance(res: Optional[Resonance], profile: DroneProfile) -> list[Finding]:
    if res is None or res.prominence_db < RESONANCE_STRONG_DB:
        return []
    lo, hi = profile.resonance_range_hz
    kind = "fixe (indépendante des gaz)" if res.is_fixed else "qui varie avec les gaz (plutôt liée aux moteurs)"
    expected = "dans la plage attendue" if res.in_expected_range else "hors de la plage habituelle"
    return [_filters(
        key="frame_resonance", severity=WARNING, penalty=PENALTY_MINOR,
        title=f"Le châssis vibre à {res.freq_hz:.0f} Hz",
        explanation=(f"Vibration {kind}, {expected} pour un {profile.label} ({lo:.0f}-{hi:.0f} Hz). "
                     "Elle passe dans le gyro et oblige à filtrer plus fort."),
        metric=f"{res.prominence_db:.1f} dB au-dessus du bruit",
        advice="Resserrez les vis du châssis, de la stack et de la caméra ; vérifiez silentblocs et canopy.",
    )]


def _propwash(pw: Optional[PropwashReport]) -> list[Finding]:
    if pw is None:
        return []
    if not pw.events:
        return [_filters(
            key="propwash_missing", severity=WARNING, title="Propwash non mesurable",
            explanation="Aucune coupure de gaz suivie d'une remise de gaz franche dans ce vol.",
            advice="Au prochain vol : coupez les gaz 0,5 s puis remettez plein gaz (3-4 fois).",
        )]
    metric = f"{len(pw.events)} remises de gaz • oscillations ×{pw.ratio:.1f} vs vol normal (20-75 Hz)"
    if pw.ratio < PROPWASH_WARN_RATIO:
        return [_filters(key="propwash_ok", severity=OPTIMAL, title="Propwash maîtrisé",
                         explanation="Les remises de gaz après une chute restent stables.", metric=metric)]
    crit = pw.ratio >= PROPWASH_CRIT_RATIO and len(pw.events) >= PROPWASH_CRIT_MIN_EVENTS
    return [_filters(
        key="propwash", severity=CRITICAL if crit else WARNING,
        penalty=PENALTY_CRITICAL if crit else PENALTY_WARNING,
        title="Propwash marqué après les remises de gaz",
        explanation=("Quand vous remettez les gaz après une descente, le drone tremble (20-75 Hz) en traversant "
                     "son propre flux d'air. Cause n°1 : la latence des filtres ; puis le D et le Dynamic Idle."),
        metric=metric,
        advice="Le correctif réduit la latence quand c'est possible ; voir aussi les Conseils avancés (Dynamic Idle).",
    )]


# --------------------------------------------------------------------------- pillar 2: PID & FeedForward

def _step(steps: Mapping[str, StepAxis], profile: DroneProfile, has_setpoint: bool) -> list[Finding]:
    axes = [steps[a] for a in ("roll", "pitch") if a in steps]
    if not axes:
        why = ("Ce log n'enregistre pas la consigne (champ « setpoint ») : firmware trop ancien." if not has_setpoint
               else "Pas assez de mouvements francs (> 100°/s) pour mesurer la réponse des PID.")
        advice = ("Mettez à jour Betaflight (4.x) pour profiter de cette analyse." if not has_setpoint
                  else "Ajoutez des flips/rolls et des mouvements de stick secs au prochain vol.")
        return [_pid(key="step_missing", severity=WARNING, title="Réponse PID non mesurable",
                     explanation=why, advice=advice)]
    target_hi = profile.rise_time_target_ms[1]
    over = [s.axis for s in axes if s.overshoot_pct > OVERSHOOT_MAX_PCT]
    slow = [s.axis for s in axes if s.rise_time_ms is not None and s.rise_time_ms > target_hi
            and s.overshoot_pct < OVERSHOOT_LOW_PCT]
    bounce = [s.axis for s in axes if s.bounceback_pct > BOUNCEBACK_MAX_PCT]
    summary = " • ".join(
        f"{AXIS_FR[s.axis]} : montée {s.rise_time_ms:.0f} ms, dépassement {s.overshoot_pct:.0f} %"
        if s.rise_time_ms is not None else f"{AXIS_FR[s.axis]} : montée non atteinte" for s in axes)
    findings = []
    if over:
        findings.append(_pid(
            key="overshoot", severity=WARNING, penalty=PENALTY_WARNING,
            title=f"Le drone dépasse la consigne ({_join_axes(over)})",
            explanation=(f"À chaque mouvement, le drone va plus loin que demandé (> {OVERSHOOT_MAX_PCT:.0f} %) puis "
                         "revient : sensation de flottement et rebonds en fin de flip. Le D agit comme un amortisseur."),
            metric=summary, advice="Si le terme D est propre, le correctif renforce le D ; sinon il calme le P (moteurs protégés).",
        ))
    if slow:
        findings.append(_pid(
            key="slow_response", severity=WARNING, penalty=PENALTY_WARNING,
            title=f"Réponse molle ({_join_axes(slow)})",
            explanation=f"Le drone met plus de {target_hi:.0f} ms à suivre vos sticks : pilotage peu précis.",
            metric=summary, advice="Le correctif augmente le FeedForward (+12 %) et le P (+8 %).",
        ))
    if bounce:
        findings.append(_pid(
            key="bounceback", severity=WARNING, penalty=PENALTY_MINOR,
            title=f"Rebond en fin de mouvement ({_join_axes(bounce)})",
            explanation="Après un flip ou un arrêt sec, le drone oscille légèrement avant de se stabiliser.",
            metric=summary, advice="Souvent corrigé avec le dépassement ; sinon un peu plus de D ou moins d'I.",
        ))
    if not findings:
        findings.append(_pid(key="pid_ok", severity=OPTIMAL, title="Réponse PID précise",
                             explanation="Le drone suit vos sticks rapidement et sans dépasser.", metric=summary))
    return findings


# --------------------------------------------------------------------------- public

def build_diagnosis(signals: SignalReport, profile: DroneProfile, config: Mapping[str, float],
                    has_setpoint: bool = True, insights: Optional["Insights"] = None) -> Diagnosis:
    step_axes = frozenset(a for a in ("roll", "pitch") if a in signals.steps)
    findings = [
        *_filter_balance(signals.phase_lag, signals.dterm_noise, profile, config),
        *_propwash(signals.propwash),
        *_resonance(signals.resonance, profile),
        *_step(signals.steps, profile, has_setpoint),
        *saturation_findings(signals.power),
        *advanced_advice(config, signals.propwash, profile),
        *battery_findings(signals.battery, profile, config),
        *mechanical_findings(signals.motors),
        *(snap_findings(insights.oscillations, step_axes) if insights else []),
        *(recovery_saturation_findings(insights.motor_health) if insights else []),
        *(hover_spread_findings(insights.motor_health) if insights else []),
    ]
    ordered = tuple(sorted(findings, key=lambda f: SEVERITY_ORDER[f.severity]))
    primary_penalty = sum(f.penalty for f in ordered if f.pillar in PRIMARY_PILLARS)
    return Diagnosis(
        findings=ordered,
        health_score=max(0, min(100, 100 - primary_penalty)),
        mechanical_alert=bool(signals.motors and signals.motors.has_alert),
    )


def needs_rates_note(diagnosis: Diagnosis) -> bool:
    return any(f.key in SHAKE_KEYS and f.severity != OPTIMAL for f in diagnosis.findings)

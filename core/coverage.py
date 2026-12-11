"""Log coverage for the guided pre/post-flight checklist: which parts of the test
protocol were actually found in this log, so the next flight can be 100 % usable."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.models import GYRO_SCALED, FlightLog, SignalReport
from core.oscillations import OscillationReport
from core.phases import CRUISE, GROUND, HOVER, PhaseReport

MIN_FS_HZ = 1000.0
MIN_DURATION_S = 50.0
MIN_HOVER_S = 5.0
MIN_CRUISE_S = 5.0
MIN_PUNCHES = 3
MIN_SNAPS_PER_AXIS = 5


@dataclass(frozen=True)
class CoverageItem:
    key: str
    label: str
    ok: bool
    detail: str
    fix: str
    required: bool = True
    unlocks: str = ""


@dataclass(frozen=True)
class CoverageReport:
    items: tuple[CoverageItem, ...]

    @property
    def score_pct(self) -> int:
        required = [i for i in self.items if i.required]
        return round(sum(i.ok for i in required) / len(required) * 100) if required else 100

    @property
    def missing(self) -> tuple[CoverageItem, ...]:
        return tuple(i for i in self.items if not i.ok)


def _phase_seconds(phases: Optional[PhaseReport], phase: int) -> float:
    stat = phases.stat(phase) if phases else None
    return stat.duration_s if stat else 0.0


def build_coverage(log: FlightLog, signals: SignalReport, phases: Optional[PhaseReport],
                   oscillations: Optional[OscillationReport]) -> CoverageReport:
    punches = len(signals.propwash.events) if signals.propwash else 0
    snaps = {a.axis: a.releases for a in oscillations.axes} if oscillations else {}
    min_snaps = min((snaps.get("roll", 0), snaps.get("pitch", 0)))
    hover_s, cruise_s = _phase_seconds(phases, HOVER), _phase_seconds(phases, CRUISE)
    has_current = signals.battery is not None and signals.battery.current is not None
    airborne_s = (sum(s.duration_s for s in phases.stats if s.phase != GROUND) if phases else log.duration_s)
    items = (
        CoverageItem("gyro_scaled", "Gyro brut enregistré (debug_mode GYRO_SCALED)", log.debug_mode == GYRO_SCALED,
                     f"debug_mode = {log.debug_mode}", "set debug_mode = GYRO_SCALED puis save",
                     unlocks="retard des filtres, gyro brut vs filtré, simulation des filtres"),
        CoverageItem("sample_rate", "Fréquence Blackbox ≥ 1 kHz", log.fs >= MIN_FS_HZ, f"{log.fs:.0f} Hz",
                     "Onglet Blackbox : taux d'enregistrement 1 kHz minimum (2 kHz conseillé)",
                     unlocks="spectres sans aliasing"),
        CoverageItem("duration", "Vol d'au moins 50 s (1 à 3 min idéal)", airborne_s >= MIN_DURATION_S, f"{airborne_s:.0f} s en vol",
                     "Volez 1 à 3 minutes en suivant le protocole", unlocks="statistiques fiables"),
        CoverageItem("hover", "Stationnaire stable ≥ 5 s", hover_s >= MIN_HOVER_S, f"{hover_s:.1f} s détectées",
                     "Tenez un stationnaire calme 10 s au début du vol", unlocks="bruit de référence, dispersion moteurs"),
        CoverageItem("cruise", "Ligne droite / croisière ≥ 5 s", cruise_s >= MIN_CRUISE_S, f"{cruise_s:.1f} s détectées",
                     "Volez 10 s en ligne droite à gaz constant", unlocks="chauffe moteur en croisière"),
        CoverageItem("punches", "Au moins 3 remises de gaz après coupure", punches >= MIN_PUNCHES,
                     f"{punches} détectée(s)", "Coupez les gaz 0,5 s puis plein gaz, 3 à 4 fois",
                     unlocks="propwash, Dynamic Idle, chute de tension"),
        CoverageItem("snaps", "Au moins 5 coups de stick secs par axe (roll et pitch)", min_snaps >= MIN_SNAPS_PER_AXIS,
                     f"roll {snaps.get('roll', 0)} • pitch {snaps.get('pitch', 0)}",
                     "Flips/rolls secs puis stick lâché au centre, sur chaque axe",
                     unlocks="step response, bounce-back, simulation PID"),
        CoverageItem("current", "Capteur de courant", has_current, "présent" if has_current else "absent",
                     "Calibrez le capteur de courant (onglet Alimentation)", required=False,
                     unlocks="résistance interne, corrélation courant/tension"),
        CoverageItem("link", "Qualité du lien radio enregistrée", log.has("rssi") or log.debug_mode.startswith("CRSF"),
                     "présente" if log.has("rssi") else "absente",
                     "Activez une source RSSI (onglet Récepteur) pour qu'elle soit enregistrée", required=False,
                     unlocks="santé du lien, micro-coupures"),
    )
    return CoverageReport(items=items)

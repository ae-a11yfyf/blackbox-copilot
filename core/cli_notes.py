"""Expected in-flight gain, risk and short CLI comment for every parameter the
generator can change (the "commented CLI table", CLAUDE.md §8)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

UP, DOWN = "up", "down"


@dataclass(frozen=True)
class ChangeNote:
    gain: str
    risk: str
    comment: str  # ASCII-safe after normalisation, written above the `set` line


_NOTES: dict[tuple[str, Optional[str]], ChangeNote] = {
    ("dterm_lpf1_dyn_min_hz", UP): ChangeNote(
        "Terme D moins retardé : moins de propwash, fins de flip plus nettes",
        "Un peu plus de bruit vers les moteurs : touchez-les après 30 s de vol (tièdes = OK)",
        "Filtre D allege : moins de latence, moins de propwash"),
    ("dterm_lpf1_dyn_min_hz", DOWN): ChangeNote(
        "Moins de bruit dans le D : moteurs plus froids, durée de vie accrue",
        "Léger retard en plus sur le D : le propwash peut augmenter un peu",
        "Filtre D renforce : moteurs plus froids"),
    ("gyro_lpf1_dyn_min_hz", UP): ChangeNote(
        "Gyro moins retardé : corrections plus rapides, moins de propwash",
        "Surveiller la température moteur après 30 s ; revenir en arrière si chauds",
        "Filtre gyro allege : moins de latence"),
    ("gyro_lpf1_dyn_min_hz", DOWN): ChangeNote(
        "Gyro plus propre : moins de bruit vers PID et moteurs",
        "Retard en plus : propwash possiblement accru",
        "Filtre gyro renforce : signal plus propre"),
    ("p", UP): ChangeNote(
        "Trajectoire mieux verrouillée, réponse plus vive",
        "Oscillations rapides possibles : vérifiez en vol stationnaire",
        "P augmente : meilleur verrouillage"),
    ("p", DOWN): ChangeNote(
        "Moins de dépassement : arrêts plus propres, moins de flottement",
        "Un peu moins verrouillé dans le vent et en virage serré",
        "P reduit : moins de depassement"),
    ("d", UP): ChangeNote(
        "Amortit la fin des flips : moins de dépassement et de rebond",
        "Le D amplifie le bruit : touchez les moteurs après 30 s de vol",
        "D augmente : arrets plus nets, moins de rebond"),
    ("d", DOWN): ChangeNote(
        "Moins de bruit vers les moteurs",
        "Fin de flip moins amortie : léger rebond possible",
        "D reduit : moteurs plus froids"),
    ("d_min", UP): ChangeNote(
        "Garde le rapport D min/max : amortissement cohérent en vol calme et en flip",
        "Comme le D : surveiller la température moteur",
        "D min suit le D"),
    ("d_max", UP): ChangeNote(
        "Garde le rapport D min/max : amortissement cohérent en vol calme et en flip",
        "Comme le D : surveiller la température moteur",
        "D max suit le D"),
    ("f", UP): ChangeNote(
        "Réponse plus immédiate aux sticks, moins de retard ressenti",
        "Possible dépassement sur gestes très secs ; à-coups si la liaison radio est bruitée",
        "FeedForward augmente : plus reactif"),
    ("vbat_sag_compensation", UP): ChangeNote(
        "Punch constant du début à la fin du pack",
        "Aucun risque matériel ; le drone peut sembler plus vif en fin de pack",
        "Compensation de chute de tension"),
    ("debug_mode", None): ChangeNote(
        "Le prochain log enregistrera le gyro brut : analyse complète des filtres",
        "Aucun : n'affecte pas le comportement en vol",
        "Debug gyro brut pour la prochaine analyse"),
}

_FAMILY_PREFIXES = (("d_min_", "d_min"), ("d_max_", "d_max"), ("p_", "p"), ("d_", "d"), ("f_", "f"))
PID_INCREASE_FAMILIES = frozenset({"p", "d", "d_min", "d_max"})


def family(param: str) -> str:
    for prefix, name in _FAMILY_PREFIXES:
        if param.startswith(prefix) and param.endswith(("_roll", "_pitch", "_yaw")):
            return name
    return param


def note_for(param: str, before: object, after: object) -> ChangeNote:
    direction = None
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        direction = UP if after > before else DOWN
    return (_NOTES.get((family(param), direction)) or _NOTES.get((family(param), None))
            or ChangeNote("", "", param))

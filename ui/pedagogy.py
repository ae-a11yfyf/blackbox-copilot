"""3-line explanation boxes shown under every chart (CLAUDE.md §8):
what the curve shows / how to read the problem (with this log's numbers) /
what our correction will change in flight."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.fleet import BatteryHealth
from core.models import BatteryReport, CliPlan, MotorReport
from pipeline import AnalysisResult

AXIS_FR = {"roll": "Roll", "pitch": "Pitch", "yaw": "Yaw"}
NO_PID_CHANGE = "Aucun changement de PID proposé : la réponse actuelle est déjà dans la cible."


@dataclass(frozen=True)
class Explainer:
    what: str
    read: str
    change: str


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:+.0f} %"


# --------------------------------------------------------------------------- filters

def gyro_spectrum(result: AnalysisResult) -> Explainer:
    s, profile, filters = result.signals, result.profile, result.prediction.filters
    lo, hi = profile.motor_noise_range_hz
    if s.resonance is not None:
        read = (f"Le pic à {s.resonance.freq_hz:.0f} Hz signifie que le châssis vibre à cette fréquence. "
                f"Le bruit moteurs/hélices se situe vers {lo:.0f}-{hi:.0f} Hz. "
                "Plus la courbe orange est basse, plus le signal envoyé aux PID est propre.")
    else:
        read = (f"Pas de pic de châssis marqué. Le bruit moteurs/hélices se situe vers {lo:.0f}-{hi:.0f} Hz ; "
                "plus la courbe orange est basse, plus le signal envoyé aux PID est propre.")
    if not result.log.has_raw_gyro:
        read += " (Gyro brut absent : activez debug_mode = GYRO_SCALED pour voir la courbe bleue.)"
    gyro = filters.change("gyro") if filters else None
    if gyro is not None:
        change = (f"Pointillés verts : filtre gyro allégé ({gyro.cutoff_before_hz:.0f} → {gyro.cutoff_after_hz:.0f} Hz "
                  f"au gaz médian) : latence −{gyro.latency_gain_ms:.2f} ms, bruit filtré {_pct(filters.gyro_noise_change_pct)}. "
                  "Le drone corrige plus vite (moins de propwash) ; le léger surplus de bruit reste loin des moteurs.")
    else:
        change = "Aucun changement du filtre gyro proposé : le compromis bruit / latence actuel est conservé."
    return Explainer(
        what="L'intensité des vibrations captées par le gyroscope, fréquence par fréquence : "
             "en bleu avant les filtres, en orange après les filtres (ce que voient les PID).",
        read=read, change=change)


def dterm_spectrum(result: AnalysisResult) -> Explainer:
    s, profile, filters = result.signals, result.profile, result.prediction.filters
    noise = s.dterm_noise.rms if s.dterm_noise else None
    level = "—" if noise is None else (
        "élevé" if noise >= profile.dterm_noise_high else "bas" if noise <= profile.dterm_noise_low else "moyen")
    read = (f"Tout ce qui dépasse dans la zone grisée (> 150 Hz) devient de la chaleur dans les moteurs. "
            f"Bruit mesuré : {noise:.1f} ({level} ; bas ≤ {profile.dterm_noise_low:g}, élevé ≥ {profile.dterm_noise_high:g})."
            if noise is not None else "Terme D absent du log.")
    dterm = filters.change("dterm") if filters else None
    d_gain_up = any(c.param.startswith("d_") and not c.param.startswith("d_m") and c.after > c.before
                    for c in result.cli.changes if isinstance(c.after, int))
    gain_note = " et D renforcé" if d_gain_up else ""
    if dterm is not None and dterm.latency_gain_ms > 0:
        change = (f"Pointillés verts : filtre D allégé ({dterm.cutoff_before_hz:.0f} → {dterm.cutoff_after_hz:.0f} Hz)"
                  f"{gain_note} : latence D −{dterm.latency_gain_ms:.2f} ms pour des fins de flip plus nettes, bruit D "
                  f"{_pct(filters.dterm_noise_change_pct)} — touchez les moteurs après 30 s de vol.")
    elif dterm is not None:
        change = (f"Pointillés verts : filtre D renforcé ({dterm.cutoff_before_hz:.0f} → {dterm.cutoff_after_hz:.0f} Hz)"
                  f"{gain_note} : bruit D {_pct(filters.dterm_noise_change_pct)}, moteurs plus froids.")
    elif filters is not None and d_gain_up:
        change = (f"Pointillés verts : D renforcé : bruit D {_pct(filters.dterm_noise_change_pct)} "
                  "(le D amplifie aussi le bruit) — touchez les moteurs après 30 s de vol.")
    else:
        change = "Aucun changement du filtre D ni du gain D proposé."
    return Explainer(
        what="Le bruit qui traverse le terme D (l'« amortisseur » des PID) et part directement vers les moteurs.",
        read=read, change=change)


def spectrogram(result: AnalysisResult) -> Explainer:
    s, config = result.signals, result.log.config
    fixed = f" (ici {s.resonance.freq_hz:.0f} Hz)" if s.resonance else ""
    rpm_on = config.get("dshot_bidir") == 1 and config.get("rpm_filter_harmonics")
    change = ("Le filtre RPM est actif : il suit déjà les diagonales moteurs, nos corrections portent sur la latence "
              "des lowpass." if rpm_on else
              "Sans filtre RPM, les diagonales moteurs doivent être couvertes par le dynamic notch et les lowpass : "
              "activer le filtre RPM (si vos ESC le permettent) libère de la latence.")
    return Explainer(
        what="Le bruit du gyro (couleur claire = fort) selon la fréquence (horizontal) et la position des gaz (vertical).",
        read=(f"Une bande verticale = vibration fixe du châssis{fixed}. Une diagonale qui monte avec les gaz = "
              "bruit des moteurs, qui accélère quand ils tournent plus vite."),
        change=change)


# --------------------------------------------------------------------------- PID

def step_response(result: AnalysisResult) -> Explainer:
    steps, preds, profile = result.signals.steps, result.prediction.steps, result.profile
    lo, hi = profile.rise_time_target_ms
    parts = []
    for axis in ("roll", "pitch"):
        step = steps.get(axis)
        if step is None or step.rise_time_ms is None:
            continue
        verdict = ("dépasse la ligne 1.0 : le drone rebondit en fin de flip" if step.overshoot_pct > 10
                   else "reste sous 1.0 : réponse amortie")
        parts.append(f"{AXIS_FR[axis]} {verdict} ({step.overshoot_pct:.0f} %), atteint 90 % en {step.rise_time_ms:.0f} ms")
    read = ("Si la courbe dépasse la ligne pointillée 1.0, le drone va trop loin et rebondit ; si elle monte lentement, "
            f"il est mou (cible : 90 % atteint en {lo:.0f}-{hi:.0f} ms). " + " • ".join(parts) + ".")
    changes = []
    for axis, pred in preds.items():
        before = steps[axis]
        if pred.is_model:
            changes.append(f"{AXIS_FR[axis]} : dépassement {before.overshoot_pct:.0f} % → {pred.overshoot_after_pct:.0f} %")
        else:
            changes.append(f"{AXIS_FR[axis]} : courbe cible idéale (le modèle de votre drone n'a pas pu être ajusté)")
    change = (("Pointillés verts : " + " ; ".join(changes) + ". Arrêts plus nets, moins de flottement. "
               "Correction plafonnée à ±20 % par vol : la courbe turquoise pointillée montre la cible idéale "
               "vers laquelle les vols suivants vous rapprochent.")
              if changes else NO_PID_CHANGE)
    return Explainer(
        what="Comment le drone suit un coup de stick sec, reconstitué à partir de tout le vol : "
             "1.0 = exactement la vitesse de rotation demandée.",
        read=read, change=change)


# --------------------------------------------------------------------------- power, battery, mechanics

def voltage_sag(bat: BatteryReport, cli: Optional[CliPlan]) -> Explainer:
    comp = cli.change("vbat_sag_compensation") if cli else None
    change = (f"vbat_sag_compensation {comp.before} → {comp.after} : Betaflight compense la baisse de tension, "
              "le punch reste le même du début à la fin du pack." if comp else
              "Pas de changement de compensation proposé : la tension tient bien sur ce vol.")
    return Explainer(
        what="La tension de la batterie, le courant consommé et la position des gaz tout au long du vol.",
        read=(f"Chaque coup de gaz fait plonger la tension (−{bat.sag_pct:.0f} % en moyenne sur les gros pics). "
              f"À pleine puissance elle passe de {bat.v_load_start:.2f} V à {bat.v_load_end:.2f} V entre le début "
              "et la fin du vol : c'est le punch que vous perdez."),
        change=change)


def motor_noise(motors: MotorReport) -> Explainer:
    flagged = ", ".join(str(i + 1) for i in motors.noisy_motors)
    read = (f"Le moteur {flagged} dépasse la ligne +6 dB : il vibre au moins deux fois plus que les autres."
            if flagged else "Toutes les barres sont sous la ligne +6 dB : moteurs et hélices homogènes.")
    return Explainer(
        what="La vibration de chaque moteur (100-400 Hz) comparée à la moyenne des trois autres.",
        read=read,
        change="Aucun réglage logiciel : c'est mécanique (hélice, cloche, roulement). Cela ne bloque aucune "
               "correction Filtres / PID.")


def fleet_rint() -> Explainer:
    return Explainer(
        what="La résistance interne de chaque batterie, vol après vol, ramenée à une cellule.",
        read="Une courbe qui monte = une batterie qui vieillit ; une batterie nettement au-dessus des autres = "
             "la plus fatiguée de la flotte (elle chauffe et s'effondre plus vite).",
        change="Rien à régler dans Betaflight : réservez les packs fatigués aux vols tranquilles, puis retirez-les.")


def fleet_sag() -> Explainer:
    return Explainer(
        what="La chute de tension moyenne sur les gros coups de gaz, à chaque vol.",
        read="Plus la courbe est haute, plus le pack « s'écroule » quand vous accélérez : moins de punch.",
        change="vbat_sag_compensation masque une partie de l'effet, mais pas l'usure : comparez les packs entre eux.")


def fleet_min_voltage() -> Explainer:
    return Explainer(
        what="La tension la plus basse atteinte en vol, par cellule, à chaque vol.",
        read="Sous ~3,3 V/cellule en vol (ou ~3,5 V au repos), vous abîmez la batterie : atterrissez plus tôt.",
        change="Réglez une alarme de tension dans votre OSD pour ne plus descendre aussi bas.")


def fleet_summary(health: tuple[BatteryHealth, ...]) -> str:
    tired = [h.name for h in health if h.status == "fatigue"]
    return f"À surveiller : {', '.join(tired)}." if tired else "Aucune batterie ne se démarque négativement."

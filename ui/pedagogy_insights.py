"""3-line explanation boxes for the complementary analyses and the two-flight
comparison (CLAUDE.md §8): what the curve shows / how to read the problem (with
this log's numbers) / what our correction or the recommended action changes."""

from __future__ import annotations

from core.anomalies import CELL_CRIT_V, CELL_WARN_V
from core.compare import Comparison
from core.motor_health import HOVER_SPREAD_WARN_PCT, RECOVERY_SAT_WARN_PCT
from core.oscillations import BOUNCE_WARN_PCT, OSC_WARN_PCT
from core.phases import CRUISE, DESCENT, HOVER, PUNCH
from pipeline import AnalysisResult
from ui.pedagogy import Explainer

AXIS_FR = {"roll": "Roll", "pitch": "Pitch"}


def _changed(result: AnalysisResult, *prefixes: str) -> list[str]:
    return [f"{c.command_name} {c.before} → {c.after}" for c in result.cli.changes if c.param.startswith(prefixes)]


# --------------------------------------------------------------------------- phases

def phase_timeline(result: AnalysisResult) -> Explainer:
    ph = result.insights.phases
    shares = " • ".join(f"{s.label} {s.share_pct:.0f} %" for s in ph.stats)
    accel = "" if ph.has_accel else " (accéléromètre absent : découpage sur les gaz et la rotation uniquement)"
    return Explainer(
        what="Le vol découpé automatiquement en zones (bande colorée), avec les gaz et la vitesse de rotation dessous.",
        read=f"Chaque couleur est une zone : {shares}{accel}. Les métriques ci-dessous sont calculées zone par zone.",
        change="Ce découpage ne change rien au drone : il sert à voir dans quelle zone se trouve chaque problème "
               "(ex. propwash uniquement après les coupures de gaz).")


def phase_heat(result: AnalysisResult) -> Explainer:
    ph = result.insights.phases
    rows = [s for s in ph.stats if s.dterm_noise_rms is not None and s.phase in (HOVER, CRUISE, PUNCH, DESCENT)]
    worst = max(rows, key=lambda s: s.dterm_noise_rms) if rows else None
    read = (f"Plus la barre est haute, plus le D envoie de bruit (donc de chaleur) aux moteurs. Pire zone : "
            f"{worst.label} ({worst.dterm_noise_rms:.2f})." if worst else "Terme D absent du log.")
    filters = _changed(result, "dterm_lpf1", "gyro_lpf1", "d_")
    change = (f"Le correctif ({', '.join(filters)}) modifie ce bruit : refaites un log et comparez cette barre zone "
              "par zone dans l'onglet Comparer." if filters else
              "Aucun changement de filtre ou de D proposé : si une zone chauffe, c'est souvent une hélice ou un moteur.")
    return Explainer(what="Le bruit du terme D au-dessus de 150 Hz (ce qui fait chauffer les moteurs), zone par zone.",
                     read=read, change=change)


def phase_osc(result: AnalysisResult) -> Explainer:
    ph = result.insights.phases
    descent, hover = ph.stat(DESCENT), ph.stat(HOVER)
    ratio = (descent.osc_rms / hover.osc_rms) if descent and hover and descent.osc_rms and hover.osc_rms else None
    read = ("Une barre « Descente / propwash » bien plus haute que « Stationnaire » = le drone tremble quand il traverse "
            "son propre flux d'air." + (f" Ici ×{ratio:.1f}." if ratio else ""))
    return Explainer(
        what="L'intensité des tremblements 20-75 Hz (la bande du propwash) dans chaque zone de vol.", read=read,
        change="Les filtres allégés et le D renforcé du correctif visent à faire baisser la barre « Descente / propwash ».")


# --------------------------------------------------------------------------- motors

def motor_distribution(result: AnalysisResult) -> Explainer:
    mh = result.insights.motor_health
    hover = mh.hover_spread_pct
    sat = ", ".join(str(i + 1) for i in mh.recovery_saturating)
    read = (f"Les 4 boîtes doivent se ressembler. Écart moyen entre moteurs : {mh.spread_mean_pct:.1f} % "
            + (f"(en stationnaire {hover:.1f} %, alerte au-delà de {HOVER_SPREAD_WARN_PCT:.0f} %). " if hover is not None else ". ")
            + (f"Moteur {sat} touche 100 % pendant les rattrapages (≥ {RECOVERY_SAT_WARN_PCT:.0f} % du temps)."
               if sat else "Aucun moteur ne reste bloqué à 100 % pendant les rattrapages."))
    return Explainer(
        what="La plage de travail de chaque moteur en vol : la boîte contient la moitié du temps, les traits le reste.",
        read=read,
        change="Pas de réglage automatique ici : un moteur qui travaille plus que les autres se corrige par l'hélice, "
               "le moteur ou le centrage de la batterie.")


def current_voltage(result: AnalysisResult) -> Explainer:
    cv = result.insights.motor_health.current_voltage
    quality = "excellente" if cv.correlation <= -0.9 else "correcte" if cv.correlation <= -0.6 else "faible"
    lag = f" La tension réagit {cv.lag_ms:.0f} ms après le courant." if abs(cv.lag_ms) >= 1 else ""
    return Explainer(
        what="Chaque point = un instant du vol : le courant consommé (horizontal) et la tension (vertical).",
        read=(f"Plus la pente orange est raide, plus la batterie s'effondre quand vous accélérez (R ≈ {cv.rint_mohm:.0f} mΩ). "
              f"Corrélation {quality} (r = {cv.correlation:.2f}) : une valeur proche de -1 signifie une mesure fiable.{lag}"),
        change="Rien à régler dans Betaflight : comparez vos packs dans l'onglet Batteries, une pente qui augmente "
               "de vol en vol = batterie qui vieillit.")


# --------------------------------------------------------------------------- oscillations

def snap_bounces(result: AnalysisResult) -> Explainer:
    osc = result.insights.oscillations
    parts = [f"{AXIS_FR[a.axis]} : rebond médian {a.bounce_median_pct:.0f} % sur {a.releases} arrêts"
             + (f", micro-oscillation {a.osc_median_pct:.0f} %" if a.osc_median_pct and a.osc_median_pct > OSC_WARN_PCT else "")
             for a in osc.axes if a.bounce_median_pct is not None]
    source = "" if osc.source == "setpoint" else " (détecté sur les sticks : firmware sans setpoint)"
    pid = _changed(result, "d_", "p_", "f_")
    return Explainer(
        what="Chaque point = un coup de stick relâché : de combien le drone est reparti dans l'autre sens avant de s'arrêter.",
        read=(f"Au-dessus de la ligne {BOUNCE_WARN_PCT:.0f} %, le drone rebondit en fin de flip. " + " • ".join(parts)
              + source + "."),
        change=(f"Le correctif ({', '.join(pid)}) amortit ces arrêts : les points devraient descendre au prochain vol."
                if pid else "Aucun changement de PID proposé : les arrêts sont déjà propres."))


def propwash_events(result: AnalysisResult) -> Explainer:
    osc = result.insights.oscillations
    freqs = sorted({round(p.freq_hz) for p in osc.propwash})
    return Explainer(
        what="L'intensité des tremblements juste après chaque remise de gaz, avec leur fréquence dominante.",
        read=(f"Des barres hautes = propwash marqué. Fréquence(s) : {', '.join(f'{f} Hz' for f in freqs)}. "
              "Vers 20-50 Hz c'est typiquement du propwash ; une fréquence fixe plus haute pointe plutôt un châssis qui vibre."),
        change="Moins de latence des filtres et un D plus présent (correctif) réduisent ces barres ; le Dynamic Idle "
               "(Conseils avancés) aide aussi.")


# --------------------------------------------------------------------------- link & safety

def link_timeline(result: AnalysisResult) -> Explainer:
    link = result.insights.link
    primary = link.primary()
    drops = " • ".join(f"{d.kind} à {d.start_s:.1f} s ({d.duration_s * 1000:.0f} ms, min {d.worst:.0f} {d.metric})"
                       for d in link.drops[:4])
    maneuver = (f" {link.drops_in_maneuver_pct:.0f} % des baisses arrivent pendant des flips : orientation des antennes ?"
                if link.drops_in_maneuver_pct is not None and link.drops_in_maneuver_pct >= 50 else "")
    read = (f"Les zones rouges sont des baisses sous le seuil pointillé. {(drops + '.') if drops else 'Aucune baisse détectée.'}"
            f"{maneuver}"
            if primary else "Seuls les drapeaux du récepteur sont enregistrés (pas de valeur continue).")
    return Explainer(
        what="La qualité du lien radio pendant le vol (et la distance si un GPS est présent).", read=read,
        change="Pas de réglage Betaflight : orientez les antennes en V, éloignez-les des moteurs et du VTX, "
               "et réglez une alarme OSD de qualité de lien avant de voler plus loin.")


def link_vs_distance(result: AnalysisResult) -> Explainer:
    corr = result.insights.link.distance_correlation
    trend = ("le lien baisse nettement avec la distance" if corr is not None and corr < -0.5
             else "pas de lien net avec la distance : cherchez plutôt un obstacle ou l'orientation de l'antenne")
    return Explainer(what="La qualité du lien en fonction de la distance au point de décollage.",
                     read=f"Points qui descendent vers la droite = portée limite. Ici : {trend}.",
                     change="Augmentez la puissance d'émission ou améliorez les antennes avant d'aller plus loin.")


def cell_voltage(result: AnalysisResult) -> Explainer:
    anomalies = result.insights.anomalies
    low = (f"Minimum {anomalies.min_cell_v:.2f} V/cellule, {anomalies.time_below_warn_s:.1f} s sous {CELL_WARN_V} V."
           if anomalies.min_cell_v is not None else "")
    return Explainer(
        what="La tension par cellule pendant tout le vol, avec les anomalies détectées (croix).",
        read=(f"Sous la ligne orange ({CELL_WARN_V} V) la batterie souffre ; sous la rouge ({CELL_CRIT_V} V) le drone "
              f"peut décrocher ou redémarrer. {low}"),
        change="Atterrissez plus tôt (alarme OSD vers 3,5 V/cellule au repos) ; vbat_sag_compensation du correctif "
               "garde le punch mais ne protège pas la batterie.")


# --------------------------------------------------------------------------- comparison

def compare_spectrum(comparison: Comparison, label: str, metric_label: str) -> Explainer:
    metric = next((m for m in comparison.metrics if m.label == metric_label), None)
    delta = (f"{metric_label} : {metric.a:.2f} → {metric.b:.2f} ({metric.delta_pct:+.0f} %, {metric.verdict})."
             if metric and metric.delta_pct is not None else "")
    return Explainer(
        what=f"Le {label} des deux vols superposés : A en bleu, B en orange.",
        read=f"Une courbe B plus basse = moins de bruit dans cette bande. {delta}",
        change=_spectrum_advice(metric.verdict if metric else ""))


def _spectrum_advice(verdict: str) -> str:
    if verdict == "mieux":
        return "Le vol B est plus propre : gardez ses réglages si la réactivité (Step Response) n'a pas baissé."
    if verdict == "moins bien":
        return ("Le vol B laisse passer plus de bruit (souvent le prix de filtres plus légers) : touchez les moteurs "
                "après 30 s ; s'ils restent tièdes, le gain en latence et en propwash vaut ce compromis.")
    return "Pas d'écart notable : le changement entre A et B n'a pas modifié le bruit dans cette bande."


def compare_steps(comparison: Comparison) -> Explainer:
    parts = [f"{m.label} {m.a:.0f} → {m.b:.0f} %" for m in comparison.metrics
             if m.label.startswith("Dépassement") and m.a is not None and m.b is not None]
    return Explainer(
        what="La réponse aux coups de stick des deux vols (1.0 = vitesse demandée).",
        read="Moins la courbe dépasse 1.0, moins le drone rebondit. " + (" • ".join(parts) + "." if parts else ""),
        change="Visez une montée rapide qui s'arrête juste sur 1.0 : c'est le compromis précision / douceur.")


def compare_voltage(comparison: Comparison) -> Explainer:
    sag = next((m for m in comparison.metrics if m.label == "Chute de tension sur les pics"), None)
    text = f" Chute sur les pics : {sag.a:.1f} → {sag.b:.1f} %." if sag and sag.a is not None and sag.b is not None else ""
    return Explainer(
        what="La tension par cellule des deux vols au fil du temps.",
        read="Une courbe qui plonge plus bas sur les coups de gaz = batterie plus fatiguée ou vol plus agressif." + text,
        change="Comparez de préférence la même batterie, chargée pareil : sinon l'écart vient du pack, pas du réglage.")

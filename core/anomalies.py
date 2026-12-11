"""Hardware anomalies, failsafe and brownout detection: critical cell voltage,
voltage collapse, holes / resets in the log, gyro saturation, spikes or freeze,
abnormal current spikes, ESC over-temperature and failsafe / signal loss."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from core.link import LQ_CRIT_PCT, LinkReport
from core.models import CRITICAL, WARNING, FlightLog
from core.profiler import detect_cells
from core.signal_proc import flight_span

CELL_WARN_V = 3.3
CELL_CRIT_V = 3.0
BROWNOUT_CELL_V = 2.8
LOW_VOLTAGE_MIN_S = 0.5
COLLAPSE_DROP_FRACTION = 0.35
COLLAPSE_WINDOW_S = 0.05
GAP_FACTOR = 10.0
GAP_MIN_MS = 20.0
GYRO_FULL_SCALE_DPS = 1950.0
GYRO_SAT_MIN_SAMPLES = 3
GYRO_SPIKE_DPS = 400.0
GYRO_SPIKE_MIN_COUNT = 3
GYRO_FROZEN_S = 0.25
CURRENT_SPIKE_FACTOR = 1.8
CURRENT_SPIKE_MIN_EXTRA_A = 3.0
ESC_TEMP_WARN_C = 80.0
ESC_TEMP_CRIT_C = 100.0
SEVERITY_RANK = {CRITICAL: 0, WARNING: 1}


@dataclass(frozen=True)
class Anomaly:
    severity: str
    kind: str
    title: str
    detail: str
    time_s: Optional[float] = None


@dataclass(frozen=True)
class AnomalyReport:
    anomalies: tuple[Anomaly, ...]
    min_cell_v: Optional[float]
    time_below_warn_s: float
    max_gap_ms: float
    current_spikes: int
    esc_temp_max_c: Optional[float]

    @property
    def critical(self) -> tuple[Anomaly, ...]:
        return tuple(a for a in self.anomalies if a.severity == CRITICAL)


def _time(log: FlightLog) -> np.ndarray:
    return (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6


# --------------------------------------------------------------------------- battery

def voltage_anomalies(log: FlightLog, span: np.ndarray) -> tuple[list[Anomaly], Optional[float], float]:
    voltage = log.get("vbat_v")
    cells = detect_cells(voltage)[0] if voltage is not None else 0
    if not cells or not span.any():
        return [], None, 0.0
    cell = np.nan_to_num(voltage) / cells
    flying = cell[span]
    t = _time(log)[span]
    out = []
    min_cell = float(np.min(flying))
    below = flying < CELL_WARN_V
    below_s = float(below.sum() / log.fs)
    if min_cell < BROWNOUT_CELL_V:
        first = t[np.argmax(flying < BROWNOUT_CELL_V)]
        out.append(Anomaly(CRITICAL, "brownout", "Tension effondrée : risque de brownout",
                           f"{min_cell:.2f} V/cellule atteint : sous ~2,8 V le contrôleur et le VTX peuvent redémarrer.",
                           float(first)))
    elif min_cell < CELL_CRIT_V:
        first = t[np.argmax(flying < CELL_CRIT_V)]
        out.append(Anomaly(CRITICAL, "cell_critical", "Tension critique par cellule",
                           f"Minimum {min_cell:.2f} V/cellule sous charge : la batterie s'abîme et le drone peut décrocher.",
                           float(first)))
    if below_s >= LOW_VOLTAGE_MIN_S:
        first = t[np.argmax(below)]
        out.append(Anomaly(WARNING, "cell_low", "Tension sous 3,3 V/cellule",
                           f"{below_s:.1f} s cumulées sous {CELL_WARN_V} V/cellule (minimum {min_cell:.2f} V) : "
                           "atterrissez plus tôt ou réglez l'alarme OSD.", float(first)))
    window = max(1, int(COLLAPSE_WINDOW_S * log.fs))
    if len(flying) > window:
        drops = (flying[:-window] - flying[window:]) / np.maximum(flying[:-window], 1e-6)
        if np.max(drops) >= COLLAPSE_DROP_FRACTION:
            k = int(np.argmax(drops))
            out.append(Anomaly(CRITICAL, "voltage_collapse", "Chute de tension brutale",
                               f"-{np.max(drops) * 100:.0f} % en {COLLAPSE_WINDOW_S * 1000:.0f} ms : connecteur, câble "
                               "batterie ou court-circuit à vérifier.", float(t[k])))
    return out, min_cell, below_s


# --------------------------------------------------------------------------- log integrity & gyro

def log_gaps(log: FlightLog) -> tuple[list[Anomaly], float]:
    time_us = log.fields["time_us"]
    dt = np.diff(time_us) / 1000.0
    if dt.size == 0:
        return [], 0.0
    out = []
    if np.any(dt < 0):
        k = int(np.argmax(dt < 0))
        out.append(Anomaly(CRITICAL, "reset", "Horloge du log revenue en arrière",
                           "Le contrôleur a probablement redémarré en vol (brownout, choc électrique).",
                           float((time_us[k] - time_us[0]) / 1e6)))
    nominal = float(np.median(dt[dt > 0])) if np.any(dt > 0) else 0.0
    limit = max(GAP_FACTOR * nominal, GAP_MIN_MS)
    gaps = np.flatnonzero(dt > limit)
    max_gap = float(np.max(dt)) if dt.size else 0.0
    if gaps.size:
        out.append(Anomaly(WARNING, "gaps", f"{gaps.size} trou(s) dans l'enregistrement",
                           f"Plus long : {max_gap:.0f} ms sans donnée (carte SD/flash trop lente, reset ou brownout).",
                           float((time_us[gaps[0]] - time_us[0]) / 1e6)))
    return out, max_gap


def gyro_anomalies(log: FlightLog, span: np.ndarray) -> list[Anomaly]:
    out = []
    t = _time(log)
    source = "debug" if log.has_raw_gyro else "gyroADC"
    for i, axis in enumerate(("Roll", "Pitch", "Yaw")):
        raw = log.get(f"{source}[{i}]")
        if raw is None:
            continue
        g = np.nan_to_num(raw)
        sat = np.abs(g) >= GYRO_FULL_SCALE_DPS
        if sat.sum() >= GYRO_SAT_MIN_SAMPLES:
            out.append(Anomaly(WARNING, "gyro_saturation", f"Gyro saturé ({axis})",
                               "Le gyro a atteint sa limite (~2000°/s) : choc, crash ou vibration extrême.",
                               float(t[np.argmax(sat)])))
        if len(g) > 2:
            spike = np.abs(g[1:-1] - (g[:-2] + g[2:]) / 2) > GYRO_SPIKE_DPS
            count = int(np.sum(np.diff(np.concatenate(([0], spike.astype(np.int8)))) == 1))  # one per glitch
            if count >= GYRO_SPIKE_MIN_COUNT:
                out.append(Anomaly(WARNING, "gyro_spikes", f"Pics gyro anormaux ({axis})",
                                   f"{count} sauts isolés > {GYRO_SPIKE_DPS:.0f}°/s : parasite électrique, "
                                   "soudure ou gyro défaillant.", float(t[np.argmax(spike) + 1])))
        window = int(GYRO_FROZEN_S * log.fs)
        flying = g[span]
        if window > 1 and len(flying) > window:
            same = np.diff(flying) == 0
            run = np.convolve(same.astype(int), np.ones(window - 1, dtype=int), mode="valid")
            if np.any(run >= window - 1):
                out.append(Anomaly(CRITICAL, "gyro_frozen", f"Gyro figé ({axis})",
                                   f"Valeur identique pendant plus de {GYRO_FROZEN_S * 1000:.0f} ms en vol : "
                                   "gyro déconnecté ou planté.", None))
    return out


# --------------------------------------------------------------------------- current, ESC, failsafe

def current_spikes(log: FlightLog, span: np.ndarray) -> tuple[list[Anomaly], int]:
    current = log.get("current_a")
    if current is None or not span.any() or np.nanpercentile(current, 95) <= 0.2:
        return [], 0
    flying = np.nan_to_num(current[span])
    p99 = float(np.percentile(flying, 99))
    limit = max(CURRENT_SPIKE_FACTOR * p99, p99 + CURRENT_SPIKE_MIN_EXTRA_A)
    spikes = flying > limit
    if not spikes.any():
        return [], 0
    t = _time(log)[span]
    return [Anomaly(WARNING, "current_spikes", "Pics de courant anormaux",
                    f"{int(spikes.sum())} échantillon(s) au-dessus de {limit:.1f} A (max {flying.max():.1f} A) : "
                    "moteur qui force, ESC en difficulté ou mesure parasitée.", float(t[np.argmax(spikes)]))], int(spikes.sum())


def esc_temperature(log: FlightLog) -> tuple[list[Anomaly], Optional[float]]:
    if log.debug_mode != "ESC_SENSOR_TMP":
        return [], None
    temps = [log.get(f"debug[{i}]") for i in range(4)]
    temps = [np.nan_to_num(x) for x in temps if x is not None]
    if not temps:
        return [], None
    peak = float(max(np.max(x) for x in temps))
    if not 0 < peak < 200:
        return [], None
    if peak >= ESC_TEMP_WARN_C:
        severity = CRITICAL if peak >= ESC_TEMP_CRIT_C else WARNING
        return [Anomaly(severity, "esc_temp", "ESC trop chauds", f"Pic à {peak:.0f} °C : ventilation, hélices "
                        "trop grandes ou filtrage D trop léger.", None)], peak
    return [], peak


def link_anomalies(link: Optional[LinkReport]) -> list[Anomaly]:
    if link is None:
        return []
    out = [Anomaly(CRITICAL, "failsafe", "Failsafe déclenché", f"Failsafe pendant {d:.1f} s.", s)
           for s, d in link.failsafe]
    out += [Anomaly(WARNING, "signal_loss", "Perte du signal radio", f"Aucune trame valide pendant {d * 1000:.0f} ms.", s)
            for s, d in link.signal_loss]
    out += [Anomaly(WARNING, "link_critical", f"Lien radio critique ({d.kind})",
                    f"Descendu à {d.worst:.0f} % pendant {d.duration_s * 1000:.0f} ms : antenne, orientation ou "
                    "obstacle à vérifier avant d'aller plus loin.", d.start_s)
            for d in link.drops if d.metric == "%" and d.worst < LQ_CRIT_PCT]
    return out


def analyze_anomalies(log: FlightLog, link: Optional[LinkReport]) -> AnomalyReport:
    span = flight_span(log)
    volt, min_cell, below_s = voltage_anomalies(log, span)
    gaps, max_gap = log_gaps(log)
    current, spikes = current_spikes(log, span)
    esc, esc_max = esc_temperature(log)
    found = volt + gaps + gyro_anomalies(log, span) + current + esc + link_anomalies(link)
    ordered = tuple(sorted(found, key=lambda a: (SEVERITY_RANK[a.severity], a.time_s if a.time_s is not None else 0)))
    return AnomalyReport(anomalies=ordered, min_cell_v=min_cell, time_below_warn_s=below_s, max_gap_ms=max_gap,
                         current_spikes=spikes, esc_temp_max_c=esc_max)

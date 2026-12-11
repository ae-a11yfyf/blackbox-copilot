"""RC link health: LQ / RSSI / SNR when the log contains them, versus distance
(GPS) and manoeuvres, to spot micro-cuts and link drops before a failsafe.

Sources, in order of preference:
- debug_mode CRSF_LINK_STATISTICS_UPLINK: debug[0] = RSSI (-dBm), debug[2] = LQ (%),
  debug[3] = SNR (dB). Values are range-checked before being trusted.
- `rssi` field (0-1023): RSSI or LQ depending on the receiver configuration.
- `rxSignalReceived` / `failsafePhase` flags (slow frames).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from core.models import FlightLog
from core.phases import angular_rate
from core.signal_proc import flight_span

RSSI_FULL_SCALE = 1023.0
LQ_WARN_PCT = 70.0
LQ_CRIT_PCT = 50.0
RSSI_PCT_WARN = 40.0
RSSI_DBM_WARN = -95.0
MICRO_CUT_MAX_S = 0.5
MIN_DROP_S = 0.03
MANEUVER_RATE_DPS = 250.0
EARTH_RADIUS_M = 6_371_000.0
CHART_POINTS = 4000


@dataclass(frozen=True)
class LinkSeries:
    key: str  # "lq" | "rssi_pct" | "rssi_dbm" | "snr_db"
    label: str
    unit: str
    values: np.ndarray  # downsampled
    warn: Optional[float]


@dataclass(frozen=True)
class LinkDrop:
    start_s: float
    duration_s: float
    worst: float
    metric: str

    @property
    def kind(self) -> str:
        return "micro-coupure" if self.duration_s < MICRO_CUT_MAX_S else "baisse prolongée"


@dataclass(frozen=True)
class LinkReport:
    source: str
    time_s: np.ndarray
    series: tuple[LinkSeries, ...]
    distance_m: Optional[np.ndarray]
    drops: tuple[LinkDrop, ...]
    signal_loss: tuple[tuple[float, float], ...]  # (start s, duration s) with rxSignalReceived == 0
    failsafe: tuple[tuple[float, float], ...]
    primary_min: Optional[float]
    primary_p5: Optional[float]
    time_below_warn_pct: float
    drops_in_maneuver_pct: Optional[float]
    distance_correlation: Optional[float]

    def primary(self) -> Optional[LinkSeries]:
        return self.series[0] if self.series else None


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    padded = np.concatenate(([False], mask, [False]))
    diff = np.diff(padded.astype(np.int8))
    return list(zip(np.flatnonzero(diff == 1), np.flatnonzero(diff == -1)))


def _valid(values: np.ndarray, lo: float, hi: float) -> bool:
    finite = values[np.isfinite(values)]
    return finite.size > 0 and np.percentile(finite, 1) >= lo and np.percentile(finite, 99) <= hi


def _crsf_series(log: FlightLog) -> list[tuple[str, str, str, np.ndarray, Optional[float]]]:
    if log.debug_mode != "CRSF_LINK_STATISTICS_UPLINK" or not log.has("debug[2]"):
        return []
    out = []
    lq = log.fields["debug[2]"]
    if _valid(lq, 0, 100):
        out.append(("lq", "LQ (qualité de lien)", "%", lq, LQ_WARN_PCT))
    rssi = -np.abs(log.fields["debug[0]"])
    if _valid(rssi, -140, 0):
        out.append(("rssi_dbm", "RSSI", "dBm", rssi, RSSI_DBM_WARN))
    if log.has("debug[3]") and _valid(log.fields["debug[3]"], -30, 30):
        out.append(("snr_db", "SNR", "dB", log.fields["debug[3]"], None))
    return out


def _distance(log: FlightLog) -> Optional[np.ndarray]:
    lat, lon = log.get("GPS_coord[0]"), log.get("GPS_coord[1]")
    if lat is None or lon is None:
        return None
    valid = np.isfinite(lat) & np.isfinite(lon) & (lat != 0) & (lon != 0)
    if valid.sum() < 2:
        return None
    lat_d, lon_d = lat / 1e7, lon / 1e7
    home = np.flatnonzero(valid)[0]
    dlat = np.radians(lat_d - lat_d[home])
    dlon = np.radians(lon_d - lon_d[home]) * np.cos(np.radians(lat_d[home]))
    return np.where(valid, EARTH_RADIUS_M * np.sqrt(dlat ** 2 + dlon ** 2), np.nan)


def _flag_runs(log: FlightLog, name: str, bad_when_zero: bool) -> tuple[tuple[float, float], ...]:
    values = log.get(name)
    if values is None:
        return ()
    bad = (values == 0) if bad_when_zero else (values > 0)
    bad &= np.isfinite(values)
    time_s = (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6
    period = 1.0 / log.fs
    return tuple((float(time_s[s]), float(time_s[e - 1] - time_s[s] + period)) for s, e in _runs(bad))


def analyze_link(log: FlightLog) -> Optional[LinkReport]:
    candidates = _crsf_series(log)
    source = "CRSF (debug)" if candidates else ""
    if log.has("rssi") and np.nanmax(log.fields["rssi"]) > 0:
        pct = log.fields["rssi"] / RSSI_FULL_SCALE * 100.0
        candidates.append(("rssi_pct", "RSSI / LQ (canal rssi)", "%", pct, RSSI_PCT_WARN if candidates else LQ_WARN_PCT))
        source = source or "champ rssi"
    signal_loss = _flag_runs(log, "rxSignalReceived", bad_when_zero=True)
    failsafe = _flag_runs(log, "failsafePhase", bad_when_zero=False)
    if not candidates and not log.has("rxSignalReceived") and not log.has("failsafePhase"):
        return None

    flying = flight_span(log)
    n = len(flying)
    step = max(1, n // CHART_POINTS)
    time_s = (log.fields["time_us"] - log.fields["time_us"][0]) / 1e6
    series = tuple(LinkSeries(key, label, unit, np.asarray(values)[::step], warn)
                   for key, label, unit, values, warn in candidates)

    drops: list[LinkDrop] = []
    primary_min = primary_p5 = maneuver_pct = corr = None
    below_pct = 0.0
    distance = _distance(log)
    if candidates:
        key, _, unit, values, warn = candidates[0]
        values = np.asarray(values, dtype=float)
        flying_values = values[flying & np.isfinite(values)]
        if flying_values.size:
            primary_min, primary_p5 = float(np.min(flying_values)), float(np.percentile(flying_values, 5))
        below = (values < warn) & flying & np.isfinite(values) if warn is not None else np.zeros(n, dtype=bool)
        below_pct = float(below.sum() / max(flying.sum(), 1) * 100)
        for s, e in _runs(below):
            if (e - s) / log.fs >= MIN_DROP_S:
                drops.append(LinkDrop(start_s=float(time_s[s]), duration_s=float((e - s) / log.fs),
                                      worst=float(np.min(values[s:e])), metric=f"{unit}"))
        if below.any():
            maneuver_pct = float(np.mean(angular_rate(log)[below] > MANEUVER_RATE_DPS) * 100)
        if distance is not None:
            ok = np.isfinite(distance) & np.isfinite(values) & flying
            if ok.sum() > 10 and np.std(distance[ok]) > 0 and np.std(values[ok]) > 0:
                corr = float(np.corrcoef(distance[ok], values[ok])[0, 1])

    return LinkReport(
        source=source or "drapeaux récepteur", time_s=time_s[::step], series=series,
        distance_m=distance[::step] if distance is not None else None, drops=tuple(drops),
        signal_loss=signal_loss, failsafe=failsafe, primary_min=primary_min, primary_p5=primary_p5,
        time_below_warn_pct=below_pct, drops_in_maneuver_pct=maneuver_pct, distance_correlation=corr,
    )

"""Battery fleet analytics: flight records from an analysis and per-battery health.

All comparisons are per cell so packs of different sizes can be compared.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Mapping, Optional

from core.battery_store import Fleet, FlightRecord
from core.models import BatteryReport, DroneProfile, FlightLog

MIN_VALID_YEAR = 2015  # FCs without RTC log 0000-01-01
RECENT_FLIGHTS = 3
RINT_FLEET_RATIO = 1.3
RINT_TREND_PCT = 20.0
MIN_FLIGHTS_FOR_TREND = 3
SAG_FLEET_GAP_PCT = 3.0
VMAX_FLEET_GAP_V = 0.05
REST_TOO_LOW_V_CELL = 3.5

STATUS_FATIGUE = "fatigue"
STATUS_OK = "ok"
STATUS_UNKNOWN = "inconnu"


@dataclass(frozen=True)
class BatteryHealth:
    name: str
    status: str
    flights: int
    cells: Optional[int]
    last_date: Optional[str]
    rint_cell: Optional[float]
    rint_trend_pct: Optional[float]
    sag_pct: Optional[float]
    v_max_cell: Optional[float]
    v_min_cell: Optional[float]
    rest_cell: Optional[float]
    reasons: tuple[str, ...] = ()


# --------------------------------------------------------------------------- records

def log_date(headers: Mapping[str, object]) -> str:
    """Flight date from the 'Log start datetime' header, else now."""
    raw = str(headers.get("Log start datetime", "") or "")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.year >= MIN_VALID_YEAR:
            return parsed.replace(tzinfo=None, microsecond=0).isoformat()
    except ValueError:
        pass
    return datetime.now().replace(microsecond=0).isoformat()


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def flight_record(log: FlightLog, profile: DroneProfile, bat: Optional[BatteryReport],
                  battery_name: str, digest: str) -> Optional[FlightRecord]:
    if bat is None or bat.cells <= 0:
        return None
    return FlightRecord(
        battery=battery_name, log_digest=digest, log_name=log.source_name, date=log_date(log.headers),
        cells=bat.cells, duration_s=round(log.duration_s, 1),
        v_max=round(bat.v_max, 3), v_min_load=round(bat.v_min_load, 3), sag_pct=round(bat.sag_pct, 2),
        drone=profile.headline, v_rest_end=_round(bat.v_rest_end),
        rint_mohm=_round(bat.rint_mohm, 1), rint_mohm_cell=_round(bat.rint_mohm_cell, 1),
        recommended_sag_comp=bat.recommended_sag_comp,
        rint_warn_mohm_cell=profile.rint_warn_mohm_cell, rint_crit_mohm_cell=profile.rint_crit_mohm_cell,
    )


# --------------------------------------------------------------------------- health

def _recent_median(values: list[float]) -> Optional[float]:
    recent = values[-RECENT_FLIGHTS:]
    return float(median(recent)) if recent else None


def _trend_pct(values: list[float]) -> Optional[float]:
    if len(values) < MIN_FLIGHTS_FOR_TREND:
        return None
    first, last = median(values[:2]), median(values[-2:])
    return (last / first - 1.0) * 100.0 if first > 0 else None


def _latest_rest_cell(fleet: Fleet, name: str, cells: Optional[int]) -> Optional[float]:
    if not cells:
        return None
    dated = [(r.date, r.voltage_v) for r in fleet.readings_of(name)]
    dated += [(f.date, f.v_rest_end) for f in fleet.flights_of(name) if f.v_rest_end is not None]
    return max(dated)[1] / cells if dated else None


def _base_health(fleet: Fleet, name: str) -> BatteryHealth:
    flights = fleet.flights_of(name)
    battery = fleet.battery(name)
    cells = (battery.cells if battery else None) or (flights[-1].cells if flights else None)
    per_cell = (lambda v: v / cells) if cells else (lambda v: None)
    rints = [f.rint_mohm_cell for f in flights if f.rint_mohm_cell is not None]
    return BatteryHealth(
        name=name, status=STATUS_UNKNOWN, flights=len(flights), cells=cells,
        last_date=flights[-1].date if flights else None,
        rint_cell=_recent_median(rints), rint_trend_pct=_trend_pct(rints),
        sag_pct=_recent_median([f.sag_pct for f in flights]),
        v_max_cell=per_cell(_recent_median([f.v_max for f in flights])) if flights else None,
        v_min_cell=per_cell(min(f.v_min_load for f in flights[-RECENT_FLIGHTS:])) if flights else None,
        rest_cell=_latest_rest_cell(fleet, name, cells),
    )


def _others_median(base: list[BatteryHealth], name: str, attr: str) -> Optional[float]:
    """Median of the OTHER batteries (leave-one-out), so an outlier is not hidden by itself."""
    values = [getattr(h, attr) for h in base if h.name != name and getattr(h, attr) is not None]
    return float(median(values)) if values else None


def _reasons(h: BatteryHealth, fleet: Fleet, refs: Mapping[str, Optional[float]]) -> tuple[str, ...]:
    reasons = []
    last = fleet.flights_of(h.name)[-1] if h.flights else None
    if h.rint_cell is not None and last and last.rint_crit_mohm_cell and h.rint_cell >= last.rint_crit_mohm_cell:
        reasons.append(f"Résistance interne critique ({h.rint_cell:.0f} mΩ/cellule) : batterie en fin de vie.")
    elif h.rint_cell is not None and last and last.rint_warn_mohm_cell and h.rint_cell >= last.rint_warn_mohm_cell:
        reasons.append(f"Résistance interne élevée ({h.rint_cell:.0f} mΩ/cellule).")
    if h.rint_cell is not None and refs["rint"] and h.rint_cell >= refs["rint"] * RINT_FLEET_RATIO:
        reasons.append(f"Résistance {h.rint_cell / refs['rint']:.1f}× plus élevée que les autres batteries.")
    if h.rint_trend_pct is not None and h.rint_trend_pct >= RINT_TREND_PCT:
        reasons.append(f"Résistance en hausse de {h.rint_trend_pct:.0f} % depuis les premiers vols.")
    if h.sag_pct is not None and refs["sag"] is not None and h.sag_pct >= refs["sag"] + SAG_FLEET_GAP_PCT:
        reasons.append(f"Chute de tension plus forte que les autres ({h.sag_pct:.1f} % vs {refs['sag']:.1f} %).")
    if h.v_max_cell is not None and refs["vmax"] is not None and h.v_max_cell <= refs["vmax"] - VMAX_FLEET_GAP_V:
        reasons.append(f"Tension pleine charge plus basse ({h.v_max_cell:.2f} V/cellule vs {refs['vmax']:.2f}).")
    if h.rest_cell is not None and h.rest_cell < REST_TOO_LOW_V_CELL:
        reasons.append(f"Tension de repos après vol trop basse ({h.rest_cell:.2f} V/cellule) : atterrissez plus tôt.")
    return tuple(reasons)


def fleet_health(fleet: Fleet) -> tuple[BatteryHealth, ...]:
    base = [_base_health(fleet, name) for name in fleet.names]
    result = []
    for h in base:
        refs = {"rint": _others_median(base, h.name, "rint_cell"),
                "sag": _others_median(base, h.name, "sag_pct"),
                "vmax": _others_median(base, h.name, "v_max_cell")}
        reasons = _reasons(h, fleet, refs)
        has_data = h.flights > 0 or h.rest_cell is not None
        status = STATUS_FATIGUE if reasons else STATUS_OK if has_data else STATUS_UNKNOWN
        result.append(BatteryHealth(**{**h.__dict__, "status": status, "reasons": reasons}))
    return tuple(result)

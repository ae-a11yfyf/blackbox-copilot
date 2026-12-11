"""Persistent battery fleet (data/batteries.json).

Pure functions return new `Fleet` values (never mutate); `load_fleet` /
`save_fleet` are the only I/O. Writes are atomic (temp file + replace) and a
corrupted file is set aside instead of crashing the app.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Optional

from core import paths

SCHEMA_VERSION = 1
DATA_DIR_ENV = paths.DATA_DIR_ENV  # kept for backward compatibility
FILE_NAME = "batteries.json"

NAME_MAX_LEN = 40
NOTE_MAX_LEN = 200
CELLS_RANGE = (1, 8)
CAPACITY_RANGE = (50, 30000)
REST_V_PER_CELL_RANGE = (2.5, 4.45)
PACK_V_RANGE = (2.5, 36.0)
_NAME_PATTERN = re.compile(r"^[\w#\-+. ()'/àâäéèêëîïôöùûüç]+$", re.IGNORECASE)


class FleetError(ValueError):
    """Invalid user input for the fleet (shown to the pilot as-is)."""


@dataclass(frozen=True)
class Battery:
    name: str
    created_at: str
    cells: Optional[int] = None
    capacity_mah: Optional[int] = None
    notes: str = ""


@dataclass(frozen=True)
class FlightRecord:
    battery: str
    log_digest: str
    log_name: str
    date: str
    cells: int
    duration_s: float
    v_max: float
    v_min_load: float
    sag_pct: float
    drone: str = ""
    v_rest_end: Optional[float] = None
    rint_mohm: Optional[float] = None
    rint_mohm_cell: Optional[float] = None
    recommended_sag_comp: Optional[int] = None
    rint_warn_mohm_cell: Optional[float] = None
    rint_crit_mohm_cell: Optional[float] = None


@dataclass(frozen=True)
class RestReading:
    battery: str
    date: str
    voltage_v: float
    note: str = ""


@dataclass(frozen=True)
class Fleet:
    batteries: tuple[Battery, ...] = ()
    flights: tuple[FlightRecord, ...] = ()
    rest_readings: tuple[RestReading, ...] = field(default_factory=tuple)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(b.name for b in self.batteries)

    def battery(self, name: str) -> Optional[Battery]:
        return next((b for b in self.batteries if b.name == name), None)

    def flights_of(self, name: str) -> tuple[FlightRecord, ...]:
        return tuple(sorted((f for f in self.flights if f.battery == name), key=lambda f: f.date))

    def readings_of(self, name: str) -> tuple[RestReading, ...]:
        return tuple(sorted((r for r in self.rest_readings if r.battery == name), key=lambda r: r.date))

    def battery_for_log(self, digest: str) -> Optional[str]:
        return next((f.battery for f in self.flights if f.log_digest == digest), None)


# --------------------------------------------------------------------------- validation

def clean_name(raw: str) -> str:
    name = " ".join((raw or "").split())
    if not name:
        raise FleetError("Donnez un nom à la batterie (ex : « LiPo #1 »).")
    if len(name) > NAME_MAX_LEN:
        raise FleetError(f"Nom trop long ({NAME_MAX_LEN} caractères max).")
    if not _NAME_PATTERN.match(name):
        raise FleetError("Nom invalide : lettres, chiffres, espaces et # - + . ( ) ' / uniquement.")
    return name


def _clean_note(raw: str) -> str:
    return " ".join((raw or "").split())[:NOTE_MAX_LEN]


def _optional_int(value: Optional[int], bounds: tuple[int, int], label: str) -> Optional[int]:
    if value in (None, 0):
        return None
    number = int(value)
    if not bounds[0] <= number <= bounds[1]:
        raise FleetError(f"{label} doit être entre {bounds[0]} et {bounds[1]}.")
    return number


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------- pure updates

def add_battery(fleet: Fleet, name: str, cells: Optional[int] = None,
                capacity_mah: Optional[int] = None, notes: str = "") -> Fleet:
    clean = clean_name(name)
    if clean.lower() in (n.lower() for n in fleet.names):
        raise FleetError(f"La batterie « {clean} » existe déjà.")
    battery = Battery(
        name=clean, created_at=_now(),
        cells=_optional_int(cells, CELLS_RANGE, "Le nombre de cellules"),
        capacity_mah=_optional_int(capacity_mah, CAPACITY_RANGE, "La capacité (mAh)"),
        notes=_clean_note(notes),
    )
    return replace(fleet, batteries=fleet.batteries + (battery,))


def ensure_battery(fleet: Fleet, name: str, cells: Optional[int] = None) -> Fleet:
    """Return a fleet that contains `name` (created on the fly if needed)."""
    clean = clean_name(name)
    if any(n.lower() == clean.lower() for n in fleet.names):
        return fleet
    return add_battery(fleet, clean, cells=cells)


def record_flight(fleet: Fleet, record: FlightRecord) -> Fleet:
    """Add a flight; a log already recorded (same digest) is re-assigned, never duplicated."""
    if fleet.battery(record.battery) is None:
        raise FleetError(f"Batterie inconnue : « {record.battery} ».")
    others = tuple(f for f in fleet.flights if f.log_digest != record.log_digest)
    return replace(fleet, flights=others + (record,))


def add_rest_reading(fleet: Fleet, battery: str, voltage_v: float, date: Optional[str] = None,
                     note: str = "") -> Fleet:
    target = fleet.battery(battery)
    if target is None:
        raise FleetError(f"Batterie inconnue : « {battery} ».")
    volts = float(voltage_v)
    if target.cells:
        lo, hi = (target.cells * v for v in REST_V_PER_CELL_RANGE)
    else:
        lo, hi = PACK_V_RANGE
    if not lo <= volts <= hi:
        raise FleetError(f"Tension improbable pour cette batterie : {volts:.2f} V (attendu {lo:.2f}-{hi:.2f} V).")
    reading = RestReading(battery=target.name, date=date or _now(), voltage_v=round(volts, 3), note=_clean_note(note))
    return replace(fleet, rest_readings=fleet.rest_readings + (reading,))


# --------------------------------------------------------------------------- I/O

def data_path() -> Path:
    """data/batteries.json: project folder in development, next to the .exe once packaged."""
    return paths.user_data_dir() / FILE_NAME


def _from_dict(raw: dict) -> Fleet:
    return Fleet(
        batteries=tuple(Battery(**b) for b in raw.get("batteries", [])),
        flights=tuple(FlightRecord(**f) for f in raw.get("flights", [])),
        rest_readings=tuple(RestReading(**r) for r in raw.get("rest_readings", [])),
    )


def load_fleet(path: Optional[Path] = None) -> tuple[Fleet, Optional[str]]:
    """Return (fleet, warning). A missing file is an empty fleet; an unreadable one
    is renamed to *.corrupt-<timestamp>.json so no data is silently overwritten."""
    path = path or data_path()
    if not path.exists():
        return Fleet(), None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION:
            raise ValueError("version de schéma inconnue")
        return _from_dict(raw), None
    except (ValueError, TypeError, KeyError) as exc:
        backup = path.with_name(f"{path.stem}.corrupt-{datetime.now():%Y%m%d-%H%M%S}.json")
        path.replace(backup)
        return Fleet(), f"Fichier batteries illisible ({exc}) : mis de côté sous « {backup.name} »."


def save_fleet(fleet: Fleet, path: Optional[Path] = None) -> None:
    path = path or data_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": SCHEMA_VERSION,
        "batteries": [asdict(b) for b in fleet.batteries],
        "flights": [asdict(f) for f in fleet.flights],
        "rest_readings": [asdict(r) for r in fleet.rest_readings],
    }
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".batteries-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise

"""Blackbox log reading: binary (.BFL/.BBL/.TXT via orangebox) or CSV export.

Every decoder ends in `build_flight_log`, which normalises field names, converts
battery units, extracts the CLI config from the headers and computes the real
sample rate.
"""

from __future__ import annotations

import csv
import io
import os
import re
import tempfile
from typing import Mapping, Optional

import numpy as np

from core.models import GYRO_SCALED, FlightLog

MIN_FS_HZ = 1000.0
MIN_DURATION_S = 5.0
HEAD_FRAMES = 64
FRAME_CHUNK = 65536
TRUNCATED_WARNING = ("Log tronqué (fin de fichier abîmée, par exemple batterie débranchée en vol) : l'analyse "
                     "porte sur toute la partie lisible du vol.")
HEAD_JUMP_FACTOR = 100.0
HEAD_JUMP_MIN_US = 1_000_000.0
DEBUG_MODE_HINT = "set debug_mode = GYRO_SCALED"

# Betaflight 4.x `debugModeNames` (index -> name), enough to label common modes.
DEBUG_MODE_NAMES = {
    0: "NONE", 1: "CYCLETIME", 2: "BATTERY", 3: "GYRO_FILTERED", 4: "ACCELEROMETER",
    5: "PIDLOOP", 6: GYRO_SCALED, 7: "RC_INTERPOLATION", 8: "ANGLERATE", 9: "ESC_SENSOR",
    10: "SCHEDULER", 11: "STACK", 12: "ESC_SENSOR_RPM", 13: "ESC_SENSOR_TMP", 14: "ALTITUDE",
    15: "FFT", 16: "FFT_TIME", 17: "FFT_FREQ", 18: "RX_FRSKY_SPI", 19: "RX_SFHSS_SPI",
    20: "GYRO_RAW", 21: "DUAL_GYRO_RAW", 22: "DUAL_GYRO_DIFF", 23: "MAX7456_SIGNAL",
    40: "RX_SIGNAL_LOSS", 43: "DYN_LPF", 45: "DSHOT_RPM_TELEMETRY", 46: "RPM_FILTER",
    # Link statistics: values are range-checked before use (core/link.py).
    52: "CRSF_LINK_STATISTICS_UPLINK", 53: "CRSF_LINK_STATISTICS_PWR", 54: "CRSF_LINK_STATISTICS_DOWN",
}

KEPT_FIELD_PATTERN = re.compile(
    r"^(time|gyroADC\[\d\]|debug\[\d\]|axis[PIDF]\[\d\]|setpoint\[\d\]|rcCommand\[\d\]"
    r"|motor\[\d\]|vbatLatest|amperageLatest|accSmooth\[\d\]|rssi|failsafePhase|rxSignalReceived"
    r"|rxFlightChannelsValid|GPS_coord\[\d\]|GPS_numSat|GPS_speed|GPS_altitude)$"
)

# Fields written in slow (S) or GPS (G) frames: sparse, forward-filled after decoding.
SLOW_OR_GPS_PATTERN = re.compile(r"^(rssi|failsafePhase|rxSignalReceived|rxFlightChannelsValid|GPS_.*)$")

# (config key, header names to try, index inside a list header or None)
_HEADER_MAP: tuple[tuple[str, tuple[str, ...], Optional[int]], ...] = (
    ("p_roll", ("rollPID",), 0), ("i_roll", ("rollPID",), 1), ("d_roll", ("rollPID",), 2),
    ("p_pitch", ("pitchPID",), 0), ("i_pitch", ("pitchPID",), 1), ("d_pitch", ("pitchPID",), 2),
    ("p_yaw", ("yawPID",), 0), ("i_yaw", ("yawPID",), 1), ("d_yaw", ("yawPID",), 2),
    ("f_roll", ("ff_weight", "feedforward_weight"), 0),
    ("f_pitch", ("ff_weight", "feedforward_weight"), 1),
    ("f_yaw", ("ff_weight", "feedforward_weight"), 2),
    ("d_min_roll", ("d_min",), 0), ("d_min_pitch", ("d_min",), 1), ("d_min_yaw", ("d_min",), 2),
    # Betaflight 2025.12+ renamed the dynamic D limit: keep its own CLI name.
    ("d_max_roll", ("d_max",), 0), ("d_max_pitch", ("d_max",), 1), ("d_max_yaw", ("d_max",), 2),
    ("dterm_lpf1_dyn_min_hz", ("dterm_lpf1_dyn_min_hz",), None),
    ("dterm_lpf1_dyn_max_hz", ("dterm_lpf1_dyn_max_hz",), None),
    ("dterm_lpf1_dyn_min_hz", ("dterm_lpf1_dyn_hz", "dterm_lpf_dyn_hz"), 0),
    ("dterm_lpf1_dyn_max_hz", ("dterm_lpf1_dyn_hz", "dterm_lpf_dyn_hz"), 1),
    ("gyro_lpf1_dyn_min_hz", ("gyro_lpf1_dyn_min_hz",), None),
    ("gyro_lpf1_dyn_max_hz", ("gyro_lpf1_dyn_max_hz",), None),
    ("gyro_lpf1_dyn_min_hz", ("gyro_lpf1_dyn_hz", "gyro_lowpass_dyn_hz"), 0),
    ("gyro_lpf1_dyn_max_hz", ("gyro_lpf1_dyn_hz", "gyro_lowpass_dyn_hz"), 1),
    ("dyn_notch_min_hz", ("dyn_notch_min_hz",), None),
    ("dyn_notch_max_hz", ("dyn_notch_max_hz",), None),
    ("dyn_notch_count", ("dyn_notch_count",), None),
    ("vbat_sag_compensation", ("vbat_sag_compensation",), None),
    ("feedforward_smooth_factor", ("feedforward_smooth_factor", "ff_smooth_factor"), None),
    ("iterm_relax_cutoff", ("iterm_relax_cutoff",), None),
    ("looptime", ("looptime",), None),
    ("gyro_lpf2_static_hz", ("gyro_lpf2_static_hz", "gyro_lowpass2_hz"), None),
    ("dterm_lpf2_static_hz", ("dterm_lpf2_static_hz", "dterm_lowpass2_hz"), None),
    ("dyn_notch_q", ("dyn_notch_q",), None),
    ("dshot_bidir", ("dshot_bidir",), None),
    ("rpm_filter_harmonics", ("rpm_filter_harmonics", "gyro_rpm_notch_harmonics"), None),
    ("motor_poles", ("motor_poles",), None),
    ("dyn_idle_min_rpm", ("dyn_idle_min_rpm",), None),
    ("thrust_linear", ("thrust_linear",), None),
)


_CONTROL_CHARS = re.compile("[\x00-\x1f\x7f]")
_DEBUG_MODE_PATTERN = re.compile(r"^[A-Z0-9_]{1,32}$")


_BOOLEAN_WORDS = {"ON": 1.0, "TRUE": 1.0, "OFF": 0.0, "FALSE": 0.0}


class LogParseError(Exception):
    """Raised when a file cannot be decoded at all."""


# --------------------------------------------------------------------------- headers

def _to_number(value: object) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().upper()
    if text in _BOOLEAN_WORDS:  # e.g. "dshot_bidir:ON"
        return _BOOLEAN_WORDS[text]
    try:
        return float(text)
    except ValueError:
        return None


def _header_value(headers: Mapping[str, object], name: str, index: Optional[int]) -> Optional[float]:
    if name not in headers:
        return None
    value = headers[name]
    if isinstance(value, str) and "," in value:
        value = [part.strip() for part in value.split(",")]
    if index is None:
        return None if isinstance(value, (list, tuple)) else _to_number(value)
    if isinstance(value, (list, tuple)) and index < len(value):
        return _to_number(value[index])
    return None


def normalize_headers(headers: Mapping[str, object]) -> dict[str, float]:
    """Map raw Betaflight headers (any 4.x naming) to CLI parameter names."""
    config: dict[str, float] = {}
    for key, names, index in _HEADER_MAP:
        if key in config:
            continue
        for name in names:
            number = _header_value(headers, name, index)
            if number is not None:
                config[key] = number
                break
    return config


def debug_mode_name(headers: Mapping[str, object]) -> str:
    raw = headers.get("debug_mode")
    if raw is None:
        return "INCONNU"
    number = _to_number(raw)
    if number is None:
        name = str(raw).strip().upper()
        return name if _DEBUG_MODE_PATTERN.match(name) else "INCONNU"
    return DEBUG_MODE_NAMES.get(int(number), f"MODE_{int(number)}")


def firmware_version(firmware: str) -> Optional[tuple[int, int]]:
    match = re.search(r"(\d+)\.(\d+)", firmware or "")
    return (int(match.group(1)), int(match.group(2))) if match else None


def firmware_major(firmware: str) -> Optional[int]:
    match = re.search(r"(\d+)\.(\d+)", firmware or "")
    return int(match.group(1)) if match else None


# --------------------------------------------------------------------------- fields

def _canonical_field(name: str) -> tuple[str, str]:
    """Return (canonical name, unit) from names such as 'time (us)'."""
    match = re.match(r"^\s*([^\s(]+)\s*(?:\(([^)]*)\))?\s*$", name)
    if not match:
        return name.strip(), ""
    base, unit = match.group(1), (match.group(2) or "").strip()
    return base, unit


def _vbat_to_volts(raw: np.ndarray, unit: str, firmware: str) -> np.ndarray:
    if unit.upper() == "V":
        return raw.astype(float)
    major = firmware_major(firmware)
    if major is not None:
        divisor = 100.0 if major >= 4 else 10.0
    else:
        positive = raw[raw > 0]
        divisor = 100.0 if positive.size and np.percentile(positive, 95) > 100 else 10.0
    return raw.astype(float) / divisor


def _current_to_amps(raw: np.ndarray, unit: str) -> np.ndarray:
    return raw.astype(float) if unit.upper() == "A" else raw.astype(float) / 100.0


def _derived_fields(fields: dict[str, np.ndarray], units: Mapping[str, str], firmware: str) -> dict[str, np.ndarray]:
    derived = dict(fields)
    if "time" in derived:
        time_values = derived.pop("time").astype(float)
        if units.get("time", "").lower() == "s":
            time_values = time_values * 1e6
        derived["time_us"] = time_values
    if "vbatLatest" in derived:
        derived["vbat_v"] = _vbat_to_volts(derived["vbatLatest"], units.get("vbatLatest", ""), firmware)
    if "amperageLatest" in derived:
        derived["current_a"] = _current_to_amps(derived["amperageLatest"], units.get("amperageLatest", ""))
    return derived


def valid_start(time_us: np.ndarray) -> int:
    """Index of the first trustworthy frame. Decoders can emit a few frames with garbage
    timestamps before the first valid I-frame (time going backwards, then a jump of minutes):
    every glitch found in the first HEAD_FRAMES frames is skipped."""
    head = np.diff(time_us[:HEAD_FRAMES + 1])
    if head.size == 0:
        return 0
    positive = np.diff(time_us)
    positive = positive[positive > 0]
    nominal = float(np.median(positive)) if positive.size else 0.0
    glitch = (head <= 0) | (head > max(HEAD_JUMP_FACTOR * nominal, HEAD_JUMP_MIN_US))
    idx = np.flatnonzero(glitch)
    return int(idx[-1] + 1) if idx.size else 0


def _sample_rate(time_us: Optional[np.ndarray]) -> float:
    if time_us is None or len(time_us) < 2:
        return 0.0
    steps = np.diff(time_us)
    steps = steps[steps > 0]
    if steps.size == 0:
        return 0.0
    return float(1e6 / np.median(steps))


def sanitize_headers(headers: Mapping[str, object]) -> dict[str, object]:
    """Strip control characters (CR/LF...) from header text: header values end up in
    the CLI block and the UI, so a crafted log must not be able to inject lines."""
    def clean(value: object) -> object:
        if isinstance(value, str):
            return _CONTROL_CHARS.sub(" ", value)
        if isinstance(value, (list, tuple)):
            return [clean(v) for v in value]
        return value
    return {_CONTROL_CHARS.sub(" ", str(k)): clean(v) for k, v in headers.items()}


def build_flight_log(
    source_name: str,
    headers: Mapping[str, object],
    columns: Mapping[str, np.ndarray],
    units: Optional[Mapping[str, str]] = None,
    extra_warnings: tuple[str, ...] = (),
) -> FlightLog:
    """Normalise decoded columns + headers into a `FlightLog`."""
    units = dict(units or {})
    headers = sanitize_headers(headers)
    firmware = str(headers.get("Firmware revision", headers.get("Firmware version", "")) or "")
    fields = _derived_fields({k: np.asarray(v, dtype=float) for k, v in columns.items()}, units, firmware)
    if "time_us" not in fields or "gyroADC[0]" not in fields:
        raise LogParseError("Le log ne contient pas les champs 'time' et 'gyroADC' indispensables.")

    start = valid_start(fields["time_us"])
    if start:
        fields = {name: values[start:] for name, values in fields.items()}
    if len(fields["time_us"]) < 2:
        raise LogParseError("Le log ne contient pas assez de trames valides.")
    fs = _sample_rate(fields["time_us"])
    mode = debug_mode_name(headers)
    warnings: list[str] = list(extra_warnings)
    if fs <= 0:
        raise LogParseError("Horodatage invalide : impossible de calculer la frequence d'echantillonnage.")
    if fs < MIN_FS_HZ:
        warnings.append(
            f"Fréquence Blackbox trop basse ({fs:.0f} Hz), risque d'aliasing : réglez "
            "`blackbox_sample_rate` pour enregistrer à 1 kHz minimum."
        )
    if mode != GYRO_SCALED or "debug[0]" not in fields:
        warnings.append(
            f"Debug mode actuel : {mode}. Le gyro brut (avant filtrage) n'est pas enregistré : "
            "analyse en mode dégradé (gyro filtré + terme D uniquement). Pour le prochain vol, "
            f"tapez dans le CLI : `{DEBUG_MODE_HINT}` puis `save`."
        )
    duration = (fields["time_us"][-1] - fields["time_us"][0]) / 1e6
    if duration < MIN_DURATION_S:
        warnings.append(
            f"Log très court ({duration:.1f} s) : certains diagnostics seront moins fiables. "
            "Visez 1 à 3 minutes de vol varié."
        )

    return FlightLog(
        source_name=source_name,
        headers=dict(headers),
        config=normalize_headers(headers),
        fields=fields,
        fs=fs,
        debug_mode=mode,
        firmware=firmware,
        craft_name=str(headers.get("Craft name", "") or ""),
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- decoders

def _is_csv(data: bytes) -> bool:
    head = data[:4096]
    return b"loopIteration" in head and b"H Product:" not in head[:64]


def _parse_csv(data: bytes, source_name: str) -> FlightLog:
    text = data.decode("utf-8", errors="replace")
    rows = csv.reader(io.StringIO(text))
    headers: dict[str, object] = {}
    field_row: Optional[list[str]] = None
    for row in rows:
        cells = [cell.strip() for cell in row]
        if cells and cells[0] == "loopIteration":
            field_row = cells
            break
        if len(cells) >= 2 and cells[0]:
            value = ",".join(cells[1:]) if len(cells) > 2 else cells[1]
            headers[cells[0]] = value
    if field_row is None:
        raise LogParseError("CSV sans ligne d'en-tête 'loopIteration'.")

    selected: list[tuple[int, str, str]] = []
    for idx, raw_name in enumerate(field_row):
        name, unit = _canonical_field(raw_name)
        if KEPT_FIELD_PATTERN.match(name):
            selected.append((idx, name, unit))
    values: list[list[float]] = []
    for row in rows:
        if not row:
            continue
        try:
            values.append([float(row[idx]) for idx, _, _ in selected])
        except (ValueError, IndexError):
            continue
    if not values:
        raise LogParseError("CSV vide : aucune ligne de données exploitable.")
    matrix = np.asarray(values, dtype=float)
    columns = {name: matrix[:, col] for col, (_, name, _) in enumerate(selected)}
    units = {name: unit for _, name, unit in selected if unit}
    return build_flight_log(source_name, headers, columns, units)


def wrap_int32(values: np.ndarray) -> np.ndarray:
    """orangebox can emit some predicted fields as unsigned/overflowed integers
    (e.g. rcCommand[3] = 2**32 + 1000 on BF 3.x): fold them back into int32 range."""
    out_of_range = np.isfinite(values) & ((values >= 2**31) | (values < -(2**31)))
    if not out_of_range.any():
        return values
    wrapped = np.mod(values + 2**31, 2**32) - 2**31
    return np.where(out_of_range, wrapped, values)


def _logs_by_size(reader) -> list[int]:
    """Log indexes (1-based) ordered from largest to smallest: the longest session
    in a multi-flight file is the one worth analysing."""
    count = reader.log_count
    bounds = list(reader.log_pointers)[:count] + [os.path.getsize(reader._path)]  # noqa: SLF001
    sizes = [bounds[i + 1] - bounds[i] for i in range(count)]
    return [i + 1 for i in sorted(range(count), key=lambda i: sizes[i], reverse=True)]


def _open_best_log(path: str):
    """orangebox opens log #1 by default and crashes when that session is truncated:
    open the file without a session, then try sessions from largest to smallest."""
    from orangebox import Parser
    from orangebox.reader import Reader

    reader = Reader(path, None, allow_invalid_header=True)
    if reader.log_count == 0:
        raise LogParseError("Aucune session de vol trouvée dans ce fichier.")
    last_error: Exception | None = None
    for index in _logs_by_size(reader):
        try:
            reader.set_log_index(index)
            return Parser(reader)
        except Exception as exc:  # truncated/corrupt session: try the next one
            last_error = exc
    raise LogParseError(f"Toutes les sessions du fichier sont corrompues ({last_error}).")


def _collect_frames(parser, wanted: list[tuple[int, str]]) -> tuple[np.ndarray, bool]:
    """Decode every frame into a float matrix, chunk by chunk (8 bytes per value instead of one
    Python float object per value: large logs stay within a modest RAM budget).

    Returns (matrix, truncated). A damaged or cut end of file (battery unplugged mid-flight,
    SD card write interrupted) keeps every frame decoded before the damage."""
    width = len(parser.field_names)
    indexes = [idx for idx, _ in wanted]
    chunks: list[np.ndarray] = []
    chunk = np.empty((FRAME_CHUNK, len(indexes)))
    filled = 0
    truncated = False
    frames = parser.frames()
    while True:
        try:
            frame = next(frames)
        except StopIteration:
            break
        except Exception:  # noqa: BLE001 - orangebox raises bare errors on a damaged end of file
            truncated = True
            break
        data = frame.data
        if len(data) < width:
            continue
        chunk[filled] = [_as_number(data[i]) for i in indexes]
        filled += 1
        if filled == FRAME_CHUNK:
            chunks.append(chunk)
            chunk = np.empty((FRAME_CHUNK, len(indexes)))
            filled = 0
    chunks.append(chunk[:filled])
    return np.concatenate(chunks), truncated


def _as_number(value: object) -> float:
    """orangebox yields "" (or None) for slow/GPS fields before their first frame."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return np.nan
    return float(value)


def forward_fill(values: np.ndarray) -> np.ndarray:
    """Repeat the last valid value over NaN gaps (leading NaN are kept)."""
    valid = np.isfinite(values)
    if valid.all() or not valid.any():
        return values
    idx = np.where(valid, np.arange(len(values)), 0)
    np.maximum.accumulate(idx, out=idx)
    filled = values[idx]
    filled[:np.argmax(valid)] = np.nan
    return filled


def _parse_binary(path: str, source_name: str) -> FlightLog:
    try:
        import orangebox  # noqa: F401 - imported lazily: optional dependency
    except ImportError as exc:
        raise LogParseError(
            "Le module 'orangebox' est absent : lancez `python install.py` pour lire les logs binaires."
        ) from exc

    try:
        parser = _open_best_log(path)
        wanted = [(i, n) for i, n in enumerate(parser.field_names) if KEPT_FIELD_PATTERN.match(n)]
        matrix, truncated = _collect_frames(parser, wanted)
    except LogParseError:
        raise
    except Exception as exc:  # orangebox raises bare RuntimeError/ValueError on corrupt data
        raise LogParseError(f"Fichier Blackbox illisible ou corrompu ({exc}).") from exc

    if matrix.size == 0:
        raise LogParseError("Aucune trame de vol décodée dans ce fichier.")
    columns = {
        name: matrix[:, col] if name == "time" else wrap_int32(matrix[:, col])
        for col, (_, name) in enumerate(wanted)
    }
    columns = {name: forward_fill(values) if SLOW_OR_GPS_PATTERN.match(name) else values
               for name, values in columns.items()}
    notes = (TRUNCATED_WARNING,) if truncated else ()
    return build_flight_log(source_name, parser.headers, columns, extra_warnings=notes)


def load_log(data: bytes, source_name: str) -> FlightLog:
    """Decode an uploaded file (bytes) into a `FlightLog`."""
    if not data:
        raise LogParseError("Fichier vide.")
    if _is_csv(data):
        return _parse_csv(data, source_name)
    if not data.lstrip()[:2] == b"H ":
        raise LogParseError("Ce fichier n'est pas un log Blackbox Betaflight (en-tête 'H Product' absent).")

    fd, path = tempfile.mkstemp(suffix=".bbl")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return _parse_binary(path, source_name)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

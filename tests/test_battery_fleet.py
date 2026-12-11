from dataclasses import replace

import pytest

from core.battery_store import (
    Fleet,
    FleetError,
    FlightRecord,
    add_battery,
    add_rest_reading,
    ensure_battery,
    load_fleet,
    record_flight,
    save_fleet,
)
from core.fleet import STATUS_FATIGUE, STATUS_OK, STATUS_UNKNOWN, fleet_health, flight_record, log_date


def _flight(battery, digest, date, rint=30.0, sag=8.0, v_max=4.18, v_min=3.5, cells=1, rest=None):
    return FlightRecord(battery=battery, log_digest=digest, log_name=f"{digest}.bbl", date=date, cells=cells,
                        duration_s=120.0, v_max=v_max * cells, v_min_load=v_min * cells, sag_pct=sag,
                        rint_mohm=rint * cells, rint_mohm_cell=rint, v_rest_end=rest,
                        rint_warn_mohm_cell=50.0, rint_crit_mohm_cell=90.0)


@pytest.fixture
def fleet():
    f = Fleet()
    for name in ("LiPo #1", "LiPo #2", "LiPo #3"):
        f = add_battery(f, name, cells=1)
    return f


# --------------------------------------------------------------------------- store

def test_add_battery_is_immutable_and_validates(fleet):
    bigger = add_battery(fleet, "  LiPo   #4 ", cells=1, capacity_mah=450)
    assert "LiPo #4" in bigger.names and "LiPo #4" not in fleet.names
    with pytest.raises(FleetError):
        add_battery(fleet, "lipo #1")          # duplicate, case-insensitive
    with pytest.raises(FleetError):
        add_battery(fleet, "   ")
    with pytest.raises(FleetError):
        add_battery(fleet, "<script>")
    with pytest.raises(FleetError):
        add_battery(fleet, "X", cells=12)


def test_ensure_battery_reuses_existing(fleet):
    assert ensure_battery(fleet, "lipo #2") is fleet
    assert "Nouvelle" in ensure_battery(fleet, "Nouvelle").names


def test_record_flight_reassigns_same_log(fleet):
    f = record_flight(fleet, _flight("LiPo #1", "abc", "2026-01-01T10:00:00"))
    f = record_flight(f, _flight("LiPo #2", "abc", "2026-01-01T10:00:00"))
    assert len(f.flights) == 1 and f.battery_for_log("abc") == "LiPo #2"
    with pytest.raises(FleetError):
        record_flight(f, _flight("Inconnue", "def", "2026-01-01T10:00:00"))


def test_rest_reading_bounds(fleet):
    f = add_rest_reading(fleet, "LiPo #1", 3.85, note="après vol")
    assert f.readings_of("LiPo #1")[0].voltage_v == 3.85
    with pytest.raises(FleetError):
        add_rest_reading(fleet, "LiPo #1", 16.0)   # 16 V on a 1S
    with pytest.raises(FleetError):
        add_rest_reading(fleet, "Inconnue", 3.8)


def test_save_load_roundtrip_and_corrupt_file(tmp_path, fleet):
    path = tmp_path / "batteries.json"
    saved = add_rest_reading(record_flight(fleet, _flight("LiPo #1", "a", "2026-01-01")), "LiPo #1", 3.8)
    save_fleet(saved, path)
    loaded, warning = load_fleet(path)
    assert warning is None and loaded == saved
    path.write_text("{not json", encoding="utf-8")
    empty, warning = load_fleet(path)
    assert empty == Fleet() and "illisible" in warning
    assert list(tmp_path.glob("batteries.corrupt-*.json"))


def test_missing_file_is_empty_fleet(tmp_path):
    assert load_fleet(tmp_path / "absent.json") == (Fleet(), None)


# --------------------------------------------------------------------------- health

def test_fleet_health_flags_tired_battery(fleet):
    f = fleet
    for i, day in enumerate(("2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01")):
        f = record_flight(f, _flight("LiPo #1", f"a{i}", day, rint=25))
        f = record_flight(f, _flight("LiPo #2", f"b{i}", day, rint=30 + i * 12, sag=13.0, v_max=4.08))
    health = {h.name: h for h in fleet_health(f)}
    assert health["LiPo #1"].status == STATUS_OK
    tired = health["LiPo #2"]
    assert tired.status == STATUS_FATIGUE
    text = " ".join(tired.reasons)
    assert "hausse" in text and "Chute de tension" in text and "pleine charge" in text
    assert health["LiPo #3"].status == STATUS_UNKNOWN


def test_low_rest_voltage_is_flagged(fleet):
    f = add_rest_reading(record_flight(fleet, _flight("LiPo #3", "z", "2026-01-01")), "LiPo #3", 3.3,
                         date="2026-01-02T10:00:00")
    health = {h.name: h for h in fleet_health(f)}
    assert any("trop basse" in r for r in health["LiPo #3"].reasons)


def test_log_date_from_header_or_now():
    assert log_date({"Log start datetime": "2025-06-01T14:03:22.123+00:00"}) == "2025-06-01T14:03:22"
    assert log_date({"Log start datetime": "0000-01-01T00:00:00.000+00:00"}).startswith("20")


def test_flight_record_from_demo(demo_result):
    bat = demo_result.signals.battery
    assert bat.cells == 1
    assert 4.0 <= bat.v_rest_start <= 4.25          # idle on the ground before takeoff
    assert bat.v_min_load <= bat.v_load_end < bat.v_rest_start
    assert bat.v_rest_end is not None and bat.v_rest_end > bat.v_min_load
    record = flight_record(demo_result.log, demo_result.profile, bat, "LiPo #1", "demo")
    assert record.rint_mohm_cell == pytest.approx(bat.rint_mohm, rel=1e-3)
    assert record.rint_crit_mohm_cell == demo_result.profile.rint_crit_mohm_cell
    assert flight_record(demo_result.log, demo_result.profile, None, "LiPo #1", "demo") is None
    no_cells = replace(bat, cells=0)
    assert flight_record(demo_result.log, demo_result.profile, no_cells, "LiPo #1", "demo") is None

import numpy as np
import pytest

from core.parser import LogParseError, debug_mode_name, load_log, normalize_headers
from tests.conftest import make_log


def test_normalize_headers_maps_list_and_string_forms():
    config = normalize_headers({
        "rollPID": [45, 80, 40], "pitchPID": "47,84,46", "ff_weight": [120, 125, 80],
        "d_min": [30, 34, 0], "dterm_lpf1_dyn_hz": [75, 150], "gyro_lpf1_dyn_hz": "250,500",
        "vbat_sag_compensation": 0, "debug_mode": 6,
    })
    assert config["p_roll"] == 45 and config["d_roll"] == 40
    assert config["i_pitch"] == 84
    assert config["f_pitch"] == 125
    assert config["d_min_roll"] == 30
    assert config["dterm_lpf1_dyn_min_hz"] == 75 and config["dterm_lpf1_dyn_max_hz"] == 150
    assert config["gyro_lpf1_dyn_max_hz"] == 500
    assert config["vbat_sag_compensation"] == 0


def test_explicit_header_wins_over_list_header():
    config = normalize_headers({"dterm_lpf1_dyn_min_hz": 90, "dterm_lpf1_dyn_hz": [75, 150]})
    assert config["dterm_lpf1_dyn_min_hz"] == 90


@pytest.mark.parametrize("raw,expected", [(6, "GYRO_SCALED"), ("6", "GYRO_SCALED"), (3, "GYRO_FILTERED"),
                                          ("GYRO_SCALED", "GYRO_SCALED"), (99, "MODE_99")])
def test_debug_mode_name(raw, expected):
    assert debug_mode_name({"debug_mode": raw}) == expected


def test_sample_rate_and_vbat_scaling():
    log = make_log(fs=2000.0)
    assert log.fs == pytest.approx(2000.0)
    assert np.allclose(log.fields["vbat_v"], 16.5)


def test_low_sample_rate_and_degraded_mode_warnings():
    log = make_log(fs=500.0)
    text = " ".join(log.warnings)
    assert "aliasing" in text
    assert "set debug_mode = GYRO_SCALED" in text
    assert not log.has_raw_gyro


def test_short_log_warning():
    log = make_log(seconds=2.0)
    assert any("court" in w for w in log.warnings)


def test_missing_gyro_raises():
    from core.parser import build_flight_log
    with pytest.raises(LogParseError):
        build_flight_log("x", {}, {"time": np.arange(10.0)})


def test_rejects_non_blackbox_file():
    with pytest.raises(LogParseError):
        load_log(b"hello world", "x.txt")
    with pytest.raises(LogParseError):
        load_log(b"", "x.txt")


def test_csv_export_is_parsed_with_units():
    lines = ['"Firmware revision","Betaflight 4.4.2"', '"debug_mode","6"', '"rollPID","45,80,40"',
             "loopIteration,time (us),gyroADC[0],gyroADC[1],debug[0],vbatLatest (V),rcCommand[3]"]
    lines += [f"{i},{i * 500},{i % 7},{i % 5},{i % 3},4.10,1500" for i in range(4000)]
    log = load_log("\n".join(lines).encode(), "export.csv")
    assert log.fs == pytest.approx(2000.0)
    assert log.debug_mode == "GYRO_SCALED" and log.has_raw_gyro
    assert np.allclose(log.fields["vbat_v"], 4.10)
    assert log.config["p_roll"] == 45


def test_wrap_int32_folds_overflowed_values():
    from core.parser import wrap_int32
    values = np.array([1500.0, 2**32 + 1000.0, 2**32 - 5.0])
    assert wrap_int32(values).tolist() == [1500.0, 1000.0, -5.0]


def test_truncated_binary_keeps_the_readable_part():
    from types import SimpleNamespace
    from core.parser import TRUNCATED_WARNING, _collect_frames, build_flight_log

    def frames():
        for i in range(5000):
            yield SimpleNamespace(data=(i * 500, float(i % 7)))
        raise RuntimeError("Unexpected end of log")  # what orangebox does on a cut file

    parser = SimpleNamespace(field_names=["time", "gyroADC[0]"], frames=frames)
    matrix, truncated = _collect_frames(parser, [(0, "time"), (1, "gyroADC[0]")])
    assert truncated and matrix.shape == (5000, 2)
    log = build_flight_log("cut.bbl", {}, {"time": matrix[:, 0], "gyroADC[0]": matrix[:, 1]},
                           extra_warnings=(TRUNCATED_WARNING,))
    assert log.warnings[0] == TRUNCATED_WARNING and log.duration_s == pytest.approx(2.4995)

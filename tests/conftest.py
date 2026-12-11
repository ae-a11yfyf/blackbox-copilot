import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.demo_log import generate_demo_log  # noqa: E402
from core.parser import build_flight_log  # noqa: E402
from pipeline import analyze  # noqa: E402


@pytest.fixture(scope="session")
def demo_log():
    return generate_demo_log()


@pytest.fixture(scope="session")
def demo_result(demo_log):
    return analyze(demo_log)


@pytest.fixture(scope="session")
def demo_after_result():
    return analyze(generate_demo_log("apres"))


def make_log(headers=None, fs=2000.0, seconds=10.0, **overrides):
    """Minimal synthetic log; `overrides` replace or add columns."""
    n = int(fs * seconds)
    t = np.arange(n) / fs
    rng = np.random.default_rng(0)
    columns = {
        "time": t * 1e6,
        "gyroADC[0]": rng.normal(0, 5, n),
        "gyroADC[1]": rng.normal(0, 5, n),
        "rcCommand[3]": np.full(n, 1500.0),
        "vbatLatest": np.full(n, 1650.0),
    }
    columns.update(overrides)
    base_headers = {"Firmware revision": "Betaflight 4.4.0", "debug_mode": 0}
    base_headers.update(headers or {})
    return build_flight_log("test.bbl", base_headers, columns)

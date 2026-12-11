"""Thresholds shared by diagnostics, CLI generation and the UI."""

PENALTY_CRITICAL = 15
PENALTY_WARNING = 6
PENALTY_MINOR = 3

PROPWASH_WARN_RATIO = 2.5  # 20-75 Hz energy after a punch vs normal flight
PROPWASH_CRIT_RATIO = 4.0
PROPWASH_CRIT_MIN_EVENTS = 2  # a single event may be a crash

OVERSHOOT_MAX_PCT = 10.0
OVERSHOOT_LOW_PCT = 3.0
BOUNCEBACK_MAX_PCT = 5.0

SATURATION_WARN_PCT = 3.0  # % of non-full-throttle flight with a motor pinned at 98 %+

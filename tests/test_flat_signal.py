"""Pure tests for telling a dead CO2 sensor from a working one."""

from __future__ import annotations

import math

import _pure_imports  # noqa: F401 -- registers the isolated pure-module namespace

# isort: split

from _parmair_unit.flat_signal import FLAT_BELOW_PPM, MIN_HOURS, spread

WEEK = 7 * 24


def _dead(hour: int) -> float:
    """Noise around one value, like the real transmitter without a signal."""
    return 492.0 + 4 * math.sin(hour * 2.4) + 3 * math.sin(hour / 9)


def _empty_house(hour: int) -> float:
    """Decays to outdoor air within a day, then follows its daily swing."""
    return 430.0 + 45 * math.sin(hour / 24 * 2 * math.pi) + 250 * math.exp(-hour / 8)


def test_a_dead_sensor_is_flat():
    assert spread([_dead(h) for h in range(WEEK)]) < FLAT_BELOW_PPM / 2


def test_single_jumps_do_not_hide_a_dead_sensor():
    hours = [_dead(h) for h in range(WEEK)]
    hours[20], hours[21], hours[100] = -480.0, 120.0, 900.0
    assert spread(hours) < FLAT_BELOW_PPM / 2


def test_an_empty_house_still_moves_a_working_sensor():
    assert spread([_empty_house(h) for h in range(WEEK)]) > FLAT_BELOW_PPM * 2


def test_a_repaired_sensor_counts_after_a_day():
    hours = [_dead(h) for h in range(WEEK - 24)] + [600.0 + 10 * h for h in range(24)]
    assert spread(hours) > FLAT_BELOW_PPM


def test_too_few_hours_say_nothing():
    assert spread([492.0] * (MIN_HOURS - 1)) is None
    assert spread([]) is None

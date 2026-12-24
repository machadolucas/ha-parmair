"""Pure tests for the rule on reads right after a write."""

from __future__ import annotations

import _pure_imports  # noqa: F401 -- registers the isolated pure-module namespace

# isort: split

from _parmair_unit.write_hold import HOLD_S, WriteHolds


def _written(*writes: tuple[float, float | int | None, float | int | None]) -> WriteHolds:
    """Holds after ``(time, before, value)`` writes to one register."""
    holds = WriteHolds()
    for at, before, value in writes:
        holds.written("state", value, before, at)
    return holds


def test_the_value_from_before_the_write_is_not_believed():
    holds = _written((100.0, 3, 2))
    assert holds.settle({"state": 3, "other": 7}, 101.0) == ({"state": 2, "other": 7}, 100 + HOLD_S)


def test_the_written_value_needs_no_second_read():
    assert _written((100.0, 3, 2)).settle({"state": 2}, 101.0) == ({"state": 2}, None)


def test_any_other_value_is_news():
    assert _written((100.0, 3, 2)).settle({"state": 9}, 101.0) == ({"state": 9}, None)


def test_the_old_value_is_the_truth_once_the_time_is_up():
    holds = _written((100.0, 3, 2))
    assert holds.settle({"state": 3}, 100.0 + HOLD_S) == ({"state": 3}, None)


def test_the_read_counts_from_when_it_began():
    """A slow answer to an early question is still an early answer."""
    holds = _written((100.0, 3, 2))
    assert holds.settle({"state": 3}, 100.0 + HOLD_S - 0.1)[0] == {"state": 2}


def test_two_quick_writes_distrust_both_earlier_values():
    holds = _written((100.0, 3, 2), (101.0, 2, 1))
    assert holds.settle({"state": 3}, 102.0) == ({"state": 1}, 101 + HOLD_S)
    assert holds.settle({"state": 2}, 102.0) == ({"state": 1}, 101 + HOLD_S)


def test_sending_the_same_value_again_still_distrusts_the_old_one():
    holds = _written((100.0, 3, 2), (101.0, 2, 2))
    assert holds.settle({"state": 3}, 106.5)[0] == {"state": 2}


def test_going_back_to_the_first_value_believes_it():
    holds = _written((100.0, 3, 2), (101.0, 2, 3))
    assert holds.settle({"state": 3}, 102.0) == ({"state": 3}, None)


def test_a_later_write_starts_afresh():
    holds = _written((100.0, 3, 2), (200.0, 2, 1))
    assert holds.settle({"state": 3}, 201.0) == ({"state": 3}, None)


def test_a_write_that_changes_nothing_holds_nothing():
    assert _written((100.0, 2, 2)).settle({"state": 2}, 101.0) == ({"state": 2}, None)


def test_an_unknown_value_from_before_is_not_believed_either():
    assert _written((100.0, None, 2)).settle({"state": None}, 101.0)[0] == {"state": 2}


def test_a_block_without_the_register_is_left_alone():
    assert _written((100.0, 3, 2)).settle({"other": 3}, 101.0) == ({"other": 3}, None)

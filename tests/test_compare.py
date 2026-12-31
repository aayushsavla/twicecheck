"""Tests for the part that compares two database states.

These need no database and no running app.
"""

import pytest

from twicecheck.database import (
    DatabaseError,
    describe_difference,
    find_changing_columns,
)


def order(id, created_at="10:00"):
    return {"id": str(id), "customer": "alice", "created_at": created_at}


def test_identical_states_have_no_difference():
    state = {"orders": [order(1)]}
    assert describe_difference(state, state, ignore={}) == []


def test_extra_row_is_reported():
    expected = {"orders": [order(1)]}
    actual = {"orders": [order(1), order(2)]}

    problems = describe_difference(expected, actual, ignore={})

    assert problems[0] == "table 'orders': expected 1 row(s), found 2"
    assert "found row" in problems[1]


def test_changed_value_is_reported():
    expected = {"tickets": [{"id": "1", "remaining": "0"}]}
    actual = {"tickets": [{"id": "1", "remaining": "-9"}]}

    problems = describe_difference(expected, actual, ignore={})

    assert problems[0] == "table 'tickets': same number of rows, different values"


def test_clock_times_are_found_and_ignored():
    first_run = {"orders": [order(1, created_at="10:00")]}
    second_run = {"orders": [order(1, created_at="10:05")]}

    ignore = find_changing_columns(first_run, second_run)

    assert ignore == {"orders": {"created_at"}}
    assert describe_difference(first_run, second_run, ignore) == []


def test_row_order_does_not_matter():
    expected = {"orders": [order(1), order(2)]}
    actual = {"orders": [order(2), order(1)]}
    assert describe_difference(expected, actual, ignore={}) == []


def test_unstable_normal_runs_cannot_be_judged():
    first_run = {"orders": [order(1)]}
    second_run = {"orders": [order(1), order(2)]}
    with pytest.raises(DatabaseError):
        find_changing_columns(first_run, second_run)


def test_server_errors_are_counted_as_crashes():
    from twicecheck.checks import count_crashes

    assert count_crashes(["200", "500", "503", "409", "timeout"]) == 2
    assert count_crashes(["200", "201"]) == 0


def test_ignore_lists_are_combined():
    from twicecheck.database import merge_ignored

    merged = merge_ignored({"orders": {"created_at"}}, {"orders": {"id"}, "items": {"id"}})
    assert merged == {"orders": {"created_at", "id"}, "items": {"id"}}


def test_successes_are_counted():
    from twicecheck.checks import count_successes

    assert count_successes(["200", "201", "401", "500", "timeout"]) == 2

"""Regression checks for the documented KRX equity closure snapshot."""

from datetime import date, timedelta

import pytest

from ktradelink._krx_calendar import known_closure, required_dates


@pytest.mark.parametrize(("year", "counts"), [
    (2020, [20, 20, 22, 20, 19, 22, 23, 20, 21, 19, 21, 21]),
    (2021, [20, 18, 22, 22, 19, 22, 22, 21, 19, 19, 22, 22]),
    (2022, [20, 18, 21, 21, 21, 20, 21, 22, 20, 19, 22, 21]),
    (2023, [20, 20, 22, 20, 20, 21, 21, 22, 19, 19, 22, 19]),
    (2024, [22, 19, 20, 21, 20, 19, 23, 21, 18, 20, 21, 20]),
    (2025, [18, 20, 20, 22, 19, 19, 23, 20, 22, 18, 20, 21]),
    (2026, [21, 17, 21, 22, 18, 21, 22, 20, 20, 20, 21, 21]),
    (2027, [20, 18, 22, 22, 18, 22, 21, 21, 19, 19, 22, 21]),
])
def test_monthly_counts_are_snapshot_regressions_not_proof_of_open_days(year, counts):
    labels = list(required_dates(date(year, 1, 1), date(year, 12, 31), None))
    assert all(day.weekday() < 5 for day in labels)
    assert [sum(d.month == month for d in labels) for month in range(1, 13)] == counts


@pytest.mark.parametrize("day", [
    "2020-04-15", "2020-08-17", "2021-08-16", "2021-10-04", "2021-10-11",
    "2022-03-09", "2022-06-01", "2022-12-30", "2023-05-29", "2023-10-02",
    "2023-12-29", "2024-04-10", "2024-10-01", "2025-01-27", "2025-06-03",
    "2025-10-08", "2026-05-01", "2026-06-03", "2026-07-17", "2026-10-05", "2026-12-31",
    "2027-01-01", "2027-01-02", "2027-02-08", "2027-02-09", "2027-03-01", "2027-05-03",
    "2027-05-05", "2027-05-13", "2027-07-19", "2027-08-16", "2027-09-14", "2027-09-15",
    "2027-09-16", "2027-10-04", "2027-10-11", "2027-12-27", "2027-12-31",
])
def test_exchange_election_substitute_and_temporary_closures(day):
    assert known_closure(date.fromisoformat(day))


@pytest.mark.parametrize("day", [
    "2019-12-28", "2019-12-31", "2020-08-14", "2021-12-27", "2022-05-02",
    "2023-05-02", "2024-02-29", "2024-10-02", "2025-07-17", "2025-10-10",
    "2026-05-04", "2026-09-28", "2026-12-30", "2027-01-04", "2027-02-05", "2027-02-10",
    "2027-05-04", "2027-06-07", "2027-07-20", "2027-12-30", "2028-01-01", "2028-01-02",
])
def test_nearby_days_and_unknown_years_still_require_bars(day):
    assert not known_closure(date.fromisoformat(day))


def test_limits_count_required_labels_and_bounds_cannot_overflow():
    first = date(2025, 10, 3)
    assert list(required_dates(first, date.max, 2)) == [date(2025, 10, 10), date(2025, 10, 13)]
    assert list(required_dates(first, date(2025, 10, 9), None)) == []
    assert list(required_dates(date.max, date.max, 10**80)) == [date.max]
    end = date(2028, 1, 2)
    assert list(required_dates(end - timedelta(days=2), end, None)) == [date(2028, 1, 1), end]

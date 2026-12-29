"""M5 regression: constitutional long-horizon Summary windows are exact and contiguous."""

from datetime import datetime, timedelta, timezone

import pytest

from aios_core.summaries import SummaryScale, previous_closed_window, window_bounds


UTC = timezone.utc
MICROSECOND = timedelta(microseconds=1)


@pytest.mark.parametrize(
    "scale,moment,expected_start,expected_end",
    [
        (
            SummaryScale.QUARTER,
            datetime(2024, 2, 29, 12, 30, tzinfo=UTC),
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2024, 3, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.QUARTER,
            datetime(2026, 4, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 4, 1, tzinfo=UTC),
            datetime(2026, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.QUARTER,
            datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
            datetime(2026, 10, 1, tzinfo=UTC),
            datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.HALF_YEAR,
            datetime(2024, 2, 29, 18, 0, tzinfo=UTC),
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2024, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.HALF_YEAR,
            datetime(2026, 7, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 7, 1, tzinfo=UTC),
            datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.YEAR,
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
            datetime(2024, 1, 1, tzinfo=UTC),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.MULTI_YEAR_3Y,
            datetime(2024, 2, 29, 12, 0, tzinfo=UTC),
            datetime(2022, 1, 1, tzinfo=UTC),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.MULTI_YEAR_3Y,
            datetime(2025, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2025, 1, 1, tzinfo=UTC),
            datetime(2027, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.MULTI_YEAR_5Y,
            datetime(2024, 6, 30, 23, 59, 59, 999999, tzinfo=UTC),
            datetime(2020, 1, 1, tzinfo=UTC),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.MULTI_YEAR_5Y,
            datetime(2025, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2025, 1, 1, tzinfo=UTC),
            datetime(2029, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.DECADE,
            datetime(2019, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
            datetime(2010, 1, 1, tzinfo=UTC),
            datetime(2019, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
        (
            SummaryScale.DECADE,
            datetime(2020, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2020, 1, 1, tzinfo=UTC),
            datetime(2029, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
    ],
)
def test_long_horizon_summary_window_bounds_are_exact_and_contiguous(
    scale,
    moment,
    expected_start,
    expected_end,
):
    actual_start, actual_end = window_bounds(moment, scale)
    assert (actual_start, actual_end) == (expected_start, expected_end)

    # Both inclusive endpoints belong to this exact window.
    assert window_bounds(expected_start, scale) == (expected_start, expected_end)
    assert window_bounds(expected_end, scale) == (expected_start, expected_end)

    # One microsecond before/after must fall into the immediately adjacent window.
    previous_start, previous_end = window_bounds(expected_start - MICROSECOND, scale)
    assert previous_end == expected_start - MICROSECOND
    assert previous_start < expected_start

    next_start, next_end = window_bounds(expected_end + MICROSECOND, scale)
    assert next_start == expected_end + MICROSECOND
    assert next_end > next_start

    # The scheduler's closed-window helper must select the prior interval at
    # the exact instant the next period opens.
    assert previous_closed_window(expected_start, scale) == (
        previous_start,
        previous_end,
    )
    assert previous_closed_window(expected_start, scale)[1] + MICROSECOND == (
        expected_start
    )

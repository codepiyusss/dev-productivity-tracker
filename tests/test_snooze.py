from datetime import date

import pytest

from src.models.task import Task
from src.snooze import snoozed_due_date


TODAY = date(2026, 11, 10)


@pytest.mark.parametrize(
    "due_date, days, expected",
    [
        ("2026-11-20", 2, date(2026, 11, 22)),
        ("2026-11-10", 2, date(2026, 11, 12)),
        ("2026-11-09", 2, date(2026, 11, 12)),
        (None, 2, date(2026, 11, 12)),
        ("legacy-date", 2, date(2026, 11, 12)),
    ],
)
def test_snooze_days_uses_a_non_past_base(due_date, days, expected):
    task = Task("Task", due_date=due_date)

    assert snoozed_due_date(task, days=days, today=TODAY) == expected


def test_snooze_until_accepts_a_date():
    assert snoozed_due_date(
        Task("Task"), until=date(2026, 12, 1), today=TODAY
    ) == date(2026, 12, 1)


@pytest.mark.parametrize("days", [True, False, 0, -1, 3651, 1.5, "2"])
def test_snooze_rejects_invalid_days(days):
    with pytest.raises(
        ValueError, match="Days must be a whole number from 1 to 3650."
    ):
        snoozed_due_date(Task("Task"), days=days, today=TODAY)


@pytest.mark.parametrize(
    "days, until",
    [(None, None), (1, date(2026, 11, 11))],
)
def test_snooze_requires_exactly_one_of_days_or_until(days, until):
    with pytest.raises(
        ValueError,
        match="Give either a number of days or a date, not both.",
    ):
        snoozed_due_date(Task("Task"), days=days, until=until, today=TODAY)


def test_completed_task_cannot_be_snoozed():
    with pytest.raises(ValueError, match="A completed task cannot be snoozed."):
        snoozed_due_date(Task("Task", completed=True), days=1, today=TODAY)


def test_snooze_until_rejects_a_past_date():
    with pytest.raises(ValueError, match="Choose a date that is today or later."):
        snoozed_due_date(
            Task("Task"), until=date(2026, 11, 9), today=TODAY
        )


def test_snooze_days_crosses_month_and_year_boundaries():
    assert snoozed_due_date(
        Task("Task", due_date="2026-12-31"), days=1, today=TODAY
    ) == date(2027, 1, 1)

from datetime import date, timedelta

import pytest

from src.database import Database
from src.dependencies import DependencyManager
from src.models.task import Task
from src.task_filters import filter_tasks
from src.tasks import TaskManager
from src.urgency import describe_urgency, rank_ready_tasks, urgency_score


TODAY = date(2026, 11, 10)


@pytest.mark.parametrize(
    "offset, due_points",
    [
        (-31, 80),
        (-30, 80),
        (-1, 51),
        (0, 45),
        (1, 35),
        (2, 25),
        (3, 25),
        (4, 15),
        (7, 15),
        (8, 8),
        (14, 8),
        (15, 3),
    ],
)
def test_due_urgency_points_at_each_boundary(offset, due_points):
    task = Task(
        "Task", priority="low",
        due_date=(TODAY + timedelta(days=offset)).isoformat(),
    )

    assert urgency_score(task, TODAY) == 5 + due_points


@pytest.mark.parametrize("due_date", [None, "not-a-date"])
def test_no_or_unreadable_deadline_adds_no_due_points(due_date):
    assert urgency_score(Task("Task", due_date=due_date), TODAY) == 15


@pytest.mark.parametrize(
    "priority, points",
    [("high", 30), ("medium", 15), ("low", 5)],
)
def test_priority_urgency_points(priority, points):
    assert urgency_score(Task("Task", priority=priority), TODAY) == points


@pytest.mark.parametrize(
    "priority, offset, expected",
    [
        ("high", -1, "high priority, overdue by 1 day"),
        ("medium", 0, "due today"),
        ("low", 1, "due tomorrow"),
        ("medium", 14, "due in 14 days"),
        ("low", 15, "no deadline"),
        ("high", None, "high priority, no deadline"),
    ],
)
def test_describe_urgency(priority, offset, expected):
    due_date = (
        (TODAY + timedelta(days=offset)).isoformat() if offset is not None else None
    )

    assert describe_urgency(
        Task("Task", priority=priority, due_date=due_date), TODAY
    ) == expected


def test_long_overdue_task_beats_high_priority_task_due_today():
    overdue = Task("Late", priority="medium", due_date="2026-10-20")
    due_today = Task("Today", priority="high", due_date="2026-11-10")

    assert urgency_score(overdue, TODAY) > urgency_score(due_today, TODAY)


def test_ready_ranking_excludes_blocked_and_completed_tasks():
    database = Database(":memory:")
    manager = TaskManager(database)
    manager.create_task(
        "Overdue", priority="medium", due_date="2026-10-20"
    )
    manager.create_task("Completed", priority="high", due_date="2026-11-10")
    manager.complete_task(2)
    manager.create_task("Blocked", priority="high", due_date="2026-11-10")
    manager.create_task("Blocker")
    DependencyManager(database).add(3, 4)

    ranked = rank_ready_tasks(database, TODAY)

    assert [task.title for task, _, _ in ranked] == ["Overdue", "Blocker"]


def test_ready_ranking_breaks_score_ties_by_oldest_task_id():
    database = Database(":memory:")
    manager = TaskManager(database)
    manager.create_task("Older", priority="high", due_date="2026-11-10")
    manager.create_task("Newer", priority="high", due_date="2026-11-10")

    ranked = rank_ready_tasks(database, TODAY)

    assert [task.task_id for task, _, _ in ranked] == [1, 2]


def test_filter_tasks_can_sort_by_urgency_with_a_fixed_date():
    tasks = [
        Task("No date", priority="low", task_id=1),
        Task("Today", priority="medium", due_date="2026-11-10", task_id=2),
        Task("Tomorrow", priority="high", due_date="2026-11-11", task_id=3),
    ]

    result = filter_tasks(tasks, sort_by="urgency", today=TODAY)

    assert [task.title for task in result] == ["Tomorrow", "Today", "No date"]

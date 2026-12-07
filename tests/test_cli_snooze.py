from datetime import date, timedelta

import pytest

from src.database import Database
from src.main import main
from src.tasks import TaskManager


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_snooze_cli_updates_due_date_and_leaves_other_fields_unchanged(
    tmp_path, capsys
):
    run(
        tmp_path, "add", "Ship docs", "--description", "Details",
        "--priority", "high", "--category", "work", "--due-date", "2026-11-20",
        "--tags", "docs,release",
    )
    capsys.readouterr()

    assert run(tmp_path, "snooze", "1", "--days", "2") == 0

    expected_due = max(
        date.fromisoformat("2026-11-20"), date.today()
    ) + timedelta(days=2)
    assert (
        f"[1] Ship docs: due 2026-11-20 -> {expected_due.isoformat()}"
        in capsys.readouterr().out
    )
    task = Database(tmp_path / "t.db").get_task(1)
    assert task.due_date == expected_due.isoformat()
    assert task.description == "Details"
    assert task.priority == "high"
    assert task.category == "work"
    assert task.tags == ["docs", "release"]


def test_snooze_cli_reports_missing_and_continues(tmp_path, capsys):
    until = (date.today() + timedelta(days=5)).isoformat()
    run(tmp_path, "add", "First", "--due-date", "2026-11-20")
    capsys.readouterr()

    assert run(tmp_path, "snooze", "99", "1", "--until", until) == 1

    output = capsys.readouterr().out
    assert "Task 99 not found." in output
    assert f"[1] First: due 2026-11-20 -> {until}" in output


def test_snooze_cli_reports_per_task_validation_errors(tmp_path, capsys):
    run(tmp_path, "add", "Done")
    run(tmp_path, "complete", "1")
    capsys.readouterr()

    assert run(tmp_path, "snooze", "1", "99", "--days", "1") == 1

    output = capsys.readouterr().out
    assert "Task 1: A completed task cannot be snoozed." in output
    assert "Task 99 not found." in output


def test_snooze_cli_uses_never_for_tasks_without_a_due_date(tmp_path, capsys):
    run(tmp_path, "add", "No deadline")
    capsys.readouterr()

    run(tmp_path, "snooze", "1", "--days", "1")

    expected_due = (date.today() + timedelta(days=1)).isoformat()
    assert (
        f"[1] No deadline: due never -> {expected_due}"
        in capsys.readouterr().out
    )


def test_snooze_manager_keeps_recurrence_and_updates_due_date(tmp_path):
    manager = TaskManager(Database(tmp_path / "t.db"))
    task = manager.create_task(
        "Repeat", description="Keep me", priority="high", category="work",
        due_date="2026-11-20", tags=["daily"], recurrence="daily",
    )

    result = manager.snooze_task(task.task_id, days=2, today=date(2026, 11, 10))

    updated, old_due, new_due = result
    assert old_due == "2026-11-20"
    assert new_due == "2026-11-22"
    assert updated.recurrence == "daily"
    assert updated.description == "Keep me"


def test_snooze_manager_returns_none_for_missing_tasks(tmp_path):
    manager = TaskManager(Database(tmp_path / "t.db"))

    assert manager.snooze_task(99, days=1, today=date(2026, 11, 10)) is None


@pytest.mark.parametrize(
    "arguments",
    [
        ("1",),
        ("1", "--days", "2", "--until", "2026-12-01"),
        ("1", "--days", "0"),
        ("1", "--until", "2026-02-30"),
    ],
)
def test_snooze_cli_rejects_missing_or_invalid_options(
    tmp_path, arguments
):
    with pytest.raises(SystemExit) as error:
        run(tmp_path, "snooze", *arguments)

    assert error.value.code == 2

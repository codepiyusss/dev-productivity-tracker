from datetime import date, timedelta

import pytest

from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_next_orders_by_urgency_and_formats_reasons(tmp_path, capsys):
    today = date.today()
    run(
        tmp_path, "add", "Due today", "--priority", "high",
        "--due-date", today.isoformat(),
    )
    run(
        tmp_path, "add", "Overdue", "--priority", "medium",
        "--due-date", (today - timedelta(days=21)).isoformat(),
    )
    capsys.readouterr()

    assert run(tmp_path, "next", "--count", "2") == 0

    assert capsys.readouterr().out == (
        "Next up (2):\n"
        "  [2] Overdue - overdue by 21 days\n"
        "  [1] Due today - high priority, due today\n"
    )


def test_next_without_count_shows_single_header(tmp_path, capsys):
    run(tmp_path, "add", "Do it", "--priority", "high")
    capsys.readouterr()

    assert run(tmp_path, "next") == 0

    assert capsys.readouterr().out == "Next up:\n  [1] Do it - high priority, no deadline\n"


def test_next_reports_when_nothing_is_pending(tmp_path, capsys):
    run(tmp_path, "add", "Done")
    run(tmp_path, "complete", "1")
    capsys.readouterr()

    assert run(tmp_path, "next") == 0

    assert capsys.readouterr().out == "Nothing pending. All caught up!\n"


def test_next_does_not_suggest_blocked_tasks(tmp_path, capsys):
    run(tmp_path, "add", "Blocker")
    run(tmp_path, "add", "Blocked", "--priority", "high")
    run(tmp_path, "depend", "add", "2", "1")
    capsys.readouterr()

    assert run(tmp_path, "next") == 0

    assert capsys.readouterr().out == "Next up:\n  [1] Blocker - no deadline\n"


def test_list_can_sort_tasks_by_urgency(tmp_path, capsys):
    today = date.today()
    run(tmp_path, "add", "Today", "--priority", "medium", "--due-date", today.isoformat())
    run(
        tmp_path, "add", "Tomorrow", "--priority", "high",
        "--due-date", (today + timedelta(days=1)).isoformat(),
    )
    run(tmp_path, "add", "No deadline", "--priority", "low")
    capsys.readouterr()

    assert run(tmp_path, "list", "--sort", "urgency") == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("[2] Tomorrow")
    assert lines[1].startswith("[1] Today")
    assert lines[2].startswith("[3] No deadline")


@pytest.mark.parametrize("count", ["0", "-1", "abc"])
def test_next_rejects_invalid_count(tmp_path, count):
    with pytest.raises(SystemExit) as error:
        run(tmp_path, "next", "--count", count)

    assert error.value.code == 2

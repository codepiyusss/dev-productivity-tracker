from src.database import Database
from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_duplicate_copies_task_fields_but_starts_pending(tmp_path, capsys):
    run(
        tmp_path, "add", "Weekly report", "--description", "Review metrics",
        "--priority", "high", "--category", "work",
        "--due-date", "2026-12-10", "--repeat", "weekly", "--tags", "work,ops",
    )
    run(tmp_path, "complete", "1")
    capsys.readouterr()

    assert run(tmp_path, "duplicate", "1") == 0
    copied = Database(tmp_path / "t.db").get_task(3)

    assert copied.title == "Weekly report"
    assert copied.description == "Review metrics"
    assert copied.priority == "high"
    assert copied.category == "work"
    assert copied.due_date == "2026-12-10"
    assert copied.recurrence == "weekly"
    assert copied.tags == ["work", "ops"]
    assert copied.completed is False
    assert copied.completed_at is None


def test_duplicate_can_override_title_and_rejects_missing_task(tmp_path, capsys):
    run(tmp_path, "add", "Original")
    capsys.readouterr()

    assert run(tmp_path, "duplicate", "1", "--title", "Copy") == 0
    assert Database(tmp_path / "t.db").get_task(2).title == "Copy"
    assert "Task duplicated. New ID: 2" in capsys.readouterr().out

    assert run(tmp_path, "duplicate", "99") == 1
    assert "Task not found." in capsys.readouterr().out

from src.database import Database
from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_timer_edit_changes_finished_entry_duration(tmp_path, capsys):
    run(tmp_path, "add", "Write docs")
    database = Database(tmp_path / "t.db")
    database.add_time_entry(1, "2026-11-10T09:00:00", "2026-11-10T10:00:00")
    capsys.readouterr()

    assert run(tmp_path, "timer", "edit", "1", "1h30m") == 0

    assert "Time entry 1 updated to 1h 30m." in capsys.readouterr().out
    entry = database.get_time_entry(1)
    assert entry["started_at"] == "2026-11-10T09:00:00"
    assert entry["ended_at"] == "2026-11-10T10:30:00"


def test_timer_edit_rejects_missing_entry_and_running_timer(tmp_path, capsys):
    run(tmp_path, "add", "Write docs")
    capsys.readouterr()

    assert run(tmp_path, "timer", "edit", "99", "30m") == 1
    assert "Time entry 99 not found." in capsys.readouterr().out

    run(tmp_path, "timer", "start", "1")
    capsys.readouterr()
    assert run(tmp_path, "timer", "edit", "1", "30m") == 1
    assert "running timer cannot be edited" in capsys.readouterr().out

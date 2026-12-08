import json
from datetime import date, timedelta

import pytest

from src.database import Database
from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_timer_export_applies_filters_and_reports_hours(tmp_path, capsys):
    run(tmp_path, "add", "Write docs")
    run(tmp_path, "add", "Review PR")
    database = Database(tmp_path / "t.db")
    database.add_time_entry(1, "2026-11-10T09:00:00", "2026-11-10T10:00:00")
    database.add_time_entry(2, "2026-11-11T09:00:00", "2026-11-11T09:30:00")
    output = tmp_path / "export" / "entries.json"
    capsys.readouterr()

    assert run(
        tmp_path, "timer", "export", "--format", "json", "--output", str(output),
        "--from-date", "2026-11-10", "--to-date", "2026-11-10", "--task", "1",
    ) == 0

    assert f"Exported 1 time entry (1 hours) to: {output}" in capsys.readouterr().out
    rows = json.loads(output.read_text(encoding="utf-8"))
    assert [row["task_title"] for row in rows] == ["Write docs"]


def test_timer_export_defaults_to_csv_and_output_name(tmp_path, monkeypatch, capsys):
    run(tmp_path, "add", "A task")
    monkeypatch.chdir(tmp_path)

    assert run(tmp_path, "timer", "export") == 0

    assert (tmp_path / "time_export.csv").exists()
    assert "Exported 0 time entries (0 hours) to:" in capsys.readouterr().out


def test_reversed_range_fails_without_creating_file(tmp_path, capsys):
    output = tmp_path / "should-not-exist.csv"

    assert run(
        tmp_path, "timer", "export", "--from-date", "2026-11-20",
        "--to-date", "2026-11-01", "--output", str(output),
    ) == 1

    assert "The start date must not be after the end date." in capsys.readouterr().out
    assert not output.exists()


def test_timer_export_includes_running_entry_in_output(tmp_path, capsys):
    today = date.today()
    run(tmp_path, "add", "Running task")
    database = Database(tmp_path / "t.db")
    started = (today - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S")
    database.add_time_entry(1, started)
    output = tmp_path / "running.json"
    capsys.readouterr()

    assert run(
        tmp_path, "timer", "export", "--format", "json", "--output", str(output),
    ) == 0

    exported = json.loads(output.read_text(encoding="utf-8"))
    running = next(row for row in exported if row["running"])
    assert running["ended_at"] is None
    assert running["seconds"] >= 30 * 60


def test_timer_export_rejects_invalid_format_and_dates(tmp_path):
    with pytest.raises(SystemExit) as format_error:
        run(tmp_path, "timer", "export", "--format", "xml")
    assert format_error.value.code == 2

    with pytest.raises(SystemExit) as date_error:
        run(tmp_path, "timer", "export", "--from-date", "yesterday")
    assert date_error.value.code == 2


def test_timer_export_uses_format_for_default_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert run(tmp_path, "timer", "export", "--format", "json") == 0

    assert (tmp_path / "time_export.json").exists()

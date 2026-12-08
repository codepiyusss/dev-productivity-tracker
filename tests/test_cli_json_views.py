import json

from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_list_json_returns_task_objects_and_empty_array(tmp_path, capsys):
    run(tmp_path, "add", "Write docs", "--priority", "high", "--tags", "work,docs")
    capsys.readouterr()

    assert run(tmp_path, "list", "--json") == 0
    tasks = json.loads(capsys.readouterr().out)
    assert tasks[0]["title"] == "Write docs"
    assert tasks[0]["tags"] == ["work", "docs"]

    assert run(tmp_path, "list", "--search", "missing", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_show_json_includes_details_notes_and_dependencies(tmp_path, capsys):
    run(tmp_path, "add", "Blocker")
    run(tmp_path, "add", "Write docs", "--tags", "work")
    run(tmp_path, "depend", "add", "2", "1")
    run(tmp_path, "note", "add", "2", "Check examples")
    capsys.readouterr()

    assert run(tmp_path, "show", "2", "--json") == 0
    task = json.loads(capsys.readouterr().out)
    assert task["title"] == "Write docs"
    assert task["waits_for"][0]["title"] == "Blocker"
    assert task["notes"][0]["text"] == "Check examples"
    assert task["time_spent_seconds"] == 0


def test_today_json_serializes_dates_and_tasks(tmp_path, capsys):
    assert run(tmp_path, "today", "--json") == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["date"]
    assert summary["overdue"] == []


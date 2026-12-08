import pytest

from src.database import Database
from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def add_tasks(tmp_path, capsys, *titles):
    for title in titles:
        run(tmp_path, "add", title)
        capsys.readouterr()


def test_complete_several_tasks_and_remove_duplicate_ids(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "First", "Second")

    assert run(tmp_path, "complete", "1", "1", "2") == 0

    output = capsys.readouterr().out
    assert output.count("== Task ") == 2
    assert "== Task 1 ==" in output
    assert "== Task 2 ==" in output
    database = Database(tmp_path / "t.db")
    assert database.get_task(1).completed
    assert database.get_task(2).completed


def test_complete_continues_after_a_missing_task(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "First", "Second")

    assert run(tmp_path, "complete", "1", "99", "2") == 1

    output = capsys.readouterr().out
    assert output.count("== Task ") == 3
    assert "Task not found." in output
    database = Database(tmp_path / "t.db")
    assert database.get_task(1).completed
    assert database.get_task(2).completed


def test_complete_processes_tasks_in_order_when_dependencies_unblock(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "Blocker", "Waiting")
    run(tmp_path, "depend", "add", "2", "1")
    capsys.readouterr()

    assert run(tmp_path, "complete", "1", "2") == 0

    database = Database(tmp_path / "t.db")
    assert database.get_task(1).completed
    assert database.get_task(2).completed


def test_blocked_task_does_not_stop_later_ids(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "Blocker", "Waiting")
    run(tmp_path, "depend", "add", "2", "1")
    capsys.readouterr()

    assert run(tmp_path, "complete", "2", "1") == 1

    output = capsys.readouterr().out
    assert "Task 2 is waiting on unfinished tasks:" in output
    database = Database(tmp_path / "t.db")
    assert database.get_task(1).completed
    assert not database.get_task(2).completed


def test_force_completes_blocked_task_in_batch(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "Blocker", "Waiting")
    run(tmp_path, "depend", "add", "2", "1")
    capsys.readouterr()

    assert run(tmp_path, "complete", "2", "1", "--force") == 0

    database = Database(tmp_path / "t.db")
    assert database.get_task(1).completed
    assert database.get_task(2).completed


def test_reopen_reports_mixed_results_and_continues(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "Finished", "Pending")
    run(tmp_path, "complete", "1")
    capsys.readouterr()

    assert run(tmp_path, "reopen", "1", "2", "99") == 1

    output = capsys.readouterr().out
    assert "Task 1 reopened." in output
    assert "Task 2 is already pending." in output
    assert "Task 99 not found." in output
    assert Database(tmp_path / "t.db").get_task(1).completed is False


def test_delete_several_tasks_with_yes_and_duplicate_ids(tmp_path, capsys):
    add_tasks(tmp_path, capsys, "First", "Second")

    assert run(tmp_path, "delete", "1", "1", "2", "--yes") == 0

    assert "Deleted 2 tasks." in capsys.readouterr().out
    database = Database(tmp_path / "t.db")
    assert database.get_task(1) is None
    assert database.get_task(2) is None


def test_delete_reports_missing_ids_and_prompts_once(tmp_path, capsys, monkeypatch):
    add_tasks(tmp_path, capsys, "First", "Second")
    prompts = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: prompts.append(prompt) or "y"
    )

    assert run(tmp_path, "delete", "1", "99", "2") == 1

    output = capsys.readouterr().out
    assert "Task 99 not found." in output
    assert "About to delete 2 tasks:" in output
    assert "Deleted 2 tasks." in output
    assert len(prompts) == 1
    assert "Delete these 2 tasks?" in prompts[0]


def test_delete_cancelled_batch_leaves_tasks_unchanged(tmp_path, capsys, monkeypatch):
    add_tasks(tmp_path, capsys, "First", "Second")
    prompts = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: prompts.append(prompt) or "n"
    )

    assert run(tmp_path, "delete", "1", "2") == 0

    assert "Cancelled. Nothing was deleted." in capsys.readouterr().out
    assert len(prompts) == 1
    database = Database(tmp_path / "t.db")
    assert database.get_task(1) is not None
    assert database.get_task(2) is not None


def test_delete_all_missing_ids_never_prompts(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(
        "builtins.input", lambda prompt: pytest.fail("unexpected confirmation")
    )

    assert run(tmp_path, "delete", "8", "9") == 1

    output = capsys.readouterr().out
    assert "Task 8 not found." in output
    assert "Task 9 not found." in output


@pytest.mark.parametrize(
    "command", ["complete", "reopen", "delete"]
)
def test_multi_id_commands_reject_invalid_ids(tmp_path, command):
    with pytest.raises(SystemExit) as error:
        run(tmp_path, command, "1", "0")

    assert error.value.code == 2

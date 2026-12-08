import pytest

from src.main import main


def run(tmp_path, *argv):
    return main(["--db", str(tmp_path / "t.db"), *argv])


def test_limit_applies_after_sorting_and_filters(tmp_path, capsys):
    run(tmp_path, "add", "Alpha", "--priority", "high")
    run(tmp_path, "add", "Beta", "--priority", "low")
    run(tmp_path, "add", "Gamma", "--priority", "high")
    capsys.readouterr()

    assert run(tmp_path, "list", "--priority", "high", "--sort", "title",
               "--ascending", "--limit", "1") == 0

    output = capsys.readouterr().out
    assert "Alpha" in output
    assert "Gamma" not in output


def test_limit_keeps_default_unlimited_and_allows_larger_than_result(
    tmp_path, capsys
):
    run(tmp_path, "add", "One")
    run(tmp_path, "add", "Two")
    capsys.readouterr()

    assert run(tmp_path, "list", "--limit", "10") == 0
    assert capsys.readouterr().out.count(" | Pending") == 2

    assert run(tmp_path, "list", "--limit", "1") == 0
    assert capsys.readouterr().out.count(" | Pending") == 1


def test_limit_must_be_positive(tmp_path):
    with pytest.raises(SystemExit) as error:
        run(tmp_path, "list", "--limit", "0")

    assert error.value.code == 2

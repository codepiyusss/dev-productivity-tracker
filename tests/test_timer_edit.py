import pytest

from src.database import Database
from src.models.task import Task
from src.timetracking import TimeTracker


@pytest.fixture
def tracker():
    database = Database(":memory:")
    database.add_task(Task("Write docs"))
    return TimeTracker(database)


def test_duration_edit_preserves_start_and_updates_end(tracker):
    entry = tracker.database.add_time_entry(
        1, "2026-11-10T09:00:00", "2026-11-10T10:00:00"
    )

    updated = tracker.update_entry_duration(entry["entry_id"], 5400)

    assert updated["started_at"] == "2026-11-10T09:00:00"
    assert updated["ended_at"] == "2026-11-10T10:30:00"
    assert updated["seconds"] == 5400


def test_duration_edit_rejects_missing_running_and_non_positive_entries(tracker):
    with pytest.raises(ValueError, match="not found"):
        tracker.update_entry_duration(99, 60)

    running = tracker.start(1)
    with pytest.raises(ValueError, match="running timer cannot be edited"):
        tracker.update_entry_duration(running["entry_id"], 60)

    finished = tracker.database.add_time_entry(
        1, "2026-11-10T09:00:00", "2026-11-10T10:00:00"
    )
    with pytest.raises(ValueError, match="greater than zero"):
        tracker.update_entry_duration(finished["entry_id"], 0)


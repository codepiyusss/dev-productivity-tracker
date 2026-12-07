import csv
import json
from datetime import date, datetime

import pytest

from src.database import Database
from src.models.task import Task
from src.time_export import (
    FIELDS,
    collect_time_rows,
    export_time_csv,
    export_time_json,
    export_time_rows,
)


NOW = datetime(2026, 11, 12, 12, 0)


@pytest.fixture
def database():
    db = Database(":memory:")
    db.add_task(Task("Older", category="learning"))
    db.add_task(Task("Newer", category="work"))
    return db


def test_collect_time_rows_returns_fields_in_oldest_first_order(database):
    database.add_time_entry(2, "2026-11-11T10:00:00", "2026-11-11T11:00:00")
    database.add_time_entry(1, "2026-11-10T09:00:00", "2026-11-10T10:30:00")

    rows = collect_time_rows(database, now=NOW)

    assert FIELDS == [
        "entry_id", "task_id", "task_title", "category", "date",
        "started_at", "ended_at", "seconds", "hours", "running",
    ]
    assert [row["task_title"] for row in rows] == ["Older", "Newer"]
    assert list(rows[0]) == FIELDS
    assert rows[0]["date"] == "2026-11-10"
    assert rows[0]["seconds"] == 5400
    assert rows[0]["hours"] == 1.5


def test_collect_time_rows_filters_inclusive_start_dates_and_task(database):
    database.add_time_entry(1, "2026-11-09T23:59:59", "2026-11-10T00:30:00")
    database.add_time_entry(1, "2026-11-10T00:00:00", "2026-11-10T00:30:00")
    database.add_time_entry(1, "2026-11-11T23:59:59", "2026-11-12T00:30:00")
    database.add_time_entry(1, "2026-11-12T00:00:00", "2026-11-12T00:30:00")
    database.add_time_entry(2, "2026-11-10T12:00:00", "2026-11-10T12:30:00")

    rows = collect_time_rows(
        database, from_date=date(2026, 11, 10), to_date="2026-11-11",
        task_id=1, now=NOW,
    )

    assert [row["started_at"] for row in rows] == [
        "2026-11-10T00:00:00", "2026-11-11T23:59:59"
    ]


def test_reversed_date_range_is_rejected(database):
    with pytest.raises(
        ValueError, match="The start date must not be after the end date."
    ):
        collect_time_rows(
            database, from_date="2026-11-12", to_date="2026-11-10", now=NOW
        )


def test_running_timer_is_included_and_uses_the_given_now(database):
    database.add_time_entry(1, "2026-11-12T11:00:00")
    database.add_time_entry(2, "2026-11-11T10:00:00", "2026-11-11T11:00:00")

    rows = collect_time_rows(database, now=NOW)
    running = next(row for row in rows if row["running"])

    assert running["task_title"] == "Older"
    assert running["ended_at"] is None
    assert running["seconds"] == 3600


def test_hours_are_rounded_to_two_decimal_places(database):
    database.add_time_entry(1, "2026-11-10T09:00:00", "2026-11-10T10:01:00")

    row = collect_time_rows(database, now=NOW)[0]

    assert row["hours"] == 1.02


def test_csv_escaping_round_trips_quotes_commas_and_newlines(tmp_path):
    database = Database(":memory:")
    title = 'Quoted, "Task"\nSecond line'
    database.add_task(Task(title, category="work, home"))
    database.add_time_entry(1, "2026-11-10T09:00:00", "2026-11-10T10:00:00")
    rows = collect_time_rows(database, now=NOW)
    output = tmp_path / "nested" / "time.csv"

    assert export_time_csv(rows, output) == str(output)

    with output.open(encoding="utf-8", newline="") as file:
        exported = list(csv.DictReader(file))
    assert exported[0]["task_title"] == title
    assert exported[0]["category"] == "work, home"
    assert exported[0]["running"] == "no"
    assert exported[0]["ended_at"] == "2026-11-10T10:00:00"


def test_json_keeps_unicode_null_and_boolean_values(tmp_path):
    database = Database(":memory:")
    database.add_task(Task("Café 🧪"))
    database.add_time_entry(1, "2026-11-12T11:30:00")
    rows = collect_time_rows(database, now=NOW)
    output = tmp_path / "nested" / "time.json"

    export_time_json(rows, output)

    text = output.read_text(encoding="utf-8")
    exported = json.loads(text)
    assert "Café 🧪" in text
    assert exported[0]["task_title"] == "Café 🧪"
    assert exported[0]["ended_at"] is None
    assert exported[0]["running"] is True


def test_empty_rows_export_with_headers_and_json_array(tmp_path):
    csv_path = tmp_path / "empty.csv"
    json_path = tmp_path / "empty.json"

    export_time_csv([], csv_path)
    export_time_json([], json_path)

    with csv_path.open(encoding="utf-8", newline="") as file:
        assert list(csv.DictReader(file)) == []
        file.seek(0)
        assert next(csv.reader(file)) == FIELDS
    assert json.loads(json_path.read_text(encoding="utf-8")) == []


def test_export_time_rows_rejects_unknown_format(tmp_path):
    with pytest.raises(
        ValueError,
        match="Unsupported export format: xml. Choose from: csv, json.",
    ):
        export_time_rows([], tmp_path / "time.xml", "xml")

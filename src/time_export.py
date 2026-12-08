import csv
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from src.timetracking import entry_seconds

FIELDS = [
    "entry_id", "task_id", "task_title", "category", "date", "started_at",
    "ended_at", "seconds", "hours", "running",
]
SUPPORTED_FORMATS = ("csv", "json")


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def collect_time_rows(
    database, from_date=None, to_date=None, task_id=None, now=None
):
    """Collect tracked time, applying date filters to when each entry started."""
    first_day = _as_date(from_date)
    last_day = _as_date(to_date)

    if first_day and last_day and first_day > last_day:
        raise ValueError("The start date must not be after the end date.")

    since = (
        datetime.combine(first_day, time.min).isoformat()
        if first_day else None
    )
    until = (
        datetime.combine(last_day + timedelta(days=1), time.min).isoformat()
        if last_day else None
    )
    now = now or datetime.now()
    entries = database.get_time_entries(
        task_id=task_id, since=since, until=until
    )
    rows = []

    for entry in entries:
        task = database.get_task(entry["task_id"])
        running = entry["ended_at"] is None
        seconds = entry_seconds(entry, now)
        rows.append({
            "entry_id": entry["entry_id"],
            "task_id": entry["task_id"],
            "task_title": task.title,
            "category": task.category,
            "date": entry["started_at"][:10],
            "started_at": entry["started_at"],
            "ended_at": entry["ended_at"],
            "seconds": seconds,
            "hours": round(seconds / 3600, 2),
            "running": running,
        })

    return rows


def _prepare_output(output_path):
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def export_time_csv(rows, output_path):
    """Write time-entry rows as CSV, returning the path."""
    path = _prepare_output(output_path)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            csv_row = dict(row)
            csv_row["ended_at"] = csv_row["ended_at"] or ""
            csv_row["running"] = "yes" if csv_row["running"] else "no"
            writer.writerow(csv_row)
    return str(path)


def export_time_json(rows, output_path):
    """Write time-entry rows as JSON, returning the path."""
    path = _prepare_output(output_path)
    with path.open("w", encoding="utf-8") as file:
        json.dump(list(rows), file, indent=2, ensure_ascii=False)
    return str(path)


def export_time_rows(rows, output_path, file_format):
    """Write time-entry rows in CSV or JSON format."""
    file_format = str(file_format).casefold()
    writers = {
        "csv": export_time_csv,
        "json": export_time_json,
    }

    if file_format not in writers:
        raise ValueError(
            f"Unsupported export format: {file_format}. "
            f"Choose from: {', '.join(SUPPORTED_FORMATS)}."
        )

    return writers[file_format](rows, output_path)

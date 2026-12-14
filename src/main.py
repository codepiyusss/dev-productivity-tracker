import argparse
import json
import sqlite3
import sys
from pathlib import Path

from src.backup import (
    backups_to_prune, create_backup, default_backup_dir, format_backup_entry, format_counts,
    describe_database, format_size, list_backups, prune_backups, restore_backup,
    verify_database
)
from src.database import Database
from src.doctor import format_doctor_report, has_failures, run_checks
from src.dependencies import DependencyManager
from src.tasks import TaskManager
from src.analytics import ProductivityAnalytics
from src.recurrence import RULES
from src.reports import ProductivityReports
from src.streaks import StreakTracker, format_streak_summary
from src.task_filters import filter_by_due, filter_tasks
from src.journal import ProductivityJournal
from src.journal_export import SUPPORTED_FORMATS as JOURNAL_FORMATS, export_journal
from src.exporter import export_tasks
from src.goals import PERIODS, GoalTracker, format_progress
from src.housekeeping import describe_purge, find_purgeable, purge_tasks
from src.importer import import_tasks_csv, import_tasks_json
from src.today import build_today_summary, format_today
from src.notes import NoteManager
from src.review import build_review, format_review
from src.search import search_journal, search_tasks
from src.urgency import rank_ready_tasks
from src.timetracking import (
    STALE_AFTER_SECONDS, TimeTracker, format_time_summary
)
from src.time_export import collect_time_rows, export_time_rows
from src.utils import (
    format_duration, normalize_tag, parse_duration, parse_tag_string, pluralize,
    unique_ids, validate_due_date
)
from datetime import date, timedelta


def positive_int(value):
    """argparse type: a whole number of at least 1."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a whole number")

    if number < 1:
        raise argparse.ArgumentTypeError(f"{number} must be at least 1")

    return number


def non_negative_int(value):
    """argparse type: a whole number of at least 0."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a whole number")

    if number < 0:
        raise argparse.ArgumentTypeError(f"{number} cannot be negative")

    return number


def duration_seconds(value):
    """argparse type: '45', '45m', '1h30m' or '1:30', returned as seconds."""
    try:
        return parse_duration(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error))


def valid_date(value):
    """argparse type: a real date, returned as YYYY-MM-DD."""
    try:
        return validate_due_date(value) or ""
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid date '{value}' (use YYYY-MM-DD)"
        )


def json_default(value):
    """Convert model values and dates used by structured CLI output."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


EXAMPLES = """examples:
  python -m src.main add "Write docs" --priority high --due-date 2026-12-01 --tags work
  python -m src.main list --status pending --sort due_date --ascending
  python -m src.main complete 3
  python -m src.main next --count 3
  python -m src.main goal set daily 3
  python -m src.main streak
  python -m src.main --db other.db stats --detailed

Run "python -m src.main <command> --help" for details on one command."""


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m src.main",
        description="Dev Productivity Tracker",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        help="Use a different database file (must come before the command)"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    # Task commands
    add = commands.add_parser("add", help="Create a task")
    add.add_argument("title")
    add.add_argument("--priority", choices=["low", "medium", "high"], default="medium")
    add.add_argument("--category", default="general")
    add.add_argument("--description", default="")
    add.add_argument("--due-date", type=valid_date, help="YYYY-MM-DD")
    add.add_argument("--tags", help="Comma-separated tags, e.g. work,urgent")
    add.add_argument(
        "--repeat", choices=RULES,
        help="Repeat the task after it is completed (needs --due-date)"
    )

    list_parser = commands.add_parser("list", help="List and filter tasks")
    list_parser.add_argument("--search")
    list_parser.add_argument("--priority", choices=["low", "medium", "high"])
    list_parser.add_argument("--category")
    list_parser.add_argument("--status", choices=["pending", "completed"])
    list_parser.add_argument(
        "--tag",
        action="append",
        help="Only show tasks with this tag (repeat to require several)"
    )
    readiness = list_parser.add_mutually_exclusive_group()
    readiness.add_argument(
        "--ready", action="store_true",
        help="Only pending tasks with nothing unfinished blocking them"
    )
    readiness.add_argument(
        "--blocked", action="store_true",
        help="Only pending tasks waiting on unfinished tasks"
    )
    due_filter = list_parser.add_mutually_exclusive_group()
    due_filter.add_argument(
        "--overdue", action="store_true", help="Only pending tasks past their due date"
    )
    due_filter.add_argument(
        "--due-today", action="store_true", help="Only pending tasks due today"
    )
    due_filter.add_argument(
        "--due-within", type=non_negative_int, metavar="DAYS",
        help="Only pending tasks due from today up to DAYS days ahead"
    )
    due_filter.add_argument(
        "--no-due-date", action="store_true", help="Only pending tasks with no due date"
    )
    list_parser.add_argument(
        "--sort",
        choices=["title", "priority", "category", "created_at", "due_date", "urgency"],
        default="created_at"
    )
    list_parser.add_argument("--ascending", action="store_true")
    list_parser.add_argument(
        "--json", action="store_true", help="Print matching tasks as JSON"
    )

    export = commands.add_parser("export", help="Export tasks to CSV or JSON")
    export.add_argument("--format", choices=["csv", "json"], default="csv")
    export.add_argument("--output", help="Output file (default: tasks_export.<format>)")
    export.add_argument("--status", choices=["pending", "completed"])
    export.add_argument("--priority", choices=["low", "medium", "high"])
    export.add_argument("--category")
    export.add_argument("--tag", action="append", help="Only export tasks with this tag")
    export.add_argument(
        "--include-time", action="store_true",
        help="Add a time_spent_seconds column from the time tracker"
    )

    import_parser = commands.add_parser(
        "import", help="Import tasks from a CSV or JSON file"
    )
    import_parser.add_argument("csv_file", metavar="file", help="A .csv or .json file")
    import_parser.add_argument(
        "--format", choices=["csv", "json"],
        help="File format (default: guessed from the file name; .json means JSON)"
    )
    import_parser.add_argument(
        "--dry-run", action="store_true",
        help="Validate the file and show results without saving anything"
    )
    import_parser.add_argument(
        "--allow-duplicates", action="store_true",
        help="Import tasks even if a matching task already exists"
    )
    import_parser.add_argument(
        "--backup", action="store_true",
        help="Save a database backup before importing (ignored with --dry-run)"
    )

    # Tag commands
    tag = commands.add_parser("tag", help="Manage task tags")
    tag_commands = tag.add_subparsers(dest="tag_command", required=True)

    tag_add = tag_commands.add_parser("add", help="Add tags to a task")
    tag_add.add_argument("task_id", type=positive_int)
    tag_add.add_argument("tags", help="Comma-separated tags")

    tag_remove = tag_commands.add_parser("remove", help="Remove tags from a task")
    tag_remove.add_argument("task_id", type=positive_int)
    tag_remove.add_argument("tags", help="Comma-separated tags")

    tag_commands.add_parser("list", help="List all tags with task counts")

    tag_rename = tag_commands.add_parser("rename", help="Rename a tag on every task")
    tag_rename.add_argument("old")
    tag_rename.add_argument("new")

    tag_merge = tag_commands.add_parser(
        "merge", help="Move every task from one tag to another and remove the first"
    )
    tag_merge.add_argument("source")
    tag_merge.add_argument("target")

    tag_delete = tag_commands.add_parser("delete", help="Remove a tag from every task")
    tag_delete.add_argument("tag")
    tag_delete.add_argument("-y", "--yes", action="store_true", help="Delete without asking")

    goal = commands.add_parser("goal", help="Manage daily and weekly goals")
    goal_commands = goal.add_subparsers(dest="goal_command", required=True)

    goal_set = goal_commands.add_parser("set", help="Set a completion target")
    goal_set.add_argument("period", choices=PERIODS)
    goal_set.add_argument("target", type=int, help="Tasks to complete")

    goal_commands.add_parser("show", help="Show progress toward your goals")

    goal_clear = goal_commands.add_parser("clear", help="Remove a goal")
    goal_clear.add_argument("period", choices=PERIODS)

    streak = commands.add_parser("streak", help="Show your completion streaks")
    streak.add_argument(
        "--days", type=int, default=14,
        help="Days of recent activity to display (default: 14)"
    )
    streak.add_argument(
        "--json", action="store_true", help="Print the streak data as JSON"
    )

    timer = commands.add_parser("timer", help="Track time spent on tasks")
    timer_commands = timer.add_subparsers(dest="timer_command", required=True)

    timer_start = timer_commands.add_parser("start", help="Start a timer on a task")
    timer_start.add_argument("task_id", type=positive_int)

    timer_commands.add_parser("stop", help="Stop the running timer")

    timer_log = timer_commands.add_parser(
        "log", help="Record time you did not track with a timer"
    )
    timer_log.add_argument("task_id", type=positive_int)
    timer_log.add_argument(
        "duration", type=duration_seconds,
        help="e.g. 45, 45m, 1h30m or 1:30 (a bare number means minutes)"
    )
    timer_log.add_argument(
        "--date", dest="log_date", type=valid_date,
        help="Day the work happened, YYYY-MM-DD (default: today)"
    )
    timer_commands.add_parser("status", help="Show the running timer")

    timer_delete = timer_commands.add_parser(
        "delete", help="Delete a time entry (IDs are shown by 'timer list')"
    )
    timer_delete.add_argument("entry_id", type=positive_int)
    timer_delete.add_argument(
        "-y", "--yes", action="store_true", help="Delete without asking"
    )

    timer_edit = timer_commands.add_parser(
        "edit", help="Correct the duration of a finished time entry"
    )
    timer_edit.add_argument("entry_id", type=positive_int)
    timer_edit.add_argument(
        "duration", type=duration_seconds,
        help="New duration, e.g. 45m, 1h30m or 1:30"
    )

    timer_summary = timer_commands.add_parser(
        "summary", help="Total time by day, category and task"
    )
    timer_summary.add_argument("--days", type=positive_int, default=7)
    timer_summary.add_argument(
        "--json", action="store_true", help="Print the summary as JSON"
    )

    timer_list = timer_commands.add_parser("list", help="List recorded time entries")
    timer_list.add_argument("--task", dest="task_id", type=positive_int)
    timer_list.add_argument(
        "--days", type=positive_int,
        help="How many days back to show (default: 7 when no date bounds are given)"
    )
    timer_list.add_argument("--from-date", type=valid_date, help="First start date")
    timer_list.add_argument("--to-date", type=valid_date, help="Last start date")

    timer_export = timer_commands.add_parser(
        "export", help="Export tracked time to CSV or JSON"
    )
    timer_export.add_argument("--format", choices=["csv", "json"], default="csv")
    timer_export.add_argument(
        "--output", help="Output file (default: time_export.<format>)"
    )
    timer_export.add_argument("--from-date", type=valid_date, help="First start date")
    timer_export.add_argument("--to-date", type=valid_date, help="Last start date")
    timer_export.add_argument("--task", dest="task_id", type=positive_int)

    backup = commands.add_parser("backup", help="Back up and restore the database")
    backup_commands = backup.add_subparsers(dest="backup_command", required=True)

    backup_create = backup_commands.add_parser("create", help="Save a backup now")
    backup_create.add_argument("--label", help="Short name added to the file name")
    backup_create.add_argument(
        "--dir", dest="backup_dir",
        help="Folder for the backup (default: 'backups' next to the database)"
    )
    backup_create.add_argument(
        "--keep", type=positive_int,
        help="Afterwards, delete older backups so only this many remain"
    )

    backup_list = backup_commands.add_parser("list", help="Show saved backups")
    backup_list.add_argument(
        "--dir", dest="backup_dir", help="Folder to look in (default: next to the database)"
    )

    backup_verify = backup_commands.add_parser(
        "verify", help="Check that a backup file is healthy"
    )
    backup_verify.add_argument("file", help="Path of the backup file")

    backup_restore = backup_commands.add_parser(
        "restore", help="Replace the current database with a backup"
    )
    backup_restore.add_argument("file", help="Path of the backup file")
    backup_restore.add_argument(
        "-y", "--yes", action="store_true", help="Restore without asking"
    )

    backup_prune = backup_commands.add_parser(
        "prune", help="Delete old backups, keeping the newest ones"
    )
    backup_prune.add_argument(
        "--keep", type=positive_int, default=5,
        help="How many recent backups to keep (default: 5)"
    )
    backup_prune.add_argument("--dir", dest="backup_dir")
    backup_prune.add_argument(
        "-y", "--yes", action="store_true", help="Delete without asking"
    )

    depend = commands.add_parser(
        "depend", help="Make a task wait for other tasks"
    )
    depend_commands = depend.add_subparsers(dest="depend_command", required=True)

    depend_add = depend_commands.add_parser(
        "add", help="Task TASK_ID cannot be finished before BLOCKER_ID"
    )
    depend_add.add_argument("task_id", type=positive_int, help="The task that waits")
    depend_add.add_argument(
        "blocker_id", type=positive_int, help="The task that must be done first"
    )

    depend_remove = depend_commands.add_parser(
        "remove", help="Stop TASK_ID waiting for BLOCKER_ID"
    )
    depend_remove.add_argument("task_id", type=positive_int)
    depend_remove.add_argument("blocker_id", type=positive_int)

    depend_list = depend_commands.add_parser(
        "list", help="Show what a task waits for and what waits for it"
    )
    depend_list.add_argument("task_id", type=positive_int)

    today = commands.add_parser(
        "today", help="Your day at a glance: overdue, due today, timer, goals"
    )
    today.add_argument(
        "--json", action="store_true", help="Print the dashboard as JSON"
    )

    next_parser = commands.add_parser(
        "next", help="Suggest the most urgent ready tasks"
    )
    next_parser.add_argument(
        "--count", type=positive_int, default=1,
        help="How many tasks to suggest (default: 1)"
    )

    commands.add_parser(
        "doctor", help="Check the database and installation for problems"
    )

    search = commands.add_parser(
        "search", help="Search tasks and journal entries"
    )
    search.add_argument("query", nargs="+", help="Words to look for (all must match)")
    where = search.add_mutually_exclusive_group()
    where.add_argument("--tasks", action="store_true", help="Search tasks only")
    where.add_argument("--journal", action="store_true", help="Search the journal only")
    search.add_argument(
        "--limit", type=positive_int, default=10,
        help="Most results to show per section (default: 10)"
    )

    purge = commands.add_parser(
        "purge", help="Delete old completed tasks (a backup is saved first)"
    )
    purge.add_argument(
        "--older-than", dest="older_than", type=positive_int, required=True,
        metavar="DAYS", help="Only tasks completed at least this many days ago"
    )
    purge.add_argument(
        "--dry-run", action="store_true", help="Show what would be deleted, then stop"
    )
    purge.add_argument(
        "--include-undated", action="store_true",
        help="Also include completed tasks with no recorded completion date"
    )
    purge.add_argument(
        "--no-backup", action="store_true", help="Skip the automatic backup"
    )
    purge.add_argument("-y", "--yes", action="store_true", help="Delete without asking")

    note = commands.add_parser("note", help="Attach notes to tasks")
    note_commands = note.add_subparsers(dest="note_command", required=True)

    note_add = note_commands.add_parser("add", help="Add a note to a task")
    note_add.add_argument("task_id", type=positive_int)
    note_add.add_argument("text", nargs="+", help="The note (quotes are optional)")

    note_list = note_commands.add_parser("list", help="Show a task's notes")
    note_list.add_argument("task_id", type=positive_int)

    note_delete = note_commands.add_parser("delete", help="Delete a note by its number")
    note_delete.add_argument("note_id", type=positive_int)
    note_delete.add_argument("-y", "--yes", action="store_true", help="Delete without asking")

    review = commands.add_parser(
        "review", help="Look back over the last few days (default: 7)"
    )
    review.add_argument(
        "--days", type=positive_int, default=7,
        help="How many days to cover, ending today (default: 7)"
    )

    stats = commands.add_parser("stats", help="Show productivity statistics")
    stats.add_argument(
        "--detailed", action="store_true",
        help="Show the full breakdown with tags, deadlines and insights"
    )
    stats.add_argument(
        "--json", action="store_true",
        help="Print all statistics as JSON"
    )

    complete = commands.add_parser("complete", help="Complete a task")
    complete.add_argument("task_ids", type=positive_int, nargs="+", metavar="task_id")
    complete.add_argument(
        "--force", action="store_true",
        help="Complete the task even if it is waiting on unfinished tasks"
    )

    show = commands.add_parser("show", help="Show all details of one task")
    show.add_argument("task_id", type=positive_int)
    show.add_argument(
        "--json", action="store_true", help="Print task details as JSON"
    )

    reopen = commands.add_parser("reopen", help="Move a completed task back to pending")
    reopen.add_argument("task_ids", type=positive_int, nargs="+", metavar="task_id")

    edit = commands.add_parser("edit", help="Change fields of an existing task")
    edit.add_argument("task_id", type=positive_int)
    edit.add_argument("--title")
    edit.add_argument("--description")
    edit.add_argument("--priority", choices=["low", "medium", "high"])
    edit.add_argument("--category")
    repeat = edit.add_mutually_exclusive_group()
    repeat.add_argument("--repeat", choices=RULES, help="Make the task repeat")
    repeat.add_argument(
        "--no-repeat", action="store_true", help="Stop the task repeating"
    )
    due = edit.add_mutually_exclusive_group()
    due.add_argument("--due-date", type=valid_date, help="YYYY-MM-DD")
    due.add_argument(
        "--clear-due-date", action="store_true", help="Remove the due date"
    )

    delete = commands.add_parser("delete", help="Delete a task")
    delete.add_argument("task_ids", type=positive_int, nargs="+", metavar="task_id")
    delete.add_argument(
        "-y", "--yes", action="store_true",
        help="Delete without asking for confirmation"
    )

    report = commands.add_parser("report", help="Export productivity report")
    report.add_argument("--output", default="productivity_report.txt")

    # Journal commands
    journal = commands.add_parser("journal", help="Manage daily journal")
    journal_commands = journal.add_subparsers(
        dest="journal_command",
        required=True
    )

    journal_add = journal_commands.add_parser("add", help="Create journal entry")
    journal_add.add_argument(
        "--date", dest="entry_date", type=valid_date, help="YYYY-MM-DD (default: today)"
    )
    journal_add.add_argument("--achievements", default="")
    journal_add.add_argument("--challenges", default="")
    journal_add.add_argument("--next-steps", default="")

    journal_show = journal_commands.add_parser("show", help="View journal entry")
    journal_show.add_argument("entry_date", type=valid_date)

    journal_list = journal_commands.add_parser("list", help="List journal entries")
    journal_list.add_argument("--limit", type=positive_int, default=7)
    journal_list.add_argument("--search")
    journal_list.add_argument("--from-date", type=valid_date)
    journal_list.add_argument("--to-date", type=valid_date)

    journal_update = journal_commands.add_parser("update", help="Update journal entry")
    journal_update.add_argument("entry_date", type=valid_date)
    journal_update.add_argument("--achievements")
    journal_update.add_argument("--challenges")
    journal_update.add_argument("--next-steps")

    journal_delete = journal_commands.add_parser("delete", help="Delete journal entry")
    journal_delete.add_argument("entry_date", type=valid_date)

    journal_export = journal_commands.add_parser(
        "export", help="Export journal entries to Markdown, JSON or CSV"
    )
    journal_export.add_argument("--format", choices=JOURNAL_FORMATS, default="md")
    journal_export.add_argument(
        "--output", help="Output file (default: journal_export.<format>)"
    )
    journal_export.add_argument("--from-date", type=valid_date, help="First day to include")
    journal_export.add_argument("--to-date", type=valid_date, help="Last day to include")
    reminders = commands.add_parser(
        "reminders",
        help="Show overdue tasks and upcoming due dates"
    )
    reminders.add_argument(
        "--days",
        type=non_negative_int,
        default=7,
        help="Show tasks due within the next N days"
    )
    return parser


def is_overdue(due_date, today=None):
    """True if the due date is before today. Unreadable dates are not overdue."""
    try:
        return date.fromisoformat(str(due_date)) < (today or date.today())
    except ValueError:
        return False


def format_task_line(task, today=None, blocked_by=None):
    status = "Done" if task.completed else "Pending"
    line = (
        f"[{task.task_id}] {task.title} | "
        f"{task.priority} | {task.category} | {status}"
    )

    if task.due_date:
        line += f" | due {task.due_date}"

        if not task.completed and is_overdue(task.due_date, today):
            line += " (OVERDUE)"

    if task.recurrence:
        line += f" | repeats {task.recurrence}"

    if blocked_by and not task.completed:
        line += " | BLOCKED by " + ",".join(str(number) for number in blocked_by)

    if task.tags:
        line += " | " + " ".join(f"#{tag}" for tag in task.tags)

    return line


def handle_export(manager, args):
    try:
        tasks = filter_tasks(
            manager.get_all_tasks(),
            priority=args.priority,
            category=args.category,
            status=args.status,
            tags=args.tag
        )
        output = args.output or f"tasks_export.{args.format}"
        time_totals = (
            TimeTracker(manager.database).totals_by_task()
            if args.include_time else None
        )
        path = export_tasks(tasks, output, args.format, time_totals)
    except (ValueError, OSError) as error:
        print(f"Could not export tasks: {error}")
        return

    print(f"Exported {pluralize(len(tasks), 'task')} to: {path}")


def detect_import_format(path, explicit=None):
    """'json' for .json files (or when asked), otherwise 'csv'."""
    if explicit:
        return explicit

    return "json" if str(path).casefold().endswith(".json") else "csv"


def handle_import(manager, args):
    if args.backup and not args.dry_run:
        try:
            info = create_backup(manager.database.db_path, label="before-import")
        except ValueError as error:
            print(f"Backup failed, so nothing was imported: {error}")
            return 1
        print(f"Backup saved before import: {info['path']}")

    try:
        importer = (
            import_tasks_json
            if detect_import_format(args.csv_file, args.format) == "json"
            else import_tasks_csv
        )
        result = importer(
            args.csv_file,
            manager,
            dry_run=args.dry_run,
            allow_duplicates=args.allow_duplicates
        )
    except (ValueError, OSError, UnicodeDecodeError) as error:
        print(f"Could not import tasks: {error}")
        return 1

    prefix = "[Dry run] Would import" if args.dry_run else "Imported"
    print(f"{prefix} {pluralize(result.imported, 'task')}.")

    if result.duplicates:
        print(f"Skipped {pluralize(result.duplicates, 'duplicate task')}.")

    if result.failed:
        print(f"Skipped {pluralize(result.failed, 'invalid row')}:")
        for message in result.errors[:10]:
            print(f"  {message}")
        if len(result.errors) > 10:
            print(f"  ...and {len(result.errors) - 10} more.")


def handle_goal(manager, args):
    tracker = GoalTracker(manager.database)

    try:
        if args.goal_command == "set":
            tracker.set_goal(args.period, args.target)
            print(f"{args.period.title()} goal set to {pluralize(args.target, 'task')}.")

        elif args.goal_command == "clear":
            removed = tracker.clear_goal(args.period)
            print(
                f"{args.period.title()} goal removed." if removed
                else f"No {args.period} goal was set."
            )

        else:
            progress = tracker.get_all_progress()

            if not progress:
                print("No goals set. Try: goal set daily 3")
                return

            for item in progress:
                print(format_progress(item))

    except ValueError as error:
        print(error)


def describe_streak(manager):
    """One-line streak status shown after completing a task."""
    length = StreakTracker(manager.database).current_streak()["length"]

    if length <= 1:
        return "Streak: 1 day. Keep it going tomorrow!"

    return f"Streak: {length} days. Keep it going!"


def handle_edit(manager, args):
    changes = {
        "title": args.title,
        "description": args.description,
        "priority": args.priority,
        "category": args.category,
        "due_date": args.due_date,
        "recurrence": args.repeat,
    }
    changes = {key: value for key, value in changes.items() if value is not None}

    if args.no_repeat:
        changes["recurrence"] = None

    if args.clear_due_date:
        changes["due_date"] = None

    if not changes:
        print("Nothing to change. Use --title, --description, --priority, "
              "--category, --due-date, --clear-due-date, --repeat or --no-repeat.")
        return 1

    if "category" in changes and not changes["category"].strip():
        print("Category cannot be empty.")
        return 1

    try:
        task = manager.update_task(args.task_id, **changes)
    except ValueError as error:
        print(f"Could not update task: {error}")
        return 1

    if task is None:
        print("Task not found.")
        return 1

    print(f"Task {task.task_id} updated.")
    print(format_task_line(task))
    return 0


def format_task_details(
    task, tracked_seconds=0, timer_running=False, waits_for=None, needed_by=None,
    notes=None
):
    """Multi-line view of a single task."""
    if task.completed:
        status = f"Completed ({task.completed_at})" if task.completed_at else "Completed"
    else:
        status = "Pending"

    lines = [
        f"Task {task.task_id}: {task.title}",
        f"  Status:      {status}",
        f"  Priority:    {task.priority}",
        f"  Category:    {task.category}",
        f"  Due date:    {task.due_date or 'none'}",
        f"  Repeats:     {task.recurrence or 'no'}",
        f"  Tags:        {' '.join('#' + tag for tag in task.tags) or 'none'}",
        f"  Created:     {task.created_at}",
        f"  Description: {task.description or 'none'}",
    ]

    def short_list(others):
        return ", ".join(f"[{other.task_id}] {other.title}" for other in others)

    if waits_for:
        lines.insert(len(lines) - 1, f"  Waits for:   {short_list(waits_for)}")

    if needed_by:
        lines.insert(len(lines) - 1, f"  Needed by:   {short_list(needed_by)}")

    if tracked_seconds or timer_running:
        tracked = format_duration(tracked_seconds)
        lines.insert(len(lines) - 1, f"  Time spent:  {tracked}" + (" (timer running)" if timer_running else ""))

    if notes:
        lines.append(f"  Notes ({len(notes)}):")
        for note in notes:
            lines.extend("  " + line for line in format_note(note).splitlines())

    return "\n".join(lines)


def handle_show(manager, args):
    task = manager.get_task(args.task_id)

    if task is None:
        print("Task not found.")
        return 1

    tracker = TimeTracker(manager.database)
    dependencies = DependencyManager(manager.database)
    running = manager.database.get_running_entry()
    tracked_seconds = tracker.total_seconds(task.task_id)
    timer_running = bool(running and running["task_id"] == task.task_id)
    blockers = dependencies.get_blockers(task.task_id)
    dependents = dependencies.get_dependents(task.task_id)
    notes = NoteManager(manager.database).list(task.task_id)

    if args.json:
        details = task.to_dict()
        details.update({
            "time_spent_seconds": tracked_seconds,
            "timer_running": timer_running,
            "waits_for": [item.to_dict() for item in blockers],
            "needed_by": [item.to_dict() for item in dependents],
            "notes": notes,
        })
        print(json.dumps(details, indent=2, ensure_ascii=False))
        return 0

    print(format_task_details(
        task,
        tracked_seconds=tracked_seconds,
        timer_running=timer_running,
        waits_for=blockers,
        needed_by=dependents,
        notes=notes,
    ))
    return 0


def confirm(question):
    """Ask a yes/no question; anything but yes (or no input) means no."""
    try:
        answer = input(f"{question} [y/N]: ")
    except EOFError:
        return False

    return answer.strip().casefold() in {"y", "yes"}


def handle_delete(manager, args):
    task_ids = unique_ids(args.task_ids)
    tasks = []
    missing = []

    for task_id in task_ids:
        task = manager.get_task(task_id)
        if task is None:
            missing.append(task_id)
            if len(task_ids) == 1:
                print("Task not found.")
            else:
                print(f"Task {task_id} not found.")
        else:
            tasks.append(task)

    if not tasks:
        return 1

    if len(tasks) == 1:
        question = (
            f"Delete task {tasks[0].task_id} '{tasks[0].title}'? "
            "This cannot be undone."
        )
    else:
        print(f"About to delete {len(tasks)} tasks:")
        for task in tasks:
            print(f"  [{task.task_id}] {task.title}")
        question = f"Delete these {len(tasks)} tasks? This cannot be undone."

    if not args.yes and not confirm(question):
        print("Cancelled. Nothing was deleted.")
        return 1 if missing else 0

    for task in tasks:
        manager.delete_task(task.task_id)

    if len(tasks) == 1:
        print("Task deleted.")
    else:
        print(f"Deleted {len(tasks)} tasks.")
    return 1 if missing else 0


def handle_reopen(manager, args):
    task_ids = unique_ids(args.task_ids)
    failed = False

    for task_id in task_ids:
        task = manager.get_task(task_id)
        if task is None:
            print(
                "Task not found." if len(task_ids) == 1
                else f"Task {task_id} not found."
            )
            failed = True
        elif not task.completed:
            print(f"Task {task.task_id} is already pending.")
        else:
            manager.reopen_task(task_id)
            print(f"Task {task.task_id} reopened.")

    return 1 if failed else 0


def handle_complete(manager, args, task_id, show_summary=True):
    blockers = DependencyManager(manager.database).get_blockers(task_id)
    task_to_complete = manager.get_task(task_id)

    if (
        blockers and not args.force
        and task_to_complete is not None and not task_to_complete.completed
    ):
        print(f"Task {task_id} is waiting on unfinished tasks:")
        for blocker in blockers:
            print(f"  [{blocker.task_id}] {blocker.title}")
        print("Finish those first, or use --force to complete it anyway.")
        return 1

    stopped = None
    running = manager.database.get_running_entry()
    if running and running["task_id"] == task_id:
        stopped = TimeTracker(manager.database).stop()

    done, following = manager.complete_with_recurrence(task_id)

    if not done:
        print("Task not found.")
        return 1

    print("Task completed.")
    if following:
        print(
            f"Next occurrence created: [{following.task_id}] "
            f"{following.title} (due {following.due_date})"
        )
    if stopped:
        print(f"Timer stopped automatically ({format_duration(stopped['seconds'])}).")
    freed = DependencyManager(manager.database).get_newly_ready(task_id)
    if freed:
        print("Now ready to start:")
        for freed_task in freed:
            print(f"  [{freed_task.task_id}] {freed_task.title}")
    if show_summary:
        for item in GoalTracker(manager.database).get_all_progress():
            print(format_progress(item))
        print(describe_streak(manager))
    return 0


def handle_complete_many(manager, args):
    task_ids = unique_ids(args.task_ids)
    failed = False

    for index, task_id in enumerate(task_ids):
        if len(task_ids) > 1:
            print(f"== Task {task_id} ==")
        result = handle_complete(
            manager, args, task_id, show_summary=index == len(task_ids) - 1
        )
        failed = failed or result != 0

    return 1 if failed else 0


def format_time_entry(entry):
    """One line: '#4 2026-11-10 09:00-09:45 | 45m | task 1: Write docs'."""
    start = entry["started_at"]
    end = entry["ended_at"][11:16] if entry["ended_at"] else "now"
    suffix = " (running)" if not entry["ended_at"] else ""

    return (
        f"#{entry['entry_id']} {start[:10]} {start[11:16]}-{end} | "
        f"{format_duration(entry['seconds'])} | "
        f"task {entry['task_id']}: {entry['title']}{suffix}"
    )


def format_dependencies(task, blockers, dependents):
    """Text showing both directions of a task's dependencies."""
    def line(other):
        status = "done" if other.completed else "pending"
        return f"  [{other.task_id}] {other.title} ({status})"

    lines = [f"Task {task.task_id}: {task.title}"]

    if not blockers and not dependents:
        lines.append("  No dependencies.")
        return "\n".join(lines)

    if blockers:
        lines.append("Waits for:")
        lines.extend(line(other) for other in blockers)

    if dependents:
        lines.append("Is needed by:")
        lines.extend(line(other) for other in dependents)

    return "\n".join(lines)


def format_note(note):
    """'  #3 2026-11-10 09:30  text', with later lines indented to match."""
    stamp = note["created_at"][:16].replace("T", " ")
    first, *rest = note["text"].splitlines() or [""]
    prefix = f"  #{note['note_id']} {stamp}  "
    lines = [prefix + first]
    lines.extend(" " * len(prefix) + line for line in rest)

    return "\n".join(lines)


def handle_note(manager, args):
    notes = NoteManager(manager.database)

    try:
        if args.note_command == "add":
            note = notes.add(args.task_id, " ".join(args.text))
            task = manager.get_task(args.task_id)
            print(f"Note #{note['note_id']} added to task {task.task_id}: {task.title}")

        elif args.note_command == "list":
            task = manager.get_task(args.task_id)

            if task is None:
                print("Task not found.")
                return 1

            found = notes.list(args.task_id)
            if not found:
                print(f"Task {task.task_id} ({task.title}) has no notes.")
                return 0

            print(f"Notes for task {task.task_id}: {task.title}")
            for note in found:
                print(format_note(note))

        elif args.note_command == "delete":
            note = manager.database.get_note(args.note_id)

            if note is None:
                print(f"Note {args.note_id} not found.")
                return 1

            if not args.yes and not confirm(f"Delete note #{note['note_id']}?"):
                print("Cancelled. Nothing was deleted.")
                return 0

            notes.delete(args.note_id)
            print(f"Note #{args.note_id} deleted.")
    except ValueError as error:
        print(error)
        return 1

    return 0


def handle_purge(manager, args):
    database = manager.database
    tasks = find_purgeable(
        database, args.older_than, include_undated=args.include_undated
    )

    if not tasks:
        print(f"Nothing to purge: no completed tasks finished {args.older_than}+ days ago.")
        return 0

    summary = describe_purge(database, tasks)
    print(f"{pluralize(len(tasks), 'completed task')} finished {args.older_than}+ days ago would be deleted:")
    for task in tasks[:10]:
        when = task.completed_at[:10] if task.completed_at else "unknown date"
        print(f"  [{task.task_id}] {task.title} (completed {when})")
    if len(tasks) > 10:
        print(f"  ...and {len(tasks) - 10} more.")
    print(
        "This also removes "
        f"{pluralize(summary['time_entries'], 'time entry', 'time entries')} and "
        f"{pluralize(summary['dependency_links'], 'dependency link')}."
    )

    if args.dry_run:
        print("Dry run: nothing was deleted.")
        return 0

    if not args.yes and not confirm("Permanently delete these tasks?"):
        print("Cancelled. Nothing was deleted.")
        return 0

    if not args.no_backup:
        try:
            info = create_backup(database.db_path, label="before-purge")
        except ValueError as error:
            print(f"Backup failed, so nothing was deleted: {error}")
            return 1
        print(f"Backup saved: {info['path']}")

    purge_tasks(database, tasks)
    print(f"Deleted {pluralize(len(tasks), 'task')}.")
    return 0


def handle_search(manager, args):
    query = " ".join(args.query)
    search_everything = not (args.tasks or args.journal)

    try:
        task_hits = (
            search_tasks(manager.get_all_tasks(), query)
            if search_everything or args.tasks else []
        )
        journal_hits = (
            search_journal(
                ProductivityJournal(manager.database.db_path).get_all_entries(),
                query
            )
            if search_everything or args.journal else []
        )
    except ValueError as error:
        print(error)
        return 1

    if not task_hits and not journal_hits:
        print(f'No matches for "{query}".')
        return 0

    if task_hits:
        print(f"Tasks ({len(task_hits)}):")
        for hit in task_hits[:args.limit]:
            print(f"  {format_task_line(hit['task'])}  (matched: {', '.join(hit['fields'])})")
        if len(task_hits) > args.limit:
            print(f"  ...and {len(task_hits) - args.limit} more. Use --limit to see more.")

    if journal_hits:
        if task_hits:
            print()
        print(f"Journal ({len(journal_hits)}):")
        for hit in journal_hits[:args.limit]:
            print(f"  {hit['entry']['entry_date']}  {hit['snippet']}  ({hit['fields'][0]})")
        if len(journal_hits) > args.limit:
            print(f"  ...and {len(journal_hits) - args.limit} more. Use --limit to see more.")

    return 0


def handle_depend(manager, args):
    dependencies = DependencyManager(manager.database)

    try:
        if args.depend_command == "add":
            dependencies.add(args.task_id, args.blocker_id)
            task = manager.get_task(args.task_id)
            blocker = manager.get_task(args.blocker_id)
            print(
                f"Task {task.task_id} ({task.title}) now waits for "
                f"task {blocker.task_id} ({blocker.title})."
            )

        elif args.depend_command == "list":
            task = manager.get_task(args.task_id)

            if task is None:
                print("Task not found.")
                return 1

            print(format_dependencies(
                task,
                dependencies.get_blockers(task.task_id, pending_only=False),
                dependencies.get_dependents(task.task_id, pending_only=False),
            ))

        elif args.depend_command == "remove":
            dependencies.remove(args.task_id, args.blocker_id)
            print(
                f"Task {args.task_id} no longer waits for task {args.blocker_id}."
            )
    except ValueError as error:
        print(error)
        return 1

    return 0


def handle_backup(manager, args):
    db_path = manager.database.db_path

    try:
        if args.backup_command == "create":
            info = create_backup(db_path, args.backup_dir, label=args.label)
            print(f"Backup created: {info['path']}")
            print(
                f"Contents: {format_counts(info['counts'])} "
                f"({format_size(info['size_bytes'])})"
            )

            if args.keep:
                folder = Path(info["path"]).parent
                removed = prune_backups(folder, args.keep)
                if removed:
                    print(f"Removed {pluralize(len(removed), 'old backup')}; keeping the newest {args.keep}.")

        elif args.backup_command == "list":
            folder = args.backup_dir or default_backup_dir(db_path)
            backups = list_backups(folder)

            if not backups:
                print(f"No backups found in {folder}")
                return 0

            print(f"Backups in {folder} (newest first):")
            for entry in backups:
                print(f"  {format_backup_entry(entry)}")
        elif args.backup_command == "restore":
            problems = verify_database(args.file)
            if problems:
                print(f"Cannot restore {args.file}:")
                for problem in problems:
                    print(f"  - {problem}")
                return 1

            incoming = describe_database(args.file)["counts"]
            current = (
                describe_database(db_path)["counts"]
                if Path(db_path).is_file() else None
            )

            print(f"Backup:  {format_counts(incoming)}")
            print(f"Current: {format_counts(current) if current else 'no database yet'}")
            print("A safety copy of the current database is saved first.")

            if not args.yes and not confirm(
                "Replace the current database with this backup?"
            ):
                print("Cancelled. Nothing was changed.")
                return 0

            result = restore_backup(args.file, db_path)
            print(f"Restored: {format_counts(result['counts'])}")
            if result["safety_backup"]:
                note = "" if result["safety_verified"] else " (current database was damaged; copied as-is)"
                print(f"Previous data saved to: {result['safety_backup']}{note}")

        elif args.backup_command == "prune":
            folder = args.backup_dir or default_backup_dir(db_path)
            doomed = backups_to_prune(folder, args.keep)

            if not doomed:
                print(f"Nothing to delete. {args.keep} or fewer backups in {folder}.")
                return 0

            print(f"Would delete {pluralize(len(doomed), 'old backup')}, keeping the newest {args.keep}:")
            for entry in doomed:
                print(f"  {entry['name']}")

            if not args.yes and not confirm("Delete these backups?"):
                print("Cancelled. Nothing was deleted.")
                return 0

            removed = prune_backups(folder, args.keep)
            print(f"Deleted {pluralize(len(removed), 'backup')}. Safety copies are never deleted.")

        elif args.backup_command == "verify":
            problems = verify_database(args.file)

            if problems:
                print(f"Problems found in {args.file}:")
                for problem in problems:
                    print(f"  - {problem}")
                return 1

            info = describe_database(args.file)
            print(f"OK: {args.file}")
            print(
                f"Contents: {format_counts(info['counts'])} "
                f"({format_size(info['size_bytes'])})"
            )
    except ValueError as error:
        print(f"Backup failed: {error}")
        return 1

    return 0


def handle_timer(manager, args):
    tracker = TimeTracker(manager.database)

    try:
        if args.timer_command == "start":
            entry = tracker.start(args.task_id)
            task = manager.get_task(entry["task_id"])
            print(f"Timer started on task {task.task_id}: {task.title}")

        elif args.timer_command == "stop":
            entry = tracker.stop()
            task = manager.get_task(entry["task_id"])
            total = tracker.total_seconds(entry["task_id"])
            print(
                f"Stopped timer on task {task.task_id}: {task.title}\n"
                f"Time: {format_duration(entry['seconds'])} | "
                f"Total on this task: {format_duration(total)}"
            )

        elif args.timer_command == "log":
            day = date.fromisoformat(args.log_date) if args.log_date else None
            tracker.log_manual(args.task_id, args.duration, day=day)
            task = manager.get_task(args.task_id)
            total = tracker.total_seconds(args.task_id)
            print(
                f"Logged {format_duration(args.duration)} on task "
                f"{task.task_id}: {task.title}\n"
                f"Total on this task: {format_duration(total)}"
            )

        elif args.timer_command == "delete":
            entry = manager.database.get_time_entry(args.entry_id)

            if entry is None:
                print(f"Time entry {args.entry_id} not found.")
                return 1

            if not args.yes and not confirm(
                f"Delete time entry {args.entry_id}? This cannot be undone."
            ):
                print("Cancelled. Nothing was deleted.")
                return 0

            manager.database.delete_time_entry(args.entry_id)
            print(f"Time entry {args.entry_id} deleted.")

        elif args.timer_command == "edit":
            entry = tracker.update_entry_duration(args.entry_id, args.duration)
            print(
                f"Time entry {args.entry_id} updated to "
                f"{format_duration(entry['seconds'])}."
            )

        elif args.timer_command == "summary":
            summary = tracker.get_summary(days=args.days)

            if args.json:
                print(json.dumps(summary, indent=2))
            else:
                print(format_time_summary(summary))

        elif args.timer_command == "list":
            days = args.days
            if days is None and not args.from_date and not args.to_date:
                days = 7
            from_day = date.fromisoformat(args.from_date) if args.from_date else None
            to_day = date.fromisoformat(args.to_date) if args.to_date else None
            entries = tracker.list_entries(
                args.task_id, days, from_date=from_day, to_date=to_day
            )

            if not entries:
                if args.from_date or args.to_date:
                    print("No time entries match the requested filters.")
                else:
                    print(f"No time entries in the last {pluralize(days, 'day')}.")
                return 0

            for entry in entries:
                print(format_time_entry(entry))

        elif args.timer_command == "export":
            rows = collect_time_rows(
                manager.database,
                from_date=args.from_date,
                to_date=args.to_date,
                task_id=args.task_id,
            )
            output = args.output or f"time_export.{args.format}"
            path = export_time_rows(rows, output, args.format)
            hours = round(sum(row["seconds"] for row in rows) / 3600, 2)
            print(
                f"Exported {pluralize(len(rows), 'time entry', 'time entries')} "
                f"({hours:g} hours) to: {path}"
            )

        elif args.timer_command == "status":
            status = tracker.status()

            if status is None:
                print("No timer is running.")
                return 0

            print(
                f"Timer running on task {status['task_id']}: {status['title']} "
                f"({format_duration(status['seconds'])})"
            )
            if status["stale"]:
                print(
                    f"Warning: this timer has been running for over "
                    f"{STALE_AFTER_SECONDS // 3600} hours. "
                    "Use 'timer stop' if you forgot it."
                )

    except ValueError as error:
        print(error)
        return 1

    return 0


def handle_streak(manager, args):
    try:
        summary = StreakTracker(manager.database).get_summary(days=args.days)
    except ValueError as error:
        print(error)
        return

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(format_streak_summary(summary))


def handle_tags(manager, args):
    if args.tag_command == "list":
        counts = manager.get_all_tags()

        if not counts:
            print("No tags found.")
            return 0

        for name, total in counts.items():
            print(f"#{name} ({total})")
        return 0

    if args.tag_command in ("rename", "merge", "delete"):
        return handle_tag_management(manager, args)

    try:
        tags = parse_tag_string(args.tags)

        if not tags:
            print("Provide at least one tag.")
            return 1

        if args.tag_command == "add":
            task = manager.add_tags(args.task_id, tags)
        else:
            task = manager.remove_tags(args.task_id, tags)
    except ValueError as error:
        print(error)
        return 1

    if task is None:
        print("Task not found.")
        return 1

    shown = " ".join(f"#{tag}" for tag in task.tags) or "none"
    print(f"Tags for task {task.task_id}: {shown}")
    return 0


def handle_tag_management(manager, args):
    try:
        if args.tag_command == "rename":
            changed = manager.rename_tag(args.old, args.new)
            print(f"Renamed #{normalize_tag(args.old)} to #{normalize_tag(args.new)} "
                  f"on {pluralize(changed, 'task')}.")

        elif args.tag_command == "merge":
            moved = manager.merge_tags(args.source, args.target)
            print(f"Merged #{normalize_tag(args.source)} into #{normalize_tag(args.target)} "
                  f"({pluralize(moved, 'task')}).")

        else:
            tag = normalize_tag(args.tag)
            total = manager.get_all_tags().get(tag)

            if total is None:
                print(f"Tag '{tag}' not found.")
                return 1

            if not args.yes and not confirm(
                f"Remove #{tag} from {pluralize(total, 'task')}?"
            ):
                print("Cancelled. Nothing was changed.")
                return 0

            manager.delete_tag(tag)
            print(f"Removed #{tag} from {pluralize(total, 'task')}.")
    except ValueError as error:
        print(error)
        return 1

    return 0


def display_journal_entry(entry):
    print(f"\nDate: {entry['entry_date']}")
    print(f"Achievements: {entry['achievements'] or 'None'}")
    print(f"Challenges: {entry['challenges'] or 'None'}")
    print(f"Next steps: {entry['next_steps'] or 'None'}")
    print(f"Last updated: {entry['updated_at']}")


def handle_journal(args):
    db_path = getattr(args, "db", None)
    journal = ProductivityJournal(db_path) if db_path else ProductivityJournal()

    if args.journal_command == "add":
        try:
            entry = journal.add_entry(
                achievements=args.achievements,
                challenges=args.challenges,
                next_steps=args.next_steps,
                entry_date=args.entry_date
            )
            print(f"Journal entry created for {entry['entry_date']}.")
        except (ValueError, sqlite3.IntegrityError) as error:
            print(f"Could not create journal entry: {error}")

    elif args.journal_command == "show":
        entry = journal.get_entry(args.entry_date)

        if entry:
            display_journal_entry(entry)
        else:
            print("Journal entry not found.")

    elif args.journal_command == "list":
        try:
            entries = journal.get_all_entries(
                limit=args.limit,
                keyword=args.search,
                start_date=args.from_date,
                end_date=args.to_date
            )

            if not entries:
                print("No journal entries found.")
                return

            for entry in entries:
                print(
                    f"{entry['entry_date']} | "
                    f"Achievements: {entry['achievements'][:50] or 'None'}"
                )
        except ValueError as error:
            print(error)

    elif args.journal_command == "update":
        try:
            updated = journal.update_entry(
                entry_date=args.entry_date,
                achievements=args.achievements,
                challenges=args.challenges,
                next_steps=args.next_steps
            )
            print("Journal entry updated." if updated else "Journal entry not found.")
        except ValueError as error:
            print(error)

    elif args.journal_command == "delete":
        deleted = journal.delete_entry(args.entry_date)
        print("Journal entry deleted." if deleted else "Journal entry not found.")

    elif args.journal_command == "export":
        if args.from_date and args.to_date and args.from_date > args.to_date:
            print("The start date must not be after the end date.")
            return 1

        entries = journal.get_all_entries(
            start_date=args.from_date or None, end_date=args.to_date or None
        )
        output = args.output or f"journal_export.{args.format}"
        path = export_journal(entries, output, args.format)
        count = pluralize(len(entries), "entry", "entries")
        print(f"Exported {count} to: {path}")

    return 0

def show_reminders(manager, days=7):
    if days < 0:
        print("Days cannot be negative.")
        return

    today = date.today()
    deadline = today + timedelta(days=days)

    overdue = []
    upcoming = []

    for task in manager.get_all_tasks():
        if task.completed or not task.due_date:
            continue

        try:
            due_date = date.fromisoformat(str(task.due_date))
        except ValueError:
            continue

        if due_date < today:
            overdue.append((task, due_date))
        elif due_date <= deadline:
            upcoming.append((task, due_date))

    print("\n=== OVERDUE TASKS ===")

    if overdue:
        for task, due_date in sorted(overdue, key=lambda item: item[1]):
            print(f"[{task.task_id}] {task.title} | Due: {due_date}")
    else:
        print("No overdue tasks.")

    print(f"\n=== DUE WITHIN {days} DAYS ===")

    if upcoming:
        for task, due_date in sorted(upcoming, key=lambda item: item[1]):
            print(f"[{task.task_id}] {task.title} | Due: {due_date}")
    else:
        print("No upcoming tasks.")


def handle_next(manager, count):
    ranked = rank_ready_tasks(manager.database)
    if not ranked:
        print("Nothing pending. All caught up!")
        return 0

    print(f"Next up ({count}):" if count > 1 else "Next up:")
    for task, _, reason in ranked[:count]:
        print(f"  [{task.task_id}] {task.title} - {reason}")
    return 0


def main(argv=None):
    """Run the CLI and return an exit code (0 = success)."""
    try:
        return _run(argv) or 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except sqlite3.Error as error:
        print(f"Database error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"File error: {error}", file=sys.stderr)
        return 1


def _run(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "journal":
        return handle_journal(args)

    if args.command == "doctor":
        # Runs before the database is opened, so it can examine a damaged
        # or missing file instead of failing on it.
        results = run_checks(args.db or "data/productivity.db")
        print(format_doctor_report(results))
        return 1 if has_failures(results) else 0

    manager = TaskManager(Database(args.db) if args.db else None)
    if args.command == "reminders":
            show_reminders(manager, args.days)
            return
    

    if args.command == "tag":
        return handle_tags(manager, args)

    if args.command == "export":
        handle_export(manager, args)
        return

    if args.command == "import":
        return handle_import(manager, args)

    if args.command == "goal":
        handle_goal(manager, args)
        return

    if args.command == "streak":
        handle_streak(manager, args)
        return

    if args.command == "edit":
        return handle_edit(manager, args)

    if args.command == "timer":
        return handle_timer(manager, args)

    if args.command == "backup":
        return handle_backup(manager, args)

    if args.command == "depend":
        return handle_depend(manager, args)

    if args.command == "today":
        summary = build_today_summary(manager.database)
        if args.json:
            print(json.dumps(summary, indent=2, ensure_ascii=False, default=json_default))
        else:
            print(format_today(summary))
        return 0

    if args.command == "next":
        return handle_next(manager, args.count)

    if args.command == "search":
        return handle_search(manager, args)

    if args.command == "purge":
        return handle_purge(manager, args)

    if args.command == "note":
        return handle_note(manager, args)

    if args.command == "review":
        first_day = date.today() - timedelta(days=args.days - 1)
        entries = ProductivityJournal(manager.database.db_path).get_all_entries(
            start_date=first_day.isoformat(), end_date=date.today().isoformat()
        )
        print(format_review(
            build_review(manager.database, args.days, journal_entries=entries)
        ))
        return 0

    if args.command == "show":
        return handle_show(manager, args)

    if args.command == "delete":
        return handle_delete(manager, args)

    if args.command == "reopen":
        return handle_reopen(manager, args)

    if args.command == "add":
        try:
            task = manager.create_task(
                title=args.title,
                description=args.description,
                priority=args.priority,
                category=args.category,
                due_date=args.due_date,
                tags=parse_tag_string(args.tags),
                recurrence=args.repeat
            )
        except ValueError as error:
            print(f"Could not create task: {error}")
            return
        print(f"Task created successfully. ID: {task.task_id}")

    elif args.command == "list":
        try:
            tasks = filter_tasks(
                manager.get_all_tasks(),
                keyword=args.search,
                priority=args.priority,
                category=args.category,
                status=args.status,
                tags=args.tag,
                sort_by=args.sort,
                descending=not args.ascending,
                today=date.today()
            )
        except ValueError as error:
            print(error)
            return

        if args.overdue:
            tasks = filter_by_due(tasks, "overdue")
        elif args.due_today:
            tasks = filter_by_due(tasks, "today")
        elif args.due_within is not None:
            tasks = filter_by_due(tasks, "within", days=args.due_within)
        elif args.no_due_date:
            tasks = filter_by_due(tasks, "none")

        if args.ready or args.blocked:
            blocked_ids = set(DependencyManager(manager.database).get_blocker_map())
            tasks = [
                task for task in tasks
                if not task.completed
                and ((task.task_id in blocked_ids) == bool(args.blocked))
            ]

        if args.json:
            print(json.dumps(
                [task.to_dict() for task in tasks], indent=2, ensure_ascii=False
            ))
            return 0

        if not tasks:
            print("No matching tasks found.")
            return

        blocker_map = DependencyManager(manager.database).get_blocker_map()

        for task in tasks:
            print(format_task_line(
                task, blocked_by=blocker_map.get(task.task_id)
            ))

    elif args.command == "complete":
        return handle_complete_many(manager, args)

    elif args.command == "stats":
        analytics = ProductivityAnalytics(manager.database)

        if args.json:
            print(json.dumps(
                analytics.get_detailed_stats(), indent=2, ensure_ascii=False
            ))
        elif args.detailed:
            print(ProductivityReports(manager.database).generate_text_report())
        else:
            overview = analytics.get_overview()
            print(f"Total: {overview['total']}")
            print(f"Completed: {overview['completed']}")
            print(f"Pending: {overview['pending']}")
            print(f"Completion rate: {overview['completion_rate']}%")

    elif args.command == "report":
        reports = ProductivityReports(manager.database)
        print(f"Report exported to: {reports.export_report(args.output)}")


if __name__ == "__main__":
    sys.exit(main())
from datetime import date
from typing import List, Optional, Tuple

from src.database import Database
from src.models.task import Task
from src.recurrence import next_due_date, validate_rule
from src.snooze import snoozed_due_date
from src.utils import normalize_tag, validate_due_date

PRIORITIES = {"low", "medium", "high"}


class TaskManager:
    """Provides task management operations."""

    def __init__(self, database: Optional[Database] = None):
        self.database = database or Database()

    def create_task(
        self,
        title: str,
        description: str = "",
        priority: str = "medium",
        category: str = "general",
        due_date: Optional[str] = None,
        tags: Optional[List[str]] = None,
        recurrence: Optional[str] = None
    ) -> Task:
        """Create and save a new task."""
        task = Task(
            title=title,
            description=description,
            priority=priority,
            category=category,
            due_date=validate_due_date(due_date),
            tags=tags or [],
            recurrence=self._check_recurrence(
                recurrence, validate_due_date(due_date)
            )
        )
        return self.database.add_task(task)

    def get_task(self, task_id: int) -> Optional[Task]:
        """Retrieve a task by ID."""
        return self.database.get_task(task_id)

    def get_all_tasks(self) -> List[Task]:
        """Retrieve every task."""
        return self.database.get_all_tasks()

    def get_pending_tasks(self) -> List[Task]:
        """Retrieve incomplete tasks."""
        return self.database.get_all_tasks(completed=False)

    def get_completed_tasks(self) -> List[Task]:
        """Retrieve completed tasks."""
        return self.database.get_all_tasks(completed=True)

    def update_task(
        self,
        task_id: int,
        **updates
    ) -> Optional[Task]:
        """Update supported fields of an existing task."""
        allowed_fields = {
            "title",
            "description",
            "priority",
            "category",
            "due_date",
            "recurrence"
        }

        if not updates:
            raise ValueError("Provide at least one field to update.")

        invalid_fields = set(updates) - allowed_fields
        if invalid_fields:
            raise ValueError(
                f"Unsupported fields: {', '.join(sorted(invalid_fields))}"
            )

        task = self.get_task(task_id)

        if task is None:
            return None

        if "title" in updates and not str(updates["title"]).strip():
            raise ValueError("Task title cannot be empty.")

        if "priority" in updates and updates["priority"] not in PRIORITIES:
            raise ValueError("Priority must be low, medium, or high.")

        if "due_date" in updates:
            updates["due_date"] = validate_due_date(updates["due_date"])

        if "recurrence" in updates or "due_date" in updates:
            updates["recurrence"] = self._check_recurrence(
                updates.get("recurrence", task.recurrence),
                updates.get("due_date", task.due_date),
            )

        for field, value in updates.items():
            setattr(task, field, value)

        self.database.update_task(task)
        return task

    @staticmethod
    def _check_recurrence(rule, due_date):
        """Validate a repeat rule. Repeating tasks need a due date."""
        rule = validate_rule(rule)

        if rule and not due_date:
            raise ValueError(
                "A repeating task needs a due date, so it knows when to repeat."
            )

        return rule

    def add_tags(self, task_id: int, tags: List[str]) -> Optional[Task]:
        """Add one or more tags to a task. Returns None if task not found."""
        task = self.get_task(task_id)

        if task is None:
            return None

        for tag in tags:
            task.add_tag(tag)

        self.database.update_task(task)
        return task

    def remove_tags(self, task_id: int, tags: List[str]) -> Optional[Task]:
        """Remove one or more tags from a task. Returns None if not found."""
        task = self.get_task(task_id)

        if task is None:
            return None

        for tag in tags:
            task.remove_tag(tag)

        self.database.update_task(task)
        return task

    def snooze_task(
        self, task_id: int, days=None, until=None, today: Optional[date] = None
    ) -> Optional[Tuple[Task, Optional[str], str]]:
        """Move a task's due date and return the task and old/new dates."""
        task = self.get_task(task_id)

        if task is None:
            return None

        old_due = task.due_date
        new_due = snoozed_due_date(task, days=days, until=until, today=today)
        updated = self.update_task(task_id, due_date=new_due.isoformat())

        if updated is None:
            return None

        return updated, old_due, new_due.isoformat()

    def rename_tag(self, old: str, new: str) -> int:
        """Rename a tag everywhere. Returns how many tasks were changed.

        Refuses if the new name is already in use; use `merge_tags` for that.
        """
        old, new = normalize_tag(old), normalize_tag(new)
        counts = self.database.get_tag_counts()

        if old == new:
            raise ValueError("The new name is the same as the old one.")

        if old not in counts:
            raise ValueError(f"Tag '{old}' not found.")

        if new in counts:
            raise ValueError(
                f"Tag '{new}' already exists. Use merge to combine them."
            )

        return self.database.merge_tags(old, new)

    def merge_tags(self, source: str, target: str) -> int:
        """Move all tasks from `source` to `target` and remove `source`."""
        source, target = normalize_tag(source), normalize_tag(target)

        if source == target:
            raise ValueError("Choose two different tags to merge.")

        if source not in self.database.get_tag_counts():
            raise ValueError(f"Tag '{source}' not found.")

        return self.database.merge_tags(source, target)

    def delete_tag(self, tag: str) -> int:
        """Remove a tag from every task. Returns how many tasks had it."""
        tag = normalize_tag(tag)

        if tag not in self.database.get_tag_counts():
            raise ValueError(f"Tag '{tag}' not found.")

        return self.database.delete_tag(tag)

    def get_all_tags(self) -> dict:
        """Return every tag in use with its task count."""
        return self.database.get_tag_counts()

    def complete_task(self, task_id: int) -> bool:
        """Mark a task as completed."""
        task = self.get_task(task_id)

        if task is None:
            return False

        task.mark_completed()
        return self.database.update_task(task)

    def complete_with_recurrence(
        self, task_id: int, today: Optional[date] = None
    ) -> Tuple[bool, Optional[Task]]:
        """Complete a task and, if it repeats, create the next occurrence.

        Returns (completed, next_task). `next_task` is None for tasks that do
        not repeat, for tasks that were already completed, and when an
        identical pending occurrence already exists (for example after
        reopening and completing the same task again).
        """
        task = self.get_task(task_id)

        if task is None:
            return False, None

        was_completed = task.completed
        task.mark_completed()
        self.database.update_task(task)

        if was_completed or not task.recurrence or not task.due_date:
            return True, None

        try:
            due = date.fromisoformat(task.due_date)
        except ValueError:
            return True, None  # unreadable legacy date: cannot schedule

        next_due = next_due_date(due, task.recurrence, today).isoformat()

        already_scheduled = any(
            other.title == task.title
            and other.category == task.category
            and other.due_date == next_due
            for other in self.database.get_all_tasks(completed=False)
        )

        if already_scheduled:
            return True, None

        return True, self.create_task(
            task.title,
            description=task.description,
            priority=task.priority,
            category=task.category,
            due_date=next_due,
            tags=list(task.tags),
            recurrence=task.recurrence,
        )

    def reopen_task(self, task_id: int) -> bool:
        """Move a completed task back to pending."""
        task = self.get_task(task_id)

        if task is None:
            return False

        task.mark_pending()
        return self.database.update_task(task)

    def delete_task(self, task_id: int) -> bool:
        """Delete a task."""
        return self.database.delete_task(task_id)

    def get_task_count(self) -> dict:
        """Return total, pending, and completed task counts."""
        all_tasks = self.get_all_tasks()

        completed = sum(task.completed for task in all_tasks)
        total = len(all_tasks)

        return {
            "total": total,
            "completed": completed,
            "pending": total - completed
        }

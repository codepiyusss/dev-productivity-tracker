from datetime import date

from src.dependencies import DependencyManager
from src.utils import pluralize


PRIORITY_POINTS = {"high": 30, "medium": 15, "low": 5}


def _due_date(task):
    try:
        return date.fromisoformat(task.due_date) if task.due_date else None
    except ValueError:
        return None


def urgency_score(task, today=None):
    """Score a task by priority and deadline urgency."""
    today = today or date.today()
    score = PRIORITY_POINTS.get(task.priority.casefold(), 0)
    due = _due_date(task)

    if due is None:
        return score

    days_until_due = (due - today).days
    if days_until_due < 0:
        return score + 50 + min(-days_until_due, 30)
    if days_until_due == 0:
        return score + 45
    if days_until_due == 1:
        return score + 35
    if days_until_due <= 3:
        return score + 25
    if days_until_due <= 7:
        return score + 15
    if days_until_due <= 14:
        return score + 8
    return score + 3


def describe_urgency(task, today=None):
    """Return a short human-readable reason for a task's urgency."""
    today = today or date.today()
    reasons = []
    if task.priority.casefold() == "high":
        reasons.append("high priority")

    due = _due_date(task)
    if due is not None:
        days_until_due = (due - today).days
        if days_until_due < 0:
            reasons.append(f"overdue by {pluralize(-days_until_due, 'day')}")
        elif days_until_due == 0:
            reasons.append("due today")
        elif days_until_due == 1:
            reasons.append("due tomorrow")
        elif days_until_due <= 14:
            reasons.append(f"due in {days_until_due} days")

    if not any(reason != "high priority" for reason in reasons):
        reasons.append("no deadline")

    return ", ".join(reasons)


def rank_ready_tasks(database, today=None):
    """Return ready pending tasks ranked by urgency, highest score first."""
    ready = DependencyManager(database).get_ready_tasks()
    ranked = [
        (task, urgency_score(task, today), describe_urgency(task, today))
        for task in ready
    ]
    return sorted(ranked, key=lambda item: (-item[1], item[0].task_id))

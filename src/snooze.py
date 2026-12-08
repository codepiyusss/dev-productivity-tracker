from datetime import date, datetime, timedelta


def snoozed_due_date(task, days=None, until=None, today=None):
    """Return a snoozed due date, using today when the current date is unusable."""
    if task.completed:
        raise ValueError("A completed task cannot be snoozed.")

    if (days is None) == (until is None):
        raise ValueError("Give either a number of days or a date, not both.")

    today = today or date.today()

    if days is not None:
        if type(days) is not int or not 1 <= days <= 3650:
            raise ValueError("Days must be a whole number from 1 to 3650.")

        base_date = today
        if task.due_date:
            try:
                due_date = date.fromisoformat(task.due_date)
            except ValueError:
                due_date = None

            if due_date is not None and due_date >= today:
                base_date = due_date

        return base_date + timedelta(days=days)

    try:
        if isinstance(until, str):
            target_date = date.fromisoformat(until)
        elif isinstance(until, datetime):
            target_date = until.date()
        elif isinstance(until, date):
            target_date = until
        else:
            raise TypeError
    except (TypeError, ValueError):
        raise ValueError("Choose a valid date in YYYY-MM-DD format.")

    if target_date < today:
        raise ValueError("Choose a date that is today or later.")

    return target_date

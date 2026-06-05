"""
scheduler.py — Deterministic study schedule builder.

Algorithm:
  1. Sort assignments by due_at ascending (nearest deadline first = highest priority).
  2. For each assignment, start from (due_date - 1) and walk backwards toward today,
     filling available daily capacity until estimated_hours are fully allocated.
  3. Shared capacity pool — earlier assignments consume capacity that later ones
     must work around, ensuring tightest deadlines are served first.
  4. If an assignment cannot be fully scheduled (insufficient days/capacity), emit a warning.

No LLM involvement here — scheduling is pure deterministic code.
"""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCHEDULE_PATH = Path("schedule.json")

# Map Python weekday() index → config key
_WEEKDAY_TO_KEY = {
    0: "monday",
    1: "tuesday",
    2: "wednesday",
    3: "thursday",
    4: "friday",
    5: "saturday",
    6: "sunday",
}


def build_schedule(
    assignments: list[dict],
    config: dict,
) -> tuple[list[dict], list[str]]:
    """
    Build a day-by-day study schedule.

    Returns:
        schedule  — list of {date, course, task, assignment_id, hours, url}
        warnings  — list of human-readable warning strings
    """
    study_hours_cfg: dict = config.get("study_hours_per_day", {})
    today = date.today()
    warnings: list[str] = []
    schedule: list[dict] = []

    # Shared capacity ledger: date ISO string → remaining hours float
    capacity: dict[str, float] = {}

    def _available(d: date) -> float:
        key = d.isoformat()
        if key not in capacity:
            day_name = _WEEKDAY_TO_KEY[d.weekday()]
            capacity[key] = float(study_hours_cfg.get(day_name, 0))
        return capacity[key]

    def _consume(d: date, hours: float) -> None:
        capacity[d.isoformat()] = _available(d) - hours

    # Sort by due_at ascending — tightest deadlines get capacity first
    sorted_assignments = sorted(assignments, key=lambda a: a["due_at"])

    for assignment in sorted_assignments:
        due_dt = datetime.fromisoformat(assignment["due_at"].replace("Z", "+00:00"))
        due_date = due_dt.date()
        # Never schedule on the due date itself
        last_slot = due_date - timedelta(days=1)

        if last_slot < today:
            warnings.append(
                f"⚠️  '{assignment['title']}' ({assignment['course_name']}) is due "
                f"{due_date} — too soon to schedule any sessions."
            )
            continue

        hours_remaining = float(assignment.get("estimated_hours", 2))
        current = last_slot

        # Walk backwards from last_slot to today, filling capacity
        while hours_remaining > 0.0 and current >= today:
            avail = _available(current)
            if avail > 0.0:
                allocated = round(min(avail, hours_remaining), 1)
                schedule.append(
                    {
                        "date": current.isoformat(),
                        "course": assignment["course_name"],
                        "task": assignment["title"],
                        "assignment_id": assignment["id"],
                        "hours": allocated,
                        "url": assignment.get("url", ""),
                    }
                )
                _consume(current, allocated)
                hours_remaining = round(hours_remaining - allocated, 1)
            current -= timedelta(days=1)

        if hours_remaining > 0.0:
            warnings.append(
                f"⚠️  Could not fully schedule '{assignment['title']}' "
                f"({assignment['course_name']}) — {hours_remaining}h unscheduled. "
                "Not enough available study time before the due date."
            )

    # Return sorted by date for readability
    schedule.sort(key=lambda e: e["date"])
    return schedule, warnings


def save_schedule(schedule: list[dict]) -> None:
    """Persist the raw schedule to schedule.json."""
    with open(SCHEDULE_PATH, "w") as f:
        json.dump(schedule, f, indent=2)

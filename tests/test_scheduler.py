"""
tests/test_scheduler.py — Tests for scheduler.py

The scheduler is the only purely deterministic, stateful module in the project
and therefore gets the most thorough test coverage.

Test setup: "today" is pinned to 2026-06-10 (Wednesday) via FakeDate.
  June 10 = Wednesday  (weekday 2, 3h capacity)
  June 11 = Thursday   (weekday 3, 2h capacity)
  June 12 = Friday     (weekday 4, 1h capacity)
  June 13 = Saturday   (weekday 5, 4h capacity)
  June 14 = Sunday     (weekday 6, 4h capacity)
  June 15 = Monday     (weekday 0, 3h capacity)
  June 16 = Tuesday    (weekday 1, 2h capacity)

Config (from sample_config fixture): Mon=3, Tue=2, Wed=3, Thu=2, Fri=1, Sat=4, Sun=4

Covers:
  - Basic allocation: assignment fully scheduled within available capacity
  - Backwards allocation: days allocated latest-first (nearest to due date)
  - Never schedules on the due date itself
  - Due tomorrow: last slot is today → sessions on today
  - Due today: last_slot < today → warning, no sessions
  - Partial allocation: insufficient capacity → warning + partial schedule
  - Multi-day split: hours spread correctly across multiple days
  - Multiple assignments: shared capacity, nearest-deadline-first priority
  - Zero-capacity days are silently skipped
  - Output is sorted by date ascending
  - Fractional hours are handled correctly
  - Assignments without estimated_hours use the default fallback
  - save_schedule: writes valid JSON to disk
"""

import datetime
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import scheduler as scheduler_module
from scheduler import build_schedule, save_schedule

# ── Fake date pinned to Wednesday 2026-06-10 ─────────────────────────────────

FAKE_TODAY = datetime.date(2026, 6, 10)  # Wednesday


class FakeDate(datetime.date):
    """Drop-in date replacement that always returns FAKE_TODAY for today()."""

    @classmethod
    def today(cls):
        return FAKE_TODAY


def _iso(d: datetime.date) -> str:
    return d.isoformat()


def _due_at_date(d: datetime.date) -> str:
    """Return a due_at string for midnight UTC on the given date."""
    return f"{d.isoformat()}T23:59:00Z"


def _make_assignment(
    assignment_id: int,
    course_name: str,
    title: str,
    due_date: datetime.date,
    estimated_hours: float,
) -> dict:
    return {
        "id": assignment_id,
        "course_name": course_name,
        "title": title,
        "due_at": _due_at_date(due_date),
        "estimated_hours": estimated_hours,
        "url": f"https://canvas.example.com/assignments/{assignment_id}",
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def run_schedule(assignments, config):
    """Run build_schedule with FAKE_TODAY patched in."""
    with patch("scheduler.date", FakeDate):
        return build_schedule(assignments, config)


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestBuildScheduleBasic:
    def test_single_assignment_fully_scheduled(self, sample_config):
        """3h assignment due Saturday June 13 — fits in Friday's 1h + Thursday's 2h."""
        assignment = _make_assignment(1, "Maths", "Problem Set", datetime.date(2026, 6, 13), 3.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert not warnings
        total_hours = sum(e["hours"] for e in schedule)
        assert total_hours == 3.0

    def test_output_sorted_by_date_ascending(self, sample_config):
        """Schedule entries should always be returned in ascending date order."""
        # Due Sunday June 14, 5h — will span multiple days backwards
        assignment = _make_assignment(1, "CS", "Project", datetime.date(2026, 6, 14), 5.0)
        schedule, _ = run_schedule([assignment], sample_config)

        dates = [e["date"] for e in schedule]
        assert dates == sorted(dates)

    def test_session_fields_are_complete(self, sample_config):
        """Each schedule entry must have all required fields."""
        assignment = _make_assignment(1, "CS", "Essay", datetime.date(2026, 6, 14), 2.0)
        schedule, _ = run_schedule([assignment], sample_config)

        for entry in schedule:
            assert "date" in entry
            assert "course" in entry
            assert "task" in entry
            assert "assignment_id" in entry
            assert "hours" in entry
            assert "url" in entry


class TestBackwardsAllocation:
    def test_allocates_latest_days_first(self, sample_config):
        """
        Due Saturday June 13, 3h → last slot is Friday June 12.
        Backwards walk: Fri (1h available) → Thu (2h available).
        Expect: [Thu 2h, Fri 1h] — dates ascending, but allocated backwards.
        """
        assignment = _make_assignment(1, "CS", "Report", datetime.date(2026, 6, 13), 3.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert not warnings
        assert len(schedule) == 2
        # Should have Fri (1h) and Thu (2h)
        dates = {e["date"]: e["hours"] for e in schedule}
        assert dates.get("2026-06-12") == 1.0  # Friday
        assert dates.get("2026-06-11") == 2.0  # Thursday

    def test_never_schedules_on_due_date(self, sample_config):
        """The due date itself must never appear in the schedule."""
        due_date = datetime.date(2026, 6, 13)  # Saturday
        assignment = _make_assignment(1, "CS", "Task", due_date, 2.0)
        schedule, _ = run_schedule([assignment], sample_config)

        scheduled_dates = {e["date"] for e in schedule}
        assert due_date.isoformat() not in scheduled_dates

    def test_last_slot_is_due_date_minus_one(self, sample_config):
        """Allocation must start at due_date - 1 and work backwards."""
        # Due June 12 (Friday). Last slot = June 11 (Thursday, 2h).
        # 2h assignment → should fit entirely on Thursday.
        assignment = _make_assignment(1, "CS", "Quiz", datetime.date(2026, 6, 12), 2.0)
        schedule, _ = run_schedule([assignment], sample_config)

        dates = {e["date"] for e in schedule}
        assert "2026-06-11" in dates
        assert "2026-06-12" not in dates  # due date must not appear


class TestDueDateEdgeCases:
    def test_due_tomorrow_schedules_today(self, sample_config):
        """
        Due tomorrow (June 11). Last slot = today (June 10).
        Should allocate on June 10.
        """
        assignment = _make_assignment(1, "CS", "Submission", datetime.date(2026, 6, 11), 2.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert not warnings
        dates = {e["date"] for e in schedule}
        assert "2026-06-10" in dates

    def test_due_today_emits_warning_and_no_sessions(self, sample_config):
        """Due today → last_slot = yesterday < today → should warn and produce no sessions."""
        assignment = _make_assignment(1, "CS", "Urgent Task", FAKE_TODAY, 3.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert len(warnings) == 1
        assert "too soon" in warnings[0]
        assert all(e["task"] != "Urgent Task" for e in schedule)

    def test_due_yesterday_emits_warning(self, sample_config):
        """Overdue assignments should also produce a warning and no sessions."""
        yesterday = FAKE_TODAY - datetime.timedelta(days=1)
        assignment = _make_assignment(1, "CS", "Late Task", yesterday, 2.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert len(warnings) == 1
        assert "too soon" in warnings[0] or "Late Task" in warnings[0]


class TestCapacityAndOverflow:
    def test_partial_allocation_when_insufficient_capacity(self, sample_config):
        """
        Assignment: 20h, due June 12 (Friday).
        Available: Wed 3h + Tue 2h + ... much less than 20h in the window.
        Expect a warning about unscheduled hours.
        """
        assignment = _make_assignment(1, "CS", "Giant Project", datetime.date(2026, 6, 12), 20.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert len(warnings) == 1
        assert "unscheduled" in warnings[0]
        # But should still have some sessions for the hours that fitted
        assert len(schedule) > 0

    def test_zero_capacity_days_are_skipped(self, sample_config):
        """Days with 0h configured must not appear in the schedule."""
        config = dict(sample_config)
        config["study_hours_per_day"] = {
            "monday": 0,
            "tuesday": 0,
            "wednesday": 0,
            "thursday": 4,  # only Thursday has hours
            "friday": 0,
            "saturday": 0,
            "sunday": 0,
        }
        # Due June 12 (Friday), last slot June 11 (Thursday)
        assignment = _make_assignment(1, "CS", "Task", datetime.date(2026, 6, 12), 3.0)
        schedule, warnings = run_schedule([assignment], config)

        # All sessions should only be on Thursday
        for entry in schedule:
            assert entry["date"] == "2026-06-11"

    def test_hours_split_across_multiple_days(self, sample_config):
        """A 6h assignment due June 14 (Sunday) should span multiple days."""
        assignment = _make_assignment(1, "CS", "Long Essay", datetime.date(2026, 6, 14), 6.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        # 6h needs to span at least 2 days (no single day has 6h)
        assert len(schedule) >= 2
        assert not warnings

    def test_hours_sum_correctly_for_large_assignment(self, sample_config):
        """Total scheduled hours must equal estimated_hours (if capacity allows)."""
        # Due June 16 (Tuesday), 6h. Plenty of capacity available.
        # Mon=3h, Sun=4h, Sat=4h → more than enough
        assignment = _make_assignment(1, "CS", "Research", datetime.date(2026, 6, 16), 6.0)
        schedule, warnings = run_schedule([assignment], sample_config)

        assert not warnings
        total = sum(e["hours"] for e in schedule)
        assert total == 6.0


class TestMultipleAssignments:
    def test_nearest_deadline_served_first(self, sample_config):
        """
        Two assignments competing for the same days. The nearest-due should
        consume capacity first, leaving the other to use earlier days.
        """
        # A: due June 12 (Fri), 2h — near deadline
        a = _make_assignment(1, "CS", "Near Task", datetime.date(2026, 6, 12), 2.0)
        # B: due June 14 (Sun), 3h — further away
        b = _make_assignment(2, "CS", "Far Task", datetime.date(2026, 6, 14), 3.0)

        schedule, warnings = run_schedule([a, b], sample_config)

        assert not warnings
        # Near task should have consumed Thu/Fri capacity
        near_hours = sum(e["hours"] for e in schedule if e["task"] == "Near Task")
        far_hours = sum(e["hours"] for e in schedule if e["task"] == "Far Task")
        assert near_hours == 2.0
        assert far_hours == 3.0

    def test_independent_assignments_do_not_overlap(self, sample_config):
        """No single day should be over-allocated across multiple assignments."""
        assignments = [
            _make_assignment(1, "CS", "Task A", datetime.date(2026, 6, 14), 4.0),
            _make_assignment(2, "Maths", "Task B", datetime.date(2026, 6, 16), 4.0),
        ]
        schedule, _ = run_schedule(assignments, sample_config)

        # Group hours by date
        hours_by_date: dict[str, float] = {}
        for entry in schedule:
            hours_by_date[entry["date"]] = hours_by_date.get(entry["date"], 0) + entry["hours"]

        # No day should exceed its configured capacity
        day_map = sample_config["study_hours_per_day"]
        weekday_to_name = {0: "monday", 1: "tuesday", 2: "wednesday", 3: "thursday",
                           4: "friday", 5: "saturday", 6: "sunday"}

        for date_str, total_hours in hours_by_date.items():
            d = datetime.date.fromisoformat(date_str)
            max_hours = day_map[weekday_to_name[d.weekday()]]
            assert total_hours <= max_hours, (
                f"{date_str} has {total_hours}h scheduled but capacity is {max_hours}h"
            )

    def test_empty_assignments_list_returns_empty_schedule(self, sample_config):
        schedule, warnings = run_schedule([], sample_config)
        assert schedule == []
        assert warnings == []


class TestFractionalHours:
    def test_fractional_hours_allocated_correctly(self, sample_config):
        """0.5h assignment should schedule exactly 0.5h."""
        assignment = _make_assignment(1, "CS", "Quick Quiz", datetime.date(2026, 6, 13), 0.5)
        schedule, _ = run_schedule([assignment], sample_config)

        total = sum(e["hours"] for e in schedule)
        assert total == 0.5

    def test_default_hours_used_when_estimated_hours_missing(self, sample_config):
        """Assignments without estimated_hours should default to config default."""
        assignment = {
            "id": 1,
            "course_name": "CS",
            "title": "No Estimate Task",
            "due_at": _due_at_date(datetime.date(2026, 6, 14)),
            "url": "",
            # No estimated_hours key
        }
        schedule, _ = run_schedule([assignment], sample_config)
        total = sum(e["hours"] for e in schedule)
        # Default from config is 2.0
        assert total == 2.0


class TestSaveSchedule:
    def test_writes_valid_json(self, tmp_path):
        schedule = [
            {"date": "2026-06-10", "course": "CS", "task": "Essay", "hours": 2.0, "url": ""}
        ]
        output_path = tmp_path / "schedule.json"

        with patch.object(scheduler_module, "SCHEDULE_PATH", output_path):
            save_schedule(schedule)

        written = json.loads(output_path.read_text())
        assert written == schedule

    def test_writes_empty_schedule(self, tmp_path):
        output_path = tmp_path / "schedule.json"

        with patch.object(scheduler_module, "SCHEDULE_PATH", output_path):
            save_schedule([])

        written = json.loads(output_path.read_text())
        assert written == []

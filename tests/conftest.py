"""
Shared pytest fixtures for the Canvas Study Agent test suite.
"""

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

# Ensure the project root is importable regardless of where pytest is invoked from
sys.path.insert(0, str(Path(__file__).parent.parent))


# ── Date helpers ──────────────────────────────────────────────────────────────

@pytest.fixture
def future_due_at():
    """Factory: returns a due_at ISO string N days in the future."""
    def _make(days: int) -> str:
        dt = datetime.now(timezone.utc) + timedelta(days=days)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return _make


@pytest.fixture
def past_posted_at():
    """Factory: returns a posted_at ISO string N days in the past."""
    def _make(days: int) -> str:
        dt = datetime.now(timezone.utc) - timedelta(days=days)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return _make


# ── Domain fixtures ───────────────────────────────────────────────────────────

@pytest.fixture
def sample_course():
    return {
        "id": 101,
        "name": "Introduction to Computer Science",
        "access_restricted_by_date": False,
    }


@pytest.fixture
def sample_raw_assignment(future_due_at):
    return {
        "id": 1001,
        "name": "Essay: Sorting Algorithms",
        "due_at": future_due_at(10),
        "submission_types": ["online_text_entry"],
        "points_possible": 20.0,
        "html_url": "https://canvas.example.com/courses/101/assignments/1001",
        "description": (
            "<p>Write a 2000-word essay on sorting algorithms. "
            "Include time complexity analysis and at least three algorithm comparisons.</p>"
        ),
        "submission": None,
    }


@pytest.fixture
def sample_assignment_record(future_due_at):
    return {
        "id": 1001,
        "course_id": 101,
        "course_name": "Introduction to Computer Science",
        "title": "Essay: Sorting Algorithms",
        "due_at": future_due_at(10),
        "submission_type": "online_text_entry",
        "points_possible": 20.0,
        "url": "https://canvas.example.com/courses/101/assignments/1001",
        "description": (
            "Write a 2000-word essay on sorting algorithms. "
            "Include time complexity analysis and at least three algorithm comparisons."
        ),
        "estimated_hours": 4.0,
    }


@pytest.fixture
def sample_raw_announcement(past_posted_at):
    return {
        "id": 2001,
        "title": "Week 5 Lecture Notes Available",
        "posted_at": past_posted_at(2),
        "message": "<p>Lecture notes for week 5 are now available on the portal.</p>",
        "html_url": "https://canvas.example.com/courses/101/discussion_topics/2001",
    }


@pytest.fixture
def sample_config():
    return {
        "canvas_api_token": "test_token",
        "canvas_base_url": "https://canvas.example.com",
        "anthropic_api_key": "test_key",
        "google_credentials_path": "./credentials.json",
        "study_hours_per_day": {
            "monday": 3,
            "tuesday": 2,
            "wednesday": 3,
            "thursday": 2,
            "friday": 1,
            "saturday": 4,
            "sunday": 4,
        },
        "daily_study_window_start": "09:00",
        "planning_horizon_days": 28,
        "default_hours_per_assignment": 2.0,
        "claude_model": "claude-3-5-sonnet-20241022",
        "timezone": "Australia/Sydney",
    }

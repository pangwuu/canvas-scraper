"""
tests/test_summariser.py — Tests for summariser.py

All Gemini API calls are mocked. Tests verify:
  - estimate_effort: skips API call for short/empty descriptions
  - estimate_effort: parses and returns the LLM's float response
  - estimate_effort: clamps output to [0.5, 40.0]
  - estimate_effort: returns default on any API or parse exception
  - summarise_new_items: short-circuits to "No new items..." when both lists empty
  - summarise_new_items: calls Gemini with correct structure when items are present
  - summarise_new_items: returns the LLM's response text stripped of whitespace
  - format_study_plan: short-circuits to "No study sessions..." for empty schedule
  - format_study_plan: calls Gemini with a formatted schedule text
  - format_study_plan: groups multiple entries on the same date correctly
"""

from unittest.mock import MagicMock, call

import pytest

from summariser import estimate_effort, format_study_plan, summarise_new_items


# ── Helpers ───────────────────────────────────────────────────────────────────

def _mock_gemini(response_text: str):
    """Return a mock Gemini Client whose models.generate_content returns response_text."""
    response = MagicMock()
    response.text = response_text

    client = MagicMock()
    client.models.generate_content.return_value = response
    return client


def _prompt_text(client) -> str:
    """Extract the 'contents' kwarg from the last models.generate_content call."""
    call_kwargs = client.models.generate_content.call_args[1]
    return call_kwargs["contents"]


# ── estimate_effort ───────────────────────────────────────────────────────────

class TestEstimateEffort:
    MODEL = "gemini-3.1-flash-lite"

    def _assignment(self, description: str) -> dict:
        return {
            "title": "Test Assignment",
            "course_name": "CS 101",
            "description": description,
            "points_possible": 20,
            "submission_type": "online_text_entry",
        }

    def test_returns_default_for_empty_description(self):
        client = _mock_gemini("5.0")
        result = estimate_effort(client, self._assignment(""), default_hours=2.0, model=self.MODEL)
        assert result == 2.0
        client.models.generate_content.assert_not_called()

    def test_returns_default_for_short_description(self):
        """Descriptions shorter than 50 chars skip the API call."""
        client = _mock_gemini("5.0")
        result = estimate_effort(client, self._assignment("Short"), default_hours=2.0, model=self.MODEL)
        assert result == 2.0
        client.models.generate_content.assert_not_called()

    def test_parses_float_response_correctly(self):
        client = _mock_gemini("3.5")
        desc = "Write a comprehensive 3000-word literature review on neural networks, " \
               "including discussion of historical development and modern applications."
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 3.5
        client.models.generate_content.assert_called_once()

    def test_parses_integer_response(self):
        client = _mock_gemini("4")
        desc = "Complete a comprehensive take-home exam covering all lecture material " \
               "from weeks 1-10. Answer all questions with full working shown."
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 4.0

    def test_clamps_above_maximum(self):
        """Response above 40h should be clamped to 40.0."""
        client = _mock_gemini("100")
        desc = "x" * 100  # Long enough description to trigger API call
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 40.0

    def test_clamps_below_minimum(self):
        """Response below 0.5h should be clamped to 0.5."""
        client = _mock_gemini("0.1")
        desc = "x" * 100
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 0.5

    def test_returns_default_on_api_exception(self):
        client = MagicMock()
        client.models.generate_content.side_effect = Exception("Network error")
        desc = "x" * 100
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 2.0

    def test_returns_default_on_unparseable_response(self):
        """If Gemini returns non-numeric text, fall back to default."""
        client = _mock_gemini("approximately five hours")
        desc = "x" * 100
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        assert result == 2.0

    def test_boundary_description_length_exactly_50(self):
        """Description of exactly 50 chars triggers the API call."""
        client = _mock_gemini("3.0")
        desc = "a" * 50
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        # 50 chars is not < 50, so API should be called
        client.models.generate_content.assert_called_once()
        assert result == 3.0

    def test_description_of_49_chars_skips_api(self):
        """Description of 49 chars (< 50) should skip the API call."""
        client = _mock_gemini("3.0")
        desc = "a" * 49
        result = estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        client.models.generate_content.assert_not_called()
        assert result == 2.0

    def test_correct_model_is_passed(self):
        client = _mock_gemini("2.0")
        desc = "x" * 100
        estimate_effort(client, self._assignment(desc), default_hours=2.0, model=self.MODEL)
        call_kwargs = client.models.generate_content.call_args[1]
        assert call_kwargs["model"] == self.MODEL


# ── summarise_new_items ───────────────────────────────────────────────────────

class TestSummariseNewItems:
    MODEL = "gemini-3.1-flash-lite"

    def test_returns_no_new_items_when_both_lists_empty(self):
        client = MagicMock()
        result = summarise_new_items(client, [], [], self.MODEL)
        assert result == "No new items since last run."
        client.models.generate_content.assert_not_called()

    def test_calls_gemini_when_assignments_present(self, sample_assignment_record):
        client = _mock_gemini("  Summary text here.  ")
        result = summarise_new_items(client, [sample_assignment_record], [], self.MODEL)
        assert result == "Summary text here."
        client.models.generate_content.assert_called_once()

    def test_calls_gemini_when_only_announcements_present(self, sample_course, past_posted_at):
        announcement = {
            "id": 1,
            "course_name": "Maths",
            "title": "Exam Rescheduled",
            "posted_at": past_posted_at(1),
            "body": "The mid-semester exam has been moved to next Friday.",
            "url": "https://canvas.example.com/ann/1",
        }
        client = _mock_gemini("Announcement summary.")
        result = summarise_new_items(client, [], [announcement], self.MODEL)
        assert result == "Announcement summary."

    def test_prompt_contains_assignment_title(self, sample_assignment_record):
        client = _mock_gemini("ok")
        summarise_new_items(client, [sample_assignment_record], [], self.MODEL)
        assert sample_assignment_record["title"] in _prompt_text(client)

    def test_prompt_contains_announcement_title(self):
        ann = {
            "id": 1,
            "course_name": "CS",
            "title": "Special Lecture Added",
            "posted_at": "2026-06-02T10:00:00Z",
            "body": "An extra lecture has been added for next week.",
            "url": "",
        }
        client = _mock_gemini("ok")
        summarise_new_items(client, [], [ann], self.MODEL)
        assert "Special Lecture Added" in _prompt_text(client)

    def test_correct_model_is_passed(self, sample_assignment_record):
        client = _mock_gemini("ok")
        summarise_new_items(client, [sample_assignment_record], [], self.MODEL)
        call_kwargs = client.models.generate_content.call_args[1]
        assert call_kwargs["model"] == self.MODEL

    def test_whitespace_stripped_from_response(self):
        ann = {
            "id": 1,
            "course_name": "CS",
            "title": "Update",
            "posted_at": "2026-06-02T10:00:00Z",
            "body": "Some announcement content.",
            "url": "",
        }
        client = _mock_gemini("\n\n  Result text  \n\n")
        result = summarise_new_items(client, [], [ann], self.MODEL)
        assert result == "Result text"


# ── format_study_plan ─────────────────────────────────────────────────────────

class TestFormatStudyPlan:
    MODEL = "gemini-3.1-flash-lite"

    def test_returns_no_sessions_for_empty_schedule(self):
        client = MagicMock()
        result = format_study_plan(client, [], self.MODEL)
        assert result == "No study sessions to schedule."
        client.models.generate_content.assert_not_called()

    def test_calls_gemini_with_non_empty_schedule(self):
        schedule = [
            {"date": "2026-06-10", "course": "CS", "task": "Essay", "hours": 2.0}
        ]
        client = _mock_gemini("Monday: Work on your CS Essay for 2 hours.")
        result = format_study_plan(client, schedule, self.MODEL)
        assert result == "Monday: Work on your CS Essay for 2 hours."
        client.models.generate_content.assert_called_once()

    def test_prompt_contains_course_and_task_names(self):
        schedule = [
            {"date": "2026-06-10", "course": "Advanced Maths", "task": "Problem Set 3", "hours": 1.5}
        ]
        client = _mock_gemini("ok")
        format_study_plan(client, schedule, self.MODEL)

        prompt = _prompt_text(client)
        assert "Advanced Maths" in prompt
        assert "Problem Set 3" in prompt

    def test_multiple_entries_on_same_date_grouped(self):
        schedule = [
            {"date": "2026-06-10", "course": "CS", "task": "Reading", "hours": 1.0},
            {"date": "2026-06-10", "course": "Maths", "task": "Problem Set", "hours": 2.0},
            {"date": "2026-06-11", "course": "CS", "task": "Essay", "hours": 3.0},
        ]
        client = _mock_gemini("ok")
        format_study_plan(client, schedule, self.MODEL)

        prompt = _prompt_text(client)
        # June 10 should appear once as a date header
        assert prompt.count("2026-06-10") == 1
        # But both tasks for that date should appear
        assert "Reading" in prompt
        assert "Problem Set" in prompt

    def test_correct_model_passed(self):
        schedule = [{"date": "2026-06-10", "course": "CS", "task": "Task", "hours": 1.0}]
        client = _mock_gemini("ok")
        format_study_plan(client, schedule, self.MODEL)
        call_kwargs = client.models.generate_content.call_args[1]
        assert call_kwargs["model"] == self.MODEL

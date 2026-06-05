"""
tests/test_canvas_client.py — Tests for canvas_client.py

Covers:
  - _get_paginated: single page (no Link header)
  - _get_paginated: follows Link header with rel="next" across multiple pages
  - _get_paginated: params are cleared on subsequent pages
  - validate_token: 401 response raises ValueError with helpful message
  - validate_token: 200 response passes silently
  - get_active_courses: filters out courses with no name
  - get_active_courses: filters out courses with access_restricted_by_date=True
  - get_assignments: excludes assignments with no due_at
  - get_assignments: excludes assignments due before now
  - get_assignments: excludes assignments due after the horizon
  - get_assignments: excludes already-submitted assignments (submitted_at set)
  - get_assignments: includes unsubmitted assignments within the window
  - get_announcements: includes announcements within the cutoff
  - get_announcements: excludes announcements older than the cutoff
  - get_announcements: falls back to created_at if posted_at is missing
  - strip_html: strips tags and returns plain text
  - strip_html: returns empty string for empty/None input
  - build_assignment_record: normalises all fields correctly
  - build_assignment_record: caps description at 3000 chars
  - build_assignment_record: handles missing optional fields gracefully
  - build_announcement_record: normalises all fields correctly
  - build_announcement_record: caps body at 1000 chars
  - build_announcement_record: strips HTML from message body
"""

from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, patch

import pytest

from canvas_client import CanvasClient


def _make_response(data, link_header="", status_code=200):
    """Build a minimal mock requests.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = data
    resp.headers = {"Link": link_header}
    resp.raise_for_status = MagicMock()
    return resp


@pytest.fixture
def client():
    """CanvasClient with its internal session replaced by a MagicMock."""
    c = CanvasClient("https://canvas.example.com", "test_token")
    c.session = MagicMock()
    return c


# ── Pagination ────────────────────────────────────────────────────────────────

class TestGetPaginated:
    def test_single_page_no_link_header(self, client):
        client.session.get.return_value = _make_response([{"id": 1}, {"id": 2}])
        result = client._get_paginated("https://canvas.example.com/api/v1/courses")
        assert result == [{"id": 1}, {"id": 2}]
        assert client.session.get.call_count == 1

    def test_follows_next_link_header(self, client):
        page1 = _make_response(
            [{"id": 1}],
            link_header='<https://canvas.example.com/api/v1/courses?page=2>; rel="next"',
        )
        page2 = _make_response([{"id": 2}])
        client.session.get.side_effect = [page1, page2]

        result = client._get_paginated("https://canvas.example.com/api/v1/courses")

        assert result == [{"id": 1}, {"id": 2}]
        assert client.session.get.call_count == 2
        # Second call should use the next-page URL and no params
        second_call_args = client.session.get.call_args_list[1]
        assert second_call_args[0][0] == "https://canvas.example.com/api/v1/courses?page=2"
        assert second_call_args[1].get("params") is None

    def test_three_pages_accumulated_correctly(self, client):
        def _page(items, nxt=None):
            link = f'<{nxt}>; rel="next"' if nxt else ""
            return _make_response(items, link_header=link)

        client.session.get.side_effect = [
            _page([{"id": 1}], nxt="https://example.com/p2"),
            _page([{"id": 2}], nxt="https://example.com/p3"),
            _page([{"id": 3}]),
        ]

        result = client._get_paginated("https://example.com/p1")
        assert [r["id"] for r in result] == [1, 2, 3]


# ── Token validation ──────────────────────────────────────────────────────────

class TestValidateToken:
    def test_401_raises_value_error_with_clear_message(self, client):
        client.session.get.return_value = _make_response({}, status_code=401)
        # raise_for_status won't raise for 401 in our mock, so rely on status check
        with pytest.raises(ValueError, match="invalid or expired"):
            client.validate_token()

    def test_200_passes_silently(self, client):
        resp = _make_response({"id": 1, "name": "Test User"}, status_code=200)
        client.session.get.return_value = resp
        client.validate_token()  # Should not raise


# ── get_active_courses ────────────────────────────────────────────────────────

class TestGetActiveCourses:
    def test_returns_courses_with_valid_names(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "name": "Maths 101", "access_restricted_by_date": False}]
        )
        result = client.get_active_courses()
        assert len(result) == 1
        assert result[0]["name"] == "Maths 101"

    def test_filters_out_courses_with_no_name(self, client):
        client.session.get.return_value = _make_response(
            [
                {"id": 1, "name": "Valid Course", "access_restricted_by_date": False},
                {"id": 2, "name": None, "access_restricted_by_date": False},
                {"id": 3, "access_restricted_by_date": False},  # no name key
            ]
        )
        result = client.get_active_courses()
        assert len(result) == 1
        assert result[0]["id"] == 1

    def test_filters_out_date_restricted_courses(self, client):
        client.session.get.return_value = _make_response(
            [
                {"id": 1, "name": "Open Course", "access_restricted_by_date": False},
                {"id": 2, "name": "Locked Course", "access_restricted_by_date": True},
            ]
        )
        result = client.get_active_courses()
        assert len(result) == 1
        assert result[0]["id"] == 1


# ── get_assignments ───────────────────────────────────────────────────────────

class TestGetAssignments:
    def _due_at(self, days_from_now: int) -> str:
        dt = datetime.now(timezone.utc) + timedelta(days=days_from_now)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_returns_assignments_within_horizon(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": self._due_at(10), "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert len(result) == 1

    def test_excludes_assignment_with_no_due_at(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": None, "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert result == []

    def test_excludes_assignment_past_due(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": self._due_at(-1), "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert result == []

    def test_excludes_assignment_beyond_horizon(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": self._due_at(30), "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert result == []

    def test_excludes_already_submitted_assignment(self, client):
        submitted_at = self._due_at(-2)  # submitted 2 days ago
        client.session.get.return_value = _make_response(
            [
                {
                    "id": 1,
                    "due_at": self._due_at(5),
                    "submission": {"submitted_at": submitted_at},
                }
            ]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert result == []

    def test_includes_assignment_with_null_submission(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": self._due_at(5), "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert len(result) == 1

    def test_includes_assignment_with_empty_submission(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": self._due_at(5), "submission": {}}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert len(result) == 1

    def test_mixed_assignments_only_returns_valid_ones(self, client):
        submitted_at = self._due_at(-1)
        client.session.get.return_value = _make_response(
            [
                {"id": 1, "due_at": self._due_at(5), "submission": None},  # ✓
                {"id": 2, "due_at": self._due_at(-1), "submission": None},  # past
                {"id": 3, "due_at": None, "submission": None},  # no due date
                {"id": 4, "due_at": self._due_at(5), "submission": {"submitted_at": submitted_at}},  # submitted
                {"id": 5, "due_at": self._due_at(35), "submission": None},  # beyond horizon
            ]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert len(result) == 1
        assert result[0]["id"] == 1

    def test_override_injects_due_date_for_undated_assignment(self, client):
        """An assignment in the undated bucket is pulled in and scheduled via override."""
        override_date = (datetime.now(timezone.utc) + timedelta(days=10)).strftime("%Y-%m-%d")
        # First call: upcoming bucket returns nothing
        # Second call: undated bucket returns the overridden assignment
        client.session.get.side_effect = [
            _make_response([]),                                          # upcoming
            _make_response([{"id": 99, "due_at": None, "submission": None}]),  # undated
        ]
        result = client.get_assignments(
            course_id=101,
            horizon_days=28,
            overrides={"99": override_date},
        )
        assert len(result) == 1
        assert result[0]["id"] == 99
        assert override_date in result[0]["due_at"]

    def test_override_ignored_when_override_date_beyond_horizon(self, client):
        """Override dates that fall outside the horizon are still excluded."""
        far_date = (datetime.now(timezone.utc) + timedelta(days=60)).strftime("%Y-%m-%d")
        client.session.get.side_effect = [
            _make_response([]),
            _make_response([{"id": 99, "due_at": None, "submission": None}]),
        ]
        result = client.get_assignments(
            course_id=101,
            horizon_days=28,
            overrides={"99": far_date},
        )
        assert result == []

    def test_no_overrides_makes_only_one_api_call(self, client):
        """Without overrides, only the upcoming bucket is queried."""
        client.session.get.return_value = _make_response(
            [{"id": 1, "due_at": None, "submission": None}]
        )
        result = client.get_assignments(course_id=101, horizon_days=28)
        assert client.session.get.call_count == 1
        assert result == []


# ── get_undated_assignments ───────────────────────────────────────────────────

class TestGetUndatedAssignments:
    def test_returns_undated_unsubmitted_assignments(self, client):
        client.session.get.return_value = _make_response(
            [
                {"id": 1, "name": "No-date task", "due_at": None, "submission": None},
                {"id": 2, "name": "Another task", "due_at": None, "submission": {}},
            ]
        )
        result = client.get_undated_assignments(course_id=101)
        assert len(result) == 2

    def test_excludes_already_submitted(self, client):
        client.session.get.return_value = _make_response(
            [
                {"id": 1, "name": "Submitted", "due_at": None, "submission": {"submitted_at": "2026-06-01T10:00:00Z"}},
                {"id": 2, "name": "Not submitted", "due_at": None, "submission": None},
            ]
        )
        result = client.get_undated_assignments(course_id=101)
        assert len(result) == 1
        assert result[0]["id"] == 2

    def test_uses_undated_bucket_param(self, client):
        """Verify the correct Canvas API bucket is requested."""
        client.session.get.return_value = _make_response([])
        client.get_undated_assignments(course_id=101)
        call_params = client.session.get.call_args[1]["params"]
        assert call_params["bucket"] == "undated"



# ── get_announcements ─────────────────────────────────────────────────────────

class TestGetAnnouncements:
    def _posted_at(self, days_ago: int) -> str:
        dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_includes_recent_announcement(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "title": "Update", "posted_at": self._posted_at(3)}]
        )
        result = client.get_announcements(course_id=101, days=7)
        assert len(result) == 1

    def test_excludes_old_announcement(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "title": "Old News", "posted_at": self._posted_at(10)}]
        )
        result = client.get_announcements(course_id=101, days=7)
        assert result == []

    def test_excludes_announcement_with_no_date(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "title": "No date", "posted_at": None, "created_at": None}]
        )
        result = client.get_announcements(course_id=101, days=7)
        assert result == []

    def test_falls_back_to_created_at_when_posted_at_missing(self, client):
        client.session.get.return_value = _make_response(
            [{"id": 1, "title": "Fallback", "posted_at": None, "created_at": self._posted_at(2)}]
        )
        result = client.get_announcements(course_id=101, days=7)
        assert len(result) == 1


# ── strip_html ────────────────────────────────────────────────────────────────

class TestStripHtml:
    def test_strips_paragraph_tags(self):
        result = CanvasClient.strip_html("<p>Hello World</p>")
        assert result == "Hello World"

    def test_strips_nested_tags(self):
        result = CanvasClient.strip_html("<p><strong>Bold</strong> and <em>italic</em></p>")
        assert "Bold" in result
        assert "italic" in result
        assert "<" not in result

    def test_empty_string_returns_empty(self):
        assert CanvasClient.strip_html("") == ""

    def test_none_returns_empty(self):
        assert CanvasClient.strip_html(None) == ""

    def test_plain_text_passthrough(self):
        result = CanvasClient.strip_html("No tags here")
        assert result == "No tags here"

    def test_complex_html_with_lists(self):
        html = "<ul><li>Item 1</li><li>Item 2</li></ul>"
        result = CanvasClient.strip_html(html)
        assert "Item 1" in result
        assert "Item 2" in result
        assert "<" not in result


# ── build_assignment_record ───────────────────────────────────────────────────

class TestBuildAssignmentRecord:
    def test_normalises_all_expected_fields(self, sample_course, sample_raw_assignment):
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_assignment_record(sample_raw_assignment, sample_course)

        assert record["id"] == sample_raw_assignment["id"]
        assert record["course_id"] == sample_course["id"]
        assert record["course_name"] == sample_course["name"]
        assert record["title"] == sample_raw_assignment["name"]
        assert record["due_at"] == sample_raw_assignment["due_at"]
        assert record["submission_type"] == "online_text_entry"
        assert record["points_possible"] == 20.0
        assert record["url"] == sample_raw_assignment["html_url"]
        # HTML should be stripped from description
        assert "<p>" not in record["description"]
        assert "sorting algorithms" in record["description"]

    def test_caps_description_at_3000_chars(self, sample_course):
        raw = {
            "id": 1,
            "name": "Long Task",
            "due_at": "2026-07-01T10:00:00Z",
            "submission_types": [],
            "html_url": "",
            "description": "x" * 5000,
        }
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_assignment_record(raw, sample_course)
        assert len(record["description"]) == 3000

    def test_handles_missing_optional_fields(self, sample_course):
        raw = {
            "id": 99,
            "name": "Minimal Assignment",
            "due_at": "2026-07-01T10:00:00Z",
        }
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_assignment_record(raw, sample_course)

        assert record["submission_type"] == ""
        assert record["points_possible"] is None
        assert record["url"] == ""
        assert record["description"] == ""


# ── build_announcement_record ─────────────────────────────────────────────────

class TestBuildAnnouncementRecord:
    def test_normalises_all_expected_fields(self, sample_course, sample_raw_announcement):
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_announcement_record(sample_raw_announcement, sample_course)

        assert record["id"] == sample_raw_announcement["id"]
        assert record["course_id"] == sample_course["id"]
        assert record["course_name"] == sample_course["name"]
        assert record["title"] == sample_raw_announcement["title"]
        assert record["url"] == sample_raw_announcement["html_url"]
        assert "<p>" not in record["body"]
        assert "Lecture notes" in record["body"]

    def test_caps_body_at_1000_chars(self, sample_course):
        raw = {
            "id": 2,
            "title": "Long Announcement",
            "posted_at": "2026-06-01T10:00:00Z",
            "message": "y" * 2000,
            "html_url": "",
        }
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_announcement_record(raw, sample_course)
        assert len(record["body"]) == 1000

    def test_falls_back_to_body_field_when_message_missing(self, sample_course):
        raw = {
            "id": 3,
            "title": "Fallback",
            "posted_at": "2026-06-01T10:00:00Z",
            "body": "<p>Body content here</p>",
            "html_url": "",
        }
        c = CanvasClient("https://canvas.example.com", "tok")
        record = c.build_announcement_record(raw, sample_course)
        assert "Body content here" in record["body"]

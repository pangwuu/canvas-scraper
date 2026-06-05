"""
canvas_client.py — Canvas LMS API client.

Handles authentication, pagination, and data normalisation for courses,
assignments, and announcements.
"""

from datetime import datetime, timezone, timedelta
from typing import Optional

import requests
from bs4 import BeautifulSoup


class CanvasClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
        )

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _get_paginated(self, url: str, params: Optional[dict] = None) -> list:
        """
        Fetch all pages from a Canvas paginated endpoint.
        Canvas signals the next page via a Link header with rel="next".
        """
        results = []
        while url:
            resp = self.session.get(url, params=params)
            resp.raise_for_status()
            results.extend(resp.json())
            # Params are baked into the next-page URL; don't re-send them.
            params = None
            url = None
            for part in resp.headers.get("Link", "").split(","):
                if 'rel="next"' in part:
                    url = part[part.index("<") + 1 : part.index(">")]
                    break
        return results

    @staticmethod
    def _parse_iso(dt_str: str) -> datetime:
        return datetime.fromisoformat(dt_str.replace("Z", "+00:00"))

    @staticmethod
    def strip_html(html: str) -> str:
        """Strip HTML tags and return plain text."""
        if not html:
            return ""
        return BeautifulSoup(html, "html.parser").get_text(separator=" ").strip()

    # ── Public API ────────────────────────────────────────────────────────────

    def validate_token(self) -> None:
        """Validate the API token by fetching the current user profile."""
        resp = self.session.get(f"{self.base_url}/api/v1/users/self")
        if resp.status_code == 401:
            raise ValueError(
                "Canvas API token is invalid or expired. "
                "Generate a new token in Canvas → Account → Settings → Approved Integrations."
            )
        resp.raise_for_status()

    def get_active_courses(self) -> list[dict]:
        """Return all currently enrolled, active courses."""
        courses = self._get_paginated(
            f"{self.base_url}/api/v1/courses",
            params={
                "enrollment_state": "active",
                "state[]": "available",
                "per_page": 100,
            },
        )
        # Drop courses without names or with date-restricted access
        return [
            c for c in courses
            if c.get("name") and not c.get("access_restricted_by_date")
        ]

    def get_assignments(
        self,
        course_id: int,
        horizon_days: int = 28,
        overrides: Optional[dict] = None,
    ) -> list[dict]:
        """
        Return assignments due within the next horizon_days.
        Excludes already-submitted assignments.
        Assignments with no due_at are included if an override date is present in `overrides`
        (mapping str(assignment_id) -> 'YYYY-MM-DD').
        """
        overrides = overrides or {}
        now = datetime.now(timezone.utc)
        cutoff = now + timedelta(days=horizon_days)

        # Fetch assignments that already have a due date ("upcoming" bucket)
        assignments = self._get_paginated(
            f"{self.base_url}/api/v1/courses/{course_id}/assignments",
            params={
                "per_page": 100,
                "order_by": "due_at",
                "bucket": "upcoming",
                "include[]": "submission",
            },
        )

        # If we have overrides, also fetch undated assignments from Canvas
        # (they never appear in the "upcoming" bucket regardless of overrides)
        if overrides:
            undated = self._get_paginated(
                f"{self.base_url}/api/v1/courses/{course_id}/assignments",
                params={
                    "per_page": 100,
                    "bucket": "undated",
                    "include[]": "submission",
                },
            )
            # Only pull in the ones we actually have an override for
            override_ids = set(overrides.keys())
            assignments += [a for a in undated if str(a["id"]) in override_ids]

        result = []
        for a in assignments:
            due_at = a.get("due_at")

            # Apply manual override if no due date is set
            if not due_at:
                override_date = overrides.get(str(a["id"]))
                if override_date:
                    # Inject end-of-day UTC so scheduler treats it as a real deadline
                    a["due_at"] = f"{override_date}T23:59:00+00:00"
                    due_at = a["due_at"]
                else:
                    continue

            due_dt = self._parse_iso(due_at)
            if not (now < due_dt <= cutoff):
                continue

            # Exclude already-submitted assignments
            submission = a.get("submission") or {}
            if submission.get("submitted_at"):
                continue

            result.append(a)

        return result

    def get_undated_assignments(self, course_id: int) -> list[dict]:
        """
        Return assignments that have no due date set.
        Excludes already-submitted assignments.
        """
        assignments = self._get_paginated(
            f"{self.base_url}/api/v1/courses/{course_id}/assignments",
            params={
                "per_page": 100,
                "bucket": "undated",
                "include[]": "submission",
            },
        )
        return [
            a for a in assignments
            if not (a.get("submission") or {}).get("submitted_at")
        ]

    def get_announcements(self, course_id: int, days: int = 7) -> list[dict]:
        """Return announcements posted within the last `days` days."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

        announcements = self._get_paginated(
            f"{self.base_url}/api/v1/courses/{course_id}/discussion_topics",
            params={
                "only_announcements": True,
                "per_page": 100,
                "order_by": "recent_activity",
            },
        )

        result = []
        for a in announcements:
            posted_at = a.get("posted_at") or a.get("created_at")
            if not posted_at:
                continue
            if self._parse_iso(posted_at) >= cutoff:
                result.append(a)

        return result

    # ── Record builders ───────────────────────────────────────────────────────

    def build_assignment_record(self, assignment: dict, course: dict) -> dict:
        """Normalise a raw Canvas assignment into a clean record."""
        description_raw = assignment.get("description") or ""
        description_text = self.strip_html(description_raw)

        return {
            "id": assignment["id"],
            "course_id": course["id"],
            "course_name": course["name"],
            "title": assignment["name"],
            "due_at": assignment["due_at"],
            "submission_type": ", ".join(assignment.get("submission_types") or []),
            "points_possible": assignment.get("points_possible"),
            "url": assignment.get("html_url", ""),
            # Cap description at 3000 chars to keep LLM context manageable
            "description": description_text[:3000],
        }

    def build_announcement_record(self, announcement: dict, course: dict) -> dict:
        """Normalise a raw Canvas announcement into a clean record."""
        body_raw = announcement.get("message") or announcement.get("body") or ""
        body_text = self.strip_html(body_raw)

        return {
            "id": announcement["id"],
            "course_id": course["id"],
            "course_name": course["name"],
            "title": announcement["title"],
            "posted_at": announcement.get("posted_at") or announcement.get("created_at"),
            "body": body_text[:1000],
            "url": announcement.get("html_url", ""),
        }

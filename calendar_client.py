"""
calendar_client.py — Google Calendar integration.

OAuth 2.0 flow:
  - First run: opens browser for consent, saves refresh token to token.json
  - Subsequent runs: loads token.json and refreshes silently
  - token.json can be deleted to force re-authentication

Idempotency:
  - Before creating an event, checks whether an event with the same title
    already exists on that date. Skips if found.
"""

from datetime import datetime, timedelta
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/calendar"]
TOKEN_PATH = Path("token.json")


def authenticate(credentials_path: str):
    """
    Authenticate via OAuth 2.0 and return an authorised Calendar service.

    - First run: opens browser consent screen, saves token.json
    - Subsequent runs: loads and auto-refreshes token.json
    """
    creds = None

    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            cred_path = Path(credentials_path)
            if not cred_path.exists():
                raise FileNotFoundError(
                    f"Google credentials file not found: {credentials_path}\n"
                    "Download it from Google Cloud Console → APIs & Services → "
                    "Credentials → OAuth 2.0 Client ID (Desktop app) → Download JSON."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_PATH, "w") as f:
            f.write(creds.to_json())

    return build("calendar", "v3", credentials=creds)


def _event_exists(service, title: str, event_date: str) -> bool:
    """
    Return True if a Calendar event with exactly this title already exists on event_date.
    event_date must be an ISO date string (YYYY-MM-DD).
    """
    result = service.events().list(
        calendarId="primary",
        timeMin=f"{event_date}T00:00:00Z",
        timeMax=f"{event_date}T23:59:59Z",
        q=title,
        singleEvents=True,
    ).execute()

    return any(e.get("summary") == title for e in result.get("items", []))


def create_event(
    service,
    entry: dict,
    window_start: str,
    timezone: str,
    dry_run: bool = False,
) -> dict | None:
    """
    Create a Google Calendar event for a single schedule entry.

    Args:
        service:        Authorised Calendar service
        entry:          {date, course, task, hours, url}
        window_start:   "HH:MM" string for the start of the study block
        timezone:       IANA timezone string (e.g. "Australia/Sydney")
        dry_run:        If True, prints intent without creating the event

    Returns:
        The created event resource, or None (on skip/dry-run).
    """
    title = f"[{entry['course']}] {entry['task']}"
    event_date = entry["date"]
    hours = entry["hours"]

    h, m = map(int, window_start.split(":"))
    start_dt = datetime.strptime(event_date, "%Y-%m-%d").replace(hour=h, minute=m)
    end_dt = start_dt + timedelta(hours=hours)

    if dry_run:
        print(
            f"  [DRY RUN] Would create: '{title}' on {event_date} "
            f"{start_dt.strftime('%H:%M')}–{end_dt.strftime('%H:%M')}"
        )
        return None

    if _event_exists(service, title, event_date):
        print(f"  [SKIP] Already exists: '{title}' on {event_date}")
        return None

    event_body = {
        "summary": title,
        "description": entry.get("url", ""),
        "start": {"dateTime": start_dt.isoformat(), "timeZone": timezone},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": timezone},
    }

    return service.events().insert(calendarId="primary", body=event_body).execute()


def sync_schedule(
    schedule: list[dict],
    config: dict,
    dry_run: bool = False,
) -> int:
    """
    Authenticate and sync all schedule entries to Google Calendar.
    Returns the number of events created (or that would be created in dry-run mode).
    """
    credentials_path = config["google_credentials_path"]
    window_start = config.get("daily_study_window_start", "09:00")
    tz = config.get("timezone", "Australia/Sydney")

    service = authenticate(credentials_path)
    created = 0

    for entry in schedule:
        try:
            result = create_event(service, entry, window_start, tz, dry_run=dry_run)
            if result:
                print(f"  [CREATED] '{entry['task']}' on {entry['date']}")
                created += 1
            elif dry_run:
                created += 1  # Count dry-run intents too
        except HttpError as e:
            print(f"  [ERROR] Failed to create event for '{entry['task']}': {e}")

    return created

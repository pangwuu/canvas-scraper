# Canvas Study Agent

A CLI agent that connects to your Canvas LMS account, surfaces upcoming assignments and announcements, estimates study effort using Claude, builds a personalised study schedule, and syncs it to Google Calendar.

---

## Features

- Fetches all assignments due within the next 28 days across all enrolled courses
- Fetches announcements from the last 7 days
- Deduplicates across runs — only surfaces items you haven't seen before
- Estimates per-assignment effort using Claude, based on the actual assignment description
- Groups items by urgency (due within 3 / 7 / 28 days) in a concise AI-generated summary
- Builds a deterministic day-by-day study schedule (code logic, not LLM)
- Writes a human-readable study plan via Claude
- Syncs study blocks to Google Calendar (idempotent — won't duplicate events)

---

## Prerequisites

- Python 3.11+
- An Anthropic API key
- A Canvas account with API access
- A Google Cloud project with the Calendar API enabled (for calendar sync)

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` with your credentials:

| Variable | Description |
|---|---|
| `CANVAS_API_TOKEN` | Your Canvas personal access token (see below) |
| `CANVAS_BASE_URL` | Your Canvas instance URL, e.g. `https://canvas.instructure.com` |
| `ANTHROPIC_API_KEY` | Your Anthropic API key from [console.anthropic.com](https://console.anthropic.com) |
| `GOOGLE_CREDENTIALS_PATH` | Path to your Google OAuth 2.0 credentials JSON (see below) |

### 3. Configure study hours

```bash
cp config.example.json config.json
```

Edit `config.json`:

```json
{
  "study_hours_per_day": {
    "monday": 3,
    "tuesday": 2,
    "wednesday": 3,
    "thursday": 2,
    "friday": 1,
    "saturday": 4,
    "sunday": 4
  },
  "daily_study_window_start": "09:00",
  "planning_horizon_days": 28,
  "default_hours_per_assignment": 2,
  "claude_model": "claude-3-5-sonnet-20241022",
  "timezone": "Australia/Sydney"
}
```

| Key | Description |
|---|---|
| `study_hours_per_day` | Available study hours per day of the week |
| `daily_study_window_start` | Start time for Calendar events (24h format, e.g. `"09:00"`) |
| `planning_horizon_days` | How many days ahead to fetch assignments (default: 28) |
| `default_hours_per_assignment` | Fallback effort estimate if the assignment has no description |
| `claude_model` | Claude model to use |
| `timezone` | IANA timezone for Calendar events (e.g. `"Australia/Sydney"`) |

---

## Generating a Canvas API Token

1. Log in to Canvas and go to **Account → Settings**
2. Scroll to **Approved Integrations**
3. Click **+ New Access Token**
4. Give it a name and click **Generate Token**
5. Copy the token — it won't be shown again

---

## Setting Up Google Calendar OAuth

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a new project (or select an existing one)
3. Enable the **Google Calendar API**: APIs & Services → Library → search "Google Calendar API"
4. Create credentials: APIs & Services → Credentials → **+ Create Credentials** → OAuth 2.0 Client ID
   - Application type: **Desktop app**
5. Download the JSON file and set `GOOGLE_CREDENTIALS_PATH` in `.env` to its path
6. Add your Google account as a test user: OAuth consent screen → Test users

On first run, the agent will open a browser tab for you to authorise access. The refresh token is saved to `token.json` — subsequent runs are silent.

---

## Usage

```bash
# Full pipeline: summary + schedule + calendar sync
python main.py

# Skip Calendar; generate summary and study plan only
python main.py --no-calendar

# Summary only (no schedule, no calendar)
python main.py --summary-only

# See what Calendar events would be created, without writing them
python main.py --dry-run

# Force re-process all items (ignore state.json)
python main.py --force
```

---

## Output Files

| File | Description |
|---|---|
| `state.json` | Tracks seen item IDs for deduplication. Delete to reset. |
| `last_summary.txt` | Raw LLM summary output from the last run |
| `schedule.json` | Raw schedule data: `[{date, course, task, hours, url}]` |
| `study_plan.txt` | Human-readable day-by-day study plan |
| `token.json` | Google OAuth refresh token (auto-generated on first run) |

---

## Running on a Schedule (cron)

To run the agent every morning at 7 AM:

```bash
crontab -e
```

Add:

```cron
0 7 * * * cd /path/to/canvas-study-agent && /path/to/python main.py --no-calendar >> run.log 2>&1
```

Find your Python path with `which python3`.

---

## Resetting State

Delete `state.json` to make the agent treat everything as new on the next run:

```bash
rm state.json
```

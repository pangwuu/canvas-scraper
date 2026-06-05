"""
summariser.py — All Gemini interactions: effort estimation, summary, and plan narration.

Three distinct calls:
  1. estimate_effort()     — per new assignment, uses description to estimate hours
  2. summarise_new_items() — produces the urgency-grouped summary
  3. format_study_plan()   — converts raw schedule JSON into human-readable prose
"""

from collections import defaultdict
from datetime import datetime, timezone

from google import genai


# ── Effort estimation ─────────────────────────────────────────────────────────

def estimate_effort(
    client: genai.Client,
    assignment: dict,
    default_hours: float,
    model: str,
) -> float:
    """
    Ask Gemini to estimate effort (hours) for an assignment based on its description.

    Falls back to default_hours if:
      - The description field is empty or trivially short
      - The LLM returns an unparseable response
      - The API call fails for any reason
    """
    description = (assignment.get("description") or "").strip()

    # If there's nothing substantive to reason from, skip the API call
    if len(description) < 50:
        return default_hours

    prompt = f"""You are estimating study effort for a university assignment.

Assignment: {assignment['title']}
Course: {assignment['course_name']}
Points possible: {assignment.get('points_possible', 'unknown')}
Submission type: {assignment.get('submission_type', 'unknown')}

Assignment description:
{description}

Based on the description above, estimate how many hours a typical university student \
would need to complete this assignment from scratch. Account for reading, research, \
drafting, editing, and submission.

Respond with ONLY a single number (decimals allowed, e.g. 3 or 4.5). No explanation."""

    try:
        response = client.models.generate_content(model=model, contents=prompt)
        raw = response.text.strip()
        hours = float(raw)
        # Sanity clamp: 0.5h minimum, 40h maximum
        return max(0.5, min(40.0, hours))
    except Exception:
        return default_hours


# ── Summary generation ────────────────────────────────────────────────────────

def summarise_new_items(
    client: genai.Client,
    assignments: list[dict],
    announcements: list[dict],
    model: str,
) -> str:
    """
    Generate an urgency-grouped summary of new assignments and announcements.
    Returns the literal string "No new items since last run." if both lists are empty.
    """
    if not assignments and not announcements:
        return "No new items since last run."

    now = datetime.now(timezone.utc)

    assignment_lines = []
    for a in assignments:
        due_dt = datetime.fromisoformat(a["due_at"].replace("Z", "+00:00"))
        days_until = (due_dt - now).days
        estimated = a.get("estimated_hours", "?")
        assignment_lines.append(
            f"- [{a['course_name']}] {a['title']}"
            f" | Due: {due_dt.strftime('%a %d %b %Y')} ({days_until} days)"
            f" | Points: {a.get('points_possible', '?')}"
            f" | Estimated effort: {estimated}h"
            f" | URL: {a['url']}"
        )

    announcement_lines = []
    for ann in announcements:
        announcement_lines.append(
            f"- [{ann['course_name']}] {ann['title']}"
            f" | Posted: {ann['posted_at']}"
            f" | {ann['body'][:500]}"
            f" | URL: {ann['url']}"
        )

    assignments_text = "\n".join(assignment_lines) if assignment_lines else "None"
    announcements_text = "\n".join(announcement_lines) if announcement_lines else "None"

    prompt = f"""You are a study assistant summarising new Canvas activity for a university student.

Today's date: {now.strftime('%A, %d %B %Y')}

NEW ASSIGNMENTS:
{assignments_text}

NEW ANNOUNCEMENTS:
{announcements_text}

Instructions:
- Group assignments into these sections (omit empty sections):
    🔴 Due within 3 days
    🟡 Due within 7 days
    🟢 Due within 28 days
- For each assignment: state the course, task name, due date, estimated effort, \
and a one-line description of what action is required.
- For announcements: state the course, title, and a one-sentence summary of the key message.
- If there is nothing new, state "No new items since last run."
- Use plain text. Minimal markdown. Be concise and actionable."""

    response = client.models.generate_content(model=model, contents=prompt)
    return response.text.strip()


# ── Study plan narration ──────────────────────────────────────────────────────

def format_study_plan(
    client: genai.Client,
    schedule: list[dict],
    model: str,
) -> str:
    """
    Convert a raw schedule (list of {date, course, task, hours}) into a
    friendly day-by-day narrative. Gemini is used purely for prose formatting;
    the scheduling logic is already done.
    """
    if not schedule:
        return "No study sessions to schedule."

    by_date: dict[str, list] = defaultdict(list)
    for entry in schedule:
        by_date[entry["date"]].append(entry)

    schedule_text = ""
    for date_str in sorted(by_date.keys()):
        entries = by_date[date_str]
        schedule_text += f"\n{date_str}:\n"
        for e in entries:
            schedule_text += f"  - [{e['course']}] {e['task']} — {e['hours']}h\n"

    prompt = f"""You are a supportive study coach. Convert the raw study schedule below \
into a friendly, motivating day-by-day plan.

SCHEDULE:
{schedule_text}

For each day that has study sessions, write a short paragraph (2–4 sentences) covering:
- What to work on and for how long
- A practical tip or motivation relevant to the specific tasks

Use the actual course and task names. Keep the tone encouraging but professional."""

    response = client.models.generate_content(model=model, contents=prompt)
    return response.text.strip()

"""
state_manager.py — Persists seen item IDs to avoid re-processing on subsequent runs.

State file: state.json (in the working directory)
Deleting state.json resets the agent to first-run behaviour.
"""

import json
from pathlib import Path

STATE_PATH = Path("state.json")


def load_state() -> dict:
    """
    Load state from state.json.
    Returns an empty state dict if the file doesn't exist (first run).
    """
    if not STATE_PATH.exists():
        return {"seen_assignment_ids": [], "seen_announcement_ids": []}

    with open(STATE_PATH) as f:
        return json.load(f)


def filter_new_items(items: list[dict], seen_ids: list) -> list[dict]:
    """Return only items whose IDs are not in the seen set."""
    seen_set = {str(i) for i in seen_ids}
    return [item for item in items if str(item["id"]) not in seen_set]


def save_state(
    state: dict,
    new_assignments: list[dict],
    new_announcements: list[dict],
) -> None:
    """Merge new item IDs into the existing state and persist to disk."""
    seen_assignments = set(str(i) for i in state.get("seen_assignment_ids", []))
    seen_announcements = set(str(i) for i in state.get("seen_announcement_ids", []))

    for a in new_assignments:
        seen_assignments.add(str(a["id"]))
    for ann in new_announcements:
        seen_announcements.add(str(ann["id"]))

    updated = {
        "seen_assignment_ids": sorted(seen_assignments),
        "seen_announcement_ids": sorted(seen_announcements),
    }

    with open(STATE_PATH, "w") as f:
        json.dump(updated, f, indent=2)

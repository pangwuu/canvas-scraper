"""
main.py — Canvas Study Agent entry point.

Pipeline:
  1. Load config + validate Canvas token
  2. Fetch active courses (filtered by watched_course_ids allowlist if set)
  3. Fetch assignments (due within horizon) and announcements (last 7 days)
  4. Deduplicate against state.json
  5. Estimate effort per new assignment via Gemini (from description)
  6. Generate urgency-grouped summary via Gemini
  7. Persist state.json
  8. Build deterministic study schedule (code-only)
  9. Format schedule as prose via Gemini
  10. Sync schedule to Google Calendar

Flags:
  --dry-run       Run everything; print Calendar events that would be created without writing them.
  --force         Ignore state.json; treat all items as new.
  --no-calendar   Skip Google Calendar sync entirely.
  --summary-only  Stop after summary; skip schedule generation and calendar.
  --manual        Show the formatted study plan and prompt for confirmation before syncing to
                  Google Calendar. Has no effect when combined with --dry-run (dry-run never
                  writes to Calendar regardless).
  --list-courses  Interactive course selection: lists all active courses and saves your
                  allowlist to config.json, then exits.
  --debug         Verbose output: config values, per-stage timing, raw API details.

Errors in any stage are caught and reported without crashing the entire run.
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from google import genai
from rich.console import Console
from rich.rule import Rule

from config import load_config
from canvas_client import CanvasClient
from state_manager import load_state, filter_new_items, save_state
from summariser import estimate_effort, summarise_new_items, format_study_plan
from scheduler import build_schedule, save_schedule
from calendar_client import sync_schedule

console = Console()
CONFIG_PATH = Path("config.json")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _divider(title: str) -> None:
    console.print()
    console.print(Rule(f"[bold]{title}[/bold]", style="cyan"))


def _dbg(debug: bool, msg: str) -> None:
    """Print a debug-only timestamped log line."""
    if debug:
        console.log(f"[dim]{msg}[/dim]")


def _elapsed(start: float) -> str:
    return f"{time.perf_counter() - start:.2f}s"


def _save_watched_ids(ids: list[int]) -> None:
    """Write watched_course_ids back into config.json, preserving all other keys."""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH) as f:
            data = json.load(f)
    else:
        data = {}
    data["watched_course_ids"] = ids
    with open(CONFIG_PATH, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")  # trailing newline


def _save_due_date_overrides(overrides: dict) -> None:
    """Write due_date_overrides back into config.json, preserving all other keys."""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH) as f:
            data = json.load(f)
    else:
        data = {}
    data["due_date_overrides"] = overrides
    with open(CONFIG_PATH, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


# ── Interactive course selection ──────────────────────────────────────────────

def _run_list_courses(config: dict) -> None:
    """
    Fetch all active courses, show them numbered, prompt for an allowlist,
    save to config.json, and exit.
    """
    canvas = CanvasClient(config["canvas_base_url"], config["canvas_api_token"])

    try:
        canvas.validate_token()
    except Exception as e:
        console.print(f"[red][AUTH ERROR][/red] {e}")
        sys.exit(1)

    with console.status("[bold cyan]Fetching your Canvas courses…[/bold cyan]"):
        try:
            courses = canvas.get_active_courses()
        except Exception as e:
            console.print(f"[red][CANVAS ERROR][/red] Could not fetch courses: {e}")
            sys.exit(1)

    if not courses:
        console.print("[yellow]No active courses found.[/yellow]")
        sys.exit(0)

    console.print()
    console.print(Rule("[bold]Your Canvas Courses[/bold]", style="cyan"))
    for i, c in enumerate(courses, start=1):
        console.print(f"  [bold cyan]{i:2}.[/bold cyan] [dim][{c['id']}][/dim] {c['name']}")
    console.print()

    # Ask whether to watch everything
    console.print("Watch [bold]all[/bold] courses? \\[Y/n]: ", end="")
    try:
        watch_all = input().strip().lower()
    except (EOFError, KeyboardInterrupt):
        console.print()
        watch_all = "y"

    if watch_all in ("", "y"):
        _save_watched_ids([])
        console.print(
            f"\n[green]✓[/green] Watching [bold]all {len(courses)}[/bold] courses. "
            "Saved to config.json."
        )
        sys.exit(0)

    # Let the user pick by number
    console.print(
        "\nEnter the [bold]numbers[/bold] of courses to watch "
        "(comma-separated, e.g. [cyan]1,3[/cyan]): ",
        end="",
    )
    try:
        raw = input().strip()
    except (EOFError, KeyboardInterrupt):
        console.print("\n[yellow]Cancelled — no changes saved.[/yellow]")
        sys.exit(0)

    selected_ids: list[int] = []
    invalid: list[str] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            idx = int(token)
            if 1 <= idx <= len(courses):
                selected_ids.append(courses[idx - 1]["id"])
            else:
                invalid.append(token)
        except ValueError:
            invalid.append(token)

    if invalid:
        console.print(f"[yellow]Ignored invalid entries:[/yellow] {', '.join(invalid)}")

    if not selected_ids:
        console.print("[red]No valid courses selected — no changes saved.[/red]")
        sys.exit(1)

    _save_watched_ids(selected_ids)

    selected_names = [c["name"] for c in courses if c["id"] in selected_ids]
    console.print(f"\n[green]✓[/green] Watching [bold]{len(selected_ids)}[/bold] course(s):")
    for name in selected_names:
        console.print(f"  • {name}")
    console.print("\nSaved to config.json. Run without [cyan]--list-courses[/cyan] to use your selection.")
    sys.exit(0)


# ── Manual due-date assignment ────────────────────────────────────────────────

def _run_set_dates(config: dict) -> None:
    """
    Fetch undated assignments from watched courses, prompt for a due date per
    assignment, and save the mapping to config.json under due_date_overrides.
    """
    canvas = CanvasClient(config["canvas_base_url"], config["canvas_api_token"])
    watched_ids: list[int] = config.get("watched_course_ids", [])
    existing: dict = config.get("due_date_overrides", {})

    try:
        canvas.validate_token()
    except Exception as e:
        console.print(f"[red][AUTH ERROR][/red] {e}")
        sys.exit(1)

    with console.status("[bold cyan]Fetching courses…[/bold cyan]"):
        try:
            courses = canvas.get_active_courses()
        except Exception as e:
            console.print(f"[red][CANVAS ERROR][/red] {e}")
            sys.exit(1)

    if watched_ids:
        courses = [c for c in courses if c["id"] in watched_ids]

    # Collect undated assignments across all watched courses
    undated: list[tuple[dict, dict]] = []  # (course, raw_assignment)
    for course in courses:
        with console.status(f"[bold cyan]Fetching undated: [/bold cyan][cyan]{course['name']}[/cyan]…"):
            try:
                raw = canvas.get_undated_assignments(course["id"])
                for a in raw:
                    undated.append((course, a))
            except Exception as e:
                console.print(f"  [yellow][WARN][/yellow] {course['name']}: {e}")

    if not undated:
        console.print("[green]✓[/green] No undated assignments found in your watched courses.")
        sys.exit(0)

    console.print()
    console.print(Rule("[bold]Undated Assignments[/bold]", style="cyan"))
    for i, (course, a) in enumerate(undated, start=1):
        current = existing.get(str(a["id"]))
        suffix = f" [dim](current override: {current})[/dim]" if current else ""
        console.print(
            f"  [bold cyan]{i:2}.[/bold cyan] [dim][{course['name']}][/dim] {a['name']}{suffix}"
        )

    console.print(
        "\nEnter a due date for each ([bold]YYYY-MM-DD[/bold]), "
        "or press [bold]Enter[/bold] to skip."
    )
    console.print()

    new_overrides = dict(existing)  # start cumulative from existing
    changed = 0

    for course, a in undated:
        aid = str(a["id"])
        current = existing.get(aid, "")
        label = f"  [cyan]{a['name'][:55]}[/cyan]"
        if current:
            label += f" [dim]({current})[/dim]"
        label += ": "
        console.print(label, end="")

        try:
            raw_date = input().strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break

        if not raw_date:
            continue

        try:
            datetime.strptime(raw_date, "%Y-%m-%d")
        except ValueError:
            console.print("  [yellow]Invalid format — expected YYYY-MM-DD. Skipping.[/yellow]")
            continue

        new_overrides[aid] = raw_date
        changed += 1

    if changed:
        _save_due_date_overrides(new_overrides)
        console.print(
            f"\n[green]✓[/green] Saved [bold]{changed}[/bold] due date override(s) to config.json."
        )
    else:
        console.print("\n[dim]No changes saved.[/dim]")

    sys.exit(0)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Canvas Study Agent — fetches assignments, summarises with AI, and schedules study sessions."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the full pipeline but print Calendar events instead of creating them.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore state.json and treat all fetched items as new.",
    )
    parser.add_argument(
        "--no-calendar",
        action="store_true",
        help="Skip Google Calendar sync entirely (summary + plan only).",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Fetch and summarise only; skip plan generation and calendar.",
    )
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Prompt for confirmation after displaying the study plan before syncing to Google Calendar.",
    )
    parser.add_argument(
        "--list-courses",
        action="store_true",
        help="Interactively select which courses to watch and save the allowlist to config.json.",
    )
    parser.add_argument(
        "--set-dates",
        action="store_true",
        help="Interactively assign due dates to undated assignments and save overrides to config.json.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Verbose output: config values, per-stage timing, raw API details.",
    )
    args = parser.parse_args()
    dbg = args.debug  # shorthand

    # ── 1. Config ─────────────────────────────────────────────────────────────
    t0 = time.perf_counter()
    try:
        config = load_config()
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red][CONFIG ERROR][/red] {e}")
        sys.exit(1)

    if dbg:
        console.log("[bold]Debug mode active[/bold]")
        # Show config, redacting sensitive keys
        safe = {
            k: ("***" if "token" in k or "key" in k or "secret" in k else v)
            for k, v in config.items()
        }
        console.log(f"Config: {safe}")

    model: str = config.get("gemini_model", "gemini-3.1-flash-lite")
    default_hours: float = config.get("default_hours_per_assignment", 2.0)
    watched_ids: list[int] = config.get("watched_course_ids", [])

    # ── --list-courses: interactive setup, then exit ───────────────────────────
    if args.list_courses:
        _run_list_courses(config)
        return  # sys.exit called inside, but kept for clarity

    # ── --set-dates: interactive due-date override, then exit ─────────────────
    if args.set_dates:
        _run_set_dates(config)
        return

    claude = genai.Client(api_key=config["gemini_api_key"])
    canvas = CanvasClient(config["canvas_base_url"], config["canvas_api_token"])

    # ── 2. Validate Canvas token ──────────────────────────────────────────────
    t = time.perf_counter()
    with console.status("[bold cyan]Validating Canvas token…[/bold cyan]"):
        try:
            canvas.validate_token()
        except Exception as e:
            console.print(f"[red][AUTH ERROR][/red] {e}")
            sys.exit(1)
    _dbg(dbg, f"Token validated ({_elapsed(t)})")

    # ── 3. Fetch courses ──────────────────────────────────────────────────────
    t = time.perf_counter()
    with console.status("[bold cyan]Fetching courses…[/bold cyan]"):
        try:
            courses = canvas.get_active_courses()
        except Exception as e:
            console.print(f"[red][CANVAS ERROR][/red] Could not fetch courses: {e}")
            sys.exit(1)
    _dbg(dbg, f"Fetched {len(courses)} course(s) from Canvas ({_elapsed(t)})")

    if not courses:
        console.print("[yellow]No active courses found. Nothing to do.[/yellow]")
        sys.exit(0)

    # ── Course allowlist filter ───────────────────────────────────────────────
    if watched_ids:
        all_count = len(courses)
        courses = [c for c in courses if c["id"] in watched_ids]
        console.print(
            f"  [dim]Allowlist active:[/dim] watching [bold]{len(courses)}[/bold] of "
            f"{all_count} courses  [dim](configure with --list-courses)[/dim]"
        )
        if not courses:
            console.print("[yellow]No watched courses found in Canvas. Update your allowlist with --list-courses.[/yellow]")
            sys.exit(0)
    else:
        console.print(f"  [bold]{len(courses)}[/bold] active course(s):")

    for c in courses:
        console.print(f"    [cyan]•[/cyan] [dim][{c['id']}][/dim] {c['name']}")

    # ── 4. Fetch assignments and announcements ────────────────────────────────
    horizon: int = config.get("planning_horizon_days", 28)
    overrides: dict = config.get("due_date_overrides", {})
    all_assignments: list[dict] = []
    all_announcements: list[dict] = []

    for course in courses:
        t = time.perf_counter()
        with console.status(f"[bold cyan]Fetching [/bold cyan][cyan]{course['name']}[/cyan][bold cyan]…[/bold cyan]"):
            try:
                raw = canvas.get_assignments(course["id"], horizon, overrides=overrides)
                all_assignments.extend(canvas.build_assignment_record(a, course) for a in raw)
                _dbg(dbg, f"  {course['name']}: {len(raw)} assignment(s) ({_elapsed(t)})")
            except Exception as e:
                console.print(f"  [yellow][WARN][/yellow] Assignments for '{course['name']}': {e}")

            try:
                raw_ann = canvas.get_announcements(course["id"], days=7)
                all_announcements.extend(canvas.build_announcement_record(a, course) for a in raw_ann)
                _dbg(dbg, f"  {course['name']}: {len(raw_ann)} announcement(s)")
            except Exception as e:
                console.print(f"  [yellow][WARN][/yellow] Announcements for '{course['name']}': {e}")

    console.print(
        f"  Fetched: [bold]{len(all_assignments)}[/bold] assignment(s), "
        f"[bold]{len(all_announcements)}[/bold] announcement(s)"
    )

    # ── 5. Deduplication ──────────────────────────────────────────────────────
    state = load_state()

    if args.force:
        console.print("\n[dim]--force: treating all items as new.[/dim]")
        new_assignments = all_assignments
        new_announcements = all_announcements
    else:
        new_assignments = filter_new_items(all_assignments, state.get("seen_assignment_ids", []))
        new_announcements = filter_new_items(all_announcements, state.get("seen_announcement_ids", []))

    console.print(
        f"  New: [bold]{len(new_assignments)}[/bold] assignment(s), "
        f"[bold]{len(new_announcements)}[/bold] announcement(s)"
    )
    _dbg(dbg, f"Seen assignment IDs in state: {len(state.get('seen_assignment_ids', []))}")

    # ── 6. Effort estimation ──────────────────────────────────────────────────
    if new_assignments:
        for a in new_assignments:
            t = time.perf_counter()
            with console.status(f"[bold cyan]Estimating effort:[/bold cyan] {a['title'][:50]}…"):
                try:
                    hours = estimate_effort(claude, a, default_hours, model)
                    a["estimated_hours"] = hours
                    console.print(f"  [cyan]•[/cyan] {a['title']}: [bold]{hours}h[/bold]")
                    _dbg(dbg, f"  Effort for '{a['title']}': {hours}h ({_elapsed(t)})")
                    if dbg:
                        desc_preview = (a.get("description") or "")[:200]
                        console.log(f"  Description preview: {desc_preview!r}")
                except Exception as e:
                    a["estimated_hours"] = default_hours
                    console.print(
                        f"  [yellow][WARN][/yellow] Effort estimate failed for '{a['title']}': "
                        f"{e} — using {default_hours}h default"
                    )

    # ── 7. Summary ────────────────────────────────────────────────────────────
    t = time.perf_counter()
    with console.status("[bold cyan]Generating summary…[/bold cyan]"):
        try:
            summary = summarise_new_items(claude, new_assignments, new_announcements, model)
        except Exception as e:
            summary = f"[Summary generation failed: {e}]"
            console.print(f"  [yellow][WARN][/yellow] {e}")
    _dbg(dbg, f"Summary generated ({_elapsed(t)})")
    if dbg:
        console.log(f"Summary response ({len(summary)} chars): {summary[:200]!r}…")

    _divider("SUMMARY")
    console.print(summary)

    Path("last_summary.txt").write_text(summary, encoding="utf-8")
    console.print("\n[dim](Saved to last_summary.txt)[/dim]")

    # ── 8. Persist state ──────────────────────────────────────────────────────
    save_state(state, new_assignments, new_announcements)
    _dbg(dbg, f"State persisted to state.json")

    if args.summary_only:
        console.print("\n[dim]--summary-only: done.[/dim]")
        return

    # ── 9. Schedule generation ────────────────────────────────────────────────
    # Schedule ALL upcoming assignments (not just new ones) so the full picture is reflected.
    for a in all_assignments:
        a.setdefault("estimated_hours", default_hours)

    t = time.perf_counter()
    schedule: list[dict] = []
    with console.status("[bold cyan]Building study schedule…[/bold cyan]"):
        try:
            schedule, warnings = build_schedule(all_assignments, config)
            save_schedule(schedule)
        except Exception as e:
            console.print(f"  [red][ERROR][/red] Schedule generation failed: {e}")
    _dbg(dbg, f"Schedule built ({_elapsed(t)}): {len(schedule)} session(s)")

    if warnings:
        console.print("\n[yellow]Scheduling warnings:[/yellow]")
        for w in warnings:
            console.print(f"  {w}")

    if schedule:
        unique_days = len({e["date"] for e in schedule})
        console.print(
            f"  [bold]{len(schedule)}[/bold] session(s) across [bold]{unique_days}[/bold] day(s) "
            "[dim]→ saved to schedule.json[/dim]"
        )
        if dbg:
            for entry in schedule:
                console.log(f"  {entry['date']} [{entry['course']}] {entry['task']} {entry['hours']}h")

    # ── 10. Human-readable plan ───────────────────────────────────────────────
    if schedule:
        t = time.perf_counter()
        with console.status("[bold cyan]Formatting study plan…[/bold cyan]"):
            try:
                study_plan = format_study_plan(claude, schedule, model)
                Path("study_plan.txt").write_text(study_plan, encoding="utf-8")
            except Exception as e:
                study_plan = ""
                console.print(f"  [red][ERROR][/red] Plan formatting failed: {e}")
        _dbg(dbg, f"Plan formatted ({_elapsed(t)})")
        if dbg:
            console.log(f"Plan response ({len(study_plan)} chars): {study_plan[:200]!r}…")

        if study_plan:
            _divider("STUDY PLAN")
            console.print(study_plan)
            console.print("\n[dim](Saved to study_plan.txt)[/dim]")

    # ── 11. Google Calendar ───────────────────────────────────────────────────
    if args.no_calendar:
        console.print("\n[dim]--no-calendar: skipping Calendar sync.[/dim]")
        return

    if not schedule:
        console.print("\n[yellow]No sessions to sync to Calendar.[/yellow]")
        return

    if args.dry_run:
        console.print("\n[bold yellow][DRY RUN][/bold yellow] Calendar events that would be created:")
        for entry in schedule:
            console.print(
                f"  [cyan]•[/cyan] {entry['date']}  [{entry['course']}] {entry['task']} ({entry['hours']}h)"
            )
        return

    # ── Manual confirmation gate ──────────────────────────────────────────────
    if args.manual:
        console.print("\n" + "─" * 60)
        console.print("Import this plan to Google Calendar? [y/N]: ", end="")
        try:
            answer = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            console.print()
            answer = ""
        if answer != "y":
            console.print("[yellow]Skipping Calendar sync.[/yellow]")
            return

    t = time.perf_counter()
    with console.status("[bold cyan]Syncing to Google Calendar…[/bold cyan]"):
        try:
            created = sync_schedule(schedule, config, dry_run=False)
        except Exception as e:
            console.print(f"  [red][ERROR][/red] Calendar sync failed: {e}")
            created = 0
    _dbg(dbg, f"Calendar sync complete ({_elapsed(t)})")
    console.print(f"  [green]✓[/green] Done — [bold]{created}[/bold] event(s) created.")

    _dbg(dbg, f"Total pipeline time: {_elapsed(t0)}")


if __name__ == "__main__":
    main()

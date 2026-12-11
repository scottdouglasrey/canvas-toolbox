#!/usr/bin/env python3
"""Summarize recorded course changes from local history and change logs."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from pathlib import Path
import re
import sys

from _canvas_reconcile import _git
from _course_change_log import course_log, instant, notes, read_log


ACTIVITY = {
    "local": "Revised locally",
    "refresh": "Refreshed from Canvas",
    "initial": "Made the first local copy",
    "updated": "Updated in Canvas",
    "attempt": "Canvas update activity without a confirmed outcome",
}
LOG_KINDS = {"UPDATED": "updated", "UPDATE": "attempt", "UPDATE ATTEMPT": "attempt", "PULL": "refresh"}
SYNC_ENTRY = re.compile(r"^## \[([^\]\n]+)\][^\n]*\n_([^\n]+)_\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
INITIAL = re.compile(r"Initial pull from Canvas, \d{4}-\d{2}-\d{2}")
REFRESH = re.compile(r"Changes made in Canvas, pulled \d{4}-\d{2}-\d{2}")


def _text(value: str) -> str:
    return re.sub(r"([\\\[\]*_`])", r"\\\1", escape(" ".join(value.split()), quote=False))


def _categories(paths: list[str]) -> set[str]:
    categories = set()
    for path in map(Path, paths):
        if len(path.parts) < 2 or ".." in path.parts or path.parts[0] not in {"course", "course_src"}:
            continue
        if path.name == "_module.json":
            category = "module structure"
        elif path == Path("course/_course.json"):
            category = "course settings"
        elif path.parent == Path("course") and path.stem.lstrip("_") in {"homepage", "syllabus"}:
            category = path.stem.lstrip("_")
        else:
            category = {".html": "course pages", ".json": "course item details", ".md": "authoring drafts"}.get(
                path.suffix, "course materials")
        categories.add(category)
    return categories


def _git_activity(revisions: str):
    log = _git("log", "--format=%x00%ct%x00%s", "--name-only", "--no-renames", "-z",
               revisions, "--", "course", "course_src")
    for record in log.removeprefix("\0").split("\0\0"):
        if not record.strip("\0"):
            continue
        stamp, subject, *paths = record.split("\0")
        action = "initial" if INITIAL.fullmatch(subject) else "refresh" if REFRESH.fullmatch(subject) else "local"
        if paths:
            paths[0] = paths[0].removeprefix("\n")
        yield datetime.fromtimestamp(int(stamp), timezone.utc), action, _categories(paths)


def _sync_activity(markdown: str):
    for kind, timestamp, entries in SYNC_ENTRY.findall(markdown):
        if kind not in LOG_KINDS:
            continue
        if timestamp.endswith(" UTC"):
            timestamp = timestamp.removesuffix(" UTC") + "+00:00"
        file_list = entries.strip().rsplit("\n\n", 1)[-1]
        paths = [line[2:] for line in file_list.splitlines() if line.startswith("- ")]
        yield instant(timestamp), LOG_KINDS[kind], _categories(paths)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone(timezone.utc)


def _window(args, end: datetime) -> tuple[datetime | None, datetime, str, str]:
    if args.since_tag:
        reference = f"refs/tags/{args.since_tag}"
        commit = _git("rev-parse", "--verify", "--end-of-options", f"{reference}^{{commit}}").strip()
        started = datetime.fromtimestamp(int(_git("show", "-s", "--format=%ct", commit).strip()), timezone.utc)
        return started, end, f"{commit}..HEAD", f"Since {_text(args.since_tag)}"
    if args.since_last_report:
        start = instant(args.since_last_report)
        if start > end:
            raise ValueError("The previous report cutoff is in the future.")
        return start, end, "HEAD", f"Since the last report on {start.astimezone().date()}"
    if args.start and args.through and args.through < args.start:
        raise ValueError("The last date must be on or after the first date.")
    start = _midnight(args.start) if args.start else None
    stop = _midnight(args.through + timedelta(days=1)) if args.through else end
    label = "All recorded course changes"
    if args.start or args.through:
        label = "Course changes " + " ".join(part for part in (
            f"from {args.start}" if args.start else "", f"through {args.through}" if args.through else "") if part)
    return start, min(end, stop), "HEAD", label


def _report(args, now: datetime) -> str:
    folder = Path.cwd()
    identifier, course, log_path = course_log(folder)
    if Path(_git("rev-parse", "--show-toplevel").strip()).resolve() != folder:
        raise ValueError("Open a course folder with its own local history.")
    start, end, revisions, label = _window(args, now)
    activities = defaultdict(lambda: defaultdict(set))
    explanations = defaultdict(list)
    # Tag selection uses history ancestry for local revisions and time for the two logs.
    for stamp, action, categories in _git_activity(revisions):
        if stamp < end and (start is None or args.since_tag or stamp >= start):
            activities[stamp.astimezone().date()][action].update(categories)
    for stamp, action, categories in _sync_activity(read_log(folder / ".canvas/push_log.md")):
        if stamp < end and (start is None or stamp >= start):
            activities[stamp.astimezone().date()][action].update(categories)
    for entry in notes(read_log(log_path), identifier):
        if entry.when < end and (start is None or entry.when >= start):
            explanations[entry.when.astimezone().date()].append(entry)

    lines = [f"# Change report for {_text(course['name'])}", "", label]
    for day in sorted(activities.keys() | explanations.keys()):
        lines.extend(("", f"## {day}", ""))
        for entry in explanations[day]:
            lines.append(f"- {_text(entry.change)}")
            lines.append(f"  - Reason given — {_text(entry.reason)}")
        for kind, title in ACTIVITY.items():
            if kind in activities[day]:
                categories = ", ".join(sorted(activities[day][kind]))
                lines.append(f"- {title}" + (f" — {categories}." if categories else "."))
    if not (activities or explanations):
        lines.extend(("", "No course changes were recorded for this period."))
    lines.extend(("", f"Next report starts at {end.isoformat()}."))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument("--from", dest="start", type=date.fromisoformat, metavar="DATE")
    selector.add_argument("--since-tag", metavar="TAG", help="report after a named milestone")
    selector.add_argument("--since-last-report", metavar="TIMESTAMP", help="use the cutoff saved in a prior report")
    parser.add_argument("--through", type=date.fromisoformat, metavar="DATE", help="last day to report, inclusive")
    args = parser.parse_args(argv)
    if args.through and (args.since_tag or args.since_last_report):
        parser.error("Use the last date with a calendar date range.")
    try:
        print(_report(args, datetime.now(timezone.utc).replace(microsecond=0)))
    except (OSError, ValueError, TypeError) as exc:
        print(f"Could not generate the course change report. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

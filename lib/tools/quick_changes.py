#!/usr/bin/env python3
"""Check a Quick Changes request and record its verified outcome locally."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

from _canvas_reconcile import _atomic_write, _git, _items, _safe_paths, course_lock
from _course_change_log import Note, course_log, instant, read_log
from _project_layout import QUICK_CHANGES
from project_setup import CourseSpec, _CanvasRead, _lookup_courses


def _canvas_item(canvas: _CanvasRead, endpoint: str, identifier: str, *, params: dict | None = None) -> dict:
    item = canvas.get(endpoint, f"due dates for item {identifier}", params=params)
    if not isinstance(item, dict) or str(item.get("id")) != identifier:
        raise ValueError("Canvas did not return the requested item for the due date check.")
    return item


def _due_dates(canvas: _CanvasRead, course: str, kind: str, identifier: str) -> set[datetime]:
    prefix = f"/courses/{course}"
    resource = {"Quiz": "quizzes", "Discussion": "discussion_topics"}.get(kind)
    dates = []
    if resource:
        item = _canvas_item(canvas, f"{prefix}/{resource}/{identifier}", identifier)
        dates.append(item.get("due_at"))
        assignment = item.get("assignment_id")
        if assignment is None:
            return _parse_dates(dates)
        identifier = str(assignment)
    if not re.fullmatch(r"[1-9][0-9]*", identifier):
        raise ValueError("The mirror does not identify the Canvas assignment for this item.")
    item = _canvas_item(canvas, f"{prefix}/assignments/{identifier}", identifier, params={"all_dates": "true"})
    dates.append(item.get("due_at"))
    all_dates = item.get("all_dates", [])
    if not isinstance(all_dates, list) or any(not isinstance(date, dict) for date in all_dates):
        raise ValueError("Canvas returned unreadable due date information.")
    dates.extend(date.get("due_at") for date in all_dates)
    return _parse_dates(dates)


def _parse_dates(dates: list) -> set[datetime]:
    try:
        return {instant(date) for date in dates if date is not None}
    except (ValueError, TypeError):
        raise ValueError("Canvas returned unreadable due date information.") from None


def _check(identifier: str, course: dict, paths: list[str]) -> int:
    canvas = _CanvasRead()
    address, profiles = _lookup_courses([CourseSpec(identifier, course["role"])], canvas)
    profile = profiles[identifier]
    if profile.child:
        parents = ", ".join(" ".join(name.split()) for name in profile.blueprint_names)
        destination = f"the Blueprint {parents}" if parents else "its Blueprint (Canvas did not name it)"
        print(f"{profile.name} is a Blueprint child. Make the course-content change in {destination} "
              "or in the Master when appropriate.")
        return 2
    if not paths:
        print(f"Checked {profile.name} ({identifier}) for Quick Changes.")
        return 0

    index_file = Path(".canvas/index.json")
    if not index_file.is_file():
        raise ValueError("Refresh the course mirror before checking specific items.")
    index = json.loads(read_log(index_file))
    if str(index.get("course_id")) != identifier or index.get("base_url") != address:
        raise ValueError("The mirror belongs to a different Canvas course.")
    _safe_paths(set(paths))
    selected = [item for item in _items(index).values() if item.paths().intersection(paths)]
    if set(paths) - {path for item in selected for path in item.paths()}:
        raise ValueError("Select the exact local path of each item in the course mirror.")
    if profile.workflow_state not in {"created", "claimed", "unpublished"} and (
            profile.students or course["role"] == "section"):
        now = datetime.now(timezone.utc)
        checked = set()
        for item in selected:
            if item.kind not in {"Assignment", "NewQuiz", "Discussion", "Quiz"}:
                continue
            item_id = str(item.meta.get("canvas_id", ""))
            resource = "Assignment" if item.kind == "NewQuiz" else item.kind
            if (resource, item_id) in checked:
                continue
            checked.add((resource, item_id))
            if not re.fullmatch(r"[1-9][0-9]*", item_id):
                raise ValueError("The mirror does not identify the Canvas item for the due date check.")
            past = sorted(date for date in _due_dates(canvas, identifier, resource, item_id) if date <= now)
            if past:
                title = item.meta.get("title") or "The selected item"
                date = past[0].astimezone().strftime("%Y-%m-%d")
                print(f"{title} had a due date on {date}. "
                      "Consider making this change in the Master only.")
    print("Checked the selected course items. Preview and confirm before updating Canvas.")
    return 0


def _record(path: Path, identifier: str, requester: str, change: str, reason: str) -> None:
    fields = [" ".join(value.split()) for value in (requester, change, reason)]
    if not all(fields):
        raise ValueError("Include who requested the change, what changed, and why.")
    with course_lock():
        prior = read_log(path)
        note = Note(datetime.now(timezone.utc), identifier, *fields).markdown()
        separator = "" if not prior or prior.endswith("\n\n") else "\n" if prior.endswith("\n") else "\n\n"
        _atomic_write(path, f"{prior}{separator}{note}\n".encode())
    print("Recorded the verified change in CHANGES.md.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    check = actions.add_parser("check", help="check Blueprint status and selected items' due dates")
    check.add_argument("--item", action="append", default=[], metavar="PATH", help="exact mirror path (repeatable)")
    record = actions.add_parser("record", help="record the outcome of a verified Canvas update")
    record.add_argument("--requested-by", required=True)
    record.add_argument("--what", required=True)
    record.add_argument("--why", required=True)
    args = parser.parse_args(argv)
    try:
        folder = Path.cwd()
        if folder.parent.name != QUICK_CHANGES:
            raise ValueError("Open the existing Quick Changes course folder first.")
        identifier, course, log = course_log(folder)
        if args.action == "check":
            return _check(identifier, course, args.item)
        if Path(_git("rev-parse", "--show-toplevel").strip()).resolve() != folder or _git("remote").strip():
            raise ValueError("The course change log belongs in the course folder's own local Git history.")
        _record(log, identifier, args.requested_by, args.what, args.why)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Could not complete the Quick Changes step. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Compare the published and draft course content Canvas exposes for selected courses."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from html import escape
import hashlib
from pathlib import Path
import re
import sys

from _course_comparison import FIELDS, Difference, compare, fetch_course, inventory, numeric_id, timestamp
from _project_layout import QUICK_CHANGES, blueprint_source, course_id, locate_course, read_status
from project_setup import _CanvasRead


EXCEPTION_LABELS = {
    "content": "content", "deleted": "deletion", "due_dates": "due dates",
    "availability_dates": "availability dates", "points": "points", "state": "publication", "settings": "settings",
}
RESTRICTIONS = {
    "title": "content", "body": "content", "description": "content", "message": "content",
    "due_at": "due_dates", "lock_at": "availability_dates", "unlock_at": "availability_dates",
    "points_possible": "points",
}
ASSET_RESOURCES = {
    "wiki_page": "pages", "assignment": "assignments", "quiz": "quizzes",
    "discussion_topic": "discussion_topics", "context_module": "modules",
}
COVERAGE = (
    "Compared pages, assignments, discussions, quiz settings available in the course API, modules, and syllabus.",
    "Review quiz questions, files, external tools, differentiated dates, and other course settings separately.",
)


@dataclass(frozen=True)
class ImportEvidence:
    completed: datetime | None
    mapping: dict
    exceptions: tuple[tuple[str, tuple[str, ...]], ...]


def _id(value: str) -> str:
    try:
        return numeric_id(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a positive numeric Canvas course ID.") from None


def _text(value: str) -> str:
    return re.sub(r"([\\\[\]*_`])", r"\\\1", escape(" ".join(value.split()), quote=False))


def _scope(folder: Path, source: str, blueprint: str) -> None:
    current = course_id(folder)
    if current not in {source, blueprint} or source == blueprint or folder.parent.name == QUICK_CHANGES:
        raise ValueError("Open one of the two selected project course folders.")
    readme, _ = locate_course(folder)
    tracked, _ = read_status(readme.parent)
    roles = {str(course["id"]): course["role"] for course in tracked["courses"]}
    if roles.get(source) not in {"dev", "master"} or roles.get(blueprint) != "blueprint":
        raise ValueError("Choose a Dev or Master course and a Blueprint recorded in the same project.")
    entry = next(row for row in tracked["courses"] if str(row["id"]) == blueprint)
    if str(blueprint_source(tracked, entry)["id"]) != source:
        raise ValueError("Choose the source recorded for this semester Blueprint in the project README.")


def _blueprint(canvas: _CanvasRead, blueprint: str) -> dict:
    course = fetch_course(canvas, blueprint)
    if course.get("blueprint") is not True:
        raise ValueError(f"Canvas course {blueprint} is not a Blueprint.")
    return course


def _evidence(canvas: _CanvasRead, blueprint: str, section: str) -> ImportEvidence:
    base = f"/courses/{section}/blueprint_subscriptions"
    subscriptions = canvas.list(base, f"Blueprint subscription for course {section}")
    if len(subscriptions) != 1 or str((subscriptions[0].get("blueprint_course") or {}).get("id")) != blueprint:
        raise ValueError(f"Canvas could not confirm course {section} is still attached to Blueprint {blueprint}.")
    subscription = numeric_id(subscriptions[0].get("id"))
    base = f"{base}/{subscription}/migrations"
    imports = canvas.list(base, f"Blueprint import history for course {section}")
    latest = next((entry for entry in imports if entry.get("workflow_state") == "completed"), None)
    if latest is None:
        return ImportEvidence(None, {}, ())
    migration = numeric_id(latest.get("id"))
    records = canvas.list(f"{base}/{migration}/details", f"skipped Blueprint changes for course {section}")
    skips = set()
    for row in records:
        for event in row.get("exceptions") or []:
            if str(event.get("course_id")) != section:
                continue
            fields = tuple(sorted({EXCEPTION_LABELS.get(reason, "other reported conflict")
                                   for reason in event.get("conflicting_changes") or []}))
            if fields:
                skips.add((row.get("asset_name") or "Unnamed item", fields))
    endpoint = f"/courses/{section}/content_migrations/{migration}/asset_id_mapping"
    mapping = canvas.get(endpoint, f"copied item links for course {section}")
    if not isinstance(mapping, dict) or any(not isinstance(rows, dict) for rows in mapping.values()):
        raise ValueError(f"Canvas returned unreadable copied item links for course {section}.")
    return ImportEvidence(timestamp(latest.get("imports_completed_at")), mapping, tuple(sorted(skips)))


def _section_detail(change: Difference, evidence: ImportEvidence, unlocked: set[tuple[str, str]]) -> str:
    left, right = change.left, change.right
    if not (change.copied and left and right):
        return ""
    if not (evidence.completed and right.updated and right.updated > evidence.completed):
        if evidence.completed and left.updated and left.updated > evidence.completed:
            return " The Blueprint changed after the last completed import."
        return " The comparison cannot establish which course changed first."
    restrictions = [left.restrictions.get(RESTRICTIONS.get(field)) for field in change.fields]
    if left.ref in unlocked or any(lock is False for lock in restrictions):
        return " Possible section edit. A differing unlocked field may be skipped in a later Blueprint update."
    return " Possible section edit. Check the Blueprint restrictions for the differing fields."


def _report(left: dict, right: dict, matched: int, changes: list[Difference],
            evidence: ImportEvidence | None = None, unlocked: set[tuple[str, str]] = frozenset()) -> list[str]:
    before, after = _text(left["name"]), _text(right["name"])
    lines = [f"## {before} ({left['id']}) and {after} ({right['id']})", "",
             f"Matching items across the fields checked: {matched}."]
    if evidence is not None:
        lines.extend(("", "### Latest completed Blueprint import", ""))
        if evidence.completed:
            lines.append(f"Canvas recorded the import on {evidence.completed.date()}.")
        if evidence.exceptions:
            lines.extend(f"- Canvas skipped {_text(name)} ({', '.join(reasons)})."
                         for name, reasons in evidence.exceptions)
        elif evidence.mapping or evidence.completed:
            lines.append("Canvas reported no skipped changes for that import.")
        else:
            lines.append("Canvas did not provide a dated import or copied item links for this section.")
    lines.extend(("", "### Current differences", ""))
    if not changes:
        lines.append("No differences in the fields checked.")
    for result in changes:
        item = result.left or result.right
        name = f"{item.kind} — {_text(item.title)}"
        if result.ambiguous:
            lines.append(f"- {name}. Several items share this title and type. Review them individually.")
        elif result.left and result.right:
            fields = ", ".join(FIELDS[item.kind].get(key, key) for key in result.fields)
            detail = _section_detail(result, evidence, unlocked) if evidence is not None else ""
            if evidence is not None and not result.copied and item.kind != "Syllabus":
                detail += " Matched by title and type. Canvas did not verify that these are linked copies."
            lines.append(f"- {name}. Differing fields include {fields}.{detail}")
        elif result.copied:
            lines.append(f"- {name}. Canvas linked a copy that no longer appears in {after}.")
        else:
            side = before if result.left else after
            lines.append(f"- {name}. Found only in {side}.")
    return lines


def _project(folder: Path, source: str, blueprint: str) -> list[str]:
    _scope(folder, source, blueprint)
    canvas = _CanvasRead()
    right = _blueprint(canvas, blueprint)
    left = fetch_course(canvas, source)
    matched, changes = compare(inventory(canvas, source, left), inventory(canvas, blueprint, right))
    lines = ["# Course comparison", "", *_report(left, right, matched, changes), "", "## Course design guides", ""]
    guides = [_canvas_design_guide(canvas, identifier) for identifier in (source, blueprint)]
    for identifier, guide in zip((source, blueprint), guides):
        lines.append(f"- Course {identifier}: {guide['status']}" +
                     (f" (Canvas file {guide['file_id']}, updated {guide['updated_at']})."
                      if guide.get("file_id") else "."))
    if all(row.get("content_hash") for row in guides):
        lines.append("- Guide contents " + ("match." if guides[0]["content_hash"] == guides[1]["content_hash"] else "differ."))
    elif any(row["status"] == "not found" for row in guides):
        lines.append("- Guide contents could not be compared because a guide is missing.")
    lines.extend(["", *COVERAGE])
    return lines


def _canvas_design_guide(canvas: _CanvasRead, identifier: str) -> dict:
    folders = canvas.list(f"/courses/{identifier}/folders", f"course design folder for course {identifier}")
    folder = next((row for row in folders if row.get("full_name", "").strip("/").casefold()
                   in {"course files/course_design", "course_design"}), None)
    if not folder:
        return {"status": "not found"}
    files = canvas.list(f"/folders/{folder['id']}/files", f"course design guide for course {identifier}")
    matches = [row for row in files if row.get("filename", "").casefold() == "agents.md"]
    if not matches:
        return {"status": "not found"}
    if len(matches) != 1 or not matches[0].get("url"):
        raise ValueError(f"Canvas could not confirm one readable course design guide in course {identifier}.")
    import requests
    try:
        response = requests.get(matches[0]["url"], headers=canvas.headers, timeout=30)
    except requests.RequestException:
        raise ValueError(f"Canvas did not return the design guide from course {identifier}.") from None
    if response.status_code != 200 or len(response.content) > 1_000_000:
        raise ValueError(f"Canvas could not read the design guide from course {identifier}.")
    return {"status": "found", "file_id": matches[0].get("id"),
            "updated_at": matches[0].get("updated_at"),
            "content_hash": hashlib.sha256(response.content).hexdigest()}


def _sections(folder: Path, blueprint: str, requested: list[str]) -> list[str]:
    if course_id(folder) != blueprint:
        raise ValueError("Open the selected Blueprint's course folder.")
    canvas = _CanvasRead()
    left = _blueprint(canvas, blueprint)
    associated = canvas.list(f"/courses/{blueprint}/blueprint_templates/default/associated_courses",
                             f"course sections attached to Blueprint {blueprint}")
    by_id = {numeric_id(course.get("id")): course for course in associated}
    if not requested:
        return [f"# Course sections attached to {_text(left['name'])} ({blueprint})", "",
                *([f"- {_text(row['name'])} ({identifier}) · {_text(row.get('course_code') or '')} "
                   f"· {_text(row.get('term_name') or '')}" for identifier, row in by_id.items()]
                  if by_id else ["Canvas lists no attached course sections."])]
    unknown = set(requested) - by_id.keys()
    if unknown:
        raise ValueError(f"Canvas did not list {', '.join(sorted(unknown, key=int))} as attached to Blueprint {blueprint}.")
    pending = canvas.list(f"/courses/{blueprint}/blueprint_templates/default/unsynced_changes",
                          f"pending Blueprint changes in course {blueprint}")
    unlocked = {(ASSET_RESOURCES[row["asset_type"]], numeric_id(row.get("asset_id"))) for row in pending
                if row.get("locked") is False and row.get("asset_type") in ASSET_RESOURCES}
    reports = ["# Blueprint course comparison"]
    parents = inventory(canvas, blueprint, left)
    for section in dict.fromkeys(requested):
        evidence = _evidence(canvas, blueprint, section)
        right = fetch_course(canvas, section)
        matched, changes = compare(parents, inventory(canvas, section, right), evidence.mapping)
        reports.extend(("", *_report(left, right, matched, changes, evidence, unlocked)))
    reports.extend(("", *COVERAGE))
    return reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    project = modes.add_parser("project", help="compare the project's Dev or Master course and Blueprint")
    project.add_argument("--source", type=_id, required=True, help="confirmed Dev or Master Canvas ID")
    sections = modes.add_parser("sections", help="list attached courses or compare selected course sections")
    sections.add_argument("--section", type=_id, action="append", default=[], help="confirmed attached Canvas ID; repeat")
    for mode in (project, sections):
        mode.add_argument("--blueprint", type=_id, required=True, help="confirmed Blueprint Canvas ID")
    args = parser.parse_args(argv)
    try:
        if args.mode == "project":
            lines = _project(Path.cwd(), args.source, args.blueprint)
        else:
            lines = _sections(Path.cwd(), args.blueprint, args.section)
        print("\n".join(lines))
    except (OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
        print(f"Could not compare these courses. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

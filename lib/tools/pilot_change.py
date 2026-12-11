#!/usr/bin/env python3
"""Review a pilot change and prepare the Blueprint's local copy after Dev is current."""
from __future__ import annotations

import argparse
from contextlib import chdir
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from _canvas_reconcile import _atomic_write, _hash, _items, _safe_paths, course_lock
from _course_comparison import numeric_id, timestamp
from _course_rebind import normalize_title
from _project_layout import blueprint_source, course_id, pilot_blueprint, project_status, workspace_lock, workspace_path
from project_setup import _CanvasRead, _git
from project_stage import _course_folder, _head, _mirror
from quick_changes import _canvas_item, _due_dates


DATES = {"due_at", "lock_at", "unlock_at"}
FIELDS = {
    "Assignment": DATES | {"description", "points_possible", "published", "grading_type",
                           "submission_types", "allowed_extensions", "omit_from_final_grade"},
    "Discussion": {"message", "todo_date", "published"},
    "Quiz": DATES | {"description", "time_limit", "allowed_attempts", "shuffle_answers", "published"},
    "NewQuiz": DATES,
}
RESOURCES = {"Page": "pages", "Assignment": "assignments", "Discussion": "discussion_topics",
             "Quiz": "quizzes", "NewQuiz": "assignments"}
HTML_ATTR = re.compile(r'''(?:href|src|data-api-endpoint)\s*=\s*(["'])(.*?)\1''', re.IGNORECASE)


def _same_title(a: str, b: str) -> bool:
    return normalize_title(a) == normalize_title(b)


def _parts(folder: Path):
    record = project_status(folder)
    if record is None or record[1]["stage"] != "pilot":
        raise ValueError("Open a Dev or Blueprint course folder for a project in the pilot stage.")
    project, status = record
    entry = pilot_blueprint(status, status.get("pilot_term"))
    dev_id, bp_id = str(blueprint_source(status, entry)["id"]), str(entry["id"])
    if course_id(folder) not in {dev_id, bp_id}:
        raise ValueError("Open the pilot project's Dev or Blueprint course folder.")
    return project, dev_id, bp_id


def _attachments(canvas, blueprint: str) -> dict:
    path = f"/courses/{blueprint}"
    course = canvas.get(path, f"Blueprint {blueprint}")
    if not isinstance(course, dict) or str(course.get("id")) != blueprint or course.get("blueprint") is not True:
        raise ValueError(f"Canvas did not confirm course {blueprint} is a Blueprint.")
    rows = canvas.list(f"{path}/blueprint_templates/default/associated_courses", f"sections attached to Blueprint {blueprint}")
    return {numeric_id(row.get("id")): row for row in rows}


def _target(index: dict, kind: str, title: str, *, course: str):
    items = [item for item in _items(index).values()
             if item.kind == kind and _same_title(item.meta.get("title") or "", title)]
    if len(items) != 1:
        raise ValueError(f"Course {course} needs one {kind} named {title!r} in its mirror.")
    return items[0]


def _remote_item(canvas, course: str, kind: str, title: str, known: str | None) -> dict:
    base = f"/courses/{course}/{RESOURCES[kind]}"
    if known:
        row = canvas.get(f"{base}/{known}", f"{kind} in course {course}")
        field = "page_id" if kind == "Page" else "id"
        if not isinstance(row, dict) or str(row.get(field)) != known:
            raise ValueError(f"Canvas did not confirm the selected {kind} in course {course}.")
        return row
    rows = canvas.list(base, f"{kind} list in pilot course {course}")
    title_field = "name" if kind in {"Assignment", "NewQuiz"} else "title"
    matches = [row for row in rows if _same_title(row.get(title_field) or "", title)
               and (kind not in {"Assignment", "NewQuiz"}
                    or (row.get("is_quiz_lti_assignment") is True) == (kind == "NewQuiz"))]
    if len(matches) != 1:
        raise ValueError(f"Verify the matching {kind} {title!r} in pilot course {course} before proceeding.")
    return matches[0]


def _attempts(canvas, course: str, kind: str, item: dict) -> str | None:
    assignment = item.get("assignment_id") or (item.get("assignment") or {}).get("id")
    if kind == "Quiz":
        quiz = numeric_id(item["id"])
        rows = canvas.list(f"/courses/{course}/quizzes/{quiz}/submissions",
                           f"attempt presence for a quiz in course {course}", envelope="quiz_submissions")
        if any(row.get("workflow_state") != "preview" and
               (row.get("started_at") or row.get("finished_at") or row.get("attempt")) for row in rows):
            return "Canvas records quiz attempts."
    if kind in {"Assignment", "NewQuiz"}:
        assignment = item["id"]
    if assignment is None:
        return None
    aid = numeric_id(assignment)
    row = _canvas_item(canvas, f"/courses/{course}/assignments/{aid}", aid)
    result = row.get("has_submitted_submissions")
    if result is True:
        return "Canvas records existing submissions."
    if kind == "NewQuiz":
        return "Check this New Quiz for attempts in Canvas. The assignment read cannot confirm in-progress attempts."
    if result is not False:
        return "Canvas could not confirm whether students have submitted this work."
    return None


def _review(canvas, kind: str, title: str, courses: list[tuple[str, str, str | None]], *, grades: bool) -> list[str]:
    notes = []
    for course, label, known in courses:
        item = _remote_item(canvas, course, kind, title, known)
        prefix = f"{label} ({course})"
        if item.get("published") is True:
            notes.append(f"{prefix} has this item published. Consider whether to announce the change.")
        if kind != "Page":
            identifier = numeric_id(item["id"])
            resource = "Assignment" if kind == "NewQuiz" else kind
            if label not in {"Dev", "Blueprint"} and any(
                    due <= datetime.now(timezone.utc) for due in _due_dates(canvas, course, resource, identifier)):
                notes.append(f"A due date has passed in {prefix}. Consider making the change in Dev or Master only.")
            if grades and (message := _attempts(canvas, course, kind, item)):
                notes.append(f"{prefix}. {message}")
    return notes


def _merge_text(before: str, after: str, blueprint: str, dev_id: str) -> str:
    if any(re.search(rf"/courses/{dev_id}(?:\D|$)|(?:^|/)(?:assignments|files|discussion_topics|quizzes|modules)/\d+",
                     link) for link in {v for _, v in HTML_ATTR.findall(after)} - {v for _, v in HTML_ATTR.findall(before)}):
        raise ValueError("The edit adds links with Canvas course or item IDs. Resolve the Blueprint links explicitly.")
    with TemporaryDirectory() as directory:
        inputs = [Path(directory) / name for name in ("blueprint", "before", "after")]
        for path, contents in zip(inputs, (blueprint, before, after)):
            path.write_text(contents, encoding="utf-8")
        merged = subprocess.run(["git", "merge-file", "-p", *map(str, inputs)], capture_output=True, text=True)
        if merged.returncode:
            raise ValueError("The Blueprint text changed in the same part of the item. Review the two versions.")
        return merged.stdout


def _carry(kind: str, before: str, after: str, blueprint: str, dev_id: str) -> tuple[str, list[str]]:
    if kind == "Page":
        return _merge_text(before, after, blueprint, dev_id), ["page content"]
    old, new, dest = (json.loads(value) for value in (before, after, blueprint))
    changed = [key for key in sorted(old.keys() | new.keys())
               if old.get(key) != new.get(key) or (key in old) != (key in new)]
    if not changed or set(changed) - FIELDS[kind] or any(key not in new or key not in dest for key in changed):
        raise ValueError("This change includes fields that require a separate review in the Blueprint.")
    for key in changed:
        if key in {"description", "message"}:
            dest[key] = _merge_text(old.get(key) or "", new.get(key) or "", dest[key] or "", dev_id)
        elif dest[key] == old.get(key) or dest[key] == new[key]:
            dest[key] = new[key]
        else:
            raise ValueError(f"The Blueprint already has a different {key}. Confirm the intended Blueprint value separately.")
    return json.dumps(dest, ensure_ascii=False, indent=2), changed


def _verify_dev(canvas, course: str, kind: str, title: str, item, new: str, fields: list[str]) -> None:
    if item.meta.get("hash") != _hash(new.encode()):
        raise ValueError("Verify the Dev item was updated in Canvas before preparing the Blueprint.")
    remote = _remote_item(canvas, course, kind, title, numeric_id(item.meta["canvas_id"]))
    if kind == "Page":
        body = remote.get("body")
        if not isinstance(body, str) or _hash(body.encode()) != item.meta.get("canvas_hash"):
            raise ValueError("The Canvas copy of the Dev page could not be verified after its update.")
        return
    local = json.loads(new)
    for key in fields:
        a, b = local.get(key), remote.get(key)
        if key in DATES or key == "todo_date":
            a, b = timestamp(a) or a, timestamp(b) or b
        if a != b:
            raise ValueError(f"The Canvas copy of the Dev item still differs in {key}. Verify the Dev update first.")


def _show(title: str, kind: str, dev: str, blueprint: str, attached: dict, notes: list[str]) -> None:
    print(f"Pilot change for {title} ({kind}) in Dev {dev} and Blueprint {blueprint}.")
    print("The Blueprint update applies to every attached section when the user runs it in Canvas.")
    for identifier, row in attached.items():
        print(f"- {row.get('name') or 'Course section'} ({identifier})")
    for note in notes:
        print(note)


def _run(folder: Path, args) -> None:
    project, dev_id, bp_id = _parts(folder)
    canvas = _CanvasRead()
    attached = _attachments(canvas, bp_id)
    if args.action == "sections":
        for identifier, row in attached.items():
            print(f"{row.get('name') or 'Course section'} ({identifier}) · {row.get('term_name') or 'term not listed'}")
        if not attached:
            print("Canvas lists no attached course sections.")
        return
    if set(args.sections) != attached.keys():
        raise ValueError("Confirm every currently attached course section. A Blueprint change cannot target one section.")
    dev, blueprint = _course_folder(project, dev_id), _course_folder(project, bp_id)
    index, target_index = _mirror(dev, dev_id), _mirror(blueprint, bp_id)
    if any(mirror.get("base_url") != canvas.address for mirror in (index, target_index)):
        raise ValueError("The project mirrors use a different Canvas address.")
    primary = [item for item in _items(index).values() if item.path == args.item]
    if len(primary) != 1 or primary[0].kind not in RESOURCES or not primary[0].meta.get("title"):
        raise ValueError("Choose an exact Canvas-ready file for a supported item in the Dev mirror.")
    item = primary[0]
    title, kind = item.meta["title"], item.kind
    target = _target(target_index, kind, title, course=bp_id)
    dev_canvas_id = numeric_id(item.meta.get("canvas_id"))
    bp_canvas_id = numeric_id(target.meta.get("canvas_id"))
    courses = [(dev_id, "Dev", dev_canvas_id), (bp_id, "Blueprint", bp_canvas_id)]
    courses.extend((identifier, f"Section {row.get('name') or identifier}", None) for identifier, row in attached.items())
    if args.action == "check":
        _show(title, kind, dev_id, bp_id, attached, _review(canvas, kind, title, courses, grades=True))
        return

    head = _head(dev)
    base = _git(dev, "rev-parse", "--verify", "--end-of-options", f"{args.base}^{{commit}}").stdout.strip()
    if _git(dev, "merge-base", "--is-ancestor", base, head, required=False).returncode:
        raise ValueError("Choose the Dev revision before this edit from its local history.")
    commits = _git(dev, "diff", "--name-only", "-z", base, head, "--", item.path).stdout
    if not commits:
        raise ValueError("Commit the reviewed Dev item and choose its revision from before the edit.")
    for root, path in ((dev, item.path), (blueprint, target.path)):
        with chdir(root):
            _safe_paths({path})
        if _git(root, "status", "--porcelain", "--", path).stdout or not (root / path).is_file():
            raise ValueError(f"Keep {path} in a clean, committed state before preparing the pilot change.")
    old = _git(dev, "show", f"{base}:{item.path}").stdout
    new = (dev / item.path).read_bytes().decode()
    target_file = blueprint / target.path
    current = target_file.read_bytes()
    if target.meta.get("hash") != _hash(current):
        raise ValueError("Reconcile the selected Blueprint item before preparing the pilot change.")
    carried, fields = _carry(kind, old, new, current.decode(), dev_id)
    notes = _review(canvas, kind, title, courses, grades="points_possible" in fields)
    payload = [str(project), dev_id, bp_id, sorted(attached), head, base, item.path, target.path,
               target.meta.get("canvas_hash"), _hash(current), _hash(carried.encode()), notes]
    code = sha256(json.dumps(payload).encode()).hexdigest()
    if args.confirm != code:
        _show(title, kind, dev_id, bp_id, attached, notes)
        print(f"Local files: {item.path} → {target.path}")
        print(f"Fields: {', '.join(fields)}")
        print(f"Confirmation code: {code}")
        if args.confirm:
            raise ValueError("The pilot preview changed. Review the new details.")
        return
    _verify_dev(canvas, dev_id, kind, title, item, new, fields)
    with chdir(blueprint), course_lock():
        if target_file.read_bytes() != current:
            raise ValueError("The local Blueprint file changed after preview.")
        _atomic_write(target_file, carried.encode())
    print(f"Prepared the local Blueprint file {target_file}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("sections", help="list every course reached by a Blueprint update")
    check = actions.add_parser("check", help="review dates, visibility, and submissions for one item")
    prepare = actions.add_parser("prepare", help="preview the Dev edit or prepare the local Blueprint file")
    for action in (check, prepare):
        action.add_argument("--item", required=True, metavar="DEV_PATH")
        action.add_argument("--sections", nargs="*", required=True, metavar="ID")
    prepare.add_argument("--base", required=True, metavar="DEV_COMMIT")
    prepare.add_argument("--confirm", metavar="CODE")
    args = parser.parse_args(argv)
    try:
        folder = Path.cwd()
        project, _, _ = _parts(folder)
        if args.action == "prepare" and args.confirm:
            with workspace_lock(workspace_path(project.parent.parent)):
                _run(folder, args)
        else:
            _run(folder, args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"Could not continue the pilot change. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

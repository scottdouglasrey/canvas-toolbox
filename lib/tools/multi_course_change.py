#!/usr/bin/env python3
"""Preview and apply one reviewed content edit across named Canvas course folders."""
from __future__ import annotations

import argparse
from contextlib import chdir, contextmanager, nullcontext, redirect_stderr
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
import sys

import requests

import canvas_course_guard as guard
import canvas_sync as sync
from _canvas_reconcile import _atomic_write, _canvas_key, _commit_files, _hash, _items, _safe_paths, course_lock
from _course_change_log import Note, course_log, read_log
from _course_comparison import normalize_title, numeric_id
from _project_layout import ARCHIVE, course_id, project_status, workspace_from, workspace_lock
from _write_flag import add_write_flag
from grade_guardian import compile_zone2, credential_path_re, load_zone2, load_zone2_exempt
from project_setup import _CanvasRead, _git
from project_stage import _head, _mirror
from quick_changes import _due_dates


DEFAULT_CAP = 10
SHAPES = {
    "Page": ("pages", "body", "page_id", "title"),
    "Assignment": ("assignments", "description", "id", "name"),
    "Discussion": ("discussion_topics", "message", "id", "title"),
}
DONE, NOT_DONE, UNSURE = "done", "not done", "unsure"


class Blocked(ValueError):
    """A target needs local review or a policy decision before it can be sent."""


@dataclass
class Plan:
    folder: Path
    id: str
    name: str
    title: str
    published: bool = False
    students: int = 0
    attachments: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked: str = ""
    item_id: str = ""
    before: str = ""
    after: str = ""
    files: dict[str, tuple[bytes, bytes]] = field(default_factory=dict)
    index: dict = field(default_factory=dict)
    index_stamp: str = ""

    def stamp(self) -> list:
        return [str(self.folder), self.id, self.name, self.title, self.published, self.students,
                self.attachments, self.warnings, self.blocked, self.item_id, _digest(self.before),
                _digest(self.after), self.index_stamp,
                {path: (_hash(old), _hash(new)) for path, (old, new) in self.files.items()}]


def _digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _line(value: str) -> str:
    return " ".join(value.split())


@contextmanager
def _course_context(folder: Path, identifier: str):
    saved = {key: value for key, value in os.environ.items()
             if key.endswith("COURSE_ID") or key == "CB_COURSE_SWITCH"}
    try:
        for key in saved:
            del os.environ[key]
        os.environ["CANVAS_COURSE_ID"] = identifier
        with chdir(folder):
            yield
    finally:
        os.environ.pop("CANVAS_COURSE_ID", None)
        os.environ.update(saved)


def _scope(raw_folders: list[Path], cap: int, overrides: list[str]) -> list[tuple[Path, str]]:
    if cap < 1 or len(raw_folders) > cap:
        raise ValueError(f"Choose at most {cap} course folders. Raising the cap requires explicit approval.")
    folders = []
    for raw in raw_folders:
        path = raw.expanduser()
        if path.is_symlink():
            raise ValueError("Choose each course's own folder rather than a link.")
        folder = path.resolve()
        folders.append((folder, course_id(folder)))
    identifiers = {identifier for _, identifier in folders}
    if len(identifiers) != len(folders):
        raise ValueError("Choose each Canvas course only once.")
    if not set(overrides) <= identifiers:
        raise ValueError("Enrollment approval must name a course in this batch.")
    return folders


def _status(canvas, folder: Path, identifier: str, approved: bool, title: str) -> Plan:
    resource = f"/courses/{identifier}"
    data = canvas.get(resource, f"course {identifier}", params={"include[]": "total_students"})
    if not isinstance(data, dict) or str(data.get("id")) != identifier or not isinstance(data.get("name"), str):
        raise ValueError(f"Canvas did not confirm course {identifier}.")
    count = data.get("total_students")
    if type(count) is not int or count < 0 or not isinstance(data.get("blueprint"), bool):
        raise ValueError(f"Canvas returned incomplete enrollment or Blueprint details for course {identifier}.")
    plan = Plan(folder, identifier, _line(data["name"]), title, students=count)
    verdict, reasons, _ = guard.check_course_safety(canvas.address, canvas.headers, identifier)
    if verdict == guard.ERROR:
        code = re.search(r"returned (\d{3})", " ".join(reasons))
        detail = f"HTTP {code[1]}" if code else "the course could not be checked"
        raise ValueError(f"Canvas course {identifier} failed its course guard check ({detail}).")
    if verdict in {guard.BLUEPRINT_CHILD, guard.ENROLLED_AND_BLUEPRINT_CHILD}:
        subscriptions = canvas.list(f"{resource}/blueprint_subscriptions", f"Blueprint for course {identifier}")
        parents = [row.get("blueprint_course") for row in subscriptions]
        names = [f"{_line(parent['name'])} ({numeric_id(parent['id'])})" for parent in parents
                 if isinstance(parent, dict) and parent.get("name") and parent.get("id")]
        plan.blocked = "Blueprint child. Make the change in " + (", ".join(names) if names else "its parent Blueprint") + "."
        return plan
    if folder.parent.parent.name == ARCHIVE:
        raise Blocked("The course folder belongs to an archived project.")
    status = project_status(folder)
    if status is not None and status[1]["stage"] == "pilot":
        raise Blocked("Use the pilot change workflow for this active project.")
    if (verdict == guard.ENROLLED or (count and data.get("workflow_state") not in guard._PREPUBLISH_STATES)) and not approved:
        plan.blocked = "Students are enrolled. This course needs specific approval for an enrolled-course update."
        return plan
    if data["blueprint"]:
        rows = canvas.list(f"{resource}/blueprint_templates/default/associated_courses",
                           f"sections attached to Blueprint {identifier}")
        plan.attachments = [(numeric_id(row.get("id")), _line(row.get("name") or "Course section")) for row in rows]
    return plan


def _remote(canvas, course: str, kind: str, item_id: str) -> dict:
    resource, field, key, _ = SHAPES[kind]
    data = canvas.get(sync._reviewed_body_path(course, resource, numeric_id(item_id)),
                      f"the selected item in course {course}")
    if (not isinstance(data, dict) or str(data.get(key)) != item_id or field not in data
            or (data[field] is not None and not isinstance(data[field], str))):
        raise ValueError(f"Canvas did not return the selected item and its body in course {course}.")
    if (kind == "Assignment" and (data.get("quiz_id") or data.get("is_quiz_assignment")
                                  or data.get("is_quiz_lti_assignment") or data.get("discussion_topic"))
            or kind == "Discussion" and data.get("is_announcement")):
        raise Blocked("This item is managed by a different Canvas tool.")
    return data


def _serialized(kind: str, data: dict) -> str:
    if kind == "Page":
        return data.get("body") or ""
    converters = {"Assignment": sync._assignment_record, "Discussion": sync._discussion_record}
    return sync._item_text(kind, converters[kind](data))


def _markdown(kind: str, text: str, item) -> str:
    if kind == "Page":
        return sync._html_to_md(text, title=item.meta.get("title", ""), canvas_id=item.meta.get("canvas_id"),
                                page_url=item.meta.get("page_url"))
    convert = {"Assignment": sync._assignment_json_to_md, "Discussion": sync._discussion_json_to_md}
    return convert[kind](json.loads(text))


def _mirror_edit(plan: Plan, kind: str, items: list, remote: dict, old: str, new: str) -> None:
    field = SHAPES[kind][1]
    before = remote[field] or ""
    if before.count(old) != 1:
        raise Blocked("The original text must occur exactly once in the Canvas item.")
    after = before.replace(old, new, 1)
    baseline = _serialized(kind, remote)
    related = {path for item in items for path in item.paths()}
    _safe_paths(related)
    tracked = set(_git(plan.folder, "ls-files", "-z", "--", *sorted(related)).stdout.split("\0"))
    dirty = _git(plan.folder, "--no-optional-locks", "status", "--porcelain", "--untracked-files=all",
                 "--", *sorted(related)).stdout
    if not related <= tracked or dirty:
        raise Blocked("Commit and reconcile the selected item and its linked files before batching it.")
    for item in items:
        path = Path(item.path)
        original = path.read_bytes()
        text = original.decode()
        version = item.meta.get("canvas_hash")
        if (item.meta.get("hash") != _hash(original)
                or (version != _hash(baseline.encode()) if version else text != baseline)):
            raise Blocked("Reconcile the selected item and its linked files with Canvas before batching it.")
        if kind == "Page":
            local_body = text
        else:
            local = json.loads(text)
            if not isinstance(local, dict) or str(local.get("canvas_id")) != plan.item_id:
                raise Blocked("The local item identifies a different Canvas object.")
            local_body = local.get(field) or ""
        if not isinstance(local_body, str) or local_body.count(old) != 1:
            raise Blocked("The exact original text must also occur once in each linked local copy.")
        candidate = local_body.replace(old, new, 1)
        if kind != "Page":
            local[field] = candidate
            candidate = sync._item_text(kind, local)
        plan.files[item.path] = (original, candidate.encode())
        if name := item.meta.get("markdown_path"):
            source = Path(name).read_bytes()
            expected = plan.index.get("mirror_hashes", {}).get(name)
            if _hash(source) != (expected or _hash(_markdown(kind, text, item).encode())):
                raise Blocked("The authoring draft needs reconciliation before batching this item.")
            plan.files[name] = (source, _markdown(kind, candidate, item).encode())
    plan.before, plan.after = before, after
    from course_design_guide import check_html
    guide_path = plan.folder / "course_design/agents.md"
    base_path = plan.folder / "course_design/BYUI-BASE-AGENTS.md"
    design = check_html(plan.after,
                        guide_path.read_text(encoding="utf-8") if guide_path.is_file() else None,
                        base_path.read_text(encoding="utf-8") if base_path.is_file() else None)
    blockers = [finding for finding in design if finding["level"] == "BLOCK"]
    if blockers:
        raise Blocked(f"Course {plan.id} has BLOCK design findings: " + "; ".join(
            finding["message"] for finding in blockers))
    warnings = [finding for finding in design if finding["level"] in {"WARN", "REVIEW BY EYE", "INFO"}]
    if not guide_path.is_file():
        plan.warnings.append(f"Course-specific design checks skipped for course {plan.id}: no guide found.")
    for finding in warnings:
        plan.warnings.append(f"Design {finding['level']} in course {plan.id}: {finding['message']}")


def _plan(canvas, folder: Path, identifier: str, args) -> Plan:
    plan = _status(canvas, folder, identifier, identifier in args.allow_enrolled, args.title)
    if plan.blocked:
        return plan
    with chdir(folder):
        _head(folder)
        plan.index = _mirror(folder, identifier)
        if sync.PUSH_LOG.is_symlink():
            raise Blocked("The Canvas update log must be a regular local file.")
        read_log(course_log(folder)[2])
        if plan.index.get("base_url", "").rstrip("/") != canvas.address:
            raise Blocked("The local mirror uses a different Canvas address.")
        plan.index_stamp = _digest(_json(plan.index))
        inventory = list(_items(plan.index).values())
        matches = [item for item in inventory if item.kind == args.kind
                   and normalize_title(item.meta.get("title") or "") == normalize_title(args.title)]
        keys = {_canvas_key(item) for item in matches}
        if len(keys) != 1 or None in keys:
            raise Blocked("The local mirror must identify one Canvas item with this title and type.")
        pointer = keys.pop()
        related = [item for item in inventory if _canvas_key(item) == pointer]
        plan.item_id = numeric_id(matches[0].meta.get("canvas_id"))
        resource, _, id_field, title_field = SHAPES[args.kind]
        options = {"search_term": args.title} if args.kind in {"Page", "Assignment"} else None
        rows = canvas.list(f"/courses/{identifier}/{resource}", f"matching items in course {identifier}", params=options)
        matched_ids = [str(row.get(id_field)) for row in rows
                       if normalize_title(row.get(title_field) or "") == normalize_title(args.title)]
        if matched_ids != [plan.item_id]:
            raise Blocked("Canvas must identify the same one item with this title and type.")
        remote = _remote(canvas, identifier, args.kind, plan.item_id)
        if normalize_title(remote.get(title_field) or "") != normalize_title(args.title):
            raise Blocked("The selected item was renamed in Canvas.")
        if not isinstance(remote.get("published"), bool):
            raise ValueError(f"Canvas did not confirm whether the item in course {identifier} is published.")
        plan.title, plan.published = remote[title_field], remote["published"]
        if args.kind != "Page" and plan.students and any(
                due <= datetime.now(timezone.utc) for due in _due_dates(canvas, identifier, args.kind, plan.item_id)):
            plan.warnings.append("A due date has passed. Consider changing the Master only.")
        _mirror_edit(plan, args.kind, related, remote, args.old, args.new)
    return plan


def _show(plans: list[Plan], args) -> str | None:
    print("Preview of the exact replacement in each eligible item")
    print(f"  Before {json.dumps(args.old, ensure_ascii=False)}")
    print(f"  After  {json.dumps(args.new, ensure_ascii=False)}")
    for plan in plans:
        scope = f"{plan.name} ({plan.id})"
        if plan.blocked:
            print(f"- {scope} · Not done. {plan.blocked}")
            continue
        print(f"- {scope} · {args.kind} {_line(plan.title)} · {'published' if plan.published else 'unpublished'} "
              f"· {plan.students} students enrolled")
        print(f"  Replace the exact text above in one item. Local files: {', '.join(plan.files)}")
        for identifier, name in plan.attachments:
            print(f"  A later manual Blueprint update would reach {name} ({identifier}).")
        for warning in plan.warnings:
            print(f"  {warning}")
    if not any(not plan.blocked for plan in plans):
        return None
    code = _digest(_json([args.log.as_posix(), args.max_courses, sorted(args.allow_enrolled), args.kind,
                          args.old, args.new, args.requested_by, args.reason, [plan.stamp() for plan in plans]]))
    print(f"Confirmation code: {code}")
    return code


def _log_path(path: Path) -> Path:
    path = path.expanduser()
    if path.is_symlink():
        raise ValueError("The local result log must not be a link.")
    path = path.resolve()
    if path.suffix != ".json" or not path.parent.is_dir() or any((p / ".git").exists() for p in path.parents):
        raise ValueError("Choose a local JSON result log outside Git course folders.")
    return path


def _snippets(args, folders: list[tuple[Path, str]]) -> tuple[str, str]:
    credentials = credential_path_re()
    paths = [path.expanduser().resolve() for path in (args.old_file, args.new_file)]
    if any(credentials.search(path.as_posix()) or not path.is_file() for path in paths):
        raise ValueError("Choose regular course-content files for the before and after text.")
    for folder, identifier in folders:
        rules, errors = load_zone2(folder)
        protected, _ = compile_zone2(rules, load_zone2_exempt(folder))
        if errors or any(protected.search(path.as_posix()) for path in paths):
            raise ValueError(f"The replacement files must follow the local-only file rules for course {identifier}.")
    before, after = (path.read_text(encoding="utf-8") for path in paths)
    return before, after


def _write_log(path: Path, log: dict, *, create: bool = False) -> None:
    data = (_json(log) + "\n").encode()
    if create:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
    else:
        _atomic_write(path, data)


def _journal(path: Path, log: dict, row: dict, status: str, message: str) -> None:
    row.update(status=status, detail=message)
    _write_log(path, log)
    print(f"{row['name']} ({row['id']}) · {status}. {message}", flush=True)


def _record(plan: Plan, args, remote: dict) -> None:
    if (sync.PUSH_LOG.is_symlink() or sync.INDEX_PATH.is_symlink()
            or _digest(_json(sync._load_index())) != plan.index_stamp):
        raise ValueError("The course's local Canvas records changed during the update.")
    kind = args.kind
    field = SHAPES[kind][1]
    # Keep the previewed settings as the baseline. A concurrent Canvas change
    # outside this body should still show up in the next reconciliation.
    desired = {**remote, field: plan.after}
    version = _hash(_serialized(kind, desired).encode())
    mirror_hashes = plan.index.setdefault("mirror_hashes", {})
    for item in _items(plan.index).values():
        if item.path not in plan.files:
            continue
        item.meta.update(hash=_hash(plan.files[item.path][1]), canvas_hash=version)
        mirror_hashes[item.path] = item.meta["hash"]
        if source := item.meta.get("markdown_path"):
            mirror_hashes[source] = _hash(plan.files[source][1])
            item.meta["markdown_canvas_hash"] = _hash(_markdown(kind, _serialized(kind, desired), item).encode())
    sync._save_index(plan.index)
    title = _line(plan.title)
    sync._log_push(f"Batch body edit to {title}", args.reason, list(plan.files), direction="updated")
    _, _, notes = course_log(plan.folder)
    previous = read_log(notes).rstrip()
    note = Note(datetime.now(timezone.utc), plan.id, args.requested_by,
                f"Updated the content of {title}.", args.reason)
    _atomic_write(notes, (f"{previous}\n\n" if previous else "").encode() + (note.markdown() + "\n").encode())


def _send(canvas, plan: Plan, args, log: dict, row: dict) -> bool:
    workspace = workspace_from(plan.folder)
    lock = workspace_lock(workspace) if workspace else nullcontext()
    with lock, _course_context(plan.folder, plan.id), course_lock():
        current = _plan(canvas, plan.folder, plan.id, args)
        if current.stamp() != plan.stamp():
            raise Blocked("The course or item changed after approval. Preview again.")
        if course_id(plan.folder) != plan.id:
            raise Blocked("The local course settings changed after approval.")
        advisory = StringIO()
        try:
            with redirect_stderr(advisory):
                guard.enforce(canvas.address, canvas.headers, plan.id, "write",
                              allow_override=plan.id in args.allow_enrolled, label="batch course")
        except SystemExit:
            numeric = re.search(r"returned (\d{3})", advisory.getvalue())
            detail = f" Canvas returned HTTP {numeric[1]}." if numeric else ""
            raise Blocked(f"The course guard refused course {plan.id}.{detail}") from None
        kind = args.kind
        resource, field, _, title_field = SHAPES[kind]
        remote = _remote(canvas, plan.id, kind, plan.item_id)
        if ((remote[field] or "") != plan.before or remote.get(title_field) != plan.title
                or remote.get("published") is not plan.published):
            raise Blocked("The Canvas item changed after approval. Preview again.")
        _journal(args.log, log, row, UNSURE, "Preparing the local commit and verifying the Canvas update.")
        _commit_files(plan.files, f"Prepare batch content change for Canvas course {plan.id}")
        try:
            last = _remote(canvas, plan.id, kind, plan.item_id)
            if ((last[field] or "") != plan.before or last.get(title_field) != plan.title
                    or last.get("published") is not plan.published):
                raise Blocked("The Canvas item changed before sending. Preview it again.")
        except ValueError as exc:
            _restore_local(plan)
            _journal(args.log, log, row, NOT_DONE, str(exc))
            return False
        failure = ""
        try:
            status = sync._put_reviewed_body(canvas.address, canvas.headers, plan.id, resource, plan.item_id, plan.after)
            if not 200 <= status < 300:
                failure = f"Canvas returned HTTP {status}."
        except requests.RequestException:
            failure = "Canvas did not return the write response."
        try:
            observed = _remote(canvas, plan.id, kind, plan.item_id)
            actual = observed[field] or ""
        except ValueError as exc:
            _journal(args.log, log, row, UNSURE, f"{failure} {exc}".strip())
            return False
        if actual == plan.after:
            if observed.get(title_field) != plan.title or observed.get("published") is not plan.published:
                _journal(args.log, log, row, UNSURE,
                         "The reviewed body is present, but Canvas also shows a different title or publication state.")
                return False
            _journal(args.log, log, row, DONE, f"{failure} Read back the approved Canvas body.".strip())
            _record(plan, args, remote)
            return not failure
        if actual == plan.before:
            _journal(args.log, log, row, NOT_DONE, f"{failure} Read back the original Canvas body.".strip())
            _restore_local(plan)
        else:
            from course_design_guide import check_html
            guide_path = plan.folder / "course_design/agents.md"
            base_path = plan.folder / "course_design/BYUI-BASE-AGENTS.md"
            findings = check_html(actual,
                guide_path.read_text(encoding="utf-8") if guide_path.is_file() else None,
                base_path.read_text(encoding="utf-8") if base_path.is_file() else None)
            detail = "; ".join(x["message"] for x in findings if x["level"] in {"BLOCK", "WARN"})
            _journal(args.log, log, row, UNSURE,
                     "Canvas returned a body different from both reviewed versions. " +
                     ("Read-back design findings: " + detail if detail else ""))
        return False


def _restore_local(plan: Plan) -> None:
    restored = {name: (new, old) for name, (old, new) in plan.files.items()}
    _commit_files(restored, f"Restore files after an unapplied Canvas change for course {plan.id}")


def _apply(canvas, plans: list[Plan], args) -> int:
    log = {"schema": 1, "address": canvas.address, "kind": args.kind, "courses": [
        {"id": plan.id, "name": plan.name, "folder": str(plan.folder), "item_id": plan.item_id,
         "title": plan.title, "published": plan.published,
         "before": _digest(plan.before), "after": _digest(plan.after), "status": NOT_DONE,
         "detail": plan.blocked or "Not attempted."} for plan in plans]}
    _write_log(args.log, log, create=True)
    print(f"Local results: {args.log}")
    for plan, row in zip(plans, log["courses"]):
        if plan.blocked:
            continue
        try:
            if _send(canvas, plan, args, log, row):
                continue
        except (SystemExit, OSError, ValueError) as exc:
            message = "The course guard refused this course." if isinstance(exc, SystemExit) else str(exc)
            _journal(args.log, log, row, row["status"], message)
        print("The batch stopped. Later courses have not been attempted.")
        return 2
    return 0


def _read_back(path: Path) -> int:
    log = json.loads(path.read_text(encoding="utf-8"))
    canvas = _CanvasRead()
    if log.get("schema") != 1 or log.get("address") != canvas.address or log.get("kind") not in SHAPES:
        raise ValueError("This result log belongs to a different Canvas address or format.")
    kind = log["kind"]
    _, field, _, title_field = SHAPES[kind]
    for row in log["courses"]:
        if row["status"] != UNSURE:
            print(f"{row['name']} ({row['id']}) · {row['status']}. {row['detail']}")
            continue
        if course_id(Path(row["folder"])) != row["id"]:
            raise ValueError("The course folder in the result log no longer matches its Canvas ID.")
        observed = _remote(canvas, numeric_id(row["id"]), kind, row["item_id"])
        value = _digest(observed[field] or "")
        if observed.get(title_field) != row["title"] or observed.get("published") is not row["published"]:
            _journal(path, log, row, UNSURE, "The Canvas title or publication state changed. Review the item.")
        elif value == row["after"]:
            _journal(path, log, row, DONE, "Read back the approved body. Reconcile the local files before further work.")
        elif value == row["before"]:
            _journal(path, log, row, NOT_DONE, "Read back the original body. Reconcile before previewing a new attempt.")
        else:
            _journal(path, log, row, UNSURE, "Canvas differs from both reviewed versions. Review the item.")
    return 2 if any(row["status"] == UNSURE for row in log["courses"]) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course", type=Path, action="append", default=[], metavar="FOLDER")
    parser.add_argument("--max-courses", type=int, default=DEFAULT_CAP, metavar="N",
                        help="course cap; raise it only on explicit request")
    parser.add_argument("--allow-enrolled", action="append", default=[], metavar="COURSE_ID")
    parser.add_argument("--kind", choices=SHAPES, default="Page")
    parser.add_argument("--title")
    parser.add_argument("--old-file", type=Path)
    parser.add_argument("--new-file", type=Path)
    parser.add_argument("--requested-by")
    parser.add_argument("--reason")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--confirm", metavar="CODE")
    parser.add_argument("--read-back", action="store_true", help="check uncertain results in an existing local log")
    add_write_flag(parser, "--apply", action="store_true", help="send the confirmed preview to Canvas")
    args = parser.parse_args(argv)
    try:
        args.log = _log_path(args.log)
        if args.read_back:
            if args.apply or args.confirm or args.course or args.allow_enrolled:
                parser.error("Use --read-back with the existing result log only.")
            return _read_back(args.log)
        if not all((args.course, args.title, args.old_file, args.new_file, args.requested_by, args.reason)):
            parser.error("Specify the course folders, exact title, text files, requester, and reason.")
        if args.apply != bool(args.confirm):
            parser.error("Use --apply together with the code from the preview.")
        if args.log.exists():
            raise ValueError("This log already records a batch. Check its results before preparing another.")
        folders = _scope(args.course, args.max_courses, args.allow_enrolled)
        args.old, args.new = _snippets(args, folders)
        if not args.old or args.old == args.new:
            raise ValueError("Supply nonempty original text and a different replacement.")
        args.title, args.requested_by, args.reason = map(_line, (args.title, args.requested_by, args.reason))
        if not all((args.title, args.requested_by, args.reason)):
            raise ValueError("The title, requester, and reason must contain text.")
        print("Selected courses: " + ", ".join(identifier for _, identifier in folders))
        canvas = _CanvasRead()
        plans = []
        for folder, identifier in folders:
            try:
                plans.append(_plan(canvas, folder, identifier, args))
            except Blocked as exc:
                plans.append(Plan(folder, identifier, folder.name, args.title, blocked=str(exc)))
        code = _show(plans, args)
        if not args.apply:
            return 0 if code else 2
        if args.confirm != code:
            raise ValueError("The confirmed preview no longer matches this batch. Review it again.")
        return _apply(canvas, plans, args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Could not continue the multi-course change. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

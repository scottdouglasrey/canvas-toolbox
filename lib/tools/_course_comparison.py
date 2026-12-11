"""Read a Canvas course inventory and compare it with another course."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import re

from _course_rebind import normalize_title


RESOURCES = {
    "Page": "pages",
    "Assignment": "assignments",
    "New Quiz": "assignments",
    "Classic Quiz": "quizzes",
    "Discussion": "discussion_topics",
    "Module": "modules",
}
DATES = {"due_at": "due date", "unlock_at": "available from", "lock_at": "available until"}
ASSIGNMENT = {
    **DATES, "description": "instructions", "points_possible": "points",
    "grading_type": "grading type", "submission_types": "submission types",
    "allowed_extensions": "allowed file extensions", "published": "publication",
}
FIELDS = {
    "Page": {"body": "page content", "published": "publication", "front_page": "course home page",
             "editing_roles": "editing permissions", "todo_date": "to-do date"},
    "Assignment": ASSIGNMENT,
    "New Quiz": {**ASSIGNMENT, "quiz_settings": "quiz settings"},
    "Classic Quiz": {**DATES, "description": "instructions", "points_possible": "points",
                     "quiz_type": "quiz type", "time_limit": "time limit", "allowed_attempts": "attempts",
                     "shuffle_answers": "answer order setting", "published": "publication",
                     "one_question_at_a_time": "one question at a time", "cant_go_back": "backtracking"},
    "Discussion": {**DATES, "message": "prompt", "published": "publication",
                   "discussion_type": "discussion type", "require_initial_post": "initial post requirement",
                   "points_possible": "points", "todo_date": "to-do date"},
    "Module": {"items": "items and order", "position": "module order", "unlock_at": "available from",
               "published": "publication", "require_sequential_progress": "required item order"},
    "Syllabus": {"syllabus_body": "syllabus content"},
}
HTML_FIELDS = {"body", "description", "message", "syllabus_body"}
SET_FIELDS = {"submission_types", "allowed_extensions"}


def numeric_id(value) -> str:
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("Canvas returned an invalid course or item ID.")
    return str(value)


def timestamp(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


@dataclass(frozen=True)
class Item:
    kind: str
    id: str
    title: str
    fields: dict
    updated: datetime | None
    restrictions: dict

    @property
    def title_key(self) -> tuple[str, str]:
        return self.kind, normalize_title(self.title)

    @property
    def ref(self) -> tuple[str, str]:
        return RESOURCES.get(self.kind, self.kind), self.id


@dataclass(frozen=True)
class Difference:
    left: Item | None
    right: Item | None
    fields: tuple[str, ...]
    copied: bool = False
    ambiguous: bool = False


def _item(kind: str, identifier: str, title, row: dict, course: str, address: str) -> Item:
    if not isinstance(title, str) or not title.strip():
        raise ValueError(f"Canvas returned an unnamed {kind.lower()} in course {course}.")
    fields = {}
    # Canvas rewrites its own course links during copies. Keep foreign links and
    # the linked resource itself so a different destination still shows up.
    own_links = (rf'(\b(?:href|src|data-api-endpoint)\s*=\s*["\x27])(?:{re.escape(address)})?'
                 rf'(/api/v1)?/courses/{course}(?=[/?#"\x27])')
    for key in FIELDS[kind]:
        if key not in row:
            continue
        value = row[key]
        if key in HTML_FIELDS:
            value = re.sub(own_links, lambda match: f"{match[1]}{match[2] or ''}/courses/<current>",
                           (value or "").replace("\r\n", "\n").strip())
        elif key in DATES or key == "todo_date":
            value = timestamp(value) or value
        elif key in SET_FIELDS and isinstance(value, list):
            value = sorted(value)
        fields[key] = value
    restrictions = row.get("blueprint_restrictions")
    return Item(kind, identifier, title, fields, timestamp(row.get("updated_at")),
                restrictions if isinstance(restrictions, dict) else {})


def fetch_course(canvas, identifier: str) -> dict:
    course = canvas.get(f"/courses/{identifier}", f"course {identifier}", params={"include[]": "syllabus_body"})
    if not isinstance(course, dict) or str(course.get("id")) != identifier or not isinstance(course.get("name"), str):
        raise ValueError(f"Canvas did not return course {identifier}.")
    return course


def inventory(canvas, identifier: str, course: dict) -> list[Item]:
    path = f"/courses/{identifier}"
    data = {resource: canvas.list(f"{path}/{resource}", f"{resource} in course {identifier}", params=params)
            for resource, params in {
                "pages": {"include[]": "body"},
                "assignments": {"override_assignment_dates": "false"},
                "quizzes": None,
                "discussion_topics": None,
                "modules": {"include[]": "items"},
            }.items()}
    assignments = {numeric_id(row.get("id")): row for row in data["assignments"]}
    items = []

    def add(kind: str, item_id, title, row: dict) -> None:
        items.append(_item(kind, numeric_id(item_id), title, row, identifier, canvas.address))

    for row in data["pages"]:
        page_id = numeric_id(row.get("page_id"))
        if "body" not in row:
            detail = canvas.get(f"{path}/pages/{page_id}", f"page content in course {identifier}")
            if not isinstance(detail, dict) or str(detail.get("page_id")) != page_id or "body" not in detail:
                raise ValueError(f"Canvas did not return the requested page content in course {identifier}.")
            row = detail
        add("Page", page_id, row.get("title"), row)
    for resource, kind in (("quizzes", "Classic Quiz"), ("discussion_topics", "Discussion")):
        for row in data[resource]:
            attached_id = row.get("assignment_id") or (row.get("assignment") or {}).get("id")
            attached = assignments.pop(str(attached_id), {})
            # Use assignment settings for the fields that live on the gradebook item.
            row = {**row, **{key: attached[key] for key in (*DATES, "points_possible") if key in attached}}
            add(kind, row.get("id"), row.get("title"), row)
    for item_id, row in assignments.items():
        if row.get("quiz_id") or row.get("is_quiz_assignment"):
            continue
        kind = "New Quiz" if row.get("is_quiz_lti_assignment") is True else "Assignment"
        if kind == "New Quiz" and isinstance(row.get("settings"), dict):
            row = {**row, "quiz_settings": {key: row["settings"][key] for key in
                   ("shuffle_answers", "shuffle_questions", "time_limit", "multiple_attempts")
                   if key in row["settings"]}}
        add(kind, item_id, row.get("name"), row)
    for row in data["modules"]:
        module_id = numeric_id(row.get("id"))
        children = row.get("items")
        if not isinstance(children, list) or len(children) != row.get("items_count", len(children)):
            children = canvas.list(f"{path}/modules/{module_id}/items", f"module items in course {identifier}")
        if any(not isinstance(item, dict) for item in children) or len(children) < (row.get("items_count") or 0):
            raise ValueError(f"Canvas did not return all module items in course {identifier}.")
        layout = [(item.get("type"), item.get("title"), item.get("indent", 0)) for item in children]
        add("Module", module_id, row.get("name"), {**row, "items": layout})
    if "syllabus_body" in course:
        add("Syllabus", identifier, "Syllabus", course)
    if len({item.ref for item in items}) != len(items):
        raise ValueError(f"Canvas returned duplicate item IDs for course {identifier}.")
    return items


def compare(left: list[Item], right: list[Item], mapping: dict | None = None) -> tuple[int, list[Difference]]:
    matched = 0
    differences = []
    left_open = {item.ref: item for item in left}
    right_open = {item.ref: item for item in right}

    def compare_pair(a: Item, b: Item, copied: bool = False) -> None:
        nonlocal matched
        changes = [field for field in sorted(a.fields.keys() | b.fields.keys())
                   if (field in a.fields) != (field in b.fields) or a.fields.get(field) != b.fields.get(field)]
        if a.title != b.title:
            changes.insert(0, "title")
        if a.kind != b.kind:
            changes.insert(0, "type")
        if changes:
            differences.append(Difference(a, b, tuple(changes), copied))
        else:
            matched += 1

    for ref, a in list(left_open.items()):
        target_id = (mapping or {}).get(ref[0], {}).get(ref[1])
        if target_id is None:
            continue
        target = (ref[0], numeric_id(target_id))
        b = right_open.pop(target, None)
        del left_open[ref]
        if b is None:
            differences.append(Difference(a, None, (), copied=True))
        else:
            compare_pair(a, b, copied=True)
    groups = []
    for items in (left_open, right_open):
        by_title = defaultdict(list)
        for item in items.values():
            by_title[item.title_key].append(item)
        groups.append(by_title)
    a_groups, b_groups = groups
    for key in sorted(a_groups.keys() | b_groups.keys()):
        a, b = a_groups[key], b_groups[key]
        if max(len(a), len(b)) > 1:
            differences.append(Difference(next(iter(a), None), next(iter(b), None), (), ambiguous=True))
        elif a and b:
            compare_pair(a[0], b[0])
        else:
            differences.append(Difference(next(iter(a), None), next(iter(b), None), ()))
    return matched, differences

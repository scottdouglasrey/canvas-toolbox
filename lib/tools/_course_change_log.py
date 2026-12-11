"""Course-level notes shared by Quick Changes and change reports."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re

from _project_layout import ARCHIVE, PROJECTS, QUICK_CHANGES, course_id, locate_course, read_status
from grade_guardian import compile_zone2, load_zone2, load_zone2_exempt


NOTE = re.compile(
    r"^## (\S+) — course ([1-9][0-9]*)\n"
    r"- Requested by: ([^\n]+)\n- What changed: ([^\n]+)\n- Why: ([^\n]+)$", re.MULTILINE,
)


@dataclass(frozen=True)
class Note:
    when: datetime
    course: str
    requester: str
    change: str
    reason: str

    def markdown(self) -> str:
        return (f"## {self.when.isoformat()} — course {self.course}\n"
                f"- Requested by: {self.requester}\n- What changed: {self.change}\n- Why: {self.reason}")


def instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("A timestamp needs its time zone.")
    return parsed.astimezone(timezone.utc)


def notes(markdown: str, identifier: str) -> list[Note]:
    result = []
    for when, course, requester, change, reason in NOTE.findall(markdown):
        if course == identifier:
            result.append(Note(instant(when), course, requester, change, reason))
    return result


def course_log(folder: Path) -> tuple[str, dict, Path]:
    identifier = course_id(folder)
    if folder.parent.name != QUICK_CHANGES and folder.parent.parent.name not in {PROJECTS, ARCHIVE}:
        return identifier, {"name": f"Canvas course {identifier}"}, folder / "CHANGES.md"
    readme, log = locate_course(folder)
    status, _ = read_status(readme.parent)
    course = next(course for course in status["courses"] if str(course["id"]) == identifier)
    return identifier, course, log


def read_log(path: Path) -> str:
    root = Path.cwd()
    patterns, invalid = load_zone2(root)
    protected, _ = compile_zone2(patterns, load_zone2_exempt(root))
    if invalid or protected.search(path.as_posix()):
        raise ValueError("The change log is covered by local-only rules or those rules need review.")
    if path.is_symlink() or path.parent.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("The course log must be a regular file in the course folder.")
    return path.read_text(encoding="utf-8") if path.is_file() else ""

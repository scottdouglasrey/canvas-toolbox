"""Local directory layout and status for the admin fork's course projects."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from html import escape
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote

import yaml
from dotenv import dotenv_values


PROJECTS = "Projects"
QUICK_CHANGES = "Quick Changes"
ARCHIVE = "_Archive"
WORKSPACE_NAME = "Canvas Course Repos"
ROLES = ("dev", "blueprint", "master", "sandbox", "section")
MODALITIES = ("online", "campus")
PROJECT_STAGES = {"planning", "development", "pilot-prep", "pilot", "post-pilot", "complete", "archived"}
QUICK_STAGES = {"open", "done"}


def workspace_path(path: Path) -> Path:
    root = path.expanduser().resolve()
    if any((folder / ".git").exists() for folder in (root, *root.parents)):
        raise ValueError("Choose a course workspace outside any Git repository.")
    for name in (PROJECTS, QUICK_CHANGES, ARCHIVE, "PROJECTS.md", ".projects.lock"):
        if (root / name).is_symlink():
            raise ValueError("The course workspace contains a linked project path.")
    return root


def workspace_from(path: Path) -> Path | None:
    for folder in (path.resolve(), *path.resolve().parents):
        if folder.name in {PROJECTS, QUICK_CHANGES, ARCHIVE}:
            return workspace_path(folder.parent)
        if any((folder / name).is_dir() for name in (PROJECTS, QUICK_CHANGES)):
            return workspace_path(folder)
    return None


@contextmanager
def workspace_lock(root: Path):
    """Serialize publishing a project and replacing its workspace overview."""
    with (root / ".projects.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                if not handle.tell():
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another toolbox operation is updating this course workspace.") from exc
        yield


def course_id(path: Path) -> str:
    settings = path / ".env"
    if settings.is_symlink() or not settings.is_file():
        raise ValueError("Open a course folder with its own course settings.")
    value = dotenv_values(settings, interpolate=False).get("CANVAS_COURSE_ID", "")
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]*", value):
        raise ValueError("Open a course folder with a Canvas course ID in its own settings.")
    return value


def read_status(folder: Path) -> tuple[dict, str] | None:
    readme = folder / "README.md"
    if readme.is_symlink():
        raise ValueError(f"{folder.name} has a linked project README.")
    if not readme.is_file():
        return None
    lines = readme.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
        status = yaml.safe_load("\n".join(lines[1:end]))
    except (ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"{folder.name} has unreadable project status in its README.") from exc
    if not isinstance(status, dict) or "stage" not in status:
        return None
    stages = QUICK_STAGES if folder.parent.name == QUICK_CHANGES else PROJECT_STAGES
    required = {"stage", "courses", "pilot_instructor", "pilot_term", "toolbox_version", "last_updated"}
    if (not required <= status.keys() or not isinstance(status["stage"], str)
            or status["stage"] not in stages or not isinstance(status["courses"], list)
            or not status["courses"] or not isinstance(status["toolbox_version"], str)
            or any(status[key] is not None and not isinstance(status[key], str)
                   for key in ("pilot_instructor", "pilot_term"))):
        raise ValueError(f"{folder.name} has incomplete project status in its README.")
    ids = set()
    for course in status["courses"]:
        if (not isinstance(course, dict) or not {"id", "role", "name", "term"} <= course.keys()
                or not re.fullmatch(r"[1-9][0-9]*", str(course["id"]))
                or course["role"] not in ROLES or not isinstance(course["name"], str)
                or (course["term"] is not None and not isinstance(course["term"], str))
                or ("modality" in course and course["modality"] not in MODALITIES)
                or str(course["id"]) in ids):
            raise ValueError(f"{folder.name} has an invalid course entry in its README.")
        ids.add(str(course["id"]))
    for course in status["courses"]:
        if "source_id" in course and (
            course["role"] != "blueprint" or not any(
                str(source["id"]) == str(course["source_id"]) and source["role"] in {"dev", "master"}
                and source.get("modality") == course.get("modality") for source in status["courses"])
        ):
            raise ValueError(f"{folder.name} has an invalid semester Blueprint source in its README.")
    if folder.parent.name == QUICK_CHANGES and len(ids) != 1:
        raise ValueError(f"{folder.name} must describe one Quick Changes course.")
    try:
        date.fromisoformat(str(status["last_updated"]))
    except ValueError as exc:
        raise ValueError(f"{folder.name} has an invalid last updated date in its README.") from exc
    body = "\n".join(lines[end + 1:])
    return status, body


def write_status(folder: Path, *, title: str, courses: list[dict], version: str,
                 updated: str, quick: bool, brief: str = "") -> None:
    status = {
        "stage": "open" if quick else "planning",
        "courses": courses,
        "pilot_instructor": None,
        "pilot_term": None,
        "toolbox_version": version,
        "last_updated": updated,
    }
    header = yaml.safe_dump(status, sort_keys=False, allow_unicode=True)
    body = f"\n# {title}\n" + (f"\n{brief.strip()}\n" if brief.strip() else "")
    (folder / "README.md").write_text(f"---\n{header}---\n{body}", encoding="utf-8")
    (folder / "CHANGES.md").touch()


def status_entries(root: Path, *, include_archive: bool = False) -> list[tuple[Path, dict, str]]:
    entries = []
    lanes = (PROJECTS, QUICK_CHANGES, ARCHIVE) if include_archive else (PROJECTS, QUICK_CHANGES)
    for lane in lanes:
        directory = root / lane
        if not directory.exists():
            continue
        for folder in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
            if folder.name.startswith(".") or folder.is_symlink() or not folder.is_dir():
                continue
            if record := read_status(folder):
                entries.append((folder, *record))
    return entries


def refresh_overview(root: Path) -> Path:
    def cell(value) -> str:
        return escape(" ".join(str(value).split())).replace("|", "&#124;").replace("[", "&#91;").replace("]", "&#93;")

    lines = ["# Projects", "", "| Project | Stage | Courses | Guide | Last updated |", "| --- | --- | --- | --- | --- |"]
    for folder, status, _ in status_entries(root, include_archive=True):
        label = cell(folder.name)
        href = quote((folder / "README.md").relative_to(root).as_posix())
        courses = "<br>".join(cell(f"{c['name']} ({c['id']}, {c['role']})" +
                                   f" · {c.get('modality', 'modality unconfirmed')}" +
                                   (f" · {c['term']}" if c["term"] else "")) for c in status["courses"])
        guide_states = {guide.get("status", "not found") if isinstance(guide, dict) else "not found"
                        for guide in (c.get("guide") for c in status["courses"])}
        guide = "out of date" if "out of date" in guide_states else ("found" if "found" in guide_states else "not found")
        lines.append(f"| [{label}]({href}) | {status['stage']} | {courses} | {guide} | {status['last_updated']} |")
    output = root / "PROJECTS.md"
    with TemporaryDirectory(dir=root) as staging:
        temporary = Path(staging) / output.name
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.replace(output)
    return output


def locate_course(path: Path) -> tuple[Path, Path]:
    course = path.resolve()
    if course.parent.name == QUICK_CHANGES:
        holder = course
    elif course.parent.parent.name in {PROJECTS, ARCHIVE}:
        holder = course.parent
    else:
        raise ValueError("This course folder is outside the project or Quick Changes layout.")
    identifier = course_id(course)
    if not course.name.endswith(f" ({identifier})"):
        raise ValueError("The course folder name and its Canvas course ID disagree.")
    record = read_status(holder)
    if not record or identifier not in {str(c["id"]) for c in record[0]["courses"]}:
        raise ValueError("The project's README does not list this Canvas course.")
    return holder / "README.md", holder / "CHANGES.md"


def project_status(folder: Path) -> tuple[Path, dict] | None:
    """Return the active workspace project for an immediate course folder."""
    project = folder.parent
    if project.parent.name != PROJECTS:
        return None
    readme, _ = locate_course(folder)
    status, _ = read_status(readme.parent)
    return project, status


def blueprint_source(status: dict, blueprint: dict) -> dict:
    """Resolve a recorded copy relationship, including older single-source projects."""
    identifier = blueprint.get("source_id")
    candidates = [row for row in status["courses"] if row["role"] in {"dev", "master"}
                  and (identifier is None or str(row["id"]) == str(identifier))]
    if len(candidates) != 1:
        raise ValueError("Record the source of this semester Blueprint in the project README first.")
    return candidates[0]


def pilot_blueprint(status: dict, term: str) -> dict:
    candidates = [row for row in status["courses"] if row["role"] == "blueprint"]
    recorded = status.get("pilot_blueprint_id")
    if recorded is not None:
        candidates = [row for row in candidates if str(row["id"]) == str(recorded)]
    elif len(candidates) > 1:
        candidates = [row for row in candidates if row["term"] == term]
    if len(candidates) != 1:
        raise ValueError("Record one semester Blueprint for the pilot term in the project README.")
    return candidates[0]


def replace_status(project: Path, status: dict) -> None:
    """Replace YAML front matter and preserve the README body byte for byte."""
    readme = project / "README.md"
    if readme.is_symlink() or not readme.is_file():
        raise ValueError("The project needs its own README.")
    lines = readme.read_bytes().splitlines(keepends=True)
    end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip(b"\r\n") == b"---"), None)
    if not lines or lines[0].rstrip(b"\r\n") != b"---" or end is None:
        raise ValueError("The project needs a valid README status block.")
    header = yaml.safe_dump(status, sort_keys=False, allow_unicode=True)
    with TemporaryDirectory(dir=project) as staging:
        replacement = Path(staging) / readme.name
        replacement.write_bytes(f"---\n{header}---\n".encode() + b"".join(lines[end + 1:]))
        replacement.chmod(readme.stat().st_mode & 0o777)
        replacement.replace(readme)

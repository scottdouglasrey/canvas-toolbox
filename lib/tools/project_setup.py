#!/usr/bin/env python3
"""Set up a local Canvas project or prepare a reusable Quick Changes course folder."""
from __future__ import annotations

import argparse
from contextlib import chdir
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from urllib.parse import urljoin, urlsplit

import requests

import _canvas_retry
from _env_loader import _global_values

from _project_layout import (
    ARCHIVE, PROJECTS, QUICK_CHANGES, ROLES, WORKSPACE_NAME, course_id, read_status,
    refresh_overview, replace_status, status_entries, workspace_from, workspace_lock, workspace_path, write_status,
)


INSTALL_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class CourseSpec:
    id: str
    role: str


@dataclass(frozen=True)
class CoursePreview:
    name: str
    code: str
    term: str | None
    blueprint: bool
    child: bool
    students: int
    workflow_state: str = ""
    blueprint_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SetupPlan:
    root: Path
    source: Path
    revision: str
    title: str
    brief: str
    quick: bool
    address: str
    courses: tuple[tuple[CourseSpec, CoursePreview], ...]
    mirror_sections: frozenset[str]

    def creates_mirror(self, spec: CourseSpec) -> bool:
        return spec.role != "section" or spec.id in self.mirror_sections

    def confirmation(self) -> str:
        data = asdict(self)
        data.update(root=str(self.root), source=str(self.source), mirror_sections=sorted(self.mirror_sections))
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _spec(text: str) -> CourseSpec:
    identifier, _, role = text.partition(":")
    if not re.fullmatch(r"[1-9][0-9]*", identifier) or role not in ROLES:
        raise argparse.ArgumentTypeError(f"Use ID:role with one of {', '.join(ROLES)}.")
    return CourseSpec(identifier, role)


def _part(value: str) -> str:
    folded = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", " ".join(value.split())).strip(" .")
    if not folded or folded in {".", ".."}:
        raise ValueError("A course or project needs a usable folder name.")
    return folded


def _folder_name(base: str, suffix: str = "") -> str:
    suffix = _part(suffix) if suffix else ""
    tail = f" {suffix}" if suffix else ""
    remaining = 240 - len(tail.encode("utf-8"))
    if remaining < 1:
        raise ValueError("A project or course folder name is too long.")
    return _part(base).encode("utf-8")[:remaining].decode("utf-8", errors="ignore").rstrip(" .") + tail


def _environment() -> dict[str, str]:
    # The new folder supplies its own course setting and the toolbox loads
    # credentials from the shared token file. A caller's course cannot leak in.
    excluded = {"CANVAS_API_TOKEN", "CANVAS_BASE_URL", "CANVAS_MODE", "CB_COURSE_SWITCH",
                "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
    env = {key: value for key, value in os.environ.items()
           if key not in excluded and not key.endswith("_COURSE_ID")}
    env["CB_UPDATE_PINGS_OFF"] = "1"
    return env


def _git(root: Path, *args: str, required: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "--literal-pathspecs", "-C", str(root), *args],
                            text=True, capture_output=True, env=_environment())
    if required and result.returncode:
        if "identity unknown" in result.stderr.lower():
            raise ValueError("Git needs an author name and email to record the initial refresh.")
        raise ValueError(f"Git could not complete the {args[0]} step for {root.name}.")
    return result


def _source() -> Path:
    if (INSTALL_ROOT / "FORK.md").is_file():
        return INSTALL_ROOT
    clone = INSTALL_ROOT / ".canvas-toolbox"
    if (clone / ".git").exists():
        path = Path(_git(clone, "remote", "get-url", "origin").stdout.strip())
        if path.is_absolute() and (path / "FORK.md").is_file():
            return path.resolve()
    raise ValueError("Run project setup from the local admin fork or one of its installed course folders.")


class _CanvasRead:
    """Read course details with the shared credentials and retry behavior."""

    def __init__(self):
        credentials, _ = _global_values()
        token = credentials.get("CANVAS_API_TOKEN")
        address = credentials.get("CANVAS_BASE_URL", "").strip().rstrip("/")
        if not token or not address:
            raise ValueError("The Canvas token or address is missing from the token file.")
        if "://" not in address:
            address = f"https://{address}"
        parsed = urlsplit(address)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or any(
                value is not None for value in (parsed.username, parsed.password)) or parsed.query or parsed.fragment:
            raise ValueError("The Canvas address in the token file is invalid.")
        self.address = address
        self.headers = {"Authorization": f"Bearer {token}"}

    def get(self, endpoint: str, what: str, *, params: dict | None = None):
        payload, _ = self._get(f"{self.address}/api/v1{endpoint}", what, params)
        return payload

    def list(self, endpoint: str, what: str, *, params: dict | None = None,
             envelope: str | None = None) -> list[dict]:
        url = f"{self.address}/api/v1{endpoint}"
        expected = urlsplit(url)
        query = {"per_page": 100, **(params or {})}
        seen, items = set(), []
        while url:
            if url in seen or urlsplit(url)[:3] != expected[:3]:
                raise ValueError(f"Canvas returned an unexpected page link while checking {what}.")
            seen.add(url)
            content, next_link = self._get(url, what, query)
            if envelope and isinstance(content, dict):
                content = content.get(envelope)
            if not isinstance(content, list) or any(not isinstance(entry, dict) for entry in content):
                raise ValueError(f"Canvas returned an unreadable list for {what}.")
            items.extend(content)
            url = urljoin(url, next_link) if next_link else None
            query = None
        return items

    def _get(self, url: str, what: str, params: dict | None):
        try:
            response = _canvas_retry.request("GET", url, headers=self.headers,
                                             params=params, timeout=30, allow_redirects=False, client=requests)
        except requests.RequestException:
            raise ValueError(f"Canvas did not answer the check for {what}.") from None
        if response.status_code != 200:
            raise ValueError(f"Canvas returned HTTP {response.status_code} while checking {what}.")
        try:
            content = response.json()
        except ValueError:
            raise ValueError(f"Canvas sent unreadable data for {what}.") from None
        next_link = next((link.get("url") for link in requests.utils.parse_header_links(
            getattr(response, "headers", {}).get("Link", "")) if link.get("rel") == "next"), None)
        return content, next_link


def _lookup_courses(specs: list[CourseSpec], canvas: _CanvasRead | None = None) -> tuple[str, dict[str, CoursePreview]]:
    canvas = canvas or _CanvasRead()
    courses = {}
    for spec in specs:
        endpoint = f"/courses/{spec.id}"
        course = canvas.get(endpoint, f"course details for course {spec.id}",
                            params={"include[]": ["term", "total_students"]})
        if not isinstance(course, dict) or str(course.get("id")) != spec.id:
            raise ValueError(f"Canvas did not return the requested course {spec.id}.")
        name, code = course.get("name"), course.get("course_code")
        term_data = course.get("term")
        term = term_data.get("name") if isinstance(term_data, dict) else None
        parent, students = course.get("blueprint"), course.get("total_students")
        if (not all(isinstance(value, str) and value.strip() for value in (name, code))
                or "term" not in course or (term_data is not None and not isinstance(term, str))
                or not isinstance(parent, bool) or type(students) is not int or students < 0):
            raise ValueError(f"Canvas did not return complete course details for course {spec.id}.")
        subscriptions = canvas.get(f"{endpoint}/blueprint_subscriptions", f"Blueprint child status for course {spec.id}")
        if not isinstance(subscriptions, list) or any(not isinstance(item, dict) for item in subscriptions):
            raise ValueError(f"Canvas returned unreadable Blueprint child status for course {spec.id}.")
        parents = [item.get("blueprint_course") for item in subscriptions]
        blueprint_names = tuple(entry["name"] for entry in parents
                                if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                                and entry["name"].strip())
        courses[spec.id] = CoursePreview(name, code, term, parent, bool(subscriptions), students,
                                         course.get("workflow_state") or "", blueprint_names)
    return canvas.address, courses


def _show_preview(plan: SetupPlan) -> None:
    target = "Quick Changes" if plan.quick else f"project {plan.title}"
    print(f"Canvas course preview for {target} in {plan.root}")
    print(f"Canvas address: {plan.address}")
    for spec, course in plan.courses:
        enrolled = f"yes ({course.students})" if course.students else "no"
        name, code, term = (" ".join(value.split()) for value in (course.name, course.code, course.term or "not specified"))
        print(f"- {name} ({spec.id}), code {code}, term {term}")
        print(f"  Blueprint: {'yes' if course.blueprint else 'no'}. "
              f"Blueprint child: {'yes' if course.child else 'no'}. Students enrolled: {enrolled}.")
        if plan.creates_mirror(spec):
            action = "prepare a course folder and mirror if needed"
        elif plan.quick:
            action = "prepare a course folder without an initial mirror"
        else:
            action = "record in the project README only"
        print(f"  Requested role: {spec.role}. Plan: {action}.")
        if spec.role != "section" and course.child:
            print("  Role check: this is a Blueprint child. Use section for a live child course.")
        if spec.role == "blueprint" and not course.blueprint:
            print("  Role check: the requested Blueprint course is not a Blueprint parent.")
        if spec.role != "blueprint" and course.blueprint:
            print("  Role check: this course is a Blueprint parent. Check whether the blueprint role fits.")
        if course.students and spec.role != "section":
            print("  Role check: this course already has students. Check whether the section role fits.")
    print(f"Confirmation code: {plan.confirmation()}")


def _install(folder: Path, source: Path) -> None:
    command = [sys.executable, str(source / "lib/tools/cb_flatten.py"), "--course-root", str(folder),
               "--remote", str(source), "--apply", "--no-token-check"]
    result = subprocess.run(command, cwd=folder, env=_environment(), text=True, capture_output=True)
    if result.returncode:
        raise ValueError("The local toolbox could not be installed into the new course folder.")


def _pull(folder: Path, identifier: str, address: str) -> None:
    command = [sys.executable, str(folder / "lib/tools/project_setup.py"), "_initial-pull", identifier, address]
    result = subprocess.run(command, cwd=folder, env=_environment(), text=True, capture_output=True)
    if result.returncode:
        # The child emits a bounded error with no response body or credentials.
        error = next((line for line in result.stderr.splitlines() if line.startswith("Initial refresh: ")), "")
        raise ValueError(f"Could not refresh Canvas course {identifier}. {error.removeprefix('Initial refresh: ')}".strip())


def _initial_pull(identifier: str, address: str) -> int:
    import canvas_sync

    try:
        if canvas_sync.CANVAS_COURSE_ID != identifier or course_id(Path.cwd()) != identifier:
            raise ValueError("The new folder's Canvas course ID disagrees with the request.")
        if canvas_sync.INDEX_PATH.exists():
            raise ValueError("The initial refresh requires a new course folder.")
        if not canvas_sync.CANVAS_API_TOKEN or not canvas_sync.CANVAS_BASE_URL:
            raise ValueError("The Canvas token or address is missing from the token file.")
        if canvas_sync.CANVAS_BASE_URL != address:
            raise ValueError("The Canvas address changed after the preview.")
        canvas_sync.QUIET = True
        canvas_sync.pull_complete_course()
    except canvas_sync.requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else None
        print(f"Initial refresh: Canvas returned HTTP {code}." if code else
              "Initial refresh: Canvas refused the refresh.", file=sys.stderr)
        return 2
    except canvas_sync.requests.RequestException:
        print("Initial refresh: Canvas did not answer the refresh.", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if str(exc).startswith(("Canvas ", "The ")) else "The course could not be mirrored completely."
        print(f"Initial refresh: {message}", file=sys.stderr)
        return 2
    return 0


def _init_repo(folder: Path, source: Path, identifier: str) -> None:
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    for key in ("user.name", "user.email"):
        if not _git(folder, "config", "--get", key, required=False).stdout.strip():
            value = _git(source, "config", "--get", key, required=False).stdout.strip()
            if value:
                _git(folder, "config", "--local", key, value)
    (folder / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
    template = (source / "scaffold/gitignore").read_text(encoding="utf-8")
    lines = [line for line in template.splitlines() if line not in {"course/", "course_src/"}]
    lines.extend(("", "# Keep course content in local Git. Keep runtime and private files out.",
                  "/grading/", "/.env", "/.canvas/", "/course_ref/", "/.canvas-toolbox-approvals.json",
                  "/.claude/settings.json", "/.claude/CLAUDE.md", "/.codex/hooks.json", "",
                  "# The shipped grading template allows its own sample README.",
                  "/scaffold/grading/answer_keys/"))
    (folder / ".gitignore").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _setup_course(folder: Path, plan: SetupPlan, spec: CourseSpec) -> set[str]:
    _init_repo(folder, plan.source, spec.id)
    _install(folder, plan.source)
    if (_git(folder, "remote").stdout.strip() or
            _git(folder / ".canvas-toolbox", "rev-parse", "HEAD").stdout.strip() != plan.revision):
        raise ValueError("The course folder did not install the expected local toolbox revision.")
    if not plan.creates_mirror(spec):
        return set()
    _pull(folder, spec.id, plan.address)
    index = json.loads((folder / ".canvas/index.json").read_text(encoding="utf-8"))
    if (str(index.get("course_id")) != spec.id or str(index["course"].get("canvas_id")) != spec.id
            or index.get("base_url") != plan.address):
        raise ValueError("The course mirror disagrees with the requested Canvas course.")
    return set(index["mirror_hashes"])


def _first_commit(folder: Path, today: str, quick: bool, mirror: set[str], pulled: bool) -> None:
    from _canvas_reconcile import _safe_paths

    with chdir(folder):
        _safe_paths(mirror)
    files = [".gitignore", *sorted(mirror)]
    files.extend(name for name in ("AGENTS.md", "GLOSSARY-MAP.md", "pyproject.toml") if (folder / name).is_file())
    if quick:
        files.extend(("README.md", "CHANGES.md"))
    _git(folder, "add", "-f", "--", *files)
    message = "Initial pull from Canvas" if pulled else "Set up local course folder"
    _git(folder, "commit", "-qm", f"{message}, {today}")


def _matches(status: dict, requests: list[CourseSpec]) -> bool:
    return {(str(c["id"]), c["role"]) for c in status["courses"]} == {(c.id, c.role) for c in requests}


def _adds_pilot_blueprint(status: dict, requests: list[CourseSpec]) -> bool:
    before = {(str(c["id"]), c["role"]) for c in status["courses"]}
    after = {(c.id, c.role) for c in requests}
    additions = after - before
    return (status["stage"] == "pilot-prep" and before < after
            and all(role != "blueprint" for _, role in before)
            and sum(role == "blueprint" for _, role in additions) == 1
            and all(role in {"blueprint", "section"} for _, role in additions))


def _check_existing_course(folder: Path, identifier: str, *, allow_missing_mirror: bool = False) -> bool:
    if (folder.is_symlink() or not (folder / ".git").exists()
            or not (folder / ".canvas-toolbox/.git").exists() or course_id(folder) != identifier):
        raise ValueError(f"Check the existing local folder for Canvas course {identifier} before reusing it.")
    mirror = folder / ".canvas/index.json"
    if (mirror.parent.is_symlink() or mirror.is_symlink()
            or (not mirror.is_file() and (mirror.exists() or not allow_missing_mirror))):
        raise ValueError(f"The existing folder for Canvas course {identifier} has no verified course mirror.")
    if (_git(folder, "remote").stdout.strip() or
            (mirror.is_file() and str(json.loads(mirror.read_text(encoding="utf-8")).get("course_id")) != identifier)):
        raise ValueError(f"The existing folder's Canvas course ID or Git settings need review ({identifier}).")
    _git(folder, "rev-parse", "--verify", "HEAD")
    return mirror.is_file()


def _existing(lane: Path, plan: SetupPlan) -> tuple[Path | None, set[str]]:
    specs = [spec for spec, _ in plan.courses]
    if plan.quick:
        spec = specs[0]
        identifier = spec.id
        matches = [p for p in lane.iterdir() if p.name.endswith(f" ({identifier})")]
        if not matches:
            return None, set()
        if len(matches) != 1 or matches[0].is_symlink():
            raise ValueError(f"Several or linked Quick Changes paths match Canvas course {identifier}.")
        candidate = matches[0]
        record = read_status(candidate)
        if not record or not _matches(record[0], specs):
            raise ValueError(f"The existing Quick Changes folder for course {identifier} needs review before reuse.")
        has_mirror = _check_existing_course(candidate, identifier, allow_missing_mirror=spec.role == "section")
        if not has_mirror and plan.creates_mirror(spec):
            raise ValueError(f"{candidate} already exists. Use the course refresh from that folder to add its mirror.")
        return candidate, {identifier}
    matches = [(folder, status) for folder, status, body in status_entries(plan.root) if folder.parent == lane
               and body.lstrip().splitlines()[:1] == [f"# {plan.title}"]
               and (_matches(status, specs) or _adds_pilot_blueprint(status, specs))]
    if not matches:
        return None, set()
    if len(matches) != 1:
        raise ValueError("Several existing projects match this request.")
    project, status = matches[0]
    recorded = {str(course["id"]) for course in status["courses"]}
    present = set()
    for spec in specs:
        candidates = [p for p in project.iterdir() if p.name.endswith(f" ({spec.id})")]
        if spec.id not in recorded:
            if candidates:
                raise ValueError(f"The project already has an unrecorded folder for Canvas course {spec.id}.")
            continue
        if not candidates and spec.role == "section":
            continue
        if len(candidates) != 1:
            raise ValueError(f"The existing project needs one verified folder for Canvas course {spec.id}.")
        _check_existing_course(candidates[0], spec.id)
        present.add(spec.id)
    return project, present


def _status(spec: CourseSpec, course: CoursePreview) -> dict:
    return {"id": int(spec.id), "role": spec.role, "name": course.name, "term": course.term}


def _setup(plan: SetupPlan) -> tuple[Path, str]:
    root = workspace_path(plan.root)
    root.mkdir(parents=True, exist_ok=True)
    with workspace_lock(root):
        for name in (PROJECTS, QUICK_CHANGES, ARCHIVE):
            (root / name).mkdir(exist_ok=True)
        status_entries(root)
        lane = root / (QUICK_CHANGES if plan.quick else PROJECTS)
        existing, present = _existing(lane, plan)
        to_prepare = [(spec, course) for spec, course in plan.courses
                      if spec.id not in present and (plan.quick or plan.creates_mirror(spec))]
        if existing and not to_prepare:
            refresh_overview(root)
            return existing, "Using existing"
        updated_status = None
        if existing:
            status, _ = read_status(existing)
            if status["stage"] == "pilot":
                raise ValueError("Prepare additional course folders before the pilot toolbox is frozen.")
            recorded = {str(course["id"]) for course in status["courses"]}
            added = [_status(spec, course) for spec, course in plan.courses if spec.id not in recorded]
            if added:
                updated_status = {**status, "courses": [*status["courses"], *added],
                                  "last_updated": date.today().isoformat()}

        anchor, anchor_course = min(plan.courses, key=lambda pair: ROLES.index(pair[0].role))
        label = anchor_course.code
        if existing:
            destination = existing
        elif plan.quick:
            destination = lane / _folder_name(label, f"({anchor.id})")
        else:
            base = _folder_name(plan.title) if plan.title.casefold().startswith(_part(label).casefold() + " ") else _folder_name(label, plan.title)
            destination = lane / base
        version = tomllib.loads(_git(plan.source, "show", f"{plan.revision}:pyproject.toml").stdout)["project"]["version"]
        today = date.today().isoformat()
        with TemporaryDirectory(prefix=".project-setup-", dir=root) as scratch:
            project = Path(scratch) / "project"
            project.mkdir()
            for spec, course in to_prepare:
                term = f" {course.term}" if spec.role in {"blueprint", "section"} and course.term else ""
                folder = project / (destination.name if plan.quick else
                                     _folder_name(label, f"{spec.role.title()}{term} ({spec.id})"))
                print(f"Preparing local course {spec.id} ({spec.role}).", flush=True)
                mirror = _setup_course(folder, plan, spec)
                if plan.quick:
                    write_status(folder, title=course.name, courses=[_status(spec, course)], version=version,
                                 updated=today, quick=True)
                _first_commit(folder, today, plan.quick, mirror, plan.creates_mirror(spec))
            if existing:
                _publish_courses(project, destination, updated_status)
            else:
                if any(p.name.casefold() == destination.name.casefold() for p in lane.iterdir()):
                    raise ValueError(f"A folder named {destination.name} already exists. Its contents were preserved.")
                if plan.quick:
                    project = project / destination.name
                else:
                    write_status(project, title=plan.title,
                                 courses=[_status(spec, course) for spec, course in plan.courses],
                                 version=version, updated=today, quick=False, brief=plan.brief)
                project.rename(destination)
        try:
            refresh_overview(root)
        except (OSError, ValueError) as exc:
            raise ValueError(f"The course setup is at {destination}. The overview could not be refreshed. {exc}") from exc
        return destination, "Added course folders to" if existing else "Created"


def _publish_courses(staging: Path, project: Path, status: dict | None) -> None:
    folders = list(staging.iterdir())
    occupied = {path.name.casefold() for path in project.iterdir()}
    if any(folder.name.casefold() in occupied for folder in folders):
        raise ValueError("A course folder name is already in use. Its contents were preserved.")
    moved = []
    try:
        for folder in folders:
            folder.rename(project / folder.name)
            moved.append(folder)
        if status is not None:
            replace_status(project, status)
    except (OSError, ValueError):
        for folder in reversed(moved):
            (project / folder.name).rename(folder)
        raise


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) == 3 and arguments[0] == "_initial-pull":
        return _initial_pull(arguments[1], arguments[2])
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    project = actions.add_parser("project", help="set up a project and its course folders")
    project.add_argument("name", help="project name")
    project.add_argument("--brief", default="", help="optional project brief for the README")
    quick = actions.add_parser("quick", help="prepare or reuse a Quick Changes course folder")
    for action in (project, quick):
        action.add_argument("--course", action="append", required=True, type=_spec, metavar="ID:ROLE",
                            help="course ID and role (repeat for projects with several courses)")
        action.add_argument("--workspace", type=Path, help="course workspace, when different from the default")
        action.add_argument("--mirror-section", action="append", default=[], metavar="ID",
                            help="include an initial mirror for this section course")
        action.add_argument("--confirm", metavar="CODE", help="apply the preview after the instructor confirms")
    args = parser.parse_args(arguments)
    try:
        source = _source()
        root = workspace_path(args.workspace or workspace_from(Path.cwd()) or source.parent / WORKSPACE_NAME)
        quick = args.action == "quick"
        if len({spec.id for spec in args.course}) != len(args.course) or (quick and len(args.course) != 1):
            raise ValueError("Choose distinct Canvas courses, with exactly one course for Quick Changes.")
        title = "" if quick else _part(args.name)
        mirror_sections = frozenset(args.mirror_section)
        if not mirror_sections <= {spec.id for spec in args.course if spec.role == "section"}:
            raise ValueError("Choose a course with the section role for each requested section mirror.")
        revision = _git(source, "rev-parse", "--verify", "refs/heads/main").stdout.strip()
        address, courses = _lookup_courses(args.course)
        plan = SetupPlan(root, source, revision, title, getattr(args, "brief", ""), quick, address,
                         tuple((spec, courses[spec.id]) for spec in args.course), mirror_sections)
        if args.confirm != plan.confirmation():
            _show_preview(plan)
            if args.confirm is not None:
                raise ValueError("The confirmation does not match this preview. Review the details again.")
            return 0
        folder, action = _setup(plan)
        print(f"{action} {folder}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Could not set up the course folder. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

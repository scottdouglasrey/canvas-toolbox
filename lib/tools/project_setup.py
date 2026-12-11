#!/usr/bin/env python3
"""Set up a local Canvas project or prepare a reusable Quick Changes course folder."""
from __future__ import annotations

import argparse
from contextlib import chdir
from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from _project_layout import (
    ARCHIVE, PROJECTS, QUICK_CHANGES, ROLES, WORKSPACE_NAME, course_id, read_status,
    refresh_overview, status_entries, workspace_from, workspace_lock, workspace_path, write_status,
)


INSTALL_ROOT = Path(__file__).resolve().parents[2]
ROLE_LABELS = {"dev": "Dev", "blueprint": "Blueprint", "master": "Master", "sandbox": "Sandbox"}


@dataclass(frozen=True)
class CourseSpec:
    id: str
    role: str


def _spec(text: str) -> CourseSpec:
    identifier, _, role = text.partition(":")
    if not re.fullmatch(r"[1-9][0-9]*", identifier) or role not in ROLES:
        raise argparse.ArgumentTypeError("Use ID:role with role dev, blueprint, master, or sandbox.")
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


def _install(folder: Path, source: Path) -> None:
    command = [sys.executable, str(source / "lib/tools/cb_flatten.py"), "--course-root", str(folder),
               "--remote", str(source), "--apply", "--no-token-check"]
    result = subprocess.run(command, cwd=folder, env=_environment(), text=True, capture_output=True)
    if result.returncode:
        raise ValueError("The local toolbox could not be installed into the new course folder.")


def _pull(folder: Path, identifier: str) -> None:
    command = [sys.executable, str(folder / "lib/tools/project_setup.py"), "_initial-pull", identifier]
    result = subprocess.run(command, cwd=folder, env=_environment(), text=True, capture_output=True)
    if result.returncode:
        # The child emits a bounded error with no response body or credentials.
        error = next((line for line in result.stderr.splitlines() if line.startswith("Initial refresh: ")), "")
        raise ValueError(f"Could not refresh Canvas course {identifier}. {error.removeprefix('Initial refresh: ')}".strip())


def _initial_pull(identifier: str) -> int:
    import canvas_sync

    try:
        if canvas_sync.CANVAS_COURSE_ID != identifier or course_id(Path.cwd()) != identifier:
            raise ValueError("The new folder's Canvas course ID disagrees with the request.")
        if canvas_sync.INDEX_PATH.exists():
            raise ValueError("The initial refresh requires a new course folder.")
        if not canvas_sync.CANVAS_API_TOKEN or not canvas_sync.CANVAS_BASE_URL:
            raise ValueError("The Canvas token or address is missing from the token file.")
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


def _setup_course(folder: Path, source: Path, revision: str, requested: CourseSpec) -> tuple[dict, str]:
    _init_repo(folder, source, requested.id)
    _install(folder, source)
    if (_git(folder, "remote").stdout.strip() or
            _git(folder / ".canvas-toolbox", "rev-parse", "HEAD").stdout.strip() != revision):
        raise ValueError("The course folder did not install the expected local toolbox revision.")
    _pull(folder, requested.id)
    index = json.loads((folder / ".canvas/index.json").read_text(encoding="utf-8"))
    meta = index["course"]
    if str(index.get("course_id")) != requested.id or str(meta.get("canvas_id")) != requested.id:
        raise ValueError("The course mirror disagrees with the requested Canvas course.")
    name = meta.get("name") or meta.get("course_code") or f"Course {requested.id}"
    return ({"id": int(requested.id), "role": requested.role, "name": name, "term": meta.get("term")},
            meta.get("course_code") or name)


def _first_commit(folder: Path, today: str, quick: bool) -> None:
    from _canvas_reconcile import _safe_paths

    index = json.loads((folder / ".canvas/index.json").read_text(encoding="utf-8"))
    mirror = set(index["mirror_hashes"])
    with chdir(folder):
        _safe_paths(mirror)
    files = [".gitignore", *sorted(mirror)]
    files.extend(name for name in ("AGENTS.md", "GLOSSARY-MAP.md", "pyproject.toml") if (folder / name).is_file())
    if quick:
        files.extend(("README.md", "CHANGES.md"))
    _git(folder, "add", "-f", "--", *files)
    _git(folder, "commit", "-qm", f"Initial pull from Canvas, {today}")


def _matches(status: dict, requests: list[CourseSpec]) -> bool:
    return {(str(c["id"]), c["role"]) for c in status["courses"]} == {(c.id, c.role) for c in requests}


def _check_existing_course(folder: Path, identifier: str) -> None:
    if (folder.is_symlink() or not (folder / ".git").exists()
            or not (folder / ".canvas-toolbox/.git").exists() or course_id(folder) != identifier):
        raise ValueError(f"Check the existing local folder for Canvas course {identifier} before reusing it.")
    mirror = folder / ".canvas/index.json"
    if mirror.parent.is_symlink() or mirror.is_symlink() or not mirror.is_file():
        raise ValueError(f"The existing folder for Canvas course {identifier} has no verified course mirror.")
    if (str(json.loads(mirror.read_text(encoding="utf-8")).get("course_id")) != identifier
            or _git(folder, "remote").stdout.strip()):
        raise ValueError(f"The existing folder's Canvas course ID or Git settings need review ({identifier}).")
    _git(folder, "rev-parse", "--verify", "HEAD")


def _existing(root: Path, title: str, requests: list[CourseSpec], quick: bool) -> Path | None:
    lane = root / (QUICK_CHANGES if quick else PROJECTS)
    if quick:
        identifier = requests[0].id
        matches = [p for p in lane.iterdir() if p.name.endswith(f" ({identifier})")]
        if not matches:
            return None
        if len(matches) != 1 or matches[0].is_symlink():
            raise ValueError(f"Several or linked Quick Changes paths match Canvas course {identifier}.")
        candidate = matches[0]
        record = read_status(candidate)
        if not record or not _matches(record[0], requests):
            raise ValueError(f"The existing Quick Changes folder for course {identifier} needs review before reuse.")
        _check_existing_course(candidate, identifier)
        return candidate
    matches = [folder for folder, status, body in status_entries(root) if folder.parent == lane
               and body.lstrip().splitlines()[:1] == [f"# {title}"] and _matches(status, requests)]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Several existing projects match this request.")
    for request in requests:
        candidates = [p for p in matches[0].iterdir() if p.name.endswith(f" ({request.id})")]
        if len(candidates) != 1:
            raise ValueError(f"The existing project needs one verified folder for Canvas course {request.id}.")
        _check_existing_course(candidates[0], request.id)
    return matches[0]


def setup(root: Path, source: Path, requests: list[CourseSpec], *, title: str = "",
          brief: str = "", quick: bool = False) -> tuple[Path, bool]:
    root = workspace_path(root)
    if not requests or len({r.id for r in requests}) != len(requests) or (quick and len(requests) != 1):
        raise ValueError("Choose distinct Canvas courses, with exactly one course for Quick Changes.")
    title = _part(title) if not quick else ""
    root.mkdir(parents=True, exist_ok=True)
    with workspace_lock(root):
        for lane in (PROJECTS, QUICK_CHANGES, ARCHIVE):
            (root / lane).mkdir(exist_ok=True)
        status_entries(root)  # catch unreadable workspace status before fetching courses
        if existing := _existing(root, title, requests, quick):
            refresh_overview(root)
            return existing, False

        revision = _git(source, "rev-parse", "--verify", "refs/heads/main").stdout.strip()
        today = date.today().isoformat()
        with TemporaryDirectory(prefix=".project-setup-", dir=root) as scratch:
            staging = Path(scratch)
            project = staging / "project"
            project.mkdir()
            records = []
            for request in requests:
                print(f"Preparing local course {request.id} ({request.role}).", flush=True)
                folder = project / request.id
                metadata, label = _setup_course(folder, source, revision, request)
                records.append((folder, metadata, label))
            anchor = min(records, key=lambda row: ROLES.index(row[1]["role"]))
            version = tomllib.loads((anchor[0] / ".canvas-toolbox/pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
            label = anchor[2]
            if quick:
                folder, metadata, _ = anchor
                destination = root / QUICK_CHANGES / _folder_name(label, f"({metadata['id']})")
                write_status(folder, title=metadata["name"], courses=[metadata], version=version,
                             updated=today, quick=True)
                _first_commit(folder, today, quick=True)
                project = folder
            else:
                name = _folder_name(title) if title.casefold().startswith(_part(label).casefold() + " ") else _folder_name(label, title)
                destination = root / PROJECTS / name
                for folder, metadata, _ in records:
                    role = ROLE_LABELS[metadata["role"]]
                    term = f" {metadata['term']}" if metadata["role"] == "blueprint" and metadata["term"] else ""
                    target = project / _folder_name(label, f"{role}{term} ({metadata['id']})")
                    folder.rename(target)
                    _first_commit(target, today, quick=False)
                write_status(project, title=title, courses=[m for _, m, _ in records], version=version,
                             updated=today, quick=False, brief=brief)
            if any(p.name.casefold() == destination.name.casefold() for p in destination.parent.iterdir()):
                raise ValueError(f"A folder named {destination.name} already exists. Its contents were preserved.")
            project.rename(destination)
        try:
            refresh_overview(root)
        except (OSError, ValueError) as exc:
            raise ValueError(f"The course setup is at {destination}. The overview could not be refreshed. {exc}") from exc
        return destination, True


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) == 2 and arguments[0] == "_initial-pull":
        return _initial_pull(arguments[1])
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
    args = parser.parse_args(arguments)
    try:
        source = _source()
        root = args.workspace or workspace_from(Path.cwd()) or source.parent / WORKSPACE_NAME
        folder, created = setup(root, source, args.course, title=getattr(args, "name", ""),
                                brief=getattr(args, "brief", ""), quick=args.action == "quick")
        print(f"{'Created' if created else 'Using existing'} {folder}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Could not set up the course folder. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

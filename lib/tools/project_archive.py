#!/usr/bin/env python3
"""Prepare verified project backups and archive a completed Canvas project."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory

from _archive_artifacts import export_receipt, fingerprint, verify_cartridge
from _archive_cleanup import check_history, cleanup_paths
from _canvas_reconcile import _atomic_write
from _course_change_log import instant
from _project_layout import (
    ARCHIVE, course_id, project_status, read_status, refresh_overview, replace_status, workspace_lock, workspace_path,
)
from cb_flatten import DistributionError
from project_setup import _git
from project_stage import _course_folder, _head, _mirror, _require_match


PLAN = "archive-plan.json"
SUMMARY = "PROJECT_SUMMARY.md"
BEGIN = "<!-- BEGIN ARCHIVE RECORD -->"
END = "<!-- END ARCHIVE RECORD -->"
HEADINGS = ("What was built", "Key decisions", "Pilot changes")


def _code(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _read_json(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"The archive needs an original {path.name}.")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"The archive could not verify {path.name}.")
    return value


def _master(status: dict, requested: str) -> str:
    roles = {str(course["id"]): course["role"] for course in status["courses"]}
    expected = {identifier for identifier, role in roles.items() if role == "master"}
    if not expected:
        expected = {identifier for identifier, role in roles.items() if role == "dev"}
    if expected != {requested}:
        raise ValueError("Select the project's one recorded Master, or its former Dev course if it is now the Master.")
    return requested


def _courses(project: Path, status: dict) -> dict[str, Path]:
    candidates = {path for path in project.iterdir()
                  if path.is_dir() and ((path / ".git").exists() or (path / ".env").exists())}
    courses = {}
    for entry in status["courses"]:
        identifier = str(entry["id"])
        if entry["role"] in {"section", "blueprint"} and not any(path.name.endswith(f" ({identifier})")
                                                 for path in project.iterdir()):
            continue
        folder = _course_folder(project, identifier)
        if not (folder / ".git").is_dir() or (folder / ".git").is_symlink():
            raise ValueError(f"Course {identifier} needs its own local history inside the project.")
        courses[identifier] = folder
    if set(courses.values()) != candidates:
        raise ValueError("The project contains a course folder that its README does not record.")
    return courses


def _history(folder: Path) -> tuple[str, str]:
    head = _head(folder)
    if _git(folder, "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal").stdout:
        raise ValueError(f"Commit the reviewed final changes in {folder.name} before archiving.")
    refs = _git(folder, "for-each-ref", "--format=%(objectname) %(refname)").stdout
    return head, _code(refs)


def _tag_revision(folder: Path, tag: str) -> str | None:
    result = _git(folder, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}", required=False)
    return result.stdout.strip() if result.returncode == 0 else None


def _verify_bundle(path: Path, folder: Path, tag: str, head: str) -> dict:
    result = fingerprint(path)
    _git(folder, "bundle", "verify", str(path))
    heads = _git(folder, "bundle", "list-heads", str(path)).stdout.splitlines()
    if f"{head} HEAD" not in heads or _tag_revision(folder, tag) != head or not any(
            line.endswith(f" refs/tags/{tag}") for line in heads):
        raise ValueError(f"The Git bundle for {folder.name} does not include the final milestone.")
    return result


def _summary(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Write the project's reviewed notes in {SUMMARY} before proceeding.")
    full = path.read_text(encoding="utf-8")
    if BEGIN in full or END in full:
        if full.count(BEGIN) != 1 or full.count(END) != 1:
            raise ValueError(f"Review the archive record markers in {SUMMARY}.")
        authored, record = full.split(BEGIN, 1)
        if END not in record or record.split(END, 1)[1].strip():
            raise ValueError(f"Place the archive record at the end of {SUMMARY}.")
    else:
        authored = full
    for heading in HEADINGS:
        match = re.search(rf"^## {heading}\s*\n([\s\S]*?)(?=^## |\Z)", authored, re.MULTILINE)
        if not match or not match[1].strip():
            raise ValueError(f"Record {heading.lower()} in {SUMMARY}.")
    return authored


def _backup_name(master: str) -> str:
    return f"master-{master}.imscc"


def _stage_path(value: Path, root: Path) -> Path:
    absolute = value.expanduser().resolve()
    if absolute.is_relative_to(root) or root.is_relative_to(absolute):
        raise ValueError("Use a private local staging directory outside the course workspace.")
    return absolute


def _prepare(project: Path, status: dict, staging: Path, master: str, folders: dict[str, Path]) -> None:
    if staging.exists() or not staging.parent.is_dir():
        raise ValueError("Choose a new backup staging directory under an existing local directory.")
    _summary(project / SUMMARY)
    snapshot, indexes = {}, {}
    for identifier, folder in folders.items():
        snapshot[identifier] = _history(folder)
        check_history(folder)
        indexes[identifier] = _mirror(folder, identifier)
    tag = f"final-{date.today().isoformat()}"
    for identifier, folder in folders.items():
        previous = _tag_revision(folder, tag)
        if previous and previous != snapshot[identifier][0]:
            raise ValueError(f"The milestone {tag} already identifies another revision in {folder.name}.")
        _require_match(folder)
    record = {"schema": 1, "project": str(project), "courses": status["courses"], "master": master,
              "base_url": indexes[master]["base_url"], "prepared_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
              "tag": tag, "bundles": {}}
    created = []
    try:
        with TemporaryDirectory(dir=staging.parent, prefix=".project-backup-") as temporary:
            area = Path(temporary) / "backups"
            area.mkdir(mode=0o700)
            for identifier, folder in folders.items():
                head, refs = snapshot[identifier]
                if _history(folder) != (head, refs):
                    raise ValueError(f"The course history changed during reconciliation for {folder.name}.")
                if not _tag_revision(folder, tag):
                    _git(folder, "tag", tag, head)
                    created.append(folder)
                final_head, final_refs = _history(folder)
                name = f"course-{identifier}.bundle"
                path = area / name
                _git(folder, "bundle", "create", str(path), "--all", "HEAD")
                path.chmod(0o600)
                backup = _verify_bundle(path, folder, tag, head)
                if final_head != head or _history(folder) != (head, final_refs):
                    raise ValueError(f"The course history changed while bundling {folder.name}.")
                record["bundles"][identifier] = {"name": name, "head": head, "refs": final_refs, **backup}
            (area / PLAN).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            area.rename(staging)
    except (OSError, ValueError):
        for folder in reversed(created):
            _git(folder, "tag", "-d", tag)
        raise
    print(f"Verified {len(folders)} local Git bundles and recorded {tag}.")
    print(f"After Canvas approval, save the Master export at {staging / _backup_name(master)}.")


def _backups(project: Path, status: dict, staging: Path, folders: dict[str, Path]) -> dict:
    plan = _read_json(staging / PLAN)
    tag = plan.get("tag", "")
    if (plan.get("schema") != 1 or plan.get("project") != str(project) or plan.get("courses") != status["courses"]
            or not re.fullmatch(r"final-\d{4}-\d{2}-\d{2}", tag) or set(plan.get("bundles", {})) != folders.keys()):
        raise ValueError("The backups were prepared for a different project or course list.")
    master = _master(status, plan["master"])
    export = staging / _backup_name(master)
    receipt = _read_json(export_receipt(export))
    files = {_backup_name(master): fingerprint(export)}
    if (receipt.get("course_id") != master or receipt.get("base_url") != plan["base_url"]
            or not str(receipt.get("export_id", "")).isdigit()
            or instant(receipt["created_at"]) < instant(plan["prepared_at"])
            or any(receipt.get(key) != value for key, value in files[export.name].items())):
        raise ValueError("The export is stale or does not match the project's confirmed Master.")
    verify_cartridge(export)
    for identifier, folder in folders.items():
        item = plan["bundles"][identifier]
        name = f"course-{identifier}.bundle"
        if item.get("name") != name or _history(folder) != (item.get("head"), item.get("refs")):
            raise ValueError(f"Prepare current backups for {folder.name} before continuing.")
        files[name] = _verify_bundle(staging / name, folder, tag, item["head"])
        if any(item.get(key) != value for key, value in files[name].items()):
            raise ValueError(f"The Git bundle for {folder.name} changed after preparation.")
    return {"tag": tag, "master": master, "export_id": receipt["export_id"], "files": files,
            "histories": {identifier: (item["head"], item["refs"]) for identifier, item in plan["bundles"].items()}}


def _storage(args, files: dict, project: Path) -> dict:
    if args.saved_at:
        saved = args.saved_at.expanduser().resolve()
        if saved.is_relative_to(project) or not saved.is_dir():
            raise ValueError("Select the university-approved backup directory outside the project.")
        for name, expected in files.items():
            if Path(name).name != name or fingerprint(saved / name) != expected:
                raise ValueError(f"The saved copy of {name} does not match the verified backup.")
        return {"location": str(saved), "method": "verified copies"}
    location = " ".join((args.confirmed_storage or "").split())
    if not location:
        raise ValueError("Record where the user confirmed saving the verified backups.")
    return {"location": location, "method": "user confirmed"}


def _render_summary(authored: str, status: dict, backup: dict) -> bytes:
    lines = [authored.rstrip(), "", BEGIN, "", "## Archive record", "",
             f"- Final milestone {backup['tag']}.",
             f"- Canvas Master {backup['master']}, export {backup['export_id']}.",
             f"- Backup location ({backup['storage']['method']}) — {backup['storage']['location']}", "",
             "### Courses", ""]
    for entry in status["courses"]:
        identifier = str(entry["id"])
        term = f" · {entry['term']}" if entry["term"] else ""
        copy = "local history backed up" if identifier in backup["histories"] else "recorded for reference"
        lines.append(f"- {entry['name']} ({identifier}) · {entry['role']}{term} · {copy}")
    lines.extend(("", "### Backup files", ""))
    lines.extend(f"- `{name}` · {data['bytes']} bytes · SHA-256 `{data['sha256']}`"
                 for name, data in backup["files"].items())
    if backup["toolbox"]:
        lines.extend(("", "### Reinstallable toolbox copies", ""))
        lines.extend(f"- Course {identifier} · revision `{install['revision']}` · {install['source']}"
                     for identifier, install in backup["toolbox"].items())
    lines.extend(("", END, ""))
    return "\n".join(lines).encode()


def _move(project: Path, destination: Path, root: Path, status: dict, summary: bytes, paths: list[Path]) -> None:
    original_readme, original_summary = ((project / name).read_bytes() for name in ("README.md", SUMMARY))
    destination.parent.mkdir(exist_ok=True)
    if any(path.name.casefold() == destination.name.casefold() for path in destination.parent.iterdir()):
        raise ValueError("The archive already contains a project with this name.")
    with TemporaryDirectory(dir=root, prefix=".archive-cleanup-") as temporary:
        moved = []
        try:
            for number, source in enumerate(paths):
                holding = Path(temporary) / str(number)
                source.rename(holding)
                moved.append((source, holding))
            _atomic_write(project / SUMMARY, summary)
            replace_status(project, status)
            project.rename(destination)
        except (OSError, ValueError):
            for source, holding in reversed(moved):
                holding.rename(source)
            _atomic_write(project / SUMMARY, original_summary)
            _atomic_write(project / "README.md", original_readme)
            raise


def _finish(project: Path, root: Path, status: dict, staging: Path, folders: dict[str, Path], args) -> None:
    summary = _summary(project / SUMMARY)
    backup = _backups(project, status, staging, folders)
    backup["storage"] = _storage(args, backup["files"], project)
    if args.saved_at:
        saved = Path(backup["storage"]["location"])
        if any((saved / name).samefile(staging / name) for name in backup["files"]):
            raise ValueError("Save a separate copy of each backup in the confirmed university storage first.")
    destination = root / ARCHIVE / project.name
    if destination.exists() or destination.is_symlink():
        raise ValueError("The archive destination is already in use.")
    cleanup, backup["toolbox"] = {}, {}
    for identifier, folder in folders.items():
        _mirror(folder, identifier)
        _require_match(folder)
        paths, install = cleanup_paths(folder)
        cleanup[identifier] = paths
        if install:
            backup["toolbox"][identifier] = install
    if any(_history(folder) != backup["histories"][identifier] for identifier, folder in folders.items()):
        raise ValueError("A course changed during the archive checks. Prepare fresh backups.")
    cleanup_state = {}
    for identifier, paths in cleanup.items():
        folder = folders[identifier]
        cleanup_state[identifier] = {name: _tree_stamp(folder / name) if (folder / name).is_dir()
                                     else fingerprint(folder / name) for name in paths}
    code = _code([str(project), str(destination), status, backup, cleanup_state, summary])
    if args.confirm != code:
        print(f"Project ready to move to {destination}.")
        print(f"Backup storage is recorded at {backup['storage']['location']} ({backup['storage']['method']}).")
        for identifier, paths in cleanup.items():
            top = [name for name in paths if name.startswith(".") and "/" not in name]
            copies = len(paths) - len(top)
            print(f"- Course {identifier} · {copies} unchanged toolbox files"
                  + (f" and {', '.join(top)}" if top else ""))
        print(f"Confirmation code: {code}")
        if args.confirm:
            raise ValueError("The archive plan changed. Review and confirm the new preview.")
        return
    paths = [folders[identifier] / name for identifier, names in cleanup.items() for name in names]
    archived = {**status, "stage": "archived", "last_updated": date.today().isoformat(), "archive": backup}
    _move(project, destination, root, archived, _render_summary(summary, status, backup), paths)
    print(f"Archived the project at {destination}.")
    _overview(root)


def _overview(root: Path) -> None:
    try:
        refresh_overview(root)
    except (OSError, ValueError) as exc:
        raise ValueError("The archive operation finished. Regenerate the project overview to finish.") from exc


def _compress(project: Path) -> None:
    output = project.with_name(f"{project.name}.tar.gz")
    if output.exists() or output.is_symlink():
        raise ValueError("A local compressed copy already exists.")
    with TemporaryDirectory(dir=project.parent, prefix=".compressed-") as directory:
        temp = Path(directory) / output.name
        with tarfile.open(temp, "w:gz") as archive:
            archive.add(project, arcname=project.name, recursive=True)
        temp.chmod(0o600)
        temp.rename(output)
    print(f"Saved the compressed local archive at {output}.")


def _tree_stamp(project: Path) -> str:
    """Bind deletion approval to the complete local tree without reading its files."""
    def unreadable(_error):
        raise ValueError("An archive directory could not be verified.")

    entries = []
    for directory, dirs, files in os.walk(project, followlinks=False, onerror=unreadable):
        for name in sorted(dirs + files):
            path = Path(directory) / name
            try:
                stat = path.lstat()
            except OSError:
                raise ValueError("A local file changed while verifying the archive; preview again.") from None
            entries.append((path.relative_to(project).as_posix(), stat.st_size, stat.st_mtime_ns, stat.st_mode))
    return _code(sorted(entries))


def _archived(args) -> None:
    supplied = args.project.expanduser()
    project = supplied.resolve()
    if project.parent.name != ARCHIVE or supplied.is_symlink() or not project.is_dir():
        raise ValueError("Select an existing project directory inside the workspace archive.")
    root = workspace_path(project.parent.parent)
    with workspace_lock(root):
        record = read_status(project)
        if not record or record[0]["stage"] != "archived" or "archive" not in record[0]:
            raise ValueError("Finish the project's archive checklist first.")
        status, _ = record
        if args.action == "compress":
            _compress(project)
            return
        stored = status["archive"]
        storage = _storage(args, stored["files"], project)
        if storage != stored["storage"]:
            raise ValueError("Confirm the same backup location and verification method recorded during archiving.")
        folders = _courses(project, status)
        if {identifier: list(_history(folder)) for identifier, folder in folders.items()} != stored["histories"]:
            raise ValueError("The archive has course history newer than the confirmed backups.")
        code = _code([str(project), stored, _tree_stamp(project)])
        if args.confirm != code:
            print(f"Delete the entire local project folder {project} only after explicit approval.")
            print("The Git bundles cover course history. The folder can also contain local-only files.")
            print(f"Confirmation code: {code}")
            if args.confirm:
                raise ValueError("The deletion preview changed. Review it and ask for approval again.")
            return
        shutil.rmtree(project)
        print(f"Deleted the approved local archive at {project}.")
        _overview(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    prepare = actions.add_parser("prepare", help="reconcile courses, record final tags, and make local Git bundles")
    prepare.add_argument("--master", required=True, metavar="COURSE_ID")
    finish = actions.add_parser("finish", help="verify saved backups, preview cleanup, and move the project")
    compress = actions.add_parser("compress", help="make a compressed local copy of an archived project")
    delete = actions.add_parser("delete", help="preview and separately confirm deletion of an archived project")
    for action in (prepare, finish):
        action.add_argument("--staging", type=Path, required=True)
    for action in (compress, delete):
        action.add_argument("--project", type=Path, required=True)
    for action in (finish, delete):
        storage = action.add_mutually_exclusive_group(required=True)
        storage.add_argument("--saved-at", type=Path, help="user-confirmed backup directory to verify")
        storage.add_argument("--confirmed-storage", metavar="LOCATION", help="location the user verified themselves")
        action.add_argument("--confirm", metavar="CODE", help="apply the reviewed preview after explicit approval")
    args = parser.parse_args(argv)
    try:
        if args.action in {"compress", "delete"}:
            _archived(args)
        else:
            folder = Path.cwd()
            located = project_status(folder)
            if not located:
                raise ValueError("Open the Master course folder for a completed project.")
            project, _ = located
            root = workspace_path(project.parent.parent)
            staging = _stage_path(args.staging, root)
            with workspace_lock(root):
                _, status = project_status(folder)
                if status["stage"] != "complete":
                    raise ValueError("Complete the project stage checklist before archiving.")
                requested = args.master if args.action == "prepare" else _read_json(staging / PLAN)["master"]
                master = _master(status, requested)
                if course_id(folder) != master:
                    raise ValueError("Open the confirmed Master course folder before archiving.")
                folders = _courses(project, status)
                if args.action == "prepare":
                    _prepare(project, status, staging, master, folders)
                else:
                    _finish(project, root, status, staging, folders, args)
    except (OSError, ValueError, KeyError, TypeError, DistributionError, tarfile.TarError) as exc:
        print(f"Could not complete the archive step. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

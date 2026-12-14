#!/usr/bin/env python3
"""Check project exit criteria, record local milestones, and advance a project."""
from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

from _course_change_log import read_log
from _project_layout import (
    blueprint_source, course_id, pilot_blueprint, project_status, refresh_overview, replace_status,
    workspace_lock, workspace_path,
)
from project_setup import _CanvasRead, _environment, _git


NEXT = dict(zip(
    ("planning", "development", "pilot-prep", "pilot", "post-pilot"),
    ("development", "pilot-prep", "pilot", "post-pilot", "complete"),
))
CARD = re.compile(r"^\s*-\s+\*\*\[(C-[0-9]+)\].*")


def _course_folder(project: Path, identifier: str) -> Path:
    matches = [folder for folder in project.iterdir() if folder.name.endswith(f" ({identifier})")]
    if len(matches) != 1 or matches[0].is_symlink() or course_id(matches[0]) != identifier:
        raise ValueError(f"Open or set up the project's own course folder for course {identifier}.")
    return matches[0]


def _mirror(folder: Path, identifier: str) -> dict:
    path = folder / ".canvas/index.json"
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Set up the local mirror of Canvas course {identifier} first.")
    index = json.loads(path.read_text(encoding="utf-8"))
    if str(index.get("course_id")) != identifier or index.get("reconciliation_needs_refresh"):
        raise ValueError(f"Refresh the mirror to match Canvas course {identifier}.")
    return index


def _head(folder: Path) -> str:
    if (Path(_git(folder, "rev-parse", "--show-toplevel").stdout.strip()).resolve() != folder
            or _git(folder, "remote").stdout.strip()):
        raise ValueError("A milestone requires the course folder's own local Git history.")
    return _git(folder, "rev-parse", "--verify", "HEAD").stdout.strip()


def _require_match(folder: Path) -> None:
    command = [sys.executable, str(folder / "lib/tools/canvas_sync.py"), "--reconcile", "--require-match"]
    result = subprocess.run(command, cwd=folder, env=_environment())
    if result.returncode:
        raise ValueError(f"The read-only reconciliation must show {folder.name} matches Canvas.")


def _cards(folder: Path) -> list[tuple[str, str, str]]:
    cards, column = [], ""
    for line in read_log(folder / "IMPROVEMENTS.md").splitlines():
        if line.startswith("## "):
            column = "done" if re.match(r"^## (?:✅\s+)?Done(?:\s|$)", line) else ""
        if card := CARD.match(line):
            cards.append((card[1], column, line))
    return cards


def _audit(folder: Path, identifier: str, cards: list, reviewed: bool) -> None:
    path = folder / ".canvas/audit" / f"{identifier}.json"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink() or not path.is_file():
        raise ValueError("Run the course audit and review its findings before finishing development.")
    audit = json.loads(path.read_text(encoding="utf-8"))
    if (audit.get("schema_version") != 1 or str(audit.get("course_id")) != identifier
            or audit.get("verdict") not in {"HEALTHY", "REVIEW", "NEEDS_ATTENTION"} or not audit.get("run_at")):
        raise ValueError("The Dev course audit is incomplete or belongs to another course.")
    relevant = [(card, column, line) for card, column, line in cards if "src: audit " in line]
    if not reviewed or ((audit["verdict"] != "HEALTHY" or audit.get("top_fixes")) and not relevant):
        raise ValueError("Confirm the audit findings were reviewed and recorded on the improvement board.")
    open_cards = [card for card, column, line in relevant if column != "done" and "deferred: post-pilot" not in line]
    if open_cards:
        raise ValueError(f"Resolve or explicitly defer these audit cards to post-pilot: {', '.join(open_cards)}.")


def _install_pin(folder: Path) -> tuple[str, str]:
    clone = folder / ".canvas-toolbox"
    if clone.is_symlink() or not (clone / ".git").is_dir():
        raise ValueError(f"{folder.name} needs its own flat toolbox install.")
    revision = _git(clone, "rev-parse", "--verify", "HEAD").stdout.strip()
    for script in ("cb_flatten.py", "canvas_course_guard.py"):
        source = clone / "lib/tools" / script
        installed = folder / "lib/tools" / script
        if (not source.is_file() or not installed.is_file() or source.read_bytes() != installed.read_bytes()
                or not (clone / "lib/tools/project_stage.py").is_file()):
            raise ValueError(f"Bring {folder.name} up to the pilot-capable toolbox before freezing it.")
    version = tomllib.loads(_git(clone, "show", f"{revision}:pyproject.toml").stdout)["project"]["version"]
    if _git(clone, "status", "--porcelain").stdout:
        raise ValueError(f"The installed toolbox in {folder.name} has local changes.")
    return version, revision


def _prepare(project: Path, status: dict, args, folder: Path) -> tuple[dict, str, str | None]:
    target = args.to
    current = status["stage"]
    if NEXT.get(current) != target:
        raise ValueError(f"The current project stage is {current}. Its next step is {NEXT.get(current, 'handled separately')}.")
    dev_id = course_id(folder)
    if not any(str(course["id"]) == dev_id and course["role"] in {"dev", "master"} for course in status["courses"]):
        raise ValueError("Advance the project from its Dev or Master course folder.")
    if current in {"pilot", "post-pilot"} and str(blueprint_source(
            status, pilot_blueprint(status, status.get("pilot_term")))["id"]) != dev_id:
        raise ValueError("Advance the project from the Master for its pilot semester.")
    _mirror(folder, dev_id)
    head = _head(folder)
    updated = {**status, "stage": target, "last_updated": date.today().isoformat()}
    milestone = None
    if target in {"pilot-prep", "post-pilot", "complete"}:
        cards = _cards(folder)
    if target == "pilot-prep":
        _audit(folder, dev_id, cards, args.audit_reviewed)
        design_command = [sys.executable, str(Path(__file__).with_name("course_design_check.py")),
                          "--course", str(folder)]
        design = subprocess.run(design_command, cwd=folder, env=_environment(),
                                text=True, capture_output=True)
        print(design.stdout, end="")
        if design.returncode and not args.design_reviewed:
            raise ValueError("Review the design report, resolve BLOCK findings or record deliberate deferrals, then confirm with --design-reviewed.")
        milestone = f"pilot-prep-{updated['last_updated']}"
    if target in {"pilot-prep", "complete"}:
        if target == "complete":
            if not args.master_ready:
                raise ValueError("Confirm the Master is ready for future semesters.")
            pending = [card for card, column, _ in cards if column != "done"]
            if pending:
                raise ValueError(f"Finish these improvement cards before completing the project: {', '.join(pending)}.")
            milestone = f"final-{updated['last_updated']}"
        if _git(folder, "status", "--porcelain").stdout:
            raise ValueError("Commit the reviewed Dev course changes before recording the milestone.")
        existing = _git(folder, "rev-parse", "--verify", f"refs/tags/{milestone}^{{commit}}", required=False)
        if not existing.returncode and existing.stdout.strip() != head:
            raise ValueError(f"The milestone {milestone} already identifies a different revision.")
        _require_match(folder)
        if _head(folder) != head or _git(folder, "status", "--porcelain").stdout:
            raise ValueError("The Dev course changed during reconciliation. Check the milestone again.")
    if target == "pilot":
        instructor = (args.pilot_instructor or status.get("pilot_instructor") or "").strip()
        term = (args.pilot_term or status.get("pilot_term") or "").strip()
        if not instructor or not term:
            raise ValueError("Record the pilot instructor and term before starting the pilot.")
        entry = pilot_blueprint(status, term)
        if str(blueprint_source(status, entry)["id"]) != dev_id:
            raise ValueError("Choose the course recorded as the source of the pilot semester Blueprint.")
        blueprint_id = str(entry["id"])
        blueprint = _course_folder(project, blueprint_id)
        _mirror(blueprint, blueprint_id)
        bp = _CanvasRead().get(f"/courses/{blueprint_id}", f"Blueprint {blueprint_id}")
        if not isinstance(bp, dict) or str(bp.get("id")) != blueprint_id or bp.get("blueprint") is not True:
            raise ValueError(f"Canvas did not confirm course {blueprint_id} is a Blueprint.")
        dev_version, dev_revision = _install_pin(folder)
        bp_version, bp_revision = _install_pin(blueprint)
        if (dev_version, dev_revision) != (bp_version, bp_revision):
            raise ValueError("Use the same toolbox revision in Dev and Blueprint before starting the pilot.")
        revisions = {dev_id: dev_revision, blueprint_id: bp_revision}
        for course in status["courses"]:
            identifier = str(course["id"])
            if identifier not in revisions and any(path.name.endswith(f" ({identifier})") for path in project.iterdir()):
                _, revisions[identifier] = _install_pin(_course_folder(project, identifier))
        updated.update(pilot_instructor=instructor, pilot_term=term, pilot_blueprint_id=blueprint_id, toolbox_version=dev_version,
                       toolbox_revisions=revisions)
    if target == "post-pilot":
        if not args.pilot_ended:
            raise ValueError("Confirm the pilot ended and its feedback has been recorded.")
        unclassified = [card for card, _, line in cards if "src: pilot " in line
                        and not re.search(r"· timing: (?:now|post-pilot)(?:\s*·|\s*$)", line)]
        if unclassified:
            raise ValueError(f"Classify these pilot cards as now or post-pilot: {', '.join(unclassified)}.")
    return updated, head, milestone


def _advance(folder: Path, args) -> None:
    located = project_status(folder)
    if located is None:
        raise ValueError("Open the Dev course folder in an active project.")
    project, _ = located
    root = workspace_path(project.parent.parent)
    with workspace_lock(root):
        _, status = project_status(folder)
        proposed, head, milestone = _prepare(project, status, args, folder)
        payload = [str(project), status, proposed, head, milestone]
        code = sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        if args.confirm != code:
            print(f"Project checklist passed for {status['stage']} → {proposed['stage']}.")
            if milestone:
                print(f"The current Dev revision will be recorded as {milestone}.")
            if args.to == "pilot":
                print(f"Pilot {proposed['pilot_term']} with {proposed['pilot_instructor']}. "
                      f"Toolbox version {proposed['toolbox_version']} will be frozen.")
            print(f"Confirmation code: {code}")
            if args.confirm:
                raise ValueError("The project checklist or revision changed. Confirm the new preview.")
            return
        created = False
        if milestone and _git(folder, "show-ref", "--verify", f"refs/tags/{milestone}", required=False).returncode:
            _git(folder, "tag", milestone, head)
            created = True
        try:
            replace_status(project, proposed)
        except (OSError, ValueError):
            if created:
                _git(folder, "tag", "-d", milestone)
            raise
        print(f"Project advanced to {proposed['stage']}.")
        try:
            refresh_overview(root)
        except (OSError, ValueError) as exc:
            raise ValueError("The stage was recorded. Regenerate the project overview to finish.") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to", choices=NEXT.values(), required=True)
    parser.add_argument("--audit-reviewed", action="store_true")
    parser.add_argument("--design-reviewed", action="store_true",
                        help="confirm design report BLOCK findings were resolved or deliberately deferred")
    parser.add_argument("--pilot-instructor")
    parser.add_argument("--pilot-term")
    parser.add_argument("--pilot-ended", action="store_true")
    parser.add_argument("--master-ready", action="store_true")
    parser.add_argument("--confirm", metavar="CODE")
    args = parser.parse_args(argv)
    try:
        _advance(Path.cwd(), args)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Could not advance the project. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

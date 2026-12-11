"""Project milestones, installer freeze, and the approved pilot handoff."""
from datetime import date
import json
import subprocess

import pytest

import canvas_course_guard
import cb_flatten
import pilot_change
import project_stage
from _canvas_reconcile import _hash
from _project_layout import read_status, replace_status, write_status


DEV_PATH = "course/week-1/practice.json"
BP_PATH = "course/fall/practice.json"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, text=True,
                          capture_output=True).stdout.strip()


def commit(folder):
    git(folder, "add", "--all")
    git(folder, "commit", "-qm", "Record reviewed course content")
    return git(folder, "rev-parse", "HEAD")


def mirror(folder, identifier, path, item_id):
    file = folder / path
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({"canvas_id": item_id, "name": "Practice", "description": "Practice the example.",
                                "due_at": None, "points_possible": 10}), encoding="utf-8")
    index = folder / ".canvas/index.json"
    index.parent.mkdir()
    index.write_text(json.dumps({"course_id": str(identifier), "base_url": "https://example.invalid",
                                 "files": {path: {"type": "Assignment", "canvas_id": item_id, "title": "Practice",
                                                  "hash": _hash(file.read_bytes())}}}), encoding="utf-8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    project = tmp_path / "Projects" / "Math redesign"
    dev, blueprint = project / "Math Dev (11)", project / "Math Blueprint (20)"
    for folder, identifier, path in ((dev, 11, DEV_PATH), (blueprint, 20, BP_PATH)):
        folder.mkdir(parents=True)
        git(folder, "init", "-q", "-b", "main")
        git(folder, "config", "user.name", "Test designer")
        git(folder, "config", "user.email", "designer@example.invalid")
        (folder / ".gitignore").write_text(".canvas/\n.env\n.canvas-toolbox/\n", encoding="utf-8")
        (folder / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
        mirror(folder, identifier, path, identifier * 10)
        commit(folder)
    courses = [
        {"id": 11, "role": "dev", "name": "Math Dev", "term": None},
        {"id": 20, "role": "blueprint", "name": "Math Blueprint", "term": "Fall"},
    ]
    write_status(project, title="Math redesign", courses=courses, version="2.29.0",
                 updated="2026-08-01", quick=False, brief="Keep this brief.")
    monkeypatch.chdir(dev)
    return project, dev, blueprint


def preview(tool, command, capsys):
    assert tool.main(command) == 0
    output = capsys.readouterr().out
    code, = [line.removeprefix("Confirmation code: ") for line in output.splitlines()
             if line.startswith("Confirmation code: ")]
    return output, code


def advance(command, project, capsys):
    before = (project / "README.md").read_bytes()
    _, code = preview(project_stage, command, capsys)
    assert (project / "README.md").read_bytes() == before
    assert project_stage.main([*command, "--confirm", code]) == 0


def test_stage_progression_checks_criteria_and_records_exact_milestones(project, monkeypatch, capsys):
    holder, dev, _ = project
    compared = []
    monkeypatch.setattr(project_stage, "_require_match", compared.append)
    monkeypatch.setattr(project_stage, "_install_pin", lambda _: ("2.30.0", "a" * 40))
    monkeypatch.setattr(project_stage, "_CanvasRead", lambda: type("API", (), {
        "get": lambda self, *args: {"id": 20, "blueprint": True},
    })())
    assert project_stage.main(["--to", "pilot"]) == 2
    assert "next step is development" in capsys.readouterr().err
    advance(["--to", "development"], holder, capsys)
    assert project_stage.main(["--to", "pilot-prep", "--audit-reviewed"]) == 2
    audit = dev / ".canvas/audit/11.json"
    audit.parent.mkdir()
    audit.write_text(json.dumps({"schema_version": 1, "course_id": "11", "verdict": "REVIEW",
                                 "run_at": "2026-08-14", "top_fixes": ["Practice"]}), encoding="utf-8")
    board = dev / "IMPROVEMENTS.md"
    board.write_text("## 🗄 Backlog\n- **[C-001] Practice** — src: audit 2026-08-14\n", encoding="utf-8")
    assert project_stage.main(["--to", "pilot-prep", "--audit-reviewed"]) == 2
    assert "C-001" in capsys.readouterr().err
    board.write_text(board.read_text(encoding="utf-8").rstrip() + " · deferred: post-pilot\n", encoding="utf-8")
    prep_head = commit(dev)
    advance(["--to", "pilot-prep", "--audit-reviewed"], holder, capsys)
    assert git(dev, "rev-parse", f"pilot-prep-{date.today()}") == prep_head
    assert project_stage.main(["--to", "pilot"]) == 2
    advance(["--to", "pilot", "--pilot-instructor", "Instructor", "--pilot-term", "Fall"], holder, capsys)
    status, _ = read_status(holder)
    assert status["toolbox_version"] == "2.30.0"
    assert status["toolbox_revisions"] == {"11": "a" * 40, "20": "a" * 40}
    assert project_stage.main(["--to", "post-pilot"]) == 2
    advance(["--to", "post-pilot", "--pilot-ended"], holder, capsys)
    assert project_stage.main(["--to", "complete", "--master-ready"]) == 2
    board.write_text("## ✅ Done\n- **[C-001] Practice** — src: audit 2026-08-14\n", encoding="utf-8")
    final_head = commit(dev)
    advance(["--to", "complete", "--master-ready"], holder, capsys)
    assert git(dev, "rev-parse", f"final-{date.today()}") == final_head
    assert compared == [dev, dev, dev, dev]
    assert read_status(holder)[0]["stage"] == "complete"
    assert "Keep this brief." in (holder / "README.md").read_text(encoding="utf-8")
    assert "| complete |" in (holder.parent.parent / "PROJECTS.md").read_text(encoding="utf-8")


def mark_pilot(holder):
    status, _ = read_status(holder)
    replace_status(holder, {**status, "stage": "pilot"})


def test_pilot_installer_requires_a_named_exact_fix_and_course_guard_keeps_native_scope(project, monkeypatch, capsys):
    holder, dev, _ = project
    mark_pilot(holder)
    (dev / ".canvas-toolbox/.git").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(cb_flatten, "_install", lambda args, root: calls.append((args.pilot_revision, root)) or 0)
    flags = ["--course-root", str(dev), "--apply", "--pull"]
    assert cb_flatten.main(flags) == 2
    assert cb_flatten.main([*flags, "--pilot-fix", "Update checklist"]) == 2
    assert "pilot toolbox is frozen" in capsys.readouterr().err
    assert not calls
    revision = "b" * 40
    assert cb_flatten.main([*flags, "--pilot-fix", "Update checklist", "--pilot-revision", revision]) == 0
    assert calls == [(revision, dev)]
    monkeypatch.setenv("CANVAS_COURSE_ID", "11")
    monkeypatch.setenv("CB_COURSE_SWITCH", "20,99")
    canvas_course_guard.check_session_scope("11", "write")
    for identifier in ("20", "99"):
        with pytest.raises(SystemExit):
            canvas_course_guard.check_session_scope(identifier, "write")


class PilotCanvas:
    address = "https://example.invalid"
    dev_points = 10

    def get(self, endpoint, *_args, **_kwargs):
        if endpoint == "/courses/20":
            return {"id": 20, "blueprint": True}
        cid, item = (int(part) for part in (endpoint.split("/")[2], endpoint.rsplit("/", 1)[-1]))
        return {"id": item, "name": "Practice", "published": True, "has_submitted_submissions": cid == 25,
                "due_at": "2020-08-01T12:00:00Z" if cid == 25 else None,
                "points_possible": self.dev_points if cid == 11 else 10}

    def list(self, endpoint, *_args, **_kwargs):
        if endpoint.endswith("associated_courses"):
            return [{"id": 25, "name": "Pilot A"}, {"id": 26, "name": "Pilot B"}]
        assert endpoint in {"/courses/25/assignments", "/courses/26/assignments"}
        cid = int(endpoint.split("/")[2])
        return [self.get(f"/courses/{cid}/assignments/{cid * 10}")]


def test_pilot_requires_full_scope_and_dev_verification_before_staging_separate_blueprint_ids(project, monkeypatch, capsys):
    holder, dev, blueprint = project
    mark_pilot(holder)
    canvas = PilotCanvas()
    monkeypatch.setattr(pilot_change, "_CanvasRead", lambda: canvas)
    base = git(dev, "rev-parse", "HEAD")
    target = blueprint / BP_PATH
    prior = target.read_bytes()
    new = dev / DEV_PATH
    data = json.loads(new.read_text(encoding="utf-8"))
    data["points_possible"] = 12
    new.write_text(json.dumps(data), encoding="utf-8")
    commit(dev)
    args = ["prepare", "--item", DEV_PATH, "--base", base, "--sections", "25"]
    assert pilot_change.main(args) == 2
    assert "cannot target one section" in capsys.readouterr().err
    output, code = preview(pilot_change, [*args, "26"], capsys)
    assert "A due date has passed in Section Pilot A" in output
    assert "Canvas records existing submissions" in output and "announce the change" in output
    assert "Pilot B (26)" in output
    confirmed = [*args, "26", "--confirm", code]
    assert pilot_change.main(confirmed) == 2
    assert "Verify the Dev item was updated" in capsys.readouterr().err
    assert target.read_bytes() == prior
    path = dev / ".canvas/index.json"
    index = json.loads(path.read_text(encoding="utf-8"))
    index["files"][DEV_PATH]["hash"] = _hash(new.read_bytes())
    path.write_text(json.dumps(index), encoding="utf-8")
    assert pilot_change.main(confirmed) == 2
    assert "still differs in points_possible" in capsys.readouterr().err
    canvas.dev_points = 12
    assert pilot_change.main(confirmed) == 0
    assert json.loads(target.read_bytes()) == {**json.loads(prior), "points_possible": 12}
    assert not list(holder.glob("* Pilot A *"))
    assert json.loads((blueprint / ".canvas/index.json").read_bytes())["course_id"] == "20"


def test_pilot_preview_rejects_canvas_links_and_overlapping_blueprint_edits():
    old, new = "<p>Lesson</p>\n", '<a href="/courses/11/files/4">Read</a>\n'
    with pytest.raises(ValueError, match="Canvas course or item IDs"):
        pilot_change._carry("Page", old, new, old, "11")
    with pytest.raises(ValueError, match="same part of the item"):
        pilot_change._carry("Page", old, "<p>New lesson</p>\n", "<p>Local edit</p>\n", "11")

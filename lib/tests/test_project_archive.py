"""Archive a temporary project with real Git backups and simulated Canvas reads."""
from datetime import date, datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
from zipfile import ZipFile

import pytest

import _env_loader
import export_imscc
import project_archive
from _archive_artifacts import export_receipt, fingerprint
from _project_layout import read_status, replace_status, write_status
from cb_flatten import render_gitignore_block


def git(folder, *args):
    result = subprocess.run(["git", "-C", str(folder), *args], check=True, text=True, capture_output=True)
    return result.stdout.strip()


def init(folder):
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test author")
    git(folder, "config", "user.email", "test@example.invalid")


def commit(folder):
    git(folder, "add", "--all")
    git(folder, "commit", "-qm", "Reviewed course files")
    return git(folder, "rev-parse", "HEAD")


def cartridge():
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        package.writestr("imsmanifest.xml", "<manifest/>")
        package.writestr("pages/welcome.html", "<p>Welcome</p>")
    return buffer.getvalue()


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    folder = root / "Projects" / "Math pilot"
    master, blueprint = folder / "Math Dev (11)", folder / "Math Blueprint (20)"
    toolkit = tmp_path / "toolbox"
    init(toolkit)
    (toolkit / "FORK.md").write_text("Local fork", encoding="utf-8")
    (toolkit / "lib/tools").mkdir(parents=True)
    for name in ("tool.py", "custom.py"):
        (toolkit / "lib/tools" / name).write_text("# Shipped version\n", encoding="utf-8")
    commit(toolkit)
    for course, identifier in ((master, "11"), (blueprint, "20")):
        init(course)
        (course / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
        (course / ".gitignore").write_text(
            ".canvas/\n.env\ngrading/\ncourse_ref/\n" +
            render_gitignore_block(["lib/tools/tool.py", "lib/tools/custom.py"]), encoding="utf-8")
        (course / "course").mkdir()
        (course / "course/welcome.html").write_text("<p>Welcome</p>", encoding="utf-8")
        (course / ".canvas").mkdir()
        (course / ".canvas/index.json").write_text(
            json.dumps({"base_url": "https://example.invalid", "course_id": identifier}), encoding="utf-8")
        commit(course)
    git(master, "clone", "-q", str(toolkit), ".canvas-toolbox")
    shutil.copytree(toolkit / "lib", master / "lib")
    (master / "lib/tools/custom.py").write_text("# Course-owned version\n", encoding="utf-8")
    cache = master / "lib/tools/__pycache__"
    cache.mkdir()
    (cache / "tool.pyc").touch()
    (master / ".venv").mkdir()
    (master / ".venv/pyvenv.cfg").touch()
    (master / "course_ref").mkdir()
    (master / "course_ref/notes.md").write_text("Course-owned notes", encoding="utf-8")
    write_status(folder, title="Math pilot", version="2.31.0", updated="2026-12-01", quick=False, courses=[
        {"id": 11, "role": "dev", "name": "Math Master", "term": None},
        {"id": 20, "role": "blueprint", "name": "Math Blueprint", "term": "Fall"},
        {"id": 21, "role": "section", "name": "Pilot section", "term": "Fall"},
    ])
    status, _ = read_status(folder)
    replace_status(folder, {**status, "stage": "complete"})
    (folder / project_archive.SUMMARY).write_text(
        "# Math pilot\n\n## What was built\nA practice module.\n\n## Key decisions\nUse examples.\n\n"
        "## Pilot changes\nClarified the welcome page.\n", encoding="utf-8")
    checked = []
    monkeypatch.setattr(project_archive, "_require_match", checked.append)
    monkeypatch.chdir(master)
    return root, folder, master, blueprint, checked


def prepare(tmp_path, project):
    stage = tmp_path / "verified-local"
    assert project_archive.main(["prepare", "--master", "11", "--staging", str(stage)]) == 0
    export = stage / "master-11.imscc"
    export.write_bytes(cartridge())
    export_receipt(export).write_text(json.dumps({
        "course_id": "11", "created_at": datetime.now(timezone.utc).isoformat(), "export_id": "301",
        "base_url": "https://example.invalid", **fingerprint(export),
    }), encoding="utf-8")
    saved = tmp_path / "university-storage"
    saved.mkdir()
    for name in ("master-11.imscc", "course-11.bundle", "course-20.bundle"):
        shutil.copy2(stage / name, saved / name)
    return stage, saved


def preview(args, capsys):
    assert project_archive.main(args) == 0
    text = capsys.readouterr().out
    code, = [line.removeprefix("Confirmation code: ") for line in text.splitlines()
             if line.startswith("Confirmation code: ")]
    return code


def test_archive_preserves_content_and_updated_overview_and_makes_restorable_bundles(tmp_path, project, capsys):
    root, folder, master, blueprint, checked = project
    head = git(master, "rev-parse", "HEAD")
    stage, saved = prepare(tmp_path, project)
    assert checked == [master, blueprint]
    assert git(master, "rev-parse", f"final-{date.today()}") == head
    recovery = tmp_path / "restored"
    git(tmp_path, "clone", str(saved / "course-11.bundle"), str(recovery))
    assert git(recovery, "rev-parse", "HEAD") == head
    assert (recovery / "course/welcome.html").is_file()
    caps = ["finish", "--staging", str(stage), "--saved-at", str(saved)]
    code = preview(caps, capsys)
    assert folder.is_dir() and (master / ".canvas-toolbox").is_dir() and (master / ".venv").is_dir()
    assert project_archive.main([*caps, "--confirm", code]) == 0
    archived = root / "_Archive" / folder.name
    assert not folder.exists()
    archived_master = archived / master.name
    assert git(archived_master, "rev-parse", "HEAD") == head
    assert not (archived_master / ".canvas-toolbox").exists() and not (archived_master / ".venv").exists()
    assert not (archived_master / "lib/tools/tool.py").exists()
    assert not (archived_master / "lib/tools/__pycache__").exists()
    assert (archived_master / "lib/tools/custom.py").read_text(encoding="utf-8") == "# Course-owned version\n"
    assert (archived_master / "course_ref/notes.md").is_file()
    assert (archived_master / ".canvas/index.json").is_file()
    assert "| archived |" in (root / "PROJECTS.md").read_text(encoding="utf-8")
    assert "_Archive/Math%20pilot/README.md" in (root / "PROJECTS.md").read_text(encoding="utf-8")
    summary = (archived / project_archive.SUMMARY).read_text(encoding="utf-8")
    assert "A practice module." in summary and str(saved) in summary and "recorded for reference" in summary
    assert read_status(archived)[0]["archive"]["storage"]["method"] == "verified copies"


def test_archive_refuses_stale_or_unsaved_backups_and_preserves_work(tmp_path, project, capsys):
    _, folder, master, _, _ = project
    stage, saved = prepare(tmp_path, project)
    args = ["finish", "--staging", str(stage), "--saved-at", str(saved)]
    (saved / "course-20.bundle").unlink()
    assert project_archive.main(args) == 2
    assert "missing or linked" in capsys.readouterr().err
    shutil.copy2(stage / "course-20.bundle", saved / "course-20.bundle")
    assert project_archive.main(["finish", "--staging", str(stage), "--saved-at", str(stage)]) == 2
    assert "separate copy" in capsys.readouterr().err
    code = preview(args, capsys)
    (master / "course/welcome.html").write_text("Since the backups", encoding="utf-8")
    commit(master)
    assert project_archive.main([*args, "--confirm", code]) == 2
    assert "Prepare current backups" in capsys.readouterr().err
    assert folder.exists() and (master / ".canvas-toolbox").exists()


def test_prepare_refuses_local_only_paths_anywhere_in_history(tmp_path, project, capsys):
    _, _, master, _, calls = project
    private = master / "grading/.known_names.txt"
    private.parent.mkdir()
    private.write_text("Synthetic fixture with no names", encoding="utf-8")
    git(master, "add", "-f", "grading/.known_names.txt")
    git(master, "commit", "-qm", "Synthetic protected path")
    git(master, "rm", "grading/.known_names.txt")
    git(master, "commit", "-qm", "Remove synthetic file")
    stage = tmp_path / "no-backup"
    assert project_archive.main(["prepare", "--master", "11", "--staging", str(stage)]) == 2
    error = capsys.readouterr().err
    assert "local-only or credential path" in error and ".known_names" not in error
    assert not stage.exists() and not calls


def test_failed_move_restores_staged_toolbox_files_and_readme(tmp_path, project, monkeypatch, capsys):
    root, folder, master, _, _ = project
    stage, saved = prepare(tmp_path, project)
    args = ["finish", "--staging", str(stage), "--saved-at", str(saved)]
    code = preview(args, capsys)
    original = Path.rename

    def rename(path, target):
        if path == folder:
            raise OSError("Test rename failure")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    assert project_archive.main([*args, "--confirm", code]) == 2
    assert read_status(folder)[0]["stage"] == "complete"
    assert (master / ".venv/pyvenv.cfg").is_file() and (master / "lib/tools/tool.py").is_file()
    assert not list(root.glob(".archive-cleanup-*"))


def test_optional_compression_and_deletion_have_independent_steps(tmp_path, project, monkeypatch, capsys):
    root, folder, _, _, _ = project
    stage, saved = prepare(tmp_path, project)
    args = ["finish", "--staging", str(stage), "--saved-at", str(saved)]
    assert project_archive.main([*args, "--confirm", preview(args, capsys)]) == 0
    archived = root / "_Archive" / folder.name
    monkeypatch.chdir(root)
    assert project_archive.main(["compress", "--project", str(archived)]) == 0
    compressed = archived.with_name(archived.name + ".tar.gz")
    with tarfile.open(compressed) as archive:
        assert f"{folder.name}/PROJECT_SUMMARY.md" in archive.getnames()
    assert archived.exists()
    delete = ["delete", "--project", str(archived), "--saved-at", str(saved)]
    code = preview(delete, capsys)
    (archived / "Other local notes.md").write_text("Keep until reviewed again", encoding="utf-8")
    assert project_archive.main([*delete, "--confirm", code]) == 2
    assert archived.exists()
    assert "deletion preview changed" in capsys.readouterr().err
    assert project_archive.main([*delete, "--confirm", preview(delete, capsys)]) == 0
    assert not archived.exists() and compressed.is_file()
    assert "| archived |" not in (root / "PROJECTS.md").read_text(encoding="utf-8")


def test_export_uses_course_credentials_and_produces_a_receipt(tmp_path, monkeypatch):
    class Response:
        status_code = 200

        def json(self):
            return {"id": 31, "workflow_state": "exported", "export_type": "common_cartridge",
                    "created_at": "2026-12-11T12:00:00Z", "attachment": {"url": "https://files.example.invalid/file"}}

        def iter_content(self, **_):
            yield cartridge()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    calls = []

    def request(method, url, **kwargs):
        assert kwargs["headers"] == {"Authorization": "Bearer fake"}
        calls.append((method, url))
        return Response()

    def download(url, **kwargs):
        assert kwargs["headers"] == {}
        calls.append(("DOWNLOAD", url))
        return Response()

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CANVAS_COURSE_ID=11\n", encoding="utf-8")
    monkeypatch.setenv("CANVAS_COURSE_ID", "11")
    monkeypatch.setenv("CANVAS_API_TOKEN", "fake")
    monkeypatch.setenv("CANVAS_BASE_URL", "example.invalid")
    monkeypatch.setattr(_env_loader, "_global_values",
                        lambda: ({"CANVAS_API_TOKEN": "fake", "CANVAS_BASE_URL": "example.invalid"}, []))
    monkeypatch.setattr(export_imscc, "request", request)
    monkeypatch.setattr(export_imscc.requests, "get", download)
    output = tmp_path / "master-11.imscc"
    monkeypatch.setattr("sys.argv", ["export_imscc.py", "--output", str(output), "--archive-receipt"])
    assert export_imscc.main() == 0
    assert calls == [
        ("POST", "https://example.invalid/api/v1/courses/11/content_exports"),
        ("GET", "https://example.invalid/api/v1/courses/11/content_exports/31"),
        ("DOWNLOAD", "https://files.example.invalid/file"),
    ]
    record = json.loads(export_receipt(output).read_text(encoding="utf-8"))
    assert record["course_id"] == "11" and record["export_id"] == "31" and len(record["sha256"]) == 64

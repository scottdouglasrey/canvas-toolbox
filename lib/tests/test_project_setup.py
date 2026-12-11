"""Project setup with real local Git and a simulated read-only Canvas course."""
from contextlib import chdir
import json
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

import canvas_sync
import cb_flatten
import project_setup
import project_status
from _project_layout import locate_course, read_status


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True, check=True).stdout.strip()


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}
        self.text = json.dumps(data)

    def json(self):
        return self.data


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    source = tmp_path / "toolbox"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "config", "user.name", "Test Designer")
    git(source, "config", "user.email", "designer@example.invalid")
    files = {
        "FORK.md": "# Test fork\n",
        "AGENTS.md": "# Test course guidance\n",
        "lib/tools/grade_guardian.py": "# Test hook target\n",
        "pyproject.toml": '[project]\nname = "canvas-toolbox"\nversion = "2.27.0"\n',
        "scaffold/gitignore": "course/\ncourse_src/\n.env\n.canvas/\n",
        "scaffold/grading/.gitignore": "answer_keys/*/\n!answer_keys/README.md\n",
        "scaffold/grading/answer_keys/README.md": "Sample template\n",
        "distribution/manifest.yaml": (
            "schema_version: 1\nversion: '2.0.0'\npackages: []\nentries:\n"
            "  - {path: lib/tools, kind: tree, install: copy}\n"
            "  - {path: scaffold, kind: tree, install: copy}\n"
        ),
    }
    for relative, content in files.items():
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(source, "add", "--all")
    git(source, "commit", "-qm", "Local toolbox test source")
    monkeypatch.setenv("CB_UPDATE_PINGS_OFF", "1")
    monkeypatch.setattr(project_setup, "INSTALL_ROOT", source)
    monkeypatch.setattr(project_setup, "_install", lambda folder, local_source: _install(folder, local_source))
    monkeypatch.setitem(sys.modules, "canvas_sync", canvas_sync)
    pulls = []
    failures = set()

    def pull(folder, identifier):
        pulls.append(identifier)

        def http(method, url, **kwargs):
            assert method == "GET"
            relative = urlsplit(url)
            path = relative.path.removeprefix("/api/v1")
            if path == f"/courses/{identifier}":
                assert "term" in parse_qs(relative.query)["include[]"]
                if identifier in failures:
                    return Response({"errors": []}, 401)
                return Response({"id": int(identifier), "course_code": "MATH 101", "name": f"Math course {identifier}",
                                 "term": {"name": "Fall 2027"}, "syllabus_body": "<p>Course syllabus.</p>"})
            if path == f"/courses/{identifier}/modules":
                return Response([{"id": 1, "name": "Week 1", "items": [
                    {"id": 11, "type": "Page", "title": "Welcome", "content_id": 111, "page_url": "welcome"},
                ]}])
            if path == f"/courses/{identifier}/pages/welcome":
                return Response({"body": "<p>Welcome to Math.</p>"})
            if path.endswith(("/front_page", "/late_policy")):
                return Response({}, 404)
            return Response([])

        with chdir(folder), monkeypatch.context() as patch:
            patch.setattr(canvas_sync, "_http", http)
            patch.setattr(canvas_sync, "CANVAS_BASE_URL", "https://example.invalid")
            patch.setattr(canvas_sync, "CANVAS_API_TOKEN", "fake")
            patch.setattr(canvas_sync, "CANVAS_COURSE_ID", identifier)
            patch.setattr(canvas_sync, "QUIET", True)
            patch.setenv("CANVAS_BASE_URL", "https://example.invalid")
            patch.setenv("CANVAS_API_TOKEN", "fake")
            patch.setenv("CANVAS_COURSE_ID", identifier)
            if project_setup._initial_pull(identifier):
                raise ValueError(f"Could not refresh Canvas course {identifier}.")

    monkeypatch.setattr(project_setup, "_pull", pull)
    return tmp_path / "Canvas Course Repos", pulls, failures


def _install(folder, source):
    assert cb_flatten.main(["--course-root", str(folder), "--remote", str(source), "--apply", "--no-token-check"]) == 0


def check_repo(folder, identifier):
    assert (folder / ".env").read_text(encoding="utf-8") == f"CANVAS_COURSE_ID={identifier}\n"
    assert git(folder, "remote") == ""
    assert git(folder, "log", "-1", "--format=%s").startswith("Initial pull from Canvas, ")
    tracked = set(git(folder, "ls-files").splitlines())
    assert {".gitignore", "course/syllabus.html", "course/week-1/welcome.html", "course_src/week-1/welcome.md"} <= tracked
    assert not any(path.startswith((".canvas", ".env", "grading/", "lib/tools/")) for path in tracked)
    assert set(git(folder, "check-ignore", ".env", "grading/local.csv", ".canvas/index.json").splitlines()) == {
        ".env", "grading/local.csv", ".canvas/index.json",
    }
    assert git(folder, "status", "--porcelain") == ""
    assert git(folder / ".canvas-toolbox", "remote", "get-url", "--push", "origin") == "DISABLE"


def test_project_setup_builds_one_git_folder_per_course_and_writes_overview(workspace, monkeypatch, capsys):
    root, pulls, _ = workspace
    assert project_setup.main(["project", "Redesign", "--brief", "Revise the practice activities.",
                               "--course", "43:blueprint", "--course", "42:dev", "--workspace", str(root)]) == 0
    assert pulls == ["43", "42"]
    project = root / "Projects/MATH 101 Redesign"
    dev = project / "MATH 101 Dev (42)"
    blueprint = project / "MATH 101 Blueprint Fall 2027 (43)"
    assert (root / "Quick Changes").is_dir() and (root / "_Archive").is_dir()
    status, body = read_status(project)
    assert status["stage"] == "planning" and status["toolbox_version"] == "2.27.0"
    assert status["pilot_instructor"] is None and status["pilot_term"] is None
    assert status["courses"] == [
        {"id": 43, "role": "blueprint", "name": "Math course 43", "term": "Fall 2027"},
        {"id": 42, "role": "dev", "name": "Math course 42", "term": "Fall 2027"},
    ]
    assert "Revise the practice activities." in body
    assert (project / "CHANGES.md").read_bytes() == b""
    assert not (project / ".git").exists()
    check_repo(dev, "42")
    check_repo(blueprint, "43")
    overview = (root / "PROJECTS.md").read_text(encoding="utf-8")
    assert "Projects/MATH%20101%20Redesign/README.md" in overview
    assert "| planning |" in overview and "Math course 42 (42, dev)" in overview
    monkeypatch.chdir(dev)
    capsys.readouterr()
    assert project_status.main(["--locate"]) == 0
    assert capsys.readouterr().out.splitlines() == [str(project / "README.md"), str(project / "CHANGES.md")]
    assert project_status.main([]) == 0
    assert project_setup.main(["project", "Redesign", "--course", "42:dev", "--course", "43:blueprint"]) == 0
    assert pulls == ["43", "42"]


def test_quick_changes_reuses_existing_history_and_reflects_status(workspace):
    root, pulls, _ = workspace
    args = ["quick", "--course", "42:master", "--workspace", str(root)]
    assert project_setup.main(args) == 0
    folder = root / "Quick Changes/MATH 101 (42)"
    check_repo(folder, "42")
    assert set(git(folder, "ls-files", "README.md", "CHANGES.md").splitlines()) == {"README.md", "CHANGES.md"}
    status, _ = read_status(folder)
    assert status["stage"] == "open"
    assert locate_course(folder) == (folder / "README.md", folder / "CHANGES.md")
    head = git(folder, "rev-parse", "HEAD")
    readme = folder / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("stage: open", "stage: done"), encoding="utf-8")
    (folder / "CHANGES.md").write_text("A previous request.\n", encoding="utf-8")
    assert project_setup.main(args) == 0
    assert pulls == ["42"] and git(folder, "rev-parse", "HEAD") == head
    assert (folder / "CHANGES.md").read_text(encoding="utf-8") == "A previous request.\n"
    assert "| done |" in (root / "PROJECTS.md").read_text(encoding="utf-8")


def test_canvas_failure_leaves_no_partial_project_or_overview(workspace, capsys):
    root, pulls, failures = workspace
    root.mkdir()
    saved = root / "PROJECTS.md"
    saved.write_text("Previous overview\n", encoding="utf-8")
    failures.add("43")
    assert project_setup.main(["project", "Redesign", "--course", "42:dev", "--course", "43:blueprint",
                               "--workspace", str(root)]) == 2
    assert "HTTP 401" in capsys.readouterr().err
    assert pulls == ["42", "43"]
    assert list((root / "Projects").iterdir()) == []
    assert not list(root.glob(".project-setup-*"))
    assert saved.read_text(encoding="utf-8") == "Previous overview\n"


def test_duplicate_quick_folder_is_not_replaced(workspace):
    root, pulls, _ = workspace
    legacy = root / "Quick Changes/Existing Math (42)"
    legacy.mkdir(parents=True)
    note = legacy / "local-note.md"
    note.write_text("Existing material\n", encoding="utf-8")
    assert project_setup.main(["quick", "--course", "42:dev", "--workspace", str(root)]) == 2
    assert pulls == [] and note.read_text(encoding="utf-8") == "Existing material\n"


def test_workspace_cannot_be_inside_an_existing_git_repo(workspace):
    _, pulls, _ = workspace
    workspace_in_git = project_setup.INSTALL_ROOT / "course workspace"
    assert project_setup.main(["quick", "--course", "42:dev", "--workspace", str(workspace_in_git)]) == 2
    assert not workspace_in_git.exists() and pulls == []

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
from _project_layout import locate_course, read_status, replace_status


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True, check=True).stdout.strip()


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}
        self.text = json.dumps(data)

    def json(self):
        return self.data


@pytest.fixture
def preview_canvas(monkeypatch):
    reads, responses = [], {}

    def request(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["headers"] == {"Authorization": "Bearer fake"}
        parsed = urlsplit(url)
        assert parsed.netloc == "example.invalid"
        path = parsed.path.removeprefix("/api/v1/courses/")
        reads.append(path)
        if path.endswith("/blueprint_subscriptions"):
            assert kwargs["params"] is None
            default = [{"id": 321, "blueprint_course": {"id": 43}}] if path.startswith("44/") else []
        else:
            assert kwargs["params"] == {"include[]": ["term", "total_students"]}
            default = {"id": int(path), "name": f"Math course {path} (Online)", "course_code": "MATH 101",
                       "term": {"name": "Fall 2027"}, "blueprint": path == "43",
                       "total_students": 18 if path in {"44", "45"} else 0}
        return responses.get(path, Response(default))

    monkeypatch.setattr(project_setup, "_global_values",
                        lambda: ({"CANVAS_BASE_URL": "example.invalid", "CANVAS_API_TOKEN": "fake"}, []))
    monkeypatch.setattr(project_setup._canvas_retry, "request", request)
    return reads, responses


@pytest.fixture
def workspace(tmp_path, monkeypatch, preview_canvas):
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

    def pull(folder, identifier, address):
        pulls.append(identifier)

        def http(method, url, **kwargs):
            assert method == "GET"
            relative = urlsplit(url)
            path = relative.path.removeprefix("/api/v1")
            if path == f"/courses/{identifier}":
                assert "term" in parse_qs(relative.query)["include[]"]
                if identifier in failures:
                    return Response({"errors": []}, 401)
                return Response({"id": int(identifier), "course_code": "MATH 101", "name": f"Math course {identifier} (Online)",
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
            if project_setup._initial_pull(identifier, address):
                raise ValueError(f"Could not refresh Canvas course {identifier}.")

    monkeypatch.setattr(project_setup, "_pull", pull)
    return tmp_path / "Canvas Course Repos", pulls, failures


def _install(folder, source):
    assert cb_flatten.main(["--course-root", str(folder), "--remote", str(source), "--apply", "--no-token-check"]) == 0


def _preview(args, capsys):
    assert project_setup.main(args) == 0
    output = capsys.readouterr().out
    code, = [line.removeprefix("Confirmation code: ") for line in output.splitlines()
             if line.startswith("Confirmation code: ")]
    return output, code


def _confirm(args, capsys):
    _, code = _preview(args, capsys)
    return project_setup.main([*args, "--confirm", code])


def check_repo(folder, identifier):
    assert (folder / ".env").read_text(encoding="utf-8") == f"CANVAS_COURSE_ID={identifier}\n"
    assert git(folder, "remote") == ""
    assert git(folder, "log", "-1", "--format=%s").startswith("Initial pull from Canvas, ")
    tracked = set(git(folder, "ls-files").splitlines())
    assert ".codex/rules/canvas-toolbox-asks.rules" in tracked
    assert "canvas_sync.py" in (folder / ".codex/rules/canvas-toolbox-asks.rules").read_text()
    assert {".gitignore", "course/syllabus.html", "course/week-1/welcome.html", "course_src/week-1/welcome.md"} <= tracked
    assert not any(path.startswith((".canvas", ".env", "grading/", "lib/tools/")) for path in tracked)
    assert set(git(folder, "check-ignore", ".env", "grading/local.csv", ".canvas/index.json").splitlines()) == {
        ".env", "grading/local.csv", ".canvas/index.json",
    }
    assert git(folder, "status", "--porcelain") == ""
    assert git(folder / ".canvas-toolbox", "remote", "get-url", "--push", "origin") == "DISABLE"


def test_project_setup_builds_one_git_folder_per_course_and_writes_overview(workspace, monkeypatch, capsys):
    root, pulls, _ = workspace
    assert _confirm(["project", "Redesign", "--brief", "Revise the practice activities.",
                     "--course", "43:blueprint", "--course", "42:dev", "--workspace", str(root)], capsys) == 0
    assert pulls == ["43", "42"]
    project = root / "Projects/MATH 101 Redesign"
    dev = project / "MATH 101 Dev (42)"
    blueprint = project / "MATH 101 Blueprint Fall 2027 (43)"
    assert (root / "Quick Changes").is_dir() and (root / "_Archive").is_dir()
    status, body = read_status(project)
    assert status["stage"] == "planning" and status["toolbox_version"] == "2.27.0"
    assert status["pilot_instructor"] is None and status["pilot_term"] is None
    assert status["courses"] == [
        {"id": 43, "role": "blueprint", "name": "Math course 43 (Online)", "term": "Fall 2027", "modality": "online"},
        {"id": 42, "role": "dev", "name": "Math course 42 (Online)", "term": "Fall 2027", "modality": "online"},
    ]
    assert "Revise the practice activities." in body
    assert (project / "CHANGES.md").read_bytes() == b""
    assert not (project / ".git").exists()
    check_repo(dev, "42")
    check_repo(blueprint, "43")
    overview = (root / "PROJECTS.md").read_text(encoding="utf-8")
    assert "Projects/MATH%20101%20Redesign/README.md" in overview
    assert "| planning |" in overview and "Math course 42 (Online) (42, dev)" in overview
    monkeypatch.chdir(dev)
    capsys.readouterr()
    assert project_status.main(["--locate"]) == 0
    assert capsys.readouterr().out.splitlines() == [str(project / "README.md"), str(project / "CHANGES.md")]
    assert project_status.main([]) == 0
    assert _confirm(["project", "Redesign", "--course", "42:dev", "--course", "43:blueprint"], capsys) == 0
    assert pulls == ["43", "42"]


def test_quick_changes_reuses_existing_history_and_reflects_status(workspace, capsys):
    root, pulls, _ = workspace
    args = ["quick", "--course", "42:master", "--workspace", str(root)]
    assert _confirm(args, capsys) == 0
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
    assert _confirm(args, capsys) == 0
    assert pulls == ["42"] and git(folder, "rev-parse", "HEAD") == head
    assert (folder / "CHANGES.md").read_text(encoding="utf-8") == "A previous request.\n"
    assert "| done |" in (root / "PROJECTS.md").read_text(encoding="utf-8")


def test_canvas_failure_leaves_no_partial_project_or_overview(workspace, capsys):
    root, pulls, failures = workspace
    root.mkdir()
    saved = root / "PROJECTS.md"
    saved.write_text("Previous overview\n", encoding="utf-8")
    failures.add("43")
    assert _confirm(["project", "Redesign", "--course", "42:dev", "--course", "43:blueprint",
                     "--workspace", str(root)], capsys) == 2
    assert "HTTP 401" in capsys.readouterr().err
    assert pulls == ["42", "43"]
    assert list((root / "Projects").iterdir()) == []
    assert not list(root.glob(".project-setup-*"))
    assert saved.read_text(encoding="utf-8") == "Previous overview\n"


def test_pilot_preparation_adds_one_blueprint_without_reinitializing_dev(workspace, capsys):
    root, pulls, _ = workspace
    args = ["project", "Redesign", "--course", "42:dev", "--brief", "Keep the project brief.",
            "--workspace", str(root)]
    assert _confirm(args, capsys) == 0
    holder = root / "Projects/MATH 101 Redesign"
    status, _ = read_status(holder)
    replace_status(holder, {**status, "stage": "pilot-prep"})
    initial = git(holder / "MATH 101 Dev (42)", "rev-parse", "HEAD")
    add = ["add-course", str(holder), "--course", "43:blueprint", "--from-course", "42"]
    output, code = _preview(add, capsys)
    assert "as the Course Master" in output and "Modality: online" in output
    assert not (holder / "MATH 101 Blueprint Fall 2027 (43)").exists()
    assert project_setup.main([*add, "--confirm", code, "--create-folder"]) == 2
    assert read_status(holder)[0] == {**status, "stage": "pilot-prep"}
    assert project_setup.main([*add, "--confirm", code]) == 0
    assert pulls == ["42"]
    assert read_status(holder)[0]["courses"][1]["source_id"] == 42
    capsys.readouterr()
    assert _confirm([*add, "--create-folder"], capsys) == 0
    assert _confirm(["add-course", str(holder), "--course", "44:section"], capsys) == 0
    assert not (holder / "MATH 101 Section Fall 2027 (44)").exists()
    assert pulls == ["42", "43"]
    assert git(holder / "MATH 101 Dev (42)", "rev-parse", "HEAD") == initial
    check_repo(holder / "MATH 101 Blueprint Fall 2027 (43)", "43")
    status, body = read_status(holder)
    assert status["stage"] == "pilot-prep"
    assert [course["role"] for course in status["courses"]] == ["master", "blueprint", "section"]
    assert "Keep the project brief." in body


def test_duplicate_quick_folder_is_not_replaced(workspace, capsys):
    root, pulls, _ = workspace
    legacy = root / "Quick Changes/Existing Math (42)"
    legacy.mkdir(parents=True)
    note = legacy / "local-note.md"
    note.write_text("Existing material\n", encoding="utf-8")
    assert _confirm(["quick", "--course", "42:dev", "--workspace", str(root)], capsys) == 2
    assert pulls == [] and note.read_text(encoding="utf-8") == "Existing material\n"


def test_unknown_modality_must_be_confirmed_before_creating_folder(workspace, preview_canvas, capsys):
    root, pulls, _ = workspace
    _, replies = preview_canvas
    replies["42"] = Response({"id": 42, "name": "Math", "course_code": "MATH 101", "term": None,
                              "blueprint": False, "total_students": 0})
    args = ["quick", "--course", "42:master", "--workspace", str(root)]
    assert project_setup.main(args) == 0
    text = capsys.readouterr().out
    assert "needs confirmation" in text and "Confirmation code:" not in text
    assert not root.exists()
    args[2] = "42:master:campus"
    assert _confirm(args, capsys) == 0
    assert pulls == ["42"]
    assert read_status(root / "Quick Changes/MATH 101 (42)")[0]["courses"][0]["modality"] == "campus"


def test_workspace_cannot_be_inside_an_existing_git_repo(workspace):
    _, pulls, _ = workspace
    workspace_in_git = project_setup.INSTALL_ROOT / "course workspace"
    assert project_setup.main(["quick", "--course", "42:dev", "--workspace", str(workspace_in_git)]) == 2
    assert not workspace_in_git.exists() and pulls == []


def test_project_preview_reports_every_course_and_role_mismatch_without_creating_folders(workspace, preview_canvas, capsys):
    root, pulls, _ = workspace
    reads, _ = preview_canvas
    args = ["project", "Redesign", "--course", "44:dev", "--course", "45:blueprint",
            "--course", "43:blueprint", "--workspace", str(root)]
    output, code = _preview(args, capsys)
    assert "Math course 44 (Online) (44), code MATH 101, term Fall 2027" in output
    assert "Blueprint: no. Blueprint child: yes. Students enrolled: yes (18)." in output
    assert "this is a Blueprint child. Use section for a live child course." in output
    assert "Math course 45 (Online) (45), code MATH 101, term Fall 2027" in output
    assert "requested Blueprint course is not a Blueprint parent" in output
    assert "Math course 43 (Online) (43), code MATH 101, term Fall 2027" in output
    assert "Blueprint: yes. Blueprint child: no. Students enrolled: no." in output
    assert reads == [path for identifier in ("44", "45", "43")
                     for path in (identifier, f"{identifier}/blueprint_subscriptions")]
    assert not root.exists() and not pulls
    assert project_setup.main([*args, "--confirm", code]) == 0
    assert pulls == ["44", "45", "43"]


@pytest.mark.parametrize("change", ["role", "mirror", "canvas", "workspace"])
def test_setup_requires_confirmation_of_the_current_plan(change, workspace, preview_canvas, capsys):
    root, pulls, _ = workspace
    reads, responses = preview_canvas
    args = ["quick", "--course", "44:section", "--workspace", str(root)]
    _, code = _preview(args, capsys)
    if change == "role":
        args[2] = "44:dev"
    elif change == "mirror":
        args.extend(("--mirror-section", "44"))
    elif change == "workspace":
        root = root.with_name("Another workspace")
        args[-1] = str(root)
    else:
        responses["44/blueprint_subscriptions"] = Response([])
    assert project_setup.main([*args, "--confirm", code]) == 2
    result = capsys.readouterr()
    assert "does not match this preview" in result.err and "Confirmation code:" in result.out
    assert not root.exists() and not pulls
    assert reads == ["44", "44/blueprint_subscriptions"] * 2


@pytest.mark.parametrize(("path", "response", "message"), [
    ("42", Response({"private": "Do not show"}, 401), "HTTP 401"),
    ("42", Response({"id": 999}), "did not return the requested course 42"),
    ("42", Response({"id": 42}), "did not return complete course details"),
    ("42/blueprint_subscriptions", Response({}, 403), "Blueprint child status"),
    ("42/blueprint_subscriptions", Response({}), "unreadable Blueprint child status"),
])
def test_lookup_failure_prevents_folder_creation(path, response, message, workspace, preview_canvas, capsys):
    root, pulls, _ = workspace
    _, responses = preview_canvas
    responses[path] = response
    args = ["project", "Redesign", "--course", "42:dev", "--workspace", str(root)]
    assert project_setup.main(args) == 2
    result = capsys.readouterr()
    assert message in result.err and "Do not show" not in result.err
    assert "Confirmation code:" not in result.out and not root.exists() and not pulls


def test_project_records_sections_without_mirroring_and_can_add_one_later(workspace, capsys):
    root, pulls, _ = workspace
    args = ["project", "Pilot", "--course", "42:dev", "--course", "44:section", "--course", "45:section",
            "--workspace", str(root)]
    output, _ = _preview(args, capsys)
    assert "record in the project README only" in output
    assert "Role check:" not in output
    assert _confirm(args, capsys) == 0
    project = root / "Projects/MATH 101 Pilot"
    status, _ = read_status(project)
    assert status["courses"][1:] == [
        {"id": 44, "role": "section", "name": "Math course 44 (Online)", "term": "Fall 2027", "modality": "online"},
        {"id": 45, "role": "section", "name": "Math course 45 (Online)", "term": "Fall 2027", "modality": "online"},
    ]
    assert {p.name for p in project.iterdir()} == {"MATH 101 Dev (42)", "README.md", "CHANGES.md"}
    assert "Math course 45 (Online) (45, section)" in (root / "PROJECTS.md").read_text(encoding="utf-8")
    assert _confirm(args, capsys) == 0
    assert pulls == ["42"]
    readme = (project / "README.md").read_bytes()
    assert _confirm([*args, "--mirror-section", "44"], capsys) == 0
    section = project / "MATH 101 Section Fall 2027 (44)"
    assert (project / "README.md").read_bytes() == readme
    assert pulls == ["42", "44"]
    check_repo(section, "44")
    assert locate_course(section) == (project / "README.md", project / "CHANGES.md")


def test_section_only_project_does_not_install_or_pull(workspace, monkeypatch, capsys):
    root, pulls, _ = workspace
    monkeypatch.setattr(project_setup, "_install", lambda *_: pytest.fail("section metadata requires no installation"))
    args = ["project", "Pilot", "--course", "44:section", "--workspace", str(root)]
    assert _confirm(args, capsys) == 0
    project = root / "Projects/MATH 101 Pilot"
    assert {path.name for path in project.iterdir()} == {"README.md", "CHANGES.md"}
    assert read_status(project)[0]["courses"][0]["role"] == "section"
    assert not pulls


@pytest.mark.parametrize("mirror", [False, True])
def test_quick_changes_prepares_section_without_pulling_unless_requested(mirror, workspace, capsys):
    root, pulls, _ = workspace
    args = ["quick", "--course", "44:section", "--workspace", str(root)]
    if mirror:
        args.extend(("--mirror-section", "44"))
    assert _confirm(args, capsys) == 0
    folder = root / "Quick Changes/MATH 101 (44)"
    assert read_status(folder)[0]["courses"] == [
        {"id": 44, "role": "section", "name": "Math course 44 (Online)", "term": "Fall 2027", "modality": "online"},
    ]
    assert locate_course(folder) == (folder / "README.md", folder / "CHANGES.md")
    if mirror:
        check_repo(folder, "44")
    else:
        assert not (folder / ".canvas/index.json").exists() and not (folder / "course").exists()
        assert git(folder, "log", "-1", "--format=%s").startswith("Set up local course folder, ")
        assert git(folder, "status", "--porcelain") == ""
    assert _confirm(args, capsys) == 0
    assert pulls == (["44"] if mirror else [])

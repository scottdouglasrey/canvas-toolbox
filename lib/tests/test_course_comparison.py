"""Exercise the read-only comparison entry point with the Canvas API shapes it uses."""
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

import course_compare
import project_setup
from _project_layout import read_status, replace_status, write_status


ADDRESS = "https://example.invalid"
COMPLETE = "2026-08-28T12:00:00Z"
LATER = "2026-09-02T12:00:00Z"


def course(identifier, name, *, blueprint=False):
    return {"id": identifier, "name": name, "blueprint": blueprint, "syllabus_body": ""}


def page(identifier, title, body="<p>Same</p>", **metadata):
    return {"page_id": identifier, "url": title.lower(), "title": title, "body": body, "published": True, **metadata}


def folder(root, identifier, role):
    opened = root / f"Math {role} ({identifier})"
    opened.mkdir(parents=True)
    (opened / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
    return opened


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(project_setup, "_global_values",
                        lambda: ({"CANVAS_BASE_URL": ADDRESS, "CANVAS_API_TOKEN": "test"}, []))
    replies, calls = {}, []

    def request(method, url, **kwargs):
        assert method == "GET"
        assert kwargs["headers"] == {"Authorization": "Bearer test"}
        assert kwargs["allow_redirects"] is False
        parts = urlsplit(url)
        assert parts.hostname == "example.invalid"
        assert parts.path.startswith("/api/v1/")
        path = parts.path.removeprefix("/api/v1")
        key = f"{path}?{parts.query}" if parts.query else path
        calls.append((key, kwargs["params"]))
        reply = replies[key] if key in replies else []
        if isinstance(reply, tuple):
            body, status, headers = reply
        else:
            body, status, headers = reply, 200, {}
        return SimpleNamespace(status_code=status, json=lambda: body, headers=headers)

    monkeypatch.setattr(project_setup._canvas_retry, "request", request)
    return replies, calls


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Projects" / "Math redesign"
    rows = [
        {"id": 11, "role": "dev", "name": "Math Dev", "term": None},
        {"id": 12, "role": "master", "name": "Math Master", "term": None},
        {"id": 20, "role": "blueprint", "name": "Fall Blueprint", "term": "Fall"},
        {"id": 21, "role": "section", "name": "Pilot A", "term": "Fall"},
    ]
    for row in rows[:-1]:
        folder(root, row["id"], row["role"])
    write_status(root, title="Math redesign", courses=rows, quick=False, version="2.29.0", updated="2026-08-01")
    return root


@pytest.mark.parametrize(("source", "role"), [(11, "dev"), (12, "master")])
def test_project_compares_titles_and_types_without_matching_copied_ids(project, api, monkeypatch, capsys, source, role):
    replies, calls = api
    status, _ = read_status(project)
    next(row for row in status["courses"] if row["id"] == 20)["source_id"] = source
    replace_status(project, status)
    source_link = f'<a href="{ADDRESS}/courses/{source}/pages/reading">Reading</a>'
    target_link = '<a href="/courses/20/pages/reading">Reading</a>'
    replies.update({
        f"/courses/{source}": course(source, f"Math {role}"),
        "/courses/20": course(20, "Fall Blueprint", blueprint=True),
        f"/courses/{source}/pages": [
            page(1, "Welcome", source_link), page(2, "Shared title", "<p>Private body must stay out</p>"),
            page(3, "Duplicate"), page(4, "Duplicate"), page(5, "Dev material"),
        ],
        "/courses/20/pages": [
            page(101, "Welcome", target_link), page(102, "Shared title", "<p>New text</p>"),
            page(103, "Duplicate"), page(104, "Blueprint material"),
        ],
        f"/courses/{source}/assignments": [{"id": 6, "name": "Shared title", "due_at": "2026-09-02T12:00:00Z"},
                                          {"id": 7, "name": "Wrapper", "quiz_id": 8},
                                          {"id": 9, "name": "Quiz engine", "is_quiz_lti_assignment": True}],
        "/courses/20/assignments": [{"id": 106, "name": "Shared title", "due_at": "2026-09-02T06:00:00-06:00"},
                                    {"id": 109, "name": "Quiz engine", "is_quiz_lti_assignment": True}],
        f"/courses/{source}/modules": [{"id": 10, "name": "First week", "items_count": 1}],
        f"/courses/{source}/modules/10/items": [{"title": "Welcome", "type": "Page", "content_id": 1}],
        "/courses/20/modules": [{"id": 110, "name": "First week", "items_count": 1,
                                 "items": [{"title": "Welcome", "type": "Page", "content_id": 101}]}],
    })
    monkeypatch.chdir(project / f"Math {role} ({source})")
    assert course_compare.main(["project", "--source", str(source), "--blueprint", "20"]) == 0
    output = capsys.readouterr().out
    assert "Matching items across the fields checked: 5." in output
    assert "Page — Shared title. Differing fields include page content." in output
    assert "Page — Duplicate. Several items share this title and type." in output
    assert f"Page — Dev material. Found only in Math {role}." in output
    assert "Page — Blueprint material. Found only in Fall Blueprint." in output
    assert "Wrapper" not in output and "Private body" not in output
    assert (f"/courses/{source}/modules/10/items", {"per_page": 100}) in calls
    assert set(Path.cwd().iterdir()) == {Path.cwd() / ".env"}


def test_unlisted_project_pair_never_reads_canvas(project, api, monkeypatch, capsys):
    _, calls = api
    monkeypatch.chdir(project / "Math dev (11)")
    assert course_compare.main(["project", "--source", "11", "--blueprint", "99"]) == 2
    assert "recorded in the same project" in capsys.readouterr().err
    assert not calls


def test_other_master_in_project_is_not_the_blueprints_source(project, api, monkeypatch, capsys):
    _, calls = api
    status, _ = read_status(project)
    next(row for row in status["courses"] if row["id"] == 20)["source_id"] = 12
    replace_status(project, status)
    monkeypatch.chdir(project / "Math dev (11)")
    assert course_compare.main(["project", "--source", "11", "--blueprint", "20"]) == 2
    assert "source recorded" in capsys.readouterr().err
    assert not calls


def prepare_sections(project, api, monkeypatch):
    replies, calls = api
    associated = "/courses/20/blueprint_templates/default/associated_courses"
    replies.update({
        "/courses/20": course(20, "Fall Blueprint", blueprint=True),
        associated: ([{"id": 21, "name": "Pilot A", "course_code": "MATH", "term_name": "Fall"}], 200,
                     {"Link": f'<{ADDRESS}/api/v1{associated}?page=2>; rel="next"'}),
        f"{associated}?page=2": [{"id": 22, "name": "Pilot B", "course_code": "MATH", "term_name": "Fall"}],
    })
    monkeypatch.chdir(project / "Math blueprint (20)")
    return replies, calls


def test_discovery_lists_all_attached_courses_before_reading_their_contents(project, api, monkeypatch, capsys):
    _, calls = prepare_sections(project, api, monkeypatch)
    assert course_compare.main(["sections", "--blueprint", "20"]) == 0
    output = capsys.readouterr().out
    assert "Pilot A (21) · MATH · Fall" in output and "Pilot B (22) · MATH · Fall" in output
    assert len(calls) == 3 and calls[-1][0].endswith("?page=2")
    calls.clear()
    assert course_compare.main(["sections", "--blueprint", "20", "--section", "99"]) == 2
    assert "did not list 99 as attached" in capsys.readouterr().err
    assert len(calls) == 3


def test_sections_flag_verified_skips_possible_local_edits_and_pending_blueprint_edits(
        project, api, monkeypatch, capsys):
    replies, calls = prepare_sections(project, api, monkeypatch)
    replies.update({
        "/courses/20/pages": [page(101, "Welcome", updated_at=LATER),
                              page(102, "Schedule", updated_at=LATER), page(103, "Removed in Pilot A")],
        "/courses/20/blueprint_templates/default/unsynced_changes": [
            {"asset_type": "wiki_page", "asset_id": 101, "locked": False},
        ],
        "/courses/21": course(21, "Pilot A"),
        "/courses/21/pages": [page(201, "An edited Welcome", "<p>Changed here</p>", updated_at=LATER),
                              page(202, "Schedule", "<p>Previous version</p>", updated_at=COMPLETE),
                              page(299, "Section-specific resource")],
        "/courses/21/blueprint_subscriptions": [{"id": 210, "blueprint_course": {"id": 20}}],
        "/courses/21/blueprint_subscriptions/210/migrations": [
            {"id": 2101, "workflow_state": "queued"},
            {"id": 2100, "workflow_state": "completed", "imports_completed_at": COMPLETE},
        ],
        "/courses/21/blueprint_subscriptions/210/migrations/2100/details": [
            {"asset_name": "Reading guide", "exceptions": [
                {"course_id": 21, "conflicting_changes": ["content", "due_dates"]},
                {"course_id": 22, "conflicting_changes": ["state"]},
            ]},
        ],
        "/courses/21/content_migrations/2100/asset_id_mapping": {"pages": {"101": "201", "102": 202, "103": "203"}},
        "/courses/22": course(22, "Pilot B"),
        "/courses/22/blueprint_subscriptions": [{"id": 220, "blueprint_course": {"id": 20}}],
    })
    assert course_compare.main(["sections", "--blueprint", "20", "--section", "21", "--section", "22"]) == 0
    output = capsys.readouterr().out
    assert "Canvas skipped Reading guide (content, due dates)." in output
    assert "Canvas skipped Reading guide (publication)" not in output
    assert "Page — Welcome. Differing fields include title, page content. Possible section edit." in output
    assert "A differing unlocked field may be skipped" in output
    assert "Page — Schedule. Differing fields include page content. The Blueprint changed after" in output
    assert "Canvas linked a copy that no longer appears in Pilot A" in output
    assert "Found only in Pilot A" in output
    assert "Fall Blueprint (20) and Pilot B (22)" in output
    assert "Canvas did not provide a dated import or copied item links" in output
    assert calls.count(("/courses/20/pages", {"per_page": 100, "include[]": "body"})) == 1
    assert not (project / "Math section (21)").exists()


def test_comparison_stops_before_following_offsite_links_or_printing_partial_results(project, api, monkeypatch, capsys):
    replies, calls = prepare_sections(project, api, monkeypatch)
    associated = "/courses/20/blueprint_templates/default/associated_courses"
    replies[associated] = ([], 200, {"Link": '<https://outside.invalid/private>; rel="next"'})
    assert course_compare.main(["sections", "--blueprint", "20"]) == 2
    result = capsys.readouterr()
    assert "unexpected page link" in result.err and not result.out
    assert len(calls) == 2


def test_comparison_reports_canvas_read_errors_without_exposing_response_bodies(project, api, monkeypatch, capsys):
    replies, _ = prepare_sections(project, api, monkeypatch)
    path = "/courses/20/blueprint_templates/default/associated_courses"
    replies[path] = ({"errors": ["private response"]}, 401, {})
    assert course_compare.main(["sections", "--blueprint", "20"]) == 2
    result = capsys.readouterr()
    assert "HTTP 401" in result.err and "private response" not in result.err
    assert not result.out


def test_project_design_guides_are_read_from_exact_course_design_folder(monkeypatch):
    class Canvas:
        headers = {"Authorization": "Bearer test"}

        def list(self, endpoint, what):
            if endpoint.endswith("/folders"):
                return [{"id": 9, "full_name": "course files/course_design"}]
            if endpoint == "/folders/9/files":
                return [{"id": 31, "filename": "agents.md", "updated_at": "2026-12-11", "url": "signed"}]
            raise AssertionError(endpoint)

    monkeypatch.setattr("requests.get", lambda url, headers, timeout: SimpleNamespace(status_code=200, content=b"Guide"))
    result = course_compare._canvas_design_guide(Canvas(), "900001")
    assert result["status"] == "found" and result["file_id"] == 31
    assert result["content_hash"]

"""Reconciliation through canvas_sync's CLI, using a temporary course and local Git."""
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import pytest
from bs4 import BeautifulSoup

import canvas_sync as sync


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.headers = data, status, {}
        self.text = json.dumps(data)

    def json(self):
        return self.data


@pytest.fixture
def course(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "canvas_sync", sync)
    monkeypatch.setenv("CANVAS_API_TOKEN", "fake")
    monkeypatch.setenv("CANVAS_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("CANVAS_COURSE_ID", "42")
    monkeypatch.setenv("CANVAS_SYNC_NO_PROMPT", "Test course update")
    monkeypatch.setattr(sync, "CANVAS_BASE_URL", "https://example.invalid")
    monkeypatch.setattr(sync, "CANVAS_COURSE_ID", "42")
    monkeypatch.setattr(sync, "_course_guard", lambda *args, **kwargs: None)
    pages = {name: f"<p>Original {name}</p>" for name in ("alpha", "beta", "gamma", "delta")}
    page_ids = {name: number for number, name in enumerate(pages, 1)}
    writes = []
    refused = set()

    def canvas(method, url, **kwargs):
        path = urlsplit(url).path.removeprefix("/api/v1")
        if method != "GET":
            writes.append(path)
            if "/pages/" in path:
                pages[path.rsplit("/", 1)[1]] = kwargs["json"]["wiki_page"]["body"]
                return Response({})
            pytest.fail(f"Unexpected Canvas write {method} {path}")
        if path in refused:
            return Response({"errors": []}, 401)
        if path == "/courses/42":
            return Response({"id": 42, "name": "Test course", "syllabus_body": "<p>Syllabus</p>"})
        if path == "/courses/42/modules":
            items = [{"id": page_ids.setdefault(name, len(page_ids) + 1), "content_id": page_ids[name], "type": "Page",
                      "page_url": name, "title": name}
                     for name in pages]
            return Response([{"id": 7, "name": "Week 1", "items": items}])
        if "/pages/" in path:
            return Response({"body": pages[path.rsplit("/", 1)[1]]})
        if path.endswith(("/front_page", "/late_policy")):
            return Response({}, 404)
        return Response([])

    monkeypatch.setattr(sync, "_http", canvas)
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test Instructor")
    git("config", "user.email", "test@example.invalid")
    Path(".gitignore").write_text(".canvas/\n", encoding="utf-8")
    assert sync.main(["--pull"]) is None
    git("add", "--", "course", "course_src", ".gitignore")
    git("commit", "-qm", "First Canvas refresh")
    return pages, writes, refused


def page(name):
    return Path(f"course/week-1/{name}.html")


def forget_canvas_baseline(path):
    index = sync._load_index()
    index["files"][str(path)].pop("canvas_hash")
    index["mirror_hashes"].pop(str(path))
    sync._save_index(index)


def test_require_match_is_read_only_and_reports_a_mirror_difference(course):
    pages, writes, _ = course
    assert sync.main(["--reconcile", "--require-match"]) == 0
    original = page("alpha").read_bytes()
    pages["alpha"] = "<p>Canvas-only change</p>"
    assert sync.main(["--reconcile", "--require-match"]) == 2
    assert page("alpha").read_bytes() == original
    assert not writes


def test_classification_conflict_report_and_separate_canvas_commit(course, capsys):
    pages, writes, _ = course
    pages["alpha"] = "<p>Edited in Canvas</p>"
    page("beta").write_text("<p>Local only</p>", encoding="utf-8")
    page("gamma").write_text("<p>Local gamma</p>", encoding="utf-8")
    pages["gamma"] = "<p>Canvas gamma</p>"
    git("add", "--", str(page("beta")))
    capsys.readouterr()

    assert sync.main(["--reconcile"]) == 0
    out = capsys.readouterr().out
    assert f"Changed in Canvas only (1)\n  {page('alpha')}" in out
    assert f"Changed locally only (1)\n  {page('beta')}" in out
    assert f"Changed in both (1)\n  {page('gamma')}" in out
    assert "Unchanged (" in out and str(page("delta")) in out
    report = Path(".canvas/reconciliation.html").read_text(encoding="utf-8")
    assert "Local copy" in report and "Canvas copy" in report
    text = BeautifulSoup(report, "html.parser").get_text().replace("\xa0", " ")
    assert "Local gamma" in text and "Canvas gamma" in text
    assert page("alpha").read_text(encoding="utf-8") != pages["alpha"]

    assert sync.main(["--reconcile", "--refresh-local"]) == 0
    assert page("alpha").read_text(encoding="utf-8") == pages["alpha"]
    assert page("gamma").read_text(encoding="utf-8") == "<p>Local gamma</p>"
    assert git("log", "-1", "--format=%s").startswith("Changes made in Canvas, pulled ")
    assert set(git("show", "--format=", "--name-only", "HEAD").splitlines()) == {
        str(page("alpha")), "course_src/week-1/alpha.md",
    }
    assert git("diff", "--cached", "--name-only") == str(page("beta"))
    assert not writes


@pytest.mark.parametrize("flag", ["--update", "--push"])
def test_update_runs_reconciliation_before_any_canvas_write(course, flag):
    pages, writes, _ = course
    pages["alpha"] = "<p>Canvas only</p>"
    pages["gamma"] = "<p>Canvas gamma</p>"
    page("gamma").write_text("<p>Keep this local version</p>", encoding="utf-8")

    assert sync.main([flag]) == 2
    assert page("alpha").read_text(encoding="utf-8") == pages["alpha"]
    assert not writes
    assert sync.main([flag, "--overwrite", str(page("gamma"))]) is None
    assert writes == ["/courses/42/pages/gamma"]
    assert pages["gamma"] == "<p>Keep this local version</p>"


@pytest.mark.parametrize("target", ["course/week-1/beta.html", "week-1"])
@pytest.mark.parametrize("unknown", [False, True])
def test_scoped_update_reports_unrelated_conflicts_without_blocking(course, monkeypatch, capsys, target, unknown):
    pages, writes, _ = course
    original_http = sync._http

    def two_modules(method, url, **kwargs):
        response = original_http(method, url, **kwargs)
        if method == "GET" and url.endswith("/modules"):
            first = response.data[0]["items"]
            second = [item for item in first if item["page_url"] == "gamma"]
            response.data[0]["items"] = [item for item in first if item not in second]
            response.data.append({"id": 8, "name": "Week 2", "items": second})
        return response

    monkeypatch.setattr(sync, "_http", two_modules)
    assert sync.main(["--pull"]) is None
    gamma = Path("course/week-2/gamma.html")
    gamma.write_text("<p>Local version of gamma</p>", encoding="utf-8")
    pages["gamma"] = "<p>Canvas version of gamma</p>"
    if unknown:
        forget_canvas_baseline(gamma)
    page("beta").write_text("<p>Send only beta</p>", encoding="utf-8")
    capsys.readouterr()

    assert sync.main(["--update", target]) is None
    expected = "Needs review" if unknown else "Changed in both"
    assert f"{expected} (1)\n  {gamma}" in capsys.readouterr().out
    assert gamma.read_text(encoding="utf-8") == "<p>Local version of gamma</p>"
    assert writes == ["/courses/42/pages/beta"]


@pytest.mark.parametrize("unknown", [False, True])
def test_scoped_update_still_refuses_a_conflict_on_its_target(course, unknown):
    pages, writes, _ = course
    page("alpha").write_text("<p>Local draft</p>", encoding="utf-8")
    pages["alpha"] = "<p>Canvas edit</p>"
    if unknown:
        forget_canvas_baseline(page("alpha"))

    assert sync.main(["--update", str(page("alpha"))]) == 2
    assert not writes


def test_scoped_update_still_refuses_a_conflict_on_a_linked_copy(course, monkeypatch, capsys):
    _, writes, _ = course
    original_http = sync._http

    def linked_page(method, url, **kwargs):
        response = original_http(method, url, **kwargs)
        if method == "GET" and url.endswith("/modules"):
            response.data.append({"id": 8, "name": "Week 2", "items": [
                {"id": 20, "content_id": 1, "type": "Page", "page_url": "alpha", "title": "alpha"},
            ]})
        return response

    monkeypatch.setattr(sync, "_http", linked_page)
    assert sync.main(["--pull"]) is None
    alias = Path("course/week-2/alpha.html")
    alias.write_text("<p>Unresolved linked draft</p>", encoding="utf-8")
    forget_canvas_baseline(alias)
    page("alpha").write_text("<p>Targeted local draft</p>", encoding="utf-8")
    capsys.readouterr()

    assert sync.main(["--update", str(page("alpha"))]) == 2
    assert f"Needs a decision before this update: {alias}" in capsys.readouterr().out
    assert not writes


def test_reviewed_missing_baseline_can_send_an_unchanged_local_file(course, capsys):
    pages, writes, _ = course
    original = page("alpha").read_text(encoding="utf-8")
    pages["alpha"] = "<p>Different Canvas copy</p>"
    forget_canvas_baseline(page("alpha"))

    assert sync.main(["--reconcile"]) == 0
    assert f"Needs review (1)\n  {page('alpha')}" in capsys.readouterr().out
    assert sync.main(["--update"]) == 2
    assert not writes
    assert sync.main(["--update", str(page("alpha")), "--overwrite", str(page("alpha"))]) is None
    assert writes == ["/courses/42/pages/alpha"]
    assert pages["alpha"] == original
    assert sync._load_index()["files"][str(page("alpha"))]["canvas_hash"] == sync._text_hash(original)


def test_missing_baseline_for_read_only_metadata_explains_refusal(course, monkeypatch, capsys):
    _, writes, _ = course
    path = Path("course/week-1/_module.json")
    module = json.loads(path.read_text(encoding="utf-8"))
    module["position"] = 2
    path.write_text(json.dumps(module), encoding="utf-8")
    index = sync._load_index()
    index["mirror_hashes"].pop(str(path))
    sync._save_index(index)
    original_http = sync._http

    def moved_module(method, url, **kwargs):
        response = original_http(method, url, **kwargs)
        if method == "GET" and url.endswith("/modules"):
            response.data[0]["position"] = 3
        return response

    monkeypatch.setattr(sync, "_http", moved_module)
    assert sync.main(["--reconcile"]) == 0
    assert sync.main(["--update", str(path), "--overwrite", str(path)]) == 2
    assert "cannot send it to Canvas" in capsys.readouterr().out
    assert not writes


@pytest.mark.parametrize("unknown", [False, True])
def test_an_explicit_canvas_choice_refreshes_only_the_named_conflict(course, unknown):
    pages, writes, _ = course
    for name in ("alpha", "beta"):
        page(name).write_text(f"<p>Local {name}</p>", encoding="utf-8")
        pages[name] = f"<p>Canvas {name}</p>"
    if unknown:
        forget_canvas_baseline(page("alpha"))

    assert sync.main(["--reconcile"]) == 0
    assert sync.main(["--reconcile", "--refresh-local", "--accept-canvas", str(page("alpha"))]) == 0
    assert page("alpha").read_text(encoding="utf-8") == pages["alpha"]
    assert page("beta").read_text(encoding="utf-8") == "<p>Local beta</p>"
    assert not writes


def test_canvas_choice_must_match_the_reviewed_version(course):
    pages, writes, _ = course
    page("alpha").write_text("<p>Local draft</p>", encoding="utf-8")
    pages["alpha"] = "<p>First edit in Canvas</p>"
    assert sync.main(["--reconcile"]) == 0
    pages["alpha"] = "<p>Another edit in Canvas</p>"

    assert sync.main(["--reconcile", "--refresh-local", "--accept-canvas", str(page("alpha"))]) == 2
    assert page("alpha").read_text(encoding="utf-8") == "<p>Local draft</p>"
    assert not writes


def test_canvas_is_checked_again_before_overwriting_a_conflict(course, monkeypatch, capsys):
    pages, writes, _ = course
    page("alpha").write_text("<p>Local draft</p>", encoding="utf-8")
    pages["alpha"] = "<p>Reviewed edit in Canvas</p>"
    assert sync.main(["--reconcile"]) == 0
    original_push = sync.cmd_push

    def changed_since_reconciliation(*args, **kwargs):
        pages["alpha"] = "<p>Another edit in Canvas</p>"
        return original_push(*args, **kwargs)

    monkeypatch.setattr(sync, "cmd_push", changed_since_reconciliation)
    sync.main(["--update", "--overwrite", str(page("alpha"))])
    assert "Canvas no longer matches the reviewed copy" in capsys.readouterr().out
    assert not writes


def test_a_canvas_addition_and_removal_update_the_mirror_and_git(course):
    pages, writes, _ = course
    del pages["alpha"]
    pages["epsilon"] = "<p>New in Canvas</p>"

    assert sync.main(["--reconcile", "--refresh-local"]) == 0
    assert not page("alpha").exists()
    assert not Path("course_src/week-1/alpha.md").exists()
    assert page("epsilon").read_text(encoding="utf-8") == pages["epsilon"]
    index = sync._load_index()
    assert str(page("epsilon")) in index["files"] and str(page("alpha")) not in index["files"]
    assert git("status", "--porcelain") == ""
    assert not writes


def test_a_failed_local_commit_restores_files_and_preserves_unrelated_staging(course):
    pages, writes, _ = course
    original = page("alpha").read_bytes()
    before = sync.INDEX_PATH.read_bytes()
    pages["alpha"] = "<p>Canvas edit</p>"
    page("beta").write_text("<p>Unrelated local edit</p>", encoding="utf-8")
    git("add", "--", str(page("beta")))
    hook = Path(".git/hooks/pre-commit")
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    assert sync.main(["--reconcile", "--refresh-local"]) == 2
    assert page("alpha").read_bytes() == original
    assert sync.INDEX_PATH.read_bytes() == before
    assert git("diff", "--cached", "--name-only") == str(page("beta"))
    assert not writes


def test_different_local_versions_of_one_linked_page_cannot_both_be_sent(course, monkeypatch, capsys):
    _, writes, _ = course
    original_http = sync._http

    def canvas(method, url, **kwargs):
        response = original_http(method, url, **kwargs)
        if method == "GET" and url.endswith("/modules"):
            response.data.append({"id": 8, "name": "Week 2", "items": [
                {"id": 20, "content_id": 1, "type": "Page", "page_url": "alpha", "title": "alpha"},
            ]})
        return response

    monkeypatch.setattr(sync, "_http", canvas)
    assert sync.main(["--pull"]) is None
    page("alpha").write_text("<p>Edit from week 1</p>", encoding="utf-8")
    Path("course/week-2/alpha.html").write_text("<p>Edit from week 2</p>", encoding="utf-8")

    assert sync.main(["--update"]) == 2
    assert "different versions of the same Canvas item" in capsys.readouterr().out
    assert not writes


def test_a_canvas_failure_does_not_look_like_a_deletion(course, capsys):
    _, writes, refused = course
    refused.add("/courses/42/modules")
    head = git("rev-parse", "HEAD")
    assert sync.main(["--update"]) == 2
    assert "HTTP 401" in capsys.readouterr().out
    assert page("alpha").exists()
    assert git("rev-parse", "HEAD") == head
    assert not writes


def test_a_markdown_draft_conflicts_with_a_canvas_edit(course, capsys):
    pages, _, _ = course
    draft = Path("course_src/week-1/alpha.md")
    original = page("alpha").read_text(encoding="utf-8")
    draft.write_text("An unbuilt Markdown draft", encoding="utf-8")
    pages["alpha"] = "<p>Canvas change</p>"

    assert sync.main(["--reconcile", "--refresh-local"]) == 0
    assert f"Changed in both (1)\n  {page('alpha')}" in capsys.readouterr().out
    assert draft.read_text(encoding="utf-8") == "An unbuilt Markdown draft"
    assert page("alpha").read_text(encoding="utf-8") == original

"""Run the multi-course entry point with real local Git and simulated Canvas."""
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import requests

import multi_course_change as batch


OLD = "<strong>Old policy.</strong>"
NEW = "<strong>New policy.</strong>"
TITLE = "Course Policy"
LOCATIONS = {"41": "course/start/policy.html", "42": "course/policies/orientation.html", "43": "course/first/policy.html"}


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, text=True, capture_output=True).stdout.strip()


class Canvas:
    address = "https://example.invalid"
    headers = {"Authorization": "Bearer fake"}

    def __init__(self):
        self.details = {identifier: {"id": int(identifier), "name": f"Course {identifier}",
                                     "total_students": 0, "blueprint": False, "workflow_state": "available"}
                        for identifier in LOCATIONS}
        self.items = {identifier: {"page_id": int(identifier) + 100, "title": TITLE,
                                   "body": f"<p>Intro {identifier} {OLD} Tail {identifier}</p>", "published": True}
                      for identifier in LOCATIONS}
        self.children = {}
        self.writes = []
        self.drop = None
        self.read_failure = False
        self.land_before_drop = False
        self.refuse = None
        self.lookups = []
        self.native_checks = []

    def get(self, path, _what, *, params=None):
        parts = path.split("/")
        identifier = parts[2]
        self.lookups.append(path)
        if len(parts) == 3:
            return self.details[identifier].copy()
        if parts[3] == "pages":
            assert parts[-1] == f"page_id:{self.items[identifier]['page_id']}"
        if self.read_failure and identifier == self.drop and self.writes:
            raise ValueError(f"Canvas did not answer the check for course {identifier}.")
        return self.items[identifier].copy()

    def list(self, path, _what, *, params=None):
        parts = path.split("/")
        identifier = parts[2]
        if parts[-1] == "blueprint_subscriptions":
            return [{"blueprint_course": {"name": "Semester Blueprint", "id": 90}}]
        if parts[-1] == "associated_courses":
            return [{"id": 92, "name": "Section A"}]
        assert parts[-1] in {"pages", "assignments", "discussion_topics"}
        return [self.items[identifier].copy()]

    def safety(self, _address, _headers, identifier):
        if identifier in self.children:
            return batch.guard.BLUEPRINT_CHILD, [], f"Course {identifier}"
        if self.details[identifier]["total_students"]:
            return batch.guard.ENROLLED, ["Students enrolled"], f"Course {identifier}"
        return batch.guard.SAFE, [], f"Course {identifier}"

    def put(self, url, **kwargs):
        parts = urlsplit(url).path.split("/")
        identifier, resource = parts[4:6]
        if resource == "pages":
            assert parts[-1] == f"page_id:{self.items[identifier]['page_id']}"
        assert os.environ["CANVAS_COURSE_ID"] == identifier
        assert os.environ.get("CB_COURSE_SWITCH") is None
        assert Path.cwd().name == f"Course {identifier}"
        assert kwargs["headers"] == self.headers and kwargs["allow_redirects"] is False
        shape = {"pages": ("wiki_page", "body"), "assignments": ("assignment", "description"),
                 "discussion_topics": (None, "message")}
        envelope, key = shape[resource]
        payload = kwargs["json"]
        if envelope:
            assert list(payload) == [envelope]
            payload = payload[envelope]
        assert list(payload) == [key]
        self.writes.append((identifier, payload[key]))
        if identifier == self.refuse:
            return SimpleNamespace(status_code=403)
        if identifier != self.drop or self.land_before_drop:
            self.items[identifier][key] = payload[key]
        if identifier == self.drop:
            raise requests.exceptions.ReadTimeout("Simulated lost response")
        return SimpleNamespace(status_code=200)


def add_course(home, identifier, item, path, kind="Page"):
    folder = home / f"Course {identifier}"
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test operator")
    git(folder, "config", "user.email", "test@example.invalid")
    file = folder / path
    file.parent.mkdir(parents=True)
    body = batch._serialized(kind, item)
    file.write_text(body, encoding="utf-8")
    record = {"type": kind, "canvas_id": item.get("page_id") or item["id"], "title": TITLE,
              "hash": batch._hash(file.read_bytes()), "canvas_hash": batch._hash(body.encode())}
    if kind == "Page":
        record["page_url"] = f"policy-{identifier}"
    index = {"course_id": identifier, "base_url": Canvas.address, "files": {path: record},
             "mirror_hashes": {path: record["hash"]}, "modules": []}
    (folder / ".canvas").mkdir()
    (folder / ".canvas/index.json").write_text(json.dumps(index), encoding="utf-8")
    (folder / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
    (folder / ".gitignore").write_text(".canvas/\n.env\n", encoding="utf-8")
    git(folder, "add", "--all")
    git(folder, "commit", "-qm", "Initial course copy")
    return folder


@pytest.fixture
def setup(tmp_path, monkeypatch):
    canvas = Canvas()
    folders = {identifier: add_course(tmp_path, identifier, item, LOCATIONS[identifier])
               for identifier, item in canvas.items.items()}
    old, new, log = (tmp_path / name for name in ("old.html", "new.html", "result.json"))
    old.write_text(OLD, encoding="utf-8")
    new.write_text(NEW, encoding="utf-8")
    monkeypatch.setattr(batch, "_CanvasRead", lambda: canvas)
    monkeypatch.setattr(batch.guard, "check_course_safety", canvas.safety)
    monkeypatch.setattr(batch.sync.requests, "put", canvas.put)
    enforce = batch.guard.enforce

    def checked(*args, **kwargs):
        canvas.native_checks.append((args[2], os.environ.get("CANVAS_COURSE_ID"), kwargs["allow_override"]))
        return enforce(*args, **kwargs)

    monkeypatch.setattr(batch.guard, "enforce", checked)
    monkeypatch.setenv("CB_COURSE_SWITCH", "someone-else")
    args = ["--title", TITLE, "--old-file", str(old), "--new-file", str(new),
            "--requested-by", "Instructor", "--reason", "Update the course policy", "--log", str(log)]
    return canvas, folders, log, args


def select(folders, *identifiers):
    return [value for identifier in identifiers for value in ("--course", str(folders[identifier]))]


def preview(args, capsys):
    assert batch.main(args) == 0
    output = capsys.readouterr().out
    code, = [line.removeprefix("Confirmation code: ") for line in output.splitlines()
             if line.startswith("Confirmation code: ")]
    return output, code


def results(log):
    return {row["id"]: row["status"] for row in json.loads(log.read_text(encoding="utf-8"))["courses"]}


def test_exact_preview_and_native_guard_update_only_approved_course_bodies(setup, capsys):
    canvas, folders, log, args = setup
    canvas.children["43"] = True
    canvas.details["42"]["total_students"] = 20
    args += select(folders, "41", "42", "43") + ["--allow-enrolled", "42"]
    output, code = preview(args, capsys)
    assert OLD in output and NEW in output
    assert all(f"Course {identifier} ({identifier})" in output for identifier in folders)
    assert "Semester Blueprint (90)" in output
    assert not canvas.writes and not canvas.native_checks and not log.exists()
    assert batch.main([*args, "--apply", "--confirm", code]) == 0
    assert canvas.native_checks == [("41", "41", False), ("42", "42", True)]
    assert canvas.writes == [
        ("41", f"<p>Intro 41 {NEW} Tail 41</p>"), ("42", f"<p>Intro 42 {NEW} Tail 42</p>"),
    ]
    assert results(log) == {"41": "done", "42": "done", "43": "not done"}
    assert os.environ["CB_COURSE_SWITCH"] == "someone-else"
    for identifier in ("41", "42"):
        folder = folders[identifier]
        assert git(folder, "log", "-1", "--format=%s").startswith("Prepare batch content change")
        assert NEW in (folder / LOCATIONS[identifier]).read_text(encoding="utf-8")
        assert "Updated the content of Course Policy" in (folder / "CHANGES.md").read_text(encoding="utf-8")
        index = json.loads((folder / ".canvas/index.json").read_text(encoding="utf-8"))
        assert index["files"][LOCATIONS[identifier]]["canvas_hash"] == batch._hash(canvas.items[identifier]["body"].encode())
    assert OLD in (folders["43"] / LOCATIONS["43"]).read_text(encoding="utf-8")


def test_confirmation_becomes_invalid_if_any_course_changes(setup, capsys):
    canvas, folders, log, args = setup
    args += select(folders, "41", "42")
    _, code = preview(args, capsys)
    canvas.items["42"]["body"] += "<p>Canvas edit</p>"
    assert batch.main([*args, "--apply", "--confirm", code]) == 2
    assert "no longer matches" in capsys.readouterr().err
    assert not canvas.writes and not log.exists()


def test_a_new_blueprint_association_requires_a_new_preview(setup, capsys):
    canvas, folders, log, args = setup
    args += select(folders, "41", "42")
    _, code = preview(args, capsys)
    canvas.children["42"] = True
    assert batch.main([*args, "--apply", "--confirm", code]) == 2
    captured = capsys.readouterr()
    assert "Semester Blueprint (90)" in captured.out
    assert "no longer matches" in captured.err and not canvas.writes and not log.exists()


def test_linked_local_page_and_authoring_draft_are_committed_together(setup, capsys):
    canvas, folders, _, args = setup
    folder = folders["41"]
    file = folder / LOCATIONS["41"]
    local_text = file.read_text(encoding="utf-8").replace("Intro 41", "Local formatting 41")
    file.write_text(local_text, encoding="utf-8")
    index_path = folder / ".canvas/index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    entry = index["files"][LOCATIONS["41"]]
    entry["hash"] = batch._hash(file.read_bytes())
    index["mirror_hashes"][LOCATIONS["41"]] = entry["hash"]
    mirror = "course/homepage.html"
    (folder / mirror).write_text(local_text, encoding="utf-8")
    index["homepage"] = {**entry, "filepath": mirror}
    source = "course_src/start/policy.md"
    entry["markdown_path"] = source
    (folder / source).parent.mkdir(parents=True)
    draft = batch.sync._html_to_md(local_text, title=TITLE, canvas_id=141, page_url="policy-41")
    (folder / source).write_text(draft, encoding="utf-8")
    index["mirror_hashes"][source] = batch._hash(draft.encode())
    index_path.write_text(json.dumps(index), encoding="utf-8")
    git(folder, "add", "--all")
    git(folder, "commit", "-qm", "Record linked copies")
    args += select(folders, "41")
    output, code = preview(args, capsys)
    assert mirror in output and source in output
    assert batch.main([*args, "--apply", "--confirm", code]) == 0
    assert canvas.items["41"]["body"] == f"<p>Intro 41 {NEW} Tail 41</p>"
    assert (folder / mirror).read_text(encoding="utf-8") == f"<p>Local formatting 41 {NEW} Tail 41</p>"
    assert "**New policy.**" in (folder / source).read_text(encoding="utf-8")
    assert set(git(folder, "show", "--format=", "--name-only", "HEAD").splitlines()) == {
        LOCATIONS["41"], mirror, source,
    }


@pytest.mark.parametrize("delivered", [False, True])
def test_lost_reply_reads_back_before_stopping_without_replaying(setup, capsys, delivered):
    canvas, folders, log, args = setup
    args += select(folders, "41", "42", "43")
    canvas.drop, canvas.land_before_drop = "42", delivered
    _, code = preview(args, capsys)
    assert batch.main([*args, "--apply", "--confirm", code]) == 2
    assert [target for target, _ in canvas.writes] == ["41", "42"]
    assert results(log) == {"41": "done", "42": "done" if delivered else "not done", "43": "not done"}
    assert "batch stopped" in capsys.readouterr().out
    assert (NEW if delivered else OLD) in (folders["42"] / LOCATIONS["42"]).read_text(encoding="utf-8")
    assert batch.main([*args, "--apply", "--confirm", code]) == 2
    assert len(canvas.writes) == 2


def test_read_back_is_read_only_for_an_uncertain_result(setup, capsys):
    canvas, folders, log, args = setup
    args += select(folders, "41", "42")
    canvas.drop, canvas.land_before_drop, canvas.read_failure = "41", True, True
    _, code = preview(args, capsys)
    assert batch.main([*args, "--apply", "--confirm", code]) == 2
    assert results(log) == {"41": "unsure", "42": "not done"}
    assert len(canvas.writes) == 1
    canvas.read_failure = False
    canvas.items["41"]["published"] = False
    assert batch.main(["--read-back", "--log", str(log)]) == 2
    assert results(log) == {"41": "unsure", "42": "not done"}
    canvas.items["41"]["published"] = True
    assert batch.main(["--read-back", "--log", str(log)]) == 0
    assert results(log) == {"41": "done", "42": "not done"}
    assert len(canvas.writes) == 1


def test_course_cap_and_protected_inputs_stop_before_canvas(tmp_path, setup, capsys):
    canvas, folders, _, args = setup
    for identifier in range(50, 58):
        path = tmp_path / str(identifier)
        path.mkdir()
        (path / ".env").write_text(f"CANVAS_COURSE_ID={identifier}\n", encoding="utf-8")
        folders[str(identifier)] = path
    assert batch.main([*args, *select(folders, *folders)]) == 2
    assert "10 course folders" in capsys.readouterr().err
    assert not canvas.lookups
    assert len(batch._scope(list(folders.values()), 11, [])) == 11
    args[args.index("--old-file") + 1] = str(folders["41"] / ".env")
    assert batch.main([*args, *select(folders, "41")]) == 2
    assert "regular course-content files" in capsys.readouterr().err
    assert not canvas.lookups


@pytest.mark.parametrize(("kind", "key"), [("Assignment", "description"), ("Discussion", "message")])
def test_assignment_and_discussion_send_only_the_body(tmp_path, setup, capsys, kind, key):
    canvas, _, log, args = setup
    identifier = "52"
    item = {"id": 555, "title": TITLE, "name": TITLE, key: f"<p>{OLD}</p>",
            "points_possible": 15, "grading_type": "points", "published": True}
    folder = add_course(tmp_path, identifier, item, "course/content/policy.json", kind=kind)
    canvas.items[identifier] = item
    canvas.details[identifier] = {"id": 52, "name": "Course 52", "total_students": 0,
                                  "blueprint": False, "workflow_state": "available"}
    args += ["--course", str(folder), "--kind", kind]
    _, code = preview(args, capsys)
    assert batch.main([*args, "--apply", "--confirm", code]) == 0
    assert results(log) == {"52": "done"}
    assert item[key] == f"<p>{NEW}</p>"
    assert item["points_possible"] == 15 and item["published"] is True

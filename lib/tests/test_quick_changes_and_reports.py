"""Step 5 through the course command entry points and a local Git history."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from subprocess import run
from types import SimpleNamespace

import pytest

import course_change_report
import project_setup
import quick_changes
from _course_change_log import Note, notes
from _project_layout import write_status


def git(*args, stamp="2024-01-01T12:00:00+00:00"):
    env = dict(os.environ, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
    return run(["git", *args], env=env, capture_output=True, text=True, check=True).stdout.strip()


def commit(path, text, subject, day):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git("add", "--", str(path))
    git("commit", "-qm", subject, stamp=f"2024-01-{day:02d}T12:00:00+00:00")


@pytest.fixture
def course(tmp_path, monkeypatch):
    folder = tmp_path / "Quick Changes" / "Math (42)"
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test Author")
    git("config", "user.email", "test@example.invalid")
    Path(".env").write_text("CANVAS_COURSE_ID=42\n", encoding="utf-8")
    write_status(folder, title="Math", courses=[{"id": 42, "name": "Math", "role": "section", "term": "Fall"}],
                 version="2.28.0", updated="2024-01-01", quick=True)
    commit("course/week-1/welcome.html", "Starts here", "Initial pull from Canvas, 2024-01-01", 1)
    return folder


@pytest.fixture
def canvas_reads(monkeypatch):
    address = "https://example.invalid"
    monkeypatch.setattr(project_setup, "_global_values",
                        lambda: ({"CANVAS_BASE_URL": address, "CANVAS_API_TOKEN": "fake"}, []))
    data = {"/courses/42": {"id": 42, "name": "Math", "course_code": "MATH", "term": {"name": "Fall"},
                            "blueprint": False, "total_students": 12, "workflow_state": "available"},
            "/courses/42/blueprint_subscriptions": []}
    reads = []

    def request(method, url, **kwargs):
        assert method == "GET"
        endpoint = url.removeprefix(f"{address}/api/v1")
        reads.append((endpoint, kwargs["params"]))
        return SimpleNamespace(status_code=200, json=lambda: data[endpoint])

    monkeypatch.setattr(project_setup._canvas_retry, "request", request)
    return address, reads, data


def test_blueprint_child_redirects_before_loading_mirror(course, canvas_reads, capsys):
    _, _, data = canvas_reads
    data["/courses/42/blueprint_subscriptions"] = [{"blueprint_course": {"name": "Fall Math Blueprint"}}]
    assert quick_changes.main(["check", "--item", "course/week-1/welcome.html"]) == 2
    assert "Blueprint child" in capsys.readouterr().out
    assert not (course / ".canvas").exists()
    assert quick_changes.main(["check"]) == 2
    assert "Fall Math Blueprint" in capsys.readouterr().out


def test_check_warns_on_a_past_differentiated_due_date(course, canvas_reads, capsys):
    address, reads, data = canvas_reads
    index = {"course_id": "42", "base_url": address, "files": {
        "course/week-1/quiz.json": {"type": "Quiz", "canvas_id": 7, "title": "Week 1 Quiz"},
        "course/week-1/practice.json": {"type": "Assignment", "canvas_id": 9, "title": "Practice"},
    }}
    Path(".canvas").mkdir()
    Path(".canvas/index.json").write_text(json.dumps(index), encoding="utf-8")
    data["/courses/42/quizzes/7"] = {"id": 7, "assignment_id": 8, "due_at": "2099-01-02T12:00:00Z"}
    data["/courses/42/assignments/8"] = {
        "id": 8, "due_at": "2099-01-02T12:00:00Z",
        "all_dates": [{"due_at": "2024-01-02T12:00:00Z", "title": "Private override label"}],
    }
    assert quick_changes.main(["check", "--item", "course/week-1/quiz.json"]) == 0
    output = capsys.readouterr().out
    assert "Week 1 Quiz had a due date" in output and "Master only" in output
    assert "Private override label" not in output
    assert reads[2:] == [("/courses/42/quizzes/7", None),
                         ("/courses/42/assignments/8", {"all_dates": "true"})]
    reads.clear()
    assert quick_changes.main(["check", "--item", "course/week-1/unrelated.json"]) == 2
    assert [endpoint for endpoint, _ in reads] == ["/courses/42", "/courses/42/blueprint_subscriptions"]


def test_record_preserves_existing_notes_and_needs_all_fields(course, monkeypatch, capsys):
    def lookup(_):
        pytest.fail("Recording a local change must not call Canvas.")

    monkeypatch.setattr(quick_changes, "_lookup_courses", lookup)
    log = course / "CHANGES.md"
    log.write_text("# Previous notes\n", encoding="utf-8")
    command = ["record", "--requested-by", "Course lead", "--what", "Clarified the example",
               "--why", "Match the current lesson"]
    assert quick_changes.main([*command[:-1], "  "]) == 2
    assert log.read_text(encoding="utf-8") == "# Previous notes\n"
    assert quick_changes.main(command) == 0
    assert "Recorded the verified change" in capsys.readouterr().out
    record, = notes(log.read_text(encoding="utf-8"), "42")
    assert (record.requester, record.change, record.reason) == (
        "Course lead", "Clarified the example", "Match the current lesson",
    )


@pytest.fixture
def reporting(course):
    git("tag", "pilot-start")
    commit("course/week-1/welcome.html", "Clarified example", "Private history subject", 2)
    commit("course/week-2/_module.json", "{}", "Changes made in Canvas, pulled 2024-01-03", 3)
    commit("grading/.hidden", "unused", "Private path", 4)
    log = course / "CHANGES.md"
    note_time = datetime(2024, 1, 2, 12, tzinfo=timezone.utc)
    log.write_text("\n\n".join([
        Note(note_time, "42", "Course lead", "Clarified the example", "Match the current lesson").markdown(),
        Note(note_time, "51", "Course lead", "Another course’s work", "Different project").markdown(),
    ]) + "\n", encoding="utf-8")
    Path(".canvas").mkdir()
    Path(".canvas/push_log.md").write_text(
        "## [UPDATE] Old private summary\n_2024-01-02 12:02 UTC_\n\n"
        "Private comments\n\n- course/week-1/old-page.html\n\n"
        "## [UPDATED] New private summary\n_2024-01-02T12:03:00+00:00_\n\n"
        "- course/week-3/_module.json\n\n"
        "- course/week-1/syllabus.html\n- course/syllabus.html\n\n"
        "## [UPDATE ATTEMPT] No answer\n_2024-01-03T12:00:00+00:00_\n\n"
        "- course/week-2/quiz.json\n", encoding="utf-8",
    )
    return course


def test_change_report_combines_three_sources_without_reprinting_raw_history(reporting, capsys):
    before = git("status", "--porcelain")
    assert course_change_report.main([]) == 0
    output = capsys.readouterr().out
    assert "Change report for Math" in output
    assert "Made the first local copy" in output
    assert "Clarified the example\n  - Reason given — Match the current lesson" in output
    assert "Revised locally — course pages" in output
    assert "Updated in Canvas — course pages, syllabus." in output
    assert "Canvas update activity without a confirmed outcome — course item details" in output
    assert "Refreshed from Canvas — module structure" in output
    for private in ("Private", "pilot-start", "Course lead", "Another course", ".html", "grading"):
        assert private not in output
    assert git("status", "--porcelain") == before


def test_change_report_date_range_milestone_and_prior_cutoff(reporting, capsys):
    local_day = datetime(2024, 1, 2, 12, tzinfo=timezone.utc).astimezone().date().isoformat()
    assert course_change_report.main(["--from", local_day, "--through", local_day]) == 0
    first = capsys.readouterr().out
    assert "Updated in Canvas" in first
    assert "Made the first local copy" not in first and "module structure" not in first
    cutoff = first.split("Next report starts at ")[1].strip().removesuffix(".")
    assert course_change_report.main(["--since-last-report", cutoff]) == 0
    next_report = capsys.readouterr().out
    assert "Refreshed from Canvas — module structure" in next_report and "Updated in Canvas" not in next_report
    assert course_change_report.main(["--since-tag", "pilot-start"]) == 0
    tag_report = capsys.readouterr().out
    assert "Since pilot-start" in tag_report and "Made the first local copy" not in tag_report
    assert "Updated in Canvas" in tag_report and "Clarified the example" in tag_report

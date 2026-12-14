from pathlib import Path
import hashlib
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from course_design_guide import (_guide_data, allowed_base_rules_url, check_html,
                                commit_refreshed_guide, fetch_canvas_guide, guide_notice)
from course_design_check import main as design_check_main
import canvas_sync


def test_block_rules_and_accessibility_findings():
    result = check_html('<h2>title</h2><h4>skip</h4><script></script><img src="x"><table><tr><th>H</th></tr></table><p class="dp-header" onclick="run()">x</p>')
    messages = [row["message"] for row in result]
    assert sum(row["level"] == "BLOCK" for row in result) == 6
    assert any("skipped" in message for message in messages)
    assert any("alt" in message for message in messages)
    assert any("scope" in message for message in messages)
    assert any("Script" in message for message in messages)
    assert any("styling class" in message for message in messages)


def test_contrast_and_guide_palette_warns():
    guide = "| Token | Color |\n| primary | #000000 |"
    result = check_html('<p style="color: #777777">Low contrast</p>', guide)
    assert any(x["level"] == "BLOCK" and "contrast" in x["message"] for x in result)
    assert any(x["level"] == "WARN" and "outside" in x["message"] for x in result)


def test_structured_guide_data_and_base_link_allowlist():
    text = '''<!-- course-design-guide -->\n```yaml\npalette:\n  primary: "#123456"\nheading_styles:\n  h2: "color: #123456"\ncontent_width: 900px\ncomponents: [Table]\nhuman_judgments: ["side by side"]\nreminders: ["Never change due dates"]\n```'''
    palette, components, width, human, headings, reminders = _guide_data(text)
    assert palette == {"#123456"}
    assert components == ["Table"] and width == "900px"
    assert human == ["side by side"] and headings == {"h2": "color: #123456"}
    assert reminders == ["Never change due dates"]
    assert allowed_base_rules_url("https://content.byui.edu/path/BYUI-BASE-AGENTS.md")
    assert not allowed_base_rules_url("https://example.com/base.md")
    assert not allowed_base_rules_url("http://content.byui.edu/base.md")


def test_no_guide_reports_skipped_course_specific_checks():
    result = check_html("<p>ok</p>")
    assert all(row["level"] in {"BLOCK", "WARN", "REVIEW BY EYE"} for row in result)


def test_cli_states_course_specific_checks_skipped_without_guide(tmp_path, capsys):
    assert design_check_main(["--course", str(tmp_path)]) == 0
    assert "course-specific design checks were skipped" in capsys.readouterr().out


def test_download_failure_notice_identifies_older_copy_or_missing_copy(tmp_path):
    index = tmp_path / ".canvas/index.json"
    index.parent.mkdir()
    index.write_text('{"course_design_guide": {"status": "out of date"}}', encoding="utf-8")
    (tmp_path / "course_design").mkdir()
    (tmp_path / "course_design/agents.md").write_text("old guide", encoding="utf-8")
    assert "older local copy" in guide_notice(tmp_path)
    (tmp_path / "course_design/agents.md").unlink()
    assert "cannot run" in guide_notice(tmp_path)


def test_full_refresh_records_guide_in_local_course_commit(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Course Designer"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "designer@example.invalid"], cwd=tmp_path, check=True)
    guide = tmp_path / "course_design/agents.md"
    guide.parent.mkdir()
    guide.write_text("before", encoding="utf-8")
    subprocess.run(["git", "add", "course_design/agents.md"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "Initial guide"], cwd=tmp_path, check=True)
    previous = hashlib.sha256(b"before").hexdigest()[:16]
    guide.write_text("refreshed from Canvas", encoding="utf-8")
    commit_refreshed_guide(tmp_path, ["course_design/agents.md"], {"course_design/agents.md": previous})
    message = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=tmp_path,
                             text=True, capture_output=True, check=True).stdout.strip()
    assert message == "Refresh course design guide from Canvas"
    assert not subprocess.run(["git", "status", "--porcelain"], cwd=tmp_path,
                              text=True, capture_output=True, check=True).stdout


def test_update_preview_blocks_page_before_canvas_write(tmp_path, monkeypatch, capsys):
    page = tmp_path / "page.html"
    page.write_text('<h2 style="color: #777777">Low contrast</h2>', encoding="utf-8")
    (tmp_path / "course_design").mkdir()
    (tmp_path / "course_design/agents.md").write_text("| primary | #000000 |", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(canvas_sync, "_file_hash", lambda path: "new")
    index = {"files": {str(page): {"type": "Page", "hash": "old"}}}
    assert not canvas_sync._show_design_preview(index, stop_on_block=True)
    assert "Canvas was not updated" in capsys.readouterr().out


def test_fetch_guide_uses_only_design_folder_files(tmp_path):
    class Response:
        status_code = 200
        content = b"Shared base rules"

    class Sync:
        CANVAS_COURSE_ID = "900001"
        calls = []

        @classmethod
        def _get(cls, endpoint, params=None):
            cls.calls.append(endpoint)
            if endpoint.startswith("/courses/") and endpoint.endswith("/folders"):
                return [{"id": 12, "full_name": "course files/course_design"}]
            if endpoint == "/folders/12/files":
                return [{"id": 3, "filename": "agents.md"}, {"id": 4, "filename": "other.txt"}]
            raise AssertionError(endpoint)

        @staticmethod
        def _get_file_metadata(course, file_id):
            return {"id": file_id, "filename": "agents.md", "updated_at": "2026-12-01", "url": "signed"}

        @staticmethod
        def _download_file(meta, path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("[Base rules](https://content.byui.edu/shared/BYUI-BASE-AGENTS.md)", encoding="utf-8")
            return True

        @staticmethod
        def _http(method, url, **kwargs):
            assert url.startswith("https://content.byui.edu/")
            return Response()

    result = fetch_canvas_guide(Sync, tmp_path / "course_design")
    assert result["file_id"] == 3 and result["status"] == "found"
    assert (tmp_path / "course_design/BYUI-BASE-AGENTS.md").read_bytes() == b"Shared base rules"
    assert Sync.calls == ["/courses/900001/folders", "/folders/12/files"]


def test_missing_canvas_guide_is_reported_and_continues(tmp_path, capsys):
    class Sync:
        CANVAS_COURSE_ID = "1"

        @staticmethod
        def _get(endpoint, params=None):
            return [{"id": 1, "full_name": "course files"}]

    result = fetch_canvas_guide(Sync, tmp_path / "course_design")
    assert result["status"] == "not found"
    assert "No course design guide found" in capsys.readouterr().out


def test_pull_files_skips_over_25_mib_and_records_metadata(monkeypatch, capsys):
    index = {"linked_files": {"55": {"referenced_by": ["course/page.html"]}}}
    monkeypatch.setattr(canvas_sync, "_check_env", lambda: None)
    monkeypatch.setattr(canvas_sync, "_load_index", lambda: index)
    monkeypatch.setattr(canvas_sync, "_get", lambda *args, **kwargs: [])
    monkeypatch.setattr(canvas_sync, "_get_file_metadata", lambda *args: {
        "id": 55, "filename": "lecture.mp4", "display_name": "Lecture",
        "size": 26 * 1024 * 1024, "updated_at": "2026-12-11"})
    monkeypatch.setattr(canvas_sync, "_save_index", lambda value: None)
    canvas_sync.cmd_pull_files()
    assert index["linked_files"]["55"]["skipped_large"] is True
    assert index["linked_files"]["55"]["canvas_file_id"] == 55
    assert index["linked_files"]["55"]["updated_at"] == "2026-12-11"
    assert "exceeds the configured 25.0 MB limit" in capsys.readouterr().out


def test_canvas_readback_reports_changed_html_and_rechecks_it(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    approved = "<p>Approved</p>"
    actual = '<img src="image.png"><script></script>'
    monkeypatch.setattr(canvas_sync, "_canvas_text", lambda *args: actual)
    entry = {"page_url": "example"}
    canvas_sync._record_canvas_version("Page", entry, approved_text=approved)
    output = capsys.readouterr().out
    assert "read-back differs" in output
    assert "Read-back BLOCK" in output

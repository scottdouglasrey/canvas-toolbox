from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys

import pytest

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
    result = check_html('<p style="color: #777777; background: #ffffff">Low contrast</p>', guide)
    assert any(x["level"] == "BLOCK" and "contrast" in x["message"] for x in result)
    assert any(x["level"] == "WARN" and "outside" in x["message"] for x in result)


def test_structured_guide_data_and_base_link_allowlist():
    text = '''<!-- course-design-guide -->\n```yaml\npalette:\n  primary: "#123456"\nheading_styles:\n  h2: "color: #123456"\ncontent_width: 900px\ncomponents: [Table]\nhuman_judgments: ["side by side"]\nreminders: ["Never change due dates"]\n```'''
    palette, components, width, human, headings, reminders = _guide_data(text)
    assert palette == {"#123456"}
    assert components == ["Table"] and width == "900px"
    assert human == ["side by side"] and headings == {"h2": ["color: #123456"]}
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
    page.write_text('<p style="color: #777777; background: #ffffff">Low contrast</p>', encoding="utf-8")
    (tmp_path / "course_design").mkdir()
    (tmp_path / "course_design/agents.md").write_text("| primary | #777777 |", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(canvas_sync, "_file_hash", lambda path: "new")
    index = {"files": {str(page): {"type": "Page", "hash": "old"}}}
    assert not canvas_sync._show_design_preview(index, stop_on_block=True)
    assert "Canvas was not updated" in capsys.readouterr().out


def test_every_real_course_guide_pattern_passes_its_own_guide():
    guide = (Path(__file__).parent / "fixtures/course_design_patterns_example.md").read_text(encoding="utf-8")
    patterns = re.findall(r"```html\s*(.*?)```", guide, re.S | re.I)
    assert len(patterns) == 7
    for pattern in patterns:
        html = f'<div style="max-width: 1000px; display: flow-root;">{pattern}</div>'
        findings = check_html(html, guide)
        assert not [row for row in findings if row["level"] in {"BLOCK", "WARN"}], (pattern, findings)


def test_real_guide_page_accepts_outer_content_width_and_listed_plain_h2():
    guide = (Path(__file__).parent / "fixtures/course_design_patterns_example.md").read_text(encoding="utf-8")
    patterns = re.findall(r"```html\s*(.*?)```", guide, re.S | re.I)
    html = ('<div style="display: flow-root; max-width:1000px">'
            '<h2 style="color: #2f3a4a;">Introduction</h2>' + "".join(patterns) + '</div>')
    assert not [row for row in check_html(html, guide) if row["level"] in {"WARN", "BLOCK"}]

    nested = '<main>' + html + '</main>'
    assert any(row["level"] == "WARN" and "<div>" in row["message"]
               for row in check_html(nested, guide))


def test_large_text_thresholds_and_css_min_calc_sizes():
    white = "background: #ffffff; "
    assert not any(row["level"] == "BLOCK" for row in check_html(
        f'<h1 style="{white}color: #777777">Title</h1>'
        f'<h2 style="{white}color: #777777">Title</h2>'
        f'<h3 style="{white}color: #777777">Title</h3>'
        f'<h2 style="{white}"><span style="color: #777777">Inherited large text</span></h2>'))
    for size, weight in (("18pt", "normal"), ("24px", "normal"), ("14pt", "bold"),
                         ("min(2rem, calc(18pt + .9vw))", "normal"),
                         ("calc(18pt + .9vw)", "normal")):
        html = f'<p style="{white}color: #777777; font-size: {size}; font-weight: {weight}">Text</p>'
        assert not any(row["level"] == "BLOCK" for row in check_html(html)), size
    ordinary = f'<p style="{white}color: #777777; font-size: 14pt; font-weight: normal">Text</p>'
    assert any(row["level"] == "BLOCK" for row in check_html(ordinary))


def test_background_inherits_from_nearest_ancestor():
    inherited = ('<div style="background-color: #000000"><div style="background-color: #ffffff">'
                 '<p style="color: #000000">Text</p></div></div>')
    assert not check_html(inherited)


def test_gray_body_text_is_blocked_against_default_canvas_background():
    findings = check_html('<div><p style="color: #7a7a7a">Text</p></div>')
    assert findings == [{"level": "BLOCK", "message": "Text contrast is below 4.5:1 (#7a7a7a on #ffffff)."}]


@pytest.mark.parametrize("background", [
    "background-image: url(bg.png); background-color: #ffffff",
    "background: linear-gradient(#000000, #ffffff)",
    "background-color: rgb(255, 255, 255)",
])
def test_unreadable_ancestor_background_warns(background):
    unknown = check_html(f'<div style="{background}"><p style="color: #7a7a7a">Text</p></div>')
    assert any(row["level"] == "WARN" and "background is unknown" in row["message"] for row in unknown)
    assert not any(row["level"] == "BLOCK" for row in unknown)


def test_hex_color_does_not_trigger_cannot_evaluate_warning_but_non_hex_does():
    ordinary_hex = check_html('<p style="color: #123456; background: #ffffff">Text</p>')
    assert not any("cannot be evaluated" in row["message"] for row in ordinary_hex)
    for value in ("rgb(1, 2, 3)", "navy", "var(--course-color)"):
        result = check_html(f'<p style="color: {value}; background: #ffffff">Text</p>')
        assert any(row["level"] == "WARN" and "not a hex color" in row["message"] for row in result), value
    background = check_html('<div style="background-color: rgb(1, 2, 3)">Text</div>')
    assert any(row["level"] == "WARN" and "not a hex color" in row["message"] for row in background)


def test_component_check_matches_used_patterns_without_requiring_every_pattern():
    guide = (Path(__file__).parent / "fixtures/course_design_patterns_example.md").read_text(encoding="utf-8")
    h2 = re.findall(r"```html\s*(.*?)```", guide, re.S | re.I)[0]
    accepted = check_html(f'<div style="max-width: 1000px; display: flow-root;">{h2}</div>', guide)
    assert not any(row["level"] == "WARN" for row in accepted)
    unmatched = check_html('<a style="color: #123456">Link</a>', guide)
    assert any(row["level"] == "WARN" and "Styled page elements" in row["message"] for row in unmatched)


def test_heading_styles_accept_multiple_patterns_for_one_level():
    guide = '''<!-- course-design-guide -->
```yaml
palette: {primary: "#2f3a4a", secondary: "#7a7a7a", white: "#ffffff"}
heading_styles:
  h3:
    - "color: #2f3a4a"
    - "color: #7a7a7a"
```
'''
    findings = check_html('<div style="background: #ffffff"><h3 style="color: #2f3a4a">A</h3>'
                          '<h3 style="color: #7a7a7a">B</h3></div>', guide)
    assert not any(row["level"] == "WARN" for row in findings)


def test_update_preview_checks_every_supported_changed_html_body(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    homepage = tmp_path / "homepage.html"
    syllabus = tmp_path / "syllabus.html"
    homepage.write_text("<script>bad()</script>", encoding="utf-8")
    syllabus.write_text("<script>bad()</script>", encoding="utf-8")
    files = {}
    for kind, field in (("Page", None), ("Assignment", "description"),
                        ("Discussion", "message"), ("Quiz", "description")):
        path = tmp_path / f"{kind.lower()}.json" if field else tmp_path / "page.html"
        if field:
            path.write_text(json.dumps({field: "<script>bad()</script>"}), encoding="utf-8")
        else:
            path.write_text("<script>bad()</script>", encoding="utf-8")
        files[str(path)] = {"type": kind, "hash": "old"}
    index = {
        "homepage": {"filepath": str(homepage), "hash": "old"},
        "syllabus": {"filepath": str(syllabus), "hash": "old"},
        "files": files,
    }
    monkeypatch.setattr(canvas_sync, "_file_hash", lambda path: "new")
    assert not canvas_sync._show_design_preview(index, stop_on_block=True)
    output = capsys.readouterr().out
    assert output.count("BLOCK: Script element") == 6
    for label in ("Homepage", "Syllabus", "Page", "Assignment", "Discussion", "Quiz"):
        assert label in output


def test_base_rules_report_download_without_claiming_automatic_checks(tmp_path, capsys):
    (tmp_path / "course_design").mkdir()
    (tmp_path / "course_design/BYUI-BASE-AGENTS.md").write_text("Shared rules", encoding="utf-8")
    assert design_check_main(["--course", str(tmp_path)]) == 0
    assert "base rules downloaded; no automatic checks." in capsys.readouterr().out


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

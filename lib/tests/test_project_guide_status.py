from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from _project_layout import refresh_overview, replace_status, write_status


def test_projects_overview_reports_guide_state(tmp_path):
    project = tmp_path / "Projects" / "Course"
    project.mkdir(parents=True)
    write_status(project, title="Course", version="2.37.1", updated="2026-12-14", quick=False,
                 courses=[{"id": "900001", "role": "dev", "name": "Course", "term": None}])
    from _project_layout import read_status
    status, _ = read_status(project)
    status["courses"][0]["guide"] = {"status": "found", "file_id": 123, "last_updated": "2026-12-11"}
    replace_status(project, status)
    refresh_overview(tmp_path)
    text = (tmp_path / "PROJECTS.md").read_text(encoding="utf-8")
    assert "| Guide |" in text
    assert "| found |" in text

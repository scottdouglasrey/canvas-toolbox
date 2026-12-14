"""Read-only checks for course page styling against course design guidance."""
from __future__ import annotations

from html.parser import HTMLParser
import re
from pathlib import Path
import subprocess
from urllib.parse import urlparse


LEVELS = ("BLOCK", "WARN", "REVIEW BY EYE")
BASE_HOSTS = {"content.byui.edu"}


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.findings: list[tuple[str, str]] = []
        self.levels: list[int] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "")
        if re.search(r"(?:^|\s)(?:dp-[\w-]*|kl_[\w-]*|theme(?:-[\w-]*)?)(?:\s|$)", classes, re.I):
            self.findings.append(("BLOCK", f"Disallowed styling class on <{tag}>: {classes}"))
        if tag.lower() == "script":
            self.findings.append(("BLOCK", "Script element is not allowed."))
        if any(name.lower().startswith("on") for name in attrs):
            self.findings.append(("BLOCK", f"Inline script event handler on <{tag}> is not allowed."))
        if any(str(attrs.get(name, "")).strip().lower().startswith("javascript:")
               for name in ("href", "src")):
            self.findings.append(("BLOCK", f"JavaScript URL on <{tag}> is not allowed."))
        if tag.lower() == "img" and "alt" not in attrs:
            self.findings.append(("BLOCK", "Image is missing alt text."))
        if tag.lower() == "th" and not attrs.get("scope"):
            self.findings.append(("BLOCK", "Table header cell is missing scope."))
        if tag.lower() in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(tag[1])
            if self.levels and level > self.levels[-1] + 1:
                self.findings.append(("BLOCK", f"Heading level skipped from H{self.levels[-1]} to H{level}."))
            self.levels.append(level)
        style = attrs.get("style", "")
        if style:
            colors = re.findall(r"(?:^|;)\s*(color|background(?:-color)?)\s*:\s*(#[\da-f]{3,8})", style, re.I)
            declarations = dict((k.lower(), v) for k, v in colors)
            fg, bg = declarations.get("color"), declarations.get("background-color", declarations.get("background", "#ffffff"))
            if fg and _contrast(fg, bg) < 4.5 and not re.search(r"font-size\s*:\s*(?:1\.(?:5|6|7|8|9)|[2-9]\d*(?:\.\d+)?)rem", style, re.I):
                self.findings.append(("BLOCK", f"Text contrast is below 4.5:1 ({fg} on {bg})."))


def _rgb(value: str):
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        return None
    try:
        return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return None


def _luminance(color: str):
    rgb = _rgb(color)
    if rgb is None:
        return None
    channels = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in rgb]
    return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2]


def _contrast(foreground: str, background: str) -> float:
    first, second = _luminance(foreground), _luminance(background)
    if first is None or second is None:
        return 21.0
    high, low = max(first, second), min(first, second)
    return (high + .05) / (low + .05)


def _guide_data(text: str) -> tuple[set[str], list[str], str | None, list[str], dict[str, str], list[str]]:
    """Read structured YAML between markers, otherwise extract legacy guide tables/code."""
    palette: set[str] = set()
    components: list[str] = []
    width = None
    human: list[str] = []
    heading_styles: dict[str, str] = {}
    reminders: list[str] = []
    block = re.search(r"<!--\s*course-design-guide\s*-->\s*```ya?ml\s*(.*?)```", text, re.S | re.I)
    if block:
        import yaml
        try:
            data = yaml.safe_load(block.group(1)) or {}
        except (yaml.YAMLError, ValueError, TypeError):
            data = {}
        if isinstance(data, dict):
            for value in (data.get("palette") or {}).values():
                if isinstance(value, str):
                    palette.add(value.lower())
                elif isinstance(value, dict) and isinstance(value.get("hex"), str):
                    palette.add(value["hex"].lower())
            components = [str(x) for x in (data.get("components") or [])]
            width = data.get("content_width")
            human = [str(x) for x in (data.get("human_judgments") or [])]
            heading_styles = {str(k).lower(): str(v) for k, v in (data.get("heading_styles") or {}).items()}
            reminders = [str(x) for x in (data.get("reminders") or [])]
    else:
        for row in re.findall(r"^\|.*\|$", text, re.M):
            palette.update(x.lower() for x in re.findall(r"#[\da-fA-F]{3,8}\b", row))
        components = re.findall(r"^\*\*([^*]+)\*\*\s*$", text, re.M)
        match = re.search(r"(?:max-width\s*:\s*|content width.{0,30}?)(\d{3,4}px)", text, re.I)
        width = match.group(1) if match else None
        human = [line.strip(" -*") for line in text.splitlines()
                 if re.search(r"look(?:s)? like|side by side|not reviewed|human judgment", line, re.I)]
        section = re.search(r"^#{1,6}\s+[^\n]*course rules[^\n]*\n(.*?)(?=^#{1,6}\s|\Z)", text, re.I | re.M | re.S)
        if section:
            reminders = [line.strip(" -*") for line in section.group(1).splitlines()
                         if line.lstrip().startswith(("- ", "* "))]
        for tag, styles in re.findall(r"<(h[1-6])\b[^>]*style=['\"]([^'\"]+)['\"]", text, re.I):
            heading_styles[tag.lower()] = styles
    return palette, components, str(width) if width else None, human, heading_styles, reminders


def check_html(html: str, guide: str | None = None, base_rules: str | None = None) -> list[dict[str, str]]:
    """Return deterministic BLOCK/WARN/REVIEW BY EYE findings for a Canvas page."""
    parser = _PageParser()
    parser.feed(html)
    findings = [{"level": level, "message": message} for level, message in parser.findings]
    if re.search(r"<[^>]+\sstyle\s*=\s*['\"][^'\"]*\b(?:color|background(?:-color)?)\s*:\s*(?!#(?:[\da-f]{3,8})\b)[^;'\"]+", html, re.I):
        findings.append({"level": "WARN", "message": "A page color uses a value the contrast checker cannot evaluate."})
    if guide:
        palette, components, width, human, heading_styles, reminders = _guide_data(guide)
        used = {x.lower() for x in re.findall(r"#[\da-fA-F]{3,8}\b", html)}
        outside = sorted(used - palette) if palette else []
        if outside:
            findings.append({"level": "WARN", "message": "Colors outside the guide palette: " + ", ".join(outside)})
        if components:
            patterns = re.findall(r"```html\s*(.*?)```", guide, re.S | re.I)
            if patterns:
                for pattern in patterns:
                    styles = re.findall(r"style=['\"]([^'\"]+)['\"]", pattern)
                    if styles and not any(all(s.strip() in html for s in styles) for _ in (0,)):
                        findings.append({"level": "WARN", "message": "Page components may not match the guide's copy-ready patterns: " + ", ".join(components)})
                        break
        if width and width not in html:
            findings.append({"level": "WARN", "message": f"Content width does not match the guide ({width})."})
        for tag, expected in heading_styles.items():
            expected_styles = [x.strip().lower() for x in expected.split(";") if x.strip()]
            for match in re.finditer(fr"<{tag}\b([^>]*)>", html, re.I):
                style_match = re.search(r"\bstyle=['\"]([^'\"]*)['\"]", match.group(1), re.I)
                actual = style_match.group(1).lower() if style_match else ""
                if any(declaration not in actual for declaration in expected_styles):
                    findings.append({"level": "WARN", "message": f"<{tag}> style does not match the guide's heading pattern."})
                    break
        if human:
            findings.append({"level": "REVIEW BY EYE", "message": "The guide includes visual judgments that require a person: " + "; ".join(human)})
        if reminders:
            findings.append({"level": "REVIEW BY EYE", "message": "Course rules from the guide are reminders only: " + "; ".join(reminders)})
    return findings


def check_course(course: Path) -> dict[str, list[dict[str, str]]]:
    """Check all mirrored page HTML; guide/base rules are optional course files."""
    guide_path = course / "course_design/agents.md"
    base_path = course / "course_design/BYUI-BASE-AGENTS.md"
    guide = guide_path.read_text(encoding="utf-8") if guide_path.is_file() else None
    base = base_path.read_text(encoding="utf-8") if base_path.is_file() else None
    pages = [*course.glob("course/**/*.html")]
    return {str(path.relative_to(course)): check_html(path.read_text(encoding="utf-8"), guide, base) for path in pages}


def guide_notice(course: Path) -> str:
    guide = course / "course_design/agents.md"
    status = {}
    index = course / ".canvas/index.json"
    if index.is_file():
        try:
            import json
            status = json.loads(index.read_text(encoding="utf-8")).get("course_design_guide", {})
        except (OSError, ValueError, AttributeError):
            status = {}
    if status.get("status") == "out of date":
        if status.get("downloaded") and not status.get("base_downloaded"):
            base = course / "course_design/BYUI-BASE-AGENTS.md"
            if base.is_file():
                return "The course guide is current, but shared base rules could not be refreshed; checks are using the older local copy."
            return "The course guide is current, but shared base rules could not be downloaded; base-rule checks cannot run."
        if guide.is_file():
            return "Canvas has a course design guide that could not be refreshed; checks are using the older local copy."
        return "Canvas has a course design guide that could not be downloaded; course-specific checks cannot run."
    if not guide.is_file():
        return "No course design guide found; course-specific design checks were skipped."
    return ""


def record_project_guide(course: Path, guide_status: dict[str, object]) -> None:
    """Keep the project's course row and workspace overview current when available."""
    if not (course / ".env").is_file():
        return
    from _project_layout import project_status, replace_status, workspace_from, refresh_overview
    active = project_status(course)
    if not active:
        return
    project, status = active
    identifier = str(guide_status.get("course_id") or "")
    for row in status["courses"]:
        if str(row["id"]) == identifier:
            row["guide"] = {"status": guide_status.get("status", "not found"),
                            "file_id": guide_status.get("file_id"),
                            "last_updated": guide_status.get("updated_at")}
            break
    replace_status(project, status)
    workspace = workspace_from(course)
    if workspace:
        refresh_overview(workspace)


def commit_refreshed_guide(course: Path, paths: list[str], previous_hashes: dict[str, str]) -> None:
    """Commit only newly refreshed guide files in an existing local course repository."""
    if not paths or not (course / ".git").exists():
        return
    def git(*args):
        result = subprocess.run(["git", *args], cwd=course, capture_output=True, text=True)
        if result.returncode:
            raise ValueError("The refreshed course guide could not be committed; check the course folder's local Git history.")
        return result.stdout.strip()
    if Path(git("rev-parse", "--show-toplevel")).resolve() != course.resolve() or git("remote"):
        raise ValueError("The course guide can only be committed in the course folder's local-only Git history.")
    tracked = set(git("ls-files", "-z").split("\0"))
    changed = [name for name in paths if (previous_hashes.get(name) != _sha256(course / name)
                                         or (name in tracked and not (course / name).is_file()))]
    if not changed:
        return
    if git("diff", "--cached", "--name-only", "--", *changed):
        raise ValueError("The refreshed course guide has staged local changes. Commit or unstage them before refreshing.")
    git("add", "-f", "--", *changed)
    git("commit", "--only", "-m", "Refresh course design guide from Canvas", "--", *changed)
    print("Recorded the refreshed course design guide in a separate local commit.")


def _sha256(path: Path) -> str | None:
    import hashlib
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def allowed_base_rules_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in BASE_HOSTS


def fetch_canvas_guide(sync, destination: Path) -> dict[str, object]:
    """Fetch only course_design/agents.md and its linked BYUI base rules."""
    folders = sync._get(f"/courses/{sync.CANVAS_COURSE_ID}/folders", params={"per_page": 100})
    if getattr(sync, "_LAST_GET_STATUS", None) and sync._LAST_GET_STATUS not in {404}:
        print("Canvas Files could not be checked for the course design guide. Checks will use an older local copy if present; otherwise design checks cannot run.")
        return {"found": True, "downloaded": False, "status": "out of date"}
    folder = next((row for row in folders if row.get("full_name", "").strip("/").casefold()
                   in {"course files/course_design", "course_design"}), None) if isinstance(folders, list) else None
    if not folder:
        print("No course design guide found in Canvas Files (course_design/agents.md). Course-specific checks will be skipped.")
        return {"found": False, "status": "not found"}
    rows = sync._get(f"/folders/{folder['id']}/files", params={"per_page": 100})
    if getattr(sync, "_LAST_GET_STATUS", None) and sync._LAST_GET_STATUS not in {404}:
        print("Canvas could not list the course design folder. Checks will use an older local copy if present; otherwise design checks cannot run.")
        return {"found": True, "downloaded": False, "status": "out of date"}
    matches = [row for row in rows if row.get("filename", "").casefold() == "agents.md"] if isinstance(rows, list) else []
    if len(matches) != 1:
        print("No course design guide found in Canvas Files (course_design/agents.md). Course-specific checks will be skipped.")
        return {"found": False, "status": "not found"}
    meta = sync._get_file_metadata(sync.CANVAS_COURSE_ID, int(matches[0]["id"]))
    if not meta:
        print("The course design guide exists in Canvas but could not be downloaded.")
        return {"found": True, "file_id": matches[0]["id"], "downloaded": False, "status": "out of date"}
    target = destination / "agents.md"
    if not sync._download_file(meta, target):
        print("The course design guide exists in Canvas but could not be downloaded. Checks will use the older local copy if present; otherwise design checks cannot run.")
        return {"found": True, "file_id": meta.get("id"), "updated_at": meta.get("updated_at"), "downloaded": False, "status": "out of date"}
    content = target.read_text(encoding="utf-8")
    links = re.findall(r"\[([^\]]*)\]\((https://[^)]+)\)", content)
    base_url = next((url for label, url in links if "base" in label.lower() or "base-agents" in url.lower()), None)
    base_ok = False
    if base_url and allowed_base_rules_url(base_url):
        try:
            response = sync._http("GET", base_url, timeout=20)
            if response.status_code < 400 and len(response.content) <= 1_000_000:
                (destination / "BYUI-BASE-AGENTS.md").write_bytes(response.content)
                base_ok = True
        except (sync._cr.requests.RequestException, OSError):
            base_ok = False
    elif base_url:
        print("The base-rules link does not use the approved content.byui.edu host; it was not downloaded.")
    if base_url and not base_ok:
        old_base = (destination / "BYUI-BASE-AGENTS.md").is_file()
        print("The linked BYU-Idaho base rules could not be downloaded. " +
              ("Checks will use the older local copy." if old_base else "Base-rule checks cannot run without a local copy."))
    elif not base_url:
        print("The course guide has no shared base-rules link. Base-rule checks cannot run.")
    print(f"Fetched course design guide from Canvas Files (file {meta.get('id')}, updated {meta.get('updated_at', 'date unavailable')}).")
    paths = ["course_design/agents.md"]
    if base_ok or (base_url and (destination / "BYUI-BASE-AGENTS.md").is_file()):
        paths.append("course_design/BYUI-BASE-AGENTS.md")
    return {"found": True, "file_id": meta.get("id"), "updated_at": meta.get("updated_at"),
            "downloaded": True, "base_downloaded": base_ok, "base_url": base_url,
            "status": "found" if base_ok else "out of date", "paths": paths}

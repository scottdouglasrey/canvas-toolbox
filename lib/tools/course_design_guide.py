"""Read-only checks for course page styling against course design guidance."""
from __future__ import annotations

from html.parser import HTMLParser
import re
from pathlib import Path
import subprocess
from urllib.parse import urlparse


LEVELS = ("BLOCK", "WARN", "REVIEW BY EYE")
BASE_HOSTS = {"content.byui.edu"}
_CANVAS_BACKGROUND = "#ffffff"
_CLEAR_BACKGROUNDS = {"transparent", "none", "initial", "inherit", "unset"}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
              "meta", "param", "source", "track", "wbr"}
_HEX_RE = re.compile(r"#(?:[\da-fA-F]{3}|[\da-fA-F]{4}|[\da-fA-F]{6}|[\da-fA-F]{8})(?![\da-fA-F])")


def _declarations(style: str) -> dict[str, str]:
    """Parse the simple inline CSS declarations used by course guides."""
    result = {}
    for declaration in style.split(";"):
        if ":" not in declaration:
            continue
        name, value = declaration.split(":", 1)
        name, value = name.strip().lower(), re.sub(r"\s+", " ", value.strip().lower())
        if name:
            result.pop(name, None)  # Keep the last declaration's position for shorthand overrides.
            result[name] = value
    return result


def _specified_background(declarations: dict[str, str]) -> tuple[bool, str | None]:
    color = image = None
    for name, value in declarations.items():
        if name == "background":
            color = value
            # The shorthand resets the image and may set a new one.
            image = value if re.search(r"\b(?:url|[\w-]*gradient|image(?:-set)?|var)\(", value) else None
        elif name == "background-color":
            color = value
        elif name == "background-image":
            image = value
    if image and image not in _CLEAR_BACKGROUNDS:
        return True, None
    if not color or color in _CLEAR_BACKGROUNDS:
        return False, None
    match = _HEX_RE.fullmatch(color)
    return True, match.group(0).lower() if match else None


def _font_pixels(value: str) -> float | None:
    """Return a conservative minimum CSS font size in px for common expressions."""
    value = value.strip().lower()

    def length(token: str) -> float | None:
        match = re.fullmatch(r"\s*([+-]?\s*(?:\d+(?:\.\d*)?|\.\d+))\s*(px|pt|em|rem)\s*", token)
        if not match:
            return None
        amount, unit = float(match.group(1).replace(" ", "")), match.group(2)
        return amount * {"px": 1, "pt": 96 / 72, "em": 16, "rem": 16}[unit]

    direct = length(value)
    if direct is not None:
        return direct
    min_match = re.fullmatch(r"min\((.*)\)", value)
    if min_match:
        arguments = min_match.group(1).split(",")
        candidates = [_font_pixels(arg) for arg in arguments]
        return min(candidates) if candidates and all(x is not None for x in candidates) else None
    clamp_match = re.fullmatch(r"clamp\((.*)\)", value)
    if clamp_match:
        args = clamp_match.group(1).split(",")
        low = _font_pixels(args[0]) if len(args) == 3 else None
        high = _font_pixels(args[2]) if len(args) == 3 else None
        return max(low, 0) if low is not None and high is not None else None
    calc_match = re.fullmatch(r"calc\((.*)\)", value)
    if calc_match:
        expression = calc_match.group(1)
        # CSS viewport/percentage terms can approach zero. Fixed positive terms
        # therefore provide the readable lower bound; negative variable terms
        # cannot be bounded here and remain unknown.
        if re.search(r"-\s*\d*\.?\d+\s*(?:vw|vh|%|vmin|vmax)", expression):
            return None
        fixed_tokens = re.findall(r"(?<![\w.])(?:[+-]\s*)?(?:\d+(?:\.\d*)?|\.\d+)\s*(?:px|pt|em|rem)", expression)
        fixed = [length(token) for token in fixed_tokens]
        if not fixed:
            return None
        normalized = [x for x in fixed if x is not None]
        if len(normalized) != len(fixed):
            return None
        return sum(normalized)
    return None


def _pattern_signatures(text: str) -> list[tuple[str, tuple[tuple[str, str], ...]]]:
    class PatternParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.items = []

        def handle_starttag(self, tag, attrs):
            style = dict(attrs).get("style", "")
            if style:
                self.items.append((tag.lower(), tuple(sorted(_declarations(style).items()))))

    signatures = []
    for block in re.findall(r"```html\s*(.*?)```", text, re.S | re.I):
        parser = PatternParser()
        parser.feed(block)
        signatures.extend(parser.items)
    return signatures


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.findings: list[tuple[str, str]] = []
        self.levels: list[int] = []
        self.stack: list[dict[str, object]] = []
        self.styled: list[tuple[str, tuple[tuple[str, str], ...], bool]] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        tag = tag.lower()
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
        declarations = _declarations(style)
        parent = self.stack[-1] if self.stack else {}
        parent_fg = parent.get("fg")
        parent_bg = parent.get("bg", _CANVAS_BACKGROUND)
        fg = declarations.get("color", parent_fg)
        sets_bg, own_bg = _specified_background(declarations)
        bg = own_bg if sets_bg else parent_bg
        if style:
            outer_div = tag == "div" and all(node["tag"] in {"html", "body"} for node in self.stack)
            self.styled.append((tag, tuple(sorted(declarations.items())), outer_div))
        for name in ("color", "background", "background-color"):
            value = declarations.get(name)
            if value and value not in _CLEAR_BACKGROUNDS \
                    and not _HEX_RE.fullmatch(value):
                self.findings.append(("WARN", f"CSS {name} value '{value}' on <{tag}> is not a hex color."))

        own_font_size = declarations.get("font-size")
        if own_font_size is not None:
            font_size_known = True
            font_pixels = _font_pixels(own_font_size)
        else:
            font_size_known = bool(parent.get("font_size_known"))
            font_pixels = parent.get("font_pixels")
        heading = tag in {"h1", "h2", "h3", "h4", "h5", "h6"}
        font_weight = declarations.get("font-weight")
        if font_weight is None:
            font_weight = "bold" if heading else parent.get("font_weight", "normal")
        if font_size_known:
            bold = (font_weight in {"bold", "bolder"} or
                    (isinstance(font_weight, str) and font_weight.isdigit() and int(font_weight) >= 700))
            threshold = 14 * 96 / 72 if bold else 24
            large = font_pixels is not None and font_pixels + 1e-6 >= threshold
        else:
            large = tag in {"h1", "h2", "h3"} or bool(parent.get("large"))
        has_text_style = "color" in declarations or (sets_bg and fg is not None)
        if has_text_style:
            minimum = 3.0 if large else 4.5
            if fg and not _HEX_RE.fullmatch(fg):
                pass  # The non-hex declaration warning above covers this value.
            elif fg and bg is None:
                self.findings.append(("WARN", f"Text contrast on <{tag}> could not be evaluated because its background is unknown."))
            elif fg and bg:
                ratio = _contrast(fg, bg)
                if ratio is None:
                    self.findings.append(("WARN", f"Text contrast on <{tag}> could not be evaluated for the specified hex color."))
                elif ratio < minimum:
                    self.findings.append(("BLOCK", f"Text contrast is below {minimum:g}:1 ({fg} on {bg})."))
        if tag not in _VOID_TAGS:
            self.stack.append({"tag": tag, "fg": fg, "bg": bg,
                               "font_size_known": font_size_known,
                               "font_pixels": font_pixels,
                               "font_weight": font_weight, "large": large})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for position in range(len(self.stack) - 1, -1, -1):
            if self.stack[position]["tag"] == tag:
                del self.stack[position:]
                break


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


def _contrast(foreground: str, background: str) -> float | None:
    first, second = _luminance(foreground), _luminance(background)
    if first is None or second is None:
        return None
    high, low = max(first, second), min(first, second)
    return (high + .05) / (low + .05)


def _content_width_style(guide: str) -> dict[str, str]:
    match = re.search(r"^[ \t]*[-*+][ \t]+Content width:[ \t]*`([^`\n]+)`", guide, re.I | re.M)
    return _declarations(match.group(1)) if match else {}


def _listed_heading_styles(guide: str):
    """Yield heading styles from the nested 'As written to the course' list."""
    list_indent = None
    for line in guide.expandtabs().splitlines():
        intro = re.match(r"( *)[-*+] +As written to the course\b", line, re.I)
        if intro:
            list_indent = len(intro.group(1))
        elif list_indent is not None and line.strip():
            if len(line) - len(line.lstrip()) <= list_indent:
                list_indent = None
                continue
            heading = re.match(r" *[-*+] +(H[1-6]): *`([^`]+)`", line, re.I)
            if heading:
                yield heading.group(1).lower(), heading.group(2)


def _guide_data(text: str) -> tuple[set[str], list[str], str | None, list[str], dict[str, list[str]], list[str]]:
    """Read structured YAML between markers, otherwise extract legacy guide tables/code."""
    palette: set[str] = set()
    components: list[str] = []
    width = None
    human: list[str] = []
    heading_styles: dict[str, list[str]] = {}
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
            for key, value in (data.get("heading_styles") or {}).items():
                values = value if isinstance(value, list) else [value]
                heading_styles[str(key).lower()] = [str(item) for item in values]
            reminders = [str(x) for x in (data.get("reminders") or [])]
    else:
        for row in re.findall(r"^\|.*\|$", text, re.M):
            palette.update(x.lower() for x in re.findall(r"#[\da-fA-F]{3,8}\b", row))
        components = re.findall(r"^\*\*([^*]+)\*\*\s*$", text, re.M)
        match = re.search(r"(?:max-width\s*:\s*|content width.{0,30}?)(\d{3,4}px)", text, re.I)
        width = _content_width_style(text).get("max-width") or (match.group(1) if match else None)
        human = [line.strip(" -*") for line in text.splitlines()
                 if re.search(r"look(?:s)? like|side by side|not reviewed|human judgment", line, re.I)]
        section = re.search(r"^#{1,6}\s+[^\n]*course rules[^\n]*\n(.*?)(?=^#{1,6}\s|\Z)", text, re.I | re.M | re.S)
        if section:
            reminders = [line.strip(" -*") for line in section.group(1).splitlines()
                         if line.lstrip().startswith(("- ", "* "))]
        for tag, styles in re.findall(r"<(h[1-6])\b[^>]*style=['\"]([^'\"]+)['\"]", text, re.I):
            heading_styles.setdefault(tag.lower(), []).append(styles)
    for tag, style in _listed_heading_styles(text):
        heading_styles.setdefault(tag, []).append(style)
        palette.update(color.lower() for color in _HEX_RE.findall(style))
    for tag, style in _pattern_signatures(text):
        if tag in {f"h{i}" for i in range(1, 7)}:
            serialized = "; ".join(f"{key}: {value}" for key, value in style)
            values = heading_styles.setdefault(tag, [])
            if serialized not in values:
                values.append(serialized)
    palette.update(color.lower() for color in _HEX_RE.findall("\n".join(
        re.findall(r"```html\s*(.*?)```", text, re.S | re.I))))
    return palette, components, str(width) if width else None, human, heading_styles, reminders


def check_html(html: str, guide: str | None = None, base_rules: str | None = None) -> list[dict[str, str]]:
    """Return deterministic BLOCK/WARN/REVIEW BY EYE findings for a Canvas page."""
    parser = _PageParser()
    parser.feed(html)
    findings = [{"level": level, "message": message} for level, message in parser.findings]
    if guide:
        palette, components, width, human, heading_styles, reminders = _guide_data(guide)
        used = {x.lower() for x in re.findall(r"#[\da-fA-F]{3,8}\b", html)}
        outside = sorted(used - palette) if palette else []
        if outside:
            findings.append({"level": "WARN", "message": "Colors outside the guide palette: " + ", ".join(outside)})
        heading_signatures = {
            tag: {tuple(sorted(_declarations(style).items())) for style in styles}
            for tag, styles in heading_styles.items()
        }
        component_signatures = set(_pattern_signatures(guide))
        if component_signatures:
            wrapper = _content_width_style(guide)
            wrapper_style = tuple(sorted(wrapper.items())) if width and wrapper.get("max-width") == width else ()
            unmatched = [tag for tag, style, outer_div in parser.styled
                         if tag not in {"html", "body"} and (tag, style) not in component_signatures
                         and style not in heading_signatures.get(tag, ())
                         and not (outer_div and wrapper_style and style == wrapper_style)]
            if unmatched:
                tags = ", ".join(f"<{tag}>" for tag in unmatched)
                findings.append({"level": "WARN", "message": "Styled page elements do not match an allowed guide pattern: " + tags})
        if width and width not in html:
            findings.append({"level": "WARN", "message": f"Content width does not match the guide ({width})."})
        for tag, expected_sets in heading_signatures.items():
            for match in re.finditer(fr"<{tag}\b([^>]*)>", html, re.I):
                style_match = re.search(r"\bstyle=['\"]([^'\"]*)['\"]", match.group(1), re.I)
                actual = tuple(sorted(_declarations(style_match.group(1)).items())) if style_match else ()
                if expected_sets and actual not in expected_sets:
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

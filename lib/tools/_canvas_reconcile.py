"""Compare the course folder and a fresh Canvas mirror using the last refresh."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from difflib import HtmlDiff
from html import escape
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from grade_guardian import compile_zone2, credential_path_re, load_zone2, load_zone2_exempt


CANVAS_ONLY = "Changed in Canvas only"
LOCAL_ONLY = "Changed locally only"
BOTH = "Changed in both"
SAME = "Unchanged"
UNKNOWN = "Needs review"
REPORT = Path(".canvas/reconciliation.html")
REVIEWED_VERSIONS = Path(".canvas/reconciliation-versions.json")


@contextmanager
def course_lock():
    """Keep concurrent toolbox refreshes and updates from touching the same mirror."""
    path = Path(".canvas/reconciliation.lock")
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("The reconciliation files must be inside the course folder.")
    path.parent.mkdir(exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                if handle.tell() == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another toolbox operation is using this course folder.") from exc
        yield


@dataclass
class Item:
    path: str
    kind: str
    meta: dict

    def paths(self) -> set[str]:
        return {self.path} | {self.meta[k] for k in ("markdown_path", "settings_path") if self.meta.get(k)}


@dataclass
class Change:
    old: Item | None
    new: Item | None
    local: dict[str, bytes | None]
    canvas: dict[str, bytes | None]
    state: str

    @property
    def path(self) -> str:
        return (self.old or self.new).path


def _items(index: dict) -> dict[tuple[str, str], Item]:
    items = {}
    owned = set()
    for path, meta in index.get("files", {}).items():
        item = Item(path, meta["type"], meta)
        key = ("item", str(meta.get("module_item_id") or path))
        if key in items:
            raise ValueError("The mirror has a duplicate Canvas module item.")
        items[key] = item
        owned.update(item.paths())
    for kind in ("homepage", "syllabus"):
        if meta := index.get(kind):
            items[(kind, "")] = Item(meta["filepath"], kind, meta)
            owned.add(meta["filepath"])
    for mod in index.get("modules", []):
        if not mod.get("slug"):
            continue
        path = f"course/{mod['slug']}/_module.json"
        items[("module", str(mod.get("canvas_id") or path))] = Item(path, "module", mod)
        owned.add(path)
        for entry in mod.get("items", []):
            path = entry.get("filepath")
            if path and path not in owned:
                items[("metadata", str(entry.get("module_item_id") or path))] = Item(path, "metadata", {})
                owned.add(path)
    if index.get("course"):
        meta = {"canvas_hash": index["course_canvas_hash"]} if "course_canvas_hash" in index else {}
        items[("course", "")] = Item("course/_course.json", "course", meta)
        owned.add("course/_course.json")
    for path in index.get("mirror_hashes", {}).keys() - owned:
        items[("metadata", path)] = Item(path, "metadata", {})
    return items


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _safe_paths(names: set[str]) -> None:
    root = Path.cwd()
    patterns, invalid = load_zone2(root)
    _, protected = compile_zone2(patterns, load_zone2_exempt(root))
    credentials = credential_path_re()
    if invalid:
        raise ValueError("Fix the course's local-only path rules before reconciling.")
    for name in names:
        path = Path(name)
        if (path.is_absolute() or len(path.parts) < 2 or path.parts[0] not in {"course", "course_src"}
                or ".." in path.parts or path.suffix not in {".html", ".json", ".md"}
                or (root / path).resolve() != root / path
                or protected.search(path.as_posix()) or credentials.search(path.as_posix())):
            raise ValueError("The mirror includes a protected or unsafe path. No course files were changed.")


def _base(sync, index: dict, item: Item, path: str, local: dict[str, bytes | None]) -> tuple:
    """Use the existing local and Canvas hashes, which can differ after a send."""
    saved = index.get("mirror_hashes", {}).get(path)
    if path == item.path:
        version = item.meta.get("hash", saved)
        return version, item.meta.get("canvas_hash", saved)
    if path == item.meta.get("settings_path"):
        return item.meta.get("sidecar_hash", saved), item.meta.get("sidecar_canvas_hash", saved)
    if saved is None and local[item.path] is not None and _hash(local[item.path]) == item.meta.get("hash"):
        # Older course folders did not record the Markdown hash. The unchanged
        # primary file can still tell us how the last refresh rendered its source.
        text = local[item.path].decode("utf-8").replace("\r\n", "\n")
        if item.kind == "Page":
            text = sync._html_to_md(text, title=item.meta.get("title", ""),
                                   canvas_id=item.meta.get("canvas_id"), page_url=item.meta.get("page_url"))
        else:
            render = {"Assignment": sync._assignment_json_to_md, "Discussion": sync._discussion_json_to_md,
                      "Quiz": sync._quiz_json_to_md}[item.kind]
            text = render(json.loads(text))
        saved = _hash(text.encode("utf-8"))
    return saved, item.meta.get("markdown_canvas_hash", saved)


def _compare(sync, index: dict, fresh: dict, incoming: dict[str, bytes]) -> list[Change]:
    old_items, new_items = _items(index), _items(fresh)
    names = {p for item in (*old_items.values(), *new_items.values()) for p in item.paths()}
    _safe_paths(names)
    local = {p: Path(p).read_bytes() if Path(p).exists() else None for p in names}
    result = []
    for key in old_items.keys() | new_items.keys():
        old, new = old_items.get(key), new_items.get(key)
        was, now = old.paths() if old else set(), new.paths() if new else set()
        theirs = {p: incoming.get(p) if p in now else None for p in was | now}
        ours = {p: local[p] for p in theirs}
        local_changed = canvas_changed = unknown = False
        for p, current in ours.items():
            remote = theirs[p]
            if p not in was:
                local_changed |= current is not None
                canvas_changed |= remote is not None
                continue
            local_base, canvas_base = _base(sync, index, old, p, ours)
            remote_version = _hash(remote) if remote is not None else None
            if remote is not None and p == new.path:
                remote_version = new.meta.get("canvas_hash", remote_version)
            if remote is not None and p == new.meta.get("settings_path"):
                remote_version = new.meta.get("sidecar_canvas_hash", remote_version)
            if remote is not None and p == new.meta.get("markdown_path"):
                remote_version = new.meta.get("markdown_canvas_hash", remote_version)
            # Identical files can establish a missing historical baseline. Unequal
            # versions with a missing baseline require the user's choice.
            if not local_base or not canvas_base:
                unknown |= current != remote
                continue
            local_changed |= current is None or _hash(current) != local_base
            canvas_changed |= remote_version != canvas_base
        # A missing sidecar on a still-present New Quiz is not proof of deletion.
        if old and new and old.meta.get("settings_path") and not new.meta.get("settings_path"):
            unknown = True
        state = (UNKNOWN if unknown else BOTH if local_changed and canvas_changed else
                 LOCAL_ONLY if local_changed else CANVAS_ONLY if canvas_changed else SAME)
        result.append(Change(old, new, ours, theirs, state))
    return sorted(result, key=lambda change: change.path)


def _atomic_write(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temp:
        new_file = Path(temp) / path.name
        new_file.write_bytes(data)
        if path.exists():
            new_file.chmod(path.stat().st_mode & 0o777)
        new_file.replace(path)


def _versions(change: Change) -> dict:
    return {side: {name: _hash(body) if body is not None else None for name, body in files.items()}
            for side, files in (("local", change.local), ("canvas", change.canvas))}


def _show(changes: list[Change]) -> None:
    for state in (CANVAS_ONLY, LOCAL_ONLY, BOTH, SAME, UNKNOWN):
        paths = [c.path for c in changes if c.state == state]
        print(f"{state} ({len(paths)})")
        for path in paths:
            print(f"  {path}")
    conflicts = [c for c in changes if c.state in {BOTH, UNKNOWN}]
    if conflicts:
        diff = HtmlDiff(wrapcolumn=75)
        sections = []

        def lines(data):
            return data.decode("utf-8", errors="replace").splitlines() if data is not None else ["(file absent)"]

        def table(title, ours, theirs):
            sections.append(f"<h2>{escape(title)}</h2>")
            sections.append(diff.make_table(lines(ours), lines(theirs), "Local copy", "Canvas copy"))

        for c in conflicts:
            paths = set(c.local)
            if c.old and c.new and c.old.path != c.new.path:
                table(f"{c.old.path} → {c.new.path}", c.local[c.old.path], c.canvas[c.new.path])
                paths.discard(c.old.path)
                if c.local[c.new.path] is None:
                    paths.discard(c.new.path)
            for path in sorted(paths):
                table(path, c.local[path], c.canvas[path])
        style = ("body{font:16px system-ui}table.diff{font:14px monospace;border-collapse:collapse}"
                 "td{padding:2px 5px}.diff_add{background:#ddf4dd}"
                 ".diff_chg{background:#fff0b3}.diff_sub{background:#fce2e2}")
        report = (f'<!doctype html><meta charset="utf-8"><title>Canvas reconciliation</title>'
                  f'<style>{style}</style><h1>Canvas reconciliation</h1>{"".join(sections)}')
        _atomic_write(REPORT, report.encode("utf-8"))
        versions = {change.path: _versions(change) for change in conflicts}
        _atomic_write(REVIEWED_VERSIONS, json.dumps(versions).encode("utf-8"))
        print(f"Review the local and Canvas copies side by side in {REPORT}.")
    else:
        REPORT.unlink(missing_ok=True)
        REVIEWED_VERSIONS.unlink(missing_ok=True)


def _git(*args: str) -> str:
    result = subprocess.run(["git", "--literal-pathspecs", *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"Git couldn't complete the reconciliation step ({args[0]}).")
    return result.stdout


def _commit(chosen: list[Change]) -> None:
    changes = {}
    claimed = set()
    for change in chosen:
        for name, contents in change.canvas.items():
            if name in claimed:
                raise ValueError("Two changes would write the same local path. Resolve them before refreshing.")
            claimed.add(name)
            if change.local[name] != contents:
                changes[name] = (change.local[name], contents)
    if not changes:
        return
    names = sorted(changes)
    if Path(_git("rev-parse", "--show-toplevel").strip()).resolve() != Path.cwd() or _git("remote").strip():
        raise ValueError("Canvas changes must be committed in the course folder's own local-only Git history.")
    _git("rev-parse", "--verify", "HEAD")
    if _git("diff", "--cached", "--name-only", "-z", "--", *names):
        raise ValueError("A file selected for refresh has staged local changes. Keep those changes before refreshing.")
    tracked = set(_git("ls-files", "-z", "--", *names).split("\0"))
    if any(changes[p][1] is None and p not in tracked for p in names):
        raise ValueError("Commit the existing local copy before removing files that Canvas no longer has.")
    _safe_paths(set(names))
    for name, (before, _) in changes.items():
        path = Path(name)
        if (path.read_bytes() if path.exists() else None) != before:
            raise ValueError("A local file changed during reconciliation. Run the check again.")
    written = []
    try:
        for name, (_, contents) in changes.items():
            _atomic_write(Path(name), contents)
            written.append(name)
        _git("add", "-A", "-f", "--", *names)
        if _git("diff", "--cached", "--name-only", "-z", "--", *names):
            summary = f"Changes made in Canvas, pulled {date.today().isoformat()}"
            _git("commit", "--only", "-m", summary, "--", *names)
            print(f"Recorded a separate local commit. {summary}")
    except (OSError, ValueError):
        for name in written:
            _atomic_write(Path(name), changes[name][0])
        if written:
            _git("reset", "-q", "HEAD", "--", *written)
        raise


def _record(sync, index: dict, fresh: dict, chosen: list[Change], changes: list[Change]) -> None:
    hashes = index.setdefault("mirror_hashes", {})
    files = index.setdefault("files", {})
    for change in chosen:
        if change.old:
            files.pop(change.old.path, None)
            for name in change.old.paths():
                hashes.pop(name, None)
        if change.new:
            path = change.new.path
            if path in fresh["files"]:
                files[path] = fresh["files"][path]
            for name in change.new.paths():
                hashes[name] = fresh["mirror_hashes"][name]
        kind = (change.old or change.new).kind
        if kind in {"homepage", "syllabus", "course"}:
            if kind in fresh:
                index[kind] = fresh[kind]
            else:
                index.pop(kind, None)
            if kind == "course":
                index["course_hash"] = fresh["course_hash"]
                index["course_canvas_hash"] = fresh["course_canvas_hash"]
    for change in changes:
        if change.state == SAME:
            for name, data in change.canvas.items():
                if data is not None and change.local[name] == data:
                    hashes.setdefault(name, fresh["mirror_hashes"][name])
            if change.new and change.old:
                if change.path in files:
                    meta = files[change.path]
                    for key in ("canvas_hash", "sidecar_canvas_hash", "markdown_canvas_hash"):
                        if key in change.new.meta:
                            meta.setdefault(key, change.new.meta[key])
                elif change.old.kind in {"homepage", "syllabus"}:
                    index[change.old.kind].setdefault("canvas_hash", change.new.meta.get("canvas_hash"))
                elif change.old.kind == "course" and not index.get("course_canvas_hash"):
                    index["course_canvas_hash"] = fresh["course_canvas_hash"]
    # Advance module metadata only when every pending structural change was accepted.
    if all(c.state == SAME or c in chosen for c in changes if (c.old or c.new).kind == "module"):
        index["modules"] = fresh["modules"]
    sync._save_index(index)


def _can_send_local(sync, index: dict, change: Change, target: str | None) -> bool:
    old, new, path = change.old, change.new, change.path
    if not old or not new or old.path != new.path or change.local[path] is None:
        return False
    if old.kind == "course":
        in_scope = not target or "_course" in target or target == "course"
        return in_scope and sync._course_pushable_hash(Path(path)) != index.get("course_hash")
    if old.kind in ("homepage", "syllabus"):
        in_scope = not target or old.kind in target
    else:
        in_scope = old.kind in sync._VERSION_CHECKED and (not target or target in path)
    side = old.meta.get("settings_path")
    side_changed = side and change.local[side] is not None and (
        _hash(change.local[side]) != old.meta.get("sidecar_hash"))
    return in_scope and (_hash(change.local[path]) != old.meta.get("hash") or side_changed)


def _check_linked_items(sync, index: dict, candidates: list[Change], target: str | None) -> None:
    versions = {}
    for change in candidates:
        if not _can_send_local(sync, index, change, target):
            continue
        item = change.old
        if item.kind in {"Page", "homepage"}:
            key = ("Page", item.meta.get("page_url"))
        else:
            key = (item.kind, item.meta.get("canvas_id"))
        if not key[1]:
            continue
        side = item.meta.get("settings_path")
        payload = (change.local[item.path], change.local.get(side))
        previous, path = versions.setdefault(key, (payload, item.path))
        if payload != previous:
            raise ValueError(f"Two local files would send different versions of the same Canvas item. "
                             f"Review {path} and {item.path} before updating Canvas.")


def reconcile(sync, *, refresh: bool = False, accept: list[str] = (),
              updating: bool = False, overwrite: list[str] = (), target: str | None = None,
              reviewed: dict | None = None) -> bool:
    """Return whether the requested action can proceed. Never writes to Canvas."""
    try:
        if any(p.is_symlink() for p in (Path(".canvas"), sync.INDEX_PATH, REPORT, REVIEWED_VERSIONS)):
            raise ValueError("The reconciliation files must be inside the course folder.")
        if not sync.INDEX_PATH.is_file():
            raise ValueError("Set up the local course mirror with a full refresh from Canvas first.")
        index = sync._load_index()
        if index.get("reconciliation_needs_refresh"):
            raise ValueError("Refresh the local mirror from the new Canvas course before reconciling.")
        if (str(index.get("course_id")) != str(sync.CANVAS_COURSE_ID)
                or index.get("base_url", "").rstrip("/") != sync.CANVAS_BASE_URL.rstrip("/")):
            raise ValueError("The local mirror is for a different Canvas course or address.")
        print("Comparing the local course with Canvas …")
        fresh, incoming = sync.reconciliation_snapshot()
        changes = _compare(sync, index, fresh, incoming)
        previous = (json.loads(REVIEWED_VERSIONS.read_text(encoding="utf-8"))
                    if REVIEWED_VERSIONS.is_file() else {})
        _show(changes)
        conflicts = [c for c in changes if c.state in {BOTH, UNKNOWN}]
        by_path = {c.path: c for c in conflicts}
        if set(accept) - by_path.keys():
            raise ValueError("Choose the exact local path of a current conflict from the report.")
        if any(previous.get(path) != _versions(by_path[path]) for path in accept):
            raise ValueError("The selected versions changed or hadn't been compared yet. Review the new report.")
        if refresh:
            chosen = [c for c in changes if c.state == CANVAS_ONLY or c.path in accept]
            for c in chosen:
                if c.old and c.new and c.old.meta.get("settings_path") and not c.new.meta.get("settings_path"):
                    raise ValueError("Canvas couldn't confirm the New Quiz questions. The local copy was kept.")
            _commit(chosen)
            _record(sync, index, fresh, chosen, changes)
        if updating:
            approved = [c for c in conflicts if c.state == BOTH and c.path in overwrite
                        and previous.get(c.path) == _versions(c) and _can_send_local(sync, index, c, target)]
            if len(approved) != len(conflicts):
                print("Canvas was not updated. Resolve the remaining differences first.")
                return False
            _check_linked_items(sync, index, approved + [c for c in changes if c.state == LOCAL_ONLY], target)
            if reviewed is not None:
                for c in approved:
                    reviewed[c.path] = {"canvas_hash": c.new.meta.get("canvas_hash"),
                                        "sidecar_canvas_hash": c.new.meta.get("sidecar_canvas_hash"),
                                        "local": _versions(c)["local"]}
        return True
    except (OSError, ValueError, KeyError, sync.requests.RequestException) as exc:
        print(f"Could not reconcile this course. {exc}")
        return False

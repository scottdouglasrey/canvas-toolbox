"""Identify reproducible toolkit files while preserving course-owned files."""
from __future__ import annotations

from filecmp import cmp
from pathlib import Path

from cb_flatten import CLONE_DIR, parse_gitignore_block, resolve_distribution
from grade_guardian import compile_zone2, credential_path_re, load_zone2, load_zone2_exempt
from project_setup import _git


CACHES = {".venv": "pyvenv.cfg", ".pytest_cache": "CACHEDIR.TAG", ".ruff_cache": "CACHEDIR.TAG",
          "__pycache__": None}
PRESERVE = {"course", "course_src", "course_ref", "blueprint_course", "grading", ".canvas", ".git",
            ".env", "README.md", "CHANGES.md", "IMPROVEMENTS.md", "AGENTS.md", ".gitignore",
            "GLOSSARY-MAP.md", "pyproject.toml", "uv.lock"}


def _protected(folder: Path):
    entries, errors = load_zone2(folder)
    if errors:
        raise ValueError(f"Review the local-only file rules in {folder.name} before backing it up.")
    protected, _ = compile_zone2(entries, load_zone2_exempt(folder))
    credentials = credential_path_re()
    return lambda name: bool(protected.search(name) or credentials.search(name))


def check_history(folder: Path) -> None:
    protected = _protected(folder)
    # Include merges and names that were later deleted. The bundle carries those
    # revisions too, even when neither the index nor the worktree has the file.
    paths = _git(folder, "log", "--all", "HEAD", "-m", "--root", "--format=", "--name-only",
                 "--no-renames", "-z").stdout.split("\0")
    if any(protected(path) for path in paths if path):
        raise ValueError(f"The history of {folder.name} includes a local-only or credential path. "
                         "Review the history before making a backup.")


def _reproducible(clone: Path) -> tuple[str, str] | None:
    if clone.is_symlink() or (clone / ".git").is_symlink() or not (clone / ".git").is_dir():
        return None
    if _git(clone, "--no-optional-locks", "status", "--porcelain", "--ignored", "--untracked-files=all").stdout:
        return None
    origin = _git(clone, "remote", "get-url", "origin", required=False)
    if origin.returncode or not Path(origin.stdout.strip()).is_absolute():
        return None
    source = Path(origin.stdout.strip()).resolve()
    if source == clone or source.is_relative_to(clone.parent.parent) or not (source / ".git").exists():
        return None
    if _git(source, "cat-file", "-e", "refs/heads/main:FORK.md", required=False).returncode:
        return None
    revision = _git(clone, "rev-parse", "HEAD").stdout.strip()
    refs = set(_git(clone, "for-each-ref", "--format=%(objectname)").stdout.split()) | {revision}
    verified = _git(source, "rev-list", "--no-walk", *refs, "--", required=False)
    if verified.returncode or _git(source, "cat-file", "-e", f"{revision}^{{commit}}", required=False).returncode:
        return None
    return str(source), revision


def cleanup_paths(folder: Path) -> tuple[list[str], dict | None]:
    """List only unchanged installed files, a reproducible clone, and safe caches."""
    tracked = set(_git(folder, "ls-files", "-z").stdout.split("\0"))
    protected = _protected(folder)

    def allowed(name: str) -> bool:
        path = Path(name)
        return (path.parts and not path.is_absolute() and ".." not in path.parts
                and path.parts[0] not in PRESERVE and not protected(name)
                and (folder / path).resolve() == folder / path
                and not any(item == name or item.startswith(name + "/") for item in tracked))

    removable = []
    clone = folder / CLONE_DIR
    install = _reproducible(clone) if allowed(CLONE_DIR) else None
    cache_parents = {folder}
    if install:
        distribution, _ = resolve_distribution(clone)
        gitignore = folder / ".gitignore"
        installed = parse_gitignore_block(gitignore.read_text(encoding="utf-8")) if (
            gitignore.is_file() and not gitignore.is_symlink()) else set()
        for name in sorted(distribution & installed):
            target, original = folder / name, clone / name
            if (allowed(name) and target.is_file() and original.is_file() and not original.is_symlink()
                    and cmp(target, original, shallow=False)):
                removable.append(name)
                cache_parents.add(target.parent)
        removable.append(CLONE_DIR)
    for name, marker in CACHES.items():
        directory = folder / name
        if (allowed(name) and directory.is_dir()
                and (marker is None or (directory / marker).is_file())):
            removable.append(name)
    for parent in sorted(cache_parents - {folder}):
        cache = parent / "__pycache__"
        name = cache.relative_to(folder).as_posix()
        if allowed(name) and cache.is_dir() and all(
                child.is_file() and not child.is_symlink() and child.suffix == ".pyc" for child in cache.iterdir()):
            removable.append(name)
    return removable, ({"source": install[0], "revision": install[1]} if install else None)

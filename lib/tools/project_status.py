#!/usr/bin/env python3
"""Regenerate the local project overview or find a course's project files."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from _project_layout import WORKSPACE_NAME, locate_course, refresh_overview, workspace_from, workspace_lock, workspace_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--workspace", type=Path, help="regenerate PROJECTS.md in this workspace")
    action.add_argument("--locate", nargs="?", const=Path.cwd(), type=Path, metavar="COURSE_FOLDER",
                        help="find the project README and CHANGES.md for a course folder")
    args = parser.parse_args(argv)
    try:
        if args.locate is not None:
            for path in locate_course(args.locate):
                print(path)
        else:
            root = workspace_path(args.workspace) if args.workspace else workspace_from(Path.cwd())
            checkout = Path(__file__).resolve().parents[2]
            if root is None and args.workspace is None and (checkout / "FORK.md").is_file():
                root = workspace_path(checkout.parent / WORKSPACE_NAME)
            if root is None or not root.is_dir():
                raise ValueError("Choose the Canvas course workspace or open one of its course folders.")
            with workspace_lock(root):
                output = refresh_overview(root)
            print(f"Updated the local project overview at {output}")
    except (OSError, ValueError) as exc:
        print(f"Could not read or update project status. {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Command-line interface for the read-only course design guide check."""
from __future__ import annotations

import argparse
from pathlib import Path

from course_design_guide import check_course, guide_notice


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--course", type=Path, default=Path.cwd(), help="course folder (default: current folder)")
    parser.add_argument("--file", type=Path, help="check one HTML file instead of all mirrored pages")
    args = parser.parse_args(argv)
    if args.file:
        from course_design_guide import check_html
        guide_path = args.course / "course_design/agents.md"
        base_path = args.course / "course_design/BYUI-BASE-AGENTS.md"
        results = {str(args.file): check_html(args.file.read_text(encoding="utf-8"),
                   guide_path.read_text(encoding="utf-8") if guide_path.is_file() else None,
                   base_path.read_text(encoding="utf-8") if base_path.is_file() else None)}
    else:
        results = check_course(args.course)
    if notice := guide_notice(args.course):
        print(f"INFO: {notice}")
    if (args.course / "course_design/BYUI-BASE-AGENTS.md").is_file():
        print("INFO: base rules downloaded; no automatic checks.")
    blocks = 0
    for page, findings in results.items():
        print(page)
        if not findings:
            print("  PASS")
        for finding in findings:
            print(f"  {finding['level']}: {finding['message']}")
            blocks += finding["level"] == "BLOCK"
    if not results:
        print("No mirrored page HTML found.")
    print(f"Design check: {len(results)} item(s), {blocks} BLOCK finding(s).")
    return 1 if blocks else 0


if __name__ == "__main__":
    raise SystemExit(main())

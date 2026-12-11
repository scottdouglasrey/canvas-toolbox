#!/usr/bin/env python3
"""Export Canvas course as Common Cartridge (.imscc) file.

Usage:
    CANVAS_COURSE_ID=145706 uv run python lib/tools/export_imscc.py --output /tmp/course.imscc
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv
from _archive_artifacts import export_receipt, fingerprint, verify_cartridge
from _canvas_retry import UnsureWrite, request

# Every run changes Canvas (it starts a course export), so there is no write flag to
# declare; grade_guardian asks before each run (#585).
WRITES_ON_EVERY_RUN = True

# ~/.canvas/config holds the shared, rotating token and ONLY _env_loader
# reads it (#293). A bare load_dotenv() sees .env alone, so a repo whose
# .env carries no token resolves to an empty bearer and 401s as though the
# token were revoked.
try:
    from _env_loader import load_env
    load_env()
except ImportError:
    load_dotenv()


def _json(response) -> dict:
    if not 200 <= response.status_code < 300:
        raise ValueError(f"Canvas returned HTTP {response.status_code} for the course export.")
    try:
        data = response.json()
    except ValueError:
        raise ValueError("Canvas returned unreadable export details.") from None
    if not isinstance(data, dict):
        raise ValueError("Canvas returned unreadable export details.")
    return data


def _save_export(output: Path, export: dict, course: str, base: str, headers: dict, receipt: bool) -> None:
    attachment = export.get("attachment") or {}
    url = attachment.get("url", "")
    source, host = urlsplit(url), urlsplit(base)
    if source.scheme not in {"http", "https"} or not source.hostname or source.username is not None:
        raise ValueError("Canvas did not provide a usable course export download.")
    if export.get("export_type", "common_cartridge") != "common_cartridge" or (receipt and not export.get("created_at")):
        raise ValueError("Canvas did not confirm the Common Cartridge export type and creation time.")
    with TemporaryDirectory(dir=output.parent) as staging:
        temporary = Path(staging) / output.name
        download_headers = headers if source[:2] == host[:2] else {}
        with requests.get(url, headers=download_headers, timeout=300, stream=True) as response:
            if response.status_code != 200:
                raise ValueError(f"Canvas returned HTTP {response.status_code} downloading the export.")
            with temporary.open("wb") as stream:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    stream.write(chunk)
        temporary.chmod(0o600)
        verify_cartridge(temporary)
        if receipt:
            record = {"course_id": course, "base_url": base, "export_id": str(export["id"]),
                      "created_at": export["created_at"], **fingerprint(temporary)}
            report = export_receipt(temporary)
            report.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            report.chmod(0o600)
        temporary.replace(output)
        if receipt:
            try:
                report.replace(export_receipt(output))
            except OSError:
                output.unlink()
                raise


def export_course(course_id: str, output_path: Path, base_url: str, token: str, *,
                  receipt: bool = False, resume: str | None = None) -> bool:
    """Request or finish a course export and save a verified local cartridge."""
    headers = {"Authorization": f"Bearer {token}"}
    endpoint = f"{base_url}/api/v1/courses/{course_id}/content_exports"
    export_id = resume
    try:
        if receipt and any(path.exists() or path.is_symlink() for path in (output_path, export_receipt(output_path))):
            raise ValueError("The archive export already has a file at this location.")
        if not export_id:
            print(f"Requesting an export of Canvas course {course_id}.", flush=True)
            result = request("POST", endpoint, headers=headers, json={"export_type": "common_cartridge"},
                             timeout=30, allow_redirects=False, client=requests)
            export_id = str(_json(result).get("id", ""))
            if not export_id.isdigit():
                raise ValueError("Canvas did not return a usable export ID.")
            print(f"Canvas export ID {export_id}.", flush=True)
        for index in range(60):
            if index:
                time.sleep(5)
            result = request("GET", f"{endpoint}/{export_id}", headers=headers,
                             timeout=30, allow_redirects=False, client=requests)
            export = _json(result)
            if str(export.get("id")) != export_id:
                raise ValueError("Canvas did not return the requested export.")
            if export.get("workflow_state") == "exported":
                _save_export(output_path, export, course_id, base_url, headers, receipt)
                print(f"Saved the verified Canvas export to {output_path}.")
                return True
            if export.get("workflow_state") == "failed":
                raise ValueError("Canvas reported that the export failed.")
        raise ValueError("Canvas is still preparing the export.")
    except UnsureWrite:
        print("Canvas may have started the export. Check the course's export list before starting again.", file=sys.stderr)
    except requests.RequestException:
        print("Canvas did not answer during the course export.", file=sys.stderr)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"Could not save the course export. {exc}", file=sys.stderr)
    if export_id and export_id.isdigit():
        print(f"Canvas export ID {export_id}. Check its status before trying again.", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export Canvas course as Common Cartridge (.imscc)"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("/tmp/course_export.imscc"),
        help="Output path for .imscc file (default: /tmp/course_export.imscc)"
    )
    parser.add_argument("--archive-receipt", action="store_true", help="save the local course export receipt")
    parser.add_argument("--resume", metavar="EXPORT_ID", help="finish an existing Canvas export")

    args = parser.parse_args()

    # Get config
    course_id = os.environ.get("CANVAS_COURSE_ID")
    if not course_id or not course_id.isdigit() or (args.resume and not args.resume.isdigit()):
        print("Canvas course and export IDs must be numeric.", file=sys.stderr)
        return 1

    token = os.environ.get("CANVAS_API_TOKEN") or os.environ.get("CANVAS_TOKEN")
    base_url = os.environ.get("CANVAS_BASE_URL", "")
    if args.archive_receipt:
        from _env_loader import _global_values
        from _project_layout import course_id as local_course_id

        try:
            if local_course_id(Path.cwd()) != course_id:
                raise ValueError("Open the Master course folder to export its archive.")
            allowed, _ = _global_values()
            token = allowed.get("CANVAS_API_TOKEN")
            base_url = allowed.get("CANVAS_BASE_URL", "")
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    base_url = base_url.strip().rstrip("/")
    if base_url and "://" not in base_url:
        base_url = f"https://{base_url}"
    address = urlsplit(base_url)
    if not token or address.scheme not in {"http", "https"} or not address.hostname or address.username is not None:
        print("The Canvas token or address is missing or invalid.", file=sys.stderr)
        return 1
    success = export_course(course_id, args.output, base_url, token, receipt=args.archive_receipt, resume=args.resume)

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())

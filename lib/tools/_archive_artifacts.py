"""File checks shared by Canvas exports and the local archive workflow."""
from __future__ import annotations

from hashlib import file_digest
import os
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def fingerprint(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Backup file {path.name} is missing or linked.")
    with path.open("rb") as stream:
        return {"sha256": file_digest(stream, "sha256").hexdigest(), "bytes": os.fstat(stream.fileno()).st_size}


def verify_cartridge(path: Path) -> None:
    try:
        with ZipFile(path) as package:
            if "imsmanifest.xml" not in package.namelist() or package.testzip() is not None:
                raise ValueError("Canvas did not return a complete Common Cartridge.")
    except (BadZipFile, RuntimeError):
        raise ValueError("Canvas did not return a readable Common Cartridge.") from None


def export_receipt(path: Path) -> Path:
    return path.with_name(f"{path.name}.json")

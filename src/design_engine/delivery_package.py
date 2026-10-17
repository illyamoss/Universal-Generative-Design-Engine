"""Portable engineering packages retain pinned geometry and managed dependencies."""

import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any

MAX_PACKAGE_BYTES = 256 * 1024 * 1024


def referenced_artifacts(value: object) -> set[str]:
    """Find managed references, including assembly maps, without trusting paths or labels."""
    if isinstance(value, str):
        return {value} if re.fullmatch(r"art_[0-9a-f]{32}", value) else set()
    if isinstance(value, dict):
        return set().union(*(referenced_artifacts(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(referenced_artifacts(item) for item in value))
    return set()


def build_package(
    temporary: Path,
    manifest: dict[str, Any],
    document: dict[str, Any],
    files: list[tuple[str, Path, str]],
) -> tuple[Path, Path]:
    if sum(path.stat().st_size for _, path, _ in files) > MAX_PACKAGE_BYTES:
        raise ValueError("Delivery exceeds the 256 MiB package budget")
    revision_path = temporary / "revision.json"
    revision_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    files = [*files, ("revision.json", revision_path, "pinned_revision_document")]
    manifest["files"] = [
        {
            "path": name,
            "role": role,
            "size_bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for name, path, role in files
    ]
    manifest_path = temporary / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    package = temporary / "delivery.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(manifest_path, "manifest.json")
        for name, path, _ in files:
            archive.write(path, name)
    if package.stat().st_size > MAX_PACKAGE_BYTES:
        raise ValueError("Delivery exceeds the 256 MiB package budget")
    return manifest_path, package

# -*- coding: utf-8 -*-
"""Small persistent cache helpers for OCR and code-check results."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


CACHE_VERSION = 1


def cache_root() -> Path:
    """Return the persistent cache root.

    DOCPIPE_CACHE_DIR overrides the location (used by tests and advanced users).
    Default: %LOCALAPPDATA%\\document-pipeline\\cache on Windows,
    ~/.cache/document-pipeline on other systems.
    """
    override = os.environ.get("DOCPIPE_CACHE_DIR")
    if override:
        root = Path(override).expanduser()
    elif os.name == "nt":
        base = (
            os.environ.get("LOCALAPPDATA")
            or os.environ.get("USERPROFILE")
            or tempfile.gettempdir()
        )
        root = Path(base) / "document-pipeline" / "cache"
    else:
        base = os.environ.get("XDG_CACHE_HOME")
        root = (Path(base) if base else Path.home() / ".cache") / "document-pipeline"
    root.mkdir(parents=True, exist_ok=True)
    return root


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_file(kind: str, key: str) -> Path:
    path = cache_root() / kind / f"{key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path

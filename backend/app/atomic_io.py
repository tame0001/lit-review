"""Atomic filesystem write helpers for vault notes and local state files."""

import os
from pathlib import Path
import tempfile

from .text_utils import sanitize_utf8


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text to a hidden temp file in `path.parent`, fsync, and replace `path`."""
    if encoding.lower().replace("-", "") == "utf8":
        content = sanitize_utf8(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

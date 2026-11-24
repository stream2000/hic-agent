"""Resolve and verify file records declared as inputs to an operation."""

from pathlib import Path
import re

from ..plan_freshness import file_digest


COUNT_ARCHIVE = "count_archive"
FILE_RECORD_KEYS = {"path", "sha256", "size", "mtime_ns"}


def is_file_fact(name, value):
    """A declared fact that names a file, by its form: a file record {path[, sha256]} (any fact name), or count_archive
    given as a bare path. The engine resolves each to {path, sha256}, computing the digest from the path alone and
    refusing one that does not match; the caller never has to hash a file."""
    if name == COUNT_ARCHIVE:
        return True
    return isinstance(value, dict) and isinstance(value.get("path"), str) and set(value) <= FILE_RECORD_KEYS


class FileRecordError(ValueError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def file_record(value, *, with_stat=False):
    """Return an absolute path and SHA-256, verifying any caller-supplied digest."""
    record = dict(value) if isinstance(value, dict) else {"path": value}
    path = record.get("path")
    if not isinstance(path, str) or not path.strip():
        raise FileRecordError("a file record needs a path", example={"path": "/absolute/path/to/file"})
    expected = record.get("sha256", "")
    if "sha256" in record and (not isinstance(expected, str)
                              or not re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", expected)):
        raise FileRecordError("sha256 must have 64 hexadecimal digits",
                              example={"path": path}, hint="Give the path alone to let the engine compute the SHA-256.")
    try:
        path = Path(path).expanduser().resolve()
        stat = path.stat()
        actual = "sha256:" + file_digest(path, stat)
    except (OSError, ValueError, RuntimeError) as exc:   # a missing or unreadable file is a refusal, not a crash
        raise FileRecordError(f"cannot read file: {exc}", example={"path": "/absolute/path/to/file"}) from exc
    if expected:
        expected = "sha256:" + expected.removeprefix("sha256:").lower()
        if expected != actual:
            raise FileRecordError(f"SHA-256 mismatch for {path}: supplied {expected}, computed {actual}",
                                  expected=expected, actual=actual)
    record.update(path=str(path), sha256=actual)
    if with_stat:
        record.update(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
    return record

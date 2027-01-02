# SPDX-License-Identifier: GPL-3.0-or-later
"""Text sanitization and memory-bounded, symlink-safe I/O primitives."""

from __future__ import annotations

import os
import re
import stat
import sys


class TextSanitizer:
    """Sanitizes strings for curses/stderr/stdout and handles Unicode/ASCII truncation."""

    CTRL_CHARS_RE = re.compile(
        r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
    )

    @classmethod
    def configure_pattern(cls, pattern: str) -> None:
        """Applies an externally defined control-character regex if valid."""
        if not isinstance(pattern, str) or not pattern:
            return
        try:
            cls.CTRL_CHARS_RE = re.compile(pattern)
        except re.error:
            pass

    @classmethod
    def sanitize(cls, text: str) -> str:
        """Strips C0/C1 control, BiDi override, and zero-width characters; expands tabs."""
        if not text:
            return ""
        cleaned = text.replace("\t", " ")
        return cls.CTRL_CHARS_RE.sub("", cleaned)

    @staticmethod
    def truncate(text: str, width: int, ascii_mode: bool = False) -> str:
        if width <= 0:
            return ""
        if len(text) <= width:
            return text
        if width == 1:
            return text[:1]
        if ascii_mode:
            if width <= 3:
                return text[: width - 1] + "."
            return text[: width - 3] + "..."
        return text[: width - 1] + "…"

    @classmethod
    def stderr(cls, msg: str) -> None:
        """Prints a sanitized message to stderr without control characters."""
        print(cls.sanitize(msg), file=sys.stderr)


class BoundedReader:
    """Memory-bounded binary reader (anti-OOM), strict LF splitter, and private dir helper."""

    CHUNK_SIZE = 65536

    @classmethod
    def read_bytes(cls, stream: object, max_bytes: int, label: str) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            remaining = (max_bytes + 1) - total
            data = stream.read(min(cls.CHUNK_SIZE, remaining))  # type: ignore[attr-defined]
            if not data:
                break
            chunks.append(data)
            total += len(data)
            if total > max_bytes:
                limit_mib = max(1, max_bytes // (1024 * 1024))
                raise ValueError(
                    f"Input too large ({label}): exceeds {limit_mib} MiB limit."
                )
        return b"".join(chunks)

    @staticmethod
    def split_cron_lines(text: str) -> list[str]:
        """Splits lines strictly on LF ('\\n'), matching cron, stripping only a trailing CR."""
        if not text:
            return []
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        return [line[:-1] if line.endswith("\r") else line for line in lines]

    @classmethod
    def read_regular_file(
        cls,
        path: str,
        max_bytes: int,
        label: str,
        reject_symlink: bool = True,
    ) -> bytes:
        """Opens a regular file safely (O_NOFOLLOW/O_NONBLOCK + fstat S_ISREG) and reads bounded bytes."""
        if reject_symlink and os.path.islink(path):
            raise OSError(f"Refusing to follow symlink: {label}")
        if os.path.isdir(path):
            raise IsADirectoryError(f"Path is a directory: {label}")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        if reject_symlink and hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        if hasattr(os, "O_NONBLOCK"):
            flags |= os.O_NONBLOCK
        fd = os.open(path, flags)
        try:
            st = os.fstat(fd)
            if stat.S_ISDIR(st.st_mode):
                raise IsADirectoryError(f"Path is a directory: {label}")
            if not stat.S_ISREG(st.st_mode):
                raise OSError(f"Refusing to read non-regular file: {label}")
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                return cls.read_bytes(fh, max_bytes, label)
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    @staticmethod
    def ensure_private_dir(path: str, tighten_existing: bool = False) -> None:
        """Creates a directory with 0700 permissions, rejecting symlinks and tightening owned dirs."""
        abs_dir = os.path.abspath(path)
        if os.path.islink(abs_dir):
            raise OSError("target directory is a symlink")
        existed = os.path.isdir(abs_dir)
        os.makedirs(abs_dir, mode=0o700, exist_ok=True)
        if os.name == "posix":
            st = os.lstat(abs_dir)
            if stat.S_ISLNK(st.st_mode):
                raise OSError("target directory is a symlink")
            should_tighten = (
                (not existed)
                or tighten_existing
                or (os.path.basename(abs_dir) in ("cronlens", "backups", "definitions"))
            )
            if should_tighten and hasattr(os, "getuid") and st.st_uid == os.getuid():
                if stat.S_IMODE(st.st_mode) != 0o700:
                    try:
                        os.chmod(abs_dir, 0o700)
                    except OSError:
                        pass

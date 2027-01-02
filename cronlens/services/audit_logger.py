# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only, sanitized, NFS-safe locking, size-rotating persistent audit logger."""

from __future__ import annotations

import datetime
import getpass
import os
import stat
import time

try:
    import fcntl
except ImportError:  # Non-POSIX platforms (e.g. Windows)
    fcntl = None  # type: ignore[assignment]

from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry


class AuditLogger:
    """Append-only, sanitized, size-rotating audit logger for user & recovery operations."""

    DEFAULT_MAX_BYTES: int = DefinitionRegistry.get_limit(
        "default_audit_max_bytes", 5 * 1024 * 1024
    )
    MAX_ROTATED_FILES: int = DefinitionRegistry.get_limit("audit_max_rotated_files", 3)
    MAX_READ_BYTES: int = DefinitionRegistry.get_limit("max_audit_read_bytes", 10 * 1024 * 1024)
    LOCK_RETRIES: int = DefinitionRegistry.get_limit("audit_lock_retries", 20)
    LOCK_SLEEP_SEC: float = DefinitionRegistry.get_limit("audit_lock_sleep_sec", 0.025)

    def __init__(
        self,
        log_path: str | None = None,
        enabled: bool = True,
        max_bytes: int = DEFAULT_MAX_BYTES,
        verbose: bool = False,
    ) -> None:
        self.log_path = self.resolve_path(log_path)
        self.enabled = enabled
        self.max_bytes = max(0, max_bytes)
        self.verbose = verbose

    @staticmethod
    def default_path() -> str:
        xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".local", "state")
        if xdg_state:
            expanded = os.path.expanduser(xdg_state)
            base_dir = expanded if os.path.isabs(expanded) else default_base
        else:
            base_dir = default_base
        return os.path.join(base_dir, "cronlens", "audit.log")

    @classmethod
    def resolve_path(cls, explicit_path: str | None) -> str:
        if explicit_path and explicit_path.strip():
            return os.path.abspath(os.path.expanduser(explicit_path.strip()))
        return os.path.abspath(cls.default_path())

    @staticmethod
    def _clean_field(value: str) -> str:
        cleaned = TextSanitizer.sanitize(value).replace("|", "/").strip()
        return cleaned if cleaned else "-"

    @classmethod
    def format_entry(
        cls,
        action: str,
        target: str = "-",
        result: str = "ok",
        details: str = "",
        now: datetime.datetime | None = None,
        user: str | None = None,
        pid: int | None = None,
    ) -> str:
        ref = now if now is not None else datetime.datetime.now()
        ts = ref.isoformat(timespec="seconds")
        if user is None:
            try:
                user_val = getpass.getuser()
            except Exception:
                user_val = os.environ.get("USER", "unknown")
        else:
            user_val = user
        pid_val = os.getpid() if pid is None else pid
        return (
            f"{ts} | {cls._clean_field(user_val)} | {pid_val} | "
            f"{cls._clean_field(action)} | {cls._clean_field(target)} | "
            f"{cls._clean_field(result)} | {cls._clean_field(details)}"
        )

    @staticmethod
    def parse_entry(line: str) -> dict[str, str]:
        parts = [p.strip() for p in line.split("|", 6)]
        if len(parts) == 7:
            return {
                "timestamp": parts[0],
                "user": parts[1],
                "pid": parts[2],
                "action": parts[3],
                "target": parts[4],
                "result": parts[5],
                "details": parts[6],
            }
        return {"raw": line}

    @classmethod
    def _rotate_if_needed(cls, abs_path: str, max_bytes: int) -> None:
        if max_bytes <= 0 or not os.path.isfile(abs_path) or os.path.islink(abs_path):
            return
        try:
            size = os.path.getsize(abs_path)
        except OSError:
            return
        if size < max_bytes:
            return

        for idx in range(cls.MAX_ROTATED_FILES - 1, 0, -1):
            src = f"{abs_path}.{idx}"
            dst = f"{abs_path}.{idx + 1}"
            if os.path.islink(src) or os.path.islink(dst):
                raise OSError("rotated audit log path is a symlink")
            if os.path.isfile(src):
                os.replace(src, dst)
        first_rot = f"{abs_path}.1"
        if os.path.islink(first_rot):
            raise OSError("rotated audit log path is a symlink")
        os.replace(abs_path, first_rot)

    def log(
        self,
        action: str,
        target: str = "-",
        result: str = "ok",
        details: str = "",
        now: datetime.datetime | None = None,
    ) -> tuple[bool, str]:
        """Appends a sanitized audit record safely. Never raises on I/O errors."""
        if not self.enabled:
            return True, ""
        line = self.format_entry(
            action=action,
            target=target,
            result=result,
            details=details,
            now=now,
        )
        try:
            abs_path = os.path.abspath(self.log_path)
            if os.path.islink(abs_path):
                return False, "Error writing audit log: target path is a symlink"
            parent = os.path.dirname(abs_path)
            if parent:
                BoundedReader.ensure_private_dir(parent, tighten_existing=True)

            lock_fd = -1
            lock_acquired = False
            if fcntl is not None and parent:
                lock_path = os.path.join(parent, ".audit.lock")
                if not os.path.islink(lock_path):
                    lflags = os.O_CREAT | os.O_RDWR
                    if hasattr(os, "O_NOFOLLOW"):
                        lflags |= os.O_NOFOLLOW
                    try:
                        lock_fd = os.open(lock_path, lflags, 0o600)
                        for _ in range(max(1, self.LOCK_RETRIES)):
                            try:
                                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                lock_acquired = True
                                break
                            except BlockingIOError:
                                time.sleep(self.LOCK_SLEEP_SEC)
                    except OSError:
                        if lock_fd >= 0:
                            try:
                                os.close(lock_fd)
                            except OSError:
                                pass
                            lock_fd = -1
            try:
                self._rotate_if_needed(abs_path, self.max_bytes)
                flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(abs_path, flags, 0o600)
                try:
                    try:
                        os.chmod(fd, 0o600)
                    except OSError:
                        pass
                    with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as fh:
                        fh.write(line + "\n")
                        fh.flush()
                        os.fsync(fh.fileno())
                        fd = -1
                finally:
                    if fd >= 0:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
            finally:
                if lock_fd >= 0:
                    if lock_acquired and fcntl is not None:
                        try:
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                        except OSError:
                            pass
                    try:
                        os.close(lock_fd)
                    except OSError:
                        pass
            return True, line
        except OSError as exc:
            return False, f"Error writing audit log: {exc}"

    @classmethod
    def _read_tail_bytes(cls, abs_path: str, tail: int) -> bytes:
        """Reads only the trailing bytes needed for `tail` lines (O_NOFOLLOW + S_ISREG)."""
        if os.path.islink(abs_path):
            raise OSError(f"Refusing to follow symlink: {abs_path}")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        if hasattr(os, "O_NONBLOCK"):
            flags |= os.O_NONBLOCK
        fd = os.open(abs_path, flags)
        try:
            st = os.fstat(fd)
            if stat.S_ISDIR(st.st_mode):
                raise IsADirectoryError(f"Path is a directory: {abs_path}")
            if not stat.S_ISREG(st.st_mode):
                raise OSError(f"Refusing to read non-regular file: {abs_path}")
            file_size = st.st_size
            if file_size <= 0:
                return b""
            if file_size > cls.MAX_READ_BYTES:
                limit_mib = max(1, cls.MAX_READ_BYTES // (1024 * 1024))
                raise ValueError(
                    f"Input too large ({abs_path}): exceeds {limit_mib} MiB limit."
                )
            with os.fdopen(fd, "rb") as fh:
                fd = -1
                block = BoundedReader.CHUNK_SIZE
                pos = file_size
                chunks: list[bytes] = []
                newlines = 0
                needed = tail + 1
                while pos > 0 and newlines <= needed:
                    step = min(block, pos)
                    pos -= step
                    fh.seek(pos)
                    buf = fh.read(step)
                    chunks.append(buf)
                    newlines += buf.count(b"\n")
                chunks.reverse()
                data = b"".join(chunks)
                # Drop partial leading line if we did not reach BOF
                if pos > 0:
                    nl_idx = data.find(b"\n")
                    if nl_idx != -1:
                        data = data[nl_idx + 1 :]
                return data
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass

    @classmethod
    def read_entries(cls, log_path: str, tail: int = 50) -> list[str]:
        """Reads sanitized audit log entries (last `tail` lines via reverse seek, or all if tail <= 0)."""
        abs_path = os.path.abspath(log_path)
        if os.path.islink(abs_path):
            raise ValueError("Audit log path cannot be a symlink.")
        if not os.path.exists(abs_path):
            return []
        if tail > 0:
            raw_bytes = cls._read_tail_bytes(abs_path, tail)
        else:
            raw_bytes = BoundedReader.read_regular_file(
                abs_path, cls.MAX_READ_BYTES, abs_path, reject_symlink=True
            )
        lines = [
            TextSanitizer.sanitize(ln)
            for ln in BoundedReader.split_cron_lines(
                raw_bytes.decode("utf-8", errors="replace")
            )
            if ln.strip()
        ]
        if tail > 0:
            return lines[-tail:]
        return lines

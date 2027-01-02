# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, timeout-protected crontab reader and writer (stdin, local file, crontab -l / -)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import threading

from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry


class CrontabLoader:
    """Loads crontab lines from stdin, a local file, or `crontab -l`, and safely writes via `crontab -`."""

    TIMEOUT_SEC: int = DefinitionRegistry.get_limit("crontab_timeout_sec", 10)
    PROC_WAIT_TIMEOUT_SEC: float = DefinitionRegistry.get_limit("proc_wait_timeout_sec", 2.0)
    MAX_CRONTAB_BYTES: int = DefinitionRegistry.get_limit("max_crontab_bytes", 10 * 1024 * 1024)
    MAX_STDERR_BYTES: int = DefinitionRegistry.get_limit("max_stderr_bytes", 64 * 1024)

    @classmethod
    def _trusted_search_path(cls) -> str:
        paths = DefinitionRegistry.get_security().get(
            "trusted_crontab_paths", ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        )
        valid = [str(p) for p in paths if isinstance(p, str) and p.strip()]
        return ":".join(valid) if valid else "/usr/bin:/bin:/usr/sbin:/sbin"

    @classmethod
    def find_crontab_binary(cls) -> str | None:
        """Prefers standard system paths for 'crontab' before searching user PATH."""
        return (
            shutil.which("crontab", path=cls._trusted_search_path())
            or shutil.which("crontab")
        )

    @classmethod
    def load_lines(cls, source: str | None, require_tty: bool = True) -> list[str]:
        if source == "-":
            return cls._read_stdin(require_tty=require_tty)
        if source:
            return cls._read_file(source)
        return cls._read_system_crontab()

    @classmethod
    def _read_stdin(cls, require_tty: bool = True) -> list[str]:
        tty_fd: int | None = None
        if require_tty:
            if not sys.stdout.isatty():
                TextSanitizer.stderr(
                    "Error: this tool requires an interactive terminal (TTY)."
                )
                sys.exit(1)
            try:
                tty_fd = os.open("/dev/tty", os.O_RDONLY)
            except OSError as exc:
                TextSanitizer.stderr(
                    f"Error: unable to open interactive terminal (/dev/tty): {exc}"
                )
                sys.exit(1)
        try:
            raw_bytes = BoundedReader.read_bytes(sys.stdin.buffer, cls.MAX_CRONTAB_BYTES, "stdin")
            data = BoundedReader.split_cron_lines(raw_bytes.decode("utf-8", errors="replace"))
            if tty_fd is not None:
                os.dup2(tty_fd, 0)
        except ValueError as exc:
            TextSanitizer.stderr(f"Error: {exc}")
            sys.exit(1)
        except OSError as exc:
            TextSanitizer.stderr(
                f"Error: unable to attach stdin to terminal (/dev/tty): {exc}"
            )
            sys.exit(1)
        finally:
            if tty_fd is not None:
                try:
                    os.close(tty_fd)
                except OSError:
                    pass
        return data

    @classmethod
    def read_file_optional(cls, source: str) -> tuple[bool, str, str]:
        """Reads a local crontab file safely without exiting (for real-time change polling)."""
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            if hasattr(os, "O_NONBLOCK"):
                flags |= os.O_NONBLOCK
            fd = os.open(source, flags)
            try:
                st = os.fstat(fd)
                if stat.S_ISDIR(st.st_mode):
                    return False, "", f"Path is a directory: {source}"
                if stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
                    return False, "", f"Refusing to read FIFO/socket: {source}"
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    raw_bytes = BoundedReader.read_bytes(fh, cls.MAX_CRONTAB_BYTES, source)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            return True, raw_bytes.decode("utf-8", errors="replace"), ""
        except (OSError, ValueError) as exc:
            return False, "", str(exc)

    @classmethod
    def _read_file(cls, source: str) -> list[str]:
        try:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            if hasattr(os, "O_NONBLOCK"):
                flags |= os.O_NONBLOCK
            fd = os.open(source, flags)
            try:
                st = os.fstat(fd)
                if stat.S_ISDIR(st.st_mode):
                    raise IsADirectoryError(f"Path is a directory: {source}")
                if stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
                    raise OSError(f"Refusing to read FIFO/socket: {source}")
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    raw_bytes = BoundedReader.read_bytes(fh, cls.MAX_CRONTAB_BYTES, source)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            return BoundedReader.split_cron_lines(raw_bytes.decode("utf-8", errors="replace"))
        except FileNotFoundError:
            TextSanitizer.stderr(f"Error: file not found: {source}")
            sys.exit(1)
        except IsADirectoryError:
            TextSanitizer.stderr(f"Error: path is a directory: {source}")
            sys.exit(1)
        except PermissionError:
            TextSanitizer.stderr(f"Error: permission denied reading: {source}")
            sys.exit(1)
        except ValueError as exc:
            TextSanitizer.stderr(f"Error: {exc}")
            sys.exit(1)
        except OSError as exc:
            TextSanitizer.stderr(f"Error reading '{source}': {exc}")
            sys.exit(1)

    @classmethod
    def _run_crontab_list(cls) -> tuple[bool, str, str, bool]:
        """Executes `crontab -l` with bounded stdout/stderr and timeout.

        Returns (ok, stdout_text, error_msg, is_no_crontab).
        """
        crontab_bin = cls.find_crontab_binary()
        if not crontab_bin:
            return False, "", "'crontab' command not found in PATH.", False

        try:
            proc = subprocess.Popen(
                [crontab_bin, "-l"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError:
            return False, "", "'crontab' command not found in PATH.", False
        except OSError as exc:
            return False, "", f"Error executing 'crontab -l': {exc}", False

        timed_out = threading.Event()

        def _on_timeout() -> None:
            timed_out.set()
            try:
                proc.kill()
            except OSError:
                pass

        stderr_chunks: list[bytes] = []

        def _drain_stderr() -> None:
            if proc.stderr is None:
                return
            captured = 0
            try:
                while True:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        break
                    if captured < cls.MAX_STDERR_BYTES:
                        take = chunk[: cls.MAX_STDERR_BYTES - captured]
                        stderr_chunks.append(take)
                        captured += len(take)
            except OSError:
                pass

        timer = threading.Timer(cls.TIMEOUT_SEC, _on_timeout)
        timer.daemon = True
        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        timer.start()
        stderr_thread.start()

        oversized_msg: str | None = None
        read_error: str | None = None
        raw_stdout = b""
        try:
            if proc.stdout is not None:
                raw_stdout = BoundedReader.read_bytes(
                    proc.stdout, cls.MAX_CRONTAB_BYTES, "'crontab -l' output"
                )
        except ValueError as exc:
            oversized_msg = str(exc)
            try:
                proc.kill()
            except OSError:
                pass
        except OSError as exc:
            read_error = str(exc)
            try:
                proc.kill()
            except OSError:
                pass
        finally:
            try:
                proc.wait(timeout=cls.PROC_WAIT_TIMEOUT_SEC)
            except (OSError, subprocess.TimeoutExpired):
                pass
            timer.cancel()
            stderr_thread.join(timeout=1.0)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

        if oversized_msg is not None:
            return False, "", oversized_msg, False
        if timed_out.is_set():
            return False, "", f"timeout ({cls.TIMEOUT_SEC}s) while reading 'crontab -l'.", False
        if read_error is not None:
            return False, "", f"Error executing 'crontab -l': {read_error}", False
        if proc.returncode != 0:
            err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            if "no crontab for" in err_text.lower():
                return False, "", err_text, True
            return False, "", err_text or f"exit code {proc.returncode}", False
        return True, raw_stdout.decode("utf-8", errors="replace"), "", False

    @classmethod
    def _read_system_crontab(cls) -> list[str]:
        ok, stdout_text, err_msg, _no_cron = cls._run_crontab_list()
        if not ok:
            if (
                err_msg.startswith("Error ")
                or err_msg.startswith("Input too large")
                or err_msg.startswith("timeout")
                or err_msg.startswith("'crontab'")
            ):
                TextSanitizer.stderr(
                    f"Error: {err_msg}" if not err_msg.startswith("Error") else err_msg
                )
            else:
                TextSanitizer.stderr(f"Error reading crontab -l: {err_msg}")
            sys.exit(1)
        return BoundedReader.split_cron_lines(stdout_text)

    @classmethod
    def read_system_crontab_optional(cls) -> tuple[bool, str, str]:
        """Reads live `crontab -l` without exiting; handles empty/'no crontab' gracefully."""
        ok, stdout_text, err_msg, is_no_crontab = cls._run_crontab_list()
        if is_no_crontab:
            return True, "", ""
        if not ok:
            return False, "", err_msg
        return True, stdout_text, ""

    @classmethod
    def write_system_crontab(cls, raw_text: str) -> tuple[bool, str]:
        """Applies raw_text to the current user's crontab via `crontab -` safely."""
        if "\x00" in raw_text:
            return False, "Error: crontab payload contains NUL bytes."
        crontab_bin = cls.find_crontab_binary()
        if not crontab_bin:
            return False, "Error: 'crontab' command not found in PATH."
        payload = raw_text
        if payload and not payload.endswith("\n"):
            payload += "\n"
        encoded = payload.encode("utf-8")
        if len(encoded) > cls.MAX_CRONTAB_BYTES:
            limit_mib = max(1, cls.MAX_CRONTAB_BYTES // (1024 * 1024))
            return False, f"Error: crontab payload exceeds {limit_mib} MiB limit."
        try:
            proc = subprocess.Popen(
                [crontab_bin, "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError:
            return False, "Error: 'crontab' command not found in PATH."
        except OSError as exc:
            return False, TextSanitizer.sanitize(f"Error executing 'crontab -': {exc}")

        timed_out = threading.Event()

        def _on_timeout() -> None:
            timed_out.set()
            try:
                proc.kill()
            except OSError:
                pass

        stderr_chunks: list[bytes] = []

        def _drain_stream(stream: object, collect: bool) -> None:
            if stream is None:
                return
            captured = 0
            try:
                while True:
                    chunk = stream.read(4096)  # type: ignore[attr-defined]
                    if not chunk:
                        break
                    if collect and captured < cls.MAX_STDERR_BYTES:
                        take = chunk[: cls.MAX_STDERR_BYTES - captured]
                        stderr_chunks.append(take)
                        captured += len(take)
            except OSError:
                pass

        timer = threading.Timer(cls.TIMEOUT_SEC, _on_timeout)
        timer.daemon = True
        stdout_thread = threading.Thread(
            target=_drain_stream, args=(proc.stdout, False), daemon=True
        )
        stderr_thread = threading.Thread(
            target=_drain_stream, args=(proc.stderr, True), daemon=True
        )
        timer.start()
        stdout_thread.start()
        stderr_thread.start()

        write_error: str | None = None
        try:
            if proc.stdin is not None:
                proc.stdin.write(encoded)
                proc.stdin.close()
        except BrokenPipeError:
            pass
        except OSError as exc:
            write_error = str(exc)
        finally:
            try:
                proc.wait(timeout=cls.PROC_WAIT_TIMEOUT_SEC)
            except (OSError, subprocess.TimeoutExpired):
                pass
            timer.cancel()
            stdout_thread.join(timeout=1.0)
            stderr_thread.join(timeout=1.0)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

        if timed_out.is_set():
            return False, f"Error: timeout ({cls.TIMEOUT_SEC}s) while applying 'crontab -'."
        if proc.returncode != 0:
            err_msg = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip() or (
                write_error or f"exit code {proc.returncode}"
            )
            return False, TextSanitizer.sanitize(f"Error applying crontab: {err_msg}")
        if write_error is not None:
            return False, TextSanitizer.sanitize(f"Error executing 'crontab -': {write_error}")
        return True, "Crontab restored successfully."

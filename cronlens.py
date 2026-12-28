#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# cronlens - Minimal, read-only curses TUI viewer for crontab.
# Copyright (C) 2026 Carmelo Gargano (melo70)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# See LICENSE for the full license text and docs/CHANGELOG.md for version history.
"""
cronlens.py - Minimal, zero-dependency curses TUI viewer for crontab.

Usage:
  python3 cronlens.py                   # read from: crontab -l
  python3 cronlens.py my_crontab.txt    # read from file
  crontab -l | python3 cronlens.py -    # read from stdin
  python3 cronlens.py --theme Nord      # start with a specific color theme
  python3 cronlens.py --list-themes     # list themes with ANSI color preview
  python3 cronlens.py --no-color        # start in Black & White mode
  python3 cronlens.py --ascii           # use ASCII borders (+-|)
  python3 cronlens.py --json            # export crontab as JSON (no TTY needed)
  python3 cronlens.py --system /etc/crontab  # view 6-field system crontab
  python3 cronlens.py --backup -m "pre-deploy"  # snapshot active crontab (no Git)
  python3 cronlens.py --list-backups    # list saved crontab snapshots
  python3 cronlens.py --diff <ID>       # diff snapshot vs live crontab
  python3 cronlens.py --restore <ID>    # restore snapshot (with pre-restore backup)
  python3 cronlens.py --log --tail 30   # view recent audit log entries
  python3 cronlens.py --config my.ini   # load/save a custom config file
  python3 cronlens.py --version         # print version and exit

Keyboard shortcuts:
  Up/Down, j/k    Move selection (switch job in detail modal, scroll in modals)
  PgUp/PgDn       Scroll one page (also inside modals)
  g / G           Jump to top / bottom (also inside modals)
  /               Filter by dir, script, time, expression, or comment (Esc to clear)
  s               Cycle sort order (original / time / directory)
  S               Create immediate backup snapshot of current crontab
  v / V           Open Backups & Versioning modal (history, diff, guided restore)
  l / L           Open read-only Audit Log modal
  f               Toggle compact view / 5-field cron view
  r               Toggle cleaned command / raw command (--raw)
  e               Show crontab environment variables (if any)
  t               Open interactive color theme picker
  b               Toggle Black & White mode
  c / C           Cycle color theme forward / backward (also in detail modal)
  w               Save current preferences to config.ini
  Enter / Space   Open centered detail modal
  ? / h           Show keyboard shortcuts help modal
  Ctrl+L / F5     Force full screen redraw and color reinitialization
  q               Quit
"""

from __future__ import annotations

import argparse
import calendar
import configparser
import curses
import datetime
import difflib
import getpass
import hashlib
import json
import locale
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from dataclasses import dataclass

try:
    import fcntl
except ImportError:  # Non-POSIX platforms (e.g. Windows)
    fcntl = None  # type: ignore[assignment]

__version__ = "1.10.0"


# ---------------------------------------------------------------------------
# Exceptions and Domain Models
# ---------------------------------------------------------------------------


class _SignalExit(BaseException):
    """Controlled exception to exit curses cleanly on SIGTERM/SIGHUP."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"Signal {signum}")
        self.signum = signum


@dataclass
class CronEntry:
    """Represents a single active job parsed from the crontab."""

    index: int
    minute: str
    hour: str
    dom: str
    month: str
    dow: str
    ora_label: str
    freq_label: str
    directory: str
    script: str
    executable: str
    options: str
    profile: str
    redirect: str
    raw_cmd: str
    raw_line: str
    sort_time: tuple[int, int, str]
    comment: str = "-"
    user: str = "-"

    @property
    def cron_expression(self) -> str:
        if self.minute.startswith("@"):
            return self.minute
        return f"{self.minute} {self.hour} {self.dom} {self.month} {self.dow}"

    @property
    def schedule_summary(self) -> str:
        if self.freq_label != "-":
            return f"{self.ora_label}  ({self.freq_label})"
        return self.ora_label

    @property
    def human_schedule(self) -> str:
        return CronSchedule.describe(
            self.minute, self.hour, self.dom, self.month, self.dow
        )

    def next_run(self, now: datetime.datetime | None = None) -> datetime.datetime | None:
        return CronSchedule.next_run(
            self.minute, self.hour, self.dom, self.month, self.dow, now=now
        )

    def next_run_display(self, now: datetime.datetime | None = None) -> str:
        return CronSchedule.format_next_run(
            self.minute, self.hour, self.dom, self.month, self.dow, now=now
        )

    def matches_filter(self, query_lower: str) -> bool:
        if not query_lower:
            return True
        return (
            query_lower in self.directory.lower()
            or query_lower in self.script.lower()
            or query_lower in self.raw_cmd.lower()
            or query_lower in self.ora_label.lower()
            or query_lower in self.freq_label.lower()
            or query_lower in self.cron_expression.lower()
            or query_lower in self.human_schedule.lower()
            or (self.comment != "-" and query_lower in self.comment.lower())
            or (self.user != "-" and query_lower in self.user.lower())
        )

    def row_cells(
        self, full_cron: bool, raw_mode: bool, show_user: bool = False
    ) -> list[str]:
        job_num = str(self.index + 1)
        dir_val = "-" if raw_mode else self.directory
        cmd_val = self.raw_cmd if raw_mode else self.script
        if full_cron:
            if show_user:
                return [
                    job_num,
                    self.minute,
                    self.hour,
                    self.dom,
                    self.month,
                    self.dow,
                    self.user,
                    dir_val,
                    cmd_val,
                ]
            return [
                job_num,
                self.minute,
                self.hour,
                self.dom,
                self.month,
                self.dow,
                dir_val,
                cmd_val,
            ]
        if show_user:
            return [job_num, self.ora_label, self.freq_label, self.user, dir_val, cmd_val]
        return [job_num, self.ora_label, self.freq_label, dir_val, cmd_val]

    def to_dict(self, now: datetime.datetime | None = None) -> dict[str, object]:
        nxt = self.next_run(now=now)
        return {
            "index": self.index,
            "schedule": {
                "expression": self.cron_expression,
                "minute": self.minute,
                "hour": self.hour,
                "dom": self.dom,
                "month": self.month,
                "dow": self.dow,
                "time_label": self.ora_label,
                "frequency": self.freq_label,
                "human": self.human_schedule,
                "next_run": nxt.isoformat(timespec="seconds") if nxt is not None else None,
            },
            "user": None if self.user == "-" else self.user,
            "directory": None if self.directory == "-" else self.directory,
            "script": self.script,
            "executable": None if self.executable == "-" else self.executable,
            "options": None if self.options == "-" else self.options,
            "profile": None if self.profile == "-" else self.profile,
            "redirect": None if self.redirect == "-" else self.redirect,
            "comment": None if self.comment == "-" else self.comment,
            "raw_cmd": self.raw_cmd,
            "raw_line": self.raw_line,
        }

    @staticmethod
    def sort_entries(entries: list[CronEntry], sort_mode: str) -> list[CronEntry]:
        ordered = list(entries)
        if sort_mode == "time":
            ordered.sort(key=lambda e: (e.sort_time, e.index))
        elif sort_mode == "directory":
            ordered.sort(key=lambda e: (e.directory.lower(), e.sort_time, e.index))
        else:
            ordered.sort(key=lambda e: e.index)
        return ordered


@dataclass
class AppConfig:
    """Persistent user interface, backup, and audit log preferences."""

    theme: str = "Classic"
    color: bool = True
    borders: str = "auto"  # auto | ascii | unicode
    full_cron: bool = False
    raw: bool = False
    sort: str = "original"  # original | time | directory
    mouse: bool = True
    config_path: str = ""
    backup_dir: str = ""
    backup_keep: int = 50
    audit_log_file: str = ""
    audit_enabled: bool = True
    audit_max_bytes: int = 5 * 1024 * 1024
    audit_verbose: bool = False


@dataclass(frozen=True)
class BackupRecord:
    """Metadata for a single immutable crontab snapshot."""

    snapshot_id: str
    created_at: str
    sha256: str
    user: str
    source: str
    job_count: int
    env_count: int
    size_bytes: int
    message: str = ""
    cron_path: str = ""
    meta_path: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.snapshot_id,
            "created_at": self.created_at,
            "sha256": self.sha256,
            "user": self.user,
            "source": self.source,
            "job_count": self.job_count,
            "env_count": self.env_count,
            "size_bytes": self.size_bytes,
            "message": self.message,
        }


@dataclass(frozen=True)
class HelpTopic:
    """Structured interactive help entry with overview, config/CLI refs, and examples."""

    keys: str
    summary: str
    title: str
    description: str
    related: str
    examples: tuple[str, ...]


@dataclass(frozen=True)
class ColorPalette:
    """Immutable definition of a terminal color palette."""

    name: str
    title_fg: int
    accent_fg: int
    sel_fg: int
    sel_bg: int
    time_fg: int
    freq_fg: int
    dir_fg: int
    cmd_fg: int
    opt_fg: int
    env_fg: int
    bold_sections: bool = True
    requires_256: bool = False


@dataclass
class Theme:
    """Precomputed curses attributes ready for rendering."""

    name: str
    title: int
    accent: int
    selected: int
    dim: int
    time: int
    freq: int
    directory: int
    command: int
    options: int
    env: int
    raw: int

    @classmethod
    def monochrome(cls) -> Theme:
        return cls(
            name="B&W",
            title=curses.A_BOLD,
            accent=curses.A_BOLD,
            selected=curses.A_REVERSE,
            dim=curses.A_DIM,
            time=0,
            freq=curses.A_DIM,
            directory=0,
            command=0,
            options=0,
            env=curses.A_DIM,
            raw=curses.A_DIM,
        )

    def cell_attrs(self, full_cron: bool, show_user: bool = False) -> list[int]:
        if full_cron:
            if show_user:
                return [
                    self.dim,
                    self.time,
                    self.time,
                    self.freq,
                    self.freq,
                    self.freq,
                    self.accent,
                    self.directory,
                    self.command,
                ]
            return [
                self.dim,
                self.time,
                self.time,
                self.freq,
                self.freq,
                self.freq,
                self.directory,
                self.command,
            ]
        if show_user:
            return [self.dim, self.time, self.freq, self.accent, self.directory, self.command]
        return [self.dim, self.time, self.freq, self.directory, self.command]


# ---------------------------------------------------------------------------
# Text Sanitization and Bounded I/O
# ---------------------------------------------------------------------------


class TextSanitizer:
    """Sanitizes strings for curses/stderr and handles text truncation."""

    CTRL_CHARS_RE = re.compile(
        r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
    )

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
    """Memory-bounded binary reader (anti-OOM) and cron-compatible line splitter."""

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
            should_tighten = (not existed) or tighten_existing or (
                os.path.basename(abs_dir) in ("cronlens", "backups")
            )
            if should_tighten and hasattr(os, "getuid") and st.st_uid == os.getuid():
                if stat.S_IMODE(st.st_mode) != 0o700:
                    try:
                        os.chmod(abs_dir, 0o700)
                    except OSError:
                        pass


# ---------------------------------------------------------------------------
# INI Configuration Persistence
# ---------------------------------------------------------------------------


class ConfigStore:
    """Handles path resolution, loading, and atomic saving of config.ini."""

    MAX_CONFIG_BYTES = 1 * 1024 * 1024  # 1 MiB
    VALID_BORDERS = ("auto", "ascii", "unicode")
    SORT_ALIASES = {
        "original": "original",
        "time": "time",
        "directory": "directory",
        "dir": "directory",
    }
    SORT_TO_INI = {
        "original": "original",
        "time": "time",
        "directory": "directory",
    }

    @staticmethod
    def default_paths() -> tuple[str, str]:
        xdg_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".config")
        if xdg_home:
            expanded_xdg = os.path.expanduser(xdg_home)
            base_dir = expanded_xdg if os.path.isabs(expanded_xdg) else default_base
        else:
            base_dir = default_base
        xdg_path = os.path.join(base_dir, "cronlens", "config.ini")
        legacy_path = os.path.join(os.path.expanduser("~"), ".cronlens.ini")
        return xdg_path, legacy_path

    @classmethod
    def resolve_path(cls, explicit_path: str | None) -> tuple[str, bool]:
        """Returns (config_path, exists_on_disk)."""
        if explicit_path:
            expanded = os.path.expanduser(explicit_path)
            return expanded, os.path.isfile(expanded)
        xdg_path, legacy_path = cls.default_paths()
        if os.path.isfile(xdg_path):
            return xdg_path, True
        if os.path.isfile(legacy_path):
            return legacy_path, True
        return xdg_path, False

    @classmethod
    def load(cls, explicit_path: str | None) -> AppConfig:
        cfg_path, exists = cls.resolve_path(explicit_path)
        cfg = AppConfig(config_path=cfg_path)
        if explicit_path and not exists:
            TextSanitizer.stderr(f"Error: configuration file not found: {cfg_path}")
            sys.exit(1)
        if not exists:
            return cfg

        parser = configparser.ConfigParser(interpolation=None)
        try:
            raw_cfg = BoundedReader.read_regular_file(
                cfg_path, cls.MAX_CONFIG_BYTES, cfg_path, reject_symlink=False
            )
            parser.read_string(raw_cfg.decode("utf-8", errors="replace"), source=cfg_path)
        except (configparser.Error, OSError, ValueError) as exc:
            TextSanitizer.stderr(f"Warning: invalid configuration in {cfg_path}: {exc}")
            return cfg

        if parser.has_section("ui"):
            ui = parser["ui"]
            theme_val = ui.get("theme", fallback="").strip()
            if theme_val:
                cfg.theme = theme_val

            try:
                cfg.color = ui.getboolean("color", fallback=cfg.color)
            except ValueError:
                pass

            borders_val = ui.get("borders", fallback=cfg.borders).strip().lower()
            if borders_val in cls.VALID_BORDERS:
                cfg.borders = borders_val

            view_val = ui.get("view", fallback="").strip().lower()
            if view_val in ("full", "full-cron", "5-fields"):
                cfg.full_cron = True
            elif view_val == "compact":
                cfg.full_cron = False

            try:
                cfg.raw = ui.getboolean("raw", fallback=cfg.raw)
            except ValueError:
                pass

            sort_val = ui.get("sort", fallback=cfg.sort).strip().lower()
            if sort_val in cls.SORT_ALIASES:
                cfg.sort = cls.SORT_ALIASES[sort_val]

            try:
                cfg.mouse = ui.getboolean("mouse", fallback=cfg.mouse)
            except ValueError:
                pass

        if parser.has_section("backup"):
            bk = parser["backup"]
            bk_dir = bk.get("dir", fallback="").strip()
            if bk_dir:
                cfg.backup_dir = bk_dir
            try:
                keep_val = bk.getint("keep", fallback=cfg.backup_keep)
                if keep_val >= 0:
                    cfg.backup_keep = keep_val
            except ValueError:
                pass

        if parser.has_section("audit"):
            au = parser["audit"]
            log_path = au.get("log_file", fallback="").strip()
            if log_path:
                cfg.audit_log_file = log_path
            try:
                cfg.audit_enabled = au.getboolean("enabled", fallback=cfg.audit_enabled)
            except ValueError:
                pass
            try:
                max_b = au.getint("max_bytes", fallback=cfg.audit_max_bytes)
                if max_b >= 0:
                    cfg.audit_max_bytes = max_b
            except ValueError:
                pass
            try:
                cfg.audit_verbose = au.getboolean("verbose", fallback=cfg.audit_verbose)
            except ValueError:
                pass

        return cfg

    @classmethod
    def _serialize(cls, config: AppConfig) -> str:
        sort_out = cls.SORT_TO_INI.get(config.sort, "original")
        view_out = "full" if config.full_cron else "compact"
        color_out = "true" if config.color else "false"
        raw_out = "true" if config.raw else "false"
        borders_out = config.borders if config.borders in cls.VALID_BORDERS else "auto"
        mouse_out = "true" if config.mouse else "false"
        safe_theme = TextSanitizer.sanitize(config.theme).strip() or "Classic"
        safe_backup_dir = TextSanitizer.sanitize(config.backup_dir).strip()
        safe_audit_log = TextSanitizer.sanitize(config.audit_log_file).strip()

        backup_dir_line = (
            f"dir = {safe_backup_dir}"
            if safe_backup_dir
            else "# dir = ~/.local/state/cronlens/backups"
        )
        audit_log_line = (
            f"log_file = {safe_audit_log}"
            if safe_audit_log
            else "# log_file = ~/.local/state/cronlens/audit.log"
        )
        audit_enabled_out = "true" if config.audit_enabled else "false"
        audit_verbose_out = "true" if config.audit_verbose else "false"

        return (
            "# cronlens configuration file\n"
            "# Priority: defaults < config.ini < CLI flags\n"
            "# Full reference: man 5 cronlens\n\n"
            "[ui]\n"
            "# Color theme name (run 'cronlens --list-themes' to see all 18 palettes)\n"
            f"theme = {safe_theme}\n\n"
            "# Enable colors on startup (true / false)\n"
            f"color = {color_out}\n\n"
            "# Border style: auto | ascii | unicode\n"
            f"borders = {borders_out}\n\n"
            "# Initial table layout: compact | full\n"
            f"view = {view_out}\n\n"
            "# Show uncleaned raw commands on startup (true / false)\n"
            f"raw = {raw_out}\n\n"
            "# Initial sort order: original | time | directory\n"
            f"sort = {sort_out}\n\n"
            "# Enable mouse click & wheel support in TUI (true / false)\n"
            f"mouse = {mouse_out}\n\n"
            "[backup]\n"
            "# Directory for Git-free SHA-256 crontab snapshots (default: $XDG_STATE_HOME/cronlens/backups)\n"
            f"{backup_dir_line}\n\n"
            "# Maximum snapshots to retain (0 = unlimited, default: 50)\n"
            f"keep = {max(0, config.backup_keep)}\n\n"
            "[audit]\n"
            "# Path to persistent append-only audit log (default: $XDG_STATE_HOME/cronlens/audit.log)\n"
            f"{audit_log_line}\n\n"
            "# Enable audit logging (true / false)\n"
            f"enabled = {audit_enabled_out}\n\n"
            "# Rotate audit log when file size reaches max_bytes (0 = no rotation, default: 5 MiB)\n"
            f"max_bytes = {max(0, config.audit_max_bytes)}\n\n"
            "# Also record interactive UI toggles (view/raw) in the audit log (true / false)\n"
            f"verbose = {audit_verbose_out}\n"
        )

    @classmethod
    def save(cls, config: AppConfig) -> tuple[bool, str]:
        cfg_path = config.config_path
        content = cls._serialize(config)
        try:
            abs_cfg_path = os.path.abspath(cfg_path)
            if os.path.islink(abs_cfg_path):
                return False, "Error saving config: target path is a symlink"
            parent = os.path.dirname(abs_cfg_path)
            if parent:
                BoundedReader.ensure_private_dir(parent)
            tmp_path: str | None = None
            try:
                fd, tmp_path = tempfile.mkstemp(prefix=".cronlens.", suffix=".tmp", dir=parent)
                try:
                    os.chmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                    fh.flush()
                    os.fsync(fh.fileno())
                if os.path.islink(abs_cfg_path):
                    raise OSError("target path is a symlink")
                os.replace(tmp_path, abs_cfg_path)
                tmp_path = None
            finally:
                if tmp_path is not None:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            home = os.path.expanduser("~")
            if cfg_path == home:
                display_path = "~"
            elif cfg_path.startswith(home + os.sep):
                display_path = "~" + cfg_path[len(home):]
            else:
                display_path = cfg_path
            return True, f"Preferences saved to {display_path}"
        except OSError as exc:
            return False, f"Error saving config: {exc}"


# ---------------------------------------------------------------------------
# Crontab Input Loader (stdin / file / crontab -l)
# ---------------------------------------------------------------------------


class CrontabLoader:
    """Loads crontab lines from stdin, a local file, or `crontab -l`."""

    TIMEOUT_SEC = 10
    MAX_CRONTAB_BYTES = 10 * 1024 * 1024  # 10 MiB

    @staticmethod
    def find_crontab_binary() -> str | None:
        """Prefers standard system paths for 'crontab' before searching user PATH."""
        return (
            shutil.which("crontab", path="/usr/bin:/bin:/usr/sbin:/sbin")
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

    MAX_STDERR_BYTES = 64 * 1024  # 64 KiB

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
                proc.wait(timeout=2.0)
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
            if err_msg.startswith("Error ") or err_msg.startswith("Input too large") or err_msg.startswith("timeout") or err_msg.startswith("'crontab'"):
                TextSanitizer.stderr(f"Error: {err_msg}" if not err_msg.startswith("Error") else err_msg)
            else:
                TextSanitizer.stderr(f"Error reading crontab -l: {err_msg}")
            sys.exit(1)
        return BoundedReader.split_cron_lines(stdout_text)

    @classmethod
    def read_system_crontab_optional(cls) -> tuple[bool, str, str]:
        """Reads live `crontab -l` without exiting; handles empty/'no crontab' gracefully.

        Returns (ok, raw_text, error_msg). If the user currently has no crontab (e.g. after
        `crontab -r`), returns (True, "", "").
        """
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
                proc.wait(timeout=2.0)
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


# ---------------------------------------------------------------------------
# Local Git-Free Crontab Backup, Versioning & Recovery Store
# ---------------------------------------------------------------------------


class BackupStore:
    """Manages immutable, SHA-256 verified crontab snapshots without Git."""

    DEFAULT_KEEP = 50
    MAX_META_BYTES = 256 * 1024  # 256 KiB
    MAX_SUFFIX_ATTEMPTS = 1000
    SNAPSHOT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
    SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

    @staticmethod
    def default_dir() -> str:
        xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".local", "state")
        if xdg_state:
            expanded = os.path.expanduser(xdg_state)
            base_dir = expanded if os.path.isabs(expanded) else default_base
        else:
            base_dir = default_base
        return os.path.join(base_dir, "cronlens", "backups")

    @classmethod
    def resolve_dir(cls, explicit_dir: str | None) -> str:
        if explicit_dir and explicit_dir.strip():
            return os.path.abspath(os.path.expanduser(explicit_dir.strip()))
        return os.path.abspath(cls.default_dir())

    @classmethod
    def validate_id(cls, snapshot_id: str) -> bool:
        if not snapshot_id or snapshot_id in (".", "..") or ".." in snapshot_id:
            return False
        if "/" in snapshot_id or "\\" in snapshot_id:
            return False
        return bool(cls.SNAPSHOT_ID_RE.match(snapshot_id))

    @staticmethod
    def _atomic_write_text(path: str, content: str) -> None:
        abs_path = os.path.abspath(path)
        if os.path.islink(abs_path):
            raise OSError("target path is a symlink")
        parent = os.path.dirname(abs_path)
        if parent:
            BoundedReader.ensure_private_dir(parent)
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".cronlens-bk.", suffix=".tmp", dir=parent)
            try:
                os.chmod(fd, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            if os.path.islink(abs_path):
                raise OSError("target path is a symlink")
            os.replace(tmp_path, abs_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @classmethod
    def _parse_meta(
        cls, meta_path: str, cron_path: str
    ) -> BackupRecord | None:
        if os.path.islink(meta_path) or os.path.islink(cron_path):
            return None
        if not (os.path.isfile(meta_path) and os.path.isfile(cron_path)):
            return None
        try:
            raw_meta = BoundedReader.read_regular_file(
                meta_path, cls.MAX_META_BYTES, meta_path, reject_symlink=True
            )
            data = json.loads(raw_meta.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return None
            sid = str(data.get("id", "")).strip()
            if not cls.validate_id(sid):
                return None
            sha_val = str(data.get("sha256", "")).strip().lower()
            if not cls.SHA256_RE.match(sha_val):
                return None

            def _non_neg_int(val: object) -> int:
                if isinstance(val, bool):
                    raise ValueError("bool not allowed")
                return max(0, int(val))  # type: ignore[arg-type]

            return BackupRecord(
                snapshot_id=sid,
                created_at=TextSanitizer.sanitize(str(data.get("created_at", ""))),
                sha256=sha_val,
                user=TextSanitizer.sanitize(str(data.get("user", ""))),
                source=TextSanitizer.sanitize(str(data.get("source", ""))),
                job_count=_non_neg_int(data.get("job_count", 0)),
                env_count=_non_neg_int(data.get("env_count", 0)),
                size_bytes=_non_neg_int(data.get("size_bytes", 0)),
                message=TextSanitizer.sanitize(str(data.get("message", ""))),
                cron_path=cron_path,
                meta_path=meta_path,
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    @classmethod
    def list_snapshots(cls, backup_dir: str) -> list[BackupRecord]:
        """Lists all valid snapshots in backup_dir, newest first."""
        abs_dir = os.path.abspath(backup_dir)
        if not os.path.isdir(abs_dir) or os.path.islink(abs_dir):
            return []
        records: list[BackupRecord] = []
        try:
            names = os.listdir(abs_dir)
        except OSError:
            return []
        for name in names:
            if not name.endswith(".json"):
                continue
            sid = name[:-5]
            if not cls.validate_id(sid):
                continue
            meta_path = os.path.join(abs_dir, name)
            cron_path = os.path.join(abs_dir, f"{sid}.cron")
            rec = cls._parse_meta(meta_path, cron_path)
            if rec is not None and rec.snapshot_id == sid:
                records.append(rec)
        records.sort(key=lambda r: (r.created_at, r.snapshot_id), reverse=True)
        return records

    @classmethod
    def load_snapshot(
        cls, backup_dir: str, snapshot_id: str
    ) -> tuple[BackupRecord, str]:
        """Loads a snapshot and verifies its SHA-256 checksum."""
        if not cls.validate_id(snapshot_id):
            raise ValueError(f"Invalid snapshot ID: '{snapshot_id}'")
        abs_dir = os.path.abspath(backup_dir)
        if os.path.islink(abs_dir):
            raise ValueError("Backup directory cannot be a symlink.")
        meta_path = os.path.join(abs_dir, f"{snapshot_id}.json")
        cron_path = os.path.join(abs_dir, f"{snapshot_id}.cron")
        if os.path.islink(meta_path) or os.path.islink(cron_path):
            raise ValueError(f"Snapshot '{snapshot_id}' points to a symlink.")
        rec = cls._parse_meta(meta_path, cron_path)
        if rec is None:
            raise FileNotFoundError(f"Snapshot not found or corrupted: '{snapshot_id}'")
        raw_bytes = BoundedReader.read_regular_file(
            cron_path, CrontabLoader.MAX_CRONTAB_BYTES, cron_path, reject_symlink=True
        )
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not rec.sha256 or actual_sha != rec.sha256:
            raise ValueError(
                f"Integrity check failed for '{snapshot_id}': "
                f"expected SHA-256 {rec.sha256[:12]}, got {actual_sha[:12]}."
            )
        return rec, raw_bytes.decode("utf-8", errors="replace")

    @classmethod
    def _prune(
        cls,
        backup_dir: str,
        keep: int,
        protect_ids: set[str] | None = None,
    ) -> None:
        if keep <= 0:
            return
        protected = protect_ids or set()
        records = cls.list_snapshots(backup_dir)
        for old in records[keep:]:
            if old.snapshot_id in protected:
                continue
            for path in (old.cron_path, old.meta_path):
                if path and not os.path.islink(path):
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

    @classmethod
    def create_snapshot(
        cls,
        backup_dir: str,
        raw_text: str,
        source_label: str = "crontab -l",
        message: str = "",
        keep: int = DEFAULT_KEEP,
        force: bool = False,
        system_crontab: bool = False,
        now: datetime.datetime | None = None,
        protect_ids: set[str] | None = None,
    ) -> tuple[BackupRecord, bool, str]:
        """Creates an immutable crontab snapshot (deduplicating if unchanged unless force=True)."""
        abs_dir = os.path.abspath(backup_dir)
        if os.path.islink(abs_dir):
            raise OSError("Backup directory cannot be a symlink.")
        BoundedReader.ensure_private_dir(abs_dir, tighten_existing=True)

        normalized = raw_text
        if normalized and not normalized.endswith("\n"):
            normalized += "\n"
        raw_bytes = normalized.encode("utf-8")
        sha = hashlib.sha256(raw_bytes).hexdigest()

        existing = cls.list_snapshots(abs_dir)
        if not force and existing and existing[0].sha256 == sha:
            latest = existing[0]
            return latest, False, f"Unchanged since latest backup {latest.snapshot_id}"

        ref = now if now is not None else datetime.datetime.now()
        base_id = f"{ref.strftime('%Y%m%d-%H%M%S')}-{sha[:8]}"
        sid = base_id
        excl_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            excl_flags |= os.O_NOFOLLOW
        cron_path = ""
        meta_path = ""
        for attempt in range(1, cls.MAX_SUFFIX_ATTEMPTS + 1):
            sid = base_id if attempt == 1 else f"{base_id}-{attempt}"
            cand_cron = os.path.join(abs_dir, f"{sid}.cron")
            cand_meta = os.path.join(abs_dir, f"{sid}.json")
            if os.path.exists(cand_meta):
                continue
            try:
                rfd = os.open(cand_cron, excl_flags, 0o600)
                os.close(rfd)
                cron_path = cand_cron
                meta_path = cand_meta
                break
            except FileExistsError:
                continue
        if not cron_path:
            raise OSError(
                f"Unable to allocate unique snapshot ID after {cls.MAX_SUFFIX_ATTEMPTS} attempts."
            )

        lines = BoundedReader.split_cron_lines(normalized)
        job_count = len(CronParser.parse_entries(lines, system_crontab=system_crontab))
        env_count = len(CronParser.parse_env_vars(lines))
        try:
            current_user = getpass.getuser()
        except Exception:
            current_user = os.environ.get("USER", "unknown")

        record = BackupRecord(
            snapshot_id=sid,
            created_at=ref.isoformat(timespec="seconds"),
            sha256=sha,
            user=TextSanitizer.sanitize(current_user),
            source=TextSanitizer.sanitize(source_label),
            job_count=job_count,
            env_count=env_count,
            size_bytes=len(raw_bytes),
            message=TextSanitizer.sanitize(message.strip()),
            cron_path=cron_path,
            meta_path=meta_path,
        )

        try:
            cls._atomic_write_text(cron_path, normalized)
            cls._atomic_write_text(
                meta_path, json.dumps(record.to_dict(), indent=2, ensure_ascii=False) + "\n"
            )
        except Exception:
            for orphan in (meta_path, cron_path):
                if orphan and not os.path.islink(orphan):
                    try:
                        os.unlink(orphan)
                    except OSError:
                        pass
            raise
        cls._prune(abs_dir, keep, protect_ids=protect_ids)
        return record, True, f"Backup created: {record.snapshot_id}"

    @staticmethod
    def diff_texts(
        old_text: str, new_text: str, from_label: str, to_label: str
    ) -> list[str]:
        old_lines = BoundedReader.split_cron_lines(old_text)
        new_lines = BoundedReader.split_cron_lines(new_text)
        return list(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=from_label,
                tofile=to_label,
                lineterm="",
            )
        )

    @staticmethod
    def format_list_table(records: list[BackupRecord], backup_dir: str) -> str:
        safe_dir = TextSanitizer.sanitize(backup_dir)
        if not records:
            return f"No backups found in {safe_dir}."
        lines: list[str] = [
            f"Saved crontab backups ({len(records)}) in {safe_dir}:",
            f"  {'ID':<26}  {'CREATED':<19}  {'JOBS':>4}  {'SHA-256':<12}  MESSAGE",
            f"  {'-' * 26}  {'-' * 19}  {'-' * 4}  {'-' * 12}  {'-' * 20}",
        ]
        for rec in records:
            created = TextSanitizer.sanitize(rec.created_at).replace("T", " ")[:19]
            msg = TextSanitizer.sanitize(rec.message) or "-"
            sha_short = TextSanitizer.sanitize(rec.sha256)[:12]
            lines.append(
                f"  {rec.snapshot_id:<26}  {created:<19}  {rec.job_count:>4}  "
                f"{sha_short:<12}  {msg}"
            )
        return "\n".join(lines)

    @classmethod
    def restore_snapshot(
        cls,
        backup_dir: str,
        snapshot_id: str,
        current_raw_text: str,
        keep: int = DEFAULT_KEEP,
        dry_run: bool = False,
        writer: object | None = None,
        expected_sha256: str | None = None,
    ) -> tuple[bool, str, list[str], str | None]:
        """Verifies integrity, creates a pre-restore safety backup, and restores crontab."""
        try:
            target_rec, target_text = cls.load_snapshot(backup_dir, snapshot_id)
        except (OSError, ValueError) as exc:
            return False, f"Error: {exc}", [], None

        if expected_sha256 is not None and target_rec.sha256 != expected_sha256:
            return (
                False,
                f"Restore aborted: snapshot '{snapshot_id}' SHA-256 changed since preview.",
                [],
                None,
            )

        diff_lines = cls.diff_texts(
            current_raw_text,
            target_text,
            from_label="current crontab",
            to_label=f"backup:{target_rec.snapshot_id}",
        )
        if dry_run:
            return (
                True,
                f"Dry run: verified {target_rec.snapshot_id} (SHA-256 {target_rec.sha256[:12]}); "
                f"no changes applied.",
                diff_lines,
                None,
            )

        try:
            pre_rec, _created, _pre_msg = cls.create_snapshot(
                backup_dir=backup_dir,
                raw_text=current_raw_text,
                source_label="crontab -l",
                message=f"auto pre-restore before {target_rec.snapshot_id}",
                keep=keep,
                force=False,
                protect_ids={target_rec.snapshot_id},
            )
        except OSError as exc:
            return (
                False,
                f"Restore aborted: unable to create pre-restore backup: {exc}",
                diff_lines,
                None,
            )

        apply_fn = writer if callable(writer) else CrontabLoader.write_system_crontab
        ok, write_msg = apply_fn(target_text)  # type: ignore[operator]
        if not ok:
            return (
                False,
                f"{write_msg} (pre-restore backup saved: {pre_rec.snapshot_id})",
                diff_lines,
                pre_rec.snapshot_id,
            )

        return (
            True,
            f"Restored {target_rec.snapshot_id} (SHA-256 {target_rec.sha256[:12]}); "
            f"pre-restore backup: {pre_rec.snapshot_id}",
            diff_lines,
            pre_rec.snapshot_id,
        )


# ---------------------------------------------------------------------------
# Persistent User & Recovery Audit Logger
# ---------------------------------------------------------------------------


class AuditLogger:
    """Append-only, sanitized, size-rotating audit logger for user & recovery operations."""

    DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5 MiB
    MAX_ROTATED_FILES = 3
    MAX_READ_BYTES = 10 * 1024 * 1024  # 10 MiB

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
                        for _ in range(20):
                            try:
                                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                lock_acquired = True
                                break
                            except BlockingIOError:
                                time.sleep(0.025)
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
    def read_entries(cls, log_path: str, tail: int = 50) -> list[str]:
        """Reads sanitized audit log entries (last `tail` lines, or all if tail <= 0)."""
        abs_path = os.path.abspath(log_path)
        if os.path.islink(abs_path):
            raise ValueError("Audit log path cannot be a symlink.")
        if not os.path.exists(abs_path):
            return []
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


# ---------------------------------------------------------------------------
# Cron Schedule Engine (Human Summary & Next-Run Calculation)
# ---------------------------------------------------------------------------


class CronSchedule:
    """Pure-stdlib cron schedule evaluator (human-readable summary & next-run calculation)."""

    MACROS: dict[str, tuple[str, str, str, str, str]] = {
        "@yearly": ("0", "0", "1", "1", "*"),
        "@annually": ("0", "0", "1", "1", "*"),
        "@monthly": ("0", "0", "1", "*", "*"),
        "@weekly": ("0", "0", "*", "*", "0"),
        "@daily": ("0", "0", "*", "*", "*"),
        "@midnight": ("0", "0", "*", "*", "*"),
        "@hourly": ("0", "*", "*", "*", "*"),
    }
    MACRO_DESCRIPTIONS: dict[str, str] = {
        "@reboot": "on system boot",
        "@hourly": "every hour",
        "@daily": "daily at 00:00",
        "@midnight": "daily at 00:00",
        "@weekly": "weekly (Sun at 00:00)",
        "@monthly": "monthly (day 1 at 00:00)",
        "@yearly": "yearly (Jan 1 at 00:00)",
        "@annually": "yearly (Jan 1 at 00:00)",
    }
    MONTH_NAMES: dict[str, int] = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    MONTH_LABELS: tuple[str, ...] = (
        "",
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    )
    DOW_NAMES: dict[str, int] = {
        "sun": 0,
        "mon": 1,
        "tue": 2,
        "wed": 3,
        "thu": 4,
        "fri": 5,
        "sat": 6,
    }
    DOW_LABELS: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
    MAX_SEARCH_YEARS = 8
    MAX_FIELD_LEN = 256
    MAX_NEXT_RUN_ITERS = 5000

    @staticmethod
    def _parse_int_atom(
        token: str,
        min_v: int,
        max_v: int,
        names: dict[str, int] | None = None,
    ) -> int | None:
        cleaned = token.strip().lower()
        if not cleaned:
            return None
        if names and cleaned in names:
            return names[cleaned]
        if cleaned.isascii() and cleaned.isdigit() and len(cleaned) <= 4:
            val = int(cleaned)
            if min_v <= val <= max_v:
                return val
        return None

    @classmethod
    def parse_field(
        cls,
        field: str,
        min_v: int,
        max_v: int,
        names: dict[str, int] | None = None,
        normalize_seven: bool = False,
    ) -> set[int] | None:
        """Parses a single cron field into the matching integer set, or None if invalid."""
        raw = field.strip()
        if not raw or len(raw) > cls.MAX_FIELD_LEN:
            return None
        values: set[int] = set()
        for part in raw.split(","):
            piece = part.strip()
            if not piece:
                return None
            if "/" in piece:
                slash_parts = piece.split("/")
                if len(slash_parts) != 2:
                    return None
                base, step_str = slash_parts[0].strip(), slash_parts[1].strip()
                if not (step_str.isascii() and step_str.isdigit() and len(step_str) <= 4):
                    return None
                step = int(step_str)
                if step < 1:
                    return None
            else:
                base = piece
                step = 1
                step_str = None

            if base == "*":
                start, end = min_v, max_v
            elif "-" in base:
                dash_parts = base.split("-")
                if len(dash_parts) != 2:
                    return None
                a = cls._parse_int_atom(dash_parts[0], min_v, max_v, names)
                b = cls._parse_int_atom(dash_parts[1], min_v, max_v, names)
                if a is None or b is None:
                    return None
                if normalize_seven and b == 0 and dash_parts[1].strip().lower() == "sun" and a > 0:
                    b = 7
                if a > b:
                    return None
                start, end = a, b
            else:
                a = cls._parse_int_atom(base, min_v, max_v, names)
                if a is None:
                    return None
                start = a
                end = max_v if step_str is not None else a

            for val in range(start, end + 1, step):
                values.add(0 if (normalize_seven and val == 7) else val)

        return values if values else None

    @classmethod
    def _expand_fields(
        cls, minute: str, hour: str, dom: str, month: str, dow: str
    ) -> tuple[str, str, str, str, str] | None:
        m_low = minute.strip().lower()
        if m_low.startswith("@"):
            return cls.MACROS.get(m_low)
        return minute, hour, dom, month, dow

    @classmethod
    def next_run(
        cls,
        minute: str,
        hour: str,
        dom: str,
        month: str,
        dow: str,
        now: datetime.datetime | None = None,
    ) -> datetime.datetime | None:
        """Computes the next scheduled execution strictly after `now`, or None."""
        expanded = cls._expand_fields(minute, hour, dom, month, dow)
        if expanded is None:
            return None
        f_min, f_hour, f_dom, f_mon, f_dow = expanded

        minutes = cls.parse_field(f_min, 0, 59)
        hours = cls.parse_field(f_hour, 0, 23)
        doms = cls.parse_field(f_dom, 1, 31)
        months = cls.parse_field(f_mon, 1, 12, names=cls.MONTH_NAMES)
        dows = cls.parse_field(f_dow, 0, 7, names=cls.DOW_NAMES, normalize_seven=True)
        if not (minutes and hours and doms and months and dows):
            return None

        sorted_mins = sorted(minutes)
        sorted_hours = sorted(hours)
        sorted_months = sorted(months)
        dom_wild = f_dom.strip() == "*"
        dow_wild = f_dow.strip() == "*"

        ref = now if now is not None else datetime.datetime.now()
        try:
            candidate = ref.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
        except OverflowError:
            return None
        max_year = min(9999, candidate.year + cls.MAX_SEARCH_YEARS)

        iters = 0
        while candidate.year <= max_year and iters < cls.MAX_NEXT_RUN_ITERS:
            iters += 1
            if candidate.month not in months:
                next_months = [m for m in sorted_months if m > candidate.month]
                if next_months:
                    candidate = candidate.replace(
                        month=next_months[0], day=1, hour=0, minute=0
                    )
                else:
                    if candidate.year >= max_year:
                        return None
                    candidate = candidate.replace(
                        year=candidate.year + 1,
                        month=sorted_months[0],
                        day=1,
                        hour=0,
                        minute=0,
                    )
                continue

            cron_dow = (candidate.weekday() + 1) % 7
            if dom_wild and dow_wild:
                day_matches = True
            elif dom_wild:
                day_matches = cron_dow in dows
            elif dow_wild:
                day_matches = candidate.day in doms
            else:
                day_matches = (candidate.day in doms) or (cron_dow in dows)

            if not day_matches:
                days_in_month = calendar.monthrange(candidate.year, candidate.month)[1]
                if candidate.day < days_in_month:
                    candidate = candidate.replace(
                        day=candidate.day + 1, hour=0, minute=0
                    )
                else:
                    candidate = (
                        candidate.replace(day=1, hour=0, minute=0)
                        + datetime.timedelta(days=days_in_month)
                    )
                continue

            if candidate.hour not in hours:
                next_hours = [h for h in sorted_hours if h > candidate.hour]
                if next_hours:
                    candidate = candidate.replace(hour=next_hours[0], minute=sorted_mins[0])
                else:
                    candidate = candidate.replace(hour=0, minute=0) + datetime.timedelta(days=1)
                continue

            if candidate.minute not in minutes:
                next_mins = [m for m in sorted_mins if m > candidate.minute]
                if next_mins:
                    candidate = candidate.replace(minute=next_mins[0])
                else:
                    candidate = candidate.replace(minute=0) + datetime.timedelta(hours=1)
                continue

            return candidate

        return None

    @classmethod
    def format_next_run(
        cls,
        minute: str,
        hour: str,
        dom: str,
        month: str,
        dow: str,
        now: datetime.datetime | None = None,
    ) -> str:
        """Formats the next run timestamp with a human-friendly relative countdown."""
        if minute.strip().lower() == "@reboot":
            return "on system boot"
        ref = now if now is not None else datetime.datetime.now()
        nxt = cls.next_run(minute, hour, dom, month, dow, now=ref)
        if nxt is None:
            return "-"
        seconds = max(0, int((nxt - ref).total_seconds()))
        if seconds < 60:
            rel = "in <1m"
        else:
            total_mins = seconds // 60
            days, rem_mins = divmod(total_mins, 1440)
            hrs, mins = divmod(rem_mins, 60)
            if days > 0:
                rel = f"in {days}d {hrs}h" if hrs else f"in {days}d"
            elif hrs > 0:
                rel = f"in {hrs}h {mins}m" if mins else f"in {hrs}h"
            else:
                rel = f"in {mins}m"
        return f"{nxt.strftime('%Y-%m-%d %H:%M')}  ({rel})"

    @classmethod
    def _format_dow_label(cls, dow: str) -> str:
        raw = dow.strip()
        parts_out: list[str] = []
        for item in raw.split(","):
            seg = item.strip()
            if "-" in seg and "/" not in seg:
                ends = seg.split("-", 1)
                a = cls._parse_int_atom(ends[0], 0, 7, cls.DOW_NAMES)
                b = cls._parse_int_atom(ends[1], 0, 7, cls.DOW_NAMES)
                if a is not None and b is not None:
                    la = cls.DOW_LABELS[0 if a == 7 else a]
                    lb = cls.DOW_LABELS[0 if b == 7 else b]
                    parts_out.append(f"{la}-{lb}")
                    continue
            single = cls._parse_int_atom(seg, 0, 7, cls.DOW_NAMES)
            if single is not None:
                parts_out.append(cls.DOW_LABELS[0 if single == 7 else single])
            else:
                parts_out.append(seg)
        return ",".join(parts_out)

    @classmethod
    def _format_month_label(cls, month: str) -> str:
        raw = month.strip()
        parts_out: list[str] = []
        for item in raw.split(","):
            seg = item.strip()
            if "-" in seg and "/" not in seg:
                ends = seg.split("-", 1)
                a = cls._parse_int_atom(ends[0], 1, 12, cls.MONTH_NAMES)
                b = cls._parse_int_atom(ends[1], 1, 12, cls.MONTH_NAMES)
                if a is not None and b is not None:
                    parts_out.append(f"{cls.MONTH_LABELS[a]}-{cls.MONTH_LABELS[b]}")
                    continue
            single = cls._parse_int_atom(seg, 1, 12, cls.MONTH_NAMES)
            if single is not None:
                parts_out.append(cls.MONTH_LABELS[single])
            else:
                parts_out.append(seg)
        return ",".join(parts_out)

    @classmethod
    def describe(cls, minute: str, hour: str, dom: str, month: str, dow: str) -> str:
        """Returns a concise human-readable description of a cron schedule."""
        f_min = minute.strip()
        f_hour = hour.strip()
        f_dom = dom.strip()
        f_mon = month.strip()
        f_dow = dow.strip()

        if f_min.startswith("@"):
            return cls.MACRO_DESCRIPTIONS.get(f_min.lower(), f_min)

        all_days = (f_dom, f_mon, f_dow) == ("*", "*", "*")
        if all_days:
            if f_min == "*" and f_hour == "*":
                return "every minute"
            if f_min.startswith("*/") and f_hour == "*":
                step = cls._parse_int_atom(f_min[2:], 1, 59)
                if step == 1:
                    return "every minute"
                if step is not None:
                    return f"every {step}m"
            if f_hour.startswith("*/") and cls._parse_int_atom(f_min, 0, 59) == 0:
                step = cls._parse_int_atom(f_hour[2:], 1, 23)
                if step == 1:
                    return "every hour"
                if step is not None:
                    return f"every {step}h"
            m_val = cls._parse_int_atom(f_min, 0, 59)
            if m_val is not None and f_hour == "*":
                return f"hourly at :{m_val:02d}"

        # Build time clause
        m_num = cls._parse_int_atom(f_min, 0, 59)
        h_num = cls._parse_int_atom(f_hour, 0, 23)
        if m_num is not None and h_num is not None:
            time_part = f"at {h_num:02d}:{m_num:02d}"
        elif m_num is not None and "," in f_hour and "/" not in f_hour and "-" not in f_hour:
            h_atoms = [cls._parse_int_atom(p, 0, 23) for p in f_hour.split(",")]
            if all(h is not None for h in h_atoms):
                times = ", ".join(f"{h:02d}:{m_num:02d}" for h in h_atoms if h is not None)
                time_part = f"at {times}"
            else:
                time_part = f"min {f_min}, hour {f_hour}"
        elif m_num is not None and "-" in f_hour and "/" not in f_hour and "," not in f_hour:
            ends = f_hour.split("-", 1)
            ha = cls._parse_int_atom(ends[0], 0, 23)
            hb = cls._parse_int_atom(ends[1], 0, 23)
            if ha is not None and hb is not None:
                time_part = f"{ha:02d}:00-{hb:02d}:00 at :{m_num:02d}"
            else:
                time_part = f"min {f_min}, hour {f_hour}"
        elif f_min.startswith("*/") and f_hour == "*":
            step = cls._parse_int_atom(f_min[2:], 1, 59)
            time_part = f"every {step}m" if step else f"min {f_min}"
        elif m_num is not None and f_hour == "*":
            time_part = f"hourly at :{m_num:02d}"
        else:
            time_part = f"min {f_min}, hour {f_hour}"

        if all_days:
            return f"daily {time_part}" if time_part.startswith("at ") else time_part

        day_parts: list[str] = []
        if f_dom != "*" and f_mon == "*" and f_dow == "*":
            day_parts.append(f"monthly (day {f_dom})")
        else:
            if f_dom != "*":
                day_parts.append(f"day {f_dom}")
            if f_mon != "*":
                day_parts.append(f"of {cls._format_month_label(f_mon)}")
            if f_dow != "*":
                day_parts.append(cls._format_dow_label(f_dow))

        day_clause = " ".join(day_parts)
        return f"{day_clause} {time_part}" if time_part.startswith("at ") else f"{day_clause}, {time_part}"


# ---------------------------------------------------------------------------
# Crontab Parser and Command Cleanup
# ---------------------------------------------------------------------------


class CronParser:
    """Parses crontab lines into CronEntry objects and environment directives."""

    ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
    SENSITIVE_ENV_VARS = frozenset(
        {
            "SHELL",
            "PATH",
            "HOME",
            "CDPATH",
            "IFS",
            "LD_PRELOAD",
            "LD_LIBRARY_PATH",
            "LD_AUDIT",
            "BASH_ENV",
            "ENV",
            "PROMPT_COMMAND",
            "PYTHONPATH",
            "PYTHONSTARTUP",
            "PERL5OPT",
            "PERL5LIB",
            "RUBYOPT",
            "RUBYLIB",
            "NODE_OPTIONS",
            "JAVA_TOOL_OPTIONS",
        }
    )
    CD_RE = re.compile(r"^cd\s+([^\s;&|`()<>%]+)\s*(?:&&|;)\s*(.+)$")
    PROFILE_RE = re.compile(r"^(\.\s+(?:\$HOME|~)/\.bash_profile)\s*;\s*")
    REDIRECT_RE = re.compile(
        r"(?:(?<=^)|(?<=\s))((?:1?>>?|2>>?|&>>?)\s*[^\s;&|`()<>%]+(?:\s+2>&1)?|2>&1)$"
    )

    @classmethod
    def is_sensitive_env(cls, env_line: str) -> bool:
        var_name = env_line.split("=", 1)[0].strip()
        return var_name in cls.SENSITIVE_ENV_VARS

    @staticmethod
    def _has_unquoted_shell_chain(text: str) -> bool:
        """Returns True if text contains unquoted shell chain operators (;, |, &&)."""
        in_single = False
        in_double = False
        escaped = False
        i = 0
        length = len(text)
        while i < length:
            ch = text[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\" and not in_single:
                escaped = True
                i += 1
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                i += 1
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                i += 1
                continue
            if not in_single and not in_double:
                if ch in (";", "|"):
                    return True
                if ch == "&" and i + 1 < length and text[i + 1] == "&":
                    return True
            i += 1
        return False

    @classmethod
    def split_executable_and_options(cls, script_cmd: str) -> tuple[str, str]:
        text = script_cmd.strip()
        if not text:
            return "-", "-"
        if cls._has_unquoted_shell_chain(text):
            return text, "-"

        in_single = False
        in_double = False
        escaped = False
        split_at = len(text)
        for idx, ch in enumerate(text):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and not in_single:
                escaped = True
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                continue
            if not in_single and not in_double and ch.isspace():
                split_at = idx
                break

        first_raw = text[:split_at]
        rest_raw = text[split_at:].strip()
        try:
            parsed = shlex.split(first_raw)
            exe = parsed[0] if parsed else first_raw
        except ValueError:
            exe = first_raw
        opts = rest_raw if rest_raw else "-"
        return exe, opts

    @classmethod
    def clean_command(cls, cmd: str) -> tuple[str, str, str, str, str, str]:
        working = cmd.strip()

        profile = "-"
        prof_match = cls.PROFILE_RE.match(working)
        if prof_match:
            profile = prof_match.group(1).strip()
            working = working[prof_match.end():].strip()

        redirect = "-"
        red_match = cls.REDIRECT_RE.search(working)
        if red_match:
            redirect = red_match.group(1).strip()
            working = working[:red_match.start()].strip()

        directory = "-"
        script = working
        cd_match = cls.CD_RE.match(working)
        if cd_match:
            directory = cd_match.group(1).strip()
            script = cd_match.group(2).strip()

        executable, options = cls.split_executable_and_options(script)
        return directory, script, executable, options, profile, redirect

    @classmethod
    def parse_env_vars(cls, lines: list[str]) -> list[str]:
        """Extracts environment variable directives (KEY=VALUE) defined in the crontab."""
        env_vars: list[str] = []
        for line in lines:
            stripped = TextSanitizer.sanitize(line).strip()
            if stripped and not stripped.startswith("#") and cls.ENV_VAR_RE.match(stripped):
                env_vars.append(stripped)
        return env_vars

    @staticmethod
    def _extract_comment_text(stripped_line: str) -> str:
        """Extracts clean comment text, ignoring empty or purely decorative lines."""
        text = stripped_line.lstrip("#").strip()
        if not text:
            return ""
        if all(ch in "=-_*#~+." or ch.isspace() for ch in text):
            return ""
        return text

    @classmethod
    def parse_skipped_lines(
        cls, lines: list[str], system_crontab: bool = False
    ) -> list[tuple[int, str]]:
        """Returns (1-based line_number, text) for non-comment, non-env malformed lines."""
        skipped: list[tuple[int, str]] = []
        min_parts = 7 if system_crontab else 6
        for lineno, line in enumerate(lines, start=1):
            stripped = TextSanitizer.sanitize(line).strip()
            if not stripped or stripped.startswith("#") or cls.ENV_VAR_RE.match(stripped):
                continue
            if stripped.startswith("@"):
                min_at = 3 if system_crontab else 2
                if len(stripped.split(None, min_at - 1)) < min_at:
                    skipped.append((lineno, stripped))
                continue
            if len(stripped.split(None, min_parts - 1)) < min_parts:
                skipped.append((lineno, stripped))
        return skipped

    @classmethod
    def parse_entries(
        cls, lines: list[str], system_crontab: bool = False
    ) -> list[CronEntry]:
        entries: list[CronEntry] = []
        pending_comments: list[str] = []
        idx = 0

        for line in lines:
            stripped = TextSanitizer.sanitize(line).strip()
            if not stripped or cls.ENV_VAR_RE.match(stripped):
                pending_comments.clear()
                continue
            if stripped.startswith("#"):
                comment_text = cls._extract_comment_text(stripped)
                if comment_text:
                    pending_comments.append(comment_text)
                continue

            if stripped.startswith("@"):
                if system_crontab:
                    sched_parts = stripped.split(None, 2)
                    if len(sched_parts) < 3:
                        pending_comments.clear()
                        continue
                    when, user_val, cmd = sched_parts
                else:
                    sched_parts = stripped.split(None, 1)
                    if len(sched_parts) < 2:
                        pending_comments.clear()
                        continue
                    when = sched_parts[0]
                    user_val = "-"
                    cmd = sched_parts[1]
                directory, script, exe, opts, profile, redirect = cls.clean_command(cmd)
                comment_val = "\n".join(pending_comments) if pending_comments else "-"
                pending_comments.clear()
                entries.append(
                    CronEntry(
                        index=idx,
                        minute=when,
                        hour="-",
                        dom="-",
                        month="-",
                        dow="-",
                        ora_label=when,
                        freq_label="-",
                        directory=directory,
                        script=script,
                        executable=exe,
                        options=opts,
                        profile=profile,
                        redirect=redirect,
                        raw_cmd=cmd,
                        raw_line=stripped,
                        sort_time=(99, 99, when),
                        comment=comment_val,
                        user=user_val,
                    )
                )
                idx += 1
                continue

            if system_crontab:
                parts = stripped.split(None, 6)
                if len(parts) < 7:
                    pending_comments.clear()
                    continue
                minute, hour, dom, month, dow, user_val, cmd = parts
            else:
                parts = stripped.split(None, 5)
                if len(parts) < 6:
                    pending_comments.clear()
                    continue
                minute, hour, dom, month, dow, cmd = parts
                user_val = "-"

            directory, script, exe, opts, profile, redirect = cls.clean_command(cmd)
            comment_val = "\n".join(pending_comments) if pending_comments else "-"
            pending_comments.clear()

            ora_label, sort_time = cls._format_schedule_time(minute, hour)
            freq_label = (
                "daily"
                if (dom, month, dow) == ("*", "*", "*")
                else f"{dom} {month} {dow}"
            )

            entries.append(
                CronEntry(
                    index=idx,
                    minute=minute,
                    hour=hour,
                    dom=dom,
                    month=month,
                    dow=dow,
                    ora_label=ora_label,
                    freq_label=freq_label,
                    directory=directory,
                    script=script,
                    executable=exe,
                    options=opts,
                    profile=profile,
                    redirect=redirect,
                    raw_cmd=cmd,
                    raw_line=stripped,
                    sort_time=sort_time,
                    comment=comment_val,
                    user=user_val,
                )
            )
            idx += 1

        return entries

    @staticmethod
    def _format_schedule_time(minute: str, hour: str) -> tuple[str, tuple[int, int, str]]:
        if (
            minute.isascii()
            and hour.isascii()
            and minute.isdigit()
            and hour.isdigit()
            and len(minute) <= 2
            and len(hour) <= 2
        ):
            h_num, m_num = int(hour), int(minute)
            if 0 <= h_num <= 23 and 0 <= m_num <= 59:
                return f"{h_num:02d}:{m_num:02d}", (h_num, m_num, "")
        label = f"{minute} {hour}"
        return label, (98, 98, label)


# ---------------------------------------------------------------------------
# Palette and Curses Theme Management
# ---------------------------------------------------------------------------


class ThemeManager:
    """Manages the palette catalog, curses color pairs, and active theme cache."""

    WHITE_BACKGROUNDS = frozenset({curses.COLOR_WHITE, 15, 231, 255})

    # Complete palette catalog: 12 universal 8-color themes + 6 extended 256-color themes
    PALETTES: list[ColorPalette] = [
        ColorPalette(
            name="Classic",
            title_fg=curses.COLOR_CYAN,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_CYAN,
            time_fg=curses.COLOR_CYAN,
            freq_fg=curses.COLOR_MAGENTA,
            dir_fg=curses.COLOR_YELLOW,
            cmd_fg=curses.COLOR_GREEN,
            opt_fg=curses.COLOR_MAGENTA,
            env_fg=curses.COLOR_BLUE,
        ),
        ColorPalette(
            name="Ocean",
            title_fg=curses.COLOR_BLUE,
            accent_fg=curses.COLOR_CYAN,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_BLUE,
            time_fg=curses.COLOR_CYAN,
            freq_fg=curses.COLOR_BLUE,
            dir_fg=curses.COLOR_WHITE,
            cmd_fg=curses.COLOR_GREEN,
            opt_fg=curses.COLOR_CYAN,
            env_fg=curses.COLOR_MAGENTA,
        ),
        ColorPalette(
            name="Forest",
            title_fg=curses.COLOR_GREEN,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_GREEN,
            time_fg=curses.COLOR_YELLOW,
            freq_fg=curses.COLOR_GREEN,
            dir_fg=curses.COLOR_CYAN,
            cmd_fg=curses.COLOR_WHITE,
            opt_fg=curses.COLOR_YELLOW,
            env_fg=curses.COLOR_GREEN,
        ),
        ColorPalette(
            name="Sunset",
            title_fg=curses.COLOR_RED,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=curses.COLOR_YELLOW,
            time_fg=curses.COLOR_YELLOW,
            freq_fg=curses.COLOR_RED,
            dir_fg=curses.COLOR_MAGENTA,
            cmd_fg=curses.COLOR_WHITE,
            opt_fg=curses.COLOR_RED,
            env_fg=curses.COLOR_CYAN,
        ),
        ColorPalette(
            name="Cyberpunk",
            title_fg=curses.COLOR_MAGENTA,
            accent_fg=curses.COLOR_CYAN,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_MAGENTA,
            time_fg=curses.COLOR_MAGENTA,
            freq_fg=curses.COLOR_CYAN,
            dir_fg=curses.COLOR_YELLOW,
            cmd_fg=curses.COLOR_GREEN,
            opt_fg=curses.COLOR_RED,
            env_fg=curses.COLOR_BLUE,
        ),
        ColorPalette(
            name="Matrix",
            title_fg=curses.COLOR_GREEN,
            accent_fg=curses.COLOR_GREEN,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_GREEN,
            time_fg=curses.COLOR_GREEN,
            freq_fg=curses.COLOR_GREEN,
            dir_fg=curses.COLOR_WHITE,
            cmd_fg=curses.COLOR_GREEN,
            opt_fg=curses.COLOR_CYAN,
            env_fg=curses.COLOR_GREEN,
            bold_sections=False,
        ),
        ColorPalette(
            name="Retro Amber",
            title_fg=curses.COLOR_YELLOW,
            accent_fg=curses.COLOR_RED,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=curses.COLOR_YELLOW,
            time_fg=curses.COLOR_YELLOW,
            freq_fg=curses.COLOR_WHITE,
            dir_fg=curses.COLOR_RED,
            cmd_fg=curses.COLOR_YELLOW,
            opt_fg=curses.COLOR_WHITE,
            env_fg=curses.COLOR_RED,
        ),
        ColorPalette(
            name="Fire",
            title_fg=curses.COLOR_RED,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_RED,
            time_fg=curses.COLOR_RED,
            freq_fg=curses.COLOR_YELLOW,
            dir_fg=curses.COLOR_YELLOW,
            cmd_fg=curses.COLOR_RED,
            opt_fg=curses.COLOR_MAGENTA,
            env_fg=curses.COLOR_WHITE,
        ),
        ColorPalette(
            name="Ice",
            title_fg=curses.COLOR_CYAN,
            accent_fg=curses.COLOR_WHITE,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=curses.COLOR_WHITE,
            time_fg=curses.COLOR_WHITE,
            freq_fg=curses.COLOR_CYAN,
            dir_fg=curses.COLOR_BLUE,
            cmd_fg=curses.COLOR_CYAN,
            opt_fg=curses.COLOR_WHITE,
            env_fg=curses.COLOR_BLUE,
        ),
        ColorPalette(
            name="Royal",
            title_fg=curses.COLOR_MAGENTA,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_BLUE,
            time_fg=curses.COLOR_YELLOW,
            freq_fg=curses.COLOR_MAGENTA,
            dir_fg=curses.COLOR_CYAN,
            cmd_fg=curses.COLOR_WHITE,
            opt_fg=curses.COLOR_MAGENTA,
            env_fg=curses.COLOR_BLUE,
        ),
        ColorPalette(
            name="Emerald",
            title_fg=curses.COLOR_GREEN,
            accent_fg=curses.COLOR_CYAN,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=curses.COLOR_CYAN,
            time_fg=curses.COLOR_CYAN,
            freq_fg=curses.COLOR_WHITE,
            dir_fg=curses.COLOR_GREEN,
            cmd_fg=curses.COLOR_YELLOW,
            opt_fg=curses.COLOR_CYAN,
            env_fg=curses.COLOR_GREEN,
        ),
        ColorPalette(
            name="High Contrast",
            title_fg=curses.COLOR_WHITE,
            accent_fg=curses.COLOR_YELLOW,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=curses.COLOR_WHITE,
            time_fg=curses.COLOR_YELLOW,
            freq_fg=curses.COLOR_CYAN,
            dir_fg=curses.COLOR_GREEN,
            cmd_fg=curses.COLOR_WHITE,
            opt_fg=curses.COLOR_RED,
            env_fg=curses.COLOR_MAGENTA,
        ),
        # Extended 256-color palettes (automatically enabled when curses.COLORS >= 256)
        ColorPalette(
            name="Nord",
            title_fg=110,
            accent_fg=179,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=110,
            time_fg=110,
            freq_fg=139,
            dir_fg=179,
            cmd_fg=108,
            opt_fg=174,
            env_fg=67,
            requires_256=True,
        ),
        ColorPalette(
            name="Dracula",
            title_fg=141,
            accent_fg=212,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=141,
            time_fg=117,
            freq_fg=212,
            dir_fg=228,
            cmd_fg=84,
            opt_fg=215,
            env_fg=141,
            requires_256=True,
        ),
        ColorPalette(
            name="Gruvbox",
            title_fg=214,
            accent_fg=167,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=214,
            time_fg=214,
            freq_fg=175,
            dir_fg=109,
            cmd_fg=142,
            opt_fg=208,
            env_fg=167,
            requires_256=True,
        ),
        ColorPalette(
            name="Solarized",
            title_fg=37,
            accent_fg=136,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=37,
            time_fg=33,
            freq_fg=125,
            dir_fg=136,
            cmd_fg=64,
            opt_fg=166,
            env_fg=61,
            requires_256=True,
        ),
        ColorPalette(
            name="Pastel",
            title_fg=153,
            accent_fg=222,
            sel_fg=curses.COLOR_BLACK,
            sel_bg=153,
            time_fg=153,
            freq_fg=183,
            dir_fg=222,
            cmd_fg=157,
            opt_fg=217,
            env_fg=111,
            bold_sections=False,
            requires_256=True,
        ),
        ColorPalette(
            name="Synthwave",
            title_fg=201,
            accent_fg=51,
            sel_fg=curses.COLOR_WHITE,
            sel_bg=201,
            time_fg=51,
            freq_fg=201,
            dir_fg=220,
            cmd_fg=48,
            opt_fg=197,
            env_fg=99,
            requires_256=True,
        ),
    ]

    def __init__(self, initial_theme: str = "Classic", color_enabled: bool = True) -> None:
        self._initial_theme = initial_theme
        self.color_enabled = color_enabled
        self.has_colors = False
        self.default_bg = curses.COLOR_BLACK
        self.palettes: list[ColorPalette] = self.available_palettes()
        self.palette_idx = self.find_palette_index(self.palettes, initial_theme)
        self._cached_key: tuple[bool, int] | None = None
        self._cached_theme: Theme = Theme.monochrome()

    def init_curses_colors(self) -> None:
        """Initializes the curses color subsystem and refreshes available palettes."""
        self.has_colors = False
        self.default_bg = curses.COLOR_BLACK
        if curses.has_colors():
            try:
                curses.start_color()
                try:
                    curses.use_default_colors()
                    self.default_bg = -1
                except curses.error:
                    self.default_bg = curses.COLOR_BLACK
                self.has_colors = True
            except curses.error:
                self.has_colors = False

        self.palettes = self.available_palettes()
        self.palette_idx = self.find_palette_index(self.palettes, self._initial_theme)
        self.invalidate_cache()

    @classmethod
    def available_palettes(cls) -> list[ColorPalette]:
        max_colors = getattr(curses, "COLORS", 8)
        return [p for p in cls.PALETTES if (not p.requires_256) or max_colors >= 256]

    @staticmethod
    def find_palette_index(palettes: list[ColorPalette], theme_name: str) -> int:
        target = theme_name.strip().lower()
        if not target:
            return 0
        for idx, pal in enumerate(palettes):
            if pal.name.lower() == target:
                return idx
        return 0

    @property
    def current_palette(self) -> ColorPalette:
        return self.palettes[self.palette_idx]

    @property
    def current_theme(self) -> Theme:
        key = (self.color_enabled, self.palette_idx)
        if key != self._cached_key:
            self._cached_theme = self.build_theme(
                self.has_colors,
                self.color_enabled,
                self.current_palette,
                self.default_bg,
            )
            self._cached_key = key
        return self._cached_theme

    @property
    def header_tag(self) -> str:
        theme = self.current_theme
        if self.color_enabled and self.has_colors:
            return f"theme: {theme.name} ({self.palette_idx + 1}/{len(self.palettes)})"
        return f"theme: {theme.name}"

    def toggle_color(self) -> None:
        self.color_enabled = not self.color_enabled

    def cycle_palette(self, step: int) -> None:
        if not self.color_enabled:
            self.color_enabled = True
        else:
            self.palette_idx = (self.palette_idx + step) % len(self.palettes)

    def invalidate_cache(self) -> None:
        self._cached_key = None

    @staticmethod
    def _ansi_fg(color: int, is_256: bool, bold: bool = False) -> str:
        prefix = "1;" if bold else ""
        if is_256 or color >= 8:
            return f"\x1b[{prefix}38;5;{color}m"
        return f"\x1b[{prefix}{30 + color}m"

    @staticmethod
    def _ansi_pair(fg: int, bg: int, is_256: bool, bold: bool = True) -> str:
        prefix = "1;" if bold else ""
        fg_code = f"38;5;{fg}" if (is_256 or fg >= 8) else str(30 + fg)
        bg_code = f"48;5;{bg}" if (is_256 or bg >= 8) else str(40 + bg)
        return f"\x1b[{prefix}{fg_code};{bg_code}m"

    @classmethod
    def format_theme_list(cls, active_theme: str = "Classic", use_ansi: bool = True) -> str:
        """Formats all palettes for --list-themes with optional live ANSI color preview."""
        reset = "\x1b[0m"
        target = active_theme.strip().lower()
        name_w = max(len(p.name) for p in cls.PALETTES)
        lines: list[str] = [f"Available cronlens themes ({len(cls.PALETTES)}):"]
        for pal in cls.PALETTES:
            marker = "*" if pal.name.lower() == target else " "
            kind = "[256-color]" if pal.requires_256 else "[8-color]  "
            sel_fg = (
                curses.COLOR_BLACK
                if pal.sel_bg in cls.WHITE_BACKGROUNDS
                else pal.sel_fg
            )
            if use_ansi:
                t_c = cls._ansi_fg(pal.time_fg, pal.requires_256, pal.bold_sections)
                f_c = cls._ansi_fg(pal.freq_fg, pal.requires_256, False)
                d_c = cls._ansi_fg(pal.dir_fg, pal.requires_256, pal.bold_sections)
                c_c = cls._ansi_fg(pal.cmd_fg, pal.requires_256, pal.bold_sections)
                s_c = cls._ansi_pair(sel_fg, pal.sel_bg, pal.requires_256, True)
                preview = (
                    f"{t_c}05:30{reset}  "
                    f"{f_c}daily{reset}  "
                    f"{d_c}BACKUP{reset}  "
                    f"{c_c}./run.sh{reset}  "
                    f"{s_c} SELECTED {reset}"
                )
            else:
                preview = "05:30  daily  BACKUP  ./run.sh  [SELECTED]"
            lines.append(f" {marker} {pal.name:<{name_w}}  {kind}  {preview}")
        return "\n".join(lines)

    @classmethod
    def build_theme(
        cls,
        has_colors: bool,
        color_enabled: bool,
        palette: ColorPalette,
        default_bg: int,
    ) -> Theme:
        if not (has_colors and color_enabled):
            return Theme.monochrome()

        if getattr(curses, "COLOR_PAIRS", 10) < 10:
            return Theme.monochrome()

        try:
            curses.init_pair(1, palette.title_fg, default_bg)
            curses.init_pair(2, palette.accent_fg, default_bg)
            sel_fg = (
                curses.COLOR_BLACK
                if palette.sel_bg in cls.WHITE_BACKGROUNDS
                else palette.sel_fg
            )
            curses.init_pair(3, sel_fg, palette.sel_bg)
            curses.init_pair(4, palette.time_fg, default_bg)
            curses.init_pair(5, palette.freq_fg, default_bg)
            curses.init_pair(6, palette.dir_fg, default_bg)
            curses.init_pair(7, palette.cmd_fg, default_bg)
            curses.init_pair(8, palette.opt_fg, default_bg)
            curses.init_pair(9, palette.env_fg, default_bg)
        except curses.error:
            return Theme.monochrome()

        sec_bold = curses.A_BOLD if palette.bold_sections else 0
        return Theme(
            name=palette.name,
            title=curses.color_pair(1) | curses.A_BOLD,
            accent=curses.color_pair(2) | curses.A_BOLD,
            selected=curses.color_pair(3) | curses.A_BOLD,
            dim=curses.A_DIM,
            time=curses.color_pair(4) | sec_bold,
            freq=curses.color_pair(5),
            directory=curses.color_pair(6) | sec_bold,
            command=curses.color_pair(7) | sec_bold,
            options=curses.color_pair(8),
            env=curses.color_pair(9) | sec_bold,
            raw=curses.A_DIM,
        )


# ---------------------------------------------------------------------------
# Curses Rendering (Table, Boxes, Modals)
# ---------------------------------------------------------------------------


class CursesRenderer:
    """Stateless curses drawing primitives for tables, boxes, and modal windows."""

    last_modal_rect: tuple[int, int, int, int] | None = None

    @staticmethod
    def safe_addnstr(
        win: curses.window,
        y: int,
        x: int,
        text: str,
        max_len: int,
        attr: int = 0,
    ) -> None:
        if max_len <= 0:
            return
        clean = TextSanitizer.sanitize(text)
        if not clean:
            return
        try:
            win.addnstr(y, x, clean, max_len, attr)
        except UnicodeEncodeError:
            ascii_clean = clean.encode("ascii", "replace").decode("ascii")
            try:
                win.addnstr(y, x, ascii_clean, max_len, attr)
            except (curses.error, ValueError):
                pass
        except (curses.error, ValueError):
            pass

    @classmethod
    def draw_box(
        cls,
        win: curses.window,
        height: int,
        width: int,
        ascii_mode: bool,
        attr: int = 0,
    ) -> None:
        if height < 2 or width < 2:
            return
        if ascii_mode:
            tl, tr, bl, br, h_ch, v_ch = "+", "+", "+", "+", "-", "|"
        else:
            tl, tr, bl, br, h_ch, v_ch = "╭", "╮", "╰", "╯", "─", "│"

        top_line = tl + (h_ch * (width - 2)) + tr
        bot_line = bl + (h_ch * (width - 2))
        cls.safe_addnstr(win, 0, 0, top_line, width, attr)
        for y in range(1, height - 1):
            cls.safe_addnstr(win, y, 0, v_ch, 1, attr)
            cls.safe_addnstr(win, y, width - 1, v_ch, 1, attr)
        cls.safe_addnstr(win, height - 1, 0, bot_line, width - 1, attr)
        try:
            win.insstr(height - 1, width - 1, br, attr)
        except (curses.error, ValueError):
            pass

    @staticmethod
    def column_gap(cols: int, total_width: int) -> int:
        """Returns inter-column spacing (2 spaces normally, 1 space on narrow terminals)."""
        if cols <= 1:
            return 0
        if total_width - 2 - (cols - 1) * 2 < cols * 3:
            return 1
        return 2

    @classmethod
    def compute_widths(
        cls,
        headers: list[str],
        rows: list[list[str]],
        total_width: int,
        gap: int | None = None,
    ) -> list[int]:
        cols = len(headers)
        if cols == 0:
            return []
        col_gap = cls.column_gap(cols, total_width) if gap is None else max(0, gap)
        gaps = (cols - 1) * col_gap
        usable = max(cols, total_width - 2 - gaps)

        natural = [
            max(len(h), *(len(r[i]) for r in rows)) if rows else len(h)
            for i, h in enumerate(headers)
        ]
        if sum(natural) <= usable:
            natural[-1] += usable - sum(natural)
            return natural

        widths = natural[:]
        fixed_sum = sum(widths[:-1])
        min_cmd = 16
        if fixed_sum + min_cmd <= usable:
            widths[-1] = usable - fixed_sum
            return widths

        min_col = 3 if usable >= cols * 3 else 1
        col_mins = [min(min_col, max(1, w)) for w in natural]
        scale = usable / max(sum(widths), 1)
        widths = [max(col_mins[i], int(w * scale)) for i, w in enumerate(widths)]
        diff = usable - sum(widths)
        if diff > 0:
            widths[-1] += diff
        elif diff < 0:
            excess = -diff
            while excess > 0:
                candidates = [i for i, w in enumerate(widths) if w > col_mins[i]]
                if not candidates:
                    break
                widest = max(candidates, key=lambda i: widths[i])
                widths[widest] -= 1
                excess -= 1
        return widths

    @staticmethod
    def format_row(
        cells: list[str],
        widths: list[int],
        ascii_mode: bool = False,
        gap: int = 2,
    ) -> str:
        sep = " " * max(0, gap)
        return sep.join(
            f"{TextSanitizer.truncate(val, w, ascii_mode=ascii_mode):<{w}}"
            for val, w in zip(cells, widths)
        )

    @classmethod
    def draw_colored_row(
        cls,
        win: curses.window,
        y: int,
        cells: list[str],
        widths: list[int],
        attrs: list[int],
        max_x: int,
        ascii_mode: bool = False,
        gap: int = 2,
    ) -> None:
        x = 1
        col_gap = max(0, gap)
        for idx, (val, w, attr) in enumerate(zip(cells, widths, attrs)):
            if x >= max_x:
                break
            text = f"{TextSanitizer.truncate(val, w, ascii_mode=ascii_mode):<{w}}"
            cls.safe_addnstr(win, y, x, text, min(w, max_x - x), attr)
            x += w
            if idx < len(cells) - 1:
                x += col_gap

    @classmethod
    def draw_detail_modal(
        cls,
        stdscr: curses.window,
        entry: CronEntry,
        pos_label: str,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34:
            return 0, 0, 1

        fields: list[tuple[str, str, int]] = [
            ("Job #", f"#{entry.index + 1}", theme.accent),
            ("Schedule", entry.schedule_summary, theme.time),
            ("Summary", entry.human_schedule, theme.freq),
            ("Next run", entry.next_run_display(), theme.accent),
            ("Expression", entry.cron_expression, theme.time),
        ]
        if entry.user != "-":
            fields.append(("User", entry.user, theme.accent))
        fields.extend(
            [
                ("Directory", entry.directory, theme.directory),
                ("Command", entry.executable, theme.command),
                ("Options", entry.options, theme.options),
                ("Environment", entry.profile, theme.env),
                ("Redirect", entry.redirect, theme.env),
                ("Comment", entry.comment, theme.accent),
                ("Cron line", entry.raw_line, theme.raw),
            ]
        )

        label_w = max(len(lbl) for lbl, _, _ in fields)
        modal_w = min(max(58, max_x - 8), 88, max_x - 2)
        inner_w = modal_w - 4
        val_w = max(12, inner_w - label_w - 3)

        rendered_lines: list[tuple[str, str, bool, int]] = []
        for lbl, val, val_attr in fields:
            sub_lines = val.split("\n") if val else ["-"]
            wrapped: list[str] = []
            for sub in sub_lines:
                wrapped.extend(
                    textwrap.wrap(
                        sub, width=val_w, break_long_words=True, break_on_hyphens=False
                    )
                    or ["-"]
                )
            for i, chunk in enumerate(wrapped):
                rendered_lines.append((lbl if i == 0 else "", chunk, i == 0, val_attr))

        desired_h = len(rendered_lines) + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        total_lines = len(rendered_lines)
        max_content_rows = max(1, modal_h - 5)
        max_scroll = max(0, total_lines - max_content_rows)
        clamped_offset = max(0, min(scroll_offset, max_scroll))

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)

            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = (
                    f" Job Details {pos_label} [{theme.name}] "
                    f"({first_row}-{last_row}/{total_lines}) "
                )
            else:
                title = f" Job Details {pos_label} [{theme.name}] "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            visible_slice = rendered_lines[clamped_offset : clamped_offset + max_content_rows]
            for idx_line, (lbl, chunk, is_first, val_attr) in enumerate(visible_slice):
                y = 2 + idx_line
                if is_first:
                    label_str = f"{lbl:<{label_w}} :"
                    cls.safe_addnstr(win, y, 2, label_str, label_w + 2, val_attr or theme.accent)
                effective_attr = theme.dim if chunk == "-" else val_attr
                cls.safe_addnstr(win, y, 2 + label_w + 3, chunk, val_w, effective_attr)

            footer_y = modal_h - 2
            nav_keys = "Up/Dn" if ascii_mode else "↑↓"
            if max_scroll > 0:
                footer_txt = (
                    f"Esc/Enter/q: close  {nav_keys}: job  PgUp/PgDn: scroll  "
                    f"b: B&W  c/C: theme"
                )
            else:
                footer_txt = (
                    f"Esc/Enter/q: close  {nav_keys}: job  b: B&W  c/C: theme  Ctrl+L: redraw"
                )
            cls.safe_addnstr(
                win,
                footer_y,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @classmethod
    def draw_env_modal(
        cls,
        stdscr: curses.window,
        env_vars: list[str],
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34:
            return 0, 0, 1

        modal_w = min(max(58, max_x - 8), 88, max_x - 2)
        inner_w = modal_w - 4

        rendered_lines: list[tuple[str, int]] = []
        if not env_vars:
            rendered_lines.append(("No environment variables defined in this crontab.", theme.dim))
        else:
            for item in env_vars:
                is_sensitive = CronParser.is_sensitive_env(item)
                prefix = "[!] " if is_sensitive else "    "
                attr = theme.accent if is_sensitive else theme.env
                wrapped = textwrap.wrap(
                    prefix + item,
                    width=inner_w,
                    break_long_words=True,
                    break_on_hyphens=False,
                ) or [prefix + item]
                for chunk in wrapped:
                    rendered_lines.append((chunk, attr))

        desired_h = len(rendered_lines) + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        total_lines = len(rendered_lines)
        max_content_rows = max(1, modal_h - 5)
        max_scroll = max(0, total_lines - max_content_rows)
        clamped_offset = max(0, min(scroll_offset, max_scroll))

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = (
                    f" Crontab Environment Variables ({len(env_vars)}) "
                    f"[{first_row}-{last_row}/{total_lines}] "
                )
            else:
                title = f" Crontab Environment Variables ({len(env_vars)}) "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            visible_slice = rendered_lines[clamped_offset : clamped_offset + max_content_rows]
            for idx_line, (chunk, attr) in enumerate(visible_slice):
                cls.safe_addnstr(win, 2 + idx_line, 2, chunk, inner_w, attr)

            footer_y = modal_h - 2
            if max_scroll > 0:
                nav_keys = "Up/Dn" if ascii_mode else "↑↓"
                footer_txt = (
                    f"Esc/Enter/e/q: close  {nav_keys}/jk/PgUp/PgDn: scroll  "
                    f"([!] = sensitive)"
                )
            else:
                footer_txt = "Esc/Enter/e/q: close  ([!] = execution-sensitive variable)"
            cls.safe_addnstr(
                win,
                footer_y,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @classmethod
    def draw_theme_modal(
        cls,
        stdscr: curses.window,
        palettes: list[ColorPalette],
        cursor_idx: int,
        active_idx: int,
        color_enabled: bool,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34 or not palettes:
            return 0, 0, 1

        modal_w = min(max(50, max_x - 16), 68, max_x - 2)
        inner_w = modal_w - 4
        total_lines = len(palettes)
        desired_h = total_lines + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        max_content_rows = max(1, modal_h - 5)
        max_scroll = max(0, total_lines - max_content_rows)
        safe_cursor = max(0, min(cursor_idx, total_lines - 1))
        clamped_offset = max(0, min(scroll_offset, max_scroll))
        if safe_cursor < clamped_offset:
            clamped_offset = safe_cursor
        elif safe_cursor >= clamped_offset + max_content_rows:
            clamped_offset = safe_cursor - max_content_rows + 1

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)

            mode_label = "B&W" if not color_enabled else theme.name
            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = (
                    f" Color Themes ({len(palettes)}) [{mode_label}] "
                    f"({first_row}-{last_row}/{total_lines}) "
                )
            else:
                title = f" Color Themes ({len(palettes)}) [{mode_label}] "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            name_w = max(len(p.name) for p in palettes)
            for row_i in range(max_content_rows):
                pal_idx = clamped_offset + row_i
                if pal_idx >= total_lines:
                    break
                pal = palettes[pal_idx]
                marker = "*" if (pal_idx == active_idx and color_enabled) else " "
                kind = "256-color" if pal.requires_256 else "8-color"
                line = f" {marker} {pal_idx + 1:>2}. {pal.name:<{name_w}}  [{kind}]"
                y = 2 + row_i
                if pal_idx == safe_cursor:
                    padded = TextSanitizer.truncate(
                        line, inner_w, ascii_mode=ascii_mode
                    ).ljust(inner_w)
                    cls.safe_addnstr(win, y, 2, padded, inner_w, theme.selected)
                else:
                    row_attr = theme.accent if (pal_idx == active_idx and color_enabled) else theme.command
                    cls.safe_addnstr(
                        win,
                        y,
                        2,
                        TextSanitizer.truncate(line, inner_w, ascii_mode=ascii_mode),
                        inner_w,
                        row_attr,
                    )

            footer_y = modal_h - 2
            nav_keys = "Up/Dn" if ascii_mode else "↑↓"
            footer_txt = f"Enter: apply  Esc/q/t: cancel  {nav_keys}/jk: preview  b: B&W"
            cls.safe_addnstr(
                win,
                footer_y,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @staticmethod
    def help_topics(ascii_mode: bool = False) -> list[HelpTopic]:
        """Returns all interactive Help topics with descriptions and practical examples."""
        nav_keys = "Up/Dn" if ascii_mode else "↑↓"
        return [
            HelpTopic(
                keys=f"{nav_keys}, j / k",
                summary="Move selection (job in details, scroll in modals)",
                title="Navigation (Up / Down / j / k)",
                description=(
                    "Moves the highlighted row up or down by one entry in the main table. "
                    "Inside Job Details it switches directly to the previous or next job "
                    "(resetting modal scroll); inside Theme Picker, Backups, and Help it "
                    "moves the cursor; inside Environment, Diff, and Audit Log it scrolls."
                ),
                related="TUI: PgUp/PgDn, g/G, mouse wheel",
                examples=(
                    "Press 'j' or Down arrow to step through active cron jobs one by one.",
                    "Open Job Details with Enter, then press 'j'/'k' to audit jobs rapidly.",
                    "In the Theme Picker ('t'), press 'j'/'k' to preview each palette live.",
                ),
            ),
            HelpTopic(
                keys="PgUp / PgDn",
                summary="Scroll one page up / down (table and modals)",
                title="Page Scrolling (PgUp / PgDn)",
                description=(
                    "Jumps one visible viewport page up or down in the main job table and "
                    "inside every scrollable modal (Job Details, Environment, Theme Picker, "
                    "Backups, Diff, Audit Log, and Help)."
                ),
                related="TUI: g (top), G (bottom), mouse wheel",
                examples=(
                    "Press PgDn on a large crontab to skip ahead a full screen of jobs.",
                    "Inside Job Details for a very long command, press PgDn to inspect Cron line.",
                    "Inside the Environment modal ('e'), press PgDn to reach bottom variables.",
                ),
            ),
            HelpTopic(
                keys="g / G",
                summary="Jump to top / bottom (table and modals)",
                title="Jump to Top / Bottom (g / G)",
                description=(
                    "Vim-style jump shortcuts: lowercase 'g' jumps immediately to the first "
                    "entry or top line; uppercase 'G' jumps to the last entry or bottom line "
                    "in both the main table and all scrollable modals."
                ),
                related="TUI: Up/Down, PgUp/PgDn",
                examples=(
                    "Press 'G' in the main table to inspect the last job in your crontab.",
                    "Press 'G' in the Environment modal ('e') to check trailing directives.",
                    "Press 'g' in the Audit Log modal ('l') to jump back to the newest event.",
                ),
            ),
            HelpTopic(
                keys="Enter / Space",
                summary="Open Job Details modal (or open item in modals)",
                title="Job Details Modal (Enter / Space)",
                description=(
                    "Opens a centered breakdown of the selected job showing Schedule, "
                    "human-readable Summary, live Next run countdown, 5-field Expression, "
                    "User (with --system), Directory, Command, Options, Environment profile, "
                    "Redirect, Comment, and the exact original Cron line."
                ),
                related="TUI: PgUp/PgDn scroll, j/k switch job, Esc/q close",
                examples=(
                    "Select a job and press Enter to see its Next run countdown and full options.",
                    "Double-click any job row with the mouse to open Job Details directly.",
                    "Press 'c' or 'b' inside Job Details to preview themes on the modal.",
                ),
            ),
            HelpTopic(
                keys="/",
                summary="Live filter (dir, cmd, time, expr, comment, user)",
                title="Interactive Live Filter (/)",
                description=(
                    "Enters case-insensitive UTF-8 live search across directory, cleaned "
                    "script, raw command, time label, frequency, 5-field cron expression, "
                    "human-readable summary, job comments, and username (--system). "
                    "Press Enter to keep the filter active, or Esc to clear it."
                ),
                related="TUI: Enter confirm filter, Esc clear filter, Backspace edit",
                examples=(
                    "Type '/backup' + Enter to show only backup jobs and directories.",
                    "Type '/mon-fri' or '/every 5m' to filter by readable schedule summary.",
                    "Type '/30 05' in 5-field view or '/root' with --system to narrow results.",
                ),
            ),
            HelpTopic(
                keys="s",
                summary="Cycle sort order (original / time / directory)",
                title="Sort Order Cycling (s)",
                description=(
                    "Cycles the visible job list through three deterministic sort orders: "
                    "'original' (crontab file order), 'time' (chronological HH:MM, macros "
                    "last), and 'directory' (alphabetical by working directory)."
                ),
                related="CLI: --sort <original|time|directory|dir> | config.ini: [ui] sort",
                examples=(
                    "Press 's' once to sort jobs chronologically by execution time.",
                    "Start directly sorted by time: cronlens --sort time",
                    "Press 'w' after choosing a sort order to persist it in config.ini.",
                ),
            ),
            HelpTopic(
                keys="S",
                summary="Create immediate backup snapshot of current crontab",
                title="Quick Local Backup Snapshot (Shift+S)",
                description=(
                    "Saves an immutable, SHA-256 verified snapshot of the currently loaded "
                    "crontab under ~/.local/state/cronlens/backups/ (no Git needed). "
                    "Identical snapshots are deduplicated automatically and logged to audit.log."
                ),
                related="CLI: --backup [-m NOTE] [--force] | config.ini: [backup] dir, keep",
                examples=(
                    "Press Shift+S before editing crontab to take a quick safety snapshot.",
                    "CLI snapshot with a note: cronlens --backup -m \"before deploy 2.4\"",
                    "Inspect saved snapshots later with 'v' in TUI or 'cronlens --list-backups'.",
                ),
            ),
            HelpTopic(
                keys="v / V",
                summary="Open Backups & Versioning modal (diff & restore)",
                title="Backups, Diff & Guided Recovery (v / V)",
                description=(
                    "Opens the Git-free versioning manager listing all saved snapshots "
                    "(newest first). Press 'n' to take a new backup, Enter or 'd' to view "
                    "a colored unified diff against the live crontab, or Shift+R followed "
                    "by Shift+Y to restore safely (automatically creates a pre-restore backup)."
                ),
                related="CLI: --list-backups, --diff <ID>, --restore <ID> [--dry-run] [--yes]",
                examples=(
                    "Press 'v', pick a snapshot, and press Enter to inspect changes vs production.",
                    "CLI dry-run recovery check: cronlens --restore <ID> --dry-run",
                    "Recover after an accidental 'crontab -r': cronlens --restore <ID>",
                ),
            ),
            HelpTopic(
                keys="l / L",
                summary="Open read-only Audit Log modal",
                title="Persistent Audit Log Viewer (l / L)",
                description=(
                    "Opens a read-only scrollable viewer of ~/.local/state/cronlens/audit.log "
                    "(newest events first, color-coded by action and outcome). Records backups, "
                    "diffs, restores (including cancellations and pre-restore IDs), config "
                    "saves, JSON exports, and sessions. Press 'r' inside the modal to refresh."
                ),
                related="CLI: --log / --show-log [--tail N] [--json] [--no-log] | config.ini: [audit]",
                examples=(
                    "Press 'l' in the TUI to verify the latest backup and restore events.",
                    "Inspect the last 20 audit events in CLI: cronlens --log --tail 20",
                    "Export audit trail for SIEM/scripts: cronlens --show-log --json",
                ),
            ),
            HelpTopic(
                keys="f",
                summary="Toggle compact view / 5-field cron view",
                title="Compact vs 5-Field Cron Layout (f)",
                description=(
                    "Switches between the human-friendly compact view (TIME, FREQ, DIRECTORY, "
                    "SCRIPT / COMMAND) and the classic 5-field cron layout (MIN, HOUR, DOM, "
                    "MON, DOW, DIR, COMMAND). Column widths adapt automatically on narrow screens."
                ),
                related="CLI: --full-cron / --compact | config.ini: [ui] view",
                examples=(
                    "Press 'f' to inspect exact MIN/HOUR/DOM/MON/DOW columns side by side.",
                    "Start in 5-field layout: cronlens --full-cron",
                    "Override 'view = full' in config.ini for one run: cronlens --compact",
                ),
            ),
            HelpTopic(
                keys="r",
                summary="Toggle cleaned command / raw command",
                title="Cleaned vs Raw Command View (r)",
                description=(
                    "Toggles whether cronlens peels repetitive boilerplate (.bash_profile "
                    "sourcing, leading 'cd <dir> &&', and trailing output redirects) into "
                    "separate columns or displays the untouched raw cron command."
                ),
                related="CLI: --raw / --clean | config.ini: [ui] raw",
                examples=(
                    "Press 'r' during a security audit to verify raw commands inline.",
                    "Start directly in raw mode: cronlens --raw",
                    "Override 'raw = true' in config.ini for one run: cronlens --clean",
                ),
            ),
            HelpTopic(
                keys="e / E",
                summary="Inspect crontab environment variables",
                title="Crontab Environment Variables Modal (e / E)",
                description=(
                    "Displays all KEY=VALUE directives defined in the crontab (including "
                    "'KEY = VALUE' spacing). Execution-sensitive variables such as SHELL, "
                    "PATH, LD_PRELOAD, BASH_ENV, and PYTHONPATH are flagged with '[!]' and "
                    "indicated in the top header as 'env: N!'."
                ),
                related="TUI: header badge 'env: N!' | JSON: env_vars[].sensitive",
                examples=(
                    "Notice 'env: 3!' in the header and press 'e' to inspect PATH and SHELL.",
                    "Scroll long environment lists with Up/Down, PgUp/PgDn, or the mouse wheel.",
                    "Audit sensitive env vars in CI: cronlens --json | jq '.env_vars'",
                ),
            ),
            HelpTopic(
                keys="t / T",
                summary="Open interactive color theme picker",
                title="Interactive Color Theme Picker (t / T)",
                description=(
                    "Opens a centered list of all available 8-color and 256-color palettes. "
                    "Moving with Up/Down, j/k, or clicking a row previews that palette live "
                    "on screen. Press Enter (or double-click) to apply, 'b' to toggle B&W, "
                    "or Esc (or click outside) to cancel and restore the previous theme."
                ),
                related="CLI: --theme <NAME>, --list-themes | config.ini: [ui] theme",
                examples=(
                    "Press 't', preview 'Nord' or 'Gruvbox' live, then press Enter to apply.",
                    "Preview all 18 themes with ANSI colors in CLI: cronlens --list-themes",
                    "Start directly with Dracula: cronlens --theme Dracula",
                ),
            ),
            HelpTopic(
                keys="c / C",
                summary="Cycle color theme forward / backward",
                title="Quick Theme Cycling (c / C)",
                description=(
                    "Cycles immediately forward ('c') or backward ('C') through available "
                    "color palettes without opening the Theme Picker modal. Also works while "
                    "inside the Job Details modal; if in B&W mode, re-enables colors."
                ),
                related="TUI: t/T (picker), b (B&W), w (save) | CLI: --theme <NAME>",
                examples=(
                    "Press 'c' repeatedly to step forward through all 8/256-color palettes.",
                    "Press 'C' (Shift+c) to step back to the previous theme.",
                    "Press 'w' once you find your favorite theme to save it permanently.",
                ),
            ),
            HelpTopic(
                keys="b / B",
                summary="Toggle Black & White mode",
                title="Black & White Monochrome Mode (b / B)",
                description=(
                    "Instantly toggles terminal colors OFF/ON using clean bold/dim/reverse "
                    "monochrome attributes while preserving your selected palette name for "
                    "when colors are turned back on."
                ),
                related="CLI: --no-color / --color | config.ini: [ui] color",
                examples=(
                    "Press 'b' on low-contrast terminals or monochrome SSH sessions.",
                    "Start in B&W mode from CLI: cronlens --no-color",
                    "Force colors when config.ini has color = false: cronlens --color",
                ),
            ),
            HelpTopic(
                keys="w / W",
                summary="Save current preferences to config.ini",
                title="Save Preferences Atomically (w / W)",
                description=(
                    "Writes all active UI, backup, and audit preferences atomically (0600 "
                    "file inside 0700 directory, fsync + os.replace, symlink targets rejected) "
                    "to ~/.config/cronlens/config.ini (or the path passed via --config)."
                ),
                related="CLI: --config <PATH> | Manual: man 5 cronlens | sample_config.ini",
                examples=(
                    "Pick theme, sort order, and view in TUI, then press 'w' to persist them.",
                    "Edit ~/.config/cronlens/config.ini manually to tune [backup] and [audit].",
                    "Test a custom profile: cronlens --config ./sample_config.ini",
                ),
            ),
            HelpTopic(
                keys="Ctrl+L / F5",
                summary="Force full screen redraw & color reinit",
                title="Full Screen Redraw (Ctrl+L / F5)",
                description=(
                    "Forces a complete ncurses geometry refresh, clears screen artifacts, "
                    "and invalidates the color-pair cache so colors reinitialize cleanly "
                    "(especially useful in SecureCRT/SSH after switching terminal profiles)."
                ),
                related="TUI: automatic KEY_RESIZE handling",
                examples=(
                    "Press Ctrl+L if a system broadcast message or SSH glitch garbles the screen.",
                    "Press F5 after resizing a tmux pane or switching terminal color profiles.",
                ),
            ),
            HelpTopic(
                keys="? / h",
                summary="Open interactive Help & Examples",
                title="Interactive Help & Examples (? / h)",
                description=(
                    "Opens this interactive Help catalog. Navigate topics with Up/Down, "
                    "j/k, or mouse clicks, and press Enter (or double-click) on any item "
                    "to view its extended explanation, CLI/config options, and examples."
                ),
                related="Manuals: man 1 cronlens, man 5 cronlens | CLI: cronlens --help",
                examples=(
                    "Press '?' anytime, highlight a shortcut, and press Enter for examples.",
                    "Press Esc or Backspace in a detail view to return to the Help list.",
                    "Read full offline manuals: man 1 cronlens  /  man 5 cronlens",
                ),
            ),
            HelpTopic(
                keys="Mouse",
                summary="Click row/theme/backup, double-click details/apply, wheel",
                title="Mouse Pointing & Wheel Support",
                description=(
                    "Left-click selects rows in the main table, themes in Theme Picker, "
                    "backups in the Backups modal, and topics in Help. Double-click (or "
                    "a second click on the highlighted item) opens details/diff or applies "
                    "the theme. Wheel scrolls tables/modals; clicking outside closes modals."
                ),
                related="CLI: --no-mouse / --mouse | config.ini: [ui] mouse",
                examples=(
                    "Click a theme in 't' to preview live; click it again to apply and close.",
                    "Double-click any job row in the table to open Job Details immediately.",
                    "Disable mouse capture for native SSH copy/paste: cronlens --no-mouse",
                ),
            ),
            HelpTopic(
                keys="Live Watch",
                summary="Real-time external change popup (reload or ignore)",
                title="Real-Time External Change Detection",
                description=(
                    "While cronlens is open, it watches the loaded crontab file (via mtime/size "
                    "every 1s) or live 'crontab -l' (every 3s) with minimal CPU overhead. When "
                    "another user or deployment modifies the crontab, a centered notification "
                    "popup alerts you immediately with a change summary and diff preview."
                ),
                related="Popup: Enter/r/Space reload now, Esc/i/q ignore",
                examples=(
                    "Edit the watched file in another terminal: cronlens pops up an alert within ~1s.",
                    "Press Enter or 'r' in the popup to reload immediately without restarting.",
                    "Press Esc or 'i' to dismiss and keep viewing your current snapshot.",
                ),
            ),
            HelpTopic(
                keys="q / Ctrl+C",
                summary="Quit cronlens cleanly",
                title="Quit cronlens (q / Q / Ctrl+C)",
                description=(
                    "Exits cronlens cleanly, restores terminal state via curses.wrapper "
                    "(also guaranteed on SIGTERM and SIGHUP), and records a session_end "
                    "entry in the persistent audit log."
                ),
                related="Signals: SIGINT, SIGTERM, SIGHUP",
                examples=(
                    "Press 'q' from the main table to exit immediately.",
                    "Press 'q' or Esc inside any modal to close that modal first.",
                ),
            ),
        ]

    @classmethod
    def draw_help_modal(
        cls,
        stdscr: curses.window,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
        cursor_idx: int = 0,
        view_mode: str = "list",
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34:
            return 0, 0, 1

        topics = cls.help_topics(ascii_mode=ascii_mode)
        nav_keys = "Up/Dn" if ascii_mode else "↑↓"
        safe_cursor = max(0, min(cursor_idx, len(topics) - 1))

        if view_mode == "detail":
            topic = topics[safe_cursor]
            modal_w = min(max(64, max_x - 8), 86, max_x - 2)
            inner_w = modal_w - 4

            detail_lines: list[tuple[str, int]] = []
            detail_lines.append(("Overview:", theme.title))
            for chunk in (
                textwrap.wrap(
                    topic.description,
                    width=inner_w - 2,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [topic.description]
            ):
                detail_lines.append((f"  {chunk}", theme.command))
            detail_lines.append(("", theme.dim))
            detail_lines.append(("CLI / Config:", theme.title))
            for chunk in (
                textwrap.wrap(
                    topic.related,
                    width=inner_w - 2,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [topic.related]
            ):
                detail_lines.append((f"  {chunk}", theme.env))
            detail_lines.append(("", theme.dim))
            detail_lines.append(("Examples:", theme.title))
            for ex_idx, ex_text in enumerate(topic.examples, start=1):
                prefix = f"  {ex_idx}. "
                wrapped_ex = textwrap.wrap(
                    ex_text,
                    width=max(12, inner_w - len(prefix)),
                    break_long_words=True,
                    break_on_hyphens=False,
                ) or [ex_text]
                for i, chunk in enumerate(wrapped_ex):
                    lead = prefix if i == 0 else (" " * len(prefix))
                    detail_lines.append((f"{lead}{chunk}", theme.accent if i == 0 else theme.command))

            total_lines = len(detail_lines)
            desired_h = total_lines + 6
            modal_h = min(desired_h, max_y - 2)
            start_y = max(0, (max_y - modal_h) // 2)
            start_x = max(0, (max_x - modal_w) // 2)
            cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

            max_content_rows = max(1, modal_h - 5)
            max_scroll = max(0, total_lines - max_content_rows)
            clamped_offset = max(0, min(scroll_offset, max_scroll))

            try:
                win = curses.newwin(modal_h, modal_w, start_y, start_x)
            except curses.error:
                return clamped_offset, max_scroll, max_content_rows
            try:
                win.erase()
                cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
                if max_scroll > 0:
                    first_row = clamped_offset + 1
                    last_row = min(total_lines, clamped_offset + max_content_rows)
                    title = (
                        f" Help: {topic.title} [{topic.keys}] "
                        f"({first_row}-{last_row}/{total_lines}) "
                    )
                else:
                    title = f" Help: {topic.title} [{topic.keys}] "
                cls.safe_addnstr(
                    win,
                    0,
                    2,
                    TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                    modal_w - 4,
                    theme.title,
                )
                for row_i, (txt, attr) in enumerate(
                    detail_lines[clamped_offset : clamped_offset + max_content_rows]
                ):
                    if txt:
                        cls.safe_addnstr(
                            win,
                            2 + row_i,
                            2,
                            TextSanitizer.truncate(txt, inner_w, ascii_mode=ascii_mode),
                            inner_w,
                            attr,
                        )
                footer_txt = (
                    f"Esc/Backspace/q: back to help  ?: close  {nav_keys}/jk/PgUp/PgDn: scroll"
                )
                cls.safe_addnstr(
                    win,
                    modal_h - 2,
                    2,
                    TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                    inner_w,
                    theme.dim,
                )
                win.noutrefresh()
            finally:
                del win
            return clamped_offset, max_scroll, max_content_rows

        # Interactive list view
        key_w = max(len(t.keys) for t in topics)
        modal_w = min(max(64, max_x - 8), 84, max_x - 2)
        inner_w = modal_w - 4
        desc_w = max(14, inner_w - key_w - 4)

        total_lines = len(topics)
        desired_h = total_lines + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        max_content_rows = max(1, modal_h - 5)
        max_scroll = max(0, total_lines - max_content_rows)
        clamped_offset = max(0, min(scroll_offset, max_scroll))
        if safe_cursor < clamped_offset:
            clamped_offset = safe_cursor
        elif safe_cursor >= clamped_offset + max_content_rows:
            clamped_offset = safe_cursor - max_content_rows + 1

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = f" Keyboard Shortcuts — cronlens v{__version__} ({first_row}-{last_row}/{total_lines}) "
            else:
                title = f" Keyboard Shortcuts — cronlens v{__version__} "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            for row_i in range(max_content_rows):
                t_idx = clamped_offset + row_i
                if t_idx >= total_lines:
                    break
                topic = topics[t_idx]
                y = 2 + row_i
                desc_trunc = TextSanitizer.truncate(
                    topic.summary, desc_w, ascii_mode=ascii_mode
                )
                if t_idx == safe_cursor:
                    line = f" {topic.keys:<{key_w}}   {desc_trunc}"
                    padded = TextSanitizer.truncate(
                        line, inner_w, ascii_mode=ascii_mode
                    ).ljust(inner_w)
                    cls.safe_addnstr(win, y, 2, padded, inner_w, theme.selected)
                else:
                    cls.safe_addnstr(win, y, 3, f"{topic.keys:<{key_w}}", key_w, theme.accent)
                    cls.safe_addnstr(win, y, 3 + key_w + 3, desc_trunc, desc_w, theme.command)

            footer_y = modal_h - 2
            footer_txt = f"Enter: details & examples  {nav_keys}/jk: select  Esc/?/h/q: close"
            cls.safe_addnstr(
                win,
                footer_y,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @classmethod
    def draw_backup_modal(
        cls,
        stdscr: curses.window,
        records: list[BackupRecord],
        cursor_idx: int,
        view_mode: str,
        diff_lines: list[str],
        diff_title: str,
        confirm_restore_id: str,
        notice_msg: str,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 40:
            return 0, 0, 1

        modal_w = min(max(68, max_x - 6), 104, max_x - 2)
        inner_w = modal_w - 4

        if view_mode == "diff":
            rendered_diff = diff_lines if diff_lines else ["No differences vs current crontab."]
            total_lines = len(rendered_diff)
            desired_h = total_lines + 6
            modal_h = min(desired_h, max_y - 2)
            start_y = max(0, (max_y - modal_h) // 2)
            start_x = max(0, (max_x - modal_w) // 2)
            cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)
            max_content_rows = max(1, modal_h - 5)
            max_scroll = max(0, total_lines - max_content_rows)
            clamped_offset = max(0, min(scroll_offset, max_scroll))
            try:
                win = curses.newwin(modal_h, modal_w, start_y, start_x)
            except curses.error:
                return clamped_offset, max_scroll, max_content_rows
            try:
                win.erase()
                cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
                if max_scroll > 0:
                    first_row = clamped_offset + 1
                    last_row = min(total_lines, clamped_offset + max_content_rows)
                    title = f" Diff: {diff_title} ({first_row}-{last_row}/{total_lines}) "
                else:
                    title = f" Diff: {diff_title} "
                cls.safe_addnstr(
                    win,
                    0,
                    2,
                    TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                    modal_w - 4,
                    theme.title,
                )
                for row_i, line in enumerate(
                    rendered_diff[clamped_offset : clamped_offset + max_content_rows]
                ):
                    if line.startswith("+++") or line.startswith("---"):
                        attr = theme.title
                    elif line.startswith("@@"):
                        attr = theme.time
                    elif line.startswith("+"):
                        attr = theme.command
                    elif line.startswith("-"):
                        attr = theme.accent
                    else:
                        attr = theme.dim
                    cls.safe_addnstr(
                        win,
                        2 + row_i,
                        2,
                        TextSanitizer.truncate(line, inner_w, ascii_mode=ascii_mode),
                        inner_w,
                        attr,
                    )
                nav_keys = "Up/Dn" if ascii_mode else "↑↓"
                footer_txt = f"Esc/q/d: back to backups  {nav_keys}/jk/PgUp/PgDn: scroll"
                cls.safe_addnstr(
                    win,
                    modal_h - 2,
                    2,
                    TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                    inner_w,
                    theme.dim,
                )
                win.noutrefresh()
            finally:
                del win
            return clamped_offset, max_scroll, max_content_rows

        # List view
        total_lines = max(1, len(records))
        extra_banner = 1 if (confirm_restore_id or notice_msg) else 0
        desired_h = total_lines + 6 + extra_banner
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        max_content_rows = max(1, modal_h - 5 - extra_banner)
        max_scroll = max(0, total_lines - max_content_rows)
        safe_cursor = max(0, min(cursor_idx, total_lines - 1))
        clamped_offset = max(0, min(scroll_offset, max_scroll))
        if records:
            if safe_cursor < clamped_offset:
                clamped_offset = safe_cursor
            elif safe_cursor >= clamped_offset + max_content_rows:
                clamped_offset = safe_cursor - max_content_rows + 1

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
            if max_scroll > 0 and records:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = f" Crontab Backups ({len(records)}) [{first_row}-{last_row}/{total_lines}] "
            else:
                title = f" Crontab Backups ({len(records)}) "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            if not records:
                cls.safe_addnstr(
                    win,
                    2,
                    2,
                    TextSanitizer.truncate(
                        "No backups yet. Press 'n' to create a snapshot of the current crontab.",
                        inner_w,
                        ascii_mode=ascii_mode,
                    ),
                    inner_w,
                    theme.dim,
                )
            else:
                for row_i in range(max_content_rows):
                    rec_idx = clamped_offset + row_i
                    if rec_idx >= len(records):
                        break
                    rec = records[rec_idx]
                    created = rec.created_at.replace("T", " ")[:19]
                    msg = f"  {rec.message}" if rec.message else ""
                    line = (
                        f" {rec.snapshot_id:<24}  {created}  "
                        f"{rec.job_count:>3}j  {rec.sha256[:8]}{msg}"
                    )
                    y = 2 + row_i
                    if rec_idx == safe_cursor:
                        padded = TextSanitizer.truncate(
                            line, inner_w, ascii_mode=ascii_mode
                        ).ljust(inner_w)
                        cls.safe_addnstr(win, y, 2, padded, inner_w, theme.selected)
                    else:
                        cls.safe_addnstr(
                            win,
                            y,
                            2,
                            TextSanitizer.truncate(line, inner_w, ascii_mode=ascii_mode),
                            inner_w,
                            theme.command,
                        )

            if confirm_restore_id:
                banner = (
                    f"[!] CONFIRM RESTORE '{confirm_restore_id}'? "
                    f"Auto pre-restore backup will be created. Press Y to apply, any key to cancel."
                )
                cls.safe_addnstr(
                    win,
                    modal_h - 3,
                    2,
                    TextSanitizer.truncate(banner, inner_w, ascii_mode=ascii_mode),
                    inner_w,
                    theme.accent,
                )
            elif notice_msg:
                cls.safe_addnstr(
                    win,
                    modal_h - 3,
                    2,
                    TextSanitizer.truncate(notice_msg, inner_w, ascii_mode=ascii_mode),
                    inner_w,
                    theme.accent,
                )

            nav_keys = "Up/Dn" if ascii_mode else "↑↓"
            footer_txt = (
                f"n: new backup  Enter/d: diff  R: restore  {nav_keys}/jk: select  Esc/q/v: close"
            )
            cls.safe_addnstr(
                win,
                modal_h - 2,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @classmethod
    def draw_log_modal(
        cls,
        stdscr: curses.window,
        entries: list[str],
        log_path: str,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 40:
            return 0, 0, 1

        modal_w = min(max(72, max_x - 4), 116, max_x - 2)
        inner_w = modal_w - 4

        # Display newest entries first for immediate incident/recovery visibility
        display_lines: list[tuple[str, int]] = []
        if not entries:
            display_lines.append((f"No audit log entries found in {log_path}.", theme.dim))
        else:
            for raw_line in reversed(entries):
                parsed = AuditLogger.parse_entry(raw_line)
                res_val = parsed.get("result", "").lower()
                act_val = parsed.get("action", "").lower()
                if res_val in ("error", "failed", "cancelled"):
                    attr = theme.accent
                elif act_val in ("restore", "backup", "restore_dry_run"):
                    attr = theme.time
                elif res_val == "ok":
                    attr = theme.command
                else:
                    attr = theme.env
                wrapped = textwrap.wrap(
                    raw_line,
                    width=inner_w,
                    break_long_words=True,
                    break_on_hyphens=False,
                ) or [raw_line]
                for chunk in wrapped:
                    display_lines.append((chunk, attr))

        total_lines = len(display_lines)
        desired_h = total_lines + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        max_content_rows = max(1, modal_h - 5)
        max_scroll = max(0, total_lines - max_content_rows)
        clamped_offset = max(0, min(scroll_offset, max_scroll))

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return clamped_offset, max_scroll, max_content_rows
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = (
                    f" Audit Log ({len(entries)} events, newest first) "
                    f"[{first_row}-{last_row}/{total_lines}] "
                )
            else:
                title = f" Audit Log ({len(entries)} events, newest first) "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            for row_i, (chunk, attr) in enumerate(
                display_lines[clamped_offset : clamped_offset + max_content_rows]
            ):
                cls.safe_addnstr(win, 2 + row_i, 2, chunk, inner_w, attr)

            nav_keys = "Up/Dn" if ascii_mode else "↑↓"
            footer_txt = (
                f"Esc/Enter/l/q: close  r: refresh  {nav_keys}/jk/PgUp/PgDn: scroll"
            )
            cls.safe_addnstr(
                win,
                modal_h - 2,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.dim,
            )
            win.noutrefresh()
        finally:
            del win
        return clamped_offset, max_scroll, max_content_rows

    @classmethod
    def draw_change_modal(
        cls,
        stdscr: curses.window,
        summary_lines: list[tuple[str, str]],
        ascii_mode: bool,
        theme: Theme,
    ) -> None:
        """Draws a centered real-time notification popup when the crontab changes externally."""
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 40:
            return

        modal_w = min(max(62, max_x - 10), 88, max_x - 2)
        inner_w = modal_w - 4

        rendered: list[tuple[str, int]] = []
        style_map = {
            "title": theme.title,
            "accent": theme.accent,
            "add": theme.command,
            "del": theme.accent,
            "dim": theme.dim,
            "normal": theme.env,
        }
        for kind, text in summary_lines:
            attr = style_map.get(kind, theme.command)
            if not text:
                rendered.append(("", theme.dim))
                continue
            wrapped = textwrap.wrap(
                text, width=inner_w, break_long_words=True, break_on_hyphens=False
            ) or [text]
            for chunk in wrapped:
                rendered.append((chunk, attr))

        desired_h = len(rendered) + 6
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)
        max_content_rows = max(1, modal_h - 5)

        try:
            win = curses.newwin(modal_h, modal_w, start_y, start_x)
        except curses.error:
            return
        try:
            win.erase()
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.accent)
            title = " [!] Crontab Modified Externally "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.accent,
            )
            for row_i, (chunk, attr) in enumerate(rendered[:max_content_rows]):
                if chunk:
                    cls.safe_addnstr(
                        win,
                        2 + row_i,
                        2,
                        TextSanitizer.truncate(chunk, inner_w, ascii_mode=ascii_mode),
                        inner_w,
                        attr,
                    )
            footer_txt = "Enter / r / Space: reload now    Esc / i / q: ignore"
            cls.safe_addnstr(
                win,
                modal_h - 2,
                2,
                TextSanitizer.truncate(footer_txt, inner_w, ascii_mode=ascii_mode),
                inner_w,
                theme.title,
            )
            win.noutrefresh()
        finally:
            del win


# ---------------------------------------------------------------------------
# TUI Application Controller
# ---------------------------------------------------------------------------


class CronLensApp:
    """Main TUI controller: manages state, user input, and rendering loop."""

    SORT_MODES = ("original", "time", "directory")
    MAX_FILTER_LEN = 256
    POLL_TIMEOUT_MS = 500
    FILE_POLL_INTERVAL_SEC = 1.0
    CRONTAB_POLL_INTERVAL_SEC = 3.0
    _KEY_TIMEOUT = -2
    SORT_INIT_MAP = {
        "original": 0,
        "time": 1,
        "directory": 2,
    }

    def __init__(
        self,
        entries: list[CronEntry],
        env_vars: list[str],
        config: AppConfig,
        ascii_mode: bool,
        skipped_lines: list[tuple[int, str]] | None = None,
        system_crontab: bool = False,
        raw_lines: list[str] | None = None,
        source: str | None = None,
        audit_logger: AuditLogger | None = None,
        persisted_config: AppConfig | None = None,
    ) -> None:
        self.entries = entries
        self.env_vars = env_vars
        self.skipped_lines: list[tuple[int, str]] = list(skipped_lines) if skipped_lines else []
        self.system_crontab = system_crontab
        self.source = source
        self.raw_text: str = (
            ("\n".join(raw_lines) + "\n")
            if raw_lines
            else ("\n".join(e.raw_line for e in entries) + ("\n" if entries else ""))
        )
        self.backup_dir = BackupStore.resolve_dir(config.backup_dir)
        self.backup_keep = config.backup_keep
        self.audit_logger = (
            audit_logger
            if audit_logger is not None
            else AuditLogger(
                log_path=config.audit_log_file,
                enabled=config.audit_enabled,
                max_bytes=config.audit_max_bytes,
                verbose=config.audit_verbose,
            )
        )
        base_persist = persisted_config if persisted_config is not None else config
        self._persisted_backup_dir = base_persist.backup_dir
        self._persisted_backup_keep = base_persist.backup_keep
        self._persisted_audit_log_file = base_persist.audit_log_file
        self._persisted_audit_enabled = base_persist.audit_enabled
        self._persisted_audit_max_bytes = base_persist.audit_max_bytes
        self._persisted_audit_verbose = base_persist.audit_verbose
        self.has_sensitive_env = any(CronParser.is_sensitive_env(v) for v in env_vars)
        self.config_path = config.config_path
        self.borders_setting = config.borders
        self.ascii_mode = ascii_mode
        self.full_cron = config.full_cron
        self.raw_mode = config.raw
        self.mouse_enabled = config.mouse
        self.sort_idx = self.SORT_INIT_MAP.get(config.sort, 0)
        self.theme_manager = ThemeManager(
            initial_theme=config.theme,
            color_enabled=config.color,
        )

        self.filter_text = ""
        self.filtering = False
        self.show_modal = False
        self.show_env_modal = False
        self.show_theme_modal = False
        self.show_help_modal = False
        self.show_backup_modal = False
        self.show_log_modal = False
        self.show_change_modal = False
        self._source_sha256 = hashlib.sha256(self.raw_text.encode("utf-8")).hexdigest()
        self._dismissed_change_sha256 = ""
        self._source_stat_sig = self._stat_source()
        self._last_poll_monotonic = time.monotonic()
        self.pending_change_text = ""
        self.pending_change_sha256 = ""
        self.pending_change_summary: list[tuple[str, str]] = []
        self.detail_modal_offset = 0
        self.detail_modal_max_scroll = 0
        self.detail_modal_page = 1
        self.env_modal_offset = 0
        self.env_modal_max_scroll = 0
        self.env_modal_page = 1
        self.theme_modal_cursor = 0
        self.theme_modal_offset = 0
        self.theme_modal_page = 1
        self._theme_orig_idx = 0
        self._theme_orig_color = config.color
        self.help_modal_cursor = 0
        self.help_modal_view = "list"  # list | detail
        self.help_modal_list_offset = 0
        self.help_modal_offset = 0
        self.help_modal_max_scroll = 0
        self.help_modal_page = 1
        self.backup_records: list[BackupRecord] = []
        self.backup_modal_cursor = 0
        self.backup_modal_offset = 0
        self.backup_modal_max_scroll = 0
        self.backup_modal_page = 1
        self.backup_modal_view = "list"  # list | diff
        self.backup_diff_lines: list[str] = []
        self.backup_diff_title = ""
        self.backup_confirm_restore_id = ""
        self.backup_notice_msg = ""
        self.log_modal_entries: list[str] = []
        self.log_modal_offset = 0
        self.log_modal_max_scroll = 0
        self.log_modal_page = 1
        self._table_list_top = 4
        self._active_modal_rect: tuple[int, int, int, int] | None = None
        self.selected = 0
        self.offset = 0
        self.status_msg = ""
        self.status_is_error = False
        self._visible_cache_key: tuple[str, int] | None = None
        self._visible_cache: list[CronEntry] = []
        self._layout_cache_key: tuple[str, int, bool, bool, int] | None = None
        self._layout_cache: tuple[list[str], list[list[str]], int, list[int]] = (
            [],
            [],
            2,
            [],
        )

    def run(self, stdscr: curses.window) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.keypad(True)
        if hasattr(stdscr, "timeout"):
            try:
                stdscr.timeout(self.POLL_TIMEOUT_MS)
            except curses.error:
                pass
        self._init_mouse()
        self.theme_manager.init_curses_colors()

        try:
            while True:
                visible = self._visible_entries()
                if visible:
                    self.selected = max(0, min(self.selected, len(visible) - 1))
                else:
                    self.selected = 0
                    self.show_modal = False

                stdscr.erase()
                max_y, max_x = stdscr.getmaxyx()

                if max_y < 6 or max_x < 24:
                    if not self._render_too_small(stdscr, max_x):
                        break
                    continue

                list_height = self._render(stdscr, visible, max_y, max_x)
                curses.doupdate()

                while True:
                    key = self._read_key(stdscr)
                    if key == self._KEY_TIMEOUT:
                        if self.check_external_change():
                            break
                        continue
                    break

                if key == self._KEY_TIMEOUT:
                    continue

                self.status_msg = ""
                self.status_is_error = False

                if key in (-1, 3):
                    break
                if key in (curses.KEY_RESIZE, 12, curses.KEY_F5):
                    self._handle_resize_or_redraw(stdscr, key)
                    continue
                if key == getattr(curses, "KEY_MOUSE", -999):
                    self._handle_mouse(len(visible), list_height)
                    continue
                if self.show_change_modal:
                    self._handle_change_modal_key(key)
                    continue
                if self.show_help_modal:
                    self._handle_help_modal_key(key)
                    continue
                if self.show_log_modal:
                    self._handle_log_modal_key(key)
                    continue
                if self.show_backup_modal:
                    self._handle_backup_modal_key(key)
                    continue
                if self.show_theme_modal:
                    self._handle_theme_modal_key(key)
                    continue
                if self.show_env_modal:
                    self._handle_env_modal_key(key)
                    continue
                if self.show_modal:
                    self._handle_detail_modal_key(key, len(visible))
                    continue
                if self.filtering:
                    self._handle_filter_key(key)
                    continue
                if not self._handle_main_key(key, len(visible), list_height):
                    break
        finally:
            self._disable_mouse()

    def _visible_entries(self) -> list[CronEntry]:
        cache_key = (self.filter_text, self.sort_idx)
        if cache_key == self._visible_cache_key:
            return self._visible_cache
        q = self.filter_text.lower()
        filtered = [e for e in self.entries if e.matches_filter(q)]
        visible = CronEntry.sort_entries(filtered, self.SORT_MODES[self.sort_idx])
        self._visible_cache_key = cache_key
        self._visible_cache = visible
        return visible

    def _table_layout(
        self,
        visible: list[CronEntry],
        max_x: int,
    ) -> tuple[list[str], list[list[str]], int, list[int]]:
        layout_key = (self.filter_text, self.sort_idx, self.full_cron, self.raw_mode, max_x)
        if layout_key == self._layout_cache_key:
            return self._layout_cache
        if self.full_cron:
            headers = (
                ["#", "MIN", "HOUR", "DOM", "MON", "DOW", "USER", "DIR", "COMMAND"]
                if self.system_crontab
                else ["#", "MIN", "HOUR", "DOM", "MON", "DOW", "DIR", "COMMAND"]
            )
        else:
            headers = (
                ["#", "TIME", "FREQ", "USER", "DIRECTORY", "SCRIPT / COMMAND"]
                if self.system_crontab
                else ["#", "TIME", "FREQ", "DIRECTORY", "SCRIPT / COMMAND"]
            )
        rows = [
            e.row_cells(
                full_cron=self.full_cron,
                raw_mode=self.raw_mode,
                show_user=self.system_crontab,
            )
            for e in visible
        ]
        col_gap = CursesRenderer.column_gap(len(headers), max_x)
        widths = CursesRenderer.compute_widths(headers, rows, max_x, gap=col_gap)
        self._layout_cache_key = layout_key
        self._layout_cache = (headers, rows, col_gap, widths)
        return self._layout_cache

    def _render_too_small(self, stdscr: curses.window, max_x: int) -> bool:
        CursesRenderer.safe_addnstr(stdscr, 0, 0, "Window too small", max_x)
        stdscr.refresh()
        key = self._read_key(stdscr)
        if key == self._KEY_TIMEOUT:
            self.check_external_change()
            return True
        if key in (-1, 3, "q", "Q", ord("q"), ord("Q")):
            return False
        if key in (curses.KEY_RESIZE, 12, curses.KEY_F5):
            self._handle_resize_or_redraw(stdscr, key, force_clear=True)
        return True

    def _render(
        self,
        stdscr: curses.window,
        visible: list[CronEntry],
        max_y: int,
        max_x: int,
    ) -> int:
        theme = self.theme_manager.current_theme
        sort_name = self.SORT_MODES[self.sort_idx]

        mode_tag = "5-fields" if self.full_cron else "compact"
        cmd_tag = "raw" if self.raw_mode else "clean"
        env_tag = (
            f" | env: {len(self.env_vars)}{'!' if self.has_sensitive_env else ''}"
            if self.env_vars
            else ""
        )
        skipped_tag = (
            f" | skipped: {len(self.skipped_lines)}!" if self.skipped_lines else ""
        )
        sys_tag = " | system" if self.system_crontab else ""
        title_left = f" cronlens v{__version__}  ({len(visible)}/{len(self.entries)} jobs)"
        title_right = (
            f"[{mode_tag} | {cmd_tag} | sort: {sort_name} | "
            f"{self.theme_manager.header_tag}{sys_tag}{env_tag}{skipped_tag}] "
        )
        CursesRenderer.safe_addnstr(stdscr, 0, 0, title_left, max_x, theme.title)
        if len(title_left) + len(title_right) < max_x:
            CursesRenderer.safe_addnstr(
                stdscr, 0, max_x - len(title_right), title_right, len(title_right), theme.dim
            )

        table_top = 2
        footer_y = max_y - 1
        list_top = table_top + 2
        list_height = max(1, footer_y - list_top)
        self._table_list_top = list_top
        CursesRenderer.last_modal_rect = None

        if self.selected < self.offset:
            self.offset = self.selected
        elif self.selected >= self.offset + list_height:
            self.offset = self.selected - list_height + 1

        headers, rows, col_gap, widths = self._table_layout(visible, max_x)
        col_attrs = theme.cell_attrs(
            full_cron=self.full_cron, show_user=self.system_crontab
        )

        header_line = " " + CursesRenderer.format_row(
            headers, widths, ascii_mode=self.ascii_mode, gap=col_gap
        )
        sep_line = " " + (" " * col_gap).join(
            ("-" if self.ascii_mode else "─") * w for w in widths
        )
        CursesRenderer.safe_addnstr(stdscr, table_top, 0, header_line, max_x, theme.title)
        CursesRenderer.safe_addnstr(stdscr, table_top + 1, 0, sep_line, max_x, theme.dim)

        if not visible:
            CursesRenderer.safe_addnstr(
                stdscr, list_top, 1, "No matching jobs.", max_x - 2, theme.dim
            )
        else:
            for row_i in range(list_height):
                idx_item = self.offset + row_i
                if idx_item >= len(visible):
                    break
                y = list_top + row_i
                if idx_item == self.selected:
                    line_str = " " + CursesRenderer.format_row(
                        rows[idx_item], widths, ascii_mode=self.ascii_mode, gap=col_gap
                    )
                    padded = line_str.ljust(max_x)
                    CursesRenderer.safe_addnstr(stdscr, y, 0, padded, max_x, theme.selected)
                else:
                    CursesRenderer.draw_colored_row(
                        stdscr,
                        y,
                        rows[idx_item],
                        widths,
                        col_attrs,
                        max_x,
                        ascii_mode=self.ascii_mode,
                        gap=col_gap,
                    )

        self._render_footer(stdscr, footer_y, max_x, theme)
        stdscr.noutrefresh()

        if self.show_change_modal:
            CursesRenderer.draw_change_modal(
                stdscr,
                summary_lines=self.pending_change_summary,
                ascii_mode=self.ascii_mode,
                theme=theme,
            )
        elif self.show_help_modal:
            self.help_modal_offset, self.help_modal_max_scroll, self.help_modal_page = (
                CursesRenderer.draw_help_modal(
                    stdscr,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.help_modal_offset,
                    cursor_idx=self.help_modal_cursor,
                    view_mode=self.help_modal_view,
                )
            )
        elif self.show_log_modal:
            self.log_modal_offset, self.log_modal_max_scroll, self.log_modal_page = (
                CursesRenderer.draw_log_modal(
                    stdscr,
                    entries=self.log_modal_entries,
                    log_path=self.audit_logger.log_path,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.log_modal_offset,
                )
            )
        elif self.show_backup_modal:
            self.backup_modal_offset, self.backup_modal_max_scroll, self.backup_modal_page = (
                CursesRenderer.draw_backup_modal(
                    stdscr,
                    records=self.backup_records,
                    cursor_idx=self.backup_modal_cursor,
                    view_mode=self.backup_modal_view,
                    diff_lines=self.backup_diff_lines,
                    diff_title=self.backup_diff_title,
                    confirm_restore_id=self.backup_confirm_restore_id,
                    notice_msg=self.backup_notice_msg,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.backup_modal_offset,
                )
            )
        elif self.show_theme_modal:
            self.theme_modal_offset, _, self.theme_modal_page = (
                CursesRenderer.draw_theme_modal(
                    stdscr,
                    self.theme_manager.palettes,
                    cursor_idx=self.theme_modal_cursor,
                    active_idx=self._theme_orig_idx,
                    color_enabled=self.theme_manager.color_enabled,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.theme_modal_offset,
                )
            )
        elif self.show_env_modal:
            self.env_modal_offset, self.env_modal_max_scroll, self.env_modal_page = (
                CursesRenderer.draw_env_modal(
                    stdscr,
                    self.env_vars,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.env_modal_offset,
                )
            )
        elif self.show_modal and visible:
            pos_label = f"({self.selected + 1}/{len(visible)})"
            self.detail_modal_offset, self.detail_modal_max_scroll, self.detail_modal_page = (
                CursesRenderer.draw_detail_modal(
                    stdscr,
                    visible[self.selected],
                    pos_label,
                    ascii_mode=self.ascii_mode,
                    theme=theme,
                    scroll_offset=self.detail_modal_offset,
                )
            )

        self._active_modal_rect = CursesRenderer.last_modal_rect
        return list_height

    def _render_footer(
        self,
        stdscr: curses.window,
        footer_y: int,
        max_x: int,
        theme: Theme,
    ) -> None:
        usable_w = max(0, max_x - 1)
        if self.filtering:
            prompt = f" Filter: {self.filter_text}_  (Enter confirm, Esc clear)"
            CursesRenderer.safe_addnstr(stdscr, footer_y, 0, prompt, usable_w, theme.accent)
        elif self.status_msg:
            msg_attr = theme.raw if self.status_is_error else theme.accent
            CursesRenderer.safe_addnstr(
                stdscr,
                footer_y,
                0,
                TextSanitizer.truncate(f" {self.status_msg}", usable_w, ascii_mode=self.ascii_mode),
                usable_w,
                msg_attr,
            )
        else:
            filter_info = f"  [filter: {self.filter_text}]" if self.filter_text else ""
            env_hint = "  e: env" if self.env_vars else ""
            nav_keys = "Up/Dn" if self.ascii_mode else "↑↓"
            help_line = (
                f" {nav_keys}/jk: move  /: filter  s: sort  f: view  r: raw{env_hint}  "
                f"v: backups  l: log  t: themes  b: B&W  w: save  ?: help  q: quit{filter_info}"
            )
            CursesRenderer.safe_addnstr(
                stdscr,
                footer_y,
                0,
                TextSanitizer.truncate(help_line, usable_w, ascii_mode=self.ascii_mode),
                usable_w,
                theme.dim,
            )

    @classmethod
    def _read_key(cls, stdscr: curses.window) -> int | str:
        """Reads a keypress supporting both Unicode characters (get_wch) and special keys."""
        try:
            ch = stdscr.get_wch()
        except curses.error:
            return cls._KEY_TIMEOUT
        if isinstance(ch, str):
            if len(ch) == 1 and ord(ch) < 32:
                return ord(ch)
            if ch == "\x7f":
                return curses.KEY_BACKSPACE
            return ch
        return ch

    def _init_mouse(self) -> None:
        """Enables safe curses mouse click & wheel reporting when enabled."""
        if not self.mouse_enabled:
            return
        mousemask_fn = getattr(curses, "mousemask", None)
        if not callable(mousemask_fn):
            return
        mask = (
            getattr(curses, "BUTTON1_CLICKED", 0)
            | getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0)
            | getattr(curses, "BUTTON4_PRESSED", 0x10000)
            | getattr(curses, "BUTTON5_PRESSED", 0x200000)
        )
        if not mask:
            return
        try:
            mousemask_fn(mask)
            mouseinterval_fn = getattr(curses, "mouseinterval", None)
            if callable(mouseinterval_fn):
                mouseinterval_fn(200)
        except curses.error:
            pass

    def _disable_mouse(self) -> None:
        """Disables curses mouse reporting cleanly on exit for legacy SSH clients."""
        if not self.mouse_enabled:
            return
        mousemask_fn = getattr(curses, "mousemask", None)
        if not callable(mousemask_fn):
            return
        try:
            mousemask_fn(0)
        except curses.error:
            pass

    @staticmethod
    def _point_in_rect(
        mx: int, my: int, rect: tuple[int, int, int, int] | None
    ) -> bool:
        if rect is None:
            return False
        sy, sx, mh, mw = rect
        return sy <= my < sy + mh and sx <= mx < sx + mw

    def _handle_mouse(self, visible_count: int, list_height: int) -> None:
        if not self.mouse_enabled:
            return
        getmouse_fn = getattr(curses, "getmouse", None)
        if not callable(getmouse_fn):
            return
        try:
            _id, mx, my, _mz, bstate = getmouse_fn()
        except curses.error:
            return
        self._handle_mouse_event(mx, my, bstate, visible_count, list_height)

    def _handle_mouse_event(
        self,
        mx: int,
        my: int,
        bstate: int,
        visible_count: int,
        list_height: int,
    ) -> None:
        wheel_up = bool(bstate & getattr(curses, "BUTTON4_PRESSED", 0x10000))
        wheel_down = bool(bstate & getattr(curses, "BUTTON5_PRESSED", 0x200000))
        double_click = bool(bstate & getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0))
        left_click = bool(
            bstate
            & (
                getattr(curses, "BUTTON1_CLICKED", 0)
                | getattr(curses, "BUTTON1_PRESSED", 0)
            )
        ) or double_click

        if wheel_up or wheel_down:
            step = -1 if wheel_up else 1
            scroll_step = -3 if wheel_up else 3
            if self.show_help_modal:
                if self.help_modal_view == "detail":
                    self.help_modal_offset = max(
                        0, min(self.help_modal_max_scroll, self.help_modal_offset + scroll_step)
                    )
                else:
                    topic_count = len(CursesRenderer.help_topics(ascii_mode=self.ascii_mode))
                    if topic_count:
                        self.help_modal_cursor = max(
                            0, min(topic_count - 1, self.help_modal_cursor + step)
                        )
            elif self.show_log_modal:
                self.log_modal_offset = max(
                    0, min(self.log_modal_max_scroll, self.log_modal_offset + scroll_step)
                )
            elif self.show_backup_modal:
                if self.backup_modal_view == "diff":
                    self.backup_modal_offset = max(
                        0, min(self.backup_modal_max_scroll, self.backup_modal_offset + scroll_step)
                    )
                elif self.backup_records:
                    self.backup_confirm_restore_id = ""
                    self.backup_modal_cursor = max(
                        0, min(len(self.backup_records) - 1, self.backup_modal_cursor + step)
                    )
            elif self.show_theme_modal:
                pal_count = len(self.theme_manager.palettes)
                if pal_count:
                    self.theme_modal_cursor = max(
                        0, min(pal_count - 1, self.theme_modal_cursor + step)
                    )
                    self.theme_manager.color_enabled = True
                    self.theme_manager.palette_idx = self.theme_modal_cursor
            elif self.show_env_modal:
                self.env_modal_offset = max(
                    0, min(self.env_modal_max_scroll, self.env_modal_offset + scroll_step)
                )
            elif self.show_modal:
                if self.detail_modal_max_scroll > 0:
                    self.detail_modal_offset = max(
                        0, min(self.detail_modal_max_scroll, self.detail_modal_offset + scroll_step)
                    )
                elif visible_count:
                    self.selected = max(0, min(visible_count - 1, self.selected + step))
                    self.detail_modal_offset = 0
            elif visible_count:
                self.selected = max(0, min(visible_count - 1, self.selected + step))
            return

        if not left_click:
            return

        rect = self._active_modal_rect

        # Active modals: clicking outside the frame closes/cancels
        if self.show_change_modal:
            if not self._point_in_rect(mx, my, rect):
                self._handle_change_modal_key(27)
            elif double_click:
                self._handle_change_modal_key(10)
            return

        if self.show_help_modal:
            if not self._point_in_rect(mx, my, rect):
                if self.help_modal_view == "detail":
                    self.help_modal_view = "list"
                    self.help_modal_offset = self.help_modal_list_offset
                else:
                    self.show_help_modal = False
                    self.help_modal_offset = 0
                    self.help_modal_list_offset = 0
                return
            if self.help_modal_view == "list" and rect is not None:
                sy, sx, _mh, mw = rect
                if sx + 1 <= mx < sx + mw - 1:
                    row_rel = my - (sy + 2)
                    if 0 <= row_rel < self.help_modal_page:
                        clicked_idx = self.help_modal_offset + row_rel
                        topic_count = len(CursesRenderer.help_topics(ascii_mode=self.ascii_mode))
                        if 0 <= clicked_idx < topic_count:
                            if double_click or clicked_idx == self.help_modal_cursor:
                                self.help_modal_cursor = clicked_idx
                                self.help_modal_list_offset = self.help_modal_offset
                                self.help_modal_view = "detail"
                                self.help_modal_offset = 0
                            else:
                                self.help_modal_cursor = clicked_idx
            return

        if self.show_log_modal:
            if not self._point_in_rect(mx, my, rect):
                self.show_log_modal = False
                self.log_modal_offset = 0
            return

        if self.show_env_modal:
            if not self._point_in_rect(mx, my, rect):
                self.show_env_modal = False
                self.env_modal_offset = 0
            return

        if self.show_modal:
            if not self._point_in_rect(mx, my, rect):
                self.show_modal = False
                self.detail_modal_offset = 0
            return

        if self.show_theme_modal:
            if not self._point_in_rect(mx, my, rect):
                self.theme_manager.palette_idx = self._theme_orig_idx
                self.theme_manager.color_enabled = self._theme_orig_color
                self.show_theme_modal = False
                self.theme_modal_offset = 0
                return
            if rect is None:
                return
            sy, sx, _mh, mw = rect
            if sx + 1 <= mx < sx + mw - 1:
                row_rel = my - (sy + 2)
                if 0 <= row_rel < self.theme_modal_page:
                    clicked_idx = self.theme_modal_offset + row_rel
                    if 0 <= clicked_idx < len(self.theme_manager.palettes):
                        if double_click or clicked_idx == self.theme_modal_cursor:
                            self.theme_modal_cursor = clicked_idx
                            self.theme_manager.color_enabled = True
                            self.theme_manager.palette_idx = clicked_idx
                            self.show_theme_modal = False
                            self.theme_modal_offset = 0
                        else:
                            self.theme_modal_cursor = clicked_idx
                            self.theme_manager.color_enabled = True
                            self.theme_manager.palette_idx = clicked_idx
            return

        if self.show_backup_modal:
            if not self._point_in_rect(mx, my, rect):
                if self.backup_modal_view == "diff":
                    self.backup_modal_view = "list"
                    self.backup_modal_offset = 0
                else:
                    self.backup_confirm_restore_id = ""
                    self.show_backup_modal = False
                    self.backup_modal_offset = 0
                return
            if self.backup_modal_view == "list" and rect is not None:
                sy, sx, _mh, mw = rect
                if sx + 1 <= mx < sx + mw - 1:
                    row_rel = my - (sy + 2)
                    if 0 <= row_rel < self.backup_modal_page:
                        clicked_idx = self.backup_modal_offset + row_rel
                        if 0 <= clicked_idx < len(self.backup_records):
                            self.backup_confirm_restore_id = ""
                            if double_click or clicked_idx == self.backup_modal_cursor:
                                self.backup_modal_cursor = clicked_idx
                                self._handle_backup_modal_key("d")
                            else:
                                self.backup_modal_cursor = clicked_idx
            return

        # Main table row selection / double-click opens Job Details modal
        if self.filtering or not visible_count:
            return
        row_rel = my - self._table_list_top
        if 0 <= row_rel < list_height:
            clicked_idx = self.offset + row_rel
            if 0 <= clicked_idx < visible_count:
                self.selected = clicked_idx
                if double_click:
                    self.detail_modal_offset = 0
                    self.show_modal = True

    def _handle_resize_or_redraw(
        self,
        stdscr: curses.window,
        key: int | str,
        force_clear: bool = False,
    ) -> None:
        if hasattr(curses, "update_lines_cols"):
            try:
                curses.update_lines_cols()
            except curses.error:
                pass
        stdscr.clearok(True)
        if force_clear or key in (12, curses.KEY_F5):
            stdscr.clear()
            self.theme_manager.invalidate_cache()

    def _stat_source(self) -> tuple[int, int] | None:
        """Returns (st_mtime_ns, st_size) for file sources, or None."""
        if not self.source or self.source == "-":
            return None
        try:
            st = os.stat(self.source)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def check_external_change(self, force: bool = False) -> bool:
        """Checks whether the underlying crontab file or `crontab -l` changed externally."""
        if self.source == "-" or self.backup_confirm_restore_id:
            return False
        now_mono = time.monotonic()
        interval = (
            self.FILE_POLL_INTERVAL_SEC
            if self.source is not None
            else self.CRONTAB_POLL_INTERVAL_SEC
        )
        if not force and (now_mono - self._last_poll_monotonic) < interval:
            return False
        self._last_poll_monotonic = now_mono

        if self.source is not None:
            new_sig = self._stat_source()
            if new_sig is None:
                return False
            if not force and new_sig == self._source_stat_sig:
                return False
            ok, new_text, _err = CrontabLoader.read_file_optional(self.source)
            if not ok:
                return False
            self._source_stat_sig = new_sig
            src_label = self.source
        else:
            ok, new_text, _err = CrontabLoader.read_system_crontab_optional()
            if not ok:
                return False
            src_label = "crontab -l"

        normalized = "\n".join(BoundedReader.split_cron_lines(new_text))
        if normalized:
            normalized += "\n"
        new_sha = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        if new_sha == self._source_sha256 or new_sha == self._dismissed_change_sha256:
            return False
        if self.show_change_modal and new_sha == self.pending_change_sha256:
            return False

        new_lines = BoundedReader.split_cron_lines(normalized)
        new_entries = CronParser.parse_entries(new_lines, system_crontab=self.system_crontab)
        diff_lines = BackupStore.diff_texts(
            self.raw_text,
            normalized,
            from_label="loaded",
            to_label="updated",
        )
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        detected_at = datetime.datetime.now().strftime("%H:%M:%S")

        summary: list[tuple[str, str]] = [
            ("title", f"Source changed at {detected_at}: {TextSanitizer.sanitize(src_label)}"),
            (
                "normal",
                f"Jobs: {len(self.entries)} -> {len(new_entries)}   "
                f"(+{added} / -{removed} lines)",
            ),
            ("dim", ""),
            ("title", "Preview of changes:"),
        ]
        preview_rows = [
            ln
            for ln in diff_lines
            if (ln.startswith("+") and not ln.startswith("+++"))
            or (ln.startswith("-") and not ln.startswith("---"))
        ]
        if preview_rows:
            for ln in preview_rows[:5]:
                kind = "add" if ln.startswith("+") else "del"
                summary.append((kind, f"  {TextSanitizer.sanitize(ln)}"))
            if len(preview_rows) > 5:
                summary.append(("dim", f"  ... (+{len(preview_rows) - 5} more changed lines)"))
        else:
            summary.append(("dim", "  (whitespace or metadata update)"))

        self.pending_change_text = normalized
        self.pending_change_sha256 = new_sha
        self.pending_change_summary = summary
        self.show_change_modal = True
        return True

    def _handle_change_modal_key(self, key: int | str) -> None:
        if key in (10, 13, curses.KEY_ENTER, " ", "r", "R"):
            new_text = self.pending_change_text
            self.show_change_modal = False
            self.pending_change_text = ""
            self.pending_change_sha256 = ""
            self.pending_change_summary = []
            self._reload_from_text(new_text)
            if self.audit_logger.verbose:
                self.audit_logger.log(
                    action="reload",
                    target=self.source or "crontab -l",
                    result="ok",
                    details=f"mode=tui jobs={len(self.entries)}",
                )
            self.status_msg = f"Reloaded updated crontab ({len(self.entries)} jobs)."
            self.status_is_error = False
        elif key in (27, "i", "I", "q", "Q"):
            self._dismissed_change_sha256 = self.pending_change_sha256
            self.show_change_modal = False
            self.pending_change_text = ""
            self.pending_change_sha256 = ""
            self.pending_change_summary = []
            self.status_msg = "External change ignored."
            self.status_is_error = False

    def _reload_from_text(self, raw_text: str) -> None:
        """Reloads parsed entries/env/skipped state after a live restore or external update."""
        self.raw_text = raw_text
        self._source_sha256 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        self._source_stat_sig = self._stat_source()
        self._dismissed_change_sha256 = ""
        lines = BoundedReader.split_cron_lines(raw_text)
        self.env_vars = CronParser.parse_env_vars(lines)
        self.has_sensitive_env = any(CronParser.is_sensitive_env(v) for v in self.env_vars)
        self.entries = CronParser.parse_entries(lines, system_crontab=self.system_crontab)
        self.skipped_lines = CronParser.parse_skipped_lines(
            lines, system_crontab=self.system_crontab
        )
        self.selected = 0
        self.offset = 0
        self._visible_cache_key = None
        self._layout_cache_key = None

    def _current_raw_text(self) -> str:
        """Refreshes live `crontab -l` when inspecting live production crontab."""
        if self.source is None and not self.system_crontab:
            ok_live, live_text, _live_err = CrontabLoader.read_system_crontab_optional()
            if ok_live:
                if live_text != self.raw_text:
                    self._reload_from_text(live_text)
                return live_text
        return self.raw_text

    def _create_tui_backup(self, message: str = "") -> tuple[bool, str]:
        source_label = "stdin" if self.source == "-" else (self.source or "crontab -l")
        current_text = self._current_raw_text()
        try:
            rec, created, msg = BackupStore.create_snapshot(
                backup_dir=self.backup_dir,
                raw_text=current_text,
                source_label=source_label,
                message=message,
                keep=self.backup_keep,
                system_crontab=self.system_crontab,
            )
            self.audit_logger.log(
                action="backup",
                target=rec.snapshot_id,
                result="created" if created else "unchanged",
                details=(
                    f"mode=tui source={source_label} jobs={rec.job_count} "
                    f"sha256={rec.sha256[:12]} msg={message or '-'}"
                ),
            )
            return True, msg
        except OSError as exc:
            self.audit_logger.log(
                action="backup",
                target=source_label,
                result="error",
                details=f"mode=tui err={exc}",
            )
            return False, f"Error creating backup: {exc}"

    def _open_log_modal(self) -> None:
        try:
            self.log_modal_entries = AuditLogger.read_entries(
                self.audit_logger.log_path, tail=200
            )
        except (OSError, ValueError) as exc:
            self.log_modal_entries = [f"Error reading audit log: {exc}"]
        self.log_modal_offset = 0
        self.show_log_modal = True

    def _handle_log_modal_key(self, key: int | str) -> None:
        if key in (27, 10, 13, curses.KEY_ENTER, " ", "l", "L", "q", "Q"):
            self.show_log_modal = False
            self.log_modal_offset = 0
        elif key in ("r", "R"):
            self._open_log_modal()
        elif key in (curses.KEY_DOWN, "j"):
            self.log_modal_offset = min(self.log_modal_max_scroll, self.log_modal_offset + 1)
        elif key in (curses.KEY_UP, "k"):
            self.log_modal_offset = max(0, self.log_modal_offset - 1)
        elif key == curses.KEY_NPAGE:
            self.log_modal_offset = min(
                self.log_modal_max_scroll, self.log_modal_offset + self.log_modal_page
            )
        elif key == curses.KEY_PPAGE:
            self.log_modal_offset = max(0, self.log_modal_offset - self.log_modal_page)
        elif key == "g":
            self.log_modal_offset = 0
        elif key == "G":
            self.log_modal_offset = self.log_modal_max_scroll

    def _open_backup_modal(self) -> None:
        self.backup_records = BackupStore.list_snapshots(self.backup_dir)
        self.audit_logger.log(
            action="list_backups",
            target=self.backup_dir,
            result="ok",
            details=f"mode=tui count={len(self.backup_records)}",
        )
        self.backup_modal_cursor = 0
        self.backup_modal_offset = 0
        self.backup_modal_view = "list"
        self.backup_diff_lines = []
        self.backup_diff_title = ""
        self.backup_confirm_restore_id = ""
        self.backup_notice_msg = ""
        self.show_backup_modal = True

    def _handle_backup_modal_key(self, key: int | str) -> None:
        if self.backup_modal_view == "diff":
            if key in (27, "q", "Q", "d", "D", curses.KEY_BACKSPACE, 127, 8):
                self.backup_modal_view = "list"
                self.backup_modal_offset = 0
            elif key in (curses.KEY_DOWN, "j"):
                self.backup_modal_offset = min(
                    self.backup_modal_max_scroll, self.backup_modal_offset + 1
                )
            elif key in (curses.KEY_UP, "k"):
                self.backup_modal_offset = max(0, self.backup_modal_offset - 1)
            elif key == curses.KEY_NPAGE:
                self.backup_modal_offset = min(
                    self.backup_modal_max_scroll,
                    self.backup_modal_offset + self.backup_modal_page,
                )
            elif key == curses.KEY_PPAGE:
                self.backup_modal_offset = max(
                    0, self.backup_modal_offset - self.backup_modal_page
                )
            elif key == "g":
                self.backup_modal_offset = 0
            elif key == "G":
                self.backup_modal_offset = self.backup_modal_max_scroll
            return

        # Double-confirmation state for restore
        if self.backup_confirm_restore_id:
            target_id = self.backup_confirm_restore_id
            self.backup_confirm_restore_id = ""
            if key == "Y":
                ok_live, live_text, _live_err = CrontabLoader.read_system_crontab_optional()
                current_for_backup = live_text if ok_live else self.raw_text
                ok, msg, _diff, pre_id = BackupStore.restore_snapshot(
                    backup_dir=self.backup_dir,
                    snapshot_id=target_id,
                    current_raw_text=current_for_backup,
                    keep=self.backup_keep,
                    dry_run=False,
                )
                if ok:
                    restored_sha = "-"
                    try:
                        rec_loaded, restored_text = BackupStore.load_snapshot(
                            self.backup_dir, target_id
                        )
                        restored_sha = rec_loaded.sha256[:12]
                        self._reload_from_text(restored_text)
                    except (OSError, ValueError):
                        pass
                    self.audit_logger.log(
                        action="restore",
                        target=target_id,
                        result="ok",
                        details=f"mode=tui pre_backup={pre_id or '-'} sha256={restored_sha}",
                    )
                    self.show_backup_modal = False
                    self.status_msg = msg
                    self.status_is_error = False
                else:
                    self.audit_logger.log(
                        action="restore",
                        target=target_id,
                        result="error",
                        details=f"mode=tui pre_backup={pre_id or '-'} msg={msg}",
                    )
                    self.backup_notice_msg = msg
            else:
                self.audit_logger.log(
                    action="restore",
                    target=target_id,
                    result="cancelled",
                    details="mode=tui user declined confirmation",
                )
                self.backup_notice_msg = "Restore cancelled."
            return

        self.backup_notice_msg = ""
        count = len(self.backup_records)

        if key in (27, "q", "Q", "v", "V"):
            self.show_backup_modal = False
            self.backup_modal_offset = 0
        elif key in ("n", "N"):
            ok, msg = self._create_tui_backup(message="manual TUI snapshot")
            self.backup_records = BackupStore.list_snapshots(self.backup_dir)
            self.backup_modal_cursor = 0
            self.backup_modal_offset = 0
            self.backup_notice_msg = msg if ok else f"Error: {msg}"
        elif key in (curses.KEY_DOWN, "j"):
            if count and self.backup_modal_cursor < count - 1:
                self.backup_modal_cursor += 1
        elif key in (curses.KEY_UP, "k"):
            if self.backup_modal_cursor > 0:
                self.backup_modal_cursor -= 1
        elif key == curses.KEY_NPAGE:
            if count:
                self.backup_modal_cursor = min(
                    count - 1, self.backup_modal_cursor + self.backup_modal_page
                )
        elif key == curses.KEY_PPAGE:
            self.backup_modal_cursor = max(
                0, self.backup_modal_cursor - self.backup_modal_page
            )
        elif key == "g":
            self.backup_modal_cursor = 0
        elif key == "G":
            if count:
                self.backup_modal_cursor = count - 1
        elif key in (10, 13, curses.KEY_ENTER, " ", "d", "D"):
            if count:
                rec = self.backup_records[self.backup_modal_cursor]
                try:
                    _loaded_rec, snap_text = BackupStore.load_snapshot(
                        self.backup_dir, rec.snapshot_id
                    )
                    self.backup_diff_lines = BackupStore.diff_texts(
                        snap_text,
                        self._current_raw_text(),
                        from_label=f"backup:{rec.snapshot_id}",
                        to_label="current crontab",
                    )
                    self.audit_logger.log(
                        action="diff",
                        target=rec.snapshot_id,
                        result="ok",
                        details=f"mode=tui lines={len(self.backup_diff_lines)}",
                    )
                    self.backup_diff_title = f"{rec.snapshot_id} -> current"
                    self.backup_modal_view = "diff"
                    self.backup_modal_offset = 0
                except (OSError, ValueError) as exc:
                    self.audit_logger.log(
                        action="diff",
                        target=rec.snapshot_id,
                        result="error",
                        details=f"mode=tui err={exc}",
                    )
                    self.backup_notice_msg = f"Error: {exc}"
        elif key == "R":
            if not count:
                return
            if self.source is not None or self.system_crontab:
                self.backup_notice_msg = (
                    "Restore is only available when viewing live 'crontab -l'."
                )
                return
            rec = self.backup_records[self.backup_modal_cursor]
            self.backup_confirm_restore_id = rec.snapshot_id

    def _handle_help_modal_key(self, key: int | str) -> None:
        if self.help_modal_view == "detail":
            if key in ("?", "h", "H"):
                self.show_help_modal = False
                self.help_modal_view = "list"
                self.help_modal_offset = 0
                self.help_modal_list_offset = 0
            elif key in (27, 10, 13, curses.KEY_ENTER, " ", curses.KEY_BACKSPACE, 127, 8, "q", "Q"):
                self.help_modal_view = "list"
                self.help_modal_offset = self.help_modal_list_offset
            elif key in (curses.KEY_DOWN, "j"):
                self.help_modal_offset = min(
                    self.help_modal_max_scroll, self.help_modal_offset + 1
                )
            elif key in (curses.KEY_UP, "k"):
                self.help_modal_offset = max(0, self.help_modal_offset - 1)
            elif key == curses.KEY_NPAGE:
                self.help_modal_offset = min(
                    self.help_modal_max_scroll, self.help_modal_offset + self.help_modal_page
                )
            elif key == curses.KEY_PPAGE:
                self.help_modal_offset = max(0, self.help_modal_offset - self.help_modal_page)
            elif key == "g":
                self.help_modal_offset = 0
            elif key == "G":
                self.help_modal_offset = self.help_modal_max_scroll
            return

        topic_count = len(CursesRenderer.help_topics(ascii_mode=self.ascii_mode))
        if key in (27, "?", "h", "H", "q", "Q"):
            self.show_help_modal = False
            self.help_modal_offset = 0
            self.help_modal_list_offset = 0
        elif key in (10, 13, curses.KEY_ENTER, " "):
            if topic_count:
                self.help_modal_list_offset = self.help_modal_offset
                self.help_modal_view = "detail"
                self.help_modal_offset = 0
        elif key in (curses.KEY_DOWN, "j"):
            if topic_count and self.help_modal_cursor < topic_count - 1:
                self.help_modal_cursor += 1
        elif key in (curses.KEY_UP, "k"):
            if self.help_modal_cursor > 0:
                self.help_modal_cursor -= 1
        elif key == curses.KEY_NPAGE:
            if topic_count:
                self.help_modal_cursor = min(
                    topic_count - 1, self.help_modal_cursor + self.help_modal_page
                )
        elif key == curses.KEY_PPAGE:
            self.help_modal_cursor = max(0, self.help_modal_cursor - self.help_modal_page)
        elif key == "g":
            self.help_modal_cursor = 0
        elif key == "G":
            if topic_count:
                self.help_modal_cursor = topic_count - 1

    def _handle_theme_modal_key(self, key: int | str) -> None:
        count = len(self.theme_manager.palettes)
        if not count:
            self.show_theme_modal = False
            return
        if key in (27, "q", "Q", "t", "T"):
            self.theme_manager.palette_idx = self._theme_orig_idx
            self.theme_manager.color_enabled = self._theme_orig_color
            self.show_theme_modal = False
            self.theme_modal_offset = 0
        elif key in (10, 13, curses.KEY_ENTER, " "):
            self.theme_manager.palette_idx = self.theme_modal_cursor
            self.show_theme_modal = False
            self.theme_modal_offset = 0
        elif key in (curses.KEY_DOWN, "j"):
            if self.theme_modal_cursor < count - 1:
                self.theme_modal_cursor += 1
                self.theme_manager.color_enabled = True
                self.theme_manager.palette_idx = self.theme_modal_cursor
        elif key in (curses.KEY_UP, "k"):
            if self.theme_modal_cursor > 0:
                self.theme_modal_cursor -= 1
                self.theme_manager.color_enabled = True
                self.theme_manager.palette_idx = self.theme_modal_cursor
        elif key == curses.KEY_NPAGE:
            self.theme_modal_cursor = min(count - 1, self.theme_modal_cursor + self.theme_modal_page)
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = self.theme_modal_cursor
        elif key == curses.KEY_PPAGE:
            self.theme_modal_cursor = max(0, self.theme_modal_cursor - self.theme_modal_page)
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = self.theme_modal_cursor
        elif key == "g":
            self.theme_modal_cursor = 0
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = 0
        elif key == "G":
            self.theme_modal_cursor = count - 1
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = count - 1
        elif key in ("b", "B"):
            self.theme_manager.toggle_color()

    def _handle_env_modal_key(self, key: int | str) -> None:
        if key in (27, 10, 13, curses.KEY_ENTER, " ", "e", "E", "q", "Q"):
            self.show_env_modal = False
            self.env_modal_offset = 0
        elif key in (curses.KEY_DOWN, "j"):
            self.env_modal_offset = min(self.env_modal_max_scroll, self.env_modal_offset + 1)
        elif key in (curses.KEY_UP, "k"):
            self.env_modal_offset = max(0, self.env_modal_offset - 1)
        elif key == curses.KEY_NPAGE:
            self.env_modal_offset = min(
                self.env_modal_max_scroll, self.env_modal_offset + self.env_modal_page
            )
        elif key == curses.KEY_PPAGE:
            self.env_modal_offset = max(0, self.env_modal_offset - self.env_modal_page)
        elif key == "g":
            self.env_modal_offset = 0
        elif key == "G":
            self.env_modal_offset = self.env_modal_max_scroll

    def _handle_detail_modal_key(self, key: int | str, visible_count: int) -> None:
        if key in (27, 10, 13, curses.KEY_ENTER, " ", "q", "Q"):
            self.show_modal = False
            self.detail_modal_offset = 0
        elif key in (curses.KEY_DOWN, "j"):
            if visible_count and self.selected < visible_count - 1:
                self.selected += 1
                self.detail_modal_offset = 0
        elif key in (curses.KEY_UP, "k"):
            if self.selected > 0:
                self.selected -= 1
                self.detail_modal_offset = 0
        elif key == curses.KEY_NPAGE:
            self.detail_modal_offset = min(
                self.detail_modal_max_scroll, self.detail_modal_offset + self.detail_modal_page
            )
        elif key == curses.KEY_PPAGE:
            self.detail_modal_offset = max(0, self.detail_modal_offset - self.detail_modal_page)
        elif key == "g":
            self.detail_modal_offset = 0
        elif key == "G":
            self.detail_modal_offset = self.detail_modal_max_scroll
        elif key in ("b", "B"):
            self.theme_manager.toggle_color()
        elif key == "c":
            self.theme_manager.cycle_palette(1)
        elif key == "C":
            self.theme_manager.cycle_palette(-1)

    def _handle_filter_key(self, key: int | str) -> None:
        if key == 27:
            self.filter_text = ""
            self.filtering = False
            self.selected = 0
            self.offset = 0
        elif key in (10, 13, curses.KEY_ENTER):
            self.filtering = False
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            self.filter_text = self.filter_text[:-1]
            self.selected = 0
            self.offset = 0
        elif isinstance(key, str) and key.isprintable():
            if len(self.filter_text) < self.MAX_FILTER_LEN:
                self.filter_text += key
                self.selected = 0
                self.offset = 0
        elif isinstance(key, int) and 32 <= key <= 126:
            if len(self.filter_text) < self.MAX_FILTER_LEN:
                self.filter_text += chr(key)
                self.selected = 0
                self.offset = 0

    def _handle_main_key(self, key: int | str, visible_count: int, list_height: int) -> bool:
        if key in ("q", "Q"):
            return False
        if key in (curses.KEY_DOWN, "j"):
            if visible_count and self.selected < visible_count - 1:
                self.selected += 1
        elif key in (curses.KEY_UP, "k"):
            if self.selected > 0:
                self.selected -= 1
        elif key == curses.KEY_NPAGE:
            if visible_count:
                self.selected = min(visible_count - 1, self.selected + list_height)
        elif key == curses.KEY_PPAGE:
            self.selected = max(0, self.selected - list_height)
        elif key == "g":
            self.selected = 0
        elif key == "G":
            if visible_count:
                self.selected = visible_count - 1
        elif key == "/":
            self.filtering = True
        elif key == "f":
            self.full_cron = not self.full_cron
            if self.audit_logger.verbose:
                self.audit_logger.log(
                    "view_toggle",
                    target="5-fields" if self.full_cron else "compact",
                    details="mode=tui",
                )
        elif key == "r":
            self.raw_mode = not self.raw_mode
            if self.audit_logger.verbose:
                self.audit_logger.log(
                    "raw_toggle",
                    target="raw" if self.raw_mode else "clean",
                    details="mode=tui",
                )
        elif key in ("e", "E"):
            self.env_modal_offset = 0
            self.show_env_modal = True
        elif key in ("l", "L"):
            self._open_log_modal()
        elif key in ("t", "T"):
            self._theme_orig_idx = self.theme_manager.palette_idx
            self._theme_orig_color = self.theme_manager.color_enabled
            self.theme_modal_cursor = self.theme_manager.palette_idx
            self.theme_modal_offset = 0
            self.show_theme_modal = True
        elif key in ("?", "h", "H"):
            self.help_modal_cursor = 0
            self.help_modal_view = "list"
            self.help_modal_list_offset = 0
            self.help_modal_offset = 0
            self.show_help_modal = True
        elif key in ("b", "B"):
            self.theme_manager.toggle_color()
        elif key == "c":
            self.theme_manager.cycle_palette(1)
        elif key == "C":
            self.theme_manager.cycle_palette(-1)
        elif key == "s":
            self.sort_idx = (self.sort_idx + 1) % len(self.SORT_MODES)
            self.selected = 0
            self.offset = 0
        elif key == "S":
            ok, msg = self._create_tui_backup(message="quick TUI snapshot")
            self.status_msg = msg
            self.status_is_error = not ok
        elif key in ("v", "V"):
            self._open_backup_modal()
        elif key in ("w", "W"):
            self._save_preferences()
        elif key in (10, 13, curses.KEY_ENTER, " "):
            if visible_count:
                self.detail_modal_offset = 0
                self.show_modal = True
        return True

    def _save_preferences(self) -> None:
        if not self.config_path:
            return
        cfg = AppConfig(
            theme=self.theme_manager.current_palette.name,
            color=self.theme_manager.color_enabled,
            borders=self.borders_setting,
            full_cron=self.full_cron,
            raw=self.raw_mode,
            sort=self.SORT_MODES[self.sort_idx],
            mouse=self.mouse_enabled,
            config_path=self.config_path,
            backup_dir=self._persisted_backup_dir,
            backup_keep=self._persisted_backup_keep,
            audit_log_file=self._persisted_audit_log_file,
            audit_enabled=self._persisted_audit_enabled,
            audit_max_bytes=self._persisted_audit_max_bytes,
            audit_verbose=self._persisted_audit_verbose,
        )
        ok, msg = ConfigStore.save(cfg)
        self.audit_logger.log(
            action="save_config",
            target=self.config_path,
            result="ok" if ok else "error",
            details=f"theme={cfg.theme} sort={cfg.sort}",
        )
        self.status_msg = msg
        self.status_is_error = not ok


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def format_json_export(
    entries: list[CronEntry],
    env_vars: list[str],
    skipped_lines: list[tuple[int, str]],
    source_label: str,
    system_crontab: bool,
    sort_mode: str,
    now: datetime.datetime | None = None,
) -> str:
    """Serializes parsed crontab data into structured JSON for non-interactive pipelines."""
    ordered = CronEntry.sort_entries(entries, sort_mode)
    ref_now = now if now is not None else datetime.datetime.now()
    payload = {
        "version": __version__,
        "source": source_label,
        "system_crontab": system_crontab,
        "env_vars": [
            {"raw": item, "sensitive": CronParser.is_sensitive_env(item)}
            for item in env_vars
        ],
        "skipped_lines": [
            {"line": lineno, "text": text} for lineno, text in skipped_lines
        ],
        "jobs": [entry.to_dict(now=ref_now) for entry in ordered],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _cli_show_log(args: argparse.Namespace, audit_logger: AuditLogger) -> None:
    try:
        log_entries = AuditLogger.read_entries(audit_logger.log_path, tail=args.tail)
    except (OSError, ValueError) as exc:
        TextSanitizer.stderr(f"Error reading audit log: {exc}")
        sys.exit(1)
    if args.json:
        print(
            json.dumps(
                {
                    "version": __version__,
                    "log_file": audit_logger.log_path,
                    "entries": [AuditLogger.parse_entry(ln) for ln in log_entries],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    elif log_entries:
        print("\n".join(log_entries))
    else:
        print(f"No audit log entries found in {TextSanitizer.sanitize(audit_logger.log_path)}.")


def _cli_list_backups(
    args: argparse.Namespace,
    effective_backup_dir: str,
    audit_logger: AuditLogger,
) -> None:
    records = BackupStore.list_snapshots(effective_backup_dir)
    audit_logger.log(
        action="list_backups",
        target=effective_backup_dir,
        result="ok",
        details=f"mode=cli count={len(records)}",
    )
    if args.json:
        print(
            json.dumps(
                {
                    "version": __version__,
                    "backup_dir": effective_backup_dir,
                    "backups": [r.to_dict() for r in records],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(BackupStore.format_list_table(records, effective_backup_dir))


def _cli_backup(
    args: argparse.Namespace,
    effective_backup_dir: str,
    effective_backup_keep: int,
    audit_logger: AuditLogger,
) -> None:
    lines = CrontabLoader.load_lines(args.source, require_tty=False)
    raw_text = ("\n".join(lines) + "\n") if lines else ""
    source_label = "stdin" if args.source == "-" else (args.source or "crontab -l")
    try:
        rec, created, msg = BackupStore.create_snapshot(
            backup_dir=effective_backup_dir,
            raw_text=raw_text,
            source_label=source_label,
            message=args.message,
            keep=effective_backup_keep,
            force=args.force,
            system_crontab=args.system,
        )
    except OSError as exc:
        audit_logger.log(
            action="backup",
            target=source_label,
            result="error",
            details=f"mode=cli err={exc}",
        )
        TextSanitizer.stderr(f"Error creating backup: {exc}")
        sys.exit(1)
    audit_logger.log(
        action="backup",
        target=rec.snapshot_id,
        result="created" if created else "unchanged",
        details=(
            f"mode=cli source={source_label} jobs={rec.job_count} "
            f"sha256={rec.sha256[:12]} msg={args.message or '-'}"
        ),
    )
    if args.json:
        print(
            json.dumps(
                {"created": created, "message": msg, "backup": rec.to_dict()},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(
            f"{TextSanitizer.sanitize(msg)}  "
            f"(jobs: {rec.job_count}, sha256: {rec.sha256[:12]})"
        )


def _cli_diff(
    args: argparse.Namespace,
    effective_backup_dir: str,
    audit_logger: AuditLogger,
) -> None:
    if len(args.diff) > 2:
        TextSanitizer.stderr("Error: --diff accepts 1 or 2 backup IDs.")
        sys.exit(1)
    try:
        rec1, text1 = BackupStore.load_snapshot(effective_backup_dir, args.diff[0])
        if len(args.diff) == 2:
            rec2, text2 = BackupStore.load_snapshot(effective_backup_dir, args.diff[1])
            diff_lines = BackupStore.diff_texts(
                text1,
                text2,
                from_label=f"backup:{rec1.snapshot_id}",
                to_label=f"backup:{rec2.snapshot_id}",
            )
            diff_target = f"{rec1.snapshot_id}..{rec2.snapshot_id}"
        else:
            if args.source:
                live_lines = CrontabLoader.load_lines(args.source, require_tty=False)
                live_text = ("\n".join(live_lines) + "\n") if live_lines else ""
                to_lbl = args.source
            else:
                ok_live, live_text, live_err = CrontabLoader.read_system_crontab_optional()
                if not ok_live:
                    audit_logger.log(
                        action="diff",
                        target=rec1.snapshot_id,
                        result="error",
                        details=f"mode=cli err={live_err}",
                    )
                    TextSanitizer.stderr(f"Error reading crontab -l: {live_err}")
                    sys.exit(1)
                to_lbl = "current crontab"
            diff_lines = BackupStore.diff_texts(
                text1,
                live_text,
                from_label=f"backup:{rec1.snapshot_id}",
                to_label=to_lbl,
            )
            diff_target = f"{rec1.snapshot_id}..{to_lbl}"
    except (OSError, ValueError) as exc:
        audit_logger.log(
            action="diff",
            target=args.diff[0],
            result="error",
            details=f"mode=cli err={exc}",
        )
        TextSanitizer.stderr(f"Error: {exc}")
        sys.exit(1)
    audit_logger.log(
        action="diff",
        target=diff_target,
        result="ok",
        details=f"mode=cli lines={len(diff_lines)}",
    )
    if diff_lines:
        print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
    else:
        print("No differences.")


def _cli_restore(
    args: argparse.Namespace,
    effective_backup_dir: str,
    effective_backup_keep: int,
    audit_logger: AuditLogger,
) -> None:
    if args.system:
        TextSanitizer.stderr(
            "Error: --restore only applies to user crontabs (not --system /etc/crontab)."
        )
        sys.exit(1)
    ok_live, current_text, live_err = CrontabLoader.read_system_crontab_optional()
    if not ok_live:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli err={live_err}",
        )
        TextSanitizer.stderr(f"Error reading crontab -l: {live_err}")
        sys.exit(1)

    if args.dry_run:
        ok, msg, diff_lines, _pre = BackupStore.restore_snapshot(
            backup_dir=effective_backup_dir,
            snapshot_id=args.restore,
            current_raw_text=current_text,
            keep=effective_backup_keep,
            dry_run=True,
        )
        audit_logger.log(
            action="restore_dry_run",
            target=args.restore,
            result="ok" if ok else "error",
            details=f"mode=cli diff_lines={len(diff_lines)} msg={msg}",
        )
        if not ok:
            TextSanitizer.stderr(msg)
            sys.exit(1)
        if diff_lines:
            print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
        else:
            print("No differences.")
        print(TextSanitizer.sanitize(msg))
        return

    try:
        preview_rec, preview_text = BackupStore.load_snapshot(
            effective_backup_dir, args.restore
        )
    except (OSError, ValueError) as exc:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli msg={exc}",
        )
        TextSanitizer.stderr(f"Error: {exc}")
        sys.exit(1)

    ok_prev, prev_msg, diff_lines, _ = BackupStore.restore_snapshot(
        backup_dir=effective_backup_dir,
        snapshot_id=args.restore,
        current_raw_text=current_text,
        keep=effective_backup_keep,
        dry_run=True,
        expected_sha256=preview_rec.sha256,
    )
    if not ok_prev:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli msg={prev_msg}",
        )
        TextSanitizer.stderr(prev_msg)
        sys.exit(1)
    if diff_lines:
        print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
    else:
        print("No differences between current crontab and target snapshot.")
    if not preview_text.strip():
        print(
            f"WARNING: Target snapshot '{preview_rec.snapshot_id}' is EMPTY (0 jobs) "
            f"— restoring it will clear your active crontab."
        )

    live_text_for_apply = current_text
    if not args.yes:
        if not sys.stdin.isatty():
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details="mode=cli non-interactive stdin without --yes",
            )
            TextSanitizer.stderr(
                "Error: --restore requires interactive confirmation (or pass --yes)."
            )
            sys.exit(1)
        try:
            answer = input(
                f"Restore crontab from '{args.restore}'? Type 'yes' to confirm: "
            ).strip()
        except EOFError:
            answer = ""
        if answer != "yes":
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="cancelled",
                details="mode=cli user declined confirmation",
            )
            print("Restore cancelled.")
            return
        ok_recheck, latest_live, recheck_err = CrontabLoader.read_system_crontab_optional()
        if not ok_recheck:
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details=f"mode=cli recheck_err={recheck_err}",
            )
            TextSanitizer.stderr(f"Error re-reading crontab -l: {recheck_err}")
            sys.exit(1)
        if latest_live != current_text:
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details="mode=cli live crontab changed during confirmation",
            )
            TextSanitizer.stderr(
                "Restore aborted: live crontab changed during confirmation. "
                "Re-run --restore to review the updated diff."
            )
            sys.exit(1)
        live_text_for_apply = latest_live

    ok, msg, _diff, pre_id = BackupStore.restore_snapshot(
        backup_dir=effective_backup_dir,
        snapshot_id=args.restore,
        current_raw_text=live_text_for_apply,
        keep=effective_backup_keep,
        dry_run=False,
        expected_sha256=preview_rec.sha256,
    )
    audit_logger.log(
        action="restore",
        target=args.restore,
        result="ok" if ok else "error",
        details=f"mode=cli pre_backup={pre_id or '-'} msg={msg}",
    )
    if not ok:
        TextSanitizer.stderr(msg)
        sys.exit(1)
    print(TextSanitizer.sanitize(msg))


def main() -> None:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    parser = argparse.ArgumentParser(description="Minimal curses TUI viewer for crontab.")
    parser.add_argument(
        "source", nargs="?", help="Crontab file path or '-' for stdin (default: crontab -l)"
    )
    parser.add_argument(
        "--config",
        help="Path to INI configuration file (default: ~/.config/cronlens/config.ini)",
    )
    parser.add_argument(
        "--theme", help="Initial color theme name (e.g. Classic, Nord, Dracula)"
    )
    parser.add_argument(
        "--list-themes",
        action="store_true",
        help="List all built-in color themes with ANSI color preview and exit",
    )

    raw_group = parser.add_mutually_exclusive_group()
    raw_group.add_argument(
        "--raw",
        dest="raw",
        action="store_true",
        default=None,
        help="Do not strip .bash_profile and redirects",
    )
    raw_group.add_argument(
        "--clean",
        dest="raw",
        action="store_false",
        help="Force cleaned command view (overrides raw = true in config.ini)",
    )

    view_group = parser.add_mutually_exclusive_group()
    view_group.add_argument(
        "--full-cron",
        dest="full_cron",
        action="store_true",
        default=None,
        help="Show the 5 cron schedule fields separately",
    )
    view_group.add_argument(
        "--compact",
        dest="full_cron",
        action="store_false",
        help="Force compact table view (overrides view = full in config.ini)",
    )

    borders_group = parser.add_mutually_exclusive_group()
    borders_group.add_argument(
        "--ascii",
        dest="borders",
        action="store_const",
        const="ascii",
        default=None,
        help="Use ASCII borders (+-|) instead of Unicode",
    )
    borders_group.add_argument(
        "--unicode",
        dest="borders",
        action="store_const",
        const="unicode",
        help="Force Unicode borders (overrides borders = ascii in config.ini)",
    )

    color_group = parser.add_mutually_exclusive_group()
    color_group.add_argument(
        "--no-color",
        dest="color",
        action="store_false",
        default=None,
        help="Start in Black & White mode (or disable ANSI preview in --list-themes)",
    )
    color_group.add_argument(
        "--color",
        dest="color",
        action="store_true",
        help="Force color mode on (overrides color = false in config.ini)",
    )

    parser.add_argument(
        "--sort",
        choices=("original", "time", "directory", "dir"),
        default=None,
        help="Initial sort order (overrides sort in config.ini)",
    )
    mouse_group = parser.add_mutually_exclusive_group()
    mouse_group.add_argument(
        "--no-mouse",
        dest="mouse",
        action="store_false",
        default=None,
        help="Disable TUI mouse click/wheel capture (keeps native terminal text selection)",
    )
    mouse_group.add_argument(
        "--mouse",
        dest="mouse",
        action="store_true",
        help="Force TUI mouse support on (overrides mouse = false in config.ini)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Export parsed crontab jobs and environment variables as JSON (no TTY required)",
    )
    parser.add_argument(
        "--system",
        action="store_true",
        help="Parse 6-field system crontabs (/etc/crontab, /etc/cron.d/*) with a USER column",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Create an immutable local snapshot of the crontab (no Git required) and exit",
    )
    parser.add_argument(
        "-m",
        "--message",
        default="",
        help="Optional note attached to a snapshot created with --backup",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force creating a new backup snapshot even if content is unchanged",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Directory for crontab backups (default: ~/.local/state/cronlens/backups)",
    )
    parser.add_argument(
        "--backup-keep",
        type=int,
        default=None,
        help="Maximum number of backup snapshots to retain (0 = unlimited, default: 50)",
    )
    parser.add_argument(
        "--list-backups",
        action="store_true",
        help="List saved crontab backup snapshots and exit (supports --json)",
    )
    parser.add_argument(
        "--diff",
        nargs="+",
        metavar="ID",
        help="Show unified diff for a backup ID vs live crontab (or between two backup IDs)",
    )
    parser.add_argument(
        "--restore",
        metavar="ID",
        help="Restore live crontab from a verified backup snapshot (creates pre-restore backup)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview --restore verification and diff without modifying crontab",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt for --restore",
    )
    parser.add_argument(
        "--log",
        "--show-log",
        dest="show_log",
        action="store_true",
        help="Show recent audit log entries and exit (supports --tail and --json)",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=50,
        help="Number of recent audit log lines to show with --log (0 = all, default: 50)",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="Override audit log path (default: ~/.local/state/cronlens/audit.log)",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable audit logging for this run",
    )
    parser.add_argument(
        "-v",
        "-V",
        "--version",
        action="version",
        version=f"cronlens {__version__}",
    )

    args = parser.parse_args()

    if args.backup_keep is not None and args.backup_keep < 0:
        parser.error("--backup-keep must be >= 0 (use 0 for unlimited).")
    if args.tail < 0:
        parser.error("--tail must be >= 0 (use 0 for all entries).")

    active_actions = [
        name
        for name, enabled in (
            ("--log/--show-log", args.show_log),
            ("--list-themes", args.list_themes),
            ("--list-backups", args.list_backups),
            ("--backup", args.backup),
            ("--diff", bool(args.diff)),
            ("--restore", bool(args.restore)),
        )
        if enabled
    ]
    if len(active_actions) > 1:
        parser.error(f"conflicting action flags: {', '.join(active_actions)}")

    cfg = ConfigStore.load(args.config)

    effective_backup_dir = BackupStore.resolve_dir(
        args.backup_dir if args.backup_dir is not None else cfg.backup_dir
    )
    effective_backup_keep = (
        args.backup_keep if args.backup_keep is not None else cfg.backup_keep
    )
    audit_logger = AuditLogger(
        log_path=args.log_file if args.log_file is not None else cfg.audit_log_file,
        enabled=(False if args.no_log else cfg.audit_enabled),
        max_bytes=cfg.audit_max_bytes,
        verbose=cfg.audit_verbose,
    )

    if args.show_log:
        _cli_show_log(args, audit_logger)
        return

    if args.list_themes:
        active_theme = args.theme if args.theme else cfg.theme
        no_color_env = bool(os.environ.get("NO_COLOR", ""))
        if args.color is True:
            use_ansi = True
        elif args.color is False or no_color_env:
            use_ansi = False
        else:
            use_ansi = cfg.color and sys.stdout.isatty()
        print(ThemeManager.format_theme_list(active_theme=active_theme, use_ansi=use_ansi))
        return

    if args.list_backups:
        _cli_list_backups(args, effective_backup_dir, audit_logger)
        return

    if args.backup:
        _cli_backup(args, effective_backup_dir, effective_backup_keep, audit_logger)
        return

    if args.diff:
        _cli_diff(args, effective_backup_dir, audit_logger)
        return

    if args.restore:
        _cli_restore(args, effective_backup_dir, effective_backup_keep, audit_logger)
        return

    try:
        c_enc = locale.nl_langinfo(locale.CODESET)
    except (AttributeError, locale.Error):
        c_enc = sys.stdout.encoding or locale.getpreferredencoding(False) or ""

    effective_borders = args.borders if args.borders is not None else cfg.borders
    if effective_borders == "ascii":
        ascii_mode = True
    elif effective_borders == "unicode":
        ascii_mode = False
    else:
        ascii_mode = "utf" not in c_enc.lower()

    if args.theme and not any(
        pal.name.lower() == args.theme.strip().lower() for pal in ThemeManager.PALETTES
    ):
        TextSanitizer.stderr(
            f"Warning: unknown theme '{args.theme}', falling back to Classic."
        )

    effective_sort = (
        ConfigStore.SORT_ALIASES[args.sort] if args.sort is not None else cfg.sort
    )
    effective_cfg = AppConfig(
        theme=args.theme if args.theme else cfg.theme,
        color=cfg.color if args.color is None else args.color,
        borders=effective_borders,
        full_cron=cfg.full_cron if args.full_cron is None else args.full_cron,
        raw=cfg.raw if args.raw is None else args.raw,
        sort=effective_sort,
        mouse=cfg.mouse if args.mouse is None else args.mouse,
        config_path=cfg.config_path,
        backup_dir=effective_backup_dir,
        backup_keep=effective_backup_keep,
    )

    lines = CrontabLoader.load_lines(args.source, require_tty=not args.json)
    env_vars = CronParser.parse_env_vars(lines)
    entries = CronParser.parse_entries(lines, system_crontab=args.system)
    skipped_lines = CronParser.parse_skipped_lines(lines, system_crontab=args.system)

    if args.json:
        source_label = "stdin" if args.source == "-" else (args.source or "crontab -l")
        audit_logger.log(
            action="export_json",
            target=source_label,
            result="ok",
            details=f"jobs={len(entries)} system={args.system}",
        )
        print(
            format_json_export(
                entries=entries,
                env_vars=env_vars,
                skipped_lines=skipped_lines,
                source_label=source_label,
                system_crontab=args.system,
                sort_mode=effective_cfg.sort,
            )
        )
        return

    if not entries:
        if skipped_lines:
            print(
                f"No active jobs found in crontab "
                f"({len(skipped_lines)} malformed line(s) skipped)."
            )
        else:
            print("No active jobs found in crontab.")
        return

    if not sys.stdout.isatty():
        TextSanitizer.stderr("Error: this tool requires an interactive terminal (TTY).")
        sys.exit(1)

    app = CronLensApp(
        entries=entries,
        env_vars=env_vars,
        config=effective_cfg,
        ascii_mode=ascii_mode,
        skipped_lines=skipped_lines,
        system_crontab=args.system,
        raw_lines=lines,
        source=args.source,
        audit_logger=audit_logger,
        persisted_config=cfg,
    )

    def _handle_signal(signum: int, _frame: object) -> None:
        raise _SignalExit(signum)

    prev_handlers: dict[int, object] = {}
    for sig_name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                prev_handlers[sig] = signal.signal(sig, _handle_signal)
            except (OSError, ValueError):
                pass

    os.environ.setdefault("ESCDELAY", "25")
    tui_source = "stdin" if args.source == "-" else (args.source or "crontab -l")
    audit_logger.log(
        action="session_start",
        target=tui_source,
        result="ok",
        details=f"mode=tui jobs={len(entries)} system={args.system}",
    )

    session_end_logged = False
    try:
        curses.wrapper(app.run)
    except (KeyboardInterrupt, _SignalExit):
        pass
    except curses.error as exc:
        audit_logger.log(
            action="session_end",
            target=tui_source,
            result="error",
            details=f"mode=tui err={exc}",
        )
        session_end_logged = True
        TextSanitizer.stderr(f"Error initializing curses terminal: {exc}")
        sys.exit(1)
    finally:
        if not session_end_logged:
            audit_logger.log(
                action="session_end",
                target=tui_source,
                result="ok",
                details="mode=tui",
            )
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    main()

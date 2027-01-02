# SPDX-License-Identifier: GPL-3.0-or-later
"""Domain models and value objects for cronlens."""

from __future__ import annotations

import curses
import datetime
from dataclasses import dataclass, field

from .schedule import CronSchedule


class _SignalExit(BaseException):
    """Controlled exception to exit curses cleanly on SIGTERM/SIGHUP."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"Signal {signum}")
        self.signum = signum


@dataclass(frozen=True)
class Rect:
    """Immutable screen rectangle (y, x, height, width) in terminal cell coordinates."""

    y: int
    x: int
    h: int
    w: int

    def contains(self, mx: int, my: int) -> bool:
        return self.y <= my < self.y + self.h and self.x <= mx < self.x + self.w

    @property
    def inner(self) -> Rect:
        return Rect(self.y + 1, self.x + 1, max(0, self.h - 2), max(0, self.w - 2))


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
    _human_schedule_cache: str | None = field(
        default=None, init=False, repr=False, compare=False
    )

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
        if self._human_schedule_cache is None:
            self._human_schedule_cache = CronSchedule.describe(
                self.minute, self.hour, self.dom, self.month, self.dow
            )
        return self._human_schedule_cache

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
    """Persistent user interface, layout preset, backup, and audit log preferences."""

    theme: str = "Classic"
    color: bool = True
    borders: str = "auto"  # auto | ascii | unicode
    full_cron: bool = False
    raw: bool = False
    sort: str = "original"  # original | time | directory
    mouse: bool = True
    preset: str = "btop"  # btop | split | timeline | classic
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
    """Immutable definition of a terminal color palette including btop panel roles."""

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
    box_timeline_fg: int | None = None
    box_inspector_fg: int | None = None
    box_audit_fg: int | None = None
    box_jobs_fg: int | None = None
    hotkey_fg: int | None = None
    meter_low_fg: int | None = None
    meter_mid_fg: int | None = None
    meter_high_fg: int | None = None


@dataclass
class Theme:
    """Precomputed curses attributes ready for rendering (classic + btop dashboard roles)."""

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
    box_timeline: int = 0
    box_inspector: int = 0
    box_audit: int = 0
    box_jobs: int = 0
    hotkey: int = 0
    meter_low: int = 0
    meter_mid: int = 0
    meter_high: int = 0
    zebra_rows: bool = True

    def __post_init__(self) -> None:
        if not self.box_timeline:
            self.box_timeline = self.command or self.title
        if not self.box_inspector:
            self.box_inspector = self.directory or self.accent
        if not self.box_audit:
            self.box_audit = self.env or self.dim
        if not self.box_jobs:
            self.box_jobs = self.accent or self.title
        if not self.hotkey:
            self.hotkey = self.accent or curses.A_BOLD
        if not self.meter_low:
            self.meter_low = self.command
        if not self.meter_mid:
            self.meter_mid = self.directory
        if not self.meter_high:
            self.meter_high = self.accent

    def box_attr(self, role: str) -> int:
        mapping = {
            "box_timeline": self.box_timeline,
            "box_inspector": self.box_inspector,
            "box_audit": self.box_audit,
            "box_jobs": self.box_jobs,
        }
        return mapping.get(role, self.dim)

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
            box_timeline=curses.A_DIM,
            box_inspector=curses.A_DIM,
            box_audit=curses.A_DIM,
            box_jobs=curses.A_BOLD,
            hotkey=curses.A_BOLD | curses.A_UNDERLINE,
            meter_low=curses.A_DIM,
            meter_mid=0,
            meter_high=curses.A_BOLD,
        )

    def cell_attrs(
        self, full_cron: bool, show_user: bool = False, alternate: bool = False
    ) -> list[int]:
        if full_cron:
            if show_user:
                base = [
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
            else:
                base = [
                    self.dim,
                    self.time,
                    self.time,
                    self.freq,
                    self.freq,
                    self.freq,
                    self.directory,
                    self.command,
                ]
        elif show_user:
            base = [self.dim, self.time, self.freq, self.accent, self.directory, self.command]
        else:
            base = [self.dim, self.time, self.freq, self.directory, self.command]

        if alternate and self.zebra_rows:
            return [(attr & ~curses.A_BOLD) | curses.A_DIM for attr in base]
        return base

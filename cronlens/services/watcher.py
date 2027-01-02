# SPDX-License-Identifier: GPL-3.0-or-later
"""Observer for real-time external crontab change detection (watched files and live crontab -l)."""

from __future__ import annotations

from collections import Counter
import datetime
import hashlib
import os
import time
from dataclasses import dataclass

from ..core.parser import CronParser
from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry
from .backup_store import BackupStore
from .crontab_loader import CrontabLoader


@dataclass(frozen=True)
class ChangeEvent:
    """Immutable notification emitted when the underlying crontab source changes externally."""

    source_label: str
    new_text: str
    new_sha256: str
    summary_lines: list[tuple[str, str]]
    old_job_count: int
    new_job_count: int
    added_lines: int
    removed_lines: int
    detected_at: str


class ExternalChangeWatcher:
    """Non-blocking Observer polling file stat (1s) or `crontab -l` (10s + backoff) for edits."""

    FILE_POLL_INTERVAL_SEC: float = DefinitionRegistry.get_limit("file_poll_interval_sec", 1.0)
    CRONTAB_POLL_INTERVAL_SEC: float = DefinitionRegistry.get_limit(
        "crontab_poll_interval_sec", 10.0
    )
    CRONTAB_MAX_BACKOFF_SEC: float = DefinitionRegistry.get_limit(
        "crontab_poll_max_backoff_sec", 60.0
    )
    MAX_WATCHER_DIFF_LINES: int = DefinitionRegistry.get_limit("max_watcher_diff_lines", 4000)

    def __init__(
        self,
        source: str | None,
        initial_text: str,
        system_crontab: bool = False,
    ) -> None:
        self.source = source
        self.system_crontab = system_crontab
        self.source_sha256 = hashlib.sha256(initial_text.encode("utf-8")).hexdigest()
        self.dismissed_sha256 = ""
        self.pending_sha256 = ""
        self.stat_sig = self._stat_source()
        self._last_poll_monotonic = time.monotonic()
        self._consecutive_errors = 0

    def _stat_source(self) -> tuple[int, int] | None:
        if not self.source or self.source == "-":
            return None
        try:
            st = os.stat(self.source)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    @property
    def poll_interval_label(self) -> str:
        if self.source == "-":
            return "off"
        interval = (
            self.FILE_POLL_INTERVAL_SEC
            if self.source is not None
            else self.CRONTAB_POLL_INTERVAL_SEC
        )
        return f"{int(interval * 1000)}ms" if interval < 1 else f"{int(interval)}s"

    def mark_loaded(self, raw_text: str) -> None:
        self.source_sha256 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        self.stat_sig = self._stat_source()
        self.dismissed_sha256 = ""
        self.pending_sha256 = ""

    def dismiss(self, sha256: str) -> None:
        self.dismissed_sha256 = sha256
        self.pending_sha256 = ""

    def _effective_interval(self) -> float:
        if self.source is not None:
            return self.FILE_POLL_INTERVAL_SEC
        if self._consecutive_errors <= 0:
            return self.CRONTAB_POLL_INTERVAL_SEC
        backed_off = self.CRONTAB_POLL_INTERVAL_SEC * (2 ** min(self._consecutive_errors, 4))
        return min(self.CRONTAB_MAX_BACKOFF_SEC, backed_off)

    @staticmethod
    def _fast_linear_preview(
        old_lines: list[str], new_lines: list[str]
    ) -> tuple[int, int, list[str]]:
        """O(N) multiset diff preview for very large crontabs (avoids O(N*M) difflib stalls)."""
        old_cnt = Counter(old_lines)
        new_cnt = Counter(new_lines)
        added_cnt = new_cnt - old_cnt
        removed_cnt = old_cnt - new_cnt
        added = sum(added_cnt.values())
        removed = sum(removed_cnt.values())
        preview: list[str] = []
        for ln in new_lines:
            if added_cnt.get(ln, 0) > 0:
                preview.append("+" + ln)
                added_cnt[ln] -= 1
                if len(preview) >= 3:
                    break
        for ln in old_lines:
            if removed_cnt.get(ln, 0) > 0:
                preview.append("-" + ln)
                removed_cnt[ln] -= 1
                if len(preview) >= 6:
                    break
        return added, removed, preview

    def poll(
        self,
        current_raw_text: str,
        current_job_count: int,
        *,
        force: bool = False,
        paused: bool = False,
    ) -> ChangeEvent | None:
        """Polls the underlying source; returns a ChangeEvent if modified, else None."""
        if self.source == "-" or paused:
            return None
        now_mono = time.monotonic()
        interval = self._effective_interval()
        if not force and (now_mono - self._last_poll_monotonic) < interval:
            return None
        self._last_poll_monotonic = now_mono

        if self.source is not None:
            new_sig = self._stat_source()
            if new_sig is None:
                return None
            if not force and new_sig == self.stat_sig:
                return None
            ok, new_text, _err = CrontabLoader.read_file_optional(self.source)
            if not ok:
                return None
            self.stat_sig = new_sig
            src_label = self.source
        else:
            ok, new_text, _err = CrontabLoader.read_system_crontab_optional()
            if not ok:
                self._consecutive_errors = min(self._consecutive_errors + 1, 6)
                return None
            self._consecutive_errors = 0
            src_label = "crontab -l"

        normalized = "\n".join(BoundedReader.split_cron_lines(new_text))
        if normalized:
            normalized += "\n"
        new_sha = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        if new_sha == self.source_sha256 or new_sha == self.dismissed_sha256:
            return None
        if self.pending_sha256 and new_sha == self.pending_sha256:
            return None

        old_lines = BoundedReader.split_cron_lines(current_raw_text)
        new_lines = BoundedReader.split_cron_lines(normalized)
        new_entries = CronParser.parse_entries(new_lines, system_crontab=self.system_crontab)
        if len(old_lines) + len(new_lines) > self.MAX_WATCHER_DIFF_LINES:
            added, removed, preview_rows = self._fast_linear_preview(old_lines, new_lines)
        else:
            diff_lines = BackupStore.diff_texts(
                current_raw_text,
                normalized,
                from_label="loaded",
                to_label="updated",
            )
            added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
            removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
            preview_rows = [
                ln
                for ln in diff_lines
                if (ln.startswith("+") and not ln.startswith("+++"))
                or (ln.startswith("-") and not ln.startswith("---"))
            ]
        detected_at = datetime.datetime.now().strftime("%H:%M:%S")

        summary: list[tuple[str, str]] = [
            ("title", f"Source changed at {detected_at}: {TextSanitizer.sanitize(src_label)}"),
            (
                "normal",
                f"Jobs: {current_job_count} -> {len(new_entries)}   "
                f"(+{added} / -{removed} lines)",
            ),
            ("dim", ""),
            ("title", "Preview of changes:"),
        ]
        if preview_rows:
            for ln in preview_rows[:5]:
                kind = "add" if ln.startswith("+") else "del"
                summary.append((kind, f"  {TextSanitizer.sanitize(ln)}"))
            total_changed = added + removed
            if total_changed > len(preview_rows[:5]):
                summary.append(
                    ("dim", f"  ... (+{total_changed - len(preview_rows[:5])} more changed lines)")
                )
        else:
            summary.append(("dim", "  (whitespace or metadata update)"))

        self.pending_sha256 = new_sha
        return ChangeEvent(
            source_label=src_label,
            new_text=normalized,
            new_sha256=new_sha,
            summary_lines=summary,
            old_job_count=current_job_count,
            new_job_count=len(new_entries),
            added_lines=added,
            removed_lines=removed,
            detected_at=detected_at,
        )

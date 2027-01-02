# SPDX-License-Identifier: GPL-3.0-or-later
"""Main TUI Controller orchestrating btop layouts, widgets, keymap commands, modals, mouse & live watch."""

from __future__ import annotations

import curses
import datetime
import os
import time

from ..core.models import AppConfig, BackupRecord, CronEntry, Rect, Theme
from ..core.parser import CronParser
from ..core.schedule import CronSchedule
from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry
from ..services.audit_logger import AuditLogger
from ..services.backup_store import BackupStore
from ..services.config_store import ConfigStore
from ..services.crontab_loader import CrontabLoader
from ..services.watcher import ExternalChangeWatcher
from .commands import KeymapDispatcher
from .layout import LayoutEngine
from .modals import CursesRenderer
from .theme_manager import ThemeManager
from .widgets import RenderContext, Widget, WidgetFactory


class CronLensApp:
    """Main TUI controller: manages state, btop layouts, keymap commands, mouse, and live watch."""

    SORT_MODES = ("original", "time", "directory")
    MAX_FILTER_LEN: int = DefinitionRegistry.get_limit("max_filter_len", 256)
    POLL_TIMEOUT_MS: int = DefinitionRegistry.get_limit("poll_timeout_ms", 500)
    FILE_POLL_INTERVAL_SEC: float = DefinitionRegistry.get_limit("file_poll_interval_sec", 1.0)
    CRONTAB_POLL_INTERVAL_SEC: float = DefinitionRegistry.get_limit(
        "crontab_poll_interval_sec", 10.0
    )
    MAX_TUI_DIFF_LINES: int = DefinitionRegistry.get_limit("max_tui_diff_lines", 5000)
    SPIN_FAST_ERROR_SEC: float = DefinitionRegistry.get_limit("spin_fast_error_ms", 5) / 1000.0
    SPIN_MAX_FAST_ERRORS: int = max(3, DefinitionRegistry.get_limit("spin_max_fast_errors", 20))
    SPIN_SLEEP_SEC: float = DefinitionRegistry.get_limit("spin_sleep_sec", 0.05)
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
        layout_engine: LayoutEngine | None = None,
        keymap: KeymapDispatcher | None = None,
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

        # Modular btop architecture components (Composite, Factory, Command, Observer)
        self.layout_engine = layout_engine if layout_engine is not None else LayoutEngine()
        self.keymap = keymap if keymap is not None else KeymapDispatcher()
        self.preset_idx = self.layout_engine.find_preset_index(config.preset)
        self._widgets: dict[str, Widget] = {}
        self.watcher = ExternalChangeWatcher(
            source=self.source,
            initial_text=self.raw_text,
            system_crontab=self.system_crontab,
        )

        # UI modal & interactive state
        self.filter_text = ""
        self.filtering = False
        self.show_modal = False
        self.show_env_modal = False
        self.show_theme_modal = False
        self.show_help_modal = False
        self.show_backup_modal = False
        self.show_log_modal = False
        self.show_change_modal = False
        self.pending_change_text = ""
        self.pending_change_sha256 = ""
        self.pending_change_summary: list[tuple[str, str]] = []
        self.detail_modal_cursor = 0
        self.detail_modal_total_rows = 0
        self.detail_modal_offset = 0
        self.detail_modal_max_scroll = 0
        self.detail_modal_page = 1
        self._detail_body_offset_y = 2
        self._help_list_offset_y = 2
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

        # Panel geometry & caches
        self._table_list_top = 4
        self._jobs_rect: Rect | None = None
        self._inspector_rect: Rect | None = None
        self._audit_rect: Rect | None = None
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
        self._hourly_load_cache, self._hourly_runs_cache = self._compute_hourly_profile()
        self._upcoming_cache_minute: tuple[int, int, int, int, int] | None = None
        self._upcoming_raw_cache: list[tuple[datetime.datetime, CronEntry]] = []
        self._has_live_clock = False
        self._dashboard_backup_count = 0
        self._dashboard_latest_backup = ""
        self._dashboard_audit_recent = ""
        self._refresh_dashboard_meta()

    @property
    def current_preset_name(self) -> str:
        return self.layout_engine.presets[self.preset_idx].name

    def cycle_preset(self, step: int = 1) -> str:
        count = len(self.layout_engine.presets)
        if count:
            self.preset_idx = (self.preset_idx + step) % count
        self._layout_cache_key = None
        return self.current_preset_name

    def _get_widget(self, name: str) -> Widget:
        if name not in self._widgets:
            self._widgets[name] = WidgetFactory.create(name)
        return self._widgets[name]

    def _compute_hourly_profile(self) -> tuple[list[int], list[int]]:
        """Returns (distinct_jobs_per_hour[24], total_runs_per_hour[24])."""
        distinct_jobs = [0] * 24
        total_runs = [0] * 24
        for entry in self.entries:
            hits = CronSchedule.hourly_hits(
                entry.minute, entry.hour, entry.dom, entry.month, entry.dow
            )
            for h, cnt in hits.items():
                if 0 <= h < 24:
                    distinct_jobs[h] += 1
                    total_runs[h] += cnt
        return distinct_jobs, total_runs

    def _any_modal_open(self) -> bool:
        return (
            self.show_change_modal
            or self.show_help_modal
            or self.show_log_modal
            or self.show_backup_modal
            or self.show_theme_modal
            or self.show_env_modal
            or self.show_modal
        )

    def _compute_upcoming_runs(
        self, now: datetime.datetime, limit: int = 6
    ) -> list[tuple[str, str, int, str, int]]:
        """Returns chronological upcoming runs cached per minute (O(6) per frame/second)."""
        minute_key = (now.year, now.month, now.day, now.hour, now.minute)
        if minute_key != self._upcoming_cache_minute:
            candidates: list[tuple[datetime.datetime, CronEntry]] = []
            for entry in self.entries:
                nxt = entry.next_run(now=now)
                if nxt is not None:
                    candidates.append((nxt, entry))
            candidates.sort(key=lambda pair: (pair[0], pair[1].index))
            self._upcoming_raw_cache = candidates[:limit]
            self._upcoming_cache_minute = minute_key

        out: list[tuple[str, str, int, str, int]] = []
        for nxt_dt, job in self._upcoming_raw_cache[:limit]:
            secs = max(0, int((nxt_dt - now).total_seconds()))
            rel = CronSchedule.format_relative_short(secs)
            hhmm = nxt_dt.strftime("%H:%M")
            exe_name = os.path.basename(job.executable) if "/" in job.executable else job.executable
            if job.options and job.options != "-":
                first_arg = job.options.split(None, 1)[0]
                if not first_arg.startswith("-"):
                    exe_name = f"{exe_name} {os.path.basename(first_arg)}"
            out.append((rel, hhmm, job.index + 1, exe_name or job.script, secs))
        return out

    def _compute_next_up_label(self, upcoming: list[tuple[str, str, int, str, int]]) -> str:
        if not upcoming:
            return "No upcoming scheduled runs"
        rel, hhmm, job_num, cmd_name, _secs = upcoming[0]
        return f"in {rel} {hhmm} #{job_num} {cmd_name}"

    def _refresh_dashboard_meta(self) -> None:
        try:
            snaps = BackupStore.list_snapshots(self.backup_dir)
            self._dashboard_backup_count = len(snaps)
            self._dashboard_latest_backup = snaps[0].snapshot_id if snaps else ""
        except OSError:
            self._dashboard_backup_count = 0
            self._dashboard_latest_backup = ""
        try:
            recent = AuditLogger.read_entries(self.audit_logger.log_path, tail=1)
            if recent:
                parsed = AuditLogger.parse_entry(recent[-1])
                if "action" in parsed:
                    self._dashboard_audit_recent = (
                        f"{parsed['action']} ({parsed['result']})"
                    )
                else:
                    self._dashboard_audit_recent = recent[-1]
            else:
                self._dashboard_audit_recent = ""
        except (OSError, ValueError):
            self._dashboard_audit_recent = ""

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

                if (
                    max_y < self.layout_engine.min_term_height
                    or max_x < self.layout_engine.min_term_width
                ):
                    if not self._render_too_small(stdscr, max_x):
                        break
                    continue

                list_height = self._render(stdscr, visible, max_y, max_x)
                curses.doupdate()

                last_sec = datetime.datetime.now().second
                fast_err_count = 0
                pty_dead = False
                while True:
                    t_read = time.monotonic()
                    key = self._read_key(stdscr)
                    if key == self._KEY_TIMEOUT:
                        if (time.monotonic() - t_read) < self.SPIN_FAST_ERROR_SEC:
                            fast_err_count += 1
                            if fast_err_count >= self.SPIN_MAX_FAST_ERRORS:
                                pty_dead = True
                                break
                            time.sleep(self.SPIN_SLEEP_SEC)
                        else:
                            fast_err_count = 0
                        if self.check_external_change():
                            break
                        if self._has_live_clock and not self._any_modal_open():
                            cur_sec = datetime.datetime.now().second
                            if cur_sec != last_sec:
                                break
                        continue
                    fast_err_count = 0
                    break

                if pty_dead:
                    break
                if key == self._KEY_TIMEOUT:
                    continue

                self.status_msg = ""
                self.status_is_error = False

                global_act = self.keymap.resolve("global", key)
                if global_act == "quit_immediate":
                    break
                if global_act == "redraw":
                    self._handle_resize_or_redraw(stdscr, key)
                    continue
                if global_act == "mouse":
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

    def _table_headers(self) -> list[str]:
        ui = DefinitionRegistry.get_ui_strings().get("table_headers", {})
        if self.full_cron:
            key = "full_system" if self.system_crontab else "full_user"
            default = (
                ["#", "MIN", "HOUR", "DOM", "MON", "DOW", "USER", "DIR", "COMMAND"]
                if self.system_crontab
                else ["#", "MIN", "HOUR", "DOM", "MON", "DOW", "DIR", "COMMAND"]
            )
        else:
            key = "compact_system" if self.system_crontab else "compact_user"
            default = (
                ["#", "TIME", "FREQ", "USER", "DIRECTORY", "SCRIPT / COMMAND"]
                if self.system_crontab
                else ["#", "TIME", "FREQ", "DIRECTORY", "SCRIPT / COMMAND"]
            )
        raw = ui.get(key)
        if isinstance(raw, list) and len(raw) == len(default):
            return [str(h) for h in raw]
        return default

    def _table_layout(
        self,
        visible: list[CronEntry],
        max_x: int,
    ) -> tuple[list[str], list[list[str]], int, list[int]]:
        layout_key = (self.filter_text, self.sort_idx, self.full_cron, self.raw_mode, max_x)
        if layout_key == self._layout_cache_key:
            return self._layout_cache
        headers = self._table_headers()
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
        try:
            stdscr.refresh()
        except curses.error:
            pass
        t_read = time.monotonic()
        key = self._read_key(stdscr)
        if key == self._KEY_TIMEOUT:
            if (time.monotonic() - t_read) < self.SPIN_FAST_ERROR_SEC:
                time.sleep(self.SPIN_SLEEP_SEC)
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
        from .. import __version__ as pkg_version

        theme = self.theme_manager.current_theme
        sort_name = self.SORT_MODES[self.sort_idx]
        now = datetime.datetime.now()
        CursesRenderer.last_modal_rect = None

        screen_rect = Rect(0, 0, max_y, max_x)
        active_preset, panels = self.layout_engine.resolve(self.current_preset_name, screen_rect)

        # Estimate jobs list height ahead of rendering to clamp self.offset smoothly
        est_list_height = max(1, max_y - 5)
        for p in panels:
            if p.widget == "jobs":
                est_list_height = max(1, p.rect.h - 4)
            elif p.widget == "classic_table":
                est_list_height = max(1, p.rect.h - 5)

        if self.selected < self.offset:
            self.offset = self.selected
        elif self.selected >= self.offset + est_list_height:
            self.offset = self.selected - est_list_height + 1

        has_timeline = any(p.widget == "timeline" for p in panels)
        self._has_live_clock = has_timeline
        upcoming = self._compute_upcoming_runs(now, limit=6) if has_timeline else []
        ctx = RenderContext(
            entries=self.entries,
            visible=visible,
            env_vars=self.env_vars,
            has_sensitive_env=self.has_sensitive_env,
            skipped_lines=self.skipped_lines,
            selected=self.selected,
            offset=self.offset,
            full_cron=self.full_cron,
            raw_mode=self.raw_mode,
            system_crontab=self.system_crontab,
            sort_name=sort_name,
            filter_text=self.filter_text,
            filtering=self.filtering,
            status_msg=self.status_msg,
            status_is_error=self.status_is_error,
            theme=theme,
            theme_header_tag=self.theme_manager.header_tag,
            ascii_mode=self.ascii_mode,
            preset_name=self.current_preset_name,
            active_preset_name=active_preset.name,
            version=pkg_version,
            source_label="stdin" if self.source == "-" else (self.source or "crontab -l"),
            watch_label=self.watcher.poll_interval_label,
            backup_count=self._dashboard_backup_count,
            latest_backup_id=self._dashboard_latest_backup,
            audit_recent=self._dashboard_audit_recent,
            hourly_load=self._hourly_load_cache,
            hourly_runs=self._hourly_runs_cache,
            upcoming_runs=upcoming,
            next_up_label=self._compute_next_up_label(upcoming),
            now=now,
            table_layout_fn=self._table_layout,
        )

        list_height = est_list_height
        self._jobs_rect = None
        self._inspector_rect = None
        self._audit_rect = None

        for panel in panels:
            widget = self._get_widget(panel.widget)
            try:
                meta = widget.render(stdscr, panel.rect, panel.border_role, ctx)
            except curses.error:
                meta = {}
            if "list_top" in meta and isinstance(meta["list_top"], int):
                self._table_list_top = meta["list_top"]
            if "list_height" in meta and isinstance(meta["list_height"], int):
                list_height = meta["list_height"]
            if "jobs_rect" in meta and isinstance(meta["jobs_rect"], Rect):
                self._jobs_rect = meta["jobs_rect"]
            if "inspector_rect" in meta and isinstance(meta["inspector_rect"], Rect):
                self._inspector_rect = meta["inspector_rect"]
            if "audit_rect" in meta and isinstance(meta["audit_rect"], Rect):
                self._audit_rect = meta["audit_rect"]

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
            self._help_list_offset_y = CursesRenderer.last_help_list_offset_y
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
                    cursor_idx=self.detail_modal_cursor,
                )
            )
            self.detail_modal_total_rows = CursesRenderer.last_detail_total_rows
            self._detail_body_offset_y = CursesRenderer.last_detail_body_offset_y

        self._active_modal_rect = CursesRenderer.last_modal_rect
        return list_height

    def _render_footer(
        self,
        stdscr: curses.window,
        footer_y: int,
        max_x: int,
        theme: Theme,
    ) -> None:
        """Draws the classic single-line status/help footer (backward-compatible helper)."""
        from .primitives import BorderGlyphs, BtopChromeRenderer

        usable_w = max(0, max_x - 1)
        g = BorderGlyphs.for_mode(self.ascii_mode)
        if self.filtering:
            prompt = f" Filter: {self.filter_text}_  (Enter confirm, Esc clear)"
            BtopChromeRenderer.safe_addnstr(stdscr, footer_y, 0, prompt, usable_w, theme.accent)
        elif self.status_msg:
            msg_attr = theme.raw if self.status_is_error else theme.accent
            BtopChromeRenderer.safe_addnstr(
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
            help_line = (
                f" {g.nav}/jk: move  p: preset  /: filter  s: sort  f: view  r: raw{env_hint}  "
                f"v: backups  l: log  t: themes  b: B&W  w: save  ?: help  q: quit{filter_info}"
            )
            BtopChromeRenderer.safe_addnstr(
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
                if self.detail_modal_total_rows > 0:
                    self.detail_modal_cursor = max(
                        0, min(self.detail_modal_total_rows - 1, self.detail_modal_cursor + step)
                    )
                if self.detail_modal_max_scroll > 0:
                    self.detail_modal_offset = max(
                        0, min(self.detail_modal_max_scroll, self.detail_modal_offset + scroll_step)
                    )
            elif visible_count:
                self.selected = max(0, min(visible_count - 1, self.selected + step))
            return

        if not left_click:
            return

        rect = self._active_modal_rect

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
                    row_rel = my - (sy + self._help_list_offset_y)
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
                self.detail_modal_cursor = 0
                self.detail_modal_offset = 0
                return
            if rect is not None and self.detail_modal_total_rows > 0:
                sy, sx, _mh, mw = rect
                if sx + 1 <= mx < sx + mw - 1:
                    row_rel = my - (sy + self._detail_body_offset_y)
                    if 0 <= row_rel < self.detail_modal_page:
                        clicked_row = self.detail_modal_offset + row_rel
                        if 0 <= clicked_row < self.detail_modal_total_rows:
                            self.detail_modal_cursor = clicked_row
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

        if self.filtering:
            return

        # Clicking on Inspector panel opens full Job Details modal
        if self._inspector_rect is not None and self._inspector_rect.contains(mx, my):
            if visible_count and double_click:
                self.detail_modal_cursor = 0
                self.detail_modal_offset = 0
                self.show_modal = True
            return

        # Clicking on Env & Audit panel opens Env Variables modal on double-click
        if self._audit_rect is not None and self._audit_rect.contains(mx, my):
            if double_click:
                self.env_modal_offset = 0
                self.show_env_modal = True
            return

        # Jobs panel / main table row click & double-click
        if not visible_count:
            return
        if self._jobs_rect is not None and not self._jobs_rect.contains(mx, my):
            return
        row_rel = my - self._table_list_top
        if 0 <= row_rel < list_height:
            clicked_idx = self.offset + row_rel
            if 0 <= clicked_idx < visible_count:
                self.selected = clicked_idx
                if double_click:
                    self.detail_modal_cursor = 0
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
            self._layout_cache_key = None

    def check_external_change(self, force: bool = False) -> bool:
        """Checks via Observer whether the underlying crontab file or `crontab -l` changed."""
        event = self.watcher.poll(
            current_raw_text=self.raw_text,
            current_job_count=len(self.entries),
            force=force,
            paused=bool(self.backup_confirm_restore_id),
        )
        if event is None:
            return False
        self.pending_change_text = event.new_text
        self.pending_change_sha256 = event.new_sha256
        self.pending_change_summary = event.summary_lines
        self.watcher.pending_sha256 = event.new_sha256
        self.show_change_modal = True
        return True

    def _handle_change_modal_key(self, key: int | str) -> None:
        action = self.keymap.resolve("change_modal", key)
        if action == "reload":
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
        elif action == "ignore":
            self.watcher.dismiss(self.pending_change_sha256)
            self.show_change_modal = False
            self.pending_change_text = ""
            self.pending_change_sha256 = ""
            self.pending_change_summary = []
            self.status_msg = "External change ignored."
            self.status_is_error = False

    def _reload_from_text(self, raw_text: str) -> None:
        """Reloads parsed entries/env/skipped state after a live restore or external update."""
        self.raw_text = raw_text
        self.watcher.mark_loaded(raw_text)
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
        self._upcoming_cache_minute = None
        self._upcoming_raw_cache = []
        self._hourly_load_cache, self._hourly_runs_cache = self._compute_hourly_profile()
        self._refresh_dashboard_meta()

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
            self._refresh_dashboard_meta()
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
        action = self.keymap.resolve("log_modal", key)
        if action == "close":
            self.show_log_modal = False
            self.log_modal_offset = 0
        elif action == "refresh":
            self._open_log_modal()
        elif action == "scroll_down":
            self.log_modal_offset = min(self.log_modal_max_scroll, self.log_modal_offset + 1)
        elif action == "scroll_up":
            self.log_modal_offset = max(0, self.log_modal_offset - 1)
        elif action == "page_down":
            self.log_modal_offset = min(
                self.log_modal_max_scroll, self.log_modal_offset + self.log_modal_page
            )
        elif action == "page_up":
            self.log_modal_offset = max(0, self.log_modal_offset - self.log_modal_page)
        elif action == "jump_top":
            self.log_modal_offset = 0
        elif action == "jump_bottom":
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
            action = self.keymap.resolve("backup_diff", key)
            if action == "back":
                self.backup_modal_view = "list"
                self.backup_modal_offset = 0
            elif action == "scroll_down":
                self.backup_modal_offset = min(
                    self.backup_modal_max_scroll, self.backup_modal_offset + 1
                )
            elif action == "scroll_up":
                self.backup_modal_offset = max(0, self.backup_modal_offset - 1)
            elif action == "page_down":
                self.backup_modal_offset = min(
                    self.backup_modal_max_scroll,
                    self.backup_modal_offset + self.backup_modal_page,
                )
            elif action == "page_up":
                self.backup_modal_offset = max(
                    0, self.backup_modal_offset - self.backup_modal_page
                )
            elif action == "jump_top":
                self.backup_modal_offset = 0
            elif action == "jump_bottom":
                self.backup_modal_offset = self.backup_modal_max_scroll
            return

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
                    self._refresh_dashboard_meta()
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
        action = self.keymap.resolve("backup_list", key)

        if action == "close":
            self.show_backup_modal = False
            self.backup_modal_offset = 0
        elif action == "new_backup":
            ok, msg = self._create_tui_backup(message="manual TUI snapshot")
            self.backup_records = BackupStore.list_snapshots(self.backup_dir)
            self.backup_modal_cursor = 0
            self.backup_modal_offset = 0
            self.backup_notice_msg = msg if ok else f"Error: {msg}"
        elif action == "move_down":
            if count and self.backup_modal_cursor < count - 1:
                self.backup_modal_cursor += 1
        elif action == "move_up":
            if self.backup_modal_cursor > 0:
                self.backup_modal_cursor -= 1
        elif action == "page_down":
            if count:
                self.backup_modal_cursor = min(
                    count - 1, self.backup_modal_cursor + self.backup_modal_page
                )
        elif action == "page_up":
            self.backup_modal_cursor = max(
                0, self.backup_modal_cursor - self.backup_modal_page
            )
        elif action == "jump_top":
            self.backup_modal_cursor = 0
        elif action == "jump_bottom":
            if count:
                self.backup_modal_cursor = count - 1
        elif action == "open_diff":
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
                        max_lines=self.MAX_TUI_DIFF_LINES,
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
        elif action == "request_restore":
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
            action = self.keymap.resolve("help_detail", key)
            if action == "close_all":
                self.show_help_modal = False
                self.help_modal_view = "list"
                self.help_modal_offset = 0
                self.help_modal_list_offset = 0
            elif action == "back":
                self.help_modal_view = "list"
                self.help_modal_offset = self.help_modal_list_offset
            elif action == "scroll_down":
                self.help_modal_offset = min(
                    self.help_modal_max_scroll, self.help_modal_offset + 1
                )
            elif action == "scroll_up":
                self.help_modal_offset = max(0, self.help_modal_offset - 1)
            elif action == "page_down":
                self.help_modal_offset = min(
                    self.help_modal_max_scroll, self.help_modal_offset + self.help_modal_page
                )
            elif action == "page_up":
                self.help_modal_offset = max(0, self.help_modal_offset - self.help_modal_page)
            elif action == "jump_top":
                self.help_modal_offset = 0
            elif action == "jump_bottom":
                self.help_modal_offset = self.help_modal_max_scroll
            return

        topic_count = len(CursesRenderer.help_topics(ascii_mode=self.ascii_mode))
        action = self.keymap.resolve("help_list", key)
        if action == "close":
            self.show_help_modal = False
            self.help_modal_offset = 0
            self.help_modal_list_offset = 0
        elif action == "open_topic":
            if topic_count:
                self.help_modal_list_offset = self.help_modal_offset
                self.help_modal_view = "detail"
                self.help_modal_offset = 0
        elif action == "move_down":
            if topic_count and self.help_modal_cursor < topic_count - 1:
                self.help_modal_cursor += 1
        elif action == "move_up":
            if self.help_modal_cursor > 0:
                self.help_modal_cursor -= 1
        elif action == "page_down":
            if topic_count:
                self.help_modal_cursor = min(
                    topic_count - 1, self.help_modal_cursor + self.help_modal_page
                )
        elif action == "page_up":
            self.help_modal_cursor = max(0, self.help_modal_cursor - self.help_modal_page)
        elif action == "jump_top":
            self.help_modal_cursor = 0
        elif action == "jump_bottom":
            if topic_count:
                self.help_modal_cursor = topic_count - 1

    def _handle_theme_modal_key(self, key: int | str) -> None:
        count = len(self.theme_manager.palettes)
        if not count:
            self.show_theme_modal = False
            return
        action = self.keymap.resolve("theme_modal", key)
        if action == "cancel":
            self.theme_manager.palette_idx = self._theme_orig_idx
            self.theme_manager.color_enabled = self._theme_orig_color
            self.show_theme_modal = False
            self.theme_modal_offset = 0
        elif action == "apply":
            self.theme_manager.palette_idx = self.theme_modal_cursor
            self.show_theme_modal = False
            self.theme_modal_offset = 0
        elif action == "move_down":
            if self.theme_modal_cursor < count - 1:
                self.theme_modal_cursor += 1
                self.theme_manager.color_enabled = True
                self.theme_manager.palette_idx = self.theme_modal_cursor
        elif action == "move_up":
            if self.theme_modal_cursor > 0:
                self.theme_modal_cursor -= 1
                self.theme_manager.color_enabled = True
                self.theme_manager.palette_idx = self.theme_modal_cursor
        elif action == "page_down":
            self.theme_modal_cursor = min(count - 1, self.theme_modal_cursor + self.theme_modal_page)
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = self.theme_modal_cursor
        elif action == "page_up":
            self.theme_modal_cursor = max(0, self.theme_modal_cursor - self.theme_modal_page)
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = self.theme_modal_cursor
        elif action == "jump_top":
            self.theme_modal_cursor = 0
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = 0
        elif action == "jump_bottom":
            self.theme_modal_cursor = count - 1
            self.theme_manager.color_enabled = True
            self.theme_manager.palette_idx = count - 1
        elif action == "toggle_bw":
            self.theme_manager.toggle_color()

    def _handle_env_modal_key(self, key: int | str) -> None:
        action = self.keymap.resolve("env_modal", key)
        if action == "close":
            self.show_env_modal = False
            self.env_modal_offset = 0
        elif action == "scroll_down":
            self.env_modal_offset = min(self.env_modal_max_scroll, self.env_modal_offset + 1)
        elif action == "scroll_up":
            self.env_modal_offset = max(0, self.env_modal_offset - 1)
        elif action == "page_down":
            self.env_modal_offset = min(
                self.env_modal_max_scroll, self.env_modal_offset + self.env_modal_page
            )
        elif action == "page_up":
            self.env_modal_offset = max(0, self.env_modal_offset - self.env_modal_page)
        elif action == "jump_top":
            self.env_modal_offset = 0
        elif action == "jump_bottom":
            self.env_modal_offset = self.env_modal_max_scroll

    def _handle_detail_modal_key(self, key: int | str, visible_count: int) -> None:
        action = self.keymap.resolve("detail_modal", key)
        max_row = max(0, self.detail_modal_total_rows - 1) if self.detail_modal_total_rows > 0 else self.detail_modal_max_scroll
        if action == "close":
            self.show_modal = False
            self.detail_modal_cursor = 0
            self.detail_modal_offset = 0
        elif action == "row_down":
            if self.detail_modal_cursor < max_row:
                self.detail_modal_cursor += 1
            elif self.detail_modal_offset < self.detail_modal_max_scroll:
                self.detail_modal_offset += 1
        elif action == "row_up":
            if self.detail_modal_cursor > 0:
                self.detail_modal_cursor -= 1
            elif self.detail_modal_offset > 0:
                self.detail_modal_offset -= 1
        elif action == "next_job":
            if visible_count and self.selected < visible_count - 1:
                self.selected += 1
                self.detail_modal_cursor = 0
                self.detail_modal_offset = 0
        elif action == "prev_job":
            if self.selected > 0:
                self.selected -= 1
                self.detail_modal_cursor = 0
                self.detail_modal_offset = 0
        elif action == "page_down":
            self.detail_modal_offset = min(
                self.detail_modal_max_scroll, self.detail_modal_offset + self.detail_modal_page
            )
            self.detail_modal_cursor = min(max_row, self.detail_modal_cursor + self.detail_modal_page)
        elif action == "page_up":
            self.detail_modal_offset = max(0, self.detail_modal_offset - self.detail_modal_page)
            self.detail_modal_cursor = max(0, self.detail_modal_cursor - self.detail_modal_page)
        elif action == "jump_top":
            self.detail_modal_cursor = 0
            self.detail_modal_offset = 0
        elif action == "jump_bottom":
            self.detail_modal_cursor = max_row
            self.detail_modal_offset = self.detail_modal_max_scroll
        elif action == "toggle_bw":
            self.theme_manager.toggle_color()
        elif action == "theme_next":
            self.theme_manager.cycle_palette(1)
        elif action == "theme_prev":
            self.theme_manager.cycle_palette(-1)

    def _handle_filter_key(self, key: int | str) -> None:
        action = self.keymap.resolve("filter", key)
        if action == "cancel_filter":
            self.filter_text = ""
            self.filtering = False
            self.selected = 0
            self.offset = 0
        elif action == "confirm_filter":
            self.filtering = False
        elif action == "backspace":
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
        action = self.keymap.resolve("main", key)
        if action == "quit":
            return False
        if action == "move_down":
            if visible_count and self.selected < visible_count - 1:
                self.selected += 1
        elif action == "move_up":
            if self.selected > 0:
                self.selected -= 1
        elif action == "page_down":
            if visible_count:
                self.selected = min(visible_count - 1, self.selected + list_height)
        elif action == "page_up":
            self.selected = max(0, self.selected - list_height)
        elif action == "jump_top":
            self.selected = 0
        elif action == "jump_bottom":
            if visible_count:
                self.selected = visible_count - 1
        elif action == "start_filter":
            self.filtering = True
        elif action == "toggle_view":
            self.full_cron = not self.full_cron
            if self.audit_logger.verbose:
                self.audit_logger.log(
                    "view_toggle",
                    target="5-fields" if self.full_cron else "compact",
                    details="mode=tui",
                )
        elif action == "toggle_raw":
            self.raw_mode = not self.raw_mode
            if self.audit_logger.verbose:
                self.audit_logger.log(
                    "raw_toggle",
                    target="raw" if self.raw_mode else "clean",
                    details="mode=tui",
                )
        elif action == "open_env":
            self.env_modal_offset = 0
            self.show_env_modal = True
        elif action == "open_log":
            self._open_log_modal()
        elif action == "open_theme":
            self._theme_orig_idx = self.theme_manager.palette_idx
            self._theme_orig_color = self.theme_manager.color_enabled
            self.theme_modal_cursor = self.theme_manager.palette_idx
            self.theme_modal_offset = 0
            self.show_theme_modal = True
        elif action == "open_help":
            self.help_modal_cursor = 0
            self.help_modal_view = "list"
            self.help_modal_list_offset = 0
            self.help_modal_offset = 0
            self.show_help_modal = True
        elif action == "toggle_bw":
            self.theme_manager.toggle_color()
        elif action == "theme_next":
            self.theme_manager.cycle_palette(1)
        elif action == "theme_prev":
            self.theme_manager.cycle_palette(-1)
        elif action == "cycle_sort":
            self.sort_idx = (self.sort_idx + 1) % len(self.SORT_MODES)
            self.selected = 0
            self.offset = 0
        elif action == "cycle_preset_next":
            name = self.cycle_preset(1)
            self.status_msg = f"Layout preset: {name}"
            self.status_is_error = False
        elif action == "cycle_preset_prev":
            name = self.cycle_preset(-1)
            self.status_msg = f"Layout preset: {name}"
            self.status_is_error = False
        elif action == "quick_backup":
            ok, msg = self._create_tui_backup(message="quick TUI snapshot")
            self.status_msg = msg
            self.status_is_error = not ok
        elif action == "open_backup":
            self._open_backup_modal()
        elif action == "save_config":
            self._save_preferences()
        elif action == "open_detail":
            if visible_count:
                self.detail_modal_cursor = 0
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
            preset=self.current_preset_name,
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
            details=f"theme={cfg.theme} preset={cfg.preset} sort={cfg.sort}",
        )
        self._refresh_dashboard_meta()
        self.status_msg = msg
        self.status_is_error = not ok

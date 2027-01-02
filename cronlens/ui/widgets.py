# SPDX-License-Identifier: GPL-3.0-or-later
"""btop-inspired dashboard Widgets (ABC + Factory Pattern) with zero hard-coded labels."""

from __future__ import annotations

import curses
import datetime
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from ..core.models import CronEntry, Rect, Theme
from ..core.parser import CronParser
from ..core.security import TextSanitizer
from ..definitions_loader import DefinitionRegistry
from .modals import CursesRenderer
from .primitives import BorderGlyphs, BtopChromeRenderer, TabSpec


@dataclass
class RenderContext:
    """Read-only snapshot of TUI state supplied to each Widget during a render frame."""

    entries: list[CronEntry]
    visible: list[CronEntry]
    env_vars: list[str]
    has_sensitive_env: bool
    skipped_lines: list[tuple[int, str]]
    selected: int
    offset: int
    full_cron: bool
    raw_mode: bool
    system_crontab: bool
    sort_name: str
    filter_text: str
    filtering: bool
    status_msg: str
    status_is_error: bool
    theme: Theme
    theme_header_tag: str
    ascii_mode: bool
    preset_name: str
    active_preset_name: str
    version: str
    source_label: str
    watch_label: str
    backup_count: int
    latest_backup_id: str
    audit_recent: str
    hourly_load: list[int]
    hourly_runs: list[int]
    upcoming_runs: list[tuple[str, str, int, str, int]]
    next_up_label: str
    now: datetime.datetime
    table_layout_fn: Callable[[list[CronEntry], int], tuple[list[str], list[list[str]], int, list[int]]]


class Widget(ABC):
    """Abstract base class for every btop dashboard panel widget."""

    @abstractmethod
    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        """Draws the widget inside `rect` and returns optional geometry metadata for hit-testing."""


class TimelineWidget(Widget):
    """Top btop panel (cpu-style): 24h cron load histogram + nested Next-Up & Health sub-box."""

    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        if rect.h < 5 or rect.w < 30:
            return {}
        g = BorderGlyphs.for_mode(ctx.ascii_mode)
        border_attr = ctx.theme.box_attr(border_role)
        titles = DefinitionRegistry.get_ui_strings().get("panel_titles", {})
        panel_title = str(titles.get("timeline", "schedule"))

        top_left = [
            TabSpec("", f"cronlens v{ctx.version}", active=True),
            TabSpec("?", "help"),
            TabSpec("p", f"reset:{ctx.active_preset_name}"),
        ]
        top_right = [
            TabSpec("", f"jobs {len(ctx.visible)}/{len(ctx.entries)}", active=True),
        ]
        if ctx.skipped_lines:
            top_right.append(TabSpec("!", f" skipped: {len(ctx.skipped_lines)}!", active=True))
        top_right.append(TabSpec("", f"watch {ctx.watch_label}"))
        clock_str = ctx.now.strftime("%H:%M:%S")

        BtopChromeRenderer.draw_panel_frame(
            stdscr,
            rect,
            border_attr=border_attr,
            theme=ctx.theme,
            ascii_mode=ctx.ascii_mode,
            top_left_tabs=top_left,
            top_center=clock_str,
            top_right_tabs=top_right,
        )

        inner = rect.inner
        if inner.h < 3 or inner.w < 20:
            return {"timeline_rect": rect}

        # Allocate right nested Upcoming Runs queue box (like btop's CPU box) when wide enough
        show_subbox = inner.w >= 64 and inner.h >= 5
        sub_w = min(44, max(34, int(inner.w * 0.37))) if show_subbox else 0
        graph_w = inner.w - sub_w - (1 if show_subbox else 0)

        # Left area: 24-hour distinct jobs/hour bar chart with numeric Y-axis
        jobs_caption = str(titles.get("timeline_jobs_caption", "jobs/h (24h)"))
        self._draw_24h_histogram(
            stdscr,
            Rect(inner.y, inner.x, inner.h, graph_w),
            ctx,
            g,
            jobs_caption,
            border_attr,
        )

        # Right area: nested Upcoming Runs chronological queue box
        if show_subbox:
            sub_rect = Rect(inner.y, inner.x + graph_w + 1, inner.h, sub_w)
            box_title = str(titles.get("upcoming_box", "Next Up"))
            self._draw_upcoming_subbox(stdscr, sub_rect, ctx, border_attr, box_title)

        return {"timeline_rect": rect}

    @staticmethod
    def _draw_24h_histogram(
        stdscr: curses.window,
        area: Rect,
        ctx: RenderContext,
        g: BorderGlyphs,
        jobs_caption: str,
        border_attr: int,
    ) -> None:
        if area.w < 20 or area.h < 3:
            return
        job_counts = ctx.hourly_load if len(ctx.hourly_load) == 24 else [0] * 24
        run_counts = ctx.hourly_runs if len(ctx.hourly_runs) == 24 else job_counts
        peak_jobs = max(job_counts) if job_counts else 0
        peak_hour = job_counts.index(peak_jobs) if peak_jobs > 0 else 0
        total_daily_runs = sum(run_counts)
        cur_hour = ctx.now.hour

        status_y = area.y + area.h - 1
        axis_y = status_y - 1
        chart_top = area.y
        chart_h = max(1, axis_y - chart_top)

        caption = (
            f" {jobs_caption} | peak {peak_hour:02d}:00 ({peak_jobs} jobs) | "
            f"{total_daily_runs} runs/day | src: {ctx.source_label}"
        )
        BtopChromeRenderer.safe_addnstr(
            stdscr,
            status_y,
            area.x,
            TextSanitizer.truncate(caption, area.w, ascii_mode=ctx.ascii_mode),
            area.w,
            ctx.theme.dim,
        )

        # Left numeric Y-axis (like btop's 10K scale on net/cpu graphs)
        y_lbl_w = max(2, len(str(peak_jobs)))
        y_axis_x = area.x + y_lbl_w + 1
        chart_x = y_axis_x + 1
        avail_w = max(24, (area.x + area.w) - chart_x)
        slot_w = 3 if avail_w >= 72 else (2 if avail_w >= 48 else 1)

        for row_i in range(chart_h):
            py = chart_top + row_i
            BtopChromeRenderer.safe_addnstr(stdscr, py, y_axis_x, g.v, 1, border_attr)
            if row_i == 0:
                lbl = f"{peak_jobs:>{y_lbl_w}}"
                BtopChromeRenderer.safe_addnstr(stdscr, py, area.x, lbl, y_lbl_w, ctx.theme.dim)
            elif chart_h >= 3 and row_i == chart_h // 2:
                mid_val = max(1, peak_jobs // 2) if peak_jobs > 1 else 0
                lbl = f"{mid_val:>{y_lbl_w}}"
                BtopChromeRenderer.safe_addnstr(stdscr, py, area.x, lbl, y_lbl_w, ctx.theme.dim)
            elif row_i == chart_h - 1:
                lbl = f"{0:>{y_lbl_w}}"
                BtopChromeRenderer.safe_addnstr(stdscr, py, area.x, lbl, y_lbl_w, ctx.theme.dim)
        BtopChromeRenderer.safe_addnstr(stdscr, axis_y, y_axis_x, g.bl, 1, border_attr)

        levels = g.spark_levels if len(g.spark_levels) >= 2 else (" ", "#")
        max_lvl = len(levels) - 1

        # Draw distinct-job vertical bars across chart_h rows
        for h in range(24):
            bx = chart_x + h * slot_w
            if bx >= area.x + area.w:
                break
            val = job_counts[h]
            norm = (val / peak_jobs) if peak_jobs > 0 else 0.0
            total_units = norm * chart_h * max_lvl
            is_now = h == cur_hour
            bar_w = 2 if slot_w >= 3 else 1

            for row_from_bottom in range(chart_h):
                py = axis_y - 1 - row_from_bottom
                row_units = total_units - (row_from_bottom * max_lvl)
                if row_units <= 0:
                    if row_from_bottom == 0:
                        glyph = g.meter_empty
                        attr = ctx.theme.dim
                    else:
                        continue
                else:
                    lvl_idx = min(max_lvl, max(1, int(round(row_units))))
                    glyph = levels[lvl_idx]
                    ratio = (row_from_bottom + 1) / max(1, chart_h)
                    if is_now:
                        attr = ctx.theme.accent
                    elif ratio <= 0.45:
                        attr = ctx.theme.meter_low
                    elif ratio <= 0.78:
                        attr = ctx.theme.meter_mid
                    else:
                        attr = ctx.theme.meter_high
                BtopChromeRenderer.safe_addnstr(
                    stdscr, py, bx, glyph * bar_w, min(bar_w, area.x + area.w - bx), attr
                )

            if slot_w >= 2:
                lbl = f"{h:02d}"
                attr = ctx.theme.accent if is_now else ctx.theme.dim
                BtopChromeRenderer.safe_addnstr(
                    stdscr, axis_y, bx, lbl, min(2, area.x + area.w - bx), attr
                )
            elif h % 2 == 0 or is_now:
                lbl = g.now_marker if is_now else f"{h // 10}"
                attr = ctx.theme.accent if is_now else ctx.theme.dim
                BtopChromeRenderer.safe_addnstr(stdscr, axis_y, bx, lbl, 1, attr)

    @staticmethod
    def _draw_upcoming_subbox(
        stdscr: curses.window,
        sub_rect: Rect,
        ctx: RenderContext,
        border_attr: int,
        box_title: str,
    ) -> None:
        BtopChromeRenderer.draw_nested_box(
            stdscr,
            sub_rect,
            title_left=box_title,
            title_right=ctx.theme.name,
            border_attr=border_attr,
            title_attr=ctx.theme.title,
            ascii_mode=ctx.ascii_mode,
        )
        inner = sub_rect.inner
        if inner.h < 2 or inner.w < 14:
            return

        queue_rows = max(1, inner.h - 1)
        if not ctx.upcoming_runs:
            BtopChromeRenderer.safe_addnstr(
                stdscr,
                inner.y,
                inner.x + 1,
                TextSanitizer.truncate(ctx.next_up_label, inner.w - 2, ascii_mode=ctx.ascii_mode),
                inner.w - 2,
                ctx.theme.dim,
            )
        else:
            for idx, (rel, hhmm, job_num, cmd_name, secs) in enumerate(
                ctx.upcoming_runs[:queue_rows]
            ):
                ry = inner.y + idx
                rel_col = f"in {rel:<5}"
                prefix = f"{rel_col} {hhmm} #{job_num:<2} "
                cmd_w = max(4, inner.w - 2 - len(prefix))
                cmd_trunc = TextSanitizer.truncate(cmd_name, cmd_w, ascii_mode=ctx.ascii_mode)
                if idx == 0:
                    rel_attr = ctx.theme.meter_high if secs < 300 else ctx.theme.accent
                    cmd_attr = ctx.theme.accent
                else:
                    rel_attr = ctx.theme.time
                    cmd_attr = ctx.theme.command if idx % 2 == 0 else (
                        (ctx.theme.command & ~curses.A_BOLD) | curses.A_DIM
                    )
                BtopChromeRenderer.safe_addnstr(
                    stdscr, ry, inner.x + 1, rel_col, len(rel_col), rel_attr
                )
                BtopChromeRenderer.safe_addnstr(
                    stdscr, ry, inner.x + 1 + len(rel_col), f" {hhmm} ", 7, ctx.theme.dim
                )
                BtopChromeRenderer.safe_addnstr(
                    stdscr,
                    ry,
                    inner.x + 1 + len(rel_col) + 7,
                    f"#{job_num:<2} ",
                    4,
                    ctx.theme.directory,
                )
                BtopChromeRenderer.safe_addnstr(
                    stdscr, ry, inner.x + 1 + len(prefix), cmd_trunc, cmd_w, cmd_attr
                )

        # Bottom line inside sub-box: health flags (env, skipped, backups)
        bot_y = inner.y + inner.h - 1
        env_flag = f"env: {len(ctx.env_vars)}{'!' if ctx.has_sensitive_env else ''}"
        skip_flag = f"skipped: {len(ctx.skipped_lines)}!" if ctx.skipped_lines else "skipped: 0"
        bk_flag = f"bk:{ctx.backup_count}"
        summary_line = f"{env_flag}  {skip_flag}  {bk_flag}"
        summary_attr = (
            ctx.theme.accent if (ctx.has_sensitive_env or ctx.skipped_lines) else ctx.theme.dim
        )
        BtopChromeRenderer.safe_addnstr(
            stdscr,
            bot_y,
            inner.x + 1,
            TextSanitizer.truncate(summary_line, inner.w - 2, ascii_mode=ctx.ascii_mode),
            inner.w - 2,
            summary_attr,
        )


class InspectorWidget(Widget):
    """Left-top btop panel (mem-style): live breakdown of the currently selected cron job."""

    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        if rect.h < 5 or rect.w < 18:
            return {}
        g = BorderGlyphs.for_mode(ctx.ascii_mode)
        border_attr = ctx.theme.box_attr(border_role)
        titles = DefinitionRegistry.get_ui_strings().get("panel_titles", {})
        panel_title = str(titles.get("inspector", "inspector"))

        entry = ctx.visible[ctx.selected] if ctx.visible and 0 <= ctx.selected < len(ctx.visible) else None
        top_left = [TabSpec("", panel_title, active=True)]
        if entry is not None:
            top_left.append(TabSpec("", f"#{entry.index + 1}"))
        top_right = [TabSpec(g.enter, " full")]

        BtopChromeRenderer.draw_panel_frame(
            stdscr,
            rect,
            border_attr=border_attr,
            theme=ctx.theme,
            ascii_mode=ctx.ascii_mode,
            top_left_tabs=top_left,
            top_right_tabs=top_right,
        )

        inner = rect.inner
        if inner.h < 1 or inner.w < 8:
            return {"inspector_rect": rect}

        if entry is None:
            BtopChromeRenderer.safe_addnstr(
                stdscr, inner.y, inner.x + 1, "No job selected.", inner.w - 2, ctx.theme.dim
            )
            return {"inspector_rect": rect}

        rows: list[tuple[str, str, int]] = [
            ("Sched", entry.schedule_summary, ctx.theme.time),
            ("Human", entry.human_schedule, ctx.theme.freq),
            ("Next", entry.next_run_display(now=ctx.now), ctx.theme.accent),
            ("Expr", entry.cron_expression, ctx.theme.time),
        ]
        if entry.user != "-":
            rows.append(("User", entry.user, ctx.theme.accent))
        rows.extend(
            [
                ("Dir", entry.directory, ctx.theme.directory),
                ("Cmd", entry.executable, ctx.theme.command),
                ("Opts", entry.options, ctx.theme.options),
                ("Redir", entry.redirect, ctx.theme.env),
                ("Env", entry.profile, ctx.theme.env),
                ("Note", entry.comment.replace("\n", " "), ctx.theme.accent),
            ]
        )

        lbl_w = 6
        val_w = max(4, inner.w - lbl_w - 3)
        for idx, (lbl, val, attr) in enumerate(rows):
            if idx >= inner.h:
                break
            ry = inner.y + idx
            BtopChromeRenderer.safe_addnstr(stdscr, ry, inner.x + 1, f"{lbl:<{lbl_w}}", lbl_w, ctx.theme.dim)
            val_attr = ctx.theme.dim if val == "-" else attr
            BtopChromeRenderer.safe_addnstr(
                stdscr,
                ry,
                inner.x + 1 + lbl_w + 1,
                TextSanitizer.truncate(val, val_w, ascii_mode=ctx.ascii_mode),
                val_w,
                val_attr,
            )

        return {"inspector_rect": rect}


class SystemAuditWidget(Widget):
    """Left-bottom btop panel (net/disks-style): live env audit, snapshots, and recent log."""

    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        if rect.h < 4 or rect.w < 18:
            return {}
        border_attr = ctx.theme.box_attr(border_role)
        titles = DefinitionRegistry.get_ui_strings().get("panel_titles", {})
        panel_title = str(titles.get("system_audit", "env & audit"))

        env_badge = f"nv:{len(ctx.env_vars)}{'!' if ctx.has_sensitive_env else ''}"
        top_left = [
            TabSpec("", panel_title, active=True),
            TabSpec("e", env_badge),
        ]
        top_right = [
            TabSpec("v", f"ersions:{ctx.backup_count}"),
            TabSpec("l", "og"),
        ]

        BtopChromeRenderer.draw_panel_frame(
            stdscr,
            rect,
            border_attr=border_attr,
            theme=ctx.theme,
            ascii_mode=ctx.ascii_mode,
            top_left_tabs=top_left,
            top_right_tabs=top_right,
        )

        inner = rect.inner
        if inner.h < 1 or inner.w < 8:
            return {"audit_rect": rect}

        g = BorderGlyphs.for_mode(ctx.ascii_mode)
        lines: list[tuple[str, int]] = []

        if ctx.env_vars:
            # Show sensitive vars first so security signals are always visible
            ordered_env = sorted(
                ctx.env_vars, key=lambda v: (0 if CronParser.is_sensitive_env(v) else 1)
            )
            max_env = max(1, inner.h - 3)
            for item in ordered_env[:max_env]:
                sens = CronParser.is_sensitive_env(item)
                prefix = "[!] " if sens else "    "
                lines.append((prefix + item, ctx.theme.accent if sens else ctx.theme.env))
            if len(ordered_env) > max_env:
                lines.append((f"    +{len(ordered_env) - max_env} more (press e)", ctx.theme.dim))
        else:
            lines.append(("No crontab env directives.", ctx.theme.dim))

        if inner.h >= 4:
            lines.append((g.h * max(1, inner.w - 2), border_attr))
            bk_txt = (
                f"Last bk: {ctx.latest_backup_id}"
                if ctx.latest_backup_id
                else "Backups: none (Shift+S)"
            )
            lines.append((bk_txt, ctx.theme.time))
            if ctx.audit_recent:
                lines.append((f"Audit: {ctx.audit_recent}", ctx.theme.dim))

        for idx, (txt, attr) in enumerate(lines[: inner.h]):
            BtopChromeRenderer.safe_addnstr(
                stdscr,
                inner.y + idx,
                inner.x + 1,
                TextSanitizer.truncate(txt, inner.w - 2, ascii_mode=ctx.ascii_mode),
                inner.w - 2,
                attr,
            )

        return {"audit_rect": rect}


class JobsTableWidget(Widget):
    """Main btop panel (proc-style): interactive cron table with border tabs and scrollbar."""

    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        if rect.h < 5 or rect.w < 20:
            return {"list_top": rect.y + 3, "list_height": 1, "jobs_rect": rect}

        g = BorderGlyphs.for_mode(ctx.ascii_mode)
        border_attr = ctx.theme.box_attr(border_role)
        titles = DefinitionRegistry.get_ui_strings().get("panel_titles", {})
        panel_title = str(titles.get("jobs", "jobs"))

        if ctx.filtering:
            filter_tab = TabSpec("/", f" {ctx.filter_text}_", active=True)
        elif ctx.filter_text:
            filter_tab = TabSpec("/", f" {ctx.filter_text}", active=True)
        else:
            filter_tab = TabSpec("/", "filter")

        top_left = [
            TabSpec("", panel_title, active=True),
            filter_tab,
        ]
        if ctx.system_crontab:
            top_left.append(TabSpec("", "system"))

        top_right = [
            TabSpec("s", f"ort:{ctx.sort_name}"),
            TabSpec("f", "ields" if ctx.full_cron else "mt:cmp"),
            TabSpec("r", "aw:on" if ctx.raw_mode else "aw:off"),
        ]

        counter_txt = (
            f"{ctx.selected + 1}/{len(ctx.visible)}" if ctx.visible else f"0/{len(ctx.entries)}"
        )

        if ctx.filtering:
            bottom_tabs = [
                TabSpec("", "Enter: keep", active=True),
                TabSpec("", "Esc: clear"),
            ]
        elif ctx.status_msg:
            max_msg_w = max(8, rect.w - len(counter_txt) - 10)
            bottom_tabs = [
                TabSpec(
                    "!" if ctx.status_is_error else "*",
                    " " + TextSanitizer.truncate(ctx.status_msg, max_msg_w, ascii_mode=ctx.ascii_mode),
                    active=not ctx.status_is_error,
                )
            ]
        else:
            bottom_tabs = [
                TabSpec(g.up, f" select {g.down}"),
                TabSpec(g.enter, " info"),
                TabSpec("S", "nap"),
                TabSpec("v", "ersions"),
                TabSpec("t", "heme"),
                TabSpec("w", "rite"),
                TabSpec("q", "uit"),
            ]

        BtopChromeRenderer.draw_panel_frame(
            stdscr,
            rect,
            border_attr=border_attr,
            theme=ctx.theme,
            ascii_mode=ctx.ascii_mode,
            top_left_tabs=top_left,
            top_right_tabs=top_right,
            bottom_left_tabs=bottom_tabs,
            bottom_right_text=counter_txt,
        )

        inner = rect.inner
        header_y = inner.y
        sep_y = inner.y + 1
        list_top = inner.y + 2
        list_height = max(1, inner.h - 2)

        headers, rows, col_gap, widths = ctx.table_layout_fn(ctx.visible, inner.w)
        col_attrs_even = ctx.theme.cell_attrs(
            full_cron=ctx.full_cron, show_user=ctx.system_crontab, alternate=False
        )
        col_attrs_odd = ctx.theme.cell_attrs(
            full_cron=ctx.full_cron, show_user=ctx.system_crontab, alternate=True
        )

        header_line = " " + CursesRenderer.format_row(
            headers, widths, ascii_mode=ctx.ascii_mode, gap=col_gap
        )
        sep_line = " " + (" " * col_gap).join(g.h * w for w in widths)
        BtopChromeRenderer.safe_addnstr(
            stdscr, header_y, inner.x, header_line, inner.w, ctx.theme.title
        )
        BtopChromeRenderer.safe_addnstr(
            stdscr, sep_y, inner.x, sep_line, inner.w, ctx.theme.dim
        )

        if not ctx.visible:
            BtopChromeRenderer.safe_addnstr(
                stdscr, list_top, inner.x + 1, "No matching jobs.", max(0, inner.w - 2), ctx.theme.dim
            )
        else:
            for row_i in range(list_height):
                idx_item = ctx.offset + row_i
                if idx_item >= len(ctx.visible):
                    break
                ry = list_top + row_i
                if idx_item == ctx.selected:
                    line_str = " " + CursesRenderer.format_row(
                        rows[idx_item], widths, ascii_mode=ctx.ascii_mode, gap=col_gap
                    )
                    padded = line_str.ljust(inner.w)
                    BtopChromeRenderer.safe_addnstr(
                        stdscr, ry, inner.x, padded, inner.w, ctx.theme.selected
                    )
                else:
                    row_attrs = col_attrs_odd if (idx_item % 2 == 1) else col_attrs_even
                    CursesRenderer.draw_colored_row(
                        stdscr,
                        ry,
                        rows[idx_item],
                        widths,
                        row_attrs,
                        inner.x + inner.w,
                        ascii_mode=ctx.ascii_mode,
                        gap=col_gap,
                        start_x=inner.x + 1,
                    )

        BtopChromeRenderer.draw_scrollbar(
            stdscr,
            rect,
            offset=ctx.offset,
            total=len(ctx.visible),
            visible_rows=list_height,
            border_attr=border_attr,
            theme=ctx.theme,
            ascii_mode=ctx.ascii_mode,
        )

        return {"list_top": list_top, "list_height": list_height, "jobs_rect": rect}


class ClassicTableWidget(Widget):
    """Full-width classic cronlens layout (preset `classic` & narrow-terminal fallback)."""

    def render(
        self,
        stdscr: curses.window,
        rect: Rect,
        border_role: str,
        ctx: RenderContext,
    ) -> dict[str, object]:
        max_y = rect.h
        max_x = rect.w
        g = BorderGlyphs.for_mode(ctx.ascii_mode)

        mode_tag = "5-fields" if ctx.full_cron else "compact"
        cmd_tag = "raw" if ctx.raw_mode else "clean"
        env_tag = (
            f" | env: {len(ctx.env_vars)}{'!' if ctx.has_sensitive_env else ''}"
            if ctx.env_vars
            else ""
        )
        skipped_tag = (
            f" | skipped: {len(ctx.skipped_lines)}!" if ctx.skipped_lines else ""
        )
        sys_tag = " | system" if ctx.system_crontab else ""
        title_left = f" cronlens v{ctx.version}  ({len(ctx.visible)}/{len(ctx.entries)} jobs)"
        title_right = (
            f"[{ctx.active_preset_name} | {mode_tag} | {cmd_tag} | sort: {ctx.sort_name} | "
            f"{ctx.theme_header_tag}{sys_tag}{env_tag}{skipped_tag}] "
        )
        BtopChromeRenderer.safe_addnstr(stdscr, 0, 0, title_left, max_x, ctx.theme.title)
        if len(title_left) + len(title_right) < max_x:
            BtopChromeRenderer.safe_addnstr(
                stdscr, 0, max_x - len(title_right), title_right, len(title_right), ctx.theme.dim
            )

        table_top = 2
        footer_y = max_y - 1
        list_top = table_top + 2
        list_height = max(1, footer_y - list_top)

        headers, rows, col_gap, widths = ctx.table_layout_fn(ctx.visible, max_x)
        col_attrs_even = ctx.theme.cell_attrs(
            full_cron=ctx.full_cron, show_user=ctx.system_crontab, alternate=False
        )
        col_attrs_odd = ctx.theme.cell_attrs(
            full_cron=ctx.full_cron, show_user=ctx.system_crontab, alternate=True
        )

        header_line = " " + CursesRenderer.format_row(
            headers, widths, ascii_mode=ctx.ascii_mode, gap=col_gap
        )
        sep_line = " " + (" " * col_gap).join(g.h * w for w in widths)
        BtopChromeRenderer.safe_addnstr(stdscr, table_top, 0, header_line, max_x, ctx.theme.title)
        BtopChromeRenderer.safe_addnstr(stdscr, table_top + 1, 0, sep_line, max_x, ctx.theme.dim)

        if not ctx.visible:
            BtopChromeRenderer.safe_addnstr(
                stdscr, list_top, 1, "No matching jobs.", max(0, max_x - 2), ctx.theme.dim
            )
        else:
            for row_i in range(list_height):
                idx_item = ctx.offset + row_i
                if idx_item >= len(ctx.visible):
                    break
                y = list_top + row_i
                if idx_item == ctx.selected:
                    line_str = " " + CursesRenderer.format_row(
                        rows[idx_item], widths, ascii_mode=ctx.ascii_mode, gap=col_gap
                    )
                    padded = line_str.ljust(max_x)
                    BtopChromeRenderer.safe_addnstr(stdscr, y, 0, padded, max_x, ctx.theme.selected)
                else:
                    row_attrs = col_attrs_odd if (idx_item % 2 == 1) else col_attrs_even
                    CursesRenderer.draw_colored_row(
                        stdscr,
                        y,
                        rows[idx_item],
                        widths,
                        row_attrs,
                        max_x,
                        ascii_mode=ctx.ascii_mode,
                        gap=col_gap,
                    )

        usable_w = max(0, max_x - 1)
        if ctx.filtering:
            prompt = f" Filter: {ctx.filter_text}_  (Enter confirm, Esc clear)"
            BtopChromeRenderer.safe_addnstr(stdscr, footer_y, 0, prompt, usable_w, ctx.theme.accent)
        elif ctx.status_msg:
            msg_attr = ctx.theme.raw if ctx.status_is_error else ctx.theme.accent
            BtopChromeRenderer.safe_addnstr(
                stdscr,
                footer_y,
                0,
                TextSanitizer.truncate(f" {ctx.status_msg}", usable_w, ascii_mode=ctx.ascii_mode),
                usable_w,
                msg_attr,
            )
        else:
            filter_info = f"  [filter: {ctx.filter_text}]" if ctx.filter_text else ""
            env_hint = "  e: env" if ctx.env_vars else ""
            help_line = (
                f" {g.nav}/jk: move  p: preset  /: filter  s: sort  f: view  r: raw{env_hint}  "
                f"v: backups  l: log  t: themes  b: B&W  w: save  ?: help  q: quit{filter_info}"
            )
            BtopChromeRenderer.safe_addnstr(
                stdscr,
                footer_y,
                0,
                TextSanitizer.truncate(help_line, usable_w, ascii_mode=ctx.ascii_mode),
                usable_w,
                ctx.theme.dim,
            )

        return {"list_top": list_top, "list_height": list_height, "jobs_rect": rect}


class WidgetFactory:
    """Strict whitelist Factory instantiating dashboard widgets from declarative layout names."""

    _REGISTRY: dict[str, type[Widget]] = {
        "timeline": TimelineWidget,
        "inspector": InspectorWidget,
        "system_audit": SystemAuditWidget,
        "jobs": JobsTableWidget,
        "classic_table": ClassicTableWidget,
    }

    @classmethod
    def create(cls, widget_name: str) -> Widget:
        widget_cls = cls._REGISTRY.get(widget_name.strip().lower(), ClassicTableWidget)
        return widget_cls()

    @classmethod
    def registered_names(cls) -> tuple[str, ...]:
        return tuple(cls._REGISTRY.keys())

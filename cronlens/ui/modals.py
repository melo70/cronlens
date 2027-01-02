# SPDX-License-Identifier: GPL-3.0-or-later
"""Stateless curses table formatting and 7 centered scrollable modal dialogs (CursesRenderer)."""

from __future__ import annotations

import curses
import textwrap

from ..core.models import BackupRecord, ColorPalette, CronEntry, HelpTopic, Theme
from ..core.parser import CronParser
from ..core.security import TextSanitizer
from ..definitions_loader import DefinitionRegistry
from ..services.audit_logger import AuditLogger
from .primitives import BorderGlyphs, BtopChromeRenderer


class CursesRenderer:
    """Stateless curses drawing primitives for tables, boxes, and modal windows."""

    last_modal_rect: tuple[int, int, int, int] | None = None
    last_detail_total_rows: int = 0
    last_detail_body_offset_y: int = 2
    last_help_list_offset_y: int = 2

    @staticmethod
    def safe_addnstr(
        win: curses.window,
        y: int,
        x: int,
        text: str,
        max_len: int,
        attr: int = 0,
    ) -> None:
        BtopChromeRenderer.safe_addnstr(win, y, x, text, max_len, attr)

    @classmethod
    def draw_box(
        cls,
        win: curses.window,
        height: int,
        width: int,
        ascii_mode: bool,
        attr: int = 0,
    ) -> None:
        BtopChromeRenderer.draw_box(win, height, width, ascii_mode=ascii_mode, attr=attr)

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
        start_x: int = 1,
    ) -> None:
        x = start_x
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
        cursor_idx: int | None = None,
    ) -> tuple[int, int, int]:
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34:
            cls.last_detail_total_rows = 0
            return 0, 0, 1

        g = BorderGlyphs.for_mode(ascii_mode)
        modal_strings = DefinitionRegistry.get_ui_strings().get("modal_strings", {})
        empty_comment_hint = str(
            modal_strings.get(
                "empty_comment_hint",
                "(no comment — tip: add a # comment above this job in crontab)",
            )
        )
        job_nav = str(
            modal_strings.get(
                "job_nav_ascii" if ascii_mode else "job_nav_unicode",
                "Lt/Rt" if ascii_mode else "←→",
            )
        )

        fields: list[tuple[str, str, int]] = [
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
                ("Cron line", entry.raw_line, theme.raw),
            ]
        )

        label_w = max(len(lbl) for lbl, _, _ in fields)
        modal_w = min(max(60, max_x - 8), 90, max_x - 2)
        inner_w = modal_w - 4
        # Column layout inside win: [2..2+label_w) label, [2+label_w] ' ', [2+label_w+1] g.v, [2+label_w+2] ' ', [2+label_w+3..) value
        sep_x = 2 + label_w + 1
        val_x = sep_x + 2
        val_w = max(12, modal_w - 2 - val_x)

        # Build structured header: Job # + Comment (or italic tip when empty)
        header_rows: list[tuple[str, str, int, int]] = []
        header_rows.append((f"Job #{entry.index + 1}", pos_label, theme.title, theme.dim))

        comment_prefix = "Comment : "
        comment_w = max(12, inner_w - len(comment_prefix))
        italic_attr = getattr(curses, "A_ITALIC", 0)
        if entry.comment and entry.comment != "-":
            wrapped_comment: list[str] = []
            for sub in entry.comment.split("\n"):
                wrapped_comment.extend(
                    textwrap.wrap(
                        sub, width=comment_w, break_long_words=True, break_on_hyphens=False
                    )
                    or [sub]
                )
            for idx_c, chunk in enumerate(wrapped_comment[:3]):
                lead = comment_prefix if idx_c == 0 else (" " * len(comment_prefix))
                header_rows.append((lead, chunk, theme.dim, theme.accent))
        else:
            wrapped_tip = textwrap.wrap(
                empty_comment_hint,
                width=comment_w,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [empty_comment_hint]
            for idx_c, chunk in enumerate(wrapped_tip[:2]):
                lead = comment_prefix if idx_c == 0 else (" " * len(comment_prefix))
                header_rows.append((lead, chunk, theme.dim, theme.dim | italic_attr))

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

        # Vertical space: top border (1) + header_rows + divider (1) + content + blank (1) + footer (1) + bot border (1)
        chrome_rows = 1 + len(header_rows) + 1 + 3
        desired_h = len(rendered_lines) + chrome_rows
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)

        total_lines = len(rendered_lines)
        cls.last_detail_total_rows = total_lines
        body_start_y = 1 + len(header_rows) + 1
        cls.last_detail_body_offset_y = body_start_y
        max_content_rows = max(1, modal_h - chrome_rows)
        max_scroll = max(0, total_lines - max_content_rows)
        clamped_offset = max(0, min(scroll_offset, max_scroll))

        safe_cursor: int | None = None
        if cursor_idx is not None and total_lines > 0:
            safe_cursor = max(0, min(cursor_idx, total_lines - 1))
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_inspector)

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

            # Render structured header (Job # + Comment / italic tip)
            for h_idx, (left_txt, right_txt, l_attr, r_attr) in enumerate(header_rows):
                hy = 1 + h_idx
                if hy >= modal_h - 3:
                    break
                cls.safe_addnstr(win, hy, 2, left_txt, inner_w, l_attr)
                if right_txt:
                    rx = 2 + len(left_txt) + (2 if h_idx == 0 else 0)
                    rem = max(0, modal_w - 2 - rx)
                    cls.safe_addnstr(
                        win,
                        hy,
                        rx,
                        TextSanitizer.truncate(right_txt, rem, ascii_mode=ascii_mode),
                        rem,
                        r_attr,
                    )

            # Render btop horizontal header divider with T-junction above vertical column divider
            div_y = 1 + len(header_rows)
            if div_y < modal_h - 2:
                left_bar_len = max(0, sep_x - 1)
                right_bar_len = max(0, (modal_w - 1) - sep_x - 1)
                div_line = g.tee_l + (g.h * left_bar_len) + g.tee_t + (g.h * right_bar_len) + g.tee_r
                cls.safe_addnstr(win, div_y, 0, div_line, modal_w, theme.box_inspector)

            # Render spec rows with btop vertical divider `│` and optional row highlight
            visible_slice = rendered_lines[clamped_offset : clamped_offset + max_content_rows]
            for idx_line, (lbl, chunk, is_first, val_attr) in enumerate(visible_slice):
                y = body_start_y + idx_line
                if y >= modal_h - 2:
                    break
                row_abs = clamped_offset + idx_line
                if safe_cursor is not None and row_abs == safe_cursor:
                    lbl_cell = f"{lbl:<{label_w}}" if is_first else (" " * label_w)
                    val_cell = TextSanitizer.truncate(chunk, val_w, ascii_mode=ascii_mode)
                    full_row = f"{lbl_cell} {g.v} {val_cell}".ljust(inner_w)
                    cls.safe_addnstr(win, y, 2, full_row, inner_w, theme.selected)
                else:
                    if is_first:
                        cls.safe_addnstr(
                            win, y, 2, f"{lbl:<{label_w}}", label_w, val_attr or theme.accent
                        )
                    cls.safe_addnstr(win, y, sep_x, g.v, 1, theme.box_inspector)
                    effective_attr = theme.dim if chunk == "-" else val_attr
                    cls.safe_addnstr(win, y, val_x, chunk, val_w, effective_attr)

            footer_y = modal_h - 2
            nav_keys = g.nav
            footer_txt = (
                f"Esc/Enter/q: close  {nav_keys}/jk: row  {job_nav}: job  "
                f"PgUp/PgDn: page  b: B&W  c/C: theme"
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_audit)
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
                nav_keys = BorderGlyphs.for_mode(ascii_mode).nav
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_timeline)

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
                    row_attr = (
                        theme.accent
                        if (pal_idx == active_idx and color_enabled)
                        else theme.command
                    )
                    cls.safe_addnstr(
                        win,
                        y,
                        2,
                        TextSanitizer.truncate(line, inner_w, ascii_mode=ascii_mode),
                        inner_w,
                        row_attr,
                    )

            footer_y = modal_h - 2
            nav_keys = BorderGlyphs.for_mode(ascii_mode).nav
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
        """Loads all interactive Help topics from definitions/help_topics.json."""
        data = DefinitionRegistry.get_help_topics()
        topics: list[HelpTopic] = []
        for item in data.get("topics", []):
            if not isinstance(item, dict):
                continue
            keys = str(item.get("keys_ascii" if ascii_mode else "keys", item.get("keys", ""))).strip()
            if not keys:
                continue
            examples_raw = item.get("examples", [])
            examples = tuple(str(e) for e in examples_raw if isinstance(e, str) and e.strip())
            topics.append(
                HelpTopic(
                    keys=keys,
                    summary=str(item.get("summary", "")),
                    title=str(item.get("title", keys)),
                    description=str(item.get("description", "")),
                    related=str(item.get("related", "")),
                    examples=examples or ("Press Esc to close.",),
                )
            )
        return topics

    @classmethod
    def draw_help_modal(
        cls,
        stdscr: curses.window,
        ascii_mode: bool,
        theme: Theme,
        scroll_offset: int = 0,
        cursor_idx: int = 0,
        view_mode: str = "list",
        version: str = "",
    ) -> tuple[int, int, int]:
        from .. import __version__ as pkg_version

        ver_str = version or pkg_version
        max_y, max_x = stdscr.getmaxyx()
        if max_y < 10 or max_x < 34:
            return 0, 0, 1

        topics = cls.help_topics(ascii_mode=ascii_mode)
        if not topics:
            return 0, 0, 1
        nav_keys = BorderGlyphs.for_mode(ascii_mode).nav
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
                    detail_lines.append(
                        (f"{lead}{chunk}", theme.accent if i == 0 else theme.command)
                    )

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
                cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_jobs)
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

        g = BorderGlyphs.for_mode(ascii_mode)
        modal_strings = DefinitionRegistry.get_ui_strings().get("modal_strings", {})
        col_func = str(modal_strings.get("help_col_function", "Function"))
        col_desc = str(modal_strings.get("help_col_description", "Description"))

        key_w = max(len(col_func), *(len(t.keys) for t in topics))
        modal_w = min(max(66, max_x - 8), 88, max_x - 2)
        inner_w = modal_w - 4
        # Layout inside win: [2] ' ', [3..3+key_w) key, [3+key_w] ' ', [3+key_w+1] g.v, [3+key_w+2] ' ', [3+key_w+3..) desc
        sep_x = 3 + key_w + 1
        desc_x = sep_x + 2
        desc_w = max(14, modal_w - 2 - desc_x)

        total_lines = len(topics)
        # top border (1) + header row (1) + divider (1) + topics + blank (1) + footer (1) + bot border (1) = +6
        chrome_rows = 6
        desired_h = total_lines + chrome_rows
        modal_h = min(desired_h, max_y - 2)
        start_y = max(0, (max_y - modal_h) // 2)
        start_x = max(0, (max_x - modal_w) // 2)
        cls.last_modal_rect = (start_y, start_x, modal_h, modal_w)
        cls.last_help_list_offset_y = 3

        max_content_rows = max(1, modal_h - chrome_rows)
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_jobs)
            if max_scroll > 0:
                first_row = clamped_offset + 1
                last_row = min(total_lines, clamped_offset + max_content_rows)
                title = (
                    f" Keyboard Shortcuts — cronlens v{ver_str} "
                    f"({first_row}-{last_row}/{total_lines}) "
                )
            else:
                title = f" Keyboard Shortcuts — cronlens v{ver_str} "
            cls.safe_addnstr(
                win,
                0,
                2,
                TextSanitizer.truncate(title, modal_w - 4, ascii_mode=ascii_mode),
                modal_w - 4,
                theme.title,
            )

            # Column header row + btop cross-junction horizontal divider
            cls.safe_addnstr(win, 1, 3, f"{col_func:<{key_w}}", key_w, theme.title)
            cls.safe_addnstr(win, 1, sep_x, g.v, 1, theme.box_jobs)
            cls.safe_addnstr(
                win,
                1,
                desc_x,
                TextSanitizer.truncate(col_desc, desc_w, ascii_mode=ascii_mode),
                desc_w,
                theme.title,
            )
            left_bar_len = max(0, sep_x - 1)
            right_bar_len = max(0, (modal_w - 1) - sep_x - 1)
            div_line = g.tee_l + (g.h * left_bar_len) + g.cross + (g.h * right_bar_len) + g.tee_r
            cls.safe_addnstr(win, 2, 0, div_line, modal_w, theme.box_jobs)

            for row_i in range(max_content_rows):
                t_idx = clamped_offset + row_i
                if t_idx >= total_lines:
                    break
                topic = topics[t_idx]
                y = 3 + row_i
                desc_trunc = TextSanitizer.truncate(
                    topic.summary, desc_w, ascii_mode=ascii_mode
                )
                if t_idx == safe_cursor:
                    line = f" {topic.keys:<{key_w}} {g.v} {desc_trunc}"
                    padded = TextSanitizer.truncate(
                        line, inner_w, ascii_mode=ascii_mode
                    ).ljust(inner_w)
                    cls.safe_addnstr(win, y, 2, padded, inner_w, theme.selected)
                else:
                    cls.safe_addnstr(win, y, 3, f"{topic.keys:<{key_w}}", key_w, theme.accent)
                    cls.safe_addnstr(win, y, sep_x, g.v, 1, theme.box_jobs)
                    cls.safe_addnstr(win, y, desc_x, desc_trunc, desc_w, theme.command)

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
        nav_keys = BorderGlyphs.for_mode(ascii_mode).nav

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
                cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_audit)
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_audit)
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
            cls.draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.box_audit)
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

            nav_keys = BorderGlyphs.for_mode(ascii_mode).nav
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

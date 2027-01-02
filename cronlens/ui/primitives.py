# SPDX-License-Identifier: GPL-3.0-or-later
"""btop-style curses drawing primitives loaded from definitions/ui_strings.json."""

from __future__ import annotations

import curses
from dataclasses import dataclass

from ..core.models import Rect, Theme
from ..core.security import TextSanitizer
from ..definitions_loader import DefinitionRegistry


@dataclass(frozen=True)
class BorderGlyphs:
    """Unicode or ASCII glyph set loaded from definitions/ui_strings.json."""

    tl: str
    tr: str
    bl: str
    br: str
    h: str
    v: str
    tee_l: str
    tee_r: str
    tee_t: str
    tee_b: str
    cross: str
    tab_l: str
    tab_r: str
    b_tab_l: str
    b_tab_r: str
    nav: str
    up: str
    down: str
    enter: str
    scroll_up: str
    scroll_down: str
    scroll_thumb: str
    scroll_track: str
    meter_full: str
    meter_empty: str
    spark_levels: tuple[str, ...]
    now_marker: str
    ellipsis: str

    @classmethod
    def for_mode(cls, ascii_mode: bool) -> BorderGlyphs:
        epoch = DefinitionRegistry.cache_epoch()
        cache_key = (bool(ascii_mode), epoch)
        cached = _GLYPHS_CACHE.get(cache_key)
        if cached is not None:
            return cached
        ui = DefinitionRegistry.get_ui_strings()
        borders = ui.get("borders", {})
        key = "ascii" if ascii_mode else "unicode"
        raw = borders.get(key, {})
        if not isinstance(raw, dict):
            raw = {}
        if ascii_mode:
            spark = tuple(raw.get("spark_levels", [" ", ".", ":", "-", "=", "+", "*", "#", "@"]))
            glyphs = cls(
                tl=str(raw.get("tl", "+")),
                tr=str(raw.get("tr", "+")),
                bl=str(raw.get("bl", "+")),
                br=str(raw.get("br", "+")),
                h=str(raw.get("h", "-")),
                v=str(raw.get("v", "|")),
                tee_l=str(raw.get("tee_l", "+")),
                tee_r=str(raw.get("tee_r", "+")),
                tee_t=str(raw.get("tee_t", "+")),
                tee_b=str(raw.get("tee_b", "+")),
                cross=str(raw.get("cross", "+")),
                tab_l=str(raw.get("tab_l", "[")),
                tab_r=str(raw.get("tab_r", "]")),
                b_tab_l=str(raw.get("b_tab_l", "[")),
                b_tab_r=str(raw.get("b_tab_r", "]")),
                nav=str(raw.get("nav", "Up/Dn")),
                up=str(raw.get("up", "^")),
                down=str(raw.get("down", "v")),
                enter=str(raw.get("enter", "CR")),
                scroll_up=str(raw.get("scroll_up", "^")),
                scroll_down=str(raw.get("scroll_down", "v")),
                scroll_thumb=str(raw.get("scroll_thumb", "#")),
                scroll_track=str(raw.get("scroll_track", "|")),
                meter_full=str(raw.get("meter_full", "#")),
                meter_empty=str(raw.get("meter_empty", ".")),
                spark_levels=spark,
                now_marker=str(raw.get("now_marker", "^")),
                ellipsis=str(raw.get("ellipsis", "...")),
            )
        else:
            spark = tuple(raw.get("spark_levels", [" ", "▁", "▂", "▃", "▄", "▅", "▆", "▇", "█"]))
            glyphs = cls(
                tl=str(raw.get("tl", "╭")),
                tr=str(raw.get("tr", "╮")),
                bl=str(raw.get("bl", "╰")),
                br=str(raw.get("br", "╯")),
                h=str(raw.get("h", "─")),
                v=str(raw.get("v", "│")),
                tee_l=str(raw.get("tee_l", "├")),
                tee_r=str(raw.get("tee_r", "┤")),
                tee_t=str(raw.get("tee_t", "┬")),
                tee_b=str(raw.get("tee_b", "┴")),
                cross=str(raw.get("cross", "┼")),
                tab_l=str(raw.get("tab_l", "┐")),
                tab_r=str(raw.get("tab_r", "┌")),
                b_tab_l=str(raw.get("b_tab_l", "┘")),
                b_tab_r=str(raw.get("b_tab_r", "└")),
                nav=str(raw.get("nav", "↑↓")),
                up=str(raw.get("up", "↑")),
                down=str(raw.get("down", "↓")),
                enter=str(raw.get("enter", "↵")),
                scroll_up=str(raw.get("scroll_up", "▲")),
                scroll_down=str(raw.get("scroll_down", "▼")),
                scroll_thumb=str(raw.get("scroll_thumb", "█")),
                scroll_track=str(raw.get("scroll_track", "│")),
                meter_full=str(raw.get("meter_full", "■")),
                meter_empty=str(raw.get("meter_empty", "·")),
                spark_levels=spark,
                now_marker=str(raw.get("now_marker", "▲")),
                ellipsis=str(raw.get("ellipsis", "…")),
            )
        if len(_GLYPHS_CACHE) > 4:
            _GLYPHS_CACHE.clear()
        _GLYPHS_CACHE[cache_key] = glyphs
        return glyphs


_GLYPHS_CACHE: dict[tuple[bool, int], BorderGlyphs] = {}


@dataclass(frozen=True)
class TabSpec:
    """btop-style border tab chip: optional highlighted hotkey prefix + label text."""

    hotkey: str
    label: str
    active: bool = False

    @property
    def full_len(self) -> int:
        return len(self.hotkey) + len(self.label)


class BtopChromeRenderer:
    """Stateless btop-style drawing utilities (frames, hotkey border tabs, meters, scrollbars)."""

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
        g = BorderGlyphs.for_mode(ascii_mode)
        top_line = g.tl + (g.h * (width - 2)) + g.tr
        bot_line = g.bl + (g.h * (width - 2))
        cls.safe_addnstr(win, 0, 0, top_line, width, attr)
        for y in range(1, height - 1):
            cls.safe_addnstr(win, y, 0, g.v, 1, attr)
            cls.safe_addnstr(win, y, width - 1, g.v, 1, attr)
        cls.safe_addnstr(win, height - 1, 0, bot_line, width - 1, attr)
        if hasattr(win, "insstr"):
            try:
                win.insstr(height - 1, width - 1, g.br, attr)
            except (curses.error, ValueError):
                pass

    @classmethod
    def _draw_tab(
        cls,
        win: curses.window,
        y: int,
        x: int,
        max_x: int,
        tab: TabSpec,
        border_attr: int,
        theme: Theme,
        left_br: str,
        right_br: str,
    ) -> int:
        """Draws a single btop border tab `┐hotkey+label┌` and returns new cursor x."""
        total_need = tab.full_len + 2
        if x + total_need > max_x:
            return x
        cls.safe_addnstr(win, y, x, left_br, 1, border_attr)
        cx = x + 1
        if tab.hotkey:
            hk_attr = theme.hotkey | curses.A_BOLD
            cls.safe_addnstr(win, y, cx, tab.hotkey, len(tab.hotkey), hk_attr)
            cx += len(tab.hotkey)
        if tab.label:
            lbl_attr = theme.title if tab.active else (theme.command if not tab.hotkey else curses.A_BOLD)
            cls.safe_addnstr(win, y, cx, tab.label, len(tab.label), lbl_attr)
            cx += len(tab.label)
        cls.safe_addnstr(win, y, cx, right_br, 1, border_attr)
        return cx + 1

    @classmethod
    def draw_panel_frame(
        cls,
        win: curses.window,
        rect: Rect,
        border_attr: int,
        theme: Theme,
        ascii_mode: bool,
        top_left_tabs: list[TabSpec] | None = None,
        top_center: str = "",
        top_right_tabs: list[TabSpec] | None = None,
        bottom_left_tabs: list[TabSpec] | None = None,
        bottom_right_text: str = "",
    ) -> None:
        """Draws a btop-inspired rounded panel frame directly on `win` at `rect`."""
        if rect.h < 2 or rect.w < 4:
            return
        g = BorderGlyphs.for_mode(ascii_mode)
        max_y, max_x = win.getmaxyx()
        top_y = rect.y
        bot_y = rect.y + rect.h - 1
        left_x = rect.x
        right_x = rect.x + rect.w - 1

        # Top & bottom horizontal rules
        top_line = g.tl + (g.h * (rect.w - 2)) + g.tr
        cls.safe_addnstr(win, top_y, left_x, top_line, rect.w, border_attr)

        for y in range(top_y + 1, bot_y):
            cls.safe_addnstr(win, y, left_x, g.v, 1, border_attr)
            cls.safe_addnstr(win, y, right_x, g.v, 1, border_attr)

        # Avoid bottom-right terminal cell scroll error on stdscr
        if bot_y == max_y - 1 and right_x == max_x - 1:
            bot_line = g.bl + (g.h * (rect.w - 2))
            cls.safe_addnstr(win, bot_y, left_x, bot_line, rect.w - 1, border_attr)
            if hasattr(win, "insstr"):
                try:
                    win.insstr(bot_y, right_x, g.br, border_attr)
                except (curses.error, ValueError):
                    pass
        else:
            bot_line = g.bl + (g.h * (rect.w - 2)) + g.br
            cls.safe_addnstr(win, bot_y, left_x, bot_line, rect.w, border_attr)

        # Top-left tabs
        left_end = left_x + 2
        if top_left_tabs:
            cx = left_x + 2
            limit_x = right_x - 1
            for tab in top_left_tabs:
                nx = cls._draw_tab(win, top_y, cx, limit_x, tab, border_attr, theme, g.tab_l, g.tab_r)
                if nx == cx:
                    break
                cx = nx + 1
            left_end = cx

        # Top-right tabs (laid out right-to-left)
        right_start = right_x - 1
        if top_right_tabs:
            rx = right_x - 1
            for tab in reversed(top_right_tabs):
                need = tab.full_len + 2
                if rx - need <= left_end:
                    break
                rx -= need
                cls._draw_tab(win, top_y, rx, right_x, tab, border_attr, theme, g.tab_l, g.tab_r)
                rx -= 1
            right_start = rx

        # Top-center label (e.g., live clock HH:MM:SS)
        if top_center:
            clean_center = f" {TextSanitizer.sanitize(top_center)} "
            cx_center = left_x + (rect.w - len(clean_center)) // 2
            if cx_center >= left_end and cx_center + len(clean_center) <= right_start:
                cls.safe_addnstr(
                    win, top_y, cx_center, clean_center, len(clean_center), theme.title
                )

        # Bottom-right text (e.g., `3/15`)
        bot_right_start = right_x - 1
        if bottom_right_text:
            clean_br = f"{g.b_tab_l}{TextSanitizer.sanitize(bottom_right_text)}{g.b_tab_r}"
            bx = right_x - len(clean_br) - 1
            if bx > left_x + 2:
                cls.safe_addnstr(win, bot_y, bx, clean_br, len(clean_br), theme.title)
                bot_right_start = bx - 1

        # Bottom-left tabs (contextual hotkeys)
        if bottom_left_tabs:
            cx = left_x + 2
            for tab in bottom_left_tabs:
                nx = cls._draw_tab(
                    win, bot_y, cx, bot_right_start, tab, border_attr, theme, g.b_tab_l, g.b_tab_r
                )
                if nx == cx:
                    break
                cx = nx + 1

    @classmethod
    def draw_nested_box(
        cls,
        win: curses.window,
        rect: Rect,
        title_left: str,
        title_right: str,
        border_attr: int,
        title_attr: int,
        ascii_mode: bool,
    ) -> None:
        """Draws a nested sub-box inside a panel (like btop's CPU info sub-box)."""
        if rect.h < 3 or rect.w < 10:
            return
        g = BorderGlyphs.for_mode(ascii_mode)
        top_line = g.tl + (g.h * (rect.w - 2)) + g.tr
        bot_line = g.bl + (g.h * (rect.w - 2)) + g.br
        cls.safe_addnstr(win, rect.y, rect.x, top_line, rect.w, border_attr)
        for y in range(rect.y + 1, rect.y + rect.h - 1):
            cls.safe_addnstr(win, y, rect.x, g.v, 1, border_attr)
            cls.safe_addnstr(win, y, rect.x + rect.w - 1, g.v, 1, border_attr)
        cls.safe_addnstr(win, rect.y + rect.h - 1, rect.x, bot_line, rect.w, border_attr)

        if title_left:
            tl = f" {TextSanitizer.sanitize(title_left)} "
            cls.safe_addnstr(win, rect.y, rect.x + 2, tl, max(0, rect.w - 4), title_attr)
        if title_right:
            tr = f" {TextSanitizer.sanitize(title_right)} "
            tx = rect.x + rect.w - len(tr) - 2
            if tx > rect.x + len(title_left) + 4:
                cls.safe_addnstr(win, rect.y, tx, tr, len(tr), border_attr)

    @classmethod
    def draw_meter_bar(
        cls,
        win: curses.window,
        y: int,
        x: int,
        width: int,
        ratio: float,
        theme: Theme,
        ascii_mode: bool,
    ) -> None:
        """Draws a 3-color gradient btop horizontal meter bar."""
        if width <= 0:
            return
        g = BorderGlyphs.for_mode(ascii_mode)
        clamped = max(0.0, min(1.0, ratio))
        filled = int(round(clamped * width))
        for i in range(width):
            pos_ratio = (i + 1) / max(1, width)
            if i < filled:
                if pos_ratio <= 0.45:
                    attr = theme.meter_low
                elif pos_ratio <= 0.78:
                    attr = theme.meter_mid
                else:
                    attr = theme.meter_high
                cls.safe_addnstr(win, y, x + i, g.meter_full, 1, attr)
            else:
                cls.safe_addnstr(win, y, x + i, g.meter_empty, 1, theme.dim)

    @classmethod
    def draw_scrollbar(
        cls,
        win: curses.window,
        rect: Rect,
        offset: int,
        total: int,
        visible_rows: int,
        border_attr: int,
        theme: Theme,
        ascii_mode: bool,
    ) -> None:
        """Draws a vertical scrollbar integrated into the panel's right border (btop style)."""
        if total <= visible_rows or rect.h < 5:
            return
        g = BorderGlyphs.for_mode(ascii_mode)
        x = rect.x + rect.w - 1
        top_y = rect.y + 1
        bot_y = rect.y + rect.h - 2
        track_h = bot_y - top_y - 1
        if track_h < 1:
            return

        cls.safe_addnstr(win, top_y, x, g.scroll_up, 1, theme.title if offset > 0 else border_attr)
        cls.safe_addnstr(
            win,
            bot_y,
            x,
            g.scroll_down,
            1,
            theme.title if offset + visible_rows < total else border_attr,
        )

        thumb_h = max(1, int(round(track_h * (visible_rows / max(1, total)))))
        max_off = max(1, total - visible_rows)
        thumb_pos = int(round((track_h - thumb_h) * (offset / max_off)))
        for i in range(track_h):
            ch = g.scroll_thumb if thumb_pos <= i < thumb_pos + thumb_h else g.scroll_track
            attr = theme.title if thumb_pos <= i < thumb_pos + thumb_h else border_attr
            cls.safe_addnstr(win, top_y + 1 + i, x, ch, 1, attr)

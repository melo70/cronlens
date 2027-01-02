# SPDX-License-Identifier: GPL-3.0-or-later
"""Palette catalog loader (from definitions/themes.json), curses color pairs, and ANSI preview."""

from __future__ import annotations

import curses
from typing import Any

from ..core.models import ColorPalette, Theme
from ..definitions_loader import DefinitionRegistry


class ThemeManager:
    """Manages the palette catalog from definitions/themes.json, curses pairs, and theme cache."""

    _COLOR_NAME_MAP: dict[str, int] = {
        "black": curses.COLOR_BLACK,
        "red": curses.COLOR_RED,
        "green": curses.COLOR_GREEN,
        "yellow": curses.COLOR_YELLOW,
        "blue": curses.COLOR_BLUE,
        "magenta": curses.COLOR_MAGENTA,
        "cyan": curses.COLOR_CYAN,
        "white": curses.COLOR_WHITE,
    }

    @classmethod
    def _resolve_color(cls, raw: Any, default: int = curses.COLOR_WHITE) -> int:
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw if 0 <= raw <= 255 else default
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in cls._COLOR_NAME_MAP:
                return cls._COLOR_NAME_MAP[low]
            if low.isascii() and low.isdigit():
                val = int(low)
                if 0 <= val <= 255:
                    return val
        return default

    @classmethod
    def _load_palettes_from_definitions(cls) -> tuple[list[ColorPalette], frozenset[int]]:
        data = DefinitionRegistry.get_themes()
        white_bgs_raw = data.get("white_backgrounds", ["white", 15, 231, 255])
        white_bgs = frozenset(
            cls._resolve_color(v, curses.COLOR_WHITE) for v in white_bgs_raw
        )
        palettes: list[ColorPalette] = []
        for item in data.get("palettes", []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            btop = item.get("btop", {})
            if not isinstance(btop, dict):
                btop = {}
            palettes.append(
                ColorPalette(
                    name=name,
                    title_fg=cls._resolve_color(item.get("title_fg"), curses.COLOR_CYAN),
                    accent_fg=cls._resolve_color(item.get("accent_fg"), curses.COLOR_YELLOW),
                    sel_fg=cls._resolve_color(item.get("sel_fg"), curses.COLOR_WHITE),
                    sel_bg=cls._resolve_color(item.get("sel_bg"), curses.COLOR_CYAN),
                    time_fg=cls._resolve_color(item.get("time_fg"), curses.COLOR_CYAN),
                    freq_fg=cls._resolve_color(item.get("freq_fg"), curses.COLOR_MAGENTA),
                    dir_fg=cls._resolve_color(item.get("dir_fg"), curses.COLOR_YELLOW),
                    cmd_fg=cls._resolve_color(item.get("cmd_fg"), curses.COLOR_GREEN),
                    opt_fg=cls._resolve_color(item.get("opt_fg"), curses.COLOR_MAGENTA),
                    env_fg=cls._resolve_color(item.get("env_fg"), curses.COLOR_BLUE),
                    bold_sections=bool(item.get("bold_sections", True)),
                    requires_256=bool(item.get("requires_256", False)),
                    box_timeline_fg=cls._resolve_color(btop["box_timeline"])
                    if "box_timeline" in btop
                    else None,
                    box_inspector_fg=cls._resolve_color(btop["box_inspector"])
                    if "box_inspector" in btop
                    else None,
                    box_audit_fg=cls._resolve_color(btop["box_audit"])
                    if "box_audit" in btop
                    else None,
                    box_jobs_fg=cls._resolve_color(btop["box_jobs"])
                    if "box_jobs" in btop
                    else None,
                    hotkey_fg=cls._resolve_color(btop["hotkey_fg"])
                    if "hotkey_fg" in btop
                    else None,
                    meter_low_fg=cls._resolve_color(btop["meter_low"])
                    if "meter_low" in btop
                    else None,
                    meter_mid_fg=cls._resolve_color(btop["meter_mid"])
                    if "meter_mid" in btop
                    else None,
                    meter_high_fg=cls._resolve_color(btop["meter_high"])
                    if "meter_high" in btop
                    else None,
                )
            )
        if not palettes:
            palettes.append(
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
                )
            )
        return palettes, white_bgs

    PALETTES: list[ColorPalette] = []
    WHITE_BACKGROUNDS: frozenset[int] = frozenset({curses.COLOR_WHITE, 15, 231, 255})
    ZEBRA_ROWS: bool = True

    @classmethod
    def reload_definitions(cls) -> None:
        cls.PALETTES, cls.WHITE_BACKGROUNDS = cls._load_palettes_from_definitions()
        cls.ZEBRA_ROWS = bool(DefinitionRegistry.get_themes().get("zebra_rows", True))

    def __init__(self, initial_theme: str = "Classic", color_enabled: bool = True) -> None:
        if not self.PALETTES:
            self.reload_definitions()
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
        if not cls.PALETTES:
            cls.reload_definitions()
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
        if not cls.PALETTES:
            cls.reload_definitions()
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

        color_pairs = getattr(curses, "COLOR_PAIRS", 10)
        if color_pairs < 10:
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
        box_timeline = curses.color_pair(7)
        box_inspector = curses.color_pair(6)
        box_audit = curses.color_pair(9)
        box_jobs = curses.color_pair(2)
        hotkey = curses.color_pair(2) | curses.A_BOLD
        meter_low = curses.color_pair(7)
        meter_mid = curses.color_pair(6)
        meter_high = curses.color_pair(2) | curses.A_BOLD

        if color_pairs >= 18:
            try:
                curses.init_pair(
                    10,
                    palette.box_timeline_fg if palette.box_timeline_fg is not None else palette.cmd_fg,
                    default_bg,
                )
                curses.init_pair(
                    11,
                    palette.box_inspector_fg if palette.box_inspector_fg is not None else palette.dir_fg,
                    default_bg,
                )
                curses.init_pair(
                    12,
                    palette.box_audit_fg if palette.box_audit_fg is not None else palette.env_fg,
                    default_bg,
                )
                curses.init_pair(
                    13,
                    palette.box_jobs_fg if palette.box_jobs_fg is not None else palette.accent_fg,
                    default_bg,
                )
                curses.init_pair(
                    14,
                    palette.hotkey_fg if palette.hotkey_fg is not None else palette.accent_fg,
                    default_bg,
                )
                curses.init_pair(
                    15,
                    palette.meter_low_fg if palette.meter_low_fg is not None else palette.cmd_fg,
                    default_bg,
                )
                curses.init_pair(
                    16,
                    palette.meter_mid_fg if palette.meter_mid_fg is not None else palette.dir_fg,
                    default_bg,
                )
                curses.init_pair(
                    17,
                    palette.meter_high_fg if palette.meter_high_fg is not None else palette.accent_fg,
                    default_bg,
                )
                box_timeline = curses.color_pair(10)
                box_inspector = curses.color_pair(11)
                box_audit = curses.color_pair(12)
                box_jobs = curses.color_pair(13)
                hotkey = curses.color_pair(14) | curses.A_BOLD
                meter_low = curses.color_pair(15)
                meter_mid = curses.color_pair(16)
                meter_high = curses.color_pair(17) | curses.A_BOLD
            except curses.error:
                pass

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
            box_timeline=box_timeline,
            box_inspector=box_inspector,
            box_audit=box_audit,
            box_jobs=box_jobs,
            hotkey=hotkey,
            meter_low=meter_low,
            meter_mid=meter_mid,
            meter_high=meter_high,
            zebra_rows=cls.ZEBRA_ROWS,
        )


ThemeManager.reload_definitions()

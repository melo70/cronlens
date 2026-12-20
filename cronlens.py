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
# See LICENSE for the full license text and CHANGELOG.md for version history.
"""
cronlens.py - Minimal, zero-dependency curses TUI viewer for crontab.

Usage:
  python3 cronlens.py                   # read from: crontab -l
  python3 cronlens.py my_crontab.txt    # read from file
  crontab -l | python3 cronlens.py -    # read from stdin
  python3 cronlens.py --theme Nord      # start with a specific color theme
  python3 cronlens.py --no-color        # start in Black & White mode
  python3 cronlens.py --ascii           # use ASCII borders (+-|)
  python3 cronlens.py --config my.ini   # load/save a custom config file

Keyboard shortcuts:
  Up/Down, j/k    Move selection (also inside the detail modal)
  PgUp/PgDn       Scroll one page
  /               Filter by directory, script, or time (Esc to clear)
  s               Cycle sort order (original / time / directory)
  f               Toggle compact view / 5-field cron view
  r               Toggle cleaned command / raw command (--raw)
  b               Toggle Black & White mode
  c / C           Cycle color theme forward / backward (also in detail modal)
  e               Show crontab environment variables (if any)
  w               Save current preferences to config.ini
  Enter / Space   Open centered detail modal
  Ctrl+L / F5     Force full screen redraw and color reinitialization
  q               Quit
"""

from __future__ import annotations

import argparse
import configparser
import curses
import locale
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass

ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SENSITIVE_ENV_VARS = frozenset(
    {
        "SHELL",
        "PATH",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "BASH_ENV",
        "ENV",
        "PROMPT_COMMAND",
        "PYTHONPATH",
        "PERL5OPT",
        "RUBYOPT",
    }
)
CD_RE = re.compile(r"^cd\s+([^\s;&|`()<>]+)\s*(?:&&|;)\s*(.+)$")
PROFILE_RE = re.compile(r"^(\.\s+(?:\$HOME|~)/\.bash_profile)\s*;\s*")
REDIRECT_RE = re.compile(
    r"(?:(?<=^)|(?<=\s))((?:1?>>?|2>>?|&>>?)\s*[^\s;&|`()<>]+(?:\s+2>&1)?|2>&1)$"
)
CTRL_CHARS_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
CRONTAB_TIMEOUT_SEC = 10
MAX_CRONTAB_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_CONFIG_BYTES = 1 * 1024 * 1024    # 1 MiB


class _SignalExit(BaseException):
    """Eccezione controllata per uscire da curses in modo pulito su SIGTERM/SIGHUP."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"Signal {signum}")
        self.signum = signum


@dataclass
class CronEntry:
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

@dataclass
class AppConfig:
    theme: str = "Classico"
    color: bool = True
    borders: str = "auto"  # auto | ascii | unicode
    full_cron: bool = False
    raw: bool = False
    sort: str = "original"  # original | time | directory
    config_path: str = ""


def default_config_paths() -> tuple[str, str]:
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


def resolve_config_path(explicit_path: str | None) -> tuple[str, bool]:
    """Restituisce (percorso_config, esiste_su_disco)."""
    if explicit_path:
        expanded = os.path.expanduser(explicit_path)
        return expanded, os.path.isfile(expanded)
    xdg_path, legacy_path = default_config_paths()
    if os.path.isfile(xdg_path):
        return xdg_path, True
    if os.path.isfile(legacy_path):
        return legacy_path, True
    return xdg_path, False


def _stderr(msg: str) -> None:
    """Stampa un messaggio sanitizzato su stderr evitando caratteri di controllo."""
    print(sanitize_text(msg), file=sys.stderr)


def _read_bounded_bytes(stream: object, max_bytes: int, label: str) -> bytes:
    """Legge da uno stream binario imponendo un limite massimo di byte (anti-OOM)."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 65536
    while True:
        remaining = (max_bytes + 1) - total
        data = stream.read(min(chunk_size, remaining))  # type: ignore[attr-defined]
        if not data:
            break
        chunks.append(data)
        total += len(data)
        if total > max_bytes:
            limit_mib = max(1, max_bytes // (1024 * 1024))
            raise ValueError(
                f"Input troppo grande ({label}): supera il limite di {limit_mib} MiB."
            )
    return b"".join(chunks)


def split_cron_lines(text: str) -> list[str]:
    """Divide le righe rigorosamente su LF ('\\n'), come fa cron, rimuovendo solo un CR finale."""
    if not text:
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def _find_crontab_binary() -> str | None:
    """Preferisce i percorsi di sistema standard per 'crontab' prima del PATH utente."""
    return shutil.which("crontab", path="/usr/bin:/bin") or shutil.which("crontab")


def load_config(explicit_path: str | None) -> AppConfig:
    cfg_path, exists = resolve_config_path(explicit_path)
    cfg = AppConfig(config_path=cfg_path)
    if explicit_path and not exists:
        _stderr(f"Errore: file di configurazione non trovato: {cfg_path}")
        sys.exit(1)
    if not exists:
        return cfg

    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(cfg_path, "rb") as fh:
            raw_cfg = _read_bounded_bytes(fh, MAX_CONFIG_BYTES, cfg_path)
        parser.read_string(raw_cfg.decode("utf-8", errors="replace"), source=cfg_path)
    except (configparser.Error, OSError, ValueError) as exc:
        _stderr(f"Avviso: configurazione non valida in {cfg_path}: {exc}")
        return cfg

    if not parser.has_section("ui"):
        return cfg

    ui = parser["ui"]
    theme_val = ui.get("theme", fallback="").strip()
    if theme_val:
        cfg.theme = theme_val

    try:
        cfg.color = ui.getboolean("color", fallback=cfg.color)
    except ValueError:
        pass

    borders_val = ui.get("borders", fallback=cfg.borders).strip().lower()
    if borders_val in ("auto", "ascii", "unicode"):
        cfg.borders = borders_val

    view_val = ui.get("view", fallback="").strip().lower()
    if view_val in ("full", "full-cron", "5-fields", "5-campi"):
        cfg.full_cron = True
    elif view_val in ("compact", "compatto"):
        cfg.full_cron = False

    try:
        cfg.raw = ui.getboolean("raw", fallback=cfg.raw)
    except ValueError:
        pass

    sort_val = ui.get("sort", fallback=cfg.sort).strip().lower()
    sort_aliases = {
        "original": "original",
        "originale": "original",
        "time": "time",
        "orario": "time",
        "directory": "directory",
        "dir": "directory",
    }
    if sort_val in sort_aliases:
        cfg.sort = sort_aliases[sort_val]

    return cfg


def save_config(
    cfg_path: str,
    theme_name: str,
    color_enabled: bool,
    borders_mode: str,
    full_cron: bool,
    raw_mode: bool,
    sort_name: str,
) -> tuple[bool, str]:
    sort_map = {"originale": "original", "orario": "time", "directory": "directory"}
    sort_out = sort_map.get(sort_name, "original")
    view_out = "full" if full_cron else "compact"
    color_out = "true" if color_enabled else "false"
    raw_out = "true" if raw_mode else "false"
    borders_out = borders_mode if borders_mode in ("auto", "ascii", "unicode") else "auto"

    content = (
        "# cronlens configuration file\n"
        "# Priority: defaults < config.ini < CLI flags\n\n"
        "[ui]\n"
        "# Color theme name (e.g. Classico, Oceano, Nord, Dracula, Gruvbox, Solarized)\n"
        f"theme = {theme_name}\n\n"
        "# Enable colors on startup (true / false)\n"
        f"color = {color_out}\n\n"
        "# Border style: auto | ascii | unicode\n"
        f"borders = {borders_out}\n\n"
        "# Initial table layout: compact | full\n"
        f"view = {view_out}\n\n"
        "# Show uncleaned raw commands on startup (true / false)\n"
        f"raw = {raw_out}\n\n"
        "# Initial sort order: original | time | directory\n"
        f"sort = {sort_out}\n"
    )
    try:
        abs_cfg_path = os.path.abspath(cfg_path)
        if os.path.islink(abs_cfg_path):
            return False, "Errore salvataggio config: il percorso e un symlink"
        parent = os.path.dirname(abs_cfg_path)
        if parent:
            os.makedirs(parent, mode=0o700, exist_ok=True)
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
                raise OSError("il percorso di destinazione e un symlink")
            os.replace(tmp_path, abs_cfg_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        display_path = cfg_path.replace(os.path.expanduser("~"), "~", 1)
        return True, f"Preferenze salvate in {display_path}"
    except OSError as exc:
        return False, f"Errore salvataggio config: {exc}"


@dataclass(frozen=True)
class ColorPalette:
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


# Catalogo completo di palette: combinazioni 8-colori universali + 256-colori moderne
PALETTES: list[ColorPalette] = [
    ColorPalette(
        name="Classico",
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
        name="Oceano",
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
        name="Foresta",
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
        name="Tramonto",
        title_fg=curses.COLOR_RED,
        accent_fg=curses.COLOR_YELLOW,
        sel_fg=curses.COLOR_WHITE,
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
        name="Ambra Retro",
        title_fg=curses.COLOR_YELLOW,
        accent_fg=curses.COLOR_RED,
        sel_fg=curses.COLOR_WHITE,
        sel_bg=curses.COLOR_YELLOW,
        time_fg=curses.COLOR_YELLOW,
        freq_fg=curses.COLOR_WHITE,
        dir_fg=curses.COLOR_RED,
        cmd_fg=curses.COLOR_YELLOW,
        opt_fg=curses.COLOR_WHITE,
        env_fg=curses.COLOR_RED,
    ),
    ColorPalette(
        name="Fuoco",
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
        name="Ghiaccio",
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
        name="Reale",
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
        name="Smeraldo",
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
        name="Alto Contrasto",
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
    # Palette estese 256-colori (attivate automaticamente se curses.COLORS >= 256)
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
        sel_fg=curses.COLOR_WHITE,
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
        name="Pastello",
        title_fg=153,
        accent_fg=222,
        sel_fg=curses.COLOR_WHITE,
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


def sanitize_text(text: str) -> str:
    """Rimuove caratteri di controllo (C0/C1), BiDi override e zero-width; espande le tabulazioni."""
    if not text:
        return ""
    cleaned = text.replace("\t", " ")
    return CTRL_CHARS_RE.sub("", cleaned)


def available_palettes() -> list[ColorPalette]:
    max_colors = getattr(curses, "COLORS", 8)
    return [p for p in PALETTES if (not p.requires_256) or max_colors >= 256]


def build_theme(
    has_colors: bool,
    color_enabled: bool,
    palette: ColorPalette,
    default_bg: int,
) -> Theme:
    if not (has_colors and color_enabled):
        return Theme(
            name="B/N",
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

    if getattr(curses, "COLOR_PAIRS", 10) < 10:
        return Theme(
            name="B/N",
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

    try:
        curses.init_pair(1, palette.title_fg, default_bg)
        curses.init_pair(2, palette.accent_fg, default_bg)
        white_bgs = {curses.COLOR_WHITE, 15, 231, 255}
        sel_fg = curses.COLOR_BLACK if palette.sel_bg in white_bgs else curses.COLOR_WHITE
        curses.init_pair(3, sel_fg, palette.sel_bg)
        curses.init_pair(4, palette.time_fg, default_bg)
        curses.init_pair(5, palette.freq_fg, default_bg)
        curses.init_pair(6, palette.dir_fg, default_bg)
        curses.init_pair(7, palette.cmd_fg, default_bg)
        curses.init_pair(8, palette.opt_fg, default_bg)
        curses.init_pair(9, palette.env_fg, default_bg)
    except curses.error:
        return Theme(
            name="B/N",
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


def read_lines(source: str | None) -> list[str]:
    if source == "-":
        if not sys.stdout.isatty():
            _stderr("Errore: questo strumento richiede un terminale interattivo (TTY).")
            sys.exit(1)
        tty_fd: int | None = None
        try:
            tty_fd = os.open("/dev/tty", os.O_RDONLY)
        except OSError as exc:
            _stderr(f"Errore: impossibile aprire il terminale interattivo (/dev/tty): {exc}")
            sys.exit(1)
        try:
            raw_bytes = _read_bounded_bytes(sys.stdin.buffer, MAX_CRONTAB_BYTES, "stdin")
            data = split_cron_lines(raw_bytes.decode("utf-8", errors="replace"))
            os.dup2(tty_fd, 0)
        except ValueError as exc:
            _stderr(f"Errore: {exc}")
            sys.exit(1)
        except OSError as exc:
            _stderr(f"Errore: impossibile collegare stdin al terminale (/dev/tty): {exc}")
            sys.exit(1)
        finally:
            if tty_fd is not None:
                try:
                    os.close(tty_fd)
                except OSError:
                    pass
        return data

    if source:
        try:
            with open(source, "rb") as fh:
                raw_bytes = _read_bounded_bytes(fh, MAX_CRONTAB_BYTES, source)
            return split_cron_lines(raw_bytes.decode("utf-8", errors="replace"))
        except FileNotFoundError:
            _stderr(f"Errore: file non trovato: {source}")
            sys.exit(1)
        except IsADirectoryError:
            _stderr(f"Errore: il percorso indicato e una directory: {source}")
            sys.exit(1)
        except PermissionError:
            _stderr(f"Errore: permessi insufficienti per leggere: {source}")
            sys.exit(1)
        except ValueError as exc:
            _stderr(f"Errore: {exc}")
            sys.exit(1)
        except OSError as exc:
            _stderr(f"Errore leggendo '{source}': {exc}")
            sys.exit(1)

    crontab_bin = _find_crontab_binary()
    if not crontab_bin:
        _stderr("Errore: comando 'crontab' non trovato nel PATH.")
        sys.exit(1)

    try:
        res = subprocess.run(
            [crontab_bin, "-l"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CRONTAB_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        _stderr(f"Errore: timeout ({CRONTAB_TIMEOUT_SEC}s) leggendo 'crontab -l'.")
        sys.exit(1)
    except FileNotFoundError:
        _stderr("Errore: comando 'crontab' non trovato nel PATH.")
        sys.exit(1)
    except OSError as exc:
        _stderr(f"Errore eseguendo 'crontab -l': {exc}")
        sys.exit(1)

    if res.returncode != 0:
        err_msg = res.stderr.strip() or f"codice uscita {res.returncode}"
        _stderr(f"Errore leggendo crontab -l: {err_msg}")
        sys.exit(1)
    if len(res.stdout.encode("utf-8", errors="replace")) > MAX_CRONTAB_BYTES:
        limit_mib = max(1, MAX_CRONTAB_BYTES // (1024 * 1024))
        _stderr(f"Errore: output di 'crontab -l' supera il limite di {limit_mib} MiB.")
        sys.exit(1)
    return split_cron_lines(res.stdout)


def split_executable_and_options(script_cmd: str) -> tuple[str, str]:
    text = script_cmd.strip()
    if not text:
        return "-", "-"
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    if not tokens:
        return "-", "-"
    exe = tokens[0]
    opts = " ".join(tokens[1:]) if len(tokens) > 1 else "-"
    return exe, opts


def clean_command(cmd: str) -> tuple[str, str, str, str, str, str]:
    working = cmd.strip()

    profile = "-"
    prof_match = PROFILE_RE.match(working)
    if prof_match:
        profile = prof_match.group(1).strip()
        working = working[prof_match.end():].strip()

    redirect = "-"
    red_match = REDIRECT_RE.search(working)
    if red_match:
        redirect = red_match.group(1).strip()
        working = working[:red_match.start()].strip()

    directory = "-"
    script = working
    cd_match = CD_RE.match(working)
    if cd_match:
        directory = cd_match.group(1).strip()
        script = cd_match.group(2).strip()

    executable, options = split_executable_and_options(script)
    return directory, script, executable, options, profile, redirect


def parse_env_vars(lines: list[str]) -> list[str]:
    """Estrae le direttive di ambiente (KEY=VALUE) definite nel crontab."""
    env_vars: list[str] = []
    for line in lines:
        stripped = sanitize_text(line).strip()
        if stripped and not stripped.startswith("#") and ENV_VAR_RE.match(stripped):
            env_vars.append(stripped)
    return env_vars


def parse_entries(lines: list[str]) -> list[CronEntry]:
    entries: list[CronEntry] = []
    idx = 0

    for line in lines:
        stripped = sanitize_text(line).strip()
        if not stripped or stripped.startswith("#") or ENV_VAR_RE.match(stripped):
            continue

        if stripped.startswith("@"):
            sched_parts = stripped.split(None, 1)
            when = sched_parts[0]
            cmd = sched_parts[1] if len(sched_parts) > 1 else ""
            directory, script, exe, opts, profile, redirect = clean_command(cmd)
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
                )
            )
            idx += 1
            continue

        parts = stripped.split(None, 5)
        if len(parts) < 6:
            continue

        minute, hour, dom, month, dow, cmd = parts
        directory, script, exe, opts, profile, redirect = clean_command(cmd)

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
                ora_label = f"{h_num:02d}:{m_num:02d}"
                sort_time = (h_num, m_num, "")
            else:
                ora_label = f"{minute} {hour}"
                sort_time = (98, 98, ora_label)
        else:
            ora_label = f"{minute} {hour}"
            sort_time = (98, 98, ora_label)

        freq_label = "ogni giorno" if (dom, month, dow) == ("*", "*", "*") else f"{dom} {month} {dow}"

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
            )
        )
        idx += 1

    return entries


def truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return text[:1]
    return text[: width - 1] + "…"


def safe_addnstr(win: curses.window, y: int, x: int, text: str, max_len: int, attr: int = 0) -> None:
    if max_len <= 0:
        return
    clean = sanitize_text(text)
    if not clean:
        return
    try:
        win.addnstr(y, x, clean, max_len, attr)
    except (curses.error, ValueError):
        pass


def draw_box(win: curses.window, height: int, width: int, ascii_mode: bool, attr: int = 0) -> None:
    if height < 2 or width < 2:
        return
    if ascii_mode:
        tl, tr, bl, br, h_ch, v_ch = "+", "+", "+", "+", "-", "|"
    else:
        tl, tr, bl, br, h_ch, v_ch = "╭", "╮", "╰", "╯", "─", "│"

    top_line = tl + (h_ch * (width - 2)) + tr
    bot_line = bl + (h_ch * (width - 2))
    safe_addnstr(win, 0, 0, top_line, width, attr)
    for y in range(1, height - 1):
        safe_addnstr(win, y, 0, v_ch, 1, attr)
        safe_addnstr(win, y, width - 1, v_ch, 1, attr)
    safe_addnstr(win, height - 1, 0, bot_line, width - 1, attr)
    try:
        win.insstr(height - 1, width - 1, br, attr)
    except (curses.error, ValueError):
        pass


def row_cells(entry: CronEntry, full_cron: bool, raw_mode: bool) -> list[str]:
    dir_val = "-" if raw_mode else entry.directory
    cmd_val = entry.raw_cmd if raw_mode else entry.script
    if full_cron:
        return [entry.minute, entry.hour, entry.dom, entry.month, entry.dow, dir_val, cmd_val]
    return [entry.ora_label, entry.freq_label, dir_val, cmd_val]


def row_cell_attrs(full_cron: bool, theme: Theme) -> list[int]:
    if full_cron:
        return [
            theme.time,
            theme.time,
            theme.freq,
            theme.freq,
            theme.freq,
            theme.directory,
            theme.command,
        ]
    return [theme.time, theme.freq, theme.directory, theme.command]


def compute_widths(headers: list[str], rows: list[list[str]], total_width: int) -> list[int]:
    cols = len(headers)
    gaps = (cols - 1) * 2
    usable = max(total_width - 2 - gaps, cols * 3)

    natural = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    if sum(natural) <= usable:
        natural[-1] += usable - sum(natural)
        return natural

    widths = natural[:]
    fixed_sum = sum(widths[:-1])
    min_cmd = 16
    if fixed_sum + min_cmd <= usable:
        widths[-1] = usable - fixed_sum
        return widths

    scale = usable / max(sum(widths), 1)
    widths = [max(3, int(w * scale)) for w in widths]
    diff = usable - sum(widths)
    widths[-1] = max(3, widths[-1] + diff)
    return widths


def format_row(cells: list[str], widths: list[int]) -> str:
    return "  ".join(f"{truncate(val, w):<{w}}" for val, w in zip(cells, widths))


def draw_colored_row(
    win: curses.window,
    y: int,
    cells: list[str],
    widths: list[int],
    attrs: list[int],
    max_x: int,
) -> None:
    x = 1
    for idx, (val, w, attr) in enumerate(zip(cells, widths, attrs)):
        if x >= max_x:
            break
        text = f"{truncate(val, w):<{w}}"
        safe_addnstr(win, y, x, text, min(w, max_x - x), attr)
        x += w
        if idx < len(cells) - 1:
            x += 2


def draw_detail_modal(
    stdscr: curses.window,
    entry: CronEntry,
    pos_label: str,
    ascii_mode: bool,
    theme: Theme,
) -> None:
    max_y, max_x = stdscr.getmaxyx()
    if max_y < 10 or max_x < 34:
        return

    cron_expr = (
        entry.minute
        if entry.minute.startswith("@")
        else f"{entry.minute} {entry.hour} {entry.dom} {entry.month} {entry.dow}"
    )
    data_ora = (
        f"{entry.ora_label}  ({entry.freq_label})"
        if entry.freq_label != "-"
        else entry.ora_label
    )

    fields: list[tuple[str, str, int]] = [
        ("Data / Ora", data_ora, theme.time),
        ("Espressione", cron_expr, theme.time),
        ("Directory", entry.directory, theme.directory),
        ("Comando", entry.executable, theme.command),
        ("Opzioni", entry.options, theme.options),
        ("Ambiente", entry.profile, theme.env),
        ("Redirect", entry.redirect, theme.env),
        ("Riga cron", entry.raw_line, theme.raw),
    ]

    label_w = max(len(lbl) for lbl, _, _ in fields)
    modal_w = min(max(58, max_x - 8), 88, max_x - 2)
    inner_w = modal_w - 4
    val_w = max(12, inner_w - label_w - 3)

    rendered_lines: list[tuple[str, str, bool, int]] = []
    for lbl, val, val_attr in fields:
        wrapped = textwrap.wrap(val, width=val_w, break_long_words=True, break_on_hyphens=False) or ["-"]
        for i, chunk in enumerate(wrapped):
            rendered_lines.append((lbl if i == 0 else "", chunk, i == 0, val_attr))

    desired_h = len(rendered_lines) + 6
    modal_h = min(desired_h, max_y - 2)
    start_y = max(0, (max_y - modal_h) // 2)
    start_x = max(0, (max_x - modal_w) // 2)

    try:
        win = curses.newwin(modal_h, modal_w, start_y, start_x)
    except curses.error:
        return
    try:
        win.erase()
        draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)

        title = f" Dettaglio Job {pos_label} [{theme.name}] "
        safe_addnstr(win, 0, 2, truncate(title, modal_w - 4), modal_w - 4, theme.title)

        max_content_rows = modal_h - 4
        for idx_line, (lbl, chunk, is_first, val_attr) in enumerate(rendered_lines[:max_content_rows]):
            y = 2 + idx_line
            if is_first:
                label_str = f"{lbl:<{label_w}} :"
                safe_addnstr(win, y, 2, label_str, label_w + 2, val_attr or theme.accent)
            effective_attr = theme.dim if chunk == "-" else val_attr
            safe_addnstr(win, y, 2 + label_w + 3, chunk, val_w, effective_attr)

        footer_y = modal_h - 2
        footer_txt = "Esc/Invio/q: chiudi  ↑↓: job  b: B/N  c/C: tema  Ctrl+L: redraw"
        safe_addnstr(win, footer_y, 2, truncate(footer_txt, inner_w), inner_w, theme.dim)
        win.noutrefresh()
    finally:
        del win


def draw_env_modal(
    stdscr: curses.window,
    env_vars: list[str],
    ascii_mode: bool,
    theme: Theme,
) -> None:
    max_y, max_x = stdscr.getmaxyx()
    if max_y < 10 or max_x < 34:
        return

    modal_w = min(max(58, max_x - 8), 88, max_x - 2)
    inner_w = modal_w - 4

    rendered_lines: list[tuple[str, int]] = []
    if not env_vars:
        rendered_lines.append(("Nessuna variabile d'ambiente definita nel crontab.", theme.dim))
    else:
        for item in env_vars:
            var_name = item.split("=", 1)[0].strip()
            is_sensitive = var_name in SENSITIVE_ENV_VARS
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

    try:
        win = curses.newwin(modal_h, modal_w, start_y, start_x)
    except curses.error:
        return
    try:
        win.erase()
        draw_box(win, modal_h, modal_w, ascii_mode=ascii_mode, attr=theme.dim)
        title = f" Variabili Ambiente Crontab ({len(env_vars)}) "
        safe_addnstr(win, 0, 2, truncate(title, modal_w - 4), modal_w - 4, theme.title)

        max_content_rows = modal_h - 4
        for idx_line, (chunk, attr) in enumerate(rendered_lines[:max_content_rows]):
            safe_addnstr(win, 2 + idx_line, 2, chunk, inner_w, attr)

        footer_y = modal_h - 2
        footer_txt = "Esc/Invio/e/q: chiudi  ([!] = variabile sensibile per l'esecuzione)"
        safe_addnstr(win, footer_y, 2, truncate(footer_txt, inner_w), inner_w, theme.dim)
        win.noutrefresh()
    finally:
        del win


def read_key(stdscr: curses.window) -> int | str:
    """Legge un tasto supportando sia caratteri Unicode (get_wch) sia codici speciali."""
    try:
        ch = stdscr.get_wch()
    except curses.error:
        return -1
    if isinstance(ch, str):
        if len(ch) == 1 and ord(ch) < 32:
            return ord(ch)
        if ch == "\x7f":
            return curses.KEY_BACKSPACE
        return ch
    return ch


def find_palette_index(palettes: list[ColorPalette], theme_name: str) -> int:
    target = theme_name.strip().lower()
    if not target:
        return 0
    for idx, pal in enumerate(palettes):
        if pal.name.lower() == target:
            return idx
    return 0


def run_tui(
    stdscr: curses.window,
    entries: list[CronEntry],
    initial_raw: bool,
    initial_full: bool,
    ascii_mode: bool,
    initial_color: bool,
    initial_theme: str = "Classico",
    initial_sort: str = "original",
    config_path: str = "",
    borders_setting: str = "auto",
    env_vars: list[str] | None = None,
) -> None:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.keypad(True)

    has_colors = False
    default_bg = curses.COLOR_BLACK
    if curses.has_colors():
        try:
            curses.start_color()
            try:
                curses.use_default_colors()
                default_bg = -1
            except curses.error:
                default_bg = curses.COLOR_BLACK
            has_colors = True
        except curses.error:
            has_colors = False

    palettes = available_palettes()
    palette_idx = find_palette_index(palettes, initial_theme)
    color_enabled = initial_color
    full_cron = initial_full
    raw_mode = initial_raw
    sort_modes = ["originale", "orario", "directory"]
    sort_init_map = {"original": 0, "originale": 0, "time": 1, "orario": 1, "directory": 2}
    sort_idx = sort_init_map.get(initial_sort, 0)
    filter_text = ""
    filtering = False
    show_modal = False
    show_env_modal = False
    env_list = env_vars or []
    has_sensitive_env = any(v.split("=", 1)[0].strip() in SENSITIVE_ENV_VARS for v in env_list)
    selected = 0
    offset = 0
    status_msg = ""
    status_is_error = False
    cached_theme_key: tuple[bool, int] | None = None
    theme: Theme = build_theme(has_colors, color_enabled, palettes[palette_idx], default_bg)

    while True:
        theme_key = (color_enabled, palette_idx)
        if theme_key != cached_theme_key:
            theme = build_theme(has_colors, color_enabled, palettes[palette_idx], default_bg)
            cached_theme_key = theme_key

        q = filter_text.lower()
        visible = [
            e
            for e in entries
            if not q
            or q in e.directory.lower()
            or q in e.script.lower()
            or q in e.raw_cmd.lower()
            or q in e.ora_label.lower()
            or q in e.freq_label.lower()
        ]

        sort_name = sort_modes[sort_idx]
        if sort_name == "orario":
            visible.sort(key=lambda e: (e.sort_time, e.index))
        elif sort_name == "directory":
            visible.sort(key=lambda e: (e.directory.lower(), e.sort_time, e.index))
        else:
            visible.sort(key=lambda e: e.index)

        if visible:
            selected = max(0, min(selected, len(visible) - 1))
        else:
            selected = 0
            show_modal = False

        stdscr.erase()
        max_y, max_x = stdscr.getmaxyx()

        if max_y < 6 or max_x < 24:
            safe_addnstr(stdscr, 0, 0, "Finestra troppo piccola", max_x)
            stdscr.refresh()
            key = read_key(stdscr)
            if key in (-1, 3, "q", "Q", ord("q"), ord("Q")):
                break
            if key in (curses.KEY_RESIZE, 12, curses.KEY_F5):
                if hasattr(curses, "update_lines_cols"):
                    try:
                        curses.update_lines_cols()
                    except curses.error:
                        pass
                stdscr.clearok(True)
                stdscr.clear()
                cached_theme_key = None
            continue

        mode_tag = "5-campi" if full_cron else "compatto"
        cmd_tag = "raw" if raw_mode else "pulito"
        theme_tag = f"tema: {theme.name}" + (f" ({palette_idx + 1}/{len(palettes)})" if color_enabled and has_colors else "")
        env_tag = f" | env: {len(env_list)}{'!' if has_sensitive_env else ''}" if env_list else ""
        title_left = f" cronlens  ({len(visible)}/{len(entries)} job)"
        title_right = f"[{mode_tag} | {cmd_tag} | ord: {sort_name} | {theme_tag}{env_tag}] "
        safe_addnstr(stdscr, 0, 0, title_left, max_x, theme.title)
        if len(title_left) + len(title_right) < max_x:
            safe_addnstr(stdscr, 0, max_x - len(title_right), title_right, len(title_right), theme.dim)

        table_top = 2
        footer_y = max_y - 1
        list_top = table_top + 2
        list_height = max(1, footer_y - list_top)

        if selected < offset:
            offset = selected
        elif selected >= offset + list_height:
            offset = selected - list_height + 1

        headers = (
            ["MIN", "ORA", "GG", "MESE", "GSET", "DIR", "COMANDO"]
            if full_cron
            else ["ORA", "FREQ", "DIRECTORY", "SCRIPT / COMANDO"]
        )
        rows = [row_cells(e, full_cron=full_cron, raw_mode=raw_mode) for e in visible]
        widths = compute_widths(headers, rows, max_x)
        col_attrs = row_cell_attrs(full_cron=full_cron, theme=theme)

        header_line = " " + format_row(headers, widths)
        sep_line = " " + "  ".join(("-" if ascii_mode else "─") * w for w in widths)
        safe_addnstr(stdscr, table_top, 0, header_line, max_x, theme.title)
        safe_addnstr(stdscr, table_top + 1, 0, sep_line, max_x, theme.dim)

        if not visible:
            safe_addnstr(stdscr, list_top, 1, "Nessun job corrispondente.", max_x - 2, theme.dim)
        else:
            for row_i in range(list_height):
                idx_item = offset + row_i
                if idx_item >= len(visible):
                    break
                y = list_top + row_i
                if idx_item == selected:
                    line_str = " " + format_row(rows[idx_item], widths)
                    padded = line_str.ljust(max_x)
                    safe_addnstr(stdscr, y, 0, padded, max_x, theme.selected)
                else:
                    draw_colored_row(stdscr, y, rows[idx_item], widths, col_attrs, max_x)

        if filtering:
            prompt = f" Filtro: {filter_text}_  (Invio conferma, Esc azzera)"
            safe_addnstr(stdscr, footer_y, 0, prompt, max_x, theme.accent)
        elif status_msg:
            msg_attr = theme.raw if status_is_error else theme.accent
            safe_addnstr(stdscr, footer_y, 0, truncate(f" {status_msg}", max_x), max_x, msg_attr)
        else:
            filter_info = f"  [filtro: {filter_text}]" if filter_text else ""
            env_hint = "  e: env" if env_list else ""
            help_line = (
                f" ↑↓/jk: muovi  /: filtra  s: ordina  f: vista  r: raw{env_hint}  b: B/N  c/C: tema  w: salva  Ctrl+L: redraw  Invio: dettaglio  q: esci{filter_info}"
            )
            safe_addnstr(stdscr, footer_y, 0, truncate(help_line, max_x), max_x, theme.dim)

        stdscr.noutrefresh()

        if show_env_modal:
            draw_env_modal(
                stdscr,
                env_list,
                ascii_mode=ascii_mode,
                theme=theme,
            )
        elif show_modal and visible:
            pos_label = f"({selected + 1}/{len(visible)})"
            draw_detail_modal(
                stdscr,
                visible[selected],
                pos_label,
                ascii_mode=ascii_mode,
                theme=theme,
            )

        curses.doupdate()

        key = read_key(stdscr)
        status_msg = ""
        status_is_error = False
        if key in (-1, 3):
            break
        if key in (curses.KEY_RESIZE, 12, curses.KEY_F5):
            if hasattr(curses, "update_lines_cols"):
                try:
                    curses.update_lines_cols()
                except curses.error:
                    pass
            stdscr.clearok(True)
            if key in (12, curses.KEY_F5):
                # Redraw completo: pulisce lo schermo e forza la reinizializzazione dei colori
                stdscr.clear()
                cached_theme_key = None
            continue

        if show_env_modal:
            if key in (27, 10, 13, curses.KEY_ENTER, " ", "e", "E", "q", "Q"):
                show_env_modal = False
            continue

        if show_modal:
            if key in (27, 10, 13, curses.KEY_ENTER, " ", "q", "Q"):
                show_modal = False
            elif key in (curses.KEY_DOWN, "j"):
                if visible and selected < len(visible) - 1:
                    selected += 1
            elif key in (curses.KEY_UP, "k"):
                if selected > 0:
                    selected -= 1
            elif key in ("b", "B"):
                color_enabled = not color_enabled
            elif key == "c":
                if not color_enabled:
                    color_enabled = True
                else:
                    palette_idx = (palette_idx + 1) % len(palettes)
            elif key == "C":
                if not color_enabled:
                    color_enabled = True
                else:
                    palette_idx = (palette_idx - 1) % len(palettes)
            continue

        if filtering:
            if key == 27:
                filter_text = ""
                filtering = False
                selected = 0
                offset = 0
            elif key in (10, 13, curses.KEY_ENTER):
                filtering = False
            elif key in (curses.KEY_BACKSPACE, 127, 8):
                filter_text = filter_text[:-1]
                selected = 0
                offset = 0
            elif isinstance(key, str) and key.isprintable():
                filter_text += key
                selected = 0
                offset = 0
            elif isinstance(key, int) and 32 <= key <= 126:
                filter_text += chr(key)
                selected = 0
                offset = 0
            continue

        if key in ("q", "Q"):
            break
        elif key in (curses.KEY_DOWN, "j"):
            if visible and selected < len(visible) - 1:
                selected += 1
        elif key in (curses.KEY_UP, "k"):
            if selected > 0:
                selected -= 1
        elif key == curses.KEY_NPAGE:
            if visible:
                selected = min(len(visible) - 1, selected + list_height)
        elif key == curses.KEY_PPAGE:
            selected = max(0, selected - list_height)
        elif key == "g":
            selected = 0
        elif key == "G":
            if visible:
                selected = len(visible) - 1
        elif key == "/":
            filtering = True
        elif key == "f":
            full_cron = not full_cron
        elif key == "r":
            raw_mode = not raw_mode
        elif key in ("e", "E"):
            show_env_modal = True
        elif key in ("b", "B"):
            color_enabled = not color_enabled
        elif key == "c":
            if not color_enabled:
                color_enabled = True
            else:
                palette_idx = (palette_idx + 1) % len(palettes)
        elif key == "C":
            if not color_enabled:
                color_enabled = True
            else:
                palette_idx = (palette_idx - 1) % len(palettes)
        elif key == "s":
            sort_idx = (sort_idx + 1) % len(sort_modes)
            selected = 0
            offset = 0
        elif key in ("w", "W"):
            if config_path:
                ok, msg = save_config(
                    cfg_path=config_path,
                    theme_name=palettes[palette_idx].name,
                    color_enabled=color_enabled,
                    borders_mode=borders_setting,
                    full_cron=full_cron,
                    raw_mode=raw_mode,
                    sort_name=sort_modes[sort_idx],
                )
                status_msg = msg
                status_is_error = not ok
        elif key in (10, 13, curses.KEY_ENTER, " "):
            if visible:
                show_modal = True


def main() -> None:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    parser = argparse.ArgumentParser(description="Visualizzatore curses minimale per crontab.")
    parser.add_argument("source", nargs="?", help="File crontab oppure '-' per stdin (default: crontab -l)")
    parser.add_argument("--config", help="Percorso del file di configurazione INI (default: ~/.config/cronlens/config.ini)")
    parser.add_argument("--theme", help="Nome del tema colore iniziale (es. Classico, Nord, Dracula)")
    parser.add_argument("--raw", action="store_true", help="Non rimuovere .bash_profile e redirect")
    parser.add_argument("--full-cron", action="store_true", help="Mostra i 5 campi cron separati")
    parser.add_argument("--ascii", action="store_true", help="Usa bordi ASCII (+-|) invece di Unicode")
    parser.add_argument("--no-color", action="store_true", help="Avvia in modalita Bianco e Nero")
    args = parser.parse_args()

    cfg = load_config(args.config)

    try:
        c_enc = locale.nl_langinfo(locale.CODESET)
    except (AttributeError, locale.Error):
        c_enc = sys.stdout.encoding or locale.getpreferredencoding(False) or ""

    effective_borders = "ascii" if args.ascii else cfg.borders
    if effective_borders == "ascii":
        ascii_mode = True
    elif effective_borders == "unicode":
        ascii_mode = False
    else:
        ascii_mode = "utf" not in c_enc.lower()

    effective_raw = args.raw or cfg.raw
    effective_full = args.full_cron or cfg.full_cron
    effective_color = False if args.no_color else cfg.color
    effective_theme = args.theme if args.theme else cfg.theme

    lines = read_lines(args.source)
    env_vars = parse_env_vars(lines)
    entries = parse_entries(lines)
    if not entries:
        print("Nessun job attivo trovato nel crontab.")
        return

    if not sys.stdout.isatty():
        _stderr("Errore: questo strumento richiede un terminale interattivo (TTY).")
        sys.exit(1)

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

    try:
        curses.wrapper(
            run_tui,
            entries,
            effective_raw,
            effective_full,
            ascii_mode,
            effective_color,
            effective_theme,
            cfg.sort,
            cfg.config_path,
            effective_borders,
            env_vars,
        )
    except (KeyboardInterrupt, _SignalExit):
        pass
    except curses.error as exc:
        _stderr(f"Errore inizializzando il terminale curses: {exc}")
        sys.exit(1)
    finally:
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    main()

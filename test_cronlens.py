#!/usr/bin/env python3
"""Unit, OOP, and security regression tests for cronlens.py."""

from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import cronlens
from cronlens import (
    AppConfig,
    BoundedReader,
    ConfigStore,
    CronLensApp,
    CronParser,
    CrontabLoader,
    CursesRenderer,
    TextSanitizer,
    ThemeManager,
)


class TestCronlensSecurityAndOOP(unittest.TestCase):
    def test_sample_crontab_regression(self) -> None:
        sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
        lines = CrontabLoader.load_lines(sample_path)
        entries = CronParser.parse_entries(lines)
        env_vars = CronParser.parse_env_vars(lines)

        self.assertEqual(len(entries), 15)
        self.assertEqual(len(env_vars), 3)
        self.assertTrue(any(v.startswith("SHELL=") for v in env_vars))
        self.assertTrue(any(v.startswith("PATH=") for v in env_vars))
        self.assertTrue(any(v.startswith("MAILTO=") for v in env_vars))

        self.assertEqual(entries[0].ora_label, "@reboot")
        self.assertEqual(entries[0].cron_expression, "@reboot")
        self.assertEqual(entries[0].redirect, ">> /var/log/demo/boot.log 2>&1")
        self.assertEqual(entries[1].directory, "NOVA_ARCHIVE")
        self.assertEqual(entries[1].profile, ". $HOME/.bash_profile")
        self.assertEqual(entries[1].redirect, ">/dev/null 2>&1")
        self.assertEqual(entries[3].ora_label, "05:30")
        self.assertEqual(entries[3].cron_expression, "30 05 * * *")
        self.assertEqual(entries[6].redirect, "2>&1")

    def test_sec01_split_cron_lines_strict_lf(self) -> None:
        self.assertEqual(BoundedReader.split_cron_lines("a\nb\n"), ["a", "b"])
        self.assertEqual(BoundedReader.split_cron_lines("a\r\nb\r\n"), ["a", "b"])

        for sep in ("\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"):
            raw = f"0 0 * * * /bin/echo ok{sep}; /bin/id\n"
            lines = BoundedReader.split_cron_lines(raw)
            self.assertEqual(len(lines), 1, f"Failed for separator {sep!r}")
            entries = CronParser.parse_entries(lines)
            self.assertEqual(len(entries), 1)
            self.assertIn("/bin/id", entries[0].raw_line)
            self.assertIn("/bin/id", entries[0].raw_cmd)

    def test_sec02_redirect_and_cd_do_not_hide_shell_metachars(self) -> None:
        d, script, _exe, _opts, _prof, red = CronParser.clean_command(
            "/usr/local/bin/backup.sh --full >/dev/null 2>&1"
        )
        self.assertEqual(d, "-")
        self.assertEqual(script, "/usr/local/bin/backup.sh --full")
        self.assertEqual(red, ">/dev/null 2>&1")

        for suspicious in (
            "/usr/local/bin/backup.sh >/dev/null;/bin/id",
            "/usr/local/bin/backup.sh >/dev/null&&/bin/id",
            "/usr/local/bin/backup.sh >/dev/null|/bin/sh",
            "/usr/local/bin/backup.sh >$(/bin/id)",
            "/usr/local/bin/backup.sh >`/bin/id`",
        ):
            _, script, _, _, _, red = CronParser.clean_command(suspicious)
            self.assertEqual(red, "-", f"Redirect should not match: {suspicious}")
            self.assertEqual(script, suspicious)

        for suspicious_cd in (
            "cd $(/bin/id) && ./run.sh",
            "cd `/bin/id` && ./run.sh",
            "cd /tmp|/bin/sh && ./run.sh",
        ):
            d, script, _, _, _, _ = CronParser.clean_command(suspicious_cd)
            self.assertEqual(d, "-", f"cd should not match: {suspicious_cd}")
            self.assertEqual(script, suspicious_cd)

    def test_sec02_parse_env_vars_and_sensitivity(self) -> None:
        lines = [
            "# comment",
            "SHELL=/bin/bash",
            "LD_PRELOAD=/tmp/libtest.so",
            "CUSTOM_VAR=ok",
            "0 * * * * /usr/bin/true",
        ]
        env_vars = CronParser.parse_env_vars(lines)
        self.assertEqual(
            env_vars,
            ["SHELL=/bin/bash", "LD_PRELOAD=/tmp/libtest.so", "CUSTOM_VAR=ok"],
        )
        self.assertTrue(CronParser.is_sensitive_env("SHELL=/bin/bash"))
        self.assertTrue(CronParser.is_sensitive_env("LD_PRELOAD=/tmp/libtest.so"))
        self.assertFalse(CronParser.is_sensitive_env("CUSTOM_VAR=ok"))

    def test_sec03_redirect_regex_linear_time(self) -> None:
        long_spaces = "cmd" + (" " * 100_000) + "end"
        long_arrows = (" >" * 50_000) + " "
        start = time.monotonic()
        CronParser.clean_command(long_spaces)
        CronParser.clean_command(long_arrows)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.5, f"Potential ReDoS detected: took {elapsed:.3f}s")

    def test_sec04_sanitize_text_and_stderr(self) -> None:
        dirty = "ok\t\x00\x1b[31mred\x9b32m\x9d0;title\x07\nline2\r\u202erev\u200b\ufeffàè"
        cleaned = TextSanitizer.sanitize(dirty)
        self.assertEqual(cleaned, "ok [31mred32m0;titleline2revàè")
        for forbidden in ("\x00", "\x1b", "\x9b", "\x9d", "\n", "\r", "\u202e", "\u200b", "\ufeff"):
            self.assertNotIn(forbidden, cleaned)

        self.assertEqual(TextSanitizer.truncate("abcdef", 4), "abc…")
        self.assertEqual(TextSanitizer.truncate("ab", 4), "ab")

        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            TextSanitizer.stderr("Error: \x1b[31mpath\nnext")
        self.assertEqual(buf.getvalue(), "Error: [31mpathnext\n")

    def test_sec05_xdg_relative_ignored_and_save_config_hardened(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative/dir"}, clear=False):
            xdg_path, _ = ConfigStore.default_paths()
            expected = os.path.join(os.path.expanduser("~"), ".config", "cronlens", "config.ini")
            self.assertEqual(xdg_path, expected)

        with tempfile.TemporaryDirectory() as tmpdir:
            abs_xdg = os.path.join(tmpdir, "xdg")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": abs_xdg}, clear=False):
                xdg_path, _ = ConfigStore.default_paths()
                self.assertEqual(xdg_path, os.path.join(abs_xdg, "cronlens", "config.ini"))

            cfg_dir = os.path.join(tmpdir, "cfgdir")
            cfg_file = os.path.join(cfg_dir, "config.ini")
            ok, _msg = ConfigStore.save(
                AppConfig(
                    theme="Nord",
                    color=True,
                    borders="ascii",
                    full_cron=True,
                    raw=False,
                    sort="time",
                    config_path=cfg_file,
                )
            )
            self.assertTrue(ok)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(cfg_dir).st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(os.stat(cfg_file).st_mode), 0o600)
            self.assertEqual(os.listdir(cfg_dir), ["config.ini"])

            loaded = ConfigStore.load(cfg_file)
            self.assertEqual(loaded.theme, "Nord")
            self.assertEqual(loaded.borders, "ascii")
            self.assertTrue(loaded.full_cron)
            self.assertEqual(loaded.sort, "time")

            real_target = os.path.join(tmpdir, "victim.txt")
            with open(real_target, "w", encoding="utf-8") as fh:
                fh.write("ORIGINAL_CONTENT")
            symlink_cfg = os.path.join(tmpdir, "link.ini")
            try:
                os.symlink(real_target, symlink_cfg)
                ok_sym, msg_sym = ConfigStore.save(
                    AppConfig(theme="Nord", config_path=symlink_cfg)
                )
            except OSError:
                with mock.patch.object(os.path, "islink", return_value=True):
                    ok_sym, msg_sym = ConfigStore.save(
                        AppConfig(theme="Nord", config_path=real_target)
                    )
            self.assertFalse(ok_sym)
            self.assertIn("symlink", msg_sym.lower())
            with open(real_target, "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "ORIGINAL_CONTENT")

    def test_sec06_bounded_reads(self) -> None:
        small = io.BytesIO(b"hello")
        self.assertEqual(BoundedReader.read_bytes(small, 5, "test"), b"hello")

        too_big = io.BytesIO(b"abcdef")
        with self.assertRaises(ValueError):
            BoundedReader.read_bytes(too_big, 5, "test")

        if os.path.exists("/dev/zero"):
            res = subprocess.run(
                [sys.executable, os.path.join(os.path.dirname(__file__), "cronlens.py"), "/dev/zero"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 1)
            self.assertIn("limit", res.stderr.lower())

        with tempfile.TemporaryDirectory() as tmpdir:
            big_cfg = os.path.join(tmpdir, "big.ini")
            with open(big_cfg, "wb") as fh:
                fh.write(b"[ui]\ntheme = " + b"A" * (ConfigStore.MAX_CONFIG_BYTES + 10))
            buf = io.StringIO()
            with mock.patch.object(sys, "stderr", buf):
                cfg = ConfigStore.load(big_cfg)
            self.assertEqual(cfg.theme, "Classic")
            self.assertIn("limit", buf.getvalue().lower())

    def test_sec07_parse_entries_unicode_and_large_numbers(self) -> None:
        lines = [
            "² 5 * * * /bin/echo unicode_digit",
            f"{'9' * 5000} 1 * * * /bin/echo huge_digit",
            "99 99 * * * /bin/echo out_of_range",
            "05 07 * * * /bin/echo valid",
        ]
        entries = CronParser.parse_entries(lines)
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0].ora_label, "² 5")
        self.assertEqual(entries[1].ora_label, f"{'9' * 5000} 1")
        self.assertEqual(entries[2].ora_label, "99 99")
        self.assertEqual(entries[3].ora_label, "07:05")

    def test_sec08_find_crontab_prefers_system_path(self) -> None:
        if os.name != "posix":
            with mock.patch.object(
                cronlens.shutil,
                "which",
                side_effect=lambda name, path=None: "/usr/bin/crontab" if path else "/tmp/fake/crontab",
            ):
                self.assertEqual(CrontabLoader.find_crontab_binary(), "/usr/bin/crontab")
            return
        sys_crontab = None
        for candidate in ("/usr/bin/crontab", "/bin/crontab"):
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                sys_crontab = candidate
                break

        with tempfile.TemporaryDirectory() as tmpdir:
            fake = os.path.join(tmpdir, "crontab")
            with open(fake, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\necho fake\n")
            os.chmod(fake, 0o755)
            fake_path = tmpdir + os.pathsep + os.environ.get("PATH", "")
            with mock.patch.dict(os.environ, {"PATH": fake_path}, clear=False):
                found = CrontabLoader.find_crontab_binary()
            if sys_crontab is not None:
                self.assertEqual(found, sys_crontab)
            else:
                self.assertEqual(found, fake)

    def test_oop_theme_manager_and_app_state(self) -> None:
        tm = ThemeManager(initial_theme="Ocean", color_enabled=True)
        self.assertEqual(tm.current_palette.name, "Ocean")
        tm.cycle_palette(1)
        self.assertEqual(tm.current_palette.name, "Forest")
        tm.toggle_color()
        self.assertFalse(tm.color_enabled)
        self.assertEqual(tm.current_theme.name, "B&W")
        # Cycling while B&W re-enables color on the current palette
        tm.cycle_palette(1)
        self.assertTrue(tm.color_enabled)
        self.assertEqual(tm.current_palette.name, "Forest")

        entries = CronParser.parse_entries(
            [
                "30 12 * * * cd ZETA && ./z.sh",
                "00 05 * * * cd ALPHA && ./a.sh",
            ]
        )
        app = CronLensApp(
            entries=entries,
            env_vars=["PATH=/usr/bin"],
            config=AppConfig(),
            ascii_mode=True,
        )
        self.assertTrue(app.has_sensitive_env)
        # Default sort: original
        self.assertEqual([e.directory for e in app._visible_entries()], ["ZETA", "ALPHA"])
        # Cycle sort -> time
        app._handle_main_key("s", 2, 10)
        self.assertEqual([e.directory for e in app._visible_entries()], ["ALPHA", "ZETA"])
        # Filter -> zeta
        app.filter_text = "zeta"
        self.assertEqual([e.directory for e in app._visible_entries()], ["ZETA"])
        # Width calculation sanity check
        widths = CursesRenderer.compute_widths(["ORA", "DIR", "CMD"], [["05:00", "ALPHA", "./a.sh"]], 80)
        self.assertEqual(len(widths), 3)
        self.assertTrue(all(w >= 3 for w in widths))

    def test_rev01_ascii_mode_and_unicode_encode_fallback(self) -> None:
        self.assertEqual(TextSanitizer.truncate("abcdef", 5, ascii_mode=True), "ab...")
        self.assertEqual(TextSanitizer.truncate("abcdef", 4, ascii_mode=True), "a...")
        self.assertEqual(TextSanitizer.truncate("abcdef", 3, ascii_mode=True), "ab.")
        self.assertEqual(TextSanitizer.truncate("abcdef", 2, ascii_mode=True), "a.")
        self.assertEqual(TextSanitizer.truncate("abcdef", 1, ascii_mode=True), "a")
        self.assertEqual(TextSanitizer.truncate("abcd", 4, ascii_mode=True), "abcd")

        row = CursesRenderer.format_row(["05:30", "very_long_command.sh"], [5, 10], ascii_mode=True)
        self.assertTrue(row.isascii())
        self.assertIn("...", row)

        written: list[tuple[int, int, str, int, int]] = []

        class _AsciiOnlyWin:
            def addnstr(self, y: int, x: int, text: str, max_len: int, attr: int = 0) -> None:
                text.encode("ascii")
                written.append((y, x, text, max_len, attr))

        win = _AsciiOnlyWin()
        CursesRenderer.safe_addnstr(win, 1, 0, "café ↑↓ ok", 20, 0)  # type: ignore[arg-type]
        self.assertEqual(len(written), 1)
        self.assertTrue(written[0][2].isascii())
        self.assertIn("ok", written[0][2])

        written.clear()
        app = CronLensApp(entries=[], env_vars=[], config=AppConfig(), ascii_mode=True)
        app._render_footer(win, 23, 80, cronlens.Theme.monochrome())  # type: ignore[arg-type]
        self.assertEqual(len(written), 1)
        _y, _x, footer_text, max_len, _attr = written[0]
        self.assertTrue(footer_text.isascii())
        self.assertIn("Up/Dn", footer_text)
        self.assertLessEqual(max_len, 79)

    def test_rev03_env_vars_with_spaces_around_equals(self) -> None:
        lines = [
            "PATH = /usr/local/bin:/usr/bin",
            "LD_PRELOAD = /tmp/libtest.so",
            "CUSTOM_VAR = a b c d e f",
            "30 05 * * * /usr/bin/backup.sh",
        ]
        env_vars = CronParser.parse_env_vars(lines)
        entries = CronParser.parse_entries(lines)
        self.assertEqual(len(env_vars), 3)
        self.assertEqual(len(entries), 1)
        self.assertTrue(CronParser.is_sensitive_env(env_vars[0]))
        self.assertTrue(CronParser.is_sensitive_env(env_vars[1]))
        self.assertFalse(CronParser.is_sensitive_env(env_vars[2]))

    def test_rev04_build_theme_honors_palette_sel_fg(self) -> None:
        sunset = next(p for p in ThemeManager.PALETTES if p.name == "Sunset")
        ocean = next(p for p in ThemeManager.PALETTES if p.name == "Ocean")
        recorded: dict[int, tuple[int, int]] = {}

        def _fake_init_pair(pair_id: int, fg: int, bg: int) -> None:
            recorded[pair_id] = (fg, bg)

        with mock.patch.object(cronlens.curses, "init_pair", side_effect=_fake_init_pair), \
             mock.patch.object(cronlens.curses, "color_pair", side_effect=lambda n: n * 256):
            ThemeManager.build_theme(True, True, sunset, -1)
            self.assertEqual(recorded[3], (cronlens.curses.COLOR_BLACK, sunset.sel_bg))
            ThemeManager.build_theme(True, True, ocean, -1)
            self.assertEqual(recorded[3], (cronlens.curses.COLOR_WHITE, ocean.sel_bg))

    def test_rev07_save_display_path_exact_home_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_home = os.path.join(tmpdir, "user")
            sibling_dir = os.path.join(tmpdir, "user2")
            cfg_file = os.path.join(sibling_dir, "config.ini")
            with mock.patch.object(os.path, "expanduser", return_value=fake_home):
                ok, msg = ConfigStore.save(AppConfig(config_path=cfg_file))
            self.assertTrue(ok)
            self.assertIn(cfg_file, msg)
            self.assertNotIn("~2", msg)

    def test_rev09_filter_matches_cron_expression(self) -> None:
        entries = CronParser.parse_entries(
            [
                "30 05 * * * /usr/bin/backup.sh",
                "15 14 * * 1-5 /usr/bin/report.sh",
            ]
        )
        self.assertTrue(entries[0].matches_filter("30 05"))
        self.assertTrue(entries[0].matches_filter("05:30"))
        self.assertFalse(entries[1].matches_filter("30 05"))
        self.assertTrue(entries[1].matches_filter("15 14 * * 1-5"))

    def test_rev02_scrollable_modals_and_key_navigation(self) -> None:
        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created_wins: list[_FakeWin] = []

        def _fake_newwin(h: int, w: int, _sy: int, _sx: int) -> _FakeWin:
            win = _FakeWin(h, w)
            created_wins.append(win)
            return win

        stdscr = _FakeWin(16, 70)
        env_vars = [f"VAR_{i:02d}=value_{i:02d}" for i in range(25)] + [
            "LD_PRELOAD=/tmp/audit_target.so"
        ]
        theme = cronlens.Theme.monochrome()

        with mock.patch.object(cronlens.curses, "newwin", side_effect=_fake_newwin):
            off0, max_scroll, page = CursesRenderer.draw_env_modal(
                stdscr, env_vars, ascii_mode=True, theme=theme, scroll_offset=0  # type: ignore[arg-type]
            )
            self.assertEqual(off0, 0)
            self.assertGreater(max_scroll, 0)
            self.assertGreaterEqual(page, 1)
            self.assertFalse(any("LD_PRELOAD" in line for line in created_wins[-1].lines))
            self.assertTrue(any("[1-" in line for line in created_wins[-1].lines))

            off_end, max_scroll2, _ = CursesRenderer.draw_env_modal(
                stdscr, env_vars, ascii_mode=True, theme=theme, scroll_offset=999  # type: ignore[arg-type]
            )
            self.assertEqual(off_end, max_scroll2)
            self.assertTrue(any("LD_PRELOAD=/tmp/audit_target.so" in line for line in created_wins[-1].lines))

            long_cmd = "/usr/local/bin/job.sh " + " ".join(f"--arg{i}=val{i}" for i in range(40))
            long_entry = CronParser.parse_entries([f"00 03 * * * {long_cmd}"])[0]
            d_off0, d_max, _ = CursesRenderer.draw_detail_modal(
                stdscr, long_entry, "(1/1)", ascii_mode=True, theme=theme, scroll_offset=0  # type: ignore[arg-type]
            )
            self.assertEqual(d_off0, 0)
            self.assertGreater(d_max, 0)
            d_off_end, _, _ = CursesRenderer.draw_detail_modal(
                stdscr, long_entry, "(1/1)", ascii_mode=True, theme=theme, scroll_offset=999  # type: ignore[arg-type]
            )
            self.assertEqual(d_off_end, d_max)
            self.assertTrue(any("--arg39=val39" in line for line in created_wins[-1].lines))

        entries = CronParser.parse_entries(
            [
                "00 01 * * * /bin/one",
                "00 02 * * * /bin/two",
            ]
        )
        app = CronLensApp(entries=entries, env_vars=env_vars, config=AppConfig(), ascii_mode=True)
        app.show_env_modal = True
        app.env_modal_max_scroll = 15
        app.env_modal_page = 5
        app._handle_env_modal_key("j")
        self.assertEqual(app.env_modal_offset, 1)
        app._handle_env_modal_key(cronlens.curses.KEY_NPAGE)
        self.assertEqual(app.env_modal_offset, 6)
        app._handle_env_modal_key("G")
        self.assertEqual(app.env_modal_offset, 15)
        app._handle_env_modal_key("g")
        self.assertEqual(app.env_modal_offset, 0)
        app._handle_env_modal_key(27)
        self.assertFalse(app.show_env_modal)

        app.show_modal = True
        app.detail_modal_max_scroll = 10
        app.detail_modal_total_rows = 15
        app.detail_modal_page = 4
        app._handle_detail_modal_key(cronlens.curses.KEY_NPAGE, 2)
        self.assertEqual(app.detail_modal_offset, 4)
        self.assertEqual(app.detail_modal_cursor, 4)
        app._handle_detail_modal_key("G", 2)
        self.assertEqual(app.detail_modal_offset, 10)
        self.assertEqual(app.detail_modal_cursor, 14)
        # Up/Down navigates rows inside Job Details; Left/Right switches job and resets cursor/scroll
        app._handle_detail_modal_key("k", 2)
        self.assertEqual(app.detail_modal_cursor, 13)
        app._handle_detail_modal_key(cronlens.curses.KEY_RIGHT, 2)
        self.assertEqual(app.selected, 1)
        self.assertEqual(app.detail_modal_cursor, 0)
        self.assertEqual(app.detail_modal_offset, 0)

    def test_rev06_compute_widths_narrow_terminal_no_overflow(self) -> None:
        headers = ["MIN", "HOUR", "DOM", "MON", "DOW", "DIR", "COMMAND"]
        rows = [["*/15", "0-23", "*", "*", "1-5", "/opt/very/long/directory", "/usr/local/bin/backup.sh --full"]]
        self.assertEqual(CursesRenderer.column_gap(7, 80), 2)
        self.assertEqual(CursesRenderer.column_gap(7, 30), 1)

        for total_width in range(24, 85):
            gap = CursesRenderer.column_gap(len(headers), total_width)
            widths = CursesRenderer.compute_widths(headers, rows, total_width, gap=gap)
            self.assertEqual(len(widths), 7)
            self.assertTrue(all(w >= 1 for w in widths))
            if total_width >= 30:
                self.assertTrue(all(w >= 3 for w in widths), f"width={total_width}, widths={widths}")
            rendered_len = 1 + sum(widths) + (len(widths) - 1) * gap
            self.assertLessEqual(
                rendered_len,
                total_width,
                f"Overflow at total_width={total_width}: rendered_len={rendered_len}, widths={widths}",
            )
            row_str = " " + CursesRenderer.format_row(rows[0], widths, ascii_mode=True, gap=gap)
            self.assertLessEqual(len(row_str), total_width)

    def test_cli_version_flags_and_pyproject_sync(self) -> None:
        pyproject_path = os.path.join(os.path.dirname(__file__), "pyproject.toml")
        with open(pyproject_path, "r", encoding="utf-8") as fh:
            content = fh.read()
        self.assertIn(f'version = "{cronlens.__version__}"', content)

        for flag in ("-v", "-V", "--version"):
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["cronlens", flag]), \
                 mock.patch.object(sys, "stdout", buf):
                with self.assertRaises(SystemExit) as cm:
                    cronlens.main()
            self.assertEqual(cm.exception.code, 0)
            self.assertEqual(buf.getvalue().strip(), f"cronlens {cronlens.__version__}")

    def test_rev05_read_system_crontab_bounded_and_timeout(self) -> None:
        import threading

        class _FakeProc:
            def __init__(self, stdout_data: bytes, stderr_data: bytes = b"", rc: int = 0) -> None:
                self.stdout = io.BytesIO(stdout_data)
                self.stderr = io.BytesIO(stderr_data)
                self.returncode = rc
                self.killed = False

            def kill(self) -> None:
                self.killed = True

            def wait(self, timeout: float | None = None) -> int:
                return self.returncode

        # 1. Normal read
        ok_proc = _FakeProc(b"30 05 * * * /bin/backup.sh\n")
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=ok_proc):
            lines = CrontabLoader._read_system_crontab()
        self.assertEqual(lines, ["30 05 * * * /bin/backup.sh"])

        # 2. Oversized output killed before full buffering
        big_proc = _FakeProc(b"A" * 200)
        err_buf = io.StringIO()
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(CrontabLoader, "MAX_CRONTAB_BYTES", 64), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=big_proc), \
             mock.patch.object(sys, "stderr", err_buf):
            with self.assertRaises(SystemExit) as cm:
                CrontabLoader._read_system_crontab()
        self.assertEqual(cm.exception.code, 1)
        self.assertTrue(big_proc.killed)
        self.assertIn("limit", err_buf.getvalue().lower())

        # 3. Non-zero exit reports stderr
        fail_proc = _FakeProc(b"", b"no crontab for testuser\n", rc=1)
        err_buf = io.StringIO()
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=fail_proc), \
             mock.patch.object(sys, "stderr", err_buf):
            with self.assertRaises(SystemExit) as cm:
                CrontabLoader._read_system_crontab()
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("no crontab for testuser", err_buf.getvalue())

        # 4. Timeout kills hung process
        unblock = threading.Event()

        class _BlockingStream:
            def read(self, _n: int = -1) -> bytes:
                unblock.wait(timeout=2.0)
                return b""

            def close(self) -> None:
                pass

        class _HungProc:
            def __init__(self) -> None:
                self.stdout = _BlockingStream()
                self.stderr = io.BytesIO(b"")
                self.returncode = -9
                self.killed = False

            def kill(self) -> None:
                self.killed = True
                unblock.set()

            def wait(self, timeout: float | None = None) -> int:
                return self.returncode

        hung_proc = _HungProc()
        err_buf = io.StringIO()
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(CrontabLoader, "TIMEOUT_SEC", 0.05), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=hung_proc), \
             mock.patch.object(sys, "stderr", err_buf):
            with self.assertRaises(SystemExit) as cm:
                CrontabLoader._read_system_crontab()
        self.assertEqual(cm.exception.code, 1)
        self.assertTrue(hung_proc.killed)
        self.assertIn("timeout", err_buf.getvalue().lower())

    def test_rev10_parser_percent_quotes_and_chained_commands(self) -> None:
        # Percent in redirect or cd target must not hide cron stdin/newline payload
        _d, script, _exe, _opts, _prof, red = CronParser.clean_command(
            "/usr/bin/job.sh >/tmp/out%injected_stdin"
        )
        self.assertEqual(red, "-")
        self.assertEqual(script, "/usr/bin/job.sh >/tmp/out%injected_stdin")

        d_cd, script_cd, _, _, _, _ = CronParser.clean_command("cd /tmp%foo && ./run.sh")
        self.assertEqual(d_cd, "-")
        self.assertEqual(script_cd, "cd /tmp%foo && ./run.sh")

        # Preserves original quoting in Options
        exe, opts = CronParser.split_executable_and_options(
            './ping_partners.sh --tag "scheduled-check" --strict'
        )
        self.assertEqual(exe, "./ping_partners.sh")
        self.assertEqual(opts, '--tag "scheduled-check" --strict')

        # Handles quoted executable path and quoted shell operators safely
        exe2, opts2 = CronParser.split_executable_and_options(
            '"/opt/my app/run.sh" --msg "a; b && c | d"'
        )
        self.assertEqual(exe2, "/opt/my app/run.sh")
        self.assertEqual(opts2, '--msg "a; b && c | d"')

        # Keeps unquoted chained commands intact instead of leaking into Options
        exe3, opts3 = CronParser.split_executable_and_options("./step1.sh --fast && ./step2.sh")
        self.assertEqual(exe3, "./step1.sh --fast && ./step2.sh")
        self.assertEqual(opts3, "-")

        exe4, opts4 = CronParser.split_executable_and_options('./gen.sh | mail -s "rep" ops@x')
        self.assertEqual(exe4, './gen.sh | mail -s "rep" ops@x')
        self.assertEqual(opts4, "-")

    def test_rev11_render_loop_caches(self) -> None:
        entries = CronParser.parse_entries(
            [
                "30 12 * * * cd ZETA && ./z.sh",
                "00 05 * * * cd ALPHA && ./a.sh",
            ]
        )
        app = CronLensApp(entries=entries, env_vars=[], config=AppConfig(), ascii_mode=True)

        v1 = app._visible_entries()
        v2 = app._visible_entries()
        self.assertIs(v1, v2)

        # Mutating filter invalidates cache automatically
        app.filter_text = "alpha"
        v3 = app._visible_entries()
        self.assertIsNot(v3, v1)
        self.assertEqual(len(v3), 1)

        # Layout cache hit and invalidation on width / full_cron changes
        l1 = app._table_layout(v3, 80)
        l2 = app._table_layout(v3, 80)
        self.assertIs(l1, l2)

        l3 = app._table_layout(v3, 60)
        self.assertIsNot(l3, l1)

        app.full_cron = True
        l4 = app._table_layout(v3, 60)
        self.assertIsNot(l4, l3)
        self.assertEqual(len(l4[0]), 8)

    def test_controller_filter_pagination_and_config_errors(self) -> None:
        entries = CronParser.parse_entries(
            [f"{i:02d} 01 * * * cd DIR_{10 - i:02d} && ./job_{i}.sh" for i in range(10)]
        )
        app = CronLensApp(entries=entries, env_vars=[], config=AppConfig(), ascii_mode=True)

        # Pagination and g/G navigation
        app._handle_main_key(cronlens.curses.KEY_NPAGE, 10, 4)
        self.assertEqual(app.selected, 4)
        app._handle_main_key(cronlens.curses.KEY_PPAGE, 10, 4)
        self.assertEqual(app.selected, 0)
        app._handle_main_key("G", 10, 4)
        self.assertEqual(app.selected, 9)
        app._handle_main_key("g", 10, 4)
        self.assertEqual(app.selected, 0)

        # Sort cycling: original -> time -> directory
        app._handle_main_key("s", 10, 4)
        self.assertEqual(app.SORT_MODES[app.sort_idx], "time")
        app._handle_main_key("s", 10, 4)
        self.assertEqual(app.SORT_MODES[app.sort_idx], "directory")
        self.assertEqual(app._visible_entries()[0].directory, "DIR_01")

        # Filter mode typing, backspace, Enter confirm, Esc clear
        app._handle_main_key("/", 10, 4)
        self.assertTrue(app.filtering)
        for ch in "dir_01x":
            app._handle_filter_key(ch)
        app._handle_filter_key(cronlens.curses.KEY_BACKSPACE)
        self.assertEqual(app.filter_text, "dir_01")
        app._handle_filter_key(10)  # Enter keeps filter
        self.assertFalse(app.filtering)
        self.assertEqual(len(app._visible_entries()), 1)

        app._handle_main_key("/", 1, 4)
        app._handle_filter_key(27)  # Esc clears filter
        self.assertFalse(app.filtering)
        self.assertEqual(app.filter_text, "")
        self.assertEqual(len(app._visible_entries()), 10)

        # ConfigStore.load: malformed INI falls back to defaults; missing explicit exits 1
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_ini = os.path.join(tmpdir, "bad.ini")
            with open(bad_ini, "w", encoding="utf-8") as fh:
                fh.write("not a valid ini header\n")
            err_buf = io.StringIO()
            with mock.patch.object(sys, "stderr", err_buf):
                cfg = ConfigStore.load(bad_ini)
            self.assertEqual(cfg.theme, "Classic")
            self.assertIn("warning", err_buf.getvalue().lower())

            missing_ini = os.path.join(tmpdir, "does_not_exist.ini")
            err_buf = io.StringIO()
            with mock.patch.object(sys, "stderr", err_buf):
                with self.assertRaises(SystemExit) as cm:
                    ConfigStore.load(missing_ini)
            self.assertEqual(cm.exception.code, 1)

    def test_v130_job_comments_parsing_filter_and_detail_modal(self) -> None:
        sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
        sample_entries = CronParser.parse_entries(CrontabLoader.load_lines(sample_path))
        self.assertEqual(sample_entries[0].comment, "1. Startup job on system boot")
        self.assertEqual(
            sample_entries[1].comment,
            "2. Daily job using @daily macro and user profile sourcing",
        )

        lines = [
            "# ====================================",
            "# File header separated by blank line",
            "",
            "# -----",
            "# Nightly DB dump",
            "# Keeps 7 days of snapshots",
            "00 02 * * * /usr/local/bin/dump_db.sh",
            "# Detached comment before malformed line",
            "bad line",
            "15 03 * * * cd /opt && /usr/local/bin/no_comment.sh",
        ]
        entries = CronParser.parse_entries(lines)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].comment, "Nightly DB dump\nKeeps 7 days of snapshots")
        self.assertEqual(entries[1].comment, "-")
        self.assertTrue(entries[0].matches_filter("snapshots"))
        self.assertFalse(entries[1].matches_filter("-"))

        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created: list[_FakeWin] = []
        with mock.patch.object(
            cronlens.curses, "newwin", side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1]
        ):
            CursesRenderer.draw_detail_modal(
                _FakeWin(24, 80), entries[0], "(1/2)", ascii_mode=True, theme=cronlens.Theme.monochrome()  # type: ignore[arg-type]
            )
        rendered_text = "\n".join(created[-1].lines)
        self.assertIn("Comment", rendered_text)
        self.assertIn("Nightly DB dump", rendered_text)
        self.assertIn("Keeps 7 days of snapshots", rendered_text)

    def test_v130_skipped_malformed_lines_and_header_badge(self) -> None:
        lines = [
            "# comment",
            "SHELL=/bin/bash",
            "",
            "malformed_one",
            "00 05 * * * /bin/ok.sh",
            "only four fields here",
            "@reboot /bin/boot.sh",
        ]
        skipped = CronParser.parse_skipped_lines(lines)
        self.assertEqual(skipped, [(4, "malformed_one"), (6, "only four fields here")])

        entries = CronParser.parse_entries(lines)
        app = CronLensApp(
            entries=entries,
            env_vars=["SHELL=/bin/bash"],
            config=AppConfig(),
            ascii_mode=True,
            skipped_lines=skipped,
        )

        class _CaptureWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        win = _CaptureWin(24, 140)
        app._render(win, entries, 24, 140)  # type: ignore[arg-type]
        self.assertTrue(any("skipped: 2!" in line for line in win.lines))

    def test_v130_theme_picker_modal_preview_apply_and_cancel(self) -> None:
        entries = CronParser.parse_entries(["00 05 * * * /bin/ok.sh"])
        app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(theme="Classic", color=False),
            ascii_mode=True,
        )
        self.assertEqual(app.theme_manager.palette_idx, 0)
        self.assertFalse(app.theme_manager.color_enabled)

        # Open picker, preview next theme, then cancel with Esc -> restores Classic + B&W
        app._handle_main_key("t", 1, 10)
        self.assertTrue(app.show_theme_modal)
        app._handle_theme_modal_key("j")
        self.assertEqual(app.theme_modal_cursor, 1)
        self.assertEqual(app.theme_manager.palette_idx, 1)
        self.assertTrue(app.theme_manager.color_enabled)
        app._handle_theme_modal_key(27)  # Esc cancels
        self.assertFalse(app.show_theme_modal)
        self.assertEqual(app.theme_manager.palette_idx, 0)
        self.assertFalse(app.theme_manager.color_enabled)

        # Open picker again, jump to last theme with G, apply with Enter
        app._handle_main_key("T", 1, 10)
        app._handle_theme_modal_key("G")
        last_idx = len(app.theme_manager.palettes) - 1
        self.assertEqual(app.theme_modal_cursor, last_idx)
        app._handle_theme_modal_key(10)  # Enter confirms
        self.assertFalse(app.show_theme_modal)
        self.assertEqual(app.theme_manager.palette_idx, last_idx)
        self.assertTrue(app.theme_manager.color_enabled)

        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created: list[_FakeWin] = []
        with mock.patch.object(
            cronlens.curses, "newwin", side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1]
        ):
            off, max_scroll, _page = CursesRenderer.draw_theme_modal(
                _FakeWin(12, 70),  # type: ignore[arg-type]
                app.theme_manager.palettes,
                cursor_idx=last_idx,
                active_idx=0,
                color_enabled=True,
                ascii_mode=True,
                theme=cronlens.Theme.monochrome(),
                scroll_offset=0,
            )
        self.assertGreater(max_scroll, 0)
        self.assertGreater(off, 0)
        self.assertTrue(any(app.theme_manager.palettes[last_idx].name in line for line in created[-1].lines))

    def test_v130_help_modal_rendering_and_scrolling(self) -> None:
        entries = CronParser.parse_entries(["00 05 * * * /bin/ok.sh"])
        app = CronLensApp(entries=entries, env_vars=[], config=AppConfig(), ascii_mode=True)
        topic_count = len(CursesRenderer.help_topics(ascii_mode=True))

        app._handle_main_key("?", 1, 10)
        self.assertTrue(app.show_help_modal)
        self.assertEqual(app.help_modal_view, "list")
        app.help_modal_page = 4
        app._handle_help_modal_key("j")
        self.assertEqual(app.help_modal_cursor, 1)
        app._handle_help_modal_key(cronlens.curses.KEY_NPAGE)
        self.assertEqual(app.help_modal_cursor, 5)
        app._handle_help_modal_key("G")
        self.assertEqual(app.help_modal_cursor, topic_count - 1)
        app._handle_help_modal_key("g")
        self.assertEqual(app.help_modal_cursor, 0)
        app._handle_help_modal_key("h")
        self.assertFalse(app.show_help_modal)

        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created: list[_FakeWin] = []
        with mock.patch.object(
            cronlens.curses, "newwin", side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1]
        ):
            off, max_scroll, _ = CursesRenderer.draw_help_modal(
                _FakeWin(12, 70), ascii_mode=True, theme=cronlens.Theme.monochrome(), scroll_offset=0  # type: ignore[arg-type]
            )
        self.assertEqual(off, 0)
        self.assertGreater(max_scroll, 0)
        rendered = "\n".join(created[-1].lines)
        self.assertIn("Keyboard Shortcuts", rendered)
        self.assertIn("Up/Dn", rendered)
        self.assertIn("Enter: details & examples", rendered)

    def test_v140_list_themes_ansi_and_plain_output(self) -> None:
        ansi_out = ThemeManager.format_theme_list(active_theme="Nord", use_ansi=True)
        self.assertIn("\x1b[", ansi_out)
        self.assertIn("\x1b[1;38;5;", ansi_out)
        self.assertIn("* Nord", ansi_out)
        self.assertIn("[8-color]", ansi_out)
        self.assertIn("[256-color]", ansi_out)

        plain_out = ThemeManager.format_theme_list(active_theme="Nord", use_ansi=False)
        self.assertNotIn("\x1b[", plain_out)
        self.assertIn("* Nord", plain_out)
        self.assertIn("[SELECTED]", plain_out)

        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["cronlens", "--list-themes", "--no-color"]), \
             mock.patch.object(sys, "stdout", buf):
            cronlens.main()
        self.assertNotIn("\x1b[", buf.getvalue())
        self.assertIn("Available cronlens themes", buf.getvalue())

        buf_ansi = io.StringIO()
        with mock.patch.object(sys, "argv", ["cronlens", "--list-themes", "--color"]), \
             mock.patch.object(sys, "stdout", buf_ansi):
            cronlens.main()
        self.assertIn("\x1b[", buf_ansi.getvalue())

    def test_v140_json_export_and_stdin_without_tty(self) -> None:
        import json

        sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
        buf = io.StringIO()
        with mock.patch.object(
            sys, "argv", ["cronlens", "--json", "--sort", "time", sample_path]
        ), mock.patch.object(sys, "stdout", buf):
            cronlens.main()
        data = json.loads(buf.getvalue())
        self.assertEqual(data["version"], cronlens.__version__)
        self.assertFalse(data["system_crontab"])
        self.assertEqual(len(data["jobs"]), 15)
        self.assertEqual(len(data["env_vars"]), 3)
        self.assertEqual(data["skipped_lines"], [])
        # Earliest fixed-time job in sample_crontab.txt is 00:00
        self.assertEqual(data["jobs"][0]["schedule"]["time_label"], "00:00")

        # Stdin pipe with --json works without requiring a TTY or /dev/tty
        fake_stdin = types.SimpleNamespace(
            buffer=io.BytesIO(b"# Backup\n30 04 * * * /usr/bin/backup.sh\nbad_line\n")
        )
        buf_stdin = io.StringIO()
        with mock.patch.object(sys, "argv", ["cronlens", "--json", "-"]), \
             mock.patch.object(sys, "stdin", fake_stdin), \
             mock.patch.object(sys, "stdout", buf_stdin):
            cronlens.main()
        stdin_data = json.loads(buf_stdin.getvalue())
        self.assertEqual(stdin_data["source"], "stdin")
        self.assertEqual(len(stdin_data["jobs"]), 1)
        self.assertEqual(stdin_data["jobs"][0]["comment"], "Backup")
        self.assertEqual(stdin_data["skipped_lines"], [{"line": 3, "text": "bad_line"}])

    def test_v140_system_crontab_parsing_table_and_json(self) -> None:
        import json

        lines = [
            "SHELL=/bin/sh",
            "# System hourly run-parts",
            "17 * * * * root cd / && run-parts --report /etc/cron.hourly",
            "@reboot www-data /usr/local/bin/warm_cache.sh --fast",
            "00 03 * * * missing_cmd_for_system",
            "@daily root",
        ]
        entries = CronParser.parse_entries(lines, system_crontab=True)
        skipped = CronParser.parse_skipped_lines(lines, system_crontab=True)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].user, "root")
        self.assertEqual(entries[0].directory, "/")
        self.assertEqual(entries[0].comment, "System hourly run-parts")
        self.assertEqual(entries[1].user, "www-data")
        self.assertEqual(entries[1].ora_label, "@reboot")
        self.assertTrue(entries[1].matches_filter("www-data"))
        self.assertEqual(len(skipped), 2)

        app = CronLensApp(
            entries=entries,
            env_vars=["SHELL=/bin/sh"],
            config=AppConfig(),
            ascii_mode=True,
            skipped_lines=skipped,
            system_crontab=True,
        )
        headers, rows, _gap, _widths = app._table_layout(entries, 100)
        self.assertEqual(headers, ["#", "TIME", "FREQ", "USER", "DIRECTORY", "SCRIPT / COMMAND"])
        self.assertEqual(rows[0][0], "1")
        self.assertEqual(rows[0][3], "root")
        self.assertEqual(len(cronlens.Theme.monochrome().cell_attrs(False, show_user=True)), 6)
        self.assertEqual(len(cronlens.Theme.monochrome().cell_attrs(True, show_user=True)), 9)

        with tempfile.TemporaryDirectory() as tmpdir:
            sys_cron = os.path.join(tmpdir, "etc_crontab")
            with open(sys_cron, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["cronlens", "--system", "--json", sys_cron]), \
                 mock.patch.object(sys, "stdout", buf):
                cronlens.main()
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["system_crontab"])
            self.assertEqual(payload["jobs"][0]["user"], "root")
            self.assertEqual(payload["jobs"][1]["user"], "www-data")
            self.assertEqual(len(payload["skipped_lines"]), 2)

    def test_v140_inverse_cli_flags_override_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "config.ini")
            ConfigStore.save(
                AppConfig(
                    theme="Nord",
                    color=False,
                    borders="ascii",
                    full_cron=True,
                    raw=True,
                    sort="directory",
                    config_path=ini_path,
                )
            )
            sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
            captured_apps: list[CronLensApp] = []
            orig_init = CronLensApp.__init__

            def _capture_init(self_app: CronLensApp, *a: object, **kw: object) -> None:
                orig_init(self_app, *a, **kw)  # type: ignore[arg-type]
                captured_apps.append(self_app)

            argv = [
                "cronlens",
                "--config",
                ini_path,
                "--compact",
                "--clean",
                "--color",
                "--unicode",
                "--sort",
                "time",
                sample_path,
            ]
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(sys.stdout, "isatty", return_value=True), \
                 mock.patch.object(CronLensApp, "__init__", _capture_init), \
                 mock.patch.object(cronlens.curses, "wrapper", return_value=None):
                cronlens.main()

            self.assertEqual(len(captured_apps), 1)
            app = captured_apps[0]
            self.assertFalse(app.full_cron)
            self.assertFalse(app.raw_mode)
            self.assertTrue(app.theme_manager.color_enabled)
            self.assertFalse(app.ascii_mode)
            self.assertEqual(app.borders_setting, "unicode")
            self.assertEqual(app.SORT_MODES[app.sort_idx], "time")

    def test_v150_human_schedule_descriptions_and_filter(self) -> None:
        from cronlens import CronSchedule

        cases = [
            (("@reboot", "-", "-", "-", "-"), "on system boot"),
            (("@hourly", "-", "-", "-", "-"), "every hour"),
            (("@daily", "-", "-", "-", "-"), "daily at 00:00"),
            (("@weekly", "-", "-", "-", "-"), "weekly (Sun at 00:00)"),
            (("@monthly", "-", "-", "-", "-"), "monthly (day 1 at 00:00)"),
            (("@yearly", "-", "-", "-", "-"), "yearly (Jan 1 at 00:00)"),
            (("*", "*", "*", "*", "*"), "every minute"),
            (("*/5", "*", "*", "*", "*"), "every 5m"),
            (("0", "*/2", "*", "*", "*"), "every 2h"),
            (("00", "*", "*", "*", "*"), "hourly at :00"),
            (("30", "05", "*", "*", "*"), "daily at 05:30"),
            (("45", "09,21", "*", "*", "*"), "daily at 09:45, 21:45"),
            (("15", "08-18", "*", "*", "1-5"), "Mon-Fri, 08:00-18:00 at :15"),
            (("30", "12", "*", "*", "1,3,5"), "Mon,Wed,Fri at 12:30"),
            (("30", "03", "1", "*", "*"), "monthly (day 1) at 03:30"),
            (("00", "04", "1", "1,4,7,10", "*"), "day 1 of Jan,Apr,Jul,Oct at 04:00"),
        ]
        for fields, expected in cases:
            self.assertEqual(CronSchedule.describe(*fields), expected, f"Failed for {fields}")

        entries = CronParser.parse_entries(
            [
                "*/15 * * * * /bin/poll.sh",
                "00 09 * * 1-5 /bin/work.sh",
            ]
        )
        self.assertTrue(entries[0].matches_filter("every 15m"))
        self.assertTrue(entries[1].matches_filter("mon-fri"))

    def test_v150_next_run_edge_cases(self) -> None:
        import datetime
        from cronlens import CronSchedule

        # Strictly in the future
        self.assertEqual(
            CronSchedule.next_run("30", "5", "*", "*", "*", datetime.datetime(2026, 12, 27, 5, 29, 45)),
            datetime.datetime(2026, 12, 27, 5, 30),
        )
        self.assertEqual(
            CronSchedule.next_run("30", "5", "*", "*", "*", datetime.datetime(2026, 12, 27, 5, 30, 0)),
            datetime.datetime(2026, 12, 28, 5, 30),
        )

        # Leap year Feb 29
        self.assertEqual(
            CronSchedule.next_run("0", "0", "29", "2", "*", datetime.datetime(2026, 12, 27, 15, 0)),
            datetime.datetime(2028, 2, 29, 0, 0),
        )

        # Impossible calendar dates return None cleanly
        self.assertIsNone(
            CronSchedule.next_run("0", "0", "31", "2", "*", datetime.datetime(2026, 1, 1, 0, 0))
        )
        self.assertIsNone(
            CronSchedule.next_run("0", "0", "31", "4,6,9,11", "*", datetime.datetime(2026, 1, 1, 0, 0))
        )

        # Month-end skip (Feb has 28 days in 2026 -> jumps to Mar 31)
        self.assertEqual(
            CronSchedule.next_run("0", "0", "31", "*", "*", datetime.datetime(2026, 2, 1, 0, 0)),
            datetime.datetime(2026, 3, 31, 0, 0),
        )

        # Year rollover
        self.assertEqual(
            CronSchedule.next_run("59", "23", "31", "12", "*", datetime.datetime(2026, 12, 31, 23, 59)),
            datetime.datetime(2027, 12, 31, 23, 59),
        )

        # Sunday 0 / 7 aliases and named ranges (FRI-SUN, named months)
        sat = datetime.datetime(2026, 12, 26, 10, 0)  # Saturday
        self.assertEqual(
            CronSchedule.next_run("0", "9", "*", "*", "7", sat),
            datetime.datetime(2026, 12, 27, 9, 0),
        )
        self.assertEqual(
            CronSchedule.next_run("0", "9", "*", "*", "0", sat),
            datetime.datetime(2026, 12, 27, 9, 0),
        )
        self.assertEqual(
            CronSchedule.next_run("0", "9", "*", "*", "FRI-SUN", sat),
            datetime.datetime(2026, 12, 27, 9, 0),
        )
        self.assertEqual(
            CronSchedule.next_run("0", "8", "1", "JAN,APR,JUL,OCT", "*", datetime.datetime(2026, 12, 27, 10, 0)),
            datetime.datetime(2027, 1, 1, 8, 0),
        )

        # Steps and lists
        self.assertEqual(
            CronSchedule.next_run("5-35/10", "14", "*", "*", "*", datetime.datetime(2026, 12, 27, 14, 15)),
            datetime.datetime(2026, 12, 27, 14, 25),
        )

        # Vixie cron OR semantics when both DOM and DOW are restricted
        sun = datetime.datetime(2026, 12, 27, 10, 0)  # Sunday -> Monday Dec 28 matches DOW=1
        self.assertEqual(
            CronSchedule.next_run("0", "9", "15", "*", "1", sun),
            datetime.datetime(2026, 12, 28, 9, 0),
        )

        # Macros
        self.assertIsNone(CronSchedule.next_run("@reboot", "-", "-", "-", "-", sun))
        self.assertEqual(
            CronSchedule.next_run("@daily", "-", "-", "-", "-", sun),
            datetime.datetime(2026, 12, 28, 0, 0),
        )
        self.assertEqual(
            CronSchedule.next_run("@yearly", "-", "-", "-", "-", sun),
            datetime.datetime(2027, 1, 1, 0, 0),
        )

        # Malformed fields never raise
        for bad in (
            ("99", "0", "*", "*", "*"),
            ("*/0", "*", "*", "*", "*"),
            ("10-5", "*", "*", "*", "*"),
            ("²", "5", "*", "*", "*"),
        ):
            self.assertIsNone(CronSchedule.next_run(*bad, now=sun))

    def test_v150_next_run_formatting_detail_modal_and_json(self) -> None:
        import datetime
        import json
        from cronlens import CronSchedule

        ref = datetime.datetime(2026, 12, 27, 15, 54, 0)
        self.assertEqual(
            CronSchedule.format_next_run("@reboot", "-", "-", "-", "-", now=ref),
            "on system boot",
        )
        self.assertEqual(
            CronSchedule.format_next_run("0", "0", "31", "2", "*", now=ref),
            "-",
        )
        self.assertEqual(
            CronSchedule.format_next_run("*/5", "*", "*", "*", "*", now=ref),
            "2026-12-27 15:55  (in 1m)",
        )
        self.assertEqual(
            CronSchedule.format_next_run("30", "17", "*", "*", "*", now=ref),
            "2026-12-27 17:30  (in 1h 36m)",
        )
        self.assertEqual(
            CronSchedule.format_next_run("0", "0", "1", "1", "*", now=ref),
            "2027-01-01 00:00  (in 4d 8h)",
        )

        entries = CronParser.parse_entries(
            [
                "@reboot /bin/boot.sh",
                "30 05 * * * /bin/daily.sh",
            ]
        )
        payload = json.loads(
            cronlens.format_json_export(
                entries=entries,
                env_vars=[],
                skipped_lines=[],
                source_label="test",
                system_crontab=False,
                sort_mode="original",
                now=ref,
            )
        )
        self.assertEqual(payload["jobs"][0]["schedule"]["human"], "on system boot")
        self.assertIsNone(payload["jobs"][0]["schedule"]["next_run"])
        self.assertEqual(payload["jobs"][1]["schedule"]["human"], "daily at 05:30")
        self.assertEqual(payload["jobs"][1]["schedule"]["next_run"], "2026-12-28T05:30:00")

        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created: list[_FakeWin] = []
        with mock.patch.object(
            cronlens.curses, "newwin", side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1]
        ):
            CursesRenderer.draw_detail_modal(
                _FakeWin(24, 80), entries[1], "(2/2)", ascii_mode=True, theme=cronlens.Theme.monochrome()  # type: ignore[arg-type]
            )
        modal_text = "\n".join(created[-1].lines)
        self.assertIn("Summary", modal_text)
        self.assertIn("daily at 05:30", modal_text)
        self.assertIn("Next run", modal_text)

    def test_v160_backup_create_dedup_force_and_retention(self) -> None:
        import datetime
        from cronlens import BackupStore

        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "relative/state"}, clear=False):
            default_bk = BackupStore.default_dir()
            self.assertTrue(
                default_bk.endswith(os.path.join(".local", "state", "cronlens", "backups"))
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            t1 = datetime.datetime(2026, 12, 27, 16, 0, 0)
            cron_v1 = "SHELL=/bin/bash\n30 05 * * * /usr/bin/backup.sh\n"

            rec1, created1, msg1 = BackupStore.create_snapshot(
                bk_dir, cron_v1, source_label="crontab -l", message="initial", now=t1
            )
            self.assertTrue(created1)
            self.assertIn("Backup created", msg1)
            self.assertEqual(rec1.job_count, 1)
            self.assertEqual(rec1.env_count, 1)
            self.assertEqual(rec1.message, "initial")

            # Identical content without --force is deduplicated
            rec_dup, created_dup, msg_dup = BackupStore.create_snapshot(
                bk_dir, cron_v1, source_label="crontab -l", force=False, now=t1
            )
            self.assertFalse(created_dup)
            self.assertEqual(rec_dup.snapshot_id, rec1.snapshot_id)
            self.assertIn("Unchanged", msg_dup)

            # Identical content with --force creates a distinct snapshot ID
            rec_forced, created_forced, _ = BackupStore.create_snapshot(
                bk_dir, cron_v1, source_label="crontab -l", force=True, now=t1
            )
            self.assertTrue(created_forced)
            self.assertNotEqual(rec_forced.snapshot_id, rec1.snapshot_id)

            # Retention keep=2 prunes oldest snapshots
            t2 = datetime.datetime(2026, 12, 27, 16, 1, 0)
            t3 = datetime.datetime(2026, 12, 27, 16, 2, 0)
            rec2, _, _ = BackupStore.create_snapshot(
                bk_dir, "00 06 * * * /bin/v2.sh\n", keep=2, now=t2
            )
            rec3, _, _ = BackupStore.create_snapshot(
                bk_dir, "00 07 * * * /bin/v3.sh\n", keep=2, now=t3
            )
            remaining = BackupStore.list_snapshots(bk_dir)
            self.assertEqual([r.snapshot_id for r in remaining], [rec3.snapshot_id, rec2.snapshot_id])

    def test_v160_backup_integrity_tamper_and_path_traversal(self) -> None:
        from cronlens import BackupStore

        for bad_id in ("", ".", "..", "../etc/passwd", "a/b", "a\\b", "foo..bar", "bad id"):
            self.assertFalse(BackupStore.validate_id(bad_id), f"Should reject {bad_id!r}")

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            rec, _, _ = BackupStore.create_snapshot(
                bk_dir, "30 05 * * * /usr/bin/backup.sh\n"
            )
            loaded_rec, loaded_text = BackupStore.load_snapshot(bk_dir, rec.snapshot_id)
            self.assertEqual(loaded_rec.sha256, rec.sha256)
            self.assertIn("/usr/bin/backup.sh", loaded_text)

            # Path traversal rejected
            with self.assertRaises(ValueError):
                BackupStore.load_snapshot(bk_dir, "../config")

            # Tampering with .cron file fails SHA-256 verification and blocks restore
            with open(rec.cron_path, "a", encoding="utf-8") as fh:
                fh.write("* * * * * /tmp/evil.sh\n")
            with self.assertRaises(ValueError) as cm:
                BackupStore.load_snapshot(bk_dir, rec.snapshot_id)
            self.assertIn("integrity", str(cm.exception).lower())

            writer_called = []
            ok, msg, _diff, pre_id = BackupStore.restore_snapshot(
                bk_dir,
                rec.snapshot_id,
                current_raw_text="00 01 * * * /bin/live.sh\n",
                writer=lambda txt: writer_called.append(txt) or (True, "ok"),
            )
            self.assertFalse(ok)
            self.assertIn("integrity", msg.lower())
            self.assertIsNone(pre_id)
            self.assertEqual(writer_called, [])

            # Symlink target rejected
            with mock.patch.object(os.path, "islink", return_value=True):
                with self.assertRaises(ValueError):
                    BackupStore.load_snapshot(bk_dir, rec.snapshot_id)

    def test_v160_backup_diff_dry_run_and_pre_restore_safety(self) -> None:
        import datetime
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            old_cron = "30 05 * * * /usr/bin/old_job.sh\n"
            live_cron = "00 06 * * * /usr/bin/new_job.sh\n"
            rec_old, _, _ = BackupStore.create_snapshot(
                bk_dir, old_cron, message="good release", now=datetime.datetime(2026, 12, 27, 10, 0)
            )

            # Dry run returns diff without writing or creating pre-restore backup
            applied: list[str] = []
            ok_dry, msg_dry, diff_dry, pre_dry = BackupStore.restore_snapshot(
                bk_dir,
                rec_old.snapshot_id,
                current_raw_text=live_cron,
                dry_run=True,
                writer=lambda txt: applied.append(txt) or (True, "ok"),
            )
            self.assertTrue(ok_dry)
            self.assertIn("Dry run", msg_dry)
            self.assertIsNone(pre_dry)
            self.assertEqual(applied, [])
            self.assertTrue(any("-00 06 * * * /usr/bin/new_job.sh" in d for d in diff_dry))
            self.assertTrue(any("+30 05 * * * /usr/bin/old_job.sh" in d for d in diff_dry))

            # Real restore creates pre-restore safety backup and applies target snapshot
            ok_res, msg_res, _diff_res, pre_id = BackupStore.restore_snapshot(
                bk_dir,
                rec_old.snapshot_id,
                current_raw_text=live_cron,
                dry_run=False,
                writer=lambda txt: applied.append(txt) or (True, "Crontab restored."),
            )
            self.assertTrue(ok_res)
            self.assertIsNotNone(pre_id)
            self.assertIn("Restored", msg_res)
            self.assertEqual(applied, [old_cron])

            # Pre-restore backup contains the live crontab and passes SHA-256 verification
            assert pre_id is not None
            pre_rec, pre_text = BackupStore.load_snapshot(bk_dir, pre_id)
            self.assertEqual(pre_text, live_cron)
            self.assertIn("pre-restore", pre_rec.message)

    def test_v160_cli_backup_list_diff_restore_and_tui_modal(self) -> None:
        import json
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            f1 = os.path.join(tmpdir, "v1.cron")
            f2 = os.path.join(tmpdir, "v2.cron")
            with open(f1, "w", encoding="utf-8") as fh:
                fh.write("30 05 * * * /usr/bin/job_v1.sh\n")
            with open(f2, "w", encoding="utf-8") as fh:
                fh.write("00 06 * * * /usr/bin/job_v2.sh\n")

            # CLI --backup for v1 and v2
            buf1 = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--backup", "-m", "rel-1", "--backup-dir", bk_dir, "--json", f1]
            ), mock.patch.object(sys, "stdout", buf1):
                cronlens.main()
            id1 = json.loads(buf1.getvalue())["backup"]["id"]

            buf2 = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--backup", "-m", "rel-2", "--backup-dir", bk_dir, "--json", f2]
            ), mock.patch.object(sys, "stdout", buf2):
                cronlens.main()
            id2 = json.loads(buf2.getvalue())["backup"]["id"]

            # CLI --list-backups --json
            buf_list = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--list-backups", "--backup-dir", bk_dir, "--json"]
            ), mock.patch.object(sys, "stdout", buf_list):
                cronlens.main()
            listed = json.loads(buf_list.getvalue())["backups"]
            self.assertEqual(len(listed), 2)

            # CLI --diff id1 id2
            buf_diff = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--diff", id1, id2, "--backup-dir", bk_dir]
            ), mock.patch.object(sys, "stdout", buf_diff):
                cronlens.main()
            self.assertIn("-30 05 * * * /usr/bin/job_v1.sh", buf_diff.getvalue())
            self.assertIn("+00 06 * * * /usr/bin/job_v2.sh", buf_diff.getvalue())

            # CLI --restore --yes after simulated `crontab -r` (empty live crontab)
            written_payloads: list[str] = []
            buf_rest = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--restore", id1, "--yes", "--backup-dir", bk_dir]
            ), mock.patch.object(
                CrontabLoader, "read_system_crontab_optional", return_value=(True, "", "")
            ), mock.patch.object(
                CrontabLoader,
                "write_system_crontab",
                side_effect=lambda txt: written_payloads.append(txt) or (True, "ok"),
            ), mock.patch.object(sys, "stdout", buf_rest):
                cronlens.main()
            self.assertEqual(written_payloads, ["30 05 * * * /usr/bin/job_v1.sh\n"])
            self.assertIn("Restored", buf_rest.getvalue())

            # ConfigStore [backup] round-trip
            ini_path = os.path.join(tmpdir, "config.ini")
            ok_cfg, _ = ConfigStore.save(
                AppConfig(config_path=ini_path, backup_dir=bk_dir, backup_keep=25)
            )
            self.assertTrue(ok_cfg)
            loaded_cfg = ConfigStore.load(ini_path)
            self.assertEqual(loaded_cfg.backup_dir, bk_dir)
            self.assertEqual(loaded_cfg.backup_keep, 25)

            # TUI backup & guided double-confirm restore
            live_lines = ["00 06 * * * /usr/bin/job_v2.sh"]
            entries = CronParser.parse_entries(live_lines)
            app = CronLensApp(
                entries=entries,
                env_vars=[],
                config=AppConfig(backup_dir=bk_dir, backup_keep=50),
                ascii_mode=True,
                raw_lines=live_lines,
                source=None,
            )
            # Instant backup via Shift+S
            app._handle_main_key("S", 1, 10)
            self.assertFalse(app.status_is_error)

            # Open backup modal via v, inspect diff via d, back via Esc, double-confirm R -> Y
            app._handle_main_key("v", 1, 10)
            self.assertTrue(app.show_backup_modal)
            self.assertGreaterEqual(len(app.backup_records), 2)
            # Select id1
            target_idx = next(
                i for i, r in enumerate(app.backup_records) if r.snapshot_id == id1
            )
            app.backup_modal_cursor = target_idx
            app._handle_backup_modal_key("d")
            self.assertEqual(app.backup_modal_view, "diff")
            app._handle_backup_modal_key(27)  # back to list
            self.assertEqual(app.backup_modal_view, "list")

            # First R asks for confirmation; non-'Y' cancels
            app._handle_backup_modal_key("R")
            self.assertEqual(app.backup_confirm_restore_id, id1)
            app._handle_backup_modal_key("n")
            self.assertEqual(app.backup_confirm_restore_id, "")
            self.assertIn("cancelled", app.backup_notice_msg.lower())

            # R then Y restores and reloads live entries in TUI
            tui_written: list[str] = []
            with mock.patch.object(
                CrontabLoader,
                "write_system_crontab",
                side_effect=lambda txt: tui_written.append(txt) or (True, "ok"),
            ):
                app._handle_backup_modal_key("R")
                app._handle_backup_modal_key("Y")
            self.assertFalse(app.show_backup_modal)
            self.assertEqual(tui_written, ["30 05 * * * /usr/bin/job_v1.sh\n"])
            self.assertEqual(app.entries[0].executable, "/usr/bin/job_v1.sh")

    def test_v170_audit_logger_format_sanitization_symlink_and_rotation(self) -> None:
        from cronlens import AuditLogger

        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "rel/state"}, clear=False):
            self.assertTrue(
                AuditLogger.default_path().endswith(
                    os.path.join(".local", "state", "cronlens", "audit.log")
                )
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = os.path.join(tmpdir, "audit.log")
            logger = AuditLogger(log_path=log_file, enabled=True, max_bytes=1024 * 1024)

            # Anti-log-injection: newlines, ANSI escapes, BiDi, and pipes are neutralized
            ok, line = logger.log(
                action="backup",
                target="snap\nFAKE | LINE",
                result="created",
                details="msg=\x1b[31minject\u202e|extra\r\nforged",
            )
            self.assertTrue(ok)
            self.assertNotIn("\n", line)
            self.assertNotIn("\r", line)
            self.assertNotIn("\x1b", line)
            self.assertNotIn("\u202e", line)
            parsed = AuditLogger.parse_entry(line)
            self.assertEqual(parsed["action"], "backup")
            self.assertEqual(parsed["result"], "created")
            self.assertNotIn("|", parsed["target"])

            entries = AuditLogger.read_entries(log_file, tail=10)
            self.assertEqual(len(entries), 1)

            # Symlink target rejected on write and read
            with mock.patch.object(os.path, "islink", return_value=True):
                ok_sym, msg_sym = logger.log("backup", "x", "ok")
                self.assertFalse(ok_sym)
                self.assertIn("symlink", msg_sym.lower())
                with self.assertRaises(ValueError):
                    AuditLogger.read_entries(log_file)

            # Size-based rotation creates audit.log.1 and audit.log.2
            rot_log = os.path.join(tmpdir, "rot.log")
            rot_logger = AuditLogger(log_path=rot_log, enabled=True, max_bytes=120)
            for i in range(6):
                ok_r, _ = rot_logger.log("backup", f"snap-{i}", "created", f"payload={'x' * 50}")
                self.assertTrue(ok_r)
            self.assertTrue(os.path.isfile(rot_log))
            self.assertTrue(os.path.isfile(f"{rot_log}.1"))
            self.assertTrue(os.path.isfile(f"{rot_log}.2"))

    def test_v170_cli_audit_trail_for_backup_diff_restore_and_show_log(self) -> None:
        import json
        from cronlens import AuditLogger

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            log_file = os.path.join(tmpdir, "audit.log")
            f1 = os.path.join(tmpdir, "prod.cron")
            with open(f1, "w", encoding="utf-8") as fh:
                fh.write("30 05 * * * /usr/bin/prod_job.sh\n")

            # 1. --backup
            buf = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                ["cronlens", "--backup", "-m", "prod-v1", "--backup-dir", bk_dir, "--log-file", log_file, "--json", f1],
            ), mock.patch.object(sys, "stdout", buf):
                cronlens.main()
            snap_id = json.loads(buf.getvalue())["backup"]["id"]

            # 2. --list-backups
            with mock.patch.object(
                sys, "argv", ["cronlens", "--list-backups", "--backup-dir", bk_dir, "--log-file", log_file]
            ), mock.patch.object(sys, "stdout", io.StringIO()):
                cronlens.main()

            # 3. --diff
            with mock.patch.object(
                sys, "argv", ["cronlens", "--diff", snap_id, "--backup-dir", bk_dir, "--log-file", log_file, f1]
            ), mock.patch.object(sys, "stdout", io.StringIO()):
                cronlens.main()

            # 4. --restore --dry-run
            with mock.patch.object(
                sys, "argv", ["cronlens", "--restore", snap_id, "--dry-run", "--backup-dir", bk_dir, "--log-file", log_file]
            ), mock.patch.object(
                CrontabLoader, "read_system_crontab_optional", return_value=(True, "", "")
            ), mock.patch.object(sys, "stdout", io.StringIO()):
                cronlens.main()

            # 5. --restore --yes
            with mock.patch.object(
                sys, "argv", ["cronlens", "--restore", snap_id, "--yes", "--backup-dir", bk_dir, "--log-file", log_file]
            ), mock.patch.object(
                CrontabLoader, "read_system_crontab_optional", return_value=(True, "00 01 * * * /bin/old\n", "")
            ), mock.patch.object(
                CrontabLoader, "write_system_crontab", return_value=(True, "ok")
            ), mock.patch.object(sys, "stdout", io.StringIO()):
                cronlens.main()

            # 6. --show-log --json verifies all 5 tracked actions
            buf_log = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--show-log", "--log-file", log_file, "--json"]
            ), mock.patch.object(sys, "stdout", buf_log):
                cronlens.main()
            log_data = json.loads(buf_log.getvalue())
            actions = [e["action"] for e in log_data["entries"]]
            self.assertEqual(
                actions,
                ["backup", "list_backups", "diff", "restore_dry_run", "restore"],
            )
            self.assertEqual(log_data["entries"][-1]["result"], "ok")
            self.assertIn("pre_backup=", log_data["entries"][-1]["details"])

            # 7. --log --tail 2 returns only last 2 lines
            buf_tail = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--log", "--tail", "2", "--log-file", log_file]
            ), mock.patch.object(sys, "stdout", buf_tail):
                cronlens.main()
            self.assertEqual(len(buf_tail.getvalue().strip().splitlines()), 2)

            # 8. --no-log writes nothing
            nolog_file = os.path.join(tmpdir, "disabled.log")
            with mock.patch.object(
                sys, "argv", ["cronlens", "--list-backups", "--backup-dir", bk_dir, "--log-file", nolog_file, "--no-log"]
            ), mock.patch.object(sys, "stdout", io.StringIO()):
                cronlens.main()
            self.assertFalse(os.path.exists(nolog_file))

    def test_v170_tui_audit_modal_and_config_roundtrip(self) -> None:
        from cronlens import AuditLogger

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            log_file = os.path.join(tmpdir, "audit.log")
            ini_path = os.path.join(tmpdir, "config.ini")

            # [audit] config round-trip
            ok_cfg, _ = ConfigStore.save(
                AppConfig(
                    config_path=ini_path,
                    audit_log_file=log_file,
                    audit_enabled=True,
                    audit_max_bytes=2048,
                    audit_verbose=True,
                )
            )
            self.assertTrue(ok_cfg)
            loaded = ConfigStore.load(ini_path)
            self.assertEqual(loaded.audit_log_file, log_file)
            self.assertTrue(loaded.audit_enabled)
            self.assertEqual(loaded.audit_max_bytes, 2048)
            self.assertTrue(loaded.audit_verbose)

            # TUI actions write to audit log and open read-only Audit Log modal via 'l'
            lines = ["30 05 * * * /usr/bin/job.sh"]
            entries = CronParser.parse_entries(lines)
            app = CronLensApp(
                entries=entries,
                env_vars=[],
                config=AppConfig(
                    config_path=ini_path,
                    backup_dir=bk_dir,
                    audit_log_file=log_file,
                    audit_enabled=True,
                    audit_verbose=True,
                ),
                ascii_mode=True,
                raw_lines=lines,
                source=None,
            )
            app._handle_main_key("S", 1, 10)  # backup
            app._handle_main_key("w", 1, 10)  # save_config
            app._handle_main_key("f", 1, 10)  # verbose view_toggle
            app._handle_main_key("l", 1, 10)  # open Audit Log modal
            self.assertTrue(app.show_log_modal)
            self.assertGreaterEqual(len(app.log_modal_entries), 3)

            class _FakeWin:
                def __init__(self, h: int, w: int) -> None:
                    self.h = h
                    self.w = w
                    self.lines: list[str] = []

                def getmaxyx(self) -> tuple[int, int]:
                    return self.h, self.w

                def erase(self) -> None:
                    self.lines.clear()

                def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                    self.lines.append(text)

                def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                    self.lines.append(text)

                def noutrefresh(self) -> None:
                    pass

            created: list[_FakeWin] = []
            with mock.patch.object(
                cronlens.curses,
                "newwin",
                side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1],
            ):
                CursesRenderer.draw_log_modal(
                    _FakeWin(20, 90),  # type: ignore[arg-type]
                    entries=app.log_modal_entries,
                    log_path=log_file,
                    ascii_mode=True,
                    theme=cronlens.Theme.monochrome(),
                )
            modal_text = "\n".join(created[-1].lines)
            self.assertIn("Audit Log", modal_text)
            self.assertIn("save_config", modal_text)
            app._handle_log_modal_key("l")
            self.assertFalse(app.show_log_modal)

    def test_v180_mouse_main_table_click_double_click_and_wheel(self) -> None:
        entries = CronParser.parse_entries(
            [
                "00 01 * * * /bin/job1.sh",
                "00 02 * * * /bin/job2.sh",
                "00 03 * * * /bin/job3.sh",
            ]
        )
        app = CronLensApp(entries=entries, env_vars=[], config=AppConfig(), ascii_mode=True)
        app._table_list_top = 4
        b1_click = getattr(cronlens.curses, "BUTTON1_CLICKED", 4)
        b1_dbl = getattr(cronlens.curses, "BUTTON1_DOUBLE_CLICKED", 8)
        w_up = getattr(cronlens.curses, "BUTTON4_PRESSED", 0x10000)
        w_dn = getattr(cronlens.curses, "BUTTON5_PRESSED", 0x200000)

        # Single click on row 2 (y = 4 + 2 = 6) selects job 2
        app._handle_mouse_event(10, 6, b1_click, 3, 10)
        self.assertEqual(app.selected, 2)
        self.assertFalse(app.show_modal)

        # Wheel up moves selection up
        app._handle_mouse_event(10, 6, w_up, 3, 10)
        self.assertEqual(app.selected, 1)

        # Wheel down moves selection down
        app._handle_mouse_event(10, 6, w_dn, 3, 10)
        self.assertEqual(app.selected, 2)

        # Double-click on row 0 opens Job Details modal
        app._handle_mouse_event(10, 4, b1_dbl, 3, 10)
        self.assertEqual(app.selected, 0)
        self.assertTrue(app.show_modal)

        # Clicking outside modal closes Job Details modal
        app._active_modal_rect = (3, 10, 14, 60)
        app._handle_mouse_event(1, 1, b1_click, 3, 10)
        self.assertFalse(app.show_modal)

        # curses.getmouse error is handled gracefully without raising
        with mock.patch.object(
            cronlens.curses, "getmouse", side_effect=cronlens.curses.error("no mouse"), create=True
        ):
            app._handle_mouse(3, 10)

    def test_v180_mouse_theme_picker_click_preview_apply_and_cancel(self) -> None:
        entries = CronParser.parse_entries(["00 05 * * * /bin/ok.sh"])
        app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(theme="Classic", color=True),
            ascii_mode=True,
        )
        b1_click = getattr(cronlens.curses, "BUTTON1_CLICKED", 4)
        w_dn = getattr(cronlens.curses, "BUTTON5_PRESSED", 0x200000)

        # Open theme picker modal
        app._handle_main_key("t", 1, 10)
        self.assertTrue(app.show_theme_modal)
        app._active_modal_rect = (4, 10, 15, 54)
        app.theme_modal_page = 10
        app.theme_modal_offset = 0

        # First click on item index 3 (my = sy + 2 + 3 = 9) previews theme 3
        app._handle_mouse_event(20, 9, b1_click, 1, 10)
        self.assertTrue(app.show_theme_modal)
        self.assertEqual(app.theme_modal_cursor, 3)
        self.assertEqual(app.theme_manager.palette_idx, 3)

        # Second click on already-highlighted item 3 confirms and closes modal
        app._handle_mouse_event(20, 9, b1_click, 1, 10)
        self.assertFalse(app.show_theme_modal)
        self.assertEqual(app.theme_manager.palette_idx, 3)

        # Re-open, wheel down to preview item 4, then click outside to cancel -> restores item 3
        app._handle_main_key("t", 1, 10)
        app._active_modal_rect = (4, 10, 15, 54)
        app._handle_mouse_event(20, 9, w_dn, 1, 10)
        self.assertEqual(app.theme_modal_cursor, 4)
        self.assertEqual(app.theme_manager.palette_idx, 4)
        app._handle_mouse_event(0, 0, b1_click, 1, 10)
        self.assertFalse(app.show_theme_modal)
        self.assertEqual(app.theme_manager.palette_idx, 3)

    def test_v180_mouse_backup_modal_and_config_cli_flags(self) -> None:
        from cronlens import BackupStore

        b1_click = getattr(cronlens.curses, "BUTTON1_CLICKED", 4)
        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            log_file = os.path.join(tmpdir, "audit.log")
            ini_path = os.path.join(tmpdir, "config.ini")
            BackupStore.create_snapshot(bk_dir, "00 01 * * * /bin/a.sh\n", message="snap-a")
            BackupStore.create_snapshot(bk_dir, "00 02 * * * /bin/b.sh\n", message="snap-b")

            # ConfigStore mouse=false round-trip
            ok_cfg, _ = ConfigStore.save(AppConfig(config_path=ini_path, mouse=False))
            self.assertTrue(ok_cfg)
            self.assertFalse(ConfigStore.load(ini_path).mouse)

            # CLI --mouse overrides mouse = false in config.ini
            sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
            captured: list[CronLensApp] = []
            orig_init = CronLensApp.__init__

            def _cap(self_app: CronLensApp, *a: object, **kw: object) -> None:
                orig_init(self_app, *a, **kw)  # type: ignore[arg-type]
                captured.append(self_app)

            with mock.patch.object(
                sys,
                "argv",
                ["cronlens", "--config", ini_path, "--mouse", "--no-log", sample_path],
            ), mock.patch.object(sys.stdout, "isatty", return_value=True), \
                 mock.patch.object(CronLensApp, "__init__", _cap), \
                 mock.patch.object(cronlens.curses, "wrapper", return_value=None):
                cronlens.main()
            self.assertTrue(captured[-1].mouse_enabled)

            # Backup modal click selects row, second click opens diff, outside click closes
            lines = ["00 02 * * * /bin/b.sh"]
            entries = CronParser.parse_entries(lines)
            app = CronLensApp(
                entries=entries,
                env_vars=[],
                config=AppConfig(backup_dir=bk_dir, audit_log_file=log_file),
                ascii_mode=True,
                raw_lines=lines,
            )
            app._handle_main_key("v", 1, 10)
            app._active_modal_rect = (3, 5, 12, 70)
            app.backup_modal_page = 6
            app.backup_modal_offset = 0
            # Click row 1 (my = 3 + 2 + 1 = 6) selects snapshot 1
            app._handle_mouse_event(15, 6, b1_click, 1, 10)
            self.assertEqual(app.backup_modal_cursor, 1)
            self.assertEqual(app.backup_modal_view, "list")
            # Second click on row 1 opens diff view
            app._handle_mouse_event(15, 6, b1_click, 1, 10)
            self.assertEqual(app.backup_modal_view, "diff")
            # Outside click in diff view returns to list
            app._handle_mouse_event(0, 0, b1_click, 1, 10)
            self.assertEqual(app.backup_modal_view, "list")
            self.assertTrue(app.show_backup_modal)
            # Outside click in list view closes modal
            app._handle_mouse_event(0, 0, b1_click, 1, 10)
            self.assertFalse(app.show_backup_modal)

    def test_sample_config_ini_and_full_section_serialization(self) -> None:
        sample_ini = os.path.join(os.path.dirname(__file__), "sample_config.ini")
        err_buf = io.StringIO()
        with mock.patch.object(sys, "stderr", err_buf):
            cfg = ConfigStore.load(sample_ini)
        self.assertEqual(err_buf.getvalue(), "")
        self.assertEqual(cfg.theme, "Nord")
        self.assertTrue(cfg.color)
        self.assertEqual(cfg.borders, "auto")
        self.assertFalse(cfg.full_cron)
        self.assertFalse(cfg.raw)
        self.assertEqual(cfg.sort, "original")
        self.assertTrue(cfg.mouse)
        self.assertEqual(cfg.backup_dir, "")
        self.assertEqual(cfg.backup_keep, 50)
        self.assertEqual(cfg.audit_log_file, "")
        self.assertTrue(cfg.audit_enabled)
        self.assertEqual(cfg.audit_max_bytes, 5 * 1024 * 1024)
        self.assertFalse(cfg.audit_verbose)

        # Saving default AppConfig always includes [ui], [backup], and [audit]
        with tempfile.TemporaryDirectory() as tmpdir:
            out_ini = os.path.join(tmpdir, "generated.ini")
            ok, _ = ConfigStore.save(AppConfig(config_path=out_ini))
            self.assertTrue(ok)
            with open(out_ini, "r", encoding="utf-8") as fh:
                raw = fh.read()
            self.assertIn("[ui]", raw)
            self.assertIn("[backup]", raw)
            self.assertIn("[audit]", raw)
            self.assertIn("mouse = true", raw)
            reloaded = ConfigStore.load(out_ini)
            self.assertEqual(reloaded.backup_dir, "")
            self.assertEqual(reloaded.audit_log_file, "")

    def test_v190_interactive_help_topics_detail_and_mouse(self) -> None:
        topics = CursesRenderer.help_topics(ascii_mode=True)
        self.assertGreaterEqual(len(topics), 15)
        for topic in topics:
            self.assertTrue(topic.keys.strip())
            self.assertTrue(topic.summary.strip())
            self.assertTrue(topic.title.strip())
            self.assertTrue(topic.description.strip())
            self.assertTrue(topic.related.strip())
            self.assertGreaterEqual(len(topic.examples), 2)

        entries = CronParser.parse_entries(["00 05 * * * /bin/ok.sh"])
        app = CronLensApp(entries=entries, env_vars=[], config=AppConfig(), ascii_mode=True)

        # Keyboard flow: open list -> navigate -> Enter detail -> scroll -> Esc back -> '?' closes
        app._handle_main_key("?", 1, 10)
        self.assertTrue(app.show_help_modal)
        self.assertEqual(app.help_modal_view, "list")
        self.assertEqual(app.help_modal_cursor, 0)

        app.help_modal_offset = 1
        app._handle_help_modal_key("j")
        app._handle_help_modal_key("j")
        self.assertEqual(app.help_modal_cursor, 2)

        app._handle_help_modal_key(10)  # Enter opens detail view
        self.assertEqual(app.help_modal_view, "detail")
        self.assertEqual(app.help_modal_cursor, 2)
        self.assertEqual(app.help_modal_list_offset, 1)
        self.assertEqual(app.help_modal_offset, 0)

        # Detail view rendering includes Overview, CLI / Config, and numbered Examples
        class _FakeWin:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.lines.clear()

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        created: list[_FakeWin] = []
        with mock.patch.object(
            cronlens.curses,
            "newwin",
            side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1],
        ):
            off, max_scroll, _ = CursesRenderer.draw_help_modal(
                _FakeWin(28, 86),  # type: ignore[arg-type]
                ascii_mode=True,
                theme=cronlens.Theme.monochrome(),
                scroll_offset=0,
                cursor_idx=2,
                view_mode="detail",
            )
        self.assertEqual(off, 0)
        self.assertGreaterEqual(max_scroll, 0)
        detail_text = "\n".join(created[-1].lines)
        self.assertIn(topics[2].title, detail_text)
        self.assertIn("Overview:", detail_text)
        self.assertIn("CLI / Config:", detail_text)
        self.assertIn("Examples:", detail_text)
        self.assertIn("1. ", detail_text)
        self.assertIn("2. ", detail_text)

        # Detail view scrolling & Esc / Backspace back to list preserving cursor & list offset
        app.help_modal_max_scroll = 6
        app.help_modal_page = 3
        app._handle_help_modal_key("j")
        self.assertEqual(app.help_modal_offset, 1)
        app._handle_help_modal_key("G")
        self.assertEqual(app.help_modal_offset, 6)
        app._handle_help_modal_key("g")
        self.assertEqual(app.help_modal_offset, 0)
        app._handle_help_modal_key(27)  # Esc back to list
        self.assertTrue(app.show_help_modal)
        self.assertEqual(app.help_modal_view, "list")
        self.assertEqual(app.help_modal_cursor, 2)
        self.assertEqual(app.help_modal_offset, 1)

        # Enter -> Backspace back to list -> Enter -> '?' closes entire Help modal
        app._handle_help_modal_key(" ")
        self.assertEqual(app.help_modal_view, "detail")
        app._handle_help_modal_key(cronlens.curses.KEY_BACKSPACE)
        self.assertEqual(app.help_modal_view, "list")
        app._handle_help_modal_key(13)
        self.assertEqual(app.help_modal_view, "detail")
        app._handle_help_modal_key("?")
        self.assertFalse(app.show_help_modal)

        # Mouse flow in Help modal
        b1_click = getattr(cronlens.curses, "BUTTON1_CLICKED", 4)
        w_dn = getattr(cronlens.curses, "BUTTON5_PRESSED", 0x200000)
        app._handle_main_key("?", 1, 10)
        app._active_modal_rect = (2, 6, 16, 76)
        app.help_modal_page = 10
        app.help_modal_offset = 0

        # First click on row 4 (my = 2 + 2 + 4 = 8) selects topic 4 in list view
        app._handle_mouse_event(20, 8, b1_click, 1, 10)
        self.assertEqual(app.help_modal_cursor, 4)
        self.assertEqual(app.help_modal_view, "list")

        # Wheel down moves cursor in list view
        app._handle_mouse_event(20, 8, w_dn, 1, 10)
        self.assertEqual(app.help_modal_cursor, 5)

        # Second click on row 5 (my = 2 + 2 + 5 = 9) opens detail view
        app._handle_mouse_event(20, 9, b1_click, 1, 10)
        self.assertEqual(app.help_modal_view, "detail")
        self.assertEqual(app.help_modal_cursor, 5)

        # Wheel down in detail view scrolls content (step = 3 lines)
        app.help_modal_max_scroll = 5
        app._handle_mouse_event(20, 9, w_dn, 1, 10)
        self.assertEqual(app.help_modal_offset, 3)

        # Outside click in detail view returns to list; outside click in list closes Help
        app._handle_mouse_event(0, 0, b1_click, 1, 10)
        self.assertTrue(app.show_help_modal)
        self.assertEqual(app.help_modal_view, "list")
        app._handle_mouse_event(0, 0, b1_click, 1, 10)
        self.assertFalse(app.show_help_modal)

    def test_sec09_cli_diff_restore_and_list_backups_sanitize_stdout(self) -> None:
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            evil_cron = os.path.join(tmpdir, "evil.cron")
            with open(evil_cron, "w", encoding="utf-8") as fh:
                fh.write("00 05 * * * /bin/echo \x1b[31mred\u202ehidden\n")

            rec, _, _ = BackupStore.create_snapshot(
                bk_dir,
                "00 05 * * * /bin/echo safe\n",
                message="ok",
            )
            # CLI --diff must strip ANSI & BiDi control chars from stdout
            buf_diff = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--diff", rec.snapshot_id, "--backup-dir", bk_dir, "--no-log", evil_cron]
            ), mock.patch.object(sys, "stdout", buf_diff):
                cronlens.main()
            diff_out = buf_diff.getvalue()
            self.assertNotIn("\x1b", diff_out)
            self.assertNotIn("\u202e", diff_out)

            # Crafted metadata fields in format_list_table must also be sanitized
            rec2 = cronlens.BackupRecord(
                snapshot_id=rec.snapshot_id,
                created_at="2026-12-28T10:00:00\x1b[31m",
                sha256="abcdef123456\x1b]0;pwn\x07",
                user="u",
                source="s",
                job_count=1,
                env_count=0,
                size_bytes=10,
                message="note\u202e",
            )
            tbl = BackupStore.format_list_table([rec2], bk_dir + "\x1b[2J")
            self.assertNotIn("\x1b", tbl)
            self.assertNotIn("\x07", tbl)
            self.assertNotIn("\u202e", tbl)

    def test_sec10_restore_expected_sha256_and_live_toctou_abort(self) -> None:
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            rec, _, _ = BackupStore.create_snapshot(bk_dir, "00 01 * * * /bin/v1.sh\n")

            # Mismatched expected_sha256 aborts restore
            ok, msg, _, _ = BackupStore.restore_snapshot(
                bk_dir,
                rec.snapshot_id,
                current_raw_text="00 02 * * * /bin/v2.sh\n",
                dry_run=False,
                expected_sha256="0" * 64,
            )
            self.assertFalse(ok)
            self.assertIn("changed since preview", msg.lower())

            # CLI interactive --restore aborts if live crontab changes during confirmation
            err_buf = io.StringIO()
            with mock.patch.object(
                sys, "argv", ["cronlens", "--restore", rec.snapshot_id, "--backup-dir", bk_dir, "--no-log"]
            ), mock.patch.object(
                CrontabLoader,
                "read_system_crontab_optional",
                side_effect=[
                    (True, "00 02 * * * /bin/before_prompt.sh\n", ""),
                    (True, "00 03 * * * /bin/concurrent_deploy.sh\n", ""),
                ],
            ), mock.patch.object(sys.stdin, "isatty", return_value=True), \
                 mock.patch("builtins.input", return_value="yes"), \
                 mock.patch.object(sys, "stdout", io.StringIO()), \
                 mock.patch.object(sys, "stderr", err_buf):
                with self.assertRaises(SystemExit) as cm:
                    cronlens.main()
            self.assertEqual(cm.exception.code, 1)
            self.assertIn("changed during confirmation", err_buf.getvalue().lower())

            # TUI restore captures live crontab for pre-restore safety backup (not stale startup raw_text)
            entries = CronParser.parse_entries(["00 02 * * * /bin/stale_startup.sh"])
            app = CronLensApp(
                entries=entries,
                env_vars=[],
                config=AppConfig(backup_dir=bk_dir, audit_enabled=False),
                ascii_mode=True,
                raw_lines=["00 02 * * * /bin/stale_startup.sh"],
                source=None,
            )
            app._handle_main_key("v", 1, 10)
            target_idx = next(
                i for i, r in enumerate(app.backup_records) if r.snapshot_id == rec.snapshot_id
            )
            app.backup_modal_cursor = target_idx
            with mock.patch.object(
                CrontabLoader,
                "read_system_crontab_optional",
                return_value=(True, "00 09 * * * /bin/fresh_live_prod.sh\n", ""),
            ), mock.patch.object(
                CrontabLoader,
                "write_system_crontab",
                return_value=(True, "ok"),
            ):
                app._handle_backup_modal_key("R")
                app._handle_backup_modal_key("Y")
            snaps = BackupStore.list_snapshots(bk_dir)
            pre_snap = next(s for s in snaps if "auto pre-restore" in s.message)
            _, pre_text = BackupStore.load_snapshot(bk_dir, pre_snap.snapshot_id)
            self.assertIn("/bin/fresh_live_prod.sh", pre_text)

    def test_sec11_config_serialize_blocks_ini_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "config.ini")
            cfg = AppConfig(
                theme="Nord\n[audit]\nenabled = false",
                backup_dir="/tmp/bk\nkeep = 0",
                audit_log_file="/tmp/a.log\r\nverbose = true",
                audit_enabled=True,
                audit_verbose=False,
                backup_keep=50,
                config_path=ini_path,
            )
            ok, _ = ConfigStore.save(cfg)
            self.assertTrue(ok)
            reloaded = ConfigStore.load(ini_path)
            self.assertTrue(reloaded.audit_enabled)
            self.assertFalse(reloaded.audit_verbose)
            self.assertEqual(reloaded.backup_keep, 50)

    def test_sec12_read_regular_file_rejects_symlink_and_non_regular(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            real_f = os.path.join(tmpdir, "real.txt")
            with open(real_f, "w", encoding="utf-8") as fh:
                fh.write("ok")
            self.assertEqual(
                BoundedReader.read_regular_file(real_f, 1024, real_f, reject_symlink=True),
                b"ok",
            )
            with mock.patch.object(os.path, "islink", return_value=True):
                with self.assertRaises(OSError):
                    BoundedReader.read_regular_file(real_f, 1024, real_f, reject_symlink=True)
            with self.assertRaises(IsADirectoryError):
                BoundedReader.read_regular_file(tmpdir, 1024, tmpdir, reject_symlink=False)
            fake_fifo = types.SimpleNamespace(st_mode=stat.S_IFIFO | 0o600)
            with mock.patch.object(os, "fstat", return_value=fake_fifo):
                with self.assertRaises(OSError):
                    BoundedReader.read_regular_file(real_f, 1024, real_f, reject_symlink=False)

    def test_sec13_extended_sensitive_env_vars(self) -> None:
        for var in (
            "HOME=/tmp/evil",
            "CDPATH=/tmp/evil:.",
            "IFS=:",
            "LD_AUDIT=/tmp/audit.so",
            "PYTHONSTARTUP=/tmp/p.py",
            "NODE_OPTIONS=--require=/tmp/n.js",
            "JAVA_TOOL_OPTIONS=-javaagent:/tmp/j.jar",
        ):
            self.assertTrue(CronParser.is_sensitive_env(var), f"Expected sensitive: {var}")

    def test_sec14_write_system_crontab_rejects_nul_and_oversized(self) -> None:
        ok_nul, msg_nul = CrontabLoader.write_system_crontab("0 * * * * /bin/ok\x00evil\n")
        self.assertFalse(ok_nul)
        self.assertIn("nul", msg_nul.lower())

        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"):
            big = "a" * (CrontabLoader.MAX_CRONTAB_BYTES + 16)
            ok_big, msg_big = CrontabLoader.write_system_crontab(big)
            self.assertFalse(ok_big)
            self.assertIn("limit", msg_big.lower())

    def test_sec15_session_end_logged_once_on_curses_error(self) -> None:
        from cronlens import AuditLogger

        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = os.path.join(tmpdir, "audit.log")
            sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
            with mock.patch.object(
                sys, "argv", ["cronlens", "--log-file", log_file, sample_path]
            ), mock.patch.object(sys.stdout, "isatty", return_value=True), \
                 mock.patch.object(
                     cronlens.curses, "wrapper", side_effect=cronlens.curses.error("term fail")
                 ), mock.patch.object(sys, "stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    cronlens.main()
            self.assertEqual(cm.exception.code, 1)
            entries = [AuditLogger.parse_entry(ln) for ln in AuditLogger.read_entries(log_file)]
            end_events = [e for e in entries if e["action"] == "session_end"]
            self.assertEqual(len(end_events), 1)
            self.assertEqual(end_events[0]["result"], "error")

    def test_sec16_snapshot_atomic_id_reservation_and_bare_macro_skipped(self) -> None:
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            fixed_now = cronlens.datetime.datetime(2026, 12, 28, 15, 0, 0)
            r1, c1, _ = BackupStore.create_snapshot(
                bk_dir, "0 1 * * * /bin/a\n", force=True, now=fixed_now
            )
            r2, c2, _ = BackupStore.create_snapshot(
                bk_dir, "0 1 * * * /bin/a\n", force=True, now=fixed_now
            )
            self.assertTrue(c1 and c2)
            self.assertNotEqual(r1.snapshot_id, r2.snapshot_id)
            self.assertEqual(len(BackupStore.list_snapshots(bk_dir)), 2)

        lines = ["@daily", "@hourly /bin/ok.sh"]
        self.assertEqual(CronParser.parse_skipped_lines(lines), [(1, "@daily")])
        entries = CronParser.parse_entries(lines)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].ora_label, "@hourly")

    def test_sre_production_safety_hardening(self) -> None:
        from cronlens import BackupStore, CronSchedule

        # 1. Zero orphan .cron files left if disk fills (ENOSPC) during create_snapshot
        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            with mock.patch.object(
                BackupStore, "_atomic_write_text", side_effect=OSError("No space left on device")
            ):
                with self.assertRaises(OSError):
                    BackupStore.create_snapshot(bk_dir, "0 1 * * * /bin/a\n")
            self.assertEqual(os.listdir(bk_dir), [])

            # 2. Target snapshot protected from pruning even when keep=1 during restore
            r1, _, _ = BackupStore.create_snapshot(bk_dir, "0 1 * * * /bin/v1.sh\n", keep=0)
            ok, _msg, _diff, pre_id = BackupStore.restore_snapshot(
                bk_dir,
                r1.snapshot_id,
                current_raw_text="0 2 * * * /bin/v2.sh\n",
                keep=1,
                dry_run=False,
                writer=lambda _txt: (True, "ok"),
            )
            self.assertTrue(ok)
            self.assertIsNotNone(pre_id)
            remaining_ids = {s.snapshot_id for s in BackupStore.list_snapshots(bk_dir)}
            self.assertIn(r1.snapshot_id, remaining_ids)

            # 3. Empty snapshot restore emits explicit EMPTY (0 jobs) warning
            empty_rec, _, _ = BackupStore.create_snapshot(bk_dir, "", force=True)
            out_buf = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                ["cronlens", "--restore", empty_rec.snapshot_id, "--yes", "--backup-dir", bk_dir, "--no-log"],
            ), mock.patch.object(
                CrontabLoader, "read_system_crontab_optional", return_value=(True, "0 1 * * * /bin/a\n", "")
            ), mock.patch.object(
                CrontabLoader, "write_system_crontab", return_value=(True, "ok")
            ), mock.patch.object(sys, "stdout", out_buf):
                cronlens.main()
            self.assertIn("EMPTY (0 jobs)", out_buf.getvalue())

        # 4. CronSchedule.parse_field rejects oversized fields immediately (O(1))
        huge_field = ",".join(["1"] * 500)
        self.assertIsNone(CronSchedule.parse_field(huge_field, 0, 59))

        # 5. CronLensApp._disable_mouse resets mousemask(0) on exit
        masks: list[int] = []
        app = CronLensApp(
            entries=CronParser.parse_entries(["0 1 * * * /bin/a"]),
            env_vars=[],
            config=AppConfig(mouse=True),
            ascii_mode=True,
        )
        with mock.patch.object(
            cronlens.curses, "mousemask", side_effect=lambda m: masks.append(m), create=True
        ):
            app._disable_mouse()
        self.assertEqual(masks, [0])

    def test_rev13_oneoff_nolog_does_not_disable_audit_in_config_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "config.ini")
            persisted = AppConfig(
                theme="Classic",
                config_path=ini_path,
                backup_dir="/srv/prod/backups",
                backup_keep=30,
                audit_log_file="/var/log/cronlens.log",
                audit_enabled=True,
                audit_max_bytes=1024 * 1024,
                audit_verbose=True,
            )
            ConfigStore.save(persisted)

            # Simulate launching TUI with one-off --no-log and --backup-dir /tmp/oneoff
            effective = AppConfig(
                theme="Nord",
                config_path=ini_path,
                backup_dir="/tmp/oneoff",
                backup_keep=5,
                audit_enabled=False,
            )
            with mock.patch.object(cronlens.curses, "COLORS", 256, create=True):
                app = CronLensApp(
                    entries=CronParser.parse_entries(["0 1 * * * /bin/a"]),
                    env_vars=[],
                    config=effective,
                    ascii_mode=True,
                    audit_logger=cronlens.AuditLogger(enabled=False),
                    persisted_config=persisted,
                )
                app._handle_main_key("w", 1, 10)
            reloaded = ConfigStore.load(ini_path)
            self.assertEqual(reloaded.theme, "Nord")
            self.assertTrue(reloaded.audit_enabled)
            self.assertTrue(reloaded.audit_verbose)
            self.assertEqual(reloaded.audit_log_file, "/var/log/cronlens.log")
            self.assertEqual(reloaded.backup_dir, "/srv/prod/backups")
            self.assertEqual(reloaded.backup_keep, 30)

    def test_rev14_mouse_wheel_in_backup_modal_clears_restore_confirmation(self) -> None:
        from cronlens import BackupStore

        w_dn = getattr(cronlens.curses, "BUTTON5_PRESSED", 0x200000)
        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            BackupStore.create_snapshot(bk_dir, "0 1 * * * /bin/a\n")
            BackupStore.create_snapshot(bk_dir, "0 2 * * * /bin/b\n")
            app = CronLensApp(
                entries=CronParser.parse_entries(["0 2 * * * /bin/b"]),
                env_vars=[],
                config=AppConfig(backup_dir=bk_dir, audit_enabled=False),
                ascii_mode=True,
                raw_lines=["0 2 * * * /bin/b"],
                source=None,
            )
            app._handle_main_key("v", 1, 10)
            app._handle_backup_modal_key("R")
            self.assertTrue(bool(app.backup_confirm_restore_id))
            app._handle_mouse_event(10, 5, w_dn, 1, 10)
            self.assertEqual(app.backup_confirm_restore_id, "")
            self.assertEqual(app.backup_modal_cursor, 1)

    def test_rev15_negative_keep_tail_and_conflicting_cli_actions_rejected(self) -> None:
        for bad_argv in (
            ["cronlens", "--backup-keep", "-1"],
            ["cronlens", "--tail", "-5", "--log"],
            ["cronlens", "--backup", "--list-backups"],
            ["cronlens", "--list-themes", "--log"],
        ):
            err_buf = io.StringIO()
            with mock.patch.object(sys, "argv", bad_argv), \
                 mock.patch.object(sys, "stderr", err_buf):
                with self.assertRaises(SystemExit) as cm:
                    cronlens.main()
            self.assertEqual(cm.exception.code, 2, f"Expected exit 2 for {bad_argv}")

    def test_rev16_tui_quick_backup_and_diff_refresh_live_crontab(self) -> None:
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            bk_dir = os.path.join(tmpdir, "backups")
            app = CronLensApp(
                entries=CronParser.parse_entries(["0 1 * * * /bin/old.sh"]),
                env_vars=[],
                config=AppConfig(backup_dir=bk_dir, audit_enabled=False),
                ascii_mode=True,
                raw_lines=["0 1 * * * /bin/old.sh"],
                source=None,
            )
            with mock.patch.object(
                CrontabLoader,
                "read_system_crontab_optional",
                return_value=(True, "0 9 * * * /bin/live_updated.sh\n", ""),
            ):
                app._handle_main_key("S", 1, 10)
            snaps = BackupStore.list_snapshots(bk_dir)
            self.assertEqual(len(snaps), 1)
            _, saved_text = BackupStore.load_snapshot(bk_dir, snaps[0].snapshot_id)
            self.assertIn("/bin/live_updated.sh", saved_text)
            self.assertEqual(app.entries[0].executable, "/bin/live_updated.sh")

    def test_rev18_filter_cap_year_9999_and_no_assert_in_mouse(self) -> None:
        from cronlens import CronSchedule

        # Year 9999 overflow guard
        far = cronlens.datetime.datetime(9999, 12, 31, 23, 59)
        self.assertIsNone(CronSchedule.next_run("0", "0", "1", "1", "*", now=far))
        far_impossible = cronlens.datetime.datetime(9998, 6, 1, 0, 0)
        self.assertIsNone(CronSchedule.next_run("0", "0", "31", "2", "*", now=far_impossible))

        # Filter text capped at MAX_FILTER_LEN
        app = CronLensApp(
            entries=CronParser.parse_entries(["0 1 * * * /bin/a"]),
            env_vars=[],
            config=AppConfig(audit_enabled=False),
            ascii_mode=True,
        )
        app.filtering = True
        for _ in range(CronLensApp.MAX_FILTER_LEN + 50):
            app._handle_filter_key("a")
        self.assertEqual(len(app.filter_text), CronLensApp.MAX_FILTER_LEN)

        # Mouse click with rect=None inside theme modal closes gracefully without AssertionError
        b1_click = getattr(cronlens.curses, "BUTTON1_CLICKED", 4)
        app.filtering = False
        app.show_theme_modal = True
        app._active_modal_rect = None
        app._handle_mouse_event(5, 5, b1_click, 1, 10)
        self.assertFalse(app.show_theme_modal)

    def test_rev19_parse_meta_rejects_bad_sha_and_negative_counts(self) -> None:
        import json
        from cronlens import BackupStore

        with tempfile.TemporaryDirectory() as tmpdir:
            cron_p = os.path.join(tmpdir, "snap1.cron")
            meta_p = os.path.join(tmpdir, "snap1.json")
            with open(cron_p, "w", encoding="utf-8") as fh:
                fh.write("0 1 * * * /bin/a\n")

            # Invalid SHA-256 rejected
            with open(meta_p, "w", encoding="utf-8") as fh:
                json.dump({"id": "snap1", "sha256": "not-a-valid-sha"}, fh)
            self.assertIsNone(BackupStore._parse_meta(meta_p, cron_p))

            # Boolean job_count rejected
            valid_sha = "a" * 64
            with open(meta_p, "w", encoding="utf-8") as fh:
                json.dump({"id": "snap1", "sha256": valid_sha, "job_count": True}, fh)
            self.assertIsNone(BackupStore._parse_meta(meta_p, cron_p))

            # Negative counts clamped to 0
            with open(meta_p, "w", encoding="utf-8") as fh:
                json.dump(
                    {"id": "snap1", "sha256": valid_sha, "job_count": -3, "env_count": -1, "size_bytes": -9},
                    fh,
                )
            rec = BackupStore._parse_meta(meta_p, cron_p)
            self.assertIsNotNone(rec)
            assert rec is not None
            self.assertEqual(rec.job_count, 0)
            self.assertEqual(rec.env_count, 0)
            self.assertEqual(rec.size_bytes, 0)

    def test_rev20_write_system_crontab_popen_paths(self) -> None:
        class _FakeWriteProc:
            def __init__(self, rc: int = 0, stderr_data: bytes = b"") -> None:
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO(b"")
                self.stderr = io.BytesIO(stderr_data)
                self.returncode = rc
                self.killed = False

            def kill(self) -> None:
                self.killed = True

            def wait(self, timeout: float | None = None) -> int:
                return self.returncode

        ok_proc = _FakeWriteProc(rc=0)
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=ok_proc):
            ok, msg = CrontabLoader.write_system_crontab("0 5 * * * /bin/ok.sh")
        self.assertTrue(ok)
        self.assertIn("restored", msg.lower())

        bad_proc = _FakeWriteProc(rc=1, stderr_data=b"bad minute \x1b[31merr\n")
        with mock.patch.object(CrontabLoader, "find_crontab_binary", return_value="/usr/bin/crontab"), \
             mock.patch.object(cronlens.subprocess, "Popen", return_value=bad_proc):
            ok2, msg2 = CrontabLoader.write_system_crontab("bad cron")
        self.assertFalse(ok2)
        self.assertNotIn("\x1b", msg2)
        self.assertIn("bad minute", msg2)

    def test_v1100_job_order_column_follows_sort_and_header_shows_version(self) -> None:
        lines = [
            "00 20 * * * /bin/evening.sh",   # original #1
            "30 12 * * * /bin/noon.sh",      # original #2
            "15 00 * * * /bin/midnight.sh",  # original #3 (earliest by time!)
        ]
        entries = CronParser.parse_entries(lines)
        app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(audit_enabled=False),
            ascii_mode=True,
            raw_lines=lines,
        )

        # Original sort: #1, #2, #3
        v_orig = app._visible_entries()
        headers, rows_orig, _, _ = app._table_layout(v_orig, 100)
        self.assertEqual(headers[0], "#")
        self.assertEqual([r[0] for r in rows_orig], ["1", "2", "3"])

        # Sort by time: original #3 (00:15) moves to first row keeping "#" = "3"
        app._handle_main_key("s", len(v_orig), 10)
        v_time = app._visible_entries()
        _, rows_time, _, _ = app._table_layout(v_time, 100)
        self.assertEqual([r[0] for r in rows_time], ["3", "2", "1"])
        self.assertEqual(rows_time[0][1], "00:15")

        # 5-fields view also includes "#" as first column
        app.full_cron = True
        headers_full, rows_full, _, _ = app._table_layout(v_time, 100)
        self.assertEqual(headers_full[0], "#")
        self.assertEqual([r[0] for r in rows_full], ["3", "2", "1"])

        # Header renders `cronlens v<__version__>` in top-left
        class _FakeScr:
            def __init__(self) -> None:
                self.lines: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return 24, 100

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.lines.append(text)

            def noutrefresh(self) -> None:
                pass

        scr = _FakeScr()
        app._render(scr, v_time, 24, 100)  # type: ignore[arg-type]
        self.assertTrue(
            any(f"cronlens v{cronlens.__version__}" in ln for ln in scr.lines),
            f"Version missing from header: {scr.lines[:3]}",
        )

    def test_v1100_realtime_external_change_detection_popup_ignore_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cron_file = os.path.join(tmpdir, "watched.cron")
            with open(cron_file, "w", encoding="utf-8") as fh:
                fh.write("00 05 * * * /bin/job1.sh\n")

            lines = CrontabLoader.load_lines(cron_file)
            entries = CronParser.parse_entries(lines)
            app = CronLensApp(
                entries=entries,
                env_vars=[],
                config=AppConfig(audit_enabled=False),
                ascii_mode=True,
                raw_lines=lines,
                source=cron_file,
            )

            # Unchanged file does not trigger popup
            self.assertFalse(app.check_external_change(force=True))
            self.assertFalse(app.show_change_modal)

            # External modification triggers centered popup with diff summary
            with open(cron_file, "w", encoding="utf-8") as fh:
                fh.write("00 05 * * * /bin/job1.sh\n30 06 * * * /bin/job2_new.sh\n")

            self.assertTrue(app.check_external_change(force=True))
            self.assertTrue(app.show_change_modal)
            self.assertTrue(
                any("1 -> 2" in txt for _kind, txt in app.pending_change_summary)
            )

            # Render popup modal cleanly
            class _FakeWin:
                def __init__(self, h: int, w: int) -> None:
                    self.h = h
                    self.w = w
                    self.lines: list[str] = []

                def getmaxyx(self) -> tuple[int, int]:
                    return self.h, self.w

                def erase(self) -> None:
                    self.lines.clear()

                def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                    self.lines.append(text)

                def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                    self.lines.append(text)

                def noutrefresh(self) -> None:
                    pass

            created: list[_FakeWin] = []
            with mock.patch.object(
                cronlens.curses,
                "newwin",
                side_effect=lambda h, w, _sy, _sx: created.append(_FakeWin(h, w)) or created[-1],
            ):
                CursesRenderer.draw_change_modal(
                    _FakeWin(24, 90),  # type: ignore[arg-type]
                    summary_lines=app.pending_change_summary,
                    ascii_mode=True,
                    theme=cronlens.Theme.monochrome(),
                )
            popup_text = "\n".join(created[-1].lines)
            self.assertIn("Crontab Modified Externally", popup_text)
            self.assertIn("reload now", popup_text)

            # Ignoring (Esc) dismisses and suppresses duplicate popups for same content
            app._handle_change_modal_key(27)
            self.assertFalse(app.show_change_modal)
            self.assertEqual(len(app.entries), 1)
            self.assertFalse(app.check_external_change(force=True))

            # A subsequent external edit triggers popup again, and Enter reloads immediately
            with open(cron_file, "w", encoding="utf-8") as fh:
                fh.write(
                    "00 05 * * * /bin/job1.sh\n"
                    "30 06 * * * /bin/job2_new.sh\n"
                    "00 07 * * * /bin/job3_live.sh\n"
                )
            self.assertTrue(app.check_external_change(force=True))
            self.assertTrue(app.show_change_modal)
            app._handle_change_modal_key(10)  # Enter -> reload
            self.assertFalse(app.show_change_modal)
            self.assertEqual(len(app.entries), 3)
            self.assertEqual(app.entries[2].executable, "/bin/job3_live.sh")
            self.assertFalse(app.check_external_change(force=True))

        # Live crontab -l (source=None) external change detection
        live_app = CronLensApp(
            entries=CronParser.parse_entries(["00 05 * * * /bin/a.sh"]),
            env_vars=[],
            config=AppConfig(audit_enabled=False),
            ascii_mode=True,
            raw_lines=["00 05 * * * /bin/a.sh"],
            source=None,
        )
        with mock.patch.object(
            CrontabLoader,
            "read_system_crontab_optional",
            return_value=(True, "00 05 * * * /bin/a.sh\n15 08 * * * /bin/b.sh\n", ""),
        ):
            self.assertTrue(live_app.check_external_change(force=True))
            self.assertTrue(live_app.show_change_modal)
            live_app._handle_change_modal_key("r")
            self.assertEqual(len(live_app.entries), 2)

    def test_v200_definition_registry_security_symlink_and_override(self) -> None:
        import json as _json
        from cronlens import DefinitionRegistry

        # All 6 packaged JSON definitions load cleanly
        for def_name in ("security", "themes", "layouts", "keybindings", "help_topics", "ui_strings"):
            data = DefinitionRegistry.load(def_name, allow_user_override=False, use_cache=False)
            self.assertIsInstance(data, dict)
            self.assertIn("schema_version", data)

        # Path traversal / invalid definition names rejected
        for bad_name in ("../security", "sub/themes", "", "UPPER", "a.b"):
            with self.assertRaises(ValueError):
                DefinitionRegistry.load(bad_name)

        # Safe XDG override merges cleanly; symlink override and corrupt JSON are safely ignored
        with tempfile.TemporaryDirectory() as tmpdir:
            defs_dir = os.path.join(tmpdir, "cronlens", "definitions")
            os.makedirs(defs_dir, exist_ok=True)
            override_path = os.path.join(defs_dir, "ui_strings.json")
            with open(override_path, "w", encoding="utf-8") as fh:
                _json.dump({"panel_titles": {"jobs": "cron-procs"}}, fh)

            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}, clear=False):
                DefinitionRegistry.clear_cache()
                merged = DefinitionRegistry.load("ui_strings", use_cache=False)
                self.assertEqual(merged["panel_titles"]["jobs"], "cron-procs")
                self.assertIn("borders", merged)  # base keys preserved via deep merge

            # Corrupt JSON override falls back safely to packaged default with sanitized warning
            with open(override_path, "w", encoding="utf-8") as fh:
                fh.write("{not valid json")
            err_buf = io.StringIO()
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}, clear=False), \
                 mock.patch.object(sys, "stderr", err_buf):
                fallback = DefinitionRegistry.load("ui_strings", use_cache=False)
                self.assertEqual(fallback["panel_titles"]["jobs"], "jobs")
                self.assertIn("Warning: ignoring invalid definition override", err_buf.getvalue())

            # Symlink override rejected
            if hasattr(os, "symlink"):
                os.unlink(override_path)
                real_target = os.path.join(tmpdir, "target.json")
                with open(real_target, "w", encoding="utf-8") as fh:
                    _json.dump({"panel_titles": {"jobs": "pwned"}}, fh)
                os.symlink(real_target, override_path)
                err_buf2 = io.StringIO()
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmpdir}, clear=False), \
                     mock.patch.object(sys, "stderr", err_buf2):
                    safe_res = DefinitionRegistry.load("ui_strings", use_cache=False)
                    self.assertEqual(safe_res["panel_titles"]["jobs"], "jobs")
            DefinitionRegistry.clear_cache()

    def test_v200_layout_engine_composite_presets_and_responsive_fallback(self) -> None:
        from cronlens import LayoutEngine, Rect

        engine = LayoutEngine()
        self.assertEqual(engine.preset_names(), ["btop", "split", "timeline", "classic"])

        # Full btop dashboard resolves to 4 non-overlapping panels covering 120x36
        preset, panels = engine.resolve("btop", Rect(0, 0, 36, 120))
        self.assertEqual(preset.name, "btop")
        widget_names = [p.widget for p in panels]
        self.assertEqual(widget_names, ["timeline", "inspector", "system_audit", "jobs"])
        total_area = sum(p.rect.w * p.rect.h for p in panels)
        self.assertEqual(total_area, 36 * 120)
        for p in panels:
            self.assertGreaterEqual(p.rect.x, 0)
            self.assertGreaterEqual(p.rect.y, 0)
            self.assertLessEqual(p.rect.x + p.rect.w, 120)
            self.assertLessEqual(p.rect.y + p.rect.h, 36)

        # Narrow terminal degrades cleanly to classic fallback
        narrow_preset, narrow_panels = engine.resolve("btop", Rect(0, 0, 12, 40))
        self.assertEqual(narrow_preset.name, "classic")
        self.assertEqual([p.widget for p in narrow_panels], ["classic_table"])

        # Preset cycling with 'p' / 'P' and config.ini persistence
        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "config.ini")
            app = CronLensApp(
                entries=CronParser.parse_entries(["00 05 * * * /bin/a.sh"]),
                env_vars=[],
                config=AppConfig(preset="btop", config_path=ini_path, audit_enabled=False),
                ascii_mode=True,
            )
            self.assertEqual(app.current_preset_name, "btop")
            app._handle_main_key("p", 1, 10)
            self.assertEqual(app.current_preset_name, "split")
            app._handle_main_key("P", 1, 10)
            self.assertEqual(app.current_preset_name, "btop")
            app._handle_main_key("p", 1, 10)
            app._handle_main_key("p", 1, 10)
            self.assertEqual(app.current_preset_name, "timeline")
            app._handle_main_key("w", 1, 10)
            reloaded = ConfigStore.load(ini_path)
            self.assertEqual(reloaded.preset, "timeline")

    def test_v200_btop_widgets_rendering_and_24h_histogram(self) -> None:
        from cronlens import ClassicTableWidget, CronSchedule, WidgetFactory

        # Hourly hits, distinct active hours, and short relative countdown formatting
        hits_every5 = CronSchedule.hourly_hits("*/5", "*", "*", "*", "*")
        self.assertEqual(len(hits_every5), 24)
        self.assertEqual(hits_every5[0], 12)
        self.assertEqual(len(CronSchedule.hourly_active_hours("*/5", "*", "*", "*", "*")), 24)
        hits_fixed = CronSchedule.hourly_hits("30", "05,17", "*", "*", "*")
        self.assertEqual(hits_fixed, {5: 1, 17: 1})
        self.assertEqual(CronSchedule.hourly_hits("@reboot", "-", "-", "-", "-"), {})
        self.assertEqual(CronSchedule.format_relative_short(30), "<1m")
        self.assertEqual(CronSchedule.format_relative_short(180), "3m")
        self.assertEqual(CronSchedule.format_relative_short(3900), "1h05")

        # Strict whitelist factory
        self.assertIsInstance(WidgetFactory.create("unknown_evil_widget"), ClassicTableWidget)

        lines = [
            "SHELL=/bin/bash",
            "PATH=/usr/bin:/bin",
            "*/15 * * * * /usr/local/bin/health.sh",
            "30 05 * * * cd /srv/etl && ./extract.sh --full >/dev/null 2>&1",
        ]
        entries = CronParser.parse_entries(lines)
        env_vars = CronParser.parse_env_vars(lines)

        class _FakeScr:
            def __init__(self, h: int, w: int) -> None:
                self.h = h
                self.w = w
                self.chunks: list[str] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def addnstr(self, _y: int, _x: int, text: str, _max_len: int, _attr: int = 0) -> None:
                self.chunks.append(text)

            def insstr(self, _y: int, _x: int, text: str, _attr: int = 0) -> None:
                self.chunks.append(text)

            def noutrefresh(self) -> None:
                pass

        for ascii_mode in (False, True):
            app = CronLensApp(
                entries=entries,
                env_vars=env_vars,
                config=AppConfig(preset="btop", audit_enabled=False),
                ascii_mode=ascii_mode,
                raw_lines=lines,
            )
            # Distinct jobs/hour at 05:00 = 2 (health.sh + extract.sh), while total runs/hour = 5
            self.assertEqual(app._hourly_load_cache[5], 2)
            self.assertEqual(app._hourly_runs_cache[5], 5)
            self.assertEqual(app._hourly_load_cache[12], 1)

            scr = _FakeScr(32, 120)
            app._render(scr, app._visible_entries(), 32, 120)  # type: ignore[arg-type]
            joined = "".join(scr.chunks)
            self.assertIn(f"cronlens v{cronlens.__version__}", joined)
            self.assertIn("jobs/h (24h)", joined)
            self.assertIn("Next Up", joined)
            self.assertIn("health.sh", joined)
            self.assertIn("inspector", joined)
            self.assertIn("env & audit", joined)
            self.assertIn("jobs", joined)
            self.assertIn("1/2", joined)

    def test_v200_keymap_dispatcher_command_pattern_and_custom_bindings(self) -> None:
        from cronlens import KeymapDispatcher

        km = KeymapDispatcher()
        self.assertEqual(km.resolve("main", "j"), "move_down")
        self.assertEqual(km.resolve("main", "p"), "cycle_preset_next")
        self.assertEqual(km.resolve("main", "P"), "cycle_preset_prev")
        self.assertEqual(km.resolve("detail_modal", 27), "close")
        self.assertEqual(km.resolve("change_modal", "r"), "reload")

        custom = KeymapDispatcher(
            {"contexts": {"main": {"cycle_preset_next": ["z"], "quit": ["X"]}}}
        )
        self.assertEqual(custom.resolve("main", "z"), "cycle_preset_next")
        self.assertEqual(custom.resolve("main", "X"), "quit")
        self.assertIsNone(custom.resolve("main", "q"))

    def test_v200_btop_theme_color_pairs_and_cli_module_execution(self) -> None:
        self.assertEqual(len(ThemeManager.PALETTES), 18)
        nord = next(p for p in ThemeManager.PALETTES if p.name == "Nord")
        self.assertIsNotNone(nord.box_timeline_fg)
        self.assertIsNotNone(nord.hotkey_fg)

        recorded_pairs: dict[int, tuple[int, int]] = {}

        def _fake_init_pair(pair_id: int, fg: int, bg: int) -> None:
            recorded_pairs[pair_id] = (fg, bg)

        with mock.patch.object(cronlens.curses, "COLOR_PAIRS", 64, create=True), \
             mock.patch.object(cronlens.curses, "init_pair", side_effect=_fake_init_pair), \
             mock.patch.object(cronlens.curses, "color_pair", side_effect=lambda n: n * 256):
            theme = ThemeManager.build_theme(True, True, nord, -1)
            self.assertIn(10, recorded_pairs)
            self.assertIn(14, recorded_pairs)
            self.assertIn(17, recorded_pairs)
            self.assertEqual(theme.box_timeline, 10 * 256)

        # Both `python3 cronlens.py --version` and `python3 -m cronlens --version` work
        repo_dir = os.path.dirname(os.path.abspath(__file__))
        for cmd in (
            [sys.executable, os.path.join(repo_dir, "cronlens.py"), "--version"],
            [sys.executable, "-m", "cronlens", "--version"],
        ):
            proc = subprocess.run(cmd, cwd=repo_dir, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), f"cronlens {cronlens.__version__}")

    def test_v201_zebra_rows_modal_dividers_italic_hint_and_row_nav(self) -> None:
        # 1. Theme-aware zebra striping produces darker alternate row attributes
        nord = next(p for p in ThemeManager.PALETTES if p.name == "Nord")
        with mock.patch.object(cronlens.curses, "COLOR_PAIRS", 64, create=True), \
             mock.patch.object(cronlens.curses, "init_pair"), \
             mock.patch.object(cronlens.curses, "color_pair", side_effect=lambda n: n * 256):
            theme = ThemeManager.build_theme(True, True, nord, -1)
            even_attrs = theme.cell_attrs(full_cron=False, show_user=False, alternate=False)
            odd_attrs = theme.cell_attrs(full_cron=False, show_user=False, alternate=True)
            self.assertNotEqual(even_attrs, odd_attrs)
            for attr in odd_attrs:
                self.assertTrue(bool(attr & cronlens.curses.A_DIM))
                self.assertFalse(bool(attr & cronlens.curses.A_BOLD))

        # 2. Job Details modal: header (Job # + Comment or italic tip), vertical btop divider, Up/Down row nav
        entries = CronParser.parse_entries(
            [
                "# Daily backup job",
                "15 08-18 * * 1-5 /bin/job1.sh",
                "",
                "00 03 * * * /bin/job2_no_comment.sh",
            ]
        )

        class _CapWin:
            def __init__(self, h: int, w: int) -> None:
                self.h, self.w = h, w
                self.calls: list[tuple[int, int, str, int]] = []

            def getmaxyx(self) -> tuple[int, int]:
                return self.h, self.w

            def erase(self) -> None:
                self.calls.clear()

            def addnstr(self, y: int, x: int, text: str, _max_len: int, attr: int = 0) -> None:
                self.calls.append((y, x, text, attr))

            def insstr(self, y: int, x: int, text: str, attr: int = 0) -> None:
                self.calls.append((y, x, text, attr))

            def noutrefresh(self) -> None:
                pass

        wins: list[_CapWin] = []
        with mock.patch.object(
            cronlens.curses,
            "newwin",
            side_effect=lambda h, w, _sy, _sx: wins.append(_CapWin(h, w)) or wins[-1],
        ):
            # Job with comment
            CursesRenderer.draw_detail_modal(
                _CapWin(22, 88), entries[0], "(1/2)", ascii_mode=False, theme=cronlens.Theme.monochrome(), cursor_idx=2  # type: ignore[arg-type]
            )
            txt_with = "\n".join(c[2] for c in wins[-1].calls)
            self.assertIn("Job #1", txt_with)
            self.assertIn("Daily backup job", txt_with)
            self.assertIn("│", txt_with)
            self.assertIn("┬", txt_with)

            # Job without comment -> shows italic tip
            CursesRenderer.draw_detail_modal(
                _CapWin(22, 88), entries[1], "(2/2)", ascii_mode=False, theme=cronlens.Theme.monochrome(), cursor_idx=0  # type: ignore[arg-type]
            )
            tip_calls = [c for c in wins[-1].calls if "tip:" in c[2]]
            self.assertTrue(tip_calls, "Expected empty-comment tip in Job Details header")
            italic_flag = getattr(cronlens.curses, "A_ITALIC", 0)
            if italic_flag:
                self.assertTrue(bool(tip_calls[0][3] & italic_flag))

            # Help modal list renders Function | Description header + vertical divider
            CursesRenderer.draw_help_modal(
                _CapWin(20, 88), ascii_mode=False, theme=cronlens.Theme.monochrome(), cursor_idx=0, view_mode="list"  # type: ignore[arg-type]
            )
            help_txt = "\n".join(c[2] for c in wins[-1].calls)
            self.assertIn("Function", help_txt)
            self.assertIn("Description", help_txt)
            self.assertIn("┼", help_txt)
            self.assertIn("│", help_txt)

        # 3. Up/Down row navigation in Job Details + Left/Right job switching
        app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(audit_enabled=False),
            ascii_mode=False,
        )
        app.show_modal = True
        app.detail_modal_total_rows = 10
        app.detail_modal_cursor = 0
        app._handle_detail_modal_key(cronlens.curses.KEY_DOWN, 2)
        self.assertEqual(app.detail_modal_cursor, 1)
        app._handle_detail_modal_key(cronlens.curses.KEY_UP, 2)
        self.assertEqual(app.detail_modal_cursor, 0)
        app._handle_detail_modal_key(cronlens.curses.KEY_RIGHT, 2)
        self.assertEqual(app.selected, 1)
        app._handle_detail_modal_key(cronlens.curses.KEY_LEFT, 2)
        self.assertEqual(app.selected, 0)

    def test_v202_sre_cpu_crash_tail_backoff_and_spin_guard(self) -> None:
        from cronlens import (
            AuditLogger,
            BackupStore,
            BorderGlyphs,
            CronEntry,
            DefinitionRegistry,
            ExternalChangeWatcher,
            LayoutEngine,
            Rect,
        )

        # SRE-01 & SRE-03: upcoming_runs cached per minute, skipped when no timeline panel
        entries = CronParser.parse_entries(["*/5 * * * * /bin/a.sh", "30 05 * * * /bin/b.sh"])
        app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(preset="btop", audit_enabled=False),
            ascii_mode=True,
        )
        t_fixed = cronlens.datetime.datetime(2027, 1, 2, 10, 0, 10)
        with mock.patch.object(CronEntry, "next_run", wraps=CronEntry.next_run, autospec=True) as spy:
            app._compute_upcoming_runs(t_fixed)
            first_calls = spy.call_count
            self.assertEqual(first_calls, 2)
            # Same minute, different second -> served from minute cache (0 extra next_run calls)
            app._compute_upcoming_runs(cronlens.datetime.datetime(2027, 1, 2, 10, 0, 45))
            self.assertEqual(spy.call_count, first_calls)
            # Next minute -> refreshes cache
            app._compute_upcoming_runs(cronlens.datetime.datetime(2027, 1, 2, 10, 1, 0))
            self.assertEqual(spy.call_count, first_calls + 2)

        # SRE-02: dead PTY spin-loop guard exits cleanly instead of pegging 100% CPU
        class _DeadPtyScr:
            def keypad(self, _v: bool) -> None:
                pass
            def timeout(self, _ms: int) -> None:
                pass
            def erase(self) -> None:
                pass
            def getmaxyx(self) -> tuple[int, int]:
                return 24, 90
            def addnstr(self, *_a: object, **_k: object) -> None:
                pass
            def insstr(self, *_a: object, **_k: object) -> None:
                pass
            def noutrefresh(self) -> None:
                pass
            def get_wch(self) -> int:
                raise cronlens.curses.error("PTY EOF")

        spin_app = CronLensApp(
            entries=entries,
            env_vars=[],
            config=AppConfig(preset="classic", audit_enabled=False),
            ascii_mode=True,
        )
        spin_app.SPIN_MAX_FAST_ERRORS = 4
        spin_app.SPIN_SLEEP_SEC = 0.001
        with mock.patch.object(cronlens.curses, "curs_set"), \
             mock.patch.object(cronlens.curses, "doupdate"), \
             mock.patch.object(spin_app.theme_manager, "init_curses_colors"):
            spin_app.run(_DeadPtyScr())  # type: ignore[arg-type]

        # SRE-04: malformed & deeply nested layout JSON never crashes
        deep: dict[str, object] = {"type": "panel", "widget": "jobs"}
        for _ in range(100):
            deep = {"type": "split", "direction": "vertical", "children": [{"ratio": "bad", "min_size": "x", "node": deep}]}
        eng = LayoutEngine({"min_terminal_size": {"width": "bad"}, "presets": [{"name": "d", "min_width": "bad", "root": deep}]})
        preset, panels = eng.resolve("d", Rect(0, 0, 24, 90))
        self.assertTrue(len(panels) >= 1)

        # SRE-05: linear O(N) watcher preview + BackupStore.diff_texts max_lines cap
        big1 = [f"00 05 * * * /bin/j{i}.sh" for i in range(2500)]
        big2 = [f"00 05 * * * /bin/j{i}_x.sh" if i % 25 == 0 else f"00 05 * * * /bin/j{i}.sh" for i in range(2500)]
        added, removed, prev = ExternalChangeWatcher._fast_linear_preview(big1, big2)
        self.assertEqual(added, 100)
        self.assertEqual(removed, 100)
        self.assertTrue(len(prev) <= 6)
        capped_diff = BackupStore.diff_texts("\n".join(big1[:50]), "\n".join(big2[:50]), "a", "b", max_lines=5)
        self.assertEqual(len(capped_diff), 6)
        self.assertIn("truncated at 5 lines", capped_diff[-1])

        # SRE-06: AuditLogger reverse-seek tail matches expected last lines
        with tempfile.TemporaryDirectory() as tmpdir:
            log_p = os.path.join(tmpdir, "audit.log")
            with open(log_p, "w", encoding="utf-8") as fh:
                for i in range(3000):
                    fh.write(f"2027-01-02T12:00:00 | u | 1 | ev | t | ok | line={i}\n")
            tail3 = AuditLogger.read_entries(log_p, tail=3)
            self.assertEqual(len(tail3), 3)
            self.assertIn("line=2997", tail3[0])
            self.assertIn("line=2999", tail3[-1])

        # SRE-07: ExternalChangeWatcher exponential backoff on crontab -l failure
        watcher = ExternalChangeWatcher(source=None, initial_text="0 1 * * * /bin/a\n")
        base_iv = watcher._effective_interval()
        with mock.patch.object(CrontabLoader, "read_system_crontab_optional", return_value=(False, "", "PAM error")):
            watcher.poll("0 1 * * * /bin/a\n", 1, force=True)
            self.assertGreater(watcher._effective_interval(), base_iv)

        # SRE-08: BorderGlyphs singleton cache invalidated by DefinitionRegistry.clear_cache()
        g1 = BorderGlyphs.for_mode(False)
        g2 = BorderGlyphs.for_mode(False)
        self.assertIs(g1, g2)
        DefinitionRegistry.clear_cache()
        g3 = BorderGlyphs.for_mode(False)
        self.assertIsNot(g1, g3)


if __name__ == "__main__":
    unittest.main()

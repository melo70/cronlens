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
            TextSanitizer.stderr("Errore: \x1b[31mpath\nnext")
        self.assertEqual(buf.getvalue(), "Errore: [31mpathnext\n")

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
                    sort="orario",
                    config_path=cfg_file,
                )
            )
            self.assertTrue(ok)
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
            os.symlink(real_target, symlink_cfg)

            ok_sym, msg_sym = ConfigStore.save(
                AppConfig(theme="Nord", config_path=symlink_cfg)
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
            self.assertIn("limite", res.stderr.lower())

        with tempfile.TemporaryDirectory() as tmpdir:
            big_cfg = os.path.join(tmpdir, "big.ini")
            with open(big_cfg, "wb") as fh:
                fh.write(b"[ui]\ntheme = " + b"A" * (ConfigStore.MAX_CONFIG_BYTES + 10))
            buf = io.StringIO()
            with mock.patch.object(sys, "stderr", buf):
                cfg = ConfigStore.load(big_cfg)
            self.assertEqual(cfg.theme, "Classico")
            self.assertIn("limite", buf.getvalue().lower())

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
        tm = ThemeManager(initial_theme="Oceano", color_enabled=True)
        self.assertEqual(tm.current_palette.name, "Oceano")
        tm.cycle_palette(1)
        self.assertEqual(tm.current_palette.name, "Foresta")
        tm.toggle_color()
        self.assertFalse(tm.color_enabled)
        self.assertEqual(tm.current_theme.name, "B/N")
        # Cycling while B/N re-enables color on the current palette
        tm.cycle_palette(1)
        self.assertTrue(tm.color_enabled)
        self.assertEqual(tm.current_palette.name, "Foresta")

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
        # Cycle sort -> orario
        app._handle_main_key("s", 2, 10)
        self.assertEqual([e.directory for e in app._visible_entries()], ["ALPHA", "ZETA"])
        # Filter -> zeta
        app.filter_text = "zeta"
        self.assertEqual([e.directory for e in app._visible_entries()], ["ZETA"])
        # Width calculation sanity check
        widths = CursesRenderer.compute_widths(["ORA", "DIR", "CMD"], [["05:00", "ALPHA", "./a.sh"]], 80)
        self.assertEqual(len(widths), 3)
        self.assertTrue(all(w >= 3 for w in widths))


if __name__ == "__main__":
    unittest.main()

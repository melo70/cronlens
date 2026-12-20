#!/usr/bin/env python3
"""Unit and security regression tests for cronlens.py."""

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


class TestCronlensSecurityAndRegression(unittest.TestCase):
    def test_sample_crontab_regression(self) -> None:
        sample_path = os.path.join(os.path.dirname(__file__), "sample_crontab.txt")
        lines = cronlens.read_lines(sample_path)
        entries = cronlens.parse_entries(lines)
        env_vars = cronlens.parse_env_vars(lines)

        self.assertEqual(len(entries), 15)
        self.assertEqual(len(env_vars), 3)
        self.assertTrue(any(v.startswith("SHELL=") for v in env_vars))
        self.assertTrue(any(v.startswith("PATH=") for v in env_vars))
        self.assertTrue(any(v.startswith("MAILTO=") for v in env_vars))

        # Check specific parsed fields on known sample entries
        self.assertEqual(entries[0].ora_label, "@reboot")
        self.assertEqual(entries[0].redirect, ">> /var/log/demo/boot.log 2>&1")
        self.assertEqual(entries[1].directory, "NOVA_ARCHIVE")
        self.assertEqual(entries[1].profile, ". $HOME/.bash_profile")
        self.assertEqual(entries[1].redirect, ">/dev/null 2>&1")
        self.assertEqual(entries[3].ora_label, "05:30")
        self.assertEqual(entries[6].redirect, "2>&1")

    def test_sec01_split_cron_lines_strict_lf(self) -> None:
        # Normal LF and CRLF
        self.assertEqual(cronlens.split_cron_lines("a\nb\n"), ["a", "b"])
        self.assertEqual(cronlens.split_cron_lines("a\r\nb\r\n"), ["a", "b"])

        # Non-LF line separators inside a cron line must NOT split and hide trailing commands
        for sep in ("\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"):
            raw = f"0 0 * * * /bin/echo ok{sep}; /bin/id\n"
            lines = cronlens.split_cron_lines(raw)
            self.assertEqual(len(lines), 1, f"Failed for separator {sep!r}")
            entries = cronlens.parse_entries(lines)
            self.assertEqual(len(entries), 1)
            self.assertIn("/bin/id", entries[0].raw_line)
            self.assertIn("/bin/id", entries[0].raw_cmd)

    def test_sec02_redirect_and_cd_do_not_hide_shell_metachars(self) -> None:
        # Legitimate redirect is still cleaned
        d, script, exe, opts, prof, red = cronlens.clean_command(
            "/usr/local/bin/backup.sh --full >/dev/null 2>&1"
        )
        self.assertEqual(d, "-")
        self.assertEqual(script, "/usr/local/bin/backup.sh --full")
        self.assertEqual(red, ">/dev/null 2>&1")

        # Chained command after redirect without spaces must remain visible in script
        for suspicious in (
            "/usr/local/bin/backup.sh >/dev/null;/bin/id",
            "/usr/local/bin/backup.sh >/dev/null&&/bin/id",
            "/usr/local/bin/backup.sh >/dev/null|/bin/sh",
            "/usr/local/bin/backup.sh >$(/bin/id)",
            "/usr/local/bin/backup.sh >`/bin/id`",
        ):
            _, script, _, _, _, red = cronlens.clean_command(suspicious)
            self.assertEqual(red, "-", f"Redirect should not match: {suspicious}")
            self.assertEqual(script, suspicious)

        # Suspicious cd target with shell metachars must remain visible in script
        for suspicious_cd in (
            "cd $(/bin/id) && ./run.sh",
            "cd `/bin/id` && ./run.sh",
            "cd /tmp|/bin/sh && ./run.sh",
        ):
            d, script, _, _, _, _ = cronlens.clean_command(suspicious_cd)
            self.assertEqual(d, "-", f"cd should not match: {suspicious_cd}")
            self.assertEqual(script, suspicious_cd)

    def test_sec02_parse_env_vars(self) -> None:
        lines = [
            "# comment",
            "SHELL=/bin/bash",
            "LD_PRELOAD=/tmp/libtest.so",
            "0 * * * * /usr/bin/true",
        ]
        env_vars = cronlens.parse_env_vars(lines)
        self.assertEqual(env_vars, ["SHELL=/bin/bash", "LD_PRELOAD=/tmp/libtest.so"])

    def test_sec03_redirect_regex_linear_time(self) -> None:
        long_spaces = "cmd" + (" " * 100_000) + "end"
        long_arrows = (" >" * 50_000) + " "
        start = time.monotonic()
        cronlens.clean_command(long_spaces)
        cronlens.clean_command(long_arrows)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 0.5, f"Potential ReDoS detected: took {elapsed:.3f}s")

    def test_sec04_sanitize_text_and_stderr(self) -> None:
        dirty = "ok\t\x00\x1b[31mred\x9b32m\x9d0;title\x07\nline2\r\u202erev\u200b\ufeffàè"
        cleaned = cronlens.sanitize_text(dirty)
        self.assertEqual(cleaned, "ok [31mred32m0;titleline2revàè")
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x9b", cleaned)
        self.assertNotIn("\x9d", cleaned)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\r", cleaned)
        self.assertNotIn("\u202e", cleaned)
        self.assertNotIn("\u200b", cleaned)
        self.assertNotIn("\ufeff", cleaned)

        buf = io.StringIO()
        with mock.patch.object(sys, "stderr", buf):
            cronlens._stderr("Errore: \x1b[31mpath\nnext")
        self.assertEqual(buf.getvalue(), "Errore: [31mpathnext\n")

    def test_sec05_xdg_relative_ignored_and_save_config_hardened(self) -> None:
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative/dir"}, clear=False):
            xdg_path, _ = cronlens.default_config_paths()
            expected = os.path.join(os.path.expanduser("~"), ".config", "cronlens", "config.ini")
            self.assertEqual(xdg_path, expected)

        with tempfile.TemporaryDirectory() as tmpdir:
            abs_xdg = os.path.join(tmpdir, "xdg")
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": abs_xdg}, clear=False):
                xdg_path, _ = cronlens.default_config_paths()
                self.assertEqual(xdg_path, os.path.join(abs_xdg, "cronlens", "config.ini"))

            # Save config: check restrictive permissions (0o700 dir, 0o600 file) and round-trip
            cfg_dir = os.path.join(tmpdir, "cfgdir")
            cfg_file = os.path.join(cfg_dir, "config.ini")
            ok, _msg = cronlens.save_config(
                cfg_path=cfg_file,
                theme_name="Nord",
                color_enabled=True,
                borders_mode="ascii",
                full_cron=True,
                raw_mode=False,
                sort_name="orario",
            )
            self.assertTrue(ok)
            self.assertEqual(stat.S_IMODE(os.stat(cfg_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(cfg_file).st_mode), 0o600)
            # No leftover temp files
            self.assertEqual(os.listdir(cfg_dir), ["config.ini"])

            loaded = cronlens.load_config(cfg_file)
            self.assertEqual(loaded.theme, "Nord")
            self.assertEqual(loaded.borders, "ascii")
            self.assertTrue(loaded.full_cron)
            self.assertEqual(loaded.sort, "time")

            # Symlink target must be rejected and untouched
            real_target = os.path.join(tmpdir, "victim.txt")
            with open(real_target, "w", encoding="utf-8") as fh:
                fh.write("ORIGINAL_CONTENT")
            symlink_cfg = os.path.join(tmpdir, "link.ini")
            os.symlink(real_target, symlink_cfg)

            ok_sym, msg_sym = cronlens.save_config(
                cfg_path=symlink_cfg,
                theme_name="Nord",
                color_enabled=True,
                borders_mode="auto",
                full_cron=False,
                raw_mode=False,
                sort_name="originale",
            )
            self.assertFalse(ok_sym)
            self.assertIn("symlink", msg_sym.lower())
            with open(real_target, "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "ORIGINAL_CONTENT")

    def test_sec06_bounded_reads(self) -> None:
        small = io.BytesIO(b"hello")
        self.assertEqual(cronlens._read_bounded_bytes(small, 5, "test"), b"hello")

        too_big = io.BytesIO(b"abcdef")
        with self.assertRaises(ValueError):
            cronlens._read_bounded_bytes(too_big, 5, "test")

        # Reading /dev/zero via CLI must fail cleanly instead of hanging/OOM
        if os.path.exists("/dev/zero"):
            res = subprocess.run(
                [sys.executable, os.path.join(os.path.dirname(__file__), "cronlens.py"), "/dev/zero"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 1)
            self.assertIn("limite", res.stderr.lower())

        # Oversized config file falls back safely without crashing
        with tempfile.TemporaryDirectory() as tmpdir:
            big_cfg = os.path.join(tmpdir, "big.ini")
            with open(big_cfg, "wb") as fh:
                fh.write(b"[ui]\ntheme = " + b"A" * (cronlens.MAX_CONFIG_BYTES + 10))
            buf = io.StringIO()
            with mock.patch.object(sys, "stderr", buf):
                cfg = cronlens.load_config(big_cfg)
            self.assertEqual(cfg.theme, "Classico")
            self.assertIn("limite", buf.getvalue().lower())

    def test_sec07_parse_entries_unicode_and_large_numbers(self) -> None:
        lines = [
            "² 5 * * * /bin/echo unicode_digit",
            f"{'9' * 5000} 1 * * * /bin/echo huge_digit",
            "99 99 * * * /bin/echo out_of_range",
            "05 07 * * * /bin/echo valid",
        ]
        entries = cronlens.parse_entries(lines)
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
                found = cronlens._find_crontab_binary()
            if sys_crontab is not None:
                self.assertEqual(found, sys_crontab)
            else:
                self.assertEqual(found, fake)


if __name__ == "__main__":
    unittest.main()

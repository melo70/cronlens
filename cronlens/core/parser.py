# SPDX-License-Identifier: GPL-3.0-or-later
"""Crontab parser and linear-time command cleanup engine driven by definitions/security.json."""

from __future__ import annotations

import re
import shlex

from ..definitions_loader import DefinitionRegistry
from .models import CronEntry
from .security import TextSanitizer


def _safe_compile(pattern: object, fallback: str, label: str) -> re.Pattern[str]:
    if isinstance(pattern, str) and pattern:
        try:
            return re.compile(pattern)
        except re.error as exc:
            TextSanitizer.stderr(
                f"Warning: invalid regex for '{label}' in security.json ({exc}); using default."
            )
    return re.compile(fallback)


def _load_parser_rules() -> tuple[
    re.Pattern[str],
    frozenset[str],
    re.Pattern[str],
    re.Pattern[str],
    re.Pattern[str],
    str,
]:
    sec = DefinitionRegistry.get_security()
    pats = sec.get("parser_patterns", {})
    if not isinstance(pats, dict):
        pats = {}
    env_re = _safe_compile(pats.get("env_var_re"), r"^[A-Za-z_][A-Za-z0-9_]*\s*=", "env_var_re")
    cd_re = _safe_compile(
        pats.get("cd_re"), r"^cd\s+([^\s;&|`()<>%]+)\s*(?:&&|;)\s*(.+)$", "cd_re"
    )
    prof_re = _safe_compile(
        pats.get("profile_re"), r"^(\.\s+(?:\$HOME|~)/\.bash_profile)\s*;\s*", "profile_re"
    )
    red_re = _safe_compile(
        pats.get("redirect_re"),
        r"(?:(?<=^)|(?<=\s))((?:1?>>?|2>>?|&>>?)\s*[^\s;&|`()<>%]+(?:\s+2>&1)?|2>&1)$",
        "redirect_re",
    )
    raw_sens = sec.get("sensitive_env_vars", [])
    sensitive = frozenset(
        str(v).strip()
        for v in (raw_sens if isinstance(raw_sens, list) else [])
        if isinstance(v, str) and v.strip()
    )
    deco_chars = str(pats.get("decorative_comment_chars", "=-_*#~+."))
    return env_re, sensitive, cd_re, prof_re, red_re, deco_chars


_ENV_RE, _SENSITIVE_ENV, _CD_RE, _PROFILE_RE, _REDIRECT_RE, _DECO_CHARS = _load_parser_rules()


class CronParser:
    """Parses crontab lines into CronEntry objects, environment directives, and skipped lines."""

    ENV_VAR_RE = _ENV_RE
    SENSITIVE_ENV_VARS = _SENSITIVE_ENV
    CD_RE = _CD_RE
    PROFILE_RE = _PROFILE_RE
    REDIRECT_RE = _REDIRECT_RE
    DECORATIVE_COMMENT_CHARS = _DECO_CHARS

    @classmethod
    def is_sensitive_env(cls, env_line: str) -> bool:
        var_name = env_line.split("=", 1)[0].strip()
        return var_name in cls.SENSITIVE_ENV_VARS

    @staticmethod
    def _has_unquoted_shell_chain(text: str) -> bool:
        """Returns True if text contains unquoted shell chain operators (;, |, &&)."""
        in_single = False
        in_double = False
        escaped = False
        i = 0
        length = len(text)
        while i < length:
            ch = text[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\" and not in_single:
                escaped = True
                i += 1
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                i += 1
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                i += 1
                continue
            if not in_single and not in_double:
                if ch in (";", "|"):
                    return True
                if ch == "&" and i + 1 < length and text[i + 1] == "&":
                    return True
            i += 1
        return False

    @classmethod
    def split_executable_and_options(cls, script_cmd: str) -> tuple[str, str]:
        text = script_cmd.strip()
        if not text:
            return "-", "-"
        if cls._has_unquoted_shell_chain(text):
            return text, "-"

        in_single = False
        in_double = False
        escaped = False
        split_at = len(text)
        for idx, ch in enumerate(text):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and not in_single:
                escaped = True
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                continue
            if not in_single and not in_double and ch.isspace():
                split_at = idx
                break

        first_raw = text[:split_at]
        rest_raw = text[split_at:].strip()
        try:
            parsed = shlex.split(first_raw)
            exe = parsed[0] if parsed else first_raw
        except ValueError:
            exe = first_raw
        opts = rest_raw if rest_raw else "-"
        return exe, opts

    @classmethod
    def clean_command(cls, cmd: str) -> tuple[str, str, str, str, str, str]:
        working = cmd.strip()

        profile = "-"
        prof_match = cls.PROFILE_RE.match(working)
        if prof_match:
            profile = prof_match.group(1).strip()
            working = working[prof_match.end():].strip()

        redirect = "-"
        red_match = cls.REDIRECT_RE.search(working)
        if red_match:
            redirect = red_match.group(1).strip()
            working = working[:red_match.start()].strip()

        directory = "-"
        script = working
        cd_match = cls.CD_RE.match(working)
        if cd_match:
            directory = cd_match.group(1).strip()
            script = cd_match.group(2).strip()

        executable, options = cls.split_executable_and_options(script)
        return directory, script, executable, options, profile, redirect

    @classmethod
    def parse_env_vars(cls, lines: list[str]) -> list[str]:
        """Extracts environment variable directives (KEY=VALUE) defined in the crontab."""
        env_vars: list[str] = []
        for line in lines:
            stripped = TextSanitizer.sanitize(line).strip()
            if stripped and not stripped.startswith("#") and cls.ENV_VAR_RE.match(stripped):
                env_vars.append(stripped)
        return env_vars

    @classmethod
    def _extract_comment_text(cls, stripped_line: str) -> str:
        """Extracts clean comment text, ignoring empty or purely decorative lines."""
        text = stripped_line.lstrip("#").strip()
        if not text:
            return ""
        if all(ch in cls.DECORATIVE_COMMENT_CHARS or ch.isspace() for ch in text):
            return ""
        return text

    @classmethod
    def parse_skipped_lines(
        cls, lines: list[str], system_crontab: bool = False
    ) -> list[tuple[int, str]]:
        """Returns (1-based line_number, text) for non-comment, non-env malformed lines."""
        skipped: list[tuple[int, str]] = []
        min_parts = 7 if system_crontab else 6
        for lineno, line in enumerate(lines, start=1):
            stripped = TextSanitizer.sanitize(line).strip()
            if not stripped or stripped.startswith("#") or cls.ENV_VAR_RE.match(stripped):
                continue
            if stripped.startswith("@"):
                min_at = 3 if system_crontab else 2
                if len(stripped.split(None, min_at - 1)) < min_at:
                    skipped.append((lineno, stripped))
                continue
            if len(stripped.split(None, min_parts - 1)) < min_parts:
                skipped.append((lineno, stripped))
        return skipped

    @classmethod
    def parse_entries(
        cls, lines: list[str], system_crontab: bool = False
    ) -> list[CronEntry]:
        entries: list[CronEntry] = []
        pending_comments: list[str] = []
        idx = 0

        for line in lines:
            stripped = TextSanitizer.sanitize(line).strip()
            if not stripped or cls.ENV_VAR_RE.match(stripped):
                pending_comments.clear()
                continue
            if stripped.startswith("#"):
                comment_text = cls._extract_comment_text(stripped)
                if comment_text:
                    pending_comments.append(comment_text)
                continue

            if stripped.startswith("@"):
                if system_crontab:
                    sched_parts = stripped.split(None, 2)
                    if len(sched_parts) < 3:
                        pending_comments.clear()
                        continue
                    when, user_val, cmd = sched_parts
                else:
                    sched_parts = stripped.split(None, 1)
                    if len(sched_parts) < 2:
                        pending_comments.clear()
                        continue
                    when = sched_parts[0]
                    user_val = "-"
                    cmd = sched_parts[1]
                directory, script, exe, opts, profile, redirect = cls.clean_command(cmd)
                comment_val = "\n".join(pending_comments) if pending_comments else "-"
                pending_comments.clear()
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
                        comment=comment_val,
                        user=user_val,
                    )
                )
                idx += 1
                continue

            if system_crontab:
                parts = stripped.split(None, 6)
                if len(parts) < 7:
                    pending_comments.clear()
                    continue
                minute, hour, dom, month, dow, user_val, cmd = parts
            else:
                parts = stripped.split(None, 5)
                if len(parts) < 6:
                    pending_comments.clear()
                    continue
                minute, hour, dom, month, dow, cmd = parts
                user_val = "-"

            directory, script, exe, opts, profile, redirect = cls.clean_command(cmd)
            comment_val = "\n".join(pending_comments) if pending_comments else "-"
            pending_comments.clear()

            ora_label, sort_time = cls._format_schedule_time(minute, hour)
            freq_label = (
                "daily"
                if (dom, month, dow) == ("*", "*", "*")
                else f"{dom} {month} {dow}"
            )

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
                    comment=comment_val,
                    user=user_val,
                )
            )
            idx += 1

        return entries

    @staticmethod
    def _format_schedule_time(minute: str, hour: str) -> tuple[str, tuple[int, int, str]]:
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
                return f"{h_num:02d}:{m_num:02d}", (h_num, m_num, "")
        label = f"{minute} {hour}"
        return label, (98, 98, label)

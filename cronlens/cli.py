# SPDX-License-Identifier: GPL-3.0-or-later
"""CLI entry point, argument parser, JSON exporter, and non-interactive subcommand handlers."""

from __future__ import annotations

import argparse
import curses
import datetime
import json
import locale
import os
import signal
import sys

from .core.models import AppConfig, CronEntry, _SignalExit
from .core.parser import CronParser
from .core.security import TextSanitizer
from .definitions_loader import DefinitionRegistry
from .services.audit_logger import AuditLogger
from .services.backup_store import BackupStore
from .services.config_store import ConfigStore
from .services.crontab_loader import CrontabLoader
from .ui.app import CronLensApp
from .ui.layout import LayoutEngine
from .ui.theme_manager import ThemeManager


def _version() -> str:
    from . import __version__

    return __version__


def format_json_export(
    entries: list[CronEntry],
    env_vars: list[str],
    skipped_lines: list[tuple[int, str]],
    source_label: str,
    system_crontab: bool,
    sort_mode: str,
    now: datetime.datetime | None = None,
) -> str:
    """Serializes parsed crontab data into structured JSON for non-interactive pipelines."""
    ordered = CronEntry.sort_entries(entries, sort_mode)
    ref_now = now if now is not None else datetime.datetime.now()
    payload = {
        "version": _version(),
        "source": source_label,
        "system_crontab": system_crontab,
        "env_vars": [
            {"raw": item, "sensitive": CronParser.is_sensitive_env(item)}
            for item in env_vars
        ],
        "skipped_lines": [
            {"line": lineno, "text": text} for lineno, text in skipped_lines
        ],
        "jobs": [entry.to_dict(now=ref_now) for entry in ordered],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _cli_show_log(args: argparse.Namespace, audit_logger: AuditLogger) -> None:
    try:
        log_entries = AuditLogger.read_entries(audit_logger.log_path, tail=args.tail)
    except (OSError, ValueError) as exc:
        TextSanitizer.stderr(f"Error reading audit log: {exc}")
        sys.exit(1)
    if args.json:
        print(
            json.dumps(
                {
                    "version": _version(),
                    "log_file": audit_logger.log_path,
                    "entries": [AuditLogger.parse_entry(ln) for ln in log_entries],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    elif log_entries:
        print("\n".join(log_entries))
    else:
        print(
            f"No audit log entries found in {TextSanitizer.sanitize(audit_logger.log_path)}."
        )


def _cli_list_backups(
    args: argparse.Namespace,
    effective_backup_dir: str,
    audit_logger: AuditLogger,
) -> None:
    records = BackupStore.list_snapshots(effective_backup_dir)
    audit_logger.log(
        action="list_backups",
        target=effective_backup_dir,
        result="ok",
        details=f"mode=cli count={len(records)}",
    )
    if args.json:
        print(
            json.dumps(
                {
                    "version": _version(),
                    "backup_dir": effective_backup_dir,
                    "backups": [r.to_dict() for r in records],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(BackupStore.format_list_table(records, effective_backup_dir))


def _cli_backup(
    args: argparse.Namespace,
    effective_backup_dir: str,
    effective_backup_keep: int,
    audit_logger: AuditLogger,
) -> None:
    lines = CrontabLoader.load_lines(args.source, require_tty=False)
    raw_text = ("\n".join(lines) + "\n") if lines else ""
    source_label = "stdin" if args.source == "-" else (args.source or "crontab -l")
    try:
        rec, created, msg = BackupStore.create_snapshot(
            backup_dir=effective_backup_dir,
            raw_text=raw_text,
            source_label=source_label,
            message=args.message,
            keep=effective_backup_keep,
            force=args.force,
            system_crontab=args.system,
        )
    except OSError as exc:
        audit_logger.log(
            action="backup",
            target=source_label,
            result="error",
            details=f"mode=cli err={exc}",
        )
        TextSanitizer.stderr(f"Error creating backup: {exc}")
        sys.exit(1)
    audit_logger.log(
        action="backup",
        target=rec.snapshot_id,
        result="created" if created else "unchanged",
        details=(
            f"mode=cli source={source_label} jobs={rec.job_count} "
            f"sha256={rec.sha256[:12]} msg={args.message or '-'}"
        ),
    )
    if args.json:
        print(
            json.dumps(
                {"created": created, "message": msg, "backup": rec.to_dict()},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(
            f"{TextSanitizer.sanitize(msg)}  "
            f"(jobs: {rec.job_count}, sha256: {rec.sha256[:12]})"
        )


def _cli_diff(
    args: argparse.Namespace,
    effective_backup_dir: str,
    audit_logger: AuditLogger,
) -> None:
    if len(args.diff) > 2:
        TextSanitizer.stderr("Error: --diff accepts 1 or 2 backup IDs.")
        sys.exit(1)
    try:
        rec1, text1 = BackupStore.load_snapshot(effective_backup_dir, args.diff[0])
        if len(args.diff) == 2:
            rec2, text2 = BackupStore.load_snapshot(effective_backup_dir, args.diff[1])
            diff_lines = BackupStore.diff_texts(
                text1,
                text2,
                from_label=f"backup:{rec1.snapshot_id}",
                to_label=f"backup:{rec2.snapshot_id}",
            )
            diff_target = f"{rec1.snapshot_id}..{rec2.snapshot_id}"
        else:
            if args.source:
                live_lines = CrontabLoader.load_lines(args.source, require_tty=False)
                live_text = ("\n".join(live_lines) + "\n") if live_lines else ""
                to_lbl = args.source
            else:
                ok_live, live_text, live_err = CrontabLoader.read_system_crontab_optional()
                if not ok_live:
                    audit_logger.log(
                        action="diff",
                        target=rec1.snapshot_id,
                        result="error",
                        details=f"mode=cli err={live_err}",
                    )
                    TextSanitizer.stderr(f"Error reading crontab -l: {live_err}")
                    sys.exit(1)
                to_lbl = "current crontab"
            diff_lines = BackupStore.diff_texts(
                text1,
                live_text,
                from_label=f"backup:{rec1.snapshot_id}",
                to_label=to_lbl,
            )
            diff_target = f"{rec1.snapshot_id}..{to_lbl}"
    except (OSError, ValueError) as exc:
        audit_logger.log(
            action="diff",
            target=args.diff[0],
            result="error",
            details=f"mode=cli err={exc}",
        )
        TextSanitizer.stderr(f"Error: {exc}")
        sys.exit(1)
    audit_logger.log(
        action="diff",
        target=diff_target,
        result="ok",
        details=f"mode=cli lines={len(diff_lines)}",
    )
    if diff_lines:
        print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
    else:
        print("No differences.")


def _cli_restore(
    args: argparse.Namespace,
    effective_backup_dir: str,
    effective_backup_keep: int,
    audit_logger: AuditLogger,
) -> None:
    if args.system:
        TextSanitizer.stderr(
            "Error: --restore only applies to user crontabs (not --system /etc/crontab)."
        )
        sys.exit(1)
    ok_live, current_text, live_err = CrontabLoader.read_system_crontab_optional()
    if not ok_live:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli err={live_err}",
        )
        TextSanitizer.stderr(f"Error reading crontab -l: {live_err}")
        sys.exit(1)

    if args.dry_run:
        ok, msg, diff_lines, _pre = BackupStore.restore_snapshot(
            backup_dir=effective_backup_dir,
            snapshot_id=args.restore,
            current_raw_text=current_text,
            keep=effective_backup_keep,
            dry_run=True,
        )
        audit_logger.log(
            action="restore_dry_run",
            target=args.restore,
            result="ok" if ok else "error",
            details=f"mode=cli diff_lines={len(diff_lines)} msg={msg}",
        )
        if not ok:
            TextSanitizer.stderr(msg)
            sys.exit(1)
        if diff_lines:
            print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
        else:
            print("No differences.")
        print(TextSanitizer.sanitize(msg))
        return

    try:
        preview_rec, preview_text = BackupStore.load_snapshot(
            effective_backup_dir, args.restore
        )
    except (OSError, ValueError) as exc:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli msg={exc}",
        )
        TextSanitizer.stderr(f"Error: {exc}")
        sys.exit(1)

    ok_prev, prev_msg, diff_lines, _ = BackupStore.restore_snapshot(
        backup_dir=effective_backup_dir,
        snapshot_id=args.restore,
        current_raw_text=current_text,
        keep=effective_backup_keep,
        dry_run=True,
        expected_sha256=preview_rec.sha256,
    )
    if not ok_prev:
        audit_logger.log(
            action="restore",
            target=args.restore,
            result="error",
            details=f"mode=cli msg={prev_msg}",
        )
        TextSanitizer.stderr(prev_msg)
        sys.exit(1)
    if diff_lines:
        print("\n".join(TextSanitizer.sanitize(ln) for ln in diff_lines))
    else:
        print("No differences between current crontab and target snapshot.")
    if not preview_text.strip():
        print(
            f"WARNING: Target snapshot '{preview_rec.snapshot_id}' is EMPTY (0 jobs) "
            f"— restoring it will clear your active crontab."
        )

    live_text_for_apply = current_text
    if not args.yes:
        if not sys.stdin.isatty():
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details="mode=cli non-interactive stdin without --yes",
            )
            TextSanitizer.stderr(
                "Error: --restore requires interactive confirmation (or pass --yes)."
            )
            sys.exit(1)
        try:
            answer = input(
                f"Restore crontab from '{args.restore}'? Type 'yes' to confirm: "
            ).strip()
        except EOFError:
            answer = ""
        if answer != "yes":
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="cancelled",
                details="mode=cli user declined confirmation",
            )
            print("Restore cancelled.")
            return
        ok_recheck, latest_live, recheck_err = CrontabLoader.read_system_crontab_optional()
        if not ok_recheck:
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details=f"mode=cli recheck_err={recheck_err}",
            )
            TextSanitizer.stderr(f"Error re-reading crontab -l: {recheck_err}")
            sys.exit(1)
        if latest_live != current_text:
            audit_logger.log(
                action="restore",
                target=args.restore,
                result="error",
                details="mode=cli live crontab changed during confirmation",
            )
            TextSanitizer.stderr(
                "Restore aborted: live crontab changed during confirmation. "
                "Re-run --restore to review the updated diff."
            )
            sys.exit(1)
        live_text_for_apply = latest_live

    ok, msg, _diff, pre_id = BackupStore.restore_snapshot(
        backup_dir=effective_backup_dir,
        snapshot_id=args.restore,
        current_raw_text=live_text_for_apply,
        keep=effective_backup_keep,
        dry_run=False,
        expected_sha256=preview_rec.sha256,
    )
    audit_logger.log(
        action="restore",
        target=args.restore,
        result="ok" if ok else "error",
        details=f"mode=cli pre_backup={pre_id or '-'} msg={msg}",
    )
    if not ok:
        TextSanitizer.stderr(msg)
        sys.exit(1)
    print(TextSanitizer.sanitize(msg))


def main() -> None:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    layout_engine = LayoutEngine()
    preset_choices = tuple(layout_engine.preset_names())

    parser = argparse.ArgumentParser(
        description="btop-inspired, zero-dependency curses TUI viewer & auditor for crontab."
    )
    parser.add_argument(
        "source", nargs="?", help="Crontab file path or '-' for stdin (default: crontab -l)"
    )
    parser.add_argument(
        "--config",
        help="Path to INI configuration file (default: ~/.config/cronlens/config.ini)",
    )
    parser.add_argument(
        "--theme", help="Initial color theme name (e.g. Classic, Nord, Dracula)"
    )
    parser.add_argument(
        "--preset",
        choices=preset_choices,
        default=None,
        help="Initial btop layout preset (overrides [ui] preset in config.ini)",
    )
    parser.add_argument(
        "--list-themes",
        action="store_true",
        help="List all built-in color themes with ANSI color preview and exit",
    )

    raw_group = parser.add_mutually_exclusive_group()
    raw_group.add_argument(
        "--raw",
        dest="raw",
        action="store_true",
        default=None,
        help="Do not strip .bash_profile and redirects",
    )
    raw_group.add_argument(
        "--clean",
        dest="raw",
        action="store_false",
        help="Force cleaned command view (overrides raw = true in config.ini)",
    )

    view_group = parser.add_mutually_exclusive_group()
    view_group.add_argument(
        "--full-cron",
        dest="full_cron",
        action="store_true",
        default=None,
        help="Show the 5 cron schedule fields separately",
    )
    view_group.add_argument(
        "--compact",
        dest="full_cron",
        action="store_false",
        help="Force compact table view (overrides view = full in config.ini)",
    )

    borders_group = parser.add_mutually_exclusive_group()
    borders_group.add_argument(
        "--ascii",
        dest="borders",
        action="store_const",
        const="ascii",
        default=None,
        help="Use ASCII borders (+-|) instead of Unicode",
    )
    borders_group.add_argument(
        "--unicode",
        dest="borders",
        action="store_const",
        const="unicode",
        help="Force Unicode borders (overrides borders = ascii in config.ini)",
    )

    color_group = parser.add_mutually_exclusive_group()
    color_group.add_argument(
        "--no-color",
        dest="color",
        action="store_false",
        default=None,
        help="Start in Black & White mode (or disable ANSI preview in --list-themes)",
    )
    color_group.add_argument(
        "--color",
        dest="color",
        action="store_true",
        help="Force color mode on (overrides color = false in config.ini)",
    )

    parser.add_argument(
        "--sort",
        choices=("original", "time", "directory", "dir"),
        default=None,
        help="Initial sort order (overrides sort in config.ini)",
    )
    mouse_group = parser.add_mutually_exclusive_group()
    mouse_group.add_argument(
        "--no-mouse",
        dest="mouse",
        action="store_false",
        default=None,
        help="Disable TUI mouse click/wheel capture (keeps native terminal text selection)",
    )
    mouse_group.add_argument(
        "--mouse",
        dest="mouse",
        action="store_true",
        help="Force TUI mouse support on (overrides mouse = false in config.ini)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Export parsed crontab jobs and environment variables as JSON (no TTY required)",
    )
    parser.add_argument(
        "--system",
        action="store_true",
        help="Parse 6-field system crontabs (/etc/crontab, /etc/cron.d/*) with a USER column",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Create an immutable local snapshot of the crontab (no Git required) and exit",
    )
    parser.add_argument(
        "-m",
        "--message",
        default="",
        help="Optional note attached to a snapshot created with --backup",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force creating a new backup snapshot even if content is unchanged",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Directory for crontab backups (default: ~/.local/state/cronlens/backups)",
    )
    parser.add_argument(
        "--backup-keep",
        type=int,
        default=None,
        help="Maximum number of backup snapshots to retain (0 = unlimited, default: 50)",
    )
    parser.add_argument(
        "--list-backups",
        action="store_true",
        help="List saved crontab backup snapshots and exit (supports --json)",
    )
    parser.add_argument(
        "--diff",
        nargs="+",
        metavar="ID",
        help="Show unified diff for a backup ID vs live crontab (or between two backup IDs)",
    )
    parser.add_argument(
        "--restore",
        metavar="ID",
        help="Restore live crontab from a verified backup snapshot (creates pre-restore backup)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview --restore verification and diff without modifying crontab",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt for --restore",
    )
    parser.add_argument(
        "--log",
        "--show-log",
        dest="show_log",
        action="store_true",
        help="Show recent audit log entries and exit (supports --tail and --json)",
    )
    parser.add_argument(
        "--tail",
        type=int,
        default=50,
        help="Number of recent audit log lines to show with --log (0 = all, default: 50)",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="Override audit log path (default: ~/.local/state/cronlens/audit.log)",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable audit logging for this run",
    )
    parser.add_argument(
        "-v",
        "-V",
        "--version",
        action="version",
        version=f"cronlens {_version()}",
    )

    args = parser.parse_args()

    if args.backup_keep is not None and args.backup_keep < 0:
        parser.error("--backup-keep must be >= 0 (use 0 for unlimited).")
    if args.tail < 0:
        parser.error("--tail must be >= 0 (use 0 for all entries).")

    active_actions = [
        name
        for name, enabled in (
            ("--log/--show-log", args.show_log),
            ("--list-themes", args.list_themes),
            ("--list-backups", args.list_backups),
            ("--backup", args.backup),
            ("--diff", bool(args.diff)),
            ("--restore", bool(args.restore)),
        )
        if enabled
    ]
    if len(active_actions) > 1:
        parser.error(f"conflicting action flags: {', '.join(active_actions)}")

    cfg = ConfigStore.load(args.config)

    effective_backup_dir = BackupStore.resolve_dir(
        args.backup_dir if args.backup_dir is not None else cfg.backup_dir
    )
    effective_backup_keep = (
        args.backup_keep if args.backup_keep is not None else cfg.backup_keep
    )
    audit_logger = AuditLogger(
        log_path=args.log_file if args.log_file is not None else cfg.audit_log_file,
        enabled=(False if args.no_log else cfg.audit_enabled),
        max_bytes=cfg.audit_max_bytes,
        verbose=cfg.audit_verbose,
    )

    if args.show_log:
        _cli_show_log(args, audit_logger)
        return

    if args.list_themes:
        active_theme = args.theme if args.theme else cfg.theme
        no_color_env = bool(os.environ.get("NO_COLOR", ""))
        if args.color is True:
            use_ansi = True
        elif args.color is False or no_color_env:
            use_ansi = False
        else:
            use_ansi = cfg.color and sys.stdout.isatty()
        print(ThemeManager.format_theme_list(active_theme=active_theme, use_ansi=use_ansi))
        return

    if args.list_backups:
        _cli_list_backups(args, effective_backup_dir, audit_logger)
        return

    if args.backup:
        _cli_backup(args, effective_backup_dir, effective_backup_keep, audit_logger)
        return

    if args.diff:
        _cli_diff(args, effective_backup_dir, audit_logger)
        return

    if args.restore:
        _cli_restore(args, effective_backup_dir, effective_backup_keep, audit_logger)
        return

    try:
        c_enc = locale.nl_langinfo(locale.CODESET)
    except (AttributeError, locale.Error):
        c_enc = sys.stdout.encoding or locale.getpreferredencoding(False) or ""

    effective_borders = args.borders if args.borders is not None else cfg.borders
    if effective_borders == "ascii":
        ascii_mode = True
    elif effective_borders == "unicode":
        ascii_mode = False
    else:
        ascii_mode = "utf" not in c_enc.lower()

    if args.theme and not any(
        pal.name.lower() == args.theme.strip().lower() for pal in ThemeManager.PALETTES
    ):
        TextSanitizer.stderr(
            f"Warning: unknown theme '{args.theme}', falling back to Classic."
        )

    effective_sort = (
        ConfigStore.SORT_ALIASES[args.sort] if args.sort is not None else cfg.sort
    )
    effective_preset = args.preset if args.preset is not None else cfg.preset
    effective_cfg = AppConfig(
        theme=args.theme if args.theme else cfg.theme,
        color=cfg.color if args.color is None else args.color,
        borders=effective_borders,
        full_cron=cfg.full_cron if args.full_cron is None else args.full_cron,
        raw=cfg.raw if args.raw is None else args.raw,
        sort=effective_sort,
        mouse=cfg.mouse if args.mouse is None else args.mouse,
        preset=effective_preset,
        config_path=cfg.config_path,
        backup_dir=effective_backup_dir,
        backup_keep=effective_backup_keep,
    )

    lines = CrontabLoader.load_lines(args.source, require_tty=not args.json)
    env_vars = CronParser.parse_env_vars(lines)
    entries = CronParser.parse_entries(lines, system_crontab=args.system)
    skipped_lines = CronParser.parse_skipped_lines(lines, system_crontab=args.system)

    if args.json:
        source_label = "stdin" if args.source == "-" else (args.source or "crontab -l")
        audit_logger.log(
            action="export_json",
            target=source_label,
            result="ok",
            details=f"jobs={len(entries)} system={args.system}",
        )
        print(
            format_json_export(
                entries=entries,
                env_vars=env_vars,
                skipped_lines=skipped_lines,
                source_label=source_label,
                system_crontab=args.system,
                sort_mode=effective_cfg.sort,
            )
        )
        return

    if not entries:
        if skipped_lines:
            print(
                f"No active jobs found in crontab "
                f"({len(skipped_lines)} malformed line(s) skipped)."
            )
        else:
            print("No active jobs found in crontab.")
        return

    if not sys.stdout.isatty():
        TextSanitizer.stderr("Error: this tool requires an interactive terminal (TTY).")
        sys.exit(1)

    app = CronLensApp(
        entries=entries,
        env_vars=env_vars,
        config=effective_cfg,
        ascii_mode=ascii_mode,
        skipped_lines=skipped_lines,
        system_crontab=args.system,
        raw_lines=lines,
        source=args.source,
        audit_logger=audit_logger,
        persisted_config=cfg,
        layout_engine=layout_engine,
    )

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

    escdelay = DefinitionRegistry.get_limit("escdelay_ms", 25)
    os.environ.setdefault("ESCDELAY", str(escdelay))
    tui_source = "stdin" if args.source == "-" else (args.source or "crontab -l")
    audit_logger.log(
        action="session_start",
        target=tui_source,
        result="ok",
        details=f"mode=tui preset={effective_cfg.preset} jobs={len(entries)} system={args.system}",
    )

    session_end_logged = False
    try:
        curses.wrapper(app.run)
    except (KeyboardInterrupt, _SignalExit):
        pass
    except curses.error as exc:
        audit_logger.log(
            action="session_end",
            target=tui_source,
            result="error",
            details=f"mode=tui err={exc}",
        )
        session_end_logged = True
        TextSanitizer.stderr(f"Error initializing curses terminal: {exc}")
        sys.exit(1)
    finally:
        if not session_end_logged:
            audit_logger.log(
                action="session_end",
                target=tui_source,
                result="ok",
                details="mode=tui",
            )
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass

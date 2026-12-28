# Complete Code Guide to `cronlens.py`

*Language: **English** · [Italiano](./guida-al-codice-cronlens.md)*

**Documented version:** `v1.10.0`  
**Related documents:** [Roadmap (`ROADMAP.md`)](./ROADMAP.md) · [Code Review (`CODE_REVIEW.md`)](./CODE_REVIEW.md) · [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md) · [Changelog (`CHANGELOG.md`)](./CHANGELOG.md)

This document explains the object-oriented architecture, classes, execution workflow, and Python constructs used in `cronlens.py`. Its goal is twofold: to provide a deep understanding of how a production-hardened, zero-dependency `curses` application works, and to show you exactly where to make changes when customizing parsing, configuration, schedule evaluation, backup/recovery, colors, keybindings, or layout without introducing regressions.

---

## 1. Overall OOP Architecture and Block Workflow

`cronlens.py` is structured as a single-file, zero-dependency application compatible with **Python 3.7+**, organized into cohesive classes following the **Single Responsibility Principle (SRP)** with `main()` as the sole CLI entry point. Keeping data models, safe I/O, backup/versioning, schedule evaluation, parsing, theme management, and `curses` rendering cleanly separated makes every layer independently testable (`test_cronlens.py`) and safe to extend.

### Full `cronlens` Execution Workflow (`v1.10.0`)

```mermaid
flowchart TD
    START["CLI Startup: main() + argparse + locale"]:::cli
    CFG["ConfigStore.load() - defaults < config.ini < CLI flags"]:::cli

    START --> CFG

    CFG -->|"--version"| OUT_VER["Print cronlens v1.10.0 and exit"]:::cli
    CFG -->|"--list-themes"| OUT_THEMES["ThemeManager.format_theme_list() - ANSI preview / plain"]:::tui
    CFG -->|"--log / --show-log"| OUT_LOG["AuditLogger.read_entries() - Last N lines or JSON"]:::audit
    CFG -->|"--list-backups"| BK_LIST["BackupStore.list_snapshots() + AuditLogger"]:::backup
    CFG -->|"--backup"| BK_CREATE["CrontabLoader + BackupStore.create_snapshot() + AuditLogger"]:::backup
    CFG -->|"--diff"| BK_DIFF["BackupStore.load_snapshot() + diff_texts() + AuditLogger"]:::backup
    CFG -->|"--restore"| BK_RESTORE["SHA-256 -> Diff -> Confirm -> Pre-restore -> crontab - + AuditLogger"]:::backup

    CFG -->|"Viewer / --json"| LOADER["CrontabLoader.load_lines() - Bounded Popen 10 MiB / file / stdin"]:::io
    LOADER --> SAN["TextSanitizer & BoundedReader - Strict LF, anti-OOM, C0/C1/BiDi"]:::io
    SAN --> PARSER["CronParser - parse_env_vars, parse_entries (+comments/--system), parse_skipped_lines"]:::parser
    PARSER --> SCHED["CronSchedule - describe() & next_run() in pure datetime/calendar"]:::parser

    SCHED -->|"--json (no TTY)"| OUT_JSON["format_json_export() + AuditLogger"]:::parser
    SCHED -->|"Interactive TUI (TTY)"| SIG["SIGTERM/SIGHUP handlers + ESCDELAY=25 + AuditLogger + curses.wrapper()"]:::tui

    SIG --> APP["CronLensApp.run() - Cached _visible_entries & _table_layout"]:::tui
    APP --> RENDER["CursesRenderer - Adaptive table (#) + 7 Modals + Live Watch + Mouse"]:::tui

    APP -->|"Enter / Space"| M_DET["Job Details Modal - Summary, Next run, Comment, PgUp/PgDn scroll"]:::modal
    APP -->|"e / E"| M_ENV["Environment Modal - Sensitive [!] highlight, scrollable"]:::modal
    APP -->|"t / T"| M_THEME["Theme Picker Modal - Live preview, Enter applies, Esc restores"]:::modal
    APP -->|"? / h"| M_HELP["Interactive Help Modal - Cursor list + Details & Examples (Enter)"]:::modal
    APP -->|"l / L"| M_LOG["Audit Log Modal - Read-only, newest first, refresh with r"]:::audit
    APP -->|"S / v / V"| M_BK["TUI Backups & Versioning - Snapshot, diff, restore (R -> Y) + AuditLogger"]:::backup
    APP -->|"w / W"| SAVE_CFG["ConfigStore.save() - Atomic 0600 write + AuditLogger"]:::cli

    M_BK -->|"Confirmed restore"| RELOAD["Reload live entries/env/skipped + invalidate caches"]:::tui
    RELOAD --> APP

    classDef cli fill:#dbeafe,stroke:#2563eb,color:#1e3a8a,stroke-width:2px
    classDef io fill:#cffafe,stroke:#0891b2,color:#164e63,stroke-width:2px
    classDef parser fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef backup fill:#ffe4e6,stroke:#e11d48,color:#881337,stroke-width:2px
    classDef audit fill:#fed7aa,stroke:#ea580c,color:#7c2d12,stroke-width:2px
    classDef tui fill:#dcfce7,stroke:#16a34a,color:#14532d,stroke-width:2px
    classDef modal fill:#f3e8ff,stroke:#9333ea,color:#581c87,stroke-width:2px
```

### Architectural Layer Map

| Layer | Classes / Functions | Responsibility |
|---|---|---|
| **Domain & Models** | `_SignalExit`, `CronEntry`, `AppConfig`, `BackupRecord`, `HelpTopic`, `ColorPalette`, `Theme` | Structured data representations, shared sorting (`sort_entries`), filtering (`matches_filter`), JSON serialization (`to_dict`), interactive Help entries, and signal exit exception. |
| **Sanitization & Safe I/O** | `TextSanitizer`, `BoundedReader` | Terminal/Unicode sanitization (C0/C1/BiDi/zero-width), Unicode/ASCII truncation, sanitized `stderr`, memory-bounded binary reads, and strict LF line splitting. |
| **Configuration** | `ConfigStore` | XDG/legacy path resolution, defensive INI loading (`[ui]` and `[backup]`), and atomic symlink-safe saving (`0700`/`0600`). |
| **Input, Backup & Audit** | `CrontabLoader`, `BackupStore`, `AuditLogger` | Bounded reading from `stdin` (`-`), local files, or `crontab -l` (`Popen` + `Timer`), safe `crontab -` writes, Git-free `SHA-256` snapshots (dedup, retention, diff, recovery), and sanitized append-only audit logging (`0600`, symlink-safe, size-rotating). |
| **Schedule & Parsing** | `CronSchedule`, `CronParser` | Pure-Python cron schedule evaluator (`describe`, `next_run`, `format_next_run`); job parsing (5-field user & 6-field `--system`), contiguous comments, environment variables, and skipped malformed lines. |
| **Theming & Rendering** | `ThemeManager`, `CursesRenderer` | 18-palette catalog, CLI ANSI preview (`format_theme_list`), color-pair caching, adaptive narrow-terminal layout (`column_gap`, `compute_widths`), and 6 scrollable centered modals (including interactive Help with examples and Audit Log). |
| **TUI Controller, Export & CLI** | `CronLensApp`, `format_json_export()`, `main()` | Interactive state machine with filter/layout caches, `--json` export, inverse CLI flags, signal protection, and `curses.wrapper`. |

---

## 2. Header, Python Compatibility, and Imported Libraries

```python
#!/usr/bin/env python3
from __future__ import annotations

__version__ = "1.10.0"
```

The **shebang** (`#!/usr/bin/env python3`) runs the script with the first `python3` interpreter in `PATH`. `from __future__ import annotations` defers evaluation of type annotations (such as `str | None` or `list[CronEntry]`) at runtime, preserving compatibility with **Python 3.7+** (including **Python 3.9** on enterprise Linux). `__version__` acts as the single source of truth exposed via `-v`/`-V`/`--version` and verified against `pyproject.toml` in the test suite.

Every imported module belongs to the Python **standard library**:

| Module | Role in the script |
|---|---|
| `argparse` | Parses CLI flags (mutually exclusive inverse flag groups, `--list-themes`, `--json`, `--system`, `--backup`/`--diff`/`--restore`, `-v`/`-V`/`--version`). |
| `calendar` | Computes exact month lengths (including leap years / Feb 29) for `CronSchedule.next_run()`. |
| `configparser` | Reads INI preferences (`config.ini`, `[ui]` and `[backup]` sections) with `interpolation=None`. |
| `curses` | Manages the TUI, color pairs, overlapping modal windows, and Unicode key reading (`get_wch`). |
| `dataclasses` | Generates boilerplate for `CronEntry`, `AppConfig`, `BackupRecord`, `ColorPalette`, and `Theme`. |
| `datetime` | Computes timestamps, relative countdowns, and next-run dates (`CronSchedule`) plus snapshot ISO-8601 timestamps (`BackupStore`). |
| `difflib` | Generates unified diffs (`unified_diff`) between snapshots and live crontabs in both CLI (`--diff`/`--restore`) and TUI. |
| `fcntl` *(POSIX)* | Non-blocking exclusive locking (`LOCK_EX \| LOCK_NB`, bounded 0.5 s retry, NFS-safe) around audit log rotation and appends. |
| `getpass` | Records the current username in backup snapshot metadata. |
| `hashlib` | Computes and verifies `SHA-256` checksums for snapshot deduplication and tamper detection in `BackupStore`. |
| `json` | Serializes `--json` output and reads/writes `<id>.json` backup metadata. |
| `locale` | Detects the terminal's real encoding (`CODESET`) for automatic Unicode/ASCII border fallback. |
| `os` | Handles `/dev/tty` descriptors (`open`, `dup2`, `close`), permissions (`chmod`, `makedirs`), `fsync`, symlink checks, `ESCDELAY`, and atomic `os.replace`. |
| `re` | Precompiled linear-time regexes for cron parsing, command cleanup, snapshot ID validation, and control-character sanitization. |
| `shlex` | POSIX-compliant unquoting of the executable token when splitting command and options. |
| `shutil` | Resolves the `crontab` binary preferring standard system directories (`/usr/bin:/bin`). |
| `signal` | Traps `SIGTERM` and `SIGHUP` for guaranteed terminal restoration. |
| `stat` | Verifies `S_ISREG`/`S_ISLNK`/`S_ISFIFO` on opened file descriptors (`O_NOFOLLOW`/`O_NONBLOCK`) and enforces `0700` on private directories. |
| `subprocess` | Runs bounded streaming `crontab -l` and `crontab -` (`Popen`, `wait(timeout=2.0)`, `shell=False`, 10-second timeout). |
| `sys` | Provides access to `stdin`, `stdout`, `stderr`, and `sys.exit()`. |
| `tempfile` | Creates secure `0600` temporary files in the target directory for atomic `config.ini` and snapshot writes. |
| `textwrap` | Wraps long lines cleanly inside the detail, environment, and help modals. |
| `threading` | Drives `Timer` timeout enforcement on `crontab -l`/`crontab -` and bounded `stderr` draining without pipe deadlocks. |
| `time` | Short 25 ms sleeps in `AuditLogger`'s bounded non-blocking `flock` retry loop. |

---

## 3. Exceptions and Domain Models

### `_SignalExit`
Inherits from `BaseException` (like `KeyboardInterrupt` and `SystemExit`) rather than `Exception`, so no broad `except Exception:` block can swallow a `SIGTERM`/`SIGHUP`. It propagates cleanly through `curses.wrapper` so the terminal is always restored before exiting.

### `@dataclass` Models
* **`CronEntry`**: stores a parsed cron job (`index`, 5 cron fields, `ora_label`, `freq_label`, `directory`, `script`, `executable`, `options`, `profile`, `redirect`, `raw_cmd`, `raw_line`, `sort_time`, `comment`, `user`) and exposes:
  * `cron_expression`, `schedule_summary`, and `human_schedule` properties;
  * `next_run(now)` and `next_run_display(now)` delegated to `CronSchedule`;
  * `matches_filter(query_lower)` for live search (directory, script, raw command, time, frequency, cron expression, human summary, comment, and username);
  * `row_cells(full_cron, raw_mode, show_user)` for table rendering (compact/5-field and `--system` `USER` column);
  * `to_dict(now)` for `--json` and `sort_entries(entries, sort_mode)` shared between TUI and JSON.
* **`AppConfig`**: stores UI and backup preferences (`theme`, `color`, `borders`, `full_cron`, `raw`, `sort`, `config_path`, `backup_dir`, `backup_keep`).
* **`BackupRecord`** (`@dataclass(frozen=True)`): immutable snapshot metadata (`snapshot_id`, `created_at`, `sha256`, `user`, `source`, `job_count`, `env_count`, `size_bytes`, `message`, `.cron`/`.json` paths) with `to_dict()`.
* **`ColorPalette`** (`@dataclass(frozen=True)`): immutable color definitions used in `ThemeManager.PALETTES`, including `sel_fg` honored directly by `build_theme()`.
* **`Theme`**: holds precomputed integer `curses` attributes, `Theme.monochrome()`, and `cell_attrs(full_cron, show_user)`.

---

## 4. Sanitization, Safe I/O, and Configuration (`TextSanitizer`, `BoundedReader`, `ConfigStore`)

### `TextSanitizer`
* **`CTRL_CHARS_RE`**: strips C0 controls (`\x00-\x1f`), C1 controls (`\x7f-\x9f`), Unicode BiDi overrides (`\u202a-\u202e`, `\u2066-\u2069`), and zero-width characters (`\u200b-\u200f`, `\ufeff`).
* **`sanitize(text)`**: expands `\t` to a single space, then removes `CTRL_CHARS_RE`.
* **`truncate(text, width, ascii_mode=False)`**: uses `"…"` in Unicode mode and degrades cleanly to `"..."` / `"."` when `ascii_mode=True` (preventing `UnicodeEncodeError` drops on `LC_ALL=C` terminals).
* **`stderr(msg)`**: sanitizes error/warning messages before printing to `sys.stderr`.

### `BoundedReader`
* **`read_bytes(stream, max_bytes, label)`**: reads binary streams in 64 KiB chunks up to `max_bytes + 1`, preventing OOM hangs on multi-GB files or special devices (`/dev/zero`, `/dev/urandom`).
* **`split_cron_lines(text)`**: splits strictly on LF (`\n`), stripping only a single trailing `\r` for CRLF compatibility.

### `ConfigStore`
Encapsulates `config.ini` (`MAX_CONFIG_BYTES = 1 MiB`) across `[ui]` and `[backup]` sections:
* Respects `$XDG_CONFIG_HOME` **only when absolute**, falling back to `~/.config/cronlens/config.ini` and `~/.cronlens.ini`.
* `save()` rejects symlinks, creates `0o700` parent directories, writes atomically (`mkstemp` + `0o600` + `fsync` + `os.replace`), and abbreviates `$HOME` to `~` only on exact directory prefix (`home + os.sep`).

---

## 5. Input Loading, Backup/Versioning, and Recovery (`CrontabLoader`, `BackupStore`)

### `CrontabLoader`
Handles all three input modes (`MAX_CRONTAB_BYTES = 10 MiB`, `MAX_STDERR_BYTES = 64 KiB`, `TIMEOUT_SEC = 10`):
* **`_read_stdin(require_tty=True)`**: checks `isatty()` and attaches `/dev/tty` to fd `0` in TUI mode; reads raw stdin directly without requiring a TTY in `--json` / `--backup` modes.
* **`_read_system_crontab()`**: uses `subprocess.Popen` + `BoundedReader.read_bytes()` (enforcing the 10 MiB cap **before** full buffering), bounded `stderr` draining on a daemon thread, and `threading.Timer` timeout enforcement.
* **`read_system_crontab_optional()`**: non-exiting helper for `--diff` and `--restore` that treats `"no crontab for ..."` as an empty crontab (`""`), enabling **recovery even after an accidental `crontab -r`**.
* **`write_system_crontab(raw_text)`**: explicitly applies a crontab via `[crontab_bin, "-"]` (preferring `/usr/bin:/bin`, enforcing timeout and trailing newline).

### `BackupStore`
Native Git-free versioning (`DEFAULT_KEEP = 50`):
* **Hardened storage**: `$XDG_STATE_HOME/cronlens/backups/` (absolute only) or `~/.local/state/cronlens/backups/`, overridable via `--backup-dir` or `[backup] dir`.
* **Security controls**: `validate_id()` blocks path traversal (`..`, `/`, `\`), `.cron` and `.json` files are written atomically (`0600` in `0700` dir), and symlinks are rejected on both read and write.
* **Snapshots & integrity**: `create_snapshot()` deduplicates by `SHA-256` (unless `--force`) and enforces retention (`_prune`); `load_snapshot()` always recomputes `SHA-256` and rejects tampered or corrupted snapshots.
* **Diff & Restore**: `diff_texts()` uses `difflib.unified_diff`; `restore_snapshot()` verifies `SHA-256`, builds the diff, supports `--dry-run`, automatically creates a **pre-restore safety backup** of the live crontab, and applies via `CrontabLoader.write_system_crontab()`.

---

## 6. Schedule Engine and Parsing (`CronSchedule`, `CronParser`)

### `CronSchedule`
Pure-stdlib (`datetime` + `calendar`) schedule evaluator:
* **`parse_field()`**: supports `*`, ranges (`A-B`), steps (`*/N`, `A-B/N`, `N/step`), comma lists, month/weekday names (`JAN`–`DEC`, `SUN`–`SAT`, including `FRI-SUN`), and `0`/`7` Sunday aliases with strict ASCII digit and range validation.
* **`next_run()`**: jump-based search (month → day → hour → minute, `< 1 ms`) handling leap years (Feb 29), impossible dates (`Feb 31` → `None`), year rollovers, `@` macros, and Vixie cron OR semantics when both `DOM` and `DOW` are restricted.
* **`format_next_run()`** & **`describe()`**: produce timestamp + live countdown (`2026-12-28 05:30  (in 13h 35m)`) and human-readable summaries (`every 5m`, `Mon-Fri at 09:00`, `daily at 09:45, 21:45`).

### `CronParser`
* **Hardened linear-time regexes**: `REDIRECT_RE` and `CD_RE` exclude shell metacharacters (`;`, `&`, `|`, `` ` ``, `()`, `<>`) and `%` (Vixie cron newline/stdin delimiter); `ENV_VAR_RE` allows optional whitespace before `=` (`KEY = VALUE`).
* **`split_executable_and_options()`**: preserves original quoting in `Options`, supports quoted executable paths with spaces, and keeps unquoted shell chains (`&&`, `;`, `|`) intact under `Command`.
* **Comments, `--system`, and skipped lines**: `parse_entries(..., system_crontab=...)` attaches contiguous `#` comments above each job (ignoring decorative dividers `# =====` and detached headers) and parses `/etc/crontab`'s `USER` column; `parse_skipped_lines()` feeds the `skipped: N!` header badge.

---

## 7. Theme Management, ANSI Preview, and Curses Rendering (`ThemeManager`, `CursesRenderer`)

### `ThemeManager`
Owns the 18-entry `PALETTES` catalog (12 8-color + 6 256-color), honors `palette.sel_fg` in `build_theme()` (using black text on bright selection backgrounds: `Sunset`, `Retro Amber`, `Gruvbox`, `Pastel`, `Ice`, `High Contrast`), caches color pairs, and provides **`format_theme_list(active_theme, use_ansi)`** for `--list-themes` live ANSI color previews.

### `CursesRenderer`
* **`safe_addnstr`**: catches `UnicodeEncodeError` and falls back to ASCII `replace` instead of dropping lines on `LC_ALL=C` terminals.
* **`column_gap` & `compute_widths`**: automatically narrows column gaps from 2 spaces to 1 space on tight terminals and redistributes excess widths (`diff < 0`) so 7/8-column layouts (`--full-cron`, `--system`) never overflow.
* **7 centered modals** (showing `(first-last/total)` when scrollable, with mouse hit-testing):
  1. `draw_detail_modal`: 11+ fields (`Job #`, `Schedule`, `Summary`, `Next run`, `Expression`, optional `User`, `Directory`, `Command`, `Options`, `Environment`, `Redirect`, `Comment`, `Cron line`).
  2. `draw_env_modal`: crontab environment directives with `[!]` highlighting for sensitive variables.
  3. `draw_theme_modal`: interactive theme picker (`t`/`T`) with live preview and `Esc` revert.
  4. `draw_help_modal`: interactive cursor-navigable Help catalog (`?`/`h`, `HelpTopic` via `help_topics()`) with list view + scrollable detail & practical examples pane on `Enter`/`Space`.
  5. `draw_backup_modal`: snapshot history (`v`/`V`), colored unified diff (`Enter`/`d`), new snapshot (`n`), and double-confirmed guided recovery (`R` → `Y`).
  6. `draw_log_modal`: read-only audit log viewer (`l`/`L`, newest entries first, `r` to refresh).
  7. `draw_change_modal`: centered real-time notification popup triggered when the watched file or live `crontab -l` changes externally (`Enter`/`r` reloads live, `Esc`/`i` ignores).

---

## 8. TUI Controller (`CronLensApp`), JSON Export, and CLI (`main`)

`CronLensApp` pairs state-based key dispatch with two transparent caches (`_visible_entries()` keyed by `(filter_text, sort_idx)` and `_table_layout()` keyed by `(filter_text, sort_idx, full_cron, raw_mode, max_x)`) for smooth scrolling on large crontabs. It supports live state reload after TUI restore (`_reload_from_text`) and caps footer writes to `max_x - 1`.

`main()` coordinates:
* `argparse` with mutually exclusive inverse flag groups (`--raw`/`--clean`, `--full-cron`/`--compact`, `--ascii`/`--unicode`, `--no-color`/`--color`), `--sort`, `--list-themes`, `--json`, `--system`, `--backup`/`--list-backups`/`--diff`/`--restore`, and `-v`/`-V`/`--version`;
* precedence `defaults < config.ini < CLI flags`;
* direct exit for non-interactive commands (no TTY needed), or `ESCDELAY=25` + `SIGTERM`/`SIGHUP` handlers + `curses.wrapper(app.run)` for the TUI.

---

## 9. Practical Cookbook for Manual Customization

| Customization goal | Exact location in `cronlens.py` | What to change |
|---|---|---|
| Add or edit a color theme | `ThemeManager.PALETTES` | Duplicate a `ColorPalette(...)` entry adjusting `name`, `*_fg`, `sel_fg`/`sel_bg`, and `requires_256=True` for 256-color palettes. |
| Change default theme or backup settings | `config.ini` (`w`) or `AppConfig` | Update defaults in `AppConfig` (`theme`, `backup_dir`, `backup_keep`) or persist via `config.ini`. |
| Change default config or backup directories | `ConfigStore.default_paths()`, `BackupStore.default_dir()` | Update XDG base path components (`XDG_CONFIG_HOME` / `XDG_STATE_HOME`). |
| Strip additional shell profiles | `CronParser.PROFILE_RE` | Extend the regex (e.g. `(?:bash_profile|profile|kshrc)`). |
| Flag additional sensitive env vars | `CronParser.SENSITIVE_ENV_VARS` | Add uppercase variable names to the `frozenset`. |
| Customize human-readable schedule labels | `CronSchedule.describe()` | Add or adjust pattern branches in `describe()`. |
| Add or reorder detail modal fields | `CursesRenderer.draw_detail_modal()` | Edit the `fields` list of `(label, value, attr)` tuples. |
| Adjust timeouts, memory limits, or backup retention | `CrontabLoader.TIMEOUT_SEC`, `MAX_CRONTAB_BYTES`, `BackupStore.DEFAULT_KEEP` | Adjust the class constants. |
| Add or remap a keyboard shortcut | `CronLensApp._handle_main_key()` (plus modal handlers & `draw_help_modal()`) | Add an `elif key == "<key>":` branch and update the shortcut list in `draw_help_modal()`. |

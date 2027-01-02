# Changelog

All notable changes to **cronlens** (formerly `cron_pretty_curses`) are documented in this file.

## [v2.0.2] - 2027-01-02

### Reliability, Performance & Crash-Safety (SRE Production Review `SRE-01`–`SRE-08`)
- **Minute-Cached `Next Up` Queue (`SRE-01`)**: Cached `CronLensApp._compute_upcoming_runs()` per minute bucket `(Y, M, D, H, m)` and skipped it when no `timeline` panel is active, cutting steady-state frame time on 2,000-job crontabs from `253.2 ms` to `5.66 ms` (**45× faster / -97.8% CPU**).
- **Dead-PTY / SSH-Drop Spin-Loop Guard (`SRE-02`)**: Added fast-error detection around `_read_key()` in `run()` and `_render_too_small()` (`spin_fast_error_ms`, `spin_max_fast_errors`, `spin_sleep_sec` in `security.json`) so disconnected SSH/PTY sessions exit cleanly instead of pegging 100% CPU.
- **Smart Live-Clock Redraw (`SRE-03`)**: Restricted 1-second clock refreshes strictly to frames where `TimelineWidget` is actually rendered and no modal dialog is open.
- **Crash-Proof External Definitions (`SRE-04`)**: Added defensive `_safe_int`/`_safe_float` (`math.isfinite`), recursion depth caps (`max_json_depth = 16`) in `LayoutEngine` and `DefinitionRegistry._deep_merge()`, and `_safe_compile()` regex fallbacks in `CronParser` and `BackupStore` — eliminating startup crashes (`ValueError`, `RecursionError`, `re.error`) on malformed user JSON overrides.
- **Linear `O(N)` Large-Crontab Diff & TUI Diff Cap (`SRE-05`)**: Added `max_watcher_diff_lines = 4000` in `ExternalChangeWatcher` (switching from `O(N*M)` `difflib` to `O(N)` multiset diff preview — cutting 15k-line diff time from `1.92 s` to `5.90 ms`, **325× faster**) and `max_tui_diff_lines = 5000` in `BackupStore.diff_texts()`.
- **Reverse-Seek Audit Tail & Bounded Snapshot Listing (`SRE-06`)**: Upgraded `AuditLogger.read_entries(..., tail > 0)` to seek from EOF in `64 KiB` blocks (`O(tail)` I/O, cutting 5 MiB `tail=1` from `42.1 ms` / ~15 MiB RAM to `1.20 ms` / 64 KiB) and capped `BackupStore.list_snapshots()` at `max_list_snapshots = 2000`.
- **Production-Friendly Live Polling (`SRE-07`)**: Raised default `crontab_poll_interval_sec` from `3.0s` to `10.0s` (reducing `crontab -l` forks / PAM audit noise by 70%) with exponential backoff up to `60.0s` on consecutive errors.
- **Zero-Waste Render Loop (`SRE-08`)**: Cached `BorderGlyphs.for_mode()` by `(ascii_mode, cache_epoch)` (19× faster), cached `CronEntry.human_schedule`, and isolated `widget.render()` against `curses.error` on extreme terminal resizes.
- **Expanded Tests & Docs**: Added `test_v202_sre_cpu_crash_tail_backoff_and_spin_guard` (71 tests total) and updated `CODE_REVIEW.{md,it.md}`, `SECURITY_AUDIT.{md,it.md}`, `README.md`, and EN/IT man pages.

## [v2.0.1] - 2027-01-02

### Improved
- **Distinct Jobs/Hour 24h Timeline (`TimelineWidget`)**: Switched the 24-hour histogram from raw minute-execution counts to **distinct active jobs per hour** with a numeric **Y-axis scale (`peak` / `mid` / `0`)** and crisp bar spacing, while keeping total `runs/day` in the caption.
- **Chronological `Next Up` Queue**: Upgraded the nested right panel in `TimelineWidget` to display the next upcoming executions in chronological order (`in 3m  15:10 #3  check_endpoints.sh`, including script names for interpreters like `python3 collect_metrics.py`) with urgency highlighting and the `env / skipped / bk` health bar.
- **Externalized Timeline Labels**: Moved `timeline_jobs_caption` and `upcoming_box` into `cronlens/definitions/ui_strings.json`.

### Added
- **Automated PyPI Trusted Publishing (`.github/workflows/publish.yml`)**: Added least-privilege GitHub Actions workflow (`test` → `build` + `twine check` + wheel smoke-test → `publish-pypi` via OIDC with **PEP 740 Verified Provenance**).

### Fixed
- **Clean Packaging & Headless CI**: Added `cronlens.definitions` to `pyproject.toml` `packages` (removing setuptools warnings) and patched `test_rev13` for headless Linux CI runners.

## [v2.0.0] - 2027-01-02

### Added
- **btop-Inspired Multi-Panel Dashboard & Declarative Layout Presets (`--preset`, `p` / `P`)**:
  - Added 4 declarative layout presets in `cronlens/definitions/layouts.json`: **`btop`** (24h schedule load histogram + nested `Next Up` health sub-box + live job `inspector` + `env & audit` panel + `proc`-style `jobs` table with right-border scrollbar and hotkey border tabs), **`split`**, **`timeline`**, and **`classic`** (automatic narrow-terminal fallback).
  - Added `CronSchedule.hourly_hits()` for 24-hour schedule density visualization, live `HH:MM:SS` clock in the top panel border, and `[ui] preset` persistence in `config.ini` / `sample_config.ini`.
- **Zero Hard-Coding External Definitions (`DefinitionRegistry` & `cronlens/definitions/*.json`)**:
  - Externalized all security limits/patterns (`security.json`), 18 palettes + `btop` color roles (`themes.json`), layouts (`layouts.json`), keybindings (`keybindings.json`), 22 interactive help topics (`help_topics.json`), and Unicode/ASCII UI glyphs (`ui_strings.json`).
  - Added symlink-safe, memory-bounded (`512 KiB`, `O_NOFOLLOW | O_NONBLOCK`, `S_ISREG`) user override support under `$XDG_CONFIG_HOME/cronlens/definitions/` with defensive fallback on invalid JSON.

### Changed
- **Modular OOP Package & Design Patterns (`cronlens/`)**:
  - Refactored the codebase into cohesive zero-dependency Python 3.7+ packages (`cronlens/core`, `cronlens/services`, `cronlens/ui`, `cronlens/definitions`, `cronlens/cli.py`) using Registry/Repository, Composite, Strict-Whitelist Factory, Strategy, Command (`KeymapDispatcher`), Observer (`ExternalChangeWatcher`), and Facade patterns.
  - Preserved 100% backward compatibility via `cronlens/__init__.py` facade, `python3 -m cronlens`, and thin executable launcher `cronlens.py`.
- **Expanded Test Suite (`test_cronlens.py`)**: Added 5 new `test_v200_*` test cases covering `DefinitionRegistry` security/overrides, `LayoutEngine` composite presets & fallback, `btop` widget rendering & 24h histogram, `KeymapDispatcher`, 17-pair `btop` theme roles, and CLI module execution (69 total tests).

## [v1.10.0] - 2026-12-28

### Added
- **Real-Time External Change Detection & Centered Popup (`CursesRenderer.draw_change_modal`)**: While the TUI is open, `cronlens` silently watches the loaded crontab file (`os.stat` every `1.0s`) or live `crontab -l` (every `3.0s`) via zero-flicker `stdscr.timeout(500)` polling. Whenever the crontab is modified externally, a centered high-contrast popup immediately alerts the user with the timestamp, job count delta, and a color-coded diff preview — press `Enter`/`r`/`Space` to reload on the fly, or `Esc`/`i`/`q` to ignore that revision.
- **TUI Header Version Display**: Displays `cronlens v<version>` directly in the top-left header bar alongside the job count so users always know which version is running in production.
- **Original Job Order Column (`#`)**: Added `#` as the first table column (and `Job #` in Job Details) displaying each job's 1-based original position in `crontab -l`. When sorting by time (`s`) or directory, each job carries its original `#` number with it so its source position remains immediately clear.

## [v1.9.3] - 2026-12-28

### Fixed
- **Preserve `[audit]` & `[backup]` on One-Off CLI Flags (`REV-13`)**: Pressing `w` in the TUI after launching with one-off flags such as `--no-log`, `--log-file`, `--backup-dir`, or `--backup-keep` no longer overwrites the persisted `[audit]`/`[backup]` settings in `config.ini`.
- **Backup Modal Mouse-Wheel Confirmation Safety (`REV-14`)**: Scrolling the mouse wheel in the Backups modal now clears any pending `R` restore confirmation (`backup_confirm_restore_id`).
- **Strict CLI Flag Validation (`REV-15`)**: Negative values for `--backup-keep` or `--tail` and conflicting CLI action flags (`--log`, `--list-themes`, `--list-backups`, `--backup`, `--diff`, `--restore`) now fail fast with clear usage errors instead of silently mapping to `0` (unlimited) or ignoring flags.
- **Live Crontab Refresh for TUI Backup & Diff (`REV-16`)**: Quick backups (`S`, `v`→`n`) and diffs (`v`→`d`) refresh live `crontab -l` when viewing live production crontabs.
- **Defensive Guards & Metadata Validation (`REV-18`, `REV-19`)**: Removed production `assert` in mouse handling, capped live filter length (`256` chars), guarded `CronSchedule.next_run()` against `year > 9999` overflow, and validated 64-char hex `SHA-256` and non-negative integer counts in `BackupStore._parse_meta()`.

### Refactored & Tested
- **Cleaner Internal Structure (`REV-17`)**: Deduplicated `CrontabLoader._run_crontab_list()` and decomposed `main()` into dedicated `_cli_show_log`, `_cli_list_backups`, `_cli_backup`, `_cli_diff`, and `_cli_restore` helpers.
- **Expanded Cross-Platform Test Suite (`REV-20`)**: Added 7 new tests (`test_rev13`–`test_rev20`) reaching **62/62 passing tests** across POSIX and Windows, and documented `.audit.lock` in `cronlens(5)` man pages.

## [v1.9.2] - 2026-12-28

### Reliability & Hardening (SRE Production Safety)
- **NFS-Safe Audit Locking**: Switched `AuditLogger` locking to non-blocking `fcntl.flock(LOCK_EX | LOCK_NB)` with a bounded 0.5 s retry (20 × 25 ms) so NFS-mounted `$HOME` directories with stalled `lockd` never hang the terminal.
- **Bounded Subprocess Reaping**: Updated `CrontabLoader` `finally` blocks (`_read_system_crontab`, `read_system_crontab_optional`, `write_system_crontab`) to use `proc.wait(timeout=2.0)` so child processes stuck in kernel `D`-state cannot defeat the 10-second timeout.
- **Disk-Full (`ENOSPC`) Safety & Restore Safeguards**: Added automatic orphan `.cron`/`.json` cleanup when `BackupStore.create_snapshot()` fails mid-write, capped suffix allocation at `MAX_SUFFIX_ATTEMPTS = 1000`, shielded the target snapshot from pruning (`protect_ids`) during `restore_snapshot()` even when `keep = 1`, and added an explicit `WARNING: Target snapshot ... is EMPTY (0 jobs)` alert before restoring empty snapshots.
- **Hard CPU Bounds & Clean SSH Mouse Exit**: Added `MAX_FIELD_LEN = 256` in `CronSchedule.parse_field()`, `MAX_NEXT_RUN_ITERS = 5000` in `CronSchedule.next_run()`, and explicit `CronLensApp._disable_mouse()` (`curses.mousemask(0)`) in `run()`'s `finally` block for legacy SSH clients.

## [v1.9.1] - 2026-12-28

### Security & Hardening
- **Sanitized CLI Output (`SEC-09`)**: Stripped ANSI/CSI/OSC/BiDi control sequences from CLI `stdout` in `--diff`, `--restore` (including pre-confirmation previews), `--list-backups` metadata/paths, `--backup`, and `--log`.
- **Restore TOCTOU & Live Pre-Restore Hardening (`SEC-10`)**: Pinned the previewed snapshot `SHA-256` (`expected_sha256`), re-checked live `crontab -l` after interactive CLI confirmation (aborting if production crontab changed mid-prompt), and refreshed live `crontab -l` in TUI restore before saving the pre-restore safety backup.
- **Anti-INI-Injection (`SEC-11`)**: Sanitized `theme`, `backup_dir`, and `audit_log_file` in `ConfigStore._serialize()` to prevent newline-based INI key/section injection.
- **Hardened File Reads & Private Directories (`SEC-12`, `SEC-15`)**: Added `BoundedReader.read_regular_file()` (`O_RDONLY | O_NOFOLLOW | O_NONBLOCK` + `fstat` `S_ISREG`) for config, snapshot, and audit log reads, rejected FIFOs/sockets in `CrontabLoader._read_file()`, tightened owned `cronlens`/`backups` directories to `0o700`, added POSIX `fcntl.flock` locking around `AuditLogger` rotation/append, and fixed duplicate `session_end` entries on `curses.error`.
- **Expanded Sensitive Environment Detection (`SEC-13`)**: Added `HOME`, `CDPATH`, `IFS`, `LD_AUDIT`, `PYTHONSTARTUP`, `PERL5LIB`, `RUBYLIB`, `NODE_OPTIONS`, and `JAVA_TOOL_OPTIONS` to `CronParser.SENSITIVE_ENV_VARS`.
- **Hardened `write_system_crontab()` & Atomic Snapshot Reservation (`SEC-14`, `SEC-16`)**: Rejected NUL bytes (`\x00`) and oversized payloads, switched `write_system_crontab()` to bounded `Popen` + `Timer` + 64 KiB `stderr` draining, expanded preferred system paths to `/usr/bin:/bin:/usr/sbin:/sbin`, reserved snapshot IDs atomically with `O_CREAT | O_EXCL`, and flagged bare `@macro` lines without commands in `skipped_lines`.

## [v1.9.0] - 2026-12-27

### Added
- **Interactive Help Menu with Detail Sub-Window & Examples (`?` / `h`)**:
  - Upgraded the Help modal from a static shortcut list to a cursor-navigable interactive guide (`HelpTopic` catalog via `CursesRenderer.help_topics()`, 20 topics) supporting `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`, and mouse click/wheel navigation.
  - Pressing `Enter` or `Space` (or double-clicking / second-clicking a highlighted item) opens a dedicated scrollable detail sub-window showing an extended `Overview`, related `CLI / Config` options, and **2–3 practical numbered `Examples`** for every feature.
  - Pressing `Esc`, `Backspace`, or `q` (or clicking outside the frame) returns cleanly to the Help list preserving the selected topic and scroll offset, while `?` / `h` closes the entire Help modal.

## [v1.8.0] - 2026-12-27

### Added
- **TUI Mouse Support (`curses.mousemask` / `KEY_MOUSE`)**:
  - **Main table:** left-click selects a job row, double-click opens the Job Details modal, and mouse wheel scrolls up/down.
  - **Theme picker (`t` / `T`):** left-click selects and live-previews a palette, double-click (or second click on the highlighted entry) applies and closes, mouse wheel scrolls/previews, and clicking outside cancels and restores the previous theme.
  - **Backups modal (`v` / `V`) & all other modals:** left-click selects snapshots, double-click (or second click) opens colored diff view, mouse wheel scrolls content across all modals (`detail`, `env`, `help`, `backup`, `log`), and clicking outside closes/backs out cleanly.
- **Configurable Mouse Capture (`--no-mouse` / `--mouse` & `config.ini`)**: Added `mouse = true|false` under `[ui]` in `config.ini` and mutually exclusive `--no-mouse` / `--mouse` CLI flags so users can disable mouse capture when native terminal text selection is preferred.

## [v1.7.0] - 2026-12-27

### Added
- **Persistent User & Recovery Audit Logging (`AuditLogger`)**: Append-only, sanitized (`TextSanitizer.sanitize`, pipe-escaped against log injection) audit log written to `$XDG_STATE_HOME/cronlens/audit.log` (fallback `~/.local/state/cronlens/audit.log`, configurable via `--log-file` or `[audit]` in `config.ini`) with restrictive `0700`/`0600` permissions, `O_NOFOLLOW`/symlink rejection, and automatic size-based rotation (`5 MiB`, up to 3 rotated files).
- **Full Backup, Diff & Recovery Traceability**: Automatically records structured events (`ISO-8601 | user | pid | action | target | result | details`) for every CLI and TUI `backup`, `list_backups`, `diff`, `restore_dry_run`, `restore` (including cancelled confirmations, pre-restore backup IDs, and SHA-256), `export_json`, `save_config`, `session_start`/`session_end`, and optional verbose TUI toggles (`verbose = true`).
- **CLI & TUI Log Inspection**: Added `--log` / `--show-log [--tail N]` (also supports `--json`), `--log-file <PATH>`, `--no-log`, and the read-only scrollable **Audit Log modal (`l` / `L`)** in the TUI (newest first, with `r` live refresh and color-coded status).

## [v1.6.0] - 2026-12-27

### Added
- **Local Git-Free Crontab Backup & Versioning (`BackupStore`)**: Immutable, SHA-256 verified crontab snapshots stored under `$XDG_STATE_HOME/cronlens/backups/` (fallback `~/.local/state/cronlens/backups/`, configurable via `--backup-dir` or `[backup]` in `config.ini`) with restrictive `0700`/`0600` permissions, atomic writes (`fsync` + `os.replace`), symlink & path-traversal rejection, automatic SHA-256 deduplication, and configurable retention (`--backup-keep`, default `50`).
- **CLI Backup, Diff & Safe Recovery Commands**:
  - `--backup [-m|--message "..."] [--force]` to snapshot the active crontab without requiring Git or a TTY (supports `--json`).
  - `--list-backups` to inspect version history (supports `--json`).
  - `--diff <ID> [ID2]` to display unified diffs against live production or between two snapshots.
  - `--restore <ID> [--dry-run] [--yes]` to verify SHA-256 integrity, preview the unified diff, automatically create a **pre-restore safety backup**, require explicit confirmation (unless `--yes`), and safely restore via `crontab -` (including recovery after an accidental `crontab -r`).
- **TUI Backup & Guided Recovery (`S` and `v` / `V`)**: Press `S` for an instant snapshot or `v`/`V` to open the centered Backups & Versioning modal with snapshot history, colored unified diff view (`Enter`/`d`), new snapshot (`n`), and double-confirmed guided restore (`R` then `Y`) that reloads the live view automatically.

## [v1.5.0] - 2026-12-27

### Added
- **Human-Readable Schedule Summaries (`CronSchedule.describe`)**: Translates common cron expressions and `@` macros into concise descriptions (e.g. `*/15 * * * *` → `every 15m`, `00 09 * * 1-5` → `Mon-Fri at 09:00`, `45 09,21 * * *` → `daily at 09:45, 21:45`), displayed as `Summary` in the Job Details modal, exported as `schedule.human` in `--json`, and searchable via `/`.
- **Pure-Python Next-Run Calculation (`CronSchedule.next_run`)**: Zero-dependency `datetime`/`calendar` evaluator supporting ranges, steps, lists, named months/weekdays, `0`/`7` Sunday aliases, leap years (Feb 29), year rollovers, and Vixie cron DOM/DOW OR semantics; displayed as `Next run` with a live relative countdown (e.g. `2026-12-28 05:30  (in 13h 35m)`) in the Job Details modal and as ISO-8601 `schedule.next_run` in `--json`.
- **Edge-Case Unit Test Suite**: Added comprehensive `test_v150_*` tests covering leap years, impossible dates (`Feb 31`), month-end skips, year rollovers, `0`/`7` Sunday aliases, `FRI-SUN`, DOM/DOW OR semantics, macros, malformed schedules, modal output, and JSON export.

## [v1.4.0] - 2026-12-27

### Added
- **CLI Theme Listing with ANSI Preview (`--list-themes`)**: Prints all 18 built-in palettes (marking 8-color vs 256-color and the active theme) with a live ANSI color preview row and highlighted selection chip; automatically falls back to plain text when piped, under `--no-color`, or when `NO_COLOR` is set (or forces ANSI with `--color`).
- **Non-Interactive JSON Export (`--json`)**: Serializes parsed jobs, schedule fields, environment variables (with sensitivity flags), comments, and skipped malformed lines to structured JSON on `stdout` without requiring a TTY (also supports `stdin` pipes via `crontab -l | cronlens --json -`).
- **System Crontab Support (`--system`)**: Parses 6-field system crontabs (`/etc/crontab`, `/etc/cron.d/*`, including `@` macros with username), displaying a `USER` column in the table, a `User` field in the Job Details modal, `user` in JSON output, and username matching in `/` live filtering.
- **Complete Inverse CLI Flags (`REV-12`)**: Added `--clean`, `--compact`, `--unicode`, `--color`, and `--sort <original|time|directory|dir>` so every `config.ini` preference can be overridden in either direction from the command line.

## [v1.3.0] - 2026-12-27

### Added
- **Interactive Theme Picker Modal (`t` / `T`)**: Centered scrollable modal listing all available 8-color and 256-color palettes with live color preview as you navigate (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`), `Enter`/`Space` to apply, `b` to toggle B&W, and `Esc`/`q`/`t` to cancel and restore the previous theme.
- **Job Comments in Detail Modal & Filter**: Automatically captures contiguous `# comment` lines immediately preceding each cron job (ignoring decorative banners and detached headers), displays them in a new `Comment` field in the Job Details modal, and makes them searchable via interactive filtering (`/`).
- **Keyboard Shortcuts Help Modal (`?` / `h`)**: Centered scrollable reference modal displaying all keybindings for narrow terminals where the bottom help bar is truncated.
- **Skipped / Malformed Line Audit Badge**: Tracks non-empty, non-comment, non-env malformed lines (`< 6` fields) via `CronParser.parse_skipped_lines()` and surfaces a `skipped: N!` badge in the header bar (and in the empty-crontab CLI message).

## [v1.2.2] - 2026-12-27

### Security & Hardening
- **Truly Bounded `crontab -l` Reads (`REV-05`)**: Replaced `subprocess.run(..., capture_output=True)` with `subprocess.Popen` + `BoundedReader.read_bytes()`, bounded `stderr` draining (`64 KiB`), and `threading.Timer` timeout enforcement so the 10 MiB memory cap is enforced incrementally prior to full buffering.
- **Cron `%` Safety in `REDIRECT_RE` & `CD_RE` (`REV-10`)**: Excluded `%` from redirect and `cd` targets so unescaped cron newline/stdin payloads cannot be hidden from the cleaned view.

### Improved
- **Quote-Preserving & Chain-Aware Command Splitting (`REV-10`)**: Rewrote `CronParser.split_executable_and_options()` to preserve original quoting in the Job Details `Options` field, support quoted executable paths, and keep unquoted shell chains (`&&`, `;`, `|`) intact under `Command`.
- **Render-Loop Caching (`REV-11`)**: Cached filtered/sorted entries (`_visible_entries`) and computed table layout (`_table_layout`) across cursor movements for smooth navigation on large crontabs.
- **Expanded Unit Test Suite**: Added tests covering bounded `Popen` & timeout handling, `%`/quoting/chaining parser edge cases, render-loop caches, filter/pagination handlers, and malformed/missing `config.ini` paths.

## [v1.2.1] - 2026-12-27

### Added
- **CLI Version Flag (`-v` / `-V` / `--version`)**: Added `__version__` inside `cronlens.py` and `-v`, `-V`, `--version` flags to inspect the installed version directly in production environments (including standalone single-file installs) without requiring a TTY.
- **Italian Unix Manual Page (`man/it/cronlens.1`)**: Added a localized Italian section-1 man page installed to `share/man/it/man1/cronlens.1` (automatically selected under `LANG=it_IT.UTF-8` or `man -L it cronlens`).

## [v1.2.0] - 2026-12-27

### Added
- **Scrollable Detail & Environment Modals**: Added vertical scrolling with position indicators (`[first-last/total]`) to both the Job Details modal (`PgUp`/`PgDn`, `g`/`G`, auto-reset when switching jobs with `↑`/`↓`) and the Crontab Environment Variables modal (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`), ensuring long commands and bottom-listed sensitive variables (e.g. `LD_PRELOAD`) are always reachable.
- **Adaptive Narrow-Terminal Column Layout**: `CursesRenderer.compute_widths()` now automatically narrows inter-column spacing from 2 spaces to 1 space on narrow terminals and redistributes column widths proportionally without overflowing the viewport in 7-column (`--full-cron`) mode.
- **Project Documentation Organization**: Moved project documentation (`CHANGELOG.md`, `SECURITY_AUDIT.{md,it.md}`, code guides, `CODE_REVIEW.{md,it.md}`, and `ROADMAP.{md,it.md}`) under `docs/`.

### Fixed
- **ASCII / `LC_ALL=C` Terminal Rendering**: Added `ascii_mode` support to `TextSanitizer.truncate()` (`...`/`.` instead of `…`), replaced Unicode arrows (`↑↓`) with `Up/Dn` in ASCII footers, and added an ASCII `replace` fallback on `UnicodeEncodeError` in `CursesRenderer.safe_addnstr()` so footers and truncated cells never render blank under non-UTF-8 locales.
- **Environment Directive Whitespace (`KEY = VALUE`)**: Updated `CronParser.ENV_VAR_RE` to allow optional whitespace before `=`, matching Vixie cron / cronie syntax.
- **Selected-Row Contrast (`ColorPalette.sel_fg`)**: `ThemeManager.build_theme()` now honors `palette.sel_fg` and uses black foreground on bright selection backgrounds (`Sunset`, `Retro Amber`, `Gruvbox`, `Pastel`).
- **Config Save Path Display (`~`)**: Restricted home-directory `~` substitution in `ConfigStore.save()` to exact home prefix matches so sibling paths (e.g. `/home/user2/...`) are not corrupted.
- **Responsive `Esc` Key & Footer Safety**: Configured default `ESCDELAY=25` before `curses.wrapper()`, limited footer writes to `max_x - 1`, extended live filtering to include `cron_expression`, and added a `stderr` warning when `--theme` specifies an unknown palette.

## [v1.1.0] - 2026-12-22

### Added
- **INI Configuration File (`config.ini`)**: Added zero-dependency support (`configparser`) for persistent user preferences at `~/.config/cronlens/config.ini` (respecting `$XDG_CONFIG_HOME`, with fallback to `~/.cronlens.ini`).
- **Save Preferences Key (`w`)**: Press `w` inside the TUI to write the active theme, color mode, border style, table layout, raw/cleaned toggle, and sort order directly to `config.ini` with a footer confirmation message.
- **Crontab Environment Variables Modal (`e`)**: Extracts `KEY=VALUE` environment directives (`SHELL`, `PATH`, `MAILTO`, `LD_PRELOAD`, `BASH_ENV`, etc.), shows an `env: N` indicator in the header (`env: N!` when execution-sensitive variables are present), and opens a centered modal to inspect them.
- **New CLI Flags**:
  - `--config <path>` to load/save a custom INI configuration file.
  - `--theme <name>` to select the starting color theme from the command line.
- **Precedence Rule**: Settings follow `defaults < config.ini < CLI flags`.
- **Unix Manual Page (`man/cronlens.1`)**: Added a standard section-1 man page covering options, keybindings, configuration, environment variables, files, examples, and exit codes.
- **Automated Test Suite (`test_cronlens.py`)**: Added zero-dependency `unittest` regression and security tests.

### Changed
- **OOP Refactoring**: Reorganized `cronlens.py` from scattered module-level functions into cohesive single-responsibility classes (`TextSanitizer`, `BoundedReader`, `ConfigStore`, `CrontabLoader`, `CronParser`, `ThemeManager`, `CursesRenderer`, and `CronLensApp`, leaving `main()` as the sole top-level entry point) while preserving single-file, zero-dependency, Python 3.7+ compatibility.
- **English Localization**: Translated all code comments, docstrings, CLI `--help` descriptions, error/status messages, TUI labels, modals, palette names (`Classic`, `Ocean`, `Forest`, `Sunset`, `Retro Amber`, `Fire`, `Ice`, `Royal`, `Emerald`, `High Contrast`, `Pastel`), and `config.ini` option aliases to English.

### Security
- **Strict LF line splitting**: Split crontab inputs strictly on `\n` (matching `cron` behavior) instead of `str.splitlines()`, preventing non-LF separators (`\r`, `\v`, `\f`, Unicode line breaks) from splitting entries and hiding trailing commands.
- **Hardened command cleanup & ReDoS fix**: Rewrote `REDIRECT_RE` and `CD_RE` to run in linear time (`O(n)`) and exclude shell control/substitution metacharacters (`;`, `&`, `|`, `` ` ``, `()`, `<>`), preventing command hiding in the cleaned view and polynomial backtracking.
- **Extended terminal & `stderr` sanitization**: Stripped C0 controls (including `\n`), C1 controls (`\x80-\x9f`), Unicode BiDi override characters, and zero-width characters in both `curses` rendering and `stderr` output.
- **Hardened config persistence**: Enforced absolute-path validation on `XDG_CONFIG_HOME`, rejected symlink targets on save, applied restrictive permissions (`0700` directory / `0600` file), and switched `save_config()` to atomic temp-file writes (`fsync` + `os.replace`).
- **Bounded input reads**: Enforced safe memory limits (`10 MiB` for crontab input via file, `stdin`, or `crontab -l`; `1 MiB` for `config.ini`) to prevent OOM hangs on oversized inputs or special devices (e.g. `/dev/zero`).
- **Safe numeric schedule parsing**: Validated ASCII digits, length, and valid cron ranges (`0–23` / `0–59`) before `int()` conversion to avoid unhandled `ValueError` crashes on non-ASCII Unicode digits or oversized numeric tokens.
- **Trusted `crontab` binary lookup**: Preferred standard system paths (`/usr/bin:/bin`) before falling back to user `PATH`.

## [cronlens] - 2026-12-20

### Changed
- Renamed project from `cron_pretty_curses` to **`cronlens`** (`cronlens.py`) and updated TUI title bar and CLI help.
- Added **GNU General Public License v3.0 (GPL-3.0)** (`LICENSE` and `SPDX-License-Identifier: GPL-3.0-or-later` header) with author attribution (**Carmelo Gargano / melo70**).
- Moved version history notes out of the `cronlens.py` header into this `CHANGELOG.md`.
- Added English `README.md` documentation and `demo.tape` for VHS terminal GIF generation.

## [v11]

### Added
- Full screen redraw (`Ctrl+L` or `F5`) across table, detail modal, and filter mode: forces `clearok(True)`, `clear()`, terminal geometry refresh, and color-pair reinitialization (ideal for SecureCRT/SSH after switching profiles or color modes).

## [v9] - Production Hardening

### Added
- 10-second timeout on `crontab -l` with `TimeoutExpired` handling to prevent hangs on PAM/NIS stalls.
- Clean handling of `SIGTERM` and `SIGHUP` (in addition to `SIGINT`) with guaranteed terminal restoration.
- Early TTY and `/dev/tty` verification before reading from `stdin` (`-`).
- Robust terminal resize handling (`KEY_RESIZE` with `clearok(True)`) and UTF-8 character support in interactive filtering (`/`).
- `COLOR_PAIRS >= 10` check and color-pair updates triggered only when the theme or color mode changes.

## [v8]

### Fixed
- Extended compatibility to **Python 3.7+ / 3.8 / 3.9** by adding `from __future__ import annotations` to prevent `TypeError` on `str | None` and `int | None` type hints (e.g., on Python 3.9.25).

## [v7]

### Improved
- Guaranteed automatic contrast on the highlighted row: white text on any non-white colored background, and black text when the highlighted background is white.

## [v6]

### Added
- `b` key (Black & White mode): instantly toggles colors ON/OFF while preserving the selected theme.
- `c` / `C` keys: cycle forward and backward through a catalog of curated 8-color and 256-color palettes (when supported by the terminal), available both in the main table and inside the detail modal.
- Active theme name displayed in the header bar (e.g., `[tema: Classico]` or `[tema: B/N]`).

# Improvement Roadmap — cronlens

*Language: **English** · [Italiano](./ROADMAP.it.md)*

**Last updated:** 2027-01-02  
**Baseline version:** `v2.0.2`  
**Related documents:** [Code Review (`CODE_REVIEW.md`)](./CODE_REVIEW.md) · [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md) · [Code Guide (`code-guide-cronlens.md`)](./code-guide-cronlens.md)

This document tracks the incremental plan of bugfixes, hardening, and new features for `cronlens`, preserving the project's core constraints (*zero-dependency*, *read-only* by default, security-first, Python 3.7+).

---

## Progress Overview

| Item | Target Version | Title | References | Status |
| --- | --- | --- | --- | --- |
| **1** | `v1.2.0` | Priority Code Review fixes (ASCII/`LC_ALL=C`, env, themes, UX) | `REV-01`, `REV-03`, `REV-04`, `REV-07`, `REV-08`, `REV-09`, `REV-12` (partial) | **Completed** |
| **2** | `v1.2.0` | Scrollable modals & narrow-terminal layout | `REV-02`, `REV-06` | **Completed** |
| **3** | `v1.2.2` | Hardening, parser refinements & performance | `REV-05`, `REV-10`, `REV-11` | **Completed** |
| **4** | `v1.3.0` | New TUI features (job comments, theme picker, Help `?`, skipped-line badge) | TUI enhancement | **Completed** |
| **5** | `v1.4.0` *(partial `v1.2.1`)* | New CLI features (`--version`, `--list-themes`, `--json`, `--system`, inverse flags) | `REV-12` (remaining) + CLI enhancement | **Completed** |
| **6** | `v1.5.0` | Human-readable schedule & next-run calculation (`Next run`) | Domain enhancement | **Completed** |
| **7** | `v1.6.0` | Local backup, Git-free versioning & recovery of production jobs (CLI + TUI) | Production / Disaster Recovery | **Completed** |
| **8** | `v1.7.0` | User activity, backup & recovery audit logging (CLI + TUI) | Audit / Traceability | **Completed** |
| **9** | `v1.8.0` | TUI mouse support (left-click selection, theme picker & scroll) | TUI usability | **Completed** |
| **10** | `v1.9.0` | Interactive Help menu with detail view & practical examples | Usability / In-app docs | **Completed** |
| **11** | `v1.10.0` | Real-time external crontab/file change watcher & notification modal | Live Monitoring | **Completed** |
| **12** | `v2.0.0` | Modular OOP architecture, `btop`-inspired multi-panel dashboard & JSON definitions | Architecture / UI | **Completed** |
| **13** | `v2.0.1` | Theme zebra rows, `btop` modal dividers, 24h job histogram + `Next Up` queue, PyPI OIDC | UX / Visual / Release | **Completed** |
| **14** | `v2.0.2` | Production SRE hardening (`SRE-01`–`SRE-08`: 45× faster frames, spin guard, O(N) diff, 64 KiB audit tail) | Production SRE / Perf | **Completed** |

> **Versioning policy ([SemVer](https://semver.org/)):** `PATCH` (`1.2.x`) for bugfixes, hardening, performance, and minor operational additions (`v1.2.1`: `-v`/`--version` and Italian man page); `MINOR` (`1.x.0`) for each new block of backwards-compatible features. *(Items 7 and 8 are tightly coupled: audit logging may be implemented ahead of or shipped alongside backup/recovery.)*

---

## Item 1 — Priority Code Review Fixes (`v1.2.0`) ✅ *(Completed)*

High-impact, low-risk fixes from [CODE_REVIEW.md](./CODE_REVIEW.md):

- [x] **`REV-01` — Full ASCII / `LC_ALL=C` rendering fix:**
  - Added `ascii_mode: bool = False` to `TextSanitizer.truncate()` (uses `"..."` / `"."` instead of `"…"`) and propagated it through `format_row`, `draw_colored_row`, modals, and footers.
  - Replaced `↑↓` with `Up/Dn` in footers when `ascii_mode=True`.
  - Handled `UnicodeEncodeError` in `CursesRenderer.safe_addnstr()` with an ASCII `replace` fallback instead of silently dropping the line.
- [x] **`REV-03` — Whitespace around `=` in environment directives:**
  - Updated `CronParser.ENV_VAR_RE` to `^[A-Za-z_][A-Za-z0-9_]*\s*=` so valid assignments like `PATH = /usr/bin` and `LD_PRELOAD = ...` are detected.
- [x] **`REV-04` — Honor `ColorPalette.sel_fg`:**
  - `ThemeManager.build_theme()` now honors `palette.sel_fg` (while keeping the `COLOR_BLACK` guard for `WHITE_BACKGROUNDS`).
  - Set `sel_fg=curses.COLOR_BLACK` on bright selection backgrounds (`Sunset`, `Retro Amber`, `Gruvbox`, `Pastel`).
- [x] **`REV-07` — Exact `~` home-prefix replacement:**
  - In `ConfigStore.save()`, `$HOME` is replaced with `~` only on exact path match (`cfg_path == home` or `cfg_path.startswith(home + os.sep)`).
- [x] **`REV-08` — Responsive `Esc` key:**
  - Set `os.environ.setdefault("ESCDELAY", "25")` before `curses.wrapper(app.run)`.
- [x] **`REV-09` — Live filter includes `cron_expression`:**
  - Extended `CronEntry.matches_filter()` so queries such as `"30 05"` match in `5-fields` view as well.
- [x] **`REV-12` (partial) — Safe footer width & unknown `--theme` warning:**
  - Capped footer drawing to `max_x - 1` to avoid triggering bottom-right cell scroll exceptions.
  - Added a sanitized `stderr` warning when `--theme` receives an unknown theme name.
- [x] **Tests & documentation:**
  - Added 5 unit tests in `test_cronlens.py` (`test_rev01`, `test_rev03`, `test_rev04`, `test_rev07`, `test_rev09`).
  - Updated finding statuses in `docs/CODE_REVIEW.md` and `docs/CODE_REVIEW.it.md`.

---

## Item 2 — Scrollable Modals & Narrow-Terminal Layout (`v1.2.0`) ✅ *(Completed)*

- [x] **`REV-02` — Vertical modal scrolling with position indicator:**
  - **Environment modal (`e`):** scroll with `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G` and title position indicator (`[first-last/total]`) so sensitive variables at the bottom (e.g. `LD_PRELOAD`) are always reachable.
  - **Detail modal (`Enter`/`Space`):** scroll vertically with `PgUp`/`PgDn` and `g`/`G` (keeping `↑`/`↓` and `j`/`k` for job switching and resetting scroll on job change) to inspect long commands and `Cron line` entries.
- [x] **`REV-06` — Clean `5-fields` column layout on narrow terminals:**
  - Added `CursesRenderer.column_gap()` (1 space on narrow terminals, 2 spaces normally) and width excess redistribution in `compute_widths()` when `diff < 0` to eliminate overflow in 7-column mode (24–40 columns).
- [x] **Unit tests:** added `test_rev02_scrollable_modals_and_key_navigation` and `test_rev06_compute_widths_narrow_terminal_no_overflow` in `test_cronlens.py`.

---

## Item 3 — Hardening, Parser Refinements & Performance (`v1.2.2`) ✅ *(Completed)*

- [x] **`REV-05` — Truly bounded `crontab -l` reads:**
  - Replaced `subprocess.run(..., capture_output=True)` with `subprocess.Popen` + `BoundedReader.read_bytes()`, bounded `stderr` draining (`64 KiB`), and `threading.Timer` timeout enforcement (`proc.kill()` + `proc.wait()`), enforcing the 10 MiB cap prior to memory allocation.
- [x] **`REV-10` — `CronParser` refinements:**
  - Excluded `%` from `REDIRECT_RE` and `CD_RE` (special newline/stdin delimiter in Vixie cron).
  - Rewrote `split_executable_and_options()` to preserve original quoting in the detail modal's `Options` field, support quoted executable paths, and keep chained commands (`&&`, `;`, `|`) intact.
- [x] **`REV-11` — Render-loop caching:**
  - Cached `_visible_entries()` by `(filter_text, sort_idx)` and `_table_layout()` by `(filter_text, sort_idx, full_cron, raw_mode, max_x)` for smooth scrolling on very large crontabs.
- [x] **Expanded test coverage:** added `test_rev05_read_system_crontab_bounded_and_timeout`, `test_rev10_parser_percent_quotes_and_chained_commands`, `test_rev11_render_loop_caches`, and `test_controller_filter_pagination_and_config_errors` in `test_cronlens.py`.

---

## Item 4 — New TUI Features (`v1.3.0`) ✅ *(Completed)*

- [x] **On-screen theme list / picker (`t` / `T`):**
  - Added `CursesRenderer.draw_theme_modal()` listing all available palettes (`8-color` / `256-color`, `*` marker on active theme) with live preview on navigation (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`), `b` for B&W toggle, `Enter`/`Space` to apply, and `Esc`/`q`/`t` to cancel and restore the previous theme.
- [x] **Associated job comments:**
  - `CronParser.parse_entries()` captures contiguous `# comment` lines immediately preceding each job (ignoring decorative dividers and detached headers), surfacing them in `CronEntry.comment`, the detail modal `Comment` field, and live `/` filtering.
- [x] **Help overlay modal (`?` / `h`):**
  - Added scrollable `CursesRenderer.draw_help_modal()` displaying all keyboard shortcuts cleanly.
- [x] **Skipped / malformed line indicator:**
  - Added `CronParser.parse_skipped_lines()` and a `skipped: N!` header badge (plus CLI notice if no valid jobs exist) for full audit transparency.
- [x] **Unit tests:** added `test_v130_job_comments_parsing_filter_and_detail_modal`, `test_v130_skipped_malformed_lines_and_header_badge`, `test_v130_theme_picker_modal_preview_apply_and_cancel`, and `test_v130_help_modal_rendering_and_scrolling` in `test_cronlens.py`.

---

## Item 5 — New CLI Features & System Crontabs (`v1.4.0`) ✅ *(Completed)*

- [x] **`-v` / `-V` / `--version`** *(released in `v1.2.1`)*:
  - Prints `cronlens <__version__>` directly from the CLI (including standalone single-file deployments without a TTY), verified in sync with `pyproject.toml`.
- [x] **`--list-themes` (CLI on-screen list with color preview):**
  - Added `ThemeManager.format_theme_list()` listing all 18 themes (`8-color` / `256-color`, `*` active marker) with a **live ANSI color preview** row and highlighted `SELECTED` chip, automatically falling back to plain text when piped, with `--no-color`, or when `NO_COLOR` is set.
- [x] **Inverse CLI flags (completing `REV-12`):**
  - Added `--compact`, `--clean`, `--color`, `--unicode` (in mutually exclusive groups) and `--sort <original|time|directory|dir>` to override any `config.ini` preference in either direction.
- [x] **Non-interactive export (`--json`):**
  - Added `format_json_export()` and `CronEntry.to_dict()` outputting jobs, schedules, environment variables, comments, and skipped lines as JSON without requiring a TTY (including `crontab -l | cronlens --json -`).
- [x] **System crontab support (`--system`):**
  - Extended `CronParser`, `CronEntry`, `Theme`, `CursesRenderer`, and `CronLensApp` for 6-field system crontabs (`/etc/crontab`, `/etc/cron.d/*`) with a `USER` column, `User` detail field, JSON export, and `/` filtering by username.
- [x] **Tests & documentation:** added 4 `test_v140_*` unit tests in `test_cronlens.py` and updated `README.md`, `man/cronlens.1`, `man/it/cronlens.1`, `docs/CHANGELOG.md`, and `docs/CODE_REVIEW.{md,it.md}`.

---

## Item 6 — Human-Readable Schedule & Next Run (`v1.5.0`) ✅ *(Completed)*

- [x] **Readable schedule summaries (`CronSchedule.describe`):**
  - Decodes common cron patterns and `@` macros into concise labels without external dependencies (e.g. `*/15 * * * *` → `every 15m`, `00 09 * * 1-5` → `Mon-Fri at 09:00`, `45 09,21 * * *` → `daily at 09:45, 21:45`), displayed as `Summary` in the detail modal, exported as `schedule.human` in `--json`, and searchable via `/`.
- [x] **Next-run computation (`CronSchedule.next_run` / `format_next_run`):**
  - Pure-Python (`datetime`/`calendar`) jump-based evaluator for 5-field expressions and `@` macros (ranges, steps, lists, named months/weekdays, `0`/`7` Sunday aliases, `FRI-SUN`, Vixie cron DOM/DOW OR semantics), shown as `Next run` with a live countdown in the detail modal and ISO-8601 `schedule.next_run` in `--json`.
- [x] **Unit tests:** added `test_v150_human_schedule_descriptions_and_filter`, `test_v150_next_run_edge_cases`, and `test_v150_next_run_formatting_detail_modal_and_json` (leap years Feb 29, impossible dates, month-end skips, year rollovers, `0`/`7`, steps/lists, DOM/DOW OR).

---

## Item 7 — Local Backup, Git-Free Versioning & Recovery of Production Jobs (`v1.6.0`) ✅ *(Completed)*

Native, zero-dependency versioning (Python stdlib only: `hashlib`, `difflib`, `datetime`, atomic writes) designed for production servers where `git` is unavailable or restricted. `cronlens` stays **strictly read-only by default**: recovery writes to `crontab` only on explicit user opt-in.

- [x] **Immutable, hardened snapshot store (`BackupStore`):**
  - Stores snapshots under `$XDG_STATE_HOME/cronlens/backups/` (fallback `~/.local/state/cronlens/backups/`, configurable via `--backup-dir` or `[backup]` in `config.ini`) with `0700`/`0600` permissions, atomic writes (`fsync` + `os.replace`), symlink rejection, and path-traversal validation.
  - Each snapshot saves `<id>.cron` + `<id>.json` (ISO-8601 timestamp, ID, `SHA-256`, user, source, job/env counts, optional `-m`/`--message`), with automatic deduplication (override via `--force`), `SHA-256` integrity checks on load, and configurable retention (`--backup-keep`, default `50`).
- [x] **Command-line operations (CLI):**
  - `--backup [-m "..."] [--force]` (supports `--json`), `--list-backups` (supports `--json`), `--diff <id1> [id2]`, and `--restore <id> [--dry-run] [--yes]` with `SHA-256` verification, diff preview, explicit confirmation, automatic **pre-restore safety backup**, and recovery support even after `crontab -r`.
- [x] **TUI integration:**
  - `S` for instant snapshots from the main table and `v` / `V` for the *Backups & Versioning* modal (`n` new snapshot, `Enter`/`d` colored diff against production, `R` + `Y` double confirmation for guided recovery with live reload).
- [x] **Unit & security tests:** added 4 `test_v160_*` tests in `test_cronlens.py` covering creation, deduplication, retention, `SHA-256` tamper detection, path traversal, symlinks, `--dry-run`, pre-restore safety backup, CLI flows, and TUI modal.

---

## Item 8 — User Activity, Backup & Recovery Audit Logging (`v1.7.0`) ✅ *(Completed)*

Persistent, verifiable audit trail of all user operations, with primary focus on backup, versioning, and recovery events.

- [x] **Audit logging engine (`AuditLogger`):**
  - Append-only sanitized log (anti-log-injection via `TextSanitizer.sanitize` + `|` escaping) under `$XDG_STATE_HOME/cronlens/audit.log` (fallback `~/.local/state/cronlens/audit.log`, overridable via `--log-file` or `[audit]` in `config.ini`), `0700`/`0600` permissions, `O_NOFOLLOW`/symlink rejection, and automatic size-based rotation (`5 MiB`, up to 3 rotated files).
  - Structured format `ISO-8601 | user | pid | action | target | result | details`, parseable via `AuditLogger.parse_entry()` and standard Unix tools (`grep`, `awk`).
- [x] **Tracked events:**
  - `session_start`/`session_end`, `export_json`, `save_config` (`w`), optional verbose TUI toggles (`verbose = true`), and full traceability for `backup`, `list_backups`, `diff`, `restore_dry_run`, and `restore` (including cancelled confirmations, `pre_backup` IDs, `SHA-256`, and errors).
- [x] **CLI & TUI inspection:**
  - CLI: `--log` / `--show-log [--tail N]` (supports `--json`), `--log-file <PATH>`, and `--no-log`.
  - TUI: read-only scrollable Audit Log modal (`l` / `L`, `CursesRenderer.draw_log_modal()`, newest entries first, `r` to refresh).
- [x] **Unit tests:** added `test_v170_audit_logger_format_sanitization_symlink_and_rotation`, `test_v170_cli_audit_trail_for_backup_diff_restore_and_show_log`, and `test_v170_tui_audit_modal_and_config_roundtrip` in `test_cronlens.py`.

---

## Item 9 — TUI Mouse Support (`v1.8.0`) ✅ *(Completed)*

Native mouse pointing support via `curses.mousemask` / `curses.KEY_MOUSE` (zero dependencies, graceful fallback on terminals without mouse reporting).

- [x] **Safe, configurable activation:**
  - Automatic `curses.mousemask(...)` + `mouseinterval(200)` setup in `CronLensApp._init_mouse()` (safely catching `curses.error` on legacy terminals).
  - Added `mouse = true|false` under `[ui]` in `config.ini` and mutually exclusive `--no-mouse` / `--mouse` CLI flags when native terminal text selection is preferred.
- [x] **Theme picker (`t` / `T`) & Backups modal (`v` / `V`):**
  - Left-click on a theme selects and live-previews immediately; double-click (or second click on the highlighted item) confirms and closes; mouse wheel scrolls/previews; clicking outside cancels and restores the previous theme.
  - In Backups modal: left-click selects a snapshot, double-click (or second click) opens colored diff view, clicking outside returns to the list or closes.
- [x] **Main table & modals:**
  - Left-click on a job row moves selection; double-click opens Job Details; mouse wheel scrolls the table and all modals (`detail`, `env`, `help`, `backup`, `log`); clicking outside closes open modals.
- [x] **Unit tests:** added `test_v180_mouse_main_table_click_double_click_and_wheel`, `test_v180_mouse_theme_picker_click_preview_apply_and_cancel`, and `test_v180_mouse_backup_modal_and_config_cli_flags` in `test_cronlens.py`.

---

## Item 10 — Interactive Help Menu with Detail View & Examples (`v1.9.0`) ✅ *(Completed)*

Upgrades the Help modal (`?` / `h`) from a static reference list into an interactive in-app guide usable directly on production servers without leaving the TUI.

- [x] **Cursor-navigable Help list (`HelpTopic` / `CursesRenderer.help_topics()`):**
  - Structured catalog of 20 Help topics navigable inside the Help modal (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`, plus left-click, double-click/second-click, and mouse wheel) with active-row highlighting and clear footer guidance (`Enter: details & examples  Esc/?/h/q: close`).
- [x] **Descriptive detail sub-window with practical examples (`Enter` / `Space`):**
  - Pressing `Enter` or `Space` (or double-clicking / second-clicking with the mouse) on any Help entry opens a dedicated scrollable detail pane containing:
    - `Overview:` (extended feature explanation), `CLI / Config:` (related shortcuts, CLI flags, `config.ini` keys, and man pages);
    - `Examples:` with **2–3 practical numbered examples** for every topic.
  - `Esc`, `Backspace`, `q` (or clicking outside) return to the Help list preserving the selected topic and scroll position, while `?`/`h` closes the entire Help modal.
- [x] **Unit tests:** updated `test_v130_help_modal_rendering_and_scrolling` and added `test_v190_interactive_help_topics_detail_and_mouse` in `test_cronlens.py` covering catalog completeness, cursor navigation, list ↔ detail transitions, detail scrolling, keyboard, and mouse interactions.

---

## Item 11 — Real-Time External Change Watcher (`v1.10.0`) ✅ *(Completed)*

- [x] **Non-blocking change detection (`ExternalChangeWatcher`):** polls watched files via `stat` and live `crontab -l` snapshots, triggering a centered notification modal (`Enter`/`r` reloads live, `Esc`/`i` ignores) with `--no-watch`/`--watch` CLI flags and `watch = true|false` in `config.ini`.

---

## Item 12 — Modular OOP Package, `btop` Multi-Panel UI & Zero Hard-Coding (`v2.0.0`) ✅ *(Completed)*

- [x] **Modular OOP refactor (`cronlens/`):** split monolith into `core/`, `services/`, `ui/`, `definitions/`, `cli.py`, and thin `cronlens.py` launcher while preserving full `cronlens/__init__.py` backward compatibility and zero external dependencies.
- [x] **Declarative JSON definitions (`DefinitionRegistry`):** moved palettes, layouts, keymaps, help topics, UI strings, and security constants into `cronlens/definitions/*.json` with hardened user override loading (`O_NOFOLLOW`, UID/mode checks, 1 MiB cap).
- [x] **`btop`-inspired dashboard (`LayoutEngine` + `PanelWidget`s):** 4 responsive presets (`classic`, `btop`, `compact`, `monitor`, cycled with `p`), rounded/ASCII box decorators, and dedicated Header, Jobs, Timeline, Inspector, Environment, Backups, and Audit panels.

---

## Item 13 — Visual Refinements, 24h Histogram + `Next Up` & PyPI Trusted Publishing (`v2.0.1`) ✅ *(Completed)*

- [x] **UI polish:** theme-aware alternating zebra rows in the Jobs table, `btop`-style `│` vertical dividers and structured header (with italic empty-comment tip) plus `↑`/`↓` row cursor navigation in Job Details and Help modals.
- [x] **Upgraded Timeline widget:** 24-hour distinct jobs/hour histogram with numeric Y-axis paired with a chronological `Next Up` upcoming-jobs queue.
- [x] **Trusted PyPI Publishing:** added `.github/workflows/publish.yml` (OIDC + PEP 740 `Verified` provenance) and packaged `cronlens/definitions/*.json`.

---

## Item 14 — Production SRE Hardening (`v2.0.2`) ✅ *(Completed)*

- [x] **CPU, crash-safety & I/O hardening (`SRE-01`–`SRE-08`):** minute-bucketed upcoming-runs cache (**45× faster** steady frame on 2,000 jobs), dead-PTY / dropped-SSH spin-loop watchdog, conditional 1s clock redraws, crash-proof user JSON parsing (`MAX_MERGE_DEPTH`/`MAX_TREE_DEPTH`/`_safe_compile`), `O(N)` watcher diff (**325× faster**) & bounded TUI diff, reverse-seek `64 KiB` audit log tail (**35× faster**) & 2,000-snapshot cap, `10s`/`60s` backoff `crontab -l` polling, and cached `BorderGlyphs` / `human_schedule` with guarded widget rendering.
- [x] **Externalized SRE thresholds & regression test:** all 9 new SRE thresholds stored in `cronlens/definitions/security.json` and covered by `test_v202_sre_cpu_crash_tail_backoff_and_spin_guard`.

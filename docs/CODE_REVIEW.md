# Code Review — cronlens

*Language: **English** · [Italiano](./CODE_REVIEW.it.md)*

**Review dates:** 2026-12-26 (Cycle 1: `REV-01`–`REV-12`) · 2026-12-28 (Cycle 2: `REV-13`–`REV-20`, `v1.9.3`) · 2027-01-02 (Cycle 3: SRE Production & CPU/Crash Review `SRE-01`–`SRE-08`, `v2.0.1` → resolved in `v2.0.2`)  
**Target:** `cronlens/` package (`v2.0.2`), `test_cronlens.py`, `pyproject.toml`, `man/`  
**Scope:** Full static review (architecture, reliability, residual security, UX, and test coverage)  
**Related documents:** [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md) · [Code Guide (`code-guide-cronlens.md`)](./code-guide-cronlens.md)

---

## 1. Executive Summary

`cronlens` has a clean, well-structured codebase: a single-file, zero-dependency Python 3.7+ script (`from __future__ import annotations`) organized into cohesive single-responsibility classes (`TextSanitizer`, `BoundedReader`, `ConfigStore`, `CrontabLoader`, `CronParser`, `ThemeManager`, `CursesRenderer`, `CronLensApp`).

The security hardening already completed in the prior audit (`SEC-01`–`SEC-08`) effectively addresses the major attack surfaces (no `shell=True`/`eval`, strict LF splitting, linear anti-ReDoS regexes, C0/C1/BiDi sanitization, atomic `config.ini` persistence with symlink checks and `0700`/`0600` permissions, and clean `SIGINT`/`SIGTERM`/`SIGHUP` handling).

This review identifies **1 High-priority bug**, **2 Medium-priority issues**, **3 Low-priority issues**, and **6 Minor improvements** (UX, parsing, performance, and test coverage), all addressable while preserving the zero-dependency and Python 3.7+ constraints.

---

## 2. Summary Table

| ID | Title | Priority | Category | Area (`cronlens.py`) | Status |
| --- | --- | --- | --- | --- | --- |
| REV-01 | Residual Unicode characters in ASCII mode / `LC_ALL=C` locale (blank UI lines) | **High** | Bug / Compatibility | `TextSanitizer.truncate`, `safe_addnstr`, footers | Resolved |
| REV-02 | Non-scrollable modals with silent truncation (audit blind spot) | **Medium** | Audit / UX | `draw_detail_modal`, `draw_env_modal` | Resolved |
| REV-03 | `ENV_VAR_RE` misses whitespace around `=` (`KEY = VALUE`) | **Medium** | Parsing / Audit | `CronParser.ENV_VAR_RE` | Resolved |
| REV-04 | Dead field `ColorPalette.sel_fg` ignored in `ThemeManager.build_theme` | **Low** | Bug / Code Quality | `ColorPalette`, `ThemeManager.build_theme` | Resolved |
| REV-05 | `crontab -l` memory cap checked after full stdout buffering | **Low** | Hardening / Memory | `CrontabLoader._read_system_crontab` | Resolved |
| REV-06 | Column width overflow in `5-fields` view on narrow terminals | **Low** | Layout / UX | `CursesRenderer.compute_widths` | Resolved |
| REV-07 | Inexact `~` prefix substitution in config save confirmation | **Info** | Minor Bug | `ConfigStore.save` | Resolved |
| REV-08 | `Esc` key latency in `curses` (`ESCDELAY` not configured) | **Info** | UX | `main` / `CronLensApp.run` | Resolved |
| REV-09 | Live filter does not search `cron_expression` in `5-fields` view | **Info** | UX | `CronEntry.matches_filter` | Resolved |
| REV-10 | Known parser limitations (`shlex`, cron `%`, `.bash_profile`, `/etc/crontab`) | **Info** | Parsing | `CronParser` | Resolved |
| REV-11 | Full filter/sort/width recomputation on every keypress | **Info** | Performance | `CronLensApp.run`, `_visible_entries` | Resolved |
| REV-12 | Asymmetric CLI flags, silent `--theme` fallback, and bottom-right cell write | **Info** | CLI / Rendering | `main`, `_render_footer` | Resolved |
| REV-13 | One-off CLI flags (`--no-log`, `--backup-dir`) + `w` save overwrote `[audit]`/`[backup]` in `config.ini` | **High** | Bug | `_save_preferences`, `CronLensApp.__init__` | Resolved (`v1.9.3`) |
| REV-14 | Mouse wheel in Backups modal moved cursor without clearing `backup_confirm_restore_id` | **Medium** | UX / Safety Bug | `_handle_mouse_event` | Resolved (`v1.9.3`) |
| REV-15 | Negative `--backup-keep` / `--tail` silently mapped to `0` (unlimited) and conflicting CLI actions ignored | **Medium** | CLI Bug | `main` | Resolved (`v1.9.3`) |
| REV-16 | TUI quick backup (`S`) and diff (`v`→`d`) used stale startup `self.raw_text` instead of live `crontab -l` | **Medium** | Operational Bug | `_create_tui_backup`, `_handle_backup_modal_key` | Resolved (`v1.9.3`) |
| REV-17 | ~100-line duplication in `CrontabLoader` and monolithic 674-line `main()` | **Medium** | Architecture | `CrontabLoader`, `main`, `_cli_*` | Resolved (`v1.9.3`) |
| REV-18 | Production `assert` (`python -O`), unbounded `filter_text`, and `year > 9999` overflow in `next_run()` | **Low** | Defensive | `_handle_mouse_event`, `_handle_filter_key`, `CronSchedule.next_run` | Resolved (`v1.9.3`) |
| REV-19 | `BackupStore._parse_meta()` accepted malformed `sha256` or negative/boolean counts | **Low** | Validation | `BackupStore._parse_meta` | Resolved (`v1.9.3`) |
| REV-20 | Test gaps on `write_system_crontab`/CLI flags, Windows POSIX guards, and `.audit.lock` docs | **Info** | Tests & Docs | `test_cronlens.py`, `man/cronlens.5` | Resolved (`v1.9.3`) |
| SRE-01 | `_compute_upcoming_runs()` recomputed `next_run()` for all jobs every frame/second (`253 ms/frame` on 2k jobs) | **Critical** | CPU / Performance | `cronlens/ui/app.py` | Resolved (`v2.0.2`) |
| SRE-02 | Dead PTY / SSH-drop could trigger 100% CPU spin-loop in `_read_key()` | **Critical** | CPU / Reliability | `cronlens/ui/app.py` | Resolved (`v2.0.2`) |
| SRE-03 | 1s live clock refresh ran even in `split`/`classic` fallback or with modals open | **High** | CPU / Efficiency | `cronlens/ui/app.py` | Resolved (`v2.0.2`) |
| SRE-04 | Malformed/deeply nested JSON overrides or invalid regexes in `definitions/` crashed startup | **High** | Crash-Safety | `layout.py`, `definitions_loader.py`, `parser.py`, `backup_store.py` | Resolved (`v2.0.2`) |
| SRE-05 | `difflib.unified_diff` (`O(N*M)`) froze TUI watcher (`1.92 s` on 15k lines) | **High** | CPU / RAM | `watcher.py`, `backup_store.py` | Resolved (`v2.0.2`) |
| SRE-06 | `AuditLogger.read_entries(..., tail=1)` read entire 10 MiB log; unbounded `list_snapshots()` | **Medium** | I/O / Memory | `audit_logger.py`, `backup_store.py` | Resolved (`v2.0.2`) |
| SRE-07 | `crontab -l` polled every 3s indefinitely without error backoff (fork/PAM noise) | **Medium** | Production Ops | `watcher.py`, `security.json` | Resolved (`v2.0.2`) |
| SRE-08 | Repeated `BorderGlyphs.for_mode()` allocations, uncached `human_schedule`, unguarded `widget.render()` | **Low/Med** | Perf / Crash-Safety | `primitives.py`, `models.py`, `app.py` | Resolved (`v2.0.2`) |

---

## 3. Detailed Findings

### REV-01 — Residual Unicode characters in ASCII mode / `LC_ALL=C` locale
- **Priority:** High
- **Affected area:** `TextSanitizer.truncate()` (lines 227–234), `CursesRenderer.safe_addnstr()` (lines 1139–1154), `CursesRenderer.draw_detail_modal()` (line 1306), `CronLensApp._render_footer()` (line 1608)
- **Description:**
  - `TextSanitizer.truncate()` always appends the Unicode ellipsis `"…"` (`U+2026`), even when `ascii_mode=True`.
  - Both the detail modal footer (`"Esc/Enter/q: close  ↑↓: job ..."`) and main help bar (`" ↑↓/jk: move ..."`) always emit Unicode arrows `↑↓`, even under `--ascii` or a non-UTF-8 locale.
  - `CursesRenderer.safe_addnstr()` catches `except (curses.error, ValueError): pass`. Because `UnicodeEncodeError` subclasses `ValueError`, under `LC_ALL=C` or `LANG=POSIX` calling `win.addnstr()` on any string containing `↑↓` or `…` raises `UnicodeEncodeError` and is silently discarded.
- **Impact:** On legacy/SSH terminals with an ASCII locale — the exact target of `--ascii` — **the entire bottom help bar, the detail modal footer, and every truncated table cell render completely blank**.
- **Recommendation:**
  - Add an `ascii_mode: bool = False` parameter to `TextSanitizer.truncate()` (using `"..."` or `"~"` in ASCII mode instead of `"…"`).
  - Replace `"↑↓"` with `"Up/Dn"` in footers when `ascii_mode=True`.
  - In `safe_addnstr()`, catch `UnicodeEncodeError` separately and fall back to `clean.encode("ascii", "replace").decode("ascii")` instead of dropping the entire string.

---

### REV-02 — Non-scrollable modals with silent truncation
- **Priority:** Medium
- **Affected area:** `CursesRenderer.draw_detail_modal()` (lines 1239–1312), `CursesRenderer.draw_env_modal()` (lines 1315–1374)
- **Description:** Both modals slice rendered output to `rendered_lines[:max_content_rows]` with no scrolling support and no visual indication that lines were omitted.
- **Impact:**
  - In `draw_env_modal()`, if a crontab defines many environment variables (or long multi-line wrapped values) before a sensitive variable (e.g., `LD_PRELOAD` or `BASH_ENV`), the header displays `env: N!`, yet the user cannot scroll down to inspect it.
  - In `draw_detail_modal()`, very long commands truncate at the bottom `Cron line` field, where full visibility matters most.
- **Recommendation:**
  - Add modal scroll state (e.g., `env_modal_offset`, `detail_modal_offset`) controlled via `↑`/`↓`/`PgUp`/`PgDn` (env modal) or `PgUp`/`PgDn` (detail modal, keeping `↑`/`↓` for job switching), along with a position/truncation indicator (e.g., `[1-12/28]` or `... N more lines`).

---

### REV-03 — `ENV_VAR_RE` misses whitespace around `=`
- **Priority:** Medium
- **Affected area:** `CronParser.ENV_VAR_RE` (line 571), `CronParser.parse_env_vars()` (lines 640–646), `CronParser.parse_entries()` (lines 649–656)
- **Description:** `^[A-Za-z_][A-Za-z0-9_]*=` does not allow optional whitespace before `=`. In Vixie cron and cronie, `name = value` (e.g., `PATH = /usr/bin`, `LD_PRELOAD = /tmp/evil.so`) is valid crontab syntax.
- **Impact:** Environment assignments with spaces before `=` do not appear in the `e` modal or `env: N!` badge. They are silently dropped if they have `< 6` tokens, or misparsed as cron jobs if the value contains at least 4 spaces (`>= 6` tokens).
- **Recommendation:** Update `ENV_VAR_RE` to `re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")` (`is_sensitive_env()` already strips whitespace around the variable name).

---

### REV-04 — Dead field `ColorPalette.sel_fg` ignored in `ThemeManager.build_theme`
- **Priority:** Low
- **Affected area:** `ColorPalette` (line 140), `ThemeManager.PALETTES` (lines 695–995), `ThemeManager.build_theme()` (lines 1082–1110)
- **Description:** All 18 palettes explicitly define `sel_fg`, but `build_theme()` ignores `palette.sel_fg` and recomputes it strictly via:
  ```python
  sel_fg = curses.COLOR_BLACK if palette.sel_bg in cls.WHITE_BACKGROUNDS else curses.COLOR_WHITE
  ```
- **Impact:** Dead field across 18 palette definitions; light non-white selection backgrounds (`Sunset` `COLOR_YELLOW`, `Retro Amber` `COLOR_YELLOW`, `Gruvbox` `214`, `Pastel` `153`) force white text with low contrast on many terminals.
- **Recommendation:** Use `palette.sel_fg` directly in `build_theme()` (setting `curses.COLOR_BLACK` on palettes with bright `sel_bg`), or remove the unused field if expanding the automatic contrast rule.

---

### REV-05 — `crontab -l` memory cap checked after full stdout buffering
- **Priority:** Low
- **Affected area:** `CrontabLoader._read_system_crontab()` (lines 523–558)
- **Description:** Unlike `_read_file()` and `_read_stdin()` (which read incrementally via `BoundedReader.read_bytes()`), `_read_system_crontab()` calls `subprocess.run(..., capture_output=True)` and checks `len(res.stdout.encode(...)) > cls.MAX_CRONTAB_BYTES` only *after* buffering the entire output in memory (and re-encoding it to UTF-8).
- **Impact:** On oversized output or a compromised `crontab` binary, the 10 MiB cap does not prevent initial memory allocation.
- **Recommendation:** Use `subprocess.Popen` paired with `BoundedReader.read_bytes(proc.stdout, cls.MAX_CRONTAB_BYTES, "crontab -l")` and timeout enforcement via `proc.kill()` + `proc.wait()`.

---

### REV-06 — Column width overflow in `compute_widths()` on narrow terminals
- **Priority:** Low
- **Affected area:** `CursesRenderer.compute_widths()` (lines 1186–1209)
- **Description:** In 7-column mode (`--full-cron`), `gaps = 12` and `usable = max(total_width - 2 - gaps, cols * 3)` forces `usable >= 21`, so `usable + gaps + 2 >= 35`. On terminals 24–34 columns wide (permitted by the `max_x < 24` threshold in `CronLensApp.run`), total column width exceeds `total_width`. Furthermore, when `max(3, ...)` clamping makes `diff < 0`, `widths[-1] = max(3, widths[-1] + diff)` leaves the total wider than `usable`.
- **Impact:** Does not crash (guarded by `safe_addnstr()`), but trailing columns (`DIR`, `COMMAND`) clip off-screen.
- **Recommendation:** Shrink the widest columns iteratively when `sum(widths) > usable`, or narrow the inter-column gap from 2 spaces to 1 space on narrow terminals (`total_width < 50`).

---

### REV-07 — Inexact `~` prefix substitution in `ConfigStore.save()`
- **Priority:** Info
- **Affected area:** `ConfigStore.save()` (line 435)
- **Description:** `cfg_path.replace(os.path.expanduser("~"), "~", 1)` performs a plain substring replace: if `HOME=/home/user` and `cfg_path=/home/user2/config.ini`, the status message displays `~2/config.ini`.
- **Recommendation:** Only substitute when `cfg_path == home` or `cfg_path.startswith(home + os.sep)`.

---

### REV-08 — `Esc` key latency in `curses` (`ESCDELAY`)
- **Priority:** Info
- **Affected area:** `main()` (line 1753) / `CronLensApp.run()` (line 1412)
- **Description:** `ESCDELAY` is not configured. On many Linux systems with `ncurses`, the default is `1000 ms`, producing a noticeable delay when pressing `Esc` to close modals or clear the filter.
- **Recommendation:** Set `os.environ.setdefault("ESCDELAY", "25")` before `curses.wrapper(app.run)` (works on Python 3.7+ without requiring `curses.set_escdelay` from 3.9).

---

### REV-09 — Live filter does not search `cron_expression`
- **Priority:** Info
- **Affected area:** `CronEntry.matches_filter()` (lines 107–116)
- **Description:** Filtering checks `directory`, `script`, `raw_cmd`, `ora_label`, and `freq_label`, but omits `cron_expression`. In `5-fields` view, searching `"30 05"` does not match a job whose `ora_label` is `"05:30"`.
- **Recommendation:** Add `or query_lower in self.cron_expression.lower()` to `matches_filter()`.

---

### REV-10 — Known parser limitations (`CronParser`)
- **Priority:** Info
- **Affected area:** `CronParser` (lines 586–690)
- **Description:**
  - `split_executable_and_options()` runs `shlex.split()` and rejoins with `" ".join(tokens[1:])`, stripping original quotes in the modal's `Options` field (while `Cron line` preserves the raw line); chained commands (`cd /dir && ./a.sh && ./b.sh`) leak `&& ./b.sh` into `Options`.
  - `REDIRECT_RE` does not exclude `%`, which Vixie cron converts into a newline/stdin boundary when unescaped.
  - `PROFILE_RE` matches only `. $HOME/.bash_profile;` and `. ~/.bash_profile;` (not `source`, `.profile`, or `&&`).
  - 6-field system crontabs (`/etc/crontab`, `/etc/cron.d/*` with a username column) are unsupported: the username is absorbed into the command.
  - Malformed lines (`len(parts) < 6`) are silently skipped without a counter or warning.
- **Recommendation:** Exclude `%` from `REDIRECT_RE`, preserve quoting in `Options`, and either document the 5-field user-crontab scope explicitly or add an optional `--system-crontab` mode.

---

### REV-11 — Full filter, sort, and column-width recomputation on every keypress
- **Priority:** Info
- **Affected area:** `CronLensApp.run()` (lines 1422–1468), `_visible_entries()` (lines 1470–1480), `_render()` (lines 1528–1530)
- **Description:** `_visible_entries()` and `CursesRenderer.compute_widths()` run across all entries on every keypress, including simple cursor navigation (`j`/`k`/`↑`/`↓`).
- **Impact:** Negligible for typical crontabs (10–200 entries), but noticeable on very large inputs approaching the 10 MiB limit.
- **Recommendation:** Cache `visible` keyed by `(self.filter_text, self.sort_idx)` and computed widths keyed by `(len(visible), self.full_cron, self.raw_mode, max_x)`.

---

### REV-12 — Minor CLI and footer rendering improvements
- **Priority:** Info
- **Affected area:** `main()` (lines 1753–1810), `CronLensApp._render_footer()` (lines 1584–1615)
- **Description:**
  - When `config.ini` enables `view = full`, `raw = true`, `color = false`, or `borders = ascii`, there are no inverse CLI flags (`--compact`, `--clean`, `--color`, `--unicode`, `--sort`) to override them for a one-off run.
  - Passing an unknown `--theme` name silently falls back to `Classic` without warning on `stderr`.
  - `_render_footer()` writes up to `max_x` on `max_y - 1`: using `max_x - 1` avoids triggering the bottom-right scrolling `curses.error` (caught by `safe_addnstr`) on every frame.

---

### Cycle 2 — Extreme Code Review post-`v1.9.2` (`REV-13`–`REV-20`) — Resolved in `v1.9.3`

- **`REV-13` (High):** `CronLensApp` now retains `persisted_config` for `[backup]`/`[audit]`, ensuring one-off CLI flags (`--no-log`, `--log-file`, `--backup-dir`, `--backup-keep`) never overwrite `config.ini` when saving UI settings with `w`.
- **`REV-14` (Medium):** Mouse-wheel scrolling in the Backups modal now clears `backup_confirm_restore_id`, preventing `Y` from confirming a previously selected snapshot.
- **`REV-15` (Medium):** `main()` rejects negative `--backup-keep`/`--tail` values and conflicting CLI action flags (`--log`, `--list-themes`, `--list-backups`, `--backup`, `--diff`, `--restore`) with `parser.error()`.
- **`REV-16` (Medium):** Added `CronLensApp._current_raw_text()` to refresh live `crontab -l` (reloading entries if changed) before quick TUI backups (`S`) and diffs (`v`→`d`).
- **`REV-17` (Medium):** Extracted `CrontabLoader._run_crontab_list()` (removing ~100 duplicated lines) and decomposed `main()` into `_cli_show_log`, `_cli_list_backups`, `_cli_backup`, `_cli_diff`, and `_cli_restore`.
- **`REV-18` (Low):** Replaced production `assert rect is not None` with an explicit guard, capped live filter input at `MAX_FILTER_LEN = 256`, and guarded `CronSchedule.next_run()` against `year > 9999` overflow.
- **`REV-19` (Low):** Enforced 64-hex `SHA256_RE` validation and non-negative non-boolean integer clamping in `BackupStore._parse_meta()`.
- **`REV-20` (Info):** Added 7 new regression tests (`test_rev13`–`test_rev20`), achieved 100% green cross-platform execution (`62/62 OK` including Windows), and documented `.audit.lock` in `man 5 cronlens` (EN/IT).

---

### Cycle 3 — Production SRE, CPU & Crash-Safety Review (`SRE-01`–`SRE-08`) — Resolved in `v2.0.2`

- **`SRE-01` (Critical):** Cached `_compute_upcoming_runs()` per minute `(Y, M, D, H, m)` and skipped execution when no `timeline` panel is active. Benchmark on 2,000 jobs: **`253.2 ms/frame` → `5.66 ms/frame` (45× faster / -97.8% CPU)**.
- **`SRE-02` (Critical):** Added fast-error watchdog around `_read_key()` in `run()` and `_render_too_small()` (`spin_fast_error_ms=5`, `spin_max_fast_errors=20`, `spin_sleep_sec=0.05` in `security.json`), exiting cleanly on dead PTY / SSH drops instead of spinning at 100% CPU.
- **`SRE-03` (High):** Tracked `self._has_live_clock` from actually resolved panels and suspended 1s clock redraws whenever any modal is open.
- **`SRE-04` (High):** Added `_safe_int`/`_safe_float` (`math.isfinite`), recursion depth ceilings (`max_json_depth=16`) in `LayoutEngine` and `DefinitionRegistry._deep_merge()`, and `_safe_compile()` fallbacks in `CronParser` and `BackupStore` (zero startup crashes on corrupt or deeply nested JSON overrides).
- **`SRE-05` (High):** Added `max_watcher_diff_lines=4000` switching `ExternalChangeWatcher` to an `O(N)` multiset diff preview (**`1918.6 ms` → `5.90 ms` on 15k lines, 325× faster**), plus `max_tui_diff_lines=5000` truncation in `BackupStore.diff_texts()`.
- **`SRE-06` (Medium):** Implemented reverse-seek `64 KiB` block tailing in `AuditLogger.read_entries(..., tail > 0)` (**`42.1 ms` / ~15 MiB → `1.20 ms` / 64 KiB** on a 5 MiB log) and bounded `BackupStore.list_snapshots()` at `max_list_snapshots=2000`.
- **`SRE-07` (Medium):** Raised default `crontab_poll_interval_sec` from `3.0s` to `10.0s` with exponential backoff up to `60.0s` on repeated `crontab -l` errors.
- **`SRE-08` (Low/Medium):** Cached `BorderGlyphs.for_mode()` by `(ascii_mode, cache_epoch)` (**19× faster**), cached `CronEntry.human_schedule`, and isolated `widget.render()` against `curses.error` on extreme resizes. Verified via `test_v202_sre_cpu_crash_tail_backoff_and_spin_guard`.

---

## 4. Test Coverage (`test_cronlens.py`)

`test_cronlens.py` thoroughly covers all prior security regressions (`SEC-01`–`SEC-08`), `sample_crontab.txt`, and basic `ThemeManager` / `CronLensApp` state transitions.

Recommended additions to expand coverage:
1. **ASCII / `LC_ALL=C` rendering:** unit tests for `TextSanitizer.truncate`, `safe_addnstr`, and footers with `ascii_mode=True` and simulated ASCII encoding.
2. **Modal scrolling:** tests with `> 30` environment variables and long wrapped commands to ensure no unreachable content.
3. **Whitespace in `ENV_VAR_RE`:** regression tests for `PATH = /usr/bin` and `LD_PRELOAD = /tmp/lib.so`.
4. **`CronLensApp` key handlers:** tests for `_handle_filter_key()`, `_handle_detail_modal_key()`, `_handle_env_modal_key()`, `PgUp`/`PgDn`, `g`/`G`, and `directory` sorting.
5. **Narrow terminal layout:** `CursesRenderer.compute_widths()` tests for 7 columns at widths 24–40.
6. **Config precedence & error paths:** `main()` precedence (`defaults < config.ini < CLI`), malformed INI files, `~/.cronlens.ini` legacy fallback, and `CrontabLoader` error branches.

> **Environment note (Windows):** running `python -m unittest test_cronlens.py` directly on Windows fails at import time with `ModuleNotFoundError: No module named '_curses'` unless `windows-curses` is installed. This matches the POSIX/Linux/macOS target declared in `pyproject.toml`.

---

## 5. Suggested Action Plan (by Priority)

1. **High-impact quick wins:** `REV-01` (full ASCII / `LC_ALL=C` fix), `REV-03` (`\s*=` in `ENV_VAR_RE`), `REV-04` (honor `palette.sel_fg`), `REV-08` (`ESCDELAY=25`), `REV-07` (safe `~` prefix), and `REV-09` (filter on `cron_expression`).
2. **Structural UX/audit fixes:** `REV-02` (scrollable detail/env modals with scroll indicator) and `REV-06` (narrow-terminal column handling in `5-fields` mode).
3. **Hardening & performance:** `REV-05` (`Popen` + `BoundedReader` for `crontab -l`), `REV-11` (caching `_visible_entries` and `compute_widths`), `REV-10` (exclude `%` in `REDIRECT_RE`), and expanding `test_cronlens.py`.

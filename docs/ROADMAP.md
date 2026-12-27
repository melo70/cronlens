# Improvement Roadmap — cronlens

*Language: **English** · [Italiano](./ROADMAP.it.md)*

**Last updated:** 2026-12-27  
**Baseline version:** `v1.2.1`  
**Related documents:** [Code Review (`CODE_REVIEW.md`)](./CODE_REVIEW.md) · [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md) · [Code Guide (`code-guide-cronlens.md`)](./code-guide-cronlens.md)

This document tracks the incremental plan of bugfixes, hardening, and new features for `cronlens`, preserving the project's core constraints (*single-file*, *zero-dependency*, *read-only*, Python 3.7+).

---

## Progress Overview

| Item | Title | References | Status |
| --- | --- | --- | --- |
| **1** | Priority Code Review fixes (ASCII/`LC_ALL=C`, env, themes, UX) | `REV-01`, `REV-03`, `REV-04`, `REV-07`, `REV-08`, `REV-09`, `REV-12` (partial) | **Completed** |
| **2** | Scrollable modals & narrow-terminal layout | `REV-02`, `REV-06` | **Completed** |
| **3** | Hardening, parser refinements & performance | `REV-05`, `REV-10`, `REV-11` | Pending |
| **4** | New TUI features (job comments, Help `?`, skipped-line badge) | TUI enhancement | Pending |
| **5** | New CLI features (`--version`, `--list-themes`, `--json`, `--system`, inverse flags) | `REV-12` (remaining) + CLI enhancement | Pending |
| **6** | Human-readable schedule & next-run calculation (`Next run`) | Domain enhancement | Pending |

---

## Item 1 — Priority Code Review Fixes ✅ *(Completed)*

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

## Item 2 — Scrollable Modals & Narrow-Terminal Layout ✅ *(Completed)*

- [x] **`REV-02` — Vertical modal scrolling with position indicator:**
  - **Environment modal (`e`):** scroll with `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G` and title position indicator (`[first-last/total]`) so sensitive variables at the bottom (e.g. `LD_PRELOAD`) are always reachable.
  - **Detail modal (`Enter`/`Space`):** scroll vertically with `PgUp`/`PgDn` and `g`/`G` (keeping `↑`/`↓` and `j`/`k` for job switching and resetting scroll on job change) to inspect long commands and `Cron line` entries.
- [x] **`REV-06` — Clean `5-fields` column layout on narrow terminals:**
  - Added `CursesRenderer.column_gap()` (1 space on narrow terminals, 2 spaces normally) and width excess redistribution in `compute_widths()` when `diff < 0` to eliminate overflow in 7-column mode (24–40 columns).
- [x] **Unit tests:** added `test_rev02_scrollable_modals_and_key_navigation` and `test_rev06_compute_widths_narrow_terminal_no_overflow` in `test_cronlens.py`.

---

## Item 3 — Hardening, Parser Refinements & Performance

- [ ] **`REV-05` — Truly bounded `crontab -l` reads:**
  - Replace `subprocess.run(..., capture_output=True)` with `subprocess.Popen` + `BoundedReader.read_bytes()` and explicit timeout enforcement (`proc.kill()` + `proc.wait()`), enforcing the 10 MiB cap before memory allocation.
- [ ] **`REV-10` — `CronParser` refinements:**
  - Exclude `%` from `REDIRECT_RE` (special newline/stdin delimiter in Vixie cron).
  - Improve `split_executable_and_options()` to preserve original quoting in the detail modal's `Options` field and better handle chained commands (`&&`, `;`).
- [ ] **`REV-11` — Render-loop caching:**
  - Cache `_visible_entries()` by `(filter_text, sort_idx)` and `compute_widths()` by `(len(visible), full_cron, raw_mode, max_x)` for smooth scrolling on very large crontabs.
- [ ] **Expanded test coverage:** `CronLensApp` key handlers (`_handle_filter_key`, modals, `PgUp`/`PgDn`, `g`/`G`, `directory` sort) and error branches in `ConfigStore.load` / `CrontabLoader`.

---

## Item 4 — New TUI Features (Usability & Audit)

- [ ] **Associated job comments:**
  - Capture `# comment` lines immediately preceding a cron entry and display them in a dedicated `Comment` / `Notes` field inside the detail modal (optionally searchable via `/`).
- [ ] **Help overlay modal (`?` / `h`):**
  - Centered modal listing all keyboard shortcuts (helpful on narrow terminals where the bottom help bar is truncated).
- [ ] **Skipped / malformed line indicator:**
  - Track non-empty, non-comment lines dropped by the parser (`len(parts) < 6`) and display a header badge (e.g. `skipped: N`) for full audit transparency.

---

## Item 5 — New CLI Features & System Crontabs

- [x] **`-v` / `-V` / `--version`:**
  - Prints `cronlens <__version__>` directly from the CLI (including standalone single-file deployments without a TTY), verified in sync with `pyproject.toml`.
- [ ] **`--list-themes`:**
  - List available palettes (marking 8-color vs 256-color) directly from the CLI.
- [ ] **Inverse CLI flags (completing `REV-12`):**
  - Add `--compact`, `--clean`, `--color`, `--unicode`, and `--sort <original|time|directory>` to override any preference saved in `config.ini` for one-off runs.
- [ ] **Non-interactive export (`--json`):**
  - Output parsed jobs (and environment directives) as JSON to `stdout` without requiring a TTY, enabling script and audit pipelines (`cronlens --json | jq`).
- [ ] **System crontab support (`--system`):**
  - Support 6-field system crontabs (`/etc/crontab`, `/etc/cron.d/*` with a `USER` column), displaying the user field in both the table and the detail modal.
- [ ] **Documentation updates:** update `README.md`, `man/cronlens.1`, and code guides with the new flags.

---

## Item 6 — Human-Readable Schedule & Next Run (`Next run`)

- [ ] **Readable schedule summaries:**
  - Decode common cron patterns into concise labels without external dependencies (e.g. `*/15 * * * *` → `every 15m`, `0 2 * * 1-5` → `02:00 (Mon-Fri)`).
- [ ] **Next-run computation (`Next run`):**
  - Compute the next scheduled execution timestamp in pure Python (`datetime`) for 5-field entries (handling ranges, steps, lists, month/weekday names, and DOM/DOW semantics) and show it in the detail modal.
- [ ] **Unit tests:** dedicated edge-case suite (leap years, month-end dates, `0`/`7` Sunday aliases, steps/lists, year rollovers).

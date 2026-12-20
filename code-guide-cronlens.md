# Complete Code Guide to `cronlens.py`

This document explains the object-oriented architecture, classes, and Python constructs used in `cronlens.py`. Its goal is twofold: to provide a deep understanding of how a production-hardened, zero-dependency `curses` application works, and to show you exactly where to make changes when customizing parsing, configuration, colors, keybindings, or layout without introducing regressions.

---

## 1. Overall OOP Architecture and Execution Flow

`cronlens.py` is structured as a single-file, zero-dependency application organized into cohesive classes following the **Single Responsibility Principle (SRP)**, with `main()` as the sole top-level entry point. Keeping data models, I/O, parsing, theme management, and `curses` drawing cleanly separated makes every layer independently testable (`test_cronlens.py`) and safe to extend.

| Layer | Classes | Responsibility |
|---|---|---|
| **Domain & Models** | `_SignalExit`, `CronEntry`, `AppConfig`, `ColorPalette`, `Theme` | Structured data representations, domain helpers (`CronEntry.matches_filter`, `Theme.monochrome`), and signal exit exception. |
| **Sanitization & Safe I/O** | `TextSanitizer`, `BoundedReader` | Terminal/Unicode sanitization (C0/C1/BiDi/zero-width), text truncation, sanitized `stderr`, memory-bounded binary reads, and strict LF line splitting. |
| **Configuration** | `ConfigStore` | XDG/legacy path resolution, defensive INI loading, and atomic symlink-safe saving (`0700`/`0600`). |
| **Input & Parsing** | `CrontabLoader`, `CronParser` | Reading from `stdin` (`-`), local files, or system `crontab -l`; parsing jobs (`CronEntry`) and crontab environment variables (`KEY=VALUE`). |
| **Theming & Rendering** | `ThemeManager`, `CursesRenderer` | 18-palette catalog, color-pair caching, table column sizing, colored row drawing, job detail modal, and environment variables modal. |
| **TUI Controller & CLI** | `CronLensApp`, `main()` | Interactive state machine (navigation, filter, sort, modals, redraw, save), CLI parsing, signal protection, and `curses.wrapper`. |

The full execution pipeline from startup to exit follows five stages:

1. **Environment & configuration (`main` + `ConfigStore.load`)**: configures system localization (`locale`), parses CLI arguments (`argparse`), loads `config.ini` (`~/.config/cronlens/config.ini` or `~/.cronlens.ini`) if present, applies the precedence rule `defaults < config.ini < CLI flags`, and determines whether to use Unicode or ASCII borders.
2. **Source reading (`CrontabLoader.load_lines`)**: reads bounded bytes from `stdin` (`-`), a file on disk, or system `crontab -l` (preferring `/usr/bin:/bin`, with a 10-second timeout) and splits strictly on `\n` via `BoundedReader.split_cron_lines`.
3. **Parsing & sanitization (`CronParser`)**: extracts `KEY=VALUE` environment directives (`parse_env_vars`), sanitizes control/BiDi characters (`TextSanitizer.sanitize`), peels `.bash_profile`, redirects, and `cd` safely (`clean_command`), and builds `CronEntry` objects (`parse_entries`).
4. **Signal protection & TUI startup (`main` + `curses.wrapper`)**: verifies that `stdout` is an interactive TTY (`isatty()`), registers handlers for `SIGTERM` and `SIGHUP`, instantiates `CronLensApp`, and delegates screen control to `curses.wrapper(app.run)`.
5. **Interactive loop (`CronLensApp.run`)**: filters and sorts entries in memory, renders the table and active modal (`CursesRenderer`) onto `curses`' virtual buffer (`noutrefresh` + `doupdate`), and dispatches keys cleanly by UI state until exit.

---

## 2. Header, Python Compatibility, and Imported Libraries

```python
#!/usr/bin/env python3
from __future__ import annotations
```

The **shebang** (`#!/usr/bin/env python3`) runs the script with the first `python3` interpreter in `PATH`. `from __future__ import annotations` defers evaluation of type annotations (such as `str | None` or `list[CronEntry]`) at runtime, preserving compatibility with **Python 3.7+** (including **Python 3.9** on enterprise Linux).

Every imported module belongs to the Python **standard library**:

| Module | Role in the script |
|---|---|
| `argparse` | Parses CLI flags (`--config`, `--theme`, `--raw`, `--full-cron`, `--ascii`, `--no-color`, `source`) and generates `--help`. |
| `configparser` | Reads INI preferences (`config.ini`) with `interpolation=None`. |
| `curses` | Manages the TUI, color pairs, overlapping modal windows, and Unicode key reading (`get_wch`). |
| `dataclasses` | Generates boilerplate for `CronEntry`, `AppConfig`, `ColorPalette`, and `Theme`. |
| `locale` | Detects the terminal's real encoding (`CODESET`) for automatic Unicode/ASCII border fallback. |
| `os` | Handles `/dev/tty` descriptors (`open`, `dup2`, `close`), permissions (`chmod`, `makedirs`), `fsync`, symlink checks, and atomic `os.replace`. |
| `re` | Precompiled linear-time regexes for cron parsing, command cleanup, and control-character sanitization. |
| `shlex` | POSIX-compliant quote-aware tokenization of commands into executable and options. |
| `shutil` | Resolves the `crontab` binary preferring standard system directories (`/usr/bin:/bin`). |
| `signal` | Traps `SIGTERM` and `SIGHUP` for guaranteed terminal restoration. |
| `subprocess` | Runs `crontab -l` safely (`shell=False`, 10-second timeout). |
| `sys` | Provides access to `stdin`, `stdout`, `stderr`, and `sys.exit()`. |
| `tempfile` | Creates secure `0600` temporary files in the target directory for atomic `config.ini` writes. |
| `textwrap` | Wraps long lines cleanly inside the detail and environment modals. |

---

## 3. Exceptions and Domain Models

### `_SignalExit`
Inherits from `BaseException` (like `KeyboardInterrupt` and `SystemExit`) rather than `Exception`, so no broad `except Exception:` block can swallow a `SIGTERM`/`SIGHUP`. It propagates cleanly through `curses.wrapper` so the terminal is always restored before exiting.

### `@dataclass` Models
* **`CronEntry`**: stores a parsed cron job (`index`, 5 cron fields, `ora_label`, `freq_label`, `directory`, `script`, `executable`, `options`, `profile`, `redirect`, `raw_cmd`, `raw_line`, `sort_time`) and exposes:
  * `cron_expression` and `schedule_summary` properties for the detail modal;
  * `matches_filter(query_lower)` for live search;
  * `row_cells(full_cron, raw_mode)` for table rendering.
* **`AppConfig`**: stores user preferences (`theme`, `color`, `borders`, `full_cron`, `raw`, `sort`, `config_path`) with defaults.
* **`ColorPalette`** (`@dataclass(frozen=True)`): immutable color definitions used in `ThemeManager.PALETTES`.
* **`Theme`**: holds precomputed integer `curses` attributes, plus `Theme.monochrome()` (eliminating duplicated B&W fallback blocks) and `cell_attrs(full_cron)`.

---

## 4. Sanitization and Safe I/O (`TextSanitizer`, `BoundedReader`)

### `TextSanitizer`
* **`CTRL_CHARS_RE`**: matches all C0 controls (`\x00-\x1f`, including `\n` and `\x1b`), C1 controls (`\x7f-\x9f`, including 8-bit CSI/OSC), Unicode BiDi overrides (`\u202a-\u202e`, `\u2066-\u2069`), and zero-width characters (`\u200b-\u200f`, `\ufeff`).
* **`sanitize(text)`**: expands `\t` to a single space, then strips `CTRL_CHARS_RE` — preventing `ncurses` embedded-null crashes, terminal escape injection, and visual BiDi spoofing.
* **`truncate(text, width)`**: shortens text to `width` characters appending `"…"`.
* **`stderr(msg)`**: sanitizes error/warning messages before printing them to `sys.stderr`.

### `BoundedReader`
* **`read_bytes(stream, max_bytes, label)`**: reads binary streams in 64 KiB chunks up to `max_bytes + 1` and raises `ValueError` if exceeded, preventing OOM hangs on multi-GB files or special devices (`/dev/zero`, `/dev/urandom`).
* **`split_cron_lines(text)`**: splits strictly on LF (`\n`), stripping only a single trailing `\r` for CRLF compatibility. Unlike `str.splitlines()`, non-LF separators (`\r`, `\v`, `\f`, `\u2028`, etc.) inside a command cannot split a line and hide trailing commands.

---

## 5. Configuration Persistence (`ConfigStore`)

`ConfigStore` encapsulates all INI file logic with `MAX_CONFIG_BYTES = 1 MiB`:

* **`default_paths()` & `resolve_path(explicit_path)`**: respects `$XDG_CONFIG_HOME` **only if it is an absolute path** (per the XDG Base Directory Specification), falling back to `~/.config/cronlens/config.ini` and legacy `~/.cronlens.ini`.
* **`load(explicit_path)`**: reads bounded bytes via `BoundedReader.read_bytes`, parses with `ConfigParser(interpolation=None)`, validates `view` (`compact`, `full`, `full-cron`, `5-fields`) and `sort` (`original`, `time`, `directory`, `dir`) options, and falls back safely on malformed values.
* **`save(config)`**:
  1. Rejects symlink targets (`os.path.islink`) to prevent unintended overwrites.
  2. Creates parent directories with restrictive `0o700` permissions.
  3. Writes atomically to a `0o600` temp file (`tempfile.mkstemp`), flushes and calls `os.fsync`, re-checks symlink state, and swaps into place with `os.replace()`.

---

## 6. Crontab Loading and Parsing (`CrontabLoader`, `CronParser`)

### `CrontabLoader`
Handles all three input modes with `MAX_CRONTAB_BYTES = 10 MiB` and `TIMEOUT_SEC = 10`:
* **`_read_stdin()` (`-`)**: checks `sys.stdout.isatty()` early, opens `/dev/tty`, reads bounded bytes from `sys.stdin.buffer`, and calls `os.dup2(tty_fd, 0)` so `curses` can read keyboard input from the terminal.
* **`_read_file(source)`**: opens in binary mode with bounded reading and clear `stderr` error handling.
* **`_read_system_crontab()`**: resolves `crontab` via `find_crontab_binary()` (preferring `/usr/bin:/bin` before user `PATH`), runs `[crontab_bin, "-l"]` without a shell, enforces the 10-second timeout, and verifies output size.

### `CronParser`
* **Hardened linear-time regexes**:
  * `REDIRECT_RE`: uses a zero-width boundary `(?:(?<=^)|(?<=\s))` for linear `O(n)` execution (preventing ReDoS) and excludes shell control/substitution metacharacters (`;`, `&`, `|`, `` ` ``, `()`, `<>`) from the redirect target so chained commands stay visible in the cleaned view.
  * `CD_RE`: likewise excludes shell metacharacters from the directory capture group.
  * `PROFILE_RE`: strips leading `. $HOME/.bash_profile;` or `. ~/.bash_profile;`.
* **Environment variables (`parse_env_vars` & `is_sensitive_env`)**: extracts `KEY=VALUE` lines and flags execution-sensitive variables (`SHELL`, `PATH`, `LD_PRELOAD`, `LD_LIBRARY_PATH`, `BASH_ENV`, `ENV`, `PROMPT_COMMAND`, `PYTHONPATH`, `PERL5OPT`, `RUBYOPT`).
* **Safe schedule parsing (`parse_entries` & `_format_schedule_time`)**: validates `isascii()`, `isdigit()`, length `<= 2`, and valid ranges (`0 <= hour <= 23`, `0 <= minute <= 59`) before calling `int()`, preventing `ValueError` crashes on non-ASCII Unicode digits (e.g., `²`) or huge numeric tokens.

---

## 7. Theme Management and Curses Rendering (`ThemeManager`, `CursesRenderer`)

### `ThemeManager`
Owns the 18-entry `PALETTES` catalog (12 universal 8-color + 6 extended 256-color themes), terminal color initialization (`init_curses_colors`), automatic white-background contrast calculation, theme caching (`current_theme` / `invalidate_cache`), and live toggling (`toggle_color`, `cycle_palette`).

### `CursesRenderer`
Contains all stateless `curses` drawing helpers:
* **`safe_addnstr`** & **`draw_box`** (using `insstr` on the bottom-right corner to avoid off-screen cursor errors).
* **`compute_widths`**, **`format_row`**, and **`draw_colored_row`** for dynamic column sizing and colored row rendering.
* **`draw_detail_modal`**: renders the 8-field centered job breakdown with `textwrap.wrap` and `noutrefresh()`.
* **`draw_env_modal`**: renders the centered crontab environment variables modal (`e`), flagging sensitive variables with `[!]` and accent highlighting.

---

## 8. Interactive Controller (`CronLensApp`) and CLI Entry (`main`)

`CronLensApp` replaces the old monolithic `run_tui()` function with clean state management and focused handlers:
* **`run(stdscr)`**: initializes curses and runs the main draw-and-dispatch loop.
* **`_visible_entries()`**: applies live filtering (`CronEntry.matches_filter`) and active sorting (`original`, `time`, `directory`).
* **`_render(...)` & `_render_footer(...)`**: draws the header (including the `env: N` / `env: N!` badge), table, footer/status banner, and active modal.
* **Key dispatch by UI state**: `_handle_resize_or_redraw`, `_handle_env_modal_key`, `_handle_detail_modal_key`, `_handle_filter_key`, `_handle_main_key`, and `_save_preferences` (which constructs an `AppConfig` and persists it via `ConfigStore.save`).

`main()` stays a compact CLI entry point: configures `locale`, parses `argparse` flags, merges `ConfigStore.load` with CLI overrides, loads and parses the crontab, instantiates `CronLensApp`, traps `SIGTERM`/`SIGHUP`, and launches `curses.wrapper(app.run)`.

---

## 9. Practical Cookbook for Manual Customization

| Customization goal | Exact location in `cronlens.py` | What to change |
|---|---|---|
| Add or edit a color theme | `ThemeManager.PALETTES` | Duplicate a `ColorPalette(...)` entry and adjust `*_fg` / `sel_bg`. Set `requires_256=True` for 256-color palettes. |
| Change the default startup theme | `config.ini` (`w` key) or `AppConfig.theme` | Press `w` in the TUI or change `theme: str = "Classic"` in `AppConfig`. |
| Change default `config.ini` paths | `ConfigStore.default_paths()` | Update the path components for the XDG or legacy fallback file. |
| Strip additional shell profiles | `CronParser.PROFILE_RE` | Extend the regex (e.g., `(?:bash_profile|profile|kshrc)`). |
| Flag additional sensitive env vars | `CronParser.SENSITIVE_ENV_VARS` | Add uppercase variable names to the `frozenset`. |
| Change the `"daily"` label | `CronParser.parse_entries()` | Edit the `freq_label` string assignment. |
| Add or reorder detail modal fields | `CursesRenderer.draw_detail_modal()` | Edit the `fields` list of `(label, value, attr)` tuples. |
| Adjust `crontab -l` timeout or size limits | `CrontabLoader.TIMEOUT_SEC`, `CrontabLoader.MAX_CRONTAB_BYTES`, `ConfigStore.MAX_CONFIG_BYTES` | Adjust the class constants. |
| Add or remap a keyboard shortcut | `CronLensApp._handle_main_key()` (and `_handle_detail_modal_key()` / `_handle_env_modal_key()`) | Add an `elif key == "<key>":` branch in the relevant state handler. |

# Complete Code Guide to `cronlens.py`

This document explains line by line the architecture, functions, and Python constructs used in `cronlens.py`. Its goal is twofold: to provide a deep understanding of how a production-ready `curses` script works, and to show you exactly where to make changes when customizing parsing, colors, keybindings, or layout without introducing bugs.

---

## 1. Overall Architecture and Execution Flow

The script follows a linear five-stage pipeline: acquiring text input, transforming it into structured objects, safely initializing the terminal environment, running the interactive draw-and-input loop, and guaranteeing clean terminal restoration on exit. Keeping data parsing strictly separate from `curses` rendering logic makes it easy to test and adjust crontab rules without touching the UI.

The full path from startup to exit follows this sequence:

1. **Environment initialization (`main`)**: configures system localization (`locale`), parses command-line arguments (`argparse`), and checks whether the terminal supports UTF-8 or requires ASCII border fallback.
2. **Source reading (`read_lines`)**: reads lines from `stdin` (`-`), from a file on disk, or by running `crontab -l` with a 10-second maximum timeout.
3. **Parsing and sanitization (`parse_entries`)**: discards comments and blank lines, strips dangerous control characters (`sanitize_text`), splits profile sourcing, directory, executable, options, and redirects (`clean_command`), and builds a list of `CronEntry` objects.
4. **Signal protection and TUI startup (`main` + `curses.wrapper`)**: verifies that `stdout` is an interactive terminal (`isatty()`), registers handlers for `SIGTERM` and `SIGHUP`, and delegates screen control to `curses.wrapper`.
5. **Interactive loop (`run_tui`)**: filters and sorts entries in memory, computes column widths, renders the table and detail modal onto a virtual buffer (`noutrefresh` + `doupdate`), and reacts to keys read via `read_key` until exit.

---

## 2. Header, Python Compatibility, and Imported Libraries

The opening lines of the file define how the operating system launches the script, which type-annotation compatibility rules apply, and which standard library modules are loaded.

```python
#!/usr/bin/env python3
from __future__ import annotations
```

The **shebang** (`#!/usr/bin/env python3`) tells the Unix shell to run the file using the first `python3` interpreter found in the user's `PATH`, avoiding hardcoded paths like `/usr/bin/python3`. Right after the docstring comes `from __future__ import annotations`: in Python, this special directive changes compiler behavior before the code even runs. Normally Python evaluates type annotations (such as `source: str | None`) at function definition time; on Python 3.9 and earlier, the `|` union operator for types did not exist and raised a `TypeError` at startup. With `from __future__ import annotations`, Python stores annotations as inert strings at runtime, keeping the script compatible with **Python 3.7+** (including **Python 3.9.25**).

Every imported module belongs to the Python **standard library**, so no `pip` installations are needed. The table below summarizes each module's role in the script.

| Module | Role in the script |
|---|---|
| `argparse` | Parses command-line flags (`--raw`, `--full-cron`, `--ascii`, `--no-color`, source) and generates `--help`. |
| `curses` | Manages the interactive terminal UI (TUI), color pairs, overlapping windows, and key reading. |
| `locale` | Reads the system locale and real terminal encoding (`CODESET`) to choose between Unicode and ASCII borders. |
| `os` | Performs low-level POSIX file descriptor operations (`os.open`, `os.dup2`, `os.close`) to recover `/dev/tty`. |
| `re` | Provides regular expressions to match and strip environment variables, `cd`, `.bash_profile`, and redirects. |
| `shlex` | Splits a command string while respecting single and double quotes (just like a POSIX shell). |
| `signal` | Traps `SIGTERM` and `SIGHUP` termination signals to close the `curses` session cleanly. |
| `subprocess` | Runs the external `crontab -l` command in an isolated child process, capturing output and enforcing a timeout. |
| `sys` | Provides access to `stdin`, `stdout`, `stderr`, and `sys.exit()` for explicit exit codes. |
| `textwrap` | Automatically wraps very long lines across multiple rows inside the centered detail modal. |
| `dataclasses` | Automatically generates structured classes (`CronEntry`, `ColorPalette`, `Theme`), reducing boilerplate. |

---

## 3. Regular Expressions (Regex) and Global Constants

Immediately after imports, the script defines five precompiled regular expressions via `re.compile(...)` and a numeric timeout constant. Precompiling a regex at module level means Python compiles it into a state machine once at startup instead of recompiling it for every single crontab line.

```python
ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
CD_RE = re.compile(r"^cd\s+([^\s;&]+)\s*(?:&&|;)\s*(.+)$")
PROFILE_RE = re.compile(r"^(\.\s+(?:\$HOME|~)/\.bash_profile)\s*;\s*")
REDIRECT_RE = re.compile(r"\s*((?:>>?|2>>?|&>)\s*\S+(?:\s+2>&1)?|2>&1)\s*$")
CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
CRONTAB_TIMEOUT_SEC = 10
```

The `r"..."` prefix denotes a **raw string**: it instructs Python not to interpret backslashes `\` as escape sequences, passing them intact to the regex engine. Each pattern matches the following:

* **`ENV_VAR_RE`**: catches variable assignment lines like `PATH=/usr/bin` or `SHELL=/bin/bash`. `^` anchors to the start of the line, `[A-Za-z_]` matches the first valid identifier character, `[A-Za-z0-9_]*` matches remaining characters, and `=` matches the assignment sign.
* **`CD_RE`**: separates the working directory from the actual command when a line starts with `cd <dir> && <cmd>` or `cd <dir>; <cmd>`. Parentheses `(...)` create two **capturing groups**: the first (`[^\s;&]+`) grabs the path up to the first whitespace, `;`, or `&`; the second (`(.+)`) captures the rest of the command. The group `(?:&&|;)` uses `?:` to create a **non-capturing** group (needed only for the `&&` or `;` alternation without consuming a group index).
* **`PROFILE_RE`**: matches leading profile sourcing such as `. $HOME/.bash_profile;` or `. ~/.bash_profile;`. Backslashes before `\$` and `\.` are required because `$` and `.` have special regex meanings and must be matched literally.
* **`REDIRECT_RE`**: detects trailing output redirects at the end of a line (`$`), such as `>/dev/null 2>&1`, `>> /var/log/job.log`, `2>&1`, or `2>> err.log`. The `?` quantifier makes the second `>` (append) and the trailing `2>&1` optional.
* **`CTRL_CHARS_RE`**: matches non-printable ASCII control characters (excluding space `0x20` and newline), including null byte `\x00`, bell `\x07`, escape `\x1b` (used by ANSI colors), and `DEL` (`\x7f`).

---

## 4. Controlled Exception and Data Models (`@dataclass`)

To handle POSIX signals and represent jobs and color themes cleanly, the code defines a custom exception class and three `dataclass` models.

### Why `_SignalExit` Inherits from `BaseException`

```python
class _SignalExit(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(f"Signal {signum}")
        self.signum = signum
```

In Python, almost all application exceptions inherit from `Exception`, but there is a higher base class called `BaseException` from which `KeyboardInterrupt` (`Ctrl+C`) and `SystemExit` inherit. By inheriting `_SignalExit` from `BaseException`, no generic `except Exception:` block anywhere in the code can accidentally swallow it: the exception propagates straight to the `try ... except` block in `main()`, passing through `curses.wrapper` so the terminal is restored before exiting.

### The Three `@dataclass` Models

The `@dataclass` decorator automatically generates `__init__`, string representation, and comparison methods from field names and types alone.

* **`CronEntry`**: represents a single job parsed from the crontab. It holds the original sequential `index`, the 5 cron fields (`minute`, `hour`, `dom`, `month`, `dow`), human-readable table labels (`ora_label`, `freq_label`), isolated command parts (`directory`, `script`, `executable`, `options`, `profile`, `redirect`), raw strings (`raw_cmd`, `raw_line`), and `sort_time: tuple[int, int, str]` used to sort jobs chronologically (Python compares tuples element by element: hour first, then minute, then text).
* **`ColorPalette`**: decorated with `@dataclass(frozen=True)`, making each instance **immutable** (once a theme is defined in `PALETTES`, no code can accidentally mutate its colors). It stores foreground/background colors for each section and two default boolean flags: `bold_sections = True` and `requires_256 = False`.
* **`Theme`**: stores precomputed integer `curses` attributes (e.g., `curses.color_pair(n) | curses.A_BOLD`), ready to be passed directly to drawing functions.

The `PALETTES` catalog is a list of 18 `ColorPalette` instances: the first 12 use universal 8-color constants (`curses.COLOR_CYAN`, `curses.COLOR_YELLOW`, etc.), while the last 6 (*Nord, Dracula, Gruvbox, Solarized, Pastello, Synthwave*) use numeric indices from `0` to `255` and set `requires_256=True`.

---

## 5. Sanitization and Color Theme Construction

Before any string reaches the terminal, and before `curses` applies colors, three safety and adaptation functions come into play.

### `sanitize_text(text)`

```python
def sanitize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text.replace("\x00", "").replace("\t", " ")
    return CTRL_CHARS_RE.sub("", cleaned)
```

In C, `ncurses` treats `\x00` as a string terminator: passing it from Python raises `ValueError: embedded null byte`. Likewise, a `\t` (tab) character distorts visual column widths, and an `\x1b[...` escape sequence embedded in a crontab comment or command could alter terminal colors (terminal injection). `sanitize_text` replaces tabs with single spaces and strips all control characters via `CTRL_CHARS_RE.sub("", cleaned)`.

### `available_palettes()` and `build_theme(...)`

`available_palettes()` uses `getattr(curses, "COLORS", 8)` to safely read how many colors the current terminal supports (defaulting to `8` if not yet populated) and returns a **list comprehension** that filters out `requires_256=True` themes on 8-color terminals.

`build_theme(has_colors, color_enabled, palette, default_bg)` translates a `ColorPalette` into a `Theme` object in four steps:

1. **Black & White mode or insufficient capacity**: if colors are disabled by the user (`b` or `--no-color`), unsupported by the terminal, or if `COLOR_PAIRS < 10` (9 pairs from `1` to `9` are required), it immediately returns a `Theme` built solely from monochrome attributes: `curses.A_BOLD`, `curses.A_REVERSE`, and `curses.A_DIM`.
2. **Color-pair initialization**: calls `curses.init_pair(id, fg, bg)` to map each ID from `1` to `9` to a `(foreground, background)` pair. The standard background uses `default_bg` (`-1` to preserve the terminal's native/transparent background, or `curses.COLOR_BLACK` on older terminals).
3. **Automatic contrast rule on the highlighted row**: checks whether `palette.sel_bg` is in `white_bgs = {curses.COLOR_WHITE, 15, 231, 255}` (white codes across both 8-color and 16/256-color palettes). It uses a **ternary conditional expression** (`curses.COLOR_BLACK if palette.sel_bg in white_bgs else curses.COLOR_WHITE`) to guarantee black text on white backgrounds and white text on any other colored background.
4. **Bitwise OR combination (`|`)**: combines the color pair with bold styling (`curses.color_pair(4) | sec_bold`). In `curses`, display attributes are integer bitmasks, so `|` merges flags without overwriting each other.

---

## 6. Input Acquisition (`read_lines`)

`read_lines(source: str | None) -> list[str]` handles three different input sources and enforces strict defensive checks on encoding, file descriptors, and timeouts.

### Case 1: Reading from a Pipe (`source == "-"`)

When you run `crontab -l | python3 cronlens.py -`, the Python process's standard input (`fd 0`) is attached to the pipe and closes as soon as the data stream ends. If `curses` tried to read keystrokes from `fd 0`, it would immediately hit EOF and hang or exit. The function solves this deterministically:

1. Immediately checks `sys.stdout.isatty()`: if `stdout` is also redirected to a file, it exits with code `1` before allocating memory to read `stdin`.
2. Opens the real interactive terminal device read-only via `tty_fd = os.open("/dev/tty", os.O_RDONLY)`.
3. Reads all bytes from the pipe via `sys.stdin.buffer.read()` (using `.buffer` for raw bytes) and decodes with `decode("utf-8", errors="replace")`. Passing `errors="replace"` substitutes any non-UTF-8 bytes (such as `latin-1` accented characters) with the Unicode replacement character instead of crashing with `UnicodeDecodeError`.
4. Calls `os.dup2(tty_fd, 0)`: this system call duplicates the terminal descriptor onto file descriptor `0` (`stdin`), giving `curses` a working interactive keyboard.
5. In the `finally:` block, always closes `tty_fd` with `os.close(tty_fd)` to prevent file descriptor leaks.

### Case 2: Reading from a File on Disk (`if source:`)

Opens the file read-only (`"r"`) using a `with open(...) as fh:` **context manager**, ensuring the file is automatically closed even if an exception occurs. It catches `FileNotFoundError`, `IsADirectoryError`, `PermissionError`, and generic `OSError` separately, printing a clear message to `sys.stderr` and exiting with `sys.exit(1)`.

### Case 3: Reading Directly via `crontab -l`

Runs the system command via `subprocess.run(["crontab", "-l"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CRONTAB_TIMEOUT_SEC)`. Passing an argument list (without `shell=True`) prevents any shell interpretation, while `timeout=10` raises `subprocess.TimeoutExpired` if the command hangs on PAM or a slow network filesystem.

---

## 7. Crontab Parsing (`split_executable_and_options`, `clean_command`, `parse_entries`)

This section converts raw lines into `CronEntry` objects ready for display and filtering.

### `split_executable_and_options(script_cmd)`

Uses `shlex.split(text)` to split the executable from its arguments while respecting quotes (e.g., `--opt 'a b'` stays a single argument rather than splitting on the space). Because a crontab can occasionally contain unbalanced quotes, the `try ... except ValueError:` block falls back to `text.split()`, ensuring a malformed line never crashes the application. The first token becomes `exe`, and `" ".join(tokens[1:])` rejoins the options.

### `clean_command(cmd)`

Applies the regex patterns from Section 3 in sequence to peel away boilerplate:

1. Extracts any leading `. $HOME/.bash_profile;` using `PROFILE_RE.match(working)` and slices it off with `working[prof_match.end():]`.
2. Extracts any trailing redirect using `REDIRECT_RE.search(working)` and trims the tail with `working[:red_match.start()]`.
3. Extracts the working directory from any `cd <dir> &&` or `cd <dir>;` prefix using `CD_RE.match(working)`.
4. Passes the remainder to `split_executable_and_options(script)`.

If any of these parts is absent, its default value remains `"-"`.

### `parse_entries(lines)`

Iterates over all lines after cleaning each one with `sanitize_text(line).strip()`. It skips empty lines, comments (`#`), and environment variable assignments (`ENV_VAR_RE`). The `idx` counter assigns each valid job its sequential `index` (allowing `"originale"` / original order to be restored even after sorting by time or directory). Two cron formats are handled:

* **Time macros (`@reboot`, `@daily`, `@hourly`, etc.)**: detected with `stripped.startswith("@")`, split into 2 parts using `split(None, 1)` (where `None` splits on any whitespace run and `1` limits to one split), and assigned `sort_time = (99, 99, when)` so they sort after timed jobs.
* **Standard 5-field expressions**: use `stripped.split(None, 5)` to produce 6 items (`minute`, `hour`, `dom`, `month`, `dow`, and the full `cmd` without splitting it further). If `minute` and `hour` are pure digits (`.isdigit()`), `ora_label` is formatted as zero-padded `HH:MM` (`f"{h_num:02d}:{m_num:02d}"`) and `sort_time = (h_num, m_num, "")`; otherwise (e.g., `*/15 *`) `sort_time = (98, 98, ora_label)`. For frequency, it compares the tuple `(dom, month, dow) == ("*", "*", "*")` directly to show `"ogni giorno"` instead of three asterisks.

---

## 8. `curses` Drawing Primitives and the Centered Detail Modal

Working with `curses` requires careful handling of screen edges: writing a single character past the last column or into the bottom-right corner cell raises `curses.error`. All drawing helpers in the script are built to prevent this.

### `truncate`, `safe_addnstr`, and `draw_box`

* **`truncate(text, width)`**: shortens a string if it exceeds `width` columns, appending an ellipsis `"…"` at the end.
* **`safe_addnstr(win, y, x, text, max_len, attr)`**: cleans text via `sanitize_text`, calls `win.addnstr(...)` (which automatically truncates to `max_len` characters), and catches `(curses.error, ValueError)` in case the window was resized mid-draw.
* **`draw_box(win, height, width, ascii_mode, attr)`**: draws the modal border using `╭─╮│╰─╯` or `+-|` when `ascii_mode` is active. On the bottom-right corner cell (`height - 1, width - 1`), it uses `win.insstr(...)` instead of `addnstr(...)`: in `curses`, normal writing to the bottom-right corner advances the virtual cursor off-screen and raises an error, whereas `insstr` inserts the character without moving the cursor.

### Cells, Dynamic Formatting, and Row Drawing (`row_cells`, `row_cell_attrs`, `compute_widths`, `format_row`, `draw_colored_row`)

`row_cells(entry, full_cron, raw_mode)` and `row_cell_attrs(full_cron, theme)` work as a pair: the first returns the cell strings (4 columns in compact view or 7 columns in `--full-cron`, replacing the directory with `"-"` in `raw_mode`), while the second returns the exact same number of color attributes so each column stays paired with its color.

`compute_widths(headers, rows, total_width)` computes column widths dynamically:

1. Finds the natural maximum width of each column using `max()` with **argument unpacking** `*(len(r[i]) for r in rows)`.
2. If all columns fit on screen (`sum(natural) <= usable`), all remaining space goes to the last column (command).
3. If the screen is narrower, it shrinks the last column down to a minimum of 16 characters first; if that is still not enough, it scales all columns proportionally while keeping at least 3 characters per column.

Once widths are computed, `format_row(cells, widths)` uses a **nested dynamic-width f-string**:

```python
return "  ".join(f"{truncate(val, w):<{w}}" for val, w in zip(cells, widths))
```

In `f"{truncate(val, w):<{w}}"`, the first `{...}` is the truncated value, while `:<{w}` sets left alignment (`<`) padded with spaces up to variable width `w`. `zip(cells, widths)` pairs each cell with its width. For unselected rows, `draw_colored_row` uses the same logic to print one cell at a time at coordinate `x` with its column color; for the highlighted row, `run_tui` builds a single string padded to the right edge (`line_str.ljust(max_x)`) using `theme.selected`.

### Centered Detail Modal (`draw_detail_modal`)

When the user opens a job's detail view, `draw_detail_modal` prepares 8 fields (`Data / Ora`, `Espressione`, `Directory`, `Comando`, `Opzioni`, `Ambiente`, `Redirect`, `Riga cron`), each paired with its section color. It uses `textwrap.wrap(val, width=val_w, break_long_words=True, break_on_hyphens=False)` to wrap long values cleanly, calculates the required height (`modal_h`), and centers the modal relative to `max_y` and `max_x`.

It creates a temporary subwindow with `win = curses.newwin(...)` inside a `try ... finally: del win` block and calls `win.noutrefresh()` (not `refresh()`): this writes the modal to `curses`' virtual screen buffer so `curses.doupdate()` can flush both the main table and the modal to the terminal in a single flicker-free update.

---

## 9. The Interactive Core (`read_key` and `run_tui`)

### Unicode Key Reading (`read_key`)

`read_key(stdscr)` uses `stdscr.get_wch()` instead of the older `getch()`. The difference is essential for live filtering: `getch()` only returns 1-byte numeric codes, whereas `get_wch()` returns a Python `str` directly for typed characters (including UTF-8 accented letters like `à`, `è`, `ò`) and an `int` for special keys like arrows, `F5`, or `KEY_RESIZE`. Control characters below `32` (such as `Enter`, `Esc`, `Ctrl+C` = `3`, `Ctrl+L` = `12`) and `\x7f` (`Backspace`) are normalized to integer codes for consistent handling.

### Theme Cache, Filtering, Sorting, and Pagination in `run_tui`

Upon entering `run_tui`, the script enables `stdscr.keypad(True)` (to decode arrow keys and `F5`) and initializes colors with `curses.start_color()` and `curses.use_default_colors()` (assigning `-1` to `default_bg` to respect the native terminal/SecureCRT background).

Inside `while True:`, each iteration runs four steps:

1. **Theme cache (`cached_theme_key`)**: compares `(color_enabled, palette_idx)` with the previous value. Calls `build_theme(...)` only when the user changed the theme, toggled Black & White, or forced a redraw, avoiding redundant color-pair reinitialization on every keystroke.
2. **Dynamic filtering and sorting**: filters `entries` by checking whether lowercase search string `q` appears in directory, script, raw command, time, or frequency. Then sorts `visible` via `.sort(key=lambda e: ...)` according to the active mode (`originale`, `orario`, or `directory`).
3. **Minimum window guard and scrolling (`offset`)**: if the terminal shrinks below `6` rows or `24` columns (`if max_y < 6 or max_x < 24:`), it displays `"Finestra troppo piccola"` without raising drawing errors while still accepting `q`, `Ctrl+L`, `F5`, and `KEY_RESIZE`. At normal sizes, it clamps `selected` within `[0, len(visible) - 1]` and updates `offset` (the top visible row) whenever the cursor moves past `list_height`.
4. **Drawing and double buffering**: renders header, table, footer, and (if `show_modal` is active) the detail modal, calling `stdscr.noutrefresh()` followed by `curses.doupdate()`.

### Input State Machine and Redraw (`Ctrl+L` / `F5`)

After `key = read_key(stdscr)`, key handling follows a strict four-tier priority:

1. **Emergency exit and global redraw**: if `key in (-1, 3)` (read error, EOF, or `Ctrl+C`), breaks out of the loop. If `key in (curses.KEY_RESIZE, 12, curses.KEY_F5)` (window resize, `Ctrl+L` = `12`, or `F5`), updates terminal dimensions via `curses.update_lines_cols()` and sets `stdscr.clearok(True)`. On `Ctrl+L` or `F5`, it also calls `stdscr.clear()` and resets `cached_theme_key = None`, forcing the next iteration to wipe the screen and reinitialize all color pairs from scratch.
2. **Modal state (`if show_modal:`)**: handles `Esc`, `Enter`, `Space`, or `q` to close the modal; `↑`/`↓` or `j`/`k` to step through jobs while keeping the modal open; `b` and `c`/`C` to change themes live.
3. **Filter state (`if filtering:`)**: `Esc` clears the filter and exits typing mode; `Enter` confirms and keeps the active filter; `Backspace` removes the last character via `filter_text[:-1]`; any printable character (`key.isprintable()`) is appended to `filter_text`.
4. **Main list state**: handles navigation (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g` for top, `G` for bottom), view toggles (`f`, `r`, `s`, `b`, `c`/`C`), entering filter mode (`/`), and opening the detail modal (`Enter`/`Space`).

---

## 10. Startup, POSIX Signals, and Safe Shutdown (`main`)

`main()` coordinates startup, parses CLI flags, and guarantees that the terminal is always returned intact to the calling shell:

1. **Real encoding detection**: calls `locale.setlocale(locale.LC_ALL, "")` to read session environment variables (`LANG`, `LC_ALL`), then queries `locale.nl_langinfo(locale.CODESET)` for the effective character set (e.g., `UTF-8` or `ANSI_X3.4-1968` when `LANG=C`). If `"utf"` is absent (or `--ascii` was passed), it sets `ascii_mode = True`.
2. **Argument parsing (`argparse`)**: `parser.add_argument("source", nargs="?")` defines an optional positional argument (`nargs="?"` means 0 or 1 value). `--raw`, `--full-cron`, `--ascii`, and `--no-color` use `action="store_true"`, becoming booleans (`True` if present, `False` if omitted) with hyphens converted to underscores (`args.full_cron`, `args.no_color`).
3. **Pre-checks and TTY validation**: loads and parses jobs before starting `curses`. If the crontab is empty, prints a notice and exits with `0`; if `sys.stdout.isatty()` is false, exits with `1` before touching the terminal.
4. **`SIGTERM` and `SIGHUP` handler registration**: saves previous handlers in `prev_handlers` and registers `_handle_signal`, which raises `_SignalExit(signum)`. The `finally:` block restores the original handlers on exit.
5. **`curses.wrapper(...)` guard**: wraps `run_tui` in a protected environment. Any exit path (normal `q`, `Ctrl+C`, `SIGTERM`, `SIGHUP`, or an unexpected error) triggers `curses.wrapper`'s automatic cleanup, restoring cursor visibility, key echo, and normal terminal mode.

The final `if __name__ == "__main__": main()` guard ensures `main()` only runs when the script is executed directly, allowing helper functions (`parse_entries`, `clean_command`, etc.) to be imported cleanly by external test scripts.

---

## 11. Practical Cookbook for Manual Customization

The table below shows the exact place in `cronlens.py` to edit for the most common customizations.

| Customization goal | Exact location in code | What to change |
|---|---|---|
| Change a theme's colors or add a new one | `PALETTES` list | Duplicate a `ColorPalette(...)` block, changing `name` and `*_fg` / `sel_bg` values. Set `requires_256=True` for 256-color palettes. |
| Set a different default theme at startup | `run_tui`, line `palette_idx = 0` | Replace `0` with the desired index in `PALETTES` (e.g., `1` for *Oceano*), or move your preferred theme to the top of `PALETTES`. |
| Strip a profile prefix other than `.bash_profile` | `PROFILE_RE` constant | Update the regex, e.g. `r"^(\.\s+(?:\$HOME|~)/\.(?:bash_profile|profile|kshrc))\s*;\s*"` to include `.profile` or `.kshrc`. |
| Change the `"ogni giorno"` label | `parse_entries`, line `freq_label = ...` | Replace `"ogni giorno"` with your preferred text (e.g., `"daily"`). |
| Add or reorder fields in the detail modal | `draw_detail_modal`, `fields` list | Add, remove, or reorder `(label, value, theme_color)` tuples in `fields`. |
| Adjust the `crontab -l` timeout | `CRONTAB_TIMEOUT_SEC = 10` constant | Increase or decrease the integer value in seconds. |
| Add or remap a keyboard shortcut | `if show_modal:` and `elif key == ...:` chains in `run_tui` | Add an `elif key == "<key>":` branch, and also add it inside `if show_modal:` if it should work while the modal is open. |

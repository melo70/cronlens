<p align="center">
  <img src="https://raw.githubusercontent.com/melo70/cronlens/main/assets/logo.png" alt="cronlens — Read-Only Crontab TUI" width="640" />
</p>

<p align="center">
  <strong>A zero-dependency, btop-inspired, read-only-by-default terminal UI (<code>curses</code>) &amp; CLI to inspect, filter, sort, back up, recover, and audit <code>crontab</code> jobs cleanly.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v2.0.2-89b4fa?style=flat-square&labelColor=1e1e2e" alt="Version v2.0.2" />
  <img src="https://img.shields.io/badge/python-3.7%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.7+" />
  <img src="https://img.shields.io/badge/dependencies-zero-a6e3a1?style=flat-square&labelColor=1e1e2e" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/mode-read--only%20default-89dceb?style=flat-square&labelColor=1e1e2e" alt="Read-Only Default" />
  <img src="https://img.shields.io/badge/license-GPL--3.0-f9e2af?style=flat-square&labelColor=1e1e2e" alt="License GPL-3.0" />
  <a href="https://pypi.org/project/cronlens/"><img src="https://img.shields.io/pypi/v/cronlens?style=flat-square&color=fabd2f&labelColor=1e1e2e" alt="PyPI Version" /></a>
  <a href="https://github.com/melo70/cronlens/releases"><img src="https://img.shields.io/github/v/release/melo70/cronlens?style=flat-square&color=89b4fa&labelColor=1e1e2e" alt="Latest Release" /></a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/melo70/cronlens/main/assets/demo.gif" alt="Interactive demo of cronlens showing CLI theme previews, navigation, detail modal with Next run countdown, theme picker, backups & diff, audit log, interactive help, and JSON export" width="800" />
</p>

---

## Why cronlens?

Raw `crontab -l` output quickly becomes hard to scan when every line is packed with `. $HOME/.bash_profile;` prefixes, `cd ... &&` directory changes, flags, and output redirects (`>/dev/null 2>&1`).

**`cronlens` (`v2.0.2`)** parses your crontab in memory (strictly read-only by default), renders a **`btop`-inspired multi-panel dashboard** with declarative layout presets, strips boilerplate into structured columns, computes human-readable schedules and `Next run` countdowns, and adds Git-free local snapshot versioning, safe recovery, and persistent audit logging — packaged as a modular, zero-dependency Python standard library package driven by external JSON definitions.

---

## Features

* **Zero external dependencies & modular OOP architecture**: Clean Python standard library package (`cronlens/core`, `cronlens/services`, `cronlens/ui`, `cronlens/definitions`) using Registry, Composite, Factory, Strategy, Command, Observer, and Facade patterns — runnable via `cronlens`, `python3 -m cronlens`, or `python3 cronlens.py`.
* **No hard-coding — External JSON definitions**: Security limits/regexes, all 18 color palettes, `btop` layout presets, keybindings, 22 interactive help topics, and Unicode/ASCII UI glyphs live in `cronlens/definitions/*.json` and can be safely overridden per user under `~/.config/cronlens/definitions/` (symlink-safe, memory-bounded).
* **`btop`-inspired multi-panel dashboard & switchable presets (`p` / `P`, `--preset`)**: Includes a 24-hour schedule load histogram + nested `Next Up` health box (`timeline`), live selected job breakdown (`inspector`), live sensitive environment & backup/audit panel (`env & audit`), and a `proc`-style `jobs` table with right-border scrollbar, hotkey border tabs, live clock, and theme-aware alternating zebra rows — plus `split`, `timeline`, and `classic` presets (automatic narrow-terminal fallback).
* **Wide Python compatibility**: Runs on **Python 3.7+** (including **Python 3.9** on enterprise Linux distributions such as RHEL 9).
* **Smart command cleanup, `#` order column & adaptive views**: Displays each job's original 1-based `crontab -l` sequence number (`#`) as the first column (preserving original numbering even when sorted by time or directory), separates `.bash_profile` sourcing, `cd <dir> &&` working directories, executables, options/flags, and output redirects (`r`), and switches cleanly between compact and 5-field (`MIN HOUR DOM MON DOW`) layouts (`f`) — even on narrow terminals.
* **Real-time external change popup & TUI version banner**: Displays `cronlens v2.0.2` in the top panel border and automatically monitors watched files (every `1s`) or live `crontab -l` (every `10s`, with exponential backoff up to `60s` on errors) with zero flicker, opening a centered notification popup with a diff preview (`Enter`/`r` to reload live, `Esc`/`i` to ignore) whenever the crontab changes externally.
* **System crontab & JSON export**: Inspect 6-field system crontabs (`/etc/crontab`, `/etc/cron.d/*`) with `--system` (`USER` column), or export structured JSON (jobs, schedules, `human`, `next_run`, env vars, comments, skipped lines) without a TTY via `--json`.
* **Structured Job Details modal with `btop` dividers & row navigation**: Press `Enter` or `Space` to inspect a dedicated header (`Job #N` + comment, or an italic tip if no comment is present) above a `btop`-divided (`│`) specification table (`Schedule`, `Summary`, live `Next run`, `Expression`, `User`, `Directory`, `Command`, `Options`, `Environment`, `Redirect`, `Cron line`) with `↑`/`↓` row navigation and `←`/`→` job switching.
* **Crontab environment & malformed-line audit (`e`)**: Surfaces `KEY=VALUE` directives (`SHELL`, `PATH`, `MAILTO`, `LD_PRELOAD`, `BASH_ENV`, etc.) with an `env: N!` header badge and scrollable modal, plus a `skipped: N!` badge for malformed lines.
* **18 built-in color themes, live Theme Picker (`t`) & `--list-themes`**: Browse 12 universal 8-color palettes and 6 extended 256-color palettes with live preview in the TUI (`t`) or ANSI color previews on the CLI (`--list-themes`), quick-cycle (`c` / `C`), or toggle Black & White (`b`).
* **Git-free local backup, diff & safe recovery (`S` / `v`, `--backup` / `--diff` / `--restore`)**: Store immutable, SHA-256 verified snapshots under `~/.local/state/cronlens/backups/` with automatic deduplication, retention, colored unified diffs, automatic **pre-restore safety backups**, and recovery even after an accidental `crontab -r`.
* **Persistent user & recovery audit log (`l`, `--log` / `--show-log`)**: Sanitized, size-rotating, append-only audit trail (`0600`) recording every backup, diff, restore (including cancellations and pre-restore IDs), config save, export, and session — inspectable from both CLI and a read-only TUI modal.
* **Interactive Help menu with practical examples (`?` / `h`)**: Cursor-navigable Help catalog where pressing `Enter` (or double-clicking) opens an extended `Overview`, related `CLI / Config` flags, and 2–3 practical examples for every shortcut.
* **Native TUI mouse support (`--no-mouse`)**: Left-click rows/themes/backups/help items, double-click to open details/diff or apply themes, scroll with the wheel, and click outside modals to close.
* **Interactive UTF-8 filtering & sorting**: Filter live across directory, command, time, frequency, cron expression, human summary, comments, and username (`/`), and cycle sort order between `original`, `time`, and `directory` (`s`).
* **Production & security hardened**:
  * 10-second timeout and incremental `10 MiB` memory cap on `crontab -l` (`Popen`, preferring `/usr/bin:/bin`) to prevent hangs and OOM.
  * Strict LF (`\n`) line splitting and shell-safe command cleanup (excluding `%` and shell metacharacters) so hidden or chained commands cannot be masked.
  * Full C0/C1/BiDi/zero-width terminal sanitization across TUI, `stderr`, and audit logs.
  * Atomic, symlink-safe writes (`0700` dir / `0600` file, `fsync` + `os.replace`) for `config.ini`, backups, and audit logs, with strict absolute XDG validation.
  * Clean terminal restoration on `SIGINT`, `SIGTERM`, and `SIGHUP`, dead-PTY spin-loop protection (never pegs 100% CPU on dropped SSH sessions), minute-cached `Next Up` scheduling, reverse-seek `O(1)` audit tailing, `O(N)` large-crontab diff fallback, crash-proof JSON override validation, `Ctrl+L`/`F5` full redraw, and automatic ASCII border fallback (`+-|`) on legacy/non-UTF-8 terminals (`TERM=vt100`, `LANG=C`).

---

## Requirements & Installation

* **OS**: Linux / macOS / Unix with `curses` support
* **Python**: `3.7` or newer (works with system Python or any user-installed `python3` in `PATH`, zero external packages)

### User-Level Installation (No `root` / No `sudo` — Recommended for Production)

In restricted production environments where system-wide software installation is blocked or requires change approval, `cronlens` can be installed entirely inside a personal or application user's `$HOME` — with no `root` privileges and no external packages required on the target host.

1. Transfer the repository (or tarball) to the server via `scp`/`sftp`, or clone it directly:

```bash
git clone https://github.com/melo70/cronlens.git ~/.local/share/cronlens
```

2. Install the user launcher and manual pages in your home directory (or run `pip install --user --no-build-isolation --no-deps .` if `pip` is available):

```bash
mkdir -p ~/.local/bin ~/.local/share/man/man1 ~/.local/share/man/man5
ln -sf ~/.local/share/cronlens/cronlens.py ~/.local/bin/cronlens
chmod 700 ~/.local/share/cronlens/cronlens.py
cp ~/.local/share/cronlens/man/cronlens.1 ~/.local/share/man/man1/cronlens.1
cp ~/.local/share/cronlens/man/cronlens.5 ~/.local/share/man/man5/cronlens.5
```

3. Ensure `~/.local/bin` and `~/.local/share/man` are in your shell startup file (`~/.bash_profile`, `~/.bashrc`, or `~/.profile`):

```bash
export PATH="$HOME/.local/bin:$PATH"
export MANPATH="$HOME/.local/share/man:"
```

> **Note on `MANPATH`:** keep the trailing colon (`:`) so `man` searches `~/.local/share/man` first while preserving all system man paths.
>
> **Note on user-installed Python:** `cronlens` uses `#!/usr/bin/env python3`, so it automatically picks up a user-level `python3` (e.g., under `~/bin`, `~/.local/bin`, or `pyenv`) as long as its directory appears earlier in `PATH`. You can also invoke it explicitly via `python3 -m cronlens`.

After reloading your shell (`source ~/.bash_profile`), both `cronlens` and `man cronlens` work without `sudo`.

### Zero-Install (Drop-In Usage)

Run directly from the repository directory without modifying `PATH` or `MANPATH`:

```bash
python3 cronlens.py
python3 -m cronlens
man ./man/cronlens.1   # preview manual page without installing
```

### System-Wide Installation (Optional, Requires `sudo`)

```bash
sudo pip install --no-deps .
sudo mandb
```

---

## Usage

```bash
# Read directly from current user's crontab (crontab -l)
python3 cronlens.py

# Read from a local file
python3 cronlens.py sample_crontab.txt

# Try the 1,000-job enterprise showcase (24h histogram, Next Up queue, instant / filter)
python3 cronlens.py sample_crontab_1000.txt --preset btop

# Read from stdin pipe (requires an interactive /dev/tty)
crontab -l | python3 cronlens.py -

# CLI options
python3 cronlens.py --preset btop         # Choose btop dashboard preset (btop | split | timeline | classic)
python3 cronlens.py --theme Nord          # Start with a specific color theme
python3 cronlens.py --list-themes         # List all themes with live ANSI color preview
python3 cronlens.py --full-cron           # Start in 5-field cron view (--compact to override)
python3 cronlens.py --raw                 # Show uncleaned commands (--clean to override)
python3 cronlens.py --no-color            # Start in Black & White mode (--color to override)
python3 cronlens.py --ascii               # Force ASCII borders (--unicode to override)
python3 cronlens.py --sort time           # Set initial sort (original | time | directory)
python3 cronlens.py --no-mouse            # Disable TUI mouse capture (--mouse to override)
python3 cronlens.py --json                # Export crontab as JSON (no TTY required)
python3 cronlens.py --system /etc/crontab # Inspect 6-field system crontabs (USER column)
python3 cronlens.py --backup -m "pre-rel" # Create a Git-free SHA-256 crontab snapshot
python3 cronlens.py --list-backups        # List saved snapshots (also supports --json)
python3 cronlens.py --diff <ID>           # Diff snapshot against live crontab (or <ID1> <ID2>)
python3 cronlens.py --restore <ID>        # Restore snapshot (auto pre-restore backup; --dry-run / --yes)
python3 cronlens.py --log --tail 30       # View recent user/backup/recovery audit log (--json supported)
python3 cronlens.py --config ./my.ini     # Use a custom config file
python3 cronlens.py --version             # Print version and exit
```

---

## Configuration File (`config.ini`)

You can save your preferred startup settings in `~/.config/cronlens/config.ini` (respects `$XDG_CONFIG_HOME`, or falls back to `~/.cronlens.ini`).

The easiest way to create it is to adjust your view, sort order, and theme inside `cronlens` and press **`w`** to save your current preferences automatically. You can also copy [`sample_config.ini`](https://github.com/melo70/cronlens/blob/main/sample_config.ini) and edit it manually (full reference in `man 5 cronlens`):

```ini
[ui]
# Color theme name (run 'cronlens --list-themes' to see all 18 palettes)
theme = Nord

# Enable colors on startup (true / false)
color = true

# Border style: auto | ascii | unicode
borders = auto

# btop dashboard layout preset: btop | split | timeline | classic
preset = btop

# Initial table layout: compact | full
view = compact

# Show uncleaned raw commands on startup (true / false)
raw = false

# Initial sort order: original | time | directory
sort = time

# Enable mouse click & wheel support in TUI (true / false)
mouse = true

[backup]
# Directory for Git-free SHA-256 crontab snapshots (default: ~/.local/state/cronlens/backups)
# dir = ~/.local/state/cronlens/backups
keep = 50

[audit]
# Path to persistent append-only audit log (default: ~/.local/state/cronlens/audit.log)
# log_file = ~/.local/state/cronlens/audit.log
enabled = true
max_bytes = 5242880
verbose = false
```

**Precedence**: `defaults < config.ini < CLI flags` (CLI options always override the config file for one-off runs).

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `↑` / `↓` or `j` / `k` | Move selection (navigate rows in table, Help & Job Details; scroll in other modals) |
| `←` / `→` or `[` / `]` | Switch previous / next job while inside the Job Details modal |
| `p` / `P` | Cycle `btop` layout presets forward / backward (`btop` → `split` → `timeline` → `classic`) |
| `PgUp` / `PgDn` | Scroll one page up / down (also scrolls inside modals) |
| `g` / `G` | Jump to top / bottom (also inside modals) |
| `Enter` / `Space` | Open centered detail modal (`Esc`, `Enter`, or `q` to close) |
| `/` | Interactive filter across dir, command, time, cron expression, and comments (`Enter` keep, `Esc` clear) |
| `s` | Cycle sort order (`original` → `time` → `directory`) |
| `S` | Create an immediate local backup snapshot of the current crontab |
| `v` / `V` | Open Backups & Versioning modal (`n` new, `d`/`Enter` diff, `R` + `Y` guided restore) |
| `l` / `L` | Open read-only Audit Log modal (`r` refresh, newest entries first) |
| `f` | Toggle compact view / 5-field cron view |
| `r` | Toggle cleaned command / raw command |
| `e` | Inspect crontab environment variables (`SHELL`, `PATH`, etc.) |
| `t` | Open interactive color theme picker with live preview (`Enter` apply, `Esc` cancel) |
| `b` | Toggle Black & White mode |
| `c` / `C` | Cycle color theme forward / backward |
| `w` | Save current preferences to `config.ini` |
| `?` / `h` | Open interactive Help menu (`Enter` on any item for extended details, CLI/config refs & examples) |
| `Mouse` | Left-click row/theme/backup/help, double-click details/apply, wheel scroll, outside-click close |
| `Ctrl+L` / `F5` | Force full screen redraw and color reinitialization |
| `q` | Quit |

---

## Testing

Run the zero-dependency `unittest` regression and security test suite:

```bash
python3 -m unittest -v test_cronlens.py
```

---

## Documentation

For a line-by-line walkthrough of the architecture, `curses` rendering, signal handling, and customization recipes:

* **English**: [Code Guide (`docs/code-guide-cronlens.md`)](https://github.com/melo70/cronlens/blob/main/docs/code-guide-cronlens.md)
* **Italiano**: [Guida al codice (`docs/guida-al-codice-cronlens.md`)](https://github.com/melo70/cronlens/blob/main/docs/guida-al-codice-cronlens.md)

For the static security audit report, severity breakdown, and applied remediations:

* **English**: [Security Audit (`docs/SECURITY_AUDIT.md`)](https://github.com/melo70/cronlens/blob/main/docs/SECURITY_AUDIT.md)
* **Italiano**: [Security Audit (`docs/SECURITY_AUDIT.it.md`)](https://github.com/melo70/cronlens/blob/main/docs/SECURITY_AUDIT.it.md)

For the post-`v1.1.0` code review, open findings, and prioritized improvement plan:

* **English**: [Code Review (`docs/CODE_REVIEW.md`)](https://github.com/melo70/cronlens/blob/main/docs/CODE_REVIEW.md)
* **Italiano**: [Code Review (`docs/CODE_REVIEW.it.md`)](https://github.com/melo70/cronlens/blob/main/docs/CODE_REVIEW.it.md)

For the incremental improvement checklist and planned features:

* **English**: [Roadmap (`docs/ROADMAP.md`)](https://github.com/melo70/cronlens/blob/main/docs/ROADMAP.md)
* **Italiano**: [Roadmap (`docs/ROADMAP.it.md`)](https://github.com/melo70/cronlens/blob/main/docs/ROADMAP.it.md)

For offline Unix/Linux reference:

* **English (`cronlens(1)` & `cronlens(5)`)**: [`man/cronlens.1`](https://github.com/melo70/cronlens/blob/main/man/cronlens.1) · [`man/cronlens.5`](https://github.com/melo70/cronlens/blob/main/man/cronlens.5) (`man ./man/cronlens.1`, `man ./man/cronlens.5`)
* **Italiano (`cronlens(1)` & `cronlens(5)`)**: [`man/it/cronlens.1`](https://github.com/melo70/cronlens/blob/main/man/it/cronlens.1) · [`man/it/cronlens.5`](https://github.com/melo70/cronlens/blob/main/man/it/cronlens.5) (`man ./man/it/cronlens.1`, `man ./man/it/cronlens.5`)
* **Sample configuration**: [`sample_config.ini`](https://github.com/melo70/cronlens/blob/main/sample_config.ini)

---

## Changelog

See [docs/CHANGELOG.md](https://github.com/melo70/cronlens/blob/main/docs/CHANGELOG.md) for the full version history.

---

## Author & License

Created by **Carmelo Gargano** (`melo70`).

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](https://github.com/melo70/cronlens/blob/main/LICENSE) file for details.

---

## Topics

`crontab` `cron` `tui` `curses` `python` `cli` `linux` `sysadmin` `terminal` `zero-dependencies`

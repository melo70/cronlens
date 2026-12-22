# cronlens

A zero-dependency, read-only terminal UI (`curses`) to inspect, filter, sort, and explore `crontab` jobs cleanly.

`crontab` · `cron` · `tui` · `curses` · `python` · `cli` · `linux` · `sysadmin` · `terminal` · `zero-dependencies`

<p align="center">
  <img src="./assets/demo.gif" alt="Interactive demo of cronlens showing navigation, detail modal, filtering, sorting, and theme cycling" width="800" />
</p>

---

## Why cronlens?

Raw `crontab -l` output quickly becomes hard to scan when every line is packed with `. $HOME/.bash_profile;` prefixes, `cd ... &&` directory changes, flags, and output redirects (`>/dev/null 2>&1`).

**`cronlens`** parses your crontab in memory (strictly read-only), strips boilerplate into structured columns, and lets you inspect every job in a clean table or a centered detail modal — using only the Python standard library.

---

## Features

* **Zero external dependencies**: Single-file Python script using only the standard library (`curses`, `shlex`, `re`, `argparse`, `subprocess`).
* **Wide Python compatibility**: Runs on **Python 3.7+** (including **Python 3.9** on enterprise Linux distributions such as RHEL 9).
* **Smart command cleanup**: Automatically separates `.bash_profile` sourcing, `cd <dir> &&` working directories, executables, options/flags, and output redirects (toggleable anytime with `r`).
* **Compact & 5-field cron views**: Switch between a human-friendly `HH:MM` + frequency view and the classic 5-field (`MIN HOUR DOM MON DOW`) layout (`f`).
* **Centered detail modal**: Press `Enter` or `Space` to inspect a job's full breakdown (schedule, expression, directory, executable, options, environment, redirect, and original raw line) with automatic word wrapping.
* **Crontab environment inspector (`e`)**: Surfaces `KEY=VALUE` directives (`SHELL`, `PATH`, `MAILTO`, `LD_PRELOAD`, `BASH_ENV`, etc.) with an `env: N` header badge and a dedicated modal that flags execution-sensitive variables.
* **18 built-in color themes + B&W mode**: Cycle through 12 universal 8-color palettes and 6 extended 256-color palettes (`c` / `C`), or toggle instant Black & White (`b`), with automatic high-contrast text on the highlighted row.
* **Interactive UTF-8 filtering & sorting**: Filter live across directory, command, time, or frequency (`/`), and cycle sort order between original, schedule time, and directory (`s`).
* **Production & security hardened**:
  * 10-second timeout on `crontab -l` (preferring system paths `/usr/bin:/bin`) to prevent hangs on PAM/NIS stalls.
  * Strict LF (`\n`) line splitting and shell-safe command cleanup so hidden or chained commands cannot be masked in the cleaned view.
  * Full C0/C1/BiDi/zero-width terminal sanitization across both the TUI and `stderr` output.
  * Bounded input reads (`10 MiB` crontab / `1 MiB` config) to prevent OOM on oversized files or special devices.
  * Atomic, symlink-safe `config.ini` saves with restrictive permissions (`0700` dir / `0600` file) and strict absolute `XDG_CONFIG_HOME` validation.
  * Clean terminal restoration on `SIGINT`, `SIGTERM`, and `SIGHUP`.
  * Early TTY checks when piping via `stdin` (`-`).
  * Full screen redraw and color-pair reinitialization (`Ctrl+L` or `F5`), useful when switching terminal profiles in SSH clients like SecureCRT.
  * Automatic ASCII border fallback (`+-|`) on non-UTF-8 / legacy terminals (`TERM=vt100`, `LANG=C`).

---

## Requirements & Installation

* **OS**: Linux / macOS / Unix with `curses` support
* **Python**: `3.7` or newer

Download `cronlens.py` and make it executable:

```bash
curl -O https://raw.githubusercontent.com/melo70/cronlens/main/cronlens.py
chmod +x cronlens.py
```

*(Optional)* Move it to a directory in your `PATH`:

```bash
mv cronlens.py ~/.local/bin/cronlens
```

*(Optional)* Install the Unix manual page (`man cronlens`):

```bash
# User-local install (no sudo required)
mkdir -p ~/.local/share/man/man1
cp man/cronlens.1 ~/.local/share/man/man1/cronlens.1

# Or system-wide install
sudo install -D -m 644 man/cronlens.1 /usr/local/share/man/man1/cronlens.1
sudo mandb
```

You can also preview the man page directly without installing:

```bash
man ./man/cronlens.1
```

---

## Usage

```bash
# Read directly from current user's crontab (crontab -l)
python3 cronlens.py

# Read from a local file
python3 cronlens.py sample_crontab.txt

# Read from stdin pipe (requires an interactive /dev/tty)
crontab -l | python3 cronlens.py -

# CLI options
python3 cronlens.py --theme Nord          # Start with a specific color theme
python3 cronlens.py --full-cron           # Start in 5-field cron view
python3 cronlens.py --raw                 # Show uncleaned commands
python3 cronlens.py --no-color            # Start in Black & White mode
python3 cronlens.py --ascii               # Force ASCII borders (+-|)
python3 cronlens.py --config ./my.ini     # Use a custom config file
```

---

## Configuration File (`config.ini`)

You can save your preferred startup settings in `~/.config/cronlens/config.ini` (respects `$XDG_CONFIG_HOME`, or falls back to `~/.cronlens.ini`).

The easiest way to create it is to adjust your view, sort order, and theme inside `cronlens` and press **`w`** to save your current preferences automatically. You can also edit it manually:

```ini
[ui]
# Color theme name (e.g. Classic, Ocean, Nord, Dracula, Gruvbox, Solarized)
theme = Nord

# Enable colors on startup (true / false)
color = true

# Border style: auto | ascii | unicode
borders = auto

# Initial table layout: compact | full
view = compact

# Show uncleaned raw commands on startup (true / false)
raw = false

# Initial sort order: original | time | directory
sort = time
```

**Precedence**: `defaults < config.ini < CLI flags` (CLI options always override the config file for one-off runs).

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `↑` / `↓` or `j` / `k` | Move selection (also works inside the detail modal) |
| `PgUp` / `PgDn` | Scroll one page up / down |
| `g` / `G` | Jump to first / last job |
| `Enter` / `Space` | Open centered detail modal (`Esc`, `Enter`, or `q` to close) |
| `/` | Interactive filter (press `Enter` to keep, `Esc` to clear) |
| `s` | Cycle sort order (`original` → `time` → `directory`) |
| `f` | Toggle compact view / 5-field cron view |
| `r` | Toggle cleaned command / raw command |
| `e` | Inspect crontab environment variables (`SHELL`, `PATH`, etc.) |
| `b` | Toggle Black & White mode |
| `c` / `C` | Cycle color theme forward / backward |
| `w` | Save current preferences to `config.ini` |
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

* **English**: [Code Guide (`code-guide-cronlens.md`)](./code-guide-cronlens.md)
* **Italiano**: [Guida al codice (`guida-al-codice-cronlens.md`)](./guida-al-codice-cronlens.md)

For the static security audit report, severity breakdown, and applied remediations:

* **English**: [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md)
* **Italiano**: [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md)

For offline Unix/Linux reference:

* **Manual page**: [`man/cronlens.1`](./man/cronlens.1) (`man ./man/cronlens.1`)

---

## Changelog

See [CHANGELOG.md](./CHANGELOG.md) for the full version history.

---

## Author & License

Created by **Carmelo Gargano** (`melo70`).

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](./LICENSE) file for details.

---

## Topics

`crontab` `cron` `tui` `curses` `python` `cli` `linux` `sysadmin` `terminal` `zero-dependencies`

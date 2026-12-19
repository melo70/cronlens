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
* **18 built-in color themes + B&W mode**: Cycle through 12 universal 8-color palettes and 6 extended 256-color palettes (`c` / `C`), or toggle instant Black & White (`b`), with automatic high-contrast text on the highlighted row.
* **Interactive UTF-8 filtering & sorting**: Filter live across directory, command, time, or frequency (`/`), and cycle sort order between original, schedule time, and directory (`s`).
* **Production-hardened**:
  * 10-second timeout on `crontab -l` to prevent hangs on PAM/NIS stalls.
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
curl -O https://raw.githubusercontent.com/<your-user>/cronlens/main/cronlens.py
chmod +x cronlens.py
```

*(Optional)* Move it to a directory in your `PATH`:

```bash
mv cronlens.py ~/.local/bin/cronlens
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
python3 cronlens.py --full-cron   # Start in 5-field cron view
python3 cronlens.py --raw         # Show uncleaned commands
python3 cronlens.py --no-color    # Start in Black & White mode
python3 cronlens.py --ascii       # Force ASCII borders (+-|)
```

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
| `b` | Toggle Black & White mode |
| `c` / `C` | Cycle color theme forward / backward |
| `Ctrl+L` / `F5` | Force full screen redraw and color reinitialization |
| `q` | Quit |

---

## Recording the Demo GIF

The repository includes `demo.tape` and `sample_crontab.txt` to reproduce the demo GIF using [VHS](https://github.com/charmbracelet/vhs):

```bash
mkdir -p assets
vhs validate demo.tape
vhs demo.tape
```

If you prefer not to install VHS locally, you can run it via Docker:

```bash
docker run --rm -v "$PWD":/vhs ghcr.io/charmbracelet/vhs demo.tape
```

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](./LICENSE) file for details.

---

## Topics

`crontab` `cron` `tui` `curses` `python` `cli` `linux` `sysadmin` `terminal` `zero-dependencies`

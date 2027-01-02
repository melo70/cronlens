# Complete Code Guide to `cronlens`

*Language: **English** · [Italiano](./guida-al-codice-cronlens.md)*

**Documented version:** `v2.0.2`  
**Related documents:** [Roadmap (`ROADMAP.md`)](./ROADMAP.md) · [Code Review (`CODE_REVIEW.md`)](./CODE_REVIEW.md) · [Security Audit (`SECURITY_AUDIT.md`)](./SECURITY_AUDIT.md) · [Changelog (`CHANGELOG.md`)](./CHANGELOG.md)

This document explains the modular object-oriented architecture, design patterns, external JSON definitions, `btop`-inspired multi-panel TUI, and production SRE safeguards of `cronlens`. Its goal is twofold: to provide a deep understanding of how a production-hardened, zero-dependency `curses` package works, and to show you exactly where to make changes (mostly via JSON definitions rather than code) without introducing regressions.

---

## 1. Modular OOP Package Architecture & Design Patterns

Since `v2.0.0`, `cronlens` is organized as a zero-dependency **Python 3.7+** package (`cronlens/`) with a thin standalone launcher (`cronlens.py`), separating domain models, I/O services, external declarative definitions, and `btop`-inspired UI widgets cleanly along **SOLID / SRP** boundaries.

### Package Tree

```text
cronlens/
├── __init__.py              # Public facade (re-exports all symbols, __version__ = "2.0.2")
├── __main__.py              # Enables `python3 -m cronlens`
├── cli.py                   # CLI entrypoint (argparse, inverse flags, non-TTY modes, curses.wrapper)
├── definitions_loader.py    # DefinitionRegistry (Singleton/Registry, security-hardened JSON loader)
├── definitions/             # Declarative JSON catalogs (Zero Hard-Coding)
│   ├── security.json        # Limits, timeouts, regexes, sensitive env vars, SRE thresholds
│   ├── themes.json          # 18 palettes (8-color & 256-color) + btop box/graph/meter roles
│   ├── layouts.json         # 4 responsive btop layout presets (classic, btop, compact, monitor)
│   ├── keymap.json          # Declarative keyboard action bindings
│   ├── help_topics.json     # 20+ interactive Help topics with overview & practical examples
│   └── ui_strings.json      # Borders, box glyphs, headers, labels, hints, badges
├── core/
│   ├── exceptions.py        # _SignalExit (BaseException — never swallowed by except Exception)
│   ├── models.py            # CronEntry (cached human_schedule), AppConfig, BackupRecord, HelpTopic, Theme
│   ├── sanitizer.py         # TextSanitizer (C0/C1/BiDi/zero-width), BoundedReader (64 KiB chunks)
│   ├── schedule.py          # CronSchedule (pure datetime/calendar describe() & next_run())
│   └── parser.py            # CronParser (5-field & 6-field --system, comments, env, skipped lines)
├── services/
│   ├── config_store.py      # ConfigStore (XDG/legacy INI, atomic 0700/0600 anti-symlink save)
│   ├── crontab_loader.py    # CrontabLoader (bounded Popen + Timer, stdin /dev/tty, crontab -)
│   ├── backup_store.py      # BackupStore (Git-free SHA-256 snapshots, O(N) diff cap, recovery)
│   ├── audit_logger.py      # AuditLogger (sanitized append-only, O_NOFOLLOW, 64 KiB reverse-seek tail)
│   └── watcher.py           # ExternalChangeWatcher (file stat + 10s/60s backoff crontab poll, O(N) diff)
└── ui/
    ├── theme.py             # ThemeManager (18 palettes, ANSI --list-themes preview, btop color pairs)
    ├── primitives.py        # Rect, BorderGlyphs (cached), BoxDecorator (btop titles & key badges), SparklineMeter
    ├── layout.py            # LayoutEngine (Composite pattern: SplitNode / LeafNode + responsive fallback)
    ├── widgets.py           # PanelWidget (ABC) + Header, Jobs, Timeline (24h histogram + Next Up), Inspector, Env, Backup, Audit
    ├── modals.py            # ModalRenderer (7 scrollable centered modals, btop │ dividers, row navigation)
    ├── keymap.py            # KeymapDispatcher (Command pattern: key -> semantic action)
    └── app.py               # CronLensApp (MVC controller, minute-bucketed cache, dead-PTY spin guard)
```

### Design Patterns Applied

| Pattern | Location | Purpose |
|---|---|---|
| **Registry / Singleton** | `DefinitionRegistry` (`definitions_loader.py`) | Loads bundled JSON catalogs and merges optional user overrides (`$XDG_CONFIG_HOME/cronlens/definitions/*.json`) with anti-symlink, `0600`/owner checks, 1 MiB cap, and bounded recursion depth (`MAX_MERGE_DEPTH = 16`). |
| **Facade** | `cronlens/__init__.py` | Re-exports all public classes and functions for backward compatibility with external scripts and `test_cronlens.py`. |
| **Composite** | `LayoutNode`, `SplitNode`, `LeafNode`, `LayoutEngine` (`ui/layout.py`) | Represents arbitrary horizontal/vertical `btop` panel trees from `layouts.json` with `min_width`/`min_height` constraints and automatic responsive fallback on narrow terminals. |
| **Template Method / Strategy** | `PanelWidget` (`ui/widgets.py`) | Base widget defining frame/border/title rendering while concrete widgets (`JobsTableWidget`, `TimelineWidget`, `InspectorWidget`, `EnvSummaryWidget`, `BackupPanelWidget`, `AuditPanelWidget`, `HeaderStatusWidget`) render their interior. |
| **Decorator** | `BoxDecorator` (`ui/primitives.py`) | Draws `btop`-style rounded/ASCII boxes with embedded panel titles, `[key]` hotkey badges, scroll indicators, and vertical dividers (`│`). |
| **Command** | `KeymapDispatcher` (`ui/keymap.py`) | Decouples raw `curses` keystrokes (`get_wch`) from semantic actions (`quit`, `cycle_preset`, `open_help`, etc.) configured in `keymap.json`. |
| **Observer / Polling Service** | `ExternalChangeWatcher` (`services/watcher.py`) | Detects external edits to watched files or live `crontab -l` (with `10 s` default interval and exponential backoff up to `60 s` on errors) without blocking the UI. |

---

## 2. Full `cronlens` Execution Workflow (`v2.0.2`)

```mermaid
flowchart TD
    START["CLI Startup: cli.main() + argparse + locale"]:::cli
    DEFS["DefinitionRegistry - Bundled JSON + hardened user overrides"]:::def
    CFG["ConfigStore.load() - defaults < config.ini < CLI flags"]:::cli

    START --> DEFS --> CFG

    CFG -->|"--version"| OUT_VER["Print cronlens v2.0.2 and exit"]:::cli
    CFG -->|"--list-themes"| OUT_THEMES["ThemeManager.format_theme_list() - ANSI preview / plain"]:::tui
    CFG -->|"--log / --show-log"| OUT_LOG["AuditLogger.read_entries() - 64 KiB reverse-seek tail"]:::audit
    CFG -->|"--list-backups"| BK_LIST["BackupStore.list_snapshots() - capped 2000 + AuditLogger"]:::backup
    CFG -->|"--backup"| BK_CREATE["CrontabLoader + BackupStore.create_snapshot() + AuditLogger"]:::backup
    CFG -->|"--diff"| BK_DIFF["BackupStore.load_snapshot() + diff_texts() + AuditLogger"]:::backup
    CFG -->|"--restore"| BK_RESTORE["SHA-256 -> Diff -> Confirm -> Pre-restore -> crontab - + AuditLogger"]:::backup

    CFG -->|"Viewer / --json"| LOADER["CrontabLoader.load_lines() - Bounded Popen 10 MiB / file / stdin"]:::io
    LOADER --> SAN["TextSanitizer & BoundedReader - Strict LF, anti-OOM, C0/C1/BiDi"]:::io
    SAN --> PARSER["CronParser - parse_env_vars, parse_entries (+comments/--system), parse_skipped_lines"]:::parser
    PARSER --> SCHED["CronSchedule - describe() & next_run() in pure datetime/calendar"]:::parser

    SCHED -->|"--json (no TTY)"| OUT_JSON["format_json_export() + AuditLogger"]:::parser
    SCHED -->|"Interactive TUI (TTY)"| SIG["SIGTERM/SIGHUP + ESCDELAY=25 + curses.wrapper()"]:::tui

    SIG --> APP["CronLensApp.run() - Spin-loop watchdog + minute-bucketed cache"]:::tui
    APP --> LAYOUT["LayoutEngine.resolve() - 4 btop presets (p) + responsive fallback"]:::tui
    LAYOUT --> WIDGETS["PanelWidgets - Header, Jobs (zebra), Timeline (24h + Next Up), Inspector, Env, Backup, Audit"]:::tui
    APP --> MODALS["ModalRenderer - 7 centered modals (btop │ dividers, ↑/↓ nav, mouse)"]:::modal

    APP -->|"p / P"| LAYOUT
    APP -->|"S / v / V"| M_BK["Backups & Versioning - Snapshot, bounded diff, restore (R -> Y)"]:::backup
    APP -->|"w / W"| SAVE_CFG["ConfigStore.save() - Atomic 0600 write + AuditLogger"]:::cli

    M_BK -->|"Confirmed restore"| RELOAD["Reload entries/env/skipped + invalidate all caches"]:::tui
    RELOAD --> APP

    classDef cli fill:#dbeafe,stroke:#2563eb,color:#1e3a8a,stroke-width:2px
    classDef def fill:#e0e7ff,stroke:#4f46e5,color:#312e81,stroke-width:2px
    classDef io fill:#cffafe,stroke:#0891b2,color:#164e63,stroke-width:2px
    classDef parser fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef backup fill:#ffe4e6,stroke:#e11d48,color:#881337,stroke-width:2px
    classDef audit fill:#fed7aa,stroke:#ea580c,color:#7c2d12,stroke-width:2px
    classDef tui fill:#dcfce7,stroke:#16a34a,color:#14532d,stroke-width:2px
    classDef modal fill:#f3e8ff,stroke:#9333ea,color:#581c87,stroke-width:2px
```

---

## 3. Declarative JSON Definitions (`cronlens/definitions/`)

To respect **Zero Hard-Coding**, tunables, palettes, layouts, keymaps, strings, and SRE limits live in `cronlens/definitions/*.json` and are accessed through `DefinitionRegistry`:

| Definition File | Contents |
|---|---|
| `security.json` | Byte limits (`max_crontab_bytes`, `max_config_bytes`, `max_audit_bytes`, `max_stderr_bytes`), timeouts, backup retention (`default_backup_keep`), regexes (`env_var_re`, `profile_re`, `redirect_re`, `cd_re`, `snapshot_id_re`), `sensitive_env_vars`, and SRE thresholds (`crontab_poll_interval_sec`, `crontab_poll_max_backoff_sec`, `max_watcher_diff_lines`, `max_tui_diff_lines`, `max_list_snapshots`, `max_json_depth`, `spin_fast_error_ms`, `spin_max_fast_errors`, `spin_sleep_sec`). |
| `themes.json` | All 18 palettes (12 standard 8-color + 6 256-color) including `btop` border, accent, meter gradient (`meter_low`/`mid`/`high`), subtle zebra row tint, and selection contrast (`sel_fg`/`sel_bg`). |
| `layouts.json` | 4 presets (`classic`, `btop`, `compact`, `monitor`) defined as recursive `split`/`leaf` trees with ratios, `min_width`, `min_height`, and `fallback` preset chain. |
| `keymap.json` | Context-aware action bindings (main dashboard, modals, theme picker, backups). |
| `help_topics.json` | Structured interactive Help catalog (keys, labels, overview, CLI/config references, and numbered practical examples). |
| `ui_strings.json` | Unicode/ASCII border glyph sets (`rounded`, `ascii`), headers, panel titles, status badges, and modal labels (including italic empty-comment tip). |

> **Security of user overrides:** Optional files in `$XDG_CONFIG_HOME/cronlens/definitions/<name>.json` are loaded only when they are regular files (`O_NOFOLLOW | O_NONBLOCK`, `S_ISREG`), owned by the current UID, not group/world-writable (`mode & 0o022 == 0`), ≤ `1 MiB`, and within `MAX_MERGE_DEPTH = 16`. Invalid types or regexes fall back safely to bundled defaults.

---

## 4. Production SRE Safeguards (`v2.0.2`, `SRE-01`–`SRE-08`)

`v2.0.2` hardened the runtime so `cronlens` remains lightweight, crash-proof, and bounded even on busy production hosts, dead SSH sessions, or huge crontabs:

| ID | Component | Mechanism |
|---|---|---|
| **SRE-01** | `CronLensApp._compute_upcoming_runs()` (`ui/app.py`) | Minute-bucketed cache keyed by `(year, month, day, hour, minute)` + skipped completely when no `timeline` panel is active. Cuts steady-state 2,000-job frame time from `253.2 ms` to `5.66 ms` (**45× faster**). |
| **SRE-02** | `CronLensApp.run()` & `_render_too_small()` (`ui/app.py`) | Fast-error spin-loop watchdog: detects ≥ 20 consecutive `curses.error` reads returning in `< 5 ms` (classic detached PTY / dropped SSH `EIO` busy-loop), sleeps `50 ms` to avoid 100% CPU, and exits cleanly. |
| **SRE-03** | `CronLensApp.run()` (`ui/app.py`) | Live 1-second clock tick redraws only when a `timeline` panel is visible and no modal is open (`_has_live_clock and not _any_modal_open()`). |
| **SRE-04** | `definitions_loader.py`, `ui/layout.py`, `core/parser.py`, `services/backup_store.py` | Bounded recursion (`MAX_MERGE_DEPTH = 16`, `MAX_TREE_DEPTH = 16`), `_safe_int()`/`_safe_float()` with `math.isfinite()`, and `_safe_compile()` regex fallbacks prevent any malformed user JSON from crashing startup. |
| **SRE-05** | `services/watcher.py`, `services/backup_store.py`, `ui/app.py` | Linear `O(N)` `collections.Counter` diff preview above `4,000` lines (`1,918.6 ms` → `5.90 ms`, **325× faster**), plus `MAX_TUI_DIFF_LINES = 5000` cap on `difflib.unified_diff` inside the Backup modal. |
| **SRE-06** | `services/audit_logger.py`, `services/backup_store.py` | `AuditLogger._read_tail_bytes()` uses reverse-seek `64 KiB` blocks (`O_NOFOLLOW | O_NONBLOCK`, `S_ISREG`) — tailing a 5 MiB log drops from `42.1 ms` (~15 MiB RAM) to `1.20 ms` (64 KiB I/O, **35× faster**). `BackupStore.list_snapshots()` sorts descending and caps at `2,000` records before JSON parsing. |
| **SRE-07** | `services/watcher.py` | `crontab -l` polling defaults to `10.0 s` (instead of `2.0 s`) with exponential backoff up to `60.0 s` on consecutive subprocess errors. |
| **SRE-08** | `ui/primitives.py`, `core/models.py`, `ui/app.py` | `BorderGlyphs.for_mode()` cached by `(ascii_mode, DefinitionRegistry.cache_epoch())` (**19× faster**), `CronEntry.human_schedule` cached per entry, and `widget.render()` isolated in `try ... except curses.error` against mid-frame terminal resizes. |

---

## 5. `btop`-Inspired TUI Widgets & Modals

* **Jobs Panel (`JobsTableWidget`):** Adaptive table with theme-aware alternating zebra rows (`normal` / subtle darker tint), live `/` filter, sort cycle (`s`), `--full-cron` (`f`), `--raw` (`r`), `--system` `USER` column, and mouse click/double-click/wheel support.
* **Timeline Panel (`TimelineWidget`):** Combined **24h Jobs/Hour Histogram** (distinct active jobs per hour `00`–`23` with numeric Y-axis peak & midpoint) paired with a chronological **`Next Up`** queue showing upcoming jobs and live countdowns (`in 12m`, `in 1h 05m`).
* **Inspector, Environment, Backups & Audit Panels:** Live side/bottom widgets available in `btop` and `monitor` presets (`p` to cycle presets).
* **7 Centered Scrollable Modals (`ModalRenderer`):**
  1. **Job Details (`Enter`/`Space`):** Structured header (Job `#` + comment, or italic tip when empty), `btop`-style `│` vertical divider separating labels from values, `↑`/`↓` row cursor navigation + `n`/`N` job switching.
  2. **Environment (`e`/`E`):** Highlights sensitive variables (`[!]`).
  3. **Theme Picker (`t`/`T`):** Live preview across 18 palettes, `Enter` applies, `Esc` reverts.
  4. **Interactive Help (`?`/`h`):** `btop`-style `│` vertical divider, `↑`/`↓` row cursor navigation, `Enter` opens scrollable detail & numbered examples.
  5. **Backups & Versioning (`v`/`V`):** Snapshot history, bounded colored unified diff (`Enter`/`d`), new snapshot (`n`), double-confirmed restore (`R` → `Y`).
  6. **Audit Log (`l`/`L`):** Read-only reverse-seek tail viewer, newest first, `r` to refresh.
  7. **External Change Notification:** Real-time popup when the watched file or live `crontab -l` changes (`Enter`/`r` reloads live, `Esc`/`i` ignores).

---

## 6. Practical Cookbook for Customization

Most customizations require **no Python edits** — drop a partial override JSON in `~/.config/cronlens/definitions/<name>.json` (mode `0600`) or edit `config.ini`:

| Customization goal | Where to customize | How |
|---|---|---|
| Add or edit a color theme | `definitions/themes.json` (or user override) | Add/edit a palette entry with `name`, `*_fg`, `sel_fg`/`sel_bg`, and `requires_256`. |
| Customize dashboard panels & ratios | `definitions/layouts.json` (or user override) | Adjust `split`/`leaf` nodes, `ratio`, `min_width`, `min_height`, or add a preset. |
| Remap keyboard shortcuts | `definitions/keymap.json` (or user override) | Map keys to semantic action names without touching `app.py`. |
| Tune SRE limits, polling, or regexes | `definitions/security.json` (or user override) | Adjust `crontab_poll_interval_sec`, `max_watcher_diff_lines`, `max_tui_diff_lines`, `sensitive_env_vars`, `profile_re`, etc. |
| Change default theme, preset, or backup dir | `config.ini` (press `w` in TUI) | Persists `[ui]`, `[backup]`, and `[audit]` atomically (`0600`). |
| Add Help topics or examples | `definitions/help_topics.json` | Add structured topic entries (`key`, `label`, `overview`, `cli_config`, `examples`). |
| Customize human-readable schedule rules | `cronlens/core/schedule.py` (`CronSchedule.describe()`) | Add or adjust pattern branches in `describe()`. |
| Add a new `btop` dashboard panel | `cronlens/ui/widgets.py` + `definitions/layouts.json` | Subclass `PanelWidget`, register it in `CronLensApp._build_widgets()`, and reference its panel ID in `layouts.json`. |

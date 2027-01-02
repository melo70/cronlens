# Security Audit — cronlens

*Language: **English** · [Italiano](./SECURITY_AUDIT.it.md)*

**Audit dates:** 2026-12-20 (Cycle 1: `SEC-01`–`SEC-08`) · 2026-12-28 (Cycle 2: `SEC-09`–`SEC-16`, `v1.9.0` → resolved in `v1.9.1`)  
**Target:** `cronlens/` (`v2.0.2`)  
**Scope:** Static source-code review (white-box)  
**Overall status:** All **16** findings across both audit cycles (`SEC-01`–`SEC-16`) have been remediated and verified via automated tests (`test_cronlens.py`).

---

## 1. Executive Summary

`cronlens` is a zero-dependency, read-only `curses` TUI viewer for `crontab`. Its baseline architecture presents a small attack surface:

- No use of `shell=True`, `eval()`, `exec()`, `pickle`, or unsafe deserialization.
- `crontab -l` is invoked with a static argument list and a 10-second timeout.
- INI parsing uses `configparser.ConfigParser(interpolation=None)`.
- Clean terminal restoration on `SIGINT`, `SIGTERM`, and `SIGHUP`.

Across two audit cycles, the review identified **6 Medium-severity**, **8 Low-severity**, and **2 Informational (Hardening)** findings (`SEC-01`–`SEC-08` on the `v1.1.0` baseline; `SEC-09`–`SEC-16` following the introduction of backup/diff/recovery, audit logging, and new CLI flags through `v1.9.0`), all resolved by **`v1.9.1`**.

---

## 2. Summary Table

| ID | Title | Severity | Category / CWE | Status |
| --- | --- | --- | --- | --- |
| SEC-01 | Line-splitting discrepancy (`splitlines()` vs `cron` LF delimiter) | **Medium** | CWE-116 / Audit Evasion | Resolved |
| SEC-02 | Command masking in `REDIRECT_RE`/`CD_RE` and hidden environment variables | **Medium** | CWE-451 / UI Misrepresentation | Resolved |
| SEC-03 | Polynomial ReDoS (`O(n^2)`) in `REDIRECT_RE` | **Medium** | CWE-1333 / ReDoS | Resolved |
| SEC-04 | Incomplete terminal & Unicode sanitization (C1, `\n`, BiDi) | **Low** | CWE-150 / CWE-1007 | Resolved |
| SEC-05 | Non-atomic config write, symlink following, and relative `XDG_CONFIG_HOME` | **Low** | CWE-59 / CWE-362 | Resolved |
| SEC-06 | Unbounded input reads from files, `stdin`, and config (OOM / DoS) | **Low** | CWE-400 / Uncontrolled Resource Consumption | Resolved |
| SEC-07 | Unhandled `ValueError` on Unicode digits or oversized numeric fields | **Low** | CWE-20 / Improper Input Validation | Resolved |
| SEC-08 | Resolving the `crontab` binary via user `PATH` | **Informational** | CWE-426 / Untrusted Search Path | Resolved (`v1.1.0`) |
| SEC-09 | Unsanitized ANSI / BiDi escape output on `stdout` in `--diff`, `--restore`, and `--list-backups` | **Medium** | CWE-150 / CWE-451 | Resolved (`v1.9.1`) |
| SEC-10 | TOCTOU on CLI `--restore` and potentially stale pre-restore backup in TUI | **Medium** | CWE-362 / CWE-367 | Resolved (`v1.9.1`) |
| SEC-11 | INI Injection in `ConfigStore._serialize()` via newlines in paths/fields | **Medium** | CWE-74 / CWE-116 | Resolved (`v1.9.1`) |
| SEC-12 | File reads without `O_NOFOLLOW` / `S_ISREG` (symlink TOCTOU & FIFO blocking) | **Low** | CWE-59 / CWE-362 | Resolved (`v1.9.1`) |
| SEC-13 | Incomplete `SENSITIVE_ENV_VARS` (`HOME`, `CDPATH`, `IFS`, `LD_AUDIT`, runtime options) | **Low** | CWE-451 / Audit Evasion | Resolved (`v1.9.1`) |
| SEC-14 | Unbounded output capture and missing NUL (`\x00`) / size validation in `write_system_crontab()` | **Low** | CWE-400 / CWE-426 | Resolved (`v1.9.1`) |
| SEC-15 | Concurrent rotation race in `AuditLogger`, inherited dir permissions, and duplicate `session_end` log | **Low** | CWE-362 / CWE-732 | Resolved (`v1.9.1`) |
| SEC-16 | Concurrent snapshot ID overwrite race (`--force`) and unflagged bare `@macro` lines | **Informational** | CWE-362 / CWE-20 | Resolved (`v1.9.1`) |

---

## 3. Detailed Findings

### SEC-01 — Line-splitting discrepancy (`splitlines()` vs `cron` LF delimiter)
- **Severity:** Medium
- **Affected area:** `read_lines()`, `parse_entries()`
- **Description:** Python's `str.splitlines()` splits text on all Unicode line boundaries (`\n`, `\r`, `\v`, `\f`, `\x1c`–`\x1e`, `\x85`, `\u2028`, `\u2029`), whereas `cron` (Vixie/cronie) delimits entries strictly on `\n` (LF).
- **Impact:** A cron line containing a non-LF separator (such as `\r`, `\v`, or `\f`) before an additional command segment was split into two lines. The trailing segment, having fewer than 6 tokens, was silently dropped by the parser and remained hidden even in `--raw` mode and in the detail modal (`Riga cron`), despite still being executed by `cron`.
- **Remediation:** Added `split_cron_lines()`, which splits strictly on `\n` (stripping at most a single trailing `\r` for CRLF file compatibility).

### SEC-02 — Command masking in cleaned view and hidden environment variables
- **Severity:** Medium
- **Affected area:** `REDIRECT_RE`, `CD_RE`, `clean_command()`, `parse_entries()`
- **Description:**
  - `REDIRECT_RE` matched `\S+` through the end of the line, allowing chained commands without whitespace or command substitutions after a redirection operator to be absorbed into the `redirect` field and hidden from the main table's `SCRIPT / COMANDO` column.
  - `CD_RE` did not exclude shell metacharacters such as `|`, `` ` ``, or `$()` from the directory segment.
  - Crontab environment directives (`ENV_VAR_RE`, e.g., `PATH`, `SHELL`, `LD_PRELOAD`, `BASH_ENV`) were silently skipped without any visual indicator, creating an audit blind spot.
- **Impact:** During operational or security inspection, an administrator could see an apparently benign command in the primary table while additional chained commands or execution-altering environment variables were active.
- **Remediation:**
  - Restricted `REDIRECT_RE` and `CD_RE` to reject shell control and substitution metacharacters (`;`, `&`, `|`, `` ` ``, `(`, `)`, `<`, `>`), leaving the full command visible whenever anomalous constructs appear.
  - Added `parse_env_vars()`, an `env: N` header badge (`env: N!` when execution-sensitive variables are present), and a dedicated modal (`e`) to inspect all crontab environment directives.

### SEC-03 — Polynomial ReDoS (`O(n^2)`) in `REDIRECT_RE`
- **Severity:** Medium
- **Affected area:** `REDIRECT_RE`, `clean_command()`
- **Description:** `REDIRECT_RE` started with `\s*` and was evaluated via unanchored `.search()`. On very long lines containing extended whitespace runs without a matching trailing redirect, backtracking scaled quadratically with line length.
- **Impact:** CPU exhaustion or UI freeze (local Denial of Service) when loading very long or malformed crontab lines.
- **Remediation:** Removed leading/trailing `\s*` and used a zero-width boundary (`(?:(?<=^)|(?<=\s))`) guaranteeing linear `O(n)` evaluation.

### SEC-04 — Incomplete terminal & Unicode sanitization (C1, `\n`, BiDi)
- **Severity:** Low
- **Affected area:** `CTRL_CHARS_RE`, `sanitize_text()`, `stderr` error output
- **Description:** `CTRL_CHARS_RE` stripped only part of the C0 control range (`\x00-\x08`, `\x0b-\x1f`, `\x7f`), omitting:
  - C1 control characters (`\x80-\x9f`, including 8-bit CSI `U+009B` and 8-bit OSC `U+009D`);
  - `\n` (`\x0a`), which could reach `curses` through `status_msg` (for example, via a `--config` path containing newlines);
  - Unicode BiDi override characters (`U+202A`–`U+202E`, `U+2066`–`U+2069`) and zero-width characters (`U+200B`–`U+200F`, `U+FEFF`), which can visually reorder or obfuscate displayed commands.
  - Error messages printed to `stderr` output unsanitized paths or external tool stderr.
- **Impact:** Potential TUI layout corruption, visual spoofing of displayed commands, or control-sequence output on the terminal.
- **Remediation:** Extended `CTRL_CHARS_RE` to cover C0 (including `\n` after `\t` expansion), C1, BiDi overrides, and zero-width characters; added `_stderr()` to sanitize all error messages before printing.

### SEC-05 — Non-atomic config write, symlink following, and relative `XDG_CONFIG_HOME`
- **Severity:** Low
- **Affected area:** `default_config_paths()`, `save_config()`
- **Description:**
  - `save_config()` wrote directly via `open(cfg_path, "w")`, following symlinks, risking truncated files if interrupted by `SIGTERM`/`SIGHUP`, and relying on the default process `umask`.
  - `default_config_paths()` accepted relative `XDG_CONFIG_HOME` paths, violating the XDG Base Directory Specification.
- **Impact:** Potential unintended overwrite through symlinks, corrupted `config.ini` on abrupt termination, or loading/saving config files relative to the current working directory.
- **Remediation:** Ignored non-absolute `XDG_CONFIG_HOME` values; rejected symlink destinations on save; created parent directories with `0o700` permissions and switched to atomic temporary-file writes (`0o600`, `fsync`, `os.replace()`).

### SEC-06 — Unbounded input reads from files, `stdin`, and config (OOM / DoS)
- **Severity:** Low
- **Affected area:** `read_lines()`, `load_config()`
- **Description:** Reads from files, `stdin` (`-`), `crontab -l`, and INI config files imposed no upper bound on bytes loaded into memory.
- **Impact:** Accidentally or maliciously supplying very large files or special device files (such as `/dev/zero` or `/dev/urandom`) could exhaust memory (OOM) or hang the process.
- **Remediation:** Added `_read_bounded_bytes()` with safe limits (`10 MiB` for crontab inputs, `1 MiB` for `config.ini`).

### SEC-07 — Unhandled `ValueError` on Unicode digits or oversized numeric fields
- **Severity:** Low
- **Affected area:** `parse_entries()`
- **Description:** Python's `str.isdigit()` returns `True` for non-ASCII Unicode digits (such as superscripts like `²`) that raise `ValueError` when passed to `int()`. On Python 3.11+, numeric strings exceeding 4,300 digits also raise `ValueError`.
- **Impact:** Unhandled exception and crash when parsing malformed schedule fields.
- **Remediation:** Validated `isascii()`, `isdigit()`, length `<= 2`, and valid cron ranges (`0 <= hour <= 23`, `0 <= minute <= 59`) with a safe string fallback.

### SEC-08 — Resolving the `crontab` binary via user `PATH`
- **Severity:** Informational (Hardening)
- **Affected area:** `CrontabLoader.find_crontab_binary()`
- **Description:** Invoking `crontab -l` by bare command name relied exclusively on the current `PATH` environment variable.
- **Impact:** In environments with a modified or untrusted `PATH` (or elevated execution contexts), a non-system `crontab` binary could be executed.
- **Remediation:** Added `find_crontab_binary()`, preferring standard system directories (`/usr/bin:/bin:/usr/sbin:/sbin`) and falling back to user `PATH` only if not found there.

---

### Cycle 2 — Post-`v1.9.0` (Backup, Recovery, Audit Log & CLI) — Resolved in `v1.9.1`

### SEC-09 — Unsanitized ANSI / BiDi escape output on `stdout` in `--diff`, `--restore`, and `--list-backups`
- **Severity:** Medium
- **Affected area:** `BackupStore._parse_meta()`, `BackupStore.format_list_table()`, `main()` (`--diff`, `--restore`, `--backup`, `--log`)
- **Description:** While the TUI sanitized all rendered strings via `TextSanitizer.sanitize()`, CLI output for `--diff`, the pre-confirmation diff preview in `--restore`, and certain metadata fields in `--list-backups` (`created_at`, `sha256`, `backup_dir`) were printed directly to `stdout`.
- **Impact:** Crafted ANSI/CSI/OSC or BiDi override (`\u202e`) sequences inside a crontab or snapshot could visually spoof the diff shown before confirming `--restore` with `yes`, or inject raw terminal control sequences.
- **Remediation:** Sanitized all metadata fields parsed in `BackupStore._parse_meta()`, `format_list_table()`, and all CLI `stdout` lines in `--diff`, `--restore`, `--backup`, and `--log` via `TextSanitizer.sanitize()`.

### SEC-10 — TOCTOU on CLI `--restore` and potentially stale pre-restore backup in TUI
- **Severity:** Medium
- **Affected area:** `BackupStore.restore_snapshot()`, `CronLensApp._handle_backup_modal_key()`, `main()` (`--restore`)
- **Description:**
  - In CLI `--restore`, live crontab content was read before the interactive `input()` prompt and reused after confirmation without verifying whether either the live crontab or target snapshot changed in the interim.
  - In TUI restore (`v` → `R` → `Y`), the pre-restore safety backup used `self.raw_text` (captured at TUI startup) instead of re-reading `crontab -l` at restore time.
- **Impact:** Concurrent production crontab changes could be overwritten without being preserved in the pre-restore safety backup, or a snapshot replaced between preview and confirmation could be applied with a different `SHA-256`.
- **Remediation:** Added `expected_sha256` verification to `BackupStore.restore_snapshot()`; CLI `--restore` pins the previewed `SHA-256` and re-reads live `crontab -l` after `'yes'` (aborting cleanly if live content changed); TUI restore refreshes live crontab via `CrontabLoader.read_system_crontab_optional()` before creating the pre-restore backup.

### SEC-11 — INI Injection in `ConfigStore._serialize()`
- **Severity:** Medium
- **Affected area:** `ConfigStore._serialize()`
- **Description:** String fields (`theme`, `backup_dir`, `audit_log_file`) were written directly into `config.ini` without stripping `\n` or `\r`.
- **Impact:** A POSIX directory path containing newlines (valid on ext4/xfs) or a crafted CLI flag could inject arbitrary INI keys or sections (e.g., `[audit]\nenabled = false`) when saving preferences with `w`.
- **Remediation:** Sanitized all string fields via `TextSanitizer.sanitize(...).strip()` in `ConfigStore._serialize()`.

### SEC-12 — File reads without `O_NOFOLLOW` / `S_ISREG` (symlink TOCTOU & FIFO blocking)
- **Severity:** Low
- **Affected area:** `BoundedReader`, `ConfigStore.load()`, `BackupStore._parse_meta()`, `BackupStore.load_snapshot()`, `AuditLogger.read_entries()`, `CrontabLoader._read_file()`
- **Description:** Disk reads used `open(path, "rb")` after `os.path.islink()` (TOCTOU window) without verifying via `fstat()` that the opened descriptor was a regular file (`S_ISREG`), risking hangs on FIFOs/named pipes or symlink swaps.
- **Impact:** Potential local DoS via blocking FIFOs or bypassing symlink checks between check and `open()`.
- **Remediation:** Added `BoundedReader.read_regular_file()` using `os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK` + `stat.S_ISREG(os.fstat(fd))` for config, snapshot, and audit log reads; rejected FIFOs and sockets explicitly in `CrontabLoader._read_file()`.

### SEC-13 — Incomplete `SENSITIVE_ENV_VARS` (`HOME`, `CDPATH`, `IFS`, `LD_AUDIT`, runtime options)
- **Severity:** Low
- **Affected area:** `CronParser.SENSITIVE_ENV_VARS`
- **Description:** High-impact cron/shell execution variables were omitted, notably `HOME` (hijacks `. $HOME/.bash_profile;`), `CDPATH` (hijacks relative `cd <dir>`), `IFS`, `LD_AUDIT`, `PYTHONSTARTUP`, `PERL5LIB`, `RUBYLIB`, `NODE_OPTIONS`, and `JAVA_TOOL_OPTIONS`.
- **Impact:** Execution-altering environment directives could go unflagged by the `env: N!` header badge and `[!]` marker in the Environment modal.
- **Remediation:** Extended `CronParser.SENSITIVE_ENV_VARS` to flag all of the above variables.

### SEC-14 — Hardening `CrontabLoader.write_system_crontab()`
- **Severity:** Low
- **Affected area:** `CrontabLoader.write_system_crontab()`, `CrontabLoader.find_crontab_binary()`
- **Description:** `write_system_crontab()` used `subprocess.run(..., capture_output=True)` without bounding `stderr`/`stdout`, without rejecting NUL bytes (`\x00`), and without checking `MAX_CRONTAB_BYTES` prior to invoking `crontab -`.
- **Impact:** Potential silent truncation on NUL bytes or unbounded memory consumption on anomalous subprocess stderr.
- **Remediation:** Rejected `\x00` and payloads exceeding `MAX_CRONTAB_BYTES`; replaced `subprocess.run` with bounded `Popen` + `Timer` + 64 KiB `stderr` draining and sanitized error reporting; expanded preferred system paths to `/usr/bin:/bin:/usr/sbin:/sbin`.

### SEC-15 — Concurrent rotation race in `AuditLogger`, inherited dir permissions, and duplicate `session_end`
- **Severity:** Low
- **Affected area:** `AuditLogger.log()`, `BoundedReader.ensure_private_dir()`, `main()`
- **Description:**
  - `AuditLogger._rotate_if_needed()` lacked inter-process locking, risking lost rotated files under concurrent writes.
  - `os.makedirs(..., mode=0o700, exist_ok=True)` did not tighten permissions on pre-existing `cronlens`/`backups` directories created with wider modes (e.g., `0o755`).
  - On `curses.error`, `main()` logged both `session_end | error` and `session_end | ok` in `finally`.
- **Impact:** Potential log rotation data loss, local directory listing exposure on multi-user servers, or contradictory audit entries.
- **Remediation:** Added POSIX `fcntl.flock` exclusive locking around rotation and append in `AuditLogger.log()`, `BoundedReader.ensure_private_dir()` tightening owned directories to `0o700`, and a `session_end_logged` guard in `main()`.

### SEC-16 — Concurrent snapshot ID overwrite race (`--force`) and unflagged bare `@macro` lines
- **Severity:** Informational (Hardening)
- **Affected area:** `BackupStore.create_snapshot()`, `CronParser.parse_skipped_lines()`, `CronParser.parse_entries()`
- **Description:** Two concurrent `--backup --force` invocations in the same second could compute the same ID and overwrite the earlier snapshot; additionally, a bare `@daily` line with no command in a user crontab was not reported in `skipped_lines`.
- **Impact:** Potential concurrent snapshot collision or unflagged malformed `@macro` line.
- **Remediation:** Atomically reserved snapshot IDs using `os.open(..., O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)` retrying suffix on `FileExistsError`; flagged command-less `@macro` lines in `parse_skipped_lines()` and skipped them consistently in `parse_entries()`.

---

## 4. Production Reliability & Crash-Safety (SRE Hardening — `v1.9.2` & `v2.0.2`)

In addition to the 16 application security findings (`SEC-01`–`SEC-16`), `cronlens` was audited against key production server operational failure modes (OOM, disk exhaustion, NFS/PAM stalls, CPU spikes, dead PTY spin-loops, malformed JSON definitions, live crontab integrity, and SSH terminal state):

| Operational Risk Vector | Implemented Safeguards |
| --- | --- |
| **RAM / OOM** | Chunked reads (`64 KiB`) with strict hard caps: `10 MiB` crontab/stdin/audit, `1 MiB` config, `512 KiB` external JSON definitions, `256 KiB` snapshot metadata, `64 KiB` subprocess stderr; reverse-seek `64 KiB` audit tailing (`O(tail)` I/O); `max_list_snapshots = 2000`; `max_tui_diff_lines = 5000`. |
| **Disk Full (`ENOSPC`)** | Rotating audit log (`5 MiB × 4` files, max ~20 MiB), backup retention (`keep = 50` with `SHA-256` deduplication), automatic orphan `.cron`/`.json` cleanup if snapshot writes fail, and bounded `MAX_SUFFIX_ATTEMPTS = 1000`. |
| **NFS / LDAP / PAM Hangs** | Non-blocking `fcntl.flock(LOCK_EX \| LOCK_NB)` with bounded retry (20 × 25 ms = 0.5 s max) in `AuditLogger.log()`; `proc.wait(timeout=2.0)` in `CrontabLoader` `finally` blocks; `crontab -l` live poll interval `10s` with exponential backoff up to `60s` on repeated errors. |
| **CPU Spikes / Infinite Loops** | Linear-time `O(n)` anti-ReDoS regexes; `MAX_FIELD_LEN = 256` & `MAX_NEXT_RUN_ITERS = 5000` in `CronSchedule`; minute-bucketed `Next Up` cache (45× faster on 2k jobs); dead-PTY spin-loop guard exiting cleanly on dropped SSH sessions; `O(N)` linear diff fallback above `4000` lines (325× faster). |
| **External JSON Definitions** | `DefinitionRegistry` strict filename whitelist (`^[a-z0-9_]{1,64}$`), `O_NOFOLLOW | O_NONBLOCK` + `S_ISREG` anti-symlink reads, recursion depth ceiling (`max_json_depth = 16`), `_safe_int`/`_safe_float`/`_safe_compile` fallbacks, and strict `WidgetFactory` whitelist (zero `eval`/`getattr`). |
| **Live `crontab` Integrity** | Strictly read-only by default; `restore_snapshot()` shields the target snapshot from pruning (`protect_ids`) even when `keep = 1`; explicit CLI warning (`WARNING: Target snapshot ... is EMPTY (0 jobs)`) before restoring an empty snapshot. |
| **Read-Only `$HOME`** | `AuditLogger.log()`, `ConfigStore`, and `BackupStore` catch all `OSError` exceptions and degrade gracefully without crashing the TUI. |
| **SSH / SecureCRT Terminals** | `curses.wrapper` + `SIGTERM`/`SIGHUP` handlers + explicit `CronLensApp._disable_mouse()` (`curses.mousemask(0)`) in `run()`'s `finally` block + `curses.error` isolation around `widget.render()`. |

---

## 5. Verification

All fixes (`SEC-01`–`SEC-16` and SRE hardening) are covered by automated regression tests in the zero-dependency suite `test_cronlens.py`:

```bash
python3 -m unittest -v test_cronlens.py
```

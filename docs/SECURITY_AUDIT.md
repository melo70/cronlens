# Security Audit — cronlens

*Language: **English** · [Italiano](./SECURITY_AUDIT.it.md)*

**Audit date:** 2026-12-20  
**Target:** `cronlens.py` (pre-hardening revision)  
**Scope:** Static source-code review (white-box)  
**Overall status:** All identified findings have been remediated and verified via automated tests (`test_cronlens.py`).

---

## 1. Executive Summary

`cronlens` is a zero-dependency, read-only `curses` TUI viewer for `crontab`. Its baseline architecture presents a small attack surface:

- No use of `shell=True`, `eval()`, `exec()`, `pickle`, or unsafe deserialization.
- `crontab -l` is invoked with a static argument list and a 10-second timeout.
- INI parsing uses `configparser.ConfigParser(interpolation=None)`.
- Clean terminal restoration on `SIGINT`, `SIGTERM`, and `SIGHUP`.

The review identified **3 Medium-severity**, **4 Low-severity**, and **1 Informational (Hardening)** findings, primarily related to accurate command representation during crontab inspection (audit fidelity), terminal character sanitization, safe configuration file persistence, and resilience against malformed or oversized inputs (DoS/OOM/ReDoS).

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
| SEC-08 | Resolving the `crontab` binary via user `PATH` | **Informational** | CWE-426 / Untrusted Search Path | Resolved |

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
- **Affected area:** `read_lines()`
- **Description:** Invoking `crontab -l` by bare command name relied exclusively on the current `PATH` environment variable.
- **Impact:** In environments with a modified or untrusted `PATH` (or elevated execution contexts), a non-system `crontab` binary could be executed.
- **Remediation:** Added `_find_crontab_binary()`, preferring standard system directories (`/usr/bin:/bin`) and falling back to user `PATH` only if not found there.

---

## 4. Verification

All fixes (`SEC-01`–`SEC-08`) are covered by automated regression tests in the zero-dependency suite `test_cronlens.py`:

```bash
python3 -m unittest -v test_cronlens.py
```

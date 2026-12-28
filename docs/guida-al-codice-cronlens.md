# Guida completa al codice di `cronlens.py`

*Language: **Italiano** · [English](./code-guide-cronlens.md)*

**Versione documentata:** `v1.10.0`  
**Documenti correlati:** [Roadmap (`ROADMAP.it.md`)](./ROADMAP.it.md) · [Code Review (`CODE_REVIEW.it.md`)](./CODE_REVIEW.it.md) · [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md) · [Changelog (`CHANGELOG.md`)](./CHANGELOG.md)

Questo documento spiega l'architettura orientata agli oggetti (OOP), le classi, il flusso di esecuzione e i costrutti Python utilizzati in `cronlens.py`. L'obiettivo è doppio: comprendere in profondità come funziona uno script `curses` pronto per la produzione e sicuro, e sapere esattamente dove intervenire per personalizzare parsing, configurazione, schedule, backup/recovery, colori, tasti o layout senza introdurre regressioni.

---

## 1. Architettura OOP generale e workflow a blocchi

`cronlens.py` è strutturato come script a file singolo, privo di dipendenze esterne, compatibile con **Python 3.7+** e organizzato in classi coese secondo il **principio di singola responsabilità (SRP)**, con `main()` come unico entry point CLI. Tenere separati modelli dati, I/O sicuro, backup/versioning, motore di schedule, parsing, gestione temi e disegno `curses` rende ogni livello testabile in isolamento (`test_cronlens.py`) e manutenibile nel tempo.

### Workflow completo di `cronlens` (`v1.10.0`)

```mermaid
flowchart TD
    START["Avvio CLI: main() + argparse + locale"]:::cli
    CFG["ConfigStore.load() - defaults < config.ini < flag CLI"]:::cli

    START --> CFG

    CFG -->|"--version"| OUT_VER["Stampa cronlens v1.10.0 ed esce"]:::cli
    CFG -->|"--list-themes"| OUT_THEMES["ThemeManager.format_theme_list() - Anteprima ANSI / plain"]:::tui
    CFG -->|"--log / --show-log"| OUT_LOG["AuditLogger.read_entries() - Ultime N righe o JSON"]:::audit
    CFG -->|"--list-backups"| BK_LIST["BackupStore.list_snapshots() + AuditLogger"]:::backup
    CFG -->|"--backup"| BK_CREATE["CrontabLoader + BackupStore.create_snapshot() + AuditLogger"]:::backup
    CFG -->|"--diff"| BK_DIFF["BackupStore.load_snapshot() + diff_texts() + AuditLogger"]:::backup
    CFG -->|"--restore"| BK_RESTORE["SHA-256 -> Diff -> Conferma -> Pre-restore -> crontab - + AuditLogger"]:::backup

    CFG -->|"Visualizzazione / --json"| LOADER["CrontabLoader.load_lines() - Popen bounded 10 MiB / file / stdin"]:::io
    LOADER --> SAN["TextSanitizer & BoundedReader - Split LF, anti-OOM, C0/C1/BiDi"]:::io
    SAN --> PARSER["CronParser - parse_env_vars, parse_entries (+commenti/--system), parse_skipped_lines"]:::parser
    PARSER --> SCHED["CronSchedule - describe() & next_run() in puro datetime/calendar"]:::parser

    SCHED -->|"--json (senza TTY)"| OUT_JSON["format_json_export() + AuditLogger"]:::parser
    SCHED -->|"Modalità interattiva (TTY)"| SIG["Handler SIGTERM/SIGHUP + ESCDELAY=25 + AuditLogger + curses.wrapper()"]:::tui

    SIG --> APP["CronLensApp.run() - Cache _visible_entries & _table_layout"]:::tui
    APP --> RENDER["CursesRenderer - Tabella adattiva (#) + 7 Modali + Live Watch + Mouse"]:::tui

    APP -->|"Enter / Space"| M_DET["Modale Dettagli Job - Summary, Next run, Comment, scroll PgUp/PgDn"]:::modal
    APP -->|"e / E"| M_ENV["Modale Variabili Ambiente - Flag [!] sensibili, scroll"]:::modal
    APP -->|"t / T"| M_THEME["Modale Selettore Temi - Anteprima live, Enter applica, Esc ripristina"]:::modal
    APP -->|"? / h"| M_HELP["Modale Aiuto Interattivo - Lista cursore + Dettagli ed Esempi (Enter)"]:::modal
    APP -->|"l / L"| M_LOG["Modale Audit Log - Sola lettura, più recenti in cima, refresh r"]:::audit
    APP -->|"S / v / V"| M_BK["Backup & Versioning TUI - Snapshot, Diff, Restore (R -> Y) + AuditLogger"]:::backup
    APP -->|"w / W"| SAVE_CFG["ConfigStore.save() - Scrittura atomica 0600 + AuditLogger"]:::cli

    M_BK -->|"Restore confermato"| RELOAD["Reload live entries/env/skipped + invalidazione cache"]:::tui
    RELOAD --> APP

    classDef cli fill:#dbeafe,stroke:#2563eb,color:#1e3a8a,stroke-width:2px
    classDef io fill:#cffafe,stroke:#0891b2,color:#164e63,stroke-width:2px
    classDef parser fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef backup fill:#ffe4e6,stroke:#e11d48,color:#881337,stroke-width:2px
    classDef audit fill:#fed7aa,stroke:#ea580c,color:#7c2d12,stroke-width:2px
    classDef tui fill:#dcfce7,stroke:#16a34a,color:#14532d,stroke-width:2px
    classDef modal fill:#f3e8ff,stroke:#9333ea,color:#581c87,stroke-width:2px
```

### Mappa dei livelli architetturali

| Livello | Classi / Funzioni | Responsabilità |
|---|---|---|
| **Dominio e Modelli** | `_SignalExit`, `CronEntry`, `AppConfig`, `BackupRecord`, `HelpTopic`, `ColorPalette`, `Theme` | Modelli strutturati, ordinamento condiviso (`sort_entries`), filtro (`matches_filter`), serializzazione JSON (`to_dict`), voci Help interattive ed eccezione controllata per i segnali. |
| **Sanitizzazione e I/O sicuro** | `TextSanitizer`, `BoundedReader` | Sanitizzazione per terminale/Unicode (C0/C1/BiDi/zero-width), troncamento Unicode/ASCII, `stderr` sicuro, letture limitate in memoria e split rigoroso su LF. |
| **Configurazione** | `ConfigStore` | Risoluzione percorsi XDG/legacy, lettura difensiva INI (`[ui]` e `[backup]`) e salvataggio atomico anti-symlink (`0700`/`0600`). |
| **Sorgenti, Backup e Audit** | `CrontabLoader`, `BackupStore`, `AuditLogger` | Lettura limitata da `stdin` (`-`), file o `crontab -l` (`Popen` + `Timer`), scrittura sicura `crontab -`, snapshot senza Git (`SHA-256`, dedup, retention, diff, recovery) e audit log persistente sanitizzato (`0600`, anti-symlink, rotazione per dimensione). |
| **Schedule e Parsing** | `CronSchedule`, `CronParser` | Valutazione espressioni cron (`describe`, `next_run`, `format_next_run` in puro `datetime`/`calendar`); parsing dei job (5 campi utente e 6 campi `--system`), commenti contigui, variabili d'ambiente e righe malformate saltate. |
| **Temi e Rendering** | `ThemeManager`, `CursesRenderer` | Catalogo delle 18 palette, anteprima CLI ANSI (`format_theme_list`), cache color pair, layout adattivo su terminali stretti (`column_gap`, `compute_widths`) e 6 modali centrati scrollabili (incluso Help interattivo con esempi e Audit Log). |
| **Controller TUI, Export e CLI** | `CronLensApp`, `format_json_export()`, `main()` | Macchina a stati interattiva con cache di filtro/layout, esportazione `--json`, flag CLI bidirezionali, gestione segnali e `curses.wrapper`. |

---

## 2. Intestazione, compatibilità Python e librerie importate

```python
#!/usr/bin/env python3
from __future__ import annotations

__version__ = "1.10.0"
```

Lo **shebang** (`#!/usr/bin/env python3`) avvia lo script con il primo `python3` nel `PATH`. `from __future__ import annotations` rimanda la valutazione delle annotazioni di tipo (come `str | None` o `list[CronEntry]`), garantendo la compatibilità con **Python 3.7+** (incluso **Python 3.9** su Linux enterprise). `__version__` è la fonte unica di verità esposta da `-v`/`-V`/`--version` e verificata contro `pyproject.toml` nei test automatici.

Tutti i moduli importati appartengono alla **libreria standard** Python:

| Modulo | Funzione nello script |
|---|---|
| `argparse` | Analizza i parametri CLI (inclusi gruppi mutualmente esclusivi per flag inversi, `--list-themes`, `--json`, `--system`, `--backup`/`--diff`/`--restore`, `-v`/`-V`/`--version`). |
| `calendar` | Determina la lunghezza esatta dei mesi (inclusi anni bisestili / 29 febbraio) per il calcolo `Next run` in `CronSchedule`. |
| `configparser` | Legge il file INI (`config.ini`, sezioni `[ui]` e `[backup]`) con `interpolation=None`. |
| `curses` | Gestisce la TUI, le coppie colore, i modali sovrapposti e la lettura Unicode dei tasti (`get_wch`). |
| `dataclasses` | Genera costruttori e metodi per `CronEntry`, `AppConfig`, `BackupRecord`, `ColorPalette` e `Theme`. |
| `datetime` | Calcola timestamp, countdown relativi e prossime esecuzioni (`CronSchedule`) oltre alle date ISO-8601 degli snapshot (`BackupStore`). |
| `difflib` | Genera diff unificati (`unified_diff`) tra snapshot e crontab attiva sia in CLI (`--diff`/`--restore`) sia nel modale TUI. |
| `fcntl` *(POSIX)* | Lock esclusivo non bloccante (`LOCK_EX \| LOCK_NB`, retry max 0,5s, sicuro su NFS) per rotazione e scrittura atomica dell'audit log. |
| `getpass` | Rileva il nome utente corrente nei metadati degli snapshot di backup. |
| `hashlib` | Calcola e verifica i checksum `SHA-256` per deduplicazione e integrità degli snapshot in `BackupStore`. |
| `json` | Serializza l'esportazione `--json` e legge/scrive i metadati `<id>.json` dei backup. |
| `locale` | Rileva la codifica reale del terminale (`CODESET`) per il fallback automatico Unicode/ASCII. |
| `os` | Gestisce `/dev/tty` (`open`, `dup2`, `close`), permessi (`chmod`, `makedirs`), `fsync`, controlli symlink, `ESCDELAY` e `os.replace` atomico. |
| `re` | Espressioni regolari precompilate in tempo lineare per parsing cron, pulizia comandi, validazione ID snapshot e sanitizzazione. |
| `shlex` | Gestisce il quoting POSIX dell'eseguibile nella separazione tra comando e opzioni. |
| `shutil` | Individua il binario `crontab` privilegiando i percorsi di sistema (`/usr/bin:/bin`). |
| `signal` | Intercetta `SIGTERM` e `SIGHUP` per ripristinare sempre il terminale. |
| `stat` | Verifica `S_ISREG`/`S_ISLNK`/`S_ISFIFO` su file descriptor aperti (`O_NOFOLLOW`/`O_NONBLOCK`) e rafforza i permessi `0700` sulle directory private. |
| `subprocess` | Esegue `crontab -l` e `crontab -` in streaming limitato (`Popen`, `wait(timeout=2.0)`, `shell=False`, timeout 10s). |
| `sys` | Accesso a `stdin`, `stdout`, `stderr` e `sys.exit()`. |
| `tempfile` | Crea file temporanei `0600` nella stessa directory per scritture atomiche di `config.ini` e degli snapshot. |
| `textwrap` | Manda a capo automaticamente i testi lunghi nei modali di dettaglio, ambiente e aiuto. |
| `threading` | Gestisce `Timer` per il timeout di `crontab -l`/`crontab -` e il drenaggio limitato di `stderr` senza deadlock di pipe. |
| `time` | Brevi attese (25 ms) nel retry limitato del lock non bloccante `flock` di `AuditLogger`. |

---

## 3. Eccezione controllata e modelli di dominio

### `_SignalExit`
Eredita da `BaseException` (come `KeyboardInterrupt` e `SystemExit`) anziché da `Exception`, così nessun blocco `except Exception:` può catturarla per errore: risale direttamente attraverso `curses.wrapper` garantendo il ripristino del terminale su `SIGTERM`/`SIGHUP`.

### Modelli `@dataclass`
* **`CronEntry`**: rappresenta un job cron (`index`, 5 campi cron, `ora_label`, `freq_label`, `directory`, `script`, `executable`, `options`, `profile`, `redirect`, `raw_cmd`, `raw_line`, `sort_time`, `comment`, `user`) ed espone:
  * le property `cron_expression`, `schedule_summary` e `human_schedule`;
  * `next_run(now)` e `next_run_display(now)` delegati a `CronSchedule`;
  * `matches_filter(query_lower)` per il filtro live (cerca su directory, script, comando grezzo, orario, frequenza, espressione cron, descrizione leggibile, commento e utente);
  * `row_cells(full_cron, raw_mode, show_user)` per le celle della tabella (supportando sia layout compatto/5-campi sia colonna `USER` di `--system`);
  * `to_dict(now)` per `--json` e `sort_entries(entries, sort_mode)` condiviso tra TUI e JSON.
* **`AppConfig`**: raccoglie tutte le preferenze utente e backup (`theme`, `color`, `borders`, `full_cron`, `raw`, `sort`, `config_path`, `backup_dir`, `backup_keep`).
* **`BackupRecord`** (`@dataclass(frozen=True)`): metadati immutabili di uno snapshot (`snapshot_id`, `created_at`, `sha256`, `user`, `source`, `job_count`, `env_count`, `size_bytes`, `message`, percorsi `.cron`/`.json`) con `to_dict()`.
* **`ColorPalette`** (`@dataclass(frozen=True)`): definizione immutabile dei colori di una palette nel catalogo `ThemeManager.PALETTES`, incluso `sel_fg` effettivamente rispettato in `build_theme()`.
* **`Theme`**: contiene gli attributi interi `curses` già pronti, `Theme.monochrome()` e `cell_attrs(full_cron, show_user)`.

---

## 4. Sanitizzazione, I/O sicuro e configurazione (`TextSanitizer`, `BoundedReader`, `ConfigStore`)

### `TextSanitizer`
* **`CTRL_CHARS_RE`**: copre tutti i caratteri di controllo C0 (`\x00-\x1f`), i controlli C1 (`\x7f-\x9f`), i BiDi override (`\u202a-\u202e`, `\u2066-\u2069`) e gli zero-width (`\u200b-\u200f`, `\ufeff`).
* **`sanitize(text)`**: espande `\t` in spazio singolo e rimuove `CTRL_CHARS_RE`.
* **`truncate(text, width, ascii_mode=False)`**: usa `"…"` in modalità Unicode e degrada pulitamente in `"..."` / `"."` quando `ascii_mode=True` (evitando errori `UnicodeEncodeError` su terminali `LC_ALL=C`).
* **`stderr(msg)`**: sanitizza i messaggi prima della stampa su `sys.stderr`.

### `BoundedReader`
* **`read_bytes(stream, max_bytes, label)`**: legge stream binari a blocchi di 64 KiB fino a `max_bytes + 1`, prevenendo OOM su file enormi o device speciali (`/dev/zero`, `/dev/urandom`).
* **`split_cron_lines(text)`**: divide rigorosamente su LF (`\n`), rimuovendo al più un singolo `\r` finale per compatibilità CRLF.

### `ConfigStore`
Gestisce `config.ini` (`MAX_CONFIG_BYTES = 1 MiB`) con sezioni `[ui]` e `[backup]`:
* Rispetta `$XDG_CONFIG_HOME` **solo se assoluto**, con fallback `~/.config/cronlens/config.ini` e `~/.cronlens.ini`.
* `save()` rifiuta symlink, crea directory `0o700`, scrive atomicamente (`mkstemp` + `0o600` + `fsync` + `os.replace`) e abbrevia `$HOME` in `~` solo su prefisso esatto (`home + os.sep`).

---

## 5. Sorgenti, Backup/Versioning e Recovery (`CrontabLoader`, `BackupStore`)

### `CrontabLoader`
Gestisce le tre sorgenti (`MAX_CRONTAB_BYTES = 10 MiB`, `MAX_STDERR_BYTES = 64 KiB`, `TIMEOUT_SEC = 10`):
* **`_read_stdin(require_tty=True)`**: in modalità TUI verifica `isatty()` e ricollega `/dev/tty` al fd `0`; in modalità `--json` / `--backup` legge direttamente dallo stream `stdin` senza richiedere un TTY.
* **`_read_system_crontab()`**: usa `subprocess.Popen` + `BoundedReader.read_bytes()` (limite 10 MiB applicato **prima** dell'allocazione completa), drenaggio limitato di `stderr` in thread daemon e `threading.Timer` per il timeout.
* **`read_system_crontab_optional()`**: variante non fatale usata da `--diff` e `--restore` che interpreta `"no crontab for ..."` come crontab vuota (`""`), permettendo il **recupero anche dopo un `crontab -r` accidentale**.
* **`write_system_crontab(raw_text)`**: applica esplicitamente una crontab tramite `[crontab_bin, "-"]` (privilegiando `/usr/bin:/bin`, con timeout e newline finale garantito).

### `BackupStore`
Versioning locale nativo senza Git (`DEFAULT_KEEP = 50`):
* **Percorso sicuro**: `$XDG_STATE_HOME/cronlens/backups/` (solo se assoluto) o `~/.local/state/cronlens/backups/`, sovrascrivibile con `--backup-dir` o `[backup] dir`.
* **Hardening**: `validate_id()` blocca path traversal (`..`, `/`, `\`), tutti i file `.cron` e `.json` sono scritti atomicamente (`0600` in directory `0700`) e i symlink sono rifiutati in lettura e scrittura.
* **Snapshot & integrità**: `create_snapshot()` deduplica tramite `SHA-256` (salvo `--force`) e applica la retention (`_prune`); `load_snapshot()` ricalcola sempre `SHA-256` bloccando file manomessi o corrotti.
* **Diff & Restore**: `diff_texts()` usa `difflib.unified_diff`; `restore_snapshot()` verifica `SHA-256`, calcola il diff, supporta `--dry-run`, crea automaticamente un **backup preventivo pre-restore** della crontab corrente e applica lo snapshot via `CrontabLoader.write_system_crontab()`.

---

## 6. Motore Schedule e Parsing (`CronSchedule`, `CronParser`)

### `CronSchedule`
Valutatore in puro Python stdlib (`datetime` + `calendar`):
* **`parse_field()`**: gestisce `*`, range (`A-B`), step (`*/N`, `A-B/N`, `N/step`), liste separate da virgola, nomi mesi/giorni (`JAN`–`DEC`, `SUN`–`SAT`, incluso `FRI-SUN`) e alias domenica `0`/`7`, validando strettamente cifre ASCII e intervalli.
* **`next_run()`**: algoritmo a salti rapidi (mese → giorno → ora → minuto, `< 1 ms`) con gestione di anni bisestili (29 febbraio), date impossibili (`31 Feb` → `None`), cambio anno, macro `@` e regola OR di Vixie cron quando sia `DOM` sia `DOW` sono ristretti.
* **`format_next_run()`** e **`describe()`**: producono rispettivamente data + countdown relativo (`2026-12-28 05:30  (in 13h 35m)`) e descrizione sintetica leggibile (`every 5m`, `Mon-Fri at 09:00`, `daily at 09:45, 21:45`).

### `CronParser`
* **Regex indurite in tempo lineare**: `REDIRECT_RE` e `CD_RE` escludono metacaratteri shell (`;`, `&`, `|`, `` ` ``, `()`, `<>`) e `%` (newline/stdin in Vixie cron); `ENV_VAR_RE` accetta spazi opzionali prima di `=` (`KEY = VALUE`).
* **`split_executable_and_options()`**: preserva le virgolette originali nelle `Options`, supporta eseguibili tra virgolette con spazi e mantiene intatte le catene shell non quotate (`&&`, `;`, `|`) sotto `Command`.
* **Commenti, `--system` e righe saltate**: `parse_entries(..., system_crontab=...)` cattura i commenti `#` contigui sopra ciascun job (scartando separatori decorativi `# =====` e intestazioni staccate) e gestisce il campo `USER` di `/etc/crontab`; `parse_skipped_lines()` traccia le righe malformate esposte nel badge `skipped: N!`.

---

## 7. Temi, anteprima ANSI e rendering Curses (`ThemeManager`, `CursesRenderer`)

### `ThemeManager`
Gestisce le 18 palette (`12` a 8 colori + `6` a 256 colori), rispetta `palette.sel_fg` in `build_theme()` (con contrasto nero sugli sfondi chiari `Sunset`, `Retro Amber`, `Gruvbox`, `Pastel`, `Ice`, `High Contrast`), cache dei color pair ed espone **`format_theme_list(active_theme, use_ansi)`** per l'anteprima cromatica ANSI di `--list-themes`.

### `CursesRenderer`
* **`safe_addnstr`**: intercetta `UnicodeEncodeError` ripiegando su ASCII `replace` invece di nascondere la riga su `LC_ALL=C`.
* **`column_gap` e `compute_widths`**: passa automaticamente da 2 spazi a 1 spazio tra colonne sui terminali stretti e ridistribuisce eventuali eccessi (`diff < 0`) evitando overflow anche in vista a 7/8 colonne (`--full-cron`, `--system`).
* **7 modali centrati** (con indicatore `(first-last/total)` quando scrollabili e hit-testing mouse):
  1. `draw_detail_modal`: 11+ campi (`Job #`, `Schedule`, `Summary`, `Next run`, `Expression`, `User` opzionale, `Directory`, `Command`, `Options`, `Environment`, `Redirect`, `Comment`, `Cron line`).
  2. `draw_env_modal`: variabili d'ambiente con evidenziazione `[!]` per quelle sensibili.
  3. `draw_theme_modal`: selettore interattivo dei temi (`t`/`T`) con anteprima live e ripristino su `Esc`.
  4. `draw_help_modal`: guida interattiva navigabile (`?`/`h`, catalogo `HelpTopic` in `help_topics()`) con vista lista + sotto-finestra di dettaglio ed esempi pratici su `Enter`/`Space`.
  5. `draw_backup_modal`: lista snapshot (`v`/`V`), diff unificato colorato (`Enter`/`d`), nuovo backup (`n`) e recovery con doppia conferma (`R` → `Y`).
  6. `draw_log_modal`: registro audit in sola lettura (`l`/`L`, eventi più recenti in cima, `r` per refresh).
  7. `draw_change_modal`: popup di notifica in tempo reale al centro della TUI quando il file o `crontab -l` cambia esternamente (`Enter`/`r` ricarica al volo, `Esc`/`i` ignora).

---

## 8. Controller TUI (`CronLensApp`), export JSON e CLI (`main`)

`CronLensApp` gestisce stato, rendering e input con due cache trasparenti (`_visible_entries()` per `(filter_text, sort_idx)` e `_table_layout()` per `(filter_text, sort_idx, full_cron, raw_mode, max_x)`) che rendono fluido lo scorrimento anche su crontab molto grandi. Supporta il reload live dei dati dopo un restore (`_reload_from_text`) e limita il footer a `max_x - 1`.

`main()` orchestra:
* `argparse` con flag inversi mutualmente esclusivi (`--raw`/`--clean`, `--full-cron`/`--compact`, `--ascii`/`--unicode`, `--no-color`/`--color`), `--sort`, `--list-themes`, `--json`, `--system`, `--backup`/`--list-backups`/`--diff`/`--restore`, `-v`/`-V`/`--version`;
* priorità `default < config.ini < flag CLI`;
* avvio diretto per i comandi non interattivi (senza TTY) oppure `ESCDELAY=25` + handler `SIGTERM`/`SIGHUP` + `curses.wrapper(app.run)` per la TUI.

---

## 9. Ricettario pratico per modificare il codice manualmente

| Obiettivo della modifica | Punto esatto in `cronlens.py` | Cosa cambiare |
|---|---|---|
| Aggiungere o modificare un tema colore | `ThemeManager.PALETTES` | Duplicare un `ColorPalette(...)` impostando `name`, `*_fg`, `sel_fg`/`sel_bg` e `requires_256=True` se a 256 colori. |
| Cambiare il tema o i parametri backup predefiniti | `config.ini` (`w`) oppure `AppConfig` | Modificare i default in `AppConfig` (`theme`, `backup_dir`, `backup_keep`) o salvarli via `config.ini`. |
| Cambiare percorsi config o backup | `ConfigStore.default_paths()`, `BackupStore.default_dir()` | Aggiornare i percorsi base XDG (`XDG_CONFIG_HOME` / `XDG_STATE_HOME`). |
| Ripulire altri profili oltre a `.bash_profile` | `CronParser.PROFILE_RE` | Estendere la regex (es. `(?:bash_profile|profile|kshrc)`). |
| Segnalare altre variabili d'ambiente sensibili | `CronParser.SENSITIVE_ENV_VARS` | Aggiungere i nomi in maiuscolo al `frozenset`. |
| Personalizzare la descrizione leggibile dello schedule | `CronSchedule.describe()` | Aggiungere o adattare i pattern in `describe()`. |
| Aggiungere o riordinare i campi nel modale dettaglio | `CursesRenderer.draw_detail_modal()` | Modificare la lista `fields` di tuple `(etichetta, valore, attributo)`. |
| Regolare timeout, limiti memoria o retention backup | `CrontabLoader.TIMEOUT_SEC`, `MAX_CRONTAB_BYTES`, `BackupStore.DEFAULT_KEEP` | Modificare le costanti di classe. |
| Aggiungere o cambiare una scorciatoia da tastiera | `CronLensApp._handle_main_key()` (e gli handler dei modali + `draw_help_modal()`) | Aggiungere un ramo `elif key == "<tasto>":` e aggiornare la tabella in `draw_help_modal()`. |

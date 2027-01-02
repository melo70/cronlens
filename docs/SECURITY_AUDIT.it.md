# Security Audit — cronlens

*Language: **Italiano** · [English](./SECURITY_AUDIT.md)*

**Data analisi:** 2026-12-20 (ciclo 1: `SEC-01`–`SEC-08`) · 2026-12-28 (ciclo 2: `SEC-09`–`SEC-16`, `v1.9.0` → risolti in `v1.9.1`)  
**Target:** `cronlens/` (`v2.0.2`)  
**Tipologia:** Analisi statica del codice sorgente (white-box)  
**Stato complessivo:** Tutte le **16** criticità rilevate nei due cicli di audit (`SEC-01`–`SEC-16`) sono state risolte e verificate tramite test automatici (`test_cronlens.py`).

---

## 1. Sommario esecutivo

`cronlens` è un visualizzatore TUI (`curses`) in sola lettura per `crontab`, privo di dipendenze esterne. L'architettura di base presenta una superficie di attacco ridotta:

- Nessun utilizzo di `shell=True`, `eval()`, `exec()`, `pickle` o deserializzazione insicura.
- Invocazione di `crontab -l` con lista di argomenti statica e timeout di 10 secondi.
- Parsing INI con `configparser.ConfigParser(interpolation=None)`.
- Ripristino pulito del terminale su `SIGINT`, `SIGTERM` e `SIGHUP`.

L'audit ha individuato complessivamente **6 criticità di severità Media**, **8 di severità Bassa** e **2 note di Hardening (Informative)** su due cicli (`SEC-01`–`SEC-08` sulla base `v1.1.0`; `SEC-09`–`SEC-16` dopo l'introduzione di backup/diff/recovery, audit logging e nuovi flag CLI fino alla `v1.9.0`), tutte risolte entro la **`v1.9.1`**.

---

## 2. Tabella riepilogativa

| ID | Titolo | Severità | Categoria / CWE | Stato |
| --- | --- | --- | --- | --- |
| SEC-01 | Discrepanza nel line-splitting (`splitlines()` vs LF di `cron`) | **Media** | CWE-116 / Audit Evasion | Risolto |
| SEC-02 | Mascheramento di comandi in `REDIRECT_RE`/`CD_RE` e variabili d'ambiente nascoste | **Media** | CWE-451 / UI Misrepresentation | Risolto |
| SEC-03 | ReDoS polinomiale (`O(n^2)`) in `REDIRECT_RE` | **Media** | CWE-1333 / ReDoS | Risolto |
| SEC-04 | Sanitizzazione incompleta dei caratteri di controllo e Unicode (C1, `\n`, BiDi) | **Bassa** | CWE-150 / CWE-1007 | Risolto |
| SEC-05 | Scrittura config non atomica, symlink-following e `XDG_CONFIG_HOME` relativo | **Bassa** | CWE-59 / CWE-362 | Risolto |
| SEC-06 | Lettura senza limiti di dimensione da file/stdin/config (OOM / DoS) | **Bassa** | CWE-400 / Uncontrolled Resource Consumption | Risolto |
| SEC-07 | Eccezione `ValueError` non gestita su cifre Unicode o campi numerici lunghi | **Bassa** | CWE-20 / Improper Input Validation | Risolto |
| SEC-08 | Risoluzione del binario `crontab` tramite `PATH` utente | **Informativa** | CWE-426 / Untrusted Search Path | Risolto (`v1.1.0`) |
| SEC-09 | Escape ANSI / BiDi non sanitizzati su `stdout` in `--diff`, `--restore` e `--list-backups` | **Media** | CWE-150 / CWE-451 | Risolto (`v1.9.1`) |
| SEC-10 | TOCTOU su `--restore` CLI e backup pre-restore potenzialmente obsoleto in TUI | **Media** | CWE-362 / CWE-367 | Risolto (`v1.9.1`) |
| SEC-11 | INI Injection in `ConfigStore._serialize()` tramite newline in percorsi/campi | **Media** | CWE-74 / CWE-116 | Risolto (`v1.9.1`) |
| SEC-12 | Letture file senza `O_NOFOLLOW` / `S_ISREG` (TOCTOU symlink & blocco FIFO) | **Bassa** | CWE-59 / CWE-362 | Risolto (`v1.9.1`) |
| SEC-13 | `SENSITIVE_ENV_VARS` incompleta (`HOME`, `CDPATH`, `IFS`, `LD_AUDIT`, opzioni runtime) | **Bassa** | CWE-451 / Audit Evasion | Risolto (`v1.9.1`) |
| SEC-14 | `write_system_crontab()` con cattura output unbounded, senza blocco NUL (`\x00`) e limiti payload | **Bassa** | CWE-400 / CWE-426 | Risolto (`v1.9.1`) |
| SEC-15 | Race condition in rotazione `AuditLogger`, permessi directory preesistenti e `session_end` duplicato | **Bassa** | CWE-362 / CWE-732 | Risolto (`v1.9.1`) |
| SEC-16 | Race condition su ID snapshot concorrenti (`--force`) e `@macro` senza comando non segnalate | **Informativa** | CWE-362 / CWE-20 | Risolto (`v1.9.1`) |

---

## 3. Dettaglio delle criticità

### SEC-01 — Discrepanza nel line-splitting (`splitlines()` vs `\n` di `cron`)
- **Severità:** Media
- **Area interessata:** `read_lines()`, `parse_entries()`
- **Descrizione:** Python `str.splitlines()` spezza il testo su tutti i delimitatori di riga Unicode (`\n`, `\r`, `\v`, `\f`, `\x1c`–`\x1e`, `\x85`, `\u2028`, `\u2029`), mentre `cron` (Vixie/cronie) separa le voci esclusivamente su `\n` (LF).
- **Impatto:** Una riga cron contenente un separatore non-LF (come `\r`, `\v` o `\f`) prima di una parte aggiuntiva del comando veniva spezzata in due righe: la seconda parte, avendo meno di 6 token, veniva scartata silenziosamente dal parser e risultava invisibile anche in modalità `--raw` e nel modale di dettaglio (`Riga cron`), pur rimanendo attiva per `cron`.
- **Rimedio:** Introdotta la funzione `split_cron_lines()`, che divide le righe rigorosamente su `\n` (rimuovendo solo un eventuale `\r` finale per compatibilità con file CRLF).

### SEC-02 — Mascheramento di comandi nella vista pulita e variabili d'ambiente nascoste
- **Severità:** Media
- **Area interessata:** `REDIRECT_RE`, `CD_RE`, `clean_command()`, `parse_entries()`
- **Descrizione:**
  - `REDIRECT_RE` utilizzava `\S+` fino a fine riga: eventuali comandi concatenati senza spazi o sostituzioni di comando dopo un operatore di redirect potevano essere assorbiti nel campo `redirect` e nascosti nella colonna `SCRIPT / COMANDO` della tabella principale.
  - `CD_RE` non escludeva metacaratteri shell come `|`, `` ` `` o `$()` dalla parte directory.
  - Le direttive di assegnazione ambiente (`ENV_VAR_RE`, es. `PATH`, `SHELL`, `LD_PRELOAD`, `BASH_ENV`) venivano scartate senza alcuna indicazione visiva, creando un punto cieco durante l'ispezione del crontab.
- **Impatto:** In un contesto di verifica operativa o di sicurezza, l'amministratore poteva vedere un comando apparentemente innocuo nella vista principale pur in presenza di ulteriori istruzioni o variabili d'ambiente critiche.
- **Rimedio:**
  - `REDIRECT_RE` e `CD_RE` sono state ristrette per escludere metacaratteri di controllo/esecuzione shell (`;`, `&`, `|`, `` ` ``, `(`, `)`, `<`, `>`), lasciando visibile il comando completo in caso di costrutti anomali.
  - Aggiunta l'estrazione delle variabili d'ambiente del crontab (`parse_env_vars()`), un indicatore nella barra superiore (`env: N`) e un modale dedicato (`e`) per ispezionarle.

### SEC-03 — ReDoS polinomiale (`O(n^2)`) in `REDIRECT_RE`
- **Severità:** Media
- **Area interessata:** `REDIRECT_RE`, `clean_command()`
- **Descrizione:** L'espressione regolare `REDIRECT_RE` iniziava con `\s*` e veniva valutata con `.search()` (non ancorata a inizio riga). Su righe molto lunghe contenenti sequenze estese di spazi senza un redirect finale valido, il backtracking cresceva quadraticamente rispetto alla lunghezza della riga.
- **Impatto:** Degradazione delle prestazioni o blocco della CPU (Denial of Service locale) all'apertura di crontab malformati o molto estesi.
- **Rimedio:** Rimosso `\s*` iniziale/finale e utilizzato un confine a larghezza zero (`(?:(?<=^)|(?<=\s))`) che garantisce esecuzione in tempo lineare `O(n)`.

### SEC-04 — Sanitizzazione incompleta dei caratteri di controllo e Unicode (C1, `\n`, BiDi)
- **Severità:** Bassa
- **Area interessata:** `CTRL_CHARS_RE`, `sanitize_text()`, stampa errori su `stderr`
- **Descrizione:** `CTRL_CHARS_RE` rimuoveva solo parte dei caratteri C0 (`\x00-\x08`, `\x0b-\x1f`, `\x7f`), escludendo:
  - i caratteri di controllo C1 (`\x80-\x9f`, inclusi CSI 8-bit `U+009B` e OSC 8-bit `U+009D`);
  - `\n` (`\x0a`), che poteva raggiungere `curses` tramite `status_msg` (es. percorsi con newline);
  - i caratteri Unicode BiDi override (`U+202A`–`U+202E`, `U+2066`–`U+2069`) e zero-width (`U+200B`–`U+200F`, `U+FEFF`), potenzialmente utilizzabili per alterare visivamente la lettura dei comandi.
  - I messaggi d'errore stampati su `stderr` riportavano percorsi o testi non sanitizzati.
- **Impatto:** Possibile corruzione del layout TUI, spoofing visivo dei comandi o stampa di sequenze di controllo sul terminale.
- **Rimedio:** Estesa `CTRL_CHARS_RE` a C0 (incluso `\n` dopo l'espansione di `\t`), C1, BiDi override e caratteri zero-width; introdotto helper `_stderr()` che sanitizza i messaggi prima della stampa.

### SEC-05 — Scrittura config non atomica, symlink-following e `XDG_CONFIG_HOME` relativo
- **Severità:** Bassa
- **Area interessata:** `default_config_paths()`, `save_config()`
- **Descrizione:**
  - `save_config()` scriveva direttamente con `open(cfg_path, "w")`: seguiva eventuali symlink, poteva troncare il file in caso di interruzione (`SIGTERM`/`SIGHUP`) e usava i permessi della `umask` predefinita.
  - `default_config_paths()` accettava percorsi relativi in `XDG_CONFIG_HOME`, contravvenendo alla specifica XDG Base Directory.
- **Impatto:** Possibile sovrascrittura indesiderata tramite symlink, corruzione del file INI su chiusura improvvisa o caricamento/salvataggio di configurazioni nella directory corrente.
- **Rimedio:** Validazione `os.path.isabs()` su `XDG_CONFIG_HOME`; rifiuto dei symlink su `cfg_path`; creazione della directory con permessi `0o700` e scrittura atomica tramite file temporaneo (`0o600`, `fsync` + `os.replace()`).

### SEC-06 — Lettura senza limiti di dimensione (OOM / DoS)
- **Severità:** Bassa
- **Area interessata:** `read_lines()`, `load_config()`
- **Descrizione:** Le letture da file, da `stdin` (`-`) e dal file di configurazione INI non imponevano alcun tetto massimo ai byte caricati in memoria.
- **Impatto:** L'apertura accidentale o malevola di file molto grandi o device speciali (es. `/dev/zero`, `/dev/urandom`) poteva provocare esaurimento di memoria (OOM) o blocco del processo.
- **Rimedio:** Introdotto un lettore limitato (`_read_bounded_bytes()`) con soglie sicure (10 MiB per crontab, 1 MiB per `config.ini`).

### SEC-07 — Crash non gestito (`ValueError`) su cifre Unicode o campi numerici lunghi
- **Severità:** Bassa
- **Area interessata:** `parse_entries()`
- **Descrizione:** `str.isdigit()` restituisce `True` anche per caratteri numerici Unicode non convertibili da `int()` (come gli apici `²`), causando un'eccezione `ValueError` non gestita. Su Python 3.11+, anche stringhe numeriche oltre 4300 cifre sollevano `ValueError`.
- **Impatto:** Chiusura anomala dell'applicazione con traceback all'apertura di crontab contenenti campi orari malformati.
- **Rimedio:** Validazione stretta `isascii()`, `isdigit()`, lunghezza `<= 2` e intervallo cron valido (`0 <= ora <= 23`, `0 <= minuto <= 59`) con fallback testuale sicuro.

### SEC-08 — Risoluzione del binario `crontab` tramite `PATH` utente
- **Severità:** Informativa (Hardening)
- **Area interessata:** `CrontabLoader.find_crontab_binary()`
- **Descrizione:** L'invocazione di `crontab -l` tramite solo nome eseguibile si affidava interamente al `PATH` dell'ambiente corrente.
- **Impatto:** In ambienti con `PATH` non fidato o manipolato (o in esecuzione con privilegi elevati), poteva essere eseguito un binario `crontab` diverso da quello di sistema.
- **Rimedio:** Introdotto `find_crontab_binary()`, che dà precedenza ai percorsi standard di sistema (`/usr/bin:/bin:/usr/sbin:/sbin`) con fallback al `PATH` solo se assente nei percorsi standard.

---

### Ciclo 2 — Post-`v1.9.0` (Backup, Recovery, Audit Log e CLI) — Risolti in `v1.9.1`

### SEC-09 — Escape ANSI / BiDi non sanitizzati su `stdout` in `--diff`, `--restore` e `--list-backups`
- **Severità:** Media
- **Area interessata:** `BackupStore._parse_meta()`, `BackupStore.format_list_table()`, `main()` (`--diff`, `--restore`, `--backup`, `--log`)
- **Descrizione:** Mentre la TUI sanitizzava ogni stringa tramite `TextSanitizer.sanitize()`, l'output CLI di `--diff`, dell'anteprima pre-conferma di `--restore` e di alcuni campi metadati di `--list-backups` (`created_at`, `sha256`, `backup_dir`) veniva stampato direttamente su `stdout`.
- **Impatto:** Una riga contenente sequenze ANSI/CSI/OSC o BiDi override (`\u202e`) nella crontab o in uno snapshot poteva alterare visivamente il diff prima che l'amministratore confermasse `--restore` con `yes`, o iniettare sequenze di controllo nel terminale.
- **Rimedio:** Sanitizzati con `TextSanitizer.sanitize()` tutti i campi caricati in `BackupStore._parse_meta()`, la tabella `format_list_table()` e tutte le righe di output CLI di `--diff`, `--restore`, `--backup` e `--log`.

### SEC-10 — TOCTOU su `--restore` CLI e backup pre-restore potenzialmente obsoleto in TUI
- **Severità:** Media
- **Area interessata:** `BackupStore.restore_snapshot()`, `CronLensApp._handle_backup_modal_key()`, `main()` (`--restore`)
- **Descrizione:**
  - In CLI (`--restore`), il contenuto live veniva letto prima del prompt interattivo `input()` e riutilizzato dopo la conferma senza verificare se la crontab live o lo snapshot su disco fossero cambiati nel frattempo.
  - In TUI (`v` → `R` → `Y`), il backup preventivo pre-restore salvava `self.raw_text` (catturato all'avvio della sessione TUI) anziché rileggere `crontab -l` al momento del ripristino.
- **Impatto:** Modifiche concorrenti alla crontab in produzione potevano essere sovrascritte senza essere salvate nel backup pre-restore, oppure uno snapshot sostituito tra anteprima e conferma poteva essere applicato con un `SHA-256` diverso.
- **Rimedio:** Aggiunto il parametro `expected_sha256` a `BackupStore.restore_snapshot()` per bloccare qualsiasi variazione tra anteprima e applicazione; in CLI `--restore` la crontab live viene riletta dopo la conferma (`yes`) interrompendo il ripristino se è cambiata; in TUI il ripristino rilegge `CrontabLoader.read_system_crontab_optional()` prima di creare il backup pre-restore.

### SEC-11 — INI Injection in `ConfigStore._serialize()`
- **Severità:** Media
- **Area interessata:** `ConfigStore._serialize()`
- **Descrizione:** I campi stringa `theme`, `backup_dir` e `audit_log_file` venivano interpolati nel file `config.ini` senza rimuovere `\n` e `\r`.
- **Impatto:** Un percorso POSIX contenente caratteri di newline (legale su ext4/xfs) o un parametro CLI alterato poteva iniettare nuove chiavi o sezioni INI (es. `[audit]\nenabled = false`) al salvataggio con `w`.
- **Rimedio:** Tutti i campi stringa serializzati in `ConfigStore._serialize()` passano ora da `TextSanitizer.sanitize(...).strip()`.

### SEC-12 — Letture file senza `O_NOFOLLOW` / `S_ISREG` (TOCTOU symlink & blocco FIFO)
- **Severità:** Bassa
- **Area interessata:** `BoundedReader`, `ConfigStore.load()`, `BackupStore._parse_meta()`, `BackupStore.load_snapshot()`, `AuditLogger.read_entries()`, `CrontabLoader._read_file()`
- **Descrizione:** Le letture su disco usavano `open(path, "rb")` dopo `os.path.islink()` (finestra TOCTOU) senza verificare tramite `fstat()` che il descrittore aperto fosse un file regolare (`S_ISREG`), esponendo l'apertura a possibili blocchi su FIFO/named pipe o sostituzioni symlink.
- **Impatto:** Possibile blocco locale su FIFO o bypass del controllo symlink tra check e `open()`.
- **Rimedio:** Introdotto `BoundedReader.read_regular_file()` con `os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK` + controllo `stat.S_ISREG(os.fstat(fd))` per configurazione, snapshot e audit log; aggiunto rifiuto esplicito di FIFO e socket in `CrontabLoader._read_file()`.

### SEC-13 — `SENSITIVE_ENV_VARS` incompleta (`HOME`, `CDPATH`, `IFS`, `LD_AUDIT`, opzioni runtime)
- **Severità:** Bassa
- **Area interessata:** `CronParser.SENSITIVE_ENV_VARS`
- **Descrizione:** Mancavano variabili ad alto impatto in ambito cron/shell, in particolare `HOME` (che dirotta `. $HOME/.bash_profile;`), `CDPATH` (che dirotta i `cd <dir_relativa>`), `IFS`, `LD_AUDIT`, `PYTHONSTARTUP`, `PERL5LIB`, `RUBYLIB`, `NODE_OPTIONS` e `JAVA_TOOL_OPTIONS`.
- **Impatto:** Direttive in grado di alterare l'esecuzione dei job non venivano evidenziate dal badge `env: N!` né dal marcatore `[!]` nel modale ambiente.
- **Rimedio:** Esteso `CronParser.SENSITIVE_ENV_VARS` per includere tutte le variabili sopra indicate.

### SEC-14 — Hardening di `CrontabLoader.write_system_crontab()`
- **Severità:** Bassa
- **Area interessata:** `CrontabLoader.write_system_crontab()`, `CrontabLoader.find_crontab_binary()`
- **Descrizione:** `write_system_crontab()` usava `subprocess.run(..., capture_output=True)` senza tetto sui byte di `stderr`/`stdout`, senza rifiutare byte NUL (`\x00`) né verificare `MAX_CRONTAB_BYTES` prima di invocare `crontab -`.
- **Impatto:** Rischio di troncamento silenzioso della crontab su byte NUL o consumo di memoria non limitato su stderr anomalo.
- **Rimedio:** Rifiuto esplicito di `\x00` e payload oltre `MAX_CRONTAB_BYTES`; sostituito `subprocess.run` con `Popen` + `Timer` + drenaggio limitato (`64 KiB`) e sanitizzazione del messaggio d'errore; ampliati i percorsi di sistema preferiti a `/usr/bin:/bin:/usr/sbin:/sbin`.

### SEC-15 — Race condition in rotazione `AuditLogger`, permessi directory e `session_end` duplicato
- **Severità:** Bassa
- **Area interessata:** `AuditLogger.log()`, `BoundedReader.ensure_private_dir()`, `main()`
- **Descrizione:**
  - `AuditLogger._rotate_if_needed()` poteva eseguire rotazioni concorrenti senza lock, perdendo file ruotati.
  - `os.makedirs(..., mode=0o700, exist_ok=True)` non restringeva i permessi di directory `cronlens`/`backups` preesistenti con permessi più permissivi (es. `0o755`).
  - Su `curses.error`, `main()` registrava sia `session_end | error` sia `session_end | ok` nel blocco `finally`.
- **Impatto:** Perdita parziale di log in scenari concorrenti, visibilità dei nomi file ad altri utenti locali su server multi-utente o traccia audit contraddittoria.
- **Rimedio:** Introdotto lock esclusivo `fcntl.flock` (POSIX) attorno a rotazione e append di `AuditLogger`, `BoundedReader.ensure_private_dir()` con rafforzamento `0o700` sulle directory di proprietà dell'utente e guardia `session_end_logged` in `main()`.

### SEC-16 — Race condition su ID snapshot concorrenti (`--force`) e `@macro` malformate
- **Severità:** Informativa (Hardening)
- **Area interessata:** `BackupStore.create_snapshot()`, `CronParser.parse_skipped_lines()`, `CronParser.parse_entries()`
- **Descrizione:** Due esecuzioni concorrenti di `--backup --force` nello stesso secondo potevano calcolare lo stesso ID e sovrascrivere lo snapshot precedente; inoltre una riga `@daily` priva di comando in crontab utente non veniva segnalata in `skipped_lines`.
- **Impatto:** Possibile perdita di uno snapshot concorrente o riga malformata non evidenziata dal badge `skipped: N!`.
- **Rimedio:** Prenotazione atomica dell'ID snapshot tramite `os.open(..., O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW, 0o600)` con incremento automatico del suffisso su `FileExistsError`; rilevamento delle righe `@macro` prive di comando in `parse_skipped_lines()` e scarto coerente in `parse_entries()`.

---

## 4. Affidabilità operativa e sicurezza in produzione (SRE Hardening — `v1.9.2` & `v2.0.2`)

Oltre ai 16 rilievi di sicurezza applicativa (`SEC-01`–`SEC-16`), `cronlens` è stato verificato sui principali vettori di rischio operativo su server di produzione (RAM, disco pieno, NFS/PAM, picchi CPU, spin-loop su PTY morto, definizioni JSON malformate, integrità crontab e terminali SSH):

| Vettore di rischio | Mitigazioni implementate |
| --- | --- |
| **RAM / OOM** | Letture a blocchi (`64 KiB`) con limiti hard: `10 MiB` crontab/stdin/audit, `1 MiB` config, `512 KiB` definizioni JSON esterne, `256 KiB` metadati snapshot, `64 KiB` stderr subprocess; tail audit dal fondo `64 KiB` (`O(tail)` I/O); `max_list_snapshots = 2000`; `max_tui_diff_lines = 5000`. |
| **Disco pieno (`ENOSPC`)** | Rotazione audit log (`5 MiB × 4` file max ~20 MiB), retention backup (`keep = 50` con deduplicazione `SHA-256`), cleanup automatico dei file `.cron`/`.json` orfani in caso di errore di scrittura e limite `MAX_SUFFIX_ATTEMPTS = 1000`. |
| **Hang su NFS / LDAP / PAM** | Lock `fcntl.flock` non bloccante (`LOCK_EX \| LOCK_NB`, max 20 retry × 25 ms = 0,5s) in `AuditLogger.log()`; `proc.wait(timeout=2.0)` nei `finally` di `CrontabLoader`; polling live `crontab -l` ogni `10s` con backoff esponenziale fino a `60s` su errori ripetuti. |
| **Picchi CPU / Loop infiniti** | Regex lineari `O(n)` anti-ReDoS; `MAX_FIELD_LEN = 256` e `MAX_NEXT_RUN_ITERS = 5000` in `CronSchedule`; cache per minuto di `Next Up` (45× più veloce su 2k job); watchdog anti-spin-loop su PTY morto/SSH drop; fallback diff lineare `O(N)` oltre `4000` righe (325× più veloce). |
| **Definizioni JSON esterne** | Whitelist stretta nomi in `DefinitionRegistry` (`^[a-z0-9_]{1,64}$`), letture `O_NOFOLLOW \| O_NONBLOCK` + `S_ISREG` anti-symlink, tetto ricorsione `max_json_depth = 16`, parser difensivi `_safe_int`/`_safe_float`/`_safe_compile` e whitelist chiusa in `WidgetFactory` (niente `eval`/`getattr`). |
| **Integrità `crontab` live** | Modalità read-only di default; `restore_snapshot()` protegge sempre lo snapshot target dal pruning (`protect_ids`) anche con `keep = 1`; avviso esplicito in CLI (`WARNING: Target snapshot ... is EMPTY (0 jobs)`) prima di ripristinare snapshot vuoti. |
| **`$HOME` in sola lettura** | `AuditLogger.log()`, `ConfigStore` e `BackupStore` catturano tutti gli `OSError` degradando in modo pulito senza interrompere la TUI. |
| **Terminali SSH / SecureCRT** | `curses.wrapper` + handler `SIGTERM`/`SIGHUP` + `CronLensApp._disable_mouse()` (`curses.mousemask(0)`) nel `finally` di `run()` + isolamento `except curses.error` attorno a `widget.render()`. |

---

## 5. Verifica

Tutte le correzioni (`SEC-01`–`SEC-16` e SRE hardening) sono verificate tramite test di regressione automatici nella suite standard-library `test_cronlens.py`:

```bash
python3 -m unittest -v test_cronlens.py
```

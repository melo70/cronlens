# Security Audit — cronlens

*Language: **Italiano** · [English](./SECURITY_AUDIT.md)*

**Data analisi:** 2026-12-20  
**Target:** `cronlens.py` (revisione pre-hardening)  
**Tipologia:** Analisi statica del codice sorgente (white-box)  
**Stato complessivo:** Tutte le vulnerabilità rilevate sono state corrette e verificate tramite test automatici (`test_cronlens.py`).

---

## 1. Sommario esecutivo

`cronlens` è un visualizzatore TUI (`curses`) in sola lettura per `crontab`, privo di dipendenze esterne. L'architettura di base presenta una superficie di attacco ridotta:

- Nessun utilizzo di `shell=True`, `eval()`, `exec()`, `pickle` o deserializzazione insicura.
- Invocazione di `crontab -l` con lista di argomenti statica e timeout di 10 secondi.
- Parsing INI con `configparser.ConfigParser(interpolation=None)`.
- Ripristino pulito del terminale su `SIGINT`, `SIGTERM` e `SIGHUP`.

L'audit ha comunque individuato **3 criticità di severità Media**, **4 di severità Bassa** e **1 nota di Hardening (Informativa)**, legate soprattutto all'affidabilità della rappresentazione dei job (rischio di occultamento comandi in contesto di audit), alla sanitizzazione dei caratteri per il terminale, alla gestione sicura dei file di configurazione e alla resilienza contro input anomali (DoS/OOM/ReDoS).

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
| SEC-08 | Risoluzione del binario `crontab` tramite `PATH` utente | **Informativa** | CWE-426 / Untrusted Search Path | Risolto |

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
- **Area interessata:** `read_lines()`
- **Descrizione:** L'invocazione di `crontab -l` tramite solo nome eseguibile si affidava interamente al `PATH` dell'ambiente corrente.
- **Impatto:** In ambienti con `PATH` non fidato o manipolato (o in esecuzione con privilegi elevati), poteva essere eseguito un binario `crontab` diverso da quello di sistema.
- **Rimedio:** Introdotto `_find_crontab_binary()`, che dà precedenza ai percorsi standard di sistema (`/usr/bin:/bin`) con fallback al `PATH` solo se assente nei percorsi standard.

---

## 4. Verifica

Tutte le correzioni (`SEC-01`–`SEC-08`) sono verificate tramite test di regressione automatici nella suite standard-library `test_cronlens.py`:

```bash
python3 -m unittest -v test_cronlens.py
```

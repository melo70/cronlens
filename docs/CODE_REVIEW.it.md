# Code Review — cronlens

*Language: **Italiano** · [English](./CODE_REVIEW.md)*

**Data analisi:** 2026-12-26 (ciclo 1: `REV-01`–`REV-12`) · 2026-12-28 (ciclo 2: `REV-13`–`REV-20`, `v1.9.2` → risolti in `v1.9.3`)  
**Target:** `cronlens.py` (`v1.9.3`), `test_cronlens.py`, `pyproject.toml`, `man/`  
**Tipologia:** Analisi statica completa (architettura, affidabilità, sicurezza residua, UX e copertura test)  
**Riferimenti correlati:** [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md) · [Guida al codice (`guida-al-codice-cronlens.md`)](./guida-al-codice-cronlens.md)

---

## 1. Sommario esecutivo

`cronlens` presenta un'architettura solida e pulita: script a file singolo senza dipendenze esterne, compatibile con Python 3.7+ (`from __future__ import annotations`), suddiviso in classi OOP coese secondo il principio di singola responsabilità (`TextSanitizer`, `BoundedReader`, `ConfigStore`, `CrontabLoader`, `CronParser`, `ThemeManager`, `CursesRenderer`, `CronLensApp`).

La postura di sicurezza già applicata nell'audit precedente (`SEC-01`–`SEC-08`) copre efficacemente i rischi principali (niente `shell=True`/`eval`, split LF rigoroso, regex anti-ReDoS, sanitizzazione C0/C1/BiDi, scrittura atomica di `config.ini` con controllo symlink e permessi `0700`/`0600`, gestione `SIGINT`/`SIGTERM`/`SIGHUP`).

Questa revisione individua **1 bug di priorità Alta**, **2 criticità di priorità Media**, **3 problemi di priorità Bassa** e **6 miglioramenti minori** (UX, parsing, prestazioni e copertura test), tutti risolvibili mantenendo il vincolo *zero-dependency* e la compatibilità Python 3.7+.

---

## 2. Tabella riepilogativa

| ID | Titolo | Priorità | Categoria | Area (`cronlens.py`) | Stato |
| --- | --- | --- | --- | --- | --- |
| REV-01 | Caratteri Unicode residui in modalità ASCII / locale `LC_ALL=C` (testo invisibile) | **Alta** | Bug / Compatibilità | `TextSanitizer.truncate`, `safe_addnstr`, footer | Risolto |
| REV-02 | Modali non scrollabili con troncamento silenzioso (blind spot audit) | **Media** | Audit / UX | `draw_detail_modal`, `draw_env_modal` | Risolto |
| REV-03 | `ENV_VAR_RE` non riconosce spazi attorno a `=` (`KEY = VALUE`) | **Media** | Parsing / Audit | `CronParser.ENV_VAR_RE` | Risolto |
| REV-04 | Campo morto `ColorPalette.sel_fg` ignorato in `ThemeManager.build_theme` | **Bassa** | Bug / Qualità | `ColorPalette`, `ThemeManager.build_theme` | Risolto |
| REV-05 | Limite di memoria `crontab -l` verificato dopo l'allocazione completa | **Bassa** | Hardening / Memoria | `CrontabLoader._read_system_crontab` | Risolto |
| REV-06 | Overflow larghezza colonne in vista `5-fields` su terminali stretti | **Bassa** | Layout / UX | `CursesRenderer.compute_widths` | Risolto |
| REV-07 | Sostituzione `~` imprecisa nel messaggio di salvataggio config | **Info** | Bug minore | `ConfigStore.save` | Risolto |
| REV-08 | Latenza del tasto `Esc` in `curses` (`ESCDELAY` non configurato) | **Info** | UX | `main` / `CronLensApp.run` | Risolto |
| REV-09 | Filtro live non include `cron_expression` in vista `5-fields` | **Info** | UX | `CronEntry.matches_filter` | Risolto |
| REV-10 | Limiti noti del parser (`shlex`, `%` cron, `.bash_profile`, `/etc/crontab`) | **Info** | Parsing | `CronParser` | Risolto |
| REV-11 | Ricalcolo completo di filtro/sort/larghezze a ogni tasto premuto | **Info** | Prestazioni | `CronLensApp.run`, `_visible_entries` | Risolto |
| REV-12 | Flag CLI asimmetrici, fallback silenzioso `--theme` e scrittura bottom-right | **Info** | CLI / Rendering | `main`, `_render_footer` | Risolto |
| REV-13 | Flag one-off (`--no-log`, `--backup-dir`) + salvataggio `w` sovrascrivono `[audit]`/`[backup]` in `config.ini` | **Alta** | Bug reale | `_save_preferences`, `CronLensApp.__init__` | Risolto (`v1.9.3`) |
| REV-14 | Mouse wheel nel modale Backup sposta il cursore senza azzerare `backup_confirm_restore_id` | **Media** | Bug UX / Sicurezza | `_handle_mouse_event` | Risolto (`v1.9.3`) |
| REV-15 | `--backup-keep -1` / `--tail -1` convertiti in `0` (illimitato) e azioni CLI conflittuali ignorate | **Media** | Bug CLI | `main` | Risolto (`v1.9.3`) |
| REV-16 | In TUI, `S` (backup rapido) e `v`→`d` (diff) lavoravano su `self.raw_text` dell'avvio | **Media** | Bug operativo | `_create_tui_backup`, `_handle_backup_modal_key` | Risolto (`v1.9.3`) |
| REV-17 | Duplicazione ~100 righe in `CrontabLoader` e funzione `main()` monolitica (674 righe) | **Media** | Architettura | `CrontabLoader`, `main`, `_cli_*` | Risolto (`v1.9.3`) |
| REV-18 | `assert` in produzione (`python -O`), `filter_text` senza cap e overflow `year > 9999` in `next_run()` | **Bassa** | Difensivo | `_handle_mouse_event`, `_handle_filter_key`, `CronSchedule.next_run` | Risolto (`v1.9.3`) |
| REV-19 | `BackupStore._parse_meta()` accettava `sha256` malformati o contatori negativi/booleani | **Bassa** | Validazione | `BackupStore._parse_meta` | Risolto (`v1.9.3`) |
| REV-20 | Gap test su `write_system_crontab`/flag CLI, guardie POSIX su Windows e doc `.audit.lock` | **Info** | Test & Docs | `test_cronlens.py`, `man/cronlens.5` | Risolto (`v1.9.3`) |

---

## 3. Dettaglio dei rilievi

### REV-01 — Caratteri Unicode residui in modalità ASCII / locale `LC_ALL=C`
- **Priorità:** Alta
- **Area interessata:** `TextSanitizer.truncate()` (righe 227–234), `CursesRenderer.safe_addnstr()` (righe 1139–1154), `CursesRenderer.draw_detail_modal()` (riga 1306), `CronLensApp._render_footer()` (riga 1608)
- **Descrizione:**
  - `TextSanitizer.truncate()` appende sempre l'ellissi Unicode `"…"` (`U+2026`), anche quando `ascii_mode=True`.
  - Il footer del modale di dettaglio (`"Esc/Enter/q: close  ↑↓: job ..."`) e la barra di aiuto principale (`" ↑↓/jk: move ..."`) contengono sempre le frecce Unicode `↑↓` anche con `--ascii` o locale non UTF-8.
  - `CursesRenderer.safe_addnstr()` cattura `except (curses.error, ValueError): pass`. In Python `UnicodeEncodeError` è una sottoclasse di `ValueError`: su terminali con `LC_ALL=C` o `LANG=POSIX`, `win.addnstr()` solleva `UnicodeEncodeError` su qualsiasi stringa contenente `↑↓` o `…` e l'eccezione viene silenziata.
- **Impatto:** Su ambienti legacy/SSH con locale ASCII — esattamente il caso d'uso per cui esiste `--ascii` — **l'intera barra di aiuto in basso, il footer del modale e ogni cella troncata vengono renderizzati completamente vuoti**.
- **Intervento consigliato:**
  - Aggiungere un parametro `ascii_mode: bool = False` a `TextSanitizer.truncate()` (usando `"..."` o `"~"` in modalità ASCII invece di `"…"`).
  - Sostituire `"↑↓"` con `"Up/Dn"` nei footer quando `ascii_mode=True`.
  - In `safe_addnstr()`, gestire `UnicodeEncodeError` con fallback `clean.encode("ascii", "replace").decode("ascii")` anziché scartare l'intera riga.

---

### REV-02 — Modali non scrollabili con troncamento silenzioso
- **Priorità:** Media
- **Area interessata:** `CursesRenderer.draw_detail_modal()` (righe 1239–1312), `CursesRenderer.draw_env_modal()` (righe 1315–1374)
- **Descrizione:** Entrambi i modali tagliano le righe visualizzate a `rendered_lines[:max_content_rows]` senza supportare lo scorrimento verticale né mostrare un indicatore di righe omesse.
- **Impatto:**
  - In `draw_env_modal()`, se un crontab definisce molte variabili d'ambiente (o valori molto lunghi su più righe) prima di una variabile critica (es. `LD_PRELOAD` o `BASH_ENV`), l'header mostra `env: N!`, ma l'utente non può scorrere fino in fondo per ispezionarla.
  - In `draw_detail_modal()`, comandi molto lunghi vengono tagliati sul campo `Cron line` proprio dove servirebbe il controllo completo.
- **Intervento consigliato:**
  - Introdurre un offset di scroll per il modale (es. `env_modal_offset`, `detail_modal_offset`) navigabile con `↑`/`↓`/`PgUp`/`PgDn` (nel modale ambiente) o `PgUp`/`PgDn` (nel modale dettaglio, dove `↑`/`↓` cambia job), mostrando un indicatore nel titolo o nel footer (es. `[1-12/28]` o `... N more lines`).

---

### REV-03 — `ENV_VAR_RE` non riconosce spazi attorno a `=`
- **Priorità:** Media
- **Area interessata:** `CronParser.ENV_VAR_RE` (riga 571), `CronParser.parse_env_vars()` (righe 640–646), `CronParser.parse_entries()` (righe 649–656)
- **Descrizione:** La regex `^[A-Za-z_][A-Za-z0-9_]*=` non accetta spazi facoltativi prima di `=`. Nelle implementazioni Vixie cron e cronie, assegnazioni come `PATH = /usr/bin` o `LD_PRELOAD = /tmp/evil.so` sono sintatticamente valide (`name = value`).
- **Impatto:** Le direttive con spazi prima di `=` non appaiono nel modale `e` né nel contatore `env: N!`. Se hanno meno di 6 token vengono ignorate silenziosamente; se il valore contiene almeno 4 spazi (`>= 6` token) possono essere interpretate erroneamente come job cron.
- **Intervento consigliato:** Aggiornare la regex in `re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")` (in `is_sensitive_env()` `.split("=", 1)[0].strip()` gestisce già gli spazi correttamente).

---

### REV-04 — Campo morto `ColorPalette.sel_fg` ignorato in `ThemeManager.build_theme`
- **Priorità:** Bassa
- **Area interessata:** `ColorPalette` (riga 140), `ThemeManager.PALETTES` (righe 695–995), `ThemeManager.build_theme()` (righe 1082–1110)
- **Descrizione:** Tutte le 18 palette dichiarano esplicitamente `sel_fg`, ma `build_theme()` ignora `palette.sel_fg` e sovrascrive il valore con:
  ```python
  sel_fg = curses.COLOR_BLACK if palette.sel_bg in cls.WHITE_BACKGROUNDS else curses.COLOR_WHITE
  ```
- **Impatto:** Codice morto in 18 definizioni di palette; inoltre su sfondi chiari non bianchi (`Sunset` `COLOR_YELLOW`, `Retro Amber` `COLOR_YELLOW`, `Gruvbox` `214`, `Pastel` `153`) il foreground forzato a bianco riduce il contrasto su molti terminali.
- **Intervento consigliato:** Rispettare `palette.sel_fg` direttamente in `build_theme()` (impostando `curses.COLOR_BLACK` sulle palette con `sel_bg` chiaro) oppure rimuovere il campo inutilizzato se si preferisce la regola automatica estesa ai colori chiari.

---

### REV-05 — Limite di memoria in `_read_system_crontab()` applicato dopo l'allocazione
- **Priorità:** Bassa
- **Area interessata:** `CrontabLoader._read_system_crontab()` (righe 523–558)
- **Descrizione:** A differenza di `_read_file()` e `_read_stdin()` (che leggono incrementalmente con `BoundedReader.read_bytes()`), `_read_system_crontab()` usa `subprocess.run(..., capture_output=True)` e controlla `len(res.stdout.encode(...)) > cls.MAX_CRONTAB_BYTES` solo *dopo* aver caricato tutto `stdout` in memoria (eseguendo inoltre una ri-codifica UTF-8 completa).
- **Impatto:** In caso di output anomalo o binario `crontab` compromesso, il limite di 10 MiB non previene l'allocazione iniziale.
- **Intervento consigliato:** Usare `subprocess.Popen` con lettura tramite `BoundedReader.read_bytes(proc.stdout, cls.MAX_CRONTAB_BYTES, "crontab -l")` e gestione del timeout con `proc.kill()` + `proc.wait()`.

---

### REV-06 — Overflow larghezza colonne in `compute_widths()` su terminali stretti
- **Priorità:** Bassa
- **Area interessata:** `CursesRenderer.compute_widths()` (righe 1186–1209)
- **Descrizione:** In modalità 7 colonne (`--full-cron`), `gaps = 12` e `usable = max(total_width - 2 - gaps, cols * 3)` forza `usable >= 21`, quindi `usable + gaps + 2 >= 35`. Su terminali di larghezza compresa tra 24 e 34 colonne (ammessi dal controllo `max_x < 24` in `CronLensApp.run`), la somma delle larghezze supera `total_width`. Inoltre, quando il clamp `max(3, ...)` produce un `diff < 0`, `widths[-1] = max(3, widths[-1] + diff)` non riduce le altre colonne.
- **Impatto:** Non causa eccezioni grazie a `safe_addnstr()`, ma le colonne finali (`DIR`, `COMMAND`) vengono troncate fuori schermo.
- **Intervento consigliato:** Ridurre progressivamente le colonne più larghe quando `sum(widths) > usable` oppure abbassare il separatore tra colonne da 2 spazi a 1 spazio su terminali stretti (`total_width < 50`).

---

### REV-07 — Sostituzione `~` imprecisa in `ConfigStore.save()`
- **Priorità:** Info
- **Area interessata:** `ConfigStore.save()` (riga 435)
- **Descrizione:** `cfg_path.replace(os.path.expanduser("~"), "~", 1)` sostituisce la prima occorrenza come semplice sottostringa: se `HOME=/home/user` e `cfg_path=/home/user2/config.ini`, il messaggio mostra `~2/config.ini`.
- **Intervento consigliato:** Verificare `home = os.path.expanduser("~")` e sostituire solo se `cfg_path == home` o `cfg_path.startswith(home + os.sep)`.

---

### REV-08 — Latenza del tasto `Esc` in `curses` (`ESCDELAY`)
- **Priorità:** Info
- **Area interessata:** `main()` (riga 1753) / `CronLensApp.run()` (riga 1412)
- **Descrizione:** Non viene configurato `ESCDELAY`. Su diverse distribuzioni Linux con `ncurses`, il default è `1000 ms`, causando un ritardo percepibile alla pressione di `Esc` per chiudere i modali o annullare il filtro.
- **Intervento consigliato:** Impostare `os.environ.setdefault("ESCDELAY", "25")` prima di `curses.wrapper(app.run)` (compatibile con Python 3.7+, senza dipendere da `curses.set_escdelay` introdotto in 3.9).

---

### REV-09 — Filtro live non cerca in `cron_expression`
- **Priorità:** Info
- **Area interessata:** `CronEntry.matches_filter()` (righe 107–116)
- **Descrizione:** Il filtro cerca in `directory`, `script`, `raw_cmd`, `ora_label` e `freq_label`, ma non in `cron_expression`. In vista `5-fields`, cercare `"30 05"` non trova un job con `ora_label == "05:30"`.
- **Intervento consigliato:** Aggiungere `or query_lower in self.cron_expression.lower()` in `matches_filter()`.

---

### REV-10 — Limiti noti del parser `CronParser`
- **Priorità:** Info
- **Area interessata:** `CronParser` (righe 586–690)
- **Descrizione:**
  - `split_executable_and_options()` usa `shlex.split()` seguito da `" ".join(tokens[1:])`, perdendo le virgolette originali nelle `Options` del modale (mentre `Cron line` resta integra); comandi concatenati (`cd /dir && ./a.sh && ./b.sh`) finiscono parzialmente sotto `Options` (`&& ./b.sh`).
  - `REDIRECT_RE` non esclude `%`, che in Vixie cron (se non escapato come `\%`) viene convertito in newline/stdin per il comando.
  - `PROFILE_RE` riconosce solo `. $HOME/.bash_profile;` e `. ~/.bash_profile;` (non `source`, `.profile` o `&&`).
  - I crontab di sistema a 6 campi (`/etc/crontab`, `/etc/cron.d/*`, con campo `user`) non sono supportati: il nome utente viene accorpato al comando.
  - Le righe malformate (`len(parts) < 6`) vengono ignorate senza contatore o avviso.
- **Intervento consigliato:** Escludere `%` da `REDIRECT_RE`, valutare `shlex.join` (o preservare la sottostringa originale dopo `tokens[0]`) per `Options`, e documentare esplicitamente l'ambito *user crontab* (5 campi) o aggiungere un flag dedicato `--system-crontab` se richiesto.

---

### REV-11 — Ricalcolo di filtro, ordinamento e larghezze a ogni keypress
- **Priorità:** Info
- **Area interessata:** `CronLensApp.run()` (righe 1422–1468), `_visible_entries()` (righe 1470–1480), `_render()` (righe 1528–1530)
- **Descrizione:** `_visible_entries()` e `CursesRenderer.compute_widths()` vengono ricalcolati sull'intera lista di job a ogni tasto premuto, inclusi i semplici spostamenti del cursore (`j`/`k`/`↑`/`↓`).
- **Impatto:** Trascurabile su crontab tipici (10–200 righe), ma percepibile su file molto grandi vicini al limite di 10 MiB.
- **Intervento consigliato:** Cachare `visible` con chiave `(self.filter_text, self.sort_idx)` e le larghezze colonne con chiave `(len(visible), self.full_cron, self.raw_mode, max_x)` (invalidando al cambio di filtro/sort/vista).

---

### REV-12 — Piccoli miglioramenti CLI e rendering footer
- **Priorità:** Info
- **Area interessata:** `main()` (righe 1753–1810), `CronLensApp._render_footer()` (righe 1584–1615)
- **Descrizione:**
  - Quando `config.ini` abilita opzioni come `view = full`, `raw = true`, `color = false` o `borders = ascii`, mancano flag CLI inversi (`--compact`, `--clean`, `--color`, `--unicode`, `--sort`) per sovrascriverle in una singola esecuzione.
  - `--theme <nome_inesistente>` ripiega silenziosamente su `Classic` senza un avviso su `stderr`.
  - `_render_footer()` scrive fino a `max_x` sulla riga `max_y - 1`: usare `max_x - 1` evita il tentativo di scrittura sulla cella in basso a destra che in `curses` solleva un'eccezione (catturata da `safe_addnstr`) a ogni frame.

---

### Ciclo 2 — Extreme Code Review post-`v1.9.2` (`REV-13`–`REV-20`) — Risolti in `v1.9.3`

- **`REV-13` (Alta):** `CronLensApp` conserva ora separatamente `persisted_config` per `[backup]`/`[audit]`, impedendo che flag CLI one-off (`--no-log`, `--log-file`, `--backup-dir`, `--backup-keep`) sovrascrivano permanentemente `config.ini` alla pressione di `w`.
- **`REV-14` (Media):** Lo scorrimento con la rotellina del mouse nel modale Backup azzera sempre `backup_confirm_restore_id`, evitando conferme `Y` su uno snapshot diverso da quello evidenziato.
- **`REV-15` (Media):** `main()` rifiuta con `parser.error()` valori negativi per `--backup-keep`/`--tail` e combinazioni conflittuali di azioni CLI (`--log`, `--list-themes`, `--list-backups`, `--backup`, `--diff`, `--restore`).
- **`REV-16` (Media):** Introdotto `CronLensApp._current_raw_text()` per rileggere live `crontab -l` (ricaricando la vista se cambiata) prima di `S` (quick backup) e `v`→`d` (diff).
- **`REV-17` (Media):** Estratto `CrontabLoader._run_crontab_list()` eliminando ~100 righe duplicate e spezzata `main()` nei 5 helper CLI `_cli_show_log`, `_cli_list_backups`, `_cli_backup`, `_cli_diff` e `_cli_restore`.
- **`REV-18` (Bassa):** Rimosso `assert rect is not None` dal codice di produzione, aggiunto limite `MAX_FILTER_LEN = 256` sul filtro live e protetto `CronSchedule.next_run()` contro overflow `year > 9999`.
- **`REV-19` (Bassa):** Validazione `SHA256_RE` (64 hex) e interi non negativi (escludendo `bool`) in `BackupStore._parse_meta()`.
- **`REV-20` (Info):** Aggiunti 7 nuovi test (`test_rev13`–`test_rev20`), rese 100% verdi le esecuzioni cross-platform (`62/62 OK` anche su Windows) e documentato `.audit.lock` in `man 5 cronlens` (EN/IT).

---

## 4. Copertura dei test (`test_cronlens.py`)

La suite `test_cronlens.py` verifica efficacemente tutte le regressioni di sicurezza (`SEC-01`–`SEC-08`), il campione `sample_crontab.txt` e lo stato base di `ThemeManager` / `CronLensApp`.

Aree scoperte consigliate per l'estensione della suite:
1. **Rendering ASCII / `LC_ALL=C`**: test su `TextSanitizer.truncate`, `safe_addnstr` e footer con `ascii_mode=True` e codifica ASCII simulata.
2. **Modali e scroll**: test con `> 30` variabili d'ambiente e comandi molto lunghi per verificare l'assenza di troncamento non raggiungibile.
3. **`ENV_VAR_RE` con spazi**: test di regressione per `PATH = /usr/bin` e `LD_PRELOAD = /tmp/lib.so`.
4. **Controller `CronLensApp`**: test unitari per `_handle_filter_key()`, `_handle_detail_modal_key()`, `_handle_env_modal_key()`, `PgUp`/`PgDn`, `g`/`G` e ordinamento per `directory`.
5. **Layout stretto**: test di `CursesRenderer.compute_widths()` con 7 colonne e `total_width` compreso tra 24 e 40.
6. **Precedenza configurazione e gestione errori**: test su `main()` (`defaults < config.ini < CLI`), INI malformati, fallback `~/.cronlens.ini`, errori di `CrontabLoader`.

> **Nota ambientale (Windows):** su Windows l'esecuzione diretta di `python -m unittest test_cronlens.py` fallisce in fase di import con `ModuleNotFoundError: No module named '_curses'` se non è installato `windows-curses`. Il comportamento è coerente con il target POSIX/Linux/macOS dichiarato in `pyproject.toml`.

---

## 5. Piano d'azione suggerito (in ordine di priorità)

1. **Quick wins ad alto impatto:** `REV-01` (fix completo modalità ASCII / `LC_ALL=C`), `REV-03` (`\s*=` in `ENV_VAR_RE`), `REV-04` (utilizzo effettivo di `palette.sel_fg`), `REV-08` (`ESCDELAY=25`), `REV-07` (fix prefisso `~`) e `REV-09` (filtro su `cron_expression`).
2. **Miglioramenti strutturali:** `REV-02` (scroll nei modali dettaglio/ambiente con indicatore di posizione) e `REV-06` (gestione larghezze su terminali stretti in `5-fields`).
3. **Hardening e prestazioni:** `REV-05` (`Popen` + `BoundedReader` su `crontab -l`), `REV-11` (cache di `_visible_entries` e `compute_widths`), `REV-10` (esclusione `%` in `REDIRECT_RE`) e ampliamento di `test_cronlens.py`.

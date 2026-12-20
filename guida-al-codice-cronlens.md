# Guida completa al codice di `cronlens.py`

Questo documento spiega l'architettura orientata agli oggetti (OOP), le classi e i costrutti Python utilizzati in `cronlens.py`. L'obiettivo è doppio: comprendere in profondità come funziona uno script `curses` pronto per la produzione e sicuro, e sapere esattamente dove intervenire per personalizzare parsing, configurazione, colori, tasti o layout senza introdurre regressioni.

---

## 1. Architettura OOP generale e flusso di esecuzione

`cronlens.py` è strutturato come script a file singolo, privo di dipendenze esterne, organizzato in classi coese secondo il **principio di singola responsabilità (SRP)**, con `main()` come unico entry point top-level. Tenere separati modelli dati, I/O sicuro, parsing, gestione temi e disegno `curses` rende ogni livello facilmente testabile (`test_cronlens.py`) e manutenibile.

| Livello | Classi | Responsabilità |
|---|---|---|
| **Dominio e Modelli** | `_SignalExit`, `CronEntry`, `AppConfig`, `ColorPalette`, `Theme` | Modelli strutturati, metodi di dominio (`CronEntry.matches_filter`, `Theme.monochrome`) ed eccezione controllata per i segnali. |
| **Sanitizzazione e I/O sicuro** | `TextSanitizer`, `BoundedReader` | Sanitizzazione per terminale/Unicode (C0/C1/BiDi/zero-width), troncamento, `stderr` sicuro, letture limitate in memoria e split rigoroso su LF. |
| **Configurazione** | `ConfigStore` | Risoluzione percorsi XDG/legacy, lettura difensiva INI e salvataggio atomico anti-symlink (`0700`/`0600`). |
| **Sorgenti e Parsing** | `CrontabLoader`, `CronParser` | Lettura da `stdin` (`-`), file locale o `crontab -l` di sistema; parsing dei job (`CronEntry`) e delle variabili d'ambiente (`KEY=VALUE`). |
| **Temi e Rendering** | `ThemeManager`, `CursesRenderer` | Catalogo delle 18 palette, cache dei color pair, calcolo colonne, disegno righe, modale di dettaglio job e modale variabili d'ambiente. |
| **Controller TUI e CLI** | `CronLensApp`, `main()` | Macchina a stati interattiva (navigazione, filtro, ordinamento, modali, redraw, salvataggio), parsing CLI, gestione segnali e `curses.wrapper`. |

Il flusso dall'avvio all'uscita segue cinque fasi:

1. **Ambiente e configurazione (`main` + `ConfigStore.load`)**: imposta `locale`, legge gli argomenti CLI (`argparse`), carica `config.ini` (`~/.config/cronlens/config.ini` o `~/.cronlens.ini`) se presente, applica la priorità `default < config.ini < flag CLI` e decide tra bordi Unicode o ASCII.
2. **Lettura sorgente (`CrontabLoader.load_lines`)**: legge byte con limite massimo da `stdin` (`-`), da file locale oppure da `crontab -l` (privilegiando `/usr/bin:/bin`, con timeout di 10s) e divide le righe rigorosamente su `\n` tramite `BoundedReader.split_cron_lines`.
3. **Parsing e sanitizzazione (`CronParser`)**: estrae le direttive di ambiente `KEY=VALUE` (`parse_env_vars`), rimuove caratteri di controllo/BiDi (`TextSanitizer.sanitize`), separa in modo sicuro `.bash_profile`, redirect e `cd` (`clean_command`) e costruisce la lista di `CronEntry` (`parse_entries`).
4. **Protezione segnali e avvio TUI (`main` + `curses.wrapper`)**: verifica che `stdout` sia un TTY interattivo (`isatty()`), registra gli handler per `SIGTERM` e `SIGHUP`, istanzia `CronLensApp` e avvia `curses.wrapper(app.run)`.
5. **Ciclo interattivo (`CronLensApp.run`)**: filtra e ordina i job in memoria, disegna tabella e modali tramite `CursesRenderer` sul buffer virtuale (`noutrefresh` + `doupdate`) e smista i tasti per stato fino all'uscita.

---

## 2. Intestazione, compatibilità Python e librerie importate

```python
#!/usr/bin/env python3
from __future__ import annotations
```

Lo **shebang** (`#!/usr/bin/env python3`) avvia lo script con il primo `python3` nel `PATH`. `from __future__ import annotations` rimanda la valutazione delle annotazioni di tipo (come `str | None` o `list[CronEntry]`), garantendo la compatibilità con **Python 3.7+** (incluso **Python 3.9** su Linux enterprise).

Tutti i moduli importati appartengono alla **libreria standard** Python:

| Modulo | Funzione nello script |
|---|---|
| `argparse` | Analizza i parametri CLI (`--config`, `--theme`, `--raw`, `--full-cron`, `--ascii`, `--no-color`, `source`) e genera `--help`. |
| `configparser` | Legge il file INI (`config.ini`) con `interpolation=None`. |
| `curses` | Gestisce la TUI, le coppie colore, i modali centrati e la lettura Unicode dei tasti (`get_wch`). |
| `dataclasses` | Genera costruttori e metodi per `CronEntry`, `AppConfig`, `ColorPalette` e `Theme`. |
| `locale` | Rileva la codifica reale del terminale (`CODESET`) per il fallback automatico Unicode/ASCII. |
| `os` | Gestisce i descrittori `/dev/tty` (`open`, `dup2`, `close`), i permessi (`chmod`, `makedirs`), `fsync`, i controlli symlink e `os.replace` atomico. |
| `re` | Espressioni regolari precompilate in tempo lineare per parsing cron, pulizia comandi e sanitizzazione. |
| `shlex` | Divide comandi e opzioni rispettando le virgolette in stile shell POSIX. |
| `shutil` | Individua il binario `crontab` privilegiando i percorsi di sistema (`/usr/bin:/bin`). |
| `signal` | Intercetta `SIGTERM` e `SIGHUP` per ripristinare sempre il terminale. |
| `subprocess` | Esegue `crontab -l` in sicurezza (`shell=False`, timeout 10 secondi). |
| `sys` | Accesso a `stdin`, `stdout`, `stderr` e `sys.exit()`. |
| `tempfile` | Crea file temporanei `0600` nella stessa directory per il salvataggio atomico di `config.ini`. |
| `textwrap` | Manda a capo automaticamente i testi lunghi nei modali di dettaglio e ambiente. |

---

## 3. Eccezione controllata e modelli di dominio

### `_SignalExit`
Eredita da `BaseException` (come `KeyboardInterrupt` e `SystemExit`) anziché da `Exception`, così nessun blocco `except Exception:` può catturarla per errore: risale direttamente attraverso `curses.wrapper` garantendo il ripristino del terminale su `SIGTERM`/`SIGHUP`.

### Modelli `@dataclass`
* **`CronEntry`**: rappresenta un job cron (`index`, 5 campi cron, `ora_label`, `freq_label`, `directory`, `script`, `executable`, `options`, `profile`, `redirect`, `raw_cmd`, `raw_line`, `sort_time`) ed espone:
  * le property `cron_expression` e `schedule_summary` per il modale di dettaglio;
  * `matches_filter(query_lower)` per il filtro live;
  * `row_cells(full_cron, raw_mode)` per le celle della tabella.
* **`AppConfig`**: raccoglie tutte le preferenze utente (`theme`, `color`, `borders`, `full_cron`, `raw`, `sort`, `config_path`) con i relativi default.
* **`ColorPalette`** (`@dataclass(frozen=True)`): definizione immutabile dei colori di una palette nel catalogo `ThemeManager.PALETTES`.
* **`Theme`**: contiene gli attributi interi `curses` già pronti, oltre al factory method `Theme.monochrome()` (che elimina duplicazioni nel fallback B/N) e `cell_attrs(full_cron)`.

---

## 4. Sanitizzazione e I/O sicuro (`TextSanitizer`, `BoundedReader`)

### `TextSanitizer`
* **`CTRL_CHARS_RE`**: copre tutti i caratteri di controllo C0 (`\x00-\x1f`, inclusi `\n` e `\x1b`), i controlli C1 (`\x7f-\x9f`, inclusi CSI/OSC 8-bit), i caratteri Unicode BiDi override (`\u202a-\u202e`, `\u2066-\u2069`) e i caratteri zero-width (`\u200b-\u200f`, `\ufeff`).
* **`sanitize(text)`**: espande `\t` in spazio singolo e rimuove `CTRL_CHARS_RE`, prevenendo crash `ncurses` su byte nulli, terminal injection e spoofing visivo BiDi.
* **`truncate(text, width)`**: accorcia una stringa a `width` caratteri aggiungendo `"…"`.
* **`stderr(msg)`**: sanitizza i messaggi di errore/avviso prima di stamparli su `sys.stderr`.

### `BoundedReader`
* **`read_bytes(stream, max_bytes, label)`**: legge stream binari a blocchi di 64 KiB fino a `max_bytes + 1`, sollevando `ValueError` oltre la soglia per evitare esaurimento di memoria (OOM) su file enormi o device speciali (`/dev/zero`, `/dev/urandom`).
* **`split_cron_lines(text)`**: divide rigorosamente su LF (`\n`), rimuovendo al più un singolo `\r` finale per compatibilità CRLF. A differenza di `str.splitlines()`, eventuali separatori non-LF (`\r`, `\v`, `\f`, `\u2028`, ecc.) dentro un comando non possono spezzare la riga e nascondere comandi successivi.

---

## 5. Persistenza della configurazione (`ConfigStore`)

`ConfigStore` centralizza tutta la gestione di `config.ini` con limite `MAX_CONFIG_BYTES = 1 MiB`:

* **`default_paths()` e `resolve_path(explicit_path)`**: rispetta `$XDG_CONFIG_HOME` **solo se è un percorso assoluto** (secondo la specifica XDG Base Directory), con fallback su `~/.config/cronlens/config.ini` e sul percorso legacy `~/.cronlens.ini`.
* **`load(explicit_path)`**: legge in modo limitato tramite `BoundedReader.read_bytes`, analizza con `ConfigParser(interpolation=None)`, valida le opzioni `view` (`compact`, `full`, `full-cron`, `5-fields`) e `sort` (`original`, `time`, `directory`, `dir`) e gestisce in sicurezza valori malformati.
* **`save(config)`**:
  1. Rifiuta destinazioni symlink (`os.path.islink`) per evitare sovrascritture indesiderate.
  2. Crea la directory padre con permessi restrittivi `0o700`.
  3. Scrive atomicamente su file temporaneo `0o600` (`tempfile.mkstemp`), esegue `flush()` + `os.fsync()`, ricontrolla il symlink e sostituisce con `os.replace()`.

---

## 6. Caricamento e parsing del crontab (`CrontabLoader`, `CronParser`)

### `CrontabLoader`
Gestisce le tre sorgenti di input con `MAX_CRONTAB_BYTES = 10 MiB` e `TIMEOUT_SEC = 10`:
* **`_read_stdin()` (`-`)**: verifica subito `sys.stdout.isatty()`, apre `/dev/tty`, legge byte limitati da `sys.stdin.buffer` e collega `/dev/tty` al descrittore `0` (`os.dup2`) per restituire una tastiera funzionante a `curses`.
* **`_read_file(source)`**: apre in binario con lettura limitata ed errori chiari su `stderr`.
* **`_read_system_crontab()`**: individua `crontab` tramite `find_crontab_binary()` (privilegiando `/usr/bin:/bin` rispetto al `PATH` utente), esegue `[crontab_bin, "-l"]` senza shell, applica il timeout di 10s e verifica la dimensione dell'output.

### `CronParser`
* **Regex indurite in tempo lineare**:
  * `REDIRECT_RE`: usa un confine a larghezza zero `(?:(?<=^)|(?<=\s))` per esecuzione lineare `O(n)` (anti-ReDoS) ed esclude metacaratteri di controllo/sostituzione shell (`;`, `&`, `|`, `` ` ``, `()`, `<>`) dal target del redirect, così eventuali comandi concatenati restano sempre visibili.
  * `CD_RE`: esclude analogamente i metacaratteri shell dalla directory catturata.
  * `PROFILE_RE`: isola `. $HOME/.bash_profile;` o `. ~/.bash_profile;`.
* **Variabili d'ambiente (`parse_env_vars` e `is_sensitive_env`)**: estrae le righe `KEY=VALUE` e segnala le variabili critiche per l'esecuzione (`SHELL`, `PATH`, `LD_PRELOAD`, `LD_LIBRARY_PATH`, `BASH_ENV`, `ENV`, `PROMPT_COMMAND`, `PYTHONPATH`, `PERL5OPT`, `RUBYOPT`).
* **Validazione sicura degli orari (`parse_entries` e `_format_schedule_time`)**: verifica `isascii()`, `isdigit()`, lunghezza `<= 2` e intervalli cron validi (`0 <= ora <= 23`, `0 <= minuto <= 59`) prima di chiamare `int()`, evitando crash `ValueError` con cifre Unicode non-ASCII (es. `²`) o campi numerici enormi.

---

## 7. Gestione temi e rendering Curses (`ThemeManager`, `CursesRenderer`)

### `ThemeManager`
Incapsula il catalogo delle 18 palette (`PALETTES`: 12 universali a 8 colori + 6 estese a 256 colori), l'inizializzazione colori (`init_curses_colors`), la regola di contrasto automatico su sfondo bianco, la cache del tema attivo (`current_theme` / `invalidate_cache`) e i comandi `toggle_color()` / `cycle_palette()`.

### `CursesRenderer`
Raccoglie tutte le primitive stateless di disegno `curses`:
* **`safe_addnstr`** e **`draw_box`** (con `insstr` sull'angolo inferiore destro per evitare errori di cursore fuori schermo).
* **`compute_widths`**, **`format_row`** e **`draw_colored_row`** per il calcolo dinamico delle colonne e il disegno colorato delle righe.
* **`draw_detail_modal`**: disegna il modale centrato a 8 campi del job con `textwrap.wrap` e `noutrefresh()`.
* **`draw_env_modal`**: disegna il modale centrato delle variabili d'ambiente del crontab (`e`), marcando con `[!]` ed evidenziando quelle sensibili.

---

## 8. Controller interattivo (`CronLensApp`) ed entry point (`main`)

`CronLensApp` sostituisce la vecchia `run_tui()` monolitica separando stato, disegno e gestione tasti:
* **`run(stdscr)`**: inizializza `curses` ed esegue il ciclo principale di rendering e input.
* **`_visible_entries()`**: applica filtro live (`CronEntry.matches_filter`) e ordinamento (`original`, `time`, `directory`).
* **`_render(...)` e `_render_footer(...)`**: disegnano header (incluso il badge `env: N` / `env: N!`), tabella, footer/messaggi di stato e il modale eventualmente aperto.
* **Smistamento tasti per stato**: `_handle_resize_or_redraw`, `_handle_env_modal_key`, `_handle_detail_modal_key`, `_handle_filter_key`, `_handle_main_key` e `_save_preferences` (che costruisce un `AppConfig` e lo salva tramite `ConfigStore.save`).

`main()` resta un entry point snello: imposta `locale`, legge i flag `argparse`, fonde `ConfigStore.load` con i flag CLI, carica e analizza il crontab, crea `CronLensApp`, installa gli handler `SIGTERM`/`SIGHUP` e lancia `curses.wrapper(app.run)`.

---

## 9. Ricettario pratico per modificare il codice manualmente

| Obiettivo della modifica | Punto esatto in `cronlens.py` | Cosa cambiare |
|---|---|---|
| Aggiungere o modificare un tema colore | `ThemeManager.PALETTES` | Duplicare un elemento `ColorPalette(...)` cambiando `name` e `*_fg` / `sel_bg`. Impostare `requires_256=True` per palette 256-colori. |
| Cambiare il tema predefinito all'avvio | `config.ini` (tasto `w`) oppure `AppConfig.theme` | Premere `w` nella TUI oppure cambiare `theme: str = "Classic"` in `AppConfig`. |
| Cambiare i percorsi predefiniti di `config.ini` | `ConfigStore.default_paths()` | Aggiornare i componenti del percorso XDG o del fallback legacy. |
| Ripulire altri profili oltre a `.bash_profile` | `CronParser.PROFILE_RE` | Estendere la regex (es. `(?:bash_profile|profile|kshrc)`). |
| Segnalare altre variabili d'ambiente sensibili | `CronParser.SENSITIVE_ENV_VARS` | Aggiungere i nomi in maiuscolo al `frozenset`. |
| Cambiare l'etichetta `"daily"` | `CronParser.parse_entries()` | Modificare la stringa assegnata a `freq_label`. |
| Aggiungere o riordinare i campi nel modale dettaglio | `CursesRenderer.draw_detail_modal()` | Modificare la lista `fields` di tuple `(etichetta, valore, attributo)`. |
| Regolare timeout di `crontab -l` o limiti di memoria | `CrontabLoader.TIMEOUT_SEC`, `CrontabLoader.MAX_CRONTAB_BYTES`, `ConfigStore.MAX_CONFIG_BYTES` | Modificare le costanti di classe. |
| Aggiungere o cambiare una scorciatoia da tastiera | `CronLensApp._handle_main_key()` (e `_handle_detail_modal_key()` / `_handle_env_modal_key()`) | Aggiungere un ramo `elif key == "<tasto>":` negli handler di stato interessati. |

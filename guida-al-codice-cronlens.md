# Guida completa al codice di `cronlens.py`

Questo documento spiega riga per riga l'architettura, le funzioni e i costrutti Python utilizzati in `cronlens.py`. L'obiettivo è doppio: comprendere in profondità come funziona uno script `curses` pronto per la produzione e sapere esattamente dove mettere le mani per personalizzare parsing, configurazione, colori, tasti o layout senza introdurre bug.

---

## 1. Architettura generale e flusso di esecuzione

Lo script segue una pipeline lineare in cinque fasi: acquisizione dell'input testuale e delle preferenze utente, trasformazione in oggetti strutturati, avvio sicuro dell'ambiente terminale, ciclo interattivo di disegno e lettura tasti, e infine ripristino garantito del terminale. Separare nettamente il parsing dei dati e la configurazione dalla logica grafica di `curses` permette di testare e modificare le regole del crontab senza toccare l'interfaccia utente.

Il percorso completo dall'avvio all'uscita segue questa sequenza ordinata:

1. **Inizializzazione ambiente e configurazione (`main` + `load_config`)**: imposta la localizzazione del sistema (`locale`), legge gli argomenti da riga di comando (`argparse`), carica l'eventuale file `config.ini` (`~/.config/cronlens/config.ini` o `~/.cronlens.ini`) e applica la priorità `default < config.ini < flag CLI`, determinando anche se il terminale supporta UTF-8 oppure richiede il fallback ASCII.
2. **Lettura sorgente (`read_lines`)**: legge le righe da `stdin` (`-`), da un file su disco oppure eseguendo `crontab -l` con un timeout massimo di 10 secondi.
3. **Parsing e sanitizzazione (`parse_entries`)**: scarta commenti e righe vuote, rimuove caratteri di controllo pericolosi (`sanitize_text`), separa profilo, directory, eseguibile, opzioni e redirect (`clean_command`), e costruisce una lista di oggetti `CronEntry`.
4. **Protezione segnali e avvio TUI (`main` + `curses.wrapper`)**: verifica che `stdout` sia un terminale interattivo (`isatty()`), registra gli handler per `SIGTERM` e `SIGHUP`, e delega a `curses.wrapper` il controllo dello schermo.
5. **Ciclo interattivo (`run_tui`)**: filtra e ordina le righe in memoria, calcola le larghezze delle colonne, disegna tabella e finestra modale su buffer virtuale (`noutrefresh` + `doupdate`), e reagisce ai tasti letti con `read_key` (incluso il salvataggio delle preferenze con `w`) fino all'uscita.

---

## 2. Intestazione, compatibilità Python e librerie importate

Le prime righe del file definiscono come il sistema operativo deve lanciare lo script, quali regole di compatibilità applicare ai tipi di dato e quali moduli della libreria standard caricare.

```python
#!/usr/bin/env python3
from __future__ import annotations
```

Lo **shebang** (`#!/usr/bin/env python3`) indica alla shell Unix di eseguire il file usando il primo interprete `python3` trovato nel `PATH` dell'utente, evitando percorsi rigidi come `/usr/bin/python3`. Subito dopo la docstring descrittiva compare `from __future__ import annotations`: in Python questa direttiva speciale modifica il comportamento del compilatore prima ancora di eseguire il codice. Normalmente Python valuta le annotazioni di tipo (come `source: str | None`) nel momento in cui definisce la funzione; su Python 3.9 e precedenti l'operatore `|` tra tipi non esisteva e causava un `TypeError` all'avvio. Con `from __future__ import annotations`, Python conserva le annotazioni come semplici stringhe inerti a runtime, rendendo lo script compatibile da **Python 3.7** in poi (incluso **Python 3.9.25**).

Ogni modulo importato appartiene alla **libreria standard** di Python, quindi non richiede installazioni via `pip`. La tabella seguente riassume il ruolo di ciascun modulo all'interno dello script.

| Modulo | Funzione nello script |
|---|---|
| `argparse` | Analizza i parametri da riga di comando (`--config`, `--theme`, `--raw`, `--full-cron`, `--ascii`, `--no-color`, sorgente) e genera `--help`. |
| `configparser` | Legge il file INI delle preferenze utente (`config.ini`) senza interpolazione di variabili e senza dipendenze esterne. |
| `curses` | Gestisce l'interfaccia testuale interattiva (TUI), i colori, le finestre sovrapposte e la lettura dei tasti. |
| `locale` | Legge la configurazione linguistica e la codifica reale del terminale (`CODESET`) per decidere tra bordi Unicode e ASCII. |
| `os` | Esegue operazioni POSIX sui descrittori di file (`os.open`, `os.dup2`, `os.close`) per recuperare `/dev/tty` e gestisce percorsi di configurazione (`expanduser`, `makedirs`). |
| `re` | Fornisce le espressioni regolari per riconoscere e ripulire variabili, `cd`, `.bash_profile` e redirect. |
| `shlex` | Spezza una stringa di comando rispettando virgolette singole e doppie (come farebbe una shell POSIX). |
| `signal` | Intercetta i segnali di terminazione `SIGTERM` e `SIGHUP` per chiudere la sessione `curses` in modo pulito. |
| `subprocess` | Esegue il comando esterno `crontab -l` in un processo figlio isolato, catturando output e timeout. |
| `sys` | Fornisce accesso a `stdin`, `stdout`, `stderr` e `sys.exit()` per terminare con codici di errore espliciti. |
| `textwrap` | Spezza automaticamente righe molto lunghe su più righe all'interno della finestra centrale di dettaglio. |
| `dataclasses` | Genera automaticamente classi strutturate (`CronEntry`, `AppConfig`, `ColorPalette`, `Theme`) riducendo il codice ripetitivo. |

---

## 3. Espressioni regolari (Regex) e costanti globali

Subito dopo gli import, lo script definisce cinque espressioni regolari precompilate con `re.compile(...)` e una costante numerica per il timeout. Precompilare una regex a livello di modulo significa che Python la traduce in automa una sola volta all'avvio, invece di ricompilarla per ogni singola riga del crontab.

```python
ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
CD_RE = re.compile(r"^cd\s+([^\s;&]+)\s*(?:&&|;)\s*(.+)$")
PROFILE_RE = re.compile(r"^(\.\s+(?:\$HOME|~)/\.bash_profile)\s*;\s*")
REDIRECT_RE = re.compile(r"\s*((?:>>?|2>>?|&>)\s*\S+(?:\s+2>&1)?|2>&1)\s*$")
CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
CRONTAB_TIMEOUT_SEC = 10
```

Il prefisso `r"..."` indica una **raw string** (stringa grezza): dice a Python di non interpretare i backslash `\` come sequenze di escape, lasciandoli intatti per il motore delle regex. Ecco cosa riconosce esattamente ciascun pattern:

* **`ENV_VAR_RE`**: intercetta righe di impostazione variabili come `PATH=/usr/bin` o `SHELL=/bin/bash`. Il simbolo `^` impone l'inizio riga, `[A-Za-z_]` il primo carattere valido di un identificatore, `[A-Za-z0-9_]*` eventuali caratteri successivi e `=` il segno di assegnazione.
* **`CD_RE`**: separa la directory dal comando vero e proprio quando la riga inizia con `cd <dir> && <cmd>` oppure `cd <dir>; <cmd>`. Le parentesi tonde `(...)` creano due **gruppi di cattura**: il primo (`[^\s;&]+`) prende il percorso fermandosi al primo spazio, `;` o `&`; il secondo (`(.+)`) cattura tutto il resto del comando. Il gruppo `(?:&&|;)` usa `?:` per creare un gruppo **non-catturante** (serve solo per l'alternativa `&&` oppure `;` senza sprecare un indice di gruppo).
* **`PROFILE_RE`**: riconosce il caricamento iniziale del profilo, come `. $HOME/.bash_profile;` o `. ~/.bash_profile;`. Il backslash davanti a `\$` e `\.` serve perché nelle regex `$` e `.` hanno un significato speciale e vanno resi letterali.
* **`REDIRECT_RE`**: individua i redirect alla fine della riga (`$`), come `>/dev/null 2>&1`, `>> /var/log/job.log`, `2>&1` o `2>> err.log`. Il carattere `?` rende opzionali il secondo `>` (append) e la coda `2>&1`.
* **`CTRL_CHARS_RE`**: seleziona i caratteri di controllo ASCII non stampabili (escludendo spazio `0x20` e newline), inclusi il byte nullo `\x00`, il campanello `\x07`, l'escape `\x1b` (usato dai colori ANSI) e il carattere `DEL` (`\x7f`).

---

## 4. Eccezione controllata e modelli dati (`@dataclass`)

Per gestire i segnali POSIX e rappresentare in modo ordinato job, configurazione e colori, il codice definisce una classe di eccezione personalizzata e quattro `dataclass`.

### Perché `_SignalExit` eredita da `BaseException`

```python
class _SignalExit(BaseException):
    def __init__(self, signum: int) -> None:
        super().__init__(f"Signal {signum}")
        self.signum = signum
```

In Python quasi tutte le eccezioni applicative ereditano da `Exception`, ma esiste una classe superiore chiamata `BaseException` da cui ereditano `KeyboardInterrupt` (`Ctrl+C`) e `SystemExit`. Facendo ereditare `_SignalExit` da `BaseException`, nessun blocco generico `except Exception:` lungo il codice può catturarla per sbaglio: l'eccezione risale direttamente fino al `try ... except` in `main()`, passando attraverso `curses.wrapper` che esegue il ripristino del terminale prima di uscire.

### Le quattro `@dataclass`

Il decoratore `@dataclass` genera automaticamente il costruttore `__init__`, la rappresentazione testuale e i metodi di confronto partendo dai soli nomi e tipi dei campi.

* **`CronEntry`**: rappresenta un singolo job estratto dal crontab. Contiene l'indice progressivo originale (`index`), i 5 campi (`minute`, `hour`, `dom`, `month`, `dow`), le etichette leggibili per la tabella (`ora_label`, `freq_label`), i componenti isolati del comando (`directory`, `script`, `executable`, `options`, `profile`, `redirect`), i testi grezzi (`raw_cmd`, `raw_line`) e la tupla `sort_time: tuple[int, int, str]` usata per ordinare cronologicamente i job (in Python le tuple vengono confrontate elemento per elemento: prima l'ora, poi i minuti, infine il testo).
* **`AppConfig`**: raccoglie tutte le preferenze persistenti dell'utente con i relativi valori predefiniti (`theme = "Classico"`, `color = True`, `borders = "auto"`, `full_cron = False`, `raw = False`, `sort = "original"`, `config_path = ""`).
* **`ColorPalette`**: è decorata con `@dataclass(frozen=True)`, che rende l'oggetto **immutabile** (una volta creato un tema nell'elenco `PALETTES`, nessun punto del codice può alterarne i colori per errore). Contiene i colori di foreground/background per ogni sezione e due flag booleani con valori predefiniti: `bold_sections = True` e `requires_256 = False`.
* **`Theme`**: contiene gli attributi interi già pronti per `curses` (risultato di `curses.color_pair(n) | curses.A_BOLD`), pronti per essere passati direttamente alle funzioni di disegno.

Il catalogo `PALETTES` è una lista di 18 istanze di `ColorPalette`: le prime 12 usano le costanti universali a 8 colori (`curses.COLOR_CYAN`, `curses.COLOR_YELLOW`, ecc.), mentre le ultime 6 (*Nord, Dracula, Gruvbox, Solarized, Pastello, Synthwave*) usano indici numerici da `0` a `255` e impostano `requires_256=True`.

---

## 5. Gestione della configurazione (`resolve_config_path`, `load_config`, `save_config`)

Per permettere all'utente di avviare `cronlens` con il proprio tema, layout e ordinamento preferiti senza dover digitare ogni volta i flag da riga di comando, lo script gestisce un file INI tramite il modulo standard `configparser`.

### Risoluzione del percorso (`default_config_paths` e `resolve_config_path`)

La funzione `default_config_paths()` restituisce due percorsi standard:
1. Il percorso **XDG**: `$XDG_CONFIG_HOME/cronlens/config.ini` (oppure `~/.config/cronlens/config.ini` se la variabile d'ambiente non è impostata).
2. Il percorso **legacy**: `~/.cronlens.ini`.

`resolve_config_path(explicit_path)` applica questa logica:
* Se l'utente ha passato `--config <percorso>`, espande `~` (`os.path.expanduser`) e verifica se il file esiste su disco.
* Altrimenti controlla prima se esiste il file XDG, poi quello legacy. Se nessuno dei due esiste ancora, restituisce comunque il percorso XDG come destinazione predefinita per un eventuale salvataggio futuro con il tasto `w`.

### Lettura difensiva (`load_config`)

`load_config(explicit_path)` istanzia un `AppConfig` con i valori predefiniti e gestisce gli errori in modo differenziato:
* Se `--config` punta a un file inesistente, termina subito con codice `1` e un messaggio chiaro su `stderr` (errore esplicito dell'utente).
* Se invece il file predefinito non esiste, restituisce silenziosamente i default.
* Usa `configparser.ConfigParser(interpolation=None)`: disabilitare l'interpolazione (`interpolation=None`) impedisce che eventuali caratteri `%` nei valori causino errori di parsing.
* Legge la sezione `[ui]` tollerando valori in inglese e in italiano (es. `view = compact` / `compatto`, `sort = time` / `orario`) e ignorando eventuali valori booleani malformati (`except ValueError: pass`) invece di bloccare l'avvio.

### Salvataggio dalla TUI (`save_config`)

Quando l'utente preme `w` o `W` nella tabella principale, `save_config(...)` scrive un file INI pulito e commentato:
1. Normalizza i valori interni della TUI (es. converte `originale` / `orario` nei nomi canonici `original` / `time`).
2. Crea automaticamente la directory padre con `os.makedirs(parent, exist_ok=True)`.
3. Scrive il file in UTF-8 e restituisce una tupla `(ok: bool, messaggio: str)` che `run_tui` mostra nel footer per informare l'utente dell'esito (con il percorso abbreviato tramite `~`).

---

## 6. Sanitizzazione e costruzione dei temi colore

Prima che qualsiasi stringa arrivi al terminale, e prima che `curses` applichi i colori, intervengono tre funzioni di sicurezza e adattamento.

### `sanitize_text(text)`

```python
def sanitize_text(text: str) -> str:
    if not text:
        return ""
    cleaned = text.replace("\x00", "").replace("\t", " ")
    return CTRL_CHARS_RE.sub("", cleaned)
```

In C, la libreria `ncurses` tratta `\x00` come terminatore di stringa: passarlo a Python/curses solleva `ValueError: embedded null byte`. Analogamente, un carattere `\t` (tabulazione) altera la larghezza visiva delle colonne, e una sequenza di escape `\x1b[...` inserita in un commento o comando del crontab potrebbe alterare i colori del terminale (terminal injection). `sanitize_text` sostituisce i tab con spazi singoli e cancella tutti i caratteri di controllo tramite `CTRL_CHARS_RE.sub("", cleaned)`.

### `available_palettes()` e `build_theme(...)`

La funzione `available_palettes()` usa `getattr(curses, "COLORS", 8)` per leggere in sicurezza quanti colori supporta il terminale corrente (default `8` se l'attributo non è ancora popolato) e restituisce una **list comprehension** che esclude i temi `requires_256=True` sui terminali a 8 colori.

La funzione `build_theme(has_colors, color_enabled, palette, default_bg)` traduce una `ColorPalette` in un oggetto `Theme` seguendo quattro passaggi:

1. **Modalità Bianco/Nero o capacità insufficiente**: se i colori sono disabilitati dall'utente (`b` o `--no-color`), non supportati dal terminale, oppure se `COLOR_PAIRS < 10` (servono 9 coppie da `1` a `9`), restituisce subito un `Theme` basato solo sugli attributi monocromatici `curses.A_BOLD`, `curses.A_REVERSE` e `curses.A_DIM`.
2. **Inizializzazione delle coppie colore**: chiama `curses.init_pair(id, fg, bg)` per associare ogni numero da `1` a `9` a una coppia (colore testo, colore sfondo). Lo sfondo standard usa `default_bg` (`-1` per mantenere lo sfondo trasparente/nativo del terminale, oppure `curses.COLOR_BLACK` su terminali vecchi).
3. **Regola automatica di contrasto sulla riga evidenziata**: controlla se `palette.sel_bg` appartiene all'insieme `white_bgs = {curses.COLOR_WHITE, 15, 231, 255}` (i codici del bianco sia a 8 colori sia nelle estensioni a 16/256 colori). Usa un'**espressione condizionale ternaria** (`curses.COLOR_BLACK if palette.sel_bg in white_bgs else curses.COLOR_WHITE`) per garantire testo nero su sfondo bianco e testo bianco su qualsiasi altro sfondo colorato.
4. **Combinazione bit-a-bit (`|`)**: combina la coppia di colore con il grassetto (`curses.color_pair(4) | sec_bold`). In `curses`, gli attributi grafici sono bitmask intere: l'operatore `|` somma i flag senza sovrascriverli.

---

## 7. Acquisizione dell'input (`read_lines`)

La funzione `read_lines(source: str | None) -> list[str]` gestisce tre sorgenti diverse e applica regole difensive rigorose su encoding, file descriptor e timeout.

### Caso 1: Lettura da pipe (`source == "-"`)

Quando si lancia `crontab -l | python3 cronlens.py -`, lo standard input (`fd 0`) del processo Python è collegato alla pipe e si chiude appena i dati finiscono. Se `curses` provasse a leggere i tasti da `fd 0`, otterrebbe immediatamente EOF e si bloccherebbe o uscirebbe. La funzione risolve il problema in modo deterministico:

1. Verifica subito `sys.stdout.isatty()`: se anche l'output è rediretto su un file, esce immediatamente con codice `1` prima ancora di allocare memoria per leggere `stdin`.
2. Apre in sola lettura il dispositivo del terminale interattivo reale con `tty_fd = os.open("/dev/tty", os.O_RDONLY)`.
3. Legge tutti i byte dalla pipe tramite `sys.stdin.buffer.read()` (usando `.buffer` per avere byte grezzi) e li decodifica con `decode("utf-8", errors="replace")`. Il parametro `errors="replace"` sostituisce eventuali byte non-UTF8 (come caratteri accentati salvati in `latin-1`) con il carattere di sostituzione Unicode, evitando crash con `UnicodeDecodeError`.
4. Chiama `os.dup2(tty_fd, 0)`: questa system call duplica il descrittore del terminale sopra il file descriptor `0` (`stdin`), restituendo a `curses` una tastiera interattiva funzionante.
5. Nel blocco `finally:`, chiude sempre `tty_fd` con `os.close(tty_fd)` per evitare di lasciare descrittori di file aperti.

### Caso 2: Lettura da file su disco (`if source:`)

Apre il file in sola lettura (`"r"`) usando il **context manager** `with open(...) as fh:`, che garantisce la chiusura automatica del file anche in caso di eccezione. Cattura separatamente `FileNotFoundError`, `IsADirectoryError`, `PermissionError` e il generico `OSError`, stampando un messaggio leggibile su `sys.stderr` e uscendo con `sys.exit(1)`.

### Caso 3: Lettura diretta con `crontab -l`

Esegue il comando di sistema tramite `subprocess.run(["crontab", "-l"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CRONTAB_TIMEOUT_SEC)`. Passare una lista di argomenti (senza `shell=True`) impedisce qualsiasi interpretazione da parte della shell, mentre `timeout=10` fa sollevare `subprocess.TimeoutExpired` se il comando dovesse bloccarsi su PAM o su un filesystem di rete lento.

---

## 8. Parsing del crontab (`split_executable_and_options`, `clean_command`, `parse_entries`)

Questa sezione trasforma le righe grezze in oggetti `CronEntry` pronti per la visualizzazione e il filtraggio.

### `split_executable_and_options(script_cmd)`

Usa `shlex.split(text)` per dividere il comando dal resto dei suoi parametri rispettando eventuali virgolette (ad esempio `--opt 'a b'` resta un singolo argomento e non viene spezzato sullo spazio). Poiché un crontab può contenere occasionalmente virgolette non bilanciate, il blocco `try ... except ValueError:` ripiega sul semplice `text.split()`, garantendo che una riga imperfetta non mandi in crash l'applicazione. Il primo token diventa `exe`, mentre `" ".join(tokens[1:])` ricompone le opzioni.

### `clean_command(cmd)`

Applica in sequenza le regex viste nella Sezione 3 per "sbucciare" la riga di comando:

1. Estrae l'eventuale `. $HOME/.bash_profile;` dall'inizio usando `PROFILE_RE.match(working)` e taglia la parte iniziale con lo slicing `working[prof_match.end():]`.
2. Estrae l'eventuale redirect dalla fine usando `REDIRECT_RE.search(working)` e taglia la coda con `working[:red_match.start()]`.
3. Estrae la directory dall'eventuale `cd <dir> &&` o `cd <dir>;` tramite `CD_RE.match(working)`.
4. Passa ciò che rimane a `split_executable_and_options(script)`.

Se uno di questi elementi non è presente, il valore predefinito rimane `"-"`.

### `parse_entries(lines)`

Scorre tutte le righe pulendole prima con `sanitize_text(line).strip()`. Salta le righe vuote, i commenti (`#`) e le assegnazioni di variabili d'ambiente (`ENV_VAR_RE`). Il contatore `idx` assegna a ogni job valido il suo `index` progressivo (che consente di ripristinare l'ordinamento `"originale"` anche dopo aver ordinato per orario o directory). La funzione gestisce due formati cron:

* **Macro temporali (`@reboot`, `@daily`, `@hourly`, ecc.)**: riconosciute con `stripped.startswith("@")`, dividono la riga in 2 parti con `split(None, 1)` (dove `None` significa qualsiasi sequenza di spazi/tab e `1` indica al massimo una divisione) e assegnano `sort_time = (99, 99, when)` per posizionarle in coda nell'ordinamento orario.
* **Espressioni standard a 5 campi**: usano `stripped.split(None, 5)` per ottenere esattamente 6 elementi (`minute`, `hour`, `dom`, `month`, `dow` e l'intero comando `cmd`, che non viene spezzato ulteriormente). Se `minute` e `hour` sono numeri puri (`.isdigit()`), formatta `ora_label` come `HH:MM` (`f"{h_num:02d}:{m_num:02d}"` con zero iniziale) e imposta `sort_time = (h_num, m_num, "")`; altrimenti (es. `*/15 *`) imposta `sort_time = (98, 98, ora_label)`. Per la frequenza, confronta direttamente la tupla `(dom, month, dow) == ("*", "*", "*")` per mostrare `"ogni giorno"` invece di tre asterischi.

---

## 9. Primitive di disegno `curses` e finestra centrale di dettaglio

Lavorare con `curses` richiede attenzione ai bordi dello schermo: scrivere un singolo carattere fuori dall'ultima colonna o sull'ultima cella in basso a destra provoca un'eccezione `curses.error`. Tutte le funzioni grafiche dello script sono progettate per prevenire questo problema.

### `truncate`, `safe_addnstr` e `draw_box`

* **`truncate(text, width)`**: accorcia una stringa se supera `width` colonne, aggiungendo il carattere ellissi `"…"` alla fine.
* **`safe_addnstr(win, y, x, text, max_len, attr)`**: ripulisce il testo con `sanitize_text`, usa `win.addnstr(...)` (che tronca automaticamente a `max_len` caratteri) e intercetta `(curses.error, ValueError)` nel caso in cui la finestra sia stata ridimensionata proprio durante il disegno.
* **`draw_box(win, height, width, ascii_mode, attr)`**: disegna il bordo della finestra modale usando `╭─╮│╰─╯` oppure `+-|` se `ascii_mode` è attivo. Sull'ultima cella in basso a destra (`height - 1, width - 1`) usa `win.insstr(...)` invece di `addnstr(...)`: in `curses`, scrivere normalmente nell'angolo inferiore destro fa avanzare il cursore virtuale fuori schermo sollevando errore, mentre `insstr` inserisce il carattere senza spostare il cursore.

### Celle, formattazione dinamica e disegno righe (`row_cells`, `row_cell_attrs`, `compute_widths`, `format_row`, `draw_colored_row`)

Le funzioni `row_cells(entry, full_cron, raw_mode)` e `row_cell_attrs(full_cron, theme)` lavorano in coppia: la prima restituisce i testi delle celle (4 colonne nella vista compatta oppure 7 colonne in `--full-cron`, sostituendo la directory con `"-"` in `raw_mode`), la seconda restituisce esattamente lo stesso numero di attributi colore per mantenere allineati i colori alle rispettive colonne.

`compute_widths(headers, rows, total_width)` calcola dinamicamente la larghezza di ogni colonna:

1. Calcola la larghezza naturale massima di ciascuna colonna usando la funzione `max()` con **unpacking** `*(len(r[i]) for r in rows)`.
2. Se tutte le colonne stanno nello schermo (`sum(natural) <= usable`), assegna tutto lo spazio extra all'ultima colonna (il comando).
3. Se lo schermo è più stretto, comprime prima l'ultima colonna fino a un minimo di 16 caratteri; se ancora non basta, scala tutte le colonne proporzionalmente mantenendo almeno 3 caratteri per colonna.

Una volta calcolate le larghezze, `format_row(cells, widths)` usa una **f-string con larghezza dinamica annidata**:

```python
return "  ".join(f"{truncate(val, w):<{w}}" for val, w in zip(cells, widths))
```

In `f"{truncate(val, w):<{w}}"`, il primo `{...}` è il valore troncato, mentre `:<{w}` imposta l'allineamento a sinistra (`<`) riempiendo con spazi fino alla larghezza variabile `w`. `zip(cells, widths)` abbina ogni cella alla propria larghezza. Per le righe non selezionate, `draw_colored_row` applica la stessa logica stampando una cella alla volta alle coordinate `x` con il relativo colore; per la riga selezionata, invece, `run_tui` costruisce un'unica stringa estesa fino al bordo destro (`line_str.ljust(max_x)`) con attributo `theme.selected`.

### Finestra modale centrata (`draw_detail_modal`)

Quando l'utente apre il dettaglio, `draw_detail_modal` prepara gli 8 campi (`Data / Ora`, `Espressione`, `Directory`, `Comando`, `Opzioni`, `Ambiente`, `Redirect`, `Riga cron`), ciascuno abbinato al proprio colore di sezione. Usa `textwrap.wrap(val, width=val_w, break_long_words=True, break_on_hyphens=False)` per mandare a capo automaticamente i valori lunghi, calcola l'altezza necessaria (`modal_h`) e centra la finestra rispetto a `max_y` e `max_x`.

Crea una sotto-finestra temporanea con `win = curses.newwin(...)` all'interno di un blocco `try ... finally: del win`, e chiama `win.noutrefresh()` (non `refresh()`): questo scrive il modale nel buffer virtuale di `curses`, che verrà poi trasferito sul terminale insieme alla schermata principale in un unico colpo da `curses.doupdate()`, eliminando qualsiasi sfarfallio.

---

## 10. Il cuore interattivo (`read_key`, `find_palette_index` e `run_tui`)

### Lettura tasti Unicode (`read_key`)

La funzione `read_key(stdscr)` utilizza `stdscr.get_wch()` invece del vecchio `getch()`. La differenza è fondamentale per il filtro interattivo: `getch()` restituisce solo codici numerici a 1 byte, mentre `get_wch()` restituisce direttamente una stringa Python (`str`) per i caratteri digitati dall'utente (inclusi caratteri accentati UTF-8 come `à`, `è`, `ò`) e un intero (`int`) per i tasti speciali come frecce, `F5` o `KEY_RESIZE`. I caratteri di controllo con codice inferiore a `32` (come `Invio`, `Esc`, `Ctrl+C` = `3`, `Ctrl+L` = `12`) e `\x7f` (`Backspace`) vengono normalizzati ai rispettivi codici interi per uniformare i controlli.

### Inizializzazione preferenze, cache del tema, filtro e paginazione in `run_tui`

All'ingresso in `run_tui`, lo script attiva `stdscr.keypad(True)` (per decodificare tasti freccia e `F5`) e inizializza i colori con `curses.start_color()` e `curses.use_default_colors()` (che assegna `-1` a `default_bg` per rispettare lo sfondo nativo di SecureCRT/terminale). Poi risolve il tema iniziale con `find_palette_index(palettes, initial_theme)` (con confronto case-insensitive e fallback a `0` se il tema non è disponibile) e mappa `initial_sort` tramite `sort_init_map` sull'indice iniziale di ordinamento.

Nel ciclo infinito `while True:`, ogni iterazione esegue quattro passaggi:

1. **Cache del tema (`cached_theme_key`)**: confronta `(color_enabled, palette_idx)` con il valore precedente. Chiama `build_theme(...)` solo se l'utente ha cambiato tema, attivato/disattivato il Bianco e Nero o forzato un redraw, evitando di reinizializzare le coppie colore a ogni pressione di tasto.
2. **Filtro e ordinamento dinamici**: filtra `entries` controllando se la stringa di ricerca `q` compare in minuscolo in directory, script, comando grezzo, ora o frequenza. Ordina poi la lista `visible` con `.sort(key=lambda e: ...)` secondo la modalità attiva (`originale`, `orario` o `directory`).
3. **Protezione finestra minima e scrolling (`offset`)**: se la finestra scende sotto `6` righe o `24` colonne (`if max_y < 6 or max_x < 24:`), mostra l'avviso `"Finestra troppo piccola"` evitando errori di disegno e continuando ad accettare `q`, `Ctrl+L`, `F5` e `KEY_RESIZE`. Su dimensioni normali, mantiene `selected` dentro `[0, len(visible) - 1]` e aggiorna `offset` (la prima riga visibile sullo schermo) quando il cursore supera `list_height`.
4. **Disegno, messaggi di stato e doppio buffering**: disegna intestazione, tabella, footer (mostrando `status_msg` se presente al posto della barra di aiuto per un singolo turno, prima che venga azzerato al tasto successivo) e, se `show_modal` è attivo, la finestra modale, chiamando `stdscr.noutrefresh()` e infine `curses.doupdate()`.

### Macchina a stati dell'input e Redraw (`Ctrl+L` / `F5`)

Dopo `key = read_key(stdscr)` (e l'azzeramento di `status_msg`), la gestione dei tasti segue una priorità precisa a quattro livelli:

1. **Uscita di emergenza e Redraw globale**: se `key in (-1, 3)` (errore lettura, EOF o `Ctrl+C`), esce dal ciclo con `break`. Se `key in (curses.KEY_RESIZE, 12, curses.KEY_F5)` (ridimensionamento finestra, `Ctrl+L` che vale `12`, o `F5`), aggiorna le dimensioni tramite `curses.update_lines_cols()` e imposta `stdscr.clearok(True)`. In caso di `Ctrl+L` o `F5`, chiama anche `stdscr.clear()` e azzera `cached_theme_key = None`, costringendo il ciclo successivo a ripulire l'intero schermo e reinizializzare da zero tutte le coppie colore.
2. **Stato Modale (`if show_modal:`)**: intercetta `Esc`, `Invio`, `Spazio` o `q` per chiudere la finestra; `↑`/`↓` o `j`/`k` per scorrere i job restando dentro il dettaglio; `b` e `c`/`C` per cambiare colori dal vivo.
3. **Stato Filtro (`if filtering:`)**: `Esc` azzera il filtro ed esce dalla modalità digitazione; `Invio` conferma il filtro mantenendolo attivo; `Backspace` rimuove l'ultimo carattere con lo slicing `filter_text[:-1]`; qualsiasi carattere stampabile (`key.isprintable()`) viene aggiunto a `filter_text`.
4. **Stato Lista principale**: gestisce la navigazione (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g` per inizio lista, `G` per fine lista), i cambi di vista (`f`, `r`, `s`, `b`, `c`/`C`), il salvataggio delle preferenze correnti su disco (`w` / `W`, che invoca `save_config` e popola `status_msg`), l'apertura del filtro (`/`) e l'apertura del dettaglio (`Invio`/`Spazio`).

---

## 11. Avvio, segnali POSIX e chiusura sicura (`main`)

La funzione `main()` coordina l'avvio, legge le opzioni CLI, fonde la configurazione da file e garantisce che il terminale venga sempre restituito integro alla shell chiamante:

1. **Parsing degli argomenti (`argparse`) e caricamento `config.ini`**: definisce `source` (`nargs="?"`), `--config`, `--theme`, `--raw`, `--full-cron`, `--ascii` e `--no-color`. Chiama subito `cfg = load_config(args.config)`.
2. **Rilevamento reale della codifica e precedenza CLI > config**: chiama `locale.setlocale(locale.LC_ALL, "")` e interroga `locale.nl_langinfo(locale.CODESET)` per ottenere il set di caratteri effettivo del sistema (es. `UTF-8` oppure `ANSI_X3.4-1968` quando `LANG=C`). Calcola poi i valori effettivi dando sempre precedenza ai flag CLI rispetto a `cfg` (`effective_borders`, `effective_raw`, `effective_full`, `effective_color`, `effective_theme`).
3. **Controllo preliminare e TTY**: carica e valida i job prima di avviare `curses`. Se il crontab è vuoto, stampa un avviso ed esce con codice `0`; se `sys.stdout.isatty()` è falso, esce con codice `1` prima di toccare il terminale.
4. **Registrazione handler `SIGTERM` e `SIGHUP`**: salva i gestori precedenti nel dizionario `prev_handlers` e registra `_handle_signal`, che solleva `_SignalExit(signum)`. Nel blocco `finally:` finale ripristina i gestori originali.
5. **Wrapper `curses.wrapper(...)`**: incapsula `run_tui` in un ambiente protetto passando anche `effective_theme`, `cfg.sort`, `cfg.config_path` ed `effective_borders`. Qualsiasi uscita (normale con `q`, tramite `Ctrl+C`, `SIGTERM`, `SIGHUP` o errore imprevisto) attiva il cleanup automatico di `curses.wrapper`, che riattiva il cursore visibile, ripristina l'eco dei tasti e riporta il terminale alla modalità normale.

Il blocco finale `if __name__ == "__main__": main()` assicura che `main()` venga eseguito solo quando lo script è lanciato direttamente, permettendo eventualmente di importarne le funzioni (`parse_entries`, `clean_command`, `load_config`, `save_config`, ecc.) da un altro script Python per test automatici.

---

## 12. Ricettario pratico per modificare il codice manualmente

La tabella seguente indica esattamente quale parte del file modificare per le personalizzazioni più comuni.

| Obiettivo della modifica | Punto esatto nel codice | Cosa cambiare |
|---|---|---|
| Cambiare i colori di un tema o aggiungerne uno nuovo | Lista `PALETTES` | Duplicare un blocco `ColorPalette(...)` cambiando `name` e i colori `*_fg` / `sel_bg`. Per colori 256 impostare `requires_256=True`. |
| Impostare un tema diverso come predefinito all'avvio | File `config.ini` (tasto `w`) oppure `AppConfig.theme` | Premere `w` nella TUI per salvare il tema corrente in `~/.config/cronlens/config.ini`, oppure modificare `theme: str = "Classico"` in `AppConfig`. |
| Cambiare il percorso predefinito di `config.ini` | Funzione `default_config_paths` | Modificare il nome cartella/file in `os.path.join(base_dir, "cronlens", "config.ini")` o il fallback `~/.cronlens.ini`. |
| Rimuovere un prefisso diverso da `.bash_profile` | Costante `PROFILE_RE` | Aggiornare la regex, ad esempio `r"^(\.\s+(?:\$HOME|~)/\.(?:bash_profile|profile|kshrc))\s*;\s*"` per includere `.profile` o `.kshrc`. |
| Cambiare l'etichetta `"ogni giorno"` | Funzione `parse_entries`, riga `freq_label = ...` | Sostituire la stringa `"ogni giorno"` con il testo preferito (es. `"daily"`). |
| Aggiungere o riordinare i campi nella finestra centrale | Funzione `draw_detail_modal`, lista `fields` | Aggiungere, rimuovere o riordinare le tuple `(etichetta, valore, colore_tema)` nella lista `fields`. |
| Modificare il timeout di `crontab -l` | Costante `CRONTAB_TIMEOUT_SEC = 10` | Aumentare o ridurre il valore intero in secondi. |
| Aggiungere o cambiare una scorciatoia da tastiera | Blocchi `if show_modal:` e catena `elif key == ...:` in `run_tui` | Aggiungere un ramo `elif key == "<tasto>":` ricordando di gestirlo anche in `show_modal` se deve funzionare a dettaglio aperto. |

# Guida completa al codice di `cronlens`

*Language: **Italiano** · [English](./code-guide-cronlens.md)*

**Versione documentata:** `v2.0.2`  
**Documenti correlati:** [Roadmap (`ROADMAP.it.md`)](./ROADMAP.it.md) · [Code Review (`CODE_REVIEW.it.md`)](./CODE_REVIEW.it.md) · [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md) · [Changelog (`CHANGELOG.md`)](./CHANGELOG.md)

Questo documento spiega l'architettura modulare orientata agli oggetti (OOP), i Design Pattern, le definizioni esterne JSON, la dashboard multipannello ispirata a `btop` e le protezioni SRE di produzione di `cronlens`. L'obiettivo è doppio: comprendere in profondità come funziona un pacchetto `curses` zero-dependency indurito per la produzione, e sapere esattamente dove intervenire (quasi sempre via JSON senza toccare il codice) senza introdurre regressioni.

---

## 1. Architettura a pacchetto OOP modulare e Design Pattern

Dalla versione `v2.0.0`, `cronlens` è organizzato come pacchetto **Python 3.7+** a zero dipendenze esterne (`cronlens/`) con un launcher leggero (`cronlens.py`), separando nettamente modelli di dominio, servizi I/O, definizioni dichiarative esterne e widget UI stile `btop` secondo i principi **SOLID / SRP**.

### Struttura del pacchetto

```text
cronlens/
├── __init__.py              # Facade pubblica (riesporta tutti i simboli, __version__ = "2.0.2")
├── __main__.py              # Abilita `python3 -m cronlens`
├── cli.py                   # Entrypoint CLI (argparse, flag inversi, modalità no-TTY, curses.wrapper)
├── definitions_loader.py    # DefinitionRegistry (Singleton/Registry, loader JSON indurito)
├── definitions/             # Cataloghi JSON dichiarativi (Zero Hard-Coding)
│   ├── security.json        # Limiti, timeout, regex, env sensibili, soglie SRE
│   ├── themes.json          # 18 palette (8 e 256 colori) + ruoli box/grafici/meter stile btop
│   ├── layouts.json         # 4 preset btop responsive (classic, btop, compact, monitor)
│   ├── keymap.json          # Mappatura dichiarativa dei tasti verso azioni semantiche
│   ├── help_topics.json     # 20+ voci Help interattive con panoramica ed esempi pratici
│   └── ui_strings.json      # Bordi, glifi box, intestazioni, etichette, suggerimenti, badge
├── core/
│   ├── exceptions.py        # _SignalExit (BaseException — mai catturata da except Exception)
│   ├── models.py            # CronEntry (human_schedule cachato), AppConfig, BackupRecord, HelpTopic, Theme
│   ├── sanitizer.py         # TextSanitizer (C0/C1/BiDi/zero-width), BoundedReader (blocchi 64 KiB)
│   ├── schedule.py          # CronSchedule (describe() e next_run() in puro datetime/calendar)
│   └── parser.py            # CronParser (5 campi e 6 campi --system, commenti, env, righe saltate)
├── services/
│   ├── config_store.py      # ConfigStore (INI XDG/legacy, salvataggio atomico 0700/0600 anti-symlink)
│   ├── crontab_loader.py    # CrontabLoader (Popen bounded + Timer, stdin /dev/tty, crontab -)
│   ├── backup_store.py      # BackupStore (snapshot SHA-256 senza Git, cap diff O(N), recovery)
│   ├── audit_logger.py      # AuditLogger (append-only sanitizzato, O_NOFOLLOW, tail reverse-seek 64 KiB)
│   └── watcher.py           # ExternalChangeWatcher (stat file + poll crontab 10s/60s backoff, diff O(N))
└── ui/
    ├── theme.py             # ThemeManager (18 palette, anteprima ANSI --list-themes, pair btop)
    ├── primitives.py        # Rect, BorderGlyphs (cachato), BoxDecorator (titoli e badge btop), SparklineMeter
    ├── layout.py            # LayoutEngine (pattern Composite: SplitNode / LeafNode + fallback responsive)
    ├── widgets.py           # PanelWidget (ABC) + Header, Jobs, Timeline (istogramma 24h + Next Up), Inspector, Env, Backup, Audit
    ├── modals.py            # ModalRenderer (7 modali centrati scrollabili, divisori │ btop, navigazione righe)
    ├── keymap.py            # KeymapDispatcher (pattern Command: tasto -> azione semantica)
    └── app.py               # CronLensApp (controller MVC, cache al minuto, spin-loop watchdog PTY)
```

### Design Pattern applicati

| Pattern | Modulo | Scopo |
|---|---|---|
| **Registry / Singleton** | `DefinitionRegistry` (`definitions_loader.py`) | Carica i cataloghi JSON integrati e applica eventuali override utente (`$XDG_CONFIG_HOME/cronlens/definitions/*.json`) con controlli anti-symlink, proprietà UID, permessi `0600`, limite `1 MiB` e profondità ricorsione limitata (`MAX_MERGE_DEPTH = 16`). |
| **Facade** | `cronlens/__init__.py` | Riesporta tutte le classi e funzioni pubbliche garantendo piena retrocompatibilità con script esterni e `test_cronlens.py`. |
| **Composite** | `LayoutNode`, `SplitNode`, `LeafNode`, `LayoutEngine` (`ui/layout.py`) | Modella alberi arbitrari di pannelli `btop` orizzontali/verticali da `layouts.json` con vincoli `min_width`/`min_height` e fallback responsive automatico su terminali stretti. |
| **Template Method / Strategy** | `PanelWidget` (`ui/widgets.py`) | Classe astratta che gestisce cornice, bordi e titoli mentre i widget concreti (`JobsTableWidget`, `TimelineWidget`, `InspectorWidget`, `EnvSummaryWidget`, `BackupPanelWidget`, `AuditPanelWidget`, `HeaderStatusWidget`) disegnano il contenuto interno. |
| **Decorator** | `BoxDecorator` (`ui/primitives.py`) | Disegna box arrotondati/ASCII stile `btop` con titoli integrati nel bordo, badge `[tasto]`, indicatori di scroll e divisori verticali (`│`). |
| **Command** | `KeymapDispatcher` (`ui/keymap.py`) | Disaccoppia i tasti `curses` (`get_wch`) dalle azioni semantiche (`quit`, `cycle_preset`, `open_help`, ecc.) definite in `keymap.json`. |
| **Observer / Servizio di Polling** | `ExternalChangeWatcher` (`services/watcher.py`) | Rileva modifiche esterne su file osservati o su `crontab -l` live (intervallo default `10 s` con backoff esponenziale fino a `60 s` in caso di errori) senza bloccare la UI. |

---

## 2. Workflow completo di `cronlens` (`v2.0.2`)

```mermaid
flowchart TD
    START["Avvio CLI: cli.main() + argparse + locale"]:::cli
    DEFS["DefinitionRegistry - JSON integrati + override utente induriti"]:::def
    CFG["ConfigStore.load() - defaults < config.ini < flag CLI"]:::cli

    START --> DEFS --> CFG

    CFG -->|"--version"| OUT_VER["Stampa cronlens v2.0.2 ed esce"]:::cli
    CFG -->|"--list-themes"| OUT_THEMES["ThemeManager.format_theme_list() - Anteprima ANSI / plain"]:::tui
    CFG -->|"--log / --show-log"| OUT_LOG["AuditLogger.read_entries() - Tail reverse-seek 64 KiB"]:::audit
    CFG -->|"--list-backups"| BK_LIST["BackupStore.list_snapshots() - limite 2000 + AuditLogger"]:::backup
    CFG -->|"--backup"| BK_CREATE["CrontabLoader + BackupStore.create_snapshot() + AuditLogger"]:::backup
    CFG -->|"--diff"| BK_DIFF["BackupStore.load_snapshot() + diff_texts() + AuditLogger"]:::backup
    CFG -->|"--restore"| BK_RESTORE["SHA-256 -> Diff -> Conferma -> Pre-restore -> crontab - + AuditLogger"]:::backup

    CFG -->|"Visualizzazione / --json"| LOADER["CrontabLoader.load_lines() - Popen bounded 10 MiB / file / stdin"]:::io
    LOADER --> SAN["TextSanitizer & BoundedReader - Split LF, anti-OOM, C0/C1/BiDi"]:::io
    SAN --> PARSER["CronParser - parse_env_vars, parse_entries (+commenti/--system), parse_skipped_lines"]:::parser
    PARSER --> SCHED["CronSchedule - describe() & next_run() in puro datetime/calendar"]:::parser

    SCHED -->|"--json (senza TTY)"| OUT_JSON["format_json_export() + AuditLogger"]:::parser
    SCHED -->|"Modalità interattiva (TTY)"| SIG["SIGTERM/SIGHUP + ESCDELAY=25 + curses.wrapper()"]:::tui

    SIG --> APP["CronLensApp.run() - Watchdog spin-loop + cache al minuto"]:::tui
    APP --> LAYOUT["LayoutEngine.resolve() - 4 preset btop (p) + fallback responsive"]:::tui
    LAYOUT --> WIDGETS["PanelWidgets - Header, Jobs (zebra), Timeline (24h + Next Up), Inspector, Env, Backup, Audit"]:::tui
    APP --> MODALS["ModalRenderer - 7 modali centrati (divisori │ btop, nav ↑/↓, mouse)"]:::modal

    APP -->|"p / P"| LAYOUT
    APP -->|"S / v / V"| M_BK["Backup & Versioning - Snapshot, diff limitato, restore (R -> Y)"]:::backup
    APP -->|"w / W"| SAVE_CFG["ConfigStore.save() - Scrittura atomica 0600 + AuditLogger"]:::cli

    M_BK -->|"Restore confermato"| RELOAD["Reload entries/env/skipped + invalidazione di tutte le cache"]:::tui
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

## 3. Definizioni JSON dichiarative (`cronlens/definitions/`)

Per rispettare il principio **Zero Hard-Coding**, parametri, palette, layout, tasti, stringhe e soglie SRE risiedono in `cronlens/definitions/*.json` e sono letti tramite `DefinitionRegistry`:

| File di definizione | Contenuto |
|---|---|
| `security.json` | Limiti in byte (`max_crontab_bytes`, `max_config_bytes`, `max_audit_bytes`, `max_stderr_bytes`), timeout, retention backup (`default_backup_keep`), regex (`env_var_re`, `profile_re`, `redirect_re`, `cd_re`, `snapshot_id_re`), `sensitive_env_vars` e soglie SRE (`crontab_poll_interval_sec`, `crontab_poll_max_backoff_sec`, `max_watcher_diff_lines`, `max_tui_diff_lines`, `max_list_snapshots`, `max_json_depth`, `spin_fast_error_ms`, `spin_max_fast_errors`, `spin_sleep_sec`). |
| `themes.json` | Tutte le 18 palette (12 standard a 8 colori + 6 a 256 colori) con colori bordi/accenti `btop`, gradienti meter (`meter_low`/`mid`/`high`), tinta zebra alternata e contrasto selezione (`sel_fg`/`sel_bg`). |
| `layouts.json` | 4 preset (`classic`, `btop`, `compact`, `monitor`) descritti come alberi ricorsivi `split`/`leaf` con proporzioni (`ratio`), `min_width`, `min_height` e catena di `fallback`. |
| `keymap.json` | Associazioni tasto → azione per contesto (dashboard principale, modali, selettore temi, backup). |
| `help_topics.json` | Catalogo strutturato dell'Help interattivo (tasti, etichette, panoramica, riferimenti CLI/config ed esempi pratici numerati). |
| `ui_strings.json` | Set di glifi bordo Unicode/ASCII (`rounded`, `ascii`), intestazioni, titoli pannelli, badge di stato ed etichette modali (incluso il suggerimento in corsivo per commento assente). |

> **Sicurezza degli override utente:** eventuali file in `$XDG_CONFIG_HOME/cronlens/definitions/<nome>.json` vengono caricati solo se file regolari (`O_NOFOLLOW | O_NONBLOCK`, `S_ISREG`), posseduti dall'UID corrente, non scrivibili da gruppo/altri (`mode & 0o022 == 0`), ≤ `1 MiB` ed entro `MAX_MERGE_DEPTH = 16`. Tipi o regex malformati ripiegano sui default integrati senza crash.

---

## 4. Protezioni SRE per la produzione (`v2.0.2`, `SRE-01`–`SRE-08`)

La versione `v2.0.2` ha indurito il runtime affinché `cronlens` resti leggero, privo di crash e limitato nelle risorse anche su server di produzione carichi, sessioni SSH cadute o crontab enormi:

| ID | Componente | Meccanismo |
|---|---|---|
| **SRE-01** | `CronLensApp._compute_upcoming_runs()` (`ui/app.py`) | Cache per bucket al minuto `(anno, mese, giorno, ora, minuto)` + salto completo quando nessun pannello `timeline` è attivo. Riduce il frame su 2.000 job da `253,2 ms` a `5,66 ms` (**45× più veloce**). |
| **SRE-02** | `CronLensApp.run()` e `_render_too_small()` (`ui/app.py`) | Watchdog anti spin-loop: rileva ≥ 20 `curses.error` consecutivi rientrati in `< 5 ms` (tipico di PTY scollegato / SSH caduto con `EIO`), inserisce una pausa di `50 ms` per evitare CPU al 100% ed esce in modo pulito. |
| **SRE-03** | `CronLensApp.run()` (`ui/app.py`) | Il ridisegno ogni secondo dell'orologio scatta solo se il pannello `timeline` è visibile e nessun modale è aperto (`_has_live_clock and not _any_modal_open()`). |
| **SRE-04** | `definitions_loader.py`, `ui/layout.py`, `core/parser.py`, `services/backup_store.py` | Profondità ricorsione limitata (`MAX_MERGE_DEPTH = 16`, `MAX_TREE_DEPTH = 16`), `_safe_int()`/`_safe_float()` con `math.isfinite()` e `_safe_compile()` per regex: nessun JSON utente malformato può causare crash all'avvio. |
| **SRE-05** | `services/watcher.py`, `services/backup_store.py`, `ui/app.py` | Diff preview lineare `O(N)` via `collections.Counter` oltre `4.000` righe (`1.918,6 ms` → `5,90 ms`, **325× più veloce**), più limite `MAX_TUI_DIFF_LINES = 5000` sul `difflib.unified_diff` nel modale Backup. |
| **SRE-06** | `services/audit_logger.py`, `services/backup_store.py` | `AuditLogger._read_tail_bytes()` legge a blocchi inversi da `64 KiB` (`O_NOFOLLOW | O_NONBLOCK`, `S_ISREG`) — leggere la coda di un log da 5 MiB passa da `42,1 ms` (~15 MiB RAM) a `1,20 ms` (64 KiB I/O, **35× più veloce**). `BackupStore.list_snapshots()` ordina in senso decrescente e limita a `2.000` record prima del parsing JSON. |
| **SRE-07** | `services/watcher.py` | Il polling di `crontab -l` usa `10,0 s` di default (anziché `2,0 s`) con backoff esponenziale fino a `60,0 s` su errori consecutivi del sottoprocesso. |
| **SRE-08** | `ui/primitives.py`, `core/models.py`, `ui/app.py` | `BorderGlyphs.for_mode()` cachato per `(ascii_mode, DefinitionRegistry.cache_epoch())` (**19× più veloce**), `CronEntry.human_schedule` cachato per singola voce e `widget.render()` protetto da `try ... except curses.error` contro resize durante il disegno. |

---

## 5. Widget e modali della TUI stile `btop`

* **Pannello Jobs (`JobsTableWidget`):** Tabella adattiva con righe zebra bicolore coerenti col tema, filtro live `/`, ordinamento (`s`), vista `--full-cron` (`f`), `--raw` (`r`), colonna `USER` di `--system` e supporto mouse (click, doppio click, rotellina).
* **Pannello Timeline (`TimelineWidget`):** **Istogramma 24h (job distinti/ora)** per le ore `00`–`23` con asse Y numerico (picco e mediana) affiancato alla coda cronologica **`Next Up`** con i prossimi job in partenza e countdown live (`in 12m`, `in 1h 05m`).
* **Pannelli Inspector, Environment, Backups & Audit:** Widget laterali/inferiori live disponibili nei preset `btop` e `monitor` (ciclo preset con `p`).
* **7 Modali centrati scrollabili (`ModalRenderer`):**
  1. **Dettagli Job (`Invio`/`Spazio`):** Header strutturato (numero job + commento, o suggerimento in corsivo se vuoto), divisore verticale `│` stile `btop` tra etichetta e valore, navigazione cursore riga con `↑`/`↓` e cambio job con `n`/`N`.
  2. **Variabili d'ambiente (`e`/`E`):** Evidenzia con `[!]` le variabili sensibili.
  3. **Selettore Temi (`t`/`T`):** Anteprima live su 18 palette, `Invio` applica, `Esc` ripristina.
  4. **Help interattivo (`?`/`h`):** Divisore verticale `│` stile `btop`, cursore riga con `↑`/`↓`, `Invio` apre dettaglio ed esempi pratici numerati.
  5. **Backup & Versioning (`v`/`V`):** Cronologia snapshot, diff unificato colorato e limitato (`Invio`/`d`), nuovo snapshot (`n`), ripristino con doppia conferma (`R` → `Y`).
  6. **Audit Log (`l`/`L`):** Visualizzatore in sola lettura con tail reverse-seek, eventi più recenti in cima, `r` per aggiornare.
  7. **Notifica modifiche esterne:** Popup in tempo reale quando il file o `crontab -l` cambia esternamente (`Invio`/`r` ricarica live, `Esc`/`i` ignora).

---

## 6. Ricettario pratico di personalizzazione

La maggior parte delle personalizzazioni **non richiede modifiche al codice Python**: basta aggiungere un JSON di override parziale in `~/.config/cronlens/definitions/<nome>.json` (permessi `0600`) o aggiornare `config.ini`:

| Obiettivo | Dove intervenire | Come |
|---|---|---|
| Aggiungere o modificare un tema colore | `definitions/themes.json` (o override utente) | Aggiungere/modificare una palette con `name`, `*_fg`, `sel_fg`/`sel_bg` e `requires_256`. |
| Personalizzare pannelli e proporzioni | `definitions/layouts.json` (o override utente) | Modificare nodi `split`/`leaf`, `ratio`, `min_width`, `min_height` o aggiungere un preset. |
| Rimappare le scorciatoie da tastiera | `definitions/keymap.json` (o override utente) | Associare i tasti alle azioni semantiche senza modificare `app.py`. |
| Tarare soglie SRE, polling o regex | `definitions/security.json` (o override utente) | Regolare `crontab_poll_interval_sec`, `max_watcher_diff_lines`, `max_tui_diff_lines`, `sensitive_env_vars`, `profile_re`, ecc. |
| Cambiare tema, preset o directory backup predefiniti | `config.ini` (tasto `w` nella TUI) | Salva atomicamente `[ui]`, `[backup]` e `[audit]` (`0600`). |
| Aggiungere voci o esempi nell'Help | `definitions/help_topics.json` | Inserire voci strutturate (`key`, `label`, `overview`, `cli_config`, `examples`). |
| Personalizzare le descrizioni dello schedule | `cronlens/core/schedule.py` (`CronSchedule.describe()`) | Aggiungere o adattare i pattern in `describe()`. |
| Aggiungere un nuovo pannello `btop` | `cronlens/ui/widgets.py` + `definitions/layouts.json` | Creare una sottoclasse di `PanelWidget`, registrarla in `CronLensApp._build_widgets()` e referenziarla in `layouts.json`. |

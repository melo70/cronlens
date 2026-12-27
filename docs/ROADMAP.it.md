# Roadmap dei miglioramenti — cronlens

*Language: **Italiano** · [English](./ROADMAP.md)*

**Ultimo aggiornamento:** 2026-12-27  
**Versione di riferimento:** `v1.5.0`  
**Documenti correlati:** [Code Review (`CODE_REVIEW.it.md`)](./CODE_REVIEW.it.md) · [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md) · [Guida al codice (`guida-al-codice-cronlens.md`)](./guida-al-codice-cronlens.md)

Questo documento traccia il piano incrementale di bugfix, hardening e nuove funzionalità per `cronlens`, nel rispetto dei vincoli architetturali del progetto (*single-file*, *zero-dependency*, *read-only* di default, Python 3.7+).

---

## Riepilogo avanzamento

| Punto | Versione target | Titolo | Riferimenti | Stato |
| --- | --- | --- | --- | --- |
| **1** | `v1.2.0` | Fix prioritari da Code Review (ASCII/`LC_ALL=C`, env, temi, UX) | `REV-01`, `REV-03`, `REV-04`, `REV-07`, `REV-08`, `REV-09`, `REV-12` (parz.) | **Completato** |
| **2** | `v1.2.0` | Modali scrollabili e layout su terminali stretti | `REV-02`, `REV-06` | **Completato** |
| **3** | `v1.2.2` | Hardening, parser avanzato e prestazioni | `REV-05`, `REV-10`, `REV-11` | **Completato** |
| **4** | `v1.3.0` | Nuove feature TUI (commenti job, lista temi, Help `?`, righe saltate) | Miglioramento TUI | **Completato** |
| **5** | `v1.4.0` *(parz. `v1.2.1`)* | Nuove feature CLI (`--version`, `--list-themes`, `--json`, `--system`, flag inversi) | `REV-12` (residuo) + Miglioramento CLI | **Completato** |
| **6** | `v1.5.0` | Schedule leggibile e calcolo prossima esecuzione (`Next run`) | Miglioramento dominio | **Completato** |
| **7** | `v1.6.0` | Backup, versioning locale (senza Git) e recovery dei job (CLI + TUI) | Produzione / Disaster Recovery | Da fare |
| **8** | `v1.7.0` | Audit logging delle operazioni utente, backup e recovery (CLI + TUI) | Audit / Tracciabilità | Da fare |
| **9** | `v1.8.0` | Supporto mouse nella TUI (click sinistro, selezione temi e scroll) | Usabilità TUI | Da fare |

> **Convenzione di versioning ([SemVer](https://semver.org/)):** `PATCH` (`1.2.x`) per bugfix, hardening, prestazioni e opzioni di servizio minori (`v1.2.1`: `-v`/`--version` e man page italiana); `MINOR` (`1.x.0`) per ogni nuovo blocco di funzionalità retrocompatibili. *(I punti 7 e 8 sono strettamente correlati: l'audit logging può essere anticipato o rilasciato insieme a backup/recovery.)*

---

## Punto 1 — Fix prioritari da Code Review (`v1.2.0`) ✅ *(Completato)*

Interventi ad alto impatto e basso rischio tratti da [CODE_REVIEW.it.md](./CODE_REVIEW.it.md):

- [x] **`REV-01` — Fix completo modalità ASCII / `LC_ALL=C`:**
  - Aggiunto `ascii_mode: bool = False` a `TextSanitizer.truncate()` (usa `"..."` / `"."` al posto di `"…"`) e propagato a `format_row`, `draw_colored_row`, modali e footer.
  - Sostituito `↑↓` con `Up/Dn` nei footer quando `ascii_mode=True`.
  - Gestito `UnicodeEncodeError` in `CursesRenderer.safe_addnstr()` con fallback ASCII (`replace`) invece di scartare silenziosamente la riga.
- [x] **`REV-03` — Spazi attorno a `=` nelle variabili d'ambiente:**
  - Aggiornata `CronParser.ENV_VAR_RE` a `^[A-Za-z_][A-Za-z0-9_]*\s*=` per intercettare anche direttive valide come `PATH = /usr/bin` o `LD_PRELOAD = ...`.
- [x] **`REV-04` — Utilizzo effettivo di `ColorPalette.sel_fg`:**
  - `ThemeManager.build_theme()` ora rispetta `palette.sel_fg` (mantenendo la guardia `COLOR_BLACK` su `WHITE_BACKGROUNDS`).
  - Impostato `sel_fg=curses.COLOR_BLACK` sulle palette con sfondo chiaro (`Sunset`, `Retro Amber`, `Gruvbox`, `Pastel`).
- [x] **`REV-07` — Sostituzione sicura prefisso `~`:**
  - In `ConfigStore.save()`, la sostituzione di `$HOME` con `~` avviene solo su corrispondenza esatta (`cfg_path == home` o `cfg_path.startswith(home + os.sep)`).
- [x] **`REV-08` — Eliminazione latenza `Esc`:**
  - Impostato `os.environ.setdefault("ESCDELAY", "25")` prima di `curses.wrapper(app.run)`.
- [x] **`REV-09` — Filtro live anche su `cron_expression`:**
  - Esteso `CronEntry.matches_filter()` per trovare espressioni come `"30 05"` anche in vista `5-fields`.
- [x] **`REV-12` (parziale) — Footer sicuro e avviso `--theme`:**
  - Limitata la scrittura del footer a `max_x - 1` (evitando l'eccezione sulla cella bottom-right).
  - Aggiunto avviso su `stderr` se `--theme` riceve un nome inesistente.
- [x] **Test e documentazione:**
  - Aggiunti 5 nuovi test unitari in `test_cronlens.py` (`test_rev01`, `test_rev03`, `test_rev04`, `test_rev07`, `test_rev09`).
  - Aggiornato lo stato dei rilievi in `docs/CODE_REVIEW.it.md` e `docs/CODE_REVIEW.md`.

---

## Punto 2 — Modali scrollabili e layout su terminali stretti (`v1.2.0`) ✅ *(Completato)*

- [x] **`REV-02` — Scroll verticale nei modali con indicatore di posizione:**
  - **Modale variabili d'ambiente (`e`):** scorrimento con `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G` e indicatore nel titolo (`[first-last/total]`), così che variabili critiche in fondo (es. `LD_PRELOAD`) non siano mai inaccessibili.
  - **Modale dettaglio job (`Enter`/`Space`):** scorrimento verticale con `PgUp`/`PgDn` e `g`/`G` (mantenendo `↑`/`↓` e `j`/`k` per cambiare job e azzerando lo scroll al cambio job) per ispezionare comandi e `Cron line` molto lunghi.
- [x] **`REV-06` — Layout pulito in vista `5-fields` su terminali stretti:**
  - Introdotto `CursesRenderer.column_gap()` (1 spazio su terminali stretti, 2 spazi normalmente) e ridistribuzione dei tagli in `compute_widths()` quando `diff < 0` per evitare overflow in vista a 7 colonne (24–40 colonne).
- [x] **Test unitari:** aggiunti `test_rev02_scrollable_modals_and_key_navigation` e `test_rev06_compute_widths_narrow_terminal_no_overflow` in `test_cronlens.py`.

---

## Punto 3 — Hardening, parser avanzato e prestazioni (`v1.2.2`) ✅ *(Completato)*

- [x] **`REV-05` — Lettura realmente bounded su `crontab -l`:**
  - Sostituito `subprocess.run(..., capture_output=True)` con `subprocess.Popen` + `BoundedReader.read_bytes()`, drenaggio limitato di `stderr` (`64 KiB`) e timeout con `threading.Timer` (`proc.kill()` + `proc.wait()`), applicando il limite di 10 MiB prima dell'allocazione in memoria.
- [x] **`REV-10` — Rifiniture di `CronParser`:**
  - Escluso `%` da `REDIRECT_RE` e `CD_RE` (carattere speciale in Vixie cron per newline/stdin).
  - Riscritto `split_executable_and_options()` per preservare le virgolette originali nelle `Options` del modale, supportare eseguibili con spazi tra virgolette e mantenere intatti i comandi concatenati (`&&`, `;`, `|`).
- [x] **`REV-11` — Caching nel render loop:**
  - Cachati `_visible_entries()` per `(filter_text, sort_idx)` e `_table_layout()` per `(filter_text, sort_idx, full_cron, raw_mode, max_x)` per mantenere fluido lo scorrimento anche su crontab molto estesi.
- [x] **Estensione test:** aggiunti `test_rev05_read_system_crontab_bounded_and_timeout`, `test_rev10_parser_percent_quotes_and_chained_commands`, `test_rev11_render_loop_caches` e `test_controller_filter_pagination_and_config_errors` in `test_cronlens.py`.

---

## Punto 4 — Nuove feature TUI (`v1.3.0`) ✅ *(Completato)*

- [x] **Lista / selettore a video dei temi (`t` / `T`):**
  - Aggiunto `CursesRenderer.draw_theme_modal()` con elenco completo dei temi disponibili (`8-color` / `256-color`, marcatore `*` sul tema attivo), navigazione con anteprima live (`↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G`), `b` per B/N, `Invio`/`Spazio` per confermare ed `Esc`/`q`/`t` per annullare ripristinando il tema precedente.
- [x] **Commenti descrittivi associati ai job:**
  - `CronParser.parse_entries()` cattura le righe `# commento` contigue subito sopra ciascun job (ignorando separatori decorativi e intestazioni separate da righe vuote/variabili d'ambiente), popolando `CronEntry.comment`, il campo `Comment` nel modale dettaglio e la ricerca live tramite `/`.
- [x] **Modale di aiuto (`?` / `h`):**
  - Aggiunto `CursesRenderer.draw_help_modal()`, finestra centrata e scrollabile con l'elenco completo delle scorciatoie da tastiera.
- [x] **Indicatore di righe saltate / malformate:**
  - Aggiunto `CronParser.parse_skipped_lines()` con badge `skipped: N!` nell'header (e segnalazione in caso di crontab senza job validi) per massima trasparenza in audit.
- [x] **Test unitari:** aggiunti `test_v130_job_comments_parsing_filter_and_detail_modal`, `test_v130_skipped_malformed_lines_and_header_badge`, `test_v130_theme_picker_modal_preview_apply_and_cancel` e `test_v130_help_modal_rendering_and_scrolling` in `test_cronlens.py`.

---

## Punto 5 — Nuove feature CLI & crontab di sistema (`v1.4.0`) ✅ *(Completato)*

- [x] **`-v` / `-V` / `--version`** *(rilasciato in `v1.2.1`)*:
  - Espone `cronlens <__version__>` direttamente da CLI (anche in installazioni *standalone* a file singolo senza TTY), con test di sincronizzazione verso `pyproject.toml`.
- [x] **`--list-themes` (lista a video da CLI con anteprima colori):**
  - Aggiunto `ThemeManager.format_theme_list()` con elenco formattato di tutti i 18 temi (`8-color` / `256-color`, marcatore `*` sul tema attivo) e **anteprima cromatica ANSI** (riga esempio + barra `SELECTED`), con degradazione automatica in testo semplice in pipe, con `--no-color` o con `NO_COLOR`.
- [x] **Flag CLI inversi (completamento `REV-12`):**
  - Aggiunti `--compact`, `--clean`, `--color`, `--unicode` (in gruppi mutualmente esclusivi con i rispettivi opposti) e `--sort <original|time|directory|dir>` per sovrascrivere puntualmente qualsiasi preferenza di `config.ini`.
- [x] **Esportazione non interattiva (`--json`):**
  - Aggiunto `format_json_export()` + `CronEntry.to_dict()` per esportare job, schedule, variabili d'ambiente, commenti e righe saltate su `stdout` senza richiedere TTY (incluso `stdin` via `crontab -l | cronlens --json -`).
- [x] **Supporto crontab di sistema (`--system`):**
  - Estesi `CronParser`, `CronEntry`, `Theme`, `CursesRenderer` e `CronLensApp` per il formato a 6 campi (`/etc/crontab`, `/etc/cron.d/*`) con colonna `USER`, campo `User` nel modale dettaglio, esportazione JSON e ricerca per utente col filtro `/`.
- [x] **Test e documentazione:** aggiunti 4 test unitari `test_v140_*` in `test_cronlens.py` e aggiornati `README.md`, `man/cronlens.1`, `man/it/cronlens.1`, `docs/CHANGELOG.md` e `docs/CODE_REVIEW.{md,it.md}`.

---

## Punto 6 — Schedule leggibile & prossima esecuzione (`v1.5.0`) ✅ *(Completato)*

- [x] **Descrizione sintetica dello schedule (`CronSchedule.describe`):**
  - Traduce pattern comuni e macro `@` in etichette leggibili senza dipendenze esterne (es. `*/15 * * * *` → `every 15m`, `00 09 * * 1-5` → `Mon-Fri at 09:00`, `45 09,21 * * *` → `daily at 09:45, 21:45`), visibili nel campo `Summary` del modale dettaglio, in `schedule.human` nel `--json` e ricercabili tramite `/`.
- [x] **Calcolo prossima esecuzione (`CronSchedule.next_run` / `format_next_run`):**
  - Motore puro Python (`datetime`/`calendar`) a salti rapidi per 5 campi e macro `@` (range, step, liste, nomi mesi/giorni, `0`/`7` per domenica, `FRI-SUN`, semantica OR di Vixie cron per DOM/DOW), mostrato nel campo `Next run` del modale con countdown relativo live e come ISO-8601 `schedule.next_run` nel `--json`.
- [x] **Test unitari:** aggiunti `test_v150_human_schedule_descriptions_and_filter`, `test_v150_next_run_edge_cases` e `test_v150_next_run_formatting_detail_modal_and_json` (anni bisestili 29 febbraio, date impossibili, fine mese, cambio anno, `0`/`7`, step/liste, DOM/DOW OR).

---

## Punto 7 — Backup, versioning locale (senza Git) e recovery dei job (`v1.6.0`)

Versioning nativo e *zero-dependency* (solo stdlib Python: `hashlib`, `difflib`, `datetime`, scrittura atomica), pensato per ambienti di produzione dove `git` non è installato o non è utilizzabile. `cronlens` rimane **rigorosamente in sola lettura di default**: il ripristino scrive su `crontab` solo su azione esplicita dell'utente.

- [ ] **Archivio snapshot immutabile e sicuro (`BackupStore`):**
  - Salvataggio in `$XDG_STATE_HOME/cronlens/backups/` (fallback `~/.local/state/cronlens/backups/`, configurabile via `--backup-dir` o `config.ini`) con permessi restrittivi (`0700` directory / `0600` file), scrittura atomica (`fsync` + `os.replace`) e controllo anti-symlink.
  - Ogni versione salva lo snapshot grezzo della crontab con metadati minimi (timestamp ISO-8601, ID versione, checksum `SHA-256`, utente, numero di job, nota opzionale `--message`), evitando duplicati se il contenuto non è cambiato (a meno di `--force`) e con retention configurabile (es. ultime `N` versioni).
- [ ] **Operazioni da riga di comando (CLI):**
  - `--backup [--message "..."]`: crea uno snapshot della crontab attiva in produzione (`crontab -l`) e stampa ID e `SHA-256`.
  - `--list-backups`: mostra la cronologia delle versioni salvate (ID, data/ora, numero job, hash, nota).
  - `--diff <id1> [id2]`: mostra il diff unificato (`difflib.unified_diff`) tra una versione salvata e la crontab attualmente in produzione (o tra due snapshot).
  - `--restore <id> [--dry-run] [--yes]`: verifica integrità `SHA-256`, mostra il diff delle modifiche, richiede conferma esplicita (salvo `--yes`), esegue automaticamente un **backup preventivo pre-restore** della crontab corrente e applica il ripristino tramite `crontab -` (usando il binario di sistema `/usr/bin:/bin` con timeout).
- [ ] **Integrazione TUI:**
  - Scorciatoia rapida per creare un backup della crontab corrente con conferma nel footer e modale dedicato per consultare la cronologia snapshot, visualizzare il diff rispetto alla produzione e avviare il recovery guidato con doppia conferma.
- [ ] **Test unitari & sicurezza:** test su creazione snapshot, deduplicazione `SHA-256`, integrità/manomissione, `diff`, `--dry-run`, backup pre-restore automatico e protezione symlink/permessi.

---

## Punto 8 — Audit logging delle operazioni utente (`v1.7.0`)

Tracciamento persistente e verificabile di tutte le attività svolte dall'utente, con attenzione particolare alle operazioni critiche di backup, versioning e recovery.

- [ ] **Motore di audit log (`AuditLogger`):**
  - Scrittura append-only (con sanitizzazione anti-log-injection tramite `TextSanitizer.sanitize`) in `$XDG_STATE_HOME/cronlens/audit.log` (fallback `~/.local/state/cronlens/audit.log`, configurabile via `--log-file` o `config.ini`), permessi `0600`, rifiuto symlink e rotazione automatica al superamento della dimensione massima configurata.
  - Formato strutturato leggibile (es. `ISO-8601 | user | pid | action | target | result | details`), facilmente filtrabile con strumenti standard (`grep`, `awk`).
- [ ] **Eventi tracciati:**
  - Avvio/chiusura sessione (sorgente letta, modalità CLI/TUI), salvataggio preferenze (`w`), cambio vista/filtri (opzionale/configurabile per livello di verbosità).
  - **Priorità massima su backup/versioning/recovery:** ogni `--backup`, `--list-backups`, `--diff`, `--restore` (inclusi `--dry-run`, conferme annullate, backup pre-restore, ID snapshot, `SHA-256` prima/dopo ed eventuali errori).
- [ ] **Consultazione da CLI e TUI:**
  - CLI: `--log` / `--show-log [--tail N]` per visualizzare rapidamente gli ultimi eventi di audit a terminale.
  - TUI: modale scrollabile in sola lettura per consultare il log delle operazioni direttamente dall'interfaccia.
- [ ] **Test unitari:** test su formato record, sanitizzazione newline/caratteri di controllo, permessi `0600`, rifiuto symlink, rotazione del file e tracciamento end-to-end di backup e restore.

---

## Punto 9 — Supporto mouse nella TUI (`v1.8.0`)

Supporto nativo al puntamento tramite mouse via `curses.mousemask` / `curses.KEY_MOUSE` (zero dipendenze, con degradazione sicura sui terminali che non lo supportano).

- [ ] **Abilitazione sicura e configurabile:**
  - Attivazione automatica di `curses.mousemask(...)` all'avvio della TUI (catturando eventuali errori sui terminali legacy).
  - Opzione `mouse = true|false` in `config.ini` e flag CLI `--no-mouse` / `--mouse` per disabilitare rapidamente la cattura mouse quando si preferisce la selezione testo nativa del terminale (es. copia/incolla SSH senza `Shift`).
- [ ] **Selettore temi (`t` / `T`) e menu interattivi:**
  - Click sinistro su una voce del menu temi: seleziona e applica subito l'anteprima live; doppio click (o secondo click sulla voce già evidenziata): conferma e chiude il modale.
  - Rotellina del mouse: scorrimento su/giù nella lista; click esterno al riquadro del modale: annulla e chiude.
- [ ] **Tabella principale e modali:**
  - Click sinistro su una riga job: sposta la selezione; doppio click sinistro: apre il modale Dettagli Job.
  - Rotellina del mouse: scorrimento della tabella principale e scorrimento verticale nei modali dettaglio, ambiente (`e`), aiuto (`?`), backup e audit log.
  - Click fuori dal riquadro di un modale aperto: chiude il modale.
- [ ] **Test unitari:** test di mapping coordinate `(x, y)` per tabella principale, modale temi e click fuori dai bordi, oltre a gestione sicura di `curses.getmouse()` in caso di `curses.error`.

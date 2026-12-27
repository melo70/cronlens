# Roadmap dei miglioramenti — cronlens

*Language: **Italiano** · [English](./ROADMAP.md)*

**Ultimo aggiornamento:** 2026-12-27  
**Versione di riferimento:** `v1.2.1`  
**Documenti correlati:** [Code Review (`CODE_REVIEW.it.md`)](./CODE_REVIEW.it.md) · [Security Audit (`SECURITY_AUDIT.it.md`)](./SECURITY_AUDIT.it.md) · [Guida al codice (`guida-al-codice-cronlens.md`)](./guida-al-codice-cronlens.md)

Questo documento traccia il piano incrementale di bugfix, hardening e nuove funzionalità per `cronlens`, nel rispetto dei vincoli architetturali del progetto (*single-file*, *zero-dependency*, *read-only*, Python 3.7+).

---

## Riepilogo avanzamento

| Punto | Titolo | Riferimenti | Stato |
| --- | --- | --- | --- |
| **1** | Fix prioritari da Code Review (ASCII/`LC_ALL=C`, env, temi, UX) | `REV-01`, `REV-03`, `REV-04`, `REV-07`, `REV-08`, `REV-09`, `REV-12` (parz.) | **Completato** |
| **2** | Modali scrollabili e layout su terminali stretti | `REV-02`, `REV-06` | **Completato** |
| **3** | Hardening, parser avanzato e prestazioni | `REV-05`, `REV-10`, `REV-11` | Da fare |
| **4** | Nuove feature TUI (commenti job, Help `?`, righe saltate) | Miglioramento TUI | Da fare |
| **5** | Nuove feature CLI (`--version`, `--list-themes`, `--json`, `--system`, flag inversi) | `REV-12` (residuo) + Miglioramento CLI | Da fare |
| **6** | Schedule leggibile e calcolo prossima esecuzione (`Next run`) | Miglioramento dominio | Da fare |

---

## Punto 1 — Fix prioritari da Code Review ✅ *(Completato)*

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

## Punto 2 — Modali scrollabili e layout su terminali stretti ✅ *(Completato)*

- [x] **`REV-02` — Scroll verticale nei modali con indicatore di posizione:**
  - **Modale variabili d'ambiente (`e`):** scorrimento con `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn`, `g`/`G` e indicatore nel titolo (`[first-last/total]`), così che variabili critiche in fondo (es. `LD_PRELOAD`) non siano mai inaccessibili.
  - **Modale dettaglio job (`Enter`/`Space`):** scorrimento verticale con `PgUp`/`PgDn` e `g`/`G` (mantenendo `↑`/`↓` e `j`/`k` per cambiare job e azzerando lo scroll al cambio job) per ispezionare comandi e `Cron line` molto lunghi.
- [x] **`REV-06` — Layout pulito in vista `5-fields` su terminali stretti:**
  - Introdotto `CursesRenderer.column_gap()` (1 spazio su terminali stretti, 2 spazi normalmente) e ridistribuzione dei tagli in `compute_widths()` quando `diff < 0` per evitare overflow in vista a 7 colonne (24–40 colonne).
- [x] **Test unitari:** aggiunti `test_rev02_scrollable_modals_and_key_navigation` e `test_rev06_compute_widths_narrow_terminal_no_overflow` in `test_cronlens.py`.

---

## Punto 3 — Hardening, parser avanzato e prestazioni

- [ ] **`REV-05` — Lettura realmente bounded su `crontab -l`:**
  - Sostituire `subprocess.run(..., capture_output=True)` con `subprocess.Popen` + `BoundedReader.read_bytes()` e gestione esplicita del timeout (`proc.kill()` + `proc.wait()`), applicando il limite di 10 MiB prima dell'allocazione in memoria.
- [ ] **`REV-10` — Rifiniture di `CronParser`:**
  - Escludere `%` da `REDIRECT_RE` (carattere speciale in Vixie cron per newline/stdin).
  - Migliorare `split_executable_and_options()` per preservare le virgolette originali nelle `Options` del modale e gestire meglio comandi concatenati (`&&`, `;`).
- [ ] **`REV-11` — Caching nel render loop:**
  - Cachare `_visible_entries()` per `(filter_text, sort_idx)` e le larghezze di `compute_widths()` per `(len(visible), full_cron, raw_mode, max_x)` per mantenere fluido lo scorrimento anche su crontab molto estesi.
- [ ] **Estensione test:** handler tastiera di `CronLensApp` (`_handle_filter_key`, modali, `PgUp`/`PgDn`, `g`/`G`, sort `directory`) e casi d'errore di `ConfigStore.load` / `CrontabLoader`.

---

## Punto 4 — Nuove feature TUI (usabilità & audit)

- [ ] **Commenti descrittivi associati ai job:**
  - Catturare le righe `# commento` immediatamente adiacenti sopra ciascun job cron e mostrarle in un campo dedicato (`Comment` / `Notes`) nel modale di dettaglio (e opzionalmente ricercabili col filtro `/`).
- [ ] **Modale di aiuto (`?` / `h`):**
  - Finestra centrata con l'elenco completo delle scorciatoie da tastiera (utile su terminali stretti dove la barra di aiuto in basso viene troncata).
- [ ] **Indicatore di righe saltate / malformate:**
  - Contare le righe non vuote e non commentate scartate dal parser (`len(parts) < 6`) ed esporre un badge nell'header (es. `skipped: N`) per massima trasparenza in contesto di audit.

---

## Punto 5 — Nuove feature CLI & crontab di sistema

- [x] **`-v` / `-V` / `--version`:**
  - Espone `cronlens <__version__>` direttamente da CLI (anche in installazioni *standalone* a file singolo senza TTY), con test di sincronizzazione verso `pyproject.toml`.
- [ ] **`--list-themes`:**
  - Elencare i temi disponibili (distinguendo 8-colori e 256-colori) direttamente da CLI.
- [ ] **Flag CLI inversi (completamento `REV-12`):**
  - Aggiungere `--compact`, `--clean`, `--color`, `--unicode` e `--sort <original|time|directory>` per sovrascrivere puntualmente qualsiasi preferenza salvata in `config.ini`.
- [ ] **Esportazione non interattiva (`--json`):**
  - Stampare i job (e le variabili d'ambiente) in formato JSON su `stdout` senza richiedere un TTY, consentendo l'integrazione in pipeline di audit (`cronlens --json | jq`).
- [ ] **Supporto crontab di sistema (`--system`):**
  - Gestire il formato a 6 campi di `/etc/crontab` e `/etc/cron.d/*` (con campo `USER`), visualizzando la colonna utente nella tabella e nel modale di dettaglio.
- [ ] **Aggiornamento documentazione:** aggiornare `README.md`, `man/cronlens.1` e la guida al codice con i nuovi flag.

---

## Punto 6 — Schedule leggibile & prossima esecuzione (`Next run`)

- [ ] **Descrizione sintetica dello schedule:**
  - Tradurre pattern comuni in etichette leggibili senza dipendenze esterne (es. `*/15 * * * *` → `every 15m`, `0 2 * * 1-5` → `02:00 (Mon-Fri)`).
- [ ] **Calcolo prossima esecuzione (`Next run`):**
  - Calcolare in puro Python (`datetime`) la prossima data/ora di esecuzione per i job con espressione a 5 campi (con gestione corretta di range, step, liste, nomi mesi/giorni e combinazione DOM/DOW) e mostrarla nel modale di dettaglio.
- [ ] **Test unitari:** suite dedicata su edge case cron (anni bisestili, fine mese, `0`/`7` per domenica, step e liste, cambio anno).

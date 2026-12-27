# VHS tape script for cronlens (v1.9.0)
# Docs: https://github.com/charmbracelet/vhs
# Regenerate GIF: vhs demo.tape

Output assets/demo.gif

Require python3

Set Shell "bash"
Set FontSize 15
Set Width 1140
Set Height 680
Set Padding 16
Set Margin 16
Set MarginFill "#1e1e2e"
Set BorderRadius 10
Set Framerate 15
Set TypingSpeed 55ms
Set CursorBlink false
Set Theme "Catppuccin Mocha"
Set LoopOffset 15%

# Isolated sandbox state so the demo never modifies ~/.config or ~/.local/state
# and seeds one earlier snapshot to demonstrate colored diff in the Backups modal
Hide
Type "rm -rf /tmp/cronlens-demo && mkdir -p /tmp/cronlens-demo/config /tmp/cronlens-demo/state"
Enter
Type "export XDG_CONFIG_HOME=/tmp/cronlens-demo/config XDG_STATE_HOME=/tmp/cronlens-demo/state"
Enter
Type "sed 's/--keep 30/--keep 14/' sample_crontab.txt > /tmp/cronlens-demo/prev.cron && python3 cronlens.py --backup -m 'before retention tuning' /tmp/cronlens-demo/prev.cron >/dev/null && rm -f /tmp/cronlens-demo/prev.cron"
Enter
Type "clear"
Enter
Sleep 400ms
Show

# 1. CLI version & live ANSI color theme gallery (--version, --list-themes)
Type "python3 cronlens.py --version"
Enter
Sleep 800ms
Type "python3 cronlens.py --list-themes"
Enter
Sleep 2.2s

# 2. Launch cronlens TUI against the sample crontab
Type "clear"
Enter
Sleep 250ms
Type "python3 cronlens.py sample_crontab.txt"
Sleep 450ms
Enter
Sleep 1.5s

# 3. Navigate rows
Down 3
Sleep 450ms
Down 3
Sleep 650ms

# 4. Job Details modal: Summary, live Next run countdown, Comment & job switching
Enter
Sleep 2.2s
Down
Sleep 1.4s
Down
Sleep 1.4s
Escape
Sleep 600ms

# 5. Interactive Theme Picker modal (t) with live preview + B&W toggle (b)
Type "t"
Sleep 900ms
Type "G"
Sleep 500ms
Up 5
Sleep 900ms
Down
Sleep 900ms
Down
Sleep 900ms
Up 2
Sleep 700ms
Enter
Sleep 800ms
Type "b"
Sleep 800ms
Type "b"
Sleep 700ms

# 6. Crontab Environment Variables modal (e) with sensitive [!] flags
Type "e"
Sleep 1.6s
Escape
Sleep 600ms

# 7. Toggle 5-field cron view (f) and raw command view (r)
Type "f"
Sleep 1.2s
Type "r"
Sleep 1.2s
Type "r"
Sleep 500ms
Type "f"
Sleep 600ms

# 8. Cycle sort order (s: original -> time -> directory)
Type "s"
Sleep 1s
Type "s"
Sleep 1s
Type "s"
Sleep 600ms

# 9. Interactive live filter (/) matching human-readable schedule & comments
Type "/"
Sleep 300ms
Type "mon-fri"
Sleep 900ms
Enter
Sleep 1.3s
Enter
Sleep 1.5s
Escape
Sleep 450ms
# Clear filter (/ + Esc)
Type "/"
Escape
Sleep 600ms

# 10. Git-free local backup (Shift+S) & Backups modal (v) with colored diff
Type "S"
Sleep 1.2s
Type "v"
Sleep 1.4s
Down
Sleep 700ms
Enter
Sleep 2s
Escape
Sleep 600ms
Escape
Sleep 600ms

# 11. Save preferences to config.ini (w) & inspect read-only Audit Log modal (l)
Type "w"
Sleep 1s
Type "l"
Sleep 2s
Escape
Sleep 600ms

# 12. Interactive Help menu (?) with cursor navigation & detail/examples sub-window
Type "?"
Sleep 1.1s
Down 4
Sleep 550ms
Down 3
Sleep 750ms
Enter
Sleep 2.4s
Escape
Sleep 700ms
Escape
Sleep 500ms

# 13. Full screen redraw (Ctrl+L) & clean exit (q)
Ctrl+l
Sleep 700ms
Type "q"
Sleep 600ms

# 14. Non-interactive JSON export (--json with human schedule & next_run)
Type "python3 cronlens.py --json sample_crontab.txt | head -n 26"
Enter
Sleep 2.4s

# Cleanup demo temp files
Hide
Type "rm -rf /tmp/cronlens-demo"
Enter
Sleep 200ms
Show

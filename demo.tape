# VHS tape script for cronlens
# Docs: https://github.com/charmbracelet/vhs

Output assets/demo.gif

Require python3

Set Shell "bash"
Set FontSize 15
Set Width 1100
Set Height 640
Set Padding 16
Set Margin 16
Set MarginFill "#1e1e2e"
Set BorderRadius 10
Set Framerate 15
Set TypingSpeed 60ms
Set CursorBlink false
Set Theme "Catppuccin Mocha"
Set LoopOffset 10%

# Launch cronlens against the sample crontab
Type "python3 cronlens.py sample_crontab.txt"
Sleep 500ms
Enter
Sleep 1.5s

# 1. Navigate rows
Down 3
Sleep 500ms
Down 2
Sleep 700ms

# 2. Open detail modal and browse adjacent jobs
Enter
Sleep 1.8s
Down
Sleep 1s
Down
Sleep 1s

# 3. Cycle color themes (c / C) and toggle Black & White (b)
Type "c"
Sleep 800ms
Type "c"
Sleep 800ms
Type "c"
Sleep 800ms
Type "b"
Sleep 900ms
Type "b"
Sleep 700ms

# Close modal
Escape
Sleep 700ms

# 4. Inspect crontab environment variables modal (e)
Type "e"
Sleep 1.8s
Escape
Sleep 600ms

# 5. Toggle 5-field cron view (f) and raw command view (r)
Type "f"
Sleep 1.3s
Type "r"
Sleep 1.3s
Type "r"
Sleep 600ms
Type "f"
Sleep 700ms

# 6. Cycle sort order (s: original -> time -> directory)
Type "s"
Sleep 1.1s
Type "s"
Sleep 1.1s
Type "s"
Sleep 700ms

# 7. Interactive filter (/)
Type "/"
Sleep 300ms
Type "ksh"
Sleep 900ms
Enter
Sleep 1.4s

# Open detail modal on filtered result
Enter
Sleep 1.5s
Escape
Sleep 500ms

# Clear filter (/ + Esc) and trigger full screen redraw (Ctrl+L)
Type "/"
Escape
Sleep 500ms
Ctrl+l
Sleep 1.2s

# Clean exit
Type "q"
Sleep 600ms

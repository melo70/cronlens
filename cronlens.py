#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# cronlens - Minimal, btop-inspired, zero-dependency read-only curses TUI viewer for crontab.
# Copyright (C) 2026 Carmelo Gargano (melo70)
#
# Thin executable launcher preserving direct `python3 cronlens.py` invocation.
"""Executable launcher delegating to the modular `cronlens` package."""

from __future__ import annotations

from cronlens import *  # noqa: F401,F403
from cronlens import __version__, main

if __name__ == "__main__":
    main()

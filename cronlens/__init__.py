# SPDX-License-Identifier: GPL-3.0-or-later
"""cronlens — Modular, zero-dependency, btop-inspired read-only curses TUI & CLI for crontab."""

from __future__ import annotations

import curses
import datetime
import subprocess

try:
    import fcntl
except ImportError:  # Non-POSIX platforms
    fcntl = None  # type: ignore[assignment]

__version__ = "2.0.0"

from .cli import format_json_export, main
from .core import (
    AppConfig,
    BackupRecord,
    BoundedReader,
    ColorPalette,
    CronEntry,
    CronParser,
    CronSchedule,
    HelpTopic,
    Rect,
    TextSanitizer,
    Theme,
    _SignalExit,
)
from .definitions_loader import DefinitionRegistry
from .services import (
    AuditLogger,
    BackupStore,
    ChangeEvent,
    ConfigStore,
    CrontabLoader,
    ExternalChangeWatcher,
)
from .ui import (
    BorderGlyphs,
    BtopChromeRenderer,
    ClassicTableWidget,
    CronLensApp,
    CursesRenderer,
    InspectorWidget,
    JobsTableWidget,
    KeymapDispatcher,
    LayoutEngine,
    LayoutPreset,
    PanelNode,
    RenderContext,
    ResolvedPanel,
    SplitChild,
    SplitNode,
    SystemAuditWidget,
    TabSpec,
    ThemeManager,
    TimelineWidget,
    Widget,
    WidgetFactory,
)

__all__ = [
    "__version__",
    "curses",
    "fcntl",
    "subprocess",
    "_SignalExit",
    "AppConfig",
    "AuditLogger",
    "BackupRecord",
    "BackupStore",
    "BorderGlyphs",
    "BoundedReader",
    "BtopChromeRenderer",
    "ChangeEvent",
    "ClassicTableWidget",
    "ColorPalette",
    "ConfigStore",
    "CronEntry",
    "CronLensApp",
    "CronParser",
    "CronSchedule",
    "CrontabLoader",
    "CursesRenderer",
    "DefinitionRegistry",
    "ExternalChangeWatcher",
    "HelpTopic",
    "InspectorWidget",
    "JobsTableWidget",
    "KeymapDispatcher",
    "LayoutEngine",
    "LayoutPreset",
    "PanelNode",
    "Rect",
    "RenderContext",
    "ResolvedPanel",
    "SplitChild",
    "SplitNode",
    "SystemAuditWidget",
    "TabSpec",
    "TextSanitizer",
    "Theme",
    "ThemeManager",
    "TimelineWidget",
    "Widget",
    "WidgetFactory",
    "format_json_export",
    "main",
]

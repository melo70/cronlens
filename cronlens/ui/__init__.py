# SPDX-License-Identifier: GPL-3.0-or-later
"""btop-inspired modular curses UI layer (themes, layouts, primitives, widgets, modals, app)."""

from .app import CronLensApp
from .commands import KeymapDispatcher
from .layout import LayoutEngine, LayoutPreset, PanelNode, ResolvedPanel, SplitChild, SplitNode
from .modals import CursesRenderer
from .primitives import BorderGlyphs, BtopChromeRenderer, TabSpec
from .theme_manager import ThemeManager
from .widgets import (
    ClassicTableWidget,
    InspectorWidget,
    JobsTableWidget,
    RenderContext,
    SystemAuditWidget,
    TimelineWidget,
    Widget,
    WidgetFactory,
)

__all__ = [
    "BorderGlyphs",
    "BtopChromeRenderer",
    "ClassicTableWidget",
    "CronLensApp",
    "CursesRenderer",
    "InspectorWidget",
    "JobsTableWidget",
    "KeymapDispatcher",
    "LayoutEngine",
    "LayoutPreset",
    "PanelNode",
    "RenderContext",
    "ResolvedPanel",
    "SplitChild",
    "SplitNode",
    "SystemAuditWidget",
    "TabSpec",
    "ThemeManager",
    "TimelineWidget",
    "Widget",
    "WidgetFactory",
]

# SPDX-License-Identifier: GPL-3.0-or-later
"""Composite Pattern layout engine resolving declarative btop presets from definitions/layouts.json."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import math
from typing import Any

from ..core.models import Rect
from ..definitions_loader import DefinitionRegistry


@dataclass(frozen=True)
class ResolvedPanel:
    """Concrete screen placement for a named widget and its border color role."""

    widget: str
    border_role: str
    rect: Rect


class LayoutNode(ABC):
    """Abstract node in the Composite layout tree."""

    @abstractmethod
    def resolve(self, bounds: Rect) -> list[ResolvedPanel]:
        """Recursively allocates concrete screen rectangles for descendant panels."""


@dataclass(frozen=True)
class PanelNode(LayoutNode):
    """Leaf node representing a single btop dashboard widget."""

    widget: str
    border_role: str

    def resolve(self, bounds: Rect) -> list[ResolvedPanel]:
        if bounds.w <= 0 or bounds.h <= 0:
            return []
        return [ResolvedPanel(widget=self.widget, border_role=self.border_role, rect=bounds)]


@dataclass(frozen=True)
class SplitChild:
    """Weighted child entry inside a SplitNode."""

    ratio: float
    min_size: int
    max_size: int | None
    node: LayoutNode


@dataclass(frozen=True)
class SplitNode(LayoutNode):
    """Composite node splitting a rectangle horizontally (columns) or vertically (rows)."""

    direction: str  # "horizontal" | "vertical"
    children: tuple[SplitChild, ...]

    def _allocate_sizes(self, total: int) -> list[int]:
        count = len(self.children)
        if count == 0 or total <= 0:
            return []
        if count == 1:
            return [total]

        ratio_sum = sum(max(0.01, c.ratio) for c in self.children)
        sizes: list[int] = []
        for idx, child in enumerate(self.children):
            if idx == count - 1:
                alloc = max(1, total - sum(sizes))
            else:
                alloc = int(round(total * (max(0.01, child.ratio) / ratio_sum)))
                alloc = max(child.min_size, alloc)
                if child.max_size is not None:
                    alloc = min(child.max_size, alloc)
                remaining_min = sum(c.min_size for c in self.children[idx + 1 :])
                alloc = min(alloc, max(1, total - sum(sizes) - remaining_min))
            sizes.append(max(1, alloc))

        # Reconcile rounding difference cleanly on last panel
        diff = total - sum(sizes)
        if diff != 0:
            sizes[-1] = max(1, sizes[-1] + diff)
        return sizes

    def resolve(self, bounds: Rect) -> list[ResolvedPanel]:
        if bounds.w <= 0 or bounds.h <= 0 or not self.children:
            return []
        results: list[ResolvedPanel] = []
        if self.direction == "vertical":
            heights = self._allocate_sizes(bounds.h)
            cur_y = bounds.y
            for child, h in zip(self.children, heights):
                child_rect = Rect(y=cur_y, x=bounds.x, h=h, w=bounds.w)
                results.extend(child.node.resolve(child_rect))
                cur_y += h
        else:
            widths = self._allocate_sizes(bounds.w)
            cur_x = bounds.x
            for child, w in zip(self.children, widths):
                child_rect = Rect(y=bounds.y, x=cur_x, h=bounds.h, w=w)
                results.extend(child.node.resolve(child_rect))
                cur_x += w
        return results


@dataclass(frozen=True)
class LayoutPreset:
    """Declarative btop layout preset loaded from definitions/layouts.json."""

    name: str
    label: str
    description: str
    min_width: int
    min_height: int
    root: LayoutNode


class LayoutEngine:
    """Parses declarative presets from definitions/layouts.json and resolves responsive frames."""

    MAX_TREE_DEPTH: int = max(4, DefinitionRegistry.get_limit("max_json_depth", 16))

    @staticmethod
    def _safe_int(val: Any, default: int, min_v: int = 1) -> int:
        if isinstance(val, bool):
            return default
        try:
            parsed = int(val)
            return max(min_v, parsed)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _safe_float(val: Any, default: float, min_v: float = 0.05) -> float:
        if isinstance(val, bool):
            return default
        try:
            parsed = float(val)
            if not math.isfinite(parsed):
                return default
            return max(min_v, parsed)
        except (TypeError, ValueError):
            return default

    def __init__(self, layouts_data: dict[str, Any] | None = None) -> None:
        raw = layouts_data if layouts_data is not None else DefinitionRegistry.get_layouts()
        if not isinstance(raw, dict):
            raw = {}
        self.default_preset_name = str(raw.get("default_preset", "btop")).strip().lower()
        self.fallback_preset_name = str(raw.get("fallback_preset", "classic")).strip().lower()
        min_term = raw.get("min_terminal_size", {})
        self.min_term_width = (
            self._safe_int(min_term.get("width", 24), 24, min_v=16)
            if isinstance(min_term, dict)
            else 24
        )
        self.min_term_height = (
            self._safe_int(min_term.get("height", 6), 6, min_v=4)
            if isinstance(min_term, dict)
            else 6
        )
        self.presets: list[LayoutPreset] = self._parse_presets(raw.get("presets", []))
        if not self.presets:
            self.presets = [
                LayoutPreset(
                    name="classic",
                    label="classic",
                    description="Fallback full-width table",
                    min_width=24,
                    min_height=6,
                    root=PanelNode(widget="classic_table", border_role="box_jobs"),
                )
            ]

    @classmethod
    def _parse_node(cls, spec: Any, depth: int = 0) -> LayoutNode:
        if depth >= cls.MAX_TREE_DEPTH or not isinstance(spec, dict):
            return PanelNode(widget="classic_table", border_role="box_jobs")
        node_type = str(spec.get("type", "panel")).strip().lower()
        if node_type == "split":
            direction = str(spec.get("direction", "horizontal")).strip().lower()
            if direction not in ("horizontal", "vertical"):
                direction = "horizontal"
            raw_children = spec.get("children", [])
            children_out: list[SplitChild] = []
            if isinstance(raw_children, list):
                for ch in raw_children[:16]:
                    if not isinstance(ch, dict):
                        continue
                    ratio = cls._safe_float(ch.get("ratio", 0.5), 0.5, min_v=0.05)
                    min_size = cls._safe_int(ch.get("min_size", 4), 4, min_v=1)
                    max_raw = ch.get("max_size")
                    max_size = (
                        cls._safe_int(max_raw, min_size, min_v=min_size)
                        if max_raw is not None
                        else None
                    )
                    children_out.append(
                        SplitChild(
                            ratio=ratio,
                            min_size=min_size,
                            max_size=max_size,
                            node=cls._parse_node(ch.get("node"), depth + 1),
                        )
                    )
            if children_out:
                return SplitNode(direction=direction, children=tuple(children_out))
        widget = str(spec.get("widget", "classic_table")).strip().lower()
        border_role = str(spec.get("border_role", "box_jobs")).strip().lower()
        return PanelNode(widget=widget, border_role=border_role)

    @classmethod
    def _parse_presets(cls, items: Any) -> list[LayoutPreset]:
        if not isinstance(items, list):
            return []
        presets: list[LayoutPreset] = []
        for item in items[:32]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip().lower()
            if not name:
                continue
            presets.append(
                LayoutPreset(
                    name=name,
                    label=str(item.get("label", name)).strip() or name,
                    description=str(item.get("description", "")).strip(),
                    min_width=cls._safe_int(item.get("min_width", 24), 24, min_v=24),
                    min_height=cls._safe_int(item.get("min_height", 6), 6, min_v=6),
                    root=cls._parse_node(item.get("root"), 0),
                )
            )
        return presets

    def preset_names(self) -> list[str]:
        return [p.name for p in self.presets]

    def find_preset_index(self, name: str) -> int:
        target = name.strip().lower()
        for idx, preset in enumerate(self.presets):
            if preset.name == target:
                return idx
        for idx, preset in enumerate(self.presets):
            if preset.name == self.default_preset_name:
                return idx
        return 0

    def get_preset(self, name: str) -> LayoutPreset:
        return self.presets[self.find_preset_index(name)]

    def resolve(
        self, preset_name: str, screen_rect: Rect
    ) -> tuple[LayoutPreset, list[ResolvedPanel]]:
        """Resolves a preset into concrete panel rects, falling back cleanly on narrow terminals."""
        requested = self.get_preset(preset_name)
        active = requested
        if screen_rect.w < requested.min_width or screen_rect.h < requested.min_height:
            # Try progressively smaller presets before falling back to classic
            fallback = self.get_preset(self.fallback_preset_name)
            active = fallback
            for candidate in self.presets:
                if (
                    candidate.name != requested.name
                    and screen_rect.w >= candidate.min_width
                    and screen_rect.h >= candidate.min_height
                ):
                    if candidate.name == "timeline" and requested.name == "btop":
                        active = candidate
                        break
                    if candidate.name == "split" and requested.name == "btop":
                        active = candidate
                        break
        return active, active.root.resolve(screen_rect)

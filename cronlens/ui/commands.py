# SPDX-License-Identifier: GPL-3.0-or-later
"""Command Pattern dispatcher driven by definitions/keybindings.json (no hard-coded keys)."""

from __future__ import annotations

import curses
from typing import Any

from ..definitions_loader import DefinitionRegistry


class KeymapDispatcher:
    """Resolves raw curses keypresses into semantic command names per UI context."""

    @staticmethod
    def _symbolic_key_values(token: str) -> tuple[int | str, ...]:
        mapping: dict[str, tuple[int | str, ...]] = {
            "CTRL_C": (3,),
            "CTRL_L": (12,),
            "EOF": (-1,),
            "KEY_ESC": (27,),
            "ENTER": (10, 13, curses.KEY_ENTER),
            "SPACE": (" ",),
            "KEY_UP": (curses.KEY_UP,),
            "KEY_DOWN": (curses.KEY_DOWN,),
            "KEY_LEFT": (curses.KEY_LEFT,),
            "KEY_RIGHT": (curses.KEY_RIGHT,),
            "KEY_NPAGE": (curses.KEY_NPAGE,),
            "KEY_PPAGE": (curses.KEY_PPAGE,),
            "KEY_RESIZE": (curses.KEY_RESIZE,),
            "KEY_F5": (curses.KEY_F5,),
            "KEY_BACKSPACE": (curses.KEY_BACKSPACE, 127, 8),
            "KEY_MOUSE": (getattr(curses, "KEY_MOUSE", -999),),
        }
        if token in mapping:
            return mapping[token]
        if len(token) == 1:
            return (token,)
        return ()

    def __init__(self, keybindings_data: dict[str, Any] | None = None) -> None:
        raw = keybindings_data if keybindings_data is not None else DefinitionRegistry.get_keybindings()
        self._contexts: dict[str, dict[int | str, str]] = {}
        contexts = raw.get("contexts", {})
        if isinstance(contexts, dict):
            for ctx_name, actions in contexts.items():
                if not isinstance(actions, dict):
                    continue
                ctx_map: dict[int | str, str] = {}
                for action_name, key_tokens in actions.items():
                    if not isinstance(action_name, str) or not isinstance(key_tokens, list):
                        continue
                    for tok in key_tokens:
                        if not isinstance(tok, str):
                            continue
                        for val in self._symbolic_key_values(tok):
                            ctx_map[val] = action_name
                self._contexts[ctx_name] = ctx_map

    def resolve(self, context: str, key: int | str) -> str | None:
        """Returns the semantic action name bound to `key` in `context`, or None."""
        ctx_map = self._contexts.get(context)
        if not ctx_map:
            return None
        return ctx_map.get(key)

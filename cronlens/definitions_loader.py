# SPDX-License-Identifier: GPL-3.0-or-later
"""Secure Registry/Repository for external JSON definitions (themes, layouts, keybindings, security)."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from .core.security import BoundedReader, TextSanitizer


class DefinitionRegistry:
    """Loads, validates, and caches external JSON definitions with optional XDG user overrides.

    Security invariants:
      - Bounded reads (MAX_DEFINITION_BYTES = 512 KiB) via O_NOFOLLOW + S_ISREG.
      - Strict filename whitelist (no path traversal).
      - Relative XDG_CONFIG_HOME is ignored per XDG Base Directory Specification.
      - Invalid or tampered user overrides emit a sanitized warning and safely fall back
        to packaged defaults.
    """

    MAX_DEFINITION_BYTES = 512 * 1024  # 512 KiB
    MAX_MERGE_DEPTH = 16
    NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")
    _PACKAGED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "definitions")
    _cache: dict[str, dict[str, Any]] = {}
    _cache_epoch: int = 0

    @classmethod
    def cache_epoch(cls) -> int:
        return cls._cache_epoch

    @classmethod
    def packaged_dir(cls) -> str:
        return cls._PACKAGED_DIR

    @classmethod
    def user_override_dir(cls) -> str:
        xdg_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".config")
        if xdg_home:
            expanded = os.path.expanduser(xdg_home)
            base_dir = expanded if os.path.isabs(expanded) else default_base
        else:
            base_dir = default_base
        return os.path.join(base_dir, "cronlens", "definitions")

    @classmethod
    def _load_json_file(cls, path: str, reject_symlink: bool = True) -> dict[str, Any]:
        raw = BoundedReader.read_regular_file(
            path, cls.MAX_DEFINITION_BYTES, path, reject_symlink=reject_symlink
        )
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ValueError(f"Definition root must be a JSON object: {path}")
        return data

    @classmethod
    def _deep_merge(
        cls, base: dict[str, Any], override: dict[str, Any], depth: int = 0
    ) -> dict[str, Any]:
        if depth >= cls.MAX_MERGE_DEPTH:
            return dict(base)
        merged: dict[str, Any] = dict(base)
        for key, val in override.items():
            if isinstance(val, dict) and isinstance(merged.get(key), dict):
                merged[key] = cls._deep_merge(merged[key], val, depth + 1)
            else:
                merged[key] = val
        return merged

    @classmethod
    def load(
        cls,
        name: str,
        *,
        allow_user_override: bool = True,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Loads a named JSON definition from packaged definitions + optional user override."""
        if not cls.NAME_RE.match(name):
            raise ValueError(f"Invalid definition name: '{name}'")

        if use_cache and allow_user_override and name in cls._cache:
            return cls._cache[name]

        pkg_path = os.path.join(cls._PACKAGED_DIR, f"{name}.json")
        base_data = cls._load_json_file(pkg_path, reject_symlink=False)

        result = base_data
        if allow_user_override:
            user_path = os.path.join(cls.user_override_dir(), f"{name}.json")
            if os.path.lexists(user_path):
                try:
                    user_data = cls._load_json_file(user_path, reject_symlink=True)
                    result = cls._deep_merge(base_data, user_data)
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    TextSanitizer.stderr(
                        f"Warning: ignoring invalid definition override {user_path}: {exc}"
                    )

        if use_cache and allow_user_override:
            cls._cache[name] = result
        return result

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()
        cls._cache_epoch += 1

    @classmethod
    def get_security(cls) -> dict[str, Any]:
        return cls.load("security")

    @classmethod
    def get_limit(cls, key: str, default: Any) -> Any:
        limits = cls.get_security().get("limits", {})
        val = limits.get(key, default)
        if isinstance(default, bool):
            return val if isinstance(val, bool) else default
        if isinstance(default, int):
            if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                return val
            return default
        if isinstance(default, float):
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
                return float(val)
            return default
        return val if val is not None else default

    @classmethod
    def get_themes(cls) -> dict[str, Any]:
        return cls.load("themes")

    @classmethod
    def get_layouts(cls) -> dict[str, Any]:
        return cls.load("layouts")

    @classmethod
    def get_keybindings(cls) -> dict[str, Any]:
        return cls.load("keybindings")

    @classmethod
    def get_help_topics(cls) -> dict[str, Any]:
        return cls.load("help_topics")

    @classmethod
    def get_ui_strings(cls) -> dict[str, Any]:
        return cls.load("ui_strings")


# Apply external security sanitizer pattern & chunk size on import
_SEC_BOOT = DefinitionRegistry.get_security()
_CTRL_PAT = _SEC_BOOT.get("sanitizer", {}).get("ctrl_chars_re")
if isinstance(_CTRL_PAT, str):
    TextSanitizer.configure_pattern(_CTRL_PAT)
BoundedReader.CHUNK_SIZE = max(4096, DefinitionRegistry.get_limit("chunk_size", 65536))

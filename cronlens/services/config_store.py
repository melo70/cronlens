# SPDX-License-Identifier: GPL-3.0-or-later
"""INI configuration persistence (defaults < config.ini < CLI flags) with atomic 0600 saves."""

from __future__ import annotations

import configparser
import os
import sys
import tempfile

from ..core.models import AppConfig
from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry


class ConfigStore:
    """Handles path resolution, loading, and atomic saving of config.ini."""

    MAX_CONFIG_BYTES: int = DefinitionRegistry.get_limit("max_config_bytes", 1 * 1024 * 1024)
    VALID_BORDERS = ("auto", "ascii", "unicode")
    SORT_ALIASES = {
        "original": "original",
        "time": "time",
        "directory": "directory",
        "dir": "directory",
    }
    SORT_TO_INI = {
        "original": "original",
        "time": "time",
        "directory": "directory",
    }

    @staticmethod
    def _default_preset() -> str:
        return str(DefinitionRegistry.get_layouts().get("default_preset", "btop"))

    @staticmethod
    def _valid_presets() -> set[str]:
        presets = DefinitionRegistry.get_layouts().get("presets", [])
        return {
            str(p.get("name", "")).strip().lower()
            for p in presets
            if isinstance(p, dict) and str(p.get("name", "")).strip()
        } or {"btop", "split", "timeline", "classic"}

    @staticmethod
    def default_paths() -> tuple[str, str]:
        xdg_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".config")
        if xdg_home:
            expanded_xdg = os.path.expanduser(xdg_home)
            base_dir = expanded_xdg if os.path.isabs(expanded_xdg) else default_base
        else:
            base_dir = default_base
        xdg_path = os.path.join(base_dir, "cronlens", "config.ini")
        legacy_path = os.path.join(os.path.expanduser("~"), ".cronlens.ini")
        return xdg_path, legacy_path

    @classmethod
    def resolve_path(cls, explicit_path: str | None) -> tuple[str, bool]:
        """Returns (config_path, exists_on_disk)."""
        if explicit_path:
            expanded = os.path.expanduser(explicit_path)
            return expanded, os.path.isfile(expanded)
        xdg_path, legacy_path = cls.default_paths()
        if os.path.isfile(xdg_path):
            return xdg_path, True
        if os.path.isfile(legacy_path):
            return legacy_path, True
        return xdg_path, False

    @classmethod
    def load(cls, explicit_path: str | None) -> AppConfig:
        cfg_path, exists = cls.resolve_path(explicit_path)
        cfg = AppConfig(
            config_path=cfg_path,
            preset=cls._default_preset(),
            backup_keep=DefinitionRegistry.get_limit("default_backup_keep", 50),
            audit_max_bytes=DefinitionRegistry.get_limit("default_audit_max_bytes", 5 * 1024 * 1024),
        )
        if explicit_path and not exists:
            TextSanitizer.stderr(f"Error: configuration file not found: {cfg_path}")
            sys.exit(1)
        if not exists:
            return cfg

        parser = configparser.ConfigParser(interpolation=None)
        try:
            raw_cfg = BoundedReader.read_regular_file(
                cfg_path, cls.MAX_CONFIG_BYTES, cfg_path, reject_symlink=False
            )
            parser.read_string(raw_cfg.decode("utf-8", errors="replace"), source=cfg_path)
        except (configparser.Error, OSError, ValueError) as exc:
            TextSanitizer.stderr(f"Warning: invalid configuration in {cfg_path}: {exc}")
            return cfg

        if parser.has_section("ui"):
            ui = parser["ui"]
            theme_val = ui.get("theme", fallback="").strip()
            if theme_val:
                cfg.theme = theme_val

            try:
                cfg.color = ui.getboolean("color", fallback=cfg.color)
            except ValueError:
                pass

            borders_val = ui.get("borders", fallback=cfg.borders).strip().lower()
            if borders_val in cls.VALID_BORDERS:
                cfg.borders = borders_val

            view_val = ui.get("view", fallback="").strip().lower()
            if view_val in ("full", "full-cron", "5-fields"):
                cfg.full_cron = True
            elif view_val == "compact":
                cfg.full_cron = False

            try:
                cfg.raw = ui.getboolean("raw", fallback=cfg.raw)
            except ValueError:
                pass

            sort_val = ui.get("sort", fallback=cfg.sort).strip().lower()
            if sort_val in cls.SORT_ALIASES:
                cfg.sort = cls.SORT_ALIASES[sort_val]

            try:
                cfg.mouse = ui.getboolean("mouse", fallback=cfg.mouse)
            except ValueError:
                pass

            preset_val = ui.get("preset", fallback=cfg.preset).strip().lower()
            if preset_val in cls._valid_presets():
                cfg.preset = preset_val

        if parser.has_section("backup"):
            bk = parser["backup"]
            bk_dir = bk.get("dir", fallback="").strip()
            if bk_dir:
                cfg.backup_dir = bk_dir
            try:
                keep_val = bk.getint("keep", fallback=cfg.backup_keep)
                if keep_val >= 0:
                    cfg.backup_keep = keep_val
            except ValueError:
                pass

        if parser.has_section("audit"):
            au = parser["audit"]
            log_path = au.get("log_file", fallback="").strip()
            if log_path:
                cfg.audit_log_file = log_path
            try:
                cfg.audit_enabled = au.getboolean("enabled", fallback=cfg.audit_enabled)
            except ValueError:
                pass
            try:
                max_b = au.getint("max_bytes", fallback=cfg.audit_max_bytes)
                if max_b >= 0:
                    cfg.audit_max_bytes = max_b
            except ValueError:
                pass
            try:
                cfg.audit_verbose = au.getboolean("verbose", fallback=cfg.audit_verbose)
            except ValueError:
                pass

        return cfg

    @classmethod
    def _serialize(cls, config: AppConfig) -> str:
        sort_out = cls.SORT_TO_INI.get(config.sort, "original")
        view_out = "full" if config.full_cron else "compact"
        color_out = "true" if config.color else "false"
        raw_out = "true" if config.raw else "false"
        borders_out = config.borders if config.borders in cls.VALID_BORDERS else "auto"
        mouse_out = "true" if config.mouse else "false"
        safe_preset = TextSanitizer.sanitize(config.preset).strip().lower()
        if safe_preset not in cls._valid_presets():
            safe_preset = cls._default_preset()
        safe_theme = TextSanitizer.sanitize(config.theme).strip() or "Classic"
        safe_backup_dir = TextSanitizer.sanitize(config.backup_dir).strip()
        safe_audit_log = TextSanitizer.sanitize(config.audit_log_file).strip()

        backup_dir_line = (
            f"dir = {safe_backup_dir}"
            if safe_backup_dir
            else "# dir = ~/.local/state/cronlens/backups"
        )
        audit_log_line = (
            f"log_file = {safe_audit_log}"
            if safe_audit_log
            else "# log_file = ~/.local/state/cronlens/audit.log"
        )
        audit_enabled_out = "true" if config.audit_enabled else "false"
        audit_verbose_out = "true" if config.audit_verbose else "false"

        return (
            "# cronlens configuration file\n"
            "# Priority: defaults < config.ini < CLI flags\n"
            "# Full reference: man 5 cronlens\n\n"
            "[ui]\n"
            "# Color theme name (run 'cronlens --list-themes' to see all 18 palettes)\n"
            f"theme = {safe_theme}\n\n"
            "# Enable colors on startup (true / false)\n"
            f"color = {color_out}\n\n"
            "# Border style: auto | ascii | unicode\n"
            f"borders = {borders_out}\n\n"
            "# Layout preset: btop | split | timeline | classic\n"
            f"preset = {safe_preset}\n\n"
            "# Initial table layout: compact | full\n"
            f"view = {view_out}\n\n"
            "# Show uncleaned raw commands on startup (true / false)\n"
            f"raw = {raw_out}\n\n"
            "# Initial sort order: original | time | directory\n"
            f"sort = {sort_out}\n\n"
            "# Enable mouse click & wheel support in TUI (true / false)\n"
            f"mouse = {mouse_out}\n\n"
            "[backup]\n"
            "# Directory for Git-free SHA-256 crontab snapshots (default: $XDG_STATE_HOME/cronlens/backups)\n"
            f"{backup_dir_line}\n\n"
            "# Maximum snapshots to retain (0 = unlimited, default: 50)\n"
            f"keep = {max(0, config.backup_keep)}\n\n"
            "[audit]\n"
            "# Path to persistent append-only audit log (default: $XDG_STATE_HOME/cronlens/audit.log)\n"
            f"{audit_log_line}\n\n"
            "# Enable audit logging (true / false)\n"
            f"enabled = {audit_enabled_out}\n\n"
            "# Rotate audit log when file size reaches max_bytes (0 = no rotation, default: 5 MiB)\n"
            f"max_bytes = {max(0, config.audit_max_bytes)}\n\n"
            "# Also record interactive UI toggles (view/raw) in the audit log (true / false)\n"
            f"verbose = {audit_verbose_out}\n"
        )

    @classmethod
    def save(cls, config: AppConfig) -> tuple[bool, str]:
        cfg_path = config.config_path
        content = cls._serialize(config)
        try:
            abs_cfg_path = os.path.abspath(cfg_path)
            if os.path.islink(abs_cfg_path):
                return False, "Error saving config: target path is a symlink"
            parent = os.path.dirname(abs_cfg_path)
            if parent:
                BoundedReader.ensure_private_dir(parent)
            tmp_path: str | None = None
            try:
                fd, tmp_path = tempfile.mkstemp(prefix=".cronlens.", suffix=".tmp", dir=parent)
                try:
                    os.chmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                    fh.flush()
                    os.fsync(fh.fileno())
                if os.path.islink(abs_cfg_path):
                    raise OSError("target path is a symlink")
                os.replace(tmp_path, abs_cfg_path)
                tmp_path = None
            finally:
                if tmp_path is not None:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            home = os.path.expanduser("~")
            if cfg_path == home:
                display_path = "~"
            elif cfg_path.startswith(home + os.sep):
                display_path = "~" + cfg_path[len(home):]
            else:
                display_path = cfg_path
            return True, f"Preferences saved to {display_path}"
        except OSError as exc:
            return False, f"Error saving config: {exc}"

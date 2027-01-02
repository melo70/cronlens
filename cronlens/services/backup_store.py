# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Git-free SHA-256 crontab backup, versioning, unified diff, and safe recovery store."""

from __future__ import annotations

import datetime
import difflib
import getpass
import hashlib
import json
import os
import re
import tempfile

from ..core.models import BackupRecord
from ..core.parser import CronParser
from ..core.security import BoundedReader, TextSanitizer
from ..definitions_loader import DefinitionRegistry
from .crontab_loader import CrontabLoader


def _safe_compile(pattern: object, fallback: str, label: str) -> re.Pattern[str]:
    if isinstance(pattern, str) and pattern:
        try:
            return re.compile(pattern)
        except re.error as exc:
            TextSanitizer.stderr(
                f"Warning: invalid regex for '{label}' in security.json ({exc}); using default."
            )
    return re.compile(fallback)


def _load_backup_patterns() -> tuple[re.Pattern[str], re.Pattern[str]]:
    pats = DefinitionRegistry.get_security().get("parser_patterns", {})
    if not isinstance(pats, dict):
        pats = {}
    sid_re = _safe_compile(pats.get("snapshot_id_re"), r"^[A-Za-z0-9._-]{1,128}$", "snapshot_id_re")
    sha_re = _safe_compile(pats.get("sha256_re"), r"^[0-9a-fA-F]{64}$", "sha256_re")
    return sid_re, sha_re


_SNAPSHOT_ID_RE, _SHA256_RE = _load_backup_patterns()


class BackupStore:
    """Manages immutable, SHA-256 verified crontab snapshots without Git."""

    DEFAULT_KEEP: int = DefinitionRegistry.get_limit("default_backup_keep", 50)
    MAX_META_BYTES: int = DefinitionRegistry.get_limit("max_meta_bytes", 256 * 1024)
    MAX_SUFFIX_ATTEMPTS: int = DefinitionRegistry.get_limit("max_suffix_attempts", 1000)
    MAX_LIST_SNAPSHOTS: int = DefinitionRegistry.get_limit("max_list_snapshots", 2000)
    SNAPSHOT_ID_RE = _SNAPSHOT_ID_RE
    SHA256_RE = _SHA256_RE

    @staticmethod
    def default_dir() -> str:
        xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
        default_base = os.path.join(os.path.expanduser("~"), ".local", "state")
        if xdg_state:
            expanded = os.path.expanduser(xdg_state)
            base_dir = expanded if os.path.isabs(expanded) else default_base
        else:
            base_dir = default_base
        return os.path.join(base_dir, "cronlens", "backups")

    @classmethod
    def resolve_dir(cls, explicit_dir: str | None) -> str:
        if explicit_dir and explicit_dir.strip():
            return os.path.abspath(os.path.expanduser(explicit_dir.strip()))
        return os.path.abspath(cls.default_dir())

    @classmethod
    def validate_id(cls, snapshot_id: str) -> bool:
        if not snapshot_id or snapshot_id in (".", "..") or ".." in snapshot_id:
            return False
        if "/" in snapshot_id or "\\" in snapshot_id:
            return False
        return bool(cls.SNAPSHOT_ID_RE.match(snapshot_id))

    @staticmethod
    def _atomic_write_text(path: str, content: str) -> None:
        abs_path = os.path.abspath(path)
        if os.path.islink(abs_path):
            raise OSError("target path is a symlink")
        parent = os.path.dirname(abs_path)
        if parent:
            BoundedReader.ensure_private_dir(parent)
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".cronlens-bk.", suffix=".tmp", dir=parent)
            try:
                os.chmod(fd, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            if os.path.islink(abs_path):
                raise OSError("target path is a symlink")
            os.replace(tmp_path, abs_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @classmethod
    def _parse_meta(cls, meta_path: str, cron_path: str) -> BackupRecord | None:
        if os.path.islink(meta_path) or os.path.islink(cron_path):
            return None
        if not (os.path.isfile(meta_path) and os.path.isfile(cron_path)):
            return None
        try:
            raw_meta = BoundedReader.read_regular_file(
                meta_path, cls.MAX_META_BYTES, meta_path, reject_symlink=True
            )
            data = json.loads(raw_meta.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return None
            sid = str(data.get("id", "")).strip()
            if not cls.validate_id(sid):
                return None
            sha_val = str(data.get("sha256", "")).strip().lower()
            if not cls.SHA256_RE.match(sha_val):
                return None

            def _non_neg_int(val: object) -> int:
                if isinstance(val, bool):
                    raise ValueError("bool not allowed")
                return max(0, int(val))  # type: ignore[arg-type]

            return BackupRecord(
                snapshot_id=sid,
                created_at=TextSanitizer.sanitize(str(data.get("created_at", ""))),
                sha256=sha_val,
                user=TextSanitizer.sanitize(str(data.get("user", ""))),
                source=TextSanitizer.sanitize(str(data.get("source", ""))),
                job_count=_non_neg_int(data.get("job_count", 0)),
                env_count=_non_neg_int(data.get("env_count", 0)),
                size_bytes=_non_neg_int(data.get("size_bytes", 0)),
                message=TextSanitizer.sanitize(str(data.get("message", ""))),
                cron_path=cron_path,
                meta_path=meta_path,
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    @classmethod
    def list_snapshots(cls, backup_dir: str, limit: int | None = None) -> list[BackupRecord]:
        """Lists valid snapshots in backup_dir, newest first, bounded by MAX_LIST_SNAPSHOTS."""
        abs_dir = os.path.abspath(backup_dir)
        if not os.path.isdir(abs_dir) or os.path.islink(abs_dir):
            return []
        records: list[BackupRecord] = []
        try:
            names = sorted(
                (n for n in os.listdir(abs_dir) if n.endswith(".json")),
                reverse=True,
            )
        except OSError:
            return []
        cap = cls.MAX_LIST_SNAPSHOTS if limit is None else max(1, min(limit, cls.MAX_LIST_SNAPSHOTS))
        for name in names:
            if len(records) >= cap:
                break
            sid = name[:-5]
            if not cls.validate_id(sid):
                continue
            meta_path = os.path.join(abs_dir, name)
            cron_path = os.path.join(abs_dir, f"{sid}.cron")
            rec = cls._parse_meta(meta_path, cron_path)
            if rec is not None and rec.snapshot_id == sid:
                records.append(rec)
        records.sort(key=lambda r: (r.created_at, r.snapshot_id), reverse=True)
        return records

    @classmethod
    def load_snapshot(
        cls, backup_dir: str, snapshot_id: str
    ) -> tuple[BackupRecord, str]:
        """Loads a snapshot and verifies its SHA-256 checksum."""
        if not cls.validate_id(snapshot_id):
            raise ValueError(f"Invalid snapshot ID: '{snapshot_id}'")
        abs_dir = os.path.abspath(backup_dir)
        if os.path.islink(abs_dir):
            raise ValueError("Backup directory cannot be a symlink.")
        meta_path = os.path.join(abs_dir, f"{snapshot_id}.json")
        cron_path = os.path.join(abs_dir, f"{snapshot_id}.cron")
        if os.path.islink(meta_path) or os.path.islink(cron_path):
            raise ValueError(f"Snapshot '{snapshot_id}' points to a symlink.")
        rec = cls._parse_meta(meta_path, cron_path)
        if rec is None:
            raise FileNotFoundError(f"Snapshot not found or corrupted: '{snapshot_id}'")
        raw_bytes = BoundedReader.read_regular_file(
            cron_path, CrontabLoader.MAX_CRONTAB_BYTES, cron_path, reject_symlink=True
        )
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not rec.sha256 or actual_sha != rec.sha256:
            raise ValueError(
                f"Integrity check failed for '{snapshot_id}': "
                f"expected SHA-256 {rec.sha256[:12]}, got {actual_sha[:12]}."
            )
        return rec, raw_bytes.decode("utf-8", errors="replace")

    @classmethod
    def _prune(
        cls,
        backup_dir: str,
        keep: int,
        protect_ids: set[str] | None = None,
    ) -> None:
        if keep <= 0:
            return
        protected = protect_ids or set()
        records = cls.list_snapshots(backup_dir)
        for old in records[keep:]:
            if old.snapshot_id in protected:
                continue
            for path in (old.cron_path, old.meta_path):
                if path and not os.path.islink(path):
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

    @classmethod
    def create_snapshot(
        cls,
        backup_dir: str,
        raw_text: str,
        source_label: str = "crontab -l",
        message: str = "",
        keep: int = DEFAULT_KEEP,
        force: bool = False,
        system_crontab: bool = False,
        now: datetime.datetime | None = None,
        protect_ids: set[str] | None = None,
    ) -> tuple[BackupRecord, bool, str]:
        """Creates an immutable crontab snapshot (deduplicating if unchanged unless force=True)."""
        abs_dir = os.path.abspath(backup_dir)
        if os.path.islink(abs_dir):
            raise OSError("Backup directory cannot be a symlink.")
        BoundedReader.ensure_private_dir(abs_dir, tighten_existing=True)

        normalized = raw_text
        if normalized and not normalized.endswith("\n"):
            normalized += "\n"
        raw_bytes = normalized.encode("utf-8")
        sha = hashlib.sha256(raw_bytes).hexdigest()

        existing = cls.list_snapshots(abs_dir)
        if not force and existing and existing[0].sha256 == sha:
            latest = existing[0]
            return latest, False, f"Unchanged since latest backup {latest.snapshot_id}"

        ref = now if now is not None else datetime.datetime.now()
        base_id = f"{ref.strftime('%Y%m%d-%H%M%S')}-{sha[:8]}"
        sid = base_id
        excl_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            excl_flags |= os.O_NOFOLLOW
        cron_path = ""
        meta_path = ""
        for attempt in range(1, cls.MAX_SUFFIX_ATTEMPTS + 1):
            sid = base_id if attempt == 1 else f"{base_id}-{attempt}"
            cand_cron = os.path.join(abs_dir, f"{sid}.cron")
            cand_meta = os.path.join(abs_dir, f"{sid}.json")
            if os.path.exists(cand_meta):
                continue
            try:
                rfd = os.open(cand_cron, excl_flags, 0o600)
                os.close(rfd)
                cron_path = cand_cron
                meta_path = cand_meta
                break
            except FileExistsError:
                continue
        if not cron_path:
            raise OSError(
                f"Unable to allocate unique snapshot ID after {cls.MAX_SUFFIX_ATTEMPTS} attempts."
            )

        lines = BoundedReader.split_cron_lines(normalized)
        job_count = len(CronParser.parse_entries(lines, system_crontab=system_crontab))
        env_count = len(CronParser.parse_env_vars(lines))
        try:
            current_user = getpass.getuser()
        except Exception:
            current_user = os.environ.get("USER", "unknown")

        record = BackupRecord(
            snapshot_id=sid,
            created_at=ref.isoformat(timespec="seconds"),
            sha256=sha,
            user=TextSanitizer.sanitize(current_user),
            source=TextSanitizer.sanitize(source_label),
            job_count=job_count,
            env_count=env_count,
            size_bytes=len(raw_bytes),
            message=TextSanitizer.sanitize(message.strip()),
            cron_path=cron_path,
            meta_path=meta_path,
        )

        try:
            cls._atomic_write_text(cron_path, normalized)
            cls._atomic_write_text(
                meta_path, json.dumps(record.to_dict(), indent=2, ensure_ascii=False) + "\n"
            )
        except Exception:
            for orphan in (meta_path, cron_path):
                if orphan and not os.path.islink(orphan):
                    try:
                        os.unlink(orphan)
                    except OSError:
                        pass
            raise
        cls._prune(abs_dir, keep, protect_ids=protect_ids)
        return record, True, f"Backup created: {record.snapshot_id}"

    @staticmethod
    def diff_texts(
        old_text: str,
        new_text: str,
        from_label: str,
        to_label: str,
        max_lines: int = 0,
    ) -> list[str]:
        old_lines = BoundedReader.split_cron_lines(old_text)
        new_lines = BoundedReader.split_cron_lines(new_text)
        diff_iter = difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
        )
        if max_lines <= 0:
            return list(diff_iter)
        out: list[str] = []
        for line in diff_iter:
            if len(out) >= max_lines:
                out.append(f"... (diff truncated at {max_lines} lines)")
                break
            out.append(line)
        return out

    @staticmethod
    def format_list_table(records: list[BackupRecord], backup_dir: str) -> str:
        safe_dir = TextSanitizer.sanitize(backup_dir)
        if not records:
            return f"No backups found in {safe_dir}."
        lines: list[str] = [
            f"Saved crontab backups ({len(records)}) in {safe_dir}:",
            f"  {'ID':<26}  {'CREATED':<19}  {'JOBS':>4}  {'SHA-256':<12}  MESSAGE",
            f"  {'-' * 26}  {'-' * 19}  {'-' * 4}  {'-' * 12}  {'-' * 20}",
        ]
        for rec in records:
            created = TextSanitizer.sanitize(rec.created_at).replace("T", " ")[:19]
            msg = TextSanitizer.sanitize(rec.message) or "-"
            sha_short = TextSanitizer.sanitize(rec.sha256)[:12]
            lines.append(
                f"  {rec.snapshot_id:<26}  {created:<19}  {rec.job_count:>4}  "
                f"{sha_short:<12}  {msg}"
            )
        return "\n".join(lines)

    @classmethod
    def restore_snapshot(
        cls,
        backup_dir: str,
        snapshot_id: str,
        current_raw_text: str,
        keep: int = DEFAULT_KEEP,
        dry_run: bool = False,
        writer: object | None = None,
        expected_sha256: str | None = None,
    ) -> tuple[bool, str, list[str], str | None]:
        """Verifies integrity, creates a pre-restore safety backup, and restores crontab."""
        try:
            target_rec, target_text = cls.load_snapshot(backup_dir, snapshot_id)
        except (OSError, ValueError) as exc:
            return False, f"Error: {exc}", [], None

        if expected_sha256 is not None and target_rec.sha256 != expected_sha256:
            return (
                False,
                f"Restore aborted: snapshot '{snapshot_id}' SHA-256 changed since preview.",
                [],
                None,
            )

        diff_lines = cls.diff_texts(
            current_raw_text,
            target_text,
            from_label="current crontab",
            to_label=f"backup:{target_rec.snapshot_id}",
        )
        if dry_run:
            return (
                True,
                f"Dry run: verified {target_rec.snapshot_id} (SHA-256 {target_rec.sha256[:12]}); "
                f"no changes applied.",
                diff_lines,
                None,
            )

        try:
            pre_rec, _created, _pre_msg = cls.create_snapshot(
                backup_dir=backup_dir,
                raw_text=current_raw_text,
                source_label="crontab -l",
                message=f"auto pre-restore before {target_rec.snapshot_id}",
                keep=keep,
                force=False,
                protect_ids={target_rec.snapshot_id},
            )
        except OSError as exc:
            return (
                False,
                f"Restore aborted: unable to create pre-restore backup: {exc}",
                diff_lines,
                None,
            )

        apply_fn = writer if callable(writer) else CrontabLoader.write_system_crontab
        ok, write_msg = apply_fn(target_text)  # type: ignore[operator]
        if not ok:
            return (
                False,
                f"{write_msg} (pre-restore backup saved: {pre_rec.snapshot_id})",
                diff_lines,
                pre_rec.snapshot_id,
            )

        return (
            True,
            f"Restored {target_rec.snapshot_id} (SHA-256 {target_rec.sha256[:12]}); "
            f"pre-restore backup: {pre_rec.snapshot_id}",
            diff_lines,
            pre_rec.snapshot_id,
        )

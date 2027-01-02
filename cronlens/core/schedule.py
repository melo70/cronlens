# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-stdlib cron schedule evaluator (human summaries, next-run, and 24h load profile)."""

from __future__ import annotations

import calendar
import datetime

from ..definitions_loader import DefinitionRegistry


class CronSchedule:
    """Pure-stdlib cron schedule evaluator (human-readable summary, next-run, and 24h load)."""

    MACROS: dict[str, tuple[str, str, str, str, str]] = {
        "@yearly": ("0", "0", "1", "1", "*"),
        "@annually": ("0", "0", "1", "1", "*"),
        "@monthly": ("0", "0", "1", "*", "*"),
        "@weekly": ("0", "0", "*", "*", "0"),
        "@daily": ("0", "0", "*", "*", "*"),
        "@midnight": ("0", "0", "*", "*", "*"),
        "@hourly": ("0", "*", "*", "*", "*"),
    }
    MACRO_DESCRIPTIONS: dict[str, str] = {
        "@reboot": "on system boot",
        "@hourly": "every hour",
        "@daily": "daily at 00:00",
        "@midnight": "daily at 00:00",
        "@weekly": "weekly (Sun at 00:00)",
        "@monthly": "monthly (day 1 at 00:00)",
        "@yearly": "yearly (Jan 1 at 00:00)",
        "@annually": "yearly (Jan 1 at 00:00)",
    }
    MONTH_NAMES: dict[str, int] = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    MONTH_LABELS: tuple[str, ...] = (
        "",
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    )
    DOW_NAMES: dict[str, int] = {
        "sun": 0,
        "mon": 1,
        "tue": 2,
        "wed": 3,
        "thu": 4,
        "fri": 5,
        "sat": 6,
    }
    DOW_LABELS: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
    MAX_SEARCH_YEARS: int = DefinitionRegistry.get_limit("max_search_years", 8)
    MAX_FIELD_LEN: int = DefinitionRegistry.get_limit("max_field_len", 256)
    MAX_NEXT_RUN_ITERS: int = DefinitionRegistry.get_limit("max_next_run_iters", 5000)

    @staticmethod
    def _parse_int_atom(
        token: str,
        min_v: int,
        max_v: int,
        names: dict[str, int] | None = None,
    ) -> int | None:
        cleaned = token.strip().lower()
        if not cleaned:
            return None
        if names and cleaned in names:
            return names[cleaned]
        if cleaned.isascii() and cleaned.isdigit() and len(cleaned) <= 4:
            val = int(cleaned)
            if min_v <= val <= max_v:
                return val
        return None

    @classmethod
    def parse_field(
        cls,
        field: str,
        min_v: int,
        max_v: int,
        names: dict[str, int] | None = None,
        normalize_seven: bool = False,
    ) -> set[int] | None:
        """Parses a single cron field into the matching integer set, or None if invalid."""
        raw = field.strip()
        if not raw or len(raw) > cls.MAX_FIELD_LEN:
            return None
        values: set[int] = set()
        for part in raw.split(","):
            piece = part.strip()
            if not piece:
                return None
            if "/" in piece:
                slash_parts = piece.split("/")
                if len(slash_parts) != 2:
                    return None
                base, step_str = slash_parts[0].strip(), slash_parts[1].strip()
                if not (step_str.isascii() and step_str.isdigit() and len(step_str) <= 4):
                    return None
                step = int(step_str)
                if step < 1:
                    return None
            else:
                base = piece
                step = 1
                step_str = None

            if base == "*":
                start, end = min_v, max_v
            elif "-" in base:
                dash_parts = base.split("-")
                if len(dash_parts) != 2:
                    return None
                a = cls._parse_int_atom(dash_parts[0], min_v, max_v, names)
                b = cls._parse_int_atom(dash_parts[1], min_v, max_v, names)
                if a is None or b is None:
                    return None
                if (
                    normalize_seven
                    and b == 0
                    and dash_parts[1].strip().lower() == "sun"
                    and a > 0
                ):
                    b = 7
                if a > b:
                    return None
                start, end = a, b
            else:
                a = cls._parse_int_atom(base, min_v, max_v, names)
                if a is None:
                    return None
                start = a
                end = max_v if step_str is not None else a

            for val in range(start, end + 1, step):
                values.add(0 if (normalize_seven and val == 7) else val)

        return values if values else None

    @classmethod
    def _expand_fields(
        cls, minute: str, hour: str, dom: str, month: str, dow: str
    ) -> tuple[str, str, str, str, str] | None:
        m_low = minute.strip().lower()
        if m_low.startswith("@"):
            return cls.MACROS.get(m_low)
        return minute, hour, dom, month, dow

    @classmethod
    def hourly_hits(
        cls, minute: str, hour: str, dom: str, month: str, dow: str
    ) -> dict[int, int]:
        """Returns {hour (0..23): run_count_in_hour} for a job."""
        expanded = cls._expand_fields(minute, hour, dom, month, dow)
        if expanded is None:
            return {}
        f_min, f_hour, _f_dom, _f_mon, _f_dow = expanded
        minutes = cls.parse_field(f_min, 0, 59)
        hours = cls.parse_field(f_hour, 0, 23)
        if not (minutes and hours):
            return {}
        per_hour = len(minutes)
        return {h: per_hour for h in hours}

    @classmethod
    def hourly_active_hours(
        cls, minute: str, hour: str, dom: str, month: str, dow: str
    ) -> set[int]:
        """Returns the set of distinct hours (0..23) in which the job can trigger."""
        return set(cls.hourly_hits(minute, hour, dom, month, dow).keys())

    @staticmethod
    def format_relative_short(seconds: int) -> str:
        """Compact relative countdown for dashboard queues (e.g. '<1m', '2m', '1h07', '2d03h')."""
        sec = max(0, seconds)
        if sec < 60:
            return "<1m"
        total_mins = sec // 60
        days, rem_mins = divmod(total_mins, 1440)
        hrs, mins = divmod(rem_mins, 60)
        if days > 0:
            return f"{days}d{hrs:02d}h" if hrs else f"{days}d"
        if hrs > 0:
            return f"{hrs}h{mins:02d}" if mins else f"{hrs}h"
        return f"{mins}m"

    @classmethod
    def next_run(
        cls,
        minute: str,
        hour: str,
        dom: str,
        month: str,
        dow: str,
        now: datetime.datetime | None = None,
    ) -> datetime.datetime | None:
        """Computes the next scheduled execution strictly after `now`, or None."""
        expanded = cls._expand_fields(minute, hour, dom, month, dow)
        if expanded is None:
            return None
        f_min, f_hour, f_dom, f_mon, f_dow = expanded

        minutes = cls.parse_field(f_min, 0, 59)
        hours = cls.parse_field(f_hour, 0, 23)
        doms = cls.parse_field(f_dom, 1, 31)
        months = cls.parse_field(f_mon, 1, 12, names=cls.MONTH_NAMES)
        dows = cls.parse_field(f_dow, 0, 7, names=cls.DOW_NAMES, normalize_seven=True)
        if not (minutes and hours and doms and months and dows):
            return None

        sorted_mins = sorted(minutes)
        sorted_hours = sorted(hours)
        sorted_months = sorted(months)
        dom_wild = f_dom.strip() == "*"
        dow_wild = f_dow.strip() == "*"

        ref = now if now is not None else datetime.datetime.now()
        try:
            candidate = ref.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
        except OverflowError:
            return None
        max_year = min(9999, candidate.year + cls.MAX_SEARCH_YEARS)

        iters = 0
        while candidate.year <= max_year and iters < cls.MAX_NEXT_RUN_ITERS:
            iters += 1
            if candidate.month not in months:
                next_months = [m for m in sorted_months if m > candidate.month]
                if next_months:
                    candidate = candidate.replace(
                        month=next_months[0], day=1, hour=0, minute=0
                    )
                else:
                    if candidate.year >= max_year:
                        return None
                    candidate = candidate.replace(
                        year=candidate.year + 1,
                        month=sorted_months[0],
                        day=1,
                        hour=0,
                        minute=0,
                    )
                continue

            cron_dow = (candidate.weekday() + 1) % 7
            if dom_wild and dow_wild:
                day_matches = True
            elif dom_wild:
                day_matches = cron_dow in dows
            elif dow_wild:
                day_matches = candidate.day in doms
            else:
                day_matches = (candidate.day in doms) or (cron_dow in dows)

            if not day_matches:
                days_in_month = calendar.monthrange(candidate.year, candidate.month)[1]
                if candidate.day < days_in_month:
                    candidate = candidate.replace(
                        day=candidate.day + 1, hour=0, minute=0
                    )
                else:
                    candidate = (
                        candidate.replace(day=1, hour=0, minute=0)
                        + datetime.timedelta(days=days_in_month)
                    )
                continue

            if candidate.hour not in hours:
                next_hours = [h for h in sorted_hours if h > candidate.hour]
                if next_hours:
                    candidate = candidate.replace(hour=next_hours[0], minute=sorted_mins[0])
                else:
                    candidate = candidate.replace(hour=0, minute=0) + datetime.timedelta(days=1)
                continue

            if candidate.minute not in minutes:
                next_mins = [m for m in sorted_mins if m > candidate.minute]
                if next_mins:
                    candidate = candidate.replace(minute=next_mins[0])
                else:
                    candidate = candidate.replace(minute=0) + datetime.timedelta(hours=1)
                continue

            return candidate

        return None

    @classmethod
    def format_next_run(
        cls,
        minute: str,
        hour: str,
        dom: str,
        month: str,
        dow: str,
        now: datetime.datetime | None = None,
    ) -> str:
        """Formats the next run timestamp with a human-friendly relative countdown."""
        if minute.strip().lower() == "@reboot":
            return "on system boot"
        ref = now if now is not None else datetime.datetime.now()
        nxt = cls.next_run(minute, hour, dom, month, dow, now=ref)
        if nxt is None:
            return "-"
        seconds = max(0, int((nxt - ref).total_seconds()))
        if seconds < 60:
            rel = "in <1m"
        else:
            total_mins = seconds // 60
            days, rem_mins = divmod(total_mins, 1440)
            hrs, mins = divmod(rem_mins, 60)
            if days > 0:
                rel = f"in {days}d {hrs}h" if hrs else f"in {days}d"
            elif hrs > 0:
                rel = f"in {hrs}h {mins}m" if mins else f"in {hrs}h"
            else:
                rel = f"in {mins}m"
        return f"{nxt.strftime('%Y-%m-%d %H:%M')}  ({rel})"

    @classmethod
    def _format_dow_label(cls, dow: str) -> str:
        raw = dow.strip()
        parts_out: list[str] = []
        for item in raw.split(","):
            seg = item.strip()
            if "-" in seg and "/" not in seg:
                ends = seg.split("-", 1)
                a = cls._parse_int_atom(ends[0], 0, 7, cls.DOW_NAMES)
                b = cls._parse_int_atom(ends[1], 0, 7, cls.DOW_NAMES)
                if a is not None and b is not None:
                    la = cls.DOW_LABELS[0 if a == 7 else a]
                    lb = cls.DOW_LABELS[0 if b == 7 else b]
                    parts_out.append(f"{la}-{lb}")
                    continue
            single = cls._parse_int_atom(seg, 0, 7, cls.DOW_NAMES)
            if single is not None:
                parts_out.append(cls.DOW_LABELS[0 if single == 7 else single])
            else:
                parts_out.append(seg)
        return ",".join(parts_out)

    @classmethod
    def _format_month_label(cls, month: str) -> str:
        raw = month.strip()
        parts_out: list[str] = []
        for item in raw.split(","):
            seg = item.strip()
            if "-" in seg and "/" not in seg:
                ends = seg.split("-", 1)
                a = cls._parse_int_atom(ends[0], 1, 12, cls.MONTH_NAMES)
                b = cls._parse_int_atom(ends[1], 1, 12, cls.MONTH_NAMES)
                if a is not None and b is not None:
                    parts_out.append(f"{cls.MONTH_LABELS[a]}-{cls.MONTH_LABELS[b]}")
                    continue
            single = cls._parse_int_atom(seg, 1, 12, cls.MONTH_NAMES)
            if single is not None:
                parts_out.append(cls.MONTH_LABELS[single])
            else:
                parts_out.append(seg)
        return ",".join(parts_out)

    @classmethod
    def describe(cls, minute: str, hour: str, dom: str, month: str, dow: str) -> str:
        """Returns a concise human-readable description of a cron schedule."""
        f_min = minute.strip()
        f_hour = hour.strip()
        f_dom = dom.strip()
        f_mon = month.strip()
        f_dow = dow.strip()

        if f_min.startswith("@"):
            return cls.MACRO_DESCRIPTIONS.get(f_min.lower(), f_min)

        all_days = (f_dom, f_mon, f_dow) == ("*", "*", "*")
        if all_days:
            if f_min == "*" and f_hour == "*":
                return "every minute"
            if f_min.startswith("*/") and f_hour == "*":
                step = cls._parse_int_atom(f_min[2:], 1, 59)
                if step == 1:
                    return "every minute"
                if step is not None:
                    return f"every {step}m"
            if f_hour.startswith("*/") and cls._parse_int_atom(f_min, 0, 59) == 0:
                step = cls._parse_int_atom(f_hour[2:], 1, 23)
                if step == 1:
                    return "every hour"
                if step is not None:
                    return f"every {step}h"
            m_val = cls._parse_int_atom(f_min, 0, 59)
            if m_val is not None and f_hour == "*":
                return f"hourly at :{m_val:02d}"

        m_num = cls._parse_int_atom(f_min, 0, 59)
        h_num = cls._parse_int_atom(f_hour, 0, 23)
        if m_num is not None and h_num is not None:
            time_part = f"at {h_num:02d}:{m_num:02d}"
        elif m_num is not None and "," in f_hour and "/" not in f_hour and "-" not in f_hour:
            h_atoms = [cls._parse_int_atom(p, 0, 23) for p in f_hour.split(",")]
            if all(h is not None for h in h_atoms):
                times = ", ".join(f"{h:02d}:{m_num:02d}" for h in h_atoms if h is not None)
                time_part = f"at {times}"
            else:
                time_part = f"min {f_min}, hour {f_hour}"
        elif m_num is not None and "-" in f_hour and "/" not in f_hour and "," not in f_hour:
            ends = f_hour.split("-", 1)
            ha = cls._parse_int_atom(ends[0], 0, 23)
            hb = cls._parse_int_atom(ends[1], 0, 23)
            if ha is not None and hb is not None:
                time_part = f"{ha:02d}:00-{hb:02d}:00 at :{m_num:02d}"
            else:
                time_part = f"min {f_min}, hour {f_hour}"
        elif f_min.startswith("*/") and f_hour == "*":
            step = cls._parse_int_atom(f_min[2:], 1, 59)
            time_part = f"every {step}m" if step else f"min {f_min}"
        elif m_num is not None and f_hour == "*":
            time_part = f"hourly at :{m_num:02d}"
        else:
            time_part = f"min {f_min}, hour {f_hour}"

        if all_days:
            return f"daily {time_part}" if time_part.startswith("at ") else time_part

        day_parts: list[str] = []
        if f_dom != "*" and f_mon == "*" and f_dow == "*":
            day_parts.append(f"monthly (day {f_dom})")
        else:
            if f_dom != "*":
                day_parts.append(f"day {f_dom}")
            if f_mon != "*":
                day_parts.append(f"of {cls._format_month_label(f_mon)}")
            if f_dow != "*":
                day_parts.append(cls._format_dow_label(f_dow))

        day_clause = " ".join(day_parts)
        return (
            f"{day_clause} {time_part}"
            if time_part.startswith("at ")
            else f"{day_clause}, {time_part}"
        )

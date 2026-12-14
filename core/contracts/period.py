"""Period notation shared by correction records and read models."""
import calendar
from datetime import date, timedelta
import re
from core.contracts.errors import CorrectionError, PeriodError


MONTH = re.compile(r'(?!0000)[0-9]{4}-(?:0[1-9]|1[0-2])')


def correction_month(value):
    if not isinstance(value, str) or not MONTH.fullmatch(value):
        raise CorrectionError('请选择有效的月份', 'month')
    return value


def month_window(month):
    y, m = int(month[:4]), int(month[5:7])
    start = date(y, m, 1)
    end = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return start, end


def month_last_day(month):
    return month_window(month)[1] - timedelta(days=1)


def month_seq(first, last):
    """yield "YYYY-MM" 从 first 到 last（含）"""
    y, m = int(first[:4]), int(first[5:7])
    while f"{y:04d}-{m:02d}" <= last:
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)



MONTH_KEY_RE = re.compile(r"[0-9]{4}-[0-9]{2}")


def calendar_at(month, as_of):
    """Classify a month using the caller's explicit accounting date."""
    if not isinstance(month, str) or not MONTH.fullmatch(month):
        raise PeriodError("请选择有效的月份。", code="invalid", status=400)
    today = date.fromisoformat(str(as_of))
    year, number = map(int, month.split("-"))
    end = date(year, number, calendar.monthrange(year, number)[1])
    earliest = f"{year+1:04d}-01-01" if number == 12 else f"{year:04d}-{number+1:02d}-01"
    current = today.isoformat()[:7]
    phase = "future" if month > current else "ended" if month < current else "in_progress"
    return dict(today=today.isoformat(), as_of=None if phase == "future" else min(today, end).isoformat(),
                phase=phase, earliest_close_on=earliest)

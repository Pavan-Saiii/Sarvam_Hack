from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc

try:
    IST: tzinfo = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    # Fallback for Windows environments without the tzdata package installed.
    # India Standard Time does not observe daylight saving time (fixed UTC+05:30).
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def _require_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Datetime must be timezone-aware")
    return dt


def now_utc() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def to_utc(dt: datetime) -> datetime:
    """Convert a timezone-aware datetime to UTC."""
    return _require_aware(dt).astimezone(UTC)


def to_ist(dt: datetime) -> datetime:
    """Convert a timezone-aware datetime to Asia/Kolkata (IST)."""
    return _require_aware(dt).astimezone(IST)


def ist_day_bounds(
    target_date: date | datetime | None = None,
) -> tuple[datetime, datetime]:
    """Return half-open [start_utc, end_utc) bounds for an IST calendar day."""
    if target_date is None:
        ist_date = to_ist(now_utc()).date()
    elif isinstance(target_date, datetime):
        ist_date = to_ist(target_date).date()
    else:
        ist_date = target_date

    start_ist = datetime(
        ist_date.year, ist_date.month, ist_date.day, 0, 0, 0, tzinfo=IST
    )
    end_ist = start_ist + timedelta(days=1)
    return start_ist.astimezone(UTC), end_ist.astimezone(UTC)


def ist_month_bounds(
    year: int | None = None,
    month: int | None = None,
) -> tuple[datetime, datetime]:
    """Return half-open [start_utc, end_utc) bounds for an IST calendar month."""
    if year is None or month is None:
        current_ist = to_ist(now_utc())
        year = current_ist.year if year is None else year
        month = current_ist.month if month is None else month

    if not 1 <= month <= 12:
        raise ValueError(f"month must be between 1 and 12, got {month}")

    start_ist = datetime(year, month, 1, 0, 0, 0, tzinfo=IST)
    if month == 12:
        end_ist = datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=IST)
    else:
        end_ist = datetime(year, month + 1, 1, 0, 0, 0, tzinfo=IST)

    return start_ist.astimezone(UTC), end_ist.astimezone(UTC)

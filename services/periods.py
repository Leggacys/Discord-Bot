import os
from collections.abc import Iterator
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

LOCAL_TZ = ZoneInfo(
    os.getenv("BOT_TIMEZONE") or "Europe/Bucharest"
)


def local_time(day, hour: int) -> datetime:
    return datetime.combine(
        day,
        time(hour),
        LOCAL_TZ,
    ).astimezone(timezone.utc)


def get_period(
    period: str,
    now: datetime,
) -> tuple[datetime, datetime, str]:
    """
    Return the UTC start, UTC end and title of a local-time period.

    Bounds are UTC because subtracting two datetimes in the same local
    timezone ignores daylight saving changes.
    """
    today = now.astimezone(LOCAL_TZ).date()

    if period == "today":
        first = today
        last = first + timedelta(days=1)
        title = "Today"

    elif period == "week":
        first = today - timedelta(days=today.weekday())
        last = first + timedelta(days=7)
        title = "This Week"

    else:
        first = today.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1)
        title = "This Month"

    return local_time(first, 0), local_time(last, 0), title


def split_by_local_hour(
    start: datetime,
    end: datetime,
) -> Iterator[tuple[datetime, float]]:
    """Yield (local time, seconds) chunks that never cross a local hour."""
    current = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)

    while current < end:
        local = current.astimezone(LOCAL_TZ)

        next_hour = current + timedelta(hours=1) - timedelta(
            minutes=local.minute,
            seconds=local.second,
            microseconds=local.microsecond,
        )

        chunk_end = min(next_hour, end)

        yield local, (chunk_end - current).total_seconds()

        current = chunk_end

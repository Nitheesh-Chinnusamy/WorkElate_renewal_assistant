"""Time handling. Every comparison uses timezone-aware datetimes; output is India time."""
from datetime import datetime, timedelta, timezone


IST = timezone(timedelta(hours=5, minutes=30))


def parse_time(value):
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise ValueError('time has no offset: ' + value)
    return moment


def fmt(moment):
    return moment.astimezone(IST).isoformat(timespec='minutes')


def hhmm(stamp):
    """'2026-12-14T16:12+05:30' -> '16:12' for people to read."""
    return stamp[11:16] if stamp else '-'

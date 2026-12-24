"""Recognise usage limits in Claude Code output.

Shapes seen with Claude Code 2.1.354 and in its documentation:
- stream-json: {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": <unix>}}
- stream-json: {"type": "result", "is_error": true, "api_error_status": 429}, subtype still "success"
- transcript: {"isApiErrorMessage": true, "error": "rate_limit", "quotaLimits": {"resetsAt": <unix>}}
- text: "You've hit your session limit · resets 3:45pm", "... resets Dec 9 at 9am (Europe/Berlin)"
"""

import datetime
import json
import re

import ceo_core as core

MAX_WAIT = 8 * 86400  # the longest known window is seven days
TEXT = re.compile(r"hit your .{0,40}limit|usage limit reached", re.I)
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
RESET = re.compile(r"resets\s+(?:(?P<day>mon|tue|wed|thu|fri|sat|sun)[a-z]*\s+)?"
                   r"(?:(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?P<date>\d{1,2})"
                   r"(?:,?\s+at)?\s+)?(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>am|pm)"
                   r"(?:\s*\((?P<zone>[A-Za-z_]+(?:/[A-Za-z_+\-0-9]+)*)\))?", re.I)


def _lines(text):
    for line in text.splitlines():
        if line.startswith("{"):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                yield value


def _reset(info):
    value = info.get("resetsAt") if isinstance(info, dict) else None
    return value if isinstance(value, (int, float)) and value > 0 else None


def from_transcript(text):
    """Reset time of the newest limit error in transcript lines."""
    found = None
    for entry in _lines(text):
        if entry.get("isApiErrorMessage") and entry.get("error") == "rate_limit":
            found = _reset(entry.get("quotaLimits"))
    return found


def from_text(text, now=None):
    """Reset time from the message a person would read. None if it is not understood."""
    match = RESET.search(text)
    if not match:
        return None
    zone = None
    if match.group("zone"):
        try:
            import zoneinfo
            zone = zoneinfo.ZoneInfo(match.group("zone"))
        except (ImportError, ValueError, OSError, KeyError):
            return None
    current = datetime.datetime.fromtimestamp(core.now() if now is None else now, zone)
    hour = int(match.group("hour")) % 12 + (12 if match.group("half").lower() == "pm" else 0)
    try:
        when = current.replace(hour=hour, minute=int(match.group("minute") or 0), second=0, microsecond=0)
        if match.group("month"):
            when = when.replace(month=MONTHS.index(match.group("month").lower()) + 1, day=int(match.group("date")))
            if when < current - datetime.timedelta(days=30):
                when = when.replace(year=when.year + 1)
        elif match.group("day"):
            when += datetime.timedelta(days=(DAYS.index(match.group("day").lower()) - when.weekday()) % 7)
            if when <= current:
                when += datetime.timedelta(days=7)
        elif when <= current:
            when += datetime.timedelta(days=1)
    except ValueError:
        return None
    return when.timestamp()


def until(reset, config):
    """When to try again. Without a usable reset time: after the configured pause."""
    current = core.now()
    if reset and current - 3600 < reset < current + MAX_WAIT:
        return max(reset, current) + 60
    return current + config["watch"]["limit_retry_seconds"]


def from_stream(text):
    """Judge one finished `claude -p` run. Returns (limited, reset time or None)."""
    reset, hinted, result = None, False, None
    for entry in _lines(text):
        kind = entry.get("type")
        if kind == "rate_limit_event":
            info = entry.get("rate_limit_info") or {}
            if info.get("status") == "rejected":
                hinted, reset = True, _reset(info) or reset
        elif kind == "assistant":
            hinted = hinted or entry.get("error") in ("rate_limit", "billing_error")
        elif kind == "result":
            result = entry
    if result is not None:
        if not result.get("is_error"):
            return False, None
        words = str(result.get("result") or "")
        hinted = hinted or result.get("api_error_status") == 429 or bool(TEXT.search(words))
        reset = reset or from_text(words)
    return hinted, reset if hinted else None

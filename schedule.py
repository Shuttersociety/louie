"""Your schedule, read live from a Google Sheet (via its share link).

Two tabs are used (names in config.py):
- SCHEDULE_PROPERTY_TAB: bookings; the Photographer column says who is assigned.
- SCHEDULE_MARKETING_TAB: your own other shoots.
Results are cached for a couple of minutes so repeated questions are instant."""
import csv
import datetime as dt
import io
import logging
import re
import time
import urllib.parse
import urllib.request

import config

log = logging.getLogger("louie.schedule")

_cache: dict[str, tuple[float, list[list[str]]]] = {}


def _fetch(sheet_name: str) -> list[list[str]]:
    hit = _cache.get(sheet_name)
    if hit and time.time() - hit[0] < config.SCHEDULE_CACHE_S:
        return hit[1]
    url = (f"https://docs.google.com/spreadsheets/d/{config.SCHEDULE_SHEET_ID}/gviz/tq?tqx=out:csv&sheet="
           + urllib.parse.quote(sheet_name))
    with urllib.request.urlopen(url, timeout=15) as r:
        rows = list(csv.reader(io.StringIO(r.read().decode("utf-8"))))
    _cache[sheet_name] = (time.time(), rows)
    return rows


def _time_key(t: str) -> str:
    """'9:00', '13:30', '10:00 AM', '12:00 PM' -> '09:00', '13:30', '10:00', '12:00' for sorting."""
    m = re.match(r"\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", t or "")
    if not m:
        return "99:99"
    h, mnt, ampm = int(m[1]), m[2], (m[3] or "").upper()
    if ampm == "PM" and h < 12:
        h += 12
    if ampm == "AM" and h == 12:
        h = 0
    return f"{h:02d}:{mnt}"


def _clean(s: str) -> str:
    return re.sub(r"\s*,\s*", ", ", " ".join((s or "").split())).strip(", ")


def get_schedule(start: dt.date, days: int) -> str:
    if not config.SCHEDULE_SHEET_ID:
        return "No schedule is set up yet (SCHEDULE_SHEET_ID in config_local.py)."
    end = start + dt.timedelta(days=max(1, days) - 1)
    me = config.SCHEDULE_PERSON.lower()
    items = []

    rows = _fetch(config.SCHEDULE_PROPERTY_TAB)
    head = {name.strip(): i for i, name in enumerate(rows[0])}
    col = lambda r, name: r[head[name]].strip() if name in head and head[name] < len(r) else ""
    for r in rows[1:]:
        try:
            day = dt.date.fromisoformat(col(r, "Date")[:10])
        except ValueError:
            continue
        if not (start <= day <= end):
            continue
        who = col(r, "Photographer")
        if who and who.lower() != me:
            continue  # someone else's shoot
        bits = [f"{_clean(col(r, 'Category')) or 'Property'} shoot at {_clean(col(r, 'Location'))}"]
        if col(r, "Unit No"):
            bits.append(f"unit {col(r, 'Unit No')}")
        if col(r, "No. of Beds"):
            bits.append(f"{col(r, 'No. of Beds')} bed")
        if col(r, "Agent Name"):
            bits.append(f"agent {_clean(col(r, 'Agent Name'))}")
        if col(r, "Is Requiring Reels").lower() == "yes":
            bits.append("needs reels")
        if not who:
            bits.append("NOT ASSIGNED to anyone yet")
        if col(r, "Status"):
            bits.append(f"status {col(r, 'Status')}")
        items.append((day, _time_key(col(r, "Slot")), col(r, "Slot"), "; ".join(bits)))

    rows = _fetch(config.SCHEDULE_MARKETING_TAB)
    for r in rows[1:]:
        if len(r) < 4:
            continue
        try:
            day = dt.date.fromisoformat(r[1].strip()[:10])
        except ValueError:
            continue
        if start <= day <= end:
            status = f"; status {r[4].strip()}" if len(r) > 4 and r[4].strip() else ""
            items.append((day, _time_key(r[2]), r[2].strip(), f"{_clean(r[3])}{status}"))

    when = start.strftime("%A %d %B %Y") if days <= 1 else f"{start:%a %d %b} to {end:%a %d %b %Y}"
    if not items:
        return f"Nothing on the schedule sheet for you from {when}."
    items.sort()
    lines = [f"Schedule for {config.SCHEDULE_PERSON}, {when} (from the schedule sheet):"]
    for day, _, slot, text in items:
        lines.append(f"- {day:%a %d %b} {slot or 'no time set'}: {text}")
    return "\n".join(lines)

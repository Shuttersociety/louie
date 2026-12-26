"""The side panels of the full-screen view: weather (open-meteo.com, free, no account) and your next shoots."""
import datetime as dt
import json
import logging
import re
import threading
import time
import urllib.request

import config

log = logging.getLogger("louie.core")

SKY = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog", 95: "Thunderstorm",
       96: "Thunderstorm", 99: "Thunderstorm"}
_lock = threading.Lock()
_weather: tuple[float, dict | None] = (0.0, None)


def _sky(code: int) -> str:
    return SKY.get(code) or ("Drizzle" if code < 60 else "Rain" if code < 70 else "Snow" if code < 80 else "Showers")


def weather() -> dict | None:
    global _weather
    with _lock:
        if time.time() - _weather[0] < 900:
            return _weather[1]
        got = None
        try:
            url = (f"https://api.open-meteo.com/v1/forecast?latitude={config.CORE_LAT}&longitude={config.CORE_LON}"
                   "&current=temperature_2m,weather_code")
            with urllib.request.urlopen(url, timeout=8) as r:
                c = json.load(r)["current"]
            got = {"temp": round(c["temperature_2m"]), "sky": _sky(int(c["weather_code"])), "place": config.CORE_PLACE}
        except Exception as e:
            log.info("weather unavailable: %s", e)
        _weather = (time.time() if got else time.time() - 840, got)     # after a failure, try again in a minute
        return got


def shoots() -> list[dict] | None:
    """Your next few shoots this week, or None if the sheet can't be read."""
    import schedule
    if not config.SCHEDULE_SHEET_ID:
        return []
    try:
        text = schedule.get_schedule(dt.date.today(), 7)
    except Exception as e:
        log.info("shoots unavailable: %s", e)
        return None
    out = []
    for line in text.splitlines():
        m = re.match(r"- (\w{3} \d\d \w{3}) (no time set|[\d:]+(?:\s*[AaPp][Mm])?.*?): (.+)", line)
        if m:
            out.append({"day": m[1], "time": "" if m[2] == "no time set" else m[2], "what": m[3].split(";")[0],
                        "open": "NOT ASSIGNED" in m[3]})
    return out[:5]


def info() -> dict:
    return {"weather": weather(), "shoots": shoots()}

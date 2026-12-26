"""Futuristic sounds while the system check lists its results: a power-up, one climbing blip per line,
a low double tone when something needs attention, and a chime at the end. The files are in sounds/."""
import logging
import subprocess
from pathlib import Path
from typing import Callable

import config

log = logging.getLogger("louie.sounds")
FOLDER = Path(__file__).with_name("sounds")


def play(name: str):
    if not getattr(config, "CHECK_SOUNDS", True):
        return
    f = FOLDER / f"{name}.wav"
    if not f.exists():
        log.info("no sound file %s", f.name)
        return
    try:
        subprocess.Popen(["afplay", "-v", str(getattr(config, "CHECK_SOUNDS_VOLUME", 0.5)), str(f)])
    except OSError as e:
        log.warning("couldn't play %s: %s", f.name, e)


def with_sounds(update: Callable[[dict], None]) -> Callable[[dict], None]:
    """Wraps the function that draws the checklist, so each new result is also heard."""
    done: set[int] = set()
    play("start")

    def go(board: dict):
        update(board)
        for i, item in enumerate(board["items"]):
            if i in done or item["status"] not in ("pass", "warn", "fail"):
                continue
            done.add(i)
            play(f"pass{min(i, 14):02d}" if item["status"] == "pass" else item["status"])
        if not board["running"]:
            play("done" if board["passed"] == board["total"] else "done_warn")
    return go

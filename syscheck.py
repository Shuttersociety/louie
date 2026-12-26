"""Louie's system check: 15 real tests of the things he depends on. Say "Louie, system check".

It never needs Claude to run, so it still works (and tells you) when Claude is the part that's down.
Every test is read-only and free: no messages sent, nothing changed, no AI tokens used.
Each test returns (status, note) where status is "pass", "warn" (works, but look at it) or "fail".
A test can add a third thing: details for the cards on the left of the full-screen view."""
import datetime as dt
import json
import logging
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Callable

import config

log = logging.getLogger("louie.check")

PASS, WARN, FAIL = "pass", "warn", "fail"
TIMEOUT_S = 15        # a test that takes longer counts as failed
MIN_GAP_S = 0.28      # results appear one by one, at least this far apart

_PHRASE = re.compile(
    r"\b(systems?|full|self)[\s-]+(check|checkup|check-up|diagnostics?|status)\b|\brun\s+(a\s+|the\s+)?diagnostics?\b", re.I)


def wants_check(text: str) -> bool:
    """True for a short request like "run a system check" (not a long sentence that happens to mention one)."""
    return len(text.split()) <= 9 and bool(_PHRASE.search(text)) and not re.search(r"\b(don't|do not|stop|cancel)\b", text, re.I)


# ---------- the tests (app = the running LouieApp) ----------

def claude_signin(app):
    import anthropic
    try:
        app.brain.client.with_options(timeout=10, max_retries=1).models.retrieve(config.MODEL)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return FAIL, "sign-in rejected"
    except anthropic.NotFoundError:
        return FAIL, f"{config.MODEL} not available"
    except anthropic.APIConnectionError:
        return FAIL, "can't reach Claude"
    except TypeError:
        return FAIL, "not signed in"
    return PASS, "signed in"


def voice_out(app):
    """The locked voice. For ElevenLabs, whether it really speaks: a valid key can still be out of credits."""
    import voice
    chosen = voice.chosen_voice()
    if chosen.startswith("ai:"):
        return (FAIL, app.speaker.problem) if app.speaker.problem else (PASS, f"{chosen[3:]}, offline"[:26])
    if chosen != voice.ELEVENLABS:
        return PASS, f"{chosen}, free"[:26]
    began = time.time()                                  # Louie says "System check" right now: see how that goes
    while app.speaker.last_try < began - 8 and not app.speaker.problem and time.time() < began + 4:
        time.sleep(0.1)
    if app.speaker.problem:
        return FAIL, app.speaker.problem
    return elevenlabs(app)


def elevenlabs(app):
    f = getattr(config, "ELEVENLABS_KEY_FILE", None)
    if not getattr(config, "ELEVENLABS_VOICE_ID", ""):
        return PASS, "using the Mac voice"
    if not f or not f.exists():
        return WARN, "no key, using the Mac voice"
    req = urllib.request.Request("https://api.elevenlabs.io/v1/user/subscription",
                                 headers={"xi-api-key": f.read_text().strip()})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            s = json.load(r)
    except urllib.error.HTTPError as e:
        if b"missing_permissions" in e.read():      # a real key that may speak but not read the balance
            return PASS, "key valid"
        return FAIL, "key rejected" if e.code in (401, 403) else f"error {e.code}"
    left = int(s.get("character_limit", 0)) - int(s.get("character_count", 0))
    return (WARN if left < 2000 else PASS), f"{max(0, left):,} credits left"


def microphone(app):
    age = time.time() - app.last_audio
    try:
        waiting = app.mic.stream.read_available > 0     # audio piling up while Louie is busy = mic is alive
    except Exception:
        waiting = False
    if getattr(app.mic, "silent", False):
        return FAIL, "silent (lid closed?)"
    if waiting or age < 3:
        return PASS, (getattr(app.mic, "name", "") or "hearing you")[:26]
    return FAIL, "no sound coming in"


def hearing(app):
    for m in (config.WHISPER_MODEL, config.WAKE_WHISPER_MODEL):
        if not m.exists() or m.stat().st_size < 10_000_000:
            return FAIL, f"{m.name} missing"
    subprocess.run([str(config.WHISPER_CLI), "--help"], capture_output=True, timeout=10)   # does it start?
    return PASS, "Whisper ready"


def voice_identity(app):
    if app.voiceid is None:
        return FAIL, "not available"
    if not app.voiceid.enrolled:
        return WARN, "voice not learned yet"
    return PASS, "your voice only" if app.voice_only else "learned, but switched off"


def processor(app):
    import core_stats
    now = core_stats.stats()
    return (PASS if now["cpu"] < 90 else WARN), f"{now['cpu']}% busy", {"mac": now}


def mail(app):
    import mail_tools
    try:
        got = mail_tools.received_today()
    except mail_tools.MailError as e:
        return FAIL, "permission needed" if "not allowed" in str(e) else "Mail isn't answering"
    if got is None:
        return PASS, "Mail is closed", {"mail": {"closed": True, "latest": []}}
    return PASS, f"{got['today']}{'+' if got['more'] else ''} today, {got['unread']} unread", {"mail": got}


def shoot_sheet(app):
    import core_info
    import schedule
    if not config.SCHEDULE_SHEET_ID:
        return PASS, "not set up"
    schedule._cache.clear()                             # a real read, not the saved copy
    try:
        week = schedule.get_schedule(dt.date.today(), 7)
        today = schedule.get_schedule(dt.date.today(), 1).count("\n- ")
    except (OSError, IndexError):
        return FAIL, "can't open the sheet"
    except KeyError:
        return FAIL, "columns have changed"
    n = week.count("\n- ")
    return PASS, "none this week" if not n else f"{n} this week, {today or 'none'} today", {"shoots": {"week": n, "today": today, "next": core_info.shoots()}}


def ai_agents(app):
    """Whether each AI agent's file is really there for Claude Code to use."""
    import core_dock
    places = [config.MEDIA_ROOT / ".claude" / "agents", config.HOME / ".claude" / "agents"]
    found = {f.stem for d in places if d.is_dir() for f in d.rglob("*.md")}
    plugins = config.HOME / ".claude" / "plugins"
    if plugins.is_dir():
        found |= {f.stem for f in plugins.rglob("agents/*.md")}
    team = [{"key": a[0], "name": a[1], "ready": a[0] in found} for a in core_dock.AGENTS]
    ready = sum(a["ready"] for a in team)
    if not ready:
        return PASS, "none installed"
    return (PASS, f"{ready} ready", {"agents": team}) if ready == len(team) else (WARN, f"{ready} of {len(team)} found", {"agents": team})


def iphone_link(app):
    if not config.REMOTE_ENABLED:
        return PASS, "switched off"
    import remote
    ip = remote.tailscale_ip()
    if not ip:
        return FAIL, "Tailscale is off"
    try:
        socket.create_connection((ip, config.REMOTE_PORT), timeout=4).close()
    except OSError:
        return FAIL, "not listening"
    return PASS, "ready for Siri"


def drive(app):
    root = config.MEDIA_ROOT
    if not root.is_dir():
        return FAIL, "folder not found"
    missing = [f for f in ("raw", "reference", "completed") if not (root / f).is_dir()]
    if missing:
        return WARN, f"no {missing[0]} folder"
    return PASS, f"{shutil.disk_usage(root).free / 1e9:,.0f} GB free"


def media_tools(app):
    tools = {"ffmpeg": config.FFMPEG, "ffprobe": config.FFPROBE, "auto-editor": config.AUTO_EDITOR,
             "rembg": config.REMBG, "Upscayl": config.UPSCAYL_BIN}
    missing = [n for n, p in tools.items() if not config.Path(p).exists()]
    if missing:
        return FAIL, f"{missing[0]} missing" if len(missing) == 1 else f"{len(missing)} missing: {missing[0]}, …"
    if subprocess.run([config.FFMPEG, "-version"], capture_output=True, timeout=10).returncode:
        return FAIL, "ffmpeg won't start"
    return PASS, f"{len(tools)} tools ready"


def claude_code(app):
    exe = config.CLAUDE_CODE_BIN
    if not exe.exists():
        return FAIL, "not installed"
    r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=12)
    if r.returncode:
        return FAIL, "won't start"
    try:
        s = subprocess.run([str(exe), "auth", "status"], capture_output=True, text=True, timeout=12)
        if json.loads(s.stdout).get("loggedIn") is False:
            return FAIL, "signed out"
    except Exception:
        pass                                            # this version can't say; it does start
    version = (r.stdout.split() or ["?"])[0]
    return PASS, f"version {version}"


def mac_storage(app):
    free = shutil.disk_usage(config.HOME).free / 1e9
    return (PASS if free > 20 else WARN if free > 5 else FAIL), f"{free:,.0f} GB free"


def recent_errors(app):
    """Errors in Louie's log since he started, or since the last check."""
    try:
        size = config.LOG_FILE.stat().st_size
        start = app.log_mark if app.log_mark <= size else 0
        with open(config.LOG_FILE, "rb") as f:
            f.seek(start)
            new = f.read(5_000_000).decode("utf-8", "replace")
    except OSError:
        return WARN, "can't read the log"
    app.log_mark = size
    n = len(re.findall(r"^\d{4}-\S+ \S+ \S+ (?:ERROR|CRITICAL) ", new, re.M))
    return (PASS, "none") if n == 0 else (WARN, f"{n} in the log")


CHECKS: list[tuple[str, Callable]] = [
    ("Claude sign-in", claude_signin),
    ("Processor", processor),
    ("Speaking voice", voice_out),
    ("Microphone", microphone),
    ("Hearing", hearing),
    ("Voice identity", voice_identity),
    ("Shoots scheduled", shoot_sheet),
    ("Emails received", mail),
    ("AI agents", ai_agents),
    ("iPhone link", iphone_link),
    ("Media folder", drive),
    ("Media tools", media_tools),
    ("Claude Code", claude_code),
    ("Mac storage", mac_storage),
    ("Recent errors", recent_errors),
]


# ---------- running them ----------

def run(app, update: Callable[[dict], None]) -> list[dict]:
    """Run every test at once; `update` gets the whole board each time a line changes."""
    items = [{"name": name, "status": "wait", "note": ""} for name, _ in CHECKS]
    results: list = [None] * len(CHECKS)
    report: dict = {}
    began = time.monotonic()

    def board(running=True):
        update({"type": "check", "running": running, "items": [dict(i) for i in items], "report": dict(report),
                "passed": sum(i["status"] == PASS for i in items), "total": len(items),
                "seconds": round(time.monotonic() - began, 1)})

    def one(i, fn):
        try:
            results[i] = fn(app)
        except subprocess.TimeoutExpired:
            results[i] = (FAIL, "no answer")
        except Exception as e:
            log.warning("check %s: %s", CHECKS[i][0], e)
            results[i] = (FAIL, "couldn't be tested")

    board()
    threads = [threading.Thread(target=one, args=(i, fn), daemon=True) for i, (_, fn) in enumerate(CHECKS)]
    for th in threads:
        th.start()
    for i, th in enumerate(threads):
        items[i]["status"] = "run"
        board()
        shown = time.monotonic()
        th.join(max(0.1, TIMEOUT_S - (time.monotonic() - began)))
        time.sleep(max(0, MIN_GAP_S - (time.monotonic() - shown)))
        status, note, *more = results[i] or (FAIL, "no answer")
        for details in more:
            report.update(details)
        items[i].update(status=status, note=note)
        board()
    board(running=False)
    if report.get("shoots") or report.get("mail"):
        items[0]["news"] = news(report)
    log.info("system check: %s", "; ".join(f"{i['name']} {i['status']} ({i['note']})" for i in items))
    return items


def news(report: dict) -> str:
    """One short sentence with the numbers worth hearing."""
    bits, s, m = [], report.get("shoots"), report.get("mail")
    if s:
        bits.append(f"{s['week'] or 'no'} shoot{'s' * (s['week'] != 1)} this week")
    if m and not m.get("closed"):
        bits.append(f"{m['today'] or 'no'} email{'s' * (m['today'] != 1)} today")
    return f"You have {' and '.join(bits)}." if bits else ""


def summary(items: list[dict]) -> str:
    """What Louie says at the end."""
    bad = [i for i in items if i["status"] != PASS]
    head = f"{len(items) - len(bad)} of {len(items)} checks passed."
    extra = items[0].get("news", "") if items else ""
    if not bad:
        return f"{head} {extra}".strip()
    parts = [f"{i['name']}: {i['note']}" for i in sorted(bad, key=lambda i: i["status"] != FAIL)]
    more = f" And {len(parts) - 3} more." if len(parts) > 3 else ""
    return f"{head} " + ". ".join(parts[:3]) + "." + more + (f" {extra}" if extra else "")

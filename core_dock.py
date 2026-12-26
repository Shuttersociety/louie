"""The shortcuts in the full-screen view, and the AI team panel.
Only the things listed here can be opened. Change ITEMS, AGENTS, SKILLS and PLUGINS to match your Mac."""
import glob
import logging
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlencode

import config

log = logging.getLogger("louie.dock")
SHEET = f"https://docs.google.com/spreadsheets/d/{config.SCHEDULE_SHEET_ID}/edit"

# key, name under the icon, kind, what it opens (for apps: where to look; the newest version wins)
ITEMS = [
    ("resolve", "Resolve", "app", ["/Applications/DaVinci Resolve/DaVinci Resolve.app"]),
    ("lightroom", "Lightroom", "app", ["/Applications/Adobe Lightroom Classic/Adobe Lightroom Classic.app"]),
    ("photoshop", "Photoshop", "app", ["/Applications/Adobe Photoshop 20*/Adobe Photoshop 20*.app"]),
    ("editor", "Media", "folder", config.MEDIA_ROOT),
    ("raw", "RAW", "folder", config.MEDIA_ROOT / "raw"),
    ("completed", "Completed", "folder", config.MEDIA_ROOT / "completed"),
    ("whatsapp", "WhatsApp", "app", ["/Applications/WhatsApp.app"]),
    ("gmail", "Gmail", "link", "https://mail.google.com/mail/u/0/#inbox"),
    ("work", "Work mail", "link", "https://mail.google.com/mail/u/1/#inbox"),
    *([("shoots", "Shoots", "link", SHEET)] if config.SCHEDULE_SHEET_ID else []),
]

# The AI team: Claude Code agents, skills and plugins. These are examples; use the names you have installed.
# key, name, emoji, what it does, how the request starts
AGENTS = [(k, n, e, d, f"Use the {k} agent: ") for k, n, e, d in [
    ("style-analyst", "Style analyst", "🎨", "Creative director, style guides"),
    ("video-editor", "Video editor", "✂️", "Cuts, pacing, 9:16"),
    ("colorist", "Colorist", "🎚️", "Grades, LUTs, matching"),
    ("motion-designer", "Motion designer", "✨", "Captions, titles, effects"),
    ("sound-designer", "Sound designer", "🎧", "Clean audio, music, -14 LUFS"),
    ("photo-editor", "Photo editor", "📷", "Retouch, crop, upscale"),
    ("qc-reviewer", "QC reviewer", "✅", "Final check before delivery"),
]]
SKILLS = [
    ("team", "Team", "🎬", "The whole crew", "/team "),
    ("effects", "Effects", "💥", "Talking-head effects, word captions", "/effects "),
    ("cartoonify", "Cartoonify", "🖍️", "Hand-drawn cartoon set behind you", "/cartoonify "),
    ("floored", "Floored", "🧱", "3D text on the floor intro", "/floored "),
    ("hyperframes", "HyperFrames", "🎞️", "Explainers, titles, overlays", "/hyperframes "),
    ("hf-blocks", "HF blocks", "🧩", "Ready-made transitions and charts", "/hyperframes-registry "),
    ("media-use", "Media use", "🎵", "Music, SFX, voiceover", "/media-use "),
    ("style-sampling", "Style sampling", "🎨", "Preset looks", "/style-sampling "),
    ("reverse-video", "Reverse video", "🔁", "Rebuild a video as a project", "/reverse-any-video "),
    ("copy-style", "Copy a style", "🧬", "Recreate a video's look", "/reverse-engineer-video "),
    ("openfilm", "OpenFilm", "🎥", "Videos as web pages", "/openfilm "),
    ("cardboard", "Cardboard", "📦", "Edit .cardboard timelines", "/cardboard "),
]
PLUGINS = [
    ("watch-video", "Watch video", "👀", "Watches a clip and reports", "/watch-video:watch-video "),
    ("social-media", "Social media", "📱", "Captions, hooks, Reels scripts", "Use the social-media-skills plugin: "),
    ("marketing", "Marketing", "📣", "Campaigns, content, brand", "Use the marketing plugin: "),
    ("small-business", "Small business", "💼", "Invoices, proposals, inbox", "Use the small-business plugin: "),
]
_icons: dict[str, bytes | None] = {}


def _app(patterns) -> Path | None:
    found = sorted(p for pat in patterns for p in glob.glob(pat))
    return Path(found[-1]) if found else None


def _running() -> list[str]:
    try:
        return subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=5).stdout.splitlines()
    except Exception:
        return []


def state() -> dict:
    """What the dock shows: each shortcut, whether it's there and open, and the drive's free space."""
    programs, out = _running(), []
    for key, name, kind, target in ITEMS:
        ready, is_open, icon = True, False, False
        if kind == "app":
            path = _app(target)
            ready = path is not None
            is_open = ready and any(p.startswith(f"{path}/Contents/MacOS/") for p in programs)
            icon = ready
        elif kind == "folder":
            ready = Path(target).is_dir()
        out.append({"key": key, "name": name, "kind": kind, "ready": ready, "open": is_open, "icon": icon})
    disk = None
    try:
        d = shutil.disk_usage(config.MEDIA_ROOT)
        disk = {"free": round(d.free / 1e9), "used": round(100 * d.used / d.total)}
    except OSError:
        pass
    return {"items": out, "disk": disk}


def team() -> dict:
    show = lambda group: [{"key": k, "name": n, "emoji": e, "about": d} for k, n, e, d, _ in group]
    return {"agents": show(AGENTS), "skills": show(SKILLS), "plugins": show(PLUGINS)}


def give_job(key: str, job: str) -> str:
    """Open Claude Code with the job filled in for one agent or skill. Nothing runs until you press Enter there."""
    member = next((m for m in AGENTS + SKILLS + PLUGINS if m[0] == key), None)
    job = " ".join(job.split())[:1000]
    if member is None or not job:
        return "Pick an agent or skill and type the job first"
    link = "claude://code/new?" + urlencode({"q": member[4] + job, "folder": str(config.MEDIA_ROOT)})
    r = subprocess.run(["open", link], capture_output=True, text=True, timeout=15)
    log.info("job for %s: %s", member[1], job[:120])
    return "" if r.returncode == 0 else "Claude didn't open. Is the Claude app installed?"


def launch(key: str) -> str:
    """Open one shortcut. Returns "" or what went wrong."""
    item = next((i for i in ITEMS if i[0] == key), None)
    if item is None:
        return "That shortcut doesn't exist"
    _, name, kind, target = item
    if kind == "app":
        path = _app(target)
        if path is None:
            return f"{name} isn't installed on this Mac"
        what = str(path)
    elif kind == "folder":
        if not Path(target).is_dir():
            return f"{name} isn't available. Is the drive connected?"
        what = str(target)
    else:
        what = target
    r = subprocess.run(["open", what], capture_output=True, text=True, timeout=15)
    log.info("dock: %s%s", name, "" if r.returncode == 0 else f" failed ({r.stderr.strip()[:150]})")
    return "" if r.returncode == 0 else f"{name} didn't open"


def icon(key: str) -> bytes | None:
    """The app's own icon as a PNG, taken from the copy installed on this Mac."""
    if key not in _icons:
        _icons[key] = None
        item = next((i for i in ITEMS if i[0] == key and i[2] == "app"), None)
        path = _app(item[3]) if item else None
        if path:
            try:
                info = plistlib.loads((path / "Contents" / "Info.plist").read_bytes())
                name = info.get("CFBundleIconFile") or info.get("CFBundleIconName") or "AppIcon"
                icns = path / "Contents" / "Resources" / (name if name.endswith(".icns") else f"{name}.icns")
                with tempfile.TemporaryDirectory() as d:
                    png = Path(d) / "i.png"
                    subprocess.run(["/usr/bin/sips", "-s", "format", "png", "-Z", "256", str(icns), "--out", str(png)],
                                   capture_output=True, timeout=15, check=True)
                    _icons[key] = png.read_bytes()
            except Exception as e:
                log.warning("no icon for %s: %s", key, e)
    return _icons[key]
